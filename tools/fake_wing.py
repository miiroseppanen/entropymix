"""WING simulator: answers discovery ("WING?" on UDP 2222) and OSC on UDP 2223.

    python tools/fake_wing.py        then set [mixer] model = "wing", ip = "127.0.0.1"
Prints what EntropyMix sets (send levels summarised once a second).
"""
import asyncio
from collections import Counter
from pythonosc.osc_message import OscMessage
from pythonosc.osc_message_builder import OscMessageBuilder

state, counter = {}, Counter()


def build(addr, *args):
    b = OscMessageBuilder(addr)
    for a in args:
        b.add_arg(a)
    return b.build().dgram


class Disc(asyncio.DatagramProtocol):
    def connection_made(self, t): self.t = t
    def datagram_received(self, data, addr):
        if data.startswith(b"WING?"):
            self.t.sendto(b"WING,127.0.0.1,FAKE-WING,ngc-full,S0001,3.0.6", addr)


class Osc(asyncio.DatagramProtocol):
    def connection_made(self, t): self.t = t
    def datagram_received(self, data, addr):
        m = OscMessage(data); a, args = m.address, list(m.params)
        if a == "/?":
            self.t.sendto(build("/?", "WING,127.0.0.1,FAKE-WING,ngc-full,S0001,3.0.6"), addr)
        elif a.startswith("/*"):
            pass
        elif not args:
            v = state.get(a, 0.0)
            self.t.sendto(build(a, f"{v}", 0.75, float(v)) if a.endswith("fdr") else build(a, int(v)), addr)
        else:
            state[a] = args[0]
            if "/send/" in a and a.endswith("/lvl"):
                counter["lvl"] += 1
            else:
                print(a, args)


async def main():
    loop = asyncio.get_running_loop()
    await loop.create_datagram_endpoint(Disc, local_addr=("127.0.0.1", 2222))
    await loop.create_datagram_endpoint(Osc, local_addr=("127.0.0.1", 2223))
    print("Fake WING on 127.0.0.1:2222/2223")
    while True:
        await asyncio.sleep(1)
        if counter["lvl"]:
            print(f"  … {counter['lvl']} send levels/s"); counter.clear()

asyncio.run(main())
