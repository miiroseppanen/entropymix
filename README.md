# EntropyMix

A spatial mixer for the **Behringer XR18** (and X32/M32). Place your speakers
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
   The dot top-left turns orange when the mixer is found (it is found automatically).
4. **Set up the mixer:** a banner appears – open **Setup**, pick a mixer preset and
   press **Configure XR18**. This sets the AUX routing, post-fader sends, unlinks
   the channels and names the buses. Nothing needs to be done in X-Air Edit.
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
Don't move the channel faders in X-Air Edit while it runs. (The pan law is assumed to
be constant power; to be confirmed on a real XR18.) If you run a sub through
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
  crossfader, with its own level (Setup → Mixer → Booth) that the master doesn't move.

Local presets appear in Setup → Mixer marked with ★.

Prefer X-Air Edit? The same routing is in `presets/*.scn` (and **Setup → .scn ↓**
downloads the current one). The .scn files contain the AUX routing only; channel
links and post-fader sends are set by EntropyMix when it connects.

## Using it

### The field
- **Sources are balls.** For a stereo source the radius is its width and L/R sit on
  the edge. Drag the ball to move it, drag the **■ handle** on the edge to change size
  and rotation, double-tap to centre. A second finger on a stereo source sets width
  and rotation.
- **Level is visible:** the core always has the channel colour; glow and ring get
  stronger with level (fader × crossfader). Silent sources show a faint dashed ring
  and the reason: **MUTED**, **OFF** (fader down) or **XF** (crossfaded out).
- **Speakers** show a ring that fills with how much of the selected source plays there.

### Channel strips and crossfader
- Faders use the XR18 scale (0 dB at 75 %) and scale with the number of sources.
- **EQ · Mute** opens High/Mid/Low knobs and Mute on every strip. Closed strips still
  show mute (MUTED) and which EQ bands / filter are active.
- **Crossfader:** `A ▾` and `B ▾` at its ends choose which sources are on each side
  (unticked = Thru, not affected) and the curve – *Smooth* (constant power),
  *Dipless* or *Cut*. Double-tap centres it. It works on the send levels, so the
  mixer's faders don't move.

### Source panel (right side / Source tab)
- **Space:** Width, Rotate, Spread.
- **Motion:** Orbit, Spin, Drift, Swing with Rate and Size.
- **Entry (autopan):** pick an entry point (drag it, or *Pick point* and tap). With
  *Autopan* on, the fader drives the space: fader down – the sound gathers into the
  entry point and vanishes; fader up – it travels to its position and blooms wider,
  fullest at the very top (*Bloom*). The crossfader drives it too. The animated
  dashed line shows the direction.
- **Channel** (fold-out): Filter (one knob: left low-pass, right high-pass), High,
  Mid, Low, Trim, Mute and *EQ flat*.

Knobs: drag up/down, shift for fine, double-tap to reset, mouse wheel works too.

### Setup
- **Mixer:** presets and *Configure XR18* (see above).
- **Inputs:** 1–8 sources, each a stereo pair or a mono channel.
- **Panning:**
  - **DBAP** (default) – level from the distance to each speaker. No sweet spot,
    works with any layout; best when the audience is inside the ring. *Rolloff* is the
    drop per doubling of distance (6 dB natural, 9–12 dB sharper), *Blur* softens the
    sound right at a speaker.
  - **VBAP** – direction from the centre, between the two nearest speakers.
- **Layouts:** Square, Diamond, Stereo + rear, 5.0, Hexagon, Octagon.
- **Outputs:** name, bus and position of each speaker (drag them on the field).

Layouts and inputs are saved to `layout.json` and `inputs.json`, so you can keep one
per venue. **Scenes** (top bar) store positions, motion, entry and EQ; *Recall* never
changes fader levels, so switching scenes during a show won't jump in volume.

### Phone and small tablet
Below 900 px width the UI becomes app-like: the field on top and tabs at the bottom –
**Mix**, **Source**, **Setup**, **Scenes**. In Safari, *Share → Add to Home Screen*
opens it full screen. The theme (dark default / light) is under ◐ or Scenes.

### Behringer X-Touch
Start the X-Touch in **MC mode** (hold CH1 SELECT while powering on, choose MC, USB).
EntropyMix finds it automatically, also when plugged in later.

| Control | Function |
|---|---|
| Faders 1–8 | source faders (motorised, follow changes from anywhere) |
| Master fader | master (speaker buses + sub) |
| V-Pots | parameter chosen with the assign buttons; push = reset |
| TRACK / SEND / PAN / PLUG-IN / EQ / INST | X / Y / width / rotation / filter / motion rate |
| REC | motion on/off |
| SOLO / MUTE | cue / mute |
| BANK ◀ ▶ | sources 9–16 |
| Jog wheel | crossfader |

The scribble strips show the source name, the value being edited and the source
colour (the X-Touch colours match the UI).

## Everywhere, glide and gestures

Most of the time every source plays over the whole area, and now and then one is panned to a side or sent off into a corner. EntropyMix treats that as two states:

- **Everywhere**: the source plays from every speaker. On the field it becomes a lane on the rim, drawn in its own line style, and its number sits in the centre. Stereo sources keep their image: left-side speakers play L and right-side speakers R (Speakers → Everywhere · stereo). *Wide* alternates L/R around the ring for a diffuse, enveloping sound; *Mono* sends the same sum everywhere and has the most comb filtering.
- **Placed**: the source plays where its area is, filled with its pattern.

Gestures (touch first, no hover needed):
- Drag a source's number out of the centre: it leaves Everywhere and plays where you drop it.
- Drag any source into the centre circle (it lights up orange) and let go: it goes back to Everywhere. Its last place is kept for the next pull-out.
- Double-tap a source: Everywhere on/off. The source panel has an Everywhere button too.
- **Glide** (Space knobs, 0–20 s, default 3 s): how long Everywhere on/off, double-tap and scene recalls take to move. Dragging always follows the finger directly.

## Tuning the speakers (speaker test)

Setup has a **Speaker test** section at the top, and the field shows a **LISTEN** point: the average audience spot. Drag it to where most of the audience will stand.

1. Play pink noise on one source (e.g. from a phone or laptop into its channel) and pick that source in Speaker test.
2. Press **Test**. The noise now plays from one output at a time. Tap a speaker on the field (or a row) to move it. The level follows that source's fader. Leaving Setup stops the test.
3. **Measure with this phone**: stand at the LISTEN point with the phone at ear height. EntropyMix measures the room first, then each output for about 4 s, and shows the levels. **Apply trims** turns the louder speakers down to match the quietest. Trims can also be typed in by hand.

The phone mic needs https, so EntropyMix also serves `https://<computer-ip>:8443` with a self-signed certificate (created in `local/` on first start). Open that on the phone and accept the warning once. The mic measures 150 Hz–8 kHz, where phone mics are reliable. The sub is measured on its own band, but its trim is not set automatically: set the sub by ear or with an SPL meter. The booth output is skipped.

Trims on Main L/R are applied in the channel sends, because the pair shares one fader.

## Mixers and how many speakers

Each speaker needs its own bus with per-channel send levels:

| `[mixer] model` | Mixers | Buses | Speakers (with sub) | OSC port |
|---|---|---|---|---|
| `xr18` | XR18, X18, XR16, XR12 | 6 + Main L/R | 8 (8 with sub through 7–8) | 10024 |
| `x32` | X32, M32 (Compact, Producer, Rack) | 16 | 16 (15) | 10023 |

Set the model in `config.toml`. More than eight speakers need an X32/M32. The X32
profile uses the same OSC messages with X32 addressing (`/bus/01`, `/headamp/000`)
and has not yet been tested on a real console; on X32, set the speaker buses to
post-fader and route them to outputs on the console.

## Configuration

`config.toml` rarely needs changes – everything else is set in the browser.

```toml
[mixer]
model = "xr18"   # or "x32"
ip = "auto"      # or a fixed address, e.g. "192.168.1.1"
```

Other sections: default speakers, panning, web port, X-Touch port name and default
inputs. Settings changed in the browser are saved to `layout.json` / `inputs.json`
and take precedence.

## Testing without a mixer

```bash
python tools/fake_xr18.py          # simulator on 127.0.0.1:10024
# set ip = "127.0.0.1" in config.toml (or run the simulator with --any to test "auto")
./start.sh
python -m pytest tests             # unit tests
```

## Notes for the first test with a real XR18

Tested against the simulator only. Worth checking:
- *Configure XR18* sets the routing and sends as expected (X-Air Edit shows the result).
- Cue (`/-stat/solosw/NN`) lights the solo, Trim (`/headamp/NN/gain`) moves the preamp.
- **Message rate:** one moving stereo source sends about 240 OSC messages per second.
  If the XR18 struggles with many moving sources, lower `TICK_HZ` in
  `entropymix/engine.py` from 30 to 20.
- **Latency:** fader, mute, crossfader and position changes are sent immediately
  (well under 1 ms in the program, coalesced to at most ~60 updates/s per source);
  the rest is the network. Use a cable to the XR18 for DJ-style playing; Wi-Fi adds jitter.
- X-Touch scribble strip colours use a community-documented sysex.

## Project layout

```
entropymix/xair.py      OSC connection, mixer profiles, value conversions, auto-discovery
entropymix/presets.py   XR18 mixer presets, local presets loader, .scn export
entropymix/spatial.py   panning (DBAP, VBAP) and speaker layouts
entropymix/model.py     sources, parameters, motion, entry autopan
entropymix/engine.py    state, send levels, mixer feedback, crossfader, scenes, setup
entropymix/web.py       HTTP + WebSocket
entropymix/static/      browser UI
entropymix/xtouch.py    X-Touch (Mackie Control)
presets/                XR18 routing as .scn files for X-Air Edit
local.example/          example of own presets (copy to local/, which git ignores)
tools/fake_xr18.py      mixer simulator
start.sh                one-command install and start
```

## Credits

Icons: [Lucide](https://lucide.dev) (ISC licence), embedded in the page as an SVG sprite so the UI works offline. Add icons with `tools/build_icons.py`.
Fonts: [Inter](https://rsms.me/inter/) and [Work Sans](https://github.com/weiweihuanghuang/Work-Sans) (SIL Open Font License 1.1), bundled in `entropymix/static/fonts` via Fontsource.
