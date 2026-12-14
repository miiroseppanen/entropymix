"""Other mixers than X Air / X32: Behringer WING and Soundcraft Ui (Ui24R, Ui16, Ui12).

The engine speaks one "canonical" language – X Air OSC addresses with X Air values
(faders 0..1 where 0.75 = 0 dB, EQ as 0..1 floats). Each driver here has the same
interface as xair.XAir and translates in both directions:

  engine --/ch/05/mix/03/level 0.62--> driver --> mixer's own message
  mixer  --own feedback-->             driver --/ch/05/mix/fader 0.75--> engine

Messages a mixer has no counterpart for are dropped quietly (e.g. X Air routing).
"""
from __future__ import annotations

import asyncio
import time
import logging
import math
import re
from typing import Callable

from pythonosc.osc_message import OscMessage
from pythonosc.osc_bundle import OscBundle
from pythonosc.osc_message_builder import OscMessageBuilder

from . import xair as X

log = logging.getLogger(__name__)

RE_SEND = re.compile(r"^/ch/(\d+)/mix/(\d+)/(level|tap)$")
RE_CHP = re.compile(r"^/ch/(\d+)/(mix/fader|mix/on|mix/pan|mix/lr|config/name|config/color|eq/on|eq/(\d)/(g|f|q|type))$")
RE_BUS = re.compile(r"^/bus/(\d+)/(mix/fader|mix/on|config/name)$")
RE_SOLO = re.compile(r"^/-stat/solosw/(\d+)$")


def _db(f: float) -> float:
    d = X.fader_to_db(float(f))
    return -144.0 if math.isinf(d) else round(d, 2)


def _eq_db(v): return float(v) * 30 - 15
def _eq_hz(v): return 20 * 1000 ** float(v)
def _eq_q(v): return 10 / (10 / 0.3) ** float(v)


class _Base:
    """What the engine expects from a mixer connection (same as xair.XAir)."""
    def __init__(self, ip: str, port: int):
        self.auto = str(ip).lower() in ("auto", "", "0.0.0.0")
        self.ip = None if self.auto else str(ip)
        self.port = port
        self.on_message: Callable[[str, list], None] | None = None
        self.last_rx = 0.0
        self.sent_count = 0
        self.meters = False                      # no meters from these mixers (yet)
        self.info: dict = {}
        self.found: dict[str, dict] = {}

    @property
    def connected(self) -> bool:
        return self.last_rx > 0 and time.monotonic() - self.last_rx < 12

    def select(self, ip: str | None):
        self.auto = not ip
        self.ip = ip or None
        self.last_rx, self.info = 0.0, {}
        self._reconnect()

    def _reconnect(self):
        pass

    def mixers(self) -> list[dict]:
        now = time.monotonic()
        return [dict(v, ip=k) for k, v in sorted(self.found.items()) if now - v["t"] < 30]

    def progress(self):
        return None

    def search(self):
        pass

    def _emit(self, addr: str, *args):
        if self.on_message:
            self.on_message(addr, list(args))

    def _alive(self):
        self.last_rx = time.monotonic()


# ---------------------------------------------------------------------------
# Behringer WING: OSC on UDP 2223 (WING Remote Protocols). Levels are dB floats,
# channels/buses are numbered without zero padding, discovery is "WING?" on UDP 2222.
# ---------------------------------------------------------------------------
# X Air colour index (1 red, 2 green, 3 yellow, 4 blue, 5 magenta, 6 cyan, 7 white) ->
# WING colour 1..12. The WING palette order is not in the protocol document; this is a
# best guess to be checked on a console.
WING_COLORS = {1: 9, 2: 6, 3: 7, 4: 2, 5: 11, 6: 4, 7: 12}


class _WingProto(asyncio.DatagramProtocol):
    def __init__(self, owner, kind):
        self.owner, self.kind = owner, kind

    def datagram_received(self, data, addr):
        self.owner._rx(self.kind, data, addr)


class WingDriver(_Base):
    DISCOVERY_PORT = 2222

    def __init__(self, ip: str, port: int = 2223):
        super().__init__(ip, port)
        self.transport = None
        self.disc = None
        self._band4: dict[int, int] = {}         # last filter type per channel (eq/4/type)

    async def start(self):
        loop = asyncio.get_running_loop()
        self.transport, _ = await loop.create_datagram_endpoint(
            lambda: _WingProto(self, "osc"), local_addr=("0.0.0.0", 0))
        self.disc, _ = await loop.create_datagram_endpoint(
            lambda: _WingProto(self, "disc"), local_addr=("0.0.0.0", 0), allow_broadcast=True)
        asyncio.create_task(self._keepalive())

    def _osc(self, addr: str, *args):
        if not self.transport or not self.ip:
            return
        b = OscMessageBuilder(addr)
        for a in args:
            b.add_arg(a, "i" if isinstance(a, (bool, int)) else "f" if isinstance(a, float) else "s")
        try:
            self.transport.sendto(b.build().dgram, (self.ip, self.port))
            self.sent_count += 1
        except OSError as e:
            log.debug("WING send failed: %s", e)

    def search(self):
        try:
            self.disc.sendto(b"WING?", ("255.255.255.255", self.DISCOVERY_PORT))
        except (OSError, AttributeError):
            pass

    async def _keepalive(self):
        while True:
            try:                                  # discovery (also keeps the picker list fresh)
                self.disc.sendto(b"WING?", ("255.255.255.255", self.DISCOVERY_PORT))
                if self.ip:
                    self.disc.sendto(b"WING?", (self.ip, self.DISCOVERY_PORT))
            except OSError as e:
                log.debug("WING discovery failed: %s", e)
            if self.ip:
                self._osc("/*s")                  # (re)subscribe to changes – times out after 10 s
                self._osc("/?")                   # console info; any reply marks it online
            await asyncio.sleep(2 if not self.ip else 5)

    def _rx(self, kind, data: bytes, addr):
        if kind == "disc" or data.startswith(b"WING,"):
            parts = data.decode(errors="ignore").strip("\x00").split(",")
            if parts and parts[0] == "WING" and len(parts) >= 4:
                ip = parts[1] or addr[0]
                model = {"ngc-full": "WING", "ngc-compact": "WING Compact", "ngc-rack": "WING Rack"}.get(
                    parts[3], "WING " + parts[3] if parts[3] else "WING")
                self.found[ip] = {"name": parts[2], "model": model,
                                  "fw": parts[5] if len(parts) > 5 else "",
                                  "t": time.monotonic()}
                if self.ip is None and self.auto:
                    self.ip = ip
                    log.info("WING found at %s", ip)
                if ip == self.ip:
                    self.info = {"ip": ip, "name": parts[2], "model": self.found[ip]["model"],
                                 "fw": self.found[ip]["fw"]}
            return
        if addr[0] != self.ip:
            return
        self._alive()
        try:
            msgs = [m for m in OscBundle(data)] if data.startswith(b"#bundle") else [OscMessage(data)]
        except Exception:
            return
        for m in msgs:
            if isinstance(m, OscMessage):
                self._feedback(m.address, list(m.params))

    def _feedback(self, addr: str, args: list):
        nums = [a for a in args if isinstance(a, (int, float))]
        m = re.match(r"^/ch/(\d+)/(fdr|mute|\$solo)$", addr)
        if m and nums:
            ch, what = int(m.group(1)), m.group(2)
            if what == "fdr":                    # string, raw 0..1, dB – the dB value is last
                self._emit(f"/ch/{ch:02d}/mix/fader", X.db_to_fader(float(nums[-1])))
            elif what == "mute":
                self._emit(f"/ch/{ch:02d}/mix/on", 0 if int(nums[-1]) else 1)
            else:
                self._emit(f"/-stat/solosw/{ch:02d}", int(nums[-1]))
            return
        m = re.match(r"^/bus/(\d+)/fdr$", addr)
        if m and nums:
            self._emit(f"/bus/{int(m.group(1))}/mix/fader", X.db_to_fader(float(nums[-1])))

    # canonical (X Air) -> WING
    def send(self, address: str, *args):
        a = args[0] if args else None
        m = RE_SEND.match(address)
        if m:
            ch, bus, what = int(m.group(1)), int(m.group(2)), m.group(3)
            if what == "level":
                self._osc(f"/ch/{ch}/send/{bus}/lvl", _db(a))
            else:
                self._osc(f"/ch/{ch}/send/{bus}/mode", "POST" if a == X.XAIR_TAP_POST else "PRE")
                self._osc(f"/ch/{ch}/send/{bus}/on", 1)
            return
        m = RE_CHP.match(address)
        if m:
            ch, what = int(m.group(1)), m.group(2)
            p = f"/ch/{ch}"
            if what == "mix/fader":
                self._osc(f"{p}/fdr", _db(a)) if args else self._osc(f"{p}/fdr")
            elif what == "mix/on":
                self._osc(f"{p}/mute", 0 if a else 1) if args else self._osc(f"{p}/mute")
            elif what == "mix/pan":
                self._osc(f"{p}/pan", round((float(a) - 0.5) * 200, 1))
            elif what == "mix/lr":
                self._osc(f"{p}/main/1/on", int(a))
            elif what == "config/name":
                self._osc(f"{p}/name", str(a)[:16])
            elif what == "config/color":
                self._osc(f"{p}/col", WING_COLORS.get(int(a), 12))
            elif what == "eq/on":
                self._osc(f"{p}/eq/on", int(a))
            else:
                band, k = int(m.group(3)), m.group(4)
                if band == 4:                       # EntropyMix's filter knob: low cut or high cut
                    if k == "type":
                        self._band4[ch] = int(a)
                        self._osc(f"{p}/flt/lc", int(a == X.EQ_LCUT))
                        self._osc(f"{p}/flt/hc", int(a == X.EQ_HCUT))
                    elif k == "f":
                        t, hz = self._band4.get(ch), _eq_hz(a)
                        if t == X.EQ_LCUT:          # at the very ends the filter is simply off
                            self._osc(f"{p}/flt/lc", int(hz > 21))
                            self._osc(f"{p}/flt/lcf", round(min(2000, hz), 1))
                        elif t == X.EQ_HCUT:
                            self._osc(f"{p}/flt/hc", int(hz < 19500))
                            self._osc(f"{p}/flt/hcf", round(max(50, hz), 1))
                    return
                key = {1: "l", 2: "2", 3: "h"}.get(band)
                if not key or k == "type":
                    return
                val = {"g": _eq_db, "f": _eq_hz, "q": _eq_q}[k](a)
                self._osc(f"{p}/eq/{key}{k}", round(val, 2))
            return
        m = RE_BUS.match(address)
        if m:
            n, what = int(m.group(1)), m.group(2)
            if what == "mix/fader":
                self._osc(f"/bus/{n}/fdr", _db(a))
            elif what == "mix/on":
                self._osc(f"/bus/{n}/mute", 0 if a else 1)
            else:
                self._osc(f"/bus/{n}/name", str(a)[:16])
            return
        m = RE_SOLO.match(address)
        if m:
            self._osc(f"/ch/{int(m.group(1))}/$solo", int(a))
            return
        if address == "/lr/mix/fader":
            self._osc("/main/1/fdr", _db(a))
        elif address == "/lr/mix/on":
            self._osc("/main/1/mute", 0 if a else 1)
        # everything else (X Air routing, links, meters, headamps) has no WING counterpart here

    def configure(self, engine) -> bool:
        """Sends post-fader and on for every speaker send, bus names, buses unmuted.
        Output routing (which bus goes to which physical output) stays on the console."""
        buses = list(engine.speaker_buses) + [b for b in (engine.sub_bus, engine.booth_bus) if b]
        for s in engine.sources:
            for ch in s.channels:
                for bus in buses:
                    self.send(f"/ch/{ch:02d}/mix/{bus:02d}/tap", X.XAIR_TAP_POST)
        for sp in engine.speakers:
            self._osc(f"/bus/{sp['bus']}/name", sp["name"][:16])
            self._osc(f"/bus/{sp['bus']}/mute", 0)
        for b, name in ((engine.sub_bus, "SUB"), (engine.booth_bus, "BOOTH")):
            if b:
                self._osc(f"/bus/{b}/name", name)
                self._osc(f"/bus/{b}/mute", 0)
        return True


# ---------------------------------------------------------------------------
# Soundcraft Ui24R / Ui16 / Ui12: the mixer's own web-app WebSocket (ws://<ip>/),
# messages "3:::SETD^key^value", keep-alive "3:::ALIVE" every second. Values are 0..1
# on Soundcraft's own fader curve. Protocol as used by the soundcraft-ui-connection
# library (github.com/fmalcher/soundcraft-ui). No network discovery: give the IP
# (the Ui's own Wi-Fi hotspot is 10.10.1.1).
# ---------------------------------------------------------------------------
def _ui_lin(v: float) -> float:
    """Soundcraft fader value 0..1 -> linear gain (curve from soundcraft-ui-connection)."""
    e = v
    p = (23.90844819639692 + (-26.23877598214595 + (12.195249692570245 - .4878099877028098 * e) * e) * e) * e
    return (math.sin(28.559933214452666 * e) if e < .055 else 1) * math.exp(p) * .0002676529517952372


def _ui_dlin(v: float) -> float:
    e = v
    t = (23.90844819639692 + (-26.23877598214595 + (12.195249692570245 - .4878099877028098 * e) * e) * e) * e
    n = 23.90844819639692 + (-52.4775519642919 + (36.58574907771074 - 1.9512399508112392 * e) * e) * e
    r = math.exp(t)
    if e < .055:
        a = 28.559933214452666 * e
        return .0002676529517952372 * r * (28.559933214452666 * math.cos(a) + math.sin(a) * n)
    return .0002676529517952372 * r * n


def ui_db_to_value(db: float) -> float:
    if db is None or math.isinf(db) or db <= -200:
        return 0.0
    if db >= 10:
        return 1.0
    target, v = 10 ** (db / 20), 0.5
    for _ in range(20):                            # Newton, as in the library
        step = (_ui_lin(v) - target) / _ui_dlin(v)
        v = min(1.0, max(1e-10, v - step))
        if abs(step) < 1e-12:
            break
    return round(v, 6)


def ui_value_to_db(v: float) -> float:
    g = _ui_lin(float(v))
    return -math.inf if g < 1e-10 else 20 * math.log10(g)


class SoundcraftDriver(_Base):
    HOTSPOT = "10.10.1.1"

    def __init__(self, ip: str, port: int = 80, model: str = "Ui24R"):
        super().__init__(ip, port)
        self.model = model
        self._queue: asyncio.Queue[str] | None = None
        self._task = None
        self._ws = None

    async def start(self):
        self._queue = asyncio.Queue()
        self._task = asyncio.create_task(self._run())

    def _reconnect(self):
        if self._ws is not None:
            asyncio.ensure_future(self._ws.close())

    async def _run(self):
        import aiohttp
        while True:
            ip = self.ip or self.HOTSPOT              # "auto": try the Ui's own hotspot address
            try:
                async with aiohttp.ClientSession() as http:
                    async with http.ws_connect(f"ws://{ip}:{self.port}/", heartbeat=None,
                                               timeout=aiohttp.ClientWSTimeout(ws_close=3)) as ws:
                        self._ws = ws
                        if self.auto:
                            self.ip = ip
                        log.info("Soundcraft %s connected at %s", self.model, ip)
                        self.info = {"ip": ip, "name": "", "model": self.model, "fw": ""}
                        self.found[ip] = {"name": "", "model": self.model, "fw": "",
                                          "t": time.monotonic()}
                        sender = asyncio.create_task(self._sender(ws))
                        try:
                            async for msg in ws:
                                if msg.type != aiohttp.WSMsgType.TEXT:
                                    continue
                                self._alive()
                                self.found[ip]["t"] = self.last_rx
                                for line in msg.data.split("\n"):
                                    if line.startswith("3:::"):
                                        self._feedback(line[4:])
                        finally:
                            sender.cancel()
                            self._ws = None
            except Exception as e:
                log.debug("Soundcraft connection to %s failed: %s", ip, e)
            await asyncio.sleep(2)

    async def _sender(self, ws):
        loop = asyncio.get_running_loop()
        last_alive = 0.0
        while True:
            try:
                msg = await asyncio.wait_for(self._queue.get(), timeout=0.5)
                await ws.send_str("3:::" + msg)
                self.sent_count += 1
            except asyncio.TimeoutError:
                pass
            if loop.time() - last_alive > 1:
                await ws.send_str("3:::ALIVE")
                last_alive = loop.time()

    def _put(self, msg: str):
        if self._queue is not None and self._ws is not None:
            self._queue.put_nowait(msg)

    def _setd(self, key: str, value):
        if isinstance(value, float):
            value = f"{value:.6f}".rstrip("0").rstrip(".") or "0"
        self._put(f"SETD^{key}^{value}")

    def _feedback(self, line: str):
        parts = line.split("^")
        if len(parts) < 3 or parts[0] not in ("SETD", "SETS"):
            return
        key, val = parts[1], parts[2]
        try:
            v = float(val)
        except ValueError:
            return
        m = re.match(r"^i\.(\d+)\.(mix|mute|solo)$", key)
        if m:
            ch, what = int(m.group(1)) + 1, m.group(2)
            if what == "mix":
                self._emit(f"/ch/{ch:02d}/mix/fader", X.db_to_fader(ui_value_to_db(v)))
            elif what == "mute":
                self._emit(f"/ch/{ch:02d}/mix/on", 0 if v else 1)
            else:
                self._emit(f"/-stat/solosw/{ch:02d}", int(v))
            return
        m = re.match(r"^a\.(\d+)\.mix$", key)
        if m:
            self._emit(f"/bus/{int(m.group(1)) + 1}/mix/fader", X.db_to_fader(ui_value_to_db(v)))

    # canonical (X Air) -> Soundcraft
    def send(self, address: str, *args):
        if not args:
            return                                  # queries: the Ui sends its whole state on connect
        a = args[0]
        m = RE_SEND.match(address)
        if m:
            ch, bus, what = int(m.group(1)) - 1, int(m.group(2)) - 1, m.group(3)
            if what == "level":
                self._setd(f"i.{ch}.aux.{bus}.value", ui_db_to_value(X.fader_to_db(float(a))))
            else:
                self._setd(f"i.{ch}.aux.{bus}.post", int(a == X.XAIR_TAP_POST))
                self._setd(f"i.{ch}.aux.{bus}.mute", 0)
            return
        m = RE_CHP.match(address)
        if m:
            ch, what = int(m.group(1)) - 1, m.group(2)
            if what == "mix/fader":
                self._setd(f"i.{ch}.mix", ui_db_to_value(X.fader_to_db(float(a))))
            elif what == "mix/on":
                self._setd(f"i.{ch}.mute", 0 if a else 1)
            elif what == "mix/pan":
                self._setd(f"i.{ch}.pan", round(float(a), 4))
            elif what == "config/name":
                self._put(f"SETS^i.{ch}.name^{str(a)[:12]}")
            return                                   # colours / EQ: not mapped for Ui yet
        m = RE_BUS.match(address)
        if m:
            n, what = int(m.group(1)) - 1, m.group(2)
            if what == "mix/fader":
                self._setd(f"a.{n}.mix", ui_db_to_value(X.fader_to_db(float(a))))
            elif what == "mix/on":
                self._setd(f"a.{n}.mute", 0 if a else 1)
            else:
                self._put(f"SETS^a.{n}.name^{str(a)[:12]}")
            return
        m = RE_SOLO.match(address)
        if m:
            self._setd(f"i.{int(m.group(1)) - 1}.solo", int(a))
            return
        if address == "/lr/mix/fader":
            self._setd("m.mix", ui_db_to_value(X.fader_to_db(float(a))))

    def configure(self, engine) -> bool:
        """Post-fader and unmuted sends to every speaker aux, aux names, auxes unmuted.
        Which aux goes to which output is set in the Ui's own patching."""
        buses = list(engine.speaker_buses) + [b for b in (engine.sub_bus, engine.booth_bus) if b]
        for s in engine.sources:
            for ch in s.channels:
                for bus in buses:
                    self.send(f"/ch/{ch:02d}/mix/{bus:02d}/tap", X.XAIR_TAP_POST)
        for sp in engine.speakers:
            self._put(f"SETS^a.{sp['bus'] - 1}.name^{sp['name'][:12]}")
            self._setd(f"a.{sp['bus'] - 1}.mute", 0)
        for b, name in ((engine.sub_bus, "SUB"), (engine.booth_bus, "BOOTH")):
            if b:
                self._put(f"SETS^a.{b - 1}.name^{name}")
                self._setd(f"a.{b - 1}.mute", 0)
        return True


def make_driver(profile: dict, ip: str, port: int):
    kind = profile.get("driver", "xair")
    if kind == "wing":
        return WingDriver(ip, port)
    if kind == "soundcraft":
        return SoundcraftDriver(ip, port, profile["name"])
    return X.XAir(ip, port)
