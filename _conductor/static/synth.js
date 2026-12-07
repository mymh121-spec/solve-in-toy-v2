// Pure Web Audio API polyphonic orchestra synthesizer (zero external audio files).
// Sections: Strings (ensemble pad), Woodwinds (solo melody), Brass (horn chords), Timpani (downbeat kettle drum).

const MIDI_A4 = 69;
const mtof = (midi) => 440 * Math.pow(2, (midi - MIDI_A4) / 12);

// Each step is 1 beat (quarter note) in 4/4: { lead: midi | [midi, midi], bass: midi, chord: [midi...] }
// When lead is a 2-element array, two eighth-notes are articulated across the beat at the live BPM!
export const REPERTOIRE = {
  ode: {
    title: "베토벤 · 환희의 송가",
    defaultBpm: 108,
    steps: [
      { lead: 64, bass: 48, chord: [52, 55, 60] },
      { lead: 64, bass: 48, chord: [52, 55, 60] },
      { lead: 65, bass: 48, chord: [53, 57, 60] },
      { lead: 67, bass: 43, chord: [55, 59, 62] },
      { lead: 67, bass: 43, chord: [55, 59, 62] },
      { lead: 65, bass: 43, chord: [53, 59, 62] },
      { lead: 64, bass: 48, chord: [52, 55, 60] },
      { lead: 62, bass: 43, chord: [50, 55, 59] },
      { lead: 60, bass: 48, chord: [52, 55, 60] },
      { lead: 60, bass: 48, chord: [52, 55, 60] },
      { lead: 62, bass: 43, chord: [50, 55, 59] },
      { lead: 64, bass: 48, chord: [52, 55, 60] },
      { lead: 64, bass: 48, chord: [52, 55, 60] },
      { lead: [62, 62], bass: 43, chord: [50, 55, 59] },
      { lead: 62, bass: 43, chord: [50, 55, 59] },
      { lead: 62, bass: 43, chord: [50, 55, 59] },
    ],
  },
  newworld: {
    title: "드보르자크 · 신세계로부터 4악장",
    defaultBpm: 116,
    steps: [
      { lead: 64, bass: 40, chord: [52, 55, 59] },
      { lead: [67, 71], bass: 40, chord: [52, 55, 59] },
      { lead: 69, bass: 45, chord: [52, 57, 60] },
      { lead: 67, bass: 40, chord: [52, 55, 59] },
      { lead: 66, bass: 47, chord: [54, 57, 59] },
      { lead: [64, 66], bass: 47, chord: [54, 57, 59] },
      { lead: 67, bass: 40, chord: [52, 55, 59] },
      { lead: 64, bass: 40, chord: [52, 55, 59] },
      { lead: 64, bass: 40, chord: [52, 55, 59] },
      { lead: [67, 71], bass: 40, chord: [52, 55, 59] },
      { lead: 74, bass: 43, chord: [55, 59, 62] },
      { lead: 71, bass: 43, chord: [55, 59, 62] },
      { lead: 69, bass: 45, chord: [52, 57, 60] },
      { lead: [67, 66], bass: 47, chord: [54, 59, 63] },
      { lead: 64, bass: 40, chord: [52, 55, 59] },
      { lead: 64, bass: 40, chord: [52, 55, 59] },
    ],
  },
  canon: {
    title: "파헬벨 · 캐논 변주곡",
    defaultBpm: 88,
    steps: [
      { lead: 78, bass: 50, chord: [54, 57, 62] },
      { lead: 76, bass: 45, chord: [52, 57, 61] },
      { lead: 74, bass: 47, chord: [54, 59, 62] },
      { lead: 73, bass: 42, chord: [54, 57, 61] },
      { lead: 71, bass: 43, chord: [55, 59, 62] },
      { lead: 69, bass: 38, chord: [50, 54, 57] },
      { lead: 71, bass: 43, chord: [55, 59, 62] },
      { lead: 73, bass: 45, chord: [52, 57, 61] },
      { lead: [74, 78], bass: 50, chord: [54, 57, 62] },
      { lead: [81, 76], bass: 45, chord: [52, 57, 61] },
      { lead: [74, 71], bass: 47, chord: [54, 59, 62] },
      { lead: [73, 69], bass: 42, chord: [54, 57, 61] },
      { lead: [67, 71], bass: 43, chord: [55, 59, 62] },
      { lead: [74, 78], bass: 38, chord: [50, 54, 57] },
      { lead: [79, 76], bass: 43, chord: [55, 59, 62] },
      { lead: [74, 73], bass: 45, chord: [52, 57, 61] },
    ],
  },
};

export class OrchestraSynth {
  constructor() {
    this.ctx = null;
    this.master = null;
    this.reverb = null;
    this.enabled = false;
    this.pieceKey = "ode";
    this.stepIndex = 0;
  }

  setPiece(key) {
    if (REPERTOIRE[key]) {
      this.pieceKey = key;
      this.stepIndex = 0;
    }
    return REPERTOIRE[this.pieceKey];
  }

  async toggle(forceState) {
    const target = typeof forceState === "boolean" ? forceState : !this.enabled;
    if (!target) {
      this.enabled = false;
      if (this.master && this.ctx) {
        this.master.gain.setTargetAtTime(0.0001, this.ctx.currentTime, 0.06);
      }
      return false;
    }
    if (!this.ctx) {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      this.ctx = new AudioCtx();
      this.master = this.ctx.createGain();
      this.master.gain.value = 0.68;

      const dry = this.ctx.createGain();
      dry.gain.value = 0.72;
      const wet = this.ctx.createGain();
      wet.gain.value = 0.34;
      this.reverb = this.ctx.createConvolver();
      this.reverb.buffer = this._buildHallImpulse(1.75, 2.5);

      this.bus = this.ctx.createGain();
      this.bus.connect(dry);
      this.bus.connect(this.reverb);
      this.reverb.connect(wet);
      dry.connect(this.master);
      wet.connect(this.master);
      this.master.connect(this.ctx.destination);
    }
    if (this.ctx.state === "suspended") await this.ctx.resume();
    this.master.gain.setTargetAtTime(0.68, this.ctx.currentTime, 0.05);
    this.enabled = true;
    return true;
  }

  _buildHallImpulse(seconds, decay) {
    const rate = this.ctx.sampleRate;
    const length = Math.floor(rate * seconds);
    const impulse = this.ctx.createBuffer(2, length, rate);
    for (let ch = 0; ch < 2; ch++) {
      const data = impulse.getChannelData(ch);
      for (let i = 0; i < length; i++) {
        const env = Math.pow(1 - i / length, decay);
        data[i] = (Math.random() * 2 - 1) * env;
      }
    }
    return impulse;
  }

  /**
   * Articulate one conducted beat of the current piece.
   * Returns per-section excitation levels [0..1] for 3D stage lighting.
   */
  playBeat({ bpm = 104, gain = 0.72, cue = "tutti", beatInBar = 1, expression = 1.0 }) {
    const piece = REPERTOIRE[this.pieceKey] || REPERTOIRE.ode;
    const step = piece.steps[this.stepIndex % piece.steps.length];
    this.stepIndex = (this.stepIndex + 1) % piece.steps.length;

    const beatDur = Math.max(0.24, Math.min(1.5, 60 / Math.max(40, bpm)));
    const dyn = Math.max(0.16, Math.min(1.15, gain * expression));
    const stringsBoost = cue === "strings" ? 1.32 : cue === "brass" ? 0.82 : 1.0;
    const brassBoost = cue === "brass" ? 1.45 : dyn > 0.65 ? 1.0 : 0.45;
    const woodBoost = cue === "tutti" ? 1.15 : 0.92;
    const timpaniHit = beatInBar === 1 || dyn >= 0.84;

    const levels = {
      strings: Math.min(1, dyn * stringsBoost),
      woodwinds: Math.min(1, dyn * woodBoost),
      brass: Math.min(1, dyn * brassBoost),
      timpani: timpaniHit ? Math.min(1, dyn * 1.15) : dyn * 0.2,
    };

    if (!this.enabled || !this.ctx) return levels;
    const now = this.ctx.currentTime;

    // 1. Strings ensemble pad (chord + octave bass)
    step.chord.forEach((midi) => {
      this._voiceStrings(mtof(midi), now, beatDur * 1.12, dyn * 0.13 * stringsBoost);
    });
    this._voiceStrings(mtof(step.bass), now, beatDur * 1.18, dyn * 0.18 * stringsBoost);

    // 2. Woodwind lead melody (quarter or two eighths)
    const leads = Array.isArray(step.lead) ? step.lead : [step.lead];
    const subDur = beatDur / leads.length;
    leads.forEach((midi, idx) => {
      this._voiceWoodwind(mtof(midi), now + idx * subDur, subDur * 0.96, dyn * 0.22 * woodBoost);
    });

    // 3. Brass horn voicings
    if (brassBoost > 0.5) {
      const hornMidi = step.chord[step.chord.length - 1];
      this._voiceBrass(mtof(hornMidi), now, beatDur * 0.92, dyn * 0.14 * brassBoost);
    }

    // 4. Concert Timpani on downbeat or forte/fortissimo accents
    if (timpaniHit) {
      this._voiceTimpani(mtof(step.bass), now, dyn * (beatInBar === 1 ? 0.42 : 0.28));
    }

    return levels;
  }

  _voiceStrings(freq, start, dur, level) {
    const filter = this.ctx.createBiquadFilter();
    filter.type = "lowpass";
    filter.frequency.setValueAtTime(550 + level * 7500, start);
    filter.Q.value = 0.7;

    const env = this.ctx.createGain();
    env.gain.setValueAtTime(0.0001, start);
    env.gain.linearRampToValueAtTime(level, start + Math.min(0.09, dur * 0.28));
    env.gain.exponentialRampToValueAtTime(0.0001, start + dur + 0.18);

    [-6, 6].forEach((cents) => {
      const osc = this.ctx.createOscillator();
      osc.type = "sawtooth";
      osc.frequency.setValueAtTime(freq, start);
      osc.detune.value = cents;
      osc.connect(filter);
      osc.start(start);
      osc.stop(start + dur + 0.22);
    });
    filter.connect(env);
    env.connect(this.bus);
  }

  _voiceWoodwind(freq, start, dur, level) {
    const osc = this.ctx.createOscillator();
    osc.type = "triangle";
    osc.frequency.setValueAtTime(freq, start);

    const lfo = this.ctx.createOscillator();
    const lfoGain = this.ctx.createGain();
    lfo.frequency.value = 5.2;
    lfoGain.gain.value = freq * 0.006;
    lfo.connect(lfoGain);
    lfoGain.connect(osc.frequency);

    const env = this.ctx.createGain();
    env.gain.setValueAtTime(0.0001, start);
    env.gain.linearRampToValueAtTime(level, start + 0.035);
    env.gain.setValueAtTime(level * 0.85, start + dur * 0.75);
    env.gain.exponentialRampToValueAtTime(0.0001, start + dur + 0.08);

    osc.connect(env);
    env.connect(this.bus);
    osc.start(start);
    lfo.start(start);
    osc.stop(start + dur + 0.12);
    lfo.stop(start + dur + 0.12);
  }

  _voiceBrass(freq, start, dur, level) {
    const osc = this.ctx.createOscillator();
    osc.type = "sawtooth";
    osc.frequency.setValueAtTime(freq, start);

    const filter = this.ctx.createBiquadFilter();
    filter.type = "lowpass";
    filter.frequency.setValueAtTime(420, start);
    filter.frequency.exponentialRampToValueAtTime(900 + level * 9500, start + 0.08);

    const env = this.ctx.createGain();
    env.gain.setValueAtTime(0.0001, start);
    env.gain.linearRampToValueAtTime(level, start + 0.06);
    env.gain.exponentialRampToValueAtTime(0.0001, start + dur + 0.12);

    osc.connect(filter);
    filter.connect(env);
    env.connect(this.bus);
    osc.start(start);
    osc.stop(start + dur + 0.16);
  }

  _voiceTimpani(freq, start, level) {
    const osc = this.ctx.createOscillator();
    osc.type = "sine";
    osc.frequency.setValueAtTime(freq * 1.42, start);
    osc.frequency.exponentialRampToValueAtTime(freq, start + 0.085);

    const env = this.ctx.createGain();
    env.gain.setValueAtTime(0.0001, start);
    env.gain.linearRampToValueAtTime(level, start + 0.008);
    env.gain.exponentialRampToValueAtTime(0.0001, start + 0.55);

    osc.connect(env);
    env.connect(this.bus);
    osc.start(start);
    osc.stop(start + 0.6);
  }
}
