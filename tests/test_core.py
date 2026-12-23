import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from entropymix import xair as X
from entropymix.spatial import gains, stereo_points, ALGOS, PRESETS
PRESETS_XY = {k: [(x, y) for _, _, x, y in v] for k, v in PRESETS.items()}
from entropymix.engine import filter_to_eq
from entropymix.model import COAST_MAX, Source


SQUARE = [(-0.707, 0.707), (0.707, 0.707), (-0.707, -0.707), (0.707, -0.707)]
ODD = [(-0.9, 0.8), (0.3, 1.0), (1.0, -0.2), (-0.4, -0.95), (0.0, 0.1)]


def test_equal_power_all_algos_and_layouts():
    for spk in (SQUARE, ODD, PRESETS_XY["hexagon"], PRESETS_XY["five"]):
        for algo in ALGOS:
            for x in [-1, -0.5, 0, 0.3, 1]:
                for y in [-1, -0.2, 0, 0.7, 1]:
                    for sp in [0, 0.5, 1]:
                        g = gains(x, y, spk, algo, spread=sp)
                        assert len(g) == len(spk)
                        assert all(v >= 0 for v in g)
                        assert abs(sum(v * v for v in g) - 1) < 1e-9


def test_source_at_speaker_is_loudest_there():
    for algo in ALGOS:
        for i, (sx, sy) in enumerate(ODD):
            if math.hypot(sx, sy) < 0.4:
                continue  # VBAP spreads in the centre on purpose
            g = gains(sx, sy, ODD, algo)
            assert max(range(len(g)), key=g.__getitem__) == i, (algo, i, g)


def test_center_is_even_on_symmetric_square():
    for algo in ALGOS:
        assert all(abs(v - 0.5) < 1e-6 for v in gains(0, 0, SQUARE, algo))


def test_vbap_between_two_front_speakers():
    g = gains(0, 1, SQUARE, "vbap")      # straight ahead: FL and FR equal
    assert abs(g[0] - g[1]) < 1e-9 and g[2] < 1e-9 and g[3] < 1e-9


def test_vbap_wide_gap_layout():
    front = [(-1, 1), (0, 1), (1, 1)]    # all in front: a sound from behind must not crash
    for x, y in [(0, -1), (-1, -1), (0.5, -0.5)]:
        g = gains(x, y, front, "vbap")
        assert abs(sum(v * v for v in g) - 1) < 1e-9


def test_dbap_rolloff_sharpens():
    soft = gains(-0.5, 0.5, SQUARE, "dbap", rolloff_db=3)
    hard = gains(-0.5, 0.5, SQUARE, "dbap", rolloff_db=12)
    assert hard[0] > soft[0]


def test_fader_law_roundtrip():
    assert X.db_to_fader(0) == 0.75
    assert X.db_to_fader(10) == 1.0
    assert X.db_to_fader(-90) == 0.0
    for db in [-80, -45, -20, -6, 0, 5]:
        assert abs(X.fader_to_db(X.db_to_fader(db)) - db) < 1e-9


def test_stereo_points():
    l, r = stereo_points(0, 0, 0.5, 0)
    assert l == (-0.5, 0.0) and r == (0.5, 0.0)
    l, r = stereo_points(0, 0, 0.5, 90)   # turned: left to the front
    assert abs(l[1] - 0.5) < 1e-9 and abs(r[1] + 0.5) < 1e-9


def test_filter_mapping():
    t, hz = filter_to_eq(0)
    assert t == X.EQ_HCUT and hz == 20000
    t, hz = filter_to_eq(-1)
    assert t == X.EQ_HCUT and abs(hz - 150) < 1e-6
    t, hz = filter_to_eq(1)
    assert t == X.EQ_LCUT and abs(hz - 5000) < 1e-6


def test_motion_stays_in_circle():
    s = Source(id=0, name="t", channels=[1, 2], motion="drift", motion_size=1, motion_speed=0.3)
    for _ in range(2000):
        s.tick(0.033)
        for x, y in s.points():
            assert math.hypot(x, y) <= 1 + 1e-9


def test_param_clamping():
    s = Source(id=0, name="t", channels=[1])
    s.set("x", 5)
    assert s.x == 1
    assert not s.set("bogus", 1)
    assert not s.set("motion", "teleport")


def test_entry_autopan():
    s = Source(id=0, name="t", channels=[1, 2], x=0.5, y=-0.5, width=0.6, spread=0.0)
    s.set("entry", True); s.set("entry_x", 0.0); s.set("entry_y", 1.0); s.set("bloom", 0.8)
    s.set("fader", -90); s.tick(0)
    assert (s.eff_x, s.eff_y) == (0.0, 1.0) and s.eff_width == 0 and s.eff_spread == 0
    l, r = s.points()
    assert l == r                                    # a point: both halves in the same place
    s.set("fader", 10); s.tick(0)                    # at the very top
    assert abs(s.eff_x - 0.5) < 1e-9 and abs(s.eff_y + 0.5) < 1e-9
    assert abs(s.eff_width - 0.6) < 1e-9 and abs(s.eff_spread - 0.8) < 1e-9
    s.set("fader", 0); s.tick(0)                     # 0 dB = 75 % of the travel
    assert abs(s.eff_spread - 0.6) < 1e-9


def test_inputs_setup(tmp_path):
    from entropymix.engine import Engine
    cfg = {"xr18": {"ip": "127.0.0.1"}, "source": [{"name": "A", "channels": [1, 2]},
                                                     {"name": "B", "channels": [3, 4]}]}
    e = Engine(cfg, tmp_path / "scenes.json")
    e.add_source()                       # the next free pair
    assert e.sources[2].channels == [5, 6]
    e.edit_source(2, name="Mic", channels=[7])
    assert e.sources[2].channels == [7] and e.sources[2].name == "Mic"
    e.edit_source(2, channels=[1])       # taken: no change
    assert e.sources[2].channels == [7]
    e.edit_source(2, channels=[17, 18])  # the XR18 has no channels 17–18: no change
    assert e.sources[2].channels == [7]
    e.remove_source(0)
    assert [s.name for s in e.sources] == ["B", "Mic"] and [s.id for s in e.sources] == [0, 1]
    e2 = Engine(cfg, tmp_path / "scenes.json")   # saved in inputs.json
    assert [s.name for s in e2.sources] == ["B", "Mic"]


def test_crossfader(tmp_path):
    from entropymix.engine import Engine
    cfg = {"xr18": {"ip": "127.0.0.1"}, "source": [{"name": "A", "channels": [1, 2], "xf": "a"},
                                                     {"name": "B", "channels": [3, 4], "xf": "b"},
                                                     {"name": "T", "channels": [5, 6]}]}
    e = Engine(cfg, tmp_path / "scenes.json")
    a, b, t = e.sources
    for curve in e.XF_CURVES:
        e.set_xf_curve(curve)
        e.set_xfade(0.0)
        assert e.xf_gain(a) == 1 and e.xf_gain(b) < 1e-9 and e.xf_gain(t) == 1
        e.set_xfade(1.0)
        assert e.xf_gain(a) < 1e-9 and e.xf_gain(b) == 1
    e.set_xf_curve("smooth"); e.set_xfade(0.5)
    assert abs(e.xf_gain(a) ** 2 + e.xf_gain(b) ** 2 - 1) < 1e-9     # equal power
    e.set_xf_curve("dipless")
    assert e.xf_gain(a) == 1 and e.xf_gain(b) == 1                    # no dip in the centre


def test_mixer_profiles(tmp_path):
    from entropymix.engine import Engine
    base = {"source": [{"name": "A", "channels": [1, 2]}]}
    (tmp_path / "xr").mkdir(); (tmp_path / "x32").mkdir()
    e = Engine({**base, "mixer": {"model": "xr18"}}, tmp_path / "xr" / "s.json")
    assert e.max_buses == 6 and e.xair.port == 10024 and e.bus_addr(3) == "/bus/3"
    e.apply_preset("octagon")                       # sub on AUX 5: 1–4, 6 and Main L/R = 7
    assert len(e.speakers) == 7 and 5 not in e.speaker_buses and e.speaker_buses[-2:] == [101, 102]
    x = Engine({**base, "mixer": {"model": "x32"}, "buses": {"sub": 16}}, tmp_path / "x32" / "s.json")
    assert x.max_buses == 16 and x.xair.port == 10023 and x.bus_addr(3) == "/bus/03"
    x.apply_preset("octagon")
    assert [sp["bus"] for sp in x.speakers] == list(range(1, 9))
    x.edit_source(0, channels=[31, 32])
    assert x.sources[0].channels == [31, 32] and x.sources[0].headamp


def test_mixer_preset_configures_xr18(tmp_path):
    import asyncio, types
    from entropymix.engine import Engine
    asyncio.set_event_loop(asyncio.new_event_loop())
    e = Engine({"source": [{"name": "A", "channels": [1, 2]}, {"name": "M", "channels": [5]}]},
               tmp_path / "s.json")
    sent = []
    e.xair = types.SimpleNamespace(connected=True, send=lambda addr, *a: sent.append((addr, a)))
    e.apply_mixer_preset("five_sub")
    assert e.sub_bus == 6 and [sp["bus"] for sp in e.speakers] == [1, 2, 3, 4, 5]
    d = dict((a, v) for a, v in sent if v)                # queries (no value) left out
    assert d["/routing/aux/06/src"] == (31,) and d["/routing/aux/06/pos"] == (10,)   # Bus6 POST
    assert d["/ch/01/mix/06/tap"] == (4,) and d["/ch/05/mix/03/tap"] == (4,)          # POST
    assert d["/config/chlink/1-2"] == (0,) and d["/config/chlink/5-6"] == (0,)
    assert d["/bus/6/config/name"] == ("SUB",) and e.mixer_configured
    e._save_layout()
    e2 = Engine({"source": [{"name": "A", "channels": [1, 2]}]}, tmp_path / "s.json")
    assert e2.sub_bus == 6 and e2.mixer_preset == "five_sub" and e2.mixer_configured


def test_configure_closes_foreign_strips(tmp_path):
    """Channels, aux in and FX returns no source uses are muted and their sends closed,
    so nothing left from the mixer's earlier scene reaches the speakers or a sub on Main."""
    import asyncio, types
    from entropymix.engine import Engine
    asyncio.set_event_loop(asyncio.new_event_loop())
    e = Engine({"source": [{"name": "A", "channels": [1, 2]}, {"name": "M", "channels": [5]}]},
               tmp_path / "s.json")
    sent = []
    e.xair = types.SimpleNamespace(connected=True, send=lambda addr, *a: sent.append((addr, a)))
    e.apply_mixer_preset("quad_main")                     # sub fed from Main L/R
    d = dict(sent)
    for p in ("/ch/03", "/ch/09", "/ch/16", "/rtn/aux", "/rtn/3"):
        assert d[f"{p}/mix/on"] == (0,) and d[f"{p}/mix/lr"] == (0,)
        assert d[f"{p}/mix/03/level"] == (0.0,)
    assert d["/ch/11/mix/09/level"] == (0.0,)             # FX send closed too
    assert "/ch/01/mix/on" not in d or d["/ch/01/mix/on"] != (0,)
    assert d["/ch/01/mix/lr"] == (1,)                     # ours stay on Main for the sub
    assert d["/ch/01/mix/06/level"] == (0.0,)             # spare bus: no send from ours either
    assert d["/ch/05/grp/dca"] == (0,) and d["/config/mute/2"] == (0,)
    # a source that takes over a closed channel is unmuted
    sent.clear()
    e.edit_source(1, channels=[9])
    d = dict(sent)
    assert ("/ch/09/mix/on", (1,)) in sent and d["/ch/05/mix/on"] == (0,)


def test_scn_matches_xair_syntax():
    from entropymix.presets import scn_text, MIXER_PRESETS
    t = scn_text(MIXER_PRESETS["quad_main"]).splitlines()
    assert t[0] == "/routing/aux/01 Bus1 POST" and t[-1] == "/routing/main/01 LR"


def test_main_pair_mode(tmp_path):
    import asyncio, types, math
    from entropymix.engine import Engine
    from entropymix import xair as X
    asyncio.set_event_loop(asyncio.new_event_loop())
    e = Engine({"source": [{"name": "A", "channels": [1, 2]}]}, tmp_path / "s.json")
    sent = []
    e.xair = types.SimpleNamespace(connected=True, send=lambda addr, *a: sent.append((addr, a)))
    e.apply_mixer_preset("octo_main")
    assert e.main_mode and e.sub_bus is None and len(e.speakers) == 8
    assert e.speaker_buses == [1, 2, 3, 4, 5, 6, 101, 102]
    d = dict(sent)
    assert d["/ch/01/mix/01/tap"] == (X.XAIR_TAP_PRE,)               # aux pre-fader
    # source at Main L, fader 0 dB: the channel fader carries the level, pan left
    sp = e.speakers[6]
    s0 = e.sources[0]
    s0.set("width", 0); s0.set("x", sp["x"]); s0.set("y", sp["y"]); s0.set("fader", 0); s0.tick(0)
    sent.clear(); e._send_spatial(s0); d = dict(sent)
    assert d["/ch/01/mix/pan"][0] < 0.2
    assert X.fader_to_db(d["/ch/01/mix/fader"][0]) > -3
    # mute zeroes everything (the Main pair's fader too)
    s0.set("mute", True); sent.clear(); e._send_spatial(s0); d = dict(sent)
    assert d["/ch/01/mix/fader"] == (0.0,)
    # the XR18's fader echo doesn't overwrite the internal fader
    s0.set("mute", False); e._on_osc("/ch/01/mix/fader", [0.2])
    assert s0.fader == 0
    # pan_split: equal power
    f, pan = X.pan_split(0.6, 0.8)
    assert abs(f - 1) < 1e-9 and abs(f * math.cos(pan * math.pi / 2) - 0.6) < 1e-9


def test_local_presets_booth_and_output_eq(tmp_path):
    import asyncio, types
    from entropymix.engine import Engine
    from entropymix import xair as X
    asyncio.set_event_loop(asyncio.new_event_loop())
    (tmp_path / "local").mkdir()
    (tmp_path / "local" / "presets.toml").write_text('''
[models.big]
trim = 0.0
hpf = 40
hpf_sub = 80
[models.small]
trim = -3.0
hpf = 90
eq = [["peq", 300, -2.0, 1.0]]

[preset.rig]
label = "Rig"
sub = 5
booth = 6
booth_db = -8.0
booth_hpf = 100
speakers = [
  { name = "A", model = "big",   bus = 1,   x = -0.7, y = 0.7 },
  { name = "B", model = "big",   bus = 2,   x = 0.7,  y = 0.7 },
  { name = "L", model = "small", bus = "L", x = -1.0, y = 0.0 },
  { name = "R", model = "small", bus = "R", x = 1.0,  y = 0.0 },
]
''')
    e = Engine({"source": [{"name": "S", "channels": [1, 2], "fader": 0}]}, tmp_path / "s.json")
    assert "rig" in e.presets and e.presets["rig"]["local"]
    sent = []
    e.xair = types.SimpleNamespace(connected=True, send=lambda addr, *a: sent.append((addr, a)))
    e.apply_mixer_preset("rig")
    d = dict(sent)
    assert e.sub_bus == 5 and e.booth_bus == 6 and e.main_mode
    assert e.speakers[0]["hpf"] == 80                               # sub in use -> hpf_sub
    assert d["/bus/1/eq/1/type"] == (X.EQ_LCUT,)
    assert abs(X.fader_to_db(d["/lr/mix/fader"][0])) < 0.2            # the Main pair's trim is in the sends
    assert d["/lr/eq/2/type"] == (X.EQ_PEQ,) and "/bus/3/eq/1/type" not in d
    assert abs(X.fader_to_db(d["/bus/6/mix/fader"][0]) - (-8.0)) < 0.2  # booth has its own level
    assert d["/bus/6/config/name"] == ("BOOTH",)
    sent.clear(); e._send_spatial(e.sources[0]); d = dict(sent)
    assert "/ch/01/mix/06/level" in d and "/ch/01/mix/05/level" in d  # booth and sub get the sum


def test_speaker_test_mode_and_trims(tmp_path):
    import asyncio, types
    from entropymix.engine import Engine
    from entropymix import xair as X
    asyncio.set_event_loop(asyncio.new_event_loop())
    e = Engine({"source": [{"name": "A", "channels": [1, 2], "fader": 0},
                           {"name": "B", "channels": [3, 4], "fader": 0}]}, tmp_path / "s.json")
    sent = []
    e.xair = types.SimpleNamespace(connected=True, send=lambda addr, *a: sent.append((addr, a)))
    e.apply_mixer_preset("octo_main")
    lvl = lambda d, ch, b: X.fader_to_db(d[f"/ch/{ch:02d}/mix/{b:02d}/level"][0])
    # test to aux 3: only source A, only bus 3, the send at 0 dB (the fader sets the test level)
    e.set_test(0, 3)
    sent.clear(); [e._send_spatial(s) for s in e.sources]; d = dict(sent)
    assert abs(lvl(d, 1, 3) - e.test_db) < 0.2 and lvl(d, 1, 1) < -80 and lvl(d, 3, 3) < -80
    assert d["/ch/01/mix/fader"] == (0.0,)                              # the Main pair silent
    # test to Main R: pan right, aux closed
    e.set_test(0, X.MAIN_R)
    sent.clear(); e._send_spatial(e.sources[0]); d = dict(sent)
    assert d["/ch/01/mix/pan"][0] > 0.95 and lvl(d, 1, 3) < -80
    # the Main L/R trim affects the send
    e.set_output_trim(X.MAIN_R, -6)
    sent.clear(); e._send_spatial(e.sources[0]); d = dict(sent)
    assert abs(X.fader_to_db(d["/ch/01/mix/fader"][0]) - (e.test_db - 6)) < 0.3
    # aux trim goes to the bus fader, the listening point is saved
    sent.clear(); e.set_output_trim(2, -2.5); d = dict(sent)
    assert abs(X.fader_to_db(d["/bus/2/mix/fader"][0]) + 2.5) < 0.2
    e.set_listen(0.1, -0.4); e._save_layout()
    e2 = Engine({"source": [{"name": "A", "channels": [1, 2]}]}, tmp_path / "s.json")
    assert e2.listen == {"x": 0.1, "y": -0.4} and e2.speakers[1]["trim"] == -2.5
    # bus 0: every speaker at once (comb walk), sub and booth stay shut
    e.set_test(0, 0)
    t = e._targets(e.sources[0])[0]
    n = len(e.speaker_buses)            # all at once: as loud together as one speaker alone
    assert all(abs(t[b] - n ** -0.5) < 1e-9 for b in e.speaker_buses) and e._targets(e.sources[1])[0][3] == 0.0
    # stopping brings back normal panning
    e.set_test(None, None)
    assert e.test is None


def test_everywhere_and_glide(tmp_path):
    import asyncio, math
    from entropymix.engine import Engine
    from entropymix import spatial
    asyncio.set_event_loop(asyncio.new_event_loop())
    e = Engine({"source": [{"name": "A", "channels": [1, 2], "fader": 0},
                           {"name": "M", "channels": [3], "fader": 0}]}, tmp_path / "s.json")
    a, m = e.sources
    a.set("glide", 0)                    # heti
    e.set_param(0, "x", 0.6); e.set_param(0, "everywhere", True)
    a.tick(0.01)
    g = e.source_gains(a)
    n = len(e.speakers)
    # L and R to different speakers, every speaker gets one of them, power is kept
    assert all((gl > 0) != (gr > 0) for gl, gr in zip(*g))
    assert abs(sum(v * v for v in g[0]) - 1) < 1e-6
    assert a.x == 0.6                    # the place is kept for pulling it out
    # default "side": L to the left-side speakers, R to the right
    assert all((gl > 0) == (sp["x"] < 0) for gl, sp in zip(g[0], e.speakers))
    e.set_pan("ev_stereo", "wide")       # diagonals: each channel gets one left and one right
    gw = e.source_gains(a)
    assert sorted(sp["x"] < 0 for gl, sp in zip(gw[0], e.speakers) if gl > 0) == [False, True]
    e.edit_speaker(1, ev=False)          # e.g. a fill speaker left out of playing everywhere
    g1 = e.source_gains(a)
    assert g1[0][1] == 0 and g1[1][1] == 0
    assert all(abs(sum(v * v for v in row) - 1) < 1e-6 for row in g1)
    e.edit_speaker(1, ev=True)
    e.set_pan("ev_stereo", "mono")
    assert all(abs(gl - gr) < 1e-9 for gl, gr in zip(*e.source_gains(a)))
    gm = spatial.everywhere_gains([(sp["x"], sp["y"]) for sp in e.speakers], 1)
    assert all(abs(v - 1 / math.sqrt(n)) < 1e-9 for v in gm[0])
    # Glide: a scene glides, it doesn't jump
    m.set("glide", 2.0)
    e.set_param(1, "x", -0.8, origin="scene")
    m.tick(0.1)
    assert -0.8 < m.eff_x < 0
    for _ in range(40):
        m.tick(0.1)
    assert abs(m.eff_x + 0.8) < 0.01 and not m.gliding()
    # the Everywhere blend glides over the Glide time
    e.set_param(1, "everywhere", True)
    m.tick(1.0)
    assert 0.4 < m.ev < 0.6
    m.tick(1.5)
    assert m.ev == 1.0


def test_master_mute(tmp_path):
    import asyncio
    from entropymix.engine import Engine
    asyncio.set_event_loop(asyncio.new_event_loop())
    e = Engine({}, tmp_path / "s.json")
    sent = []
    e.xair.send = lambda a, *v: sent.append((a, v))
    e.set_master(-6)
    e.set_master_mute(True)
    assert e.master == -6 and e.master_mute
    assert any(a.endswith("/mix/on") and v == (0,) for a, v in sent)
    sent.clear(); e.set_master_mute(False)
    assert any(a.endswith("/mix/on") and v == (1,) for a, v in sent)


def test_channel_names_and_colours(tmp_path):
    import asyncio
    from entropymix.engine import Engine
    asyncio.set_event_loop(asyncio.new_event_loop())
    e = Engine({"source": [{"name": "Norns", "channels": [13, 14]}, {"name": "Mic", "channels": [7]}]},
               tmp_path / "s.json")
    sent = []
    e.xair.send = lambda a, *v: sent.append((a, v))
    for s in e.sources:
        e._send_identity(s)
    d = dict(sent)
    assert d["/ch/13/config/name"] == ("Norns L",) and d["/ch/14/config/name"] == ("Norns R",)
    assert d["/ch/07/config/name"] == ("Mic",)
    assert d["/ch/13/config/color"] == (1,) and d["/ch/07/config/color"] == (4,)


def test_mixer_discovery_and_select():
    import asyncio
    from pythonosc.osc_message_builder import OscMessageBuilder
    from entropymix.xair import XAir
    asyncio.set_event_loop(asyncio.new_event_loop())
    x = XAir("auto")
    def info(name):
        b = OscMessageBuilder("/xinfo")
        for a in ("0.0.0.0", name, "XR18", "1.22"):
            b.add_arg(a)
        return b.build().dgram
    x._on_packet(info("STAGE-A"), ("10.0.0.5", 10024))
    x._on_packet(info("STAGE-B"), ("10.0.0.6", 10024))
    assert x.ip == "10.0.0.5"                          # auto: first one
    assert [m["name"] for m in x.mixers()] == ["STAGE-A", "STAGE-B", "This computer", "Demo mixer"]   # + this computer, the demo
    x.select("10.0.0.6")
    assert x.ip == "10.0.0.6" and not x.auto and not x.connected
    x._on_packet(info("STAGE-A"), ("10.0.0.5", 10024))  # the other one keeps answering broadcasts
    assert not x.connected and x.ip == "10.0.0.6"
    x._on_packet(info("STAGE-B"), ("10.0.0.6", 10024))
    assert x.connected and x.info["name"] == "STAGE-B"
    x.select(None)
    assert x.auto and x.ip is None


def test_wing_translation():
    import asyncio
    from entropymix.drivers import WingDriver
    from entropymix import xair as X
    asyncio.set_event_loop(asyncio.new_event_loop())
    w = WingDriver("10.0.0.9")
    out = []
    w._osc = lambda a, *v: out.append((a, v))
    w.send("/ch/05/mix/03/level", X.db_to_fader(-10.0))
    w.send("/ch/05/mix/fader", 0.75)
    w.send("/ch/05/mix/on", 0)
    w.send("/bus/3/mix/fader", 0.75)
    w.send("/ch/05/config/name", "Norns L")
    w.send("/routing/aux/01/src", 3)                     # no WING counterpart: dropped
    w.send("/ch/05/eq/2/g", X.eqgain_to_float(6.0)); w.send("/ch/05/eq/1/type", X.EQ_LSHV)
    w.send("/ch/05/eq/4/type", X.EQ_LCUT); w.send("/ch/05/eq/4/f", X.hz_to_eqf(120))
    d = dict(out)
    assert abs(d["/ch/5/send/3/lvl"][0] + 10) < 0.01
    assert d["/ch/5/fdr"] == (0.0,) and d["/ch/5/mute"] == (1,)
    assert d["/bus/3/fdr"] == (0.0,) and d["/ch/5/name"] == ("Norns L",)
    assert not any(a.startswith("/routing") for a, _ in out)
    assert abs(d["/ch/5/eq/2g"][0] - 6) < 0.01 and d["/ch/5/flt/lc"] == (1,) and abs(d["/ch/5/flt/lcf"][0] - 120) < 0.5
    got = []
    w.on_message = lambda a, v: got.append((a, v))
    w._feedback("/ch/2/fdr", ["-6.0", 0.6, -6.0])
    w._feedback("/ch/2/mute", [1])
    assert got[0][0] == "/ch/02/mix/fader" and abs(X.fader_to_db(got[0][1][0]) + 6) < 0.01
    assert got[1] == ("/ch/02/mix/on", [0])


def test_soundcraft_translation():
    import asyncio, math
    from entropymix.drivers import SoundcraftDriver, ui_db_to_value, ui_value_to_db
    from entropymix import xair as X
    asyncio.set_event_loop(asyncio.new_event_loop())
    for db in (-40, -20, -10, -3, 0, 6):
        assert abs(ui_value_to_db(ui_db_to_value(db)) - db) < 0.05
    assert ui_db_to_value(-math.inf) == 0
    u = SoundcraftDriver("10.10.1.1")
    out = []
    u._put = out.append
    u.send("/ch/05/mix/03/level", X.db_to_fader(0.0))
    u.send("/ch/05/mix/on", 0)
    u.send("/bus/2/config/name", "FR")
    u.send("/ch/05/mix/03/tap", X.XAIR_TAP_POST)
    assert out[0].startswith("SETD^i.4.aux.2.value^") and abs(ui_value_to_db(float(out[0].split("^")[2]))) < 0.05
    assert out[1] == "SETD^i.4.mute^1" and out[2] == "SETS^a.1.name^FR"
    assert "SETD^i.4.aux.2.post^1" in out
    got = []
    u.on_message = lambda a, v: got.append((a, v))
    u._feedback("SETD^i.0.mix^" + str(ui_db_to_value(-12)))
    assert got[0][0] == "/ch/01/mix/fader" and abs(X.fader_to_db(got[0][1][0]) + 12) < 0.1


def test_atomic_json_and_corrupt_file(tmp_path):
    from entropymix.engine import write_json, read_json
    p = tmp_path / "scenes.json"
    write_json(p, {"a": 1})
    assert read_json(p) == {"a": 1} and not (tmp_path / "scenes.json.tmp").exists()
    p.write_text("{broken")
    assert read_json(p) is None
    assert not p.exists() and list(tmp_path.glob("scenes.json.corrupt-*"))   # kept, not overwritten


def test_live_state_and_ownership(tmp_path):
    from entropymix.engine import Engine
    cfg = {"source": [{"name": "Deck", "channels": [1, 2]}]}
    e = Engine(cfg, tmp_path / "scenes.json")
    sent = []
    e.xair.send = lambda a, *v: sent.append((a, v))
    e._setup_source(e.sources[0])
    assert not any("/eq/" in a or "headamp" in a for a, _ in sent)   # mixer's own EQ/preamp untouched
    e.set_param(0, "x", 0.4); e.set_param(0, "fader", -6); e.set_param(0, "eq_low", 3)
    e.set_master(-3)
    e._maybe_save_live()
    e2 = Engine(cfg, tmp_path / "scenes.json")
    s = e2.sources[0]
    assert (s.x, s.fader, s.eq_low, e2.master) == (0.4, -6, 3, -3)
    assert "eq_low" in s.owned and "trim" not in s.owned


def test_lost_packets_are_resent(tmp_path):
    from entropymix.engine import Engine
    e = Engine({}, tmp_path / "scenes.json")
    keys = [f"/ch/01/mix/{k:02d}/level" for k in range(40)]
    resent = set()
    for k in keys:
        e._sent[k] = 0.0
    for _ in range(int(e.REFRESH_S * 20 * 1.1)):  # 20 Hz ticks for about one refresh period
        e._refresh_slice(1 / 20)
        for k in keys:                            # the loop sends forgotten values again
            if k not in e._sent:
                resent.add(k); e._sent[k] = 0.0
    assert resent == set(keys)


def test_master_readback_minus_trim(tmp_path):
    from entropymix.engine import Engine
    from entropymix import xair as X
    e = Engine({}, tmp_path / "scenes.json")
    e.speakers[0]["trim"] = -2.0
    e._on_osc(f"/bus/{e.speakers[0]['bus']}/mix/fader", [X.db_to_fader(-5.0)])
    assert abs(e.master - (-3.0)) < 0.15


def test_pan_laws_roundtrip():
    import math
    from entropymix import xair as X
    for gl, gr in ((1, 0), (0.7, 0.3), (0.5, 0.5), (0.2, 0.9)):
        f, p = X.pan_split(gl, gr, "linear"); assert abs(f * (1 - p) - gl) < 1e-9 and abs(f * p - gr) < 1e-9
        f, p = X.pan_split(gl, gr, "balance"); assert abs(f * min(1, 2 * (1 - p)) - gl) < 1e-9 and abs(f * min(1, 2 * p) - gr) < 1e-9
        f, p = X.pan_split(gl, gr, "power"); t = p * math.pi / 2; assert abs(f * math.cos(t) - gl) < 1e-9


def test_pre_fader_sends_are_noticed(tmp_path):
    from entropymix.engine import Engine
    from entropymix import xair as X
    e = Engine({}, tmp_path / "s.json")
    e._on_osc("/ch/01/mix/01/tap", [X.XAIR_TAP_PRE])
    e._on_osc("/ch/01/mix/02/tap", [X.XAIR_TAP_POST])
    assert e.state()["pre_fader_sends"] == 1
    e._on_osc("/ch/01/mix/01/tap", [X.XAIR_TAP_POST])
    assert e.state()["pre_fader_sends"] == 0


def test_links_noticed_and_repaired(tmp_path):
    from entropymix.engine import Engine
    e = Engine({"source": [{"name": "In", "channels": [15, 16]}]}, tmp_path / "s.json")
    sent = []
    e.xair.send = lambda a, *v: sent.append((a, v))
    e._on_osc("/config/chlink/15-16", [1])
    assert e.state()["linked"] == ["chlink 15-16"] and not sent      # not configured: only reported
    e.mixer_configured = True
    e._on_osc("/config/chlink/15-16", [1])
    assert ("/config/chlink/15-16", (0,)) in sent                     # configured: lost unlink is resent
    e._on_osc("/config/chlink/15-16", [0])
    assert e.state()["linked"] == []


def test_send_pacing_keeps_order():
    import asyncio
    from entropymix.xair import XAir
    async def run():
        x = XAir("127.0.0.1")
        out = []
        class T:
            def sendto(self, d, a): out.append(d)
        x.transport = T()
        for k in range(200):
            x.send(f"/t/{k:03d}", k)
        assert len(out) == x.BURST                 # a burst goes out at once, the rest is paced
        await asyncio.sleep(0.5)
        assert len(out) == 200 and out == sorted(out)
    asyncio.run(run())


def test_fx_return_source_and_sends(tmp_path):
    from entropymix.engine import Engine
    cfg = {"source": [{"name": "Deck", "channels": [1, 2]}]}
    e = Engine(cfg, tmp_path / "scenes.json")
    sent = []
    e.xair.send = lambda a, *v: sent.append((a, v))
    e.add_fx()
    fx = e.sources[1]
    assert fx.kind == "fx" and fx.channels == [1] and fx.fader == 0.0
    e.set_param(fx.id, "x", 0.7); e.set_param(fx.id, "y", 0.7)
    sent.clear(); e._send_spatial(fx)
    lv = {a: v[0] for a, v in sent if a.startswith("/rtn/1/mix/")}
    assert lv and all(a.startswith("/rtn/1/mix/") for a in lv)
    assert lv.get(f"/rtn/1/mix/{e.sub_bus:02d}/level", 0.0) == 0.0          # no reverb in the sub
    e.set_param(fx.id, "mute", True)
    sent.clear(); e._sent.clear(); e._send_spatial(fx)
    assert all(v[0] == 0.0 for a, v in sent if "/level" in a)              # mute lives in the sends
    # an input's FX send: bus 7 = FX1 on the XR18, always EntropyMix's (off until turned up)
    sent.clear(); e._setup_source(e.sources[0])
    assert ("/ch/01/mix/07/level", (0.0,)) in sent
    e.set_param(0, "fx1", -6)
    assert ("/ch/01/mix/07/level", (X_db(-6),)) in sent and ("/ch/02/mix/07/level", (X_db(-6),)) in sent
    assert fx.channels not in [s.channels for s in e.inputs()] and e.used_channels() == {1, 2}
    e2 = Engine(cfg, tmp_path / "scenes.json")                              # saved in inputs.json
    assert [s.kind for s in e2.sources] == ["in", "fx"]
    e2.remove_source(1)
    assert len(e2.sources) == 1


def X_db(db):
    from entropymix import xair as X
    return X.db_to_fader(db)


def test_usb_input(tmp_path):
    from entropymix.engine import Engine
    e = Engine({"source": [{"name": "Deck 1", "channels": [1, 2]}]}, tmp_path / "scenes.json")
    sent = []
    e.xair.send = lambda a, *v: sent.append((a, v))
    e.set_usb(0, True)
    s = e.sources[0]
    assert s.usb and not s.headamp
    assert ("/ch/01/config/rtnsrc", (0,)) in sent and ("/ch/02/config/rtnsrc", (1,)) in sent
    assert ("/ch/01/preamp/rtnsw", (1,)) in sent
    sent.clear(); e.set_usb(0, False)
    assert ("/ch/02/preamp/rtnsw", (0,)) in sent and s.headamp
    e.set_usb(0, True)
    assert Engine({}, tmp_path / "scenes.json").sources[0].usb


def test_mixer_fx_send_shown(tmp_path):
    """An FX send set on the XR18 itself shows in EntropyMix."""
    from entropymix.engine import Engine
    e = Engine({"source": [{"name": "A", "channels": [3, 4]}]}, tmp_path / "scenes.json")
    sent = []
    e.xair.send = lambda a, *v: sent.append((a, v))
    import time
    e.xair.last_rx = time.monotonic()
    e._verify_config()
    assert ("/ch/03/mix/07/level", ()) in sent                              # asked from the mixer
    s = e.sources[0]
    e._on_osc("/ch/03/mix/07/level", [X_db(-6.0)])
    assert abs(s.fx1 + 6.0) < 0.2 and "fx1" not in s.owned


def test_clean_mixer_on_connect(tmp_path):
    """Nothing left from earlier use: FX sends off, inserts off, unused FX returns muted."""
    from entropymix.engine import Engine
    e = Engine({"source": [{"name": "A", "channels": [3, 4]}]}, tmp_path / "scenes.json")
    sent = []
    e.xair.send = lambda a, *v: sent.append((a, v))
    e.add_fx()
    sent.clear(); e._setup_mixer()
    for ch in ("03", "04"):
        assert (f"/ch/{ch}/insert/on", (0,)) in sent
        for bus in ("07", "08", "09", "10"):
            assert (f"/ch/{ch}/mix/{bus}/level", (0.0,)) in sent
    assert ("/rtn/2/mix/on", (0,)) in sent and ("/rtn/4/mix/on", (0,)) in sent
    assert ("/rtn/1/mix/on", (0,)) not in sent                              # the one in use
    assert ("/fxsend/1/mix/on", (1,)) in sent and ("/fxsend/1/mix/fader", (0.75,)) in sent


def test_learned_master_knob_picks_up(tmp_path):
    import mido
    from entropymix.engine import Engine
    from entropymix.ddj import DDJ, db_to_pos
    e = Engine({"source": [{"name": "A", "channels": [1, 2]}]}, tmp_path / "scenes.json")
    e.xair.send = lambda a, *v: None
    d = DDJ(e)
    e.set_master(-10.0)
    e.learn("master")
    assert not e.controller_button(0, 0x0B)                                 # a button doesn't take it
    d.handle(mido.Message("control_change", channel=6, control=0x05, value=10))   # knob turned: learned
    assert e.controls["master"] == [6, 0x05] and e.learning is None

    def knob(pos):
        v = int(pos * 16383)
        d.handle(mido.Message("control_change", channel=6, control=0x05, value=v >> 7))
        d.handle(mido.Message("control_change", channel=6, control=0x25, value=v & 127))
    knob(0.95)                                                              # far above: no jump
    assert e.master == -10.0
    t = db_to_pos(-10.0)
    knob(t - 0.1); knob(t + 0.1)                                            # passes the level: caught
    assert e.master > -10.0
    e.set_master(-20.0)                                                     # moved in the UI: catch again
    knob(0.95)
    assert e.master == -20.0


def test_ddj_deck_switch_focuses_source(tmp_path):
    import mido
    from entropymix.engine import Engine
    from entropymix.ddj import DDJ, N_DECK_TOGGLE
    cfg = {"source": [{"name": f"Deck {k}", "channels": [2 * k - 1, 2 * k]} for k in range(1, 5)]}
    e = Engine(cfg, tmp_path / "scenes.json")
    e.xair.send = lambda a, *v: None
    d = DDJ(e)
    d.handle(mido.Message("note_on", channel=1, note=N_DECK_TOGGLE, velocity=127))   # right side: 2 -> 4
    assert e.ctl["ddj"]["focus"] == 3 and e.ctl["ddj"]["focus_n"] == 1
    d.handle(mido.Message("note_on", channel=0, note=N_DECK_TOGGLE, velocity=127))   # left side: 1 -> 3
    assert e.ctl["ddj"]["focus"] == 2 and e.ctl["ddj"]["focus_n"] == 2


def test_fx_return_moves_to_another_slot(tmp_path):
    from entropymix.engine import Engine
    e = Engine({"source": [{"name": "A", "channels": [3, 4]}]}, tmp_path / "scenes.json")
    sent = []
    e.xair.send = lambda a, *v: sent.append((a, v))
    e.add_fx()
    fx = e.sources[1]
    e.set_param(0, "fx1", 6.0)
    import time
    e.xair.last_rx = time.monotonic()
    sent.clear(); e.set_fx_slot(fx.id, 2)
    s = e.sources[0]
    assert fx.channels == [2] and s.fx2 == 6.0 and s.fx1 == -90.0 and "fx2" in s.owned
    assert ("/rtn/1/mix/on", (0,)) in sent and ("/rtn/2/mix/on", (1,)) in sent
    assert ("/ch/03/mix/07/level", (0.0,)) in sent                          # FX 1 (the EQ) no longer fed
    assert any(a == "/ch/03/mix/08/level" and v[0] > 0.7 for a, v in sent)


def test_fx_returns_numbered_by_slot_and_read_from_mixer(tmp_path):
    """Each Add takes the next free slot and is named after it; the mixer's /fx/N/type
    answers say how many slots there are and steer Add away from an EQ slot."""
    from entropymix.engine import Engine
    e = Engine({"source": [{"name": "A", "channels": [3, 4]}]}, tmp_path / "scenes.json")
    e.xair.send = lambda a, *v: None
    e.add_fx(); e.add_fx()
    assert [(s.name, s.channels) for s in e.sources[1:]] == [("FX 1", [1]), ("FX 2", [2])]
    e.set_fx_slot(1, 4)                                                     # default name follows the slot
    assert e.sources[1].name == "FX 4"
    e.sources[1].name = "Verb"; e.set_fx_slot(1, 3)
    assert e.sources[1].name == "Verb"                                      # a name of one's own stays

    (tmp_path / "b").mkdir(); (tmp_path / "c").mkdir()
    e = Engine({"source": [{"name": "A", "channels": [3, 4]}]}, tmp_path / "b" / "scenes.json")
    sent = []
    e.xair.send = lambda a, *v: sent.append((a, v))
    e._read_fx()
    assert [a for a, v in sent] == [f"/fx/{k}/type" for k in range(1, 5)]
    for k, ty in ((1, 28), (2, 10), (3, 28), (4, 0)):                       # GEQ, Delay, GEQ, Hall
        e._on_osc(f"/fx/{k}/type", [ty])
    assert e.max_fx == 4 and e.state()["fx_types"][1] == "Stereo GEQ"
    e.add_fx(); e.add_fx(); e.add_fx()
    assert [s.channels[0] for s in e.sources[1:]] == [2, 4, 1]              # delay, hall, then the rest in order
    assert [s.name for s in e.sources[1:]] == ["FX 2", "FX 4", "FX 1"]
    e = Engine({}, tmp_path / "c" / "scenes.json")
    e._on_osc("/fx/1/type", [0]); e._on_osc("/fx/2/type", [10])           # a mixer with two slots
    assert e.max_fx == 2
    e.add_fx(); e.add_fx(); e.add_fx()
    assert sorted(s.channels[0] for s in e.sources if s.kind == "fx") == [1, 2]


def test_fx_presets_amount_and_tempo(tmp_path):
    """An FX slot set from entropymix: preset = type + settings, Amount = reverb length /
    delay feedback, a delay time in beats follows the tempo; all kept over a restart."""
    import time
    from entropymix import fxctl
    from entropymix.engine import Engine
    from entropymix.mixerstate import backup_addresses
    e = Engine({"source": [{"name": "A", "channels": [3, 4]}]}, tmp_path / "scenes.json")
    sent = []
    e.xair.send = lambda a, *v: sent.append((a, v))
    e.set_fx_preset(2, "hall")
    assert not sent and 2 not in e.fx_cfg                                   # offline: nothing
    e.xair.last_rx = time.monotonic()
    for k, ty in ((1, 28), (2, 10)):
        e._on_osc(f"/fx/{k}/type", [ty])
    sent.clear()
    e.set_fx_preset(2, "hall")
    d = dict(sent)
    assert sent[0] == ("/fx/2/type", (fxctl.HALL,)) and e.fx_types[2] == fxctl.HALL
    assert abs(d["/fx/2/par/02"][0] - fxctl.log(1.2 * (5.0 / 1.2) ** 0.5, 0.2, 5.0)) < 1e-3   # decay at amount 0.5
    assert all(a in backup_addresses() for a, v in sent)                    # a restore covers what presets change
    sent.clear(); e.set_fx_amount(2, 1.0)
    assert dict(sent)["/fx/2/par/02"][0] == 1.0                             # 5 s = the hall's longest
    sent.clear(); e.set_fx_preset(2, "delay")
    d = dict(sent)
    assert d["/fx/2/type"] == (fxctl.DLY,) and d["/fx/2/par/01"] == (1.0,)  # wet only
    assert abs(d["/fx/2/par/02"][0] - fxctl.lin(375, 1, 3000)) < 1e-3       # 3/16 at 120 BPM = 375 ms
    sent.clear(); e.set_bpm(125.0)
    assert dict(sent)["/fx/2/par/02"][0] == round(fxctl.lin(360, 1, 3000), 4)
    sent.clear(); e.set_bpm(125.0); e._fx_follow_tempo()
    assert not sent                                                          # same ms: nothing again
    e.set_fx_beats(2, 0.0); sent.clear(); e.set_bpm(130.0)
    assert not sent                                                          # "Mixer": time left alone
    st = e.state()["fx"][2]
    assert st["preset"] == "delay" and st["delay"] and st["ctl"]
    sent.clear(); e.set_fx_amount(1, 0.9)
    assert not sent                                                          # FX 1 holds a GEQ: no amount
    e2 = Engine({"source": [{"name": "A", "channels": [3, 4]}]}, tmp_path / "scenes.json")
    assert e2.fx_cfg[2]["preset"] == "delay"                                 # saved with the inputs
    s2 = []
    e2.xair.send = lambda a, *v: s2.append((a, v))
    e2.xair.last_rx = time.monotonic()
    e2._on_osc("/fx/2/type", [fxctl.HALL])                                   # changed in X-Air Edit since
    assert not s2


def test_path_motion_and_tempo_sync(tmp_path):
    from entropymix.model import path_point
    sq = [[-0.5, 0.5], [0.5, 0.5], [0.5, -0.5], [-0.5, -0.5]]
    for k, p in enumerate(sq):                                              # passes through each point
        x, y = path_point(sq, k / 4)
        assert abs(x - p[0]) < 1e-9 and abs(y - p[1]) < 1e-9
    s = Source(id=0, name="A", channels=[1, 2])
    assert s.set("path", sq) and s.set("motion", "path")
    assert not s.set("path", [[0, 0]])                                      # one point is not a path
    s.tick(0.0); s.phase = 0.125; s.tick(0.0)
    assert abs(s.eff_y - 0.5) < 0.15 and abs(s.eff_x) < 0.1                 # between the first two (a curve)
    assert s.set("sync", 4) and not s.set("sync", 3)
    s.tick(0.1, beats=6.0)
    assert s.phase == 1.5                                                    # 4 beats per lap
    from entropymix.engine import Engine
    e = Engine({}, tmp_path / "scenes.json")
    for k in range(4):
        e.tap_tempo(now=10.0 + k * 0.5)
    assert e.bpm == 120.0
    e.tap_tempo(now=20.0)                                                   # long pause: starts again
    assert e.bpm == 120.0 and len(e._taps) == 1


def test_controller_learn(tmp_path):
    from entropymix.engine import Engine
    e = Engine({}, tmp_path / "scenes.json")
    assert not e.controller_button(6, 0x58)
    e.learn("tap")
    assert e.controller_button(6, 0x58) and e.controls["tap"] == [6, 0x58]
    n = len(e._taps)
    assert e.controller_button(6, 0x58) and len(e._taps) == n + 1
    e._save_layout()
    assert Engine({}, tmp_path / "scenes.json").controls == {"tap": [6, 0x58]}
    e.controls["dry"] = [6, 0x59]; e._save_layout()                       # an old Dry button is dropped
    assert Engine({}, tmp_path / "scenes.json").controls == {"tap": [6, 0x58]}


def test_ddj_faders_decks_and_pickup(tmp_path):
    import mido
    from entropymix.engine import Engine
    from entropymix.ddj import DDJ, pos_to_db
    cfg = {"source": [{"name": f"Deck {k}", "channels": [2 * k - 1, 2 * k]} for k in range(1, 5)]}
    e = Engine(cfg, tmp_path / "scenes.json")
    e.xair.send = lambda a, *v: None
    d = DDJ(e)
    def fader(side, v):
        v = int(v * 16383)
        d.handle(mido.Message("control_change", channel=side, control=0x13, value=v >> 7))
        d.handle(mido.Message("control_change", channel=side, control=0x33, value=v & 127))
    fader(0, 1.0); fader(1, 0.5)
    assert e.sources[0].fader == 0.0 and e.sources[1].fader == pos_to_db(0.5)
    d.handle(mido.Message("control_change", channel=6, control=0x1F, value=0))
    d.handle(mido.Message("control_change", channel=6, control=0x3F, value=0))
    assert e.xfade == 0.0
    e.set_param(2, "fader", pos_to_db(0.5))                                  # deck 3 sits at half
    d.handle(mido.Message("note_on", channel=0, note=0x60, velocity=127))     # SHIFT+KEY LOCK: left → deck 3
    assert d.decks == [3, 2] and not d.picked[0]
    fader(0, 0.9)                                                            # above deck 3's level: no jump
    assert e.sources[2].fader == pos_to_db(0.5) and e.sources[0].fader == 0.0
    fader(0, 0.45)                                                           # passes it: picked up
    assert d.picked[0] and e.sources[2].fader == pos_to_db(0.45)
    d.handle(mido.Message("note_on", channel=0, note=0x60, velocity=127))     # back to deck 1
    assert d.decks == [1, 2]


def test_stereo_test_preset(tmp_path):
    from entropymix.engine import Engine
    e = Engine({"source": [{"name": "A", "channels": [1, 2]}]}, tmp_path / "scenes.json")
    e.xair.send = lambda a, *v: None
    e.apply_mixer_preset("stereo_test")
    assert e.main_mode and e.sub_bus is None and len(e.speakers) == 2
    e.set_param(0, "fader", 0.0); e.set_param(0, "spread_lr", False)
    e.set_param(0, "x", -0.7); e.set_param(0, "y", 0.5)
    gl, gr = e.source_gains(e.sources[0])[0]
    assert gl > 0.9 and gr < 0.3


def test_setup_export_import(tmp_path):
    from entropymix.engine import Engine
    (tmp_path / "a").mkdir(); (tmp_path / "b").mkdir()
    a = Engine({"source": [{"name": "A", "channels": [1, 2]}]}, tmp_path / "a" / "scenes.json")
    a.xair.send = lambda *x: None
    a.apply_mixer_preset("stereo_test")
    a.edit_source(0, name="Deck 1"); a.set_usb(0, True); a.add_source(); a.add_fx()
    a.set_param(0, "x", -0.5); a.learn("tap"); a.controller_button(6, 0x58); a.save_scene("intro")
    data = a.export_setup()
    assert "mixer_ip" not in data["layout"]
    b = Engine({"source": [{"name": "X", "channels": [9, 10]}]}, tmp_path / "b" / "scenes.json")
    sent = []
    b.xair.send = lambda addr, *v: sent.append((addr, v))
    assert not b.import_setup({"nope": 1})
    assert b.import_setup(data)
    assert b.main_mode and [s.name for s in b.sources] == ["Deck 1", "Input 2", "FX 1"]
    assert b.sources[0].usb and b.sources[2].kind == "fx" and b.sources[0].x == -0.5
    assert b.controls == {"tap": [6, 0x58]} and "intro" in b.scenes
    assert ("/ch/09/mix/01/level", (0.0,)) in sent or any(a.startswith("/ch/09/") for a, _ in sent)


def test_ddj_fx_section_drives_motion(tmp_path):
    import mido
    from entropymix.engine import Engine
    from entropymix.ddj import DDJ
    cfg = {"source": [{"name": f"Deck {k}", "channels": [2 * k - 1, 2 * k]} for k in range(1, 3)]}
    e = Engine(cfg, tmp_path / "scenes.json")
    e.xair.send = lambda a, *v: None
    d = DDJ(e)
    d.handle(mido.Message("note_on", channel=4, note=0x47, velocity=127))      # left FX 1 = Orbit
    assert e.sources[0].motion == "orbit" and e.sources[1].motion == "off"
    d.handle(mido.Message("note_on", channel=4, note=0x47, velocity=127))      # again = off
    assert e.sources[0].motion == "off"
    d.handle(mido.Message("note_on", channel=5, note=0x49, velocity=127))      # right FX 3 = Spin
    assert e.sources[1].motion == "spin"
    d.handle(mido.Message("control_change", channel=5, control=0x06, value=127))
    assert abs(e.sources[1].motion_speed - 0.2) < 1e-6
    d.handle(mido.Message("control_change", channel=4, control=0x00, value=127))   # SHIFT + knob
    assert e.sources[0].fx1 == 0.0
    d.handle(mido.Message("note_on", channel=4, note=0x63, velocity=127))      # no path drawn: nothing
    assert e.sources[0].motion == "off"
    d.handle(mido.Message("note_on", channel=4, note=0x65, velocity=127))
    assert e.sources[0].everywhere


def test_setup_guide_inputs_preset(tmp_path):
    from entropymix.engine import Engine
    e = Engine({"source": [{"name": "Keep", "channels": [3, 4]}, {"name": "Gone", "channels": [9, 10]}]},
               tmp_path / "scenes.json")
    e.set_param(0, "x", 0.4)
    e.add_fx()
    import time
    sent = []
    e.xair.send = lambda a, *v: sent.append((a, v))
    e.xair.last_rx = time.monotonic()
    e.inputs_preset("mixxx", 4)
    ins = e.inputs()
    assert [s.channels for s in ins] == [[1, 2], [3, 4], [5, 6], [7, 8]]
    assert [s.name for s in ins] == ["Deck 1", "Deck 2", "Deck 3", "Deck 4"] and all(s.usb for s in ins)
    assert ins[1].x == 0.4                                                  # same channels: settings kept
    assert e.sources[-1].kind == "fx" and [s.id for s in e.sources] == list(range(5))
    assert ("/ch/01/preamp/rtnsw", (1,)) in sent and ("/ch/09/mix/01/level", (0.0,)) in sent
    sent.clear(); e.inputs_preset("line", 2)
    assert [s.channels for s in e.inputs()] == [[1, 2], [3, 4]] and not any(s.usb for s in e.inputs())
    assert ("/ch/05/preamp/rtnsw", (0,)) in sent and ("/ch/01/preamp/rtnsw", (0,)) in sent


def test_setup_done_saved_and_old_installs_count_as_done(tmp_path):
    from entropymix.engine import Engine
    e = Engine({}, tmp_path / "scenes.json")
    assert e.setup_done is False and e.state()["setup_done"] is False
    e.set_setup_done(True)
    assert Engine({}, tmp_path / "scenes.json").setup_done is True
    (tmp_path / "live.json").write_text('{"master": -3}')
    assert Engine({}, tmp_path / "scenes.json").setup_done is True


def test_pink_noise_wav_and_preset_maps(tmp_path):
    import io, wave
    from entropymix.web import pink_wav
    from entropymix.engine import Engine
    w = wave.open(io.BytesIO(pink_wav(seconds=0.5)))
    assert (w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()) == (2, 2, 44100, 22050)
    st = Engine({}, tmp_path / "scenes.json").state()
    quad = next(p for p in st["mixer_presets"] if p["id"] == "quad_sub")
    assert len(quad["pts"]) == 4 and quad["sub"]


def test_pin_set_from_ui_is_saved_and_checked(tmp_path):
    from entropymix.engine import Engine
    from entropymix.web import WebUI
    e = Engine({}, tmp_path / "scenes.json")
    w = WebUI(e, cert_dir=tmp_path / "local", pin="1111")
    assert e.pin_on and w.pin == "1111"
    w.handle({"type": "pin", "value": "12ab"})                       # not digits: ignored
    assert w.pin == "1111"
    w.handle({"type": "pin", "value": "4321"})
    assert WebUI(e, cert_dir=tmp_path / "local", pin="1111").pin == "4321"   # UI PIN wins over config
    class R:
        query = {"pin": "4321"}; cookies = {}
    assert w._authorized(R())
    R.query = {"pin": "1111"}
    assert not w._authorized(R())
    w.handle({"type": "pin", "value": ""})
    assert not e.pin_on and w._authorized(R()) and e.state()["pin_on"] is False



def test_a_page_without_the_pin_is_asked_and_never_locks_the_address(tmp_path):
    """Play used to retry without a PIN until the address was locked, and then the right PIN failed too."""
    import asyncio
    from aiohttp.test_utils import TestClient, TestServer
    from entropymix.engine import Engine
    from entropymix.web import WebUI, STATIC
    w = WebUI(Engine({}, tmp_path / "scenes.json"), cert_dir=tmp_path / "local", pin="4321")

    async def run():
        async with TestClient(TestServer(w.app)) as c:
            async def first(q=""):
                async with c.ws_connect("/ws" + q) as ws:
                    return await ws.receive_json()
            for _ in range(w.PIN_FREE_TRIES + 3):
                m = await first()
                assert (m["type"], m["wrong"], m["wait"]) == ("auth", False, 0)
            assert (await first("?pin=4321"))["type"] == "state"
            for _ in range(w.PIN_FREE_TRIES):
                m = await first("?pin=0000")
            assert m["wrong"] and 0 < m["wait"] <= w.PIN_WAIT_S      # guessing is still slowed down
            assert (await first("?pin=4321"))["type"] == "auth"
    asyncio.run(run())
    for page in ("js/play.js", "live.html"):                          # the PIN is kept where the full view keeps it
        assert "sessionStorage" not in (STATIC / page).read_text(encoding="utf-8")

def test_transition_in_and_out():
    s = Source(id=0, name="A", channels=[1, 2], x=0.5, y=0.0, width=0.6)
    s.tick(0)
    assert s.start_transition("in", "behind", beats=16)
    assert s.tr_gain == 0.0 and abs(s.eff_y + 1.0) < 1e-6 and s.eff_width == 0.0   # silent, at the back
    for _ in range(8):
        s.advance_transition(1.0)
    s.tick(0)
    assert 0.0 < s.tr_gain < 1.0 and s.tr is not None                            # halfway
    for _ in range(8):
        s.advance_transition(1.0)
    s.tick(0)
    assert s.tr is None and s.tr_gain == 1.0 and abs(s.eff_x - 0.5) < 1e-6      # home, plain again
    assert s.start_transition("out", "spiral", beats=4)
    for _ in range(4):
        s.advance_transition(1.0)
    s.tick(0)
    assert s.tr is not None and s.tr_gain == 0.0                                # stays out
    assert abs(math.hypot(s.eff_x, s.eff_y) - 1.0) < 1e-6                       # at the edge
    s.stop_transition()
    assert s.tr is None and s.tr_gain == 1.0
    assert not s.start_transition("sideways")


def test_demo_mixer_answers_and_meters_follow_sends():
    from entropymix.demo import DemoMixer, DEMO_IP
    from pythonosc.osc_message import OscMessage
    from pythonosc.osc_message_builder import OscMessageBuilder

    def msg(addr, *args):
        b = OscMessageBuilder(addr)
        for a in args:
            b.add_arg(a)
        return b.build().dgram

    got = []
    d = DemoMixer(lambda dg: got.append(OscMessage(dg)))
    d.receive(msg("/xinfo"))
    d.receive(msg("/ch/01/mix/03/tap"))
    d.receive(msg("/config/chlink/1-2"))
    assert [(m.address, m.params[0]) for m in got] == [("/xinfo", DEMO_IP), ("/ch/01/mix/03/tap", 4),
                                                        ("/config/chlink/1-2", 0)]
    v = d.meters(1.0)
    assert len(v) == 40 and all(-90 <= x <= 0 for x in v)
    assert max(v) == -90                                         # no channel set up yet: all silent
    d.receive(msg("/ch/01/config/name", "Deck 1"))
    v = d.meters(1.0)
    assert v[0] > -40 and max(v[2:16]) == -90                    # only the used channel plays
    assert v[X.xair_meter_index(1)] == -90                       # nothing sent to bus 1 yet
    d.receive(msg("/ch/01/mix/fader", 0.75))
    d.receive(msg("/ch/01/mix/01/level", 0.75))
    v = d.meters(1.0)
    assert abs(v[X.xair_meter_index(1)] - v[0]) < 0.01          # 0 dB fader and send: bus = channel
    for t in range(0, 600, 3):                                  # a used channel never goes silent
        assert d.meters(float(t))[0] > -40
    d.receive(msg("/ch/01/mix/on", 0))
    assert d.meters(1.0)[X.xair_meter_index(1)] == -90          # muted


def test_demo_mixer_is_offered_but_never_picked_by_auto():
    x = X.XAir("auto")
    assert x.auto and x.ip is None and x.demo is None
    assert [m["ip"] for m in x.mixers()] == ["local", "demo"]
    x.select("demo")
    assert x.demo is not None and not x.auto
    x.select(None)
    assert x.demo is None and x.auto


def test_transition_reach_and_floor():
    s = Source(id=0, name="A", channels=[1], x=0.0, y=0.0)
    s.tick(0)
    assert s.start_transition("out", "left", beats=2, reach=0.5, floor_db=-12)
    s.advance_transition(2.0)
    s.tick(0)
    assert abs(s.eff_x + 0.5) < 1e-6                                            # half way to the left edge
    assert abs(s.tr_gain - 10 ** (-12 / 20)) < 1e-6                             # background level, not silent


def test_preset_eases_in_and_lands_on_the_bar(tmp_path):
    from entropymix.engine import Engine
    e = Engine({"xr18": {"ip": "127.0.0.1"}, "source": [{"name": "A", "channels": [1, 2]}]}, tmp_path / "s.json")
    s = e.sources[0]
    s.tick(0, beats=0)
    x0, y0 = s.eff_x, s.eff_y
    e.beats = 5.2
    b1 = e.go(4, lambda: (s.set("motion", "orbit"), s.set("motion_size", 0.8), s.set("sync", 4)), {0})
    assert b1 == 12                                                 # a whole bar of easing, landing on a bar line
    s.tick(0, beats=5.2)
    assert abs(s.eff_x - x0) < 1e-6 and abs(s.eff_y - y0) < 1e-6   # nothing jumps at Go
    s.tick(0)                                                       # an in-between tick (a knob moved) keeps the ease
    assert abs(s.eff_x - x0) < 1e-6 and abs(s.eff_y - y0) < 1e-6
    s.tick(0, beats=8.0)
    assert 0.05 < math.hypot(s.eff_x, s.eff_y) < 0.75               # still on its way half way through
    s.tick(0, beats=12.0)
    assert s.ease is None and abs(math.hypot(s.eff_x, s.eff_y) - 0.8) < 1e-6   # full orbit from the bar on
    e.beats = 31.9                                                  # 8 bars just before a bar line: still ~32 beats
    assert e.go(32, lambda: s.start_transition("out", "stage", beats=16), {0}) == 64
    s.advance_transition(0.5)
    assert 0 < 1 - s.tr["u"] < 0.5 / 16                             # slow at first


def test_go_without_ease_is_immediate(tmp_path):
    from entropymix.engine import Engine
    e = Engine({"xr18": {"ip": "127.0.0.1"}, "source": [{"name": "A", "channels": [1, 2]}]}, tmp_path / "s.json")
    hits = []
    e.go(0, lambda: hits.append(1), {0})
    assert hits == [1] and e.sources[0].ease is None


def test_transition_held_on_the_fader():
    s = Source(id=0, name="A", channels=[1], x=0.0, y=0.0)
    s.set("fader", -90); s.tick(0)
    assert s.start_transition("fader", "left", reach=1.0)
    s.tick(0)
    assert s.eff_x < -0.9 and s.tr_gain == 1.0                  # fader down: far left, level left to the fader
    s.set("fader", 0); s.tick(0)
    assert abs(s.eff_x) < 1e-6 and s.tr                         # fader at the top (0 dB): home, and it stays held
    assert not s.advance_transition(64)                          # no clock of its own
    s.stop_transition()
    assert s.tr is None


def test_stopping_a_preset_leaves_the_sound_where_it_is():
    s = Source(id=0, name="A", channels=[1], x=0.0, y=0.0)
    s.tick(0)
    s.start_transition("out", "left", beats=4)
    s.advance_transition(2.0); s.tick(0)
    x, g = s.eff_x, s.tr_gain
    s.hold_transition(); s.tick(0)
    assert abs(s.eff_x - x) < 1e-9 and abs(s.tr_gain - g) < 1e-9     # no jump in place or level
    assert not s.advance_transition(4.0)                             # and it stays there
    s.start_transition("in", "left", beats=4)
    assert 0 < s.tr["u"] < 1                                         # an In carries on from there
    m = Source(id=1, name="B", channels=[2], x=0.0, y=0.0)
    m.set("motion", "orbit"); m.set("motion_size", 0.7); m.set("sync", 4)
    m.tick(0, beats=1.0)
    px, py = m.eff_x, m.eff_y
    m.freeze_motion(); m.set("motion", "off"); m.tick(0)
    assert abs(m.eff_x - px) < 1e-3 and abs(m.eff_y - py) < 1e-3     # motion off: stays where the orbit had it


# --- phase guard -----------------------------------------------------------
from entropymix.spatial import phase_guard, comb_depth_db


def _db(g):
    m = max(g)
    return [20 * math.log10(v / m) if v > 0 else -999 for v in g]


def test_phase_guard_off_is_identity():
    g = gains(-0.5, 0.5, SQUARE, "dbap", 6, 0.2, 0.5)
    assert phase_guard(g) == g


def test_phase_guard_keeps_power_and_limits_speakers():
    g = gains(-0.5, 0.5, SQUARE, "dbap", 6, 0.2, 0.5)
    out = phase_guard(g, max_speakers=2)
    assert sum(1 for v in out if v > 0) == 2
    assert abs(sum(v * v for v in out) - 1) < 1e-9


def test_phase_guard_gap_spares_top_pair():
    g = gains(0, 0.5, SQUARE, "dbap", 6, 0.2, 0.5)      # between FL and FR, rear ~ -4 dB
    out = phase_guard(g, min_gap_db=12)
    d = _db(out)
    assert abs(d[0] - d[1]) < 1e-6                        # phantom centre kept
    assert d[2] <= -12 + 1e-6 and d[3] <= -12 + 1e-6
    assert abs(sum(v * v for v in out) - 1) < 1e-9


def test_phase_guard_focus_doubles_differences():
    g = gains(-0.45, 0.3, SQUARE, "dbap", 6, 0.2, 0.5)
    out = phase_guard(g, focus=2)
    for a, b in zip(_db(g), _db(out)):
        assert abs(2 * a - b) < 1e-6
    assert abs(sum(v * v for v in out) - 1) < 1e-9
    eq = phase_guard([0.7, 0.7, 0.1, 0.1], focus=3)       # equal pair stays equal
    assert abs(eq[0] - eq[1]) < 1e-12


def test_phase_guard_send_cap():
    out = phase_guard([1.0, 0.0, 0.0, 0.0], max_send_db=-6)
    assert abs(out[0] - 10 ** (-6 / 20)) < 1e-9


def test_comb_depth():
    # one speaker: clean; listener exactly between two equal speakers: same arrival, clean
    assert comb_depth_db(0, 0.7, SQUARE, [1, 0, 0, 0]) == 0
    assert comb_depth_db(0, 0.707, SQUARE, [1, 1, 0, 0]) == 0
    # off-centre listener, equal levels: deep comb; gap of 15 dB at the speakers: shallow
    deep = comb_depth_db(-0.3, 0.0, SQUARE, [1, 1, 0, 0])
    g = 10 ** (-15 / 20)
    shallow = comb_depth_db(-0.3, 0.0, SQUARE, [1, g, 0, 0])
    assert deep > 10 and shallow < deep - 6


def test_engine_guard_setting_and_source_override(tmp_path):
    from entropymix.engine import Engine
    e = Engine({"xr18": {"ip": "127.0.0.1"}, "source": [{"name": "A", "channels": [1, 2]}]},
               tmp_path / "scenes.json")
    s = e.sources[0]
    s.set("x", -0.5); s.set("y", 0.5); s.set("spread", 0.5); s.tick(0)
    before = e.source_gains(s)[0]
    e.set_pan("guard_gap", 15)
    after = e.source_gains(s)[0]
    assert _db(after) != _db(before)
    assert sorted(_db(after))[1] <= -15 + 1e-6            # 3rd/4th loudest ≥ 15 dB down
    s.set("guard", False)
    assert e.source_gains(s)[0] == before


def test_sweep_wav_loops_whole_periods():
    import io, wave
    from entropymix.web import sweep_wav, SWEEP_P
    w = wave.open(io.BytesIO(sweep_wav(seconds=6, rate=8000)))
    assert w.getnchannels() == 2 and w.getframerate() == 8000
    assert w.getnframes() == 4 * int(round(SWEEP_P * 8000))


def test_measurements_kept_and_replaced(tmp_path):
    from entropymix.engine import Engine
    cfg = {"xr18": {"ip": "127.0.0.1"}, "source": [{"name": "A", "channels": [1, 2]}]}
    e = Engine(cfg, tmp_path / "scenes.json")
    e.add_measurement({"x": 0.1, "y": -0.3}, {"1": {"ms": 0, "db": 0, "pol": 1}, "2": {"ms": 3.2, "db": -4, "pol": -1}})
    e.add_measurement({"x": 0.12, "y": -0.3}, {"1": {"ms": 0, "db": 0}})      # same spot: replaces
    e.add_measurement({"x": "bad"}, {})                                          # ignored
    assert len(e.measured) == 1 and e.measured[0]["spk"] == {"1": {"ms": 0, "db": 0, "pol": 1}}
    e.add_measurement({"x": -0.5, "y": 0.2}, {"2": {"ms": 1, "db": -2, "pol": -1}})
    e2 = Engine(cfg, tmp_path / "scenes.json")                                   # saved in layout.json
    assert len(e2.measured) == 2 and e2.measured[1]["spk"]["2"]["pol"] == -1
    e2.clear_measurements()
    assert e2.measured == []
    e2.add_measurement({"x": 0, "y": 0}, {"1": {"ms": 0, "db": 0, "jit": 0.123}, "2": {"ms": 2, "db": -1, "jit": 99}})
    assert e2.measured[0]["spk"]["1"]["jit"] == 0.12 and e2.measured[0]["spk"]["2"]["jit"] == 50.0


def test_probe_gains_for_setup_phase_map(tmp_path):
    from entropymix.engine import Engine
    e = Engine({"xr18": {"ip": "127.0.0.1"}, "source": [{"name": "A", "channels": [1, 2]}]}, tmp_path / "scenes.json")
    pr = e.state()["probe"]
    assert len(pr["pts"]) == len(pr["gains"]) == 58
    assert all(len(g) == len(e.speakers) for g in pr["gains"])
    e.set_pan("guard_speakers", 1)
    assert all(sum(1 for v in g if v > 0) == 1 for g in e.probe_gains()["gains"])
    before = e.probe_gains()["gains"]
    assert e.probe_gains() is e.probe_gains()                  # cached between state() builds
    e.move_speaker(0, 0.0, 0.2)                                # moving a speaker refreshes it
    assert e.probe_gains()["gains"] != before


def test_guard_presets_and_scores(tmp_path):
    from entropymix.engine import Engine
    e = Engine({"xr18": {"ip": "127.0.0.1"}, "source": [{"name": "A", "channels": [1, 2]}]}, tmp_path / "scenes.json")
    g = e.guard_scores()
    assert g["preset"] == "off"
    sc = g["scores"]
    assert sc["off"] < sc["light"] < sc["medium"] < sc["strong"] < sc["solo"] == 1.0   # stronger = cleaner
    assert sc["now"] == sc["off"]
    e.set_guard_preset("medium")
    assert e.guard_scores()["preset"] == "medium" and e.pan["guard_focus"] == 3.0
    e.set_pan("guard_gap", 12)
    g = e.guard_scores()
    assert g["preset"] is None and 0 <= g["scores"]["now"] <= 1


def test_source_param_change_is_a_light_message(tmp_path):
    from entropymix.engine import Engine
    e = Engine({"xr18": {"ip": "127.0.0.1"}, "source": [{"name": "A", "channels": [1, 2]},
                                                         {"name": "B", "channels": [3, 4]}]}, tmp_path / "scenes.json")
    v = e.version
    e.set_param(1, "fader", -12.0)
    assert e.version == v                                   # no full state for one fader
    m = e.take_src_changes()
    assert list(m["sources"]) == ["1"] and m["sources"]["1"]["fader"] == -12.0 and "gains" in m["sources"]["1"]
    assert e.take_src_changes() is None                     # sent once
    e.set_master(-3.0)
    assert e.version > v                                    # global changes still send the whole state


def test_send_queue_keeps_only_the_newest_value_per_address():
    import asyncio
    from entropymix.xair import XAir
    from pythonosc.osc_message import OscMessage
    async def run():
        x = XAir("127.0.0.1")
        out = []
        class T:
            def sendto(self, d, a): out.append(OscMessage(d))
        x.transport = T()
        for k in range(x.BURST + 10):                # fill the burst, then 10 wait in the queue
            x.send(f"/t/{k:03d}", k)
        for v in range(50):                          # a fader moves while the burst drains
            x.send("/t/045", 1000 + v)
        await asyncio.sleep(0.3)
        sent = [(m.address, m.params[0]) for m in out]
        assert len(sent) == x.BURST + 10 and ("/t/045", 1049) in sent and ("/t/045", 45) not in sent
        assert [a for a, _ in sent] == sorted(a for a, _ in sent)     # order kept
    asyncio.run(run())


def test_ws_origin_and_pin_lockout(tmp_path):
    from entropymix.engine import Engine
    from entropymix.web import WebUI
    w = WebUI(Engine({}, tmp_path / "scenes.json"), cert_dir=tmp_path / "local", pin="2468")
    class R:
        host = "192.168.1.5:8080"; remote = "192.168.1.9"; query = {}; cookies = {}
        headers = {"Origin": "http://192.168.1.5:8080"}
    assert w._same_origin(R())
    R.headers = {"Origin": "http://evil.example"}
    assert not w._same_origin(R())
    R.headers = {}
    assert w._same_origin(R())                                       # scripts: no Origin, PIN still applies
    for _ in range(w.PIN_FREE_TRIES):
        assert not w._pin_locked(R())
        w._pin_result(R(), False)
    assert w._pin_locked(R())                                        # 5 wrong: wait before the next try
    R.remote = "192.168.1.10"
    assert not w._pin_locked(R())                                    # per address


def test_guard_scores_wait_while_the_layout_is_dragged(tmp_path):
    import asyncio
    from entropymix.engine import Engine
    e = Engine({"xr18": {"ip": "127.0.0.1"}, "source": [{"name": "A", "channels": [1, 2]}]}, tmp_path / "scenes.json")
    first = e.guard_scores()["scores"]
    async def run():
        e.move_speaker(0, -0.2, 0.9)
        assert e.guard_scores()["scores"] is first                   # mid-drag: the old scores
        v = e.version
        await asyncio.sleep(e.SCORES_SETTLE + 0.1)
        assert e.version > v                                         # asks the UI for a new state
        assert e.guard_scores()["scores"] is not first               # rested: recomputed
    asyncio.run(run())


def test_testsound_wav_puts_signal_on_the_source_channels():
    import io, wave, array
    from entropymix.testsound import wav_bytes, sweep_loop, SWEEP_P
    w = wave.open(io.BytesIO(wav_bytes([0.5, -0.5, 0.25], channels=[3, 4], nch=4, rate=8000)))
    assert w.getnchannels() == 4 and w.getnframes() == 3
    pcm = array.array("h", w.readframes(3))
    assert list(pcm[:4]) == [0, 0, 16383, 16383] and pcm[4:8].tolist() == [0, 0, -16383, -16383]
    assert len(sweep_loop(seconds=6, rate=1000)) == 4 * int(round(SWEEP_P * 1000))


def test_set_test_with_sound_off_platform(tmp_path):
    from entropymix.engine import Engine
    e = Engine({"xr18": {"ip": "127.0.0.1"}, "source": [{"name": "A", "channels": [1, 2]}]}, tmp_path / "scenes.json")
    e.test_sound.available = False                      # no afplay here: silently nothing
    e.set_test(0, e.speakers[0]["bus"], "noise")
    assert e.test and e.test_sound.kind is None
    assert e.state()["test_sound"]["available"] is False
    e.set_test(None, None)


    from entropymix.engine import Engine
    e = Engine({"xr18": {"ip": "127.0.0.1"}, "source": [{"name": "A", "channels": [1, 2]}]}, tmp_path / "scenes.json")
    sent = []
    e.xair.send = lambda addr, *a: sent.append((addr, a))
    s = e.sources[0]
    s.set("fader", -90); s.set("mute", True)
    e.test_sound.available = False
    e.set_test(0, e.speakers[0]["bus"])
    assert e.fader_db(s) == e.TEST_START_DB and not e.muted(s)
    if not e.main_mode:
        assert any(a == "/ch/01/mix/on" and v == (1,) for a, v in sent)
    e._on_osc("/ch/01/mix/fader", [0.75])                 # mixer echoes the test level
    assert s.fader == -90                                  # the user's fader is kept
    sent.clear()
    e.set_test(None, None)
    assert e.fader_db(s) == -90 and e.muted(s)
    if not e.main_mode:
        assert any(a == "/ch/01/mix/on" and v == (0,) for a, v in sent)


def test_delete_one_measurement(tmp_path):
    from entropymix.engine import Engine
    e = Engine({"xr18": {"ip": "127.0.0.1"}, "source": [{"name": "A", "channels": [1, 2]}]}, tmp_path / "scenes.json")
    e.add_measurement({"x": 0.0, "y": 0.0}, {"1": {"ms": 0, "db": 0}})
    e.add_measurement({"x": 0.5, "y": 0.0}, {"1": {"ms": 1, "db": 0}})
    e.delete_measurement(0)
    e.delete_measurement(5)                                   # out of range: ignored
    assert [m["at"]["x"] for m in e.measured] == [0.5]


def test_room_eq_set_sent_and_cleared(tmp_path):
    import asyncio, types
    from entropymix.engine import Engine
    from entropymix import xair as X
    asyncio.set_event_loop(asyncio.new_event_loop())
    e = Engine({"source": [{"name": "A", "channels": [1, 2]}]}, tmp_path / "s.json")
    sent = []
    e.xair = types.SimpleNamespace(connected=True, send=lambda addr, *a: sent.append((addr, a)))
    e.apply_mixer_preset("stereo_test")
    sent.clear()
    e.set_room_eq({"101": [[250, -5, 1.4], [3000, 9, 2], [8000, -20, 50], [1, 2, 3], [5, 5, 5]]})
    assert [sp.get("room_eq") for sp in e.speakers][0] == [sp.get("room_eq") for sp in e.speakers][1]   # L/R share
    eq = e.speakers[0]["room_eq"]
    assert len(eq) == 4 and eq[1][2] == 3.0 and eq[2][2] == -12.0 and eq[2][3] == 8.0 and eq[3][1] == 40.0
    d = dict((a, v) for a, v in sent if v)
    assert d["/lr/eq/2/g"] == (X.eqgain_to_float(-5),) and not any(a.startswith("/bus/") for a, _ in sent)
    e2 = Engine({"source": [{"name": "A", "channels": [1, 2]}]}, tmp_path / "s.json")     # kept in layout.json
    assert e2.speakers[1]["room_eq"][0][1] == 250
    sent.clear()
    e.set_room_eq({"102": []})
    assert "room_eq" not in e.speakers[0] and dict((a, v) for a, v in sent if v)["/lr/eq/2/g"] == (X.eqgain_to_float(0),)
    e.add_measurement({"x": 0, "y": 0}, {"101": {"ms": 0, "db": 0, "fr": [1.234, 99] + [0] * 30}})
    assert e.measured[-1]["spk"]["101"]["fr"][:2] == [1.2, 40.0] and len(e.measured[-1]["spk"]["101"]["fr"]) == 24


def test_reroute_speakers_moves_outputs_not_places(tmp_path):
    import asyncio, types
    from entropymix.engine import Engine
    asyncio.set_event_loop(asyncio.new_event_loop())
    e = Engine({"source": [{"name": "A", "channels": [1, 2]}]}, tmp_path / "s.json")
    e.xair = types.SimpleNamespace(connected=True, send=lambda addr, *a: None)
    e.apply_mixer_preset("stereo_test")
    e.speakers[0]["trim"] = -2.0
    (l, r) = [dict(sp) for sp in e.speakers]
    e.reroute_speakers([r["bus"], l["bus"]])
    a, b = e.speakers
    assert (a["name"], a["x"], a["bus"], a.get("trim")) == (l["name"], l["x"], r["bus"], r.get("trim"))
    assert (b["name"], b["x"], b["bus"], b.get("trim")) == (r["name"], r["x"], l["bus"], -2.0)
    e.reroute_speakers([1, 2])                     # not this rig's outputs: ignored
    assert e.speakers[0]["bus"] == r["bus"]


def test_meas_run_steps_reach_the_state(tmp_path):
    from entropymix.engine import Engine
    e = Engine({"source": [{"name": "A", "channels": [1, 2]}]}, tmp_path / "s.json")
    seen = []
    e.listeners.append(lambda sid, p, v, o: seen.append(p))
    e.meas_run({"phase": "start", "id": 7, "n": 3})
    e.meas_run({"phase": "spk", "id": 7, "bus": 101})
    e.meas_run({"phase": "bogus"})
    assert e.run_step["phase"] == "spk" and e.run_step["bus"] == 101 and e.run_step["seq"] == 2
    assert seen.count("meas_run") == 2


def test_page_icons_inline():
    """iOS can't fetch the home-screen icon behind the self-signed certificate: it is in the page."""
    import json as _json
    from entropymix.web import page_html, manifest_json
    html = page_html().decode()
    assert 'rel="apple-touch-icon" href="data:image/png;base64,' in html
    assert 'href="/icons/apple-touch-icon.png"' not in html
    m = _json.loads(manifest_json())
    assert m["icons"] and all(i["src"].startswith("data:image/png;base64,") for i in m["icons"])


def test_speaker_test_stops_by_itself_and_with_its_device(tmp_path):
    import asyncio, types
    from entropymix.engine import Engine
    from entropymix.web import WebUI

    async def run():
        e = Engine({"source": [{"name": "A", "channels": [1, 2]}]}, tmp_path / "s.json")
        e.xair = types.SimpleNamespace(connected=True, send=lambda addr, *a: None)
        e.apply_mixer_preset("stereo_test")
        e.TEST_MAX_S = 0.05
        e.set_test(0, e.speakers[0]["bus"])
        assert e.test
        await asyncio.sleep(0.1)
        assert e.test is None                       # timed out
        w = WebUI.__new__(WebUI); w.engine = e
        phone, laptop = object(), object()
        w.handle({"type": "test", "source": 0, "bus": e.speakers[0]["bus"]}, phone)
        assert w.test_owner is phone
        w.handle({"type": "test", "source": None, "bus": None}, laptop)
        assert w.test_owner is None and e.test is None
    asyncio.run(run())


def test_source_risk_map_and_adaptive_guard(tmp_path):
    from entropymix.engine import Engine
    from entropymix.model import Source
    e = Engine({"xr18": {"ip": "127.0.0.1"}, "source": [{"name": "A", "channels": [1]}]}, tmp_path / "scenes.json")
    r = e.source_risk()
    n = r["n"]
    assert len(r["raw"]) == len(r["now"]) == n * n and all(0 <= v <= 1 for v in r["raw"])
    mid = n // 2
    # halfway between the two front speakers both play at the same level: risky;
    # right at a speaker it is clean
    assert r["raw"][(n - 1) * n + mid] > 0.3
    assert e.risk_at(0.707, 0.707) < 0.15
    assert r["now"] == r["raw"]                       # guard off: the same
    assert e.source_risk() is r                       # cached
    # Adaptive: no change where the risk is 0, stronger focus where it is high
    s = Source(id=-1, name="p", channels=[0])
    s.spread = 0.0
    s.x, s.y = 0.35, 0.25
    s.tick(0)
    manual = e.source_gains(s)[0]
    e.set_pan("guard_mode", "adaptive")
    e.set_pan("guard_protect", 1.0)
    adaptive = e.source_gains(s)[0]
    assert max(adaptive) > max(manual)                # tighter on its nearest speaker
    assert abs(sum(v * v for v in adaptive) - sum(v * v for v in manual)) < 1e-6   # same power
    r2 = e.source_risk()
    assert sum(r2["now"]) < sum(r2["raw"])            # cleaner overall
    e.set_pan("guard_protect", 0.0)
    assert e.source_gains(s)[0] == manual             # Protection 0 = like Manual
    e.set_pan("guard_mode", "bogus")
    assert e.pan["guard_mode"] == "adaptive"
    e.set_pan("guard_protect", 1.0)
    sc = e.guard_scores()["scores"]
    assert sc["now"] > sc["manual"]                   # Adaptive is cleaner than the same settings by hand


def test_beam_in_comb_and_scores(tmp_path):
    import math
    from entropymix.spatial import beam_gain, comb_depth_db
    from entropymix.engine import Engine
    assert beam_gain(0, 0, 0.0, math.radians(45), 1, 0.5) == 1.0          # inside the beam
    assert abs(20 * math.log10(beam_gain(0, 0, 0.0, math.radians(45), -1, 0)) + 12) < 1e-9   # behind
    assert beam_gain(0, 0, 0.0, 0.0, -1, 0) == 1.0                       # omni
    spk = [(-0.5, 0.0), (0.5, 0.0)]
    flat = comb_depth_db(0.1, 0.4, spk, [1, 1], 12)
    # the right speaker turned away from the listener: its copy is weaker, the notches shallower
    away = comb_depth_db(0.1, 0.4, spk, [1, 1], 12, dirs=[None, (0.0, math.radians(30))])
    assert away < flat
    e = Engine({"xr18": {"ip": "127.0.0.1"}, "source": [{"name": "A", "channels": [1]}]}, tmp_path / "scenes.json")
    before = e.guard_scores()["scores"]["now"]
    e.edit_speaker(0, aim=225)                                          # FL faces out, away from the audience
    assert e.guard_scores()["scores"]["now"] != before                 # the scores see the aim


def test_guard_auto(tmp_path):
    from entropymix.engine import Engine
    e = Engine({"xr18": {"ip": "127.0.0.1"}, "source": [{"name": "A", "channels": [1]}]}, tmp_path / "scenes.json")
    au = e.guard_scores()["auto"]
    sc = au["scenes"]
    assert set(sc) == {"off", "light", "medium", "strong", "solo"}
    assert sc["solo"]["motion"] < 0.2 < sc["strong"]["motion"] < sc["off"]["motion"]   # Solo jumps, Focus glides
    assert sc["solo"]["point"] == 1.0
    assert au["pick"] != "solo"                       # a jumping source costs more than it gains here
    e.set_guard_preset("auto")
    assert e.guard_scores()["preset"] == au["pick"]


def test_hold_and_return_home(tmp_path):
    import asyncio
    from entropymix.engine import Engine
    asyncio.set_event_loop(asyncio.new_event_loop())
    e = Engine({"source": [{"name": "A", "channels": [1, 2], "fader": -3},
                           {"name": "B", "channels": [3], "fader": 0}]}, tmp_path / "s.json")
    a, b = e.sources
    a.set("glide", 0)
    e.set_param(0, "x", -0.4); e.set_param(0, "y", 0.3)
    assert a.home is None
    e.set_param(0, "motion", "orbit")              # starts to move: home is where it was
    assert a.home["x"] == -0.4 and a.home["y"] == 0.3 and not a.home["pinned"]
    a.tick(1.7)
    e.set_param(0, "fader", -9); e.set_param(0, "eq_low", 4)
    moved = (a.eff_x, a.eff_y)
    e.hold(0)                                       # brakes to rest right where the motion had it, level unchanged
    assert a.motion == "off" and math.hypot(a.x - moved[0], a.y - moved[1]) <= COAST_MAX + 1e-3
    a.tick(0)
    assert (a.eff_x, a.eff_y) == moved              # no jump at the press
    assert a.fader == -9
    e.return_home(0)                                # back home; fader and EQ are not touched
    a.tick(0.01)
    assert (a.x, a.y) == (-0.4, 0.3) and a.fader == -9 and a.eq_low == 4
    # a pinned home is not replaced when it starts to move again
    e.set_param(0, "x", 0.5); e.set_home(0)
    e.set_param(0, "x", 0.1); e.set_param(0, "motion", "drift")
    assert a.home["x"] == 0.5 and a.home["pinned"]
    # an In / Out held midway keeps its level through Return
    e.transition(1, "out", "stage", 4)
    b.advance_transition(2)
    b.tick(0)
    lvl = b.tr_gain
    e.return_home(None)                             # Return all
    assert b.tr and b.tr.get("held") and abs(b.tr_gain - lvl) < 1e-9
    assert a.motion == "off" and a.x == 0.5
    # home survives the live file and is cleaned on the way in
    assert a.set("home", {"x": 3, "y": 0, "width": 0.5, "rotation": 0, "spread": 0, "everywhere": 0})
    assert a.home["x"] == 1.0
    assert not a.set("home", {"x": 0})               # broken: ignored


def test_partial_scene_recall(tmp_path):
    import asyncio
    from entropymix.engine import Engine
    asyncio.set_event_loop(asyncio.new_event_loop())
    e = Engine({"source": [{"name": "A", "channels": [1, 2], "fader": 0}]}, tmp_path / "s.json")
    a = e.sources[0]
    a.set("glide", 0)
    e.set_param(0, "x", 0.5); e.set_param(0, "eq_high", 3); e.set_param(0, "motion", "swing")
    e.save_scene("s")
    e.set_param(0, "motion", "off"); e.set_param(0, "x", -0.5); e.set_param(0, "eq_high", -6)
    e.set_param(0, "fader", -10)
    e.load_scene("s", parts=["sound"])              # only EQ / filter / FX sends
    assert a.eq_high == 3 and a.x == -0.5 and a.motion == "off" and a.fader == -10
    e.load_scene("s", parts=["place"])
    assert a.x == 0.5 and a.motion == "off"
    e.load_scene("s", parts=["motion"])
    assert a.motion == "swing" and a.fader == -10
    e.load_scene("s", parts=[])                      # nothing chosen: nothing happens
    e.load_scene("s", parts=["place"])               # a moving source holds before it is placed
    assert a.motion == "off"


def _eng(tmp_path):
    import asyncio
    from entropymix.engine import Engine
    asyncio.set_event_loop(asyncio.new_event_loop())
    e = Engine({"source": [{"name": "A", "channels": [1, 2], "fader": -3},
                           {"name": "B", "channels": [3], "fader": 0}]}, tmp_path / "s.json")
    for s in e.sources:
        s.set("glide", 0)
    return e


def test_stop_buttons_hold_and_keep_level(tmp_path):
    """Every × in the UI is Hold: a source faded to -12 dB by an In / Out stays at -12 dB."""
    e = _eng(tmp_path)
    a = e.sources[0]
    e.transition(0, "out", "stage", 8, floor_db=-12)
    a.advance_transition(8); a.tick(0)
    assert abs(20 * math.log10(a.tr_gain) + 12) < 0.1
    e.hold(0)                                        # what the deck row's × sends now
    a.tick(0.5)
    assert abs(20 * math.log10(a.tr_gain) + 12) < 0.1
    e.set_param(0, "motion", "orbit"); a.tick(1.0); e.hold(0)   # Orbit stops where it is, level kept
    assert a.motion == "off" and abs(20 * math.log10(a.tr_gain) + 12) < 0.1 and a.fader == -3
    html = (Path(__file__).resolve().parents[1] / "entropymix/static/index.html").read_text(encoding="utf-8")
    assert 'dir:"stop"' not in html                  # no button jumps a faded source back to full level


def test_arc_goes_out_and_comes_back(tmp_path):
    e = _eng(tmp_path)
    a = e.sources[0]
    e.set_param(0, "x", 0.3); e.set_param(0, "y", 0.2)
    e.set_param(0, "fader", -6)
    e.bpm = 120.0
    assert e.shot(0, "arc", 16, 0.8) is None         # 16 beats at 120 BPM = 8 s, way back included
    assert a.home["x"] == 0.3 and a.home["y"] == 0.2 # home = where it started
    assert e.shot(0, "arc", 16) == "running"         # a second tap does nothing
    e.bpm = 60.0                                     # the tempo is locked at the start
    far, t = 0.0, 0.0
    while a.shot and t < 20:
        a.advance_shot(0.05); a.tick(0.05); t += 0.05
        far = max(far, math.hypot(a.eff_x - 0.3, a.eff_y - 0.2))
        assert a.fader == -6 and a.tr_gain == 1.0
    assert abs(t - 8.0) < 0.1 and far > 0.5
    assert a.eff_x < 0 or far > 0.5                   # it went to the other side
    assert abs(a.eff_x - 0.3) < 1e-9 and abs(a.eff_y - 0.2) < 1e-9 and (a.x, a.y) == (0.3, 0.2)


def test_arc_hold_return_and_takeover(tmp_path):
    e = _eng(tmp_path)
    a = e.sources[0]
    e.set_param(0, "x", 0.3); e.set_param(0, "y", 0.2); e.set_home(0)
    e.shot(0, "arc", 8)
    a.advance_shot(1.0); a.tick(0)
    mid = (a.eff_x, a.eff_y)
    e.hold(0)                                        # stays where it is and won't come back by itself
    assert a.shot is None and abs(a.x - mid[0]) < 1e-3 and abs(a.y - mid[1]) < 1e-3
    assert a.home["x"] == 0.3 and a.home["pinned"]   # a gesture never overwrites home
    e.return_home(0); a.tick(0.01)
    assert (a.x, a.y) == (0.3, 0.2)
    e.shot(0, "arc", 8); a.advance_shot(1.0)
    e.set_param(0, "x", -0.5)                        # a drag takes over: the gesture is gone
    assert a.shot is None and a.x == -0.5
    # refused while something else drives the place
    e.transition(1, "in", "stage", 16)
    assert e.shot(1, "arc") == "in_out" and e.sources[1].shot is None
    e.set_param(0, "everywhere", True)
    assert e.shot(0, "arc") == "everywhere"


def test_mixxx_deck_tempo_drives_gestures(tmp_path):
    """Each deck's BPM comes from Mixxx; when Mixxx goes quiet the tapped tempo takes over."""
    import mido
    from entropymix.mixxx import MixxxTempo, STALE_S
    e = _eng(tmp_path)
    e.bpm = 120.0
    mx = MixxxTempo(e)
    a, b = e.sources
    assert e.source_bpm(a) == (120.0, "tap")
    mx.handle(mido.Message("pitchwheel", channel=0, pitch=round(128.0 * 50) - 8192), now=10.0)
    mx.handle(mido.Message("pitchwheel", channel=1, pitch=round(174.02 * 50) - 8192), now=10.0)
    mx.handle(mido.Message("note_on", channel=0, note=1, velocity=127), now=10.0)
    assert e.source_bpm(a) == (128.0, "mixxx") and e.source_bpm(b) == (174.02, "mixxx")
    assert e.ctl["mixxx"]["play"][:2] == [True, False] and e.ctl["mixxx"]["live"]
    e.shot(0, "arc", 16)                                  # 16 beats at deck 1's 128 BPM = 7.5 s
    assert abs(16 / a.shot["bps"] - 7.5) < 1e-6
    mx.handle(mido.Message("pitchwheel", channel=1, pitch=-8192), now=11.0)   # deck 2 not analysed
    assert e.source_bpm(b) == (128.0, "lead")             # not analysed: the leading deck's tempo
    mx.expire(now=11.0 + STALE_S + 0.1)                  # Mixxx closed: nothing stale is kept
    assert e.source_bpm(a)[1] == "tap" and not e.ctl["mixxx"]["live"]


def test_mixxx_tempo_runs_the_clock_and_hides_tap(tmp_path):
    """While Mixxx gives a tempo, the loudest playing deck leads the shared clock and Tap does nothing."""
    import mido
    from entropymix.mixxx import MixxxTempo, STALE_S
    e = _eng(tmp_path)
    e.bpm = 120.0
    mx = MixxxTempo(e)
    pw = lambda ch, bpm: mido.Message("pitchwheel", channel=ch, pitch=round(bpm * 50) - 8192)
    mx.handle(pw(0, 126.0), now=1.0); mx.handle(pw(1, 140.0), now=1.0)
    assert e.tempo_src == "mixxx" and e.bpm in (126.0, 140.0)          # loaded, nothing playing yet
    e.set_param(0, "fader", -20); e.set_param(1, "fader", 0)
    mx.handle(mido.Message("note_on", channel=0, note=1, velocity=127), now=1.5)
    assert e.bpm == 126.0                                               # the only deck playing
    mx.handle(mido.Message("note_on", channel=1, note=1, velocity=127), now=2.0)
    assert e.bpm == 140.0                                               # both play: the louder one leads
    e.tap_tempo(now=3.0); e.tap_tempo(now=3.5)
    assert e.bpm == 140.0 and e.state()["tempo_src"] == "mixxx"          # Tap is hidden and ignored
    mx.expire(now=2.0 + STALE_S + 0.1)
    assert e.tempo_src == "tap"                                         # Mixxx gone: Tap is back
    e.tap_tempo(now=10.0); e.tap_tempo(now=10.5)
    assert e.bpm == 120.0


def test_synced_motion_follows_its_own_deck_tempo(tmp_path):
    """Two decks at different tempos: each synced motion laps on its own deck's beats, not the lead's."""
    e = _eng(tmp_path)
    e.bpm = 120.0
    a, b = e.sources
    e.set_deck_tempo([120.0, 150.0], [True, True])
    e.bpm = 120.0                                    # the shared clock follows deck 1
    ins, dt = e.inputs(), 0.05
    for _ in range(int(60 / dt)):                    # one minute
        e.beats += dt * e.bpm / 60.0
        _, ba = e._source_clock(a, dt, ins)
        _, bb = e._source_clock(b, dt, ins)
    assert abs(ba - 120) < 0.5 and abs(bb - 150) < 0.5
    e.set_deck_tempo([120.0, None], [True, False])   # deck 2 not known any more: back on the shared clock
    before = bb
    e.beats += dt * e.bpm / 60.0
    _, bb = e._source_clock(b, dt, ins)
    assert abs(bb - before - dt * 2) < 1e-6         # 120 BPM = 2 beats a second, no jump


def test_mixxx_mapping_installs_itself(tmp_path):
    from entropymix.mixxx import install_mapping, MAPPING_FILES, MAPPING_DIR
    a, b = tmp_path / "Mixxx", tmp_path / "ro"
    a.mkdir()
    r = install_mapping([a])
    assert r["installed"] == [str(a / "controllers")] and not r["error"]
    for n in MAPPING_FILES:
        assert (a / "controllers" / n).read_bytes() == (MAPPING_DIR / n).read_bytes()
    assert install_mapping([])["error"]                    # Mixxx never started: said, not fatal
    b.write_text("not a folder")
    assert install_mapping([b])["error"] and not install_mapping([b])["installed"]


def test_moments_come_back_by_themselves(tmp_path):
    """Orbit (one lap), Sweep and Bloom end exactly where they started; level is never touched."""
    e = _eng(tmp_path)
    a = e.sources[0]
    e.set_param(0, "x", 0.2); e.set_param(0, "y", 0.3); e.set_param(0, "width", 0.3); e.set_param(0, "spread", 0.1)
    e.set_param(0, "fader", -6)
    e.bpm = 120.0
    for kind in ("orbit", "sweep", "bloom"):
        assert e.shot(0, kind, 8, 0.9) is None, kind
        far, wide, t = 0.0, 0.0, 0.0
        while a.shot and t < 10:
            a.advance_shot(0.05); a.tick(0.05); t += 0.05
            far = max(far, math.hypot(a.eff_x - 0.2, a.eff_y - 0.3))
            wide = max(wide, a.eff_spread)
            assert a.fader == -6 and a.tr_gain == 1.0
        assert abs(t - 4.0) < 0.1, kind
        assert (far > 0.5) if kind != "bloom" else (wide > 0.8 and far < 1e-9), kind
        assert abs(a.eff_x - 0.2) < 1e-9 and abs(a.eff_y - 0.3) < 1e-9 and abs(a.eff_spread - 0.1) < 1e-9, kind
    # Hold during Bloom keeps it as wide as it is; an already wide source can't Bloom
    e.shot(0, "bloom", 8, 1.0); a.advance_shot(2.0); a.tick(0)
    wide = a.eff_spread
    e.hold(0)
    assert a.shot is None and abs(a.spread - wide) < 1e-3
    e.set_param(0, "spread", 1.0); e.set_param(0, "width", 1.0)
    assert e.shot(0, "bloom") == "already_wide"


def test_throw_flies_off_and_drifts_home_only_on_fx(tmp_path):
    e = _eng(tmp_path)
    fx = e.add_fx() if hasattr(e, "add_fx") else None
    rtn = next(s for s in e.sources if s.kind == "fx")
    rtn.set("glide", 0)
    assert e.shot(0, "throw") == "not_fx"                 # a dry deck: move its echo instead
    e.set_param(rtn.id, "x", 0.0); e.set_param(rtn.id, "y", 0.5)
    e.bpm = 120.0
    assert e.shot(rtn.id, "throw", 16, 1.0) is None       # 8 s
    ys, t = [], 0.0
    while rtn.shot and t < 10:
        rtn.advance_shot(0.05); rtn.tick(0.05); t += 0.05; ys.append(rtn.eff_y)
    low = min(range(len(ys)), key=ys.__getitem__)
    assert ys[low] < -0.8 and low * 0.05 < 2.0            # at the back within the first fifth
    assert abs(rtn.eff_y - 0.5) < 1e-9


def test_favourites_and_profiles(tmp_path):
    e = _eng(tmp_path)
    e.set_profile("ambient")
    assert [f["kind"] for f in e.favs] == ["bloom", "orbit", "arc"] and e.profile_name == "ambient"
    a = e.sources[0]
    before = (a.x, a.y, a.width, a.fader, a.motion)
    e.set_profile("techno")                               # nothing that plays changes
    assert (a.x, a.y, a.width, a.fader, a.motion) == before and a.shot is None
    old = list(e.favs)
    assert e.add_fav({"kind": "orbit", "beats": 64, "size": 0.5}) is False   # full: nothing drops by itself
    assert e.favs == old and e.profile_name == "techno"
    assert e.add_fav({"kind": "orbit", "beats": 64, "size": 0.5}, replace=9) is False and e.favs == old
    assert e.add_fav({"kind": "orbit", "beats": 64, "size": 0.5}, replace=1) is True
    assert e.favs == [old[0], {"kind": "orbit", "beats": 64, "size": 0.5}, old[2]] and e.profile_name == "custom"
    assert e.add_fav(dict(old[0])) is True and len(e.favs) == 3            # already there: no change
    e.add_fav({"kind": "nope", "beats": 4, "size": 1})    # not a Moment: ignored
    e.remove_fav(0)
    assert len(e.favs) == 2
    e._maybe_save_live() if hasattr(e, "_maybe_save_live") else None
    data = e._live_data()
    assert data["favs"] == e.favs and data["profile"] == "custom"
    assert e.state()["favs"] == e.favs and any(p["id"] == "dub" for p in e.state()["profiles"])


def test_mixer_link_state_is_truthful(tmp_path):
    """The UI's mixer dot: ok while the mixer is heard, quiet after a short silence (not confirmed), off when gone."""
    import time as _t
    e = _eng(tmp_path)
    x = e.xair
    x.last_rx = 0.0
    assert e.mixer_link()[0] == "off" and e.tx_ui()["link"] == "off"
    x.meters = True                                       # XR18: meters stream, so silence shows fast
    x.last_rx = _t.monotonic() - 0.5
    assert e.mixer_link()[0] == "ok"
    x.last_rx = _t.monotonic() - 4.0
    assert e.mixer_link()[0] == "quiet"
    x.meters = False                                      # no meters: only the 8 s keepalive answers
    assert e.mixer_link()[0] == "ok"
    x.last_rx = _t.monotonic() - 11.0
    assert e.mixer_link()[0] == "quiet"
    x.last_rx = _t.monotonic() - 13.0                     # past the 12 s connected window
    assert e.mixer_link()[0] == "off"
    tx = e.tx_ui()
    assert tx["link"] == "off" and tx["rx"] >= 13 and tx["demo"] is False


def test_output_budget_plan():
    """8 mains + sub + booth on an XR18 (8 outputs) must report the clash and the nearest
    splits that fit, never configure half of it."""
    from entropymix import routing, xair as X
    spk = [{"name": f"S{k + 1}", "bus": b} for k, b in enumerate([1, 2, 3, 4, 5, 6, X.MAIN_L, X.MAIN_R])]
    r = routing.plan(max_buses=6, main_pair=True, speakers=spk, sub_bus=5, sub_on_main=False, booth_bus=6)
    assert not r["ok"] and r["need"] == 10 and r["have"] == 8
    assert {p["code"] for p in r["problems"]} == {"shared"}
    labels = [f["label"] for f in r["fits"]]
    assert labels[0] == "6 speakers + sub + booth" and "8 speakers" in labels
    assert all(routing.capacity(6, True, f["sub"], f["booth"]) >= f["speakers"] for f in r["fits"])
    # a fitting setup: ready, with the spare output named
    r = routing.plan(max_buses=6, main_pair=True, speakers=spk[:4], sub_bus=5, sub_on_main=False, booth_bus=None)
    assert r["ok"] and r["summary"] == "4 speakers on AUX 1–4 · sub on AUX 5 · AUX 6, Main L/R spare"
    # Main L/R can't be speakers and the sub's feed at once
    r = routing.plan(max_buses=6, main_pair=True, speakers=spk[6:], sub_bus=None, sub_on_main=True, booth_bus=None)
    assert [p["code"] for p in r["problems"]] == ["main", "main"]
    assert r["fits"][0] == dict(r["fits"][0], speakers=2, sub="main", gives_up="")   # same setup, reassigned
    # a preset routing that leaves a bus without a jack
    r = routing.plan(max_buses=6, main_pair=True, speakers=spk[:2], sub_bus=None, sub_on_main=False,
                     booth_bus=None, aux=[("bus", 1)] + [("L", 1)] * 5)
    assert [p["code"] for p in r["problems"]] == ["unrouted"]


def test_configure_refuses_until_outputs_fit(tmp_path):
    import asyncio, types
    from entropymix.engine import Engine
    from entropymix import xair as X
    asyncio.set_event_loop(asyncio.new_event_loop())
    e = Engine({"source": [{"name": "A", "channels": [1, 2]}]}, tmp_path / "s.json")
    sent = []
    e.xair = types.SimpleNamespace(connected=True, send=lambda addr, *a: sent.append((addr, a)))
    e.apply_mixer_preset("octo_main")
    assert e.mixer_configured
    e.sub_bus, e.booth_bus = 5, 6                         # e.g. from a hand-edited layout
    sent.clear()
    assert not e.configure_mixer() and not sent
    assert e.routing_plan()["need"] == 10
    assert e.fit_outputs(6, "aux", True)
    assert [sp["name"] for sp in e.speakers] == ["S1", "S2", "S3", "S4", "S5", "S6"]
    assert sorted(e.speaker_buses + [e.sub_bus, e.booth_bus]) == [1, 2, 3, 4, 5, 6, X.MAIN_L, X.MAIN_R]
    assert e.sub_bus == 5 and e.booth_bus == 6 and e.routing_plan()["ok"]
    assert e.mixer_preset is None and e.aux_routing[5] == ("bus", 6)    # custom now, routing kept
    assert e.configure_mixer() and e.mixer_configured
    # sub on Main: Main L/R leave the speakers, a layout can't take them back
    assert e.fit_outputs(4, "main", False) and not e.main_mode and e.assign_lr
    assert e.routing_plan()["ok"] and e.routing_plan()["cap"] == 6
    e.apply_preset("octagon")
    assert len(e.speakers) == 6 and not e.main_mode and e.routing_plan()["ok"]
    e._save_layout()
    e2 = Engine({"source": [{"name": "A", "channels": [1, 2]}]}, tmp_path / "s.json")
    assert e2.aux_routing == e.aux_routing and e2.assign_lr and e2.routing_plan()["ok"]


def test_rotate_all_around_the_audience(tmp_path):
    import asyncio, math
    from entropymix.engine import Engine
    asyncio.set_event_loop(asyncio.new_event_loop())
    e = Engine({"source": [{"name": "A", "channels": [1, 2]}, {"name": "B", "channels": [3, 4]}]},
               tmp_path / "s.json")
    a, b = e.sources
    e.listen = {"x": 0.0, "y": -0.2}
    e.set_param(a.id, "x", 0.0); e.set_param(a.id, "y", 0.4)          # straight in front of the audience
    e.set_param(b.id, "everywhere", True)
    e.set_param(a.id, "path", [[0.0, 0.4], [0.3, 0.1]])
    e.rotate_all(90)                                                    # clockwise: front -> right
    assert abs(a.x - 0.6) < 1e-3 and abs(a.y + 0.2) < 1e-3
    assert abs(a.rotation - 90) < 1e-6 and abs(a.path[0][0] - 0.6) < 1e-3
    assert b.everywhere and b.x == 0.0                                  # Everywhere left alone
    e.rotate_all(-90)
    assert abs(a.x) < 1e-3 and abs(a.y - 0.4) < 1e-3 and abs(a.rotation) < 1e-6


def test_learned_hold_return_and_rotate_knob(tmp_path):
    import asyncio
    from entropymix.engine import Engine
    asyncio.set_event_loop(asyncio.new_event_loop())
    e = Engine({"source": [{"name": "A", "channels": [1, 2]}, {"name": "B", "channels": [3, 4]},
                           {"name": "C", "channels": [5, 6]}]}, tmp_path / "s.json")
    a, b, c = e.sources
    e.learn("hold_r"); assert e.controller_button(1, 0x0B)
    e.learn("return_r"); assert e.controller_button(1, 0x0C)
    e.learn("rotate"); assert e.controller_knob(6, 0x03, 0.5)
    assert e.controls == {"hold_r": [1, 0x0B], "return_r": [1, 0x0C], "rotate": [6, 0x03]}
    e.set_param(b.id, "motion", "drift")
    assert e.controller_button(1, 0x0B) and b.motion == "off"          # right side = deck 2 = B
    e.deck_source = lambda side: [a, c][side]                          # the DDJ switched the right side to deck 4
    e.set_param(c.id, "motion", "swing")
    assert e.controller_button(1, 0x0B) and c.motion == "off" and b.motion == "off"
    e.set_param(a.id, "x", 0.0); e.set_param(a.id, "y", 0.5)
    x0 = a.x
    e.controller_knob(6, 0x03, 0.5); e.controller_knob(6, 0x03, 0.625)  # an eighth of a turn = 45°
    assert a.x > x0 + 0.2
    e.controller_knob(6, 0x03, 0.0)                                     # a jump: ignored
    assert a.x > x0 + 0.2


def test_master_mute_reaches_a_sub_on_main(tmp_path):
    import asyncio, types
    from entropymix.engine import Engine
    from entropymix import xair as X
    asyncio.set_event_loop(asyncio.new_event_loop())
    e = Engine({"source": [{"name": "A", "channels": [1, 2]}]}, tmp_path / "s.json")
    sent = []
    e.xair = types.SimpleNamespace(connected=True, send=lambda addr, *a: sent.append((addr, a)))
    e.apply_mixer_preset("quad_main")                     # sub fed from Main L/R
    sent.clear(); e.set_master_mute(True); d = dict(sent)
    assert d["/lr/mix/on"] == (0,) and d["/bus/1/mix/on"] == (0,)
    e.set_master_mute(False); e.sub_trim = -3.0
    sent.clear(); e.set_master(-6.0); d = dict(sent)
    assert abs(X.fader_to_db(d["/lr/mix/fader"][0]) + 9.0) < 0.3 and d["/lr/mix/on"] == (1,)
    e.set_dj_inside(False); e._save_layout()
    assert Engine({"source": [{"name": "A", "channels": [1, 2]}]}, tmp_path / "s.json").dj_inside is False


def test_ab_compare_level_matched(tmp_path):
    import asyncio, types
    from entropymix.engine import Engine
    from entropymix import xair as X
    asyncio.set_event_loop(asyncio.new_event_loop())
    e = Engine({"source": [{"name": "A", "channels": [1, 2]}]}, tmp_path / "s.json")
    sent = []
    e.xair = types.SimpleNamespace(connected=True, send=lambda addr, *a: sent.append((addr, a)))
    e.apply_mixer_preset("quad_sub")
    # room EQ that mostly cuts: B is level-matched upwards while comparing
    e.compare_eq({"1": [[250, -6.0, 0.7], [3000, -3.0, 2.0]], "2": [[250, -6.0, 0.7]]})
    assert e.ab["side"] == "b" and e.ab["match"] > 0.5 and e.speakers[0]["room_eq"]
    sent.clear(); e.ab_side("a"); d = dict(sent)
    assert e.ab_trim == {} and not e.speakers[0].get("room_eq")
    assert abs(X.fader_to_db(d["/bus/1/mix/fader"][0]) - e.master) < 0.3
    e.ab_side("b"); g = dict(e.ab_trim)
    assert set(g) == {1, 2} and g[1] > g[2] > 0                         # each output its own match; 3 and 4 untouched
    sent.clear(); e._send_master(); d = dict(sent)
    assert abs(X.fader_to_db(d["/bus/1/mix/fader"][0]) - (e.master + g[1])) < 0.3
    e.ab_keep()                                           # the match goes into the trims: nothing jumps
    assert e.ab is None and e.ab_trim == {} and abs(e.speakers[0]["trim"] - g[1]) < 0.05
    assert e.speakers[2].get("trim", 0.0) == 0.0
    assert e.speakers[1]["room_eq"]
    # phase guard: Back to previous restores the hand settings exactly
    e.pan.update({"guard_focus": 1.7, "guard_speakers": 3, "guard_gap": 4.0, "guard_ev_rear": 2.0})
    e.compare_guard("medium")
    assert e.pan["guard_focus"] == 3.0 and e.ab["match"] == 0.0
    e.ab_back()
    assert e.ab is None and (e.pan["guard_focus"], e.pan["guard_speakers"], e.pan["guard_gap"]) == (1.7, 3, 4.0)


def test_backup_covers_every_address_entropymix_writes(tmp_path):
    """Restore must be able to put back everything entropymix ever changes on an XR18."""
    import time as _t
    from entropymix.mixerstate import backup_addresses
    e = _eng(tmp_path)
    e.xair.last_rx = _t.monotonic()
    sent = []
    e.xair.send = lambda a, *v, **k: sent.append((a, v))
    e.configure_mixer()
    e.resend_all()
    e.add_fx()
    for s in e.sources:
        for p in ("trim", "eq_low", "eq_mid", "eq_high", "filter", "fx1", "mute", "fader"):
            e.set_param(s.id, p, 0.5 if p != "mute" else True)
        e._send_spatial(s)
    e.set_usb(0, True)
    e._send_master()
    e._clear_foreign()
    known = set(backup_addresses(e.max_channels, e.max_buses, e.MAX_FX, e.profile["headamp"]))
    skip = ("/-stat/", "/xremote", "/meters", "/xinfo", "/-snap/")
    missing = {a for a, v in sent if v and not a.startswith(skip) and a not in known}
    assert not missing, sorted(missing)


def test_mixer_backup_restore_snapshot_and_channels_from_the_mixer(tmp_path):
    """Demo XR18: a backup keeps the mixer as it was, restore puts it back and keeps hands off,
    a snapshot brings named channels that become sources with the mixer's own names."""
    import asyncio
    from entropymix.engine import Engine

    async def run():
        e = Engine({"source": [{"name": "A", "channels": [1, 2]}]}, tmp_path / "s.json")
        x = e.xair
        x.select("demo")
        x.transport = object()                       # the demo answers in-process
        x.on_message = e._on_osc
        x.send("/xinfo")
        await asyncio.sleep(0.05)
        assert x.connected
        demo = x.demo
        x.send("/ch/09/config/name", "Talkback")
        x.send("/ch/09/mix/01/level", 0.6)
        await asyncio.sleep(0.05)
        bid = await e.mstate.backup("test")
        b = e.mstate.list()
        assert bid and b[0]["first"] and b[0]["n"] > 300
        x.send("/ch/09/config/name", "Changed")
        x.send("/ch/09/mix/01/level", 0.0)
        assert e.mstate.restore(bid)
        while x.progress():                          # paced: about a second for the whole mixer
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.05)
        assert demo.state["/ch/09/config/name"] == "Talkback" and abs(demo.state["/ch/09/mix/01/level"] - 0.6) < 1e-6
        assert e.mstate.hands_off and x.hold
        x.send("/ch/09/config/name", "Nope")         # hands off: entropymix sends nothing
        assert demo.state["/ch/09/config/name"] == "Talkback"
        e.mstate.take_over()
        assert not x.hold and not e.mstate.hands_off
        await e.mstate.read_mixer()
        assert [s["name"] for s in e.mstate.snaps] == ["Band", "DJ + mic"]
        await e.mstate.load_snapshot(1)
        assert len(e.mstate.list()) == 2              # a backup before the snapshot
        ch = {tuple(c["channels"]): c for c in e.mstate.chans}
        assert ch[(5, 6)]["name"] == "Keys" and ch[(1,)]["name"] == "Kick" and ch[(1,)]["pick"]
        assert not ch[(4,)]["pick"]
        e.inputs_from_mixer([c for c in e.mstate.chans if c["pick"]])
        await asyncio.sleep(0.2)
        names = [s.name for s in e.inputs()]
        assert names == ["Kick", "Snare", "Bass", "Keys", "Vox"] and all(s.from_mixer for s in e.inputs())
        assert demo.state["/ch/05/config/name"] == "Keys L"   # the mixer keeps its own names
        e.edit_source(0, name="Bd")                  # renamed here: entropymix names the channel again
        await asyncio.sleep(0.1)
        assert not e.sources[0].from_mixer and demo.state["/ch/01/config/name"] == "Bd"
        x.demo.stop()

    asyncio.run(run())


def test_meas_log_keeps_the_fix_trail(tmp_path):
    import asyncio
    from entropymix.engine import Engine
    asyncio.set_event_loop(asyncio.new_event_loop())
    cfg = {"source": [{"name": "A", "channels": [1, 2]}]}
    e = Engine(cfg, tmp_path / "s.json")
    e.add_meas_log({"kind": "fix", "text": "Apply trims", "check": "levels", "v": {"spread": 4.26, "bad": "x"}})
    e.add_meas_log({"kind": "levels", "text": "L 0 · R -0.5", "v": {"spread": 0.5}})
    e.add_meas_log({"kind": "fix", "text": "x", "check": "nonsense"})
    e.add_meas_log({"kind": "hack"})                     # unknown kinds are dropped
    e.add_meas_log("not a dict")
    log = e.meas_log
    assert [x["kind"] for x in log] == ["fix", "levels", "fix"]
    assert log[0]["v"] == {"spread": 4.26} and log[0]["check"] == "levels" and log[2]["check"] == ""
    assert "check" not in log[1] and isinstance(log[0]["t"], int)
    for i in range(50):
        e.add_meas_log({"kind": "walk", "v": {"mid": i}})
    assert len(e.meas_log) == Engine.MAX_LOG and e.meas_log[-1]["v"]["mid"] == 49
    e._save_layout()
    e2 = Engine(cfg, tmp_path / "s.json")
    assert len(e2.meas_log) == Engine.MAX_LOG and e2.export_setup()["layout"]["meas_log"][-1]["v"]["mid"] == 49
    e2.clear_meas_log()
    assert e2.meas_log == [] and e2.state()["meas_log"] == []


def test_trims_compared_before_they_are_kept(tmp_path):
    import asyncio, types
    from entropymix.engine import Engine
    asyncio.set_event_loop(asyncio.new_event_loop())
    e = Engine({"source": [{"name": "A", "channels": [1, 2]}]}, tmp_path / "s.json")
    e.xair = types.SimpleNamespace(connected=True, send=lambda addr, *a: None)
    b0, b1 = e.speakers[0]["bus"], e.speakers[1]["bus"]
    e.set_output_trim(b0, -1.0)
    e.compare_trims({b0: -4.0, b1: e.speakers[1].get("trim", 0.0), 999: 3})   # unchanged and unknown outputs drop out
    assert e.ab["kind"] == "trims" and e.ab_trim == {b0: -3.0}
    assert e.speakers[0]["trim"] == -1.0                 # B rides on top; the trim itself waits for Keep
    e.ab_side("a"); assert e.ab_trim == {}
    e.ab_back(); assert e.ab is None and e.speakers[0]["trim"] == -1.0
    e.compare_trims({b0: -4.0}); e.ab_keep()
    assert e.ab is None and e.ab_trim == {} and e.speakers[0]["trim"] == -4.0
    e.compare_trims({b0: -4.0}); assert e.ab is None   # nothing to change: no comparison


def test_measurement_history_and_restore_a_version(tmp_path):
    import asyncio, types
    from entropymix.engine import Engine
    asyncio.set_event_loop(asyncio.new_event_loop())
    e = Engine({"source": [{"name": "A", "channels": [1, 2]}]}, tmp_path / "s.json")
    e.xair = types.SimpleNamespace(connected=True, send=lambda addr, *a: None)
    b0 = e.speakers[0]["bus"]
    pt = {str(sp["bus"]): {"ms": 0, "db": 0, "pol": 1} for sp in e.speakers}
    e.add_measurement({"x": 0, "y": 0}, pt)
    e.add_measurement({"x": 0.01, "y": 0}, pt)                 # the same spot again: the old one goes to the history
    assert len(e.measured) == 1 and len(e.measured_old) == 1
    e.compare_trims({b0: -3.0})
    e.add_measurement({"x": 0.5, "y": 0}, pt)
    assert e.measured[-1]["ab"] == "b"                         # measured while B was on
    e.add_meas_log({"kind": "levels", "v": {"spread": 0.4}})
    assert e.meas_log[-1]["ab"] == "b"
    x0, y0, size0 = e.speakers[0]["x"], e.speakers[0]["y"], e.size_m
    e.add_meas_log({"kind": "fix", "text": "Kept the trims", "check": "levels"})
    e.ab_keep()
    e.add_meas_log({"kind": "fix", "text": "Fix the map", "check": "arrival"})
    e.move_speaker(0, 0.9, 0.9)
    e.set_area(40)
    assert e.speakers[0]["trim"] == -3.0
    fix_map = len(e.meas_log) - 1
    assert e.restore_version(fix_map)
    assert (e.speakers[0]["x"], e.speakers[0]["y"], e.size_m) == (x0, y0, size0) and e.speakers[0]["trim"] == -3.0
    assert e.meas_log[-1]["text"].startswith("Restored as before Fix the map")
    keep_trims = [i for i, x in enumerate(e.meas_log) if x.get("text") == "Kept the trims"][0]
    assert e.restore_version(keep_trims) and e.speakers[0].get("trim", 0.0) == 0.0
    assert not e.restore_version(99)
    e.compare_guard("strong")
    e.add_meas_log({"kind": "fix", "text": "Kept guard", "check": "walk"})
    assert e.meas_log[-1]["before"]["guard"] == e.ab["a"]      # side A is the before, not B
    for i in range(15):
        e.add_meas_log({"kind": "fix", "text": str(i)})
    assert sum(1 for x in e.meas_log if "before" in x) == Engine.MAX_VERSIONS


def test_spatial_test_goes_through_the_panning(tmp_path):
    import asyncio, types
    from entropymix.engine import Engine
    asyncio.set_event_loop(asyncio.new_event_loop())
    e = Engine({"source": [{"name": "A", "channels": [1, 2]}, {"name": "B", "channels": [3, 4]}]}, tmp_path / "s.json")
    e.xair = types.SimpleNamespace(connected=True, send=lambda addr, *a: None)
    a, b = e.sources[0], e.sources[1]
    a.xf_gain = 0.0                                          # crossfader away: the test still plays
    e.set_test(a.id, Engine.SPATIAL)
    assert e.test == {"source": a.id, "bus": -1}
    want = [{bus: g for bus, g in zip(e.speaker_buses, gains)} for gains in e.source_gains(a)]
    got = e._targets(a)
    for w, g in zip(want, got):
        assert all(abs(g[k] - v) < 1e-9 for k, v in w.items())
    assert all(v == 0.0 for row in e._targets(b) for v in row.values())
    e.set_test(None, None); assert e.test is None


def test_live_page_only_sends_what_the_server_handles(tmp_path):
    """Live v2 (/live) is a separate page: every message it sends must be one web.py handles."""
    import re
    from pathlib import Path
    from entropymix.engine import Engine
    from entropymix.web import WebUI, STATIC
    html = (STATIC / "live.html").read_text(encoding="utf-8")
    web_src = (Path(__file__).parent.parent / "entropymix" / "web.py").read_text(encoding="utf-8")
    sent = set(re.findall(r'send\(\{type:"(\w+)"', html))
    assert {"shot", "transition", "hold", "return", "scene_load", "master_mute", "tap"} <= sent
    for t in sent:
        assert f't == "{t}"' in web_src, t
    w = WebUI(Engine({}, tmp_path / "scenes.json"), cert_dir=tmp_path / "local")
    assert any(getattr(r.resource, "canonical", "") == "/live" for r in w.app.router.routes())


def test_the_play_page_only_sends_what_the_server_handles_and_the_show_lock_allows(tmp_path):
    import re
    from pathlib import Path
    from entropymix.engine import Engine
    from entropymix.web import STATIC
    js, html = (STATIC / "js" / "play.js").read_text(encoding="utf-8"), (STATIC / "play.html").read_text(encoding="utf-8")
    web_src = (Path(__file__).parent.parent / "entropymix" / "web.py").read_text(encoding="utf-8")
    sent = set(re.findall(r'\{type:"(\w+)"', js))
    assert {"grab", "move", "let_go", "shot", "hold", "return", "gesture_play", "one", "show"} <= sent
    e = Engine({}, tmp_path / "scenes.json")
    e.show = True
    for t in sent:
        assert f't == "{t}"' in web_src, t
        assert not e.show_refuses({"type": t}), t                    # Play is what the lock is for
    for i in re.findall(r'\$\("(\w+)"\)', js):                    # every part the script reaches for is on the page
        assert f'id="{i}"' in html or i == "keepg", i
    glyphs = set(re.findall(r"^\s+(\w+):\s*'", (STATIC / "js" / "glyphs.js").read_text(encoding="utf-8"), re.M))
    assert set(re.findall(r'#g-([a-z0-9]+)', html)) | {g for g in re.findall(r'"g-([a-z0-9]+)"', js)} <= glyphs


def test_play_page_and_gesture_glyphs(tmp_path):
    """v3: /play serves the Play view (and /live still works); every glyph a page asks for is drawn."""
    import re
    from entropymix.engine import Engine
    from entropymix.model import SHOTS
    from entropymix.web import WebUI, STATIC
    w = WebUI(Engine({}, tmp_path / "scenes.json"), cert_dir=tmp_path / "local")
    paths = {getattr(r.resource, "canonical", "") for r in w.app.router.routes()}
    assert {"/play", "/live"} <= paths and any(p.startswith("/js") for p in paths)
    glyphs = set(re.findall(r"^\s+(\w+):\s*'", (STATIC / "js" / "glyphs.js").read_text(encoding="utf-8"), re.M))
    assert set(SHOTS) <= glyphs and {"in", "out", "hold", "ret", "everywhere", "map", "more", "play"} <= glyphs
    idx = (STATIC / "index.html").read_text(encoding="utf-8")
    used = set(re.findall(r'"g-([a-z0-9]+)"', idx)) | set(re.findall(r'#g-([a-z0-9]+)', idx))
    assert used and used <= glyphs, used - glyphs
    play = (STATIC / "live.html").read_text(encoding="utf-8")
    assert '/js/glyphs.js' in play and '/js/glyphs.js' in idx
    assert set(re.findall(r'#g-([a-z0-9]+)', play)) <= glyphs


def test_fx_return_meters_come_from_the_return(tmp_path):
    """An FX return's VU reads its own return meter (fx N L/R in /meters/1), not -90."""
    import asyncio
    from entropymix.engine import Engine
    asyncio.set_event_loop(asyncio.new_event_loop())
    e = Engine({"source": [{"name": "A", "channels": [1, 2]}, {"name": "FX 2", "channels": [3]}]}, tmp_path / "s.json")
    e.sources[1].kind, e.sources[1].channels = "fx", [2]       # FX return in slot 2
    v = [-90.0] * 40
    v[0], v[1] = -20.0, -18.0                                  # deck A L / R
    v[X.XAIR_METER_RTN0 + 2], v[X.XAIR_METER_RTN0 + 3] = -30.0, -24.0   # fx2 return L / R
    v[X.XAIR_METER_RTN0] = -5.0                                # fx1: another slot, must not show
    e.meter_vals = v
    fx = next(i for i, s in enumerate(e.sources) if s.kind == "fx")
    src = e.meters_ui()["src"]
    assert src[0] == -18.0 and src[fx] == -24.0


def test_master_meters_split_mix_before_and_out_after_the_master(tmp_path):
    """Master section: Mix = loudest speaker bus before the master fader, Out = after it
    (master + trim). Main L/R meters after its fader, so the master is taken back out."""
    import asyncio
    from entropymix.engine import Engine
    asyncio.set_event_loop(asyncio.new_event_loop())
    e = Engine({"source": [{"name": "A", "channels": [1, 2]}]}, tmp_path / "s.json")
    e.speakers = [{"bus": 1, "trim": 0.0, "x": 0, "y": 1}, {"bus": 2, "trim": -3.0, "x": 0, "y": -1}]
    e.master, e.master_mute = -10.0, False
    v = [-90.0] * 40
    v[X.xair_meter_index(1)], v[X.xair_meter_index(2)] = -12.0, -20.0
    e.meter_vals = v
    m = e.meters_ui()
    assert m["pre"] == [-12.0, -20.0] and m["mix"] == -12.0
    assert m["out"] == -22.0                                 # -12 + master -10; bus 2: -20 - 10 - 3 = -33
    e.master_mute = True
    m = e.meters_ui()
    assert m["mix"] == -12.0 and m["out"] == -90.0           # the mix still shows while the master is muted
    e.master_mute = False
    e.speakers = [{"bus": X.MAIN_L, "x": -1, "y": 0}, {"bus": X.MAIN_R, "x": 1, "y": 0}]
    v[X.XAIR_METER_LR0], v[X.XAIR_METER_LR0 + 1] = -25.0, -30.0
    m = e.meters_ui()
    assert m["out"] == -25.0 and m["mix"] == -15.0


def test_orbit_direction_turns_round_without_a_jump():
    s = Source(id=0, name="t", channels=[1], motion="orbit", motion_size=0.6, motion_speed=0.25)
    s.tick(1.0)                                       # a quarter lap from the front: clockwise = to the right
    assert s.eff_x > 0.5 and abs(s.eff_y) < 0.05
    x0, y0 = s.eff_x, s.eff_y
    assert s.set("motion_dir", -1) and not s.set("motion_dir", -5)   # any negative = counter-clockwise, same value again = no change
    s.tick(0)
    assert abs(s.eff_x - x0) < 1e-6 and abs(s.eff_y - y0) < 1e-6   # turned round where it was
    for _ in range(50 * 8 + 50):                      # brakes, turns and goes back the way it came (4 s laps)
        s.tick(0.02)
    assert s.blend is None and abs(s.eff_x) < 1e-3 and s.eff_y > 0.5   # after 2 laps and a quarter: at the front
    assert s.to_scene()["motion_dir"] == -1 and "turn_off" in s.to_motion()
    assert not s.set("motion_dir", "x")


def test_orbit_direction_synced_and_in_scenes(tmp_path):
    import asyncio
    from entropymix.engine import Engine
    asyncio.set_event_loop(asyncio.new_event_loop())
    e = Engine({"source": [{"name": "A", "channels": [1]}]}, tmp_path / "s.json")
    s = e.sources[0]
    e.set_param(0, "motion", "orbit"); e.set_param(0, "sync", 4); e.set_param(0, "motion_dir", -1)
    for k in range(1, 50 * 20 + 1):                   # eased in; then on the beat clock
        s.tick(0.02, beats=k * 0.02 * 2)
    s.tick(0.02, beats=41.0)                          # a quarter lap counter-clockwise: to the left
    assert s.eff_x < -0.3
    e.save_scene("ccw"); e.set_param(0, "motion_dir", 1)
    e.load_scene("ccw", parts=["motion"])
    assert s.motion_dir == -1


def test_speaker_test_starts_quiet_and_never_passes_the_cap(tmp_path):
    """Hearing safety: a test starts quiet, every level is clamped under a hard cap (config can
    only lower it), and a test after a long pause starts quiet again."""
    from entropymix.engine import Engine
    from entropymix import xair as X
    e = Engine({"xr18": {"ip": "127.0.0.1"}, "source": [{"name": "A", "channels": [1, 2], "fader": 0}]},
               tmp_path / "scenes.json")
    sent = []
    e.xair.send = lambda addr, *a: sent.append((addr, a))
    e.test_sound.available = False
    s = e.sources[0]
    assert e.TEST_START_DB <= -30 and e.TEST_MAX_DB < -6
    e.set_test(0, e.speakers[0]["bus"])
    assert e.fader_db(s) == e.TEST_START_DB                     # not the source's own 0 dB fader
    for ask in (0.0, 10.0, -6.0, float("inf"), "x", None):      # nothing gets past the cap
        e.set_test_level(ask)
        assert e.fader_db(s) <= e.TEST_MAX_DB
    faders = [X.fader_to_db(a[0]) for addr, a in sent if addr == "/ch/01/mix/fader"]
    assert faders and max(faders) <= e.TEST_MAX_DB + 0.3
    e.set_test_level(float("nan")); assert e.test_db == e.TEST_MAX_DB
    e.set_test_level(-27); assert e.fader_db(s) == -27.0 and e.state()["test_level"]["db"] == -27.0
    # a short stop between steps of a run keeps the level; a long pause starts quiet again
    e.set_test(None, None); e.set_test(0, e.speakers[0]["bus"])
    assert e.test_db == -27.0
    e.set_test(None, None); e._test_off_t -= e.TEST_RESET_S + 1; e.set_test(0, e.speakers[0]["bus"])
    assert e.test_db == e.TEST_START_DB
    e.set_test(None, None)
    # config can lower the cap, never raise it
    lo = Engine({"xr18": {"ip": "127.0.0.1"}, "test": {"max_db": -20}, "source": [{"name": "A", "channels": [1]}]},
                tmp_path / "s2.json")
    hi = Engine({"xr18": {"ip": "127.0.0.1"}, "test": {"max_db": 6}, "source": [{"name": "A", "channels": [1]}]},
                tmp_path / "s3.json")
    lo.set_test_level(0); hi.set_test_level(0)
    assert lo.test_db == -20.0 and hi.test_db == Engine.TEST_MAX_DB


def test_guest_channels_routed_not_muted(tmp_path):
    """Channels another app (Invisible Wall) plays on, listed in local/guest-channels.json, are not
    closed as strays: each gets its USB return, 0 dB and a send only to its speaker's bus."""
    import asyncio, json, types
    from entropymix.engine import Engine
    asyncio.set_event_loop(asyncio.new_event_loop())
    (tmp_path / "local").mkdir()
    (tmp_path / "local" / "guest-channels.json").write_text(json.dumps({"invisible-wall": {"channels": {
        "9": {"bus": 1, "name": "IW FL"}, "10": {"bus": 2, "name": "IW FR"},
        "1": {"bus": 3, "name": "taken"}}}}))
    e = Engine({"source": [{"name": "A", "channels": [1, 2]}]}, tmp_path / "s.json")
    sent = []
    e.xair = types.SimpleNamespace(connected=True, send=lambda addr, *a: sent.append((addr, a)))
    e.apply_mixer_preset("quad_main")
    d = dict(sent)
    assert sorted(e.guests()) == [9, 10]                  # ch 1 is our own source's
    assert d["/ch/09/mix/on"] == (1,) and d["/ch/09/preamp/rtnsw"] == (1,)
    assert d["/ch/09/mix/01/level"] == (0.75,) and d["/ch/09/mix/02/level"] == (0.0,)
    assert d["/ch/10/mix/02/level"] == (0.75,) and d["/ch/09/mix/lr"] == (0,)
    assert d["/ch/11/mix/on"] == (0,)                     # other strays still closed


def _run(s, secs, clock, bps=2.0, dt=0.02):
    """Ticks like the engine's loop; returns the places (x, y, rotation) it went through."""
    out = []
    for _ in range(round(secs / dt)):
        clock[0] += dt * bps
        s.tick(dt, beats=clock[0])
        out.append((s.eff_x, s.eff_y, s.eff_rot))
    return out


def test_continuous_motion_never_jumps():
    """Starting, switching, changing and stopping a motion: no jump in place, angle or speed."""
    from entropymix.model import MOTIONS
    fig8 = [[0.5 * math.sin(k / 12 * 2 * math.pi), 0.35 * math.sin(k / 6 * 2 * math.pi)] for k in range(12)]
    dt = 0.02
    moves = [m for m in MOTIONS if m != "off"]
    for a in moves:
        for b in moves + ["off", "sync", "free", "size", "turn"]:
            for lap in (8, 32, 128):
                s = Source(id=0, name="t", channels=[1, 2], x=0.2, y=-0.15, rotation=20, path=fig8)
                s._seed = 3.0
                clock = [101.3]
                s.tick(0)
                track = [(s.eff_x, s.eff_y, s.eff_rot)] * 2
                s.set("motion", a); s.set("sync", lap); s.set("motion_size", 0.3)   # small enough to stay off the edge
                track += _run(s, 1.3, clock)                    # changed again while still easing in
                if b == "off":
                    s.freeze_motion(); s.set("motion", "off")
                elif b in moves:
                    s.set("motion", b)
                elif b == "sync":
                    s.set("sync", lap * 2)
                elif b == "free":
                    s.set("sync", 0); s.set("motion_speed", 0.1)
                elif b == "size":
                    s.set("motion_size", 0.5)
                else:
                    s.set("motion_dir", -1)
                track += _run(s, 8, clock)
                assert s.blend is None
                top = max(2.0, 2 * math.pi * 0.9 / (lap / 2) * 3)          # field units per s
                turn = max(200.0, 360 / (lap / 2) * 3)
                step = [((q[0] - p[0]) / dt, (q[1] - p[1]) / dt, ((q[2] - p[2] + 180) % 360 - 180) / dt)
                        for p, q in zip(track, track[1:])]
                assert max(math.hypot(v[0], v[1]) for v in step) < top, (a, b, lap)
                assert max(abs(v[2]) for v in step) < turn, (a, b, lap)
                if a != "path" and b != "path":                 # (a drawn path has corners of its own)
                    kick = max(math.hypot(w[0] - v[0], w[1] - v[1]) for v, w in zip(step, step[1:]))
                    assert kick < 0.2, (a, b, lap, kick)
                    assert max(abs(w[2] - v[2]) for v, w in zip(step, step[1:])) < 20, (a, b, lap)


def test_continuous_orbit_joins_its_ring_where_the_sound_is():
    s = Source(id=0, name="t", channels=[1], x=0.0, y=-0.5)     # at the back
    clock = [64.0]                                              # the lap clock itself is at the front
    s.tick(0)
    s.set("motion", "orbit"); s.set("sync", 64); s.set("motion_size", 0.7)
    s.tick(0)
    assert (s.eff_x, s.eff_y) == (0.0, -0.5)
    track = _run(s, 7, clock)
    assert max(y for _, y, _ in track) < 0                       # never cuts across the middle
    assert s.blend is None and abs(math.hypot(s.eff_x, s.eff_y) - 0.7) < 1e-6
    q = s.turn_off / (math.pi / 4)
    assert abs(q - round(q)) < 1e-6                              # still passes the front on a beat
    # a scene keeps the sources' order on the ring: no aiming
    t = Source(id=1, name="u", channels=[1], x=0.0, y=-0.5)
    t.tick(0); t.set("motion", "orbit", glide=True); t.set("sync", 64, glide=True)
    _run(t, 7, [64.0])
    assert t.turn_off == 0.0


def test_hold_brakes_softly_and_a_drag_wins():
    s = Source(id=0, name="t", channels=[1], motion="orbit", motion_size=0.8, sync=8)
    clock = [0.0]
    _run(s, 3, clock)
    x0, y0 = s.eff_x, s.eff_y
    s.freeze_motion(); s.set("motion", "off")
    track = _run(s, 1.2, clock)
    assert s.blend is None and (s.eff_x, s.eff_y) == (s.x, s.y)
    assert 0 < math.hypot(s.x - x0, s.y - y0) <= COAST_MAX + 1e-3
    assert max(math.hypot(x - x0, y - y0) for x, y, _ in track) <= COAST_MAX + 1e-3
    s.set("motion", "orbit"); _run(s, 3, clock)
    s.freeze_motion(); s.set("motion", "off"); s.tick(0.02)
    s.set("x", 0.1); s.set("y", 0.2); s.tick(0)                  # the finger has it: at once
    assert (s.eff_x, s.eff_y) == (0.1, 0.2)
    s.set("motion", "swing"); s.tick(0.02)
    assert math.hypot(s.eff_x - 0.1, s.eff_y - 0.2) < 0.005      # and no old speed left over


def test_hold_during_a_moment_on_a_moving_sound_does_not_jump(tmp_path):
    from entropymix.engine import Engine
    e = Engine({"source": [{"name": "A", "channels": [1]}]}, tmp_path / "s.json")
    s = e.sources[0]
    e.set_param(0, "x", 0.3); e.set_param(0, "motion", "swing"); e.set_param(0, "sync", 32)
    clock = [0.0]
    _run(s, 8, clock)
    assert e.shot(0, "arc", 16) is None
    for _ in range(100):
        s.advance_shot(0.02); _run(s, 0.02, clock)
    x0, y0 = s.eff_x, s.eff_y
    e.hold(0); s.tick(0.02)
    assert math.hypot(s.eff_x - x0, s.eff_y - y0) < 0.02
    _run(s, 1.5, clock)
    assert math.hypot(s.eff_x - x0, s.eff_y - y0) <= COAST_MAX + 0.01
