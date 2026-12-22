"""A movement made by hand: what the hand did, cleaned up so it can be played again.

A gesture is a list of places evenly spaced in time, plus how long it took. The places are the
room's own coordinates (-1..1), so the same gesture plays on any number of speakers, and a sound
that starts somewhere else joins it on the way.
"""
from __future__ import annotations

import math

from .spatial import clamp, clamp_disk

STEP_S = 1 / 12          # one kept place per this many seconds
MAX_PTS = 240            # a longer gesture keeps fewer places a second
MAX_S = 60.0             # recording stops here; the hand still moves the sound
MIN_S, MIN_LEN = 0.25, 0.08     # less than this is a touch, not a gesture
MAX_KEPT = 6             # gestures kept for later


def length(pts: list) -> float:
    return sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))


def clean(trace: list) -> dict | None:
    """trace: [(t, x, y), …] as recorded → {"pts", "secs"}, or None if the hand hardly moved."""
    if len(trace) < 2:
        return None
    t, i0 = [p[0] for p in trace], 0
    while i0 < len(trace) - 2 and math.dist(trace[i0 + 1][1:], trace[0][1:]) < 0.02:
        i0 += 1                                          # waiting before the first move is not part of it
    trace, t = trace[i0:], t[i0:]
    secs = min(MAX_S, t[-1] - t[0])
    if secs < MIN_S or length([p[1:] for p in trace]) < MIN_LEN:
        return None
    n = max(6, min(MAX_PTS, int(secs / STEP_S) + 1))
    out, k = [], 0
    for i in range(n):
        at = t[0] + secs * i / (n - 1)
        while k < len(trace) - 2 and t[k + 1] < at:
            k += 1
        a, b = trace[k], trace[k + 1]
        w = min(1.0, max(0.0, (at - a[0]) / max(1e-6, b[0] - a[0])))
        out.append([round(a[1] + (b[1] - a[1]) * w, 3), round(a[2] + (b[2] - a[2]) * w, 3)])
    return {"pts": out, "secs": round(secs, 2)}


def closed(g: dict) -> dict:
    """The same gesture as a loop: a way back from its end to its start at its own usual speed."""
    pts, secs = g["pts"], g["secs"]
    gap, speed = math.dist(pts[-1], pts[0]), length(pts) / secs
    back = min(4.0, max(0.3, gap / max(speed, 0.15)))
    dt = secs / (len(pts) - 1)
    n = max(1, round(back / dt))
    (x0, y0), (x1, y1) = pts[-1], pts[0]
    way = []
    for i in range(1, n):
        w = i / n
        w = w * w * (3 - 2 * w)
        way.append([round(x0 + (x1 - x0) * w, 3), round(y0 + (y1 - y0) * w, 3)])
    return {"pts": pts + way, "secs": round(secs + n * dt, 2), "joins": round(secs / (secs + n * dt), 4)}


def to_beats(secs: float, bpm: float) -> float:
    """The whole number of beats (bars, when it is long) nearest to this length."""
    b = secs * bpm / 60.0
    return float(min((1, 2, 4, 8) if b < 6 else (4 * max(1, round(b / 4)),), key=lambda n: abs(math.log(n / max(b, 0.1)))))


def at(pts: list, u: float, loop: bool = False) -> tuple[float, float]:
    """The place at u = 0..1, on a smooth curve through the kept places."""
    n = len(pts)
    p = (u % 1.0) * n if loop else min(1.0, max(0.0, u)) * (n - 1)
    i = min(int(p), n - 1 if loop else n - 2)
    t = p - i
    get = (lambda k: pts[k % n]) if loop else (lambda k: pts[min(n - 1, max(0, k))])
    a, b, c, d = get(i - 1), get(i), get(i + 1), get(i + 2)
    t2, t3 = t * t, t * t * t
    return tuple(0.5 * (2 * b[j] + (c[j] - a[j]) * t + (2 * a[j] - 5 * b[j] + 4 * c[j] - d[j]) * t2
                        + (3 * b[j] - a[j] - 3 * c[j] + d[j]) * t3) for j in (0, 1))


def load(g) -> dict | None:
    """A kept gesture from a file or a message, within limits; None if it isn't one."""
    try:
        pts = [[round(v, 3) for v in clamp_disk(clamp(float(x)), clamp(float(y)))] for x, y in g["pts"]][:MAX_PTS]
        secs = min(MAX_S, max(MIN_S, float(g["secs"])))
        beats = min(512.0, max(1.0, float(g["beats"]))) if g.get("beats") else None
        if len(pts) < 2 or not all(math.isfinite(v) for p in pts for v in p) or not math.isfinite(secs):
            return None
        return {"pts": pts, "secs": round(secs, 2), "beats": beats, "name": str(g.get("name") or "")[:24]}
    except (TypeError, ValueError, KeyError, AttributeError):
        return None
