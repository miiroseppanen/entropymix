"""Test sounds played straight from the computer that runs entropymix, so the speaker
test and the phone measurements need no deck or file.

macOS only, with the system's own `afplay` (no extra packages): it plays to the Mac's
current sound output, so that output must be the mixer's USB audio (XR18). The WAV has as
many channels as the highest channel of the test source and the sound only in that
source's channels, so it arrives on the USB returns that feed the source (USB n → channel n,
the usual Mixxx-over-USB routing)."""
from __future__ import annotations

import array
import atexit
import io
import logging
import math
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path

log = logging.getLogger(__name__)

RATE = 44100
# Arrival sweep: a log sweep SWEEP_F0..SWEEP_F1 Hz, SWEEP_T s long, then silence, repeating
# every SWEEP_P s. index.html builds the same sweep (SWEEP / sweepInv) – keep them in step.
SWEEP_F0, SWEEP_F1, SWEEP_T, SWEEP_P = 80.0, 12000.0, 1.0, 1.5
KINDS = ("noise", "sweep")


def pink_signal(seconds: float = 30.0, rate: int = RATE, rms_db: float = -18.0) -> list[float]:
    """Pink noise (Paul Kellet's filter), RMS at rms_db dBFS, faded at the ends (loops cleanly)."""
    rnd = random.Random(1).gauss
    b0 = b1 = b2 = b3 = b4 = b5 = b6 = 0.0
    n = int(seconds * rate)
    out = [0.0] * n
    for i in range(n):
        w = rnd(0.0, 1.0)
        b0 = 0.99886 * b0 + w * 0.0555179
        b1 = 0.99332 * b1 + w * 0.0750759
        b2 = 0.96900 * b2 + w * 0.1538520
        b3 = 0.86650 * b3 + w * 0.3104856
        b4 = 0.55000 * b4 + w * 0.5329522
        b5 = -0.7616 * b5 - w * 0.0168980
        out[i] = b0 + b1 + b2 + b3 + b4 + b5 + b6 + w * 0.5362
        b6 = w * 0.115926
    rms = (sum(v * v for v in out) / n) ** 0.5 or 1.0
    g = 10 ** (rms_db / 20) / rms
    fade = int(0.05 * rate)
    return [v * g * min(1.0, i / fade, (n - 1 - i) / fade) for i, v in enumerate(out)]


def sweep_signal(rate: int = RATE) -> list[float]:
    """One period: the sweep (short fades at its ends) and the silence after it, peak 1."""
    n, k = int(SWEEP_T * rate), math.log(SWEEP_F1 / SWEEP_F0)
    fade = int(0.005 * rate)
    out = [0.0] * int(round(SWEEP_P * rate))
    for i in range(n):
        t = i / rate
        f = min(1.0, i / fade, (n - 1 - i) / fade)
        out[i] = f * math.sin(2 * math.pi * SWEEP_F0 * SWEEP_T / k * (math.exp(t / SWEEP_T * k) - 1))
    return out


def sweep_loop(seconds: float = 90.0, rate: int = RATE, peak_db: float = -12.0) -> list[float]:
    """Whole periods only. A run of arrival measurements must fit in one play of the file:
    afplay's restart gap would shift the sweep's phase."""
    one = [v * 10 ** (peak_db / 20) for v in sweep_signal(rate)]
    return one * max(1, int(seconds / SWEEP_P))


def wav_bytes(sig: list[float], channels: list[int] | None = None, nch: int = 2,
              rate: int = RATE) -> bytes:
    """16-bit WAV with nch channels; the signal in the given channels (1-based), silence
    elsewhere. channels None = every channel."""
    mono = array.array("h", (max(-32767, min(32767, int(v * 32767))) for v in sig))
    pcm = array.array("h", bytes(2 * len(mono) * nch))
    for c in range(1, nch + 1):
        if not channels or c in channels:
            pcm[c - 1::nch] = mono
    if array.array("h", [1]).tobytes()[0] == 0:       # big-endian host
        pcm.byteswap()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(nch); w.setsampwidth(2); w.setframerate(rate); w.writeframes(pcm.tobytes())
    return buf.getvalue()


def default_output() -> str | None:
    """Name of the Mac's current sound output device (None if unknown)."""
    try:
        txt = subprocess.run(["system_profiler", "SPAudioDataType"], capture_output=True,
                             text=True, timeout=8).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    name = None
    for line in txt.splitlines():
        s = line.strip()
        if line.startswith("        ") and not line.startswith("          ") and s.endswith(":"):
            name = s[:-1]
        elif s == "Default Output Device: Yes":
            return name
    return None


class TestSound:
    def __init__(self):
        self.available = sys.platform == "darwin" and shutil.which("afplay") is not None
        self.kind: str | None = None
        self.channels: list[int] = []
        self._proc: subprocess.Popen | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._dir = Path(tempfile.mkdtemp(prefix="entropymix-test-"))
        self._sig: dict[str, list[float]] = {}
        self._device: tuple[float, str | None] = (0.0, None)
        atexit.register(self.stop)  # never leave afplay running after entropymix quits
        if self.available:          # system_profiler takes a second: ask it in the background
            threading.Thread(target=self._watch_device, daemon=True).start()

    def _watch_device(self):
        while True:
            self._device = (time.time(), default_output())
            time.sleep(10)

    def info(self) -> dict:
        return {"available": self.available, "playing": self.kind,
                "device": self._device[1] if self.available else None}

    def play(self, kind: str | None, channels: list[int]):
        """Loop kind ("noise" / "sweep") on these 1-based channels; None stops."""
        if kind not in KINDS or not channels or not self.available:
            return self.stop()
        if kind == self.kind and channels == self.channels and self._thread and self._thread.is_alive():
            return
        self.stop()
        self.kind, self.channels = kind, list(channels)
        self._stop = threading.Event()            # a fresh one: the old thread keeps its own
        self._thread = threading.Thread(target=self._loop, args=(kind, list(channels), self._stop), daemon=True)
        self._thread.start()
        log.info("Test sound: %s on channels %s (from this computer)", kind, channels)

    def _file(self, kind: str, channels: list[int]) -> Path:
        path = self._dir / f"{kind}-{'-'.join(map(str, channels))}.wav"
        if not path.exists():
            if kind not in self._sig:
                self._sig[kind] = pink_signal() if kind == "noise" else sweep_loop()
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(wav_bytes(self._sig[kind], channels, max(2, max(channels))))
            tmp.replace(path)
        return path

    def _loop(self, kind: str, channels: list[int], stop: threading.Event):
        try:
            path = self._file(kind, channels)          # in this thread: takes a moment
        except OSError as e:
            log.warning("Test sound file failed: %s", e)
            return
        while not stop.is_set():
            try:
                proc = subprocess.Popen(["afplay", str(path)])
            except OSError as e:
                log.warning("afplay failed: %s", e)
                break
            self._proc = proc
            while proc.poll() is None:
                if stop.wait(0.1):
                    proc.terminate()
                    break

    def stop(self):
        if self.kind:
            log.info("Test sound off")
        self.kind, self.channels = None, []
        self._stop.set()
        p, self._proc = self._proc, None
        if p and p.poll() is None:
            p.terminate()
