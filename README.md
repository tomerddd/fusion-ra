# fusion-ra

Direct control of **Fusion Marine Audio** stereos (a **Garmin** brand; formerly Fusion Entertainment)
from Python and from **Music Assistant**, without
Signal K or any other middleware. fusion-ra speaks Fusion's own NMEA 2000 messages
(PGN 126720 commands, PGN 130820 status) through a network NMEA 2000 gateway.

Developed and tested on a Fusion by Garmin **Apollo MS-RA770** (4 zones) through a **Yacht Devices YDWG-02**.
Other Fusion units that speak the same N2K protocol (RA670, RA210, WB-series, ...) should work. Reports welcome.

> Independent project. Not affiliated with or endorsed by Garmin Ltd. or Fusion Entertainment.
> Fusion and Garmin are trademarks of their respective owners.

## What you get

| | |
|---|---|
| Power | on / off |
| Volume | per zone (0–24), or all zones at once |
| Mute | on / off (global on Fusion units) |
| Source | select any Fusion source (AM, FM, Bluetooth, AUX, Optical, AirPlay, UPnP, USB, ...) |
| Transport | play, pause, next, previous (media sources) |
| Live state | power, zones and their names, volumes, tone, source list, now playing (title / artist / album / position), FM frequency |

Commands are confirmed: the library waits until the stereo reports the new state and resends if it
does not (gateways occasionally drop frames).

## Music Assistant provider

`fusion/` is a [Music Assistant](https://music-assistant.io) 2.11+ player provider, available in the
MA **community catalog** (Settings → Marketplace → enable the community catalog → *Fusion Marine Audio (Garmin)*).

**Every zone is a player.** A Fusion unit plays one source in all its zones and can only set each
zone's volume, so the provider follows Music Assistant's pattern for multi-zone devices:

- **Zone 1** (the main zone) is the stereo's existing AirPlay player: the provider attaches a
  *control* protocol to it, matched by the unit's serial number and MAC address. It also controls
  what applies to the whole unit: power, Fusion source, transport and now-playing for the stereo's
  own sources (Bluetooth, FM, ...).
- **Zones 2–4** are players of their own, named as the stereo names them, each with its own volume.
- The main zone **leads a group of the other zones**. A zone is in the group while its volume is
  above 0: taking it out (or muting it) remembers its level and sets it to 0, putting it back
  restores the level. Fusion has no per-zone mute or power, so this is what "off" means for a zone.
- **Power.** The main zone's power is the stereo's. Switching another zone off sets it to 0;
  switching it on restores its level, and switches the stereo on if needed, which also brings back
  the other zones that have a level. With the stereo off every zone is off and keeps its level.
- **Other speakers join the same group over AirPlay**, for example a second Fusion unit such as an
  SRX400 at the helm, in sync with the zones. Keep the units *un-grouped* in Fusion PartyBus.
- **Volume responds at once.** A slider shows the new level immediately while the command goes to
  the stereo; once the stereo reports, the player shows its real level (which differs only if the
  command failed or the stereo settled elsewhere).
- **Auto power off.** The stereo switches off (all its zones) after it has been on for a while
  without playing anything: 15 minutes by default, set in the main player's settings, 0 to keep it
  on. Radio and line inputs count as playing whenever the stereo is on.

A zone player can not be played to on its own (it has no audio path of its own): play on the
stereo and choose the zones by grouping them.

Setup asks for the gateway address and checks that a Fusion unit is reachable. Use
*Reconfigure* on the provider to change it later.

## Gateway setup (Yacht Devices YDWG-02 / YDEN-02)

In the gateway's web UI, enable a spare **Server**: **TCP**, **NMEA 2000 (RAW)**,
**Bidirectional**, on a free port (e.g. `1458`).

**Give fusion-ra a server of its own, and keep it the only client.** When several clients share
one TCP server, a YDWG-02 loses frames: the stereo's status messages span several CAN frames, and
losing one loses the message (volumes, product info), so the state goes stale. A second program that
also talks to the stereo (a second Music Assistant, a test setup) gets a server and port of its own.

fusion-ra sends each frame once and confirms a command by the state the stereo reports, resending
only commands that are safe to repeat. It does not rely on the gateway's echo of transmitted
frames, which a busy YDWG-02 often leaves out even for frames it did send.

## Library usage

```python
import asyncio
from fusion_ra import connect_ydraw

async def main():
    net = connect_ydraw("192.0.2.10", 1458)
    net.on_unit_added = lambda unit: print("found", unit.state.name)
    await net.start()
    await asyncio.sleep(10)
    for unit in net.units.values():
        print(unit.state.name, [z.volume for z in unit.zones], unit.state.current_source)
        await unit.set_zone_volume(0, 8)      # zone 1 -> 8 (confirmed)
    await net.stop()

asyncio.run(main())
```

### Layout
- `fusion_ra.protocol`: N2K framing (CAN ID, fast-packet) and the Fusion message codec (pure, no I/O)
- `fusion_ra.transport`: pluggable links
  - `FrameTransport` (raw CAN frames): `YDRawTcpTransport` (Yacht Devices RAW over TCP)
  - `MessageTransport` (whole N2K messages): `N2kMessageTransport` wraps any frame transport.
    Message-level gateways (e.g. Actisense) or a future Fusion-over-IP link implement this directly.
- `fusion_ra.device`: `FusionUnit`, the live state model plus async, confirmed commands
- `fusion_ra.network`: `FusionNetwork`, which discovers Fusion units on the bus

Not yet supported: other gateways (Actisense, SocketCAN, which would need an ISO address claim),
units without NMEA 2000 (e.g. MS-SRX400, which is controllable only over Fusion's IP protocol),
seeking within a track.

## Development

```bash
pip install -e '.[test]'
pytest            # unit tests, including a fake gateway; no hardware needed
ruff check src tests tools
```
`tools/` has live helpers that talk to a real gateway (status readout, command round-trip,
traffic sniffer). They send real commands to the stereo.

## Credits & license

Apache-2.0. Fusion protocol knowledge comes from
[signalk-fusion-stereo](https://github.com/sbender9/signalk-fusion-stereo) and the
[canboat](https://github.com/canboat/canboat) PGN database (both Apache-2.0). See [NOTICE](NOTICE).
