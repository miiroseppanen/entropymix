"""Browser UI: HTTP + WebSocket. On a phone open http://<computer-ip>:8080"""
from __future__ import annotations

import asyncio
import base64
import hmac
import json
import logging
import math
import shutil
import sys
import time
import socket
import ssl
import subprocess
from pathlib import Path

from aiohttp import web, WSMsgType

from .engine import Engine

log = logging.getLogger("web")
STATIC = Path(__file__).parent / "static"


def _data_uri(name: str) -> str:
    return "data:image/png;base64," + base64.b64encode((STATIC / "icons" / name).read_bytes()).decode()


def page_html() -> bytes:
    """index.html with the home-screen icon and favicon inside the page as data: URIs.
    iOS fetches apple-touch-icon on its own, without the trust the page has, so behind the
    self-signed https certificate it gets nothing and shows a plain "E"."""
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    for name in ("apple-touch-icon.png", "favicon-32.png"):
        html = html.replace(f'href="/icons/{name}"', f'href="{_data_uri(name)}"')
    return html.encode("utf-8")


def manifest_json() -> bytes:
    """The web app manifest with its icons inline, for the same reason."""
    m = json.loads((STATIC / "manifest.webmanifest").read_text(encoding="utf-8"))
    for icon in m.get("icons", []):
        src = icon.get("src", "")
        if src.startswith("/icons/"):
            icon["src"] = _data_uri(src[len("/icons/"):])
    return json.dumps(m).encode("utf-8")


class WebUI:
    def __init__(self, engine: Engine, port: int = 8080, https_port: int = 8443,
                 cert_dir: Path | None = None, pin: str = "", host: str = "0.0.0.0"):
        self.engine, self.port, self.https_port = engine, port, https_port
        self.pin, self.host = str(pin or ""), host or "0.0.0.0"
        self.cert_dir = cert_dir or Path("local")
        self.pin_path = self.cert_dir / "pin.json"     # PIN set from the UI (wins over config.toml)
        try:
            saved = json.loads(self.pin_path.read_text(encoding="utf-8"))
            if isinstance(saved, dict) and "pin" in saved:
                self.pin = str(saved["pin"] or "")
        except (OSError, ValueError):
            pass
        engine.pin_on = bool(self.pin)
        self.clients: set[web.WebSocketResponse] = set()
        self._pin_fails: dict[str, tuple[int, float]] = {}   # address -> (wrong PINs in a row, last time)
        self.app = web.Application(client_max_size=120 * 1024 * 1024)   # a deck's own file (10 min of 16-bit stereo)
        self.app.router.add_get("/", self.index)
        self.app.router.add_get("/play", self.play)   # Play: the room as an instrument
        self.app.router.add_get("/live", self.live)   # the earlier Play (v3), deck rows only
        self.app.router.add_get("/ws", self.ws)
        self.app.router.add_get("/preset.scn", self.scn)
        self.app.router.add_get("/setup.json", self.setup_json)
        self.app.router.add_get("/pinknoise.wav", self.pinknoise)
        self.app.router.add_get("/sweep.wav", self.sweep)
        self.app.router.add_post("/local/deck/{n}", self.local_deck)      # this computer: a deck's own file
        self.app.router.add_delete("/local/deck/{n}", self.local_deck)
        self.app.router.add_static("/fonts/", STATIC / "fonts")
        self.app.router.add_static("/icons/", STATIC / "icons")
        self.app.router.add_static("/images/", STATIC / "images")
        self.app.router.add_static("/js/", STATIC / "js")            # shared scripts (gesture glyphs)
        self.app.router.add_get("/manifest.webmanifest", self.manifest)
        self.app.router.add_get("/sw.js", self.sw)

    async def index(self, request):
        # the page is one ~320 kB file: gzip brings it to ~95 kB over the venue Wi-Fi
        resp = web.Response(body=page_html(), content_type="text/html",
                            charset="utf-8", headers={"Cache-Control": "no-cache"})
        resp.enable_compression()
        return resp

    async def play(self, request):
        return self._page("play.html")

    async def live(self, request):
        return self._page("live.html")

    @staticmethod
    def _page(name: str):
        """A page of its own beside the full view: only what a DJ needs mid-set; setup stays at /."""
        html = (STATIC / name).read_text(encoding="utf-8")
        html = html.replace('href="/icons/favicon-32.png"', f'href="{_data_uri("favicon-32.png")}"')
        resp = web.Response(text=html, content_type="text/html", headers={"Cache-Control": "no-cache"})
        resp.enable_compression()
        return resp

    async def manifest(self, request):
        return web.Response(body=manifest_json(), headers={"Content-Type": "application/manifest+json"})

    async def sw(self, request):
        return web.FileResponse(STATIC / "sw.js", headers={"Content-Type": "text/javascript",
                                                         "Cache-Control": "no-cache"})

    async def scn(self, request):
        """The current preset's routing as an X-Air Edit .scn file."""
        name = (self.engine.mixer_preset or "quad_sub")
        return web.Response(text=self.engine.preset_scn(), content_type="text/plain",
                            headers={"Content-Disposition": f'attachment; filename="entropymix-{name}.scn"'})

    async def setup_json(self, request):
        """The whole rig as one file (Setup → Export); Import sends it back over the socket."""
        if not self._authorized(request):
            return web.Response(status=403, text="PIN needed")
        return web.Response(text=json.dumps(self.engine.export_setup(), indent=2, ensure_ascii=False),
                            content_type="application/json",
                            headers={"Content-Disposition": 'attachment; filename="entropymix-setup.json"'})

    async def local_deck(self, request):
        """POST: 16-bit little-endian stereo PCM at 44.1 kHz (the browser decodes the file), name in
        ?name=. DELETE: back to the built-in loop. Only while this computer is the mixer."""
        if not self._authorized(request) or not self._same_origin(request):
            return web.Response(status=403, text="PIN needed")
        if self.engine.show:
            return web.Response(status=409, text="a show is on: unlock first")
        try:
            n = int(request.match_info["n"])
        except ValueError:
            return web.Response(status=400, text="deck?")
        data = await request.read() if request.method == "POST" else None
        if request.method == "POST" and not data:
            return web.Response(status=400, text="empty file")
        ok = self.engine.set_local_file(n, data, request.query.get("name", ""), request.query.get("bpm"))
        return web.Response(status=200 if ok else 409, text="ok" if ok else "this computer is not the mixer")

    _pink: bytes | None = None

    async def pinknoise(self, request):
        """30 s of pink noise for the speaker test: load it onto a Mixxx deck (or any player)
        and play it through the source being tested."""
        if WebUI._pink is None:
            WebUI._pink = await asyncio.get_running_loop().run_in_executor(None, pink_wav)
        return web.Response(body=WebUI._pink, content_type="audio/wav",
                            headers={"Content-Disposition": 'attachment; filename="entropymix-pink-noise.wav"'})

    _sweep: bytes | None = None

    async def sweep(self, request):
        """Looping log sweep for the arrival measurement (Setup → Speaker test → Measure
        arrival). The phone knows the same sweep and finds each speaker's arrival in it."""
        if WebUI._sweep is None:
            WebUI._sweep = await asyncio.get_running_loop().run_in_executor(None, sweep_wav)
        return web.Response(body=WebUI._sweep, content_type="audio/wav",
                            headers={"Content-Disposition": 'attachment; filename="entropymix-sweep.wav"'})

    def _authorized(self, request) -> bool:
        """No PIN set = open (as before). With [web] pin, the control connection needs it."""
        if not self.pin:
            return True
        return hmac.compare_digest(self._pin_given(request).encode(), self.pin.encode())

    @staticmethod
    def _pin_given(request) -> str:
        return request.query.get("pin", "") or request.cookies.get("em_pin", "")

    PIN_FREE_TRIES, PIN_WAIT_S = 5, 10.0   # after 5 wrong PINs from one address: one try per 10 s

    def _same_origin(self, request) -> bool:
        """A browser always sends Origin with a websocket. Only our own page may open the control
        connection: otherwise any web page open on a phone in the same network could drive the mixer.
        Clients without Origin (scripts, tests) are let through, the PIN still applies."""
        origin = request.headers.get("Origin")
        if not origin:
            return True
        from urllib.parse import urlsplit
        return urlsplit(origin).netloc.lower() == request.host.lower()

    def _pin_wait(self, request) -> int:
        """Whole seconds until this address may try a PIN again, 0 = now."""
        n, t = self._pin_fails.get(request.remote, (0, 0.0))
        return max(0, math.ceil(t + self.PIN_WAIT_S - time.monotonic())) if n >= self.PIN_FREE_TRIES else 0

    def _pin_locked(self, request) -> bool:
        return self._pin_wait(request) > 0

    def _pin_result(self, request, ok: bool):
        if ok:
            self._pin_fails.pop(request.remote, None)
        else:
            n, _ = self._pin_fails.get(request.remote, (0, 0.0))
            self._pin_fails[request.remote] = (n + 1, time.monotonic())

    async def ws(self, request):
        if not self._same_origin(request):
            log.warning("Refused a control connection from another site (%s)", request.headers.get("Origin"))
            raise web.HTTPForbidden(text="entropymix: control only from its own page")
        ws = web.WebSocketResponse(heartbeat=10)
        await ws.prepare(request)
        locked = bool(self.pin) and self._pin_locked(request)
        ok = not locked and self._authorized(request)
        asked = self._pin_given(request)                        # no PIN at all is a question, not a wrong guess
        if self.pin and not locked and asked:
            self._pin_result(request, ok)
        if not ok:
            wait = self._pin_wait(request)
            await ws.send_str(json.dumps({"type": "auth", "need_pin": True, "wrong": bool(asked), "wait": wait}))
            await ws.close(code=4001, message=b"pin")
            log.warning("Refused a control connection without the right PIN from %s", request.remote)
            return ws
        self.clients.add(ws)
        await ws.send_str(json.dumps(self.engine.state()))
        try:
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    try:
                        self.handle(json.loads(msg.data), ws)
                    except Exception:
                        log.exception("Bad message: %s", msg.data[:200])
        finally:
            self.clients.discard(ws)
            self.engine.drop_hands(ws)               # a sound held from that page glides home
            # the device that started the test is gone (or nobody is left): test noise off
            if self.engine.test and (not self.clients or ws is getattr(self, "test_owner", None)):
                self.engine.set_test(None, None)
            if ws is getattr(self, "test_owner", None):
                self.test_owner = None
        return ws

    def set_pin(self, pin: str):
        """PIN for the control connection, set from Setup: 4–8 digits, or empty = no PIN.
        Saved in local/pin.json (not in git). Clients already connected stay connected."""
        pin = str(pin or "").strip()
        if pin and not (pin.isdigit() and 4 <= len(pin) <= 8):
            return
        try:
            self.pin_path.parent.mkdir(parents=True, exist_ok=True)
            self.pin_path.write_text(json.dumps({"pin": pin}), encoding="utf-8")
        except OSError as err:
            log.warning("Could not save the PIN: %s", err)
            return
        self.pin = pin
        self.engine.pin_on = bool(pin)
        self.engine._notify(None, "pin_on", bool(pin), "ui")
        log.info("PIN %s from the UI", "set" if pin else "removed")

    async def _refuse(self, ws, what):
        """Says no, and how things really are: the page may already show what it asked for."""
        try:
            await ws.send_str(json.dumps({"type": "refused", "what": what, "why": "show"}))
            await ws.send_str(json.dumps(self.engine.state()))
        except Exception:
            pass                                         # the page has gone

    def handle(self, m: dict, ws=None):
        """One message from a page; ws is the connection it came on (who started a test)."""
        e, t = self.engine, m.get("type")
        if e.show_refuses(m):                            # a show is on: say so to the page that asked
            log.info("Refused during the show: %s", t)
            if ws is not None:
                asyncio.get_running_loop().create_task(self._refuse(ws, t))
            return
        if t == "pin":
            self.set_pin(m.get("value", ""))
        elif t == "set":
            e.set_param(int(m["source"]), m["param"], m["value"], origin="ui", glide=bool(m.get("glide", False)))
        elif t == "transition":
            e.transition(int(m["source"]), str(m.get("dir", "")), str(m.get("style", "stage")),
                         float(m.get("beats", 64)), float(m.get("reach", 1.0)), float(m.get("floor", -90.0)))
        elif t == "go":                                  # a preset: start now, eased in over the chosen beats
            msgs = [x for x in m.get("msgs", []) if isinstance(x, dict) and x.get("type") in ("set", "transition")]
            sids = {int(x["source"]) for x in msgs if "source" in x}
            e.go(float(m.get("ease", 0)), lambda: [self.handle(x) for x in msgs], sids)
        elif t == "master":
            e.set_master(m["value"])
        elif t == "mixer_search":
            e.search_mixers()
        elif t == "mixer_resend":
            e.resend_all()
        elif t == "mixer_select":
            e.select_mixer(m.get("ip"))
        elif t == "local_source":
            e.set_local_source(str(m.get("value", "")))
        elif t == "local_input":
            e.set_local_input(str(m.get("which", "")), str(m.get("value", "")))
        elif t == "local_rescan":
            e.local_rescan()
        elif t == "local_mode":
            e.set_local_mode(int(m.get("deck", 0)), str(m.get("mode", "")))
        elif t == "local_live":
            e.set_local_live(int(m.get("deck", 0)), bool(m.get("on")))
        elif t == "local_output":
            e.set_local_output(str(m.get("value", "")))
        elif t == "master_mute":
            e.set_master_mute(m["value"])
        elif t == "xfade":
            e.set_xfade(m["value"])
        elif t == "xf_curve":
            e.set_xf_curve(m.get("value", ""))
        elif t == "scene_save":
            e.save_scene(m.get("name", ""))
        elif t == "scene_load":
            parts = m.get("parts")
            e.load_scene(m.get("name", ""), bool(m.get("levels", False)),
                         [str(x) for x in parts] if isinstance(parts, list) else None)
        elif t == "shot":                                # a one-shot gesture that comes back by itself
            e.shot(int(m["source"]), str(m.get("kind", "arc")), float(m.get("beats", 16)),
                   float(m.get("size", 0.8)), int(m.get("side", 0)), on_bar=bool(m.get("bar")),
                   instead=bool(m.get("instead")))
        elif t == "shot_size":
            e.size_shot(int(m["source"]), float(m["value"]))
        elif t == "grab":                                # a hand on the map: picked up, moved, let go
            e.grab(int(m["source"]), float(m["x"]), float(m["y"]), ws)
        elif t == "move":
            e.grab_move(int(m["source"]), m["x"], m["y"], ws)
        elif t == "let_go":
            e.let_go(int(m["source"]), str(m.get("how", "home")), ws)
        elif t == "gesture_play":
            e.play_gesture(int(m["source"]), int(m.get("index", -1)), bool(m.get("loop")), bool(m.get("bar")),
                           bool(m.get("instead")))
        elif t == "gesture_keep":
            e.keep_gesture(str(m.get("name", "")))
        elif t == "gesture_remove":
            e.remove_gesture(int(m.get("index", -1)))
        elif t == "one":
            e.set_one()
        elif t == "show":
            e.set_show(bool(m.get("on")))
        elif t == "profile":                             # favourites from a music style (nothing that plays changes)
            e.set_profile(str(m.get("name", "")))
        elif t == "fav_add":
            e.add_fav(m.get("fav"), m.get("replace"))     # a full list needs the one to replace
        elif t == "fav_remove":
            e.remove_fav(int(m.get("index", -1)))
        elif t == "rotate_all":
            e.rotate_all(m.get("deg", 0))
        elif t == "hold":
            e.hold(int(m["source"]) if m.get("source") is not None else None)
        elif t == "return":
            e.return_home(int(m["source"]) if m.get("source") is not None else None)
        elif t == "home_set":
            e.set_home(int(m["source"]))
        elif t == "source_add":
            e.add_source(bool(m.get("stereo", True)))
        elif t == "source_remove":
            e.remove_source(int(m["idx"]))
        elif t == "source_edit":
            e.edit_source(int(m["idx"]), m.get("name"), m.get("channels"))
        elif t == "speaker_move":
            e.move_speaker(int(m["idx"]), m["x"], m["y"])
        elif t == "speaker_reroute":
            e.reroute_speakers(m.get("buses", []))
        elif t == "speaker_edit":
            e.edit_speaker(int(m["idx"]), m.get("name"), m.get("bus"), m.get("ev"), m.get("aim"), m.get("beam"))
        elif t == "speaker_model":                       # a speaker's model ("" = none)
            e.set_speaker_model(int(m["idx"]), m.get("id", ""))
        elif t == "sub_model":
            e.set_sub_model(m.get("id", ""))
        elif t == "model_save":
            e.model_save(m.get("model") or {}, m.get("id"))
        elif t == "model_delete":
            e.model_delete(str(m.get("id", "")))
        elif t == "model_import":
            e.model_import(m.get("text", ""), m.get("name", ""))
        elif t == "turn":                                # turn test: start / angle / drop / save / stop
            act = m.get("action")
            if act == "start":
                e.turn_start(m.get("a"), m.get("b"), m.get("dist_a"), m.get("dist_b"), m.get("model", ""))
            elif act == "save":
                e.turn_save(str(m.get("id", "")), str(m.get("name", "")))
            elif act == "stop":
                e.turn_stop()
            else:
                e.turn_set(m.get("angle"), m.get("drop"))
        elif t == "area":
            if "w" in m:
                e.set_area_wl(m["w"], m["l"])
            else:
                e.set_area(m["value"])
        elif t == "stage":
            e.set_stage(m.get("kind"), m.get("x"), m.get("y"))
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
        elif t == "fit_outputs":
            e.fit_outputs(int(m.get("speakers", 0)), str(m.get("sub", "")), bool(m.get("booth")))
        elif t == "mixer_configure":
            e.configure_mixer()
        elif t == "pan":
            e.set_pan(m["param"], m["value"])
        elif t == "dj_inside":
            e.set_dj_inside(m.get("value"))
        elif t == "compare_guard":
            e.compare_guard(str(m.get("name", "")))
        elif t == "compare_eq":
            e.compare_eq(m.get("eq", {}))
        elif t == "ab":
            {"a": lambda: e.ab_side("a"), "b": lambda: e.ab_side("b"), "keep": e.ab_keep,
             "back": e.ab_back}.get(str(m.get("do")), lambda: None)()
        elif t == "guard_preset":
            e.set_guard_preset(str(m.get("name", "")))
        elif t == "test":
            e.set_test(m.get("source"), m.get("bus"), m.get("sound"))
            self.test_owner = ws if e.test else None
        elif t == "test_level":
            e.set_test_level(m.get("db"))
        elif t == "output_trim":
            e.set_output_trim(m["bus"], m["db"])
        elif t == "measured":
            e.add_measurement(m.get("at", {}), m.get("spk", {}))
        elif t == "measured_delete":
            e.delete_measurement(m.get("index"))
        elif t == "measured_clear":
            e.clear_measurements()
        elif t == "compare_trims":
            e.compare_trims(m.get("trims") or {})
        elif t == "restore_version":
            e.restore_version(m.get("index"))
        elif t == "meas_log":
            e.add_meas_log(m.get("entry") or {})
        elif t == "meas_log_clear":
            e.clear_meas_log()
        elif t == "meas_run":
            e.meas_run(m)
        elif t == "room_eq":
            e.set_room_eq(m.get("eq", {}))
        elif t == "listen":
            e.set_listen(m["x"], m["y"])
        elif t == "scene_delete":
            e.delete_scene(m.get("name", ""))
        elif t == "setup_import":
            e.import_setup(m.get("data"), bool(m.get("configure", True)))
        elif t == "bpm":
            e.set_bpm(m["value"])
        elif t == "tap":
            e.tap_tempo()
        elif t == "learn":
            e.learn(m.get("name"))
        elif t == "forget":
            e.forget(m.get("name", ""))
        elif t == "fx_add":
            e.add_fx()
        elif t == "fx_slot":
            e.set_fx_slot(int(m["idx"]), int(m["slot"]))
        elif t == "fx_preset":
            e.set_fx_preset(int(m["slot"]), str(m.get("preset", "")))
        elif t == "fx_amount":
            e.set_fx_amount(int(m["slot"]), float(m["value"]))
        elif t == "fx_beats":
            e.set_fx_beats(int(m["slot"]), float(m["value"]))
        elif t == "usb":
            e.set_usb(int(m["idx"]), bool(m.get("value")))
        elif t == "inputs_preset":
            e.inputs_preset(m.get("kind", ""), int(m.get("n", 2)))
        # the mixer's own state: backups, snapshots, channels set up on the mixer (mixerstate.py)
        elif t == "mixer_backup":
            asyncio.get_running_loop().create_task(e.mstate.backup("taken by hand"))
        elif t == "mixer_restore":
            e.mstate.restore(str(m.get("id", "")))
        elif t == "take_over":
            e.mstate.take_over()
        elif t == "mixer_read":
            asyncio.get_running_loop().create_task(e.mstate.read_mixer())
        elif t == "snap_load":
            asyncio.get_running_loop().create_task(e.mstate.load_snapshot(int(m.get("n", 0))))
        elif t == "inputs_from_mixer":
            e.inputs_from_mixer(list(m.get("list") or []))
        elif t == "setup_done":
            e.set_setup_done(bool(m.get("value", True)))
        elif t == "ddj_deck" and e.ddj:
            e.ddj.set_deck(int(m["side"]), int(m["deck"]))

    async def start(self):
        # no access log: the control connection carries the PIN in its URL (/ws?pin=…)
        runner = web.AppRunner(self.app, access_log=None)
        await runner.setup()
        await web.TCPSite(runner, self.host, self.port).start()
        asyncio.create_task(self._broadcast())
        self.engine.lan_url = f"http://{lan_ip()}:{self.port}"
        log.info("Web UI: http://localhost:%d (or http://%s:%d on a phone)", self.port, lan_ip(), self.port)
        if not self.pin and self.host not in ("127.0.0.1", "localhost"):
            log.warning("No [web] pin set: anyone on this network can control the mixer. "
                        "Set pin = \"…\" in config.toml for gigs on shared Wi-Fi.")
        if self.https_port:
            ctx = self._ssl_context()
            if ctx:
                await web.TCPSite(runner, self.host, self.https_port, ssl_context=ctx).start()
                log.info("Phone measuring (mic needs https): https://%s:%d – accept the certificate warning once",
                         lan_ip(), self.https_port)

    def _ssl_context(self):
        """A self-signed certificate in local/ (the phone's microphone needs https)."""
        cert, key = self.cert_dir / "cert.pem", self.cert_dir / "key.pem"
        if not (cert.exists() and key.exists()):
            if not shutil.which("openssl"):
                log.warning("openssl not found: https (phone mic measuring) disabled")
                return None
            self.cert_dir.mkdir(parents=True, exist_ok=True)
            try:
                subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "3650",
                                "-subj", "/CN=entropymix", "-keyout", str(key), "-out", str(cert)],
                               check=True, capture_output=True)
            except (subprocess.CalledProcessError, OSError) as ex:
                log.warning("Could not create a certificate (%s): https disabled", ex)
                return None
        ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        ctx.load_cert_chain(cert, key)
        return ctx

    def _term_progress(self, tx):
        _term_progress_line(tx)

    async def _broadcast(self):
        """Sends the state up to 20 times a second when something has changed."""
        seen, last_conn, mseen, tick, motseen, srcseen = -1, None, -1, 0, -1, -1
        tx_last, rate_t, rate_n, rate = None, time.monotonic(), self.engine.xair.sent_count, 0
        while True:
            await asyncio.sleep(0.05)
            tick += 1
            if tick % 4 == 0:                        # 5×/s: mixer traffic (progress bar + messages per second)
                now = time.monotonic()
                if now - rate_t >= 1.0:
                    sc = self.engine.xair.sent_count
                    rate, rate_n, rate_t = round((sc - rate_n) / (now - rate_t)), sc, now
                tx = self.engine.tx_ui()
                tx["rate"] = rate
                # the link state goes out when it changes and once a second anyway: the browser
                # reads a silent server as a broken link
                key = (tx["done"], tx["total"], rate, tx["link"], tx["demo"], int(now), [b is None for b in tx["bars"]])
                if key != tx_last:
                    tx_last = key
                    self._term_progress(tx)
                    if self.clients:
                        data = json.dumps(tx)
                        for ws in list(self.clients):
                            try:
                                await ws.send_str(data)
                            except Exception:
                                self.clients.discard(ws)
            if tick % 2 == 0 and self.engine.meter_seq != mseen and self.clients:
                mseen = self.engine.meter_seq
                md = self.engine.meters_ui()
                if md:
                    mdata = json.dumps(md)
                    for ws in list(self.clients):
                        try:
                            await ws.send_str(mdata)
                        except Exception:
                            self.clients.discard(ws)
            conn = self.engine.xair.connected
            if self.engine.version == seen and conn == last_conn:
                if self.engine.src_seq != srcseen:     # only some sources' parameters changed
                    srcseen = self.engine.src_seq
                    sm = self.engine.take_src_changes()
                    if sm and self.clients:
                        data = json.dumps(sm, separators=(",", ":"))
                        for ws in list(self.clients):
                            try:
                                await ws.send_str(data)
                            except Exception:
                                self.clients.discard(ws)
                if self.engine.motion_seq != motseen and self.clients:   # only positions moved
                    motseen = self.engine.motion_seq
                    eng = self.engine
                    data = json.dumps({"type": "motion", "sources": [
                        dict(s.to_motion(), gains=[[round(g, 3) for g in gl] for gl in eng.source_gains(s)])
                        for s in eng.sources]},
                                      separators=(",", ":"))
                    for ws in list(self.clients):
                        try:
                            await ws.send_str(data)
                        except Exception:
                            self.clients.discard(ws)
                continue
            seen, last_conn, motseen = self.engine.version, conn, self.engine.motion_seq
            srcseen = self.engine.src_seq
            self.engine.src_dirty.clear()            # the whole state carries them
            if not self.clients:
                continue
            data = json.dumps(self.engine.state(), separators=(",", ":"))
            for ws in list(self.clients):
                try:
                    await ws.send_str(data)
                except Exception:
                    self.clients.discard(ws)


_term_open = False


def _term_progress_line(tx: dict) -> None:
    """A progress bar in the terminal while a burst goes out to the mixer."""
    global _term_open
    done, total = tx["done"], tx["total"]
    if total >= 20 and done < total:
        n = 24
        k = int(n * done / total)
        line = f"  Sending to mixer [{'█' * k}{'░' * (n - k)}] {done}/{total}"
        if sys.stderr.isatty():
            sys.stderr.write("\r" + line)
            sys.stderr.flush()
        elif not _term_open:
            log.info("Sending %d messages to the mixer…", total)
        _term_open = True
    elif _term_open:
        if sys.stderr.isatty():
            sys.stderr.write("\r  Sent to mixer ✓" + " " * 40 + "\n")
            sys.stderr.flush()
        else:
            log.info("Sent to the mixer ✓")
        _term_open = False


def lan_ip() -> str:
    """This computer's address on the local network (for the phone's address bar)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sk:
            sk.connect(("10.255.255.255", 1))
            return sk.getsockname()[0]
    except OSError:
        return "<this-computer-ip>"


def pink_wav(seconds: float = 30.0, rate: int = 44100, rms_db: float = -18.0) -> bytes:
    """Stereo 16-bit pink noise (Paul Kellet's filter), the same signal on both sides."""
    import array
    import io
    import random
    import wave
    rnd = random.Random(1).gauss
    b0 = b1 = b2 = b3 = b4 = b5 = b6 = 0.0
    n = int(seconds * rate)
    out = [0.0] * n
    for i in range(n):
        w = rnd(0.0, 1.0)
        b0 = 0.99886 * b0 + w * 0.0555179
        b1 = 0.99332 * b1 + w * 0.0750759
        b2 = 0.96900 * b2 + w * 0.1538520
        b3 = 0.86650 * b3 + w * 0.3104856
        b4 = 0.55000 * b4 + w * 0.5329522
        b5 = -0.7616 * b5 - w * 0.0168980
        out[i] = b0 + b1 + b2 + b3 + b4 + b5 + b6 + w * 0.5362
        b6 = w * 0.115926
    rms = (sum(v * v for v in out) / n) ** 0.5 or 1.0
    g = 32767 * 10 ** (rms_db / 20) / rms
    fade = int(0.05 * rate)                         # no click at the ends of a looping deck
    pcm = array.array("h")
    for i, v in enumerate(out):
        f = min(1.0, i / fade, (n - 1 - i) / fade)
        x = max(-32767, min(32767, int(v * g * f)))
        pcm.append(x); pcm.append(x)
    if pcm.itemsize and array.array("h", [1]).tobytes()[0] == 0:   # big-endian host
        pcm.byteswap()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(rate); w.writeframes(pcm.tobytes())
    return buf.getvalue()


from .testsound import SWEEP_P, sweep_signal  # noqa: E402  (one definition of the sweep)


def sweep_wav(seconds: float = 90.0, rate: int = 44100, peak_db: float = -12.0) -> bytes:
    """Stereo 16-bit, the same on both sides, a whole number of periods (loops cleanly)."""
    import array
    import io
    import wave
    one = sweep_signal(rate)
    g = 32767 * 10 ** (peak_db / 20)
    per = array.array("h")
    for v in one:
        x = int(v * g)
        per.append(x); per.append(x)
    pcm = per * max(1, int(seconds / SWEEP_P))
    if array.array("h", [1]).tobytes()[0] == 0:       # big-endian host
        pcm.byteswap()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(rate); w.writeframes(pcm.tobytes())
    return buf.getvalue()
