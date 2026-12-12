(() => {
  'use strict';

  const i18n = () => window.HearShapeI18n;

  const PROFILE_FPS_CAPS = {
    auto: 120,
    eco: 30,
    balanced: 60,
    streamer: 60,
    high: 60,
    ultra: 120,
    cinematic: 60,
  };

  const PROVIDER_FIELDS = {
    audd: [['audd_token', 'password', 'AudD API Token']],
    acrcloud: [
      ['acr_host', 'text', 'identify-*.acrcloud.com'],
      ['acr_key', 'password', 'Access Key'],
      ['acr_secret', 'password', 'Access Secret'],
    ],
    acoustid: [['acoustid_key', 'password', 'AcoustID API Key']],
    audiotag: [['audiotag_key', 'password', 'AudioTag API Key']],
  };

  function escHtml(val) {
    return String(val ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  class HearShapeWizard {
    constructor() {
      this.el = null;
      this.step = 1;
      this.maxStep = 6;
      this.isOpen = false;
      this.autoOpened = false;
      this.prevFocus = null;
      this.initialDevice = 'default';
      this.previewDeviceChanged = false;
      this.switchingDevice = false;
      this.deviceSwitchError = '';
      this.activeDeviceName = '';
      this.saveError = null;
      this.saving = false;
      this.pendingFinishAction = 'open_app';
      this.pendingStartImmediately = false;
      this.openProviderKeyId = '';
      this.providerSaveMsg = {};
      this.openStep5Sections = new Set();
      this.draft = {
        app_lang: i18n() ? i18n().getLang() : 'ru',
        ui_mode: 'standard',
        source_kind: 'loopback',
        device: 'default',
        profile: 'auto',
        fps: 60,
        widget_fps: 30,
        offline_mode: true,
        privacy_mode: false,
        online_covers: true,
        online_lyrics: true,
        online_previews: true,
        library_dir: '',
      };
      this.modeChosen = false;
      this.devices = [];
      this.diag = null;
      this.snapshot = null;
      this.providerStatus = {};
      this.signalLevel = 0;
      this.onFinishAction = null;
    }

    t(key, vars) {
      return i18n() ? i18n().t(key, vars, this.draft.app_lang) : key;
    }

    getProfileFpsCap(profile) {
      const presetCap = window.HearShapeVisualPresets?.profiles?.[profile]?.fps;
      if (typeof presetCap === 'number' && presetCap > 0) return presetCap;
      return PROFILE_FPS_CAPS[profile] || 60;
    }

    getMeasuredFps() {
      try {
        const v = typeof window.hearshapeGetMeasuredFps === 'function' ? Number(window.hearshapeGetMeasuredFps()) : 0;
        return Number.isFinite(v) && v >= 5 ? Math.round(v) : 0;
      } catch (_) {
        return 0;
      }
    }

    formatPerfSummary() {
      const target = Number(this.draft.fps || 60);
      const cap = this.getProfileFpsCap(this.draft.profile);
      const reduced = Boolean(window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches);
      const fpsText = target > cap
        ? this.t('wizard.step3.fps_capped', { target, cap })
        : this.t('wizard.step3.fps_ok', { target, cap });
      const parts = [fpsText];
      if (reduced) parts.push(this.t('wizard.step3.reduced_cap'));
      const measured = this.getMeasuredFps();
      if (measured > 0) parts.push(this.t('wizard.step3.fps_measured', { fps: measured }));
      return parts.join(' · ');
    }

    syncFromState(snap, devices, visualCfg) {
      this.snapshot = snap || this.snapshot;
      if (Array.isArray(devices) && devices.length) this.devices = devices;
      if (snap?.active_device?.name) {
        this.activeDeviceName = snap.active_device.name;
      }
      if (snap) {
        if (!this.isOpen) {
          this.draft.app_lang = snap.app_lang || this.draft.app_lang;
          this.draft.ui_mode = snap.ui_mode || this.draft.ui_mode;
          this.draft.device = snap.device || 'default';
          const selDev = this.devices.find(d => String(d.id) === String(this.draft.device));
          if (this.draft.device === 'default') this.draft.source_kind = 'loopback';
          else if (selDev?.kind === 'microphone') this.draft.source_kind = 'mic';
          else this.draft.source_kind = 'specific';
          this.draft.offline_mode = Boolean(snap.offline_mode);
          // Running the wizard again starts from the saved answer; the first run has none.
          this.modeChosen = Boolean(snap.setup_completed);
          this.draft.privacy_mode = Boolean(snap.privacy_mode);
          this.draft.online_covers = snap.online_covers !== false;
          this.draft.online_lyrics = snap.online_lyrics !== false;
          this.draft.online_previews = snap.online_previews !== false;
          this.draft.library_dir = snap.library_dir || '';
          if (visualCfg?.visual) {
            this.draft.profile = visualCfg.visual.profile || 'auto';
            // A fresh install reports the stock 120; the wizard promises "Auto up to 60".
            const fps = Number(visualCfg.visual.fps || 60);
            this.draft.fps = snap.setup_completed === false && fps === 120 ? 60 : fps;
          }
          if (visualCfg?.widget) {
            this.draft.widget_fps = Number(visualCfg.widget.fps || 30);
          }
        }
        if (snap.setup_completed === false && !this.autoOpened && !this.isOpen) {
          this.autoOpened = true;
          this.open(1);
        }
      }
      if (this.isOpen && (this.step === 2 || this.step === 3 || this.step === 5)) {
        this.updateLiveIndicators();
      }
    }

    getAudioSignalState() {
      const pct = Math.round(this.signalLevel * 100);
      if (this.switchingDevice) {
        return {
          state: 'switching',
          pct: 0,
          meterText: this.t('wizard.step2.switching'),
          hintText: this.t('wizard.step2.switching'),
        };
      }
      if (this.deviceSwitchError || this.diag?.state === 'disconnected') {
        return {
          state: 'disconnected',
          pct: 0,
          meterText: this.t('audio.state.disconnected_short'),
          hintText: this.deviceSwitchError || this.t('audio.state.disconnected'),
        };
      }
      if (pct > 3) {
        return {
          state: 'signal',
          pct,
          meterText: this.t('audio.signal', { pct }),
          hintText: this.t('wizard.step2.signal_ok'),
        };
      }
      return {
        state: 'silence',
        pct,
        meterText: this.t('audio.silence'),
        hintText: this.t('audio.state.no_signal'),
      };
    }

    updateSignal(level) {
      this.signalLevel = Math.max(0, Math.min(1, Number(level || 0)));
      if (!this.isOpen || !this.el) return;
      const st = this.getAudioSignalState();
      const fill = this.el.querySelector('#wizSignalFill');
      const lbl = this.el.querySelector('#wizSignalLabel');
      const hint = this.el.querySelector('#wizSignalStateHint');
      if (fill) fill.style.width = st.pct + '%';
      if (lbl) {
        lbl.textContent = st.meterText;
        lbl.className = 'audio-signal-label' + (st.state === 'signal' ? ' is-live' : (st.state === 'disconnected' ? ' is-warn' : ''));
      }
      if (hint) {
        hint.textContent = st.hintText;
        hint.dataset.audioState = st.state;
      }
    }

    updateLiveIndicators() {
      if (!this.el) return;
      if (this.step === 2) {
        this.updateSignal(this.signalLevel);
      }
      const activeEl = this.el.querySelector('#wizActiveDeviceNote');
      if (activeEl) {
        if (this.switchingDevice) {
          activeEl.textContent = this.t('wizard.step2.switching');
        } else if (this.deviceSwitchError) {
          activeEl.textContent = this.deviceSwitchError;
        } else if (this.activeDeviceName) {
          activeEl.textContent = this.t('wizard.step2.active_source', { name: this.activeDeviceName });
        }
      }
      const perfBox = this.el.querySelector('#wizPerfDiagBox');
      if (perfBox && this.step === 3) {
        perfBox.textContent = `${this.formatPerfSummary()} · ${this.t('wizard.step3.widget_cap', { fps: this.draft.widget_fps })}`;
      }
      const libStatus = this.el.querySelector('#wizLibStatus');
      const ls = this.snapshot?.library_status || {};
      if (libStatus) {
        if (ls.indexing) libStatus.textContent = this.t('wizard.step5.library_indexing');
        else if (ls.error) libStatus.textContent = ls.error;
        else if (ls.path) libStatus.textContent = this.t('wizard.step5.library_tracks', { count: ls.indexed || 0, path: ls.path });
      }
      const yamStatus = this.el.querySelector('#wizYamnetStatus');
      const mods = this.snapshot?.models || {};
      const yamBtn = this.el.querySelector('#wizYamnetDlBtn');
      if (yamBtn && mods.yamnet_ready) yamBtn.hidden = true;
      if (yamStatus) {
        yamStatus.textContent = mods.yamnet_ready
          ? this.t('settings.models.ready')
          : (mods.downloading ? this.t('settings.models.downloading') : this.t('settings.models.builtin'));
      }
    }

    async fetchDiagnostics() {
      try {
        const res = await fetch('/api/devices/diagnose', { cache: 'no-store' });
        if (res.ok) {
          this.diag = await res.json();
          if (this.diag?.active_device?.name) {
            this.activeDeviceName = this.diag.active_device.name;
          }
        }
      } catch (_) {}
      try {
        const resDev = await fetch('/api/devices', { cache: 'no-store' });
        if (resDev.ok) {
          const data = await resDev.json();
          if (Array.isArray(data.devices) && data.devices.length) {
            this.devices = data.devices;
          }
        }
      } catch (_) {}
      if (this.isOpen && this.step === 2) this.render({ focusHeading: false });
    }

    async switchPreviewDevice(deviceId) {
      const target = String(deviceId || 'default');
      this.draft.device = target;
      this.switchingDevice = true;
      this.deviceSwitchError = '';
      this.signalLevel = 0;
      this.updateSignal(0);
      this.updateLiveIndicators();
      try {
        const res = await fetch('/api/config', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ device: target }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          this.deviceSwitchError = this.t('wizard.step2.switch_error', { code: res.status });
        } else {
          this.previewDeviceChanged = true;
          if (data.active_device?.name) this.activeDeviceName = data.active_device.name;
          setTimeout(() => { if (this.isOpen && this.step === 2) this.fetchDiagnostics(); }, 350);
        }
      } catch (_) {
        this.deviceSwitchError = this.t('wizard.step2.switch_error', { code: 'ERR' });
      } finally {
        this.switchingDevice = false;
        this.updateSignal(this.signalLevel);
        this.updateLiveIndicators();
      }
    }

    _getFocusableElements() {
      if (!this.el) return [];
      const selector = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';
      return Array.from(this.el.querySelectorAll(selector)).filter(el => {
        if (el.hidden || el.closest('[hidden]')) return false;
        const style = window.getComputedStyle ? window.getComputedStyle(el) : null;
        return !style || (style.display !== 'none' && style.visibility !== 'hidden');
      });
    }

    open(startStep = 1) {
      this.step = Math.max(1, Math.min(this.maxStep, startStep));
      this.prevFocus = document.activeElement;
      this.saveError = null;
      this.saving = false;
      this.openProviderKeyId = '';
      this.providerSaveMsg = {};
      this.initialDevice = this.snapshot?.device || this.draft.device || 'default';
      this.previewDeviceChanged = false;
      this.deviceSwitchError = '';
      if (!this.el) {
        this.el = document.createElement('div');
        this.el.id = 'setupWizardBackdrop';
        this.el.className = 'wizard-backdrop';
        this.el.setAttribute('role', 'dialog');
        this.el.setAttribute('aria-modal', 'true');
        this.el.setAttribute('aria-labelledby', 'wizardTitle');
        document.body.appendChild(this.el);
        this.el.addEventListener('keydown', e => {
          if (!this.isOpen) return;
          if (e.key === 'Escape') {
            e.preventDefault();
            this.close({ cancelled: true });
            return;
          }
          if (e.key === 'Tab') {
            const focusables = this._getFocusableElements();
            if (!focusables.length) {
              e.preventDefault();
              return;
            }
            const first = focusables[0];
            const last = focusables[focusables.length - 1];
            const active = document.activeElement;
            if (e.shiftKey) {
              if (!this.el.contains(active) || active === first) {
                e.preventDefault();
                last.focus();
              }
            } else {
              if (!this.el.contains(active) || active === last) {
                e.preventDefault();
                first.focus();
              }
            }
          }
        });
      }
      this.isOpen = true;
      this.el.hidden = false;
      document.body.classList.add('wizard-open');
      this.render({ focusHeading: true });
      this.fetchDiagnostics();
    }

    close({ cancelled = false } = {}) {
      // Settings are on their way to the server: leaving now would lose the result.
      if (cancelled && this.saving) return;
      this.isOpen = false;
      if (this.el) this.el.hidden = true;
      document.body.classList.remove('wizard-open');
      if (cancelled && this.previewDeviceChanged && this.initialDevice && this.initialDevice !== this.draft.device) {
        fetch('/api/config', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ device: this.initialDevice }),
        }).catch(() => {});
        this.draft.device = this.initialDevice;
        this.previewDeviceChanged = false;
      }
      if (this.prevFocus && typeof this.prevFocus.focus === 'function') {
        try { this.prevFocus.focus(); } catch (_) {}
      }
    }

    async applyAndFinish(action = 'open_app', { startImmediately = false } = {}) {
      if (this.saving) return;
      this.saving = true;
      this.saveError = null;
      this.pendingFinishAction = action;
      this.pendingStartImmediately = startImmediately;
      this.render({ focusHeading: false });

      // Phase 1: save settings WITHOUT marking setup_completed=true yet so a partial failure
      // (e.g., visual save error) NEVER skips the wizard on next reload.
      const cfgPayload = startImmediately
        ? {
            app_lang: this.draft.app_lang,
            ui_mode: 'standard',
            offline_mode: Boolean(this.draft.offline_mode),
            privacy_mode: Boolean(this.draft.privacy_mode || this.snapshot?.privacy_forced_by_env),
            allow_model_downloads: false,
          }
        : {
            app_lang: this.draft.app_lang,
            ui_mode: this.draft.ui_mode,
            device: this.draft.device,
            offline_mode: Boolean(this.draft.offline_mode),
            privacy_mode: Boolean(this.draft.privacy_mode),
            online_covers: Boolean(this.draft.online_covers),
            online_lyrics: Boolean(this.draft.online_lyrics),
            online_previews: Boolean(this.draft.online_previews),
          };

      // Use partial patches so custom palette, particle layers, and widget dimensions are NEVER erased!
      const visPayload = startImmediately
        ? {
            visual_patch: { profile: 'auto', fps: 60 },
            widget_patch: { fps: 30 },
          }
        : {
            visual_patch: { profile: this.draft.profile, fps: Number(this.draft.fps || 60) },
            widget_patch: { fps: Number(this.draft.widget_fps || 30) },
          };

      const failures = [];
      let cfgData = null;
      let visData = null;

      try {
        const cfgRes = await fetch('/api/config', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(cfgPayload),
        });
        cfgData = await cfgRes.json().catch(() => ({}));
        if (!cfgRes.ok) {
          const detail = cfgData?.message ? `HTTP ${cfgRes.status}: ${cfgData.message}` : `HTTP ${cfgRes.status}`;
          failures.push(this.t('wizard.save_error_config', { detail }));
        }
      } catch (_) {
        failures.push(this.t('wizard.save_error_config', { detail: 'network error' }));
      }

      try {
        const visRes = await fetch('/api/visual', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(visPayload),
        });
        visData = await visRes.json().catch(() => ({}));
        if (!visRes.ok) {
          const detail = visData?.message ? `HTTP ${visRes.status}: ${visData.message}` : `HTTP ${visRes.status}`;
          failures.push(this.t('wizard.save_error_visual', { detail }));
        }
      } catch (_) {
        failures.push(this.t('wizard.save_error_visual', { detail: 'network error' }));
      }

      // Phase 2: mark setup_completed=true ONLY after BOTH config and visual saves succeeded!
      if (failures.length === 0) {
        try {
          const doneRes = await fetch('/api/config', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ setup_completed: true }),
          });
          const doneData = await doneRes.json().catch(() => ({}));
          if (!doneRes.ok) {
            const detail = doneData?.message ? `HTTP ${doneRes.status}: ${doneData.message}` : `HTTP ${doneRes.status}`;
            failures.push(this.t('wizard.save_error_config', { detail }));
          } else {
            cfgData = { ...(cfgData || {}), ...doneData, setup_completed: true };
          }
        } catch (_) {
          failures.push(this.t('wizard.save_error_config', { detail: 'network error' }));
        }
      }

      this.saving = false;

      if (failures.length > 0) {
        // Keep wizard OPEN, preserve all entered draft values, and do NOT mutate app language/mode until saved!
        this.saveError = {
          title: this.t('wizard.save_error_title'),
          items: failures,
        };
        this.render({ focusHeading: false });
        this.el?.querySelector('#wizRetrySaveBtn')?.focus();
        return;
      }

      this.previewDeviceChanged = false;
      if (this.snapshot && typeof this.snapshot === 'object') {
        this.snapshot.setup_completed = true;
      }
      const confirmedLang = cfgData?.app_lang || cfgPayload.app_lang;
      const confirmedMode = cfgData?.ui_mode || cfgPayload.ui_mode;
      if (i18n()) i18n().setLang(confirmedLang);
      document.documentElement.dataset.uiMode = confirmedMode;
      if (visData && typeof window.hearshapeSyncVisualConfig === 'function') {
        window.hearshapeSyncVisualConfig(visData);
      }
      this.close({ cancelled: false });
      if (typeof this.onFinishAction === 'function') {
        this.onFinishAction(action, cfgData || { ...cfgPayload, setup_completed: true });
      }
    }

    buildSummaryItems() {
      const langLbl = (i18n()?.LOCALE_LABELS || {})[this.draft.app_lang] || this.draft.app_lang;
      const modeLbl = this.draft.ui_mode === 'pro' ? this.t('settings.ui_mode.pro') : this.t('settings.ui_mode.standard');
      const srcLbl = this.draft.device === 'default'
        ? (this.activeDeviceName ? `${this.t('wizard.step2.system')} (${this.activeDeviceName})` : this.t('wizard.step2.system'))
        : (this.devices.find(d => String(d.id) === String(this.draft.device))?.name || this.draft.device);
      const profMap = {
        auto: this.t('wizard.step3.profile_auto'),
        eco: this.t('wizard.step3.profile_eco'),
        balanced: this.t('wizard.step3.profile_balanced'),
        streamer: this.t('wizard.step3.profile_streamer'),
        high: this.t('wizard.step3.profile_high'),
      };
      const perfLbl = `${profMap[this.draft.profile] || this.draft.profile} · ${this.formatPerfSummary()}`;
      const recLbl = this.draft.offline_mode ? this.t('wizard.step4.local_title') : this.t('wizard.step4.online_title');
      return [
        [this.t('wizard.step6.lbl_lang_mode'), `${langLbl} · ${modeLbl}`],
        [this.t('wizard.step6.lbl_source'), srcLbl],
        [this.t('wizard.step6.lbl_perf'), perfLbl],
        [this.t('wizard.step6.lbl_rec'), recLbl],
      ];
    }

    // Local-only mode without any music of one's own names no tracks at all.
    localCatalogWarning() {
      const hasLib = Boolean((this.draft.library_dir || '').trim() || Number(this.snapshot?.library_status?.indexed || 0) > 0);
      if (!this.draft.offline_mode || hasLib) return '';
      return `<div class="wiz-warn-box" role="note">${escHtml(this.t('wizard.step4.local_empty_warn'))}</div>`;
    }

    buildSummary() {
      return this.buildSummaryItems().map(([, v]) => v).join(' · ');
    }

    // Step 1 has no preset recognition mode: going on without an answer would save Local only unasked.
    canGoNext() {
      const answered = this.step !== 1 || this.modeChosen || Boolean(this.snapshot?.offline_forced_by_env);
      return !this.saving && answered;
    }

    renderStepBody() {
      if (this.step === 1) {
        const locales = i18n() ? i18n().LOCALES : ['ru', 'en', 'ko', 'ja', 'zh-Hans'];
        const labels = i18n() ? i18n().LOCALE_LABELS : { ru: 'Русский', en: 'English' };
        const langBtns = locales.map(code => `
          <button type="button" class="wiz-pill ${this.draft.app_lang === code ? 'active' : ''}" data-wiz-lang="${code}">
            ${escHtml(labels[code] || code)}
          </button>`).join('');
        // Recognition is asked on the first screen and has no preset answer: a quick start in local-only mode names nothing.
        const offForced = Boolean(this.snapshot?.offline_forced_by_env);
        const chosen = this.modeChosen || offForced;
        const local = Boolean(this.draft.offline_mode) || offForced;
        const hasLib = Boolean((this.draft.library_dir || '').trim() || Number(this.snapshot?.library_status?.indexed || 0) > 0);
        const startHint = chosen
          ? `${this.t('wizard.start_now_base')} · ${this.t(local ? 'wizard.step4.local_title' : 'wizard.step4.online_title')}`
          : this.t('wizard.start_now_pick');
        return `
          <h3 id="wizStepHeading" class="wiz-section-label" tabindex="-1">${escHtml(this.t('wizard.step1.title'))}</h3>
          <div class="wiz-lang-row">${langBtns}</div>
          <h3 class="wiz-section-label">${escHtml(this.t('wizard.step1.recognition_title'))}</h3>
          <div class="wiz-cards-2">
            <button type="button" class="wiz-card ${chosen && !local ? 'active' : ''}" data-wiz-offline="0" ${offForced ? 'disabled' : ''}>
              <strong>${escHtml(this.t('wizard.step4.online_title'))}</strong>
              <span>${escHtml(this.t('wizard.step4.online_desc'))}</span>
            </button>
            <button type="button" class="wiz-card ${chosen && local ? 'active' : ''}" data-wiz-offline="1">
              <strong>${escHtml(this.t('wizard.step4.local_title'))}${offForced ? ' (ENV)' : ''}</strong>
              <span>${escHtml(this.t('wizard.step4.local_desc'))}</span>
            </button>
          </div>
          ${chosen && local && !hasLib ? `<div class="wiz-warn-box" role="note">${escHtml(this.t('wizard.start_now_warn'))}</div>` : ''}
          <h3 class="wiz-section-label wiz-section-gap">${escHtml(this.t('wizard.step1.mode_title'))}</h3>
          <div class="wiz-cards-2">
            <button type="button" class="wiz-card ${this.draft.ui_mode === 'standard' ? 'active' : ''}" data-wiz-mode="standard">
              <strong>${escHtml(this.t('wizard.step1.std_title'))}</strong>
              <span>${escHtml(this.t('wizard.step1.std_desc'))}</span>
            </button>
            <button type="button" class="wiz-card ${this.draft.ui_mode === 'pro' ? 'active' : ''}" data-wiz-mode="pro">
              <strong>${escHtml(this.t('wizard.step1.pro_title'))}</strong>
              <span>${escHtml(this.t('wizard.step1.pro_desc'))}</span>
            </button>
          </div>
          <div class="wiz-start-now-box">
            <small id="wizStartNowHint">${escHtml(startHint)}</small>
            <button type="button" class="ctrl-btn primary" id="wizStartNowBtn" aria-describedby="wizStartNowHint" ${this.saving || !chosen ? 'disabled' : ''}>${escHtml(this.t('wizard.start_now'))}</button>
          </div>`;
      }

      if (this.step === 2) {
        const list = this.devices.length
          ? this.devices
          : [{ id: 'default', name: this.t('audio.default_loopback'), kind: 'loopback' }];
        const opts = list.map(d => {
          const idStr = String(d.id);
          const lbl = idStr === 'default'
            ? this.t('audio.default_loopback')
            : ((d.kind === 'microphone' ? this.t('audio.mic_prefix') : '') + (d.name || idStr));
          return `<option value="${escHtml(idStr)}" ${idStr === String(this.draft.device) ? 'selected' : ''}>${escHtml(lbl)}</option>`;
        }).join('');
        const vmCheck = (this.diag?.checks || []).find(c => c.id === 'voicemeeter');
        const lbCheck = (this.diag?.checks || []).find(c => c.id === 'loopback');
        const micCheck = (this.diag?.checks || []).find(c => c.id === 'microphone');
        const diagLines = this.diag ? `
          <div class="wiz-diag-box">
            <div>${escHtml(lbCheck?.ok ? this.t('audio.diag.loopback_ok', { count: lbCheck.count }) : this.t('audio.diag.loopback_none'))}</div>
            <div>${escHtml(micCheck?.ok ? this.t('audio.diag.mic_ok', { count: micCheck.count }) : this.t('audio.diag.mic_none'))}</div>
            <div>${escHtml(vmCheck?.detected ? this.t('audio.diag.vm_yes', { count: vmCheck.count }) : this.t('audio.diag.vm_no'))}</div>
          </div>` : '';
        const sigState = this.getAudioSignalState();
        const activeLine = this.switchingDevice
          ? this.t('wizard.step2.switching')
          : (this.deviceSwitchError || (this.activeDeviceName ? this.t('wizard.step2.active_source', { name: this.activeDeviceName }) : ''));
        return `
          <h3 id="wizStepHeading" class="wiz-section-label" tabindex="-1">${escHtml(this.t('wizard.step2.title'))}</h3>
          <div class="wiz-cards-3">
            <button type="button" class="wiz-card ${this.draft.source_kind === 'loopback' ? 'active' : ''}" data-wiz-src="loopback">
              <strong>${escHtml(this.t('wizard.step2.system'))}</strong>
            </button>
            <button type="button" class="wiz-card ${this.draft.source_kind === 'mic' ? 'active' : ''}" data-wiz-src="mic">
              <strong>${escHtml(this.t('wizard.step2.mic'))}</strong>
            </button>
            <button type="button" class="wiz-card ${this.draft.source_kind === 'specific' ? 'active' : ''}" data-wiz-src="specific">
              <strong>${escHtml(this.t('wizard.step2.specific'))}</strong>
            </button>
          </div>
          <div class="wiz-row">
            <select id="wizDeviceSelect" class="ctrl-select" style="max-width:none;flex:1" aria-label="${escHtml(this.t('audio.source_label'))}">${opts}</select>
            <button type="button" class="ctrl-btn" id="wizDiagRefreshBtn">${escHtml(this.t('btn.diagnose_audio'))}</button>
          </div>
          <div id="wizActiveDeviceNote" class="wiz-hint" role="status" aria-live="polite" style="margin-top:6px">${escHtml(activeLine)}</div>
          <div class="wiz-signal-row">
            <div class="audio-signal-meter" style="flex:1;height:9px"><div class="audio-signal-fill" id="wizSignalFill" style="width:${sigState.pct}%"></div></div>
            <span class="audio-signal-label ${sigState.state === 'signal' ? 'is-live' : (sigState.state === 'disconnected' ? 'is-warn' : '')}" id="wizSignalLabel">${escHtml(sigState.meterText)}</span>
          </div>
          ${diagLines}
          <div class="wiz-row" style="justify-content:space-between">
            <small id="wizSignalStateHint" class="wiz-hint" data-audio-state="${sigState.state}">${escHtml(sigState.hintText)}</small>
            <button type="button" class="mini-btn" id="wizDemoVisBtn">${escHtml(this.t('wizard.step2.demo_btn'))}</button>
          </div>`;
      }

      if (this.step === 3) {
        const profiles = [
          ['auto', this.t('wizard.step3.profile_auto')],
          ['eco', this.t('wizard.step3.profile_eco')],
          ['balanced', this.t('wizard.step3.profile_balanced')],
          ['streamer', this.t('wizard.step3.profile_streamer')],
          ['high', this.t('wizard.step3.profile_high')],
        ];
        return `
          <h3 id="wizStepHeading" class="wiz-section-label" tabindex="-1">${escHtml(this.t('wizard.step3.title'))}</h3>
          <div class="wiz-lang-row">
            ${profiles.map(([id, label]) => `<button type="button" class="wiz-pill ${this.draft.profile === id ? 'active' : ''}" data-wiz-prof="${id}">${escHtml(label)}</button>`).join('')}
          </div>
          <div class="wiz-grid-2">
            <label class="wiz-field">
              <span>${escHtml(this.t('wizard.step3.fps_label'))}</span>
              <select id="wizFpsSelect" class="ctrl-select">
                ${[30, 45, 60, 90, 120].map(v => `<option value="${v}" ${Number(this.draft.fps) === v ? 'selected' : ''}>${v} FPS</option>`).join('')}
              </select>
            </label>
            <label class="wiz-field">
              <span>${escHtml(this.t('wizard.step3.widget_fps_label'))}</span>
              <select id="wizWidgetFpsSelect" class="ctrl-select">
                ${[24, 30, 45, 60].map(v => `<option value="${v}" ${Number(this.draft.widget_fps) === v ? 'selected' : ''}>${v} FPS</option>`).join('')}
              </select>
            </label>
          </div>
          <div id="wizPerfDiagBox" class="wiz-diag-box">${escHtml(this.formatPerfSummary())} · ${escHtml(this.t('wizard.step3.widget_cap', { fps: this.draft.widget_fps }))}</div>`;
      }

      if (this.step === 4) {
        const offForced = Boolean(this.snapshot?.offline_forced_by_env);
        const privForced = Boolean(this.snapshot?.privacy_forced_by_env);
        return `
          <h3 id="wizStepHeading" class="wiz-section-label" tabindex="-1">${escHtml(this.t('wizard.step4.title'))}</h3>
          <div class="wiz-cards-2">
            <button type="button" class="wiz-card ${this.draft.offline_mode ? 'active' : ''}" data-wiz-offline="1">
              <strong>${escHtml(this.t('wizard.step4.local_title'))}${offForced ? ' (ENV)' : ''}</strong>
              <span>${escHtml(this.t('wizard.step4.local_desc'))}</span>
            </button>
            <button type="button" class="wiz-card ${!this.draft.offline_mode ? 'active' : ''}" data-wiz-offline="0" ${offForced ? 'disabled' : ''}>
              <strong>${escHtml(this.t('wizard.step4.online_title'))}</strong>
              <span>${escHtml(this.t('wizard.step4.online_desc'))}</span>
            </button>
          </div>
          ${this.localCatalogWarning()}
          <label class="wiz-check-card">
            <input type="checkbox" id="wizPrivacyCheck" ${this.draft.privacy_mode || privForced ? 'checked' : ''} ${privForced ? 'disabled' : ''}>
            <div>
              <strong>${escHtml(this.t('wizard.step4.privacy_label'))}${privForced ? ' (ENV)' : ''}</strong>
              <small>${escHtml(this.t('wizard.step4.privacy_desc'))}</small>
            </div>
          </label>`;
      }

      if (this.step === 5) {
        const creds = this.snapshot?.credentials_status || {};
        const mods = this.snapshot?.models || {};
        const offline = Boolean(this.draft.offline_mode);
        const providers = [
          { id: 'shazam', name: 'Shazam', desc: this.t('wizard.step5.prov_shazam_desc'), ready: !offline, needsKey: false },
          { id: 'audd', name: 'AudD', desc: this.t('wizard.step5.prov_audd_desc'), ready: Boolean(creds.audd), needsKey: true },
          { id: 'acrcloud', name: 'ACRCloud', desc: this.t('wizard.step5.prov_acrcloud_desc'), ready: Boolean(creds.acrcloud), needsKey: true },
          { id: 'acoustid', name: 'AcoustID', desc: this.t('wizard.step5.prov_acoustid_desc'), ready: Boolean(creds.acoustid), needsKey: true },
          { id: 'audiotag', name: 'AudioTag', desc: this.t('wizard.step5.prov_audiotag_desc'), ready: Boolean(creds.audiotag), needsKey: true },
        ];
        const statusLabel = (p) => {
          if (offline) return this.t('provider.status.offline');
          const tested = this.providerStatus[p.id];
          if (tested === 'offline') return this.t('wizard.step5.test_after_setup');
          if (tested === 'error') return this.t('provider.status.error');
          if (tested === 'ready') return this.t('wizard.step5.test_local_ok');
          if (p.id === 'shazam') return this.t('provider.status.selected_online');
          if (p.ready) return this.t('provider.status.configured');
          return this.t('provider.status.not_connected');
        };
        const renderProvKeyForm = (p) => {
          if (!p.needsKey || this.openProviderKeyId !== p.id) return '';
          const fields = PROVIDER_FIELDS[p.id] || [];
          const inputsHtml = fields.map(([key, type, ph]) => {
            const val = key === 'acr_host' && creds.acr_host ? creds.acr_host : '';
            return `<input type="${type}" class="keys-input" data-wiz-cred-key="${key}" value="${escHtml(val)}" placeholder="${escHtml(ph)}" aria-label="${escHtml(ph)}">`;
          }).join('');
          const msg = this.providerSaveMsg[p.id] || '';
          return `
            <div class="wiz-prov-form" data-wiz-prov-form="${p.id}">
              ${inputsHtml}
              <div class="wiz-row" style="margin-top:4px">
                <button type="button" class="ctrl-btn primary" data-wiz-save-prov="${p.id}">${escHtml(this.t('btn.save'))}</button>
                <button type="button" class="mini-btn" data-wiz-close-prov="${p.id}">${escHtml(this.t('btn.cancel'))}</button>
                ${msg ? `<small class="wiz-hint">${escHtml(msg)}</small>` : ''}
              </div>
            </div>`;
        };
        const configuredCount = offline ? 0 : providers.filter(p => p.ready || this.providerStatus[p.id] === 'ready').length;
        const provSummary = offline
          ? this.t('provider.status.offline')
          : this.t('wizard.step5.summary_providers', { count: configuredCount });
        const libSummary = this.snapshot?.library_status?.path
          ? this.t('wizard.step5.library_tracks', { count: this.snapshot.library_status.indexed || 0, path: this.snapshot.library_status.path })
          : (this.draft.library_dir ? this.draft.library_dir : this.t('wizard.step5.summary_library_empty'));
        const modelSummary = mods.yamnet_ready
          ? this.t('settings.models.ready')
          : (mods.downloading ? this.t('settings.models.downloading') : this.t('settings.models.builtin_short'));
        const extrasCount = [this.draft.online_covers, this.draft.online_lyrics, this.draft.online_previews].filter(Boolean).length;
        const extrasSummary = offline
          ? this.t('wizard.step5.summary_extras_off')
          : this.t('wizard.step5.summary_extras_on', { count: extrasCount });
        const secOpen = (id) => (this.openStep5Sections.has(id) || (id === 'providers' && Boolean(this.openProviderKeyId))) ? 'open' : '';

        return `
          <h3 id="wizStepHeading" class="wiz-section-label" tabindex="-1">${escHtml(this.t('wizard.step5.title'))}</h3>
          <div class="wiz-hint" style="margin-bottom:8px">${escHtml(this.t('wizard.step5.skip_note'))}</div>
          <div class="wiz-opt-grid">
            <details class="wiz-opt-details" data-wiz-opt-sec="providers" ${secOpen('providers')}>
              <summary class="wiz-opt-summary">
                <strong>${escHtml(this.t('wizard.step5.providers_title'))}</strong>
                <span class="wiz-opt-pill">${escHtml(provSummary)}</span>
              </summary>
              <div class="wiz-opt-body">
                <small class="wiz-hint">${escHtml(this.t('wizard.step5.test_local_hint'))}</small>
                ${providers.map(p => `
                  <div class="wiz-prov-block">
                    <div class="wiz-prov-row">
                      <div><b>${escHtml(p.name)}</b> <small>${escHtml(p.desc)}</small></div>
                      <div class="wiz-prov-right">
                        <span class="backup-status-pill ${!offline && (p.ready || this.providerStatus[p.id] === 'ready') ? 'configured' : ''}">${escHtml(statusLabel(p))}</span>
                        ${p.needsKey ? `<button type="button" class="mini-btn" data-wiz-cfg-prov="${p.id}" ${offline ? 'disabled' : ''}>${escHtml(this.t('wizard.step5.configure_btn'))}</button>` : ''}
                        <button type="button" class="mini-btn" data-wiz-test-prov="${p.id}" ${offline ? 'disabled' : ''}>${escHtml(this.t('provider.test_btn'))}</button>
                      </div>
                    </div>
                    ${renderProvKeyForm(p)}
                  </div>`).join('')}
              </div>
            </details>
            <details class="wiz-opt-details" data-wiz-opt-sec="library" ${secOpen('library')}>
              <summary class="wiz-opt-summary">
                <strong>${escHtml(this.t('wizard.step5.library_title'))}</strong>
                <span class="wiz-opt-pill">${escHtml(libSummary)}</span>
              </summary>
              <div class="wiz-opt-body">
                <div class="wiz-row">
                  <input type="text" id="wizLibraryInput" class="keys-input" style="flex:1;min-width:140px" value="${escHtml(this.draft.library_dir || '')}" placeholder="C:\\Music" aria-label="${escHtml(this.t('wizard.step5.library_title'))}">
                  <button type="button" class="ctrl-btn" id="wizLibraryPickBtn">${escHtml(this.t('wizard.step5.library_pick'))}</button>
                  <button type="button" class="mini-btn" id="wizLibraryScanBtn">${escHtml(this.t('wizard.step5.library_index_btn'))}</button>
                </div>
                <small id="wizLibStatus" class="wiz-hint">${this.snapshot?.library_status?.path ? escHtml(this.t('wizard.step5.library_tracks', { count: this.snapshot.library_status.indexed || 0, path: this.snapshot.library_status.path })) : ''}</small>
              </div>
            </details>
            <details class="wiz-opt-details" data-wiz-opt-sec="models" ${secOpen('models')}>
              <summary class="wiz-opt-summary">
                <strong>${escHtml(this.t('wizard.step5.models_title'))}</strong>
                <span class="wiz-opt-pill">${escHtml(modelSummary)}</span>
              </summary>
              <div class="wiz-opt-body">
                <div class="wiz-row" style="justify-content:space-between">
                  <small id="wizYamnetStatus">${escHtml(mods.yamnet_ready ? this.t('settings.models.ready') : (mods.downloading ? this.t('settings.models.downloading') : this.t('settings.models.builtin')))}</small>
                  <div class="wiz-row" style="gap:6px">
                    <button type="button" class="ctrl-btn" id="wizYamnetDlBtn" ${offline ? 'disabled' : ''} ${mods.yamnet_ready ? 'hidden' : ''}>${escHtml(this.t('settings.models.yamnet_dl'))}</button>
                    <button type="button" class="mini-btn" id="wizYamnetCancelBtn" ${mods.downloading ? '' : 'hidden'}>${escHtml(this.t('settings.models.yamnet_cancel'))}</button>
                  </div>
                </div>
              </div>
            </details>
            <details class="wiz-opt-details" data-wiz-opt-sec="extras" ${secOpen('extras')}>
              <summary class="wiz-opt-summary">
                <strong>${escHtml(this.t('wizard.step5.online_extras'))}</strong>
                <span class="wiz-opt-pill">${escHtml(extrasSummary)}</span>
              </summary>
              <div class="wiz-opt-body">
                <label class="wiz-inline-check"><input type="checkbox" id="wizOnlineCovers" ${this.draft.online_covers && !offline ? 'checked' : ''} ${offline ? 'disabled' : ''}> <span>${escHtml(this.t('settings.online_covers'))}</span></label>
                <label class="wiz-inline-check"><input type="checkbox" id="wizOnlineLyrics" ${this.draft.online_lyrics && !offline ? 'checked' : ''} ${offline ? 'disabled' : ''}> <span>${escHtml(this.t('settings.online_lyrics'))}</span></label>
                <label class="wiz-inline-check"><input type="checkbox" id="wizOnlinePreviews" ${this.draft.online_previews && !offline ? 'checked' : ''} ${offline ? 'disabled' : ''}> <span>${escHtml(this.t('settings.online_previews'))}</span></label>
              </div>
            </details>
          </div>`;
      }

      const summaryRows = this.buildSummaryItems()
        .map(([k, v]) => `<div class="wiz-sum-row"><span class="wiz-sum-k">${escHtml(k)}</span><strong class="wiz-sum-v">${escHtml(v)}</strong></div>`)
        .join('');
      return `
        <h3 id="wizStepHeading" class="wiz-section-label" tabindex="-1">${escHtml(this.t('wizard.step6.title'))}</h3>
        <div class="wiz-summary-grid">${summaryRows}</div>
        ${this.localCatalogWarning()}
        <p class="wiz-hint" style="margin-top:12px">${escHtml(this.t('wizard.step6.actions_hint'))}</p>
        <div class="wiz-cards-3" style="margin-top:8px">
          <button type="button" class="ctrl-btn primary" data-wiz-finish="open_app" ${this.saving ? 'disabled' : ''}>${escHtml(this.t('wizard.step6.open_app'))}</button>
          <button type="button" class="ctrl-btn" data-wiz-finish="open_widget" ${this.saving ? 'disabled' : ''}>${escHtml(this.t('wizard.step6.open_widget'))}</button>
          <button type="button" class="ctrl-btn" data-wiz-finish="setup_obs" ${this.saving ? 'disabled' : ''}>${escHtml(this.t('wizard.step6.setup_obs'))}</button>
        </div>`;
    }

    renderErrorBanner() {
      if (!this.saveError) return '';
      const details = (this.saveError.items || []).map(item => `<li>${escHtml(item)}</li>`).join('');
      return `
        <div class="wiz-error-box" role="alert">
          <div class="wiz-error-main">
            <strong>${escHtml(this.saveError.title)}</strong>
            ${details ? `<ul>${details}</ul>` : ''}
          </div>
          <button type="button" class="ctrl-btn primary" id="wizRetrySaveBtn" ${this.saving ? 'disabled' : ''}>${escHtml(this.t('wizard.save_retry_btn'))}</button>
        </div>`;
    }

    render({ focusHeading = false } = {}) {
      if (!this.el) return;
      const dots = Array.from({ length: this.maxStep }, (_, idx) => {
        const n = idx + 1;
        return `<span class="wiz-dot ${n === this.step ? 'active' : (n < this.step ? 'done' : '')}" aria-hidden="true"></span>`;
      }).join('');

      // A redraw of the same step keeps the keyboard where it was (the pressed option is rebuilt).
      const focusables = () => Array.from(this.el.querySelectorAll('button, select, input, textarea, a[href]'));
      const keepIndex = !focusHeading && this.el.contains(document.activeElement)
        ? focusables().indexOf(document.activeElement) : -1;

      this.el.innerHTML = `
        <div class="wizard-modal" lang="${escHtml(this.draft.app_lang)}">
          <div class="wizard-head">
            <div>
              <h2 id="wizardTitle">${escHtml(this.t('wizard.title'))}</h2>
              <p>${escHtml(this.t('wizard.subtitle'))}</p>
            </div>
            <button type="button" class="lookup-close" id="wizCloseBtn" aria-label="${escHtml(this.t('btn.close'))}">&times;</button>
          </div>
          <div class="wiz-progress-row">
            <div class="wiz-progress" aria-label="${escHtml(this.t('wizard.step_aria', { step: this.step, total: this.maxStep }))}">${dots}</div>
            <span class="wiz-step-counter">${escHtml(this.t('wizard.step_aria', { step: this.step, total: this.maxStep }))}</span>
          </div>
          ${this.renderErrorBanner()}
          <div class="wizard-body">${this.renderStepBody()}</div>
          <div class="wizard-foot">
            <button type="button" class="ctrl-btn" id="wizBackBtn" ${this.step <= 1 || this.saving ? 'disabled' : ''}>${escHtml(this.t('btn.back'))}</button>
            <div class="wiz-foot-right">
              ${this.step === 5 ? `<button type="button" class="ctrl-btn" id="wizSkipBtn" ${this.saving ? 'disabled' : ''}>${escHtml(this.t('btn.skip'))}</button>` : ''}
              ${this.step < this.maxStep
                ? `<button type="button" class="ctrl-btn primary" id="wizNextBtn" ${this.canGoNext() ? '' : 'disabled'}>${escHtml(this.t('btn.next'))}</button>`
                : `<button type="button" class="ctrl-btn primary" id="wizDoneBtn" ${this.saving ? 'disabled' : ''}>${escHtml(this.t('btn.done'))}</button>`}
            </div>
          </div>
        </div>`;
      this.bindEvents();
      if (keepIndex >= 0) focusables()[keepIndex]?.focus();
      if (focusHeading || (this.isOpen && typeof document !== 'undefined' && !this.el.contains(document.activeElement))) {
        setTimeout(() => {
          if (!this.isOpen || !this.el) return;
          const heading = this.el.querySelector('#wizStepHeading');
          if (heading) heading.focus();
          else this.el.querySelector('button, select, input')?.focus();
        }, 10);
      }
    }

    async triggerLibraryIndex(path) {
      const clean = String(path || '').trim();
      this.draft.library_dir = clean;
      if (!clean) return;
      const st = this.el?.querySelector('#wizLibStatus');
      if (st) st.textContent = this.t('wizard.step5.library_indexing');
      try {
        const res = await fetch('/api/library/index', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ path: clean }),
        });
        const data = await res.json().catch(() => ({}));
        if (st) st.textContent = res.ok ? this.t('wizard.step5.library_bg') : (data.message || `HTTP ${res.status}`);
      } catch (_) {
        if (st) st.textContent = 'Error';
      }
    }

    bindEvents() {
      const root = this.el;
      if (!root) return;
      root.querySelector('#wizCloseBtn')?.addEventListener('click', () => this.close({ cancelled: true }));
      root.querySelector('#wizBackBtn')?.addEventListener('click', () => {
        if (this.step > 1) {
          this.saveError = null;
          this.step--;
          this.render({ focusHeading: true });
        }
      });
      root.querySelector('#wizNextBtn')?.addEventListener('click', () => {
        if (this.step < this.maxStep) {
          this.saveError = null;
          this.step++;
          this.render({ focusHeading: true });
          if (this.step === 2) this.fetchDiagnostics();
        }
      });
      root.querySelector('#wizSkipBtn')?.addEventListener('click', () => {
        this.saveError = null;
        this.step = 6;
        this.render({ focusHeading: true });
      });
      root.querySelector('#wizDoneBtn')?.addEventListener('click', () => this.applyAndFinish('open_app'));
      root.querySelector('#wizStartNowBtn')?.addEventListener('click', () => this.applyAndFinish('open_app', { startImmediately: true }));
      root.querySelector('#wizRetrySaveBtn')?.addEventListener('click', () => {
        this.applyAndFinish(this.pendingFinishAction, { startImmediately: this.pendingStartImmediately });
      });

      root.querySelectorAll('[data-wiz-lang]').forEach(btn => {
        btn.addEventListener('click', () => {
          // Preview inside the wizard only; do NOT switch main app language until /api/config succeeds!
          this.draft.app_lang = btn.dataset.wizLang;
          this.saveError = null;
          this.render({ focusHeading: false });
          this.el?.querySelector(`[data-wiz-lang="${this.draft.app_lang}"]`)?.focus();
        });
      });
      root.querySelectorAll('[data-wiz-mode]').forEach(btn => {
        btn.addEventListener('click', () => {
          this.draft.ui_mode = btn.dataset.wizMode;
          this.saveError = null;
          this.render({ focusHeading: false });
          this.el?.querySelector(`[data-wiz-mode="${this.draft.ui_mode}"]`)?.focus();
        });
      });
      root.querySelectorAll('[data-wiz-src]').forEach(btn => {
        btn.addEventListener('click', () => {
          this.draft.source_kind = btn.dataset.wizSrc;
          let targetDev = this.draft.device;
          if (this.draft.source_kind === 'loopback') {
            targetDev = 'default';
          } else if (this.draft.source_kind === 'mic') {
            const mic = this.devices.find(d => d.kind === 'microphone');
            if (mic) targetDev = String(mic.id);
          } else if (this.draft.source_kind === 'specific') {
            const firstSpecific = this.devices.find(d => String(d.id) !== 'default');
            if (this.draft.device === 'default' && firstSpecific) targetDev = String(firstSpecific.id);
          }
          this.draft.device = targetDev;
          this.render({ focusHeading: false });
          this.switchPreviewDevice(targetDev);
        });
      });
      root.querySelector('#wizDeviceSelect')?.addEventListener('change', e => {
        const nextDev = e.target.value;
        const devObj = this.devices.find(d => String(d.id) === String(nextDev));
        if (nextDev === 'default') this.draft.source_kind = 'loopback';
        else if (devObj?.kind === 'microphone') this.draft.source_kind = 'mic';
        else this.draft.source_kind = 'specific';
        this.draft.device = nextDev;
        this.render({ focusHeading: false });
        this.switchPreviewDevice(nextDev);
      });
      root.querySelector('#wizDiagRefreshBtn')?.addEventListener('click', () => this.fetchDiagnostics());
      root.querySelector('#wizDemoVisBtn')?.addEventListener('click', () => this.applyAndFinish('open_visualizer_demo'));

      root.querySelectorAll('[data-wiz-prof]').forEach(btn => {
        btn.addEventListener('click', () => {
          this.draft.profile = btn.dataset.wizProf;
          this.render({ focusHeading: false });
        });
      });
      root.querySelector('#wizFpsSelect')?.addEventListener('change', e => {
        this.draft.fps = Number(e.target.value) || 60;
        this.render({ focusHeading: false });
      });
      root.querySelector('#wizWidgetFpsSelect')?.addEventListener('change', e => {
        this.draft.widget_fps = Number(e.target.value) || 30;
        this.render({ focusHeading: false });
      });

      root.querySelectorAll('[data-wiz-offline]').forEach(btn => {
        btn.addEventListener('click', () => {
          this.draft.offline_mode = btn.dataset.wizOffline === '1';
          this.modeChosen = true;
          this.render({ focusHeading: false });
        });
      });
      root.querySelector('#wizPrivacyCheck')?.addEventListener('change', e => {
        this.draft.privacy_mode = Boolean(e.target.checked);
      });

      root.querySelectorAll('[data-wiz-opt-sec]').forEach(det => {
        det.addEventListener('toggle', () => {
          const id = det.dataset.wizOptSec;
          if (det.open) this.openStep5Sections.add(id);
          else this.openStep5Sections.delete(id);
        });
      });

      root.querySelectorAll('[data-wiz-cfg-prov]').forEach(btn => {
        btn.addEventListener('click', () => {
          const pid = btn.dataset.wizCfgProv;
          this.openStep5Sections.add('providers');
          this.openProviderKeyId = this.openProviderKeyId === pid ? '' : pid;
          this.render({ focusHeading: false });
        });
      });
      root.querySelectorAll('[data-wiz-close-prov]').forEach(btn => {
        btn.addEventListener('click', () => {
          this.openProviderKeyId = '';
          this.render({ focusHeading: false });
        });
      });
      root.querySelectorAll('[data-wiz-save-prov]').forEach(btn => {
        btn.addEventListener('click', async () => {
          const pid = btn.dataset.wizSaveProv;
          const form = root.querySelector(`[data-wiz-prov-form="${pid}"]`);
          if (!form) return;
          const creds = {};
          form.querySelectorAll('[data-wiz-cred-key]').forEach(inp => {
            const val = inp.value.trim();
            if (val) creds[inp.dataset.wizCredKey] = val;
          });
          if (!Object.keys(creds).length) return;
          btn.disabled = true;
          try {
            const res = await fetch('/api/config', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ credentials: creds }),
            });
            const data = await res.json().catch(() => ({}));
            if (res.ok) {
              if (!this.snapshot) this.snapshot = {};
              if (data.credentials_status) this.snapshot.credentials_status = data.credentials_status;
              this.providerStatus[pid] = 'ready';
              this.providerSaveMsg[pid] = this.t('feedback.applied');
              this.openProviderKeyId = '';
            } else {
              this.providerSaveMsg[pid] = data.message || `HTTP ${res.status}`;
            }
          } catch (_) {
            this.providerSaveMsg[pid] = 'Error';
          }
          this.render({ focusHeading: false });
        });
      });

      root.querySelectorAll('[data-wiz-test-prov]').forEach(btn => {
        btn.addEventListener('click', async () => {
          const prov = btn.dataset.wizTestProv;
          btn.disabled = true;
          try {
            const res = await fetch('/api/providers/test', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ provider: prov }),
            });
            const data = await res.json().catch(() => ({}));
            this.providerStatus[prov] = data.status || 'error';
          } catch (_) {
            this.providerStatus[prov] = 'error';
          }
          this.render({ focusHeading: false });
        });
      });

      root.querySelector('#wizLibraryPickBtn')?.addEventListener('click', async () => {
        const st = root.querySelector('#wizLibStatus');
        const inp = root.querySelector('#wizLibraryInput');
        try {
          const res = await fetch('/api/library/pick-folder', { method: 'POST' });
          const data = await res.json().catch(() => ({}));
          if (res.ok && data.path) {
            if (inp) inp.value = data.path;
            this.draft.library_dir = data.path;
            await this.triggerLibraryIndex(data.path);
          } else if (res.status === 501 || data.supported === false) {
            if (st) st.textContent = this.t('wizard.step5.library_picker_unavail');
            inp?.focus();
          }
        } catch (_) {
          if (st) st.textContent = this.t('wizard.step5.library_picker_unavail');
          inp?.focus();
        }
      });

      root.querySelector('#wizLibraryScanBtn')?.addEventListener('click', async () => {
        const inp = root.querySelector('#wizLibraryInput');
        await this.triggerLibraryIndex(inp?.value || '');
      });

      root.querySelector('#wizYamnetDlBtn')?.addEventListener('click', async () => {
        const st = root.querySelector('#wizYamnetStatus');
        if (st) st.textContent = this.t('settings.models.downloading');
        try {
          await fetch('/api/models/yamnet', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action: 'download' }),
          });
        } catch (_) {}
      });
      root.querySelector('#wizYamnetCancelBtn')?.addEventListener('click', async () => {
        try {
          await fetch('/api/models/yamnet', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action: 'cancel' }),
          });
        } catch (_) {}
      });

      root.querySelector('#wizOnlineCovers')?.addEventListener('change', e => { this.draft.online_covers = Boolean(e.target.checked); });
      root.querySelector('#wizOnlineLyrics')?.addEventListener('change', e => { this.draft.online_lyrics = Boolean(e.target.checked); });
      root.querySelector('#wizOnlinePreviews')?.addEventListener('change', e => { this.draft.online_previews = Boolean(e.target.checked); });

      root.querySelectorAll('[data-wiz-finish]').forEach(btn => {
        btn.addEventListener('click', () => this.applyAndFinish(btn.dataset.wizFinish));
      });
    }
  }

  window.HearShapeWizard = new HearShapeWizard();
})();
