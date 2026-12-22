"""Yacht Devices RAW protocol over TCP (YDWG-02 / YDEN-02 / YDNR-02 servers).

Receive: ``hh:mm:ss.ddd R|T 1DEFFF01 b0 b1 ... b7``  (T = echo of a frame we sent)
Send:    ``1DEFFF01 b0 b1 ... b7\\r\\n``
See the YDWG-02 manual, Appendix E.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging

from ..errors import FusionConnectionError, TransmitError
from .base import FrameTransport

_LOG = logging.getLogger(__name__)


def parse_line(line: str) -> tuple[str, int, bytes] | None:
    parts = line.split()
    if len(parts) < 3 or parts[1] not in ("R", "T"):
        return None
    try:
        return parts[1], int(parts[2], 16), bytes(int(b, 16) for b in parts[3:11])
    except ValueError:
        return None


def format_line(can_id: int, data: bytes) -> bytes:
    return (f"{can_id:08X} " + " ".join(f"{b:02X}" for b in data) + "\r\n").encode()


class YDRawTcpTransport(FrameTransport):
    def __init__(self, host: str, port: int = 1458, reconnect_delay: float = 5.0,
                 confirm_tx: bool = False, tx_timeout: float = 0.6, tx_attempts: int = 4,
                 idle_timeout: float = 90.0) -> None:
        super().__init__()
        self.host, self.port = host, port
        self._delay = reconnect_delay
        self._writer: asyncio.StreamWriter | None = None
        self._task: asyncio.Task | None = None
        self._lock = asyncio.Lock()
        self.ignore_echo = True
        # The gateway can echo ("T") frames it put on the bus, with the source address rewritten
        # to its own. A YDWG-02 shared by two clients echoed only 3 of 10 frames while the stereo
        # answered nearly all of them, so a missing echo does not mean a lost frame, and resending
        # on it can repeat a command (two "next track"s). By default frames are sent once and
        # FusionUnit confirms commands by the state the unit reports, resending only those that
        # are safe to repeat. confirm_tx=True waits for the echo and resends, for gateways
        # whose echo is reliable.
        self.confirm_tx = confirm_tx
        self._tx_timeout = tx_timeout
        self._tx_attempts = tx_attempts
        self._pending: tuple[int, bytes, asyncio.Future[None]] | None = None
        self.stats = {"tx": 0, "tx_retries": 0, "tx_failed": 0}
        self._echo_seen = False  # gateways configured without echo never confirm
        self._unconfirmed_streak = 0
        self._idle_timeout = idle_timeout

    @property
    def connected(self) -> bool:
        return self._writer is not None and not self._writer.is_closing()

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name=f"ydraw-{self.host}:{self.port}")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        await self._close()

    async def send_frame(self, can_id: int, data: bytes) -> None:
        if not self.connected:
            raise FusionConnectionError("YD RAW transport not connected")
        async with self._lock:
            line = format_line(can_id, data)
            confirm = self.confirm_tx
            for _attempt in range(self._tx_attempts if confirm else 1):
                if not self._writer:
                    raise FusionConnectionError("YD RAW transport not connected")
                fut: asyncio.Future[None] = asyncio.get_running_loop().create_future()
                self._pending = (can_id & ~0xFF, bytes(data), fut)
                self._writer.write(line)
                await self._writer.drain()
                if not confirm:
                    break
                try:
                    await asyncio.wait_for(fut, self._tx_timeout)
                    break
                except TimeoutError:
                    self.stats["tx_retries"] += 1
                finally:
                    self._pending = None
            else:
                self.stats["tx"] += 1
                self.stats["tx_failed"] += 1
                if not self._echo_seen:
                    self._unconfirmed_streak += 1
                    if self._unconfirmed_streak >= 3:
                        _LOG.warning("gateway %s:%s never echoes sent frames; "
                                     "sending without confirmation", self.host, self.port)
                        self.confirm_tx = False
                    return  # cannot tell; assume sent
                raise TransmitError(f"gateway did not confirm frame {can_id:08X}")
            self.stats["tx"] += 1

    async def _close(self) -> None:
        w, self._writer = self._writer, None
        if w:
            w.close()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(w.wait_closed(), timeout=2)
            if self.on_connection:
                self.on_connection(False)

    async def _run(self) -> None:
        while True:
            try:
                reader, self._writer = await asyncio.wait_for(
                    asyncio.open_connection(self.host, self.port), timeout=10
                )
                _LOG.info("connected to %s:%s", self.host, self.port)
                if self.on_connection:
                    self.on_connection(True)
                while True:
                    # The gateway streams constantly; silence means a dead link.
                    raw = await asyncio.wait_for(reader.readline(), timeout=self._idle_timeout)
                    if not raw:
                        break
                    parsed = parse_line(raw.decode("ascii", "replace"))
                    if parsed is None:
                        continue
                    if parsed[0] == "T":
                        self._echo_seen = True
                        pend = self._pending
                        if (pend and not pend[2].done() and (parsed[1] & ~0xFF) == pend[0]
                                and parsed[2] == pend[1]):
                            pend[2].set_result(None)
                        if self.ignore_echo:
                            continue
                    if self.on_frame:
                        try:
                            self.on_frame(parsed[1], parsed[2])
                        except Exception:  # noqa: BLE001 - never let a bad message drop the link
                            _LOG.exception("error handling frame %08X", parsed[1])
            except asyncio.CancelledError:
                raise
            except Exception as err:  # noqa: BLE001
                _LOG.warning("YD RAW link %s:%s down: %s", self.host, self.port, err)
            await self._close()
            await asyncio.sleep(self._delay)
