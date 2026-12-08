"""Real-time Audio Scene Graph with temporal EMA/hysteresis stabilization, per-sound diagnostics, and self-learning memory."""

from collections import deque
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import threading
import time

from audio_classifier import ClassificationFrame
from audio_ontology import SOUND_GROUPS, map_shazam_ambient_to_group
from effect_detector import EffectProfile
from logging_setup import get_logger

log = get_logger("scene_graph")


@dataclass
class _TrackedSound:
    group_id: str
    label: str
    label_en: str
    category: str
    icon: str
    ema_strength: float = 0.0
    ema_loudness: float = 0.25
    peak_confidence: float = 0.0
    active: bool = False
    first_seen: float = 0.0
    last_seen: float = 0.0
    last_active: float = 0.0
    activations: int = 0
    continuous_hits: int = 0
    recent_presence: deque[int] = field(default_factory=lambda: deque(maxlen=16))
    source_tags: set[str] = field(default_factory=set)
    raw_labels: list[str] = field(default_factory=list)
    detail_titles: list[str] = field(default_factory=list)


class SoundMemory:
    """Persists lightweight user corrections: independent list hiding & visual muting (session/always) + aliases."""

    def __init__(self, path: Path | None = None):
        self._path = path
        self._lock = threading.RLock()
        self.hidden_always: set[str] = set()
        self.hidden_session: set[str] = set()
        self.visual_muted_always: set[str] = set()
        self.visual_muted_session: set[str] = set()
        self.aliases: dict[str, str] = {}
        self.correction_history: list[dict] = []
        self._load()

    @property
    def muted_groups(self) -> set[str]:
        """Backwards-compatible union of groups suppressed in list or visual cues."""
        with self._lock:
            return self.hidden_always | self.hidden_session | self.visual_muted_always | self.visual_muted_session

    def _load(self) -> None:
        if self._path is None or not self._path.exists():
            return
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                legacy = {str(x) for x in data.get("muted_groups") or [] if str(x) in SOUND_GROUPS}
                if "hidden_always" in data or "visual_muted_always" in data:
                    self.hidden_always = {str(x) for x in data.get("hidden_always") or [] if str(x) in SOUND_GROUPS}
                    self.visual_muted_always = {str(x) for x in data.get("visual_muted_always") or [] if str(x) in SOUND_GROUPS}
                else:
                    self.hidden_always = set(legacy)
                    self.visual_muted_always = set(legacy)
                self.aliases = {
                    str(k): str(v)[:80]
                    for k, v in (data.get("aliases") or {}).items()
                    if str(k) in SOUND_GROUPS and str(v).strip()
                }
        except (OSError, ValueError, TypeError):
            pass

    def _save(self) -> None:
        if self._path is None:
            return
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".json.tmp")
            payload = {
                "muted_groups": sorted(self.hidden_always & self.visual_muted_always),
                "hidden_always": sorted(self.hidden_always),
                "visual_muted_always": sorted(self.visual_muted_always),
                "aliases": self.aliases,
            }
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self._path)
        except OSError as err:
            log.debug("Could not persist sound memory: %s", err)

    def mute_group(
        self,
        group_id: str,
        muted: bool = True,
        *,
        scope: str = "both",
        duration: str = "always",
    ) -> bool:
        """Suppress or restore a sound group for 'list', 'visual', or 'both', for 'session' or 'always'."""
        if group_id not in SOUND_GROUPS:
            return False
        eff_scope = scope if scope in ("list", "visual", "both") else "both"
        eff_dur = duration if duration in ("session", "always") else "always"
        with self._lock:
            persist = False
            if eff_scope in ("list", "both"):
                if muted:
                    if eff_dur == "always":
                        self.hidden_always.add(group_id)
                        self.hidden_session.discard(group_id)
                        persist = True
                    else:
                        self.hidden_session.add(group_id)
                else:
                    if group_id in self.hidden_always:
                        persist = True
                    self.hidden_always.discard(group_id)
                    self.hidden_session.discard(group_id)
            if eff_scope in ("visual", "both"):
                if muted:
                    if eff_dur == "always":
                        self.visual_muted_always.add(group_id)
                        self.visual_muted_session.discard(group_id)
                        persist = True
                    else:
                        self.visual_muted_session.add(group_id)
                else:
                    if group_id in self.visual_muted_always:
                        persist = True
                    self.visual_muted_always.discard(group_id)
                    self.visual_muted_session.discard(group_id)
            if persist:
                self._save()
        return True

    def restore_group(self, group_id: str, *, scope: str = "both") -> bool:
        return self.mute_group(group_id, False, scope=scope)

    def restore_all(self) -> None:
        with self._lock:
            self.hidden_always.clear()
            self.hidden_session.clear()
            self.visual_muted_always.clear()
            self.visual_muted_session.clear()
            self._save()

    def set_alias(self, group_id: str, custom_label: str) -> bool:
        if group_id not in SOUND_GROUPS:
            return False
        label = (custom_label or "").strip()[:80]
        with self._lock:
            if label:
                self.aliases[group_id] = label
            else:
                self.aliases.pop(group_id, None)
            self._save()
        return True

    def label_for(self, group_id: str, default_label: str) -> str:
        with self._lock:
            return self.aliases.get(group_id, default_label)

    def is_hidden_in_list(self, group_id: str) -> bool:
        with self._lock:
            return group_id in self.hidden_always or group_id in self.hidden_session

    def is_visual_muted(self, group_id: str) -> bool:
        with self._lock:
            return group_id in self.visual_muted_always or group_id in self.visual_muted_session

    def is_muted(self, group_id: str) -> bool:
        with self._lock:
            return self.is_hidden_in_list(group_id) or self.is_visual_muted(group_id)

    def to_dict(self) -> dict:
        with self._lock:
            all_ids = sorted(self.hidden_always | self.hidden_session | self.visual_muted_always | self.visual_muted_session)
            layers = []
            for gid in all_ids:
                grp = SOUND_GROUPS.get(gid)
                list_state = "always" if gid in self.hidden_always else ("session" if gid in self.hidden_session else None)
                vis_state = "always" if gid in self.visual_muted_always else ("session" if gid in self.visual_muted_session else None)
                layers.append({
                    "id": gid,
                    "label": self.aliases.get(gid, grp.label if grp else gid),
                    "list_hidden": list_state,
                    "visual_muted": vis_state,
                })
            return {
                "muted_groups": all_ids,
                "hidden_always": sorted(self.hidden_always),
                "hidden_session": sorted(self.hidden_session),
                "visual_muted_always": sorted(self.visual_muted_always),
                "visual_muted_session": sorted(self.visual_muted_session),
                "layers": layers,
                "aliases": dict(self.aliases),
            }


def _engine_display(tags: set[str], backend: str) -> str:
    if "hybrid" in tags or ("yamnet" in tags and "dsp" in tags):
        return "YAMNet + DSP"
    if "yamnet" in tags:
        return "YAMNet ONNX"
    if "shazam_ambient" in tags and "dsp" in tags:
        return "Shazam + DSP"
    if "shazam_ambient" in tags:
        return "Shazam Ambient"
    if "dsp" in tags:
        return "Acoustic DSP"
    return backend or "Acoustic DSP"


def resolve_visual_style(
    *,
    playback_state: str,
    current_song: dict | None,
    effects: EffectProfile | None,
    accompanying_ids: set[str],
    has_speech: bool,
) -> dict:
    """Resolve an automatic genre/mood visual preset for the WebGL GLSL Sphere & NCS visualizer."""
    if playback_state == "waiting":
        return {"id": "idle", "label": "Спокойный режим", "genre": ""}

    raw_genre = str((current_song or {}).get("genre") or "").strip()
    gl = raw_genre.lower()
    speed = effects.speed_ratio if effects else 1.0
    reverb = effects.reverb_score if effects else 0.0
    is_bass = bool(effects and effects.is_bass_boosted)
    is_lofi = bool(effects and effects.is_lofi)

    # Strong audio-modification / environmental styles take natural visual lead when clearly present
    if speed >= 1.16:
        return {"id": "nightcore_edm", "label": "Nightcore / Sped-Up", "genre": raw_genre}
    if "rain" in accompanying_ids and (speed < 0.96 or is_lofi or "vinyl" in accompanying_ids):
        return {"id": "rain_lofi", "label": "Rain · Lo-fi", "genre": raw_genre}
    if current_song is None and has_speech and not accompanying_ids:
        return {"id": "voice_live", "label": "Voice / Speech", "genre": raw_genre}

    # Real track genre mapping (from Shazam / iTunes)
    if any(k in gl for k in ("electronic", "dance", "edm", "house", "trance", "techno", "dubstep", "drum")):
        return {"id": "electronic_ncs", "label": raw_genre or "Electronic / NCS", "genre": raw_genre}
    if any(k in gl for k in ("synth", "wave", "retrowave", "cyber", "phonk")):
        return {"id": "synthwave", "label": raw_genre or "Synthwave", "genre": raw_genre}
    if any(k in gl for k in ("hip-hop", "hip hop", "rap", "trap", "drill")):
        return {"id": "hiphop_bass", "label": raw_genre or "Hip-Hop / Bass", "genre": raw_genre}
    if any(k in gl for k in ("soundtrack", "anime", "classical", "score", "orchestral", "piano")):
        return {"id": "soundtrack", "label": raw_genre or "Soundtrack / OST", "genre": raw_genre}
    if any(k in gl for k in ("rock", "metal", "punk", "grunge")):
        return {"id": "rock_alt", "label": raw_genre or "Rock / Alternative", "genre": raw_genre}
    if any(k in gl for k in ("jazz", "soul", "r&b", "blues", "funk")):
        return {"id": "jazz_soul", "label": raw_genre or "R&B / Soul", "genre": raw_genre}
    if any(k in gl for k in ("ambient", "new age", "chill", "lo-fi", "lofi")):
        return {"id": "rain_lofi" if "rain" in accompanying_ids else "dream_pop", "label": raw_genre or "Ambient", "genre": raw_genre}
    if any(k in gl for k in ("indie", "alternative", "singer", "folk", "acoustic")):
        if reverb >= 0.72 or speed < 0.96:
            return {"id": "dream_pop", "label": "Dream Pop · Atmospheric", "genre": raw_genre}
        return {"id": "indie_warm", "label": raw_genre or "Indie / Warm", "genre": raw_genre}
    if any(k in gl for k in ("pop", "k-pop", "j-pop")):
        return {"id": "dream_pop" if (reverb >= 0.72 or speed < 0.96) else "electronic_ncs", "label": raw_genre or "Pop", "genre": raw_genre}

    # Acoustic fallback when genre isn't available yet
    if speed < 0.96 or reverb >= 0.72:
        return {"id": "dream_pop", "label": "Dream Pop · Atmospheric", "genre": raw_genre}
    if is_bass:
        return {"id": "hiphop_bass", "label": "Bass / Heavy", "genre": raw_genre}
    if "rain" in accompanying_ids or is_lofi:
        return {"id": "rain_lofi", "label": "Rain · Lo-fi", "genre": raw_genre}
    if playback_state == "identifying":
        return {"id": "electronic_ncs", "label": "Анализ сцены", "genre": raw_genre}
    return {"id": "indie_warm", "label": raw_genre or "Live Music", "genre": raw_genre}


class AudioSceneGraph:
    """Fuses music ID, neural/DSP sound events, audio effects, and Windows sources into one stable Live Audio Scene."""

    def __init__(self, memory: SoundMemory | None = None):
        self._lock = threading.RLock()
        self.memory = memory if memory is not None else SoundMemory(None)
        self._tracked: dict[str, _TrackedSound] = {}
        self._last_effects: EffectProfile | None = None
        self._instrument_evidence: dict[str, float] = {}
        self._scene_sample_at = -1e9
        self._last_frame_meta: dict = {
            "backend": "Acoustic DSP",
            "classify_ms": 0.0,
            "rms": 0.0,
            "spectrum_bars": [0.0] * 16,
        }
        self._sensitivity: float = 0.65       # 0.20 .. 0.95 (higher = more sensitive)
        self._dedupe_events: bool = True
        self._group_sounds: bool = True
        self._cooldown_sec: float = 6.5

    def configure(
        self,
        *,
        sensitivity: float | None = None,
        dedupe_events: bool | None = None,
        group_sounds: bool | None = None,
    ) -> dict:
        with self._lock:
            if sensitivity is not None:
                self._sensitivity = min(0.95, max(0.20, float(sensitivity)))
            if dedupe_events is not None:
                self._dedupe_events = bool(dedupe_events)
            if group_sounds is not None:
                self._group_sounds = bool(group_sounds)
            return self.settings()

    def settings(self) -> dict:
        with self._lock:
            return {
                "sensitivity": round(self._sensitivity, 2),
                "dedupe_events": self._dedupe_events,
                "group_sounds": self._group_sounds,
            }

    def _thresholds(self) -> tuple[float, float]:
        enter = max(0.28, min(0.76, 0.78 - 0.50 * self._sensitivity))
        exit_th = max(0.15, enter * 0.56)
        return enter, exit_th

    def reset_on_silence(self) -> None:
        with self._lock:
            self._tracked.clear()
            self._instrument_evidence.clear()
            self._scene_sample_at = -1e9
            self._last_effects = None
            self._last_frame_meta["rms"] = 0.0
            self._last_frame_meta["spectrum_bars"] = [0.0] * 16

    def has_active_speech(self) -> bool:
        """True when speech/whisper/laughter is currently tracked as active (used by full Privacy Mode)."""
        with self._lock:
            for gid in ("speech", "whisper", "laughter"):
                tr = self._tracked.get(gid)
                if tr is not None and (tr.active or tr.ema_strength >= 0.35):
                    return True
            return False

    def speech_without_music(self) -> bool:
        """True when a voice is tracked and no music or singing is: nothing to search lyrics for."""
        with self._lock:
            def active(*groups):
                return any((tr := self._tracked.get(gid)) is not None and tr.active for gid in groups)

            return active("speech", "whisper") and not active("music", "singing")

    def visual_cues(self, now: float | None = None, *, extended=False) -> dict:
        """Return bounded visual cues from the existing classifier state."""
        stamp = time.monotonic() if now is None else now
        with self._lock:
            def strength(*groups):
                levels = (
                    self._tracked[group].ema_strength for group in groups
                    if group in self._tracked and self._tracked[group].active
                    and not self.memory.is_visual_muted(group)
                    and stamp - self._tracked[group].last_seen < 6
                )
                return round(max(0.0, min(1.0, max(levels, default=0.0))), 2)

            fresh = stamp - self._scene_sample_at < 6.0
            effects = self._last_effects if fresh else None
            cues = {
                "vocal": strength("singing"), "air": strength("wind", "rain"),
                "water": strength("water", "rain"), "grit": strength("fire", "thunder"),
            }
            if extended:
                cues.update(
                    rain=strength("rain"), ambient=strength("ambient"),
                    reverb=round(effects.reverb_score, 3) if effects else 0.0,
                    distortion=min(1.0, effects.clip_ratio * 18 + .47 * effects.is_distorted) if effects else 0.0,
                    **(self._instrument_evidence if fresh else {}),
                )
            return cues

    def observe_audio(
        self,
        frame: ClassificationFrame,
        effects: EffectProfile | None = None,
        *,
        now: float | None = None,
    ) -> None:
        """Ingest a fresh classification + effect frame and apply EMA + hysteresis stabilization."""
        ts = time.monotonic() if now is None else now
        with self._lock:
            self._instrument_evidence = {
                key: round(max(value, self._instrument_evidence.get(key, 0.0) * .50), 3)
                for key, value in getattr(frame, "instruments", {}).items()
            }
            self._scene_sample_at = ts
            self._last_frame_meta = {
                "backend": frame.backend,
                "classify_ms": frame.elapsed_ms,
                "rms": frame.rms,
                "spectrum_bars": list(frame.spectrum_bars),
            }
            if effects is not None:
                self._last_effects = effects

            enter_th, exit_th = self._thresholds()
            seen_ids: set[str] = set()

            for det in frame.detections:
                gid = det.group_id
                if self.memory.is_muted(gid):
                    continue
                seen_ids.add(gid)
                tr = self._tracked.get(gid)
                loud = float(getattr(det, "band_loudness", 0.0) or min(0.85, det.confidence * 0.55))
                if tr is None:
                    tr = _TrackedSound(
                        group_id=gid,
                        label=det.label,
                        label_en=det.label_en,
                        category=det.category,
                        icon=det.icon,
                        ema_strength=det.confidence,
                        ema_loudness=loud,
                        peak_confidence=det.confidence,
                        first_seen=ts,
                        last_seen=ts,
                    )
                    self._tracked[gid] = tr
                else:
                    alpha = 0.48 if det.confidence >= tr.ema_strength else 0.30
                    tr.ema_strength = alpha * det.confidence + (1.0 - alpha) * tr.ema_strength
                    tr.ema_loudness = 0.35 * loud + 0.65 * tr.ema_loudness
                    tr.peak_confidence = max(tr.peak_confidence * 0.94, det.confidence)
                    tr.last_seen = ts
                tr.recent_presence.append(1)
                tr.source_tags.add(det.source)
                for rl in det.raw_labels:
                    if rl and rl not in tr.raw_labels and len(tr.raw_labels) < 5:
                        tr.raw_labels.append(rl)

                if not tr.active and tr.ema_strength >= enter_th:
                    tr.active = True
                    tr.activations += 1
                    tr.continuous_hits = 1
                    tr.last_active = ts
                elif tr.active:
                    if tr.ema_strength >= exit_th:
                        tr.continuous_hits += 1
                        tr.last_active = ts

            # Decay unseen tracked events smoothly & apply hysteresis cooldown
            stale: list[str] = []
            for gid, tr in self._tracked.items():
                if gid in seen_ids:
                    continue
                tr.recent_presence.append(0)
                tr.ema_strength *= 0.62
                tr.ema_loudness *= 0.78
                tr.continuous_hits = 0
                if tr.active and (ts - tr.last_active >= self._cooldown_sec or tr.ema_strength < exit_th * 0.55):
                    tr.active = False
                if not tr.active and ts - tr.last_seen > 24.0:
                    stale.append(gid)
            for gid in stale:
                self._tracked.pop(gid, None)

    def observe_shazam_ambient(self, layer: dict, *, now: float | None = None) -> str:
        """Fold a Shazam ambient/rain match (e.g. 'Summer Rain') into its unified semantic SoundGroup."""
        ts = time.monotonic() if now is None else now
        title = str(layer.get("title") or "").strip()
        artist = str(layer.get("artist") or "").strip()
        group = map_shazam_ambient_to_group(title, artist)
        if self.memory.is_muted(group.id):
            return group.id
        with self._lock:
            tr = self._tracked.get(group.id)
            if tr is None:
                tr = _TrackedSound(
                    group_id=group.id,
                    label=group.label,
                    label_en=group.label_en,
                    category=group.category,
                    icon=group.icon,
                    ema_strength=0.72,
                    ema_loudness=0.32,
                    peak_confidence=0.80,
                    active=True,
                    first_seen=ts,
                    last_seen=ts,
                    last_active=ts,
                    activations=1,
                    continuous_hits=2,
                )
                self._tracked[group.id] = tr
            else:
                tr.ema_strength = max(tr.ema_strength, 0.72)
                tr.peak_confidence = max(tr.peak_confidence, 0.80)
                tr.active = True
                tr.last_seen = ts
                tr.last_active = ts
                tr.continuous_hits += 1
            tr.recent_presence.append(1)
            tr.source_tags.add("shazam_ambient")
            if title and title not in tr.detail_titles and len(tr.detail_titles) < 4:
                tr.detail_titles.append(title)
        return group.id

    def _character_and_subtitle(self, tr: _TrackedSound, now: float) -> tuple[str, str]:
        age = max(0.0, now - tr.first_seen)
        group = SOUND_GROUPS.get(tr.group_id)
        if tr.group_id == "ambient":
            character = "Непрерывный" if (age >= 4.0 or tr.continuous_hits >= 2) else "Фоновый"
            return character, "Фоновый звуковой слой"
        if tr.group_id in ("vinyl", "thunder", "keyboard"):
            if age >= 12.0 and tr.continuous_hits >= 5 and tr.group_id == "vinyl":
                return "Непрерывный", "Постоянный эффект"
            return "Периодический", "Периодический эффект"
        if tr.group_id in ("notification", "sfx", "laughter"):
            return "Кратковременный", "Кратковременное событие"
        if age >= 7.5 or tr.continuous_hits >= 3:
            return "Непрерывный", "Постоянный фон"
        if tr.activations >= 2:
            return "Периодический", "Периодический эффект"
        return "Непрерывный", (group.default_subtitle if group else "Сопутствующий звук")

    def snapshot(
        self,
        *,
        current_song: dict | None,
        playback_state: str,
        origin_sources: dict | None,
        privacy_mode: bool = False,
        now: float | None = None,
    ) -> dict:
        """Build the complete hierarchical Live Audio Scene payload with per-sound diagnostics."""
        ts = time.monotonic() if now is None else now
        sources = origin_sources or {}
        primary_origin = sources.get("primary")
        independent_origins = list(sources.get("independent") or [])

        with self._lock:
            effects = self._last_effects
            meta = dict(self._last_frame_meta)
            active_sounds = [tr for tr in self._tracked.values() if tr.active and not self.memory.is_hidden_in_list(tr.group_id)]
            group_sounds = self._group_sounds

        # 1. Dominant sound source with 3-way categorization:
        #    track_characteristics vs external_modifications vs accompanying layers
        dominant = None
        eff_origin = (current_song.get("origin") if isinstance(current_song, dict) else None) or primary_origin
        if eff_origin and privacy_mode:
            eff_origin = {
                **eff_origin,
                "domain": "",
                "url": "",
                "window_title": "",
            }

        mod_chips = list(effects.chips) if effects is not None else []
        track_chars = list(effects.track_characteristics) if effects is not None else []
        ext_mods = list(effects.external_modifications) if effects is not None else []
        mods_need_ref = bool(effects.modifications_need_reference) if effects is not None else False

        if current_song is not None and current_song.get("kind", "music") == "music":
            dominant = {
                "type": "music",
                "title": current_song.get("title", ""),
                "artist": current_song.get("artist", ""),
                "album": current_song.get("album", ""),
                "genre": current_song.get("genre", ""),
                "cover": current_song.get("cover", ""),
                "source": current_song.get("source", ""),
                "confidence": current_song.get("confidence_score", 0.90),
                "origin": eff_origin,
                "modifications": mod_chips,
                "track_characteristics": track_chars,
                "external_modifications": ext_mods,
                "modifications_need_reference": mods_need_ref,
            }
        elif current_song is not None and current_song.get("kind") == "ambient":
            amb_group = map_shazam_ambient_to_group(current_song.get("title", ""), current_song.get("artist", ""))
            dominant = {
                "type": "ambient",
                "title": self.memory.label_for(amb_group.id, amb_group.label),
                "artist": current_song.get("title", ""),
                "album": current_song.get("artist", ""),
                "cover": current_song.get("cover", ""),
                "source": current_song.get("source", ""),
                "confidence": current_song.get("confidence_score", 0.78),
                "origin": eff_origin,
                "modifications": mod_chips,
                "track_characteristics": track_chars,
                "external_modifications": ext_mods,
                "modifications_need_reference": mods_need_ref,
            }
        elif playback_state == "identifying":
            top_non_music = sorted(
                [tr for tr in active_sounds if tr.group_id != "music"],
                key=lambda x: x.ema_strength,
                reverse=True,
            )
            has_music_det = any(tr.group_id == "music" for tr in active_sounds)
            if not has_music_det and top_non_music and top_non_music[0].group_id == "speech":
                dominant = {
                    "type": "speech",
                    "title": self.memory.label_for("speech", "Человеческая речь"),
                    "artist": (eff_origin.get("app") if eff_origin else "Активный голосовой поток"),
                    "album": "",
                    "cover": "",
                    "source": meta.get("backend", "Acoustic DSP"),
                    "confidence": round(top_non_music[0].ema_strength, 2),
                    "origin": eff_origin,
                    "modifications": [],
                    "track_characteristics": [],
                    "external_modifications": [],
                    "modifications_need_reference": False,
                }

        # Total scene salience denominator (dominant music/audio + active layers)
        dominant_weight = 1.0 if (dominant is not None or any(t.group_id == "music" for t in active_sounds)) else 0.25
        layer_weight_sum = sum(t.ema_loudness for t in active_sounds if t.group_id not in ("music", "singing"))
        total_scene_weight = max(0.5, dominant_weight + layer_weight_sum)
        primary_app_label = (eff_origin.get("app") if isinstance(eff_origin, dict) else "") or "Системный поток"
        backend_label = meta.get("backend", "Acoustic DSP")

        # 2. Independent Sources (with diagnostics!)
        independent: list[dict] = []
        speech_tr = next((tr for tr in active_sounds if tr.group_id in ("speech", "whisper", "laughter")), None)
        has_comm_app = False

        for sess in independent_origins:
            if privacy_mode:
                sess = {**sess, "domain": "", "url": "", "window_title": ""}
            role = sess.get("role", "app")
            app_name = sess.get("app", "App")
            proc = sess.get("process", "")
            hint = sess.get("role_hint", "")
            peak = float(sess.get("peak", 0.0) or 0.0)
            if role == "comm":
                has_comm_app = True
                label = self.memory.label_for("speech", "Человеческая речь")
                icon = "mic"
                conf = max(min(0.95, peak * 1.4 + 0.45), speech_tr.peak_confidence if speech_tr else 0.58)
                strength = max(min(0.95, peak * 1.4 + 0.35), speech_tr.ema_strength if speech_tr else 0.45)
                src_line = f"{app_name} · {hint}" if hint else app_name
                relation = "Независимый голосовой канал"
            elif role == "system":
                label = self.memory.label_for("notification", "Системный звук")
                icon = "bell"
                conf = min(0.95, max(0.55, peak * 1.4 + 0.35))
                strength = min(0.95, max(0.35, peak * 1.4 + 0.25))
                src_line = f"{app_name} · {hint}" if hint else app_name
                relation = "Независимый системный звук"
            else:
                label = app_name
                icon = "app"
                conf = min(0.95, max(0.50, peak * 1.4 + 0.30))
                strength = min(0.95, max(0.30, peak * 1.4 + 0.25))
                src_line = f"{app_name} · {sess.get('domain') or hint or 'Независимый поток'}"
                relation = "Отдельное приложение"

            rel_loud_pct = int(round(min(98, max(8, peak * 120.0 if peak > 0 else strength * 42.0))))
            salience_pct = int(round(min(95, max(10, (rel_loud_pct / 100.0) / total_scene_weight * 85.0))))
            independent.append({
                "id": f"app:{proc or app_name.lower()}",
                "label": label,
                "source": src_line,
                "app": app_name,
                "process": proc,
                "role": role,
                "icon": icon,
                "strength": round(float(strength), 2),
                "confidence": round(float(conf), 2),
                "diagnostics": {
                    "confidence_pct": int(round(conf * 100)),
                    "relative_loudness_pct": rel_loud_pct,
                    "scene_salience_pct": salience_pct,
                    "stability_pct": 90 if role == "comm" else 75,
                    "engine": "WASAPI + " + backend_label,
                    "character": "Непрерывный" if role == "comm" else "Периодический",
                    "origin_source": app_name,
                    "music_relation": relation,
                    "raw_labels": list(speech_tr.raw_labels) if (role == "comm" and speech_tr) else [],
                },
            })

        if speech_tr is not None and not has_comm_app and (dominant is None or dominant.get("type") != "speech"):
            src_desc = f"{primary_app_label} · Голосовой слой" if eff_origin else "Голосовой слой в аудиопотоке"
            stab_pct = int(round((sum(speech_tr.recent_presence) / max(1, len(speech_tr.recent_presence))) * 100))
            loud_pct = int(round(min(96, max(10, speech_tr.ema_loudness * 100))))
            sal_pct = int(round(min(95, max(10, (speech_tr.ema_loudness / total_scene_weight) * 100))))
            independent.append({
                "id": f"audio:{speech_tr.group_id}",
                "label": self.memory.label_for(speech_tr.group_id, speech_tr.label),
                "source": src_desc,
                "app": primary_app_label,
                "process": eff_origin.get("process", "") if eff_origin else "",
                "role": "speech",
                "icon": speech_tr.icon,
                "strength": round(float(speech_tr.ema_strength), 2),
                "confidence": round(float(speech_tr.peak_confidence), 2),
                "diagnostics": {
                    "confidence_pct": int(round(min(99, speech_tr.peak_confidence * 100))),
                    "relative_loudness_pct": loud_pct,
                    "scene_salience_pct": sal_pct,
                    "stability_pct": max(20, stab_pct),
                    "engine": _engine_display(speech_tr.source_tags, backend_label),
                    "character": "Периодический" if speech_tr.activations > 1 else "Непрерывный",
                    "origin_source": primary_app_label,
                    "music_relation": "Поверх аудиопотока" if dominant else "Не установлена",
                    "raw_labels": list(speech_tr.raw_labels),
                },
            })

        # 3. Accompanying Sounds (with full expandable diagnostics matching user's design!)
        accompanying: list[dict] = []
        skip_accompanying = {"music", "singing", "speech", "whisper", "laughter"}
        if isinstance(current_song, dict) and current_song.get("layers"):
            existing_gids = {tr.group_id for tr in active_sounds}
            for lyr in current_song.get("layers") or []:
                grp = map_shazam_ambient_to_group(lyr.get("title", ""), lyr.get("artist", ""))
                if grp.id not in existing_gids and grp.id not in skip_accompanying and not self.memory.is_hidden_in_list(grp.id):
                    accompanying.append({
                        "id": grp.id,
                        "label": self.memory.label_for(grp.id, grp.label),
                        "subtitle": grp.default_subtitle,
                        "icon": grp.icon,
                        "category": grp.category,
                        "visual_muted": self.memory.is_visual_muted(grp.id),
                        "strength": 0.65,
                        "confidence": 0.72,
                        "duration_sec": 0,
                        "details": [lyr.get("title", "")] if lyr.get("title") else [],
                        "diagnostics": {
                            "confidence_pct": 72,
                            "relative_loudness_pct": 26,
                            "scene_salience_pct": 20,
                            "stability_pct": 80,
                            "engine": "Shazam Ambient",
                            "character": "Непрерывный",
                            "origin_source": primary_app_label,
                            "music_relation": "Фоновый слой трека" if dominant else "Не установлена",
                            "raw_labels": [lyr.get("title", "")] if lyr.get("title") else [],
                        },
                        "priority": grp.priority,
                    })
                    existing_gids.add(grp.id)

        for tr in active_sounds:
            if tr.group_id in skip_accompanying:
                continue
            grp = SOUND_GROUPS.get(tr.group_id)
            label = self.memory.label_for(tr.group_id, tr.label)
            character, subtitle = self._character_and_subtitle(tr, ts)
            if not group_sounds and tr.detail_titles:
                subtitle = f"{subtitle} · {tr.detail_titles[0]}"
            stab_pct = int(round((sum(tr.recent_presence) / max(1, len(tr.recent_presence))) * 100))
            conf_pct = int(round(min(99, max(20, tr.peak_confidence * 100))))
            loud_pct = int(round(min(95, max(8, tr.ema_loudness * 100))))
            sal_pct = int(round(min(92, max(8, (tr.ema_loudness / total_scene_weight) * 100))))
            if dominant is not None:
                if tr.group_id == "ambient":
                    music_rel = "Часть атмосферы трека или фоновый слой"
                elif tr.group_id in ("rain", "vinyl", "fire", "water", "thunder", "wind"):
                    music_rel = "Наложенный фоновый слой в том же потоке"
                else:
                    music_rel = "Не установлена"
            else:
                music_rel = "Не установлена"

            accompanying.append({
                "id": tr.group_id,
                "label": label,
                "subtitle": subtitle,
                "icon": tr.icon,
                "category": tr.category,
                "visual_muted": self.memory.is_visual_muted(tr.group_id),
                "strength": round(min(0.98, max(0.18, float(tr.ema_strength))), 2),
                "confidence": round(min(0.99, float(tr.peak_confidence)), 2),
                "duration_sec": int(round(max(0.0, ts - tr.first_seen))),
                "details": list(tr.detail_titles),
                "diagnostics": {
                    "confidence_pct": conf_pct,
                    "relative_loudness_pct": loud_pct,
                    "scene_salience_pct": sal_pct,
                    "stability_pct": max(20, stab_pct),
                    "engine": _engine_display(tr.source_tags, backend_label),
                    "character": character,
                    "origin_source": primary_app_label,
                    "music_relation": music_rel,
                    "raw_labels": list(tr.raw_labels) or list(tr.detail_titles),
                },
                "priority": grp.priority if grp else 50,
            })

        accompanying.sort(key=lambda item: (-item.pop("priority", 50), -item["strength"]))

        # 4. Technical Metrics (shown in Expert detail mode & Orb canvas visualization)
        technical = {
            "backend": backend_label,
            "classify_ms": meta.get("classify_ms", 0.0),
            "rms": meta.get("rms", 0.0),
            "spectrum_bars": meta.get("spectrum_bars", [0.0] * 16),
            "bpm": effects.bpm if effects else None,
            "speed_ratio": effects.speed_ratio if effects else 1.0,
            "pitch_semitones": effects.pitch_semitones if effects else 0.0,
            "reverb_score": effects.reverb_score if effects else 0.0,
            "reverb_level": effects.reverb_level if effects else "dry",
            "bass_boost_db": effects.bass_boost_db if effects else 0.0,
            "rolloff_hz": effects.rolloff_hz if effects else 0.0,
            "stereo_width": effects.stereo_width if effects else 0.0,
            "centroid_hz": effects.centroid_hz if effects else 0.0,
            "clip_ratio": effects.clip_ratio if effects else 0.0,
            "is_8d": effects.is_8d if effects else False,
        }

        acc_ids = {a["id"] for a in accompanying}
        visual_style = resolve_visual_style(
            playback_state=playback_state,
            current_song=current_song,
            effects=effects,
            accompanying_ids=acc_ids,
            has_speech=bool(independent) or (dominant is not None and dominant.get("type") == "speech"),
        )

        return {
            "live": playback_state in ("playing", "identifying"),
            "state": playback_state,
            "dominant": dominant,
            "accompanying": accompanying[:6],
            "independent": independent[:5],
            "technical": technical,
            "visual_style": visual_style,
            "memory": self.memory.to_dict(),
        }
