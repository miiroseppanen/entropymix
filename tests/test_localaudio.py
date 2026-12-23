"""This computer as the mixer (entropymix/localaudio.py): the gain matrix from OSC, the mix,
drift correction, the audio process with a stand-in sound device, and the engine's side."""
import math
import queue
import sys
import threading
import time
import types

import pytest

np = pytest.importorskip("numpy")

from entropymix import localaudio as LA  # noqa: E402
from entropymix import xair as X  # noqa: E402


class FakeHost:
    def __init__(self, cfg=None):
        self.g = self.b = self.r = None
        self.source = "auto"
        self.cfg = {}
        self.tests = []
        self.lv = [0.0] * (LA.NIN + LA.NMIX + LA.NOUT)

    def set_gains(self, g, b, r, fs=None, rg=None, fx=None, fw=None):
        self.g, self.b, self.r = g, b, r
        self.fs, self.rg, self.fx = fs, rg, fx

    def levels(self):
        return self.lv

    def set_source(self, c):
        self.source = c

    def set_output(self, name):
        self.cfg["output"] = name

    def deck_bpm(self, n):
        return LA.BUILTIN_BPM if n <= 4 else None

    def play_test(self, kind, ch):
        self.tests.append((kind, list(ch)))

    def stop(self):
        pass

    def ui(self):
        return {"ok": True, "out": "Fake out", "outs": 2, "source": "loops", "choice": self.source}


class Shared(dict):
    """The shared memory, with the gains set by hand: put(g=…, b=…), or one value at (part, index)."""
    def __init__(self):
        import multiprocessing as mp
        super().__init__(LA.new_shared(mp.get_context("spawn")))
        self.bank = LA.GainBank(self)

    def put(self, **parts):
        self.bank.write(**{k: list(v) for k, v in parts.items()})

    def one(self, part, i, v):
        self.bank.now[part][i] = v
        self.bank.write()


def _osc(addr, *args):
    b = X.OscMessageBuilder(addr)
    for a in args:
        b.add_arg(a)
    return b.build().dgram


def test_matrix_follows_faders_sends_mutes_and_routing():
    m = LA.LocalMixer(lambda d: None, host=FakeHost())
    g = lambda c, k: m.host.g[(c - 1) * LA.NMIX + k]           # noqa: E731
    r = lambda k, out: m.host.r[k * LA.NOUT + out - 1]        # noqa: E731
    m.receive(_osc("/ch/01/mix/01/level", 0.75))              # 0 dB send to bus 1
    m.receive(_osc("/ch/01/mix/02/level", X.db_to_fader(-6.0)))
    assert abs(g(1, 0) - 1.0) < 1e-6 and abs(g(1, 1) - 10 ** (-6 / 20)) < 1e-3
    m.receive(_osc("/ch/01/mix/fader", X.db_to_fader(-10.0)))  # post-fader: the fader scales the send
    assert abs(g(1, 0) - 10 ** (-10 / 20)) < 1e-3
    m.receive(_osc("/ch/01/mix/01/tap", X.XAIR_TAP_PRE))       # pre-fader: it doesn't
    assert abs(g(1, 0) - 1.0) < 1e-6
    m.receive(_osc("/ch/01/mix/on", 0))                       # mute silences every send, pre too
    assert g(1, 0) == 0 and g(1, 1) == 0
    assert m.host.b[0] == 1.0 and r(0, 1) == 1.0 and r(1, 2) == 1.0   # AUX k plays bus k by default
    m.receive(_osc("/bus/1/mix/on", 0))                       # master mute
    assert m.host.b[0] == 0.0
    m.receive(_osc("/routing/aux/01/src", 36))                # AUX 1 = Main L
    assert r(LA.MAIN_L_IX, 1) == 1.0 and r(0, 1) == 0.0


def test_main_lr_pans_constant_power():
    m = LA.LocalMixer(lambda d: None, host=FakeHost())
    m.receive(_osc("/ch/03/mix/lr", 1))
    m.receive(_osc("/ch/03/mix/pan", 0.5))
    gl, gr = (m.host.g[2 * LA.NMIX + k] for k in (LA.MAIN_L_IX, LA.MAIN_R_IX))
    assert abs(gl - gr) < 1e-6 and abs(gl ** 2 + gr ** 2 - 1) < 1e-6


def test_mix_block_ramps_without_jumps():
    n = 256
    x = np.ones((n, LA.NIN), dtype=np.float32) * 0.0
    x[:, 0] = 1.0
    g0 = np.zeros((LA.NIN, LA.NMIX), dtype=np.float32)
    g1 = g0.copy(); g1[0, 0] = 1.0
    b = np.ones(LA.NMIX, dtype=np.float32)
    route = np.zeros((LA.NMIX, 2), dtype=np.float32); route[0, 0] = 1.0
    y, mixes = LA.mix_block(np, x, g0, g1, b, b, route)
    assert y.shape == (n, 2) and abs(y[-1, 0] - 1.0) < 1e-6 and y[0, 0] < 0.01
    assert np.max(np.abs(np.diff(y[:, 0]))) < 2.0 / n          # a ramp, not a step
    assert np.all(y[:, 1] == 0)


def test_ring_keeps_its_fill_when_the_clocks_drift():
    """Input runs 0.1 % fast against the output: the fill stays near the target and a sine
    comes through clean (no drops or repeats)."""
    ring = LA.Ring(np, 1, cap=44100, target=768)
    f, rate = 441.0, 44100
    t_in, outs, fills = 0, [], []
    for blk in range(3000):
        want_in = int(round((blk + 1) * 256 * 1.001)) - t_in   # the input clock is a hair fast
        tt = (t_in + np.arange(want_in)) / rate
        ring.write(np.sin(2 * np.pi * f * tt).astype(np.float32)[:, None])
        t_in += want_in
        outs.append(ring.read(256)[:, 0])
        fills.append(ring.fill())
    assert ring.under == 0
    assert max(fills[1000:]) - min(fills[1000:]) < 400 and abs(np.mean(fills[-500:]) - 768) < 300
    y = np.concatenate(outs[1000:])
    d2 = np.diff(y, 2)                       # a sine's 2nd difference is tiny; a click is not
    assert np.max(np.abs(d2)) < 0.01


def test_loops_are_four_stereo_decks_below_full_scale():
    sig = LA.make_loops(np)
    assert sig.shape[1] == 8 and sig.shape[0] > LA.RATE
    rms = 20 * np.log10(np.sqrt((sig ** 2).mean(axis=0)))
    assert np.all(rms > -30) and np.all(rms < -12) and np.abs(sig).max() <= 0.61


def test_meters_from_the_real_signal():
    h = FakeHost()
    m = LA.LocalMixer(lambda d: None, host=h)
    h.lv[0] = 0.5                                             # input 1 at -6 dBFS
    h.lv[LA.NIN + 1] = 0.25                                   # bus 2 at -12
    vals = m.meters(0.0)
    assert len(vals) == 40
    assert abs(vals[0] + 6.02) < 0.05 and vals[1] == LA.SILENT
    assert abs(vals[X.xair_meter_index(2)] + 12.04) < 0.05


def test_audio_process_plays_loops_test_sound_and_follows_gains(monkeypatch):
    """_audio_main with a stand-in sound device: the loops reach output 1 through bus 1, a mute
    silences it, the test noise is added to its channels."""
    blocks = []
    started = threading.Event()

    class OutStream:
        def __init__(self, callback=None, channels=2, blocksize=256, **kw):
            self.cb, self.ch, self.n, self.latency, self.go = callback, channels, blocksize, 0.005, False

        def start(self):
            self.go = True

            def run():
                while self.go:
                    out = np.zeros((self.n, self.ch), dtype=np.float32)
                    self.cb(out, self.n, None, None)
                    blocks.append(out.copy())
                    started.set()
                    time.sleep(0.001)
            threading.Thread(target=run, daemon=True).start()

        def close(self):
            self.go = False

    fake = types.SimpleNamespace(
        default=types.SimpleNamespace(device=(None, 0)),
        query_devices=lambda dev=None, kind=None: (
            {"name": "Fake speakers", "max_output_channels": 2, "max_input_channels": 0}
            if dev is not None else [{"name": "Fake speakers", "max_output_channels": 2, "max_input_channels": 0}]),
        OutputStream=OutStream, InputStream=None)
    monkeypatch.setitem(sys.modules, "sounddevice", fake)
    shared = Shared()
    mixer = LA.LocalMixer(lambda d: None, host=FakeHost())
    for c in (1, 2):                                          # deck 1 → bus 1 (L) at 0 dB
        mixer.receive(_osc(f"/ch/{c:02d}/mix/01/level", 0.75))
    mixer.receive(_osc("/bus/1/mix/fader", 0.75))
    h = mixer.host
    shared.put(g=h.g, b=h.b, r=h.r)
    ctl, stat = queue.Queue(), queue.Queue()
    th = threading.Thread(target=LA._audio_main, args=(shared, ctl, stat, {"source": "loops"}), daemon=True)
    th.start()
    assert started.wait(5)
    time.sleep(0.3)
    st = stat.get(timeout=2)
    while not stat.empty():
        st = stat.get()
    assert st["ok"] and st["out"] == "Fake speakers" and st["outs"] == 2 and st["source"] == "decks"
    y = np.concatenate(blocks[-50:])
    assert np.abs(y[:, 0]).max() > 0.1 and np.abs(y[:, 1]).max() == 0   # L plays, R silent
    assert max(shared["lv"][0], shared["lv"][1]) > 0.005           # input meter (a kick: the moment varies)
    mixer.receive(_osc("/ch/01/mix/on", 0)); mixer.receive(_osc("/ch/02/mix/on", 0))
    shared.put(g=h.g)
    time.sleep(0.2)
    n0 = len(blocks)
    time.sleep(0.2)
    assert np.abs(np.concatenate(blocks[n0:])).max() == 0          # muted
    mixer.receive(_osc("/ch/01/mix/on", 1)); shared.put(g=h.g)
    ctl.put(("source", "none"))                               # not a choice: stays on the loops
    ctl.put(("test", "noise", [1]))
    time.sleep(2.5)                                           # the pink noise is made once (pure Python)
    n0 = len(blocks)
    time.sleep(0.2)
    assert np.abs(np.concatenate(blocks[n0:])[:, 0]).max() > 0.05
    ctl.put(("stop",))
    th.join(5)
    assert not th.is_alive()


def test_engine_uses_the_stereo_layout_and_gives_the_rig_back(tmp_path, monkeypatch):
    import asyncio
    from entropymix.engine import Engine
    monkeypatch.setattr(LA, "AudioHost", FakeHost)

    async def run():
        e = Engine({"source": [{"name": "A", "channels": [1, 2]}]}, tmp_path / "s.json")
        e.apply_mixer_preset("quad_sub")
        e.move_speaker(0, -0.9, 0.95)                         # dragged to where it really stands
        rig = [dict(sp) for sp in e.speakers]
        e.set_master(0.0)
        assert "computer_stereo" not in [p["id"] for p in e.state()["mixer_presets"]]
        x = e.xair
        x.transport = object()
        x.on_message = e._on_osc
        e.select_mixer("local")
        assert e.local and not e.can_fx and e.state()["local"]["out"] == "Fake out"
        x.send("/xinfo")
        await asyncio.sleep(0.05)
        assert x.connected and x.info["model"] == LA.LOCAL_INFO["model"]
        conn = x.connected
        e._was_connected = False
        if conn and getattr(x, "demo", None) and not (e.local and e._use_local_preset()):
            e.configure_mixer()
        assert e.mixer_preset == "computer_stereo" and e.pre_local["preset"] == "quad_sub"
        assert [sp["bus"] for sp in e.speakers] == [1, 2] and not e.sub_bus
        assert e.master == -12.0                              # never starts at full level
        assert [p["id"] for p in e.state()["mixer_presets"]] == \
            ["computer_stereo", "computer_laptop", "computer_headphones", "computer_quad"]
        assert e.local_layout_for("MacBook Pro Speakers") == "computer_laptop"
        assert e.local_layout_for("External Headphones") == "computer_headphones"
        assert e.local_layout_for("AirPods Pro") == "computer_headphones" and e.local_layout_for("UMC404HD") is None
        e.apply_mixer_preset("computer_headphones")           # ears: omni, small area
        assert [sp["beam"] for sp in e.speakers] == [0, 0] and e.area == [2.0, 2.0]
        e.apply_mixer_preset("computer_stereo")
        assert e.tx_ui()["local"] and not e.tx_ui()["demo"]
        e._loops_tempo()                                      # files & loops: their tempo, Tap hidden
        assert e.tempo_from == "loops" and e.tempo_src == "mixxx" and e.deck_bpm == [124.0] and e.bpm == 124.0
        e.set_deck_tempo([None], [False])                     # Mixxx (not running) can't take it away
        assert e.tempo_from == "loops" and e.bpm == 124.0
        e.test_db = -40.0
        e.set_test(0, 1, "noise")                             # the test noise goes into the local mix
        assert e.test_db == -20.0                             # 2 outputs (the computer's own): starts at -20
        assert x.local.host.tests[-1] == ("noise", [1, 2])
        e.set_test(None, None)
        assert x.local.host.tests[-1] == (None, [])
        e.set_local_source("loops")
        assert x.local.host.source == "loops"
        e.set_local_output("UMC404HD")
        assert x.local.host.cfg["output"] == "UMC404HD"
        import json
        lay = json.loads((tmp_path / "layout.json").read_text())
        assert lay["local_output"] == "UMC404HD" and lay["local_source"] == "loops" and lay["mixer_ip"] == "local"
        e.select_mixer("demo")                                # away: the rig's own layout is back
        assert not e.local and e.mixer_preset == "quad_sub" and e.sub_bus == 5 and e.master == 0.0
        assert [(sp["bus"], round(sp["x"], 3), round(sp["y"], 3)) for sp in e.speakers] == \
            [(sp["bus"], round(sp["x"], 3), round(sp["y"], 3)) for sp in rig]   # positions kept
        x.demo.stop()

    asyncio.run(run())


def test_a_decks_own_file_plays_on_its_channels(tmp_path, monkeypatch):
    """A 16-bit stereo PCM file for deck 5 (inputs 9–10) replaces silence there; AudioHost keeps
    it in files_dir with its name and finds it again after a restart."""
    sine = (np.sin(2 * np.pi * 1000 * np.arange(LA.RATE) / LA.RATE) * 16000).astype("<i2")
    pcm = np.repeat(sine, 2).tobytes()                         # L = R
    blocks = []

    class OutStream:
        def __init__(self, callback=None, channels=2, blocksize=256, **kw):
            self.cb, self.ch, self.n, self.latency, self.go = callback, channels, blocksize, 0.005, False

        def start(self):
            self.go = True

            def run():
                while self.go:
                    out = np.zeros((self.n, self.ch), dtype=np.float32)
                    self.cb(out, self.n, None, None)
                    blocks.append(out.copy())
                    time.sleep(0.001)
            threading.Thread(target=run, daemon=True).start()

        def close(self):
            self.go = False

    dev = {"name": "Fake", "max_output_channels": 2, "max_input_channels": 0}
    monkeypatch.setitem(sys.modules, "sounddevice", types.SimpleNamespace(
        default=types.SimpleNamespace(device=(None, 0)),
        query_devices=lambda d=None, kind=None: dev if d is not None else [dev], OutputStream=OutStream))
    # the host side: saved with its name, found again
    host = LA.AudioHost.__new__(LA.AudioHost)
    host.cfg, host.files, host.ctl = {"files_dir": str(tmp_path / "loops")}, {}, None
    host.modes, host.source, host.status = {5: "mixxx"}, "decks", {}
    assert host.set_file(5, pcm, "sine.wav")
    again = LA.AudioHost.__new__(LA.AudioHost)
    again.cfg, again.files, again.source = dict(host.cfg), {}, "auto"
    again._load_files()
    assert again.files[5]["name"] == "sine.wav"
    assert host.modes[5] == "file" and again.modes[5] == "file"   # loaded onto deck 5: it plays the file
    assert again.modes[1] == "mixxx" and again.source == "decks"   # the other decks keep their choice
    # the audio side
    shared = Shared()
    shared.one("g", 8 * LA.NMIX + 1, 1.0)                        # input 9 → bus 2 (R) only
    shared.one("b", 1, 1.0)
    shared.one("r", 1 * LA.NOUT + 1, 1.0)
    ctl, stat = queue.Queue(), queue.Queue()
    cfg = {"source": "loops", "files": {5: host.files[5]["path"]}}
    th = threading.Thread(target=LA._audio_main, args=(shared, ctl, stat, cfg), daemon=True)
    th.start()
    time.sleep(0.4)
    y = np.concatenate(blocks[-40:])
    assert np.abs(y[:, 0]).max() == 0 and 0.4 < np.abs(y[:, 1]).max() < 0.5   # the sine, on R only
    ctl.put(("file", 5, None))                                # removed: deck 5 has no loop → silent
    time.sleep(0.3)
    n0 = len(blocks)
    time.sleep(0.2)
    assert np.abs(np.concatenate(blocks[n0:])).max() == 0
    ctl.put(("stop",))
    th.join(5)


def _music(bpm=126.0, secs=8.0, rate=LA.RATE):
    """A kick on every beat (55 Hz) and a hi-hat between (noise burst above 5 kHz), stereo."""
    t = np.arange(int(secs * rate)) / rate
    beat = 60.0 / bpm
    ph = t % beat
    kick = np.sin(2 * np.pi * 55 * t) * np.exp(-ph * 18)
    rng = np.random.default_rng(1)
    hh = np.diff(rng.standard_normal(len(t) + 1)) * np.exp(-((t + beat / 2) % beat) * 60) * 0.3
    m = (0.6 * kick + hh).astype(np.float32)
    return np.stack([m, m], axis=1)


def test_visualizer_splits_bands_with_own_gain_and_finds_the_beat():
    v = LA.Visualizer(np, 256)
    sig = _music() * 0.05                                     # quiet: the automatic gain fills the meters
    peaks = np.zeros(8)
    for i in range(0, len(sig) - 256, 256):
        x = v.process(sig[i:i + 256])
        peaks = np.maximum(peaks, np.abs(x).max(axis=0))
    assert np.all(peaks > 0.5) and np.all(peaks <= 1.0 + 1e-6)   # every deck reaches its own top
    b = v.tempo()
    assert b is not None and abs(b - 126.0) < 2.5, b
    silent = v.process(np.zeros((256, 2), dtype=np.float32))
    assert np.abs(silent).max() == 0


def test_visual_only_draws_but_never_plays(monkeypatch):
    """Visual only: the Mac's sound comes in (BlackHole), the meters move, the output stays silent."""
    blocks, started = [], threading.Event()
    sig = _music(secs=3.0)

    class InStream:
        def __init__(self, callback=None, channels=2, blocksize=256, **kw):
            self.cb, self.n, self.go, self.pos = callback, blocksize, False, 0

        def start(self):
            self.go = True

            def run():
                while self.go:
                    a = sig[self.pos:self.pos + self.n]
                    if len(a) < self.n:
                        self.pos, a = 0, sig[:self.n]
                    self.pos += self.n
                    self.cb(a.copy(), self.n, None, None)
                    time.sleep(0.001)
            threading.Thread(target=run, daemon=True).start()

        def close(self):
            self.go = False

    class OutStream(InStream):
        latency = 0.005

        def __init__(self, callback=None, channels=2, blocksize=256, **kw):
            super().__init__(callback, channels, blocksize)
            self.ch = channels

        def start(self):
            self.go = True

            def run():
                while self.go:
                    out = np.ones((self.n, self.ch), dtype=np.float32)
                    self.cb(out, self.n, None, None)
                    blocks.append(out.copy())
                    started.set()
                    time.sleep(0.002)
            threading.Thread(target=run, daemon=True).start()

    devs = [{"name": "Fake speakers", "max_output_channels": 2, "max_input_channels": 0},
            {"name": "BlackHole 2ch", "max_output_channels": 2, "max_input_channels": 2}]
    fake = types.SimpleNamespace(
        default=types.SimpleNamespace(device=(1, 0)),
        query_devices=lambda dev=None, kind=None: devs[dev] if dev is not None else devs,
        OutputStream=OutStream, InputStream=InStream)
    monkeypatch.setitem(sys.modules, "sounddevice", fake)
    shared = Shared()
    mixer = LA.LocalMixer(lambda d: None, host=FakeHost())
    for c in range(1, 9):                                     # every deck → bus 1 at 0 dB
        mixer.receive(_osc(f"/ch/{c:02d}/mix/01/level", 0.75))
    mixer.receive(_osc("/bus/1/mix/fader", 0.75))
    h = mixer.host
    shared.put(g=h.g, b=h.b, r=h.r)
    ctl, stat = queue.Queue(), queue.Queue()
    th = threading.Thread(target=LA._audio_main, args=(shared, ctl, stat, {"source": "visual"}), daemon=True)
    th.start()
    assert started.wait(5)
    time.sleep(0.5)
    st = stat.get(timeout=2)
    while not stat.empty():
        st = stat.get()
    assert st["ok"] and st["source"] == "visual" and st["in"] == "BlackHole 2ch"
    assert np.abs(np.concatenate(blocks[-50:])).max() == 0    # nothing plays
    lv = np.zeros(LA.NLV)
    for _ in range(100):                                      # a beat: looked at over a second, not at one moment
        lv = np.maximum(lv, np.array(shared["lv"]))
        time.sleep(0.01)
    assert max(lv[:8]) > 0.05                                 # the decks' meters move
    assert lv[LA.NIN] > 0.05                                  # and bus 1 (the speakers on the map)
    ctl.put(("stop",))
    th.join(5)
    assert not th.is_alive()


def test_host_gives_the_found_beat_to_decks_1_to_4():
    h = LA.AudioHost.__new__(LA.AudioHost)
    h.source, h.modes, h.files = "visual", {}, {}
    h.status = {"source": "visual", "bpm": 126.4}
    assert [h.deck_bpm(n) for n in (1, 4, 5)] == [126.4, 126.4, None]
    h.status = {"source": "visual", "bpm": None}
    assert h.deck_bpm(1) is None


def test_each_deck_plays_its_own_choice(monkeypatch):
    """Deck 1 plays Mixxx (BlackHole), deck 2 its sample, at the same time; turning deck 1 to
    its sample needs no BlackHole any more."""
    blocks = []

    class OutStream:
        def __init__(self, callback=None, channels=2, blocksize=256, **kw):
            self.cb, self.ch, self.n, self.latency, self.go = callback, channels, blocksize, 0.005, False

        def start(self):
            self.go = True

            def run():
                while self.go:
                    out = np.zeros((self.n, self.ch), dtype=np.float32)
                    self.cb(out, self.n, None, None)
                    blocks.append(out.copy())
                    time.sleep(0.001)
            threading.Thread(target=run, daemon=True).start()

        def close(self):
            self.go = False

    opened = []

    class InStream:                                            # BlackHole: a steady 0.25 on its 1–2
        def __init__(self, callback=None, channels=2, blocksize=256, **kw):
            self.cb, self.ch, self.n, self.go = callback, channels, blocksize, False
            opened.append(self)

        def start(self):
            self.go = True

            def run():
                while self.go:
                    x = np.zeros((self.n, self.ch), dtype=np.float32)
                    x[:, :2] = 0.25
                    self.cb(x, self.n, None, None)
                    time.sleep(0.0015)
            threading.Thread(target=run, daemon=True).start()

        def close(self):
            self.go = False

    out_dev = {"name": "Fake", "max_output_channels": 2, "max_input_channels": 0}
    bh = {"name": "BlackHole 16ch", "max_output_channels": 16, "max_input_channels": 16}
    monkeypatch.setitem(sys.modules, "sounddevice", types.SimpleNamespace(
        default=types.SimpleNamespace(device=(None, 0)),
        query_devices=lambda d=None, kind=None: (bh if d == 1 else out_dev) if d is not None else [out_dev, bh],
        OutputStream=OutStream, InputStream=InStream))
    shared = Shared()
    shared.one("g", 0 * LA.NMIX + 0, 1.0)                        # input 1 (deck 1 L) → bus 1 → out L
    shared.one("g", 2 * LA.NMIX + 1, 1.0)                        # input 3 (deck 2 L) → bus 2 → out R
    shared.put(b=[1.0] * LA.NMIX)
    shared.one("r", 0, 1.0); shared.one("r", LA.NOUT + 1, 1.0)
    ctl, stat = queue.Queue(), queue.Queue()
    cfg = {"source": "decks", "modes": {"1": "mixxx", "2": "file"}}
    th = threading.Thread(target=LA._audio_main, args=(shared, ctl, stat, cfg), daemon=True)
    th.start()
    time.sleep(0.6)
    y = np.concatenate(blocks[-60:])
    assert opened and abs(np.median(y[:, 0]) - 0.25) < 0.02   # deck 1: Mixxx's steady signal
    assert np.std(y[:, 1]) > 0.01                             # deck 2: the built-in bass loop
    ctl.put(("modes", {"1": "file", "2": "file"}))           # deck 1 to its sample: BlackHole closes
    time.sleep(0.4)
    assert not opened[-1].go
    y = np.concatenate(blocks[-60:])
    assert np.std(y[:, 0]) > 0.01
    ctl.put(("stop",))
    th.join(5)


def test_mixxx_decks_keep_mixxx_tempo_next_to_samples(tmp_path, monkeypatch):
    import asyncio
    from entropymix.engine import Engine

    class MixedHost(FakeHost):
        def ui(self):
            return {"ok": True, "out": "Fake out", "outs": 2, "source": "decks", "bh": True,
                    "modes": {"1": "mixxx", "2": "file"}}

        def deck_bpm(self, n):
            return None if n == 1 else LA.BUILTIN_BPM
    monkeypatch.setattr(LA, "AudioHost", MixedHost)

    async def run():
        e = Engine({"source": [{"name": "A", "channels": [1, 2]}, {"name": "B", "channels": [3, 4]}]},
                   tmp_path / "s.json")
        e.select_mixer("local")
        e._loops_tempo()
        assert e.tempo_from == "loops" and e.deck_bpm == [None, 124.0]
        e.set_deck_tempo([128.0, 100.0], [True, True], origin="mixxx")   # Mixxx's deck 2 isn't heard
        assert e.deck_bpm == [128.0, 124.0]
        e.xair.local.host.stop()
    asyncio.run(run())


def test_fx_slot_delay_and_reverb():
    pb = pytest.importorskip("pedalboard")
    d = LA.FxSlot(pb, np)
    par = [0.0] * LA.NPAR
    par[1] = (300 - 1) / 2999                                 # 300 ms
    par[5] = 0.5                                              # level 0 dB
    par[6], par[7] = 0.0, 1.0                                 # no low / high cut
    par[9] = par[10] = 0.0                                    # one echo
    d.set(10, par)
    x = np.zeros((LA.RATE, 2), dtype=np.float32)
    x[0] = 1.0
    y = np.concatenate([d.process(x[i:i + 256]) for i in range(0, len(x), 256)])
    peak = int(np.argmax(np.abs(y[:, 0])))
    assert abs(peak - int(0.3 * LA.RATE)) < 300 and np.abs(y[:1000]).max() < 1e-3
    r = LA.FxSlot(pb, np)
    rp = [0.0] * LA.NPAR
    rp[1], rp[2], rp[5], rp[7] = 0.6, 0.8, 0.5, 1.0
    r.set(0, rp)                                              # Hall
    y = np.concatenate([r.process(x[i:i + 256]) for i in range(0, len(x), 256)])
    tail = np.abs(y[int(0.5 * LA.RATE):int(0.6 * LA.RATE)]).max()
    assert tail > 1e-4                                        # still ringing half a second later
    r.set(13, rp)                                             # an effect this computer doesn't make
    assert np.abs(r.process(x[:256])).max() == 0


def test_fx_return_reaches_the_speakers_only_through_its_sends(monkeypatch):
    pytest.importorskip("pedalboard")
    blocks = []

    class OutStream:
        def __init__(self, callback=None, channels=2, blocksize=256, **kw):
            self.cb, self.ch, self.n, self.latency, self.go = callback, channels, blocksize, 0.005, False

        def start(self):
            self.go = True

            def run():
                while self.go:
                    out = np.zeros((self.n, self.ch), dtype=np.float32)
                    self.cb(out, self.n, None, None)
                    blocks.append(out.copy())
                    time.sleep(0.001)
            threading.Thread(target=run, daemon=True).start()

        def close(self):
            self.go = False

    dev = {"name": "Fake", "max_output_channels": 2, "max_input_channels": 0}
    monkeypatch.setitem(sys.modules, "sounddevice", types.SimpleNamespace(
        default=types.SimpleNamespace(device=(None, 0)),
        query_devices=lambda d=None, kind=None: dev if d is not None else [dev], OutputStream=OutStream))
    mixer = LA.LocalMixer(lambda d: None, host=FakeHost())
    rx = mixer.receive
    rx(_osc("/ch/01/mix/08/level", 0.75))                     # deck 1 L → FX 2 (the delay) at 0 dB
    rx(_osc("/rtn/2/mix/01/level", 0.75))                     # FX 2 return → bus 1 (speaker L)
    rx(_osc("/bus/1/mix/fader", 0.75))
    rx(_osc("/fxsend/2/mix/on", 1))
    rx(_osc("/fx/2/par/02", 0.05))
    h = mixer.host
    assert h.fx[1 * (1 + LA.NPAR)] == 10                       # FX 2 is the stereo delay
    assert h.fs[0 * LA.NFX + 1] > 0.9 and h.rg[1 * LA.NMIX + 0] > 0.9
    assert not any(h.g[c * LA.NMIX + b] for c in range(LA.NIN) for b in range(6))   # no direct sends
    shared = Shared()
    shared.put(**{k: getattr(h, k) for k in ("g", "b", "r", "fs", "rg", "fx")})
    ctl, stat = queue.Queue(), queue.Queue()
    th = threading.Thread(target=LA._audio_main, args=(shared, ctl, stat, {"source": "decks"}), daemon=True)
    th.start()
    time.sleep(0.8)
    y = np.concatenate(blocks[-80:])
    assert np.abs(y[:, 0]).max() > 0.01 and np.abs(y[:, 1]).max() == 0   # the echo, on L only
    o = LA.NIN + LA.NMIX + LA.NOUT
    assert shared["lv"][o + 2] > 0.01 and shared["lv"][o + 2 * LA.NFX + 1] > 0.01   # return + send meters
    rx(_osc("/rtn/2/mix/on", 0))                              # return muted: silence
    shared.put(rg=mixer.host.rg)
    time.sleep(0.3)
    assert np.abs(np.concatenate(blocks[-20:])).max() == 0
    ctl.put(("stop",))
    th.join(5)


# ---------------------------------------------------------------- the clean engine (night)
def test_limiter_holds_the_ceiling_links_the_outputs_and_leaves_quiet_sound_alone():
    rng = np.random.default_rng(5)
    lim = LA.Limiter(np, 4)
    x = rng.uniform(-0.6, 0.6, (256 * 200, 4)).astype(np.float32)
    x[256 * 60:256 * 90] *= 4                                 # a loud stretch, then single clicks
    x[256 * 150 + 17] = 5.0
    y = np.concatenate([lim.process(x[i:i + 256].copy()) for i in range(0, len(x), 256)])
    assert np.abs(y).max() <= LA.CEILING + 1e-4
    L = lim.LOOK
    assert np.array_equal(y[L:256 * 50], x[:256 * 50 - L])     # quiet: untouched
    a, b = x[256 * 70:256 * 80], y[256 * 70 + L:256 * 80 + L]  # every output turned down by the same amount
    loud = np.abs(a).min(axis=1) > 0.1
    ratio = b[loud] / a[loud]
    assert ratio.std(axis=1).max() < 1e-3 and ratio.mean() < 0.7


def test_limiter_passes_sound_under_the_ceiling_untouched():
    lim = LA.Limiter(np, 2)
    x = (0.9 * np.sin(np.arange(256 * 20) * 0.05)).astype(np.float32)[:, None].repeat(2, axis=1)
    y = np.concatenate([lim.process(x[i:i + 256].copy()) for i in range(0, len(x), 256)])
    assert np.array_equal(y[lim.LOOK:], x[:-lim.LOOK]) and lim.worst == 0.0


def _write_sets(shared, stop):
    bank = LA.GainBank(shared)
    n = 0
    while not stop.value:
        n += 1
        v = float(n % 1000)
        bank.write(g=[v] * (LA.NIN * LA.NMIX), b=[v] * LA.NMIX, r=[v] * (LA.NMIX * LA.NOUT))


def test_the_audio_side_never_sees_half_a_change():
    """Another process writes complete sets as fast as it can: every set read is one of them."""
    import multiprocessing as mp
    ctx = mp.get_context("spawn")
    shared, stop = LA.new_shared(ctx), ctx.Value("i", 0)
    p = ctx.Process(target=_write_sets, args=(shared, stop), daemon=True)
    p.start()
    read, seen, t0 = LA.GainBank(shared).reader(np), set(), time.time()
    while time.time() - t0 < 10 and len(seen) < 300:
        v = read()
        one = {float(v[k].min()) for k in ("g", "b", "r")} | {float(v[k].max()) for k in ("g", "b", "r")}
        assert len(one) == 1, one
        seen |= one
    stop.value = 1
    p.join(5)
    assert len(seen) >= 300


def _bench():
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("bench_audio", Path(__file__).resolve().parents[1] / "tools" / "bench_audio.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@pytest.fixture
def bench(monkeypatch):
    monkeypatch.setitem(sys.modules, "sounddevice", types.SimpleNamespace())   # put back afterwards
    return _bench()


def test_loud_sums_are_limited_not_clipped(bench):
    r = bench.summing()
    assert r["out_peak_dbfs"] <= -0.2 and r["distortion_db"] < -35


@pytest.mark.parametrize("kind", ["reverb", "delay"])
def test_an_old_tail_never_comes_back(bench, kind):
    pytest.importorskip("pedalboard")
    r = bench.fx_tail(kind)
    assert r["tail_dbfs"] > -20 and r["comes_back_dbfs"] < -90


def test_motion_is_smooth_and_mute_is_quick(bench):
    assert bench.motion()["roughness_db"] < -41
    m = bench.mute_time()
    assert m["silent_after_ms"] < 120 and m["biggest_step_db"] < -40


def test_a_missing_mixxx_deck_is_silent_during_a_show(bench, monkeypatch):
    d = np.full((LA.RATE, 8), 0.25, dtype=np.float32)
    rig = bench.Rig(d)
    rig.g[0, 0] = 1
    rig.push()
    rig.ctl.put(("modes", {str(n): "mixxx" for n in range(1, 9)}))    # and there is no BlackHole here
    time.sleep(0.3)
    assert np.abs(rig.run(0.3)).max() > 0.2                          # before a show: the sample stands in
    rig.ctl.put(("strict", True))
    time.sleep(0.3)
    assert np.abs(rig.run(0.3)).max() > 0.2                          # it has been the sample all along: it goes on
    rig.ctl.put(("strict", False))
    sd, there = sys.modules["sounddevice"], [{"name": "BlackHole 16ch", "max_input_channels": 16, "max_output_channels": 16}]
    monkeypatch.setattr(sd, "query_devices", lambda d=None, kind=None: there if d is None else dict(there[0]) if there else {})
    monkeypatch.setattr(sd, "InputStream", lambda **kw: types.SimpleNamespace(start=lambda: None, close=lambda: None), raising=False)
    rig.ctl.put(("source", "decks"))
    rig.ctl.put(("strict", True))
    time.sleep(0.3)
    rig.run(0.1)
    assert np.abs(rig.run(0.2)).max() == 0                           # Mixxx is there and plays nothing
    there.clear()                                                    # and now it goes missing mid-show
    rig.ctl.put(("source", "decks"))
    time.sleep(0.3)
    rig.run(0.1)
    assert np.abs(rig.run(0.2)).max() == 0
    rig.close()


def test_the_engine_tells_how_it_is_doing(bench):
    """The numbers the Play view warns by: they must really come from the audio process."""
    rig = bench.Rig(np.zeros((LA.RATE, 8), np.float32))
    end = time.monotonic() + 3
    while time.monotonic() < end and not rig.host.shared["info"][7]:
        rig.run(0.2)
        time.sleep(0.1)
    got = dict(zip(LA.INFO, rig.host.shared["info"]))
    assert got["blocks"] > 0 and got["max"] >= got["p99"] >= got["p50"] > 0
    rig.close()


def test_a_wide_return_plays_each_side_of_the_effect(bench):
    pytest.importorskip("pedalboard")
    d = (0.3 * np.random.default_rng(2).standard_normal((LA.RATE * 2, 8))).astype(np.float32)

    def likeness(wide):
        rig = bench.Rig(d)
        rig.fx[0, 1:9] = 0.6
        rig.fs[0, 0] = rig.fs[1, 0] = 0.4
        rig.rg[0, 0] = rig.rg[0, 1] = 1.0
        fw = [0.0] * (LA.NFX * LA.NMIX)
        if wide:
            fw[0], fw[1] = -1.0, 1.0
        rig.push()
        rig.host.gains.write(fw=fw)
        y = rig.run(2.0)[-LA.RATE:]
        rig.close()
        return float(np.corrcoef(y.T)[0, 1]), bench.db(bench.rms(y))
    (narrow, l0), (wide, l1) = likeness(False), likeness(True)
    assert narrow > 0.999 and wide < 0.6 and abs(l0 - l1) < 2.0


def test_local_mixer_hands_the_width_on():
    m = LA.LocalMixer(lambda d: None, host=FakeHost())
    seen = []
    m.host.set_gains = lambda *a: seen.append(a)
    m.set_wide(2, {1: -1.0, 2: 1.0, 101: 1.0})
    assert seen[-1][6][LA.NMIX] == -1.0 and seen[-1][6][LA.NMIX + 1] == 1.0
    n = len(seen)
    m.set_wide(2, {1: -1.0, 2: 1.0})
    assert len(seen) == n                                             # nothing new: nothing sent


def test_ring_settles_when_the_output_reads_in_bursts():
    """Bluetooth asks for its sound in bursts: after a gap or two the buffer holds enough, and
    a gap fades out and back in instead of jumping."""
    ring = LA.Ring(np, 2, target=768)
    t = np.arange(LA.RATE * 20)
    sig = np.stack([np.sin(2 * np.pi * 220 * t / LA.RATE)] * 2, axis=1).astype(np.float32) * 0.5
    w = 0
    out = []
    for step in range(3000):                     # input: 256 every tick; output: 8 blocks every 8th tick
        ring.write(sig[w:w + 256]); w += 256
        if step % 8 == 7:
            for _ in range(8):
                out.append(ring.read(256))
    first = ring.under
    assert 0 < first <= 4 and ring.target > 768               # it grew after the first gaps
    y = np.concatenate(out)
    assert np.abs(np.diff(y[:, 0])).max() < 0.1               # never a step bigger than the sine's own
    for step in range(3000):                                  # and then it holds
        ring.write(sig[(w + step * 256) % (len(sig) - 256):][:256])
        if step % 8 == 7:
            for _ in range(8):
                ring.read(256)
    assert ring.under == first
