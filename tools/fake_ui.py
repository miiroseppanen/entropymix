"""Soundcraft Ui simulator: a WebSocket like the Ui's web app (3:::SETD^key^value).

    python tools/fake_ui.py [port]   then set [mixer] model = "ui24r", ip = "127.0.0.1", port = <port>
"""
import asyncio, sys
from collections import Counter
from aiohttp import web

counter = Counter()


async def ws(request):
    w = web.WebSocketResponse(); await w.prepare(request)
    await w.send_str("3:::SETD^i.0.mix^0.7647\n3:::SETD^i.0.mute^0\n3:::SETD^a.0.mix^0.7647")
    async def vu():
        while not w.closed:
            await w.send_str("3:::VU2^AAAA"); await asyncio.sleep(0.25)
    t = asyncio.create_task(vu())
    async for msg in w:
        for line in msg.data.split("\n"):
            if line == "3:::ALIVE":
                continue
            if ".aux." in line and ".value^" in line:
                counter["aux"] += 1
            else:
                print(line)
    t.cancel(); return w


async def report():
    while True:
        await asyncio.sleep(1)
        if counter["aux"]:
            print(f"  … {counter['aux']} aux send levels/s"); counter.clear()


async def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8099
    app = web.Application(); app.router.add_get("/", ws)
    r = web.AppRunner(app); await r.setup(); await web.TCPSite(r, "127.0.0.1", port).start()
    print(f"Fake Soundcraft Ui on ws://127.0.0.1:{port}/"); asyncio.create_task(report())
    await asyncio.Event().wait()

asyncio.run(main())
