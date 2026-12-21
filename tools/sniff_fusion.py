"""Log all Fusion (manufacturer 419) traffic not from the stereo itself, plus stereo responses.
python tools/sniff_fusion.py HOST PORT SECONDS OUTFILE"""
import asyncio
import json
import sys
import time

from fusion_ra.transport.n2k_bridge import N2kMessageTransport
from fusion_ra.transport.ydraw import YDRawTcpTransport


async def main(host, port, secs, out):
    t = N2kMessageTransport(YDRawTcpTransport(host, int(port)))
    f = open(out, "a")
    def on(m):
        if m.pgn in (126720, 130820) and m.payload[:2] == b"\xa3\x99":
            rec = {"t": time.strftime("%H:%M:%S"), "src": m.source, "dst": m.destination, "pgn": m.pgn,
                   "id": hex(int.from_bytes(m.payload[2:4], "little")), "hex": m.payload.hex(" ")}
            if m.source != 10 or rec["id"] in ("0x8017", "0x801d", "0x8002", "0x8020", "0x8004"):
                f.write(json.dumps(rec) + "\n"); f.flush()
    t.on_message = on
    await t.start(); await asyncio.sleep(float(secs)); await t.stop()

if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:5]))
