"""Zones going off and on: with the unit, on their own, and through Music Assistant's ungrouping."""

import asyncio
import time
import types

import pytest
from music_assistant_models.enums import PlayerFeature

from fusion.player import FusionPlayer
from fusion.zone import FusionZonePlayer, zone_protocol_id
from fusion_ra.device import FusionUnit

MAIN = "fusion_1"
BACK, FRONT, LOUNGE = (zone_protocol_id(MAIN, z) for z in (1, 2, 3))


class FakeStereo:
    """Answers commands as an MS-RA770 does.

    While off it confirms no level, but keeps it and applies it when it comes on.
    """

    def __init__(self):
        self.unit = None
        self.sent = []
        self.kept = {}

    async def send(self, _pgn, payload, **_kw):
        s, cmd = self.unit.state, payload[2]
        if cmd == 0x1C:
            s.power = payload[4] == 1  # 2 is off
            self.sent.append(("power", s.power))
            if s.power:
                for zone, level in self.kept.items():
                    s.zones[zone].volume = level
                self.kept.clear()
        elif cmd == 0x18:
            self.sent.append((payload[4], payload[5]))
            if s.power:
                s.zones[payload[4]].volume = payload[5]
            else:
                self.kept[payload[4]] = payload[5]
        self.unit._schedule_notify()


class Rig:
    def __init__(self, levels=(3, 7, 3, 0), power=True):
        self.stereo = FakeStereo()
        self.unit = self.stereo.unit = FusionUnit(self.stereo, address=10)
        self.unit.confirm_timeout = 0.1
        s = self.unit.state
        s.power, s.volumes_known, s.last_seen = power, True, time.monotonic()
        s.settings.update({3: 1, 4: 1, 5: 1})
        for zone, level in zip(s.zones, levels, strict=True):
            zone.volume = level
        self.protocols = {}
        provider = types.SimpleNamespace(
            mass=None, zone_levels={}, network=types.SimpleNamespace(connected=True),
            get_protocol=self.protocols.get, spawn=lambda coro: asyncio.ensure_future(coro))
        self.main = FusionPlayer(provider, MAIN, self.unit, None, None, None)
        self.main.player = types.SimpleNamespace(power_off_issued_at=None)
        self.protocols[MAIN] = self.main
        for z in (1, 2, 3):
            pid = zone_protocol_id(MAIN, z)
            self.protocols[pid] = FusionZonePlayer(provider, MAIN, z, self.unit, None, None, None)
        for p in self.protocols.values():
            self.unit.add_listener(lambda _u, p=p: p._on_unit_update())
        self.back, self.front, self.lounge = (self.protocols[p] for p in (BACK, FRONT, LOUNGE))

    @property
    def levels(self):
        return [z.volume for z in self.unit.state.zones]

    async def settle(self):
        await asyncio.sleep(0.15)


def run(scenario):
    asyncio.run(scenario())


def test_zone_can_be_switched():
    """Without POWER, Music Assistant shows a player as always on."""
    assert PlayerFeature.POWER in Rig().back._attr_supported_features


def test_zones_are_on_while_they_have_a_level():
    rig = Rig()
    assert (rig.back._attr_powered, rig.front._attr_powered, rig.lounge._attr_powered) == (True, True, False)
    assert rig.main._attr_group_members == [MAIN, BACK, FRONT]
    assert rig.back._attr_synced_to == MAIN and rig.lounge._attr_synced_to is None


def test_main_zone_at_zero_is_not_off():
    """The main player's power is the unit's: it leads the zones that still play."""
    rig = Rig(levels=(0, 7, 3, 0))
    assert rig.main._attr_powered is True


def test_power_unknown_until_reported():
    assert Rig(power=None).back._attr_powered is None


def test_unit_off_takes_zones_off_and_out_of_the_group():
    async def scenario():
        rig = Rig()
        await rig.unit.set_power(False)
        await rig.settle()
        for p in rig.protocols.values():
            assert p._attr_powered is False
        assert rig.main._attr_group_members == [] and rig.back._attr_synced_to is None
        assert rig.levels == [3, 7, 3, 0]
    run(scenario)


@pytest.mark.parametrize("by_ma", [True, False])
def test_levels_survive_off_and_on(by_ma):
    """Music Assistant ungroups the leader at power off, before or just after the unit is off."""
    async def scenario():
        rig = Rig()
        if by_ma:
            rig.main.player.power_off_issued_at = time.monotonic()
            await rig.main.set_members(player_ids_to_remove=[BACK, FRONT])
            await rig.main.power(False)
        else:
            await rig.unit.set_power(False)
            await rig.main.set_members(player_ids_to_remove=[BACK, FRONT])
        rig.main.player.power_off_issued_at = None
        await rig.main.power(True)
        await rig.settle()
        assert rig.levels == [3, 7, 3, 0]
        assert rig.main._attr_group_members == [MAIN, BACK, FRONT]
        assert rig.stereo.sent == [("power", False), ("power", True)]
    run(scenario)


def test_zones_do_not_take_over_when_the_unit_goes_off():
    """Music Assistant would pick one as the new leader, fail, and leave the unit on."""
    rig = Rig()
    assert rig.back.available_for_playback is True
    rig.main.player.power_off_issued_at = time.monotonic()
    assert rig.back.available_for_playback is False
    rig.main.player.power_off_issued_at = None
    assert rig.back.available_for_playback is True


def test_stale_power_off_does_not_block_ungrouping():
    async def scenario():
        rig = Rig()
        rig.main.player.power_off_issued_at = time.monotonic() - 60
        await rig.main.set_members(player_ids_to_remove=[BACK])
        assert rig.levels == [3, 0, 3, 0]
    run(scenario)


def test_zone_off_and_on_restores_its_level():
    async def scenario():
        rig = Rig()
        await rig.back.power(False)
        await rig.settle()
        assert rig.levels == [3, 0, 3, 0] and rig.back._attr_powered is False
        assert rig.unit.state.power is True and rig.main._attr_group_members == [MAIN, FRONT]
        await rig.back.power(True)
        await rig.settle()
        assert rig.levels == [3, 7, 3, 0] and rig.back._attr_powered is True
    run(scenario)


def test_zone_on_switches_the_unit_on():
    async def scenario():
        rig = Rig(power=False)
        await rig.back.power(True)
        await rig.settle()
        assert rig.unit.state.power is True and rig.levels == [3, 7, 3, 0]
        assert rig.stereo.sent == [("power", True)]
    run(scenario)


def test_silent_zone_on_from_unit_off_gets_a_level():
    async def scenario():
        rig = Rig(power=False)
        await rig.lounge.power(True)
        await rig.settle()
        assert rig.levels[3] > 0 and rig.lounge._attr_powered is True
    run(scenario)
