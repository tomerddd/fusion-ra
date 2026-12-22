"""FusionNetwork: finds Fusion units on a MessageTransport and routes messages to them."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

from .device import FusionUnit
from .protocol import fusion as fp
from .protocol.n2k import (
    BROADCAST,
    PGN_ADDRESS_CLAIM,
    PGN_ISO_REQUEST,
    PGN_PRODUCT_INFO,
    N2kMessage,
    ProductInfo,
    decode_product_info,
    iso_request,
)
from .transport.base import MessageTransport

_LOG = logging.getLogger(__name__)
UnitCallback = Callable[[FusionUnit], None]
FUSION_MANUFACTURER = 419


class FusionNetwork:
    """Owns a transport; creates a FusionUnit for every address that sends Fusion status.

    A unit is announced through ``on_unit_added`` once its product info (model, serial) is known,
    or after a short grace period if the unit never answers the product-info request.
    """

    def __init__(self, transport: MessageTransport, addresses: set[int] | None = None) -> None:
        self.transport = transport
        self.units: dict[int, FusionUnit] = {}
        self.product_info: dict[int, ProductInfo] = {}
        self._only = addresses
        self._announced: set[int] = set()
        self._tasks: set[asyncio.Task] = set()
        # addresses whose ISO address claim says manufacturer 419 (Fusion), incl. remotes
        self.fusion_addresses: set[int] = set()
        self.on_unit_added: UnitCallback | None = None
        self.on_connection: Callable[[bool], None] | None = None
        transport.on_message = self._on_message
        transport.on_connection = self._on_connection

    async def start(self) -> None:
        await self.transport.start()

    async def stop(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        for unit in self.units.values():
            unit.close()
        await self.transport.stop()

    def _spawn(self, coro) -> None:
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    @property
    def connected(self) -> bool:
        return self.transport.connected

    def _on_connection(self, up: bool) -> None:
        if up:
            self._spawn(self._after_connect())
        if self.on_connection:
            self.on_connection(up)

    async def _after_connect(self) -> None:
        await asyncio.sleep(0.5)
        try:
            for unit in self.units.values():
                await unit.request_status()
            if not self.units:
                # Nothing known yet: ask everyone for product info; Fusion units reveal themselves.
                await self.transport.send(PGN_ISO_REQUEST, iso_request(PGN_PRODUCT_INFO), BROADCAST, 6)
        except ConnectionError:
            pass
        try:
            # who is out there (address claims reveal Fusion devices even when powered off)
            await self.transport.send(PGN_ISO_REQUEST, iso_request(PGN_ADDRESS_CLAIM), BROADCAST, 6)
        except ConnectionError:
            pass

    def _on_message(self, msg: N2kMessage) -> None:
        if msg.pgn == PGN_ADDRESS_CLAIM and len(msg.payload) >= 8:
            if (int.from_bytes(msg.payload[:8], "little") >> 21) & 0x7FF == FUSION_MANUFACTURER:
                self.fusion_addresses.add(msg.source)
            else:
                self.fusion_addresses.discard(msg.source)
        if (known := self.units.get(msg.source)) is not None and msg.pgn != fp.PGN_STATUS:
            known.touch()  # heartbeat etc. keeps a quiet unit "seen"
        if msg.pgn == PGN_PRODUCT_INFO:
            info = decode_product_info(msg.payload)
            if info:
                self.product_info[msg.source] = info
                if msg.source in self.units:
                    self._announce(msg.source)
            return
        if msg.pgn != fp.PGN_STATUS or msg.payload[:2] != fp.HEADER:
            return
        if self._only is not None and msg.source not in self._only:
            return
        unit = self.units.get(msg.source)
        if unit is None:
            unit = self.units[msg.source] = FusionUnit(self.transport, msg.source)
            _LOG.info("Fusion unit found at N2K address %s", msg.source)
            self._spawn(self._identify(msg.source))
        unit.handle_message(msg)

    async def _identify(self, address: int) -> None:
        """Ask for product info (model/serial); units may ignore requests while they check who
        is asking, and a gateway shared with other clients drops frames, so keep asking for
        about 30 s before announcing without it."""
        try:
            await self.units[address].request_status()
        except ConnectionError:
            pass
        for _ in range(12):
            if address in self.product_info:
                break
            try:
                await self.transport.send(PGN_ISO_REQUEST, iso_request(PGN_PRODUCT_INFO), address, 6)
            except ConnectionError:
                pass
            for _ in range(25):
                if address in self.product_info:
                    break
                await asyncio.sleep(0.1)
        self._announce(address)

    async def request_product_info(self, address: int) -> None:
        """Ask the unit at ``address`` for its product info (model, serial number) again."""
        await self.transport.send(PGN_ISO_REQUEST, iso_request(PGN_PRODUCT_INFO), address, 6)

    def _announce(self, address: int) -> None:
        if address in self._announced or address not in self.units:
            return
        self._announced.add(address)
        if self.on_unit_added:
            self.on_unit_added(self.units[address])
