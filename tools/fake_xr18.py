"""XR18-simulaattori testaukseen ilman mikseriä.

Käynnistä:  python tools/fake_xr18.py   ja aseta config.toml:iin ip = "127.0.0.1".
Vastaa /xremote- ja kyselyviesteihin ja tulostaa muut viestit (paitsi
lähetystasot, joita tulee paljon; ne näkyvät yhteenvetona sekunnin välein).
"""
import asyncio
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
        elif not args:  # kysely
            v = state.get(a, 0.75 if a.endswith("fader") else 1)
            self.t.sendto(build(a, v), addr)
        else:
            state[a] = args[0]
            if "/mix/0" in a and a.endswith("/level"):
                counter["level"] += 1
            elif "-v" in sys.argv or not a.endswith("/eq/4/f"):
                print(a, args)


async def main():
    loop = asyncio.get_running_loop()
    await loop.create_datagram_endpoint(P, local_addr=("0.0.0.0" if "--any" in sys.argv else "127.0.0.1", 10024), allow_broadcast=True)
    print("Fake XR18 kuuntelee 127.0.0.1:10024")
    while True:
        await asyncio.sleep(1)
        if counter["level"]:
            print(f"  … {counter['level']} lähetystasoviestiä/s")
            counter.clear()

asyncio.run(main())
