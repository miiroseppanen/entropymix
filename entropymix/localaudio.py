"""This computer as the mixer: entropymix plays the sound itself, in stereo, with no extra hardware.

Pick "This computer · stereo" in Setup → Mixer or in the Setup guide ("No mixer"). The X Air
client then hands its OSC messages to LocalMixer instead of the network – the same canonical
XR18 messages the engine sends to a real mixer – and LocalMixer turns them into a gain matrix:

    16 input channels ──(channel fader × mute × send to bus 1–6, pan to Main L/R)──► 8 mixes
    8 mixes ──(bus fader × on)──(/routing/aux/NN/src: AUX k plays bus k)──► the device's outputs

So panning, glides, Everywhere, the crossfader, DDJ faders, scenes and the speaker test all
work unchanged. The computer's own output (built-in speakers or the headphone jack) has two
channels: the "This computer · stereo" preset puts speaker L on bus 1 and R on bus 2. A sound
device with 4+ outputs (a USB interface) gets the 4-speaker preset; output k always plays AUX k.

Where the sound comes from (16 input channels, channel n = input n): each deck (stereo pair
2n-1/2n) has its own choice, kept in local/loops/decks.json:
  - "mixxx": Mixxx's deck through a virtual input device – BlackHole 16ch (free). Mixxx sends
    Deck 1–4 to BlackHole 1–8, exactly like the XR18's USB 1–8. BlackHole is only opened while a
    deck plays Mixxx; until it is installed such a deck plays its sample.
  - "file": a sample – the deck's own audio file if one was loaded (Play file; the browser
    decodes any format to 44.1 kHz 16-bit stereo; loading picks "file" for that deck), else a
    built-in loop on decks 1–4 (beat, bass, pad, percussion), so the stereo field can be heard
    with nothing installed at all.
  - "live": this computer's input (built-in mic or line in).
  - "visual": visual only – entropymix listens to the computer's sound and only draws it; nothing
    plays. The Mac's sound reaches it through BlackHole (a Multi-Output Device: speakers +
    BlackHole), else the default input (the microphone) is heard. The stereo signal is split by
    frequency into four decks: Deck 1 = bass, Deck 2 = mids, Deck 3 = highs, Deck 4 = everything,
    each with its own automatic level (it fills the meters whatever the volume), and the tempo is
    found from the beat (onset autocorrelation), so synced motion follows the music.
The speaker test's noise and sweep are made here too and added to the test source's channels.

The sound runs in its own process (sounddevice / PortAudio + numpy, requirements-audio.txt),
so the web server, OSC and garbage collection never cause dropouts. The two share the gain
matrix and the meters through shared memory; every change ramps, so nothing clicks. If the audio process dies it is started again within a second, with the
same gains. Input and output may be different devices (BlackHole and the built-in output run
on different clocks): a small buffer between them is read slightly faster or slower to keep
its fill steady (drift correction by resampling, ±0.2 %, inaudible).

What keeps it clean: gains arrive as one complete set (GainBank), and the callback follows them
over some ten milliseconds, so motion at 30 steps a second sounds continuous. A linked limiter
(Limiter) holds the outputs under -0.3 dBFS without changing the balance between speakers.
Effects run until their tail has died away, also behind a closed return, so an old tail never
comes back. tools/bench_audio.py measures all this without a sound card.

Not done here (an XR18 does them): channel / bus EQ, preamps. FX returns 1–4 are made here
(FxSlot, pedalboard): reverbs and the stereo delay. Automatic search
never picks this on its own.
"""
from __future__ import annotations

import gc
import logging
import math
import multiprocessing as mp
import queue
import sys
import threading
import time
from typing import Callable

from .demo import DemoMixer, CHANNELS, SILENT
from .xair import fader_to_db, XAIR_TAP_POST

log = logging.getLogger("localaudio")

LOCAL_IP = "local"
LOCAL_INFO = {"name": "This computer", "model": "This computer", "fw": "local audio"}
RATE = 44100
NIN = CHANNELS        # 16 input channels, like the XR18
NMIX = 8              # buses 1–6, Main L, Main R
MAIN_L_IX, MAIN_R_IX = 6, 7
NOUT = 8              # at most this many device outputs are used
NFX = 4               # FX slots 1–4 (XR18: sends = mixes 07–10, returns /rtn/1–4)
NPAR = 16             # /fx/N/par/01–16
# what sits in each FX slot to begin with (X Air /fx/N/type): Hall, Stereo Delay, Plate, Room
LOCAL_FX = {"1": 0, "2": 10, "3": 5, "4": 3}
NLV = NIN + NMIX + NOUT + 2 * NFX + NFX   # meters: inputs, mixes, outputs, FX returns L/R, FX sends
# X Air /routing/aux/NN/src values: Bus1 = 26 … Bus6 = 31, L = 36, R = 37
_SRC_MIX = {**{25 + b: b - 1 for b in range(1, 7)}, 36: MAIN_L_IX, 37: MAIN_R_IX}
INPUTS = ("decks", "auto", "mixxx", "loops", "visual")
# what one deck plays: "mixxx" = its BlackHole pair (Mixxx's deck), "file" = its own file or
# built-in loop (a sample), "live" = this computer's input (mic / line in)
DECK_MODES = ("mixxx", "file", "live")
NDECKS = NIN // 2
BUILTIN = ("Built-in beat", "Built-in bass", "Built-in pad", "Built-in percussion")
BUILTIN_BPM = 124.0   # the built-in loops' tempo (make_loops)
FILE_MAX_S = 600      # an own file plays at most 10 minutes (then loops)
CONFIG: dict = {}     # [local] from config.toml, set by the engine before the mixer is picked


SMOOTH_S = 0.012      # gains follow a change with this time constant (30 steps a second sound continuous)
CEILING = 10 ** (-0.3 / 20)   # the limiter's ceiling, -0.3 dBFS
INFO = ("p50", "p95", "p99", "max", "over", "xruns", "limit_db", "blocks")   # the engine's own health


def _gain(f) -> float:
    db = fader_to_db(float(f or 0))
    return 0.0 if db == -math.inf else 10 ** (db / 20)


# ---------------------------------------------------------------- shared with the audio process
class GainBank:
    """Every gain the audio side needs, handed over as one set. The engine writes the next of a
    few slots and then turns the number; the audio side copies the slot the number points to and
    checks that the writer hasn't come round again meanwhile. So a block never mixes the sends of
    one moment with the routing of another, and neither side ever waits for the other."""
    SLOTS = 4
    PARTS = (("g", NIN * NMIX), ("b", NMIX), ("r", NMIX * NOUT), ("fs", NIN * NFX),
             ("rg", NFX * NMIX), ("fx", NFX * (1 + NPAR)), ("fw", NFX * NMIX))
    SIZE = sum(n for _, n in PARTS)

    def __init__(self, shared: dict):
        self.bank, self.seq = shared["bank"], shared["seq"]
        self.now = {k: [0.0] * n for k, n in self.PARTS}     # the writer's last set

    def write(self, **parts):
        for k, v in parts.items():
            if v is not None:
                self.now[k] = v
        row = [v for k, _ in self.PARTS for v in self.now[k]]
        n = self.seq[0] + 1
        at = (n % self.SLOTS) * self.SIZE
        self.bank[at:at + self.SIZE] = row
        self.seq[0] = n

    def reader(self, np):
        """A function that returns the newest complete set: {name: array}, its own copy."""
        a = np.ctypeslib.as_array(self.bank).reshape(self.SLOTS, self.SIZE)
        buf, cut, o = np.zeros(self.SIZE, dtype=np.float32), {}, 0
        for k, n in self.PARTS:
            cut[k] = slice(o, o + n)
            o += n

        def read():
            for _ in range(4):
                n = self.seq[0]
                buf[:] = a[n % self.SLOTS]
                if self.seq[0] - n < self.SLOTS - 1:          # the slot was not written meanwhile
                    break
            return {k: buf[c].copy() for k, c in cut.items()}
        return read


def new_shared(ctx) -> dict:
    """The shared memory between the engine and the audio process."""
    return {"bank": ctx.RawArray("f", GainBank.SLOTS * GainBank.SIZE), "seq": ctx.RawArray("q", 1),
            "pos": ctx.RawArray("d", NDECKS + 1),      # where each deck's sample is (s; -1 = not a sample), and when
            "lv": ctx.RawArray("f", NLV), "info": ctx.RawArray("f", len(INFO))}


# ---------------------------------------------------------------- the effects (audio side)
class FxSlot:
    """One FX slot played by this computer: a reverb or a stereo delay made with pedalboard
    (Spotify's audio library, JUCE inside), set from the same X Air parameters the engine sends
    an XR18 (fxctl.py: /fx/N/type, /fx/N/par/NN). Other effect types stay silent."""
    REVERBS = {0: (0.2, 5.0), 5: (0.5, 10.0), 1: (0.2, 7.3), 3: (0.3, 29.0), 4: (0.3, 29.0), 2: (0.3, 29.0)}
    DLY = 10

    def __init__(self, pb, np):
        self.pb, self.np = pb, np
        self.key = None
        self.board = None
        self.kind = ""
        self.quiet = 0            # samples since anything went in or came out
        self.asleep = True        # nothing to play: skipped until something goes in

    @staticmethod
    def _log(v, lo, hi):
        return lo * (hi / lo) ** min(1.0, max(0.0, float(v)))

    def set(self, typ: int, par):
        """Type and parameters (par[0] = par 01). Rebuilt when the type changes, else retuned."""
        key = (typ, tuple(round(float(v), 4) for v in par))
        if key == self.key:
            return
        pb, lg = self.pb, self._log
        lo_cut, hi_cut = lg(par[6], 10, 500), lg(par[7], 200, 20000)
        level = 10 ** ((float(par[5]) * 24 - 12) / 20) if par[5] else 1.0
        if typ in self.REVERBS:
            dlo, dhi = self.REVERBS[typ]
            decay = lg(par[1], dlo, dhi)            # seconds
            size = float(par[2])                     # 0..1 of the type's size range
            pre = float(par[0]) * 0.2                # pre-delay 0–200 ms
            room = min(0.98, 0.35 + 0.11 * decay)
            if self.kind != "reverb" or self.board is None:
                self.rev = pb.Reverb(wet_level=1.0, dry_level=0.0, width=1.0)
                self.pre = pb.Delay(delay_seconds=0.0, feedback=0.0, mix=1.0)
                self.hp, self.lp, self.gain = pb.HighpassFilter(), pb.LowpassFilter(), pb.Gain()
                self.board = pb.Pedalboard([self.pre, self.hp, self.lp, self.rev, self.gain])
                self.kind = "reverb"
            self.pre.delay_seconds = max(0.0, pre)
            self.rev.room_size = room
            self.rev.damping = max(0.05, 0.6 - 0.45 * size)   # bigger rooms ring brighter
        elif typ == self.DLY:
            t = max(0.001, (1 + 2999 * float(par[1])) / 1000.0)
            fb = min(0.95, max(0.0, (float(par[9]) + float(par[10])) / 2))
            if self.kind != "delay" or self.board is None:
                self.dly = pb.Delay(delay_seconds=t, feedback=fb, mix=1.0)
                self.hp, self.lp, self.gain = pb.HighpassFilter(), pb.LowpassFilter(), pb.Gain()
                self.board = pb.Pedalboard([self.hp, self.lp, self.dly, self.gain])
                self.kind = "delay"
            self.dly.delay_seconds, self.dly.feedback = t, fb
        else:
            self.board, self.kind = None, ""
            self.key = key
            return
        self.hp.cutoff_frequency_hz = lo_cut
        self.lp.cutoff_frequency_hz = hi_cut
        self.gain.gain_db = 20 * math.log10(max(1e-4, level))
        self.key = key

    def process(self, x):
        """x: (n, 2) float32 → (n, 2), the effect only (100 % wet)."""
        if self.board is None:
            return self.np.zeros_like(x)
        y = self.board(self.np.ascontiguousarray(x.T), RATE, reset=False)
        return y.T

    def run(self, send):
        """send: (n,) what goes in → (n, 2), or None when there is nothing to hear. Runs until
        the tail has died away, whether or not anyone listens to the return: an effect that is
        merely left waiting would play its old tail when the return opens again."""
        if self.board is None:
            return None
        loud = bool(self.np.abs(send).max() > 1e-6)
        if self.asleep and not loud:
            return None
        out = self.process(self.np.repeat(send[:, None], 2, axis=1)).astype(self.np.float32)
        if loud or float(self.np.abs(out).max()) > 1e-5:     # -100 dBFS
            self.asleep, self.quiet = False, 0
        else:
            self.quiet += len(send)
            gap = self.dly.delay_seconds if self.kind == "delay" else self.pre.delay_seconds
            if self.quiet > (gap + 0.5) * RATE:              # longer than between two echoes
                self.asleep = True
                self.board.reset()
        return out


# ---------------------------------------------------------------- the mix (numpy, audio side)
def mix_block(np, x, g0, g1, b0, b1, route, extra=None):
    """One audio block. x: (n, NIN) input; g0 → g1: (NIN, NMIX) sends, ramped over the block;
    b0 → b1: (NMIX,) mix gains (bus faders / on), ramped; route: (NMIX, nout) which mix plays
    on each output; extra: (n, NMIX) more signal in the mixes (the FX returns). Returns
    (outputs (n, nout), mixes (n, NMIX) before the bus fader)."""
    n = x.shape[0]
    r = (np.arange(1, n + 1, dtype=np.float32) / n)[:, None]
    m0, m1 = x @ g0, x @ g1
    mixes = m0 + (m1 - m0) * r                    # linear ramp: no zipper noise, no clicks
    if extra is not None:
        mixes = mixes + extra
    bus = b0 + (b1 - b0) * r
    return (mixes * bus) @ route, mixes


class Limiter:
    """Keeps every output under CEILING. All outputs are turned down together (linked), so the
    place of a sound doesn't shift when it works. It looks LOOK samples ahead (1.5 ms, the only
    delay it adds) and lets go slowly. Below the ceiling the sound passes untouched."""
    LOOK, RELEASE_S = 64, 0.15

    def __init__(self, np, nch: int, rate: int = RATE):
        self.np, self.k = np, math.exp(-1 / (self.RELEASE_S * rate))
        self.buf = np.zeros((self.LOOK, nch), dtype=np.float32)      # sound on its way out
        self.need = np.zeros(2 * self.LOOK, dtype=np.float64)         # cuts asked for lately
        self.cut = 0.0             # how much it turns down now (0 = nothing)
        self.worst = 0.0           # the most since last asked (for the status line)

    def process(self, y):
        np, n, L = self.np, len(y), self.LOOK
        joined = np.concatenate((self.buf, y))
        self.buf = joined[n:].copy()
        out = joined[:n]
        pk = np.abs(y).max(axis=1).astype(np.float64)
        top = float(pk.max()) if n else 0.0
        if top <= CEILING and self.cut < 1e-5 and not self.need.any():
            self.cut = 0.0
            return out
        # the cut each sample needs, falling back exponentially after a peak
        a = 1.0 - CEILING / np.maximum(pk, CEILING)
        t = np.arange(1, n + 1)
        fall = self.k ** t
        held = np.maximum(np.maximum.accumulate(a / fall), self.cut) * fall
        self.cut = float(held[-1])
        # held for LOOK samples, then averaged over LOOK: a smooth way down that is there in time
        seq = np.concatenate((self.need, held))
        self.need = seq[-2 * L:].copy()
        if self.need.max() < 1e-5:
            self.need[:] = 0.0
        w = np.lib.stride_tricks.sliding_window_view(seq, L).max(axis=1)     # len n + L + 1
        c = np.cumsum(np.concatenate(([0.0], w)))
        g = 1.0 - (c[L:] - c[:-L]) / L
        g = g[1:n + 1]                              # the cut that is right for the sample leaving now
        self.worst = max(self.worst, 1.0 - float(g.min()))
        return out * g[:, None].astype(np.float32)


class Ring:
    """Input → output buffer between two devices on different clocks. Read with a rate a hair
    above or below 1 (linear interpolation) so the fill stays near the target: no clicks from
    dropped or repeated blocks, and the delay stays put. A device that asks for its sound in
    bursts (Bluetooth) can still empty it: then the buffer fades out instead of cutting, grows
    by half (up to ~0.4 s) and fades back in, so it settles after a gap or two."""

    def __init__(self, np, nch: int, cap: int = RATE, target: int = 768):
        self.np, self.cap, self.target = np, cap, target
        self.buf = np.zeros((cap, nch), dtype=np.float32)
        self.w = 0                 # samples written so far
        self.r = 0.0               # read position (fractional)
        self.fema = float(target)  # smoothed fill
        self.under = 0             # underruns (input missing): for the status line
        self.started = False
        self.fade_in = False

    def write(self, x):
        np, n = self.np, len(x)
        idx = (self.w + np.arange(n)) % self.cap
        self.buf[idx] = x
        self.w += n

    def fill(self) -> float:
        return self.w - self.r

    def read(self, n: int):
        np = self.np
        f = self.fill()
        if not self.started:                       # wait for the first target worth of input
            if f < self.target:
                return np.zeros((n, self.buf.shape[1]), dtype=np.float32)
            self.started, self.r, self.fema = True, float(self.w - self.target), float(self.target)
            self.fade_in = True
            f = self.target
        if f < n + 2 or f > self.cap - 2 * n:       # input stopped, came in a burst too late, or a big jump
            self.under += 1
            self.started = False
            out = np.zeros((n, self.buf.shape[1]), dtype=np.float32)
            m = int(f) - 1
            if 0 < m < n:                           # what is left, faded out: a dip, not a click
                i0 = (int(self.r) + np.arange(m)) % self.cap
                out[:m] = self.buf[i0] * np.linspace(1.0, 0.0, m, dtype=np.float32)[:, None]
            if f <= self.cap - 2 * n:               # it ran dry: keep more in hand from now on
                self.target = min(self.cap // 2 - 2 * n, int(self.target * 1.5))
            return out
        self.fema += 0.01 * (f - self.fema)
        ratio = 1.0 + max(-0.002, min(0.002, (self.fema - self.target) * 2e-6))
        pos = self.r + np.arange(n) * ratio
        i0 = np.floor(pos).astype(np.int64)
        frac = (pos - i0).astype(np.float32)[:, None]
        a, b = self.buf[i0 % self.cap], self.buf[(i0 + 1) % self.cap]
        self.r += n * ratio
        y = a + (b - a) * frac
        if self.fade_in:                            # back after a gap: fade in, never a step
            self.fade_in = False
            y = y * np.linspace(0.0, 1.0, n, dtype=np.float32)[:, None]
        return y


def make_loops(np, rate: int = RATE, bpm: float = 124.0, bars: int = 4):
    """Built-in loops: 8 channels = four stereo 'decks' (beat, bass, pad, percussion), each at
    about -18…-26 dBFS RMS, a few seconds long, seamless."""
    beat = 60.0 / bpm
    n = int(round(bars * 4 * beat * rate))
    t = np.arange(n) / rate
    rng = np.random.default_rng(3)
    out = np.zeros((n, 8), dtype=np.float32)

    def env(pos, length, decay):              # repeating exponential hits
        ph = (t - pos) % length
        return np.exp(-ph / decay)

    # deck 1: kick on every beat, open hat on the off-beat
    ph = t % beat
    kick = np.sin(2 * np.pi * (45 * ph + 90 * 0.03 * (1 - np.exp(-ph / 0.03)))) * np.exp(-ph / 0.18)
    hat = rng.standard_normal(n) * env(beat / 2, beat, 0.03)
    hat = hat - np.concatenate(([0], hat[:-1]))   # brighter: first difference
    out[:, 0] = 0.4 * kick + 0.08 * hat
    out[:, 1] = 0.4 * kick + 0.08 * np.roll(hat, 40)
    # deck 2: bass – a sawtooth riff on 16ths, softened
    notes = [36, 36, 48, 36, 39, 36, 43, 41] * (bars * 2)
    step = beat / 4
    k = np.minimum((t / step).astype(int), len(notes) * 4 - 1) % len(notes)
    f = 440 * 2 ** ((np.array(notes)[k] - 69) / 12)
    phase = 2 * np.pi * np.cumsum(f / rate)
    tone = np.sin(phase) + 0.45 * np.sin(2 * phase) + 0.2 * np.sin(3 * phase)   # a soft saw: 3 harmonics
    bass = 0.22 * tone * np.exp(-((t % step) / 0.09))
    out[:, 2] = out[:, 3] = bass
    # deck 3: pad – a minor chord, detuned left and right, breathing over the bars
    swell = 0.5 - 0.5 * np.cos(2 * np.pi * t / (bars * 4 * beat))
    for side, det in ((4, 0.997), (5, 1.003)):
        s = sum(np.sin(2 * np.pi * 440 * 2 ** ((m - 69) / 12) * det * t) for m in (57, 60, 64, 69))
        out[:, side] = 0.09 * s * (0.4 + 0.6 * swell)
    # deck 4: percussion – a clap on 2 and 4 and a shaker on 16ths, panned apart
    clap = rng.standard_normal(n) * env(beat, 2 * beat, 0.06)
    shaker = rng.standard_normal(n) * env(0, beat / 4, 0.015)
    out[:, 6] = 0.4 * clap + 0.1 * shaker
    out[:, 7] = 0.4 * np.roll(clap, 120) + 0.1 * np.roll(shaker, 300)
    out[:, 6:8] = 0.5 * np.tanh(3 * out[:, 6:8])      # soft-clipped: a clap with less crest
    out *= np.minimum(1.0, 0.6 / np.maximum(np.abs(out).max(axis=0), 1e-9))   # peaks at most -4.4 dBFS
    fade = 64                                     # the loop's seam
    out[:fade] *= np.linspace(0, 1, fade, dtype=np.float32)[:, None]
    out[-fade:] *= np.linspace(1, 0, fade, dtype=np.float32)[:, None]
    return out


class Loop:
    def __init__(self, sig):
        self.sig, self.pos = sig, 0

    def read(self, np, n: int):
        idx = (self.pos + np.arange(n)) % len(self.sig)
        self.pos = (self.pos + n) % len(self.sig)
        return self.sig[idx]


class Visualizer:
    """Visual only: the computer's stereo sound → four deck signals for the meters and the map.

    Each block the last WIN samples are analysed (FFT, Hann window) into bass / mids / highs; each
    band and the whole signal get their own slowly falling peak, so every deck reaches 0 dBFS at
    its recent loudest whatever the volume (an automatic gain). The deck signal is the sound
    itself scaled to that level, so the meters move with the music. The beat: an onset curve
    (rises in bass + overall level) over the last ~6 s, autocorrelated; the strongest lag between
    80 and 170 BPM is the tempo (None until it is clear)."""

    WIN = 2048
    BANDS = ((20.0, 150.0), (150.0, 2000.0), (2000.0, 16000.0))
    BPM_MIN, BPM_MAX = 80.0, 170.0

    def __init__(self, np, block: int, rate: int = RATE):
        self.np, self.block, self.rate = np, block, rate
        self.hist = np.zeros(self.WIN, dtype=np.float32)
        self.win = np.hanning(self.WIN).astype(np.float32)
        f = np.fft.rfftfreq(self.WIN, 1.0 / rate)
        self.masks = [(f >= lo) & (f < hi) for lo, hi in self.BANDS]
        self.peak = np.full(4, 1e-4)
        self.fps = rate / block                     # onset frames per second
        self.env = np.zeros(int(6 * self.fps), dtype=np.float32)
        self.ei = 0
        self.prev = 0.0
        self.bpm: float | None = None

    def process(self, s):
        """s: (frames, 2) float32 → (frames, 8): decks 1–4 as stereo pairs."""
        np = self.np
        n = len(s)
        mono = s.mean(axis=1)
        if n >= self.WIN:
            self.hist[:] = mono[-self.WIN:]
        else:
            self.hist = np.roll(self.hist, -n)
            self.hist[-n:] = mono
        spec = np.abs(np.fft.rfft(self.hist * self.win)) ** 2
        amps = np.array([math.sqrt(float(spec[m].sum())) for m in self.masks] + [math.sqrt(float(spec.sum()))])
        fall = 0.9995 ** (n / 256)                  # about −0.7 dB a second
        self.peak = np.maximum(amps, np.maximum(self.peak * fall, 1e-4))
        lv = np.where(amps > 1e-3, amps / self.peak, 0.0)   # 0..1, silence stays silent
        o = 0.5 * lv[0] + 0.5 * lv[3]               # onset: rises in bass and overall level
        self.env[self.ei % len(self.env)] = max(0.0, o - self.prev)
        self.ei += 1
        self.prev = o
        pk = float(np.abs(s).max())
        x = np.zeros((n, 8), dtype=np.float32)
        if pk > 1e-5:
            for k in range(4):
                x[:, 2 * k:2 * k + 2] = s * (lv[k] / pk)
        return x

    def tempo(self) -> float | None:
        """The beat in BPM from the onset curve (call about once a second)."""
        np = self.np
        if self.ei < len(self.env):
            return self.bpm
        e = np.roll(self.env, -(self.ei % len(self.env))).astype(np.float64)
        e -= e.mean()
        if e.std() < 1e-4:
            self.bpm = None
            return None
        m = len(e)
        fe = np.fft.rfft(e, 2 * m)
        ac = np.fft.irfft(fe * np.conj(fe))[:m]
        lo, hi = int(60 * self.fps / self.BPM_MAX), int(60 * self.fps / self.BPM_MIN) + 1
        k = lo + int(np.argmax(ac[lo:hi]))
        if ac[k] < 0.15 * ac[0]:                    # no clear beat
            return self.bpm
        if 1 <= k < m - 1:                          # parabolic peak for a finer lag
            a, b, c = ac[k - 1], ac[k], ac[k + 1]
            d = (a - 2 * b + c)
            k = k + (0.5 * (a - c) / d if d else 0.0)
        bpm = 60 * self.fps / k
        if self.bpm and abs(bpm - self.bpm) / self.bpm < 0.04:
            bpm = self.bpm + 0.3 * (bpm - self.bpm)   # steady: small changes glide
        self.bpm = round(bpm, 1)
        return self.bpm


# ---------------------------------------------------------------- the audio process
def _find(sd, want: str, kind: str):
    """A device index by part of its name (case-insensitive), with channels of that kind."""
    key = "max_input_channels" if kind == "input" else "max_output_channels"
    for i, d in enumerate(sd.query_devices()):
        if want.lower() in d["name"].lower() and d[key] > 0:
            return i
    return None


def _audio_process(*args):
    """The audio process. The callback shares Python with the loop that opens devices and works out the
    numbers: Python hands over at once when the callback wants to run (by default it may take 5 ms,
    nearly a whole block) and never stops to look for garbage (nothing here makes cycles as it plays)."""
    sys.setswitchinterval(0.0002)
    gc.freeze()
    gc.disable()
    _audio_main(*args)


def _audio_main(shared: dict, ctl, stat, cfg: dict):
    """Runs in the audio process: opens the devices and mixes until told to stop."""
    import numpy as np
    import sounddevice as sd

    block = int(cfg.get("blocksize", 256))
    gains = GainBank(shared).reader(np)
    lv = np.ctypeslib.as_array(shared["lv"])
    info, where = np.ctypeslib.as_array(shared["info"]), np.ctypeslib.as_array(shared["pos"])
    try:
        import pedalboard as pb
        fx_missing = ""
    except Exception:                               # noqa: BLE001 – no reverb, the rest plays
        pb, fx_missing = None, "pip install pedalboard"

    def fx_slot(p):
        """An effect ready to play, made outside the audio callback (building one takes a while)."""
        f = FxSlot(pb, np)
        f.set(int(p[0]), p[1:])
        f.process(np.zeros((block, 2), dtype=np.float32))
        return f
    first = gains()["fx"].reshape(NFX, 1 + NPAR)
    fx = [fx_slot(first[k]) for k in range(NFX)] if pb else []
    fx_types = [int(first[k, 0]) for k in range(len(fx))]
    fx_next: list = [None] * NFX                     # a slot's new effect, waiting for the callback to take it
    st = {"ok": False, "error": "", "out": "", "outs": 0, "in": "", "source": "", "under": 0, "fx_missing": "",
          "rate": RATE, "block": block, "latency_ms": 0.0}

    def report(**kw):
        st.update(kw)
        try:
            stat.put_nowait(dict(st))
        except Exception:                          # noqa: BLE001
            pass

    # output: [local] output = part of a device name, "" = the system's default output
    # the device lists are read once per process (PortAudio's own list is fixed until it starts
    # again): a Bluetooth speaker connected later shows up after a rescan (AudioHost.rescan)
    try:
        all_devs = list(sd.query_devices())
        report(devices=[{"name": d["name"], "outs": int(d["max_output_channels"])}
                        for d in all_devs if d["max_output_channels"] > 0],
               inputs=[{"name": d["name"], "ins": int(d["max_input_channels"])}
                       for d in all_devs if d["max_input_channels"] > 0])
    except Exception:                               # noqa: BLE001
        pass
    try:
        want = str(cfg.get("output", "") or "")
        dev_out = _find(sd, want, "output") if want else None
        if want and dev_out is None:                # e.g. Bluetooth speakers switched off
            report(missing_out=want)
        if dev_out is None:
            dev_out = sd.default.device[1]
        odev = sd.query_devices(dev_out, "output")
    except Exception as e:                          # noqa: BLE001
        report(error=f"no sound output: {e}")
        return
    nout = max(1, min(NOUT, int(odev["max_output_channels"])))
    built = make_loops(np)
    decks = [Loop(built[:, 2 * k:2 * k + 2]) if k < 4 else None for k in range(NDECKS)]

    # how much input to keep in hand before it plays: 3 blocks, or more when the output itself
    # buffers a lot (Bluetooth asks for its sound in bursts); set once the output is open
    hold = {"target": 3 * block}

    def seamless(sig):
        """A file loops: its last 20 ms are cross-faded into its start, so the loop has no click."""
        m = min(len(sig) // 4, int(0.02 * RATE))
        if m < 16:
            return sig
        a = np.linspace(0.0, 1.0, m, dtype=np.float32)[:, None]
        out = sig[:len(sig) - m].copy()
        out[:m] = sig[:m] * a + sig[len(sig) - m:] * (1 - a)    # linear: never louder than the file
        return out

    def load_file(n: int, path: str | None):
        """Deck n (1-based) plays this file (16-bit stereo PCM, 44.1 kHz), or its built-in loop."""
        k = n - 1
        if not 0 <= k < NDECKS:
            return
        if path:
            try:
                raw = np.fromfile(path, dtype="<i2")[:FILE_MAX_S * RATE * 2]
                sig = (raw[:len(raw) // 2 * 2].reshape(-1, 2).astype(np.float32) / 32768.0)
                if len(sig) > RATE // 10:
                    decks[k] = Loop(seamless(sig))
                    return
            except Exception as e:                  # noqa: BLE001
                report(error=f"deck {n}: {e}")
        decks[k] = Loop(built[:, 2 * k:2 * k + 2]) if k < 4 else None

    for n, path in (cfg.get("files") or {}).items():
        load_file(int(n), path)
    test = {"sig": None, "ch": [], "pos": 0}
    tsig: dict = {}
    src = {"kind": "", "ring": None, "stream": None, "vis": None}
    modes = {int(n): m for n, m in (cfg.get("modes") or {}).items() if m in DECK_MODES}
    live = {"decks": {n for n, m in modes.items() if m == "live"}, "ring": None, "stream": None, "nch": 0}

    def open_live():
        """The Mac's own input (built-in mic, line in or any input device): opened while a deck
        uses it, channel 1 → the deck's L, channel 2 (or 1 again) → R."""
        want = bool(live["decks"]) and src["kind"] != "visual"
        if not want:
            if live["stream"] is not None:
                try:
                    live["stream"].close()
                except Exception:                   # noqa: BLE001
                    pass
            live.update(ring=None, stream=None, nch=0)
            report(live_in="")
            return
        if live["stream"] is not None:
            return
        try:
            name = str(cfg.get("live_input", "") or "")
            dev = _find(sd, name, "input") if name else sd.default.device[0]
            di = sd.query_devices(dev, "input")
            nch = min(2, int(di["max_input_channels"]))
            ring = Ring(np, 2, target=hold["target"])

            def cb(indata, frames, t, status):
                x = indata[:, :nch]
                ring.write(x if nch == 2 else np.repeat(x, 2, axis=1))
            s = sd.InputStream(device=dev, channels=nch, samplerate=RATE, blocksize=block,
                               dtype="float32", callback=cb, latency="low")
            s.start()
            live.update(ring=ring, stream=s, nch=nch)
            report(live_in=di["name"])
        except Exception as e:                      # noqa: BLE001
            report(live_in="", error=f"input: {e} – on a Mac allow the microphone for the Terminal / Python")
    now = {"g": np.zeros((NIN, NMIX), dtype=np.float32), "b": np.zeros(NMIX, dtype=np.float32),   # starts silent
           "r": np.zeros((NMIX, nout), dtype=np.float32), "fs": np.zeros((NIN, NFX), dtype=np.float32),
           "wl": np.zeros((NFX, NMIX), dtype=np.float32), "wr": np.zeros((NFX, NMIX), dtype=np.float32)}
    playing: list = [None] * NDECKS                 # what each deck plays: a change fades over one block
    # a show is on: a Mixxx deck that goes missing is silent, never suddenly a sample. A deck that has
    # played its sample all along (no BlackHole on this computer) goes on with it.
    strict = {"on": bool(cfg.get("strict")), "keep": set(range(NDECKS))}
    limiter = Limiter(np, nout)
    ms = np.zeros(2048, dtype=np.float32)           # how long the last blocks took to make
    count = {"n": 0, "over": 0, "xruns": 0}
    peak = np.zeros(NLV, dtype=np.float32)

    def open_input(choice: str):
        if src["stream"] is not None:
            try:
                src["stream"].close()
            except Exception:                       # noqa: BLE001
                pass
        src.update(kind="", ring=None, stream=None, vis=None)
        dev = None
        if choice == "visual":                      # visual only: the Mac's sound in, nothing out
            want = str(cfg.get("visual_input", "") or "BlackHole")
            dev = _find(sd, want, "input")
            try:
                dev = dev if dev is not None else sd.default.device[0]
                di = sd.query_devices(dev, "input")
                nch = min(2, int(di["max_input_channels"]))
                ring = Ring(np, 2, target=hold["target"])

                def vcb(indata, frames, t, status):
                    x = indata[:, :nch]
                    ring.write(x if nch == 2 else np.repeat(x, 2, axis=1))
                s = sd.InputStream(device=dev, channels=nch, samplerate=RATE, blocksize=block,
                                   dtype="float32", callback=vcb, latency="low")
                s.start()
            except Exception as e:                  # noqa: BLE001
                src["kind"] = "visual"
                report(source="visual", **{"in": ""}, bpm=None,
                       error=f"input: {e} – on a Mac allow the microphone for the Terminal / Python")
                return
            src.update(kind="visual", ring=ring, stream=s, vis=Visualizer(np, block))
            report(source="visual", **{"in": di["name"]}, bpm=None, error="")
            return
        if any(m == "mixxx" for m in modes.values()):   # only opened while a deck plays Mixxx
            dev = _find(sd, str(cfg.get("input", "") or "BlackHole"), "input")
        if dev is None:
            src["kind"] = "decks"
            report(source="decks", **{"in": ""}, bh=False, error="")
            return
        di = sd.query_devices(dev, "input")
        nin = min(NIN, int(di["max_input_channels"]))
        ring = Ring(np, NIN, target=hold["target"])

        def cb(indata, frames, t, status):
            x = np.zeros((frames, NIN), dtype=np.float32)
            x[:, :nin] = indata[:, :nin]
            ring.write(x)
        try:
            s = sd.InputStream(device=dev, channels=nin, samplerate=RATE, blocksize=block,
                               dtype="float32", callback=cb, latency="low")
            s.start()
        except Exception as e:                      # noqa: BLE001
            src["kind"] = "decks"
            report(source="decks", **{"in": ""}, bh=False, error=f"{di['name']}: {e}")
            return
        src.update(kind="decks", ring=ring, stream=s)
        strict["keep"] = set()
        report(source="decks", **{"in": di["name"]}, bh=True, error="")

    def wanted() -> dict:
        """The newest gains, shaped for the mix. An FX return reaches mix b as wl × left + wr × right:
        half of each for a point, only its own side where the return is spread wide (fw)."""
        v = gains()
        rg, fw = v["rg"].reshape(NFX, NMIX), v["fw"].reshape(NFX, NMIX).clip(-1, 1)
        left, right = (1 - fw) / 2, (1 + fw) / 2
        k = rg * (0.5 ** 0.5 / np.sqrt(left ** 2 + right ** 2))      # as loud wide as narrow
        left, right = left * k, right * k
        left[:, MAIN_L_IX], right[:, MAIN_L_IX] = rg[:, MAIN_L_IX], 0
        left[:, MAIN_R_IX], right[:, MAIN_R_IX] = 0, rg[:, MAIN_R_IX]
        return {"g": v["g"].reshape(NIN, NMIX), "b": v["b"], "r": v["r"].reshape(NMIX, NOUT)[:, :nout],
                "fs": v["fs"].reshape(NIN, NFX), "wl": left, "wr": right, "fx": v["fx"].reshape(NFX, 1 + NPAR)}

    def follow(old, target, k):
        """One step towards the target; there exactly once it is close."""
        new = old + (target - old) * k
        return target if np.abs(target - new).max() < 1e-4 else new

    def deck_choice(k: int):
        m = modes.get(k + 1, "file")
        if m == "live":
            return ("live",)
        if m == "mixxx" and src["ring"] is not None:
            return ("mixxx",)
        if m == "mixxx" and strict["on"] and k not in strict["keep"]:
            return None                             # Mixxx is missing mid-show: silence, not a surprise
        return ("sample", decks[k]) if decks[k] is not None else None

    def callback(outdata, frames, t, status):
        t0 = time.perf_counter()
        x = np.zeros((frames, NIN), dtype=np.float32)
        ramp = (np.arange(1, frames + 1, dtype=np.float32) / frames)[:, None]
        if src["kind"] == "visual":
            if src["vis"] is not None:
                x[:, :8] = src["vis"].process(src["ring"].read(frames))
        else:                                       # each deck its own: Mixxx, a sample or the input
            mx = src["ring"].read(frames) if src["ring"] is not None else None
            li = live["ring"].read(frames) if live["ring"] is not None else None

            def sound(what, k):
                if what is None:
                    return 0.0
                if what[0] == "sample":
                    return what[1].read(np, frames)
                if what[0] == "live":
                    return li if li is not None else 0.0
                return mx[:, 2 * k:2 * k + 2] if mx is not None else 0.0
            for k in range(NDECKS):
                want, old = deck_choice(k), playing[k]
                y = sound(want, k)
                if want != old:
                    y = sound(old, k) * (1 - ramp) + y * ramp
                    playing[k] = want
                x[:, 2 * k:2 * k + 2] = y
                where[k] = want[1].pos / RATE if want is not None and want[0] == "sample" else -1.0
            where[NDECKS] = time.monotonic()
        sig = test["sig"]
        if sig is not None:                         # the speaker test's noise / sweep
            idx = (test["pos"] + np.arange(frames)) % len(sig)
            test["pos"] = (test["pos"] + frames) % len(sig)
            for c in test["ch"]:
                if 1 <= c <= NIN:
                    x[:, c - 1] += sig[idx]
        v = wanted()
        fxp = v.pop("fx")
        step = 1 - math.exp(-frames / (SMOOTH_S * RATE))
        new = {k: follow(now[k], v[k], step) for k in v}
        rtn_pk = np.zeros(2 * NFX, dtype=np.float32)
        snd_pk = np.zeros(NFX, dtype=np.float32)
        extra = None                                # the FX returns, added to the mixes
        if fx:
            f0, f1 = x @ now["fs"], x @ new["fs"]
            sends = f0 + (f1 - f0) * ramp           # (n, NFX), mono into each effect
            for k in range(NFX):
                snd_pk[k] = np.abs(sends[:, k]).max()
                nxt, fx_next[k] = fx_next[k], None
                if nxt is None and int(fxp[k, 0]) == fx_types[k]:
                    fx[k].set(fx_types[k], fxp[k, 1:])        # only new settings: at once
                wet = fx[k].run(sends[:, k])
                if nxt is not None:                 # another effect: the old one fades out as it comes in
                    wet2 = nxt.run(sends[:, k])
                    fx[k] = nxt
                    if wet is not None or wet2 is not None:
                        wet = (0 if wet is None else wet * (1 - ramp)) + (0 if wet2 is None else wet2 * ramp)
                if wet is None:
                    continue
                rtn_pk[2 * k:2 * k + 2] = np.abs(wet).max(axis=0)
                if extra is None:
                    extra = np.zeros((frames, NMIX), dtype=np.float32)
                for side, w in enumerate(("wl", "wr")):
                    a, b = now[w][k], new[w][k]
                    if a.any() or b.any():
                        extra += wet[:, side:side + 1] * (a + (b - a) * ramp)
        y, mixes = mix_block(np, x, now["g"], new["g"], now["b"], new["b"], new["r"], extra)
        if new["r"] is not now["r"] and not np.array_equal(new["r"], now["r"]):       # outputs re-routed: over the block too
            bus = mixes * (now["b"] + (new["b"] - now["b"]) * ramp)
            y = (bus @ now["r"]) * (1 - ramp) + y * ramp
        now.update(new)
        y = limiter.process(y)
        np.clip(y, -1.0, 1.0, out=y)               # never wrap around, whatever happens
        outdata[:] = 0.0 if src["kind"] == "visual" else y   # visual only: drawn, never played
        p = np.concatenate((np.abs(x).max(axis=0), np.abs(mixes).max(axis=0),
                            np.pad(np.abs(y).max(axis=0), (0, NOUT - nout)), rtn_pk, snd_pk))
        np.maximum(p, peak * 0.7, out=peak)       # peak hold with a quick fall
        lv[:len(peak)] = peak[:len(lv)]
        took = 1000 * (time.perf_counter() - t0)
        ms[count["n"] % len(ms)] = took
        count["n"] += 1
        count["over"] += took > 1000 * frames / RATE
        count["xruns"] += bool(status and getattr(status, "output_underflow", False))

    def health():
        """The callback's own numbers, worked out here and not in the callback."""
        n = min(count["n"], len(ms))
        if n:
            info[:4] = (*np.percentile(ms[:n], (50, 95, 99)), ms[:n].max())
        info[4:8] = (count["over"], count["xruns"], 20 * math.log10(max(1e-3, 1 - limiter.worst)), count["n"])
        limiter.worst = 0.0

    def renew_fx():
        """An FX slot's type changed: make the new effect here, the callback fades over to it."""
        p = gains()["fx"].reshape(NFX, 1 + NPAR)
        for k in range(len(fx)):
            if int(p[k, 0]) != fx_types[k]:
                n = fx_slot(p[k])
                fx_types[k] = int(p[k, 0])
                fx_next[k] = n

    try:
        out = sd.OutputStream(device=dev_out, channels=nout, samplerate=RATE, blocksize=block,
                              dtype="float32", callback=callback, latency="low")
        hold["target"] = max(3 * block, int(0.5 * out.latency * RATE) + block)
        open_input(str(cfg.get("source", "auto")))
        open_live()
        out.start()
    except Exception as e:                          # noqa: BLE001
        report(error=f"{odev['name']}: {e}")
        return
    report(ok=True, out=odev["name"], outs=nout, latency_ms=round(1000 * out.latency, 1), fx_missing=fx_missing)
    t_slow = 0.0
    while True:
        try:
            msg = ctl.get(timeout=0.05)
        except queue.Empty:
            if fx:
                renew_fx()
            if time.monotonic() - t_slow < 1.0:
                continue
            t_slow = time.monotonic()
            health()
            ring = src["ring"]
            if ring is not None and ring.under != st["under"]:
                report(under=ring.under)
            if src["vis"] is not None:
                b = src["vis"].tempo()
                if b != st.get("bpm"):
                    report(bpm=b)
            continue
        if msg[0] == "stop":
            break
        if msg[0] == "source":
            open_input(msg[1])
            open_live()
        elif msg[0] == "modes":
            old_mx = any(m == "mixxx" for m in modes.values())
            modes.clear()
            modes.update({int(n): m for n, m in msg[1].items() if m in DECK_MODES})
            live["decks"] = {n for n, m in modes.items() if m == "live"}
            if src["kind"] != "visual" and old_mx != any(m == "mixxx" for m in modes.values()):
                open_input("decks")                 # BlackHole only while a deck plays Mixxx
            open_live()
        elif msg[0] == "strict":
            strict.update(on=bool(msg[1]), keep=set(range(NDECKS)) if src["ring"] is None else set())
        elif msg[0] == "file":
            load_file(int(msg[1]), msg[2])
        elif msg[0] == "test":
            kind, chans = msg[1], list(msg[2])
            if kind is None:
                test["sig"] = None
            else:
                if kind not in tsig:
                    from .testsound import pink_signal, sweep_loop
                    tsig[kind] = np.asarray(pink_signal() if kind == "noise" else sweep_loop(),
                                            dtype=np.float32)
                test.update(ch=chans, pos=0)
                test["sig"] = tsig[kind]
    out.close()
    if src["stream"] is not None:
        src["stream"].close()


def _bpm(v) -> float | None:
    try:
        b = float(v)
    except (TypeError, ValueError):
        return None
    return round(b, 2) if 40 <= b <= 250 else None


class AudioHost:
    """Starts the audio process and keeps it running. Owns the shared gains and meters."""

    def __init__(self, cfg: dict | None = None):
        self.cfg = dict(cfg or {})
        self.ctx = mp.get_context("spawn")
        self.shared = new_shared(self.ctx)
        self.gains = GainBank(self.shared)
        self.strict = False                         # a show is on: see set_strict
        self.status: dict = {"ok": False, "error": "starting…", "out": "", "outs": 0, "in": "",
                             "source": "", "under": 0}
        self.source = str(self.cfg.get("source", "auto"))
        self.files: dict[int, dict] = {}            # deck -> {"path", "name"}: own files (see set_file)
        self.modes: dict[int, str] = {}             # deck -> "mixxx" / "file" / "live" (DECK_MODES)
        self._load_files()
        self.test: tuple = (None, [])
        self.missing = ""
        self.proc = None
        self.ctl = self.stat = None
        self._stop = threading.Event()
        self.restarts = 0
        try:
            import numpy  # noqa: F401
            import sounddevice  # noqa: F401
        except Exception as e:                      # noqa: BLE001 – incl. PortAudio missing (OSError)
            self.missing = "pip install -r requirements-audio.txt"
            self.status["error"] = f"sound needs numpy and sounddevice: {self.missing}"
            log.warning("Local audio not available (%s): %s", e, self.missing)
            return
        threading.Thread(target=self._watch, daemon=True, name="localaudio").start()

    # the engine's side
    def set_gains(self, g: list[float], b: list[float], r: list[float], fs=None, rg=None, fx=None, fw=None):
        self.gains.write(g=g, b=b, r=r, fs=fs, rg=rg, fx=fx, fw=fw)

    def set_strict(self, on: bool):
        """While a show is on, a Mixxx deck whose input is missing stays silent (else it plays its
        sample, so the field can be heard before Mixxx is set up)."""
        self.strict = bool(on)
        self._send(("strict", self.strict))

    def health(self) -> dict:
        """How the sound engine is doing: ms per block (of the budget), blocks that took too long,
        dropouts the sound device reported, and how much the limiter turned down in the last second."""
        v = list(self.shared["info"])
        return {"budget": round(1000 * int(self.cfg.get("blocksize", 256)) / RATE, 2),
                **{k: round(x, 2) for k, x in zip(INFO, v)}}

    def position(self, n: int) -> float | None:
        """Seconds into deck n's own file or built-in loop at this moment, None = it plays something else."""
        if self.source == "visual" or not 1 <= n <= NDECKS or not self.status.get("ok"):
            return None
        pos, at = self.shared["pos"][n - 1], self.shared["pos"][NDECKS]
        age = time.monotonic() - at
        return pos + age if pos >= 0 and at and age < 0.5 else None

    def one(self, n: int) -> float | None:
        """Where a bar begins in deck n's sound (seconds into it): the built-in loops start on the 1,
        a file's 1 is what the user has tapped, None = not known."""
        f = self.files.get(n)
        return f.get("one") if f else 0.0

    def set_one(self, n: int, pos: float):
        """The user says a bar begins here in deck n's own file. Kept with the file."""
        import json
        f, d = self.files.get(n), self._dir()
        if not f or d is None:
            return
        f["one"] = round(float(pos), 3)
        try:
            (d / f"deck{n}.json").write_text(json.dumps({"name": f["name"], "bpm": f.get("bpm"), "one": f["one"]}), encoding="utf-8")
        except OSError:
            pass

    def levels(self) -> list[float]:
        return list(self.shared["lv"])

    @property
    def live(self) -> list[int]:
        """Decks that play this computer's input (mic / line in)."""
        return sorted(n for n, m in self.modes.items() if m == "live")

    def set_source(self, choice: str):
        """"visual" (visual only) or the decks: "decks" keeps each deck's own choice, "mixxx" /
        "auto" turn them all to Mixxx, "loops" all to samples (the older all-at-once choices)."""
        if choice not in INPUTS:
            return
        if choice in ("mixxx", "auto", "loops"):
            m = "file" if choice == "loops" else "mixxx"
            self.modes = {n: ("live" if self.modes.get(n) == "live" else m) for n in range(1, NDECKS + 1)}
            self._save_modes()
            self._send(("modes", dict(self.modes)))
            choice = "decks"
        self.source = choice
        self._send(("source", choice))

    def set_mode(self, n: int, mode: str) -> bool:
        """What deck n plays: Mixxx's deck (BlackHole), its sample, or this computer's input."""
        if not 1 <= n <= NDECKS or mode not in DECK_MODES:
            return False
        self.modes[n] = mode
        self._save_modes()
        self._send(("modes", dict(self.modes)))
        if self.source == "visual":                 # picking a deck's sound plays the decks again
            self.source = "decks"
            self._send(("source", "decks"))
        return True

    def _save_modes(self):
        import json
        d = self._dir()
        if d is None:
            return
        try:
            d.mkdir(parents=True, exist_ok=True)
            (d / "decks.json").write_text(json.dumps({str(n): m for n, m in sorted(self.modes.items())}),
                                          encoding="utf-8")
        except OSError:
            pass

    def _dir(self):
        from pathlib import Path
        d = self.cfg.get("files_dir")
        return Path(d) if d else None

    def _load_files(self):
        import json
        d = self._dir()
        # each deck's choice; before decks.json there was one choice for all (+ live.json)
        old = "file" if self.source == "loops" else "mixxx"
        self.modes = {n: old for n in range(1, NDECKS + 1)}
        if self.source in ("mixxx", "auto", "loops"):
            self.source = "decks"
        if not d or not d.is_dir():
            return
        try:
            m = json.loads((d / "decks.json").read_text(encoding="utf-8"))
            self.modes.update({int(n): v for n, v in m.items() if v in DECK_MODES and 1 <= int(n) <= NDECKS})
        except (OSError, ValueError, TypeError, AttributeError):
            try:
                for n in json.loads((d / "live.json").read_text(encoding="utf-8")):
                    if 1 <= int(n) <= NDECKS:
                        self.modes[int(n)] = "live"
            except (OSError, ValueError, TypeError):
                pass
        for n in range(1, NDECKS + 1):
            pcm, meta = d / f"deck{n}.pcm", d / f"deck{n}.json"
            if pcm.exists():
                try:
                    m = json.loads(meta.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    m = {}
                self.files[n] = {"path": str(pcm), "name": m.get("name") or f"deck{n}", "bpm": _bpm(m.get("bpm")),
                                 "one": float(m["one"]) if isinstance(m.get("one"), (int, float)) else None}

    def set_file(self, n: int, data: bytes | None, name: str = "", bpm=None) -> bool:
        """Deck n's own file: 16-bit little-endian stereo PCM at 44.1 kHz (None = back to the
        built-in loop). Kept in local/loops/ so it plays again after a restart."""
        import json
        d = self._dir()
        if not 1 <= n <= NDECKS or d is None:
            return False
        pcm, meta = d / f"deck{n}.pcm", d / f"deck{n}.json"
        if data:
            d.mkdir(parents=True, exist_ok=True)
            tmp = pcm.with_suffix(".tmp")
            tmp.write_bytes(data[:FILE_MAX_S * RATE * 4])
            tmp.replace(pcm)
            meta.write_text(json.dumps({"name": str(name)[:120], "bpm": _bpm(bpm)}), encoding="utf-8")
            self.files[n] = {"path": str(pcm), "name": str(name)[:120] or f"deck{n}", "bpm": _bpm(bpm)}
            self._send(("file", n, str(pcm)))
            self.set_mode(n, "file")                # loaded straight onto this deck: it plays now
            return True
        else:
            for f in (pcm, meta):
                try:
                    f.unlink()
                except OSError:
                    pass
            self.files.pop(n, None)
        self._send(("file", n, self.files[n]["path"] if n in self.files else None))
        return True

    def set_live(self, n: int, on: bool) -> bool:
        """Deck n plays this computer's input (built-in mic or line in), or its sample again."""
        return self.set_mode(n, "live" if on else "file")

    def play_test(self, kind: str | None, channels: list[int]):
        self.test = (kind, list(channels))
        self._send(("test", kind, list(channels)))

    def stop(self):
        self._stop.set()
        self._send(("stop",))

    def _send(self, msg):
        if self.ctl is not None:
            try:
                self.ctl.put_nowait(msg)
            except Exception:                       # noqa: BLE001
                pass

    def _start(self):
        self.ctl, self.stat = self.ctx.Queue(), self.ctx.Queue()
        cfg = dict(self.cfg, source=self.source, files={n: f["path"] for n, f in self.files.items()},
                   modes={str(n): m for n, m in self.modes.items()}, strict=self.strict)
        self.proc = self.ctx.Process(target=_audio_process, args=(self.shared, self.ctl, self.stat, cfg),
                                     daemon=True, name="entropymix-audio")
        self.proc.start()
        if self.test[0]:
            self._send(("test", *self.test))

    def _watch(self):
        """Keeps the audio process alive: a crash is silence, so start it again at once (the
        gains are in shared memory and survive). Gives up retrying fast after 5 quick failures."""
        quick = 0
        while not self._stop.is_set():
            t0 = time.monotonic()
            self._start()
            while self.proc.is_alive() and not self._stop.is_set():
                try:
                    self.status = self.stat.get(timeout=0.5)
                except queue.Empty:
                    pass
                self._log_status()
            if self._stop.is_set():
                break
            self.status = dict(self.status, ok=False)
            if getattr(self, "_planned", False):    # asked for (another device, a rescan): not a crash
                self._planned = False
                continue
            quick = quick + 1 if time.monotonic() - t0 < 5 else 0
            self.restarts += 1
            log.warning("Audio process ended (%s), starting again", self.status.get("error") or "no error")
            self._stop.wait(0.5 if quick < 5 else 5.0)

    def _log_status(self):
        """One log line when the sound starts on a device or the inputs change, not per update."""
        s = self.status
        key = (bool(s.get("ok")), s.get("out"), s.get("outs"), s.get("in"), s.get("live_in"), s.get("missing_out"))
        if key == getattr(self, "_logged", None) or not s.get("ok"):
            return
        self._logged = key
        log.info("This computer plays on %s (%s outputs, %s ms)%s%s%s", s.get("out"), s.get("outs"),
                 s.get("latency_ms"), f" · Mixxx from {s['in']}" if s.get("in") else "",
                 f" · Mac input from {s['live_in']}" if s.get("live_in") else "",
                 f" · {s['missing_out']} not found" if s.get("missing_out") else "")

    def ui(self) -> dict:
        s = self.status
        return {"ok": bool(s.get("ok")), "error": s.get("error", ""), "out": s.get("out", ""),
                "outs": int(s.get("outs", 0)), "in": s.get("in", ""), "source": s.get("source", ""),
                "choice": self.source, "under": int(s.get("under", 0)), "restarts": self.restarts,
                "latency_ms": s.get("latency_ms", 0.0), "missing": self.missing,
                "output": self.cfg.get("output", "") or "", "devices": s.get("devices", []),
                "inputs": s.get("inputs", []), "missing_out": s.get("missing_out", ""),
                "live_input": self.cfg.get("live_input", "") or "", "mixxx_input": self.cfg.get("input", "") or "",
                "files": {str(n): {"name": f["name"], "bpm": f.get("bpm")} for n, f in sorted(self.files.items())},
                "builtin": list(BUILTIN), "live": self.live, "live_in": s.get("live_in", ""),
                "modes": {str(n): m for n, m in sorted(self.modes.items())}, "bh": bool(s.get("bh")),
                "bpm": s.get("bpm") if s.get("source") == "visual" else None,
                "fx_missing": s.get("fx_missing", "")}

    def deck_bpm(self, n: int) -> float | None:
        """Files & loops: deck n's tempo – its file's (found when it was loaded), the built-in
        loops' on decks 1–4, None for a silent deck or one on the computer's input."""
        if self.source == "visual":                 # visual only: the beat found in the sound, decks 1–4
            return _bpm(self.status.get("bpm")) if 1 <= n <= 4 else None
        if self.modes.get(n) == "live":
            return None                             # a microphone has no tempo of its own
        if self.modes.get(n) == "mixxx" and self.status.get("bh"):
            return None                             # Mixxx's deck: Mixxx tells its tempo
        f = self.files.get(n)
        if f:
            return f.get("bpm")
        return BUILTIN_BPM if 1 <= n <= len(BUILTIN) else None

    def set_input(self, which: str, name: str):
        """Which input device a deck reads: which = "live" (Mac input: a mic, line in, any
        input) or "mixxx" (BlackHole by default). "" = the default. Starts the audio again."""
        key = {"live": "live_input", "mixxx": "input"}.get(which)
        name = str(name or "")
        if not key or name == (self.cfg.get(key, "") or ""):
            return
        self.cfg[key] = name
        self.status = dict(self.status, ok=False, error="opening " + (name or "the default input") + "…")
        self._planned = True
        self._send(("stop",))

    def rescan(self):
        """Look for sound devices again (one connected after the start, e.g. Bluetooth speakers,
        or the Mac's output switched): the audio process starts again with a fresh device list."""
        self.status = dict(self.status, ok=False, error="looking for sound devices…")
        self._planned = True
        self._send(("stop",))

    def set_output(self, name: str):
        """Another sound output ("" = the system default): the audio process starts again on it."""
        name = str(name or "")
        if name == (self.cfg.get("output", "") or ""):
            return
        self.cfg["output"] = name
        self.status = dict(self.status, ok=False, error="opening " + (name or "the default output") + "…")
        self._planned = True
        self._send(("stop",))                       # the watchdog starts it again with the new output


# ---------------------------------------------------------------- the mixer the engine talks to
class LocalMixer(DemoMixer):
    """Answers like an XR18 (state, queries, /meters/1) and plays what it is told to."""

    def __init__(self, deliver: Callable[[bytes], None], host: AudioHost | None = None):
        super().__init__(deliver)
        self.host = host if host is not None else AudioHost(CONFIG)
        self._dirty = False
        self.wide: dict[int, dict[int, float]] = {}   # FX slot -> {bus: -1 (left) .. +1 (right)}, see set_wide
        self.push()

    def set_wide(self, slot: int, sides: dict[int, float]):
        """How wide FX return `slot` plays: for each speaker bus, which side of the stereo effect it
        gets (0 = both, as from one point). An XR18 return is one signal per send; here it needn't be."""
        sides = {int(b): round(min(1.0, max(-1.0, v)), 3) for b, v in sides.items() if 1 <= b <= 6 and abs(v) > 0.004}
        if sides != self.wide.get(slot, {}):
            self.wide[slot] = sides
            self._changed()

    def _changed(self):
        if self._dirty:
            return
        self._dirty = True
        try:
            import asyncio
            asyncio.get_running_loop().call_soon(self.push)
        except RuntimeError:                        # no loop (tests): right away
            self.push()

    def receive(self, dgram: bytes):
        from pythonosc.osc_message import OscMessage
        try:
            a = OscMessage(dgram).address
        except Exception:                           # noqa: BLE001
            return
        if a == "/xinfo":
            self._reply("/xinfo", LOCAL_IP, LOCAL_INFO["name"], LOCAL_INFO["model"], LOCAL_INFO["fw"])
            return
        if a == "/-snap/load":                      # no snapshots in this computer
            return
        super().receive(dgram)
        if a.startswith(("/ch/", "/bus/", "/lr/", "/routing/aux/", "/rtn/", "/fxsend/", "/fx/")):
            self._changed()

    @staticmethod
    def _default(a: str):
        if a.startswith("/fx/") and a.endswith("/type"):   # this computer's own effects (FxSlot)
            return LOCAL_FX.get(a.split("/")[2], 0)
        return DemoMixer._default(a)

    def fx_matrix(self) -> tuple[list[float], list[float], list[float]]:
        """(FX sends NIN×NFX, FX returns NFX×NMIX, FX type + parameters NFX×(1+NPAR)).
        A send is the channel's mix 07–10 level after its fader (XR18 default), times the
        FX send bus; a return reaches bus k with /rtn/N/mix/k/level after its fader, and
        Main L/R with its pan."""
        get = self._get
        fs = [0.0] * (NIN * NFX)
        for c in range(1, NIN + 1):
            p = f"/ch/{c:02d}/mix"
            if not int(get(f"{p}/on") or 0):
                continue
            fader = _gain(get(f"{p}/fader"))
            for k in range(1, NFX + 1):
                lvl = _gain(get(f"{p}/{6 + k:02d}/level"))
                if lvl:
                    fs[(c - 1) * NFX + k - 1] = lvl * fader
        rg = [0.0] * (NFX * NMIX)
        fx = [0.0] * (NFX * (1 + NPAR))
        for k in range(1, NFX + 1):
            snd = _gain(get(f"/fxsend/{k}/mix/fader")) if int(get(f"/fxsend/{k}/mix/on") or 0) else 0.0
            for c in range(NIN):
                fs[c * NFX + k - 1] *= snd
            p = f"/rtn/{k}/mix"
            fx[(k - 1) * (1 + NPAR)] = float(get(f"/fx/{k}/type") or 0)
            for n in range(1, NPAR + 1):
                v = self.state.get(f"/fx/{k}/par/{n:02d}")
                fx[(k - 1) * (1 + NPAR) + n] = float(v) if v is not None else (0.5 if n == 6 else 0.0)
            if not int(get(f"{p}/on") or 0):
                continue
            fader = _gain(get(f"{p}/fader"))
            for b in range(1, 7):
                lvl = _gain(get(f"{p}/{b:02d}/level"))
                if lvl:
                    rg[(k - 1) * NMIX + b - 1] = lvl * fader
            if int(get(f"{p}/lr") or 0) and fader:
                pan = min(1.0, max(0.0, float(get(f"{p}/pan"))))
                rg[(k - 1) * NMIX + MAIN_L_IX] = fader * math.cos(pan * math.pi / 2) * math.sqrt(2)
                rg[(k - 1) * NMIX + MAIN_R_IX] = fader * math.sin(pan * math.pi / 2) * math.sqrt(2)
        return fs, rg, fx

    def matrix(self) -> tuple[list[float], list[float], list[float]]:
        """(sends NIN×NMIX, mix gains NMIX, routing NMIX×NOUT) from the OSC state, row-major."""
        get = self._get
        g = [0.0] * (NIN * NMIX)
        for c in range(1, NIN + 1):
            p = f"/ch/{c:02d}/mix"
            if not int(get(f"{p}/on") or 0):
                continue                            # mute silences the channel's every send
            fader = _gain(get(f"{p}/fader"))
            for b in range(1, 7):
                lvl = _gain(get(f"{p}/{b:02d}/level"))
                if lvl:
                    post = int(get(f"{p}/{b:02d}/tap") or XAIR_TAP_POST) == XAIR_TAP_POST
                    g[(c - 1) * NMIX + b - 1] = lvl * (fader if post else 1.0)
            if int(get(f"{p}/lr") or 0) and fader:   # Main L/R: constant-power pan
                pan = min(1.0, max(0.0, float(get(f"{p}/pan"))))
                g[(c - 1) * NMIX + MAIN_L_IX] = fader * math.cos(pan * math.pi / 2)
                g[(c - 1) * NMIX + MAIN_R_IX] = fader * math.sin(pan * math.pi / 2)
        b = [0.0] * NMIX
        for k in range(1, 7):
            if int(get(f"/bus/{k}/mix/on") or 0):
                b[k - 1] = _gain(get(f"/bus/{k}/mix/fader"))
        if int(get("/lr/mix/on") or 0):
            b[MAIN_L_IX] = b[MAIN_R_IX] = _gain(get("/lr/mix/fader"))
        r = [0.0] * (NMIX * NOUT)
        for k in range(1, NOUT + 1):                # AUX k plays what /routing/aux/k/src says (bus k by default)
            if k <= 6:
                src = int(self.state.get(f"/routing/aux/{k:02d}/src", 25 + k) or 0)
                m = _SRC_MIX.get(src)
            else:
                m = (MAIN_L_IX, MAIN_R_IX)[k - 7]   # outputs 7–8 (a big interface): Main L/R
            if m is not None:
                r[m * NOUT + k - 1] = 1.0
        return g, b, r

    def push(self):
        self._dirty = False
        fw = [0.0] * (NFX * NMIX)
        for slot, sides in self.wide.items():
            for bus, v in sides.items():
                fw[(slot - 1) * NMIX + bus - 1] = v
        self.host.set_gains(*self.matrix(), *self.fx_matrix(), fw)

    def stop(self):
        super().stop()
        self.host.stop()

    def meters(self, t: float) -> list[float]:
        """X Air /meters/1 from the real signal: inputs (pre-fader), FX returns, buses 1–6
        (before the bus fader), FX sends, Main L/R (after its fader)."""
        lv = self.host.levels()

        def db(v: float) -> float:
            return max(SILENT, min(0.0, 20 * math.log10(v))) if v > 1e-5 else SILENT
        ch = [db(v) for v in lv[:NIN]]
        mixes = [db(v) for v in lv[NIN:NIN + NMIX]]
        lr = _gain(self._get("/lr/mix/fader")) if int(self._get("/lr/mix/on") or 0) else 0.0
        for k in (6, 7):                            # Main L/R after its fader, like the XR18
            mixes[k] = db(lv[NIN + k] * lr)
        o = NIN + NMIX + NOUT
        rtn = [db(v) for v in lv[o:o + 2 * NFX]] if len(lv) >= NLV else [SILENT] * 8
        snd = [db(v) for v in lv[o + 2 * NFX:o + 3 * NFX]] if len(lv) >= NLV else [SILENT] * 4
        vals = ch + [SILENT] * 2 + rtn + mixes[:6] + snd + mixes[6:8] + [SILENT] * 2
        return vals
