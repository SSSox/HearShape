"""Session state, rolling audio buffer, preferences persistence, privacy redaction, and history helpers."""

from __future__ import annotations

from collections import OrderedDict
import hmac
import copy
import json
import os
from pathlib import Path
import secrets
import threading
import time

from capture import current_device_info
from legacy_names import adopt_legacy_env
from local_catalog import supported_upload_formats
from logging_setup import get_log_file_path, get_logger, get_session_id
from recognition import same_song

HOST = "127.0.0.1"
PORT = 8000
LOCAL_HOSTS = (HOST, "localhost")
RING_BUFFER_SECONDS = 32.0

log = get_logger("app")


class RollingAudioBuffer:
    """Thread-safe 30-second continuous PCM ring buffer for Retroactive Recognition ('Scan Last 15s')."""

    def __init__(self, max_seconds: float = RING_BUFFER_SECONDS):
        self._lock = threading.Lock()
        self._max_seconds = max_seconds
        self._buffer = bytearray()
        self._rate = 0
        self._channels = 0
        self._write_seq = 0
        self._written_seconds = 0.0

    def append_pcm(self, raw: bytes, rate: int, channels: int) -> None:
        """Append contiguous captured PCM frames with zero overlap or boundary duplication."""
        if not raw or rate <= 0 or channels <= 0:
            return
        frame_bytes = 2 * channels
        usable = (len(raw) // frame_bytes) * frame_bytes
        if usable <= 0:
            return
        chunk = raw[:usable]
        max_bytes = int(round(self._max_seconds * rate)) * frame_bytes
        with self._lock:
            if rate != self._rate or channels != self._channels:
                self._buffer.clear()
                self._rate = rate
                self._channels = channels
            self._buffer.extend(chunk)
            if len(self._buffer) > max_bytes:
                excess = len(self._buffer) - max_bytes
                excess = ((excess + frame_bytes - 1) // frame_bytes) * frame_bytes
                del self._buffer[:excess]
            self._write_seq += 1
            self._written_seconds += usable / float(frame_bytes * rate)

    def clear(self) -> None:
        """Forget the audio held, for a source that is no longer the one being listened to."""
        with self._lock:
            self._buffer.clear()
            self._write_seq += 1

    def push(self, raw: bytes, rate: int, channels: int, *, step_seconds: float | None = None) -> None:
        if not raw or rate <= 0 or channels <= 0:
            return
        frame_bytes = 2 * channels
        if step_seconds is not None:
            step_bytes = int(round(rate * step_seconds)) * frame_bytes
            slice_raw = raw[-step_bytes:] if len(raw) > step_bytes else raw
        else:
            slice_raw = raw
        self.append_pcm(slice_raw, rate, channels)

    def get_recent(self, seconds: float = 15.0) -> tuple[bytes, int, int] | None:
        secs = max(4.0, min(self._max_seconds, float(seconds)))
        with self._lock:
            if not self._buffer or self._rate <= 0 or self._channels <= 0:
                return None
            rate = self._rate
            channels = self._channels
            frame_bytes = 2 * channels
            want = int(round(secs * rate)) * frame_bytes
            raw = bytes(self._buffer[-want:]) if len(self._buffer) > want else bytes(self._buffer)
        return (raw, rate, channels) if len(raw) >= frame_bytes * rate * 2 else None

    def available_seconds(self) -> float:
        with self._lock:
            if not self._buffer or self._rate <= 0 or self._channels <= 0:
                return 0.0
            return round(len(self._buffer) / float(2 * self._channels * self._rate), 1)

    def written_seconds(self) -> float:
        with self._lock:
            return round(self._written_seconds, 2)

    def revision(self) -> tuple[int, float]:
        with self._lock:
            return self._write_seq, self._written_seconds


UI_SESSION_COOKIE = "hearshape_ui_sid"
UI_TOKEN_HEADER = "x-hearshape-token"


class UISessionRegistry:
    """Bind sensitive local UI routes (waveform snapshot + WAV preview) to an authorized UI document session."""

    def __init__(self, *, max_sessions: int = 16, ttl_seconds: float = 86400.0):
        self._lock = threading.Lock()
        self._max_sessions = max(2, int(max_sessions))
        self._ttl_seconds = max(60.0, float(ttl_seconds))
        self._sessions: OrderedDict[str, tuple[str, float]] = OrderedDict()

    def _prune_locked(self, now: float) -> None:
        expired = [k for k, (_, ts) in self._sessions.items() if now - ts > self._ttl_seconds]
        for k in expired:
            self._sessions.pop(k, None)
        while len(self._sessions) > self._max_sessions:
            self._sessions.popitem(last=False)

    def issue(self, existing_sid: str | None = None) -> tuple[str, str]:
        now = time.monotonic()
        with self._lock:
            self._prune_locked(now)
            if existing_sid and existing_sid in self._sessions:
                tok, _ = self._sessions[existing_sid]
                self._sessions[existing_sid] = (tok, now)
                self._sessions.move_to_end(existing_sid)
                return existing_sid, tok
            sid = secrets.token_hex(16)
            tok = secrets.token_hex(24)
            self._sessions[sid] = (tok, now)
            self._prune_locked(now)
            return sid, tok

    def verify(self, sid: str | None, token: str | None) -> str | None:
        if not sid or not token or not isinstance(sid, str) or not isinstance(token, str):
            return None
        now = time.monotonic()
        with self._lock:
            self._prune_locked(now)
            item = self._sessions.get(sid.strip())
            if item is None:
                return None
            expected_tok, _ = item
            if not hmac.compare_digest(expected_tok, token.strip()):
                return None
            self._sessions[sid.strip()] = (expected_tok, now)
            self._sessions.move_to_end(sid.strip())
            return sid.strip()


def get_ui_session_registry(state) -> UISessionRegistry:
    reg = getattr(state, "ui_sessions", None)
    if not isinstance(reg, UISessionRegistry):
        reg = UISessionRegistry()
        state.ui_sessions = reg
    return reg


def issue_ui_session(state, request=None) -> tuple[str, str]:
    existing_sid = None
    if request is not None and hasattr(request, "cookies"):
        existing_sid = request.cookies.get(UI_SESSION_COOKIE)
    return get_ui_session_registry(state).issue(existing_sid)


def verify_ui_session(state, request) -> str | None:
    """Require both the HttpOnly UI session cookie and matching X-HearShape-Token request header (never URL query)."""
    if not is_local_host(request):
        return None
    cookies = getattr(request, "cookies", None) or {}
    sid = cookies.get(UI_SESSION_COOKIE)
    token = request.headers.get(UI_TOKEN_HEADER)
    return get_ui_session_registry(state).verify(sid, token)


class MelodySnapshotStore:
    """Thread-safe bounded cache of pinned buffer audio snapshots bound to the creating UI session."""

    def __init__(self, *, max_items: int = 8, ttl_seconds: float = 600.0):
        self._lock = threading.Lock()
        self._max_items = max(1, int(max_items))
        self._ttl_seconds = max(10.0, float(ttl_seconds))
        self._items: OrderedDict[str, dict] = OrderedDict()

    def _prune_locked(self, now: float) -> None:
        expired = [k for k, v in self._items.items() if now - float(v.get("created_at", 0.0)) > self._ttl_seconds]
        for k in expired:
            self._items.pop(k, None)
        while len(self._items) > self._max_items:
            self._items.popitem(last=False)

    def create(
        self,
        samples,
        rate: int,
        peaks: list[float],
        duration_sec: float,
        *,
        owner_sid: str = "",
        captured_at: str = "",
        ring_seq: int = 0,
        ring_written_sec: float = 0.0,
    ) -> dict:
        now = time.monotonic()
        snap_id = secrets.token_hex(8)
        entry = {
            "id": snap_id,
            "owner_sid": str(owner_sid or ""),
            "samples": samples,
            "rate": int(rate),
            "peaks": list(peaks),
            "duration_sec": float(duration_sec),
            "captured_at": str(captured_at or time.strftime("%H:%M:%S")),
            "ring_seq": int(ring_seq),
            "ring_written_sec": float(ring_written_sec),
            "created_at": now,
        }
        with self._lock:
            self._prune_locked(now)
            self._items[snap_id] = entry
            self._prune_locked(now)
        return entry

    def get(self, snapshot_id: str | None, *, owner_sid: str | None = None) -> dict | None:
        if not snapshot_id:
            return None
        now = time.monotonic()
        with self._lock:
            self._prune_locked(now)
            item = self._items.get(str(snapshot_id))
            if item is None:
                return None
            if owner_sid is not None and item.get("owner_sid") and item["owner_sid"] != owner_sid:
                return None
            self._items.move_to_end(str(snapshot_id))
            return item

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


def drop_captured_audio(state) -> None:
    """After a switch to another device: a scan asked for now must not analyse sound from the old one."""
    state.latest_window = None
    ring = getattr(state, "ring_buffer", None)
    if ring is not None:
        ring.clear()


def get_melody_snapshot_store(state) -> MelodySnapshotStore:
    store = getattr(state, "melody_snapshots", None)
    if not isinstance(store, MelodySnapshotStore):
        store = MelodySnapshotStore()
        state.melody_snapshots = store
    return store


def is_same_origin(connection) -> bool:
    hosts = connection.headers.getlist("host")
    origins = connection.headers.getlist("origin")
    valid_hosts = {f"{host}:{PORT}" for host in LOCAL_HOSTS}
    return len(hosts) == 1 and hosts[0] in valid_hosts and origins == [f"http://{hosts[0]}"]


def is_local_host(connection) -> bool:
    hosts = connection.headers.getlist("host")
    valid_hosts = {f"{host}:{PORT}" for host in LOCAL_HOSTS}
    return len(hosts) == 1 and hosts[0] in valid_hosts


def is_extension_or_same_origin(connection) -> bool:
    """Allow local same-origin UI or Browser Companion extension (chrome-extension:// / moz-extension://).

    A request with no Origin is refused: browsers and the extension always send one with a POST,
    so only another local program would leave it out.
    """
    if not is_local_host(connection):
        return False
    origins = connection.headers.getlist("origin")
    if len(origins) != 1:
        return False
    origin = origins[0]
    host = connection.headers.getlist("host")[0]
    if origin == f"http://{host}":
        return True
    return is_companion_origin(origin)


# Fixed by the "key" field of browser_extension/manifest.json.
COMPANION_CHROME_ID = "bnbjjihfnofoggoacfidlgplehlabjaj"


COMPANION_SILENCE_SECONDS = 60.0
_firefox_companion = {"origin": "", "seen": float("-inf")}


def is_companion_origin(origin: str) -> bool:
    """Accept only the Browser Companion, not every installed extension.

    Chromium gives it a fixed id. Firefox gives a random one that can change when the add-on
    is loaded again, so one Firefox origin at a time is accepted: another may take over only
    after the current one has been silent for a minute.
    """
    if origin in (f"chrome-extension://{COMPANION_CHROME_ID}", f"extension://{COMPANION_CHROME_ID}"):
        return True
    if not origin.startswith("moz-extension://"):
        return False
    now = time.monotonic()
    if origin != _firefox_companion["origin"] and now - _firefox_companion["seen"] < COMPANION_SILENCE_SECONDS:
        return False
    _firefox_companion.update(origin=origin, seen=now)
    return True


def snapshot_search_state(state) -> str:
    playback = getattr(state, "playback_state", "")
    current = getattr(state, "search_state", "")
    if playback == "identifying":
        return current or "searching"
    return current if playback == "playing" and current == "network" else ""


def title_in_doubt(state) -> bool:
    """The title on screen is being checked again: say so rather than show it as playing."""
    return getattr(state, "current", None) is not None and getattr(getattr(state, "recognizer", None), "title_in_doubt", False) is True


def preliminary_hint(state) -> dict | None:
    """What Windows says is playing, shown until the audio is identified. Never leaves the machine."""
    if getattr(state, "current", None) or getattr(state, "playback_state", "") != "identifying":
        return None
    if getattr(state, "privacy_mode", False):
        return None
    watcher = getattr(state, "visual_media", None)
    info = watcher.current_media() if watcher is not None else None
    if info is not None and getattr(info, "status", "") == "Playing" and str(info.title or "").strip():
        artist = str(info.artist or "")
        return {
            "title": str(info.title).strip()[:200],
            "artist": "" if artist == "Unknown artist" else artist[:200],
            "source": str(getattr(info, "app_label", "") or "Windows"),
        }
    origin = getattr(state, "origin", None)
    if isinstance(origin, dict) and origin.get("domain") and origin.get("window_title"):
        from online_melody import expand_search_queries

        queries = expand_search_queries(str(origin["window_title"]))
        if queries:
            return {"title": queries[0][:200], "artist": "", "source": str(origin["domain"])}
    return None


def _load_dotenv(base_dir: Path | None = None) -> None:
    """Load optional HEARSHAPE_* settings from a local .env file without external dependencies."""
    env_path = (base_dir or Path(__file__).resolve().parent) / ".env"
    if not env_path.exists():
        return
    values: dict[str, str] = {}
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            values.setdefault(key, val)
    except OSError:
        return
    adopt_legacy_env(values)
    for key, val in values.items():
        if key.startswith("HEARSHAPE_"):
            os.environ.setdefault(key, val)


def _redact_origin(origin: dict | None, privacy_mode: bool) -> dict | None:
    if not origin or not privacy_mode:
        return origin
    return {**origin, "domain": "", "url": "", "window_title": ""}


def apply_privacy_to_origins(state) -> None:
    """Re-read the live origin under the current privacy setting and strip what is already held in memory."""
    privacy = bool(getattr(state, "privacy_mode", False))
    watcher = getattr(state, "origin_watcher", None)
    origin = watcher.current_origin(privacy_mode=privacy) if watcher is not None else getattr(state, "origin", None)
    state.origin = _redact_origin(origin, privacy)
    if privacy and isinstance(getattr(state, "current", None), dict):
        _strip_private_fields(state.current)


def _strip_private_fields(entry: dict) -> None:
    """Remove page addresses and window titles from an entry in place."""
    if entry.get("origin"):
        entry["origin"] = _redact_origin(entry["origin"], True)
    details = entry.get("details")
    if isinstance(details, dict) and details.get("origin"):
        entry["details"] = {**details, "origin": _redact_origin(details["origin"], True)}


def _redact_entry(
    entry: dict | None,
    privacy_mode: bool,
    *,
    offline_mode: bool = False,
    online_covers: bool = True,
) -> dict | None:
    if not entry:
        return entry
    need_cover_strip = (offline_mode or not online_covers) and isinstance(entry.get("cover"), str) and entry["cover"].strip().lower().startswith(("http://", "https://"))
    if not privacy_mode and not need_cover_strip:
        return entry
    out = dict(entry)
    if need_cover_strip:
        out["cover"] = ""
    if privacy_mode:
        if out.get("origin"):
            out["origin"] = _redact_origin(out["origin"], True)
        if isinstance(out.get("details"), dict):
            det = dict(out["details"])
            if det.get("origin"):
                det["origin"] = _redact_origin(det["origin"], True)
            out["details"] = det
    return out


def _visual_source_key(state, source=None) -> str:
    src = source if source is not None else getattr(state, "visual_source", None)
    if isinstance(src, tuple) and src:
        return str(src[0])
    return str(getattr(state, "device", "default") or "default")


def publish(state) -> None:
    """Notify connected WebSocket clients only when the visible snapshot actually changed."""
    entry = getattr(state, "current", None)
    if getattr(state, "_visual_clock_entry", None) is not entry:
        state._visual_clock_entry = entry
        state._visual_clock_anchor = time.monotonic()
        vstate = getattr(state, "visual_state", None)
        if vstate is not None:
            vstate.set_track(_visual_source_key(state), entry)
    if not getattr(state, "clients", None):
        return
    try:
        sig = json.dumps(_snapshot_payload(state), sort_keys=True, ensure_ascii=False)
    except (TypeError, ValueError):
        sig = None
    if sig is not None and sig == getattr(state, "_last_published_sig", None):
        return
    state._last_published_sig = sig
    for event in list(state.clients):
        event.set()


def _snapshot_payload(state) -> dict:
    recognizer = getattr(state, "recognizer", None)
    engines = recognizer.engine_status() if recognizer is not None else {}
    privacy = bool(getattr(state, "privacy_mode", False))
    stored_offline = bool(getattr(state, "offline_mode", False))
    offline = effective_offline(state)
    online_covers = bool(getattr(state, "online_covers", True)) and not offline
    online_lyrics = bool(getattr(state, "online_lyrics", True)) and not offline
    online_previews = bool(getattr(state, "online_previews", True)) and not offline
    need_entry_redact = privacy or offline or not online_covers
    origin_watcher = getattr(state, "origin_watcher", None)
    origin_sources = (
        origin_watcher.current_sources(privacy_mode=privacy)
        if origin_watcher is not None
        else {"primary": _redact_origin(getattr(state, "origin", None), privacy), "independent": []}
    )
    scene_graph = getattr(state, "scene_graph", None)
    scene = (
        scene_graph.snapshot(
            current_song=state.current,
            playback_state=getattr(state, "playback_state", "waiting"),
            origin_sources=origin_sources,
            privacy_mode=privacy,
        )
        if scene_graph is not None
        else None
    )
    classifier = getattr(state, "classifier", None)
    ring_buf = getattr(state, "ring_buffer", None)
    scene_settings = scene_graph.settings() if scene_graph is not None else {
        "sensitivity": 0.65,
        "dedupe_events": True,
        "group_sounds": True,
    }
    scene_settings["privacy_mode"] = privacy
    return {
        "current": _redact_entry(state.current, privacy, offline_mode=offline, online_covers=online_covers),
        "title_in_doubt": title_in_doubt(state),
        "last_lookup": _redact_entry(getattr(state, "last_lookup", None), privacy, offline_mode=offline, online_covers=online_covers),
        "history": [_redact_entry(item, privacy, offline_mode=offline, online_covers=online_covers) for item in state.history] if need_entry_redact else state.history,
        "status": state.status,
        "playback_state": getattr(state, "playback_state", "waiting"),
        "search_state": snapshot_search_state(state),
        "hint": preliminary_hint(state),
        "listening_paused": bool(getattr(state, "listening_paused", False)),
        "offline_mode": stored_offline,
        "privacy_mode": privacy,
        "offline_forced_by_env": bool(getattr(state, "offline_forced_by_env", False)),
        "privacy_forced_by_env": bool(getattr(state, "privacy_forced_by_env", False)),
        "app_lang": str(getattr(state, "app_lang", "ru") or "ru"),
        "ui_mode": str(getattr(state, "ui_mode", "standard") or "standard"),
        "setup_completed": bool(getattr(state, "setup_completed", False)),
        "online_covers": bool(getattr(state, "online_covers", True)),
        "online_lyrics": bool(getattr(state, "online_lyrics", True)),
        "online_previews": bool(getattr(state, "online_previews", True)),
        "allow_model_downloads": bool(getattr(state, "allow_model_downloads", False)),
        "library_dir": str(getattr(state, "library_dir", "") or ""),
        "library_status": dict(getattr(state, "library_status", None) or {}),
        "persist_history": bool(getattr(state, "persist_history", False)),
        "has_saved_archive": _has_history_archive(state),
        "history_unsaved": bool(getattr(state, "persist_history", False) and getattr(state, "_archive_unread", False)),
        "notice": getattr(state, "notice", ""),
        "mode": getattr(state, "mode", "auto"),
        "rescue_mode": getattr(state, "rescue_mode", "auto"),
        "device": getattr(state, "device", "default"),
        "active_device": current_device_info(),
        "manual_scan": getattr(state, "manual_scan", None),
        "credentials_status": recognizer.credentials_status() if (recognizer is not None and hasattr(recognizer, "credentials_status")) else {},
        "origin": origin_sources.get("primary"),
        "scene": scene,
        "scene_settings": scene_settings,
        "models": classifier.status() if classifier is not None else None,
        "whisper_gpu": recognizer.whisper_gpu_status() if hasattr(recognizer, "whisper_gpu_status") else None,
        "retroactive_seconds": ring_buf.available_seconds() if ring_buf is not None else 0.0,
        "buffer_written_seconds": ring_buf.written_seconds() if ring_buf is not None else 0.0,
        "buffer_max_seconds": int(RING_BUFFER_SECONDS),
        "upload_formats": supported_upload_formats(),
        "engines": engines,
        "session_id": get_session_id(),
        "log_file": get_log_file_path(),
    }


def attach_layer(target: dict | None, layer: dict | None) -> bool:
    """Attach a deduplicated background ambient/effect layer onto a primary song pack."""
    if not target or not layer or same_song(target, layer):
        return False
    layers = target.setdefault("layers", [])
    key = (layer["title"].casefold(), layer["artist"].casefold())
    for existing in layers:
        if (existing["title"].casefold(), existing["artist"].casefold()) == key:
            return False
    if len(layers) >= 8:
        return False
    layers.append({
        "title": layer["title"],
        "artist": layer["artist"],
        "kind": layer.get("kind", "ambient"),
        "source": layer.get("source", ""),
    })
    return True


def _find_recent_history(state, entry: dict, max_scan: int = 3) -> dict | None:
    """Return an existing matching entry in the top recent history slots (prevents ping-pong spam)."""
    for item in state.history[:max_scan]:
        if same_song(item, entry):
            return item
    return None


def _attach_scene_context(state, entry: dict) -> None:
    """Snapshot detected characteristics, modifications, sounds, and technical metrics onto history entries."""
    scene_graph = getattr(state, "scene_graph", None)
    if scene_graph is None:
        return
    privacy = bool(getattr(state, "privacy_mode", False))
    origin_watcher = getattr(state, "origin_watcher", None)
    sources = origin_watcher.current_sources(privacy_mode=privacy) if origin_watcher is not None else None
    snap = scene_graph.snapshot(
        current_song=entry,
        playback_state="playing",
        origin_sources=sources,
        privacy_mode=privacy,
    )
    dom = snap.get("dominant") or {}
    ext_mods = dom.get("external_modifications") or []
    chars = dom.get("track_characteristics") or []
    mods = [m.get("label") for m in (ext_mods or dom.get("modifications") or []) if m.get("label")]
    if mods:
        entry["modifications"] = mods
    acc = snap.get("accompanying") or []
    acc_labels = [a.get("label") for a in acc if a.get("label")]
    if acc_labels:
        entry["scene_sounds"] = acc_labels
    tech = snap.get("technical") or {}
    entry["details"] = {
        "confidence": dom.get("confidence", entry.get("confidence_score", 0.9)),
        "genre": entry.get("genre") or dom.get("genre", ""),
        "track_characteristics": chars,
        "external_modifications": ext_mods,
        "modifications_need_reference": bool(dom.get("modifications_need_reference", False)),
        "accompanying": [
            {
                "label": a.get("label", ""),
                "subtitle": a.get("subtitle", ""),
                "confidence": a.get("confidence", 0.0),
                "diagnostics": a.get("diagnostics") or {},
            }
            for a in acc
        ],
        "independent": [
            {"label": i.get("label", ""), "source": i.get("source", "")}
            for i in (snap.get("independent") or [])
        ],
        "origin": entry.get("origin") or dom.get("origin"),
        "technical": {
            "backend": tech.get("backend", ""),
            "bpm": tech.get("bpm"),
            "speed_ratio": tech.get("speed_ratio", 1.0),
            "pitch_semitones": tech.get("pitch_semitones", 0.0),
            "reverb_level": tech.get("reverb_level", "dry"),
            "reverb_score": tech.get("reverb_score", 0.0),
            "centroid_hz": tech.get("centroid_hz", 0.0),
            "rolloff_hz": tech.get("rolloff_hz", 0.0),
            "stereo_width": tech.get("stereo_width", 0.0),
        },
    }


def _has_history_archive(state) -> bool:
    """Return True when a non-empty history archive file exists on disk (stat-cached to avoid repeated JSON reads)."""
    path = getattr(state, "history_archive_path", None)
    if path is None:
        return False
    try:
        st = path.stat()
    except OSError:
        state._history_archive_stat_cache = None
        return False
    sig = (str(path), st.st_mtime_ns, st.st_size)
    cached = getattr(state, "_history_archive_stat_cache", None)
    if cached is not None and cached[0] == sig:
        return bool(cached[1])
    if st.st_size <= 2:
        state._history_archive_stat_cache = (sig, False)
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        has_rows = isinstance(data, list) and len(data) > 0
    except (OSError, ValueError, TypeError):
        has_rows = True
    state._history_archive_stat_cache = (sig, has_rows)
    return has_rows


def read_history_archive(path: Path | None) -> list[dict] | None:
    """Return the saved rows, or None while the file is there but cannot be read or set aside.

    A damaged file is set aside so the next save cannot overwrite it.
    """
    if path is None or not path.exists():
        return []
    try:
        rows = json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError as err:
        log.warning("Could not read history archive: %s", err)
        return None
    except ValueError:
        rows = None
    if isinstance(rows, list):
        return [row for row in rows if isinstance(row, dict)]
    backup = path.with_name(f"{path.stem}.corrupt-{time.time_ns()}.json")
    try:
        os.replace(path, backup)
        log.warning("History archive was damaged and was kept as %s", backup.name)
    except OSError as err:
        log.warning("Could not set the damaged history archive aside: %s", err)
        return None
    return []


def set_persist_history(state, enabled: bool) -> None:
    """Switch the archive on or off; switching it on keeps what is already saved."""
    was = bool(getattr(state, "persist_history", False))
    state.persist_history = bool(enabled)
    if state.persist_history and not was:
        _retain_history_archive(state)


def _retain_history_archive(state) -> None:
    """Remember the saved rows before the session is cleared, so later saves do not drop them."""
    rows = read_history_archive(getattr(state, "history_archive_path", None))
    state._archive_unread = rows is None
    state._archive_retained = rows or []


def _delete_history_archive(state) -> bool:
    """Remove the saved history archive file on disk and mark existing in-memory entries as excluded from re-archiving."""
    path = getattr(state, "history_archive_path", None)
    # Mark all current session items so subsequent _persist_history_archive() starts a clean archive
    # instead of silently resurrecting previously deleted entries onto disk.
    excluded = getattr(state, "_archive_excluded_ids", None)
    if not isinstance(excluded, set):
        excluded = set()
        state._archive_excluded_ids = excluded
    for item in getattr(state, "history", []) or []:
        excluded.add(id(item))
    state._archive_retained = []
    state._archive_unread = False
    if path is None:
        state._history_archive_stat_cache = None
        return False
    existed = path.exists()
    try:
        for backup in path.parent.glob(f"{path.stem}.corrupt-*.json"):
            backup.unlink(missing_ok=True)
        path.unlink(missing_ok=True)
        state._history_archive_stat_cache = None
        return existed
    except OSError as err:
        log.debug("Could not delete history archive: %s", err)
        state._history_archive_stat_cache = None
        return False


def _persist_history_archive(state) -> None:
    """Save session history locally when the user opted into persistent history archive."""
    if not getattr(state, "persist_history", False):
        return
    path = getattr(state, "history_archive_path", None)
    if path is None:
        return
    if getattr(state, "_archive_unread", False):
        saved = read_history_archive(path)
        if saved is None:
            return  # never write over rows that could not be read
        state._archive_unread = False
        state._archive_retained = saved + list(getattr(state, "_archive_retained", []))
    excluded = getattr(state, "_archive_excluded_ids", None)
    if isinstance(excluded, set) and excluded:
        rows = [item for item in state.history if id(item) not in excluded]
    else:
        rows = list(state.history)
    def key(row):
        return row.get("title"), row.get("artist"), row.get("time")

    # Rows still shown in the session are already counted, so they are not added a second time.
    in_session = {key(row) for row in state.history}
    rows = (rows + [row for row in getattr(state, "_archive_retained", []) if key(row) not in in_session])[:200]
    if not rows and excluded:
        # User explicitly deleted the archive and no new items have been added since.
        return
    if getattr(state, "privacy_mode", False):
        rows = [_redact_entry(row, True) for row in rows]
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
        try:
            st = path.stat()
            state._history_archive_stat_cache = ((str(path), st.st_mtime_ns, st.st_size), len(rows) > 0)
        except OSError:
            state._history_archive_stat_cache = None
    except OSError as err:
        log.debug("Could not persist history archive: %s", err)


SUPPORTED_APP_LANGS = ("ru", "en", "ko", "ja", "zh-Hans")
SUPPORTED_UI_MODES = ("standard", "pro")


def load_app_prefs(cache_dir: Path) -> dict:
    """Load persisted privacy, offline, device, UI mode, language, wizard, and online-option preferences; explicit env =1 enforces floor."""
    env_privacy = os.getenv("HEARSHAPE_PRIVACY", "").strip().lower() in ("1", "true", "on")
    env_offline = os.getenv("HEARSHAPE_OFFLINE", "").strip().lower() in ("1", "true", "on")
    prefs = {
        "privacy_mode": False,
        "offline_mode": True,
        "persist_history": False,
        "privacy_forced_by_env": env_privacy,
        "offline_forced_by_env": env_offline,
        "app_lang": "ru",
        "ui_mode": "standard",
        "setup_completed": False,
        "device": "default",
        "online_covers": True,
        "online_lyrics": True,
        "online_previews": True,
        "allow_model_downloads": False,
        "whisper_device": "auto",
        "library_dir": "",
    }
    legacy_path = cache_dir / "history_prefs.json"
    prefs_path = cache_dir / "app_prefs.json"
    for path in (legacy_path, prefs_path):
        try:
            if path.is_file():
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    for key in (
                        "privacy_mode",
                        "offline_mode",
                        "persist_history",
                        "setup_completed",
                        "online_covers",
                        "online_lyrics",
                        "online_previews",
                        "allow_model_downloads",
                    ):
                        if isinstance(raw.get(key), bool):
                            prefs[key] = raw[key]
                    if raw.get("app_lang") in SUPPORTED_APP_LANGS:
                        prefs["app_lang"] = str(raw["app_lang"])
                    if raw.get("ui_mode") in SUPPORTED_UI_MODES:
                        prefs["ui_mode"] = str(raw["ui_mode"])
                    raw_dev = raw.get("device")
                    if isinstance(raw_dev, str) and (raw_dev == "default" or raw_dev.isdigit()):
                        prefs["device"] = raw_dev
                    if raw.get("whisper_device") in ("auto", "cpu"):
                        prefs["whisper_device"] = str(raw["whisper_device"])
                    if isinstance(raw.get("library_dir"), str):
                        prefs["library_dir"] = raw["library_dir"].strip()[:360]
        except (OSError, ValueError, TypeError):
            pass
    # Keep online recognition off until the user completes first-run setup or confirms a saved profile.
    if not prefs["setup_completed"]:
        prefs["offline_mode"] = True
    # Explicit HEARSHAPE_PRIVACY=1 / HEARSHAPE_OFFLINE=1 acts as a mandatory floor that saved online profiles cannot override.
    if env_privacy:
        prefs["privacy_mode"] = True
    if env_offline:
        prefs["offline_mode"] = True
    return prefs


def _save_app_prefs(state) -> bool:
    """Persist app preferences atomically to disk; False when a file could not be written."""
    saved = True
    app_path = getattr(state, "app_prefs_path", None)
    hist_path = getattr(state, "history_prefs_path", None)
    if app_path is None and hist_path is not None:
        app_path = hist_path.with_name("app_prefs.json")
    lang = str(getattr(state, "app_lang", "ru") or "ru")
    if lang not in SUPPORTED_APP_LANGS:
        lang = "ru"
    ui_mode = str(getattr(state, "ui_mode", "standard") or "standard")
    if ui_mode not in SUPPORTED_UI_MODES:
        ui_mode = "standard"
    dev = str(getattr(state, "device", "default") or "default")
    if dev != "default" and not dev.isdigit():
        dev = "default"
    payload = {
        "privacy_mode": bool(getattr(state, "privacy_mode", False)),
        "offline_mode": bool(getattr(state, "offline_mode", False)),
        "persist_history": bool(getattr(state, "persist_history", False)),
        "app_lang": lang,
        "ui_mode": ui_mode,
        "setup_completed": bool(getattr(state, "setup_completed", False)),
        "device": dev,
        "online_covers": bool(getattr(state, "online_covers", True)),
        "online_lyrics": bool(getattr(state, "online_lyrics", True)),
        "online_previews": bool(getattr(state, "online_previews", True)),
        "allow_model_downloads": bool(getattr(state, "allow_model_downloads", False)),
        "whisper_device": "cpu" if getattr(state, "whisper_device", "auto") == "cpu" else "auto",
        "library_dir": str(getattr(state, "library_dir", "") or "").strip()[:360],
    }
    if app_path is not None:
        try:
            app_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = app_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, app_path)
        except OSError as err:
            log.warning("Could not save app preferences: %s", err)
            saved = False
    if hist_path is not None:
        try:
            hist_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = hist_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps({"persist_history": payload["persist_history"]}), encoding="utf-8")
            os.replace(tmp, hist_path)
        except OSError as err:
            log.warning("Could not save history preferences: %s", err)
            saved = False
    return saved


def build_sanitized_diagnostic_report(state) -> dict:
    """Build a shareable JSON diagnostic bundle with all API keys, secrets, personal URLs, and home paths scrubbed."""
    import platform
    import re
    import sys
    from capture import diagnose_audio_devices
    from native_dsp import ABI_VERSION, _windows_arch_tag, is_native_available

    native_info = {
        "available": bool(is_native_available()),
        "abi_version": int(ABI_VERSION),
        "arch_tag": _windows_arch_tag() if os.name == "nt" else platform.machine().lower(),
    }

    recognizer = getattr(state, "recognizer", None)
    creds = recognizer.credentials_status() if (recognizer is not None and hasattr(recognizer, "credentials_status")) else {}
    safe_creds = {
        "audd": bool(creds.get("audd")),
        "acoustid": bool(creds.get("acoustid")),
        "acrcloud": bool(creds.get("acrcloud")),
        "audiotag": bool(creds.get("audiotag")),
        "proxy_count": int(creds.get("proxy_count") or 0),
    }
    classifier = getattr(state, "classifier", None)
    raw_models = classifier.status() if classifier is not None else {"backend": "Acoustic DSP", "yamnet_ready": False}
    safe_models = {
        "backend": str(raw_models.get("backend", "Acoustic DSP")),
        "yamnet_ready": bool(raw_models.get("yamnet_ready", False)),
        "yamnet_files_present": bool(raw_models.get("yamnet_files_present", False)),
        "downloading": bool(raw_models.get("downloading", False)),
    }
    ring_buf = getattr(state, "ring_buffer", None)
    recent_sec = ring_buf.available_seconds() if ring_buf is not None else 0.0
    audio_diag = diagnose_audio_devices(
        selected_id=str(getattr(state, "device", "default") or "default"),
        status=str(getattr(state, "status", "") or ""),
        playback_state=str(getattr(state, "playback_state", "waiting") or "waiting"),
        recent_seconds=recent_sec,
    )
    vcfg = getattr(state, "visual_config", None) or {}
    vis = vcfg.get("visual") if isinstance(vcfg.get("visual"), dict) else {}
    ov = vcfg.get("overlay") if isinstance(vcfg.get("overlay"), dict) else {}
    wid = vcfg.get("widget") if isinstance(vcfg.get("widget"), dict) else {}
    from logging_setup import get_recent_logs
    secret_re = re.compile(
        r"(https?://\S+|(?:api[_-]?key|token|secret|password)\s*[:=]\s*\S+|[A-Za-z]:\\Users\\[^\\\s]+)",
        re.I,
    )
    scrubbed_logs = [
        secret_re.sub("[REDACTED]", str(line))
        for line in (get_recent_logs(limit=60) or [])
    ]
    return {
        "schema": "hearshape-diagnostic-report/v1",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "platform": {
            "os": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
            "python": sys.version.split()[0],
        },
        "native_dsp": native_info,
        "preferences": {
            "app_lang": str(getattr(state, "app_lang", "ru") or "ru"),
            "ui_mode": str(getattr(state, "ui_mode", "standard") or "standard"),
            "setup_completed": bool(getattr(state, "setup_completed", False)),
            "offline_mode": bool(getattr(state, "offline_mode", False)),
            "privacy_mode": bool(getattr(state, "privacy_mode", False)),
            "offline_forced_by_env": bool(getattr(state, "offline_forced_by_env", False)),
            "privacy_forced_by_env": bool(getattr(state, "privacy_forced_by_env", False)),
            "online_covers": bool(getattr(state, "online_covers", True)),
            "online_lyrics": bool(getattr(state, "online_lyrics", True)),
            "online_previews": bool(getattr(state, "online_previews", True)),
            "allow_model_downloads": bool(getattr(state, "allow_model_downloads", False)),
        },
        "audio": audio_diag,
        "models": safe_models,
        "providers": safe_creds,
        "visual": {
            "profile": vis.get("profile", "auto"),
            "fps": vis.get("fps", 60),
            "engine": vis.get("engine", "native"),
            "overlay_enabled": bool(ov.get("enabled", False)),
            "overlay_profile": ov.get("profile", "inherit"),
            "overlay_fps": ov.get("fps", 60),
            "overlay_viewer_lang": ov.get("viewerLang", "inherit"),
            "widget_fps": wid.get("fps", 0),
        },
        "recent_logs": scrubbed_logs,
    }


def _save_history_prefs(state) -> None:
    _save_app_prefs(state)


def _collection_entry_from_track(track: dict) -> dict:
    version = str(
        track.get("version")
        or track.get("cover_version")
        or track.get("lookup_kind")
        or ""
    ).strip()[:64]
    mods = track.get("modifications")
    if not version and isinstance(mods, list) and mods:
        version = ", ".join(str(m).strip() for m in mods[:3] if str(m).strip())[:64]
    return {
        "title": str(track.get("title") or "").strip()[:180],
        "artist": str(track.get("artist") or "").strip()[:180],
        "album": str(track.get("album") or "").strip()[:180],
        "source": str(track.get("source") or "").strip()[:80],
        "version": version,
        "time": str(track.get("time") or "").strip()[:32],
    }


def _collection_entry_key(entry: dict) -> tuple[str, str, str]:
    """Deduplicate exact same version while allowing different versions of the same composition to coexist."""
    return (
        str(entry.get("title") or "").strip().casefold(),
        str(entry.get("artist") or "").strip().casefold(),
        str(entry.get("version") or "").strip().casefold(),
    )


class CollectionsUnreadable(ValueError):
    """The saved collections are there but cannot be read, so nothing may be written over them."""

    def __init__(self):
        super().__init__("Файл подборок сейчас не читается, подборки не изменены. Повторите позже")


def _set_collections_aside(path: Path) -> None:
    backup = path.with_name(f"{path.stem}.corrupt-{time.time_ns()}.json")
    try:
        os.replace(path, backup)
    except OSError as err:
        raise CollectionsUnreadable() from err
    log.warning("Collections file was damaged and was kept as %s", backup.name)


def load_collections(path: Path | None) -> dict[str, list[dict]]:
    """Load local user-curated track collections from disk (purely local JSON, zero external sync)."""
    if path is None or not path.is_file():
        return {"Избранное": []}
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, dict):
            _set_collections_aside(path)
            return {"Избранное": []}
        out: dict[str, list[dict]] = {}
        for name, items in list(raw.items())[:24]:
            cname = str(name or "").strip()[:48]
            if not cname or not isinstance(items, list):
                continue
            clean_items: list[dict] = []
            for row in items[:500]:
                if isinstance(row, dict) and str(row.get("title") or "").strip():
                    clean_items.append(_collection_entry_from_track(row))
            out[cname] = clean_items
        return out or {"Избранное": []}
    except CollectionsUnreadable:
        raise
    except OSError as err:
        log.warning("Could not read local collections: %s", err)
        raise CollectionsUnreadable() from err
    except (ValueError, TypeError):
        _set_collections_aside(path)
        return {"Избранное": []}


def save_collections(path: Path | None, collections: dict[str, list[dict]]) -> None:
    """Write the collections file; an OSError reaches the caller, which must not report the edit as kept."""
    if path is None:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(collections, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    except OSError as err:
        log.warning("Could not save local collections: %s", err)
        raise


def mutate_collections(
    state,
    action: str,
    *,
    name: str = "",
    new_name: str = "",
    track: dict | None = None,
    tracks: list[dict] | None = None,
    index: int | None = None,
) -> tuple[dict[str, list[dict]], str]:
    """Create/rename/delete local collections or add/bulk-add/remove tracks safely and atomically."""
    cols = getattr(state, "collections", None)
    if not isinstance(cols, dict):
        cols = load_collections(getattr(state, "collections_path", None))
    # Edited on a copy: a rejected or unsaved change must not stay in the running program.
    cols = copy.deepcopy(cols)
    cname = str(name or "").strip()[:48]
    msg = ""

    if action == "create":
        if not cname:
            raise ValueError("Введите название подборки")
        if cname not in cols:
            if len(cols) >= 24:
                raise ValueError("Максимум 24 локальные подборки")
            cols[cname] = []
            msg = f"Создана подборка «{cname}»"
        else:
            msg = f"Подборка «{cname}» уже существует"
    elif action == "rename":
        target_new = str(new_name or "").strip()[:48]
        if cname not in cols:
            raise ValueError("Подборка не найдена")
        if not target_new:
            raise ValueError("Введите новое название подборки")
        if target_new == cname:
            msg = f"Название подборки «{cname}» не изменилось"
        elif target_new in cols:
            raise ValueError(f"Подборка «{target_new}» уже существует")
        else:
            rebuilt: dict[str, list[dict]] = {}
            for k, v in cols.items():
                rebuilt[target_new if k == cname else k] = v
            cols.clear()
            cols.update(rebuilt)
            msg = f"Подборка переименована в «{target_new}»"
    elif action == "add_track":
        if not isinstance(track, dict) or not str(track.get("title") or "").strip():
            raise ValueError("Не указан трек для добавления")
        target = cname or next(iter(cols.keys()), "Избранное")
        if target not in cols:
            if len(cols) >= 24:
                raise ValueError("Максимум 24 локальные подборки")
            cols[target] = []
        entry = _collection_entry_from_track(track)
        key = _collection_entry_key(entry)
        existing_keys = {_collection_entry_key(r) for r in cols[target]}
        if key in existing_keys:
            msg = f"Эта версия трека уже есть в подборке «{target}»"
        else:
            cols[target].insert(0, entry)
            del cols[target][500:]
            msg = f"Добавлено в подборку «{target}»"
    elif action == "add_tracks":
        if not isinstance(tracks, list) or not tracks:
            raise ValueError("Не выбраны треки для добавления")
        target = cname or next(iter(cols.keys()), "Избранное")
        if target not in cols:
            if len(cols) >= 24:
                raise ValueError("Максимум 24 локальные подборки")
            cols[target] = []
        existing_keys = {_collection_entry_key(r) for r in cols[target]}
        added = 0
        skipped = 0
        for raw_track in tracks[:100]:
            if not isinstance(raw_track, dict) or not str(raw_track.get("title") or "").strip():
                continue
            entry = _collection_entry_from_track(raw_track)
            key = _collection_entry_key(entry)
            if key in existing_keys:
                skipped += 1
                continue
            existing_keys.add(key)
            cols[target].insert(0, entry)
            added += 1
        del cols[target][500:]
        if added and skipped:
            msg = f"Добавлено {added}, пропущено дублей: {skipped} («{target}»)"
        elif added:
            msg = f"Добавлено в «{target}»: {added}"
        else:
            msg = f"Все выбранные версии уже есть в подборке «{target}»"
    elif action == "remove_track":
        if cname not in cols:
            raise ValueError("Подборка не найдена")
        items = cols[cname]
        if isinstance(index, int) and 0 <= index < len(items):
            items.pop(index)
            msg = f"Удалено из подборки «{cname}»"
        elif isinstance(track, dict):
            key = _collection_entry_key(_collection_entry_from_track(track))
            cols[cname] = [r for r in items if _collection_entry_key(r) != key]
            msg = f"Удалено из подборки «{cname}»"
        else:
            raise ValueError("Не указан элемент для удаления")
    elif action == "delete_collection":
        if cname not in cols:
            raise ValueError("Подборка не найдена")
        del cols[cname]
        if not cols:
            cols["Избранное"] = []
        msg = f"Подборка «{cname}» удалена"
    else:
        raise ValueError("Неизвестное действие с подборками")

    save_collections(getattr(state, "collections_path", None), cols)
    state.collections = cols
    return cols, msg


def effective_offline(state) -> bool:
    """Nothing goes online in local-only mode or before first-run setup is confirmed."""
    return bool(getattr(state, "offline_mode", False)) or not bool(getattr(state, "setup_completed", True))


def _record_history(state, entry: dict, *, attach_live_scene: bool = True) -> bool:
    entry.setdefault("layers", [])
    if attach_live_scene:
        if getattr(state, "origin", None) and not entry.get("origin"):
            entry["origin"] = dict(state.origin)
        _attach_scene_context(state, entry)
    if getattr(state, "privacy_mode", False):
        _strip_private_fields(entry)

    if attach_live_scene:
        if entry.get("kind") == "ambient" and state.history and state.history[0].get("kind", "music") == "music":
            added = attach_layer(state.history[0], entry)
            if state.current and same_song(state.current, state.history[0]):
                attach_layer(state.current, entry)
            if added:
                log.info("[%s] + Accompaniment: %s - %s (under %s)",
                         entry.get("time", ""), entry["artist"], entry["title"], state.history[0]["title"])
            return added

        if entry.get("kind", "music") == "music" and state.history and state.history[0].get("kind") == "ambient":
            prior_ambient = state.history[0]
            attach_layer(entry, prior_ambient)
            for extra in prior_ambient.get("layers") or []:
                attach_layer(entry, extra)
            state.history[0] = entry
            log.info("[%s] %s - %s (%s) [promoted over %s]",
                     entry.get("time", ""), entry["artist"], entry["title"], entry["source"], prior_ambient["title"])
            return True

    existing = _find_recent_history(state, entry, max_scan=3)
    if existing is not None:
        changed = False
        for lyr in entry.get("layers") or []:
            if attach_layer(existing, lyr):
                changed = True
        for field in ("origin", "cover", "genre", "modifications", "scene_sounds", "details", "lookup_kind", "lookup_label"):
            if entry.get(field) and not existing.get(field):
                existing[field] = entry[field]
                changed = True
        return changed

    max_items = 200 if getattr(state, "persist_history", False) else 50
    state.history.insert(0, entry)
    del state.history[max_items:]
    _persist_history_archive(state)
    log.info("[%s] %s - %s (%s)", entry.get("time", ""), entry["artist"], entry["title"], entry["source"])
    return True


def _collect_context_hints(state) -> list[str]:
    """Gather safe non-private media tab / SMTC titles for acoustic cover-preview verification."""
    if getattr(state, "privacy_mode", False) or effective_offline(state):
        return []
    hints: list[str] = []
    origin_watcher = getattr(state, "origin_watcher", None)
    if origin_watcher is not None:
        orig = origin_watcher.current_origin(privacy_mode=False) or {}
        if orig.get("window_title"):
            hints.append(str(orig["window_title"]))
    elif isinstance(getattr(state, "origin", None), dict) and state.origin.get("window_title"):
        hints.append(str(state.origin["window_title"]))
    media_watcher = getattr(state, "visual_media", None)
    if media_watcher is not None:
        info = media_watcher.current_media()
        if info is not None and getattr(info, "status", "") == "Playing":
            raw_t = str(getattr(info, "raw_title", "") or getattr(info, "title", "")).strip()
            raw_a = str(getattr(info, "raw_artist", "") or getattr(info, "artist", "")).strip()
            combined = f"{raw_a} - {raw_t}".strip(" -") if raw_a and raw_a != "Unknown artist" else raw_t
            if combined and combined not in hints:
                hints.append(combined)
    return hints
