"""Constants for the Fusion provider."""

CONF_HOST = "host"
CONF_PORT = "port"
DEFAULT_PORT = 1458
FUSION_MAX_VOLUME = 24
STALE_AFTER = 120  # seconds without any traffic from a unit -> unavailable
REFRESH_AFTER = 45  # seconds of silence before we ask the unit for its status
