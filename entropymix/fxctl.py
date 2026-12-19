"""Effect presets and a few musical controls for the XR18's FX slots (1-4), so a reverb or
delay can be set up and played from entropymix without opening X-Air Edit.

X Air FX parameters are /fx/N/par/NN, floats normalised to 0..1 (lists and switches are
ints). Ranges and parameter order follow pmaillot's X Air FX parser (XAir_fxparse1.c).
"""
from __future__ import annotations

import math

# /fx/N/type values (model.FX_TYPES has the names)
HALL, AMBI, RPLT, ROOM, CHAM, PLAT, DLY = 0, 1, 2, 3, 4, 5, 10


def lin(x: float, lo: float, hi: float) -> float:
    return min(1.0, max(0.0, (x - lo) / (hi - lo)))


def log(x: float, lo: float, hi: float) -> float:
    return min(1.0, max(0.0, math.log(max(x, lo) / lo) / math.log(hi / lo)))


# Each reverb type: decay range (s) and size range as the mixer shows them, and its par numbers.
# par 01 pre-delay (0-200 ms), 02 decay, 03 size, 06 level (-12..+12 dB), 07 low cut, 08 high cut
REVERBS = {
    HALL: {"decay": (0.2, 5.0), "size": (2, 100)},
    PLAT: {"decay": (0.5, 10.0), "size": (2, 100)},
    AMBI: {"decay": (0.2, 7.3), "size": (2, 100)},
    ROOM: {"decay": (0.3, 29.0), "size": (4, 76)},
    CHAM: {"decay": (0.3, 29.0), "size": (4, 76)},
    RPLT: {"decay": (0.3, 29.0), "size": (4, 39)},
}
# Stereo Delay: 01 mix %, 02 time (1-3000 ms), 03 mode [ST, X, M], 04/05 factor L/R
# [1/4, 3/8, 1/2, 2/3, 1, 4/3, 3/2, 2, 3], 07 low cut, 08 high cut, 10/11 feedback L/R %, 12 feedback high cut
FACTOR_1 = 4

# Presets: the type and its fixed settings; Amount (0..1) then sets the main thing
# (reverb: decay and size between lo and hi; delay: feedback), Time the delay in beats.
PRESETS = {
    "room":  {"label": "Room",  "type": ROOM, "pre": 8,  "decay": (0.5, 2.5), "size": (12, 50),
              "lo_cut": 150, "hi_cut": 9000},
    "hall":  {"label": "Hall",  "type": HALL, "pre": 25, "decay": (1.2, 5.0), "size": (40, 100),
              "lo_cut": 150, "hi_cut": 8000},
    "plate": {"label": "Plate", "type": PLAT, "pre": 5,  "decay": (0.8, 6.0), "size": (30, 90),
              "lo_cut": 200, "hi_cut": 10000},
    "delay": {"label": "Delay", "type": DLY, "mode": 0, "feed": (10, 70), "beats": 0.75,
              "lo_cut": 150, "hi_cut": 12000},
    "echo":  {"label": "Dub echo", "type": DLY, "mode": 1, "feed": (35, 90), "beats": 0.75,
              "lo_cut": 250, "hi_cut": 3000},
}
BEATS = (0.25, 0.5, 0.75, 1.0, 1.5, 2.0)      # delay time choices: 1/16 … 1/2 note


def amount_pars(ftype: int, amount: float, preset: dict | None = None) -> dict[int, float]:
    """What Amount changes for this type: reverb decay + size, delay feedback.
    Without a preset (an effect set up in X-Air Edit) it spans the type's useful range."""
    a = min(1.0, max(0.0, float(amount)))
    if ftype in REVERBS:
        r = REVERBS[ftype]
        dlo, dhi = (preset or {}).get("decay", (max(r["decay"][0], 0.5), min(r["decay"][1], 6.0)))
        slo, shi = (preset or {}).get("size", (r["size"][0] + 10, r["size"][1]))
        decay = dlo * (dhi / dlo) ** a                # even steps to the ear
        size = slo + (shi - slo) * a
        return {2: log(decay, *r["decay"]), 3: lin(size, *r["size"])}
    if ftype == DLY:
        flo, fhi = (preset or {}).get("feed", (10, 75))
        f = (flo + (fhi - flo) * a) / 100.0
        return {10: f, 11: f}
    return {}


def delay_ms(bpm: float, beats: float) -> int:
    return int(round(min(3000.0, max(1.0, 60000.0 / max(bpm, 1.0) * beats))))


def time_pars(ftype: int, bpm: float, beats: float) -> dict[int, float]:
    if ftype != DLY or not beats:
        return {}
    return {2: lin(delay_ms(bpm, beats), 1, 3000)}


def preset_pars(key: str, amount: float, bpm: float, beats: float | None = None) -> tuple[int, dict]:
    """(type, {par: value}) that set a slot to this preset from scratch."""
    p = PRESETS[key]
    t = p["type"]
    out: dict[int, float | int] = {}
    if t in REVERBS:
        out.update({1: lin(p["pre"], 0, 200), 6: 0.5,
                    7: log(p["lo_cut"], 10, 500), 8: log(p["hi_cut"], 200, 20000)})
    else:
        out.update({1: 1.0, 3: int(p["mode"]), 4: FACTOR_1, 5: FACTOR_1, 6: 0.5,
                    7: log(p["lo_cut"], 10, 500), 8: log(p["hi_cut"], 200, 20000),
                    9: log(p["lo_cut"], 10, 500), 12: log(p["hi_cut"], 200, 20000)})
        out.update(time_pars(t, bpm, beats if beats else p["beats"]))
    out.update(amount_pars(t, amount, p))
    return t, out


def controllable(ftype: int | None) -> bool:
    return ftype in REVERBS or ftype == DLY
