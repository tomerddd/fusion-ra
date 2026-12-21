"""Setup flow: ask for the NMEA 2000 gateway, verify it carries a Fusion stereo, then create."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import TYPE_CHECKING

from music_assistant.models.setup_flow import SetupFlowError
from music_assistant_models.config_entries import ConfigEntry
from music_assistant_models.enums import ConfigEntryType

from fusion_ra.network import FusionNetwork
from fusion_ra.transport.n2k_bridge import N2kMessageTransport
from fusion_ra.transport.ydraw import YDRawTcpTransport

from .constants import CONF_HOST, CONF_PORT, DEFAULT_PORT

if TYPE_CHECKING:
    from music_assistant.models.setup_flow import SetupSession

_ENTRIES = (
    ConfigEntry(key=CONF_HOST, type=ConfigEntryType.STRING, required=True),
    ConfigEntry(key=CONF_PORT, type=ConfigEntryType.INTEGER, required=True, default_value=DEFAULT_PORT),
)


async def _probe(host: str, port: int) -> str | None:
    """Return None if a Fusion unit answers through the gateway, else an error slug."""
    net = FusionNetwork(N2kMessageTransport(YDRawTcpTransport(host, port, reconnect_delay=1)))
    try:
        await net.start()
        for _ in range(100):  # up to 10 s
            # a unit sending status, or any device claiming Fusion as manufacturer
            # (a stereo that is switched off still claims its address)
            if net.units or net.fusion_addresses:
                return None
            await asyncio.sleep(0.1)
        return "no_fusion_unit" if net.connected else "cannot_connect"
    finally:
        await net.stop()


async def run_setup(session: SetupSession) -> None:
    """Collect and verify the gateway address, then create the provider."""
    errors: dict[str, str | SetupFlowError] | None = None
    data = dict(session.context.setup_data)
    while True:
        entries = [replace(e, value=data.get(e.key, e.default_value)) for e in _ENTRIES]
        submitted = await session.form(entries, step_id="user", errors=errors, last_step=True)
        data.update(submitted)
        if problem := await _probe(str(data[CONF_HOST]), int(data.get(CONF_PORT) or DEFAULT_PORT)):
            errors = {"base": problem}
            continue
        try:
            await session.finish(data)
            return
        except SetupFlowError as err:
            errors = {"base": err}
