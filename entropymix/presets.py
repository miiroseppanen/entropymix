"""Mixer presets for the XR18 (X Air series).

A preset sets the speakers (layout and buses), the sub, the booth and the XR18's aux
output routing. Engine.configure_mixer() sets them on the mixer over OSC, and
scn_text() writes the routing in X-Air Edit's .scn text format.

The neutral presets live in this file. Your own, rig-specific presets (EQ, levels,
booth) go in local/presets.toml, which stays out of version control – see
local.example/presets.toml.
"""
from __future__ import annotations

import copy
import logging
import tomllib
from pathlib import Path

from . import xair as X

log = logging.getLogger("presets")

_B = lambda n: ("bus", n)
AUX_ALL = [_B(1), _B(2), _B(3), _B(4), _B(5), _B(6)]
L, R = X.MAIN_L, X.MAIN_R
MAIN_NOTE = " EntropyMix drives the channel faders and pans (Main L/R as speakers)."

MIXER_PRESETS = {
    # "computer": only offered while this computer plays the sound itself (Mixer: This computer)
    "computer_stereo": {
        "label": "Stereo pair",
        "about": "Two speakers, left and right, on any stereo output: hi-fi, monitors, a sound card. "
                 "Sources pan between them.",
        "speakers": [{"name": "L", "bus": 1, "x": -0.7, "y": 0.5},
                     {"name": "R", "bus": 2, "x": 0.7, "y": 0.5}],
        "sub": 0, "assign_lr": False, "aux": AUX_ALL, "computer": True,
    },
    "computer_laptop": {
        "label": "MacBook speakers",
        "about": "The laptop's own two speakers. A desk-sized area, so sources move between "
                 "left and right without long trips.",
        "speakers": [{"name": "L", "bus": 1, "x": -0.5, "y": 0.3, "model": "macbook-speakers", "beam": 150},
                     {"name": "R", "bus": 2, "x": 0.5, "y": 0.3, "model": "macbook-speakers", "beam": 150}],
        "area": [2.0, 2.0],
        "sub": 0, "assign_lr": False, "aux": AUX_ALL, "computer": True,
    },
    "computer_headphones": {
        "label": "Headphones",
        "about": "Wired or Bluetooth: left ear and right ear, you in the middle. "
                 "Left on the map is the left ear; front, back and distance only change the level. "
                 "Bluetooth adds about 0.2 s of delay.",
        "speakers": [{"name": "L", "bus": 1, "x": -0.9, "y": -0.35, "model": "headphones", "beam": 0},
                     {"name": "R", "bus": 2, "x": 0.9, "y": -0.35, "model": "headphones", "beam": 0}],
        "area": [2.0, 2.0],
        "sub": 0, "assign_lr": False, "aux": AUX_ALL, "computer": True,
    },
    "computer_quad": {
        "label": "4 speakers (4-output device)",
        "about": "A sound device with four or more outputs: outputs 1–4 play the four speakers. "
                 "No sub.",
        "layout": "square", "buses": [1, 2, 3, 4], "sub": 0, "assign_lr": False, "aux": AUX_ALL,
        "computer": True,
    },
    "stereo_test": {
        "label": "Stereo test (Main L/R)",
        "about": "Two speakers on Main L/R – the XR18's phones output plays them too, so monitors "
                 "on the phones out make a desk test rig. No sub. Cue in Mixxx (DDJ-SB headphones), "
                 "not with EntropyMix's Cue: a solo takes over the phones output." + MAIN_NOTE,
        "speakers": [{"name": "L", "bus": L, "x": -0.7, "y": 0.5},
                     {"name": "R", "bus": R, "x": 0.7, "y": 0.5}],
        "sub": 0, "assign_lr": False, "aux": AUX_ALL,
    },
    "quad_sub": {
        "label": "4 speakers + sub",
        "about": "Speakers on AUX 1–4, sub on AUX 5, AUX 6 spare. Main L/R untouched.",
        "layout": "square", "sub": 5, "assign_lr": False, "aux": AUX_ALL,
    },
    "quad_main": {
        "label": "4 speakers, sub on Main",
        "about": "Speakers on AUX 1–4, sub fed from Main L/R (all channels summed). AUX 5–6 spare.",
        "layout": "square", "sub": 0, "assign_lr": True, "aux": AUX_ALL,
    },
    "five_sub": {
        "label": "5 speakers + sub",
        "about": "Speakers on AUX 1–5, sub on AUX 6.",
        "layout": "five", "sub": 6, "assign_lr": False, "aux": AUX_ALL,
    },
    "hex_main": {
        "label": "6 speakers, sub on Main",
        "about": "Speakers on AUX 1–6, sub fed from Main L/R.",
        "layout": "hexagon", "sub": 0, "assign_lr": True, "aux": AUX_ALL,
    },
    "hex_sub": {
        "label": "6 speakers + sub",
        "about": "Speakers on AUX 1–4 and Main L/R, sub on AUX 5, AUX 6 spare." + MAIN_NOTE,
        "layout": "hexagon", "buses": [1, 2, L, 3, 4, R], "sub": 5, "assign_lr": False, "aux": AUX_ALL,
    },
    "hept_sub": {
        "label": "7 speakers + sub",
        "about": "Speakers on AUX 1–5 and Main L/R, sub on AUX 6." + MAIN_NOTE,
        "layout": "heptagon", "buses": [1, 2, 3, L, 4, 5, R], "sub": 6, "assign_lr": False, "aux": AUX_ALL,
    },
    "octo_main": {
        "label": "8 speakers (AUX + Main L/R)",
        "about": "Speakers 1–6 on AUX 1–6, 7–8 on Main L/R (8.0). For a sub, feed it from Main L/R "
                 "and run speakers 7–8 through it." + MAIN_NOTE,
        "layout": "octagon", "sub": 0, "assign_lr": False, "aux": AUX_ALL,
    },
}

_EQ_TYPES = {"lcut": X.EQ_LCUT, "lshv": X.EQ_LSHV, "peq": X.EQ_PEQ, "veq": X.EQ_VEQ,
             "hshv": X.EQ_HSHV, "hcut": X.EQ_HCUT}
_OUT = {"L": L, "R": R, "main_l": L, "main_r": R}


def _bus(v) -> int:
    return _OUT[v] if isinstance(v, str) else int(v)


def load_local(path: Path) -> dict:
    """Reads your own presets (local/presets.toml). Speaker models ([models.*]) are merged
    into the presets' speakers: trim, hpf (or hpf_sub when a sub is in use) and
    eq = [[type, Hz, dB, Q], ...]."""
    if not path.exists():
        return {}
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as e:
        log.warning("Could not read %s: %s", path, e)
        return {}
    models = data.get("models", {})
    out = {}
    for pid, p in data.get("preset", {}).items():
        sub = int(p.get("sub", 0))
        speakers = []
        for sp in p.get("speakers", []):
            m = models.get(sp.get("model", ""), {})
            spk = {"name": str(sp["name"])[:8], "bus": _bus(sp["bus"]),
                   "x": float(sp["x"]), "y": float(sp["y"]),
                   "model": sp.get("model", ""),
                   "trim": float(sp.get("trim", m.get("trim", 0.0)))}
            hpf = sp.get("hpf", m.get("hpf_sub" if sub else "hpf", 0))
            if hpf:
                spk["hpf"] = float(hpf)
            eq = sp.get("eq", m.get("eq"))
            if eq:
                spk["eq"] = [[_EQ_TYPES[str(t).lower()], float(hz), float(g), float(q)]
                             for t, hz, g, q in eq][:5]
            speakers.append(spk)
        aux = [("bus", int(a)) if not isinstance(a, str) else
               (("L", 1) if a == "L" else ("R", 1) if a == "R" else ("bus", int(a.lstrip("Bbus"))))
               for a in p.get("aux", [1, 2, 3, 4, 5, 6])]
        out[pid] = {"label": p.get("label", pid), "about": p.get("about", ""), "local": True,
                    "speakers": speakers, "sub": sub, "assign_lr": bool(p.get("assign_lr", False)),
                    "booth": int(p.get("booth", 0)), "booth_db": float(p.get("booth_db", -6.0)),
                    "booth_hpf": float(p.get("booth_hpf", 0)), "aux": aux}
    if out:
        log.info("Local presets: %s", ", ".join(out))
    return out


def all_presets(local_path: Path | None) -> dict:
    p = copy.deepcopy(MIXER_PRESETS)
    if local_path:
        p.update(load_local(local_path))
    return p


def scn_text(preset: dict) -> str:
    """The routing in X-Air Edit's .scn format (a line = address + values)."""
    lines = [f"/routing/aux/{k:02d} {X.xair_aux_src_name(*src)} POST"
             for k, src in enumerate(preset["aux"], start=1)]
    lines += ["/routing/main/01 LR"]
    return "\n".join(lines) + "\n"
