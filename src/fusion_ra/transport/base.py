"""Transport abstractions.

Two layers, so that very different links plug in:

* ``FrameTransport`` - moves raw CAN frames (N2K gateways: Yacht Devices RAW,
  Actisense, SocketCAN, ...). Wrapped by ``N2kMessageTransport`` which adds
  fast-packet handling and CAN-ID addressing.
* ``MessageTransport`` - moves whole N2K messages (PGN + payload). This is what
  ``FusionDevice`` talks to. A future Fusion-Link-over-IP transport implements
  this directly if the app protocol turns out to carry the same Fusion messages.
"""

from __future__ import annotations

import abc
from collections.abc import Callable

from ..protocol.n2k import N2kMessage

FrameCallback = Callable[[int, bytes], None]
MessageCallback = Callable[[N2kMessage], None]
ConnectionCallback = Callable[[bool], None]


class FrameTransport(abc.ABC):
    """Bidirectional raw CAN frame link to an NMEA 2000 bus."""

    def __init__(self) -> None:
        self.on_frame: FrameCallback | None = None
        self.on_connection: ConnectionCallback | None = None

    @abc.abstractmethod
    async def start(self) -> None:
        """Connect and keep the link up (reconnecting) until ``stop``."""

    @abc.abstractmethod
    async def stop(self) -> None: ...

    @abc.abstractmethod
    async def send_frame(self, can_id: int, data: bytes) -> None: ...

    @property
    @abc.abstractmethod
    def connected(self) -> bool: ...


class MessageTransport(abc.ABC):
    """Whole-message link used by FusionDevice."""

    def __init__(self) -> None:
        self.on_message: MessageCallback | None = None
        self.on_connection: ConnectionCallback | None = None

    @abc.abstractmethod
    async def start(self) -> None: ...

    @abc.abstractmethod
    async def stop(self) -> None: ...

    @abc.abstractmethod
    async def send(self, pgn: int, payload: bytes, destination: int, priority: int = 3) -> None: ...

    @property
    @abc.abstractmethod
    def connected(self) -> bool: ...
