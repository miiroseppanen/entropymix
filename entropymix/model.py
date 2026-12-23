"""Sources (DJ channels), their state and automatic motion."""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

from . import gesture
from .spatial import clamp, clamp_disk, stereo_points
from .xair import db_to_fader

MOTIONS = ("off", "orbit", "spin", "drift", "swing", "path")
SYNCS = (0, 1, 2, 4, 8, 16, 32, 64, 128, 256, 512)   # beats per motion cycle; 0 = free (Rate)
# timed In / Out: where the sound comes from or goes to ("bloom" = grows / shrinks where it is)
TR_STYLES = ("stage", "behind", "left", "right", "spiral", "bloom")
TR_POINTS = {"stage": (0.0, 1.0), "behind": (0.0, -1.0), "left": (-1.0, 0.0), "right": (1.0, 0.0)}
KINDS = ("in", "fx")                  # input channel / FX return (XR18 /rtn/1-4)
FX_SENDS = ("fx1", "fx2", "fx3", "fx4")
# X Air effect types by /fx/N/type index (FX slots 1-4; order from pmaillot's X Air FX parser)
FX_TYPES = ("Hall Reverb", "Ambience", "Rich Plate", "Room Reverb", "Chamber", "Plate Reverb",
            "Vintage Reverb", "Vintage Room", "Gated Reverb", "Reverse Reverb", "Stereo Delay",
            "3-Tap Delay", "4-Tap Delay", "Chorus", "Flanger", "Phaser", "Dimensional Chorus",
            "Mood Filter", "Rotary Speaker", "Tremolo / Panner", "Sub Octaver", "Delay / Chamber",
            "Chorus / Chamber", "Flanger / Chamber", "Delay / Chorus", "Delay / Flanger",
            "Modulation Delay", "Dual GEQ", "Stereo GEQ", "Dual TrueEQ", "Stereo TrueEQ",
            "Dual De-esser", "Stereo De-esser", "Program EQ", "Dual Program EQ", "Midrange EQ",
            "Dual Midrange EQ", "Wave Designer", "Limiter", "Combinator", "Dual Combinator",
            "Fair Compressor", "M/S Fair Compressor", "Dual Fair Compressor", "Leisure Compressor",
            "Dual Leisure Comp", "Ultimo Compressor", "Dual Ultimo Comp", "Dual Enhancer",
            "Enhancer", "Dual Exciter", "Exciter", "Stereo Imager", "Edison EX1", "Sound Maxer",
            "Dual Guitar Amp", "Guitar Amp", "Dual Tube Stage", "Tube Stage", "Dual Pitch", "Pitch")
FX_SPACE = frozenset(range(0, 13)) | frozenset(range(21, 27))   # reverbs, delays and their combos
MAX_PATH = 24
XF_ASSIGN = ("thru", "a", "b")
# one-shot gestures: they start from where the sound is, and end there by themselves
SHOTS = ("arc", "orbit", "sweep", "bloom", "throw")   # out and back / one lap / side to side once / open wide and back / echo flies off
# Moments a DJ keeps on the deck rows (at most MAX_FAVS), and editable starting points per music style.
# Choosing a profile only fills the favourites: it never changes what is playing, Guard, calibration or routing.
MAX_FAVS = 3
HAND_S = 0.035               # a held sound follows the hand with this delay (smooths a jittery finger)
LET_GO_S = (0.8, 0.9)        # let go: seconds to glide home, plus this much more per field unit
SIZE_S = 0.25                # a running gesture's Size follows a change softly
JOIN_S = 0.12                # a gesture made by hand is joined and left in at least this part of it …
JOIN_SPEED = 2.5             # … and no faster than about this (field units a second), so longer from far off
PROFILES = {
    "techno":   {"label": "Techno",   "favs": [("arc", 16, 0.75), ("sweep", 16, 0.75), ("throw", 16, 1.0)]},
    "house":    {"label": "House",    "favs": [("arc", 32, 0.75), ("bloom", 32, 0.75), ("orbit", 32, 0.75)]},
    "psy":      {"label": "Psytrance", "favs": [("orbit", 16, 1.0), ("arc", 16, 1.0), ("sweep", 16, 0.75)]},
    "dnb":      {"label": "Drum & bass", "favs": [("arc", 16, 0.75), ("sweep", 16, 0.5), ("throw", 16, 1.0)]},
    "dub":      {"label": "Dub",      "favs": [("throw", 16, 1.0), ("throw", 32, 0.75), ("bloom", 32, 0.5)]},
    "ambient":  {"label": "Ambient",  "favs": [("bloom", 64, 0.5), ("orbit", 128, 0.5), ("arc", 64, 0.5)]},
    "folk":     {"label": "Folk / acoustic", "favs": [("throw", 32, 0.5), ("bloom", 64, 0.5)]},
}


def clean_fav(f) -> dict | None:
    """A favourite Moment within limits, or None."""
    try:
        kind, beats, size = (f["kind"], f["beats"], f["size"]) if isinstance(f, dict) else f
        if kind not in SHOTS:
            return None
        return {"kind": kind, "beats": int(min(512, max(1, float(beats)))), "size": round(min(1.0, max(0.2, float(size))), 2)}
    except (TypeError, ValueError, KeyError):
        return None

# Parameters the user interfaces may change, and their limits
PARAMS = {
    "x": (-1, 1), "y": (-1, 1), "width": (0, 1), "rotation": (-180, 180),
    "spread": (0, 1),
    "fader": (-90, 10), "trim": (-12, 30),
    "eq_low": (-15, 15), "eq_mid": (-15, 15), "eq_high": (-15, 15),
    "filter": (-1, 1),
    "motion_speed": (0.0, 1.0), "motion_size": (0, 1),
    "entry_x": (-1, 1), "entry_y": (-1, 1), "bloom": (0, 1),
    "glide": (0, 120),
    "fx1": (-90, 10), "fx2": (-90, 10), "fx3": (-90, 10), "fx4": (-90, 10),
}
BOOL_PARAMS = ("mute", "cue", "entry", "everywhere", "spread_lr", "guard")
# Motion never starts, changes or stops at once (see Source._start_blend)
BLEND_S = (2.0, 6.0)         # shortest and longest time to settle into a motion, seconds
BLEND_STOP_S = 1.0           # a stopped motion brakes to rest within this
COAST_S = 0.3                # braking: how long the old speed would still carry it ...
COAST_MAX = 0.1              # ... but never further than this (field units, 1 = the radius)
COAST_DEG = 30.0             # ... or this many degrees (Spin)
SOFT_S = 0.3                 # Size and Rate of a running motion follow a change (there in about 5 × this)
SOFT = ("motion_size", "motion_speed")
GLIDED = ("x", "y", "width", "rotation", "spread")
# Return brings these back (place only: never fader, mute, EQ, crossfader or trims)
HOME_KEYS = ("x", "y", "width", "rotation", "spread", "everywhere")   # glide over the Glide time (scenes, Everywhere)
DEFAULTS = {"x": 0.0, "y": 0.0, "width": 0.5, "rotation": 0.0, "spread": 0.0,
            "fader": -90.0, "trim": 0.0, "eq_low": 0.0, "eq_mid": 0.0,
            "eq_high": 0.0, "filter": 0.0, "motion_speed": 0.01,
            "motion_size": 0.6, "entry_x": 0.0, "entry_y": 1.0, "bloom": 0.6,
            "glide": 3.0, "fx1": -90.0, "fx2": -90.0, "fx3": -90.0, "fx4": -90.0}


@dataclass
class Source:
    id: int
    name: str
    channels: list[int]          # [L, R] or [mono]
    headamp: bool = False        # whether Trim drives the XR18's preamp
    x: float = 0.0
    y: float = 0.0
    width: float = 0.5
    rotation: float = 0.0
    spread: float = 0.0
    fader: float = -90.0         # dB
    mute: bool = False
    cue: bool = False
    trim: float = 0.0
    eq_low: float = 0.0
    eq_mid: float = 0.0
    eq_high: float = 0.0
    filter: float = 0.0          # -1 low-pass .. 0 off .. +1 high-pass
    motion: str = "off"
    motion_speed: float = 0.01   # turns per second
    motion_size: float = 0.6
    # Entry autopan: fader down = the sound is a point at the entry point,
    # fader up = the sound travels to its place and widens (bloom = width at the very top)
    entry: bool = False
    entry_x: float = 0.0
    entry_y: float = 1.0
    bloom: float = 0.6
    xf: str = "thru"             # crossfader-puoli: thru / a / b
    # Everywhere: the source plays over the whole area. Its place is kept, so pulling it out returns there.
    everywhere: bool = False
    spread_lr: bool = True       # stereo: L and R apart by Width in the Rotate direction; off = one point
    guard: bool = True           # phase guard (Setup → Panning) applies; off = free spread (FX etc.)
    glide: float = 3.0           # transition time in seconds (Everywhere, scenes, double tap)
    kind: str = "in"             # "in" = input channel(s), "fx" = FX return (channels = [slot 1-4])
    usb: bool = False            # input fed from the mixer's USB returns (same numbers as the channels)
    from_mixer: bool = field(default=False, repr=False)   # name read from the mixer: entropymix doesn't rename the channel
    fx1: float = -90.0           # sends to the FX slots 1-4 (dB), input sources only
    fx2: float = -90.0
    fx3: float = -90.0
    fx4: float = -90.0
    path: list = field(default_factory=list)   # motion "path": closed loop through these [x, y] points
    sync: int = 0                # beats per cycle (tempo sync), 0 = free running at motion_speed
    motion_dir: int = 1          # Orbit's way round: 1 = clockwise seen from above (front up), -1 = counter-clockwise
    # where Return takes the source: HOME_KEYS values, plus "pinned" when set by hand
    # (otherwise it is taken again each time the source starts to move). None = not known yet.
    home: dict | None = None
    # Runtime only (not saved in scenes)
    phase: float = field(default=0.0, repr=False)
    turn_off: float = field(default=0.0, repr=False)   # Orbit angle offset (radians) so a turn-around carries on from where it is
    eff_x: float = field(default=0.0, repr=False)
    eff_y: float = field(default=0.0, repr=False)
    eff_rot: float = field(default=0.0, repr=False)
    eff_width: float = field(default=0.5, repr=False)
    eff_spread: float = field(default=0.0, repr=False)
    xf_gain: float = field(default=1.0, repr=False)   # the engine updates it from the crossfader
    # timed In / Out (runtime only): u = 0 away (silent, at the far point) .. 1 home.
    # dir +1 = coming in, -1 = going out; u moves 1/beats per beat. Out stays out until In.
    tr: dict | None = field(default=None, repr=False)
    tr_gain: float = field(default=1.0, repr=False)
    # a one-shot gesture (runtime only): u 0..1 over its beats, the tempo locked at the start.
    # It is an offset on top of the source's own place, so the place, home and level never change.
    shot: dict | None = field(default=None, repr=False)
    # held by a hand right now (runtime only): {"to", "pos", "v", "t", "trace", "who"}. Like a one-shot
    # gesture it is an offset on top of the source's own place, so letting go can simply end it.
    grab: dict | None = field(default=None, repr=False)
    away: bool = field(default=False, repr=False)      # left somewhere by Hold or a hand: its home is still the old one
    carry: tuple | None = field(default=None, repr=False)      # (offset, age s): see _leave_shot
    _shot_off: tuple = field(default=(0.0, 0.0), repr=False)
    _shot_ws: tuple | None = field(default=None, repr=False)   # bloom: width and spread it has now
    ease: dict | None = field(default=None, repr=False)   # eased start: from where it was to the new motion, until beat b1
    _beat: float | None = field(default=None, repr=False)   # last tempo-clock beat seen (an in-between tick keeps the ease)
    _mpos: tuple | None = field(default=None, repr=False)   # where motion put it last (x, y, rot), before entry / In / Out
    _mvel: tuple = field(default=(0.0, 0.0, 0.0), repr=False)   # how fast the motion moves it (x, y per s, degrees per s)
    blend: dict | None = field(default=None, repr=False)   # a motion starting, changing or stopping: eased from where it was
    soft: dict = field(default_factory=dict, repr=False)   # Size and Rate now (value, speed), while they follow a change
    # mixer settings EntropyMix has taken over (set by the user, a scene or the saved
    # live state). Trim/EQ/filter are only sent to the mixer once they are owned, so
    # connecting never resets a preamp or EQ the user set on the mixer itself.
    owned: set = field(default_factory=set, repr=False)
    ev: float = field(default=0.0, repr=False)        # Everywhere blend 0..1 (glides)
    cur: dict = field(default_factory=dict, repr=False)  # gliding current values
    _seed: float = field(default_factory=lambda: random.uniform(0, 100), repr=False)

    @property
    def stereo(self) -> bool:
        return len(self.channels) == 2

    def set(self, param: str, value, glide: bool = False) -> bool:
        """Sets a value within its limits. Returns True if the value changed.
        glide=True: place/size glide to the new value over the Glide time (otherwise at once)."""
        if param in PARAMS:
            lo, hi = PARAMS[param]
            value = min(hi, max(lo, float(value)))
        elif param in BOOL_PARAMS:
            value = bool(value)
        elif param == "motion":
            if value not in MOTIONS:
                return False
        elif param == "xf":
            if value not in XF_ASSIGN:
                return False
        elif param == "name":
            value = str(value)[:16]
        elif param == "sync":
            try:
                value = int(value)
            except (TypeError, ValueError):
                return False
            if value not in SYNCS:
                return False
        elif param == "motion_dir":
            try:
                value = 1 if int(value) >= 0 else -1
            except (TypeError, ValueError):
                return False
        elif param == "path":
            try:
                value = [list(clamp_disk(clamp(float(p[0])), clamp(float(p[1])))) for p in value][:MAX_PATH]
                value = [[round(a, 3), round(b, 3)] for a, b in value]
            except (TypeError, ValueError, IndexError):
                return False
            if len(value) == 1:
                return False
        elif param == "home":
            if value is not None:
                try:
                    value = clean_home(value)
                except (TypeError, ValueError, KeyError, AttributeError):
                    return False
        else:
            return False
        if getattr(self, param) == value:
            return False
        if param in SOFT and self.motion != "off" and self._mpos and not (self.blend and self.blend["t"] == 0.0):
            self.soft.setdefault(param, (getattr(self, param), 0.0))   # (just started: the blend covers it)
        if param == "motion":
            self.soft.clear()
        if param in ("motion", "sync", "motion_dir", "path") and self._mpos \
                and (param == "motion" or self.motion != "off"):
            self._start_blend(aim=not glide and param in ("motion", "sync"))
        if param == "motion":
            self.phase = 0.0
            self.turn_off = 0.0
        if param == "motion_dir":                      # turns round where it is: no jump
            self.turn_off = (self.turn_off + 2 * self.motion_dir * 2 * math.pi * self.phase) % (2 * math.pi)
        if param in GLIDED:
            if glide and self.glide > 0:
                self.cur.setdefault(param, getattr(self, param))   # glide from where it is now
            else:
                self._blend_moved(param, value - self.g(param))
                self.cur.pop(param, None)                           # there at once
        setattr(self, param, value)
        return True

    def g(self, param: str) -> float:
        """The gliding current value (the same as the target when nothing is gliding)."""
        return self.cur.get(param, getattr(self, param))

    def gliding(self) -> bool:
        if abs(self.ev - (1.0 if self.everywhere else 0.0)) > 1e-4:
            return True
        return any(abs(self.cur.get(p, getattr(self, p)) - getattr(self, p)) > 1e-4 for p in GLIDED)

    def _advance_glide(self, dt: float):
        tgt = 1.0 if self.everywhere else 0.0
        if self.glide <= 0:
            self.ev = tgt
            self.cur = {}
            return
        if dt <= 0:
            return
        step = dt / self.glide
        self.ev = tgt if abs(tgt - self.ev) <= step else self.ev + math.copysign(step, tgt - self.ev)
        k = 1 - math.exp(-dt * 5 / self.glide)          # ~99 % there within the Glide time
        for p in GLIDED:
            if p in self.cur:
                t = getattr(self, p)
                if p == "rotation":
                    d = ((t - self.cur[p] + 180) % 360) - 180
                    v = self.cur[p] + d * k
                else:
                    v = self.cur[p] + (t - self.cur[p]) * k
                if abs(v - t) < 1e-3:
                    del self.cur[p]
                else:
                    self.cur[p] = v

    # --- motion -------------------------------------------------------------
    def _start_blend(self, aim: bool = False):
        """The motion changes now: carry on from the place and speed the sound has, and ease into
        the new motion (or to rest). aim: an Orbit joins its ring near where the sound is; a scene
        doesn't, so sources keep their order on the ring."""
        old = self.blend
        if old and old["t"] == 0.0:                    # several settings changed at once: one blend
            old["aim"] = old["aim"] or aim
            return
        vx, vy, vr = self._mvel
        self.blend = {"t": 0.0, "T": None, "aim": aim, "dr": None, "from": self._mpos,
                      "tau": min(COAST_S, COAST_MAX / max(1e-6, math.hypot(vx, vy))),
                      "taur": min(COAST_S, COAST_DEG / max(1e-6, abs(vr))), "v": self._mvel}

    def _coast(self, b: dict, t: float) -> tuple[float, float, float]:
        """Where the sound would brake to rest from its old speed, t seconds on."""
        (x, y, rot), (vx, vy, vr) = b["from"], b["v"]
        k, kr = b["tau"] * (1 - math.exp(-t / b["tau"])), b["taur"] * (1 - math.exp(-t / b["taur"]))
        x, y = clamp_disk(clamp(x + vx * k), clamp(y + vy * k))
        return x, y, rot + vr * kr

    def _blend_moved(self, param: str, d: float):
        """The place is set by hand during a blend: the sound follows the hand at once."""
        if param not in ("x", "y", "rotation"):
            return
        if self.motion == "off":
            self.blend, self._mvel = None, (0.0, 0.0, 0.0)
        elif self.blend and (param == "rotation" or self.motion in ("spin", "drift", "swing")):   # these move around the place
            i = ("x", "y", "rotation").index(param)
            f = list(self.blend["from"])
            f[i] += d
            self.blend["from"] = tuple(f)

    def _aim_orbit(self, b: dict):
        """Orbit joins its ring at the angle where the sound is now. Synced: to the nearest 1/8 lap,
        so it still passes the front on the beat."""
        x, y, _ = b["from"]
        if self.motion != "orbit" or math.hypot(x, y) < 0.05:
            return                                     # in the middle: any side is as near
        off = math.atan2(x, y) - self.motion_dir * 2 * math.pi * self.phase
        if self.sync:
            off = round(off / (math.pi / 4)) * (math.pi / 4)
        self.turn_off = off % (2 * math.pi)

    def _blended(self, x: float, y: float, rot: float, dt: float, lap_s: float | None):
        """The new motion's place eased with the braking old one."""
        b = self.blend
        if b["T"] is None:                             # the first step: how far and how slow the new motion is
            d = math.hypot(x - b["from"][0], y - b["from"][1])
            if self.motion == "off" and d <= COAST_MAX * 1.5:
                b["T"] = BLEND_STOP_S
            else:
                b["T"] = min(BLEND_S[1], max(BLEND_S[0], 2 + 3 * d, (lap_s or 0) / 8))
        b["t"] += dt
        u = min(1.0, b["t"] / b["T"])
        w = u * u * (3 - 2 * u)
        cx, cy, cr = self._coast(b, b["t"])
        dr = rot - cr                                  # the shorter way round at the start, then without a jump
        b["dr"] = dr - 360 * round((dr - (b["dr"] or 0.0)) / 360)
        if u >= 1.0:
            self.blend = None
        return cx + (x - cx) * w, cy + (y - cy) * w, cr + b["dr"] * w

    def _motion_place(self, r: float) -> tuple[float, float, float]:
        """Where the motion itself is at this phase."""
        ph = 2 * math.pi * self.phase
        x, y, rot = self.g("x"), self.g("y"), self.g("rotation")
        if self.motion == "orbit":        # circles around the room's centre, either way round
            a = self.motion_dir * ph + self.turn_off
            x, y = r * math.sin(a), r * math.cos(a)
        elif self.motion == "spin":       # the stereo pair turns around its own centre
            rot = self.rotation + 360 * self.phase
        elif self.motion == "drift":      # a slow, random-looking wander
            s = self._seed
            x = x + r * 0.6 * (math.sin(ph * 1.00 + s) + 0.6 * math.sin(ph * 2.31 + 2 * s))
            y = y + r * 0.6 * (math.sin(ph * 1.37 + 3 * s) + 0.6 * math.sin(ph * 1.93 + s))
        elif self.motion == "swing":      # swings left-right
            x = x + r * math.sin(ph)
        elif self.motion == "path" and len(self.path) >= 2:   # its own drawn path (a closed loop)
            x, y = path_point(self.path, self.phase)
        return x, y, rot

    def tick(self, dt: float, beats: float | None = None, frozen: bool = False):
        """Updates the effective place from the motion.
        beats: the tempo clock (beats since start) – a synced source follows it.
        frozen: motion holds where it is; glides still finish."""
        self._advance_glide(dt)
        lap_s = None
        for p in SOFT:                               # a changed Size or Rate is followed softly
            if p in self.soft and dt > 0:
                t, (v, dv) = getattr(self, p), self.soft[p]
                c, k = dv + (v - t) / SOFT_S, math.exp(-dt / SOFT_S)   # critically damped: no kick, no overshoot
                v, dv = t + (v - t + c * dt) * k, (dv - c * dt / SOFT_S) * k
                self.soft[p] = (v, dv)
                if abs(v - t) < 1e-4 and abs(dv) < 1e-3:
                    del self.soft[p]
        rate = self.soft.get("motion_speed", (self.motion_speed,))[0]
        if frozen:
            pass
        elif self.sync and beats is not None:
            self.phase = beats / self.sync
            if self._beat is not None and dt > 0 and beats > self._beat:
                lap_s = self.sync * dt / (beats - self._beat)
        else:
            self.phase += dt * rate
            lap_s = 1 / rate if rate > 0 else None
        if self.blend and self.blend["aim"] and dt > 0:
            self.blend["aim"] = False
            self._aim_orbit(self.blend)
        r = self.soft.get("motion_size", (self.motion_size,))[0]
        x, y, rot = self._motion_place(r)
        if self.blend and dt > 0:
            x, y, rot = self._blended(x, y, rot, dt, lap_s)
        elif self.blend:                             # changed just now: still where it was
            x, y, rot = self._mpos
        if beats is not None:
            self._beat = beats
        bt = beats if beats is not None else self._beat
        if self.ease and bt is not None:             # a preset eases in: blend from where it was, landing on the bar
            e = self.ease
            u = min(1.0, max(0.0, (bt - e["b0"]) / max(1e-6, e["b1"] - e["b0"])))
            w = u * u * (3 - 2 * u)
            x, y = e["x"] + (x - e["x"]) * w, e["y"] + (y - e["y"]) * w
            rot = e["rot"] + (((rot - e["rot"] + 180) % 360) - 180) * w
            if u >= 1.0:
                self.ease = None
        x, y = clamp_disk(clamp(x), clamp(y))
        if dt > 0 and self._mpos:
            ox, oy, orot = self._mpos
            self._mvel = ((x - ox) / dt, (y - oy) / dt, (((rot - orot + 180) % 360) - 180) / dt)
        self._mpos = (x, y, rot)
        if self.grab:                                # in a hand: it is where the hand has it
            x, y = self.grab["pos"]
            self._shot_off = (x - self._mpos[0], y - self._mpos[1])
        elif self.shot:
            dx, dy = self._shot_offset()
            if self.carry:
                (cx, cy), age = self.carry
                w = 1 - min(1.0, age / LET_GO_S[0])
                w = w * w * (3 - 2 * w)
                dx, dy, self.carry = dx + cx * w, dy + cy * w, ((cx, cy), age + dt) if w > 0 else None
            x, y = clamp_disk(clamp(x + dx), clamp(y + dy))
            self._shot_off = (x - self._mpos[0], y - self._mpos[1])
        else:
            self._shot_off = (0.0, 0.0)
        width, spread = (self.g("width") if self.spread_lr else 0.0), self.g("spread")
        if self.shot and self.shot["kind"] == "bloom":             # opens to Size and back to its own width
            w = math.sin(math.pi * self.shot["u"]) ** 2
            top = self.shot["size"]
            if self.spread_lr and self.stereo:
                width += (max(width, top) - width) * w
            spread += (max(spread, top) - spread) * w
            self._shot_ws = (width, spread)
        if self.entry:
            t = self.entry_amount()
            ex, ey = clamp_disk(self.entry_x, self.entry_y)
            x, y = ex + (x - ex) * t, ey + (y - ey) * t
            width = width * t
            spread = max(spread, self.bloom) * t
        if self.tr:
            if self.tr.get("fader"):
                self.tr["u"] = self.fader_amount()
            x, y, width, spread = self._transition(x, y, width, spread)
        self.eff_x, self.eff_y = x, y
        self.eff_width, self.eff_spread = width, spread
        self.eff_rot = ((rot + 180) % 360) - 180

    # --- timed In / Out ------------------------------------------------------
    def start_transition(self, direction: str, style: str = "stage", beats: float = 64,
                         reach: float = 1.0, floor_db: float = -90.0) -> bool:
        """In: from the far point (silent) to its place. Out: from where it is now to the far
        point, fading to silence, and it stays out until an In. Reversing midway carries on
        from where it is. reach 0..1 = how far away the far point is (1 = the edge / the
        named side); floor_db = the level at the far end (-90 = silent, e.g. -12 = background)."""
        if direction not in ("in", "out", "fader") or style not in TR_STYLES:
            return False
        beats = min(1024.0, max(1.0, float(beats)))
        reach = min(1.0, max(0.1, float(reach)))
        floor_db = min(0.0, max(-90.0, float(floor_db)))
        if direction == "fader":   # held on the line fader: down = at the far point, up = home; stays until stopped
            self.tr = {"dir": 0, "fader": True, "style": style, "beats": beats, "u": self.fader_amount(),
                       "reach": round(reach, 3), "floor": -90.0}
            self.tick(0)
            return True
        u = self.tr["u"] if self.tr and not self.tr.get("fader") else (1.0 if direction == "out" else 0.0)
        self.tr = {"dir": 1 if direction == "in" else -1, "style": style, "beats": beats, "u": u,
                   "reach": round(reach, 3), "floor": round(floor_db, 1)}
        self.tick(0)
        return True

    # --- one-shot gestures ----------------------------------------------------
    def shot_refusal(self, kind: str = "arc") -> str | None:
        """Why a gesture can't start now (None = it can). Never two drivers on one source."""
        if kind not in SHOTS + ("trace",):
            return "unknown"
        if self.grab:
            return "held"             # in someone's hand: let go first
        if self.shot and self.shot["kind"] != "letgo":
            return "running"          # (a sound on its way home from the hand can take off again)
        if self.everywhere:
            return "everywhere"       # it plays everywhere: moving its place would not be heard
        if self.tr and not self.tr.get("held"):
            return "in_out"           # a running or fader-held In / Out drives the place: Hold it first
        if kind == "throw" and self.kind != "fx":
            return "not_fx"           # the echo flies: move an FX return (the dry sound stays where it is)
        if kind == "bloom" and self.g("spread") >= 0.9 and (not self.stereo or not self.spread_lr or self.g("width") >= 0.9):
            return "already_wide"     # nothing would be heard: don't pretend it works
        return None

    def start_shot(self, kind: str = "arc", beats: float = 16, bps: float = 2.0,
                   size: float = 0.8, side: int = 0) -> bool:
        """A gesture that ends where it started. beats includes the way back; bps = beats per
        second at the start (the tempo is locked). side -1 left / +1 right / 0 = away from where it is.
        arc: out to one side along a curve and back. orbit: one lap round the room's centre.
        sweep: to one side, across to the other and back to the middle of it. bloom: opens wide and back."""
        if self.shot_refusal(kind):
            return False
        self._leave_shot()
        bx, by = self._mpos[:2] if self._mpos else (self.x, self.y)
        size = min(1.0, max(0.2, float(size)))
        side = (-1 if bx > 0.05 else 1) if not side else (1 if side > 0 else -1)
        a0 = math.atan2(by, bx) if math.hypot(bx, by) > 0.05 else math.pi / 2   # orbit starts where it is (front if centred)
        self.shot = {"kind": kind, "beats": min(512.0, max(1.0, float(beats))), "bps": max(0.1, float(bps)),
                     "a0": round(a0, 4), "dir": -side,
                     "u": 0.0, "b": [round(bx, 4), round(by, 4)], "side": side, "size": round(size, 3)}
        self.tick(0)
        return True

    def start_trace(self, g: dict, beats: float, bps: float, loop: bool = False, u: float = 0.0) -> bool:
        """Plays a gesture made by hand (gesture.py): once and back to its own place, or round and
        round (loop) until Hold or Return. u = where in it to begin (a loop goes on from the hand)."""
        if self.shot_refusal("trace"):
            return False
        self._leave_shot()
        beats, bps = max(0.1, float(beats)), max(0.1, float(bps))
        base = self._mpos[:2] if self._mpos else (self.x, self.y)
        far = max(math.dist(base, g["pts"][0]), 0.0 if loop else math.dist(base, g["pts"][-1]))
        join = 1.5 * far / JOIN_SPEED                              # seconds from its own place to the gesture
        while not loop and join > 0.45 * beats / bps:              # too short to get there and back: twice as long
            beats *= 2
        join = 0.0 if loop and u > 0 else max(join, JOIN_S * beats / bps)     # (a loop goes on right from the hand)
        self.shot = {"kind": "trace", "beats": beats, "bps": bps, "join": join, "t": 0.0,
                     "u": u, "pts": g["pts"], "loop": loop, "size": 1.0}
        self.tick(0)
        return True

    def turn_home(self):
        """The running gesture is given up for another: it turns for home from where it is, so the
        next one can take over on the way. (Bloom has moved no place and is left to finish.)"""
        if self.shot and self.shot["kind"] not in ("letgo", "bloom"):
            off = self._shot_off
            self.shot = {"kind": "letgo", "beats": LET_GO_S[0] + LET_GO_S[1] * math.hypot(*off), "bps": 1.0,
                         "u": 0.0, "off": off, "size": 1.0}

    def _leave_shot(self):
        """A new gesture starts while the sound still glides home: no jump, the rest of that glide
        fades out under the new gesture."""
        self.carry = (self._shot_off, 0.0) if self.shot else None
        self.shot = None

    def size_shot(self, size: float) -> bool:
        """The running gesture gets bigger or smaller on its way, softly."""
        if not self.shot or "side" not in self.shot:
            return False
        self.shot["size_to"] = min(1.0, max(0.2, float(size)))
        return True

    # --- held by a hand -------------------------------------------------------
    def start_grab(self, x: float, y: float, who=None, now: float = 0.0):
        """Picks the sound up where it is heard now; it follows the hand until let_go."""
        self.shot, self.ease, self.carry = None, None, None
        self.grab = {"to": clamp_disk(clamp(x), clamp(y)), "pos": (self.eff_x, self.eff_y), "v": (0.0, 0.0),
                     "t0": now, "t": now, "who": who, "trace": [(0.0, self.eff_x, self.eff_y)]}
        self.tick(0)

    def follow_hand(self, now: float):
        """Moves on towards the hand (critically damped), up to this moment."""
        g = self.grab
        if not g:
            return
        dt = min(0.25, now - g["t"])
        if dt <= 0:
            return
        g["t"] = now
        k, pos, vel = math.exp(-dt / HAND_S), [], []
        for p, v, to in zip(g["pos"], g["v"], g["to"]):
            c = v + (p - to) / HAND_S
            pos.append(to + (p - to + c * dt) * k)
            vel.append((v - c * dt / HAND_S) * k)
        g["pos"], g["v"] = clamp_disk(clamp(pos[0]), clamp(pos[1])), tuple(vel)
        if now - g["t0"] <= gesture.MAX_S:
            g["trace"].append((now - g["t0"], *g["pos"]))

    def let_go(self, home: bool = True) -> dict | None:
        """The hand opens. home: glides back to its own place; else it stays where it is (as with
        Hold). Returns what the hand did ({"pts", "secs"}), None for a mere touch."""
        g, self.grab = self.grab, None
        if not g:
            return None
        off = (g["pos"][0] - self._mpos[0], g["pos"][1] - self._mpos[1]) if self._mpos else (0.0, 0.0)
        self.shot = {"kind": "letgo", "beats": LET_GO_S[0] + LET_GO_S[1] * math.hypot(*off), "bps": 1.0,
                     "u": 0.0, "off": off, "size": 1.0}
        self._shot_off = off
        if not home:
            self.bake_shot()
        self.tick(0)
        return gesture.clean(g["trace"])

    def _shot_offset(self) -> tuple[float, float]:
        return self._offset_at(self.shot, self.shot["u"])

    def _offset_at(self, sh: dict, u: float) -> tuple[float, float]:
        """How far off its own place the sound is at u = 0..1 of gesture sh."""
        k, size = sh["kind"], sh["size"]
        if k == "letgo":                                           # home from the hand
            w = 1 - u * u * (3 - 2 * u)
            return sh["off"][0] * w, sh["off"][1] * w
        if k == "trace":                                           # the hand's own way through the room
            x, y = gesture.at(sh["pts"], u, sh["loop"])
            t = u * sh["beats"] / sh["bps"] if not sh["loop"] else sh["t"]
            w = 1.0 if t >= sh["join"] else t / sh["join"]
            if not sh["loop"]:
                w = min(w, (1 - u) * sh["beats"] / sh["bps"] / sh["join"])
            w = w * w * (3 - 2 * w)
            bx, by = self._mpos[:2] if self._mpos else (self.x, self.y)
            return (x - bx) * w, (y - by) * w
        (bx, by) = sh["b"]
        if k == "bloom":
            return 0.0, 0.0
        if k == "sweep":                                           # one full swing, soft start and end
            ss = u * u * (3 - 2 * u)
            return sh["side"] * 0.9 * size * math.sin(2 * math.pi * ss), 0.0
        if k == "throw":                                           # flies off fast towards the back, drifts home slowly
            tx, ty = clamp_disk(bx + (bx * 0.3 - bx) * size, by + (-0.95 - by) * size)   # far end: the back edge (away from the stage)
            e = (lambda v: v * v * (3 - 2 * v))
            w = e(u / 0.2) if u < 0.2 else 1 - e((u - 0.2) / 0.8)
            return (tx - bx) * w, (ty - by) * w
        if k == "orbit":                                           # out to the ring, one lap, back in
            r0, a0 = math.hypot(bx, by), sh["a0"]
            w = min(1.0, u / 0.25, (1 - u) / 0.25)
            r = r0 + (0.9 * size - r0) * w * w * (3 - 2 * w)
            a = a0 + sh["dir"] * 2 * math.pi * u * u * (3 - 2 * u)
            return r * math.cos(a) - bx, r * math.sin(a) - by
        w = math.sin(math.pi * u) ** 2                             # arc: out and back, soft at both ends and at the turn
        tx, ty = clamp_disk(sh["side"] * size, by * (1 - size))    # out at the side, nearer the middle line
        cx, cy = clamp_disk((bx + tx) / 2, (by + ty) / 2 + 0.35 * size)   # bend the way out towards the front
        qx = (1 - w) ** 2 * bx + 2 * (1 - w) * w * cx + w * w * tx   # along the curve and back the same way
        qy = (1 - w) ** 2 * by + 2 * (1 - w) * w * cy + w * w * ty
        return qx - bx, qy - by

    def advance_shot(self, dt: float) -> bool:
        """Moves the gesture on by dt seconds. At the end it is gone: the sound is back where it was."""
        sh = self.shot
        if not sh:
            return False
        if "size_to" in sh:
            sh["size"] += (sh["size_to"] - sh["size"]) * (1 - math.exp(-dt / SIZE_S))
            if abs(sh["size"] - sh["size_to"]) < 0.002:
                sh["size"] = sh.pop("size_to")
        u = sh["u"] + dt * sh["bps"] / sh["beats"]
        if sh.get("loop"):
            sh["t"] += dt
            sh["u"] = u % 1.0
            return True
        sh["u"] = min(1.0, u)
        if sh["u"] >= 1.0:
            self.shot = None
        return True

    def shot_way(self, n: int = 48) -> list:
        """The way the running gesture takes through the room, for the map."""
        sh = self.shot
        if not sh or sh["kind"] in ("bloom", "letgo") or not self._mpos:
            return []
        bx, by = self._mpos[:2]
        if sh.get("loop"):
            return [list(map(lambda v: round(v, 3), p)) for p in sh["pts"][::max(1, len(sh["pts"]) // 96)]]
        size = sh.get("size_to", sh["size"])
        return [[round(v, 3) for v in clamp_disk(clamp(bx + dx), clamp(by + dy))]
                for dx, dy in (self._offset_at(dict(sh, size=size), i / n) for i in range(n + 1))]

    def drop_shot(self):
        """Ends a gesture at once: back on its own place (used when something else takes over)."""
        self.shot = None

    def bake_shot(self):
        """Hold: the place the gesture has now becomes the source's own; the way back is cancelled."""
        if not self.shot:
            return
        dx, dy = self._shot_off
        if self._mpos:                                            # a motion carries on from here too
            self._mpos = (self._mpos[0] + dx, self._mpos[1] + dy, self._mpos[2])
            self._shot_off = (0.0, 0.0)
            if self.motion != "off":
                if self.blend and self.blend["t"] == 0.0:         # Hold has just started the braking
                    self.blend["from"] = self._mpos
                else:
                    self._start_blend()
        if self.shot["kind"] == "bloom" and self._shot_ws:        # stays as wide as it is now
            if self.spread_lr and self.stereo:
                self.width = round(min(1.0, self._shot_ws[0]), 4)
            self.spread = round(min(1.0, self._shot_ws[1]), 4)
            for p in ("width", "spread"):
                self.cur.pop(p, None)
        self.shot = None
        self.x, self.y = (round(v, 4) for v in clamp_disk(clamp(self.x + dx), clamp(self.y + dy)))
        for p in ("x", "y"):
            self.cur.pop(p, None)

    def freeze_motion(self):
        """Before motion goes off: the place and angle where the sound brakes to rest become the
        source's own, so stopping leaves it where it is (at most COAST_MAX further on)."""
        if self.motion == "off" or not self._mpos:
            return
        self.blend = None
        self._start_blend()
        x, y, rot = self._coast(self.blend, 60.0)
        self.x, self.y = round(x, 4), round(y, 4)
        self.rotation = round(((rot + 180) % 360) - 180, 1)
        for p in ("x", "y", "rotation"):
            self.cur.pop(p, None)

    def capture_home(self, pinned: bool = False):
        """The place it has now (targets, not a glide midway) becomes home for Return."""
        self.home = clean_home({k: getattr(self, k) for k in HOME_KEYS} | {"pinned": pinned})
        self.away = False

    def hold_transition(self):
        """Stops a running In / Out (or a fader-held one) where it is now: place and level stay.
        A later In or Out carries on from there; stop_transition goes home."""
        if not self.tr:
            return
        if self.tr.pop("fader", None):
            self.tr["dir"] = -1
        self.tr.pop("ramp", None)
        self.tr["held"] = True
        self.tick(0)

    def stop_transition(self):
        """Back home at once, at full level."""
        self.tr = None
        self.tr_gain = 1.0
        self.tick(0)

    def advance_transition(self, dbeats: float) -> bool:
        """Moves u on by dbeats. Returns True while it still changes."""
        tr = self.tr
        if not tr or tr.get("fader") or tr.get("held"):
            return False
        ramp = tr.get("ramp")                                   # eased start: speed grows from 0 to full
        if ramp:
            left = max(0.0, ramp[1] - dbeats)
            dbeats *= 1 - (ramp[1] + left) / 2 / ramp[0]
            tr["ramp"] = [ramp[0], left] if left > 0 else None
        u = min(1.0, max(0.0, tr["u"] + tr["dir"] * dbeats / tr["beats"]))
        moving = u != tr["u"]
        tr["u"] = u
        if tr["dir"] > 0 and u >= 1.0:
            self.tr = None                                       # arrived: plain source again
            self.tr_gain = 1.0
        return moving

    def _transition(self, x, y, width, spread):
        tr = self.tr
        u = tr["u"] * tr["u"] * (3 - 2 * tr["u"])                 # smoothstep: slow start and end
        # level: full while it travels the last part, so the movement is heard; silent at the far end
        fl_db = tr.get("floor", -90.0)
        fl = 0.0 if fl_db <= -89 else 10 ** (fl_db / 20)
        self.tr_gain = 1.0 if tr.get("fader") else fl + (1 - fl) * math.sin(min(1.0, u * 1.6) * math.pi / 2)   # a held fader sets the level itself
        st, reach, v = tr["style"], tr.get("reach", 1.0), 1 - u    # v = how far away, 0..1
        if st == "spiral":                                        # 1.5 turns round the room, edge → place
            r, a = math.hypot(x, y), math.atan2(y, x)
            r, a = r + (1.0 - r) * reach * v, a + 3 * math.pi * reach * v
            x, y = r * math.cos(a), r * math.sin(a)
        elif st in TR_POINTS:
            fx, fy = TR_POINTS[st]
            x, y = x + (fx - x) * reach * v, y + (fy - y) * reach * v
        x, y = clamp_disk(clamp(x), clamp(y))
        k = 1 - reach * v                                         # a short trip keeps more of its size
        return x, y, width * k, spread * k

    def entry_amount(self) -> float:
        """0 = fader down (a point), 1 = fader at the very top (full width).
        Follows the fader's physical position, so the motion feels even over the whole travel.
        The crossfader multiplies in: a source being faded out draws back to its entry point."""
        return db_to_fader(self.fader) * self.xf_gain

    def fader_amount(self) -> float:
        """For a fader-held In / Out: 0 = fader down, 1 = at 0 dB or above (the DJ fader's top),
        times the crossfader."""
        return min(1.0, db_to_fader(self.fader) / db_to_fader(0.0)) * self.xf_gain

    def eff_state(self) -> tuple:
        return (round(self.eff_x, 4), round(self.eff_y, 4), round(self.eff_rot, 2),
                round(self.eff_width, 4), round(self.eff_spread, 4), round(self.ev, 4))

    def points(self):
        """The effective places for every XR18 channel."""
        if self.stereo:
            return list(stereo_points(self.eff_x, self.eff_y, self.eff_width, self.eff_rot))
        return [(self.eff_x, self.eff_y)]

    # --- sarjallistus -------------------------------------------------------
    SAVED = ("name", "x", "y", "width", "rotation", "spread", "fader", "mute",
             "trim", "eq_low", "eq_mid", "eq_high", "filter", "motion",
             "motion_speed", "motion_size", "entry", "entry_x", "entry_y", "bloom", "xf",
             "everywhere", "glide", "spread_lr", "guard", "fx1", "fx2", "fx3", "fx4", "path", "sync", "motion_dir", "home")

    def to_scene(self) -> dict:
        return {k: getattr(self, k) for k in self.SAVED}

    def to_ui(self) -> dict:
        d = self.to_scene()
        d.update(id=self.id, channels=self.channels, cue=self.cue, kind=self.kind, usb=self.usb,
                 points=[[round(a, 3), round(b, 3)] for a, b in self.points()],
                 eff=[round(self.eff_x, 3), round(self.eff_y, 3)], ev=round(self.ev, 3),
                 eff_spread=round(self.eff_spread, 3), eff_width=round(self.eff_width, 3),
                 phase=round(self.phase % 1000, 4), turn_off=round(self.turn_off, 4), seed=round(self._seed, 3), eff_rot=round(self.eff_rot, 1),
                 xf_gain=round(self.xf_gain, 3), tr_gain=round(self.tr_gain, 3),
                 tr=dict(self.tr, u=round(self.tr["u"], 4)) if self.tr else None,
                 shot={"kind": self.shot["kind"], "u": round(self.shot["u"], 4), "beats": self.shot["beats"],
                       "secs": round(self.shot["beats"] / self.shot["bps"], 2), "loop": bool(self.shot.get("loop")),
                       "size": round(self.shot.get("size_to", self.shot["size"]), 3)} if self.shot else None,
                 grab=bool(self.grab), way=self.shot_way())
        return d

    MOTION_KEYS = ("points", "eff", "ev", "eff_spread", "eff_width", "phase", "turn_off", "eff_rot", "xf_gain",
                   "tr_gain", "tr", "shot", "grab")
    # web.py adds "gains" (per point, per speaker) so the speaker rays and dB labels follow motion

    def to_motion(self) -> dict:
        """Only what moves: sent many times a second while sources move or glide."""
        return {k: v for k, v in self.to_ui().items() if k in self.MOTION_KEYS}


def clean_home(h: dict) -> dict:
    """A home within limits; missing keys are an error (an old or broken file)."""
    out = {}
    for k in HOME_KEYS:
        if k in BOOL_PARAMS:
            out[k] = bool(h[k])
        else:
            lo, hi = PARAMS[k]
            out[k] = round(min(hi, max(lo, float(h[k]))), 4)
    out["x"], out["y"] = (round(v, 4) for v in clamp_disk(out["x"], out["y"]))
    out["pinned"] = bool(h.get("pinned", False))
    return out


def path_point(pts: list, phase: float) -> tuple[float, float]:
    """A point on a closed Catmull-Rom loop through pts; phase 0..1 = one lap (wraps).
    Even spacing in time per segment, so a drawn path keeps the drawing's rhythm."""
    n = len(pts)
    u = (phase % 1.0) * n
    i = int(u) % n
    t = u - int(u)
    p0, p1, p2, p3 = pts[(i - 1) % n], pts[i], pts[(i + 1) % n], pts[(i + 2) % n]
    t2, t3 = t * t, t * t * t
    def cr(a, b, c, d):
        return 0.5 * (2 * b + (-a + c) * t + (2 * a - 5 * b + 4 * c - d) * t2 + (-a + 3 * b - 3 * c + d) * t3)
    return cr(p0[0], p1[0], p2[0], p3[0]), cr(p0[1], p1[1], p2[1], p3[1])
