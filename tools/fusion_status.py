"""Print live Fusion unit state:  python tools/fusion_status.py HOST [PORT] [ADDR] [SECONDS]"""
import asyncio
import sys

from fusion_ra.device import FusionUnit
from fusion_ra.protocol.fusion import PlayStatus, SourceType
from fusion_ra.transport.n2k_bridge import N2kMessageTransport
from fusion_ra.transport.ydraw import YDRawTcpTransport


async def main(host, port=1458, addr=10, secs=6.0):
    t = N2kMessageTransport(YDRawTcpTransport(host, port))
    unit = FusionUnit(t, addr)
    t.on_message = unit.handle_message
    await t.start()
    for _ in range(50):
        if t.connected: break
        await asyncio.sleep(0.1)
    await unit.request_status()
    await asyncio.sleep(secs)
    await t.stop()
    s = unit.state
    print(f"{s.name!r} ip={s.ip} power={s.power} muted={s.muted} sources={len(s.sources)}/{s.source_count}")
    cur = s.current_source
    print("current source:", cur and f"{cur.id} {cur.name} ({SourceType(cur.type).name})")
    print("sources:", {k: v.name for k, v in sorted(s.sources.items())})
    for z in s.zones: print(f"  zone{z.index+1} {z.name:8} vol={z.volume:2} eq={z.bass}/{z.mid}/{z.treble} bal={z.balance}")
    tr = s.track
    print(f"track: {PlayStatus(tr.play_status).name} '{tr.title}' / '{tr.artist}' / '{tr.album}' {tr.position_ms/1000:.0f}/{tr.length_ms/1000:.0f}s")
    if s.tuner_frequency_hz: print("tuner:", s.tuner_frequency_hz, s.tuner_text)

if __name__ == "__main__":
    a = sys.argv[1:]
    asyncio.run(main(a[0], *(int(x) for x in a[1:3]), *(float(x) for x in a[3:4])))
