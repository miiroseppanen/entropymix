"""Selainnäkymä: HTTP + WebSocket. Avaa puhelimella http://<koneen-ip>:8080"""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

from aiohttp import web, WSMsgType

from .engine import Engine

log = logging.getLogger("web")
STATIC = Path(__file__).parent / "static"


class WebUI:
    def __init__(self, engine: Engine, port: int = 8080):
        self.engine, self.port = engine, port
        self.clients: set[web.WebSocketResponse] = set()
        self.app = web.Application()
        self.app.router.add_get("/", self.index)
        self.app.router.add_get("/ws", self.ws)
        self.app.router.add_get("/preset.scn", self.scn)

    async def index(self, request):
        return web.FileResponse(STATIC / "index.html")

    async def scn(self, request):
        """Nykyisen presetin reititys X-Air Editin .scn-tiedostona."""
        name = (self.engine.mixer_preset or "quad_sub")
        return web.Response(text=self.engine.preset_scn(), content_type="text/plain",
                            headers={"Content-Disposition": f'attachment; filename="entropymix-{name}.scn"'})

    async def ws(self, request):
        ws = web.WebSocketResponse(heartbeat=10)
        await ws.prepare(request)
        self.clients.add(ws)
        await ws.send_str(json.dumps(self.engine.state()))
        try:
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    try:
                        self.handle(json.loads(msg.data))
                    except Exception:
                        log.exception("Virheellinen viesti: %s", msg.data[:200])
        finally:
            self.clients.discard(ws)
        return ws

    def handle(self, m: dict):
        e, t = self.engine, m.get("type")
        if t == "set":
            e.set_param(int(m["source"]), m["param"], m["value"], origin="ui")
        elif t == "master":
            e.set_master(m["value"])
        elif t == "xfade":
            e.set_xfade(m["value"])
        elif t == "xf_curve":
            e.set_xf_curve(m.get("value", ""))
        elif t == "scene_save":
            e.save_scene(m.get("name", ""))
        elif t == "scene_load":
            e.load_scene(m.get("name", ""), bool(m.get("levels", False)))
        elif t == "source_add":
            e.add_source(bool(m.get("stereo", True)))
        elif t == "source_remove":
            e.remove_source(int(m["idx"]))
        elif t == "source_edit":
            e.edit_source(int(m["idx"]), m.get("name"), m.get("channels"))
        elif t == "speaker_move":
            e.move_speaker(int(m["idx"]), m["x"], m["y"])
        elif t == "speaker_edit":
            e.edit_speaker(int(m["idx"]), m.get("name"), m.get("bus"))
        elif t == "speaker_add":
            e.add_speaker(m.get("x", 0.0), m.get("y", 0.0))
        elif t == "speaker_remove":
            e.remove_speaker(int(m["idx"]))
        elif t == "layout_preset":
            e.apply_preset(m.get("name", ""))
        elif t == "mixer_preset":
            e.apply_mixer_preset(m.get("name", ""))
        elif t == "booth":
            e.set_booth(m["value"])
        elif t == "mixer_configure":
            e.configure_mixer()
        elif t == "pan":
            e.set_pan(m["param"], m["value"])
        elif t == "scene_delete":
            e.delete_scene(m.get("name", ""))

    async def start(self):
        runner = web.AppRunner(self.app)
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", self.port).start()
        asyncio.create_task(self._broadcast())
        log.info("Web UI: http://localhost:%d (or http://<this-computer-ip>:%d on a phone)", self.port, self.port)

    async def _broadcast(self):
        """Lähettää tilan 20 kertaa sekunnissa, jos jokin on muuttunut."""
        seen, last_conn = -1, None
        while True:
            await asyncio.sleep(0.05)
            conn = self.engine.xair.connected
            if self.engine.version == seen and conn == last_conn:
                continue
            seen, last_conn = self.engine.version, conn
            if not self.clients:
                continue
            data = json.dumps(self.engine.state())
            for ws in list(self.clients):
                try:
                    await ws.send_str(data)
                except Exception:
                    self.clients.discard(ws)
