/* Cinema-grade ray-space materials. Each returns premultiplied HDR RGBA for the compositor. */
(() => {
  'use strict';

  const vertex = `
    attribute vec2 aPos;
    varying vec2 vPos;
    void main() { vPos = aPos; gl_Position = vec4(aPos, 0., 1.); }
  `;

  const common = `
    precision highp float;
    varying vec2 vPos;
    uniform vec3 uA, uB, uC, uD, uE;
    uniform vec2 uAspect;
    uniform vec4 uShape; // radius, distortion, opacity, crossfade weight
    uniform vec4 uLight; // glow, loudness, ambience, dynamic range
    uniform vec4 uLow;   // sub, bass, low mids, mids
    uniform vec4 uHigh;  // highs, flux, centroid, stereo width
    uniform vec4 uHits;  // beat/kick, onset, transient, pitch
    uniform float uTime, uDetail, uPixelScale, uAccent;
    uniform vec4 uPhrase, uCues, uSpatial, uAudioFX, uMorph;
    uniform vec4 uFinish; // storage range, material family, fluid toggle, elastic kick impulse
    uniform sampler2D uFluid;
    uniform vec3 uInstruments; // piano, guitar, synth
    #define T uTime
    #define TAU 6.2831853

    float sat(float v) { return clamp(v, 0., 1.); }
    float hash(vec3 p) {
      p = fract(p * .1031);
      p += dot(p, p.yzx + 33.33);
      return fract((p.x + p.y) * p.z);
    }
    float noise(vec3 p) {
      vec3 i = floor(p), f = fract(p);
      f = f * f * (3. - 2. * f);
      return mix(
        mix(mix(hash(i), hash(i + vec3(1,0,0)), f.x),
            mix(hash(i + vec3(0,1,0)), hash(i + vec3(1,1,0)), f.x), f.y),
        mix(mix(hash(i + vec3(0,0,1)), hash(i + vec3(1,0,1)), f.x),
            mix(hash(i + vec3(0,1,1)), hash(i + vec3(1,1,1)), f.x), f.y), f.z
      );
    }
    float fbm(vec3 p) {
      float v = .54 * noise(p) + .29 * noise(p * 2.07 + vec3(5.1, -2.3, 3.7));
      if (uDetail > .44) v += .13 * noise(p * 4.19 + vec3(-3.2, 6.4, -1.8));
      if (uDetail > .78) v += .055 * noise(p * 8.31 + vec3(2.1, -5.7, 4.9));
      return v;
    }
    vec3 domainWarp(vec3 p, float t, float amp) {
      vec3 q = vec3(
        fbm(p + vec3(0., t * .19, 1.7)),
        fbm(p + vec3(5.2, 1.3, -t * .17)),
        fbm(p + vec3(-2.8, t * .15, 4.1))
      ) - .5;
      if (uDetail > .58) {
        vec3 r = vec3(
          fbm(p + 2.1 * q + vec3(1.7, 9.2, t * .13)),
          fbm(p + 2.1 * q + vec3(8.3, 2.8, -t * .11)),
          fbm(p + 2.1 * q + vec3(3.4, -4.1, t * .16))
        ) - .5;
        return p + (q * .55 + r * .85) * amp;
      }
      return p + q * amp * 1.15;
    }
    float smin(float a, float b, float k) {
      float h = clamp(.5 + .5 * (b - a) / max(k, .001), 0., 1.);
      return mix(b, a, h) - k * h * (1. - h);
    }
    mat2 rotation(float a) { float s = sin(a), c = cos(a); return mat2(c, s, -s, c); }
    vec3 palette(float t) {
      t = sat(t);
      if (t < .5) return mix(mix(uA, uD, smoothstep(0., .25, t)), uB, smoothstep(.25, .5, t));
      return mix(mix(uB, uE, smoothstep(.5, .75, t)), uC, smoothstep(.75, 1., t));
    }
    float gaussian(float x, float spread) { float q = x / max(spread, .0005); return exp(-q * q); }
    float highlight(vec3 n, vec3 light, float sharpness) {
      return pow(max(dot(n, normalize(light + vec3(0., 0., 1.))), 0.), sharpness);
    }
    vec3 film(float cosTheta, float thickness) {
      float c = sat(cosTheta);
      float opticalPath = 2.0 * 1.38 * thickness * sqrt(max(.02, 1. - (.725 * .725) * (1. - c * c)));
      return .52 + .48 * cos(TAU * opticalPath / vec3(650., 530., 450.));
    }
    float fresnel(float cosine, float f0) { return f0 + (1. - f0) * pow(1. - sat(cosine), 5.); }
    vec3 subsurface(vec3 viewDir, vec3 lightDir, vec3 n, float thickness, vec3 tint) {
      vec3 scatterDir = normalize(lightDir + n * .48);
      float back = pow(sat(dot(viewDir, -scatterDir)), 3.2);
      float wrap = sat((dot(n, lightDir) + .55) / 1.55);
      return tint * (back * 1.35 + wrap * .42) * thickness;
    }
    float causticPattern(vec3 p) {
      float a = sin(p.x * 7.8 + sin(p.z * 6.9 - T * .56) * 1.55);
      float b = sin(p.y * 9.6 + p.z * 3.4 + sin(p.x * 5.7 + T * .42) * 1.45);
      float c = sin((p.x - p.y) * 6.4 + T * .34);
      float crossing = abs(a + b + c * .35) * .45;
      return gaussian(crossing, .135) * (.32 + .68 * gaussian(a - b, .52));
    }
    // Non-repeating 3D organic surface displacement: unpredictable roving bulges across the entire object
    float organicDisplace3D(vec3 p, float amp, float seed) {
      float a = clamp(amp, 0., 1.35);
      vec3 c1 = p * 2.05 + vec3(T * .41 + seed, -T * .35 + seed * 1.7, T * .29 - seed * .8);
      vec3 c2 = p * 3.65 + vec3(-T * .56 + seed * 2.3, T * .49, -T * .43 + seed * .5);
      float n1 = noise(c1) - .5;
      float n2 = noise(c2) - .5;
      float pocket = sin(p.x * 4.1 + p.y * 2.7 + T * .88 + seed) * cos(p.y * 3.6 - p.z * 4.2 - T * .71);
      return (n1 * .64 + n2 * .34 + pocket * .28) * a;
    }
    // Asymmetric multi-directional 2D silhouette warp: random roving bulges/indentations everywhere (never uniform oval squash)
    vec2 organicWarp2D(vec2 p, float amp, float seed) {
      float a = clamp(amp, 0., 1.25);
      vec3 np1 = vec3(p * 1.55, T * .44 + seed);
      vec2 w1 = vec2(noise(np1 + vec3(1.7, 4.3, 0.)) - .5, noise(np1 + vec3(-3.9, 2.1, 5.7)) - .5);
      vec3 np2 = vec3(p * 3.05, -T * .58 + seed * 1.9);
      vec2 w2 = vec2(noise(np2 + vec3(6.1, -1.4, 2.2)) - .5, noise(np2 + vec3(-2.4, 5.8, -3.1)) - .5);
      vec2 swirl = vec2(
        sin(p.y * 2.9 + T * .82 + seed) * cos(p.x * 2.2 - T * .53),
        cos(p.x * 2.7 - T * .76 + seed * 1.3) * sin(p.y * 2.4 + T * .61)
      );
      return p + (w1 * .46 + w2 * .20 + swirl * .22) * a;
    }
    // High-contrast crisp HDR studio light-dome (tight glossy reflections with deep dark valleys — never milky!)
    vec3 studioReflection(vec3 r) {
      r = normalize(r);
      float key = gaussian(r.y - .60, .10) * smoothstep(-.46, -.22, r.x) * (1. - smoothstep(.32, .56, r.x));
      float keyCore = gaussian(r.y - .62, .036) * gaussian(r.x + .06, .24);
      float rimL = gaussian(r.x + .78, .095) * smoothstep(-.62, .45, r.y);
      float rimR = gaussian(r.x - .72, .065) * gaussian(r.y + .06, .42);
      float fill = gaussian(r.y + .66, .13);
      float horizon = gaussian(r.y + .08 * sin(r.x * 3. + T * .2), .036);
      float sparkle = pow(max(0., sin(r.x * 13. + r.z * 9.) * cos(r.y * 11. - r.x * 7.)), 22.);
      vec3 keyTint = mix(vec3(1.25, 1.22, 1.20), palette(.85) * 1.55, .48);
      vec3 env = key * keyTint
               + keyCore * mix(vec3(1.55, 1.52, 1.50), uE * 1.55, .36)
               + rimL * mix(palette(.16), uD, .62) * 1.38
               + rimR * mix(palette(.78), uE, .62) * 1.18
               + fill * palette(.84) * .48
               + horizon * mix(uD, uE, .5 + .5 * r.x) * .44
               + sparkle * mix(vec3(1.1), uC * 1.4, .50) * .34;
      return env;
    }
    vec3 dye(vec2 uv) { return texture2D(uFluid, clamp(uv, .001, .999)).rgb; }
    float screenAA() { return max(.003, uPixelScale); }

    vec4 emit(vec3 radiance, float coverage) {
      vec2 q = vPos * uAspect / max(.05, uShape.x);
      float r = length(q);
      vec3 c = max(radiance, 0.);
      c *= (.92 + .16 * uLight.w);
      float energy = max(c.r, max(c.g, c.b));
      float layer = 1. - smoothstep(.98, 1.22, r);
      float z = sqrt(max(0., 1. - min(1., r * r)));
      float mask = max(sat(coverage), 1. - exp(-energy * .94));
      float pocket = 1. - .20 * gaussian(z - .26, .19) * layer;
      c *= mix(1., pocket, step(2.5, uFinish.y) * step(uFinish.y, 4.5));
      float source = max(c.r, max(c.g, c.b));
      float alpha = clamp(max(mask, 1. - exp(-source * .86)), 0., 1.);
      return vec4(c / uFinish.x, alpha) * uShape.w;
    }

    vec2 orbPosition() {
      vec2 p = vPos * uAspect / max(.05, uShape.x);
      // Stereo panorama spatial lean + bassline continuous fluid sway
      p.x -= uSpatial.x * .11;
      p += vec2(sin(T * .33) * (.022 * uHigh.w), uSpatial.y * .028 * sin(T * .64));
      // Elastic kick squash-and-stretch impulse
      float kick = clamp(uFinish.w, -1., 1.);
      if (abs(kick) > .001) {
        p *= vec2(1. - kick * .082, 1. + kick * .082);
      }
      // Distortion micro-turbulence
      if (uSpatial.w > .05) {
        float j = sin(p.y * 26. + T * 14.) * cos(p.x * 22. - T * 11.);
        p += vec2(j, -j * .7) * uSpatial.w * .018 * min(1.5, uShape.y);
      }
      // Vorticity-confined fluid advection warp
      if (uFinish.z > .5) {
        vec3 flow = dye(vPos * .5 + .5);
        p -= (flow.rg - .5) * (.12 + .16 * uInstruments.z + .10 * uSpatial.w);
      }
      return p;
    }
  `;

  const materials = {
    nebula: `
      void main() {
        vec2 rawP = orbPosition();
        float morphAmp = .16 + .24 * clamp(uMorph.x + uMorph.y * .6, 0., 1.4) + .12 * min(1.4, uShape.y);
        vec2 p = organicWarp2D(rawP, morphAmp, 1.3);
        float d = length(p);
        if (d > 1.05) { gl_FragColor = vec4(0); return; }
        float z = sqrt(max(0., 1. - min(1., dot(p, p))));
        vec3 n = normalize(vec3(p, z));
        vec3 cloud = vec3(0.);
        vec3 beamLight = vec3(0.);
        float transmittance = 1.;
        float steps = uDetail > .78 ? 24. : (uDetail > .42 ? 15. : 9.);
        for (int i = 0; i < 24; i++) {
          if (float(i) >= steps) break;
          float t = (float(i) + .5) / steps;
          vec3 q = vec3(p, z * (1. - 2. * t));
          q.xy = rotation(-.32 + T * .095 + q.z * .52) * q.xy;
          q.yz = rotation(.36 + uHigh.w * .22) * q.yz;
          float radius = length(q.xy) * (1. + clamp(uMorph.y, 0., 1.2) * .32);
          float spiral = atan(q.y, q.x + .0001) * 2. + radius * 8.6 - q.z * 3.4 + T * .34;
          vec3 baseCoord = q * (2.9 + uLow.z * .65) + vec3(.11 * T, -T * .12, .08 * T);
          vec3 warped = domainWarp(baseCoord, T, .66 + uHigh.y * .55);
          float detail = fbm(warped);
          float ridge = 1. - abs(detail * 2. - 1.);
          float wisps = .16 + .84 * pow(.5 + .5 * cos(spiral + detail * 4.8), 2.1);
          float density = smoothstep(.24, .78, detail) * wisps
                        * gaussian(q.z - .16 * sin(spiral), .34 + uLight.z * .22)
                        * smoothstep(0., .24, 1. - length(q));
          float dustLane = smoothstep(.62, .86, fbm(warped * 1.45 + 3.1)) * .62;
          vec3 hue = palette(sat(.46 + q.x * .40 + q.y * .32 + (detail - .45) * 1.3));
          hue = mix(hue, uE, smoothstep(.62, .94, ridge) * .54);
          float star1 = gaussian(length(q - vec3(-.22, .08, .18)), .32);
          float star2 = gaussian(length(q - vec3(.28, -.16, -.12)), .26);
          float illum = .48 + detail * .92 + star1 * (.95 + uAccent * .80) + star2 * (.72 + uLow.w * .55);
          float stepDens = density * z * 4.8 / steps;
          cloud += transmittance * hue * illum * (1. - dustLane * .75) * stepDens * 1.45;
          vec3 beamQ = q - vec3(-.22, .34, .14);
          float cone = gaussian(length(beamQ.xz - vec2(.28, -.18) * beamQ.y), .12 + .12 * abs(beamQ.y));
          beamLight += mix(uD, uC, .42) * cone * density * transmittance * (1.30 + uLight.z) / steps;
          transmittance *= exp(-(stepDens * .82 + dustLane * stepDens * 1.15));
          if (transmittance < .03) break;
        }
        float opacity = 1. - transmittance;
        float f = fresnel(z, .05);
        float a = atan(p.y, p.x + .00001);
        vec3 rim = palette(.5 + .38 * sin(a + T * .18)) * (.62 * f + .32 * gaussian(d - .978, .018));
        rim += studioReflection(reflect(vec3(0., 0., -1.), n)) * f * .26;
        vec2 s1 = p + vec2(.18, -.06);
        float core1 = gaussian(length(s1), .078);
        float flare1 = gaussian(s1.x, .011) * gaussian(s1.y, .26) + gaussian(s1.y, .011) * gaussian(s1.x, .30);
        vec2 s2 = p - vec2(.24, -.14);
        float core2 = gaussian(length(s2), .055);
        float flare2 = gaussian(s2.x, .009) * gaussian(s2.y, .16) + gaussian(s2.y, .009) * gaussian(s2.x, .18);
        cloud += mix(uA, vec3(1.), .46) * (core1 * (.55 + uLow.x * .62 + uAccent * .40) + flare1 * .32);
        cloud += mix(uC, vec3(1.), .42) * (core2 * (.42 + uHigh.x * .48) + flare2 * .22);
        vec3 deepSpace = mix(vec3(.009, .012, .036), uA * .05, .45) * z;
        gl_FragColor = emit((deepSpace + cloud + rim + beamLight * 2.8) * uLight.x, (.18 + opacity * .74 + f * .36) * (1. - smoothstep(.995, 1.05, d)));
      }
    `,

    pulse: `
      uniform sampler2D uSpectrum;
      void main() {
        vec2 rawP = orbPosition();
        float morphAmp = .14 + .22 * clamp(uMorph.x + uMorph.z * .5, 0., 1.4) + .12 * min(1.4, uShape.y);
        vec2 p = organicWarp2D(rawP, morphAmp, 3.7);
        float a = atan(p.y, p.x + .00001), d = length(p);
        if (d > 1.38) { gl_FragColor = vec4(0); return; }
        float dial = asin(clamp(sin(a + .8), -.999, .999)) / 3.14159 + .5;
        float fft = texture2D(uSpectrum, vec2(dial, .5)).r;
        float coreZ = sqrt(max(0., 1. - min(1., (d / .58) * (d / .58))));
        float reactor = gaussian(d, .26 + .06 * uLow.x) * (.58 + .55 * uLow.x + .42 * uHits.x);
        float ringWave = gaussian(d - fract(T * .62) * 1.15, .022 + .018 * uHits.x) * (1. - fract(T * .62)) * (.32 + .65 * uHits.x);
        vec3 lines = mix(uA, uE, .55) * reactor * .82 + palette(.65 + .25 * sin(a + T)) * ringWave * .62;
        for (int i = 0; i < 24; i++) {
          if (i >= 14 && uDetail < .52) break;
          float s = float(i);
          float det = s / 23.;
          float phase = det * TAU;
          float chaos = (noise(vec3(cos(a) * 2.4 + det * 3., sin(a) * 2.4, T * .65 + det)) - .5) * (.18 + .16 * min(1.4, uShape.y));
          float warp = (sin(a * 4. - T * .68 + phase) * .055 + sin(a * 8. + T * .92 - phase * .7) * .038) * (.80 + min(1.4, uShape.y) * .32) + chaos;
          float push = fft * (.048 + .11 * uLow.y) * sin(a * 3. + s * .18 + T * .85);
          float standing = sin(d * 18. - T * 4.9 + a * 2. + s * .38) * (.016 + .046 * uHits.x);
          float r = .52 + det * .48 + warp + push + standing + uLow.x * .052;
          float energy = pow(.5 + .5 * cos(a + 1.4 + det * 1.8), 1.35);
          float line = gaussian(d - r, max(screenAA() * 1.1, .0038 + .0035 * fft + .0045 * uHits.z));
          float halo = gaussian(d - r, .016 + .015 * uLight.z);
          vec3 tint = palette(.14 + .68 * energy + .16 * sin(s * .31 + T * .3));
          vec3 hot = mix(tint, vec3(1., .97, .95), .28 * line);
          lines += (hot * line * (.28 + .56 * energy + .74 * fft) + tint * halo * .072) * (1. + uAccent * .45);
        }
        float alpha = clamp(reactor * .55 + coreZ * .16, 0., .78);
        gl_FragColor = emit(lines * uLight.x, alpha);
      }
    `,

    aurora: `
      void main() {
        vec2 rawP = orbPosition();
        float morphAmp = .16 + .24 * clamp(uMorph.y + uMorph.z * .6, 0., 1.4) + .12 * min(1.4, uShape.y);
        vec2 p = organicWarp2D(rawP, morphAmp, 5.1);
        float d = length(p);
        if (d > 1.05) { gl_FragColor = vec4(0); return; }
        float z = sqrt(max(0., 1. - min(1., d * d)));
        vec3 n = normalize(vec3(p, z));
        vec3 col = mix(vec3(.006, .012, .034), uA * .05, .4) * z;
        float transmittance = 1.;
        float steps = uDetail > .78 ? 24. : (uDetail > .42 ? 15. : 9.);
        for (int i = 0; i < 24; i++) {
          if (float(i) >= steps) break;
          float w = (float(i) + .5) / steps;
          vec3 q = vec3(p, z * (1. - 2. * w));
          q.xy = rotation(.10 + .20 * uHigh.w) * q.xy;
          float curl = sin(q.x * 2.5 + q.z * 1.8 + T * .38) * (.42 + .16 * uLow.z)
                     + sin(q.x * 5.4 - q.z * 2.2 + T * .61) * (.15 + .14 * uHigh.y)
                     + (fbm(q * 2.3 + vec3(0., T * .18, 0.)) - .5) * .40;
          float y = q.y + .14 * sin(q.z * 2.9 - T * .32) - curl * .24;
          float curtain = q.z + sin(q.x * (2.6 + clamp(uMorph.y, 0., 1.2) * 1.8) + y * 1.35 + T * .36) * (.46 + clamp(uMorph.z, 0., 1.2) * .25) + curl * .36;
          float ribbons = gaussian(curtain + .26, .062 + .042 * uLight.z)
                        + .82 * gaussian(curtain - .22, .058 + .03 * uLow.w)
                        + .42 * gaussian(curtain - .54, .085);
          float baseLine = -.48 + .16 * sin(q.x * 3.1 + T * .28);
          float tip = .36 + curl * .68 + .12 * sin(q.z * 3.2 + T * .34);
          float rayNoise = noise(vec3(q.x * (34. + 22. * uDetail), q.z * 18., T * .68));
          float rayFine = .5 + .5 * sin(q.x * 48. + curl * 6. + T * 1.1);
          float rays = (.28 + .72 * rayNoise) * (.68 + .32 * rayFine);
          float alt = sat((y - baseLine) / max(.25, tip - baseLine));
          float beam = smoothstep(0., .16, alt) * (1. - smoothstep(.62, 1., alt));
          float lace = ribbons * beam * rays * smoothstep(0., .24, 1. - length(q));
          vec3 lowEmission = mix(uA, uD, .45);
          vec3 midEmission = palette(sat(.48 + curl * .42 + .12 * uHits.w));
          vec3 highEmission = mix(uB, uC, .68);
          vec3 color = mix(lowEmission, midEmission, smoothstep(.05, .48, alt));
          color = mix(color, highEmission, smoothstep(.42, .92, alt));
          float brightBottom = gaussian(alt - .12, .11) * .52;
          float layer = lace * z * 6.4 / steps;
          col += transmittance * layer * (color * (1.32 + uLow.w * .55 + uAccent * .25) + mix(uA, vec3(1.), .36) * brightBottom);
          transmittance *= exp(-layer * .56);
          if (transmittance < .04) break;
        }
        float opacity = 1. - transmittance;
        float f = fresnel(z, .045);
        float horizon = gaussian(p.y + .54 + sin(p.x * 3.5 + T * .22) * .11, .09 + .04 * uLight.z);
        col += mix(uA, uC, .55) * horizon * (.36 + .28 * uLow.x) * (1. - d * .75);
        col += palette(.54 + p.x * .44) * (.44 * f + .28 * gaussian(d - .974, .022));
        col += studioReflection(reflect(vec3(0., 0., -1.), n)) * f * .22;
        gl_FragColor = emit(col * uLight.x, (.12 + opacity * .76 + f * .28) * (1. - smoothstep(.995, 1.05, d)));
      }
    `,

    obsidian: `
      vec2 cells(vec3 p) {
        vec3 cell = floor(p), f = fract(p);
        float a = 8., b = 8., idOut = 0.;
        for (int i = -1; i <= 1; i++) {
          for (int j = -1; j <= 1; j++) {
            for (int k = -1; k <= 1; k++) {
              vec3 g = vec3(float(i), float(j), float(k));
              vec3 id = cell + g;
              float h = hash(id);
              vec3 o = .16 + .68 * fract(vec3(h, h * 31.47, h * 157.13));
              vec3 v = g + o - f;
              float d = dot(v, v);
              if (d < a) { b = a; a = d; idOut = h; }
              else if (d < b) { b = d; }
            }
          }
        }
        return vec2(sqrt(b) - sqrt(a), idOut);
      }
      float obsidianField(vec3 p) {
        vec3 q = p;
        q.xz = rotation(T * .18) * q.xz;
        q.yz = rotation(-.32 + .09 * sin(T * .27)) * q.yz;
        float amp = .14 + .18 * min(1.4, uShape.y) + .16 * clamp(uMorph.x + uMorph.y * .5, 0., 1.4) + .12 * uLow.y;
        float disp = organicDisplace3D(q, amp, 7.4);
        return (length(q) - .84 + disp) * .62;
      }
      void main() {
        vec2 p = orbPosition();
        if (length(p) > 1.18) { gl_FragColor = vec4(0); return; }
        vec3 qHit = vec3(p, 1.16);
        bool hit = false;
        for (int i = 0; i < 36; i++) {
          if (i >= 24 && uDetail < .48) break;
          float gap = obsidianField(qHit);
          if (gap < .004) { hit = true; break; }
          if (qHit.z < -1.16) break;
          qHit.z -= max(.009, gap);
        }
        if (!hit) { gl_FragColor = vec4(0); return; }
        vec2 e = vec2(.008, 0.);
        vec3 n = normalize(vec3(
          obsidianField(qHit + e.xyy) - obsidianField(qHit - e.xyy),
          obsidianField(qHit + e.yxy) - obsidianField(qHit - e.yxy),
          obsidianField(qHit + e.yyx) - obsidianField(qHit - e.yyx)
        ));
        vec3 q = qHit;
        q.xz = rotation(T * .18) * q.xz;
        q.yz = rotation(-.32 + .09 * sin(T * .27)) * q.yz;
        vec3 warp = (domainWarp(q * 3.0, T, .55) - q * 3.0);
        vec3 cPos = q * vec3(2.35 + clamp(uMorph.z, 0., 1.2) * .7, 2.75 - clamp(uMorph.y, 0., 1.1) * .5, 2.35) + warp * (1.25 + uHigh.y * .45);
        vec2 vor = cells(cPos);
        float seam = vor.x;
        float plateId = vor.y;
        float microSeam = cells(cPos * 2.35 + 4.2).x;
        float pulse = .48 + .52 * sin(q.y * 7.5 - T * 2.8 + warp.x * 4.5 + q.z * 3.2);
        float width = .034 + (.036 * uLow.y + .030 * uHits.z + .022 * uSpatial.w) * pulse;
        float lavaCore = 1. - smoothstep(width * .55, width * 1.15, seam);
        float lavaEdge = gaussian(seam, width + .078);
        float microGlow = (1. - smoothstep(.018, .055, microSeam)) * gaussian(seam, .26) * (.45 + .55 * uLow.x);
        float depth = gaussian(seam, .18);
        float grain = noise(q * (26. + uDetail * 46.));
        float bevel = smoothstep(width, width + .14, seam);
        vec3 facetTilt = vec3(sin(plateId * 37.2 + q.x * 8.) * .16, cos(plateId * 53.1 + q.y * 8.) * .16, 0.) * bevel;
        vec3 surfN = normalize(n + facetTilt + (grain - .5) * .09);
        vec3 refl = reflect(vec3(0., 0., -1.), surfN);
        float f = fresnel(max(surfN.z, 0.), .08);
        float ao = (1. - .64 * depth) * (1. - clamp((.14 - obsidianField(qHit + n * .14)) * 1.8, 0., .5));
        vec3 rock = mix(vec3(.012, .010, .016), uB * .06, .35) * (1. + grain * .60);
        rock += studioReflection(refl) * (.18 + .52 * f) * (.42 + .58 * bevel);
        rock += film(max(surfN.z, 0.), 360. + plateId * 280.) * f * .16 * bevel;
        rock *= ao;
        vec3 whiteHot = mix(vec3(1.5, 1.3, .95), uC * 1.45, .35);
        vec3 molten = mix(uA, uC, .65);
        vec3 heat = uA * lavaEdge * (.68 + pulse * .34 + uLow.x * .56)
                  + uB * depth * .48
                  + mix(molten, whiteHot, lavaCore * (.65 + .35 * pulse)) * lavaCore * (1.20 + uAccent * .52 + uHits.x * .42)
                  + mix(uA, uC, .5) * microGlow * .74;
        vec3 sss = uA * gaussian(seam - width * 1.4, .09) * (.32 + .38 * uLow.x);
        gl_FragColor = emit((rock + heat + sss) * uLight.x, .98);
      }
    `,

    stardust: `
      void main() {
        vec2 rawP = orbPosition();
        vec2 p = organicWarp2D(rawP, .14 + .20 * clamp(uMorph.x + uMorph.y * .5, 0., 1.3), 9.2);
        float d = length(p);
        if (d > 1.24) { gl_FragColor = vec4(0); return; }
        vec2 q = rotation(.24 + T * .045 + clamp(uMorph.y, 0., 1.2) * .32) * p;
        q.y /= (.46 + .16 * uHigh.w + .16 * clamp(uMorph.y, 0., 1.2));
        float r = length(q);
        float a = atan(q.y, q.x + .0001);
        float swirl = a * 3. + r * 8.4 - T * .42;
        vec3 nPos = vec3(q * 3.2, T * .18);
        vec3 warped = domainWarp(nPos, T, .58);
        float dust = fbm(warped);
        float arms = pow(.5 + .5 * cos(swirl + dust * 3.6), 2.2);
        float disc = exp(-r * r * 2.15) * (.35 + .65 * arms) * (.48 + .52 * dust);
        float lane = smoothstep(.56, .84, fbm(warped * 1.6 + 2.4)) * .52;
        float core = gaussian(d, .19 + .05 * uLow.x);
        float flare = gaussian(p.x, .013) * gaussian(p.y, .42) + gaussian(p.y, .013) * gaussian(p.x, .42);
        vec3 armCol = palette(sat(.18 + r * .62 + .18 * sin(a + T * .25)));
        vec3 col = armCol * disc * (1. - lane) * (1.15 + uLight.z * .52)
                 + mix(uC, vec3(1., .96, .92), .50) * (core * (.92 + uLow.x * .62 + uAccent * .40) + flare * .26)
                 + palette(.5 + .35 * sin(a - T * .2)) * exp(-d * d * 3.8) * .24;
        float fade = 1. - smoothstep(.92, 1.24, d);
        gl_FragColor = emit(col * uLight.x, clamp((disc * .62 + core * .75) * fade, 0., .88));
      }
    `,

    particles: `
      void main() {
        vec2 rawP = orbPosition();
        vec2 p = organicWarp2D(rawP, .16 + .22 * clamp(uMorph.x + uMorph.z * .5, 0., 1.3), 11.4);
        float d = length(p);
        if (d > 1.18) { gl_FragColor = vec4(0); return; }
        float z = sqrt(max(0., 1. - min(1., d * d)));
        float a = atan(p.y, p.x + .0001);
        vec3 q = vec3(p * 2.6, z * 2.2);
        q.xz = rotation(T * .22) * q.xz;
        vec3 w = domainWarp(q, T, .58 + clamp(uMorph.y, 0., 1.2) * .42);
        float field = fbm(w);
        float filaments = gaussian(abs(field - .52), .036 + .02 * uLow.z);
        float shell = fresnel(z, .05) * (1. - smoothstep(.94, 1.12, d));
        float core = gaussian(d, .28 + .08 * uLow.x) * (.55 + .45 * uHits.x);
        vec3 col = palette(sat(.25 + field * .65 + .15 * sin(a + T * .3))) * (filaments * (.68 + uHigh.x * .52) + exp(-d * d * 2.8) * .28)
                 + mix(uD, uE, .5 + .5 * sin(a * 2. - T * .4)) * shell * .58
                 + mix(uA, vec3(1.), .38) * core * .60;
        float fade = 1. - smoothstep(.96, 1.18, d);
        gl_FragColor = emit(col * uLight.x, clamp((core * .45 + filaments * .28 + shell * .32) * fade, 0., .72));
      }
    `,
  };

  const pointVertex = `
    precision highp float;
    attribute vec4 aSeed;
    uniform sampler2D uSpectrum;
    uniform vec2 uAspect;
    uniform vec4 uShape, uLow, uHigh, uHits, uLight;
    uniform vec3 uA, uB, uC;
    uniform float uTime, uPixels, uCloud;
    uniform vec4 uPhrase, uCues, uMorph;
    varying vec4 vTint;
    varying float vStar;
    mat2 rotation(float a) { float s = sin(a), c = cos(a); return mat2(c, s, -s, c); }
    void main() {
      float t = uTime;
      vec3 q = aSeed.xyz;
      float seed = aSeed.w;
      float band = texture2D(uSpectrum, vec2(fract(seed * 17.53), .5)).r;
      q.xz = rotation(t * (.082 + .030 * uHigh.w)) * q.xz;
      q.yz = rotation(-.21 + .14 * sin(t * .43)) * q.yz;
      float ripple = sin(q.y * 11. + q.x * 6.5 - t * 2.7 + sin(q.z * 7.5 + t * 1.1) * 1.5);
      float distortion = (.055 + .078 * uLow.y + .042 * band) * ripple * min(1.5, uShape.y);
      q *= 1. + distortion + uHits.z * band * seed * .15 * min(1.5, uShape.y);
      if (uCloud < .5) {
        float a = atan(q.y, q.x);
        q *= 1. + clamp(uMorph.x, 0., 1.2) * .24 * sin(a * 3. + q.z * 4.5 + t);
        q.xy = rotation(q.z * .82 * clamp(uMorph.z, 0., 1.2) + t * .12) * q.xy;
        q.z += clamp(uMorph.y, 0., 1.2) * .34 * sin(a * 5. - t * 1.5);
      } else if (uCloud < 1.5) {
        q *= .24 + .68 * pow(fract(seed * 39.78), .44);
        q.xy = rotation(q.z * .95 + t * .14) * q.xy;
        q.y *= .84;
      } else if (uCloud < 2.5) {
        float arm = floor(seed * 3.);
        float spread = fract(seed * 427.64);
        float r = pow(fract(seed * 173.48), .68);
        float a = r * 9.2 + arm * 2.0944 + spread * (.78 + .42 * uPhrase.x) + t * (.32 - .16 * r);
        q = vec3(cos(a) * r, (aSeed.y * .17) * (1. - r * .62), sin(a) * r);
        q.yz = rotation(.62 + .29 * uHigh.w + .54 * clamp(uMorph.y, 0., 1.2)) * q.yz;
        q.xy = rotation(.24 + t * .032) * q.xy;
        q *= 1. + .12 * uLow.y * band;
      } else {
        float a = seed * 6.2831853 + t * .48;
        float curl = sin(a * 5. + aSeed.y * 7. - t * 2.9);
        float r = .48 + .46 * fract(seed * 253.79) + curl * (.12 + .18 * band + .16 * uHits.z);
        q = vec3(cos(a) * r, sin(a) * r, .38 * aSeed.y);
        q.xy = rotation(q.z * (.72 + .45 * clamp(uMorph.y, 0., 1.2)) + t * .20) * q.xy;
        q.xz = rotation(.28 + .20 * uHigh.w) * q.xz;
      }
      float perspective = 2.9 / (2.9 - q.z * .68);
      vec2 pos = q.xy * perspective * uShape.x / uAspect;
      float sparkle = pow(.5 + .5 * sin(seed * 199.43 + t * (1.2 + seed * 2.1)), 5.);
      float anchor = pow(seed, 18.);
      vStar = anchor * (uCloud < 2.5 ? 1. : .55);
      gl_Position = vec4(pos, 0., 1.);
      gl_PointSize = clamp(uPixels * (.0060 + anchor * (.022 + .010 * uHigh.x) + sparkle * .0028) * perspective, 1.45, 18.);
      float tint = clamp(q.x * .52 + .52 + q.y * .20 + uHits.w * .12, 0., 1.);
      if (uCloud > 2.5) tint = .5 + .49 * sin(seed * 6.2831853 + t * .45);
      vec3 color = mix(mix(uA, uB, smoothstep(0., .54, tint)), uC, smoothstep(.46, 1., tint));
      color = mix(color, vec3(.94, .96, 1.), anchor * .70 + sparkle * .16);
      float depth = .48 + .50 * smoothstep(-1., 1., q.z);
      float alpha = (depth + anchor * .18) * (.66 + band * .30 + uHigh.x * sparkle * .32) * uShape.z * uShape.w;
      vTint = vec4(color * min(1.25, uLight.x), clamp(alpha, 0., 1.));
    }
  `;

  const pointFragment = `
    precision highp float;
    uniform vec4 uFinish;
    varying vec4 vTint;
    varying float vStar;
    void main() {
      vec2 p = gl_PointCoord - .5;
      float d = length(p);
      if (d > .5) discard;
      float core = exp(-dot(p, p) * 26.) * (1. - smoothstep(.30, .50, d));
      float halo = exp(-dot(p, p) * 9.) * .32 * (1. - smoothstep(.36, .50, d));
      float flare = exp(-abs(p.x) * 44. - abs(p.y) * 5.2) + exp(-abs(p.y) * 44. - abs(p.x) * 5.2);
      float alpha = min(1., core + halo + vStar * .82 * flare) * vTint.a;
      vec3 rgb = vTint.rgb * (.90 + vStar * 1.05 + core * .48);
      gl_FragColor = vec4(rgb * alpha / uFinish.x, alpha);
    }
  `;

  const weightedLayer = `
    precision mediump float;
    varying vec2 vPos;
    uniform sampler2D uScene;
    uniform float uWeight;
    void main() { gl_FragColor = texture2D(uScene, vPos * .5 + .5) * uWeight; }
  `;

  window.HearShapeOrbShaders = { vertex, common, materials, pointVertex, pointFragment, weightedLayer };
})();
