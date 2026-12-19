# Hardware test log

Changes that were only checked with unit tests, the demo mixer or simulations. Test them on the
real rig before relying on them at a gig. Put a date and ✓ / ✗ in **Result**, and a line under
**Notes** when something is off. Add new rows here whenever a change needs real hardware.

Rig: XR18, Mac (Mixxx 44.1 kHz), DDJ-SB, phone, Everse speakers + sub. Start every session with
the master low and the speakers' own volume down.

Rollback points: tags `pre-ui-revision`, `pre-favs`, `pre-moments`, `pre-arc-presets`,
`pre-dj-arc`, `pre-mobile-merge`, `pre-phase-guard` … (`git tag`). Not pushed yet: everything
after `4f0d8d1` (origin/main) – link state, per-deck clock, motion names, calibration research.

## P0 – could be loud, or changes the mixer

| # | Change (commits) | Risk | How to test | Pass when | Result |
|---|---|---|---|---|---|
| 1 | Configure sets the whole XR18 (48e0006): unused channels, aux in and FX returns muted and off Main L/R, their sends closed; DCAs and mute groups cleared | Mutes something you meant to use (a mic, the booth, a cable on purpose) | Plug a signal into a channel no source uses, Configure, then reconnect | That channel is silent, every source still plays, booth works; nothing else changed in X Air Edit | |
| 2 | Speaker test plays from the Mac through CoreAudio, switches the Mac output to the XR18, test source at 0 dB unmuted over its fader (d6b6aef, 0c2aad4, f3d19f4) | Full-level noise; Mac output left on the XR18 afterwards | Master low, start the test from the phone, stop it | Starts quietly with the master; stops at once; Mac output is back on what it was | |
| 3 | Test stops when the device that started it disconnects, and after 5 min (54ce8ea) | Noise keeps playing in front of people | Start a test from the phone, turn the phone's Wi-Fi off | Silence within a few seconds | |
| 4 | Room EQ from the sweeps writes all 6 bands of an output (e88d425); Main L/R share one EQ | Overwrites an EQ set by hand on the XR18 | Note the EQ in X Air Edit, Apply EQ, then Remove EQ | Bands match the card; Remove leaves them flat (the hand EQ is gone – expected, write it down) | |
| 5 | Fix the routing swaps outputs (09469fb) | Trims/EQ go to the wrong speaker | Swap two outputs on purpose, measure, Fix the routing | Each speaker plays its own side; trims and EQ followed the output | |
| 6 | Truthful link state: two icons, mixer "quiet" after 2.5 s without replies, controls fade until confirmed (415c1dd, 9cd7353) | False "mixer quiet" at a gig, or controls stuck faded | Play for 10 min; then pull the XR18 network cable; plug it back | No warning while connected; warning within ~3 s of the pull; clears on reconnect; no control stays faded | |
| 7 | Demo mixer only by hand (cea4645) | Demo picked by itself, real mixer silent | Start with the XR18 off, then on | Shows "offline", never Demo; finds the XR18 when it comes up | |
| 24 | Master and master mute now also drive Main L/R when the sub is fed from Main (step 5); Monitoring texts | Main L/R fader moves to the master level on connect; a sub on Main was not muted by master mute before | quad_main preset: note the LR fader in X Air Edit, connect, master mute on/off, move the master | Sub goes silent with master mute and follows the master; LR fader = master + sub trim | |
| 22 | Output budget (branch output-budget): Configure refuses a layout whose outputs clash (shared output, Main L/R as speakers and sub feed at once, a bus no AUX jack plays); *Nearest that fits* rebuilds the speakers/sub/booth and keeps the old AUX routing as a custom layout | Configure blocked on a rig that is fine; a fit drops speakers you wanted or moves a speaker to another jack | Load your usual preset: Setup → Mixer shows ✓ Outputs. Then try 4 speakers + sub on Main, pick the 8-speaker layout chip (must be off), and a local preset with sub and booth on speaker buses | Your real rig shows ✓ and configures as before; the clash names the outputs; after a fit every speaker plays from the jack the Outputs line says | |

## P1 – live control

| # | Change (commits) | Risk | How to test | Pass when | Result |
|---|---|---|---|---|---|
| 8 | Hold / Return / Set home / Return all, partial scene recall (da1e096); every × is Hold (1989c5d) | A jump in level; another deck changes | Deck A plays still, deck B orbits: Hold B, Return B; repeat while B is mid In/Out and while B is muted | Only B moves; no level jump; a muted B stays muted; Return all asks first | |
| 25 | A/B of suggestions (step 5): Try EQ / Try guard → A / B, level-matched per output, Keep B folds the match into trims, Back to previous | A jump in level on Keep or Back; EQ left on after Back | Measure, Try EQ, switch A/B with music, then Back; again and Keep | A and B sound equally loud; Back leaves the EQ as before (X Air Edit); Keep leaves no jump and the trims show the match | |
| 23 | Space on the channel (branch deck-space): learned Hold / Return per DDJ side follow the deck switch; Rotate all (knob and compact-map drag) turns sources around the listening point; deck row Dir / Speed / Return | A learned button also does its Mixxx function; Rotate jumps when the knob is touched after a while; a turn pushes sources to the field edge | Learn Hold · left deck on a spare button, play deck 1 orbiting, press it; switch to deck 3 and repeat. Learn Rotate on a knob and turn it slowly, then fast. Open a deck row and move Dir and Speed while it plays | The button holds only the deck on that side (deck 3 after the switch) and Mixxx does nothing audible; rotation follows the knob smoothly, no jump; Dir keeps the distance; Speed changes the lap time it shows | |
| 9 | Mixxx tempo: own MIDI port "EntropyMix Tempo", mapping copied into Mixxx's folder by itself (4262891, cb59073, 95dafc7) | Mapping not found in the sandboxed Mixxx; port missing; Tap hidden with no tempo | Start entropymix, then Mixxx; enable the mapping in Preferences → Controllers | Port shows in Mixxx; deck BPMs show in entropymix; Tap comes back when Mixxx quits | |
| 10 | Per-deck beat clock: synced motion and In/Out follow their own deck (65a9bb4) | Drifts off the beat; jumps when a deck stops | Two decks at different BPM, a synced Flow on each, then stop one deck | Each lands on its own bars; the stopped deck's motion carries on without a jump | |
| 11 | Presets Moment (Arc, Orbit, Sweep, Bloom), Flow, In / Out, Fader mode, Throw (4651e60, 4f0d8d1, d42aa8a) | Wrong timing by ear; Throw on a real FX return untested | Each preset once with music; Throw with the delay on FX2 | Starts and lands on the bar; Throw moves the echo, not the dry deck | |
| 12 | FX returns as sources: /rtn/N/mix sends, FX slot picker (e3689f0, 17d1c77) | No sound from the return, or the wrong slot | Add FX2 as a source, send a deck to it, move it | The echo moves on the field; other slots untouched | |
| 13 | DDJ-SB faders / crossfader with pickup, deck switch, FX section motion (bee511f, 3d022c5, 97802be) | Jumps on deck switch; both programs fighting over the port | Switch decks with SHIFT + KEY LOCK while playing | Pickup outline shows, no jump; Mixxx still works | |

## P2 – measurement

| # | Change (commits) | Risk | How to test | Pass when | Result |
|---|---|---|---|---|---|
| 14 | Speaker-test advice: "check its DSP delay" / "move it on the map" (b0a6a78) | **Research round 01 found it advises fixes on healthy rigs in 39–75 % of simulated cases** | Measure the desk rig as it is | Treat any delay or move advice as a question, not a fix; check the speaker's own delay setting first. MAIN L ~10 ms late earlier – check the Everse | |
| 15 | Crossed outputs found with more than 4 speakers (681692e) | Only simulated | Needs 5+ outputs: swap two cables on purpose and measure | "Fix the routing" names the right pair | |
| 16 | Arrival timing on the direct sound (a118cdb), second mic (d4af184), Comb walk (b76b193) | Picks a reflection near the glass wall | Phone on https://<mac>:8443, 3 points 1 m from the speakers | Gaps fit the tape-measured geometry (1.5 m apart) | |
| 17 | Phase guard presets, Adaptive, Guard Auto (737d7d9, 4bc9f17, fd7cb2c) | Only modelled; may only make things quieter | A/B Off vs the suggested preset at the same loudness, walking | Fewer hollow spots, no audible level drop at the back | |
| 18 | XR18 Main L/R pan law, message rate (roadmap) | Main pair louder/softer than the AUX speakers | Pink noise through a source in the middle, SPL app at the centre | Main and AUX speakers within ~1 dB | |

## P3 – screens and devices

| # | Change (commits) | How to test | Pass when | Result |
|---|---|---|---|---|
| 19 | Setup guide from the laptop alone, optional gear (f0dfbce) | Clear the browser's site data, open the page | Only "This laptop" first; picked gear adds its steps | |
| 20 | Compact view beside Mixxx on the laptop (e1e0d86) | Mixxx and entropymix side by side | Decks and presets usable without scrolling sideways | |
| 21 | Phone: QR + PIN, Map tab, home-screen icon (4ccd944, 3cd567a, 23d7972) | Scan the QR on the phone, add to home screen | Opens with the PIN; icon is the logo, not a plain E | |
| 26 | Phone measuring pose (9eed4ea): drawing of how to hold the phone (phone only), measuring screen turned 180° with a big Start and 3-2-1 | iPhone: Speaker test → Measure arrival, hold flat, bottom edge to the speakers, scratch the bottom edge (bar jumps), Start | Screen reads the right way up in that pose; Start easy to hit; result line shows on the turned screen. If the top edge makes the bar jump, note the phone model | |
| 27 | Speaker test in four steps + fix trail (measure-flow): Measure / Measurements / Results / What to do, time left, Comb walk 20 s more + Done, phone Done · see the results, Done so far with before → after | Small room: Apply trims, then Measure levels again; Fix the map, then Measure arrival again; Comb walk with 20 s more and Done | Time left counts down close to the real length; the trail row changes from Check to Checked with the right numbers; Done ends the walk and saves it; nothing new is written to the mixer by the trail | |
| 28 | Calibration UX round A: readiness summary (Ready to play / no further changes recommended), task rows Check outputs / Check positions / Balance levels / Walk & listen with Next marked, fixes and suggestions wait for 2 usable points, Try trims as A / B (compare_trims), Stop during the 3-2-1 cancels, guided spots need a reliable point | Small room: one arrival point (no fix buttons), a second one; Balance levels → Try trims → A / B with music → Balance levels on B → Keep; on the phone tap Stop during 3-2-1 | Summary matches what was measured; Next row moves as you go; B changes only the trims until Keep, Back leaves them as they were; Stop in the countdown plays nothing | |
| 29 | Calibration UX round B: measurement history (measured_old) + Repeat here per point, phone screen with a small map of the spot and Next position / Repeat here / Show details, A / B shows what was measured on A and B with a verdict (Keep B / Restore A / Measure again), versions: Restore on the last 10 fixes in Done so far | Small room: measure the same spot twice (Earlier here shows the first), Try trims → Balance levels on B (table fills), Keep, then Restore on that row; on the phone Check positions → Next position | Repeat here measures at the same spot; the verdict follows the numbers; Restore puts trims / map / EQ / guard back and logs it; nothing is restored for speakers moved by hand | |
| 30 | Calibration UX round C: test through the spatial engine (test bus -1: the test source's own place, spread, guard, Everywhere; Walk & listen "Like a deck"), suggestions in order P0–P3 with how sure / does / can cost / checked by, next spot chosen (bad point again, single inverted reading again, guided spots, loose speaker), How far: Quick check / Guided / Advanced | Small room, real XR18: Walk & listen Like a deck with Deck 1 near L, then Try a guard and walk on B; Quick check at the Listen point | Like a deck plays only from the speakers the panning picks (watch the meters), guard changes what plays; Quick check finishes after one point + levels; P0/P1 come first | |
| 31 | FX returns by slot (fx-slots): /fx/1-4/type read on connect, slot count from the answers, Add takes a free reverb/delay slot first and is named FX N after its slot (name follows a slot change), slot picker shows the effect type | Real XR18 (FX1 Stereo GEQ, FX2 delay): Setup guide → Add FX return, then Setup → Inputs; change FX2 to a reverb in X-Air Edit | First Add gives FX 2 · Stereo Delay (not FX 1 · FX 1); the hint lists the 4 slots with their effects; the delay is heard when an input's FX 2 send is up; the picker updates after the change in X-Air Edit | |

## Notes
