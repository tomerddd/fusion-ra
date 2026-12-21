"""Fusion proprietary NMEA 2000 messages.

Commands:  PGN 126720 (addressed), payload = A3 99 <msg id u16 LE> <fields>
Status:    PGN 130820 (broadcast),  payload = A3 99 <msg id u16 LE, 0x8000 | n> <fields>

Field layouts follow the canboat database (Apache-2.0), verified against an MS-RA770.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from enum import IntEnum
from typing import Any

PGN_COMMAND = 126720
PGN_STATUS = 130820
HEADER = b"\xa3\x99"  # manufacturer 419 (Fusion), reserved 0b11, industry 4 (marine)


class Cmd(IntEnum):
    REQUEST_STATUS = 1
    SET_SOURCE = 2
    MEDIA = 3
    TUNER = 5
    MENU_ACTION = 9
    SET_SETTING = 15
    SET_MUTE = 17
    SET_BALANCE = 18
    SET_SUBLEVEL = 20
    SET_EQ = 22
    SET_VOLUME_LIMIT = 23
    SET_ZONE_VOLUME = 24
    SET_ALL_VOLUMES = 25
    POWER = 28
    SET_DEVICE_NAME = 29
    SET_ZONE_NAME = 34
    SET_LOUDNESS = 54


class Status(IntEnum):
    API_VERSION = 0x8001
    SOURCE = 0x8002
    SOURCE_COUNT = 0x8003
    TRACK_INFO = 0x8004
    TRACK_TITLE = 0x8005
    TRACK_ARTIST = 0x8006
    TRACK_ALBUM = 0x8007
    TRACK_PROGRESS = 0x8009
    TUNER = 0x800B
    SETTING = 0x8014
    SETTINGS = 0x8015
    MUTE = 0x8017
    BALANCE = 0x8018
    LOW_PASS_FILTER = 0x8019
    SUBLEVELS = 0x801A
    TONE = 0x801B
    VOLUME_LIMITS = 0x801C
    VOLUME = 0x801D
    CAPABILITIES = 0x801E
    POWER = 0x8020
    UNIT_NAME = 0x8021
    ZONE_NAME = 0x802D
    MULTIROOM = 0x8038
    MULTIROOM_STATUS = 0x8039
    LOUDNESS = 0x803F
    NETWORK_INFO = 0x4010  # not in canboat; observed to carry the unit's IPv4 at bytes 3..6


class SourceType(IntEnum):
    AM = 0
    FM = 1
    AUX = 2
    SIRIUS = 3
    IPOD = 4
    USB = 5
    DVD = 6
    VHF = 7
    INVALID = 8
    MTP = 9
    BLUETOOTH = 10
    ARC = 11
    ANDROID = 12
    PANDORA = 13
    DAB = 14
    AIRPLAY = 15
    UPNP = 16
    UNKNOWN = 17


class PlayStatus(IntEnum):
    INVALID = 0
    PLAYING = 1
    PAUSED = 2
    STOPPED = 3
    SKIP_FORWARD = 4
    SKIP_REWIND = 5


class MediaCmd(IntEnum):
    PLAY = 1
    PAUSE = 2
    NEXT = 4
    PREV = 6


ON, OFF = 1, 2  # power / mute encoding


# --------------------------------------------------------------------------- commands
def _cmd(cmd: Cmd, body: bytes = b"") -> bytes:
    return HEADER + struct.pack("<H", cmd) + body


def _string_lz(text: str) -> bytes:
    raw = text.encode("ascii", "replace")[:250]
    return bytes([len(raw)]) + raw + b"\x00"


def request_status() -> bytes:
    return _cmd(Cmd.REQUEST_STATUS)


def set_power(on: bool) -> bytes:
    return _cmd(Cmd.POWER, bytes([ON if on else OFF]))


def set_mute(muted: bool) -> bytes:
    return _cmd(Cmd.SET_MUTE, bytes([ON if muted else OFF]))


def set_source(source_id: int) -> bytes:
    return _cmd(Cmd.SET_SOURCE, bytes([source_id]))


def media(source_id: int, command: MediaCmd) -> bytes:
    return _cmd(Cmd.MEDIA, bytes([source_id, command]))


def set_zone_volume(zone: int, volume: int) -> bytes:
    """zone is 0-based; volume 0..24."""
    return _cmd(Cmd.SET_ZONE_VOLUME, bytes([zone, max(0, min(24, volume))]))


def set_all_volumes(volumes: list[int]) -> bytes:
    v = [max(0, min(24, x)) for x in (list(volumes) + [0, 0, 0, 0])[:4]]
    return _cmd(Cmd.SET_ALL_VOLUMES, bytes(v))


def set_eq(zone: int, bass: int, mid: int, treble: int) -> bytes:
    return _cmd(Cmd.SET_EQ, struct.pack("<Bbbb", zone, bass, mid, treble))


def set_balance(zone: int, value: int) -> bytes:
    return _cmd(Cmd.SET_BALANCE, struct.pack("<Bb", zone, value))


def set_sublevel(zone: int, level: int) -> bytes:
    return _cmd(Cmd.SET_SUBLEVEL, bytes([zone, level]))


def tune(fm: bool, frequency_hz: int) -> bytes:
    """Tune directly (tuner command 5 = Tune Direct)."""
    return _cmd(Cmd.TUNER, struct.pack("<BBI", 1 if fm else 0, 5, frequency_hz))


def set_zone_name(zone: int, name: str) -> bytes:
    return _cmd(Cmd.SET_ZONE_NAME, bytes([zone]) + _string_lz(name))


# --------------------------------------------------------------------------- status
@dataclass(frozen=True, slots=True)
class StatusMessage:
    msg_id: int
    fields: dict[str, Any]

    @property
    def kind(self) -> Status | int:
        try:
            return Status(self.msg_id)
        except ValueError:
            return self.msg_id


def _lz(buf: bytes, off: int) -> str:
    if off >= len(buf):
        return ""
    n = buf[off]
    return buf[off + 1 : off + 1 + n].split(b"\x00")[0].decode("utf-8", "replace")


def _s8(b: int) -> int:
    return b - 256 if b > 127 else b


def decode_status(payload: bytes) -> StatusMessage | None:
    """Decode a PGN 130820 payload. Returns None if it is not a Fusion message."""
    if len(payload) < 4 or payload[:2] != HEADER:
        return None
    mid = int.from_bytes(payload[2:4], "little")
    b = payload[4:]
    f: dict[str, Any] = {}
    try:
        match mid:
            case Status.API_VERSION:
                pass
            case Status.SOURCE:
                f = {"source_id": b[0], "current_source_id": b[1], "source_type": b[2],
                     "flags": b[3], "name": _lz(b, 4)}
            case Status.SOURCE_COUNT:
                f = {"count": b[0]}
            case Status.TRACK_INFO:
                flags, track, count, length, pos = struct.unpack_from("<HIIII", b, 1)
                f = {"source_id": b[0], "play_status": flags & 0x0F, "flags": flags, "track": track,
                     "track_count": count, "length_ms": length, "position_ms": pos}
            case Status.TRACK_TITLE | Status.TRACK_ARTIST | Status.TRACK_ALBUM:
                f = {"source_id": b[0], "index": struct.unpack_from("<I", b, 1)[0], "text": _lz(b, 5)}
            case Status.TRACK_PROGRESS:
                f = {"source_id": b[0], "position_ms": b[1] | b[2] << 8 | b[3] << 16}
            case Status.TUNER:
                f = {"band": b[0], "scanning": b[1], "frequency_hz": struct.unpack_from("<I", b, 2)[0],
                     "signal": b[6], "text": _lz(b, 7)}
            case Status.MUTE:
                f = {"muted": b[0] == ON}
            case Status.BALANCE:
                f = {"zone": b[0], "value": _s8(b[1])}
            case Status.LOW_PASS_FILTER:
                f = {"zone": b[0], "filter": b[1]}
            case Status.SUBLEVELS | Status.VOLUME_LIMITS | Status.VOLUME:
                f = {"zones": list(b[:4])}
            case Status.TONE:
                f = {"zone": b[0], "bass": _s8(b[1]), "mid": _s8(b[2]), "treble": _s8(b[3])}
            case Status.CAPABILITIES:
                f = {"zones": list(struct.unpack_from("<HHHH", b, 0)),
                     "global": struct.unpack_from("<H", b, 8)[0] if len(b) >= 10 else 0}
            case Status.POWER:
                f = {"on": b[0] == ON}
            case Status.UNIT_NAME:
                f = {"name": _lz(b, 0)}
            case Status.ZONE_NAME:
                f = {"zone": b[0], "name": _lz(b, 1)}
            case Status.MULTIROOM:
                f = {"enabled": b[0] == 1, "ip": ".".join(str(x) for x in b[1:5])}
            case Status.MULTIROOM_STATUS:
                f = {"available": b[0] == 1}
            case Status.SETTING:
                sid, val = struct.unpack_from("<II", b, 0)
                f = {"settings": {sid: val}}
            case Status.SETTINGS:
                count = struct.unpack_from("<I", b, 0)[0]
                pairs = {}
                for i in range(count):
                    off = 4 + i * 8
                    if off + 8 > len(b):
                        break
                    sid, val = struct.unpack_from("<II", b, off)
                    pairs[sid] = val
                f = {"settings": pairs}
            case Status.NETWORK_INFO:
                f = {"ip": ".".join(str(x) for x in b[3:7])} if len(b) >= 7 else {}
            case _:
                f = {"raw": b.hex()}
    except (IndexError, struct.error):
        f = {"raw": b.hex(), "truncated": True}
    return StatusMessage(mid, f)
