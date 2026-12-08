(() => {
  'use strict';

  const { rgba, tau, lerp, clamp } = window.HearShapeVisualPresets;

  function trace(ctx, count, point, close = false) {
    ctx.beginPath();
    for (let i = 0; i <= count; i++) {
      const [x, y] = point(i / count);
      if (i) ctx.lineTo(x, y);
      else ctx.moveTo(x, y);
    }
    if (close) ctx.closePath();
  }

  function gradient(ctx, r, stops, x = 0, y = 0) {
    const fill = ctx.createRadialGradient(x, y, 0, 0, 0, r);
    for (const [position, color] of stops) fill.addColorStop(position, color);
    ctx.fillStyle = fill;
    ctx.fillRect(-r, -r, r * 2, r * 2);
  }

  function wave(ctx, n, r, angle, alpha, s, c) {
    const { time: t, low, high } = s;
    ctx.save();
    ctx.rotate(angle);
    trace(ctx, 96, i => {
      const a = i * tau;
      const edge = r * (.88 + .085 * Math.sin(a * 5 + t * 1.45 + n * .64) + .048 * Math.cos(a * 9 + n * .24));
      return [Math.cos(a) * edge, Math.sin(a) * edge * (.88 + .11 * Math.sin(n))];
    }, true);
    ctx.lineWidth = Math.max(.7, r * (.011 + low[1] * .009));
    ctx.strokeStyle = rgba(c[n % 5], alpha * (.32 + .38 * high[0]));
    ctx.stroke();
    ctx.restore();
  }

  function drawGlassRim(ctx, r, c, alpha = .65) {
    // Crisp glossy Fresnel rim & studio top-left specular crescent for 2D fallback
    ctx.save();
    ctx.beginPath();
    ctx.arc(0, 0, r * .985, 0, tau);
    ctx.lineWidth = Math.max(1.2, r * .022);
    const rim = ctx.createLinearGradient(-r, -r, r, r);
    rim.addColorStop(0, rgba(c[4], alpha));
    rim.addColorStop(.5, rgba(c[2], alpha * .42));
    rim.addColorStop(1, rgba(c[1], alpha * .85));
    ctx.strokeStyle = rim;
    ctx.stroke();
    ctx.beginPath();
    ctx.ellipse(-r * .32, -r * .36, r * .28, r * .13, -.65, 0, tau);
    ctx.fillStyle = 'rgba(255,255,255,' + (alpha * .28) + ')';
    ctx.fill();
    ctx.restore();
  }

  function draw(ctx, id, s, r, seed) {
    const c = s.colors[id], t = s.time, low = s.low, high = s.high;

    if (['particles', 'stardust', 'nebula', 'vortex'].includes(id)) {
      ctx.save();
      ctx.beginPath();
      ctx.arc(0, 0, r * (id === 'vortex' ? 1.15 : 1.02), 0, tau);
      ctx.clip();
      gradient(ctx, r * 1.1, [
        [0, rgba(c[4], id === 'stardust' ? .72 : .55)],
        [.38, rgba(c[2], .34)],
        [.76, rgba(c[0], .18)],
        [1, rgba(c[0], 0)],
      ], id === 'nebula' ? -.22 * r : 0, id === 'nebula' ? .10 * r : 0);
      ctx.restore();

      ctx.save();
      ctx.globalCompositeOperation = 'lighter';
      for (let i = 0; i < 320; i++) {
        const j = i * 4, a = seed[j + 3], ar = r * (.24 + .76 * a);
        let x, y;
        if (id === 'stardust' || id === 'vortex') {
          const v = a * tau + t * .42 + (id === 'stardust' ? (i % 3) * tau / 3 + ar / r * 8.4 : ar / r * 5.2);
          x = Math.cos(v) * ar;
          y = Math.sin(v) * ar * (id === 'stardust' ? .46 : 1);
          if (id === 'vortex') {
            x *= 1 + .22 * Math.sin(v * 6 + t) * s.bins[i % 48];
            y *= 1 + .24 * Math.cos(v * 5 - t);
          }
        } else {
          x = r * (seed[j] * Math.cos(t * .22) + seed[j + 2] * Math.sin(t * .22));
          y = r * seed[j + 1] * (id === 'nebula' ? .88 : 1) * (.92 + .12 * low[1]);
        }
        const star = i % 19 === 0;
        const size = Math.max(.7, r * (.007 + (star ? .017 : .004) * (.58 + high[0])));
        ctx.fillStyle = rgba(star ? [1, .97, 1] : c[Math.min(4, Math.floor(a * 5))], .35 + a * .56);
        ctx.beginPath();
        ctx.arc(x, y, size, 0, tau);
        ctx.fill();
      }
      ctx.restore();
      if (id === 'nebula') drawGlassRim(ctx, r, c, .48);
      return;
    }

    if (['pulse', 'hyperwave', 'fractal', 'plasma', 'singularity'].includes(id)) {
      if (id === 'singularity') {
        ctx.save();
        // Gravitationally lensed upper/lower arches
        ctx.beginPath();
        ctx.arc(0, 0, r * .55, 0, tau);
        ctx.strokeStyle = rgba(c[4], .72);
        ctx.lineWidth = Math.max(2, r * .06);
        ctx.stroke();
        ctx.rotate(.24);
        ctx.scale(1, .34);
        gradient(ctx, r * 1.38, [[.22, rgba(c[0], 0)], [.48, rgba(c[1], .45)], [.68, rgba(c[4], .92)], [1, rgba(c[3], 0)]]);
        ctx.restore();
        ctx.beginPath();
        ctx.arc(0, 0, r * .46, 0, tau);
        ctx.fillStyle = 'rgba(3,5,14,.96)';
        ctx.fill();
        ctx.strokeStyle = rgba(c[4], .85);
        ctx.lineWidth = Math.max(1.2, r * .022);
        ctx.stroke();
        return;
      }
      if (id === 'hyperwave') {
        for (let i = 0; i < 3; i++) wave(ctx, i, r * (.84 + i * .135), t * .12, 1, s, c);
        ctx.save();
        ctx.globalCompositeOperation = 'lighter';
        trace(ctx, 96, v => {
          const k = v * 47, b = lerp(s.wave[Math.floor(k)], s.wave[Math.ceil(k)], k % 1);
          return [(v - .5) * r * 2.6, b * r * .56 * (.56 + low[3])];
        });
        ctx.strokeStyle = rgba(c[4], .92);
        ctx.lineWidth = Math.max(1.2, r * .022);
        ctx.stroke();
        ctx.restore();
        return;
      }
      ctx.save();
      ctx.globalCompositeOperation = 'lighter';
      const count = id === 'plasma' ? 6 : 10;
      for (let j = 0; j < count; j++) {
        if (id === 'pulse') wave(ctx, j, r * (.64 + j * .045), j * .18 + t * .13, .92, s, c);
        else if (id === 'plasma') {
          ctx.save();
          ctx.rotate(j * 1.6 + t * .21);
          trace(ctx, 100, i => {
            const angle = i * tau;
            return [Math.cos(angle) * r, Math.sin(angle) * r * .48 + Math.sin(angle * 21 + j + t * 1.2) * r * .07];
          }, true);
          ctx.lineWidth = Math.max(.9, r * .020);
          ctx.strokeStyle = rgba(c[(j + 2) % 5], .72);
          ctx.stroke();
          ctx.restore();
        } else {
          trace(ctx, 128, i => {
            const angle = i * tau + t * .12;
            const v = r * (.20 + j * .085) * (.86 + .20 * Math.cos(angle * 8 + j * .45));
            return [Math.cos(angle) * v, Math.sin(angle) * v];
          }, true);
          ctx.strokeStyle = rgba(c[j % 5], .68);
          ctx.lineWidth = Math.max(.85, r * .014);
          ctx.stroke();
        }
      }
      ctx.restore();
      if (id === 'plasma') drawGlassRim(ctx, r, c, .52);
      return;
    }

    if (id === 'sakura') {
      for (let tier = 0; tier < 3; tier++) {
        const scale = 1 - tier * .24;
        for (let j = 0; j < 5; j++) {
          ctx.save();
          ctx.rotate(j * tau / 5 + t * (.18 - tier * .04) + tier * .55);
          ctx.beginPath();
          ctx.ellipse(r * (.40 - tier * .11), 0, r * .48 * scale * (1 + .10 * s.cues[0]), r * .24 * scale, .14, 0, tau);
          const fill = ctx.createLinearGradient(-r * .14, 0, r * .88, r * .08);
          fill.addColorStop(0, rgba(c[0], .62));
          fill.addColorStop(.64, rgba(c[(j % 3) + 1], .86));
          fill.addColorStop(1, rgba(c[4], .84));
          ctx.fillStyle = fill;
          ctx.fill();
          ctx.strokeStyle = rgba(c[4], .36);
          ctx.lineWidth = Math.max(.6, r * .008);
          ctx.stroke();
          ctx.restore();
        }
      }
      gradient(ctx, r * .22, [[0, 'rgba(255,244,210,.96)'], [.6, rgba(c[4], .72)], [1, rgba(c[4], 0)]]);
      return;
    }

    if (id === 'prism' || id === 'mosaic') {
      ctx.save();
      ctx.rotate(.23 + t * .14 + (.32 * (s.morph?.[id]?.[1] || 0)));
      const outlines = id === 'prism'
        ? [[0, -1.03], [.77, -.35], [.69, .55], [0, 1.02], [-.73, .35], [-.79, -.31]]
        : [[0, -1.0], [.90, -.46], [.93, .42], [0, 1.0], [-.90, .46], [-.91, -.49]];
      for (let j = 0; j < 6; j++) {
        const a = outlines[j], b = outlines[(j + 1) % 6], slide = id === 'mosaic' ? r * .14 * Math.sin(t + j * 1.6) : 0;
        ctx.beginPath();
        ctx.moveTo(slide + r * .08, 0);
        ctx.lineTo(a[0] * r + slide, a[1] * r);
        ctx.lineTo(b[0] * r + slide, b[1] * r);
        ctx.closePath();
        const fill = ctx.createLinearGradient(0, -r, b[0] * r, b[1] * r);
        fill.addColorStop(0, rgba(c[j % 5], .94));
        fill.addColorStop(1, rgba(c[(j + 2) % 5], .42));
        ctx.fillStyle = fill;
        ctx.fill();
        ctx.strokeStyle = rgba(c[4], .62);
        ctx.lineWidth = Math.max(.9, r * .014);
        ctx.stroke();
      }
      ctx.restore();
      return;
    }

    const oval = id === 'ocean' ? .88 : 1;
    ctx.save();
    ctx.scale(1, oval);
    ctx.beginPath();
    ctx.arc(0, 0, r, 0, tau);
    ctx.clip();
    const metal = id === 'metal', fractured = id === 'obsidian';
    gradient(ctx, r, [
      [0, rgba(c[0], metal ? .86 : .34)],
      [.58, rgba(c[2], .22)],
      [.90, rgba(c[1], .58)],
      [1, rgba(c[3], .72)],
    ], -r * .28, -r * .28);
    if (id === 'bio') {
      ctx.globalCompositeOperation = 'lighter';
      for (let j = 0; j < 18; j++) {
        ctx.save();
        ctx.rotate(j * tau / 18 + t * .15);
        trace(ctx, 48, v => {
          const y = (v - .42) * r * 1.72;
          return [r * (.22 * Math.sin(v * 7 + j) + .10 * Math.sin(v * 22 + t + j)), y];
        });
        ctx.lineWidth = Math.max(.75, r * .011);
        ctx.strokeStyle = rgba(c[(j + 1) % 5], .62);
        ctx.stroke();
        ctx.restore();
      }
      ctx.restore();
      drawGlassRim(ctx, r, c, .55);
      return;
    }
    for (let j = 0; j < 9; j++) {
      const h = r * (.088 + j * .006);
      const roll = id === 'iridescence' ? .76 * j + t * .16 : id === 'aurora' ? Math.PI * .47 + t * .10 : t * .18 + j * .064;
      ctx.save();
      ctx.rotate(roll);
      trace(ctx, 92, i => {
        const x = (i - .5) * 2 * r;
        const segment = fractured ? Math.round(i * 16) / 16 : i;
        const y = r * ((j - 4) * .14 + .13 * Math.sin((segment - .5) * 2 * (3 + j * .34) + t + j * .6) * (1 + low[2]) +
          (fractured ? .105 : .030) * Math.sin((segment - .5) * 2 * (10 + j) + t * .57 + j * 1.9));
        return [x, y];
      });
      ctx.lineWidth = Math.max(.75, id === 'iridescence' || metal ? h : h * (id === 'aurora' ? .55 : .24));
      const fill = ctx.createLinearGradient(-r, -r, r, r);
      fill.addColorStop(0, rgba(c[j % 5], .15));
      fill.addColorStop(.5, rgba(c[(j + 2) % 5], fractured ? .92 : .74));
      fill.addColorStop(1, rgba(c[4], .46));
      ctx.strokeStyle = fill;
      ctx.stroke();
      ctx.restore();
    }
    ctx.restore();
    drawGlassRim(ctx, r * (id === 'ocean' ? .95 : 1), c, metal ? .82 : .64);
  }

  function canvasOrb(ctx, state, size, seed) {
    const r = size * state.radius * .5;
    for (const { id, weight } of state.layers) {
      ctx.save();
      const form = state.morph?.[id] || [0, 0, 0, 0];
      const kick = state.kickElastic || 0;
      ctx.scale((1 + .17 * form[0]) * (1 + kick * .08), (1 - .16 * form[1]) * (1 - kick * .08));
      ctx.rotate(.28 * form[2]);
      ctx.globalAlpha = clamp(weight * state.opacity);
      draw(ctx, id, state, r, seed);
      ctx.restore();
    }
  }

  window.HearShapeCanvasOrb = canvasOrb;
})();
