"""NMEA 2000 framing helpers: 29-bit CAN ID packing and fast-packet (dis)assembly."""

from __future__ import annotations

from dataclasses import dataclass, field

BROADCAST = 0xFF


@dataclass(frozen=True, slots=True)
class CanId:
    priority: int
    pgn: int
    source: int
    destination: int = BROADCAST

    @classmethod
    def decode(cls, can_id: int) -> CanId:
        priority = (can_id >> 26) & 0x7
        dp = (can_id >> 24) & 0x3  # EDP + DP
        pf = (can_id >> 16) & 0xFF
        ps = (can_id >> 8) & 0xFF
        source = can_id & 0xFF
        if pf < 240:  # PDU1: PS is the destination address
            return cls(priority, (dp << 16) | (pf << 8), source, ps)
        return cls(priority, (dp << 16) | (pf << 8) | ps, source, BROADCAST)

    def encode(self) -> int:
        dp = (self.pgn >> 16) & 0x3
        pf = (self.pgn >> 8) & 0xFF
        ps = self.destination if pf < 240 else self.pgn & 0xFF
        return (self.priority & 0x7) << 26 | dp << 24 | pf << 16 | ps << 8 | (self.source & 0xFF)


@dataclass(frozen=True, slots=True)
class N2kMessage:
    pgn: int
    source: int
    destination: int
    priority: int
    payload: bytes


def split_fast_packet(payload: bytes, seq: int = 0) -> list[bytes]:
    """Split a payload (<= 223 bytes) into 8-byte fast-packet frames."""
    if len(payload) > 223:
        raise ValueError("fast-packet payload too long")
    seq = (seq & 0x7) << 5
    frames = [bytes([seq, len(payload)]) + payload[:6]]
    rest = payload[6:]
    counter = 1
    while rest:
        frames.append(bytes([seq | counter]) + rest[:7])
        rest = rest[7:]
        counter += 1
    return [f.ljust(8, b"\xff") for f in frames]


@dataclass(slots=True)
class _Partial:
    seq: int
    length: int
    expected: int
    data: bytearray = field(default_factory=bytearray)


class FastPacketAssembler:
    """Reassembles fast-packet PGNs, keyed by (pgn, source)."""

    def __init__(self, fast_pgns: set[int]) -> None:
        self._fast = fast_pgns
        self._partials: dict[tuple[int, int], _Partial] = {}

    def feed(self, can_id: int, data: bytes) -> N2kMessage | None:
        cid = CanId.decode(can_id)
        if cid.pgn not in self._fast:
            return N2kMessage(cid.pgn, cid.source, cid.destination, cid.priority, bytes(data))
        if not data:
            return None
        seq, counter = data[0] >> 5, data[0] & 0x1F
        key = (cid.pgn, cid.source, seq)  # senders may interleave messages with different seq ids
        if counter == 0:
            if len(data) < 2:
                return None
            if data[1] > 223:
                return None
            p = _Partial(seq, data[1], 1)
            p.data += data[2:8]
            self._partials[key] = p
        else:
            p = self._partials.get(key)
            if p is None or p.seq != seq or p.expected != counter:
                self._partials.pop(key, None)  # lost a frame: drop the message
                return None
            p.data += data[1:8]
            p.expected += 1
        if len(p.data) >= p.length:
            del self._partials[key]
            return N2kMessage(cid.pgn, cid.source, cid.destination, cid.priority, bytes(p.data[: p.length]))
        return None


PGN_ISO_REQUEST = 59904
PGN_ADDRESS_CLAIM = 60928
PGN_PRODUCT_INFO = 126996


@dataclass(frozen=True, slots=True)
class ProductInfo:
    model: str
    software: str
    model_version: str
    serial: str


def _n2k_str(b: bytes) -> str:
    return b.split(b"\x00")[0].split(b"\xff")[0].decode("ascii", "replace").strip(" @")


def decode_product_info(payload: bytes) -> ProductInfo | None:
    if len(payload) < 132:
        return None
    return ProductInfo(_n2k_str(payload[4:36]), _n2k_str(payload[36:68]),
                       _n2k_str(payload[68:100]), _n2k_str(payload[100:132]))


def iso_request(pgn: int) -> bytes:
    return pgn.to_bytes(3, "little")
