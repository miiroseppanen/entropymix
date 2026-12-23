# entropymix

A spatial mixer for the **Behringer XR18** (also X32/M32, Behringer WING and the Soundcraft Ui series). Place your speakers
anywhere, drag sound sources around the room, let them orbit, drift, fade in from a
point and bloom out – live, from a phone, tablet, laptop or a Behringer X-Touch.

The mixer does all the audio processing. EntropyMix only computes and sends the
send levels over OSC, so there is no added latency, and if the program stops the
sound keeps playing.

```
X-Touch (USB) ──────┐
Phone / tablet ─────┼─> EntropyMix (laptop or Raspberry Pi) ──OSC──> XR18 ──> AUX outs = speakers
                    │                                                         one bus  = sub
```

## Quick start

1. **Connect** your computer to the XR18 – its own Wi-Fi, a router, or a network cable.
2. **Start** EntropyMix (first run installs everything):
   ```bash
   ./start.sh
   ```
   (Windows: `py -m venv .venv && .venv\Scripts\pip install -r requirements.txt -r requirements-xtouch.txt && .venv\Scripts\python -m entropymix`)
   X-Touch support is optional; on Linux / Raspberry Pi it needs `sudo apt install libasound2-dev` first.
3. **Open** `http://localhost:8080` – or the address printed by `start.sh` on a phone or tablet.
   The mixer is found automatically. Until it is, the field's top-right corner says
   **MIXER OFFLINE** (or **NO CONNECTION** if the browser lost EntropyMix).
4. **Follow the setup guide.** On the first start a short guide opens: how it works,
   find the mixer, pick the speaker rig (this configures the XR18's AUX routing,
   post-fader sends and bus names – nothing to do in X-Air Edit), say where the music comes
   from (Mixxx decks over USB or cables, with the Mixxx sound settings spelled out),
   check the controller, and test each speaker by tapping it on a map (entropymix only routes the sound: play something on the source first – the guide offers a pink-noise file for a Mixxx deck and shows whether the source has signal). It ends with the
   address to open on a phone. Open it again any time from **Setup → Setup guide**;
   *Later* hides it until the next visit.
5. **Plug in** your speakers to the AUX outputs shown in the preset and your
   sources to the input channels listed under **Setup → Inputs**. Done.

### Mixer presets (XR18)

| Preset | Speakers | Sub | Notes |
|---|---|---|---|
| 4 speakers + sub | AUX 1–4 | AUX 5 | AUX 6 spare, Main L/R untouched |
| 4 speakers, sub on Main | AUX 1–4 | Main L/R | AUX 5–6 spare |
| 5 speakers + sub | AUX 1–5 | AUX 6 | |
| 6 speakers, sub on Main | AUX 1–6 | Main L/R | |
| 6 speakers + sub | AUX 1–4 + Main L/R | AUX 5 | uses Main L/R as speakers |
| 7 speakers + sub | AUX 1–5 + Main L/R | AUX 6 | uses Main L/R as speakers |
| 8 speakers (AUX + Main L/R) | AUX 1–6 + Main L/R | – | 8.0; or feed a sub from Main L/R and run speakers 7–8 through it |

**How 8 speakers fit on an XR18:** Main L/R is not a send bus, but each channel's
share of it is set by the channel fader (total) and pan (L/R split) – which gives any
L/R level pair. In this mode EntropyMix takes over the channel faders and pans, the
AUX sends become pre-fader and the source faders in the UI are EntropyMix's own.
Don't move the channel faders in X-Air Edit while it runs. The pan law is set with
`[panning] main_pan_law` – constant power is assumed until measured (see *Checking a new
mixer*). In this mode the source faders start silent on the very first start (there is no
mixer fader to read); after that they come back from `live.json`. If you run a sub through
speakers 7–8, it only gets what plays in those two – place them opposite each other.

A preset can be changed at any time; the speaker layout can still be edited freely
afterwards. With *sub on Main* the sub follows the channel faders but not the
crossfader (Main L/R has no per-channel send level).

### Own presets: speaker models, EQ, booth

Rig-specific presets live in `local/presets.toml` – git ignores the `local/` folder,
so they stay yours. Copy `local.example/` to `local/` to start. A preset there can:

- define **speaker models** with a level trim, a high-pass (one value without a sub,
  another when the preset has a sub) and up to five EQ bands – sent to the bus EQ of
  each speaker's output when you press *Configure XR18*;
- place each speaker exactly (name, model, bus incl. Main `"L"`/`"R"`, position);
- add a **booth monitor**: an output with all sources summed, following the
  crossfader, with its own level (Control → Booth) that the master doesn't move.

Local presets appear in Setup → Mixer marked with ★.

### Speaker models (Setup → Speakers → Speaker models)

Optional: everything works without them. A model tells EntropyMix what a type of speaker
is like, so the map's beam and the output EQ match it and the speaker test has fewer
unknowns.

- **Pick a model per speaker** in the speaker card (tap a speaker on the field). It sets
  the beam and the output's high-pass / EQ (the high-pass "with a sub" while a sub is in
  use). Trim and room correction stay as they were. The sub gets its own picker
  (subsonic high-pass + low-pass on its AUX).
- **Built in:** EV Everse 12 (datasheet: 55 Hz–20 kHz, 100° × 60°, 126 dB), a generic top and a generic sub. Your own models
  are saved in `local/speaker_models.json`; `[models.*]` from `local/presets.toml` show up too.
- **Paste:** *Copy AI template*, give it to an AI with the speaker's datasheet, product
  page or a photo of the spec sheet, and paste its answer (JSON, also inside a ``` block)
  back. *Copy text* on a model copies it the other way. A frequency response as
  `Hz, dB` lines (REW export, CSV, .frd) is imported as a model too.
- **Measure a speaker:** a wizard for the turn test. The phone stays about 2 m in front of
  speaker A; A turns 0°, 30°, 60°, 90°, 135°, 180° while speaker B stays put as the
  reference, and the phone sweeps A and B at each angle. A − B gives A's directivity
  without knowing the phone's absolute level; the result is the map's beam (fitted to
  the same model the heatmap uses), the −6 dB coverage, the on-axis response (room
  included) and A's latency against B (exact when both distances are typed in).

File format (`"format": "entropymix-speaker", "version": 1`): `name`, `maker`, `kind`
(`top`/`sub`), `beam` (°, 0 = omni), `lo_hz`, `hi_hz`, `max_spl`, `hpf`, `hpf_sub`, `lpf`,
`eq` (`[type, Hz, dB, Q]`, up to 4, types peq lshv hshv veq lcut hcut), `latency_ms`,
`fr` (`{"hz": [...], "db": [...]}` or `[[Hz, dB], ...]`), `polar` (`[[deg, dB], ...]`),
`source`, `notes`.

Prefer X-Air Edit? The same routing is in `presets/*.scn` (and **Setup → .scn ↓**
downloads the current one). The .scn files contain the AUX routing only; channel
links and post-fader sends are set by EntropyMix when it connects.

## Using it

### Screen layout
- **Phone (portrait):** header (logo, field size, master), the field, the view below,
  tabs at the bottom – **Mix**, **Source**, **Setup**, **Scenes**. The square button in
  the header sets the field size: *large* → *50/50* → *hidden* (tap to step through);
  hidden gives the faders the whole height.
- **As an app (PWA):** on iPhone/iPad open the address in Safari and choose
  *Share → Add to Home Screen* – it opens full screen with its own icon (works over
  plain http). On Android, Chrome's *Install app* needs the https address
  (`https://<computer-ip>:8443`); over http, *Add to Home screen* still makes a shortcut.
  The app needs EntropyMix running on the same network; if it isn't, it says so.
- **Desktop / tablet:** field and mixer on the left, and on the right a column with
  **Source · Setup · Scenes** tabs. On wide, low screens (16:10 or wider) it becomes
  three columns: mixer | field | right column, with full-height faders.
- Everything is made for touch – no hover needed, touch targets are at least 44 px.

### The field
- **Placed sources** are areas filled with their own pattern (solid, lines, dots,
  diagonal, grid, rings, crosshatch, columns), so they can be told apart without
  colour. For a stereo source the radius is its width and L/R sit on the edge. Level
  (fader × crossfader) shows as pattern strength and ring weight.
- **Everywhere sources** are lanes on the rim in their own line style, with their
  number in the centre (see *Everywhere, glide and gestures* below).
- **The field draws what you hear.** A stereo source is its L and R points joined by a
  line; the knob *L–R* (Width) sets how far apart they are, *Rotate* the direction. Each
  point plays mostly from its nearest speakers, so a wide source at the rim reaches the
  other speakers only a little. *Blur* (Spread) is the shaded area around each point:
  the sound really spreads over more speakers.
- **Rays:** thin lines from the selected source's points to each speaker; thicker and
  brighter = louder send, no line = below −40 dB.
- Drag a number to move a source, drag the **■ handle** to change size and rotation.
  For a stereo source, *L / R spread* in the Source panel turns the spread off: L and R
  then play from the same point (the handle disappears, Width is kept for later),
  a second finger on a stereo source sets width and rotation. Silent sources show a
  dashed ring and why: **MUTED**, **OFF** (fader down) or **XF** (crossfaded out).
- **Reach:** a faint dotted ring around each point of the selected source marks where it fades to about
  −40 dB – beyond it a speaker gets practically nothing (DBAP, Spread under 0.3).
- **Guides for the selected source:** the motion path (dashed) and a fading trail of
  where it was over the last 4 s – a long trail means fast. While it glides, a dashed
  line leads to where it is going. While you turn a knob the matching thing lights up:
  the L–R line and angle for Width/Rotate, the area edge for Spread/Bloom, the path
  for Rate/Size, a clock arc for Glide (full circle = 20 s).
- **Speakers** are round markers with a notch pointing where they face and their beam as
  faint lines. The arc around a marker is the speaker's real output level from the mixer
  (−48…0 dBFS: green, yellow above −18, red above −6); the thin arc outside it in the
  source colour is how much of the selected source goes there (−30…0 dB, so half an arc
  is about −15 dB; no arc while the source is silent).
- **Grid:** 1 m lines, 10 m lines a little stronger, scale bar bottom left, the field's
  size top left.
- **Zoom:** pinch (or mouse wheel), drag an empty spot to pan. The button in the corner
  or a double-tap on an empty spot resets it.

### Channel strips, master and crossfader
- Faders use the XR18 scale (0 dB at 75 %). The track lights up in the source colour
  from the bottom to the handle; dB marks sit beside it.
- **Meters:** the thin bar beside each fader is the channel's input level (pre-fader,
  so you see signal with the fader down); the bar on the master is the loudest speaker
  output. Green, yellow above −18 dBFS, red above −6. Meters need an X Air mixer.
- **EQ · Mute** switches the strips to Mute + High/Mid/Low knobs (as large as fit).
  The normal view still shows **MUTED** and an orange **EQ / HP / LP** tag when EQ or
  the filter is on; tall strips also get the Mute button under the fader.
- **Master:** the value next to the master fader (phone) or the speaker button
  (desktop) mutes the master. It switches the speaker and sub buses off on the mixer;
  the faders stay where they are, so unmuting brings back the same level. The booth
  is not muted.
- **Crossfader:** `A ▾` and `B ▾` at its ends choose which sources are on each side
  (unticked = Thru, not affected) and the curve – *Smooth* (constant power),
  *Dipless* or *Cut*. Its track shows A's colour up to the handle and B's after it.
  Double-tap centres it. It works on the send levels, so the mixer's faders don't move.

### Source panel (Source tab)
Top to bottom (the same order on a phone and a laptop):
- **Motion:** Orbit, Spin, Drift, Swing. *Rate* is the time for one cycle (fine
  control at the slow end, default 100 s, STOP at zero), *Size* the extent. *Draw path*
  and the *Sync* dropdown (beats per lap at the tapped tempo) sit in the Motion header.
- **Space:** L–R (width), Rotate, Blur (spread), Glide, and the *Everywhere* button
  after the knobs.
- **Nothing jumps:** a motion eases in from where the sound is (2–6 s: longer for a long way
  or a slow lap), wherever it was started. Orbit joins its ring on the side the sound is on.
  Switching motion, turning Orbit round and changing the beats ease the same way, *Size* and
  *Rate* follow in about a second, and Hold brakes to rest within a second, a short step
  further on at most. A drag on the map always moves the sound at once.
- **FX sends** to the FX returns.
- **Entry (autopan):** pick an entry point (drag it, or *Pick point* and tap). With
  *Autopan* on, the fader drives the space: fader down – the sound gathers into the
  entry point and vanishes; fader up – it travels to its position and blooms wider,
  fullest at the very top (*Bloom*). The crossfader drives it too. Dragging the source on the field turns Autopan off.
- **Channel** (fold-out, open by default): Filter (one knob: left low-pass, right
  high-pass), High, Mid, Low, Trim, Mute and *EQ flat*.
- **Cue** and the crossfader side (**A / Thru / B**) at the bottom.

Knobs: drag right or up for more, left or down for less (shift = fine), mouse wheel
works too. They snap at zero, double-tap resets. While you turn one, its value shows
large at the top of the field with the previous value under it.

### Setup
- **Mixer status** (top-right corner): Online / Offline, model and name, IP address and firmware.
- **Speaker test** and phone measuring (see below).
- **Mixer:** *Connected to* picks the mixer when there are several on the network
  (each listed with its name and IP; *Auto* = the first one that answers); the search
  button asks the network again right away. *Send settings to the mixer again* pushes
  everything EntropyMix owns (names, colours, sends, faders, mutes, EQ, master) – handy
  after someone has changed things on the mixer. While a burst goes out, a thin orange bar
  runs along the top of the window, the status corner shows the progress (and messages
  per second otherwise), and the terminal shows a progress bar. The choice is
  remembered in `layout.json`. Then presets and *Configure XR18* (see above).
- **Inputs:** 1–8 sources, each a stereo pair or a mono channel. EntropyMix leads: it
  writes the source names (stereo: "Name L" / "Name R") and colours to the mixer's
  channels when it connects and whenever inputs change, so X-Air Edit, the X-Touch and
  the UI match.
- **Panning:**
  - **DBAP** (default) – level from the distance to each speaker. No sweet spot,
    works with any layout; best when the audience is inside the ring. *Rolloff* is the
    drop per doubling of distance (6 dB natural, 9–12 dB keeps a source tighter to its
    side), *Blur* softens the sound right at a speaker. A point source (Spread 0) gets
    12 dB more rolloff (`point_focus_db`), so a source at the edge plays from the nearest
    speaker and the far side stays practically silent (about −40 dB); turning Spread up
    widens it back to plain Rolloff.
  - **VBAP** – direction from the centre, between the two nearest speakers.
  - **Everywhere · stereo:** *Stereo* (default – left speakers L, right speakers R),
    *Wide* (L/R alternate around the ring, diffuse) or *Mono*.
- **Space:** the field's size in metres (4–48 m across; a size worked out from a measurement shows as its own chip) – the field gets a 1 m grid
  (10 m lines stronger) and a scale bar – and a stage, DJ booth or artist marker you can
  drag on the field. Tap a speaker on the field to see its distance to LISTEN and how
  many ms later its sound arrives than the nearest speaker's, set its beam (60–120° or
  omni) and aim (drag the orange dot; *At centre* or a double-tap on the dot aims it at
  the centre). Speakers snap to 0.5 m. Beam and aim are drawn on the field but don't
  change the panning yet.
- **Devices:** *Speakers on* lists every output; Bluetooth speakers or a sound card connected
  after entropymix started appear after the ↻ button (the sound restarts with a fresh device
  list). *Mac input from* and *Mixxx from* pick the input device (any mic, line in, BlackHole
  or another virtual cable). A chosen device that is gone plays on the system output until
  it is back.
- **Layouts:** Square, Diamond, Stereo + rear, 5.0, Hexagon, Octagon.
- **Outputs:** name, bus and position of each speaker (drag them on the field). The
  orange orbit button per speaker sets whether it plays Everywhere sources – turn it off
  for fills you don't want in the "everywhere" sound.

Layouts and inputs are saved to `layout.json` and `inputs.json`, so you can keep one
per venue. The live state (positions, levels, EQ) is in `live.json`.

### Scenes
The **Scenes** tab stores positions, motion, entry, Everywhere and EQ under a name.
*Recall* never changes fader levels and moves the sources in their Glide time, so
switching scenes during a show won't jump in volume or position. The **Place · Motion · Sound** chips above the list pick what a recall brings back
(all three by default): e.g. only *Sound* restores EQ, filter and FX sends and leaves
the sources where they are. A moving source holds before a place-only recall.

### Themes
**Setup → Theme** has a picture of each; the choice is kept on that device only. Cards is the default.
- **Dark** and **Light**: the mixer with faders and tabs.
- **Graphic**: a light hardware faceplate with one black dot-matrix display. On a wide screen the
  map reaches the top edge, Tap and the master sit under it, and the strips always show mute.
- **Cards**: a user interface of its own (`static/js/cards.js`, `cards.css`). Each sound is a card and
  the card is its fader: slide it sideways, the coloured part is the level. Tap it to open the rest:
  Hold, Home, Cue, Everywhere, motion, Moments, In / Out, width and blur. The bar under the map has what
  concerns every sound: Hold all, All home (tap twice), tempo, master, mute (tap twice), and the
  crossfader while a source is on A or B. Keys as in Play: 1–9, Q W E, A, Space, R, T, plus M = mute.
  The same view folds into a phone or a narrow column beside Mixxx.

### Hold and Return
Under the source tabs: **Hold** stops the source's motion, a running In / Out or a
preset where the sound is now – level does not change. **Return** glides it back home
(place, width, angle, blur, Everywhere) in its Glide time; fader, mute, EQ,
crossfader, trims and booth stay as they are, and a held In / Out keeps its level.
Home is taken automatically each time the source starts to move, or pinned with
**Set home**. **Return all** (Control → Scenes) does every source and asks first.

**Monitoring** (Setup → Room) asks where the DJ stands, inside or outside the field, and
says in plain words what the DJ hears: the booth (every source summed, follows the
crossfader, not the motion, its own level), the cue (the mixer's phones / solo, stereo only,
never follows the motion) and what master mute silences (the speakers and the sub, also a
sub fed from Main L/R; never the booth, the cue or the headphones).

**Try, compare, keep:** the speaker test's suggestions (phase guard, room EQ) are tried as B
against the settings before them (A). Switch A / B while the music plays; the EQ'd outputs
are level-matched while B plays so louder doesn't win by itself. **Keep B** moves the match
into those speakers' trims (nothing jumps); **Back to previous** restores A exactly.

In the compact view an open deck row says where the sound is and how it moves in words
("Front-left, 3.2 m from the audience · Drift, 1 lap / 32 beats ≈ 16 s"), has **Dir**
(direction around the audience, distance kept) and **Speed** (beats per lap when synced,
seconds per lap when free) next to Vol and Width, and a **Return** button while the deck
is away from home. Dir hides while Orbit, a drawn path or Everywhere sets the place.

### Behringer X-Touch
Start the X-Touch in **MC mode** (hold CH1 SELECT while powering on, choose MC, USB).
EntropyMix finds it automatically, also when plugged in later.

| Control | Function |
|---|---|
| Faders 1–8 | source faders (motorised, follow changes from anywhere) |
| Master fader | master (speaker buses + sub) |
| V-Pots | parameter chosen with the assign buttons; push = reset |
| TRACK / SEND / PAN / PLUG-IN / EQ / INST | X / Y / width / rotation / filter / motion rate (rate steps by ×1.12 per click) |
| REC | motion on/off |
| SOLO / MUTE | cue / mute |
| BANK ◀ ▶ | sources 9–16 |
| Jog wheel | crossfader |

The scribble strips show the source name, the value being edited and the source
colour (the X-Touch colours match the UI).

### Pioneer DDJ-SB with Mixxx (decks over USB)
Play the music in **Mixxx** with its own DDJ-SB mapping and send every deck to its own
XR18 USB pair: *Preferences → Sound Hardware → Output*, Deck 1 → XR18 1–2, Deck 2 → 3–4,
Deck 3 → 5–6, Deck 4 → 7–8 (Master can stay empty). In **Setup → Inputs** give the
sources the same channels and switch on **USB**: the channel then plays the USB return
instead of its analog input (no X-Air Edit needed).

EntropyMix opens the DDJ-SB too (macOS lets both programs read it; needs
`requirements-xtouch.txt`) and takes the mixer section:

| Control | Function |
|---|---|
| Channel faders | level of the source playing that deck – deck N = source N in Setup → Inputs |
| Crossfader | EntropyMix crossfader (set each source to A / B / Thru) |
| SHIFT + KEY LOCK | deck 1 ↔ 3 (left), 2 ↔ 4 (right), the same switch Mixxx uses |
| FX knob (left / right unit) | motion rate of that side's deck (synced source: beats per lap) |
| SHIFT + FX knob | FX 1 send of that deck (e.g. a reverb placed on the field) |
| FX 1 / 2 / 3 | Orbit / Drift / Spin on or off |
| SHIFT + FX 1 / 2 / 3 | Path / Swing on or off, Everywhere on or off |

After a deck switch the fader **picks up**: it does nothing until it passes the level
the new deck already has, so nothing jumps. If Mixxx and EntropyMix disagree about the
decks, tap the right ones in **Control → Decks**. The DDJ-SB doesn't know the deck itself:
Mixxx and EntropyMix each count SHIFT + KEY LOCK presses, and either one goes back to
decks 1/2 when it restarts (Mixxx also when its controller preferences are saved). The
Mix strips show which deck each DDJ fader drives right now (**L3**, **R2** …; outlined
while the fader waits to pick up). In Mixxx's mapping, holding SHIFT lights KEY LOCK on a
side that is on deck 3/4. Deck outputs
bypass Mixxx's own channel faders and crossfader; its EQ and filters still work.
Leave Mixxx's effect units off the decks, or its effects play along with the FX section.
Turn it off with `[ddj] enabled = false`.

### Deck tempo from Mixxx
Gestures such as Arc count in beats. Mixxx sends each deck's BPM, so nobody has to tap it.
entropymix sets most of it up by itself when it starts:

- it copies the mapping (`tools/mixxx/EntropyMix-Tempo.*`) into Mixxx's user controller
  folder (macOS may ask once whether the terminal may access another app's data: allow it), and
- it opens its own MIDI port **EntropyMix Tempo** (macOS / Linux), so no IAC bus is needed.

The one step left, once, in Mixxx: start entropymix first, then Mixxx → Preferences →
Controllers → **EntropyMix Tempo** → load **EntropyMix tempo out** → tick Enabled. Mixxx
remembers it. The DDJ-SB keeps its own mapping. Setup → Controller says what is missing,
and only while something is.

While Mixxx gives a tempo, deck N's BPM is used for source N (the same order as the DDJ-SB),
the loudest playing deck runs the shared beat clock and Tap is hidden. A track Mixxx hasn't
analysed uses the leading deck's tempo; with Mixxx closed, Tap comes back. If Mixxx shows a
doubled or halved BPM, fix the beatgrid there. An IAC bus also works (`[mixxx] port_match`).

## Setup files
**Setup → Setup file → Export** saves the whole rig as one JSON file: speakers and mixer
preset, inputs (USB, FX returns), every source's settings, master, crossfader, tempo,
learned controller buttons and scenes. **Import** loads one and, when the mixer is
connected, configures it at once – no clicking through Setup at a new place. The mixer's
network address is not in the file. `setups/desk-test.json` is a ready desk rig:
monitors on the XR18 phones output (Main L/R), Mixxx decks 1–4 on USB 1–8 and a
moving reverb on FX 1.

## Tap tempo and drawn paths

- **Tap** (shows the BPM): tap two or more times. A source's **Free / Sync** switch (Source → Motion)
  sets its motion to 1–512 beats per lap at that tempo; *Free* uses the Rate knob (switching
  keeps the speed as near as it can). While synced, the Rate knob turns into **Lap**: it shows the lap time at the tapped tempo and
  steps through the Sync values (right = faster). Each
  tap also puts the beat clock on the beat.
- **Path**: *Draw path* in Source → Motion, then draw on the field with one finger. The
  source follows it round and round (up to 24 points, a smooth closed loop).
- **Tap** can be put on any controller button: **Setup → Controller → Learn**, then press
  the button.
- **Hold / Return per deck side:** learn four buttons (Hold · left deck, Return · left deck,
  Hold · right deck, Return · right deck). They act on the deck that side plays now, so
  after the DDJ-SB's deck switch (SHIFT + KEY LOCK) the left buttons work on deck 3.
- **Rotate all** can be put on a knob (Learn, then turn it): a whole turn of the knob turns
  every placed sound once around the audience's listening point. Drawn paths and stereo
  angles turn along; Everywhere sources and Orbit (which circles the room's centre) stay.
  In the compact view the same is the ⟳ button on the map: while it is on, a drag on the
  map turns everything.
- **Master volume** can be put on any controller knob the same way (Learn, then turn
  it). The knob picks up: it acts once it passes the current master level, so it never
  jumps. The DDJ-SB's Master Level knob is likely analog only (Mixxx doesn't map it): if
  Learn doesn't react to it, pick another knob, e.g. Headphones Mix.

## Where things are
- **Map** (first in the phone tab bar, where the app opens): the field alone, filling the screen between the header and the
  tab bar – for placing and moving sources on a small phone. Pinch to zoom.
- **Source**: the selected source – position, motion, entry, FX sends, channel EQ.
- **Control**: everything global you touch during a set – master and booth level, scenes,
  crossfader curve, DDJ decks, panning feel (Rolloff, Blur, Everywhere · stereo) and
  View from (field turned 180° for someone at the front, per device). Tap stays on screen
  all the time (next to the master; on a phone held upright on its own row under EQ).
- **Setup**: what you set once – setup guide, phone access (QR code and PIN), mixer,
  inputs, layouts and outputs, space, panning algorithm, speaker test, controller learn,
  setup file, theme.

### Heatmap and map layers
The field shows how loud it is where, all sources summed, as a grid of glyphs like a VU meter
in 2D: · quiet, ╱, + (yellow) and ● (red, loud). Each speaker's output (the mixer's meters;
without them an estimate from faders and sends) falls off with distance (inverse square) and
behind its beam. 0 dB is 2 m in front of a speaker playing −18 dBFS; the glyphs start at −24,
−15, −9 and −3 dB. The sub is left out.

The small symbols in the field's bottom-right corner show or hide the layers: heatmap,
sources, speakers, background (grid, stage, listen point), motion (paths, rings, entry arrows),
routing (the selected source's sends), comb, source risk and measured points. The choice is kept per device.
The Cards theme adds **Glow** (the sun): off takes away the coloured, finely grained light behind the sounds, also in the
fullscreen map. Play has the same button in the corner of the room, and the two share one choice.

The last button on that toolbar puts the **map fullscreen**, to use it as a visual on a second
screen or projector: the browser's real fullscreen where it can (the map covers the page on an
iPhone), the toolbar fades and the cursor hides after 2.5 s, Esc or the same button returns.

### Phase guard and the Comb risk layer
When one source plays from two speakers at similar levels, the copies reach a listener at
different times and comb-filter (deep notches, a hollow or phasey sound). Outdoors there is no
room reverb to hide it. Control → Panning → **Phase guard** limits how far one source spreads
(all off by default).

The quick way: tap **Off / Light / Medium / Strong / Solo**. Each shows the share of the
audience area (inside the ring) that stays clean – comb notches under 6 dB – for a source anywhere on
the field, Blur 0 and 0.5, with your speakers. Pick the lightest one that is clean enough.
Light/Medium/Strong raise Focus (×2/×3/×4) with Speakers 2 and lower the Everywhere rear
(3/6/9 dB); Solo plays each source from one speaker only (always clean, but moves jump from
speaker to speaker). **Auto** (shows "→ Medium" etc.) picks for you: every preset is scored
over a point source, a half-blurred source and a stereo pair (Width 0.5) anywhere on the field and
an Everywhere source (weights 35/25/25/15 %), and that clean share is cut by up to 40 % when a
source orbiting the field jumps from speaker to speaker instead of gliding (so Solo rarely wins).
The lightest preset within 2 points of the best is picked; Setup → Speaker test → Suggestions shows
the breakdown. The knobs fine-tune it:

- **Focus** ×1–4: level differences between speakers are multiplied (×2: a speaker 5 dB down
  goes 10 dB down). Smooth, so moves still glide. The main control; start at ×2.
- **Speakers**: a source plays only from its N loudest speakers (1 = never two at once).
- **Gap**: speakers after the main pair stay at least this many dB below the loudest On its
  own a moderate Gap can make things worse: it moves the equal-level zone next to the quieter
  speakers. Watch the clean %.
- **Max send**: caps one speaker's send from one source (lowers the level if it would go over).
- **Ev rear**: Everywhere sources play the rear speakers (y < 0) this many dB lower than the
  front, so the front leads (precedence).

Total power is kept, except by Max send. A source can opt out with **Guard** in Source → Space
(e.g. an FX return that should spread). The **Comb** map layer (off by default) shades the
field red for the selected source where its two strongest arrivals are close enough in level
to cut notches: clear where it stays clean (< 3 dB), full red at 10 dB notches or deeper.
It uses the sends and the distances to the speakers, plus the measured speaker delays below. In
Setup the field always shows a phase map of the speaker layout itself in place of the level
heatmap: the comb depth averaged over a point source placed anywhere on the field (with the
phase guard), so moving a speaker or changing the guard shows at once where the audience hears
the cleanest sound.
Rule of thumb: 10 dB apart ≈ 6 dB notches, 15 dB ≈ 3 dB, 20 dB ≈ 2 dB.

Speaker **Aim** and **Beam** (Setup → Space) count in all of this: a listener outside a speaker's
beam hears it quieter, down to −12 dB straight behind it (the heatmap's model), so its copy cuts
shallower notches there. The Comb layer, the Setup phase map, the clean %, the Risk layer,
Adaptive, Guard Auto and the arrival-point checks (Is the map right?, speaker places and delays)
all use it. Beam Omni (a sub) plays the same in every direction.

**Adaptive** (next to the presets): **Manual** applies the guard the same everywhere.
**Adaptive** also raises Focus by itself where a source would comb for much of the audience,
and leaves it free elsewhere. For a grid of source places (13 × 13, a point and a half-blurred
source) it tries extra Focus up to 3 × **Protection** and keeps the smallest extra that is
within 2 % of the cleanest result, so at those places it is never worse than Manual (more Focus
is not always better: it can move the equal-level zone onto listeners). Between grid places
the extra is blended, so a moving source changes smoothly. The header shows the clean % with
Adaptive and, in brackets, the same settings by hand; the preset % are always by hand. Right
between two speakers stays risky whatever the Focus (two equal speakers stay equal): move the
source off that line or use Solo there.

The **Risk** map layer (off by default, not in Setup) shows the same thing for the source's
place instead of the listener's: red where a point source would cut notches of 6 dB or more
for a large part of the audience (from 10 %, full red at 50 %), with the guard as set now.
With the layer on, the selected source gets a red ring when it sits in a risky place and its
motion path a red band where it runs through one, so paths can be drawn around the red.

**Measure arrival** (Setup → Speaker test) measures it for real. Load the sweep
(`/sweep.wav`, a log sweep repeating every 1.5 s) on the test source's deck instead of the pink
noise and loop it, stand where you want to know, drag Listen there and tap Measure arrival. The
phone plays each speaker in turn and finds the sweep in the recording, so it gets every speaker's
arrival time (ms after the earliest), level and polarity at that spot; the first speaker is
measured again at the end to cancel clock drift. Each run is kept as a point on the field
(**Measured** layer, up to 12): ticks towards the speakers with their delay (red = inverted
polarity) and the selected source's comb depth there. A delay well above the map's distance
time means latency in that speaker (DSP) or a wrong position; the Comb layer takes it into
account.

Each point is read out in plain words under Speaker test: which speaker was heard first and
whether the map agrees, a gap bigger than the distance between two speakers allows (a delay
or DSP setting, the wrong room size or a bad run), a first arrival that isn't the loudest (a
reflection or something in the way), inverted polarity, and the comb the two loudest make
there (notch depth, first notch, spacing). Across the points it spots swapped speakers – the
far one on the map heard first and loudest – with a one-tap *Swap on the map* for a stereo
pair, and a speaker that is late by the same amount everywhere. The phone also checks its own
timing: the sweep repeats every 1.5 s, so its repeats in one recording must be exactly that far
apart; if not, the phone lost samples and the point is marked unsteady. Points that don't add
up are left out of the Comb layer.

**Is the map right?** (under the notes) checks the current map first – everything else builds
on it. It says *Confirmed* once every speaker has been the nearest in at least one usable point
and nothing needs fixing (and whether the room size was checked), *Not confirmed yet* with the
speakers still to measure next to, or what to fix. When outputs land on the wrong speakers
there are three ways out: **Fix the routing** (the map and names stay, entropymix swaps the
outputs – trim and EQ go with the output, they belong to the speaker on that cable), **Fix the
map** (the speakers move on the map to where the cables go), or swap the cables at the XR18 and
measure again. The check covers: which output really is where (decided by the levels, which no clock error touches –
arrival times only vote, and a move needs two points that agree), names that follow the places
(a stereo pair: L is the audience's left), the room size, and the points to throw away. Type
the real distance between the first two speakers (a tape is enough) and the room size follows
from it; without it the room size comes from the arrival times only when three or more good
points agree on it. A speaker that plays the same amount late everywhere is named too – a delay
setting or a wireless link in that speaker. Below it, under **Suggestions**, the phase guard advice names the lightest guard
preset that gets close to the cleanest field for this layout (Solo only when nothing else gets
far), with a *Use* button – and says first when a speaker's own delay has to go, since no
guard cancels that.

**Comb walk** measures how bad the comb is over the whole listening area instead of at a few
points. The first speaker plays the noise alone for 8 s, then every speaker at once for 20 s,
while you walk slowly around with the phone. Every second the phone takes a fine spectrum and
measures its ripple (the dip-to-peak inside each half octave, 400 Hz–5 kHz); the comb is what
all speakers together add on top of the single one (the room's own ripple). The result: the
typical extra ripple, the worst, and the share of the walk with strong comb (over +4 dB, about
a second speaker within 6 dB). It is the worst case – one sound from every speaker – so walk
again after taking a speaker's delay off or changing the layout, and compare.

**Each speaker** (under the map check): place and own delay solved together from all usable
points – arrival time = distance / speed of sound + the speaker's own delay + a per-point clock
offset, levels by distance – with the map places as a soft prior (±1 m). A delay that is the
same everywhere is told apart from a wrong place. Per speaker: how far off the map it is, its
delay against the earliest one, polarity, each with ± from the fit, and the call: OK, *move it
on the map* (one tap: *Move to the measured places*), *check its DSP delay* or *check its
polarity*. Points are judged with a found delay taken out.

**Guided round.** The small map marks where to measure: straight in front of each speaker and
one in the middle of those. Tap a numbered spot to put Listen exactly there, stand there and
Measure arrival; a spot turns to ✓ once a usable point is near it.

**Speaker delays** (under Suggestions): the XR18 has no output delay, so when a speaker plays
late the advice is for the speakers themselves – take that much off its delay setting, or add
to the others so all match. It lines them up electrically, not towards one spot.

**Second mic.** Another device can listen along – say the laptop next to the desk, at
`http://localhost:8080` (the mic needs localhost or https). In Speaker test tap *This device
listens too* on it and tap where it stands on the small map. Every arrival run started on the
phone then records on that device as well, from the same sweeps, and saves a second point at
its own place: two points per run, and a fixed one to compare with – if the laptop's times hold
still while the phone's jump, the phone is the problem, not the speakers.

**EQ from the sweeps** (also under Suggestions): each point keeps every speaker's response (2 ms
before to 80 ms after the direct sound, 1/3-octave bands from 100 Hz), averaged over the points
and compared with a gentle house curve (flat to 1 kHz, then −0.5 dB/oct). Up to four peaking
bands, mostly cuts (boosts stop at +3 dB: a dip is often a comb or a room null), shown as a
before/after curve. *Apply EQ* writes them into the output's EQ on the XR18 (after the
speaker model's own bands, all 6 bands are set) and keeps them in the layout; *Remove EQ*
sets it flat. Main L/R share one EQ on the XR18, so they get one correction from both. EQ
evens out the tone; it can't remove comb notches, which move with every step.

### Play (`/play`)
`http://localhost:8080/play` (or **Play** in the header) is for playing: take a sound in the room, move it, let go.

- **The room.** Drag a sound and it follows your hand. Press on empty floor to move the picked sound from
  afar, so your finger doesn't cover it. Two fingers move two sounds. A thread shows the way home.
- **Let go: Home / Stay / Loop.** Home glides back (also when the page or the network goes away), Stay leaves
  it there, Loop repeats what your hand did until Hold or Home.
- **The panel** is the picked sound's, in its colour. **Hold** stops it where it is, **Home** brings it back;
  neither ever touches level, mute or EQ. Orbit, Arc, Sweep and Bloom come home by themselves. Another move
  can take over from a running one, and Size and Width can be turned on the way.
- **Your own moves.** What your hand did appears as a button: play it again on any sound, once or in a loop,
  and Keep up to six.
- **How long, and when.** Bars when the tempo is known, seconds when it isn't. *Start on the 1* waits for the
  next bar, once you have tapped **The 1** on a first beat; entropymix never guesses it, and forgets it when
  the deck stops or the track changes.
- **The bar for all sounds**: Hold all, All home, tempo, The 1, master and mute (tap twice). On a touch screen
  **Hold all** and **All home** are on the right, and **Master** shows the level; tap it to open the slider and *Mute all* over the room. They shut on a press elsewhere, Esc,
  × or after 8 seconds, so neither is hit by accident.
- **Lock** (the show lock) refuses everything but playing, on every device: setup, routing, inputs, test
  sounds. While it is on, a mixer that comes back after a cut gets only our sounds' places and the master, and
  a Mixxx deck that goes missing is silent. Tap twice to unlock.
- The dots are where the sound really is, not where it was asked to go. If the mixer stops answering they
  stand still and dashed.

Keys: 1–8 pick, Q Orbit, W Arc, E Sweep, D Bloom, F Throw (FX), A Out / In, G the newest own move, Z–N kept
ones, Space Hold (Shift: all), R Home (Shift+R twice: all), L what letting go does, T tap tempo, Enter The 1.
The earlier Play view, with a row of buttons per deck, is still at `/live`.

### Compact view (a side column next to Mixxx)
For one screen shared with Mixxx: Mixxx takes about 4/5 of the width and entropymix the
narrow column at the side. A browser window up to 560 px wide on a laptop/desktop opens in
the compact view by itself; the ▯ button in the header switches to it in any window, and
the ⤢ button in the compact view goes back (the choice is remembered per browser).
`http://localhost:8080/?compact` opens it directly.

Map, Decks and Presets each have − / + for their size (smallest = hidden), so the
column fits the screen; the sizes are kept per browser.

- **Map**: the field in miniature with the same layers as the big one, minus the heatmap
  (it would clutter the small map). Tap a sound to pick
  it, drag it to move it. A ring round a sound shows a running In / Out.
- **Decks**: small = chips with a little upright meter; middle = rows with what each deck
  is doing (blank when nothing) and a meter across the row; tap a row to open it
  (tap again to close) with its own **Vol** (its fader), **FX** send and **Width** sliders,
  all closed to begin with; large = every deck open (with several FX returns, the header picks which one the FX sliders feed). × ends a running In / Out at once. A speaker-off mark shows a muted deck (in the
  accent colour) or one whose fader is down (−60 dB or lower). The layers button in the Decks header opens
  the map's show / hide toggles (sources, speakers, background, motion, routing); closed
  by default.
- **Presets** (also the first tab of the full view: Presets / Source / Control / Setup, where all the
  steps show at once and keep their choices, so you just change one and press Go; the Source
  tab shows the preset or motion running on the picked deck, with a Stop) go one tap per step, apart from the decks' own settings: *In*, *Out* or
  *Move* → where from / to (Stage, Behind, Left, Right, Spiral – 1.5 turns round the room –
  or Bloom, growing where it is) or which motion (Still, Drift, Orbit, Sway, Spin,
  Figure 8) → pace (16–512 beats on the Tap tempo: the whole In / Out, or one lap) → size
  (25–100 %: how far it travels, or how wide it moves) → for In / Out the **Away level**,
  how loud the sound is while it is away – where an Out ends and an In starts (Off = silent,
  −24, −12, −6 dB: Out to −12 dB pushes a deck into the background) → how it
  starts (Now = at once; Bar, 4 bars, 8 bars = it starts moving at Go and eases in over that
  whole length, fully under way on a bar line of the Tap tempo clock) → the deck.
  The Presets header names the step you are on.
  *Fader* ties the In / Out path to the deck's line fader and stays until stopped: fader
  down = at the far point (Stage, Behind, Left, Right, Spiral, Bloom), fader up (0 dB) = home, so
  bringing the fader up flies the sound in (and the crossfader counts too). Steps: where
  from → size → start → deck. The fader itself sets the level.
  Each choice carries a rough real-world value: seconds at the tapped tempo, metres in this
  room (from `size_m`), and how loud the Away level feels (−10 dB ≈ half as loud).
  The picked deck is chosen already (tap another to change it); **Go** at the right does
  it: the button runs off, a short line confirms what started on which deck, and the flow
  starts over. The short lines underneath show the
  choices so far; tap one to go back to that step. Nothing shows as chosen until it is
  tapped in this round. Below them is what is running now:
  each deck's In / Out or motion and pace, a grey bar behind the row filling with the
  In / Out or the current lap, and × to stop it where it is: the sound keeps its place
  and level (a stopped In / Out shows *Held* on the deck; its × there takes it home at full
  level). Turning a motion off by hand also leaves the source where the motion had it. A
  finished In / Out drops off the list.

  In starts at the far end and arrives at the sound's place; Out goes there and stays out
  (OUT on the field) until In. In / Out only scales the sound's speaker sends: the channel
  fader stays where the DJ left it (so a sub fed from Main L/R by the "sub on Main" presets
  keeps playing it). Not saved: after a restart every sound is in.

## FX returns as sources (moving reverb and delay)
**Setup → Inputs → Add FX return** puts one of the XR18's four effects on the field as
a source of its own: place the reverb behind the audience, let a delay orbit, send it
Everywhere. Choose the effect itself in X-Air Edit (FX 1–4). Inputs feed it with their
**FX sends** (Source panel). FX sends are always EntropyMix's: on connect every input's
FX sends are set from EntropyMix (off until turned up), inserts are switched off and FX
returns not on the field are muted, so nothing left on the mixer from earlier use leaks in. The return's level and mute are in its speaker sends (its
fader on the mixer stays at 0 dB), it never goes to the sub, and it is not routed to
Main L/R. A reverb that comes from somewhere else than the dry sound also makes the
speakers play less of the same signal – useful outdoors (see *About phase*).

## Everywhere, glide and gestures

Most of the time every source plays over the whole area, and now and then one is panned to a side or sent off into a corner. EntropyMix treats that as two states:

- **Everywhere**: the source plays from every speaker. On the field it becomes a lane on the rim, drawn in its own line style, and its number sits in the centre. Stereo sources keep their image: left-side speakers play L and right-side speakers R (Control → Panning → Everywhere · stereo). *Wide* alternates L/R around the ring for a diffuse, enveloping sound; *Mono* sends the same sum everywhere and has the most comb filtering.
- **Placed**: the source plays where its area is, filled with its pattern.

Gestures (touch first, no hover needed):
- Drag a source's number out of the centre: it leaves Everywhere and plays where you drop it.
- Drag any source into the centre circle (it lights up orange) and let go: it goes back to Everywhere. Its last place is kept for the next pull-out.
- Double-tap a source: Everywhere on/off. The source panel has an Everywhere button too.
- **Glide** (Space knobs, off – 2 min, default 3 s): how long a source takes to get where you send it – when you drag it, turn Everywhere on/off, double-tap or recall a scene. While it travels, a ghost with its number shows where it is going and a dashed line leads there. With Glide off a dragged source follows the finger directly.

**About phase:** when the same signal comes from several speakers at different distances, comb filtering happens; outdoors, with no room reverb to smear it, it is easier to hear. *Stereo* and *Wide* send each channel to half of the speakers; *Mono* to all of them. Turning off Everywhere on fill speakers, keeping bass in the sub and placing sources (fewer speakers each) all help. Decorrelation is on the roadmap.

## Tuning the speakers (speaker test)

**Four steps**: Speaker test reads top to bottom as *1 Measure* (what you can do: hear each
speaker, Levels, Arrival, Comb walk, each with how long it takes), *2 Measurements* (what was
measured, each point with its ×), *3 Results* (what the measurements say: is the map right,
each speaker, levels, comb) and *4 What to do* (one "Next:" line, the fixes and suggestions,
and **Done so far**). While a measurement runs it shows the time left; the Comb walk has
*20 s more* (a big area; up to 270 s, the mixer's test stops itself at 300 s) and *Done*
(ends the walk once it has 8 s with all speakers). On the phone the turned measuring screen
ends with a big *Done · see the results*.

**Where it stands**: the top of Speaker test lists the checks a setup needs (speakers,
routing, map, polarity, delays, levels) and the optional ones (EQ, phase guard), each green,
yellow, red or open, and says *Ready to play* – with *no further changes recommended* when
nothing optional is worth trying. No overall score. Fixes and suggestions wait for 2 usable
arrival points, so one odd measurement can't move anything. *Try trims* puts the measured
trims on B of an A / B: Balance levels again while on B, then Keep (writes them) or Back.

**History and versions**: a new point at the same spot keeps the old one as *Earlier here*
(the last 24, not used in the results); ⟳ on a point is *Repeat here*. While an A / B is on,
every measurement is tagged with its side, and the A / B card shows A against B with a
verdict (*Keep B*, *Restore A*, *Measure again*). Each of the last 10 fixes in Done so far has
*Restore*: trims, room EQ, the map, the outputs and the phase guard go back as they were
before it (a speaker moved by hand stays where it is). On the phone, Check positions ends
with *Next position* (the next guided spot, on a small map), *Repeat here* and *Show details*.

**How far**: *Quick check* (1–2 min: Check positions at the Listen point, Balance levels,
only clear faults), *Guided* (the default: the guided round, fixes one at a time) or
*Advanced* (everything open: second mic, all details). **In order of importance** lists what
the measurements found, P0 (nothing plays right) to P3 (fine-tuning), each with how sure it
is, what it does, what it can cost and what checks it; *Next* follows the list, after any
point that needs measuring again. **Walk & listen – Like a deck** plays the test source
through the spatial engine (its own place, spread, guard and Everywhere; test bus -1), so a
phase guard A / B is judged the way a deck sounds; *All at once* is the worst case.

**Done so far – checking each fix**: every fix (Fix the map / routing, Move to the measured
places, Apply trims, Keep on an A / B of the guard or the EQ) is logged with the numbers
before it and the measurement that checks it. Arrival points made after the fix decide the
map and the EQ, the next Levels run decides the trims, the next Comb walk decides the guard.
Each row says *Check: …* until then and *Checked: before → after* once measured again.
The list (`meas_log`) is saved with the layout and goes along in an exported setup.

**Where you stand**: Speaker test has a small map of the speakers (also on the phone, where
the field is on its own tab). Tap or drag it to where you stand – that is the Listen point the
measurements are made and saved at. Measured points are listed under it; × deletes one that
went wrong.

**Sound from this computer** (default on a Mac): entropymix plays the pink noise – and the
sweep for Measure arrival – itself, with macOS's own `afplay`, into the test source's USB
channels (USB n → channel n, as with Mixxx decks over USB). While it plays, the Mac's sound
output is switched to the XR18 (found by name over CoreAudio) and switched back afterwards;
Mixxx keeps its own device. With no XR18 connected over USB nothing plays – never the Mac's
own speakers. The test source plays at 0 dB and unmuted during the test, whatever its fader
says. A measured output less than 10 dB above the room is dropped (no sound reached it), so
Apply trims never levels speakers to background noise. **A deck** is the old way: play
`/pinknoise.wav` or `/sweep.wav` on the deck yourself.

Setup has a **Speaker test** section at the top, and the field shows a **LISTEN** point: the average audience spot. Drag it to where most of the audience will stand.

1. Play pink noise on one source (e.g. `http://<computer>:8080/pinknoise.wav` on a Mixxx deck, or a phone into its channel) and pick that source in Speaker test.
2. Press **Test**. The noise now plays from one output at a time. Tap a speaker on the field (or a row) to move it. The level follows that source's fader. Leaving Setup stops the test.
3. **Measure with this phone**: stand at the LISTEN point with the phone at ear height. EntropyMix measures the room first, then each output for about 4 s, and shows the levels. **Apply trims** turns the louder speakers down to match the quietest. Trims can also be typed in by hand.

The phone mic needs https, so EntropyMix also serves `https://<computer-ip>:8443` with a self-signed certificate (created in `local/` on first start). Open that on the phone and accept the warning once. The mic measures 150 Hz–8 kHz, where phone mics are reliable. The sub is measured on its own band, but its trim is not set automatically: set the sub by ear or with an SPL meter. The booth output is skipped.

Trims on Main L/R are applied in the channel sends, because the pair shares one fader.

## Mixers and how many speakers

Each speaker needs its own bus with per-channel send levels:

| `[mixer] model` | Mixers | Speaker buses | Channels | Connection | Status |
|---|---|---|---|---|---|
| `xr18` | XR18, X18, XR16, XR12 | 6 + Main L/R (8) | 16 | OSC, UDP 10024, found automatically | connected to a real XR18, full gig test pending |
| `x32` | X32, M32 (Compact, Producer, Rack) | 16 | 32 | OSC, UDP 10023, found automatically | simulator only |
| `wing` | WING, WING Compact, WING Rack | 16 | 40 | WING OSC, UDP 2223, found automatically (UDP 2222) | simulator only |
| `ui24r` / `ui16` / `ui12` | Soundcraft Ui24R / Ui16 / Ui12 | 8 / 4 / 2 aux outputs | 22 / 12 / 8 | the Ui's WebSocket (port 80); give `ip` – `auto` tries the Ui hotspot 10.10.1.1 | simulator only |

Set the model in `config.toml`. What works where:

- **XR18:** everything – presets, *Configure XR18* (routing, links, taps, names), meters,
  master mute, EQ and filter, trim, cue, names and colours.
- **X32/M32:** sends, faders, mutes, EQ, cue, names and colours. Set the speaker buses to
  post-fader and route them to outputs on the console.
- **WING:** sends, faders, mutes, cue, EQ (low shelf / band 2 / high shelf) and the filter
  knob (low cut / high cut), names and colours. *Configure WING* sets the speaker sends
  to post-fader and on, names and unmutes the buses; route the buses to outputs on the
  WING. No meters (WING sends them only over its native protocol). The colour mapping is
  a best guess.
- **Soundcraft Ui:** aux sends, faders, mutes, solo, names. *Configure* sets the aux sends
  to post-fader and unmuted, names and unmutes the auxes; patch the auxes to outputs in
  the Ui settings. No EQ, colours or meters yet. The Ui has no network discovery, so
  set its IP.

The WING and Soundcraft drivers live in `entropymix/drivers.py`: they translate the
engine's messages into each mixer's own protocol and back. Simulators for testing:
`tools/fake_wing.py` and `tools/fake_ui.py`.

## Configuration

`config.toml` rarely needs changes – everything else is set in the browser.

```toml
[mixer]
model = "xr18"   # "x32", "wing", "ui24r", "ui16", "ui12"
ip = "auto"      # or a fixed address, e.g. "192.168.1.1"

[web]
pin = ""         # set one on shared Wi-Fi (see Reliability and safety)
```

A mixer chosen in Setup → Mixer → *Connected to* overrides `ip`.

Other sections: default speakers, panning (incl. `main_pan_law`), web ports and host,
X-Touch port name and default inputs. Settings changed in the browser are saved to
`layout.json` / `inputs.json` / `live.json` and take precedence.

## Reliability and safety

- **Mixer check:** on connecting, EntropyMix asks the XR18 whether the source channels or
  the buses are linked and whether the speaker sends are post-fader. Linked channels copy
  each other's sends (a stereo source spreads to every speaker and send levels flicker);
  pre-fader sends ignore the faders. Either shows a notice; *Configure* fixes it, and
  after Configure anything that didn't arrive is sent again.
- **Output budget:** Setup → Mixer shows one line with where every output goes
  (speakers, sub, booth, spare). When two jobs share an output, Main L/R are both speakers
  and the sub's feed, or the preset's AUX routing leaves a speaker's bus without a jack,
  it names the clash and *Configure* waits: it never sends half a layout. *Nearest that
  fits* offers the closest setups this mixer can play (for example 8 speakers + sub +
  booth on an XR18 → 6 speakers + sub + booth, 7 + sub, 7 + booth or 8 alone); picking one
  keeps the first speakers' places and names and hands out the outputs again.
- **Nothing left playing in the background:** *Configure XR18* sets the whole mixer, not
  only the source channels. Channels 1–16, the aux input and FX returns that no source uses
  are muted, taken off Main L/R and their bus and FX sends closed, so a cable left plugged
  in can't leak into the speakers or a sub fed from Main. The source strips lose sends to
  spare buses and leave DCAs and mute groups. Once configured, this runs again on every
  reconnect and when the inputs change; a source moved onto a closed channel unmutes it.
- **Pacing:** messages go out at most ~1000 per second (bursts of 40 at once), so a big
  burst such as Configure doesn't overflow the mixer.
- **Lost packets:** OSC runs over UDP, which can drop packets on Wi-Fi. EntropyMix sends
  only changes, so every send level, fader and pan is also re-sent once every 2 s – a
  lost "level 0" can't leave a source stuck in a speaker.
- **Restarts:** positions, levels, EQ, trim, filter, master and crossfader are saved to
  `live.json` a moment after they change (and on Ctrl+C) and restored at start.
- **The mixer's own settings:** trim (preamp), EQ and the filter are sent to the mixer
  only after you have used them in EntropyMix (or a scene / `live.json` has them).
  Connecting never resets a preamp gain or EQ that was set on the mixer.
- **Files:** `scenes.json`, `layout.json`, `inputs.json` and `live.json` are written
  atomically (temp file + rename). A file that can't be read is moved aside as
  `name.corrupt-<time>` and logged, so the next save can't overwrite it.
- **Access:** by default anyone on the network can open the controls – fine on your own
  network. On shared or festival Wi-Fi set a PIN in **Setup → Phone** (4–8 digits, saved
  in `local/pin.json`, which wins over `config.toml`). The QR code there then carries the
  PIN, so a phone that scans it connects without typing. Or set it in `config.toml`:
  ```toml
  [web]
  pin = "2580"          # asked once per device
  # host = "127.0.0.1"  # or: only this computer
  ```
  The log warns at start when no PIN is set. Each device types the PIN once, in the full view or in
  Play. After five wrong ones an address may try once in 10 seconds. Forgotten: remove it or set a new
  one in Setup → Phone on a device that is let in, or delete `local/pin.json` and restart.

## Checking a new mixer

Only the XR18 has been connected for real so far; X32, WING and the Soundcraft Ui are
simulator-tested. Before a gig on a new mixer (or the first 8-speaker XR18 gig), check
with the mixer's own app open next to EntropyMix:

1. **Connection:** Setup shows *Online*, the right model, name and IP.
2. **Sends:** place one source in a corner – only that speaker's bus send goes up in the
   mixer's app; drag it across and watch the levels follow.
3. **Feedback:** move a channel fader in the mixer's app – the EntropyMix fader follows
   (not in Main L/R mode).
4. **Names and colours** on the channels match EntropyMix (WING colours are a guess).
5. **Mute and master mute** silence what they should; unmute brings back the same level.
6. **Meters** (XR18): each speaker ring shows its own speaker – if not, adjust
   `XAIR_METER_BUS0` in `entropymix/xair.py`.
7. **Main L/R pan law** (8-speaker mode): Setup → Speaker test on *Main L*; with a
   source in the centre between L and R, measure L with the phone, then compare with
   one speaker alone. About −3 dB = `power`, −6 dB = `linear`, 0 dB = `balance`.

## Roadmap

See [ROADMAP.md](ROADMAP.md): delay/polarity measurement with the phone, per-speaker
delay fields, XR18 FX tests for outdoor gigs, and later a Live / Max for Live engine
(Envelop for Live, IRCAM Spat 5) with EntropyMix as the controller.

## No mixer: this computer plays the sound (stereo)

Without a digital mixer entropymix can make the sound itself. On the setup guide's first step
answer *How does the sound reach the speakers?* with **This computer** (or pick it in Setup →
Mixer). The guide's later steps follow that answer and the gear you tap (no mixer: no mixer
or cable steps; no controller: cue and controller steps are left out). Nothing
else is needed: the computer's own output (built-in speakers, headphone jack) becomes
speakers **L** and **R**, and every source is panned between them with the same engine that
drives a mixer – place, Blur, motion, glides, presets, scenes, the crossfader and the DDJ
faders all work. Your rig's speaker layout is kept and comes back when you pick a mixer again.

- **Each deck its own sound:** on every deck's row (Setup → Mixer, the guide's Music step, or
  the Source tab → Sound) pick what it plays, independently of the other decks:
  - *Mixxx* – Mixxx's deck through the free virtual cable **BlackHole 16ch** (44100 Hz in Audio
    MIDI Setup; in Mixxx send Deck 1–4 → BlackHole 1–2 … 7–8, like the XR18's USB 1–8). Until
    BlackHole is installed such a deck plays its sample.
  - *Sample* – a file loaded straight onto the deck (*Play file*: any format the browser can
    play, up to 10 min, looped; kept in `local/loops/`; loading picks *Sample* for that deck), or
    a built-in loop on decks 1–4 (beat, bass, pad, percussion at 124 BPM). It runs at its file's
    tempo (guessed when loaded, exact for loops of whole bars); Mixxx's decks keep Mixxx's tempo.
  - *Mac input* – the built-in mic or line in (use headphones: the laptop speakers feed back into
    the mic). macOS asks once for microphone access for Terminal / Python.
  The choices are kept in `local/loops/decks.json`.
- **Mixxx check:** with *Mixxx*, the box shows whether BlackHole is found, each deck's signal,
  whether Mixxx sends its tempo, and dropouts.
- **Volume:** the master starts at −12 dB when this computer takes over (the rig's master comes
  back with its layout); the guide's Music and Test steps have a Master slider.
- **Layouts:** *Stereo pair* (any two speakers), *MacBook speakers* (the laptop's own pair,
  desk-sized area) and *Headphones* (left ear / right ear, you in the middle: left on the map is
  the left ear; front, back and distance only change the level – there is no room, so no beam
  or comb effects; Bluetooth adds ~0.2 s). Taking over picks the one that fits the output's
  name, and the Mixer box offers a switch when the output changes (e.g. headphones plugged in).
- **Speakers on:** the system output, or any sound device in the list. A device with four or
  more outputs (a USB interface, a CM6206-type 7.1 USB card) plays four speakers: pick
  **4 speakers (4-output device)**. Output *k* always plays AUX *k*.
- **Speaker test:** the pink noise and the arrival sweep are made by entropymix and go straight
  into the test source – nothing to play first.
- **Cue:** Mixxx's headphones need a sound card of their own (DDJ-SB: channels 3–4).
- **Visual only:** a third *Sound from* choice. entropymix listens to the computer's sound and
  only draws it – nothing plays from entropymix. The sound is split into four decks: Deck 1 =
  bass, Deck 2 = mids, Deck 3 = highs, Deck 4 = everything, each with its own automatic level
  (quiet sound fills the map too). The beat is found from the sound, so synced motion follows the
  music without Mixxx or Tap. To feed the Mac's own sound (Spotify, a browser, any app): install
  **BlackHole 2ch**, make a *Multi-Output Device* in Audio MIDI Setup (your speakers or headphones
  first, plus BlackHole) and pick it as the Mac's sound output; you hear the music as before.
  Without BlackHole the microphone listens. **Start the visual** turns the heatmap on, gives each
  deck its own synced Continuous motion (bass orbits, mids a figure 8, highs drift, everything a wide orbit the
  other way) and puts the map fullscreen. `[local] visual_input` picks another input by name.
- **Reverb and delay:** FX returns work like on the XR18, made by this computer (pedalboard,
  Spotify's audio library – `requirements-audio.txt`). FX 1 = Hall, FX 2 = Stereo Delay,
  FX 3 = Plate, FX 4 = Room; the presets (Room, Hall, Plate, Delay, Dub echo), Amount and the
  delay time in beats set them. Add one in Setup → Inputs or the guide's Music step: it is a ball
  you place and move (Throw works), and each deck feeds it with its FX send knob.
- **Not here yet:** EQ and filters, preamps, Audio Unit plug-ins – those need a mixer (or later work).

Install once: `.venv/bin/pip install -r requirements-audio.txt` (numpy + sounddevice;
`./start.sh` does it). The sound runs in its own process with a watchdog; a 256-sample block
adds about 6 ms, BlackHole's buffer about 17 ms. `[local]` in config.toml has the defaults.
Code: `entropymix/localaudio.py`.

## Testing without a mixer

The quickest way: pick **Demo mixer** in Setup → Mixer (or in the setup guide's mixer step,
"Try the demo mixer"). It is an XR18 simulated inside EntropyMix, so nothing else needs to run:
the decks "play" (a 124 BPM pulse, breakdowns, decks that get louder and quieter in turn) and the
speaker, FX and Main meters follow what EntropyMix sends, so meters, the heatmap and the rays
can be tried without hardware. No sound. Automatic search never picks it; it stays selected
until you pick another mixer (or `ip = "demo"` in config.toml). See `entropymix/demo.py`.

For the network side (OSC, other mixer models), the separate simulators:

```bash
python tools/fake_xr18.py          # XR18 simulator on 127.0.0.1:10024 (also sends meters)
python tools/fake_wing.py          # WING simulator (UDP 2222/2223)    – model = "wing"
python tools/fake_ui.py 8099       # Soundcraft Ui simulator (WebSocket) – model = "ui24r", port = 8099
# set ip = "127.0.0.1" in config.toml (or run fake_xr18 with --any to test "auto")
./start.sh
python -m pytest tests             # unit tests
```

## Technical notes

The XR18 is connected and in use; see *Checking a new mixer* for what to verify on
other mixers. Details worth knowing:
- *Configure XR18* sets the routing and sends (X-Air Edit shows the result).
- Cue (`/-stat/solosw/NN`) lights the solo, Trim (`/headamp/NN/gain`) moves the preamp
  (only once Trim has been used in EntropyMix).
- **Message rate:** one moving stereo source sends about 240 OSC messages per second,
  plus the 2-second refresh of every send value (about 50 messages per second).
  If the XR18 struggles with many moving sources, lower `TICK_HZ` in
  `entropymix/engine.py` from 30 to 20.
- **Latency:** fader, mute, crossfader and position changes are sent immediately
  (well under 1 ms in the program, coalesced to at most ~60 updates/s per source);
  the rest is the network. Use a cable to the XR18 for DJ-style playing; Wi-Fi adds jitter.
- X-Touch scribble strip colours use a community-documented sysex.
- **Meters** come from `/meters/1` (X Air). The order of buses in that list follows
  Behringer's document; if a speaker ring shows another speaker's level, the index in
  `entropymix/xair.py` (`XAIR_METER_BUS0`) needs adjusting.
- **Master mute** uses `/bus/N/mix/on` and `/lr/mix/on`.

## Project layout

```
entropymix/xair.py      OSC connection (X Air / X32), mixer profiles, value conversions, discovery
entropymix/drivers.py   WING and Soundcraft Ui drivers (translate to their own protocols)
entropymix/presets.py   XR18 mixer presets, local presets loader, .scn export
entropymix/spatial.py   panning (DBAP, VBAP) and speaker layouts
entropymix/model.py     sources, parameters, motion, entry autopan
entropymix/engine.py    state, send levels, mixer feedback, crossfader, scenes, setup
entropymix/web.py       HTTP + WebSocket
entropymix/static/      browser UI (index.html, PWA manifest, service worker, icons)
entropymix/xtouch.py    X-Touch (Mackie Control)
entropymix/ddj.py       Pioneer DDJ-SB next to Mixxx (faders, crossfader, deck switch)
presets/                XR18 routing as .scn files for X-Air Edit
local.example/          example of own presets (copy to local/, which git ignores)
tools/fake_xr18.py      mixer simulator (also fake_wing.py, fake_ui.py); the built-in one is entropymix/demo.py
start.sh                one-command install and start
ROADMAP.md              what's next (measurement, Live/Max engine, decorrelation)
```

## Credits

Icons: [Lucide](https://lucide.dev) (ISC licence), embedded in the page as an SVG sprite so the UI works offline. Add icons with `tools/build_icons.py`.
Fonts: [Inter](https://rsms.me/inter/), [Work Sans](https://github.com/weiweihuanghuang/Work-Sans) and [Archivo](https://github.com/Omnibus-Type/Archivo) (SIL Open Font License 1.1), bundled in `entropymix/static/fonts` via Fontsource.
