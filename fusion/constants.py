"""Constants for the Fusion provider."""

CONF_HOST = "host"
CONF_PORT = "port"
DEFAULT_PORT = 1458
FUSION_MAX_VOLUME = 24
STALE_AFTER = 120  # seconds without any traffic from a unit -> unavailable
REFRESH_AFTER = 45  # seconds of silence before we ask the unit for its status
DEFAULT_REJOIN_LEVEL = 6  # of 24: the level a zone joins at when it has no remembered level
CONF_AUTO_OFF = "auto_power_off_minutes"
DEFAULT_AUTO_OFF = 15  # minutes on without playing before the unit is switched off; 0 = never
POWER_OFF_WINDOW = 30  # seconds MA may take from issuing a power off to the unit being off
