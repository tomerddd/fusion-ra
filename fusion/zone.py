"""Zones of a Fusion unit as Music Assistant players.

A Fusion unit plays one source in all its zones and can set only each zone's volume: it has no
per-zone mute or power. So every zone is a player of its own: the main zone (zone 1) is the
player of the unit's AirPlay receiver (``FusionPlayer``), and zones 2..4 are ``FusionZonePlayer``.
The main zone leads a native group of the other zones; a zone is in that group while its volume
is above 0. Leaving the group, muting a zone or switching it off remembers its level and sets it to
0; joining, unmuting or switching it on restores the level. With the unit off every zone is off and
in no group, and keeps its level for when the unit comes back on. Other players (another stereo's AirPlay receiver, for example) join
the main zone's group over AirPlay.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from music_assistant.helpers.util import is_valid_mac_address
from music_assistant.models.player_protocol import PlayerProtocol
from music_assistant_models.enums import IdentifierType, PlaybackState, PlayerFeature, ProtocolRole
from music_assistant_models.errors import PlayerCommandFailed, PlayerUnavailableError
from music_assistant_models.player import DeviceInfo

from fusion_ra.errors import CommandNotConfirmed, FusionConnectionError

from .constants import DEFAULT_REJOIN_LEVEL, FUSION_MAX_VOLUME, STALE_AFTER

if TYPE_CHECKING:
    from collections.abc import Awaitable

    from music_assistant.models.player import Player

    from fusion_ra.device import FusionUnit
    from fusion_ra.protocol.n2k import ProductInfo

    from .provider import FusionProvider


def zone_protocol_id(main_protocol_id: str, zone: int) -> str:
    """Protocol id of zone ``zone`` (0-based, 1..3) of the unit whose main zone is ``main_protocol_id``."""
    return f"{main_protocol_id}_zone{zone + 1}"


def device_info(info: ProductInfo | None, mac: str | None, ip: str | None, zone: str) -> DeviceInfo:
    """The device info of one zone: the identifiers of the unit, plus the zone."""
    di = DeviceInfo(
        model=info.model if info else "Fusion stereo",
        manufacturer="Fusion Entertainment",
        software_version=info.software if info else None,
    )
    if mac and is_valid_mac_address(mac):
        di.add_identifier(IdentifierType.MAC_ADDRESS, mac)
    if ip:
        di.add_identifier(IdentifierType.IP_ADDRESS, ip)
    if info and info.serial:
        di.add_identifier(IdentifierType.SERIAL_NUMBER, info.serial)
    di.add_identifier(IdentifierType.ZONE, zone)
    return di


class ZoneControl(PlayerProtocol):
    """What every zone player does with its own zone of the unit."""

    unit: FusionUnit
    zone: int
    provider: FusionProvider

    async def _run(self, coro: Awaitable[bool], *, quiet: bool = False) -> None:
        """Run a unit command, mapping library errors to MA errors.

        :param quiet: For a level change: a unit that confirms late (a busy or shared gateway
            drops frames) still applies it, and the state follows when it reports; log it
            instead of failing the command.
        """
        try:
            await coro
        except FusionConnectionError as err:
            raise PlayerUnavailableError(f"{self.display_name}: gateway link down ({err})") from err
        except CommandNotConfirmed as err:
            if quiet:
                self.logger.warning("%s did not confirm the level in time: %s", self.display_name, err)
                return
            raise PlayerCommandFailed(f"{self.display_name} did not confirm the command") from err

    @property
    def level(self) -> int:
        """The zone's raw Fusion level, 0..24."""
        return self.unit.state.zones[self.zone].volume

    # The volume a user just asked for (0..100), shown until the unit has answered. The slider
    # follows the hand at once; the unit's own report decides where it ends up.
    _pending_volume: int | None = None
    _pending_seq: int = 0

    async def set_level(self, level: int, shown: int | None = None) -> None:
        """Set the zone's level, remembering it when it is not 0.

        Optimistic: the player shows ``shown`` (or the level) at once and the command runs in
        the background. Once the unit confirms, fails to, or a newer level replaces this one,
        the player shows what the unit reports again: the real level, which may differ.
        """
        self._require_levels()
        if level > 0:
            self.provider.zone_levels[self.protocol_id] = level
        self._pending_seq += 1
        seq = self._pending_seq
        self._pending_volume = shown if shown is not None else round(level * 100 / FUSION_MAX_VOLUME)
        self.refresh()
        self.provider.spawn(self._apply_level(level, seq))

    async def _apply_level(self, level: int, seq: int) -> None:
        try:
            await self.unit.set_zone_volume(self.zone, level)
        except CommandNotConfirmed as err:
            self.logger.warning("%s did not confirm level %s in time: %s", self.display_name, level, err)
        except FusionConnectionError as err:
            self.logger.warning("%s: level %s not sent, gateway link down: %s", self.display_name, level, err)
        finally:
            if seq == self._pending_seq:  # a newer level owns the slider otherwise
                self._pending_volume = None
                self.refresh()

    def refresh(self) -> None:
        """Re-derive the state and publish it."""
        raise NotImplementedError

    def _require_levels(self) -> None:
        if not self.unit.state.volumes_known:
            raise PlayerUnavailableError(f"{self.display_name}: the unit has not reported its volumes yet")

    async def leave(self) -> None:
        """Silence the zone, remembering its level for when it comes back.

        Not while the unit is off: the zone is silent already, and the unit would keep the 0 and
        come back on without this zone.
        """
        self._require_levels()
        if not self.unit.state.power:
            return
        if self.level > 0:
            self.provider.zone_levels[self.protocol_id] = self.level
            await self._run(self.unit.set_zone_volume(self.zone, 0), quiet=True)

    async def join(self) -> None:
        """Bring a silent zone back at its remembered level."""
        self._require_levels()
        if self.level == 0:
            level = self.provider.zone_levels.get(self.protocol_id, DEFAULT_REJOIN_LEVEL)
            await self._run(self.unit.set_zone_volume(self.zone, level), quiet=True)

    async def volume_set(self, volume_level: int) -> None:
        """Set this zone's volume (0..100 in MA, 0..24 on the unit)."""
        self.logger.debug("zone %s volume_set %s", self.zone + 1, volume_level)
        await self.set_level(round(volume_level * FUSION_MAX_VOLUME / 100), shown=volume_level)

    async def volume_mute(self, muted: bool) -> None:
        """Mute by level: Fusion has no per-zone mute."""
        self.logger.debug("zone %s mute %s", self.zone + 1, muted)
        await (self.leave() if muted else self.join())

    def _sync_zone(self) -> None:
        """The state every zone player derives from its zone and the unit."""
        s = self.unit.state
        net = self.provider.network
        fresh = s.last_seen and (time.monotonic() - s.last_seen) < STALE_AFTER
        # Until the unit has reported its volumes every zone reads 0 (the default), which would
        # show the zone as silent and out of its group, and act on that: wait for the real ones.
        self._attr_available = bool(net and net.connected and fresh and s.volumes_known)
        self._attr_powered = s.power
        real = round(self.level * 100 / FUSION_MAX_VOLUME)
        self._attr_volume_level = self._pending_volume if self._pending_volume is not None else real
        # The unit-wide mute silences every zone; a zone at 0 reads as muted as well.
        self._attr_volume_muted = self._attr_volume_level == 0 or bool(s.muted)


class FusionZonePlayer(ZoneControl):
    """Zone 2, 3 or 4 of a Fusion unit."""

    _attr_role = ProtocolRole.NATIVE

    def __init__(self, provider: FusionProvider, main_protocol_id: str, zone: int, unit: FusionUnit,
                 info: ProductInfo | None, mac: str | None, ip: str | None) -> None:
        super().__init__(provider, zone_protocol_id(main_protocol_id, zone))
        self.unit = unit
        self.zone = zone
        self.main_protocol_id = main_protocol_id
        self._attr_device_info = device_info(info, mac, ip, str(zone + 1))
        # No PLAY_MEDIA: a zone has no audio path of its own; it plays in the main zone's group.
        self._attr_supported_features = {
            PlayerFeature.POWER, PlayerFeature.VOLUME_SET, PlayerFeature.VOLUME_MUTE,
        }
        self._attr_can_group_with = {main_protocol_id}
        self._attr_needs_poll = False
        self._unsub = None
        self._sync_from_unit()

    async def on_attach(self, player: Player) -> None:
        """Start following the unit's state."""
        self._unsub = self.unit.add_listener(lambda _u: self._on_unit_update())
        self._on_unit_update()

    async def on_detach(self) -> None:
        """Stop following the unit."""
        if self._unsub:
            self._unsub()
            self._unsub = None

    @property
    def available_for_playback(self) -> bool:
        """Whether the zone can play; not once MA is switching its unit off.

        MA hands the music of a leader that goes off to a member that can play. A zone goes off
        with the leader and can lead no group: MA would fail on it and never switch the unit off.
        (Marked final in MA's base class, but it is what MA reads, live, when it picks a new
        leader; ``available`` would also publish the zones as unavailable.)
        """
        main = self.provider.get_protocol(self.main_protocol_id)
        if main is not None and main.powering_off():
            return False
        return super().available_for_playback

    async def power(self, powered: bool) -> None:
        """Switch this zone on or off. Off is level 0; on also switches on a unit that is off.

        The unit has one power switch: switching it on brings back its other zones that have a
        level too, and switching off its last zone leaves it on.
        """
        self.logger.debug("zone %s power %s", self.zone + 1, powered)
        if not powered:
            await self.leave()
            return
        if not self.unit.state.power:
            await self._run(self.unit.set_power(True))
        await self.join()

    def _on_unit_update(self) -> None:
        self._sync_from_unit()
        self.update_state()

    def refresh(self) -> None:
        """Re-derive state (e.g. after the gateway link changed)."""
        self._on_unit_update()

    def _sync_from_unit(self) -> None:
        self._sync_zone()
        s = self.unit.state
        self._attr_name = s.zones[self.zone].name or f"Zone {self.zone + 1}"
        on = bool(s.power) and self.level > 0
        # MA ungroups a player that reports itself off while it is synced, which would set the
        # zone to 0: a zone that is off is in no group.
        self._attr_powered = None if s.power is None else on
        self._attr_synced_to = self.main_protocol_id if on else None
        self._attr_playback_state = PlaybackState.IDLE
