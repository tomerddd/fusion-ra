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
music_assistant provider "fusion": zone 1 = CONTROL protocol on the unit's AirPlay player (by MAC),
                     zones 2..4 = NATIVE zone players (IdentifierType.ZONE)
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

## Zones as players
Music Assistant 2.11 models a multi-zone chassis as one player per zone (`IdentifierType.ZONE`,
`MAIN_ZONE` for the zone where the chassis's AirPlay/DLNA receivers play), the same pattern as its
Yamaha MusicCast and AmpliPi providers. A Fusion unit has one source for all zones and only per-zone
volume (canboat: mute and power are unit-wide), so:

- zone 1 = the CONTROL protocol on the AirPlay player, `ZONE=main`, with SET_MEMBERS;
- zones 2..4 = NATIVE protocols, `ZONE=2..4`, volume and power, no PLAY_MEDIA;
- a zone is on when the unit is on and its level is above 0. It must declare POWER: without it MA
  ignores the reported state and shows the player as always on;
- MA ungroups a player at power off (its own command, or a reported on -> off while it is grouped).
  For a zone ungrouping means level 0, so with the unit off no zone is in a group, `leave` sends
  nothing, and the main zone ignores removals while MA is switching it off. The RA770 keeps a level
  it receives while off and comes back on with it;
- MA also hands a leader's music to a member at power off. A zone can not lead, so it reports itself
  unavailable for playback during that time;
- group membership = level above 0. Leave/mute remembers the level and sets 0; join/unmute restores.
  The group state is read from the levels the unit reports, so it is right after a restart and
  after a change made on the stereo itself;
- a non-Fusion speaker joins the main zone's group over AirPlay (MA groups members without the
  group's audio protocol natively, and the others on it);
- volume is optimistic: the player shows the requested level at once, the command runs in the
  background, and the unit's report decides the final value.

Zone players stay unavailable until the unit has reported its volumes (`UnitState.volumes_known`):
before that every zone reads 0, which would show it out of its group and act on that.

## Polling
Passive listening. Send Request Status (126720 id 1) only on connect, on power-on, when state
looks stale, and every 30 s while the volumes are still unknown. Never every 10 s (that causes the playback hiccup in signalk-fusion-stereo).
