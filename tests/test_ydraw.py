"""YD RAW transport against a fake gateway (no hardware needed)."""

import asyncio

import pytest

from fusion_ra.errors import TransmitError
from fusion_ra.transport.ydraw import YDRawTcpTransport, format_line, parse_line

GATEWAY_ADDR = 0xB3


class FakeGateway:
    """Accepts one client; echoes sent frames as 'T' (source rewritten) unless told to drop."""

    def __init__(self, drop_first: int = 0, echo: bool = True) -> None:
        self.drop_first, self.echo = drop_first, echo
        self.received: list[str] = []
        self.writers: list[asyncio.StreamWriter] = []

    async def start(self) -> int:
        self.server = await asyncio.start_server(self._client, "127.0.0.1", 0)
        return self.server.sockets[0].getsockname()[1]

    async def _client(self, reader, writer) -> None:
        self.writers.append(writer)
        while line := await reader.readline():
            text = line.decode().strip()
            self.received.append(text)
            if self.drop_first > 0:
                self.drop_first -= 1
                continue
            if self.echo:
                can_id, *data = text.split()
                cid = (int(can_id, 16) & ~0xFF) | GATEWAY_ADDR
                writer.write(f"12:00:00.000 T {cid:08X} {' '.join(data)}\r\n".encode())
                await writer.drain()

    async def push(self, line: str) -> None:
        for w in self.writers:
            w.write(line.encode())
            await w.drain()

    async def kick(self) -> None:
        for w in self.writers:
            w.close()
        self.writers.clear()

    async def stop(self) -> None:
        await self.kick()
        self.server.close()
        await self.server.wait_closed()


async def _connected(t: YDRawTcpTransport) -> None:
    for _ in range(100):
        if t.connected:
            return
        await asyncio.sleep(0.01)
    raise AssertionError("transport did not connect")


def test_line_format_roundtrip():
    line = format_line(0x0DEF0A00, bytes([0x20, 4, 0xA3, 0x99, 1, 0, 0xFF, 0xFF])).decode()
    assert line == "0DEF0A00 20 04 A3 99 01 00 FF FF\r\n"
    assert parse_line("12:00:00.000 R " + line) == ("R", 0x0DEF0A00, bytes.fromhex("2004a3990100ffff"))
    assert parse_line("garbage") is None


@pytest.mark.asyncio
async def test_confirmed_send_and_resend_after_drop():
    gw = FakeGateway(drop_first=1)
    t = YDRawTcpTransport("127.0.0.1", await gw.start(), confirm_tx=True, tx_timeout=0.1)
    await t.start()
    await _connected(t)
    await t.send_frame(0x0DEF0A00, bytes(8))
    assert len(gw.received) == 2 and t.stats["tx_retries"] == 1
    await t.stop()
    await gw.stop()


@pytest.mark.asyncio
async def test_unconfirmed_send_raises_once_echo_is_known():
    gw = FakeGateway()
    t = YDRawTcpTransport("127.0.0.1", await gw.start(), confirm_tx=True, tx_timeout=0.05,
                          tx_attempts=2)
    await t.start()
    await _connected(t)
    await t.send_frame(0x0DEF0A00, bytes(8))  # echoed: gateway is known to echo
    gw.echo = False
    with pytest.raises(TransmitError):
        await t.send_frame(0x0DEF0A00, bytes(8))
    await t.stop()
    await gw.stop()


@pytest.mark.asyncio
async def test_gateway_without_echo_falls_back_to_unconfirmed():
    gw = FakeGateway(echo=False)
    t = YDRawTcpTransport("127.0.0.1", await gw.start(), confirm_tx=True, tx_timeout=0.02,
                          tx_attempts=1)
    await t.start()
    await _connected(t)
    for _ in range(3):
        await t.send_frame(0x0DEF0A00, bytes(8))  # no exception: echo was never seen
    assert t.confirm_tx is False
    await t.stop()
    await gw.stop()


@pytest.mark.asyncio
async def test_default_sends_once_without_waiting_for_the_echo():
    """A gateway that echoes only some frames must not turn into errors or repeated commands."""
    gw = FakeGateway(echo=False)
    t = YDRawTcpTransport("127.0.0.1", await gw.start())
    await t.start()
    await _connected(t)
    t0 = asyncio.get_running_loop().time()
    for _ in range(3):
        await t.send_frame(0x0DEF0A00, bytes(8))
    assert asyncio.get_running_loop().time() - t0 < 0.3  # no echo wait
    for _ in range(50):
        if len(gw.received) == 3:
            break
        await asyncio.sleep(0.01)
    assert len(gw.received) == 3  # each frame once, no resend
    await t.stop()
    await gw.stop()


@pytest.mark.asyncio
async def test_handler_exception_keeps_link_and_reconnects_after_drop():
    gw = FakeGateway()
    t = YDRawTcpTransport("127.0.0.1", await gw.start(), reconnect_delay=0.05)
    got: list[int] = []

    def on_frame(can_id: int, data: bytes) -> None:
        if data[0] == 0xEE:
            raise ValueError("bad message")
        got.append(can_id)

    t.on_frame = on_frame
    await t.start()
    await _connected(t)
    await gw.push("12:00:00.000 R 09F80105 EE 00 00 00 00 00 00 00\r\n")
    await gw.push("12:00:00.001 R 09F80105 01 00 00 00 00 00 00 00\r\n")
    await asyncio.sleep(0.1)
    assert got == [0x09F80105] and len(gw.writers) == 1  # same connection survived
    await gw.kick()
    await asyncio.sleep(0.3)
    await _connected(t)  # came back by itself
    await t.stop()
    await gw.stop()
