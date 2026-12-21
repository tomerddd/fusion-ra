"""Live end-to-end test of the Fusion provider through the Music Assistant API (reversible)."""
import os

MA_API = os.environ.get("MA_API", "./ma_api.sh")  # helper: ma_api.sh COMMAND ARGS_JSON -> JSON
P_ENV = os.environ.get("MA_PLAYER_ID")
import json
import subprocess
import time

if not P_ENV:
    raise SystemExit("set MA_PLAYER_ID to the Music Assistant player id of the stereo")
P = P_ENV
def api(cmd, **args):
    out = subprocess.run([MA_API, cmd, json.dumps(args)], capture_output=True, text=True).stdout
    return json.loads(out) if out.strip() else None
def player():
    return next(p for p in api("players/all") if p["player_id"] == P)
def snap(p):
    return dict(power=p.get("powered"), state=p.get("playback_state"), vol=p.get("volume_level"),
                muted=p.get("volume_muted"), src=p.get("active_source"),
                zones=[o["value"] for o in p.get("options", [])])
def step(name, cmd, check, **args):
    r = api(cmd, player_id=P, **args)
    err = r.get("details") if isinstance(r, dict) and "error_code" in r else None
    t0 = time.time()
    while time.time() - t0 < 8:
        p = player()
        if check(p): break
        time.sleep(0.3)
    ok = check(p)
    print(f"{'PASS' if ok else 'FAIL'} {name:30} {time.time()-t0:4.1f}s {snap(p)}{'  ERR '+err if err else ''}", flush=True)
    time.sleep(1)
p0 = player(); s0 = snap(p0); print("start", s0)
z0 = s0["zones"]
step("zone 1 +1 (option)", "players/cmd/set_option", lambda p: snap(p)["zones"][0] == z0[0] + 1, option_key="zone1_volume", option_value=z0[0] + 1)
step("zone 1 back", "players/cmd/set_option", lambda p: snap(p)["zones"][0] == z0[0], option_key="zone1_volume", option_value=z0[0])
# Small step only: never jump the volume during live tests (people are listening).
up = min(100, s0["vol"] + 4)
step("master volume +4%", "players/cmd/volume_set", lambda p: snap(p)["vol"] != s0["vol"], volume_level=up)
step("master volume back", "players/cmd/volume_set", lambda p: snap(p)["zones"] == z0, volume_level=s0["vol"])
step("mute", "players/cmd/volume_mute", lambda p: p.get("volume_muted") is True, muted=True)
step("unmute", "players/cmd/volume_mute", lambda p: p.get("volume_muted") is False, muted=False)
step("pause", "players/cmd/pause", lambda p: p.get("playback_state") == "paused")
step("play", "players/cmd/play", lambda p: p.get("playback_state") == "playing")
step("source FM", "players/cmd/select_source", lambda p: p.get("active_source") == "1", source="1")
step("source BT", "players/cmd/select_source", lambda p: p.get("active_source") == "8", source="8")
title = lambda p: (p.get("current_media") or {}).get("title")
t0 = title(player()); print("track:", t0)
step("next track", "players/cmd/next", lambda p: title(p) not in (None, t0))
t1 = title(player())
step("previous track", "players/cmd/previous", lambda p: title(p) not in (None, t1))
print("track now:", title(player()))
step("power off", "players/cmd/power", lambda p: p.get("powered") is False, powered=False)
time.sleep(4)
step("power on", "players/cmd/power", lambda p: p.get("powered") is True, powered=True)
time.sleep(8)
print("end  ", snap(player()), title(player()))
