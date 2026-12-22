"""Behringer X Air (XR18) / X32 connection over OSC, and value conversions.

One UDP socket both sends and receives: the XR18 answers to the port the message
came from. The /xremote subscription is renewed every 8 s, so the XR18 also reports
changes (faders, mutes) made from other controllers.
"""
from __future__ import annotations

import asyncio
import time
from collections import deque
import logging
import math
import struct
from typing import Callable

from pythonosc.osc_message import OscMessage
from pythonosc.osc_bundle import OscBundle
from pythonosc.osc_message_builder import OscMessageBuilder

log = logging.getLogger("xair")

# ---------------------------------------------------------------------------
# Value conversions (Behringer X32/X Air laws)
# ---------------------------------------------------------------------------

def db_to_fader(db: float) -> float:
    """dB -> the X Air's fader/send value 0..1 (0.75 = 0 dB, 1.0 = +10 dB)."""
    if db is None or db <= -90 or math.isinf(db):
        return 0.0
    if db < -60:
        f = (db + 90) / 480
    elif db < -30:
        f = (db + 70) / 160
    elif db < -10:
        f = (db + 50) / 80
    else:
        f = (db + 30) / 40
    return min(1.0, max(0.0, f))


def fader_to_db(f: float) -> float:
    if f <= 0:
        return -math.inf
    if f < 0.0625:
        return f * 480 - 90
    if f < 0.25:
        return f * 160 - 70
    if f < 0.5:
        return f * 80 - 50
    return f * 40 - 30


def gain_to_db(g: float) -> float:
    return -math.inf if g <= 1e-6 else 20 * math.log10(g)


def quantize_fader(f: float) -> float:
    """The XR18's levels have 1024 steps; rounding avoids needless sends."""
    return round(f * 1023) / 1023


def hz_to_eqf(hz: float) -> float:
    """20 Hz..20 kHz, logarithmic -> 0..1."""
    hz = min(20000.0, max(20.0, hz))
    return math.log(hz / 20) / math.log(1000)


def eqgain_to_float(db: float) -> float:
    return min(1.0, max(0.0, (db + 15) / 30))


def q_to_float(q: float) -> float:
    q = min(10.0, max(0.3, q))
    return math.log(10 / q) / math.log(10 / 0.3)


def headamp_db_to_float(db: float) -> float:
    return min(1.0, max(0.0, (db + 12) / 72))


# ---------------------------------------------------------------------------
# Mixer profiles. The X Air and X32 series speak nearly the same OSC;
# they differ in the number of buses and a few addresses.
# ---------------------------------------------------------------------------
PROFILES = {
    # XR18 / X18 / XR16 / XR12: 6 aux buses, channels /ch/01–16
    "xr18": {"name": "XR18", "port": 10024, "buses": 6, "channels": 16, "headamps": 16,
             "bus": "/bus/{n}", "headamp": "/headamp/{ch:02d}/gain", "main_pair": True},
    # X32 / M32 (also Compact, Producer, Rack): 16 mix buses, channels /ch/01–32
    "x32": {"name": "X32", "port": 10023, "buses": 16, "channels": 32, "headamps": 32,
            "bus": "/bus/{n:02d}", "headamp": "/headamp/{i:03d}/gain", "main_pair": False},
    # Behringer WING (also Compact, Rack): own OSC on UDP 2223, 16 buses, 40 channels
    "wing": {"name": "WING", "port": 2223, "buses": 16, "channels": 40, "headamps": 0,
             "bus": "/bus/{n}", "headamp": "", "main_pair": False, "driver": "wing"},
    # Soundcraft Ui series: the mixer's WebSocket; buses = aux outputs
    "ui24r": {"name": "Ui24R", "port": 80, "buses": 8, "channels": 22, "headamps": 0,
              "bus": "/bus/{n}", "headamp": "", "main_pair": False, "driver": "soundcraft"},
    "ui16": {"name": "Ui16", "port": 80, "buses": 4, "channels": 12, "headamps": 0,
             "bus": "/bus/{n}", "headamp": "", "main_pair": False, "driver": "soundcraft"},
    "ui12": {"name": "Ui12", "port": 80, "buses": 2, "channels": 8, "headamps": 0,
             "bus": "/bus/{n}", "headamp": "", "main_pair": False, "driver": "soundcraft"},
}


def profile(model: str) -> dict:
    return PROFILES.get(str(model).lower(), PROFILES["xr18"])


# X Air routing sources (/routing/aux/NN/src), from the behringer.world X-Air OSC wiki:
# Ch01-16, AuxL-R, Fx1L-Fx4R, Bus1-6, Send1-4, L, R, U1-18
def xair_aux_src(kind: str, n: int = 1) -> int:
    if kind == "bus":
        return 25 + n          # Bus1 = 26
    if kind == "send":
        return 31 + n          # Send1 = 32
    if kind == "L":
        return 36
    if kind == "R":
        return 37
    raise ValueError(kind)


XAIR_POS_POST = 10            # /routing/aux/NN/pos: ... PRE+M, POST
XAIR_TAP_POST = 4             # /ch/NN/mix/BB/tap: IN, PREEQ, POSTEQ, PRE, POST, GRP
XAIR_TAP_PRE = 3

# Main L/R as speakers 7–8: internal "bus numbers"
MAIN_L, MAIN_R = 101, 102


PAN_LAWS = ("power", "linear", "balance")


def pan_split(gl: float, gr: float, law: str = "power") -> tuple[float, float]:
    """L/R level pair -> (channel fader as linear gain, pan 0..1), for the mixer's pan law:
    power   – L = F·cos θ, R = F·sin θ (θ = pan·π/2), −3 dB in the centre (assumed default)
    linear  – L = F·(1−p), R = F·p, −6 dB in the centre
    balance – L = F·min(1, 2(1−p)), R = F·min(1, 2p), 0 dB in the centre
    Which one the XR18 uses is to be measured ([panning] main_pan_law)."""
    if max(gl, gr) < 1e-9:
        return 0.0, 0.5
    if law == "linear":
        f = gl + gr
        return f, gr / f
    if law == "balance":
        f = max(gl, gr)
        return f, (gr / (2 * f) if gl >= gr else 1 - gl / (2 * f))
    return math.hypot(gl, gr), math.atan2(gr, gl) / (math.pi / 2)

# Names for .scn files (X-Air Edit's text format)
def xair_aux_src_name(kind: str, n: int = 1) -> str:
    return {"bus": f"Bus{n}", "send": f"Send{n}", "L": "L", "R": "R"}[kind]


# EQ band types on the X Air
EQ_LCUT, EQ_LSHV, EQ_PEQ, EQ_VEQ, EQ_HSHV, EQ_HCUT = range(6)


# ---------------------------------------------------------------------------
# OSC connection
# ---------------------------------------------------------------------------

# X Air /meters/1 (40 values): 16 channels pre, aux L/R + fx1-4 return L/R (10), buses 1-6 pre,
# fx sends 1-4, L/R post, monitor L/R. Values int16 little-endian, 1/256 dB.
XAIR_METER_BUS0, XAIR_METER_LR0 = 26, 36
XAIR_METER_RTN0 = 18                 # fx1 return L; fx N return L/R = 18 + 2(N-1), +1


def parse_meter_blob(blob: bytes) -> list[float]:
    if len(blob) < 4:
        return []
    n = struct.unpack_from("<i", blob, 0)[0]
    n = max(0, min(n, (len(blob) - 4) // 2))
    return [v / 256.0 for v in struct.unpack_from(f"<{n}h", blob, 4)]


def xair_meter_index(bus: int) -> int | None:
    """A bus's / Main L/R's place in the /meters/1 list."""
    if bus == MAIN_L:
        return XAIR_METER_LR0
    if bus == MAIN_R:
        return XAIR_METER_LR0 + 1
    if 1 <= bus <= 6:
        return XAIR_METER_BUS0 + bus - 1
    return None


class _Proto(asyncio.DatagramProtocol):
    def __init__(self, owner: "XAir"):
        self.owner = owner

    def datagram_received(self, data, addr):
        self.owner._on_packet(data, addr)

    def error_received(self, exc):
        log.debug("UDP-virhe: %s", exc)


class XAir:
    def __init__(self, ip: str, port: int = 10024):
        # ip = "auto": find the mixer on the local network with an /xinfo broadcast
        self.auto = str(ip).lower() in ("auto", "", "0.0.0.0")
        self.ip, self.port = (None if self.auto else ip), port
        self.transport: asyncio.DatagramTransport | None = None
        self.on_message: Callable[[str, list], None] | None = None
        self.last_rx = 0.0
        self.sent_count = 0
        self.meters = False          # True: subscribe to /meters/1 (X Air only)
        self.info: dict = {}         # /xinfo answer: ip, name, model, firmware
        self.found: dict[str, dict] = {}   # every mixer that answered on the network (ip -> info)
        self.demo = None             # DemoMixer when ip = "demo" (simulated XR18), LocalMixer when "local"
        # pacing (see send): token bucket, and the queue of addresses waiting with their newest message
        self._tokens, self._tok_t = float(self.BURST), time.monotonic()
        self._q: deque[str] = deque()
        self._qd: dict[str, bytes] = {}
        self._draining = False
        self.burst_total = self.burst_done = 0
        self.hold = False            # True: only queries (and force=True) go out – see mixerstate
        self._use_demo()

    @property
    def connected(self) -> bool:
        return self.last_rx > 0 and time.monotonic() - self.last_rx < 12

    async def start(self):
        loop = asyncio.get_running_loop()
        self.transport, _ = await loop.create_datagram_endpoint(
            lambda: _Proto(self), local_addr=("0.0.0.0", 0), allow_broadcast=True)
        asyncio.create_task(self._keepalive())

    # Pacing: a burst of hundreds of messages at once (Configure, connecting) overflows the
    # mixer's input and some are lost. Up to BURST go out at once, then RATE per second.
    RATE, BURST = 1000.0, 40

    def send(self, address: str, *args, force: bool = False):
        if not self.transport or not self.ip:
            return
        if self.hold and args and not force:     # the mixer is handed back (or being read): hands off
            return
        b = OscMessageBuilder(address)
        for a in args:
            if isinstance(a, bool):
                b.add_arg(int(a), "i")
            elif isinstance(a, int):
                b.add_arg(a, "i")
            elif isinstance(a, float):
                b.add_arg(a, "f")
            else:
                b.add_arg(str(a), "s")
        dgram = b.build().dgram
        if self.local:                           # this computer: no network to overload, and a change lands whole
            self._sendto(dgram)
            return
        now = time.monotonic()
        tokens = min(self.BURST, self._tokens + (now - self._tok_t) * self.RATE)
        self._tok_t = now
        q = self._q
        if not q and tokens >= 1:
            self._tokens = tokens - 1
            self._sendto(dgram)
            return
        self._tokens = tokens
        if address in self._qd:                  # still waiting: send only the newest value, in its old place
            self._qd[address] = dgram
            return
        if not q:                                # a new burst starts: count it for the progress bar
            self.burst_total, self.burst_done = 0, 0
        q.append(address)
        self._qd[address] = dgram
        self.burst_total += 1
        if not self._draining:
            self._draining = True
            try:
                asyncio.get_running_loop().create_task(self._drain())
            except RuntimeError:                 # no loop (tests): send right away
                while q:
                    self._sendto(self._qd.pop(q.popleft()))
                self._draining = False

    async def _drain(self):
        q = self._q
        try:
            while q:
                await asyncio.sleep(1 / self.RATE)
                for _ in range(min(len(q), max(1, int(self.RATE / 1000)))):
                    self._sendto(self._qd.pop(q.popleft()))
                    self.burst_done += 1
        finally:
            self._draining = False

    def _sendto(self, dgram: bytes):
        if self.demo:
            self.demo.receive(dgram)
            self.sent_count += 1
            return
        try:
            self.transport.sendto(dgram, (self.ip, self.port))
            self.sent_count += 1
        except OSError as e:  # network gone: don't crash the program
            log.debug("OSC send failed: %s", e)

    def select(self, ip: str | None):
        """Switches the controlled mixer. None = automatic (the first one found)."""
        self.auto = not ip
        self.ip = ip or None
        self.last_rx, self.info = 0.0, {}
        self._use_demo()
        log.info("Mixer selection: %s", ip or "auto")

    def _use_demo(self):
        """Start or stop the built-in demo mixer (or this computer's own sound) to match the
        selected address."""
        from .demo import DemoMixer, DEMO_IP
        from .localaudio import LocalMixer, LOCAL_IP
        want = {DEMO_IP: DemoMixer, LOCAL_IP: LocalMixer}.get(self.ip or "")
        if self.demo and type(self.demo) is not want:
            self.demo.stop()
            self.demo = None
        if want and not self.demo:
            self.demo = want(self._from_demo)

    @property
    def local(self):
        """LocalMixer when this computer plays the sound itself (ip "local"), else None."""
        from .localaudio import LocalMixer
        return self.demo if isinstance(self.demo, LocalMixer) else None

    def _from_demo(self, dgram: bytes):
        if self.demo:                            # a late reply after switching away is dropped
            self._on_packet(dgram, (self.ip, self.port))

    def progress(self) -> tuple[int, int] | None:
        """(sent, total) of the burst still going out, None when nothing is waiting."""
        if not self._q:
            return None
        return self.burst_done, self.burst_total

    def search(self):
        """Ask the network for mixers right now (also done every few seconds anyway)."""
        self._broadcast_info()

    def mixers(self) -> list[dict]:
        """Mixers found on the network (answered within 30 s)."""
        from .demo import DEMO_IP, DEMO_INFO
        from .localaudio import LOCAL_IP, LOCAL_INFO
        now = time.monotonic()
        found = [dict(v, ip=k) for k, v in sorted(self.found.items())
                 if now - v["t"] < 30 and k not in (DEMO_IP, LOCAL_IP)]
        # always offered, never picked by auto
        return found + [dict(LOCAL_INFO, ip=LOCAL_IP), dict(DEMO_INFO, ip=DEMO_IP)]

    def _broadcast_info(self):
        try:
            self.transport.sendto(OscMessageBuilder("/xinfo").build().dgram, ("255.255.255.255", self.port))
        except OSError as e:
            log.debug("Broadcast failed: %s", e)

    async def _keepalive(self):
        while True:
            if not self.ip:                      # searching: broadcast every 2 s until a mixer answers
                self._broadcast_info()
                await asyncio.sleep(2)
                continue
            self._broadcast_info()               # keep the list of other mixers on the network up to date
            self.send("/xremote")
            self.send("/xinfo")
            if self.meters:
                self.send("/meters", "/meters/1")
            await asyncio.sleep(8)

    def _on_packet(self, data: bytes, addr=None):
        if addr and data.startswith(b"/xinfo"):  # anyone who answers goes on the pick list
            try:
                a = [str(x) for x in OscMessage(data).params] + ["", "", "", ""]
                self.found[addr[0]] = {"name": a[1], "model": a[2], "fw": a[3],
                                       "t": time.monotonic()}
            except Exception:
                pass
        if self.ip is None and addr and self.auto:
            self.ip = addr[0]
            log.info("Mixer found at %s", self.ip)
        elif addr and addr[0] != self.ip:
            return                               # answers from other devices are ignored
        self.last_rx = time.monotonic()
        try:
            if data.startswith(b"#bundle"):
                for item in OscBundle(data):
                    if isinstance(item, OscMessage):
                        self._dispatch(item)
            else:
                self._dispatch(OscMessage(data))
        except Exception as e:  # broken packet
            log.debug("OSC parse error: %s", e)

    def _dispatch(self, msg: OscMessage):
        if msg.address == "/xinfo":
            a = [str(x) for x in msg.params] + ["", "", "", ""]
            self.info = {"ip": a[0], "name": a[1], "model": a[2], "fw": a[3]}
        if self.on_message:
            self.on_message(msg.address, list(msg.params))
