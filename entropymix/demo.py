"""Demo mixer: an XR18 simulated inside EntropyMix, for trying the UI without hardware.

Pick "Demo mixer" in Setup → Mixer (or set ip = "demo" in config.toml). The X Air client
then hands its OSC messages to this class instead of the network. It answers like an
XR18: /xinfo, queries (links off, post-fader taps), and /meters/1 with
  - input channels that play "music": a 124 BPM pulse, phrases with breakdowns, decks
    that get louder and quieter at their own pace (never silent), a little L/R difference,
  - speaker buses, FX returns and Main L/R summed from what EntropyMix sends
    (send level × channel fader × mute), so the meters, heatmap and rays follow the map.
Nothing leaves the computer. Automatic search never picks the demo on its own.
"""
from __future__ import annotations

import asyncio
import math
import random
import struct
from typing import Callable

from pythonosc.osc_message import OscMessage
from pythonosc.osc_message_builder import OscMessageBuilder

from .xair import fader_to_db, XAIR_TAP_POST

DEMO_IP = "demo"
DEMO_FX = {"1": 28, "2": 10, "3": 0, "4": 13}   # /fx/N/type: Stereo GEQ, Stereo Delay, Hall, Chorus
DEMO_INFO = {"name": "Demo mixer", "model": "Demo mixer", "fw": "simulated"}

CHANNELS, BUSES, FX = 16, 6, 4
# snapshots the demo "has": name, then channel names / links / USB it sets when loaded
SNAPS = {1: ("Band", {"names": {1: "Kick", 2: "Snare", 3: "Bass", 5: "Keys L", 6: "Keys R", 7: "Vox"},
                      "links": [5], "usb": []}),
         2: ("DJ + mic", {"names": {1: "Deck A L", 2: "Deck A R", 3: "Deck B L", 4: "Deck B R", 9: "MC"},
                          "links": [1, 3], "usb": [1, 2, 3, 4]})}
BPM = 124.0
METER_HZ = 20
QUIET = 0.3                                       # the quiet stretch: about -10 dB
SILENT = -90.0


def _build(addr: str, *args) -> bytes:
    b = OscMessageBuilder(addr)
    for a in args:
        if isinstance(a, (bytes, bytearray)):
            b.add_arg(bytes(a), "b")
        else:
            b.add_arg(a)
    return b.build().dgram


def _fader_db(f) -> float:
    """X Air fader / send value 0..1 -> dB (0.75 = 0 dB)."""
    return fader_to_db(float(f or 0))


def _sum_db(dbs) -> float:
    p = sum(10 ** (d / 10) for d in dbs if d > -120)
    return max(SILENT, 10 * math.log10(p)) if p > 0 else SILENT


class _Voice:
    """One input "track": a stereo pair or a mono channel with its own character."""

    def __init__(self, rng: random.Random, kind: str):
        self.kind = kind                         # "beat" (DJ deck), "pad", "voice"
        self.base = rng.uniform(-16, -10)
        self.period = rng.uniform(70, 160)       # seconds per play/rest cycle
        self.phase = rng.uniform(0.05, 0.35)      # everything plays loud at first, then takes turns
        self.duty = rng.uniform(0.6, 0.85)       # share of the cycle it plays
        self.lr = rng.uniform(-1.5, 1.5)         # L/R level difference (dB)
        self.wob = rng.uniform(0.05, 0.2)

    def activity(self, t: float) -> float:
        """QUIET..1: plays loud, then a quieter stretch. Never silent: a channel that is
        set up always shows signal, so a fader or send can always be tried."""
        p = (t / self.period + self.phase) % 1.0
        fade = 8.0 / self.period
        if p < fade:
            a = p / fade
        elif p < self.duty - fade:
            a = 1.0
        elif p < self.duty:
            a = (self.duty - p) / fade
        else:
            a = 0.0
        return QUIET + (1 - QUIET) * a

    def level(self, t: float, noise: float) -> float:
        a = self.activity(t)
        if a <= 0.001:
            return SILENT
        beat = 60.0 / BPM
        bar = int(t / (beat * 4))
        breakdown = bar % 32 >= 28                # 4 bars of breakdown every 32
        db = self.base
        if self.kind == "beat":
            if breakdown:
                db -= 7
            else:
                db += 5 * math.exp(-((t % beat) / 0.11)) - 2.5           # kick
                db += 1.5 * math.exp(-(((t + beat / 2) % beat) / 0.05))  # off-beat hat
        elif self.kind == "pad":
            db += 3 * math.sin(2 * math.pi * t * self.wob) - (0 if breakdown else 3)
        else:                                     # voice: phrases of syllables with gaps
            ph = (t / (beat * 8)) % 1.0
            db += 4 * abs(math.sin(t * 7.3)) - 3 - (14 if ph > 0.7 else 0)   # breath between phrases
        return db + 20 * math.log10(a) + noise


class DemoMixer:
    def __init__(self, deliver: Callable[[bytes], None], seed: int = 7):
        self.deliver = deliver                    # hands a reply packet to the client
        self.state: dict[str, object] = {}
        self.used: set[int] = set()               # channels EntropyMix has set up: only these play
        rng = random.Random(seed)
        kinds = ["beat", "beat", "beat", "beat", "pad", "voice", "pad", "beat"]
        self.voices = [_Voice(rng, k) for k in kinds]   # one per channel pair 1-2 … 15-16
        self.rng = random.Random(seed + 1)
        self.t0: float | None = None
        self.meter_until = 0.0
        self._task: asyncio.Task | None = None

    # ------------------------------------------------------------ OSC in/out
    def receive(self, dgram: bytes):
        try:
            m = OscMessage(dgram)
        except Exception:
            return
        a, args = m.address, list(m.params)
        if a == "/xinfo":
            self._reply("/xinfo", DEMO_IP, DEMO_INFO["name"], DEMO_INFO["model"], DEMO_INFO["fw"])
        elif a == "/meters":
            if args and args[0] == "/meters/1":
                self._subscribe()
        elif a == "/-snap/load":
            self._load_snap(int(args[0]) if args else 0)
        elif not args:                            # query: answer with what we hold
            self._reply(a, self.state.get(a, self._default(a)))
        else:
            self.state[a] = args[0]
            if a.startswith("/ch/"):
                try:
                    self.used.add(int(a[4:6]))
                except ValueError:
                    pass

    def _load_snap(self, n: int):
        """Like the XR18: a snapshot replaces names, links, inputs – and whatever was routed."""
        if n not in SNAPS:
            return
        snap = SNAPS[n][1]
        for c in range(1, CHANNELS + 1):
            self.state[f"/ch/{c:02d}/config/name"] = snap["names"].get(c, "")
            self.state[f"/ch/{c:02d}/preamp/rtnsw"] = int(c in snap["usb"])
            self.state[f"/ch/{c:02d}/mix/on"] = 1
            for b in range(1, BUSES + 1):
                self.state[f"/ch/{c:02d}/mix/{b:02d}/level"] = 0.0
        for a in range(1, CHANNELS, 2):
            self.state[f"/config/chlink/{a}-{a + 1}"] = int(a in snap["links"])

    @staticmethod
    def _default(a: str):
        if a.startswith("/fx/") and a.endswith("/type"):   # like a real rig: an EQ in FX 1, delay, hall, chorus
            return DEMO_FX.get(a.split("/")[2], 0)
        if a.startswith("/-snap/") and a.endswith("/name"):
            try:
                return SNAPS.get(int(a.split("/")[2]), ("",))[0]
            except ValueError:
                return ""
        if a.endswith("/name"):
            return ""
        if a.endswith("/tap"):
            return XAIR_TAP_POST
        if a.endswith("/fader"):
            return 0.75
        if a.endswith("/on") or a.endswith("/mix/lr"):
            return 1
        if a.endswith("/mix/pan"):
            return 0.5
        return 0                                  # links off, send levels at -inf

    def _reply(self, addr: str, *args):
        dgram = _build(addr, *args)
        try:
            asyncio.get_running_loop().call_soon(self.deliver, dgram)
        except RuntimeError:                      # no loop (tests): deliver right away
            self.deliver(dgram)

    def _subscribe(self):
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self.meter_until = loop.time() + 10
        if self._task is None or self._task.done():
            self._task = loop.create_task(self._meter_loop())

    def stop(self):
        if self._task:
            self._task.cancel()
            self._task = None

    async def _meter_loop(self):
        loop = asyncio.get_running_loop()
        if self.t0 is None:
            self.t0 = loop.time()
        while loop.time() < self.meter_until:
            self.deliver(_build("/meters/1", self.meter_blob(loop.time() - self.t0)))
            await asyncio.sleep(1 / METER_HZ)

    # ------------------------------------------------------------ the signal
    def _get(self, addr: str):
        return self.state.get(addr, self._default(addr))

    def channel_levels(self, t: float) -> list[float]:
        out = []
        for c in range(CHANNELS):
            if c + 1 not in self.used:                # nothing plugged in: silent, like a real input
                out.append(-math.inf)
                continue
            v = self.voices[c // 2]
            noise = self.rng.uniform(-1.5, 0)
            lvl = v.level(t, noise)
            if lvl > SILENT and c % 2:
                lvl += v.lr
            out.append(min(0.0, lvl) if lvl > SILENT else -math.inf)
        return out

    def meters(self, t: float) -> list[float]:
        """The 40 values of X Air /meters/1 at time t (dBFS)."""
        ch = self.channel_levels(t)
        post = []                                 # channel after fader and mute
        for c in range(CHANNELS):
            p = f"/ch/{c + 1:02d}/mix"
            on = int(self._get(f"{p}/on") or 0)
            post.append(ch[c] + _fader_db(self._get(f"{p}/fader")) if on else -math.inf)

        def send_sum(bus: int) -> float:
            dbs = []
            for c in range(CHANNELS):
                pre = int(self._get(f"/ch/{c + 1:02d}/mix/{bus:02d}/tap") or XAIR_TAP_POST) != XAIR_TAP_POST
                on = int(self._get(f"/ch/{c + 1:02d}/mix/on") or 0)
                src = (ch[c] if on else -math.inf) if pre else post[c]   # mute silences pre sends too
                dbs.append(src + _fader_db(self._get(f"/ch/{c + 1:02d}/mix/{bus:02d}/level")))
            return _sum_db(dbs)

        aux = [SILENT, SILENT]
        fx_sends = [send_sum(6 + k) for k in range(1, FX + 1)]     # FX1-4 sends = mix 07-10
        fx_rtn = []
        for k in range(FX):                       # a return is its send, a little softer and wider
            fx_rtn += [fx_sends[k] - 3, fx_sends[k] - 3.5]
        buses = [send_sum(b) for b in range(1, BUSES + 1)]
        lr = []
        for side in (0, 1):                       # Main L/R: channel pan, constant power
            dbs = []
            for c in range(CHANNELS):
                if int(self._get(f"/ch/{c + 1:02d}/mix/lr") or 0):
                    pan = min(1.0, max(0.0, float(self._get(f"/ch/{c + 1:02d}/mix/pan"))))
                    g = math.sin(pan * math.pi / 2) if side else math.cos(pan * math.pi / 2)
                    dbs.append(post[c] + 20 * math.log10(max(g, 1e-6)))
            on = int(self._get("/lr/mix/on") or 0)
            lr.append(_sum_db(dbs) + _fader_db(self._get("/lr/mix/fader")) if on else SILENT)
        mon = [SILENT, SILENT]
        vals = ch + aux + fx_rtn + buses + fx_sends + lr + mon
        return [max(SILENT, min(0.0, v)) for v in vals]

    def meter_blob(self, t: float) -> bytes:
        vals = self.meters(t)
        return struct.pack(f"<i{len(vals)}h", len(vals), *[int(round(v * 256)) for v in vals])
