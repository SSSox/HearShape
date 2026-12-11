(() => {
  'use strict';

  const modes = [
    ['now','Сфера и трек (Now Playing)'],['orb','Только сфера (Orb Only)'],['text','Только текст (Minimal Text)'],
    ['brb','Пауза (BRB)'],['starting','Скоро начнём (Starting Soon)'],['horizontal','Горизонтальная'],
    ['vertical','Вертикальная'],['compact','Компактная'],['minimal','Минимальная'],['album','Обложка альбома'],
    ['ncs','NCS Mode'],['lyrics','Текст песни (Lyrics)'],['portrait','Портретная (9:16)'],
    ['ultrawide','Сверхширокая'],['background','Фоновая сфера'],['fullscreen','На весь экран'],
    ['desktop','Виджет рабочего стола'],['floating','Поверх окон'],['wallpaper','Живые обои'],
  ];
  const obsQuickModes = ['now', 'orb', 'text', 'brb'];
  const obsOnlyModes = modes.filter(([id]) => !['desktop', 'floating', 'wallpaper'].includes(id));
  const anchors = [
    ['free','Свободно'],['top-left','Верхний левый'],['top','Верх'],['top-right','Верхний правый'],
    ['left','Слева'],['center','По центру'],['right','Справа'],['bottom-left','Нижний левый'],
    ['bottom','Низ'],['bottom-right','Нижний правый'],
  ];
  const anchorCoords = {
    'top-left':[0,0],top:[50,0],'top-right':[100,0],left:[0,50],center:[50,50],right:[100,50],
    'bottom-left':[0,100],bottom:[50,100],'bottom-right':[100,100],
  };
  const suggested = {
    horizontal:'bottom',vertical:'left',compact:'bottom-right',text:'bottom-left',
    fullscreen:'center',background:'center',wallpaper:'center',portrait:'center',ultrawide:'center',
    album:'bottom-left',desktop:'center',floating:'center',lyrics:'center',brb:'center',starting:'center',
  };
  const fonts = {
    system: 'system-ui, -apple-system, Segoe UI, sans-serif',
    serif: 'Georgia, Cambria, serif',
    mono: 'Cascadia Code, Consolas, monospace',
    editorial: 'Palatino Linotype, Book Antiqua, Georgia, serif',
    display: 'Segoe UI Semibold, Segoe UI Variable Display, Segoe UI, sans-serif',
    geometric: 'Bahnschrift, Century Gothic, Futura, sans-serif',
    condensed: 'Bahnschrift Condensed, Arial Narrow, Segoe UI, sans-serif',
  };
  const itemLabels = { orb: 'Сфера', track: 'Трек', brand: 'Подпись', message: 'Сообщение', lyrics: 'Текст' };
  const TEXT_ITEMS = new Set(['track', 'brand', 'message', 'lyrics']);
  const VALIGN_MAP = { start: 'flex-start', center: 'center', end: 'flex-end' };
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  const style = (element, values) => { for (const [key, val] of Object.entries(values)) element.style.setProperty('--' + key, val); };

  function readable(color, enabled) {
    // Imported themes may use any CSS colour; only #rrggbb can be brightened here.
    if (!enabled || !/^#[0-9a-f]{6}$/i.test(color)) return color;
    const rgb = [1, 3, 5].map(index => parseInt(color.slice(index, index + 2), 16) / 255);
    const luma = values => values.reduce((sum, component, i) => sum + [.2126, .7152, .0722][i] *
      (component <= .04045 ? component / 12.92 : ((component + .055) / 1.055) ** 2.4), 0);
    let blend = 0;
    while (blend < .62 && luma(rgb.map(value => value + (1 - value) * blend)) < .30) blend += .06;
    return 'rgb(' + rgb.map(value => Math.round((value + (1 - value) * blend) * 255)).join(' ') + ')';
  }

  class OverlayLayout {
    constructor(root, editable, callbacks = {}) {
      this.root = root;
      this.editable = Boolean(editable);
      this.onPatch = callbacks.onPatch || null;
      this.onEditToggle = callbacks.onEditToggle || null;
      this.items = Object.fromEntries([...root.querySelectorAll('[data-item]')].map(node => [node.dataset.item, node]));
      this.state = null;
      this.selectedId = 'orb';
      this.selectedIds = new Set(['orb']);
      this.undoStack = [];
      this.redoStack = [];
      this.onSelectionChange = callbacks.onSelectionChange || null;
      this.activeTab = 'item';
      this.panelCollapsed = true;
      this.panelPos = null;
      this.previewScale = 1;
      this.handlersInstalled = false;
      this.editorOpts = {
        editorGrid: true,
        editorGridSize: 5,
        editorGuides: true,
        editorSafeGuide: true,
        editorSnap: true,
        editorLabels: true,
      };
      this.overlayLayer = document.getElementById('layout-editor-overlay');
      this.editorBar = document.getElementById('editor-bar');
      this.editorBody = this.editorBar?.querySelector('.editor-bar-body') || null;
      this.snapLineX = this.overlayLayer?.querySelector('.snap-line-x') || null;
      this.snapLineY = this.overlayLayer?.querySelector('.snap-line-y') || null;
      this.coordsBadge = this.overlayLayer?.querySelector('.editor-coords') || null;

      for (const [id, node] of Object.entries(this.items)) {
        node.dataset.label = itemLabels[id] || id;
      }
      this.installEditorBar();
      this.installViewportControls();
      this.setEditable(this.editable, false);
      window.addEventListener?.('resize', () => this.clampPanelPosition());
      window.addEventListener?.('keydown', event => {
        if (!this.editable || !this.state) return;
        if (event.target?.closest?.('input, select, textarea')) return;
        if ((event.ctrlKey || event.metaKey) && !event.altKey) {
          const k = event.key.toLowerCase();
          if (k === 'z' && !event.shiftKey) {
            event.preventDefault();
            this.undo();
          } else if (k === 'y' || (k === 'z' && event.shiftKey)) {
            event.preventDefault();
            this.redo();
          }
        }
      });
    }

    _snapshotGeometry() {
      if (!this.state) return null;
      const clone = obj => JSON.parse(JSON.stringify(obj));
      return {
        placements: clone(this.state.placements || {}),
        itemScales: clone(this.state.itemScales || {}),
        itemBoxes: clone(this.state.itemBoxes || {}),
        lockedItems: [...(this.state.lockedItems || [])],
        x: this.state.x,
        y: this.state.y,
        anchor: this.state.anchor,
        freeDragged: Boolean(this.state.freeDragged),
      };
    }

    _pushUndo() {
      const snap = this._snapshotGeometry();
      if (!snap) return;
      this.undoStack.push(snap);
      if (this.undoStack.length > 40) this.undoStack.shift();
      this.redoStack.length = 0;
    }

    undo() {
      if (!this.undoStack.length || !this.state) return false;
      const cur = this._snapshotGeometry();
      if (cur) this.redoStack.push(cur);
      const prev = this.undoStack.pop();
      this.output(prev, { recordUndo: false });
      return true;
    }

    redo() {
      if (!this.redoStack.length || !this.state) return false;
      const cur = this._snapshotGeometry();
      if (cur) this.undoStack.push(cur);
      const next = this.redoStack.pop();
      this.output(next, { recordUndo: false });
      return true;
    }

    isLocked(id) {
      return Array.isArray(this.state?.lockedItems) && this.state.lockedItems.includes(id);
    }

    toggleLock(id) {
      if (!this.items[id] || !this.state) return;
      const cur = new Set(this.state.lockedItems || []);
      if (cur.has(id)) cur.delete(id);
      else cur.add(id);
      this.output({ lockedItems: [...cur] });
    }

    alignSelection(mode) {
      if (!this.state) return;
      const ids = [...this.selectedIds].filter(id => this.items[id] && !this.items[id].hidden && !this.isLocked(id));
      if (!ids.length) return;
      const vw = Math.max(1, window.innerWidth || 1000);
      const vh = Math.max(1, window.innerHeight || 600);
      const rects = Object.fromEntries(ids.map(id => [id, this._itemRect(id)]));
      // One element aligns to the canvas; several align to the box around them.
      const frame = ids.length === 1
        ? { l: 0, t: 0, r: vw, b: vh }
        : this._unionRect(ids.map(id => rects[id]));
      const nextPlacements = { ...(this.state.placements || {}) };
      for (const id of ids) {
        const r = rects[id];
        let dx = 0, dy = 0;
        if (mode === 'left') dx = frame.l - r.l;
        else if (mode === 'center-x') dx = (frame.l + frame.r) / 2 - (r.l + r.r) / 2;
        else if (mode === 'right') dx = frame.r - r.r;
        else if (mode === 'top') dy = frame.t - r.t;
        else if (mode === 'center-y') dy = (frame.t + frame.b) / 2 - (r.t + r.b) / 2;
        else if (mode === 'bottom') dy = frame.b - r.b;
        const p = nextPlacements[id] || { x: 0, y: 0 };
        nextPlacements[id] = {
          x: Number(clamp(Number(p.x || 0) + dx / vw * 100, -100, 100).toFixed(2)),
          y: Number(clamp(Number(p.y || 0) + dy / vh * 100, -100, 100).toFixed(2)),
        };
      }
      this.output({ placements: nextPlacements });
    }

    _itemRect(id) {
      const r = this.items[id]?.getBoundingClientRect?.() || { left: 0, top: 0, right: 0, bottom: 0 };
      return { l: r.left, t: r.top, r: r.right, b: r.bottom };
    }

    _unionRect(rects) {
      return {
        l: Math.min(...rects.map(r => r.l)), t: Math.min(...rects.map(r => r.t)),
        r: Math.max(...rects.map(r => r.r)), b: Math.max(...rects.map(r => r.b)),
      };
    }

    /** Lines a moving box can stick to: canvas edges and centre, the safe frame, and every other visible element. */
    _snapTargets(excludeIds) {
      const vw = Math.max(1, window.innerWidth || 1000);
      const vh = Math.max(1, window.innerHeight || 600);
      const xs = [{ v: 0 }, { v: vw / 2, center: true }, { v: vw }];
      const ys = [{ v: 0 }, { v: vh / 2, center: true }, { v: vh }];
      if (this.editorOpts.editorSafeGuide) {
        const safe = document.querySelector('.editor-safe-frame')?.getBoundingClientRect?.();
        if (safe && safe.width > 0) {
          xs.push({ v: safe.left }, { v: safe.right });
          ys.push({ v: safe.top }, { v: safe.bottom });
        }
      }
      for (const [id, node] of Object.entries(this.items)) {
        if (excludeIds.includes(id) || node.hidden) continue;
        const r = this._itemRect(id);
        if (r.r - r.l < 1 || r.b - r.t < 1) continue;
        const span = { from: r, item: id };
        xs.push({ v: r.l, ...span }, { v: (r.l + r.r) / 2, ...span }, { v: r.r, ...span });
        ys.push({ v: r.t, ...span }, { v: (r.t + r.b) / 2, ...span }, { v: r.b, ...span });
      }
      return { xs, ys };
    }

    /** Snaps one axis: the box's start, middle or end edge to the nearest target within tol pixels. */
    _snapAxis(lo, hi, targets, tol) {
      let best = null;
      for (const edge of [lo, (lo + hi) / 2, hi]) {
        for (const t of targets) {
          const d = t.v - edge;
          if (Math.abs(d) <= tol && (!best || Math.abs(d) < Math.abs(best.d))) best = { d, t };
        }
      }
      return best;
    }

    _snapTolerance() {
      // About 6 screen pixels whatever the editor zoom is.
      return 6 / Math.max(.1, this.rawPreviewScale || this.previewScale || 1);
    }

    _showSmartGuides(box, gx, gy) {
      const vw = Math.max(1, window.innerWidth || 1000);
      const vh = Math.max(1, window.innerHeight || 600);
      const place = (line, hit, vertical) => {
        if (!line) return;
        if (!hit || !this.editorOpts.editorGuides) { line.hidden = true; return; }
        line.hidden = false;
        line.classList.toggle('is-center', Boolean(hit.t.center));
        if (vertical) {
          line.style.left = (hit.t.v / vw * 100) + '%';
          const from = hit.t.from ? Math.min(box.t, hit.t.from.t) : 0;
          const to = hit.t.from ? Math.max(box.b, hit.t.from.b) : vh;
          line.style.top = from + 'px';
          line.style.bottom = 'auto';
          line.style.height = Math.max(1, to - from) + 'px';
        } else {
          line.style.top = (hit.t.v / vh * 100) + '%';
          const from = hit.t.from ? Math.min(box.l, hit.t.from.l) : 0;
          const to = hit.t.from ? Math.max(box.r, hit.t.from.r) : vw;
          line.style.left = from + 'px';
          line.style.right = 'auto';
          line.style.width = Math.max(1, to - from) + 'px';
        }
      };
      place(this.snapLineX, gx, true);
      place(this.snapLineY, gy, false);
    }

    /** Small elements keep only their corner handles, so the handles never hide the element. */
    _markCompact() {
      const s = Math.max(.1, this.rawPreviewScale || this.previewScale || 1);
      for (const node of Object.values(this.items)) {
        const r = node.getBoundingClientRect?.();
        if (!r) continue;
        // A middle handle needs room between the two corner handles on its side.
        node.classList.toggle('is-narrow', r.width * s < 24);
        node.classList.toggle('is-short', r.height * s < 20);
      }
    }

    _ensurePlaceholder() {
      const track = this.items.track;
      if (!track || track.querySelector(':scope > .item-placeholder')) return;
      const ph = document.createElement('div');
      ph.className = 'item-placeholder';
      ph.setAttribute('aria-hidden', 'true');
      const title = document.createElement('span');
      title.className = 'item-placeholder-title';
      title.textContent = 'Название песни';
      const artist = document.createElement('span');
      artist.className = 'item-placeholder-artist';
      artist.textContent = 'Исполнитель';
      ph.append(title, artist);
      track.append(ph);
    }

    _postToHost(message) {
      if (typeof parent === 'undefined' || parent === window) return;
      parent.postMessage(message, location.origin);
    }

    /** Ctrl+wheel or a trackpad pinch zooms the editor around the cursor; Space+drag or the middle button pans it. */
    installViewportControls() {
      if (typeof window.addEventListener !== 'function') return;
      window.addEventListener('wheel', event => {
        if (!this.editable || !(event.ctrlKey || event.metaKey)) return;
        event.preventDefault();
        this._postToHost({
          type: 'hearshape-editor-zoom',
          factor: Math.exp(clamp(-event.deltaY, -120, 120) * .0035),
          fx: event.clientX / Math.max(1, window.innerWidth || 1),
          fy: event.clientY / Math.max(1, window.innerHeight || 1),
        });
      }, { passive: false });
      this.spaceHeld = false;
      window.addEventListener('keydown', event => {
        if (!this.editable || event.code !== 'Space' || event.target?.closest?.('input, select, textarea, button')) return;
        event.preventDefault();
        if (!this.spaceHeld) {
          this.spaceHeld = true;
          document.body.dataset.panReady = 'true';
        }
      });
      const releaseSpace = () => {
        this.spaceHeld = false;
        delete document.body.dataset.panReady;
      };
      window.addEventListener('keyup', event => { if (event.code === 'Space') releaseSpace(); });
      // Focus leaving the frame with Space held would otherwise leave every click panning.
      window.addEventListener('blur', releaseSpace);
      window.addEventListener('pointerdown', event => {
        if (!this.editable || !(event.button === 1 || (event.button === 0 && this.spaceHeld))) return;
        event.preventDefault();
        event.stopPropagation();
        // Screen coordinates do not change when the frame scrolls under the pointer.
        let lastX = event.screenX, lastY = event.screenY;
        document.body.dataset.panning = 'true';
        const move = ev => {
          // The button was let go outside this frame: no pointerup arrives here, so end the pan now.
          if (ev.buttons === 0) { up(); return; }
          const dx = ev.screenX - lastX, dy = ev.screenY - lastY;
          lastX = ev.screenX;
          lastY = ev.screenY;
          if (dx || dy) this._postToHost({ type: 'hearshape-editor-pan', dx, dy });
        };
        const up = () => {
          window.removeEventListener('pointermove', move, true);
          window.removeEventListener('pointerup', up, true);
          window.removeEventListener('pointercancel', up, true);
          delete document.body.dataset.panning;
        };
        window.addEventListener('pointermove', move, true);
        window.addEventListener('pointerup', up, true);
        window.addEventListener('pointercancel', up, true);
      }, true);
    }

    _notifyStudio() {
      if (!this.onSelectionChange) return;
      const visibleItems = Object.entries(this.items).filter(([, node]) => !node.hidden).map(([id]) => id);
      this.onSelectionChange({
        selectedIds: [...this.selectedIds],
        primaryId: this.selectedId,
        lockedItems: [...(this.state?.lockedItems || [])],
        visibleItems,
        canUndo: this.undoStack.length > 0,
        canRedo: this.redoStack.length > 0,
      });
    }

    setEditable(enabled, notify = true) {
      const next = Boolean(enabled);
      this.editable = next;
      document.body.dataset.editable = String(next);
      if (this.overlayLayer) this.overlayLayer.hidden = !next;
      if (this.editorBar) this.editorBar.hidden = !next;
      for (const [id, node] of Object.entries(this.items)) {
        if (next) {
          node.tabIndex = 0;
          node.setAttribute('aria-label', `${itemLabels[id] || id}. Перетаскивайте мышью, тяните за края/углы или используйте стрелки и +/-.`);
        } else {
          node.removeAttribute('tabindex');
          node.removeAttribute('aria-label');
        }
        node.classList.toggle('selected-item', next && id === this.selectedId);
      }
      if (next) {
        if (!this.handlersInstalled) this.installHandlers();
        // Auto-collapse in compact windows / scaled-down previews so controls NEVER obstruct the canvas!
        const effW = (window.innerWidth || 1000) * (this.previewScale || 1);
        const effH = (window.innerHeight || 600) * (this.previewScale || 1);
        const compact = effW < 640 || effH < 360;
        this.setPanelCollapsed(compact);
        this.ensureValidSelection();
      } else {
        this.setDragging(false);
        this.hideDynamicGuides();
      }
      this.syncEditorVisuals();
      if (notify && this.onEditToggle) this.onEditToggle(next);
    }

    setDragging(active) {
      document.body.dataset.editorDragging = active ? 'true' : 'false';
    }

    setPanelCollapsed(collapsed) {
      this.panelCollapsed = Boolean(collapsed);
      if (!this.editorBar) return;
      this.editorBar.dataset.collapsed = String(this.panelCollapsed);
      if (this.editorBody) this.editorBody.hidden = this.panelCollapsed;
      const btn = this.editorBar.querySelector('[data-editor-collapse]');
      if (btn) {
        btn.setAttribute('aria-expanded', String(!this.panelCollapsed));
        btn.textContent = this.panelCollapsed ? 'Инструменты' : 'Свернуть';
      }
      this.clampPanelPosition();
    }

    setActiveTab(tab) {
      if (!['item', 'text', 'widget', 'grid'].includes(tab)) return;
      this.activeTab = tab;
      if (!this.editorBar) return;
      for (const btn of this.editorBar.querySelectorAll('button[data-editor-tab]')) {
        btn.setAttribute('aria-selected', String(btn.dataset.editorTab === tab));
      }
      for (const pane of this.editorBar.querySelectorAll('[data-editor-pane]')) {
        pane.hidden = pane.dataset.editorPane !== tab;
      }
      this.clampPanelPosition();
    }

    setPreviewScale(scale) {
      const s = clamp(Number(scale) || 1, .18, 1);
      this.previewScale = s;
      this.rawPreviewScale = clamp(Number(scale) || 1, .05, 4);
      // Handles, outlines and guides keep one screen size, also when the editor is zoomed past 100%.
      document.body.style.setProperty('--editor-chrome', clamp(1 / this.rawPreviewScale, .25, 6).toFixed(3));
      const uiScale = clamp(1 / s, 1, 3.5);
      document.body.style.setProperty('--editor-ui-scale', uiScale.toFixed(3));
      this.clampPanelPosition();
      if (this.editable) this._markCompact();
    }

    clampPanelPosition() {
      if (!this.editorBar || this.editorBar.hidden) return;
      const vw = window.innerWidth || 0;
      const vh = window.innerHeight || 0;
      if (!vw || !vh) return;
      if (!this.panelPos) {
        this.editorBar.style.left = '8px';
        this.editorBar.style.top = '8px';
        return;
      }
      const uiScale = clamp(1 / (this.previewScale || 1), 1, 3.5);
      const w = (this.editorBar.offsetWidth || 220) * uiScale;
      const h = (this.editorBar.offsetHeight || 34) * uiScale;
      const left = clamp(this.panelPos.left, 4, Math.max(4, vw - w - 4));
      const top = clamp(this.panelPos.top, 4, Math.max(4, vh - h - 4));
      this.panelPos = { left, top };
      this.editorBar.style.left = left + 'px';
      this.editorBar.style.top = top + 'px';
    }

    ensureValidSelection() {
      const cur = this.items[this.selectedId];
      if (cur && !cur.hidden) return;
      const firstVisible = Object.entries(this.items).find(([, node]) => !node.hidden);
      if (firstVisible) this.selectItem(firstVisible[0], { autoTab: false });
    }

    selectItem(id, { multi = false, autoTab = true } = {}) {
      if (!this.items[id]) return;
      if (multi) {
        if (this.selectedIds.has(id) && this.selectedIds.size > 1) {
          this.selectedIds.delete(id);
          if (this.selectedId === id) this.selectedId = [...this.selectedIds][0];
        } else {
          this.selectedIds.add(id);
          this.selectedId = id;
        }
      } else {
        this.selectedIds = new Set([id]);
        this.selectedId = id;
      }
      for (const [key, node] of Object.entries(this.items)) {
        node.classList.toggle('selected-item', this.editable && this.selectedIds.has(key));
      }
      if (autoTab && !multi && this.editable) {
        if (TEXT_ITEMS.has(id)) {
          if (this.activeTab !== 'text') this.setActiveTab('text');
        } else if (this.activeTab === 'text') {
          this.setActiveTab('item');
        }
      }
      this.syncEditorControls();
      this._notifyStudio();
    }

    syncEditorControls() {
      if (!this.editorBar || !this.state) return;
      const id = this.selectedId;
      const isTextItem = TEXT_ITEMS.has(id);
      const selTag = this.editorBar.querySelector('[data-editor-selected]');
      if (selTag) {
        selTag.textContent = this.selectedIds.size > 1
          ? `${itemLabels[id] || id} (+${this.selectedIds.size - 1})`
          : (itemLabels[id] || id);
      }
      const undoBtn = this.editorBar.querySelector('button[data-editor-action="undo"]');
      if (undoBtn) undoBtn.disabled = this.undoStack.length === 0;
      const redoBtn = this.editorBar.querySelector('button[data-editor-action="redo"]');
      if (redoBtn) redoBtn.disabled = this.redoStack.length === 0;
      const lockBtn = this.editorBar.querySelector('button[data-editor-action="toggle-lock"]');
      if (lockBtn) {
        const locked = this.isLocked(id);
        lockBtn.setAttribute('aria-pressed', String(locked));
        lockBtn.textContent = locked ? 'Заблок.' : 'Замок';
      }

      // Update visible element quick-pick chips
      for (const pick of this.editorBar.querySelectorAll('button[data-editor-pick]')) {
        const pid = pick.dataset.editorPick;
        const node = this.items[pid];
        pick.hidden = !node || Boolean(node.hidden);
        pick.setAttribute('aria-pressed', String(this.selectedIds.has(pid)));
      }

      // Show Width/Height controls for text boxes; hide for circular orb
      for (const el of this.editorBar.querySelectorAll('[data-editor-box-field]')) {
        el.hidden = !isTextItem;
      }

      const pos = this.state.placements?.[id] || { x: 0, y: 0 };
      const sc = clamp(Number(this.state.itemScales?.[id] ?? 1), .2, 5.0);
      const box = this.state.itemBoxes?.[id] || { w: 0, h: 0 };
      const setNum = (key, val, blankIfZero = false) => {
        const inp = this.editorBar.querySelector(`input[data-editor-num="${key}"]`);
        if (inp && document.activeElement !== inp) {
          inp.value = blankIfZero && !val ? '' : String(val);
        }
      };
      setNum('x', Number((pos.x || 0).toFixed(1)));
      setNum('y', Number((pos.y || 0).toFixed(1)));
      setNum('w', box.w ? Number(box.w.toFixed(1)) : 0, true);
      setNum('h', box.h ? Number(box.h.toFixed(1)) : 0, true);
      setNum('scale', Math.round(sc * 100));
      setNum('gap', Number((this.state.gap ?? 1.15).toFixed(2)));
      setNum('safe', Number((this.state.safe ?? 4).toFixed(1)));
      const safeWrap = this.editorBar.querySelector('[data-editor-safe-wrap]');
      if (safeWrap) safeWrap.hidden = this.state.mode === 'desktop' || this.state.mode === 'floating';

      // Text inspector numeric fields
      setNum('textScale', Math.round((this.state.textScale ?? 1) * 100));
      setNum('titleScale', Math.round((this.state.titleScale ?? 1) * 100));
      setNum('artistScale', Math.round((this.state.artistScale ?? 1) * 100));
      setNum('lineHeight', Number((this.state.lineHeight ?? 1.24).toFixed(2)));
      setNum('letterSpacing', Number((this.state.letterSpacing ?? -0.025).toFixed(3)));
      setNum('textPadding', Math.round(this.state.textPadding ?? 0));

      // Align & Valign buttons
      const curAlign = this.state.textAlign || 'auto';
      for (const btn of this.editorBar.querySelectorAll('button[data-editor-align]')) {
        btn.setAttribute('aria-pressed', String(btn.dataset.editorAlign === curAlign));
      }
      const curValign = this.state.textValign || 'center';
      for (const btn of this.editorBar.querySelectorAll('button[data-editor-valign]')) {
        btn.setAttribute('aria-pressed', String(btn.dataset.editorValign === curValign));
      }

      // Text selects
      const setSel = (key, val) => {
        const sel = this.editorBar.querySelector(`select[data-editor-text-select="${key}"]`);
        if (sel && document.activeElement !== sel) sel.value = String(val);
      };
      setSel('textWrap', this.state.textWrap || (this.state.marquee ? 'marquee' : 'nowrap'));
      setSel('textMaxLines', Number(this.state.textMaxLines || 0));
      setSel('trackLayout', this.state.trackLayout || 'row');
      setSel('font', this.state.font || 'system');
      setSel('fontWeight', Number(this.state.fontWeight || 700));
      setSel('textTransform', this.state.textTransform || 'none');

      // Text colors & toggles
      for (const inp of this.editorBar.querySelectorAll('input[data-editor-color]')) {
        const key = inp.dataset.editorColor;
        const val = this.state[key];
        if (typeof val === 'string' && /^#[0-9a-fA-F]{6}$/.test(val) && document.activeElement !== inp) {
          inp.value = val;
        }
      }
      for (const btn of this.editorBar.querySelectorAll('button[data-editor-text-toggle]')) {
        const key = btn.dataset.editorTextToggle;
        btn.setAttribute('aria-pressed', String(Boolean(this.state[key])));
      }
    }

    syncEditorVisuals() {
      const o = this.editorOpts;
      document.body.dataset.editorGrid = String(Boolean(o.editorGrid));
      document.body.dataset.editorGuides = String(Boolean(o.editorGuides));
      document.body.dataset.editorSafe = String(Boolean(o.editorSafeGuide));
      document.body.dataset.editorSnap = String(Boolean(o.editorSnap));
      document.body.dataset.editorLabels = String(Boolean(o.editorLabels));
      const step = clamp(Number(o.editorGridSize) || 5, 2, 25);
      style(document.body, {
        'grid-step': step + '%',
        guide: (this.state?.safe ?? 4) + 'vmin',
      });
      if (this.editorBar) {
        const setToggle = (key, val) => {
          const btn = this.editorBar.querySelector(`[data-editor-toggle="${key}"]`);
          if (btn) btn.setAttribute('aria-pressed', String(Boolean(val)));
        };
        setToggle('editorGrid', o.editorGrid);
        setToggle('editorGuides', o.editorGuides);
        setToggle('editorSafeGuide', o.editorSafeGuide);
        setToggle('editorSnap', o.editorSnap);
        setToggle('editorLabels', o.editorLabels);
        const stepSel = this.editorBar.querySelector('[data-editor-step]');
        if (stepSel && [...stepSel.options].some(opt => Number(opt.value) === step)) {
          stepSel.value = String(step);
        }
        this.syncEditorControls();
      }
    }

    installEditorBar() {
      if (!this.editorBar) return;
      this.editorBar.addEventListener('pointerdown', e => e.stopPropagation());

      // Draggable panel header grip so users can move toolbar out of the way in any window size!
      const grip = this.editorBar.querySelector('[data-editor-drag]');
      grip?.addEventListener('pointerdown', e => {
        if (e.button !== 0) return;
        e.preventDefault();
        e.stopPropagation();
        const rect = this.editorBar.getBoundingClientRect();
        const startX = e.clientX, startY = e.clientY;
        const origL = rect.left, origT = rect.top;
        grip.setPointerCapture?.(e.pointerId);
        const move = ev => {
          this.panelPos = { left: origL + (ev.clientX - startX), top: origT + (ev.clientY - startY) };
          this.clampPanelPosition();
        };
        const up = ev => {
          grip.releasePointerCapture?.(ev.pointerId);
          grip.removeEventListener('pointermove', move);
          grip.removeEventListener('pointerup', up);
          grip.removeEventListener('pointercancel', up);
        };
        grip.addEventListener('pointermove', move);
        grip.addEventListener('pointerup', up);
        grip.addEventListener('pointercancel', up);
      });

      this.editorBar.addEventListener('click', e => {
        const collapseBtn = e.target.closest('button[data-editor-collapse]');
        if (collapseBtn) {
          e.stopPropagation();
          this.setPanelCollapsed(!this.panelCollapsed);
          return;
        }
        const tabBtn = e.target.closest('button[data-editor-tab]');
        if (tabBtn) {
          e.stopPropagation();
          this.setActiveTab(tabBtn.dataset.editorTab);
          return;
        }
        const pickBtn = e.target.closest('button[data-editor-pick]');
        if (pickBtn) {
          e.stopPropagation();
          this.selectItem(pickBtn.dataset.editorPick, { multi: e.shiftKey || e.ctrlKey || e.metaKey });
          return;
        }
        const alignItemBtn = e.target.closest('button[data-editor-align-item]');
        if (alignItemBtn) {
          e.stopPropagation();
          this.alignSelection(alignItemBtn.dataset.editorAlignItem);
          return;
        }
        const alignBtn = e.target.closest('button[data-editor-align]');
        if (alignBtn) {
          e.stopPropagation();
          this.output({ textAlign: alignBtn.dataset.editorAlign });
          return;
        }
        const valignBtn = e.target.closest('button[data-editor-valign]');
        if (valignBtn) {
          e.stopPropagation();
          this.output({ textValign: valignBtn.dataset.editorValign });
          return;
        }
        const textToggle = e.target.closest('button[data-editor-text-toggle]');
        if (textToggle && this.state) {
          e.stopPropagation();
          const key = textToggle.dataset.editorTextToggle;
          this.output({ [key]: !this.state[key] });
          return;
        }
        const toggleBtn = e.target.closest('button[data-editor-toggle]');
        if (toggleBtn) {
          e.stopPropagation();
          const key = toggleBtn.dataset.editorToggle;
          const next = !this.editorOpts[key];
          this.editorOpts[key] = next;
          this.syncEditorVisuals();
          this.output({ [key]: next });
          return;
        }
        const actBtn = e.target.closest('button[data-editor-action]');
        if (!actBtn) return;
        e.stopPropagation();
        const act = actBtn.dataset.editorAction;
        if (act === 'undo') {
          this.undo();
        } else if (act === 'redo') {
          this.redo();
        } else if (act === 'toggle-lock') {
          this.toggleLock(this.selectedId);
        } else if (act === 'auto-box') {
          this.resizeBox(this.selectedId, 0, 0);
        } else if (act === 'reset-item') {
          const id = this.selectedId;
          this.output({
            placements: { ...(this.state?.placements || {}), [id]: { x: 0, y: 0 } },
            itemScales: { ...(this.state?.itemScales || {}), [id]: 1 },
            itemBoxes: { ...(this.state?.itemBoxes || {}), [id]: { w: 0, h: 0 } },
          });
        } else if (act === 'reset') {
          if (actBtn.dataset.confirmPending !== '1') {
            actBtn.dataset.confirmPending = '1';
            actBtn.dataset.origText = actBtn.textContent;
            actBtn.textContent = 'Точно сбросить?';
            clearTimeout(actBtn._confirmTimer);
            actBtn._confirmTimer = setTimeout(() => {
              delete actBtn.dataset.confirmPending;
              if (actBtn.dataset.origText) actBtn.textContent = actBtn.dataset.origText;
            }, 3500);
            return;
          }
          clearTimeout(actBtn._confirmTimer);
          delete actBtn.dataset.confirmPending;
          if (actBtn.dataset.origText) actBtn.textContent = actBtn.dataset.origText;
          this.output({
            placements: {
              orb: { x: 0, y: 0 }, track: { x: 0, y: 0 }, brand: { x: 0, y: 0 },
              message: { x: 0, y: 0 }, lyrics: { x: 0, y: 0 },
            },
            itemScales: { orb: 1, track: 1, brand: 1, message: 1, lyrics: 1 },
            itemBoxes: {
              orb: { w: 0, h: 0 }, track: { w: 0, h: 0 }, brand: { w: 0, h: 0 },
              message: { w: 0, h: 0 }, lyrics: { w: 0, h: 0 },
            },
          });
        } else if (act === 'done') {
          this.setEditable(false, true);
        }
      });

      const stepSel = this.editorBar.querySelector('[data-editor-step]');
      stepSel?.addEventListener('change', e => {
        e.stopPropagation();
        const size = clamp(Number(stepSel.value) || 5, 2, 25);
        this.editorOpts.editorGridSize = size;
        this.syncEditorVisuals();
        this.output({ editorGridSize: size });
      });

      for (const sel of this.editorBar.querySelectorAll('select[data-editor-text-select]')) {
        sel.addEventListener('change', e => {
          e.stopPropagation();
          const key = sel.dataset.editorTextSelect;
          if (key === 'fontWeight' || key === 'textMaxLines') {
            this.output({ [key]: Number(sel.value) });
          } else if (key === 'textWrap') {
            this.output({ textWrap: sel.value, marquee: sel.value === 'marquee' });
          } else {
            this.output({ [key]: sel.value });
          }
        });
      }

      for (const inp of this.editorBar.querySelectorAll('input[data-editor-color]')) {
        inp.addEventListener('input', () => {
          const key = inp.dataset.editorColor;
          if (/^#[0-9a-fA-F]{6}$/.test(inp.value)) this.output({ [key]: inp.value });
        });
      }

      for (const input of this.editorBar.querySelectorAll('input[data-editor-num]')) {
        input.addEventListener('change', () => {
          if (!this.state) return;
          const key = input.dataset.editorNum;
          const raw = input.value.trim();
          const num = raw === '' ? 0 : input.valueAsNumber;
          if (!Number.isFinite(num)) { this.syncEditorControls(); return; }
          const id = this.selectedId;
          const pos = this.state.placements?.[id] || { x: 0, y: 0 };
          const box = this.state.itemBoxes?.[id] || { w: 0, h: 0 };
          if (key === 'x') this.moveItem(id, num, pos.y);
          else if (key === 'y') this.moveItem(id, pos.x, num);
          else if (key === 'w') {
            const w = num <= 0 ? 0 : clamp(num, 6, 100);
            const patch = { itemBoxes: { ...(this.state.itemBoxes || {}), [id]: { w: Number(w.toFixed(1)), h: box.h || 0 } } };
            if (w > 0 && (this.state.textWrap || 'nowrap') === 'nowrap') patch.textWrap = 'wrap';
            this.output(patch);
          } else if (key === 'h') {
            const h = num <= 0 ? 0 : clamp(num, 4, 100);
            this.resizeBox(id, box.w || 0, h);
          } else if (key === 'scale') this.scaleItem(id, num / 100);
          else if (key === 'gap') this.output({ gap: clamp(num, 0, 7) });
          else if (key === 'safe') this.output({ safe: clamp(num, 0, 18) });
          else if (key === 'textScale') this.output({ textScale: clamp(num / 100, .4, 4.0) });
          else if (key === 'titleScale') this.output({ titleScale: clamp(num / 100, .4, 4.0) });
          else if (key === 'artistScale') this.output({ artistScale: clamp(num / 100, .4, 4.0) });
          else if (key === 'lineHeight') this.output({ lineHeight: clamp(num, .85, 2.2) });
          else if (key === 'letterSpacing') this.output({ letterSpacing: clamp(num, -.12, .35) });
          else if (key === 'textPadding') this.output({ textPadding: Math.round(clamp(num, 0, 32)) });
        });
      }

      // Vertical drag-to-scrub on number inputs inside editor bar
      this.editorBar.addEventListener('pointerdown', e => {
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
        const onMove = ev => {
          const dy = startY - ev.clientY;
          if (!dragging && Math.abs(dy) < 4) return;
          if (!dragging) {
            dragging = true;
            document.body.style.cursor = 'ns-resize';
            input.blur();
          }
          ev.preventDefault();
          const mult = ev.shiftKey ? 5 : (ev.altKey ? 0.2 : 1);
          const steps = Math.round(dy / 4);
          let next = clamp(startVal + steps * baseStep * mult, min, max);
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
            document.body.style.cursor = '';
            setTimeout(() => { input.blur(); }, 0);
          }
        };
        window.addEventListener('pointermove', onMove, true);
        window.addEventListener('pointerup', onUp, true);
        window.addEventListener('pointercancel', onUp, true);
      });
    }

    hideDynamicGuides() {
      for (const line of [this.snapLineX, this.snapLineY]) {
        if (!line) continue;
        line.hidden = true;
        line.classList.remove('is-center');
        for (const k of ['top', 'bottom', 'left', 'right', 'width', 'height']) line.style[k] = '';
      }
      if (this.coordsBadge) this.coordsBadge.hidden = true;
    }

    showDynamicGuides(snapX, snapY, text) {
      if (this.snapLineX) {
        if (snapX !== null && this.editorOpts.editorGuides) {
          this.snapLineX.hidden = false;
          this.snapLineX.style.left = snapX + '%';
        } else {
          this.snapLineX.hidden = true;
        }
      }
      if (this.snapLineY) {
        if (snapY !== null && this.editorOpts.editorGuides) {
          this.snapLineY.hidden = false;
          this.snapLineY.style.top = snapY + '%';
        } else {
          this.snapLineY.hidden = true;
        }
      }
      if (this.coordsBadge) {
        if (text && this.editorOpts.editorLabels) {
          this.coordsBadge.hidden = false;
          this.coordsBadge.textContent = text;
        } else {
          this.coordsBadge.hidden = true;
        }
      }
    }

    apply(theme, reduced) {
      this.state = theme;
      for (const k of ['editorGrid', 'editorGridSize', 'editorGuides', 'editorSafeGuide', 'editorSnap', 'editorLabels']) {
        if (theme[k] !== undefined) this.editorOpts[k] = theme[k];
      }
      const anchor = theme.anchor === 'free' && !['now', 'minimal', 'orb', 'ncs'].includes(theme.mode) && !theme.freeDragged
        ? suggested[theme.mode] : theme.anchor;
      const [x, y] = anchorCoords[anchor] || [theme.x, theme.y];
      const textWrap = theme.textWrap || (theme.marquee ? 'marquee' : 'nowrap');
      const maxLines = Math.max(0, Math.min(6, Math.round(Number(theme.textMaxLines) || 0)));
      const valignCss = VALIGN_MAP[theme.textValign] || 'center';

      this.root.dataset.mode = theme.mode;
      this.root.dataset.motion = reduced ? 'reduced' : 'full';
      this.root.dataset.animation = theme.textAnimation;
      this.root.dataset.gradient = String(Boolean(theme.gradientText));
      this.root.dataset.marquee = String(textWrap === 'marquee' || Boolean(theme.marquee));
      this.root.dataset.details = String(!theme.hideDetails);
      this.root.dataset.textWrap = textWrap;
      this.root.dataset.maxLines = String(maxLines > 0);
      this.root.dataset.trackLayout = theme.trackLayout || 'row';
      if (theme.textAlign && theme.textAlign !== 'auto') {
        this.root.dataset.textAlign = theme.textAlign;
      } else {
        delete this.root.dataset.textAlign;
      }

      style(this.root, {
        x: x + '%', y: y + '%', safe: (theme.safe ?? 4) + 'vmin', gap: (theme.gap ?? 1.15) + 'vmin',
        scale: theme.size ?? 1, alpha: theme.opacity ?? 1,
        text: readable(theme.text || '#f9f7ff', theme.adaptiveContrast),
        accent: readable(theme.accent || '#beb3ee', theme.adaptiveContrast),
        font: fonts[theme.font] || fonts.system,
        'type-size': theme.textScale ?? 1,
        'title-scale': theme.titleScale ?? 1,
        'artist-scale': theme.artistScale ?? 1,
        'line-height': theme.lineHeight ?? 1.24,
        'font-weight': theme.fontWeight ?? 700,
        'text-transform': theme.textTransform || 'none',
        'text-pad': (theme.textPadding || 0) + 'px',
        'text-valign': valignCss,
        'text-valign-items': valignCss,
        'max-lines': maxLines,
        tracking: (theme.letterSpacing ?? -0.025) + 'em',
        shadow: theme.textShadow ? '0 .10em .31em #060712, 0 .06em .11em #060712' : 'none',
        'local-outline': theme.adaptiveContrast ? '#090b16' : 'transparent',
      });
      this.items.orb.hidden = !theme.showOrb || theme.mode === 'text';
      this.items.brand.hidden = !theme.showLogo;
      this.items.brand.textContent = theme.branding || '';
      this.items.message.hidden = !['brb', 'starting'].includes(theme.mode);
      this.items.message.toggleAttribute?.('data-no-translate', Boolean(theme.message));
      this.items.message.textContent = theme.message || (theme.mode === 'starting' ? 'Скоро начнём' : 'Скоро вернусь');
      this.items.lyrics.hidden = theme.mode !== 'lyrics' || !theme.showLyrics;
      for (const [name, node] of Object.entries(this.items)) {
        const position = theme.placements?.[name] || { x: 0, y: 0 };
        const sc = clamp(Number(theme.itemScales?.[name] ?? 1), .2, 5.0);
        const box = theme.itemBoxes?.[name] || { w: 0, h: 0 };
        const w = TEXT_ITEMS.has(name) && Number(box.w) >= 6 ? clamp(Number(box.w), 6, 100) : 0;
        const h = TEXT_ITEMS.has(name) && Number(box.h) >= 4 ? clamp(Number(box.h), 4, 100) : 0;
        style(node, { dx: position.x + 'vw', dy: position.y + 'vh', 'item-scale': sc });
        node.classList.toggle('locked-item', Array.isArray(theme.lockedItems) && theme.lockedItems.includes(name));
        node.classList.toggle('selected-item', this.editable && this.selectedIds.has(name));
        if (w > 0) {
          node.dataset.hasW = 'true';
          node.style.setProperty('--item-w', w + 'vw');
        } else {
          node.dataset.hasW = 'false';
          node.style.removeProperty?.('--item-w');
        }
        if (h > 0) {
          node.dataset.hasH = 'true';
          node.style.setProperty('--item-h', h + 'vh');
        } else {
          node.dataset.hasH = 'false';
          node.style.removeProperty?.('--item-h');
        }
      }
      if (this.editable) {
        this.ensureValidSelection();
        this._ensurePlaceholder();
        if (typeof requestAnimationFrame === 'function') requestAnimationFrame(() => this._markCompact());
      }
      this.syncEditorVisuals();
      this._notifyStudio();
    }

    output(patch, { recordUndo = true } = {}) {
      if (recordUndo && this.state && (
        Object.hasOwn(patch, 'placements') || Object.hasOwn(patch, 'itemScales') ||
        Object.hasOwn(patch, 'itemBoxes') || Object.hasOwn(patch, 'lockedItems') ||
        Object.hasOwn(patch, 'x') || Object.hasOwn(patch, 'y')
      )) {
        this._pushUndo();
      }
      if (this.state) this.apply({ ...this.state, ...patch }, this.root.dataset.motion === 'reduced');
      if (this.onPatch) {
        this.onPatch(patch);
      } else if (parent !== window) {
        parent.postMessage({ type: 'hearshape-layout', patch }, location.origin);
      }
    }

    _snapValue(val, isWhole, gridOnly = false) {
      if (!this.editorOpts.editorSnap) return { value: val, guide: null };
      const step = clamp(Number(this.editorOpts.editorGridSize) || 5, 2, 25);
      const landmarks = gridOnly ? [] : (isWhole ? [0, 33.33, 50, 66.67, 100] : [0, -25, 25, -50, 50]);
      for (const mark of landmarks) {
        if (Math.abs(val - mark) < (isWhole ? 2.2 : 1.5)) {
          return { value: mark, guide: isWhole ? mark : clamp(50 + mark, 0, 100) };
        }
      }
      if (this.editorOpts.editorGrid) {
        const snapped = Math.round(val / step) * step;
        if (Math.abs(val - snapped) < Math.min(1.8, step * .42)) {
          return { value: snapped, guide: isWhole ? snapped : null };
        }
      }
      return { value: val, guide: null };
    }

    _installResizeHandle(id, node, dir) {
      const handle = document.createElement('span');
      handle.className = 'item-resize-handle handle-' + dir;
      handle.dataset.handle = dir;
      const isCorner = dir.length === 2;
      const tips = {
        se: id === 'orb' ? 'Потяните, чтобы изменить размер сферы' : 'Угол: ширина и высота (Shift — масштаб)',
        sw: id === 'orb' ? 'Потяните, чтобы изменить размер сферы' : 'Угол: ширина и высота (Shift — масштаб)',
        ne: id === 'orb' ? 'Потяните, чтобы изменить размер сферы' : 'Угол: ширина и высота (Shift — масштаб)',
        nw: id === 'orb' ? 'Потяните, чтобы изменить размер сферы' : 'Угол: ширина и высота (Shift — масштаб)',
        e: id === 'orb' ? 'Размер сферы' : 'Потяните за край — ширина блока',
        w: id === 'orb' ? 'Размер сферы' : 'Потяните за край — ширина блока',
        s: id === 'orb' ? 'Размер сферы' : 'Потяните за край — высота блока',
        n: id === 'orb' ? 'Размер сферы' : 'Потяните за край — высота блока',
      };
      handle.title = tips[dir] || 'Изменить размер';
      node.append(handle);

      handle.addEventListener('pointerdown', event => {
        if (!this.editable || !this.state || event.button !== 0 || this.isLocked(id)) return;
        event.stopPropagation();
        event.preventDefault();
        this.selectItem(id);
        this.setDragging(true);
        try { handle.setPointerCapture?.(event.pointerId); } catch {}

        const vw = Math.max(1, window.innerWidth || 1000);
        const vh = Math.max(1, window.innerHeight || 600);
        const rect = node.getBoundingClientRect();
        const startX = event.clientX, startY = event.clientY;
        const startScale = clamp(Number(this.state.itemScales?.[id] ?? 1), .2, 5.0);
        const curBox = this.state.itemBoxes?.[id] || { w: 0, h: 0 };
        const startW = curBox.w >= 6 ? curBox.w : clamp((rect.width / vw) * 100, 8, 96);
        const startH = curBox.h >= 4 ? curBox.h : clamp((rect.height / vh) * 100, 6, 96);
        const step = Math.max(1, Number(this.editorOpts.editorGridSize) || 5);
        const isOrb = id === 'orb';
        const hasE = dir.includes('e'), hasW = dir.includes('w');
        const hasS = dir.includes('s'), hasN = dir.includes('n');

        const compute = ev => {
          const dxPx = ev.clientX - startX;
          const dyPx = ev.clientY - startY;
          if (isOrb || (isCorner && ev.shiftKey)) {
            const basePx = Math.max(50, Math.min(rect.width, rect.height));
            const signedDx = hasW ? -dxPx : (hasE ? dxPx : 0);
            const signedDy = hasN ? -dyPx : (hasS ? dyPx : 0);
            const denom = (hasE || hasW) && (hasN || hasS) ? basePx * 1.45 : basePx * 0.9;
            let nextScale = clamp(startScale * (1 + (signedDx + signedDy) / denom), .2, 5.0);
            if (this.editorOpts.editorSnap) {
              const snapped = Math.round(nextScale * 20) / 20;
              if (Math.abs(nextScale - snapped) < .018) nextScale = snapped;
            }
            nextScale = Number(nextScale.toFixed(2));
            style(node, { 'item-scale': nextScale });
            this.showDynamicGuides(null, null, `${itemLabels[id] || id} · Масштаб: ${Math.round(nextScale * 100)}%`);
            return { mode: 'scale', scale: nextScale };
          }

          let nextW = curBox.w || 0;
          let nextH = curBox.h || 0;
          if (hasE || hasW) {
            const sign = hasW ? -1 : 1;
            let rawW = clamp(startW + (sign * dxPx / vw) * 100, 6, 100);
            if (this.editorOpts.editorSnap && !ev.altKey) {
              const snapped = Math.round(rawW / step) * step;
              if (Math.abs(rawW - snapped) < 1.5) rawW = snapped;
            }
            nextW = Number(rawW.toFixed(1));
            node.dataset.hasW = 'true';
            node.style.setProperty('--item-w', nextW + 'vw');
          }
          if (hasS || hasN) {
            const sign = hasN ? -1 : 1;
            let rawH = clamp(startH + (sign * dyPx / vh) * 100, 4, 100);
            if (this.editorOpts.editorSnap && !ev.altKey) {
              const snapped = Math.round(rawH / step) * step;
              if (Math.abs(rawH - snapped) < 1.5) rawH = snapped;
            }
            nextH = Number(rawH.toFixed(1));
            node.dataset.hasH = 'true';
            node.style.setProperty('--item-h', nextH + 'vh');
          }
          const wLbl = nextW ? `${nextW}% (${Math.round(vw * nextW / 100)}px)` : 'авто';
          const hLbl = nextH ? `${nextH}% (${Math.round(vh * nextH / 100)}px)` : 'авто';
          this.showDynamicGuides(null, null, `${itemLabels[id] || id} · Ш: ${wLbl} · В: ${hLbl}`);
          return { mode: 'box', w: nextW, h: nextH };
        };

        const cleanup = ev => {
          try { handle.releasePointerCapture?.(ev.pointerId); } catch {}
          handle.removeEventListener('pointermove', compute);
          handle.removeEventListener('pointerup', finish);
          handle.removeEventListener('pointercancel', cancel);
          this.setDragging(false);
          this.hideDynamicGuides();
        };
        const cancel = ev => { cleanup(ev); this.apply(this.state, this.root.dataset.motion === 'reduced'); };
        const finish = ev => {
          const res = compute(ev);
          cleanup(ev);
          if (res.mode === 'scale') {
            this.scaleItem(id, res.scale);
          } else {
            const patch = { itemBoxes: { ...(this.state?.itemBoxes || {}), [id]: { w: res.w, h: res.h } } };
            if (res.w > 0 && (this.state?.textWrap || 'nowrap') === 'nowrap') patch.textWrap = 'wrap';
            this.output(patch);
          }
        };
        handle.addEventListener('pointermove', compute);
        handle.addEventListener('pointerup', finish);
        handle.addEventListener('pointercancel', cancel);
      });
    }

    installHandlers() {
      if (this.handlersInstalled) return;
      this.handlersInstalled = true;
      for (const [id, node] of Object.entries(this.items)) {
        for (const dir of ['se', 'sw', 'ne', 'nw', 'e', 'w', 's', 'n']) {
          this._installResizeHandle(id, node, dir);
        }

        // Alt + Mouse Wheel zooms selected element smoothly
        node.addEventListener('wheel', event => {
          if (!this.editable || !this.state || !event.altKey) return;
          event.preventDefault();
          this.selectItem(id);
          const cur = clamp(Number(this.state.itemScales?.[id] ?? 1), .2, 5.0);
          const delta = event.deltaY < 0 ? .08 : -.08;
          this.scaleItem(id, Number(clamp(cur + delta, .2, 5.0).toFixed(2)));
        }, { passive: false });

        node.addEventListener('pointerdown', event => {
          if (!this.editable || !this.state || event.button !== 0) return;
          if (event.target.closest?.('.item-resize-handle')) return;
          event.preventDefault();
          event.stopPropagation();
          if (event.shiftKey || event.ctrlKey || event.metaKey) {
            this.selectItem(id, { multi: true });
            return;
          }
          if (!this.selectedIds.has(id)) this.selectItem(id);
          if (this.isLocked(id)) return;
          this.setDragging(true);
          node.focus?.();
          try { node.setPointerCapture?.(event.pointerId); } catch {}
          const startX = event.clientX, startY = event.clientY;
          const whole = event.altKey && event.shiftKey && this.state.mode !== 'desktop' && this.state.mode !== 'floating';
          const dragIds = whole ? [] : [...this.selectedIds].filter(sid => this.items[sid] && !this.items[sid].hidden && !this.isLocked(sid));
          const origins = Object.fromEntries(dragIds.map(sid => [sid, { ...(this.state.placements?.[sid] || { x: 0, y: 0 }) }]));
          const origin = whole ? { x: this.state.x, y: this.state.y } : (origins[id] || { x: 0, y: 0 });
          const vwPx = Math.max(1, window.innerWidth || 1000);
          const vhPx = Math.max(1, window.innerHeight || 600);
          const startBox = whole ? null : this._unionRect(dragIds.map(sid => this._itemRect(sid)));
          const targets = whole ? null : this._snapTargets(dragIds);
          const tol = this._snapTolerance();
          const compute = e => {
            let dxPx = e.clientX - startX;
            let dyPx = e.clientY - startY;
            let hitX = null, hitY = null;
            const smart = !whole && this.editorOpts.editorSnap && !e.altKey;
            if (smart) {
              hitX = this._snapAxis(startBox.l + dxPx, startBox.r + dxPx, targets.xs, tol);
              hitY = this._snapAxis(startBox.t + dyPx, startBox.b + dyPx, targets.ys, tol);
              if (hitX) dxPx += hitX.d;
              if (hitY) dyPx += hitY.d;
            }
            const boundedX = clamp(origin.x + dxPx / vwPx * 100, whole ? 0 : -100, 100);
            const boundedY = clamp(origin.y + dyPx / vhPx * 100, whole ? 0 : -100, 100);
            // Without a smart guide on an axis, the grid still catches the element.
            const gridOnly = (val) => (this.editorOpts.editorGrid ? this._snapValue(val, false, true) : { value: val, guide: null });
            const sx = e.altKey ? { value: boundedX, guide: null } : (whole ? this._snapValue(boundedX, true) : (hitX ? { value: boundedX, guide: null } : gridOnly(boundedX)));
            const sy = e.altKey ? { value: boundedY, guide: null } : (whole ? this._snapValue(boundedY, true) : (hitY ? { value: boundedY, guide: null } : gridOnly(boundedY)));
            const appliedDx = sx.value - origin.x;
            const appliedDy = sy.value - origin.y;
            if (whole) {
              style(this.root, { x: sx.value + '%', y: sy.value + '%' });
            } else {
              for (const sid of dragIds) {
                const ox = clamp(origins[sid].x + appliedDx, -100, 100);
                const oy = clamp(origins[sid].y + appliedDy, -100, 100);
                style(this.items[sid], { dx: ox + 'vw', dy: oy + 'vh' });
              }
            }
            const lbl = whole ? 'Вся композиция' : (dragIds.length > 1 ? `${dragIds.length} элемента` : (itemLabels[id] || id));
            const text = `${lbl} · X: ${sx.value.toFixed(1)}% · Y: ${sy.value.toFixed(1)}%`;
            if (whole) {
              this.showDynamicGuides(sx.guide, sy.guide, text);
            } else {
              this.showDynamicGuides(null, null, text);
              const moved = {
                l: startBox.l + appliedDx / 100 * vwPx, r: startBox.r + appliedDx / 100 * vwPx,
                t: startBox.t + appliedDy / 100 * vhPx, b: startBox.b + appliedDy / 100 * vhPx,
              };
              this._showSmartGuides(moved, hitX, hitY);
            }
            return { x: sx.value, y: sy.value, appliedDx, appliedDy, whole, dragIds, origins };
          };
          const cleanup = e => {
            try { node.releasePointerCapture?.(e.pointerId); } catch {}
            node.removeEventListener('pointermove', compute);
            node.removeEventListener('pointerup', finish);
            node.removeEventListener('pointercancel', cancel);
            this.setDragging(false);
            this.hideDynamicGuides();
          };
          const cancel = e => { cleanup(e); this.apply(this.state, this.root.dataset.motion === 'reduced'); };
          const finish = e => {
            const res = compute(e);
            cleanup(e);
            if (res.whole) {
              this.output({ anchor: 'free', freeDragged: true, x: Number(res.x.toFixed(2)), y: Number(res.y.toFixed(2)) });
            } else if (res.dragIds.length > 1) {
              const nextPlacements = { ...(this.state?.placements || {}) };
              for (const sid of res.dragIds) {
                nextPlacements[sid] = {
                  x: Number(clamp(res.origins[sid].x + res.appliedDx, -100, 100).toFixed(2)),
                  y: Number(clamp(res.origins[sid].y + res.appliedDy, -100, 100).toFixed(2)),
                };
              }
              this.output({ placements: nextPlacements });
            } else {
              this.moveItem(id, Number(res.x.toFixed(2)), Number(res.y.toFixed(2)));
            }
          };
          node.addEventListener('pointermove', compute);
          node.addEventListener('pointerup', finish);
          node.addEventListener('pointercancel', cancel);
        });

        node.addEventListener('keydown', event => {
          if (!this.editable || !this.state || this.isLocked(id)) return;
          if (event.key === '+' || event.key === '=') {
            event.preventDefault();
            const cur = clamp(Number(this.state.itemScales?.[id] ?? 1), .2, 5.0);
            this.scaleItem(id, Number(clamp(cur + .05, .2, 5.0).toFixed(2)));
            return;
          }
          if (event.key === '-' || event.key === '_') {
            event.preventDefault();
            const cur = clamp(Number(this.state.itemScales?.[id] ?? 1), .2, 5.0);
            this.scaleItem(id, Number(clamp(cur - .05, .2, 5.0).toFixed(2)));
            return;
          }
          const step = event.shiftKey ? Math.max(1, Number(this.editorOpts.editorGridSize) || 5) : 1;
          const delta = { ArrowUp: [0, -step], ArrowDown: [0, step], ArrowLeft: [-step, 0], ArrowRight: [step, 0] }[event.key];
          if (!delta) return;
          event.preventDefault();
          const current = this.state.placements?.[id] || { x: 0, y: 0 };
          this.moveItem(id, current.x + delta[0], current.y + delta[1]);
        });
      }
    }

    moveItem(id, x, y) {
      if (this.isLocked(id)) return;
      this.output({
        placements: {
          ...(this.state?.placements || {}),
          [id]: { x: clamp(x, -100, 100), y: clamp(y, -100, 100) },
        },
      });
    }

    scaleItem(id, scale) {
      if (this.isLocked(id)) return;
      this.output({
        itemScales: {
          ...(this.state?.itemScales || {}),
          [id]: clamp(Number(scale) || 1, .2, 5.0),
        },
      });
    }

    resizeBox(id, w, h) {
      if (this.isLocked(id)) return;
      const cw = Number(w) >= 6 ? Number(clamp(Number(w), 6, 100).toFixed(1)) : 0;
      const ch = Number(h) >= 4 ? Number(clamp(Number(h), 4, 100).toFixed(1)) : 0;
      this.output({
        itemBoxes: {
          ...(this.state?.itemBoxes || {}),
          [id]: { w: cw, h: ch },
        },
      });
    }
  }

  window.HearShapeOverlayLayout = OverlayLayout;
  window.HearShapeLayoutModes = modes;
  window.HearShapeObsModes = obsOnlyModes;
  window.HearShapeObsQuickModes = obsQuickModes;
  window.HearShapeLayoutAnchors = anchors;
})();
