"""Single authoritative server-side visualizer state per audio source.

Computes active style, blend, palette progression phase, fast beat/drop color accent,
and dominant lead effect once on the server so Main Sphere, OBS Overlay, Preview, and
Desktop Widget stay synchronized from their very first frame and across reconnects.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
import threading
import time


# Mirror style anchors, families, and phraseHue weights from static/visual-presets.js
STYLE_SPECS: tuple[tuple[str, tuple[float, ...], str, float], ...] = (
    ("liquid",      (.31, .65, .29, .23, .26, .30), "optical", 0.42),
    ("iridescence", (.34, .78, .57, .23, .36, .40), "optical", 1.65),
    ("plasma",      (.82, .31, .65, .65, .62, .73), "energy",  0.58),
    ("nebula",      (.34, .87, .37, .22, .61, .30), "cosmic",  1.62),
    ("aurora",      (.31, .87, .54, .29, .38, .60), "optical", 1.85),
    ("hyperwave",   (.75, .28, .70, .82, .36, .68), "energy",  1.05),
    ("stardust",    (.39, .77, .68, .31, .63, .34), "cosmic",  1.38),
    ("prism",       (.47, .48, .70, .35, .48, .34), "solid",   0.85),
    ("metal",       (.67, .31, .42, .52, .36, .49), "solid",   0.72),
    ("fractal",     (.54, .47, .58, .50, .83, .59), "energy",  1.00),
    ("singularity", (.80, .66, .43, .47, .47, .83), "cosmic",  1.38),
    ("sakura",      (.36, .58, .54, .34, .34, .55), "organic", 1.48),
    ("ocean",       (.36, .68, .32, .44, .39, .42), "organic", 1.20),
    ("pulse",       (.68, .30, .48, .78, .39, .50), "energy",  0.95),
    ("particles",   (.54, .47, .66, .50, .66, .48), "cosmic",  1.38),
    ("obsidian",    (.83, .27, .32, .59, .64, .67), "solid",   0.70),
    ("mosaic",      (.72, .21, .55, .72, .72, .53), "solid",   0.85),
    ("vortex",      (.78, .54, .62, .69, .75, .77), "energy",  1.00),
    ("bio",         (.47, .78, .47, .41, .77, .50), "organic", 1.28),
)
STYLE_BY_ID = {sid: (char, fam, ph) for sid, char, fam, ph in STYLE_SPECS}
FAMILY_PAIRS = {"cosmic:energy", "cosmic:optical", "energy:solid", "optical:organic", "organic:solid"}
GENRE_FAMILIES = {
    "electronic": "energy", "dance": "energy", "edm": "energy", "techno": "energy", "house": "energy",
    "trance": "energy", "dubstep": "energy", "dnb": "energy", "drum": "energy", "synthwave": "energy",
    "retrowave": "energy", "cyber": "energy", "phonk": "energy", "hiphop": "energy", "rap": "energy",
    "trap": "energy", "drill": "energy",
    "metal": "solid", "rock": "solid", "punk": "solid", "grunge": "solid", "industrial": "solid",
    "jazz": "optical", "classical": "optical", "pop": "optical", "kpop": "optical", "jpop": "optical",
    "dream": "optical", "shoegaze": "optical", "lofi": "optical", "chill": "optical",
    "ambient": "cosmic", "soundtrack": "cosmic", "score": "cosmic", "orchestral": "cosmic",
    "anime": "cosmic", "newage": "cosmic", "space": "cosmic",
    "folk": "organic", "acoustic": "organic", "soul": "organic", "rnb": "organic", "blues": "organic",
    "funk": "organic", "indie": "organic", "singer": "organic",
}

MOOD_KEYS = (
    "energy", "air", "brightness", "rhythm", "texture", "lift", "impact", "release",
    "warmth", "pitch", "vocal", "grit", "water", "tintAccent", "reprise", "harmony",
)

# Model confidence gate: below this threshold, do NOT fire specialized instrument animations.
INSTRUMENT_CONFIDENCE_GATE = 0.25


def _clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return hi if x > hi else lo if x < lo else x


def _ease(cur: float, target: float, dt: float, seconds: float) -> float:
    if seconds <= 1e-6:
        return target
    alpha = -math.expm1(-dt / seconds)
    return cur + (target - cur) * alpha


def _normalize_genre(raw: str) -> str:
    g = (raw or "").lower()
    for a, b in (("hip-hop", "hiphop"), ("hip hop", "hiphop"), ("lo-fi", "lofi"), ("lo fi", "lofi"),
                 ("k-pop", "kpop"), ("k pop", "kpop"), ("j-pop", "jpop"), ("j pop", "jpop"),
                 ("r&b", "rnb"), ("new age", "newage")):
        g = g.replace(a, b)
    return g


@dataclass
class _SourceState:
    source_key: str
    style: str = "liquid"
    secondary: str = ""
    mix_amount: float = 0.0
    mood: dict[str, float] = field(default_factory=lambda: dict.fromkeys(MOOD_KEYS, 0.0))
    activity: float = 0.0
    active_at: float = -1e9
    last_tick: float = -1e9
    next_decision: float = -1e9
    candidate: str | None = None
    candidate_since: float = 0.0
    rank: list[tuple[str, float]] = field(default_factory=list)
    recent: list[str] = field(default_factory=list)
    last_switch: float = -1e9
    track_key: str = ""
    genre: str = ""
    track_started: float = 0.0
    # Slow continuous phrase color state
    phase_accum: float = 0.0
    hue: float = 0.0
    # Fast beat/drop color accent channel
    palette_step: int = 0
    palette_shift_at: float = -1e9
    fast_accent_hue: float = 0.0
    fast_accent_strength: float = 0.0
    fast_accent_at: float = -1e9
    fast_accent_kind: str = ""
    last_accent_at: float = -1e9
    drop_strength: float = 0.0
    last_drop_at: float = -1e9
    prev_rms: float = 0.0
    prev_build: float = 0.0
    prev_peak: float = 0.0
    prev_reprise: float = 0.0
    was_silent: bool = True
    # Single dominant lead effect for dense mixes
    lead_effect: str = "idle"
    lead_strength: float = 0.0
    seq: int = 1


class VisualStateEngine:
    """Authoritative server-side visual state machine keyed by audio source."""

    def __init__(self, visual_config: dict | None = None):
        self._lock = threading.RLock()
        self._config: dict = dict(visual_config or {})
        self._sources: dict[str, _SourceState] = {}

    def _get_or_create(self, source_key: str, now: float) -> _SourceState:
        key = str(source_key or "default")
        st = self._sources.get(key)
        if st is None:
            initial = self._config.get("style", "auto")
            st = _SourceState(
                source_key=key,
                style=initial if initial in STYLE_BY_ID else "liquid",
                last_tick=now,
                track_started=now,
            )
            self._apply_manual_override(st)
            self._sources[key] = st
        return st

    def _apply_manual_override(self, st: _SourceState) -> None:
        style_opt = self._config.get("style", "auto")
        mix_opt = self._config.get("mixStyle", "auto")
        mix_amt = float(self._config.get("mix", 0.33) or 0.0)
        if style_opt in STYLE_BY_ID:
            if st.style != style_opt:
                st.style = style_opt
                st.seq += 1
            if mix_opt in STYLE_BY_ID and mix_opt != style_opt:
                st.secondary = mix_opt
                st.mix_amount = _clamp(mix_amt, 0.0, 0.75)
            else:
                st.secondary = ""
                st.mix_amount = 0.0

    def set_config(self, visual_config: dict, now: float | None = None) -> None:
        ts = time.monotonic() if now is None else float(now)
        with self._lock:
            self._config = dict(visual_config or {})
            for st in self._sources.values():
                st.next_decision = -1e9
                self._apply_manual_override(st)
                st.seq += 1

    def set_track(self, source_key: str, track: dict | None, now: float | None = None) -> dict:
        ts = time.monotonic() if now is None else float(now)
        with self._lock:
            st = self._get_or_create(source_key, ts)
            key = f"{track.get('title', '')}\x1f{track.get('artist', '')}" if isinstance(track, dict) and track.get("title") else ""
            if key != st.track_key:
                st.track_key = key
                st.genre = _normalize_genre(str(track.get("genre", ""))) if isinstance(track, dict) else ""
                st.track_started = ts
                st.recent.clear()
                st.next_decision = -1e9
                st.seq += 1
            return self._serialize(st, ts)

    def _rank_styles(self, st: _SourceState, now: float) -> list[tuple[str, float]]:
        m = st.mood
        frame = [m["energy"], m["air"], m["brightness"], m["rhythm"], m["texture"], max(m["lift"], m["impact"] * 0.84)]
        vj = str(self._config.get("vj", "mood"))
        favorites = self._config.get("favorites") or []
        preferred = set(favorites) if (vj == "favorites" and favorites) else None
        genre_key = next((k for k in GENRE_FAMILIES if k in st.genre), None)
        age = max(0.0, now - st.track_started)

        if vj == "energy":
            frame[0] = _clamp(frame[0] * 1.38)
            frame[5] = _clamp(frame[5] * 1.36)
        elif vj == "beat":
            frame[3] = _clamp(frame[3] * 1.38 + 0.14)
        elif vj == "cinematic":
            frame[1] = _clamp(frame[1] + 0.26)
            frame[3] *= 0.62
        elif vj == "journey":
            act = (age % 210.0) / 210.0
            arc = math.sin(act * math.pi)
            frame[5] = _clamp(frame[5] * 1.15 + arc * 0.28)
            frame[1] = _clamp(frame[1] + (1.0 - arc) * 0.22)
            frame[4] = _clamp(frame[4] + math.sin(act * math.tau) * 0.15)

        session_drift = max(0.0, now - st.last_switch)
        scored: list[tuple[str, float]] = []
        for sid, char, fam, _ in STYLE_SPECS:
            if preferred is not None and sid not in preferred:
                continue
            dist = 0.0
            for idx, pt in enumerate(char):
                pref = 3.4 if (idx == 0 and vj == "energy") else 2.2 if (idx == 3 and vj == "beat") else 1.4 if idx == 0 else 1.0
                diff = pt - frame[idx]
                dist += diff * diff * pref
            genre_bias = (0.36 if vj == "genre" else 0.055) if (genre_key and GENRE_FAMILIES[genre_key] == fam) else 0.0
            rec_idx = st.recent.index(sid) if sid in st.recent else -1
            repeated = (
                (0.22 - rec_idx * 0.04) if (vj == "shuffle" and rec_idx >= 0 and session_drift > 12.0)
                else 0.09 if (rec_idx == 0 and session_drift > 42.0 and vj not in ("favorites", "manual"))
                else 0.0
            )
            cue = (m["vocal"] if sid == "sakura" else m["water"] if sid == "ocean" else m["grit"] if sid == "plasma" else 0.0) * 0.18
            scored.append((sid, dist - genre_bias + repeated - cue))
        scored.sort(key=lambda item: item[1])
        return scored

    def _choose_style(self, st: _SourceState, now: float) -> str:
        if now >= st.next_decision:
            st.rank = self._rank_styles(st, now)
            st.next_decision = now + 0.45
        if not st.rank:
            return st.style
        vj = str(self._config.get("vj", "mood"))
        favorites = self._config.get("favorites") or []
        if now - st.active_at > 5.0:
            return favorites[0] if (vj == "favorites" and favorites and favorites[0] in STYLE_BY_ID) else "liquid"
        best_id, best_score = st.rank[0]
        cur_score = next((s for sid, s in st.rank if sid == st.style), float("inf"))
        if st.activity < 0.48 or best_id == st.style or cur_score < best_score + 0.035:
            st.candidate = None
            return st.style
        if st.candidate != best_id:
            st.candidate = best_id
            st.candidate_since = now
        section_shift = st.mood["impact"] > 0.56 or st.mood["release"] > 0.54 or st.mood["reprise"] > 0.60
        dwell = 5.2 if vj == "cinematic" else (2.2 if section_shift else 3.8) if vj == "journey" else (1.25 if section_shift else 2.5)
        return best_id if (now - st.candidate_since) > dwell else st.style

    def _select_lead_effect(self, frame: dict, scene_cues: dict, drop_active: float) -> tuple[str, float]:
        """Choose ONE primary visual driver so dense mixes stay legible instead of competing."""
        if frame.get("silent"):
            return "idle", 0.0
        glitch = float(frame.get("glitch", 0.0) or 0.0)
        kick = float(frame.get("kick", 0.0) or 0.0)
        snare_band = float(frame.get("snareBand", 0.0) or 0.0)
        hat_band = float(frame.get("hatBand", 0.0) or 0.0)
        bassline = float(frame.get("bassline", 0.0) or 0.0)
        onset = float(frame.get("onset", 0.0) or 0.0)
        build = float(frame.get("build", 0.0) or 0.0)

        # Instrument model confidence gating (weak detections fall back cleanly to raw audio shape)
        guitar_conf = float(scene_cues.get("guitar", 0.0) or 0.0)
        piano_conf = float(scene_cues.get("piano", 0.0) or 0.0)
        synth_conf = float(scene_cues.get("synth", 0.0) or 0.0)
        snare_conf = float(scene_cues.get("snare", 0.0) or 0.0)
        hat_conf = float(scene_cues.get("hat", 0.0) or 0.0)

        if drop_active >= 0.45:
            return "drop", _clamp(drop_active)
        if glitch >= 0.35:
            return "glitch", _clamp(glitch)
        snare_hit = max(snare_band, snare_conf * onset if snare_conf >= INSTRUMENT_CONFIDENCE_GATE else 0.0)
        if kick >= 0.46 and kick >= snare_hit * 0.95:
            return "kick", _clamp(kick)
        if snare_hit >= 0.40:
            return "snare", _clamp(snare_hit)
        if piano_conf >= INSTRUMENT_CONFIDENCE_GATE and onset >= 0.28:
            return "piano", _clamp(piano_conf * (0.65 + 0.35 * onset))
        if guitar_conf >= INSTRUMENT_CONFIDENCE_GATE and (onset >= 0.24 or float(frame.get("flux", 0.0) or 0.0) >= 0.28):
            return "guitar", _clamp(guitar_conf * (0.60 + 0.40 * max(onset, float(frame.get("flux", 0.0) or 0.0))))
        if synth_conf >= INSTRUMENT_CONFIDENCE_GATE and (build >= 0.32 or float(frame.get("ambience", 0.0) or 0.0) >= 0.35):
            return "synth", _clamp(max(synth_conf, build * 0.85))
        if build >= 0.52:
            return "build", _clamp(build)
        if bassline >= 0.38:
            return "bass", _clamp(bassline)
        hat_hit = max(hat_band, hat_conf * float(frame.get("high", 0.0) or 0.0) if hat_conf >= INSTRUMENT_CONFIDENCE_GATE else 0.0)
        if hat_hit >= 0.30:
            return "hat", _clamp(hat_hit)
        return "idle", 0.0

    def observe_audio(self, source_key: str, frame: dict, now: float | None = None) -> dict:
        ts = time.monotonic() if now is None else float(now)
        with self._lock:
            st = self._get_or_create(source_key, ts)
            dt = _clamp(ts - st.last_tick, 0.001, 0.15) if st.last_tick > -1e8 else (1.0 / 30.0)
            st.last_tick = ts

            silent = bool(frame.get("silent", False))
            if not silent:
                st.active_at = ts
            st.activity = _ease(st.activity, 0.0 if silent else 1.0, dt, 0.31 if not silent else 0.65)

            scene_cues = frame.get("scene") if isinstance(frame.get("scene"), dict) else {}
            use_scene = 1.0 if (self._config.get("effects") or {}).get("scene", True) else 0.0
            f = lambda k: float(frame.get(k, 0.0) or 0.0)
            sc = lambda k: float(scene_cues.get(k, 0.0) or 0.0)

            target = {
                "energy": 0.47 * f("rms") + 0.23 * f("bass") + 0.13 * f("sub") + 0.17 * f("peak"),
                "air": 0.51 * f("ambience") + 0.19 * f("width") + use_scene * (0.16 * sc("air") + 0.13 * sc("ambient")),
                "brightness": 0.73 * f("centroid") + 0.27 * f("high"),
                "rhythm": 0.57 * f("rhythm") + 0.26 * f("percussive") + 0.17 * f("tempo"),
                "texture": 0.70 * f("complexity") + 0.20 * f("flux") + 0.10 * f("dynamic"),
                "lift": f("build"),
                "impact": 0.57 * f("peak") + 0.27 * f("dynamic") + 0.16 * f("reprise"),
                "release": f("release"),
                "reprise": f("reprise"),
                "warmth": 0.55 * (1.0 - f("centroid")) + 0.27 * f("low_mids") + 0.18 * f("tonality"),
                "pitch": (f("chroma") - 0.5) * f("tonality"),
                "vocal": sc("vocal") * use_scene,
                "grit": sc("grit") * use_scene,
                "water": sc("water") * use_scene,
                "tintAccent": f("onset") * 0.24 + f("beat") * 0.18 + 0.33 * f("melody"),
                "harmony": f("harmony"),
            }
            for k in MOOD_KEYS:
                st.mood[k] = _ease(st.mood[k], target[k] * st.activity, dt, 0.40 if k == "tintAccent" else 0.92)

            # 1. Authoritative style & blend selection (shared across all windows!)
            style_opt = self._config.get("style", "auto")
            vj = str(self._config.get("vj", "mood"))
            auto_mode = (style_opt not in STYLE_BY_ID) and (vj != "manual")
            prev_style = st.style
            if auto_mode:
                st.style = self._choose_style(st, ts)
            elif style_opt in STYLE_BY_ID:
                st.style = style_opt
            if st.style != prev_style:
                st.last_switch = ts
                st.recent = [st.style] + [s for s in st.recent if s != st.style][:3]
                st.seq += 1

            mix_opt = self._config.get("mixStyle", "auto")
            mix_amt = float(self._config.get("mix", 0.33) or 0.0)
            secondary = mix_opt if mix_opt in STYLE_BY_ID else ""
            amount = _clamp(mix_amt, 0.0, 0.75)
            if not secondary and mix_opt == "auto" and auto_mode and st.rank and st.activity > 0.48:
                fam = STYLE_BY_ID[st.style][1]
                lead_score = next((s for sid, s in st.rank if sid == st.style), st.rank[0][1])
                max_gap = 0.26 if vj == "hybrid" else 0.14
                for cid, cscore in st.rank:
                    if cid == st.style:
                        continue
                    other_fam = STYLE_BY_ID[cid][1]
                    pair = ":".join(sorted((fam, other_fam)))
                    if other_fam == fam or pair in FAMILY_PAIRS:
                        if cscore - lead_score < max_gap:
                            secondary = cid
                            cap = 0.52 if vj == "hybrid" else 0.35
                            mult = 1.32 if vj == "hybrid" else 0.73
                            amount = min(cap, amount * mult) * (1.0 - _clamp((cscore - lead_score) / max_gap))
                        break
            if not secondary or secondary == st.style:
                secondary = ""
                amount = 0.0
            st.secondary = secondary
            st.mix_amount = amount

            # 2. Authoritative slow continuous phrase hue progression
            manual_palette = self._config.get("palette") == "custom"
            color_var = _clamp(float(self._config.get("colorVariation", 1.22) or 1.22), 0.0, 1.65)
            primary_ph = STYLE_BY_ID[st.style][2]
            sec_ph = STYLE_BY_ID[secondary][2] if secondary else primary_ph
            phrase_scale = primary_ph * (1.0 - amount) + sec_ph * amount
            m = st.mood
            drive = (0.12 + 0.20 * m["energy"] + 0.22 * m["impact"] + 0.18 * m["harmony"] + 0.16 * m["tintAccent"]) * phrase_scale
            st.phase_accum += dt * drive * (0.16 if manual_palette else 1.0)
            song_sweep = 0.0 if manual_palette else (st.phase_accum * 0.44 + math.sin(st.phase_accum * 0.55) * 0.48) * color_var
            influence = (0.32 if manual_palette else 1.0) * color_var
            musical_hue = influence * phrase_scale * (
                m["pitch"] * 1.55
                + (m["warmth"] - m["brightness"]) * 1.05
                + m["vocal"] * 0.65
                - m["air"] * 0.45
                + m["lift"] * 0.82
                + m["reprise"] * 0.55
                + m["harmony"] * 0.95
            )
            st.hue = _ease(st.hue, musical_hue + song_sweep, dt, 1.0 if manual_palette else 0.72)

            # 3. Fast Beat/Drop Color Accent Channel (reserve sharp hue shifts for drops & spaced strong downbeats)
            raw_accent_str = self._config.get("colorAccentStrength", 0.85)
            accent_strength_cfg = _clamp(0.85 if raw_accent_str is None else float(raw_accent_str), 0.0, 1.5)
            raw_accent_int = self._config.get("colorAccentInterval", 0.85)
            accent_interval_cfg = _clamp(0.85 if raw_accent_int is None else float(raw_accent_int), 0.25, 4.0)
            rms = f("rms")
            build = f("build")
            peak = f("peak")
            reprise = f("reprise")
            beat = f("beat")
            kick = f("kick")
            onset = f("onset")
            downbeat = f("downbeat")
            beat_phase = f("beatPhase")
            if silent:
                st.was_silent = True
            elif st.was_silent:
                st.was_silent = False
                st.prev_rms = rms
                st.prev_peak = peak
                st.prev_build = build
                st.prev_reprise = reprise
            rms_jump = rms - st.prev_rms
            peak_jump = peak - st.prev_peak
            build_release = st.prev_build >= 0.45 and (build <= st.prev_build - 0.08 or peak_jump >= 0.16)

            is_drop = (
                not silent
                and (ts - st.last_drop_at) >= 2.6
                and (
                    (peak >= 0.70 and ((st.prev_rms >= 0.08 and rms_jump >= 0.16) or build_release) and max(kick, beat, onset) >= 0.50)
                    or (reprise >= 0.68 and st.prev_reprise < 0.52 and rms >= 0.55)
                )
            )
            if is_drop:
                st.last_drop_at = ts
                st.palette_step = (st.palette_step + 1) % 6
                st.palette_shift_at = ts
                st.drop_strength = 1.0
                # Distinct golden-angle hue leap on drop/phrase shift
                st.fast_accent_hue = ((st.palette_step * 1.18) % math.tau)
                st.fast_accent_strength = _clamp(accent_strength_cfg, 0.0, 1.0)
                st.fast_accent_at = ts
                st.fast_accent_kind = "drop"
                st.last_accent_at = ts
                st.seq += 1
            else:
                st.drop_strength = _ease(st.drop_strength, 0.0, dt, 0.65)
                strong_downbeat = (
                    not silent
                    and accent_strength_cfg > 0.02
                    and (ts - st.last_accent_at) >= accent_interval_cfg
                    and (
                        downbeat >= 0.50
                        or (beat >= 0.54 and (beat_phase <= 0.18 or beat_phase >= 0.84))
                        or (onset >= 0.76 and max(kick, f("snareBand")) >= 0.48)
                    )
                )
                if strong_downbeat:
                    st.last_accent_at = ts
                    st.fast_accent_at = ts
                    st.fast_accent_kind = "beat"
                    # Crisp complementary/triadic hue offset driven by chroma + beat cadence
                    st.fast_accent_hue = (st.fast_accent_hue + 0.92 + f("chroma") * 0.65) % math.tau
                    base_str = _clamp(max(downbeat, beat, kick, onset * 0.85), 0.45, 1.0)
                    st.fast_accent_strength = _clamp(base_str * accent_strength_cfg, 0.0, 1.0)
                    st.seq += 1
                else:
                    st.fast_accent_strength = _ease(st.fast_accent_strength, 0.0, dt, 0.18)

            st.prev_rms = _ease(st.prev_rms, rms, dt, 0.22)
            st.prev_peak = _ease(st.prev_peak, peak, dt, 0.28)
            st.prev_build = max(build, _ease(st.prev_build, build, dt, 0.85))
            st.prev_reprise = reprise

            # 4. Dominant lead effect priority
            st.lead_effect, st.lead_strength = self._select_lead_effect(frame, scene_cues, st.drop_strength)

            return self._serialize(st, ts, int(self._config.get("randomSeed", 42137) or 42137))

    def snapshot(self, source_key: str = "default", now: float | None = None) -> dict:
        ts = time.monotonic() if now is None else float(now)
        with self._lock:
            st = self._get_or_create(source_key, ts)
            return self._serialize(st, ts, int(self._config.get("randomSeed", 42137) or 42137))

    @staticmethod
    def _serialize(st: _SourceState, now: float, random_seed: int = 42137) -> dict:
        return {
            "source": st.source_key,
            "seq": st.seq,
            "serverTime": round(now, 4),
            "randomSeed": int(random_seed),
            "activeStyle": st.style,
            "secondaryStyle": st.secondary,
            "mixAmount": round(st.mix_amount, 4),
            "phaseAccum": round(st.phase_accum, 4),
            "hue": round(st.hue, 4),
            "paletteStep": st.palette_step,
            "paletteShiftAt": round(st.palette_shift_at, 4),
            "fastAccentHue": round(st.fast_accent_hue, 4),
            "fastAccentStrength": round(st.fast_accent_strength, 4),
            "fastAccentAt": round(st.fast_accent_at, 4),
            "fastAccentKind": st.fast_accent_kind,
            "lastAccentAt": round(st.last_accent_at, 4),
            "dropStrength": round(st.drop_strength, 4),
            "leadEffect": st.lead_effect,
            "leadStrength": round(st.lead_strength, 4),
            "activity": round(st.activity, 4),
        }
