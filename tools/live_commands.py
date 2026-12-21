"""Live command round-trip test (reversible). python tools/live_commands.py HOST [PORT] [ADDR]"""
import asyncio
import sys
import time

from fusion_ra.device import FusionUnit
from fusion_ra.protocol.fusion import PlayStatus
from fusion_ra.transport.n2k_bridge import N2kMessageTransport
from fusion_ra.transport.ydraw import YDRawTcpTransport


async def wait_for(unit, pred, timeout=6.0):
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if pred(unit.state): return round(time.monotonic() - t0, 2)
        await asyncio.sleep(0.05)
    return None

async def step(name, unit, action, pred, timeout=6.0):
    await action()
    dt = await wait_for(unit, pred, timeout)
    print(f"{'PASS' if dt is not None else 'FAIL'} {name:32} {f'{dt:.2f}s' if dt is not None else 'no state change'}", flush=True)
    await asyncio.sleep(1.0)
    return dt is not None

async def main(host, port=1458, addr=10):
    t = N2kMessageTransport(YDRawTcpTransport(host, port))
    u = FusionUnit(t, addr); t.on_message = u.handle_message
    await t.start()
    while not t.connected: await asyncio.sleep(0.1)
    await u.request_status(); await asyncio.sleep(4)
    s = u.state
    v0, src0, ps0 = s.zones[0].volume, s.current_source_id, s.track.play_status
    print(f"start: power={s.power} zone1={v0} src={src0} play={PlayStatus(ps0).name} muted={s.muted}", flush=True)
    await step("zone1 volume +1", u, lambda: u.set_zone_volume(0, v0 + 1), lambda s: s.zones[0].volume == v0 + 1)
    await step("zone1 volume back", u, lambda: u.set_zone_volume(0, v0), lambda s: s.zones[0].volume == v0)
    await step("mute on", u, lambda: u.set_mute(True), lambda s: s.muted)
    await step("mute off", u, lambda: u.set_mute(False), lambda s: not s.muted)
    if ps0 == PlayStatus.PLAYING:
        await step("pause", u, u.pause, lambda s: s.track.play_status == PlayStatus.PAUSED)
        await step("play", u, u.play, lambda s: s.track.play_status == PlayStatus.PLAYING)
    else:
        await step("play", u, u.play, lambda s: s.track.play_status == PlayStatus.PLAYING)
        await step("pause", u, u.pause, lambda s: s.track.play_status == PlayStatus.PAUSED)
    alt = 1 if src0 != 1 else 8
    await step(f"source -> {u.state.sources[alt].name}", u, lambda: u.select_source(alt), lambda s: s.current_source_id == alt)
    await step(f"source -> {u.state.sources[src0].name}", u, lambda: u.select_source(src0), lambda s: s.current_source_id == src0)
    await step("power off", u, lambda: u.set_power(False), lambda s: s.power is False, 10)
    await asyncio.sleep(3)
    await step("power on", u, lambda: u.set_power(True), lambda s: s.power is True, 15)
    await asyncio.sleep(6)
    s = u.state
    print(f"end:   power={s.power} zone1={s.zones[0].volume} src={s.current_source_id} play={PlayStatus(s.track.play_status).name} muted={s.muted} vols={[z.volume for z in s.zones]}")
    await t.stop()

if __name__ == "__main__":
    a = sys.argv[1:]
    asyncio.run(main(a[0], *(int(x) for x in a[1:])))
