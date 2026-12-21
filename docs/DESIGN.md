# fusion-ra design

## Goals
Full Music Assistant control of a Fusion installation: per-zone volume, mute, power, source,
transport, live now-playing. Multi-unit playback is synced by **Music Assistant** (AirPlay 2 sync
groups), **not** by Fusion PartyBus. PartyBus adds a large, audible delay and blocks AirPlay sharing.

## Reference installation (development setup)
| Unit | Model | Links | Audio target in MA | Control path |
|---|---|---|---|---|
| Main stereo | MS-RA770 (4 zones) | NMEA 2000 + LAN | AirPlay 2 (built-in MA provider) | N2K PGN 126720/130820 via a Yacht Devices YDWG-02 (dedicated RAW TCP server) |
| Zone stereo | MS-SRX400 (1 zone) | LAN only, no N2K | AirPlay 2 (built-in MA provider) | AirPlay volume only for now; power = future IP transport |
| Remote | MS-ERX400 | LAN only | - | none (PartyBus only) |
| Remote | MS-NRX300-class | NMEA 2000 | - | none; useful as a sniffing reference (sends the same 126720 commands) |

Units must **not** be PartyBus-grouped, and must not be in "Garmin Marine Network" Wi-Fi mode.

## Layers
```
fusion_ra.protocol   N2K framing + Fusion message codec (pure, no I/O)
fusion_ra.transport  MessageTransport  <- N2kMessageTransport(FrameTransport: YD RAW TCP, ...)
                                       <- (future) FusionIpTransport   (Fusion-Link/PartyBus over IP)
fusion_ra.device     FusionUnit: state model + capability flags + async commands
music_assistant provider "fusion" (CONTROL role, attaches to the unit's AirPlay player by MAC)
```

## Capability-driven units (prepared for SRX400 power)
Each `FusionUnit` declares `capabilities` (POWER, ZONE_VOLUME, MUTE, SOURCE, TRANSPORT, TONE, TUNER,
NOW_PLAYING) based on which transport reaches it. The MA provider registers one CONTROL protocol per
unit and only advertises the PlayerFeatures the unit actually has.

- RA770 over N2K: all capabilities.
- SRX400 today: no transport, so no fusion-ra unit; MA's AirPlay protocol alone drives it.
- SRX400 later: when `FusionIpTransport` exists, the same `FusionUnit` code gets POWER (+ the rest
  if the IP protocol carries the 126720/130820 messages). MA matches it to the zone
  stereo's existing AirPlay player by its MAC address. No provider changes needed.

Units are discovered from N2K (PGN 126996 product info, manufacturer 419; the 0x4010 status carries
the unit's IP) and from mDNS (`_suegrouping._tcp` / `_airplay._tcp` with manufacturer=Fusion
Entertainment, model=MS-*). Joining the two gives N2K address <-> IP <-> MAC.

## Polling
Passive listening. Send Request Status (126720 id 1) only on connect, on power-on, and when state
looks stale. Never every 10 s (that causes the playback hiccup in signalk-fusion-stereo).
