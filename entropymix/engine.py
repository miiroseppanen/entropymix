"""Control logic: keeps the state, works out the send levels and talks to the mixer (XR18 / X32).

The XR18 does all the audio. If this program crashes, the sound carries on at the
last values.
"""
from __future__ import annotations

import asyncio
import copy
import json
import logging
import math
import re
import os
import time
from pathlib import Path
from typing import Callable

from . import xair as X


def write_json(path: Path, data) -> None:
    """Atomic: write a temp file next to it, then rename over the old one.
    A crash or power cut mid-write leaves either the old or the new file, never half."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def read_json(path: Path):
    """None if missing. A corrupt file is moved aside (name.corrupt-<time>) and logged,
    so the next save cannot overwrite what was in it."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (ValueError, UnicodeDecodeError) as e:
        bad = path.with_name(f"{path.name}.corrupt-{int(time.time())}")
        try:
            path.rename(bad)
        except OSError:
            pass
        logging.getLogger(__name__).error("%s could not be read (%s) – moved to %s", path.name, e, bad.name)
        return None
from .drivers import make_driver
from .model import Source, FX_SENDS, FX_TYPES, FX_SPACE, HOME_KEYS, PROFILES, MAX_FAVS, clean_fav
from . import gesture
from . import spatial
from . import fxctl
from .testsound import TestSound
from . import localaudio
from .spatial import PRESETS, ALGOS
from .presets import all_presets, scn_text
from . import routing
from . import speakermodels as SM
from .mixerstate import MixerState

log = logging.getLogger("engine")

TICK_HZ = 30
LOCAL_START_MASTER_DB = -12.0   # master when this computer takes over: no sudden full level
STRIP_PARAMS = {"fader", "mute", "cue", "trim", "eq_low", "eq_mid", "eq_high", "filter",
                "fx1", "fx2", "fx3", "fx4"}
OWNABLE = {"trim", "eq_low", "eq_mid", "eq_high", "filter",
           "fx1", "fx2", "fx3", "fx4"}   # sent to the mixer only once owned
RE_CH = re.compile(r"^/ch/(\d\d)/mix/(fader|on)$")
RE_SOLO = re.compile(r"^/-stat/solosw/(\d\d)$")
RE_BUS = re.compile(r"^/bus/(\d{1,2})/mix/fader$")
RE_TAP = re.compile(r"^/ch/(\d\d)/mix/(\d\d)/tap$")
RE_FXSEND = re.compile(r"^/ch/(\d\d)/mix/(07|08|09|10)/level$")   # FX1-4 sends
RE_FXTYPE = re.compile(r"^/fx/(\d)/type$")
RE_LINK = re.compile(r"^/config/(chlink|buslink)/(\d+)-(\d+)$")

# EQ bands: 1 = low (shelf), 2 = mid (PEQ), 3 = high (shelf), 4 = DJ filter
EQ_LOW_HZ, EQ_MID_HZ, EQ_HIGH_HZ = 100.0, 1000.0, 8000.0
FILTER_LP_MIN_HZ, FILTER_HP_MAX_HZ = 150.0, 5000.0


def _loudest(vals: list) -> float | None:
    vals = [v for v in vals if v is not None]
    return max(vals) if vals else None


class Engine:
    def __init__(self, cfg: dict, scenes_path: Path):
        # [mixer] (new) or [xr18] (old name for the same table)
        xc = cfg.get("mixer", cfg.get("xr18", {}))
        self.profile = X.profile(xc.get("model", "xr18"))
        self.max_buses: int = self.profile["buses"]
        self.max_channels: int = self.profile["channels"]
        localaudio.CONFIG.update(cfg.get("local", {}))   # this computer as the mixer (ip "local")
        localaudio.CONFIG.setdefault("files_dir", str(scenes_path.parent / "local" / "loops"))   # decks' own files
        self.pre_local: dict | None = None   # the rig's layout (preset, speakers) before this computer took over
        self.xair = make_driver(self.profile, xc.get("ip", "192.168.1.1"),
                                int(xc.get("port", self.profile["port"])))
        bc = cfg.get("buses", {})
        self.sub_bus: int | None = bc.get("sub", 5) or None
        self.assign_lr: bool = bool(bc.get("assign_lr", False))
        # Speakers: [[speaker]] tables, or the old speakers = [1,2,3,4] (a square)
        if cfg.get("speaker"):
            self.speakers = [dict(name=str(sp.get("name", f"S{sp['bus']}")), bus=int(sp["bus"]),
                                  x=float(sp.get("x", 0)), y=float(sp.get("y", 0)))
                             for sp in cfg["speaker"]]
        else:
            buses = bc.get("speakers", [1, 2, 3, 4])
            self.speakers = [dict(name=n, bus=b, x=float(x), y=float(y))
                             for (n, _, x, y), b in zip(PRESETS["square"], buses)]
        pc = cfg.get("panning", {})
        self.pan = {"algo": pc.get("algo", "dbap"), "rolloff": float(pc.get("rolloff_db", 6.0)),
                    "blur": float(pc.get("blur", 0.2)),
                    "ev_stereo": pc.get("ev_stereo", "side"),
                    # phase guard (0 = off): how far one source may spread, see spatial.phase_guard
                    "guard_focus": float(pc.get("guard_focus", 1.0)),
                    "guard_speakers": int(pc.get("guard_speakers", 0)),
                    "guard_gap": float(pc.get("guard_gap_db", 0.0)),
                    "guard_max_send": float(pc.get("guard_max_send_db", 0.0)),
                    "guard_ev_rear": float(pc.get("guard_ev_rear_db", 0.0)),
                    # Adaptive: the guard tightens by itself where the source risk map is red
                    "guard_mode": "adaptive" if pc.get("guard_mode") == "adaptive" else "manual",
                    "guard_protect": float(pc.get("guard_protect", 0.5))}
        self.booth_bus: int | None = None
        self.booth_db: float = -6.0
        self.booth_hpf: float = 0.0
        self.presets = all_presets(scenes_path.parent / "local" / "presets.toml")
        # speaker models (profiles): built-in + local/speaker_models.json + presets.toml [models.*]
        self.models = SM.Library(scenes_path.parent / "local" / "speaker_models.json",
                                 SM.toml_models(scenes_path.parent / "local" / "presets.toml"))
        self.sub_model: str = ""                    # the sub's model id ("" = none: its EQ is left alone)
        self.turn: dict | None = None               # a turn test in progress (measures a speaker model)
        self.model_msg: dict | None = None          # the last save / import result, for the UI
        self.mixer_preset: str | None = None
        self.aux_routing: list | None = None         # AUX jack routing kept from a preset after the outputs were refitted
        self.mixer_configured: bool = False
        self._configuring = False
        self._foreign_muted: set = set()             # strips _clear_foreign muted: a source taking one over unmutes it
        self.layout_path = scenes_path.parent / "layout.json"
        # other apps' channels on this mixer (Invisible Wall): routed by us, never closed as strays
        self.guests_path = scenes_path.parent / "local" / "guest-channels.json"
        self._guests_mtime = None
        self.sub_trim: float = float(bc.get("sub_trim_db", 0.0))
        self.listen = {"x": 0.0, "y": -0.35}   # the audience's average listening point
        self.dj_inside: bool | None = None       # Setup asks: does the DJ stand inside the field (None = not answered)
        self.ab: dict | None = None              # a suggestion on trial: before / after, level-matched (compare_*)
        self.ab_trim: dict = {}                  # {bus: dB} on the speakers whose EQ is on trial, while B plays
        # phone arrival measurements: [{"at": {x, y}, "t": unix time, "spk": {bus: {ms, db, pol}}}]
        self.measured: list[dict] = []
        self.meas_log: list[dict] = []    # fixes and measurement runs, in order: the improvement trail
        self.measured_old: list[dict] = []    # points a newer run at the same spot replaced: the history
        fc = cfg.get("field", {})
        self.size_m = float(fc.get("size_m", 24.0))   # the field's diameter in metres (grid, distances)
        self.area = None        # the performance area [width, length] in metres; size_m = the longer side
        self.stage: dict | None = None                # {"kind": "stage"|"dj"|"performer", x, y, w, h (m)}
        self.test: dict | None = None            # speaker test: {"source": id, "bus": n}
        self.test_sound = TestSound()             # test noise / sweep from this computer (macOS)
        self.test_sound.local = lambda: (self.local.host if self.local else None)   # or straight into the local mix
        tc = cfg.get("test", {})
        try:
            cap = float(tc.get("max_db", self.TEST_MAX_DB))
        except (TypeError, ValueError):
            cap = self.TEST_MAX_DB
        self.test_max_db: float = min(self.TEST_MAX_DB, max(self.TEST_MIN_DB, cap))   # config can only lower it
        self.test_db: float = min(self.test_max_db, self.TEST_START_DB)
        self._test_off_t: float = -1e9
        self.controls: dict = {}                 # learned controller buttons: {"tap": [ch, note], "master": [...]}
        self._knob_pos: dict = {}                # last position of each learned knob
        self._knob_picked = False                # the master knob has caught the master level
        self._load_layout()
        outs = self.all_outputs()                    # smaller mixers (Ui12: 2 auxes): no buses that don't exist
        if self.sub_bus and self.sub_bus not in outs:
            self.sub_bus = None
        if self.booth_bus and self.booth_bus not in outs:
            self.booth_bus = None
        self.speakers = [sp for sp in self.speakers if sp["bus"] in outs] or self.speakers[:len(outs)]
        for k, sp in enumerate(self.speakers):
            if sp["bus"] not in outs:
                sp["bus"] = outs[k % len(outs)]
        self._layout_save_handle = None
        self.master: float = float(bc.get("master_db", 0.0))
        self.master_mute = False
        self.xfade: float = 0.5          # 0 = A, 1 = B
        self.xf_curve: str = "smooth"
        self.sources: list[Source] = []
        for i, s in enumerate(cfg.get("source", [])):
            src = Source(id=i, name=s["name"], channels=list(s["channels"]),
                         headamp=bool(s.get("headamp", False)))
            for k, v in s.items():
                if k not in ("name", "channels", "headamp"):
                    src.set(k, v)
            src.tick(0)
            self.sources.append(src)
        self.setup_path = scenes_path.parent / "inputs.json"
        self.fx_cfg: dict[int, dict] = {}           # FX slot -> {preset, amount, beats} set from entropymix
        self._load_inputs()
        self.bpm: float = 120.0                    # tempo clock for synced motion (beats since start)
        self.beats = 0.0
        self._taps: list[float] = []
        self.live_path = scenes_path.parent / "live.json"
        self.mstate = MixerState(self, scenes_path.parent / "local" / "mixer-backups")
        self.setup_done = False                  # the setup guide has been finished (or skipped)
        self.lan_url = ""                        # set by the web server: address for phones
        self.pin_on = False                      # set by the web server: the control connection needs a PIN
        self._live_saved = None
        self.favs: list = [clean_fav(f) for f in PROFILES["techno"]["favs"]]   # Moments on the deck rows
        self.profile_name = "techno"             # where the favourites came from; "custom" once edited
        self.gestures: list[dict] = []           # movements made by hand, kept to be played again
        self.last_gesture: dict | None = None    # the newest one, not kept yet
        self.show = False                        # the show lock: see set_show
        self._load_live()
        self.scenes_path = scenes_path
        self.scenes: dict[str, dict] = self._load_scenes()
        self._sent: dict[str, float] = {}
        self._was_connected = False
        self.fx_types: dict[int, int] = {}          # FX slot -> effect type, as the mixer answered
        self._fx_sent: dict[int, int] = {}          # FX slot -> delay ms last sent (tempo follow)
        self.src_dirty: set[int] = set()            # sources changed since the last broadcast
        self.src_seq = 0
        self.listeners: list[Callable[[int | None, str, object], None]] = []
        self.point_focus_db = float(cfg.get("panning", {}).get("point_focus_db", 12.0))
        law = str(cfg.get("panning", {}).get("main_pan_law", "power"))
        self.main_pan_law = law if law in X.PAN_LAWS else "power"
        self.meter_vals: list[float] = []
        self._refresh_acc, self._refresh_i = 0.0, 0
        self.motion_seq = 0
        self.tap_pre: set = set()
        self.searching_until = 0.0
        self.linked: set = set()        # e.g. "chlink 15-16" while the mixer has them linked
        self._repairs = 0
        self.meter_seq = 0
        self.version = 0  # grows with every global change (the UI gets the whole state again)
        # tempo clock for synced motion: beats since start, BPM from tap tempo or the UI
        # MIDI controllers (ddj.py): state for the UI, learnable buttons, learn mode
        self.ctl: dict = {"ddj": None, "mixxx": None}
        self.deck_bpm: list = []                 # per deck from Mixxx (mixxx.py); None = not known
        self._src_beats: dict = {}               # source id -> its own beat clock (its deck's tempo)
        self._one: dict[int, dict] = {}          # source id -> {"at", "bpm", "src"}: where its bars begin, if known
        self.waiting: dict[int, dict] = {}       # source id -> a gesture waiting for the next bar
        self._last_ok: dict[int, tuple] = {}     # source id -> its place while the mixer last answered
        self._cut = False                        # the mixer has gone quiet: our places may not reach it
        self.deck_play: list = []
        self._mixxx_tempo: tuple = ([], [])         # Mixxx's last BPM / playing per deck (mixed with samples)
        self.tempo_src = "tap"                   # "mixxx" while Mixxx gives a tempo: Tap is then hidden
        self.tempo_from = "mixxx"                # who gives the decks' tempos: "mixxx", or "loops" (this computer's files)
        self.ddj = None                          # ddj.DDJ when a DDJ-SB is configured
        self.learning: str | None = None
        # Low latency: changes go out right away (batched, at most ~60 Hz)
        self._dirty: set[int] = set()
        self._flush_at = 0.0
        self._flush_scheduled = False

    # ------------------------------------------------------------- tulot
    MAX_SOURCES = 8

    def _load_inputs(self):
        """inputs.json (edited in the browser's Setup) wins over the sources in config.toml."""
        try:
            data = read_json(self.setup_path)
            if data is None:
                return
            new = []
            for d in data["sources"][: self.MAX_SOURCES + self.MAX_FX]:
                kind = "fx" if d.get("kind") == "fx" else "in"
                chs = [int(c) for c in d["channels"]][:1 if kind == "fx" else 2]
                hi = self.MAX_FX if kind == "fx" else self.max_channels
                if not chs or not all(1 <= c <= hi for c in chs):
                    continue
                if kind == "fx" and not self.has_fx:
                    continue
                usb = kind == "in" and bool(d.get("usb", False))
                src = Source(id=len(new), name=str(d["name"])[:16], channels=chs, kind=kind, usb=usb,
                             headamp=kind == "in" and not usb
                             and all(c <= self.profile["headamps"] for c in chs)
                             and bool(d.get("headamp", True)))
                src.from_mixer = kind == "in" and bool(d.get("from_mixer", False))
                src.tick(0)
                new.append(src)
            if new:
                self.sources = new
                log.info("Inputs loaded from %s", self.setup_path.name)
            for k, c in (data.get("fx") or {}).items():
                c = self._clean_fx_cfg(c)
                if c and 1 <= int(k) <= self.MAX_FX:
                    self.fx_cfg[int(k)] = c
        except (FileNotFoundError, KeyError, ValueError, TypeError):
            pass

    def _save_inputs(self):
        write_json(self.setup_path,
                   {"sources": [{"name": s.name, "channels": s.channels, "headamp": s.headamp,
                                 **({"kind": "fx"} if s.kind == "fx" else {}),
                                 **({"usb": True} if s.usb else {}),
                                 **({"from_mixer": True} if s.from_mixer else {})}
                                for s in self.sources],
                    **({"fx": {str(k): c for k, c in sorted(self.fx_cfg.items())}} if self.fx_cfg else {})})

    # The mixer's channel names and colours follow EntropyMix (EntropyMix leads).
    # X Air / X32 colours: 1 red, 2 green, 3 yellow, 4 blue, 5 magenta, 6 cyan, 7 white
    CH_COLORS = [1, 4, 2, 5, 3, 6, 7, 5]   # in the UI palette's order (Red Blue Lime Violet Sand Aqua Chalk Orchid)

    @staticmethod
    def addr(s: Source, ch: int) -> str:
        """OSC prefix of one of the source's strips: an input channel or an FX return."""
        return f"/rtn/{ch}" if s.kind == "fx" else f"/ch/{ch:02d}"

    @property
    def can_fx(self) -> bool:
        return self.profile["name"] == "XR18" and not self.local

    @property
    def mixer_name(self) -> str:
        """What plays, for the log: "This computer", "Demo mixer" or the mixer's model."""
        if self.local:
            return "This computer"
        return "Demo mixer" if getattr(self.xair, "demo", None) else self.profile["name"]

    @property
    def has_fx(self) -> bool:
        """FX slots to use: the XR18's, or this computer's own reverb / delay (localaudio)."""
        return self.profile["name"] == "XR18" and (not self.local or not self.local.host.ui().get("fx_missing"))

    @property
    def local(self):
        """LocalMixer while this computer plays the sound itself (Mixer: This computer), else None."""
        return getattr(self.xair, "local", None)

    def _use_local_preset(self):
        """This computer took over: its own speaker layout (stereo, or 4 outputs on a bigger sound
        device), unless one of its layouts is already in use. The rig's layout is kept to put back."""
        p = self.presets.get(self.mixer_preset or "") or {}
        if p.get("computer"):
            return False
        self.pre_local = {"preset": self.mixer_preset, "speakers": copy.deepcopy(self.speakers),
                          "sub": self.sub_bus or 0, "assign_lr": self.assign_lr, "booth": self.booth_bus or 0,
                          "aux_routing": self.aux_routing, "master": self.master,
                          "area": self.area, "size_m": self.size_m}
        self.apply_mixer_preset(self.local_layout_for() or "computer_stereo")
        self.master = min(self.master, LOCAL_START_MASTER_DB)   # laptop/hi-fi speakers: never start loud
        self._send_master()
        return True

    def local_layout_for(self, out: str | None = None) -> str | None:
        """The layout that fits this computer's sound output, by its name: headphones,
        the laptop's own speakers, or None (any other stereo output)."""
        if out is None:
            loc = getattr(self.xair, "local", None)
            out = loc.host.ui().get("out", "") if loc else ""
        n = (out or "").lower()
        if re.search(r"headphone|airpods|buds|beats|kuuloke|bluetooth", n):
            return "computer_headphones" if "computer_headphones" in self.presets else None
        if re.search(r"macbook|built-in|internal speaker", n):
            return "computer_laptop" if "computer_laptop" in self.presets else None
        return None

    def _restore_rig_layout(self):
        """A mixer again after this computer: the rig's own preset and speakers, as they stood
        (where they were dragged on the map, names, trims, models)."""
        r, self.pre_local = self.pre_local, None
        if not isinstance(r, dict):
            return
        if r.get("preset") in self.presets:
            self.apply_mixer_preset(r["preset"])
        else:
            self.mixer_preset = r.get("preset")
        if r.get("speakers"):
            self.speakers = copy.deepcopy(r["speakers"])
        self.sub_bus = int(r.get("sub") or 0) or None
        self.assign_lr = bool(r.get("assign_lr"))
        self.booth_bus = int(r.get("booth") or 0) or None
        aux = r.get("aux_routing")
        self.aux_routing = [(str(k), int(n)) for k, n in aux] if isinstance(aux, list) else None
        if r.get("size_m"):
            self.area, self.size_m = r.get("area"), float(r["size_m"])
        if isinstance(r.get("master"), (int, float)):
            self.master = min(10.0, max(-90.0, float(r["master"])))
        self._sent.clear()
        self._send_master()
        self._layout_changed()

    def inputs(self) -> list[Source]:
        return [s for s in self.sources if s.kind == "in"]

    def _send_identity(self, s: Source):
        if s.from_mixer:                            # the mixer's own names and colours stay
            return
        col = self.CH_COLORS[s.id % len(self.CH_COLORS)]
        stereo = len(s.channels) == 2
        for k, ch in enumerate(s.channels):
            name = s.name if not stereo else f"{s.name[:10]} {'LR'[k]}"
            self.xair.send(f"{self.addr(s, ch)}/config/name", name[:12])
            self.xair.send(f"{self.addr(s, ch)}/config/color", col)

    def _inputs_changed(self):
        for i, s in enumerate(self.sources):
            s.id = i
        for d in (self.waiting, self._one, self._last_ok, self._src_beats):   # these go by number: other sounds now
            d.clear()
        for s in self.sources:
            self._send_identity(s)
        if self.mixer_configured and self.xair.connected:
            self._clear_foreign()                    # a channel no source uses any more is closed
        self._save_inputs()
        self.version += 1
        self._notify(None, "sources", None, "ui")

    def used_channels(self, skip: Source | None = None) -> set[int]:
        return {c for s in self.inputs() if s is not skip for c in s.channels}

    def _silence_channels(self, chans, kind: str = "in"):
        """Sends of removed or changed channels to the speakers and the sub go to zero."""
        buses = list(self.speaker_buses) + [b for b in (self.sub_bus, self.booth_bus) if b]
        for ch in chans:
            for bus in buses:
                if bus > self.max_buses:
                    continue
                addr = f"{self.addr(Source(0, '', [], kind=kind), ch)}/mix/{bus:02d}/level"
                self.xair.send(addr, 0.0)
                self._sent.pop(addr, None)

    MAX_FX = 4

    @property
    def max_fx(self) -> int:
        """FX slots on this mixer: the ones that answered /fx/N/type, until then MAX_FX."""
        return min(self.MAX_FX, max(self.fx_types)) if self.fx_types else self.MAX_FX

    def fx_name(self, slot: int) -> str:
        t = self.fx_types.get(slot)
        return FX_TYPES[t] if t is not None and 0 <= t < len(FX_TYPES) else ""

    def _read_fx(self):
        """Ask the mixer what sits in each FX slot (and so how many slots it has)."""
        if self.has_fx:
            for k in range(1, self.MAX_FX + 1):
                self.xair.send(f"/fx/{k}/type")

    def free_fx_slots(self) -> list[int]:
        """Free FX slots, the ones holding a reverb or delay first, each group in number order."""
        used = {s.channels[0] for s in self.sources if s.kind == "fx"}
        free = [k for k in range(1, self.max_fx + 1) if k not in used]
        return sorted(free, key=lambda k: (self.fx_types.get(k, 0) not in FX_SPACE, k))

    # ---- the effect in a slot, played from entropymix (no X-Air Edit needed)
    @staticmethod
    def _clean_fx_cfg(c) -> dict | None:
        try:
            pre = str(c.get("preset", ""))
            beats = float(c.get("beats", 0) or 0)
            return {"preset": pre if pre in fxctl.PRESETS else "",
                    "amount": min(1.0, max(0.0, float(c.get("amount", 0.5)))),
                    "beats": beats if beats in fxctl.BEATS else 0.0}
        except (AttributeError, TypeError, ValueError):
            return None

    def _fx_send_pars(self, slot: int, pars: dict):
        for n, v in pars.items():
            self.xair.send(f"/fx/{slot}/par/{n:02d}", v if isinstance(v, int) else float(round(v, 4)))

    def _fx_preset_of(self, slot: int) -> dict | None:
        """The preset's ranges, while the slot still holds the preset's type."""
        c = self.fx_cfg.get(slot) or {}
        p = fxctl.PRESETS.get(c.get("preset", ""))
        return p if p and self.fx_types.get(slot) == p["type"] else None

    def set_fx_preset(self, slot: int, key: str):
        """Put a preset into an FX slot: the effect type, then its settings. The mixer loads
        the type's defaults when the type changes, so the settings follow a moment later."""
        slot = int(slot)
        if not self.has_fx or key not in fxctl.PRESETS or not 1 <= slot <= self.max_fx or not self.xair.connected:
            return                                   # offline it couldn't tell later what the slot really holds
        old = self.fx_cfg.get(slot) or {}
        p = fxctl.PRESETS[key]
        beats = (old.get("beats") or p.get("beats", 0.0)) if p["type"] == fxctl.DLY else 0.0
        c = {"preset": key, "amount": old.get("amount", 0.5), "beats": beats}
        self.fx_cfg[slot] = c
        ftype, pars = fxctl.preset_pars(key, c["amount"], self.bpm, beats)
        changed = self.fx_types.get(slot) != ftype
        self.fx_types[slot] = ftype
        self._fx_sent.pop(slot, None)
        if changed:
            self.xair.send(f"/fx/{slot}/type", ftype)
        try:
            asyncio.get_running_loop().call_later(0.3 if changed else 0.0, self._fx_send_pars, slot, pars)
        except RuntimeError:                         # no loop (tests): straight away
            self._fx_send_pars(slot, pars)
        self._save_inputs()
        self.version += 1

    def set_fx_amount(self, slot: int, amount: float):
        """Amount: a reverb's length and size, a delay's feedback."""
        slot = int(slot)
        ftype = self.fx_types.get(slot)
        if not self.has_fx or not fxctl.controllable(ftype):
            return
        c = self.fx_cfg.setdefault(slot, {"preset": "", "amount": 0.5, "beats": 0.0})
        c["amount"] = min(1.0, max(0.0, float(amount)))
        if self.xair.connected:
            self._fx_send_pars(slot, fxctl.amount_pars(ftype, c["amount"], self._fx_preset_of(slot)))
        self._save_inputs()
        self.version += 1

    def set_fx_beats(self, slot: int, beats: float):
        """Delay time in beats, following the tempo (0 = as set on the mixer)."""
        slot, beats = int(slot), float(beats)
        if not self.has_fx or self.fx_types.get(slot) != fxctl.DLY or (beats and beats not in fxctl.BEATS):
            return
        c = self.fx_cfg.setdefault(slot, {"preset": "", "amount": 0.5, "beats": 0.0})
        c["beats"] = beats
        self._fx_sent.pop(slot, None)
        self._fx_follow_tempo()
        self._save_inputs()
        self.version += 1

    def _fx_follow_tempo(self):
        """Delays with a time in beats move with the tempo (sent only when the ms change)."""
        if not self.xair.connected:
            return
        for slot, c in self.fx_cfg.items():
            if c.get("beats") and self.fx_types.get(slot) == fxctl.DLY:
                ms = fxctl.delay_ms(self.bpm, c["beats"])
                if self._fx_sent.get(slot) != ms:
                    self._fx_sent[slot] = ms
                    self._fx_send_pars(slot, fxctl.time_pars(fxctl.DLY, self.bpm, c["beats"]))

    def _fx_reassert(self, slot: int):
        """After (re)connecting: entropymix's Amount and Time go back to the slot, if it still
        holds an effect they fit. A type changed in X-Air Edit is left as it is."""
        c, ftype = self.fx_cfg.get(slot), self.fx_types.get(slot)
        if not c or not fxctl.controllable(ftype):
            return
        p = fxctl.PRESETS.get(c.get("preset", ""))
        if p and p["type"] != ftype:
            return
        self._fx_send_pars(slot, fxctl.amount_pars(ftype, c["amount"], p))
        self._fx_sent.pop(slot, None)
        self._fx_follow_tempo()

    def add_fx(self):
        """An FX return (XR18 /rtn/1-4) as a source of its own: it can be placed and moved
        like any input – a reverb in the far corner, a delay that orbits. Inputs feed it with
        their FX sends (fx1-fx4). It takes the next free slot, preferring one the mixer says
        holds a reverb or delay (not an EQ), and is named after the slot: FX 2 = /rtn/2."""
        if not self.has_fx:
            return
        free = self.free_fx_slots()
        if not free:
            return
        slot = free[0]
        src = Source(id=len(self.sources), name=f"FX {slot}", channels=[slot], kind="fx",
                     fader=0.0, x=0.0, y=-0.6)
        src.tick(0)
        self.sources.append(src)
        if self.xair.connected:
            self._setup_source(src)
            self._send_strip(src, "fader")
            self._send_strip(src, "mute")
        self._inputs_changed()

    def set_fx_slot(self, idx: int, slot: int):
        """Point an FX return source at another of the XR18's FX slots (1-4), e.g. when the
        delay sits in FX 2 and FX 1 holds an EQ. The inputs' send levels move with it, so
        each input's send knob for this return keeps its value."""
        s, slot = self.source(idx), int(slot)
        if not s or s.kind != "fx" or not 1 <= slot <= self.max_fx or s.channels == [slot]:
            return
        if any(o.kind == "fx" and o.channels == [slot] for o in self.sources):
            return                                   # that slot is already on the field
        old = s.channels[0]
        a, b = FX_SENDS[old - 1], FX_SENDS[slot - 1]
        for i in self.inputs():
            va, vb = getattr(i, a), getattr(i, b)
            setattr(i, a, vb); setattr(i, b, va)
            oa, ob = a in i.owned, b in i.owned
            i.owned.discard(a); i.owned.discard(b)
            if ob: i.owned.add(a)
            if oa: i.owned.add(b)
        s.channels = [slot]
        if re.fullmatch(r"FX \d", s.name):          # the default name follows the slot
            s.name = f"FX {slot}"
        if self.xair.connected:
            self.xair.send(f"/rtn/{old}/mix/on", 0)  # the old return goes quiet
            self._setup_source(s)
            self._send_strip(s, "fader"); self._send_strip(s, "mute")
            self._kick(s)
            for i in self.inputs():
                for param in (a, b):
                    self._send_strip(i, param, force=True)
        self._inputs_changed()

    def set_usb(self, idx: int, on: bool):
        """Feed an input from the XR18's USB returns (same numbers as its channels, e.g.
        Mixxx deck outputs on USB 1-8) instead of its analog input."""
        s = self.source(idx)
        if not s or s.kind != "in" or not self.can_fx or bool(on) == s.usb:
            return
        s.usb = bool(on)
        s.headamp = not s.usb and all(c <= self.profile["headamps"] for c in s.channels)
        self._send_usb(s, force=True)
        self._inputs_changed()

    def _send_usb(self, s: Source, force: bool = False):
        if s.kind != "in" or not self.can_fx or not (s.usb or force):
            return
        for ch in s.channels:
            if s.usb:
                self.xair.send(f"/ch/{ch:02d}/config/rtnsrc", ch - 1)    # 0-17 = USB 1-18
            self.xair.send(f"/ch/{ch:02d}/preamp/rtnsw", int(s.usb))

    def add_source(self, stereo: bool = True):
        if len(self.inputs()) >= self.MAX_SOURCES:
            return
        used = self.used_channels()
        chans = None
        if stereo:
            for a in range(1, self.max_channels, 2):
                if a not in used and a + 1 not in used:
                    chans = [a, a + 1]
                    break
        if chans is None:
            free = [c for c in range(1, self.max_channels + 1) if c not in used]
            if not free:
                return
            chans = [free[0]]
        src = Source(id=len(self.sources), name=f"Input {len(self.sources) + 1}", channels=chans,
                     headamp=all(c <= self.profile["headamps"] for c in chans))
        src.tick(0)
        self.sources.append(src)
        if self.xair.connected:
            self._setup_source(src)
        self._inputs_changed()

    INPUT_KINDS = ("mixxx", "line")

    def inputs_preset(self, kind: str, n: int):
        """Setup guide: n stereo inputs on channels 1-2, 3-4 … in one go. "mixxx" = fed from
        the USB returns with the same numbers (Mixxx Deck N → USB 2N-1/2N), named Deck N;
        "line" = the analog inputs. An input already on those channels keeps its position
        and settings. FX returns stay as they are, after the inputs."""
        if kind not in self.INPUT_KINDS:
            return
        usb = kind == "mixxx" and self.can_fx
        n = max(1, min(int(n), self.MAX_SOURCES, self.max_channels // 2))
        old = {tuple(s.channels): s for s in self.inputs()}
        keep = []
        for k in range(n):
            chans = [2 * k + 1, 2 * k + 2]
            s = old.pop(tuple(chans), None) or Source(id=k, name="", channels=chans)
            s.name = f"Deck {k + 1}" if kind == "mixxx" else (s.name or f"Input {k + 1}")
            if usb != s.usb and self.xair.connected and not usb:
                for ch in s.channels:
                    self.xair.send(f"/ch/{ch:02d}/preamp/rtnsw", 0)
            s.usb = usb
            s.headamp = not usb and all(c <= self.profile["headamps"] for c in chans)
            s.tick(0)
            keep.append(s)
        for s in old.values():                      # inputs no longer used go quiet
            self._silence_channels(s.channels)
            if s.usb and self.xair.connected:
                for ch in s.channels:
                    self.xair.send(f"/ch/{ch:02d}/preamp/rtnsw", 0)
        self.sources = keep + [s for s in self.sources if s.kind == "fx"]
        if self.xair.connected:
            for s in keep:
                self._setup_source(s)
        self._inputs_changed()

    def set_setup_done(self, done: bool = True):
        self.setup_done = bool(done)
        self._maybe_save_live()
        self._notify(None, "setup_done", self.setup_done, "ui")

    def remove_source(self, idx: int):
        if 0 <= idx < len(self.sources) and (self.sources[idx].kind == "fx" or len(self.inputs()) > 1):
            s = self.sources.pop(idx)
            self._silence_channels(s.channels, s.kind)
            self._inputs_changed()

    def edit_source(self, idx: int, name: str | None = None, channels: list | None = None):
        s = self.source(idx)
        if not s:
            return
        if name is not None and str(name).strip():
            if str(name).strip()[:16] != s.name:
                s.from_mixer = False                # renamed here: entropymix names the channel again
            s.name = str(name).strip()[:16]
        if channels is not None and s.kind == "in":
            chs = [int(c) for c in channels][:2]
            ok = (1 <= len(chs) <= 2 and all(1 <= c <= self.max_channels for c in chs)
                  and len(set(chs)) == len(chs) and not (set(chs) & self.used_channels(skip=s)))
            if ok and chs != s.channels:
                self._silence_channels(s.channels)
                if s.usb and self.xair.connected:       # the old channels go back to their own inputs
                    for ch in s.channels:
                        self.xair.send(f"/ch/{ch:02d}/preamp/rtnsw", 0)
                s.channels = chs
                s.headamp = not s.usb and all(c <= self.profile["headamps"] for c in chs)
                s.tick(0)
                if self.xair.connected:
                    self._setup_source(s)
        self._inputs_changed()

    @property
    def speaker_buses(self) -> list[int]:
        return [sp["bus"] for sp in self.speakers]

    # ------------------------------------------------------------- kaiuttimet
    def _load_layout(self):
        """layout.json (the layout edited in the browser) wins over config.toml."""
        try:
            data = read_json(self.layout_path)
            if data is None:
                return
            sp_list = [dict(sp, name=str(sp["name"]), bus=int(sp["bus"]), x=float(sp["x"]),
                            y=float(sp["y"])) for sp in data["speakers"]]
            for sp in sp_list:                          # a model id that was renamed (EV Everse 8 → 12)
                if sp.get("model") in SM.LEGACY:
                    sp["model"] = SM.LEGACY[sp["model"]]
            self.speakers = [sp for sp in sp_list if sp["bus"] in self.all_outputs()] or self.speakers
            self.pan.update({k: v for k, v in data.get("pan", {}).items() if k in self.pan})
            if "sub" in data:
                self.sub_bus = int(data["sub"]) or None
            self.assign_lr = bool(data.get("assign_lr", self.assign_lr))
            self.booth_bus = int(data.get("booth", 0)) or None
            self.booth_db = float(data.get("booth_db", self.booth_db))
            self.booth_hpf = float(data.get("booth_hpf", 0))
            self.mixer_preset = data.get("mixer_preset")
            aux = data.get("aux_routing")
            self.aux_routing = [(str(k), int(n)) for k, n in aux] if isinstance(aux, list) else None
            self.mixer_configured = bool(data.get("mixer_configured", False))
            self.pre_local = data.get("pre_local") if isinstance(data.get("pre_local"), dict) else None
            if data.get("local_source") in localaudio.INPUTS:
                localaudio.CONFIG["source"] = data["local_source"]
            if isinstance(data.get("local_output"), str):
                localaudio.CONFIG["output"] = data["local_output"]
            for k, c in (("local_live_input", "live_input"), ("local_mixxx_input", "input")):
                if isinstance(data.get(k), str):
                    localaudio.CONFIG[c] = data[k]
            if "mixer_ip" in data:                      # the mixer picked in Setup wins over config.toml
                self.xair.select(str(data["mixer_ip"]) or None)
            self.sub_trim = float(data.get("sub_trim", self.sub_trim))
            self.sub_model = str(data.get("sub_model", "") or "")
            self.sub_model = SM.LEGACY.get(self.sub_model, self.sub_model)
            self.measured = [m for m in data.get("measured", []) if isinstance(m, dict) and "at" in m]
            self.meas_log = [e for e in data.get("meas_log", []) if isinstance(e, dict) and "kind" in e][-self.MAX_LOG:]
            self.measured_old = [m for m in data.get("measured_old", []) if isinstance(m, dict) and "at" in m][-self.MAX_OLD:]
            if "listen" in data:
                self.listen = {"x": float(data["listen"]["x"]), "y": float(data["listen"]["y"])}
            self.size_m = float(data.get("size_m", self.size_m))
            a = data.get("area")
            self.area = [float(a[0]), float(a[1])] if isinstance(a, list) and len(a) == 2 else None
            self.controls = {k: [int(v[0]), int(v[1])] for k, v in data.get("controls", {}).items()
                             if k in self.LEARNABLE}
            if data.get("dj_inside") is not None:
                self.dj_inside = bool(data["dj_inside"])
            st = data.get("stage")
            self.stage = {"kind": str(st["kind"]), "x": float(st["x"]), "y": float(st["y"]),
                          "w": float(st["w"]), "h": float(st["h"])} if st else None
            log.info("Speaker layout loaded from %s", self.layout_path.name)
        except (FileNotFoundError, KeyError, ValueError, TypeError):
            pass

    def _layout_changed(self, save: bool = True):
        mm = self.main_mode
        if mm != getattr(self, "_main_mode_prev", mm):
            self.mixer_configured = False            # the tap points change: Configure again
            for s in self.sources:
                for ch in s.channels:
                    self._sent.pop(f"{self.addr(s, ch)}/mix/fader", None)
                    self._sent.pop(f"{self.addr(s, ch)}/mix/pan", None)
                if not mm:                           # back to normal: real faders, pan to the centre
                    self._send_strip(s, "fader")
                    for ch in s.channels:
                        self.xair.send(f"{self.addr(s, ch)}/mix/pan", 0.5)
                        self.xair.send(f"{self.addr(s, ch)}/mix/lr", int(self.assign_lr and s.kind == "in"))
                        if s.kind == "fx":
                            self.xair.send(f"{self.addr(s, ch)}/mix/fader", 0.75)
        self._main_mode_prev = mm
        self.version += 1
        self._notify(None, "layout", None, "ui")
        if save:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:                     # no loop (tests, start-up): save right away
                self._save_layout()
                return
            if self._layout_save_handle:
                self._layout_save_handle.cancel()
            self._layout_save_handle = loop.call_later(1.0, self._save_layout)

    def _save_layout(self):
        write_json(self.layout_path, self._layout_data())

    def _layout_data(self) -> dict:
        return ({"speakers": self.speakers, "pan": self.pan, "sub": self.sub_bus or 0,
             "booth": self.booth_bus or 0, "booth_db": self.booth_db, "booth_hpf": self.booth_hpf,
             "assign_lr": self.assign_lr, "mixer_preset": self.mixer_preset, "aux_routing": self.aux_routing,
             "mixer_configured": self.mixer_configured, "sub_trim": self.sub_trim, "sub_model": self.sub_model,
             "listen": self.listen, "size_m": self.size_m, "area": self.area, "stage": self.stage, "dj_inside": self.dj_inside,
             "measured": self.measured, "meas_log": self.meas_log, "measured_old": self.measured_old,
             "controls": self.controls, "pre_local": self.pre_local,
             "local_source": self.local.host.source if self.local else localaudio.CONFIG.get("source", "auto"),
             "local_output": self.local.host.cfg.get("output", "") if self.local else localaudio.CONFIG.get("output", ""),
             "local_live_input": (self.local.host.cfg if self.local else localaudio.CONFIG).get("live_input", "") or "",
             "local_mixxx_input": (self.local.host.cfg if self.local else localaudio.CONFIG).get("input", "") or "",
             "mixer_ip": "" if getattr(self.xair, "auto", True) else (getattr(self.xair, "ip", "") or "")})

    # ------------------------------------------------------------- setup file
    SETUP_VERSION = 1

    def export_setup(self) -> dict:
        """Everything that makes a rig: speakers, mixer preset, inputs (USB, FX returns),
        source settings, master/crossfader/tempo, learned buttons and scenes. Not the
        mixer's address, which belongs to the venue's network."""
        lay = self._layout_data()
        lay.pop("mixer_ip", None)
        lay["mixer_configured"] = False
        return {"entropymix_setup": self.SETUP_VERSION, "mixer": self.profile["name"],
                "layout": lay,
                "inputs": {"sources": [{"name": s.name, "channels": s.channels, "headamp": s.headamp,
                                        **({"kind": "fx"} if s.kind == "fx" else {}),
                                        **({"usb": True} if s.usb else {}),
                                        **({"from_mixer": True} if s.from_mixer else {})} for s in self.sources]},
                "live": self._live_data(), "scenes": self.scenes}

    def import_setup(self, data: dict, configure: bool = True) -> bool:
        """Load a setup file (export_setup). The old sources' sends are silenced first;
        then, if the mixer is connected, it is configured for the new rig at once."""
        if not isinstance(data, dict) or "entropymix_setup" not in data:
            log.warning("Not an EntropyMix setup file")
            return False
        for s in self.sources:                       # nothing of the old rig keeps playing
            self._silence_channels(s.channels, s.kind)
        lay = dict(data.get("layout") or {})
        lay.pop("mixer_ip", None)                    # keep talking to the mixer we have now
        lay.setdefault("speakers", self.speakers)
        write_json(self.layout_path, lay)
        if data.get("inputs"):
            write_json(self.setup_path, data["inputs"])
        if data.get("live"):
            write_json(self.live_path, data["live"])
        if isinstance(data.get("scenes"), dict):
            self.scenes.update(data["scenes"])
            write_json(self.scenes_path, self.scenes)
        self._load_layout()
        outs = self.all_outputs()
        if self.sub_bus and self.sub_bus not in outs:
            self.sub_bus = None
        if self.booth_bus and self.booth_bus not in outs:
            self.booth_bus = None
        self._load_inputs()
        self._load_live()
        self.mixer_configured = False
        self._sent.clear()
        for s in self.sources:
            s.tick(0)
        self._inputs_changed()
        self._layout_changed()
        if self.xair.connected:
            if configure and (self.profile["name"] == "XR18" or hasattr(self.xair, "configure")):
                self.configure_mixer()
            else:
                self.resend_all()
        log.info("Setup imported: %d speakers, %d sources", len(self.speakers), len(self.sources))
        self._notify(None, "scenes", list(self.scenes), "ui")
        return True

    def free_buses(self) -> list[int]:
        used = set(self.speaker_buses) | {b for b in (self.sub_bus, self.booth_bus) if b}
        return [b for b in self.all_outputs() if b not in used]

    def bus_addr(self, n: int) -> str:
        return self.profile["bus"].format(n=n)

    # Main L/R as speakers (XR18): the channel fader + pan drive the L/R pair,
    # the aux sends are pre-fader and the source's fader lives inside this program.
    @property
    def main_mode(self) -> bool:
        return any(sp["bus"] in (X.MAIN_L, X.MAIN_R) for sp in self.speakers)

    def all_outputs(self) -> list[int]:
        outs = list(range(1, self.max_buses + 1))
        if self.profile.get("main_pair"):
            outs += [X.MAIN_L, X.MAIN_R]
        return outs

    def _silence_bus(self, bus: int):
        """When a speaker is removed or moves to another bus, the old bus's sends go to zero."""
        for s in self.sources:
            for ch in s.channels:
                addr = f"{self.addr(s, ch)}/mix/{bus:02d}/level"
                self.xair.send(addr, 0.0)
                self._sent.pop(addr, None)

    def move_speaker(self, idx: int, x: float, y: float):
        if 0 <= idx < len(self.speakers):
            sp = self.speakers[idx]
            sp["x"], sp["y"] = round(spatial.clamp(float(x)), 3), round(spatial.clamp(float(y)), 3)
            self._layout_changed()

    BEAMS = (0, 60, 80, 90, 100, 120)   # horizontal coverage in degrees; 0 = omni (sub)

    def edit_speaker(self, idx: int, name: str | None = None, bus: int | None = None,
                     ev: bool | None = None, aim=None, beam=None):
        if not 0 <= idx < len(self.speakers):
            return
        sp = self.speakers[idx]
        if aim is not None:              # degrees in field coordinates (0 = right, 90 = up); "auto" = at the centre
            if aim == "auto":
                sp.pop("aim", None)
            else:
                sp["aim"] = round(float(aim) % 360, 1)
        if beam is not None and 0 <= int(beam) <= 180:   # the chips offer BEAMS; a model can have any
            sp["beam"] = int(beam)
        if ev is not None:
            sp["ev"] = bool(ev)
        if name is not None:
            sp["name"] = str(name)[:8] or sp["name"]
        if bus is not None and int(bus) != sp["bus"] and int(bus) in self.free_buses():
            self._silence_bus(sp["bus"])
            sp["bus"] = int(bus)
            self._send_master()
        self._layout_changed()

    BUS_KEYS = ("bus", "trim", "eq", "hpf", "room_eq", "model", "model_auto")   # what belongs to the cable, not the place

    def reroute_speakers(self, buses: list):
        """Fix the routing to match the room: speaker i (a place and a name on the map) gets
        output buses[i]. buses must be the speakers' own outputs in a new order. Trim and EQ go
        with the output (they belong to the speaker at the end of that cable)."""
        try:
            buses = [int(b) for b in buses]
        except (TypeError, ValueError):
            return
        if sorted(buses) != sorted(sp["bus"] for sp in self.speakers):
            return
        by_bus = {sp["bus"]: {k: sp[k] for k in self.BUS_KEYS if k in sp} for sp in self.speakers}
        for sp, b in zip(self.speakers, buses):
            for k in self.BUS_KEYS:
                sp.pop(k, None)
            sp.update(copy.deepcopy(by_bus[b]))
        self._send_master()
        self._kick(*self.sources)
        self._layout_changed()

    def add_speaker(self, x: float = 0.0, y: float = 0.0):
        free = self.free_buses()
        if not free:
            return
        b = free[0]
        self.speakers.append(dict(name=f"S{b}", bus=b, x=float(x), y=float(y)))
        self._send_master()
        self._layout_changed()

    def remove_speaker(self, idx: int):
        if 0 <= idx < len(self.speakers) and len(self.speakers) > 1:
            self._silence_bus(self.speakers.pop(idx)["bus"])
            self._layout_changed()

    def apply_preset(self, name: str, buses: list[int] | None = None):
        """A ready-made layout. Buses are handed out in order from the free ones (the sub's and
        booth's buses are skipped), or from the given list."""
        preset = PRESETS.get(name)
        if not preset:
            return
        allowed = buses or [b for b in self.all_outputs() if b not in (self.sub_bus, self.booth_bus)
                            and not (self.assign_lr and b in routing.MAIN)]
        if len(preset) > len(allowed):
            log.warning("Layout %s has %d speakers but only %d buses are free (sub on AUX %s). "
                        "The last ones are left out.", name, len(preset), len(allowed), self.sub_bus)
        new = [dict(name=n, bus=b, x=float(x), y=float(y))
               for (n, _, x, y), b in zip(preset, allowed)]
        for old in set(self.speaker_buses) - {sp["bus"] for sp in new}:
            self._silence_bus(old)
        self.speakers = new
        self._sent.clear()
        self._send_master()
        self._layout_changed()

    # ------------------------------------------------------------- speaker models
    def _apply_model(self, sp: dict, m: dict, beam: bool = True):
        """A model's output settings on one speaker: the high-pass (the one for use with a sub
        when a sub is in use), a low-pass for a sub model, EQ bands and, when picked, the beam.
        Trim and the room correction stay: they belong to the place and the measurements."""
        hpf = m["hpf_sub"] if (self.sub_bus or self.assign_lr) and m["kind"] == "top" else m["hpf"]
        eq = ([[X.EQ_HCUT, m["lpf"], 0.0, 0.7]] if m["lpf"] else []) + SM.eq_for_mixer(m)
        if hpf:
            sp["hpf"] = float(hpf)
        else:
            sp.pop("hpf", None)
        if eq:
            sp["eq"] = eq[:5]
        else:
            sp.pop("eq", None)
        if beam:
            sp["beam"] = int(m["beam"])

    def set_speaker_model(self, idx: int, mid: str):
        """Picks a speaker's model ("" = none: its model EQ comes off, the beam stays)."""
        if not 0 <= idx < len(self.speakers):
            return
        sp, mid = self.speakers[idx], str(mid or "")
        m = self.models.get(mid) if mid else None
        if mid and not m:
            return
        if m:
            sp["model"], sp["model_auto"] = mid, True
            self._apply_model(sp, m)
        else:
            for k in ("model", "model_auto", "hpf", "eq"):
                sp.pop(k, None)
        if self.mixer_configured:
            self._send_speaker_eqs(flat=(sp["bus"],))
        self._layout_changed()

    def _refresh_models(self) -> list[int]:
        """Speakers whose model was picked here follow it: the right high-pass for whether a
        sub is in use now, and the model's current EQ. Returns the buses that changed."""
        changed = []
        for sp in self.speakers:
            m = self.models.get(sp.get("model", "")) if sp.get("model_auto") else None
            if m:
                before = (sp.get("hpf"), sp.get("eq"))
                self._apply_model(sp, m, beam=False)
                if (sp.get("hpf"), sp.get("eq")) != before:
                    changed.append(sp["bus"])
        return changed

    def set_sub_model(self, mid: str):
        mid = str(mid or "")
        if mid and not self.models.get(mid):
            return
        self.sub_model = mid
        if self.mixer_configured and self.sub_bus:
            if mid:
                self._send_sub_eq()
            else:
                self._send_output_eq(f"/bus/{self.sub_bus}", 0, [])
        self._layout_changed()

    def _send_sub_eq(self):
        """The sub's model on its AUX output: subsonic high-pass, low-pass, EQ bands. A sub fed
        from Main L/R shares the speakers' EQ, so it gets nothing of its own."""
        m = self.models.get(self.sub_model) if self.sub_model else None
        if not m or not self.sub_bus:
            return
        eq = ([[X.EQ_HCUT, m["lpf"], 0.0, 0.7]] if m["lpf"] else []) + SM.eq_for_mixer(m)
        self._send_output_eq(f"/bus/{self.sub_bus}", m["hpf"], eq[:5])

    def _models_changed(self):
        changed = self._refresh_models()
        if self.mixer_configured:
            if changed:
                self._send_speaker_eqs(flat=tuple(changed))
            self._send_sub_eq()
        self._layout_changed()

    def _model_say(self, ok: bool, text: str, mid: str = ""):
        self.model_msg = {"ok": ok, "text": text, "id": mid, "t": int(time.time())}

    def model_save(self, data: dict, mid: str | None = None) -> str | None:
        """Saves your own model (a built-in one is saved as a copy). Speakers using it follow."""
        try:
            mid = self.models.save(data, mid)
        except (ValueError, OSError) as err:
            self._model_say(False, f"Not saved: {err}")
            self._layout_changed(save=False)
            return None
        self._model_say(True, f"Saved {self.models.get(mid)['name']}.", mid)
        self._models_changed()
        return mid

    def model_delete(self, mid: str):
        if any(sp.get("model") == mid for sp in self.speakers) or self.sub_model == mid:
            self._model_say(False, "In use: pick another model for those speakers first.", mid)
        elif self.models.delete(mid):
            self._model_say(True, "Deleted.")
        self._layout_changed(save=False)

    def model_import(self, text: str, filename: str = "") -> list[str]:
        try:
            models = SM.parse_import(str(text)[:400_000], str(filename))
        except ValueError as err:
            self._model_say(False, f"Couldn't import {filename or 'the file'}: {err}")
            self._layout_changed(save=False)
            return []
        ids = [self.models.save(m) for m in models]
        self._model_say(True, "Imported " + ", ".join(self.models.get(i)["name"] for i in ids) + ".", ids[-1])
        self._layout_changed(save=False)
        return ids

    # turn test: speaker A turns step by step in front of the phone, speaker B (the reference)
    # stays. A − B per angle is A's directivity, without knowing the phone's absolute level.
    def turn_start(self, a: int, b: int, dist_a=None, dist_b=None, model: str = ""):
        buses = self.speaker_buses
        try:
            a, b = int(a), int(b)
        except (TypeError, ValueError):
            return
        if a == b or a not in buses or b not in buses:
            return
        dist = lambda v: round(min(30.0, max(0.2, float(v))), 2) if v not in (None, "", 0) else None
        try:
            da, db = dist(dist_a), dist(dist_b)
        except (TypeError, ValueError):
            da = db = None
        self.turn = {"a": a, "b": b, "angle": 0, "pts": {}, "dist_a": da, "dist_b": db,
                     "model": str(model or ""), "err": "", "t": int(time.time())}
        self._layout_changed(save=False)

    def turn_set(self, angle=None, drop=None):
        if not self.turn:
            return
        if angle is not None and int(angle) in SM.TURN_ANGLES:
            self.turn["angle"] = int(angle)
        if drop is not None:
            self.turn["pts"].pop(str(int(drop)), None)
        self._layout_changed(save=False)

    def turn_stop(self):
        self.turn = None
        self._layout_changed(save=False)

    def _turn_point(self, spk: dict):
        t = self.turn
        try:
            va, vb = spk[str(t["a"])], spk[str(t["b"])]
            pt = {"rel": round(float(va["db"]) - float(vb["db"]), 1),
                  "ms": round(float(va["ms"]) - float(vb["ms"]), 2)}
            if isinstance(va.get("fr"), list) and len(va["fr"]) >= len(SM.FR_HZ):
                pt["fr"] = [round(min(40.0, max(-40.0, float(x))), 1) for x in va["fr"][:len(SM.FR_HZ)]]
        except (KeyError, TypeError, ValueError):
            t["err"] = "That run didn't have both speakers in it: measure again."
            self._layout_changed(save=False)
            return
        t["err"] = ""
        t["pts"][str(t["angle"])] = pt
        rest = [a for a in SM.TURN_ANGLES if str(a) not in t["pts"]]
        if rest:                                      # the next angle not measured yet
            later = [a for a in rest if a > t["angle"]]
            t["angle"] = (later or rest)[0]
        self._layout_changed(save=False)

    def turn_save(self, mid: str = "", name: str = "") -> str | None:
        """Puts the turn test's result in a model: your own one is updated, a built-in or new
        one is saved as your own copy. Beam needs 3 angles; latency needs both distances."""
        if not self.turn:
            return None
        r = SM.turn_result(self.turn)
        if not r:
            self._model_say(False, "Measure 0° first.")
            self._layout_changed(save=False)
            return None
        base = self.models.get(mid) if mid else None
        m = copy.deepcopy(base) if base else {"name": name or "Measured speaker", "kind": "top"}
        if base and mid not in self.models.own:
            m["name"] = (name or f"{base['name']} (measured)")[:28]
        elif name:
            m["name"] = name[:28]
        if r["beam"] is not None and len(r["polar"]) >= 3:
            m["beam"], m["polar"] = r["beam"], r["polar"]
        if r["fr"]:
            m["fr"] = r["fr"]
            m["lo_hz"] = m.get("lo_hz") or r["lo_hz"]
        if r["latency_sure"]:
            ref = next((sp for sp in self.speakers if sp["bus"] == self.turn["b"]), {})
            rm = self.models.get(ref.get("model", "")) or {}
            m["latency_ms"] = round(r["latency_ms"] + (rm.get("latency_ms") or 0.0), 2)
        m["source"] = "measured"
        m["notes"] = (m.get("notes", "") + f" Turn test {time.strftime('%Y-%m-%d')}"
                      + (f": coverage at −6 dB {r['cov6']}°." if r["cov6"] else ".")).strip()[:400]
        target = mid if mid in self.models.own else None
        if target is None:                    # measured again: update the copy made last time
            target = next((k for k, v in self.models.own.items() if v["name"] == m["name"]), None)
        return self.model_save(m, target)

    # ------------------------------------------------------------- mixer presets
    def apply_mixer_preset(self, name: str):
        """Sets the speakers, sub, booth and routing from the preset.
        If the mixer is connected, it is set up right away."""
        p = self.presets.get(name)
        if not p:
            return
        old = set(self.speaker_buses) | {b for b in (self.sub_bus, self.booth_bus) if b}
        for s in self.sources:                       # old sends to zero
            for ch in s.channels:
                for bus in old:
                    if bus > self.max_buses:
                        continue
                    addr = f"{self.addr(s, ch)}/mix/{bus:02d}/level"
                    self.xair.send(addr, 0.0)
                    self._sent.pop(addr, None)
        self.sub_bus = p.get("sub") or None
        self.booth_bus = p.get("booth") or None
        self.booth_db = float(p.get("booth_db", -6.0))
        self.booth_hpf = float(p.get("booth_hpf", 0))
        self.assign_lr = bool(p.get("assign_lr", False))
        self.mixer_preset = name
        self.aux_routing = None
        self.mixer_configured = False
        self._sent.clear()
        if p.get("speakers"):
            self.speakers = copy.deepcopy(p["speakers"])
            for sp in self.speakers:
                if sp.get("model"):
                    sp["model_auto"] = True
            if isinstance(p.get("area"), list) and len(p["area"]) == 2:
                self.area = [float(v) for v in p["area"]]
                self.size_m = max(4.0, *self.area)
            self._send_master()
            self._layout_changed()
        else:
            self.apply_preset(p["layout"], p.get("buses"))
        if self.xair.connected:
            self.configure_mixer()

    # ------------------------------------------------------------- output budget
    def routing_plan(self) -> dict:
        """Ready, or the exact conflicts and the nearest splits that fit (see routing.plan)."""
        p = self.presets.get(self.mixer_preset or "") or ({"aux": self.aux_routing} if self.aux_routing else None)
        p = p if self.profile["name"] == "XR18" else None
        return routing.plan(max_buses=self.max_buses, main_pair=bool(self.profile.get("main_pair")),
                            speakers=self.speakers, sub_bus=self.sub_bus, sub_on_main=self.assign_lr,
                            booth_bus=self.booth_bus, aux=p.get("aux") if p else None,
                            word="BUS" if self.profile["name"] in ("WING", "X32") else "AUX",
                            mixer=self.profile["name"])

    def fit_outputs(self, speakers: int, sub: str = "", booth: bool = False) -> bool:
        """Applies one of routing_plan()'s splits: keeps the first N speakers (places, names,
        trims), puts the sub on its own AUX or on Main L/R, keeps or drops the booth, and hands
        out the outputs again – each speaker keeps its own output when it still can."""
        main_pair = bool(self.profile.get("main_pair"))
        sub = sub if sub in routing.SUB_MODES else ""
        n = int(speakers)
        if not 1 <= n <= len(self.speakers) or routing.capacity(self.max_buses, main_pair, sub, booth) < n:
            return False
        aux = list(range(1, self.max_buses + 1))
        taken: set[int] = set()

        def pick(prefer):                       # its own output if free, else the highest free AUX
            if prefer in aux and prefer not in taken:
                taken.add(prefer)
                return prefer
            b = max(b for b in aux if b not in taken)
            taken.add(b)
            return b
        old = set(self.speaker_buses) | {b for b in (self.sub_bus, self.booth_bus) if b}
        sub_bus = pick(self.sub_bus) if sub == "aux" else None
        booth_bus = pick(self.booth_bus) if booth else None
        outs = aux + (list(routing.MAIN) if main_pair and sub != "main" else [])
        keep = self.speakers[:n]
        for sp in keep:
            if sp["bus"] in outs and sp["bus"] not in taken:
                taken.add(sp["bus"])
            else:
                sp["bus"] = 0
        for sp in keep:
            if not sp["bus"]:
                sp["bus"] = next(b for b in outs if b not in taken)
                taken.add(sp["bus"])
        self.speakers = keep
        self.sub_bus, self.booth_bus, self.assign_lr = sub_bus, booth_bus, sub == "main"
        p = self.presets.get(self.mixer_preset or "")
        if p:                                   # no longer that preset, but its AUX jack routing stays
            self.aux_routing, self.mixer_preset = [tuple(a) for a in p["aux"]], None
        for b in old - taken:
            if b <= self.max_buses:
                self._silence_bus(b)
        self.mixer_configured = False
        self._sent.clear()
        self._send_master()
        self._kick(*self.sources)
        self._layout_changed()
        log.info("Outputs fitted: %s", self.routing_plan()["summary"])
        return True

    # ------------------------------------------------------------- speaker test
    def test_buses(self) -> list[int]:
        return self.speaker_buses + [b for b in (self.sub_bus, self.booth_bus) if b]

    # Test level = the test source's fader while it plays (pink noise at -18 dBFS, sweep peak -12).
    # Hearing safety: a test starts quiet and never reaches unity. The phone raises it step by step
    # only until the measurement hears it clearly (index.html testAutoLevel); TEST_MAX_DB is a hard
    # cap nothing can pass (config [test] max_db can only lower it).
    TEST_START_DB = -40.0               # where every new test starts
    TEST_MAX_DB = -12.0                 # hard cap
    TEST_MIN_DB = -70.0
    TEST_RESET_S = 120.0                # off this long: the next test starts quiet again
    TEST_START_LOCAL_DB = -20.0         # this computer's own two outputs: its volume key is the safety

    @property
    def test_start_db(self) -> float:
        """-40 dB on a PA. On this computer's own stereo output (laptop speakers, headphones) -40
        is next to silent, so the test starts at -20 there; a sound device with more outputs
        (likely a PA) starts at -40 again. Never above the cap."""
        loc = self.local
        start = self.TEST_START_LOCAL_DB if loc and 0 < loc.host.ui().get("outs", 0) <= 2 else self.TEST_START_DB
        return min(self.test_max_db, start)

    def set_test_level(self, db: float):
        """The test level (dB on the test source's fader), clamped under the hard cap."""
        try:
            db = float(db)
        except (TypeError, ValueError):
            return
        if math.isnan(db):
            return
        db = round(min(self.test_max_db, max(self.TEST_MIN_DB, db)), 1)
        if db == self.test_db:
            return
        self.test_db = db
        src = self.source(self.test["source"]) if self.test else None
        if src:
            self._send_strip(src, "fader")
            self._test_timer()               # someone is still at it
        self._notify(None, "test_level", db, "ui")

    def testing(self, s: Source) -> bool:
        return bool(self.test) and self.test["source"] == s.id

    def fader_db(self, s: Source) -> float:
        """The fader level sent to the mixer: the test level while s is the test source."""
        return self.test_db if self.testing(s) else s.fader

    def muted(self, s: Source) -> bool:
        return False if self.testing(s) else s.mute

    def set_test(self, source: int | None, bus: int | None, sound: str | None = None):
        """Speaker test: the chosen source plays from one output only, all others silent.
        The level follows the source's fader. None ends the test.
        sound "noise" / "sweep": this computer plays it into the test source's channels.
        bus 0 = every speaker at once, each at its solo level (the comb walk).
        bus -1 (SPATIAL) = through the spatial engine, like a deck: the source's own place, spread,
        guard and Everywhere decide the speakers (the crossfader and In / Out don't), so the phase
        guard and the panning can be judged with the test sound."""
        old, old_sound = self.test, self.test_sound.kind
        # a test after a long pause (or the first one) starts quiet again
        if old is None and (time.monotonic() - self._test_off_t > self.TEST_RESET_S
                            or (self.local and self.test_db < self.test_start_db)):   # laptop: not inaudibly quiet
            self.test_db = self.test_start_db
        if source is None or bus is None or not self.source(int(source)) or \
                (int(bus) not in self.test_buses() and not (int(bus) in (0, self.SPATIAL) and len(self.speakers) > 1)):
            self.test = None
        else:
            self.test = {"source": int(source), "bus": int(bus)}
        # normally the channel also goes to Main (assign_lr): off for the test
        if not self.main_mode and self.assign_lr:
            was = self.source(old["source"]) if old else None
            now = self.source(self.test["source"]) if self.test else None
            if was is not now:
                for s, lr in ((was, 1), (now, 0)):
                    for ch in (s.channels if s else []):
                        self.xair.send(f"{self.addr(s, ch)}/mix/lr", lr)
        src = self.source(self.test["source"]) if self.test else None
        self.test_sound.play(sound if src and src.kind == "in" else None, src.channels if src else [])
        # the test source plays at test_db, unmuted, whatever its own fader says (put back after)
        was_src = self.source(old["source"]) if old else None
        for s in {id(x): x for x in (was_src, src) if x}.values():
            if (was_src is not src) or (old is None) != (self.test is None):
                self._send_strip(s, "fader"); self._send_strip(s, "mute")
        self._test_timer()
        if old is not None and self.test is None:
            self._test_off_t = time.monotonic()
        if self.test != old or self.test_sound.kind != old_sound:
            log.info("Speaker test: %s", self.test or "off")
            self._kick(*self.sources)
            self._notify(None, "test", self.test, "ui")

    SPATIAL = -1                        # test bus: through the spatial engine
    TEST_MAX_S = 300.0    # a test left on stops by itself (every new test step restarts the clock)

    def _test_timer(self):
        h = getattr(self, "_test_stop", None)
        if h:
            h.cancel()
        self._test_stop = None
        if self.test:
            try:
                self._test_stop = asyncio.get_running_loop().call_later(self.TEST_MAX_S, self._test_timeout)
            except RuntimeError:
                pass

    def _test_timeout(self):
        if self.test:
            log.warning("Speaker test left on for %.0f s: stopped", self.TEST_MAX_S)
            self.set_test(None, None)

    def set_output_trim(self, bus: int, db: float):
        db = round(min(6.0, max(-24.0, float(db))), 1)
        bus = int(bus)
        if bus == self.sub_bus:
            self.sub_trim = db
        elif bus == self.booth_bus:
            self.booth_db = db
        else:
            for sp in self.speakers:
                if sp["bus"] == bus:
                    sp["trim"] = db
            self._kick(*self.sources)                # the Main L/R trim is in the sends
        self._send_master()
        self._layout_changed()

    STAGES = {"stage": (8.0, 5.0), "dj": (3.0, 1.5), "performer": (1.2, 1.2)}   # w x h in metres

    def area_wl(self) -> list[float]:
        """The performance area, width (left–right) × length (front–back) in metres."""
        return list(self.area) if self.area else [self.size_m, self.size_m]

    def set_area(self, size_m: float):
        """The field's size (its longer side); a width × length area keeps its shape."""
        new = round(min(200.0, max(4.0, float(size_m))), 1)
        if self.area:
            f = new / max(self.area)
            self.area = [round(self.area[0] * f, 1), round(self.area[1] * f, 1)]
        self.size_m = new
        self._layout_changed()

    def set_area_wl(self, w: float, l: float):
        """Width and length of the performance area, any value 2–200 m. The field (grid,
        distances, panning ring) is as big as the longer side; the area is drawn inside it."""
        w, l = (round(min(200.0, max(2.0, float(v))), 1) for v in (w, l))
        self.area = [w, l]
        self.size_m = max(4.0, w, l)
        self._layout_changed()

    def set_dj_inside(self, inside):
        """Setup's question: does the DJ hear the field from inside it, or from outside?"""
        self.dj_inside = None if inside is None else bool(inside)
        self._layout_changed()

    # ------------------------------------------------------------- A/B of a suggestion
    # A suggestion (phase guard, room EQ) is tried as B against the settings before it (A).
    # The two are level-matched: B's average loudness change is taken back on the speaker
    # buses while comparing, so "louder" never wins by itself. Keep folds that into the
    # speakers' trims (nothing jumps); Back to previous restores A exactly.
    GUARD_KEYS = ("guard_focus", "guard_speakers", "guard_gap", "guard_ev_rear")

    @staticmethod
    def eq_loudness_db(bands: list) -> float:
        """Rough loudness change of peaking EQ bands over 20 Hz–20 kHz (dB, ~10 octaves):
        each band moves about its gain over its bandwidth (≈ 1.4 / Q octaves)."""
        tot = 0.0
        for b in bands or []:
            g, q = float(b[-2]), max(0.3, float(b[-1]))
            tot += g * min(10.0, 1.4 / q)
        return tot / 10.0

    def _ab_apply(self, side: str):
        ab = self.ab
        if ab["kind"] == "guard":
            self.pan.update(ab[side])
            self._kick(*self.sources)
        elif ab["kind"] == "eq":
            self.set_room_eq(ab[side])
        self.ab_trim = dict(ab["trims"]) if side == "b" else {}
        self._kick(*self.sources)                    # the Main L/R trims are in the sends
        ab["side"] = side
        self._send_master()
        self._layout_changed()

    def compare_guard(self, name: str):
        if name == "auto":
            name = self.guard_scores()["auto"]["pick"]
        p = self.GUARD_PRESETS.get(name)
        if not p:
            return
        if self.ab:
            self.ab_back()
        self.ab = {"kind": "guard", "label": f"Phase guard {name.title()}", "match": 0.0, "trims": {}, "t": int(time.time()),
                   "a": {k: self.pan[k] for k in self.GUARD_KEYS}, "b": dict(p), "side": "b"}
        self._ab_apply("b")                          # the guard keeps each source's total power: no level match needed

    def compare_eq(self, eqs: dict):
        if self.ab:
            self.ab_back()
        try:
            buses = {int(b) for b in (eqs or {})}
        except (TypeError, ValueError):
            return
        pair = lambda b: (X.MAIN_L, X.MAIN_R) if b in (X.MAIN_L, X.MAIN_R) else (b,)
        before = {}
        for b in buses:
            sp = next((sp for sp in self.speakers if sp["bus"] in pair(b)), None)
            if sp:
                before[str(b)] = [[hz, g, q] for _t, hz, g, q in sp.get("room_eq", [])]
        after = {str(b): v for b, v in (eqs or {}).items()}
        trims = {}                                   # each output's loudness change, taken back on that output
        for k in after:
            d = -(self.eq_loudness_db(after.get(k, [])) - self.eq_loudness_db(before.get(k, [])))
            d = round(min(6.0, max(-6.0, d)), 1)
            for b in pair(int(k)):
                if any(sp["bus"] == b for sp in self.speakers):
                    trims[b] = d
        match = round(sum(trims.values()) / len(trims), 1) if trims else 0.0
        self.ab = {"kind": "eq", "label": "Room EQ", "match": match, "trims": trims, "t": int(time.time()),
                   "a": before, "b": after, "side": "b"}
        self._ab_apply("b")

    def compare_trims(self, trims: dict):
        """Measured trims as B: each speaker's change rides on top of its trim until Keep folds
        it in (Back leaves the trims as they were). trims: bus → the new trim, dB."""
        if self.ab:
            self.ab_back()
        d = {}
        try:
            for b, db in (trims or {}).items():
                sp = next((sp for sp in self.speakers if sp["bus"] == int(b)), None)
                if sp:
                    new = min(6.0, max(-24.0, float(db)))
                    d[sp["bus"]] = round(new - float(sp.get("trim", 0.0)), 1)
        except (TypeError, ValueError, AttributeError):
            return
        d = {b: v for b, v in d.items() if v}
        if not d:
            return
        self.ab = {"kind": "trims", "label": "Trims from the level measurement", "match": 0.0, "trims": d, "t": int(time.time()),
                   "a": {}, "b": {}, "side": "b"}
        self._ab_apply("b")

    def ab_side(self, side: str):
        if self.ab and side in ("a", "b"):
            self._ab_apply(side)

    def ab_keep(self):
        """B stays. Its level match goes into the speakers' trims, so nothing jumps."""
        if not self.ab:
            return
        if self.ab["side"] != "b":
            self._ab_apply("b")
        tr, self.ab, self.ab_trim = self.ab_trim, None, {}
        for sp in self.speakers:
            if sp["bus"] in tr:
                sp["trim"] = round(min(6.0, max(-24.0, float(sp.get("trim", 0.0)) + tr[sp["bus"]])), 1)
        self._kick(*self.sources)
        self._send_master()
        self._layout_changed()

    def ab_back(self):
        """Back to previous: A exactly as it was."""
        if not self.ab:
            return
        self._ab_apply("a")
        self.ab, self.ab_trim = None, {}
        self._send_master()
        self._layout_changed()

    def set_stage(self, kind: str | None, x: float | None = None, y: float | None = None):
        if not kind or kind not in self.STAGES:
            self.stage = None
        else:
            w, h = self.STAGES[kind]
            old = self.stage or {"x": 0.0, "y": 0.75}
            self.stage = {"kind": kind, "w": w, "h": h,
                          "x": round(spatial.clamp(float(old["x"] if x is None else x), -1.2, 1.2), 3),
                          "y": round(spatial.clamp(float(old["y"] if y is None else y), -1.2, 1.2), 3)}
        self._layout_changed()

    MAX_MEASURED = 12
    MAX_OLD = 24

    def add_measurement(self, at: dict, spk: dict):
        """One phone arrival measurement at a place on the field: per speaker bus the arrival
        (ms after the earliest), level (dB against the loudest), polarity (+1 / -1) and,
        when the phone sent it, "jit": how far the sweep's repeats disagreed (ms).
        A new one at (nearly) the same place replaces the old one."""
        if self.turn is not None:                    # a turn test takes the run instead of the field
            self._turn_point(spk)
            return
        try:
            x, y = spatial.clamp(float(at["x"]), -1.5, 1.5), spatial.clamp(float(at["y"]), -1.5, 1.5)
            clean = {str(int(b)): {"ms": round(min(200.0, max(-200.0, float(v["ms"]))), 2),
                                   "db": round(min(20.0, max(-80.0, float(v["db"]))), 1),
                                   "pol": -1 if float(v.get("pol", 1)) < 0 else 1}
                     for b, v in spk.items()}
            for b, v in spk.items():          # timing unsteadiness within that speaker's recording, ms
                if "jit" in v:
                    clean[str(int(b))]["jit"] = round(min(50.0, max(0.0, float(v["jit"]))), 2)
                if isinstance(v.get("fr"), list):  # response in 1/3-octave bands from 100 Hz, dB
                    clean[str(int(b))]["fr"] = [round(min(40.0, max(-40.0, float(x))), 1) for x in v["fr"][:24]]
        except (KeyError, TypeError, ValueError):
            return
        if not clean:
            return
        here = lambda m: math.hypot(m["at"]["x"] - x, m["at"]["y"] - y) <= 0.05
        keep = [m for m in self.measured if not here(m)]
        gone = [m for m in self.measured if here(m)] + keep[:-(self.MAX_MEASURED - 1)]
        self.measured_old = (self.measured_old + gone)[-self.MAX_OLD:]     # kept for the history, not used
        self.measured = keep[-(self.MAX_MEASURED - 1):]
        new = {"at": {"x": round(x, 3), "y": round(y, 3)}, "t": int(time.time()), "spk": clean}
        if self.ab:                                   # measured while comparing: which side was on
            new["ab"] = self.ab["side"]
        self.measured.append(new)
        self._layout_changed()

    def delete_measurement(self, index: int):
        """Drops one measured point (a run that went wrong)."""
        try:
            del self.measured[int(index)]
        except (IndexError, TypeError, ValueError):
            return
        self._layout_changed()

    def clear_measurements(self):
        self.measured_old = (self.measured_old + self.measured)[-self.MAX_OLD:]
        self.measured = []
        self._layout_changed()

    MAX_LOG = 40
    LOG_KINDS = ("fix", "levels", "walk")
    LOG_CHECKS = ("", "arrival", "levels", "walk")

    def add_meas_log(self, entry: dict):
        """One step on the improvement trail: a fix that was applied ("fix", with the measurement
        that checks it and the numbers before it) or a level / comb-walk run's result. Arrival
        points carry their own time, so the page can tell which measurements came after a fix."""
        try:
            kind = str(entry["kind"])
            if kind not in self.LOG_KINDS:
                return
            e = {"kind": kind, "t": int(time.time()), "text": str(entry.get("text", ""))[:200]}
            check = str(entry.get("check", ""))
            if kind == "fix":
                e["check"] = check if check in self.LOG_CHECKS else ""
            if self.ab and kind != "fix":
                e["ab"] = self.ab["side"]
            nums = entry.get("v") or {}
            e["v"] = {str(k)[:16]: round(float(v), 2) for k, v in list(nums.items())[:8]
                      if isinstance(v, (int, float)) and math.isfinite(float(v))}
        except (KeyError, TypeError, ValueError, AttributeError):
            return
        if kind == "fix":
            e["before"] = self._snapshot()
        self.meas_log = (self.meas_log + [e])[-self.MAX_LOG:]
        for old in [x for x in self.meas_log if "before" in x][:-self.MAX_VERSIONS]:
            old.pop("before", None)                   # only the latest fixes can be restored
        self._layout_changed()

    MAX_VERSIONS = 10
    SNAP_KEYS = ("name", "bus", "x", "y", "trim", "room_eq", "ev", "aim", "beam", "model")

    def _snapshot(self) -> dict:
        """The settings a calibration fix can change, as they are before it: speakers (place,
        name, output, trim, room EQ), the phase guard and the room size. While an A / B is on,
        side A is what was there before."""
        spk = [{k: copy.deepcopy(sp[k]) for k in self.SNAP_KEYS if k in sp} for sp in self.speakers]
        guard = {k: self.pan.get(k) for k in self.GUARD_KEYS}
        ab = self.ab
        if ab and ab["kind"] == "guard":
            guard = dict(ab["a"])
        if ab and ab["kind"] == "eq":
            pair = lambda b: (X.MAIN_L, X.MAIN_R) if b in (X.MAIN_L, X.MAIN_R) else (b,)
            for k, bands in ab["a"].items():
                for sp in spk:
                    if sp["bus"] in pair(int(k)):
                        if bands:
                            sp["room_eq"] = [[X.EQ_PEQ, *b] for b in bands]
                        else:
                            sp.pop("room_eq", None)
        return {"speakers": spk, "guard": guard, "size_m": self.size_m, "area": self.area}

    def restore_version(self, index: int):
        """Back to the settings from before fix number index (an entry of meas_log). Speakers
        moved by hand can't be put back from here; the map shows where they were."""
        try:
            e = self.meas_log[int(index)]
            snap = e["before"]
        except (IndexError, KeyError, TypeError, ValueError):
            return False
        if sorted(sp["bus"] for sp in snap["speakers"]) != sorted(sp["bus"] for sp in self.speakers):
            return False                              # the outputs changed since: not the same setup
        if self.ab:
            self.ab_back()
        flat = tuple(sp["bus"] for sp in self.speakers if sp.get("room_eq"))
        by_bus = {sp["bus"]: sp for sp in self.speakers}
        new = []
        for s in snap["speakers"]:
            sp = by_bus[s["bus"]]
            for k in self.SNAP_KEYS:
                sp.pop(k, None)
            sp.update(copy.deepcopy(s))
            new.append(sp)
        self.speakers = new
        self.pan.update({k: v for k, v in (snap.get("guard") or {}).items() if k in self.GUARD_KEYS and v is not None})
        self.size_m = float(snap.get("size_m", self.size_m))
        if "area" in snap:
            self.area = snap["area"]
        if self.mixer_configured:
            self._send_speaker_eqs(flat=flat)
        self._kick(*self.sources)
        self._send_master()
        t = time.strftime("%H:%M", time.localtime(e["t"]))
        self.add_meas_log({"kind": "fix", "text": f"Restored as before {e.get('text', 'a fix')} ({t})",
                           "check": e.get("check", ""), "v": {}})
        return True

    def clear_meas_log(self):
        self.meas_log = []
        self._layout_changed()

    def meas_run(self, msg: dict):
        """A phone's arrival run, step by step, passed to every page: other devices that
        listen along record the same sweeps and save their own point."""
        try:
            step = {"phase": str(msg["phase"])[:8], "id": int(msg.get("id", 0)),
                    "bus": int(msg.get("bus", 0)), "n": int(msg.get("n", 0)), "ok": bool(msg.get("ok", False))}
        except (KeyError, TypeError, ValueError):
            return
        if step["phase"] not in ("start", "spk", "end"):
            return
        self.run_seq = getattr(self, "run_seq", 0) + 1
        self.run_step = dict(step, seq=self.run_seq)
        self._notify(None, "meas_run", self.run_step, "ui")

    def set_listen(self, x: float, y: float):
        self.listen = {"x": round(spatial.clamp(float(x), -1.2, 1.2), 3),
                       "y": round(spatial.clamp(float(y), -1.2, 1.2), 3)}
        self._layout_changed()

    def _targets(self, s: Source) -> list[dict[int, float]]:
        """Linear gains per channel for every output (speakers, sub, booth), crossfader
        included. In the speaker test only the tested output is open."""
        if self.test and self.test["bus"] == self.SPATIAL:
            if s.id != self.test["source"]:
                return [{b: 0.0 for b in self.test_buses()} for _ in s.channels]
            out = []
            for gains in self.source_gains(s):
                d = {bus: g for bus, g in zip(self.speaker_buses, gains)}
                for agg in (self.sub_bus, self.booth_bus):
                    if agg:
                        d[agg] = 0.0 if (s.kind == "fx" and agg == self.sub_bus) else 1.0
                out.append(d)
            return out
        if self.test:
            on = s.id == self.test["source"]
            tb = self.test["bus"]
            # bus 0 = every speaker at once: each lower, so all together are as loud as one
            g = 1.0 / math.sqrt(max(1, len(self.speaker_buses))) if tb == 0 else 1.0
            return [{b: g * float(on and (b == tb or (tb == 0 and b in self.speaker_buses))) for b in self.test_buses()}
                    for _ in s.channels]
        xg = s.xf_gain * s.tr_gain
        out = []
        for gains in self.source_gains(s):
            d = {bus: g * xg for bus, g in zip(self.speaker_buses, gains)}
            for agg in (self.sub_bus, self.booth_bus):   # sub and booth: the sum, follows the crossfader
                if agg:
                    d[agg] = 0.0 if (s.kind == "fx" and agg == self.sub_bus) else xg   # no reverb in the sub
            out.append(d)
        return out

    def set_booth(self, db: float):
        self.booth_db = min(10.0, max(-90.0, float(db)))
        self._send_master()
        self._layout_changed()

    def configure_mixer(self) -> bool:
        """Sets up everything the spatial mixer needs on the XR18: aux output routing, send
        tap point POST, channel and bus links off, and bus names."""
        if not self.xair.connected:
            return False
        plan = self.routing_plan()
        if not plan["ok"]:                            # never half a layout on the mixer
            log.warning("Configure refused: %s", " ".join(pr["text"] for pr in plan["problems"]))
            return False
        if hasattr(self.xair, "configure"):           # WING, Soundcraft Ui: the driver knows how
            self.xair.configure(self)
            self._setup_mixer()
            self.mixer_configured = True
            self._layout_changed()
            log.info("%s configured", self.profile["name"])
            return True
        if self.profile["name"] != "XR18":
            return False
        p = self.presets.get(self.mixer_preset or "", None) or ({"aux": self.aux_routing} if self.aux_routing else None)
        send = self.xair.send
        for a in (1, 3, 5):
            send(f"/config/buslink/{a}-{a + 1}", 0)
        pairs = {c if c % 2 else c - 1 for s in self.inputs() for c in s.channels}
        for a in sorted(pairs):
            send(f"/config/chlink/{a}-{a + 1}", 0)
        buses = [b for b in self.speaker_buses if b <= self.max_buses] + \
            [b for b in (self.sub_bus, self.booth_bus) if b]
        tap = X.XAIR_TAP_PRE if self.main_mode else X.XAIR_TAP_POST
        for s in self.inputs():
            self._send_usb(s)
            for ch in s.channels:
                for bus in buses:
                    send(f"/ch/{ch:02d}/mix/{bus:02d}/tap", tap)
        if p:
            for k, (kind, n) in enumerate(p["aux"], start=1):
                send(f"/routing/aux/{k:02d}/src", X.xair_aux_src(kind, n))
                send(f"/routing/aux/{k:02d}/pos", X.XAIR_POS_POST)
        for sp in self.speakers:
            if sp["bus"] > self.max_buses:
                continue
            send(f"/bus/{sp['bus']}/config/name", sp["name"][:12])
            send(f"/bus/{sp['bus']}/mix/on", 1)
        if self.main_mode:
            send("/lr/mix/on", 1)
        if self.sub_bus:
            send(f"/bus/{self.sub_bus}/config/name", "SUB")
            send(f"/bus/{self.sub_bus}/mix/on", 1)
        self._refresh_models()
        self._send_sub_eq()
        if self.booth_bus:
            send(f"/bus/{self.booth_bus}/config/name", "BOOTH")
            send(f"/bus/{self.booth_bus}/mix/on", 1)
            if self.booth_hpf:
                self._send_output_eq(f"/bus/{self.booth_bus}", self.booth_hpf, [])
        self._send_speaker_eqs()
        if self.assign_lr:
            send("/lr/mix/on", 1)
        self._configuring = True
        try:
            self._setup_mixer()                      # EQs, LR assign, levels again + foreign channels closed
        finally:
            self._configuring = False
        self.mixer_configured = True
        self._repairs = 0
        self._schedule_verify(2.0)                   # check that every message arrived; lost ones are resent
        self._layout_changed()
        p = self.presets.get(self.mixer_preset or "") or {}
        if self.local:                               # no mixer: say what this computer does now
            log.info("This computer: speaker layout %s (%d speakers)", p.get("label") or "custom", len(self.speakers))
        else:
            log.info("%s configured (%s)", self.mixer_name, self.mixer_preset or "custom")
        return True

    def _send_speaker_eqs(self, flat: tuple = ()):
        """Per-speaker EQ: the model's bands, then the room correction from the measurements
        (5 bands at most after the high-pass). Speakers with neither are left alone unless their
        bus is in flat (a correction just taken off). Main L/R share one EQ."""
        done_lr = False
        for sp in self.speakers:
            if "hpf" not in sp and "eq" not in sp and not sp.get("room_eq") and sp["bus"] not in flat:
                continue
            if sp["bus"] in (X.MAIN_L, X.MAIN_R):
                if done_lr:
                    continue
                base, done_lr = "/lr", True
            else:
                base = f"/bus/{sp['bus']}"
            self._send_output_eq(base, sp.get("hpf", 0), (list(sp.get("eq", [])) + list(sp.get("room_eq", [])))[:5])

    ROOM_EQ_BANDS = 4

    def set_room_eq(self, eqs: dict):
        """Room correction from the phone's sweeps: per output bus a list of [hz, gain dB, q]
        peaking bands (gains -12..+3 dB). An empty list takes that bus's correction off.
        Main L/R share one EQ on the XR18, so a value for either one goes to both."""
        changed = []
        for b, bands in (eqs or {}).items():
            try:
                bus = int(b)
                clean = [[X.EQ_PEQ, round(min(16000.0, max(40.0, float(hz))), 1),
                          round(min(3.0, max(-12.0, float(g))), 1), round(min(8.0, max(0.4, float(q))), 2)]
                         for hz, g, q in list(bands)[:self.ROOM_EQ_BANDS]]
            except (TypeError, ValueError):
                continue
            pair = (X.MAIN_L, X.MAIN_R) if bus in (X.MAIN_L, X.MAIN_R) else (bus,)
            for sp in self.speakers:
                if sp["bus"] in pair:
                    if clean:
                        sp["room_eq"] = clean
                    else:
                        sp.pop("room_eq", None)
                    changed.append(sp["bus"])
        if changed:
            if self.mixer_configured:
                self._send_speaker_eqs(flat=tuple(changed))
            self._layout_changed()

    def _send_output_eq(self, base: str, hpf: float, eq: list):
        """The bus's 6-band EQ: band 1 = high-pass (LCut), bands 2–6 from the given list,
        the rest flat."""
        send = self.xair.send
        send(f"{base}/eq/on", 1)
        bands = ([[X.EQ_LCUT, hpf, 0.0, 0.7]] if hpf else [[X.EQ_PEQ, 30.0, 0.0, 0.7]]) + list(eq)
        bands += [[X.EQ_PEQ, 1000.0, 0.0, 0.7]] * (6 - len(bands))
        for k, (typ, hz, g, q) in enumerate(bands[:6], start=1):
            send(f"{base}/eq/{k}/type", int(typ))
            send(f"{base}/eq/{k}/f", X.hz_to_eqf(hz))
            send(f"{base}/eq/{k}/g", X.eqgain_to_float(g))
            send(f"{base}/eq/{k}/q", X.q_to_float(q))

    def preset_scn(self) -> str:
        p = self.presets.get(self.mixer_preset or "") or self.presets["quad_sub"]
        return scn_text(p)

    def set_pan(self, param: str, value):
        if param == "algo" and value in ALGOS:
            self.pan["algo"] = value
        elif param == "rolloff":
            self.pan["rolloff"] = min(18.0, max(1.0, float(value)))
        elif param == "blur":
            self.pan["blur"] = min(1.0, max(0.01, float(value)))
        elif param == "ev_stereo" and value in spatial.EV_MODES:
            self.pan["ev_stereo"] = value
        elif param == "guard_focus":          # 1 = off .. 4 = level differences ×4
            self.pan["guard_focus"] = min(4.0, max(1.0, float(value)))
        elif param == "guard_speakers":
            self.pan["guard_speakers"] = int(min(16, max(0, int(value))))
        elif param == "guard_gap":
            self.pan["guard_gap"] = min(30.0, max(0.0, float(value)))
        elif param == "guard_max_send":       # 0 = no cap, otherwise -30..0 dB
            self.pan["guard_max_send"] = min(0.0, max(-30.0, float(value)))
        elif param == "guard_ev_rear":        # Everywhere: rear speakers this many dB down
            self.pan["guard_ev_rear"] = min(20.0, max(0.0, float(value)))
        elif param == "guard_mode" and value in ("manual", "adaptive"):
            self.pan["guard_mode"] = value
        elif param == "guard_protect":        # Adaptive: 0 = like Manual .. 1 = full extra focus
            self.pan["guard_protect"] = min(1.0, max(0.0, float(value)))
        else:
            return
        self._layout_changed()

    # one-tap phase guard settings, lightest first (Max send is left as it is)
    GUARD_PRESETS = {
        # worked out on the clean-share score: a moderate Gap alone can make things worse (it
        # moves the equal-level zone next to the quieter speakers), Focus with Speakers 2 does
        # not; Solo is always clean but a moving source jumps from speaker to speaker
        "off": {"guard_focus": 1.0, "guard_speakers": 0, "guard_gap": 0.0, "guard_ev_rear": 0.0},
        "light": {"guard_focus": 2.0, "guard_speakers": 2, "guard_gap": 0.0, "guard_ev_rear": 3.0},
        "medium": {"guard_focus": 3.0, "guard_speakers": 2, "guard_gap": 0.0, "guard_ev_rear": 6.0},
        "strong": {"guard_focus": 4.0, "guard_speakers": 2, "guard_gap": 0.0, "guard_ev_rear": 9.0},
        "solo": {"guard_focus": 1.0, "guard_speakers": 1, "guard_gap": 0.0, "guard_ev_rear": 9.0},
    }
    CLEAN_DB = 6.0       # "clean" = notches shallower than this

    def set_guard_preset(self, name: str):
        if name == "auto":                           # the preset Guard Auto picks for this layout
            name = self.guard_scores()["auto"]["pick"]
        p = self.GUARD_PRESETS.get(name)
        if p:
            self.pan.update(p)
            self._layout_changed()

    def guard_preset(self) -> str | None:
        """The preset the current settings match, if any."""
        for name, p in self.GUARD_PRESETS.items():
            if all(abs(float(self.pan.get(k, 0)) - v) < 1e-6 for k, v in p.items()):
                return name
        return None

    def _spk_dirs(self) -> list[tuple[float, float] | None]:
        """Each speaker's (aim, half beam) in radians, None for omni (Beam 0, a sub). Aim
        defaults to the centre, Beam to 90°, as on the map."""
        out = []
        for sp in self.speakers:
            beam = float(sp.get("beam", 90))
            if beam <= 0:
                out.append(None)
                continue
            if sp.get("aim") is not None:
                aim = math.radians(float(sp["aim"]))
            elif math.hypot(sp["x"], sp["y"]) < 1e-3:
                aim = math.pi / 2
            else:
                aim = math.atan2(-sp["y"], -sp["x"])
            out.append((aim, math.radians(beam) / 2))
        return out

    def _ear_table(self, step: int) -> list[list[tuple[float, float]]]:
        """For listener places on a 1/step grid inside the ring: (distance m, distance ÷ beam
        level) from each speaker. Amplitude = send / the second, timing from the first."""
        m, dirs = self.size_m / 2, self._spk_dirs()
        out = []
        for x in range(-step, step + 1):
            for y in range(-step, step + 1):
                if x * x + y * y > step * step:
                    continue
                ex, ey, row = x / step, y / step, []
                for sp, dr in zip(self.speakers, dirs):
                    d = max(0.5, math.hypot(ex - sp["x"], ey - sp["y"]) * m)
                    b = spatial.beam_gain(sp["x"], sp["y"], dr[0], dr[1], ex, ey) if dr else 1.0
                    row.append((d, d / b))
                out.append(row)
        return out

    def _clean_share(self) -> float:
        """Share (0..1) of listener places inside the ring × source places where a point source
        stays clean (comb notches < CLEAN_DB) with the current settings."""
        if len(self.speakers) < 2:
            return 1.0
        probe = self.probe_gains()["gains"]
        ears = self._ear_table(5)
        return 1.0 - sum(self._risk_of(g, ears) for g in probe) / len(probe)

    # Guard Auto: one preset judged over the kinds of sources a set has, not one clean %
    AUTO_WEIGHTS = {"point": 0.35, "blur": 0.25, "wide": 0.25, "everywhere": 0.15}
    AUTO_ORDER = ("off", "light", "medium", "strong", "solo")

    def _scene_scores(self) -> dict:
        """With the guard as set now: clean share (0..1) for a point source, a half-blurred
        one and a stereo pair (Width 0.5) anywhere on the field, an Everywhere source, and
        "motion" = how smoothly a source orbiting at radius 0.6 changes speakers (1 = glides,
        0 = jumps from speaker to speaker, as with Solo)."""
        if len(self.speakers) < 2:
            return {k: 1.0 for k in (*self.AUTO_WEIGHTS, "motion")}
        ears = self._ear_table(3)
        pts = [(x / 3, y / 3) for x in range(-3, 4) for y in range(-3, 4) if x * x + y * y <= 9]
        def clean(src) -> float:
            rows = []
            for x, y in pts:
                src.x, src.y = x, y
                src.tick(0)
                rows += self.source_gains(src)
            return 1.0 - sum(self._risk_of(g, ears) for g in rows) / len(rows)
        out = {}
        mono = Source(id=-1, name="auto", channels=[0])
        mono.spread = 0.0
        out["point"] = clean(mono)
        mono.spread = 0.5
        out["blur"] = clean(mono)
        wide = Source(id=-1, name="auto", channels=[0, 1])
        wide.spread, wide.width = 0.0, 0.5
        out["wide"] = clean(wide)
        ev = Source(id=-1, name="auto", channels=[0, 1])
        ev.glide, ev.everywhere = 0.0, True
        ev.tick(0)
        rows = self.source_gains(ev)
        out["everywhere"] = 1.0 - sum(self._risk_of(g, ears) for g in rows) / len(rows)
        mono.spread, jump, prev = 0.0, 0.0, None
        for k in range(481):                         # 0.75° steps around the circle
            a = 2 * math.pi * k / 480
            mono.x, mono.y = 0.6 * math.sin(a), 0.6 * math.cos(a)
            mono.tick(0)
            g = self.source_gains(mono)[0]
            if prev:
                jump = max(jump, sum(abs(u - v) for u, v in zip(g, prev)))
            prev = g
        # a smooth pan changes little per small step (even Focus ×4 stays near 0.15), a switch
        # (Solo) moves the whole level at once (~1.4) however small the step
        out["motion"] = min(1.0, max(0.0, 1.0 - (jump - 0.03) / 0.5))
        return {k: round(v, 3) for k, v in out.items()}

    def _guard_auto(self) -> dict:
        """Every preset (by hand) over the scenes: the weighted clean share, times up to 40 %
        less when moving sources jump. Pick = the lightest within 0.02 of the best total."""
        saved, scenes = dict(self.pan), {}
        try:
            for name in self.AUTO_ORDER:
                self.pan.update(self.GUARD_PRESETS[name], guard_mode="manual")
                sc = self._scene_scores()
                clean = sum(sc[k] * w for k, w in self.AUTO_WEIGHTS.items())
                sc["total"] = round(clean * (0.6 + 0.4 * sc["motion"]), 3)   # jumps cost up to 40 %
                scenes[name] = sc
        finally:
            self.pan.clear(); self.pan.update(saved)
        best = max(v["total"] for v in scenes.values())
        pick = next(n for n in self.AUTO_ORDER if scenes[n]["total"] >= best - 0.02)
        return {"pick": pick, "scenes": scenes}

    def guard_scores(self) -> dict:
        """Clean share for every preset and for the current settings ("now"). Cached until the
        speakers, panning or field size change."""
        key = self._layout_key()
        if getattr(self, "_scores_key", None) != key and not self._scores_settling(key):
            saved = dict(self.pan)
            scores = {}
            try:
                for name, p in self.GUARD_PRESETS.items():   # the presets as they are by hand
                    self.pan.update(p, guard_mode="manual")
                    scores[name] = round(self._clean_share(), 3)
            finally:
                self.pan.clear(); self.pan.update(saved)
            scores["now"] = round(self._clean_share(), 3)
            if self.pan.get("guard_mode") == "adaptive":    # what the same settings give without Adaptive
                try:
                    self.pan["guard_mode"] = "manual"
                    scores["manual"] = round(self._clean_share(), 3)
                finally:
                    self.pan.clear(); self.pan.update(saved)
            self._scores_key, self._scores = key, scores
            akey = self._risk_key()                  # the auto pick doesn't depend on the guard knobs
            if getattr(self, "_auto_key", None) != akey:
                self._auto, self._auto_key = self._guard_auto(), akey
        return {"scores": self._scores, "preset": self.guard_preset(), "auto": self._auto}

    def _layout_key(self) -> str:
        """Everything the probe gains and guard scores depend on: speaker places, panning, field size."""
        return json.dumps([[(sp["x"], sp["y"], sp.get("aim"), sp.get("beam")) for sp in self.speakers],
                           self.pan, self.size_m,
                           self.point_focus_db], sort_keys=True)

    SCORES_SETTLE = 0.35    # s: while a speaker or a panning knob is being dragged, keep the old scores

    def _scores_settling(self, key: str) -> bool:
        """True while the layout is still changing (a drag): the scores take ~35-50 ms on a Mac
        (several times that on a Raspberry Pi), too long to redo 20 times a second in the event
        loop. The old scores are shown meanwhile and recomputed once the layout rests."""
        if getattr(self, "_scores_key", None) is None:
            return False                             # the first scores are always computed
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return False                             # no loop (tests): compute right away
        now = loop.time()
        if key != getattr(self, "_settle_key", None):
            self._settle_key, self._settle_t = key, now
        wait = self._settle_t + self.SCORES_SETTLE - now
        if wait <= 0:
            return False
        if not getattr(self, "_settle_timer", False):
            self._settle_timer = True
            def rest():
                self._settle_timer = False
                self.version += 1                    # the next state() recomputes (or waits again)
            loop.call_later(wait + 0.01, rest)
        return True

    RISK_N = 13          # source risk map: RISK_N × RISK_N source places over the field
    ADAPT_STEPS = (0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0)   # extra Focus Adaptive may add (× Protection)
    ADAPT_SPREADS = (0.0, 0.5)                           # Adaptive's map for a point and a blurred source

    def _risk_key(self) -> str:
        """What the unguarded gains depend on: speaker places, panning without the guard
        knobs, field size."""
        pan = {k: v for k, v in self.pan.items() if not k.startswith("guard_")}
        return json.dumps([[(sp["x"], sp["y"], sp.get("aim"), sp.get("beam")) for sp in self.speakers],
                           pan, self.size_m,
                           self.point_focus_db], sort_keys=True)

    def _risk_base(self) -> dict:
        """Per risk-grid place and spread: the unguarded gains of a source there, and for every
        listener place (ears) the distance and arrival time from each speaker. Cached."""
        key = self._risk_key()
        if getattr(self, "_rbase_key", None) == key:
            return self._rbase
        n, ears = self.RISK_N, self._ear_table(3)
        probe = Source(id=-1, name="risk", channels=[0])
        probe.guard = False
        gains = {}
        for sp in self.ADAPT_SPREADS:
            probe.spread = sp
            row = []
            for j in range(n):
                for i in range(n):
                    probe.x, probe.y = -1 + 2 * i / (n - 1), -1 + 2 * j / (n - 1)
                    probe.tick(0)
                    row.append(self.source_gains(probe)[0])
            gains[sp] = row
        self._rbase, self._rbase_key = {"ears": ears, "gains": gains}, key
        return self._rbase

    def _risk_of(self, g, ears) -> float:
        """Share of the ears (_ear_table) that hear comb notches of CLEAN_DB or more: the
        same model as spatial.comb_depth_db, with the beams, distances precomputed."""
        lim = 10 ** (self.CLEAN_DB / 20)
        r_lim = (lim - 1) / (lim + 1)                # depth >= CLEAN_DB  <=>  a2/a1 >= r_lim
        bad = 0
        for row in ears:
            a1 = a2 = d1 = d2 = 0.0
            for v, (dq, eq) in zip(g, row):
                if v <= 0:
                    continue
                a = v / eq
                if a > a1:
                    a2, d2, a1, d1 = a1, d1, a, dq
                elif a > a2:
                    a2, d2 = a, dq
            if a2 > 0 and abs(d1 - d2) / 0.343 >= 0.05 and a2 / a1 >= r_lim:
                bad += 1
        return bad / len(ears)

    def _guarded(self, g, focus):
        ms = self.pan.get("guard_max_send", 0.0)
        return spatial.phase_guard(g, self.pan.get("guard_speakers", 0), self.pan.get("guard_gap", 0.0),
                                   ms if ms < 0 else None, focus)

    def _adapt_map(self) -> dict:
        """Adaptive: for each grid place (and spread), the extra Focus that gives the least comb
        risk there, trying only up to 3 × Protection and taking the smallest extra that is
        within 2 % of the best. So at every grid place Adaptive is never worse than Manual
        (more Focus is not always better: it can move the equal-level zone onto listeners).
        Cached; during a drag the old map is kept."""
        key = self._layout_key()
        have = getattr(self, "_adapt", None)
        if have is not None and (self._adapt_key == key or self._scores_settling(key)):
            return have
        base, prot = self.pan.get("guard_focus", 1.0), self.pan.get("guard_protect", 0.0)
        rb = self._risk_base()
        steps = [e for e in self.ADAPT_STEPS if e <= 3.0 * prot + 1e-9]
        out = {}
        for sp, row in rb["gains"].items():
            extra = []
            for g in row:
                risks = [self._risk_of(self._guarded(g, base + e), rb["ears"]) for e in steps]
                best = min(risks)
                extra.append(next(e for e, r in zip(steps, risks) if r <= best + 0.02))
            out[sp] = extra
        self._adapt, self._adapt_key = out, key
        return out

    def adapt_extra(self, x: float, y: float, spread: float) -> float:
        """Adaptive's extra Focus at a source place: bilinear between grid places and linear
        between the point and blurred maps, so a moving source's guard changes smoothly."""
        mp, n = self._adapt_map(), self.RISK_N
        fx = (spatial.clamp(x) + 1) / 2 * (n - 1)
        fy = (spatial.clamp(y) + 1) / 2 * (n - 1)
        i, j = min(n - 2, int(fx)), min(n - 2, int(fy))
        u, v = fx - i, fy - j
        def at(grid):
            a, b = grid[j * n + i], grid[j * n + i + 1]
            c, d = grid[(j + 1) * n + i], grid[(j + 1) * n + i + 1]
            return (a * (1 - u) + b * u) * (1 - v) + (c * (1 - u) + d * u) * v
        s0, s1 = self.ADAPT_SPREADS
        w = min(1.0, max(0.0, (spread - s0) / (s1 - s0)))
        return at(mp[s0]) * (1 - w) + at(mp[s1]) * w

    def risk_at(self, x: float, y: float) -> float:
        """Unguarded risk (0..1) of a point source at (x, y), bilinear between grid places."""
        grid, n = self.source_risk()["raw"], self.RISK_N
        fx = (spatial.clamp(x) + 1) / 2 * (n - 1)
        fy = (spatial.clamp(y) + 1) / 2 * (n - 1)
        i, j = min(n - 2, int(fx)), min(n - 2, int(fy))
        u, v = fx - i, fy - j
        a, b = grid[j * n + i], grid[j * n + i + 1]
        c, d = grid[(j + 1) * n + i], grid[(j + 1) * n + i + 1]
        return (a * (1 - u) + b * u) * (1 - v) + (c * (1 - u) + d * u) * v

    def source_risk(self) -> dict:
        """Source risk map for the UI: for a point source at each grid place, the share of the
        audience area with comb notches of CLEAN_DB or more. "raw" = the layout alone (guard
        off), "now" = with the guard as set (Adaptive included). Cached like the guard scores."""
        key = self._layout_key()
        if getattr(self, "_risk_now_key", None) != key and (
                getattr(self, "_risk_now", None) is None or not self._scores_settling(key)):
            rb = self._risk_base()
            row = rb["gains"][0.0]
            raw = [round(self._risk_of(g, rb["ears"]), 3) for g in row]
            if len(self.speakers) < 2:
                now = raw
            else:
                base = self.pan.get("guard_focus", 1.0)
                adapt = self.pan.get("guard_mode") == "adaptive" and self.pan.get("guard_protect", 0.0) > 0
                extra = self._adapt_map()[0.0] if adapt else [0.0] * len(row)
                now = [round(self._risk_of(self._guarded(g, base + e), rb["ears"]), 3)
                       for g, e in zip(row, extra)]
            self._risk_now, self._risk_now_key = {"n": self.RISK_N, "raw": raw, "now": now}, key
        return self._risk_now

    def probe_gains(self) -> dict:
        """Speaker levels for a mono source (Blur 0 and 0.5, phase guard on) at a grid of
        places over the field. Setup's phase map averages the comb depth over these, so it
        shows how clean the speaker layout is for a source anywhere, not just the current mix.
        Cached until the speakers, panning or field size change (state() is built up to 20×/s)."""
        key = self._layout_key()
        if getattr(self, "_probe_key", None) != key:
            self._probe, self._probe_key = self._probe_gains(), key
        return self._probe

    def _probe_gains(self) -> dict:
        pts = [(x / 3, y / 3) for x in range(-3, 4) for y in range(-3, 4) if x * x + y * y <= 9]
        probe = Source(id=-1, name="probe", channels=[0])
        out = []
        for spread in (0.0, 0.5):                    # a point and a half-blurred source
            probe.spread = spread
            for x, y in pts:
                probe.x, probe.y = x, y
                probe.tick(0)
                out.append([round(g, 3) for g in self.source_gains(probe)[0]])
        return {"pts": [[round(x, 3), round(y, 3)] for x, y in pts] * 2, "gains": out}

    def source_gains(self, s: Source) -> list[list[float]]:
        pts = [(sp["x"], sp["y"]) for sp in self.speakers]
        # a point source (Spread 0) stays in its own corner: DBAP gets steeper the smaller the
        # spread – Rolloff + focus at Spread 0, plain Rolloff at Spread 1
        roll = self.pan["rolloff"] + self.point_focus_db * (1.0 - min(1.0, max(0.0, s.eff_spread)))
        placed = [spatial.gains(x, y, pts, self.pan["algo"], roll,
                                self.pan["blur"], s.eff_spread) for x, y in s.points()]
        if s.guard:
            focus = self.pan.get("guard_focus", 1.0)
            prot = self.pan.get("guard_protect", 0.0) if self.pan.get("guard_mode") == "adaptive" else 0.0
            foci = ([focus + self.adapt_extra(x, y, s.eff_spread) for x, y in s.points()]
                    if prot > 0 and len(pts) > 1 else [focus] * len(placed))
            placed = [self._guarded(g, f) for g, f in zip(placed, foci)]
        e = s.ev
        if e <= 0 or not pts:
            return placed
        mode = self.pan.get("ev_stereo") if self.pan.get("ev_stereo") in spatial.EV_MODES else "side"
        use = [k for k, sp in enumerate(self.speakers) if sp.get("ev", True)] or list(range(len(pts)))
        sub = spatial.everywhere_gains([pts[k] for k in use], len(placed), mode)
        every = [[0.0] * len(pts) for _ in placed]
        for row, srow in zip(every, sub):
            for k, g in zip(use, srow):
                row[k] = g
        rear = self.pan.get("guard_ev_rear", 0.0) if s.guard else 0.0
        if rear > 0:
            # precedence: the front leads, the rear only fills in, so the two never
            # arrive at the same level (less combing between front and rear)
            k = 10 ** (-rear / 20)
            for row in every:
                p0 = sum(v * v for v in row)
                row[:] = [v * (k if pts[i][1] < 0 else 1.0) for i, v in enumerate(row)]
                p1 = sum(v * v for v in row)
                if p1 > 1e-12:
                    row[:] = [v * math.sqrt(p0 / p1) for v in row]
        # equal-power blend between playing in place and playing everywhere
        return [[math.sqrt((1 - e) * a * a + e * b * b) for a, b in zip(gp, ge)]
                for gp, ge in zip(placed, every)]

    # ------------------------------------------------------------------ helpers
    def source(self, sid: int) -> Source | None:
        return self.sources[sid] if 0 <= sid < len(self.sources) else None

    def _source_by_channel(self, ch: int) -> Source | None:
        for s in self.inputs():
            if s.channels and s.channels[0] == ch:
                return s
        return None

    def _notify(self, sid, param, value, origin):
        if sid is None:
            self.version += 1                       # something global: the UI gets the whole state
        else:
            self.src_dirty.add(sid)                 # one source's parameter: only that source is sent
            self.src_seq += 1
        for fn in self.listeners:
            try:
                fn(sid, param, value, origin)
            except Exception:
                log.exception("Listener error")

    def meters_ui(self) -> dict | None:
        """The speaker buses' real levels (dBFS) from the mixer, in speaker order."""
        v = self.meter_vals
        if not v:
            return None
        def at(bus):
            i = X.xair_meter_index(bus) if bus else None
            return round(v[i], 1) if i is not None and i < len(v) else None
        def ch(c):
            return v[c - 1] if 1 <= c <= min(16, len(v)) else -90.0
        def rtn(n):                                 # FX return n (1-4) L/R, after the aux L/R pair
            i = X.XAIR_METER_RTN0 + 2 * (n - 1)
            return max(v[i], v[i + 1]) if 1 <= n <= 4 and i + 1 < len(v) else -90.0
        def lvl(s):
            if s.kind == "fx":
                return rtn(s.channels[0]) if s.channels else -90.0
            return max([ch(c) for c in s.channels] or [-90.0])
        spk = [at(sp["bus"]) for sp in self.speakers]
        pre, out = self._master_split(spk)
        return {"type": "meters", "spk": spk,
                "sub": at(self.sub_bus),
                # the master section: "mix" = the loudest speaker mix before the master fader
                # (what the sources sum to), "out" = the loudest after it; per speaker in "pre"
                "pre": pre, "mix": _loudest(pre), "out": _loudest(out),
                # the source's level: an input pre-fader (the louder side of a stereo source), an FX return's own meter
                "src": [round(lvl(s), 1) for s in self.sources]}

    def _master_split(self, spk: list) -> tuple[list, list]:
        """Each speaker's meter split around the master: (before the master fader, after it).
        Buses 1–6 meter before their fader (master + trim sits there); Main L/R meters after it."""
        pre, out = [], []
        m = self.master
        for sp, v in zip(self.speakers, spk):
            if v is None:
                pre.append(None)
                out.append(None)
                continue
            if sp["bus"] in (X.MAIN_L, X.MAIN_R):
                # after the master: take it back out (nothing to read while muted or fully down)
                p = None if self.master_mute or m <= -80 else min(0.0, v - m)
                pre.append(None if p is None else round(max(-90.0, p), 1))
                out.append(v)
                continue
            g = m + float(sp.get("trim", 0.0)) + self.ab_trim.get(sp["bus"], 0.0)
            pre.append(v)
            out.append(-90.0 if self.master_mute else round(max(-90.0, min(0.0, v + g)), 1))
        return pre, out

    # --------------------------------------------------------------- start
    async def start(self):
        self.xair.on_message = self._on_osc
        self.xair.meters = self.profile.get("name") == "XR18"
        await self.xair.start()
        asyncio.create_task(self._loop())
        asyncio.create_task(self._live_saver())

    def _setup_mixer(self):
        """Basic channel settings. Run every time the connection comes up."""
        if not self.local:                           # this computer: its own lines (configure, audio)
            log.info("%s connected – sending EQ, routing and bus levels", self.mixer_name)
        self._sent.clear()
        self._read_fx()
        for s in self.sources:
            self._setup_source(s)
        if self.has_fx:                              # FX returns EntropyMix doesn't use stay muted
            used = {s.channels[0] for s in self.sources if s.kind == "fx"}
            for k in range(1, self.MAX_FX + 1):
                if k not in used:
                    self.xair.send(f"/rtn/{k}/mix/on", 0)
        if self.mixer_configured or self._configuring:
            self._clear_foreign()
        self._send_master()
        # in normal mode the send levels rely on post-fader sends: check what the mixer has
        self.tap_pre, self.linked = set(), set()
        self._verify_config()

    def _clear_foreign(self):
        """Full mixer state, not only our own strips: whatever the XR18's earlier scene left
        must not reach the speakers. Channels, the aux input and FX returns that no source
        uses are muted, taken off Main L/R and their bus and FX sends closed; our own strips
        lose sends to buses that aren't speakers, sub or booth, and leave DCAs and mute
        groups. Runs at Configure and on every reconnect once the mixer is configured."""
        if not self.can_fx:
            return
        send = self.xair.send
        ours = {self.addr(s, ch) for s in self.sources for ch in s.channels}
        guests = {f"/ch/{c:02d}" for c in self.guests()}
        keep = {b for b in self.speaker_buses if 1 <= b <= self.max_buses} | \
            {b for b in (self.sub_bus, self.booth_bus) if b}
        strips = [f"/ch/{c:02d}" for c in range(1, self.max_channels + 1)] + \
            ["/rtn/aux"] + [f"/rtn/{k}" for k in range(1, self.MAX_FX + 1)]
        for p in strips:
            if p in guests and p not in ours:
                continue                             # another app's channel: _apply_guests routes it
            if p in ours:
                for bus in range(1, self.max_buses + 1):
                    if bus not in keep:
                        send(f"{p}/mix/{bus:02d}/level", 0.0)
                        self._sent.pop(f"{p}/mix/{bus:02d}/level", None)
                send(f"{p}/grp/dca", 0)
                send(f"{p}/grp/mute", 0)
                continue
            send(f"{p}/mix/on", 0)
            send(f"{p}/mix/lr", 0)
            self._foreign_muted.add(p)
            sends = range(1, self.max_buses + 1 + (self.MAX_FX if p.startswith("/ch/") else 0))
            for bus in sends:
                send(f"{p}/mix/{bus:02d}/level", 0.0)
        for k in range(1, 5):                        # no mute group left engaged
            send(f"/config/mute/{k}", 0)
        self._apply_guests()

    def guests(self) -> dict:
        """{channel: (bus, name)} that other apps play on, from local/guest-channels.json
        ({"invisible-wall": {"channels": {"9": {"bus": 1, "name": "IW FL"}, ...}}}). A channel one of
        our own sources uses stays ours."""
        try:
            data = json.loads(self.guests_path.read_text())
        except (OSError, ValueError):
            return {}
        ours = {ch for s in self.sources if s.kind != "fx" for ch in s.channels}
        out = {}
        for app in data.values():
            for c, v in ((app or {}).get("channels") or {}).items():
                try:
                    c, bus = int(c), int(v["bus"])
                except (KeyError, TypeError, ValueError):
                    continue
                if 1 <= c <= self.max_channels and c not in ours:
                    out[c] = (bus, str(v.get("name") or "")[:12])
        return out

    def _apply_guests(self):
        """Each guest channel: its own USB return, on, fader 0 dB, sent at 0 dB (post fader) only to
        its speaker's bus (101/102 = Main L/R, panned hard), unlinked, off Main L/R otherwise."""
        if not (self.can_fx and self.xair.connected):
            return
        send = self.xair.send
        g = self.guests()
        for c, (bus, name) in g.items():
            p = f"/ch/{c:02d}"
            self._foreign_muted.discard(p)
            send(f"{p}/config/rtnsrc", c - 1)            # 0-17 = USB 1-18
            send(f"{p}/preamp/rtnsw", 1)
            if name:
                send(f"{p}/config/name", name)
            pair = c - 1 if c % 2 == 0 else c
            if pair + 1 <= self.max_channels:
                send(f"/config/chlink/{pair}-{pair + 1}", 0)
            send(f"{p}/mix/on", 1)
            send(f"{p}/mix/fader", X.db_to_fader(0.0))
            main = bus in (101, 102)
            send(f"{p}/mix/lr", 1 if main else 0)
            if main:
                send(f"{p}/mix/pan", 0.0 if bus == 101 else 1.0)
            for b in range(1, self.max_buses + 1):
                send(f"{p}/mix/{b:02d}/level", X.db_to_fader(0.0) if b == bus else 0.0)
                if b == bus:
                    send(f"{p}/mix/{b:02d}/tap", X.XAIR_TAP_POST)
            for k in range(1, self.MAX_FX + 1):           # no FX on them
                send(f"{p}/mix/{self.max_buses + k:02d}/level", 0.0)
        if g:
            log.info("guest channels routed: %s", ", ".join(f"{c}→{'LR' if b > 100 else 'AUX %d' % b}" for c, (b, _n) in g.items()))

    def _schedule_verify(self, delay: float = 1.5):
        try:
            asyncio.get_running_loop().call_later(delay, self._verify_config)
        except RuntimeError:
            pass

    def _verify_config(self):
        """Ask the XR18 how its links and speaker-send taps are set. Linked channels copy
        each other's sends (L and R overwrite each other, the source spreads everywhere and
        send levels flicker); pre-fader taps ignore the faders. Replies land in _on_osc."""
        if self.profile["name"] != "XR18" or not self.xair.connected:
            return
        for a in (1, 3, 5):
            self.xair.send(f"/config/buslink/{a}-{a + 1}")
        for a in sorted({c if c % 2 else c - 1 for s in self.inputs() for c in s.channels}):
            self.xair.send(f"/config/chlink/{a}-{a + 1}")
        if self.has_fx:                          # FX sends set on the mixer: show them
            for s in self.inputs():
                if s.channels and s.kind == "in":
                    for bus in (7, 8, 9, 10):
                        self.xair.send(f"/ch/{s.channels[0]:02d}/mix/{bus:02d}/level")
        if not self.main_mode:
            for s in self.inputs():
                for ch in s.channels:
                    for bus in self.speaker_buses:
                        if 1 <= bus <= 6:
                            self.xair.send(f"/ch/{ch:02d}/mix/{bus:02d}/tap")

    def _setup_source(self, s: Source):
        self._send_identity(s)
        self._send_usb(s)
        eq_owned = bool(s.owned & {"eq_low", "eq_mid", "eq_high"}) and s.kind == "in"
        for ch in s.channels:
            p = self.addr(s, ch)
            if s.kind == "fx":
                if not self.main_mode:               # Main L/R mode: fader + pan are the L/R pair
                    self.xair.send(f"{p}/mix/fader", 0.75)
                self.xair.send(f"{p}/mix/on", 1)
                self.xair.send(f"{p}/mix/lr", int(self.main_mode))   # never into a sub fed from Main
                self.xair.send(f"/fxsend/{ch}/mix/on", 1)            # the send bus into the effect:
                self.xair.send(f"/fxsend/{ch}/mix/fader", 0.75)      # open at 0 dB
                continue
            if eq_owned:                             # EQ bands are ours only once we have touched them
                self.xair.send(f"{p}/eq/on", 1)
                for band, typ, hz in ((1, X.EQ_LSHV, EQ_LOW_HZ), (2, X.EQ_PEQ, EQ_MID_HZ),
                                      (3, X.EQ_HSHV, EQ_HIGH_HZ)):
                    self.xair.send(f"{p}/eq/{band}/type", typ)
                    self.xair.send(f"{p}/eq/{band}/f", X.hz_to_eqf(hz))
                    self.xair.send(f"{p}/eq/{band}/q", X.q_to_float(0.7))
            self.xair.send(f"{p}/mix/lr", int(self.assign_lr or self.main_mode))
            if p in self._foreign_muted:             # muted as a stray channel, now a source of ours
                self._foreign_muted.discard(p)
                self.xair.send(f"{p}/mix/on", 0 if s.mute else 1)
            if not self.main_mode:
                # ask for the current fader and mute so the program takes over the mixer's state
                # (in Main L/R mode the faders are the program's, restored from live.json)
                self.xair.send(f"{p}/mix/fader")
                self.xair.send(f"{p}/mix/on")
        clean = s.kind == "in" and self.can_fx
        for param in ("trim", "eq_low", "eq_mid", "eq_high", "filter") + FX_SENDS:
            # FX sends are always EntropyMix's: an old send left on the mixer can't leak in
            if param in s.owned or (clean and param in FX_SENDS):
                self._send_strip(s, param, force=True)
        if clean:
            for ch in s.channels:                    # no insert effects left from earlier use
                self.xair.send(f"/ch/{ch:02d}/insert/on", 0)
        self._send_strip(s, "cue", force=True)

    # ------------------------------------------------------------- muutokset
    # ------------------------------------------------------------- low latency
    MIN_FLUSH = 1 / 60

    def _kick(self, *sources: Source):
        """Marks the sources to be sent on the event loop's very next round. Several changes
        in the same round go out as one, and the rate is capped at about 60 Hz so the
        mixer doesn't choke on messages."""
        for s in sources:
            self._dirty.add(s.id)
        if self._flush_scheduled:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return                                   # no loop (tests): the 30 Hz loop takes care of it
        self._flush_scheduled = True
        delay = max(0.0, self._flush_at + self.MIN_FLUSH - loop.time())
        loop.call_later(delay, self._flush)

    def _flush(self):
        self._flush_scheduled = False
        loop = asyncio.get_running_loop()
        self._flush_at = loop.time()
        ids, self._dirty = self._dirty, set()
        for sid in ids:
            s = self.source(sid)
            if not s:
                continue
            s.xf_gain = self.xf_gain(s)
            s.tick(0)
            self._send_spatial(s)

    def set_param(self, sid: int, param: str, value, origin: str = "ui", glide: bool | None = None):
        s = self.source(sid)
        if glide is None:
            glide = origin == "scene"
        if s and param == "motion" and value == "off" and origin != "scene":
            s.freeze_motion()                      # stopped by hand: it stays where it is (a scene sets its own place)
        if s and param == "motion" and value != "off" and s.motion == "off" and origin != "scene":
            self._auto_home(s)                     # starts to move: where it was is home for Return
        if s and s.shot and origin != "engine":     # something else takes the place over: the gesture ends
            if param in ("x", "y") or (param in ("rotation", "width", "spread") and s.shot["kind"] == "bloom"):
                s.drop_shot()                      # a drag / scene sets the place itself (Width goes on under a moving gesture)
            elif param in ("motion", "everywhere"):
                self._bake_shot(s, origin)         # carries on from where the sound is now
        if s and param in ("x", "y") and origin != "engine":
            s.away = False
            self._call_off(s)
        if not s or not s.set(param, value, glide=glide):
            return
        if param in OWNABLE and origin != "xr18":
            s.owned.add(param)
        if param in STRIP_PARAMS:
            self._send_strip(s, param)
        if param in ("x", "y", "width", "rotation", "spread", "fader", "mute", "xf",
                     "entry", "entry_x", "entry_y", "bloom", "everywhere", "spread_lr", "guard"):
            self._kick(s)
        if param in ("x", "y", "width", "rotation", "spread", "motion", "motion_size", "motion_dir", "spread_lr",
                     "fader", "entry", "entry_x", "entry_y", "bloom"):
            s.tick(0)
        self._notify(sid, param, getattr(s, param), origin)

    # ------------------------------------------------------------- crossfader
    XF_CURVES = ("smooth", "dipless", "cut")

    def go(self, ease_beats: float, fn, sids=()) -> float:
        """Starts a preset now (fn) and eases it in: the touched sources blend from where they
        were and a new In / Out speeds up gently over at least ease_beats (less half a beat),
        landing on a bar line of the tempo clock. 0 = a hard start. Returns the landing beat."""
        if ease_beats <= 0:
            fn()
            return self.beats
        was = {i: (s.eff_x, s.eff_y, s.eff_rot) for i, s in enumerate(self.sources) if i in sids}
        fn()
        b1 = math.ceil((self.beats + ease_beats - 0.5) / 4 - 1e-9) * 4
        for i, (x, y, rot) in was.items():
            s = self.sources[i]
            sb = self._src_beats.get(s.id, self.beats)     # its own deck's clock, which it is moved by
            s._beat = sb
            s.blend = None                         # this ease carries it instead
            s.ease = {"b0": sb, "b1": sb + b1 - self.beats, "x": x, "y": y, "rot": rot}
            if s.tr:
                s.tr["ramp"] = [b1 - self.beats, b1 - self.beats]
        self.motion_seq += 1
        return b1

    def transition(self, sid: int, direction: str, style: str = "stage", beats: float = 64,
                   reach: float = 1.0, floor_db: float = -90.0, origin: str = "ui"):
        """Timed In / Out (see Source.start_transition); "hold" = stop where it is, "stop" = home at once."""
        s = self.source(sid)
        if not s:
            return
        if direction == "stop":
            s.stop_transition()
        elif direction == "hold":                  # stop it where it is: no jump in place or level
            s.hold_transition()
        else:
            self._call_off(s)
            if s.grab:
                self.let_go(s.id, "stay", s.grab["who"], origin)
            self._bake_shot(s, origin)             # an In / Out takes over from where the gesture is
            if not s.tr and s.motion == "off":
                self._auto_home(s)
            if not s.start_transition(direction, style, beats, reach, floor_db):
                return
        self._kick(s)
        self.motion_seq += 1

    # ------------------------------------------------------------- hold and return
    def _auto_home(self, s: Source):
        """Where it is now is home, unless it was only left here by Hold or a hand."""
        if not s.home or not (s.home.get("pinned") or s.away):
            s.capture_home()
            self._notify(s.id, "home", s.home, "engine")

    def hold(self, sid: int | None = None, origin: str = "ui"):
        """Stops motion, a running In / Out and a preset's ease where the sound is now.
        Place and level stay exactly as they are. sid None = every source."""
        for s in ([self.source(sid)] if sid is not None else list(self.sources)):
            if not s:
                continue
            self._call_off(s)
            if s.grab:                             # held by a hand somewhere: it stays where the hand has it
                self._keep_gesture(s.let_go(home=False), s)
                s.away = True
            moving = s.motion != "off"
            s.away |= bool(moving or s.shot)
            if moving:
                s.freeze_motion()                  # stays where the motion had it (also from a scene)
            self._bake_shot(s, origin)             # a gesture stops where it is and won't come back by itself
            if moving:
                self.set_param(s.id, "motion", "off", origin=origin)
            if s.tr and not s.tr.get("held"):
                s.hold_transition()
            s.ease = None
            self._kick(s)
        self.motion_seq += 1

    def _bake_shot(self, s: Source, origin: str):
        if s.shot:
            s.bake_shot()
            for k in ("x", "y", "width", "spread"):
                self._notify(s.id, k, getattr(s, k), origin)

    # ------------------------------------------------------------- one-shot gestures
    def shot(self, sid: int, kind: str = "arc", beats: float = 16, size: float = 0.8,
             side: int = 0, origin: str = "ui", on_bar: bool = False, instead: bool = False) -> str | None:
        """Starts a one-shot gesture that comes back to where it started by itself (beats include
        the way back, at the tempo of this moment). on_bar: it waits for the next bar. instead: it
        takes over from a gesture that is running. Place, home, fader, mute, EQ and the In / Out
        level are never touched. Returns why it can't start (None = started)."""
        s = self.source(sid)
        if not s:
            return "no_source"
        why = self._why_not(s, kind, instead)
        if why:
            return why
        return self._begin(s, lambda: s.start_shot(kind, beats, self.source_bpm(s)[0] / 60.0, size, side),
                           {"kind": kind, "beats": float(beats), "instead": instead}, on_bar)

    @staticmethod
    def _why_not(s: Source, kind: str, instead: bool) -> str | None:
        why = s.shot_refusal(kind)
        return None if why == "running" and instead and s.shot["kind"] != "bloom" else why

    def _begin(self, s: Source, start: Callable[[], bool], what: dict, on_bar: bool) -> str | None:
        """Starts a gesture now, or on the source's next bar when asked and the bar is known."""
        self._call_off(s)
        if on_bar:
            left = self.beats_to_bar(s)
            if left is None:
                return "no_bar"                    # nobody has said where the bar begins: never guessed
            self.waiting[s.id] = dict(what, start=start, at=self._src_beats.get(s.id, self.beats) + left)
            self._notify(s.id, "wait", what["kind"], "engine")
            return None
        if not s.tr and s.motion == "off" and not s.shot:
            self._auto_home(s)                     # a later Return goes back to where it started
        s.ease = None
        if what.get("instead"):
            s.turn_home()
        if not start():
            return "refused"
        self._kick(s)
        self.motion_seq += 1
        self._notify(s.id, "shot", what["kind"], "engine")
        return None

    def _call_off(self, s: Source):
        """Whatever was waiting to start on this source won't."""
        if self.waiting.pop(s.id, None):
            self._notify(s.id, "wait", None, "engine")

    def _start_waiting(self, s: Source, sb: float):
        w = self.waiting.get(s.id)
        if not w or sb < w["at"]:
            return
        del self.waiting[s.id]
        late = max(0.0, sb - w["at"])              # the loop looks 30 times a second: catch up what was missed
        if not self._why_not(s, w["kind"], w.get("instead", False)) and self._begin(s, w["start"], w, False) is None and s.shot:
            s.shot["u"] += late * (s.shot["bps"] / (self.source_bpm(s)[0] / 60.0)) / s.shot["beats"]
        self._notify(s.id, "wait", None, "engine")

    def size_shot(self, sid: int, size: float):
        """The running gesture's Size, on its way."""
        s = self.source(sid)
        if s and s.size_shot(size):
            self._notify(sid, "shot", s.shot["kind"], "ui")

    # ------------------------------------------------------------- in the hand
    def grab(self, sid: int, x: float, y: float, who=None, now: float | None = None) -> str | None:
        """A hand picks the sound up: from here it follows the hand. Its own place, level, mute and
        EQ are not touched. Returns why not (None = held)."""
        s = self.source(sid)
        if not s:
            return "no_source"
        if s.tr:
            return "in_out"                        # it is out, or on its way: In / Out has the place
        if self.test:
            return "test"
        self._call_off(s)
        if s.motion == "off" and not s.grab and not s.shot:
            self._auto_home(s)
        ev = s.everywhere
        now = time.monotonic() if now is None else now
        if not (math.isfinite(x) and math.isfinite(y)):
            return "no_place"
        s.start_grab(x, y, who, now)
        if ev:                                     # it played everywhere: pulled out into the hand
            self.set_param(sid, "everywhere", False, "engine", glide=True)
            s.grab["ev"] = True
        self._kick(s)
        self._notify(sid, "grab", True, "ui")
        return None

    def grab_move(self, sid: int, x: float, y: float, who=None, now: float | None = None):
        s = self.source(sid)
        if not s or not s.grab or s.grab["who"] != who:
            return                                 # let go already, or in another hand: too late
        x, y = float(x), float(y)
        if not (math.isfinite(x) and math.isfinite(y)):
            return
        s.follow_hand(time.monotonic() if now is None else now)
        s.grab["to"] = spatial.clamp_disk(spatial.clamp(x), spatial.clamp(y))
        self._kick(s)

    def let_go(self, sid: int, how: str = "home", who=None, origin: str = "ui"):
        """The hand opens. "home": the sound glides back to its own place (and to the motion it
        had); "stay": it stays here, as after Hold; "loop": it goes on repeating what the hand did."""
        s = self.source(sid)
        if not s or not s.grab or s.grab["who"] != who:
            return
        ev = s.grab.get("ev")
        g = s.let_go(home=how != "stay")
        self._keep_gesture(g, s)
        if how == "stay":
            s.away = True
            if s.motion != "off":
                self._to_rest(s, origin)
            for k in ("x", "y"):
                self._notify(sid, k, getattr(s, k), origin)
        elif how == "loop" and g:
            c, last = gesture.closed(g), self.last_gesture
            beats, bps = self._trace_len(s, c["secs"], bool(last and last.get("beats")))
            s.shot = None
            s.start_trace(c, beats, bps, loop=True, u=c["joins"])
        elif ev:
            self.return_home(sid, origin)
        self._kick(s)
        self.motion_seq += 1
        self._notify(sid, "grab", False, origin)

    def _to_rest(self, s: Source, origin: str):
        """The motion under a hand ends, and the source's own place is where the hand left it."""
        x, y = s.x, s.y
        s.motion = "off"
        s.blend, s.soft, s._mvel = None, {}, (0.0, 0.0, 0.0)
        s.x, s.y = x, y
        s._mpos = (x, y, s.g("rotation"))
        self._notify(s.id, "motion", "off", origin)

    def drop_hands(self, who):
        """A page is gone (closed, or the network cut): what it held glides home."""
        for s in self.sources:
            if s.grab and s.grab["who"] == who:
                self.let_go(s.id, "home", who)

    def _keep_gesture(self, g: dict | None, s: Source):
        if g:
            bpm, src = self.source_bpm(s)
            self.last_gesture = dict(g, beats=gesture.to_beats(g["secs"], bpm) if src != "tap" else None, name="")
            self._notify(None, "gesture", None, "ui")

    def _trace_len(self, s: Source, secs: float, musical: bool) -> tuple[float, float]:
        """(beats, beats a second) for a gesture this long: whole beats when the tempo is known."""
        bpm = self.source_bpm(s)[0]
        return (gesture.to_beats(secs, bpm), bpm / 60.0) if musical else (secs, 1.0)

    def play_gesture(self, sid: int, index: int = -1, loop: bool = False, on_bar: bool = False,
                     instead: bool = False) -> str | None:
        """Plays a kept gesture (index), or the newest one (-1), on any source."""
        s = self.source(sid)
        g = self.last_gesture if index < 0 else self.gestures[index] if index < len(self.gestures) else None
        if not s or not g:
            return "no_source" if not s else "no_gesture"
        why = self._why_not(s, "trace", instead)
        if why:
            return why
        c = gesture.closed(g) if loop else g
        musical = bool(g.get("beats"))
        beats, bps = self._trace_len(s, c["secs"], musical)
        if musical and not loop:
            beats = g["beats"]
        return self._begin(s, lambda: s.start_trace(c, beats, bps, loop), {"kind": "trace", "beats": beats, "instead": instead}, on_bar)

    def keep_gesture(self, name: str = ""):
        """Keeps the newest gesture. The list is short and never drops one by itself."""
        g = gesture.load(dict(self.last_gesture or {}, name=name))
        if g and len(self.gestures) < gesture.MAX_KEPT:
            self.gestures = self.gestures + [g]
            self.last_gesture = None
            self._notify(None, "gesture", None, "ui")

    def remove_gesture(self, index: int):
        if 0 <= index < len(self.gestures):
            self.gestures = self.gestures[:index] + self.gestures[index + 1:]
            self._notify(None, "gesture", None, "ui")

    # ------------------------------------------------------------- where the bar begins
    # A tempo says how fast, not where the 1 is. The 1 is only known when someone says so (tap
    # "1" on the first beat) or when this computer plays a loop it made itself. It is forgotten
    # as soon as the deck stops, another track comes in or the tempo's source changes.
    ONE_BPM_JUMP = 0.04

    def set_one(self):
        """Now is the first beat of a bar, for every source at the leading tempo."""
        lead = self.bpm
        for s in self.inputs() + [s for s in self.sources if s.kind == "fx"]:
            bpm, src = self.source_bpm(s)
            if abs(bpm - lead) / lead > 0.002:
                continue                           # another tempo: its bars are elsewhere
            at = self._src_beats.get(s.id, self.beats)
            f = self._file_pos(s)
            if f:                                  # its own file: remembered by the place in the file
                self.local.host.set_one(f[0], f[1])
            self._one[s.id] = {"at": at, "bpm": bpm, "src": "you", "from": (self.tempo_src, self.tempo_from)}
        self._notify(None, "one", None, "ui")

    def _file_pos(self, s: Source) -> tuple[int, float] | None:
        """(deck, seconds into its file or loop now), when this computer plays it."""
        if not self.local or s.kind != "in" or not s.channels or s.channels[0] % 2 == 0:
            return None
        n = (s.channels[0] + 1) // 2
        pos = getattr(self.local.host, "position", lambda n: None)(n)
        return None if pos is None else (n, pos)

    def _watch_one(self, s: Source, bpm: float, sb: float):
        """Is it still known where this source's bars begin?"""
        f = self._file_pos(s)
        if f:
            one = self.local.host.one(f[0])
            if one is None:
                self._one.pop(s.id, None)
            else:                                  # exactly where the player is, whatever happened before
                self._one[s.id] = {"at": sb - (f[1] - one) * bpm / 60.0, "bpm": bpm, "src": "file", "from": None}
            return
        o = self._one.get(s.id)
        if not o:
            return
        n = next((i for i, x in enumerate(self.inputs()) if x is s), -1)
        stopped = 0 <= n < len(self.deck_play) and n < len(self.deck_bpm) and self.deck_bpm[n] and not self.deck_play[n]
        if o["src"] == "file" or stopped or o["from"] != (self.tempo_src, self.tempo_from) \
                or abs(bpm - o["bpm"]) / o["bpm"] > self.ONE_BPM_JUMP:
            del self._one[s.id]
            if s.id in self.waiting:               # better not at all than on the wrong beat
                self._call_off(s)
            return
        o["bpm"] = bpm                             # a tempo ridden slowly is still the same track

    def bar_beat(self, s: Source) -> float | None:
        """How far into the bar the source is, 0..4, None = not known."""
        o = self._one.get(s.id)
        return None if not o else (self._src_beats.get(s.id, self.beats) - o["at"]) % 4.0

    def beats_to_bar(self, s: Source) -> float | None:
        b = self.bar_beat(s)
        if b is None:
            return None
        return 4.0 - b if 4.0 - b > 0.2 else 8.0 - b      # a bar that begins this instant is already missed

    def bars_ui(self) -> list:
        out = []
        for s in self.sources:
            b = self.bar_beat(s)
            out.append(None if b is None else [round(b, 3), round(self.source_bpm(s)[0], 2), self._one[s.id]["src"]])
        return out

    # ------------------------------------------------------------- the show lock
    # What a performance needs. Everything else (routing, speakers, inputs, tests, files, the
    # mixer itself) is refused here, whichever page or program asks.
    SHOW_OK = frozenset(("show", "pin", "set", "transition", "go", "master", "master_mute", "xfade", "shot", "shot_size",
                         "grab", "move", "let_go", "gesture_play", "gesture_keep", "gesture_remove", "one", "hold",
                         "return", "home_set", "scene_load", "scene_save", "bpm", "tap", "fx_amount", "fx_beats",
                         "rotate_all", "fav_add", "fav_remove", "profile"))
    SHOW_NOT_SET = frozenset(("name", "trim"))

    def set_show(self, on: bool):
        """The show lock. While it is on, only the performance itself can be changed, no test sound
        starts, a Mixxx deck that goes missing is silent (not its sample), and a mixer that comes
        back after a cut gets only our sounds' places and the master, not a whole new setup."""
        on = bool(on)
        if on == self.show:
            return
        self.show = on
        if on and self.test:
            self.set_test(None, None)
        self._tell_strict()
        log.info("Show lock %s", "on" if on else "off")
        self._notify(None, "show", on, "ui")

    def _tell_strict(self):
        host = self.local.host if self.local else None
        if host is not None and getattr(host, "strict", self.show) != self.show:
            host.set_strict(self.show)

    def show_refuses(self, m: dict) -> bool:
        """Is this message refused because a show is on?"""
        t = m.get("type")
        return self.show and (t not in self.SHOW_OK or (t == "set" and m.get("param") in self.SHOW_NOT_SET)
                              or (t == "go" and any(self.show_refuses(x) for x in m.get("msgs", []) if isinstance(x, dict))))

    def _rejoin(self):
        """The mixer answers again during a show. Its routing, EQ, preamps, other channels and
        speaker levels are left exactly as they are; it gets our master and mute, and the main loop
        sends our sounds' places. Faders and mutes are asked, not told."""
        log.info("Mixer back during a show – places and master only")
        self._sent.clear()
        self._read_fx()
        for s in self.sources:
            if s.kind == "in" and not self.main_mode:
                for ch in s.channels:
                    self.xair.send(f"{self.addr(s, ch)}/mix/fader")
                    self.xair.send(f"{self.addr(s, ch)}/mix/on")
        self._send_master()
        self._verify_config()

    def _come_back_softly(self):
        """After a cut the sounds glide from where they were last heard, not jump to where the
        motion has got to meanwhile."""
        for s in self.sources:
            was = self._last_ok.get(s.id)
            if was and math.hypot(was[0] - s.eff_x, was[1] - s.eff_y) > 0.02:
                sb = self._src_beats.get(s.id, self.beats)
                s._beat, s.blend = sb, None
                s.ease = {"b0": sb, "b1": sb + 4, "x": was[0], "y": was[1], "rot": was[2]}

    # ------------------------------------------------------------- favourites and profiles
    def set_profile(self, name: str):
        """Fills the favourites from a music-style profile. Nothing that plays changes."""
        p = PROFILES.get(name)
        if not p:
            return
        self.favs = [f for f in (clean_fav(x) for x in p["favs"]) if f][:MAX_FAVS]
        self.profile_name = name
        self._notify(None, "favs", self.favs, "ui")

    def add_fav(self, fav, replace: int | None = None) -> bool:
        """Keeps a Moment on the deck rows. A full list never drops one by itself (v3): the user
        names the one to replace (index), otherwise nothing changes and False comes back."""
        f = clean_fav(fav)
        if not f:
            return False
        if f in self.favs:
            return True
        if len(self.favs) >= MAX_FAVS:
            try:
                k = int(replace)
            except (TypeError, ValueError):
                return False
            if not 0 <= k < len(self.favs):
                return False
            self.favs = self.favs[:k] + [f] + self.favs[k + 1:]
        else:
            self.favs = self.favs + [f]
        self.profile_name = "custom"
        self._notify(None, "favs", self.favs, "ui")
        return True

    def remove_fav(self, idx: int):
        if 0 <= idx < len(self.favs):
            self.favs = self.favs[:idx] + self.favs[idx + 1:]
            self.profile_name = "custom"
            self._notify(None, "favs", self.favs, "ui")

    # ------------------------------------------------------------- tempo per deck
    def set_deck_tempo(self, bpms: list, play: list | None = None, origin: str = "mixxx"):
        """Mixxx's BPM per deck (None = not known); deck N is input source N, as with the DDJ-SB.
        While Mixxx knows a tempo it also runs the shared beat clock (synced motion, In / Out):
        the loudest playing deck leads, so Tap isn't needed and is hidden.
        origin "loops": this computer plays files and loops – their tempos win over Mixxx's."""
        if origin == "mixxx":
            self._mixxx_tempo = (list(bpms), list(play or []))
            if self.tempo_from == "loops":          # this computer plays samples: merged in _loops_tempo
                self._loops_tempo()
                return
        self.tempo_from = origin if any(bpms) else "mixxx"
        self.deck_bpm, self.deck_play = list(bpms), list(play or [])
        ins = self.inputs()
        known = [(i, b) for i, b in enumerate(self.deck_bpm) if b]
        playing = [(i, b) for i, b in known if i < len(self.deck_play) and self.deck_play[i]]
        lead = max(playing or known, default=None,
                   key=lambda ib: self._heard_db(ins[ib[0]]) if ib[0] < len(ins) else -999.0)
        src = "mixxx" if lead else "tap"
        if lead:
            self.set_bpm(lead[1], origin="mixxx")
        if src != self.tempo_src:
            self.tempo_src = src
            self._notify(None, "tempo_src", src, "mixxx")

    def _heard_db(self, s: Source) -> float:
        """How loud a deck is in the room: its fader with the crossfader; muted = not heard."""
        if s.mute:
            return -999.0
        return self.fader_db(s) + 20 * math.log10(max(1e-5, self.xf_gain(s)))

    def source_bpm(self, s: Source) -> tuple[float, str]:
        """The tempo a gesture on this source uses: its Mixxx deck's BPM when known, else Tap."""
        n = next((i for i, x in enumerate(self.inputs()) if x is s), -1)
        if 0 <= n < len(self.deck_bpm) and self.deck_bpm[n]:
            return float(self.deck_bpm[n]), "mixxx"
        return float(self.bpm), ("lead" if self.tempo_src == "mixxx" else "tap")   # the shared clock

    def set_home(self, sid: int, origin: str = "ui"):
        """Pins the place the source has now as its home."""
        s = self.source(sid)
        if s:
            s.capture_home(pinned=True)
            self._notify(sid, "home", s.home, origin)

    def return_home(self, sid: int | None = None, origin: str = "ui"):
        """Holds, then glides back home (place, width, angle, spread, Everywhere) over the
        source's Glide time. Fader, mute, EQ, crossfader, trims and booth are not touched,
        and a held In / Out keeps its level. sid None = every source (a guarded action in the UI)."""
        self.hold(sid, origin)
        for s in ([self.source(sid)] if sid is not None else list(self.sources)):
            if not s or not s.home:
                continue
            for k in HOME_KEYS:
                self.set_param(s.id, k, s.home[k], origin=origin, glide=True)

    def xf_gain(self, s: Source) -> float:
        """The crossfader's gain for a source (linear 0..1)."""
        if s.xf == "thru":
            return 1.0
        x = self.xfade if s.xf == "a" else 1.0 - self.xfade   # 0 = own side fully up
        if self.xf_curve == "cut":                  # nearly a switch, a short fade at the edge
            return 1.0 if x < 0.92 else max(0.0, (1.0 - x) / 0.08)
        if self.xf_curve == "dipless":              # full up to the centre, then an equal-power drop
            return 1.0 if x <= 0.5 else math.cos((x - 0.5) * math.pi)
        return math.cos(x * math.pi / 2)            # smooth: equal power, −3 dB in the centre

    def set_xfade(self, v: float, origin: str = "ui"):
        v = min(1.0, max(0.0, float(v)))
        if v == self.xfade:
            return
        self.xfade = v
        self._kick(*[s for s in self.sources if s.xf != "thru"])
        self._notify(None, "xfade", v, origin)

    def set_xf_curve(self, c: str):
        if c in self.XF_CURVES and c != self.xf_curve:
            self.xf_curve = c
            self._kick(*[s for s in self.sources if s.xf != "thru"])
            self._notify(None, "xf_curve", c, "ui")

    # ------------------------------------------------------------- tempo
    def set_bpm(self, bpm: float, origin: str = "ui"):
        bpm = round(min(200.0, max(40.0, float(bpm))), 2)
        if bpm == self.bpm:
            return
        self.bpm = bpm
        self._fx_follow_tempo()
        self._notify(None, "bpm", bpm, origin)

    def tap_tempo(self, origin: str = "ui", now: float | None = None):
        """Tap tempo: the average of the last taps (a pause of over 2 s starts again).
        Each tap also puts the beat clock on the beat, so synced motion lines up with it."""
        if self.tempo_src == "mixxx":
            return                                  # Mixxx gives the tempo: a tap (e.g. a learned button) can't override it
        now = time.monotonic() if now is None else now
        if self._taps and now - self._taps[-1] > 2.0:
            self._taps = []
        self._taps = (self._taps + [now])[-8:]
        if len(self._taps) >= 2:
            span = (self._taps[-1] - self._taps[0]) / (len(self._taps) - 1)
            self.set_bpm(60.0 / span, origin)
            self.beats = float(round(self.beats))
            for s in self.sources:                 # the sources that follow this clock are put on the beat with it
                if self.source_bpm(s)[1] == "tap" and s.id in self._src_beats:
                    self._src_beats[s.id] = float(round(self._src_beats[s.id]))
            self._one.clear()                      # which of the beats is the 1 is not known any more
        self._notify(None, "tap", len(self._taps), origin)

    # ------------------------------------------------------------- controllers
    LEARNABLE = ("tap", "one", "go_l", "go_r", "master", "hold_l", "return_l", "hold_r", "return_r", "rotate")
    KNOBS = ("master", "rotate")                     # learned from a knob or fader, not a button
    SIDE_FN = {"hold_l": ("hold", 0), "return_l": ("return", 0), "hold_r": ("hold", 1), "return_r": ("return", 1),
               "go_l": ("go", 0), "go_r": ("go", 1)}

    def deck_source(self, side: int):
        """The source on a controller side (0 = left, 1 = right). The DDJ module replaces this
        with its own deck switch (deck 1/3 left, 2/4 right); without it, inputs 1 and 2."""
        ins = self.inputs()
        return ins[side] if 0 <= side < len(ins) else None

    def rotate_all(self, deg: float, origin: str = "ui"):
        """Turns every placed source around the audience's listening point (clockwise, seen
        with the front up). Drawn paths and stereo angles turn along; Everywhere sources and
        motion that circles the room's centre (Orbit) are left as they are."""
        try:
            th = math.radians(float(deg))
        except (TypeError, ValueError):
            return
        if not th:
            return
        c, sn = math.cos(th), math.sin(th)
        cx, cy = self.listen["x"], self.listen["y"]

        def turn(x, y):
            dx, dy = x - cx, y - cy
            return round(cx + dx * c + dy * sn, 4), round(cy - dx * sn + dy * c, 4)
        for s in self.sources:
            if s.everywhere:
                continue
            x, y = turn(s.x, s.y)
            self.set_param(s.id, "x", x, origin)
            self.set_param(s.id, "y", y, origin)
            self.set_param(s.id, "rotation", ((s.rotation + math.degrees(th) + 180) % 360) - 180, origin)
            if s.path:
                self.set_param(s.id, "path", [list(turn(*p)) for p in s.path], origin)

    def learn(self, name: str | None):
        """The next button pressed on a controller becomes this function (or None = stop)."""
        self.learning = name if name in self.LEARNABLE else None
        self._notify(None, "learn", self.learning, "ui")

    def forget(self, name: str):
        if self.controls.pop(name, None) is not None:
            self._layout_changed()

    def controller_button(self, ch: int, note: int, origin: str = "ddj") -> bool:
        """A button press from a controller that its own module doesn't use. Learn mode
        assigns it; a learned button runs its function. True = it was used."""
        key = [int(ch), int(note)]
        if self.learning in self.KNOBS:              # waiting for a knob: buttons don't count
            return False
        if self.learning:
            name, self.learning = self.learning, None
            self.controls = {k: v for k, v in self.controls.items() if v != key or k in self.KNOBS}
            self.controls[name] = key
            log.info("Controller button %s learned: channel %d note %d", name, ch + 1, note)
            self._layout_changed()
            return True
        for name, k in self.controls.items():
            if k == key and name not in self.KNOBS:
                if name == "tap":
                    self.tap_tempo(origin)
                elif name == "one":
                    self.set_one()
                elif name in self.SIDE_FN:
                    fn, side = self.SIDE_FN[name]
                    s = self.deck_source(side)
                    if s and fn == "go":              # the first favourite move, on the bar when that is known
                        f = next((f for f in self.favs if f["kind"] != "throw" or s.kind == "fx"), None)
                        if f:
                            self.shot(s.id, f["kind"], f["beats"], f["size"], origin=origin, on_bar=self.bar_beat(s) is not None)
                    elif s:
                        (self.hold if fn == "hold" else self.return_home)(s.id, origin)
                return True
        return False

    def controller_knob(self, ch: int, cc: int, value: float, origin: str = "ddj") -> bool:
        """A knob or fader (0..1) from a controller that its own module doesn't use. Learn
        mode assigns it to a KNOBS function. The master knob picks up: it acts only once it
        has passed the current master level, so turning it never makes the level jump."""
        key = [int(ch), int(cc)]
        if self.learning in self.KNOBS:
            name, self.learning = self.learning, None
            self.controls = {k: v for k, v in self.controls.items() if v != key or k not in self.KNOBS}
            self.controls[name] = key
            self._knob_pos.pop(name, None)
            log.info("Controller knob %s learned: channel %d CC %d", name, ch + 1, cc)
            self._layout_changed()
            return True
        if self.controls.get("rotate") == key:       # relative: a turn of the whole knob = one lap
            old = self._knob_pos.get("rotate")
            self._knob_pos["rotate"] = value
            if old is not None and abs(value - old) < 0.25:   # a jump = the knob was moved elsewhere
                self.rotate_all((value - old) * 360.0, origin)
            return True
        if self.controls.get("master") != key:
            return False
        from .ddj import db_to_pos, pos_to_db, PICKUP
        old, target = self._knob_pos.get("master"), db_to_pos(self.master)
        self._knob_pos["master"] = value
        if not self._knob_picked:
            if abs(value - target) <= PICKUP or (old is not None and (old - target) * (value - target) <= 0):
                self._knob_picked = True
            else:
                return True
        self.set_master(pos_to_db(value), origin="knob")
        return True

    def set_ctl(self, name: str, value):
        """Controller modules report their state here (connected, which decks) for the UI."""
        if self.ctl.get(name) != value:
            self.ctl[name] = value
            self._notify(None, "ctl", name, "ctl")

    def set_master(self, db: float, origin: str = "ui"):
        db = min(10.0, max(-90.0, float(db)))
        if db == self.master:
            return
        self.master = db
        if origin != "knob":                         # moved elsewhere: the knob must catch it again
            self._knob_picked = False
        self._send_master()
        self._notify(None, "master", db, origin)

    def search_mixers(self):
        self.searching_until = time.monotonic() + 4.0
        self.xair.search()
        self.version += 1
        try:
            asyncio.get_running_loop().call_later(4.1, self._bump)
        except RuntimeError:
            pass

    def _bump(self):
        self.version += 1

    def resend_all(self):
        """Send everything EntropyMix owns to the mixer again: names, colours, sends, faders,
        mutes, owned EQ/trim, master. (Routing and links: Configure.)"""
        if not self.xair.connected:
            return False
        self._sent.clear()
        self._setup_mixer()
        if not self.main_mode:
            for s in self.sources:
                self._send_strip(s, "fader")
                self._send_strip(s, "mute")
        for s in self.sources:
            self._send_spatial(s)
        log.info("All settings sent to the mixer again")
        return True

    # Server ↔ mixer link, as the UI shows it. The XR18 streams meters ~10×/s once subscribed, so
    # a couple of quiet seconds already mean trouble; mixers without meters only answer the
    # 8-second keepalive. "quiet": nothing heard lately – what was sent since is not confirmed.
    QUIET_METERS_S, QUIET_S = 2.5, 10.0

    def mixer_link(self) -> tuple[str, float]:
        """("ok" | "quiet" | "off", seconds since the mixer was last heard, -1 = never)."""
        x = self.xair
        if not x.last_rx:
            return "off", -1.0
        age = max(0.0, time.monotonic() - x.last_rx)
        if not x.connected:
            return "off", age
        return ("quiet" if age > (self.QUIET_METERS_S if x.meters else self.QUIET_S) else "ok"), age

    def tx_ui(self) -> dict:
        pr = self.xair.progress()
        link, age = self.mixer_link()
        return {"type": "tx", "done": pr[0] if pr else 0, "total": pr[1] if pr else 0,
                "sent": self.xair.sent_count, "link": link, "rx": round(age, 1),
                "demo": bool(getattr(self.xair, "demo", None)) and not self.local, "local": bool(self.local),
                "bars": self.bars_ui(), "engine": self._health()}

    def _health(self) -> dict | None:
        """The local sound engine's own numbers (None = a mixer makes the sound)."""
        f = getattr(self.local.host, "health", None) if self.local else None
        return f() if f else None

    async def _first_backup(self):
        """Before entropymix changes anything on a mixer it hasn't seen before, read it all back."""
        self.xair.hold = True
        try:
            await self.mstate.backup("first connection: the mixer as it was")
        finally:
            self.xair.hold = self.mstate.hands_off
            self._sent.clear()
            self._setup_mixer()

    def take_over_mixer(self):
        """After a restore: entropymix sets the mixer up again (routing too, if it was configured)."""
        self._sent.clear()
        if self.mixer_configured and self.xair.connected:
            self.configure_mixer()
        else:
            self._setup_mixer()

    def inputs_from_mixer(self, items: list):
        """Sources from channels set up on the mixer: [{channels, name, usb}]. The mixer keeps
        its names, colours, EQ and gain; entropymix routes the speaker buses and sends."""
        new, used = [], set()
        old = {tuple(s.channels): s for s in self.inputs()}
        for d in items[: self.MAX_SOURCES]:
            try:
                chs = [int(c) for c in d["channels"]][:2]
            except (KeyError, TypeError, ValueError):
                continue
            if not chs or not all(1 <= c <= self.max_channels for c in chs) or set(chs) & used:
                continue
            used |= set(chs)
            s = old.pop(tuple(chs), None) or Source(id=len(new), name="", channels=chs)
            s.name = (str(d.get("name") or "").strip() or f"Ch {chs[0]:02d}")[:16]
            s.from_mixer = bool(str(d.get("name") or "").strip())
            s.usb = bool(d.get("usb")) and self.can_fx
            s.headamp = not s.usb and all(c <= self.profile["headamps"] for c in chs)
            s.tick(0)
            new.append(s)
        if not new:
            return
        for s in old.values():
            self._silence_channels(s.channels)
        self.sources = new + [s for s in self.sources if s.kind == "fx"]
        if self.xair.connected:
            if self.mixer_configured:
                self.configure_mixer()              # routing, taps and links again (a snapshot may have reset them)
            else:
                for s in new:
                    self._setup_source(s)
        self._inputs_changed()

    def set_local_source(self, choice: str):
        """This computer as the mixer: play Mixxx (through BlackHole) or the built-in loops."""
        if self.local and choice in localaudio.INPUTS:
            self.local.host.set_source(choice)
            localaudio.CONFIG["source"] = choice
            self._save_layout()
            self.version += 1

    def set_local_file(self, deck: int, data: bytes | None, name: str = "", bpm=None) -> bool:
        """This computer as the mixer: deck n plays its own file (None = its built-in loop)."""
        if not self.local or not self.local.host.set_file(int(deck), data, name, bpm):
            return False
        self.version += 1
        return True

    def set_local_mode(self, deck: int, mode: str):
        """This computer as the mixer: what deck n plays – "mixxx", "file" (a sample) or "live"."""
        if self.local and self.local.host.set_mode(int(deck), mode):
            self.version += 1
            self._loops_tempo()

    def set_local_live(self, deck: int, on: bool):
        """This computer as the mixer: deck n plays the computer's input (mic / line in)."""
        if self.local and self.local.host.set_live(int(deck), bool(on)):
            self.version += 1

    def set_local_output(self, name: str):
        """This computer as the mixer: which sound output plays ("" = the system's default)."""
        if self.local:
            self.local.host.set_output(name)
            localaudio.CONFIG["output"] = str(name or "")
            self._save_layout()
            self.version += 1

    def set_local_input(self, which: str, name: str):
        """This computer as the mixer: the input device of "live" (Mac input) or "mixxx"."""
        if self.local and which in ("live", "mixxx"):
            self.local.host.set_input(which, name)
            localaudio.CONFIG["live_input" if which == "live" else "input"] = str(name or "")
            self._save_layout()
            self.version += 1

    def local_rescan(self):
        """This computer as the mixer: look for sound devices again."""
        if self.local:
            self.local.host.rescan()
            self.version += 1

    def select_mixer(self, ip: str | None):
        ip = (ip or "").strip() or None
        if ip == (None if self.xair.auto else self.xair.ip):
            return
        was_local = bool(self.local)
        self.xair.select(ip)
        if was_local and not self.local and (self.presets.get(self.mixer_preset or "") or {}).get("computer"):
            self._restore_rig_layout()               # back to the rig's own speakers
        self._was_connected = False                  # a new mixer gets the basic settings once it answers
        self.fx_types = {}
        self._fx_sent = {}
        self.mixer_configured = False
        self._save_layout()
        self.version += 1

    def set_master_mute(self, on: bool, origin: str = "ui"):
        on = bool(on)
        if on == self.master_mute:
            return
        self.master_mute = on
        self._send_master()
        self._notify(None, "master_mute", on, origin)

    def _send_master(self):
        live = 0 if self.master_mute else 1      # master mute: the buses' mix/on, the faders stay where they are
        master = self.master
        for sp in self.speakers:
            db = master + float(sp.get("trim", 0.0)) + self.ab_trim.get(sp["bus"], 0.0)   # A/B: level-matched
            if sp["bus"] in (X.MAIN_L, X.MAIN_R):    # the L/R trims are in the sends (_send_spatial_main)
                self.xair.send("/lr/mix/fader", X.db_to_fader(master))
                self.xair.send("/lr/mix/on", live)
                continue
            self.xair.send(f"{self.bus_addr(sp['bus'])}/mix/fader", X.db_to_fader(db))
            self.xair.send(f"{self.bus_addr(sp['bus'])}/mix/on", live)
        if self.booth_bus:                            # the booth doesn't follow the master
            self.xair.send(f"{self.bus_addr(self.booth_bus)}/mix/fader", X.db_to_fader(self.booth_db))
        if self.sub_bus:
            self.xair.send(f"{self.bus_addr(self.sub_bus)}/mix/fader",
                           X.db_to_fader(master + self.sub_trim))
            self.xair.send(f"{self.bus_addr(self.sub_bus)}/mix/on", live)
        elif self.assign_lr and not self.main_mode:   # sub fed from Main L/R: the master and master mute reach it too
            self.xair.send("/lr/mix/fader", X.db_to_fader(master + self.sub_trim))
            self.xair.send("/lr/mix/on", live)

    def _send_strip(self, s: Source, param: str, force: bool = False):
        if s.kind == "fx":
            # FX returns: the return fader stays at 0 dB and EntropyMix's own level and mute
            # are in the speaker sends, so they work whatever the return's send taps are
            if param in ("fader", "mute"):
                self._kick(s)
            return
        for ch in s.channels:
            p = self.addr(s, ch)
            if param in FX_SENDS:
                if self.has_fx:                      # FX1-4 are mix buses 7-10 on the XR18
                    k = FX_SENDS.index(param) + 7
                    v = getattr(s, param)
                    self.xair.send(f"{p}/mix/{k:02d}/level",
                                   0.0 if v <= -89 else X.db_to_fader(v))
                continue
            if param == "fader":
                if not self.main_mode:               # in main mode _send_spatial looks after the fader
                    self.xair.send(f"{p}/mix/fader", X.db_to_fader(self.fader_db(s)))
            elif param == "mute":
                self.xair.send(f"{p}/mix/on", int(not self.muted(s)))
            elif param == "cue":
                self.xair.send(f"/-stat/solosw/{ch:02d}", int(s.cue))
            elif param == "trim" and s.headamp and not s.usb:
                self.xair.send(self.profile["headamp"].format(ch=ch, i=ch - 1),
                               X.headamp_db_to_float(s.trim))
            elif param in ("eq_low", "eq_mid", "eq_high"):
                band = {"eq_low": 1, "eq_mid": 2, "eq_high": 3}[param]
                self.xair.send(f"{p}/eq/{band}/g", X.eqgain_to_float(getattr(s, param)))
            elif param == "filter":
                typ, hz = filter_to_eq(s.filter)
                key = f"{p}/eq/4/type"
                if force or self._sent.get(key) != typ:
                    self.xair.send(key, typ)
                    self._sent[key] = typ
                self.xair.send(f"{p}/eq/4/f", X.hz_to_eqf(hz))

    # ------------------------------------------------------- feedback from the XR18
    def _on_osc(self, addr: str, args: list):
        if not args:
            return
        self.mstate.capture(addr, args)
        m = RE_FXTYPE.match(addr)
        if m:                                  # what sits in an FX slot (and that the slot exists)
            try:
                k, v = int(m.group(1)), int(args[0])
            except (TypeError, ValueError):
                return
            if 1 <= k <= self.MAX_FX and self.fx_types.get(k) != v:
                self.fx_types[k] = v
                self.version += 1
                self._fx_reassert(k)
            return
        if addr == "/meters/1":
            if isinstance(args[0], (bytes, bytearray)):
                self.meter_vals = X.parse_meter_blob(bytes(args[0]))
                self.meter_seq += 1
            return
        m = RE_TAP.match(addr)
        if m:                                  # a speaker send that is not post-fader: our fader won't silence it
            key, pre = (int(m.group(1)), int(m.group(2))), int(args[0]) != X.XAIR_TAP_POST
            if pre and self.mixer_configured and self._repairs < 3 and not self.show:   # configured, but a message was lost: fix it
                self._repairs += 1
                self.xair.send(addr, X.XAIR_TAP_POST)
                self._schedule_verify()
            if pre != (key in self.tap_pre):
                (self.tap_pre.add if pre else self.tap_pre.discard)(key)
                self.version += 1
            return
        m = RE_LINK.match(addr)
        if m:
            key, on = f"{m.group(1)} {m.group(2)}-{m.group(3)}", bool(int(args[0]))
            if on and self.mixer_configured and self._repairs < 3 and not self.show:
                self._repairs += 1
                self.xair.send(addr, 0)
                self._schedule_verify()
            if on != (key in self.linked):
                (self.linked.add if on else self.linked.discard)(key)
                self.version += 1
            return
        m = RE_CH.match(addr)
        if m:
            s = self._source_by_channel(int(m.group(1)))
            if not s or self.testing(s):             # the test level is ours, not the user's fader
                return
            if m.group(2) == "fader":
                if self.main_mode:                   # the faders belong to this program in this mode
                    return
                db = X.fader_to_db(float(args[0]))
                db = -90.0 if math.isinf(db) else round(db, 1)
                if s.set("fader", db):
                    s.tick(0)
                    if s.entry:
                        self._kick(s)
                    self._notify(s.id, "fader", s.fader, "xr18")
            else:
                if s.set("mute", not int(args[0])):
                    self._notify(s.id, "mute", s.mute, "xr18")
            return
        m = RE_FXSEND.match(addr)
        if m:
            s = self._source_by_channel(int(m.group(1)))
            param = FX_SENDS[int(m.group(2)) - 7]
            # ours once owned
            if s and s.kind == "in" and param not in s.owned:
                db = X.fader_to_db(float(args[0]))
                db = -90.0 if math.isinf(db) else round(db, 1)
                if s.set(param, db):
                    self._notify(s.id, param, getattr(s, param), "xr18")
            return
        m = RE_SOLO.match(addr)
        if m:
            s = self._source_by_channel(int(m.group(1)))
            if s and s.set("cue", bool(int(args[0]))):
                self._notify(s.id, "cue", s.cue, "xr18")
            return
        m = RE_BUS.match(addr)
        if m and self.speaker_buses and int(m.group(1)) == self.speaker_buses[0]:
            db = X.fader_to_db(float(args[0]))
            # the bus fader is master + this speaker's trim (see _send_master)
            db = -90.0 if math.isinf(db) else round(db - float(self.speakers[0].get("trim", 0.0)), 1)
            if db != self.master:
                self.master = db
                self._notify(None, "master", db, "xr18")

    # --------------------------------------------------------- main loop
    async def _loop(self):
        loop = asyncio.get_running_loop()
        last, told = loop.time(), 0.0
        while True:
            # a sound in the hand on this computer: look twice as often (a mixer's network has no room for it)
            await asyncio.sleep(1 / (2 * TICK_HZ if self.local and any(s.grab for s in self.sources) else TICK_HZ))
            now = loop.time()
            dt, last = now - last, now
            try:
                self._tick(now, dt, loop)
            except Exception:                        # one bad step must not end all motion for the night
                if now - told > 5:
                    told = now
                    log.exception("The main loop stumbled; it goes on")

    def _tick(self, now: float, dt: float, loop):
        self.beats += dt * self.bpm / 60.0
        conn = self.xair.connected
        if conn and not self._was_connected:
            if getattr(self.xair, "demo", None):     # the demo mixer starts blank every time: set it all up
                if not (self.local and self._use_local_preset()):   # (a new preset configures by itself)
                    self.configure_mixer()
            elif self.show:                          # a show is on: nothing but our own places
                self._come_back_softly()
                self._cut = False
                self._rejoin()
            elif self.can_fx and not self.mstate.has_backup():
                loop.create_task(self._first_backup())   # a mixer seen for the first time: keep how it was
            else:
                self._come_back_softly()
                self._cut = False
                self._setup_mixer()
        self._was_connected = conn
        if conn:
            self._refresh_slice(dt)
            if not self.show:
                self._guests_tick(now)
        if self.local:
            self._local_tick(now)
        changed = False
        ins, (link, age) = self.inputs(), self.mixer_link()
        heard = link == "ok" and (age < 0.5 or not self.xair.meters)
        if link != "ok" and conn:
            self._cut = True
        elif heard and self._cut:                    # a short cut, too short to set anything up again
            self._cut = False
            self._come_back_softly()
        hand = time.monotonic()
        for s in self.sources:
            bpm, sb = self._source_clock(s, dt, ins)
            self._watch_one(s, bpm, sb)
            self._start_waiting(s, sb)
            g = self.xf_gain(s)
            if abs(g - s.xf_gain) > 1e-6:
                s.xf_gain = g
                changed = True
                if s.entry:
                    s.tick(0)
            if s.tr and s.advance_transition(dt * bpm / 60.0):
                changed = True
            shot, held = s.advance_shot(dt), bool(s.grab)   # its own locked tempo; the last step lands it home
            if held:
                s.follow_hand(hand)
            if shot or held or s.motion != "off" or s.entry or s.tr or s.ease or s.blend or s.gliding():
                before = s.eff_state() + (s.tr_gain,)
                s.tick(dt, beats=sb)
                changed |= s.eff_state() + (s.tr_gain,) != before
                if shot and not s.shot:              # it ended: the pages take its way off the map
                    self._notify(s.id, "shot", None, "engine")
            self._send_spatial(s)
            if heard:
                self._last_ok[s.id] = (s.eff_x, s.eff_y, s.eff_rot)
        if changed:
            self.motion_seq += 1        # a light "motion" message for the UI, not the whole state

    def _source_clock(self, s: Source, dt: float, ins: list) -> tuple[float, float]:
        """Each deck runs on its own tempo: synced motion and In / Out follow that deck's BPM from
        Mixxx, not the leading deck's. A source's clock starts at the shared one, so nothing jumps,
        and it is integrated, so a tempo change never jumps the phase either. Call after self.beats
        has advanced by dt."""
        n = next((i for i, x in enumerate(ins) if x is s), -1)
        bpm = self.deck_bpm[n] if 0 <= n < len(self.deck_bpm) and self.deck_bpm[n] else self.bpm
        sb = self._src_beats.get(s.id, self.beats - dt * self.bpm / 60.0) + dt * bpm / 60.0
        self._src_beats[s.id] = sb
        return bpm, sb

    def _local_tick(self, now: float):
        """Twice a second: the audio device's status (opened, input found, dropouts) to the UI."""
        if now - getattr(self, "_local_t", 0.0) < 0.5:
            return
        self._local_t = now
        self._tell_strict()
        ui = self.local.host.ui()
        if ui != getattr(self, "_local_ui", None):
            self._local_ui = ui
            self.version += 1
        self._loops_tempo(ui)

    def _loops_tempo(self, ui: dict | None = None):
        """Files & loops on this computer: every deck runs at its file's (or loop's) tempo, the
        shared clock follows the loudest, and Tap is hidden – as with Mixxx. Off: back to Tap."""
        ui = ui if ui is not None else (self.local.host.ui() if self.local else {})
        host = self.local.host if self.local else None
        decks = [(s.channels[0] + 1) // 2 if s.channels[0] % 2 else 0 for s in self.inputs()]
        vis = ui.get("source") == "visual"
        bh = bool(ui.get("bh"))
        mode = (lambda n: (ui.get("modes") or {}).get(str(n), "file"))
        # samples on any deck (or visual only): their tempos, Mixxx's decks keep Mixxx's
        on = bool(host) and (vis or any(n and (mode(n) == "file" or (mode(n) == "mixxx" and not bh))
                                        for n in decks))
        mb, mp = self._mixxx_tempo
        bpms, play = [], []
        for i, n in enumerate(decks):
            if on and n and not vis and mode(n) == "mixxx" and bh:
                bpms.append(mb[i] if i < len(mb) else None)
                play.append(bool(mp[i]) if i < len(mp) else False)
            else:
                bpms.append(host.deck_bpm(n) if on and n else None)
                play.append(True)
        if on and bpms != self.deck_bpm:
            self.set_deck_tempo(bpms, play, origin="loops")
        elif not on and self.tempo_from == "loops":
            self.set_deck_tempo([], [], origin="loops")

    def _guests_tick(self, now: float):
        """Every 2 s: when another app changed its channels, route them now (configured mixer only)."""
        if now - getattr(self, "_guests_t", 0.0) < 2.0:
            return
        self._guests_t = now
        try:
            m = self.guests_path.stat().st_mtime
        except OSError:
            m = None
        if m != self._guests_mtime:
            self._guests_mtime = m
            if m is not None and (self.mixer_configured or getattr(self.xair, "demo", None)):
                self._apply_guests()

    REFRESH_S = 2.0    # every cached send value is sent again within this time

    def _refresh_slice(self, dt: float):
        """UDP can lose packets and _put only sends changes, so a lost 'level 0' would stick.
        Forget a slice of the cache each tick: everything is resent once per REFRESH_S."""
        keys = sorted(self._sent)                   # stable order, so the rotation covers every key
        if not keys:
            return
        self._refresh_acc += len(keys) * dt / self.REFRESH_S
        n = int(self._refresh_acc)
        if n <= 0:
            return
        self._refresh_acc -= n
        for _ in range(min(n, len(keys))):
            self._refresh_i %= len(keys)
            self._sent.pop(keys[self._refresh_i], None)
            self._refresh_i += 1

    def _put(self, addr: str, val):
        if self._sent.get(addr) != val:
            self.xair.send(addr, val)
            self._sent[addr] = val

    def _send_spatial(self, s: Source):
        if self.main_mode:
            return self._send_spatial_main(s)
        k = 1.0
        if s.kind == "fx" and self.local:            # our own effects are stereo: a return spread wide
            top = max([abs(sp["x"]) for sp in self.speakers] + [0.1])       # (or everywhere) plays its two sides apart
            wide = max(s.ev, min(1.0, s.eff_spread))
            self.local.set_wide(s.channels[0], {sp["bus"]: wide * sp["x"] / top for sp in self.speakers})
        if s.kind == "fx":                           # an FX return's level lives in its sends
            k = 0.0 if s.mute else 10 ** (s.fader / 20) if s.fader > -89 else 0.0
        for ch, tg in zip(s.channels, self._targets(s)):
            for bus, g in tg.items():
                g *= k
                self._put(f"{self.addr(s, ch)}/mix/{bus:02d}/level",
                          X.quantize_fader(X.db_to_fader(X.gain_to_db(g))))

    def _send_spatial_main(self, s: Source):
        """Main L/R mode: the aux sends are pre-fader (they carry the source's fader, mute and
        crossfader), the Main pair goes on the channel fader and pan. The L and R speakers'
        trims are worked in here, because the pair has only one shared fader."""
        fd = self.fader_db(s)
        k = 0.0 if self.muted(s) else 10 ** (fd / 20) if fd > -89 else 0.0
        trim = {sp["bus"]: 10 ** ((float(sp.get("trim", 0.0)) + self.ab_trim.get(sp["bus"], 0.0)) / 20) for sp in self.speakers}
        for ch, tg in zip(s.channels, self._targets(s)):
            gl = gr = 0.0
            for bus, g in tg.items():
                if bus == X.MAIN_L:
                    gl = g * k * trim[bus]
                elif bus == X.MAIN_R:
                    gr = g * k * trim[bus]
                else:
                    self._put(f"{self.addr(s, ch)}/mix/{bus:02d}/level",
                              X.quantize_fader(X.db_to_fader(X.gain_to_db(g * k))))
            f, pan = X.pan_split(gl, gr, self.main_pan_law)
            self._put(f"{self.addr(s, ch)}/mix/fader", X.quantize_fader(X.db_to_fader(X.gain_to_db(f))))
            self._put(f"{self.addr(s, ch)}/mix/pan", round(pan, 3))

    # ------------------------------------------------------------- live state
    # Positions, levels, EQ, trim, master and crossfader survive a restart: saved to
    # live.json a moment after they change, restored at start.
    def _live_data(self) -> dict:
        return {"master": self.master, "xfade": self.xfade, "xf_curve": self.xf_curve, "bpm": self.bpm,
                "setup_done": self.setup_done, "favs": self.favs, "profile": self.profile_name,
                "show": self.show, "gestures": self.gestures,
                "sources": [dict(s.to_scene(), channels=s.channels, owned=sorted(s.owned))
                            for s in self.sources]}

    def _load_live(self):
        data = read_json(self.live_path)
        if not isinstance(data, dict):
            return
        try:
            self.master = float(data.get("master", self.master))
            self.xfade = min(1.0, max(0.0, float(data.get("xfade", self.xfade))))
            if data.get("xf_curve") in self.XF_CURVES:
                self.xf_curve = data["xf_curve"]
            self.bpm = min(200.0, max(40.0, float(data.get("bpm", self.bpm))))
            self.setup_done = bool(data.get("setup_done", True))   # older installs: already set up
            if isinstance(data.get("favs"), list):
                self.favs = [f for f in (clean_fav(x) for x in data["favs"]) if f][:MAX_FAVS]
            self.show = data.get("show") is True      # it was on when the program ended: still on
            if isinstance(data.get("gestures"), list):
                self.gestures = [g for g in map(gesture.load, data["gestures"]) if g][:gesture.MAX_KEPT]
            if data.get("profile") in PROFILES or data.get("profile") == "custom":
                self.profile_name = data["profile"]
            for s, d in zip(self.sources, data.get("sources", [])):
                if d.get("channels") != s.channels:   # inputs changed since: don't guess
                    continue
                for k, v in d.items():
                    if k in Source.SAVED and k != "name":
                        s.set(k, v)
                s.owned = set(d.get("owned", [])) & OWNABLE
                s.tick(0)
            self._live_saved = json.dumps(self._live_data(), sort_keys=True)
            log.info("Live state restored from %s", self.live_path.name)
        except (TypeError, ValueError) as e:
            log.warning("live.json ignored: %s", e)

    def _maybe_save_live(self):
        cur = json.dumps(self._live_data(), sort_keys=True)
        if cur != self._live_saved:
            try:
                write_json(self.live_path, self._live_data())
                self._live_saved = cur
            except OSError as e:
                log.warning("Could not save live state: %s", e)

    async def _live_saver(self):
        while True:                                  # cheap: compares, writes only on change
            await asyncio.sleep(2.0)
            self._maybe_save_live()

    # ------------------------------------------------------------- scenes
    def _load_scenes(self) -> dict:
        data = read_json(self.scenes_path)
        return data if isinstance(data, dict) else {}

    def save_scene(self, name: str):
        name = name.strip()[:32] or "scene"
        self.scenes[name] = {"master": self.master,
                             "sources": [s.to_scene() for s in self.sources]}
        write_json(self.scenes_path, self.scenes)
        self._notify(None, "scenes", list(self.scenes), "ui")

    SCENE_PARTS = {
        "place": ("x", "y", "width", "rotation", "spread", "spread_lr", "everywhere", "glide", "home"),
        "motion": ("motion", "motion_speed", "motion_size", "path", "sync", "motion_dir",
                   "entry", "entry_x", "entry_y", "bloom"),
        "sound": ("eq_low", "eq_mid", "eq_high", "filter", "fx1", "fx2", "fx3", "fx4"),
    }

    def load_scene(self, name: str, include_levels: bool = False, parts=None):
        """Loads places and motion. Levels (fader, mute) only when asked, so changing
        scenes at a gig never surprises anyone with a jump in volume.
        parts: only these groups of SCENE_PARTS (place / motion / sound); None = everything."""
        sc = self.scenes.get(name)
        if not sc:
            return
        include_levels = include_levels and not self.show      # a show is on: a scene never moves a fader
        skip = set() if include_levels else {"fader", "mute", "trim"}
        only = None
        if parts is not None:
            only = {k for p in parts for k in self.SCENE_PARTS.get(p, ())}
            if not only:
                return
        for s, data in zip(self.sources, sc.get("sources", [])):
            self._call_off(s)
            if only is not None and "motion" not in (parts or ()) and s.motion != "off":
                self.hold(s.id, origin="scene")    # place without motion: a moving source stops first
            for k, v in data.items():
                if k not in skip and (only is None or k in only):
                    self.set_param(s.id, k, v, origin="scene")
        if include_levels:
            self.set_master(sc.get("master", self.master), origin="scene")

    def delete_scene(self, name: str):
        if self.scenes.pop(name, None) is not None:
            write_json(self.scenes_path, self.scenes)
            self._notify(None, "scenes", list(self.scenes), "ui")

    def state(self) -> dict:
        x = self.xair
        return {"type": "state", "connected": x.connected,
                "link": {"ip": x.ip or "", "auto": x.auto, "port": x.port, **x.info},
                "mixers": [{k: m[k] for k in ("ip", "name", "model", "fw")} for m in x.mixers()],
                "master": self.master, "master_mute": self.master_mute, "scenes": list(self.scenes),
                "xfade": self.xfade, "xf_curve": self.xf_curve,
                "speakers": self.speakers, "pan": dict(self.pan, point_focus=self.point_focus_db),
                "free_buses": self.free_buses(),
                "sub_bus": self.sub_bus, "assign_lr": self.assign_lr, "max_sources": self.MAX_SOURCES,
                "mixer": self.profile["name"], "max_buses": self.max_buses,
                "main_pair": bool(self.profile.get("main_pair")), "main_mode": self.main_mode,
                "can_configure": self.profile["name"] == "XR18" or hasattr(self.xair, "configure"),
                "mixer_preset": self.mixer_preset, "mixer_configured": self.mixer_configured,
                "mstate": self.mstate.ui(),
                "mixer_presets": [{"id": k, "label": v["label"], "about": v["about"],
                                   "local": bool(v.get("local")), "sub": bool(v.get("sub") or v.get("assign_lr")),
                                   "booth": bool(v.get("booth")), "pts": preset_points(v)}
                                  for k, v in self.presets.items() if bool(v.get("computer")) == bool(self.local)],
                "local": self.local.host.ui() if self.local else None,
                "booth_bus": self.booth_bus, "booth_db": self.booth_db, "routing": self.routing_plan(),
                "dj_inside": self.dj_inside, "ab": self.ab and {k: self.ab.get(k) for k in ("kind", "label", "match", "side", "t")},
                "max_channels": self.max_channels, "test": self.test, "test_sound": self.test_sound.info(),
                "test_level": {"db": self.test_db, "start": self.test_start_db, "max": self.test_max_db}, "listen": self.listen, "measured": self.measured, "meas_log": self.meas_log, "measured_old": self.measured_old,
                "meas_run": getattr(self, "run_step", None),
                "probe": self.probe_gains(), "guard": self.guard_scores(),
                "risk": self.source_risk(),
                "size_m": self.size_m, "area": self.area_wl(), "stage": self.stage,
                "pre_fader_sends": len(self.tap_pre), "linked": sorted(self.linked),
                "searching": time.monotonic() < self.searching_until,
                "sub_trim": self.sub_trim, "sub_model": self.sub_model,
                "speaker_models": self.models.all(), "model_msg": self.model_msg,
                "turn": self.turn and dict(self.turn, result=SM.turn_result(self.turn), angles=list(SM.TURN_ANGLES)),
                "setup_done": self.setup_done, "lan_url": self.lan_url, "pin_on": self.pin_on,
                "bpm": self.bpm, "tempo_src": self.tempo_src, "tempo_from": self.tempo_from, "deck_bpm": self.deck_bpm, "favs": self.favs, "profile": self.profile_name,
                "profiles": [{"id": k, "label": v["label"], "favs": [clean_fav(f) for f in v["favs"]]} for k, v in PROFILES.items()],
                "show": self.show, "gestures": self.gestures, "last_gesture": self.last_gesture, "bars": self.bars_ui(),
                "learning": self.learning, "controls": self.controls,
                "ctl": self.ctl, "can_fx": self.can_fx, "has_fx": self.has_fx, "max_fx": self.max_fx,
                "fx_types": {k: self.fx_name(k) for k in sorted(self.fx_types)},
                "fx": {k: dict(self.fx_cfg.get(k) or {"preset": "", "amount": 0.5, "beats": 0.0},
                               ctl=fxctl.controllable(self.fx_types.get(k)),
                               delay=self.fx_types.get(k) == fxctl.DLY,
                               ms=fxctl.delay_ms(self.bpm, (self.fx_cfg.get(k) or {}).get("beats") or 0))
                       for k in range(1, self.max_fx + 1)},
                "fx_presets": [[k, p["label"], p["type"] == fxctl.DLY] for k, p in fxctl.PRESETS.items()],
                "fx_beats": list(fxctl.BEATS),
                "sources": [self.source_ui(s) for s in self.sources]}

    def source_ui(self, s: Source) -> dict:
        return dict(s.to_ui(), xf_gain=round(s.xf_gain, 3),
                    wait=self.wait_ui(s), gains=[[round(g, 3) for g in gl] for gl in self.source_gains(s)])

    def wait_ui(self, s: Source) -> dict | None:
        """What waits for the bar on this source, and how many beats are left."""
        w = self.waiting.get(s.id)
        return w and {"kind": w["kind"], "beats": w["beats"],
                      "left": round(max(0.0, w["at"] - self._src_beats.get(s.id, self.beats)), 2)}

    def take_src_changes(self) -> dict | None:
        """The sources whose parameters changed since the last call, as a light "src" message
        (a fader move then sends one source instead of the whole state)."""
        ids, self.src_dirty = self.src_dirty, set()
        out = {str(i): self.source_ui(self.sources[i]) for i in sorted(ids) if 0 <= i < len(self.sources)}
        return {"type": "src", "sources": out} if out else None


def preset_points(p: dict) -> list[list[float]]:
    """Speaker positions of a mixer preset, for the setup guide's little maps."""
    if p.get("speakers"):
        return [[round(float(sp["x"]), 2), round(float(sp["y"]), 2)] for sp in p["speakers"]]
    return [[round(float(x), 2), round(float(y), 2)] for _, _, x, y in PRESETS.get(p.get("layout", ""), [])]


def filter_to_eq(v: float) -> tuple[int, float]:
    """A one-knob DJ filter on EQ band 4.

    In the centre a High Cut at 20 kHz (in effect off). To the left the low-pass falls
    to 150 Hz, to the right the high-pass rises to 5 kHz. The type only changes when the
    knob passes the centre, where the frequency is at its far end, so the switch is inaudible.
    """
    a = abs(v)
    if v <= 0.0:
        return X.EQ_HCUT, 20000.0 * (FILTER_LP_MIN_HZ / 20000.0) ** (a ** 0.8)
    return X.EQ_LCUT, 20.0 * (FILTER_HP_MAX_HZ / 20.0) ** (a ** 0.8)
