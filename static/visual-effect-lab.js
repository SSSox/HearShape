(() => {
  'use strict';

  const LAYER_META = [
    ['sparks', 'Искры', 'Резкие всплески частиц на ударах и акцентах'],
    ['dust', 'Пыль', 'Мягкая атмосферная взвесь вокруг сферы'],
    ['waves', 'Волны', 'Круговые импульсы и контурные волны от ритма'],
    ['trails', 'Шлейф', 'Орбитальные световые линии, тянущиеся за движением'],
    ['orbit', 'Орбита', 'Планетарные кольца и спутники вокруг сферы'],
    ['burst', 'Вспышки', 'Энергетические радиальные разряды на дропах и пиках'],
  ];
  const LAYER_PRESETS = [
    ['minimal', 'Чистая сфера', 'Минимум частиц, фокус на геометрии сферы', {
      effects: { particles: false, sparks: false, dust: true, orbit: false, trails: false, waves: false },
      layers: {
        sparks: { enabled: false }, dust: { enabled: true, maxParticles: 50, opacity: .42, size: .75, speed: .5 },
        waves: { enabled: false }, trails: { enabled: false }, orbit: { enabled: false }, burst: { enabled: false },
      },
    }],
    ['atmosphere', 'Атмосфера', 'Плавная пыль, орбиты и мягкие шлейфы', {
      effects: { particles: true, sparks: false, dust: true, orbit: true, trails: true, waves: false },
      layers: {
        sparks: { enabled: false },
        dust: { enabled: true, shape: 'dot', maxParticles: 180, opacity: .78, size: .95, speed: .7, direction: 'orbit', rotation: .45 },
        waves: { enabled: true, shape: 'ring', opacity: .55, spread: 1.15 },
        trails: { enabled: true, shape: 'streak', trailLength: 1.5, opacity: .82, speed: .9, direction: 'orbit' },
        orbit: { enabled: true, shape: 'dot', maxParticles: 140, opacity: .82, rotation: .85, attraction: .4 },
        burst: { enabled: false },
      },
    }],
    ['club', 'Клуб / Энергия', 'Яркие искры на бочке, волны и дроп-вспышки', {
      effects: { particles: true, sparks: true, dust: true, orbit: false, trails: true, waves: true },
      layers: {
        sparks: { enabled: true, shape: 'spark', maxParticles: 180, size: 1.25, speed: 1.6, source: 'kick', gain: 1.5, trailLength: 1.3 },
        dust: { enabled: true, maxParticles: 90, opacity: .55 },
        waves: { enabled: true, shape: 'ring', size: 1.3, spread: 1.35, speed: 1.25, source: 'kick', opacity: .95 },
        trails: { enabled: true, shape: 'streak', speed: 1.35, gain: 1.25, opacity: .88 },
        orbit: { enabled: false },
        burst: { enabled: true, shape: 'diamond', maxParticles: 150, size: 1.35, speed: 1.5, source: 'drop', gain: 1.45 },
      },
    }],
    ['cosmos', 'Космос / Шторм', 'Максимум глубины: ромбы, вихри, орбиты и кольца', {
      effects: { particles: true, sparks: true, dust: true, orbit: true, trails: true, waves: true },
      layers: {
        sparks: { enabled: true, shape: 'diamond', maxParticles: 210, rotation: 1.1, spread: 1.35, speed: 1.35, sizeJitter: .55 },
        dust: { enabled: true, shape: 'ring', maxParticles: 220, opacity: .82, spread: 1.4, rotation: .6 },
        waves: { enabled: true, shape: 'diamond', size: 1.2, spread: 1.3, rotation: .8, trailLength: 1.2 },
        trails: { enabled: true, shape: 'streak', maxParticles: 140, trailLength: 1.75, rotation: 1.2, speed: 1.2 },
        orbit: { enabled: true, shape: 'ring', maxParticles: 180, rotation: 1.3, spread: 1.25, attraction: .35 },
        burst: { enabled: true, shape: 'spark', maxParticles: 160, size: 1.25, spread: 1.4, trailLength: 1.3 },
      },
    }],
  ];
  const LAYER_SEARCH_DEFS = [
    ['enabled', 'Слой включён', 'включить выключить слой частицы'],
    ['size', 'Размер частиц', 'масштаб величина толщина'],
    ['shape', 'Форма частиц', 'точка искра кольцо ромб штрих'],
    ['brightness', 'Яркость слоя', 'свет свечение'],
    ['opacity', 'Прозрачность слоя', 'видимость альфа'],
    ['colorMode', 'Режим цвета слоя', 'палитра акцент свой цвет'],
    ['color', 'Свой цвет слоя', 'цвет краска'],
    ['glow', 'Свечение частиц', 'ореол glow bloom'],
    ['trailLength', 'Длина шлейфа', 'хвост след trail'],
    ['speed', 'Скорость частиц', 'темп быстро'],
    ['direction', 'Направление движения', 'орбита вверх центр радиально'],
    ['rotation', 'Вращение потока', 'вихрь кручение спираль'],
    ['attraction', 'Притяжение к сфере', 'гравитация отталкивание'],
    ['spread', 'Размах частиц', 'радиус область'],
    ['lifetime', 'Время жизни частиц', 'длительность затухание'],
    ['source', 'Источник музыкальной реакции', 'бочка бас малый хэт гитара синт дроп'],
    ['threshold', 'Порог срабатывания слоя', 'чувствительность триггер'],
    ['gain', 'Сила реакции слоя', 'усиление амплитуда'],
    ['decay', 'Скорость затухания слоя', 'спад плавность'],
    ['sizeJitter', 'Разброс размера', 'случайность хаос jitter'],
    ['speedJitter', 'Разброс скорости', 'случайность неравномерность'],
    ['dirJitter', 'Разброс направления', 'случайность хаос'],
    ['spawnChance', 'Вероятность появления частиц', 'плотность шанс'],
    ['maxParticles', 'Лимит частиц слоя', 'лимит максимум нагрузка fps'],
    ['priority', 'Приоритет слоя', 'важность порядок'],
    ['degradeOrder', 'Порядок отключения при лагах', 'fps деградация нагрузка'],
  ];
  const SHAPE_OPTIONS = [['dot', 'Точка'], ['spark', 'Искра'], ['ring', 'Кольцо'], ['diamond', 'Ромб'], ['streak', 'Штрих']];
  const DIR_OPTIONS = [['outward', 'От сферы'], ['orbit', 'Орбита'], ['up', 'Вверх'], ['inward', 'К центру'], ['radial', 'Радиально']];
  const COLOR_MODE_OPTIONS = [['palette', 'Из палитры'], ['accent', 'Акцентный'], ['custom', 'Свой цвет']];
  const SOURCE_OPTIONS = [
    ['auto', 'Авто (общий сигнал)'], ['kick', 'Бочка'], ['bass', 'Бас'], ['snare', 'Малый барабан'],
    ['hat', 'Хай-хэт'], ['guitar', 'Гитара'], ['synth', 'Синтезатор'], ['drop', 'Дроп / переход'],
  ];
  const TEST_PRESETS = [
    ['kick', 'Бочка', 'Чёткие удары бочки 120 BPM — проверяет упругое сжатие силуэта'],
    ['bass', 'Бас', 'Протяжный суб-бас без ударов — проверяет плавную деформацию формы'],
    ['guitar', 'Гитара', 'Щипковые аккорды гитары — проверяет струнные волны и уверенность ≥ 0.25'],
    ['glitch', 'Глитч', 'Серия из 4 микро-атак за 0.32 с — проверяет разрывы контура'],
    ['drop', 'Дроп', 'Нарастание билда и резкий дроп — проверяет сдвиг палитры и кульминацию'],
    ['dense', 'Плотный микс', 'Бочка + бас + малый + хэт + синт + вокал — проверяет приоритет ведущего эффекта'],
  ];
  const LEAD_LABELS = {
    idle: 'Ожидание сигнала',
    drop: 'Дроп / кульминация',
    glitch: 'Глитч-разрыв',
    kick: 'Бочка (сжатие силуэта)',
    snare: 'Малый барабан (короткая кромка)',
    piano: 'Пианино',
    guitar: 'Гитара (направленный рисунок)',
    synth: 'Синтезатор (плавный объём)',
    build: 'Нарастание (подъём перед дропом)',
    bass: 'Бас (деформация формы)',
    hat: 'Хай-хэт (рябь края)',
  };

  function make(tag, className, text) {
    const el = document.createElement(tag);
    if (className) el.className = className;
    if (text) el.textContent = text;
    return el;
  }

  function setOptions(sel, opts) {
    sel.replaceChildren(...opts.map(([v, l]) => new Option(l, v)));
  }

  /** Build one deterministic 30 Hz telemetry frame for a 3.2s looping test phrase. */
  function buildTestFrame(preset, elapsedSec) {
    const loop = elapsedSec % 3.2;
    const beatPeriod = 0.5; // 120 BPM
    const beatPos = (loop % beatPeriod) / beatPeriod;
    const beatIdx = Math.floor(loop / beatPeriod);
    let kick = 0, bass = 0, sub = 0, snare = 0, hat = 0, guitar = 0, synth = 0, vocal = 0, glitch = 0, build = 0, peak = 0, onset = 0, flux = 0;

    if (preset === 'kick') {
      kick = Math.exp(-beatPos * 14.0);
      sub = 0.14 + 0.78 * kick;
      bass = 0.12 + 0.38 * kick;
      onset = kick * 0.96;
      flux = kick * 0.82;
    } else if (preset === 'bass') {
      const waveLfo = 0.5 + 0.5 * Math.sin(loop * 2.1);
      sub = 0.72 + 0.24 * waveLfo;
      bass = 0.78 + 0.20 * waveLfo;
      kick = 0.04;
      onset = 0.08;
      flux = 0.12;
    } else if (preset === 'guitar') {
      const strumPos = (loop % 0.4) / 0.4;
      const pluck = Math.exp(-strumPos * 8.5);
      guitar = 0.76 + 0.18 * pluck;
      bass = 0.24;
      onset = pluck * 0.72;
      flux = 0.32 + 0.56 * pluck;
    } else if (preset === 'glitch') {
      const inBurst = (loop % 1.6) < 0.36;
      const subPulse = Math.exp(-((loop % 0.08) / 0.08) * 10.0);
      glitch = inBurst ? 0.88 : 0.04;
      onset = inBurst ? 0.82 * subPulse : 0.05;
      flux = inBurst ? 0.84 : 0.08;
      hat = inBurst ? 0.65 * subPulse : 0.05;
    } else if (preset === 'drop') {
      if (loop < 1.55) {
        const ramp = loop / 1.55;
        build = 0.25 + 0.72 * ramp;
        synth = 0.45 + 0.45 * ramp;
        hat = Math.exp(-((loop * 8) % 1) * 9.0) * (0.3 + 0.5 * ramp);
        bass = 0.22 + 0.32 * ramp;
        onset = hat * 0.6;
      } else {
        const after = loop - 1.55;
        const dropBurst = Math.exp(-after * 4.5);
        kick = Math.max(dropBurst, Math.exp(-beatPos * 12.0));
        peak = after < 0.38 ? 0.96 : 0.52;
        sub = 0.48 + 0.50 * kick;
        bass = 0.52 + 0.44 * kick;
        snare = (beatIdx % 2 === 1) ? Math.exp(-beatPos * 13.0) : 0;
        synth = 0.72;
        onset = Math.max(dropBurst, kick * 0.9);
        flux = 0.68;
      }
    } else {
      // Dense club mix: simultaneous kick, bass, snare, 16th hats, synth, guitar, vocal & periodic drop peak
      kick = Math.exp(-beatPos * 12.0);
      snare = (beatIdx % 2 === 1) ? Math.exp(-beatPos * 13.5) : 0;
      hat = Math.exp(-((beatPos * 4) % 1) * 14.0) * 0.72;
      sub = 0.45 + 0.50 * kick;
      bass = 0.58 + 0.35 * kick;
      synth = 0.68;
      guitar = 0.46;
      vocal = 0.55;
      build = 0.35 + 0.35 * (0.5 + 0.5 * Math.sin(loop * 1.9));
      peak = (beatIdx === 4 && beatPos < 0.28) ? 0.86 : 0.58;
      onset = Math.min(1, Math.max(kick, snare * 0.9, hat * 0.45));
      flux = 0.52 + 0.38 * onset;
    }

    const mid = Math.min(1, 0.16 + 0.48 * snare + 0.38 * guitar + 0.34 * synth);
    const high = Math.min(1, 0.10 + 0.68 * hat + 0.32 * glitch + 0.24 * guitar);
    const rms = Math.min(1, 0.22 + 0.45 * Math.max(kick, bass * 0.85, snare * 0.8, guitar * 0.75, glitch * 0.7));
    const bins = [];
    const wave = [];
    for (let i = 0; i < 48; i++) {
      const u = i / 47;
      const bL = Math.exp(-u * 5.2) * Math.max(sub, bass, kick);
      const bM = Math.exp(-Math.pow((u - 0.44) / 0.22, 2)) * mid;
      const bH = Math.exp(-Math.pow((u - 0.84) / 0.18, 2)) * high;
      bins.push(Number(Math.min(1, Math.max(0, bL + bM + bH)).toFixed(3)));
      wave.push(Number((0.55 * Math.sin(elapsedSec * 11 + i * 0.4) * Math.max(bass, kick) + 0.25 * Math.sin(elapsedSec * 24 + i * 0.9) * mid).toFixed(3)));
    }
    return {
      silent: false,
      rms: Number(rms.toFixed(3)),
      sub: Number(sub.toFixed(3)),
      bass: Number(bass.toFixed(3)),
      low_mids: Number(Math.min(1, bass * 0.65 + guitar * 0.45).toFixed(3)),
      mid: Number(mid.toFixed(3)),
      high: Number(high.toFixed(3)),
      centroid: Number(Math.min(1, 0.25 + 0.45 * high + 0.2 * mid).toFixed(3)),
      tonality: guitar > 0.3 || bass > 0.5 ? 0.82 : 0.55,
      chroma: Number((0.5 + 0.45 * Math.sin(elapsedSec * 0.8)).toFixed(3)),
      rhythm: preset === 'bass' ? 0.22 : 0.86,
      percussive: Number(Math.min(1, onset + snare * 0.4).toFixed(3)),
      tempo: 0.65,
      dynamic: Number(Math.min(1, 0.25 + onset * 0.65).toFixed(3)),
      build: Number(build.toFixed(3)),
      peak: Number(peak.toFixed(3)),
      release: Number((preset === 'drop' && loop >= 1.55 ? 0.65 : 0.18).toFixed(3)),
      reprise: Number((preset === 'drop' && loop >= 1.55 && loop < 1.9 ? 0.78 : 0.22).toFixed(3)),
      onset: Number(onset.toFixed(3)),
      beat: Number(Math.max(kick, snare * 0.7).toFixed(3)),
      kick: Number(kick.toFixed(3)),
      snare: Number(snare.toFixed(3)),
      snareBand: Number(snare.toFixed(3)),
      hat: Number(hat.toFixed(3)),
      hatBand: Number(hat.toFixed(3)),
      glitch: Number(glitch.toFixed(3)),
      transient: Number(onset.toFixed(3)),
      flux: Number(flux.toFixed(3)),
      complexity: preset === 'dense' ? 0.88 : 0.45,
      ambience: preset === 'bass' ? 0.65 : 0.32,
      width: 0.58,
      pan: Number((0.25 * Math.sin(elapsedSec * 1.1)).toFixed(3)),
      bassline: Number(bass.toFixed(3)),
      melody: Number(Math.max(guitar, synth).toFixed(3)),
      harmony: Number(Math.max(bass * 0.5, synth * 0.7).toFixed(3)),
      beatPhase: Number(beatPos.toFixed(3)),
      bins,
      wave,
      scene: { vocal, guitar, synth, piano: preset === 'dense' ? 0.32 : 0, rain: 0, reverb: preset === 'bass' ? 0.5 : 0.22 },
    };
  }

  /** Lightweight pure WebAudio synth so users can HEAR kick vs bass vs guitar vs glitch vs drop during tests! */
  class TestSynthAudio {
    constructor() {
      this.ctx = null;
      this.lastBeatIdx = -1;
      this.lastStepIdx = -1;
    }

    _ensure() {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return null;
      if (!this.ctx) this.ctx = new AC();
      if (this.ctx.state === 'suspended') this.ctx.resume().catch(() => {});
      return this.ctx;
    }

    reset() {
      this.lastBeatIdx = -1;
      this.lastStepIdx = -1;
    }

    _kick(ctx, t, gainVal = 0.22) {
      const osc = ctx.createOscillator(), g = ctx.createGain();
      osc.type = 'sine';
      osc.frequency.setValueAtTime(148, t);
      osc.frequency.exponentialRampToValueAtTime(42, t + 0.11);
      g.gain.setValueAtTime(gainVal, t);
      g.gain.exponentialRampToValueAtTime(0.001, t + 0.16);
      osc.connect(g).connect(ctx.destination);
      osc.start(t); osc.stop(t + 0.17);
    }

    _bassNote(ctx, t, freq = 58, dur = 0.44, gainVal = 0.15) {
      const osc = ctx.createOscillator(), f = ctx.createBiquadFilter(), g = ctx.createGain();
      osc.type = 'sawtooth';
      osc.frequency.setValueAtTime(freq, t);
      f.type = 'lowpass'; f.frequency.setValueAtTime(180, t);
      g.gain.setValueAtTime(0.001, t);
      g.gain.linearRampToValueAtTime(gainVal, t + 0.05);
      g.gain.exponentialRampToValueAtTime(0.001, t + dur);
      osc.connect(f).connect(g).connect(ctx.destination);
      osc.start(t); osc.stop(t + dur + 0.02);
    }

    _pluck(ctx, t, freqs, gainVal = 0.11) {
      for (const freq of freqs) {
        const osc = ctx.createOscillator(), g = ctx.createGain();
        osc.type = 'triangle';
        osc.frequency.setValueAtTime(freq, t);
        g.gain.setValueAtTime(gainVal, t);
        g.gain.exponentialRampToValueAtTime(0.001, t + 0.26);
        osc.connect(g).connect(ctx.destination);
        osc.start(t); osc.stop(t + 0.27);
      }
    }

    _click(ctx, t, freq = 1800, gainVal = 0.09) {
      const osc = ctx.createOscillator(), g = ctx.createGain();
      osc.type = 'square';
      osc.frequency.setValueAtTime(freq, t);
      g.gain.setValueAtTime(gainVal, t);
      g.gain.exponentialRampToValueAtTime(0.001, t + 0.032);
      osc.connect(g).connect(ctx.destination);
      osc.start(t); osc.stop(t + 0.036);
    }

    tick(preset, elapsedSec, enabled) {
      if (!enabled) return;
      const ctx = this._ensure();
      if (!ctx) return;
      const t = ctx.currentTime;
      const loop = elapsedSec % 3.2;
      const beatIdx = Math.floor(elapsedSec / 0.5);
      const stepIdx = Math.floor(elapsedSec / 0.125);

      if (preset === 'kick' && beatIdx !== this.lastBeatIdx) {
        this.lastBeatIdx = beatIdx;
        this._kick(ctx, t, 0.24);
      } else if (preset === 'bass' && beatIdx !== this.lastBeatIdx) {
        this.lastBeatIdx = beatIdx;
        const notes = [55, 55, 65.4, 49];
        this._bassNote(ctx, t, notes[beatIdx % notes.length], 0.46, 0.16);
      } else if (preset === 'guitar' && stepIdx !== this.lastStepIdx) {
        this.lastStepIdx = stepIdx;
        if (stepIdx % 3 === 0) {
          const chords = [[261.6, 329.6, 392], [220, 261.6, 329.6], [174.6, 220, 261.6], [196, 246.9, 293.7]];
          this._pluck(ctx, t, chords[Math.floor(stepIdx / 3) % chords.length], 0.07);
        }
      } else if (preset === 'glitch' && stepIdx !== this.lastStepIdx) {
        this.lastStepIdx = stepIdx;
        if ((loop % 1.6) < 0.36) this._click(ctx, t, 900 + ((stepIdx * 577) % 2400), 0.1);
      } else if (preset === 'drop' && stepIdx !== this.lastStepIdx) {
        this.lastStepIdx = stepIdx;
        if (loop < 1.55) {
          this._click(ctx, t, 440 + (loop / 1.55) * 1400, 0.06);
        } else if (beatIdx !== this.lastBeatIdx) {
          this.lastBeatIdx = beatIdx;
          this._kick(ctx, t, 0.26);
          this._bassNote(ctx, t, 55, 0.42, 0.14);
        }
      } else if (preset === 'dense' && stepIdx !== this.lastStepIdx) {
        this.lastStepIdx = stepIdx;
        this._click(ctx, t, 5200, 0.025);
        if (beatIdx !== this.lastBeatIdx) {
          this.lastBeatIdx = beatIdx;
          this._kick(ctx, t, 0.2);
          this._bassNote(ctx, t, beatIdx % 2 ? 65.4 : 55, 0.42, 0.11);
          if (beatIdx % 2 === 1) this._click(ctx, t, 320, 0.08);
        }
      }
    }
  }

  class HearShapeEffectLab {
    constructor(controls) {
      this.controls = controls;
      this.synth = new TestSynthAudio();
      this.activePreset = '';
      this.soundEnabled = false;
      this.timer = null;
      this.startedAt = 0;
      this.baselineConfig = null;
      this.compareBefore = false;
      this.soloLayer = '';
      try {
        this.selectedLayer = localStorage.getItem('hearshape_last_effect_layer') || 'sparks';
      } catch {
        this.selectedLayer = 'sparks';
      }
      if (!LAYER_META.some(([id]) => id === this.selectedLayer)) this.selectedLayer = 'sparks';
      this.pinnedKeys = this._loadPins();
      this.telemetryEl = null;
      this.warnEl = null;
      this.beforeAfterBtn = null;
      this.soundBtn = null;
      this.testButtons = new Map();
      this.layerFormHost = null;
      this.renderedLayerId = '';
      this.layerControls = new Map();
      this.layerDetails = null;
      this.soloBtn = null;
      this.seedLabel = null;
      this.searchInputs = [];
      this.pinsHosts = [];
    }

    _loadPins() {
      try {
        const raw = JSON.parse(localStorage.getItem('hearshape_pinned_controls') || '[]');
        return Array.isArray(raw) ? raw.filter(x => typeof x === 'string').slice(0, 10) : [];
      } catch {
        return [];
      }
    }

    _savePins() {
      try { localStorage.setItem('hearshape_pinned_controls', JSON.stringify(this.pinnedKeys)); } catch {}
    }

    togglePin(fieldKey) {
      if (this.pinnedKeys.includes(fieldKey)) {
        this.pinnedKeys = this.pinnedKeys.filter(k => k !== fieldKey);
      } else {
        this.pinnedKeys = [...this.pinnedKeys, fieldKey].slice(-10);
      }
      this._savePins();
      this.renderPins();
    }

    /** Mount compact Effect Test & Before/After Lab inside the Sphere tab. */
    mountTestStrip(parent) {
      const tr = (k, fb) => (window.HearShapeI18n ? window.HearShapeI18n.t(k) : fb);
      const card = make('div', 'effect-lab-card');
      const head = make('div', 'effect-lab-head');
      head.append(
        make('strong', '', tr('lab.test_strip', 'Тест музыкальных реакций')),
      );
      const headActs = make('div', 'visual-actions');
      const renderSoundBtn = () => {
        const icon = this.soundEnabled
          ? '<svg class="icon-inline" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14"/></svg>'
          : '<svg class="icon-inline" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><line x1="23" y1="9" x2="17" y2="15"/><line x1="17" y1="9" x2="23" y2="15"/></svg>';
        this.soundBtn.innerHTML = `${icon}<span>${this.soundEnabled ? 'Звук теста (вкл)' : 'Звук теста (выкл)'}</span>`;
        this.soundBtn.classList.toggle('is-active-tab', Boolean(this.soundEnabled));
      };
      this.soundBtn = this.controls.button('Звук теста (выкл)', () => {
        this.soundEnabled = !this.soundEnabled;
        this.soundBtn.setAttribute('aria-pressed', String(this.soundEnabled));
        renderSoundBtn();
      }, 'btn-with-icon');
      renderSoundBtn();
      this.soundBtn.setAttribute('aria-pressed', 'false');
      this.soundBtn.title = 'По умолчанию без звука, чтобы тестовый сигнал не попадал в системный захват';
      const snapBeforeBtn = this.controls.button('Зафиксировать «До»', () => {
        if (!this.controls.config?.visual) return;
        this.baselineConfig = structuredClone(this.controls.config.visual);
        this.compareBefore = false;
        this._syncCompareUi();
        this.controls.setStatusText('Текущие настройки зафиксированы как «До». Теперь меняйте параметры и сравнивайте.');
      });
      snapBeforeBtn.setAttribute('data-pro-only', '1');
      this.beforeAfterBtn = this.controls.button('До / После: После', () => this.toggleBeforeAfter());
      this.beforeAfterBtn.setAttribute('aria-pressed', 'false');
      this.beforeAfterBtn.setAttribute('data-pro-only', '1');
      headActs.append(this.soundBtn, snapBeforeBtn, this.beforeAfterBtn);
      head.append(headActs);

      const btnRow = make('div', 'effect-test-row');
      this.testButtons.clear();
      for (const [id, label, tip] of TEST_PRESETS) {
        const b = this.controls.button(label, () => this.toggleTest(id));
        b.title = tip;
        b.setAttribute('aria-pressed', 'false');
        btnRow.append(b);
        this.testButtons.set(id, b);
      }
      this.stopBtn = this.controls.button('Стоп', () => this.stopTest(), 'danger-btn');
      this.stopBtn.disabled = !this.activePreset;
      btnRow.append(this.stopBtn);

      this.telemetryEl = make('div', 'effect-telemetry-line', 'Нажмите тест («Бочка», «Бас», «Плотный микс»…), чтобы увидеть ведущий сигнал и сравнить «До / После».');
      this.warnEl = make('div', 'effect-warn-line');
      this.warnEl.hidden = true;

      card.append(head, btnRow, this.telemetryEl, this.warnEl);
      parent.append(card);
    }

    toggleTest(presetId) {
      if (this.activePreset === presetId) {
        this.stopTest();
        return;
      }
      if (!this.baselineConfig && this.controls.config?.visual) {
        this.baselineConfig = structuredClone(this.controls.config.visual);
      }
      this.activePreset = presetId;
      if (this.stopBtn) this.stopBtn.disabled = false;
      this.startedAt = performance.now();
      this.synth.reset();
      for (const [id, btn] of this.testButtons) {
        const on = id === presetId;
        btn.setAttribute('aria-pressed', String(on));
        btn.classList.toggle('is-on', on);
      }
      if (!this.timer) {
        this.timer = setInterval(() => this._tickTest(), 33);
      }
      this._tickTest();
    }

    stopTest() {
      this.activePreset = '';
      if (this.stopBtn) this.stopBtn.disabled = true;
      if (this.timer) { clearInterval(this.timer); this.timer = null; }
      for (const btn of this.testButtons.values()) {
        btn.setAttribute('aria-pressed', 'false');
        btn.classList.remove('is-on');
      }
      if (this.compareBefore) {
        this.compareBefore = false;
        this._syncCompareUi();
        this.controls.apply();
      }
      this.controls.visualizer.disconnectAudio();
      if (this.telemetryEl) {
        this.telemetryEl.textContent = 'Тест остановлен — сфера снова слушает живой аудиопоток.';
      }
      this.renderWarnings();
    }

    toggleBeforeAfter() {
      if (!this.baselineConfig && this.controls.config?.visual) {
        this.baselineConfig = structuredClone(this.controls.config.visual);
      }
      this.compareBefore = !this.compareBefore;
      this._syncCompareUi();
      const cfg = this.compareBefore ? this.baselineConfig : this.controls.config?.visual;
      if (cfg) this.controls.visualizer.configure(cfg);
      this.renderWarnings();
    }

    _syncCompareUi() {
      if (!this.beforeAfterBtn) return;
      this.beforeAfterBtn.setAttribute('aria-pressed', String(this.compareBefore));
      this.beforeAfterBtn.classList.toggle('is-on', this.compareBefore);
      this.beforeAfterBtn.textContent = this.compareBefore ? 'До / После: ДО (исходные)' : 'До / После: ПОСЛЕ (текущие)';
    }

    _tickTest() {
      if (!this.activePreset) return;
      const elapsed = (performance.now() - this.startedAt) / 1000;
      const frame = buildTestFrame(this.activePreset, elapsed);
      this.controls.visualizer.ingestVizFrame(frame);
      this.synth.tick(this.activePreset, elapsed, this.soundEnabled);
      const t = this.controls.visualizer.getTelemetry?.() || {};
      const leadName = LEAD_LABELS[t.leadEffect] || t.leadEffect || '—';
      const leadPct = Math.round((t.leadStrength || 0) * 100);
      const kickPct = Math.round((t.kickCompress || 0) * 100);
      const bassPct = Math.round((t.bassFlow || 0) * 100);
      const modeTag = this.compareBefore ? '[ДО]' : '[ПОСЛЕ]';
      if (this.telemetryEl) {
        this.telemetryEl.textContent = `${modeTag} Ведущий сигнал: ${leadName} (${leadPct}%) · Бочка ${kickPct}% · Бас ${bassPct}% · до ${t.effectiveFps || 60} FPS`;
      }
      this.renderLayerTelemetry(t);
      this.renderWarnings();
    }

    isLayerEnabled(lid, visualCfg = null) {
      const v = visualCfg || this.controls.config?.visual || {};
      const lcfg = v.effectLayers?.[lid] || {};
      const effOn = Object.hasOwn(v.effects || {}, lid) ? v.effects[lid] !== false : true;
      return lcfg.enabled !== false && effOn;
    }

    renderLayerTelemetry(tel = null) {
      if (!this.layerTelemetryEl) return;
      const t = tel || this.controls.visualizer.getTelemetry?.() || {};
      const lid = this.selectedLayer || 'sparks';
      const meta = LAYER_META.find(([id]) => id === lid);
      const v = this.controls.config?.visual || {};
      const lcfg = v.effectLayers?.[lid] || {};
      const srcLabel = (SOURCE_OPTIONS.find(([id]) => id === (lcfg.source || 'auto')) || ['', lcfg.source || 'Авто'])[1];
      const enabled = this.isLayerEnabled(lid, v);
      const soloHidden = Boolean(this.soloLayer && this.soloLayer !== lid);
      const emitting = Boolean(this.activePreset) || Number(t.rms || 0) > 0.03 || Number(t.leadStrength || 0) > 0.05;
      let stateTxt = 'Выключен (эмиссия остановлена)';
      if (enabled) {
        if (soloHidden) stateTxt = 'Включён · скрыт режимом «Соло»';
        else if (emitting) stateTxt = 'Включён · эмиссия активна';
        else stateTxt = 'Включён · ожидает сигнала';
      }
      const maxP = Number(lcfg.maxParticles || 120);
      const lead = LEAD_LABELS[t.leadEffect] || t.leadEffect || 'Ожидание';
      const fps = t.effectiveFps || 60;
      this.layerTelemetryEl.textContent = `Слой «${meta?.[1] || lid}»: ${stateTxt} · Источник: ${srcLabel} · Лимит: ${maxP} шт · Ведущий сигнал: ${lead} · до ${fps} FPS`;
    }

    renderWarnings() {
      if (!this.warnEl || !this.controls.config?.visual) return;
      const v = this.compareBefore && this.baselineConfig ? this.baselineConfig : this.controls.config.visual;
      const t = this.controls.visualizer.getTelemetry?.() || {};
      const warns = [];
      if (v.effects?.impulses === false) warns.push('Главный тумблер «Импульсы» выключен — волны и кольца скрыты');
      if (v.noFlash) warns.push('«Отключить вспышки» сдерживает яркие искры и световые всплески');
      if (t.reduced) warns.push('Уменьшенное движение ослабляет амплитуду и глитч-разрывы (до 30 FPS)');
      if (t.degraded || v.profile === 'eco') warns.push('Профиль Eco / просадка FPS снижает число декоративных слоёв');
      if (this.soloLayer) {
        const meta = LAYER_META.find(([id]) => id === this.soloLayer);
        warns.push(`Включено «Соло слоя»: показывается только «${meta ? meta[1] : this.soloLayer}»`);
      }
      this.warnEl.hidden = warns.length === 0;
      this.warnEl.textContent = warns.join(' · ');
    }

    setSolo(layerId) {
      this.soloLayer = this.soloLayer === layerId ? '' : layerId;
      this.controls.visualizer.setSoloLayer?.(this.soloLayer);
      this._syncSoloBtn();
      this.renderWarnings();
    }

    _syncSoloBtn() {
      if (!this.soloBtn) return;
      const active = this.soloLayer === this.selectedLayer;
      this.soloBtn.setAttribute('aria-pressed', String(active));
      this.soloBtn.classList.toggle('is-on', active);
      const meta = LAYER_META.find(([id]) => id === this.selectedLayer);
      this.soloBtn.textContent = active ? `Соло: только ${meta?.[1] || this.selectedLayer} (выкл)` : `Соло слоя «${meta?.[1] || this.selectedLayer}»`;
    }

    /** Mount Full 5-Group Per-Layer Particle & Effects Editor inside the Sphere tab (open by default!). */
    mountLayerEditor(parent) {
      const tr = (k, fb) => (window.HearShapeI18n ? window.HearShapeI18n.t(k) : fb);
      const sec = this.controls.section(parent, tr('lab.layer_editor', 'Расширенный редактор частиц и эффектов (6 слоёв)'), true, { proOnly: true });
      this.layerDetails = sec.parentElement;
      const scopeNote = make('div', 'layer-editor-top');
      scopeNote.append(
        make('span', 'scope-pill', 'Во всех синхронизированных окнах'),
      );
      const seedWrap = make('div', 'visual-actions');
      this.seedLabel = make('span', 'seed-pill', 'Зерно: 42137');
      const shuffleBtn = this.controls.button('Перемешать', () => {
        const nextSeed = 1 + Math.floor(Math.random() * 999990);
        this.controls.config.visual.randomSeed = nextSeed;
        this.controls.changed('visual', false);
        this.refreshLayerEditor();
        this.controls.setStatusText(`Новое зерно случайности: ${nextSeed} (синхронизировано с OBS и виджетом).`);
      });
      seedWrap.append(this.seedLabel, shuffleBtn);
      scopeNote.append(seedWrap);
      sec.append(scopeNote);

      // Instant Layer Atmosphere Presets & Solo at top for quick tweaking
      const presetRow = make('div', 'layer-presets-row');
      presetRow.append(make('span', 'pins-label', 'Любимые наборы:'));
      for (const [, plabel, ptip, pcfg] of LAYER_PRESETS) {
        const pb = this.controls.button(plabel, () => this.applyLayerPreset(pcfg, plabel), 'quick-pill');
        pb.title = ptip;
        presetRow.append(pb);
      }
      sec.append(presetRow);

      // One row of layer tabs: each tab shows whether its layer is on and its particle budget.
      const tabRow = make('div', 'layer-tab-row');
      tabRow.setAttribute('role', 'group');
      this.layerTabBtns = new Map();
      for (const [id, label, desc] of LAYER_META) {
        const btn = this.controls.button('', () => {
          this.selectLayer(id);
        }, 'layer-tab');
        btn.title = desc;
        const dot = make('span', 'layer-tab-dot');
        dot.setAttribute('aria-hidden', 'true');
        const count = make('span', 'layer-tab-count');
        btn.append(dot, make('span', 'layer-tab-name', label), count);
        tabRow.append(btn);
        this.layerTabBtns.set(id, btn);
      }
      this.soloBtn = this.controls.button('Соло слоя', () => this.setSolo(this.selectedLayer), 'layer-solo-btn');
      this.layerTelemetryEl = make('div', 'effect-telemetry-line', 'Телеметрия слоя: выберите слой выше для просмотра источника, бюджета и FPS.');
      const telemetryRow = make('div', 'layer-telemetry-row');
      telemetryRow.append(this.layerTelemetryEl, this.soloBtn);
      sec.append(tabRow, telemetryRow);

      this.layerFormHost = make('div', 'layer-form-host');
      sec.append(this.layerFormHost);
      this.renderedLayerId = '';
      this.refreshLayerEditor();
    }

    selectLayer(id) {
      if (!LAYER_META.some(([lid]) => lid === id)) return;
      this.selectedLayer = id;
      try { localStorage.setItem('hearshape_last_effect_layer', id); } catch {}
      if (this.soloLayer) {
        this.soloLayer = id;
        this.controls.visualizer.setSoloLayer?.(id);
      }
      this.refreshLayerEditor(true);
    }

    applyLayerPreset(preset, label) {
      const v = this.controls.config?.visual;
      if (!v) return;
      if (!v.effects) v.effects = {};
      if (!v.effectLayers) v.effectLayers = {};
      Object.assign(v.effects, preset.effects || {});
      const allDefs = window.HearShapeVisualPresets?.effectLayerDefaults || {};
      for (const [lid, patch] of Object.entries(preset.layers || {})) {
        v.effectLayers[lid] = { ...(allDefs[lid] || {}), ...(v.effectLayers[lid] || {}), ...patch };
      }
      this.controls.changed('visual', true);
      this.controls.setStatusText(`Применён набор слоёв «${label}».`);
    }

    refreshLayerEditor(forceRebuild = false) {
      if (!this.layerFormHost || !this.controls.config?.visual) return;
      const v = this.controls.config.visual;
      if (this.seedLabel) this.seedLabel.textContent = `Зерно: ${v.randomSeed || 42137}`;
      for (const [id, btn] of this.layerTabBtns || []) {
        const active = id === this.selectedLayer;
        btn.classList.toggle('is-on', active);
        btn.setAttribute('aria-pressed', String(active));
      }
      this._syncSoloBtn();

      const allDefaults = window.HearShapeVisualPresets?.effectLayerDefaults || {};
      if (!v.effectLayers) v.effectLayers = {};
      for (const [id] of LAYER_META) {
        if (!v.effectLayers[id]) v.effectLayers[id] = structuredClone(allDefaults[id] || {});
      }

      for (const [id, btn] of this.layerTabBtns || []) {
        const on = this.isLayerEnabled(id, v);
        btn.classList.toggle('is-layer-on', on);
        const count = btn.querySelector('.layer-tab-count');
        if (count) count.textContent = on ? String(v.effectLayers[id]?.maxParticles || 100) : '';
      }

      const lid = this.selectedLayer;
      const defaults = allDefaults[lid] || {};
      const layer = v.effectLayers[lid];

      // In-place sync when staying on the same layer — NEVER destroy active sliders mid-drag!
      if (!forceRebuild && this.renderedLayerId === lid && this.layerControls.size > 0) {
        for (const [key, binding] of this.layerControls) {
          const val = key === 'enabled' ? this.isLayerEnabled(lid, v) : (layer[key] ?? defaults[key]);
          if (binding.type === 'check') {
            if (document.activeElement !== binding.el) binding.el.checked = Boolean(val);
          } else if (binding.type === 'slider') {
            if (document.activeElement !== binding.range) binding.range.value = String(val ?? binding.min);
            if (document.activeElement !== binding.num && document.activeElement !== binding.range) {
              binding.num.value = String(Math.round((val ?? binding.min) * binding.mult));
            }
          } else if (document.activeElement !== binding.el) {
            binding.el.value = String(val ?? '');
          }
        }
        this.renderLayerTelemetry();
        this.renderWarnings();
        return;
      }

      this.renderedLayerId = lid;
      this.layerControls.clear();

      const commit = (key, val) => {
        // Always write to the LIVE config object (server replies replace config.visual on save!)
        const liveV = this.controls.config?.visual;
        if (!liveV) return;
        if (!liveV.effectLayers) liveV.effectLayers = {};
        if (!liveV.effectLayers[lid]) liveV.effectLayers[lid] = structuredClone(defaults);
        const liveLayer = liveV.effectLayers[lid];
        liveLayer[key] = val;
        if (key === 'enabled') {
          if (Object.hasOwn(liveV.effects || {}, lid)) liveV.effects[lid] = Boolean(val);
          else if (val && ['sparks', 'dust', 'waves', 'trails', 'orbit'].includes(lid)) {
            if (!liveV.effects) liveV.effects = {};
            liveV.effects[lid] = true;
          }
        } else if (liveLayer.enabled !== false && ['sparks', 'dust', 'waves', 'trails', 'orbit'].includes(lid)) {
          // Ensure layer visibly shows up when user starts tuning it!
          if (liveV.effects && liveV.effects[lid] === false) liveV.effects[lid] = true;
        }
        this.controls.changed('visual', false);
        this.renderLayerTelemetry();
        this.renderWarnings();
      };

      const makeGroup = (title) => {
        const box = make('div', 'layer-group-box');
        box.append(make('div', 'layer-group-title', title));
        const grid = make('div', 'visual-grid');
        box.append(grid);
        return { box, grid };
      };

      const addSlider = (grid, key, label, help, min, max, step = .05, unit = '%', mult = 100) => {
        const row = make('label', 'visual-field');
        row.dataset.layerField = key;
        const lblWrap = make('div', 'field-label-col');
        lblWrap.append(make('span', '', label), make('small', 'field-help-inline', help));
        const wrap = make('div', 'visual-range-wrap');
        const range = make('input', 'visual-range');
        range.type = 'range'; range.min = min; range.max = max; range.step = step;
        range.value = String(layer[key] ?? defaults[key] ?? min);
        const num = make('input', 'visual-num-input');
        num.type = 'number';
        num.min = String(Math.round(min * mult));
        num.max = String(Math.round(max * mult));
        num.step = String(mult === 1 ? step : Math.max(1, Math.round(step * mult)));
        num.value = String(Math.round((layer[key] ?? defaults[key] ?? min) * mult));
        const u = make('span', 'visual-unit', unit);
        range.addEventListener('input', () => {
          const val = range.valueAsNumber;
          if (!Number.isFinite(val)) return;
          num.value = String(Math.round(val * mult));
          commit(key, val);
        });
        const commitNumInput = (snapText = false) => {
          const raw = num.valueAsNumber;
          if (!Number.isFinite(raw)) return;
          const clamped = Math.max(min, Math.min(max, raw / mult));
          if (snapText) num.value = String(Math.round(clamped * mult));
          range.value = String(clamped);
          commit(key, clamped);
        };
        num.addEventListener('input', () => commitNumInput(false));
        num.addEventListener('change', () => commitNumInput(true));
        wrap.append(range, num, u);
        row.append(lblWrap, wrap);
        grid.append(row);
        this.layerControls.set(key, { type: 'slider', range, num, min, mult, row });
      };

      const addSelect = (grid, key, label, help, opts) => {
        const row = make('label', 'visual-field');
        row.dataset.layerField = key;
        const lblWrap = make('div', 'field-label-col');
        lblWrap.append(make('span', '', label), make('small', 'field-help-inline', help));
        const sel = make('select', 'ctrl-select');
        setOptions(sel, opts);
        sel.value = String(layer[key] ?? defaults[key] ?? opts[0][0]);
        sel.addEventListener('change', () => commit(key, sel.value));
        row.append(lblWrap, sel);
        grid.append(row);
        this.layerControls.set(key, { type: 'select', el: sel, row });
      };

      const addCheck = (grid, key, label, help) => {
        const row = make('label', 'visual-field');
        row.dataset.layerField = key;
        const lblWrap = make('div', 'field-label-col');
        lblWrap.append(make('span', '', label), make('small', 'field-help-inline', help));
        const box = make('input');
        box.type = 'checkbox';
        box.checked = key === 'enabled' ? this.isLayerEnabled(lid, v) : Boolean(layer[key] ?? defaults[key]);
        box.addEventListener('change', () => commit(key, box.checked));
        row.append(lblWrap, box);
        grid.append(row);
        this.layerControls.set(key, { type: 'check', el: box, row });
      };

      const addColor = (grid, key, label, help) => {
        const row = make('label', 'visual-field');
        row.dataset.layerField = key;
        const lblWrap = make('div', 'field-label-col');
        lblWrap.append(make('span', '', label), make('small', 'field-help-inline', help));
        const inp = make('input');
        inp.type = 'color';
        inp.value = layer[key] || defaults[key] || '#7698ff';
        inp.addEventListener('input', () => commit(key, inp.value));
        row.append(lblWrap, inp);
        grid.append(row);
        this.layerControls.set(key, { type: 'color', el: inp, row });
      };

      const gTrig = makeGroup('Что запускает эффект (музыкальный сигнал)');
      addCheck(gTrig.grid, 'enabled', 'Слой включён', 'Включает или отключает этот слой без сброса его параметров');
      addSelect(gTrig.grid, 'source', 'Источник реакции', 'Какой музыкальный сигнал запускает этот слой', SOURCE_OPTIONS);
      addSlider(gTrig.grid, 'threshold', 'Порог срабатывания', 'Минимальная громкость сигнала для реакции', 0, .95);
      addSlider(gTrig.grid, 'gain', 'Интенсивность реакции', 'Насколько сильно сигнал разгоняет слой', 0, 2.5);
      addSlider(gTrig.grid, 'decay', 'Скорость затухания', 'Как быстро эффект успокаивается после удара', .1, 2.5);

      const gLook = makeGroup('Как выглядит и движется');
      addSelect(gLook.grid, 'shape', 'Форма', 'Визуальная форма отдельной частицы', SHAPE_OPTIONS);
      addSlider(gLook.grid, 'size', 'Размер частиц', 'Меняет масштаб отдельной частицы или толщину волны', .3, 2.5);
      addSlider(gLook.grid, 'brightness', 'Яркость', 'Усиливает или смягчает свечение слоя', 0, 2);
      addSlider(gLook.grid, 'opacity', 'Прозрачность', 'Общая видимость слоя поверх сферы', 0, 1);
      addSelect(gLook.grid, 'colorMode', 'Режим цвета', 'Брать цвет из текущей палитры или задать вручную', COLOR_MODE_OPTIONS);
      addColor(gLook.grid, 'color', 'Свой цвет', 'Используется при режиме цвета «Свой цвет»');
      addSlider(gLook.grid, 'glow', 'Свечение', 'Ореол вокруг каждой частицы', 0, 2);
      addSlider(gLook.grid, 'trailLength', 'Длина шлейфа', 'Сколько тянется след за движущейся частицей', 0, 2);
      addSlider(gLook.grid, 'speed', 'Скорость', 'Темп движения частиц или распространения волны', .1, 3);
      addSelect(gLook.grid, 'direction', 'Направление', 'Траектория полёта относительно центра сферы', DIR_OPTIONS);
      addSlider(gLook.grid, 'rotation', 'Вращение', 'Закручивание потока по или против часовой стрелки', -2, 2);
      addSlider(gLook.grid, 'attraction', 'Притяжение к сфере', 'Положительное тянет к центру, отрицательное — отталкивает', -1, 1);
      addSlider(gLook.grid, 'spread', 'Размах', 'Насколько далеко частицы или волны улетают от сферы', 0, 2);
      addSlider(gLook.grid, 'lifetime', 'Время жизни', 'Как долго частица остаётся видимой', .2, 3);

      const gCap = makeGroup('Разброс и лимит частиц слоя');
      addSlider(gCap.grid, 'sizeJitter', 'Разброс размера', 'Насколько сильно частицы отличаются по величине', 0, 1);
      addSlider(gCap.grid, 'speedJitter', 'Разброс скорости', 'Неравномерность движения между частицами', 0, 1);
      addSlider(gCap.grid, 'dirJitter', 'Разброс направления', 'Хаотичность траекторий', 0, 1);
      addSlider(gCap.grid, 'spawnChance', 'Вероятность появления', 'Доля активных частиц на каждом импульсе', .1, 1);
      addSlider(gCap.grid, 'maxParticles', 'Лимит частиц слоя', 'Жёсткий потолок частиц только для этого слоя (отдельно от плотности всей сферы)', 10, 400, 10, 'шт', 1);
      addSlider(gCap.grid, 'priority', 'Приоритет слоя', 'Более высокий приоритет выигрывает при плотном миксе', 1, 5, 1, '', 1);
      addSlider(gCap.grid, 'degradeOrder', 'Порядок отключения при лагах', '1 отключается первым при просадке FPS, 5 — последним', 1, 5, 1, '', 1);

      const resetLayerBtn = this.controls.button('Сбросить этот слой', () => {
        const liveV = this.controls.config?.visual;
        if (!liveV) return;
        if (!liveV.effectLayers) liveV.effectLayers = {};
        liveV.effectLayers[lid] = structuredClone(defaults);
        this.controls.changed('visual', false);
        this.refreshLayerEditor(true);
      }, 'danger-btn');

      this.layerFormHost.replaceChildren(gTrig.box, gLook.box, gCap.box, resetLayerBtn);
      this.renderLayerTelemetry();
      this.renderWarnings();
    }

    /** Mount Search-Across-ALL-Settings + Pinned Frequent Controls bar (works across Sphere, Layers, OBS, Widget & App settings). */
    mountSearchAndPins(parent) {
      const tr = (k, fb) => (window.HearShapeI18n ? window.HearShapeI18n.t(k) : fb);
      const box = make('div', 'settings-search-box');
      const input = make('input', 'history-search-input');
      input.type = 'search';
      input.placeholder = tr('lab.search_ph', 'Поиск по всем настройкам (вспышки, частицы, форма, шлейф, шрифт, приватность, локально)…');
      input.setAttribute('aria-label', tr('lab.search_ph', 'Поиск по настройкам'));
      const results = make('div', 'search-results-list');
      results.hidden = true;
      const pinsHost = make('div', 'pinned-controls-bar');
      pinsHost.hidden = true;
      this.searchInputs.push(input);
      this.pinsHosts.push(pinsHost);

      const SYNONYMS = {
        noFlash: 'вспышки свет мерцание flash',
        flash: 'вспышки световые акценты свет',
        hit: 'бочка удары бит kick',
        low: 'бас низкие бочка sub',
        impulseStrength: 'импульсы волны сила яркость',
        impulseReach: 'импульсы размах волны кольца',
        textWrap: 'перенос прокрутка обрезать длинное название marquee',
        textScale: 'размер шрифт текст',
        font: 'шрифт типографика текст',
        calm: 'спокойный уменьшенное движение 30 fps',
        fps: 'кадры производительность fps',
        mixStyle: 'второй стиль смешивание',
        allowMelodyInObs: 'мелодия кавер обс эфир',
        colorAccentStrength: 'цвет акцент оттенок дроп сильная доля палитра',
        colorAccentInterval: 'интервал смена оттенка цвет палитра серия ударов',
      };
      const APP_SHORTCUTS = [
        { key: 'app.offlineModeCheck', label: 'Распознавать только локально (без облака)', groupLabel: 'Звук', hay: 'локально оффлайн offline без интернета облако', elId: 'offlineModeCheck', openSettings: 'audio' },
        { key: 'app.privacyCheck', label: 'Режим приватности (блокировка речи)', groupLabel: 'Звук', hay: 'приватность речь звонки privacy', elId: 'privacyModeCheck', openSettings: 'audio' },
        { key: 'app.persistHistoryCheck', label: 'Сохранять историю между запусками', groupLabel: 'Звук', hay: 'история сохранять архив csv', elId: 'persistHistoryCheck', openSettings: 'audio' },
        { key: 'app.pauseListeningBtn', label: 'Пауза прослушивания', groupLabel: 'Шапка', hay: 'пауза стоп прослушивание захват', elId: 'pauseListeningBtn', switchView: 'scene' },
        { key: 'app.melodySearchBtn', label: 'Поиск по мелодии / каверу / инструменталу', groupLabel: 'Сцена', hay: 'мелодия кавер инструментал пианино гитара cover humming', elId: 'melodySearchBtn', switchView: 'scene' },
      ];

      const runSearch = () => {
        const q = input.value.trim().toLowerCase();
        if (!q) { results.hidden = true; results.replaceChildren(); return; }
        const hits = [];
        for (const entry of this.controls.fields) {
          const label = entry.searchLabel || entry.row?.querySelector('span')?.textContent || entry.key;
          const hay = (label + ' ' + entry.key + ' ' + (SYNONYMS[entry.key] || '')).toLowerCase();
          if (hay.includes(q)) {
            hits.push({
              fk: entry.group + '.' + entry.key,
              label,
              groupLabel: entry.group === 'overlay' ? 'OBS' : entry.group === 'widget' ? 'Виджет' : 'Сфера',
              jump: () => this.jumpToField(entry),
            });
          }
        }
        // Also search all per-layer particle & effect parameters!
        for (const [pkey, plabel, phay] of LAYER_SEARCH_DEFS) {
          if ((plabel + ' ' + pkey + ' ' + phay + ' частицы слои эффекты').toLowerCase().includes(q)) {
            hits.push({
              fk: 'layer.' + pkey,
              label: `${plabel} (слой частиц)`,
              groupLabel: 'Частицы',
              jump: () => this.jumpToLayerField(pkey),
            });
          }
        }
        // Also search main app settings & Scene tools!
        for (const sc of APP_SHORTCUTS) {
          if ((sc.label + ' ' + sc.hay).toLowerCase().includes(q)) {
            hits.push({
              fk: sc.key,
              label: sc.label,
              groupLabel: sc.groupLabel,
              jump: () => this.jumpToAppShortcut(sc),
            });
          }
        }
        results.hidden = false;
        if (!hits.length) {
          results.replaceChildren(make('div', 'search-empty', `По запросу «${q}» настройки не найдены`));
          return;
        }
        const items = hits.slice(0, 10).map((hit) => {
          const row = make('div', 'search-hit-row');
          const goBtn = make('button', 'search-hit-btn', hit.label);
          goBtn.type = 'button';
          goBtn.append(make('span', 'search-hit-group', hit.groupLabel));
          goBtn.addEventListener('click', () => {
            hit.jump();
            results.hidden = true;
          });
          const pinBtn = make('button', 'pin-star-btn', this.pinnedKeys.includes(hit.fk) ? '★' : '☆');
          pinBtn.type = 'button';
          pinBtn.title = 'Закрепить в быстром доступе';
          pinBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            this.togglePin(hit.fk);
            pinBtn.textContent = this.pinnedKeys.includes(hit.fk) ? '★' : '☆';
          });
          row.append(goBtn, pinBtn);
          return row;
        });
        results.replaceChildren(...items);
      };
      input.addEventListener('input', runSearch);
      box.append(input, results, pinsHost);
      parent.append(box);
      this.renderPins();
    }

    jumpToLayerField(fieldKey) {
      window.hearshapeSwitchView?.('orb');
      if (this.layerDetails) {
        this.controls.revealLocalProTarget?.(this.layerDetails);
        this.layerDetails.open = true;
      }
      this.refreshLayerEditor(false);
      const binding = this.layerControls.get(fieldKey);
      const row = binding?.row || this.layerFormHost?.querySelector(`[data-layer-field="${fieldKey}"]`);
      if (!row) return;
      this.controls.revealLocalProTarget?.(row);
      row.scrollIntoView?.({ behavior: 'smooth', block: 'center' });
      row.classList.add('field-highlight');
      setTimeout(() => row.classList.remove('field-highlight'), 1500);
      (binding?.range || binding?.el)?.focus?.();
    }

    jumpToAppShortcut(sc) {
      if (sc.openSettings) window.hearshapeOpenSettings?.(sc.openSettings);
      else if (sc.switchView) window.hearshapeSwitchView?.(sc.switchView);
      const el = document.getElementById(sc.elId);
      if (!el) return;
      const target = el.closest?.('.settings-row') || el;
      target.scrollIntoView?.({ behavior: 'smooth', block: 'center' });
      target.classList.add('field-highlight');
      setTimeout(() => target.classList.remove('field-highlight'), 1500);
      el.focus?.();
    }

    jumpToField(entry) {
      if (!entry?.row) return;
      // Switch to the owning main tab & Overlay sub-tab automatically so cross-tab search ALWAYS lands visibly!
      if (entry.group === 'overlay' || entry.group === 'widget') {
        window.hearshapeSwitchView?.('overlay');
        this.controls.switchOverlaySub?.(entry.group === 'widget' ? 'windows' : 'obs');
      } else {
        window.hearshapeSwitchView?.('orb');
      }
      // Reveal targeted control locally (never changing global ui_mode) & open collapsed <details> ancestors
      this.controls.revealLocalProTarget?.(entry.row);
      let cur = entry.row.parentElement;
      while (cur) {
        if (cur.tagName === 'DETAILS') cur.open = true;
        cur = cur.parentElement;
      }
      entry.row.hidden = false;
      entry.row.scrollIntoView?.({ behavior: 'smooth', block: 'center' });
      entry.row.classList.add('field-highlight');
      setTimeout(() => entry.row.classList.remove('field-highlight'), 1500);
      entry.control?.focus?.();
    }

    renderPins() {
      if (!this.pinsHosts.length) return;
      const items = [];
      for (const k of this.pinnedKeys) {
        if (k.startsWith('layer.')) {
          const pkey = k.slice(6);
          const def = LAYER_SEARCH_DEFS.find(([id]) => id === pkey);
          if (def) items.push({ key: k, label: def[1], jump: () => this.jumpToLayerField(pkey) });
        } else {
          const entry = this.controls.fieldMap.get(k);
          if (entry) items.push({ key: k, label: entry.searchLabel || entry.row?.querySelector('span')?.textContent || entry.key, jump: () => this.jumpToField(entry) });
        }
      }
      for (const host of this.pinsHosts) {
        host.hidden = items.length === 0;
        if (!items.length) { host.replaceChildren(); continue; }
        const chips = items.map(({ key, label, jump }) => {
          const wrap = make('span', 'pinned-chip');
          const jumpBtn = make('button', 'pinned-jump', '★ ' + label);
          jumpBtn.type = 'button';
          jumpBtn.addEventListener('click', jump);
          const unpin = make('button', 'pinned-remove', '×');
          unpin.type = 'button';
          unpin.title = 'Открепить';
          unpin.addEventListener('click', () => this.togglePin(key));
          wrap.append(jumpBtn, unpin);
          return wrap;
        });
        host.replaceChildren(make('span', 'pins-label', 'Закреплённые:'), ...chips);
      }
    }
  }

  window.HearShapeEffectLab = HearShapeEffectLab;
  window.HearShapeBuildTestFrame = buildTestFrame;
})();
