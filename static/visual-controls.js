(() => {
  'use strict';

  const styleOptions = [['auto', 'Авто'], ...window.HearShapeVisualPresets.styles.map(({ id, label }) => [id, label])];
  const motionModes = [['system', 'Как в системе'], ['reduced', 'Уменьшенное'], ['full', 'Полное']];
  const paletteOptions = [
    ['auto', 'Авто'], ['custom', 'Свои цвета'], ['dream', 'Dream Pop / Indie'], ['lofi', 'Lo-fi'],
    ['electronic', 'Electronic / EDM'], ['synth', 'Synthwave'], ['ambient', 'Ambient / Chill'], ['rock', 'Rock / Metal'],
  ];
  const profiles = [
    ['auto', 'Авто (до High / Ultra)'],
    ['eco', 'Eco · 720p (0.75× · 30 FPS)'],
    ['streamer', 'Streamer · 1080p (1.0× · 60 FPS)'],
    ['balanced', 'Balanced · 1440p (1.25× · 60 FPS)'],
    ['high', 'High · Full HD+ (1.5× · 60 FPS)'],
    ['ultra', 'Ultra · 2.5K SSAA (1.75× · 120 FPS)'],
    ['cinematic', 'Cinematic · 3.2K SSAA (2.0× · 60 FPS)'],
  ];
  const obsProfiles = [['inherit', 'Как в Сфере (синхронно)'], ...profiles];
  const rings = [
    ['disabled', 'Выключено'], ['bars', 'Радиальные полосы'], ['wave', 'Плавная волна'], ['spectrum', 'Круговой спектр'],
    ['layers', 'Многослойный спектр'], ['outline', 'Энергетический контур'], ['particles', 'Кольцо частиц'],
  ];
  const effects = [
    ['particles', 'Светящиеся частицы'], ['sparks', 'Энергетические искры'], ['trails', 'Световые шлейфы'],
    ['dust', 'Космическая пыль'], ['orbit', 'Орбитальные частицы'],
    ['glow', 'Атмосферное свечение'], ['bloom', 'Bloom'], ['scene', 'Реакция на звуковую сцену'],
  ];
  const impulseItems = [
    ['waves', 'Круговые волны бита'],
    ['snareRings', 'Кольцо малого барабана / хлопка'],
    ['echoRings', 'Каскадные эхо-кольца'],
    ['hatShimmer', 'Рябь хай-хэта по контуру'],
    ['glitchContour', 'Глитч-разрывы контура'],
    ['vocalRibbons', 'Волновые ленты вокала'],
    ['instrumentWaves', 'Волны инструментов и дождя'],
  ];
  const impulseSliders = [
    ['impulseReach', 'Размах волн и колец', .4, 1.8],
    ['impulseSpeed', 'Скорость импульсов', .4, 2],
  ];
  const response = [
    ['sensitivity', 'Чувствительность'], ['low', 'Низкие частоты'], ['mid', 'Средние частоты'],
    ['high', 'Высокие частоты'], ['hit', 'Музыкальные удары'], ['energy', 'Энергия'],
    ['ambience', 'Атмосферность'], ['deform', 'Деформация'], ['speed', 'Скорость'],
    ['glow', 'Свечение'], ['opacity', 'Непрозрачность', 0, 1],
    ['density', 'Плотность всей сферы'], ['brightness', 'Предел яркости', 0, 1.45],
    ['shapeVariation', 'Изменение формы', 0, 1.65], ['colorVariation', 'Изменение палитры', 0, 1.65],
    ['colorAccentStrength', 'Сила цветового акцента', 0, 1.5],
    ['flash', 'Интенсивность световых акцентов', 0, 1],
  ];
  const inherit = [['inherit', 'Как в приложении']];
  const engineModes = [
    ['native', '3D Shaders (Native)'],
    ['milkdrop', 'MilkDrop / Butterchurn Engine'],
    ['hybrid', 'Hybrid (3D + MilkDrop)'],
  ];
  const milkdropPresets = window.HearShapeMilkdropPresets || [['auto', 'Авто (VJ)']];
  const fonts = [
    ['system', 'Системный'], ['serif', 'Georgia'], ['mono', 'Cascadia / Consolas'],
    ['editorial', 'Palatino Editorial'], ['display', 'Segoe UI Display'],
    ['geometric', 'Geometric Sans'], ['condensed', 'Condensed Modern'],
  ];
  const obsModes = window.HearShapeObsModes || window.HearShapeLayoutModes;
  const quickObsPresets = [
    ['now', 'Сфера и трек'],
    ['orb', 'Только сфера'],
    ['text', 'Только текст'],
    ['brb', 'Экран паузы'],
  ];
  const anchors = window.HearShapeLayoutAnchors;
  const overlayLink = 'http://127.0.0.1:' + location.port + '/overlay';
  const LIVE_REASON_TEXT = {
    disabled: 'Оверлей выключен — включите переключатель выше для вывода в OBS',
    device_not_selected: 'Включён «Только музыкальный выход», но устройство не выбрано',
    device_unavailable: 'Выбранный музыкальный выход недоступен',
    other_device: 'HearShape сейчас захватывает другое устройство (не выбранный музыкальный выход)',
    no_signal: 'Нет аудиосигнала — запустите звук или включите «Демо-трек»',
    theme_deleted: 'Именная тема удалена из списка — источник OBS сохраняет последний опубликованный макет',
    theme_missing: 'Запрошенная тема OBS не найдена — проверьте параметр ?theme= в ссылке источника',
  };
  const OBS_DRAFT_STORAGE_KEY = 'hearshape_obs_draft_v1';
  const SAVE_RETRY_MS = 3000;
  const SAVE_RETRY_LIMIT = 5;

  const LIVE_ONLY_OVERLAY_KEYS = new Set(['enabled', 'musicOnly', 'musicDevice', 'musicDeviceName', 'autoHide', 'hideDelay']);
  const EDITOR_PREF_KEYS = new Set(['editorGrid', 'editorGridSize', 'editorGuides', 'editorSafeGuide', 'editorSnap', 'editorLabels']);
  const NUMERIC_SELECT_KEYS = new Set(['fontWeight', 'textMaxLines', 'fps']);
  const PARTICLE_OVERLOAD_OPTIONS = [
    ['auto', 'Авто-деградация (по FPS)'],
    ['trim', 'Жёсткий лимит без деградации'],
    ['static', 'Без автоснижения'],
    ['off', 'Отключить частицы'],
  ];
  const ZOOM_PRESET_OPTIONS = [
    ['fit', 'Вписать'], ['25', '25%'], ['50', '50%'], ['75', '75%'],
    ['100', '100%'], ['125', '125%'], ['150', '150%'], ['200', '200%'],
  ];
  const WIDGET_TEXT_STYLE_KEYS = new Set([
    'textScale', 'titleScale', 'artistScale', 'lineHeight', 'letterSpacing', 'gap', 'textPadding',
    'font', 'fontWeight', 'textAlign', 'textValign', 'textWrap', 'textMaxLines', 'textTransform',
    'trackLayout', 'text', 'accent', 'textShadow', 'gradientText', 'marquee', 'showCover', 'showArtist', 'hideDetails',
  ]);
  const TEXT_WRAP_OPTIONS = [['nowrap', 'Обрезать'], ['wrap', 'Переносить'], ['marquee', 'Прокручивать']];
  const TEXT_ALIGN_OPTIONS = [['auto', 'Авто'], ['left', 'По левому краю'], ['center', 'По центру'], ['right', 'По правому краю']];
  const TEXT_VALIGN_OPTIONS = [['start', 'Сверху'], ['center', 'По центру'], ['end', 'Снизу']];
  const TEXT_MAX_LINES_OPTIONS = [['0', 'Без лимита'], ['1', '1 строка'], ['2', '2 строки'], ['3', '3 строки'], ['4', '4 строки']];
  const TRACK_LAYOUT_OPTIONS = [['row', 'Обложка слева'], ['row-reverse', 'Обложка справа'], ['column', 'Обложка сверху'], ['column-reverse', 'Обложка снизу']];
  const FONT_WEIGHT_OPTIONS = [['400', 'Обычный (400)'], ['500', 'Средний (500)'], ['600', 'Полужирный (600)'], ['700', 'Жирный (700)'], ['800', 'Сверхжирный (800)']];
  const TEXT_TRANSFORM_OPTIONS = [['none', 'Как есть'], ['uppercase', 'ЗАГЛАВНЫЕ'], ['capitalize', 'С Заглавной']];

  const make = (tag, className, text) => {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text) element.textContent = text;
    return element;
  };
  const icon = paths => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths}</svg>`;
  const ICONS = {
    undo: icon('<path d="M9 14 4 9l5-5"/><path d="M4 9h10.5a5.5 5.5 0 0 1 0 11H11"/>'),
    redo: icon('<path d="m15 14 5-5-5-5"/><path d="M20 9H9.5a5.5 5.5 0 0 0 0 11H13"/>'),
    minus: icon('<path d="M5 12h14"/>'),
    plus: icon('<path d="M12 5v14M5 12h14"/>'),
    'align-left': icon('<path d="M4 3v18"/><rect x="8" y="6" width="12" height="4" rx="1"/><rect x="8" y="14" width="7" height="4" rx="1"/>'),
    'align-center-x': icon('<path d="M12 3v18"/><rect x="5" y="6" width="14" height="4" rx="1"/><rect x="8" y="14" width="8" height="4" rx="1"/>'),
    'align-right': icon('<path d="M20 3v18"/><rect x="4" y="6" width="12" height="4" rx="1"/><rect x="9" y="14" width="7" height="4" rx="1"/>'),
    'align-top': icon('<path d="M3 4h18"/><rect x="6" y="8" width="4" height="12" rx="1"/><rect x="14" y="8" width="4" height="7" rx="1"/>'),
    'align-center-y': icon('<path d="M3 12h18"/><rect x="6" y="5" width="4" height="14" rx="1"/><rect x="14" y="8" width="4" height="8" rx="1"/>'),
    'align-bottom': icon('<path d="M3 20h18"/><rect x="6" y="4" width="4" height="12" rx="1"/><rect x="14" y="9" width="4" height="7" rx="1"/>'),
  };
  const ALIGN_BUTTONS = [
    ['left', 'align-left', 'По левому краю'], ['center-x', 'align-center-x', 'Центр X'], ['right', 'align-right', 'По правому краю'],
    ['top', 'align-top', 'По верхнему краю'], ['center-y', 'align-center-y', 'Центр Y'], ['bottom', 'align-bottom', 'По нижнему краю'],
  ];
  const tr = (key, vars, fallback) => (window.HearShapeI18n ? window.HearShapeI18n.t(key, vars) : (fallback || key));

  const isMap = (value) => Boolean(value) && typeof value === 'object' && !Array.isArray(value);
  // Put only what this panel changed (base -> next) on top of what the server has now, so edits
  // made meanwhile in the widget or in the OBS editor are not rolled back.
  function rebase(fresh, base, next) {
    const out = { ...fresh };
    for (const key of new Set([...Object.keys(base), ...Object.keys(next)])) {
      if (JSON.stringify(base[key]) === JSON.stringify(next[key])) continue;
      if (!(key in next)) delete out[key];
      else if (isMap(out[key]) && isMap(base[key]) && isMap(next[key]) && Object.keys(next[key]).length) {
        out[key] = rebase(out[key], base[key], next[key]);
      } else out[key] = next[key];
    }
    return out;
  }

  function setOptions(control, options) {
    control.replaceChildren(...options.map(([value, label]) => new Option(label, value)));
  }

  class HearShapeVisualControls {
    constructor(roots, visualizer, onStyle, legacyStyle, onMotionChange = null) {
      const isSplit = roots && typeof roots === 'object' && !roots.nodeType;
      this.visualRoot = isSplit ? roots.visualRoot : roots;
      this.overlayRoot = isSplit ? roots.overlayRoot : roots;
      this.root = this.visualRoot;
      this.isSplit = isSplit;
      this.visualizer = visualizer;
      this.onStyle = onStyle;
      this.onMotionChange = onMotionChange;
      this.fields = [];
      this.fieldMap = new Map();
      this.deviceChoices = [['', 'Выход не выбран']];
      this.version = 0;
      this.pending = {};
      this.config = null;
      this.legacyStyle = legacyStyle;
      this.demoActive = false;
      this.editActive = false;
      this.previewZoom = 'fit';
      this.previewTall = false;
      this.widgetStudioOpen = false;
      this.widgetStudioDemo = true;
      this.widgetPreviewZoom = 'fit';
      this._widgetStudioInspector = null;
      this.widgetStudioState = { selectedIds: ['orb'], primaryId: 'orb', lockedItems: [], visibleItems: ['orb', 'track'], canUndo: false, canRedo: false };
      this.obsDraft = null;
      this.obsDraftDirty = false;
      this.obsDraftSeq = 0;
      this.obsDraftThemeName = '';
      this.obsDraftRestored = false;
      this.obsPublishError = '';
      this.obsPublishing = false;
      this._studioInspector = null;
      this.studioState = { selectedIds: ['orb'], primaryId: 'orb', lockedItems: [], visibleItems: ['orb', 'track'], canUndo: false, canRedo: false };
      this.effectLab = window.HearShapeEffectLab ? new window.HearShapeEffectLab(this) : null;
      this.previewResizeObserver = null;
      this.overlaySubTab = 'obs';
      this.widgetOpen = false;
      this.currentTrack = null;
      this.lastLiveStatus = { live: false, liveReason: '', enabled: false };
      this.undoTimers = {};
      this.motionMedia = window.matchMedia?.('(prefers-reduced-motion: reduce)');
      this.motionMedia?.addEventListener?.('change', () => this.renderMotionSummary());
      addEventListener('keydown', event => {
        const obsActive = Boolean(this.editActive && this.preview && !this.preview.hidden);
        const widActive = Boolean(this.widgetStudioOpen && this.widgetPreview && !this.widgetPreview.hidden);
        if (!obsActive && !widActive) return;
        if (event.target?.closest?.('input, select, textarea')) return;
        if ((event.ctrlKey || event.metaKey) && !event.altKey) {
          const k = event.key.toLowerCase();
          const send = (this.overlaySubTab === 'windows' && widActive)
            ? p => this.sendWidgetStudioCmd(p)
            : p => this.sendStudioCmd(p);
          if (k === 'z' && !event.shiftKey) { event.preventDefault(); send({ cmd: 'undo' }); }
          else if (k === 'y' || (k === 'z' && event.shiftKey)) { event.preventDefault(); send({ cmd: 'redo' }); }
        }
      });
      addEventListener('message', event => {
        if (event.origin !== location.origin) return;
        const obsWin = this.preview?.querySelector('iframe')?.contentWindow;
        const widWin = this.widgetPreview?.querySelector('iframe')?.contentWindow;
        if (widWin && event.source === widWin) {
          this.handleWidgetStudioMessage(event.data);
          return;
        }
        if (event.source !== obsWin) return;
        if (event.data?.type === 'hearshape-editor-zoom') {
          this.zoomPreviewAt(Number(event.data.factor) || 1, Number(event.data.fx), Number(event.data.fy));
        } else if (event.data?.type === 'hearshape-editor-pan') {
          this.preview?.scrollBy?.(-(Number(event.data.dx) || 0), -(Number(event.data.dy) || 0));
        } else if (event.data?.type === 'hearshape-layout') {
          const patch = event.data.patch;
          if (patch && typeof patch === 'object') {
            const allowed = [
              'x', 'y', 'anchor', 'freeDragged', 'placements', 'itemScales', 'itemBoxes', 'lockedItems', 'safe', 'gap',
              'editorGrid', 'editorGridSize', 'editorGuides', 'editorSafeGuide', 'editorSnap', 'editorLabels',
              'textScale', 'titleScale', 'artistScale', 'lineHeight', 'letterSpacing', 'textPadding',
              'font', 'fontWeight', 'textAlign', 'textValign', 'textWrap', 'textMaxLines', 'textTransform',
              'trackLayout', 'text', 'accent', 'textShadow', 'gradientText', 'marquee',
              'showCover', 'showArtist', 'hideDetails',
            ];
            const editorOnly = {};
            const draftUpdates = {};
            for (const key of allowed) {
              if (!Object.hasOwn(patch, key)) continue;
              if (EDITOR_PREF_KEYS.has(key)) editorOnly[key] = patch[key];
              else draftUpdates[key] = patch[key];
            }
            if (Object.keys(editorOnly).length) {
              Object.assign(this.config.overlay, editorOnly);
              if (this.obsDraft) Object.assign(this.obsDraft, editorOnly);
              this.queueOverlayPatch(editorOnly);
              this.renderStudioControls();
            }
            if (Object.keys(draftUpdates).length) {
              // Stage preview edits in local draft so live OBS broadcast is NEVER altered until "Применить в OBS"!
              this.stageObsDraft(draftUpdates);
            }
          }
        } else if (event.data?.type === 'hearshape-studio-state') {
          this.studioState = {
            selectedIds: Array.isArray(event.data.selectedIds) ? event.data.selectedIds : ['orb'],
            primaryId: event.data.primaryId || 'orb',
            lockedItems: Array.isArray(event.data.lockedItems) ? event.data.lockedItems : [],
            visibleItems: Array.isArray(event.data.visibleItems) ? event.data.visibleItems : ['orb', 'track'],
            canUndo: Boolean(event.data.canUndo),
            canRedo: Boolean(event.data.canRedo),
          };
          this.renderStudioControls();
        } else if (event.data?.type === 'hearshape-live-status') {
          this.lastLiveStatus = {
            live: Boolean(event.data.live),
            liveReason: event.data.liveReason || '',
            enabled: Boolean(event.data.enabled),
            themeStatus: event.data.themeStatus || 'default',
            configVersion: Number(event.data.configVersion || 0),
          };
          this.renderPreviewHint();
          this.renderSyncDiag();
        }
      });
      this.ready = this.load();
    }

    sendStudioCmd(payload) {
      const frame = this.preview?.querySelector('iframe');
      if (!frame?.contentWindow) return;
      frame.contentWindow.postMessage({ type: 'hearshape-studio-cmd', ...payload }, location.origin);
    }

    sendWidgetStudioCmd(payload) {
      const frame = this.widgetPreview?.querySelector('iframe');
      if (!frame?.contentWindow) return;
      frame.contentWindow.postMessage({ type: 'hearshape-studio-cmd', ...payload }, location.origin);
    }

    handleWidgetStudioMessage(data) {
      if (!data || !this.config?.widget) return;
      if (data.type === 'hearshape-editor-pan') {
        this.widgetPreview?.scrollBy?.(-(Number(data.dx) || 0), -(Number(data.dy) || 0));
        return;
      }
      if (data.type === 'hearshape-editor-zoom') {
        // Wheel and pinch send a stream of events: take one preset step at most every 120 ms.
        const now = Date.now();
        const factor = Number(data.factor) || 1;
        if (Math.abs(factor - 1) > .01 && now - (this._widgetZoomAt || 0) > 120) {
          this._widgetZoomAt = now;
          this.stepWidgetPreviewZoom(factor > 1 ? 1 : -1);
        }
        return;
      }
      if (data.type === 'hearshape-layout' && data.patch && typeof data.patch === 'object') {
        const patch = data.patch;
        const editorOnly = {};
        let widgetChanged = false;
        for (const k of ['placements', 'itemScales', 'itemBoxes', 'lockedItems']) {
          if (Object.hasOwn(patch, k)) {
            this.config.widget[k] = patch[k];
            widgetChanged = true;
          }
        }
        const tsUpdates = {};
        for (const k of WIDGET_TEXT_STYLE_KEYS) {
          if (Object.hasOwn(patch, k)) tsUpdates[k] = patch[k];
        }
        if (Object.keys(tsUpdates).length) {
          this.config.widget.textStyle = { ...(this.config.widget.textStyle || {}), ...tsUpdates };
          widgetChanged = true;
        }
        for (const k of EDITOR_PREF_KEYS) {
          if (Object.hasOwn(patch, k)) editorOnly[k] = patch[k];
        }
        if (Object.keys(editorOnly).length) {
          Object.assign(this.config.overlay, editorOnly);
          this.queueOverlayPatch(editorOnly);
        }
        if (widgetChanged) {
          this.changed('widget', false);
        }
        this.renderWidgetStudioControls();
      } else if (data.type === 'hearshape-studio-state') {
        this.widgetStudioState = {
          selectedIds: Array.isArray(data.selectedIds) ? data.selectedIds : ['orb'],
          primaryId: data.primaryId || 'orb',
          lockedItems: Array.isArray(data.lockedItems) ? data.lockedItems : [],
          visibleItems: Array.isArray(data.visibleItems) ? data.visibleItems : ['orb', 'track'],
          canUndo: Boolean(data.canUndo),
          canRedo: Boolean(data.canRedo),
        };
        this.renderWidgetStudioControls();
      }
    }

    getOverlayModel() {
      return this.obsDraft || this.config?.overlay;
    }

    isObsDraftMode() {
      return Boolean(this.obsDraftDirty || (this.preview && !this.preview.hidden && (this.demoActive || this.editActive)));
    }

    saveObsDraftToStorage() {
      if (!this.obsDraft || !this.obsDraftDirty) {
        this.clearObsDraftStorage();
        return;
      }
      try {
        localStorage.setItem(OBS_DRAFT_STORAGE_KEY, JSON.stringify({
          version: 1,
          themeName: this.obsDraftThemeName || '',
          draft: this.obsDraft,
          seq: this.obsDraftSeq,
          savedAt: Date.now(),
        }));
      } catch {}
    }

    clearObsDraftStorage() {
      try { localStorage.removeItem(OBS_DRAFT_STORAGE_KEY); } catch {}
    }

    restoreObsDraftFromStorage() {
      if (!this.config?.overlay) return false;
      try {
        const raw = localStorage.getItem(OBS_DRAFT_STORAGE_KEY);
        if (!raw) return false;
        const parsed = JSON.parse(raw);
        if (!parsed || typeof parsed !== 'object' || !parsed.draft || typeof parsed.draft !== 'object') return false;
        const tname = typeof parsed.themeName === 'string' ? parsed.themeName.trim() : '';
        const base = (tname && this.config.themes && Object.hasOwn(this.config.themes, tname))
          ? this.config.themes[tname]
          : this.config.overlay;
        const merged = { ...structuredClone(base), ...structuredClone(parsed.draft) };
        for (const k of LIVE_ONLY_OVERLAY_KEYS) {
          if (Object.hasOwn(this.config.overlay, k)) merged[k] = this.config.overlay[k];
        }
        this.obsDraft = merged;
        this.obsDraftThemeName = tname;
        this.obsDraftDirty = true;
        this.obsDraftRestored = true;
        this.obsDraftSeq = Math.max(1, Number(parsed.seq) || 1);
        return true;
      } catch {
        return false;
      }
    }

    stageObsDraft(updates, { themeName } = {}) {
      if (!this.config?.overlay) return;
      if (typeof themeName === 'string') this.obsDraftThemeName = themeName;
      if (!this.obsDraft) {
        const base = (this.obsDraftThemeName && this.config.themes && Object.hasOwn(this.config.themes, this.obsDraftThemeName))
          ? this.config.themes[this.obsDraftThemeName]
          : this.config.overlay;
        this.obsDraft = structuredClone(base);
      }
      Object.assign(this.obsDraft, updates);
      if (Object.hasOwn(updates, 'textWrap')) this.obsDraft.marquee = updates.textWrap === 'marquee';
      this.obsDraftSeq += 1;
      this.obsDraftDirty = true;
      this.obsDraftRestored = false;
      this.obsPublishError = '';
      this.saveObsDraftToStorage();
      this.refresh();
      this.pushPreviewDraft();
      this.syncDraftBar();
    }

    pushPreviewDraft() {
      const frame = this.preview?.querySelector('iframe');
      if (!frame?.contentWindow) return;
      frame.contentWindow.postMessage({
        type: 'hearshape-preview-theme',
        theme: this.obsDraft ? structuredClone(this.obsDraft) : null,
      }, location.origin);
    }

    async applyObsDraft({ force = false } = {}) {
      if (!this.obsDraft || this.obsPublishing) return;
      const submittedSeq = this.obsDraftSeq;
      const targetTheme = this.obsDraftThemeName || '';
      const livePreserve = {
        enabled: this.config.overlay.enabled,
        musicOnly: this.config.overlay.musicOnly,
        musicDevice: this.config.overlay.musicDevice,
        musicDeviceName: this.config.overlay.musicDeviceName,
        autoHide: this.config.overlay.autoHide,
        hideDelay: this.config.overlay.hideDelay,
      };
      const candidate = { ...structuredClone(this.obsDraft), ...livePreserve };
      const cleanThemeVal = { ...structuredClone(this.obsDraft), enabled: false, musicOnly: false, musicDevice: '', musicDeviceName: '' };
      const expectedVer = targetTheme
        ? Number((this.config.themeVersions || {})[targetTheme] ?? (Object.hasOwn(this.config.themes || {}, targetTheme) ? 1 : 0))
        : null;
      const bodyPayload = targetTheme
        ? {
          theme_upsert: {
            name: targetTheme,
            value: cleanThemeVal,
            expected_version: expectedVer,
            force: Boolean(force),
          },
        }
        : { overlay: candidate };
      this.obsPublishing = true;
      this.obsPublishError = '';
      this.syncDraftBar();
      try {
        const reply = await fetch('/api/visual', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(bodyPayload),
        });
        if (reply.status === 409 && targetTheme) {
          const conflictData = await reply.json().catch(() => ({}));
          if (conflictData.config) this.config = conflictData.config;
          this.obsPublishError = `Конфликт версии темы «${targetTheme}»: она была изменена в другой вкладке.`;
          this.setStatusText(this.obsPublishError);
          this.showThemeConflictPrompt({
            name: targetTheme,
            localValue: cleanThemeVal,
            serverTheme: conflictData.server_theme || null,
            fromDraft: true,
          });
          this.refresh();
          return;
        }
        if (!reply.ok) throw new Error('HTTP ' + reply.status);
        const saved = await reply.json();
        if (saved.visual_state) {
          this.visualizer.syncVisualState(saved.visual_state);
          delete saved.visual_state;
        }
        this.config = saved;
        this.clearThemeConflictPrompt?.();
        if (this.obsDraftSeq === submittedSeq) {
          this.obsDraft = null;
          this.obsDraftDirty = false;
          this.obsDraftRestored = false;
          this.obsDraftThemeName = '';
          this.obsPublishError = '';
          this.clearObsDraftStorage();
          this.setStatusText(targetTheme
            ? `Тема «${targetTheme}» подтверждена сервером и опубликована в OBS.`
            : 'Изменения подтверждены сервером и применены в OBS.');
        } else {
          // Newer edits arrived while the previous publish was in flight — keep the newer draft intact!
          for (const k of LIVE_ONLY_OVERLAY_KEYS) {
            if (saved.overlay && Object.hasOwn(saved.overlay, k)) this.obsDraft[k] = saved.overlay[k];
          }
          this.obsDraftDirty = true;
          this.obsPublishError = '';
          this.saveObsDraftToStorage();
          this.setStatusText('Предыдущая правка применена, но появились новые изменения — нажмите «Применить в OBS» снова.');
        }
        this.pushPreviewDraft();
        this.refresh();
      } catch (err) {
        // Keep obsDraft intact on failure so the user never loses edits and can retry!
        this.obsPublishError = `Не удалось опубликовать (${err?.message || 'ошибка сети'}). Черновик сохранён.`;
        this.setStatusText(this.obsPublishError);
      } finally {
        this.obsPublishing = false;
        this.syncDraftBar();
      }
    }

    async saveSingleTheme(payload) {
      const reply = await fetch('/api/visual', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      if (reply.status === 409) {
        const conflictData = await reply.json().catch(() => ({}));
        if (conflictData.config) this.config = conflictData.config;
        return { conflict: true, data: conflictData };
      }
      if (!reply.ok) throw new Error('HTTP ' + reply.status);
      const saved = await reply.json();
      if (saved.visual_state) {
        this.visualizer.syncVisualState(saved.visual_state);
        delete saved.visual_state;
      }
      this.config = saved;
      this.refresh();
      return { conflict: false, data: saved };
    }

    clearThemeConflictPrompt() {
      if (this.themeConflictBar) {
        this.themeConflictBar.hidden = true;
        this.themeConflictBar.replaceChildren();
      }
    }

    showThemeConflictPrompt({ name, localValue, serverTheme, fromDraft = false, selectEl = null }) {
      if (!this.themeConflictBar) return;
      let confirmingOverwrite = false;

      const doOverwrite = async () => {
        this.clearThemeConflictPrompt();
        if (fromDraft) {
          await this.applyObsDraft({ force: true });
        } else {
          try {
            await this.saveSingleTheme({ theme_upsert: { name, value: localValue, force: true } });
            if (selectEl) selectEl.value = name;
            this.setStatusText(`Тема «${name}» перезаписана вашей версией.`);
          } catch {
            this.setStatusText(`Не удалось перезаписать тему «${name}».`);
          }
        }
      };

      const renderConflict = () => {
        const saveCopyBtn = this.button(tr('conflict.save_copy', null, 'Сохранить как копию'), async () => {
          const existing = this.config?.themes || {};
          let copyName = `${name} (копия)`.slice(0, 48);
          let n = 2;
          while (Object.hasOwn(existing, copyName) && n < 20) {
            copyName = `${name} (${n})`.slice(0, 48);
            n += 1;
          }
          this.clearThemeConflictPrompt();
          try {
            const res = await this.saveSingleTheme({ theme_upsert: { name: copyName, value: localValue, expected_version: 0 } });
            if (!res.conflict) {
              if (fromDraft) this.discardObsDraft();
              if (selectEl) selectEl.value = copyName;
              this.setStatusText(`Сохранена отдельная копия: «${copyName}». Исходная тема и активный вывод OBS не изменены.`);
            }
          } catch {
            this.setStatusText('Не удалось сохранить копию темы.');
          }
        }, 'primary');

        const loadServerBtn = this.button(tr('conflict.load_server', null, 'Загрузить с сервера'), () => {
          this.clearThemeConflictPrompt();
          if (fromDraft && serverTheme) {
            const { enabled, musicOnly, musicDevice, musicDeviceName, autoHide, hideDelay } = this.config.overlay;
            this.obsDraft = { ...structuredClone(serverTheme), enabled, musicOnly, musicDevice, musicDeviceName, autoHide, hideDelay };
            this.obsDraftDirty = false;
            this.obsPublishError = '';
            this.clearObsDraftStorage();
            this.pushPreviewDraft();
            this.syncDraftBar();
            if (!this.preview || this.preview.hidden) this.dropCleanDraft();
          }
          this.refresh();
          this.setStatusText(`Загружена актуальная версия темы «${name}» с сервера.`);
        });

        const nodes = [
          make('span', '', tr('conflict.msg', { name }, `Конфликт темы «${name}»: в другой вкладке уже сохранена более новая версия.`)),
          saveCopyBtn,
          loadServerBtn,
        ];
        if (!confirmingOverwrite) {
          nodes.push(this.button(tr('conflict.overwrite', null, 'Перезаписать моей'), () => {
            confirmingOverwrite = true;
            renderConflict();
          }, 'danger-btn'));
        } else {
          nodes.push(
            this.button(tr('conflict.confirm_overwrite', { name }, `Подтвердить перезапись «${name}»`), doOverwrite, 'danger-btn'),
            this.button(tr('btn.cancel', null, 'Отмена'), () => {
              confirmingOverwrite = false;
              renderConflict();
            }),
          );
        }
        this.themeConflictBar.replaceChildren(...nodes);
      };

      renderConflict();
      this.themeConflictBar.hidden = false;
    }

    // A draft with no unpublished edits is only a preview: forget it once nothing shows it.
    dropCleanDraft() {
      if (!this.obsDraft || this.obsDraftDirty) return;
      this.obsDraft = null;
      this.obsDraftThemeName = '';
      this.obsPublishError = '';
    }

    discardObsDraft() {
      if (!this.obsDraft && !this.obsDraftDirty) return;
      const hadTheme = this.obsDraftThemeName;
      this.obsDraft = null;
      this.obsDraftDirty = false;
      this.obsDraftRestored = false;
      this.obsDraftThemeName = '';
      this.obsDraftSeq += 1;
      this.obsPublishError = '';
      this.clearObsDraftStorage();
      this.syncDraftBar();
      this.pushPreviewDraft();
      this.refresh();
      this.setStatusText(hadTheme
        ? `Черновик темы «${hadTheme}» удалён — в OBS осталась опубликованная версия.`
        : 'Черновик удалён — возвращена текущая раскладка OBS.');
    }

    syncDraftBar() {
      const targetTheme = this.obsDraftThemeName || '';
      if (this.studioContextPill) {
        this.studioContextPill.textContent = this.obsDraftDirty
          ? (targetTheme ? `${tr('obs.studio.draft_short', null, 'OBS · черновик')} · «${targetTheme}»` : tr('obs.studio.draft_short', null, 'OBS · черновик'))
          : tr('obs.studio.live_short', null, 'OBS · активная');
        this.studioContextPill.classList.toggle('is-draft', this.obsDraftDirty);
      }
      if (!this.draftBar) return;
      this.draftBar.hidden = !this.obsDraftDirty;
      if (!this.obsDraftDirty) {
        this.syncNarrowStudioBar();
        return;
      }
      const scopeDesc = targetTheme ? `«${targetTheme}»` : tr('obs.studio.general', null, 'раскладки');
      const defaultMsg = `${tr('obs.studio.draft', null, 'Черновик (не в эфире)')} · ${scopeDesc}`;
      const msg = this.obsPublishError
        ? this.obsPublishError
        : (this.obsPublishing ? tr('obs.studio.publishing', null, 'Публикуем…') : defaultMsg);
      const applyLabel = this.obsPublishing
        ? tr('obs.studio.publishing', null, 'Публикуем…')
        : (this.obsPublishError
          ? tr('wizard.save_retry_btn', null, 'Повторить')
          : (targetTheme ? tr('obs.studio.publish_theme', { name: targetTheme }, `Опубликовать «${targetTheme}»`) : tr('obs.studio.publish', null, 'Применить в OBS')));
      const applyBtn = this.button(applyLabel, () => this.applyObsDraft(), 'primary');
      applyBtn.disabled = this.obsPublishing;
      const cancelBtn = this.button(tr('obs.studio.discard', null, 'Удалить черновик'), () => this.discardObsDraft());
      cancelBtn.disabled = this.obsPublishing;
      const acts = make('div', 'visual-actions');
      acts.append(applyBtn, cancelBtn);
      this.draftBar.classList.toggle('is-error', Boolean(this.obsPublishError));
      this.draftBar.replaceChildren(make('span', '', msg), acts);
      this.syncNarrowStudioBar();
    }

    syncNarrowStudioBar() {
      const targetTheme = this.obsDraftThemeName || '';
      const activeStudio = Boolean(!this.preview?.hidden && this.editActive);
      const previewOpen = Boolean(!this.preview?.hidden);
      // The open editor's pinned head carries the draft state and its actions.
      if (this.draftBar) this.draftBar.hidden = !this.obsDraftDirty || previewOpen;
      if (this.studioPinnedHead) {
        const showHead = Boolean(previewOpen || this.obsDraftDirty);
        this.studioPinnedHead.hidden = !showHead;
        if (showHead) {
          const themeLbl = targetTheme ? tr('obs.studio.theme', { name: targetTheme }, `Тема: «${targetTheme}»`) : tr('obs.studio.general', null, 'Общий макет OBS');
          const basePill = this.obsDraftDirty ? tr('obs.studio.draft', null, 'Черновик (не опубликован)') : tr('obs.studio.live', null, 'Активная раскладка');
          const pillText = this.demoActive ? `${basePill} · Демо` : basePill;
          const meta = make('div', 'studio-pinned-meta');
          meta.append(
            make('span', 'studio-theme-name', themeLbl),
            make('span', 'studio-context-pill' + (this.obsDraftDirty ? ' is-draft' : ''), pillText),
          );
          const pubLbl = this.obsPublishing
            ? tr('obs.studio.publishing', null, 'Публикуем…')
            : this.obsPublishError ? tr('wizard.save_retry_btn', null, 'Повторить') : (targetTheme ? tr('obs.studio.publish_theme', { name: targetTheme }, `Опубликовать «${targetTheme}»`) : tr('obs.studio.publish', null, 'Применить в OBS'));
          if (this.obsPublishError) {
            const err = make('span', 'studio-head-error', this.obsPublishError);
            err.setAttribute('role', 'alert');
            meta.append(err);
          }
          const pubBtn = this.button(pubLbl, () => this.applyObsDraft(), 'primary studio-head-publish-btn');
          pubBtn.disabled = !this.obsDraftDirty || this.obsPublishing;
          const headActs = make('div', 'studio-head-actions');
          if (this.obsDraftDirty) {
            const discardBtn = this.button(tr('obs.studio.discard', null, 'Удалить черновик'), () => this.discardObsDraft());
            discardBtn.disabled = this.obsPublishing;
            headActs.append(discardBtn);
          }
          headActs.append(pubBtn);
          this.studioPinnedHead.replaceChildren(meta, headActs);
        }
      }
      if (!this.studioNarrowBar) return;
      const show = Boolean(activeStudio || this.obsDraftDirty);
      this.studioNarrowBar.hidden = !show;
      if (!show) return;
      const statusText = this.obsDraftDirty
        ? (targetTheme ? `${tr('obs.studio.draft_short', null, 'Черновик')} · «${targetTheme}»` : tr('obs.studio.draft_short', null, 'Черновик OBS'))
        : (targetTheme ? `${tr('obs.studio.live_short', null, 'Активная')} · «${targetTheme}»` : tr('obs.studio.live', null, 'Активная раскладка'));
      const pill = make('span', 'studio-context-pill' + (this.obsDraftDirty ? ' is-draft' : ''), statusText);
      const applyLbl = this.obsPublishing
        ? tr('obs.studio.publishing', null, 'Публикуем…')
        : (targetTheme ? tr('obs.studio.publish_theme', { name: targetTheme }, `Опубликовать «${targetTheme}»`) : tr('obs.studio.publish', null, 'Применить в OBS'));
      const btn = this.button(applyLbl, () => this.applyObsDraft(), 'primary');
      btn.disabled = !this.obsDraftDirty || this.obsPublishing;
      this.studioNarrowBar.replaceChildren(pill, btn);
    }

    queueOverlayPatch(patch) {
      fetch('/api/visual', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ overlay_patch: patch }),
      }).catch(() => {});
    }

    setStatusText(text) {
      for (const el of this.statusEls || []) el.textContent = text;
      this.placeOverlayStatus();
    }

    setStatusNodes(builder) {
      for (const el of this.statusEls || []) el.replaceChildren(...builder());
      this.placeOverlayStatus();
    }

    /** Remembers the block of the OBS tab the user last touched: its status line appears right under it. */
    trackStatusAnchor() {
      const root = this.overlayRoot;
      if (!root || root._statusAnchorBound || typeof root.addEventListener !== 'function') return;
      root._statusAnchorBound = true;
      const remember = e => {
        const target = e.target;
        if (!target?.closest || target.closest('.overlay-status')) return;
        let block = target.closest('.studio-pinned-head, .studio-rail, .studio-top-bar, .preset-box .visual-actions, .visual-actions, .quick-layout-row, .seg-group, .lrc-status-card, .visual-field, .settings-search-box');
        if (block?.classList.contains('visual-field') && block.parentElement?.matches?.('.visual-grid, .settings-group-list, .obs-size-row')) {
          block = block.parentElement;
        }
        if (block?.classList.contains('seg-group') && block.parentElement?.matches?.('.obs-preview-head')) block = block.parentElement;
        if (block) this._statusAnchor = block;
      };
      root.addEventListener('pointerdown', remember, true);
      root.addEventListener('focusin', remember, true);
    }

    placeOverlayStatus() {
      const status = this.overlayStatusEl;
      const anchor = this._statusAnchor;
      if (!status || !this.overlayRoot) return;
      // A block that is now hidden (closed editor, collapsed section) would hide the status too: fall back to the preview header, or the end of the card.
      const visible = anchor?.isConnected && this.overlayRoot.contains?.(anchor) && anchor.getClientRects?.().length > 0;
      if (!visible) {
        const head = this.obsPreviewHead;
        if (head?.isConnected && head.getClientRects?.().length > 0) {
          if (head.nextElementSibling !== status) head.after(status);
        } else if (this.overlayRoot.lastElementChild !== status) {
          this.overlayRoot.append(status);
        }
        return;
      }
      if (anchor.nextElementSibling !== status) anchor.after(status);
    }

    updateCurrentTrack(track) {
      this.currentTrack = track || null;
      this.refreshLrcCard();
    }

    async load() {
      try {
        const reply = await fetch('/api/visual', { cache: 'no-store' });
        if (!reply.ok) throw new Error();
        this.config = await reply.json();
        if (!this.config.widget) this.config.widget = {};
        if (this.config.visual_state) {
          this.visualizer.syncVisualState(this.config.visual_state);
          delete this.config.visual_state;
        }
        if (this.legacyStyle && this.config.visual.style === 'auto' && this.legacyStyle !== 'auto') {
          this.config.visual.style = this.legacyStyle;
          this.queue('visual');
        }
        this.restoreObsDraftFromStorage();
        this.build();
        this.refresh();
        this.apply();
        this.pollWidgetStatus();
      } catch {
        this.setStatusText('Не удалось загрузить настройки визуализации.');
      }
    }

    async pollWidgetStatus() {
      try {
        const resp = await fetch('/api/visual/window', { cache: 'no-store' });
        if (!resp.ok) return;
        const data = await resp.json();
        this.widgetOpen = Boolean(data.open);
        if (data.widget && this.config) {
          this.config.widget = { ...this.config.widget, ...data.widget };
        }
        this.syncWidgetActionButtons();
      } catch {}
    }

    setDevices(devices) {
      const choices = devices.filter(device => device.kind === 'loopback' && !device.is_default);
      this.deviceChoices = [['', 'Выход не выбран'], ...choices.map(device => [device.id, device.name])];
      this.refreshDevices();
    }

    refreshDevices() {
      if (!this.deviceControl || !this.config) return;
      const saved = this.config.overlay.musicDevice;
      const options = [...this.deviceChoices];
      if (saved && !options.some(([id]) => id === saved)) options.push([saved, this.config.overlay.musicDeviceName || 'Недоступный выход']);
      setOptions(this.deviceControl, options);
      this.deviceControl.value = saved;
    }

    setQuickStyle(style) {
      if (!this.config) { this.visualizer.setManualStyle(style); return; }
      this.config.visual.style = style;
      if (style !== 'auto' && this.config.visual.mixStyle === 'auto') {
        this.config.visual.mixStyle = 'none';
      }
      this.changed('visual');
    }

    setStyle(style) { this.setQuickStyle(style); }

    section(parent, title, open = false, { proOnly = false } = {}) {
      const details = make('details', 'visual-section');
      if (open) details.open = true;
      if (proOnly) details.setAttribute('data-pro-only', '1');
      details.append(make('summary', '', title));
      const body = make('div', 'visual-section-content');
      details.append(body);
      parent.append(details);
      return body;
    }

    revealLocalProTarget(el) {
      let cur = el;
      while (cur && typeof cur.getAttribute === 'function') {
        if (cur.getAttribute('data-pro-only') === '1') {
          cur.setAttribute('data-pro-revealed', '1');
        }
        cur = cur.parentElement;
      }
    }

    makeProLinkRow(scopeContainer = null) {
      const wrap = make('div', 'visual-actions');
      wrap.setAttribute('data-std-only', '1');
      wrap.style.marginTop = '8px';
      let expanded = false;
      const showLabel = tr('settings.advanced_section_show', null, 'Расширенные параметры этого раздела ▾');
      const hideLabel = tr('settings.advanced_section_hide', null, 'Скрыть расширенные параметры раздела ▴');
      const btn = this.button(showLabel, () => {
        const host = scopeContainer || wrap.parentElement;
        if (!host) return;
        expanded = !expanded;
        for (const node of host.querySelectorAll('[data-pro-only="1"]')) {
          if (expanded) node.setAttribute('data-pro-revealed', '1');
          else node.removeAttribute('data-pro-revealed');
        }
        btn.setAttribute('aria-expanded', String(expanded));
        btn.textContent = expanded ? hideLabel : showLabel;
      });
      btn.setAttribute('aria-expanded', 'false');
      wrap.append(btn);
      return wrap;
    }

    rebuildLocalized() {
      if (!this.config) return;
      const prevSub = this.overlaySubTab;
      const prevPreview = !this.preview?.hidden;
      const prevEdit = this.editActive;
      this.closePreview();
      this.build();
      if (prevSub === 'windows') this.switchOverlaySub?.('windows');
      this.refresh();
      if (prevPreview && this.previewButton) {
        this.togglePreview(this.previewButton, prevEdit);
      }
    }

    button(label, action, extraClass = '') {
      const button = make('button', ('ctrl-btn ' + extraClass).trim(), label);
      button.type = 'button';
      button.addEventListener('click', action);
      return button;
    }

    // Icon-only button: the label is its tooltip and its name for screen readers.
    iconButton(name, label, action) {
      const button = this.button('', action, 'icon-btn');
      button.innerHTML = ICONS[name];
      button.title = label;
      button.setAttribute('aria-label', label);
      return button;
    }

    field(parent, group, key, label, type, extra, opts = {}) {
      const row = make('label', type === 'checkbox' ? 'visual-field is-check' : 'visual-field');
      if (opts?.proOnly) row.setAttribute('data-pro-only', '1');
      row.append(make('span', '', label));
      let control, numInput = null;
      if (type === 'select') {
        control = make('select', 'ctrl-select');
        setOptions(control, extra);
        row.append(control);
      } else if (type === 'range') {
        const [min, max, step = .01] = extra;
        const wrap = make('div', 'visual-range-wrap');
        control = make('input', 'visual-range');
        control.type = 'range';
        Object.assign(control, { min, max, step });
        numInput = make('input', 'visual-num-input');
        numInput.type = 'number';
        numInput.min = String(Math.round(min * 100));
        numInput.max = String(Math.round(max * 100));
        numInput.step = String(step >= .1 ? Math.round(step * 100) : 1);
        numInput.setAttribute('aria-label', label + ' (%)');
        const unit = make('span', 'visual-unit', '%');
        wrap.append(control, numInput, unit);
        row.append(wrap);
      } else {
        control = make('input', type === 'text' ? 'visual-name' : '');
        control.type = type;
        if (type === 'number') {
          const [min, max, step = 1] = extra;
          Object.assign(control, { min, max, step });
        }
        row.append(control);
      }
      parent.append(row);
      const entry = { group, key, control, type, numInput, row, searchLabel: opts?.searchLabel || '' };
      this.fields.push(entry);
      this.fieldMap.set(group + '.' + key, entry);

      const applyValue = value => {
        if (typeof value === 'number' && !Number.isFinite(value)) { this.refresh(); return; }
        const coerced = (type === 'select' && NUMERIC_SELECT_KEYS.has(key)) ? Number(value) : value;
        const stageOverlay = group === 'overlay' && !LIVE_ONLY_OVERLAY_KEYS.has(key) && this.isObsDraftMode();
        if (stageOverlay) {
          const updates = { [key]: coerced };
          if (['x', 'y'].includes(key)) Object.assign(updates, { anchor: 'free', freeDragged: true });
          if (key === 'anchor' && coerced === 'free') updates.freeDragged = true;
          if (key === 'textWrap') updates.marquee = coerced === 'marquee';
          if (numInput && document.activeElement !== numInput) numInput.value = String(Math.round(coerced * 100));
          this.stageObsDraft(updates);
          return;
        }
        this.setValue(group, key, coerced);
        if (group === 'overlay' && LIVE_ONLY_OVERLAY_KEYS.has(key) && this.obsDraft) {
          this.obsDraft[key] = coerced;
        }
        if (group === 'overlay' && ['x', 'y'].includes(key)) Object.assign(this.config.overlay, { anchor: 'free', freeDragged: true });
        if (group === 'overlay' && key === 'textWrap') this.config.overlay.marquee = coerced === 'marquee';
        if (group === 'overlay' && key === 'mode') this.refresh();
        if (group === 'overlay' && key === 'anchor' && coerced === 'free') this.config.overlay.freeDragged = true;
        if (group === 'visual' && key === 'style') this.onStyle(coerced || 'auto');
        // Auto-lift bgOpacity if user enables glass/custom background or trackCardBg while bgOpacity is near 0
        if (group === 'widget') {
          const w = this.config.widget;
          if ((key === 'background' && (coerced === 'glass' || coerced === 'custom')) || (key === 'trackCardBg' && coerced)) {
            if (Number(w.bgOpacity ?? 0) < 0.12) {
              w.bgOpacity = 0.72;
              const bgOpEntry = this.fieldMap.get('widget.bgOpacity');
              if (bgOpEntry?.control) bgOpEntry.control.value = '0.72';
              if (bgOpEntry?.numInput) bgOpEntry.numInput.value = '72';
            }
          }
        }
        if (numInput && document.activeElement !== numInput) numInput.value = String(Math.round(coerced * 100));
        this.syncConditionalControls();
        this.changed(group === 'effects' ? 'visual' : group, false);
      };

      control.addEventListener(type === 'range' || type === 'color' ? 'input' : 'change', () => {
        const value = type === 'checkbox' ? control.checked
          : ['range', 'number'].includes(type) ? control.valueAsNumber : control.value;
        applyValue(value);
      });

      if (numInput) {
        const [min, max] = extra;
        const commitNum = () => {
          const pct = numInput.valueAsNumber;
          if (!Number.isFinite(pct)) return;
          const clamped = Math.max(min, Math.min(max, pct / 100));
          control.value = String(clamped);
          applyValue(clamped);
        };
        numInput.addEventListener('input', commitNum);
        numInput.addEventListener('change', () => {
          const pct = numInput.valueAsNumber;
          if (!Number.isFinite(pct)) {
            const src = group === 'effects'
              ? this.config.visual.effects
              : (group === 'overlay' && !LIVE_ONLY_OVERLAY_KEYS.has(key) ? this.getOverlayModel() : this.config[group]);
            const cur = src?.[key] ?? min;
            numInput.value = String(Math.round(cur * 100));
            return;
          }
          const clamped = Math.max(min, Math.min(max, pct / 100));
          numInput.value = String(Math.round(clamped * 100));
          control.value = String(clamped);
          applyValue(clamped);
        });
      }
      return control;
    }

    setValue(group, key, value) {
      const target = group === 'effects' ? this.config.visual.effects : this.config[group];
      target[key] = value;
    }

    grid(parent) {
      const grid = make('div', 'visual-grid');
      parent.append(grid);
      return grid;
    }

    colorFields(parent, group) {
      for (const [key, label] of [['c1', 'Основной'], ['c2', 'Дополнительный'], ['c3', 'Акцент']]) {
        this.field(parent, group, key, label, 'color');
      }
    }

    presetControls(parent, theme) {
      const collection = theme ? 'themes' : 'presets';
      const kindLabel = theme ? 'тему' : 'пресет';
      const wrap = make('div', 'preset-box');
      const row = make('div', 'visual-actions');
      const select = make('select', 'ctrl-select');
      select.setAttribute('aria-label', theme ? 'Тема оверлея' : 'Пресет визуализации');
      const name = make('input', 'visual-name');
      name.type = 'text';
      name.maxLength = 48;
      name.placeholder = theme ? 'Имя новой темы' : 'Имя нового пресета';
      name.setAttribute('aria-label', name.placeholder);

      const undoBar = make('div', 'undo-bar');
      undoBar.hidden = true;
      let deletedBackup = null;

      const snapshotCurrent = () => theme
        ? { ...this.getOverlayModel(), enabled: false, musicDevice: '', musicDeviceName: '', musicOnly: false }
        : structuredClone(this.config.visual);

      const applyBtn = this.button('Применить', () => {
        const item = this.config[collection][select.value];
        if (!Object.hasOwn(this.config[collection], select.value)) return;
        if (theme) {
          if (this.isObsDraftMode()) {
            const { enabled, musicOnly, musicDevice, musicDeviceName, autoHide, hideDelay } = this.config.overlay;
            this.stageObsDraft({ ...structuredClone(item), enabled, musicOnly, musicDevice, musicDeviceName, autoHide, hideDelay });
            this.setStatusText(`Тема «${select.value}» загружена в предпросмотр — нажмите «Применить в OBS».`);
            return;
          }
          const { enabled, musicOnly, musicDevice, musicDeviceName, autoHide, hideDelay } = this.config.overlay;
          this.config.overlay = { ...item, enabled, musicOnly, musicDevice, musicDeviceName, autoHide, hideDelay };
        } else this.config.visual = structuredClone(item);
        this.changed(theme ? 'overlay' : 'visual');
        this.setStatusText(`Применено: «${select.value}».`);
      });

      const updateSelected = this.button('Обновить выбранный', () => {
        const sel = select.value;
        if (!sel || !Object.hasOwn(this.config[collection], sel)) {
          this.setStatusText(`Сначала выберите существующий ${kindLabel} из списка.`);
          return;
        }
        if (theme) {
          // Keep published named theme isolated from draft edits until explicit publish!
          const { enabled, musicOnly, musicDevice, musicDeviceName, autoHide, hideDelay } = this.config.overlay;
          this.stageObsDraft(
            { ...snapshotCurrent(), enabled, musicOnly, musicDevice, musicDeviceName, autoHide, hideDelay },
            { themeName: sel },
          );
          this.setStatusText(`Обновление темы «${sel}» сохранено в черновик — эфир OBS не изменён до нажатия «Опубликовать «${sel}»».`);
          return;
        }
        this.config[collection] = { ...this.config[collection], [sel]: snapshotCurrent() };
        this.queue(collection);
        this.setStatusText(`Обновлено: «${sel}».`);
      });

      const saveNew = this.button('Сохранить как новый', async () => {
        const text = name.value.trim();
        if (!text) { name.focus(); this.setStatusText(`Введите имя, чтобы сохранить новый ${kindLabel}.`); return; }
        const items = this.config[collection];
        if (Object.hasOwn(items, text)) {
          this.setStatusText(`«${text}» уже существует — введите другое имя или нажмите «Обновить выбранный».`);
          select.value = text;
          syncButtons();
          return;
        }
        if (Object.keys(items).length >= 24) {
          this.setStatusText('Можно сохранить до 24 вариантов.');
          return;
        }
        const snapVal = snapshotCurrent();
        if (theme) {
          try {
            const res = await this.saveSingleTheme({ theme_upsert: { name: text, value: snapVal, expected_version: 0 } });
            if (res.conflict) {
              this.showThemeConflictPrompt({
                name: text,
                localValue: snapVal,
                serverTheme: res.data?.server_theme || null,
                fromDraft: false,
                selectEl: select,
              });
              this.refreshPresets();
              syncButtons();
              return;
            }
            this.refreshPresets();
            select.value = text;
            name.value = '';
            syncButtons();
            this.setStatusText(`Сохранено как новый: «${text}».`);
          } catch {
            this.setStatusText(`Не удалось сохранить тему «${text}».`);
          }
          return;
        }
        this.config[collection] = { ...items, [text]: snapVal };
        this.queue(collection);
        this.refreshPresets();
        select.value = text;
        name.value = '';
        syncButtons();
        this.setStatusText(`Сохранено как новый: «${text}».`);
      });

      const remove = this.button('Удалить', async () => {
        const sel = select.value;
        if (!sel || !Object.hasOwn(this.config[collection], sel)) return;
        if (remove.dataset.confirmPending !== '1') {
          remove.dataset.confirmPending = '1';
          remove.textContent = `Точно удалить «${sel}»?`;
          clearTimeout(remove._confirmTimer);
          remove._confirmTimer = setTimeout(() => {
            delete remove.dataset.confirmPending;
            remove.textContent = 'Удалить';
          }, 3600);
          return;
        }
        clearTimeout(remove._confirmTimer);
        delete remove.dataset.confirmPending;
        remove.textContent = 'Удалить';
        deletedBackup = { name: sel, value: structuredClone(this.config[collection][sel]) };
        if (theme) {
          if (this.obsDraftThemeName === sel) {
            this.obsDraftThemeName = '';
            this.saveObsDraftToStorage();
            this.syncDraftBar();
          }
          try {
            await this.saveSingleTheme({ theme_delete: { name: sel } });
          } catch {
            this.setStatusText(`Не удалось удалить тему «${sel}».`);
            return;
          }
        } else {
          const copy = { ...this.config[collection] };
          delete copy[sel];
          this.config[collection] = copy;
          this.queue(collection);
        }
        this.refreshPresets();
        syncButtons();
        if (theme) {
          this.setStatusText(`Тема «${sel}» удалена из списка — подключённые источники OBS сохраняют последний опубликованный макет.`);
        }
        undoBar.replaceChildren(
          make('span', '', `Удалено «${sel}».`),
          this.button('Отменить удаление', async () => {
            if (!deletedBackup) return;
            const restoredName = deletedBackup.name;
            const restoredValue = deletedBackup.value;
            deletedBackup = null;
            undoBar.hidden = true;
            clearTimeout(this.undoTimers[collection]);
            if (theme) {
              try {
                await this.saveSingleTheme({ theme_upsert: { name: restoredName, value: restoredValue, force: true } });
              } catch {
                this.setStatusText(`Не удалось восстановить тему «${restoredName}».`);
                return;
              }
            } else {
              this.config[collection] = { ...this.config[collection], [restoredName]: restoredValue };
              this.queue(collection);
            }
            this.refreshPresets();
            select.value = restoredName;
            syncButtons();
            this.setStatusText(`Восстановлено: «${restoredName}».`);
          }),
        );
        undoBar.hidden = false;
        clearTimeout(this.undoTimers[collection]);
        this.undoTimers[collection] = setTimeout(() => { undoBar.hidden = true; deletedBackup = null; }, 8500);
      }, 'danger-btn');

      let copyThemeUrlBtn = null;
      if (theme) {
        copyThemeUrlBtn = this.button('Скопировать ссылку этой темы', async () => {
          const sel = select.value;
          if (!sel || !Object.hasOwn(this.config[collection] || {}, sel)) return;
          const themeUrl = overlayLink + '?theme=' + encodeURIComponent(sel);
          try {
            if (!navigator.clipboard?.writeText) throw new Error();
            await navigator.clipboard.writeText(themeUrl);
            this.setStatusText(`Ссылка темы «${sel}» скопирована — вставьте её в отдельный Browser Source OBS.`);
          } catch {
            if (typeof window.copyTextWithFeedback === 'function') {
              window.copyTextWithFeedback(themeUrl, copyThemeUrlBtn, 'Скопировать ссылку этой темы');
            } else {
              this.setStatusText('Ссылка темы: ' + themeUrl);
            }
          }
        });
      }

      // Actions on a saved item appear once one is picked; until then a line says what to do.
      const hint = make('p', 'visual-help preset-hint');
      const syncButtons = () => {
        const items = this.config?.[collection] || {};
        const hasSel = Boolean(select.value && Object.hasOwn(items, select.value));
        for (const b of [applyBtn, updateSelected, remove, copyThemeUrlBtn]) {
          if (!b) continue;
          b.disabled = !hasSel;
          b.hidden = !hasSel;
        }
        hint.hidden = hasSel;
        const empty = Object.keys(items).length === 0;
        select.hidden = empty;
        hint.textContent = empty
          ? (theme ? tr('preset.hint.empty_theme', null, 'Тем пока нет. Введите имя ниже и сохраните текущие настройки как тему.')
            : tr('preset.hint.empty_preset', null, 'Пресетов пока нет. Введите имя ниже и сохраните текущие настройки как пресет.'))
          : (theme ? tr('preset.hint.pick_theme', null, 'Выберите тему в списке, чтобы применить, обновить, скопировать ссылку или удалить её.')
            : tr('preset.hint.pick_preset', null, 'Выберите пресет в списке, чтобы применить, обновить или удалить его.'));
      };
      select.addEventListener('change', syncButtons);
      this.pickers.push({ collection, select, syncButtons });
      row.append(select, applyBtn, updateSelected);
      if (copyThemeUrlBtn) row.append(copyThemeUrlBtn);
      // Deleting stands apart from applying and updating.
      remove.classList.add('preset-delete');
      row.append(remove);
      const saveRow = make('div', 'visual-actions');
      saveRow.append(name, saveNew);
      wrap.append(row, hint, saveRow, undoBar);
      syncButtons();
      if (theme) {
        this.themeConflictBar = make('div', 'visual-undo-bar theme-conflict-bar');
        this.themeConflictBar.hidden = true;
        wrap.append(this.themeConflictBar);
      }
      parent.append(wrap);
    }

    build() {
      if (this.visualRoot) this.visualRoot.replaceChildren();
      if (this.overlayRoot && this.overlayRoot !== this.visualRoot) this.overlayRoot.replaceChildren();
      this.fields = [];
      this.fieldMap.clear();
      this.pickers = [];
      this.statusEls = [];

      // ── 1. SPHERE / VISUALIZER TAB CONTROLS ──
      this.effectLab?.mountSearchAndPins(this.visualRoot);
      this.visualSyncDiag = make('div', 'sync-diag-line');
      this.visualRoot.append(this.visualSyncDiag);

      const visual = this.isSplit
        ? this.section(this.visualRoot, tr('vis.sec.appearance', null, 'Общий вид и реакция сферы'), true)
        : this.section(this.visualRoot, tr('vis.sec.appearance', null, 'Визуализация'), true);
      visual.append(make('div', 'scope-bar', tr('vis.scope.all', null, 'Применяется: во всех синхронизированных окнах')));
      const basic = this.grid(visual);
      this.field(basic, 'visual', 'style', tr('vis.field.style', null, 'Стиль сферы'), 'select', styleOptions);
      this.field(basic, 'visual', 'palette', tr('vis.field.palette', null, 'Палитра'), 'select', paletteOptions);
      this.field(basic, 'visual', 'size', 'Размер сферы', 'range', [.35, 2.2]);
      this.field(basic, 'visual', 'profile', tr('vis.field.profile', null, 'Профиль качества'), 'select', profiles);
      this.field(basic, 'visual', 'particle', tr('vis.field.particle', null, 'Слой частиц'), 'select', window.HearShapeParticleModes);
      this.field(basic, 'effects', 'impulses', 'Импульсы (волны и кольца)', 'checkbox');
      this.field(basic, 'visual', 'impulseStrength', 'Сила удара и импульсов', 'range', [0, 2]);
      // Simple Standard color-shift selector (maps to colorAccentStrength + colorAccentInterval; Pro keeps exact sliders)
      const colorModeRow = make('label', 'visual-field');
      colorModeRow.setAttribute('data-std-only', '1');
      colorModeRow.append(make('span', '', tr('vis.field.colorMode', null, 'Смена цвета')));
      const colorModeSel = make('select', 'ctrl-select');
      setOptions(colorModeSel, [
        ['smooth', tr('vis.color_mode.smooth', null, 'Плавно')],
        ['beats', tr('vis.color_mode.beats', null, 'На сильных долях')],
        ['transitions', tr('vis.color_mode.transitions', null, 'На переходах')],
      ]);
      colorModeSel.addEventListener('change', () => {
        const v = this.config?.visual;
        if (!v) return;
        if (colorModeSel.value === 'smooth') {
          v.colorAccentStrength = 0.45;
          v.colorAccentInterval = 2.2;
        } else if (colorModeSel.value === 'transitions') {
          v.colorAccentStrength = 1.35;
          v.colorAccentInterval = 1.6;
        } else {
          v.colorAccentStrength = 1.0;
          v.colorAccentInterval = 0.85;
        }
        this.changed('visual', true);
      });
      colorModeRow.append(colorModeSel);
      basic.append(colorModeRow);
      this.colorModeSelect = colorModeSel;
      this.field(basic, 'visual', 'calm', tr('vis.field.calm', null, 'Спокойный режим'), 'checkbox');
      this.field(basic, 'visual', 'noFlash', tr('vis.field.noFlash', null, 'Отключить вспышки'), 'checkbox');
      // Pro-only sphere composition & renderer switches
      this.field(basic, 'visual', 'mixStyle', tr('vis.field.mixStyle', null, 'Второй стиль'), 'select', [
        ['none', 'Нет'], ['auto', tr('orb.style.auto', null, 'Авто')], ...styleOptions.slice(1),
      ], { proOnly: true });
      this.field(basic, 'visual', 'mix', tr('vis.field.mix', null, 'Доля второго стиля'), 'range', [0, .75], { proOnly: true });
      this.field(basic, 'visual', 'engine', tr('vis.field.engine', null, 'Движок рендеринга'), 'select', engineModes, { proOnly: true });
      this.field(basic, 'visual', 'milkdropPreset', tr('vis.field.milkdropPreset', null, 'Пресет MilkDrop'), 'select', milkdropPresets, { proOnly: true });
      this.field(basic, 'visual', 'vj', tr('vis.field.vj', null, 'Музыкальный VJ'), 'select', window.HearShapeDirectorModes, { proOnly: true });
      this.field(basic, 'visual', 'ring', tr('vis.field.ring', null, 'Спектральное кольцо'), 'select', rings, { proOnly: true });
      this.field(basic, 'visual', 'motion', tr('vis.field.motion', null, 'Движение'), 'select', motionModes, { proOnly: true });
      this.field(basic, 'visual', 'grain', tr('vis.field.grain', null, 'Кинематографическое зерно'), 'checkbox', null, { proOnly: true });

      this.motionSummary = make('div', 'motion-summary-badge');
      visual.append(this.motionSummary);

      this.visualCustomColors = this.grid(visual);
      this.colorFields(this.visualCustomColors, 'visual');
      visual.append(this.makeProLinkRow(this.visualRoot));

      // Performance section: simple FPS + panel preview + summary/links in Standard; fine renderScale/dprCap/overload in Pro
      const perfSec = this.section(visual, tr('vis.sec.perf', null, 'Производительность и FPS'), false);
      const makePerfGroup = (title, help = '', proOnly = false) => {
        const box = make('div', 'perf-group-box');
        if (proOnly) box.setAttribute('data-pro-only', '1');
        box.append(make('div', 'perf-group-title', title));
        const grid = this.grid(box);
        if (help) box.append(make('p', 'visual-help', help));
        perfSec.append(box);
        return grid;
      };

      const perfRes = makePerfGroup('Основное окно (Сфера)', 'Управляет целевым FPS и предпросмотром в панели; тонкое масштабирование и DPR доступны в Pro.');
      this.field(perfRes, 'visual', 'fps', tr('vis.field.fps', null, 'Лимит FPS сферы'), 'number', [15, 120, 1]);
      this.field(perfRes, 'visual', 'disablePanelPreview', 'Отключить предпросмотр в панели', 'checkbox');
      this.field(perfRes, 'visual', 'renderScale', 'Масштаб разрешения', 'range', [.5, 1.5, .05], { proOnly: true });
      this.field(perfRes, 'visual', 'dprCap', 'Лимит HiDPI / DPR', 'number', [1, 2.5, .25], { proOnly: true });

      // Single clear home: show live summary of OBS & Widget FPS with jump links instead of duplicating their controls here
      this.perfLinksStrip = make('div', 'perf-summary-strip');
      perfSec.append(this.perfLinksStrip);

      const perfParticles = makePerfGroup('Перегруз частиц', 'Ограничивает суммарный бюджет частиц и поведение при просадке FPS.', true);
      this.field(perfParticles, 'visual', 'particleMaxTotal', 'Общий лимит частиц', 'number', [60, 1200, 20]);
      this.field(perfParticles, 'visual', 'particleOverloadMode', 'Защита от перегруза', 'select', PARTICLE_OVERLOAD_OPTIONS);
      this.field(perfParticles, 'visual', 'particleOverloadFps', 'Порог перегруза (FPS)', 'number', [15, 60, 1]);

      const tuning = this.grid(this.section(visual, tr('vis.sec.tuning', null, 'Аудиореакция, плотность и цветовые акценты'), false, { proOnly: true }));
      for (const [key, label, min = 0, max = 2] of response) {
        this.field(tuning, 'visual', key, label, 'range', [min, max]);
      }
      this.field(tuning, 'visual', 'colorAccentInterval', 'Мин. интервал смены оттенка (с)', 'number', [.25, 4, .05]);
      tuning.parentElement.append(make('p', 'visual-help', 'На дропах и сильных долях оттенок смещается быстро; на серии ударов интервал удерживает палитру, передавая ритм формой.'));

      // Non-destructive Impulses details (Pro): master toggle lives in Basic above so it's never duplicated
      const impulseSection = this.section(visual, tr('vis.sec.impulses', null, 'Импульсы, волны и кольца'), false, { proOnly: true });
      this.impulseDetails = make('div', 'impulse-details');
      const impulseGrid = this.grid(this.impulseDetails);
      for (const [key, label] of impulseItems) this.field(impulseGrid, 'effects', key, label, 'checkbox');
      for (const [key, label, min, max] of impulseSliders) this.field(impulseGrid, 'visual', key, label, 'range', [min, max]);
      this.impulseDetails.append(this.button('Сбросить импульсы к пресету', () => {
        Object.assign(this.config.visual.effects, {
          impulses: true, waves: false, snareRings: true, echoRings: true,
          hatShimmer: true, glitchContour: true, vocalRibbons: true, instrumentWaves: true,
        });
        Object.assign(this.config.visual, { impulseStrength: 1, impulseReach: 1, impulseSpeed: 1 });
        this.changed('visual');
      }, 'danger-btn'));
      impulseSection.append(this.impulseDetails);

      const extras = this.grid(this.section(visual, tr('vis.sec.extras', null, 'Дополнительные эффекты'), false, { proOnly: true }));
      for (const [key, label] of effects) this.field(extras, 'effects', key, label, 'checkbox');

      const favorites = this.grid(this.section(visual, tr('vis.sec.favorites', null, 'Любимые стили VJ'), false, { proOnly: true }));
      this.favoriteControls = [];
      for (const [id, label] of styleOptions.slice(1)) {
        const row = make('label', 'visual-field');
        const checkbox = make('input');
        checkbox.type = 'checkbox';
        checkbox.checked = this.config.visual.favorites.includes(id);
        row.append(make('span', '', label), checkbox);
        favorites.append(row);
        this.favoriteControls.push([id, checkbox]);
        checkbox.addEventListener('change', () => {
          this.config.visual.favorites = this.favoriteControls.filter(([, input]) => input.checked).map(([key]) => key);
          this.changed('visual', false);
        });
      }

      const presetsSec = this.section(visual, tr('vis.sec.presets', null, 'Пресеты сферы'), false);
      this.presetControls(presetsSec, false);

      // Explicit reset scope confirmation for «Сбросить визуализацию»
      const resetVisScopeBox = make('div', 'reset-scope-box');
      resetVisScopeBox.hidden = true;
      const resetVisBtn = this.button(tr('vis.btn.reset_visual', null, 'Сбросить визуализацию'), () => {
        resetVisScopeBox.hidden = !resetVisScopeBox.hidden;
      }, 'danger-btn');
      const resetScopeText = make('div', '', 'Выберите область сброса визуализации:');
      const resetScopeActs = make('div', 'visual-actions');
      resetScopeActs.append(
        this.button('Сбросить базовый вид (Pro-слои сохранятся)', () => {
          const v = this.config.visual || {};
          Object.assign(v, {
            style: 'auto', palette: 'auto', size: 1, calm: false, noFlash: false,
            profile: 'auto', particle: 'auto',
          });
          if (v.effects) v.effects.impulses = true;
          resetVisScopeBox.hidden = true;
          this.changed('visual', true);
          this.setStatusText('Базовый вид сферы сброшен; Pro-слои, цвета и пресеты сохранены.');
        }, 'danger-btn'),
        this.button('Сбросить всю визуализацию (включая Pro-слои)', () => {
          this.config.visual = {};
          resetVisScopeBox.hidden = true;
          this.changed('visual', false);
          this.setStatusText('Все параметры визуализации (включая Pro-слои) сброшены к значениям по умолчанию.');
        }, 'danger-btn'),
        this.button('Отмена', () => { resetVisScopeBox.hidden = true; }),
      );
      resetVisScopeBox.append(resetScopeText, resetScopeActs);
      visual.append(resetVisBtn, resetVisScopeBox);

      this.effectLab?.mountTestStrip(this.visualRoot);
      this.effectLab?.mountLayerEditor(this.visualRoot);

      const visualStatus = make('div', 'visual-status');
      visualStatus.setAttribute('role', 'status');
      this.visualRoot.append(visualStatus);
      this.statusEls.push(visualStatus);
      this.status = visualStatus;

      // ── 2. OVERLAY TAB: SPLIT CLEANLY INTO "OBS" AND "ОКНА И ОБОИ" ──
      const overlayHost = this.isSplit
        ? make('div', 'visual-section-content')
        : this.section(this.overlayRoot, 'Оверлей и окна', true);
      if (this.isSplit && this.overlayRoot) this.overlayRoot.append(overlayHost);

      const subTabs = make('div', 'overlay-subtabs');
      subTabs.setAttribute('role', 'tablist');
      const tabObs = make('button', 'overlay-subtab active', tr('obs.tab.obs', null, 'OBS'));
      const tabWin = make('button', 'overlay-subtab', tr('obs.tab.windows', null, 'Окна и обои'));
      tabObs.type = 'button'; tabWin.type = 'button';
      tabObs.setAttribute('role', 'tab'); tabWin.setAttribute('role', 'tab');
      tabObs.setAttribute('aria-selected', 'true'); tabWin.setAttribute('aria-selected', 'false');
      subTabs.append(tabObs, tabWin);
      // Search covers both sub-tabs, so it sits above them.
      this.effectLab?.mountSearchAndPins(overlayHost);
      overlayHost.append(subTabs);

      const obsPane = make('div', 'overlay-subpane obs-pane');
      const winPane = make('div', 'overlay-subpane');
      winPane.hidden = true;
      overlayHost.append(obsPane, winPane);

      const switchSub = name => {
        this.overlaySubTab = name;
        const isObs = name === 'obs';
        obsPane.hidden = !isObs;
        winPane.hidden = isObs;
        tabObs.classList.toggle('active', isObs);
        tabWin.classList.toggle('active', !isObs);
        tabObs.setAttribute('aria-selected', String(isObs));
        tabWin.setAttribute('aria-selected', String(!isObs));
        if (!isObs) this.pollWidgetStatus();
      };
      this.switchOverlaySub = switchSub;
      tabObs.addEventListener('click', () => switchSub('obs'));
      tabWin.addEventListener('click', () => switchSub('windows'));

      // ── 2A. OBS PANE: one card, top to bottom: on/off, the OBS source, the preview, the composition ──
      this.obsSyncDiag = make('div', 'sync-diag-line');
      obsPane.append(this.obsSyncDiag);
      const obsEssential = make('div', 'overlay-card');
      this.field(obsEssential, 'overlay', 'enabled', tr('obs.enable', null, 'Включить оверлей OBS'), 'checkbox');

      // The link and the size the Browser Source in OBS needs.
      const sourceGroup = make('div', 'obs-card-group');
      sourceGroup.append(make('div', 'card-subhead', tr('obs.group.source', null, 'Источник Browser Source в OBS')));
      const link = make('input', 'visual-url');
      link.type = 'url';
      link.value = overlayLink;
      link.readOnly = true;
      link.setAttribute('aria-label', tr('obs.copy_url', null, 'Ссылка на OBS Overlay'));
      const linkRow = make('div', 'visual-actions');
      const copyButton = this.button(tr('obs.copy_url', null, 'Копировать ссылку'), () => {
        if (typeof window.copyTextWithFeedback === 'function') {
          window.copyTextWithFeedback(link.value, copyButton, tr('obs.copy_url', null, 'Копировать ссылку'));
        } else {
          link.focus(); link.select(); this.setStatusText(tr('obs.copy_url', null, 'Выделена ссылка для копирования.'));
        }
      });
      linkRow.append(link, copyButton);
      const sizeRow = make('div', 'obs-size-row');
      this.field(sizeRow, 'overlay', 'width', tr('obs.width', null, 'Ширина, px'), 'number', [240, 3840, 10]);
      this.field(sizeRow, 'overlay', 'height', tr('obs.height', null, 'Высота, px'), 'number', [160, 2160, 10]);
      sourceGroup.append(linkRow, sizeRow);

      // Preview: two labelled switches, what the panel shows and which sound drives it.
      const previewGroup = make('div', 'obs-card-group');
      const previewHead = make('div', 'obs-preview-head');
      this.obsPreviewHead = previewHead;
      const segGroup = (label, buttons) => {
        const group = make('div', 'seg-group');
        const seg = make('div', 'seg-control');
        seg.setAttribute('role', 'group');
        seg.setAttribute('aria-label', label);
        seg.append(...buttons);
        group.append(make('span', 'seg-label', label), seg);
        return group;
      };
      const previewOffButton = this.button(tr('obs.preview_off', null, 'Скрыт'), () => {
        if (!this.preview.hidden) this.closePreview();
      });
      const previewButton = this.button(tr('obs.preview_view', null, 'Просмотр'), () => {
        if (this.preview.hidden) this.togglePreview(previewButton, false);
        else if (this.editActive) this.togglePreviewEditor();
      });
      const editorBtn = this.button(tr('obs.layout_editor', null, 'Редактор размещения'), () => {
        if (!this.editActive) this.togglePreviewEditor();
      });
      this.previewOffButton = previewOffButton;
      this.previewButton = previewButton;
      this.editorButton = editorBtn;
      previewButton.setAttribute('aria-expanded', 'false');
      const signalLiveButton = this.button(tr('obs.signal.live', null, 'Живой звук'), () => {
        if (this.demoActive) this.toggleDemoScene();
      });
      const demoButton = this.button(tr('obs.signal.demo', null, 'Демо-трек'), () => {
        if (!this.demoActive) this.toggleDemoScene();
      });
      demoButton.title = tr('obs.signal.demo_title', null, 'Тестовый трек только в предпросмотре, эфир OBS не меняется');
      this.signalLiveButton = signalLiveButton;
      this.demoButton = demoButton;
      previewHead.append(
        segGroup(tr('obs.preview', null, 'Предпросмотр'), [previewOffButton, previewButton, editorBtn]),
        segGroup(tr('obs.signal', null, 'Сигнал'), [signalLiveButton, demoButton]),
      );
      previewGroup.append(previewHead);

      // View controls belong to the canvas: they live in its toolbar below.
      const zoomGroup = make('div', 'studio-zoom-group');
      this.zoomGroup = zoomGroup;
      const zoomOutBtn = this.iconButton('minus', tr('obs.zoom_out', null, 'Уменьшить холст'), () => this.stepPreviewZoom(-1));
      const zoomSel = make('select', 'ctrl-select studio-step-sel');
      setOptions(zoomSel, ZOOM_PRESET_OPTIONS);
      zoomSel.value = 'fit';
      zoomSel.setAttribute('aria-label', tr('obs.zoom', null, 'Масштаб'));
      zoomSel.addEventListener('change', () => this.setPreviewZoom(zoomSel.value));
      this.zoomSelect = zoomSel;
      const zoomInBtn = this.iconButton('plus', tr('obs.zoom_in', null, 'Увеличить холст'), () => this.stepPreviewZoom(1));
      const tallBtn = this.button(tr('obs.tall', null, 'Высокий холст'), () => {
        this.previewTall = !this.previewTall;
        tallBtn.setAttribute('aria-pressed', String(this.previewTall));
        tallBtn.classList.toggle('is-on', this.previewTall);
        this.preview?.classList.toggle('is-tall', this.previewTall);
        this.updatePreviewSize();
      });
      tallBtn.setAttribute('aria-pressed', String(Boolean(this.previewTall)));
      tallBtn.classList.toggle('is-on', Boolean(this.previewTall));
      tallBtn.title = tr('obs.tall_title', null, 'Растянуть холст по высоте');
      this.previewTallBtn = tallBtn;
      zoomGroup.append(make('span', 'studio-bar-label', tr('obs.zoom', null, 'Масштаб')), zoomOutBtn, zoomSel, zoomInBtn, tallBtn);

      this.draftBar = make('div', 'obs-draft-bar');
      this.draftBar.hidden = true;
      previewGroup.append(this.draftBar);

      this.previewHint = make('div', 'preview-live-hint');
      this.previewHint.hidden = true;
      previewGroup.append(this.previewHint);

      // 3-Column OBS Layout Studio (Pinned Theme/Publish Header + Top Toolbar + Left Elements/Locks + Center Canvas + Right Inspector)
      this.studioWrap = make('div', 'obs-studio-shell');
      this.studioWrap.hidden = true;
      this.studioPinnedHead = make('div', 'studio-pinned-head');
      this.studioPinnedHead.hidden = true;
      this.studioTopBar = make('div', 'studio-top-bar');
      this.studioContextPill = make('span', 'studio-context-pill', tr('obs.studio.live_short', null, 'OBS · активная'));
      this.studioUndoBtn = this.iconButton('undo', 'Отменить действие (Ctrl+Z)', () => this.sendStudioCmd({ cmd: 'undo' }));
      this.studioRedoBtn = this.iconButton('redo', 'Повторить (Ctrl+Y)', () => this.sendStudioCmd({ cmd: 'redo' }));
      this.studioUndoBtn.disabled = true;
      this.studioRedoBtn.disabled = true;
      this.studioGridControls = make('div', 'studio-grid-group');
      this.studioAlignGroup = make('div', 'studio-align-group');
      for (const [mode, name, tip] of ALIGN_BUTTONS) {
        this.studioAlignGroup.append(this.iconButton(name, tip, () => this.sendStudioCmd({ cmd: 'align', mode })));
      }
      this.studioEditTools = make('div', 'studio-edit-tools');
      this.studioEditTools.append(this.studioUndoBtn, this.studioRedoBtn, this.studioAlignGroup, this.studioGridControls);
      this.studioTopBar.append(this.studioContextPill, this.studioEditTools, zoomGroup);

      this.studioWorkspace = make('div', 'obs-studio-workspace');
      this.studioWorkspace.dataset.mobileDrawer = 'none';
      this.studioLeftRail = make('div', 'studio-rail studio-rail-left');
      const studioCenter = make('div', 'studio-canvas-col');
      this.preview = make('div', 'visual-preview');
      this.preview.hidden = true;
      this.preview.addEventListener('wheel', e => {
        if (!e.ctrlKey || this.preview.hidden) return;
        e.preventDefault();
        const stage = this.preview.querySelector('.preview-zoom-stage');
        const r = stage?.getBoundingClientRect?.();
        const fx = r && r.width ? (e.clientX - r.left) / r.width : .5;
        const fy = r && r.height ? (e.clientY - r.top) / r.height : .5;
        this.zoomPreviewAt(Math.exp(Math.max(-120, Math.min(120, -e.deltaY)) * .0035), fx, fy);
      }, { passive: false });
      studioCenter.append(this.preview);
      this.studioMobileBar = make('div', 'studio-mobile-bar');
      this.studioMobileBar.hidden = true;
      const setMobileDrawer = name => {
        const next = this.studioWorkspace.dataset.mobileDrawer === name ? 'none' : name;
        this.studioWorkspace.dataset.mobileDrawer = next;
        this.mobileLayersBtn?.classList.toggle('is-on', next === 'layers');
        this.mobileLayersBtn?.setAttribute('aria-expanded', String(next === 'layers'));
        this.mobilePropsBtn?.classList.toggle('is-on', next === 'props');
        this.mobilePropsBtn?.setAttribute('aria-expanded', String(next === 'props'));
      };
      this.mobileLayersBtn = this.button(tr('obs.studio.layers', null, 'Слои'), () => setMobileDrawer('layers'));
      this.mobilePropsBtn = this.button(tr('obs.studio.props', null, 'Свойства'), () => setMobileDrawer('props'));
      this.mobileLayersBtn.setAttribute('aria-expanded', 'false');
      this.mobilePropsBtn.setAttribute('aria-expanded', 'false');
      this.studioMobileBar.append(this.mobileLayersBtn, this.mobilePropsBtn);
      this.studioRightRail = make('div', 'studio-rail studio-rail-right');
      this.studioWorkspace.append(this.studioLeftRail, studioCenter, this.studioMobileBar, this.studioRightRail);
      this.studioNarrowBar = make('div', 'studio-narrow-bar');
      this.studioNarrowBar.hidden = true;
      this.studioWrap.append(this.studioPinnedHead, this.studioTopBar, this.studioWorkspace, this.studioNarrowBar);
      previewGroup.append(this.studioWrap);
      this.syncPreviewModeButtons();
      if (typeof ResizeObserver === 'function') {
        this.previewResizeObserver = new ResizeObserver(() => this.updatePreviewSize());
        this.previewResizeObserver.observe(this.preview);
      }

      // Composition: which elements make up the scene and how large and opaque it is.
      const layoutGroup = make('div', 'obs-card-group');
      layoutGroup.append(make('div', 'card-subhead', tr('obs.group.layout', null, 'Компоновка')));
      const quickRow = make('div', 'quick-layout-row');
      this.quickModeBtns = [];
      const quickObsLocalized = [
        ['now', tr('obs.preset.now', null, 'Сфера и трек')],
        ['orb', tr('obs.preset.orb', null, 'Только сфера')],
        ['text', tr('obs.preset.text', null, 'Только текст')],
        ['brb', tr('obs.preset.brb', null, 'Экран паузы')],
      ];
      for (const [modeId, modeLabel] of quickObsLocalized) {
        const b = this.button(modeLabel, () => {
          if (this.isObsDraftMode()) {
            this.stageObsDraft({ mode: modeId });
          } else {
            this.config.overlay.mode = modeId;
            this.changed('overlay');
          }
        }, 'quick-pill');
        b.dataset.modeId = modeId;
        quickRow.append(b);
        this.quickModeBtns.push(b);
      }
      layoutGroup.append(quickRow);
      const layoutGrid = this.grid(layoutGroup);
      this.field(layoutGrid, 'overlay', 'mode', 'Все компоновки OBS', 'select', obsModes);
      this.field(layoutGrid, 'overlay', 'size', 'Общий масштаб', 'range', [.25, 4.0]);
      this.field(layoutGrid, 'overlay', 'opacity', 'Непрозрачность', 'range', [0, 1]);
      obsEssential.append(sourceGroup, previewGroup, layoutGroup, this.makeProLinkRow(obsPane));
      obsPane.append(obsEssential);

      // Text and typography: four groups in two columns that balance by height (font + captions, colour + placement).
      const subgroup = (host, title, { proOnly = false } = {}) => {
        const box = make('div', 'settings-group');
        if (proOnly) box.setAttribute('data-pro-only', '1');
        box.append(make('div', 'settings-group-title', title));
        const list = make('div', 'settings-group-list');
        box.append(list);
        host.append(box);
        return list;
      };
      const typoSec = this.section(obsPane, tr('obs.sec.typo', null, 'Текст и типографика OBS'));
      const typoGroups = make('div', 'settings-groups');
      typoSec.append(typoGroups);
      const fontList = subgroup(typoGroups, tr('obs.group.font', null, 'Шрифт и размер'));
      this.field(fontList, 'overlay', 'font', 'Шрифт', 'select', fonts);
      this.field(fontList, 'overlay', 'fontWeight', 'Жирность', 'select', FONT_WEIGHT_OPTIONS, { proOnly: true });
      this.field(fontList, 'overlay', 'textTransform', 'Регистр', 'select', TEXT_TRANSFORM_OPTIONS, { proOnly: true });
      this.field(fontList, 'overlay', 'textScale', 'Размер текста', 'range', [.4, 4.0]);
      this.field(fontList, 'overlay', 'titleScale', 'Размер названия', 'range', [.4, 4.0], { proOnly: true });
      this.field(fontList, 'overlay', 'artistScale', 'Размер исполнителя', 'range', [.4, 4.0], { proOnly: true });
      this.field(fontList, 'overlay', 'lineHeight', 'Межстрочный интервал', 'number', [.85, 2.2, .05], { proOnly: true });
      this.field(fontList, 'overlay', 'letterSpacing', 'Межбуквенный интервал', 'number', [-.12, .35, .005], { proOnly: true });
      const captionList = subgroup(typoGroups, tr('obs.group.captions', null, 'Надписи'));
      this.field(captionList, 'overlay', 'branding', 'Подпись', 'text');
      this.field(captionList, 'overlay', 'message', 'Сообщение паузы / начала', 'text');
      this.field(captionList, 'overlay', 'viewerLang', 'Язык подписей для зрителей OBS', 'select', [
        ['inherit', 'Как в приложении'], ['ru', 'Русский'], ['en', 'English'],
        ['ko', '한국어'], ['ja', '日本語'], ['zh-Hans', '简体中文'],
      ]);
      const colorList = subgroup(typoGroups, tr('obs.group.color', null, 'Цвет и обводка'));
      this.field(colorList, 'overlay', 'text', 'Цвет заголовка', 'color');
      this.field(colorList, 'overlay', 'accent', 'Цвет исполнителя', 'color');
      for (const [key, label] of [
        ['gradientText', 'Градиент названия'], ['adaptiveContrast', 'Контрастный контур'], ['textShadow', 'Мягкая тень'],
      ]) this.field(colorList, 'overlay', key, label, 'checkbox');
      const placeList = subgroup(typoGroups, tr('obs.group.text_layout', null, 'Расположение текста'));
      this.field(placeList, 'overlay', 'trackLayout', 'Компоновка трека', 'select', TRACK_LAYOUT_OPTIONS, { proOnly: true });
      this.field(placeList, 'overlay', 'textAlign', 'Выравнивание', 'select', TEXT_ALIGN_OPTIONS);
      this.field(placeList, 'overlay', 'textValign', 'По вертикали', 'select', TEXT_VALIGN_OPTIONS);
      this.field(placeList, 'overlay', 'textWrap', 'Длинное название', 'select', TEXT_WRAP_OPTIONS);
      this.field(placeList, 'overlay', 'textMaxLines', 'Макс. строк', 'select', TEXT_MAX_LINES_OPTIONS, { proOnly: true });
      this.field(placeList, 'overlay', 'textPadding', 'Внутренние поля (px)', 'number', [0, 32, 1], { proOnly: true });
      this.field(placeList, 'overlay', 'textAnimation', 'Появление трека', 'select', [
        ['rise', 'Сдвиг и затухание'], ['fade', 'Плавная смена'], ['letters', 'По буквам'], ['none', 'Мгновенно'],
      ]);

      // Output quality and how the composition is anchored (FPS and profile in Standard; the rest in Pro)
      const allLayoutsSec = this.section(obsPane, tr('obs.sec.layouts', null, 'Качество и привязка OBS'), false);
      const allLayouts = this.grid(allLayoutsSec);
      this.field(allLayouts, 'overlay', 'profile', 'Профиль качества OBS', 'select', obsProfiles);
      this.field(allLayouts, 'overlay', 'fps', 'Лимит FPS OBS', 'number', [15, 120, 1]);
      this.field(allLayouts, 'overlay', 'renderScale', 'Качество разрешения OBS', 'range', [.5, 1.5, .05], { proOnly: true });
      this.field(allLayouts, 'overlay', 'anchor', 'Привязка композиции', 'select', anchors, { proOnly: true });
      this.field(allLayouts, 'overlay', 'gap', 'Зазор между элементами (%)', 'number', [0, 7, .1], { proOnly: true });
      const resetObsProfileRow = make('div', 'visual-actions');
      resetObsProfileRow.append(this.button('Вернуть вывод OBS к общему профилю', () => {
        const o = this.config?.overlay;
        if (!o) return;
        o.profile = 'inherit';
        o.appearanceMode = 'sync';
        o.style = 'inherit';
        o.palette = 'inherit';
        this.changed('overlay');
      }));
      allLayoutsSec.append(resetObsProfileRow);

      // Look and contents: the style source, then one "Show in OBS" list instead of "Show …" on every line
      const designSec = this.section(obsPane, tr('obs.sec.design', null, 'Оформление и состав OBS'), false);
      const design = this.grid(designSec);
      this.appearanceCtrl = this.field(design, 'overlay', 'appearanceMode', 'Стиль и цвет OBS', 'select', [
        ['sync', 'Как в Сфере (синхронно)'], ['custom', 'Свой стиль'],
      ]);
      this.field(design, 'overlay', 'style', 'Стиль сферы OBS', 'select', [...inherit, ...styleOptions]);
      this.field(design, 'overlay', 'palette', 'Палитра OBS', 'select', [...inherit, ...paletteOptions]);
      this.overlayCustomColors = this.grid(designSec);
      this.colorFields(this.overlayCustomColors, 'overlay');
      const showBox = make('div', 'settings-group');
      showBox.append(make('div', 'settings-group-title', tr('obs.group.show', null, 'Показывать в OBS')));
      const metaGrid = this.grid(showBox);
      designSec.append(showBox);
      for (const [key, label, full] of [
        ['showOrb', 'Сферу', 'Показывать сферу'], ['showTitle', 'Название', 'Показывать название'],
        ['showArtist', 'Исполнителя', 'Показывать исполнителя'], ['showCover', 'Обложку', 'Показывать обложку'],
        ['showLogo', 'Подпись', 'Показывать подпись'], ['showLyrics', 'Текст песни', 'Показывать текст песни'],
      ]) this.field(metaGrid, 'overlay', key, label, 'checkbox', null, { searchLabel: full });
      for (const [key, label, full] of [
        ['showGenre', 'Жанр', 'Показывать жанр'], ['showEffects', 'Эффекты', 'Показывать эффекты'],
        ['showVersion', 'Версию', 'Показывать версию'],
        ['allowMelodyInObs', 'Совпадения по мелодии (версия неизвестна)', 'Показывать совпадения по мелодии в OBS (версия неизвестна)'],
      ]) this.field(metaGrid, 'overlay', key, label, 'checkbox', null, { proOnly: true, searchLabel: full });
      // Not "show" items: one hides the details line, the other is about the sphere in NCS Mode.
      const extraBox = make('div', 'settings-group');
      extraBox.setAttribute('data-pro-only', '1');
      extraBox.append(make('div', 'settings-group-title', tr('obs.group.extra', null, 'Дополнительно')));
      const extraFlags = this.grid(extraBox);
      designSec.append(extraBox);
      this.field(extraFlags, 'overlay', 'hideDetails', 'Скрыть жанр, версию и эффекты', 'checkbox', null, { proOnly: true, searchLabel: 'Скрыть подробности' });
      this.field(extraFlags, 'overlay', 'showNcsParticles', 'Частицы сферы в режиме NCS', 'checkbox', null, { proOnly: true, searchLabel: 'Частицы в NCS Mode' });

      // LRC: status, which track the file is for, the file itself, then the timing fix
      const lyricPanel = this.section(obsPane, tr('obs.sec.lrc', null, 'Синхронизированный текст LRC'), false);
      this.lrcCard = make('div', 'lrc-status-card');
      lyricPanel.append(this.lrcCard);
      const lrcTrack = make('div', 'settings-group');
      lrcTrack.append(
        make('div', 'settings-group-title', tr('obs.lrc.track', null, 'Трек для файла')),
        make('p', 'visual-help', tr('obs.lrc.track_hint', null, 'Необязательно. Пустые поля берутся из тегов файла или из играющего трека.')),
      );
      const lrcTrackRow = make('div', 'visual-grid');
      const textInput = (label) => {
        const row = make('label', 'visual-field');
        const input = make('input', 'visual-name');
        input.type = 'text';
        row.append(make('span', '', label), input);
        lrcTrackRow.append(row);
        return input;
      };
      const lyricTitle = textInput('Название песни');
      const lyricArtist = textInput('Исполнитель');
      lrcTrack.append(lrcTrackRow);
      lyricPanel.append(lrcTrack);
      const upload = make('input', 'hidden-input');
      upload.type = 'file'; upload.accept = '.lrc,text/plain'; upload.setAttribute('aria-label', 'Файл LRC');
      const lrcActions = make('div', 'visual-actions');
      this.lrcUploadBtn = this.button('Загрузить файл LRC', () => upload.click());
      this.lrcClearBtn = this.button('Очистить LRC', () => {
        if (this.lrcClearBtn.dataset.confirmPending !== '1') {
          this.lrcClearBtn.dataset.confirmPending = '1';
          this.lrcClearBtn.textContent = 'Точно очистить LRC?';
          clearTimeout(this.lrcClearBtn._confirmTimer);
          this.lrcClearBtn._confirmTimer = setTimeout(() => {
            delete this.lrcClearBtn.dataset.confirmPending;
            this.lrcClearBtn.textContent = 'Очистить LRC';
          }, 3600);
          return;
        }
        clearTimeout(this.lrcClearBtn._confirmTimer);
        delete this.lrcClearBtn.dataset.confirmPending;
        this.lrcClearBtn.textContent = 'Очистить LRC';
        storeLyrics(true);
      }, 'danger-btn');
      lrcActions.append(upload, this.lrcUploadBtn, this.lrcClearBtn);
      lyricPanel.append(lrcActions);
      this.field(lyricPanel, 'overlay', 'lyricsOffset', 'Коррекция синхронизации (с)', 'number', [-120, 120, .1]);
      const storeLyrics = async (clear = false) => {
        try {
          const file = upload.files[0];
          if (!clear && (!file || file.size > 64000)) { this.setStatusText('Выберите файл LRC до 64 КБ.'); return; }
          const reply = await fetch('/api/visual/lyrics', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(clear ? { clear: true } : { source: await file.text(), title: lyricTitle.value, artist: lyricArtist.value }),
          });
          const response = await reply.json();
          if (reply.ok) {
            this.config.lyrics = response.lyrics || {};
            this.refreshLrcCard();
            this.setStatusText(clear ? 'Текст LRC очищен.' : 'Файл LRC сохранён.');
          } else {
            this.setStatusText(response.message || 'Не удалось сохранить LRC.');
          }
        } catch { this.setStatusText('Не удалось сохранить LRC.'); }
      };
      upload.addEventListener('change', () => { if (upload.files[0]) storeLyrics(false); });

      // When the overlay hides, and which sound it listens to (the music output filter is Pro)
      const timingSec = this.section(obsPane, tr('obs.sec.timing', null, 'Скрытие и источник музыки'), false);
      const timing = this.grid(timingSec);
      this.field(timing, 'overlay', 'autoHide', 'Автоскрытие в тишине', 'checkbox');
      this.field(timing, 'overlay', 'hideDelay', 'Задержка скрытия (с)', 'number', [0, 120, 1]);
      this.field(timing, 'overlay', 'musicOnly', 'Только музыкальный выход (OBS)', 'checkbox', null, { proOnly: true });
      this.deviceControl = this.field(timing, 'overlay', 'musicDevice', 'Выход для музыки', 'select', this.deviceChoices, { proOnly: true });
      const musicHelp = make('p', 'visual-help', 'Фильтр «Только музыкальный выход» применяется только к OBS. Тестовый демосигнал и виджет рабочего стола работают независимо от него.');
      musicHelp.setAttribute('data-pro-only', '1');
      timingSec.append(musicHelp);

      const themesSec = this.section(obsPane, tr('obs.sec.themes', null, 'Темы OBS'));
      this.presetControls(themesSec, true);

      // A full reset stands alone, away from saving themes and from publishing.
      const resetSec = this.section(obsPane, tr('obs.sec.reset', null, 'Сброс OBS'));
      resetSec.append(make('p', 'visual-help', tr('obs.reset.hint', null, 'Возвращает все настройки OBS к исходным. Сохранённые темы останутся.')));
      const resetObsAllBtn = this.button('Сбросить настройки OBS', () => {
        if (resetObsAllBtn.dataset.confirmPending !== '1') {
          resetObsAllBtn.dataset.confirmPending = '1';
          resetObsAllBtn.textContent = 'Точно сбросить OBS?';
          clearTimeout(resetObsAllBtn._confirmTimer);
          resetObsAllBtn._confirmTimer = setTimeout(() => {
            delete resetObsAllBtn.dataset.confirmPending;
            resetObsAllBtn.textContent = 'Сбросить настройки OBS';
          }, 3600);
          return;
        }
        clearTimeout(resetObsAllBtn._confirmTimer);
        delete resetObsAllBtn.dataset.confirmPending;
        resetObsAllBtn.textContent = 'Сбросить настройки OBS';
        this.obsDraft = null;
        this.obsDraftDirty = false;
        this.obsDraftThemeName = '';
        this.obsDraftSeq += 1;
        this.clearObsDraftStorage();
        this.syncDraftBar();
        this.pushPreviewDraft();
        this.config.overlay = {};
        this.changed('overlay', false);
      }, 'danger-btn');
      const resetRow = make('div', 'visual-actions');
      resetRow.append(resetObsAllBtn);
      resetSec.append(resetRow);

      // ── 2B. WINDOWS & WALLPAPER PANE (1 Open/Show button + 1 Pin toggle!) ──
      const widgetCard = make('div', 'overlay-card');
      const widgetHeadRow = make('div', 'widget-head-row');
      widgetHeadRow.append(make('div', 'card-subhead', tr('obs.widget.title', null, 'Виджет рабочего стола')));
      this.widgetStatusPill = make('span', 'studio-context-pill', tr('obs.widget.closed', null, 'Закрыт'));
      widgetHeadRow.append(this.widgetStatusPill);
      widgetCard.append(widgetHeadRow);
      const openWin = async (payload, okMsg) => {
        try {
          const reply = await fetch('/api/visual/window', {
            method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
          });
          const result = await reply.json();
          if (reply.ok) {
            if (payload.command === 'close') this.widgetOpen = false;
            else if (payload.mode === 'desktop' || payload.mode === 'floating') this.widgetOpen = true;
            if (result.widget) this.config.widget = result.widget;
            this.refresh();
            this.syncWidgetActionButtons();
          }
          this.setStatusText(reply.ok ? okMsg : (result.message || 'Не удалось выполнить команду окна.'));
        } catch {
          this.setStatusText('Не удалось выполнить команду окна.');
        }
      };

      const winActions = make('div', 'visual-actions');
      this.openWidgetBtn = this.button(tr('obs.widget.open', null, 'Открыть виджет'), () => {
        const pinned = Boolean(this.config?.widget?.pinned);
        openWin({ mode: pinned ? 'floating' : 'desktop', pinned }, this.widgetOpen ? tr('obs.widget.show', null, 'Виджет выведен на передний план.') : tr('obs.widget.opened', null, 'Виджет открыт.'));
      }, 'primary');
      this.closeWidgetBtn = this.button(tr('btn.close', null, 'Закрыть'), () => openWin({ command: 'close' }, tr('obs.widget.closed', null, 'Виджет закрыт.')));
      this.closeWidgetBtn.hidden = true;
      this.moveWidgetBtn = this.button(tr('obs.widget.move', null, 'Переместить'), () => {
        openWin({ command: 'center' }, 'Виджет перемещён в центр экрана — теперь его можно свободно перетащить.');
      });
      this.resetCornerBtn = this.button(tr('obs.widget.reset_pos', null, 'Вернуть в угол'), () => openWin({ command: 'reset_position' }, 'Окно виджета возвращено в угол.'));
      this.recoverControlBtn = this.button(tr('obs.widget.recover', null, 'Вернуть управление'), () => {
        if (this.config?.widget) this.config.widget.clickThrough = false;
        openWin({ command: 'interactive' }, 'Режим пропуска кликов отключён — виджет снова реагирует на мышь.');
      });
      winActions.append(this.openWidgetBtn, this.closeWidgetBtn, this.moveWidgetBtn, this.resetCornerBtn, this.recoverControlBtn);
      widgetCard.append(winActions);

      // Widget Layout Studio controls (OBS Studio parity for the Desktop Widget!)
      const widgetStudioActions = make('div', 'visual-actions');
      this.widgetEditorBtn = this.button('Редактор размещения виджета', () => this.toggleWidgetStudio());
      this.widgetEditorBtn.setAttribute('aria-pressed', 'false');
      this.widgetDemoBtn = this.button('Сигнал виджета: Демо', () => {
        this.widgetStudioDemo = !this.widgetStudioDemo;
        this.widgetDemoBtn.setAttribute('aria-pressed', String(this.widgetStudioDemo));
        this.widgetDemoBtn.classList.toggle('is-on', this.widgetStudioDemo);
        this.widgetDemoBtn.textContent = this.widgetStudioDemo ? 'Сигнал виджета: Демо' : 'Сигнал виджета: Живой';
        const wf = this.widgetPreview?.querySelector('iframe');
        if (wf?.contentWindow) wf.contentWindow.postMessage({ type: 'hearshape-demo', enabled: this.widgetStudioDemo }, location.origin);
      });
      this.widgetDemoBtn.setAttribute('aria-pressed', 'true');
      this.widgetDemoBtn.classList.add('is-on');
      this.widgetDemoBtn.hidden = true;
      this.widgetZoomGroup = make('div', 'studio-zoom-group');
      this.widgetZoomGroup.hidden = true;
      const wZoomOut = this.iconButton('minus', 'Уменьшить окно редактора', () => this.stepWidgetPreviewZoom(-1));
      const wZoomSel = make('select', 'ctrl-select studio-step-sel');
      setOptions(wZoomSel, ZOOM_PRESET_OPTIONS);
      wZoomSel.value = 'fit';
      wZoomSel.setAttribute('aria-label', 'Масштаб редактора виджета');
      wZoomSel.addEventListener('change', () => this.setWidgetPreviewZoom(wZoomSel.value));
      this.widgetZoomSelect = wZoomSel;
      const wZoomIn = this.iconButton('plus', 'Увеличить окно редактора', () => this.stepWidgetPreviewZoom(1));
      this.widgetZoomGroup.append(wZoomOut, wZoomSel, wZoomIn);
      widgetStudioActions.append(this.widgetEditorBtn, this.widgetDemoBtn, this.widgetZoomGroup);
      widgetCard.append(widgetStudioActions);

      this.widgetStudioWrap = make('div', 'obs-studio-shell');
      this.widgetStudioWrap.hidden = true;
      this.widgetStudioTopBar = make('div', 'studio-top-bar');
      const wStudioPill = make('span', 'studio-context-pill', 'Виджет · редактор');
      this.widgetUndoBtn = this.iconButton('undo', 'Отменить действие (Ctrl+Z)', () => this.sendWidgetStudioCmd({ cmd: 'undo' }));
      this.widgetRedoBtn = this.iconButton('redo', 'Повторить (Ctrl+Y)', () => this.sendWidgetStudioCmd({ cmd: 'redo' }));
      this.widgetUndoBtn.disabled = true;
      this.widgetRedoBtn.disabled = true;
      this.widgetAlignGroup = make('div', 'studio-align-group');
      for (const [mode, name, tip] of ALIGN_BUTTONS) {
        this.widgetAlignGroup.append(this.iconButton(name, tip, () => this.sendWidgetStudioCmd({ cmd: 'align', mode })));
      }
      this.widgetGridControls = make('div', 'studio-grid-group');
      this.widgetStudioTopBar.append(wStudioPill, this.widgetUndoBtn, this.widgetRedoBtn, this.widgetAlignGroup, this.widgetGridControls);

      this.widgetStudioWorkspace = make('div', 'obs-studio-workspace is-studio');
      this.widgetLeftRail = make('div', 'studio-rail studio-rail-left');
      const wCenter = make('div', 'studio-canvas-col');
      this.widgetPreview = make('div', 'visual-preview is-resizable');
      this.widgetPreview.hidden = true;
      this.widgetPreview.addEventListener('wheel', e => {
        if (!e.ctrlKey || this.widgetPreview.hidden) return;
        e.preventDefault();
        this.stepWidgetPreviewZoom(e.deltaY < 0 ? 1 : -1);
      }, { passive: false });
      wCenter.append(this.widgetPreview);
      this.widgetRightRail = make('div', 'studio-rail studio-rail-right');
      this.widgetStudioWorkspace.append(this.widgetLeftRail, wCenter, this.widgetRightRail);
      this.widgetStudioWrap.append(this.widgetStudioTopBar, this.widgetStudioWorkspace);
      widgetCard.append(this.widgetStudioWrap);
      if (typeof ResizeObserver === 'function') {
        this.widgetPreviewResizeObserver = new ResizeObserver(() => this.updateWidgetPreviewSize());
        this.widgetPreviewResizeObserver.observe(this.widgetPreview);
      }

      // Quick widget size presets (Standard — resize ONLY, preserving chosen variant 'orb' vs 'track'!)
      const widgetSizeRow = make('div', 'quick-layout-row');
      for (const [lbl, vw, vh] of [
        ['Компактный (240×220)', 240, 220],
        ['Средний (380×190)', 380, 190],
        ['Широкий (520×220)', 520, 220],
      ]) {
        widgetSizeRow.append(this.button(lbl, () => {
          if (!this.config?.widget) return;
          this.config.widget.width = vw;
          this.config.widget.height = vh;
          this.changed('widget', true);
          this.setStatusText(`Размер виджета: ${vw}×${vh} px.`);
        }, 'quick-pill'));
      }
      widgetCard.append(widgetSizeRow);

      const widgetGrid = this.grid(widgetCard);
      this.field(widgetGrid, 'widget', 'pinned', 'Поверх окон', 'checkbox');
      this.field(widgetGrid, 'widget', 'variant', 'Вид виджета', 'select', [
        ['orb', 'Только сфера'], ['track', 'Сфера с треком'],
      ]);
      this.field(widgetGrid, 'widget', 'trackCardBg', 'Подложка за песней', 'checkbox');
      this.field(widgetGrid, 'widget', 'background', 'Фон виджета', 'select', [
        ['transparent', 'Прозрачный'], ['glass', 'Тёмное стекло'], ['custom', 'Свой цвет'],
      ]);
      this.field(widgetGrid, 'widget', 'bgColor', 'Свой цвет фона', 'color');
      this.field(widgetGrid, 'widget', 'bgOpacity', 'Непрозрачность фона', 'range', [0, 1]);
      this.field(widgetGrid, 'widget', 'opacity', 'Прозрачность всего виджета', 'range', [.15, 1]);
      this.field(widgetGrid, 'widget', 'showBorder', 'Показывать контур-рамку', 'checkbox');
      this.field(widgetGrid, 'widget', 'fps', 'Лимит FPS виджета', 'select', [
        [0, 'Как в Сфере'], [24, '24 FPS'], [30, '30 FPS'], [45, '45 FPS'], [60, '60 FPS'], [90, '90 FPS'], [120, '120 FPS'],
      ]);
      this.field(widgetGrid, 'widget', 'profile', 'Профиль качества виджета', 'select', obsProfiles);
      this.field(widgetGrid, 'widget', 'width', 'Ширина окна (px)', 'number', [140, 1280, 10], { proOnly: true });
      this.field(widgetGrid, 'widget', 'height', 'Высота окна (px)', 'number', [140, 1280, 10], { proOnly: true });
      this.field(widgetGrid, 'widget', 'renderScale', 'Качество разрешения виджета', 'range', [.5, 1.5, .05], { proOnly: true });
      this.field(widgetGrid, 'widget', 'snap', 'Притягивать к углам монитора', 'checkbox');
      this.field(widgetGrid, 'widget', 'clickThrough', 'Пропускать клики (отключается здесь)', 'checkbox');
      const widgetResetRow = make('div', 'visual-actions');
      widgetResetRow.append(this.button('Сбросить смещения', () => {
        this.config.widget.placements = {
          orb: { x: 0, y: 0 }, track: { x: 0, y: 0 }, brand: { x: 0, y: 0 },
          message: { x: 0, y: 0 }, lyrics: { x: 0, y: 0 },
        };
        this.config.widget.itemScales = { orb: 1, track: 1, brand: 1, message: 1, lyrics: 1 };
        this.config.widget.itemBoxes = {
          orb: { w: 0, h: 0 }, track: { w: 0, h: 0 }, brand: { w: 0, h: 0 },
          message: { w: 0, h: 0 }, lyrics: { w: 0, h: 0 },
        };
        this.config.widget.textStyle = {};
        this.changed('widget');
        this.setStatusText('Смещения, размеры и оформление текста внутри виджета сброшены.');
      }, 'danger-btn'));
      widgetCard.append(widgetResetRow);
      widgetCard.append(make('p', 'visual-help', 'Перетаскивайте виджет за сферу и растягивайте за любой край или угол. Кнопка редактора или клавиша E открывает настройку смещений и масштаба прямо в виджете.'));
      winPane.append(widgetCard);

      const extraWindows = make('div', 'overlay-card');
      extraWindows.append(make('div', 'card-subhead', tr('obs.widget.fullscreen_card', null, 'Полноэкранный режим и живые обои')));
      const extraRow = make('div', 'visual-actions');
      extraRow.append(
        this.button(tr('obs.widget.fullscreen_btn', null, 'Полноэкранное окно'), () => openWin({ mode: 'fullscreen' }, 'Полноэкранное окно открыто.')),
        this.button(tr('obs.widget.wallpaper_btn', null, 'Копировать URL обоев (Lively)'), () => {
          const url = overlayLink + '?mode=wallpaper';
          if (typeof window.copyTextWithFeedback === 'function') {
            window.copyTextWithFeedback(url, null, 'Копировать URL обоев (Lively)');
          } else {
            this.setStatusText('URL обоев: ' + url);
          }
        }),
      );
      extraWindows.append(extraRow);
      winPane.append(extraWindows);

      if (this.isSplit && this.overlayRoot) {
        const overlayStatus = make('div', 'visual-status overlay-status');
        overlayStatus.setAttribute('role', 'status');
        this.overlayRoot.append(overlayStatus);
        this.statusEls.push(overlayStatus);
        this.overlayStatusEl = overlayStatus;
        this.trackStatusAnchor();
      }
      // Render pinned controls AFTER every Sphere, OBS & Widget field is registered!
      this.effectLab?.renderPins();
      this.setupOrbQuickControls();
    }

    setupOrbQuickControls() {
      const mInp = document.getElementById('orbQuickMotion');
      const lInp = document.getElementById('orbQuickLight');
      const pInp = document.getElementById('orbQuickParticles');
      if (mInp && !mInp.dataset.boundQuick) {
        mInp.dataset.boundQuick = '1';
        mInp.addEventListener('input', () => {
          if (!this.config?.visual) return;
          const v = Number(mInp.value);
          this.config.visual.energy = v;
          this.config.visual.deform = v;
          this.changed('visual');
        });
      }
      if (lInp && !lInp.dataset.boundQuick) {
        lInp.dataset.boundQuick = '1';
        lInp.addEventListener('input', () => {
          if (!this.config?.visual) return;
          const v = Number(lInp.value);
          this.config.visual.brightness = v;
          this.config.visual.glow = v;
          this.changed('visual');
        });
      }
      if (pInp && !pInp.dataset.boundQuick) {
        pInp.dataset.boundQuick = '1';
        pInp.addEventListener('input', () => {
          if (!this.config?.visual) return;
          this.config.visual.density = Number(pInp.value);
          this.changed('visual');
        });
      }
      if (!this.triggerBadgeTimer && document.getElementById('orbTriggerBadge')) {
        const triggerKeys = {
          kick: 'orb.trigger.kick', bass: 'orb.trigger.bass', snare: 'orb.trigger.snare', hat: 'orb.trigger.hat',
          vocal: 'orb.trigger.vocal', guitar: 'orb.trigger.guitar', synth: 'orb.trigger.synth',
          drop: 'orb.trigger.drop', glitch: 'orb.trigger.glitch',
        };
        const fallbackNames = {
          kick: 'Бочка', bass: 'Бас', snare: 'Малый барабан', hat: 'Хэты',
          vocal: 'Вокал', guitar: 'Гитара', piano: 'Пианино', synth: 'Синт',
          drop: 'Дроп', build: 'Разгон', glitch: 'Глитч', ambient: 'Атмосфера',
        };
        this.triggerBadgeTimer = setInterval(() => {
          const badge = document.getElementById('orbTriggerBadge');
          if (!badge || document.hidden) return;
          const tel = this.visualizer?.getTelemetry?.();
          const lead = String(tel?.leadEffect || '').toLowerCase();
          const i18n = window.HearShapeI18n;
          const tKey = triggerKeys[lead];
          const label = i18n
            ? (tKey ? i18n.t(tKey) : (fallbackNames[lead] || i18n.t('orb.trigger.idle')))
            : (fallbackNames[lead] || 'Ожидание');
          badge.textContent = i18n ? i18n.t('orb.trigger_prefix', { name: label }) : `Триггер: ${label}`;
          badge.classList.toggle('is-active', Boolean(tKey || fallbackNames[lead]));
        }, 200);
      }
    }

    syncOrbQuickControls() {
      const v = this.config?.visual;
      if (!v) return;
      const mInp = document.getElementById('orbQuickMotion');
      const lInp = document.getElementById('orbQuickLight');
      const pInp = document.getElementById('orbQuickParticles');
      if (mInp && document.activeElement !== mInp) mInp.value = String(Number(v.energy ?? 1).toFixed(2));
      if (lInp && document.activeElement !== lInp) lInp.value = String(Number(v.brightness ?? 1).toFixed(2));
      if (pInp && document.activeElement !== pInp) pInp.value = String(Number(v.density ?? 1).toFixed(2));
    }

    setRowVisible(fieldKey, visible) {
      const entry = this.fieldMap.get(fieldKey);
      if (entry?.row) entry.row.hidden = !visible;
    }

    syncConditionalControls() {
      if (!this.config) return;
      const v = this.config.visual || {};
      const o = this.getOverlayModel() || {};
      const w = this.config.widget || {};

      // Sphere conditional controls (hidden cleanly while preserving stored values!)
      this.setRowVisible('visual.mix', v.mixStyle && v.mixStyle !== 'none');
      this.setRowVisible('visual.milkdropPreset', v.engine === 'milkdrop' || v.engine === 'hybrid');
      if (this.visualCustomColors) this.visualCustomColors.hidden = v.palette !== 'custom';
      if (this.impulseDetails) this.impulseDetails.hidden = v.effects?.impulses === false;
      if (this.colorModeSelect && document.activeElement !== this.colorModeSelect) {
        const s = Number(v.colorAccentStrength ?? 1);
        const iv = Number(v.colorAccentInterval ?? 0.85);
        this.colorModeSelect.value = s <= 0.65 ? 'smooth' : (iv >= 1.35 ? 'transitions' : 'beats');
      }
      this.renderMotionSummary();

      // OBS conditional controls
      const obsCustom = o.appearanceMode === 'custom';
      this.setRowVisible('overlay.style', obsCustom);
      this.setRowVisible('overlay.palette', obsCustom);
      if (this.overlayCustomColors) this.overlayCustomColors.hidden = !(obsCustom && o.palette === 'custom');
      this.setRowVisible('overlay.hideDelay', Boolean(this.config.overlay?.autoHide));
      this.setRowVisible('overlay.musicDevice', Boolean(this.config.overlay?.musicOnly));

      // Quick OBS layout pills highlight
      for (const btn of this.quickModeBtns || []) {
        btn.classList.toggle('is-on', btn.dataset.modeId === o.mode);
      }

      // Widget conditional controls
      const isTrackVariant = w.variant === 'track';
      this.setRowVisible('widget.trackCardBg', isTrackVariant);
      this.setRowVisible('widget.bgColor', w.background === 'custom');
      this.setRowVisible('widget.bgOpacity', w.background === 'glass' || w.background === 'custom' || (isTrackVariant && Boolean(w.trackCardBg)));
    }

    renderSyncDiag() {
      if (!this.config?.visual) return;
      const v = this.config.visual;
      const o = this.getOverlayModel() || this.config.overlay || {};
      const styleMap = Object.fromEntries(styleOptions);
      const palMap = Object.fromEntries(paletteOptions);
      const activeStyleId = this.visualizer?.motion?.style || (v.style !== 'auto' ? v.style : 'liquid');
      const styleLbl = v.style === 'auto'
        ? `Авто (${styleMap[activeStyleId] || activeStyleId})`
        : (styleMap[v.style] || v.style);
      const palLbl = palMap[v.palette] || v.palette || 'Авто';
      const ver = Number(this.config.configVersion || 1);

      const diffs = [];
      if (this.demoActive) diffs.push('Демосигнал');
      if (this.obsDraftDirty) {
        diffs.push(this.obsDraftThemeName ? `Черновик темы «${this.obsDraftThemeName}»` : 'Черновик OBS');
      }
      if (o.appearanceMode === 'custom') {
        const os = o.style && o.style !== 'inherit' ? (styleMap[o.style] || o.style) : styleLbl;
        const op = o.palette && o.palette !== 'inherit' ? (palMap[o.palette] || o.palette) : palLbl;
        diffs.push(`Свой стиль OBS (${os} / ${op})`);
      }
      if (this.lastLiveStatus?.liveReason === 'theme_deleted') diffs.push('Удалённая тема (сохранён макет)');
      else if (this.lastLiveStatus?.liveReason === 'theme_missing') diffs.push('Отсутствующая тема');
      const statusPart = diffs.length ? `Отличие OBS: ${diffs.join(' · ')}` : 'Окна синхронны со Сферой';
      const text = `Сверка окон: Стиль ${styleLbl} · Палитра ${palLbl} · v${ver} · ${statusPart}`;

      for (const el of [this.visualSyncDiag, this.obsSyncDiag]) {
        if (!el) continue;
        el.textContent = text;
        el.classList.toggle('has-diff', diffs.length > 0);
      }
    }

    renderMotionSummary() {
      if (!this.motionSummary || !this.config?.visual) return;
      const v = this.config.visual;
      const sysReduced = Boolean(this.motionMedia?.matches);
      const reduced = Boolean(v.calm || v.motion === 'reduced' || (v.motion === 'system' && sysReduced));
      const profileSpecs = window.HearShapeVisualPresets?.profiles || {};
      const selectedSpec = profileSpecs[v.profile] || null;
      const profileCap = v.profile === 'auto' ? 120 : (selectedSpec?.fps || 60);
      const requestedFps = Number(v.fps || 120);
      const effectiveFps = Math.min(requestedFps, reduced ? 30 : 120, profileCap);
      const resLabel = v.profile === 'auto'
        ? 'Чёткость: Авто (до 2560 px)'
        : (selectedSpec ? `Чёткость: ${selectedSpec.resolution.toFixed(2).replace(/\.00$/, '')}× (до ${selectedSpec.max} px)` : '');
      const motionLabel = reduced ? tr('vis.summary.motion_reduced', null, 'Уменьшенное движение') : tr('vis.summary.motion_full', null, 'Полное движение');
      const notes = [];
      if (resLabel) notes.push(resLabel);
      if (requestedFps > profileCap) notes.push(tr('wizard.step3.fps_capped', { target: requestedFps, cap: profileCap }, `Цель ${requestedFps} · предел профиля ${profileCap}`));
      else if (reduced && requestedFps > 30) notes.push(tr('wizard.step3.reduced_cap', null, 'предел уменьшенного движения 30'));
      const measured = typeof window.hearshapeGetMeasuredFps === 'function' ? Number(window.hearshapeGetMeasuredFps()) : 0;
      if (Number.isFinite(measured) && measured >= 5) {
        notes.push(tr('wizard.step3.fps_measured', { fps: Math.round(measured) }, `измерено ${Math.round(measured)} FPS`));
      }
      if (v.noFlash) notes.push(tr('vis.field.noFlash', null, 'без вспышек'));
      this.motionSummary.replaceChildren(
        make('strong', '', tr('vis.summary.result', { motion: motionLabel, fps: effectiveFps }, `Итог: ${motionLabel} · до ${effectiveFps} FPS`)),
        ...(notes.length ? [make('span', 'ms-note', notes.join(' · '))] : []),
      );
      if (this.perfLinksStrip) {
        const o = this.config.overlay || {};
        const w = this.config.widget || {};
        const obsFpsLbl = `${Number(o.fps || 60)} FPS (${o.profile === 'inherit' ? 'как в Сфере' : (o.profile || 'авто')})`;
        const wFpsLbl = `${Number(w.fps || 0) ? `${w.fps} FPS` : 'как в Сфере'} (${w.profile === 'inherit' ? 'как в Сфере' : (w.profile || 'авто')})`;
        const pills = make('div', 'perf-summary-pills');
        pills.append(
          make('span', 'scope-pill', `OBS: ${obsFpsLbl}`),
          make('span', 'scope-pill', `Виджет: ${wFpsLbl}`),
        );
        const links = make('div', 'visual-actions');
        links.append(
          this.button('Настроить OBS →', () => this.jumpToObjectSettings('obs', 'perf')),
          this.button('Настроить виджет →', () => this.jumpToObjectSettings('widget', 'perf')),
        );
        this.perfLinksStrip.replaceChildren(pills, links);
      }
    }

    syncWidgetActionButtons() {
      const w = this.config?.widget || {};
      const ct = Boolean(w.clickThrough);
      const pinned = Boolean(w.pinned);
      if (this.openWidgetBtn) this.openWidgetBtn.textContent = this.widgetOpen ? 'Показать виджет' : 'Открыть виджет';
      if (this.closeWidgetBtn) this.closeWidgetBtn.hidden = !this.widgetOpen;
      if (this.moveWidgetBtn) this.moveWidgetBtn.disabled = !this.widgetOpen;
      if (this.recoverControlBtn) {
        this.recoverControlBtn.classList.toggle('is-on', ct);
        this.recoverControlBtn.disabled = !ct && !this.widgetOpen;
        this.recoverControlBtn.title = ct
          ? 'Отключить пропуск кликов и вернуть управление мышью'
          : 'Пропуск кликов выключен (нажмите, если окно перестало реагировать на мышь)';
      }
      if (this.widgetStatusPill) {
        const parts = [this.widgetOpen ? 'Открыт' : 'Закрыт'];
        if (pinned) parts.push('Поверх окон');
        if (ct) parts.push('Пропуск кликов');
        this.widgetStatusPill.textContent = parts.join(' · ');
        this.widgetStatusPill.classList.toggle('is-draft', ct);
      }
    }

    refreshLrcCard() {
      if (!this.lrcCard || !this.config) return;
      const lrc = this.config.lyrics || {};
      const lines = Array.isArray(lrc.lines) ? lrc.lines : [];
      if (!lines.length) {
        this.lrcCard.replaceChildren(
          make('div', 'lrc-card-title', 'Текст LRC не загружен'),
          make('div', 'lrc-card-meta', 'Загрузите .lrc файл — текст синхронизируется с играющим треком в режиме «Текст песни (Lyrics)».'),
        );
        if (this.lrcUploadBtn) this.lrcUploadBtn.textContent = 'Загрузить файл LRC';
        if (this.lrcClearBtn) this.lrcClearBtn.hidden = true;
        return;
      }
      const cur = this.currentTrack;
      const matches = Boolean(
        cur && lrc.title && lrc.artist
        && String(cur.title || '').trim().toLowerCase() === String(lrc.title).trim().toLowerCase()
        && String(cur.artist || '').trim().toLowerCase() === String(lrc.artist).trim().toLowerCase()
      );
      const statusText = !cur
        ? 'Ожидание трека'
        : matches ? 'Совпадает с текущим треком' : `Сейчас играет другой трек (⁣${cur.artist}⁣ — ⁣${cur.title}⁣)`;
      const badge = make('span', 'lrc-match-pill ' + (matches ? 'ok' : 'muted'), statusText);
      this.lrcCard.replaceChildren(
        make('div', 'lrc-card-title', `${lrc.artist ? `⁣${lrc.artist}⁣` : 'Без исполнителя'} — ${lrc.title ? `⁣${lrc.title}⁣` : 'Без названия'}`),
        make('div', 'lrc-card-meta', `Загружено строк: ${lines.length}`),
        badge,
      );
      if (this.lrcUploadBtn) this.lrcUploadBtn.textContent = 'Заменить файл';
      if (this.lrcClearBtn) this.lrcClearBtn.hidden = false;
    }

    renderPreviewHint() {
      if (!this.previewHint) return;
      if (this.preview.hidden) { this.previewHint.hidden = true; return; }
      if (this.demoActive) {
        this.previewHint.hidden = false;
        this.previewHint.className = 'preview-live-hint is-demo';
        this.previewHint.textContent = 'Показана тестовая сцена (Демо) — работает независимо от выбора аудиовыхода.';
        return;
      }
      const reason = this.lastLiveStatus.liveReason;
      if (reason && LIVE_REASON_TEXT[reason]) {
        this.previewHint.hidden = false;
        this.previewHint.className = 'preview-live-hint is-warn';
        this.previewHint.textContent = 'Живой режим: ' + LIVE_REASON_TEXT[reason];
      } else {
        this.previewHint.hidden = true;
      }
    }

    toggleDemoScene() {
      this.demoActive = !this.demoActive;
      this.demoButton?.setAttribute('aria-pressed', String(this.demoActive));
      this.demoButton?.classList.toggle('is-on', this.demoActive);
      this.syncPreviewModeButtons();
      if (this.demoActive && this.preview.hidden && this.previewButton) {
        this.togglePreview(this.previewButton, this.editActive);
        return;
      }
      const frame = this.preview?.querySelector('iframe');
      if (frame?.contentWindow) {
        frame.contentWindow.postMessage({ type: 'hearshape-demo', enabled: this.demoActive }, location.origin);
      }
      this.renderPreviewHint();
      this.renderSyncDiag();
    }

    syncStudioWide(active) {
      const container = document.querySelector?.('.container');
      if (!container) return;
      const wasWide = container.classList.contains('studio-wide');
      container.classList.toggle('studio-wide', Boolean(active));
      if (wasWide !== Boolean(active) && typeof requestAnimationFrame === 'function') {
        requestAnimationFrame(() => this.updatePreviewSize());
      }
    }

    renderStudioControls() {
      if (!this.studioWrap || !this.config) return;
      const showStudio = Boolean(!this.preview?.hidden && this.editActive);
      this.studioTopBar.hidden = Boolean(this.preview?.hidden);
      if (this.studioEditTools) this.studioEditTools.hidden = !showStudio;
      this.studioLeftRail.hidden = !showStudio;
      this.studioRightRail.hidden = !showStudio;
      if (this.studioMobileBar) this.studioMobileBar.hidden = !showStudio;
      this.studioWorkspace.classList.toggle('is-studio', showStudio);
      this.syncStudioWide(showStudio);
      this.syncNarrowStudioBar();
      if (!showStudio) {
        this._studioInspector = null;
        return;
      }

      const model = this.getOverlayModel() || this.config.overlay;
      const st = this.studioState;
      this.studioUndoBtn.disabled = !st.canUndo;
      this.studioRedoBtn.disabled = !st.canRedo;

      // Top bar Grid/Guides toggles
      const gridToggleDefs = [
        ['editorGrid', 'Сетка'], ['editorGuides', 'Оси'], ['editorSafeGuide', 'Рамка'],
        ['editorSnap', 'Прилипание'], ['editorLabels', 'Подписи'],
      ];
      const gridNodes = gridToggleDefs.map(([k, lbl]) => {
        const b = this.button(lbl, () => this.sendStudioCmd({ cmd: 'editor-opt', key: k, val: !model[k] }));
        b.setAttribute('aria-pressed', String(Boolean(model[k] ?? true)));
        b.classList.toggle('is-on', Boolean(model[k] ?? true));
        return b;
      });
      const stepSel = make('select', 'ctrl-select studio-step-sel');
      setOptions(stepSel, [['2', '2%'], ['5', '5%'], ['10', '10%'], ['15', '15%'], ['20', '20%']]);
      stepSel.value = String(model.editorGridSize || 5);
      stepSel.addEventListener('change', () => this.sendStudioCmd({ cmd: 'editor-opt', key: 'editorGridSize', val: Number(stepSel.value) }));
      const stepLabel = make('label', 'studio-step-label');
      stepLabel.append(make('span', 'studio-bar-label', tr('obs.grid_step', null, 'Шаг сетки')), stepSel);
      this.studioGridControls.replaceChildren(...gridNodes, stepLabel);

      // Left Rail: Canvas Elements + Multi-Select + Lock buttons
      const labels = { orb: 'Сфера', track: 'Карточка трека', lyrics: 'Текст песни', brand: 'Подпись', message: 'Сообщение' };
      const elRows = ['orb', 'track', 'lyrics', 'brand', 'message'].map(id => {
        const visible = st.visibleItems.includes(id);
        const selected = st.selectedIds.includes(id);
        const locked = st.lockedItems.includes(id);
        const row = make('div', 'studio-el-row' + (selected ? ' is-selected' : '') + (!visible ? ' is-hidden-item' : ''));
        const pick = make('button', 'studio-el-pick', labels[id] || id);
        pick.type = 'button';
        pick.title = 'Клик — выбрать, Shift+клик — добавить к выделению';
        pick.addEventListener('click', e => this.sendStudioCmd({ cmd: 'select', id, multi: e.shiftKey || e.ctrlKey || e.metaKey }));
        const lockBtn = make('button', 'studio-el-lock');
        lockBtn.type = 'button';
        lockBtn.setAttribute('aria-pressed', String(locked));
        lockBtn.setAttribute('aria-label', locked ? 'Разблокировать элемент' : 'Заблокировать элемент');
        lockBtn.title = locked ? 'Разблокировать элемент' : 'Заблокировать элемент';
        lockBtn.innerHTML = locked
          ? '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>'
          : '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 9.9-1"/></svg>';
        lockBtn.addEventListener('click', () => this.sendStudioCmd({ cmd: 'toggle-lock', id }));
        row.append(pick, lockBtn);
        return row;
      });
      if (!this.resetPlacementsBtn) {
        this.resetPlacementsBtn = this.button(tr('obs.reset_places', null, 'Сбросить положения'), () => this.resetObsOffsets(), 'studio-rail-reset');
        this.resetPlacementsBtn.title = tr('obs.reset_places_title', null, 'Вернуть все элементы на исходные места и размеры');
      }
      this.studioLeftRail.replaceChildren(
        make('div', 'studio-rail-title', 'Элементы (Shift — несколько)'),
        ...elRows,
        this.resetPlacementsBtn,
      );

      // Right Rail: Selected Element Inspector (X, Y, Width, Height, Scale, Text Formatting, Jump to Advanced Settings)
      // Update inputs IN-PLACE when the same element remains selected so keyboard focus never drops!
      const pid = st.primaryId || 'orb';
      const isText = ['track', 'lyrics', 'brand', 'message'].includes(pid);
      const pos = model.placements?.[pid] || { x: 0, y: 0 };
      const sc = Math.round((model.itemScales?.[pid] ?? 1) * 100);
      const box = model.itemBoxes?.[pid] || { w: 0, h: 0 };
      const locked = st.lockedItems.includes(pid);
      const titleText = `${labels[pid] || pid}${locked ? ' · Заблокирован' : ''}`;
      const vals = {
        x: String(Number((pos.x || 0).toFixed(1))),
        y: String(Number((pos.y || 0).toFixed(1))),
        w: box.w ? String(box.w) : '',
        h: box.h ? String(box.h) : '',
        scale: String(sc),
      };

      const cached = this._studioInspector;
      if (cached && cached.pid === pid && cached.isText === isText && this.studioRightRail.contains(cached.titleEl)) {
        cached.titleEl.textContent = titleText;
        for (const [k, inp] of Object.entries(cached.inputs)) {
          if (!inp) continue;
          inp.disabled = locked;
          if (document.activeElement !== inp && inp.value !== vals[k]) inp.value = vals[k];
        }
        cached.syncText?.(model);
        return;
      }

      const inputs = {};
      const numField = (key, lbl, valStr, min, max, step, onCommit, placeholder = '') => {
        const wrap = make('label', 'studio-num-row');
        wrap.append(make('span', '', lbl));
        const inp = make('input', 'visual-num-input');
        inp.type = 'number'; inp.min = min; inp.max = max; inp.step = step;
        inp.dataset.studioField = key;
        if (placeholder) inp.placeholder = placeholder;
        inp.value = valStr;
        inp.disabled = locked;
        inp.addEventListener('change', () => {
          const n = inp.value.trim() === '' ? 0 : inp.valueAsNumber;
          if (Number.isFinite(n)) onCommit(n);
        });
        inputs[key] = inp;
        wrap.append(inp);
        return wrap;
      };

      const livePos = () => (this.getOverlayModel() || this.config?.overlay)?.placements?.[pid] || { x: 0, y: 0 };
      const liveBox = () => (this.getOverlayModel() || this.config?.overlay)?.itemBoxes?.[pid] || { w: 0, h: 0 };
      const titleEl = make('div', 'studio-rail-title', titleText);
      const rightNodes = [
        titleEl,
        numField('x', 'X (%)', vals.x, -100, 100, 0.5, v => this.sendStudioCmd({ cmd: 'move', id: pid, x: v, y: livePos().y || 0 })),
        numField('y', 'Y (%)', vals.y, -100, 100, 0.5, v => this.sendStudioCmd({ cmd: 'move', id: pid, x: livePos().x || 0, y: v })),
      ];
      if (isText) {
        rightNodes.push(
          numField('w', 'Ширина (%)', vals.w, 0, 100, 1, v => this.sendStudioCmd({ cmd: 'resize-box', id: pid, w: v, h: liveBox().h || 0 }), 'Авто'),
          numField('h', 'Высота (%)', vals.h, 0, 100, 1, v => this.sendStudioCmd({ cmd: 'resize-box', id: pid, w: liveBox().w || 0, h: v }), 'Авто'),
        );
      }
      rightNodes.push(
        numField('scale', 'Масштаб (%)', vals.scale, 20, 500, 5, v => this.sendStudioCmd({ cmd: 'scale', id: pid, scale: v / 100 })),
        make('div', 'studio-micro-hint', isText ? 'Края и углы на холсте меняют Ш×В (Shift — масштаб).' : 'Тяните любой край или угол сферы для масштаба.'),
      );

      let syncText = null;
      if (isText) {
        const tf = this._buildStudioTextFormatBlock('obs', pid, model, patch => {
          this.stageObsDraft(patch);
          this.sendStudioCmd({ cmd: 'patch', patch });
        });
        syncText = tf.sync;
        rightNodes.push(tf.el);
      }

      const actRow = make('div', 'visual-actions');
      if (isText) {
        actRow.append(this.button('Авто Ш×В', () => this.sendStudioCmd({ cmd: 'resize-box', id: pid, w: 0, h: 0 })));
      }
      actRow.append(this.button('Сбросить элемент', () => this.sendStudioCmd({ cmd: 'reset-item', id: pid })));
      rightNodes.push(actRow);

      const jumpRow = make('div', 'studio-jump-row');
      jumpRow.append(this.button('Расширенные настройки объекта →', () => this.jumpToObjectSettings('obs', pid), 'studio-jump-btn'));
      if (pid === 'orb') {
        jumpRow.append(this.button('Настройки сферы →', () => this.jumpToObjectSettings('sphere', 'orb'), 'studio-jump-btn'));
      }
      rightNodes.push(jumpRow);

      this.studioRightRail.replaceChildren(...rightNodes);
      this._studioInspector = { pid, isText, titleEl, inputs, syncText };
    }

    _buildStudioTextFormatBlock(surface, pid, model, onPatch) {
      const box = make('details', 'studio-text-panel');
      box.open = true;
      box.append(make('summary', '', 'Форматирование текста'));
      const body = make('div', 'studio-text-body');
      const ctrls = {};

      const addSel = (key, lbl, opts, isNum = false) => {
        const row = make('label', 'studio-num-row');
        row.append(make('span', '', lbl));
        const sel = make('select', 'ctrl-select studio-inline-sel');
        setOptions(sel, opts);
        sel.dataset.studioText = key;
        sel.addEventListener('change', () => {
          const val = isNum ? Number(sel.value) : sel.value;
          const patch = { [key]: val };
          if (key === 'textWrap') patch.marquee = val === 'marquee';
          onPatch(patch);
        });
        ctrls[key] = { type: 'select', el: sel };
        row.append(sel);
        body.append(row);
      };

      const addNum = (key, lbl, min, max, step, mult = 1) => {
        const row = make('label', 'studio-num-row');
        row.append(make('span', '', lbl));
        const inp = make('input', 'visual-num-input');
        inp.type = 'number'; inp.min = min; inp.max = max; inp.step = step;
        inp.dataset.studioText = key;
        inp.addEventListener('change', () => {
          const n = inp.valueAsNumber;
          if (!Number.isFinite(n)) return;
          const clamped = Math.max(min, Math.min(max, n));
          onPatch({ [key]: mult === 1 ? clamped : Number((clamped / mult).toFixed(3)) });
        });
        ctrls[key] = { type: 'num', el: inp, mult };
        row.append(inp);
        body.append(row);
      };

      if (surface === 'obs' && (pid === 'brand' || pid === 'message')) {
        const textKey = pid === 'brand' ? 'branding' : 'message';
        const row = make('label', 'studio-text-stack');
        row.append(make('span', '', pid === 'brand' ? 'Текст подписи' : 'Текст сообщения'));
        const inp = make('input', 'visual-name studio-inline-text');
        inp.type = 'text';
        inp.maxLength = pid === 'brand' ? 60 : 120;
        inp.dataset.studioText = textKey;
        inp.addEventListener('change', () => onPatch({ [textKey]: inp.value }));
        ctrls[textKey] = { type: 'text', el: inp };
        row.append(inp);
        body.append(row);
      }

      // Alignment & vertical alignment quick buttons
      const alignRow = make('div', 'studio-btn-strip');
      const alignBtns = [];
      for (const [val, lbl, tip, ico] of [['auto', 'Авто', 'Авто'], ['left', '', 'По левому', 'align-left'], ['center', '', 'По центру', 'align-center-x'], ['right', '', 'По правому', 'align-right']]) {
        const b = this.button(lbl, () => onPatch({ textAlign: val }), 'studio-mini-pill');
        b.title = tip;
        if (ico) { b.innerHTML = ICONS[ico]; b.classList.add('icon-btn'); b.setAttribute('aria-label', tip); }
        b.dataset.val = val;
        alignBtns.push(b);
        alignRow.append(b);
      }
      const valignBtns = [];
      for (const [val, lbl, tip, ico] of [['start', '', 'Сверху', 'align-top'], ['center', '', 'По центру', 'align-center-y'], ['end', '', 'Снизу', 'align-bottom']]) {
        const b = this.button(lbl, () => onPatch({ textValign: val }), 'studio-mini-pill');
        b.title = tip;
        if (ico) { b.innerHTML = ICONS[ico]; b.classList.add('icon-btn'); b.setAttribute('aria-label', tip); }
        b.dataset.val = val;
        valignBtns.push(b);
        alignRow.append(b);
      }
      body.append(alignRow);

      addSel('font', 'Шрифт', fonts);
      addSel('fontWeight', 'Жирность', FONT_WEIGHT_OPTIONS, true);
      addSel('textWrap', 'Перенос', TEXT_WRAP_OPTIONS);
      addSel('textMaxLines', 'Строк', TEXT_MAX_LINES_OPTIONS, true);
      addSel('textTransform', 'Регистр', TEXT_TRANSFORM_OPTIONS);
      if (pid === 'track') {
        addSel('trackLayout', 'Компоновка', TRACK_LAYOUT_OPTIONS);
      }
      addNum('textScale', 'Текст (%)', 40, 400, 5, 100);
      addNum('titleScale', 'Заголовок (%)', 40, 400, 5, 100);
      addNum('artistScale', 'Исполнитель (%)', 40, 400, 5, 100);
      addNum('lineHeight', 'Межстрочный', 0.85, 2.2, 0.05, 1);
      addNum('letterSpacing', 'Трекинг (em)', -0.12, 0.35, 0.01, 1);
      addNum('textPadding', 'Поля (px)', 0, 32, 1, 1);

      const colorRow = make('div', 'studio-color-row');
      for (const [ckey, clbl] of [['text', 'Цвет'], ['accent', 'Акцент']]) {
        const wrap = make('label', 'studio-color-chip');
        wrap.append(make('span', '', clbl));
        const cinp = make('input');
        cinp.type = 'color';
        cinp.dataset.studioText = ckey;
        cinp.addEventListener('input', () => {
          if (/^#[0-9a-fA-F]{6}$/.test(cinp.value)) onPatch({ [ckey]: cinp.value });
        });
        ctrls[ckey] = { type: 'color', el: cinp };
        wrap.append(cinp);
        colorRow.append(wrap);
      }
      body.append(colorRow);

      const toggleRow = make('div', 'studio-btn-strip');
      const toggleDefs = [
        ['textShadow', 'Тень'], ['gradientText', 'Градиент'], ['adaptiveContrast', 'Контур'],
        ...(pid === 'track' ? [['showCover', 'Обложка'], ['showArtist', 'Исполн.']] : []),
      ];
      const toggleBtns = new Map();
      let latestModel = model || {};
      for (const [tkey, tlbl] of toggleDefs) {
        const tb = this.button(tlbl, () => onPatch({ [tkey]: !Boolean(latestModel[tkey]) }), 'studio-mini-pill');
        toggleBtns.set(tkey, tb);
        toggleRow.append(tb);
      }
      body.append(toggleRow);
      box.append(body);

      const sync = (m) => {
        latestModel = m || {};
        const curAlign = latestModel.textAlign || 'auto';
        for (const b of alignBtns) {
          const on = b.dataset.val === curAlign;
          b.setAttribute('aria-pressed', String(on));
          b.classList.toggle('is-on', on);
        }
        const curValign = latestModel.textValign || 'center';
        for (const b of valignBtns) {
          const on = b.dataset.val === curValign;
          b.setAttribute('aria-pressed', String(on));
          b.classList.toggle('is-on', on);
        }
        for (const [k, b] of toggleBtns) {
          const on = Boolean(latestModel[k]);
          b.setAttribute('aria-pressed', String(on));
          b.classList.toggle('is-on', on);
        }
        for (const [k, c] of Object.entries(ctrls)) {
          if (document.activeElement === c.el) continue;
          const v = latestModel[k];
          if (c.type === 'num') {
            if (v !== undefined && v !== null) {
              const disp = c.mult === 1 ? Number(Number(v).toFixed(3)) : Math.round(Number(v) * c.mult);
              c.el.value = String(disp);
            }
          } else if (c.type === 'color') {
            if (typeof v === 'string' && /^#[0-9a-fA-F]{6}$/.test(v)) c.el.value = v;
          } else if (v !== undefined && v !== null) {
            c.el.value = String(v);
          }
        }
      };
      sync(model);
      return { el: box, sync };
    }

    jumpToObjectSettings(surface, pid) {
      const targetMap = {
        sphere: { orb: 'visual.style' },
        obs: {
          orb: 'overlay.style',
          track: 'overlay.font',
          lyrics: 'overlay.lyricsOffset',
          brand: 'overlay.branding',
          message: 'overlay.message',
          perf: 'overlay.fps',
        },
        widget: {
          orb: 'visual.style',
          track: 'widget.variant',
          perf: 'widget.fps',
        },
      };
      const fk = targetMap[surface]?.[pid] || 'overlay.font';
      let entry = this.fieldMap.get(fk);
      if (!entry && fk === 'visual.mixStyle') entry = this.fields.find(f => f.group === 'visual');
      if (!entry) return;
      // Reveal ONLY the targeted section/field locally without switching global ui_mode to Pro!
      this.revealLocalProTarget(entry.row);
      if (this.effectLab?.jumpToField) {
        this.effectLab.jumpToField(entry);
      } else {
        if (entry.group === 'overlay' || entry.group === 'widget') {
          window.hearshapeSwitchView?.('overlay');
          this.switchOverlaySub?.(entry.group === 'widget' ? 'windows' : 'obs');
        } else {
          window.hearshapeSwitchView?.('orb');
        }
        let cur = entry.row?.parentElement;
        while (cur) {
          if (cur.tagName === 'DETAILS') cur.open = true;
          cur = cur.parentElement;
        }
        entry.row?.scrollIntoView?.({ behavior: 'smooth', block: 'center' });
        entry.control?.focus?.();
      }
    }

    scrollToStudioCanvas() {
      // The pinned head is sticky: scrolling to it keeps the canvas toolbar visible right below it.
      const target = (this.studioPinnedHead && !this.studioPinnedHead.hidden) ? this.studioPinnedHead : (this.studioWrap || this.preview);
      if (!target || typeof target.scrollIntoView !== 'function') return;
      const run = () => {
        try { target.scrollIntoView({ behavior: 'smooth', block: 'start' }); } catch { target.scrollIntoView(); }
      };
      if (typeof requestAnimationFrame === 'function') requestAnimationFrame(run);
      else run();
    }

    /** One zoom control: the list shows the real scale, «Вписать (34%)» or a value set by Ctrl+wheel. */
    syncZoomSelect(scale) {
      const sel = this.zoomSelect;
      if (!sel) return;
      const pct = Math.round(scale * 100);
      const fitLabel = tr('obs.zoom_fit_pct', { pct }, `Вписать (${pct}%)`);
      const opts = ZOOM_PRESET_OPTIONS.map(([v, l]) => [v, v === 'fit' && this.previewZoom === 'fit' ? fitLabel : l]);
      const value = this.previewZoom === 'fit' ? 'fit' : String(pct);
      if (!opts.some(([v]) => v === value)) opts.push([value, pct + '%']);
      const sig = opts.map(o => o.join(':')).join('|');
      if (sel._zoomSig !== sig) { setOptions(sel, opts); sel._zoomSig = sig; }
      sel.value = value;
    }

    /** Preview mode (hidden, view, editor) and preview signal are segmented switches: exactly one button is on. */
    syncPreviewModeButtons() {
      const open = Boolean(this.preview && !this.preview.hidden);
      const mode = !open ? 'off' : (this.editActive ? 'edit' : 'view');
      for (const [btn, m] of [[this.previewOffButton, 'off'], [this.previewButton, 'view'], [this.editorButton, 'edit']]) {
        if (!btn) continue;
        btn.setAttribute('aria-pressed', String(mode === m));
        btn.classList.toggle('is-on', mode === m);
      }
      for (const [btn, on] of [[this.signalLiveButton, !this.demoActive], [this.demoButton, Boolean(this.demoActive)]]) {
        if (!btn) continue;
        btn.setAttribute('aria-pressed', String(on));
        btn.classList.toggle('is-on', on);
      }
    }

    /** Puts every overlay element back to its default place, size and box (staged in the draft while editing). */
    resetObsOffsets() {
      const resetPatch = {
        placements: {
          orb: { x: 0, y: 0 }, track: { x: 0, y: 0 }, brand: { x: 0, y: 0 },
          message: { x: 0, y: 0 }, lyrics: { x: 0, y: 0 },
        },
        itemScales: { orb: 1, track: 1, brand: 1, message: 1, lyrics: 1 },
        itemBoxes: {
          orb: { w: 0, h: 0 }, track: { w: 0, h: 0 }, brand: { w: 0, h: 0 },
          message: { w: 0, h: 0 }, lyrics: { w: 0, h: 0 },
        },
      };
      if (this.isObsDraftMode()) {
        this.stageObsDraft(resetPatch);
        this.setStatusText('Смещения сброшены в черновике — нажмите «Применить в OBS».');
        return;
      }
      Object.assign(this.config.overlay, resetPatch);
      this.changed('overlay', true);
      this.setStatusText('Смещения и размеры элементов OBS сброшены.');
    }

    togglePreviewEditor() {
      this.editActive = !this.editActive;
      this.editorButton?.setAttribute('aria-pressed', String(this.editActive));
      this.editorButton?.classList.toggle('is-on', this.editActive);
      if (this.preview.hidden && this.editActive && this.previewButton) {
        // Opens preview keeping current demoActive state intact!
        this.togglePreview(this.previewButton, true);
        if (this.preview.hidden) {
          // Panel preview is disabled: the editor did not open, so do not keep it marked as active.
          this.editActive = false;
          this.editorButton?.setAttribute('aria-pressed', 'false');
          this.editorButton?.classList.remove('is-on');
          this.syncPreviewModeButtons();
        }
        return;
      }
      const frame = this.preview?.querySelector('iframe');
      if (frame?.contentWindow) {
        // Toggle layout editor INSIDE the existing iframe without resetting Demo mode!
        frame.contentWindow.postMessage({ type: 'hearshape-edit', enabled: this.editActive, studio: this.editActive }, location.origin);
      }
      this.preview?.classList.toggle('is-resizable', this.editActive);
      this.renderStudioControls();
      this.updatePreviewSize();
      if (this.editActive) this.scrollToStudioCanvas();
      this.syncPreviewModeButtons();
    }

    closeOrbPreview() {
      this.previewViz?.dispose();
      this.previewViz = null;
      this.orbPreview?.replaceChildren();
    }

    closePreview() {
      this.closeOrbPreview();
      if (!this.preview) return;
      this.dropCleanDraft();
      this.preview.replaceChildren();
      this.preview.hidden = true;
      this.preview.classList.remove('is-resizable', 'is-tall');
      if (this.studioWrap) this.studioWrap.hidden = true;
      this.editActive = false;
      this.syncStudioWide(false);
      this._studioInspector = null;
      this.previewButton?.setAttribute('aria-expanded', 'false');
      this.editorButton?.setAttribute('aria-pressed', 'false');
      this.editorButton?.classList.remove('is-on');
      this.renderStudioControls();
      this.renderPreviewHint();
      this.syncPreviewModeButtons();
      this.placeOverlayStatus();
    }

    setPreviewZoom(next) {
      this.previewZoom = next === 'fit' ? 'fit' : String(Math.max(25, Math.min(250, Math.round(Number(next) || 100))));
      if (this.zoomSelect) {
        const opts = Array.from(this.zoomSelect.options || this.zoomSelect.children || []);
        const hasOpt = opts.some(o => o.value === this.previewZoom);
        if (hasOpt) this.zoomSelect.value = this.previewZoom;
      }
      this.updatePreviewSize();
    }

    stepPreviewZoom(dir) {
      const steps = [25, 50, 75, 100, 125, 150, 200];
      let cur = this.previewZoom === 'fit' ? Math.round((this._lastFitScale || 0.5) * 100) : Number(this.previewZoom) || 100;
      if (dir > 0) {
        const next = steps.find(s => s > cur + 2) ?? 200;
        this.setPreviewZoom(String(next));
      } else {
        const next = [...steps].reverse().find(s => s < cur - 2) ?? 25;
        this.setPreviewZoom(String(next));
      }
    }

    /** Zooms the editor by factor and keeps the scene point under the cursor (fx, fy: 0..1 of the scene) in place. */
    zoomPreviewAt(factor, fx, fy) {
      if (!this.preview || this.preview.hidden) return;
      const stage = this.preview.querySelector('.preview-zoom-stage');
      const cur = this.previewZoom === 'fit' ? (this._lastFitScale || .5) * 100 : Number(this.previewZoom) || 100;
      const next = Math.max(25, Math.min(250, cur * factor));
      if (Math.abs(next - cur) < .5) return;
      const hasPoint = Number.isFinite(fx) && Number.isFinite(fy) && stage;
      let px = 0, py = 0;
      if (hasPoint) {
        px = stage.offsetLeft + fx * stage.offsetWidth - this.preview.scrollLeft;
        py = stage.offsetTop + fy * stage.offsetHeight - this.preview.scrollTop;
      }
      this.setPreviewZoom(String(Math.round(next)));
      if (hasPoint) {
        this.preview.scrollLeft = stage.offsetLeft + fx * stage.offsetWidth - px;
        this.preview.scrollTop = stage.offsetTop + fy * stage.offsetHeight - py;
      }
    }

    togglePreview(button, edit = false) {
      if (!this.preview.hidden) {
        this.closePreview();
        return;
      }
      if (this.config?.visual?.disablePanelPreview) {
        this.setStatusText('Предпросмотр в панели отключён в разделе «Расширенная производительность». Включите его, чтобы открыть предпросмотр.');
        return;
      }
      this.editActive = Boolean(edit);
      this.preview.hidden = false;
      this.preview.classList.toggle('is-resizable', this.editActive);
      this.preview.classList.toggle('is-tall', Boolean(this.previewTall));
      if (this.studioWrap) this.studioWrap.hidden = false;
      button.setAttribute('aria-expanded', 'true');
      this.editorButton?.setAttribute('aria-pressed', String(this.editActive));
      this.editorButton?.classList.toggle('is-on', this.editActive);
      const stage = make('div', 'preview-zoom-stage');
      const view = make('iframe');
      view.title = 'Предпросмотр OBS Overlay';
      const params = ['preview=1'];
      if (this.editActive) { params.push('edit=1'); params.push('studio=1'); }
      if (this.demoActive) params.push('demo=1');
      view.addEventListener('load', () => {
        this.updatePreviewSize();
        if (this.obsDraft) this.pushPreviewDraft();
      });
      view.src = '/overlay?' + params.join('&');
      stage.append(view);
      this.preview.append(stage);
      this.renderStudioControls();
      this.updatePreviewSize();
      if (typeof requestAnimationFrame === 'function') {
        requestAnimationFrame(() => this.updatePreviewSize());
      }
      this.renderPreviewHint();
      this.syncPreviewModeButtons();
      if (this.editActive) this.scrollToStudioCanvas();
    }

    updatePreviewSize() {
      if (!this.preview || this.preview.hidden || !this.config) return;
      const theme = this.getOverlayModel() || this.config.overlay;
      const srcW = Math.max(240, Number(theme.width) || 1920);
      const srcH = Math.max(160, Number(theme.height) || 1080);
      const iframe = this.preview.querySelector('iframe');
      const stage = this.preview.querySelector('.preview-zoom-stage');
      let scale = 1;
      if (this.previewZoom !== 'fit') {
        scale = Math.max(0.25, Math.min(2.5, (Number(this.previewZoom) || 100) / 100));
        this.preview.classList.add('zoom-100');
        if (!this.preview.style.height && this.previewTall) this.preview.style.height = '72vh';
        else if (!this.previewTall && !this.preview.classList.contains('is-resizable')) this.preview.style.height = '';
        const dispW = Math.round(srcW * scale);
        const dispH = Math.round(srcH * scale);
        if (stage) {
          stage.style.width = dispW + 'px';
          stage.style.height = dispH + 'px';
        }
        if (iframe) {
          iframe.style.width = srcW + 'px';
          iframe.style.height = srcH + 'px';
          iframe.style.transform = scale === 1 ? 'none' : `scale(${scale.toFixed(4)})`;
        }
        this.syncZoomSelect(scale);
      } else {
        this.preview.classList.remove('zoom-100');
        const candidates = [
          Number(this.preview.clientWidth) || 0,
          Number(this.preview.parentElement?.clientWidth) || 0,
          Number(this.studioWrap?.clientWidth) || 0,
        ].filter((v) => v > 0);
        const vpCap = (typeof window !== 'undefined' && Number(window.innerWidth) > 0)
          ? Math.max(200, Number(window.innerWidth) - 24)
          : 0;
        let measuredW = candidates.length ? Math.min(...candidates) : 620;
        if (vpCap > 0) measuredW = Math.min(measuredW, vpCap);
        const availW = Math.max(200, measuredW);
        scale = Math.min(1, availW / srcW);
        this._lastFitScale = scale;
        const dispW = Math.round(srcW * scale);
        const dispH = Math.max(120, Math.round(srcH * scale));
        // The frame's border sits inside its height: without it the stage overflows by 2px and a scrollbar appears.
        const cs = typeof getComputedStyle === 'function' ? getComputedStyle(this.preview) : null;
        const frame = cs ? (parseFloat(cs.borderTopWidth) || 0) + (parseFloat(cs.borderBottomWidth) || 0) : 0;
        if (!this.previewTall) this.preview.style.height = (dispH + frame) + 'px';
        else this.preview.style.height = Math.max(dispH + frame, 560) + 'px';
        if (stage) {
          stage.style.width = dispW + 'px';
          stage.style.height = dispH + 'px';
        }
        if (iframe) {
          iframe.style.width = srcW + 'px';
          iframe.style.height = srcH + 'px';
          iframe.style.transform = `scale(${scale.toFixed(4)})`;
        }
        this.syncZoomSelect(scale);
      }
      if (iframe?.contentWindow) {
        iframe.contentWindow.postMessage({ type: 'hearshape-preview-scale', scale }, location.origin);
      }
    }

    // ── WIDGET LAYOUT STUDIO (OBS Studio parity for the Desktop Widget!) ──
    closeWidgetStudio() {
      if (!this.widgetPreview) return;
      this.widgetPreview.replaceChildren();
      this.widgetPreview.hidden = true;
      if (this.widgetStudioWrap) this.widgetStudioWrap.hidden = true;
      if (this.widgetDemoBtn) this.widgetDemoBtn.hidden = true;
      if (this.widgetZoomGroup) this.widgetZoomGroup.hidden = true;
      this.widgetStudioOpen = false;
      this._widgetStudioInspector = null;
      this.widgetEditorBtn?.setAttribute('aria-pressed', 'false');
      this.widgetEditorBtn?.classList.remove('is-on');
      if (!this.editActive) this.syncStudioWide(false);
    }

    toggleWidgetStudio() {
      if (this.widgetStudioOpen) {
        this.closeWidgetStudio();
        return;
      }
      if (this.config?.visual?.disablePanelPreview) {
        this.setStatusText('Предпросмотр в панели отключён в разделе «Расширенная производительность». Включите его, чтобы открыть редактор виджета.');
        return;
      }
      this.widgetStudioOpen = true;
      this.widgetStudioWrap.hidden = false;
      this.widgetPreview.hidden = false;
      if (this.widgetDemoBtn) this.widgetDemoBtn.hidden = false;
      if (this.widgetZoomGroup) this.widgetZoomGroup.hidden = false;
      this.widgetEditorBtn?.setAttribute('aria-pressed', 'true');
      this.widgetEditorBtn?.classList.add('is-on');
      const stage = make('div', 'preview-zoom-stage');
      const view = make('iframe');
      view.title = 'Редактор размещения виджета';
      const params = ['preview=1', 'mode=desktop', 'edit=1', 'studio=1'];
      if (this.widgetStudioDemo) params.push('demo=1');
      view.addEventListener('load', () => this.updateWidgetPreviewSize());
      view.src = '/overlay?' + params.join('&');
      stage.append(view);
      this.widgetPreview.replaceChildren(stage);
      this.syncStudioWide(true);
      this.renderWidgetStudioControls();
      this.updateWidgetPreviewSize();
      if (typeof requestAnimationFrame === 'function') {
        requestAnimationFrame(() => this.updateWidgetPreviewSize());
      }
    }

    setWidgetPreviewZoom(next) {
      this.widgetPreviewZoom = next === 'fit' ? 'fit' : String(Math.max(25, Math.min(250, Math.round(Number(next) || 100))));
      if (this.widgetZoomSelect) {
        const opts = Array.from(this.widgetZoomSelect.options || this.widgetZoomSelect.children || []);
        const hasOpt = opts.some(o => o.value === this.widgetPreviewZoom);
        if (hasOpt) this.widgetZoomSelect.value = this.widgetPreviewZoom;
      }
      this.updateWidgetPreviewSize();
    }

    stepWidgetPreviewZoom(dir) {
      const steps = [25, 50, 75, 100, 125, 150, 200];
      const cur = this.widgetPreviewZoom === 'fit' ? Math.round((this._lastWidgetFitScale || 1) * 100) : Number(this.widgetPreviewZoom) || 100;
      const next = dir > 0
        ? (steps.find(s => s > cur + 2) ?? 200)
        : ([...steps].reverse().find(s => s < cur - 2) ?? 25);
      this.setWidgetPreviewZoom(String(next));
    }

    updateWidgetPreviewSize() {
      if (!this.widgetPreview || this.widgetPreview.hidden || !this.config?.widget) return;
      const w = this.config.widget;
      const srcW = Math.max(140, Number(w.width) || (w.variant === 'track' ? 420 : 260));
      const srcH = Math.max(140, Number(w.height) || (w.variant === 'track' ? 200 : 260));
      const iframe = this.widgetPreview.querySelector('iframe');
      const stage = this.widgetPreview.querySelector('.preview-zoom-stage');
      let scale = 1;
      if (this.widgetPreviewZoom !== 'fit') {
        scale = Math.max(0.25, Math.min(2.5, (Number(this.widgetPreviewZoom) || 100) / 100));
        this.widgetPreview.classList.add('zoom-100');
      } else {
        this.widgetPreview.classList.remove('zoom-100');
        const availW = Math.max(220, Number(this.widgetPreview.clientWidth) || 520);
        scale = Math.min(1.5, availW / srcW);
        this._lastWidgetFitScale = scale;
      }
      const dispW = Math.round(srcW * scale);
      const dispH = Math.max(160, Math.round(srcH * scale));
      if (this.widgetPreviewZoom === 'fit') this.widgetPreview.style.height = Math.max(dispH, 220) + 'px';
      if (stage) {
        stage.style.width = dispW + 'px';
        stage.style.height = dispH + 'px';
      }
      if (iframe) {
        iframe.style.width = srcW + 'px';
        iframe.style.height = srcH + 'px';
        iframe.style.transform = scale === 1 ? 'none' : `scale(${scale.toFixed(4)})`;
      }
      if (iframe?.contentWindow) {
        iframe.contentWindow.postMessage({ type: 'hearshape-preview-scale', scale }, location.origin);
      }
    }

    renderWidgetStudioControls() {
      if (!this.widgetStudioWrap || !this.widgetStudioOpen || !this.config?.widget) return;
      const w = this.config.widget;
      const o = this.config.overlay || {};
      const st = this.widgetStudioState;
      this.widgetUndoBtn.disabled = !st.canUndo;
      this.widgetRedoBtn.disabled = !st.canRedo;

      const gridToggleDefs = [
        ['editorGrid', 'Сетка'], ['editorGuides', 'Оси'], ['editorSnap', 'Прилипание'], ['editorLabels', 'Подписи'],
      ];
      const gridNodes = gridToggleDefs.map(([k, lbl]) => {
        const b = this.button(lbl, () => this.sendWidgetStudioCmd({ cmd: 'editor-opt', key: k, val: !(o[k] ?? true) }));
        b.setAttribute('aria-pressed', String(Boolean(o[k] ?? true)));
        b.classList.toggle('is-on', Boolean(o[k] ?? true));
        return b;
      });
      const stepSel = make('select', 'ctrl-select studio-step-sel');
      setOptions(stepSel, [['2', '2%'], ['5', '5%'], ['10', '10%'], ['15', '15%'], ['20', '20%']]);
      stepSel.value = String(o.editorGridSize || 5);
      stepSel.addEventListener('change', () => this.sendWidgetStudioCmd({ cmd: 'editor-opt', key: 'editorGridSize', val: Number(stepSel.value) }));
      this.widgetGridControls.replaceChildren(...gridNodes, stepSel);

      const labels = { orb: 'Сфера', track: 'Карточка трека' };
      const elIds = w.variant === 'track' ? ['orb', 'track'] : ['orb'];
      const elRows = elIds.map(id => {
        const selected = st.selectedIds.includes(id);
        const locked = (w.lockedItems || []).includes(id) || st.lockedItems.includes(id);
        const row = make('div', 'studio-el-row' + (selected ? ' is-selected' : ''));
        const pick = make('button', 'studio-el-pick', labels[id] || id);
        pick.type = 'button';
        pick.addEventListener('click', e => this.sendWidgetStudioCmd({ cmd: 'select', id, multi: e.shiftKey || e.ctrlKey || e.metaKey }));
        const lockBtn = make('button', 'studio-el-lock');
        lockBtn.type = 'button';
        lockBtn.setAttribute('aria-pressed', String(locked));
        lockBtn.title = locked ? 'Разблокировать элемент' : 'Заблокировать элемент';
        lockBtn.innerHTML = locked
          ? '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>'
          : '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 9.9-1"/></svg>';
        lockBtn.addEventListener('click', () => this.sendWidgetStudioCmd({ cmd: 'toggle-lock', id }));
        row.append(pick, lockBtn);
        return row;
      });
      this.widgetLeftRail.replaceChildren(make('div', 'studio-rail-title', 'Элементы виджета'), ...elRows);

      const pid = elIds.includes(st.primaryId) ? st.primaryId : 'orb';
      const isText = pid === 'track';
      const pos = w.placements?.[pid] || { x: 0, y: 0 };
      const sc = Math.round((w.itemScales?.[pid] ?? 1) * 100);
      const box = w.itemBoxes?.[pid] || { w: 0, h: 0 };
      const locked = (w.lockedItems || []).includes(pid);
      const titleText = `${labels[pid] || pid}${locked ? ' · Заблокирован' : ''}`;
      const vals = {
        x: String(Number((pos.x || 0).toFixed(1))),
        y: String(Number((pos.y || 0).toFixed(1))),
        w: box.w ? String(box.w) : '',
        h: box.h ? String(box.h) : '',
        scale: String(sc),
      };
      const mergedTextModel = { ...o, ...(w.textStyle || {}) };

      const cached = this._widgetStudioInspector;
      if (cached && cached.pid === pid && cached.isText === isText && this.widgetRightRail.contains(cached.titleEl)) {
        cached.titleEl.textContent = titleText;
        for (const [k, inp] of Object.entries(cached.inputs)) {
          if (!inp) continue;
          inp.disabled = locked;
          if (document.activeElement !== inp && inp.value !== vals[k]) inp.value = vals[k];
        }
        cached.syncText?.(mergedTextModel);
        return;
      }

      const inputs = {};
      const numField = (key, lbl, valStr, min, max, step, onCommit, placeholder = '') => {
        const wrap = make('label', 'studio-num-row');
        wrap.append(make('span', '', lbl));
        const inp = make('input', 'visual-num-input');
        inp.type = 'number'; inp.min = min; inp.max = max; inp.step = step;
        if (placeholder) inp.placeholder = placeholder;
        inp.value = valStr;
        inp.disabled = locked;
        inp.addEventListener('change', () => {
          const n = inp.value.trim() === '' ? 0 : inp.valueAsNumber;
          if (Number.isFinite(n)) onCommit(n);
        });
        inputs[key] = inp;
        wrap.append(inp);
        return wrap;
      };

      const livePos = () => this.config?.widget?.placements?.[pid] || { x: 0, y: 0 };
      const liveBox = () => this.config?.widget?.itemBoxes?.[pid] || { w: 0, h: 0 };
      const titleEl = make('div', 'studio-rail-title', titleText);
      const rightNodes = [
        titleEl,
        numField('x', 'X (%)', vals.x, -100, 100, 0.5, v => this.sendWidgetStudioCmd({ cmd: 'move', id: pid, x: v, y: livePos().y || 0 })),
        numField('y', 'Y (%)', vals.y, -100, 100, 0.5, v => this.sendWidgetStudioCmd({ cmd: 'move', id: pid, x: livePos().x || 0, y: v })),
      ];
      if (isText) {
        rightNodes.push(
          numField('w', 'Ширина (%)', vals.w, 0, 100, 1, v => this.sendWidgetStudioCmd({ cmd: 'resize-box', id: pid, w: v, h: liveBox().h || 0 }), 'Авто'),
          numField('h', 'Высота (%)', vals.h, 0, 100, 1, v => this.sendWidgetStudioCmd({ cmd: 'resize-box', id: pid, w: liveBox().w || 0, h: v }), 'Авто'),
        );
      }
      rightNodes.push(
        numField('scale', 'Масштаб (%)', vals.scale, 20, 500, 5, v => this.sendWidgetStudioCmd({ cmd: 'scale', id: pid, scale: v / 100 })),
      );
      let syncText = null;
      if (isText) {
        const tf = this._buildStudioTextFormatBlock('widget', pid, mergedTextModel, patch => {
          this.config.widget.textStyle = { ...(this.config.widget.textStyle || {}), ...patch };
          this.sendWidgetStudioCmd({ cmd: 'patch', patch });
          this.changed('widget', false);
        });
        syncText = tf.sync;
        rightNodes.push(tf.el);
      }
      const actRow = make('div', 'visual-actions');
      if (isText) actRow.append(this.button('Авто Ш×В', () => this.sendWidgetStudioCmd({ cmd: 'resize-box', id: pid, w: 0, h: 0 })));
      actRow.append(this.button('Сбросить элемент', () => this.sendWidgetStudioCmd({ cmd: 'reset-item', id: pid })));
      rightNodes.push(actRow);
      const jumpRow = make('div', 'studio-jump-row');
      jumpRow.append(this.button('Расширенные настройки объекта →', () => this.jumpToObjectSettings('widget', pid), 'studio-jump-btn'));
      rightNodes.push(jumpRow);
      this.widgetRightRail.replaceChildren(...rightNodes);
      this._widgetStudioInspector = { pid, isText, titleEl, inputs, syncText };
    }

    syncPanelPreviewState() {
      const disabled = Boolean(this.config?.visual?.disablePanelPreview);
      const notice = document.getElementById('orbPreviewPausedNotice');
      if (notice) notice.hidden = !disabled;
      const hideBtn = document.getElementById('orbPreviewHideBtn');
      if (hideBtn) {
        hideBtn.setAttribute('aria-pressed', String(disabled));
        const ico = disabled
          ? '<svg class="orb-hide-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/></svg>'
          : '<svg class="orb-hide-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94"/><path d="M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19"/><line x1="1" y1="1" x2="23" y2="23"/></svg>';
        const key = disabled ? 'orb.preview.show' : 'orb.preview.hide';
        const label = window.HearShapeI18n?.t(key) || (disabled ? 'Показать' : 'Скрыть');
        hideBtn.innerHTML = `${ico}<span class="orb-hide-label" data-i18n="${key}">${label}</span>`;
      }
      if (disabled) {
        this.visualizer?.stop?.();
        if (this.preview && !this.preview.hidden) this.closePreview();
        if (this.widgetStudioOpen) this.closeWidgetStudio();
      } else if (this.visualizer && !this.visualizer.running && typeof this.visualizer.start === 'function') {
        this.visualizer.start();
      }
    }

    refreshPresets() {
      for (const { collection, select, syncButtons } of this.pickers) {
        const selected = select.value;
        const names = Object.keys(this.config[collection] || {});
        setOptions(select, [['', collection === 'themes' ? 'Выберите тему' : 'Выберите пресет'], ...names.map(name => [name, name])]);
        Array.from(select.options || []).forEach(option => { if (option.value) option.setAttribute?.('data-no-translate', ''); });
        select.value = names.includes(selected) ? selected : '';
        syncButtons?.();
      }
    }

    refresh() {
      if (!this.config) return;
      const overlayModel = this.getOverlayModel();
      for (const [id, box] of this.favoriteControls || []) box.checked = this.config.visual.favorites?.includes(id) || false;
      for (const { group, key, control, type, numInput } of this.fields) {
        const src = group === 'effects'
          ? this.config.visual.effects
          : (group === 'overlay' && !LIVE_ONLY_OVERLAY_KEYS.has(key) ? overlayModel : this.config[group]);
        const value = src?.[key];
        if (value === undefined || value === null) continue;
        if (type === 'checkbox') control.checked = Boolean(value);
        else if (document.activeElement !== control) control.value = String(value);
        if (numInput && document.activeElement !== numInput) numInput.value = String(Math.round(value * 100));
      }
      this.syncDraftBar();
      this.syncConditionalControls();
      this.syncWidgetActionButtons();
      this.syncOrbQuickControls();
      this.refreshDevices();
      this.refreshPresets();
      this.refreshLrcCard();
      this.renderStudioControls();
      this.renderWidgetStudioControls();
      this.effectLab?.refreshLayerEditor();
      this.effectLab?.renderWarnings();
      this.updatePreviewSize();
      this.updateWidgetPreviewSize();
      this.renderPreviewHint();
      this.renderSyncDiag();
      this.syncPanelPreviewState();
    }

    apply() {
      this.visualizer.configure(this.config.visual);
      if (this.previewViz) this.previewViz.configure(this.config.visual);
      this.onStyle(this.config.visual.style || 'auto');
      this.onMotionChange?.(this.visualizer.reduced);
      this.syncPanelPreviewState();
    }

    changed(group, refresh = true) {
      if (refresh) this.refresh();
      else { this.syncConditionalControls(); this.updatePreviewSize(); }
      if (group === 'visual') this.apply();
      this.queue(group);
    }

    get config() { return this._config; }

    // A whole config only ever comes from the server: remember it to tell later edits apart.
    set config(value) {
      this._config = value;
      this.synced = value ? structuredClone(value) : null;
    }

    queue(group) {
      this.pending[group] = structuredClone(this.config[group]);
      this.version++;
      this.saveRetries = 0;
      clearTimeout(this.saveTimer);
      this.saveTimer = setTimeout(() => this.save(), 140);
    }

    async save() {
      if (this.saving || !Object.keys(this.pending).length) return;
      this.saving = true;
      const outgoing = this.pending;
      this.pending = {};
      const version = this.version;
      let failed = false;
      try {
        const body = { ...outgoing };
        // An empty group is a reset and is sent as it is.
        const groups = ['visual', 'overlay', 'widget'].filter((g) => this.synced?.[g] && Object.keys(body[g] || {}).length);
        if (groups.length) {
          const current = await fetch('/api/visual', { cache: 'no-store' });
          if (!current.ok) throw new Error('HTTP ' + current.status);
          const fresh = await current.json();
          for (const g of groups) body[g] = rebase(fresh[g] || {}, this.synced[g], body[g]);
        }
        const reply = await fetch('/api/visual', {
          method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
        });
        if (!reply.ok) throw new Error('HTTP ' + reply.status);
        const saved = await reply.json();
        if (saved.visual_state) {
          this.visualizer.syncVisualState(saved.visual_state);
          delete saved.visual_state;
        }
        this.saveRetries = 0;
        if (this.version === version) {
          this.config = saved;
          this.refresh();
          this.apply();
        } else if (this.synced) {
          for (const g of Object.keys(outgoing)) this.synced[g] = structuredClone(outgoing[g]);
        }
      } catch {
        // Keep the unsent groups: a newer edit of the same group already replaced them.
        for (const g of Object.keys(outgoing)) if (!(g in this.pending)) this.pending[g] = outgoing[g];
        failed = true;
        this.setStatusText('Не удалось сохранить настройки визуализации.');
      } finally {
        this.saving = false;
        if (failed) {
          clearTimeout(this.saveTimer);
          this.saveRetries = (this.saveRetries || 0) + 1;
          // A few spaced retries; after that the next edit sends everything.
          if (this.saveRetries <= SAVE_RETRY_LIMIT) this.saveTimer = setTimeout(() => this.save(), SAVE_RETRY_MS);
        } else if (Object.keys(this.pending).length) this.save();
      }
    }
  }

  window.HearShapeVisualControls = HearShapeVisualControls;
  HearShapeVisualControls.rebase = rebase;
})();
