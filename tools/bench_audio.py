"""Measures the local audio engine (This computer) without a sound card: repeatable numbers for
what the listener would hear or miss. Nothing is played and no settings are read or written.

    python tools/bench_audio.py            # all measurements, about 20 s
    python tools/bench_audio.py --json     # the same as JSON

It runs the real audio callback (entropymix/localaudio.py) with a stand-in for the sound device
and reads the blocks it would have played. The times are this computer's: run it on the computer
that plays the show. Not measured here: the sound driver, the converter, the air.
"""
from __future__ import annotations

import json
import math
import queue
import sys
import threading
import time
import types
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from entropymix import localaudio as LA  # noqa: E402

RATE, BLOCK = LA.RATE, 256


class Rig:
    """The audio callback on its own: feed the decks from an array, turn the gains, read the output."""

    def __init__(self, decks: np.ndarray, nout: int = 2, tmp: Path | None = None):
        import tempfile
        self.dir = Path(tmp or tempfile.mkdtemp())
        files = {}
        for k in range(decks.shape[1] // 2):
            p = self.dir / f"d{k + 1}.pcm"
            (np.clip(decks[:, 2 * k:2 * k + 2], -1, 1) * 32767).astype("<i2").tofile(p)
            files[str(k + 1)] = str(p)
        self.cb, rig = None, self

        class Out:
            latency = 0.01

            def __init__(self, callback=None, **kw):
                rig.cb = callback

            def start(self):
                pass

            def close(self):
                pass
        sys.modules["sounddevice"] = types.SimpleNamespace(
            default=types.SimpleNamespace(device=[0, 0]), OutputStream=Out,
            query_devices=lambda d=None, kind=None: ({"name": "bench", "max_output_channels": nout, "max_input_channels": 0}
                                                     if d is not None else []))
        self.host = LA.AudioHost.__new__(LA.AudioHost)       # only its shared memory, no process
        import multiprocessing as mp
        ctx = mp.get_context("spawn")
        self.host.ctx = ctx
        self.host.shared = LA.new_shared(ctx)
        self.host.gains = LA.GainBank(self.host.shared)
        self.g = np.zeros((LA.NIN, LA.NMIX), np.float32)
        self.b = np.ones(LA.NMIX, np.float32)
        self.r = np.zeros((LA.NMIX, LA.NOUT), np.float32)
        for k in range(min(nout, LA.NMIX)):
            self.r[k, k] = 1
        self.fs = np.zeros((LA.NIN, LA.NFX), np.float32)
        self.rg = np.zeros((LA.NFX, LA.NMIX), np.float32)
        self.fx = np.zeros((LA.NFX, 1 + LA.NPAR), np.float32)
        self.nout = nout
        self.push()
        self.ctl, self.stat = queue.Queue(), queue.Queue()
        cfg = {"source": "decks", "files": files, "modes": {str(n): "file" for n in range(1, 9)}, "blocksize": BLOCK}
        threading.Thread(target=LA._audio_main, args=(self.host.shared, self.ctl, self.stat, cfg), daemon=True).start()
        t0 = time.time()
        while time.time() - t0 < 10:
            st = self.stat.get(timeout=10)
            if st["ok"]:
                break
            if st["error"]:
                raise RuntimeError(st["error"])
        self.times: list[float] = []

    def push(self):
        self.host.set_gains(self.g.ravel().tolist(), self.b.tolist(), self.r.ravel().tolist(),
                            self.fs.ravel().tolist(), self.rg.ravel().tolist(), self.fx.ravel().tolist())

    def run(self, seconds: float, each=None) -> np.ndarray:
        out = []
        for n in range(int(seconds * RATE / BLOCK)):
            if each:
                each(n * BLOCK / RATE)
            y = np.zeros((BLOCK, self.nout), np.float32)
            t = time.perf_counter()
            self.cb(y, BLOCK, None, None)
            self.times.append(time.perf_counter() - t)
            out.append(y)
        return np.concatenate(out)

    def close(self):
        self.ctl.put(("stop",))


def db(v: float) -> float:
    return round(20 * math.log10(max(float(v), 1e-9)), 1)


def rms(x) -> float:
    return float(np.sqrt(np.mean(np.square(x, dtype=np.float64))))


def tone(f: float, seconds: float, amp: float = 0.5) -> np.ndarray:
    t = np.arange(int(seconds * RATE)) / RATE
    return amp * np.sin(2 * np.pi * f * t)


def summing() -> dict:
    """Four decks with the same bass note meet in one speaker at 0 dB: how much of what comes out
    is distortion (anything but the note)?"""
    f = 100.0                                                # a whole number of cycles a second
    d = np.zeros((RATE * 2, 8), np.float32)
    d[:] = tone(f, 2, 0.5)[:, None]
    rig = Rig(d)
    for k in range(4):
        rig.g[2 * k, 0] = rig.g[2 * k + 1, 1] = 1.0
    rig.push()
    y = rig.run(3.0)[-RATE:, 0]
    rig.close()
    sp = np.abs(np.fft.rfft(y * np.hanning(len(y)))) ** 2
    k = int(round(f))
    note = sp[k - 3:k + 4].sum()
    rest = sp[20:].sum() - note
    return {"mix_peak_dbfs": db(4 * 0.5), "out_peak_dbfs": db(np.abs(y).max()),
            "distortion_db": round(10 * math.log10(max(rest / note, 1e-12)), 1),
            "samples_at_ceiling_pct": round(100 * float((np.abs(y) > 0.9999).mean()), 1)}


def fx_tail(kind: str) -> dict:
    """A click into the reverb / delay, the return closed at once, opened again after the tail
    would long be over: does the old tail come back?"""
    d = np.zeros((RATE * 60, 8), np.float32)
    d[RATE // 2:RATE // 2 + 2000, 0:2] = 0.8
    rig = Rig(d)
    typ, pars = (0, {2: 0.75, 3: 0.6, 6: 0.5, 7: 0.7, 8: 0.8}) if kind == "reverb" else \
        (10, {1: 1.0, 2: 0.12, 6: 0.5, 7: 0.7, 8: 0.9, 10: 0.5, 11: 0.5})
    rig.fx[0, 0] = typ
    for n, v in pars.items():
        rig.fx[0, n] = v
    rig.fs[0, 0] = rig.fs[1, 0] = 0.5
    rig.rg[0, 0] = rig.rg[0, 1] = 1.0
    rig.push()
    first = rig.run(0.62)
    rig.rg[:] = 0
    rig.push()
    rig.run(20.0)
    rig.rg[0, 0] = rig.rg[0, 1] = 1.0
    rig.push()
    again = rig.run(2.0)
    rig.close()
    return {"tail_dbfs": db(np.abs(first).max()), "comes_back_dbfs": db(np.abs(again).max())}


def motion() -> dict:
    """A steady 1 kHz tone travels between two speakers and back in 4 s; the engine gives new gains
    30 times a second. What is left when the ideal smooth movement is taken away = roughness."""
    d = np.zeros((RATE * 4, 8), np.float32)
    d[:, 0] = tone(1000, 4)
    rig = Rig(d)
    last = [-1]

    def each(t):
        k = int(t * 30)
        if k != last[0]:
            last[0] = k
            a = math.pi / 4 * (1 - math.cos(2 * math.pi * k / 30 / 4))
            rig.g[0, 0], rig.g[0, 1] = math.cos(a), math.sin(a)
            rig.push()
    y = rig.run(8.0, each)[-4 * RATE:, 0]
    rig.close()
    sp = np.abs(np.fft.rfft(y * np.hanning(len(y)))) ** 2     # 0.25 Hz a bin
    f = np.fft.rfftfreq(len(y), 1 / RATE)
    near, side = np.abs(f - 1000) < 6, (np.abs(f - 1000) >= 6) & (np.abs(f - 1000) < 400)
    return {"roughness_db": round(10 * math.log10(max(sp[side].sum() / sp[near].sum(), 1e-12)), 1)}


def mute_time() -> dict:
    """How long a mute takes to be silent, and the biggest step between two samples while it does."""
    d = np.zeros((RATE, 8), np.float32)
    d[:, 0] = 0.5                                             # a constant: a step in the gain is a step here
    rig = Rig(d)
    rig.g[0, 0] = 1
    rig.push()
    rig.run(0.5)
    rig.g[:] = 0
    rig.push()
    y = np.abs(rig.run(0.3)[:, 0])
    rig.close()
    loud = np.nonzero(y > 0.5 * 10 ** (-60 / 20))[0]
    return {"silent_after_ms": round(1000 * (loud[-1] + 1) / RATE, 1) if len(loud) else 0.0,
            "biggest_step_db": db(np.abs(np.diff(y)).max() / 0.5)}


def load() -> dict:
    """The time one audio block takes with four moving stereo decks and all four effects."""
    rng = np.random.default_rng(1)
    d = (0.2 * rng.standard_normal((RATE * 4, 8))).astype(np.float32)
    rig = Rig(d, nout=8)
    for k, typ in enumerate((0, 10, 5, 3)):
        rig.fx[k, 0] = typ
        rig.fx[k, 1:13] = 0.5
        rig.rg[k, :6] = 0.5
    rig.fs[:8, :] = 0.3
    rig.push()
    rig.run(0.5)
    rig.times.clear()

    def each(t):
        if int(t * 1000) % 33 < 6:
            rig.g[:8, :6] = 0.5 + 0.4 * math.sin(t)
            rig.push()
    rig.run(8.0, each)
    rig.close()
    ms = 1000 * np.array(rig.times)
    budget = 1000 * BLOCK / RATE
    return {"budget_ms": round(budget, 2), **{f"p{q}_ms": round(float(np.percentile(ms, q)), 2) for q in (50, 95, 99)},
            "max_ms": round(float(ms.max()), 2), "over_budget": int((ms > budget).sum()), "blocks": len(ms)}


def main():
    res = {"summing": summing(), "reverb_tail": fx_tail("reverb"), "delay_tail": fx_tail("delay"),
           "motion": motion(), "mute": mute_time(), "load": load()}
    if "--json" in sys.argv:
        print(json.dumps(res, indent=1))
        return
    for name, r in res.items():
        print(f"{name:12s} " + "  ".join(f"{k}={v}" for k, v in r.items()))


if __name__ == "__main__":
    main()
