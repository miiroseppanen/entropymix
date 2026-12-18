"""Panning for freely placed speakers.

Coordinates: x = left(-1)..right(+1), y = back(-1)..front(+1).
All methods are equal-power: the squared levels always sum to 1, so the overall
loudness doesn't change when a sound moves or speakers are moved.

DBAP (Distance-Based Amplitude Panning, Lossius et al. 2009)
    The level depends on the distance to every speaker: g_i ∝ 1 / d_i^a.
    No listening point and no "sweet spot"; works with any placement.
    Best when the audience is among the speakers and moves around.
    rolloff (dB): how much the level drops when the distance doubles.
    blur: a constant added to the distances that softens the sound right at a
    speaker (stops one speaker from "jumping out").

VBAP (Vector-Based Amplitude Panning, Pulkki 1997), 2D
    The sound is panned between the two neighbouring speakers as seen from the
    listening point. Distance from the centre spreads the sound: in the centre it
    comes from all speakers.
"""
from __future__ import annotations

import math
from typing import Sequence

ALGOS = ("dbap", "vbap")


def clamp(v: float, lo: float = -1.0, hi: float = 1.0) -> float:
    return lo if v < lo else hi if v > hi else v


def clamp_disk(x: float, y: float, r: float = 1.0) -> tuple[float, float]:
    """Keeps a point inside the ring (the unit circle)."""
    d = math.hypot(x, y)
    return (x, y) if d <= r else (x * r / d, y * r / d)


def _normalize(g: list[float]) -> list[float]:
    p = math.sqrt(sum(v * v for v in g))
    return [v / p for v in g] if p > 1e-12 else [1 / math.sqrt(len(g))] * len(g)


def _apply_spread(g: list[float], spread: float) -> list[float]:
    """Blends the powers with an even spread (0 = as is, 1 = even)."""
    s = clamp(spread, 0.0, 1.0)
    if s <= 0:
        return g
    n = len(g)
    return [math.sqrt((1 - s) * v * v + s / n) for v in g]


def dbap(x: float, y: float, speakers: Sequence[tuple[float, float]],
         rolloff_db: float = 6.0, blur: float = 0.2) -> list[float]:
    a = max(0.1, rolloff_db) / (20 * math.log10(2))
    b2 = max(1e-4, blur) ** 2
    g = [1.0 / ((x - sx) ** 2 + (y - sy) ** 2 + b2) ** (a / 2) for sx, sy in speakers]
    return _normalize(g)


def vbap(x: float, y: float, speakers: Sequence[tuple[float, float]],
         center: tuple[float, float] = (0.0, 0.0), focus: float = 0.35) -> list[float]:
    n = len(speakers)
    cx, cy = center
    dx, dy = x - cx, y - cy
    r = math.hypot(dx, dy)
    if n == 1:
        return [1.0]
    g = [0.0] * n
    if r > 1e-6:
        # Speaker directions from the listening point, sorted by angle
        ang = [(math.atan2(sy - cy, sx - cx), i) for i, (sx, sy) in enumerate(speakers)]
        ang.sort()
        th = math.atan2(dy, dx)
        done = False
        for k in range(n):
            a1, i1 = ang[k]
            a2, i2 = ang[(k + 1) % n]
            span = (a2 - a1) % (2 * math.pi) or 2 * math.pi
            off = (th - a1) % (2 * math.pi)
            if off <= span + 1e-9:
                if span >= math.pi - 1e-6:
                    # A gap of 180° or more: no proper pair (e.g. all speakers
                    # in front). Pan by angle between the outermost speakers.
                    t = off / span
                    g[i1], g[i2] = math.cos(t * math.pi / 2), math.sin(t * math.pi / 2)
                else:
                    # Solve p = g1*l1 + g2*l2
                    l1 = (math.cos(a1), math.sin(a1))
                    l2 = (math.cos(a2), math.sin(a2))
                    det = l1[0] * l2[1] - l1[1] * l2[0]
                    p = (math.cos(th), math.sin(th))
                    g1 = (p[0] * l2[1] - p[1] * l2[0]) / det
                    g2 = (l1[0] * p[1] - l1[1] * p[0]) / det
                    g[i1], g[i2] = max(0.0, g1), max(0.0, g2)
                done = True
                break
        if not done:
            g[ang[0][1]] = 1.0
        g = _normalize(g)
    else:
        g = [1 / math.sqrt(n)] * n
    # Near the listening point the sound spreads to all speakers
    return _apply_spread(g, 1 - min(1.0, r / max(1e-3, focus)))


def gains(x: float, y: float, speakers: Sequence[tuple[float, float]],
          algo: str = "dbap", rolloff_db: float = 6.0, blur: float = 0.2,
          spread: float = 0.0, center: tuple[float, float] = (0.0, 0.0)) -> list[float]:
    """Linear levels for every speaker (in the same order)."""
    if not speakers:
        return []
    if algo == "vbap":
        g = vbap(x, y, speakers, center)
    else:
        g = dbap(x, y, speakers, rolloff_db, blur)
    return _apply_spread(g, spread)


EV_MODES = ("side", "wide", "mono")


def everywhere_gains(speakers: Sequence[tuple[float, float]], channels: int,
                     mode: str = "side") -> list[list[float]]:
    """The whole area, equal power to every speaker.
    side: the stereo image stays, left-side speakers get L, right R, both on the centre line.
    wide: L and R alternate in angle order (diffuse, surrounding, no left/right image).
    mono: the same sum to all (the most comb filtering)."""
    n = len(speakers)
    if n == 0:
        return [[] for _ in range(channels)]
    if channels == 2 and n >= 2 and mode in ("side", "wide"):
        out = [[0.0] * n, [0.0] * n]
        if mode == "wide":
            order = sorted(range(n), key=lambda k: math.atan2(speakers[k][0], speakers[k][1]) % (2 * math.pi))
            for j, k in enumerate(order):
                out[j % 2][k] = 1.0
        else:
            span = max(abs(x) for x, _ in speakers) or 1.0
            for k, (x, _) in enumerate(speakers):
                if x < -0.1 * span:
                    out[0][k] = 1.0
                elif x > 0.1 * span:
                    out[1][k] = 1.0
                else:
                    out[0][k] = out[1][k] = math.sqrt(0.5)
            if not any(out[0]) or not any(out[1]):
                return everywhere_gains(speakers, channels, "wide")
        for row in out:
            norm = math.sqrt(sum(v * v for v in row))
            row[:] = [v / norm for v in row]
        return out
    g = 1 / math.sqrt(n)
    return [[g] * n for _ in range(channels)]


def stereo_points(cx: float, cy: float, width: float, rotation_deg: float):
    """The left and right half of a stereo source in the space."""
    a = math.radians(rotation_deg)
    dx, dy = width * math.cos(a), -width * math.sin(a)
    return clamp_disk(cx - dx, cy - dy), clamp_disk(cx + dx, cy + dy)


# Ready-made layouts: (name, bus, x, y)
PRESETS = {
    "square": [("FL", 1, -0.707, 0.707), ("FR", 2, 0.707, 0.707), ("RL", 3, -0.707, -0.707), ("RR", 4, 0.707, -0.707)],
    "diamond": [("F", 1, 0, 1), ("R", 2, 1, 0), ("B", 3, 0, -1), ("L", 4, -1, 0)],
    "stereo_rear": [(n, b, round(math.sin(math.radians(a)), 3), round(math.cos(math.radians(a)), 3)) for n, b, a in (("FL", 1, -30), ("FR", 2, 30), ("RL", 3, -150), ("RR", 4, 150))],
    "hexagon": [(f"S{i + 1}", i + 1, round(math.sin(math.radians(i * 60 - 30)), 3),
                     round(math.cos(math.radians(i * 60 - 30)), 3)) for i in range(6)],
    "heptagon": [(f"S{i + 1}", i + 1, round(math.sin(math.radians(i * 360 / 7)), 3),
                  round(math.cos(math.radians(i * 360 / 7)), 3)) for i in range(7)],
    "octagon": [(f"S{i + 1}", i + 1, round(math.sin(math.radians(i * 45 - 22.5)), 3),
                 round(math.cos(math.radians(i * 45 - 22.5)), 3)) for i in range(8)],
    "five": [(n, b, round(math.sin(math.radians(a)), 3), round(math.cos(math.radians(a)), 3))
              for n, b, a in (("L", 1, -40), ("C", 2, 0), ("R", 3, 40), ("RR", 4, 140), ("RL", 5, -140))],
}


# --- Phase guard --------------------------------------------------------------
# The same signal from two speakers at similar levels arrives at different times and
# comb-filters (notches). The guard keeps a source on few speakers and keeps the extra
# speakers well below the main pair, so their copies are too weak to cut deep notches:
# 6 dB below ≈ 9.5 dB combs, 10 dB ≈ 5.7 dB, 15 dB ≈ 3.1 dB, 20 dB ≈ 1.7 dB.

def phase_guard(g: Sequence[float], max_speakers: int = 0, min_gap_db: float = 0.0,
                max_send_db: float | None = None, focus: float = 1.0) -> list[float]:
    """Limits how far one source spreads.
    focus: multiplies the level differences between speakers (in dB): 2 = a speaker 5 dB
           down goes 10 dB down. Smooth, so panning still glides; two equal speakers stay
           equal (a phantom image right between them is kept, its zone just gets narrower).
    max_speakers: keep only the N loudest speakers (0 = no limit).
    min_gap_db: speakers after the two loudest stay at least this far below the loudest.
                The top pair is left alone, so a phantom image between two speakers works.
    Both keep the total power. max_send_db then caps each speaker's level (lowers the
    total if a speaker would go over it)."""
    out = [max(0.0, float(v)) for v in g]
    n = len(out)
    if n == 0:
        return out
    power = sum(v * v for v in out)
    if focus > 1.0:
        out = [v ** focus for v in out]
    order = sorted(range(n), key=lambda k: -out[k])
    if 0 < max_speakers < n:
        for k in order[max_speakers:]:
            out[k] = 0.0
    if min_gap_db > 0 and n > 2:
        lim = out[order[0]] * 10 ** (-min_gap_db / 20)
        for k in order[2:]:
            out[k] = min(out[k], lim)
    now = sum(v * v for v in out)
    if now > 1e-12 and power > 0:
        f = math.sqrt(power / now)
        out = [v * f for v in out]
    if max_send_db is not None:
        cap = 10 ** (max_send_db / 20)
        out = [min(v, cap) for v in out]
    return out


BEAM_BACK_DB = 12.0    # a speaker is this much quieter straight behind it than inside its beam


def beam_gain(sx: float, sy: float, aim: float, half: float, x: float, y: float) -> float:
    """Level (linear) a speaker at (sx, sy) facing `aim` (radians, field coordinates) sends
    towards (x, y): 1 inside its beam (±half), falling smoothly to −BEAM_BACK_DB straight
    behind. half <= 0 = omni (a sub). The same model as the UI's heatmap."""
    if half <= 0:
        return 1.0
    dx, dy = x - sx, y - sy
    if dx * dx + dy * dy < 1e-12:
        return 1.0
    off = abs((math.atan2(dy, dx) - aim + math.pi) % (2 * math.pi) - math.pi)
    if off <= half:
        return 1.0
    f = min(1.0, (off - half) / max(0.3, math.pi - half))
    return 10 ** (-BEAM_BACK_DB * f / 20)


def comb_depth_db(x: float, y: float, speakers: Sequence[tuple[float, float]],
                  g: Sequence[float], size_m: float = 24.0, floor_ms: float = 0.05,
                  dirs: Sequence[tuple[float, float] | None] | None = None) -> float:
    """Worst comb-filter depth (dB, peak to notch) a listener at (x, y) hears for one
    source with speaker levels g: the two strongest arrivals, with 1/r distance loss and,
    with dirs ((aim, half) per speaker, None = omni), each speaker's beam.
    Arrivals closer than floor_ms are counted as one (no audible comb). 0 = clean."""
    m_per_unit = size_m / 2
    arr = []
    for k, ((sx, sy), v) in enumerate(zip(speakers, g)):
        if v <= 0:
            continue
        d = max(0.5, math.hypot(x - sx, y - sy) * m_per_unit)
        if dirs and dirs[k]:
            v *= beam_gain(sx, sy, dirs[k][0], dirs[k][1], x, y)
        arr.append((v / d, d / 343.0 * 1000))
    if len(arr) < 2:
        return 0.0
    arr.sort(key=lambda a: -a[0])
    (a1, t1), (a2, t2) = arr[0], arr[1]
    if abs(t1 - t2) < floor_ms:
        return 0.0
    r = min(0.999, a2 / a1)
    return 20 * math.log10((1 + r) / (1 - r))
