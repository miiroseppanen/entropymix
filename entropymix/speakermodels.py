"""Speaker models (profiles): what a type of speaker is like, so each speaker on the map can
say "I am an EV Everse 12" and get the right beam and output EQ.

A model holds the datasheet facts (beam, frequency range, max SPL), the output settings it
wants (high-pass with and without a sub, a low-pass for subs, up to 4 EQ bands) and, when
measured with the turn test, its directivity (polar), on-axis response and latency.

Built-in models live here; your own ones in local/speaker_models.json (git ignores local/).
[models.*] in local/presets.toml show up too (read-only). Import / export as JSON
(format "entropymix-speaker"), or a frequency response as CSV / TXT (Hz, dB per line,
e.g. a REW export or a manufacturer's data)."""
from __future__ import annotations

import copy
import json
import logging
import math
import re
from pathlib import Path

from . import xair as X

log = logging.getLogger(__name__)

FORMAT = "entropymix-speaker"
VERSION = 1
# the phone sweep's 1/3-octave bands (index.html FR_BANDS / frHz): 100 Hz … 10 kHz
FR_HZ = [100.0 * 2 ** (k / 3) for k in range(21)]
KINDS = ("top", "sub")
SOURCES = ("datasheet", "measured", "imported", "own")
EQ_NAMES = {"lcut": X.EQ_LCUT, "lshv": X.EQ_LSHV, "peq": X.EQ_PEQ, "veq": X.EQ_VEQ,
            "hshv": X.EQ_HSHV, "hcut": X.EQ_HCUT}
MAX_EQ = 4                 # bus EQ: band 1 is the high-pass, room correction needs room too
TURN_ANGLES = (0, 30, 60, 90, 135, 180)
SPEED_OF_SOUND = 343.0

BUILTIN = {
    "ev-everse-12": {
        "name": "EV Everse 12", "maker": "Electro-Voice", "kind": "top", "beam": 100, "beam_v": 60,
        "lo_hz": 55, "hi_hz": 20000, "max_spl": 126, "hpf": 0, "hpf_sub": 100, "lpf": 0,
        "eq": [], "latency_ms": None, "fr": None, "polar": [], "source": "datasheet",
        "notes": "Datasheet: 12\" two-way, 55 Hz–20 kHz (−3 dB), 45 Hz (−10 dB), coverage 100° × 60°, "
                 "126 dB max. Its DSP latency isn't published: measure it with the turn test against another speaker.",
    },
    "macbook-speakers": {
        "name": "MacBook speakers", "maker": "Apple", "kind": "top", "beam": 150, "beam_v": 120,
        "lo_hz": 100, "hi_hz": 20000, "max_spl": 0, "hpf": 0, "hpf_sub": 0, "lpf": 0,
        "eq": [], "latency_ms": None, "fr": None, "polar": [], "source": "own",
        "notes": "A laptop's built-in pair, about 25–30 cm apart, facing up and out: wide and even, "
                 "little below ~100 Hz. Rough values, not a datasheet – measure to make them exact.",
    },
    "headphones": {
        "name": "Headphones", "maker": "", "kind": "top", "beam": 0,
        "lo_hz": 20, "hi_hz": 20000, "max_spl": 0, "hpf": 0, "hpf_sub": 0, "lpf": 0,
        "eq": [], "latency_ms": None, "fr": None, "polar": [], "source": "own",
        "notes": "One driver at each ear: no beam and no room, so the map is a left–right image "
                 "(distance only makes a source quieter).",
    },
    "klipsch-r-51pm": {
        "name": "Klipsch R-51PM", "maker": "Klipsch", "kind": "top", "beam": 90, "beam_v": 90,
        "lo_hz": 68, "hi_hz": 21000, "max_spl": 107, "hpf": 0, "hpf_sub": 100, "lpf": 0,
        "eq": [], "latency_ms": None, "fr": None, "polar": [], "source": "datasheet",
        "notes": "Powered bookshelf pair (klipsch.com spec sheet v03): 1\" aluminium compression driver on a "
                 "90° × 90° Tractrix horn, 5.25\" IMG woofer, crossover 1663 Hz, rear bass port, 68 Hz–21 kHz "
                 "(bass to 49 Hz at 35 % volume), 107.3 dB max, 60 W per channel. Sub out (RCA). Over Bluetooth "
                 "the sound comes about 0.2 s late – the optical, USB or 3.5 mm input has no such delay.",
    },
    "generic-top": {
        "name": "Generic top", "maker": "", "kind": "top", "beam": 90,
        "lo_hz": 70, "hi_hz": 18000, "max_spl": 0, "hpf": 0, "hpf_sub": 100, "lpf": 0,
        "eq": [], "latency_ms": None, "fr": None, "polar": [], "source": "own",
        "notes": "A typical 8–12\" two-way box. Copy it and enter your speaker's datasheet.",
    },
    "generic-sub": {
        "name": "Generic sub", "maker": "", "kind": "sub", "beam": 0,
        "lo_hz": 40, "hi_hz": 120, "max_spl": 0, "hpf": 30, "hpf_sub": 30, "lpf": 100,
        "eq": [], "latency_ms": None, "fr": None, "polar": [], "source": "own",
        "notes": "Subsonic high-pass 30 Hz, low-pass 100 Hz (match the tops' high-pass).",
    },
}
# ids that were built in once: a speaker or file that still names one gets the model that replaced it
# (EV Everse 8 was a mistake – the rig's speakers are Everse 12)
LEGACY = {"ev-everse-8": "ev-everse-12"}


def _num(v, lo: float, hi: float, default: float = 0.0) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    if math.isnan(f):
        return default
    return min(hi, max(lo, f))


def _eq_band(b) -> list | None:
    """[type, Hz, dB, Q] with type a name ("peq") or the mixer's number."""
    try:
        t, hz, g, q = b
    except (TypeError, ValueError):
        return None
    if isinstance(t, str):
        t = t.lower()
        if t not in EQ_NAMES:
            return None
    else:
        names = {v: k for k, v in EQ_NAMES.items()}
        if int(t) not in names:
            return None
        t = names[int(t)]
    return [t, round(_num(hz, 20, 20000, 1000), 1), round(_num(g, -15, 15), 1), round(_num(q, 0.3, 10, 1), 2)]


def clean(d: dict) -> dict:
    """A model with every field in range (unknown keys dropped). Raises ValueError if it has no name."""
    if not isinstance(d, dict):
        raise ValueError("not an object")
    name = str(d.get("name") or "").strip()[:28]
    if not name:
        raise ValueError("a speaker model needs a name")
    kind = d.get("kind") if d.get("kind") in KINDS else "top"
    hz = lambda k, lo, hi, dflt=0: int(round(_num(d.get(k, dflt), 0, hi))) if _num(d.get(k, dflt), 0, hi) >= lo else 0
    m = {"name": name, "maker": str(d.get("maker") or "").strip()[:28], "kind": kind,
         "beam": int(round(_num(d.get("beam", 0 if kind == "sub" else 90), 0, 180))),
         "beam_v": int(round(_num(d.get("beam_v", 0), 0, 180))),
         "lo_hz": hz("lo_hz", 15, 2000), "hi_hz": hz("hi_hz", 50, 24000),
         "max_spl": int(round(_num(d.get("max_spl"), 0, 160))),
         "hpf": hz("hpf", 20, 400), "hpf_sub": hz("hpf_sub", 20, 400), "lpf": hz("lpf", 40, 400),
         "eq": [b for b in (_eq_band(b) for b in list(d.get("eq") or [])[:MAX_EQ]) if b],
         "latency_ms": None if d.get("latency_ms") in (None, "") else round(_num(d["latency_ms"], -50, 50), 2),
         "fr": None, "polar": [],
         "source": d.get("source") if d.get("source") in SOURCES else "own",
         "notes": str(d.get("notes") or "")[:400]}
    fr = d.get("fr")
    if isinstance(fr, list) and fr and isinstance(fr[0], (list, tuple)):   # [[Hz, dB], ...]
        fr = resample([p[:2] for p in fr if isinstance(p, (list, tuple)) and len(p) >= 2])
    if isinstance(fr, dict):                 # {"hz": [...], "db": [...]}: resample to our bands
        fr = resample(list(zip(fr.get("hz", []), fr.get("db", []))))
    if isinstance(fr, list) and len(fr) == len(FR_HZ):
        m["fr"] = [round(_num(v, -40, 40), 1) for v in fr]
    for p in list(d.get("polar") or [])[:16]:
        try:
            m["polar"].append([int(round(_num(p[0], 0, 180))), round(_num(p[1], -40, 10), 1)])
        except (TypeError, IndexError):
            continue
    m["polar"].sort()
    return m


def export(m: dict) -> dict:
    """The model as a file: the format tag first, then the fields; fr with its frequencies."""
    out = {"format": FORMAT, "version": VERSION}
    out.update({k: v for k, v in m.items() if k not in ("builtin", "origin", "id")})
    if m.get("fr"):
        out["fr"] = {"hz": [round(h, 1) for h in FR_HZ], "db": m["fr"]}
    return out


def resample(pairs) -> list | None:
    """A frequency response (Hz, dB pairs, any spacing) as our 1/3-octave bands, normalised
    so the 200 Hz – 5 kHz average is 0 dB (as the phone's sweep). Bands the data doesn't
    cover take the nearest band's value. None if fewer than 3 usable points."""
    pts = sorted((float(h), float(g)) for h, g in pairs
                 if _num(h, 0, 1e6) > 0 and not math.isnan(float(g)))
    if len(pts) < 3:
        return None
    out = []
    for f in FR_HZ:
        lo, hi = f / 2 ** (1 / 6), f * 2 ** (1 / 6)
        inside = [g for h, g in pts if lo <= h < hi]
        if inside:
            out.append(10 * math.log10(sum(10 ** (g / 10) for g in inside) / len(inside)))
            continue
        # no point inside the band: interpolate on a log-frequency axis (or hold the end)
        below = [p for p in pts if p[0] < f]
        above = [p for p in pts if p[0] >= f]
        if not below:
            out.append(above[0][1])
        elif not above:
            out.append(below[-1][1])
        else:
            (h0, g0), (h1, g1) = below[-1], above[0]
            t = math.log(f / h0) / math.log(h1 / h0) if h1 > h0 else 0
            out.append(g0 + (g1 - g0) * t)
    mid = [v for f, v in zip(FR_HZ, out) if 200 <= f <= 5000]
    ref = sum(mid) / len(mid)
    return [round(v - ref, 1) for v in out]


def low_end(fr: list | None, drop_db: float = 6.0) -> int:
    """The lowest frequency the response holds within drop_db of its mid level (0 if it never
    falls that far inside our bands, which start at 100 Hz)."""
    if not fr:
        return 0
    for k in range(len(FR_HZ) - 1, -1, -1):
        if FR_HZ[k] < 300 and fr[k] < -drop_db:
            return int(round(FR_HZ[min(k + 1, len(FR_HZ) - 1)]))
    return 0


def parse_csv(text: str) -> list | None:
    """Hz, dB per line (comma, semicolon, tab or space; comment lines with * # or text skipped)."""
    pairs = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line[0] in "*#;/":
            continue
        nums = re.findall(r"[-+]?\d+(?:[.,]\d+)?(?:[eE][-+]?\d+)?", line)
        if len(nums) < 2 or re.match(r"^[A-Za-z]", line):
            continue
        # "1000,5;-3,2" (decimal commas with ; separators) vs "1000,-3.2"
        if ";" in line or "\t" in line:
            nums = [n.replace(",", ".") for n in re.split(r"[;\t ]+", line) if n]
        try:
            pairs.append((float(nums[0]), float(nums[1])))
        except ValueError:
            continue
    return resample(pairs)


def parse_import(text: str, filename: str = "") -> list[dict]:
    """Models from an imported file: our JSON (one model or a list), TOML [models.*],
    or a frequency response as CSV / TXT (named after the file). Raises ValueError."""
    stem = re.sub(r"\.[A-Za-z0-9]+$", "", Path(filename or "imported").name)[:28] or "Imported"
    t = text.lstrip("\ufeff").strip()
    # pasted from a chat: the JSON may sit in a ``` block or between other text
    fence = re.search(r"```[a-zA-Z]*\s*\n(.*?)```", t, re.S)
    if fence:
        t = fence.group(1).strip()
    elif not t.startswith(("{", "[")) and "{" in t and "}" in t and '"name"' in t:
        t = t[t.index("{"):t.rindex("}") + 1]
    if t.startswith("{") or (t.startswith("[") and not re.match(r"\[\s*models\.", t)):
        try:
            data = json.loads(t)
        except json.JSONDecodeError as err:
            raise ValueError(f"not valid JSON: {err.msg} (line {err.lineno})") from None
        items = data if isinstance(data, list) else data.get("models", [data]) if isinstance(data, dict) else []
        out = []
        for it in items:
            if isinstance(it, dict) and it.get("format") not in (None, FORMAT):
                raise ValueError(f"unknown format {it.get('format')!r}")
            m = clean(it)
            if m["source"] == "own":
                m["source"] = "imported"
            out.append(m)
        if not out:
            raise ValueError("no speaker model in the file")
        return out
    if "[models." in t:
        import tomllib
        try:
            data = tomllib.loads(t)
        except tomllib.TOMLDecodeError as err:
            raise ValueError(f"not valid TOML: {err}") from None
        return [from_toml(k, v) for k, v in data.get("models", {}).items()]
    fr = parse_csv(t)
    if fr is None:
        raise ValueError("no model and no frequency response (Hz, dB per line) found")
    return [clean({"name": stem, "fr": fr, "lo_hz": low_end(fr), "source": "imported",
                   "notes": f"Frequency response imported from {Path(filename).name or 'a file'}."})]


def from_toml(key: str, v: dict) -> dict:
    """A [models.NAME] table of local/presets.toml as a model."""
    return clean({"name": key, "hpf": v.get("hpf", 0), "hpf_sub": v.get("hpf_sub", v.get("hpf", 0)),
                  "eq": v.get("eq", []), "beam": v.get("beam", 90), "kind": v.get("kind", "top"),
                  "lpf": v.get("lpf", 0), "source": "own", "notes": "From local/presets.toml."})


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:32] or "model"


def eq_for_mixer(m: dict) -> list:
    """The model's EQ bands as the mixer's [type number, Hz, dB, Q]."""
    return [[EQ_NAMES[t], hz, g, q] for t, hz, g, q in m.get("eq", [])]


# ---------------------------------------------------------------- turn test
def beam_fit(polar: list) -> dict:
    """Fits the map's beam model (spatial.beam_gain: flat inside ±half, then down to −12 dB
    straight behind) to measured [[angle°, dB against on-axis], ...]. Also the classic
    datasheet coverage: twice the angle where the level is 6 dB down (None if it never is).
    Returns {"beam": degrees (0 = omni), "rms": fit error dB, "cov6": degrees or None}."""
    from .spatial import BEAM_BACK_DB
    pts = [(float(a), float(d)) for a, d in polar]
    if len(pts) < 3:
        return {"beam": None, "rms": None, "cov6": None}

    def model(off_deg: float, beam: int) -> float:
        if beam <= 0:
            return 0.0
        half, off = math.radians(beam / 2), math.radians(off_deg)
        if off <= half:
            return 0.0
        return -BEAM_BACK_DB * min(1.0, (off - half) / max(0.3, math.pi - half))

    best = None
    for beam in range(0, 181, 5):
        err = [d - model(a, beam) for a, d in pts]
        mean = sum(err) / len(err)       # the on-axis reading is noisy too: fit the shape, not the 0
        rms = math.sqrt(sum((e - mean) ** 2 for e in err) / len(err))
        if best is None or rms < best[1] - 1e-9:
            best = (beam, rms)
    cov = None
    for (a0, d0), (a1, d1) in zip(pts, pts[1:]):
        if d0 > -6.0 >= d1:
            cov = int(round(2 * (a0 + (a1 - a0) * (d0 + 6.0) / (d0 - d1 if d0 != d1 else 1))))
            break
    return {"beam": best[0], "rms": round(best[1], 1), "cov6": cov}


def turn_result(turn: dict) -> dict | None:
    """What a turn test has measured so far: per angle the tested speaker's level against
    the reference (relative to 0°), the fitted beam, the on-axis response and the latency
    against the reference speaker. None until 0° is measured."""
    pts = turn.get("pts", {})
    zero = pts.get("0")
    if not zero:
        return None
    polar = [[int(a), round(p["rel"] - zero["rel"], 1)] for a, p in sorted(pts.items(), key=lambda kv: int(kv[0]))]
    fit = beam_fit(polar)
    lat = zero["ms"]
    da, db = turn.get("dist_a"), turn.get("dist_b")
    if da and db:                        # take the path difference out: what's left is the electronics
        lat -= (float(da) - float(db)) / SPEED_OF_SOUND * 1000
    return {"polar": polar, **fit, "fr": zero.get("fr"), "latency_ms": round(lat, 2),
            "latency_sure": bool(da and db), "lo_hz": low_end(zero.get("fr"))}


def toml_models(path: Path) -> dict:
    """The [models.*] tables of local/presets.toml ({} if none or unreadable)."""
    import tomllib
    try:
        return tomllib.loads(path.read_text(encoding="utf-8")).get("models", {})
    except (OSError, tomllib.TOMLDecodeError):
        return {}


class Library:
    """Built-in models + your own (local/speaker_models.json) + presets.toml models."""

    def __init__(self, path: Path, toml_models: dict | None = None):
        self.path = path
        self.toml = {slug(k): from_toml(k, v) for k, v in (toml_models or {}).items()}
        self.own: dict[str, dict] = {}
        from .engine import read_json
        data = read_json(path)
        for k, v in ((data or {}).get("models", {}) or {}).items():
            try:
                self.own[str(k)] = clean(v)
            except ValueError:
                log.warning("Speaker model %s in %s skipped", k, path.name)

    def get(self, mid: str) -> dict | None:
        return self.own.get(mid) or self.toml.get(mid) or BUILTIN.get(LEGACY.get(mid, mid))

    def all(self) -> dict:
        out = {}
        for origin, group in (("builtin", BUILTIN), ("toml", self.toml), ("own", self.own)):
            for k, m in group.items():
                out[k] = dict(copy.deepcopy(m), id=k, origin=origin)
        return out

    def _free_id(self, name: str) -> str:
        base = slug(name)
        k, n = base, 2
        while k in BUILTIN or k in self.toml or k in self.own:
            k, n = f"{base}-{n}", n + 1
        return k

    def save(self, data: dict, mid: str | None = None) -> str:
        """Saves your own model (new when mid is empty or names a built-in / TOML one, which
        stay as they are). Returns its id."""
        m = clean(data)
        if not mid or mid not in self.own:
            mid = self._free_id(m["name"])
        self.own[mid] = m
        self._write()
        return mid

    def delete(self, mid: str) -> bool:
        if mid in self.own:
            del self.own[mid]
            self._write()
            return True
        return False

    def _write(self):
        from .engine import write_json
        self.path.parent.mkdir(parents=True, exist_ok=True)
        write_json(self.path, {"format": FORMAT, "version": VERSION, "models": self.own})
