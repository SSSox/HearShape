(() => {
  'use strict';

  const { clamp, lerp, ease, styles, byId, palettes } = window.HearShapeVisualPresets;
  const linear = s => s <= .04045 ? s / 12.92 : ((s + .055) / 1.055) ** 2.4;
  const srgb = l => l <= .0031308 ? 12.92 * l : 1.055 * l ** (1 / 2.4) - .055;

  function toLab(hex) {
    const [r, g, b] = [1, 3, 5].map(i => linear(parseInt(hex.slice(i, i + 2), 16) / 255));
    const l = Math.cbrt(.41222147 * r + .53633254 * g + .05144599 * b);
    const m = Math.cbrt(.21190350 * r + .68069955 * g + .10739696 * b);
    const s = Math.cbrt(.08830246 * r + .28171884 * g + .62997870 * b);
    return [
      .21045426 * l + .79361779 * m - .00407205 * s,
      1.97799850 * l - 2.42859221 * m + .45059371 * s,
      .02590404 * l + .78277177 * m - .80867577 * s,
    ];
  }

  function toLinear(L, A, B) {
    const l = (L + .39633778 * A + .21580376 * B) ** 3;
    const m = (L - .10556135 * A - .06385417 * B) ** 3;
    const s = (L - .08948418 * A - 1.29148555 * B) ** 3;
    return [
      4.07674166 * l - 3.30771159 * m + .23096993 * s,
      -1.26843800 * l + 2.60975740 * m - .34131940 * s,
      -.00419609 * l - .70341861 * m + 1.70761470 * s,
    ];
  }

  function mappedRGB(L, A, B) {
    let scale = 1;
    let value = toLinear(L, A, B);
    if (value.some(x => x < 0 || x > 1)) {
      let lo = 0, hi = 1;
      for (let i = 0; i < 6; i++) {
        scale = (lo + hi) * .5;
        if (toLinear(L, A * scale, B * scale).every(x => x >= 0 && x <= 1)) lo = scale;
        else hi = scale;
      }
      value = toLinear(L, A * lo, B * lo);
    }
    return value.map(x => clamp(srgb(x)));
  }

  function fiveStops(colors) {
    const [a, b, c] = colors.map(toLab);
    const between = (x, y) => x.map((value, index) => lerp(value, y[index], .49));
    return [a, between(a, b), b, between(b, c), c];
  }

  class MusicalColor {
    constructor() {
      this.staticStops = Object.fromEntries(styles.map(style => [style.id, fiveStops(style.colors)]));
      this.otherStops = Object.fromEntries(styles.map(({ id }) => [id, fiveStops(window.HearShapeMorphDesigns[id][1])]));
      this.colors = Object.fromEntries(styles.map(({ id }) => [id, this.staticStops[id].map(lab => mappedRGB(...lab))]));
      this.paletteId = '';
      this.paletteStops = null;
      this.hue = 0;
      this.phaseAccum = 0;
      this.paletteStep = 0;
      this.fastAccentHue = 0;
      this.fastAccentStrength = 0;
      this.fastAccentKind = '';
      this.dropStrength = 0;
      this.lastDropAt = -Infinity;
      this.lastAccentAt = -Infinity;
      this.prevRms = 0;
      this.prevPeak = 0;
      this.prevBuild = 0;
      this.prevReprise = 0;
      this.wasSilent = true;
      this.serverSynced = false;
      this.serverColorAt = -Infinity;
      this.serverActivity = 0;
      this.snapColors = false;
      this.next = -Infinity;
      this.targets = {};
    }

    syncServerState(serverState, snap = false, now = performance.now()) {
      if (!serverState || typeof serverState !== 'object') return;
      this.serverSynced = true;
      this.serverColorAt = now;
      if (Number.isFinite(Number(serverState.phaseAccum))) this.phaseAccum = Number(serverState.phaseAccum);
      if (Number.isFinite(Number(serverState.hue))) this.hue = Number(serverState.hue);
      if (Number.isFinite(Number(serverState.paletteStep))) this.paletteStep = Math.max(0, Math.round(Number(serverState.paletteStep))) % 6;
      if (Number.isFinite(Number(serverState.fastAccentHue))) this.fastAccentHue = Number(serverState.fastAccentHue);
      if (Number.isFinite(Number(serverState.fastAccentStrength))) this.fastAccentStrength = clamp(Number(serverState.fastAccentStrength), 0, 1);
      if (typeof serverState.fastAccentKind === 'string') this.fastAccentKind = serverState.fastAccentKind;
      if (Number.isFinite(Number(serverState.dropStrength))) this.dropStrength = clamp(Number(serverState.dropStrength), 0, 1);
      if (Number.isFinite(Number(serverState.activity))) this.serverActivity = clamp(Number(serverState.activity), 0, 1);
      if (snap || this.fastAccentStrength > .08) this.next = -Infinity;
      if (snap) this.snapColors = true;
    }

    clearServerSync() {
      this.serverSynced = false;
      this.serverColorAt = -Infinity;
    }

    _resolvePalette(options) {
      const manual = options.palette === 'custom';
      const source = manual ? [options.c1, options.c2, options.c3] : palettes[options.palette];
      const key = source?.join('') || '';
      if (key !== this.paletteId) {
        this.paletteId = key;
        this.paletteStops = source ? fiveStops(source) : null;
        this.next = -Infinity;
      }
      return manual;
    }

    _computeTargets(options, phrase, layers, reduced, shapes, manual, synced = false) {
      const variation = clamp(options.colorVariation, 0, 1.65);
      const influence = (manual ? .32 : 1.0) * variation * (reduced ? .58 : 1);
      const noFlash = Boolean(options.noFlash);
      const accentCfg = clamp(Number.isFinite(Number(options.colorAccentStrength)) ? Number(options.colorAccentStrength) : .85, 0, 1.5);
      const stepBase = manual ? 0 : (this.paletteStep * .7854) * clamp(variation, 0, 1.35) * (reduced ? .5 : 1);
      const fastStrength = clamp(this.fastAccentStrength * accentCfg * (manual ? .45 : 1) * clamp(variation, .30, 1.45) * (reduced ? .35 : 1), 0, 1);
      const isDrop = this.fastAccentKind === 'drop' || this.dropStrength > .45;

      for (const { id } of layers) {
        const stylePhraseHue = byId[id]?.motionProfile?.phraseHue ?? 1;
        const stepHue = stepBase * clamp(stylePhraseHue, .35, 1.25);
        const stops = this.paletteStops || this.staticStops[id];
        const waveBlend = .5 + .5 * Math.sin(this.phaseAccum * .75 + 1.1);
        const shapePhase = shapes?.[id]?.[3] ?? 0;
        const journey = synced
          ? clamp((.34 + .44 * waveBlend + .26 * this.dropStrength) * variation * clamp(stylePhraseHue, .28, 1.35), 0, manual ? .18 : .95)
          : clamp((shapePhase * .80 + .35 * phrase.harmony + .32 * waveBlend + .22 * phrase.impact) * variation * clamp(stylePhraseHue, .28, 1.35), 0, manual ? .18 : .95);
        const variants = this.otherStops[id];
        this.targets[id] = stops.map((start, i) => {
          const local = clamp(journey * (.58 + .12 * i));
          const [L, A, B] = start.map((component, c) => lerp(component, variants[i][c], local));
          // Keep stops harmoniously cohesive while global hue sweeps smoothly by style phraseHue
          const stopSpread = synced
            ? clamp(influence * (i - 2) * (.10 + .08 * this.dropStrength), -.32, .32)
            : clamp(influence * (i - 2) * (.075 + .075 * phrase.texture + .065 * phrase.impact), -.32, .32);
          // Separate fast beat/drop color accent channel: instant hue shift on accents/drops
          const stopFastWeight = isDrop ? (.62 + .09 * i) : (i >= 3 ? .85 : i === 2 ? .28 : .06);
          const fastHueOffset = Math.sin(this.fastAccentHue + i * .18) * (isDrop ? .92 : .68) * fastStrength * stopFastWeight * clamp(stylePhraseHue, .28, 1.25);
          const phase = this.hue + stepHue + stopSpread + fastHueOffset;
          // Rich jewel chroma boost; in noFlash mode keep chroma & lightness stable while shifting hue cleanly
          const chroma = noFlash
            ? clamp(1.06 + influence * .08, .90, 1.22)
            : synced
              ? clamp(1.16 + influence * (.18 * this.serverActivity + .24 * this.dropStrength) + fastStrength * .16, .85, 1.65)
              : clamp(1.14 + influence * (phrase.impact * .32 + phrase.lift * .20 + phrase.harmony * .14 - phrase.release * .10) + fastStrength * .16, .85, 1.65);
          const punch = noFlash ? 0 : (synced
            ? (i > 2 ? fastStrength * .055 : -.02)
            : (i > 2 ? phrase.tintAccent * .08 + phrase.vocal * .05 + fastStrength * .045 : -.03));
          const light = noFlash
            ? clamp(start[0], .22, .78)
            : synced
              ? clamp(L + influence * punch, .18, .86)
              : clamp(L + influence * (punch + phrase.brightness * .04 - phrase.release * .04), .18, .86);
          const cosP = Math.cos(phase), sinP = Math.sin(phase);
          return mappedRGB(light, chroma * (A * cosP - B * sinP), chroma * (A * sinP + B * cosP));
        });
      }
    }

    snapNow(options, phrase, layers, reduced, shapes) {
      const manual = this._resolvePalette(options);
      this._computeTargets(options, phrase, layers, reduced, shapes, manual, this.serverSynced);
      for (const { id } of layers) {
        if (!this.targets[id]) continue;
        for (let i = 0; i < 5; i++) {
          for (let c = 0; c < 3; c++) {
            this.colors[id][i][c] = this.targets[id][i][c];
          }
        }
      }
      this.snapColors = false;
    }

    update(now, dt, options, phrase, layers, reduced, shapes, audioState = null) {
      const manual = this._resolvePalette(options);
      const variation = clamp(options.colorVariation, 0, 1.65);
      const influence = (manual ? .32 : 1.0) * variation * (reduced ? .58 : 1);
      const synced = this.serverSynced && (now - this.serverColorAt < 2500);

      if (!synced) {
        // Standalone slow intra-song color journey across the OKLab wheel
        const phraseScale = layers.reduce((sum, item) => sum + item.weight * (byId[item.id]?.motionProfile?.phraseHue ?? 1), 0) || 1;
        const drive = (.12 + .20 * phrase.energy + .22 * phrase.impact + .18 * phrase.harmony + .16 * phrase.tintAccent) * phraseScale;
        this.phaseAccum += dt * drive * (manual ? .16 : 1) * (reduced ? .42 : 1);
        const songSweep = manual ? 0 : (this.phaseAccum * .44 + Math.sin(this.phaseAccum * .55) * .48) * variation;

        const musicalHue = influence * phraseScale * (
          phrase.pitch * 1.55
          + (phrase.warmth - phrase.brightness) * 1.05
          + phrase.vocal * .65
          - phrase.air * .45
          + phrase.lift * .82
          + phrase.reprise * .55
          + phrase.harmony * .95
        );
        const targetHue = musicalHue + songSweep;
        this.hue = ease(this.hue, targetHue, dt, manual ? 1.0 : .72);

        // Standalone fast beat/drop color accent channel
        if (audioState && !audioState.silent) {
          const rms = Number(audioState.rms) || 0;
          const build = Number(audioState.build) || 0;
          const peak = Number(audioState.peak) || 0;
          const reprise = Number(audioState.reprise) || 0;
          const beat = Number(audioState.beat) || 0;
          const kick = Number(audioState.kick) || 0;
          const onset = Number(audioState.onset) || 0;
          const downbeat = Number(audioState.downbeat) || 0;
          const chroma = Number(audioState.chroma) || 0;
          const snareBand = Number(audioState.snareBand) || 0;
          const beatPhase = Number.isFinite(Number(audioState.beatPhase)) ? Number(audioState.beatPhase) : .5;
          if (this.wasSilent) {
            this.wasSilent = false;
            this.prevRms = rms;
            this.prevPeak = peak;
            this.prevBuild = build;
            this.prevReprise = reprise;
          }
          const rmsJump = rms - this.prevRms;
          const peakJump = peak - this.prevPeak;
          const buildRelease = this.prevBuild >= .45 && (build <= this.prevBuild - .08 || peakJump >= .16);

          const isDrop = (now - this.lastDropAt >= 2600) && (
            (peak >= .70 && ((this.prevRms >= .08 && rmsJump >= .16) || buildRelease) && Math.max(kick, beat, onset) >= .50)
            || (reprise >= .68 && this.prevReprise < .52 && rms >= .55)
          );
          if (isDrop) {
            this.lastDropAt = now;
            this.lastAccentAt = now;
            this.paletteStep = (this.paletteStep + 1) % 6;
            this.dropStrength = 1;
            this.fastAccentHue = (this.paletteStep * 1.18) % (Math.PI * 2);
            this.fastAccentStrength = 1;
            this.fastAccentKind = 'drop';
          } else {
            this.dropStrength = ease(this.dropStrength, 0, dt, .65);
            const accentCfg = clamp(Number.isFinite(Number(options.colorAccentStrength)) ? Number(options.colorAccentStrength) : .85, 0, 1.5);
            const minIntervalMs = clamp(Number.isFinite(Number(options.colorAccentInterval)) ? Number(options.colorAccentInterval) : .85, .25, 4.0) * 1000;
            const strongDownbeat = accentCfg > .02 && (now - this.lastAccentAt >= minIntervalMs) && (
              downbeat >= .50
              || (beat >= .54 && (beatPhase <= .18 || beatPhase >= .84))
              || (onset >= .76 && Math.max(kick, snareBand) >= .48)
            );
            if (strongDownbeat) {
              this.lastAccentAt = now;
              this.fastAccentKind = 'beat';
              this.fastAccentHue = (this.fastAccentHue + .92 + chroma * .65) % (Math.PI * 2);
              this.fastAccentStrength = clamp(Math.max(downbeat, beat, kick, onset * .85) * accentCfg, 0, 1);
            } else {
              this.fastAccentStrength = ease(this.fastAccentStrength, 0, dt, .18);
            }
          }
          this.prevRms = ease(this.prevRms, rms, dt, .22);
          this.prevPeak = ease(this.prevPeak, peak, dt, .28);
          this.prevBuild = Math.max(build, ease(this.prevBuild, build, dt, .85));
          this.prevReprise = reprise;
        } else {
          this.wasSilent = true;
          this.dropStrength = ease(this.dropStrength, 0, dt, .55);
          this.fastAccentStrength = ease(this.fastAccentStrength, 0, dt, .18);
        }
      }

      const fastActive = this.fastAccentStrength > .08;
      if (this.snapColors || fastActive || now >= this.next || layers.some(({ id }) => !this.targets[id])) {
        this.next = now + (fastActive ? 16 : 60);
        this._computeTargets(options, phrase, layers, reduced, shapes, manual, synced);
      }

      const isDrop = this.fastAccentKind === 'drop' || this.dropStrength > .45;
      for (const { id } of layers) {
        if (!this.targets[id]) continue;
        for (let i = 0; i < 5; i++) {
          const fastRate = this.snapColors ? 0 : (fastActive && (isDrop || i >= 3) ? .045 : (manual ? .28 : .34));
          for (let c = 0; c < 3; c++) {
            this.colors[id][i][c] = fastRate === 0
              ? this.targets[id][i][c]
              : ease(this.colors[id][i][c], this.targets[id][i][c], dt, fastRate);
          }
        }
      }
      this.snapColors = false;
    }
  }

  window.HearShapeMusicalColor = MusicalColor;
})();
