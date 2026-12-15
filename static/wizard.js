(() => {
  'use strict';

  const i18n = () => window.HearShapeI18n;

  function escHtml(val) {
    return String(val ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  // First run asks only what HearShape cannot guess: the language, whether sound may go online,
  // and that it hears the computer. Everything else has a working default and lives in Settings.
  class HearShapeWizard {
    constructor() {
      this.el = null;
      this.step = 1;
      this.maxStep = 2;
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
      this.libraryNote = '';
      this.libraryPickerMissing = false;
      this.libraryTyped = '';
      this.draft = {
        app_lang: i18n() ? i18n().getLang() : 'ru',
        device: 'default',
        profile: 'auto',
        fps: 60,
        widget_fps: 30,
        offline_mode: true,
        privacy_mode: false,
        library_dir: '',
      };
      this.modeChosen = false;
      // Profile and FPS come from the server; until they do, a re-run must not overwrite them.
      this.visualKnown = false;
      this.widgetKnown = false;
      this.devices = [];
      this.diag = null;
      this.snapshot = null;
      this.signalLevel = 0;
      this.onFinishAction = null;
    }

    t(key, vars) {
      return i18n() ? i18n().t(key, vars, this.draft.app_lang) : key;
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
          this.draft.device = snap.device || 'default';
          this.draft.offline_mode = Boolean(snap.offline_mode);
          // Running the wizard again starts from the saved answer; the first run has none.
          this.modeChosen = Boolean(snap.setup_completed);
          this.draft.privacy_mode = Boolean(snap.privacy_mode);
          this.draft.library_dir = snap.library_dir || '';
          if (visualCfg?.visual) {
            this.draft.profile = visualCfg.visual.profile || 'auto';
            // A fresh install reports the stock 120; the first run settles on 60 to spare weaker machines.
            const fps = Number(visualCfg.visual.fps || 60);
            this.draft.fps = snap.setup_completed === false && fps === 120 ? 60 : fps;
            this.visualKnown = true;
          }
          if (visualCfg?.widget) {
            this.draft.widget_fps = Number(visualCfg.widget.fps || 30);
            this.widgetKnown = true;
          }
        }
        if (snap.setup_completed === false && !this.autoOpened && !this.isOpen) {
          this.autoOpened = true;
          this.open(1);
        }
      }
      if (this.isOpen) this.updateLiveIndicators();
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
          hintText: this.t('wizard.sound_ok'),
        };
      }
      return {
        state: 'silence',
        pct,
        meterText: this.t('audio.silence'),
        hintText: this.t('wizard.sound_waiting'),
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
      if (this.step === 2) this.updateSignal(this.signalLevel);
      const libStatus = this.el.querySelector('#wizLibStatus');
      const ls = this.snapshot?.library_status || {};
      if (libStatus && !this.libraryNote) {
        if (ls.indexing) libStatus.textContent = this.t('wizard.step5.library_indexing');
        else if (ls.error) libStatus.textContent = ls.error;
        else if (ls.path) libStatus.textContent = this.t('wizard.step5.library_tracks', { count: ls.indexed || 0, path: ls.path });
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
      this.libraryNote = '';
      this.libraryPickerMissing = false;
      this.libraryTyped = '';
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
            } else if (!this.el.contains(active) || active === last) {
              e.preventDefault();
              first.focus();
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

    async applyAndFinish(action = 'open_app') {
      if (this.saving) return;
      this.saving = true;
      this.saveError = null;
      this.render({ focusHeading: false });

      // Phase 1: save settings WITHOUT marking setup_completed=true yet so a partial failure
      // (e.g., visual save error) NEVER skips the wizard on next reload.
      const offForced = Boolean(this.snapshot?.offline_forced_by_env);
      const cfgPayload = {
        app_lang: this.draft.app_lang,
        device: this.draft.device,
        offline_mode: Boolean(this.draft.offline_mode) || offForced,
        privacy_mode: Boolean(this.draft.privacy_mode || this.snapshot?.privacy_forced_by_env),
      };

      // Partial patches keep palette, particle layers and widget size. The first run settles on the defaults;
      // a re-run sends only what it read from the server (an empty body would reset everything).
      const firstRun = this.snapshot?.setup_completed !== true;
      const visPayload = {};
      if (firstRun || this.visualKnown) visPayload.visual_patch = { profile: this.draft.profile, fps: Number(this.draft.fps || 60) };
      if (firstRun || this.widgetKnown) visPayload.widget_patch = { fps: Number(this.draft.widget_fps || 30) };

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

      if (Object.keys(visPayload).length) try {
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
        // Keep wizard OPEN, preserve all entered draft values, and do NOT mutate app language until saved!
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
      if (i18n()) i18n().setLang(confirmedLang);
      if (visData && typeof window.hearshapeSyncVisualConfig === 'function') {
        window.hearshapeSyncVisualConfig(visData);
      }
      this.close({ cancelled: false });
      if (typeof this.onFinishAction === 'function') {
        this.onFinishAction(action, cfgData || { ...cfgPayload, setup_completed: true });
      }
    }

    hasOwnMusic() {
      return Boolean((this.draft.library_dir || '').trim() || Number(this.snapshot?.library_status?.indexed || 0) > 0);
    }

    // Step 1 has no preset recognition mode: going on without an answer would save Local only unasked.
    canGoNext() {
      const answered = this.step !== 1 || this.modeChosen || Boolean(this.snapshot?.offline_forced_by_env);
      return !this.saving && answered;
    }

    renderModeCard(offline, disabled) {
      const chosen = this.modeChosen || Boolean(this.snapshot?.offline_forced_by_env);
      const local = Boolean(this.draft.offline_mode) || Boolean(this.snapshot?.offline_forced_by_env);
      const active = chosen && (offline ? local : !local);
      const title = offline ? 'wizard.step4.local_title' : 'wizard.step4.online_title';
      const desc = offline ? 'wizard.local_desc' : 'wizard.online_desc';
      return `
        <button type="button" class="wiz-card${active ? ' active' : ''}" data-wiz-offline="${offline ? 1 : 0}" aria-pressed="${active}" ${disabled ? 'disabled' : ''}>
          <strong>${escHtml(this.t(title))}</strong>
          <span>${escHtml(this.t(desc))}</span>
        </button>`;
    }

    renderStepBody() {
      if (this.step === 1) {
        const locales = i18n() ? i18n().LOCALES : ['ru', 'en', 'ko', 'ja', 'zh-Hans'];
        const labels = i18n() ? i18n().LOCALE_LABELS : { ru: 'Русский', en: 'English' };
        const langBtns = locales.map(code => `
          <button type="button" class="wiz-pill${this.draft.app_lang === code ? ' active' : ''}" data-wiz-lang="${code}" aria-pressed="${this.draft.app_lang === code}" lang="${code}">
            ${escHtml(labels[code] || code)}
          </button>`).join('');
        const offForced = Boolean(this.snapshot?.offline_forced_by_env);
        const privForced = Boolean(this.snapshot?.privacy_forced_by_env);
        const chosen = this.modeChosen || offForced;
        const local = Boolean(this.draft.offline_mode) || offForced;
        let extra = '';
        if (chosen && !local) {
          extra = `
            <label class="wiz-check-card">
              <input type="checkbox" id="wizPrivacyCheck" ${this.draft.privacy_mode || privForced ? 'checked' : ''} ${privForced ? 'disabled' : ''}>
              <div>
                <strong>${escHtml(this.t('wizard.privacy_label'))}</strong>
                <small>${escHtml(this.t('wizard.privacy_hint'))}</small>
              </div>
            </label>`;
        } else if (chosen && local) {
          const status = this.libraryNote
            || (this.snapshot?.library_status?.path
              ? this.t('wizard.step5.library_tracks', { count: this.snapshot.library_status.indexed || 0, path: this.snapshot.library_status.path })
              : (this.draft.library_dir || ''));
          extra = `
            <div class="wiz-local-box">
              ${this.hasOwnMusic() ? '' : `<div class="wiz-warn-box" role="note">${escHtml(this.t('wizard.local_need_music'))}</div>`}
              <div class="wiz-row">
                <button type="button" class="ctrl-btn" id="wizLibraryPickBtn">${escHtml(this.t('wizard.step5.library_pick'))}</button>
                ${this.libraryPickerMissing ? `
                  <input type="text" id="wizLibraryInput" class="keys-input wiz-lib-input" value="${escHtml(this.libraryTyped || this.draft.library_dir || '')}" placeholder="C:\\Music" aria-label="${escHtml(this.t('wizard.step5.library_pick'))}">
                  <button type="button" class="ctrl-btn" id="wizLibraryScanBtn">${escHtml(this.t('wizard.step5.library_index_btn'))}</button>` : ''}
              </div>
              <small id="wizLibStatus" class="wiz-hint" role="status" aria-live="polite">${escHtml(status)}</small>
            </div>`;
        }
        return `
          <h3 id="wizStepHeading" class="wiz-section-label" tabindex="-1">${escHtml(this.t('wizard.lang_title'))}</h3>
          <div class="wiz-lang-row">${langBtns}</div>
          <h3 class="wiz-section-label">${escHtml(this.t('wizard.step1.recognition_title'))}</h3>
          <div class="wiz-cards-2">
            ${this.renderModeCard(false, offForced)}
            ${this.renderModeCard(true, false)}
          </div>
          ${extra}`;
      }

      // Outputs of the computer first, microphones after them.
      const list = this.devices.length
        ? [...this.devices].sort((a, b) => Number(a.kind === 'microphone') - Number(b.kind === 'microphone'))
        : [{ id: 'default', name: '', kind: 'loopback' }];
      const opts = list.map(d => {
        const idStr = String(d.id);
        const name = String(d.name || idStr).replace(/\s*\[Loopback\]$/i, '');
        const lbl = idStr === 'default'
          ? this.t('wizard.source_default')
          : ((d.kind === 'microphone' ? this.t('wizard.mic_prefix') : '') + name);
        return `<option value="${escHtml(idStr)}" ${idStr === String(this.draft.device) ? 'selected' : ''}>${escHtml(lbl)}</option>`;
      }).join('');
      const sigState = this.getAudioSignalState();
      return `
        <h3 id="wizStepHeading" class="wiz-section-label" tabindex="-1">${escHtml(this.t('wizard.sound_title'))}</h3>
        <p class="wiz-hint">${escHtml(this.t('wizard.sound_intro'))}</p>
        <div class="wiz-signal-row">
          <div class="audio-signal-meter wiz-meter"><div class="audio-signal-fill" id="wizSignalFill" style="width:${sigState.pct}%"></div></div>
          <span class="audio-signal-label ${sigState.state === 'signal' ? 'is-live' : (sigState.state === 'disconnected' ? 'is-warn' : '')}" id="wizSignalLabel">${escHtml(sigState.meterText)}</span>
        </div>
        <small id="wizSignalStateHint" class="wiz-hint wiz-signal-hint" role="status" aria-live="polite" data-audio-state="${sigState.state}">${escHtml(sigState.hintText)}</small>
        <label class="wiz-field wiz-source-field">
          <span>${escHtml(this.t('wizard.source_label'))}</span>
          <select id="wizDeviceSelect" class="ctrl-select">${opts}</select>
        </label>`;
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

      const last = this.step === this.maxStep;
      const nextBlocked = !last && !this.canGoNext() && !this.saving;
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
            ${this.step > 1 ? `<button type="button" class="ctrl-btn" id="wizBackBtn" ${this.saving ? 'disabled' : ''}>${escHtml(this.t('btn.back'))}</button>` : '<span></span>'}
            <div class="wiz-foot-right">
              ${nextBlocked ? `<small id="wizNextHint" class="wiz-hint">${escHtml(this.t('wizard.pick_mode_hint'))}</small>` : ''}
              ${last
                ? `<button type="button" class="ctrl-btn primary" id="wizDoneBtn" ${this.saving ? 'disabled' : ''}>${escHtml(this.t('btn.done'))}</button>`
                : `<button type="button" class="ctrl-btn primary" id="wizNextBtn" ${nextBlocked ? 'aria-describedby="wizNextHint"' : ''} ${this.canGoNext() ? '' : 'disabled'}>${escHtml(this.t('btn.next'))}</button>`}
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

    setLibraryNote(text) {
      this.libraryNote = text;
      const st = this.el?.querySelector('#wizLibStatus');
      if (st) st.textContent = text;
    }

    async triggerLibraryIndex(path) {
      const clean = String(path || '').trim();
      if (!clean) return;
      this.libraryTyped = clean;
      this.setLibraryNote(this.t('wizard.step5.library_indexing'));
      try {
        const res = await fetch('/api/library/index', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ path: clean }),
        });
        const data = await res.json().catch(() => ({}));
        if (res.ok) this.draft.library_dir = clean;
        this.libraryNote = res.ok ? this.t('wizard.library_added', { path: clean }) : (data.message || `HTTP ${res.status}`);
      } catch (_) {
        this.libraryNote = this.t('wizard.library_failed');
      }
      // The warning about a missing folder goes away once one is given.
      if (this.isOpen && this.step === 1) this.render({ focusHeading: false });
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
        if (this.step < this.maxStep && this.canGoNext()) {
          this.saveError = null;
          this.step++;
          this.render({ focusHeading: true });
          this.fetchDiagnostics();
        }
      });
      root.querySelector('#wizDoneBtn')?.addEventListener('click', () => this.applyAndFinish('open_app'));
      root.querySelector('#wizRetrySaveBtn')?.addEventListener('click', () => this.applyAndFinish('open_app'));

      root.querySelectorAll('[data-wiz-lang]').forEach(btn => {
        btn.addEventListener('click', () => {
          // Preview inside the wizard only; do NOT switch main app language until /api/config succeeds!
          this.draft.app_lang = btn.dataset.wizLang;
          this.saveError = null;
          this.render({ focusHeading: false });
          this.el?.querySelector(`[data-wiz-lang="${this.draft.app_lang}"]`)?.focus();
        });
      });
      root.querySelectorAll('[data-wiz-offline]').forEach(btn => {
        btn.addEventListener('click', () => {
          this.draft.offline_mode = btn.dataset.wizOffline === '1';
          this.modeChosen = true;
          this.render({ focusHeading: false });
          this.el?.querySelector(`[data-wiz-offline="${btn.dataset.wizOffline}"]`)?.focus();
        });
      });
      root.querySelector('#wizPrivacyCheck')?.addEventListener('change', e => {
        this.draft.privacy_mode = Boolean(e.target.checked);
      });
      root.querySelector('#wizDeviceSelect')?.addEventListener('change', e => {
        this.switchPreviewDevice(e.target.value);
      });

      root.querySelector('#wizLibraryPickBtn')?.addEventListener('click', async () => {
        try {
          const res = await fetch('/api/library/pick-folder', { method: 'POST' });
          const data = await res.json().catch(() => ({}));
          if (res.ok && data.path) {
            await this.triggerLibraryIndex(data.path);
            return;
          }
          if (res.ok) return; // the folder dialog was cancelled
        } catch (_) {}
        // No system folder dialog here: offer a field for the path instead.
        this.libraryPickerMissing = true;
        this.libraryNote = this.t('wizard.step5.library_picker_unavail');
        this.render({ focusHeading: false });
        this.el?.querySelector('#wizLibraryInput')?.focus();
      });
      root.querySelector('#wizLibraryScanBtn')?.addEventListener('click', () => {
        this.triggerLibraryIndex(root.querySelector('#wizLibraryInput')?.value || '');
      });
    }
  }

  window.HearShapeWizard = new HearShapeWizard();
})();
