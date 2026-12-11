const assert = require('node:assert/strict');
const { test } = require('node:test');
const pathMod = require('node:path');
const REPO_ROOT = pathMod.resolve(__dirname, '..');

globalThis.window = globalThis;
require('../static/visual-presets.js');
require('../static/visual-audio.js');
require('../static/visual-morphology.js');
require('../static/visual-color.js');
require('../static/visual-director.js');
require('../static/visual-motion.js');

const { defaults, profiles, styles } = HearShapeVisualPresets;
const packet = {
  bins: Array(48).fill(.43), wave: Array(48).fill(.3), silent: false,
  rms: .7, mid: .55, sub: .82, high: .22, centroid: .38, tonality: .8,
  chroma: .22, rhythm: .73, dynamic: .38, build: .67, peak: .63, onset: .78,
};

function advance(audio, motion, frames, time, input, reduced = false) {
  for (let i = 0; i < frames; i++, time += 1000 / 60) {
    if (input && i % 2 === 0) audio.ingest(input, time);
    audio.sample(time);
    motion.advance(time, 1 / 60, reduced);
  }
  return time;
}

test('all styles produce a bounded crossfade with a manual blend', () => {
  assert.equal(styles.length, 19);
  assert.equal(new Set(styles.map(style => style.id)).size, styles.length);
  const audio = new HearShapeVisualAudio();
  const motion = new HearShapeVisualMotion(audio);
  motion.configure({ ...defaults, style: 'plasma', mixStyle: 'iridescence', mix: .36 });
  const now = advance(audio, motion, 24, 0, packet);
  assert.ok(motion.layers.some(layer => layer.id === 'liquid'));
  assert.ok(motion.layers.some(layer => layer.id === 'iridescence'));
  assert.ok(Math.abs(motion.layers.reduce((total, layer) => total + layer.weight, 0) - 1) < 1e-6);

  advance(audio, motion, 151, now, packet);
  assert.equal(motion.layers.length, 2);
  assert.equal(motion.layers[0].id, 'plasma');
  assert.ok(Math.abs(motion.layers[1].weight - .36) < .005);
});

test('frequency sensitivity, five-stop color, and classified vocals operate independently', () => {
  const audio = new HearShapeVisualAudio();
  const motion = new HearShapeVisualMotion(audio);
  motion.configure({ ...defaults, style: 'sakura', low: 0 });
  const now = advance(audio, motion, 180, 0, packet);
  const result = motion.scene(profiles.balanced, false);
  assert.ok(result.low[0] < .01);
  assert.ok(result.low[3] > .45);
  assert.equal(result.cues[0], 0);

  const old = result.colors.sakura.map(stop => stop.slice());
  advance(audio, motion, 180, now, { ...packet, chroma: .86, scene: { vocal: .88 } });
  const evolved = motion.scene(profiles.balanced, false);
  assert.ok(evolved.cues[0] > .75);
  assert.equal(evolved.colors.sakura.length, 5);
  assert.notDeepEqual(evolved.colors.sakura, old);
  assert.ok(evolved.colors.sakura.flat().every(channel => channel >= 0 && channel <= 1));
});

test('light accents are rate limited, and reduced motion attenuates movement and sparks', () => {
  const normalAudio = new HearShapeVisualAudio();
  const normal = new HearShapeVisualMotion(normalAudio);
  const reducedAudio = new HearShapeVisualAudio();
  const reduced = new HearShapeVisualMotion(reducedAudio);
  const effects = { ...defaults.effects, sparks: true, waves: true, trails: true };
  normal.configure({ ...defaults, effects });
  reduced.configure({ ...defaults, effects });

  advance(normalAudio, normal, 15, 0, packet);
  advance(reducedAudio, reduced, 15, 0, packet, true);
  assert.ok(reduced.time < normal.time * .32);
  assert.ok(reduced.accent < normal.accent * .25);
  const scene = reduced.scene(profiles.eco,true);
  assert.ok(!scene.effects.sparks && !scene.effects.waves && !scene.effects.trails);

  normalAudio.ingest({ ...packet, onset: 0 }, 255);
  normalAudio.ingest(packet, 272);
  assert.equal(normalAudio.lastAccent, 0);
  normalAudio.ingest({ ...packet, onset: 0 }, 375);
  normalAudio.ingest(packet, 391);
  assert.equal(normalAudio.lastAccent, 391);
});

test('shared preview sampling is idempotent, with a soft release on disconnect', () => {
  const audio = new HearShapeVisualAudio();
  const motion = new HearShapeVisualMotion(audio);
  const now = advance(audio, motion, 80, 0, packet);
  const activity = audio.activity;
  const elapsed = motion.time;
  audio.sample(now - 1000 / 60);
  motion.advance(now - 1000 / 60, 1 / 60, false);
  assert.equal(audio.activity, activity);
  assert.equal(motion.time, elapsed);
  audio.disconnect();
  advance(audio, motion, 180, now, null);
  assert.ok(audio.activity < .03);
  assert.ok(audio.bins[10] < .01);
});

test('visual director selects approved favorites and honors explicit manual style', () => {
  const audio = new HearShapeVisualAudio();
  const director = new HearShapeVisualMotion(audio);
  director.configure({...defaults, vj:'favorites',favorites:['glass','metal','plasma']});
  const now = advance(audio,director,360,0,packet);
  assert.ok(['metal','plasma'].includes(director.style));
  director.configure({...defaults,vj:'favorites',favorites:['metal'],style:'sakura'});
  advance(audio,director,100,now,packet);
  assert.equal(director.style,'sakura');
});

test('genre, panoramas, and brightness act independently from FFT activity', () => {
  const audio=new HearShapeVisualAudio();
  const motion=new HearShapeVisualMotion(audio);
  motion.setTrack({title:'Space',genre:'Ambient'},0);
  const input={...packet,pan:-.64,scene:{piano:.80,distortion:.71,ambient:.58}};
  // A no-flash setting still retains spectral pan and model-backed instrument events.
  motion.configure({...defaults,flash:0,brightness:.42,particle:'stardust'});
  advance(audio,motion,190,0,input);
  const scene=motion.scene(profiles.high,false,3200);
  assert.equal(scene.canFlash,false);
  assert.ok(scene.exposure<.44);
  assert.ok(scene.spatial[0]<-.60);
  assert.ok(scene.instrument[0]>.74);
  assert.ok(scene.spatial[3]>.64);
});

test('each style exposes independent shape movement and the palette follows the arrangement', () => {
  const audio=new HearShapeVisualAudio();
  const motion=new HearShapeVisualMotion(audio);
  motion.configure({...defaults,style:'prism',mixStyle:'mosaic',mix:.4});
  const cold={...packet,rms:.22,mid:.16,kick:0,high:.16,build:.05,peak:.08,bassline:.14,melody:.09};
  const now=advance(audio,motion,190,0,cold);
  const quiet=motion.scene(profiles.high,false);
  const shape=quiet.morph.prism.slice();
  const old=quiet.colors.prism.flat().slice();
  advance(audio,motion,230,now,{...packet,rms:.93,kick:.95,bassline:.84,melody:.79,build:.80,peak:.90});
  const energized=motion.scene(profiles.high,false);
  assert.ok(energized.morph.prism[0]>shape[0]+.48);
  assert.ok(energized.morph.mosaic[0]>.42);
  assert.notDeepEqual(energized.morph.mosaic,energized.morph.prism);
  const difference=energized.colors.prism.flat().reduce((sum,value,index)=>sum+Math.abs(value-old[index]),0);
  assert.ok(difference>.35);
});

test('all 19 styles expose GLSL materials, kick elastic spring, piano notes, noFlash, and MilkDrop presets', () => {
  require('../static/orb-shaders.js');
  require('../static/materials/optics.js');
  require('../static/materials/fields.js');
  require('../static/materials/organic.js');
  require('../static/orb-milkdrop.js');

  for (const style of styles) {
    assert.equal(typeof HearShapeOrbShaders.materials[style.id], 'string', `missing material shader for ${style.id}`);
    assert.ok(HearShapeOrbShaders.materials[style.id].includes('gl_FragColor'), `shader ${style.id} missing gl_FragColor`);
  }
  assert.ok(HearShapeMilkdropPresets.length >= 9);

  const audio = new HearShapeVisualAudio();
  const motion = new HearShapeVisualMotion(audio);
  motion.configure({ ...defaults, engine: 'hybrid', milkdropPreset: 'hyper_tunnel', noFlash: true });
  const now = advance(audio, motion, 20, 0, { ...packet, kick: .92, onset: .85, scene: { piano: .84 } });
  const scene = motion.scene(profiles.high, false, now);
  assert.equal(scene.engine, 'hybrid');
  assert.equal(scene.milkdropPreset, 'hyper_tunnel');
  assert.equal(scene.canFlash, false);
  assert.equal(scene.accent, 0);
  assert.ok(Math.abs(scene.kickElastic) > .01 || Math.abs(audio.kickVel) > .01);
  assert.ok(scene.pianoNotes.length >= 1);
});

test('Liquid Glass, Plasma, and Aurora exhibit distinct audio-reactive characters on the same track and pure manual selection', () => {
  const trackFrame = {
    ...packet,
    sub: .88, bass: .90, rms: .76, kick: .92, beat: .88, onset: .90, transient: .92,
    build: .72, peak: .78, harmony: .82, melody: .76, chroma: .74,
  };

  function runStyle(styleId) {
    const audio = new HearShapeVisualAudio();
    const motion = new HearShapeVisualMotion(audio);
    motion.configure({ ...defaults, style: styleId, mixStyle: 'auto', flash: .65 });
    const t0 = advance(audio, motion, 40, 0, { ...trackFrame, onset: .1, transient: .1, kick: .2 });
    const startHue = motion.colorEngine.hue;
    const startColors = motion.scene(profiles.high, false, t0).colors[styleId].flat().slice();
    const t1 = advance(audio, motion, 140, t0, trackFrame);
    const scene = motion.scene(profiles.high, false, t1);
    const hueTravel = Math.abs(motion.colorEngine.hue - startHue);
    const colorShift = scene.colors[styleId].flat().reduce((acc, v, i) => acc + Math.abs(v - startColors[i]), 0);
    return { motion, scene, hueTravel, colorShift };
  }

  const liquid = runStyle('liquid');
  const plasma = runStyle('plasma');
  const aurora = runStyle('aurora');

  // Manual style selection settles to 100% pure single style by default (no unwanted blend).
  for (const [id, run] of [['liquid', liquid], ['plasma', plasma], ['aurora', aurora]]) {
    assert.equal(run.motion.layers.length, 1, `${id} should be pure when selected manually`);
    assert.equal(run.motion.layers[0].id, id);
    assert.ok(Math.abs(run.motion.layers[0].weight - 1) < 1e-6);
  }

  // Distinct movement character on identical audio input:
  // 1. Liquid Glass deforms more strongly on bass than Plasma or Aurora.
  assert.ok(liquid.scene.deform > plasma.scene.deform + 0.35, `expected liquid deform (${liquid.scene.deform}) > plasma (${plasma.scene.deform})`);
  assert.ok(liquid.scene.deform > aurora.scene.deform + 0.30, `expected liquid deform (${liquid.scene.deform}) > aurora (${aurora.scene.deform})`);

  // 2. Plasma emphasizes attacks with a much stronger short light accent than Liquid Glass or Aurora.
  assert.ok(plasma.scene.accent > liquid.scene.accent * 2.0, `expected plasma accent (${plasma.scene.accent}) >> liquid (${liquid.scene.accent})`);
  assert.ok(plasma.scene.accent > aurora.scene.accent * 2.0, `expected plasma accent (${plasma.scene.accent}) >> aurora (${aurora.scene.accent})`);

  // 3. Aurora sweeps color across the phrase significantly more than Liquid Glass or Plasma.
  assert.ok(aurora.hueTravel > liquid.hueTravel * 2.5, `expected aurora hueTravel (${aurora.hueTravel}) >> liquid (${liquid.hueTravel})`);
  assert.ok(aurora.hueTravel > plasma.hueTravel * 2.0, `expected aurora hueTravel (${aurora.hueTravel}) >> plasma (${plasma.hueTravel})`);
  assert.ok(aurora.colorShift > liquid.colorShift, `expected aurora colorShift (${aurora.colorShift}) > liquid (${liquid.colorShift})`);
});

test('server visual state sync aligns two windows to identical style and color before frame 0 and respects custom override', () => {
  const audioA = new HearShapeVisualAudio();
  const motionA = new HearShapeVisualMotion(audioA);
  motionA.configure({ ...defaults, style: 'auto' });
  advance(audioA, motionA, 30, 0, packet);

  const serverSnapshot = {
    source: 'default',
    seq: 42,
    activeStyle: 'aurora',
    secondaryStyle: '',
    mixAmount: 0,
    phaseAccum: 2.85,
    hue: 1.42,
    paletteStep: 2,
    fastAccentHue: 1.9,
    fastAccentStrength: .75,
    fastAccentKind: 'drop',
    dropStrength: .82,
    leadEffect: 'drop',
    leadStrength: .82,
  };

  // Window A (already running) and Window B (newly opened mid-song) receive the same authoritative server snapshot
  motionA.syncServerState(serverSnapshot, {}, 600);
  const audioB = new HearShapeVisualAudio();
  const motionB = new HearShapeVisualMotion(audioB);
  motionB.configure({ ...defaults, style: 'auto' });
  motionB.syncServerState(serverSnapshot, {}, 600);

  // Immediately on frame 0 (without waiting for slow fade-in from Liquid Glass), both windows match style & palette!
  assert.equal(motionB.style, 'aurora');
  assert.equal(motionB.layers.length, 1);
  assert.equal(motionB.layers[0].id, 'aurora');
  assert.equal(motionB.layers[0].weight, 1);
  assert.equal(motionB.colorEngine.hue, 1.42);
  assert.equal(motionB.colorEngine.paletteStep, 2);

  // Advance both by one frame on the same audio; colors must be identical
  audioA.ingest(packet, 616); audioA.sample(616); motionA.advance(616, 1 / 60, false);
  audioB.ingest(packet, 616); audioB.sample(616); motionB.advance(616, 1 / 60, false);
  const colA = motionA.scene(profiles.balanced, false, 616).colors.aurora.flat();
  const colB = motionB.scene(profiles.balanced, false, 616).colors.aurora.flat();
  const maxDiff = colA.reduce((mx, v, i) => Math.max(mx, Math.abs(v - colB[i])), 0);
  assert.ok(maxDiff < .06, `expected synced windows to match closely, maxDiff=${maxDiff}`);

  // Custom OBS override ignores shared style & color
  const audioCustom = new HearShapeVisualAudio();
  const motionCustom = new HearShapeVisualMotion(audioCustom);
  motionCustom.configure({ ...defaults, style: 'obsidian' });
  motionCustom.syncServerState(serverSnapshot, { ignoreStyle: true, ignoreColor: true }, 600);
  advance(audioCustom, motionCustom, 20, 616, packet);
  assert.equal(motionCustom.style, 'obsidian');
});

test('fast color accent channel shifts hue on drop/downbeat and preserves stable luminance in noFlash mode', () => {
  const audio = new HearShapeVisualAudio();
  const motion = new HearShapeVisualMotion(audio);
  motion.configure({ ...defaults, style: 'prism', noFlash: true, flash: .75 });

  // Build up calmly
  const buildFrame = { ...packet, rms: .44, build: .72, peak: .46, kick: .2, beat: .25, onset: .2, beatPhase: .5 };
  let t = advance(audio, motion, 60, 0, buildFrame);
  const before = motion.scene(profiles.high, false, t);
  const luma = rgb => .2126 * rgb[0] + .7152 * rgb[1] + .0722 * rgb[2];
  const beforeLuma = before.colors.prism.map(luma);
  const beforeFlat = before.colors.prism.flat().slice();

  // Sharp drop + downbeat
  const dropFrame = { ...packet, rms: .92, build: .18, peak: .92, kick: .94, beat: .92, onset: .90, downbeat: .92, beatPhase: .04 };
  t = advance(audio, motion, 12, t, dropFrame);
  const after = motion.scene(profiles.high, false, t);
  assert.equal(after.canFlash, false);
  assert.equal(after.accent, 0);
  assert.ok(after.fastAccent.paletteStep >= 1, 'expected drop to advance paletteStep');
  assert.ok(after.fastAccent.strength > .35, 'expected fast color accent to trigger immediately');

  const colorDelta = after.colors.prism.flat().reduce((s, v, i) => s + Math.abs(v - beforeFlat[i]), 0);
  assert.ok(colorDelta > .65, `expected noticeable hue shift in noFlash mode, got delta=${colorDelta}`);

  // Luminance stays stable without flash spikes
  const afterLuma = after.colors.prism.map(luma);
  const maxLumaJump = afterLuma.reduce((mx, v, i) => Math.max(mx, Math.abs(v - beforeLuma[i])), 0);
  assert.ok(maxLumaJump < .14, `expected stable luminance under noFlash, maxLumaJump=${maxLumaJump}`);
});

test('instrument confidence gate (<0.25), single lead priority, glitch burst gating, and graceful FPS degradation', () => {
  const audio = new HearShapeVisualAudio();
  const motion = new HearShapeVisualMotion(audio);
  motion.configure({ ...defaults, style: 'liquid' });

  // 1. Weak instrument confidence (< 0.25) must NOT trigger guitar pluck or piano notes
  let t = advance(audio, motion, 20, 0, {
    ...packet, onset: .82, flux: .65, kick: .1, beat: .1,
    scene: { guitar: .19, piano: .20, synth: .18 },
  });
  let sc = motion.scene(profiles.high, false, t);
  assert.deepEqual(sc.instrument, [0, 0, 0]);
  assert.equal(sc.guitarPluck, 0);
  assert.equal(sc.pianoNotes.length, 0);

  // 2. Confident guitar (>= 0.25) with attack triggers guitarPluck and guitar lead
  t = advance(audio, motion, 12, t, {
    ...packet, onset: .75, flux: .68, kick: .1, beat: .1, snareBand: .1, bassline: .1,
    scene: { guitar: .72 },
  });
  sc = motion.scene(profiles.high, false, t);
  assert.ok(sc.instrument[1] >= .25);
  assert.ok(sc.guitarPluck > .30);
  assert.equal(sc.leadEffect, 'guitar');

  // 3. Single isolated click must NOT trigger glitch tear
  const clickAudio = new HearShapeVisualAudio();
  const clickMotion = new HearShapeVisualMotion(clickAudio);
  clickMotion.configure({ ...defaults, style: 'plasma' });
  let ct = advance(clickAudio, clickMotion, 15, 0, { ...packet, transient: .1, flux: .1, kick: .1, onset: .1 });
  clickAudio.ingest({ ...packet, transient: .92, flux: .75, kick: .05, onset: .80 }, ct);
  clickAudio.sample(ct + 16);
  clickMotion.advance(ct + 16, 1 / 60, false);
  const singleClickScene = clickMotion.scene(profiles.high, false, ct + 16);
  assert.equal(singleClickScene.glitchTear, 0);
  assert.notEqual(singleClickScene.leadEffect, 'glitch');

  // 4. Rapid burst of 4 micro-attacks inside 300ms triggers glitchTear & glitch lead
  let gt = ct + 500;
  for (let k = 0; k < 4; k++) {
    clickAudio.ingest({ ...packet, transient: .1, flux: .1, kick: .05, onset: .1 }, gt);
    clickAudio.sample(gt + 20);
    clickMotion.advance(gt + 20, 1 / 60, false);
    gt += 30;
    clickAudio.ingest({ ...packet, transient: .92, flux: .75, kick: .05, onset: .80 }, gt);
    clickAudio.sample(gt + 20);
    clickMotion.advance(gt + 20, 1 / 60, false);
    gt += 35;
  }
  const glitchScene = clickMotion.scene(profiles.high, false, gt);
  assert.ok(glitchScene.glitchTear >= .35, `expected glitchTear >= 0.35, got ${glitchScene.glitchTear}`);
  assert.equal(glitchScene.leadEffect, 'glitch');

  // 5. Graceful FPS degradation sheds decorative particles/glow/bloom while keeping kick & snare hits intact
  t = advance(audio, motion, 10, t, { ...packet, kick: .85, snareBand: .72 });
  const degradedScene = motion.scene({ ...profiles.eco, degraded: true }, false, t);
  assert.equal(degradedScene.degraded, true);
  assert.equal(degradedScene.effects.particles, false);
  assert.equal(degradedScene.effects.dust, false);
  assert.equal(degradedScene.effects.glow, false);
  assert.equal(degradedScene.effects.bloom, false);
  assert.equal(degradedScene.effects.trails, false);
  assert.ok(degradedScene.kickCompress > .35);
  assert.ok(degradedScene.snarePulse > .35);
});

test('all wave, ring, echo, snare, hat, glitch, and instrument impulses can be disabled and tuned', () => {
  require('../static/orb-canvas.js');

  const audio = new HearShapeVisualAudio();
  const motion = new HearShapeVisualMotion(audio);
  const fullStimulus = {
    ...packet,
    kick: .85, snareBand: .85, hatBand: .85, glitch: .80, echo: .75, echoDelay: .22,
    onset: .90, flux: .80, high: .85, build: .75,
    scene: { vocal: .85, guitar: .82, piano: .84, synth: .80, rain: .75 },
  };

  // Master impulses=false disables every single ring/wave/contour impulse (zero stray strokes/fills!)
  motion.configure({
    ...defaults,
    ring: 'disabled',
    impulseStrength: 1.5,
    impulseReach: 1.4,
    impulseSpeed: 1.3,
    effects: { ...defaults.effects, glow: false, particles: false, dust: false, sparks: false, orbit: false, trails: false, waves: true, impulses: false },
  });
  let t = advance(audio, motion, 20, 0, fullStimulus);
  const mutedScene = motion.scene(profiles.high, false, t);
  mutedScene.echo = { age: .15, delay: .22, strength: .8 };
  assert.equal(mutedScene.effects.impulses, false);
  assert.equal(mutedScene.effects.waves, false);
  assert.equal(mutedScene.effects.snareRings, false);
  assert.equal(mutedScene.effects.echoRings, false);
  assert.equal(mutedScene.effects.hatShimmer, false);
  assert.equal(mutedScene.effects.glitchContour, false);
  assert.equal(mutedScene.effects.vocalRibbons, false);
  assert.equal(mutedScene.effects.instrumentWaves, false);
  assert.ok(Math.abs(mutedScene.impulseConfig.strength - 1.5) < .25);

  let drawCalls = 0;
  const mockGrad = { addColorStop() {} };
  const mockCtx = {
    save() {}, restore() {}, beginPath() {}, moveTo() {}, lineTo() {}, arc() {}, ellipse() {},
    stroke() { drawCalls++; },
    fill() { drawCalls++; },
    fillRect() { drawCalls++; },
    createRadialGradient() { return mockGrad; },
    createLinearGradient() { return mockGrad; },
  };
  HearShapeCanvasEffects(mockCtx, mutedScene, 400, [.2, .5], t);
  assert.equal(drawCalls, 0, `expected 0 draw calls when impulses=false, got ${drawCalls}`);

  // Turning impulses back on with only snareRings enabled draws strictly the snare ring (1 stroke)
  motion.configure({
    ...defaults,
    ring: 'disabled',
    effects: {
      ...defaults.effects,
      glow: false, particles: false, dust: false, sparks: false, orbit: false, trails: false,
      impulses: true, waves: false, snareRings: true, echoRings: false, hatShimmer: false,
      glitchContour: false, vocalRibbons: false, instrumentWaves: false,
    },
  });
  t = advance(audio, motion, 12, t, fullStimulus);
  const snareOnly = motion.scene(profiles.high, false, t);
  snareOnly.echo = { age: .15, delay: .22, strength: .8 };
  drawCalls = 0;
  HearShapeCanvasEffects(mockCtx, snareOnly, 400, [.2], t);
  assert.equal(drawCalls, 1, `expected exactly 1 snare ring draw call, got ${drawCalls}`);
});

test('overlay-layout separates OBS modes from desktop/window modes and applies itemScales cleanly', () => {
  const fs = require('node:fs');
  const path = require('node:path');
  const vm = require('node:vm');
  const bodyProps = {};
  const layoutSandbox = {
    window: null,
    parent: null,
    location: { origin: 'http://127.0.0.1:8000' },
    document: {
      createElement: () => ({ className: '', title: '', dataset: {}, addEventListener() {}, setAttribute() {}, append() {} }),
      getElementById: () => null,
      addEventListener() {},
      body: {
        dataset: {},
        style: { setProperty: (k, v) => { bodyProps[k] = v; } },
        classList: { toggle() {} },
      },
    },
    addEventListener() {},
    Math,
    Number,
    Object,
    Array,
    String,
    Boolean,
    JSON,
    parseFloat,
    parseInt,
    isFinite,
  };
  layoutSandbox.window = layoutSandbox;
  layoutSandbox.parent = layoutSandbox;
  vm.runInNewContext(fs.readFileSync(path.join(REPO_ROOT, 'static', 'overlay-layout.js'), 'utf8'), layoutSandbox);

  const obsIds = layoutSandbox.HearShapeObsModes.map((m) => m[0]);
  assert.ok(!obsIds.includes('desktop'), 'desktop should not appear in OBS modes');
  assert.ok(!obsIds.includes('floating'), 'floating should not appear in OBS modes');
  assert.ok(!obsIds.includes('wallpaper'), 'wallpaper should not appear in OBS modes');
  assert.deepEqual([...layoutSandbox.HearShapeObsQuickModes], ['now', 'orb', 'text', 'brb']);

  const makeNode = (item) => {
    const props = {};
    const classes = new Set();
    return {
      dataset: { item },
      hidden: false,
      textContent: '',
      tabIndex: 0,
      style: { setProperty: (k, v) => { props[k] = v; }, getPropertyValue: (k) => props[k] || '' },
      classList: { toggle: (c, on) => (on ? classes.add(c) : classes.delete(c)), has: (c) => classes.has(c) },
      setAttribute() {},
      removeAttribute() {},
      querySelector: () => null,
      append() {},
      appendChild() {},
      addEventListener() {},
      getBoundingClientRect: () => ({ left: 0, top: 0, width: 200, height: 200 }),
      _props: props,
    };
  };
  const nodes = ['orb', 'track', 'brand', 'message', 'lyrics'].map(makeNode);
  const byId = Object.fromEntries(nodes.map((n) => [n.dataset.item, n]));
  const stageProps = {};
  const stage = {
    dataset: {},
    style: { setProperty: (k, v) => { stageProps[k] = v; } },
    querySelectorAll: () => nodes,
    getBoundingClientRect: () => ({ left: 0, top: 0, width: 1000, height: 600 }),
  };
  const saved = [];
  const layout = new layoutSandbox.HearShapeOverlayLayout(stage, true, {
    onPatch: (patch) => saved.push(patch),
  });
  layout.apply({
    mode: 'now',
    anchor: 'center',
    x: 50,
    y: 50,
    safe: 6,
    gap: 2,
    size: 1,
    opacity: 1,
    text: '#ffffff',
    accent: '#7c7cff',
    adaptiveContrast: false,
    font: 'system',
    textScale: 1,
    letterSpacing: 0,
    textShadow: true,
    textAnimation: 'fade',
    gradientText: false,
    marquee: false,
    hideDetails: false,
    showOrb: true,
    showLogo: false,
    showLyrics: false,
    branding: '',
    message: '',
    placements: { orb: { x: 10, y: -5 } },
    itemScales: { orb: 1.5, track: 0.1 },
  }, false);
  assert.equal(byId.orb._props['--dx'], '10vw');
  assert.equal(byId.orb._props['--dy'], '-5vh');
  assert.equal(byId.orb._props['--item-scale'], 1.5);
  assert.equal(byId.track._props['--item-scale'], 0.2);

  layout.selectItem('orb');
  layout.scaleItem('orb', 9.9);
  assert.equal(byId.orb._props['--item-scale'], 5);
  assert.equal(saved[saved.length - 1].itemScales.orb, 5);

  layout.moveItem('orb', 200, -200);
  assert.equal(saved[saved.length - 1].placements.orb.x, 100);
  assert.equal(saved[saved.length - 1].placements.orb.y, -100);

  // Independent width & height for text boxes + typography/layout CSS properties
  layout.apply({
    ...layout.state,
    itemBoxes: { track: { w: 54, h: 28 }, orb: { w: 40, h: 40 } },
    titleScale: 1.3,
    artistScale: 0.9,
    lineHeight: 1.45,
    fontWeight: 600,
    textAlign: 'right',
    textValign: 'end',
    textWrap: 'wrap',
    textMaxLines: 2,
    textTransform: 'uppercase',
    trackLayout: 'column',
    textPadding: 10,
  }, false);
  assert.equal(byId.track.dataset.hasW, 'true');
  assert.equal(byId.track._props['--item-w'], '54vw');
  assert.equal(byId.track.dataset.hasH, 'true');
  assert.equal(byId.track._props['--item-h'], '28vh');
  assert.equal(byId.orb.dataset.hasW, 'false');
  assert.equal(stage.dataset.textAlign, 'right');
  assert.equal(stage.dataset.textWrap, 'wrap');
  assert.equal(stage.dataset.maxLines, 'true');
  assert.equal(stage.dataset.trackLayout, 'column');
  assert.equal(stageProps['--title-scale'], 1.3);
  assert.equal(stageProps['--artist-scale'], 0.9);
  assert.equal(stageProps['--line-height'], 1.45);
  assert.equal(stageProps['--font-weight'], 600);
  assert.equal(stageProps['--text-transform'], 'uppercase');
  assert.equal(stageProps['--text-pad'], '10px');
  assert.equal(stageProps['--text-valign'], 'flex-end');

  layout.resizeBox('track', 72.4, 0);
  assert.equal(saved[saved.length - 1].itemBoxes.track.w, 72.4);
  assert.equal(saved[saved.length - 1].itemBoxes.track.h, 0);
  assert.equal(byId.track.dataset.hasH, 'false');

  // Auto-collapse toolbar on compact widget viewports so it never covers small windows
  layoutSandbox.innerWidth = 380;
  layoutSandbox.innerHeight = 200;
  layout.setEditable(true, false);
  assert.equal(layout.panelCollapsed, true);
  layoutSandbox.innerWidth = 1280;
  layoutSandbox.innerHeight = 720;
  layout.setEditable(true, false);
  assert.equal(layout.panelCollapsed, false);

  // Source-scale preview counter-scaling keeps editor UI crisp inside 1920x1080 fitted preview
  layoutSandbox.innerWidth = 1920;
  layoutSandbox.innerHeight = 1080;
  layout.setPreviewScale(0.324);
  assert.ok(Number(bodyProps['--editor-ui-scale']) > 3.0);
  layout.setEditable(true, false);
  assert.equal(layout.panelCollapsed, true);
  layout.setPreviewScale(1);
  assert.equal(Number(bodyProps['--editor-ui-scale']), 1);
});

test('overlay-layout supports undo/redo, lock protection, multi-select, and alignment', () => {
  const vm = require('node:vm');
  const fs = require('node:fs');
  const path = require('node:path');
  const layoutSandbox = {
    innerWidth: 1280,
    innerHeight: 720,
    location: { origin: 'http://127.0.0.1:8000' },
    document: {
      createElement: () => ({ className: '', title: '', dataset: {}, addEventListener() {}, setAttribute() {}, append() {} }),
      getElementById: () => null,
      addEventListener() {},
      body: { dataset: {}, style: { setProperty() {} }, classList: { toggle() {} } },
    },
    addEventListener() {},
    Math, Number, Object, Array, String, Boolean, JSON, parseFloat, parseInt, isFinite,
  };
  layoutSandbox.window = layoutSandbox;
  layoutSandbox.parent = layoutSandbox;
  vm.runInNewContext(fs.readFileSync(path.join(REPO_ROOT, 'static', 'overlay-layout.js'), 'utf8'), layoutSandbox);

  const makeNode = (item) => {
    const props = {};
    const classes = new Set();
    return {
      dataset: { item },
      hidden: false,
      textContent: '',
      tabIndex: 0,
      style: { setProperty: (k, v) => { props[k] = v; }, getPropertyValue: (k) => props[k] || '' },
      classList: { toggle: (c, on) => (on ? classes.add(c) : classes.delete(c)), has: (c) => classes.has(c) },
      setAttribute() {},
      removeAttribute() {},
      querySelector: () => null,
      append() {},
      appendChild() {},
      addEventListener() {},
      getBoundingClientRect: () => ({ left: 0, top: 0, width: 200, height: 200 }),
      _props: props,
    };
  };
  const nodes = ['orb', 'track', 'brand', 'message', 'lyrics'].map(makeNode);
  const stage = {
    dataset: {},
    style: { setProperty() {} },
    querySelectorAll: () => nodes,
    getBoundingClientRect: () => ({ left: 0, top: 0, width: 1280, height: 720 }),
  };
  const studioEvents = [];
  const layout = new layoutSandbox.HearShapeOverlayLayout(stage, true, {
    onPatch: () => {},
    onSelectionChange: (info) => studioEvents.push(info),
  });
  layout.apply({
    mode: 'now', anchor: 'center', x: 50, y: 50, safe: 4, gap: 1.5, size: 1, opacity: 1,
    text: '#ffffff', accent: '#7c7cff', adaptiveContrast: false, font: 'system',
    textScale: 1, letterSpacing: 0, textShadow: true, textAnimation: 'fade',
    gradientText: false, marquee: false, hideDetails: false,
    showOrb: true, showLogo: false, showLyrics: false, branding: '', message: '',
    placements: { orb: { x: 0, y: 0 }, track: { x: 24, y: 12 } },
    itemScales: { orb: 1, track: 1 },
    lockedItems: [],
  }, false);

  // Move + Undo + Redo
  layout.moveItem('orb', 18, -9);
  assert.deepEqual({ ...layout.state.placements.orb }, { x: 18, y: -9 });
  assert.equal(layout.undo(), true);
  assert.deepEqual({ ...layout.state.placements.orb }, { x: 0, y: 0 });
  assert.equal(layout.redo(), true);
  assert.deepEqual({ ...layout.state.placements.orb }, { x: 18, y: -9 });

  // Lock prevents moveItem, scaleItem, resizeBox, and alignSelection on locked item
  layout.toggleLock('orb');
  assert.equal(layout.isLocked('orb'), true);
  layout.moveItem('orb', 40, 40);
  layout.scaleItem('orb', 1.8);
  assert.deepEqual({ ...layout.state.placements.orb }, { x: 18, y: -9 });
  assert.equal(layout.state.itemScales.orb, 1);
  layout.toggleLock('orb');
  assert.equal(layout.isLocked('orb'), false);

  // Multi-select + alignSelection aligns by the drawn boxes (identical here, so nothing moves) and keeps Y
  layout.selectItem('orb');
  layout.selectItem('track', { multi: true });
  assert.deepEqual([...layout.selectedIds].sort(), ['orb', 'track']);
  layout.alignSelection('left');
  assert.equal(layout.state.placements.orb.x, 18);
  assert.equal(layout.state.placements.track.x, 24);
  assert.equal(layout.state.placements.orb.y, -9);
  assert.equal(layout.state.placements.track.y, 12);
  assert.ok(studioEvents.some((ev) => ev.canUndo && ev.selectedIds.length === 2));

  // Undo steps back over the alignment
  layout.moveItem('track', 30, 12);
  assert.equal(layout.undo(), true);
  assert.equal(layout.state.placements.track.x, 24);
});

test('effect lab test presets, per-layer signals, soloLayer, and shared randomSeed', () => {
  const vm = require('node:vm');
  const fs = require('node:fs');
  const path = require('node:path');
  const labSandbox = {
    document: { createElement: () => ({}) },
    Math, Number, Object, Array, String, Boolean, JSON,
    AudioContext: null, webkitAudioContext: null,
  };
  labSandbox.window = labSandbox;
  vm.runInNewContext(fs.readFileSync(path.join(REPO_ROOT, 'static', 'visual-effect-lab.js'), 'utf8'), labSandbox);

  const build = labSandbox.HearShapeBuildTestFrame;
  const fKick = build('kick', 0.02);
  const fBass = build('bass', 0.5);
  const fGuitar = build('guitar', 0.04);
  const fGlitch = build('glitch', 0.12);
  const fDropBuild = build('drop', 1.25);
  const fDropHit = build('drop', 1.60);
  const fDense = build('dense', 0.52);

  assert.ok(fKick.kick > 0.5 && fKick.glitch === 0);
  assert.ok(fBass.bass > 0.7 && fBass.kick < 0.1);
  assert.ok(fGuitar.scene.guitar >= 0.7);
  assert.ok(fGlitch.glitch >= 0.8);
  assert.ok(fDropBuild.build > 0.7 && fDropHit.peak > 0.85);
  assert.ok(fDense.kick > 0.5 && fDense.scene.synth > 0.5 && fDense.scene.vocal > 0.4);

  const audio = new HearShapeVisualAudio();
  const motion = new HearShapeVisualMotion(audio);
  motion.configure({
    ...defaults,
    randomSeed: 77777,
    effectLayers: {
      ...defaults.effectLayers,
      sparks: { ...defaults.effectLayers.sparks, source: 'kick', threshold: 0.1, gain: 1.4 },
      dust: { ...defaults.effectLayers.dust, source: 'bass', threshold: 0.1, gain: 1.2 },
    },
  });
  motion.setSoloLayer('waves');
  advance(audio, motion, 20, 0, fKick);
  const scene = motion.scene(profiles.balanced, false, 400);
  assert.equal(scene.soloLayer, 'waves');
  assert.equal(scene.randomSeed, 77777);
  assert.ok(scene.layerSignals.sparks > 0.25);
  assert.equal(motion.lastTelemetry.soloLayer, 'waves');
  assert.equal(motion.lastTelemetry.randomSeed, 77777);

  // Server state sync propagates shared randomSeed
  motion.syncServerState({ randomSeed: 13579, activeStyle: 'aurora', paletteStep: 0 }, 500);
  assert.equal(motion.randomSeed, 13579);

  // Verify WebGL particle shader wires ALL 5 layer groups (shape, direction, rotation, attraction, trailLength, jitter)
  const particlesSrc = fs.readFileSync(path.join(REPO_ROOT, 'static', 'orb-particles.js'), 'utf8');
  for (const needle of ['uLayerStyle', 'uLayerMove', 'uLayerJitter', 'SHAPE_IDS', 'DIR_IDS', 'diamond', 'streak']) {
    assert.ok(particlesSrc.includes(needle), `orb-particles.js missing ${needle}`);
  }
  const labSrc = fs.readFileSync(path.join(REPO_ROOT, 'static', 'visual-effect-lab.js'), 'utf8');
  for (const needle of ['Чистая сфера', 'Атмосфера', 'Клуб / Энергия', 'Космос / Шторм', 'renderedLayerId', 'jumpToLayerField', 'hearshapeSwitchView']) {
    assert.ok(labSrc.includes(needle), `visual-effect-lab.js missing ${needle}`);
  }
});

test('visual-controls + effect-lab live DOM mount: 6 layers open by default, in-place slider updates, cross-tab search & pins', async () => {
  const vm = require('node:vm');
  const fs = require('node:fs');
  const path = require('node:path');

  function makeEl(tag) {
    const listeners = {};
    const classes = new Set();
    const attrs = {};
    const el = {
      tagName: tag.toUpperCase(),
      nodeType: 1,
      className: '',
      textContent: '',
      value: '',
      checked: false,
      hidden: false,
      open: false,
      disabled: false,
      dataset: {},
      style: { setProperty() {}, removeProperty() {} },
      children: [],
      parentElement: null,
      classList: {
        add: (c) => classes.add(c),
        remove: (c) => classes.delete(c),
        toggle: (c, on) => (on === undefined ? (classes.has(c) ? classes.delete(c) : classes.add(c)) : (on ? classes.add(c) : classes.delete(c))),
        contains: (c) => classes.has(c),
      },
      setAttribute: (k, v) => { attrs[k] = String(v); },
      getAttribute: (k) => attrs[k] ?? null,
      append(...nodes) {
        for (const n of nodes) {
          if (!n) continue;
          if (typeof n === 'object') n.parentElement = el;
          el.children.push(n);
        }
      },
      replaceChildren(...nodes) {
        el.children = [];
        el.append(...nodes);
      },
      addEventListener(ev, fn) { (listeners[ev] ||= []).push(fn); },
      dispatch(ev, payload = {}) {
        for (const fn of listeners[ev] || []) fn({ target: el, stopPropagation() {}, preventDefault() {}, ...payload });
      },
      querySelector(sel) {
        const walk = (node) => {
          for (const ch of node.children || []) {
            if (!ch || typeof ch !== 'object') continue;
            if (sel === 'span' && ch.tagName === 'SPAN') return ch;
            if (sel === 'iframe' && ch.tagName === 'IFRAME') return ch;
            if (sel.startsWith('[data-layer-field="') && ch.dataset?.layerField === sel.slice(19, -2)) return ch;
            const sub = walk(ch);
            if (sub) return sub;
          }
          return null;
        };
        return walk(el);
      },
      scrollIntoView() {},
      focus() {},
      select() {},
    };
    Object.defineProperty(el, 'valueAsNumber', { get: () => Number(el.value) });
    return el;
  }

  const storage = new Map([['hearshape_pinned_controls', JSON.stringify(['visual.noFlash', 'layer.shape'])]]);
  let switchedView = '';
  const sb = {
    location: { port: '8000', origin: 'http://127.0.0.1:8000' },
    document: { activeElement: null, createElement: makeEl, getElementById: () => null },
    Option: function Option(label, value) { const o = makeEl('option'); o.textContent = label; o.value = value; return o; },
    localStorage: { getItem: (k) => storage.get(k) ?? null, setItem: (k, v) => storage.set(k, String(v)) },
    structuredClone, addEventListener() {}, setTimeout, clearTimeout, setInterval, clearInterval,
    performance: { now: () => Date.now() },
    Math, Number, Object, Array, String, Boolean, JSON, Map, Set,
    hearshapeSwitchView: (v) => { switchedView = v; },
    hearshapeOpenSettings: () => {},
    fetch: async (url) => ({
      ok: true,
      json: async () => (url === '/api/visual' ? {
        visual: structuredClone(sb.HearShapeVisualPresets.defaults),
        overlay: {
          enabled: false, mode: 'now', style: 'inherit', palette: 'inherit', appearanceMode: 'sync',
          anchor: 'free', x: 4, y: 95, safe: 4, gap: 1.15, size: 1, opacity: 1, width: 1920, height: 1080,
          fps: 60, profile: 'streamer', font: 'system', fontWeight: 700, textScale: 1, titleScale: 1, artistScale: 1,
          lineHeight: 1.24, letterSpacing: -0.025, textAlign: 'auto', textValign: 'center', textWrap: 'nowrap',
          textMaxLines: 0, textTransform: 'none', trackLayout: 'row', textPadding: 0, textAnimation: 'rise',
          text: '#f9f7ff', accent: '#beb3ee', c1: '#77aaff', c2: '#b067ff', c3: '#ff9a68',
          branding: 'HearShape', message: '', autoHide: true, hideDelay: 5, showOrb: true, showTitle: true,
          showArtist: true, showCover: false, showLogo: false, showGenre: false, showEffects: false, showLyrics: true,
          hideDetails: false, showVersion: true, showNcsParticles: true, allowMelodyInObs: false,
          musicOnly: false, musicDevice: '', musicDeviceName: '', lockedItems: [],
          placements: { orb: { x: 0, y: 0 }, track: { x: 0, y: 0 }, brand: { x: 0, y: 0 }, message: { x: 0, y: 0 }, lyrics: { x: 0, y: 0 } },
          itemScales: { orb: 1, track: 1, brand: 1, message: 1, lyrics: 1 },
          itemBoxes: { orb: { w: 0, h: 0 }, track: { w: 0, h: 0 }, brand: { w: 0, h: 0 }, message: { w: 0, h: 0 }, lyrics: { w: 0, h: 0 } },
        },
        widget: { variant: 'orb', pinned: false, background: 'transparent', bgColor: '#0b0e1a', bgOpacity: 0.72, showBorder: false, trackCardBg: false, width: 260, height: 260, snap: true, clickThrough: false },
        presets: {}, themes: {}, lyrics: {},
      } : { open: false }),
    }),
  };
  sb.window = sb;
  for (const file of ['visual-presets.js', 'visual-director.js', 'overlay-layout.js', 'visual-effect-lab.js', 'visual-controls.js']) {
    vm.runInNewContext(fs.readFileSync(path.join(REPO_ROOT, 'static', file), 'utf8'), sb);
  }
  const fakeViz = { configure() {}, syncVisualState() {}, setManualStyle() {}, ingestVizFrame() {}, disconnectAudio() {}, setSoloLayer() {}, getTelemetry: () => ({}), reduced: false };
  const ctrl = new sb.HearShapeVisualControls({ visualRoot: makeEl('div'), overlayRoot: makeEl('div') }, fakeViz, () => {}, null);
  await ctrl.ready;

  assert.equal(ctrl.effectLab.layerDetails.open, true);
  assert.equal(ctrl.effectLab.layerTabBtns.size, 6);
  assert.equal(ctrl.effectLab.layerControls.size, 26);
  const beforeRange = ctrl.effectLab.layerControls.get('size').range;
  ctrl.effectLab.refreshLayerEditor(false);
  assert.strictEqual(beforeRange, ctrl.effectLab.layerControls.get('size').range);
  assert.equal(ctrl.effectLab.searchInputs.length, 2);
  assert.equal(ctrl.effectLab.pinsHosts[0].hidden, false);

  const searchInp = ctrl.effectLab.searchInputs[0];
  searchInp.value = 'шрифт';
  searchInp.dispatch('input');
  const hitList = searchInp.parentElement.children[1];
  assert.equal(hitList.hidden, false);
  hitList.children[0].children[0].dispatch('click');
  assert.equal(switchedView, 'overlay');

  searchInp.value = 'форма';
  searchInp.dispatch('input');
  assert.ok(hitList.children.some((row) => row.children[0].textContent.includes('Форма частиц')));

  // UX2-09 regression: switching to 'trails' updates telemetry IMMEDIATELY and separates enabled vs emission
  ctrl.config.visual.effects.trails = false;
  ctrl.config.visual.effectLayers.trails.enabled = true;
  ctrl.effectLab.selectLayer('trails');
  assert.ok(ctrl.effectLab.layerTelemetryEl.textContent.includes('Шлейф'), 'Telemetry must switch to Trails immediately');
  assert.ok(ctrl.effectLab.layerTelemetryEl.textContent.includes('Выключен'), 'Disabled trails must NOT claim Active');
  assert.equal(ctrl.effectLab.layerControls.get('enabled').el.checked, false, 'Enabled checkbox must match off chip');

  // Turning trails on while idle -> Enabled · Waiting for signal (not Active emission)
  ctrl.config.visual.effects.trails = true;
  ctrl.effectLab.refreshLayerEditor(false);
  assert.ok(ctrl.effectLab.layerTelemetryEl.textContent.includes('ожидает сигнала'), 'Enabled layer with no signal must say waiting for signal');
});

test('OBS studio preserves edits made during publish, keeps inspector focus, expands workspace, and defaults effect test to silent', async () => {
  const fs = require('node:fs');
  const path = require('node:path');
  const vm = require('node:vm');
  function makeEl(tag) {
    const listeners = {};
    const attrs = {};
    const cls = new Set();
    const el = {
      tagName: String(tag || 'div').toUpperCase(),
      className: '',
      textContent: '',
      value: '',
      checked: false,
      disabled: false,
      hidden: false,
      open: false,
      dataset: {},
      style: {},
      children: [],
      parentElement: null,
      classList: {
        add: (...a) => a.forEach((c) => cls.add(c)),
        remove: (...a) => a.forEach((c) => cls.delete(c)),
        toggle: (c, f) => (f === undefined ? (cls.has(c) ? (cls.delete(c), false) : (cls.add(c), true)) : (f ? cls.add(c) : cls.delete(c), !!f)),
        contains: (c) => cls.has(c),
      },
      setAttribute: (k, v) => { attrs[k] = String(v); },
      getAttribute: (k) => attrs[k] ?? null,
      append(...nodes) {
        for (const n of nodes) {
          if (typeof n === 'object') n.parentElement = el;
          el.children.push(n);
        }
      },
      contains(node) {
        let cur = node;
        while (cur) {
          if (cur === el) return true;
          cur = cur.parentElement;
        }
        return false;
      },
      replaceChildren(...nodes) { el.children = []; el.append(...nodes); },
      addEventListener(ev, fn) { (listeners[ev] ||= []).push(fn); },
      dispatch(ev, payload = {}) {
        for (const fn of listeners[ev] || []) fn({ target: el, stopPropagation() {}, preventDefault() {}, ...payload });
      },
      querySelector() { return null; },
      scrollIntoView() {}, focus() {}, select() {},
    };
    Object.defineProperty(el, 'valueAsNumber', { get: () => Number(el.value) });
    return el;
  }

  const containerEl = makeEl('div');
  let releasePublish = null;
  let postCalls = 0;
  const makeBasePayload = (orbX = 0) => ({
    visual: structuredClone(sb.HearShapeVisualPresets.defaults),
    overlay: {
      enabled: true, mode: 'now', style: 'inherit', palette: 'inherit', appearanceMode: 'sync',
      anchor: 'free', x: 4, y: 95, safe: 4, gap: 1.15, size: 1, opacity: 1, width: 1920, height: 1080,
      fps: 60, profile: 'streamer', font: 'system', fontWeight: 700, textScale: 1, titleScale: 1, artistScale: 1,
      lineHeight: 1.24, letterSpacing: -0.025, textAlign: 'auto', textValign: 'center', textWrap: 'nowrap',
      textMaxLines: 0, textTransform: 'none', trackLayout: 'row', textPadding: 0, textAnimation: 'rise',
      text: '#f9f7ff', accent: '#beb3ee', c1: '#77aaff', c2: '#b067ff', c3: '#ff9a68',
      branding: 'HearShape', message: '', autoHide: true, hideDelay: 5, showOrb: true, showTitle: true,
      showArtist: true, showCover: false, showLogo: false, showGenre: false, showEffects: false, showLyrics: true,
      hideDetails: false, showVersion: true, showNcsParticles: true, allowMelodyInObs: false,
      musicOnly: false, musicDevice: '', musicDeviceName: '', lockedItems: [],
      placements: { orb: { x: orbX, y: 0 }, track: { x: 0, y: 0 }, brand: { x: 0, y: 0 }, message: { x: 0, y: 0 }, lyrics: { x: 0, y: 0 } },
      itemScales: { orb: 1, track: 1, brand: 1, message: 1, lyrics: 1 },
      itemBoxes: { orb: { w: 0, h: 0 }, track: { w: 0, h: 0 }, brand: { w: 0, h: 0 }, message: { w: 0, h: 0 }, lyrics: { w: 0, h: 0 } },
    },
    widget: { variant: 'orb', pinned: false, background: 'transparent', bgColor: '#0b0e1a', bgOpacity: 0.72, showBorder: false, trackCardBg: false, width: 260, height: 260, snap: true, clickThrough: false },
    presets: {}, themes: {}, lyrics: {},
  });

  const sb = {
    location: { port: '8000', origin: 'http://127.0.0.1:8000' },
    document: {
      activeElement: null,
      createElement: makeEl,
      getElementById: () => null,
      querySelector: (sel) => (sel === '.container' ? containerEl : null),
    },
    Option: function Option(label, value) { const o = makeEl('option'); o.textContent = label; o.value = value; return o; },
    ResizeObserver: class { observe() {} disconnect() {} },
    requestAnimationFrame: (fn) => fn(),
    localStorage: { getItem: () => null, setItem() {} },
    structuredClone, addEventListener() {}, setTimeout, clearTimeout, setInterval, clearInterval,
    requestAnimationFrame: (cb) => cb(),
    performance: { now: () => Date.now() },
    Math, Number, Object, Array, String, Boolean, JSON, Map, Set,
    fetch: async (url, opts = {}) => {
      if (url === '/api/visual' && opts.method === 'POST') {
        postCalls += 1;
        const body = JSON.parse(opts.body);
        const sentX = body.overlay.placements.orb.x;
        if (postCalls === 1) {
          await new Promise((resolve) => { releasePublish = resolve; });
        }
        return { ok: true, json: async () => makeBasePayload(sentX) };
      }
      return { ok: true, json: async () => (url === '/api/visual' ? makeBasePayload(0) : { open: false }) };
    },
  };
  sb.window = sb;
  for (const file of ['visual-presets.js', 'visual-director.js', 'overlay-layout.js', 'visual-effect-lab.js', 'visual-controls.js']) {
    vm.runInNewContext(fs.readFileSync(path.join(REPO_ROOT, 'static', file), 'utf8'), sb);
  }
  const fakeViz = { configure() {}, syncVisualState() {}, setManualStyle() {}, ingestVizFrame() {}, disconnectAudio() {}, setSoloLayer() {}, getTelemetry: () => ({}), reduced: false };
  const ctrl = new sb.HearShapeVisualControls({ visualRoot: makeEl('div'), overlayRoot: makeEl('div') }, fakeViz, () => {}, null);
  await ctrl.ready;

  // 1. Effect tests default to SILENT (never leak into loopback audio!)
  assert.equal(ctrl.effectLab.soundEnabled, false);
  assert.equal(ctrl.effectLab.soundBtn.getAttribute('aria-pressed'), 'false');

  // 2. Opening OBS studio widens .container and preserves inspector input focus across updates
  ctrl.preview.hidden = false;
  ctrl.editActive = true;
  ctrl.renderStudioControls();
  assert.equal(containerEl.classList.contains('studio-wide'), true);
  const xInput = ctrl._studioInspector.inputs.x;
  assert.ok(xInput);
  sb.document.activeElement = xInput;
  ctrl.stageObsDraft({ placements: { ...ctrl.config.overlay.placements, orb: { x: 8, y: 0 } } });
  ctrl.renderStudioControls();
  assert.strictEqual(ctrl._studioInspector.inputs.x, xInput);

  // 3. Concurrent publish race: edit X=13 while X=8 is in-flight -> X=13 MUST survive in obsDraft!
  const publishPromise = ctrl.applyObsDraft();
  assert.equal(ctrl.obsPublishing, true);
  ctrl.stageObsDraft({ placements: { ...ctrl.obsDraft.placements, orb: { x: 13, y: 0 } } });
  releasePublish();
  await publishPromise;
  assert.equal(ctrl.obsPublishing, false);
  assert.equal(ctrl.config.overlay.placements.orb.x, 8);
  assert.equal(ctrl.obsDraftDirty, true);
  assert.equal(ctrl.obsDraft.placements.orb.x, 13);

  // Publishing the newer revision clears the draft cleanly
  await ctrl.applyObsDraft();
  assert.equal(ctrl.obsDraft, null);
  assert.equal(ctrl.obsDraftDirty, false);
  assert.equal(ctrl.config.overlay.placements.orb.x, 13);

  // Closing preview restores normal container width
  ctrl.closePreview();
  assert.equal(containerEl.classList.contains('studio-wide'), false);
});

test('named OBS theme draft isolation, localStorage draft reload restore, mobile drawers, labels, and sync diagnostics', async () => {
  const fs = require('node:fs');
  const path = require('node:path');
  const vm = require('node:vm');
  const makeEl = (tag) => {
    const cls = new Set();
    const attrs = {};
    const listeners = {};
    const el = {
      tagName: tag.toUpperCase(),
      className: '',
      classList: {
        add: (...names) => names.forEach(n => cls.add(n)),
        remove: (...names) => names.forEach(n => cls.delete(n)),
        toggle: (n, f) => { const on = f === undefined ? !cls.has(n) : Boolean(f); if (on) cls.add(n); else cls.delete(n); return on; },
        contains: (n) => cls.has(n),
      },
      style: {}, dataset: {}, children: [], hidden: false, open: false, disabled: false,
      value: '', textContent: '', checked: false, type: '', scrolled: 0,
      setAttribute: (k, v) => { attrs[k] = String(v); },
      getAttribute: (k) => attrs[k] ?? null,
      addEventListener: (ev, fn) => { (listeners[ev] ||= []).push(fn); },
      dispatchEvent: (ev) => { for (const fn of listeners[ev.type] || []) fn(ev); },
      append(...nodes) {
        for (const n of nodes) {
          if (n && typeof n === 'object') { n.parentElement = el; el.children.push(n); }
        }
      },
      replaceChildren(...nodes) { el.children = []; el.append(...nodes); },
      contains(target) {
        let cur = target;
        while (cur) { if (cur === el) return true; cur = cur.parentElement; }
        return false;
      },
      querySelector: () => null,
      scrollIntoView() { el.scrolled += 1; },
      focus() {},
      click() { for (const fn of listeners.click || []) fn({ target: el, preventDefault() {}, stopPropagation() {} }); },
    };
    return el;
  };

  const storage = new Map();
  const serverState = {
    configVersion: 2,
    visual: { style: 'aurora', palette: 'synth', colorAccentStrength: 0.85, colorAccentInterval: 0.85, randomSeed: 42137, favorites: [], effects: { impulses: true, glow: true, bloom: true, scene: true }, effectLayers: {} },
    overlay: {
      enabled: true, mode: 'now', style: 'inherit', palette: 'inherit', appearanceMode: 'sync',
      anchor: 'free', x: 4, y: 95, safe: 4, gap: 1.15, size: 1, opacity: 1, width: 1920, height: 1080,
      fps: 60, profile: 'streamer', font: 'system', fontWeight: 700, textScale: 1, titleScale: 1, artistScale: 1,
      lineHeight: 1.24, letterSpacing: -0.025, textAlign: 'auto', textValign: 'center', textWrap: 'nowrap',
      textMaxLines: 0, textTransform: 'none', trackLayout: 'row', textPadding: 0, textAnimation: 'rise',
      text: '#f9f7ff', accent: '#beb3ee', c1: '#77aaff', c2: '#b067ff', c3: '#ff9a68',
      branding: 'HearShape', message: '', autoHide: true, hideDelay: 5, showOrb: true, showTitle: true,
      showArtist: true, showCover: false, showLogo: false, showGenre: false, showEffects: false, showLyrics: true,
      hideDetails: false, showVersion: true, showNcsParticles: true, allowMelodyInObs: false,
      musicOnly: false, musicDevice: '', musicDeviceName: '', lockedItems: [],
      placements: { orb: { x: 0, y: 0 }, track: { x: 0, y: 0 }, brand: { x: 0, y: 0 }, message: { x: 0, y: 0 }, lyrics: { x: 0, y: 0 } },
      itemScales: { orb: 1, track: 1, brand: 1, message: 1, lyrics: 1 },
      itemBoxes: { orb: { w: 0, h: 0 }, track: { w: 0, h: 0 }, brand: { w: 0, h: 0 }, message: { w: 0, h: 0 }, lyrics: { w: 0, h: 0 } },
    },
    widget: { variant: 'orb', pinned: true, clickThrough: true, snap: false, background: 'transparent', bgColor: '#0b0e1a', bgOpacity: 0.72, showBorder: false, trackCardBg: false, width: 260, height: 260 },
    presets: {},
    themes: {
      StreamA: {
        mode: 'now', style: 'inherit', palette: 'inherit', appearanceMode: 'sync',
        placements: { orb: { x: 35, y: 0 }, track: { x: 0, y: 0 }, brand: { x: 0, y: 0 }, message: { x: 0, y: 0 }, lyrics: { x: 0, y: 0 } },
        itemScales: { orb: 1, track: 1, brand: 1, message: 1, lyrics: 1 },
        itemBoxes: { orb: { w: 0, h: 0 }, track: { w: 0, h: 0 }, brand: { w: 0, h: 0 }, message: { w: 0, h: 0 }, lyrics: { w: 0, h: 0 } },
      },
    },
    lyrics: {},
  };

  let postCount = 0;
  const bootCtrl = async () => {
    const sb = {
      location: { port: '8000', origin: 'http://127.0.0.1:8000' },
      document: { activeElement: null, createElement: makeEl, getElementById: () => null, querySelector: () => makeEl('div') },
      Option: function Option(label, value) { const o = makeEl('option'); o.textContent = label; o.value = value; return o; },
      localStorage: {
        getItem: (k) => (storage.has(k) ? storage.get(k) : null),
        setItem: (k, v) => { storage.set(k, String(v)); },
        removeItem: (k) => { storage.delete(k); },
      },
      structuredClone, addEventListener() {}, setTimeout, clearTimeout, setInterval, clearInterval,
      requestAnimationFrame: (cb) => cb(),
      performance: { now: () => Date.now() },
      Math, Number, Object, Array, String, Boolean, JSON, Map, Set,
      fetch: async (url, opts = {}) => {
        if (url === '/api/visual' && opts.method === 'POST') {
          postCount += 1;
          const body = JSON.parse(opts.body);
          if (body.theme_upsert && body.theme_upsert.name) {
            serverState.themes = { ...serverState.themes, [body.theme_upsert.name]: structuredClone(body.theme_upsert.value) };
            serverState.themeVersions = { ...(serverState.themeVersions || {}), [body.theme_upsert.name]: ((serverState.themeVersions || {})[body.theme_upsert.name] || 0) + 1 };
          }
          if (body.theme_delete && body.theme_delete.name) {
            const copy = { ...serverState.themes };
            delete copy[body.theme_delete.name];
            serverState.themes = copy;
          }
          if (body.themes) serverState.themes = structuredClone(body.themes);
          if (body.overlay) serverState.overlay = structuredClone(body.overlay);
          serverState.configVersion += 1;
          return { ok: true, status: 200, json: async () => structuredClone(serverState) };
        }
        return { ok: true, json: async () => (url === '/api/visual' ? structuredClone(serverState) : { open: true, widget: serverState.widget }) };
      },
    };
    sb.window = sb;
    for (const file of ['visual-presets.js', 'visual-director.js', 'overlay-layout.js', 'visual-effect-lab.js', 'visual-controls.js']) {
      vm.runInNewContext(fs.readFileSync(path.join(REPO_ROOT, 'static', file), 'utf8'), sb);
    }
    const fakeViz = { configure() {}, syncVisualState() {}, setManualStyle() {}, ingestVizFrame() {}, disconnectAudio() {}, setSoloLayer() {}, getTelemetry: () => ({}), reduced: false, motion: { style: 'aurora' } };
    const ctrl = new sb.HearShapeVisualControls({ visualRoot: makeEl('div'), overlayRoot: makeEl('div') }, fakeViz, () => {}, null);
    await ctrl.ready;
    return ctrl;
  };

  // 1. Named theme draft stays isolated from live StreamA until explicit publish
  const ctrl1 = await bootCtrl();
  const themePicker = ctrl1.pickers.find(p => p.collection === 'themes');
  assert.ok(themePicker);
  themePicker.select.value = 'StreamA';
  ctrl1.stageObsDraft({ placements: { ...ctrl1.config.overlay.placements, orb: { x: 26, y: 0 } } });
  const updateBtn = themePicker.select.parentElement.children.find(b => b.textContent === 'Обновить выбранный');
  assert.ok(updateBtn);
  updateBtn.click();
  // Live server StreamA MUST still have x=35 (zero POST sent!)
  assert.equal(postCount, 0);
  assert.equal(serverState.themes.StreamA.placements.orb.x, 35);
  assert.equal(ctrl1.obsDraftThemeName, 'StreamA');
  assert.equal(ctrl1.obsDraftDirty, true);
  assert.ok(storage.has('hearshape_obs_draft_v1'));

  // 2. Simulated page reload restores the named theme draft (x=26) cleanly from localStorage!
  const ctrl2 = await bootCtrl();
  assert.equal(ctrl2.obsDraftDirty, true);
  assert.equal(ctrl2.obsDraftRestored, true);
  assert.equal(ctrl2.obsDraftThemeName, 'StreamA');
  assert.equal(ctrl2.obsDraft.placements.orb.x, 26);
  assert.equal(ctrl2.draftBar.hidden, false);

  // Explicit publish sends themes.StreamA=26 and clears localStorage draft
  await ctrl2.applyObsDraft();
  assert.equal(postCount, 1);
  assert.equal(serverState.themes.StreamA.placements.orb.x, 26);
  assert.equal(ctrl2.obsDraftDirty, false);
  assert.equal(storage.has('hearshape_obs_draft_v1'), false);

  // 3. Explicit delete draft removes unsaved edit from memory & localStorage
  ctrl2.stageObsDraft({ placements: { ...ctrl2.config.overlay.placements, orb: { x: 21, y: 0 } } });
  assert.ok(storage.has('hearshape_obs_draft_v1'));
  ctrl2.discardObsDraft();
  assert.equal(ctrl2.obsDraftDirty, false);
  assert.equal(storage.has('hearshape_obs_draft_v1'), false);

  // 4. Opening editor scrolls the editor into view from its sticky head, so the head never covers the canvas toolbar
  ctrl2.togglePreviewEditor();
  assert.ok(ctrl2.studioPinnedHead.scrolled >= 1);
  assert.equal(ctrl2.editorButton.getAttribute('aria-pressed'), 'true');
  assert.equal(ctrl2.previewButton.getAttribute('aria-pressed'), 'false');
  assert.equal(ctrl2.previewOffButton.getAttribute('aria-pressed'), 'false');
  assert.equal(ctrl2.studioWorkspace.dataset.mobileDrawer, 'none');
  ctrl2.mobileLayersBtn.click();
  assert.equal(ctrl2.studioWorkspace.dataset.mobileDrawer, 'layers');
  ctrl2.mobilePropsBtn.click();
  assert.equal(ctrl2.studioWorkspace.dataset.mobileDrawer, 'props');

  // 4b. With the editor open, the draft lives in its pinned head only: one Publish, plus Discard
  ctrl2.stageObsDraft({ placements: { ...ctrl2.config.overlay.placements, orb: { x: 22, y: 0 } } });
  assert.equal(ctrl2.draftBar.hidden, true);
  const headLabels = ctrl2.studioPinnedHead.children[1].children.map(b => b.textContent);
  assert.ok(headLabels.includes('Удалить черновик'), `head buttons: ${headLabels}`);
  ctrl2.discardObsDraft();
  ctrl2.closePreview();
  ctrl2.stageObsDraft({ placements: { ...ctrl2.config.overlay.placements, orb: { x: 23, y: 0 } } });
  assert.equal(ctrl2.draftBar.hidden, false);
  ctrl2.discardObsDraft();
  ctrl2.togglePreviewEditor();

  // 5. Distinct Sphere vs Layer density labels, Widget recovery buttons, and Sync Diagnostic line
  assert.equal(ctrl2.fieldMap.get('visual.density').row.children[0].textContent, 'Плотность всей сферы');
  assert.equal(ctrl2.effectLab.layerControls.get('maxParticles').row.children[0].children[0].textContent, 'Лимит частиц слоя');
  assert.ok(ctrl2.moveWidgetBtn && ctrl2.resetCornerBtn && ctrl2.recoverControlBtn);
  assert.ok(ctrl2.visualSyncDiag.textContent.includes('v3'));
  ctrl2.toggleDemoScene();
  assert.ok(ctrl2.obsSyncDiag.textContent.includes('Демосигнал'));
});

test('JS build vs synth lead label separation and configurable colorAccentStrength/colorAccentInterval', () => {
  const audio = new HearShapeVisualAudio();
  const motion = new HearShapeVisualMotion(audio);
  motion.configure({ ...defaults, colorAccentStrength: 0.9, colorAccentInterval: 1.5 });

  // Strong build without synth confidence MUST report 'build', never 'synth'
  audio.silent = false;
  audio.activity = 0.9;
  audio.values.build = 0.72;
  audio.values.synth = 0.04;
  audio.values.kick = 0.1;
  audio.values.snareBand = 0.05;
  audio.values.bassline = 0.2;
  assert.equal(motion._selectLocalLead(audio.values)[0], 'build');

  // Confident synth reports 'synth'
  audio.values.synth = 0.58;
  assert.equal(motion._selectLocalLead(audio.values)[0], 'synth');

  // Configurable colorAccentInterval holds steady across rapid beats (< 1.5s) and shifts after interval
  const ce = new HearShapeMusicalColor();
  const opts = { ...defaults, colorAccentStrength: 0.9, colorAccentInterval: 1.5 };
  const beatAudio = { silent: false, rms: 0.65, beat: 0.85, kick: 0.82, downbeat: 0.75, beatPhase: 0.05, chroma: 0.4, onset: 0.7, build: 0, peak: 0.4, reprise: 0, snareBand: 0.1 };
  ce.update(1000, 1 / 60, opts, motion.mood, motion.layers, false, motion.geometry.values, beatAudio);
  const firstAccentAt = ce.lastAccentAt;
  assert.equal(firstAccentAt, 1000);
  // Rapid beat 400ms later MUST NOT retrigger accent
  ce.update(1400, 1 / 60, opts, motion.mood, motion.layers, false, motion.geometry.values, beatAudio);
  assert.equal(ce.lastAccentAt, 1000);
  // Beat 1600ms later (>= 1.5s) triggers cleanly
  ce.update(2600, 1 / 60, opts, motion.mood, motion.layers, false, motion.geometry.values, beatAudio);
  assert.equal(ce.lastAccentAt, 2600);
});

test('quality profiles scale render resolution, HiDPI cap, and FBO qualityMeta monotonically', () => {
  const fs = require('node:fs');
  const path = require('node:path');
  const vm = require('node:vm');
  const order = ['eco', 'streamer', 'balanced', 'high', 'ultra', 'cinematic'];
  for (let i = 1; i < order.length; i++) {
    const prev = profiles[order[i - 1]];
    const curr = profiles[order[i]];
    assert.ok(curr.resolution > prev.resolution, `${order[i]} resolution must exceed ${order[i - 1]}`);
    assert.ok(curr.max > prev.max, `${order[i]} max px must exceed ${order[i - 1]}`);
    assert.ok(curr.fluidSize > prev.fluidSize, `${order[i]} fluidSize must exceed ${order[i - 1]}`);
    assert.ok(curr.historyScale >= prev.historyScale, `${order[i]} historyScale must be monotonic`);
    assert.ok(curr.milkdropScale >= prev.milkdropScale, `${order[i]} milkdropScale must be monotonic`);
  }
  assert.ok(profiles.high.max >= 1920);
  assert.ok(profiles.ultra.max >= 2560);
  assert.ok(profiles.cinematic.max >= 3200);

  // Verify HearShapeVisualMotion propagates qualityMeta into scene state
  const audio = new HearShapeVisualAudio();
  const motion = new HearShapeVisualMotion(audio);
  motion.configure({ ...defaults, profile: 'cinematic' });
  const scCin = motion.scene(profiles.cinematic, false, 100);
  const scEco = motion.scene(profiles.eco, false, 100);
  assert.equal(scCin.qualityMeta.fluidSize, profiles.cinematic.fluidSize);
  assert.equal(scCin.qualityMeta.milkdropScale, 1.0);
  assert.equal(scEco.qualityMeta.fluidSize, profiles.eco.fluidSize);
  assert.ok(scCin.qualityMeta.historyScale > scEco.qualityMeta.historyScale);

  // Verify HearShapeVisualizer.render scales canvas dimensions according to selected profile and HiDPI
  const vizCtx = {
    window: {
      HearShapeVisualPresets,
      HearShapeVisualAudio,
      HearShapeVisualMotion,
      HearShapeSeededPoints: () => new Float32Array(0),
      devicePixelRatio: 2.0,
      HearShapeCanvasOrb: () => {},
      HearShapeCanvasParticles: () => {},
      HearShapeCanvasEffects: () => {},
    },
    matchMedia: () => ({ matches: false }),
    ResizeObserver: class { observe() {} disconnect() {} },
    requestAnimationFrame: () => 1,
    cancelAnimationFrame: () => {},
    document: { hidden: false },
    performance: { now: () => 100 },
  };
  vizCtx.globalThis = vizCtx;
  vm.runInNewContext(fs.readFileSync(path.join(REPO_ROOT, 'static', 'visualizer.js'), 'utf8'), vizCtx);

  const noopCtx2d = {
    imageSmoothingEnabled: false,
    imageSmoothingQuality: 'low',
    clearRect() {}, save() {}, translate() {}, restore() {},
  };
  const makeCanvas = () => ({
    width: 0, height: 0, style: {},
    addEventListener() {}, removeEventListener() {},
    getBoundingClientRect: () => ({ width: 800, height: 800 }),
    getContext: (type) => (type === '2d' ? noopCtx2d : null),
  });
  const glCanvas = makeCanvas();
  const ovCanvas = makeCanvas();
  const viz = new vizCtx.window.HearShapeVisualizer(glCanvas, ovCanvas);
  // Simulate WebGL GPU with 4096 max texture size
  viz.gpu = { maxRenderSize: 4096, draw() {}, dispose() {} };
  viz.bounds = { width: 800, height: 800 };

  viz.render(profiles.eco, 100, false);
  const ecoW = glCanvas.width;
  viz.render(profiles.balanced, 100, false);
  const balW = glCanvas.width;
  viz.render(profiles.high, 100, false);
  const highW = glCanvas.width;
  viz.render(profiles.cinematic, 100, false);
  const cinW = glCanvas.width;

  assert.equal(ecoW, 600);    // 800 * 0.75 * min(1.0, 2.0) = 600
  assert.equal(balW, 1440);   // min(800 * 1.25 * 2.0 = 2000, max=1440) = 1440
  assert.equal(highW, 1920);  // min(800 * 1.50 * 2.0 = 2400, max=1920) = 1920
  assert.equal(cinW, 3200);   // min(800 * 2.00 * 2.0 = 3200, max=3200) = 3200
  assert.equal(ovCanvas.width, 3200);
  assert.equal(noopCtx2d.imageSmoothingQuality, 'high');
  assert.equal(viz.getTelemetry().renderSize.width, 3200);
});

test('OBS normal preview Fit scaling constrains 1920x1080 canvas at 430, 960, and 1280 px without horizontal overflow', async () => {
  const fs = require('node:fs');
  const path = require('node:path');
  const vm = require('node:vm');
  const makeEl = (tag, cls = '') => {
    const el = {
      tagName: String(tag || 'div').toUpperCase(),
      className: cls,
      children: [],
      style: {},
      dataset: {},
      attributes: {},
      hidden: false,
      disabled: false,
      value: '',
      checked: false,
      textContent: '',
      clientWidth: 0,
      parentElement: null,
      listeners: {},
      classList: {
        add(...c) { const s = new Set(el.className.split(/\s+/).filter(Boolean)); c.forEach(x => s.add(x)); el.className = [...s].join(' '); },
        remove(...c) { const s = new Set(el.className.split(/\s+/).filter(Boolean)); c.forEach(x => s.delete(x)); el.className = [...s].join(' '); },
        toggle(c, f) { const s = new Set(el.className.split(/\s+/).filter(Boolean)); const on = f === undefined ? !s.has(c) : Boolean(f); if (on) s.add(c); else s.delete(c); el.className = [...s].join(' '); return on; },
        contains(c) { return el.className.split(/\s+/).includes(c); },
      },
      append(...nodes) { for (const n of nodes) { if (n && typeof n === 'object') { n.parentElement = el; el.children.push(n); } } },
      replaceChildren(...nodes) { el.children = []; el.append(...nodes); },
      setAttribute(k, v) { el.attributes[k] = String(v); },
      getAttribute(k) { return el.attributes[k] ?? null; },
      addEventListener(type, fn) { (el.listeners[type] ||= []).push(fn); },
      querySelector(sel) {
        if (sel === 'iframe') {
          const walk = (n) => {
            for (const c of n.children || []) {
              if (c.tagName === 'IFRAME') return c;
              const hit = walk(c);
              if (hit) return hit;
            }
            return null;
          };
          return walk(el);
        }
        return null;
      },
    };
    return el;
  };
  const cfg = {
    configVersion: 1,
    visual: { style: 'aurora', palette: 'auto', profile: 'high', fps: 60, favorites: [], effects: {}, effectLayers: {} },
    overlay: { enabled: true, width: 1920, height: 1080, mode: 'now', placements: { orb: { x: 0, y: 0 }, track: { x: 0, y: 0 }, brand: { x: 0, y: 0 }, message: { x: 0, y: 0 }, lyrics: { x: 0, y: 0 } } },
    widget: { variant: 'orb', fps: 0 },
    presets: {},
    themes: { StreamA: { width: 1920, height: 1080, mode: 'now' } },
    themeVersions: { StreamA: 1 },
    lyrics: {},
  };
  const sb = {
    console, setTimeout, clearTimeout, setInterval, clearInterval,
    structuredClone, URL, URLSearchParams, encodeURIComponent,
    location: { port: '8000', origin: 'http://127.0.0.1:8000', href: 'http://127.0.0.1:8000/' },
    innerWidth: 1280,
    Option: function Option(label, value) { const o = makeEl('option'); o.textContent = label; o.value = value; return o; },
    document: { createElement: (t) => makeEl(t), getElementById: () => null, querySelector: () => makeEl('div'), activeElement: null, hidden: false },
    addEventListener() {},
    localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
    Math, Number, Object, Array, String, Boolean, JSON, Map, Set,
    fetch: async () => ({ ok: true, status: 200, json: async () => structuredClone(cfg) }),
  };
  sb.window = sb;
  for (const file of ['visual-presets.js', 'visual-director.js', 'overlay-layout.js', 'visual-effect-lab.js', 'visual-controls.js']) {
    vm.runInNewContext(fs.readFileSync(path.join(REPO_ROOT, 'static', file), 'utf8'), sb);
  }
  const fakeViz = { configure() {}, syncVisualState() {}, setManualStyle() {}, ingestVizFrame() {}, disconnectAudio() {}, setSoloLayer() {}, getTelemetry: () => ({}), reduced: false, motion: { style: 'aurora' } };
  const ctrl = new sb.HearShapeVisualControls({ visualRoot: makeEl('div'), overlayRoot: makeEl('div') }, fakeViz, () => {}, null);
  await ctrl.ready;

  ctrl.togglePreview(ctrl.previewButton, false);
  assert.equal(ctrl.preview.hidden, false);
  assert.equal(ctrl.studioPinnedHead.hidden, false);
  for (const [vp, panelW] of [[430, 390], [960, 820], [1280, 900]]) {
    sb.innerWidth = vp;
    ctrl.preview.clientWidth = panelW;
    ctrl.preview.parentElement.clientWidth = panelW;
    ctrl.studioWrap.clientWidth = panelW;
    ctrl.updatePreviewSize();
    const iframe = ctrl.preview.querySelector('iframe');
    assert.ok(iframe);
    const m = /scale\(([0-9.]+)\)/.exec(iframe.style.transform || '');
    assert.ok(m, `Expected transform scale at ${vp}px`);
    const sc = Number(m[1]);
    assert.ok(sc > 0.15 && sc <= (panelW / 1920) + 0.01, `Scale ${sc} must fit 1920px into ${panelW}px at vp=${vp}`);
    // One zoom control: the list itself shows the fitted scale.
    const fitOpt = ctrl.zoomSelect.children.find(o => o.value === 'fit');
    assert.equal(ctrl.zoomSelect.value, 'fit');
    assert.ok(fitOpt.textContent.includes('Вписать'), `Expected Fit label at ${vp}px`);
    assert.ok(!fitOpt.textContent.includes('(100%)'), `1920px canvas must NOT render at 100% on ${vp}px`);
  }
});

test('i18n supports all 5 Alpha locales with full key parity and independent OBS viewer language', () => {
  const i18n = require('../static/i18n.js');
  assert.deepEqual(i18n.LOCALES, ['ru', 'en', 'ko', 'ja', 'zh-Hans']);
  const baseKeys = Object.keys(i18n.DICT.ru);
  assert.ok(baseKeys.length >= 90, `expected rich i18n dictionary, got ${baseKeys.length} keys`);
  for (const locale of i18n.LOCALES) {
    for (const key of baseKeys) {
      assert.ok(
        Object.hasOwn(i18n.DICT[locale], key) && String(i18n.DICT[locale][key]).trim().length > 0,
        `missing or empty translation for ${locale}.${key}`,
      );
    }
    const trig = i18n.t('orb.trigger_prefix', { name: i18n.t('orb.trigger.snare', null, locale) }, locale);
    assert.ok(!trig.includes('{name}'), `uninterpolated placeholder in ${locale}: ${trig}`);
    const bulk = i18n.t('collections.bulk_add', { count: 3 }, locale);
    assert.ok(bulk.includes('3') && !bulk.includes('{count}'), `bad count interpolation in ${locale}: ${bulk}`);
  }
  // Independent OBS viewer caption language vs app language
  assert.equal(i18n.resolveViewerLang('ja', 'ru'), 'ja');
  assert.equal(i18n.resolveViewerLang('zh-Hans', 'en'), 'zh-Hans');
  assert.equal(i18n.resolveViewerLang('inherit', 'ko'), 'ko');
  assert.equal(i18n.resolveViewerLang('', 'en'), 'en');
});

test('wizard preserves settings via patch, stays open on HTTP 409 without switching app lang, previews selected device, and shows FPS profile cap', async () => {
  const fs = require('node:fs');
  const path = require('node:path');
  const vm = require('node:vm');

  const bodyClasses = new Set();
  const makeStubEl = () => {
    const el = {
      id: '', className: '', innerHTML: '', hidden: false,
      attrs: {},
      setAttribute(k, v) { this.attrs[k] = String(v); },
      getAttribute(k) { return this.attrs[k] ?? null; },
      addEventListener() {},
      querySelector() { return null; },
      querySelectorAll() { return []; },
      contains() { return false; },
    };
    return el;
  };
  let fetched = [];
  let force409 = true;
  const sb = {
    location: { port: '8000', origin: 'http://127.0.0.1:8000' },
    document: {
      activeElement: null,
      documentElement: { lang: 'zh-Hans', dataset: { uiMode: 'standard' } },
      body: {
        appendChild() {},
        classList: { add: (c) => bodyClasses.add(c), remove: (c) => bodyClasses.delete(c), contains: (c) => bodyClasses.has(c) },
      },
      createElement: () => makeStubEl(),
      getElementById: () => null,
      querySelector: () => null,
      querySelectorAll: () => [],
      dispatchEvent() {},
    },
    localStorage: { getItem: () => null, setItem() {} },
    matchMedia: () => ({ matches: false }),
    setTimeout: () => 0,
    clearTimeout() {},
    Math, Number, Object, Array, String, Boolean, JSON, Map, Set,
    hearshapeGetMeasuredFps: () => 58,
    fetch: async (url, opts = {}) => {
      const body = opts.body ? JSON.parse(opts.body) : null;
      fetched.push({ url, method: opts.method || 'GET', body });
      if (force409 && (url === '/api/config' || url === '/api/visual')) {
        return { ok: false, status: 409, json: async () => ({ message: 'Conflict' }) };
      }
      if (url === '/api/devices/diagnose') return { ok: true, status: 200, json: async () => ({ checks: [] }) };
      if (url === '/api/devices') return { ok: true, status: 200, json: async () => ({ devices: [] }) };
      return { ok: true, status: 200, json: async () => body || {} };
    },
  };
  sb.window = sb;
  for (const file of ['i18n.js', 'visual-presets.js', 'wizard.js']) {
    vm.runInNewContext(fs.readFileSync(path.join(REPO_ROOT, 'static', file), 'utf8'), sb);
  }

  // Server currently confirmed zh-Hans
  sb.HearShapeI18n.setLang('zh-Hans', { silent: true });
  const wiz = sb.HearShapeWizard;
  wiz.open(1);
  wiz.draft.app_lang = 'ja';
  wiz.draft.profile = 'eco';
  wiz.draft.fps = 120;

  // Check FPS profile cap + measured FPS summary
  const summary = wiz.formatPerfSummary();
  assert.ok(summary.includes('120') && summary.includes('30') && summary.includes('58'), `unexpected FPS summary: ${summary}`);

  // 1. Simulate HTTP 409 on both /api/config and /api/visual
  await wiz.applyAndFinish('open_app', { startImmediately: false });
  assert.equal(wiz.isOpen, true, 'Wizard MUST remain open when save returns 409');
  assert.equal(wiz.draft.app_lang, 'ja', 'Entered draft language must be preserved for retry');
  assert.equal(sb.HearShapeI18n.getLang(), 'zh-Hans', 'App language MUST NOT switch when server returns 409');
  assert.ok(wiz.saveError && wiz.saveError.items.length === 2, 'Error banner must list both failed requests');
  assert.ok(!fetched.some(r => r.body?.setup_completed === true), 'setup_completed MUST NOT be sent when save fails');

  // Verify visual request used partial visual_patch / widget_patch (not full replacement)
  const visReq = fetched.find(r => r.url === '/api/visual');
  assert.ok(visReq && visReq.body.visual_patch && visReq.body.widget_patch, 'Wizard must send visual_patch and widget_patch');
  assert.equal(visReq.body.visual, undefined, 'Wizard must not send full visual replacement');
  assert.equal(visReq.body.widget, undefined, 'Wizard must not send full widget replacement');

  // 1b. Partial save failure: /api/config returns 200, /api/visual returns 500 -> setup_completed MUST STILL NOT be set!
  force409 = false;
  fetched = [];
  const prevFetch = sb.fetch;
  sb.fetch = async (url, opts = {}) => {
    const body = opts.body ? JSON.parse(opts.body) : null;
    fetched.push({ url, method: opts.method || 'GET', body });
    if (url === '/api/visual') {
      return { ok: false, status: 500, json: async () => ({ message: 'Visual write failed' }) };
    }
    return { ok: true, status: 200, json: async () => body || {} };
  };
  await wiz.applyAndFinish('open_app', { startImmediately: false });
  assert.equal(wiz.isOpen, true, 'Wizard MUST remain open when /api/visual fails after /api/config succeeded');
  assert.equal(sb.HearShapeI18n.getLang(), 'zh-Hans', 'App language MUST NOT switch on partial save failure');
  assert.ok(!fetched.some(r => r.body?.setup_completed === true), 'setup_completed MUST NOT be persisted when /api/visual fails');
  sb.fetch = prevFetch;

  // 2. Retry succeeds when both /api/config and /api/visual return 200 -> finalizes setup_completed=true, closes wizard, switches app language
  fetched = [];
  await wiz.applyAndFinish('open_app', { startImmediately: false });
  assert.equal(wiz.isOpen, false, 'Wizard should close once both saves and completion succeed');
  assert.equal(sb.HearShapeI18n.getLang(), 'ja', 'App language should switch only after save succeeds');
  const setupDoneReq = fetched.find(r => r.url === '/api/config' && r.body?.setup_completed === true);
  assert.ok(setupDoneReq, 'setup_completed=true must be persisted in phase 2 after both saves succeed');
  assert.ok(fetched.indexOf(setupDoneReq) > fetched.findIndex(r => r.url === '/api/visual'), 'setup_completed=true must happen AFTER /api/visual succeeds');

  // 3. Step 2 preview device switch posts immediately to /api/config
  fetched = [];
  await wiz.switchPreviewDevice('28');
  assert.ok(fetched.some(r => r.url === '/api/config' && r.body?.device === '28'), 'Step 2 must switch active capture device immediately');

  // 4. Unified audio source state: silence -> 61% signal -> disconnected -> switching
  sb.HearShapeI18n.setLang('ru', { silent: true });
  wiz.draft.app_lang = 'ru';
  wiz.deviceSwitchError = '';
  wiz.switchingDevice = false;
  wiz.diag = { state: 'no_signal', checks: [] };
  wiz.signalLevel = 0;
  const stSilent = wiz.getAudioSignalState();
  assert.equal(stSilent.state, 'silence');
  assert.ok(stSilent.hintText.includes('Звука нет'));

  wiz.signalLevel = 0.61;
  const stSig = wiz.getAudioSignalState();
  assert.equal(stSig.state, 'signal');
  assert.ok(stSig.meterText.includes('61%'));
  assert.ok(!stSig.hintText.includes('Звука нет'), 'Silence hint MUST disappear when signal is 61%');

  wiz.diag = { state: 'disconnected', checks: [] };
  const stDisc = wiz.getAudioSignalState();
  assert.equal(stDisc.state, 'disconnected');
  assert.ok(stDisc.hintText.includes('Устройство отключилось'));

  wiz.switchingDevice = true;
  const stSwitch = wiz.getAudioSignalState();
  assert.equal(stSwitch.state, 'switching');

  // 5. Step 5 honest provider statuses & collapsed optional sections
  wiz.draft.offline_mode = false;
  wiz.step = 5;
  const step5Html = wiz.renderStepBody();
  assert.ok(step5Html.includes('Выбран для онлайн-поиска'), 'Shazam must say Selected for online search instead of Ready');
  assert.ok(step5Html.includes('Проверить настройку'), 'Provider test button must say Check configuration');
  assert.ok(step5Html.includes('<details class="wiz-opt-details"'), 'Step 5 sections must be collapsible');

  // Last: "Start immediately" keeps the privacy mode the user already has
  fetched = [];
  wiz.syncFromState({ privacy_mode: true, setup_completed: true }, [], null);
  wiz.open(1);
  await wiz.applyAndFinish('open_app', { startImmediately: true });
  const quickCfg = fetched.find(r => r.url === '/api/config' && 'privacy_mode' in (r.body || {}));
  assert.equal(quickCfg.body.privacy_mode, true, 'Start immediately must not switch Privacy Mode off');
});

test('OBS theme conflict prompt makes Save as copy primary and requires confirmation before overwriting', async () => {
  const fs = require('node:fs');
  const path = require('node:path');
  const vm = require('node:vm');
  function makeEl(tag) {
    const listeners = {};
    const attrs = {};
    const cls = new Set();
    const el = {
      tagName: String(tag || 'div').toUpperCase(),
      className: '',
      textContent: '',
      value: '',
      checked: false,
      disabled: false,
      hidden: false,
      open: false,
      dataset: {},
      style: {},
      children: [],
      parentElement: null,
      classList: {
        add: (...a) => a.forEach((c) => cls.add(c)),
        remove: (...a) => a.forEach((c) => cls.delete(c)),
        toggle: (c, f) => (f === undefined ? (cls.has(c) ? (cls.delete(c), false) : (cls.add(c), true)) : (f ? cls.add(c) : cls.delete(c), !!f)),
        contains: (c) => cls.has(c),
      },
      setAttribute: (k, v) => { attrs[k] = String(v); },
      getAttribute: (k) => attrs[k] ?? null,
      append(...nodes) {
        for (const n of nodes) {
          if (n && typeof n === 'object') n.parentElement = el;
          el.children.push(n);
        }
      },
      replaceChildren(...nodes) { el.children = []; el.append(...nodes); },
      addEventListener(ev, fn) { (listeners[ev] ||= []).push(fn); },
      dispatch(ev, payload = {}) {
        for (const fn of listeners[ev] || []) fn({ target: el, stopPropagation() {}, preventDefault() {}, ...payload });
      },
      querySelector() { return null; },
      scrollIntoView() {}, focus() {}, select() {},
    };
    return el;
  }

  let savedPayloads = [];
  const sb = {
    location: { port: '8000', origin: 'http://127.0.0.1:8000' },
    document: { activeElement: null, createElement: makeEl, getElementById: () => null, querySelector: () => null },
    Option: function Option(label, value) { const o = makeEl('option'); o.textContent = label; o.value = value; return o; },
    ResizeObserver: class { observe() {} disconnect() {} },
    requestAnimationFrame: (fn) => fn(),
    localStorage: { getItem: () => null, setItem() {} },
    structuredClone, addEventListener() {}, setTimeout, clearTimeout, setInterval, clearInterval,
    performance: { now: () => Date.now() },
    Math, Number, Object, Array, String, Boolean, JSON, Map, Set,
    fetch: async (url, opts = {}) => {
      if (url === '/api/visual' && opts.method === 'POST') {
        const body = JSON.parse(opts.body);
        savedPayloads.push(body);
        return { ok: true, status: 200, json: async () => ({
          visual: structuredClone(sb.HearShapeVisualPresets.defaults),
          overlay: { mode: 'now', placements: { orb: { x: 0, y: 0 }, track: { x: 0, y: 0 }, brand: { x: 0, y: 0 }, message: { x: 0, y: 0 }, lyrics: { x: 0, y: 0 } }, itemScales: { orb: 1, track: 1, brand: 1, message: 1, lyrics: 1 }, itemBoxes: { orb: { w: 0, h: 0 }, track: { w: 0, h: 0 }, brand: { w: 0, h: 0 }, message: { w: 0, h: 0 }, lyrics: { w: 0, h: 0 } } },
          widget: { variant: 'orb' }, presets: {}, themes: { StreamMain: { mode: 'now' } }, themeVersions: { StreamMain: 2 }, lyrics: {},
        }) };
      }
      return { ok: true, status: 200, json: async () => ({
        visual: structuredClone(sb.HearShapeVisualPresets.defaults),
        overlay: { mode: 'now', placements: { orb: { x: 0, y: 0 }, track: { x: 0, y: 0 }, brand: { x: 0, y: 0 }, message: { x: 0, y: 0 }, lyrics: { x: 0, y: 0 } }, itemScales: { orb: 1, track: 1, brand: 1, message: 1, lyrics: 1 }, itemBoxes: { orb: { w: 0, h: 0 }, track: { w: 0, h: 0 }, brand: { w: 0, h: 0 }, message: { w: 0, h: 0 }, lyrics: { w: 0, h: 0 } } },
        widget: { variant: 'orb' }, presets: {}, themes: { StreamMain: { mode: 'now' } }, themeVersions: { StreamMain: 2 }, lyrics: {},
      }) };
    },
  };
  sb.window = sb;
  for (const file of ['i18n.js', 'visual-presets.js', 'visual-director.js', 'overlay-layout.js', 'visual-effect-lab.js', 'visual-controls.js']) {
    vm.runInNewContext(fs.readFileSync(path.join(REPO_ROOT, 'static', file), 'utf8'), sb);
  }
  const fakeViz = { configure() {}, syncVisualState() {}, setManualStyle() {}, ingestVizFrame() {}, disconnectAudio() {}, setSoloLayer() {}, getTelemetry: () => ({}), reduced: false };
  const ctrl = new sb.HearShapeVisualControls({ visualRoot: makeEl('div'), overlayRoot: makeEl('div') }, fakeViz, () => {}, null);
  await ctrl.ready;

  ctrl.showThemeConflictPrompt({ name: 'StreamMain', localValue: { mode: 'ncs' }, serverTheme: { mode: 'now' }, fromDraft: false });
  assert.equal(ctrl.themeConflictBar.hidden, false);
  const btns1 = ctrl.themeConflictBar.children.filter((c) => c.tagName === 'BUTTON');
  assert.equal(btns1.length, 3);
  assert.ok(btns1[0].textContent.includes('Сохранить как копию'), 'Primary action must be Save as copy');
  assert.ok(btns1[0].className.includes('primary'), 'Save as copy must have primary styling');
  assert.ok(btns1[2].textContent.includes('Перезаписать моей'), 'Overwrite must be last secondary action');
  assert.ok(!btns1[2].className.includes('primary'), 'Overwrite must NOT be primary');

  // First click on Overwrite MUST NOT send force save; it reveals confirm + cancel buttons
  btns1[2].dispatch('click');
  assert.equal(savedPayloads.length, 0, 'First click on Overwrite must require explicit confirmation');
  const btns2 = ctrl.themeConflictBar.children.filter((c) => c.tagName === 'BUTTON');
  const confirmBtn = btns2.find((b) => b.textContent.includes('Подтвердить перезапись'));
  assert.ok(confirmBtn, 'Second step must show explicit Confirm overwrite button');
  await confirmBtn.dispatch('click');
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(savedPayloads.length, 1);
  assert.equal(savedPayloads[0].theme_upsert?.force, true);
});

test('particle layer editor updates numeric value and persists after server replaces config object', async () => {
  const fs = require('node:fs');
  const path = require('node:path');
  const vm = require('node:vm');
  const created = [];
  function makeEl(tag) {
    const listeners = {};
    const cls = new Set();
    const attrs = {};
    const el = {
      tagName: String(tag || 'div').toUpperCase(),
      className: '', textContent: '', value: '', checked: false, hidden: false, disabled: false,
      type: '', min: '', max: '', step: '', placeholder: '', title: '', open: false,
      dataset: {}, style: { setProperty() {}, removeProperty() {} },
      children: [],
      get valueAsNumber() { return Number(el.value); },
      get options() { return el.children; },
      classList: {
        add: (...a) => a.forEach((c) => cls.add(c)),
        remove: (...a) => a.forEach((c) => cls.delete(c)),
        toggle: (c, f) => (f === undefined ? (cls.has(c) ? (cls.delete(c), false) : (cls.add(c), true)) : (f ? cls.add(c) : cls.delete(c), !!f)),
        contains: (c) => cls.has(c),
      },
      setAttribute: (k, v) => { attrs[k] = String(v); },
      getAttribute: (k) => attrs[k] ?? null,
      append(...nodes) { for (const n of nodes) { if (n && typeof n === 'object') n.parentElement = el; el.children.push(n); } },
      replaceChildren(...nodes) { el.children = []; el.append(...nodes); },
      addEventListener(ev, fn) { (listeners[ev] ||= []).push(fn); },
      dispatch(ev, payload = {}) { for (const fn of listeners[ev] || []) fn({ target: el, stopPropagation() {}, preventDefault() {}, ...payload }); },
      querySelector() { return null; }, querySelectorAll() { return []; },
      contains() { return false; },
      scrollIntoView() {}, focus() {}, select() {},
    };
    created.push(el);
    return el;
  }

  let serverVisual = null;
  const sb = {
    location: { port: '8000', origin: 'http://127.0.0.1:8000' },
    document: { activeElement: null, createElement: makeEl, getElementById: () => null, querySelector: () => null },
    Option: function Option(label, value) { const o = makeEl('option'); o.textContent = label; o.value = value; return o; },
    ResizeObserver: class { observe() {} disconnect() {} },
    requestAnimationFrame: (fn) => fn(),
    localStorage: { getItem: () => null, setItem() {} },
    structuredClone, addEventListener() {}, setTimeout, clearTimeout, setInterval, clearInterval,
    performance: { now: () => Date.now() },
    Math, Number, Object, Array, String, Boolean, JSON, Map, Set,
    fetch: async (url, opts = {}) => {
      if (!serverVisual) serverVisual = structuredClone(sb.HearShapeVisualPresets.defaults);
      if (url === '/api/visual' && opts.method === 'POST') {
        const body = JSON.parse(opts.body);
        if (body.visual) serverVisual = structuredClone({ ...serverVisual, ...body.visual });
      }
      // Return a brand-new cloned object every time, matching real server responses
      return {
        ok: true, status: 200,
        json: async () => ({
          visual: structuredClone(serverVisual),
          overlay: { mode: 'now', placements: {}, itemScales: {}, itemBoxes: {} },
          widget: { variant: 'orb', placements: {}, itemScales: {}, itemBoxes: {}, textStyle: {} },
          presets: {}, themes: {}, themeVersions: {}, lyrics: {},
        }),
      };
    },
  };
  sb.window = sb;
  for (const file of ['i18n.js', 'visual-presets.js', 'visual-director.js', 'overlay-layout.js', 'visual-effect-lab.js', 'visual-controls.js']) {
    vm.runInNewContext(fs.readFileSync(path.join(REPO_ROOT, 'static', file), 'utf8'), sb);
  }
  const fakeViz = { configure() {}, syncVisualState() {}, setManualStyle() {}, ingestVizFrame() {}, disconnectAudio() {}, setSoloLayer() {}, getTelemetry: () => ({}), start() {}, stop() {}, reduced: false };
  const ctrl = new sb.HearShapeVisualControls({ visualRoot: makeEl('div'), overlayRoot: makeEl('div') }, fakeViz, () => {}, null);
  await ctrl.ready;

  const lab = ctrl.effectLab;
  const brBinding = lab && lab.layerControls && lab.layerControls.get('brightness');
  assert.ok(brBinding, 'Particle lab brightness binding must exist');
  const { range, num } = brBinding;

  // First drag -> triggers server save that replaces ctrl.config with a fresh clone
  sb.document.activeElement = range;
  range.value = '1.8';
  range.dispatch('input');
  assert.equal(num.value, '180');
  assert.equal(ctrl.config.visual.effectLayers.sparks.brightness, 1.8);
  await ctrl.save();

  // Server replaced ctrl.config.visual.effectLayers.sparks with a brand-new object reference.
  // Second drag MUST mutate the LIVE object and keep both range and num synchronized!
  range.value = '0.65';
  range.dispatch('input');
  assert.equal(num.value, '65', 'Numeric readout must update on subsequent drags after server save');
  assert.equal(ctrl.config.visual.effectLayers.sparks.brightness, 0.65, 'Live config must reflect second drag');
  await ctrl.save();
  assert.equal(ctrl.config.visual.effectLayers.sparks.brightness, 0.65);
  assert.equal(num.value, '65', 'Numeric readout must not snap back after server save');
});

test('studio text formatting, zoom, widget studio, jump-to-settings, and disablePanelPreview work cleanly', async () => {
  const fs = require('node:fs');
  const path = require('node:path');
  const vm = require('node:vm');
  let vizStopped = 0;
  let vizStarted = 0;
  const noticeEl = { hidden: true };
  function makeEl(tag) {
    const listeners = {};
    const cls = new Set();
    const attrs = {};
    const el = {
      tagName: String(tag || 'div').toUpperCase(),
      className: '', textContent: '', value: '', checked: false, hidden: false, disabled: false,
      type: '', min: '', max: '', step: '', placeholder: '', title: '', open: false, src: '',
      dataset: {}, style: { setProperty() {}, removeProperty() {} },
      children: [],
      get valueAsNumber() { return Number(el.value); },
      get options() { return el.children; },
      contentWindow: { postMessage() {} },
      classList: {
        add: (...a) => a.forEach((c) => cls.add(c)),
        remove: (...a) => a.forEach((c) => cls.delete(c)),
        toggle: (c, f) => (f === undefined ? (cls.has(c) ? (cls.delete(c), false) : (cls.add(c), true)) : (f ? cls.add(c) : cls.delete(c), !!f)),
        contains: (c) => cls.has(c),
      },
      setAttribute: (k, v) => { attrs[k] = String(v); },
      getAttribute: (k) => attrs[k] ?? null,
      append(...nodes) { for (const n of nodes) { if (n && typeof n === 'object') n.parentElement = el; el.children.push(n); } },
      replaceChildren(...nodes) { el.children = []; el.append(...nodes); },
      addEventListener(ev, fn) { (listeners[ev] ||= []).push(fn); },
      dispatch(ev, payload = {}) { for (const fn of listeners[ev] || []) fn({ target: el, stopPropagation() {}, preventDefault() {}, ...payload }); },
      querySelector() { return null; }, querySelectorAll() { return []; },
      contains() { return false; },
      scrollIntoView() {}, focus() {}, select() {},
      getBoundingClientRect: () => ({ width: 800, height: 450 }),
    };
    return el;
  }
  const sb = {
    location: { port: '8000', origin: 'http://127.0.0.1:8000' },
    document: {
      activeElement: null,
      createElement: makeEl,
      getElementById: (id) => (id === 'orbPreviewPausedNotice' ? noticeEl : null),
      querySelector: () => null,
    },
    Option: function Option(label, value) { const o = makeEl('option'); o.textContent = label; o.value = value; return o; },
    ResizeObserver: class { observe() {} disconnect() {} },
    requestAnimationFrame: (fn) => fn(),
    localStorage: { getItem: () => null, setItem() {} },
    structuredClone, addEventListener() {}, setTimeout, clearTimeout, setInterval, clearInterval,
    performance: { now: () => Date.now() },
    Math, Number, Object, Array, String, Boolean, JSON, Map, Set,
    fetch: async () => ({
      ok: true, status: 200,
      json: async () => ({
        visual: structuredClone(sb.HearShapeVisualPresets.defaults),
        overlay: {
          mode: 'now', width: 1920, height: 1080,
          placements: { orb: { x: 0, y: 0 }, track: { x: 0, y: 0 }, brand: { x: 0, y: 0 }, message: { x: 0, y: 0 }, lyrics: { x: 0, y: 0 } },
          itemScales: { orb: 1, track: 1, brand: 1, message: 1, lyrics: 1 },
          itemBoxes: { orb: { w: 0, h: 0 }, track: { w: 0, h: 0 }, brand: { w: 0, h: 0 }, message: { w: 0, h: 0 }, lyrics: { w: 0, h: 0 } },
          textScale: 1, titleScale: 1, artistScale: 1,
        },
        widget: {
          variant: 'orb', width: 420, height: 420,
          placements: { orb: { x: 0, y: 0 }, track: { x: 0, y: 0 }, brand: { x: 0, y: 0 }, message: { x: 0, y: 0 }, lyrics: { x: 0, y: 0 } },
          itemScales: { orb: 1, track: 1, brand: 1, message: 1, lyrics: 1 },
          itemBoxes: { orb: { w: 0, h: 0 }, track: { w: 0, h: 0 }, brand: { w: 0, h: 0 }, message: { w: 0, h: 0 }, lyrics: { w: 0, h: 0 } },
          textStyle: {},
        },
        presets: {}, themes: {}, themeVersions: {}, lyrics: {},
      }),
    }),
  };
  sb.window = sb;
  for (const file of ['i18n.js', 'visual-presets.js', 'visual-director.js', 'overlay-layout.js', 'visual-effect-lab.js', 'visual-controls.js']) {
    vm.runInNewContext(fs.readFileSync(path.join(REPO_ROOT, 'static', file), 'utf8'), sb);
  }
  const fakeViz = {
    running: true,
    configure() {}, syncVisualState() {}, setManualStyle() {}, ingestVizFrame() {},
    disconnectAudio() {}, setSoloLayer() {}, getTelemetry: () => ({}),
    start() { this.running = true; vizStarted++; }, stop() { this.running = false; vizStopped++; }, reduced: false,
  };
  const ctrl = new sb.HearShapeVisualControls({ visualRoot: makeEl('div'), overlayRoot: makeEl('div') }, fakeViz, () => {}, null);
  await ctrl.ready;

  const findStudioText = (root, key) => {
    for (const c of root?.children || []) {
      if (c?.dataset?.studioText === key) return c;
      const hit = findStudioText(c, key);
      if (hit) return hit;
    }
    return null;
  };

  // OBS Studio zoom presets & step
  ctrl.setPreviewZoom('75');
  assert.equal(ctrl.previewZoom, '75');
  ctrl.stepPreviewZoom(1);
  assert.equal(ctrl.previewZoom, '100');
  ctrl.setPreviewZoom('fit');
  assert.equal(ctrl.previewZoom, 'fit');

  // OBS Studio inline text formatting mounts for text items & updates overlay config
  ctrl.togglePreview(ctrl.previewButton, true);
  ctrl.studioState.primaryId = 'track';
  ctrl.renderStudioControls();
  const obsTextScale = findStudioText(ctrl.studioRightRail, 'textScale');
  assert.ok(obsTextScale, 'OBS Studio must render inline text formatting for track');
  obsTextScale.value = '260';
  obsTextScale.dispatch('change');
  assert.equal(ctrl.getOverlayModel().textScale, 2.6);
  assert.equal(ctrl.obsDraftDirty, true);

  // Widget Layout Studio opens, renders inline text formatting into widget.textStyle
  ctrl.config.widget.variant = 'track';
  ctrl.toggleWidgetStudio();
  assert.equal(ctrl.widgetStudioOpen, true);
  ctrl.widgetStudioState.primaryId = 'track';
  ctrl.renderWidgetStudioControls();
  const widgetTitleScale = findStudioText(ctrl.widgetRightRail, 'titleScale');
  assert.ok(widgetTitleScale, 'Widget Studio must render inline text formatting');
  widgetTitleScale.value = '310';
  widgetTitleScale.dispatch('change');
  assert.equal(ctrl.config.widget.textStyle.titleScale, 3.1);

  // Jump to advanced settings opens target drawer cleanly
  ctrl.jumpToObjectSettings('obs', 'lyrics');
  const lyricsField = ctrl.fieldMap.get('overlay.lyricsOffset');
  let p = lyricsField?.row?.parentElement;
  while (p && p.tagName !== 'DETAILS') p = p.parentElement;
  assert.ok(p && p.open, 'Jump button must open the target settings drawer');

  // disablePanelPreview stops visualizer, closes panel previews, and reveals paused banner
  ctrl.config.visual.disablePanelPreview = true;
  ctrl.syncPanelPreviewState();
  assert.ok(vizStopped >= 1);
  assert.equal(ctrl.widgetStudioOpen, false);
  assert.equal(noticeEl.hidden, false);

  ctrl.config.visual.disablePanelPreview = false;
  ctrl.syncPanelPreviewState();
  assert.ok(vizStarted >= 1);
  assert.equal(noticeEl.hidden, true);
});

test('primary sphere style, widget opacity, bgOpacity auto-lift, HIDE toggle, and anti-jump OverlayTitles', async () => {
  const fs = require('node:fs');
  const path = require('node:path');
  const vm = require('node:vm');
  function makeEl(tag) {
    const listeners = {};
    const cls = new Set();
    const attrs = {};
    const el = {
      tagName: String(tag || 'div').toUpperCase(),
      className: '', textContent: '', innerHTML: '', value: '', checked: false, hidden: false, disabled: false,
      type: '', min: '', max: '', step: '', placeholder: '', title: '', open: false, src: '',
      dataset: {}, style: { setProperty() {}, removeProperty() {} },
      children: [],
      get valueAsNumber() { return Number(el.value); },
      get options() { return el.children; },
      contentWindow: { postMessage() {} },
      classList: {
        add: (...a) => a.forEach((c) => cls.add(c)),
        remove: (...a) => a.forEach((c) => cls.delete(c)),
        toggle: (c, f) => (f === undefined ? (cls.has(c) ? (cls.delete(c), false) : (cls.add(c), true)) : (f ? cls.add(c) : cls.delete(c), !!f)),
        contains: (c) => cls.has(c),
      },
      setAttribute: (k, v) => { attrs[k] = String(v); },
      getAttribute: (k) => attrs[k] ?? null,
      append(...nodes) { for (const n of nodes) { if (n && typeof n === 'object') n.parentElement = el; el.children.push(n); } },
      replaceChildren(...nodes) { el.children = []; el.append(...nodes); },
      remove() { if (el.parentElement) el.parentElement.children = el.parentElement.children.filter(c => c !== el); },
      addEventListener(ev, fn) { (listeners[ev] ||= []).push(fn); },
      dispatch(ev, payload = {}) { for (const fn of listeners[ev] || []) fn({ target: el, stopPropagation() {}, preventDefault() {}, ...payload }); },
      querySelector(sel) {
        const clsName = sel.startsWith('.') ? sel.slice(1).split(':')[0] : '';
        for (const c of el.children) {
          if (clsName && c.className?.split(/\s+/).includes(clsName)) {
            if (sel.includes(':not(.leaving)') && c.classList?.contains('leaving')) continue;
            return c;
          }
          const hit = c.querySelector?.(sel);
          if (hit) return hit;
        }
        return null;
      },
      querySelectorAll() { return []; },
      contains() { return false; },
      scrollIntoView() {}, focus() {}, select() {},
      getBoundingClientRect: () => ({ width: 800, height: 450 }),
    };
    return el;
  }
  const hideBtn = makeEl('button');
  const sb = {
    location: { port: '8000', origin: 'http://127.0.0.1:8000' },
    document: {
      activeElement: null,
      documentElement: { dataset: { uiMode: 'standard' } },
      body: { dataset: {}, style: { setProperty() {} } },
      createElement: makeEl,
      getElementById: (id) => (id === 'orbPreviewHideBtn' ? hideBtn : null),
      querySelector: () => null,
    },
    Option: function Option(label, value) { const o = makeEl('option'); o.textContent = label; o.value = value; return o; },
    ResizeObserver: class { observe() {} disconnect() {} },
    requestAnimationFrame: (fn) => fn(),
    localStorage: { getItem: () => null, setItem() {} },
    structuredClone, addEventListener() {}, setTimeout, clearTimeout, setInterval, clearInterval,
    performance: { now: () => Date.now() },
    Math, Number, Object, Array, String, Boolean, JSON, Map, Set,
    fetch: async () => ({
      ok: true, status: 200,
      json: async () => ({
        visual: { ...structuredClone(sb.HearShapeVisualPresets.defaults), style: 'liquid', disablePanelPreview: false },
        overlay: { enabled: true, mode: 'now', fps: 60, profile: 'inherit' },
        widget: { variant: 'track', background: 'transparent', bgOpacity: 0.0, opacity: 1.0, fps: 0, profile: 'inherit' },
        presets: {}, themes: {}, themeVersions: {}, lyrics: {},
      }),
    }),
  };
  sb.window = sb;
  for (const file of ['i18n.js', 'visual-presets.js', 'visual-director.js', 'overlay-layout.js', 'overlay-titles.js', 'visual-effect-lab.js', 'visual-controls.js']) {
    vm.runInNewContext(fs.readFileSync(path.join(REPO_ROOT, 'static', file), 'utf8'), sb);
  }

  const fakeViz = {
    configure() {}, start() {}, stop() {}, running: true,
    syncVisualState() {}, setManualStyle() {}, ingestVizFrame() {}, disconnectAudio() {}, setSoloLayer() {},
    getTelemetry() { return { effectiveFps: 60 }; },
  };
  let syncedStyle = '';
  const ctrl = new sb.HearShapeVisualControls(
    { visualRoot: makeEl('div'), overlayRoot: makeEl('div') },
    fakeViz,
    (s) => { syncedStyle = s; },
    null,
  );
  await ctrl.ready;

  // Primary visual.style exists in Sphere settings even in split mode & syncs onStyle
  const styleField = ctrl.fieldMap.get('visual.style');
  assert.ok(styleField, 'visual.style must be present in Sphere settings');
  styleField.control.value = 'obsidian';
  styleField.control.dispatch('change');
  assert.equal(syncedStyle, 'obsidian');

  // Widget opacity field exists and switching background to glass auto-lifts 0.0 bgOpacity to 0.72
  assert.ok(ctrl.fieldMap.get('widget.opacity'), 'widget.opacity slider must exist');
  const bgField = ctrl.fieldMap.get('widget.background');
  bgField.control.value = 'glass';
  bgField.control.dispatch('change');
  assert.ok(ctrl.config.widget.bgOpacity >= 0.7, 'bgOpacity must auto-lift when enabling glass background');

  // HIDE/SHOW button syncs aria-pressed and text
  ctrl.config.visual.disablePanelPreview = true;
  ctrl.syncPanelPreviewState();
  assert.equal(hideBtn.getAttribute('aria-pressed'), 'true');
  assert.match(hideBtn.innerHTML, /data-i18n="orb.preview.show">Показать</);
  ctrl.config.visual.disablePanelPreview = false;
  ctrl.syncPanelPreviewState();
  assert.equal(hideBtn.getAttribute('aria-pressed'), 'false');
  assert.match(hideBtn.innerHTML, /data-i18n="orb.preview.hide">Скрыть</);

  // OverlayTitles: mid-song effects/genre change does NOT recreate card or trigger .entering animation!
  const slot = makeEl('div');
  slot.querySelectorAll = () => slot.children;
  const titles = new sb.HearShapeOverlayTitles(slot);
  const baseTrack = { title: 'KILLA', artist: 'YOASOBI', version: 'Original', genre: 'J-Pop', effects: ['Slowed'] };
  const baseOv = { showTitle: true, showArtist: true, showGenre: true, showEffects: true, textAnimation: 'rise' };
  titles.show(baseTrack, baseOv);
  const firstCard = slot.children[0];
  assert.ok(firstCard);
  titles.show({ ...baseTrack, effects: ['Slowed', 'Reverb'], genre: 'Electronic' }, baseOv);
  assert.equal(slot.children[0], firstCard, 'Mid-song effects/genre update must mutate card in-place without recreating it');
  assert.equal(slot.children.length, 1);

  // Standard vs Pro rebalancing checks:
  // 1) impulseStrength, overlay.mode, overlay.showLogo, overlay.showLyrics are NOT Pro-only
  assert.notEqual(ctrl.fieldMap.get('visual.impulseStrength')?.row?.getAttribute('data-pro-only'), '1');
  assert.notEqual(ctrl.fieldMap.get('overlay.mode')?.row?.getAttribute('data-pro-only'), '1');
  assert.notEqual(ctrl.fieldMap.get('overlay.showLogo')?.row?.getAttribute('data-pro-only'), '1');
  assert.notEqual(ctrl.fieldMap.get('overlay.showLyrics')?.row?.getAttribute('data-pro-only'), '1');

  // 2) Jumping to a Pro-only field reveals it locally WITHOUT calling hearshapeSetUiMode('pro')!
  let globalModeChanged = false;
  sb.hearshapeSetUiMode = () => { globalModeChanged = true; };
  ctrl.jumpToObjectSettings('obs', 'orb');
  const proRow = ctrl.fieldMap.get('overlay.renderScale')?.row;
  assert.equal(proRow?.getAttribute('data-pro-only'), '1');
  ctrl.revealLocalProTarget(proRow);
  assert.equal(proRow?.getAttribute('data-pro-revealed'), '1');
  assert.equal(globalModeChanged, false, 'Revealing a local section must NEVER switch global ui_mode to Pro');

  // 3) Widget size preset buttons preserve widget.variant ('orb' stays 'orb')
  ctrl.config.widget.variant = 'orb';
  const findBtn = (root, text) => {
    for (const c of root?.children || []) {
      if (c?.tagName === 'BUTTON' && c.textContent?.includes(text)) return c;
      const hit = findBtn(c, text);
      if (hit) return hit;
    }
    return null;
  };
  const wideBtn = findBtn(ctrl.overlayRoot, 'Широкий');
  assert.ok(wideBtn, 'Wide widget size preset button must exist');
  wideBtn.dispatch('click');
  assert.equal(ctrl.config.widget.width, 520);
  assert.equal(ctrl.config.widget.variant, 'orb', 'Resizing widget must preserve selected variant');
});





test('the kick spring settles at the lowest FPS limit', () => {
  const audio = new HearShapeVisualAudio();
  audio.sample(1000);
  audio.kickVel = 6.8;
  for (let frame = 1; frame <= 30; frame++) audio.sample(1000 + frame * (1000 / 15));
  assert.ok(Math.abs(audio.kickPos) < 0.01, `still at ${audio.kickPos}`);
});

test('layout editor aligns by real element boxes and snaps moving boxes to the canvas centre and to other elements', () => {
  const fs = require('node:fs');
  const path = require('node:path');
  const vm = require('node:vm');
  const sb = {
    parent: null,
    location: { origin: 'http://127.0.0.1:8000' },
    innerWidth: 1920,
    innerHeight: 1080,
    document: {
      createElement: () => ({ className: '', title: '', dataset: {}, addEventListener() {}, setAttribute() {}, append() {} }),
      getElementById: () => null,
      querySelector: () => null,
      addEventListener() {},
      body: { dataset: {}, style: { setProperty() {} }, classList: { toggle() {} } },
    },
    addEventListener() {},
    Math, Number, Object, Array, String, Boolean, JSON, parseFloat, parseInt, isFinite,
  };
  sb.window = sb;
  sb.parent = sb;
  vm.runInNewContext(fs.readFileSync(path.join(REPO_ROOT, 'static', 'overlay-layout.js'), 'utf8'), sb);
  // Element boxes as the overlay draws them, in frame pixels.
  const boxes = { orb: [100, 600, 316, 816], track: [400, 700, 620, 760], brand: [0, 0, 0, 0], message: [0, 0, 0, 0], lyrics: [0, 0, 0, 0] };
  const nodes = Object.keys(boxes).map((item) => ({
    dataset: { item }, hidden: !['orb', 'track'].includes(item), textContent: '', tabIndex: 0,
    style: { setProperty() {}, getPropertyValue: () => '', removeProperty() {} },
    classList: { toggle() {} }, setAttribute() {}, removeAttribute() {}, toggleAttribute() {},
    querySelector: () => null, append() {}, appendChild() {}, addEventListener() {},
    getBoundingClientRect: () => { const [l, t, r, b] = boxes[item]; return { left: l, top: t, right: r, bottom: b, width: r - l, height: b - t }; },
  }));
  const stage = { dataset: {}, style: { setProperty() {} }, querySelectorAll: () => nodes };
  const saved = [];
  const layout = new sb.HearShapeOverlayLayout(stage, true, { onPatch: (patch) => saved.push(patch) });
  layout.apply({ mode: 'now', anchor: 'center', x: 50, y: 50, placements: { orb: { x: 0, y: 0 }, track: { x: 5, y: 0 } }, itemScales: {}, itemBoxes: {}, showOrb: true }, false);

  // One element centres on the canvas by its own box, not by its stored offset.
  layout.selectItem('orb');
  layout.alignSelection('center-x');
  const orbX = saved[saved.length - 1].placements.orb.x;
  assert.equal(orbX, Number(((960 - 208) / 1920 * 100).toFixed(2)));

  // Several elements align to the box around them: right edges meet at 620.
  layout.selectItem('orb');
  layout.selectItem('track', { multi: true });
  layout.alignSelection('right');
  const last = saved[saved.length - 1].placements;
  assert.equal(last.orb.x, Number((orbX + (620 - 316) / 1920 * 100).toFixed(2)));
  assert.equal(last.track.x, 5);

  // A dragged box 4px off the canvas centre snaps onto it; another element's left edge is a target too.
  const targets = layout._snapTargets(['track']);
  const centre = layout._snapAxis(854, 1074, targets.xs, 6);
  assert.equal(centre.d, -4);
  assert.equal(centre.t.center, true);
  const toOrb = layout._snapAxis(103, 323, targets.xs, 6);
  assert.equal(toOrb.d, -3);
  assert.equal(toOrb.t.item, 'orb');
  assert.equal(layout._snapAxis(500, 520, targets.xs, 6), null);
});
