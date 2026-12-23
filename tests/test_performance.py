"""The performance itself: a sound in the hand, gestures, the bar, the show lock and a mixer that
comes back. What Hold, Return and letting go do is defined here once, for every page and controller."""
import json
import math
import time
import types

import pytest
from pythonosc.osc_message import OscMessage

from entropymix import gesture
from entropymix.engine import Engine
from entropymix.web import WebUI

DT = 1 / 30


class Wire:
    """In place of the network: keeps what would have gone to the mixer."""
    def __init__(self):
        self.out = []

    def sendto(self, dgram, addr):
        m = OscMessage(dgram)
        self.out.append((m.address, list(m.params)))

    def writes(self):
        return [(a, p) for a, p in self.out if p]


class Stage:
    """An engine whose clock is turned by hand, with a mixer on the wire."""
    def __init__(self, tmp_path, monkeypatch, n=4, fx=False):
        cfg = {"mixer": {"ip": "10.0.0.9"},
               "source": [{"name": f"Deck {i + 1}", "channels": [2 * i + 1, 2 * i + 2], "x": x, "y": y, "fader": 0.0}
                          for i, (x, y) in enumerate(((-.5, .5), (.5, .5), (-.5, -.5), (.5, -.5))[:n])]}
        self.e = e = Engine(cfg, tmp_path / "scenes.json")
        self.t = 1000.0
        clock = types.SimpleNamespace(monotonic=lambda: self.t, time=time.time)      # theirs only, not the whole program's
        monkeypatch.setattr("entropymix.engine.time", clock)
        monkeypatch.setattr("entropymix.xair.time", clock)
        self.wire = e.xair.transport = Wire()
        e.xair.meters = True
        e.mstate.has_backup = lambda: True
        self.answering = True
        self.e.xair.last_rx = self.t
        self.run(0.1)

    def run(self, secs):
        way = []
        for _ in range(max(1, round(secs / DT))):
            self.t += DT
            if self.answering:
                self.e.xair.last_rx = self.t
            self.e._tick(self.t, DT, None)
            way.append([(s.eff_x, s.eff_y) for s in self.e.sources])
        return way

    def at(self, i):
        s = self.e.sources[i]
        return s.eff_x, s.eff_y


@pytest.fixture
def stage(tmp_path, monkeypatch):
    return Stage(tmp_path, monkeypatch)


def steps(way, i):
    p = [w[i] for w in way]
    return max(math.dist(a, b) for a, b in zip(p, p[1:]))


def near(a, b, tol=0.02):
    return math.dist(a, b) < tol


def draw(st, i, secs=2.0, r=0.8, who="page"):
    """A hand takes sound i round the room, about a lap."""
    e, way = st.e, []
    a0 = math.atan2(*reversed(st.at(i)))
    assert e.grab(i, *st.at(i), who, st.t) is None
    for k in range(round(secs / DT)):
        a = a0 + 2 * math.pi * k * DT / secs
        e.grab_move(i, r * math.cos(a), r * math.sin(a), who, st.t)
        way += st.run(DT)
    return way


def test_the_first_playable_gesture(stage):
    """The brief's own trial: a lap on deck 2, its width changed on the way, Hold, the fader moved,
    Return. Everything else stays."""
    e, s = stage.e, stage.e.sources[1]
    others = [stage.at(i) for i in (0, 2, 3)]
    assert e.shot(1, "orbit", 16, 0.8) is None
    way = stage.run(3)
    e.set_param(1, "width", 0.9)                                      # used to end the gesture with a jump home
    assert s.shot and s.width == 0.9
    e.size_shot(1, 0.5)
    way += stage.run(1.5)
    assert steps(way, 1) < 0.05
    e.hold(1)
    held = stage.at(1)
    stage.run(1)
    assert near(stage.at(1), held, 1e-3) and s.shot is None           # stays, and won't come back by itself
    e.set_param(1, "fader", -7.0)
    e.set_param(1, "width", 0.5)
    e.return_home(1)
    way = stage.run(4)
    assert near(stage.at(1), (0.5, 0.5)) and steps(way, 1) < 0.12 and s.fader == -7.0
    stage.run(10)
    assert near(stage.at(1), (0.5, 0.5))                              # nothing old starts again
    assert [stage.at(i) for i in (0, 2, 3)] == others


def test_return_before_anything_and_twice(stage):
    e = stage.e
    e.return_home(0)
    stage.run(0.5)
    assert near(stage.at(0), (-.5, .5))
    e.shot(0, "arc", 16, 0.8)
    stage.run(2)
    e.return_home(0)
    stage.run(0.5)
    e.return_home(0)
    stage.run(4)
    assert near(stage.at(0), (-.5, .5))


def test_picked_up_and_let_go_home(stage):
    e, s = stage.e, stage.e.sources[0]
    way = draw(stage, 0)
    assert s.grab and s.to_ui()["grab"] is True and s.home and near((s.x, s.y), (-.5, .5))
    e.let_go(0, "home", "page")
    way += stage.run(3)
    assert near(stage.at(0), (-.5, .5), 1e-3) and s.shot is None and s.grab is None
    assert steps(way, 0) < 0.12 and s.fader == 0.0
    assert e.last_gesture and 1.5 < e.last_gesture["secs"] < 2.2


def test_let_go_stay_and_return(stage):
    e = stage.e
    e.grab(0, 0, 0, "p", stage.t)
    stage.run(1)
    e.let_go(0, "stay", "p")
    stage.run(2)
    assert near(stage.at(0), (0, 0))
    e.return_home(0)
    stage.run(4)
    assert near(stage.at(0), (-.5, .5))


def test_let_go_loop_goes_on_until_hold(stage):
    e, s = stage.e, stage.e.sources[0]
    way = draw(stage, 0, 2.0)
    e.let_go(0, "loop", "page")
    way += stage.run(9)
    assert s.shot and s.shot["loop"] and steps(way, 0) < 0.13
    far = max(math.dist(stage.at(0), w[0]) for w in stage.run(4))
    assert far > 0.8                                                  # still going round
    e.hold(0)
    p = stage.at(0)
    stage.run(3)
    assert near(stage.at(0), p, 1e-3)
    e.return_home(0)
    stage.run(4)
    assert near(stage.at(0), (-.5, .5))


def test_a_touch_is_not_a_gesture(stage):
    e = stage.e
    e.grab(0, *stage.at(0), "p", stage.t)
    stage.run(0.1)
    e.let_go(0, "loop", "p")
    stage.run(2)
    assert e.last_gesture is None and e.sources[0].shot is None and near(stage.at(0), (-.5, .5), 1e-3)


def test_a_moving_source_goes_back_to_its_motion(stage):
    e, s = stage.e, stage.e.sources[0]
    e.set_param(0, "motion_speed", 0.1); e.set_param(0, "motion", "orbit")
    stage.run(6)
    way = draw(stage, 0, 1.0)
    e.let_go(0, "home", "page")
    way += stage.run(4)
    assert s.motion == "orbit" and abs(math.hypot(*stage.at(0)) - s.motion_size) < 0.02 and steps(way, 0) < 0.25
    e.return_home(0)
    stage.run(5)
    assert s.motion == "off" and near(stage.at(0), (-.5, .5))
    e.set_param(0, "motion", "orbit")                                 # and "stay" under a hand ends the motion there
    stage.run(4)
    e.grab(0, 0.1, 0.1, "p", stage.t); stage.run(1); e.let_go(0, "stay", "p"); stage.run(3)
    assert s.motion == "off" and near(stage.at(0), (0.1, 0.1))


def test_only_the_hand_that_holds_moves_it_and_a_lost_page_lets_go(stage):
    e, s = stage.e, stage.e.sources[0]
    e.grab(0, 0, 0, "a", stage.t); stage.run(0.5)
    e.grab_move(0, 0.9, 0, "b", stage.t); e.let_go(0, "stay", "b")
    stage.run(0.5)
    assert s.grab and near(stage.at(0), (0, 0))
    e.grab(0, 0.3, 0.3, "b", stage.t)                                 # the other page takes it over
    e.grab_move(0, -0.9, 0, "a", stage.t)
    stage.run(0.5)
    assert near(stage.at(0), (0.3, 0.3))
    e.drop_hands("a")
    assert s.grab
    e.drop_hands("b")
    stage.run(3)
    assert s.grab is None and near(stage.at(0), (-.5, .5), 1e-3)
    e.grab_move(0, 0.9, 0, "b", stage.t); stage.run(1)                # a late message moves nothing
    assert near(stage.at(0), (-.5, .5), 1e-3)


def test_hold_and_return_from_elsewhere_win_over_a_hand(stage):
    e = stage.e
    e.grab(0, 0.2, -0.3, "p", stage.t); stage.run(1)
    e.hold(0)
    e.grab_move(0, 0.9, 0.0, "p", stage.t); stage.run(1)
    assert near(stage.at(0), (0.2, -0.3))
    e.grab(0, 0.4, 0, "p", stage.t); stage.run(0.5)
    e.return_home(0)
    stage.run(4)
    assert near(stage.at(0), (-.5, .5))


def test_a_hand_that_is_nowhere_moves_nothing(stage):
    e, nan = stage.e, float("nan")
    assert e.grab(0, nan, 0, "p", stage.t) == "no_place"
    e.grab(0, 0, 0, "p", stage.t); stage.run(0.5)
    e.grab_move(0, nan, 0.4, "p", stage.t); stage.run(0.5)
    assert near(stage.at(0), (0, 0))


def test_a_new_gesture_while_it_glides_home(stage):
    e = stage.e
    way = draw(stage, 0, 1.0)
    e.let_go(0, "home", "page")
    way += stage.run(0.3)
    assert e.shot(0, "arc", 8, 0.8) is None
    way += stage.run(8)
    assert steps(way, 0) < 0.25 and near(stage.at(0), (-.5, .5), 1e-3)


def test_another_gesture_takes_over_from_a_running_one(stage):
    e = stage.e
    e.shot(0, "orbit", 8, 0.8)
    way = stage.run(1.5)
    assert e.shot(0, "sweep", 8, 0.8) == "running"
    assert e.shot(0, "sweep", 8, 0.8, instead=True) is None and e.sources[0].shot["kind"] == "sweep"
    way += stage.run(1)
    e.set_deck_tempo([120] * 4, [True] * 4); e.set_one()
    assert e.shot(0, "arc", 8, 0.8, on_bar=True, instead=True) is None
    way += stage.run(1)
    assert e.sources[0].shot["kind"] == "sweep"                       # goes on until the bar
    way += stage.run(1.2)
    assert e.sources[0].shot["kind"] == "arc"
    way += stage.run(6)
    assert steps(way, 0) < 0.12 and near(stage.at(0), (-.5, .5), 1e-3)
    e.shot(0, "bloom", 8, 0.8)
    assert e.shot(0, "arc", 8, 0.8, instead=True) == "running"        # it is let finish


def test_everywhere_is_pulled_out_and_goes_back(stage):
    e, s = stage.e, stage.e.sources[0]
    e.set_param(0, "everywhere", True, glide=True); stage.run(4)
    e.grab(0, 0.5, 0, "p", stage.t); stage.run(4)
    assert not s.everywhere and s.ev == 0
    e.let_go(0, "home", "p"); stage.run(4)
    assert s.everywhere and s.ev == 1
    e.hold(0)


def test_gestures_are_kept_saved_and_played_on_another_sound(stage, tmp_path):
    e = stage.e
    draw(stage, 0, 2.0)
    e.let_go(0, "home", "page"); stage.run(3)
    e.keep_gesture("Round")
    assert e.last_gesture is None and e.gestures[0]["name"] == "Round"
    e._maybe_save_live()
    raw = json.loads((tmp_path / "live.json").read_text())
    assert raw["gestures"][0]["pts"] == e.gestures[0]["pts"]
    raw["gestures"] += [{"pts": "no"}, {"pts": [[0, float("nan")], [1, 1]], "secs": 1}, 7]
    (tmp_path / "live.json").write_text(json.dumps(raw))
    e2 = Engine({"mixer": {"ip": "10.0.0.9"}}, tmp_path / "scenes.json")
    assert len(e2.gestures) == 1
    assert e.play_gesture(3, 0) is None
    way = stage.run(1.2)
    assert max(math.dist(w[3], (.5, -.5)) for w in way) > 0.6
    way += stage.run(2)
    assert steps(way, 3) < 0.15 and near(stage.at(3), (.5, -.5), 1e-3) and e.sources[3].shot is None
    assert e.play_gesture(3, 5) == "no_gesture"
    e.remove_gesture(0)
    assert e.gestures == []


# ---------------------------------------------------------------- the bar
def test_the_bar_is_never_guessed(stage):
    e = stage.e
    e.set_deck_tempo([120, 120, 120, 90], [True] * 4)
    assert e.bar_beat(e.sources[0]) is None and e.shot(0, "orbit", 16, 0.8, on_bar=True) == "no_bar"
    stage.run(0.7)
    e.set_one()
    stage.run(0.5)                                                    # one beat at 120
    assert abs(e.bar_beat(e.sources[0]) - 1.0) < 0.05
    assert e.bar_beat(e.sources[3]) is None                           # another tempo: its bars are elsewhere
    assert e.shot(0, "orbit", 16, 0.8, on_bar=True) is None
    assert e.sources[0].shot is None and e.source_ui(e.sources[0])["wait"]["kind"] == "orbit"
    stage.run(1.4)
    assert e.sources[0].shot is None
    stage.run(0.2)
    assert e.sources[0].shot and not e.waiting


@pytest.mark.parametrize("off", ["hold", "return", "grab", "drag", "out", "scene"])
def test_what_waits_for_the_bar_is_called_off(stage, off):
    e = stage.e
    e.save_scene("a")
    e.set_deck_tempo([120] * 4, [True] * 4)
    e.set_one(); stage.run(0.3)
    assert e.shot(0, "orbit", 16, 0.8, on_bar=True) is None
    {"hold": lambda: e.hold(0), "return": lambda: e.return_home(0), "grab": lambda: e.grab(0, 0, 0, "p", stage.t),
     "drag": lambda: e.set_param(0, "x", 0.1), "out": lambda: e.transition(0, "out"), "scene": lambda: e.load_scene("a")}[off]()
    stage.run(3)
    assert not e.waiting and e.sources[0].shot is None


@pytest.mark.parametrize("change", ["stop", "track", "source"])
def test_the_one_is_forgotten_when_it_may_be_wrong(stage, change):
    e = stage.e
    e.set_deck_tempo([120] * 4, [True] * 4)
    e.set_one(); stage.run(0.3)
    e.set_deck_tempo([121] * 4, [True] * 4); stage.run(0.1)           # the pitch fader: still the same track
    assert e.bar_beat(e.sources[0]) is not None
    e.shot(0, "orbit", 16, 0.8, on_bar=True)
    {"stop": lambda: e.set_deck_tempo([121] * 4, [False] + [True] * 3), "track": lambda: e.set_deck_tempo([140] * 4, [True] * 4),
     "source": lambda: e.set_deck_tempo([None] * 4, [])}[change]()
    stage.run(3)
    assert e.bar_beat(e.sources[0]) is None and e.sources[0].shot is None and not e.waiting


def test_tap_puts_the_sources_on_the_beat(stage):
    e = stage.e
    stage.run(0.37)
    t = stage.t
    for k in range(5):
        e.tap_tempo(now=t + k * 0.5)
    assert e.bpm == 120 and abs(e._src_beats[0] % 1.0) < 1e-6         # this clock used to stay off the beat


def test_a_preset_eases_in_on_its_own_decks_clock(stage):
    e = stage.e
    e.set_deck_tempo([120, 126, 120, 120], [True] * 4)
    stage.run(200)                                                    # the two clocks are ten bars apart by now
    e.go(8, lambda: e.set_param(1, "motion", "orbit"), {1})
    way = stage.run(6)
    assert e.sources[1].ease is None and steps(way, 1) < 0.1 and max(math.dist(w[1], (.5, .5)) for w in way) > 0.3


# ---------------------------------------------------------------- the show lock
def test_the_show_lock_refuses_everything_but_the_performance(stage, monkeypatch):
    e = stage.e
    ui = WebUI.__new__(WebUI)
    ui.engine = e
    before = json.dumps(e._layout_data(), sort_keys=True)
    ui.handle({"type": "show", "on": True})
    assert e.show and e.state()["show"]
    e.xair.sent_count, stage.wire.out = 0, []
    import inspect
    import re
    every = set(re.findall(r't == "(\w+)"', inspect.getsource(WebUI.handle)))
    assert len(every) > 60 and e.SHOW_OK <= every
    for t in sorted(every - e.SHOW_OK):
        ui.handle({"type": t, "idx": 0, "value": 1, "name": "quad_main", "ip": "demo", "bus": 1, "db": -20, "source": 0,
                   "x": 0.1, "y": 0.1, "param": "blur", "data": {}, "eq": {}, "trims": {}, "id": "x"})
    ui.handle({"type": "set", "source": 0, "param": "trim", "value": 12})
    ui.handle({"type": "go", "msgs": [{"type": "set", "source": 0, "param": "name", "value": "x"}]})
    assert stage.wire.writes() == [] and json.dumps(e._layout_data(), sort_keys=True) == before
    assert e.test is None and e.sources[0].trim == 0 and e.sources[0].name == "Deck 1"
    ui.handle({"type": "shot", "source": 0, "kind": "arc"})
    ui.handle({"type": "set", "source": 0, "param": "fader", "value": -5})
    assert e.sources[0].shot and e.sources[0].fader == -5
    ui.handle({"type": "show", "on": False})
    ui.handle({"type": "speaker_move", "idx": 0, "x": 0.1, "y": 0.1})
    assert e.speakers[0]["x"] == 0.1


def test_the_lock_ends_a_test_and_survives_a_restart(stage, tmp_path):
    e = stage.e
    e.set_test(0, 1)
    assert e.test
    e.set_show(True)
    assert e.test is None
    e._maybe_save_live()
    assert Engine({"mixer": {"ip": "10.0.0.9"}}, tmp_path / "scenes.json").show


def test_a_scene_never_moves_a_fader_during_a_show(stage):
    e = stage.e
    e.save_scene("loud")
    e.set_param(0, "fader", -30)
    e.set_show(True)
    e.load_scene("loud", include_levels=True)
    assert e.sources[0].fader == -30


def reconnect(st, cut_s):
    st.answering = False
    st.run(cut_s)
    st.answering = True
    st.wire.out = []
    way = st.run(0.2)
    return st.wire.writes(), way


def test_a_mixer_that_comes_back_in_a_show_gets_only_our_places(stage):
    e = stage.e
    e.mixer_configured = True
    e.set_param(0, "motion_speed", 0.1); e.set_param(0, "motion", "orbit")
    stage.run(5)
    full, _ = reconnect(stage, 20)
    assert any(a.startswith("/ch/16/") for a, _ in full)              # not in a show: the whole setup, as before
    e.set_show(True)
    stage.run(3)
    was = stage.at(0)
    few, way = reconnect(stage, 13.6)
    mine = tuple(f"/ch/{c:02d}/mix/" for s in e.sources for c in s.channels)
    outs = {f"/bus/{b}/mix/{k}" for b in range(1, 7) for k in ("fader", "on")}
    for a, _ in few:
        assert (a.startswith(mine) and a.endswith("/level")) or a in outs or a.startswith("/lr/mix/"), a
    assert len(few) < len(full) / 2
    assert near(way[0][0], was, 0.25) and steps(way, 0) < 0.05        # from where it was last heard, half a second at most


def test_other_apps_channels_are_left_alone_during_a_show(stage, tmp_path):
    e = stage.e
    e.mixer_configured = True
    e.set_show(True)
    (tmp_path / "local").mkdir(exist_ok=True)
    e.guests_path.write_text(json.dumps({"invisible-wall": {"channels": {"9": {"bus": 1, "name": "IW"}}}}))
    stage.wire.out = []
    stage.run(5)
    assert not [a for a, _ in stage.wire.writes() if a.startswith("/ch/09")]
    e.set_show(False)
    stage.run(5)
    assert [a for a, _ in stage.wire.writes() if a.startswith("/ch/09")]


def test_after_return_no_old_place_goes_out(stage):
    """Four moving stereo sounds and a full queue: once Return has landed, the last value sent to
    every send is the one that belongs to home."""
    e = stage.e
    stage.run(1)
    home = {a: p for a, p in stage.wire.writes() if a.endswith("/level")}
    for i in range(4):
        e.set_param(i, "motion_speed", 0.15); e.set_param(i, "motion", "orbit")
    stage.run(6)
    e.return_home(None)
    stage.run(8)
    last = {a: p for a, p in stage.wire.writes() if a.endswith("/level")}
    assert set(home) <= set(last)
    assert all(abs(last[a][0] - home[a][0]) < 0.003 for a in home)


def test_the_loop_survives_a_bad_step(stage, monkeypatch):
    import asyncio
    e, n = stage.e, []
    real = e._tick

    def bad(*a):
        n.append(1)
        if len(n) == 2:
            raise ValueError("a bad step")
        return real(*a)
    monkeypatch.setattr(e, "_tick", bad)
    monkeypatch.setattr("entropymix.engine.TICK_HZ", 1000)

    async def go():
        t = asyncio.create_task(e._loop())
        await asyncio.sleep(0.2)
        assert not t.done()
        t.cancel()
    asyncio.run(go())
    assert len(n) > 5


def test_a_controller_button_plays_the_same_gesture(stage):
    e = stage.e
    e.learn("go_l"); e.controller_button(3, 40)
    e.controller_button(3, 40)
    s = e.sources[0]
    assert s.shot["kind"] == e.favs[0]["kind"]
    stage.run(1)
    e.learn("return_l"); e.controller_button(3, 41); e.controller_button(3, 41)
    stage.run(5)
    assert s.shot is None and near(stage.at(0), (-.5, .5))


def test_gesture_shapes():
    ring = [(k * 0.05, 0.6 * math.cos(k / 6), 0.6 * math.sin(k / 6)) for k in range(30)]
    g = gesture.clean([(0.0, *ring[0][1:])] + [(t + 1.0, x, y) for t, x, y in ring])
    assert g["secs"] < 1.7                                            # the wait before it is not part of it
    c = gesture.closed(g)
    way = [gesture.at(c["pts"], k / 400, True) for k in range(401)]
    assert max(math.dist(a, b) for a, b in zip(way, way[1:])) < 0.03 and near(way[0], way[-1], 1e-6)
    assert [gesture.to_beats(s, 120) for s in (0.4, 1.1, 2.2, 7.6)] == [1, 2, 4, 16]
    assert gesture.load({"pts": [[5, 5], [0, 0]], "secs": 1})["pts"][0] != [5, 5]
