"""Fusion CONTROL protocol: one per Fusion unit, attached to the unit's AirPlay player."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from music_assistant.helpers.util import is_valid_mac_address
from music_assistant.models.player_protocol import PlayerProtocol
from music_assistant_models.enums import IdentifierType, MediaType, PlaybackState, PlayerFeature, ProtocolRole
from music_assistant_models.errors import PlayerCommandFailed, PlayerUnavailableError
from music_assistant_models.player import (
    DeviceInfo,
    PlayerMedia,
    PlayerOption,
    PlayerOptionType,
    PlayerOptionValueType,
    PlayerSource,
)

from fusion_ra.errors import CommandNotConfirmed, FusionConnectionError
from fusion_ra.protocol.fusion import PlayStatus, SourceType

from .constants import FUSION_MAX_VOLUME, REFRESH_AFTER, STALE_AFTER

if TYPE_CHECKING:
    from music_assistant.models.player import Player

    from fusion_ra.device import FusionUnit
    from fusion_ra.protocol.n2k import ProductInfo

    from .provider import FusionProvider

# Sources whose content MA itself streams: while one is active the AirPlay/UPnP protocol owns
# playback state and metadata, and this protocol only controls power/volume/source.
STREAMED_TYPES = {SourceType.AIRPLAY, SourceType.UPNP}
MEDIA_TYPES = {SourceType.BLUETOOTH, SourceType.USB, SourceType.IPOD, SourceType.MTP,
               SourceType.ANDROID, SourceType.PANDORA, SourceType.AIRPLAY, SourceType.UPNP}
TUNER_TYPES = {SourceType.AM, SourceType.FM, SourceType.DAB, SourceType.SIRIUS, SourceType.VHF}
INPUT_TYPES = {SourceType.AUX, SourceType.ARC}
ZONE_OPTION = "zone{}_volume"


def _src_type(t: int) -> SourceType:
    try:
        return SourceType(t)
    except ValueError:
        return SourceType.UNKNOWN


class FusionPlayer(PlayerProtocol):
    """Control protocol for a Fusion stereo."""

    _attr_role = ProtocolRole.CONTROL

    def __init__(self, provider: FusionProvider, protocol_id: str, unit: FusionUnit,
                 info: ProductInfo | None, mac: str | None, ip: str | None) -> None:
        super().__init__(provider, protocol_id)
        self.unit = unit
        self._attr_name = unit.state.name or (info.model if info else "Fusion stereo")
        self._attr_device_info = DeviceInfo(
            model=info.model if info else "Fusion stereo",
            manufacturer="Fusion Entertainment",
            software_version=info.software if info else None,
        )
        if mac and is_valid_mac_address(mac):
            self._attr_device_info.add_identifier(IdentifierType.MAC_ADDRESS, mac)
        if ip:
            self._attr_device_info.add_identifier(IdentifierType.IP_ADDRESS, ip)
        if info and info.serial:
            self._attr_device_info.add_identifier(IdentifierType.SERIAL_NUMBER, info.serial)
        self._attr_supported_features = {
            PlayerFeature.POWER, PlayerFeature.VOLUME_SET, PlayerFeature.VOLUME_MUTE,
            PlayerFeature.PAUSE, PlayerFeature.NEXT_PREVIOUS, PlayerFeature.SELECT_SOURCE,
            PlayerFeature.OPTIONS,
        }
        self._attr_needs_poll = True
        self._attr_poll_interval = 10
        self._unsub = None
        self._sync_from_unit()

    # ------------------------------------------------------------------ lifecycle
    @property
    def default_output_protocol_domain(self) -> str | None:
        """Play MA audio through the stereo's AirPlay receiver."""
        return "airplay"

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
        if REFRESH_AFTER < age and self.provider.network and self.provider.network.connected:
            try:
                await self.unit.request_status()
            except FusionConnectionError:
                pass
        self._on_unit_update()

    def _on_unit_update(self) -> None:
        self._sync_from_unit()
        self.update_state()

    def refresh(self) -> None:
        """Re-derive state (e.g. after the gateway link changed)."""
        self._on_unit_update()

    # ------------------------------------------------------------------ state mapping
    def _enabled_zones(self) -> list[int]:
        return [z.index for z in self.unit.zones]

    def _sync_from_unit(self) -> None:
        s = self.unit.state
        net = self.provider.network
        fresh = s.last_seen and (time.monotonic() - s.last_seen) < STALE_AFTER
        self._attr_available = bool(net and net.connected and fresh)
        if s.name:
            self._attr_name = s.name
        self._attr_powered = s.power
        self._attr_volume_muted = s.muted
        zones = self._enabled_zones()
        loudest = max((s.zones[z].volume for z in zones), default=0)
        self._attr_volume_level = round(loudest * 100 / FUSION_MAX_VOLUME)

        self._attr_source_list = [self._make_source(src) for _, src in sorted(s.sources.items())]
        self._attr_options = [
            PlayerOption(
                key=ZONE_OPTION.format(z + 1),
                name=f"{s.zones[z].name or f'Zone {z + 1}'} volume",
                type=PlayerOptionType.INTEGER,
                value=s.zones[z].volume,
                min_value=0, max_value=FUSION_MAX_VOLUME, step=1,
            )
            for z in zones
        ]

        cur = s.current_source
        ctype = _src_type(cur.type) if cur else SourceType.UNKNOWN
        if not s.power or cur is None or ctype in STREAMED_TYPES:
            # Off, unknown, or playing what MA streams: leave playback to the audio protocol.
            self._attr_active_source = None
            self._attr_playback_state = PlaybackState.IDLE
            self._attr_current_media = None
            self._attr_elapsed_time = None
            return
        self._attr_active_source = str(cur.id)
        t = s.track
        if ctype in MEDIA_TYPES:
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
            if ctype in TUNER_TYPES and s.tuner_frequency_hz:
                f = s.tuner_frequency_hz
                title = f"{cur.name} {f / 1e6:.1f} MHz" if ctype == SourceType.FM else f"{cur.name} {f // 1000} kHz"
            self._attr_current_media = PlayerMedia(
                uri=f"fusion://{self.protocol_id}/{cur.id}", media_type=MediaType.RADIO
                if ctype in TUNER_TYPES else MediaType.UNKNOWN,
                title=title, artist=s.tuner_text or None if ctype in TUNER_TYPES else None,
                source_id=str(cur.id),
            )
            self._attr_elapsed_time = None

    def _make_source(self, src) -> PlayerSource:
        t = _src_type(src.type)
        media = t in MEDIA_TYPES
        return PlayerSource(
            id=str(src.id), name=src.name, passive=False, is_input=t in INPUT_TYPES,
            can_play_pause=media, can_next_previous=media, can_seek=False,
        )

    # ------------------------------------------------------------------ commands
    async def _run(self, coro) -> None:
        """Run a unit command, mapping library errors to MA errors."""
        try:
            await coro
        except FusionConnectionError as err:
            raise PlayerUnavailableError(f"{self.display_name}: gateway link down ({err})") from err
        except CommandNotConfirmed as err:
            raise PlayerCommandFailed(f"{self.display_name} did not confirm the command") from err

    async def power(self, powered: bool) -> None:
        self.logger.debug("cmd power %s", powered)
        await self._run(self.unit.set_power(powered))

    async def volume_set(self, volume_level: int) -> None:
        """Set the loudest enabled zone to the level, scaling the others to keep their balance."""
        self.logger.debug("cmd volume_set %s", volume_level)
        s = self.unit.state
        zones = self._enabled_zones()
        target = round(volume_level * FUSION_MAX_VOLUME / 100)
        loudest = max((s.zones[z].volume for z in zones), default=0)
        new = [z.volume for z in s.zones]
        for z in zones:
            new[z] = target if loudest == 0 else round(s.zones[z].volume * target / loudest)
        await self._run(self.unit.set_all_volumes(new))

    async def volume_mute(self, muted: bool) -> None:
        self.logger.debug("cmd volume_mute %s", muted)
        await self._run(self.unit.set_mute(muted))

    async def play(self) -> None:
        self.logger.debug("cmd play")
        await self._run(self.unit.play())

    def _current_is_media(self) -> bool:
        cur = self.unit.state.current_source
        return cur is not None and _src_type(cur.type) in MEDIA_TYPES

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

    async def set_option(self, option_key: str, option_value: PlayerOptionValueType) -> None:
        self.logger.debug("cmd set_option %s=%s", option_key, option_value)
        for z in range(4):
            if option_key == ZONE_OPTION.format(z + 1):
                await self._run(self.unit.set_zone_volume(z, int(option_value)))
                return
