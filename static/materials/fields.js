(() => {
  'use strict';
  const { materials } = window.HearShapeOrbShaders;

  materials.plasma = `
    void main() {
      vec2 rawP = orbPosition();
      float morphAmp = .16 + .24 * clamp(uMorph.x + uMorph.y * .5, 0., 1.4) + .12 * min(1.4, uShape.y);
      vec2 p = organicWarp2D(rawP, morphAmp, 2.8);
      float d = length(p);
      if (d > 1.24) { gl_FragColor = vec4(0); return; }
      float z = sqrt(max(0., 1. - min(1., d * d)));
      vec3 pos = normalize(vec3(p, max(z, .012)));
      float f = fresnel(z, .06);
      vec3 fog = vec3(0.);
      float coreGlow = gaussian(d, .26 + .06 * uLow.x) * (.62 + .52 * uLow.x + .42 * uHits.x);
      fog += mix(uA, vec3(1., .95, 1.), .42) * coreGlow;
      for (int i = 0; i < 10; i++) {
        if (i >= 5 && uDetail < .62) break;
        float k = float(i), depth = mix(-z, z, (k + .5) / 10.);
        vec3 plume = vec3(p * 2.5, depth * 2.1);
        plume.xy = rotation(T * .28 + depth * .95) * plume.xy;
        vec3 warped = domainWarp(plume, T, .58);
        float gas = smoothstep(.42, .80, fbm(warped));
        float channel = gaussian(plume.y + .62 * sin(plume.x * 2.1 + T * .62 + depth), .34);
        fog += palette(.38 + .46 * sin(plume.x + depth)) * gas * channel * .13 * z;
      }
      vec3 arcs = vec3(0.);
      for (int i = 0; i < 6; i++) {
        if (i >= 4 && uDetail < .46) break;
        float j = float(i);
        vec3 q = pos;
        q.xy = rotation(j * 1.12 + T * .26) * q.xy;
        q.yz = rotation(j * .79 - .41 + sin(T * .64 + j) * .54) * q.yz;
        float a = atan(q.z, q.x);
        float jitter = (fbm(vec3(a * 3.5 + j * 4.1, T * 2.4, j)) - .5) * (.20 + .14 * uHigh.y + .12 * uSpatial.w);
        float branch = sin(a * 7. + j * 4.3 + T * .98) * .075 + jitter
                     + sin(a * 23. - T * 1.72 + j) * (.022 + .022 * uHigh.y);
        float arc = q.y - branch;
        float gate = .30 + .70 * smoothstep(-.64, -.08, cos(a * 1.4 + j + T * .40));
        float filament = gaussian(arc, max(screenAA() * 1.0, .014));
        float corona = gaussian(arc, .068 + .028 * uCues.w);
        float fork = gaussian(arc - .11 * sin(a * 3.2 + j) - jitter * .6, .012 + .007 * uHigh.x) * smoothstep(-.05, .82, sin(a * 4.5 + j));
        vec3 ion = palette(fract(.18 + j * .28 + a * .22 + uHits.w * .14));
        float surge = .52 + .48 * smoothstep(-.35, .78, sin(a * 3. + T * 1.9 + j + .35 * sin(uPhrase.w * TAU) * uLow.x));
        float rimFade = (1. - smoothstep(1.01, 1.18, d)) * (.58 + .42 * z);
        vec3 whiteCore = mix(ion, vec3(1.32, 1.28, 1.42), .55);
        arcs += gate * rimFade * (ion * (.52 * corona + .60 * fork) + whiteCore * filament * (1.0 + .52 * surge));
        float contact = gaussian(d - .98, .048) * filament * (1. + uHits.y * .85);
        arcs += mix(ion, vec3(1.), .48) * contact * .64;
      }
      vec3 shell = palette(.36 + p.x * .28) * (gaussian(d - .985, .032) * .45 + f * .35)
                 + studioReflection(reflect(vec3(0., 0., -1.), pos)) * f * .22 * (1. - smoothstep(.99, 1.04, d));
      gl_FragColor = emit((arcs * (.84 + .22 * uAccent) + fog + shell) * uLight.x, clamp(.14 * z + coreGlow * .35 + f * .32, 0., .86));
    }
  `;

  materials.hyperwave = `
    uniform sampler2D uSpectrum, uWave;
    void main() {
      vec2 rawP = orbPosition();
      float morphAmp = .14 + .22 * clamp(uMorph.x + uMorph.y * .6, 0., 1.3) + .10 * min(1.4, uShape.y);
      vec2 p = organicWarp2D(rotation(.16 + .08 * sin(T * .55) + .45 * clamp(uMorph.y, 0., 1.2)) * rawP, morphAmp, 4.9);
      float d = length(p);
      if (d > 1.44) { gl_FragColor = vec4(0); return; }
      float a = atan(p.y, p.x);
      float dial = .5 + .5 * sin(a);
      float s = texture2D(uSpectrum, vec2(dial, .5)).r;
      float s2 = texture2D(uSpectrum, vec2(fract(dial + .18), .5)).r;
      float wU = clamp(.5 + p.x * .38, 0., 1.);
      float carrier = texture2D(uWave, vec2(wU, .5)).r * 2. - 1.;
      float carrierL = texture2D(uWave, vec2(clamp(wU - .025, 0., 1.), .5)).r * 2. - 1.;
      float amp = .15 + .50 * uLow.w + .22 * clamp(uMorph.x, 0., 1.2);
      float waveMain = p.y - carrier * amp - .14 * clamp(uMorph.y, 0., 1.2) * sin(p.x * 4.2 + T);
      float waveMirror = p.y + carrierL * amp * .62 + .09 * sin(p.x * 6. - T * 1.4);
      float gate = 1. - smoothstep(.76, 1.38, abs(p.x));
      float innerMask = 1. - smoothstep(.84, .92, d);
      vec2 gridP = vec2(p.x / max(.22, abs(p.y) + .26), 1. / max(.22, abs(p.y) + .26) + T * 1.3);
      float gridLine = max(gaussian(fract(gridP.x * 1.2) - .5, .04), gaussian(fract(gridP.y * .9) - .5, .04));
      vec3 synthGrid = mix(uA, uB, smoothstep(-.6, .6, p.y)) * gridLine * innerMask * (.14 + .22 * uLow.x) * (1. - gaussian(p.y, .14));
      vec3 tint = palette(.5 + .36 * sin(a + .45 + T * .22));
      float ring1 = gaussian(d - .86 - .13 * s, .022);
      float ring1Core = gaussian(d - .86 - .13 * s, max(screenAA() * 1.1, .006));
      float ring2 = gaussian(d - 1.07 - .10 * s2, .017 + .012 * uLow.x);
      float ticks = pow(.5 + .5 * cos(a * 72.), 12.) * gaussian(d - 1.18 - s * .095, .046);
      float innerHalo = gaussian(d - .72, .09) * (.18 + .20 * uPhrase.x);
      float split = (.012 + .026 * uHits.x + .020 * uSpatial.w);
      float lineR = gaussian(waveMain + split, max(.011, screenAA()));
      float lineG = gaussian(waveMain, max(.010, screenAA()));
      float lineB = gaussian(waveMain - split, max(.011, screenAA()));
      vec3 waveCol = vec3(lineR, lineG, lineB) * mix(uE, vec3(1.), .44) * .86
                   + palette(.18 + .58 * (p.x * .5 + .5)) * gaussian(waveMain, .078 + .035 * uLow.z) * .52
                   + uD * (gaussian(waveMirror, .016) * .48 + gaussian(waveMirror, .065) * .22);
      waveCol *= gate;
      vec3 col = synthGrid + tint * (ring1 * .68 + ring2 * .66 + ticks * .72)
               + mix(tint, vec3(1.), .48) * ring1Core * .62 + waveCol + uA * innerHalo;
      float alpha = clamp(innerMask * .18 + ring1 * .45 + lineG * gate * .6, 0., .88);
      gl_FragColor = emit(col * uLight.x, alpha);
    }
  `;

  materials.fractal = `
    void main() {
      vec2 rawP = orbPosition();
      float morphAmp = .18 + .26 * clamp(uMorph.x + uMorph.y * .6, 0., 1.4) + .12 * min(1.4, uShape.y);
      vec2 p = organicWarp2D(rotation(T * .16) * rawP, morphAmp, 8.3);
      float r = length(p);
      if (r > 1.24) { gl_FragColor = vec4(0); return; }
      float a = atan(p.y, p.x);
      float sector = .785398;
      float folded = abs(mod(a + .33 + .22 * clamp(uMorph.x, 0., 1.2) * sin(a * 5. + T), sector) - sector * .5);
      vec2 z = r * vec2(cos(folded), sin(folded));
      vec3 radiance = vec3(0.);
      float minTrap = 9.;
      float minAxis = 9.;
      for (int i = 0; i < 9; i++) {
        if (i >= 5 && uDetail < .46) break;
        float j = float(i);
        vec2 center = vec2(.35 + .042 * sin(T * .64 + j * .88), .16 + .038 * uLow.z + .024 * cos(T * .5 + j));
        z = abs(rotation(.38 + .028 * sin(T + j) + clamp(uMorph.z, 0., 1.2) * .14) * z) - center;
        float d2 = dot(z, z);
        if (d2 < .24) z /= max(.065, d2 * 2.2);
        float ridge = abs(length(z) - (.275 + .024 * uLow.y));
        minTrap = min(minTrap, ridge);
        minAxis = min(minAxis, min(abs(z.x), abs(z.y)));
        float fine = gaussian(ridge, max(screenAA() * 1.15, .012 + .006 * uHigh.x + j * .0016));
        float crease = gaussian(min(abs(z.x), abs(z.y)), .0085 + j * .0022);
        float facetGlow = gaussian(ridge, .052) * .36;
        vec3 hue = palette(fract(.12 + j * .145 + uHits.w * .14 + d2 * .12));
        vec3 hot = mix(hue, vec3(1., .98, 1.), .32 * fine);
        radiance += (hot * fine * 1.05 + hue * (crease * .38 + facetGlow)) * (1. - j * .055);
        z *= 1.29 + .055 * uPhrase.x;
      }
      float silhouette = 1. - smoothstep(.88, 1.22, r);
      float jewel = exp(-minTrap * 10.) * .68 + exp(-minAxis * 14.) * .42;
      radiance += mix(uE, palette(sat(.5 + .4 * sin(a * 2. + T))), .5) * jewel * (.75 + .55 * uAccent);
      radiance = (radiance + uB * gaussian(r - .36, .34) * .34) * silhouette;
      gl_FragColor = emit(radiance * uLight.x, clamp((.18 + jewel * .58) * silhouette, 0., .92));
    }
  `;

  materials.singularity = `
    void main() {
      vec2 rawP = rotation(.21 + .14 * sin(T * .29)) * orbPosition();
      vec2 p = organicWarp2D(rawP, .09 + .14 * clamp(uMorph.y + uMorph.z * .5, 0., 1.2), 12.1);
      float r = length(p);
      if (r > 1.44) { gl_FragColor = vec4(0); return; }
      float horizon = .44 + .07 * uLow.x + .09 * clamp(uMorph.x, 0., 1.2);
      float a = atan(p.y, p.x);
      float behindMask = smoothstep(horizon - .01, horizon + .025, r);
      float tilt = max(1.45, 3.05 - .50 * uHigh.w - .75 * clamp(uMorph.y, 0., 1.2));
      float diskR = length(vec2(p.x, p.y * tilt));
      float mainDisk = gaussian(diskR - .90, .18 + .08 * uLow.y + .11 * clamp(uMorph.z, 0., 1.2));
      float archRadius = horizon + .065 + .075 * smoothstep(-.2, .9, abs(p.y) / max(r, .01));
      float lensedUpper = gaussian(r - archRadius, .065 + .035 * uLow.z) * smoothstep(-.12, .35, p.y);
      float lensedLower = gaussian(r - (archRadius - .015), .055 + .03 * uLow.z) * smoothstep(-.12, .35, -p.y);
      float lensedHalo = (lensedUpper * 1.05 + lensedLower * .72) * behindMask;
      float swirlAngle = a * 3. - T * 2.3 + 4.2 / max(.3, r);
      float plasma = .5 + .5 * sin(diskR * 42. - T * 2.8 + swirlAngle + sin(a * 4. - T) * 1.4);
      float turb = fbm(vec3(cos(a) * 3.2, sin(a) * 3.2, r * 4.5 - T * .9));
      float streaks = mix(plasma, turb, .52);
      float doppler = clamp(.55 - .48 * (p.x / max(r, .15)), .15, 1.32);
      float frontSide = smoothstep(-.16, .10, -p.y);
      vec3 hotTint = mix(palette(sat(.22 + .38 * streaks + .24 * doppler)), vec3(1.30, 1.22, 1.08), clamp((doppler - .85) * .85, 0., .58));
      vec3 accretion = hotTint * mainDisk * max(behindMask, frontSide) * (.62 + .54 * streaks) * doppler;
      vec3 lensedCol = mix(palette(sat(.32 + .42 * turb)), vec3(1.12, .98, .84), .28) * lensedHalo * (.65 + .45 * turb) * (.75 + .35 * doppler);
      float photonRing = gaussian(r - (horizon + .018), max(screenAA() * 1.2, .014));
      float photonGlow = gaussian(r - (horizon + .045), .055 + .02 * uLight.z);
      vec3 ringCol = mix(palette(.48 + .38 * cos(a - .4)), vec3(1.26, 1.15, 1.0), .48) * photonRing * (1.12 + .42 * uAccent)
                   + palette(.58 + .32 * sin(a)) * photonGlow * .42;
      float outerAura = gaussian(r - (horizon + .18), .22) * .16 * behindMask;
      vec3 col = (accretion + lensedCol + ringCol + uD * outerAura) * (.86 + .18 * uPhrase.y);
      float shadow = (1. - smoothstep(horizon - .010, horizon + .012, r)) * .98 * (1. - frontSide * mainDisk * .78);
      gl_FragColor = emit(col * uLight.x, max(shadow, clamp((mainDisk + lensedHalo + photonRing) * .65, 0., .92)));
    }
  `;

  materials.vortex = `
    uniform sampler2D uSpectrum;
    void main() {
      vec2 rawP = orbPosition();
      float morphAmp = .16 + .24 * clamp(uMorph.x + uMorph.z * .5, 0., 1.3) + .12 * min(1.4, uShape.y);
      vec2 p = organicWarp2D(rawP, morphAmp, 14.6);
      float r = length(p), a = atan(p.y, p.x);
      if (r > 1.42) { gl_FragColor = vec4(0); return; }
      float s = texture2D(uSpectrum, vec2(.5 + .5 * sin(a), .5)).r;
      float funnelTwist = a * 3. + 3.8 / max(.18, r) - T * 1.45;
      vec3 wPos = domainWarp(vec3(cos(funnelTwist) * r * 2.2, sin(funnelTwist) * r * 2.2, r * 2.8 - T * .45), T, .58);
      float mist = fbm(wPos);
      float wellFade = smoothstep(.04, .34, r) * (1. - smoothstep(.85, 1.38, r));
      vec3 col = palette(fract(.15 + r * .48 + mist * .35 - T * .12)) * mist * wellFade * (.42 + .35 * uLight.z);
      float throat = gaussian(r, .20 + .05 * uLow.x) * (.55 + .52 * uHits.x);
      col += mix(uE, vec3(1., .96, 1.), .44) * throat;
      for (int i = 0; i < 6; i++) {
        if (i >= 4 && uDetail < .46) break;
        float j = float(i);
        float twirl = a * (4. + j * .82) - T * (.95 + .22 * j) + j * 2.15;
        float ext = .24 + .14 * uPhrase.x + s * .29 + clamp(uMorph.z, 0., 1.2) * .22;
        float ridge = .42 + j * .095 + clamp(uMorph.x, 0., 1.2) * .14 * cos(a * 2. - T * .62)
                    + ext * sin(twirl) * (.28 + .72 * sin(a * 2. + j) * sin(a * 2. + j));
        float stream = gaussian(r - ridge, .054 + .022 * uLow.z);
        float laceR = gaussian(r - (ridge + .012) + sin(a * 24. + T * 1.4 + j) * .024, .013);
        float laceG = gaussian(r - ridge + sin(a * 24. + T * 1.4 + j) * .024, .012);
        float laceB = gaussian(r - (ridge - .012) + sin(a * 24. + T * 1.4 + j) * .024, .013);
        float gate = .50 + .50 * sin(a * 2. + T * .58 + j * 2.);
        vec3 dyeCol = palette(.5 + .46 * sin(a + j * .86 - T * .31));
        vec3 chromaLace = vec3(laceR, laceG, laceB) * mix(dyeCol, vec3(1.), .36);
        col += gate * (dyeCol * .42 * stream + chromaLace * .50) * (1. + s * .50);
      }
      gl_FragColor = emit(col * uLight.x, clamp(throat * .58 + wellFade * mist * .45, 0., .85));
    }
  `;
})();
