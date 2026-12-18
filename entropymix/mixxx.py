"""Deck tempo from Mixxx, so nobody has to tap or type the BPM.

Mixxx sends it with a tiny controller mapping of its own (tools/mixxx/EntropyMix-Tempo.*).
Nothing has to be copied or switched on by hand:
  - at start EntropyMix copies the mapping into Mixxx's user controller folder(s), and
  - opens its own virtual MIDI port "EntropyMix Tempo" (macOS / Linux), which Mixxx lists as
    a controller. The one step left is in Mixxx: pick that controller, load "EntropyMix tempo
    out", enable. Mixxx remembers it. Start EntropyMix before Mixxx, so Mixxx sees the port.
An IAC bus (macOS) also works, e.g. on a system without virtual ports.
It runs next to the DDJ-SB mapping and doesn't touch it. Per deck N (MIDI channel N):

  pitch bend  → the deck's BPM × 50 (14-bit: 0.02 BPM steps, up to 327 BPM); 0 = not known
  note 1      → playing (velocity 127) / stopped (0)

Mixxx sends everything again every second, so values that stop coming (Mixxx closed, the
mapping turned off) are dropped after STALE_S and the tapped tempo takes over again.
Deck N is source N (the order in Setup → Inputs; FX returns skipped), as with the DDJ-SB.
"""
from __future__ import annotations

import asyncio
import logging
import os
import sys
import time
from pathlib import Path

from .engine import Engine

log = logging.getLogger("mixxx")

DECKS = 4
NOTE_PLAY = 1
BPM_SCALE = 50.0
STALE_S = 3.5
PORT_NAME = "EntropyMix Tempo"
MAPPING_DIR = Path(__file__).resolve().parents[1] / "tools" / "mixxx"
MAPPING_FILES = ("EntropyMix-Tempo.midi.xml", "EntropyMix-Tempo.js")


def mixxx_settings_dirs(home: Path | None = None) -> list[Path]:
    """Mixxx's settings folders that exist on this computer (the mapping goes in controllers/)."""
    home = home or Path.home()
    if sys.platform == "darwin":
        cands = [home / "Library/Containers/org.mixxx.mixxx/Data/Library/Application Support/Mixxx",
                 home / "Library/Application Support/Mixxx"]
    elif sys.platform.startswith("win"):
        cands = [Path(os.environ.get("LOCALAPPDATA", home / "AppData/Local")) / "Mixxx"]
    else:
        cands = [home / ".mixxx", home / ".local/share/mixxx"]
    out = []
    for p in cands:
        try:
            if p.is_dir():
                out.append(p)
        except OSError:                      # e.g. macOS privacy refused: treat as not there
            pass
    return out


def install_mapping(dirs: list[Path] | None = None) -> dict:
    """Copies the tempo mapping into Mixxx's controllers folder(s); only files that differ are
    written. Returns {"installed": [folders], "error": text or ""} for the UI."""
    dirs = mixxx_settings_dirs() if dirs is None else dirs
    done, err = [], ""
    for d in dirs:
        try:
            ctl = d / "controllers"
            ctl.mkdir(exist_ok=True)
            for name in MAPPING_FILES:
                src, dst = (MAPPING_DIR / name).read_bytes(), ctl / name
                if not dst.exists() or dst.read_bytes() != src:
                    tmp = dst.with_suffix(dst.suffix + ".tmp")
                    tmp.write_bytes(src)
                    tmp.replace(dst)
                    log.info("Mixxx tempo mapping copied to %s", dst)
            done.append(str(ctl))
        except OSError as e:
            err = f"{d}: {e.strerror or e}"
            log.warning("Could not copy the Mixxx tempo mapping into %s: %s", d, e)
    if not dirs:
        err = "Mixxx settings folder not found (start Mixxx once)"
    return {"installed": done, "error": err}


class MixxxTempo:
    def __init__(self, engine: Engine, port_match: str = "IAC"):
        self.engine, self.port_match = engine, port_match
        self.bpm: list[float | None] = [None] * DECKS
        self.play: list[bool] = [False] * DECKS
        self.seen = 0.0                        # monotonic time of the last message
        self.inp = None
        self.port = ""
        self.virt_in = self.virt_out = None     # our own port "EntropyMix Tempo" (Mixxx sends here)
        self.install: dict = {}
        self.loop: asyncio.AbstractEventLoop | None = None

    async def start(self):
        try:
            import mido
            import rtmidi  # noqa: F401  (mido's MIDI backend)
        except ImportError:
            log.warning("Mixxx tempo needs python-rtmidi (pip install -r requirements-xtouch.txt)")
            return
        self.loop = asyncio.get_running_loop()
        self.install = install_mapping()
        try:                                  # Mixxx pairs a controller's in and out by name: open both
            self.virt_in = mido.open_input(PORT_NAME, virtual=True, callback=self._midi_cb)
            self.virt_out = mido.open_output(PORT_NAME, virtual=True)
            log.info("MIDI port '%s' open for Mixxx's tempo", PORT_NAME)
        except Exception as e:                # Windows has no virtual ports: an IAC-like bus still works
            log.info("No virtual MIDI port (%s); listening on '%s' ports only", e, self.port_match)
        self._report()
        asyncio.create_task(self._connect_loop(mido))

    async def _connect_loop(self, mido):
        while True:
            try:
                names = [n for n in mido.get_input_names()
                         if self.port_match.lower() in n.lower() and PORT_NAME.lower() not in n.lower()]
                if self.inp is None and names:
                    self.inp = mido.open_input(names[0], callback=self._midi_cb)
                    self.port = names[0]
                    log.info("Listening for Mixxx tempo on %s", names[0])
                elif self.inp is not None and not names:
                    self._close()
            except Exception as e:
                log.debug("Mixxx tempo port not available: %s", e)
                self._close()
            self.expire()
            await asyncio.sleep(1)

    def _close(self):
        try:
            self.inp and self.inp.close()
        except Exception:
            pass
        self.inp = None

    def _midi_cb(self, msg):   # mido thread -> asyncio
        if self.loop:
            self.loop.call_soon_threadsafe(self.handle, msg)

    def handle(self, msg, now: float | None = None):
        ch = getattr(msg, "channel", None)
        if ch is None or not 0 <= ch < DECKS:
            return
        self.seen = time.monotonic() if now is None else now
        if msg.type == "pitchwheel":
            v = (msg.pitch + 8192) / BPM_SCALE
            self.bpm[ch] = round(v, 2) if v >= 20 else None
        elif msg.type in ("note_on", "note_off") and msg.note == NOTE_PLAY:
            self.play[ch] = msg.type == "note_on" and msg.velocity > 0
        else:
            return
        self._report()

    def expire(self, now: float | None = None):
        """Mixxx went quiet: forget its tempo, so a stale value never drives a gesture."""
        now = time.monotonic() if now is None else now
        if self.seen and now - self.seen > STALE_S:
            self.seen = 0.0
            self.bpm, self.play = [None] * DECKS, [False] * DECKS
            self._report()

    def _report(self):
        live = bool(self.seen)
        self.engine.set_deck_tempo([b if live else None for b in self.bpm], list(self.play))
        self.engine.set_ctl("mixxx", {"live": live, "port": self.port if self.inp else "",
                                      "virtual": PORT_NAME if self.virt_in else "",
                                      "installed": bool(self.install.get("installed")),
                                      "error": self.install.get("error", ""),
                                      "bpm": [round(b, 1) if b else None for b in self.bpm],
                                      "play": list(self.play)})
