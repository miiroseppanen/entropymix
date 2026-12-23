"""From the hand to the sound, as far as this computer goes: sends what the Play view sends when a
sound is dragged across the room, and times when the change comes out at the other end.

    python tools/latency.py          # this computer as the mixer: until the audio block is made
    python tools/latency.py --xr18   # until the message reaches the (simulated) XR18

About 30 s, silent, in a temporary folder. "first" is when the first change comes out, "over" when
the sound is louder on the side it was moved to (the hand's smoothing is in that). NOT in the
numbers, and still to be measured with a loopback cable: the browser and the screen, Wi-Fi, the
sound driver's buffer and the converter, the XR18 itself, and 3 ms of air for every metre.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import aiohttp

sys.path.insert(0, str(Path(__file__).resolve().parent))
from soak import REPO, STUB  # noqa: E402

# every block's left and right level with its time, one line each
TAP = STUB.replace("            p = float(np.abs(out).max())", '''            with open(os.environ["SOAK_OUT"] + ".lr", "a") as f:
                f.write("%.5f %.6f %.6f\\n" % (time.monotonic(), *np.sqrt((out ** 2).mean(axis=0))))
            p = float(np.abs(out).max())''')


class FakeMixer(asyncio.DatagramProtocol):
    """Just enough of an XR18, in this very process so that the clock is the same."""
    def __init__(self):
        self.seen: list[tuple[float, str, float]] = []

    def connection_made(self, t):
        self.t = t

    def datagram_received(self, data, addr):
        from pythonosc.osc_message import OscMessage
        from pythonosc.osc_message_builder import OscMessageBuilder
        now, m = time.monotonic(), OscMessage(data)
        a, p = m.address, list(m.params)
        b = OscMessageBuilder(a)
        if a == "/xinfo":
            for v in ("127.0.0.1", "FAKE-XR18", "XR18", "1.18"):
                b.add_arg(v)
        elif a.startswith("/meters") or a == "/xremote":
            return
        elif p:
            if re.match(r"/ch/01/mix/0[1-6]/level", a):
                self.seen.append((now, a[11:13], p[0]))
            return
        else:
            b.add_arg(0.75 if a.endswith("fader") else 4 if a.endswith("/tap") else 0 if "link/" in a else 1)
        self.t.sendto(b.build().dgram, addr)


def stats(v: list[float]) -> dict:
    v = sorted(1000 * x for x in v)
    return {"n": len(v), "median": round(statistics.median(v), 1), "p95": round(v[int(.95 * (len(v) - 1))], 1), "max": round(v[-1], 1)} if v else {"n": 0}


async def main(a):
    tmp = Path(tempfile.mkdtemp(prefix="entropymix-latency-"))
    (tmp / "stub").mkdir()
    (tmp / "stub" / "sounddevice.py").write_text(TAP)
    cfg = (REPO / "config.toml").read_text(encoding="utf-8")
    for pat, to in ((r'^ip = .*$', f'ip = "{"127.0.0.1" if a.xr18 else "local"}"'), (r"^port = \d+", "port = 8194"),
                    (r"^https_port = \d+", "https_port = 0"), (r"^enabled = true", "enabled = false")):
        cfg = re.sub(pat, to, cfg, count=0 if "enabled" in pat else 1, flags=re.M)
    (tmp / "config.toml").write_text(cfg, encoding="utf-8")
    env = dict(os.environ, SOAK_OUT=str(tmp / "sound.json"), PYTHONPATH=os.pathsep.join([str(tmp / "stub"), str(REPO)]))
    fake = None
    if a.xr18:
        _, fake = await asyncio.get_running_loop().create_datagram_endpoint(FakeMixer, local_addr=("127.0.0.1", 10024))
    app = subprocess.Popen([sys.executable, "-m", "entropymix", str(tmp / "config.toml")], cwd=tmp, env=env,
                           stdout=open(tmp / "log.txt", "w"), stderr=subprocess.STDOUT)
    first, over = [], []
    try:
        async with aiohttp.ClientSession() as http:
            for _ in range(60):
                await asyncio.sleep(0.5)
                try:
                    ws = await http.ws_connect("http://127.0.0.1:8194/ws", max_msg_size=0)
                    break
                except aiohttp.ClientError:
                    pass
            drain = asyncio.create_task(_drain(ws))
            await asyncio.sleep(5)

            async def say(**m):
                await ws.send_str(json.dumps(m))
            for d in range(1, 9):
                await say(type="local_mode", deck=d, mode="file") if not a.xr18 else None
            await say(type="hold", source=None)
            for i in range(1, 5):
                await say(type="set", source=i, param="mute", value=True)
            await say(type="set", source=0, param="width", value=0)
            await say(type="set", source=0, param="x", value=-.95)
            await say(type="set", source=0, param="y", value=0)
            await asyncio.sleep(2)
            x, marks = -.95, []
            await say(type="grab", source=0, x=x, y=0)
            for _ in range(a.times):
                await asyncio.sleep(.45 + .1 * (len(marks) % 7) / 7)     # not in step with the server's clock
                x = -x
                marks.append((time.monotonic(), x))
                await say(type="move", source=0, x=x, y=0)
            await asyncio.sleep(1)
            await say(type="let_go", source=0, how="home")
            await asyncio.sleep(.2)
            drain.cancel()
            await ws.close()
    finally:
        app.terminate()
        app.wait(10)
    if a.xr18:
        for t, _ in marks:
            hit = [s for s, _, _ in fake.seen if t < s < t + .4]
            if hit:
                first.append(hit[0] - t)
    else:
        lr = [tuple(map(float, ln.split())) for ln in (tmp / "sound.json.lr").read_text().splitlines()]
        for t, x in marks:
            before = [r for r in lr if t - .05 < r[0] <= t]
            r0 = sum(r[1] for r in before) / max(1e-9, sum(r[1] + r[2] for r in before))
            f = o = None
            for s, l, r in lr:
                if t < s < t + .4 and l + r > 1e-6:
                    k = l / (l + r)
                    if f is None and abs(k - r0) > .03:
                        f = s - t
                    if o is None and (k > .5) == (x < 0):
                        o = s - t
            if f:
                first.append(f)
            if o:
                over.append(o)
    print(json.dumps({"what": "to the simulated XR18" if a.xr18 else "to the audio block of this computer", "unit": "ms",
                      "first": stats(first), **({} if a.xr18 else {"over": stats(over)})}, indent=1))


async def _drain(ws):
    async for _ in ws:
        pass

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--xr18", action="store_true")
    ap.add_argument("--times", type=int, default=40)
    asyncio.run(main(ap.parse_args()))
