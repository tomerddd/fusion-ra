"""Direct control of Fusion Marine Audio (Garmin) stereos over NMEA 2000 gateways."""

from .device import Capability, FusionUnit, Source, Track, UnitState, Zone
from .errors import CommandNotConfirmed, FusionConnectionError, FusionError, TransmitError
from .network import FusionNetwork
from .protocol.fusion import MediaCmd, PlayStatus, SourceType
from .protocol.n2k import N2kMessage, ProductInfo
from .transport.base import FrameTransport, MessageTransport
from .transport.n2k_bridge import N2kMessageTransport
from .transport.ydraw import YDRawTcpTransport

__version__ = "0.2.2"

__all__ = [
    "Capability", "CommandNotConfirmed", "FrameTransport", "FusionConnectionError", "FusionError",
    "FusionNetwork", "FusionUnit", "MediaCmd", "MessageTransport", "N2kMessage", "N2kMessageTransport",
    "PlayStatus", "ProductInfo", "Source", "SourceType", "TransmitError", "Track", "UnitState",
    "YDRawTcpTransport", "Zone", "__version__",
]


def connect_ydraw(host: str, port: int = 1458) -> FusionNetwork:
    """Convenience: a FusionNetwork over a Yacht Devices RAW TCP gateway (call ``start()``)."""
    return FusionNetwork(N2kMessageTransport(YDRawTcpTransport(host, port)))
