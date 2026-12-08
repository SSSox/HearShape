(() => {
  'use strict';

  const shaders = window.HearShapeOrbShaders;
  const { byId, clamp, tau } = window.HearShapeVisualPresets;

  function compile(gl, vertex, fragment) {
    const program = gl.createProgram();
    try {
      for (const [type, source] of [[gl.VERTEX_SHADER, vertex], [gl.FRAGMENT_SHADER, fragment]]) {
        const shader = gl.createShader(type);
        gl.shaderSource(shader, source);
        gl.compileShader(shader);
        const compiled = gl.getShaderParameter(shader, gl.COMPILE_STATUS);
        const message = compiled ? '' : gl.getShaderInfoLog(shader);
        if (compiled) gl.attachShader(program, shader);
        gl.deleteShader(shader);
        if (!compiled) throw new Error(message);
      }
      gl.linkProgram(program);
      if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(program));
      const uniforms = {};
      for (let i = 0; i < gl.getProgramParameter(program, gl.ACTIVE_UNIFORMS); i++) {
        const name = gl.getActiveUniform(program, i).name;
        uniforms[name] = gl.getUniformLocation(program, name);
      }
      return {
        program, uniforms, pos: gl.getAttribLocation(program, 'aPos'),
        seed: gl.getAttribLocation(program, 'aSeed'),
      };
    } catch (error) {
      gl.deleteProgram(program);
      throw error;
    }
  }

  function texture(gl, format, width, height, data = null, type = gl.UNSIGNED_BYTE, internalFormat = format) {
    const result = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, result);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.texImage2D(gl.TEXTURE_2D, 0, internalFormat, width, height, 0, format, type, data);
    return result;
  }

  function seededPoints(count) {
    const values = new Float32Array(count * 4);
    let seed = 38712527;
    const random = () => {
      seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
      return seed / 4294967296;
    };
    for (let i = 0; i < count; i++) {
      const strata = i % 96;
      const y = (strata + random() * .44) / 48 - 1;
      const bearing = (i * .61803398875 + random() * .007) * tau;
      const radius = .79 + .21 * Math.pow(random(), .65);
      const ring = Math.sqrt(1 - y * y) * radius;
      values.set([ring * Math.cos(bearing), y * radius, ring * Math.sin(bearing), random()], i * 4);
    }
    return values;
  }

  class OrbGL {
    constructor(gl, isWebGL2 = false) {
      this.gl = gl;
      this.isWebGL2 = Boolean(isWebGL2);
      const maxTex = Number(gl.getParameter?.(gl.MAX_TEXTURE_SIZE)) || 2048;
      this.maxRenderSize = Math.min(4096, Math.max(1024, maxTex));
      this.programs = {};
      this.materialUse = new Map();
      this.sequence = 0;
      try {
        this.quad = gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER, this.quad);
        gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
        this.points = gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER, this.points);
        gl.bufferData(gl.ARRAY_BUFFER, seededPoints(12000), gl.STATIC_DRAW);
        this.spectrumData = new Uint8Array(48);
        this.spectrum = texture(gl, gl.LUMINANCE, 48, 1, this.spectrumData);
        this.waveData = new Uint8Array(48);
        this.wave = texture(gl, gl.LUMINANCE, 48, 1, this.waveData);
        this.particleEngine = new window.HearShapeOrbParticles(this, compile);
        this.lighting = new window.HearShapeOrbLighting(this, texture, compile);
        this.milkdrop = window.HearShapeOrbMilkdrop ? new window.HearShapeOrbMilkdrop(this, texture, compile) : null;
        this.scene = texture(gl, gl.RGBA, 1, 1, null, this.lighting.type, this.lighting.internalFormat);
        this.target = gl.createFramebuffer();
        gl.bindFramebuffer(gl.FRAMEBUFFER, this.target);
        gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, this.scene, 0);
        gl.bindFramebuffer(gl.FRAMEBUFFER, null);
        this.programs.liquid = compile(gl, shaders.vertex, shaders.common + shaders.materials.liquid);
        this.programs.points = compile(gl, shaders.pointVertex, shaders.pointFragment);
        this.programs.weighted = compile(gl, shaders.vertex, shaders.weightedLayer);
        gl.clearColor(0, 0, 0, 0);
        this.width = 1;
        this.height = 1;
      } catch (error) {
        this.dispose();
        throw error;
      }
    }

    prepare(style) {
      if (!shaders.materials[style]) return;
      this.programs[style] ??= compile(this.gl, shaders.vertex, shaders.common + shaders.materials[style]);
      this.materialUse.set(style, this.sequence);
    }

    resize(width, height) {
      if (this.width === width && this.height === height) return;
      this.width = width;
      this.height = height;
      const gl = this.gl;
      gl.bindTexture(gl.TEXTURE_2D, this.scene);
      gl.texImage2D(gl.TEXTURE_2D, 0, this.lighting.internalFormat, width, height, 0, gl.RGBA, this.lighting.type, null);
      if (this.scratch) {
        gl.bindTexture(gl.TEXTURE_2D, this.scratch);
        gl.texImage2D(gl.TEXTURE_2D, 0, this.lighting.internalFormat, width, height, 0, gl.RGBA, this.lighting.type, null);
      }
    }

    ensureScratch() {
      if (this.scratch) return;
      const { gl } = this;
      this.scratch = texture(gl, gl.RGBA, this.width, this.height, null, this.lighting.type, this.lighting.internalFormat);
      this.scratchTarget = gl.createFramebuffer();
      gl.bindFramebuffer(gl.FRAMEBUFFER, this.scratchTarget);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, this.scratch, 0);
    }

    bind(layer, width, height, state) {
      const { gl } = this;
      const { uniforms: u } = layer;
      gl.useProgram(layer.program);
      gl.uniform2f(u.uAspect ?? null, width / Math.min(width, height), height / Math.min(width, height));
      gl.uniform1f(u.uTime ?? null, state.time);
      gl.uniform1f(u.uDetail ?? null, state.detail);
      gl.uniform4f(u.uLow ?? null, ...state.low);
      gl.uniform4f(u.uHigh ?? null, ...state.high);
      gl.uniform4f(u.uHits ?? null, ...state.hits);
      gl.uniform4f(u.uLight ?? null, ...state.light);
      gl.uniform4f(u.uPhrase ?? null, ...state.phrase);
      gl.uniform4f(u.uCues ?? null, ...state.cues);
      gl.uniform1f(u.uAccent ?? null, state.accent);
      gl.uniform4f(u.uSpatial ?? null, ...(state.spatial || [0, 0, 0, 0]));
      gl.uniform4f(u.uAudioFX ?? null, ...(state.audioFX || [0, 0, 0, 0]));
      gl.uniform3f(u.uInstruments ?? null, ...(state.instrument || [0, 0, 0]));
      gl.uniform1f(u.uPixelScale ?? null, 2 / Math.max(1, Math.min(width, height) * Math.max(.05, state.radius)));
    }

    drawLayer(style, amount, width, height, state, pointMode = false) {
      const { gl } = this;
      const layer = this.programs[pointMode ? 'points' : style];
      const { uniforms: u } = layer;
      this.bind(layer, width, height, state);
      gl.uniform4f(u.uShape ?? null, state.radius, state.deform, 1, amount);
      const family = ({ optical: 0, cosmic: 2, solid: 3, organic: 4, energy: 5 })[byId[style].family];
      gl.uniform4f(u.uFinish ?? null, this.lighting.range, family, this.lighting.fluidOn ? 1 : 0, state.kickElastic || 0);
      gl.uniform1i(u.uFluid ?? null, 2);
      gl.uniform4f(u.uMorph ?? null, ...(state.morph?.[style] || [0, 0, 0, 0]));
      const colors = state.colors[style];
      const [uA, uB, uC, uD, uE] = [0, 2, 4, 1, 3].map(index => colors[index]);
      gl.uniform3fv(u.uA ?? null, uA);
      gl.uniform3fv(u.uB ?? null, uB);
      gl.uniform3fv(u.uC ?? null, uC);
      gl.uniform3fv(u.uD ?? null, uD);
      gl.uniform3fv(u.uE ?? null, uE);
      gl.uniform1i(u.uSpectrum ?? null, 0);
      gl.uniform1i(u.uWave ?? null, 1);
      if (pointMode) {
        gl.uniform1f(u.uPixels, Math.min(width, height) * state.radius);
        gl.uniform1f(u.uCloud, byId[style].points);
        gl.bindBuffer(gl.ARRAY_BUFFER, this.points);
        gl.enableVertexAttribArray(layer.seed);
        gl.vertexAttribPointer(layer.seed, 4, gl.FLOAT, false, 0, 0);
        const count = state.points * (style === 'nebula' ? .68 : 1) * Math.max(.14, state.density);
        gl.drawArrays(gl.POINTS, 0, Math.floor(clamp(count, 0, 12000)));
        gl.disableVertexAttribArray(layer.seed);
      } else {
        this.drawQuad(layer);
      }
    }

    drawQuad(layer) {
      const { gl } = this;
      gl.bindBuffer(gl.ARRAY_BUFFER, this.quad);
      gl.enableVertexAttribArray(layer.pos);
      gl.vertexAttribPointer(layer.pos, 2, gl.FLOAT, false, 0, 0);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
      gl.disableVertexAttribArray(layer.pos);
    }

    uploadAudio(state) {
      const { gl } = this;
      for (let i = 0; i < 48; i++) {
        this.spectrumData[i] = 255 * clamp(state.bins[i]);
        this.waveData[i] = 127.5 + 127.5 * clamp(state.wave[i], -1, 1);
      }
      gl.activeTexture(gl.TEXTURE1);
      gl.bindTexture(gl.TEXTURE_2D, this.wave);
      gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, 0, 48, 1, gl.LUMINANCE, gl.UNSIGNED_BYTE, this.waveData);
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, this.spectrum);
      gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, 0, 48, 1, gl.LUMINANCE, gl.UNSIGNED_BYTE, this.spectrumData);
    }

    draw(width, height, state) {
      const { gl } = this;
      gl.activeTexture(gl.TEXTURE0);
      this.resize(width, height);
      this.sequence++;
      const engine = state.engine || 'native';
      this.lighting.updateFluid(state);
      this.uploadAudio(state);
      if (this.lighting.fluidOn) this.lighting.bindFluid();
      else this.lighting.bindTexture(2, this.wave);
      gl.activeTexture(gl.TEXTURE0);
      const destination = this.target;
      gl.bindFramebuffer(gl.FRAMEBUFFER, destination);
      gl.viewport(0, 0, width, height);
      gl.clear(gl.COLOR_BUFFER_BIT);

      // Optional MilkDrop / Butterchurn procedural feedback layer
      if (this.milkdrop && (engine === 'milkdrop' || engine === 'hybrid')) {
        const mdWeight = engine === 'milkdrop' ? 1.0 : .42;
        this.milkdrop.draw(destination, width, height, state, mdWeight, this.lighting);
        gl.activeTexture(gl.TEXTURE0);
        gl.bindTexture(gl.TEXTURE_2D, this.spectrum);
      }

      gl.enable(gl.BLEND);
      if (engine !== 'milkdrop') {
        const nativeGain = engine === 'hybrid' ? .82 : 1.0;
        const mixing = state.layers.length > 1 || engine === 'hybrid';
        if (mixing && state.layers.some(({ id }) => byId[id].points !== undefined)) this.ensureScratch();
        gl.enable(gl.SCISSOR_TEST);
        // Generous scissor bounds prevent clipping during strong multi-directional morphing or max size
        const reach = Math.ceil(Math.min(width, height) * state.radius * .98 + 20);
        const x = Math.max(0, Math.floor(width / 2 - reach));
        const y = Math.max(0, Math.floor(height / 2 - reach));
        gl.scissor(x, y, Math.min(width, 2 * reach), Math.min(height, 2 * reach));

        for (const { id, weight } of state.layers) {
          this.prepare(id);
          const points = byId[id].points !== undefined;
          const scratch = points && mixing;
          const amount = scratch ? 1 : weight * nativeGain;
          if (scratch) {
            gl.bindFramebuffer(gl.FRAMEBUFFER, this.scratchTarget);
            gl.clear(gl.COLOR_BUFFER_BIT);
          }
          gl.blendFunc(gl.ONE, gl.ONE);
          if (this.programs[id]) this.drawLayer(id, amount, width, height, state);
          if (points) {
            gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
            this.drawLayer(id, amount, width, height, state, true);
          }
          if (scratch) {
            gl.bindFramebuffer(gl.FRAMEBUFFER, destination);
            gl.blendFunc(gl.ONE, gl.ONE);
            gl.bindTexture(gl.TEXTURE_2D, this.scratch);
            const layer = this.programs.weighted;
            gl.useProgram(layer.program);
            gl.uniform1i(layer.uniforms.uScene, 0);
            gl.uniform1f(layer.uniforms.uWeight, weight * nativeGain);
            this.drawQuad(layer);
            gl.bindTexture(gl.TEXTURE_2D, this.spectrum);
          }
        }
        gl.disable(gl.SCISSOR_TEST);
      }

      gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      this.particleEngine.draw(width, height, state, this.lighting.range);
      gl.disable(gl.BLEND);

      // Keep up to 12 shader programs warm in cache so Auto VJ switching never stutters
      const inactive = [...this.materialUse].filter(([, used]) => used !== this.sequence);
      inactive.sort((a, b) => a[1] - b[1]);
      for (const [id] of inactive.slice(0, Math.max(0, this.materialUse.size - 12))) {
        gl.deleteProgram(this.programs[id].program);
        delete this.programs[id];
        this.materialUse.delete(id);
      }

      this.lighting.composite(this.scene, width, height, state);
    }

    dispose() {
      const { gl } = this;
      Object.values(this.programs).forEach(layer => gl.deleteProgram(layer.program));
      if (this.quad) gl.deleteBuffer(this.quad);
      if (this.points) gl.deleteBuffer(this.points);
      if (this.spectrum) gl.deleteTexture(this.spectrum);
      if (this.scene) gl.deleteTexture(this.scene);
      if (this.target) gl.deleteFramebuffer(this.target);
      this.lighting?.dispose();
      this.particleEngine?.dispose();
      this.milkdrop?.dispose();
      if (this.wave) gl.deleteTexture(this.wave);
      if (this.scratch) gl.deleteTexture(this.scratch);
      if (this.scratchTarget) gl.deleteFramebuffer(this.scratchTarget);
    }
  }

  window.HearShapeOrbGL = OrbGL;
  window.HearShapeSeededPoints = seededPoints;
})();
