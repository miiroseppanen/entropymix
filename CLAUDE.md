# EntropyMix – notes for Claude Code

DIY spatial mixer: a Python server places sources (stereo/mono channels) in a round field
and drives a digital mixer's bus sends over OSC (or WebSocket for Soundcraft Ui).
Controlled from a browser UI (phone / tablet / desktop, PWA) and an X-Touch.
Runs on a Mac or a Raspberry Pi. Main target: Behringer XR18; also X32, WING, Soundcraft Ui24R/16/12.

## Working with the owner
- Reply in **Finnish**. UI text, README, comments and commit messages are in **English**.
- The owner pushes to GitHub himself; commit, but don't push unless asked.
- Mostly outdoor gigs (little room reverb). Rig: 4 speakers F/R/B/L on buses 1–4 + sub,
  XR18 on the network. See `layout.json`, `config.toml`.
- Product and UX principles are at the top of `ROADMAP.md`; check new features against them.
- Anything only tested in the demo / simulation gets a row in `TESTING.md` (hardware test log).
- Keep UI changes small and reversible; tag before big visual changes (e.g. `pre-viz2`).

## Run
```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt   # once
python -m entropymix                     # web UI at http://localhost:8080
python -m pytest -q                      # unit tests (all must pass)
```
Without hardware: set `ip = "127.0.0.1"` in `config.toml`, run `python tools/fake_xr18.py`
(also `fake_wing.py`, `fake_ui.py`), then start the app. Put `ip` back to `"auto"` afterwards.
UI checks are done with Playwright screenshots against the fake mixer.

## Layout
- `entropymix/engine.py` – state, panning, glide/motion loop, mixer config/verify/repair, scenes, live.json
- `entropymix/model.py` – `Source` (params, `points()`, `to_ui`, `to_motion`)
- `entropymix/spatial.py` – DBAP / VBAP gains, everywhere modes
- `entropymix/xair.py` – OSC client, mixer PROFILES, paced send (token bucket), meters, discovery
- `entropymix/drivers.py` – WING and Soundcraft Ui translate the canonical X Air messages
- `entropymix/web.py` – aiohttp server + websocket (state, light `motion` msgs, meters 10 Hz, tx 5 Hz), PIN
- `entropymix/localaudio.py` – no mixer: this computer plays the sound (gain matrix from the canonical OSC, audio process, BlackHole input, built-in loops)
- `entropymix/ddj.py` – Pioneer DDJ-SB (faders, crossfader, deck 1↔3 / 2↔4 with pickup) next to Mixxx
- `entropymix/static/index.html` – the whole UI (one file, canvas field, no build step)
- `entropymix/static/js/cards.js` + `cards.css` – the Cards theme: its own controls over the same map and state; everything in the CSS is scoped to `body.cards`
- `entropymix/gesture.py` – movements made by hand: cleaned, looped, played again
- `entropymix/static/play.html` + `js/play.js` – Play (`/play`), a page of its own; the earlier one is `live.html` (`/live`)
- `docs/refactoring-plan.md` – findings, the Hold / Return state table, the work queue (Finnish)
- `tools/soak.py`, `bench_audio.py`, `latency.py` – long random run, sound engine numbers, hand-to-output time; all silent, in a temporary folder
- `tools/` – fake mixers, icon builder; `tests/test_core.py`; `presets/`; `local/` = own presets (gitignored)

## Facts worth knowing
- The show lock (`Engine.show`, `SHOW_OK`) refuses unlisted messages: a new message that is part of playing must be added there.
- What Hold, Return and letting go do is defined once, in `Engine.hold / return_home / let_go`; `tests/test_performance.py` is its spec.
- XR18 OSC port 10024 (X32 10023). Fader 0.75 = 0 dB. Sends `/ch/NN/mix/BB/level`, post-fader tap = 4.
- Linked channels (`/config/chlink`) copy sends → sources spread and levels flicker. Configure unlinks;
  link and pre-fader tap detection + auto-repair run after Configure.
- DBAP: g ∝ 1/(d²+b²)^(a/2), a = rolloff/6.02; point focus adds `point_focus_db × (1 − spread)` to rolloff.
- Stereo = two points L/R, `width` = distance, `rotation` = direction; `spread` (UI: Blur) widens over speakers.
  `spread_lr` off = L and R at the same point.
- Field: `size_m` = diameter (default 24 m); grid 1 m / 10 m; speakers have aim + beam; stage/DJ/performer.
- Live state in `live.json` (atomic writes; corrupt files renamed `.corrupt-<time>`). Not in git.
- Never commit secrets, `local/`, `live.json`.
