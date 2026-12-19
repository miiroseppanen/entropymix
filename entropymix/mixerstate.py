"""The X Air mixer's own state: backups, snapshots and channels read from the mixer.

Backup: before entropymix first changes a mixer, everything it may write there (channel
names, colours, sends, taps, links, routing, bus levels, EQ, preamp…) is read back and kept
in local/mixer-backups/. Restore sends those values back and leaves the mixer alone
("hands off") until the user takes over again. The very first backup of each mixer is
kept for good; of the later ones the newest ten stay.

Snapshots: the XR18 keeps 64 scenes. entropymix lists their names, loads one (after a
backup) and then reads the channels it brought.

Channels: names, links and USB/analog input of channels 1–16, so a band or instruments
set up on the mixer become entropymix's sources with the mixer's own names. entropymix
then only routes the speaker buses and sets the sends (the panning).

Snapshot addresses follow the X Air OSC protocol (/-snap/NN/name, /-snap/load): checked on
the built-in demo only until a real XR18 has been tried.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path

log = logging.getLogger("entropymix.mixerstate")

SNAPSHOTS = 64
FX_PARS = 12                    # /fx/N/par/01-12: what entropymix's effect presets set
KEEP = 10                       # later backups kept per mixer (the first one stays as well)
STRIP_SUFFIXES = ("config/name", "config/color", "mix/on", "mix/fader", "mix/lr", "mix/pan",
                  "grp/dca", "grp/mute")
CH_SUFFIXES = ("config/rtnsrc", "preamp/rtnsw", "insert/on", "eq/on") + tuple(
    f"eq/{b}/{k}" for b in range(1, 5) for k in ("type", "f", "g", "q"))


def backup_addresses(channels: int = 16, buses: int = 6, fx: int = 4,
                     headamp: str = "/headamp/{ch:02d}/gain") -> list[str]:
    """Every X Air address entropymix may write (tests check this against what it sends)."""
    out: list[str] = []
    strips = [f"/ch/{c:02d}" for c in range(1, channels + 1)] + ["/rtn/aux"] + \
        [f"/rtn/{k}" for k in range(1, fx + 1)]
    for p in strips:
        out += [f"{p}/{s}" for s in STRIP_SUFFIXES]
        sends = buses + (fx if p.startswith("/ch/") else 0)
        out += [f"{p}/mix/{b:02d}/level" for b in range(1, sends + 1)]
        if p.startswith("/ch/"):
            out += [f"{p}/{s}" for s in CH_SUFFIXES]
            out += [f"{p}/mix/{b:02d}/tap" for b in range(1, buses + 1)]
    if headamp:
        out += [headamp.format(ch=c, i=c - 1) for c in range(1, channels + 1)]
    out += [f"/config/chlink/{a}-{a + 1}" for a in range(1, channels, 2)]
    out += [f"/config/buslink/{a}-{a + 1}" for a in range(1, buses, 2)]
    out += [f"/config/mute/{k}" for k in range(1, 5)]
    for b in range(1, buses + 1):
        out += [f"/bus/{b}/config/name", f"/bus/{b}/mix/on", f"/bus/{b}/mix/fader",
                f"/routing/aux/{b:02d}/src", f"/routing/aux/{b:02d}/pos"]
    for k in range(1, fx + 1):
        out += [f"/fxsend/{k}/mix/on", f"/fxsend/{k}/mix/fader"]
    out += ["/lr/mix/on", "/lr/mix/fader"]
    for k in range(1, fx + 1):                       # effect type first: a restore sets it before its settings
        out += [f"/fx/{k}/type"] + [f"/fx/{k}/par/{n:02d}" for n in range(1, FX_PARS + 1)]
    return out


class MixerState:
    def __init__(self, engine, folder: Path):
        self.e = engine
        self.folder = folder
        self.busy = ""                       # what is being read right now (shown in the UI)
        self.hands_off = False               # restored: entropymix sends nothing until Take over
        self.snaps: list[dict] = []          # [{n, name}] from the last read
        self.chans: list[dict] = []          # channels from the last read
        self.read_t = 0.0
        self.note = ""                       # last result in plain words
        self._want: set[str] = set()
        self._got: dict[str, object] = {}
        self._flag = folder / "HANDS_OFF"         # a restore lasts over a restart, until Take over
        if self._flag.exists():
            self.hands_off = engine.xair.hold = True

    # ------------------------------------------------------------ reading
    def capture(self, addr: str, args: list) -> bool:
        """Called with every reply from the mixer; keeps the ones being read."""
        if addr in self._want and args:
            v = args[0]
            self._got[addr] = v.decode(errors="replace") if isinstance(v, (bytes, bytearray)) else v
            return True
        return False

    async def read(self, addrs: list[str], timeout: float = 4.0) -> dict:
        self._want, self._got = set(addrs), {}
        for a in addrs:
            self.e.xair.send(a)              # a query: no arguments (passes even when held)
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout and len(self._got) < len(self._want):
            await asyncio.sleep(0.05)
        got, self._want, self._got = dict(self._got), set(), {}
        return got

    @property
    def mixer_key(self) -> str:
        info = self.e.xair.info or {}
        return "".join(c if c.isalnum() else "-" for c in (info.get("name") or self.e.xair.ip or "mixer"))[:40]

    def addresses(self) -> list[str]:
        e = self.e
        return backup_addresses(e.max_channels, e.max_buses, e.MAX_FX, e.profile.get("headamp", ""))

    # ------------------------------------------------------------ backups
    def list(self) -> list[dict]:
        out = []
        if not self.folder.exists():
            return out
        for p in sorted(self.folder.glob("*.json"), reverse=True):
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
                out.append({"id": p.stem, "taken": d.get("taken", ""), "reason": d.get("reason", ""),
                            "mixer": d.get("mixer", ""), "n": len(d.get("values", {})),
                            "first": bool(d.get("first"))})
            except (OSError, ValueError):
                continue
        return out

    def has_backup(self, key: str | None = None) -> bool:
        key = key or self.mixer_key
        return any(self.folder.glob(f"*_{key}*.json"))

    async def backup(self, reason: str) -> str | None:
        if not self.e.xair.connected or not self.e.can_fx:
            return None
        self.busy = "Backing up the mixer…"
        self.e.version += 1
        try:
            vals = await self.read(self.addresses())
        finally:
            self.busy = ""
        if not vals:
            self.note = "The mixer didn't answer: no backup taken"
            self.e.version += 1
            return None
        key = self.mixer_key
        first = not self.has_backup(key)
        stamp = time.strftime("%Y-%m-%d_%H%M%S")
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.folder / f"{stamp}_{key}{'_first' if first else ''}.json"
        info = self.e.xair.info or {}
        path.write_text(json.dumps({"taken": time.strftime("%Y-%m-%d %H:%M"), "reason": reason,
                                    "mixer": info.get("name") or info.get("model") or self.e.xair.ip,
                                    "first": first, "values": vals}, indent=1), encoding="utf-8")
        later = [p for p in sorted(self.folder.glob(f"*_{key}.json"))]
        for p in later[:-KEEP]:
            try:
                p.unlink()
            except OSError:
                pass
        self.note = f"Backup taken: {len(vals)} settings"
        log.info("Mixer backup %s (%s, %d values)", path.name, reason, len(vals))
        self.e.version += 1
        return path.stem

    def restore(self, bid: str) -> bool:
        p = self.folder / f"{Path(bid).name}.json"
        try:
            vals = json.loads(p.read_text(encoding="utf-8"))["values"]
        except (OSError, ValueError, KeyError):
            return False
        x = self.e.xair
        for a, v in sorted(vals.items(), key=lambda av: "/par/" in av[0]):   # effect settings after everything (and its type)
            x.send(a, v, force=True)
        self.hands_off = x.hold = True       # entropymix would overwrite it at once otherwise
        try:
            self._flag.write_text(p.stem, encoding="utf-8")
        except OSError:
            pass
        self.note = f"Mixer restored ({len(vals)} settings). entropymix is not sending to it."
        log.info("Mixer restored from %s, hands off", p.name)
        self.e.version += 1
        return True

    def take_over(self):
        self.hands_off = self.e.xair.hold = False
        self.note = ""
        try:
            self._flag.unlink()
        except OSError:
            pass
        self.e.take_over_mixer()
        self.e.version += 1

    # ------------------------------------------------------------ snapshots and channels
    async def read_mixer(self):
        """Snapshot names and channels 1–16, for Setup → Inputs → From the mixer."""
        if not self.e.xair.connected or not self.e.can_fx:
            self.note = "Connect an XR18 first"
            self.e.version += 1
            return
        self.busy = "Reading the mixer…"
        self.e.version += 1
        try:
            names = await self.read([f"/-snap/{n:02d}/name" for n in range(1, SNAPSHOTS + 1)], timeout=3.0)
            self.snaps = [{"n": n, "name": str(names.get(f"/-snap/{n:02d}/name", "")).strip()}
                          for n in range(1, SNAPSHOTS + 1)]
            self.snaps = [s for s in self.snaps if s["name"]]
            await self._read_channels()
        finally:
            self.busy = ""
        self.read_t = time.time()
        self.e.version += 1

    async def _read_channels(self):
        n = self.e.max_channels
        addrs = [f"/ch/{c:02d}/{k}" for c in range(1, n + 1) for k in ("config/name", "preamp/rtnsw", "mix/on")]
        addrs += [f"/config/chlink/{a}-{a + 1}" for a in range(1, n, 2)]
        v = await self.read(addrs, timeout=3.0)
        chans, c = [], 1
        while c <= n:
            name = str(v.get(f"/ch/{c:02d}/config/name", "") or "").strip()
            linked = c % 2 == 1 and c < n and int(v.get(f"/config/chlink/{c}-{c + 1}", 0) or 0) == 1
            chs = [c, c + 1] if linked else [c]
            if linked:
                name2 = str(v.get(f"/ch/{c + 1:02d}/config/name", "") or "").strip()
                name = _pair_name(name, name2)
            usb = all(int(v.get(f"/ch/{k:02d}/preamp/rtnsw", 0) or 0) == 1 for k in chs)
            on = any(int(v.get(f"/ch/{k:02d}/mix/on", 1) or 0) == 1 for k in chs)
            chans.append({"channels": chs, "name": name, "usb": usb, "on": on,
                          "pick": bool(name)})
            c += len(chs)
        self.chans = chans

    async def load_snapshot(self, n: int):
        if not (1 <= n <= SNAPSHOTS) or not self.e.xair.connected:
            return
        await self.backup(f"before loading snapshot {n}")
        self.busy = f"Loading snapshot {n}…"
        self.e.version += 1
        try:
            self.e.xair.send("/-snap/load", int(n), force=True)
            await asyncio.sleep(1.5)
            await self._read_channels()
        finally:
            self.busy = ""
        name = next((s["name"] for s in self.snaps if s["n"] == n), "")
        self.note = f"Snapshot {n}{' ' + name if name else ''} loaded – pick the channels to use"
        self.read_t = time.time()
        self.e.version += 1

    def ui(self) -> dict:
        return {"busy": self.busy, "hands_off": self.hands_off, "note": self.note,
                "backups": self.list()[:12], "snaps": self.snaps, "chans": self.chans,
                "read": bool(self.read_t)}


def _pair_name(a: str, b: str) -> str:
    """"Keys L" + "Keys R" → "Keys"; otherwise the first non-empty name."""
    for suf in (" L", " R", "L", "R", " l", " r"):
        if a.endswith(suf):
            a = a[: -len(suf)].rstrip()
            break
    return a or b
