(() => {
  'use strict';

  // Per-style audio-reactive motion character so different styles react distinctly to the same track:
  // bassDeform (bass sculptural bend), attackFlash (transient light accent), phraseHue (color sweep across phrase),
  // pace (time speed), bassBreath (sub/kick radius breathing), transientPunch (attack sharpness).
  const familyMotion = {
    optical: { bassDeform: 1.15, attackFlash: 0.65, phraseHue: 1.15, pace: 0.92, bassBreath: 1.10, transientPunch: 0.85 },
    energy:  { bassDeform: 0.85, attackFlash: 1.45, phraseHue: 1.00, pace: 1.18, bassBreath: 0.95, transientPunch: 1.45 },
    cosmic:  { bassDeform: 0.95, attackFlash: 0.72, phraseHue: 1.38, pace: 0.82, bassBreath: 1.05, transientPunch: 0.80 },
    solid:   { bassDeform: 1.18, attackFlash: 1.15, phraseHue: 0.85, pace: 1.04, bassBreath: 1.15, transientPunch: 1.20 },
    organic: { bassDeform: 1.22, attackFlash: 0.55, phraseHue: 1.28, pace: 0.88, bassBreath: 1.20, transientPunch: 0.75 },
  };
  const styleMotionOverrides = {
    liquid:      { bassDeform: 1.62, attackFlash: 0.36, phraseHue: 0.42, pace: 0.86, bassBreath: 1.52, transientPunch: 0.72 },
    plasma:      { bassDeform: 0.74, attackFlash: 1.82, phraseHue: 0.58, pace: 1.26, bassBreath: 0.82, transientPunch: 1.72 },
    aurora:      { bassDeform: 0.88, attackFlash: 0.30, phraseHue: 1.85, pace: 0.78, bassBreath: 0.96, transientPunch: 0.62 },
    hyperwave:   { bassDeform: 0.82, attackFlash: 1.55, phraseHue: 1.05, pace: 1.24, bassBreath: 0.92, transientPunch: 1.58 },
    pulse:       { bassDeform: 0.92, attackFlash: 1.60, phraseHue: 0.95, pace: 1.20, bassBreath: 1.35, transientPunch: 1.60 },
    metal:       { bassDeform: 1.48, attackFlash: 1.18, phraseHue: 0.72, pace: 1.06, bassBreath: 1.30, transientPunch: 1.25 },
    ocean:       { bassDeform: 1.42, attackFlash: 0.38, phraseHue: 1.20, pace: 0.82, bassBreath: 1.36, transientPunch: 0.65 },
    sakura:      { bassDeform: 1.08, attackFlash: 0.45, phraseHue: 1.48, pace: 0.84, bassBreath: 1.08, transientPunch: 0.72 },
    iridescence: { bassDeform: 1.05, attackFlash: 0.58, phraseHue: 1.65, pace: 0.90, bassBreath: 1.02, transientPunch: 0.80 },
    nebula:      { bassDeform: 0.90, attackFlash: 0.52, phraseHue: 1.62, pace: 0.76, bassBreath: 1.05, transientPunch: 0.70 },
    obsidian:    { bassDeform: 1.36, attackFlash: 1.35, phraseHue: 0.70, pace: 1.12, bassBreath: 1.38, transientPunch: 1.42 },
  };

  // Anchor colors and preferred energy, atmosphere, brightness, rhythm, texture, and lift.
  const styles = [
    ['liquid', 'Liquid Glass', ['#384af4','#aa45ec','#fc8864'], [.31,.65,.29,.23,.26,.30], 'optical'],
    ['iridescence', 'Iridescence', ['#9079f5','#37d9ca','#f7b5f2'], [.34,.78,.57,.23,.36,.40], 'optical'],
    ['plasma', 'Plasma', ['#4075f7','#8d4de8','#fd76cf'], [.82,.31,.65,.65,.62,.73], 'energy'],
    ['nebula', 'Nebula', ['#289bef','#4647ce','#ef73da'], [.34,.87,.37,.22,.61,.30], 'cosmic', 1],
    ['aurora', 'Aurora', ['#25d498','#65d8e4','#c479ec'], [.31,.87,.54,.29,.38,.60], 'optical'],
    ['hyperwave', 'Hyperwave', ['#3069e8','#2de0df','#e465dd'], [.75,.28,.70,.82,.36,.68], 'energy'],
    ['stardust', 'Stardust', ['#4d79ed','#9d80e3','#ffc991'], [.39,.77,.68,.31,.63,.34], 'cosmic', 2],
    ['prism', 'Prismatic', ['#3c70dc','#66e5ce','#f388cd'], [.47,.48,.70,.35,.48,.34], 'solid'],
    ['metal', 'Liquid Metal', ['#4e8fc2','#283356','#edc3a1'], [.67,.31,.42,.52,.36,.49], 'solid'],
    ['fractal', 'Fractal', ['#6171db','#b364e8','#f6a565'], [.54,.47,.58,.50,.83,.59], 'energy'],
    ['singularity', 'Singularity', ['#585def','#e6834e','#ffda9d'], [.80,.66,.43,.47,.47,.83], 'cosmic'],
    ['sakura', 'Sakura Bloom', ['#9b6acb','#f08fae','#fff0ce'], [.36,.58,.54,.34,.34,.55], 'organic'],
    ['ocean', 'Ocean Pulse', ['#246bcc','#2cb8b2','#d4f2d5'], [.36,.68,.32,.44,.39,.42], 'organic'],
    ['pulse', 'Energy Pulse', ['#2646e1','#4d8de9','#39e3cc'], [.68,.30,.48,.78,.39,.50], 'energy'],
    ['particles', 'Particle Universe', ['#eb83b4','#8a80e9','#59d6e5'], [.54,.47,.66,.50,.66,.48], 'cosmic', 0],
    ['obsidian', 'Obsidian', ['#da391d','#a62430','#ff984b'], [.83,.27,.32,.59,.64,.67], 'solid'],
    ['mosaic', 'Glitch Mosaic', ['#477ebe','#65d49c','#ec77c2'], [.72,.21,.55,.72,.72,.53], 'solid'],
    ['vortex', 'Chromatic Vortex', ['#6a58f1','#3bd6c2','#ff7855'], [.78,.54,.62,.69,.75,.77], 'energy', 3],
    ['bio', 'Bioluminescence', ['#3753af','#4fdeba','#be67ef'], [.47,.78,.47,.41,.77,.50], 'organic'],
  ].map(([id, label, colors, character, family, points]) => ({
    id, label, colors, character, family, points,
    motionProfile: { ...familyMotion[family], ...(styleMotionOverrides[id] || {}) },
  }));

  const palettes = {
    dream: ['#8397ff','#8a60da','#fca4d8'], lofi: ['#34a2a8','#7179d0','#fab86c'],
    electronic: ['#1738fc','#925cff','#34f3f1'], synth: ['#5364ff','#ba31ad','#ff9854'],
    ambient: ['#21c99e','#567ef4','#cca8f6'], rock: ['#ee431b','#87152d','#ffb953'],
  };
  const profiles = {
    eco:       { fps: 30,  resolution: .75,  dprCap: 1.0, max: 720,  detail: .32, points: 2400,  fluidSize: 96,  historyScale: .50, milkdropScale: .60, bloomScale: .40, aa: .35 },
    streamer:  { fps: 60,  resolution: 1.00, dprCap: 1.5, max: 1080, detail: .55, points: 4500,  fluidSize: 128, historyScale: .65, milkdropScale: .78, bloomScale: .50, aa: .65 },
    balanced:  { fps: 60,  resolution: 1.25, dprCap: 2.0, max: 1440, detail: .72, points: 8600,  fluidSize: 160, historyScale: .78, milkdropScale: .88, bloomScale: .50, aa: .85 },
    high:      { fps: 60,  resolution: 1.50, dprCap: 2.0, max: 1920, detail: .88, points: 10500, fluidSize: 192, historyScale: .88, milkdropScale: .96, bloomScale: .55, aa: 1.00 },
    ultra:     { fps: 120, resolution: 1.75, dprCap: 2.5, max: 2560, detail: 1.0, points: 12000, fluidSize: 224, historyScale: 1.00, milkdropScale: 1.00, bloomScale: .60, aa: 1.15 },
    cinematic: { fps: 60,  resolution: 2.00, dprCap: 3.0, max: 3200, detail: 1.0, points: 12000, fluidSize: 256, historyScale: 1.00, milkdropScale: 1.00, bloomScale: .65, aa: 1.25 },
  };
  const effectLayerDefaults = {
    sparks: {
      enabled: true, size: 1, shape: 'spark', brightness: 1.15, opacity: .92,
      colorMode: 'accent', color: '#ff9868', glow: 1.1, trailLength: 1,
      speed: 1.25, direction: 'outward', rotation: .25, attraction: 0, spread: 1, lifetime: .85,
      source: 'snare', threshold: .24, gain: 1.1, decay: 1,
      sizeJitter: .35, speedJitter: .35, dirJitter: .4, spawnChance: .85,
      maxParticles: 120, priority: 3, degradeOrder: 2,
    },
    dust: {
      enabled: true, size: .9, shape: 'dot', brightness: .85, opacity: .72,
      colorMode: 'palette', color: '#94b8ff', glow: .7, trailLength: .3,
      speed: .75, direction: 'orbit', rotation: .4, attraction: .25, spread: 1.1, lifetime: 1.6,
      source: 'auto', threshold: .12, gain: .9, decay: .7,
      sizeJitter: .45, speedJitter: .3, dirJitter: .5, spawnChance: .75,
      maxParticles: 160, priority: 2, degradeOrder: 1,
    },
    waves: {
      enabled: true, size: 1, shape: 'ring', brightness: 1.05, opacity: .88,
      colorMode: 'palette', color: '#7698ff', glow: 1, trailLength: .6,
      speed: 1, direction: 'radial', rotation: 0, attraction: 0, spread: 1, lifetime: 1,
      source: 'kick', threshold: .22, gain: 1, decay: 1,
      sizeJitter: .15, speedJitter: .12, dirJitter: .1, spawnChance: 1,
      maxParticles: 48, priority: 4, degradeOrder: 4,
    },
    trails: {
      enabled: true, size: 1, shape: 'streak', brightness: 1, opacity: .82,
      colorMode: 'accent', color: '#ba64fc', glow: 1.2, trailLength: 1.35,
      speed: 1.05, direction: 'orbit', rotation: .6, attraction: .35, spread: .85, lifetime: 1.25,
      source: 'bass', threshold: .18, gain: 1, decay: .9,
      sizeJitter: .25, speedJitter: .25, dirJitter: .25, spawnChance: .8,
      maxParticles: 96, priority: 3, degradeOrder: 3,
    },
    orbit: {
      enabled: true, size: 1, shape: 'dot', brightness: 1, opacity: .8,
      colorMode: 'palette', color: '#64d8ff', glow: 1, trailLength: .7,
      speed: 1, direction: 'orbit', rotation: .8, attraction: .45, spread: 1, lifetime: 1.5,
      source: 'synth', threshold: .16, gain: 1, decay: .85,
      sizeJitter: .3, speedJitter: .25, dirJitter: .2, spawnChance: .85,
      maxParticles: 130, priority: 3, degradeOrder: 2,
    },
    burst: {
      enabled: true, size: 1.15, shape: 'diamond', brightness: 1.2, opacity: .9,
      colorMode: 'accent', color: '#ff6ec7', glow: 1.3, trailLength: .9,
      speed: 1.3, direction: 'outward', rotation: .15, attraction: -.2, spread: 1.15, lifetime: .9,
      source: 'drop', threshold: .3, gain: 1.25, decay: 1.1,
      sizeJitter: .4, speedJitter: .4, dirJitter: .45, spawnChance: .9,
      maxParticles: 110, priority: 5, degradeOrder: 3,
    },
  };
  const defaults = {
    style: 'auto', engine: 'native', milkdropPreset: 'auto', palette: 'auto', c1: '#7698ff', c2: '#ba64fc', c3: '#ff9868',
    ring: 'disabled', profile: 'auto', sensitivity: 1, low: 1, mid: 1, high: 1, hit: 1,
    energy: 1, ambience: 1, deform: 1, speed: 1, size: 1, glow: 1, opacity: 1, density: 1,
    vj: 'mood', favorites: [], particle: 'auto', brightness: 1, shapeVariation: 1.26, colorVariation: 1.22,
    colorAccentStrength: .85, colorAccentInterval: .85, calm: false, noFlash: false, grain: true,
    mixStyle: 'auto', mix: .33, motion: 'system', flash: .45, fps: 120, randomSeed: 42137,
    renderScale: 1, dprCap: 2, particleMaxTotal: 480, particleOverloadMode: 'auto', particleOverloadFps: 24, disablePanelPreview: false,
    impulseStrength: 1, impulseReach: 1, impulseSpeed: 1,
    effectLayers: effectLayerDefaults,
    effects: {
      glow: true, bloom: true, scene: true,
      impulses: true, snareRings: true, echoRings: true, hatShimmer: true,
      glitchContour: true, vocalRibbons: true, instrumentWaves: true,
    },
  };
  const clamp = (x, min = 0, max = 1) => Math.min(max, Math.max(min, x));
  const lerp = (a, b, t) => a + (b - a) * t;
  const ease = (a, b, dt, seconds) => lerp(a, b, -Math.expm1(-dt / seconds));
  const zeros = keys => Object.fromEntries(keys.map(key => [key, 0]));
  const rgba = (c, a) => 'rgba(' + c.map(x => Math.round(clamp(x) * 255)).join(',') + ',' + clamp(a) + ')';

  window.HearShapeVisualPresets = {
    styles, palettes, profiles, defaults, effectLayerDefaults, byId: Object.fromEntries(styles.map(style => [style.id, style])),
    clamp, lerp, ease, zeros, rgba, tau: Math.PI * 2,
  };
})();
