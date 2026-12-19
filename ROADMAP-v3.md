# entropymix v3 – roadmap

Branch `v3` (from `main` 7e6c0b2 + the `live-v2` prototype). Built from the development package of
2026-12-19 (role study "Who needs what and when", DJ Live spec, calibration UX, dev challenge).
The principles at the top of `ROADMAP.md` still decide; this file only says what v3 does, in what order.

**Goal of v3:** one familiar rig, a new venue, as few hand steps as possible. The DJ can make one
spatial gesture and get back to the mix without looking at the screen again, and the technician can
say from field observations why a setting stayed.

Every item says what the user wins. An item that can't say that is left out.

## Four tasks, one session
The same person may build the rig, walk the field with a phone and play the night. Views are tasks,
not roles, and switching a view never changes the sound.

| Task | Where | Up front | Behind a click |
|---|---|---|---|
| **Play** | `/play` (laptop column, phone, tablet) | Decks: name, state, level, 3 favourite gestures, In / Out, Hold, Return. Master mute, links, tempo. | Map, scenes, In / Out pace, keys, Return all (guarded) |
| **Design** | `/` → Presets, Source, Scenes | Source, path, audible width, Risk, part-scene | Channel EQ, FX sends, method constants |
| **Setup** | `/` → Setup | Outputs, check, try, compare, restore | Routing write (Configure), mixer backups, diagnostics |
| **Field** | phone → Speaker test | Spot, one instruction, Ready / Stop test | Everything else |

## Phase 1 – in this branch now
1. **Play view** (`/play`, the old `/live` still works). Fixed deck rows; the command target is the
   row, never the last thing picked on the map. Each running gesture says what it is and when it is
   back ("Arc · back in 8 beats"). Hold and Return keep their place (dim when there is nothing to do).
   The map folds away behind one tap (folded by default on a phone column), and the bottom bar keeps
   only Hold all and Return all; scenes, In / Out pace and keys open from **More**.
   *Win:* fewer glances, no wrong deck, no surprise level.
2. **Gesture icons.** One drawn icon per gesture and motion (Arc, Sweep, Bloom, Orbit, Throw, Drift,
   Swing, Spin, Path, In, Out, Hold, Return, Everywhere), the same in Play, compact, Presets and Source.
   *Win:* a gesture is recognised at a glance in the dark, without reading.
3. **A scale.** Type and spacing steps (12 / 13 / 15 / 18 / 22 px; 4 / 8 / 12 / 16 px) so a deck
   name outranks its state, the state outranks a hint, and touch targets are ≥ 44 px (64 px for
   stop-type actions on a phone).
4. **Full view hierarchy.** Channel EQ folded by default (Mixxx and the controller already show it),
   motion knobs only when a motion is on, a **Play** button in the header.
5. **Fixes found in the package review**
   - Room EQ: response points are filtered by their own response quality (not by timing doubts), and
     the result says "N curves · M locations"; a fit needs 2 or more *locations*, not curves (Main L
     and R at one spot used to count as two).
   - Favourites: a full list no longer drops the oldest one silently; the new one asks which to replace.
   - Profile preview says what is really available: "Deck · 1 of 3 · FX return · 3 of 3" (Throw only
     moves an FX return).

## Phase 2 – next, each a small branch on top of v3
- **Start screen:** Continue show / Set up speakers / Practice in demo, with the mixer's real name
  before anything is written.
- **Server-side permissions per task:** a phone invited to the Field task can measure and stop a test,
  never write routing, EQ or master. A helper's approval from an old window is refused by version.
- **Test ownership:** the 5-minute test timer is not restarted by every test step; when the controlling
  browser vanishes the server stops the test; without a mixer say "Stop unconfirmed · check mixer".
- **Comparison route:** a Guard A / B must go through the normal panning path; Comb walk is labelled
  mapping, not proof.
- **History:** A and B of every comparison are stored before a change; Apply trims no longer clears the
  level points it was based on.
- **Controller vocabulary:** opt-in MIDI learn for favourite 1–3, Hold and Return on the DDJ-SB, kept
  apart from Mixxx's own mapping.

## Phase 3 – research queue (only with proven benefit)
- Calibration decision rule from the dev challenge: "don't suggest a constant delay fix when the offset
  changes direction or size with the spot; ask for one discriminating extra point instead" – run on the
  locked hard suite (`research/calib`) against the current method before any UI change.
- Listen & Learn (music instead of sweeps), model library for known speakers, one Spat5 source.
- Light listener feedback link (good / fair / poor / unsure for one area).

## How v3 is tested
- Unit tests (`python -m pytest -q`) for every engine change; Playwright screenshots of Play at 300,
  390 and 1440 px and of the full view against the demo mixer.
- Only-in-demo items get a row in `TESTING.md`.
- The DJ test from the package: one gesture on deck A while B comes in, then stop the next one.
  Log wrong deck, longest glance and whether Return went where it said (`DJ-koeloki.csv` columns).
