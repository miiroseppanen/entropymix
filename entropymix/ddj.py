"""Pioneer DDJ-SB as a controller for EntropyMix, next to Mixxx.

Mixxx plays the music (decks, jogs, cue, loops, EQ) with its own DDJ-SB mapping and sends
each deck to its own pair of XR18 USB returns (Deck 1 → USB 1-2 … Deck 4 → USB 7-8).
EntropyMix opens the same MIDI port (macOS lets several programs read one controller)
and takes the mixer section:

  channel faders  → level of the source playing that deck (14-bit)
  crossfader      → EntropyMix crossfader (sources on A / B / Thru as set in the UI)
  SHIFT + KEY LOCK (the deck switch in Mixxx's mapping) → left side deck 1 ↔ 3,
                    right side deck 2 ↔ 4, the same way Mixxx switches
  FX section (left unit = left side's deck, right unit = right side's deck):
    FX knob           → motion rate (synced source: beats per lap)
    SHIFT + FX knob   → FX 1 send (e.g. a reverb placed on the field)
    FX 1 / 2 / 3      → Orbit / Drift / Spin on/off
    SHIFT + FX 1/2/3  → Path / Swing on/off, Everywhere on/off
  Leave Mixxx's effect units off the decks, or its effects play along.

Deck N plays through source N (the order in Setup → Inputs; FX returns are skipped).
After a deck switch the fader "picks up": it does nothing until it passes the level the
new deck's source already has, so the level never jumps.

Any other button can be learned for Tap tempo (Setup → Controller). The DDJ-SB
sends the same MIDI whatever deck is chosen, so learned buttons work on both layers.
Mixxx also reacts to a learned button, so pick one whose Mixxx function you don't need.
"""
from __future__ import annotations

import asyncio
import logging
import threading

from .engine import Engine
from . import xair as X

log = logging.getLogger("ddj")

CC_FADER_MSB, CC_FADER_LSB = 0x13, 0x33        # MIDI channel 1 = left, 2 = right
CC_XF_MSB, CC_XF_LSB = 0x1F, 0x3F              # MIDI channel 7
CH_XF = 6
N_DECK_TOGGLE = 0x60                           # SHIFT + KEY LOCK (deck 1↔3 / 2↔4)
N_SHIFT = 0x3F
CH_FX = (4, 5)                                 # MIDI channels 5 / 6: left / right FX unit
CC_FXK_MSB, CC_FXK_LSB = 0x06, 0x26            # FX knob
CC_FXS_MSB, CC_FXS_LSB = 0x00, 0x20            # SHIFT + FX knob
N_FX = {0x47: "orbit", 0x48: "drift", 0x49: "spin"}
N_FX_SHIFT = {0x63: "path", 0x64: "swing", 0x65: "everywhere"}
JOG_CCS = {0x1F, 0x21, 0x22, 0x23, 0x26}         # jog wheel ticks (relative, not knobs)
PICKUP = 0.03                                  # fader position counts as "at the level" within this
TOP = 0.75                                     # fader at the top = 0 dB (X Air fader law: 0.75 = 0 dB)


def pos_to_db(pos: float) -> float:
    """DJ fader 0..1 → dB with the mixer's fader law, top = 0 dB."""
    db = X.fader_to_db(max(0.0, min(1.0, pos)) * TOP)
    return -90.0 if db == float("-inf") else round(db, 1)


def db_to_pos(db: float) -> float:
    return min(1.0, X.db_to_fader(db) / TOP)


class DDJ:
    def __init__(self, engine: Engine, port_match: str = "DDJ-SB"):
        self.engine, self.port_match = engine, port_match
        self.decks = [1, 2]                    # left, right
        engine.deck_source = self.source_for   # learned Hold / Return buttons follow the deck switch
        self.picked = [True, True]             # fader has caught the current deck's level
        self.focus, self.focus_n = None, 0     # last deck switched on the controller (UI selects it)
        self.pos: list[float | None] = [None, None]
        self.msb = {}                          # (channel, cc) -> last MSB
        self.inp = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self._lock = threading.Lock()
        engine.ddj = self

    # ------------------------------------------------------------ connection
    async def start(self):
        try:
            import mido
            import rtmidi  # noqa: F401  (mido's MIDI backend)
        except ImportError:
            log.warning("DDJ-SB support needs python-rtmidi (pip install -r requirements-xtouch.txt)")
            self.engine.set_ctl("ddj", {"connected": False, "missing": True, "decks": list(self.decks),
                                        "picked": list(self.picked)})
            return
        self.loop = asyncio.get_running_loop()
        self._report()
        asyncio.create_task(self._connect_loop(mido))

    async def _connect_loop(self, mido):
        while True:
            try:
                names = [n for n in mido.get_input_names() if self.port_match.lower() in n.lower()]
                if self.inp is None and names:
                    self.inp = mido.open_input(names[0], callback=self._midi_cb)
                    log.info("DDJ-SB connected: %s", names[0])
                    self._report()
                elif self.inp is not None and not names:
                    log.info("DDJ-SB disconnected")
                    self._close()
                    self._report()
            except Exception as e:
                log.debug("DDJ-SB not available: %s", e)
                self._close()
            await asyncio.sleep(3)

    def _close(self):
        try:
            self.inp and self.inp.close()
        except Exception:
            pass
        self.inp = None

    def _report(self):
        self.engine.set_ctl("ddj", {"connected": self.inp is not None, "decks": list(self.decks),
                                    "picked": list(self.picked), "focus": self.focus, "focus_n": self.focus_n})

    def _midi_cb(self, msg):   # mido thread -> asyncio
        if self.loop:
            self.loop.call_soon_threadsafe(self.handle, msg)

    # ------------------------------------------------------------- MIDI in
    def source_for(self, side: int):
        n = self.decks[side] - 1
        ins = self.engine.inputs()
        return ins[n] if 0 <= n < len(ins) else None

    def set_deck(self, side: int, deck: int):
        """Switch a side to a deck (also from the UI, to match Mixxx after a restart)."""
        side, deck = int(side), int(deck)
        if side not in (0, 1) or deck not in ((1, 3) if side == 0 else (2, 4)):
            return
        if deck != self.decks[side]:
            self.decks[side] = deck
            self.picked[side] = False
            self._check_pickup(side, self.pos[side], self.pos[side])
        self._report()

    def _check_pickup(self, side: int, old: float | None, new: float | None):
        s = self.source_for(side)
        if new is None or s is None:
            return
        target = db_to_pos(s.fader)
        if abs(new - target) <= PICKUP or (old is not None and (old - target) * (new - target) <= 0):
            self.picked[side] = True

    def handle(self, msg):
        e = self.engine
        if msg.type == "control_change":
            key = (msg.channel, msg.control)
            if msg.channel in CH_FX and msg.control in (CC_FXK_MSB, CC_FXK_LSB, CC_FXS_MSB, CC_FXS_LSB):
                if msg.control in (CC_FXK_MSB, CC_FXS_MSB):
                    self.msb[key] = msg.value
                    value = msg.value / 127.0
                else:
                    value = ((self.msb.get((msg.channel, msg.control - 0x20), 0) << 7) | msg.value) / 16383.0
                self._fx_knob(CH_FX.index(msg.channel), value, msg.control in (CC_FXS_MSB, CC_FXS_LSB))
                return
            if msg.control in (CC_FADER_MSB, CC_XF_MSB):
                self.msb[key] = msg.value
                value = msg.value / 127.0          # coarse now, refined by the LSB that follows
            elif msg.control in (CC_FADER_LSB, CC_XF_LSB):
                msb = self.msb.get((msg.channel, msg.control - 0x20), 0)
                value = ((msb << 7) | msg.value) / 16383.0
            else:                              # any other knob: learnable (e.g. master volume)
                self._other_knob(msg.channel, msg.control, msg.value)
                return
            if msg.channel == CH_XF and msg.control in (CC_XF_MSB, CC_XF_LSB):
                e.set_xfade(value, origin="ddj")
            elif msg.channel in (0, 1) and msg.control in (CC_FADER_MSB, CC_FADER_LSB):
                side = msg.channel
                old, self.pos[side] = self.pos[side], value
                if not self.picked[side]:
                    self._check_pickup(side, old, value)
                    if not self.picked[side]:
                        return
                    self._report()
                s = self.source_for(side)
                if s:
                    e.set_param(s.id, "fader", pos_to_db(value), origin="ddj")
            return
        if msg.type == "note_on" and msg.velocity > 0:
            if msg.channel in (0, 1) and msg.note == N_DECK_TOGGLE:
                side = msg.channel
                self.set_deck(side, self.decks[side] + (2 if self.decks[side] <= 2 else -2))
                s = self.source_for(side)            # the UI shows the deck just switched to
                if s:
                    self.focus, self.focus_n = s.id, self.focus_n + 1
                    self._report()
                return
            if msg.note == N_SHIFT:
                return
            if msg.channel in CH_FX and (msg.note in N_FX or msg.note in N_FX_SHIFT):
                self._fx_button(CH_FX.index(msg.channel), N_FX.get(msg.note) or N_FX_SHIFT[msg.note])
                return
            e.controller_button(msg.channel, msg.note)

    def _other_knob(self, ch: int, cc: int, v: int):
        """Knobs are 14-bit: MSB on CC 0x00-0x1F, LSB on CC+0x20. Jog wheels (relative,
        around 64) are left out so they can't be learned as a knob by accident."""
        if ch in (0, 1) and cc in JOG_CCS:
            return
        if cc < 0x20:
            self.msb[(ch, cc)] = v
            self.engine.controller_knob(ch, cc, v / 127.0)
        elif cc < 0x40 and (ch, cc - 0x20) in self.msb:
            self.engine.controller_knob(ch, cc - 0x20, ((self.msb[(ch, cc - 0x20)] << 7) | v) / 16383.0)

    # ------------------------------------------------------------- FX section
    def _fx_knob(self, side: int, value: float, shifted: bool):
        s, e = self.source_for(side), self.engine
        if not s:
            return
        if shifted:                                  # FX 1 send, fader law (top = 0 dB)
            e.set_param(s.id, "fx1", -90.0 if value < 0.01 else pos_to_db(value), origin="ddj")
        elif s.sync:                                 # synced: the knob picks beats per lap
            from .model import SYNCS
            steps = [v for v in SYNCS if v]
            e.set_param(s.id, "sync", steps[min(len(steps) - 1, int(value * len(steps)))], origin="ddj")
        else:                                        # rate: fine at the slow end, like the UI knob
            e.set_param(s.id, "motion_speed", round(0.2 * value ** 3, 5), origin="ddj")

    def _fx_button(self, side: int, what: str):
        s, e = self.source_for(side), self.engine
        if not s:
            return
        if what == "everywhere":
            e.set_param(s.id, "everywhere", not s.everywhere, origin="ddj", glide=True)
        elif what == "path" and len(s.path) < 2:
            return                                   # nothing drawn yet
        else:
            e.set_param(s.id, "motion", "off" if s.motion == what else what, origin="ddj")
