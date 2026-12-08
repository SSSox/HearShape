(() => {
  'use strict';

  const { styles, byId, defaults, profiles, clamp, lerp, rgba } = window.HearShapeVisualPresets;
  const tiers = ['eco', 'streamer', 'balanced', 'high', 'ultra'];

  class HearShapeVisualizer {
    constructor(canvas, overlay, mini = null, audio = new window.HearShapeVisualAudio(), motion = new window.HearShapeVisualMotion(audio)) {
      this.canvas = canvas;
      this.overlay = overlay;
      this.ctx = overlay.getContext('2d');
      this.mini = mini;
      this.miniCtx = mini?.getContext('2d');
      this.audio = audio;
      this.motion = motion;
      this.lastStyle = motion.style;
      this.options = { ...defaults, effects: { ...defaults.effects } };
      this.view = 'orb';
      this.autoTier = 3;
      this.renderSize = { width: 0, height: 0, scale: 1 };
      this.slowTime = this.fastTime = this.renderCost = 0;
      this.cadence = 16.67;
      this.waveStarts = [];
      this.lastWave = -Infinity;
      this.preference = matchMedia('(prefers-reduced-motion: reduce)');
      this.fallbackSeed = window.HearShapeSeededPoints(360);
      this.bounds = overlay.getBoundingClientRect();
      this.observer = new ResizeObserver(([entry]) => { this.bounds = entry.contentRect; });
      this.observer.observe(overlay);
      this.tick = this.tick.bind(this);
      this.onContextLost = event => {
        event.preventDefault();
        this.gpu = null;
        this.canvas.style.visibility = 'hidden';
        this.onRendererChange?.(false);
      };
      this.onContextRestored = () => this.initGL();
      canvas.addEventListener('webglcontextlost', this.onContextLost);
      canvas.addEventListener('webglcontextrestored', this.onContextRestored);
      this.initGL();
    }

    initGL() {
      try {
        const opts = { alpha: true, antialias: false, premultipliedAlpha: true, powerPreference: 'high-performance' };
        let gl = this.canvas.getContext('webgl2', opts);
        let isWebGL2 = Boolean(gl);
        if (!gl) {
          gl = this.canvas.getContext('webgl', { ...opts, powerPreference: 'default' });
          isWebGL2 = false;
        }
        this.gpu = gl && new window.HearShapeOrbGL(gl, isWebGL2);
        this.canvas.style.visibility = this.gpu ? '' : 'hidden';
        this.onRendererChange?.(Boolean(this.gpu));
      } catch (error) {
        this.fallback(error);
      }
    }

    fallback(error) {
      console.warn('HearShape WebGL fallback', error);
      this.gpu?.dispose();
      this.gpu = null;
      this.canvas.style.visibility = 'hidden';
      this.onRendererChange?.(false);
    }

    get isWebGL() { return Boolean(this.gpu); }
    get weights() { return this.motion.weights; }
    getPresetList() { return styles.map(({ id, label }) => ({ id, label })); }
    get selectedStyle() { return byId[this.motion.style]; }
    get reduced() { return this.options.calm || this.options.motion === 'reduced' || (this.options.motion === 'system' && this.preference.matches); }
    setManualStyle(style) { this.configure({ ...this.options, style: byId[style] ? style : 'auto' }, this.fps); }
    setView(view) { this.view = view; }
    setSoloLayer(layerId) { this.motion.setSoloLayer?.(layerId); }
    getTelemetry() {
      const t = this.motion.lastTelemetry || {};
      const limit = Math.min(this.fps || this.options.fps || 120, this.reduced ? 30 : 120);
      const prof = this.options.profile === 'auto' ? (profiles[tiers[this.autoTier]]?.fps || 60) : (profiles[this.options.profile]?.fps || 60);
      return {
        ...t,
        reduced: this.reduced,
        effectiveFps: Math.min(limit, prof),
        profile: this.options.profile || 'auto',
        renderSize: this.renderSize,
      };
    }

    configure(settings, fps = null) {
      this.options = { ...defaults, ...settings, effects: { ...defaults.effects, ...settings?.effects } };
      this.motion.configure(this.options);
      this.fps = fps;
    }

    setTrack(track) { this.motion.setTrack(track); }
    ingestVizFrame(frame) { this.audio.ingest(frame); }
    disconnectAudio() { this.audio.disconnect(); }

    syncVisualState(serverState, opts = {}) {
      if (!serverState) return;
      this.motion.syncServerState(serverState, opts);
      if (this.lastStyle !== this.motion.style) {
        this.lastStyle = this.motion.style;
        this.onStyleChange?.(this.selectedStyle);
      }
    }

    start() {
      if (this.running) return;
      this.running = true;
      this.nextFrame = this.lastFrame = this.lastTick = 0;
      this.raf = requestAnimationFrame(this.tick);
    }

    stop() {
      this.running = false;
      cancelAnimationFrame(this.raf);
    }

    dispose() {
      this.stop();
      this.observer.disconnect();
      this.canvas.removeEventListener('webglcontextlost', this.onContextLost);
      this.canvas.removeEventListener('webglcontextrestored', this.onContextRestored);
      this.gpu?.dispose();
      this.gpu = null;
    }

    getQuality(dt, limit) {
      const overloadMode = this.options.particleOverloadMode || 'auto';
      const overloadFps = clamp(Number(this.options.particleOverloadFps) || 24, 15, 60);
      if (this.options.profile !== 'auto') {
        const base = profiles[this.options.profile] || profiles.balanced;
        const slowNow = overloadMode === 'auto' && this.cadence > (1000 / overloadFps);
        return slowNow ? { ...base, degraded: true } : base;
      }
      if (this.view === 'orb' && this.bounds.width > 2 && this.audio.activity > .12 && overloadMode !== 'static') {
        const budget = 1000 / Math.min(limit, 60);
        const overloadBudget = Math.max(budget * 1.24, 1000 / Math.max(15, overloadFps));
        const overloaded = this.cadence > overloadBudget || this.renderCost > budget * .88;
        this.slowTime = overloaded ? this.slowTime + dt : 0;
        this.fastTime = !overloaded && this.cadence < budget * 1.04 && this.renderCost < budget * .44 ? this.fastTime + dt : 0;
        if (this.slowTime > 1.8) {
          this.autoTier = Math.max(0, this.autoTier - 1);
          this.slowTime = 0;
        } else if (this.fastTime > 9) {
          this.autoTier = Math.min(tiers.length - 1, this.autoTier + 1);
          this.fastTime = 0;
        }
      }
      const selected = profiles[tiers[this.autoTier]];
      const isDegraded = overloadMode !== 'static' && this.autoTier <= 1;
      return { ...selected, degraded: isDegraded, tier: this.autoTier };
    }

    render(quality, now, reduced) {
      if (this.view === 'scene') {
        if (this.miniCtx) this.drawMini(reduced);
        return;
      }
      const rect = this.bounds;
      if (rect.width < 2 || rect.height < 2) return;
      const userScale = clamp(Number(this.options.renderScale) || 1, 0.5, 1.5);
      const userDprCap = clamp(Number(this.options.dprCap) || 2.0, 1.0, 2.5);
      const dprCap = Math.min(quality.dprCap || 2.0, userDprCap);
      const dpr = quality.resolution * userScale * Math.min(dprCap, window.devicePixelRatio || 1);
      const hwMax = this.gpu?.maxRenderSize || quality.max;
      const cap = this.gpu ? Math.min(quality.max, hwMax) : Math.min(quality.max, 1280);
      const scale = Math.min(dpr, cap / Math.max(rect.width, rect.height));
      const w = Math.max(1, Math.round(rect.width * scale));
      const h = Math.max(1, Math.round(rect.height * scale));
      this.renderSize = { width: w, height: h, scale: Number(scale.toFixed(2)) };
      for (const canvas of [this.canvas, this.overlay]) {
        if (canvas.width !== w) canvas.width = w;
        if (canvas.height !== h) canvas.height = h;
      }
      const state = this.motion.scene(quality, reduced, now);
      if (this.gpu) {
        try { this.gpu.draw(w, h, state); }
        catch (error) { this.fallback(error); }
      }
      const ctx = this.ctx;
      if (!ctx) return;
      ctx.imageSmoothingEnabled = true;
      if ('imageSmoothingQuality' in ctx) ctx.imageSmoothingQuality = 'high';
      ctx.clearRect(0, 0, w, h);
      ctx.save();
      ctx.translate(w / 2, h / 2);
      const size = Math.min(w, h);
      if (!this.gpu) {
        window.HearShapeCanvasOrb(ctx, state, size, this.fallbackSeed);
        window.HearShapeCanvasParticles(ctx, state, size * state.radius * .5, this.fallbackSeed);
      }
      const waveLife = 1050 / Math.max(.4, state.impulseConfig?.speed || 1);
      if (state.effects.waves && this.audio.lastAccent > this.lastWave) {
        this.lastWave = this.audio.lastAccent;
        this.waveStarts.push(this.lastWave);
      } else if (!state.effects.waves && this.waveStarts.length) {
        this.waveStarts.length = 0;
      }
      this.waveStarts = this.waveStarts.filter(start => now - start < waveLife);
      const age = (now - this.audio.echoAt) / 1000;
      if (state.effects.echoRings && this.audio.echoStrength > .05 && age < 2.2 / Math.max(.4, state.impulseConfig?.speed || 1)) {
        state.echo = { age, delay: Math.max(.09, this.audio.echoDelay), strength: this.audio.echoStrength };
      } else {
        state.echo = null;
      }
      const degraded = Boolean(quality.degraded);
      state.effects = {
        ...state.effects,
        particles: false,
        dust: false,
        sparks: false,
        orbit: false,
        glow: degraded ? false : state.effects.glow,
        bloom: degraded ? false : state.effects.bloom,
        trails: !degraded && state.detail < .40 && state.effects.trails,
      };
      if (degraded) state.bloom = 0;
      window.HearShapeCanvasEffects(ctx, state, size, this.waveStarts.map(start => (now - start) / waveLife), now);
      ctx.restore();
    }

    drawMini(reduced = false) {
      const { width, height } = this.mini;
      const ctx = this.miniCtx;
      ctx.clearRect(0, 0, width, height);
      ctx.fillStyle = rgba(this.motion.colorEngine.colors[this.motion.style][0], reduced ? .52 : .86);
      if (reduced) {
        // Static calm level indicator on Scene screen when reduced motion is active
        const avg = Math.min(1, this.audio.activity * .65);
        for (let i = 0; i < 24; i++) {
          const x = width * i / 24;
          const arc = Math.sin((i / 23) * Math.PI);
          const level = Math.max(2, height * (.16 + avg * .36 * arc));
          ctx.fillRect(x, (height - level) / 2, Math.max(1, width / 24 - 2), level);
        }
        return;
      }
      for (let i = 0; i < 24; i++) {
        const x = width * i / 24;
        const level = Math.max(1, height * Math.max(this.audio.bins[i * 2], this.audio.bins[i * 2 + 1]) * .92);
        ctx.fillRect(x, (height - level) / 2, Math.max(1, width / 24 - 2), level);
      }
    }

    tick(now) {
      if (!this.running) return;
      this.raf = requestAnimationFrame(this.tick);
      const interval = now - this.lastTick;
      if (this.lastTick && interval < 150 && !document.hidden) this.cadence = lerp(this.cadence, interval, .075);
      this.lastTick = now;
      if (document.hidden || now + .45 < this.nextFrame) return;
      const dt = this.lastFrame ? clamp((now - this.lastFrame) / 1000, .001, .15) : 1 / 60;
      this.lastFrame = now;
      this.audio.sample(now);
      const reduced = this.reduced;
      this.motion.advance(now, dt, reduced);
      if (this.lastStyle !== this.motion.style) {
        this.lastStyle = this.motion.style;
        this.onStyleChange?.(this.selectedStyle);
      }
      const limit = Math.min(this.fps || this.options.fps, reduced ? 30 : 120);
      const quality = this.getQuality(dt, limit);
      const idle = now - this.audio.activeAt > 5000 && this.audio.activity < .035;
      const fps = Math.min(limit, quality.fps, idle ? 14 : 120, this.gpu ? 120 : 45);
      const step = 1000 / fps;
      this.nextFrame = Math.max(this.nextFrame + step, now - step * .20);
      const start = performance.now();
      this.render(idle && this.gpu ? { ...quality, detail: Math.min(.42, quality.detail) } : quality, now, reduced);
      this.renderCost = lerp(this.renderCost, performance.now() - start, .08);
    }
  }

  window.HearShapeVisualizer = HearShapeVisualizer;
})();
