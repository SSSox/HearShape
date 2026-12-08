(() => {
  'use strict';

  const { clamp } = window.HearShapeVisualPresets;
  const shader = window.HearShapeOrbShaders;

  // Vorticity-confined 2D fluid simulation: RG = signed velocity, B = transported energy dye, A = curl energy.
  const fluid = `
    precision highp float;
    varying vec2 vPos;
    uniform sampler2D uPrevious;
    uniform vec4 uFlow;   // time, dt, flux, synth
    uniform vec4 uForces; // bass, pan, distortion, sub
    uniform vec2 uTexel;
    vec2 vel(vec2 uv){ return (texture2D(uPrevious, clamp(uv,.002,.998)).rg - .5) * 2.; }
    float curlAt(vec2 uv){
      float l = vel(uv - vec2(uTexel.x,0.)).y;
      float r = vel(uv + vec2(uTexel.x,0.)).y;
      float b = vel(uv - vec2(0.,uTexel.y)).x;
      float t = vel(uv + vec2(0.,uTexel.y)).x;
      return (r - l) - (t - b);
    }
    void main(){
      vec2 uv = vPos * .5 + .5;
      float t = uFlow.x, dt = uFlow.y;
      vec2 v = vel(uv);
      // Midpoint semi-Lagrangian backtrace for crisp swirls
      vec2 midUV = clamp(uv - v * dt * .21, .002, .998);
      vec2 vMid = vel(midUV);
      vec3 back = texture2D(uPrevious, clamp(uv - vMid * dt * .40, .002, .998)).rgb;
      // Vorticity confinement keeps small eddies alive
      float cL = abs(curlAt(uv - vec2(uTexel.x,0.)));
      float cR = abs(curlAt(uv + vec2(uTexel.x,0.)));
      float cB = abs(curlAt(uv - vec2(0.,uTexel.y)));
      float cT = abs(curlAt(uv + vec2(0.,uTexel.y)));
      float cC = curlAt(uv);
      vec2 grad = vec2(cR - cL, cT - cB);
      vec2 vort = vec2(grad.y, -grad.x) / (length(grad) + .0015) * cC * (.34 + .45 * uForces.z);
      // Dual counter-rotating orbital emitters + radial bass pulse + stereo pan drift
      vec2 c1 = .5 + vec2(.24 * sin(t * .67), .21 * cos(t * .49));
      vec2 c2 = .5 + vec2(-.22 * cos(t * .53), .23 * sin(t * .71));
      vec2 d1 = uv - c1, d2 = uv - c2, dc = uv - .5;
      vec2 swirl = vec2(-d1.y, d1.x) * exp(-dot(d1,d1) * 22.) * (.72 + uFlow.z * 1.45 + uFlow.w * 1.2)
                 + vec2(d2.y, -d2.x) * exp(-dot(d2,d2) * 20.) * (.55 + uForces.x * 1.15);
      vec2 radial = normalize(dc + 1e-4) * exp(-dot(dc,dc) * 14.) * (uForces.w * .65 - .12);
      vec2 turb = vec2(sin(uv.y * 28. + t * 4.2), cos(uv.x * 28. - t * 3.7)) * uForces.z * .55;
      vec2 next = (back.rg - .5) * 2. * exp(-dt * 1.55)
                + (swirl + vort + radial + turb + vec2(uForces.y * .22, 0.)) * dt * 2.35;
      float emitter = exp(-dot(d1,d1) * 190.) + .78 * exp(-dot(d2,d2) * 160.) + .45 * exp(-dot(dc,dc) * 85.) * uForces.w;
      float edge = smoothstep(0., .12, min(min(uv.x, 1. - uv.x), min(uv.y, 1. - uv.y)));
      float dye = clamp((back.b * exp(-dt * .74) + emitter * dt * (.52 + uFlow.w * 3.6 + uForces.x * 1.4)) * edge, 0., 1.);
      gl_FragColor = vec4(.5 + .47 * clamp(next * edge, -1., 1.), dye, clamp(abs(cC) * .5, 0., 1.));
    }
  `;

  // Advected energy feedback shader for luminous motion trails driven by fluid velocity and reverb.
  const feedback = `
    precision highp float;
    varying vec2 vPos;
    uniform sampler2D uScene, uPrevious, uFluid;
    uniform vec4 uFeedback; // dt, decay, injectStrength, range
    uniform vec2 uDrawAspect;
    void main(){
      vec2 uv = vPos * .5 + .5;
      vec2 flow = (texture2D(uFluid, uv).rg - .5) * 2.;
      vec2 radial = (uv - .5);
      vec2 swirl = vec2(-radial.y, radial.x) * .014;
      vec2 offset = (radial * .028 + flow * .042 + swirl) * uFeedback.x * 1.65;
      vec4 old = texture2D(uPrevious, clamp(uv - offset, .001, .999)) * uFeedback.y;
      vec4 current = texture2D(uScene, uv);
      float signal = max(current.r, max(current.g, current.b)) * uFeedback.w;
      float highlights = smoothstep(.42, 1.48, signal) * uFeedback.z;
      // Soft radial fade prevents any rectangular edge clipping in OBS
      float inside = 1. - smoothstep(.88, 1.32, length(vPos * uDrawAspect));
      float edgeBox = smoothstep(0., .08, min(min(uv.x, 1. - uv.x), min(uv.y, 1. - uv.y)));
      vec3 color = max(old.rgb * .985, current.rgb * highlights);
      float alpha = max(old.a * .985, current.a * highlights);
      gl_FragColor = vec4(color, alpha) * inside * edgeBox;
    }
  `;

  // Selective HDR bloom extract with soft-knee threshold preserving vivid color saturation.
  const bloomExtract = `
    precision highp float;
    varying vec2 vPos;
    uniform sampler2D uScene;
    uniform vec2 uPixel;
    uniform vec4 uParams; // range, threshold, knee, radialFade
    float luma(vec3 c){ return max(c.r, max(c.g, c.b)); }
    vec3 sampleClean(vec2 uv){
      vec4 t = texture2D(uScene, clamp(uv, .001, .999));
      vec3 c = max(vec3(0.), t.rgb * uParams.x);
      float br = luma(c);
      float rq = clamp(br - uParams.y + uParams.z, 0., 2. * uParams.z);
      float weight = (rq * rq) / (4. * uParams.z + 1e-4);
      float contrib = max(weight, br - uParams.y) / max(br, 1e-4);
      return c * clamp(contrib, 0., 1.8) / uParams.x;
    }
    void main(){
      vec2 uv = vPos * .5 + .5;
      // 4-tap box prefilter kills single-pixel firefly shimmering
      vec3 sum = (sampleClean(uv + uPixel * vec2(-.5,-.5))
                + sampleClean(uv + uPixel * vec2( .5,-.5))
                + sampleClean(uv + uPixel * vec2(-.5, .5))
                + sampleClean(uv + uPixel * vec2( .5, .5))) * .25;
      // Edge-safe attenuation for transparent OBS compositing
      float edge = smoothstep(0., .06, min(min(uv.x, 1. - uv.x), min(uv.y, 1. - uv.y)));
      float a = clamp(luma(sum * uParams.x), 0., 1.);
      gl_FragColor = vec4(sum * edge, a * edge);
    }
  `;

  // Separable 9-tap Gaussian blur pass (smooth wide bloom with minimal GPU cost).
  const blur = `
    precision highp float;
    varying vec2 vPos;
    uniform sampler2D uSource;
    uniform vec2 uDirection;
    void main(){
      vec2 uv = vPos * .5 + .5;
      vec4 sum = texture2D(uSource, uv) * .227027;
      sum += (texture2D(uSource, clamp(uv + uDirection * 1.384615, .001, .999))
            + texture2D(uSource, clamp(uv - uDirection * 1.384615, .001, .999))) * .316216;
      sum += (texture2D(uSource, clamp(uv + uDirection * 3.230769, .001, .999))
            + texture2D(uSource, clamp(uv - uDirection * 3.230769, .001, .999))) * .070270;
      float edge = smoothstep(0., .03, min(min(uv.x, 1. - uv.x), min(uv.y, 1. - uv.y)));
      gl_FragColor = sum * edge;
    }
  `;

  // Final cinematic compositor: FXAA edge smoothing, hex Depth-of-Field, multi-level selective bloom,
  // volumetric god-rays & spatial fog, distortion micro-dispersion, ACES filmic tone mapping,
  // animated organic film grain, interleaved gradient noise dithering, and strict OBS premultiplied alpha.
  const post = `
    precision highp float;
    varying vec2 vPos;
    uniform sampler2D uScene, uHistory, uBloom1, uBloom2, uBloom3;
    uniform vec2 uPixel;
    uniform vec4 uDisplay; // bloomStrength, exposure, opacity, storageRange
    uniform vec4 uPost;    // historyMix, detail, dofStrength, grainOn
    uniform vec4 uAtmos;   // time, volumetricStrength, fogStrength, distortion
    uniform vec3 uFogTint;

    float energy(vec3 c){ return max(c.r, max(c.g, c.b)); }

    // ACES Filmic Tone Mapping (fitted Narkowicz curve with luminous highlight roll-off)
    vec3 aces(vec3 x){
      x = max(vec3(0.), x);
      return clamp((x * (2.51 * x + .03)) / (x * (2.43 * x + .59) + .14), 0., 1.);
    }

    // Interleaved Gradient Noise (Jimenez) for banding-free dithering
    float ign(vec2 p){
      return fract(52.9829189 * fract(dot(p, vec2(.06711056, .00583715))));
    }

    void main(){
      vec2 uv = vPos * .5 + .5;
      float edgeBox = smoothstep(0., .035, min(min(uv.x, 1. - uv.x), min(uv.y, 1. - uv.y)));

      // Subtle radial chromatic dispersion during heavy audio distortion
      vec4 c;
      if (uAtmos.w > .05 && uPost.y > .35) {
        vec2 shift = (uv - .5) * uAtmos.w * .009;
        vec4 cR = texture2D(uScene, clamp(uv + shift, .001, .999));
        vec4 cG = texture2D(uScene, uv);
        vec4 cB = texture2D(uScene, clamp(uv - shift, .001, .999));
        c = vec4(cR.r, cG.g, cB.b, max(cG.a, .5 * (cR.a + cB.a)));
      } else {
        c = texture2D(uScene, uv);
      }

      // Edge-aware multi-tap anti-aliasing + gentle clarity sharpen on high-resolution profiles
      if (uPost.y > .28) {
        vec4 n1 = texture2D(uScene, clamp(uv + uPixel * vec2( .70, .35), .001, .999));
        vec4 n2 = texture2D(uScene, clamp(uv + uPixel * vec2(-.35, .70), .001, .999));
        vec4 n3 = texture2D(uScene, clamp(uv - uPixel * vec2( .70, .35), .001, .999));
        vec4 n4 = texture2D(uScene, clamp(uv - uPixel * vec2(-.35, .70), .001, .999));
        vec4 avg = (n1 + n2 + n3 + n4) * .25;
        float alphaEdge = abs(c.a - avg.a);
        float lumEdge = abs(energy(c.rgb) - energy(avg.rgb));
        float aaWeight = clamp(smoothstep(.010, .20, alphaEdge) * .56 + smoothstep(.07, .34, lumEdge) * .26, 0., .62);
        vec4 smoothed = mix(c, avg, aaWeight);
        // Subtle contrast-adaptive unsharp mask inside solid/translucent body (never introduces dark fringes)
        float sharpGain = smoothstep(.65, 1.0, uPost.y) * .16 * (1. - clamp(alphaEdge * 3.5, 0., 1.));
        vec3 crispRgb = max(vec3(0.), smoothed.rgb + (smoothed.rgb - avg.rgb) * sharpGain);
        c = vec4(crispRgb, smoothed.a);
      }

      vec3 radiance = c.rgb * uDisplay.w;

      // Photographic 6-tap hexagonal Depth of Field on translucent/peripheral focus planes
      if (uPost.z > .02 && uPost.y > .45 && c.a > .05) {
        float distFromFocus = clamp((1. - smoothstep(.20, .82, c.a)) * .68 + smoothstep(.62, 1.15, length(vPos)) * .45, 0., 1.);
        float coc = distFromFocus * uPost.z;
        if (coc > .04) {
          float rad = 1.45 + coc * 2.2;
          vec3 bokeh = vec3(0.);
          bokeh += texture2D(uScene, clamp(uv + uPixel * vec2( 1.0,  0.0) * rad, .001, .999)).rgb;
          bokeh += texture2D(uScene, clamp(uv + uPixel * vec2(-1.0,  0.0) * rad, .001, .999)).rgb;
          bokeh += texture2D(uScene, clamp(uv + uPixel * vec2( .5,  .866) * rad, .001, .999)).rgb;
          bokeh += texture2D(uScene, clamp(uv + uPixel * vec2(-.5,  .866) * rad, .001, .999)).rgb;
          bokeh += texture2D(uScene, clamp(uv + uPixel * vec2( .5, -.866) * rad, .001, .999)).rgb;
          bokeh += texture2D(uScene, clamp(uv + uPixel * vec2(-.5, -.866) * rad, .001, .999)).rgb;
          radiance = mix(radiance, (bokeh / 6.) * uDisplay.w, coc * .42);
        }
      }

      // Multi-scale pyramid selective bloom (tight + mid + wide silky halo, balanced against white-out)
      vec3 bloomAccum = vec3(0.);
      if (uDisplay.x > .001) {
        vec3 b1 = texture2D(uBloom1, uv).rgb * uDisplay.w;
        vec3 b2 = texture2D(uBloom2, uv).rgb * uDisplay.w;
        vec3 b3 = texture2D(uBloom3, uv).rgb * uDisplay.w;
        bloomAccum = (b1 * .36 + b2 * .44 + b3 * .52) * uDisplay.x * edgeBox;
        radiance += bloomAccum;
      }

      // Volumetric radial light shafts (god rays) & spatial fog scattering
      vec3 volAccum = vec3(0.);
      if (uAtmos.y > .01 && uPost.y > .38) {
        vec2 center = vec2(.5);
        vec2 stepRay = (uv - center) * .065;
        vec2 sampleUV = uv;
        float decay = 1.;
        float jitter = ign(gl_FragCoord.xy + fract(uAtmos.x) * 37.);
        sampleUV -= stepRay * jitter;
        for (int i = 0; i < 6; i++) {
          if (i >= 4 && uPost.y < .65) break;
          sampleUV -= stepRay;
          vec3 s = texture2D(uBloom2, clamp(sampleUV, .002, .998)).rgb * uDisplay.w;
          volAccum += s * decay;
          decay *= .79;
        }
        float radialFade = (1. - smoothstep(.55, 1.02, length(vPos))) * edgeBox;
        volAccum *= (.115 * uAtmos.y * radialFade);
        radiance += volAccum;
      }

      // Spatial volumetric fog halo around the luminous core
      if (uAtmos.z > .01) {
        float r = length(vPos);
        float fogShell = exp(-r * r * 3.1) * (1. - smoothstep(.62, .99, r)) * edgeBox;
        float mist = .72 + .28 * sin(vPos.x * 4.5 + uAtmos.x * .42) * cos(vPos.y * 4.2 - uAtmos.x * .35);
        vec3 fogCol = uFogTint * fogShell * mist * uAtmos.z * .26;
        radiance += fogCol;
        volAccum += fogCol;
      }

      // Advected feedback motion trails
      vec3 histAccum = vec3(0.);
      if (uPost.x > .01) {
        histAccum = texture2D(uHistory, uv).rgb * uDisplay.w * uPost.x * edgeBox;
        radiance += histAccum;
      }

      // Soft-shoulder HDR energy governor prevents white-out when multiple extreme settings stack
      float peakRad = energy(radiance);
      if (peakRad > 2.2) {
        radiance *= (2.2 + log(1. + (peakRad - 2.2) * .85)) / peakRad;
      }

      // Hybrid saturation-preserving filmic tone mapping: keeps jewel hues vivid instead of milky grey-white!
      vec3 exposed = radiance * uDisplay.y;
      vec3 acesCol = aces(exposed);
      float lumIn = max(1e-4, dot(exposed, vec3(.2126, .7152, .0722)));
      float lumOut = (lumIn * (1. + lumIn * .16)) / (1. + lumIn * 1.05);
      vec3 satPreserved = clamp(exposed * (lumOut / lumIn), 0., 1.);
      vec3 mapped = mix(satPreserved, acesCol, .42);
      float lum = dot(mapped, vec3(.2126, .7152, .0722));
      mapped = clamp(mix(vec3(lum), mapped, 1.16), 0., 1.);
      vec3 color = pow(mapped, vec3(.98));

      // Strict OBS premultiplied alpha calculation: additive glow contributes smooth alpha, zero black boxes!
      float glowAlpha = energy(aces((bloomAccum + volAccum + histAccum) * uDisplay.y * 1.15));
      float alpha = clamp(max(c.a, glowAlpha * .96) * edgeBox, 0., 1.);
      // Guarantee premultiplied invariant: color <= alpha
      color = min(color, vec3(alpha));

      // Interleaved-gradient dithering (kills 8-bit banding) + optional animated subtle film grain
      float dither = (ign(gl_FragCoord.xy) - .5) / 255.;
      float grain = uPost.w > .5 ? (ign(gl_FragCoord.xy + fract(uAtmos.x * 13.7) * 251.) - .5) * .016 : 0.;
      color = clamp(color + (dither + grain) * alpha, 0., alpha);

      gl_FragColor = vec4(color, alpha) * uDisplay.z;
    }
  `;

  class OrbLighting {
    constructor(renderer, createTexture, compile) {
      this.renderer = renderer;
      this.gl = renderer.gl;
      this.isWebGL2 = renderer.isWebGL2;
      this.texture = createTexture;
      this.compile = compile;
      this.layers = {};
      this.fluidIndex = this.historyIndex = 0;
      this.lastTime = 0;
      this.fluidOn = false;
      this.historyOn = false;
      this.range = 4;
      this.internalFormat = this.gl.RGBA;
      this.type = this.gl.UNSIGNED_BYTE;
      this.bloomPyramid = null;
      this._detectHDR();
    }

    _detectHDR() {
      const gl = this.gl;
      const tryFormat = (internalFormat, type) => {
        const t = this.texture(gl, gl.RGBA, 4, 4, null, type, internalFormat);
        const fbo = gl.createFramebuffer();
        gl.bindFramebuffer(gl.FRAMEBUFFER, fbo);
        gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, t, 0);
        const ok = gl.checkFramebufferStatus(gl.FRAMEBUFFER) === gl.FRAMEBUFFER_COMPLETE;
        gl.bindFramebuffer(gl.FRAMEBUFFER, null);
        gl.deleteFramebuffer(fbo);
        gl.deleteTexture(t);
        return ok;
      };
      if (this.isWebGL2) {
        if ((gl.getExtension('EXT_color_buffer_float') || gl.getExtension('EXT_color_buffer_half_float'))
            && tryFormat(gl.RGBA16F, gl.HALF_FLOAT)) {
          this.internalFormat = gl.RGBA16F;
          this.type = gl.HALF_FLOAT;
          this.range = 1;
          return;
        }
      } else {
        const half = gl.getExtension('OES_texture_half_float');
        if (half && gl.getExtension('EXT_color_buffer_half_float') && gl.getExtension('OES_texture_half_float_linear')
            && tryFormat(gl.RGBA, half.HALF_FLOAT_OES)) {
          this.internalFormat = gl.RGBA;
          this.type = half.HALF_FLOAT_OES;
          this.range = 1;
          return;
        }
      }
    }

    program(name, fragment) {
      return this.layers[name] ??= this.compile(this.gl, shader.vertex, fragment);
    }

    surface(width, height, type = this.gl.UNSIGNED_BYTE, internalFormat = this.gl.RGBA) {
      const { gl } = this;
      const image = this.texture(gl, gl.RGBA, width, height, null, type, internalFormat);
      const target = gl.createFramebuffer();
      gl.bindFramebuffer(gl.FRAMEBUFFER, target);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, image, 0);
      gl.viewport(0, 0, width, height);
      gl.clear(gl.COLOR_BUFFER_BIT);
      return { image, target, width, height };
    }

    free(items) {
      for (const { image, target } of items || []) {
        this.gl.deleteTexture(image);
        this.gl.deleteFramebuffer(target);
      }
    }

    bindTexture(unit, image) {
      const gl = this.gl;
      gl.activeTexture(gl.TEXTURE0 + unit);
      gl.bindTexture(gl.TEXTURE_2D, image);
    }

    updateFluid(state) {
      const gl = this.gl;
      const now = performance.now();
      this.dt = this.lastTime ? clamp((now - this.lastTime) / 1000, .006, .05) : 1 / 60;
      this.lastTime = now;
      this.fluidOn = state.detail > .38 && !state.reduced && (state.instrument?.[2] > .08 || state.layers.some(({ id }) =>
        ['liquid', 'iridescence', 'nebula', 'aurora', 'plasma', 'metal', 'ocean', 'vortex', 'bio', 'stardust', 'particles'].includes(id)));
      if (!this.fluidOn) return;
      const size = state.qualityMeta?.fluidSize || (state.detail > .85 ? 224 : state.detail > .6 ? 160 : 96);
      if (this.fluid?.[0].width !== size) {
        this.free(this.fluid);
        gl.activeTexture(gl.TEXTURE2);
        this.fluid = [this.surface(size, size), this.surface(size, size)];
        for (const layer of this.fluid) {
          gl.bindFramebuffer(gl.FRAMEBUFFER, layer.target);
          gl.clearColor(.5, .5, 0, 1);
          gl.clear(gl.COLOR_BUFFER_BIT);
        }
        gl.clearColor(0, 0, 0, 0);
      }
      const prior = this.fluid[this.fluidIndex];
      this.fluidIndex = 1 - this.fluidIndex;
      const next = this.fluid[this.fluidIndex];
      const pass = this.program('fluid', fluid);
      gl.bindFramebuffer(gl.FRAMEBUFFER, next.target);
      gl.viewport(0, 0, size, size);
      gl.useProgram(pass.program);
      this.bindTexture(2, prior.image);
      gl.uniform1i(pass.uniforms.uPrevious, 2);
      gl.uniform2f(pass.uniforms.uTexel, 1 / size, 1 / size);
      gl.uniform4f(pass.uniforms.uFlow, state.time, this.dt, state.high[1], state.instrument?.[2] || 0);
      gl.uniform4f(pass.uniforms.uForces, state.low[1], state.spatial?.[0] || 0, state.spatial?.[3] || 0, state.low[0]);
      this.renderer.drawQuad(pass);
    }

    bindFluid() {
      this.bindTexture(2, this.fluidOn ? this.fluid[this.fluidIndex].image : null);
    }

    ensureBloom(width, height, bloomScale = .5) {
      const s = clamp(bloomScale || .5, .35, .7);
      const w1 = Math.max(2, Math.round(width * s));
      const h1 = Math.max(2, Math.round(height * s));
      if (this.bloomPyramid && this.bloomPyramid[0].width === w1 && this.bloomPyramid[0].height === h1) return;
      this.free(this.bloomPyramid);
      const w2 = Math.max(2, Math.round(w1 * .5));
      const h2 = Math.max(2, Math.round(h1 * .5));
      const w3 = Math.max(2, Math.round(w2 * .5));
      const h3 = Math.max(2, Math.round(h2 * .5));
      const t = this.type, f = this.internalFormat;
      this.bloomPyramid = [
        this.surface(w1, h1, t, f), this.surface(w1, h1, t, f),
        this.surface(w2, h2, t, f), this.surface(w2, h2, t, f),
        this.surface(w3, h3, t, f), this.surface(w3, h3, t, f),
      ];
    }

    runBlur(source, temp, dest, radius = 1) {
      const gl = this.gl;
      const pass = this.program('blur', blur);
      gl.useProgram(pass.program);
      // Horizontal
      gl.bindFramebuffer(gl.FRAMEBUFFER, temp.target);
      gl.viewport(0, 0, temp.width, temp.height);
      this.bindTexture(4, source.image);
      gl.uniform1i(pass.uniforms.uSource, 4);
      gl.uniform2f(pass.uniforms.uDirection, radius / temp.width, 0);
      this.renderer.drawQuad(pass);
      // Vertical
      gl.bindFramebuffer(gl.FRAMEBUFFER, dest.target);
      gl.viewport(0, 0, dest.width, dest.height);
      this.bindTexture(4, temp.image);
      gl.uniform2f(pass.uniforms.uDirection, 0, radius / dest.height);
      this.renderer.drawQuad(pass);
    }

    updateBloom(scene, width, height, state) {
      if (!(state.bloom > .001)) return false;
      const gl = this.gl;
      this.ensureBloom(width, height, state.qualityMeta?.bloomScale || .5);
      const [b1a, b1b, b2a, b2b, b3a, b3b] = this.bloomPyramid;
      // Extract selective highlights into b1a
      const extract = this.program('bloomExtract', bloomExtract);
      gl.bindFramebuffer(gl.FRAMEBUFFER, b1a.target);
      gl.viewport(0, 0, b1a.width, b1a.height);
      gl.useProgram(extract.program);
      this.bindTexture(4, scene);
      gl.uniform1i(extract.uniforms.uScene, 4);
      gl.uniform2f(extract.uniforms.uPixel, 1 / width, 1 / height);
      gl.uniform4f(extract.uniforms.uParams, this.range, .56, .34, 1);
      this.renderer.drawQuad(extract);
      // Blur pyramid level 1 (1/2 res)
      this.runBlur(b1a, b1b, b1a, 1.15);
      // Level 2 (1/4 res)
      this.runBlur(b1a, b2b, b2a, 1.35);
      // Level 3 (1/8 res) for silky wide atmospheric halo
      if (state.detail > .42) {
        this.runBlur(b2a, b3b, b3a, 1.55);
      } else {
        gl.bindFramebuffer(gl.FRAMEBUFFER, b3a.target);
        gl.viewport(0, 0, b3a.width, b3a.height);
        gl.clear(gl.COLOR_BUFFER_BIT);
      }
      return true;
    }

    updateHistory(scene, width, height, state) {
      const gl = this.gl;
      const enabled = state.effects?.trails && state.detail > .40 && !state.reduced && state.activity > .03;
      if (!enabled) { this.historyOn = false; return; }
      const histScale = clamp(state.qualityMeta?.historyScale || .78, .45, 1.0);
      const w = Math.max(2, Math.round(width * histScale)), h = Math.max(2, Math.round(height * histScale));
      if (!this.historyOn || this.history[0].width !== w || this.history[0].height !== h) {
        this.free(this.history);
        gl.activeTexture(gl.TEXTURE3);
        this.history = [this.surface(w, h, this.type, this.internalFormat), this.surface(w, h, this.type, this.internalFormat)];
      }
      this.historyOn = true;
      const previous = this.history[this.historyIndex];
      this.historyIndex = 1 - this.historyIndex;
      const next = this.history[this.historyIndex];
      const pass = this.program('feedback', feedback);
      gl.bindFramebuffer(gl.FRAMEBUFFER, next.target);
      gl.viewport(0, 0, w, h);
      gl.useProgram(pass.program);
      this.bindTexture(0, scene);
      this.bindTexture(3, previous.image);
      if (!this.fluidOn) this.bindTexture(2, scene);
      gl.uniform1i(pass.uniforms.uScene, 0);
      gl.uniform1i(pass.uniforms.uFluid, 2);
      gl.uniform1i(pass.uniforms.uPrevious, 3);
      gl.uniform2f(pass.uniforms.uDrawAspect, width / Math.min(width, height), height / Math.min(width, height));
      const reverbBoost = state.audioFX?.[0] || 0;
      const decay = Math.exp(-this.dt / (.26 + 1.15 * reverbBoost));
      gl.uniform4f(pass.uniforms.uFeedback, this.dt, decay, .82, this.range);
      this.renderer.drawQuad(pass);
    }

    composite(scene, width, height, state) {
      const gl = this.gl;
      this.updateHistory(scene, width, height, state);
      const hasBloom = this.updateBloom(scene, width, height, state);
      const pass = this.program('post', post);
      gl.bindFramebuffer(gl.FRAMEBUFFER, null);
      gl.viewport(0, 0, width, height);
      gl.useProgram(pass.program);
      this.bindTexture(0, scene);
      this.bindTexture(3, this.historyOn ? this.history[this.historyIndex].image : scene);
      this.bindTexture(4, hasBloom ? this.bloomPyramid[0].image : scene);
      this.bindTexture(5, hasBloom ? this.bloomPyramid[2].image : scene);
      this.bindTexture(6, hasBloom ? this.bloomPyramid[4].image : scene);
      gl.uniform1i(pass.uniforms.uScene, 0);
      gl.uniform1i(pass.uniforms.uHistory, 3);
      gl.uniform1i(pass.uniforms.uBloom1, 4);
      gl.uniform1i(pass.uniforms.uBloom2, 5);
      gl.uniform1i(pass.uniforms.uBloom3, 6);
      gl.uniform2f(pass.uniforms.uPixel, 1 / width, 1 / height);
      gl.uniform4f(pass.uniforms.uDisplay, hasBloom ? (state.bloom || 0) : 0, Math.max(.05, state.exposure ?? 1), state.opacity ?? 1, this.range);
      const dof = state.detail > .72 ? .72 : state.detail > .48 ? .38 : 0;
      gl.uniform4f(pass.uniforms.uPost, this.historyOn ? .76 : 0, state.detail, dof, state.grain ? 1 : 0);
      const vol = hasBloom && !state.reduced ? clamp(.28 + state.light[2] * .38 + (state.audioFX?.[0] || 0) * .28 + state.hits[0] * .22, 0, .95) : 0;
      const fog = state.effects?.glow ? clamp((.10 + state.light[2] * .44 + (state.audioFX?.[0] || 0) * .20) * (.32 + .68 * state.activity), 0, .78) : 0;
      gl.uniform4f(pass.uniforms.uAtmos, state.time, vol, fog, state.reduced ? 0 : (state.spatial?.[3] || 0));
      gl.uniform3fv(pass.uniforms.uFogTint, state.color || [.45, .55, 1]);
      this.renderer.drawQuad(pass);
    }

    dispose() {
      this.free(this.fluid);
      this.free(this.history);
      this.free(this.bloomPyramid);
      for (const pass of Object.values(this.layers)) this.gl.deleteProgram(pass.program);
    }
  }

  window.HearShapeOrbLighting = OrbLighting;
})();
