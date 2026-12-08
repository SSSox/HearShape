/* MilkDrop / Butterchurn-inspired procedural per-pixel warp & feedback engine (100% original GLSL). */
(() => {
  'use strict';

  const { clamp, lerp } = window.HearShapeVisualPresets;

  // Curated original MilkDrop-style presets with smooth parameter morphing (Butterchurn-like blending)
  // [id, label, zoom, rot, swirl, kaleid, waveAmp, tunnel, decay, shapeMode]
  const presetTable = [
    ['cosmic_warp', 'Cosmic Warp', 1.032, .016, .28, 0, .42, .35, .935, 0],
    ['acid_kaleidoscope', 'Acid Kaleidoscope', 1.024, .022, .18, 6, .52, .22, .925, 1],
    ['hyper_tunnel', 'Hyper Tunnel', 1.055, -.018, .44, 0, .38, .85, .942, 2],
    ['liquid_mandala', 'Liquid Mandala', 1.018, .012, -.32, 8, .48, .15, .938, 1],
    ['neon_geiss', 'Neon Geiss', 1.040, .008, .14, 0, .68, .48, .945, 0],
    ['solar_flare', 'Solar Flare', 1.036, -.024, .52, 4, .46, .62, .930, 2],
    ['fractal_feedback', 'Fractal Feedback', 1.028, .026, -.40, 5, .44, .40, .934, 1],
    ['aurora_drift', 'Aurora Drift', 1.016, .009, .24, 0, .54, .18, .948, 0],
  ];

  const presets = Object.fromEntries(presetTable.map(([id, label, zoom, rot, swirl, kaleid, waveAmp, tunnel, decay, shapeMode]) => [
    id, { id, label, zoom, rot, swirl, kaleid, waveAmp, tunnel, decay, shapeMode },
  ]));
  const presetIds = presetTable.map(([id]) => id);
  const presetLabels = [['auto', 'Auto (VJ)'], ...presetTable.map(([id, label]) => [id, label])];

  const warpFragment = `
    precision highp float;
    varying vec2 vPos;
    uniform sampler2D uPrev, uSpectrum, uWave;
    uniform vec2 uAspect;
    uniform vec3 uA, uB, uC, uD, uE;
    uniform vec4 uWarp1; // zoom, rot, swirl, kaleid
    uniform vec4 uWarp2; // waveAmp, tunnel, decay, shapeMode
    uniform vec4 uAudio; // time, sub, bass, mid
    uniform vec4 uAudio2; // high, beat, radius, range

    const float TAU = 6.2831853;
    mat2 rot2(float a){ float s = sin(a), c = cos(a); return mat2(c, s, -s, c); }
    vec3 pal(float t){
      t = clamp(t, 0., 1.);
      if (t < .5) return mix(mix(uA, uD, smoothstep(0., .25, t)), uB, smoothstep(.25, .5, t));
      return mix(mix(uB, uE, smoothstep(.5, .75, t)), uC, smoothstep(.75, 1., t));
    }

    void main() {
      vec2 uv = vPos * .5 + .5;
      float t = uAudio.x;
      float sub = uAudio.y, bass = uAudio.z, mid = uAudio.w;
      float hi = uAudio2.x, beat = uAudio2.y, orbRad = uAudio2.z, range = uAudio2.w;

      // Normalized aspect-correct coordinates centered on the orb
      vec2 p = vPos * uAspect / max(.2, orbRad);
      float r = length(p);
      float a = atan(p.y, p.x);

      // Optional MilkDrop kaleidoscope symmetry fold
      vec2 q = p;
      if (uWarp1.w > .5) {
        float seg = TAU / max(3., floor(uWarp1.w + .5));
        float fa = abs(mod(a + t * .12, seg) - seg * .5);
        q = vec2(cos(fa), sin(fa)) * r;
      }

      // Per-pixel feedback warp equation (zoom + rotation + radial swirl + tunnel pull + sinusoidal ripple)
      float zoom = uWarp1.x + bass * .028 + beat * .022;
      float angle = uWarp1.y + uWarp1.z * .045 * (1. - smoothstep(0., 1.3, r)) + sin(r * 4. - t * 1.1) * .014;
      vec2 warped = rot2(angle) * (vPos / zoom);
      // Tunnel radial pull
      float pull = uWarp2.y * .018 * (1. / max(.28, r + .25));
      warped -= normalize(vPos + 1e-4) * pull * (.6 + .8 * sub);
      // Organic sine-wave liquid warp
      warped += vec2(sin(vPos.y * 5.2 + t * 1.4), cos(vPos.x * 5.2 - t * 1.2)) * .0065 * (.5 + mid);

      vec2 sampleUV = clamp(warped * .5 + .5, .001, .999);
      // Chromatic feedback trailing (subtle RGB radial shear creates rich MilkDrop rainbows)
      vec2 shear = (warped - vPos) * .35;
      vec4 prevR = texture2D(uPrev, clamp(sampleUV + shear, .001, .999));
      vec4 prevG = texture2D(uPrev, sampleUV);
      vec4 prevB = texture2D(uPrev, clamp(sampleUV - shear, .001, .999));
      vec3 trail = vec3(prevR.r, prevG.g, prevB.b) * uWarp2.z;
      // Soft energy ceiling prevents infinite feedback accumulation from blowing out to white over long songs
      float tPeak = max(trail.r, max(trail.g, trail.b)) * range;
      trail *= 1. / (1. + .28 * tPeak);
      float trailA = prevG.a * uWarp2.z;

      // Inject fresh audio-reactive MilkDrop waveform & procedural spectrum ring into feedback buffer
      float dial = .5 + .5 * sin(a * 2. + t * .25);
      float spec = texture2D(uSpectrum, vec2(dial, .5)).r;
      float waveSample = texture2D(uWave, vec2(clamp(q.x * .42 + .5, 0., 1.), .5)).r * 2. - 1.;

      vec3 inject = vec3(0.);
      float mode = uWarp2.w;

      // 1. Vivid multi-ribbon oscilloscope & plasma mandala swirl
      float waveY = q.y - waveSample * (.28 + uWarp2.x * .46 * (.5 + mid)) - .09 * sin(q.x * 5. + t * 1.8);
      float waveLine = exp(-waveY * waveY * 145.) * (1. - smoothstep(.78, 1.05, abs(q.x)));
      float waveGlow = exp(-waveY * waveY * 22.) * .22 * (1. - smoothstep(.82, 1.08, abs(q.x)));
      vec3 waveCol = pal(fract(.15 + q.x * .35 + t * .08));
      inject += mix(waveCol, vec3(1.15, 1.10, 1.20), .32) * waveLine * (.52 + .35 * beat) + waveCol * waveGlow;

      // 2. Polar kaleidoscope spectrum petals / tunnel plasma ribbons
      float petals = sin(a * (4. + floor(mode * 2.)) + r * 6.5 - t * 1.5);
      float swirlBand = exp(-pow(abs(petals) - .35, 2.) * 32.) * (1. - smoothstep(.75, 1.05, r));
      float ringR = .50 + .24 * spec + .10 * sin(a * (3. + floor(mode * 2.)) + t * 1.3) + .08 * sub;
      float ringLine = exp(-pow((r - ringR) / (.022 + .016 * hi), 2.));
      float ringHalo = exp(-pow((r - ringR) / .10, 2.)) * .20;
      vec3 ringCol = pal(fract(.55 + .38 * sin(a + t * .32 + r * 1.8)));
      inject += ringCol * (ringLine * (.55 + .40 * spec) + ringHalo + swirlBand * .26);

      // 3. Radiant center core pulse
      float core = exp(-r * r * (12. - 3. * beat)) * (.28 + .42 * beat + .22 * sub);
      inject += mix(uE, uD, .45) * core;

      // OBS-safe radial portal envelope: smoothly fades to 0 before reaching the bounding box!
      float portal = 1. - smoothstep(.86, 1.14, r);
      float boxFade = smoothstep(0., .06, min(min(uv.x, 1. - uv.x), min(uv.y, 1. - uv.y)));
      float mask = portal * boxFade;

      vec3 outCol = (trail + inject / range) * mask;
      float lum = max(outCol.r, max(outCol.g, outCol.b)) * range;
      float outA = clamp(max(trailA * mask, 1. - exp(-lum * 1.05)), 0., 1.) * mask;
      gl_FragColor = vec4(outCol, outA);
    }
  `;

  const blitFragment = `
    precision mediump float;
    varying vec2 vPos;
    uniform sampler2D uSource;
    uniform float uWeight;
    void main() {
      gl_FragColor = texture2D(uSource, vPos * .5 + .5) * uWeight;
    }
  `;

  class OrbMilkdrop {
    constructor(renderer, createTexture, compile) {
      this.renderer = renderer;
      this.gl = renderer.gl;
      this.texture = createTexture;
      this.compile = compile;
      this.buffers = null;
      this.index = 0;
      this.warpProg = null;
      this.blitProg = null;
      this.current = { ...presets.cosmic_warp };
      this.targetId = 'cosmic_warp';
      this.lastAutoSwitch = 0;
    }

    ensure(width, height, type, internalFormat, detail = .7, customScale = null) {
      const scale = clamp(customScale || (detail > .82 ? .96 : detail > .5 ? .82 : .60), .45, 1.0);
      const w = Math.max(2, Math.round(width * scale));
      const h = Math.max(2, Math.round(height * scale));
      if (this.buffers && this.buffers[0].width === w && this.buffers[0].height === h) return;
      this.free();
      const make = () => {
        const gl = this.gl;
        const image = this.texture(gl, gl.RGBA, w, h, null, type, internalFormat);
        const target = gl.createFramebuffer();
        gl.bindFramebuffer(gl.FRAMEBUFFER, target);
        gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, image, 0);
        gl.viewport(0, 0, w, h);
        gl.clear(gl.COLOR_BUFFER_BIT);
        return { image, target, width: w, height: h };
      };
      this.buffers = [make(), make()];
    }

    selectPreset(state) {
      const wanted = state.milkdropPreset || 'auto';
      if (wanted !== 'auto' && presets[wanted]) {
        this.targetId = wanted;
      } else {
        // Auto-select MilkDrop preset from musical energy/mood & cycle on section shifts
        const now = state.time;
        const phrasePeak = (state.phrase?.[1] || 0) > .58 || (state.phrase?.[3] || 0) > .94;
        if (now - this.lastAutoSwitch > (phrasePeak ? 12 : 24)) {
          this.lastAutoSwitch = now;
          const idx = Math.floor(Math.abs(Math.sin(now * .37 + (state.low?.[0] || 0) * 5) * 100)) % presetIds.length;
          this.targetId = presetIds[idx];
        }
      }
      const target = presets[this.targetId] || presets.cosmic_warp;
      const rate = state.reduced ? .015 : .035;
      for (const k of ['zoom', 'rot', 'swirl', 'kaleid', 'waveAmp', 'tunnel', 'decay', 'shapeMode']) {
        this.current[k] = lerp(this.current[k], target[k], rate);
      }
    }

    draw(destinationFBO, width, height, state, weight, lighting) {
      const gl = this.gl;
      this.ensure(width, height, lighting.type, lighting.internalFormat, state.detail, state.qualityMeta?.milkdropScale);
      this.selectPreset(state);
      this.warpProg ??= this.compile(gl, window.HearShapeOrbShaders.vertex, warpFragment);
      this.blitProg ??= this.compile(gl, window.HearShapeOrbShaders.vertex, blitFragment);

      const prev = this.buffers[this.index];
      this.index = 1 - this.index;
      const next = this.buffers[this.index];
      const pass = this.warpProg;
      const { uniforms: u } = pass;

      gl.disable(gl.BLEND);
      gl.bindFramebuffer(gl.FRAMEBUFFER, next.target);
      gl.viewport(0, 0, next.width, next.height);
      gl.useProgram(pass.program);

      lighting.bindTexture(4, prev.image);
      gl.uniform1i(u.uPrev, 4);
      gl.uniform1i(u.uSpectrum, 0);
      gl.uniform1i(u.uWave, 1);
      const min = Math.min(width, height);
      gl.uniform2f(u.uAspect, width / min, height / min);

      const styleId = state.layers?.[0]?.id || 'liquid';
      const colors = state.colors[styleId];
      gl.uniform3fv(u.uA, colors[0]);
      gl.uniform3fv(u.uB, colors[2]);
      gl.uniform3fv(u.uC, colors[4]);
      gl.uniform3fv(u.uD, colors[1]);
      gl.uniform3fv(u.uE, colors[3]);

      const c = this.current;
      const motionScale = state.reduced ? .35 : 1;
      gl.uniform4f(u.uWarp1, 1 + (c.zoom - 1) * motionScale, c.rot * motionScale, c.swirl * motionScale, c.kaleid);
      gl.uniform4f(u.uWarp2, c.waveAmp, c.tunnel * motionScale, clamp(c.decay + (state.audioFX?.[0] || 0) * .03, .85, .972), c.shapeMode);
      gl.uniform4f(u.uAudio, state.time, state.low[0], state.low[1], state.low[3]);
      gl.uniform4f(u.uAudio2, state.high[0], state.hits[0], state.radius, lighting.range);
      this.renderer.drawQuad(pass);

      // Composite into main scene FBO with premultiplied blending
      gl.bindFramebuffer(gl.FRAMEBUFFER, destinationFBO);
      gl.viewport(0, 0, width, height);
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      const blit = this.blitProg;
      gl.useProgram(blit.program);
      lighting.bindTexture(4, next.image);
      gl.uniform1i(blit.uniforms.uSource, 4);
      gl.uniform1f(blit.uniforms.uWeight, weight);
      this.renderer.drawQuad(blit);
    }

    free() {
      for (const item of this.buffers || []) {
        this.gl.deleteTexture(item.image);
        this.gl.deleteFramebuffer(item.target);
      }
      this.buffers = null;
    }

    dispose() {
      this.free();
      if (this.warpProg) this.gl.deleteProgram(this.warpProg.program);
      if (this.blitProg) this.gl.deleteProgram(this.blitProg.program);
    }
  }

  window.HearShapeOrbMilkdrop = OrbMilkdrop;
  window.HearShapeMilkdropPresets = presetLabels;
})();
