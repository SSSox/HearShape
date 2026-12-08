(() => {
  'use strict';

  const { clamp, styles } = window.HearShapeVisualPresets;
  const modeLabels = [
    ['genre', 'Auto by Genre'], ['mood', 'Auto by Mood'], ['energy', 'Auto by Energy'],
    ['journey', 'Musical Journey'], ['cinematic', 'Cinematic'], ['beat', 'Beat Sync'],
    ['shuffle', 'Intelligent Shuffle'], ['favorites', 'Favorite Styles'], ['hybrid', 'Hybrid Mode'], ['manual', 'Manual'],
  ];
  const particleLabels = [
    ['auto', 'Auto'], ['off', 'Off'], ['stardust', 'Stardust'], ['fireflies', 'Fireflies'], ['sparks', 'Sparks'],
    ['orbit', 'Orbiting Particles'], ['rain', 'Rain'], ['snow', 'Snow'], ['petals', 'Petals'], ['bokeh', 'Bokeh'],
    ['comets', 'Comets'], ['dust', 'Nebula Dust'], ['burst', 'Energy Burst'], ['trails', 'Musical Trails'],
    ['gravity', 'Gravity Field'], ['magnetic', 'Magnetic Flow'], ['vortex', 'Vortex Particles'], ['morph', 'Particle Morphing'],
  ];
  const families = {
    electronic: 'energy', dance: 'energy', edm: 'energy', techno: 'energy', house: 'energy',
    trance: 'energy', dubstep: 'energy', dnb: 'energy', drum: 'energy', synthwave: 'energy',
    retrowave: 'energy', cyber: 'energy', phonk: 'energy', hiphop: 'energy', rap: 'energy',
    trap: 'energy', drill: 'energy',
    metal: 'solid', rock: 'solid', punk: 'solid', grunge: 'solid', industrial: 'solid',
    jazz: 'optical', classical: 'optical', pop: 'optical', kpop: 'optical', jpop: 'optical',
    dream: 'optical', shoegaze: 'optical', lofi: 'optical', chill: 'optical',
    ambient: 'cosmic', soundtrack: 'cosmic', score: 'cosmic', orchestral: 'cosmic',
    anime: 'cosmic', newage: 'cosmic', space: 'cosmic',
    folk: 'organic', acoustic: 'organic', soul: 'organic', rnb: 'organic', blues: 'organic',
    funk: 'organic', indie: 'organic', singer: 'organic',
  };
  const particleByFamily = { optical: 'bokeh', energy: 'magnetic', organic: 'petals', solid: 'orbit', cosmic: 'dust' };

  class VisualDirector {
    constructor() {
      this.track = '';
      this.genre = '';
      this.started = 0;
      this.lastStyle = null;
      this.lastSwitch = -Infinity;
      this.recent = [];
    }

    setTrack(track, now) {
      const key = track?.title ? [track.title, track.artist].join('\u001f') : '';
      if (key === this.track) return;
      this.track = key;
      this.genre = (track?.genre || '').toLowerCase().replace(/hip[ -]hop/g, 'hiphop').replace(/lo[ -]fi/g, 'lofi').replace(/k[ -]pop/g, 'kpop').replace(/j[ -]pop/g, 'jpop').replace(/r&b/g, 'rnb').replace(/new age/g, 'newage');
      this.started = now;
      this.recent.length = 0;
    }

    rank(options, frame, now) {
      const m = options.vj;
      const genre = Object.keys(families).find(key => this.genre.includes(key));
      const age = Math.max(0, (now - this.started) / 1000);
      const preferred = m === 'favorites' && options.favorites.length ? new Set(options.favorites) : null;
      const adjusted = frame.slice();
      if (m === 'energy') {
        adjusted[0] = clamp(adjusted[0] * 1.38);
        adjusted[5] = clamp(adjusted[5] * 1.36);
      }
      if (m === 'beat') adjusted[3] = clamp(adjusted[3] * 1.38 + .14);
      if (m === 'cinematic') {
        adjusted[1] = clamp(adjusted[1] + .26);
        adjusted[3] *= .62;
      }
      if (m === 'journey') {
        // 4-act musical journey arc across a song (Intro -> Build -> Climax -> Outro)
        const act = (age % 210) / 210;
        const arcEnergy = Math.sin(act * Math.PI);
        adjusted[5] = clamp(adjusted[5] * 1.15 + arcEnergy * .28);
        adjusted[1] = clamp(adjusted[1] + (1 - arcEnergy) * .22);
        adjusted[4] = clamp(adjusted[4] + Math.sin(act * Math.PI * 2) * .15);
      }
      const sessionDrift = Math.max(0, (now - this.lastSwitch) / 1000);
      return styles.filter(style => !preferred || preferred.has(style.id)).map(style => {
        const distance = style.character.reduce((sum, point, i) => {
          const preference = i === 0 && m === 'energy' ? 3.4 : i === 3 && m === 'beat' ? 2.2 : i === 0 ? 1.4 : 1;
          return sum + (point - adjusted[i]) ** 2 * preference;
        }, 0);
        const genreBias = genre && families[genre] === style.family ? (m === 'genre' ? .36 : .055) : 0;
        // Intelligent shuffle & long-session anti-fatigue variety
        const recIdx = this.recent.indexOf(style.id);
        const repeated = m === 'shuffle' && recIdx >= 0 && sessionDrift > 12 ? (.22 - recIdx * .04)
          : (recIdx === 0 && sessionDrift > 42 && m !== 'favorites' && m !== 'manual') ? .09 : 0;
        return { id: style.id, score: distance - genreBias + repeated };
      });
    }

    note(style, now) {
      if (style === this.lastStyle) return;
      this.lastStyle = style;
      this.lastSwitch = now;
      this.recent = [style, ...this.recent.filter(id => id !== style)].slice(0, 4);
    }

    presentation(options, style, mood, audio) {
      const automatic = options.style === 'auto' && options.vj !== 'manual';
      let particle = options.particle;
      if (particle === 'auto') {
        if (automatic) {
          particle = mood.impact > .68 && mood.rhythm > .55 ? 'comets'
            : audio.ambient > .45 ? 'fireflies'
            : particleByFamily[style.family];
        } else {
          particle = 'off';
        }
      }
      if (options.particle === 'auto' && audio.rain > .32) particle = 'rain';
      let ring = options.ring;
      if (automatic && ring === 'disabled' && (options.vj === 'beat' || options.vj === 'energy') && mood.rhythm > .48) ring = 'outline';
      return { particle, ring, pace: options.vj === 'cinematic' ? .64 : options.vj === 'beat' ? 1.18 : 1 };
    }
  }

  window.HearShapeVisualDirector = VisualDirector;
  window.HearShapeDirectorModes = modeLabels;
  window.HearShapeParticleModes = particleLabels;
})();
