import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from entropymix import speakermodels as SM
from entropymix import xair as X


def _eng(tmp_path):
    import asyncio
    from entropymix.engine import Engine
    asyncio.set_event_loop(asyncio.new_event_loop())
    return Engine({"source": [{"name": "A", "channels": [1, 2], "fader": 0}]}, tmp_path / "s.json")


def test_builtin_everse_is_clean():
    m = SM.clean(SM.BUILTIN["ev-everse-12"])
    assert m["beam"] == 100 and m["hpf_sub"] == 100 and m["kind"] == "top"
    for k, v in SM.BUILTIN.items():
        assert SM.clean(v)["name"] == v["name"], k


def test_clean_limits_and_rejects():
    with pytest.raises(ValueError):
        SM.clean({"name": ""})
    m = SM.clean({"name": "x" * 50, "beam": 400, "hpf": 5, "lpf": 9999, "eq": [["peq", 250, -40, 1],
                  ["bogus", 1, 1, 1], [X.EQ_HSHV, 8000, 2, 0.7]] * 3, "latency_ms": "3.14159"})
    assert len(m["name"]) == 28 and m["beam"] == 180 and m["hpf"] == 0 and m["lpf"] == 400
    assert m["eq"][0] == ["peq", 250.0, -15.0, 1.0] and m["eq"][1][0] == "hshv" and len(m["eq"]) <= SM.MAX_EQ
    assert m["latency_ms"] == 3.14


def test_export_import_roundtrip():
    m = SM.clean({"name": "Box", "beam": 80, "fr": [0.0] * len(SM.FR_HZ), "polar": [[90, -6], [0, 0]],
                  "eq": [["peq", 250, -2, 1]]})
    text = json.dumps(SM.export(m))
    (back,) = SM.parse_import(text, "box.json")
    assert back["beam"] == 80 and back["polar"] == [[0, 0.0], [90, -6.0]] and back["eq"] == m["eq"]
    assert back["fr"] == m["fr"] and back["source"] == "imported"
    with pytest.raises(ValueError):
        SM.parse_import('{"format": "something-else", "name": "x"}')


def test_csv_response_import():
    # REW-style export: comments, then "Hz, dB" – a box rolling off below 120 Hz
    lines = ["* Measurement data", "* Freq(Hz), SPL(dB)"]
    f = 20.0
    while f < 20000:
        lines.append(f"{f:.2f}, {90 - (max(0.0, 12 * (1 - f / 120)) * 3 if f < 120 else 0):.2f}")
        f *= 1.05
    (m,) = SM.parse_import("\n".join(lines), "My Box.txt")
    assert m["name"] == "My Box" and len(m["fr"]) == len(SM.FR_HZ)
    assert abs(m["fr"][10]) < 0.5            # 1 kHz ≈ the mid level
    assert m["fr"][0] < -1                   # 100 Hz down
    # decimal commas with semicolons (a spreadsheet export)
    (m2,) = SM.parse_import("100;-6,5\n1000;0\n5000;0,5\n10000;-1", "x.csv")
    assert m2["fr"][0] < -5
    with pytest.raises(ValueError):
        SM.parse_import("hello", "x.txt")


def test_toml_models_import():
    ms = SM.parse_import('[models.main_top]\nhpf = 45\nhpf_sub = 90\neq = [["peq", 250, -2.0, 1.0]]\n')
    assert ms[0]["name"] == "main_top" and ms[0]["hpf_sub"] == 90 and ms[0]["eq"][0][0] == "peq"


def test_beam_fit():
    # a 100° box in the map's own model: flat to 50°, then down towards −12 dB behind
    assert SM.beam_fit([[0, 0], [30, 0], [60, -1.0], [90, -4.0], [135, -8], [180, -12]])["beam"] in range(90, 115)
    omni = SM.beam_fit([[0, 0], [90, -0.5], [180, 0.3]])
    assert omni["beam"] == 0 and omni["cov6"] is None
    narrow = SM.beam_fit([[0, 0], [30, -2], [60, -7], [90, -9], [180, -12]])
    assert narrow["beam"] <= 70 and 70 <= narrow["cov6"] <= 120


def test_library_saves_own_and_keeps_builtin(tmp_path):
    lib = SM.Library(tmp_path / "local" / "speaker_models.json")
    mid = lib.save(dict(SM.BUILTIN["ev-everse-12"], beam=90), "ev-everse-12")
    assert mid != "ev-everse-12" and lib.get("ev-everse-12")["beam"] == 100 and lib.get(mid)["beam"] == 90
    lib2 = SM.Library(tmp_path / "local" / "speaker_models.json", {"main_top": {"hpf": 45}})
    allm = lib2.all()
    assert allm[mid]["origin"] == "own" and allm["main-top"]["origin"] == "toml" and allm["generic-sub"]["origin"] == "builtin"
    assert lib2.delete(mid) and not lib2.delete("ev-everse-12")


def test_speaker_model_sets_beam_and_hpf_with_sub(tmp_path):
    e = _eng(tmp_path)
    e.sub_bus = 5
    e.set_speaker_model(0, "ev-everse-12")
    sp = e.speakers[0]
    assert sp["model"] == "ev-everse-12" and sp["beam"] == 100 and sp["hpf"] == 100.0 and "eq" not in sp
    e.sub_bus, e.assign_lr = None, False          # no sub: the Everse runs full range
    e._refresh_models()
    assert "hpf" not in sp
    e.set_speaker_model(0, "")
    assert "model" not in sp and sp["beam"] == 100
    e.set_speaker_model(0, "no-such-model")
    assert "model" not in sp


def test_sub_model_sends_lowpass(tmp_path):
    e = _eng(tmp_path)
    e.sub_bus, e.mixer_configured = 5, True
    sent = []
    e.xair.send = lambda a, *v: sent.append((a, v))
    e.set_sub_model("generic-sub")
    assert ("/bus/5/eq/1/type", (X.EQ_LCUT,)) in sent and ("/bus/5/eq/2/type", (X.EQ_HCUT,)) in sent
    assert e._layout_data()["sub_model"] == "generic-sub"


def test_model_save_updates_speakers_using_it(tmp_path):
    e = _eng(tmp_path)
    mid = e.model_save({"name": "Fill", "hpf": 90, "hpf_sub": 120, "eq": [["peq", 250, -3, 1]]})
    e.sub_bus = None; e.assign_lr = False
    e.set_speaker_model(1, mid)
    assert e.speakers[1]["hpf"] == 90.0 and e.speakers[1]["eq"][0][0] == X.EQ_PEQ
    e.model_save({"name": "Fill", "hpf": 110, "eq": []}, mid)
    assert e.speakers[1]["hpf"] == 110.0 and "eq" not in e.speakers[1]
    e.model_delete(mid)
    assert e.model_msg["ok"] is False and e.models.get(mid)   # still in use
    assert (tmp_path / "local" / "speaker_models.json").exists()


def test_model_import_message(tmp_path):
    e = _eng(tmp_path)
    ids = e.model_import("100, -8\n1000, 0\n10000, -2\n", "Everse 1m.csv")
    assert ids and e.models.get(ids[0])["name"] == "Everse 1m" and e.model_msg["ok"]
    assert e.model_import("nothing here", "x.txt") == [] and not e.model_msg["ok"]


def test_turn_test(tmp_path):
    e = _eng(tmp_path)
    a, b = e.speakers[0]["bus"], e.speakers[1]["bus"]
    e.turn_start(a, b, dist_a=2.0, dist_b=3.0, model="ev-everse-12")
    n = len(e.measured)
    # A − B per angle: flat to 45°, then falling; A's electronics 1.2 ms later than B's
    rel = {0: 0, 30: 0, 60: -1.5, 90: -4.5, 135: -8, 180: -12}
    path = (2.0 - 3.0) / 343 * 1000
    fr = [0.0] * len(SM.FR_HZ)
    for ang in SM.TURN_ANGLES:
        assert e.turn["angle"] == ang
        e.add_measurement({"x": 0, "y": 0}, {str(a): {"ms": 1.2 + path + 5, "db": -3 + rel[ang], "fr": fr},
                                             str(b): {"ms": 5, "db": -3}})
    assert len(e.measured) == n                    # not a point on the field
    r = e.state()["turn"]["result"]
    assert [p[0] for p in r["polar"]] == list(SM.TURN_ANGLES) and abs(r["latency_ms"] - 1.2) < 0.02
    assert 80 <= r["beam"] <= 115
    mid = e.turn_save("ev-everse-12")
    m = e.models.get(mid)
    assert mid != "ev-everse-12" and m["source"] == "measured" and m["name"] == "EV Everse 12 (measured)"
    assert m["latency_ms"] == pytest.approx(1.2, abs=0.02) and m["fr"] == fr and len(m["polar"]) == 6
    # a run without speaker B is refused, not saved
    e.add_measurement({"x": 0, "y": 0}, {str(a): {"ms": 0, "db": 0}})
    assert e.turn["err"]
    e.turn_stop()
    assert e.turn is None


def test_paste_from_a_chat():
    reply = ('Here is the model:\n```json\n{"format": "entropymix-speaker", "version": 1, "name": "QSC K8.2", '
             '"kind": "top", "beam": 105, "hpf_sub": 100, "eq": [["PEQ", 200, -1.5, 1.0]], '
             '"fr": [[100, -3], [1000, 0], [10000, -1]], "latency_ms": null}\n```\nHope it helps.')
    (m,) = SM.parse_import(reply)
    assert m["name"] == "QSC K8.2" and m["beam"] == 105 and m["eq"][0][0] == "peq" and len(m["fr"]) == 21
    (m2,) = SM.parse_import('Sure: {"name": "Box", "beam": 90} – done')
    assert m2["name"] == "Box"


def test_turn_save_twice_updates_the_same_copy(tmp_path):
    e = _eng(tmp_path)
    a, b = e.speakers[0]["bus"], e.speakers[1]["bus"]
    ids = []
    for _ in range(2):
        e.turn_start(a, b)
        e.add_measurement({"x": 0, "y": 0}, {str(a): {"ms": 1, "db": 0}, str(b): {"ms": 0, "db": 0}})
        ids.append(e.turn_save("ev-everse-12"))
    assert ids[0] == ids[1] and len(e.models.own) == 1


def test_everse_12_and_old_everse_8_id(tmp_path):
    m = SM.BUILTIN["ev-everse-12"]
    assert (m["lo_hz"], m["max_spl"], m["beam"], m["beam_v"]) == (55, 126, 100, 60)
    assert "ev-everse-8" not in SM.BUILTIN
    lib = SM.Library(tmp_path / "m.json")
    assert lib.get("ev-everse-8")["name"] == "EV Everse 12"     # old id still finds the model


def test_beam_any_width(tmp_path):
    e = _eng(tmp_path)
    e.edit_speaker(0, beam=75)
    assert e.speakers[0]["beam"] == 75


def test_area_width_and_length(tmp_path):
    e = _eng(tmp_path)
    assert e.area_wl() == [e.size_m, e.size_m]
    e.set_area_wl(13.5, 7.2)
    assert e.area_wl() == [13.5, 7.2] and e.size_m == 13.5
    e.set_area(27)                               # Fix the map scales the field: the area keeps its shape
    assert e.area_wl() == [27.0, 14.4] and e.size_m == 27
    assert e._snapshot()["area"] == [27.0, 14.4]
