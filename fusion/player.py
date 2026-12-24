"""The main zone of a Fusion unit: a CONTROL protocol attached to the unit's AirPlay player."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from music_assistant.constants import MAIN_ZONE
from music_assistant_models.config_entries import ConfigEntry
from music_assistant_models.enums import (
    ConfigEntryType,
    MediaType,
    PlaybackState,
    PlayerFeature,
    ProtocolRole,
)
from music_assistant_models.player import PlayerMedia, PlayerSource

from fusion_ra.errors import CommandNotConfirmed, FusionConnectionError
from fusion_ra.protocol.fusion import PlayStatus, SourceType

from .constants import CONF_AUTO_OFF, DEFAULT_AUTO_OFF, POWER_OFF_WINDOW, REFRESH_AFTER
from .zone import ZoneControl, device_info, zone_protocol_id

if TYPE_CHECKING:
    from music_assistant.models.player import Player

    from fusion_ra.device import FusionUnit, Source
    from fusion_ra.protocol.n2k import ProductInfo

    from .provider import FusionProvider

# Sources whose content MA itself streams: while one is active the AirPlay/UPnP protocol owns
# playback state and metadata, and this protocol only controls power/volume/source.
STREAMED_TYPES = {SourceType.AIRPLAY, SourceType.UPNP}
MEDIA_TYPES = {SourceType.BLUETOOTH, SourceType.USB, SourceType.IPOD, SourceType.MTP,
               SourceType.ANDROID, SourceType.PANDORA, SourceType.AIRPLAY, SourceType.UPNP}
TUNER_TYPES = {SourceType.AM, SourceType.FM, SourceType.DAB, SourceType.SIRIUS, SourceType.VHF}
INPUT_TYPES = {SourceType.AUX, SourceType.ARC}


class FusionPlayer(ZoneControl):
    """Zone 1 of a Fusion unit, and control of the unit: power, source and transport."""

    _attr_role = ProtocolRole.CONTROL

    def __init__(self, provider: FusionProvider, protocol_id: str, unit: FusionUnit,
                 info: ProductInfo | None, mac: str | None, ip: str | None) -> None:
        super().__init__(provider, protocol_id)
        self.unit = unit
        self.zone = 0
        self._attr_name = self._zone_name(unit, info.model if info else "Fusion stereo")
        # The main zone: where the unit's AirPlay receiver (which reports no zone) plays.
        self._attr_device_info = device_info(info, mac, ip, MAIN_ZONE)
        self._attr_supported_features = {
            PlayerFeature.POWER, PlayerFeature.VOLUME_SET, PlayerFeature.VOLUME_MUTE,
            PlayerFeature.PAUSE, PlayerFeature.NEXT_PREVIOUS, PlayerFeature.SELECT_SOURCE,
            PlayerFeature.SET_MEMBERS,
        }
        self._attr_needs_poll = True
        self._attr_poll_interval = 10
        self._last_status_ask = 0.0
        self._idle_since: float | None = None
        self._member_idle_since: dict[str, float] = {}  # other Fusion stereos in the group
        self._unsub = None
        self._sync_from_unit()

    # ------------------------------------------------------------------ lifecycle
    @property
    def default_output_protocol_domain(self) -> str | None:
        """Play MA audio through the stereo's AirPlay receiver."""
        return "airplay"

    async def get_config_entries(self) -> list[ConfigEntry]:
        """The auto power off setting."""
        return [
            ConfigEntry(
                key=CONF_AUTO_OFF,
                type=ConfigEntryType.INTEGER,
                label="Auto power off (minutes)",
                description="Switch the stereo off (all its zones) after it has been on this many "
                "minutes without playing anything. Radio and line inputs count as playing. "
                "Another Fusion stereo that joined the group (the helm's, say) leaves the group "
                "after the same time without playing, on a timer of its own. 0 keeps them on.",
                default_value=DEFAULT_AUTO_OFF,
                range=(0, 720),
            ),
        ]

    async def on_attach(self, player: Player) -> None:
        """Start following the unit's state."""
        self._unsub = self.unit.add_listener(lambda _u: self._on_unit_update())
        self._on_unit_update()
        try:
            await self.unit.request_status()
        except ConnectionError:
            pass

    async def on_detach(self) -> None:
        """Stop following the unit."""
        if self._unsub:
            self._unsub()
            self._unsub = None

    async def poll(self) -> None:
        """Re-derive availability; ask a quiet unit for its status before it goes stale."""
        age = time.monotonic() - (self.unit.state.last_seen or 0)
        # Ask again until the unit has reported its volumes (its answer to a status request is
        # many frames, and one lost frame loses the message): the zones wait for them.
        # Spaced 30 s apart: frequent status requests make playback hiccup (see docs/DESIGN.md).
        now = time.monotonic()
        unknown = not self.unit.state.volumes_known and now - self._last_status_ask > 30
        if (unknown or REFRESH_AFTER < age) and self.provider.network and self.provider.network.connected:
            self._last_status_ask = now
            try:
                await self.unit.request_status()
            except FusionConnectionError:
                pass
        self._on_unit_update()
        await self._auto_power_off(now)
        await self._auto_leave_members(now)

    # ------------------------------------------------------------------ auto power off
    def _is_idle(self) -> bool:
        """Whether the unit is on and playing nothing. Unknown counts as playing."""
        s = self.unit.state
        cur = s.current_source
        if not s.power or cur is None or not self._attr_available:
            return False
        t = s.track
        own_playing = t.source_id == cur.id and t.play_status == PlayStatus.PLAYING
        kind = cur.kind
        if kind in STREAMED_TYPES:
            # MA's stream, or one from elsewhere (a phone over AirPlay) that the unit reports.
            ma_playing = self.player is not None and self.player.playback_state == PlaybackState.PLAYING
            return not (own_playing or ma_playing)
        if kind in MEDIA_TYPES:
            return not own_playing
        return False  # tuner and line inputs play whenever the unit is on

    async def _auto_power_off(self, now: float) -> None:
        minutes = int(self.get_config_value(CONF_AUTO_OFF, DEFAULT_AUTO_OFF) or 0)
        if not minutes or not self._is_idle():
            self._idle_since = None
            return
        if self._idle_since is None:
            self._idle_since = now
            return
        if now - self._idle_since < minutes * 60:
            return
        self._idle_since = None
        self.logger.info("%s played nothing for %s minutes: switching it off", self.display_name, minutes)
        try:
            await self.unit.set_power(False)
        except (FusionConnectionError, CommandNotConfirmed) as err:
            self.logger.warning("Auto power off of %s failed: %s", self.display_name, err)

    def _joined_stereos(self) -> list[Player]:
        """Other Fusion stereos (the helm's, say) that joined this group over AirPlay or DLNA."""
        if self.player is None:
            return []
        own = {self.provider.instance_id, self.provider.domain}
        found = []
        for pid in self.player.group_members:
            p = self.mass.players.get_player(pid)
            if (p is not None and p is not self.player and p.provider not in own
                    and (p.device_info.manufacturer or "").lower() == "fusion entertainment"):
                found.append(p)
        return found

    async def _auto_leave_members(self, now: float) -> None:
        """Take a joined stereo out of the group once it has played nothing for the auto-off time.

        Such a stereo has no power control from here: leaving the group is its "off", as joining
        is its "on". It has a timer of its own: it may idle while this unit plays its radio.
        """
        minutes = int(self.get_config_value(CONF_AUTO_OFF, DEFAULT_AUTO_OFF) or 0)
        members = {p.player_id: p for p in self._joined_stereos()} if minutes else {}
        for pid in list(self._member_idle_since):
            if pid not in members:
                del self._member_idle_since[pid]
        for pid, p in members.items():
            if p.playback_state == PlaybackState.PLAYING:
                self._member_idle_since.pop(pid, None)
                continue
            since = self._member_idle_since.setdefault(pid, now)
            if now - since < minutes * 60:
                continue
            del self._member_idle_since[pid]
            self.logger.info("%s played nothing for %s minutes: taking it out of the group",
                             p.display_name, minutes)
            try:
                await self.mass.players.cmd_ungroup(pid)
            except Exception as err:  # noqa: BLE001 - another provider's player; keep polling
                self.logger.warning("Taking %s out of the group failed: %s", p.display_name, err)

    def _on_unit_update(self) -> None:
        self._sync_from_unit()
        self.update_state()

    def refresh(self) -> None:
        """Re-derive state (e.g. after the gateway link changed)."""
        self._on_unit_update()

    # ------------------------------------------------------------------ state mapping
    @staticmethod
    def _zone_name(unit: FusionUnit, fallback: str) -> str:
        """The player is zone 1: named as the stereo names that zone (Saloon, say), else the unit."""
        return unit.state.zones[0].name or unit.state.name or fallback

    def _zone_ids(self) -> list[tuple[int, str]]:
        """The unit's other zones and their protocol ids."""
        return [(z.index, zone_protocol_id(self.protocol_id, z.index)) for z in self.unit.zones[1:]]

    def _sync_from_unit(self) -> None:
        self._sync_zone()
        s = self.unit.state
        self._attr_name = self._zone_name(self.unit, self._attr_name)
        others = self._zone_ids()
        self._attr_can_group_with = {zid for _, zid in others}
        members = [zid for z, zid in others if s.power and s.zones[z].volume > 0]
        self._attr_group_members = [self.protocol_id, *members] if members else []

        self._attr_source_list = [self._make_source(src) for _, src in sorted(s.sources.items())]

        cur = s.current_source
        kind = cur.kind if cur else SourceType.UNKNOWN
        if not s.power or cur is None or kind in STREAMED_TYPES:
            # Off, unknown, or playing what MA streams: leave playback to the audio protocol.
            self._attr_active_source = None
            self._attr_playback_state = PlaybackState.IDLE
            self._attr_current_media = None
            self._attr_elapsed_time = None
            return
        self._attr_active_source = str(cur.id)
        t = s.track
        if kind in MEDIA_TYPES:
            self._attr_playback_state = {
                PlayStatus.PLAYING: PlaybackState.PLAYING,
                PlayStatus.PAUSED: PlaybackState.PAUSED,
            }.get(t.play_status, PlaybackState.IDLE)
            if t.source_id == cur.id and (t.title or t.artist):
                self._attr_current_media = PlayerMedia(
                    uri=f"fusion://{self.protocol_id}/{cur.id}/{t.title}",
                    media_type=MediaType.TRACK, title=t.title or None, artist=t.artist or None,
                    album=t.album or None, duration=(t.length_ms / 1000) or None,
                    source_id=str(cur.id),
                )
                if t.position_updated:
                    self._attr_elapsed_time = t.position_ms / 1000
                    self._attr_elapsed_time_last_updated = time.time() - (time.monotonic() - t.position_updated)
                else:
                    self._attr_elapsed_time = None
            else:
                self._attr_current_media = None
                self._attr_elapsed_time = None
        else:
            # Tuner and line inputs play whenever the unit is on.
            self._attr_playback_state = PlaybackState.PLAYING
            title = cur.name
            if kind in TUNER_TYPES and s.tuner_frequency_hz:
                f = s.tuner_frequency_hz
                title = f"{cur.name} {f / 1e6:.1f} MHz" if kind == SourceType.FM else f"{cur.name} {f // 1000} kHz"
            self._attr_current_media = PlayerMedia(
                uri=f"fusion://{self.protocol_id}/{cur.id}", media_type=MediaType.RADIO
                if kind in TUNER_TYPES else MediaType.UNKNOWN,
                title=title, artist=s.tuner_text or None if kind in TUNER_TYPES else None,
                source_id=str(cur.id),
            )
            self._attr_elapsed_time = None

    def _make_source(self, src: Source) -> PlayerSource:
        media = src.kind in MEDIA_TYPES
        return PlayerSource(
            id=str(src.id), name=src.name, passive=False, is_input=src.kind in INPUT_TYPES,
            can_play_pause=media, can_next_previous=media, can_seek=False,
        )

    # ------------------------------------------------------------------ commands
    async def power(self, powered: bool) -> None:
        """Power the whole unit (Fusion has no per-zone power)."""
        self.logger.debug("cmd power %s", powered)
        await self._run(self.unit.set_power(powered))

    def powering_off(self) -> bool:
        """Whether MA is switching this player off right now."""
        issued_at = self.player.power_off_issued_at if self.player else None
        return issued_at is not None and time.monotonic() - issued_at < POWER_OFF_WINDOW

    async def set_members(self, player_ids_to_add: list[str] | None = None,
                          player_ids_to_remove: list[str] | None = None) -> None:
        """A zone joins by getting its level back, and leaves by going to 0."""
        self.logger.debug("cmd set_members +%s -%s", player_ids_to_add, player_ids_to_remove)
        if player_ids_to_remove and self.powering_off():
            # MA ungroups a player before it switches it off. The zones go off with the unit;
            # setting them to 0 as well would leave them silent when it comes back on.
            player_ids_to_remove = None
        for pid in player_ids_to_remove or []:
            if isinstance(zone := self.provider.get_protocol(pid), ZoneControl):
                await zone.leave()
        for pid in player_ids_to_add or []:
            if isinstance(zone := self.provider.get_protocol(pid), ZoneControl):
                await zone.join()

    async def play(self) -> None:
        self.logger.debug("cmd play")
        await self._run(self.unit.play())

    def _current_is_media(self) -> bool:
        cur = self.unit.state.current_source
        return cur is not None and cur.kind in MEDIA_TYPES

    async def pause(self) -> None:
        self.logger.debug("cmd pause")
        if self._current_is_media():
            await self._run(self.unit.pause())

    async def stop(self) -> None:
        # MA stops the player before switching sources; only media sources can pause.
        self.logger.debug("cmd stop")
        if self._current_is_media() and self.unit.state.track.play_status == PlayStatus.PLAYING:
            await self._run(self.unit.pause())

    async def next_track(self) -> None:
        self.logger.debug("cmd next_track")
        await self._run(self.unit.next_track())

    async def previous_track(self) -> None:
        self.logger.debug("cmd previous_track")
        await self._run(self.unit.previous_track())

    async def select_source(self, source: str) -> None:
        self.logger.debug("cmd select_source %s", source)
        await self._run(self.unit.select_source(int(source)))
