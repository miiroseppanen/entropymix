"""XR18 simulator for testing without a mixer.

Start:  python tools/fake_xr18.py   and set ip = "127.0.0.1" in config.toml.
Answers /xremote and queries and prints the other messages (except send levels,
which come in large numbers; they show as a summary once a second).
"""
import asyncio
import math
import random
import struct
import sys
from collections import Counter

from pythonosc.osc_message import OscMessage
from pythonosc.osc_message_builder import OscMessageBuilder

state = {}
counter = Counter()


def build(addr, *args):
    b = OscMessageBuilder(addr)
    for a in args:
        b.add_arg(a)
    return b.build().dgram


class P(asyncio.DatagramProtocol):
    def connection_made(self, t):
        self.t = t

    def datagram_received(self, data, addr):
        m = OscMessage(data)
        a, args = m.address, list(m.params)
        if a == "/xinfo":
            self.t.sendto(build("/xinfo", "127.0.0.1", "FAKE-XR18", "XR18", "1.18"), addr)
        elif a == "/xremote":
            pass
        elif a == "/meters" and args and args[0] == "/meters/1":
            self.meter_until = asyncio.get_event_loop().time() + 10
            self.meter_addr = addr
            if not getattr(self, "meter_task", None) or self.meter_task.done():
                self.meter_task = asyncio.create_task(self.meters(addr))
        elif not args:  # kysely
            v = state.get(a, 0.75 if a.endswith("fader") else 4 if a.endswith("/tap") else 0 if "link/" in a else 1)   # post-fader, unlinked by default
            self.t.sendto(build(a, v), addr)
        else:
            state[a] = args[0]
            if "/mix/0" in a and a.endswith("/level"):
                counter["level"] += 1
            elif "-v" in sys.argv or not a.endswith("/eq/4/f"):
                print(a, args)


def f2db(f):
    return -90.0 if f <= 0.0625 else (f - 0.75) * 40 if f >= 0.5 else (f - 0.5) * 80 - 10


async def _meters(self, addr):
    """Simulates /meters/1: channels play at about -18 dBFS, buses follow the sends."""
    loop = asyncio.get_event_loop()
    while loop.time() < self.meter_until:
        t = loop.time()
        ch = [-18 + 6 * math.sin(t * (1.3 + c * 0.17)) + random.uniform(-2, 0) for c in range(16)]
        vals = ch + [-90] * 10
        for b in range(1, 7):
            p = 0.0
            for c in range(16):
                lvl = state.get(f"/ch/{c + 1:02d}/mix/{b:02d}/level", 0)
                fad = state.get(f"/ch/{c + 1:02d}/mix/fader", 0.75)
                db = ch[c] + f2db(lvl) + f2db(fad)
                p += 10 ** (db / 10)
            vals.append(10 * math.log10(p) if p > 1e-9 else -90)
        vals += [-90] * 4 + [-20, -20, -90, -90]
        blob = struct.pack(f"<i{len(vals)}h", len(vals), *[int(max(-128, min(0, v)) * 256) for v in vals])
        b = OscMessageBuilder("/meters/1"); b.add_arg(blob, "b")
        self.t.sendto(b.build().dgram, self.meter_addr)
        await asyncio.sleep(0.05)

P.meters = _meters


async def main():
    loop = asyncio.get_running_loop()
    await loop.create_datagram_endpoint(P, local_addr=("0.0.0.0" if "--any" in sys.argv else "127.0.0.1", 10024), allow_broadcast=True)
    print("Fake XR18 listening on 127.0.0.1:10024")
    while True:
        await asyncio.sleep(1)
        if counter["level"]:
            print(f"  … {counter['level']} send level messages/s")
            counter.clear()

asyncio.run(main())
