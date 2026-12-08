(() => {
  'use strict';

  const { styles, byId, clamp, ease, zeros, defaults, effectLayerDefaults } = window.HearShapeVisualPresets;
  const sliders = ['sensitivity','low','mid','high','hit','energy','ambience','deform','speed','size','glow','opacity','density','flash','brightness','shapeVariation','colorVariation','impulseStrength','impulseReach','impulseSpeed'];
  const moodKeys = ['energy','air','brightness','rhythm','texture','lift','impact','release','warmth','pitch','vocal','grit','water','tintAccent','reprise','harmony'];
  const familyPairs = new Set(['cosmic:energy','cosmic:optical','energy:solid','optical:organic','organic:solid']);
  const INSTRUMENT_CONFIDENCE_GATE = 0.25;

  class VisualMotion {
    constructor(audio) {
      this.audio = audio;
      this.director = new window.HearShapeVisualDirector();
      this.opts = defaults;
      this.display = { ...defaults };
      this.mood = zeros(moodKeys);
      this.style = 'liquid';
      this.weights = zeros(Object.keys(byId));
      this.weights.liquid = 1;
      this.layers = [{ id: 'liquid', weight: 1 }];
      this.candidate = null;
      this.candidateSince = 0;
      this.nextDecision = this.lastTick = -Infinity;
      this.rank = [];
      this.time = 0;
      this.accent = 0;
      this.geometry = new window.HearShapeVisualMorphology();
      this.colorEngine = new window.HearShapeMusicalColor();
      this.bins = new Float32Array(48);
      this.color = [0,0,0];
      this.serverState = null;
      this.serverSyncedAt = -Infinity;
      this.serverIgnoreStyle = false;
      this.serverIgnoreColor = false;
      this.hasInitialServerSync = false;
      this.leadEffect = 'idle';
      this.leadStrength = 0;
      this.soloLayer = '';
      this.randomSeed = 42137;
      this.layerDrive = { sparks: 0, dust: 0, waves: 0, trails: 0 };
      this.lastTelemetry = null;
    }

    setSoloLayer(layerId) {
      this.soloLayer = ['sparks', 'dust', 'waves', 'trails'].includes(layerId) ? layerId : '';
    }

    configure(options) {
      this.opts = options;
      if (Number.isFinite(Number(options?.randomSeed))) {
        this.randomSeed = Math.max(1, Math.min(999999, Math.round(Number(options.randomSeed))));
      }
      this.nextDecision = -Infinity;
    }

    syncServerState(serverState, { ignoreStyle = false, ignoreColor = false } = {}, now = performance.now()) {
      if (!serverState || typeof serverState !== 'object') return;
      const isFirstSnap = !this.hasInitialServerSync;
      this.hasInitialServerSync = true;
      this.serverState = serverState;
      this.serverSyncedAt = now;
      this.serverIgnoreStyle = Boolean(ignoreStyle);
      this.serverIgnoreColor = Boolean(ignoreColor);
      if (Number.isFinite(Number(serverState.randomSeed))) {
        this.randomSeed = Math.max(1, Math.min(999999, Math.round(Number(serverState.randomSeed))));
      }

      if (!this.serverIgnoreStyle && byId[serverState.activeStyle]) {
        const prevStyle = this.style;
        this.style = serverState.activeStyle;
        const sec = byId[serverState.secondaryStyle] && serverState.secondaryStyle !== this.style
          ? serverState.secondaryStyle
          : null;
        const mixAmt = sec ? clamp(Number(serverState.mixAmount) || 0, 0, .75) : 0;
        if (isFirstSnap) {
          for (const id of Object.keys(byId)) {
            this.weights[id] = id === this.style ? 1 - mixAmt : id === sec ? mixAmt : 0;
          }
          this.layers = sec && mixAmt > .007
            ? [{ id: this.style, weight: 1 - mixAmt }, { id: sec, weight: mixAmt }]
            : [{ id: this.style, weight: 1 }];
        }
        if (prevStyle !== this.style) this.director.note(this.style, now);
      }

      if (!this.serverIgnoreColor) {
        this.colorEngine.syncServerState(serverState, isFirstSnap, now);
        if (isFirstSnap) {
          this.colorEngine.snapNow(this.opts, this.mood, this.layers, false, this.geometry.values);
        }
      } else {
        this.colorEngine.clearServerSync();
      }

      if (typeof serverState.leadEffect === 'string' && serverState.leadEffect) {
        this.leadEffect = serverState.leadEffect;
        this.leadStrength = clamp(Number(serverState.leadStrength) || 0, 0, 1);
      }
    }

    setTrack(track, now=performance.now()) { this.director.setTrack(track,now); }

    rankStyles(now) {
      const m = this.mood;
      const frame = [m.energy, m.air, m.brightness, m.rhythm, m.texture, Math.max(m.lift, m.impact * .84)];
      return this.director.rank(this.opts, frame, now).map(candidate=>{
        const cue=(candidate.id==='sakura'?m.vocal:candidate.id==='ocean'?m.water:candidate.id==='plasma'?m.grit:0)*.18;
        return {id:candidate.id,score:candidate.score-cue};
      }).sort((a,b)=>a.score-b.score);
    }

    choose(now) {
      if (now >= this.nextDecision) {
        this.rank = this.rankStyles(now);
        this.nextDecision = now + 450;
      }
      const best = this.rank[0];
      const current = this.rank.find(item => item.id === this.style);
      if (now - this.audio.activeAt > 5000) return this.opts.vj==='favorites' && this.opts.favorites.length ? this.opts.favorites[0] : 'liquid';
      if (this.audio.activity < .48 || best.id === this.style || (current?.score ?? Infinity) < best.score + .035) {
        this.candidate = null;
        return this.style;
      }
      if (this.candidate !== best.id) {
        this.candidate = best.id;
        this.candidateSince = now;
      }
      const sectionShift = this.mood.impact > .56 || this.mood.release > .54 || this.mood.reprise > .60;
      const dwell = this.opts.vj === 'cinematic' ? 5200
        : this.opts.vj === 'journey' ? (sectionShift ? 2200 : 3800)
        : sectionShift ? 1250 : 2500;
      return now - this.candidateSince > dwell ? best.id : this.style;
    }

    blend(now, dt, reduced) {
      const useServerStyle = Boolean(
        this.serverState
        && !this.serverIgnoreStyle
        && byId[this.serverState.activeStyle]
        && (now - this.serverSyncedAt < 5000)
      );
      let secondary = null;
      let amount = 0;

      if (useServerStyle) {
        this.style = this.serverState.activeStyle;
        this.director.note(this.style, now);
        secondary = byId[this.serverState.secondaryStyle] && this.serverState.secondaryStyle !== this.style
          ? this.serverState.secondaryStyle
          : null;
        amount = secondary ? clamp(Number(this.serverState.mixAmount) || 0, 0, .75) : 0;
      } else {
        const auto = !byId[this.opts.style] && this.opts.vj!=='manual';
        this.style = auto ? this.choose(now) : byId[this.opts.style] ? this.opts.style : this.style;
        this.director.note(this.style,now);
        secondary = byId[this.opts.mixStyle] ? this.opts.mixStyle : null;
        amount = this.opts.mix;
        if (!secondary && this.opts.mixStyle === 'auto' && auto && this.rank.length && this.audio.activity > .48) {
          const family = byId[this.style].family;
          const lead = this.rank.find(item => item.id === this.style) || this.rank[0];
          const compatible = item => {
            const other = byId[item.id].family;
            return item.id !== this.style && (other === family || familyPairs.has([family, other].sort().join(':')));
          };
          const partner = this.rank.find(compatible);
          const maxGap = this.opts.vj === 'hybrid' ? .26 : .14;
          if (partner && partner.score - lead.score < maxGap) {
            secondary = partner.id;
            amount = Math.min(this.opts.vj === 'hybrid' ? .52 : .35, amount * (this.opts.vj === 'hybrid' ? 1.32 : .73)) * (1 - clamp((partner.score - lead.score) / maxGap));
          }
        }
        if (!secondary || secondary === this.style) amount = 0;
      }

      for (const id of Object.keys(byId)) {
        const target = id === this.style ? 1 - amount : id === secondary ? amount : 0;
        this.weights[id] = ease(this.weights[id], target, dt, reduced ? .52 : .32);
      }
      const used = Object.entries(this.weights).filter(([, value]) => value > .007);
      used.sort((a, b) => b[1] - a[1]);
      const layers = used.slice(0, 4);
      const total = layers.reduce((sum, [, value]) => sum + value, 0) || 1;
      this.layers = layers.map(([id, value]) => ({ id, weight: value / total }));
    }

    _selectLocalLead(a) {
      if (this.audio.silent || this.audio.activity < .08) return ['idle', 0];
      const cues = this.opts.effects.scene;
      const drop = this.colorEngine.dropStrength || 0;
      const glitch = Math.max(this.audio.glitchTear || 0, a.glitch || 0);
      const snareHit = Math.max(this.audio.snarePulse || 0, a.snareBand || 0, (cues && a.snare >= INSTRUMENT_CONFIDENCE_GATE) ? a.snare * Math.max(a.onset, a.transient) : 0);
      const hatHit = Math.max(this.audio.hatShimmer || 0, a.hatBand || 0, (cues && a.hat >= INSTRUMENT_CONFIDENCE_GATE) ? a.hat * a.high : 0);
      if (drop >= .45) return ['drop', clamp(drop)];
      if (glitch >= .35) return ['glitch', clamp(glitch)];
      if (a.kick >= .46 && a.kick >= snareHit * .95) return ['kick', clamp(a.kick)];
      if (snareHit >= .40) return ['snare', clamp(snareHit)];
      if (cues && a.piano >= INSTRUMENT_CONFIDENCE_GATE && (a.onset >= .26 || a.melody >= .26)) {
        return ['piano', clamp(a.piano * (.65 + .35 * Math.max(a.onset, a.melody)))];
      }
      if (cues && a.guitar >= INSTRUMENT_CONFIDENCE_GATE && (a.onset >= .22 || a.flux >= .26 || (this.audio.guitarPluck || 0) >= .25)) {
        return ['guitar', clamp(Math.max(this.audio.guitarPluck || 0, a.guitar * (.60 + .40 * Math.max(a.onset, a.flux))))];
      }
      if (cues && a.synth >= INSTRUMENT_CONFIDENCE_GATE && (a.build >= .30 || a.ambience >= .35)) {
        return ['synth', clamp(Math.max(a.synth, a.build * .85))];
      }
      if (a.build >= .52) return ['build', clamp(a.build)];
      if (a.bassline >= .38) return ['bass', clamp(a.bassline)];
      if (hatHit >= .30) return ['hat', clamp(hatHit)];
      return ['idle', 0];
    }

    activeMotionProfile() {
      const acc = { bassDeform: 0, attackFlash: 0, phraseHue: 0, pace: 0, bassBreath: 0, transientPunch: 0 };
      for (const { id, weight } of this.layers) {
        const p = byId[id]?.motionProfile;
        if (!p) continue;
        acc.bassDeform += p.bassDeform * weight;
        acc.attackFlash += p.attackFlash * weight;
        acc.phraseHue += p.phraseHue * weight;
        acc.pace += p.pace * weight;
        acc.bassBreath += p.bassBreath * weight;
        acc.transientPunch += p.transientPunch * weight;
      }
      if (!acc.pace) return { bassDeform: 1, attackFlash: 1, phraseHue: 1, pace: 1, bassBreath: 1, transientPunch: 1 };
      return acc;
    }

    advance(now, dt, reduced) {
      if (now <= this.lastTick) return;
      dt = this.lastTick === -Infinity ? dt : clamp((now - this.lastTick) / 1000, .001, .15);
      this.lastTick = now;
      const a = this.audio.values;
      const activity = this.audio.activity;
      const options = this.opts;
      for (const key of sliders) this.display[key] = ease(this.display[key], options[key], dt, .19);
      const scene = options.effects.scene ? 1 : 0;
      const target = {
        energy: .47*a.rms + .23*a.bass + .13*a.sub + .17*a.peak,
        air: .51*a.ambience + .19*a.width + scene*(.16*a.air+.13*a.ambient),
        brightness: .73*a.centroid + .27*a.high,
        rhythm: .57*a.rhythm + .26*a.percussive + .17*a.tempo,
        texture: .70*a.complexity + .20*a.flux + .10*a.dynamic,
        lift: a.build, impact: .57*a.peak + .27*a.dynamic + .16*a.reprise, release: a.release, reprise: a.reprise,
        warmth: .55*(1-a.centroid) + .27*a.low_mids + .18*a.tonality,
        pitch: (a.chroma-.5)*a.tonality, vocal: a.vocal*scene, grit: a.grit*scene, water: a.water*scene,
        tintAccent: a.onset * .24 + a.beat * .18 + .33*a.melody, harmony:a.harmony,
      };
      for (const key of moodKeys) this.mood[key] = ease(this.mood[key], target[key]*activity, dt, key === 'tintAccent' ? .40 : .92);
      const m = this.mood;
      this.blend(now, dt, reduced);
      const mp = this.activeMotionProfile();
      const motionScale = options.calm ? .34 : reduced ? .28 : 1;
      const pace = this.director.presentation(options, byId[this.style], m, a).pace * mp.pace;
      this.time += dt * motionScale * pace * this.display.speed * (.33 + .32*activity + .38*m.energy + .18*m.lift - .17*a.ambient*scene)
        * (.75 + .25*this.display.energy);
      const attackSignal = clamp(this.audio.flash * .78 + a.transient * .34 * activity * (mp.attackFlash > 1.2 ? 1 : .25), 0, 1.35);
      const accentTarget = clamp(attackSignal * mp.attackFlash * this.display.flash * (options.calm ? 0 : reduced ? .13 : .67), 0, 1.35);
      this.accent = ease(this.accent, accentTarget, dt, mp.attackFlash > 1.2 ? .07 : .12);
      this.geometry.advance(dt,a,m,this.layers,{...options,shapeVariation:this.display.shapeVariation,
        colorVariation:this.display.colorVariation},reduced);
      this.colorEngine.update(now, dt, options, m, this.layers, reduced, this.geometry.values, {
        ...a,
        beatPhase: this.audio.beatPhase,
        silent: this.audio.silent,
      });
      if (!this.serverState || (now - this.serverSyncedAt >= 2500)) {
        const [lead, strength] = this._selectLocalLead(a);
        this.leadEffect = lead;
        this.leadStrength = strength;
      }
    }

    scene(quality, reduced, now=performance.now()) {
      const a = this.audio.values, m = this.mood, d = this.display;
      const activity = this.audio.activity;
      const mp = this.activeMotionProfile();
      const scale = (value, gain) => clamp(value * gain * d.sensitivity * activity, 0, 1.22);
      const low = [scale(a.sub,d.low), scale(a.bass,d.low), scale(a.low_mids,d.mid), scale(a.mid,d.mid)];
      const high = [scale(a.high,d.high), scale(a.flux,d.energy), a.centroid, a.width*activity];
      const onset = scale(a.onset, d.hit * (.65 + .35 * mp.transientPunch));
      const beat = scale(a.beat * .68 + a.kick * .32, d.hit * (.75 + .25 * mp.bassBreath));
      const motion = this.opts.calm ? .29 : reduced ? .34 : 1;
      const hits = [beat*motion, onset*motion, scale(a.transient, d.hit * mp.transientPunch)*motion, a.chroma*a.tonality*activity];
      const contrast = .74 + .24 * m.energy + .14 * m.impact - .08 * m.release;
      const glowLevel = clamp(d.glow * (contrast + this.accent * .22 + m.brightness * .10), .12, 1.45);
      for (let i = 0; i < 48; i++) {
        const gain = i < 15 ? d.low : i < 34 ? d.mid : d.high;
        this.bins[i] = clamp(this.audio.bins[i] * d.sensitivity * gain);
      }
      const colors = this.colorEngine.colors;
      for (let c = 0; c < 3; c++) this.color[c] = this.layers.reduce((sum, item) => sum + item.weight * colors[item.id][2][c], 0);
      const canFlash = !this.opts.noFlash && d.flash > .01 && !reduced && !this.opts.calm;
      const degraded = Boolean(quality?.degraded);
      const rawEffects = this.opts.effects || {};
      const impulsesMaster = rawEffects.impulses !== false && d.impulseStrength > .01;
      let effect = {
        ...rawEffects,
        impulses: impulsesMaster && !reduced && !this.opts.calm,
        waves: Boolean(rawEffects.waves) && impulsesMaster && !reduced && !this.opts.calm,
        snareRings: rawEffects.snareRings !== false && impulsesMaster && !reduced && !this.opts.calm,
        echoRings: rawEffects.echoRings !== false && impulsesMaster && !reduced && !this.opts.calm,
        hatShimmer: rawEffects.hatShimmer !== false && impulsesMaster && !reduced && !this.opts.calm,
        glitchContour: rawEffects.glitchContour !== false && impulsesMaster && !reduced && !this.opts.calm,
        vocalRibbons: rawEffects.vocalRibbons !== false && impulsesMaster,
        instrumentWaves: rawEffects.instrumentWaves !== false && impulsesMaster && !reduced && !this.opts.calm,
        trails: Boolean(rawEffects.trails) && !reduced && !this.opts.calm,
        sparks: Boolean(rawEffects.sparks) && canFlash && !reduced && !this.opts.calm,
      };
      if (degraded) {
        // Under heavy load, shed decorative particles/glow/bloom first while keeping crisp hit & color reactions alive
        effect = { ...effect, particles: false, dust: false, orbit: false, trails: false, glow: false, bloom: false };
      }

      // Separate musical voice signals & single-lead priority attenuation
      const cues = this.opts.effects.scene;
      const lead = this.leadEffect || 'idle';
      const intenseLead = lead === 'drop' || lead === 'glitch';
      const secondaryAtten = intenseLead ? .42 : 1;
      const snareLeadScale = lead === 'snare' ? 1.15 : intenseLead ? .65 : 1;
      const hatLeadScale = lead === 'hat' ? 1.1 : (intenseLead || lead === 'kick') ? .50 : 1;
      const instLeadScale = (lead === 'piano' || lead === 'guitar' || lead === 'synth' || lead === 'build') ? 1.08 : secondaryAtten;

      const kickCompress = clamp(a.kick * motion * clamp(d.hit * mp.bassBreath, 0, 1.5), 0, 1);
      const bassFlow = clamp(a.bassline * motion * clamp(d.low * mp.bassDeform, 0, 1.6), 0, 1.35);
      const synthConf = cues && a.synth >= INSTRUMENT_CONFIDENCE_GATE ? a.synth : 0;
      const guitarConf = cues && a.guitar >= INSTRUMENT_CONFIDENCE_GATE ? a.guitar : 0;
      const pianoConf = cues && a.piano >= INSTRUMENT_CONFIDENCE_GATE ? a.piano : 0;
      const synthFlow = clamp(synthConf * (.65 + .35 * m.lift) * instLeadScale, 0, 1);
      const buildOpen = clamp(a.build * motion * (.62 + .38 * synthFlow), 0, 1);
      const snarePulse = clamp(Math.max(this.audio.snarePulse || 0, a.snareBand) * motion * snareLeadScale, 0, 1);
      const hatShimmer = clamp(Math.max(this.audio.hatShimmer || 0, a.hatBand) * motion * hatLeadScale, 0, 1);
      const guitarPluck = guitarConf ? clamp(Math.max(this.audio.guitarPluck || 0, guitarConf * a.flux) * motion * instLeadScale, 0, 1) : 0;
      const glitchTear = clamp(Math.max(this.audio.glitchTear || 0, a.glitch || 0) * motion, 0, 1);

      // Kick briefly compresses silhouette; build opens silhouette ahead of drop; bassline drives sustained deformation
      const radius = Math.min(this.opts.ring === 'disabled' ? .66 : .57,
        .54 * d.size * (1 + motion * (
          .014 * Math.sin(this.time * 1.34)
          + .034 * mp.bassBreath * low[0]
          - .018 * kickCompress
          + .022 * mp.bassBreath * (this.audio.kickPos || 0)
          + .028 * buildOpen
        )));
      const stage = this.director.presentation(this.opts, byId[this.style], m, a);
      const instrument = [pianoConf, guitarConf, synthConf];
      const bassDeformDrive = (.32 + .52 * low[1] + .28 * low[0] + .18 * bassFlow) * mp.bassDeform;

      // Per-layer music reaction signal (source, threshold, gain, decay) + shared seed & soloLayer
      const rawLayers = this.opts.effectLayers || effectLayerDefaults;
      const mergedLayers = {};
      const sourceLevels = {
        auto: Math.max(a.rms || 0, kickCompress * .9, snarePulse * .85),
        kick: kickCompress,
        bass: bassFlow,
        snare: snarePulse,
        hat: hatShimmer,
        guitar: guitarPluck,
        synth: synthFlow,
        drop: Math.max(this.colorEngine.dropStrength || 0, a.peak || 0),
      };
      const layerSignals = {};
      for (const lid of ['sparks', 'dust', 'waves', 'trails', 'orbit', 'burst']) {
        const cfg = { ...(effectLayerDefaults?.[lid] || {}), ...(rawLayers?.[lid] || {}) };
        mergedLayers[lid] = cfg;
        const rawSig = sourceLevels[cfg.source] ?? sourceLevels.auto;
        const above = rawSig > (cfg.threshold ?? .2)
          ? clamp((rawSig - (cfg.threshold ?? .2)) / Math.max(.08, 1 - (cfg.threshold ?? .2)) * (cfg.gain ?? 1), 0, 1.8)
          : 0;
        const prev = this.layerDrive[lid] || 0;
        const decayRate = clamp(cfg.decay ?? 1, .1, 2.5);
        this.layerDrive[lid] = above > prev ? above : prev * Math.max(0, 1 - .075 * decayRate);
        layerSignals[lid] = Number(this.layerDrive[lid].toFixed(3));
      }

      const sceneOut = {
        engine: this.opts.engine || 'native',
        milkdropPreset: this.opts.milkdropPreset || 'auto',
        motionProfile: mp,
        leadEffect: lead,
        leadStrength: this.leadStrength || 0,
        degraded,
        qualityMeta: {
          fluidSize: quality.fluidSize || 160,
          historyScale: quality.historyScale || .78,
          milkdropScale: quality.milkdropScale || .88,
          bloomScale: quality.bloomScale || .50,
          aa: quality.aa ?? .85,
        },
        kickCompress,
        bassFlow,
        snarePulse,
        hatShimmer,
        guitarPluck,
        synthFlow,
        buildOpen,
        glitchTear,
        effectLayers: mergedLayers,
        layerSignals,
        soloLayer: this.soloLayer,
        randomSeed: this.randomSeed,
        impulseConfig: {
          strength: clamp(d.impulseStrength ?? 1, 0, 2),
          reach: clamp(d.impulseReach ?? 1, .4, 1.8),
          speed: clamp(d.impulseSpeed ?? 1, .4, 2),
        },
        fastAccent: {
          strength: this.colorEngine.fastAccentStrength,
          hue: this.colorEngine.fastAccentHue,
          kind: this.colorEngine.fastAccentKind,
          paletteStep: this.colorEngine.paletteStep,
          drop: this.colorEngine.dropStrength,
        },
        kickElastic: clamp((this.audio.kickPos || 0) * motion * clamp(d.hit * mp.bassBreath, 0, 1.6), -1, 1),
        pianoNotes: cues && pianoConf > 0 ? (this.audio.pianoNotes || []) : (cues ? (this.audio.pianoNotes || []) : []),
        particle: stage.particle, canFlash, instrument, grain: this.opts.grain && !this.opts.calm && !degraded,
        exposure: clamp(d.brightness, .05, 1.45),
        spatial: [a.pan, a.bassline, a.melody, cues ? a.distortion : 0],
        event: [Math.max(0, (now - this.audio.lastAccent) / 1000), Math.max(0, (now - this.audio.pulseAt) / 1000), a.hatBand, a.hat],
        audioFX: [cues ? a.reverb : 0, a.echoDelay, a.echo, cues ? a.rain : 0],
        time: this.time, morph: this.geometry.values, layers: this.layers, weights: this.weights, colors, color: this.color,
        opacity: d.opacity, ring: stage.ring, effects: effect, radius, activity, reduced,
        low, high, hits, accent: canFlash ? this.accent : 0, light: [clamp(.42 + .58 * glowLevel, .15, 1.38), a.rms, clamp(m.air * d.ambience, 0, 1.15), a.dynamic * .55 + m.impact * .45],
        phrase: [m.lift, m.impact, m.release, this.audio.beatPhase],
        cues: [m.vocal, m.air, m.water, m.grit], bloom: effect.bloom ? clamp(glowLevel * (reduced ? .20 : .48), 0, .72) : 0,
        deform: clamp(d.deform * motion * (bassDeformDrive + .22 * m.texture + .24 * m.lift), 0, 2.25),
        detail: quality.detail, points: degraded ? Math.min(quality.points, 280) : quality.points, density: clamp(d.density * (.62 + .34 * m.texture + .28 * m.impact), .1, 1.65),
        particleMaxTotal: Math.max(60, Math.min(1200, Math.round(Number(this.opts.particleMaxTotal) || 480))),
        particleOverloadMode: this.opts.particleOverloadMode || 'auto',
        degraded,
        bins: this.bins, wave: this.audio.wave,
      };
      this.lastTelemetry = {
        leadEffect: lead,
        leadStrength: Number((this.leadStrength || 0).toFixed(2)),
        kickCompress: Number(kickCompress.toFixed(2)),
        bassFlow: Number(bassFlow.toFixed(2)),
        snarePulse: Number(snarePulse.toFixed(2)),
        hatShimmer: Number(hatShimmer.toFixed(2)),
        guitarPluck: Number(guitarPluck.toFixed(2)),
        glitchTear: Number(glitchTear.toFixed(2)),
        dropStrength: Number((this.colorEngine.dropStrength || 0).toFixed(2)),
        reduced,
        degraded,
        canFlash,
        randomSeed: this.randomSeed,
        soloLayer: this.soloLayer,
        layerSignals,
      };
      return sceneOut;
    }
  }

  window.HearShapeVisualMotion = VisualMotion;
})();
