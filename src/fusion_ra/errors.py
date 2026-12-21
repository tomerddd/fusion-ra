"""Library exceptions."""


class FusionError(Exception):
    """Base class for fusion_ra errors."""


class FusionConnectionError(FusionError, ConnectionError):
    """The link to the bus/gateway is down."""


class TransmitError(FusionConnectionError):
    """The gateway did not confirm that a frame was put on the bus."""


class CommandNotConfirmed(FusionError):
    """The unit did not report the requested state after the command was resent."""
