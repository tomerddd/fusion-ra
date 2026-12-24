# Changelog

## 0.2.4

### Music Assistant provider
- **Zones switch off and on.** A zone reads as off when the stereo is off or its level is 0, instead
  of always on. Switching a zone off remembers its level and sets it to 0; switching it on restores
  the level, and switches the stereo on if it is off (its other zones with a level come back too:
  the stereo has one power switch).
- **Fixed:** switching the stereo off from Music Assistant while it played in several zones silenced
  a zone, moved the music to that zone's queue and left the stereo on ("does not support group
  commands"). The zones no longer take over from the main zone when it goes off.
- **Fixed:** a zone could come back silent after the stereo was switched off and on, because
  ungrouping at power off set it to 0. Zones keep their levels through off and on.

## 0.2.3

### Music Assistant provider
- **Auto power off for joined stereos:** another Fusion stereo that joined the group over AirPlay
  or DLNA (the helm's, say) leaves the group once it has played nothing for the auto power off
  time, on a timer of its own. It has no power control from here, so leaving the group is its "off".

## 0.2.2

### Music Assistant provider
- **Auto power off:** the stereo is switched off after it has been on for a while without playing
  anything (15 minutes by default; "Auto power off (minutes)" in the main player's settings, 0
  keeps it on). Playing means Music Assistant streaming to it, or the stereo reporting its media
  source as playing; radio and line inputs count as playing whenever the stereo is on.

## 0.2.1

### Music Assistant provider
- The main player is named as the stereo names zone 1 (Saloon, for example), like the other zone
  players, instead of after the unit. A zone whose name has not arrived yet reads "Zone N".

## 0.2.0

### Music Assistant provider
- **Every zone is a player.** Zone 1 stays the stereo's AirPlay player; zones 2–4 are players of
  their own, named as the stereo names them, each with its own volume. The main zone leads a native
  group of the other zones, and other speakers (another Fusion unit at the helm, for example) join
  that group over AirPlay. A zone is in the group while its volume is above 0; taking it out or
  muting it remembers its level and sets it to 0, putting it back restores it.
- **Changed:** the main player's volume and mute are zone 1's own, no longer a master level over all
  zones and no longer the unit-wide mute. Music Assistant's group volume moves all zones together.
  The per-zone volume options of the main player are replaced by the zone players.
- **Volume responds at once:** a slider shows the new level immediately and settles on the level the
  stereo reports.
- **Fixed:** AirPlay grouping was refused while the stereo played its AirPlay input, because
  firmware 6.90 of the MS-RA770 reports AirPlay as source type 17 (see below).
- **Fixed:** zones read as 0, silent and out of the group, until the stereo had reported its
  volumes. Zone players are now unavailable until the real levels are known, and the provider keeps
  asking for them.
- Player ids stay the same from one start to the next: the provider keeps asking for the unit's
  serial number for up to 3 minutes before it falls back to an id from its bus address.
- Commands the stereo confirms late are logged instead of failing.

### Library
- `Source.kind`: what a source is, by name for AirPlay and UPnP, which firmware 6.90 of the
  MS-RA770 reports as types 17 and 18 (canboat lists 15 and 16). `Source.type` keeps the raw code.
- `FusionUnit.zones` counts a zone the capability report lists unless its "Zone N Enabled" setting
  switches it off; a unit can take many minutes to send those settings, or never send them.
- `UnitState.volumes_known`: whether the zone volumes are the unit's or still the defaults.
- `YDRawTcpTransport` no longer waits for the gateway's echo by default (`confirm_tx=False`): a busy
  YDWG-02 leaves out echoes of frames it did send, and resending on a missing echo could repeat a
  command. Commands are confirmed by the state the unit reports.
- Commands wait 2.5 s per attempt for the unit's confirmation (was 1.5 s); product info is asked for
  for about 30 s (was 10 s); `FusionNetwork.request_product_info()` asks again.

## 0.1.3
- First release published from GitHub Actions via PyPI Trusted Publishing. No code changes.
