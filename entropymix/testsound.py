"""Test sounds played straight from the computer that runs entropymix, so the speaker
test and the phone measurements need no deck or file.

macOS only, with the system's own `afplay` (no extra packages). afplay plays to the Mac's
sound output, so while a test sound plays that output is switched to the mixer's USB audio
(found by name, CoreAudio over ctypes) and put back afterwards; with no mixer connected
nothing plays – never the Mac's own speakers. The WAV has as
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
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import wave
from typing import Callable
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


MIXER_RE = re.compile(r"x\s?air|\bxr?\s?1[268]\b|x18|xr18|behringer|midas", re.I)


class CoreAudio:
    """The few CoreAudio calls needed to find the mixer's USB audio device and make it the
    Mac's sound output while a test sound plays (ctypes, no extra packages). Any failure
    leaves ok False and the default output alone."""

    def __init__(self):
        import ctypes
        import ctypes.util
        self.c = ctypes
        self.ok = False
        try:
            self.ca = ctypes.CDLL(ctypes.util.find_library("CoreAudio"))
            self.cf = ctypes.CDLL(ctypes.util.find_library("CoreFoundation"))
        except (OSError, TypeError):
            return

        class Addr(ctypes.Structure):
            _fields_ = [("sel", ctypes.c_uint32), ("scope", ctypes.c_uint32), ("elem", ctypes.c_uint32)]
        self.Addr = Addr
        u32, vp = ctypes.c_uint32, ctypes.c_void_p
        self.ca.AudioObjectGetPropertyDataSize.argtypes = [u32, ctypes.POINTER(Addr), u32, vp, ctypes.POINTER(u32)]
        self.ca.AudioObjectGetPropertyData.argtypes = [u32, ctypes.POINTER(Addr), u32, vp, ctypes.POINTER(u32), vp]
        self.ca.AudioObjectSetPropertyData.argtypes = [u32, ctypes.POINTER(Addr), u32, vp, u32, vp]
        self.cf.CFStringGetCString.argtypes = [vp, ctypes.c_char_p, ctypes.c_long, u32]
        self.cf.CFStringGetCString.restype = ctypes.c_bool
        self.cf.CFRelease.argtypes = [vp]
        self.ok = True

    @staticmethod
    def _cc(code: str) -> int:
        return int.from_bytes(code.encode(), "big")

    def _addr(self, sel: str, scope: str = "glob"):
        return self.Addr(self._cc(sel), self._cc(scope), 0)

    def _get(self, obj: int, sel: str, scope: str = "glob") -> bytes | None:
        c = self.c
        a, size = self._addr(sel, scope), c.c_uint32(0)
        if self.ca.AudioObjectGetPropertyDataSize(obj, c.byref(a), 0, None, c.byref(size)) or not size.value:
            return None
        buf = c.create_string_buffer(size.value)
        if self.ca.AudioObjectGetPropertyData(obj, c.byref(a), 0, None, c.byref(size), buf):
            return None
        return buf.raw[:size.value]

    def devices(self) -> list[int]:
        raw = self._get(1, "dev#") or b""
        return [int.from_bytes(raw[i:i + 4], sys.byteorder) for i in range(0, len(raw), 4)]

    def name(self, dev: int) -> str:
        c = self.c
        a, size, ref = self._addr("lnam"), c.c_uint32(c.sizeof(c.c_void_p)), c.c_void_p()
        if self.ca.AudioObjectGetPropertyData(dev, c.byref(a), 0, None, c.byref(size), c.byref(ref)) or not ref.value:
            return ""
        out = c.create_string_buffer(512)
        ok = self.cf.CFStringGetCString(ref, out, 512, 0x08000100)      # UTF-8
        self.cf.CFRelease(ref)
        return out.value.decode("utf-8", "replace") if ok else ""

    def has_output(self, dev: int) -> bool:
        return bool(self._get(dev, "stm#", "outp"))

    def default_output(self) -> int | None:
        raw = self._get(1, "dOut")
        return int.from_bytes(raw[:4], sys.byteorder) if raw else None

    def set_default_output(self, dev: int) -> bool:
        c = self.c
        a, v = self._addr("dOut"), c.c_uint32(dev)
        return self.ca.AudioObjectSetPropertyData(1, c.byref(a), 0, None, 4, c.byref(v)) == 0

    def mixer_output(self) -> int | None:
        for d in self.devices():
            if self.has_output(d) and MIXER_RE.search(self.name(d)):
                return d
        return None


class TestSound:
    def __init__(self):
        self.available = sys.platform == "darwin" and shutil.which("afplay") is not None
        self.kind: str | None = None
        self.channels: list[int] = []
        self.error: str | None = None
        self._proc: subprocess.Popen | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._dir = Path(tempfile.mkdtemp(prefix="entropymix-test-"))
        self._sig: dict[str, list[float]] = {}
        self._restore: int | None = None           # the output to put back when the sound stops
        self.ca = CoreAudio() if self.available else None
        self.mixer: str | None = None                # the mixer's USB audio device, if connected
        self.local: Callable[[], object] | None = None   # -> AudioHost while this computer is the mixer
        atexit.register(self.stop)  # never leave afplay running after entropymix quits
        if self.available:
            threading.Thread(target=self._watch, daemon=True).start()

    def _watch(self):
        while True:
            try:
                d = self.ca.mixer_output() if self.ca and self.ca.ok else None
                self.mixer = self.ca.name(d) if d is not None else None
            except Exception:                         # noqa: BLE001 – never take the app down
                self.mixer = None
            time.sleep(5)

    def _host(self):
        return self.local() if self.local else None

    def info(self) -> dict:
        if self._host():
            return {"available": True, "playing": self.kind, "device": "this computer", "error": None}
        return {"available": self.available, "playing": self.kind, "device": self.mixer,
                "error": self.error}

    def _use_mixer(self) -> bool:
        """Make the mixer the Mac's sound output for the test (put back by stop)."""
        ca = self.ca
        if not (ca and ca.ok):
            self.error = "CoreAudio not reachable"
            return False
        d = ca.mixer_output()
        if d is None:
            self.error = "no mixer audio device: is the XR18 connected over USB?"
            return False
        cur = ca.default_output()
        if cur != d:
            if not ca.set_default_output(d):
                self.error = "could not switch the sound output to the mixer"
                return False
            if self._restore is None:
                self._restore = cur
        self.mixer, self.error = ca.name(d), None
        return True

    def _put_back(self):
        if self._restore is not None and self.ca and self.ca.ok:
            try:
                self.ca.set_default_output(self._restore)
            except Exception:                         # noqa: BLE001
                pass
        self._restore = None

    def play(self, kind: str | None, channels: list[int]):
        """Loop kind ("noise" / "sweep") on these 1-based channels of the mixer's USB audio;
        None stops. Never plays to anything but the mixer (not the Mac's own speakers).
        While this computer is the mixer the sound goes straight into its mix instead."""
        host = self._host()
        if host is not None:
            if kind == self.kind and channels == self.channels:
                return                            # already playing: keep the sweep's phase
            self.stop()
            if kind in KINDS and channels:
                host.play_test(kind, channels)
                self.kind, self.channels = kind, list(channels)
            return
        if kind not in KINDS or not channels or not self.available:
            return self.stop()
        if kind == self.kind and channels == self.channels and self._thread and self._thread.is_alive():
            return
        self.stop(put_back=False)
        if not self._use_mixer():
            log.warning("Test sound not played: %s", self.error)
            return self._put_back()
        self.kind, self.channels = kind, list(channels)
        self._stop = threading.Event()            # a fresh one: the old thread keeps its own
        self._thread = threading.Thread(target=self._loop, args=(kind, list(channels), self._stop), daemon=True)
        self._thread.start()
        log.info("Test sound: %s on USB %s of %s", kind, channels, self.mixer)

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

    def stop(self, put_back: bool = True):
        if self.kind:
            log.info("Test sound off")
        self.kind, self.channels = None, []
        host = self._host()
        if host is not None:
            host.play_test(None, [])
        self._stop.set()
        p, self._proc = self._proc, None
        if p and p.poll() is None:
            p.terminate()
        if put_back:
            self._put_back()
