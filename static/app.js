  const byId = (id) => document.getElementById(id);
  const translate = (text) => (window.HearShapeI18n?.getLang() === 'ru' ? text : (window.HearShapePhrases?.translate(text) || text));
  const tr = (key, vars, fallback) => (window.HearShapeI18n ? window.HearShapeI18n.t(key, vars) : (fallback || key));
  const SVG_NS = 'http://www.w3.org/2000/svg';
  let stopped = false;
  let currentSong = null;
  let currentLookup = null;
  let lastStateData = null;
  let debugTimer = null;
  let vizSocket = null;
  let lastStatusSig = '';
  let lastSceneSig = '';
  let lastLookupSig = '';
  let lastEnginesSig = '';
  let lastHistorySig = '';
  let lastDebugText = '';
  let activeManualScanId = 0;
  let manualIdentifyTimer = null;
  let historySearchQuery = '';
  let userOpenedHealth = false;
  let openBackupEngineId = '';
  let lastCredentialsStatus = {};
  let lastCredentialsSig = '';
  const confirmedConfig = {
    mode: 'auto', rescue_mode: 'auto', device: 'default', privacy_mode: false,
    offline_mode: false, persist_history: false, listening_paused: false,
    sensitivity: 65, dedupe_events: true, group_sounds: true,
  };
  let openLayerMenuId = '';
  let serverDevices = [];
  let settingsTab = 'audio';
  const seenHistoryKeys = new Set();
  const expandedSoundIds = new Set();
  const expandedHistoryKeys = new Set();

  const ICON_PATHS = {
    wave: ['M3 12v0', 'M7 8v8', 'M11 4v16', 'M15 7v10', 'M19 10v4'],
    music: ['M9 18V5l12-2v13', 'M6 18a3 3 0 1 0 3-3', 'M18 16a3 3 0 1 0 3-3'],
    rain: ['M4 14.5A4.5 4.5 0 0 1 8.5 10h.5A5 5 0 0 1 19 11.5a3.5 3.5 0 0 1-1 6.8', 'M8 19v2', 'M12 18v3', 'M16 19v2'],
    ambient: ['M2 8c2-2 4-2 6 0s4 2 6 0 4-2 6 0', 'M2 13c2-2 4-2 6 0s4 2 6 0 4-2 6 0', 'M2 18c2-2 4-2 6 0s4 2 6 0 4-2 6 0'],
    vinyl: ['M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20', 'M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6'],
    thunder: ['M13 2L4 14h7l-1 8 9-12h-7l1-8z'],
    wind: ['M3 8h11a3 3 0 1 0-3-3', 'M3 13h15a2.5 2.5 0 1 1-2.5 2.5', 'M3 18h8'],
    waves: ['M2 12c2-2 4-2 6 0s4 2 6 0 4-2 6 0', 'M2 17c2-2 4-2 6 0s4 2 6 0 4-2 6 0'],
    fire: ['M12 3c2 3 5 5.5 5 10a5 5 0 0 1-10 0c0-2.5 1.5-4.5 2.5-6 .5 1.5 1.5 2 2 2-.2-2 .2-4 .5-6z'],
    mic: ['M12 3a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3z', 'M19 11a7 7 0 0 1-14 0', 'M12 18v3', 'M8 21h8'],
    bell: ['M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9', 'M13.73 21a2 2 0 0 1-3.46 0'],
    keyboard: ['M3 6h18a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1z', 'M6 10h.01', 'M10 10h.01', 'M14 10h.01', 'M18 10h.01', 'M8 14h8'],
    nature: ['M12 22v-9', 'M7 13a5 5 0 0 1 10 0c0 3-2.5 5-5 5s-5-2-5-5z'],
    city: ['M3 21h18', 'M5 21V7l6-3v17', 'M13 21V11l6-2v12'],
    spark: ['M12 2v4', 'M12 18v4', 'M4.9 4.9l2.8 2.8', 'M16.3 16.3l2.8 2.8', 'M2 12h4', 'M18 12h4'],
    app: ['M4 5h16a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1z', 'M3 9h18'],
  };

  function makeSvgIcon(name) {
    const svg = document.createElementNS(SVG_NS, 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('fill', 'none');
    svg.setAttribute('stroke', 'currentColor');
    svg.setAttribute('stroke-width', '1.8');
    svg.setAttribute('stroke-linecap', 'round');
    svg.setAttribute('stroke-linejoin', 'round');
    const paths = ICON_PATHS[name] || ICON_PATHS.spark;
    for (const d of paths) {
      const p = document.createElementNS(SVG_NS, 'path');
      p.setAttribute('d', d);
      svg.append(p);
    }
    return svg;
  }

  byId('sceneWaveIcon').append(makeSvgIcon('wave'));
  byId('coverPlaceholder').append(makeSvgIcon('music'));
  byId('lookupCoverPlaceholder').append(makeSvgIcon('music'));

  const prefs = (() => {
    const defaults = {
      ui_view: 'scene',
      scene_detail: 'smart',
      origin_detail: 'domain',
      show_confidence: false,
      show_engine_tag: true,
      orb_style: 'auto',
    };
    try {
      const saved = JSON.parse(localStorage.getItem('hearshape_prefs_v2') || '{}');
      return {
        ui_view: ['orb', 'scene', 'overlay'].includes(saved.ui_view) ? saved.ui_view : defaults.ui_view,
        scene_detail: ['minimal', 'smart', 'detailed', 'expert'].includes(saved.scene_detail) ? saved.scene_detail : defaults.scene_detail,
        origin_detail: ['off', 'app', 'domain', 'full'].includes(saved.origin_detail) ? saved.origin_detail : defaults.origin_detail,
        show_confidence: typeof saved.show_confidence === 'boolean' ? saved.show_confidence : defaults.show_confidence,
        show_engine_tag: typeof saved.show_engine_tag === 'boolean' ? saved.show_engine_tag : defaults.show_engine_tag,
        orb_style: typeof saved.orb_style === 'string' && saved.orb_style ? saved.orb_style : defaults.orb_style,
      };
    } catch {
      return defaults;
    }
  })();

  const reducedMediaQuery = window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : null;
  function syncReducedMotion(forcedReduced = null) {
    const active = typeof forcedReduced === 'boolean'
      ? forcedReduced
      : Boolean(viz ? viz.reduced : reducedMediaQuery?.matches);
    document.documentElement.dataset.reducedMotion = active ? 'true' : 'false';
  }
  reducedMediaQuery?.addEventListener?.('change', () => syncReducedMotion());

  const viz = window.HearShapeVisualizer
    ? new window.HearShapeVisualizer(byId('orbGlCanvas'), byId('orbOverlayCanvas'), byId('miniVizCanvas'))
    : null;
  syncReducedMotion();

  function syncOrbStyle(style) {
    const label = style?.label || 'Liquid Glass';
    byId('orbStyleLabel').textContent = tr('orb.style.prefix', { label }, 'Авто: ' + label);
    const isAuto = (byId('orbStyleSelect')?.value || 'auto') === 'auto';
    const badge = byId('orbStyleBadge');
    if (badge) badge.hidden = !isAuto;
  }

  if (viz) {
    viz.onStyleChange = syncOrbStyle;
    const syncRendererBadge = (webgl) => {
      const tag = byId('orbWebglTag');
      if (!tag) return;
      tag.hidden = Boolean(webgl);
      tag.textContent = webgl ? '' : '2D Fallback';
    };
    viz.onRendererChange = syncRendererBadge;
    syncOrbStyle(viz.selectedStyle);
    syncRendererBadge(viz.isWebGL);
    const sel = byId('orbStyleSelect');
    for (const p of viz.getPresetList()) {
      const opt = document.createElement('option');
      opt.value = p.id;
      opt.textContent = p.label;
      sel.append(opt);
    }
    sel.value = 'auto';
    syncOrbStyle(viz.selectedStyle);
  }
  const visualControls = viz && new window.HearShapeVisualControls(
    { visualRoot: byId('orbVisualControls'), overlayRoot: byId('overlayControls') },
    viz,
    (style) => {
      byId('orbStyleSelect').value = style;
      syncOrbStyle(viz.selectedStyle);
      if (Object.hasOwn(prefs, 'orb_style')) {
        delete prefs.orb_style;
        try { localStorage.setItem('hearshape_prefs_v2', JSON.stringify(prefs)); } catch {}
      }
    },
    prefs.orb_style === 'auto' ? '' : prefs.orb_style,
    (reduced) => syncReducedMotion(reduced),
  );
  addEventListener('pagehide', (event) => {
    if (!event.persisted) {
      viz?.dispose();
      visualControls?.closePreview();
    }
  });

  function applyViewMode() {
    const view = prefs.ui_view;
    const isOrb = view === 'orb';
    const isOverlay = view === 'overlay';
    const isScene = view === 'scene';
    const settingsOpen = byId('settingsPanel').classList.contains('open');
    document.querySelector('.container').classList.toggle('settings-open', settingsOpen);
    byId('orbView').classList.toggle('active', isOrb);
    byId('overlayView').classList.toggle('active', isOverlay);
    byId('detailedWrap').classList.toggle('hidden', !isScene);
    for (const [id, on] of [['tabScene', isScene], ['tabOrb', isOrb], ['tabOverlay', isOverlay]]) {
      byId(id).classList.toggle('active', on && !settingsOpen);
      byId(id).setAttribute('aria-selected', String(on && !settingsOpen));
    }
    document.querySelectorAll('.quick-path-btn').forEach((btn) => {
      const target = btn.dataset.quickView;
      btn.classList.toggle('active', (target === 'scene' && isScene) || (target === 'orb' && isOrb) || (target === 'overlay' && isOverlay));
    });
    if (!isOverlay) visualControls?.closePreview();
    if (!isOrb || settingsOpen) visualControls?.effectLab?.stopTest();
    if (viz) viz.setView(isOrb && !settingsOpen ? 'orb' : 'scene');
  }
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) visualControls?.effectLab?.stopTest();
  });
  window.hearshapeSwitchView = (view) => {
    if (!['scene', 'orb', 'overlay'].includes(view)) return;
    prefs.ui_view = view;
    savePrefs();
    setSettingsOpen(false);
  };
  window.hearshapeOpenSettings = (tab) => setSettingsOpen(true, tab || 'audio');

  function setSettingsTab(tab) {
    settingsTab = tab === 'diag' ? 'diag' : 'audio';
    const isDiag = settingsTab === 'diag';
    byId('settingsTabAudio').classList.toggle('active', !isDiag);
    byId('settingsTabAudio').setAttribute('aria-selected', String(!isDiag));
    byId('settingsTabDiag').classList.toggle('active', isDiag);
    byId('settingsTabDiag').setAttribute('aria-selected', String(isDiag));
    byId('settingsAudioPane').hidden = isDiag;
    byId('settingsDiagPane').hidden = !isDiag;
    const panelOpen = byId('settingsPanel').classList.contains('open');
    if (panelOpen && isDiag) {
      fetchDebugLogs();
      if (!debugTimer) debugTimer = setInterval(fetchDebugLogs, 2000);
    } else if (debugTimer) {
      clearInterval(debugTimer);
      debugTimer = null;
    }
  }

  function formatStatusLabel(text) {
    if (!text) return tr('status.connecting', null, 'Подключение…');
    const map = {
      'Listening': tr('status.listening', null, 'Слушаю'),
      'Paused': tr('status.paused', null, 'Пауза прослушивания'),
      'Waiting for audio…': tr('audio.waiting', null, 'Ожидание звука…'),
      'Waiting for audio...': tr('audio.waiting', null, 'Ожидание звука…'),
      'Starting audio capture…': tr('status.starting', null, 'Запуск захвата звука…'),
      'Waiting for Windows audio output…': tr('status.waiting_windows', null, 'Ожидание аудиовыхода Windows…'),
      'Connecting...': tr('status.connecting', null, 'Подключение…'),
      'Reconnecting...': tr('status.reconnecting', null, 'Переподключение…'),
    };
    return map[text] || text;
  }

  function setActionFeedback(message, kind = '') {
    for (const id of ['actionFeedback', 'orbActionFeedback']) {
      const el = byId(id);
      if (!el) continue;
      el.className = 'action-feedback' + (message ? (' visible' + (kind ? ' ' + kind : '')) : '');
      el.textContent = message || '';
    }
  }

  function syncUploadFormats(formats) {
    if (!formats || typeof formats !== 'object') return;
    const input = byId('fileInput');
    const melInput = byId('melodyFileInput');
    if (formats.accept && input.accept !== formats.accept) input.accept = formats.accept;
    if (melInput && formats.accept && melInput.accept !== formats.accept) melInput.accept = formats.accept;
    const hint = byId('dropHint');
    if (hint) {
      const fmtLabel = formats.label || 'WAV';
      hint.textContent = tr('scene.drop_hint', { fmt: fmtLabel }, 'Перетащите ' + fmtLabel + ' файл сюда или нажмите R для распознавания');
    }
    const uploadBtn = byId('uploadBtn');
    if (uploadBtn) {
      uploadBtn.title = tr('btn.file_title', null, 'Распознать локальный аудиофайл') + ' (' + (formats.label || 'WAV') + ')';
    }
  }

  function renderLookupResult(entry) {
    const sig = JSON.stringify(entry || null);
    if (sig === lastLookupSig) return;
    lastLookupSig = sig;
    currentLookup = entry || null;
    const card = byId('lookupResultCard');
    if (!entry) {
      card.classList.remove('visible');
      return;
    }
    byId('lookupBadge').textContent = entry.lookup_label || (entry.lookup_kind === 'file' ? 'Из файла' : (entry.lookup_kind === 'melody' ? 'По мелодии' : 'Из буфера'));
    const tierBadge = byId('lookupTierBadge');
    if (tierBadge) {
      if (entry.match_label || entry.match_kind) {
        const mk = entry.match_kind || 'recording';
        tierBadge.hidden = false;
        tierBadge.className = 'match-tier-badge' + (mk === 'composition_unknown_version' ? ' is-unknown' : (mk === 'ambiguous_candidates' ? ' is-ambiguous' : ''));
        tierBadge.textContent = entry.match_label || (mk === 'composition_unknown_version' ? 'Вероятно, эта композиция' : (mk === 'ambiguous_candidates' ? 'Есть похожие варианты' : 'Найдена запись'));
      } else {
        tierBadge.hidden = true;
      }
    }
    const savedNote = byId('lookupSavedNote');
    if (savedNote) savedNote.hidden = entry.match_kind === 'ambiguous_candidates';

    byId('lookupTitle').textContent = entry.title || '';
    byId('lookupArtist').textContent = entry.artist || '';
    const metaParts = [];
    if (entry.album) metaParts.push(entry.album);
    if (entry.genre) metaParts.push(entry.genre);
    if (entry.cover_version) metaParts.push('Версия: ' + entry.cover_version);
    if (entry.match_kind === 'composition_unknown_version') {
      const tr = Number(entry.transposition || 0);
      const tm = Number(entry.tempo_ratio || 1);
      if (tr) metaParts.push('Сдвиг: ' + (tr > 0 ? '+' : '') + tr + ' полут.');
      if (Math.abs(tm - 1) >= 0.04) metaParts.push('Темп: ' + tm.toFixed(2) + '×');
    }
    if (prefs.show_engine_tag && entry.source) metaParts.push(entry.source);
    if (entry.time) metaParts.push(entry.time);
    byId('lookupMeta').textContent = metaParts.join(' · ');

    const candHost = byId('lookupCandidates');
    if (candHost) {
      const cands = Array.isArray(entry.candidates) ? entry.candidates : [];
      if (cands.length > 1 || entry.match_kind === 'ambiguous_candidates') {
        candHost.hidden = false;
        candHost.replaceChildren(...cands.map((c, idx) => {
          const r = element('div', 'candidate-row');
          const pct = Math.round((c.confidence_score || c.score || 0) * 100);
          r.append(
            element('span', 'collection-row-name', `${idx + 1}. ${c.artist} — ${c.title}`),
            element('span', '', `${pct}%`),
          );
          return r;
        }));
      } else {
        candHost.hidden = true;
        candHost.replaceChildren();
      }
    }

    const cov = coverUrl(entry.cover);
    const covBox = byId('lookupCover');
    if (cov) {
      if (byId('lookupCoverImg').src !== cov) byId('lookupCoverImg').src = cov;
      covBox.classList.add('has-img');
    } else {
      byId('lookupCoverImg').removeAttribute('src');
      covBox.classList.remove('has-img');
    }
    const q = encodeURIComponent((entry.artist || '') + ' ' + (entry.title || ''));
    byId('lookupYtLink').href = 'https://www.youtube.com/results?search_query=' + q;
    byId('lookupSpLink').href = 'https://open.spotify.com/search/' + q;
    card.classList.add('visible');
  }

  function savePrefs() {
    try { localStorage.setItem('hearshape_prefs_v2', JSON.stringify(prefs)); } catch {}
    applyViewMode();
    lastSceneSig = '';
    lastHistorySig = '';
    if (lastStateData) {
      renderScene(lastStateData);
      updateHistory(lastStateData.history || []);
    }
  }

  function safeHttpUrl(value) {
    try {
      const u = new URL(value);
      if (u.protocol === 'https:' || u.protocol === 'http:') return u.href;
    } catch {}
    return '';
  }

  function formatOriginText(origin, detail) {
    if (!origin || detail === 'off') return '';
    const app = origin.app || '';
    if (detail === 'app') return app;
    if (detail === 'domain') return [app, origin.domain].filter(Boolean).join(' · ');
    const parts = [app];
    if (origin.url) parts.push(origin.url);
    else if (origin.domain) parts.push(origin.domain);
    if (origin.window_title && origin.window_title !== app) parts.push(origin.window_title);
    if (origin.device) parts.push(origin.device);
    return parts.filter(Boolean).join(' · ');
  }

  function renderOriginNode(container, origin) {
    const detail = prefs.origin_detail;
    if (!origin || detail === 'off') {
      container.classList.add('origin-empty');
      container.replaceChildren();
      return;
    }
    const nodes = [];
    if (origin.app) nodes.push(document.createTextNode(origin.app));
    if (detail === 'domain' && origin.domain) {
      nodes.push(document.createTextNode(' · ' + origin.domain));
    } else if (detail === 'full') {
      const href = safeHttpUrl(origin.url);
      if (href) {
        nodes.push(document.createTextNode(' — '));
        const link = document.createElement('a');
        link.href = href;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        link.textContent = href.length > 74 ? (href.slice(0, 74) + '…') : href;
        nodes.push(link);
      } else if (origin.domain) {
        nodes.push(document.createTextNode(' · ' + origin.domain));
      }
      if (origin.window_title && origin.window_title !== origin.app) {
        const wt = origin.window_title.length > 64 ? (origin.window_title.slice(0, 64) + '…') : origin.window_title;
        nodes.push(document.createTextNode(' · ' + wt));
      }
      if (origin.device) {
        nodes.push(document.createTextNode(' · ' + origin.device));
      }
    }
    if (!nodes.length) {
      container.classList.add('origin-empty');
      container.replaceChildren();
      return;
    }
    container.replaceChildren(...nodes);
    container.classList.remove('origin-empty');
  }

  function setStatus(text, playbackState) {
    const label = formatStatusLabel(text);
    const sig = label + '|' + (playbackState || '');
    if (sig === lastStatusSig) return;
    lastStatusSig = sig;
    byId('statusText').textContent = label;
    const dot = byId('statusDot');
    if (playbackState === 'playing' || text === 'Listening') dot.style.background = '#4ade80';
    else if (playbackState === 'identifying') dot.style.background = '#38bdf8';
    else dot.style.background = '#f59e0b';
  }

  function coverUrl(value) {
    if (confirmedConfig.offline_mode) return '';
    try {
      const url = new URL(value);
      if (url.protocol === 'https:' && !url.port && !url.username && !url.password && (
        url.hostname.endsWith('.mzstatic.com') ||
        url.hostname.endsWith('.dzcdn.net') ||
        url.hostname === 'images.shazam.com' ||
        url.hostname === 'coverartarchive.org'
      )) return url.href;
    } catch {}
    return '';
  }

  let copyFallbackTimer = null;
  async function copyTextWithFeedback(text, button, defaultLabel = 'Копировать') {
    if (!text) return false;
    const resetLater = (label, ms = 1200) => {
      if (!button) return;
      clearTimeout(button._copyTimer);
      button.textContent = label;
      button._copyTimer = setTimeout(() => { button.textContent = defaultLabel; }, ms);
    };
    try {
      if (!navigator.clipboard || typeof navigator.clipboard.writeText !== 'function') {
        throw new Error('Clipboard API unavailable');
      }
      await navigator.clipboard.writeText(text);
      const bar = byId('copyFallbackBar');
      if (bar) bar.hidden = true;
      resetLater('Скопировано!', 1200);
      return true;
    } catch {
      const bar = byId('copyFallbackBar');
      const inp = byId('copyFallbackInput');
      if (bar && inp) {
        inp.value = text;
        bar.hidden = false;
        inp.focus();
        inp.select();
        clearTimeout(copyFallbackTimer);
        copyFallbackTimer = setTimeout(() => {
          if (document.activeElement !== inp) bar.hidden = true;
        }, 9000);
      }
      resetLater('Выделено (Ctrl+C)', 2200);
      return false;
    }
  }
  window.copyTextWithFeedback = copyTextWithFeedback;
  byId('copyFallbackClose')?.addEventListener('click', () => { byId('copyFallbackBar').hidden = true; });

  function element(tag, className, content = '') {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (content !== '') node.textContent = content;
    return node;
  }

  let shazamPauseShown = false;

  function renderEngines(engines, models) {
    if (!engines || typeof engines !== 'object') return;
    const sig = JSON.stringify([engines, models]);
    if (sig === lastEnginesSig) return;
    lastEnginesSig = sig;

    const summaryParts = [];
    let hasWarn = false;
    if (models) {
      const aiName = models.active_backend || models.backend || 'Acoustic DSP';
      summaryParts.push(aiName.replace('YAMNet ONNX + DSP', 'YAMNet + DSP'));
    }
    if (engines.shazam) {
      const sh = engines.shazam;
      // Only a long pause brings up the header warning, and it then stays until the pause ends.
      shazamPauseShown = sh.state === 'cooldown' && (shazamPauseShown || sh.retry_in > 15);
      if (sh.state === 'cooldown') {
        hasWarn = shazamPauseShown;
        summaryParts.push('Shazam на паузе');
      } else {
        const tok = typeof sh.tokens === 'number' ? (' ' + sh.tokens + '/6') : '';
        summaryParts.push('Shazam' + tok);
      }
    }
    if (engines.local) {
      const total = (engines.local.library || 0) + (engines.local.cached || 0);
      summaryParts.push('Кэш ' + total);
    }
    if (engines.rescue && engines.rescue.active) {
      summaryParts.push('Rescue: ' + engines.rescue.active);
    }
    byId('healthSummary').textContent = summaryParts.join(' · ') || 'Движки готовы';
    byId('healthDot').classList.toggle('warn', hasWarn);
    const healthBar = byId('healthToggleBtn');
    if (healthBar) healthBar.hidden = !(hasWarn || userOpenedHealth);

    const strip = byId('enginesStrip');
    const pills = [];
    const addPill = (label, state, detail) => {
      const pill = element('div', 'engine-pill ' + (state || ''));
      pill.append(element('span', 'dot'), document.createTextNode(detail ? label + ': ' + detail : label));
      pills.push(pill);
    };
    if (models) {
      addPill('Scene AI', models.yamnet_ready ? 'active' : 'ready', models.active_backend || models.backend || 'Acoustic DSP');
    }
    if (engines.local) {
      addPill('Local Cache', 'ready', ((engines.local.library || 0) + (engines.local.cached || 0)) + ' tracks');
    }
    if (engines.smtc) addPill('Media', engines.smtc.state, engines.smtc.detail || engines.smtc.state);
    if (engines.shazam) {
      const sh = engines.shazam;
      const tok = typeof sh.tokens === 'number' ? (' · ' + sh.tokens + ' slots') : '';
      addPill('Shazam', sh.state, sh.state === 'cooldown' ? ('cooldown ' + sh.retry_in + 's') : (sh.state + tok));
    }
    if (engines.rescue && engines.rescue.mode !== 'off') {
      addPill('Auto Rescue', engines.rescue.active ? 'active' : 'ready', engines.rescue.active ? ('active: ' + engines.rescue.active) : engines.rescue.mode);
    }
    for (const [key, label] of [['audd','AudD'], ['acrcloud','ACRCloud'], ['acoustid','AcoustID'], ['audiotag','AudioTag'], ['lyrics','Lyrics']]) {
      const info = engines[key];
      if (info && info.state !== 'unconfigured') {
        addPill(label, info.state, info.state === 'cooldown' ? (info.retry_in + 's') : info.state);
      }
    }
    strip.replaceChildren(...pills);
  }

  function populateDiagnosticsDrawer(drawer, item) {
    const d = item.diagnostics || {};
    const metrics = [
      ['Уверенность классификации', d.confidence_pct ?? Math.round((item.confidence || 0) * 100), 'green'],
      ['Относительная громкость', d.relative_loudness_pct ?? 25, 'blue'],
      ['Значимость в сцене', d.scene_salience_pct ?? 20, 'blue'],
      ['Стабильность обнаружения', d.stability_pct ?? 75, 'green'],
    ];
    const frag = document.createDocumentFragment();
    for (const [label, pct, color] of metrics) {
      const wrap = element('div', 'diag-metric');
      const head = element('div', 'diag-metric-head');
      head.append(element('span', '', label), element('span', '', Math.max(0, Math.min(100, pct)) + '%'));
      const track = element('div', 'diag-bar-track');
      const fill = element('div', 'diag-bar-fill ' + color);
      fill.style.width = Math.max(4, Math.min(100, pct)) + '%';
      track.append(fill);
      wrap.append(head, track);
      frag.append(wrap);
    }
    const meta = element('div', 'diag-meta-list');
    const rows = [
      ['Движок', d.engine || 'Acoustic DSP'],
      ['Характер', d.character || 'Непрерывный'],
      ['Источник', d.origin_source || 'Системный поток'],
      ['Связь с музыкой', d.music_relation || 'Не установлена'],
    ];
    if (Array.isArray(d.raw_labels) && d.raw_labels.length) {
      rows.push(['Классы модели', d.raw_labels.slice(0, 4).join(', ')]);
    }
    for (const [k, v] of rows) {
      const r = element('div', 'diag-meta-row');
      r.append(element('span', 'diag-meta-k', k), element('span', 'diag-meta-v', v));
      meta.append(r);
    }
    frag.append(meta);
    drawer.replaceChildren(frag);
  }

  function renderSoundList(container, items, isAccompanying) {
    // Preserve existing DOM nodes by cardId so keyboard focus on disclosure or mute buttons never resets on updates.
    const existingById = new Map();
    for (const child of Array.from(container.children)) {
      if (child.dataset?.cardId) existingById.set(child.dataset.cardId, child);
    }
    const seen = new Set();
    const desired = [];
    for (const item of items) {
      const cardId = (isAccompanying ? 'acc:' : 'ind:') + (item.id || item.label);
      seen.add(cardId);
      const isOpen = expandedSoundIds.has(cardId);
      let card = existingById.get(cardId);
      if (!card) {
        card = element('div', isOpen ? 'sound-card expanded' : 'sound-card');
        card.dataset.cardId = cardId;
        const drawerId = 'diag-' + cardId.replace(/[^a-zA-Z0-9_-]/g, '_');

        const header = element('div', 'sound-header');
        const toggleBtn = element('button', 'sound-toggle');
        toggleBtn.type = 'button';
        toggleBtn.setAttribute('aria-expanded', isOpen ? 'true' : 'false');
        toggleBtn.setAttribute('aria-controls', drawerId);

        const iconWrap = element('div', 'sound-icon');
        iconWrap.setAttribute('aria-hidden', 'true');
        iconWrap.append(makeSvgIcon(item.icon || 'spark'));

        const info = element('div', 'sound-info');
        const nameRow = element('div', 'sound-name-row');
        const nameEl = element('span', 'sound-name', item.label || '');
        const confEl = element('span', 'sound-conf', '');
        nameRow.append(nameEl, confEl);
        const subEl = element('div', 'sound-sub', '');
        info.append(nameRow, subEl);

        const right = element('div', 'sound-right');
        const track = element('div', 'strength-track');
        const fill = element('div', 'strength-fill');
        track.append(fill);
        const chev = element('span', 'chevron', '▾');
        chev.setAttribute('aria-hidden', 'true');
        right.append(track, chev);

        toggleBtn.append(iconWrap, info, right);
        toggleBtn.addEventListener('click', () => {
          if (expandedSoundIds.has(cardId)) expandedSoundIds.delete(cardId);
          else expandedSoundIds.add(cardId);
          const nowOpen = expandedSoundIds.has(cardId);
          card.classList.toggle('expanded', nowOpen);
          toggleBtn.setAttribute('aria-expanded', nowOpen ? 'true' : 'false');
        });
        header.append(toggleBtn);

        let muteBtn = null;
        let menuBox = null;
        let visMutedTag = null;
        if (isAccompanying && item.id) {
          visMutedTag = element('span', 'layer-visual-muted-tag', 'без реакции в сфере');
          visMutedTag.hidden = !item.visual_muted;
          nameRow.append(visMutedTag);
          muteBtn = element('button', 'mute-mini', '⋮');
          muteBtn.type = 'button';
          muteBtn.title = 'Настройки видимости и реакции слоя в сфере';
          muteBtn.setAttribute('aria-label', 'Настройки слоя «' + (item.label || item.id) + '»');
          muteBtn.addEventListener('click', (ev) => {
            ev.stopPropagation();
            openLayerMenuId = (openLayerMenuId === item.id) ? '' : item.id;
            if (lastStateData) { lastSceneSig = ''; renderScene(lastStateData); }
          });
          header.append(muteBtn);
          menuBox = element('div', 'layer-action-menu');
          menuBox.hidden = openLayerMenuId !== item.id;
          const bSess = element('button', 'mini-btn', 'Скрыть в списке (сеанс)');
          bSess.type = 'button';
          bSess.addEventListener('click', (ev) => {
            ev.stopPropagation();
            openLayerMenuId = '';
            sendCorrection({ action: 'mute_group', group_id: item.id, muted: true, scope: 'list', duration: 'session' });
          });
          const bAlways = element('button', 'mini-btn', 'Скрыть в списке (всегда)');
          bAlways.type = 'button';
          bAlways.addEventListener('click', (ev) => {
            ev.stopPropagation();
            openLayerMenuId = '';
            sendCorrection({ action: 'mute_group', group_id: item.id, muted: true, scope: 'list', duration: 'always' });
          });
          const bVis = element('button', 'mini-btn', item.visual_muted ? 'Включить реакцию в сфере' : 'Отключить реакцию в сфере');
          bVis.type = 'button';
          bVis.addEventListener('click', (ev) => {
            ev.stopPropagation();
            openLayerMenuId = '';
            sendCorrection({ action: 'mute_group', group_id: item.id, muted: !card._item.visual_muted, scope: 'visual', duration: 'always' });
          });
          menuBox.append(bSess, bAlways, bVis);
        }

        const drawer = element('div', 'diag-drawer');
        drawer.id = drawerId;
        card.append(header);
        if (menuBox) card.append(menuBox);
        card.append(drawer);
        card._refs = { toggleBtn, nameEl, confEl, subEl, fill, drawer, muteBtn, menuBox, visMutedTag };
      }

      card._item = item;
      const r = card._refs;
      if (r.visMutedTag) r.visMutedTag.hidden = !item.visual_muted;
      if (r.menuBox) {
        r.menuBox.hidden = openLayerMenuId !== item.id;
        const visBtn = r.menuBox.children[2];
        if (visBtn) visBtn.textContent = item.visual_muted ? 'Включить реакцию в сфере' : 'Отключить реакцию в сфере';
      }
      card.classList.toggle('expanded', isOpen);
      r.toggleBtn.setAttribute('aria-expanded', isOpen ? 'true' : 'false');
      if (r.nameEl.textContent !== (item.label || '')) r.nameEl.textContent = item.label || '';
      const confText = (prefs.show_confidence && typeof item.confidence === 'number')
        ? (Math.round(item.confidence * 100) + '%') : '';
      if (r.confEl.textContent !== confText) r.confEl.textContent = confText;
      r.confEl.style.display = confText ? 'inline' : 'none';
      const subText = isAccompanying ? (item.subtitle || '') : (item.source || '');
      if (r.subEl.textContent !== subText) r.subEl.textContent = subText;
      const barCls = 'strength-fill ' + (item.category === 'nature' ? 'nature' : (item.role === 'comm' || item.role === 'speech' ? 'speech' : 'ambient'));
      if (r.fill.className !== barCls) r.fill.className = barCls;
      const widthVal = Math.max(12, Math.min(100, Math.round((item.strength || 0.4) * 100))) + '%';
      if (r.fill.style.width !== widthVal) r.fill.style.width = widthVal;
      const diagSig = JSON.stringify(item.diagnostics || {});
      if (card.dataset.diagSig !== diagSig) {
        card.dataset.diagSig = diagSig;
        populateDiagnosticsDrawer(r.drawer, item);
      }
      desired.push(card);
    }

    for (const child of Array.from(container.children)) {
      if (!seen.has(child.dataset?.cardId)) child.remove();
    }
    desired.forEach((node, idx) => {
      if (container.children[idx] !== node) {
        container.insertBefore(node, container.children[idx] || null);
      }
    });
  }

  // Local-only mode with an empty catalog can never name a track: the main screen has to say so.
  function needsCatalogHint(data) {
    const indexed = data?.library_status?.indexed ?? data?.engines?.local?.library;
    // A title on screen (Windows names tracks without any catalog) would contradict the hint.
    if (indexed === undefined || data.library_status?.indexing || data.current) return false;
    const localOnly = data.offline_mode === true || data.setup_completed === false;
    return localOnly && Number(indexed) === 0;
  }

  // What to say while no track is confirmed. `search_state` and `hint` may be absent.
  function searchView(data) {
    const state = ['searching', 'not_found', 'network'].includes(data?.search_state) ? data.search_state : '';
    const view = { state, hint: '', title: '', desc: '', pill: '' };
    if (data?.current) return view;
    const title = String(data?.hint?.title || '').trim();
    if (title) {
      const clean = (part) => String(part || '').trim();
      const name = [clean(data.hint.artist), title].filter(Boolean).join(' — ');
      view.hint = [name, clean(data.hint.source)].filter(Boolean).join(' · ');
    }
    if (data?.scene?.dominant?.type === 'speech') return view;
    if (state === 'not_found') {
      view.title = tr('search.not_found.title', null, 'Трек не найден');
      view.desc = data.offline_mode ? tr('search.not_found.desc_local') : tr('search.not_found.desc');
      view.pill = tr('search.pill_not_found', null, 'Не найдено');
    } else if (state === 'network') {
      view.title = tr('search.network.title', null, 'Нет связи с Shazam');
      view.desc = tr('search.network.desc');
      view.pill = tr('search.pill_network', null, 'Нет связи');
    }
    return view;
  }

  function renderTrackHint(boxId, nameId, text) {
    byId(boxId).hidden = !text;
    byId(nameId).textContent = text;
  }

  function renderEmptyCatalogHint(data) {
    byId('emptyCatalogHint').hidden = !needsCatalogHint(data);
    const forced = Boolean(data?.offline_forced_by_env);
    byId('emptyEnableOnlineBtn').hidden = forced;
    byId('emptyCatalogConsent').hidden = forced;
  }

  function renderOrbTexts(song, dom, playbackState, notice, effOrigin, accItems, extMods, view, doubted) {
    const isPlaying = playbackState === 'playing' || Boolean(song);
    const isIdentifying = !song && playbackState === 'identifying';
    const titleEl = byId('orbTitle');
    titleEl.classList.remove('muted');
    titleEl.toggleAttribute?.('data-no-translate', Boolean(song));
    byId('orbArtist').toggleAttribute?.('data-no-translate', Boolean(song));

    syncOrbStyle(viz?.selectedStyle);
    byId('orbStyleDot').style.background = (isIdentifying || doubted) ? '#38bdf8' : (isPlaying ? '#4ade80' : '#6c6c78');
    titleEl.classList.toggle('doubted', doubted);
    byId('orbArtist').classList.toggle('doubted', doubted);

    if (song) {
      titleEl.textContent = song.title;
      byId('orbArtist').textContent = song.artist + (song.album ? (' · ' + song.album) : '');
    } else if (dom && dom.type === 'speech') {
      titleEl.textContent = dom.title;
      byId('orbArtist').textContent = dom.artist || '';
    } else if (view.title) {
      titleEl.textContent = view.title;
      byId('orbArtist').textContent = view.desc;
    } else if (isIdentifying) {
      titleEl.textContent = tr('scene.analyzing_title', null, 'Анализ звуковой сцены…');
      byId('orbArtist').textContent = tr('scene.analyzing_desc', null, 'Распознавание композиции, эффектов и фоновых слоёв');
    } else {
      titleEl.textContent = tr('orb.waiting_title', null, 'Запустите музыку или видео');
      titleEl.classList.add('muted');
      byId('orbArtist').textContent = '';
    }
    byId('orbOrigin').textContent = (isPlaying || isIdentifying)
      ? formatOriginText(effOrigin, prefs.origin_detail === 'off' ? 'off' : 'domain')
      : '';

    const pills = [];
    if (doubted) pills.push(element('span', 'orb-pill checking', tr('scene.pill_checking', null, 'Проверяем…')));
    if (isPlaying || isIdentifying) {
      const genre = song?.genre || dom?.genre || '';
      if (genre) pills.push(element('span', 'orb-pill genre', genre));
      for (const m of extMods.slice(0, 3)) pills.push(element('span', 'orb-pill speed', m.label || ''));
      for (const a of accItems.slice(0, 3)) pills.push(element('span', 'orb-pill layer', a.label || ''));
    }
    byId('orbPills').replaceChildren(...pills);
    byId('orbNotice').textContent = notice || '';
    renderTrackHint('orbHint', 'orbHintName', view.hint);
    byId('orbCopyBtn').style.display = song ? 'inline-block' : 'none';
  }

  function renderScene(data) {
    viz?.setTrack(data.current);
    const song = data.current || null;
    const scene = data.scene || null;
    const playbackState = data.playback_state || 'waiting';
    const view = searchView(data);
    // A confirmed track stays on screen when the network drops; only say it is not being re-checked.
    const notice = [data.notice, song && view.state === 'network' ? tr('search.network.pinned') : '']
      .filter(Boolean).join(' · ');
    const liveOrigin = data.origin || null;

    // The title is being checked again: it must not pass for what is surely playing.
    const doubted = Boolean(song && data.title_in_doubt);

    const sig = JSON.stringify([song, scene, playbackState, notice, liveOrigin, prefs, Array.from(expandedSoundIds),
      view.state, view.hint, Boolean(data.offline_mode), doubted]);
    if (sig === lastSceneSig) return;
    lastSceneSig = sig;

    currentSong = song;
    visualControls?.updateCurrentTrack(song);
    const dom = scene?.dominant || null;
    const isPlaying = playbackState === 'playing' || Boolean(song);
    const isIdentifying = !song && (playbackState === 'identifying' || view.state === 'searching');
    const isWaiting = !isPlaying && !isIdentifying;
    const effOrigin = dom?.origin || song?.origin || liveOrigin || null;
    const accRaw = Array.isArray(scene?.accompanying) ? scene.accompanying : [];
    const accItems = prefs.scene_detail === 'minimal' ? [] : (prefs.scene_detail === 'smart' ? accRaw.slice(0, 4) : accRaw);
    const extMods = Array.isArray(dom?.external_modifications) ? dom.external_modifications : [];
    const trackChars = Array.isArray(dom?.track_characteristics) ? dom.track_characteristics : [];

    renderOrbTexts(song, dom, playbackState, notice, effOrigin, accItems, extMods, view, doubted);
    renderTrackHint('songHint', 'songHintName', view.hint);

    const card = byId('nowPlaying');
    card.classList.toggle('has-song', Boolean(song));
    card.classList.toggle('identifying', isIdentifying && !view.title);
    card.classList.toggle('is-waiting', isWaiting);
    card.classList.toggle('is-doubted', doubted);

    const pill = byId('livePill');
    pill.classList.remove('live', 'identifying', 'warn');
    if (view.pill) { pill.hidden = false; pill.textContent = view.pill; pill.classList.add('warn'); }
    else if (doubted) { pill.hidden = false; pill.textContent = tr('scene.pill_checking', null, 'Проверяем…'); pill.classList.add('identifying'); }
    else if (isPlaying) { pill.hidden = false; pill.textContent = tr('scene.pill_live', null, 'В эфире'); pill.classList.add('live'); }
    else if (isIdentifying) { pill.hidden = false; pill.textContent = tr('scene.pill_analyzing', null, 'Анализ'); pill.classList.add('identifying'); }
    else { pill.hidden = true; }

    const titleEl = byId('songTitle');
    const artistEl = byId('songArtist');
    const metaEl = byId('songMeta');
    const confEl = byId('confBadge');
    titleEl.classList.remove('muted', 'identifying-text');
    titleEl.toggleAttribute?.('data-no-translate', Boolean(song));
    artistEl.toggleAttribute?.('data-no-translate', Boolean(song));

    if (song) {
      titleEl.textContent = song.title;
      artistEl.textContent = song.artist;
      const metaParts = [];
      if (song.album) metaParts.push(song.album);
      if (song.genre) metaParts.push(song.genre);
      if (prefs.show_engine_tag && song.source) metaParts.push(song.source);
      metaEl.textContent = metaParts.join(' · ');
      const conf = dom?.confidence ?? song.confidence_score;
      if (prefs.show_confidence && typeof conf === 'number') {
        confEl.textContent = Math.round(conf * 100) + '%';
        confEl.style.display = 'inline-block';
      } else {
        confEl.style.display = 'none';
      }
    } else if (dom && dom.type === 'speech') {
      titleEl.textContent = dom.title;
      artistEl.textContent = dom.artist || '';
      metaEl.textContent = prefs.show_engine_tag ? (dom.source || '') : '';
      confEl.style.display = 'none';
    } else if (view.title) {
      titleEl.textContent = view.title;
      artistEl.textContent = view.desc;
      metaEl.textContent = '';
      confEl.style.display = 'none';
    } else if (isIdentifying) {
      titleEl.textContent = tr('scene.analyzing_title', null, 'Анализ звуковой сцены…');
      titleEl.classList.add('identifying-text');
      artistEl.textContent = tr('scene.analyzing_desc', null, 'Распознавание композиции, эффектов и фоновых слоёв');
      metaEl.textContent = '';
      confEl.style.display = 'none';
    } else {
      titleEl.textContent = tr('scene.empty_title', null, 'Запустите звук или выберите другой источник');
      titleEl.classList.add('muted');
      artistEl.textContent = tr('scene.empty_desc', null, 'HearShape автоматически определит трек, модификации и звуковые слои');
      metaEl.textContent = '';
      confEl.style.display = 'none';
    }

    renderOriginNode(byId('originBadge'), (isPlaying || isIdentifying) ? effOrigin : null);

    // 1. Track Sound Characteristics
    const charBlock = byId('charBlock');
    if (prefs.scene_detail !== 'minimal' && trackChars.length > 0 && (isPlaying || isIdentifying)) {
      byId('charChips').replaceChildren(...trackChars.map((c) => {
        const chip = element('span', 'mod-chip ' + (c.kind || 'char'));
        chip.append(document.createTextNode(c.label || ''));
        if (c.detail) chip.append(element('span', 'chip-sub', ' ' + c.detail));
        return chip;
      }));
      charBlock.style.display = 'block';
    } else {
      charBlock.style.display = 'none';
      byId('charChips').replaceChildren();
    }

    // 2. External Modifications (explicit per-effect confirmation badge on every chip)
    const extBlock = byId('extModBlock');
    if (prefs.scene_detail !== 'minimal' && extMods.length > 0 && (isPlaying || isIdentifying)) {
      const hasConfirmed = extMods.some((m) => Boolean(m.confirmed));
      const hasUnconfirmed = extMods.some((m) => !m.confirmed);
      if (hasConfirmed && !hasUnconfirmed) {
        byId('extModTitle').textContent = 'Подтверждённые модификации';
        byId('extModNote').textContent = '';
      } else if (hasConfirmed && hasUnconfirmed) {
        byId('extModTitle').textContent = 'Обнаруженные модификации';
        byId('extModNote').textContent = '· статус указан у каждого эффекта';
      } else {
        byId('extModTitle').textContent = 'Предполагаемые модификации';
        byId('extModNote').textContent = '· требуется сравнение с оригиналом';
      }
      byId('modChips').replaceChildren(...extMods.map((m) => {
        const chip = element('span', 'mod-chip ' + (m.kind || ''));
        chip.append(document.createTextNode(m.label || ''));
        if ((prefs.scene_detail === 'detailed' || prefs.scene_detail === 'expert' || m.confirmed) && m.detail) {
          chip.append(element('span', 'chip-sub', ' ' + m.detail));
        }
        chip.append(element(
          'span',
          'chip-badge ' + (m.confirmed ? 'confirmed' : 'unconfirmed'),
          m.confirmed ? 'Подтверждено' : 'Нужно сравнение',
        ));
        return chip;
      }));
      extBlock.style.display = 'block';
    } else {
      extBlock.style.display = 'none';
      byId('modChips').replaceChildren();
    }

    const cover = coverUrl(song?.cover);
    const coverBox = byId('coverArt');
    const glowImg = byId('sceneGlowImg');
    if (cover) {
      if (byId('coverImg').src !== cover) byId('coverImg').src = cover;
      coverBox.classList.add('has-img');
      if (glowImg.src !== cover) glowImg.src = cover;
      glowImg.classList.add('visible');
    } else {
      byId('coverImg').removeAttribute('src');
      coverBox.classList.remove('has-img');
      glowImg.classList.remove('visible');
      glowImg.removeAttribute('src');
    }

    const actions = byId('songActions');
    actions.classList.toggle('visible', Boolean(song));
    if (song) {
      const q = encodeURIComponent(song.artist + ' ' + song.title);
      byId('ytLink').href = 'https://www.youtube.com/results?search_query=' + q;
      byId('spLink').href = 'https://open.spotify.com/search/' + q;
    }

    // 3. Accompanying Sound Layers + Individual Restore Strip for Hidden / Visual-Muted Layers
    const accGroup = byId('accompanyingGroup');
    if ((isPlaying || isIdentifying) && accItems.length > 0) {
      renderSoundList(byId('accompanyingList'), accItems, true);
      accGroup.style.display = 'block';
    } else {
      accGroup.style.display = 'none';
      byId('accompanyingList').replaceChildren();
    }
    const supBar = byId('suppressedLayersBar');
    if (supBar) {
      const suppressed = Array.isArray(scene?.memory?.layers) ? scene.memory.layers : [];
      if (suppressed.length) {
        supBar.hidden = false;
        const chips = suppressed.map((sl) => {
          const parts = [];
          if (sl.list_hidden) parts.push(sl.list_hidden === 'session' ? 'скрыт в списке (сеанс)' : 'скрыт в списке');
          if (sl.visual_muted) parts.push('без реакции в сфере');
          const chip = element('span', 'suppressed-chip');
          chip.append(document.createTextNode(`${sl.label}: ${parts.join(', ')}`));
          const rb = element('button', 'suppressed-restore', 'Вернуть');
          rb.type = 'button';
          rb.addEventListener('click', () => sendCorrection({ action: 'restore_group', group_id: sl.id, scope: 'both' }));
          chip.append(rb);
          return chip;
        });
        supBar.replaceChildren(element('span', '', 'Отключённые слои:'), ...chips);
      } else {
        supBar.hidden = true;
        supBar.replaceChildren();
      }
    }

    // 4. Independent Sources
    const indGroup = byId('independentGroup');
    const indRaw = Array.isArray(scene?.independent) ? scene.independent : [];
    const indItems = prefs.scene_detail === 'minimal' ? [] : indRaw;
    if ((isPlaying || isIdentifying) && indItems.length > 0) {
      renderSoundList(byId('independentList'), indItems, false);
      indGroup.style.display = 'block';
    } else {
      indGroup.style.display = 'none';
      byId('independentList').replaceChildren();
    }

    // 5. Expert Telemetry
    const expertGroup = byId('expertGroup');
    const tech = scene?.technical || null;
    if (prefs.scene_detail === 'expert' && tech && (isPlaying || isIdentifying)) {
      expertGroup.classList.add('visible');
      const bars = Array.isArray(tech.spectrum_bars) ? tech.spectrum_bars : [];
      byId('specBars').replaceChildren(...bars.map((v) => {
        const b = element('div', 'spec-bar');
        b.style.height = Math.max(8, Math.round(v * 100)) + '%';
        return b;
      }));
      const pills = [
        'AI: ' + (tech.backend || 'DSP'),
        'Latency: ' + (tech.classify_ms || 0) + ' ms',
        tech.bpm ? ('BPM: ~' + tech.bpm) : null,
        'Speed: ' + (tech.speed_ratio || 1) + '×',
        tech.pitch_semitones ? ('Pitch: ' + (tech.pitch_semitones > 0 ? '+' : '') + tech.pitch_semitones + ' st') : null,
        'Reverb: ' + (tech.reverb_level || 'dry') + ' (' + (tech.reverb_score || 0) + ')',
        'Stereo: ' + (tech.stereo_width || 0),
        'Centroid: ' + Math.round(tech.centroid_hz || 0) + ' Hz',
        'Rolloff (85%): ' + Math.round(tech.rolloff_hz || 0) + ' Hz',
      ].filter(Boolean).map((txt) => element('span', 'tech-pill', txt));
      byId('techGrid').replaceChildren(...pills);
    } else {
      expertGroup.classList.remove('visible');
    }

    const muted = scene?.memory?.muted_groups || [];
    byId('mutedGroupsHint').textContent = muted.length ? ('Скрытые звуки: ' + muted.join(', ')) : 'Скрытые звуки: нет';
    byId('noticeText').textContent = notice;
  }

  function buildHistoryDetailNode(song) {
    const box = element('div', 'history-detail');
    const det = song.details || {};
    const orig = det.origin || song.origin || null;
    const genre = song.genre || det.genre || '';

    // 1. Clean 3-column Summary Stat Grid
    const stats = element('div', 'hd-stats');

    // Tile 1: Confidence with progress bar
    const confPct = typeof det.confidence === 'number' ? Math.round(det.confidence * 100) : null;
    const statConf = element('div', 'hd-stat');
    statConf.append(element('div', 'hd-stat-label', 'Уверенность'));
    statConf.append(element('div', 'hd-stat-value', confPct !== null ? (confPct + '%') : '—'));
    if (confPct !== null) {
      const bar = element('div', 'hd-conf-bar');
      const fill = element('div', 'hd-conf-fill');
      fill.style.width = Math.max(8, Math.min(100, confPct)) + '%';
      bar.append(fill);
      statConf.append(bar);
    }
    stats.append(statConf);

    // Tile 2: Engine / Rescue source
    const statEng = element('div', 'hd-stat');
    statEng.append(element('div', 'hd-stat-label', 'Движок'));
    const engVal = element('div', 'hd-stat-value', song.source || '—');
    engVal.title = song.source || '';
    statEng.append(engVal);
    if (genre) statEng.append(element('div', 'hd-stat-sub', 'Жанр: ' + genre));
    stats.append(statEng);

    // Tile 3: Origin (with clickable link) or Album fallback
    const statOrig = element('div', 'hd-stat');
    if (orig && prefs.origin_detail !== 'off') {
      statOrig.append(element('div', 'hd-stat-label', 'Источник'));
      const valNode = element('div', 'hd-stat-value');
      const href = safeHttpUrl(orig.url);
      if (href && prefs.origin_detail === 'full') {
        const a = document.createElement('a');
        a.href = href; a.target = '_blank'; a.rel = 'noopener noreferrer';
        a.textContent = orig.domain || orig.app || href;
        a.title = href;
        valNode.append(a);
      } else {
        const txt = formatOriginText(orig, prefs.origin_detail === 'full' ? 'domain' : prefs.origin_detail) || orig.app || '—';
        valNode.textContent = txt;
        valNode.title = txt;
      }
      statOrig.append(valNode);
      if (orig.window_title && orig.window_title !== orig.app && prefs.origin_detail === 'full') {
        const sub = element('div', 'hd-stat-sub', orig.window_title);
        sub.title = orig.window_title;
        statOrig.append(sub);
      }
    } else {
      statOrig.append(element('div', 'hd-stat-label', 'Альбом'));
      const alb = element('div', 'hd-stat-value', song.album || '—');
      alb.title = song.album || '';
      statOrig.append(alb);
    }
    stats.append(statOrig);
    box.append(stats);

    // 2. Categorized Tag Chips (Characteristics, External Modifications, Sound Layers)
    const tagsWrap = element('div', 'hd-tags-wrap');
    const addTagGroup = (label, chipNodes) => {
      if (!chipNodes.length) return;
      const grp = element('div', 'hd-tag-group');
      grp.append(element('span', 'hd-tag-label', label));
      const chips = element('div', 'hd-tag-chips');
      chips.append(...chipNodes);
      grp.append(chips);
      tagsWrap.append(grp);
    };

    const charChips = (det.track_characteristics || []).map((c) => {
      const ch = element('span', 'mod-chip ' + (c.kind || 'char'));
      ch.append(document.createTextNode(c.label || ''));
      if (c.detail) ch.append(element('span', 'chip-sub', ' ' + c.detail));
      return ch;
    });
    addTagGroup('Характеристики', charChips);

    const extChips = (det.external_modifications || []).map((m) => {
      const ch = element('span', 'mod-chip ' + (m.kind || 'speed'));
      ch.append(document.createTextNode(m.label || ''));
      if (m.detail) ch.append(element('span', 'chip-sub', ' ' + m.detail));
      ch.append(element(
        'span',
        'chip-badge ' + (m.confirmed ? 'confirmed' : 'unconfirmed'),
        m.confirmed ? 'Подтверждено' : 'Нужно сравнение',
      ));
      return ch;
    });
    addTagGroup('Модификации', extChips);

    const layerChips = [];
    for (const a of (det.accompanying || [])) {
      const ch = element('span', 'mod-chip layer');
      ch.append(document.createTextNode(a.label || ''));
      if (a.subtitle) ch.append(element('span', 'chip-sub', ' · ' + a.subtitle));
      layerChips.push(ch);
    }
    for (const i of (det.independent || [])) {
      const ch = element('span', 'mod-chip layer');
      ch.append(document.createTextNode(i.label || ''));
      if (i.source) ch.append(element('span', 'chip-sub', ' · ' + i.source));
      layerChips.push(ch);
    }
    addTagGroup('Звуковые слои', layerChips);

    if (tagsWrap.childElementCount > 0) box.append(tagsWrap);

    // 3. Clean Flex Micro-Metric Pills (zero awkward right-aligned wrapping!)
    const t = det.technical || {};
    const metricPairs = [
      t.bpm ? ['BPM', '~' + t.bpm] : null,
      t.speed_ratio && t.speed_ratio !== 1 ? ['Speed', t.speed_ratio + '×'] : null,
      t.reverb_level && t.reverb_level !== 'dry' ? ['Reverb', t.reverb_level] : null,
      t.centroid_hz ? ['Centroid', Math.round(t.centroid_hz) + ' Hz'] : null,
      t.rolloff_hz ? ['Rolloff', Math.round(t.rolloff_hz) + ' Hz'] : null,
      t.backend ? ['AI', t.backend.replace('YAMNet ONNX + DSP', 'YAMNet + DSP')] : null,
    ].filter(Boolean);

    if (metricPairs.length) {
      const mRow = element('div', 'hd-metrics');
      for (const [mk, mv] of metricPairs) {
        const pill = element('span', 'hd-metric-pill');
        pill.append(document.createTextNode(mk + ' '), element('strong', '', mv));
        mRow.append(pill);
      }
      box.append(mRow);
    }

    // 4. Footer Actions + Compact Album Caption
    const foot = element('div', 'hd-footer');
    const acts = element('div', 'hd-actions');
    const cp = element('button', 'action-link', 'Копировать');
    cp.type = 'button';
    cp.addEventListener('click', (e) => {
      e.stopPropagation();
      copyTextWithFeedback(song.artist + ' - ' + song.title, cp, 'Копировать');
    });
    const q = encodeURIComponent(song.artist + ' ' + song.title);
    const yt = element('a', 'action-link', 'YouTube');
    yt.href = 'https://www.youtube.com/results?search_query=' + q; yt.target = '_blank'; yt.rel = 'noopener noreferrer';
    const sp = element('a', 'action-link', 'Spotify');
    sp.href = 'https://open.spotify.com/search/' + q; sp.target = '_blank'; sp.rel = 'noopener noreferrer';
    acts.append(cp, yt, sp);
    foot.append(acts);

    const footParts = [song.album, genre].filter(Boolean);
    if (footParts.length) foot.append(element('span', 'hd-meta-foot', footParts.join(' · ')));
    box.append(foot);

    return box;
  }

  function updateHistory(history) {
    const query = historySearchQuery.trim().toLowerCase();
    const hasArchive = Boolean(lastStateData?.has_saved_archive);
    const unsaved = Boolean(lastStateData?.history_unsaved);
    const sig = JSON.stringify([history, prefs, Array.from(expandedHistoryKeys), query, hasArchive, unsaved, Boolean(confirmedConfig.persist_history)]);
    if (sig === lastHistorySig) return;
    lastHistorySig = sig;

    const hasAny = history.length > 0;
    byId('clearHistoryBtn').hidden = !hasAny;
    const archMenu = byId('archiveDangerMenu');
    if (archMenu) {
      archMenu.hidden = !hasArchive;
      if (!hasArchive) {
        archMenu.open = false;
        const cbox = byId('archiveConfirmBox');
        if (cbox) cbox.hidden = true;
      }
    }
    const delArchBtn = byId('deleteArchiveBtn');
    if (delArchBtn) delArchBtn.hidden = !hasArchive;
    byId('copyHistoryBtn').hidden = !hasAny;
    byId('exportHistoryCsvBtn').hidden = !hasAny;
    byId('historySessionNote').hidden = !(hasAny || hasArchive || unsaved);
    byId('historySessionNote').textContent = unsaved
      ? tr('history.archive_unread', null, 'Архив не читается, новые треки пока не сохраняются')
      : confirmedConfig.persist_history
        ? tr('history.local_archive', null, 'Локальный архив')
        : tr('history.session_note', null, 'Текущий сеанс');
    byId('historySessionNote').classList.toggle('is-warning', unsaved);
    byId('historySearchRow').hidden = !hasAny;

    const list = byId('historyList');
    if (!hasAny) {
      seenHistoryKeys.clear();
      expandedHistoryKeys.clear();
      list.replaceChildren(element('div', 'empty-history', tr('history.empty', null, 'Пока нет распознанных композиций')));
      return;
    }

    const filtered = query
      ? history.filter((s) => ((s.title || '') + ' ' + (s.artist || '') + ' ' + (s.album || '')).toLowerCase().includes(query))
      : history;

    if (!filtered.length) {
      list.replaceChildren(element('div', 'empty-history', tr('history.no_results', { q: historySearchQuery.trim() }, 'По запросу «' + historySearchQuery.trim() + '» ничего не найдено')));
      return;
    }

    // Preserve existing DOM nodes by key so keyboard focus NEVER resets when a new song arrives!
    const existingByKey = new Map();
    for (const child of Array.from(list.children)) {
      if (child.dataset?.key) existingByKey.set(child.dataset.key, child);
      else child.remove();
    }

    const activeKeys = new Set();
    const orderedNodes = [];
    for (const song of filtered) {
      const key = [song.time || '', song.title, song.artist].join('\x1f');
      activeKeys.add(key);
      const isFresh = seenHistoryKeys.size > 0 && !seenHistoryKeys.has(key);
      seenHistoryKeys.add(key);
      const isOpen = expandedHistoryKeys.has(key);
      const rowSig = JSON.stringify([song, prefs.origin_detail, prefs.show_engine_tag, prefs.scene_detail, prefs.show_confidence, window.HearShapeI18n?.getLang?.() || '']);

      let item = existingByKey.get(key);
      if (!item) {
        item = element('div', (isFresh ? 'history-item is-new' : 'history-item') + (isOpen ? ' expanded' : ''));
        item.dataset.key = key;
        // Not a <button>: the row holds a checkbox and a button of its own.
        const mainRow = element('div', 'history-main-row');
        mainRow.setAttribute('role', 'button');
        mainRow.tabIndex = 0;
        mainRow.setAttribute('aria-expanded', isOpen ? 'true' : 'false');
        mainRow.addEventListener('keydown', (ev) => {
          if (ev.target !== mainRow || (ev.key !== 'Enter' && ev.key !== ' ')) return;
          ev.preventDefault();
          mainRow.click();
        });
        mainRow.addEventListener('click', () => {
          if (expandedHistoryKeys.has(key)) expandedHistoryKeys.delete(key);
          else expandedHistoryKeys.add(key);
          const nowOpen = expandedHistoryKeys.has(key);
          item.classList.toggle('expanded', nowOpen);
          mainRow.setAttribute('aria-expanded', nowOpen ? 'true' : 'false');
          if (nowOpen && !item._detailBuilt) {
            item.append(buildHistoryDetailNode(item._songRef));
            item._detailBuilt = true;
          }
        });
        const selCheck = document.createElement('input');
        selCheck.type = 'checkbox';
        selCheck.className = 'history-select-check';
        selCheck.setAttribute('aria-label', 'Выбрать трек для подборки');
        selCheck.checked = selectedHistoryKeys.has(key);
        selCheck.addEventListener('click', (ev) => ev.stopPropagation());
        selCheck.addEventListener('change', () => {
          if (selCheck.checked) selectedHistoryKeys.add(key);
          else selectedHistoryKeys.delete(key);
          updateHistoryBulkBar();
        });
        const artwork = element('div', 'history-cover');
        const info = element('div', 'history-info');
        const titleEl = element('div', 'history-title');
        const artistEl = element('div', 'history-artist');
        const origNode = element('div', 'history-origin');
        info.append(titleEl, artistEl, origNode);
        const right = element('div', 'history-right');
        const saveColBtn = element('button', 'history-save-col-btn', '+ В подборку');
        saveColBtn.type = 'button';
        saveColBtn.title = 'Сохранить трек в текущую локальную подборку';
        saveColBtn.addEventListener('click', (ev) => {
          ev.stopPropagation();
          addTrackToActiveCollection(item._songRef);
        });
        const rightMeta = element('div', 'history-right-meta');
        const timeEl = element('div', 'history-time');
        const srcEl = element('div', 'history-source');
        rightMeta.append(timeEl, srcEl);
        right.append(saveColBtn, rightMeta, element('span', 'history-caret', '▾'));
        mainRow.append(selCheck, artwork, info, right);
        const layersRow = element('div', 'history-layers');
        item.append(mainRow, layersRow);
        item._refs = { mainRow, selCheck, artwork, titleEl, artistEl, origNode, timeEl, srcEl, layersRow };
        item._detailBuilt = false;
      }

      item._songRef = song;
      if (item._refs.selCheck) item._refs.selCheck.checked = selectedHistoryKeys.has(key);
      item.classList.toggle('expanded', isOpen);
      item._refs.mainRow.setAttribute('aria-expanded', isOpen ? 'true' : 'false');

      if (item.dataset.rowSig !== rowSig) {
        item.dataset.rowSig = rowSig;
        const { artwork, titleEl, artistEl, origNode, timeEl, srcEl, layersRow } = item._refs;
        const cover = coverUrl(song.cover);
        if (cover) {
          let img = artwork.querySelector('img');
          if (!img) {
            img = document.createElement('img');
            img.alt = '';
            img.addEventListener('error', () => {
              const ic = makeSvgIcon('music');
              ic.style.width = '18px'; ic.style.height = '18px'; ic.style.color = '#6c6c78';
              artwork.replaceChildren(ic);
            });
            artwork.replaceChildren(img);
          }
          if (img.src !== cover) img.src = cover;
        } else if (!artwork.querySelector('svg')) {
          const ic = makeSvgIcon('music');
          ic.style.width = '18px'; ic.style.height = '18px'; ic.style.color = '#6c6c78';
          artwork.replaceChildren(ic);
        }

        titleEl.replaceChildren(document.createTextNode(song.title || ''));
        if (song.lookup_kind === 'file' || song.lookup_kind === 'retroactive') {
          const shortTag = song.lookup_kind === 'file' ? translate('Из файла') : tr('history.from_buffer', null, 'Из буфера');
          titleEl.append(element('span', 'history-badge-tag', shortTag));
        }
        artistEl.textContent = (song.artist || '') + (song.album ? ' · ' + song.album : '');
        const originLine = formatOriginText(song.origin, prefs.origin_detail);
        origNode.textContent = originLine;
        origNode.style.display = originLine ? 'block' : 'none';
        timeEl.textContent = song.time || '';
        srcEl.textContent = prefs.show_engine_tag ? (song.source || '') : '';

        const chips = [];
        if (prefs.scene_detail !== 'minimal') {
          for (const m of (song.modifications || [])) chips.push(m);
          for (const s of (song.scene_sounds || [])) chips.push('+ ' + s);
          for (const l of (song.layers || [])) {
            if (!chips.some((c) => c.toLowerCase().includes(l.title.toLowerCase()))) chips.push('+ ' + l.title);
          }
        }
        if (chips.length) {
          layersRow.replaceChildren(...chips.slice(0, 6).map((c) => element('span', 'history-layer-chip', c)));
          layersRow.style.display = '';
        } else {
          layersRow.replaceChildren();
          layersRow.style.display = 'none';
        }
        if (item._detailBuilt) {
          const oldDetail = item.querySelector('.history-detail');
          if (oldDetail) oldDetail.replaceWith(buildHistoryDetailNode(song));
        }
      }
      if (isOpen && !item._detailBuilt) {
        item.append(buildHistoryDetailNode(song));
        item._detailBuilt = true;
      }
      orderedNodes.push(item);
    }

    for (const [k, el] of existingByKey) {
      if (!activeKeys.has(k)) el.remove();
    }
    orderedNodes.forEach((node, idx) => {
      const atIdx = list.children[idx];
      if (atIdx !== node) list.insertBefore(node, atIdx || null);
    });
    updateHistoryBulkBar();
  }

  // A breath between phrases is not "no signal": only a long quiet stretch is.
  const QUIET_AFTER_MS = 4000;
  let latestSignalRms = 0;
  let latestSignalSilent = true;
  let lastLoudAt = 0;

  function noteSignalFrame(frame, now) {
    latestSignalRms = Number(frame.rms || 0);
    latestSignalSilent = Boolean(frame.silent);
    if (!latestSignalSilent && latestSignalRms >= 0.025) lastLoudAt = now;
  }

  const heardRecently = (now) => lastLoudAt > 0 && now - lastLoudAt < QUIET_AFTER_MS;

  function updateAudioSourceDiagnostics() {
    const fill = byId('audioSignalFill');
    const lbl = byId('audioSignalLabel');
    const hint = byId('audioDiagHint');
    const activeDev = lastStateData?.active_device;
    const paused = Boolean(confirmedConfig.listening_paused);
    const hasSignal = !paused && heardRecently(Date.now());
    const pct = paused ? 0 : Math.max(0, Math.min(100, Math.round(latestSignalRms * 135)));
    if (fill) fill.style.width = pct + '%';
    if (lbl) {
      if (paused) {
        lbl.className = 'audio-signal-label is-warn';
        lbl.textContent = tr('audio.paused_label', null, 'На паузе');
      } else if (activeDev?.fallback) {
        lbl.className = 'audio-signal-label is-warn';
        lbl.textContent = hasSignal
          ? tr('audio.fallback_signal', { pct }, `Резерв · ${pct}%`)
          : tr('audio.fallback_silence', null, 'Резерв · тишина');
      } else if (hasSignal) {
        lbl.className = 'audio-signal-label is-live';
        lbl.textContent = tr('audio.signal_live', { pct }, `Сигнал · ${pct}%`);
      } else {
        lbl.className = 'audio-signal-label';
        lbl.textContent = tr('audio.no_signal_label', null, 'Сигнала нет');
      }
    }
    if (!hint) return;
    // This runs on every audio frame: rebuild only on a real change, or a click on the button gets lost.
    const pending = ['searching', 'network'].includes(lastStateData?.search_state);
    const kind = paused ? 'paused' : activeDev?.fallback ? 'fallback' : currentSong ? 'none' : !hasSignal ? 'silent' : pending ? 'none' : 'nomatch';
    const shown = `${kind}:${window.HearShapeI18n?.getLang() || ''}`;
    if (hint.dataset.shown === shown) return;
    hint.dataset.shown = shown;
    if (paused) {
      hint.hidden = false;
      hint.className = 'audio-diag-hint';
      hint.replaceChildren(element('span', '', tr('audio.hint.paused', null, 'Прослушивание на паузе — нажмите «Продолжить» в шапке для возобновления захвата.')));
      return;
    }
    if (activeDev?.fallback) {
      hint.hidden = false;
      hint.className = 'audio-diag-hint';
      const btn = element('button', 'mini-btn', tr('audio.btn.select_system', null, 'Выбрать системный'));
      btn.type = 'button';
      btn.addEventListener('click', () => {
        byId('deviceSelect').value = 'default';
        updateConfig({ device: 'default' }, { feedbackId: 'deviceFeedback', okText: tr('feedback.applied', null, 'Применено') });
      });
      hint.replaceChildren(element('span', '', tr('audio.hint.fallback', null, 'Выбранное устройство недоступно — используется системный выход.')), btn);
      return;
    }
    if (!hasSignal && !currentSong) {
      hint.hidden = false;
      hint.className = 'audio-diag-hint';
      hint.replaceChildren(element('span', '', tr('audio.hint.no_signal', null, 'Сигнала нет — проверьте, что звук идёт на выбранный выход Windows и не заглушён.')));
      return;
    }
    if (kind === 'nomatch') {
      hint.hidden = false;
      hint.className = 'audio-diag-hint is-info';
      const btn = element('button', 'mini-btn', tr('audio.btn.open_melody', null, 'Открыть «Кавер / Мелодия»'));
      btn.type = 'button';
      btn.addEventListener('click', () => {
        const dr = byId('melodyDrawer');
        if (dr && dr.hidden) byId('melodySearchBtn')?.click();
      });
      hint.replaceChildren(element('span', '', tr('audio.hint.no_match', null, 'Сигнал поступает, но трек не найден — для каверов и инструменталов попробуйте поиск по мелодии.')), btn);
      return;
    }
    hint.hidden = true;
    hint.replaceChildren();
  }

  function renderActiveDevice(activeDev) {
    const note = byId('activeDeviceNote');
    if (!note) return;
    const selectedId = confirmedConfig.device || byId('deviceSelect')?.value || 'default';
    if (!activeDev || !activeDev.name) {
      note.hidden = true;
      updateAudioSourceDiagnostics();
      return;
    }
    const shouldShow = Boolean(activeDev.fallback) || selectedId === 'default';
    if (!shouldShow) {
      note.hidden = true;
      updateAudioSourceDiagnostics();
      return;
    }
    note.hidden = false;
    if (activeDev.fallback) {
      note.className = 'active-device-note warn';
      note.textContent = tr('audio.active_fallback', { name: activeDev.name }, 'Выбранное устройство недоступно — фактически захватывается: ' + activeDev.name);
    } else {
      note.className = 'active-device-note';
      note.textContent = tr('audio.active_capturing', { name: activeDev.name }, 'Фактически захватывается: ' + activeDev.name);
    }
    updateAudioSourceDiagnostics();
  }

  function setCfgFeedback(id, text, tone = '') {
    const el = byId(id);
    if (!el) return;
    clearTimeout(el._clearTimer);
    el.textContent = text || '';
    el.className = 'cfg-feedback' + (tone ? (' ' + tone) : '');
  }

  let pendingLangRequests = 0;

  function syncServerSettings(data, { skipLang = false } = {}) {
    if (data.mode) {
      confirmedConfig.mode = data.mode;
      if (byId('modeSelect').value !== data.mode) byId('modeSelect').value = data.mode;
    }
    if (data.rescue_mode) {
      confirmedConfig.rescue_mode = data.rescue_mode;
      if (byId('rescueSelect').value !== data.rescue_mode) byId('rescueSelect').value = data.rescue_mode;
    }
    if (data.device) {
      confirmedConfig.device = data.device;
      if (byId('deviceSelect').value !== data.device) byId('deviceSelect').value = data.device;
    }
    renderActiveDevice(data.active_device);
    const ss = data.scene_settings;
    if (ss) {
      const pct = Math.round((ss.sensitivity || 0.65) * 100);
      confirmedConfig.sensitivity = pct;
      const slider = byId('sensitivitySlider');
      const sNum = byId('sensitivityNum');
      if (!slider.dataset.dragging) {
        if (Number(slider.value) !== pct) slider.value = String(pct);
        if (sNum && document.activeElement !== sNum && Number(sNum.value) !== pct) sNum.value = String(pct);
      }
      syncSceneStdBar();
      if (typeof ss.dedupe_events === 'boolean') { confirmedConfig.dedupe_events = ss.dedupe_events; byId('dedupeCheck').checked = ss.dedupe_events; }
      if (typeof ss.group_sounds === 'boolean') { confirmedConfig.group_sounds = ss.group_sounds; byId('groupSoundsCheck').checked = ss.group_sounds; }
      if (typeof ss.privacy_mode === 'boolean') { confirmedConfig.privacy_mode = ss.privacy_mode; byId('privacyModeCheck').checked = ss.privacy_mode; }
    }
    if (data.credentials_status) {
      // Rebuilding the list empties an open form, so only do it when something changed.
      const signature = JSON.stringify([data.credentials_status, window.HearShapeI18n?.getLang()]);
      lastCredentialsStatus = data.credentials_status;
      if (signature !== lastCredentialsSig) {
        lastCredentialsSig = signature;
        renderBackupEngines();
      }
    }
    const privForced = Boolean(data.privacy_forced_by_env);
    const offForced = Boolean(data.offline_forced_by_env);
    if (typeof data.offline_mode === 'boolean') {
      confirmedConfig.offline_mode = data.offline_mode;
      const offEl = byId('offlineModeCheck');
      if (offEl) {
        offEl.checked = data.offline_mode;
        offEl.disabled = offForced;
      }
      const offFb = byId('offlineFeedback');
      if (offFb && offForced) {
        offFb.className = 'cfg-feedback working';
        offFb.textContent = tr('settings.offline.env_forced', null, 'Принудительно задано окружением (HEARSHAPE_OFFLINE=1)');
      }
    }
    const privEl = byId('privacyModeCheck');
    if (privEl) privEl.disabled = privForced;
    const privFb = byId('privacyFeedback');
    if (privFb && privForced) {
      privFb.className = 'cfg-feedback working';
      privFb.textContent = tr('settings.privacy.env_forced', null, 'Принудительно задано окружением (HEARSHAPE_PRIVACY=1)');
    }
    const privOn = Boolean(confirmedConfig.privacy_mode);
    const offOn = Boolean(confirmedConfig.offline_mode);
    const badgeWrap = byId('headerModeBadges');
    const privBadge = byId('headerPrivacyBadge');
    const offBadge = byId('headerOfflineBadge');
    if (privBadge) {
      privBadge.hidden = !privOn;
      privBadge.textContent = privForced ? tr('badge.privacy_env', null, 'Приватность (ENV)') : tr('badge.privacy', null, 'Приватность');
    }
    if (offBadge) {
      offBadge.hidden = !offOn;
      offBadge.textContent = offForced ? tr('badge.offline_env', null, 'Только локально (ENV)') : tr('badge.offline', null, 'Только локально');
    }
    if (badgeWrap) badgeWrap.hidden = !(privOn || offOn);
    if (typeof data.setup_completed === 'boolean') {
      document.documentElement.dataset.setupCompleted = data.setup_completed ? '1' : '0';
    }
    if (typeof data.buffer_written_seconds === 'number') {
      lastBufferWrittenSec = data.buffer_written_seconds;
      updateMelodySnapshotStatus();
    }
    updateMelodyPreHint();
    if (typeof data.persist_history === 'boolean') {
      confirmedConfig.persist_history = data.persist_history;
      const phEl = byId('persistHistoryCheck');
      if (phEl) phEl.checked = data.persist_history;
    }
    if (typeof data.listening_paused === 'boolean') {
      confirmedConfig.listening_paused = data.listening_paused;
      const pb = byId('pauseListeningBtn');
      if (pb) {
        pb.classList.toggle('is-paused', data.listening_paused);
        pb.setAttribute('aria-pressed', String(data.listening_paused));
        const i18n = window.HearShapeI18n;
        pb.textContent = data.listening_paused
          ? (i18n ? i18n.t('btn.resume') : 'Продолжить')
          : (i18n ? i18n.t('btn.pause') : 'Пауза');
      }
    }
    if (!skipLang && pendingLangRequests === 0 && data.app_lang) {
      confirmedConfig.app_lang = data.app_lang;
      const langSel = byId('appLangSelect');
      if (langSel && langSel.value !== data.app_lang) langSel.value = data.app_lang;
      if (window.HearShapeI18n && window.HearShapeI18n.getLang() !== data.app_lang) {
        window.HearShapeI18n.setLang(data.app_lang);
      }
    }
    if (data.ui_mode) {
      confirmedConfig.ui_mode = data.ui_mode;
      document.documentElement.dataset.uiMode = data.ui_mode;
      const modeSel = byId('uiModeSelect');
      if (modeSel && modeSel.value !== data.ui_mode) modeSel.value = data.ui_mode;
    }
    for (const [k, id] of [['online_covers', 'onlineCoversCheck'], ['online_lyrics', 'onlineLyricsCheck'], ['online_previews', 'onlinePreviewsCheck']]) {
      if (typeof data[k] === 'boolean') {
        confirmedConfig[k] = data[k];
        const cb = byId(id);
        if (cb) {
          cb.checked = data[k] && !Boolean(data.offline_mode);
          cb.disabled = Boolean(data.offline_mode);
        }
      }
    }
    if (data.models) {
      const mTxt = byId('yamnetModelStatusText');
      const dlBtn = byId('yamnetDownloadBtn');
      const cnBtn = byId('yamnetCancelBtn');
      if (mTxt) {
        mTxt.textContent = data.models.yamnet_ready
          ? tr('settings.models.ready', null, 'YAMNet ONNX + DSP готов')
          : (data.models.downloading ? tr('settings.models.downloading', null, 'Идёт загрузка YAMNet (~15 МБ)…') : tr('settings.models.builtin', null, 'Acoustic DSP (встроен) · YAMNet (~15 МБ по желанию)'));
      }
      if (dlBtn) {
        dlBtn.hidden = Boolean(data.models.yamnet_ready);
        dlBtn.disabled = Boolean(data.offline_mode) || Boolean(data.models.downloading);
      }
      if (cnBtn) cnBtn.hidden = !Boolean(data.models.downloading);
    }
    if (data.whisper_gpu !== undefined) syncGpuUi(data.whisper_gpu, Boolean(data.offline_mode));
    syncLibraryUi(data);
    if (window.HearShapeWizard) {
      window.HearShapeWizard.syncFromState(data, serverDevices, visualControls?.config || null);
    }
    // The reply to a settings change carries no buffer fields: keep what the live state last said.
    if (typeof data.retroactive_seconds === 'number') {
      byId('retroBtn').disabled = data.retroactive_seconds < 3.0;
      syncMelodyBufferScale(data.retroactive_seconds, Number(data.buffer_max_seconds || 30));
    }
  }

  // Invisible marks that stop the phrase translator from rewriting a track name.
  const keepName = (artist, title) => `\u2063${artist}\u2063 — \u2063${title}\u2063`;

  function resolveManualIdentifyFromState(data) {
    if (!activeManualScanId) return;
    const ms = data.manual_scan;
    if (!ms || ms.id !== activeManualScanId || ms.status === 'pending') return;
    activeManualScanId = 0;
    clearTimeout(manualIdentifyTimer);
    if (ms.status === 'matched') {
      setActionFeedback('Найдено: ' + keepName(ms.artist, ms.title), 'success');
    } else if (ms.status === 'confirmed_same') {
      setActionFeedback('Подтверждён тот же трек: ' + keepName(ms.artist, ms.title), 'success');
    } else if (ms.status === 'blocked') {
      setActionFeedback(ms.message || 'Режим приватности: фрагмент с речью не отправлен в облако', 'warn');
    } else {
      setActionFeedback((ms.message || 'Совпадений не найдено') + ' — попробуйте «По мелодии» для каверов и инструменталов', 'warn');
    }
  }

  function connect() {
    if (stopped) return;
    const socket = new WebSocket('ws://' + location.host + '/ws');
    socket.onmessage = (event) => {
      if (stopped) return;
      const data = JSON.parse(event.data);
      lastStateData = data;
      setStatus(data.status, data.playback_state);
      renderScene(data);
      renderLookupResult(data.last_lookup || null);
      if (data.upload_formats) syncUploadFormats(data.upload_formats);
      updateHistory(data.history || []);
      renderEngines(data.engines, data.models);
      syncServerSettings(data);
      renderEmptyCatalogHint(data);
      resolveManualIdentifyFromState(data);
      if (data.log_file) {
        const sid = data.session_id ? ('Сессия ' + data.session_id + ' · ') : '';
        byId('debugPath').textContent = sid + data.log_file;
      }
    };
    socket.onclose = () => {
      if (stopped) return;
      setStatus('Reconnecting...', 'waiting');
      setTimeout(connect, 1500);
    };
  }

  function connectViz() {
    if (stopped || !viz) return;
    try {
      vizSocket = new WebSocket('ws://' + location.host + '/ws/viz');
      vizSocket.onmessage = (event) => {
        if (stopped) return;
        try {
          const frame = JSON.parse(event.data);
          if (frame.visual_state) viz.syncVisualState(frame.visual_state);
          if (Array.isArray(frame.bins)) {
            viz.ingestVizFrame(frame);
            noteSignalFrame(frame, Date.now());
            updateAudioSourceDiagnostics();
            if (window.HearShapeWizard) window.HearShapeWizard.updateSignal(latestSignalSilent ? 0 : latestSignalRms);
          }
        } catch {}
      };
      vizSocket.onclose = () => {
        vizSocket = null;
        viz.disconnectAudio();
        if (!stopped) setTimeout(connectViz, 2000);
      };
      vizSocket.onerror = () => {};
    } catch {}
  }

  async function loadDevices() {
    try {
      const resp = await fetch('/api/devices');
      if (!resp.ok) return;
      const data = await resp.json();
      visualControls?.setDevices(data.devices || []);
      const select = byId('deviceSelect');
      const prev = select.value;
      const devices = data.devices || [];
      serverDevices = devices;
      select.replaceChildren(...devices.map((dev) => {
        const opt = document.createElement('option');
        opt.value = dev.id;
        const label = dev.id === 'default'
          ? tr('audio.default_loopback', null, 'Системный звук по умолчанию (Loopback)')
          : ((dev.kind === 'microphone' ? tr('audio.mic_prefix', null, '[Микрофон] ') : '') + dev.name);
        opt.textContent = label;
        return opt;
      }));
      // Restore the last server-confirmed device first (prevents delayed /api/devices from resetting to default!).
      const preferred = confirmedConfig.device || prev || 'default';
      if (devices.some((d) => String(d.id) === String(preferred))) {
        select.value = String(preferred);
      } else if (prev && devices.some((d) => String(d.id) === String(prev))) {
        select.value = String(prev);
      }
      renderActiveDevice(lastStateData?.active_device);
    } catch {}
  }

  async function loadUploadFormats() {
    try {
      const resp = await fetch('/api/upload-formats');
      if (resp.ok) syncUploadFormats(await resp.json());
    } catch {}
  }

  async function triggerIdentify() {
    byId('identifyBtn').disabled = true;
    byId('orbIdentifyBtn').disabled = true;
    clearTimeout(manualIdentifyTimer);
    try {
      const resp = await fetch('/api/identify-now', { method: 'POST' });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        activeManualScanId = 0;
        setActionFeedback(data.message || 'Не удалось запустить распознавание', 'error');
      } else if (!data.queued) {
        activeManualScanId = 0;
        const msg = data.reason === 'starting'
          ? 'Распознаватель ещё запускается — попробуйте через пару секунд'
          : 'Запустите звук или выберите другой источник';
        setActionFeedback(msg, 'warn');
      } else {
        activeManualScanId = Number(data.scan_id || 0);
        setActionFeedback('Распознаём…', 'working');
        manualIdentifyTimer = setTimeout(() => {
          if (!activeManualScanId) return;
          activeManualScanId = 0;
          setActionFeedback('Трек пока не распознан — проверьте громкость или попробуйте «Последние 15с»', 'warn');
        }, 11000);
      }
    } catch {
      activeManualScanId = 0;
      setActionFeedback('Ошибка связи с сервером при запуске распознавания', 'error');
    } finally {
      setTimeout(() => {
        byId('identifyBtn').disabled = false;
        byId('orbIdentifyBtn').disabled = false;
      }, 900);
    }
  }

  async function triggerRetroactive() {
    const btn = byId('retroBtn');
    btn.disabled = true;
    setActionFeedback('Ищем трек в последних 15 секундах буфера…', 'working');
    try {
      const resp = await fetch('/api/retroactive', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ seconds: 15 }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        setActionFeedback(data.message || 'В буфере пока недостаточно аудио', 'warn');
      } else if (data.blocked) {
        setActionFeedback(data.message || 'Режим приватности: фрагмент с речью не отправлен в облако', 'warn');
      } else if (!data.match) {
        const extra = confirmedConfig.offline_mode ? (' ' + tr('lookup.local_empty_next', null, 'В режиме «Только локально» незнакомые треки не ищутся в сети — добавьте папку музыки в Настройках или включите онлайн-распознавание.')) : '';
        setActionFeedback('Трек за последние 15 секунд не найден.' + extra, 'warn');
      } else {
        renderLookupResult(data.lookup || data.match);
        setActionFeedback(`${tr('lookup.manual_label', null, 'Результат ручного поиска')} (буфер): ${keepName(data.match.artist, data.match.title)}`, 'success');
      }
    } catch {
      setActionFeedback('Ошибка при анализе буфера', 'error');
    } finally {
      setTimeout(() => {
        btn.disabled = Number(lastStateData?.retroactive_seconds || 0) < 3.0;
      }, 1200);
    }
  }

  async function sendCorrection(payload) {
    try {
      await fetch('/api/scene/correct', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
    } catch {}
  }

  async function updateConfig(payload, opts = {}) {
    const { feedbackId = '', onRevert = null, okText = 'Применено' } = opts;
    if (feedbackId) setCfgFeedback(feedbackId, 'Применяем…', 'working');
    try {
      const resp = await fetch('/api/config', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        onRevert?.();
        const reason = data.message || ('код ' + resp.status);
        if (feedbackId) setCfgFeedback(feedbackId, 'Не применено (' + reason + ') — возвращено прежнее значение', 'error');
        return false;
      }
      syncServerSettings(data);
      if (data.prefs_saved === false) {
        if (feedbackId) setCfgFeedback(feedbackId, 'Применено до перезапуска: настройки не записались на диск', 'error');
        return true;
      }
      if (feedbackId) {
        setCfgFeedback(feedbackId, okText, 'success');
        const el = byId(feedbackId);
        if (el) el._clearTimer = setTimeout(() => setCfgFeedback(feedbackId, ''), 2200);
      }
      return true;
    } catch {
      onRevert?.();
      if (feedbackId) setCfgFeedback(feedbackId, 'Нет связи с сервером — возвращено прежнее значение', 'error');
      return false;
    }
  }

  async function recognizeUploadedFile(file) {
    if (!file) return;
    setActionFeedback('Распознаём файл «' + file.name + '»…', 'working');
    try {
      const buf = await file.arrayBuffer();
      const resp = await fetch('/api/recognize-file', {
        method: 'POST',
        headers: { 'Content-Type': 'application/octet-stream', 'X-Filename': encodeURIComponent(file.name) },
        body: buf,
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        setActionFeedback('Ошибка файла «' + file.name + '»: ' + (data.message || 'не удалось декодировать'), 'error');
      } else if (data.blocked) {
        setActionFeedback(data.message || 'Режим приватности: файл содержит речь и не отправлен в облако', 'warn');
      } else if (!data.match) {
        const extra = confirmedConfig.offline_mode ? (' ' + tr('lookup.local_empty_next', null, 'В режиме «Только локально» незнакомые треки не ищутся в сети — добавьте папку музыки в Настройках или включите онлайн-распознавание.')) : '';
        setActionFeedback('Совпадений не найдено для файла «' + file.name + '».' + extra, 'warn');
      } else {
        renderLookupResult(data.lookup || data.match);
        setActionFeedback(`${tr('lookup.manual_label', null, 'Результат ручного поиска')} (файл): ${keepName(data.match.artist, data.match.title)}`, 'success');
      }
    } catch {
      setActionFeedback('Ошибка при отправке файла «' + file.name + '»', 'error');
    }
  }

  async function fetchDebugLogs() {
    try {
      const resp = await fetch('/api/debug/logs?limit=150');
      if (!resp.ok) return;
      const data = await resp.json();
      if (data.log_file) {
        const sid = data.session_id ? ('Сессия ' + data.session_id + ' · ') : '';
        byId('debugPath').textContent = sid + data.log_file;
      }
      const lines = (data.logs || []).map((l) => l.ts + ' [' + l.level + '] ' + l.logger + ': ' + l.message);
      const nextText = lines.length ? lines.join('\n') : 'Записей в логе пока нет';
      if (nextText === lastDebugText) return;
      lastDebugText = nextText;
      const box = byId('debugLogBox');
      const nearBottom = (box.scrollHeight - box.scrollTop - box.clientHeight) < 32;
      box.textContent = nextText;
      if (nearBottom) box.scrollTop = box.scrollHeight;
    } catch {}
  }

  const BACKUP_SERVICES = [
    { id: 'audd', label: 'AudD API', fields: [['audd_token', 'password', 'Токен AudD API']] },
    { id: 'acoustid', label: 'AcoustID', fields: [['acoustid_key', 'password', 'Ключ AcoustID API (нужен fpcalc)']] },
    { id: 'acrcloud', label: 'ACRCloud (точное + Cover/Humming)', fields: [
      ['acr_host', 'text', 'Хост (identify-*.acrcloud.com)'],
      ['acr_key', 'password', 'Access Key'],
      ['acr_secret', 'password', 'Access Secret'],
    ] },
    { id: 'audiotag', label: 'AudioTag API', fields: [['audiotag_key', 'password', 'Ключ AudioTag API']] },
    { id: 'proxies', label: 'Прокси Shazam', fields: [['shazam_proxies', 'text', 'http://host1:port,http://host2:port']] },
  ];

  function renderBackupEngines() {
    const container = byId('backupEnginesList');
    if (!container) return;
    const frag = document.createDocumentFragment();
    for (const svc of BACKUP_SERVICES) {
      const configured = Boolean(lastCredentialsStatus?.[svc.id]);
      const isEditing = openBackupEngineId === svc.id;
      const card = element('div', 'backup-engine-card');
      const head = element('div', 'backup-engine-head');
      const nameWrap = element('div', 'backup-engine-name');
      const statusText = configured
        ? (svc.id === 'proxies' && lastCredentialsStatus.proxy_count ? (`${tr('settings.backup.configured', null, 'Настроен')} (${lastCredentialsStatus.proxy_count})`) : tr('settings.backup.configured', null, 'Настроен'))
        : tr('settings.backup.not_configured', null, 'Не настроен');
      nameWrap.append(
        document.createTextNode(svc.label),
        element('span', 'backup-status-pill' + (configured ? ' configured' : ''), statusText)
      );
      const actions = element('div', 'visual-actions');
      const cfgBtn = element('button', 'ctrl-btn', isEditing ? tr('settings.backup.hide', null, 'Скрыть') : (configured ? tr('settings.backup.replace', null, 'Заменить') : tr('settings.backup.configure', null, 'Настроить')));
      cfgBtn.type = 'button';
      cfgBtn.addEventListener('click', () => {
        openBackupEngineId = isEditing ? '' : svc.id;
        renderBackupEngines();
      });
      actions.append(cfgBtn);
      if (configured) {
        const disBtn = element('button', 'ctrl-btn', tr('settings.backup.disable', null, 'Отключить'));
        disBtn.type = 'button';
        disBtn.addEventListener('click', async () => {
          const clearPayload = Object.fromEntries(svc.fields.map(([k]) => [k, '']));
          const ok = await updateConfig({ credentials: clearPayload }, { feedbackId: 'keysStatus', okText: svc.label + ' отключён' });
          if (ok && openBackupEngineId === svc.id) openBackupEngineId = '';
        });
        actions.append(disBtn);
      }
      head.append(nameWrap, actions);
      card.append(head);

      if (isEditing) {
        const form = element('div', 'backup-engine-form');
        const inputs = [];
        for (const [key, type, ph] of svc.fields) {
          const inp = document.createElement('input');
          inp.type = type;
          inp.className = 'keys-input';
          inp.placeholder = ph;
          inp.dataset.credKey = key;
          if (key === 'acr_host' && lastCredentialsStatus.acr_host) inp.value = lastCredentialsStatus.acr_host;
          form.append(inp);
          inputs.push(inp);
        }
        const saveRow = element('div', 'visual-actions');
        const saveBtn = element('button', 'ctrl-btn primary', 'Сохранить');
        saveBtn.type = 'button';
        saveBtn.addEventListener('click', async () => {
          const creds = {};
          for (const inp of inputs) {
            const val = inp.value.trim();
            if (!val) {
              setCfgFeedback('keysStatus', 'Заполните все поля для ' + svc.label, 'error');
              inp.focus();
              return;
            }
            creds[inp.dataset.credKey] = val;
          }
          const ok = await updateConfig({ credentials: creds }, { feedbackId: 'keysStatus', okText: svc.label + ' настроен' });
          if (ok) {
            openBackupEngineId = '';
            renderBackupEngines();
          }
        });
        saveRow.append(saveBtn);
        form.append(saveRow);
        card.append(form);
      }
      frag.append(card);
    }
    container.replaceChildren(frag);
  }
  renderBackupEngines();

  async function shutdownServer(event) {
    if (!confirm(translate('Остановить сервер HearShape?'))) return;
    const button = event.currentTarget;
    button.disabled = true;
    try {
      const response = await fetch('/shutdown', { method: 'POST' });
      if (!response.ok) throw new Error('Shutdown failed');
      stopped = true;
      if (viz) viz.dispose();
      visualControls?.closePreview();
      if (vizSocket) try { vizSocket.close(); } catch {}
      if (debugTimer) clearInterval(debugTimer);
      document.querySelector('.container').replaceChildren(
        element('p', 'empty-history', 'Сервер остановлен. Можно закрыть вкладку.')
      );
    } catch {
      button.disabled = false;
      setStatus('Не удалось остановить сервер', 'waiting');
    }
  }

  // View Switcher & Keyboard tablist support
  const viewTabs = [
    ['tabScene', 'scene'],
    ['tabOrb', 'orb'],
    ['tabOverlay', 'overlay'],
  ];
  for (const [id, view] of viewTabs) {
    const tabEl = byId(id);
    tabEl.addEventListener('click', () => window.hearshapeSwitchView(view));
    tabEl.addEventListener('keydown', (e) => {
      if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
      e.preventDefault();
      const idx = viewTabs.findIndex(([tid]) => tid === id);
      const next = viewTabs[(idx + (e.key === 'ArrowRight' ? 1 : -1) + viewTabs.length) % viewTabs.length];
      window.hearshapeSwitchView(next[1]);
      byId(next[0]).focus();
    });
  }
  byId('orbToSceneBtn').addEventListener('click', () => { prefs.ui_view = 'scene'; savePrefs(); });
  const orbStage = byId('orbStage');
  function exitOrbFullscreen(event) {
    event?.stopPropagation();
    if (document.fullscreenElement === orbStage) document.exitFullscreen().catch(() => {});
    orbStage.classList.remove('full-window');
    document.body.classList.remove('orb-expanded');
    byId('orbFullscreenBtn').focus();
  }
  orbStage.addEventListener('click', (event) => {
    if (event?.target?.closest?.('button, a, input, select')) return;
    if (!document.fullscreenElement && !orbStage.classList.contains('full-window')) triggerIdentify();
  });
  byId('orbFullscreenBtn').addEventListener('click', async () => {
    try { await orbStage.requestFullscreen(); }
    catch {
      orbStage.classList.add('full-window');
      document.body.classList.add('orb-expanded');
    }
    byId('orbFullscreenExit').focus();
  });
  byId('orbFullscreenExit').addEventListener('click', exitOrbFullscreen);
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && orbStage.classList.contains('full-window')) exitOrbFullscreen(event);
  });
  byId('orbIdentifyBtn').addEventListener('click', triggerIdentify);
  byId('orbStyleSelect').addEventListener('change', (e) => {
    visualControls?.setStyle(e.target.value);
    syncOrbStyle(viz?.selectedStyle);
  });
  byId('orbCopyBtn').addEventListener('click', () => {
    if (!currentSong) return;
    copyTextWithFeedback(currentSong.artist + ' - ' + currentSong.title, byId('orbCopyBtn'), 'Копировать');
  });

  // Lookup card actions
  byId('lookupCopyBtn').addEventListener('click', () => {
    if (!currentLookup) return;
    copyTextWithFeedback(currentLookup.artist + ' - ' + currentLookup.title, byId('lookupCopyBtn'), 'Копировать');
  });
  byId('lookupCloseBtn').addEventListener('click', async () => {
    renderLookupResult(null);
    try { await fetch('/api/lookup/clear', { method: 'POST' }); } catch {}
  });

  // Collapsible System Health Bar
  byId('healthToggleBtn').addEventListener('click', () => {
    const strip = byId('enginesStrip');
    const open = strip.classList.toggle('open');
    const btn = byId('healthToggleBtn');
    btn.classList.toggle('open', open);
    btn.setAttribute('aria-expanded', open ? 'true' : 'false');
  });

  // Settings & controls bindings
  byId('sceneDetailSelect').value = prefs.scene_detail;
  byId('originDetailSelect').value = prefs.origin_detail;
  byId('showConfidenceCheck').checked = prefs.show_confidence;
  byId('showEngineTagCheck').checked = prefs.show_engine_tag;
  applyViewMode();

  function setSettingsOpen(open, tab = null) {
    byId('settingsPanel').classList.toggle('open', open);
    byId('settingsBtn').classList.toggle('active', open);
    byId('settingsBtn').setAttribute('aria-expanded', open ? 'true' : 'false');
    setSettingsTab(tab || settingsTab);
    applyViewMode();
  }
  byId('settingsBackBtn').addEventListener('click', () => {
    setSettingsOpen(false);
    byId('settingsBtn').focus();
  });
  byId('settingsBtn').addEventListener('click', () => {
    setSettingsOpen(!byId('settingsPanel').classList.contains('open'));
  });
  byId('settingsTabAudio').addEventListener('click', () => setSettingsTab('audio'));
  byId('settingsTabDiag').addEventListener('click', () => setSettingsTab('diag'));
  byId('toggleHealthBtn').addEventListener('click', () => {
    userOpenedHealth = !userOpenedHealth;
    const bar = byId('healthToggleBtn');
    bar.hidden = !userOpenedHealth && !byId('healthDot').classList.contains('warn');
    if (userOpenedHealth) {
      byId('enginesStrip').classList.add('open');
      bar.classList.add('open');
      bar.setAttribute('aria-expanded', 'true');
    } else {
      byId('enginesStrip').classList.remove('open');
      bar.classList.remove('open');
      bar.setAttribute('aria-expanded', 'false');
    }
  });
  byId('openDiagBtn').addEventListener('click', () => {
    setSettingsOpen(true, 'diag');
    byId('settingsPanel').scrollIntoView({ behavior: viz?.reduced ? 'auto' : 'smooth', block: 'start' });
  });
  byId('sceneDetailSelect').addEventListener('change', (e) => { prefs.scene_detail = e.target.value; savePrefs(); syncSceneStdBar(); });

  function syncSceneStdBar() {
    const det = prefs.scene_detail === 'minimal' ? 'minimal' : 'smart';
    for (const btn of document.querySelectorAll('[data-scene-std-detail]')) {
      btn.setAttribute('aria-pressed', String(btn.dataset.sceneStdDetail === det));
    }
    const curSens = Number(confirmedConfig.sensitivity ?? byId('sensitivitySlider')?.value ?? 65);
    const nearest = curSens <= 52 ? '40' : (curSens >= 75 ? '85' : '65');
    for (const btn of document.querySelectorAll('[data-scene-std-sens]')) {
      btn.setAttribute('aria-pressed', String(btn.dataset.sceneStdSens === nearest));
    }
  }
  for (const btn of document.querySelectorAll('[data-scene-std-detail]')) {
    btn.addEventListener('click', () => {
      const next = btn.dataset.sceneStdDetail === 'minimal' ? 'minimal' : 'smart';
      prefs.scene_detail = next;
      const sel = byId('sceneDetailSelect');
      if (sel) sel.value = next;
      savePrefs();
      syncSceneStdBar();
    });
  }
  for (const btn of document.querySelectorAll('[data-scene-std-sens]')) {
    btn.addEventListener('click', () => {
      const pct = Number(btn.dataset.sceneStdSens) || 65;
      const prev = confirmedConfig.sensitivity;
      confirmedConfig.sensitivity = pct;
      const sl = byId('sensitivitySlider');
      const sn = byId('sensitivityNum');
      if (sl) sl.value = String(pct);
      if (sn) sn.value = String(pct);
      syncSceneStdBar();
      updateConfig({ sensitivity: pct / 100 }, {
        onRevert: () => {
          confirmedConfig.sensitivity = prev;
          if (sl) sl.value = String(prev);
          if (sn) sn.value = String(prev);
          syncSceneStdBar();
        },
      });
    });
  }
  syncSceneStdBar();
  byId('originDetailSelect').addEventListener('change', (e) => { prefs.origin_detail = e.target.value; savePrefs(); });
  byId('showConfidenceCheck').addEventListener('change', (e) => { prefs.show_confidence = e.target.checked; savePrefs(); });
  byId('showEngineTagCheck').addEventListener('change', (e) => { prefs.show_engine_tag = e.target.checked; savePrefs(); });
  byId('sensitivitySlider').addEventListener('input', (e) => {
    e.target.dataset.dragging = '1';
    byId('sensitivityNum').value = e.target.value;
  });
  // 'change' does not fire when the thumb is dragged back to where it started.
  for (const type of ['change', 'pointerup', 'pointercancel', 'blur']) {
    byId('sensitivitySlider').addEventListener(type, (e) => { delete e.target.dataset.dragging; });
  }
  byId('sensitivitySlider').addEventListener('change', (e) => {
    const prev = confirmedConfig.sensitivity;
    updateConfig({ sensitivity: Number(e.target.value) / 100.0 }, {
      onRevert: () => { byId('sensitivitySlider').value = String(prev); byId('sensitivityNum').value = String(prev); },
    });
  });
  byId('sensitivityNum').addEventListener('change', (e) => {
    const raw = e.target.valueAsNumber;
    const clamped = Number.isFinite(raw) ? Math.max(20, Math.min(95, Math.round(raw))) : confirmedConfig.sensitivity;
    e.target.value = String(clamped);
    byId('sensitivitySlider').value = String(clamped);
    const prev = confirmedConfig.sensitivity;
    updateConfig({ sensitivity: clamped / 100.0 }, {
      onRevert: () => { byId('sensitivitySlider').value = String(prev); byId('sensitivityNum').value = String(prev); },
    });
  });
  byId('dedupeCheck').addEventListener('change', (e) => {
    const prev = confirmedConfig.dedupe_events;
    updateConfig({ dedupe_events: e.target.checked }, { onRevert: () => { e.target.checked = prev; } });
  });
  byId('groupSoundsCheck').addEventListener('change', (e) => {
    const prev = confirmedConfig.group_sounds;
    updateConfig({ group_sounds: e.target.checked }, { onRevert: () => { e.target.checked = prev; } });
  });
  byId('privacyModeCheck').addEventListener('change', (e) => {
    const prev = confirmedConfig.privacy_mode;
    updateConfig({ privacy_mode: e.target.checked }, {
      feedbackId: 'privacyFeedback',
      okText: e.target.checked ? 'Режим приватности включён' : 'Режим приватности выключен',
      onRevert: () => { e.target.checked = prev; },
    });
  });
  byId('offlineModeCheck')?.addEventListener('change', (e) => {
    const prev = confirmedConfig.offline_mode;
    updateConfig({ offline_mode: e.target.checked }, {
      feedbackId: 'offlineFeedback',
      okText: e.target.checked ? 'Включён локальный режим (без облака)' : 'Облачное распознавание снова включено',
      onRevert: () => { e.target.checked = prev; },
    });
  });
  byId('persistHistoryCheck')?.addEventListener('change', (e) => {
    const prev = confirmedConfig.persist_history;
    updateConfig({ persist_history: e.target.checked }, {
      onRevert: () => { e.target.checked = prev; },
    });
  });
  byId('pauseListeningBtn')?.addEventListener('click', async () => {
    const nextPaused = !confirmedConfig.listening_paused;
    const btn = byId('pauseListeningBtn');
    btn.disabled = true;
    try {
      const resp = await fetch('/api/listening', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ paused: nextPaused }),
      });
      if (!resp.ok) throw new Error('HTTP ' + resp.status);
      const res = await resp.json();
      confirmedConfig.listening_paused = Boolean(res.listening_paused);
      btn.classList.toggle('is-paused', confirmedConfig.listening_paused);
      btn.setAttribute('aria-pressed', String(confirmedConfig.listening_paused));
      btn.textContent = confirmedConfig.listening_paused ? 'Продолжить' : 'Пауза';
      setActionFeedback(confirmedConfig.listening_paused ? 'Прослушивание и пополнение буфера на паузе' : 'Прослушивание возобновлено', 'success');
    } catch {
      setActionFeedback('Не удалось переключить паузу прослушивания', 'error');
    } finally {
      btn.disabled = false;
    }
  });

  let selectedMelodyFile = null;
  let selectedMelodyFileDuration = 0;
  let melodySourceTab = 'buffer';
  let melodyTaskMode = 'composition';
  const uiSessionToken = document.querySelector('meta[name="hearshape-ui-token"]')?.getAttribute('content') || '';
  let activeMelodyAbort = null;
  let activeMelodySearchId = '';
  let melodyBufPeaks = [];
  let melodyBufDuration = 0;
  let melodyBufSnapshotId = '';
  let melodyBufCapturedAt = '';
  let melodyBufCapturedWrittenSec = 0;
  let lastBufferWrittenSec = 0;
  let melodyFilePeaks = [];
  let melodyPreviewAudio = null;
  let melodyPreviewObjectUrl = '';
  let melodyPreviewStopAt = 0;
  let melodyPreviewRaf = 0;

  // Broken cover image fallback handlers: restore clean SVG placeholders on load error
  byId('coverImg')?.addEventListener('error', () => {
    byId('coverImg')?.removeAttribute('src');
    byId('coverArt')?.classList.remove('has-img');
  });
  byId('sceneGlowImg')?.addEventListener('error', () => {
    byId('sceneGlowImg')?.removeAttribute('src');
    byId('sceneGlowImg')?.classList.remove('visible');
  });
  byId('lookupCoverImg')?.addEventListener('error', () => {
    byId('lookupCoverImg')?.removeAttribute('src');
    byId('lookupCover')?.classList.remove('has-img');
  });

  function updateMelodyPreHint() {
    const el = byId('melodyPreHint');
    if (!el) return;
    const localOnly = Boolean(byId('melodyLocalOnlyCheck')?.checked) || Boolean(confirmedConfig.offline_mode);
    const hasCloudCover = Boolean(lastCredentialsStatus?.acrcloud || lastCredentialsStatus?.audd);
    const show = melodyTaskMode === 'composition' && !localOnly && !hasCloudCover;
    el.hidden = !show;
    if (show) {
      el.textContent = 'Без ключей ACRCloud/AudD онлайн-поиск каверов опирается на сверку студийных превью — укажите артиста, игру или аниме до запуска.';
    }
  }

  function stopMelodyPreview() {
    if (melodyPreviewRaf) { cancelAnimationFrame(melodyPreviewRaf); melodyPreviewRaf = 0; }
    if (melodyPreviewAudio) {
      try { melodyPreviewAudio.pause(); melodyPreviewAudio.src = ''; } catch {}
      melodyPreviewAudio = null;
    }
    if (melodyPreviewObjectUrl) {
      try { URL.revokeObjectURL(melodyPreviewObjectUrl); } catch {}
      melodyPreviewObjectUrl = '';
    }
    const playBtn = byId('melodyPlaySliceBtn');
    if (playBtn) playBtn.textContent = 'Прослушать выделение';
    drawMelodyWaveform();
  }

  function getActiveMelodyWaveState() {
    const isFile = melodySourceTab === 'file';
    const dur = isFile ? selectedMelodyFileDuration : melodyBufDuration;
    const peaks = isFile ? melodyFilePeaks : melodyBufPeaks;
    const sInp = byId(isFile ? 'melodyFileStartSec' : 'melodyStartSec');
    const eInp = byId(isFile ? 'melodyFileEndSec' : 'melodyEndSec');
    const sRaw = Number(sInp?.value);
    const eRaw = String(eInp?.value || '').trim() === '' ? dur : Number(eInp?.value);
    const startSec = Number.isFinite(sRaw) ? Math.max(0, Math.min(dur, sRaw)) : 0;
    const endSec = Number.isFinite(eRaw) && eRaw > startSec ? Math.min(dur, eRaw) : dur;
    return { isFile, dur, peaks, startSec, endSec, sInp, eInp };
  }

  function drawMelodyWaveform(playheadSec = -1) {
    const canvas = byId('melodyWaveCanvas');
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    const w = canvas.width, h = canvas.height;
    ctx.clearRect(0, 0, w, h);
    const { dur, peaks, startSec, endSec } = getActiveMelodyWaveState();
    const label = byId('melodyWaveRangeLabel');
    const playBtn = byId('melodyPlaySliceBtn');
    if (playBtn) playBtn.disabled = dur < 0.5 || (melodySourceTab === 'file' && !selectedMelodyFile);

    if (!peaks.length || dur <= 0) {
      ctx.fillStyle = 'rgba(255,255,255,0.06)';
      ctx.fillRect(0, h / 2 - 1, w, 2);
      if (label) label.textContent = melodySourceTab === 'file'
        ? 'Выберите аудиофайл, чтобы увидеть форму волны и выделить участок'
        : 'Накопите минимум 3 с звука и нажмите «Обновить волну»';
      return;
    }

    const x0 = Math.max(0, Math.min(w, (startSec / dur) * w));
    const x1 = Math.max(x0 + 4, Math.min(w, (endSec / dur) * w));
    // Highlight selected region
    ctx.fillStyle = 'rgba(129,140,248,0.18)';
    ctx.fillRect(x0, 0, x1 - x0, h);

    // Draw amplitude bars
    const n = peaks.length;
    const step = w / n;
    for (let i = 0; i < n; i++) {
      const bx = i * step;
      const inSel = bx + step >= x0 && bx <= x1;
      const amp = Math.max(0.06, Math.min(1, Number(peaks[i]) || 0));
      const bh = amp * (h - 10);
      ctx.fillStyle = inSel ? '#a5b4fc' : 'rgba(148,163,184,0.34)';
      ctx.fillRect(bx + 0.5, (h - bh) / 2, Math.max(1.5, step - 1.5), bh);
    }

    // Draggable left & right selection handles
    ctx.fillStyle = '#818cf8';
    ctx.fillRect(Math.max(0, x0 - 2), 0, 4, h);
    ctx.fillRect(Math.min(w - 4, x1 - 2), 0, 4, h);

    // Active playhead
    if (playheadSec >= 0 && dur > 0) {
      const px = Math.max(0, Math.min(w, (playheadSec / dur) * w));
      ctx.fillStyle = '#4ade80';
      ctx.fillRect(px - 1, 0, 2, h);
    }
    if (label) {
      label.textContent = `Участок: ${startSec.toFixed(1)} с – ${endSec.toFixed(1)} с (из ${dur.toFixed(1)} с)`;
    }
    const sh = byId('melodyStartHandle');
    const eh = byId('melodyEndHandle');
    if (sh && eh) {
      const p0 = Math.max(0, Math.min(100, (startSec / dur) * 100));
      const p1 = Math.max(p0, Math.min(100, (endSec / dur) * 100));
      sh.style.left = p0.toFixed(2) + '%';
      eh.style.left = p1.toFixed(2) + '%';
      sh.setAttribute('aria-valuemin', '0');
      sh.setAttribute('aria-valuemax', dur.toFixed(1));
      sh.setAttribute('aria-valuenow', startSec.toFixed(1));
      sh.setAttribute('aria-valuetext', `${startSec.toFixed(1)} с`);
      eh.setAttribute('aria-valuemin', '0');
      eh.setAttribute('aria-valuemax', dur.toFixed(1));
      eh.setAttribute('aria-valuenow', endSec.toFixed(1));
      eh.setAttribute('aria-valuetext', `${endSec.toFixed(1)} с`);
      sh.disabled = dur < 1;
      eh.disabled = dur < 1;
    }
  }

  function updateMelodySnapshotStatus() {
    const el = byId('melodySnapStatus');
    if (!el) return;
    if (melodySourceTab === 'file' || !melodyBufSnapshotId) {
      el.hidden = true;
      return;
    }
    const delta = Math.max(0, lastBufferWrittenSec - melodyBufCapturedWrittenSec);
    const isStale = delta >= 25.0;
    el.hidden = false;
    el.classList.toggle('is-stale', isStale);
    const ts = melodyBufCapturedAt ? ` · ${melodyBufCapturedAt}` : '';
    el.textContent = isStale
      ? `Снимок устарел${ts} (+${delta.toFixed(0)} с нового звука) — нажмите «Обновить волну»`
      : `Актуальный снимок${ts} (${melodyBufDuration.toFixed(1)} с)`;
  }

  async function loadBufferWaveform(forceRefresh = false) {
    try {
      const qs = forceRefresh
        ? '?refresh=1'
        : (melodyBufSnapshotId ? `?snapshot_id=${encodeURIComponent(melodyBufSnapshotId)}` : '');
      const headers = uiSessionToken ? { 'X-HearShape-Token': uiSessionToken } : {};
      const resp = await fetch('/api/melody/waveform' + qs, { cache: 'no-store', headers });
      if (!resp.ok) return;
      const data = await resp.json();
      melodyBufPeaks = Array.isArray(data.peaks) ? data.peaks : [];
      melodyBufDuration = Number(data.duration_sec || 0);
      melodyBufSnapshotId = typeof data.snapshot_id === 'string' ? data.snapshot_id : '';
      melodyBufCapturedAt = typeof data.captured_at === 'string' ? data.captured_at : '';
      if (typeof data.ring_written_sec === 'number') {
        melodyBufCapturedWrittenSec = data.ring_written_sec;
        if (forceRefresh || lastBufferWrittenSec < data.ring_written_sec) {
          lastBufferWrittenSec = data.ring_written_sec;
        }
      }
      drawMelodyWaveform();
      updateMelodySnapshotStatus();
    } catch {}
  }

  async function decodeFileWaveform(file) {
    melodyFilePeaks = [];
    drawMelodyWaveform();
    if (!file || typeof (window.AudioContext || window.webkitAudioContext) !== 'function') return;
    let ac = null;
    try {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      ac = new Ctx();
      const buf = await ac.decodeAudioData(await file.arrayBuffer());
      if (file !== selectedMelodyFile) return;
      const ch = buf.getChannelData(0);
      const bars = 140;
      const stride = Math.max(1, Math.floor(ch.length / bars));
      const peaks = [];
      let peakMax = 1e-4;
      for (let i = 0; i < bars; i++) {
        let m = 0;
        const start = i * stride;
        const end = Math.min(ch.length, start + stride);
        for (let j = start; j < end; j += Math.max(1, Math.floor((end - start) / 48))) {
          const v = Math.abs(ch[j]);
          if (v > m) m = v;
        }
        peaks.push(m);
        if (m > peakMax) peakMax = m;
      }
      melodyFilePeaks = peaks.map((p) => Number((p / peakMax).toFixed(3)));
      if (buf.duration > 0 && !selectedMelodyFileDuration) {
        selectedMelodyFileDuration = buf.duration;
      }
      drawMelodyWaveform();
    } catch {
      drawMelodyWaveform();
    } finally {
      ac?.close().catch(() => {});
    }
  }

  async function toggleMelodySlicePreview() {
    if (melodyPreviewAudio) {
      stopMelodyPreview();
      return;
    }
    const { isFile, dur, startSec, endSec } = getActiveMelodyWaveState();
    if (dur < 0.5) return;
    const playBtn = byId('melodyPlaySliceBtn');
    const audio = new Audio();
    melodyPreviewAudio = audio;
    melodyPreviewStopAt = isFile ? endSec : (endSec - startSec);
    // Pressing the button again while this one is still loading replaces or drops it.
    const dropped = () => melodyPreviewAudio !== audio;
    audio.onended = () => { if (!dropped()) stopMelodyPreview(); };
    audio.onerror = () => {
      if (dropped()) return;
      stopMelodyPreview();
      setActionFeedback('Не удалось воспроизвести выбранный участок', 'warn');
    };
    if (isFile) {
      if (!selectedMelodyFile) { stopMelodyPreview(); return; }
      melodyPreviewObjectUrl = URL.createObjectURL(selectedMelodyFile);
      audio.src = melodyPreviewObjectUrl;
      audio.currentTime = startSec;
    } else {
      if (!melodyBufSnapshotId) {
        await loadBufferWaveform(true);
      }
      if (dropped()) return;
      if (!melodyBufSnapshotId) {
        stopMelodyPreview();
        setActionFeedback('Нет снимка буфера — нажмите «Обновить волну»', 'warn');
        return;
      }
      const q = new URLSearchParams({
        snapshot_id: melodyBufSnapshotId,
        start: startSec.toFixed(2),
        end: endSec.toFixed(2),
      });
      try {
        const headers = uiSessionToken ? { 'X-HearShape-Token': uiSessionToken } : {};
        const wavResp = await fetch(`/api/melody/preview.wav?${q.toString()}`, { cache: 'no-store', headers });
        if (dropped()) return;
        if (!wavResp.ok) {
          stopMelodyPreview();
          const errData = await wavResp.json().catch(() => ({}));
          setActionFeedback(errData.message || 'Не удалось загрузить предпросмотр участка', 'warn');
          return;
        }
        const blob = await wavResp.blob();
        if (dropped()) return;
        melodyPreviewObjectUrl = URL.createObjectURL(blob);
        audio.src = melodyPreviewObjectUrl;
      } catch {
        if (dropped()) return;
        stopMelodyPreview();
        setActionFeedback('Не удалось загрузить предпросмотр участка', 'warn');
        return;
      }
    }
    if (playBtn) playBtn.textContent = 'Остановить';
    const stepPlayhead = () => {
      if (!melodyPreviewAudio) return;
      const cur = isFile ? melodyPreviewAudio.currentTime : (startSec + melodyPreviewAudio.currentTime);
      if (isFile && cur >= endSec) {
        stopMelodyPreview();
        return;
      }
      drawMelodyWaveform(cur);
      melodyPreviewRaf = requestAnimationFrame(stepPlayhead);
    };
    try {
      await audio.play();
      if (!dropped()) melodyPreviewRaf = requestAnimationFrame(stepPlayhead);
    } catch {
      if (!dropped()) stopMelodyPreview();
    }
  }

  function setupMelodyWaveformDrag() {
    const canvas = byId('melodyWaveCanvas');
    if (!canvas) return;
    let dragMode = '';
    let anchorSec = 0;
    const secFromEvent = (ev) => {
      const rect = canvas.getBoundingClientRect();
      const frac = Math.max(0, Math.min(1, (ev.clientX - rect.left) / Math.max(1, rect.width)));
      const { dur } = getActiveMelodyWaveState();
      return frac * dur;
    };
    canvas.addEventListener('pointerdown', (ev) => {
      const { dur, startSec, endSec } = getActiveMelodyWaveState();
      if (dur < 1) return;
      const sec = secFromEvent(ev);
      const tol = dur * 0.04;
      if (Math.abs(sec - startSec) <= tol) dragMode = 'start';
      else if (Math.abs(sec - endSec) <= tol) dragMode = 'end';
      else { dragMode = 'sweep'; anchorSec = sec; }
      canvas.setPointerCapture?.(ev.pointerId);
    });
    canvas.addEventListener('pointermove', (ev) => {
      if (!dragMode) return;
      const { dur, startSec, endSec, sInp, eInp } = getActiveMelodyWaveState();
      if (dur < 1 || !sInp || !eInp) return;
      const sec = secFromEvent(ev);
      let ns = startSec, ne = endSec;
      if (dragMode === 'start') {
        ns = Math.max(0, Math.min(endSec - 2.5, sec));
      } else if (dragMode === 'end') {
        ne = Math.min(dur, Math.max(startSec + 2.5, sec));
      } else {
        ns = Math.min(anchorSec, sec);
        ne = Math.max(anchorSec, sec);
        if (ne - ns < 2.5) ne = Math.min(dur, ns + 2.5);
      }
      sInp.value = String(Number(ns.toFixed(1)));
      eInp.value = String(Number(ne.toFixed(1)));
      setMelodyRangeError('');
      drawMelodyWaveform();
    });
    // The handles are separate buttons below the canvas: a press on one has to start the same drag.
    const grabHandle = (handleEl, which) => handleEl?.addEventListener('pointerdown', (ev) => {
      if (getActiveMelodyWaveState().dur < 1) return;
      dragMode = which;
      canvas.setPointerCapture?.(ev.pointerId);
      ev.preventDefault();
    });
    grabHandle(byId('melodyStartHandle'), 'start');
    grabHandle(byId('melodyEndHandle'), 'end');
    const endDrag = () => { dragMode = ''; };
    canvas.addEventListener('pointerup', endDrag);
    canvas.addEventListener('pointercancel', endDrag);

    const bindHandleKeys = (handleEl, which) => {
      if (!handleEl) return;
      handleEl.addEventListener('keydown', (ev) => {
        const { dur, startSec, endSec, sInp, eInp } = getActiveMelodyWaveState();
        if (dur < 2.5 || !sInp || !eInp) return;
        const step = ev.shiftKey ? 2.0 : 0.5;
        let delta = 0;
        let absolute = null;
        if (ev.key === 'ArrowLeft' || ev.key === 'ArrowDown') delta = -step;
        else if (ev.key === 'ArrowRight' || ev.key === 'ArrowUp') delta = step;
        else if (ev.key === 'PageDown') delta = -2.0;
        else if (ev.key === 'PageUp') delta = 2.0;
        else if (ev.key === 'Home') absolute = which === 'start' ? 0 : Math.min(dur, startSec + 2.5);
        else if (ev.key === 'End') absolute = which === 'start' ? Math.max(0, endSec - 2.5) : dur;
        else return;
        ev.preventDefault();
        let ns = startSec;
        let ne = endSec;
        if (which === 'start') {
          ns = absolute !== null ? absolute : startSec + delta;
          ns = Math.max(0, Math.min(endSec - 2.5, ns));
        } else {
          ne = absolute !== null ? absolute : endSec + delta;
          ne = Math.min(dur, Math.max(startSec + 2.5, ne));
        }
        sInp.value = String(Number(ns.toFixed(1)));
        eInp.value = String(Number(ne.toFixed(1)));
        setMelodyRangeError('');
        drawMelodyWaveform();
      });
    };
    bindHandleKeys(byId('melodyStartHandle'), 'start');
    bindHandleKeys(byId('melodyEndHandle'), 'end');
  }
  setupMelodyWaveformDrag();

  function setMelodyBusy(busy) {
    const c1 = byId('melodyCancelBtn');
    const c2 = byId('melodyFileCancelBtn');
    if (c1) c1.hidden = !busy;
    if (c2) c2.hidden = !busy;
  }

  function cancelActiveMelodySearch() {
    const sid = activeMelodySearchId;
    if (!activeMelodyAbort && !sid) return;
    if (activeMelodyAbort) {
      try { activeMelodyAbort.abort(); } catch {}
      activeMelodyAbort = null;
    }
    activeMelodySearchId = '';
    if (sid) {
      fetch('/api/recognize-melody/cancel', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ search_id: sid }),
      }).catch(() => {});
    }
    setMelodyBusy(false);
    setActionFeedback('Поиск отменён', 'warn');
  }

  function switchMelodyTaskTab(task) {
    melodyTaskMode = task === 'recording' ? 'recording' : 'composition';
    byId('melodyTaskRecording')?.classList.toggle('active', melodyTaskMode === 'recording');
    byId('melodyTaskRecording')?.setAttribute('aria-selected', String(melodyTaskMode === 'recording'));
    byId('melodyTaskComposition')?.classList.toggle('active', melodyTaskMode === 'composition');
    byId('melodyTaskComposition')?.setAttribute('aria-selected', String(melodyTaskMode === 'composition'));
    updateMelodyPreHint();
  }

  function fmtDurSec(sec) {
    const s = Math.max(0, Math.round(Number(sec) || 0));
    const m = Math.floor(s / 60);
    const rem = s % 60;
    return m > 0 ? `${m}:${String(rem).padStart(2, '0')} (${s} с)` : `${s} с`;
  }

  function setMelodyRangeError(msg) {
    const el = byId('melodyRangeError');
    if (!el) return;
    el.hidden = !msg;
    el.textContent = msg || '';
  }

  function syncMelodyBufferScale(availSec, maxBufSec = 30) {
    const avail = Math.max(0, Math.min(30, Number(availSec) || 0));
    const cap = Math.max(1, Math.min(30, Math.floor(avail * 10) / 10));
    const infoEl = byId('melodyBufferInfo');
    const quickBtn = byId('melodyRunBufferBtn');
    const selectAllBtn = byId('melodySelectAllBtn');
    const sInp = byId('melodyStartSec');
    const eInp = byId('melodyEndSec');
    if (infoEl) {
      infoEl.textContent = avail >= 2.5
        ? `В буфере доступно ${avail.toFixed(1)} с (до ${Math.min(30, maxBufSec)} с). Отсчёт 0 с — начало накопленного буфера, ${avail.toFixed(1)} с — текущий момент.`
        : `В буфере пока ${avail.toFixed(1)} с — нужно минимум 3 с звука. Отсчёт 0 с — начало накопленного буфера.`;
    }
    if (quickBtn) {
      quickBtn.disabled = avail < 2.5;
      quickBtn.textContent = avail >= 2.5
        ? (melodyTaskMode === 'recording' ? 'Найти запись по выделению' : 'Найти по выделению')
        : 'Найти по выделению (мало звука)';
    }
    if (selectAllBtn) selectAllBtn.disabled = melodySourceTab === 'buffer' ? avail < 2.5 : !selectedMelodyFile;
    if (sInp) sInp.max = String(Math.max(1, Math.ceil(cap)));
    if (eInp) eInp.max = String(Math.max(1, Math.ceil(cap)));
  }

  function validateMelodyRange(rawStart, rawEnd, maxDur) {
    const startStr = String(rawStart ?? '').trim();
    const endStr = String(rawEnd ?? '').trim();
    const startSec = startStr === '' ? 0 : Number(startStr);
    if (!Number.isFinite(startSec) || startSec < 0) {
      return { error: 'Укажите корректное время «От» (0 или больше).' };
    }
    let endSec = null;
    if (endStr !== '') {
      endSec = Number(endStr);
      if (!Number.isFinite(endSec) || endSec <= startSec) {
        return { error: 'Время «До» должно быть строго больше времени «От».' };
      }
      if (endSec - startSec < 2.5) {
        return { error: 'Выбранный участок слишком короткий — укажите минимум 2.5 секунды.' };
      }
    }
    if (maxDur > 0) {
      if (startSec >= Math.max(0, maxDur - 2.0)) {
        return { error: `Время «От» (${startSec} с) выходит за доступную длительность (${maxDur.toFixed(1)} с).` };
      }
      const effEnd = endSec !== null ? Math.min(endSec, maxDur) : maxDur;
      if (effEnd - startSec < 2.5) {
        return { error: `На участке остаётся меньше 2.5 с (доступно ${maxDur.toFixed(1)} с).` };
      }
    }
    return { startSec, endSec, error: '' };
  }

  function switchMelodySourceTab(tab) {
    stopMelodyPreview();
    melodySourceTab = tab === 'file' ? 'file' : 'buffer';
    const isBuf = melodySourceTab !== 'file';
    byId('melodyTabBuffer')?.classList.toggle('active', isBuf);
    byId('melodyTabBuffer')?.setAttribute('aria-selected', String(isBuf));
    byId('melodyTabFile')?.classList.toggle('active', !isBuf);
    byId('melodyTabFile')?.setAttribute('aria-selected', String(!isBuf));
    const bp = byId('melodyBufPane');
    const fp = byId('melodyFilePane');
    const refBtn = byId('melodyRefreshWaveBtn');
    const selAllBtn = byId('melodySelectAllBtn');
    if (bp) bp.hidden = !isBuf;
    if (fp) fp.hidden = isBuf;
    if (refBtn) refBtn.hidden = !isBuf;
    if (selAllBtn) {
      selAllBtn.textContent = isBuf
        ? tr('melody.select_all', null, 'Выбрать весь буфер')
        : tr('melody.select_all_file', null, 'Выбрать весь файл');
    }
    setMelodyRangeError('');
    if (isBuf) loadBufferWaveform();
    else { drawMelodyWaveform(); updateMelodySnapshotStatus(); }
  }

  function renderMelodyDiagnostics(data) {
    const stagesHost = byId('melodyStagesBar');
    const tipBox = byId('melodyTipBox');
    if (stagesHost) {
      const st = Array.isArray(data?.stages) ? data.stages : [];
      stagesHost.hidden = st.length === 0;
      stagesHost.replaceChildren(...st.map((item) => {
        const cls = item.status === 'hit' ? 'is-hit' : (item.status === 'candidate' ? 'is-candidate' : (item.status === 'blocked' || item.status === 'hint_needed' ? 'is-warn' : ''));
        const prefix = item.status === 'hit' ? '✓ ' : (item.status === 'candidate' ? '≈ ' : (item.status === 'blocked' ? '🔒 ' : '· '));
        return element('span', 'melody-stage-pill ' + cls, prefix + (item.label || item.id));
      }));
    }
    if (tipBox) {
      tipBox.hidden = !data?.tip;
      tipBox.textContent = data?.tip || '';
    }
    const libCta = byId('melodyLibraryCta');
    if (libCta) {
      const libCount = Number(lastStateData?.library_status?.indexed ?? lastStateData?.engines?.local?.library ?? 0);
      const localOnly = Boolean(byId('melodyLocalOnlyCheck')?.checked || lastStateData?.offline_mode);
      const noHit = !data?.matched && (!Array.isArray(data?.candidates) || data.candidates.length === 0);
      libCta.hidden = !(libCount === 0 && (localOnly || noHit));
    }
  }

  async function runMelodySearchBuffer(useCustomRange = false) {
    setMelodyRangeError('');
    if (!melodyBufSnapshotId) {
      await loadBufferWaveform(true);
    }
    const avail = melodyBufDuration > 0
      ? melodyBufDuration
      : Math.min(30, Number(lastStateData?.retroactive_seconds || 0));
    let startSec = 0;
    let endSec = null;
    if (useCustomRange) {
      const checked = validateMelodyRange(byId('melodyStartSec')?.value, byId('melodyEndSec')?.value, avail);
      if (checked.error) {
        setMelodyRangeError(checked.error);
        setActionFeedback(checked.error, 'warn');
        return;
      }
      startSec = checked.startSec;
      endSec = checked.endSec;
    }
    const btn = byId('melodyRunBufferBtn');
    if (btn) btn.disabled = true;
    const hint = (byId('melodyHintInput')?.value || '').trim();
    const localOnly = Boolean(byId('melodyLocalOnlyCheck')?.checked);
    cancelActiveMelodySearch();
    const ctrl = new AbortController();
    const searchId = 'ms_' + Date.now() + '_' + Math.random().toString(36).slice(2, 8);
    activeMelodyAbort = ctrl;
    activeMelodySearchId = searchId;
    setMelodyBusy(true);
    setActionFeedback(
      melodyTaskMode === 'recording'
        ? 'Ищем точную запись в выбранном участке буфера…'
        : (localOnly ? 'Ищем мелодию в локальной библиотеке…' : 'Глубокий поиск кавера/мелодии (онлайн + локально)…'),
      'working',
    );
    try {
      const headers = { 'Content-Type': 'application/json' };
      if (uiSessionToken) headers['X-HearShape-Token'] = uiSessionToken;
      const resp = await fetch('/api/recognize-melody', {
        method: 'POST', headers,
        signal: ctrl.signal,
        body: JSON.stringify({
          start_sec: startSec,
          end_sec: endSec,
          hint,
          mode: localOnly ? 'local_only' : 'hybrid',
          task: melodyTaskMode,
          snapshot_id: melodyBufSnapshotId || undefined,
          search_id: searchId,
        }),
      });
      const data = await resp.json().catch(() => ({}));
      if (data.cancelled) {
        setActionFeedback('Поиск отменён', 'warn');
        return;
      }
      renderMelodyDiagnostics(data);
      if (!resp.ok) {
        const msg = data.message || 'Не удалось выполнить поиск по мелодии';
        setMelodyRangeError(resp.status === 400 ? msg : '');
        setActionFeedback(msg, 'warn');
      } else if (data.match) {
        renderLookupResult(data.lookup || data.match);
        setActionFeedback(`${tr('lookup.manual_label', null, 'Результат ручного поиска')} (${data.match_label}): ${keepName(data.match.artist, data.match.title)}`, 'success');
      } else if (data.lookup) {
        renderLookupResult(data.lookup);
        setActionFeedback(`${tr('lookup.manual_label', null, 'Результат ручного поиска')}: ${data.match_label || 'Есть похожие варианты'}`, 'warn');
      } else {
        const extra = (confirmedConfig.offline_mode || byId('melodyLocalOnlyCheck')?.checked)
          ? (' ' + tr('lookup.local_empty_next', null, 'В режиме «Только локально» незнакомые треки не ищутся в сети — добавьте папку музыки в Настройках или включите онлайн-распознавание.'))
          : '';
        setActionFeedback((data.match_label || 'Совпадений по мелодии не найдено') + extra, 'warn');
      }
    } catch (err) {
      // An abort comes from cancelActiveMelodySearch, which has already said so.
      if (err?.name !== 'AbortError') setActionFeedback('Ошибка связи с сервером при поиске по мелодии', 'error');
    } finally {
      byId('actionFeedback').scrollIntoView({ block: 'nearest' });
      if (activeMelodyAbort === ctrl) activeMelodyAbort = null;
      if (activeMelodySearchId === searchId) activeMelodySearchId = '';
      if (!activeMelodySearchId) setMelodyBusy(false);
      syncMelodyBufferScale(Number(lastStateData?.retroactive_seconds || 0), Number(lastStateData?.buffer_max_seconds || 30));
    }
  }

  function loadMelodyFileMetadata(file) {
    selectedMelodyFile = file || null;
    selectedMelodyFileDuration = 0;
    const infoEl = byId('melodyFileInfo');
    const sInp = byId('melodyFileStartSec');
    const eInp = byId('melodyFileEndSec');
    const runBtn = byId('melodyAnalyzeFileBtn');
    setMelodyRangeError('');
    if (!file) {
      if (infoEl) infoEl.textContent = 'Выберите аудиофайл — длительность определится автоматически (отсчёт 0 с — начало файла).';
      if (sInp) { sInp.value = '0'; sInp.disabled = true; }
      if (eInp) { eInp.value = ''; eInp.disabled = true; }
      if (runBtn) runBtn.disabled = true;
      return;
    }
    if (sInp) { sInp.value = '0'; sInp.disabled = false; }
    if (eInp) { eInp.value = ''; eInp.disabled = false; }
    if (runBtn) runBtn.disabled = false;
    if (infoEl) infoEl.textContent = `Файл: «${file.name}» · определяем длительность… (отсчёт 0 с — начало файла)`;
    try {
      const url = URL.createObjectURL(file);
      const probe = new Audio();
      probe.preload = 'metadata';
      const cleanup = () => { try { URL.revokeObjectURL(url); } catch {} };
      probe.onloadedmetadata = () => {
        const dur = Number(probe.duration);
        if (Number.isFinite(dur) && dur > 0) {
          selectedMelodyFileDuration = dur;
          const cap = Math.max(1, Math.ceil(dur));
          if (sInp) sInp.max = String(cap);
          if (eInp) eInp.max = String(cap);
          if (infoEl) infoEl.textContent = `Файл: «${file.name}» · длительность ${fmtDurSec(dur)} (отсчёт 0 с — начало файла)`;
          drawMelodyWaveform();
        } else if (infoEl) {
          infoEl.textContent = `Файл: «${file.name}» (отсчёт 0 с — начало файла)`;
        }
        cleanup();
      };
      probe.onerror = () => {
        if (infoEl) infoEl.textContent = `Файл: «${file.name}» (отсчёт 0 с — начало файла)`;
        cleanup();
      };
      probe.src = url;
    } catch {
      if (infoEl) infoEl.textContent = `Файл: «${file.name}» (отсчёт 0 с — начало файла)`;
    }
    decodeFileWaveform(file);
  }

  async function runMelodySearchFile(file) {
    const targetFile = file || selectedMelodyFile;
    if (!targetFile) return;
    setMelodyRangeError('');
    const checked = validateMelodyRange(
      byId('melodyFileStartSec')?.value,
      byId('melodyFileEndSec')?.value,
      selectedMelodyFileDuration,
    );
    if (checked.error) {
      setMelodyRangeError(checked.error);
      setActionFeedback(checked.error, 'warn');
      return;
    }
    const runBtn = byId('melodyAnalyzeFileBtn');
    if (runBtn) runBtn.disabled = true;
    const hint = (byId('melodyHintInput')?.value || '').trim();
    const localOnly = Boolean(byId('melodyLocalOnlyCheck')?.checked);
    cancelActiveMelodySearch();
    const ctrl = new AbortController();
    const searchId = 'ms_' + Date.now() + '_' + Math.random().toString(36).slice(2, 8);
    activeMelodyAbort = ctrl;
    activeMelodySearchId = searchId;
    setMelodyBusy(true);
    setActionFeedback(
      melodyTaskMode === 'recording'
        ? 'Ищем точную запись в файле «' + targetFile.name + '»…'
        : 'Глубокий анализ мелодии файла «' + targetFile.name + '»…',
      'working',
    );
    try {
      const headers = {
        'Content-Type': 'application/octet-stream',
        'X-Filename': encodeURIComponent(targetFile.name),
        'X-Start-Sec': String(checked.startSec),
        'X-Melody-Hint': encodeURIComponent(hint),
        'X-Melody-Mode': localOnly ? 'local_only' : 'hybrid',
        'X-Melody-Task': melodyTaskMode,
        'X-Search-Id': searchId,
      };
      if (uiSessionToken) headers['X-HearShape-Token'] = uiSessionToken;
      if (checked.endSec !== null) headers['X-End-Sec'] = String(checked.endSec);
      const resp = await fetch('/api/recognize-melody', {
        method: 'POST',
        headers,
        signal: ctrl.signal,
        body: await targetFile.arrayBuffer(),
      });
      const data = await resp.json().catch(() => ({}));
      if (data.cancelled) {
        setActionFeedback('Поиск отменён', 'warn');
        return;
      }
      renderMelodyDiagnostics(data);
      if (!resp.ok) {
        const msg = data.message || 'Не удалось проанализировать файл';
        setMelodyRangeError(resp.status === 400 ? msg : '');
        setActionFeedback(msg, 'error');
      } else if (data.match) {
        renderLookupResult(data.lookup || data.match);
        setActionFeedback(`${tr('lookup.manual_label', null, 'Результат ручного поиска')} (${data.match_label}): ${keepName(data.match.artist, data.match.title)}`, 'success');
      } else if (data.lookup) {
        renderLookupResult(data.lookup);
        setActionFeedback(`${tr('lookup.manual_label', null, 'Результат ручного поиска')}: ${data.match_label || 'Есть похожие варианты'}`, 'warn');
      } else {
        const extra = (confirmedConfig.offline_mode || byId('melodyLocalOnlyCheck')?.checked)
          ? (' ' + tr('lookup.local_empty_next', null, 'В режиме «Только локально» незнакомые треки не ищутся в сети — добавьте папку музыки в Настройках или включите онлайн-распознавание.'))
          : '';
        setActionFeedback((data.match_label || 'Совпадений по мелодии не найдено') + extra, 'warn');
      }
    } catch (err) {
      if (err?.name !== 'AbortError') setActionFeedback('Ошибка связи при анализе мелодии файла', 'error');
    } finally {
      byId('actionFeedback').scrollIntoView({ block: 'nearest' });
      if (activeMelodyAbort === ctrl) activeMelodyAbort = null;
      if (activeMelodySearchId === searchId) activeMelodySearchId = '';
      if (!activeMelodySearchId) setMelodyBusy(false);
      if (runBtn) runBtn.disabled = !selectedMelodyFile;
    }
  }

  byId('melodySearchBtn')?.addEventListener('click', () => {
    const dr = byId('melodyDrawer');
    if (!dr) return;
    dr.hidden = !dr.hidden;
    byId('melodySearchBtn').setAttribute('aria-expanded', String(!dr.hidden));
    if (!dr.hidden) {
      dr.scrollIntoView({ behavior: viz?.reduced ? 'auto' : 'smooth', block: 'nearest' });
      syncMelodyBufferScale(Number(lastStateData?.retroactive_seconds || 0), Number(lastStateData?.buffer_max_seconds || 30));
      updateMelodyPreHint();
      if (melodySourceTab === 'buffer') loadBufferWaveform();
      else drawMelodyWaveform();
    } else {
      stopMelodyPreview();
    }
  });
  byId('melodyTabBuffer')?.addEventListener('click', () => switchMelodySourceTab('buffer'));
  byId('melodyTabFile')?.addEventListener('click', () => switchMelodySourceTab('file'));
  byId('melodyTaskRecording')?.addEventListener('click', () => switchMelodyTaskTab('recording'));
  byId('melodyTaskComposition')?.addEventListener('click', () => switchMelodyTaskTab('composition'));
  byId('melodyLocalOnlyCheck')?.addEventListener('change', updateMelodyPreHint);
  byId('melodySelectAllBtn')?.addEventListener('click', () => {
    const isFile = melodySourceTab === 'file';
    const sInp = byId(isFile ? 'melodyFileStartSec' : 'melodyStartSec');
    const eInp = byId(isFile ? 'melodyFileEndSec' : 'melodyEndSec');
    if (sInp) sInp.value = '0';
    if (eInp) eInp.value = '';
    setMelodyRangeError('');
    drawMelodyWaveform();
  });
  byId('melodyRefreshWaveBtn')?.addEventListener('click', () => loadBufferWaveform(true));
  byId('melodyPlaySliceBtn')?.addEventListener('click', toggleMelodySlicePreview);
  byId('melodyCancelBtn')?.addEventListener('click', cancelActiveMelodySearch);
  byId('melodyFileCancelBtn')?.addEventListener('click', cancelActiveMelodySearch);
  for (const id of ['melodyStartSec', 'melodyEndSec', 'melodyFileStartSec', 'melodyFileEndSec']) {
    byId(id)?.addEventListener('input', () => drawMelodyWaveform());
  }
  byId('melodyRunBufferBtn')?.addEventListener('click', () => runMelodySearchBuffer(true));
  byId('melodyRunFileBtn')?.addEventListener('click', () => byId('melodyFileInput')?.click());
  byId('melodyAnalyzeFileBtn')?.addEventListener('click', () => runMelodySearchFile(selectedMelodyFile));
  byId('melodyFileInput')?.addEventListener('change', (e) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (file) {
      switchMelodySourceTab('file');
      loadMelodyFileMetadata(file);
    }
  });
  byId('copyHistoryBtn')?.addEventListener('click', () => {
    const items = lastStateData?.history || [];
    if (!items.length) return;
    const lines = items.map((s, i) => `${i + 1}. ${s.artist || '—'} — ${s.title || '—'}${s.time ? ' [' + s.time + ']' : ''}`);
    copyTextWithFeedback(lines.join('\n'), byId('copyHistoryBtn'), 'Скопировать список');
  });
  // A language change rewrites button labels, so a pending confirmation would be invisible.
  function cancelPendingConfirms() {
    for (const id of ['clearCacheBtn', 'clearHistoryBtn', 'deleteCollectionBtn']) {
      const btn = byId(id);
      if (!btn) continue;
      clearTimeout(btn._confirmTimer);
      delete btn.dataset.confirmPending;
    }
    resetImportOverwriteConfirm();
  }

  function bindTwoStepDanger(btn, confirmLabel, onConfirm) {
    if (!btn) return;
    btn.addEventListener('click', () => {
      if (btn.dataset.confirmPending !== '1') {
        btn.dataset.confirmPending = '1';
        btn.dataset.origLabel = btn.textContent;
        btn.textContent = confirmLabel;
        clearTimeout(btn._confirmTimer);
        btn._confirmTimer = setTimeout(() => {
          delete btn.dataset.confirmPending;
          if (btn.dataset.origLabel) btn.textContent = btn.dataset.origLabel;
        }, 3800);
        return;
      }
      clearTimeout(btn._confirmTimer);
      delete btn.dataset.confirmPending;
      if (btn.dataset.origLabel) btn.textContent = btn.dataset.origLabel;
      onConfirm();
    });
  }

  byId('resetMutedBtn').addEventListener('click', () => sendCorrection({ action: 'unmute_all' }));
  bindTwoStepDanger(byId('clearCacheBtn'), 'Точно очистить кэш?', () => sendCorrection({ action: 'clear_cache' }));

  byId('identifyBtn').addEventListener('click', triggerIdentify);
  byId('retroBtn').addEventListener('click', triggerRetroactive);
  byId('uploadBtn').addEventListener('click', () => byId('fileInput').click());
  byId('fileInput').addEventListener('change', (e) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (file) recognizeUploadedFile(file);
  });
  byId('modeSelect').addEventListener('change', (e) => {
    const prev = confirmedConfig.mode;
    updateConfig({ mode: e.target.value }, {
      feedbackId: 'modeFeedback',
      onRevert: () => { e.target.value = prev; },
    });
  });
  byId('rescueSelect').addEventListener('change', (e) => {
    const prev = confirmedConfig.rescue_mode;
    updateConfig({ rescue_mode: e.target.value }, {
      feedbackId: 'rescueFeedback',
      onRevert: () => { e.target.value = prev; },
    });
  });
  byId('deviceSelect').addEventListener('change', (e) => {
    const prev = confirmedConfig.device;
    updateConfig({ device: e.target.value }, {
      feedbackId: 'deviceFeedback',
      okText: 'Источник звука переключён',
      onRevert: () => { e.target.value = prev; },
    });
  });
  byId('historySearch').addEventListener('input', (e) => {
    historySearchQuery = e.target.value || '';
    updateHistory(lastStateData?.history || []);
  });
  bindTwoStepDanger(byId('clearHistoryBtn'), 'Точно очистить сеанс?', async () => {
    try {
      const resp = await fetch('/api/history/clear', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ scope: 'session' }),
      });
      if (!resp.ok) {
        setActionFeedback('Не удалось очистить историю сеанса', 'error');
        return;
      }
      setActionFeedback('История текущего сеанса очищена', 'success');
    } catch {
      setActionFeedback('Ошибка связи при очистке истории', 'error');
    }
  });
  byId('deleteArchiveBtn')?.addEventListener('click', () => {
    const cbox = byId('archiveConfirmBox');
    if (cbox) {
      cbox.hidden = false;
      byId('confirmDeleteArchiveBtn')?.focus();
    }
  });
  byId('cancelDeleteArchiveBtn')?.addEventListener('click', () => {
    const cbox = byId('archiveConfirmBox');
    if (cbox) cbox.hidden = true;
  });
  byId('confirmDeleteArchiveBtn')?.addEventListener('click', async () => {
    const cbox = byId('archiveConfirmBox');
    if (cbox) cbox.hidden = true;
    const menu = byId('archiveDangerMenu');
    if (menu) menu.open = false;
    try {
      const resp = await fetch('/api/history/clear', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ scope: 'archive' }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok || data.has_saved_archive) {
        setActionFeedback(data.message || 'Не удалось удалить архив истории с диска', 'error');
      } else if (data.archive_deleted) {
        setActionFeedback('Сохранённый архив истории (history_archive.json) удалён с диска; текущий сеанс не изменён', 'success');
      } else {
        setActionFeedback('Сохранённый архив отсутствует', 'warn');
      }
    } catch {
      setActionFeedback('Ошибка связи при удалении архива', 'error');
    }
  });
  byId('copyBtn').addEventListener('click', () => {
    if (!currentSong) return;
    copyTextWithFeedback(currentSong.artist + ' - ' + currentSong.title, byId('copyBtn'), 'Копировать');
  });
  byId('forgetTrackBtn').addEventListener('click', async () => {
    if (!currentSong) return;
    await sendCorrection({ action: 'forget_track', title: currentSong.title, artist: currentSong.artist });
    triggerIdentify();
  });
  byId('refreshLogsBtn').addEventListener('click', fetchDebugLogs);
  byId('shutdownButton').addEventListener('click', shutdownServer);

  const dropZone = byId('nowPlaying');
  dropZone.addEventListener('dragover', (e) => { e.preventDefault(); dropZone.classList.add('dragover'); });
  dropZone.addEventListener('dragleave', () => dropZone.classList.remove('dragover'));
  dropZone.addEventListener('drop', (e) => {
    e.preventDefault();
    dropZone.classList.remove('dragover');
    const file = e.dataTransfer?.files?.[0];
    if (file) recognizeUploadedFile(file);
  });
  // A file dropped beside the drop zone would make the browser leave the page and open it.
  function blockStrayFileDrop(e) {
    if (!Array.from(e.dataTransfer?.types || []).includes('Files')) return;
    if (e.target?.closest?.('input[type="file"]')) return;
    e.preventDefault();
  }
  window.addEventListener('dragover', blockStrayFileDrop);
  window.addEventListener('drop', blockStrayFileDrop);

  // R starts recognition. Ctrl+R, a held key, a text field and the setup wizard do not.
  function isIdentifyHotkey(e) {
    if (e.ctrlKey || e.metaKey || e.altKey || e.repeat) return false;
    if (document.body.classList.contains('wizard-open')) return false;
    if (e.target?.closest?.('input, select, textarea, [contenteditable]')) return false;
    return e.key === 'r' || e.key === 'R' || e.key === 'к' || e.key === 'К';
  }
  // Escape leaves the settings page, unless a field, a list or a dialog needs the key itself.
  function isSettingsEscape(e) {
    if (e.key !== 'Escape' || e.defaultPrevented) return false;
    if (!byId('settingsPanel').classList.contains('open')) return false;
    if (document.body.classList.contains('wizard-open')) return false;
    return !e.target?.closest?.('input, select, textarea, [contenteditable], [role="dialog"], dialog');
  }
  document.addEventListener('keydown', (e) => {
    if (isIdentifyHotkey(e)) triggerIdentify();
    else if (isSettingsEscape(e)) {
      setSettingsOpen(false);
      byId('settingsBtn').focus();
    }
  });

  const resumePanelPreviewBtn = byId('resumePanelPreviewBtn');
  const orbPreviewHideBtn = byId('orbPreviewHideBtn');
  function setPanelPreviewDisabled(nextDisabled) {
    if (!visualControls?.config?.visual) return;
    visualControls.config.visual.disablePanelPreview = Boolean(nextDisabled);
    visualControls.syncControls?.();
    visualControls.syncPanelPreviewState?.();
    visualControls.changed?.('visual', true);
  }
  if (resumePanelPreviewBtn && visualControls) {
    resumePanelPreviewBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      setPanelPreviewDisabled(false);
    });
  }
  if (orbPreviewHideBtn && visualControls) {
    orbPreviewHideBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      const currentlyDisabled = Boolean(visualControls.config?.visual?.disablePanelPreview);
      setPanelPreviewDisabled(!currentlyDisabled);
    });
  }

  // Global vertical drag-to-scrub on ALL <input type="number"> across the app
  // Hold LMB and drag up/down to scrub (Shift = 5x, Alt = 0.2x); plain click focuses & types normally.
  document.addEventListener('pointerdown', (e) => {
    if (e.button !== 0) return;
    const input = e.target?.closest?.('input[type="number"]');
    if (!input || input.disabled || input.readOnly) return;
    const rect = input.getBoundingClientRect();
    if (e.clientX >= rect.right - 18) return; // keep native spin arrows clickable
    const startY = e.clientY;
    const startVal = Number.isFinite(input.valueAsNumber) ? input.valueAsNumber : (Number(input.value) || 0);
    const rawStep = parseFloat(input.step);
    const baseStep = Number.isFinite(rawStep) && rawStep > 0 ? rawStep : 1;
    const min = input.min !== '' && Number.isFinite(Number(input.min)) ? Number(input.min) : -Infinity;
    const max = input.max !== '' && Number.isFinite(Number(input.max)) ? Number(input.max) : Infinity;
    const decimals = (String(baseStep).split('.')[1] || '').length;
    let dragging = false;
    let lastVal = startVal;
    const onMove = (ev) => {
      const dy = startY - ev.clientY;
      if (!dragging && Math.abs(dy) < 4) return;
      if (!dragging) {
        dragging = true;
        input.classList.add('is-scrubbing');
        document.body.style.cursor = 'ns-resize';
        input.blur();
      }
      ev.preventDefault();
      const mult = ev.shiftKey ? 5 : (ev.altKey ? 0.2 : 1);
      const steps = Math.round(dy / 4);
      let next = Math.min(max, Math.max(min, startVal + steps * baseStep * mult));
      next = Number(next.toFixed(Math.min(4, decimals + (ev.altKey ? 1 : 0))));
      if (next === lastVal) return;
      lastVal = next;
      input.value = String(next);
      input.dispatchEvent(new Event('input', { bubbles: true }));
      input.dispatchEvent(new Event('change', { bubbles: true }));
    };
    const onUp = () => {
      window.removeEventListener('pointermove', onMove, true);
      window.removeEventListener('pointerup', onUp, true);
      window.removeEventListener('pointercancel', onUp, true);
      if (dragging) {
        input.classList.remove('is-scrubbing');
        document.body.style.cursor = '';
        setTimeout(() => { input.blur(); }, 0);
      }
    };
    window.addEventListener('pointermove', onMove, true);
    window.addEventListener('pointerup', onUp, true);
    window.addEventListener('pointercancel', onUp, true);
  });

  // Local Music Library management in Settings & empty melody results
  function syncGpuUi(gpu, offline) {
    const row = byId('gpuRow');
    if (!row) return;
    // Only for computers where it can work: an NVIDIA card and Whisper.
    row.hidden = !gpu?.available;
    if (row.hidden) return;
    let key;
    if (gpu.downloading) key = 'loading';
    else if (!gpu.installed) key = gpu.error ? `error_${gpu.error}` : 'off';
    else if (gpu.choice === 'cpu') key = 'cpu_chosen';
    else if (gpu.checking) key = 'checking';
    else key = { cuda: 'on', cpu: 'failed' }[gpu.active] || 'ready';
    byId('gpuStatusText').textContent = tr(`settings.gpu.${key}`, { percent: gpu.percent });
    byId('gpuNote').hidden = gpu.installed;
    const select = byId('whisperDeviceSelect');
    select.hidden = !gpu.installed;
    if (select.value !== gpu.choice) select.value = gpu.choice;
    const download = byId('gpuDownloadBtn');
    download.hidden = gpu.installed || gpu.downloading;
    download.disabled = offline;
    byId('gpuCancelBtn').hidden = !gpu.downloading;
  }

  function syncLibraryUi(data) {
    const inp = byId('libraryDirInput');
    const stEl = byId('libraryStatusText');
    const scanBtn = byId('libraryScanBtn');
    const cta = byId('melodyLibraryCta');
    const st = data?.library_status || {};
    const libPath = String(st.path || data?.library_dir || '').trim();
    const indexed = Number(st.indexed ?? data?.engines?.local?.library ?? 0);
    const indexing = Boolean(st.indexing);
    if (inp && document.activeElement !== inp && libPath) {
      inp.value = libPath;
    }
    if (stEl) {
      if (indexing) {
        stEl.textContent = tr('settings.library.scanning', { path: libPath }, `Сканирование папки ${libPath || ''}…`);
      } else if (st.error) {
        stEl.textContent = tr('settings.library.error', { error: st.error }, `Ошибка сканирования: ${st.error}`);
      } else if (libPath) {
        stEl.textContent = tr('settings.library.indexed_path', { path: libPath, count: indexed }, `Папка: ${libPath} · Проиндексировано треков: ${indexed}`);
      } else if (indexed > 0) {
        stEl.textContent = tr('settings.library.indexed_ready', { count: indexed }, `Локальная библиотека готова · Проиндексировано треков: ${indexed}`);
      } else {
        stEl.textContent = tr('settings.library.empty', null, 'Папка не выбрана — добавьте папку с аудиофайлами для мгновенного офлайн-поиска');
      }
    }
    if (scanBtn) scanBtn.disabled = indexing;
    if (cta && indexed > 0) cta.hidden = true;
  }

  async function scanLocalLibraryPath(rawPath) {
    const path = String(rawPath || '').trim();
    if (!path) {
      setCfgFeedback('libraryFeedback', tr('settings.library.enter_path', null, 'Укажите путь к папке с музыкой'), 'error');
      return;
    }
    setCfgFeedback('libraryFeedback', tr('settings.library.starting', null, 'Запускаем сканирование библиотеки…'), 'ok');
    try {
      const resp = await fetch('/api/library/index', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path }),
      });
      const res = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        setCfgFeedback('libraryFeedback', res.message || tr('settings.library.failed', null, 'Не удалось проиндексировать папку'), 'error');
        return;
      }
      setCfgFeedback('libraryFeedback', tr('settings.library.started', null, 'Индексация запущена — счётчик обновится автоматически'), 'success');
      if (res.library_status) syncLibraryUi({ library_status: res.library_status });
    } catch {
      setCfgFeedback('libraryFeedback', tr('settings.library.conn_err', null, 'Ошибка связи с сервером'), 'error');
    }
  }

  async function pickAndScanLocalLibrary({ openSettingsOnFallback = false } = {}) {
    try {
      const resp = await fetch('/api/library/pick-folder', { method: 'POST' });
      const res = await resp.json().catch(() => ({}));
      if (resp.ok && res.path) {
        const inp = byId('libraryDirInput');
        if (inp) inp.value = res.path;
        await scanLocalLibraryPath(res.path);
        return;
      }
      if (resp.status === 501 || res.supported === false) {
        if (openSettingsOnFallback) setSettingsOpen(true, 'audio');
        const inp = byId('libraryDirInput');
        if (inp) { inp.focus(); inp.scrollIntoView({ behavior: 'smooth', block: 'center' }); }
        setCfgFeedback('libraryFeedback', tr('settings.library.manual_hint', null, 'Введите путь к папке вручную и нажмите «Пересканировать»'), 'warn');
      }
    } catch {
      setCfgFeedback('libraryFeedback', tr('settings.library.pick_err', null, 'Не удалось открыть диалог выбора папки'), 'error');
    }
  }

  byId('libraryPickBtn')?.addEventListener('click', () => pickAndScanLocalLibrary());
  byId('libraryScanBtn')?.addEventListener('click', () => {
    const val = byId('libraryDirInput')?.value || lastStateData?.library_dir || '';
    scanLocalLibraryPath(val);
  });
  byId('libraryDirInput')?.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      scanLocalLibraryPath(e.target.value);
    }
  });
  byId('melodyAddLibraryBtn')?.addEventListener('click', () => pickAndScanLocalLibrary({ openSettingsOnFallback: true }));
  // Scan progress and errors are reported in Settings, so show that screen before picking.
  byId('emptyAddFolderBtn').addEventListener('click', () => {
    setSettingsOpen(true, 'audio');
    byId('localLibrarySettingsRow').scrollIntoView({ block: 'center' });
    pickAndScanLocalLibrary();
  });
  byId('emptyEnableOnlineBtn').addEventListener('click', async () => {
    const payload = { offline_mode: false };
    // Until setup is marked complete the server stays local, whatever offline_mode says.
    if (lastStateData?.setup_completed === false) payload.setup_completed = true;
    const ok = await updateConfig(payload, { feedbackId: 'emptyCatalogFeedback' });
    if (ok) byId('emptyCatalogHint').hidden = true;
  });

  // Full Backup (Standard) & Selective Settings Export/Import (Pro)
  let pendingSettingsImportData = null;
  function settingsPartLabel(part) {
    const fb = {
      visual: 'Стиль сферы и графика',
      effects: 'Слои эффектов и частиц',
      overlay: 'Настройки и макет OBS',
      themes: 'Темы OBS',
      presets: 'Пресеты сферы',
      widget: 'Виджет и обои',
      app_prefs: 'Настройки приложения',
      collections: 'Локальные подборки',
    };
    return tr('settings.backup_full.part.' + part, null, fb[part] || part);
  }
  function triggerSettingsDownload(parts) {
    const url = parts && parts.length
      ? '/api/settings/export?parts=' + encodeURIComponent(parts.join(','))
      : '/api/settings/export';
    const a = document.createElement('a');
    a.href = url;
    a.download = 'hearshape-settings.json';
    document.body.appendChild(a);
    a.click();
    a.remove();
    setCfgFeedback(
      'settingsTransferFeedback',
      tr('settings.backup_full.exported', { count: parts?.length || 8 }, `Экспортированы разделы (${parts?.length || 8}) без ключей и токенов`),
      'success',
    );
  }
  byId('settingsSelectAllBtn')?.addEventListener('click', () => {
    for (const cb of document.querySelectorAll('#settingsExportParts input[type="checkbox"]')) cb.checked = true;
  });
  byId('settingsSelectNoneBtn')?.addEventListener('click', () => {
    for (const cb of document.querySelectorAll('#settingsExportParts input[type="checkbox"]')) cb.checked = false;
  });
  byId('exportFullBackupBtn')?.addEventListener('click', () => triggerSettingsDownload(null));
  byId('exportSettingsBtn')?.addEventListener('click', () => {
    const parts = Array.from(document.querySelectorAll('#settingsExportParts input[type="checkbox"]:checked'))
      .map(cb => cb.dataset.settingsPart)
      .filter(Boolean);
    if (!parts.length) {
      setCfgFeedback('settingsTransferFeedback', tr('settings.backup_full.pick_export', null, 'Выберите хотя бы один раздел для экспорта'), 'error');
      return;
    }
    triggerSettingsDownload(parts);
  });
  byId('importSettingsBtn')?.addEventListener('click', () => byId('importSettingsInput')?.click());
  byId('importSettingsInput')?.addEventListener('change', async (e) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    try {
      const parsed = JSON.parse(await file.text());
      const resp = await fetch('/api/settings/import', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ bundle: parsed, preview_only: true }),
      });
      const res = await resp.json().catch(() => ({}));
      const availParts = Array.isArray(res.available_parts) ? res.available_parts : (Array.isArray(res.available) ? res.available : []);
      if (!resp.ok || !availParts.length) {
        setCfgFeedback('settingsTransferFeedback', res.message || tr('settings.backup_full.invalid_file', null, 'В файле нет разделов настроек HearShape'), 'error');
        return;
      }
      pendingSettingsImportData = parsed;
      const box = byId('settingsImportPreview');
      const host = byId('settingsImportParts');
      const counts = res.counts || {};
      if (host) {
        host.replaceChildren(...availParts.map((part) => {
          const lbl = document.createElement('label');
          const cb = document.createElement('input');
          cb.type = 'checkbox';
          cb.checked = true;
          cb.dataset.importPart = part;
          const cnt = counts[part] ? ` (${counts[part]})` : '';
          const sp = document.createElement('span');
          sp.textContent = settingsPartLabel(part) + cnt;
          lbl.append(cb, sp);
          return lbl;
        }));
      }
      if (box) box.hidden = false;
      setCfgFeedback('settingsTransferFeedback', tr('settings.backup_full.found', { count: availParts.length }, `Найдено разделов: ${availParts.length}. Подтвердите восстановление.`), 'ok');
    } catch {
      setCfgFeedback('settingsTransferFeedback', tr('settings.backup_full.read_err', null, 'Не удалось прочитать JSON-файл настроек'), 'error');
    }
  });
  byId('settingsImportCancelBtn')?.addEventListener('click', () => {
    pendingSettingsImportData = null;
    const box = byId('settingsImportPreview');
    if (box) box.hidden = true;
  });
  byId('settingsImportApplyBtn')?.addEventListener('click', async () => {
    if (!pendingSettingsImportData) return;
    const parts = Array.from(document.querySelectorAll('#settingsImportParts input[type="checkbox"]:checked'))
      .map(cb => cb.dataset.importPart)
      .filter(Boolean);
    if (!parts.length) {
      setCfgFeedback('settingsTransferFeedback', tr('settings.backup_full.pick_import', null, 'Отметьте хотя бы один раздел для импорта'), 'error');
      return;
    }
    try {
      const resp = await fetch('/api/settings/import', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ bundle: pendingSettingsImportData, parts }),
      });
      const res = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        setCfgFeedback('settingsTransferFeedback', res.message || tr('settings.backup_full.apply_err', null, 'Не удалось применить настройки'), 'error');
        return;
      }
      pendingSettingsImportData = null;
      const box = byId('settingsImportPreview');
      if (box) box.hidden = true;
      if (visualControls?.load) await visualControls.load();
      if (typeof loadCollections === 'function') loadCollections();
      const applied = (res.applied_parts || parts).map(p => settingsPartLabel(p)).join(', ');
      setCfgFeedback('settingsTransferFeedback', tr('settings.backup_full.applied', { parts: applied }, `Восстановлено: ${applied}`), 'success');
    } catch {
      setCfgFeedback('settingsTransferFeedback', tr('settings.backup_full.apply_err', null, 'Ошибка при импорте настроек'), 'error');
    }
  });

  // Start Main Sphere only after visual settings & authoritative server state load (eliminates initial Liquid Glass flash!)
  if (viz && visualControls?.ready) {
    visualControls.ready.finally(() => {
      if (!stopped && !visualControls.config?.visual?.disablePanelPreview) viz.start();
      visualControls.syncPanelPreviewState?.();
    });
  } else if (viz) {
    viz.start();
  }
  let localCollections = { 'Избранное': [] };
  let activeCollectionName = 'Избранное';
  const selectedHistoryKeys = new Set();

  function trackPayloadForCollection(song) {
    const version = String(
      song?.version || song?.cover_version || song?.lookup_kind ||
      (Array.isArray(song?.modifications) && song.modifications.length ? song.modifications.slice(0, 3).join(', ') : '')
    ).trim();
    return {
      title: song?.title || '',
      artist: song?.artist || '',
      album: song?.album || '',
      source: song?.source || '',
      version,
      time: song?.time || '',
    };
  }

  function updateHistoryBulkBar() {
    const bar = byId('historyBulkBar');
    const btn = byId('bulkAddCollectionBtn');
    const allCb = byId('historySelectAllCheck');
    const visibleItems = Array.from(document.querySelectorAll('#historyList .history-item'));
    if (bar) bar.hidden = visibleItems.length === 0;
    const count = selectedHistoryKeys.size;
    if (btn) {
      btn.disabled = count === 0;
      const i18n = window.HearShapeI18n;
      btn.textContent = i18n ? i18n.t('collections.bulk_add', { count }) : `Добавить выбранные (${count})`;
    }
    if (allCb) {
      allCb.checked = visibleItems.length > 0 && visibleItems.every(el => selectedHistoryKeys.has(el.dataset.key));
    }
  }

  function renderCollections() {
    const sel = byId('collectionSelect');
    const list = byId('collectionsList');
    const expLink = byId('exportCollectionCsvBtn');
    const delBtn = byId('deleteCollectionBtn');
    const copyBtn = byId('copyCollectionBtn');
    if (!sel || !list) return;
    const names = Object.keys(localCollections || {});
    if (!names.length) {
      localCollections = { 'Избранное': [] };
      names.push('Избранное');
    }
    if (!names.includes(activeCollectionName)) activeCollectionName = names[0];
    sel.replaceChildren(...names.map((n) => {
      const opt = document.createElement('option');
      opt.value = n;
      opt.textContent = `${n} (${(localCollections[n] || []).length})`;
      if (n !== 'Избранное') opt.setAttribute?.('data-no-translate', '');
      return opt;
    }));
    sel.value = activeCollectionName;
    const items = localCollections[activeCollectionName] || [];
    if (expLink) expLink.href = '/api/collections/export.csv?name=' + encodeURIComponent(activeCollectionName);
    if (copyBtn) copyBtn.disabled = items.length === 0;
    if (delBtn) delBtn.disabled = names.length <= 1 && items.length === 0;
    if (!items.length) {
      list.replaceChildren(element('div', 'empty-history', 'Нажмите «+ В подборку» на любой записи истории, чтобы сохранить трек локально.'));
      return;
    }
    list.replaceChildren(...items.map((trk, idx) => {
      const row = element('div', 'collection-row');
      const meta = element('div', 'collection-row-meta');
      meta.append(element('span', 'collection-row-name', `${idx + 1}. ${trk.artist || '—'} — ${trk.title || '—'}`));
      if (trk.version) meta.append(element('span', 'history-badge-tag', trk.version));
      if (trk.album) meta.append(element('span', 'collection-row-name', ` · ${trk.album}`));
      const rmBtn = element('button', 'mini-btn', 'Убрать');
      rmBtn.type = 'button';
      rmBtn.addEventListener('click', () => mutateCollectionApi({ action: 'remove_track', name: activeCollectionName, index: idx }));
      row.append(meta, rmBtn);
      return row;
    }));
    updateHistoryBulkBar();
  }

  async function loadCollections() {
    try {
      const resp = await fetch('/api/collections', { cache: 'no-store' });
      if (!resp.ok) return;
      const data = await resp.json();
      if (data && typeof data.collections === 'object' && data.collections) {
        localCollections = data.collections;
        renderCollections();
      }
    } catch {}
  }

  async function mutateCollectionApi(payload) {
    try {
      const resp = await fetch('/api/collections', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        setActionFeedback(data.message || 'Не удалось обновить подборку', 'warn');
        return;
      }
      if (data.collections) localCollections = data.collections;
      if (payload.action === 'create' && payload.name) activeCollectionName = payload.name;
      if (payload.action === 'rename' && payload.new_name) activeCollectionName = payload.new_name;
      renderCollections();
      if (data.message) setActionFeedback(data.message, 'success');
    } catch {
      setActionFeedback('Ошибка связи при работе с подборками', 'error');
    }
  }

  function addTrackToActiveCollection(song) {
    if (!song || !song.title) return;
    mutateCollectionApi({
      action: 'add_track',
      name: activeCollectionName,
      track: trackPayloadForCollection(song),
    });
  }

  byId('collectionSelect')?.addEventListener('change', (e) => {
    activeCollectionName = e.target.value || 'Избранное';
    renderCollections();
  });
  byId('newCollectionBtn')?.addEventListener('click', () => {
    const name = (window.prompt(translate('Название новой локальной подборки:'), '') || '').trim();
    if (name) mutateCollectionApi({ action: 'create', name });
  });
  byId('renameCollectionBtn')?.addEventListener('click', () => {
    const next = (window.prompt(translate('Новое название подборки:'), activeCollectionName) || '').trim();
    if (next && next !== activeCollectionName) {
      mutateCollectionApi({ action: 'rename', name: activeCollectionName, new_name: next });
    }
  });
  byId('historySelectAllCheck')?.addEventListener('change', (e) => {
    const checked = Boolean(e.target.checked);
    document.querySelectorAll('#historyList .history-item').forEach((el) => {
      const k = el.dataset.key;
      if (!k) return;
      if (checked) selectedHistoryKeys.add(k);
      else selectedHistoryKeys.delete(k);
      if (el._refs?.selCheck) el._refs.selCheck.checked = checked;
    });
    updateHistoryBulkBar();
  });
  byId('bulkAddCollectionBtn')?.addEventListener('click', () => {
    const tracks = [];
    document.querySelectorAll('#historyList .history-item').forEach((el) => {
      if (selectedHistoryKeys.has(el.dataset.key) && el._songRef) {
        tracks.push(trackPayloadForCollection(el._songRef));
      }
    });
    if (!tracks.length) return;
    mutateCollectionApi({ action: 'add_tracks', name: activeCollectionName, tracks });
    selectedHistoryKeys.clear();
    document.querySelectorAll('#historyList .history-select-check').forEach(cb => { cb.checked = false; });
    updateHistoryBulkBar();
  });
  byId('copyCollectionBtn')?.addEventListener('click', () => {
    const items = localCollections[activeCollectionName] || [];
    if (!items.length) return;
    const lines = items.map((s, i) => `${i + 1}. ${s.artist || '—'} — ${s.title || '—'}${s.version ? ' [' + s.version + ']' : ''}`);
    copyTextWithFeedback(lines.join('\n'), byId('copyCollectionBtn'), 'Скопировать');
  });
  bindTwoStepDanger(byId('deleteCollectionBtn'), 'Точно удалить?', () => {
    mutateCollectionApi({ action: 'delete_collection', name: activeCollectionName });
  });
  byId('refreshDevicesBtn')?.addEventListener('click', () => {
    loadDevices();
    setActionFeedback('Список аудиоустройств обновлён', 'success');
  });
  byId('diagnoseAudioBtn')?.addEventListener('click', async () => {
    const hint = byId('audioDiagHint');
    try {
      const resp = await fetch('/api/devices/diagnose', { cache: 'no-store' });
      const diag = await resp.json();
      const i18n = window.HearShapeI18n;
      const checks = diag.checks || [];
      const lb = checks.find(c => c.id === 'loopback');
      const mic = checks.find(c => c.id === 'microphone');
      const vm = checks.find(c => c.id === 'voicemeeter');
      const parts = [
        lb?.ok ? (i18n ? i18n.t('audio.diag.loopback_ok', { count: lb.count }) : `Loopback: ${lb.count}`) : (i18n ? i18n.t('audio.diag.loopback_none') : 'Loopback: нет'),
        mic?.ok ? (i18n ? i18n.t('audio.diag.mic_ok', { count: mic.count }) : `Микрофоны: ${mic.count}`) : (i18n ? i18n.t('audio.diag.mic_none') : 'Микрофоны: нет'),
        vm?.detected ? (i18n ? i18n.t('audio.diag.vm_yes', { count: vm.count }) : `Voicemeeter: ${vm.count}`) : (i18n ? i18n.t('audio.diag.vm_no') : 'Voicemeeter: нет'),
      ];
      if (hint) {
        hint.hidden = false;
        hint.className = diag.state === 'signal_ok' ? 'audio-diag-hint is-info' : 'audio-diag-hint';
        const kids = [element('span', '', parts.join(' · '))];
        if (vm?.detected && vm.recommended_id) {
          const vmBtn = element('button', 'mini-btn', 'Выбрать Voicemeeter');
          vmBtn.type = 'button';
          vmBtn.addEventListener('click', () => {
            byId('deviceSelect').value = vm.recommended_id;
            updateConfig({ device: vm.recommended_id }, { feedbackId: 'deviceFeedback', okText: 'Выбран Voicemeeter' });
          });
          kids.push(vmBtn);
        }
        hint.replaceChildren(...kids);
      }
      setActionFeedback(parts.join(' · '), diag.state === 'signal_ok' ? 'success' : 'warn');
    } catch {
      setActionFeedback('Не удалось выполнить диагностику звука', 'error');
    }
  });

  // Language, UI Mode (Standard/Pro), Setup Wizard, Granular Online Toggles & YAMNet Opt-In
  byId('appLangSelect')?.addEventListener('change', (e) => {
    const lang = e.target.value;
    if (lastStateData) lastStateData.app_lang = lang;
    confirmedConfig.app_lang = lang;
    if (window.HearShapeI18n) window.HearShapeI18n.setLang(lang);
    pendingLangRequests += 1;
    updateConfig({ app_lang: lang }).finally(() => {
      pendingLangRequests = Math.max(0, pendingLangRequests - 1);
    });
  });
  byId('uiModeSelect')?.addEventListener('change', (e) => {
    const mode = e.target.value === 'pro' ? 'pro' : 'standard';
    document.documentElement.dataset.uiMode = mode;
    updateConfig({ ui_mode: mode });
  });
  byId('openWizardBtn')?.addEventListener('click', () => {
    if (window.HearShapeWizard) window.HearShapeWizard.open(1);
  });
  for (const [id, key] of [
    ['onlineCoversCheck', 'online_covers'],
    ['onlineLyricsCheck', 'online_lyrics'],
    ['onlinePreviewsCheck', 'online_previews'],
  ]) {
    byId(id)?.addEventListener('change', (e) => {
      updateConfig({ [key]: Boolean(e.target.checked) });
    });
  }
  byId('yamnetDownloadBtn')?.addEventListener('click', async () => {
    try {
      const resp = await fetch('/api/models/yamnet', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'download' }),
      });
      const res = await resp.json().catch(() => ({}));
      setActionFeedback(resp.ok ? 'Загрузка YAMNet (~15 МБ) запущена' : (res.message || 'Не удалось запустить загрузку'), resp.ok ? 'working' : 'warn');
    } catch {
      setActionFeedback('Ошибка запуска загрузки YAMNet', 'error');
    }
  });
  const postGpu = (action) => fetch('/api/models/gpu', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action }),
  });
  byId('gpuDownloadBtn')?.addEventListener('click', async () => {
    try {
      const resp = await postGpu('download');
      if (!resp.ok) setActionFeedback((await resp.json().catch(() => ({}))).message || 'Не удалось запустить загрузку', 'warn');
    } catch {
      setActionFeedback('Не удалось запустить загрузку', 'error');
    }
  });
  byId('gpuCancelBtn')?.addEventListener('click', () => { postGpu('cancel').catch(() => {}); });
  byId('whisperDeviceSelect')?.addEventListener('change', (e) => updateConfig({ whisper_device: e.target.value }));
  byId('yamnetCancelBtn')?.addEventListener('click', async () => {
    try {
      await fetch('/api/models/yamnet', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'cancel' }),
      });
      setActionFeedback('Загрузка YAMNet отменена', 'warn');
    } catch {}
  });

  // Quick Sphere Presets ("Чистая сфера", "Атмосфера", "Клуб")
  const ORB_QUICK_PRESETS = {
    clean: { motion: 0.75, glow: 0.85, density: 0.25, flash: 0.15, noFlash: true, calm: true },
    atmosphere: { motion: 1.0, glow: 1.25, density: 1.05, flash: 0.35, noFlash: false, calm: false },
    club: { motion: 1.55, glow: 1.55, density: 1.65, flash: 0.78, noFlash: false, calm: false },
  };
  const orbPresetBtns = Array.from(document.querySelectorAll('[data-orb-preset]'));
  orbPresetBtns.forEach((btn) => {
    btn.addEventListener('click', () => {
      const preset = ORB_QUICK_PRESETS[btn.dataset.orbPreset];
      if (!preset) return;
      orbPresetBtns.forEach((b) => {
        const isSel = b === btn;
        b.classList.toggle('active', isSel);
        b.setAttribute('aria-pressed', String(isSel));
      });
      if (byId('orbQuickMotion')) byId('orbQuickMotion').value = String(preset.motion);
      if (byId('orbQuickLight')) byId('orbQuickLight').value = String(preset.glow);
      if (byId('orbQuickParticles')) byId('orbQuickParticles').value = String(preset.density);
      if (visualControls?.config?.visual) {
        const v = visualControls.config.visual;
        v.energy = preset.motion;
        v.speed = preset.motion;
        v.deform = preset.motion;
        v.brightness = preset.glow;
        v.glow = preset.glow;
        v.density = preset.density;
        v.flash = preset.flash;
        v.noFlash = preset.noFlash;
        v.calm = preset.calm;
        visualControls.changed('visual');
      }
      setActionFeedback(`Пресет сферы: ${btn.textContent}`, 'success');
    });
  });

  // Theme & Materials JSON Export / Import with Pre-Import Preview & Explicit Overwrite Guard
  let pendingImportBundle = null;
  let pendingImportPreview = null;
  let confirmingImportOverwrite = false;

  const IMPORT_PALETTE_LABELS = {
    auto: 'Авто',
    custom: 'Свои цвета',
    dream: 'Dream Pop / Indie',
    lofi: 'Lo-fi',
    electronic: 'Electronic / EDM',
    synth: 'Synthwave',
    ambient: 'Ambient / Chill',
    rock: 'Rock / Metal',
  };

  function humanOverlayMode(id) {
    if (!id) return '';
    const all = Array.isArray(window.HearShapeOverlayModes) ? window.HearShapeOverlayModes : (Array.isArray(window.HearShapeObsModes) ? window.HearShapeObsModes : []);
    const hit = all.find(([k]) => k === id);
    if (hit) return hit[1];
    const fallback = { now: 'Сфера и трек', orb: 'Только сфера', text: 'Только текст', brb: 'Пауза (BRB)', horizontal: 'Горизонтальная', vertical: 'Вертикальная', compact: 'Компактная', minimal: 'Минимальная', ncs: 'NCS Mode', portrait: 'Портретная', wallpaper: 'Живые обои' };
    return fallback[id] || id;
  }

  function humanVisualStyle(id) {
    if (!id) return '';
    if (id === 'auto') return 'Авто';
    if (id === 'inherit') return 'Как в Сфере';
    const styles = window.HearShapeVisualPresets?.styles || [];
    const hit = styles.find((s) => s.id === id);
    return hit ? hit.label : id;
  }

  function humanVisualPalette(id) {
    if (!id) return '';
    if (id === 'inherit') return 'Как в Сфере';
    return IMPORT_PALETTE_LABELS[id] || id;
  }

  function formatImportPartLabels(preview) {
    const parts = Array.isArray(preview?.parts) ? preview.parts : [];
    const labels = [];
    if (parts.includes('theme')) {
      const m = preview.overlay_mode ? ` (${humanOverlayMode(preview.overlay_mode)})` : '';
      labels.push(tr('transfer.part.theme', null, 'Тема OBS и макет') + m);
    }
    if (parts.includes('visual')) {
      const meta = [humanVisualStyle(preview.visual_style), humanVisualPalette(preview.visual_palette)].filter(Boolean).join(' / ');
      labels.push(tr('transfer.part.visual', null, 'Стиль сферы') + (meta ? ` (${meta})` : ''));
    }
    if (parts.includes('effects')) {
      const cnt = Number(preview.layer_count || 0);
      labels.push(tr('transfer.part.effects', null, 'Слои эффектов и частиц') + (cnt ? ` (${cnt})` : ''));
    }
    return labels.join(' · ') || parts.join(', ');
  }

  function resetImportOverwriteConfirm() {
    confirmingImportOverwrite = false;
    const ovBtn = byId('importOverwriteBtn');
    if (ovBtn) ovBtn.textContent = tr('transfer.overwrite', null, 'Заменить существующую тему');
  }

  byId('exportBundleBtn')?.addEventListener('click', () => {
    const parts = [];
    if (byId('exportPartTheme')?.checked) parts.push('theme');
    if (byId('exportPartVisual')?.checked) parts.push('visual');
    if (byId('exportPartEffects')?.checked) parts.push('effects');
    if (!parts.length) {
      setCfgFeedback('transferFeedback', 'Выберите хотя бы один раздел для экспорта', 'error');
      return;
    }
    const url = '/api/visual/export-bundle?parts=' + encodeURIComponent(parts.join(','));
    const a = document.createElement('a');
    a.href = url;
    a.download = 'hearshape-theme.json';
    document.body.appendChild(a);
    a.click();
    a.remove();
    setCfgFeedback('transferFeedback', 'Экспорт JSON запущен (ключи и личные данные исключены)', 'success');
  });
  byId('importBundleBtn')?.addEventListener('click', () => byId('importBundleInput')?.click());
  byId('importBundleInput')?.addEventListener('change', async (e) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    try {
      const parsed = JSON.parse(await file.text());
      const resp = await fetch('/api/visual/import-bundle', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ bundle: parsed, preview_only: true }),
      });
      const res = await resp.json().catch(() => ({}));
      if (!resp.ok || !res.preview) {
        setCfgFeedback('transferFeedback', res.message || 'Некорректный файл темы', 'error');
        return;
      }
      pendingImportBundle = parsed;
      pendingImportPreview = res.preview;
      resetImportOverwriteConfirm();
      const box = byId('importPreviewBox');
      const sum = byId('importPreviewSummary');
      const scopeEl = byId('importPreviewScope');
      const nameInp = byId('importTargetNameInput');
      const applyBtn = byId('importApplyNowBtn');
      const ovBtn = byId('importOverwriteBtn');
      if (nameInp) nameInp.value = res.preview.name || 'Imported Theme';
      const partStr = formatImportPartLabels(res.preview);
      if (sum) {
        sum.textContent = res.preview.exists
          ? `${tr('transfer.overwrite_warn', { name: res.preview.name }, `Тема «${res.preview.name}» уже существует.`)} · ${partStr}`
          : `«${res.preview.name}» · ${partStr}`;
      }
      if (scopeEl) {
        const copyNote = tr('transfer.scope_copy', null, '«Сохранить как копию» добавит копию в список тем/пресетов и не изменит активный вывод OBS или стиль сферы.');
        const secondNote = res.preview.exists
          ? tr('transfer.scope_apply_overwrite', null, '«Заменить существующую тему» перезапишет одноимённую тему и обновит активные разделы после подтверждения.')
          : tr('transfer.scope_apply_new', null, '«Импортировать и применить» сразу обновит активный вывод OBS и выбранные разделы сферы.');
        scopeEl.textContent = `${copyNote} ${secondNote}`;
      }
      if (applyBtn) applyBtn.hidden = Boolean(res.preview.exists);
      if (ovBtn) ovBtn.hidden = !Boolean(res.preview.exists);
      if (box) box.hidden = false;
    } catch {
      setCfgFeedback('transferFeedback', 'Не удалось прочитать JSON-файл', 'error');
    }
  });
  async function commitBundleImport(mode, { applyNow = false } = {}) {
    if (!pendingImportBundle) return;
    const targetName = (byId('importTargetNameInput')?.value || pendingImportPreview?.name || 'Imported Theme').trim();
    try {
      const resp = await fetch('/api/visual/import-bundle', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          bundle: pendingImportBundle,
          mode,
          apply_now: Boolean(applyNow),
          apply_to_overlay: Boolean(applyNow),
          target_name: targetName,
        }),
      });
      const res = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        setCfgFeedback('transferFeedback', res.message || 'Импорт отклонён', 'error');
        return;
      }
      const prevPreview = pendingImportPreview;
      pendingImportBundle = null;
      pendingImportPreview = null;
      resetImportOverwriteConfirm();
      if (byId('importPreviewBox')) byId('importPreviewBox').hidden = true;
      if (visualControls?.load) await visualControls.load();
      if (res.saved_copy_only) {
        setCfgFeedback('transferFeedback', tr('transfer.saved_copy_done', { name: res.imported_name }, `Сохранена копия «${res.imported_name}» — активный вывод OBS и палитра сферы не изменены.`), 'success');
      } else {
        const partStr = formatImportPartLabels(prevPreview || { parts: res.applied_parts || [] });
        setCfgFeedback('transferFeedback', `Применено: «${res.imported_name}» (${partStr})`, 'success');
      }
    } catch {
      setCfgFeedback('transferFeedback', 'Ошибка при импорте файла', 'error');
    }
  }
  byId('importSaveCopyBtn')?.addEventListener('click', () => commitBundleImport('copy', { applyNow: false }));
  byId('importApplyNowBtn')?.addEventListener('click', () => commitBundleImport('copy', { applyNow: true }));
  byId('importOverwriteBtn')?.addEventListener('click', () => {
    const targetName = (byId('importTargetNameInput')?.value || pendingImportPreview?.name || 'Imported Theme').trim();
    if (!confirmingImportOverwrite) {
      confirmingImportOverwrite = true;
      const ovBtn = byId('importOverwriteBtn');
      if (ovBtn) ovBtn.textContent = tr('transfer.confirm_overwrite', { name: targetName }, `Подтвердить замену «${targetName}»`);
      return;
    }
    commitBundleImport('overwrite', { applyNow: true });
  });
  byId('importCancelBtn')?.addEventListener('click', () => {
    pendingImportBundle = null;
    pendingImportPreview = null;
    resetImportOverwriteConfirm();
    if (byId('importPreviewBox')) byId('importPreviewBox').hidden = true;
  });

  window.hearshapeSetUiMode = (mode) => {
    const next = mode === 'pro' ? 'pro' : 'standard';
    document.documentElement.dataset.uiMode = next;
    const modeSel = byId('uiModeSelect');
    if (modeSel) modeSel.value = next;
    updateConfig({ ui_mode: next });
  };
  window.hearshapeSyncVisualConfig = (savedCfg) => {
    if (!visualControls || !savedCfg || typeof savedCfg !== 'object') return;
    if (savedCfg.visual_state && viz) {
      viz.syncVisualState(savedCfg.visual_state);
    }
    const clean = { ...savedCfg };
    delete clean.visual_state;
    visualControls.config = clean;
    visualControls.refresh();
    visualControls.apply();
  };
  window.hearshapeGetMeasuredFps = () => {
    const tel = viz?.getTelemetry?.();
    return Number(tel?.measuredFps || tel?.fps || 0);
  };

  document.addEventListener('hearshape-lang-change', () => {
    lastStatusSig = '';
    lastSceneSig = '';
    lastHistorySig = '';
    lastLookupSig = '';
    lastEnginesSig = '';
    cancelPendingConfirms();
    renderLookupResult(currentLookup);
    if (lastStateData) {
      renderEngines(lastStateData.engines, lastStateData.models);
      setStatus(lastStateData.status, lastStateData.playback_state);
      syncServerSettings(lastStateData, { skipLang: true });
      renderScene(lastStateData);
      updateHistory(lastStateData.history || []);
    } else {
      setStatus('', 'waiting');
      const stEl = byId('songTitle');
      const saEl = byId('songArtist');
      if (stEl && stEl.classList.contains('muted')) {
        stEl.textContent = tr('scene.empty_title', null, 'Запустите звук или выберите другой источник');
      }
      if (saEl && !currentSong) {
        saEl.textContent = tr('scene.empty_desc', null, 'HearShape автоматически определит трек, модификации и звуковые слои');
      }
    }
    syncOrbStyle(viz?.selectedStyle);
    updateAudioSourceDiagnostics();
    renderBackupEngines();
    loadDevices();
    const selAllBtn = byId('melodySelectAllBtn');
    if (selAllBtn) {
      selAllBtn.textContent = melodySourceTab === 'file'
        ? tr('melody.select_all_file', null, 'Выбрать весь файл')
        : tr('melody.select_all', null, 'Выбрать весь буфер');
    }
    visualControls?.rebuildLocalized?.();
  });

  if (window.HearShapeWizard) {
    window.HearShapeWizard.onFinishAction = (action) => {
      document.documentElement.dataset.setupCompleted = '1';
      if (action === 'open_widget') {
        fetch('/api/visual/window', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ mode: 'desktop' }),
        }).catch(() => {});
      } else if (action === 'setup_obs') {
        byId('tabOverlay')?.click();
      } else if (action === 'open_visualizer_demo') {
        byId('tabOrb')?.click();
      }
    };
  }
  if (window.HearShapeI18n) {
    window.HearShapeI18n.applyDom(document);
  }
  document.documentElement.dataset.uiMode = confirmedConfig.ui_mode || 'standard';

  document.querySelectorAll('.quick-path-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      const target = btn.dataset.quickView;
      if (target === 'orb') byId('tabOrb')?.click();
      else if (target === 'overlay') byId('tabOverlay')?.click();
      else byId('tabScene')?.click();
    });
  });

  loadDevices();
  loadCollections();
  loadUploadFormats();
  connect();
  connectViz();
