"""A long rehearsal without anyone listening: runs entropymix as it is, plays it at random like a
restless performer and reads what came out. Silent and on its own: a stand-in sound device, or the
simulated XR18, and a temporary folder for the settings. Your own files, mixer and speakers are not used.

    python tools/soak.py                 # this computer as the mixer, 15 minutes
    python tools/soak.py --xr18          # the XR18 simulator, its network cut now and then
    python tools/soak.py --minutes 480   # a whole night

Both can run at the same time. At the end it checks that every sound got home, that no fader moved
by itself, that the program said nothing alarming, and prints the sound engine's own times. The
times are of the computer it runs on ("over" without "over_by_own_work" = something else had the processor); the sound driver and a real mixer are not part of this test.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import random
import re
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import aiohttp

REPO = Path(__file__).resolve().parents[1]
STUB = '''
"""Stands in for the sound device: asks for every block when it would be due and measures it."""
import json, os, threading, time
from types import SimpleNamespace
import numpy as np
default = SimpleNamespace(device=[0, 0])
_dev = {"name": "Nowhere", "max_output_channels": 2, "max_input_channels": 0}
def query_devices(d=None, kind=None):
    return [_dev] if d is None else _dev
class OutputStream:
    latency = 0.01
    def __init__(self, callback=None, channels=2, samplerate=48000, blocksize=256, **kw):
        self.cb, self.ch, self.dt, self.n = callback, channels, blocksize / samplerate, blocksize
        self.run = True
    def start(self):
        threading.Thread(target=self.go, daemon=True).start()
    def close(self):
        self.run = False
    def go(self):
        due, last = time.monotonic(), None
        r = dict(blocks=0, late=0, over=0, over_by_own_work=0, own_work_max_ms=0.0, peak=0.0, bad=0, silent=0, longest_silence_s=0.0)
        quiet = 0
        while self.run:
            due += self.dt
            time.sleep(max(0, due - time.monotonic()))
            late = time.monotonic() > due + 2 * self.dt          # the stand-in's own alarm clock was late
            if late:
                due = time.monotonic()
            out = np.zeros((self.n, self.ch), np.float32)
            w, c = time.perf_counter(), time.thread_time()
            self.cb(out, self.n, None, None)
            w, c = time.perf_counter() - w, time.thread_time() - c      # by the clock, and the callback's own work
            r["over"] += w > self.dt; r["over_by_own_work"] += c > self.dt; r["own_work_max_ms"] = max(r["own_work_max_ms"], round(1000 * c, 2))
            p = float(np.abs(out).max())
            r["blocks"] += 1; r["late"] += late; r["bad"] += not np.isfinite(out).all(); r["peak"] = max(r["peak"], p)
            quiet = quiet + 1 if p < 1e-6 else 0
            r["longest_silence_s"] = max(r["longest_silence_s"], round(quiet * self.dt, 2))
            if r["blocks"] % 200 == 0:
                with open(os.environ["SOAK_OUT"], "w") as f:
                    json.dump(r, f)
InputStream = OutputStream
'''


def rss(pid: int) -> int:
    """MB in use by the program and its children."""
    out = subprocess.run(["ps", "-axo", "pid=,ppid=,rss="], capture_output=True, text=True).stdout
    rows = [tuple(map(int, r.split())) for r in out.splitlines()]
    pids = {pid}
    for _ in range(4):
        pids |= {p for p, pp, _ in rows if pp in pids}
    return sum(k for p, _, k in rows if p in pids) // 1024


async def main(a):
    rnd = random.Random(a.seed)
    tmp = Path(tempfile.mkdtemp(prefix="entropymix-soak-"))
    (tmp / "stub").mkdir()
    (tmp / "stub" / "sounddevice.py").write_text(STUB)
    port = 8193 if a.xr18 else 8192
    cfg = (REPO / "config.toml").read_text(encoding="utf-8")
    cfg = re.sub(r'^ip = .*$', f'ip = "{"127.0.0.1" if a.xr18 else "local"}"', cfg, count=1, flags=re.M)
    cfg = re.sub(r"^port = \d+", f"port = {port}", cfg, count=1, flags=re.M)
    cfg = re.sub(r"^https_port = \d+", "https_port = 0", cfg, flags=re.M)
    cfg = re.sub(r"^enabled = true", "enabled = false", cfg, flags=re.M)
    (tmp / "config.toml").write_text(cfg, encoding="utf-8")
    env = dict(os.environ, SOAK_OUT=str(tmp / "sound.json"), PYTHONUNBUFFERED="1",
               PYTHONPATH=os.pathsep.join([str(tmp / "stub"), str(REPO)]))
    log = open(tmp / "log.txt", "w")
    fake = subprocess.Popen([sys.executable, str(REPO / "tools" / "fake_xr18.py")], stdout=subprocess.DEVNULL) if a.xr18 else None
    app = subprocess.Popen([sys.executable, "-m", "entropymix", str(tmp / "config.toml")], cwd=tmp, env=env, stdout=log, stderr=log)
    r = {"what": "XR18 simulator" if a.xr18 else "this computer", "minutes": a.minutes, "actions": 0, "cuts": 0, "pages": 0,
         "longest_quiet_s": 0.0, "fastest_move": 0.0, "engine": None, "mb": []}
    S: dict = {}
    trouble: list[str] = []
    try:
        async with aiohttp.ClientSession() as http:
            url = f"http://127.0.0.1:{port}/ws"
            for _ in range(60):
                await asyncio.sleep(0.5)
                try:
                    ws = await http.ws_connect(url, max_msg_size=0)
                    break
                except aiohttp.ClientError:
                    pass
            else:
                raise SystemExit(f"entropymix did not start, see {tmp / 'log.txt'}")
            last = {"rx": time.monotonic(), "eff": None}

            async def read():
                async for m in ws:
                    now, d = time.monotonic(), json.loads(m.data)
                    r["longest_quiet_s"] = max(r["longest_quiet_s"], round(now - last["rx"], 2))
                    last["rx"] = now
                    if d["type"] == "state":
                        S.clear(); S.update(d)
                    elif d["type"] == "src":
                        for i, v in d["sources"].items():
                            S["sources"][int(i)] = v
                    elif d["type"] == "motion":
                        for i, v in enumerate(d["sources"]):
                            S["sources"][i].update(v)
                        # what is heard and has a place: how fast did it move since the last message?
                        eff = [tuple(x["eff"]) if not x["tr"] and x["ev"] == 0 else None for x in S["sources"]]
                        if last["eff"] and now - last["t"] < 0.3:
                            sp = max((math.dist(p, q) / max(0.04, now - last["t"]) for p, q in zip(eff, last["eff"]) if p and q), default=0)
                            r["fastest_move"] = max(r["fastest_move"], round(sp, 2))
                        last.update(eff=eff, t=now)
                    elif d["type"] == "tx":
                        r["engine"] = d.get("engine") or r["engine"]
            reader = asyncio.create_task(read())

            async def say(**m):
                r["actions"] += 1
                await ws.send_str(json.dumps(m))
            await asyncio.sleep(3)
            if S["has_fx"]:
                await say(type="fx_add")
                await asyncio.sleep(1)
            for k in range(1, 9):                                  # the built-in loops: nothing else is needed
                await say(type="local_mode", deck=k, mode="file") if not a.xr18 else None
            for i, s in enumerate(S["sources"]):
                if s["kind"] == "in":
                    await say(type="set", source=i, param="fader", value=-8)
            await asyncio.sleep(1)
            await say(type="hold", source=None)
            homes = [(s["x"], s["y"]) for s in S["sources"]]
            for i in range(len(homes)):
                await say(type="home_set", source=i)
            await say(type="show", on=True)
            faders = [s["fader"] for s in S["sources"]]
            r["mb"].append(rss(app.pid))
            n, end, next_cut, next_mb = len(homes), time.monotonic() + 60 * a.minutes, time.monotonic() + 40, time.monotonic() + 60

            async def hand():
                """A page of its own that takes a sound, and sometimes just disappears."""
                r["pages"] += 1
                async with http.ws_connect(url, max_msg_size=0) as w:
                    i, a0, rad, sp = rnd.randrange(n), rnd.uniform(0, 7), rnd.uniform(.2, 1), rnd.uniform(-4, 4)
                    x = S["sources"][i]["eff"]
                    await w.send_str(json.dumps({"type": "grab", "source": i, "x": x[0], "y": x[1]}))
                    for k in range(rnd.randrange(10, 120)):
                        await w.send_str(json.dumps({"type": "move", "source": i, "x": rad * math.cos(a0 + sp * k / 30), "y": rad * math.sin(a0 + sp * k / 30)}))
                        await asyncio.sleep(1 / 30)
                    if rnd.random() < .8:
                        await w.send_str(json.dumps({"type": "let_go", "source": i, "how": rnd.choice(["home", "stay", "loop"])}))
                        await asyncio.sleep(.1)
            hands: set = set()
            while time.monotonic() < end:
                i = rnd.randrange(n)
                do = rnd.random()
                if do < .22 and len(hands) < 3:
                    t = asyncio.create_task(hand()); hands.add(t); t.add_done_callback(hands.discard)
                elif do < .5:
                    await say(type="shot", source=i, kind=rnd.choice(["orbit", "arc", "sweep", "bloom", "throw"]), beats=rnd.choice([2, 4, 8, 16, 32]),
                              size=rnd.uniform(.2, 1), bar=rnd.random() < .3, instead=rnd.random() < .7)
                elif do < .58:
                    await say(type="gesture_play", source=i, index=-1, loop=rnd.random() < .5, instead=True)
                elif do < .66:
                    await say(type="set", source=i, param="motion", value=rnd.choice(["orbit", "drift", "swing", "spin", "off"]))
                elif do < .72:
                    await say(type="transition", source=i, dir=rnd.choice(["in", "out"]), style="stage", beats=rnd.choice([4, 8, 16]))
                elif do < .8:
                    await say(type="set", source=i, param="width", value=round(rnd.random(), 2))
                elif do < .84:
                    await say(type="shot_size", source=i, value=rnd.random())
                elif do < .87:
                    await say(type="one")
                elif do < .89:
                    await say(type="set", source=i, param="everywhere", value=rnd.random() < .5, glide=True)
                elif do < .94:
                    await say(type="hold", source=i if rnd.random() < .7 else None)
                else:
                    await say(type="return", source=i)
                if fake and time.monotonic() > next_cut:           # the network goes and comes back
                    r["cuts"] += 1
                    fake.send_signal(signal.SIGSTOP)
                    await asyncio.sleep(rnd.choice([1.5, 4, 14]))
                    fake.send_signal(signal.SIGCONT)
                    next_cut = time.monotonic() + rnd.uniform(30, 60)
                if time.monotonic() > next_mb:
                    r["mb"].append(rss(app.pid)); next_mb += 60
                if app.poll() is not None:
                    trouble.append("the program ended"); break
                await asyncio.sleep(rnd.uniform(.1, 1.2))
            await asyncio.gather(*hands, return_exceptions=True)
            await asyncio.sleep(1)
            for i in range(n):                                     # whoever is out comes in, then everyone home
                if S["sources"][i]["tr"]:
                    await say(type="transition", source=i, dir="in", style="stage", beats=4)
            await asyncio.sleep(5)
            await say(type="return", source=None)
            await asyncio.sleep(8)
            for i, s in enumerate(S["sources"]):
                if math.dist(s["eff"], homes[i]) > .02 or s["shot"] or s["grab"] or s["motion"] != "off" or s["everywhere"]:
                    trouble.append(f"{s['name']} is not home: {s['eff']}, home {homes[i]}, {s['shot']} {s['motion']}")
                if s["fader"] != faders[i] or s["mute"]:
                    trouble.append(f"{s['name']}'s fader or mute changed by itself: {faders[i]} -> {s['fader']}")
            reader.cancel()
            await ws.close()
    finally:
        for p in (app, fake):
            if p:
                p.send_signal(signal.SIGCONT)
                p.terminate()
                p.wait(10)
    text = (tmp / "log.txt").read_text()
    trouble += sorted({ln[9:160] for ln in text.splitlines() if re.search(r"Traceback|Error|stumbled|exception", ln)})[:10]
    if not a.xr18:
        r["sound"] = json.loads((tmp / "sound.json").read_text())
        if r["sound"]["blocks"] and r["sound"]["longest_silence_s"] > 5:
            trouble.append("the sound was silent for a while")
        if r["sound"]["over_by_own_work"]:
            trouble.append("the sound engine needed more time than a block has")
        if r["sound"]["bad"] or r["sound"]["peak"] > 0.98:
            trouble.append("bad numbers or an overshoot in the sound")
    r["mb"] = {"start": r["mb"][0], "end": r["mb"][-1], "most": max(r["mb"])}
    r["trouble"] = trouble
    print(json.dumps(r, indent=1, ensure_ascii=False))
    print("log:", tmp / "log.txt")
    return 1 if trouble else 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--minutes", type=float, default=15)
    ap.add_argument("--xr18", action="store_true")
    ap.add_argument("--seed", type=int, default=1)
    sys.exit(asyncio.run(main(ap.parse_args())))
