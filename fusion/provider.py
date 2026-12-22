"""Fusion player provider: owns the gateway link and the Fusion units on it."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any, cast

from music_assistant.helpers.util import get_primary_ip_address_from_zeroconf, is_valid_mac_address
from music_assistant.models.player_provider import PlayerProvider
from music_assistant_models.config_entries import ConfigEntry
from music_assistant_models.enums import IdentifierType
from music_assistant_models.errors import SetupFailedError
from zeroconf import ServiceStateChange

from fusion_ra.network import FusionNetwork
from fusion_ra.transport.n2k_bridge import N2kMessageTransport
from fusion_ra.transport.ydraw import YDRawTcpTransport

from .constants import CONF_HOST, CONF_PORT, DEFAULT_PORT
from .player import FusionPlayer
from .zone import FusionZonePlayer, zone_protocol_id

if TYPE_CHECKING:
    from collections.abc import Coroutine

    from zeroconf.asyncio import AsyncServiceInfo

    from fusion_ra.device import FusionUnit


class FusionProvider(PlayerProvider):
    """Fusion marine stereo control provider."""

    network: FusionNetwork | None = None
    # AirPlay receivers of Fusion units seen on mDNS: serial -> (mac, ip)
    airplay_by_serial: dict[str, tuple[str, str | None]]

    async def get_config_entries(self) -> tuple[ConfigEntry, ...]:
        """Return the config entries of this provider."""
        return ()

    async def handle_async_init(self) -> None:
        """Connect to the gateway."""
        self.airplay_by_serial = {}
        self.zone_levels: dict[str, int] = {}  # protocol id -> level of the zone before it left
        self._tasks: set[asyncio.Task] = set()
        host = cast("str | None", self.get_setup_value(CONF_HOST) or self.config.get_value(CONF_HOST))
        if not host:
            msg = "Set the NMEA 2000 gateway address in the provider settings"
            raise SetupFailedError(msg)
        port = int(self.get_setup_value(CONF_PORT) or self.config.get_value(CONF_PORT) or DEFAULT_PORT)
        transport = N2kMessageTransport(YDRawTcpTransport(host, port))
        self.network = FusionNetwork(transport)
        self.network.on_unit_added = self._on_unit_added
        self.network.on_connection = self._on_connection
        await self.network.start()

    async def unload(self, is_removed: bool = False) -> None:
        """Disconnect from the gateway."""
        for task in list(self._tasks):
            task.cancel()
        if self.network:
            await self.network.stop()
            self.network = None

    def _on_connection(self, up: bool) -> None:
        self.logger.info("Gateway link %s", "up" if up else "down")
        for protocol in self.protocols:
            if isinstance(protocol, (FusionPlayer, FusionZonePlayer)):
                protocol.refresh()

    def spawn(self, coro: Coroutine[Any, Any, None]) -> None:
        """Run a coroutine in the background, keeping a reference until it is done."""
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _on_unit_added(self, unit: FusionUnit) -> None:
        self.spawn(self._register_unit(unit))

    async def _register_unit(self, unit: FusionUnit) -> None:
        assert self.network
        # Wait for the unit's product info (its serial number, which every player id of the unit
        # is made of, so it must not change from one start to the next) and for its AirPlay
        # receiver on mDNS, whose MAC address attaches the main zone to the stereo's AirPlay player.
        info = None
        for i in range(180):
            info = self.network.product_info.get(unit.address)
            if info and info.serial in self.airplay_by_serial:
                break
            if i >= 45 and info and info.serial:
                break  # the serial is what matters; the AirPlay MAC can be added when it shows up
            if i >= 30 and i % 10 == 0 and not info:
                # Product info is a long multi-frame message: one lost frame loses it. Keep
                # asking rather than give the unit an id that changes from one start to the next.
                try:
                    await self.network.request_product_info(unit.address)
                except ConnectionError as err:
                    self.logger.debug("product info request failed: %s", err)
            await asyncio.sleep(1)
            if self.network is None:
                return  # unloaded meanwhile
        protocol_id = f"fusion_{info.serial}" if info and info.serial else f"fusion_n2k{unit.address}"
        if not (info and info.serial):
            self.logger.warning("No serial number from the unit at N2K address %s; its player ids "
                                "may change after a restart", unit.address)
        if self.get_protocol(protocol_id):
            return
        mac, ip = self.airplay_by_serial.get(info.serial if info else "", (None, None))
        player = FusionPlayer(self, protocol_id, unit, info, mac, ip or unit.state.ip)
        self.logger.info("Registering %s (N2K %s, MAC %s)", protocol_id, unit.address, mac)
        await self.mass.players.register(player)
        # Zones 2..4 as players of their own, whenever the unit reports them.
        busy = False

        async def add_zones() -> None:
            nonlocal busy
            busy = True
            try:
                for z in (zone.index for zone in unit.zones[1:]):
                    zid = zone_protocol_id(protocol_id, z)
                    if self.get_protocol(zid) or self.network is None:
                        continue
                    self.logger.info("Registering zone %s as %s", z + 1, zid)
                    await self.mass.players.register(FusionZonePlayer(
                        self, protocol_id, z, unit, info, mac, ip or unit.state.ip))
                    player.refresh()
            finally:
                busy = False

        def on_update(_unit: FusionUnit) -> None:
            if busy or self.network is None:
                return
            if any(not self.get_protocol(zone_protocol_id(protocol_id, z.index)) for z in unit.zones[1:]):
                self.spawn(add_zones())

        unit.add_listener(on_update)
        on_update(unit)

    async def on_mdns_service_state_change(
        self, name: str, state_change: ServiceStateChange, info: AsyncServiceInfo | None
    ) -> None:
        """Learn the MAC/IP of Fusion AirPlay receivers, keyed by serial number."""
        if not info or state_change == ServiceStateChange.Removed:
            return
        props = info.decoded_properties
        if (props.get("manufacturer") or "").lower() != "fusion entertainment":
            return
        serial, mac = props.get("serialNumber"), props.get("deviceid")
        if serial and mac:
            self.airplay_by_serial[serial] = (mac, get_primary_ip_address_from_zeroconf(info))
            # A unit registered before its AirPlay record showed up: add the MAC now.
            protocol = self.get_protocol(f"fusion_{serial}")
            if (protocol and is_valid_mac_address(mac)
                    and IdentifierType.MAC_ADDRESS not in protocol.device_info.identifiers):
                protocol.device_info.add_identifier(IdentifierType.MAC_ADDRESS, mac)
                protocol.update_state()
