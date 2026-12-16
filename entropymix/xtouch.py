"""Behringer X-Touch Mackie Control (MC) -tilassa, USB:n kautta.

Kanavaliuska n (0–7) = lähde n (+ pankki):
  moottorifaderi   -> lähteen faderi (palaute liikuttaa faderia)
  V-Pot            -> valittu parametri (ks. ASSIGN)
  V-Potin painallus -> parametri oletukseen
  SELECT           -> valitse lähde (näkyy myös selaimessa)
  MUTE / SOLO      -> mute / cue
  REC              -> liike päälle/pois (viimeisin liiketyyppi, oletus kierto)
  Master-faderi    -> neliväylien master
  ASSIGN-napit     -> mitä V-Potit säätävät:
     TRACK=X  SEND=Y  PAN/SURROUND=leveys  PLUG-IN=kierto  EQ=suodin  INST=liikkeen nopeus
  BANK < >         -> seuraavat 8 lähdettä
  Jog-kiekko       -> crossfader (A ... B)
Näytöille kirjoitetaan lähteen nimi ja säädettävän parametrin arvo, ja näytön
taustaväri on sama kuin lähteen väri selainnäkymässä.

Huom. X-Touch käynnistetään MC-tilassa (pidä CH1 SELECT pohjassa
käynnistettäessä ja valitse MC). Xctl-tilassa se puhuu suoraan XR18:lle eikä tälle ohjelmalle.
"""
from __future__ import annotations

import asyncio
import logging
import threading

from .engine import Engine
from . import xair as X
from .model import PARAMS, DEFAULTS

log = logging.getLogger("xtouch")

N_FADER_TOUCH = 104
N_REC, N_SOLO, N_MUTE, N_SELECT, N_VPOT_PUSH = 0, 8, 16, 24, 32
N_ASSIGN = {40: "x", 41: "y", 42: "width", 43: "rotation", 44: "filter", 45: "motion_speed"}
N_BANK_L, N_BANK_R = 46, 47
CC_VPOT, CC_RING = 16, 48
CC_JOG = 60          # jog-kiekko -> crossfader
# Näyttöjen värit (X-Touch MC-tila): 0 pois, 1 punainen, 2 vihreä, 3 keltainen,
# 4 sininen, 5 magenta, 6 syaani, 7 valkoinen. Järjestys vastaa selainnäkymän
# lähdevärejä (static/index.html: PALETTE), joten kanava näyttää samalta molemmissa.
# Scribble strip colours matching the UI palette: Red, Blue, Lime, Violet, Sand, Aqua, Chalk, Orchid
# (X-Touch: 1 red, 2 green, 3 yellow, 4 blue, 5 magenta, 6 cyan, 7 white)
XT_COLORS = [1, 4, 2, 5, 3, 6, 7, 5]
LABEL = {"x": "X", "y": "Y", "width": "Leveys", "rotation": "Kierto",
         "filter": "Suodin", "motion_speed": "Nopeus"}
STEP = {"x": 0.02, "y": 0.02, "width": 0.02, "rotation": 3.0, "filter": 0.02,
        "motion_speed": 0.003}


class XTouch:
    def __init__(self, engine: Engine, port_match: str = "X-Touch"):
        self.engine, self.port_match = engine, port_match
        self.assign = "x"
        self.bank = 0
        self.touched: set[int] = set()
        self.last_motion: dict[int, str] = {}
        self.inp = self.out = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self._lock = threading.Lock()

    # ------------------------------------------------------------ yhteys
    async def start(self):
        try:
            import mido
            import rtmidi  # noqa: F401  (mido's MIDI backend)
        except ImportError:
            log.warning("X-Touch support not installed (pip install -r requirements-xtouch.txt) – continuing without it")
            return
        self.loop = asyncio.get_running_loop()
        self.engine.listeners.append(self._on_change)
        asyncio.create_task(self._connect_loop(mido))

    async def _connect_loop(self, mido):
        """Etsii X-Touchia 3 s välein, joten sen voi kytkeä myös kesken keikan."""
        while True:
            if self.out is None:
                try:
                    ins = [n for n in mido.get_input_names() if self.port_match.lower() in n.lower()]
                    outs = [n for n in mido.get_output_names() if self.port_match.lower() in n.lower()]
                    if ins and outs:
                        self.out = mido.open_output(outs[0])
                        self.inp = mido.open_input(ins[0], callback=self._midi_cb)
                        log.info("X-Touch connected: %s", ins[0])
                        self.refresh_all()
                        self.engine.set_ctl("xtouch", {"connected": True})
                except Exception as e:
                    log.debug("X-Touch ei saatavilla: %s", e)
                    self._close()
            else:
                try:
                    if not any(self.port_match.lower() in n.lower() for n in mido.get_output_names()):
                        log.info("X-Touch disconnected")
                        self._close()
                        self.engine.set_ctl("xtouch", {"connected": False})
                except Exception:
                    pass
            await asyncio.sleep(3)

    def _close(self):
        for p in (self.inp, self.out):
            try:
                p and p.close()
            except Exception:
                pass
        self.inp = self.out = None

    def _send(self, msg):
        if self.out is None:
            return
        try:
            with self._lock:
                self.out.send(msg)
        except Exception:
            self._close()

    # ------------------------------------------------------- MIDI sisään
    def _midi_cb(self, msg):  # mido-säie -> asyncio
        if self.loop:
            self.loop.call_soon_threadsafe(self._handle, msg)

    def _src(self, strip: int):
        return self.engine.source(self.bank * 8 + strip)

    def _handle(self, msg):
        e = self.engine
        if msg.type == "pitchwheel":
            val = (msg.pitch + 8192) / 16383
            db = X.fader_to_db(val)
            db = -90.0 if db == float("-inf") else round(db, 1)
            if msg.channel == 8:
                e.set_master(db, origin="xtouch")
            else:
                s = self._src(msg.channel)
                if s:
                    e.set_param(s.id, "fader", db, origin="xtouch")
            return
        if msg.type == "control_change" and msg.control == CC_JOG:
            ticks = msg.value & 0x3F
            if msg.value & 0x40:
                ticks = -ticks
            e.set_xfade(e.xfade + ticks * 0.01, origin="xtouch")
            return
        if msg.type == "control_change" and CC_VPOT <= msg.control < CC_VPOT + 8:
            s = self._src(msg.control - CC_VPOT)
            if not s:
                return
            ticks = msg.value & 0x3F
            if msg.value & 0x40:
                ticks = -ticks
            p = self.assign
            if p == "motion_speed":          # hitaat nopeudet tarkasti: kerroin per klikki
                v = getattr(s, p)
                v = max(0.002, v) * (1.12 ** ticks) if ticks > 0 else (v * (1.12 ** ticks) if v > 0.0021 else 0.0)
                e.set_param(s.id, p, min(0.2, v), origin="xtouch")
            else:
                e.set_param(s.id, p, getattr(s, p) + ticks * STEP[p], origin="xtouch")
            return
        if msg.type not in ("note_on", "note_off"):
            return
        n, down = msg.note, msg.type == "note_on" and msg.velocity > 0
        if N_FADER_TOUCH <= n <= N_FADER_TOUCH + 8:
            (self.touched.add if down else self.touched.discard)(n - N_FADER_TOUCH)
            return
        if not down:
            return
        if n in N_ASSIGN:
            self.assign = N_ASSIGN[n]
            self.refresh_all()
        elif n in (N_BANK_L, N_BANK_R):
            maxbank = max(0, (len(e.sources) - 1) // 8)
            self.bank = max(0, min(maxbank, self.bank + (1 if n == N_BANK_R else -1)))
            self.refresh_all()
        elif n < 40:
            group, strip = divmod(n, 8)
            s = self._src(strip)
            if not s:
                return
            if group == 0:  # REC = liike
                if s.motion == "off":
                    e.set_param(s.id, "motion", self.last_motion.get(s.id, "orbit"), "xtouch")
                else:
                    self.last_motion[s.id] = s.motion
                    e.set_param(s.id, "motion", "off", "xtouch")
            elif group == 1:
                e.set_param(s.id, "cue", not s.cue, "xtouch")
            elif group == 2:
                e.set_param(s.id, "mute", not s.mute, "xtouch")
            elif group == 3:
                self.selected = s.id
                self.refresh_all()
            elif group == 4:
                e.set_param(s.id, self.assign, DEFAULTS[self.assign], "xtouch")

    # ------------------------------------------------------ palaute ulos
    def _on_change(self, sid, param, value, origin):
        if self.out is None:
            return
        if sid is None:
            if param == "sources":
                self.bank = min(self.bank, max(0, (len(self.engine.sources) - 1) // 8))
                self.refresh_all()
                return
            if param == "master" and 8 not in self.touched:
                self._fader(8, value)
            return
        strip = sid - self.bank * 8
        if not 0 <= strip < 8:
            return
        if param == "fader" and (origin != "xtouch") and strip not in self.touched:
            self._fader(strip, value)
        elif param in ("mute", "cue", "motion"):
            self._leds(strip)
        if param == self.assign:
            self._ring(strip)
            self._lcd(strip)

    def _fader(self, ch: int, db: float):
        import mido
        v = int(round(X.db_to_fader(db) * 16383))
        self._send(mido.Message("pitchwheel", channel=ch, pitch=v - 8192))

    def _note(self, note: int, on: bool):
        import mido
        self._send(mido.Message("note_on", note=note, velocity=127 if on else 0))

    def _leds(self, strip: int):
        s = self._src(strip)
        self._note(N_REC + strip, bool(s and s.motion != "off"))
        self._note(N_SOLO + strip, bool(s and s.cue))
        self._note(N_MUTE + strip, bool(s and s.mute))
        self._note(N_SELECT + strip, False)

    def _ring(self, strip: int):
        import mido
        s = self._src(strip)
        if not s:
            self._send(mido.Message("control_change", control=CC_RING + strip, value=0))
            return
        lo, hi = PARAMS[self.assign]
        frac = (getattr(s, self.assign) - lo) / (hi - lo)
        if self.assign == "motion_speed":
            frac = (getattr(s, self.assign) / 0.2) ** (1 / 3)
        pos = 1 + int(round(max(0, min(1, frac)) * 10))
        mode = 1 if lo < 0 else 2   # kaksisuuntainen arvo keskeltä, muuten täyttyvä
        self._send(mido.Message("control_change", control=CC_RING + strip, value=(mode << 4) | pos))

    def _lcd(self, strip: int):
        s = self._src(strip)
        top = (s.name if s else "")[:7].ljust(7)
        if s:
            v = getattr(s, self.assign)
            bottom = f"{v:+.0f}" if self.assign == "rotation" else f"{v:+.2f}"
            bottom = bottom[:7].ljust(7)
        else:
            bottom = " " * 7
        self._sysex_text(strip * 7, top)
        self._sysex_text(56 + strip * 7, bottom)

    def _sysex_text(self, offset: int, text: str):
        import mido
        data = [0x00, 0x00, 0x66, 0x14, 0x12, offset] + [ord(c) if 32 <= ord(c) < 127 else 32
                                                          for c in _ascii(text)]
        self._send(mido.Message("sysex", data=data))

    def _colors(self):
        """Näyttöjen taustavärit lähteiden mukaan: F0 00 00 66 14 72 c1..c8 F7."""
        import mido
        cols = []
        for strip in range(8):
            s = self._src(strip)
            cols.append(XT_COLORS[s.id % len(XT_COLORS)] if s else 0)
        self._send(mido.Message("sysex", data=[0x00, 0x00, 0x66, 0x14, 0x72] + cols))

    def refresh_all(self):
        self._colors()
        for n, p in N_ASSIGN.items():
            self._note(n, p == self.assign)
        for strip in range(8):
            s = self._src(strip)
            self._fader(strip, s.fader if s else -90)
            self._leds(strip)
            self._ring(strip)
            self._lcd(strip)
        self._fader(8, self.engine.master)


def _ascii(t: str) -> str:
    return t.translate(str.maketrans("äöåÄÖÅ", "aoaAOA"))
