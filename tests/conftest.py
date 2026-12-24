"""Minimal stand-ins for the Music Assistant modules the provider imports.

The provider runs inside Music Assistant, which is not a test dependency. These stubs carry only
what ``fusion/zone.py`` and ``fusion/player.py`` use, so their own logic can be tested.
"""

import logging
import sys
import types
from enum import Enum
from pathlib import Path


def _module(name, **attrs):
    mod = types.ModuleType(name)
    mod.__dict__.update(attrs)
    sys.modules[name] = mod


def _enum(name, *members):
    return Enum(name, {m: m.lower() for m in members})


class DeviceInfo:
    def __init__(self, **kw):
        self.__dict__.update(kw)
        self.identifiers = {}

    def add_identifier(self, kind, value):
        self.identifiers[kind] = value


class Record:
    def __init__(self, **kw):
        self.__dict__.update(kw)


class PlayerProtocol:
    _attr_name = None

    def __init__(self, provider, protocol_id):
        self.provider, self.protocol_id = provider, protocol_id
        self.mass = provider.mass
        self.logger = logging.getLogger("test")
        self.player = None

    @property
    def display_name(self):
        return self._attr_name or self.protocol_id

    @property
    def available_for_playback(self):
        return self._attr_available

    def update_state(self):
        pass

    def get_config_value(self, _key, default=None):
        return default


if "music_assistant" not in sys.modules:
    for pkg in ("music_assistant", "music_assistant.helpers", "music_assistant.models",
                "music_assistant_models"):
        _module(pkg, __path__=[])
    _module("music_assistant.constants", MAIN_ZONE="main")
    _module("music_assistant.helpers.util", is_valid_mac_address=lambda m: bool(m))
    _module("music_assistant.models.player_protocol", PlayerProtocol=PlayerProtocol)
    _module("music_assistant_models.config_entries", ConfigEntry=Record)
    _module("music_assistant_models.player", DeviceInfo=DeviceInfo, PlayerMedia=Record, PlayerSource=Record)
    _module("music_assistant_models.errors", PlayerCommandFailed=type("PlayerCommandFailed", (Exception,), {}),
            PlayerUnavailableError=type("PlayerUnavailableError", (Exception,), {}))
    _module("music_assistant_models.enums",
            ConfigEntryType=_enum("ConfigEntryType", "INTEGER"),
            IdentifierType=_enum("IdentifierType", "MAC_ADDRESS", "IP_ADDRESS", "SERIAL_NUMBER", "ZONE"),
            MediaType=_enum("MediaType", "TRACK", "RADIO", "UNKNOWN"),
            PlaybackState=_enum("PlaybackState", "IDLE", "PLAYING", "PAUSED"),
            PlayerFeature=_enum("PlayerFeature", "POWER", "VOLUME_SET", "VOLUME_MUTE", "PAUSE",
                                "NEXT_PREVIOUS", "SELECT_SOURCE", "SET_MEMBERS"),
            ProtocolRole=_enum("ProtocolRole", "CONTROL", "NATIVE"))

# The provider package without its __init__, which needs the whole of Music Assistant.
_module("fusion", __path__=[str(Path(__file__).parent.parent / "fusion")])
