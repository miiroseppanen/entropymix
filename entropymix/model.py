"""Lähteet (DJ-kanavat), niiden tila ja automaattiset liikkeet."""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field, asdict

from .spatial import clamp, clamp_disk, stereo_points
from .xair import db_to_fader

MOTIONS = ("off", "orbit", "spin", "drift", "swing")
XF_ASSIGN = ("thru", "a", "b")

# Parametrit, joita käyttöliittymät saavat muuttaa, ja niiden rajat
PARAMS = {
    "x": (-1, 1), "y": (-1, 1), "width": (0, 1), "rotation": (-180, 180),
    "spread": (0, 1),
    "fader": (-90, 10), "trim": (-12, 30),
    "eq_low": (-15, 15), "eq_mid": (-15, 15), "eq_high": (-15, 15),
    "filter": (-1, 1),
    "motion_speed": (0.0, 1.0), "motion_size": (0, 1),
    "entry_x": (-1, 1), "entry_y": (-1, 1), "bloom": (0, 1),
}
BOOL_PARAMS = ("mute", "cue", "entry")
DEFAULTS = {"x": 0.0, "y": 0.0, "width": 0.5, "rotation": 0.0, "spread": 0.0,
            "fader": -90.0, "trim": 0.0, "eq_low": 0.0, "eq_mid": 0.0,
            "eq_high": 0.0, "filter": 0.0, "motion_speed": 0.05,
            "motion_size": 0.6, "entry_x": 0.0, "entry_y": 1.0, "bloom": 0.6}


@dataclass
class Source:
    id: int
    name: str
    channels: list[int]          # [L, R] tai [mono]
    headamp: bool = False        # säädetäänkö trimmiä XR18:n esivahvistimesta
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
    filter: float = 0.0          # -1 alipäästö .. 0 ohi .. +1 ylipäästö
    motion: str = "off"
    motion_speed: float = 0.05   # kierrosta sekunnissa
    motion_size: float = 0.6
    # Entry-autopan: faderi alhaalla = ääni pisteenä tulopisteessä,
    # faderi ylös = ääni liukuu kohteeseensa ja levittyy (bloom = levitys aivan ylhäällä)
    entry: bool = False
    entry_x: float = 0.0
    entry_y: float = 1.0
    bloom: float = 0.6
    xf: str = "thru"             # crossfader-puoli: thru / a / b
    # Ajonaikaiset (ei tallenneta kohtauksiin)
    phase: float = field(default=0.0, repr=False)
    eff_x: float = field(default=0.0, repr=False)
    eff_y: float = field(default=0.0, repr=False)
    eff_rot: float = field(default=0.0, repr=False)
    eff_width: float = field(default=0.5, repr=False)
    eff_spread: float = field(default=0.0, repr=False)
    xf_gain: float = field(default=1.0, repr=False)   # engine päivittää crossfaderista
    _seed: float = field(default_factory=lambda: random.uniform(0, 100), repr=False)

    @property
    def stereo(self) -> bool:
        return len(self.channels) == 2

    def set(self, param: str, value) -> bool:
        """Asettaa arvon rajattuna. Palauttaa True, jos arvo muuttui."""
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
        else:
            return False
        if getattr(self, param) == value:
            return False
        if param == "motion":
            self.phase = 0.0
        setattr(self, param, value)
        return True

    # --- liike -------------------------------------------------------------
    def tick(self, dt: float):
        """Päivittää efektiivisen sijainnin liikkeen perusteella."""
        self.phase += dt * self.motion_speed
        ph = 2 * math.pi * self.phase
        r = self.motion_size
        x, y, rot = self.x, self.y, self.rotation
        if self.motion == "orbit":        # kiertää huoneen keskipisteen ympäri
            x, y = r * math.sin(ph), r * math.cos(ph)
        elif self.motion == "spin":       # stereopari pyörii oman keskipisteensä ympäri
            rot = self.rotation + 360 * self.phase
        elif self.motion == "drift":      # hidas satunnaisen oloinen vaellus
            s = self._seed
            x = self.x + r * 0.6 * (math.sin(ph * 1.00 + s) + 0.6 * math.sin(ph * 2.31 + 2 * s))
            y = self.y + r * 0.6 * (math.sin(ph * 1.37 + 3 * s) + 0.6 * math.sin(ph * 1.93 + s))
        elif self.motion == "swing":      # heiluu vasen-oikea
            x = self.x + r * math.sin(ph)
        x, y = clamp_disk(clamp(x), clamp(y))
        width, spread = self.width, self.spread
        if self.entry:
            t = self.entry_amount()
            ex, ey = clamp_disk(self.entry_x, self.entry_y)
            x, y = ex + (x - ex) * t, ey + (y - ey) * t
            width = self.width * t
            spread = max(self.spread, self.bloom) * t
        self.eff_x, self.eff_y = x, y
        self.eff_width, self.eff_spread = width, spread
        self.eff_rot = ((rot + 180) % 360) - 180

    def entry_amount(self) -> float:
        """0 = faderi alhaalla (piste), 1 = faderi aivan ylhäällä (täysi levitys).
        Seuraa faderin fyysistä asentoa, joten liike tuntuu tasaiselta koko matkalla.
        Crossfader kertoo mukaan: pois häivytettävä lähde vetäytyy tulopisteeseensä."""
        return db_to_fader(self.fader) * self.xf_gain

    def eff_state(self) -> tuple:
        return (round(self.eff_x, 4), round(self.eff_y, 4), round(self.eff_rot, 2),
                round(self.eff_width, 4), round(self.eff_spread, 4))

    def points(self):
        """Efektiiviset sijainnit jokaiselle XR18-kanavalle."""
        if self.stereo:
            return list(stereo_points(self.eff_x, self.eff_y, self.eff_width, self.eff_rot))
        return [(self.eff_x, self.eff_y)]

    # --- sarjallistus -------------------------------------------------------
    SAVED = ("name", "x", "y", "width", "rotation", "spread", "fader", "mute",
             "trim", "eq_low", "eq_mid", "eq_high", "filter", "motion",
             "motion_speed", "motion_size", "entry", "entry_x", "entry_y", "bloom", "xf")

    def to_scene(self) -> dict:
        return {k: getattr(self, k) for k in self.SAVED}

    def to_ui(self) -> dict:
        d = self.to_scene()
        d.update(id=self.id, channels=self.channels, cue=self.cue,
                 points=[[round(a, 3), round(b, 3)] for a, b in self.points()],
                 eff=[round(self.eff_x, 3), round(self.eff_y, 3)])
        return d
