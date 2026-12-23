# Roadmap

## Principles
Drawn from the Ambrio / Spat5 comparison (2026-12-18). Use them to decide what to build and how; when a feature breaks one, change the feature.

### Product
1. **Familiar gear, new venue.** The goal is to get known speakers playing well in an unfamiliar place, fast. The more the app learns about the same speakers, the less has to be redone at the next gig.
2. **Music never depends on the app.** Measurements, the server link, the browser and automation are never a condition for the music to play. The mixer keeps its own audio path when anything else drops.
3. **Every measurement leads to a decision.** Don't add a measurement unless it tells the user what to do next. Say what an observation is good enough for, and what it isn't.
4. **Show, then suggest, then automate.** First show what a correction would do, then offer it as a suggestion the user accepts, and only automate once it has proved itself in listening. Automatic changes are soft, can always be overridden, and the previous state can always be restored.
5. **Separate what belongs to the speaker from what belongs to the place.** Model, unit and venue are kept apart. A venue's EQ or delays never carry over to the next gig by themselves.
6. **Fix the cause, not the symptom.** Wrong routing, polarity, map or speaker delay is sorted out before any EQ. Don't fill comb-filter notches with narrow boosts; one bad spot is not a reason to EQ the whole field.
7. **Judge by the whole audience.** Optimise for the audience area (dance floor weighted most), and look at the weakest spot too, not one point. A change that only improves by turning the back down too much is rejected.
8. **Prove it with people.** A feature is worth more when it shortens the time to first sound or cuts wrong actions in a test with a DJ, a first-timer or a helper. A missing feature in a competitor's public specs proves nothing.
9. **Promise only what the hardware can do.** Count outputs and routes before offering a layout; don't promise 8.1 on eight outputs or a driver from a USB/MIDI mention.
10. **One engine pans each signal.** When an external engine (Live, Spat5, Ambrio) is in use, decide which one pans; never sum two copies of the same dry signal.

### UX
1. **Mid-track, less is more.** During a show the essentials are always at hand: source, level, mute, position on the map and stopping motion at once. Everything else steps back.
2. **Space lives on the channel.** A spatial move happens on the same strip as the level (compact view, DDJ, X-Touch). One move must not need a trip to the map or a menu.
3. **Predictable return.** Hold and Return touch only what they say. Fader, mute, crossfader, EQ, speaker trims, booth and calibration stay put. No surprise jumps in level; show where a return goes before the tap.
4. **Show by situation.** Role says the task, experience sets how much guidance, permission decides what may be done. Critical states (test sound playing, link lost, muted, clipping) come forward only while they are active. Switching task never changes the sound.
5. **The truth about state.** A command the mixer didn't confirm looks unconfirmed. Browser↔server and server↔mixer links are shown separately. Demo is never mistaken for a real mixer. After a reconnect, old queued commands are not replayed.
6. **Listen fairly.** A/B comparisons are level-matched, and the user can always go back to the previous state.
7. **Name what you drag.** It is always clear whether the user is moving the listener, a source or a speaker, and which map they are looking at.
8. **Plain words, details on request.** Show the selected source, direction and speed; hide method constants. Exact values open on demand. Stereo width and spread are named separately.
9. **Guarded big actions.** Return all, master mute, writing routing (Configure) and test sound are separate, deliberate actions with a clear way to stop.
10. **Tell people where they stand.** Ask whether the DJ is inside or outside the field, and say clearly when cue or booth is stereo only and doesn't follow the motion.
11. **Fallbacks only when the source is missing.** When exact data already comes from another program or device (Mixxx tempo, a controller, the mixer), use it and hide the manual way to enter it. Show the fallback (Tap, typing a value) only while that source is missing, and say which source is in use.

## Play as an instrument (branch `night`, 2026-12-23)
A sound in the hand, own moves, the show lock and a cleaner local sound engine. Findings, choices and the
work queue: `docs/refactoring-plan.md`.

## v3 (branch `v3`, 2026-12-19)
Play view, gesture glyphs, a type / spacing scale and fixes from the role study: see `ROADMAP-v3.md`.

## Long-term direction (background goal, 2026-12-18)
Not built now; keep designs open so this stays possible later.
- The DJ plays on whatever DJ controller they already use. The phone is a companion that shows the spatial state of the sound. A computer may not be needed at the gig at all.
- Setup and fine-tuning happen on a tablet or a computer.
- If the DJ controller's buttons and knobs aren't enough for spatial control, a separate MIDI controller supports it, so the phone or tablet is mostly a display.
- Why: dark, cold gig conditions are hard to work in without physical controls.

## Now: XR18 + computer/Raspberry Pi + phone or tablet
The core setup stays simple: EntropyMix runs on a laptop or a Raspberry Pi, the XR18 does all audio, and the UI runs on a phone, tablet or the X-Touch. Focus: a good user experience and solid basics.

- [x] Design system (palette, patterns, faders, field) in the app
- [x] Everywhere mode with glide, pull-out / drop-in gestures
- [x] Everywhere stereo modes: Stereo (side split, default), Wide (alternating), Mono
- [x] Per-speaker Everywhere switch (e.g. leave fills out when everything plays everywhere)
- [ ] Try XR18 FX for outdoor decorrelation: a slow, shallow chorus on an FX send, returned only to the rear pair, so the front and rear never play the exact same signal. Also a little stereo ambience reverb from all speakers as an artificial room. Test by ear and with the phone mic at a gig.
- [x] DDJ-SB + Mixxx: decks over XR18 USB, faders/crossfader/deck switch with pickup
- [x] Ambrio-inspired: FX returns as movable sources, drawn paths, tap-tempo sync (a Dry one-touch button was tried and removed)
- [ ] Test DDJ-SB with Mixxx on the Mac (both programs reading the port, deck switch in sync)
- [ ] Check FX return sends on a real XR18 (/rtn/N/mix/BB/level, send taps)
- [x] Speaker test: measure arrival time and polarity per speaker with the phone (chirp), to align the DSP latency of different speaker models
- [ ] Per-speaker delay and polarity fields (X32 output delay, speaker DSP)
- [x] Field 2.0: metre grid, speaker markers with aim and beam, stage, arrival times
- [ ] Use speaker aim/beam in the panning (weight speakers by whether the point is in their beam)
- [ ] Field: tap a rim lane to select its source
- [x] WING and Soundcraft Ui drivers (simulator-tested)
- [ ] Check WING and Soundcraft on real mixers: send levels, feedback, WING colour order, Ui fader curve
- [ ] Meters for WING (native protocol) and Soundcraft (VU2 messages); EQ for Soundcraft
- [x] Robustness: periodic resend, live state saved, mixer EQ/preamp not reset, atomic files, PIN
- [ ] Measure the XR18 Main L/R pan law (README → Checking a new mixer)
- [ ] First gig test: pan law on Main L/R, message rate, X-Touch colours

## Next: DJ live control and calibration (Ambrio / Spat5 comparison, 2026-12-18)
Ambrio SPM is the closest reference for the DJ workflow, IRCAM Spat5 for the processing. Our edge: a standalone mixer plus phone-guided calibration for a different venue every time. Rule: measurements, the server link and automation must never be a condition for the music to play. Source material: project files `entropymix-plans/ambrio-spat5-2026-12-18/`.

**P0 – control you can trust mid-track**
- [x] **Hold** per source: freeze the selected source's motion where it is, level unchanged. One consistent button for drawn paths, Orbit/Drift/Swing and presets (stopping a preset already holds place and level).
- [x] **Return** per source: soft glide back to a pre-listened home position, target shown before the tap. Keeps fader, mute, crossfader, EQ, speaker trims and booth; never sums all speakers to mono. If the motion was also moving level, keep the current effective level until the user accepts a change. "Return all" is a separate guarded action; master mute stays separate.
- [ ] **Link loss:** show browser↔server and server↔mixer links separately; a command the mixer didn't confirm shows as unconfirmed; after reconnect don't replay queued motion, come back in a controlled state.
- [x] **Test-sound timeout:** test playback stops within a set time if the phone drops off the network.
- [x] **Output budget** before Configure writes routing: count the outputs a preset needs, tell an independent sub from a pass-through sub, include the booth. XR18 with 8 mains uses 6 AUX + Main L/R, so there is no 9th output for a separate sub – say so before writing and offer a smaller working split (e.g. 6 AUX speakers + sub on Main, no separate booth). The DJ only sees "missing route" or "ready".

**P1 – space on the channel**
- [x] Space controls on the deck strip next to the level (direction, spread, motion speed) in the compact view, DDJ and X-Touch, so one move doesn't need the map. Show the selected source, direction and speed; hide method constants. (Compact deck rows: Dir / Speed sliders, words line, Return; DDJ: learnable Hold / Return per side. X-Touch: not yet – REC still toggles motion.)
- [x] A simple audience-anchored rotate knob next to the free-form map. (Compact map: rotate button, drag turns all; learnable knob.)
- [x] Setup asks whether the DJ is inside or outside the field. Show what the booth/cue is made of, whether it follows the motion and what master mute silences; flag clearly when the cue is stereo only.
- [x] Partial scene recall: only motion, position or sound; routing, device view and levels stay.
- [x] Per-source input check: which physical inputs can really play at once (connector count ≠ simultaneous channels; vinyl needs a phono preamp).

**P2 – later**
- [ ] Moving reverb return: dry source in front, reverb circling. Pre-listen the return change without moving the dry source; give the DJ one tried favourite.
- [ ] Recording check: the stereo recording mix is separate from the field. Don't assume Main L/R holds everything when it feeds two speakers; make sure a circling source doesn't drop out of the recording.
- [ ] Soft k-nearest-speakers switching, compared with the current speaker limit. Don't auto-centre a spread DBAP field.
- [ ] Clarity knob that maps to Width/Blur/Focus, exact values when opened; name stereo width and spread separately.
- [ ] Role-based views (first-timer, DJ, sound designer, field assistant, tech): 58-function priority matrix in the source material. Server checks write rights also for direct WebSocket messages.

**Calibration track** (each measurement should lead to a decision)
- [ ] Audience area with weighting (dance floor counts most, empty areas left out); placement map for a source next to the listener comb map; show risk-area share and the level of the weakest tenth.
- [ ] Map from measured points: fit positions and relative delays (t = distance/c + speaker delay + recording offset), leave-one-out stability, ask for the next point where candidates disagree most, a separate verification point, c from temperature.
- [ ] Fast output identification: one multichannel file with its own time window per output.
- [ ] Listen & Learn: passive comparison with music at the same point (read-only experiment, no automatic writes).
- [ ] Adaptive Guard only once Return is reliable; also measure the weakest audience area.
- [ ] Speaker profiles in three layers – model, unit, venue – kept locally; venue settings never carry over automatically.
- [ ] Field listener feedback (later): Miiro or an assistant listens to a real track in the audience area with the phone. One tap overall (Good / OK / Bad, plus better/same/worse than the centre), ~8 plain-word ticks with a too much / too little direction, read together with the point's measurement. A/B of a suggested fix may change the mixer during soundcheck, switching in under 2 s and reverting unless accepted. Audience feedback by QR code is a later extension. Research and proposal: project files entropymix-plans/kenttakuuntelija-palaute.md.

**Experiments before building wide**
1. Two decks: move A to the back, circle B's reverb, hold it, return A. Log eye shifts, wrong channels and menu switches; compare map vs X-Touch.
2. XR18 with 8 mains + separate sub + booth: the tool must report the conflict before writing and offer a smaller split.
3. Listen to a motion in the field and in a stereo booth; check the recording; cut only the browser link, then only server→mixer, and confirm a controlled return.
4. Automatic Guard only after the Return test passes.

**Ambrio integration:** no driver promised from USB/MIDI mentions. Needs a published control spec, feedback, channel map and a hands-on test. If both are used, decide first which one pans; a stereo recording can't give back separate sources.

## Later: research
- **Live / Max for Live engine.** EntropyMix stays the controller (UI, X-Touch, scenes) and sends positions over OSC to a Max for Live device that does the panning; the 8 speaker feeds return to the XR18 over USB. XR18-direct stays as the fail-safe engine.
- **Decorrelation filters (Live engine).** All-pass filters with a different phase response per speaker, for Everywhere sources only. Keeps the timbre but breaks up comb filtering. The main fix for outdoor gigs, where there is no room reverb to smear the combs. Needs per-source × per-speaker processing, which the XR18 cannot do.
- **Envelop for Live (E4L).** Free, open-source 3rd-order Ambisonics devices for Live Suite. First candidate for the Live engine.
- **IRCAM Spat 5.** Perceptual room, distance, Doppler and decorrelation tools. Max package; public performances need the IRCAM Forum Premium (Pro) licence.
- Things to check: USB round-trip latency at small buffers, CPU on a laptop at gigs, keeping DJ cue on the mixer, Live 11 vs Live 12 (Max 8 vs Max 9 package paths).
