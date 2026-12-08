(() => {
  'use strict';

  const { clamp, ease, zeros } = window.HearShapeVisualPresets;
  const INSTRUMENT_CONFIDENCE_GATE = 0.25;
  const GATED_INSTRUMENTS = ['piano', 'guitar', 'synth', 'snare', 'hat', 'bass_inst'];
  const signals = [
    'sub','bass','low_mids','mid','high','rms','kick','onset','beat','transient','flux','centroid',
    'width','ambience','chroma','tonality','dynamic','complexity','rhythm','percussive','tempo','build','peak','release','reprise',
    'vocal','air','water','grit','piano','guitar','synth','snare','hat','rain','ambient','reverb','distortion','bass_inst',
    'snareBand','hatBand','bassline','melody','harmony','pan','echo','echoDelay','glitch','downbeat',
  ];
  const pulses = new Set(['kick','onset','beat','transient','snareBand','hatBand','glitch','downbeat']);
  const finite = (raw, lo = 0, hi = 1) => {
    const value = Number(raw);
    return Number.isFinite(value) ? clamp(value, lo, hi) : 0;
  };

  class VisualAudio {
    constructor() {
      this.input = zeros(signals);
      this.values = zeros(signals);
      this.bins = new Float32Array(48);
      this.wave = new Float32Array(48);
      this.rawBins = new Float32Array(48);
      this.rawWave = new Float32Array(48);
      this.receivedAt = this.activeAt = this.lastTick = this.lastAccent = -Infinity;
      this.activity = this.beatPhase = this.flash = 0;
      this.pulseAt = this.echoAt = this.kickAt = this.pianoAt = this.guitarAt = -Infinity;
      this.echoDelay = this.echoStrength = 0;
      // Damped harmonic spring for elastic kick squash-and-stretch
      this.kickPos = 0;
      this.kickVel = 0;
      this.snarePulse = 0;
      this.hatShimmer = 0;
      this.guitarPluck = 0;
      this.glitchTear = 0;
      this.downbeatPulse = 0;
      this.microAttacks = [];
      this.prevMicroHigh = false;
      this.lastMicroAt = -Infinity;
      this.pianoNotes = [];
      this.silent = true;
      this.hadPulse = false;
    }

    ingest(frame, now = performance.now()) {
      if (!Array.isArray(frame?.bins)) return;
      this.receivedAt = now;
      this.silent = Boolean(frame.silent);
      if (!this.silent) this.activeAt = now;
      for (const key of signals) this.input[key] = finite(frame.scene?.[key] ?? frame[key], key === 'pan' ? -1 : 0);
      // Confidence gate: suppress specialized instrument cues below 0.25 so weak guesses stay clean.
      for (const inst of GATED_INSTRUMENTS) {
        if (this.input[inst] < INSTRUMENT_CONFIDENCE_GATE) this.input[inst] = 0;
      }
      const kickConf = finite(frame.scene?.kick);
      this.input.kick = finite(frame.kick) * (.84 + .16 * (kickConf >= INSTRUMENT_CONFIDENCE_GATE ? kickConf : 0));
      if (this.input.bass_inst >= INSTRUMENT_CONFIDENCE_GATE) {
        this.input.bassline = clamp(Math.max(this.input.bassline, this.input.bass_inst * .85));
      }
      for (let i = 0; i < 48; i++) {
        this.rawBins[i] = finite(frame.bins[i]);
        this.rawWave[i] = finite(frame.wave?.[i], -1, 1);
      }
      this.beatPhase = finite(frame.beatPhase);
      const accented = !this.silent && (this.input.beat > .44 || this.input.onset > .72 || this.input.downbeat > .48);
      if (accented && !this.hadPulse && now - this.lastAccent >= 380) {
        this.lastAccent = now;
        this.flash = Math.min(.72, Math.max(this.input.beat, this.input.onset, this.input.downbeat));
      }
      this.hadPulse = accented;
      if (!this.silent && this.input.kick > .36 && now - this.kickAt > 120) {
        this.kickAt = now;
        this.kickVel += Math.min(9.5, this.input.kick * 8.5);
      }
      const snareHit = Math.max(this.input.snareBand, this.input.snare * Math.max(this.input.onset, this.input.transient));
      if (!this.silent && snareHit > .30 && now - this.pulseAt > 180) {
        this.pulseAt = now;
        this.snarePulse = Math.max(this.snarePulse, clamp(snareHit));
      }
      const hatHit = Math.max(this.input.hatBand, this.input.hat * (.45 + .55 * this.input.high));
      if (!this.silent && hatHit > .20) {
        this.hatShimmer = Math.max(this.hatShimmer, clamp(hatHit));
      }
      if (!this.silent && this.input.guitar >= INSTRUMENT_CONFIDENCE_GATE && (this.input.onset > .22 || this.input.flux > .26 || this.input.transient > .28) && now - this.guitarAt > 110) {
        this.guitarAt = now;
        this.guitarPluck = Math.max(this.guitarPluck, clamp(this.input.guitar * (.58 + .48 * Math.max(this.input.onset, this.input.flux, this.input.transient))));
      }
      if (!this.silent && this.input.piano >= INSTRUMENT_CONFIDENCE_GATE && (this.input.onset > .24 || this.input.melody > .22) && now - this.pianoAt > 140) {
        this.pianoAt = now;
        this.pianoNotes.push({
          at: now,
          angle: (this.input.chroma * 6.2831853 + now * .0017) % 6.2831853,
          radius: .66 + .52 * ((this.input.centroid + this.input.melody * .4) % 1),
          strength: clamp(this.input.piano * (.65 + .45 * Math.max(this.input.onset, this.input.melody))),
        });
        if (this.pianoNotes.length > 18) this.pianoNotes.shift();
      }
      if (!this.silent && frame.glitch !== undefined) {
        this.glitchTear = Math.max(this.glitchTear, this.input.glitch);
      } else if (!this.silent) {
        // Fallback burst detection when frames omit server-side glitch field (needs >= 3 spikes in 380ms)
        const microHigh = this.input.transient > .65 && this.input.flux > .42 && this.input.kick < .35;
        if (microHigh && !this.prevMicroHigh && now - this.lastMicroAt >= 40) {
          this.microAttacks.push(now);
          this.lastMicroAt = now;
        }
        this.prevMicroHigh = microHigh;
        this.microAttacks = this.microAttacks.filter(ts => now - ts <= 380);
        if (this.microAttacks.length >= 3) {
          this.glitchTear = Math.max(this.glitchTear, clamp(.45 + (this.microAttacks.length - 3) * .22));
        }
      }
      if (!this.silent && this.input.downbeat > .40) {
        this.downbeatPulse = Math.max(this.downbeatPulse, this.input.downbeat);
      }
      if (this.input.echo > .095 && this.input.echoDelay > .08) {
        this.echoAt = now;
        this.echoDelay = this.input.echoDelay;
        this.echoStrength = this.input.echo;
      }
    }

    disconnect() {
      this.receivedAt = -Infinity;
      this.hadPulse = false;
      this.microAttacks = [];
      this.prevMicroHigh = false;
    }

    sample(now) {
      // Panel and its preview can share one interpolated frame.
      if (now <= this.lastTick) return;
      const dt = clamp((now - this.lastTick) / 1000, .001, .15);
      this.lastTick = now;
      const fresh = now - this.receivedAt < 300 && !this.silent;
      this.activity = ease(this.activity, Number(fresh), dt, fresh ? .31 : .65);
      this.flash = ease(this.flash, 0, dt, .24);
      this.snarePulse = ease(this.snarePulse, 0, dt, .13);
      this.hatShimmer = ease(this.hatShimmer, 0, dt, .085);
      this.guitarPluck = ease(this.guitarPluck, 0, dt, .14);
      this.glitchTear = ease(this.glitchTear, 0, dt, .11);
      this.downbeatPulse = ease(this.downbeatPulse, 0, dt, .16);
      // Integrate damped harmonic spring for kick elastic deformation (omega=24 rad/s, zeta=0.38)
      // Small fixed steps: one step per frame never settles below about 17 FPS.
      for (let left = dt; left > 0; left -= 1 / 120) {
        const step = Math.min(left, 1 / 120);
        this.kickVel += (-576 * this.kickPos - 18.2 * this.kickVel) * step;
        this.kickPos = clamp(this.kickPos + this.kickVel * step, -1, 1);
      }
      if (Math.abs(this.kickPos) < 1e-4 && Math.abs(this.kickVel) < 1e-4) this.kickPos = this.kickVel = 0;
      if (this.pianoNotes.length) {
        this.pianoNotes = this.pianoNotes.filter(note => now - note.at < 1050);
      }
      for (const key of signals) {
        const goal = fresh ? this.input[key] : 0;
        const attack = goal > this.values[key];
        const instant = pulses.has(key);
        this.values[key] = ease(this.values[key], goal, dt, attack ? (instant ? .022 : .08) : (instant ? .12 : .29));
      }
      for (let i = 0; i < 48; i++) {
        const goal = fresh ? this.rawBins[i] : 0;
        this.bins[i] = ease(this.bins[i], goal, dt, goal > this.bins[i] ? .045 : .20);
        this.wave[i] = ease(this.wave[i], fresh ? this.rawWave[i] : 0, dt, .055);
      }
    }
  }

  window.HearShapeVisualAudio = VisualAudio;
})();
