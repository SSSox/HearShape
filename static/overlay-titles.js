(() => {
  'use strict';

  class OverlayTitles {
    constructor(slot, line) {
      this.slot = slot;
      this.line = line;
      this.lines = [];
      this.lastLyricIdx = -2;
      this.playback = null;
      this.emptyKey = '';
      this.observer = new ResizeObserver(() => {
        for (const row of this.slot.querySelectorAll('.track-title')) this.marquee(row);
      });
      this.observer.observe(slot);
    }

    marquee(row) {
      const word = row.querySelector('.marquee-copy');
      if (!word) return;
      const spill = Math.max(0, word.scrollWidth - row.clientWidth);
      row.style.setProperty('--travel', -spill - 8 + 'px');
      row.style.setProperty('--travel-time', Math.max(5.5, spill / 18 + 3.2) + 's');
      row.dataset.overflow = String(spill > 7);
    }

    show(track, theme) {
      const text = theme.mode !== 'orb';
      const wantCover = Boolean(theme.showCover || theme.mode === 'album');
      const cover = text && wantCover && theme.mode !== 'text' ? track?.cover || '' : '';
      const demoCover = Boolean(text && wantCover && theme.mode !== 'text' && !cover && track?.demoCover);
      const showMore = theme.mode !== 'text' && !theme.hideDetails;
      const titleVal = text && theme.showTitle ? (track?.title || '') : '';
      const artistVal = text && theme.showArtist ? (track?.artist || '') : '';
      const tokens = [
        ['title', titleVal],
        ['artist', artistVal],
        ['version', showMore && theme.showVersion ? track?.version : ''],
        ['genre', showMore && theme.showGenre ? track?.genre : ''],
        ['effects', showMore && theme.showEffects ? track?.effects?.join(' · ') : ''],
      ];
      // A title being checked again is dimmed and says so, without the card re-appearing.
      const doubt = track?.doubt && (titleVal || artistVal)
        ? window.HearShapeI18n?.t('scene.pill_checking', null, document.documentElement.lang) || 'Проверяем…'
        : '';
      const mark = (copy) => {
        if (doubt) copy.dataset.doubt = doubt;
        else delete copy.dataset.doubt;
      };
      const fullKey = JSON.stringify([tokens, cover, demoCover, theme.textAnimation, theme.marquee, doubt]);
      if (fullKey === this.emptyKey) return;
      this.emptyKey = fullKey;

      // Separate core song identity from live detail tags (effects/genre/version) so mid-song effect changes
      // NEVER destroy/re-animate .track-card or make the song title jump in Widget/OBS!
      const coreKey = JSON.stringify([
        titleVal.trim().toLowerCase(),
        artistVal.trim().toLowerCase(),
        cover,
        demoCover,
        theme.textAnimation,
        theme.marquee,
      ]);
      const activeCard = this.slot.querySelector('.track-card:not(.leaving)');
      if (activeCard && coreKey === this.coreKey && (cover || demoCover || titleVal || artistVal)) {
        const copy = activeCard.querySelector('.track-copy');
        if (copy) {
          mark(copy);
          for (const [kind, value] of tokens.slice(2)) {
            let row = copy.querySelector('.track-' + kind);
            if (value) {
              if (!row) {
                row = document.createElement('span');
                row.className = 'track-' + kind;
                copy.append(row);
              }
              if (row.textContent !== value) row.textContent = value;
            } else if (row) {
              row.remove();
            }
          }
        }
        return;
      }
      this.coreKey = coreKey;
      for (const previous of this.slot.querySelectorAll('.track-card')) {
        if (previous.classList.contains('leaving')) previous.remove();
        else {
          previous.classList.add('leaving');
          setTimeout(() => previous.remove(), 580);
        }
      }
      if (!cover && !demoCover && !tokens.some(([, value]) => value)) return;
      const card = document.createElement('div');
      card.className = 'track-card entering';
      if (cover) {
        const artWrap = document.createElement('div');
        artWrap.className = 'track-art-wrap';
        const image = document.createElement('img');
        image.alt = '';
        image.referrerPolicy = 'no-referrer';
        image.addEventListener('error', () => artWrap.remove(), { once: true });
        image.src = cover;
        artWrap.append(image);
        card.append(artWrap);
      } else if (demoCover) {
        const artWrap = document.createElement('div');
        artWrap.className = 'track-art-wrap';
        const artMock = document.createElement('div');
        artMock.className = 'track-art-demo';
        artMock.textContent = '♪';
        artWrap.append(artMock);
        card.append(artWrap);
      }
      const copy = document.createElement('div');
      copy.className = 'track-copy';
      mark(copy);
      for (const [kind, value] of tokens) {
        if (!value) continue;
        const row = document.createElement('span');
        row.className = 'track-' + kind;
        if (kind === 'title') {
          const title = document.createElement('span');
          title.className = 'marquee-copy';
          if (theme.textAnimation === 'letters') {
            Array.from(value).slice(0, 180).forEach((letter, i) => {
              const character = document.createElement('span');
              character.textContent = letter;
              character.style.setProperty('--letter-order', Math.min(28, i));
              title.append(character);
            });
          } else title.textContent = value;
          row.append(title);
        } else row.textContent = value;
        copy.append(row);
      }
      if (copy.childElementCount) card.append(copy);
      this.slot.append(card);
      requestAnimationFrame(() => requestAnimationFrame(() => {
        card.classList.remove('entering');
        const row = card.querySelector('.track-title');
        if (row) this.marquee(row);
      }));
    }

    updateLyrics(lines, theme) {
      const next = JSON.stringify(lines);
      if (next !== this.lyricKey) {
        this.lyricKey = next;
        this.lastLyricIdx = -2;
        this.playback = null;
      }
      this.lines = lines || [];
      this.offset = theme.lyricsOffset || 0;
      this.tick();
    }

    setClock(clock) {
      this.playback = clock ? { ...clock, received: performance.now() } : null;
    }

    tick() {
      let activeIdx = -1;
      if (this.playback && this.lines.length) {
        const time = this.playback.at + this.offset + (this.playback.playing ? (performance.now() - this.playback.received) / 1000 : 0);
        for (let i = 0; i < this.lines.length; i++) {
          if (this.lines[i][0] > time) break;
          activeIdx = i;
        }
      }
      if (activeIdx === this.lastLyricIdx) return;
      this.lastLyricIdx = activeIdx;
      this.line.replaceChildren();
      this.line.classList.remove('new-lyric');
      if (activeIdx < 0) return;
      const prev = activeIdx > 0 ? this.lines[activeIdx - 1][1] : '';
      const curr = this.lines[activeIdx][1];
      const next = activeIdx + 1 < this.lines.length ? this.lines[activeIdx + 1][1] : '';
      if (prev) {
        const p = document.createElement('span');
        p.className = 'lyric-prev';
        p.textContent = prev;
        this.line.append(p);
      }
      const c = document.createElement('span');
      c.className = 'lyric-current';
      c.textContent = curr;
      this.line.append(c);
      if (next) {
        const n = document.createElement('span');
        n.className = 'lyric-next';
        n.textContent = next;
        this.line.append(n);
      }
      requestAnimationFrame(() => this.line.classList.add('new-lyric'));
    }

    dispose() { this.observer.disconnect(); }
  }

  window.HearShapeOverlayTitles = OverlayTitles;
})();
