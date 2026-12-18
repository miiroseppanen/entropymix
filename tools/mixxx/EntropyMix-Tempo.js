// EntropyMix tempo out: each deck's BPM and play state to EntropyMix (entropymix/mixxx.py).
// Deck N on MIDI channel N: pitch bend = BPM x 50 (14-bit, 0 = unknown), note 1 = playing.
// Everything is sent again every second so EntropyMix can tell when Mixxx has gone away.
var EntropyMixTempo = {};
EntropyMixTempo.DECKS = 4;

EntropyMixTempo.sendBpm = function (deck) {
    var bpm = engine.getValue("[Channel" + deck + "]", "bpm") || 0;
    var v = Math.max(0, Math.min(16383, Math.round(bpm * 50)));
    midi.sendShortMsg(0xE0 + deck - 1, v & 0x7F, (v >> 7) & 0x7F);
};

EntropyMixTempo.sendPlay = function (deck) {
    var on = engine.getValue("[Channel" + deck + "]", "play") > 0;
    midi.sendShortMsg(0x90 + deck - 1, 0x01, on ? 0x7F : 0x00);
};

EntropyMixTempo.sendAll = function () {
    for (var d = 1; d <= EntropyMixTempo.DECKS; d++) {
        EntropyMixTempo.sendBpm(d);
        EntropyMixTempo.sendPlay(d);
    }
};

EntropyMixTempo.init = function (id, debugging) {
    for (var d = 1; d <= EntropyMixTempo.DECKS; d++) {
        (function (deck) {
            engine.makeConnection("[Channel" + deck + "]", "bpm", function () { EntropyMixTempo.sendBpm(deck); });
            engine.makeConnection("[Channel" + deck + "]", "play", function () { EntropyMixTempo.sendPlay(deck); });
        })(d);
    }
    EntropyMixTempo.sendAll();
    EntropyMixTempo.timer = engine.beginTimer(1000, EntropyMixTempo.sendAll);
};

EntropyMixTempo.shutdown = function () {
    if (EntropyMixTempo.timer) { engine.stopTimer(EntropyMixTempo.timer); }
    for (var d = 1; d <= EntropyMixTempo.DECKS; d++) {
        midi.sendShortMsg(0xE0 + d - 1, 0, 0);      // tempo unknown: EntropyMix goes back to Tap
    }
};
