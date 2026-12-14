"""Valmiit mikseripresetit XR18:lle (X Air -sarja).

Preset määrää kaiuttimien asettelun, subin väylän ja XR18:n aux-lähtöjen
reitityksen. Engine.configure_mixer() tekee asetukset mikseriin OSC:llä,
ja scn_text() tuottaa saman reitityksen X-Air Editin .scn-tekstimuodossa.
"""
from __future__ import annotations

from . import xair as X

# aux-lähdöt 1–6: (lähde, numero)
_B = lambda n: ("bus", n)

MIXER_PRESETS = {
    "quad_sub": {
        "label": "4 speakers + sub",
        "about": "Speakers on AUX 1–4, sub on AUX 5, AUX 6 spare. Main L/R untouched.",
        "layout": "square", "sub": 5, "assign_lr": False,
        "aux": [_B(1), _B(2), _B(3), _B(4), _B(5), _B(6)],
    },
    "quad_main": {
        "label": "4 speakers, sub on Main",
        "about": "Speakers on AUX 1–4, sub fed from Main L/R (all channels summed). AUX 5–6 spare.",
        "layout": "square", "sub": 0, "assign_lr": True,
        "aux": [_B(1), _B(2), _B(3), _B(4), _B(5), _B(6)],
    },
    "five_sub": {
        "label": "5 speakers + sub",
        "about": "Speakers on AUX 1–5, sub on AUX 6.",
        "layout": "five", "sub": 6, "assign_lr": False,
        "aux": [_B(1), _B(2), _B(3), _B(4), _B(5), _B(6)],
    },
    "octo_main": {
        "label": "8 speakers (AUX + Main L/R)",
        "about": "Speakers 1–6 on AUX 1–6, 7–8 on Main L/R (8.0). For a sub, feed it from Main L/R and run speakers 7–8 through it. EntropyMix takes over the channel faders and pans.",
        "layout": "octagon", "sub": 0, "assign_lr": False,
        "aux": [_B(1), _B(2), _B(3), _B(4), _B(5), _B(6)],
    },
    "hex_main": {
        "label": "6 speakers, sub on Main",
        "about": "Speakers on AUX 1–6, sub fed from Main L/R.",
        "layout": "hexagon", "sub": 0, "assign_lr": True,
        "aux": [_B(1), _B(2), _B(3), _B(4), _B(5), _B(6)],
    },
}


def scn_text(name: str) -> str:
    """Reititys X-Air Editin .scn-muodossa (rivi = osoite + arvot)."""
    p = MIXER_PRESETS[name]
    lines = [f"/routing/aux/{k:02d} {X.xair_aux_src_name(*src)} POST"
             for k, src in enumerate(p["aux"], start=1)]
    lines += ["/routing/main/01 LR"]
    return "\n".join(lines) + "\n"
