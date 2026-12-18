"""Output budget: which outputs the layout needs and whether this mixer has them.

plan() is pure: the engine hands over what it has set up (speakers, sub, booth, the preset's
AUX jack routing) and gets back "ready" or the exact conflicts, plus the nearest splits that
fit this mixer. Configure refuses a plan that isn't ready, so a bad layout never reaches the
mixer half-applied.

On the XR18 the outputs are the six AUX buses (one jack each) and the Main L/R pair. Main L/R
can be two speakers, or the summed feed for a sub ("sub on Main"), not both. A sub and a booth
on their own outputs need an AUX bus each.
"""
from __future__ import annotations

from . import xair as X

MAIN = (X.MAIN_L, X.MAIN_R)
SUB_MODES = ("aux", "main", "")      # sub on its own AUX bus, fed from Main L/R, or none


def out_name(bus: int, word: str = "AUX") -> str:
    return "Main L" if bus == X.MAIN_L else "Main R" if bus == X.MAIN_R else f"{word} {bus}"


def _span(buses: list[int], word: str) -> str:
    """AUX 1–4, Main L/R – runs of neighbouring buses written as one range."""
    aux = sorted(b for b in buses if b not in MAIN)
    parts, k = [], 0
    while k < len(aux):
        j = k
        while j + 1 < len(aux) and aux[j + 1] == aux[j] + 1:
            j += 1
        parts.append(f"{word} {aux[k]}" + (f"–{aux[j]}" if j > k else ""))
        k = j + 1
    mains = [b for b in MAIN if b in buses]
    if len(mains) == 2:
        parts.append("Main L/R")
    elif mains:
        parts.append(out_name(mains[0]))
    return ", ".join(parts)


def capacity(max_buses: int, main_pair: bool, sub: str = "", booth: bool = False) -> int:
    """The most speakers that fit next to the given sub and booth."""
    aux = max_buses - (sub == "aux") - bool(booth)
    if aux < 0:
        return -1
    return aux + (2 if main_pair and sub != "main" else 0)


def splits(n: int, sub: str, booth: bool, max_buses: int, main_pair: bool, limit: int = 4) -> list[dict]:
    """The nearest setups that fit: as many of the wanted speakers as possible, the sub kept
    (on its own AUX, else from Main L/R), the booth kept if there is room. Best first. When
    the wanted setup itself fits (only the outputs clash), it is the one choice."""
    subs = ["aux", "main", ""] if sub else [""]
    booths = [True, False] if booth else [False]
    cands = []
    for sm in subs:
        for bo in booths:
            cap = capacity(max_buses, main_pair, sm, bo)
            if cap < 1:
                continue
            k = min(n, cap)
            # what is given up: a speaker counts most, then the sub, then the booth;
            # a sub summed from Main instead of its own AUX costs a little (no own level)
            loss = (n - k) * 1.0 + (1.5 if sub and not sm else 0) + (1.0 if booth and not bo else 0) \
                + (0.3 if sub == "aux" and sm == "main" else 0) + (0.1 if sub == "main" and sm == "aux" else 0)
            cands.append({"speakers": k, "sub": sm, "booth": bo, "loss": loss})
    keep = []
    for c in sorted(cands, key=lambda c: c["loss"]):
        dominated = any(o["speakers"] >= c["speakers"] and (bool(o["sub"]) >= bool(c["sub"]))
                        and o["booth"] >= c["booth"] and o["loss"] < c["loss"] for o in keep)
        if not dominated:
            keep.append(c)
    for c in keep:
        c["label"] = split_label(c)
        c["gives_up"] = gives_up(n, sub, booth, c)
    return keep[:limit]


def split_label(c: dict) -> str:
    t = f"{c['speakers']} speaker{'s' if c['speakers'] != 1 else ''}"
    if c["sub"] == "aux":
        t += " + sub"
    elif c["sub"] == "main":
        t += " + sub on Main"
    if c["booth"]:
        t += " + booth"
    return t


def gives_up(n: int, sub: str, booth: bool, c: dict) -> str:
    out = []
    if c["speakers"] < n:
        k = n - c["speakers"]
        out.append(f"{k} speaker{'s' if k > 1 else ''}")
    if sub and not c["sub"]:
        out.append("the sub")
    elif sub == "aux" and c["sub"] == "main":
        out.append("the sub's own level (it plays the Main mix)")
    if booth and not c["booth"]:
        out.append("the booth")
    return ", ".join(out)


def plan(*, max_buses: int, main_pair: bool, speakers: list[dict], sub_bus: int | None,
         sub_on_main: bool, booth_bus: int | None, aux: list | None = None, word: str = "AUX",
         mixer: str = "XR18") -> dict:
    """Where every output goes, and what doesn't fit. aux: the preset's AUX jack routing
    [(kind, n)] (XR18), None when the mixer's own routing is left alone."""
    outs = list(range(1, max_buses + 1)) + (list(MAIN) if main_pair else [])
    roles: dict[int, list[str]] = {}
    for sp in speakers:
        roles.setdefault(int(sp["bus"]), []).append(str(sp["name"]))
    if sub_bus:
        roles.setdefault(int(sub_bus), []).append("SUB")
    if booth_bus:
        roles.setdefault(int(booth_bus), []).append("BOOTH")
    problems = []
    for b in sorted(roles):
        names = " and ".join(roles[b])
        if b not in outs:
            problems.append({"code": "missing", "bus": b,
                             "text": f"{names} on {out_name(b, word)}, which the {mixer} doesn't have."})
        elif len(roles[b]) > 1:
            problems.append({"code": "shared", "bus": b,
                             "text": f"{names} share {out_name(b, word)}: one output can feed only one of them."})
        elif b in MAIN and sub_on_main:
            problems.append({"code": "main", "bus": b,
                             "text": f"{names} on {out_name(b, word)}, but Main L/R feed the sub (all sources summed)."})
    if sub_bus and sub_bus in MAIN:
        problems.append({"code": "sub_main_bus", "bus": sub_bus,
                         "text": "The sub needs its own AUX bus, or set it to play from Main L/R."})
    if aux is not None:
        routed = {int(n) for kind, n in aux if kind == "bus"}
        for b in sorted(roles):
            if b <= max_buses and b not in routed and b in outs:
                problems.append({"code": "unrouted", "bus": b,
                                 "text": f"No AUX jack plays bus {b} in this preset's routing, so {' and '.join(roles[b])} stay silent."})
    sub = "aux" if sub_bus else "main" if sub_on_main else ""
    n, booth = len(speakers), bool(booth_bus)
    need = n + (sub == "aux") + booth
    cap = capacity(max_buses, main_pair, sub, booth)
    spare = [b for b in outs if b not in roles and not (sub_on_main and b in MAIN)]
    spk_buses = [sp["bus"] for sp in speakers if sp["bus"] in outs]
    parts = [f"{n} speaker{'s' if n != 1 else ''} on {_span(spk_buses, word)}" if spk_buses else "no speakers"]
    if sub == "aux":
        parts.append(f"sub on {out_name(sub_bus, word)}")
    elif sub == "main":
        parts.append("sub from Main L/R")
    if booth:
        parts.append(f"booth on {out_name(booth_bus, word)}")
    if spare:
        parts.append(f"{_span(spare, word)} spare")
    ok = not problems
    return {"ok": ok, "need": need, "have": len(outs), "cap": max(cap, 0), "spare": spare,
            "summary": " · ".join(parts), "problems": problems,
            "fits": [] if ok else splits(n, sub, booth, max_buses, main_pair)}
