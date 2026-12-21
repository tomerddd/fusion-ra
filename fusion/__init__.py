"""Fusion Marine Audio (Garmin) stereo control provider for Music Assistant.

Talks to Fusion stereos over NMEA 2000 (Fusion PGN 126720/130820) through a network gateway,
using the fusion-ra library. It adds a CONTROL protocol to the stereo's existing AirPlay player:
power, per-zone volume, mute, Fusion source selection, transport and now-playing for the
stereo's own sources (Bluetooth, FM, Aux, ...).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .provider import FusionProvider

if TYPE_CHECKING:
    from music_assistant.mass import MusicAssistant
    from music_assistant.models import ProviderInstanceType
    from music_assistant_models.config_entries import ProviderConfig
    from music_assistant_models.provider import ProviderManifest

SUPPORTED_FEATURES: set = set()


async def setup(
    mass: MusicAssistant, manifest: ProviderManifest, config: ProviderConfig
) -> ProviderInstanceType:
    """Initialize provider(instance) with given configuration."""
    return FusionProvider(mass, manifest, config, SUPPORTED_FEATURES)
