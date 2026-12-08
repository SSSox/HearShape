(() => {
  'use strict';
  const { materials } = window.HearShapeOrbShaders;

  // REBUILT LIQUID GLASS: Sculptural 3D ray-marched organic blown glass that morphs in ALL directions
  // (like Liquid Metal) AND exhibits rich, unmistakable jewel palette color shifts + chromatic caustics!
  materials.liquid = `
    float liquidField(vec3 p) {
      vec3 q = p;
      q.xz = rotation(T * .26 + .18 * sin(T * .41)) * q.xz;
      q.xy = rotation(.20 + .15 * cos(T * .33)) * q.xy;
      float deformAmp = .22 + .24 * min(1.5, uShape.y) + .20 * clamp(uMorph.x + uMorph.y * .6, 0., 1.4) + .16 * uLow.y;
      // Non-repeating 3D organic displacement across the entire glass body
      float surf = organicDisplace3D(q, deformAmp, 2.1);
      float ripple = sin(q.x * 4.4 + q.z * 3.1 + T * .92) * cos(q.y * 4.0 - T * .74) * (.048 + .042 * uLow.z);
      float body = length(q) - (.77 + .04 * uLow.x) + surf + ripple;
      // 3 organically roving liquid glass lobes smoothly fused via smin in different directions
      vec3 b1 = q - vec3(.46 * sin(T * .63 + .5), .40 * cos(T * .51), .32 * sin(T * .74));
      vec3 b2 = q - vec3(-.42 * cos(T * .57), -.38 * sin(T * .69 + 1.1), .30 * cos(T * .48));
      vec3 b3 = q - vec3(.28 * cos(T * .81 + 2.2), -.44 * cos(T * .45), -.36 * sin(T * .62));
      float d1 = length(b1) - (.22 + .06 * uLow.y + .06 * clamp(uMorph.x, 0., 1.2));
      float d2 = length(b2) - (.19 + .05 * uLow.w + .05 * clamp(uMorph.y, 0., 1.2));
      float d3 = length(b3) - (.17 + .05 * uHigh.x + .05 * clamp(uMorph.z, 0., 1.2));
      float blobs = smin(smin(d1, d2, .24), d3, .24);
      return smin(body, blobs, .28) * .54;
    }
    vec3 liquidNormal(vec3 q) {
      vec2 e = vec2(.0075, 0.);
      return normalize(vec3(
        liquidField(q + e.xyy) - liquidField(q - e.xyy),
        liquidField(q + e.yxy) - liquidField(q - e.yxy),
        liquidField(q + e.yyx) - liquidField(q - e.yyx)
      ));
    }
    void main() {
      vec2 p = orbPosition();
      if (length(p) > 1.22) { gl_FragColor = vec4(0); return; }
      vec3 q = vec3(p, 1.18);
      bool hit = false;
      for (int i = 0; i < 44; i++) {
        if (i >= 28 && uDetail < .48) break;
        float gap = liquidField(q);
        if (gap < .0035) { hit = true; break; }
        if (q.z < -1.18) break;
        q.z -= max(.008, gap);
      }
      if (!hit) { gl_FragColor = vec4(0); return; }
      vec3 n = liquidNormal(q);
      vec3 view = vec3(0., 0., 1.);
      float cosTheta = max(n.z, 0.);
      float f = fresnel(cosTheta, .06);
      vec3 refl = reflect(vec3(0., 0., -1.), n);
      // Chromatic RGB refraction vectors through thick liquid glass
      vec3 refrR = refract(vec3(0., 0., -1.), n, .72);
      vec3 refrG = refract(vec3(0., 0., -1.), n, .77);
      vec3 refrB = refract(vec3(0., 0., -1.), n, .82);
      // Deep saturated Murano glass transmission (rich dark valleys + glowing jewel core + razor highlights!)
      float innerDepth = clamp(-liquidField(q + refrG * .42) * 2.6, .08, 1.15);
      float flowField = fbm(domainWarp(q * 2.1, T * .8, .55));
      float palT = sat(.12 + .52 * flowField + .22 * (n.x * .5 + .5) + .16 * n.y);
      vec3 glassBody = palette(palT);
      vec3 deepGlass = pow(max(glassBody, vec3(.01)), vec3(1.65));
      vec3 coreHue = palette(sat(.25 + .65 * (1. - palT)));
      // Sculptural key lighting & backlit translucent Subsurface Scattering
      vec3 lightDir = normalize(vec3(-.48, .70, .54));
      float diff = pow(max(0., dot(n, lightDir)), 1.5);
      vec3 sss = subsurface(view, lightDir, n, .55 + .32 * uLow.x, deepGlass * 1.45);
      // Colored internal caustics dancing inside the dark crystal depth
      float cR = causticPattern(q * 1.55 + refrR * .55);
      float cG = causticPattern(q * 1.55 + refrG * .55);
      float cB = causticPattern(q * 1.55 + refrB * .55);
      vec3 dispCaustic = vec3(cR, cG, cB) * mix(coreHue, glassBody, .55) * .72;
      // Strong crevice ambient occlusion gives deep sculptural 3D relief like Liquid Metal
      float ao = 1. - clamp((.13 - liquidField(q + n * .13)) * 2.2 + (.28 - liquidField(q + n * .28)) * .95, 0., .68);
      // Crisp glossy clearcoat highlights (tight, never washing out body color!)
      vec3 env = studioReflection(refl);
      float specPin = pow(max(0., dot(refl, normalize(vec3(-.38, .68, .62)))), 48.);
      vec3 clearcoat = env * mix(glassBody, vec3(1.), .25) * (.10 + .52 * f) + vec3(1.25, 1.22, 1.28) * specPin * .75;
      vec3 rimGlow = mix(palette(sat(palT + .28)), uE, .45) * pow(1. - cosTheta, 2.6) * (.92 + .35 * uLow.z);
      vec3 col = (vec3(.012, .016, .030) + deepGlass * (.26 + .62 * diff + .34 * innerDepth) + sss * .65 + dispCaustic * (.42 + .26 * uLow.z)) * ao
               + clearcoat + rimGlow;
      float heart = exp(-dot(q.xy, q.xy) * 4.6) * (.28 + .35 * uLow.x + .20 * uAccent);
      col += coreHue * heart * .62;
      gl_FragColor = emit(col * uLight.x, clamp(.62 + .36 * f + .18 * innerDepth, 0., .97));
    }
  `;

  materials.iridescence = `
    float bubbleField(vec3 p) {
      vec3 q = p;
      q.xz = rotation(T * .28) * q.xz;
      q.yz = rotation(.24 * sin(T * .41)) * q.yz;
      float deformAmp = .20 + .22 * min(1.5, uShape.y) + .18 * clamp(uMorph.x + uMorph.y * .5, 0., 1.4);
      float disp = organicDisplace3D(q, deformAmp, 4.3);
      float mainShell = length(q) - .80 + disp;
      vec3 o1 = q - vec3(.38 * sin(T * .77), .32 * cos(T * .63), .24 * sin(T * .51));
      vec3 o2 = q - vec3(-.34 * cos(T * .69), -.30 * sin(T * .81), -.22 * cos(T * .58));
      float inner = smin(length(o1) - (.26 + .05 * uLow.y), length(o2) - (.22 + .05 * uLow.w), .24);
      return smin(mainShell, inner, .26) * .56;
    }
    void main() {
      vec2 p = orbPosition();
      if (length(p) > 1.20) { gl_FragColor = vec4(0); return; }
      vec3 ray = vec3(0., 0., -1.);
      vec3 q = vec3(p, 1.18);
      bool hit = false;
      for (int i = 0; i < 40; i++) {
        if (i >= 24 && uDetail < .48) break;
        float gap = bubbleField(q);
        if (gap < .004) { hit = true; break; }
        if (q.z < -1.16) break;
        q.z -= max(.009, gap);
      }
      vec3 col = vec3(0.);
      float cover = 0.;
      if (hit) {
        vec2 e = vec2(.008, 0.);
        vec3 n = normalize(vec3(
          bubbleField(q + e.xyy) - bubbleField(q - e.xyy),
          bubbleField(q + e.yxy) - bubbleField(q - e.yxy),
          bubbleField(q + e.yyx) - bubbleField(q - e.yyx)
        ));
        float cosTheta = max(n.z, 0.);
        float f = fresnel(cosTheta, .06);
        vec3 w = domainWarp(q * 2.4, T, .55 + .35 * uCues.x);
        float flow = fbm(w);
        float thick1 = 240. + 520. * flow + 140. * sin(q.y * 5. - T * .9 + uHits.w * 2.);
        float thick2 = 380. + 420. * (1. - flow) + 90. * cos(q.x * 6. + T * .7);
        vec3 oil = mix(film(cosTheta, thick1), film(cosTheta, thick2), .45);
        vec3 basePal = palette(fract(flow + uPhrase.x * .20 + q.x * .25));
        // Strong palette tint blended with soap-bubble interference
        vec3 surf = mix(basePal, oil * mix(vec3(1.), basePal * 1.4, .45), .55);
        vec3 refl = reflect(ray, n);
        vec3 sss = subsurface(vec3(0., 0., 1.), normalize(vec3(.4, .7, .5)), n, .82, mix(basePal, oil, .35));
        col += surf * (.28 + .74 * f + .28 * (1. - cosTheta));
        col += sss * (.52 + .42 * uLow.w);
        col += studioReflection(refl) * (.18 + .58 * f);
        col += mix(oil, basePal, .45) * causticPattern(q * 1.8 + refl * .25) * .36;
        cover = .28 + .54 * f;
      }
      for (int i = 0; i < 3; i++) {
        float j = float(i);
        vec2 vr = organicWarp2D(rotation(j * 1.15 + .26 * sin(T * .38 + j)) * p, .16, j * 3.1);
        vr.y *= 1.18 + .16 * sin(j * 1.7 + T * .25);
        float vd = length(vr) / (1.02 - j * .09);
        if (vd > 1.01) continue;
        float vz = sqrt(max(0., 1. - vd * vd));
        float edge = gaussian(vd - .986, max(screenAA() * 1.4, .011));
        vec3 veilCol = mix(palette(fract(j * .32 + vr.x * .3 + .5)), film(vz, 260. + 400. * (.5 + .5 * sin(vr.x * 4. + j - T * .7))), .48);
        col += veilCol * (edge * .54 + pow(1. - vz, 3.2) * .18) * (1. - cover * .45);
        cover += edge * .14;
      }
      gl_FragColor = emit(col * uLight.x, clamp(cover, 0., .94));
    }
  `;

  // REBUILT PRISMATIC: Wildly morphing 3D ray-marched multi-crystal faceted cluster!
  // Independent crystal spires extrude, tilt, twist & shatter in ALL directions with RGB diamond dispersion!
  materials.prism = `
    // Sharp faceted octahedron/prism SDF
    float sdCrystalSpire(vec3 p, vec3 axis, float len, float rad, float twist) {
      vec3 zAxis = normalize(axis);
      vec3 up = abs(zAxis.y) < .9 ? vec3(0., 1., 0.) : vec3(1., 0., 0.);
      vec3 xAxis = normalize(cross(up, zAxis));
      vec3 yAxis = cross(zAxis, xAxis);
      vec3 q = vec3(dot(p, xAxis), dot(p, yAxis), dot(p, zAxis));
      q.xy = rotation(twist + q.z * .85) * q.xy;
      // Hexagonal beveled crystal cross-section tapering cleanly to a sharp tip
      vec2 a = abs(q.xy);
      float hex = max(a.x * .866025 + a.y * .5, a.y);
      float taper = clamp(1. - max(0., q.z) / max(.25, len), .04, 1.25);
      float dSide = hex - rad * taper;
      float dCap = max(q.z - len, -q.z - len * .55);
      return max(dSide, dCap);
    }

    float prismField(vec3 p) {
      vec3 q = p;
      q.xz = rotation(T * .30 + .22 * sin(T * .47)) * q.xz;
      q.xy = rotation(-.22 + .18 * cos(T * .39)) * q.xy;
      float m0 = clamp(uMorph.x, 0., 1.35);
      float m1 = clamp(uMorph.y, 0., 1.35);
      float m2 = clamp(uMorph.z, 0., 1.35);
      float dAmp = min(1.5, uShape.y);

      // Central faceted crystal core (compact so the 5 dramatic asymmetrical crystal spires dominate the silhouette!)
      vec3 coreQ = q;
      coreQ += vec3(
        sin(q.y * 3.1 + T * .71) * .10,
        cos(q.z * 2.9 - T * .63) * .10,
        sin(q.x * 3.3 + T * .57) * .10
      ) * (.6 + .5 * dAmp);
      float oct = (abs(coreQ.x) + abs(coreQ.y) + abs(coreQ.z) - (.80 + .12 * uLow.x + .12 * m0)) * .577;
      float box = max(max(abs(coreQ.x), abs(coreQ.y)), abs(coreQ.z)) - (.50 + .10 * m1);
      float core = max(oct, box * .92);

      // 5 bold, sculpted asymmetric crystal prisms shooting out in wildly different 3D directions!
      float g1 = .68 + .42 * (.5 + .5 * sin(T * .92 + .4)) + .26 * uLow.y + .24 * m0;
      float g2 = .64 + .44 * (.5 + .5 * cos(T * .79 + 1.9)) + .26 * uLow.w + .24 * m1;
      float g3 = .62 + .42 * (.5 + .5 * sin(T * 1.04 + 3.5)) + .24 * uHigh.x + .26 * m2;
      float g4 = .60 + .40 * (.5 + .5 * cos(T * .71 + 4.8)) + .22 * uHits.x + .20 * m0;
      float g5 = .58 + .38 * (.5 + .5 * sin(T * .85 + 2.6)) + .24 * uSpatial.z + .22 * m1;

      vec3 dir1 = normalize(vec3(.80 + .45 * sin(T * .58), .52 + .48 * cos(T * .44), .34));
      vec3 dir2 = normalize(vec3(-.76, .64 + .45 * sin(T * .66), -.42 + .36 * cos(T * .52)));
      vec3 dir3 = normalize(vec3(.34 + .46 * cos(T * .61), -.84, .56 + .38 * sin(T * .48)));
      vec3 dir4 = normalize(vec3(-.70 + .42 * sin(T * .52), -.52, .60 * cos(T * .41)));
      vec3 dir5 = normalize(vec3(.26 + .38 * sin(T * .73), .44 * cos(T * .64), -.88));

      float s1 = sdCrystalSpire(q, dir1, g1, .34 + .08 * uLow.x, T * .46);
      float s2 = sdCrystalSpire(q, dir2, g2, .32 + .07 * uLow.z, -T * .42);
      float s3 = sdCrystalSpire(q, dir3, g3, .31 + .07 * uHigh.x, T * .54);
      float s4 = sdCrystalSpire(q, dir4, g4, .30 + .06 * uLow.y, -T * .48);
      float s5 = sdCrystalSpire(q, dir5, g5, .28 + .06 * uLow.w, T * .39);

      float cluster = smin(core, s1, .048);
      cluster = smin(cluster, s2, .048);
      cluster = smin(cluster, s3, .048);
      cluster = smin(cluster, s4, .048);
      cluster = smin(cluster, s5, .048);
      return cluster * .62;
    }

    vec3 prismNormal(vec3 q) {
      vec2 e = vec2(.006, 0.);
      return normalize(vec3(
        prismField(q + e.xyy) - prismField(q - e.xyy),
        prismField(q + e.yxy) - prismField(q - e.yxy),
        prismField(q + e.yyx) - prismField(q - e.yyx)
      ));
    }

    void main() {
      vec2 p = orbPosition();
      if (length(p) > 1.28) { gl_FragColor = vec4(0); return; }
      vec3 ray = vec3(0., 0., -1.);
      vec3 q = vec3(p, 1.32);
      bool hit = false;
      for (int i = 0; i < 46; i++) {
        if (i >= 28 && uDetail < .48) break;
        float gap = prismField(q);
        if (gap < .0035) { hit = true; break; }
        if (q.z < -1.30) break;
        q.z -= max(.008, gap);
      }
      if (!hit) { gl_FragColor = vec4(0); return; }

      vec3 n = prismNormal(q);
      // Detect sharp crystalline facet creases by comparing normal divergence
      vec2 ce = vec2(.022, 0.);
      vec3 nX = prismNormal(q + ce.xyy);
      vec3 nY = prismNormal(q + ce.yxy);
      float crease = clamp((length(n - nX) + length(n - nY)) * 1.15, 0., 1.);

      float cosTheta = max(n.z, 0.);
      float f = fresnel(cosTheta, .09);
      vec3 refl = reflect(ray, n);

      // True 3-channel RGB prismatic spectral dispersion
      vec3 refrR = refract(ray, n, 1. / 1.48);
      vec3 refrG = refract(ray, n, 1. / 1.58);
      vec3 refrB = refract(ray, n, 1. / 1.69);
      float rCh = studioReflection(refrR).r;
      float gCh = studioReflection(refrG).g;
      float bCh = studioReflection(refrB).b;
      vec3 dispersed = vec3(rCh, gCh, bCh);

      // Deep royal crystal jewel body + sharp spectral fire (NOT chalky grey!)
      float facetPhase = sat(.5 + .36 * n.x + .30 * n.y - .26 * n.z);
      vec3 jewelTint = palette(facetPhase);
      vec3 deepJewel = pow(max(jewelTint, vec3(.01)), vec3(1.65));
      float facetLight = .18 + .82 * pow(max(0., dot(n, normalize(vec3(-.42, .68, .60)))), 1.4);
      vec3 spectral = mix(jewelTint, film(cosTheta, 250. + facetPhase * 320. + length(q) * 140.), .36);
      float thickness = clamp(-prismField(q + refrG * .35) * 2.8, .12, 1.15);
      float focus = causticPattern(q * 1.75 + refrG * .45);
      float ao = 1. - clamp((.11 - prismField(q + n * .11)) * 2.4, 0., .65);
      // Razor-thin luminous crystal bevels (thresholded so flat faces stay dark & jewel-rich)
      float sharpCrease = smoothstep(.22, .85, crease);

      vec3 body = (vec3(.012, .014, .028) + deepJewel * (.28 + .72 * facetLight + .28 * thickness)
                 + dispersed * deepJewel * .62) * ao;
      body += studioReflection(refl) * mix(jewelTint, vec3(1.), .25) * (.10 + .46 * f);
      body += spectral * (focus * .48 + sharpCrease * (.88 + .35 * uHigh.x));
      body += mix(uE, vec3(1.15), .45) * pow(max(0., dot(refl, normalize(vec3(-.32, .72, .62)))), 42.) * (.72 + uAccent * .45);
      gl_FragColor = emit(body * uLight.x, clamp(.68 + .28 * f + sharpCrease * .35, 0., .98));
    }
  `;

  materials.metal = `
    float metalField(vec3 p) {
      p.xz = rotation(T * .34 + .22 * sin(T * .57)) * p.xz;
      p.xy = rotation(.26 + .14 * sin(T * .43)) * p.xy;
      float wave = sin(p.x * 5.8 + p.y * 2.8 + T * 1.05) * sin(p.y * 4.5 - p.z * 3.8 - T * .68);
      wave += .42 * sin(p.z * 7.4 + p.y * 5.1 + T * .56);
      float organic = organicDisplace3D(p, .16 + .16 * min(1.5, uShape.y), 6.2);
      float spikeAmp = .035 + .075 * uLow.x + .065 * uSpatial.w + .085 * clamp(uMorph.x, 0., 1.2);
      float spikes = pow(.5 + .5 * sin(p.x * 8.5 + T * .9) * cos(p.y * 8.5 - T * .7) * sin(p.z * 8.5 + T * .6), 2.2);
      float core = length(p * vec3(.96 - .13 * clamp(uMorph.x, 0., 1.2), 1.08 + .18 * clamp(uMorph.y, 0., 1.2), 1.)) - .76;
      core += wave * (.072 + .040 * min(1.5, uShape.y) + .040 * uLow.y + .082 * clamp(uMorph.z, 0., 1.2)) + organic - spikes * spikeAmp;
      vec3 d1 = p - vec3(.52 * cos(T * .82), .36 * sin(T * .64), .24 * sin(T * .71));
      vec3 d2 = p - vec3(-.44 * sin(T * .69), -.34 * cos(T * .77), -.26 * cos(T * .58));
      float drops = smin(length(d1) - (.16 + .04 * uLow.y), length(d2) - (.14 + .035 * uLow.w), .20);
      return smin(core, drops, .22) * .50;
    }
    void main() {
      vec2 p = orbPosition();
      if (length(p) > 1.20) { gl_FragColor = vec4(0); return; }
      vec3 q = vec3(p, 1.18);
      bool hit = false;
      for (int i = 0; i < 44; i++) {
        if (i >= 28 && uDetail < .48) break;
        float gap = metalField(q);
        if (gap < .0032) { hit = true; break; }
        if (q.z < -1.16) break;
        q.z -= max(.0075, gap);
      }
      if (!hit) { gl_FragColor = vec4(0); return; }
      vec2 e = vec2(.0075, 0.);
      vec3 n = normalize(vec3(
        metalField(q + e.xyy) - metalField(q - e.xyy),
        metalField(q + e.yxy) - metalField(q - e.yxy),
        metalField(q + e.yyx) - metalField(q - e.yyx)
      ));
      vec3 r = reflect(vec3(0., 0., -1.), n);
      float cosTheta = max(n.z, 0.);
      float f = fresnel(cosTheta, .76);
      float ao = 1. - clamp((.12 - metalField(q + n * .12)) * 2.1 + (.26 - metalField(q + n * .26)) * .85, 0., .72);
      float brushed = noise(vec3(q.x * 14., q.y * 36., q.z * 14.));
      vec3 rAniso = normalize(r + vec3(.03, .09, -.05) * (brushed - .5));
      float horizon = gaussian(r.y + .12 + .18 * r.x, .10);
      vec3 chromeTint = mix(vec3(.78, .84, .92), palette(.22 + .38 * r.y + .24 * r.x), .62);
      vec3 steel = vec3(.014, .019, .032) + chromeTint * (.16 + .40 * f);
      steel += studioReflection(rAniso) * chromeTint * (.86 + .34 * f);
      steel += palette(.58 + .28 * r.y) * horizon * (.94 + .24 * uLow.z);
      steel += mix(palette(fract(.3 + r.x * .4)), film(cosTheta, 410. + noise(q * 5.) * 380.), .52) * pow(1. - cosTheta, 2.4) * (.48 + .28 * uInstruments.z);
      steel *= ao;
      gl_FragColor = emit(steel * uLight.x, .99);
    }
  `;
})();
