"""FusionUnit: live state model + async commands for one Fusion stereo."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Flag, auto

from .errors import CommandNotConfirmed
from .protocol import fusion as fp
from .protocol.n2k import N2kMessage
from .transport.base import MessageTransport

_LOG = logging.getLogger(__name__)
MAX_VOLUME = 24


class Capability(Flag):
    NONE = 0
    POWER = auto()
    ZONE_VOLUME = auto()
    MUTE = auto()
    SOURCE = auto()
    TRANSPORT = auto()
    NOW_PLAYING = auto()
    TONE = auto()
    TUNER = auto()

    @classmethod
    def n2k_full(cls) -> Capability:
        return (cls.POWER | cls.ZONE_VOLUME | cls.MUTE | cls.SOURCE | cls.TRANSPORT
                | cls.NOW_PLAYING | cls.TONE | cls.TUNER)


# Some firmware reports the streamed sources with other type codes than canboat lists (the
# MS-RA770 on 6.90 sends AirPlay as 17 and UPnP as 18, canboat has 15 and 16); their names are
# the reliable tell.
_KIND_BY_NAME = {"airplay": fp.SourceType.AIRPLAY, "upnp": fp.SourceType.UPNP}


@dataclass
class Source:
    id: int
    name: str
    type: int  # the raw type code the unit reports
    flags: int = 0

    @property
    def kind(self) -> fp.SourceType:
        """What the source is: AirPlay and UPnP by their name, the others by their type code."""
        if by_name := _KIND_BY_NAME.get(self.name.strip().lower()):
            return by_name
        try:
            return fp.SourceType(self.type)
        except ValueError:
            return fp.SourceType.UNKNOWN


@dataclass
class Zone:
    index: int  # 0-based, as on the wire
    name: str = ""
    volume: int = 0
    bass: int = 0
    mid: int = 0
    treble: int = 0
    balance: int = 0


@dataclass
class Track:
    source_id: int | None = None
    play_status: int = fp.PlayStatus.INVALID
    title: str = ""
    artist: str = ""
    album: str = ""
    length_ms: int = 0
    position_ms: int = 0
    position_updated: float = 0.0


@dataclass
class UnitState:
    name: str = ""
    ip: str | None = None
    power: bool | None = None
    muted: bool = False
    current_source_id: int | None = None
    source_count: int | None = None
    sources: dict[int, Source] = field(default_factory=dict)
    zones: list[Zone] = field(default_factory=lambda: [Zone(i) for i in range(4)])
    track: Track = field(default_factory=Track)
    tuner_frequency_hz: int | None = None
    tuner_text: str = ""
    settings: dict[int, int] = field(default_factory=dict)
    zone_capabilities: list[int] | None = None  # per-zone capability bits, if reported
    volumes_known: bool = False  # the zone volumes are the unit's, not the defaults (0)
    last_seen: float = 0.0

    @property
    def current_source(self) -> Source | None:
        return self.sources.get(self.current_source_id) if self.current_source_id is not None else None


Listener = Callable[["FusionUnit"], None]


class FusionUnit:
    """One Fusion stereo reachable through a MessageTransport.

    ``address`` is the unit's NMEA 2000 source address (commands are sent to it,
    status is accepted from it). Non-N2K transports may use any stable id.
    """

    def __init__(self, transport: MessageTransport, address: int,
                 capabilities: Capability | None = None) -> None:
        self.transport = transport
        self.address = address
        self.capabilities = capabilities if capabilities is not None else Capability.n2k_full()
        self.state = UnitState()
        self._listeners: list[Listener] = []
        self._notify_handle: asyncio.Handle | None = None
        self._tasks: set[asyncio.Task] = set()
        self._cmd_generation: dict[str, int] = {}

    # ------------------------------------------------------------------ wiring
    def add_listener(self, cb: Listener) -> Callable[[], None]:
        self._listeners.append(cb)
        return lambda: self._listeners.remove(cb)

    def touch(self) -> None:
        """Note that the unit is alive (any N2K traffic from its address, e.g. heartbeat)."""
        self.state.last_seen = time.monotonic()

    def handle_message(self, msg: N2kMessage) -> bool:
        """Feed a received message. Returns True if it was consumed by this unit."""
        if msg.source != self.address:
            return False
        self.touch()
        if msg.pgn != fp.PGN_STATUS:
            return False
        status = fp.decode_status(msg.payload)
        if status is None:
            return False
        if status.fields.get("truncated"):
            _LOG.debug("ignoring truncated status %#06x from %s", status.msg_id, self.address)
            return True
        was_on = self.state.power
        self._apply(status)
        self.state.last_seen = time.monotonic()
        if was_on is False and self.state.power:
            # Unit just came up: get a full dump (sources, names, track).
            self._spawn(self.request_status())
        self._schedule_notify()
        return True

    def _spawn(self, coro) -> None:
        try:
            task = asyncio.get_running_loop().create_task(coro)
        except RuntimeError:
            coro.close()
            return
        self._tasks.add(task)
        task.add_done_callback(self._task_done)

    def _task_done(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception():
            _LOG.debug("background task failed: %s", task.exception())

    def close(self) -> None:
        """Cancel background work (call when the unit is dropped)."""
        for task in list(self._tasks):
            task.cancel()
        if self._notify_handle:
            self._notify_handle.cancel()
            self._notify_handle = None

    def _schedule_notify(self) -> None:
        # Status arrives in bursts; coalesce listener callbacks.
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self._notify()
            return
        if self._notify_handle is None:
            self._notify_handle = loop.call_later(0.05, self._notify)

    def _notify(self) -> None:
        self._notify_handle = None
        for cb in list(self._listeners):
            try:
                cb(self)
            except Exception:  # noqa: BLE001
                _LOG.exception("listener failed")

    # ------------------------------------------------------------------ state
    def _apply(self, m: fp.StatusMessage) -> None:
        s, f = self.state, m.fields
        match m.kind:
            case fp.Status.POWER:
                s.power = f["on"]
            case fp.Status.UNIT_NAME:
                s.name = f["name"]
            case fp.Status.NETWORK_INFO if f.get("ip"):
                s.ip = f["ip"]
            case fp.Status.MUTE:
                s.muted = f["muted"]
            case fp.Status.SOURCE_COUNT:
                s.source_count = f["count"]
            case fp.Status.SOURCE:
                s.sources[f["source_id"]] = Source(f["source_id"], f["name"], f["source_type"], f["flags"])
                if s.current_source_id != f["current_source_id"]:
                    s.current_source_id = f["current_source_id"]
            case fp.Status.VOLUME:
                for z, v in zip(s.zones, f["zones"], strict=False):
                    z.volume = v
                s.volumes_known = True
            case fp.Status.ZONE_NAME if f["zone"] < len(s.zones):
                s.zones[f["zone"]].name = f["name"]
            case fp.Status.TONE if f["zone"] < len(s.zones):
                z = s.zones[f["zone"]]
                z.bass, z.mid, z.treble = f["bass"], f["mid"], f["treble"]
            case fp.Status.BALANCE if f["zone"] < len(s.zones):
                s.zones[f["zone"]].balance = f["value"]
            case fp.Status.TRACK_INFO:
                t = self._track_for(f["source_id"])
                t.play_status = f["play_status"]
                t.length_ms, t.position_ms = f["length_ms"], f["position_ms"]
                t.position_updated = time.monotonic()
            case fp.Status.TRACK_PROGRESS:
                t = self._track_for(f["source_id"])
                t.position_ms, t.position_updated = f["position_ms"], time.monotonic()
            case fp.Status.TRACK_TITLE:
                self._track_for(f["source_id"]).title = f["text"]
            case fp.Status.TRACK_ARTIST:
                self._track_for(f["source_id"]).artist = f["text"]
            case fp.Status.TRACK_ALBUM:
                self._track_for(f["source_id"]).album = f["text"]
            case fp.Status.TUNER:
                s.tuner_frequency_hz, s.tuner_text = f["frequency_hz"], f["text"]
            case fp.Status.SETTING | fp.Status.SETTINGS:
                s.settings.update(f["settings"])
            case fp.Status.CAPABILITIES:
                s.zone_capabilities = f["zones"]

    def _track_for(self, source_id: int) -> Track:
        # Track messages carry their own source id; a new source resets metadata.
        if self.state.track.source_id != source_id:
            self.state.track = Track(source_id=source_id)
        return self.state.track

    # ------------------------------------------------------------------ zones
    # Fusion setting ids "Zone N Enabled" for zones 2..4 (zone 1 always exists).
    _ZONE_ENABLED_SETTING = {1: 3, 2: 4, 3: 5}

    @property
    def zones(self) -> list[Zone]:
        """The zones this unit actually has and has enabled (0-based ``Zone.index``).

        Uses the unit's capability report when it sent one: a zone with capabilities exists,
        unless its "Zone N Enabled" setting says it is switched off (a unit can take many
        minutes to send its settings, or not send them). Without a capability report, a zone
        counts only once its setting enables it, so smaller models never show phantom zones.
        """
        s = self.state
        out = [s.zones[0]]
        for z in (1, 2, 3):
            enabled = s.settings.get(self._ZONE_ENABLED_SETTING[z])
            if s.zone_capabilities is not None:
                if s.zone_capabilities[z] and enabled != 0:
                    out.append(s.zones[z])
            elif enabled:
                out.append(s.zones[z])
        return out

    # ------------------------------------------------------------------ commands
    # The stereo confirms most commands with a status message. Over a lossy link (gateways
    # drop frames) a command can vanish, so wait for the confirming state and resend once
    # or twice. Commands without an observable result are sent once.
    confirm_timeout = 2.5
    confirm_attempts = 3

    async def _send(self, payload: bytes) -> None:
        await self.transport.send(fp.PGN_COMMAND, payload, destination=self.address, priority=3)

    async def _send_confirmed(self, payload: bytes, done: Callable[[UnitState], bool],
                              kind: str | None = None) -> bool:
        """Send ``payload`` until ``done(state)`` holds.

        A newer command of the same ``kind`` (e.g. volume while a slider is dragged)
        supersedes this one: it stops resending and returns False without raising.
        Raises CommandNotConfirmed if the unit never reports the requested state.
        """
        kind = kind or payload[2:4].hex()
        gen = self._cmd_generation[kind] = self._cmd_generation.get(kind, 0) + 1
        if done(self.state):
            return True
        loop = asyncio.get_running_loop()
        for _ in range(self.confirm_attempts):
            if self._cmd_generation.get(kind) != gen:
                return False
            await self._send(payload)
            deadline = loop.time() + self.confirm_timeout
            while loop.time() < deadline:
                if done(self.state):
                    return True
                if self._cmd_generation.get(kind) != gen:
                    return False
                await asyncio.sleep(0.05)
        raise CommandNotConfirmed(f"unit {self.address} did not confirm {payload.hex()}")

    async def request_status(self) -> None:
        await self._send(fp.request_status())

    async def set_power(self, on: bool) -> bool:
        return await self._send_confirmed(fp.set_power(on), lambda s: s.power is on)

    async def set_mute(self, muted: bool) -> bool:
        return await self._send_confirmed(fp.set_mute(muted), lambda s: s.muted is muted)

    async def set_zone_volume(self, zone: int, volume: int) -> bool:
        volume = max(0, min(MAX_VOLUME, volume))
        return await self._send_confirmed(fp.set_zone_volume(zone, volume),
                                          lambda s: s.zones[zone].volume == volume, f"zone{zone}")

    async def set_all_volumes(self, volumes: list[int]) -> bool:
        want = [max(0, min(MAX_VOLUME, v)) for v in (list(volumes) + [0, 0, 0, 0])[:4]]
        return await self._send_confirmed(fp.set_all_volumes(want),
                                          lambda s: [z.volume for z in s.zones] == want, "volume")

    async def select_source(self, source_id: int) -> bool:
        return await self._send_confirmed(fp.set_source(source_id),
                                          lambda s: s.current_source_id == source_id)

    async def media(self, command: fp.MediaCmd) -> bool:
        sid = self.state.current_source_id
        if sid is None:
            raise RuntimeError("current source unknown; request_status first")
        want = {fp.MediaCmd.PLAY: fp.PlayStatus.PLAYING, fp.MediaCmd.PAUSE: fp.PlayStatus.PAUSED}
        if command in want:
            target = want[command]
            return await self._send_confirmed(
                fp.media(sid, command),
                lambda s: s.track.source_id == sid and s.track.play_status == target)
        await self._send(fp.media(sid, command))  # next/prev: no reliable confirmation
        return True

    async def play(self) -> bool:
        return await self.media(fp.MediaCmd.PLAY)

    async def pause(self) -> bool:
        return await self.media(fp.MediaCmd.PAUSE)

    async def next_track(self) -> bool:
        return await self.media(fp.MediaCmd.NEXT)

    async def previous_track(self) -> bool:
        return await self.media(fp.MediaCmd.PREV)

    async def set_eq(self, zone: int, bass: int, mid: int, treble: int) -> bool:
        return await self._send_confirmed(
            fp.set_eq(zone, bass, mid, treble),
            lambda s: (s.zones[zone].bass, s.zones[zone].mid, s.zones[zone].treble) == (bass, mid, treble))

    async def tune_fm(self, frequency_hz: int) -> None:
        await self._send(fp.tune(True, frequency_hz))
