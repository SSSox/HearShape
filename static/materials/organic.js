(() => {
  'use strict';
  const { materials } = window.HearShapeOrbShaders;

  // REBUILT SAKURA BLOOM: Crisp, vivid, sculpted 3D silk cherry-blossom petals with deep velvet depth shading
  // and dramatic independent multi-directional blooming, curving & swaying across the entire flower!
  materials.sakura = `
    void main() {
      vec2 rawP = orbPosition();
      float m0 = clamp(uMorph.x, 0., 1.35);
      float m1 = clamp(uMorph.y, 0., 1.35);
      float m2 = clamp(uMorph.z, 0., 1.35);
      float dAmp = min(1.4, uShape.y);
      // Gentle macro breeze warp keeps every petal silhouette sharp and recognizable while shifting organically
      vec2 p = organicWarp2D(rawP, .09 + .12 * m0 + .06 * dAmp, 3.3);
      if (length(p) > 1.32) { gl_FragColor = vec4(0); return; }

      vec3 paint = vec3(0.);
      float cover = 0.;
      vec3 lightDir = normalize(vec3(-.38, .64, .66));

      // 10 independently animated sculpted petals (outer 5 + inner 5) blooming wildly in different directions!
      for (int i = 0; i < 10; i++) {
        if (i >= 8 && uDetail < .46) break;
        float j = float(i);
        float tier = step(5., j);
        float idx = tier < .5 ? j : j - 5.;
        float seedA = fract(sin(j * 127.1 + 31.7) * 43758.5);
        float seedB = fract(sin(j * 269.5 + 18.3) * 43758.5);
        // Strong independent per-petal angle drift, elongation & lateral bend in all directions
        float chaosAngle = sin(T * (.62 + seedA * .72) + j * 2.13) * (.40 + .28 * m1 + .20 * uLow.z);
        float reach = (.74 + .28 * sin(T * (.74 + seedB * .68) + j * 1.85) + .26 * m0 + .22 * uLow.y + .18 * uCues.x)
                    * (1. - tier * .30);
        float turn = idx * 1.256637 + tier * (.62 + .35 * sin(T * .4)) + T * (.11 - tier * .06) + chaosAngle;
        vec2 leaf = rotation(turn) * p;
        // Independent curved stem arch & organic asymmetric petal curl
        float arch = (.22 + .30 * m1 + .22 * sin(T * .88 + j * 1.9)) * (leaf.x * leaf.x);
        float widthMod = (.35 - .07 * tier) * (.76 + .42 * sin(T * .66 + j * 2.4) + .20 * m2);
        leaf.x = (leaf.x - (.38 - .12 * tier) * reach) / max(.22, reach * (.52 - .08 * tier));
        leaf.y = (leaf.y - arch) / max(.16, widthMod);

        // Heart-notched cherry blossom petal with delicate wavy silk margin
        float rimWave = sin(leaf.y * 6.5 + T * 1.2 + j) * .038 * (1. + .5 * m2);
        float notch = smoothstep(.42, 1.04, leaf.x) * exp(-leaf.y * leaf.y * 14.) * .30;
        float d = length(leaf * vec2(1., 1. + .24 * leaf.x)) + notch + rimWave;
        if (d >= 1.02) continue;

        float z = sqrt(max(0., 1. - min(1., d * d)));
        vec3 n = normalize(vec3(leaf.x * .46, leaf.y * .86, max(.25, z)));
        float midVein = gaussian(leaf.y - .12 * sin(leaf.x * 2.6 + j * .5), .032);
        float sideVeins = gaussian(sin((leaf.y * 9.5 - abs(leaf.x) * 4.6) * 1.5), .14) * .22 * (1. - d);
        // Deep saturated base fading to glowing vivid petal tips (rich velvet depth, never milky white!)
        float baseShadow = smoothstep(-.85, .35, leaf.x);
        float tip = sat(.12 + .68 * baseShadow + .16 * tier);
        vec3 petalCol = palette(tip);
        vec3 deepPetal = pow(max(petalCol, vec3(.01)), vec3(1.55));
        float diff = .28 + .72 * max(0., dot(n, lightDir));
        vec3 sss = subsurface(vec3(0., 0., 1.), lightDir, n, .36 + .24 * (1. - z), petalCol);
        float edge = gaussian(d - .965, max(.022, screenAA() * 1.2));
        // Soft drop shadow cast onto underlying petals gives crisp 3D layered separation!
        float dropShadow = 1. - .38 * smoothstep(.55, 1.0, d);
        paint *= mix(1., .68, (1. - smoothstep(.85, 1.02, d)) * .75);
        float alpha = (.76 + .22 * z) * (1. - smoothstep(.95, 1.02, d));
        vec3 rimSilk = mix(palette(.90), vec3(1., .92, .96), .32) * edge * .68;
        vec3 shaded = deepPetal * (.24 + .72 * diff * (.48 + .52 * baseShadow)) * dropShadow
                    + petalCol * (midVein * .34 + sideVeins * .22) + sss + rimSilk;
        shaded += uE * midVein * gaussian(leaf.x + .12, .52) * (.22 + .18 * uCues.x);
        paint = paint * (1. - alpha) + alpha * shaded;
        cover = cover * (1. - alpha) + alpha;
      }

      // 5 detached tumbling sakura petals drifting asymmetrically in all directions
      for (int i = 0; i < 5; i++) {
        float k = float(i);
        vec2 driftPos = vec2(
          (.76 + .28 * sin(T * .64 + k * 2.1)) * cos(T * (.32 + k * .09) + k * 1.26),
          (.72 + .26 * cos(T * .54 + k * 1.7)) * sin(T * (.32 + k * .09) + k * 1.26)
        );
        vec2 dp = rotation(T * (1.15 + k * .28) + k * 2.3) * (rawP - driftPos) / vec2(.14, .082);
        float dd = length(dp) + smoothstep(.35, .95, dp.x) * exp(-dp.y * dp.y * 10.) * .26;
        float da = (1. - smoothstep(.76, 1.0, dd)) * .84;
        if (da > .01) {
          vec3 dCol = pow(max(palette(sat(.54 + .32 * dp.x + k * .06)), vec3(.01)), vec3(1.3));
          paint = paint * (1. - da) + da * (dCol * .95 + uE * .24);
          cover = max(cover, da);
        }
      }

      // Rich glowing golden-amber stamen core with crisp dark velvet center contrast
      float cr = length(p);
      float ca = atan(p.y, p.x);
      float eye = gaussian(cr, .135 + .035 * uLow.x);
      float filaments = pow(.5 + .5 * cos(ca * 16. + T * .65 + sin(cr * 12.)), 6.) * gaussian(cr - .175, .062);
      float pollenDots = pow(.5 + .5 * cos(ca * 16. + T * .65), 16.) * gaussian(cr - .225, .022);
      vec3 coreCol = mix(uC, vec3(1.15, .92, .45), .45);
      paint = mix(paint, paint * .42, gaussian(cr, .18) * .65);
      paint += coreCol * (eye * .72 + filaments * .45 + pollenDots * (.72 + .42 * uHigh.x));
      gl_FragColor = emit(paint * uLight.x, max(cover * .92, eye * .76));
    }
  `;

  materials.ocean = `
    uniform sampler2D uSpectrum;
    void main() {
      vec2 rawP = rotation(-.08 + .05 * sin(T * .42)) * orbPosition();
      float morphAmp = .18 + .24 * clamp(uMorph.x + uMorph.y * .5, 0., 1.4) + .12 * min(1.4, uShape.y);
      vec2 p = organicWarp2D(rawP, morphAmp, 10.5);
      float d = length(p);
      if (d > 1.05) { gl_FragColor = vec4(0); return; }
      float z = sqrt(max(0., 1. - min(1., d * d)));
      vec3 shellN = normalize(vec3(p, z));
      float f = fresnel(z, .05);
      float depthGrad = sat(.5 - p.y * .65);
      vec3 deepCol = mix(vec3(.006, .024, .065), uA * .32, .70);
      vec3 shallowCol = mix(uB, uD, .48) * .38;
      vec3 water = mix(shallowCol, deepCol, depthGrad) * (.38 + .62 * z);
      vec3 cCoord = vec3(p * 2.2 + vec2(0., T * .15), z * 1.6);
      float c1 = causticPattern(cCoord);
      float c2 = causticPattern(cCoord * 1.45 - vec3(T * .12, 0., T * .18));
      water += mix(uD, uC, .45) * (c1 * .36 + c2 * .22) * z * (1. - depthGrad * .48);
      float cover = .22 + .26 * z;
      for (int i = 0; i < 10; i++) {
        if (i >= 6 && uDetail < .44) break;
        float j = float(i);
        float band = texture2D(uSpectrum, vec2(.06 + j * .085, .5)).r;
        float swell = sin(p.x * (3.2 + j * .58) - T * (.88 + j * .065) + .78 * j);
        float choppy = cos(p.x * (7.2 + j * .44) + T * 1.25 - j * .62) * .35;
        float ripple = sin(p.x * (12.4 + j * .55) + T * 1.65 + j * .52);
        float crest = ((swell + choppy) * (.082 + .062 * band) + ripple * (.016 + .030 * uCues.z)) * (.86 + .16 * z);
        float h = p.y + .42 - j * (.090 + clamp(uMorph.z, 0., 1.2) * .020) - crest - clamp(uMorph.x, 0., 1.2) * .088 * sin(p.x * 2.8 + j);
        float body = smoothstep(-.20, -.035, h) * (1. - smoothstep(-.035, .009, h));
        float foam = gaussian(h, .012 + .011 * uHigh.x) * (.44 + .56 * pow(.5 + .5 * swell, 2.8));
        float spray = .58 + .42 * noise(vec3(p.x * 36., j * 2.9, T * 1.85));
        vec3 waveTint = palette(.18 + j * .082 + .12 * swell);
        vec3 bioFoam = mix(waveTint, vec3(.86, 1.05, 1.15), .52 + .28 * band);
        water += waveTint * body * (.17 + .16 * band) * (1. - cover * .62) + bioFoam * foam * spray * (.56 + .34 * uCues.z);
        cover += body * .078;
      }
      water += studioReflection(reflect(vec3(0., 0., -1.), shellN)) * (.12 + .48 * f);
      water += mix(uD, film(z, 290. + 170. * sin(p.x * 3.2 + T * .42)), .48) * gaussian(d - .982, .018) * (.72 + .35 * max(p.y, 0.));
      float edgeFade = 1. - smoothstep(.984, 1.05, d);
      gl_FragColor = emit(water * uLight.x, clamp(cover * .85 + f * .35, 0., .94) * edgeFade);
    }
  `;

  materials.mosaic = `
    vec3 cardNormal(vec3 hit, float edge, float clip) {
      vec3 shell = normalize(hit);
      vec3 cap = vec3(0., edge, 0.);
      return normalize(mix(shell, cap, clip * .90));
    }
    void main() {
      vec2 p = rotation(-.26 + .08 * sin(T * .31)) * orbPosition();
      if (length(p) > 1.44) { gl_FragColor = vec4(0); return; }
      float m0 = clamp(uMorph.x, 0., 1.25);
      float m1 = clamp(uMorph.y, 0., 1.25);
      float m2 = clamp(uMorph.z, 0., 1.25);
      float best = 8.;
      vec3 face = vec3(0.);
      float cap = 0., side = 1., strip = 0.;
      for (int i = 0; i < 8; i++) {
        float j = float(i);
        float center = (j - 3.5) * (.215 + .044 * m1);
        float chaosSlide = (noise(vec3(j * 1.9, T * .62, 3.1)) - .5) * (.32 + .28 * min(1.4, uShape.y));
        float glitch = (uHits.y * .09 + uSpatial.w * .11) * sin(j * 9.7 + floor(T * 8.) * 1.7);
        float slide = (sin(j * 2.52 - .91) * .12 + sin(T * .94 + j * .69) * .085)
                    * (.88 + .65 * uLow.y + .40 * uPhrase.x + .85 * m0 + .42 * m2) + glitch + chaosSlide;
        float delay = .026 * sin(j * 4.57) + (.055 * min(1.4, uShape.y) + .16 * m2) * sin(T * .71 + j * 1.8);
        vec3 ray = vec3(0., 0., -1.);
        vec3 o = vec3(p.x - slide, p.y, 1.49 + delay);
        mat2 tilt = rotation(.32 + (.072 + .22 * m2) * sin(T * .65 + j) + .18 * m0);
        o.yz = tilt * o.yz; ray.yz = tilt * ray.yz;
        float along = dot(o, ray);
        float disc = along * along - dot(o, o) + .93;
        if (disc <= 0.) continue;
        float nearSphere = -along - sqrt(disc);
        float farSphere = -along + sqrt(disc);
        // Safe minimum half-height prevents slats from ever vanishing on max sliders
        float halfH = max(.045, .094 - .014 * uPhrase.x - .016 * m0 + .015 * m1);
        vec2 cuts = (vec2(center - halfH, center + halfH) - o.y) / ray.y;
        float nearSlab = min(cuts.x, cuts.y), farSlab = max(cuts.x, cuts.y);
        float colT = max(nearSphere, nearSlab);
        if (colT < min(farSphere, farSlab) && colT < best) {
          best = colT;
          face = o + ray * colT;
          side = sign(face.y - center);
          cap = step(nearSphere, nearSlab);
          strip = j;
        }
      }
      float innerCore = gaussian(length(p), .62) * (.48 + .42 * uLow.x + .35 * uAccent);
      vec3 coreLight = mix(uA, uE, .5 + .5 * sin(p.y * 3. + T)) * innerCore;
      vec3 shade = vec3(0.);
      float coverage = 0.;
      if (best < 7.) {
        vec3 n = cardNormal(face, side, cap);
        n.yz = rotation(-.36) * n.yz;
        vec3 refl = reflect(vec3(0., 0., -1.), n);
        float diffuse = max(0., dot(n, normalize(vec3(-.45, .64, .74))));
        float f = fresnel(max(n.z, 0.), .10);
        float groove = abs(fract((face.y + .944) * 4.237) - .5) * 2.;
        vec2 grid = vec2(face.x * 4.8 + face.y * 2.9, face.y * 5.2);
        vec2 uv = fract(grid);
        float diag = uv.x + uv.y;
        vec3 index = vec3(floor(grid), step(1., diag));
        float tileH = hash(index + 3.17);
        float edge = min(min(uv.x, 1. - uv.x), min(abs(diag - 1.), min(uv.y, 1. - uv.y)));
        float bevel = gaussian(edge, max(screenAA() * .55, .028)) * (1. - cap);
        float hue = sat(.48 + face.x * .38 + face.y * .16 + (tileH - .5) * .18);
        vec3 lacquer = palette(hue);
        float ao = 1. - gaussian(groove - .76, .20) * .45;
        shade = lacquer * (.22 + .78 * diffuse) * ao * (.90 + .16 * tileH);
        shade = mix(shade, lacquer * (.18 + .24 * diffuse) + coreLight * .55, cap);
        shade += mix(film(max(n.z, 0.), 320. + tileH * 280.), vec3(1., .95, .85), .32) * bevel * (.40 + .32 * uHigh.x);
        shade += studioReflection(refl) * (.20 + .54 * f);
        shade += mix(uA, uE, .54) * f * (.55 + cap * .30);
        shade += palette(hue + .18) * gaussian(groove - .80, .075) * (1. - cap) * (.18 + .24 * uHigh.x);
        coverage = .94;
      } else {
        shade = coreLight * (1. - smoothstep(.65, .96, length(p)));
        coverage = innerCore * .32;
      }
      float shard = 0.;
      for (int i = 0; i < 6; i++) {
        float j = float(i);
        float a = j * 1.52 + .12 * sin(T * .44 + j * 1.9);
        vec2 chip = rotation(a) * p - vec2(.96 + .12 * sin(T * .6 + j * 2.3) + uLow.x * .10, .11 * sin(T * .75 + j * 7.));
        chip = rotation(j * 1.28 + T * .40) * chip;
        float shape = max(abs(chip.x) * .66 - chip.y, chip.y * .82 + abs(chip.x) * .46);
        shard = max(shard, (1. - smoothstep(.038, .050, shape)) * (.62 + .38 * sin(j * 2. + T * .65)));
      }
      shade += mix(palette(.5 + .34 * p.x), vec3(1., .96, 1.), .30) * shard * .90 * (1. - coverage);
      gl_FragColor = emit(shade * uLight.x, max(coverage, shard * .86));
    }
  `;

  materials.bio = `
    void main() {
      vec2 rawP = orbPosition();
      float morphAmp = .20 + .26 * clamp(uMorph.x + uMorph.z * .6, 0., 1.4) + .14 * min(1.4, uShape.y);
      vec2 p = organicWarp2D(rawP, morphAmp, 15.2);
      float phi = atan(p.y, p.x);
      float r = length(p);
      if (r > 1.07) { gl_FragColor = vec4(0); return; }
      float z = sqrt(max(0., 1. - min(1., r * r)));
      vec3 n = normalize(vec3(p, z));
      vec3 q = n;
      q.xz = rotation(T * .19) * q.xz;
      q.yz = rotation(.24 * sin(T * .31)) * q.yz;
      float f = fresnel(z, .05);
      vec3 sss = subsurface(vec3(0., 0., 1.), normalize(vec3(-.3, .7, .5)), n, .68 + .35 * uLow.x, mix(uA, uB, .5));
      vec3 pigment = mix(vec3(.008, .014, .036), uA * .06, .4) * z + sss * .38;
      float coverage = .18 + .22 * f;
      for (int i = 0; i < 4; i++) {
        if (i >= 2 && uDetail < .44) break;
        float j = float(i);
        vec3 base = q * vec3(2.8, 3.8, 3.5) + j * 5.1;
        base.xz = rotation(j * 1.55 + T * .22) * base.xz;
        vec3 warp = domainWarp(base, T * .85, .56 + min(1.4, uShape.y) * .24);
        float field = fbm(warp * (1.52 + .52 * clamp(uMorph.y, 0., 1.2)));
        float ridge = abs(field - (.48 + .038 * sin(j + T)));
        float web = gaussian(ridge, .016 + .012 * uLow.w);
        float webGlow = gaussian(ridge, .055) * .28;
        float fine = gaussian(sin(warp.x * 8.5 + field * 11. + j) * cos(warp.y * 7. - field * 4.2), .045);
        float pulseWave = pow(.5 + .5 * sin(dot(warp, vec3(2.8, 2.1, 1.6)) - T * 1.65 - uHits.x * 2.), 3.0);
        float wander = .38 + .62 * pulseWave;
        vec3 dyeCol = palette(fract(j * .26 + field * .46 + q.y * .15 + uHits.w * .08));
        vec3 sparkCol = mix(dyeCol, vec3(.90, 1.12, 1.10), .44 * pulseWave);
        pigment += (sparkCol * (web * .62 + web * fine * .92) + dyeCol * webGlow) * wander * (.78 + .34 * uCues.z);
        coverage += web * .11;
      }
      for (int i = 0; i < 3; i++) {
        float k = float(i);
        vec2 org = vec2(.34 * sin(T * .55 + k * 2.1), .30 * cos(T * .48 + k * 2.5));
        float dotG = gaussian(length(p - org), .075 + .025 * uLow.x);
        pigment += mix(uE, vec3(1., 1., .95), .38) * dotG * (.42 + .35 * sin(T * 2. + k * 2.));
      }
      float rim = gaussian(r - .978, .026);
      pigment += mix(palette(.50 + .38 * p.x), film(z, 340. + 160. * sin(phi * 3. + T)), .42) * (rim * (.44 + .22 * uLight.z) + f * .32);
      pigment += studioReflection(reflect(vec3(0., 0., -1.), n)) * f * .20;
      gl_FragColor = emit(pigment * uLight.x, clamp(coverage, 0., .92)) * (1. - smoothstep(1.0, 1.07, r));
    }
  `;
})();
