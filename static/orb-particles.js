(() => {
  'use strict';

  const { clamp, rgba, tau } = window.HearShapeVisualPresets;
  const ids = [
    'stardust', 'fireflies', 'sparks', 'orbit', 'rain', 'snow', 'petals', 'bokeh',
    'comets', 'dust', 'burst', 'trails', 'gravity', 'magnetic', 'vortex', 'morph',
  ];
  const idsByMode = Object.fromEntries(ids.map((id, i) => [id, i]));
  // Balanced per-mode base counts (prevents GPU & visual overload when multiple layers combine)
  const names = ids.map((id, i) => [id, [240, 82, 130, 150, 175, 180, 135, 74, 72, 260, 115, 130, 220, 230, 230, 320][i]]);

  // Dedicated uniform [0, 1]^4 per-particle attribute buffer (x=angle/phase, y=inertia, z=mass/spread, w=size/lifeOffset).
  // Never reuse signed 3D sphere coords [-1, 1] which caused negative mass/inertia and NaN in pow()/sqrt()!
  function uniformSeeds(count, seed = 42137) {
    const values = new Float32Array(count * 4);
    let s = (Math.imul(Number(seed) || 42137, 2654435761) ^ 19482731) >>> 0;
    const rand = () => {
      s = (Math.imul(s, 1664525) + 1013904223) >>> 0;
      return (s + 0.5) / 4294967296;
    };
    for (let i = 0; i < count; i++) {
      // Golden-ratio stratified primary phase + independent uniform physics traits
      values[i * 4] = ((i * .61803398875) + rand() * .03) % 1;
      values[i * 4 + 1] = rand();
      values[i * 4 + 2] = rand();
      values[i * 4 + 3] = rand();
    }
    return values;
  }

  const SHAPE_IDS = { dot: 0, spark: 1, ring: 2, diamond: 3, streak: 4 };
  const DIR_IDS = { outward: 0, orbit: 1, up: 2, inward: 3, radial: 4 };

  function hexToRgb01(hex) {
    if (typeof hex !== 'string' || !/^#[0-9a-fA-F]{6}$/.test(hex)) return null;
    return [
      parseInt(hex.slice(1, 3), 16) / 255,
      parseInt(hex.slice(3, 5), 16) / 255,
      parseInt(hex.slice(5, 7), 16) / 255,
    ];
  }

  function fields(state) {
    if (state.particleOverloadMode === 'off') return [];
    const solo = state.soloLayer || '';
    if (solo === 'waves') return [];
    const elayers = state.effectLayers || {};
    const lsigs = state.layerSignals || {};
    if (solo && Object.hasOwn(idsByMode, solo)) {
      const cfg = elayers[solo] || {};
      const drv = lsigs[solo] ?? .65;
      return [[solo, clamp((.35 + drv * .75) * (cfg.opacity ?? .9), .15, 1.35)]];
    }
    const active = new Map();
    const allowDegrade = state.particleOverloadMode !== 'static';
    const layerAllowed = id => {
      const cfg = elayers[id];
      if (!cfg) return true;
      if (cfg.enabled === false) return false;
      if (allowDegrade && state.degraded && (cfg.degradeOrder ?? 2) <= 2) return false;
      return true;
    };
    const add = (id, strength) => {
      if ((state.reduced || state.canFlash === false) && (id === 'sparks' || id === 'burst')) return;
      if (!layerAllowed(id)) return;
      const cfg = elayers[id];
      const mod = cfg ? clamp((.35 + (lsigs[id] ?? .5) * .85) * (cfg.opacity ?? .9) * (cfg.brightness ?? 1), .05, 1.6) : 1;
      const s = strength * mod;
      if (s > .02 && Object.hasOwn(idsByMode, id)) active.set(id, Math.max(active.get(id) || 0, s));
    };
    const a = state.event || [99, 99, 0, 0], fx = state.audioFX || [0, 0, 0, 0];
    const instrument = state.instrument || [0, 0, 0];
    add(state.particle, .64);
    if (state.effects?.particles) add('stardust', .54);
    if (state.effects?.dust) add('dust', .48);
    if (state.effects?.orbit) add('orbit', .56);
    if (state.effects?.trails) add('trails', .48);
    if (state.particle !== 'off' && state.effects?.instrumentWaves !== false) {
      if (fx[3] > .16) add('rain', fx[3] * .62);
      if (instrument[0] > .18) add('fireflies', instrument[0] * .52);
      if (instrument[1] > .16) add('magnetic', instrument[1] * .50);
      if (instrument[2] > .16) add('vortex', instrument[2] * .50);
    }
    // Subtle rhythmic micro-shimmer on hi-hats (obeys hatShimmer toggle)
    if (Math.max(a[2], a[3]) > .22 && state.particle !== 'off' && state.effects?.hatShimmer !== false) {
      add('stardust', Math.max(a[2], a[3]) * .46);
    }
    if (!state.reduced && state.canFlash !== false) {
      // Only trigger sparks/burst when explicitly enabled (never auto-firework on every snare!)
      if ((state.effects?.sparks || elayers.sparks?.enabled) && (a[0] < .62 || (lsigs.sparks || 0) > .15)) add('sparks', .56);
      if ((state.particle === 'burst' || elayers.burst?.enabled || (state.effects?.impulses !== false && state.effects?.waves)) && (a[1] < .75 || (lsigs.burst || 0) > .15)) {
        add('burst', (state.particle === 'burst' || elayers.burst?.enabled) ? .56 : .34);
      }
    }
    // Sort by explicit layer priority + intensity and cap concurrent layers
    return [...active]
      .sort((x, y) => ((elayers[y[0]]?.priority ?? 3) - (elayers[x[0]]?.priority ?? 3)) || (y[1] - x[1]))
      .slice(0, state.detail > .75 ? 5 : 3);
  }

  // Strictly positive [0, 1]^4 aSeed -> guaranteed finite physics for every particle!
  const vertexCore = `
    precision highp float;
    attribute vec4 aSeed;
    uniform sampler2D uSpectrum;
    uniform vec4 uMotion, uPalette, uEvent, uReaction;
    uniform vec4 uLayerStyle, uLayerMove, uLayerJitter;
    uniform vec2 uAspect;
    varying vec4 vShade;
    varying vec2 vUV;
    varying float vTurn;
    varying float vHeat;
    const float TAU = 6.2831853;
    mat2 rot(float a){ float s = sin(a), c = cos(a); return mat2(c, s, -s, c); }

    vec2 morphShape(float idx, float angle, float spread, vec2 axis, float t) {
      if (idx < .5) {
        return axis * (.56 + .54 * spread);
      } else if (idx < 1.5) {
        return axis * (.50 + .58 * pow(abs(cos(angle * 2.5)), .85)) * (.72 + .28 * spread);
      } else if (idx < 2.5) {
        float s = angle + t * .3;
        return vec2(sin(s) * 1.08, sin(s * 2.) * .56) * (.74 + .28 * spread);
      } else if (idx < 3.5) {
        float arm = floor(aSeed.y * 3.) * 2.0944;
        float r = .24 + spread * .92;
        float a = r * 5.0 + arm;
        return vec2(cos(a), sin(a)) * r;
      }
      float ring = .70 + .30 * step(.5, aSeed.y) + .11 * sin(angle * 6. + t);
      return axis * ring;
    }

    void main(){
      float speedJit = 1. + (aSeed.y - .5) * uLayerStyle.w * 1.4;
      float t = uMotion.x * max(.25, speedJit) / max(.2, uLayerMove.w);
      float group = uPalette.x;
      // Guaranteed positive per-particle physical properties
      float inertia = .52 + aSeed.y * .78;
      float mass = .48 + aSeed.z * .96;
      float band = texture2D(uSpectrum, vec2(fract(aSeed.x * 13.7 + aSeed.z * .3), .5)).r;
      float life = fract(t * (.18 + .22 / inertia) + aSeed.x * 7.1 + aSeed.w * 3.3);
      float angle = aSeed.x * TAU + (aSeed.w - .5) * uLayerJitter.x * 2.1;
      float spread = pow(max(.0001, aSeed.z), .62) * max(.15, uLayerJitter.z);
      vec2 axis = vec2(cos(angle), sin(angle));
      vec2 p = axis * (.54 + .72 * spread);
      float size = (.010 + .009 * aSeed.w) * (1. + .18 * band);
      float alpha = (.26 + .44 * aSeed.y) * (.82 + .30 * band);
      float turn = angle;
      float depth = sin(aSeed.z * TAU + t * (.22 / inertia));
      float heat = .28 + .35 * band;

      if (group < .5) {
        // 0: Stardust — delicate shimmering cosmic dust
        p = rot(t * .09 / mass) * p * (.86 + .16 * sin(t * .46 + angle * 4.) + .07 * band);
        float twinkle = pow(.5 + .5 * sin(t * (2.6 + aSeed.y * 3.8) + aSeed.x * 37.), 3.);
        size *= .48 + .36 * uEvent.z + .38 * twinkle;
        alpha *= .48 + .58 * twinkle;
        heat = .42 + .40 * twinkle;
      } else if (group < 1.5) {
        // 1: Fireflies — slow organic wandering with soft lantern glow
        vec2 wander = vec2(sin(t * .68 / inertia + aSeed.x * 19.), cos(t * .57 / mass + aSeed.z * 23.)) * .26;
        p = rot(t * .16 / inertia) * p + wander;
        float lantern = pow(.5 + .5 * sin(t * (1.5 + aSeed.y * 2.0) + angle * 3.), 2.4);
        alpha *= .22 + .78 * lantern;
        size *= 1.18 + .42 * lantern;
        heat = .50 + .45 * lantern;
      } else if (group < 2.5) {
        // 2: Sparks — tasteful asymmetric kinetic embers (NOT an overpowering firework)
        float delay = aSeed.w * .14;
        float span = .34 + .38 * aSeed.y;
        float localAge = max(0., uEvent.x - delay);
        life = clamp(localAge / span, 0., 1.);
        float jitterAng = angle + (aSeed.w - .5) * .65 + sin(aSeed.z * 29.) * .35;
        vec2 dir = vec2(cos(jitterAng), sin(jitterAng));
        float v0 = (.48 + .62 * aSeed.z) / sqrt(mass);
        // Gentle curved drift + light gravity
        vec2 drift = vec2(-dir.y, dir.x) * sin(life * 4. + aSeed.x * 12.) * .08;
        vec2 vel = dir * v0 + vec2(0., -.45 * life);
        p = dir * (.64 + pow(life, .72) * v0) + drift + vec2(0., -.24 * life * life);
        turn = atan(vel.y, vel.x);
        float appear = smoothstep(0., .08, life) * pow(1. - life, 1.85);
        alpha *= appear * (uEvent.x < delay ? 0. : .72);
        size *= .48 + .42 * (1. - life);
        heat = .85 - life * .65;
      } else if (group < 3.5) {
        // 3: Orbiting Particles — tilted 3D planetary rings
        angle += t * (.60 + .38 * aSeed.z) / sqrt(mass);
        float rOrb = (.68 + .62 * spread) * (1. + .09 * uReaction.z + .07 * band);
        p = vec2(cos(angle), sin(angle) * (.36 + .40 * aSeed.y)) * rOrb;
        p = rot(.22 + uReaction.x * .34) * p;
        turn = angle + 1.5708;
      } else if (group < 4.5) {
        // 4: Rain — centered diagonal glossy raindrops slanted by stereo pan
        life = fract(t * (.68 + .28 * uReaction.w) * (.75 + .45 * inertia) + aSeed.z * 4.1);
        float slant = .32 + uReaction.x * .44;
        p = vec2((aSeed.x - .5) * 2.85 + (life - .5) * slant, 1.48 - life * 2.96);
        turn = atan(-2.96, slant);
        size *= .78;
        alpha *= .78 * sin(life * 3.14159);
      } else if (group < 5.5) {
        // 5: Snow — centered 6-pointed crystalline snowflakes
        life = fract(t * .20 / mass + aSeed.z * 5.2);
        float sway = sin(t * .82 + angle * 3. + life * 4.) * .22 + uReaction.x * .20;
        p = vec2((aSeed.x - .5) * 2.85 + sway, 1.48 - life * 2.96);
        turn = t * (.38 + aSeed.y * .65) + angle;
        size *= .82 + .28 * depth;
        alpha *= .72 * smoothstep(0., .12, life) * smoothstep(1., .86, life);
      } else if (group < 6.5) {
        // 6: Petals — curved tumbling blossom petals drifting on melody
        float drift = t * .24 / inertia + sin(t * .75 + angle) * .24;
        p = rot(drift) * p * (.86 + .24 * uReaction.y + .09 * band);
        p.y -= sin(t * .45 + aSeed.z * 6.) * .14;
        turn = t * (.95 + aSeed.y * .85) + angle;
        size *= 1.24;
        alpha *= .76;
      } else if (group < 7.5) {
        // 7: Bokeh — soft photographic lens discs
        p = rot(t * .07 / mass) * p * (1.0 + .12 * depth);
        size *= 2.6 + 3.6 * spread;
        alpha *= .20 + .08 * band;
        heat = .18;
      } else if (group < 8.5) {
        // 8: Comets — glowing heads with tapering tails
        life = fract(t * (.26 / inertia) + aSeed.y);
        vec2 path = vec2((life - .5) * 3.4, sin(angle * 2. + life * 2.2) * .74);
        p = rot(angle) * path;
        turn = angle;
        alpha *= sin(life * 3.14159) * .80;
        size *= 1.42;
        heat = .85;
      } else if (group < 9.5) {
        // 9: Nebula Dust — soft drifting dust clouds
        p = rot(t * .15 / mass) * vec2(cos(angle), sin(angle) * .72) * spread * 1.44;
        size *= 1.15 + .40 * depth;
        alpha *= .36;
        heat = .16;
      } else if (group < 10.5) {
        // 10: Energy Burst — refined, staggered organic energy motes (subtle & non-firework!)
        float delay = aSeed.w * .16;
        float span = .42 + .40 * aSeed.y;
        float localAge = max(0., uEvent.y - delay);
        life = clamp(localAge / span, 0., 1.);
        float swirlA = angle + life * (.45 - .90 * aSeed.w);
        vec2 dir = vec2(cos(swirlA), sin(swirlA));
        float rBurst = .58 + pow(life, .68) * (.52 + .54 * aSeed.z) / sqrt(mass);
        p = dir * rBurst;
        turn = swirlA;
        float env = smoothstep(0., .10, life) * pow(1. - life, 1.9);
        alpha *= env * (uEvent.y < delay ? 0. : .62);
        size *= .54 + .38 * (1. - life);
        heat = .62 - life * .45;
      } else if (group < 11.5) {
        // 11: Musical Trails — sweeping curved luminous ribbons
        angle += t * (.54 / sqrt(inertia)) + spread * 4.0;
        float rTrail = .58 + spread * .68 + .12 * band;
        p = vec2(cos(angle), sin(angle)) * rTrail;
        turn = angle + 1.5708;
        alpha *= .58;
        size *= 1.05;
      } else if (group < 12.5) {
        // 12: Gravity Field — accelerating spiral infall
        float infall = fract(life + aSeed.z * .5);
        float radius = mix(1.38, .38, pow(infall, 1.25)) - .14 * uReaction.z;
        float spin = angle + (1.7 / max(.28, radius)) * (.32 + t * .26 / mass);
        p = vec2(cos(spin), sin(spin)) * radius;
        turn = spin + 1.25;
        alpha *= smoothstep(0., .15, infall) * smoothstep(1., .82, infall);
      } else if (group < 13.5) {
        // 13: Magnetic Flow — crisp dipole loops
        float loop = angle + t * (.54 / inertia);
        float shell = .54 + .64 * spread;
        p = vec2(sin(loop) * shell, sin(loop * 2.) * .62 * (.6 + .4 * spread));
        p = rot(aSeed.y * TAU * (.22 + uReaction.y * .42) + t * .11) * p;
        turn = atan(cos(loop * 2.) * 1.24, cos(loop));
        heat = .52;
      } else if (group < 14.5) {
        // 14: Vortex Particles — swirling logarithmic spiral funnel
        float spin = angle + spread * 5.8 + t * (.46 + .24 / mass);
        float rVort = .28 + spread * (1.04 + .20 * uReaction.z + .10 * band);
        p = vec2(cos(spin), sin(spin)) * rVort;
        turn = spin + 1.45;
        size *= .78;
      } else {
        // 15: Particle Morphing — smooth choreography across 5 formations
        float cycle = t * .22 + uReaction.y * .85;
        float s0 = mod(floor(cycle), 5.);
        float s1 = mod(s0 + 1., 5.);
        float blend = smoothstep(.18, .82, fract(cycle));
        p = mix(morphShape(s0, angle, spread, axis, t), morphShape(s1, angle, spread, axis, t), blend);
        p = rot(t * .24) * p;
        size *= .86 + .30 * band;
        heat = .58;
      }

      // Per-layer explicit direction, rotation, attraction, size jitter & trail stretch
      float dirMode = uLayerMove.x;
      if (dirMode >= -.5) {
        if (dirMode < .5) {
          // 0: outward stream from sphere
          float rOut = .52 + life * (.85 + .65 * spread);
          p = axis * rOut;
          turn = angle;
          alpha *= smoothstep(0., .12, life) * (1. - smoothstep(.72, 1., life));
        } else if (dirMode < 1.5) {
          // 1: orbital flow around sphere
          float orbA = angle + t * (.48 + .32 * aSeed.z) * (uLayerMove.y >= 0. ? 1. : -1.);
          float rOrb = (.58 + .62 * spread) * (1. + .08 * band);
          p = vec2(cos(orbA), sin(orbA) * (.56 + .34 * aSeed.y)) * rOrb;
          turn = orbA + 1.5708;
        } else if (dirMode < 2.5) {
          // 2: rising upward drift
          float sway = sin(t * 1.4 + aSeed.x * 16.) * .18 * max(.3, uLayerJitter.x);
          p = vec2((aSeed.x - .5) * (1.5 + 1.1 * uLayerJitter.z) + sway, -1.15 + life * 2.3);
          turn = 1.5708;
          alpha *= smoothstep(0., .15, life) * (1. - smoothstep(.8, 1., life));
        } else if (dirMode < 3.5) {
          // 3: inward gravity spiral
          float rIn = mix(.72 + .82 * spread, .34, pow(life, 1.1));
          float spA = angle + (1.3 / max(.3, rIn)) * (t * .32);
          p = vec2(cos(spA), sin(spA)) * rIn;
          turn = spA + 2.5;
          alpha *= smoothstep(0., .15, life) * (1. - smoothstep(.85, 1., life));
        } else {
          // 4: radial breathing waves
          float rRad = .58 + (.36 + .34 * sin(t * 2.1 + aSeed.z * 6.283)) * max(.35, uLayerJitter.z);
          p = axis * rRad;
          turn = angle;
        }
      }
      if (abs(uLayerMove.y) > .01) {
        float rotA = uLayerMove.y * t * .45;
        p = rot(rotA) * p;
        turn += rotA;
      }
      if (abs(uLayerMove.z) > .01) {
        p *= clamp(1. - uLayerMove.z * .38, .38, 1.62);
      }

      p.x += uReaction.x * .18 * (.42 + .58 * spread);
      float sizeJit = max(.25, 1. + (aSeed.w - .5) * uLayerStyle.z * 1.45);
      size *= sizeJit * max(.25, uLayerJitter.y);
      float zoom = 1. + .14 * depth;
      float stretch = (group > 1.5 && group < 2.5) ? 2.6
                    : (group > 3.5 && group < 4.5) ? 4.2
                    : (group > 7.5 && group < 8.5) ? 4.8
                    : (group > 10.5 && group < 11.5) ? 3.0
                    : (group > 11.5 && group < 12.5) ? 1.9 : 1.;
      if (uLayerStyle.x > .5 && uLayerStyle.x < 1.5) stretch = max(stretch, 2.4);
      if (uLayerStyle.x > 3.5) stretch = max(stretch, 3.6);
      stretch = clamp(stretch * (.45 + uLayerStyle.y * .95), 1., 6.5);
      vTurn = turn;
      vHeat = heat;
      vec2 emitterUV = EXPR_UV;
      p += rot(turn) * vec2(emitterUV.x * stretch, emitterUV.y) * size * zoom;
      vUV = emitterUV;
      vShade = vec4(fract(aSeed.x + band * .18), .76 + .28 * depth, clamp(alpha * uPalette.y, 0., .88), uPalette.z);
      gl_Position = vec4(p * zoom * uMotion.y / uAspect, 0., 1.);
      gl_PointSize = max(1.2, size * zoom * uMotion.w);
    }
  `;

  const instanceVertex = vertexCore
    .replace('attribute vec4 aSeed;', 'attribute vec4 aSeed;\nattribute vec2 aPos;')
    .replace('EXPR_UV', 'aPos');
  const pointVertex = vertexCore.replace('EXPR_UV', 'vec2(0.)');

  const fragmentCore = `
    precision highp float;
    varying vec4 vShade;
    varying vec2 vUV;
    varying float vTurn;
    varying float vHeat;
    uniform vec3 uTintA, uTintB, uTintC;
    uniform vec4 uPalette;
    uniform vec4 uLayerStyle, uLayerJitter;

    void main(){
      vec2 q = EXPR_FRAG;
      float d = length(q);
      if (d > 1.) discard;
      float group = uPalette.x;
      float shapeId = uLayerStyle.x;
      float glowAmt = max(.15, uLayerJitter.w);
      float spot = exp(-dot(q, q) * clamp(5.2 - glowAmt * 1.4, 1.8, 6.2)) * (1. - smoothstep(.66, 1., d));

      if (shapeId >= -.5) {
        if (shapeId < .5) {
          // 0: dot — soft luminous sphere
          spot = exp(-dot(q, q) * clamp(4.6 - glowAmt * 1.2, 1.6, 5.8)) * (1. - smoothstep(.72, 1., d));
        } else if (shapeId < 1.5) {
          // 1: spark — hot lance streak
          spot = exp(-q.y * q.y * 10.) * smoothstep(-1., .58, q.x) * (1. - smoothstep(.70, 1., q.x));
        } else if (shapeId < 2.5) {
          // 2: ring — crisp hollow glowing ring
          float rEdge = exp(-abs(d - .66) * 14.) * (1. - smoothstep(.86, 1., d));
          spot = clamp(rEdge * 1.15 + exp(-d * d * 8.) * .16 * glowAmt, 0., 1.);
        } else if (shapeId < 3.5) {
          // 3: diamond — sharp 4-point faceted crystal
          float dm = abs(q.x) + abs(q.y);
          spot = (1. - smoothstep(.52, .96, dm)) * (.62 + .52 * exp(-dm * 3.8));
        } else {
          // 4: streak — sleek tapered light ribbon
          spot = exp(-q.y * q.y * 13.) * sin(clamp((q.x + 1.) * .5, 0., 1.) * 3.14159);
        }
      } else if (group < .5) {
        float glint = exp(-abs(q.x) * 14. - abs(q.y) * 3.4) + exp(-abs(q.y) * 14. - abs(q.x) * 3.4);
        spot = min(1., spot + glint * .52);
      } else if (group > 1.5 && group < 2.5) {
        spot = exp(-q.y * q.y * 10.) * smoothstep(-1., .62, q.x) * (1. - smoothstep(.72, 1., q.x));
      } else if (group > 4.5 && group < 5.5) {
        float ang = atan(q.y, q.x);
        float arms = pow(.5 + .5 * cos(ang * 6.), 4.);
        float branches = pow(.5 + .5 * cos(ang * 6. + d * 12.), 3.) * .42;
        spot = (exp(-d * d * 5.) * .62 + (arms + branches) * (1. - smoothstep(.2, .95, d))) * (1. - smoothstep(.82, 1., d));
      } else if (group > 5.5 && group < 6.5) {
        float notch = smoothstep(.35, .95, q.x) * exp(-q.y * q.y * 12.) * .32;
        float pd = length(vec2(q.x * .95, q.y * 1.45)) + notch;
        spot = (1. - smoothstep(.68, .98, pd)) * (.62 + .38 * smoothstep(-.6, .8, q.x));
      } else if (group > 6.5 && group < 7.5) {
        vec2 aq = abs(q);
        float hex = max(aq.x * .866025 + aq.y * .5, aq.y);
        float ring = exp(-abs(hex - .74) * 14.) * .48;
        spot = (.30 + ring) * (1. - smoothstep(.78, .92, hex));
      } else if (group > 7.5 && group < 8.5) {
        float head = exp(-dot(q - vec2(.65, 0.), q - vec2(.65, 0.)) * 18.);
        float tail = exp(-q.y * q.y * 10.) * smoothstep(-1., .68, q.x) * (1. - smoothstep(.72, 1., q.x));
        spot = min(1., head * 1.05 + tail * .74);
      } else if (group > 8.5 && group < 9.5) {
        spot = exp(-dot(q, q) * 2.8) * (1. - smoothstep(.5, 1., d));
      } else if (group > 10.5 && group < 11.5) {
        spot = exp(-q.y * q.y * 12.) * sin(clamp((q.x + 1.) * .5, 0., 1.) * 3.14159);
      }

      vec3 rgb = mix(mix(uTintA, uTintB, smoothstep(0., .54, vShade.x)), uTintC, smoothstep(.46, 1., vShade.x));
      rgb = mix(rgb, vec3(1.08, 1.04, 1.0), clamp(spot * vHeat * .36, 0., .52));
      float alpha = clamp(spot * vShade.z, 0., .82);
      float light = (1. + spot * 1.15) * vShade.y * uPalette.w;
      gl_FragColor = vec4(rgb * alpha * light / vShade.w, alpha);
    }
  `;

  const instanceFragment = fragmentCore.replace('EXPR_FRAG', 'vUV');
  const pointFragment = fragmentCore.replace('EXPR_FRAG', 'gl_PointCoord * 2. - 1.');

  class OrbParticles {
    constructor(renderer, compile) {
      this.renderer = renderer;
      this.gl = renderer.gl;
      this.isWebGL2 = renderer.isWebGL2;
      this.compile = compile;
      this.instanceExt = this.isWebGL2 ? null : this.gl.getExtension('ANGLE_instanced_arrays');
      this.canInstance = this.isWebGL2 || Boolean(this.instanceExt);
      this.program = null;
      this.maxCount = 2000;
      this.currentSeed = 42137;
      this.seedBuffer = this.gl.createBuffer();
      this.gl.bindBuffer(this.gl.ARRAY_BUFFER, this.seedBuffer);
      this.gl.bufferData(this.gl.ARRAY_BUFFER, uniformSeeds(this.maxCount, this.currentSeed), this.gl.STATIC_DRAW);
    }

    _divisor(loc, div) {
      if (this.isWebGL2) this.gl.vertexAttribDivisor(loc, div);
      else this.instanceExt.vertexAttribDivisorANGLE(loc, div);
    }

    _drawInstanced(count) {
      if (this.isWebGL2) this.gl.drawArraysInstanced(this.gl.TRIANGLE_STRIP, 0, 4, count);
      else this.instanceExt.drawArraysInstancedANGLE(this.gl.TRIANGLE_STRIP, 0, 4, count);
    }

    draw(width, height, state, range) {
      const active = fields(state);
      if (!active.length) return;
      const { gl, renderer, canInstance } = this;
      this.program ??= this.compile(gl, canInstance ? instanceVertex : pointVertex, canInstance ? instanceFragment : pointFragment);
      const pass = this.program;
      const { uniforms: u } = pass;
      gl.useProgram(pass.program);
      const min = Math.min(width, height);
      const styleId = state.layers?.[0]?.id || 'liquid';
      const pal = state.colors?.[styleId];
      const tintA = pal ? pal[0] : state.color;
      const tintB = pal ? pal[2] : state.color;
      const tintC = pal ? pal[4] : state.color;
      gl.uniform3fv(u.uTintA, tintA);
      gl.uniform3fv(u.uTintB, tintB);
      gl.uniform3fv(u.uTintC, tintC);
      gl.uniform2f(u.uAspect, width / min, height / min);
      gl.uniform4f(u.uMotion, state.time, state.radius, 0, min * state.radius * 1.72);
      gl.uniform1i(u.uSpectrum ?? null, 0);
      const event = state.event || [99, 99, 0, 0];
      gl.uniform4f(u.uEvent, ...event.map(x => Math.min(99, x)));
      gl.uniform4f(u.uReaction, state.spatial?.[0] || 0, state.spatial?.[2] || 0, state.low[0], state.audioFX?.[3] || 0);
      const seed = Number(state.randomSeed) || 42137;
      if (seed !== this.currentSeed) {
        this.currentSeed = seed;
        gl.bindBuffer(gl.ARRAY_BUFFER, this.seedBuffer);
        gl.bufferData(gl.ARRAY_BUFFER, uniformSeeds(this.maxCount, seed), gl.STATIC_DRAW);
      }
      gl.bindBuffer(gl.ARRAY_BUFFER, this.seedBuffer);
      gl.enableVertexAttribArray(pass.seed);
      gl.vertexAttribPointer(pass.seed, 4, gl.FLOAT, false, 0, 0);
      if (canInstance) {
        this._divisor(pass.seed, 1);
        gl.bindBuffer(gl.ARRAY_BUFFER, renderer.quad);
        gl.enableVertexAttribArray(pass.pos);
        gl.vertexAttribPointer(pass.pos, 2, gl.FLOAT, false, 0, 0);
      }
      // Normalize layer intensity & total particle budget when multiple layers are active
      const layerCount = active.length;
      const crowdScale = layerCount > 1 ? 1 / Math.pow(layerCount, .38) : 1;
      const elayers = state.effectLayers || {};
      for (const [id, amount] of active) {
        const mode = idsByMode[id];
        const cfg = elayers[id];
        const spawnScale = cfg ? clamp(cfg.spawnChance ?? 1, .1, 1) : 1;
        const totalBudget = Math.max(60, Math.min(1200, Math.round(Number(state.particleMaxTotal) || 480)));
        const perLayerBudget = Math.max(10, Math.floor(totalBudget / Math.max(1, layerCount)));
        const maxCap = cfg ? Math.min(this.maxCount, Math.max(10, Math.round(cfg.maxParticles || 120))) : this.maxCount;
        const limit = Math.min(
          maxCap,
          perLayerBudget,
          Math.floor(this.maxCount / Math.max(1, layerCount * .65)),
          Math.max(4, Math.round(names[mode][1] * (.45 + state.detail * 1.25) * clamp(state.density, .2, 1.45) * spawnScale)),
        );
        const speedMul = cfg ? clamp(cfg.speed ?? 1, .1, 3) : 1;
        const sizeMul = cfg ? clamp(cfg.size ?? 1, .3, 2.5) : 1;
        const spreadMul = cfg ? clamp(.65 + (cfg.spread ?? 1) * .35, .4, 1.8) : 1;
        const shapeId = cfg && Object.hasOwn(SHAPE_IDS, cfg.shape) ? SHAPE_IDS[cfg.shape] : -1;
        const dirId = cfg && Object.hasOwn(DIR_IDS, cfg.direction) ? DIR_IDS[cfg.direction] : -1;
        gl.uniform4f(u.uMotion, state.time * speedMul, state.radius * spreadMul, 0, min * state.radius * 1.72 * sizeMul);
        if (u.uLayerStyle) {
          gl.uniform4f(u.uLayerStyle, shapeId, cfg ? clamp(cfg.trailLength ?? 1, 0, 2) : 1, cfg ? clamp(cfg.sizeJitter ?? .3, 0, 1) : 0, cfg ? clamp(cfg.speedJitter ?? .3, 0, 1) : 0);
        }
        if (u.uLayerMove) {
          gl.uniform4f(u.uLayerMove, dirId, cfg ? clamp(cfg.rotation ?? 0, -2, 2) : 0, cfg ? clamp(cfg.attraction ?? 0, -1, 1) : 0, cfg ? clamp(cfg.lifetime ?? 1, .2, 3) : 1);
        }
        if (u.uLayerJitter) {
          gl.uniform4f(u.uLayerJitter, cfg ? clamp(cfg.dirJitter ?? .3, 0, 1) : 0, sizeMul, cfg ? clamp(cfg.spread ?? 1, .1, 2) : 1, cfg ? clamp(cfg.glow ?? 1, 0, 2) : 1);
        }
        if (cfg && cfg.colorMode === 'custom') {
          const customRgb = hexToRgb01(cfg.color);
          if (customRgb) {
            gl.uniform3fv(u.uTintA, customRgb);
            gl.uniform3fv(u.uTintB, customRgb);
            gl.uniform3fv(u.uTintC, [clamp(customRgb[0] * 1.2), clamp(customRgb[1] * 1.2), clamp(customRgb[2] * 1.2)]);
          }
        } else if (cfg && cfg.colorMode === 'accent') {
          gl.uniform3fv(u.uTintA, tintC);
          gl.uniform3fv(u.uTintB, tintB);
          gl.uniform3fv(u.uTintC, tintC);
        } else {
          gl.uniform3fv(u.uTintA, tintA);
          gl.uniform3fv(u.uTintB, tintB);
          gl.uniform3fv(u.uTintC, tintC);
        }
        const glowMul = cfg ? clamp((cfg.glow ?? 1) * (cfg.brightness ?? 1), .15, 2.0) : 1;
        gl.uniform4f(u.uPalette, mode, amount * crowdScale, range, clamp(state.light[0] * glowMul, .2, 1.5));
        if (canInstance) this._drawInstanced(limit);
        else gl.drawArrays(gl.POINTS, 0, limit);
      }
      if (canInstance) {
        this._divisor(pass.seed, 0);
        gl.disableVertexAttribArray(pass.pos);
      }
      gl.disableVertexAttribArray(pass.seed);
    }

    dispose() {
      if (this.program) this.gl.deleteProgram(this.program.program);
      if (this.seedBuffer) this.gl.deleteBuffer(this.seedBuffer);
    }
  }

  function draw2D(ctx, state, r, seed) {
    ctx.save();
    ctx.globalCompositeOperation = 'lighter';
    for (const [id, level] of fields(state)) {
      const mode = idsByMode[id];
      for (let i = 0; i < Math.min(54, Math.round(names[mode][1] * .28)); i++) {
        const a = seed[i * 4 + 3], f = (i * .6180339) % 1, t = state.time;
        const ang = f * tau + t * (.18 + mode * .026) / (.5 + a);
        const life = (a + t * (id === 'rain' ? .66 : .22)) % 1;
        let radius = r * (.58 + a * .74), x = Math.cos(ang) * radius, y = Math.sin(ang) * radius;
        let alpha = level * (.24 + .38 * a), rx = Math.max(.65, r * (.006 + .011 * a)), ry = rx;
        if (id === 'rain' || id === 'snow') { x = (f - .5) * r * 2.8; y = (life - .5) * r * 2.8; ry *= id === 'rain' ? 4.0 : 1.1; }
        if (id === 'bokeh') { rx *= 2.8; ry *= 2.8; alpha *= .30; }
        if (id === 'sparks' || id === 'burst') {
          const age = clamp((id === 'burst' ? state.event?.[1] : state.event?.[0]) ?? 1);
          radius = r * (.58 + age * (.55 + .55 * a)); x = Math.cos(ang) * radius; y = Math.sin(ang) * radius; alpha *= Math.pow(1 - age, 1.8) * .65;
        }
        if (id === 'orbit') y *= .50;
        if (id === 'petals') { rx *= 1.55; ry *= .68; }
        if (id === 'comets' || id === 'trails') {
          ctx.strokeStyle = rgba(state.color, alpha * state.opacity); ctx.lineWidth = rx;
          ctx.beginPath(); ctx.moveTo(x, y); ctx.lineTo(x + Math.sin(ang) * r * .17, y - Math.cos(ang) * r * .17); ctx.stroke();
        }
        ctx.beginPath(); ctx.ellipse(x, y, rx, ry, ang * .39, 0, tau);
        ctx.fillStyle = rgba(state.color, alpha * state.opacity); ctx.fill();
      }
    }
    ctx.restore();
  }

  window.HearShapeOrbParticles = OrbParticles;
  window.HearShapeCanvasParticles = draw2D;
})();
