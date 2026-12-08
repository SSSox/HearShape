(() => {
  'use strict';

  const { rgba, lerp, tau, clamp } = window.HearShapeVisualPresets;

  function ringPoint(ctx, radius, length, count, state, texture, layer) {
    const { bins, wave, ring, color, time, opacity } = state;
    const isWave = ring === 'wave';
    const anchored = ring === 'outline';
    const closed = !['bars', 'particles'].includes(ring);
    const levels = isWave ? wave : bins;
    const middle = levels.length - 1;
    ctx.beginPath();
    for (let i = 0; i <= count; i++) {
      const position = i / count;
      const angle = tau * position - Math.PI / 2;
      const mirrored = 1 - Math.abs(position * 2 - 1);
      const index = (isWave ? position : Math.pow(mirrored, 1.10)) * middle;
      let value = lerp(levels[Math.floor(index)], levels[Math.ceil(index)], index % 1);
      if (isWave) value *= Math.sin(position * Math.PI) * (.55 + bins[Math.floor(mirrored * middle)] * .60);
      const sin = Math.sin(angle), cos = Math.cos(angle);
      const r = radius + (anchored ? .14 : 1) * value * length +
        (anchored ? Math.sin(5 * angle + time) * value * length * .34 : 0);
      if (closed) {
        if (i === 0) ctx.moveTo(cos * r, sin * r);
        else ctx.lineTo(cos * r, sin * r);
      } else if (ring === 'particles') {
        const size = 0.65 + value * length * .075;
        ctx.moveTo(cos * r + size, sin * r);
        ctx.arc(cos * r, sin * r, size, 0, tau);
      } else {
        ctx.moveTo(cos * radius, sin * radius);
        ctx.lineTo(cos * r, sin * r);
      }
    }
    const alpha = opacity * (layer ? .34 : .78) * (.22 + .78 * texture);
    ctx.strokeStyle = rgba(color, alpha);
    ctx.fillStyle = rgba(color, alpha);
    if (ring === 'particles') ctx.fill();
    else ctx.stroke();
  }

  function drawExtras(ctx, state, size, waves, now = performance.now()) {
    const { radius, color, time, opacity, effects, ring, light, low, high, hits } = state;
    const solo = state.soloLayer || '';
    if (solo && solo !== 'waves') return;
    const r = size * radius * .5;
    const accentCol = [clamp(color[0] * .75 + .35), clamp(color[1] * .8 + .25), clamp(color[2] * .9 + .25)];

    if (effects.glow && !solo) {
      const panShift = (state.spatial?.[0] || 0) * r * .24;
      const glow = ctx.createRadialGradient(panShift, 0, r * .60, panShift * .4, 0, r * 1.66);
      glow.addColorStop(0, rgba(color, 0));
      glow.addColorStop(.38, rgba(color, opacity * .13 * light[0]));
      glow.addColorStop(.72, rgba(accentCol, opacity * .045 * light[0]));
      glow.addColorStop(1, rgba(color, 0));
      ctx.fillStyle = glow;
      ctx.fillRect(-r * 1.7, -r * 1.7, r * 3.4, r * 3.4);
    }

    ctx.save();
    ctx.globalCompositeOperation = 'lighter';
    const imp = state.impulseConfig || { strength: 1, reach: 1, speed: 1 };
    const impStrength = clamp(imp.strength ?? 1, 0, 2);
    const impReach = clamp(imp.reach ?? 1, .4, 1.8);
    const impSpeed = clamp(imp.speed ?? 1, .4, 2);
    const impulsesOn = effects.impulses !== false && impStrength > .01;

    // 1. VOCAL -> Smooth flowing luminous silk light ribbons
    const vocal = state.cues[0];
    if (impulsesOn && effects.vocalRibbons !== false && vocal > .08) {
      const width = r * (1.02 + .26 * vocal * impReach);
      for (let j = 0; j < 4; j++) {
        const ink = ctx.createLinearGradient(-width, 0, width, 0);
        const a = clamp(opacity * vocal * impStrength * (.46 - j * .07));
        ink.addColorStop(0, rgba(color, 0));
        ink.addColorStop(.32, rgba(color, a * .85));
        ink.addColorStop(.52, rgba(accentCol, a * 1.15));
        ink.addColorStop(.74, rgba(color, a * .8));
        ink.addColorStop(1, rgba(color, 0));
        ctx.strokeStyle = ink;
        ctx.lineWidth = Math.max(.85, r * (.010 + (3 - j) * .007) * (.7 + .3 * impStrength));
        ctx.beginPath();
        for (let i = 0; i <= 56; i++) {
          const u = i / 56;
          const x = (u * 2 - 1) * width;
          const env = Math.sin(u * Math.PI);
          const y = r * ((j - 1.5) * .11 + Math.sin(u * 7.5 + time * impSpeed * (1.05 + j * .18) + j * 1.1) * (.12 + .14 * low[3]) * env * impReach);
          if (i) ctx.lineTo(x, y); else ctx.moveTo(x, y);
        }
        ctx.stroke();
      }
    }

    // 2. GUITAR -> Fine plucked harmonic string ripple on confident guitar attacks
    const guitar = state.instrument?.[1] || 0;
    const pluck = state.guitarPluck || 0;
    if (impulsesOn && effects.instrumentWaves !== false && guitar >= .25 && pluck > .12 && !state.reduced && !state.degraded) {
      const span = r * (1.0 + .12 * impReach);
      for (let s = 0; s < 4; s++) {
        const yBase = r * ((s - 1.5) * .15);
        const harm = 1 + (s % 3);
        const vib = Math.sin(time * impSpeed * (22 + s * 6.0)) * r * (.018 + .068 * pluck) * impReach;
        const grad = ctx.createLinearGradient(-span, yBase, span, yBase);
        grad.addColorStop(0, rgba(color, 0));
        grad.addColorStop(.2, rgba(accentCol, clamp(opacity * pluck * impStrength * .52)));
        grad.addColorStop(.5, rgba([1, .95, .9], clamp(opacity * pluck * impStrength * .74)));
        grad.addColorStop(.8, rgba(color, clamp(opacity * pluck * impStrength * .52)));
        grad.addColorStop(1, rgba(color, 0));
        ctx.strokeStyle = grad;
        ctx.lineWidth = Math.max(.65, r * (.005 + .004 * pluck) * (.7 + .3 * impStrength));
        ctx.beginPath();
        for (let i = 0; i <= 36; i++) {
          const u = i / 36;
          const x = (u * 2 - 1) * span;
          const standing = Math.sin(u * Math.PI * harm) * Math.sin(u * Math.PI);
          const y = yBase + standing * vib;
          if (i) ctx.lineTo(x, y); else ctx.moveTo(x, y);
        }
        ctx.stroke();
      }
    }

    // 3. PIANO -> Short crystalline luminous note points (confidence-gated >= 0.25)
    const pianoNotes = state.pianoNotes;
    if (impulsesOn && effects.instrumentWaves !== false && pianoNotes && pianoNotes.length && !state.degraded) {
      const noteLife = 1050 / impSpeed;
      for (const note of pianoNotes) {
        const age = clamp((now - note.at) / noteLife);
        if (age >= 1) continue;
        const fade = Math.sin(Math.min(1, age * 6) * Math.PI * .5) * Math.pow(1 - age, 1.8);
        if (fade <= .01) continue;
        const dist = r * (note.radius + age * .18 * impReach);
        const x = Math.cos(note.angle) * dist;
        const y = Math.sin(note.angle) * dist;
        const rad = Math.max(2, r * (.040 + .038 * note.strength) * (.75 + .35 * age) * (.75 + .25 * impStrength));
        const g = ctx.createRadialGradient(x, y, 0, x, y, rad);
        g.addColorStop(0, 'rgba(255,252,245,' + clamp(opacity * fade * impStrength * .92) + ')');
        g.addColorStop(.38, rgba(accentCol, clamp(opacity * fade * impStrength * .64)));
        g.addColorStop(1, rgba(color, 0));
        ctx.fillStyle = g;
        ctx.beginPath();
        ctx.arc(x, y, rad, 0, tau);
        ctx.fill();
      }
    }

    // 4. SYNTH & ELECTRONIC BUILD -> Internal flowing arcs + expanding pre-drop silhouette halo
    const synthFlow = state.synthFlow || 0;
    const buildOpen = state.buildOpen || 0;
    if (impulsesOn && effects.instrumentWaves !== false && (synthFlow > .18 || buildOpen > .40) && !state.reduced && !state.degraded) {
      ctx.lineWidth = Math.max(.65, r * .0065 * (.7 + .3 * impStrength));
      const flowEnergy = Math.max(synthFlow, buildOpen * .68);
      for (let k = 0; k < 2; k++) {
        const startA = time * impSpeed * (.48 + k * .18) + k * 3.14;
        ctx.beginPath();
        for (let i = 0; i <= 28; i++) {
          const u = i / 28;
          const ang = startA + u * 2.2;
          const rad = r * (.76 + (.20 * buildOpen + .12 * Math.sin(u * Math.PI) + .06 * Math.sin(ang * 3 - time * 2.2)) * impReach);
          const x = Math.cos(ang) * rad, y = Math.sin(ang) * rad;
          if (i) ctx.lineTo(x, y); else ctx.moveTo(x, y);
        }
        ctx.strokeStyle = rgba(accentCol, clamp(opacity * flowEnergy * impStrength * .28));
        ctx.stroke();
      }
    }

    // 5. SNARE / CLAP -> Crisp contour impulse ring right along the silhouette (toggleable via snareRings)
    const snareAge = state.event?.[1] ?? 99;
    const snarePulse = state.snarePulse || 0;
    const snareSpan = .36 / impSpeed;
    if (impulsesOn && effects.snareRings !== false && (snareAge < snareSpan || snarePulse > .28) && !state.reduced) {
      const p = snareAge < snareSpan ? snareAge / snareSpan : clamp(1 - snarePulse);
      const sr = r * (.99 + p * .28 * impReach);
      const strength = Math.max(snarePulse, Math.pow(1 - p, 1.8));
      const snareAlpha = clamp((state.canFlash === false ? opacity * strength * .26 : opacity * strength * .46) * impStrength);
      ctx.beginPath();
      ctx.arc(0, 0, sr, 0, tau);
      ctx.lineWidth = Math.max(.9, r * .014 * (1 - p * .65) * (.65 + .35 * impStrength));
      ctx.strokeStyle = rgba(state.canFlash === false ? color : accentCol, snareAlpha);
      ctx.stroke();
    }

    // 5b. HI-HAT -> Fine delicate shimmer strictly hugging the outer edge (toggleable via hatShimmer)
    const hatShimmer = state.hatShimmer || 0;
    if (impulsesOn && effects.hatShimmer !== false && hatShimmer > .20 && !state.reduced) {
      const ticks = state.degraded ? 10 : 18;
      ctx.lineWidth = Math.max(.65, r * .0055 * (.7 + .3 * impStrength));
      for (let i = 0; i < ticks; i++) {
        const seed = (i * .61803398875 + Math.floor(time * 24 * impSpeed) * .13) % 1;
        const ang = tau * (i / ticks) + seed * .18;
        const inner = r * 1.015;
        const outer = r * (1.015 + (.017 + .035 * hatShimmer * (.5 + .5 * Math.sin(time * 36 * impSpeed + i * 2.7))) * impReach);
        ctx.beginPath();
        ctx.moveTo(Math.cos(ang) * inner, Math.sin(ang) * inner);
        ctx.lineTo(Math.cos(ang) * outer, Math.sin(ang) * outer);
        ctx.strokeStyle = rgba(accentCol, clamp(opacity * hatShimmer * impStrength * .42 * (.4 + .6 * seed)));
        ctx.stroke();
      }
    }

    // 5c. GLITCH / MICRO-ATTACK STUTTER -> Brief segmented contour tear (toggleable via glitchContour)
    const glitchTear = state.glitchTear || 0;
    if (impulsesOn && effects.glitchContour !== false && glitchTear > .28 && !state.reduced) {
      const slices = 5;
      ctx.lineWidth = Math.max(1.0, r * .013 * (.7 + .3 * impStrength));
      for (let i = 0; i < slices; i++) {
        const baseA = (i / slices) * tau + Math.floor(time * 32 * impSpeed) * .77;
        const spanA = .24 + .16 * ((i * 37) % 10) / 10;
        const jitter = ((i % 2 === 0 ? 1 : -1) * (.035 + .045 * glitchTear) * impReach) * r;
        ctx.beginPath();
        ctx.arc(0, 0, Math.max(2, r * 1.01 + jitter), baseA, baseA + spanA);
        ctx.strokeStyle = rgba(accentCol, clamp(opacity * glitchTear * impStrength * .68));
        ctx.stroke();
      }
    }

    // 6. RAIN -> Concentric glossy water ripples (toggleable via instrumentWaves)
    const rain = state.audioFX?.[3] || 0;
    if (impulsesOn && effects.instrumentWaves !== false && rain > .10 && !state.reduced) {
      ctx.lineWidth = Math.max(.7, size * .0016 * (.7 + .3 * impStrength));
      for (let i = 0; i < 6; i++) {
        const phase = (time * impSpeed * (.68 + rain * .16) + i * .17) % 1;
        const rx = r * (.06 + phase * .36 * impReach);
        const cx = r * Math.sin(i * 2.31 + Math.floor(time * impSpeed * .68 + i * .17)) * .88;
        const cy = r * (.44 + .095 * i);
        ctx.beginPath();
        ctx.ellipse(cx, cy, rx, rx * .29, .04, 0, tau);
        ctx.strokeStyle = rgba(accentCol, clamp(opacity * rain * impStrength * (1 - phase) * .46));
        ctx.stroke();
      }
    }

    // 7. SPECTRAL RING
    if (ring !== 'disabled') {
      const base = r * (state.weights.pulse > .35 ? 1.22 : 1.14);
      ctx.lineWidth = Math.max(.68, size / (ring === 'bars' ? 480 : 720));
      const active = .31 + Math.max(state.activity, hits[0] * .5) * .69;
      const segments = state.detail < .4 ? 72 : 120;
      ringPoint(ctx, base, base * (ring === 'wave' ? .16 : .24), segments, state, active, 0);
      if (ring === 'layers') {
        ringPoint(ctx, base * .96, base * .13, 96, state, active, 1);
        ringPoint(ctx, base * 1.065, base * .31, 96, state, active, 2);
      }
    }

    // 8. BEAT IMPULSE WAVES (toggleable via waves + impulses, customizable via effectLayers.waves + solo)
    const waveLayer = state.effectLayers?.waves;
    const waveEnabled = solo === 'waves' || (impulsesOn && effects.waves && waveLayer?.enabled !== false);
    if (waveEnabled) {
      let waveCol = color;
      if (waveLayer?.colorMode === 'accent') waveCol = accentCol;
      else if (waveLayer?.colorMode === 'custom' && typeof waveLayer.color === 'string' && /^#[0-9a-fA-F]{6}$/.test(waveLayer.color)) {
        waveCol = [
          parseInt(waveLayer.color.slice(1, 3), 16) / 255,
          parseInt(waveLayer.color.slice(3, 5), 16) / 255,
          parseInt(waveLayer.color.slice(5, 7), 16) / 255,
        ];
      }
      const wReach = impReach * clamp(waveLayer?.spread ?? 1, .2, 2);
      const wSize = clamp(waveLayer?.size ?? 1, .3, 2.5);
      const wAlpha = clamp((waveLayer?.opacity ?? 1) * (waveLayer?.brightness ?? 1), .05, 2);
      const wSpeed = clamp(waveLayer?.speed ?? 1, .2, 3) / clamp(waveLayer?.lifetime ?? 1, .2, 3);
      const wShape = waveLayer?.shape || 'ring';
      const wDir = waveLayer?.direction || 'radial';
      const wRot = clamp(waveLayer?.rotation ?? 0, -2, 2);
      const wTrail = clamp(waveLayer?.trailLength ?? .6, 0, 2);
      const wJit = clamp(waveLayer?.dirJitter ?? .1, 0, 1);
      const waveList = waves.length ? waves : (solo === 'waves' ? [((time * .65 * wSpeed) % 1), (((time * .65 * wSpeed) + .5) % 1)] : []);
      const echoes = wTrail > .85 ? 2 : (wTrail > .35 ? 1 : 0);
      for (const age of waveList) {
        for (let eIdx = 0; eIdx <= echoes; eIdx++) {
          const effAge = clamp(age * wSpeed - eIdx * .12 * Math.max(.4, wTrail), 0, 1);
          if (effAge <= 0 || effAge >= 1) continue;
          const prog = wDir === 'inward' ? (1 - effAge) : effAge;
          const wave = r * (1.0 + prog * .56 * wReach);
          const aFade = Math.pow(1 - effAge, 1.85) * (eIdx === 0 ? 1 : (.48 / eIdx));
          const strokeCol = rgba(waveCol, clamp(opacity * aFade * .48 * impStrength * wAlpha));
          ctx.lineWidth = Math.max(.65, size / 480 * wSize * (1 - effAge * .45) * (.65 + .35 * impStrength));
          ctx.strokeStyle = strokeCol;
          ctx.fillStyle = strokeCol;
          const rotAng = time * wRot * .7 + eIdx * .25;
          if (wShape === 'diamond') {
            ctx.beginPath();
            for (let k = 0; k < 4; k++) {
              const ang = rotAng + k * Math.PI * .5;
              const px = Math.cos(ang) * wave, py = Math.sin(ang) * wave;
              if (k === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
            }
            ctx.closePath();
            ctx.stroke();
          } else if (wShape === 'dot') {
            const dots = Math.max(8, Math.min(48, Math.round(waveLayer?.maxParticles || 24)));
            const dotR = Math.max(1.1, size / 320 * wSize * (1 - effAge * .4));
            for (let k = 0; k < dots; k++) {
              const ang = rotAng + (k / dots) * tau + Math.sin(k * 7.3) * wJit * .18;
              ctx.beginPath();
              ctx.arc(Math.cos(ang) * wave, Math.sin(ang) * wave, dotR, 0, tau);
              ctx.fill();
            }
          } else if (wShape === 'streak' || wShape === 'spark') {
            const segs = wShape === 'spark' ? 12 : 6;
            const span = (tau / segs) * (wShape === 'spark' ? .28 : .52);
            for (let k = 0; k < segs; k++) {
              const a0 = rotAng + (k / segs) * tau + Math.sin(k * 5.1) * wJit * .2;
              ctx.beginPath();
              ctx.arc(0, 0, wave, a0, a0 + span);
              ctx.stroke();
            }
          } else {
            ctx.beginPath();
            ctx.arc(0, 0, wave, 0, tau);
            ctx.stroke();
          }
        }
      }
    }

    // 9. ECHO -> Multi-ring cascading decaying harmonic echo pulses (toggleable via echoRings)
    if (impulsesOn && effects.echoRings !== false && state.echo && state.echo.strength > .05 && !state.reduced) {
      const { age, delay, strength } = state.echo;
      const scaledAge = age * impSpeed;
      for (let k = 0; k < 3; k++) {
        const tLocal = scaledAge - k * delay;
        if (tLocal < 0 || tLocal > delay * 1.35) continue;
        const p = clamp(tLocal / (delay * 1.35));
        const atten = Math.exp(-.72 * k) * (1 - p);
        ctx.beginPath();
        ctx.arc(0, 0, r * (.96 + p * .58 * impReach), 0, tau);
        ctx.lineWidth = Math.max(.65, r * .014 * atten * (.65 + .35 * impStrength));
        ctx.strokeStyle = rgba(accentCol, clamp(opacity * strength * atten * .62 * impStrength));
        ctx.stroke();
      }
    }

    ctx.restore();
    if (solo) return;

    const fields = [
      ['particles', 58, .76, .68, high[0], 1.15], ['sparks', 43, .92, .64, state.accent, 1.8],
      ['dust', 83, 1.13, .56, light[2], .7], ['orbit', 19, 1.10, .32, low[2], 2.3],
    ];
    for (const [field, count, orbit, spread, input, speed] of fields) {
      if (!effects[field] || (field === 'sparks' && input < .05)) continue;
      const limit = Math.min(count, Math.round(count * state.density * (.6 + state.detail * .4)));
      for (let i = 0; i < limit; i++) {
        const seed = (i * .61803398875) % 1;
        const a = tau * seed + time * (.18 + seed * .17) * speed;
        const drift = Math.sin(time * .54 + i * 3.17);
        const distance = r * (orbit + spread * (seed - .3) + input * drift * .18);
        const x = Math.cos(a) * distance;
        const y = Math.sin(a) * distance * (field === 'orbit' ? .64 + high[3] * .26 : 1);
        const visible = (.12 + input * .62) * (.67 + drift * .33);
        ctx.fillStyle = rgba(color, opacity * visible);
        ctx.beginPath();
        ctx.arc(x, y, Math.max(.45, size * (.001 + .0016 * seed) * (1 + input)), 0, tau);
        ctx.fill();
      }
    }
    if (effects.trails) {
      ctx.lineWidth = Math.max(.65, size / 580);
      for (let track = 0; track < 3; track++) {
        const orbit = r * (1.025 + track * .088);
        for (let i = 0; i < 14; i++) {
          const a = time * (.28 + track * .12) + track * 2.22 - i * (.022 + light[2] * .074);
          ctx.beginPath();
          ctx.ellipse(0, 0, orbit, orbit * (.60 + track * .10), track * .63, a - .076, a);
          ctx.strokeStyle = rgba(color, opacity * (1 - i / 14) * (.10 + light[2] * .38));
          ctx.stroke();
        }
      }
    }
  }

  window.HearShapeCanvasEffects = drawExtras;
})();
