"""Adapts any FrameTransport into a MessageTransport (fast-packet + addressing)."""

from __future__ import annotations

from ..protocol.n2k import CanId, FastPacketAssembler, N2kMessage, split_fast_packet
from .base import FrameTransport, MessageTransport

# PGNs we must treat as fast-packet. Others pass through as single frames.
FAST_PACKET_PGNS = {126720, 130820, 126996}


class N2kMessageTransport(MessageTransport):
    def __init__(self, frames: FrameTransport, source_address: int = 0) -> None:
        super().__init__()
        self._frames = frames
        # Gateways like the YDWG-02 rewrite the source to their own claimed
        # address, so 0 is fine there. Direct-CAN transports must claim one.
        self._src = source_address
        self._asm = FastPacketAssembler(FAST_PACKET_PGNS)
        self._seq = 0
        frames.on_frame = self._on_frame
        frames.on_connection = lambda up: self.on_connection and self.on_connection(up)

    def _on_frame(self, can_id: int, data: bytes) -> None:
        msg = self._asm.feed(can_id, data)
        if msg is not None and self.on_message:
            self.on_message(msg)

    async def start(self) -> None:
        await self._frames.start()

    async def stop(self) -> None:
        await self._frames.stop()

    @property
    def connected(self) -> bool:
        return self._frames.connected

    async def send(self, pgn: int, payload: bytes, destination: int, priority: int = 3) -> None:
        can_id = CanId(priority, pgn, self._src, destination).encode()
        if pgn in FAST_PACKET_PGNS:
            self._seq = (self._seq + 1) & 0x7
            for frame in split_fast_packet(payload, self._seq):
                await self._frames.send_frame(can_id, frame)
        else:
            await self._frames.send_frame(can_id, payload.ljust(8, b"\xff"))


__all__ = ["N2kMessageTransport", "N2kMessage"]
