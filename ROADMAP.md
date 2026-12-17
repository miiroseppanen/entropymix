# Roadmap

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
- [ ] Speaker test: measure arrival time and polarity per speaker with the phone (chirp), to align the DSP latency of different speaker models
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

## Later: research
- **Live / Max for Live engine.** EntropyMix stays the controller (UI, X-Touch, scenes) and sends positions over OSC to a Max for Live device that does the panning; the 8 speaker feeds return to the XR18 over USB. XR18-direct stays as the fail-safe engine.
- **Decorrelation filters (Live engine).** All-pass filters with a different phase response per speaker, for Everywhere sources only. Keeps the timbre but breaks up comb filtering. The main fix for outdoor gigs, where there is no room reverb to smear the combs. Needs per-source × per-speaker processing, which the XR18 cannot do.
- **Envelop for Live (E4L).** Free, open-source 3rd-order Ambisonics devices for Live Suite. First candidate for the Live engine.
- **IRCAM Spat 5.** Perceptual room, distance, Doppler and decorrelation tools. Max package; public performances need the IRCAM Forum Premium (Pro) licence.
- Things to check: USB round-trip latency at small buffers, CPU on a laptop at gigs, keeping DJ cue on the mixer, Live 11 vs Live 12 (Max 8 vs Max 9 package paths).
