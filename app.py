import asyncio
from contextlib import asynccontextmanager
import csv
from datetime import datetime
import http.client
import io
import inspect
import json
import os
from pathlib import Path
import socket
import sys
import threading
import time
import urllib.request
import webbrowser

import aiohttp
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, Response
from shazamio import Shazam
from starlette.middleware.trustedhost import TrustedHostMiddleware
import uvicorn

from legacy_names import adopt_legacy_env, adopt_legacy_install, current_schema, default_cache_dir

adopt_legacy_env()  # before modules read HEARSHAPE_* variables

from audio_classifier import AudioSceneClassifier
from audio_origin import AudioOriginWatcher
from capture import capture_audio, current_device_info, current_device_name, diagnose_audio_devices, list_audio_devices
from desktop_window import DesktopWindows
from effect_detector import analyze_audio_effects
from local_catalog import LocalCatalog, supported_upload_formats
from logging_setup import (
    close_session_log,
    get_log_file_path,
    get_logger,
    get_master_log_path,
    get_recent_logs,
    get_session_id,
    list_recent_session_logs,
    scrub_recent_logs,
    set_log_privacy_mode,
    setup_logging,
)
from media_session import WindowsMediaWatcher
from melody_routes import build_melody_router
from model_manager import (
    cancel_gpu_pack_download,
    cancel_yamnet_download,
    gpu_pack_status,
    model_status,
    schedule_gpu_pack_download,
    schedule_yamnet_download,
)
from recognition import Recognition, RecognitionOutcome, ShazamHTTPClient, same_song
from scene_graph import AudioSceneGraph, SoundMemory
from session_store import (
    HOST,
    LOCAL_HOSTS,
    PORT,
    SUPPORTED_APP_LANGS,
    SUPPORTED_UI_MODES,
    RollingAudioBuffer,
    UI_SESSION_COOKIE,
    _collect_context_hints,
    _collection_entry_from_track,
    _collection_entry_key,
    _delete_history_archive,
    _has_history_archive,
    _load_dotenv,
    _persist_history_archive,
    _retain_history_archive,
    effective_offline,
    read_history_archive,
    set_persist_history,
    _record_history,
    _redact_entry,
    _redact_origin,
    _save_app_prefs,
    apply_privacy_to_origins,
    drop_captured_audio,
    _snapshot_payload,
    _visual_source_key,
    attach_layer,
    build_sanitized_diagnostic_report,
    is_extension_or_same_origin,
    is_local_host,
    is_same_origin,
    issue_ui_session,
    load_app_prefs,
    CollectionsUnreadable,
    load_collections,
    mutate_collections,
    save_collections,
    publish,
    title_in_doubt,
)
from visual_lyrics import clock_position, track_matches
from visual_routes import build_visual_router
from visual_settings import MODES, normalize_config, public_overlay, read_config, source_allowed, source_status, write_config
from visual_state import VisualStateEngine
from web_ui import csp_headers_for_mode, load_web_ui

PENDING_WINDOWS = 6
CONCURRENT_LOOKUPS = 3
MAX_UPLOAD_BYTES = 20 * 1024 * 1024  # 20 MiB upload ceiling

log = get_logger("app")


def publish_library_status(state, catalog) -> None:
    """Report the tracks indexed at startup, unless a rescan is already reporting its own progress."""
    status = getattr(state, "library_status", None) or {}
    if not status.get("indexing"):
        state.library_status = {**status, "indexed": int(getattr(catalog, "library_count", 0))}


_library_swap_lock = threading.Lock()


def learned_cache_path() -> Path | None:
    """Where recognized tracks are remembered, or None when HEARSHAPE_CACHE=0 turns that off."""
    if os.getenv("HEARSHAPE_CACHE", "1") == "0":
        return None
    return default_cache_dir(Path(__file__).resolve().parent) / "learned_catalog.json.gz"


def publish_from_thread(state) -> None:
    """publish() wakes asyncio events, so a worker thread has to hand it to the event loop."""
    loop = getattr(state, "loop", None)
    if loop is None or loop.is_closed():
        publish(state)
    else:
        loop.call_soon_threadsafe(publish, state)


def _scan_library(state, folder: Path, scan: int) -> None:
    """Index a folder and swap it in, unless a newer scan has started meanwhile."""
    try:
        cache_path = learned_cache_path()
        new_cat = LocalCatalog(folder, threading.Event())
        with _library_swap_lock:
            if scan != state.library_scan_seq:
                return
            previous = getattr(state, "catalog", None)
            if previous is not None:
                previous.save_cache()  # includes tracks learned while indexing
            new_cat.attach_cache(cache_path)
            state.catalog = new_cat
            rec = getattr(state, "recognizer", None)
            if rec is not None:
                rec.local = new_cat
            count = int(getattr(new_cat, "library_count", 0))
            state.library_status = {"indexing": False, "indexed": count, "path": str(folder), "error": ""}
    except Exception as err:
        if scan != state.library_scan_seq:
            return
        state.library_status = {"indexing": False, "indexed": 0, "path": str(folder), "error": str(err)[:160]}
    publish_from_thread(state)


def _finish_library_copy(state, copy_old_library) -> None:
    copy_old_library()
    if os.getenv("HEARSHAPE_LIBRARY") or str(getattr(state, "library_dir", "") or "").strip():
        return  # the copied folder is not the one in use
    state.library_scan_seq = scan = getattr(state, "library_scan_seq", 0) + 1
    _scan_library(state, Path(__file__).with_name("library"), scan)


async def recognize_windows(state, stop: threading.Event, windows: asyncio.Queue, media_watcher: WindowsMediaWatcher):
    pref_lib = str(getattr(state, "library_dir", "") or "").strip()
    library = Path(os.getenv("HEARSHAPE_LIBRARY") or pref_lib or Path(__file__).with_name("library")).expanduser()
    cache_path = learned_cache_path()

    # A restart after a failure keeps the catalog it already has instead of indexing the library again.
    catalog = getattr(state, "catalog", None)
    if catalog is None:
        scan_before = getattr(state, "library_scan_seq", 0)
        catalog = await asyncio.to_thread(LocalCatalog, library, stop, cache_path)

        def adopt_catalog():
            with _library_swap_lock:
                # A folder picked by the user while this was loading wins over the startup one.
                user_scanned = getattr(state, "library_scan_seq", 0) != scan_before
                if not user_scanned or getattr(state, "catalog", None) is None:
                    state.catalog = catalog
                if not user_scanned:
                    publish_library_status(state, catalog)

        # The lock is held while a rescan writes the cache, so it is never waited for on the event loop.
        await asyncio.to_thread(adopt_catalog)

    def on_enriched(enriched: dict):
        updated = False
        if same_song(state.current, enriched):
            for field in ("cover", "album", "duration", "genre", "catalog_verified"):
                if enriched.get(field) and not state.current.get(field):
                    state.current[field] = enriched[field]
                    updated = True
        if state.history and same_song(state.history[0], enriched):
            for field in ("cover", "album", "duration", "genre", "catalog_verified"):
                if enriched.get(field) and not state.history[0].get(field):
                    state.history[0][field] = enriched[field]
                    updated = True
            if enriched.get("genre") and isinstance(state.history[0].get("details"), dict):
                if not state.history[0]["details"].get("genre"):
                    state.history[0]["details"]["genre"] = enriched["genre"]
                    updated = True
        if updated:
            publish(state)

    timeout = aiohttp.ClientTimeout(total=9, connect=4, sock_read=7)
    async with (
        aiohttp.ClientSession(timeout=timeout, cookie_jar=aiohttp.DummyCookieJar()) as shazam_http,
        aiohttp.ClientSession(timeout=timeout, cookie_jar=aiohttp.DummyCookieJar()) as http,
        Shazam(http_client=ShazamHTTPClient(shazam_http)) as shazam,
    ):
        recognizer = Recognition(shazam, http, catalog, media_watcher=media_watcher, on_enriched=on_enriched)
        recognizer.set_privacy_mode(bool(getattr(state, "privacy_mode", False)))
        recognizer.set_offline(effective_offline(state))
        recognizer.whisper_device = getattr(state, "whisper_device", "auto")
        if hasattr(recognizer, "set_online_options"):
            recognizer.set_online_options(
                covers=bool(getattr(state, "online_covers", True)),
                lyrics=bool(getattr(state, "online_lyrics", True)),
                previews=bool(getattr(state, "online_previews", True)),
            )
        recognizer.context_hints_provider = lambda: _collect_context_hints(state)
        recognizer.recent_audio_provider = lambda seconds: state.ring_buffer.get_recent(seconds)
        # What was chosen in the UI survives a restart of recognition.
        recognizer.set_mode(getattr(state, "mode", ""))
        recognizer.set_rescue_mode(getattr(state, "rescue_mode", ""))
        if getattr(state, "ui_credentials", None):
            recognizer.update_credentials(state.ui_credentials)
        # After a crash restart: same track, same place in the rescue plan.
        session = getattr(state, "recognition_session", None)
        if session and hasattr(recognizer, "restore_session"):
            recognizer.restore_session(session)
            state.recognition_session = None
        def attach_recognizer():
            with _library_swap_lock:
                recognizer.local = getattr(state, "catalog", None) or catalog
                state.recognizer = recognizer

        await asyncio.to_thread(attach_recognizer)
        state.mode = recognizer.mode
        state.rescue_mode = recognizer.rescue_mode
        publish(state)
        try:
            await process_windows(state, windows, recognizer)
        finally:
            if hasattr(recognizer, "export_session"):
                state.recognition_session = recognizer.export_session()
            drain = getattr(recognizer, "drain_learning", None)
            if inspect.iscoroutinefunction(drain):
                await drain()
            recognizer.close()
            state.recognizer = None
            await asyncio.to_thread((getattr(state, "catalog", None) or catalog).save_cache)


async def supervise_recognition(state, stop, windows: asyncio.Queue, media_watcher):
    """Keep recognition running: after an unexpected failure it starts again."""
    delay = 2.0
    while not stop.is_set():
        try:
            await recognize_windows(state, stop, windows, media_watcher)
            return
        except Exception:
            log.exception("Recognition stopped unexpectedly; restarting in %.0f s", delay)
        await asyncio.sleep(delay)
        delay = min(delay * 2, 60.0)


SCENE_INTERVAL_WHILE_LOCKED = 3.5  # seconds; the scene barely changes under a held track
NOT_FOUND_AFTER_ATTEMPTS = 4


def freshest_window(first: tuple, windows: asyncio.Queue) -> tuple:
    """Skip stale audio when windows piled up. A manual scan is never skipped."""
    queued = [first]
    while not windows.empty():
        queued.append(windows.get_nowait())
    if len(queued) == 1:
        return first
    forced = next((i for i, item in enumerate(queued) if len(item) >= 8 and item[7]), None)
    if forced is not None:
        for item in queued[forced + 1:]:
            windows.put_nowait(item)
        return queued[forced]
    newest = queued[-1]
    if len(newest) >= 7 and any(
        len(item) >= 7 and item[0] == newest[0] and (item[6] or {}).get("soft_boundary") for item in queued
    ):
        newest = (*newest[:6], {**(newest[6] or {}), "soft_boundary": True}, *newest[7:])
    return newest


def update_search_state(state, outcome) -> None:
    """Tell the UI why there is no title yet: still looking, nothing found, or no connection."""
    if outcome.action != "searching" or outcome.track_changed:
        state.unmatched_attempts = 0
        state.search_state = ""
    if outcome.action != "searching":
        if outcome.reason == "network":  # the title stays, but say it is not being checked
            state.search_state = "network"
        return
    if outcome.reason == "network":
        state.search_state = "network"
        return
    if outcome.reason == "shazam_cooldown":
        # A pause Shazam asked for is not a lost connection: keep the title that is already there.
        if state.search_state != "not_found":
            state.search_state = "searching"
        return
    if outcome.reason in ("no_match", "offline", "search_backoff", "non_music"):
        state.unmatched_attempts = getattr(state, "unmatched_attempts", 0) + 1
        state.search_state = (
            "not_found" if state.unmatched_attempts >= NOT_FOUND_AFTER_ATTEMPTS else "searching"
        )


SHAZAM_PAUSE_NOTICE = "Shazam просит подождать · пока ищем другими способами"
LONG_SHAZAM_PAUSE = 15.0


def shazam_pause_notice(shown: str, retry_in: float) -> str:
    """One steady line for a long pause; a warning that blinks for a few seconds helps nobody."""
    if retry_in > LONG_SHAZAM_PAUSE or (retry_in > 0 and shown == SHAZAM_PAUSE_NOTICE):
        return SHAZAM_PAUSE_NOTICE
    return ""


async def process_windows(state, windows: asyncio.Queue, recognizer):
    has_rich_api = hasattr(recognizer, "recognize_window")
    ordered = asyncio.Queue(maxsize=PENDING_WINDOWS)
    slots = asyncio.Semaphore(1 if has_rich_api else CONCURRENT_LOOKUPS)
    newest_shown = -1
    timing = os.getenv("HEARSHAPE_TIMING") == "1"

    async def lookup(sequence, revision, captured_at, queued_at, raw, rate, channels, meta=None, force=False):
        nonlocal newest_shown
        # Drop stale pre-silence/pre-reset windows BEFORE running recognizer so a queued trailing clip
        # can NEVER re-lock or blink a cleared song back on screen after silence already started!
        if revision != state.revision:
            slots.release()
            return None
        started = time.monotonic()
        classifier = getattr(state, "classifier", None)
        scene_graph = getattr(state, "scene_graph", None)
        origin_watcher = getattr(state, "origin_watcher", None)
        privacy_on = bool(getattr(state, "privacy_mode", False))

        # Full Privacy Mode check: detect active comm app OR recent speech before calling cloud engines!
        speech_present = False
        if privacy_on:
            if scene_graph is not None and scene_graph.has_active_speech():
                speech_present = True
            if not speech_present and origin_watcher is not None:
                ind = (origin_watcher.current_sources() or {}).get("independent") or []
                if any(s.get("role") == "comm" for s in ind):
                    speech_present = True

        cls_frame = None
        try:
            if has_rich_api:
                if scene_graph is not None and hasattr(scene_graph, "speech_without_music"):
                    meta = {**(meta or {}), "speech_only": scene_graph.speech_without_music()}
                scene_due = (
                    privacy_on
                    or force
                    or getattr(recognizer, "locked_song", None) is None
                    or (meta or {}).get("boundary")
                    or time.monotonic() - getattr(state, "last_scene_at", 0.0) >= SCENE_INTERVAL_WHILE_LOCKED
                )
                if classifier is not None and scene_graph is not None and scene_due:
                    state.last_scene_at = time.monotonic()
                    if privacy_on and not speech_present:
                        # In Privacy Mode, classify FIRST (~10-20 ms) so mixed speech blocks external cloud upload!
                        cls_frame = await asyncio.to_thread(classifier.classify, raw, rate, channels)
                        speech_present = any(
                            d.group_id in ("speech", "whisper") and d.confidence >= 0.35
                            for d in cls_frame.detections
                        )
                        outcome = await recognizer.recognize_window(
                            raw, rate, channels, meta=meta, force=force, privacy_speech_present=speech_present
                        )
                    else:
                        outcome, cls_frame = await asyncio.gather(
                            recognizer.recognize_window(
                                raw, rate, channels, meta=meta, force=force, privacy_speech_present=speech_present
                            ),
                            asyncio.to_thread(classifier.classify, raw, rate, channels),
                        )
                else:
                    outcome = await recognizer.recognize_window(
                        raw, rate, channels, meta=meta, force=force, privacy_speech_present=speech_present
                    )
            else:
                res = await recognizer.recognize(raw, rate, channels)
                outcome = RecognitionOutcome(action="match", song=res) if res else RecognitionOutcome(action="searching")
        except Exception as err:
            log.exception("Unhandled recognition error on window #%d: %s", sequence, err)
            outcome = RecognitionOutcome(action="searching", reason="error")
        finally:
            slots.release()

        if revision != state.revision:
            # Paused or reset while recognizing: do not lock or record the old song.
            if hasattr(recognizer, "unlock"):
                recognizer.unlock(reason="stale window")
            outcome = RecognitionOutcome(action="searching", reason="stale")

        scene_updated = False
        if scene_graph is not None and cls_frame is not None and revision == state.revision:
            rescue_hint = (
                outcome.rescue_variant
                or (outcome.song.get("rescue_variant", "") if isinstance(outcome.song, dict) else "")
                or getattr(recognizer, "_locked_rescue_variant", "")
                or ""
            )
            has_vinyl = any(d.group_id == "vinyl" for d in cls_frame.detections)
            try:
                effects = await asyncio.to_thread(
                    analyze_audio_effects,
                    raw, rate, channels,
                    rescue_variant=rescue_hint,
                    has_vinyl=has_vinyl,
                )
            except Exception as err:
                log.debug("Effect analysis skipped: %s", err)
                effects = None
            if revision == state.revision:
                scene_graph.observe_audio(cls_frame, effects)
                if outcome.action == "layer" and outcome.layer is not None:
                    scene_graph.observe_shazam_ambient(outcome.layer)
                scene_updated = True

        now = time.monotonic()
        if timing:
            log.info(
                "Window #%d: queue %.1f ms, processing %.1f ms, action=%s (%s)",
                sequence,
                (started - queued_at) * 1000.0,
                (now - started) * 1000.0,
                outcome.action,
                outcome.reason,
            )

        entry = {**outcome.song, "time": captured_at.strftime("%H:%M:%S")} if outcome.song else None
        if entry is not None:
            entry.setdefault("layers", [])
            origin_now = getattr(state, "origin", None)
            if origin_now and not entry.get("origin"):
                entry["origin"] = dict(origin_now)
        if revision == state.revision and sequence > newest_shown:
            update_search_state(state, outcome)
            if outcome.action == "layer" and outcome.layer is not None:
                newest_shown = sequence
                changed_layer = scene_updated
                if state.current is not None and attach_layer(state.current, outcome.layer):
                    changed_layer = True
                if state.history and state.current and same_song(state.history[0], state.current):
                    if attach_layer(state.history[0], outcome.layer):
                        changed_layer = True
                if changed_layer:
                    log.info(
                        "[%s] + Accompaniment: %s - %s (under %s)",
                        captured_at.strftime("%H:%M:%S"),
                        outcome.layer["artist"], outcome.layer["title"],
                        state.current["title"] if state.current else "",
                    )
                    publish(state)
            elif outcome.action == "match" and entry is not None:
                newest_shown = sequence
                if state.current is not None:
                    if same_song(state.current, entry):
                        for lyr in state.current.get("layers") or []:
                            attach_layer(entry, lyr)
                    elif entry.get("kind", "music") == "music" and state.current.get("kind") == "ambient":
                        attach_layer(entry, state.current)
                        for lyr in state.current.get("layers") or []:
                            attach_layer(entry, lyr)
                state.current = entry
                if hasattr(state, "playback_state"):
                    state.playback_state = "playing"
                if hasattr(state, "notice"):
                    state.notice = ""
                publish(state)
            elif outcome.action == "locked_keep":
                newest_shown = sequence
                # This window can overtake the one that found the song (that one is still analysing the
                # scene and will be dropped as older), so the locked title is put on screen here.
                if entry is not None and (state.current is None or not same_song(state.current, entry)):
                    state.current = entry
                if hasattr(state, "playback_state"):
                    state.playback_state = "playing"
                # The title is on screen, so a postponed re-check needs no warning.
                if getattr(state, "notice", ""):
                    state.notice = ""
                publish(state)  # every time: a title can come into doubt with nothing else on screen changing
            else:
                newest_shown = sequence
                if outcome.track_changed:
                    state.current = None
                if hasattr(state, "playback_state"):
                    state.playback_state = "playing" if state.current is not None else "identifying"
                if hasattr(state, "notice"):
                    if outcome.reason == "offline":
                        state.notice = "Offline mode · searching local catalog only"
                    elif outcome.reason == "privacy_speech_skip":
                        state.notice = "Privacy Mode · аудио с речью не отправляется во внешние API"
                    else:
                        pause_left = getattr(recognizer, "shazam_retry_in", None)
                        state.notice = shazam_pause_notice(
                            state.notice, max(outcome.retry_in, pause_left() if pause_left else 0.0),
                        )
                publish(state)

        scan_id = (meta or {}).get("manual_scan_id") if isinstance(meta, dict) else None
        manual_baseline = (meta or {}).get("manual_baseline") if isinstance(meta, dict) else None
        if scan_id and scan_id == getattr(state, "manual_scan_seq", 0):
            if outcome.action == "match" and entry is not None:
                same_track = bool(manual_baseline and same_song(manual_baseline, entry))
                state.manual_scan = {
                    "id": scan_id,
                    "status": "confirmed_same" if same_track else "matched",
                    "title": entry.get("title", ""),
                    "artist": entry.get("artist", ""),
                    "message": "",
                }
            elif outcome.action == "locked_keep" and state.current is not None:
                state.manual_scan = {
                    "id": scan_id,
                    "status": "confirmed_same",
                    "title": state.current.get("title", ""),
                    "artist": state.current.get("artist", ""),
                    "message": "",
                }
            elif outcome.reason == "privacy_speech_skip":
                state.manual_scan = {
                    "id": scan_id,
                    "status": "blocked",
                    "title": "",
                    "artist": "",
                    "message": "Режим приватности: фрагмент с речью не отправлен в облако",
                }
            else:
                state.manual_scan = {
                    "id": scan_id,
                    "status": "no_match",
                    "title": "",
                    "artist": "",
                    "message": getattr(state, "notice", "") or "Совпадений не найдено — проверьте громкость или попробуйте «Последние 15с»",
                }
            publish(state)

        return entry if outcome.action == "match" else None

    async def schedule(tasks: asyncio.TaskGroup):
        sequence = 0
        while True:
            await slots.acquire()
            window = await windows.get()
            if has_rich_api:
                window = freshest_window(window, windows)
            if len(window) >= 8:
                revision, captured_at, queued_at, raw, rate, channels, meta, force = window[:8]
            elif len(window) == 7:
                revision, captured_at, queued_at, raw, rate, channels, meta = window
                force = False
            else:
                revision, captured_at, queued_at, raw, rate, channels = window[:6]
                meta, force = None, False
            task = tasks.create_task(
                lookup(sequence, revision, captured_at, queued_at, raw, rate, channels, meta, force)
            )
            await ordered.put((revision, task))
            sequence += 1

    async def status_ticker():
        last_sig = None
        while True:
            await asyncio.sleep(1.0)
            if not hasattr(recognizer, "engine_status"):
                continue
            status_map = recognizer.engine_status()
            shazam_cd = (status_map.get("shazam") or {}).get("retry_in", 0)
            sig = (shazam_cd, (status_map.get("smtc") or {}).get("state"), (status_map.get("local") or {}).get("cached"))
            if sig != last_sig:
                last_sig = sig
                if hasattr(state, "notice") and getattr(state, "playback_state", "") == "identifying":
                    shown = getattr(state, "notice", "")
                    if shown in ("", SHAZAM_PAUSE_NOTICE):  # another explanation stays as it is
                        state.notice = shazam_pause_notice(shown, shazam_cd)
                publish(state)

    history_revision = -1
    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(schedule(tasks))
        tasks.create_task(status_ticker())
        while True:
            revision, task = await ordered.get()
            entry = await task
            if entry is None:
                continue
            previous = state.history[0] if state.history else None
            if history_revision == revision and same_song(previous, entry):
                continue
            if _record_history(state, entry):
                history_revision = revision
                publish(state)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # .env and models are needed at once; a large music library is copied after the server is up.
    copy_old_library = adopt_legacy_install(Path(__file__).resolve().parent, defer_library=True)
    _load_dotenv()
    setup_logging()
    state = app.state
    state.current = None
    state.last_lookup = None
    state.manual_scan_seq = 0
    state.manual_scan = None
    state.history = []
    state.clients = set()
    state.viz_clients = set()
    state.status = "Starting audio capture…"
    state.playback_state = "waiting"
    state.notice = ""
    state.search_state = ""
    state.unmatched_attempts = 0
    state.revision = 0
    state.mode = os.getenv("HEARSHAPE_MODE", "auto").strip().lower()
    if state.mode not in ("auto", "audio_only"):
        state.mode = "auto"
    state.rescue_mode = os.getenv("HEARSHAPE_RESCUE", "auto").strip().lower()
    if state.rescue_mode not in ("auto", "slowed", "spedup", "noisy", "off"):
        state.rescue_mode = "auto"
    cache_dir = default_cache_dir(Path(__file__).resolve().parent)
    saved_prefs = load_app_prefs(cache_dir)
    state.privacy_mode = bool(saved_prefs["privacy_mode"])
    state.offline_mode = bool(saved_prefs["offline_mode"])
    state.privacy_forced_by_env = bool(saved_prefs.get("privacy_forced_by_env", False))
    state.offline_forced_by_env = bool(saved_prefs.get("offline_forced_by_env", False))
    state.app_lang = str(saved_prefs.get("app_lang", "ru"))
    state.ui_mode = str(saved_prefs.get("ui_mode", "standard"))
    state.setup_completed = bool(saved_prefs.get("setup_completed", False))
    state.online_covers = bool(saved_prefs.get("online_covers", True))
    state.online_lyrics = bool(saved_prefs.get("online_lyrics", True))
    state.online_previews = bool(saved_prefs.get("online_previews", True))
    state.allow_model_downloads = bool(saved_prefs.get("allow_model_downloads", False))
    state.whisper_device = str(saved_prefs.get("whisper_device", "auto"))
    state.library_dir = str(saved_prefs.get("library_dir", ""))
    state.library_status = {"indexing": False, "indexed": 0, "path": state.library_dir, "error": ""}
    state.listening_paused = False
    set_log_privacy_mode(state.privacy_mode)
    saved_dev = str(saved_prefs.get("device", "default") or "default")
    state.device = saved_dev if (saved_dev == "default" or saved_dev.isdigit()) else "default"
    if not state.setup_completed:
        state.offline_mode = True
        log.info("First-run profile detected (setup_completed=False): starting in local-only mode until user confirms in wizard")
    state.origin = None
    state.recognizer = None
    state.ui_credentials = {}
    state.catalog = None
    state.latest_window = None
    state.ring_buffer = RollingAudioBuffer()

    state.app_prefs_path = cache_dir / "app_prefs.json"
    state.history_prefs_path = cache_dir / "history_prefs.json"
    state.history_archive_path = cache_dir / "history_archive.json"
    state.collections_path = cache_dir / "collections.json"
    try:
        state.collections = load_collections(state.collections_path)
    except CollectionsUnreadable:
        state.collections = None  # read again on first use
    state.persist_history = bool(saved_prefs["persist_history"])
    if state.persist_history:
        saved_rows = read_history_archive(state.history_archive_path)
        state._archive_unread = saved_rows is None
        state.history = (saved_rows or [])[:200]
    if state.privacy_mode:
        # Logs and the archive may hold addresses from a run with privacy mode off.
        scrub_recent_logs()
        _persist_history_archive(state)
    state.visual_config_path = cache_dir / "visualizer.json"
    state.desktop_windows = DesktopWindows(cache_dir, HOST, PORT)
    import atexit
    atexit.register(state.desktop_windows.close_all)
    state.visual_config = await asyncio.to_thread(read_config, state.visual_config_path)
    state.visual_state = VisualStateEngine(state.visual_config["visual"])
    state.visual_config_lock = asyncio.Lock()
    if copy_old_library is not None:
        threading.Thread(target=_finish_library_copy, args=(state, copy_old_library),
                         name="hearshape-library-copy", daemon=True).start()
    state.visual_source = None
    state.visual_prior_track = None
    memory = SoundMemory(cache_dir / "sound_memory.json")
    state.scene_graph = AudioSceneGraph(memory=memory)
    state.classifier = AudioSceneClassifier()

    stop = threading.Event()
    device_changed = threading.Event()
    paused_event = threading.Event()
    state.listening_paused_event = paused_event
    state.loop = loop = asyncio.get_running_loop()
    smtc_tasks: set[asyncio.Task] = set()  # the loop keeps only weak references to tasks
    windows = asyncio.Queue(maxsize=PENDING_WINDOWS)
    next_backlog_log = 0.0

    silence_clear_handle = None
    SILENCE_CLEAR_GRACE = 2.0  # Hold recognized title through brief 3-5s quiet bridges so text never blinks out mid-song!

    def _apply_silence_clear():
        nonlocal silence_clear_handle
        silence_clear_handle = None
        if getattr(state, "listening_paused", False) or state.status == "Listening":
            return
        state.revision += 1
        state.current = None
        state.playback_state = "waiting"
        state.notice = ""
        state.search_state = ""
        state.unmatched_attempts = 0
        state.scene_graph.reset_on_silence()
        if getattr(state, "origin_watcher", None) is not None:
            state.origin_watcher.on_silence()
        if state.recognizer is not None:
            state.recognizer.on_silence()
        publish(state)

    def status_changed(status: str):
        nonlocal silence_clear_handle
        if getattr(state, "listening_paused", False):
            return
        if status == state.status:
            return
        log.debug("Capture status changed: %r -> %r", state.status, status)
        state.status = status
        if status == "Listening":
            if silence_clear_handle is not None:
                silence_clear_handle.cancel()
                silence_clear_handle = None
            if state.current is None:
                state.playback_state = "identifying"
            else:
                state.playback_state = "playing"
            publish(state)
        else:
            # If a song is currently locked, hold it for a short 2.0s grace period on "Waiting for audio…"
            # so a 3.2-5.0s quiet musical bridge/breakdown NEVER erases the title for 1-2s and re-recognizes!
            if status == "Waiting for audio…" and state.current is not None:
                if silence_clear_handle is not None:
                    silence_clear_handle.cancel()
                silence_clear_handle = loop.call_later(SILENCE_CLEAR_GRACE, _apply_silence_clear)
                return
            if silence_clear_handle is not None:
                silence_clear_handle.cancel()
                silence_clear_handle = None
            _apply_silence_clear()

    def offer_window(captured_at, raw, rate, channels, meta=None, force=False):
        nonlocal next_backlog_log
        if getattr(state, "listening_paused", False) and not force:
            return
        now_mono = time.monotonic()
        state.latest_window = (captured_at, now_mono, raw, rate, channels, meta or {})
        if windows.full():
            windows.get_nowait()
            if now_mono >= next_backlog_log:
                log.warning("Recognition backlog full; dropping oldest queued audio window")
                next_backlog_log = now_mono + 30
        windows.put_nowait((state.revision, captured_at, now_mono, raw, rate, channels, meta or {}, force))

    def set_listening_paused(paused: bool) -> bool:
        nonlocal silence_clear_handle
        target = bool(paused)
        if target == getattr(state, "listening_paused", False):
            return target
        if silence_clear_handle is not None:
            silence_clear_handle.cancel()
            silence_clear_handle = None
        state.listening_paused = target
        if target:
            paused_event.set()
            device_changed.set()
            state.revision += 1
            state.status = "Paused"
            state.playback_state = "paused"
            state.notice = ""
            state.scene_graph.reset_on_silence()
            if state.recognizer is not None:
                state.recognizer.on_silence()
            while not windows.empty():
                try:
                    windows.get_nowait()
                except asyncio.QueueEmpty:
                    break
            from viz_audio import silence_frame
            offer_viz(silence_frame())
            log.info("Listening paused by user — closing audio capture stream")
        else:
            paused_event.clear()
            state.revision += 1
            state.status = "Waiting for audio..."
            state.playback_state = "waiting"
            device_changed.set()
            log.info("Listening resumed by user — reopening audio capture stream")
        publish(state)
        return target

    state.set_listening_paused = set_listening_paused

    def request_immediate_scan():
        if state.latest_window is not None and state.status == "Listening":
            _, captured_mono, raw, rate, channels, meta = state.latest_window
            if time.monotonic() - captured_mono <= 4.5:
                state.manual_scan_seq = getattr(state, "manual_scan_seq", 0) + 1
                scan_id = state.manual_scan_seq
                baseline = dict(state.current) if isinstance(state.current, dict) else None
                state.manual_scan = {"id": scan_id, "status": "pending", "title": "", "artist": "", "message": ""}
                offer_window(
                    datetime.now(), raw, rate, channels,
                    {**meta, "boundary": True, "manual_scan_id": scan_id, "manual_baseline": baseline},
                    force=True,
                )
                return scan_id
        if state.recognizer is not None:
            state.recognizer.unlock(reason="manual_trigger")
        return 0

    async def handle_smtc_change():
        # Feed active browser media tab from Windows SMTC into AudioOriginWatcher!
        smtc_info = media_watcher.current_media() if media_watcher is not None else None
        if smtc_info is not None and getattr(state, "origin_watcher", None) is not None:
            state.origin_watcher.update_smtc_media(
                smtc_info.app_id or smtc_info.app_label,
                smtc_info.title,
                smtc_info.artist,
                smtc_info.status,
            )
        if state.recognizer is None or state.status != "Listening":
            return
        if state.mode == "auto":
            match = await state.recognizer.recognize_smtc_instant()
            if match:
                entry = {**match, "time": datetime.now().strftime("%H:%M:%S")}
                state.current = entry
                state.playback_state = "playing"
                state.notice = ""
                _record_history(state, entry)
                publish(state)
                return
        # If SMTC only changed to an unverified/ambiguous browser title, trigger audio re-verification
        # instead of immediately erasing the currently playing song mid-track!
        if smtc_info is not None and getattr(smtc_info, "is_dedicated_player", False):
            state.recognizer.unlock(reason="smtc_change")
            state.current = None
            state.playback_state = "identifying"
            publish(state)
        elif hasattr(state.recognizer, "mark_reverify"):
            state.recognizer.mark_reverify("smtc_change")

    state.request_immediate_scan = request_immediate_scan
    state.device_changed = device_changed

    def notify(callback, *args):
        if not stop.is_set():
            loop.call_soon_threadsafe(callback, *args)

    def on_smtc_change(info):
        if info is not None and getattr(state, "origin_watcher", None) is not None:
            state.origin_watcher.update_smtc_media(
                getattr(info, "app_id", "") or getattr(info, "app_label", ""),
                getattr(info, "title", ""),
                getattr(info, "artist", ""),
                getattr(info, "status", "Playing"),
            )

        def start():
            task = asyncio.create_task(handle_smtc_change())
            smtc_tasks.add(task)
            task.add_done_callback(smtc_tasks.discard)

        notify(start)

    def on_origin_change(origin_dict):
        def apply():
            # Kept out of the state (and so out of history) while private.
            state.origin = _redact_origin(origin_dict, bool(getattr(state, "privacy_mode", False)))
            if state.current is not None and origin_dict:
                cur_orig = state.current.get("origin") or {}
                if (
                    not cur_orig
                    or (cur_orig.get("process") == origin_dict.get("process") and origin_dict.get("url") and not cur_orig.get("url"))
                    or (not cur_orig.get("domain") and origin_dict.get("domain"))
                ):
                    state.current["origin"] = _redact_origin(dict(origin_dict), bool(getattr(state, "privacy_mode", False)))
            publish(state)
        if not stop.is_set():
            loop.call_soon_threadsafe(apply)

    def on_yamnet_ready():
        if state.classifier.reload_models():
            log.info("Upgraded live sound classifier to %s", state.classifier.backend_name)
            notify(publish, state)

    schedule_yamnet_download(
        on_ready=on_yamnet_ready,
        offline=bool(state.offline_mode),
        allow_auto=bool(state.allow_model_downloads),
    )

    smtc_enabled = os.getenv("HEARSHAPE_SMTC", "auto").strip().lower() != "off"
    media_watcher = WindowsMediaWatcher(stop, enabled=smtc_enabled, on_track_change=on_smtc_change)
    media_watcher.start()
    state.visual_media = media_watcher

    origin_enabled = os.getenv("HEARSHAPE_ORIGIN", "auto").strip().lower() != "off"
    origin_watcher = AudioOriginWatcher(
        stop,
        enabled=origin_enabled,
        get_device_name=current_device_name,
        on_change=on_origin_change,
    )
    origin_watcher.set_privacy_mode(state.privacy_mode)
    state.origin_watcher = origin_watcher
    origin_watcher.start()

    visual_cues = {}
    next_visual_cues = 0.0
    cue_source = None

    def offer_viz(viz_frame: dict):
        nonlocal visual_cues, next_visual_cues, cue_source
        source = viz_frame.pop("_source", None)
        now = time.monotonic()
        if source != cue_source:
            visual_cues = {}
            next_visual_cues = now + 6 if cue_source is not None else now
            cue_source = source
        if source != state.visual_source:
            state.visual_prior_track = state.current
            state.visual_source = source
        if now >= next_visual_cues:
            visual_cues = state.scene_graph.visual_cues(now, extended=True)
            next_visual_cues = now + .25
        if not viz_frame.get("silent"):
            viz_frame["scene"] = visual_cues
        vengine = getattr(state, "visual_state", None)
        if vengine is not None:
            src_key = _visual_source_key(state, source)
            viz_frame["visual_state"] = vengine.observe_audio(src_key, viz_frame, now)
        clients = getattr(state, "viz_clients", None)
        if not clients:
            return
        for q in list(clients):
            if q.full():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                q.put_nowait((viz_frame, source))
            except asyncio.QueueFull:
                pass

    def on_viz_thread(viz_frame: dict):
        if stop.is_set() or getattr(state, "listening_paused", False):
            return
        loop.call_soon_threadsafe(offer_viz, viz_frame)

    on_viz_thread.wanted = lambda: bool(state.viz_clients)

    def on_pcm_thread(raw: bytes, rate: int, channels: int):
        if getattr(state, "listening_paused", False):
            return
        state.ring_buffer.append_pcm(raw, rate, channels)

    capture = threading.Thread(
        target=capture_audio,
        args=(
            stop,
            lambda status: notify(status_changed, status),
            lambda *sample: notify(offer_window, *sample),
        ),
        kwargs={
            "get_device": lambda: state.device,
            "device_changed": device_changed,
            "on_viz": on_viz_thread,
            "on_pcm": on_pcm_thread,
            "paused_event": paused_event,
        },
        name="hearshape-capture",
        daemon=True,
    )
    worker = asyncio.create_task(supervise_recognition(state, stop, windows, media_watcher))
    capture.start()
    try:
        yield
    finally:
        stop.set()
        device_changed.set()
        worker.cancel()
        try:
            await worker
        except asyncio.CancelledError:
            pass
        finally:
            active_searches = getattr(state, "_active_melody_searches", None)
            if isinstance(active_searches, dict) and active_searches:
                pending_tasks = []
                for entry in list(active_searches.values()):
                    ev = entry.get("event")
                    if ev is not None:
                        ev.set()
                    task = entry.get("task")
                    if task is not None and not task.done():
                        task.cancel()
                        pending_tasks.append(task)
                if pending_tasks:
                    await asyncio.gather(*pending_tasks, return_exceptions=True)
                active_searches.clear()
            if getattr(state, "desktop_windows", None) is not None:
                await asyncio.to_thread(state.desktop_windows.close_all)
            if getattr(state, "recognizer", None) is not None and hasattr(state.recognizer, "close"):
                await asyncio.to_thread(state.recognizer.close)
            await asyncio.to_thread(state.classifier.close)
            await asyncio.to_thread(origin_watcher.stop)
            await asyncio.to_thread(media_watcher.stop)
            await asyncio.to_thread(capture.join, 2)
            close_session_log()


class BodyLimitMiddleware:
    """Refuse a request by its declared size, before any handler reads the body into memory."""

    def __init__(self, app, max_bytes: int):
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope.get("method") not in ("GET", "HEAD", "OPTIONS"):
            headers = dict(scope.get("headers") or [])
            declared = headers.get(b"content-length")
            if declared is None and b"transfer-encoding" in headers:
                # A body of unknown length could not be bounded here; the interface never sends one.
                await JSONResponse({"message": "Content-Length required"}, status_code=411)(scope, receive, send)
                return
            if declared is not None and (not declared.isdigit() or int(declared) > self.max_bytes):
                await JSONResponse({"message": "Request body too large"}, status_code=413)(scope, receive, send)
                return
        await self.app(scope, receive, send)


class ApiHeadersMiddleware:
    """Add no-sniff, no-store and same-origin resource headers to /api/ answers that do not set their own."""

    # The browser extension reads these from its own origin.
    _EXTENSION_PATHS = ("/api/companion/", "/api/browser-tab")

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "") if scope["type"] == "http" else ""
        if not path.startswith("/api/"):
            await self.app(scope, receive, send)
            return
        extra = [(b"x-content-type-options", b"nosniff"), (b"cache-control", b"no-store")]
        if not path.startswith(self._EXTENSION_PATHS):
            extra.append((b"cross-origin-resource-policy", b"same-origin"))

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers") or [])
                present = {name.lower() for name, _ in headers}
                headers += [(name, value) for name, value in extra if name not in present]
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
# Multipart framing adds a little to the largest allowed audio upload.
app.add_middleware(BodyLimitMiddleware, max_bytes=MAX_UPLOAD_BYTES + 1024 * 1024)
app.add_middleware(ApiHeadersMiddleware)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(LOCAL_HOSTS), www_redirect=False)


STATIC_DIR = Path(__file__).with_name("static")
HTML_PAGE, SCRIPT, SCRIPT_HASH, BROWSER_HEADERS = load_web_ui(STATIC_DIR, host=HOST, port=PORT)
app.include_router(build_visual_router(STATIC_DIR, BROWSER_HEADERS))
app.include_router(build_melody_router(max_upload_bytes=MAX_UPLOAD_BYTES))


@app.get("/")
async def get_page(request: Request):
    if not is_local_host(request):
        return JSONResponse({"message": "Forbidden"}, status_code=403)
    sid, ui_token = issue_ui_session(app.state, request)
    page = HTML_PAGE.replace(
        '<meta charset="UTF-8">',
        f'<meta charset="UTF-8">\n<meta name="hearshape-ui-token" content="{ui_token}">',
        1,
    )
    local_only = effective_offline(app.state)
    headers = csp_headers_for_mode(
        BROWSER_HEADERS,
        offline_mode=local_only or not bool(getattr(app.state, "online_covers", True)),
    )
    resp = HTMLResponse(page, headers=headers)
    resp.set_cookie(
        key=UI_SESSION_COOKIE,
        value=sid,
        httponly=True,
        samesite="strict",
        path="/",
    )
    return resp


@app.get("/api/devices")
async def get_devices(request: Request):
    if not is_local_host(request):
        return JSONResponse({"message": "Forbidden"}, status_code=403)
    devices = await asyncio.to_thread(list_audio_devices)
    return {"devices": devices, "current": getattr(app.state, "device", "default")}


@app.get("/api/devices/diagnose")
async def get_devices_diagnose(request: Request):
    if not is_local_host(request):
        return JSONResponse({"message": "Forbidden"}, status_code=403)
    ring_buf = getattr(app.state, "ring_buffer", None)
    recent_sec = ring_buf.available_seconds() if ring_buf is not None else 0.0
    diag = await asyncio.to_thread(
        diagnose_audio_devices,
        selected_id=str(getattr(app.state, "device", "default") or "default"),
        status=str(getattr(app.state, "status", "") or ""),
        playback_state=str(getattr(app.state, "playback_state", "waiting") or "waiting"),
        recent_seconds=recent_sec,
    )
    return JSONResponse(diag, headers={"Cache-Control": "no-store"})


@app.post("/api/models/yamnet")
async def manage_yamnet_model(request: Request):
    if not is_same_origin(request):
        return JSONResponse({"message": "Forbidden"}, status_code=403)
    try:
        payload = await request.json()
    except ValueError:
        return JSONResponse({"message": "Invalid JSON"}, status_code=400)
    if not isinstance(payload, dict):
        return JSONResponse({"message": "Expected JSON object"}, status_code=400)
    action = str(payload.get("action") or "").strip().lower()
    if action == "cancel":
        cancelled = cancel_yamnet_download()
        publish(app.state)
        return {"ok": True, "cancelled": cancelled, "models": model_status()}
    if action == "download":
        if effective_offline(app.state):
            return JSONResponse(
                {"ok": False, "message": "Загрузка моделей недоступна в локальном режиме", "models": model_status()},
                status_code=409,
            )
        app.state.allow_model_downloads = True
        _save_app_prefs(app.state)
        classifier = getattr(app.state, "classifier", None)

        def _on_ready():
            if classifier is not None and classifier.reload_models():
                log.info("Upgraded live sound classifier to %s", classifier.backend_name)
            publish_from_thread(app.state)

        started = schedule_yamnet_download(on_ready=_on_ready, offline=False, allow_auto=True)
        publish(app.state)
        return {"ok": True, "started": started, "models": model_status()}
    return JSONResponse({"message": "Unknown model action"}, status_code=400)


async def _finish_gpu_setup(state) -> None:
    """Show the download progress, then try the card once so the settings can say how it went."""
    while gpu_pack_status()["downloading"]:
        publish(state)
        await asyncio.sleep(1.0)
    recognizer = getattr(state, "recognizer", None)
    applied = None
    # The choice may be changed again while the card is being tried.
    while hasattr(recognizer, "apply_whisper_device") and applied != recognizer.whisper_device:
        applied = recognizer.whisper_device
        check = asyncio.ensure_future(asyncio.to_thread(recognizer.apply_whisper_device))
        while not check.done():
            await asyncio.wait({check}, timeout=1.0)
            publish(state)
        if not check.cancelled() and check.exception() is not None:
            log.warning("Could not try the graphics card: %s", check.exception())
    publish(state)


def _apply_privacy_mode(state, enabled: bool) -> None:
    """Switch privacy mode everywhere and drop private values already held in memory, logs and the archive."""
    was_private = bool(getattr(state, "privacy_mode", False))
    state.privacy_mode = bool(enabled)
    set_log_privacy_mode(state.privacy_mode)
    recognizer = getattr(state, "recognizer", None)
    if recognizer is not None:
        recognizer.set_privacy_mode(state.privacy_mode)
    if getattr(state, "origin_watcher", None) is not None:
        state.origin_watcher.set_privacy_mode(state.privacy_mode)
    apply_privacy_to_origins(state)
    if state.privacy_mode and not was_private:
        scrub_recent_logs()
        _persist_history_archive(state)


def _start_gpu_setup(state) -> None:
    running = getattr(state, "gpu_setup_task", None)
    if running is None or running.done():
        state.gpu_setup_task = asyncio.create_task(_finish_gpu_setup(state))


@app.post("/api/models/gpu")
async def manage_gpu_pack(request: Request):
    if not is_same_origin(request):
        return JSONResponse({"message": "Forbidden"}, status_code=403)
    try:
        payload = await request.json()
    except ValueError:
        return JSONResponse({"message": "Invalid JSON"}, status_code=400)
    action = str(payload.get("action") or "") if isinstance(payload, dict) else ""
    if action == "cancel":
        cancel_gpu_pack_download()
        return {"ok": True}
    if action != "download":
        return JSONResponse({"message": "Unknown model action"}, status_code=400)
    if effective_offline(app.state):
        return JSONResponse(
            {"ok": False, "message": "Загрузка моделей недоступна в локальном режиме"}, status_code=409,
        )
    app.state.whisper_device = "auto"
    _save_app_prefs(app.state)
    recognizer = getattr(app.state, "recognizer", None)
    if recognizer is not None:
        recognizer.whisper_device = "auto"
    started = schedule_gpu_pack_download()
    _start_gpu_setup(app.state)
    publish(app.state)
    return {"ok": True, "started": started}


def _pick_folder_native(initial_dir: str = "") -> tuple[str | None, bool]:
    """Open an OS-native folder selection dialog; returns (selected_path_or_empty, supported)."""
    try:
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        try:
            root.attributes("-topmost", True)
        except Exception:
            pass
        kwargs = {}
        if initial_dir and Path(initial_dir).is_dir():
            kwargs["initialdir"] = initial_dir
        chosen = filedialog.askdirectory(parent=root, **kwargs)
        root.destroy()
        return (str(chosen).strip() if chosen else ""), True
    except Exception:
        pass
    if os.name == "nt":
        try:
            import subprocess
            ps = (
                "Add-Type -AssemblyName System.Windows.Forms; "
                "$d = New-Object System.Windows.Forms.FolderBrowserDialog; "
                "$d.ShowNewFolderButton = $false; "
                "if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $d.SelectedPath }"
            )
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-STA", "-Command", ps],
                capture_output=True, text=True, timeout=120, check=False,
            )
            if proc.returncode == 0:
                return proc.stdout.strip(), True
        except Exception:
            pass
    return None, False


@app.post("/api/library/pick-folder")
async def pick_library_folder(request: Request):
    if not is_same_origin(request):
        return JSONResponse({"message": "Forbidden"}, status_code=403)
    initial = str(getattr(app.state, "library_dir", "") or "").strip()
    selected, supported = await asyncio.to_thread(_pick_folder_native, initial)
    if not supported:
        return JSONResponse(
            {"ok": False, "supported": False, "path": "", "message": "System folder picker is unavailable in this environment"},
            status_code=501,
        )
    if not selected:
        return {"ok": True, "supported": True, "cancelled": True, "path": ""}
    return {"ok": True, "supported": True, "cancelled": False, "path": selected}


@app.post("/api/library/index")
async def index_local_library(request: Request):
    if not is_same_origin(request):
        return JSONResponse({"message": "Forbidden"}, status_code=403)
    try:
        payload = await request.json()
    except ValueError:
        return JSONResponse({"message": "Invalid JSON"}, status_code=400)
    if not isinstance(payload, dict):
        return JSONResponse({"message": "Expected JSON object"}, status_code=400)
    raw_path = str(payload.get("path") or "").strip()
    if not raw_path:
        return JSONResponse({"message": "Укажите путь к папке с музыкой"}, status_code=400)
    folder = Path(raw_path).expanduser()
    if not folder.is_dir():
        return JSONResponse({"message": "Папка не найдена"}, status_code=400)
    app.state.library_dir = str(folder)
    app.state.library_status = {"indexing": True, "indexed": 0, "path": str(folder), "error": ""}
    _save_app_prefs(app.state)
    publish(app.state)

    app.state.library_scan_seq = scan = getattr(app.state, "library_scan_seq", 0) + 1
    threading.Thread(target=_scan_library, args=(app.state, folder, scan),
                     name="hearshape-library-scan", daemon=True).start()
    return {"ok": True, "library_status": app.state.library_status}


@app.post("/api/providers/test")
async def test_provider(request: Request):
    if not is_same_origin(request):
        return JSONResponse({"message": "Forbidden"}, status_code=403)
    try:
        payload = await request.json()
    except ValueError:
        return JSONResponse({"message": "Invalid JSON"}, status_code=400)
    if not isinstance(payload, dict):
        return JSONResponse({"message": "Expected JSON object"}, status_code=400)
    provider = str(payload.get("provider") or "").strip().lower()
    if provider not in ("shazam", "audd", "acrcloud", "acoustid", "audiotag"):
        return JSONResponse({"message": "Unknown provider"}, status_code=400)
    if effective_offline(app.state):
        return {"provider": provider, "status": "offline", "ok": False, "check_scope": "local_config", "reason": "offline"}
    rec = getattr(app.state, "recognizer", None)
    creds = rec.credentials_status() if (rec is not None and hasattr(rec, "credentials_status")) else {}
    if provider == "shazam":
        engines = rec.engine_status() if (rec is not None and hasattr(rec, "engine_status")) else {}
        cd = int((engines.get("shazam") or {}).get("retry_in") or 0)
        return {
            "provider": "shazam",
            "status": "ready" if cd == 0 else "error",
            "ok": cd == 0,
            "retry_in": cd,
            "check_scope": "local_config",
            "reason": "configured" if cd == 0 else "cooldown",
        }
    if provider == "acrcloud":
        configured = bool(creds.get("acrcloud"))
        host_val = str(creds.get("acr_host") or "")
        if not configured:
            return {"provider": provider, "status": "not_connected", "ok": False, "check_scope": "local_config", "reason": "not_connected"}
        valid_host = "." in host_val and not host_val.startswith("http")
        return {
            "provider": provider,
            "status": "ready" if valid_host else "error",
            "ok": valid_host,
            "check_scope": "local_config",
            "reason": "configured" if valid_host else "invalid_host",
        }
    if provider == "acoustid":
        import shutil
        configured = bool(creds.get("acoustid"))
        if not configured:
            return {"provider": provider, "status": "not_connected", "ok": False, "check_scope": "local_config", "reason": "not_connected"}
        has_fpcalc = bool(shutil.which("fpcalc"))
        return {
            "provider": provider,
            "status": "ready" if has_fpcalc else "error",
            "ok": has_fpcalc,
            "fpcalc": has_fpcalc,
            "check_scope": "local_config",
            "reason": "configured" if has_fpcalc else "missing_fpcalc",
        }
    configured = bool(creds.get(provider))
    return {
        "provider": provider,
        "status": "ready" if configured else "not_connected",
        "ok": configured,
        "check_scope": "local_config",
        "reason": "configured" if configured else "not_connected",
    }


@app.get("/api/debug/report")
async def get_debug_report(request: Request):
    if not is_local_host(request):
        return JSONResponse({"message": "Forbidden"}, status_code=403)
    report = await asyncio.to_thread(build_sanitized_diagnostic_report, app.state)
    body = json.dumps(report, ensure_ascii=False, indent=2).encode("utf-8")
    return Response(
        content=body,
        media_type="application/json; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="hearshape-diagnostic-report.json"',
            "Cache-Control": "no-store",
        },
    )


@app.get("/api/scene")
async def get_scene(request: Request):
    if not is_local_host(request):
        return JSONResponse({"message": "Forbidden"}, status_code=403)
    snap = _snapshot_payload(app.state)
    return {"scene": snap.get("scene"), "scene_settings": snap.get("scene_settings")}


@app.get("/api/models")
async def get_models(request: Request):
    if not is_local_host(request):
        return JSONResponse({"message": "Forbidden"}, status_code=403)
    classifier = getattr(app.state, "classifier", None)
    return classifier.status() if classifier is not None else {"backend": "Acoustic DSP", "yamnet_ready": False}


@app.get("/api/debug/logs")
async def get_debug_logs(request: Request, limit: int = 120, level: str | None = None):
    if not is_local_host(request):
        return JSONResponse({"message": "Forbidden"}, status_code=403)
    bounded = max(1, min(limit, 400))
    return {
        "session_id": get_session_id(),
        "logs": get_recent_logs(limit=bounded, level=level),
        "log_file": get_log_file_path(),
        "master_log_file": get_master_log_path(),
        "sessions": list_recent_session_logs(limit=10),
    }


@app.get("/api/companion/hello")
async def companion_hello(request: Request):
    """Lets the browser extension check that this port is HearShape before it sends a tab address."""
    if not is_local_host(request):
        return JSONResponse({"message": "Forbidden"}, status_code=403)
    return JSONResponse({"app": "HearShape"}, headers={"Cache-Control": "no-store"})


@app.post("/api/browser-tab")
async def post_browser_tab(request: Request):
    if not is_extension_or_same_origin(request):
        return JSONResponse({"message": "Forbidden"}, status_code=403)
    if getattr(app.state, "privacy_mode", False):
        return {"accepted": False, "reason": "privacy_mode"}
    try:
        payload = await request.json()
    except ValueError:
        return JSONResponse({"message": "Invalid JSON"}, status_code=400)
    if not isinstance(payload, dict):
        return JSONResponse({"message": "Expected JSON object"}, status_code=400)

    watcher = getattr(app.state, "origin_watcher", None)
    if watcher is None:
        return {"accepted": False, "reason": "origin_watcher_inactive"}
    updated = watcher.update_browser_tab(payload)
    if updated is not None:
        app.state.origin = updated.to_dict()
        publish(app.state)
    return {"accepted": True, "origin": updated.to_dict() if updated else None}


@app.get("/api/upload-formats")
async def get_upload_formats(request: Request):
    if not is_local_host(request):
        return JSONResponse({"message": "Forbidden"}, status_code=403)
    return supported_upload_formats()


@app.post("/api/identify-now")
async def identify_now(request: Request):
    if not is_same_origin(request):
        return JSONResponse({"message": "Forbidden"}, status_code=403)
    trigger = getattr(app.state, "request_immediate_scan", None)
    scan_result = trigger() if trigger else 0
    queued = bool(scan_result)
    scan_id = int(scan_result) if isinstance(scan_result, int) and not isinstance(scan_result, bool) else 0
    if queued:
        reason = "queued"
    elif getattr(app.state, "recognizer", None) is None:
        reason = "starting"
    else:
        reason = "no_audio"
    payload = {"queued": queued, "reason": reason}
    if queued and scan_id > 0:
        payload["scan_id"] = scan_id
    return payload


@app.post("/api/lookup/clear")
async def clear_lookup_result(request: Request):
    if not is_same_origin(request):
        return JSONResponse({"message": "Forbidden"}, status_code=403)
    app.state.last_lookup = None
    publish(app.state)
    return {"cleared": True}


@app.post("/api/scene/correct")
async def scene_correct(request: Request):
    """Self-learning corrections: mute/unmute sound groups, set alias, forget wrong cached track, or clear cache."""
    if not is_same_origin(request):
        return JSONResponse({"message": "Forbidden"}, status_code=403)
    try:
        payload = await request.json()
    except ValueError:
        return JSONResponse({"message": "Invalid JSON"}, status_code=400)
    if not isinstance(payload, dict):
        return JSONResponse({"message": "Expected JSON object"}, status_code=400)

    action = str(payload.get("action") or "").strip().lower()
    scene_graph = getattr(app.state, "scene_graph", None)
    catalog = getattr(app.state, "catalog", None)
    recognizer = getattr(app.state, "recognizer", None)

    if action == "mute_group" and scene_graph is not None:
        scope = str(payload.get("scope") or "both").strip().lower()
        duration = str(payload.get("duration") or "always").strip().lower()
        ok = scene_graph.memory.mute_group(
            str(payload.get("group_id") or ""),
            bool(payload.get("muted", True)),
            scope=scope,
            duration=duration,
        )
        publish(app.state)
        return {"ok": ok, "memory": scene_graph.memory.to_dict()}

    if action == "restore_group" and scene_graph is not None:
        scope = str(payload.get("scope") or "both").strip().lower()
        ok = scene_graph.memory.restore_group(str(payload.get("group_id") or ""), scope=scope)
        publish(app.state)
        return {"ok": ok, "memory": scene_graph.memory.to_dict()}

    if action == "unmute_all" and scene_graph is not None:
        scene_graph.memory.restore_all()
        publish(app.state)
        return {"ok": True, "memory": scene_graph.memory.to_dict()}

    if action == "alias_group" and scene_graph is not None:
        ok = scene_graph.memory.set_alias(str(payload.get("group_id") or ""), str(payload.get("label") or ""))
        publish(app.state)
        return {"ok": ok, "memory": scene_graph.memory.to_dict()}

    if action == "forget_track":
        title = str(payload.get("title") or "")
        artist = str(payload.get("artist") or "")
        removed = await asyncio.to_thread(catalog.remove_track, title, artist) if catalog is not None else False
        if recognizer is not None:
            recognizer.unlock(reason="user_correction")
        if app.state.current and same_song(app.state.current, {"title": title, "artist": artist}):
            app.state.current = None
            app.state.playback_state = "identifying"
        publish(app.state)
        return {"ok": True, "removed_from_cache": removed}

    if action == "clear_cache":
        cleared = await asyncio.to_thread(catalog.clear_learned) if catalog is not None else 0
        publish(app.state)
        return {"ok": True, "cleared": cleared}

    return JSONResponse({"message": "Unknown correction action"}, status_code=400)


@app.post("/api/config")
async def update_config(request: Request):
    if not is_same_origin(request):
        return JSONResponse({"message": "Forbidden"}, status_code=403)
    try:
        payload = await request.json()
    except ValueError:
        return JSONResponse({"message": "Invalid JSON"}, status_code=400)
    if not isinstance(payload, dict):
        return JSONResponse({"message": "Expected JSON object"}, status_code=400)

    state = app.state
    recognizer = getattr(state, "recognizer", None)
    mode = payload.get("mode")
    if mode in ("auto", "audio_only"):
        state.mode = mode
        if recognizer is not None:
            recognizer.set_mode(mode)
    rescue_mode = payload.get("rescue_mode")
    if rescue_mode in ("auto", "slowed", "spedup", "noisy", "off"):
        state.rescue_mode = rescue_mode
        if recognizer is not None:
            recognizer.set_rescue_mode(rescue_mode)
    prefs_changed = False
    if payload.get("whisper_device") in ("auto", "cpu"):
        state.whisper_device = payload["whisper_device"]
        prefs_changed = True
        if recognizer is not None:
            recognizer.whisper_device = state.whisper_device
            _start_gpu_setup(state)
    device = payload.get("device")
    if isinstance(device, str) and (device == "default" or device.isdigit()):
        if device != getattr(state, "device", "default"):
            state.device = device
            state.visual_source = None
            state.visual_prior_track = getattr(state, "current", None)
            drop_captured_audio(state)
            if hasattr(state, "device_changed"):
                state.device_changed.set()
            log.info("Switched audio capture device to %s", device)
            prefs_changed = True
    privacy_forced = bool(getattr(state, "privacy_forced_by_env", False))
    offline_forced = bool(getattr(state, "offline_forced_by_env", False))
    if "privacy_mode" in payload:
        desired_priv = bool(payload["privacy_mode"])
        _apply_privacy_mode(state, True if privacy_forced else desired_priv)
        if not privacy_forced:
            prefs_changed = True
    if "setup_completed" in payload:
        state.setup_completed = bool(payload["setup_completed"])
        prefs_changed = True
    if "offline_mode" in payload:
        desired_off = bool(payload["offline_mode"])
        state.offline_mode = True if offline_forced else desired_off
        if not offline_forced:
            prefs_changed = True
    if ("offline_mode" in payload or "setup_completed" in payload) and recognizer is not None and hasattr(recognizer, "set_offline"):
        recognizer.set_offline(effective_offline(state))
    if "listening_paused" in payload:
        setter = getattr(state, "set_listening_paused", None)
        if setter is not None:
            setter(bool(payload["listening_paused"]))
        else:
            state.listening_paused = bool(payload["listening_paused"])
    if "persist_history" in payload:
        set_persist_history(state, payload["persist_history"])
        prefs_changed = True
        if state.persist_history:
            _persist_history_archive(state)
    if payload.get("app_lang") in SUPPORTED_APP_LANGS:
        state.app_lang = str(payload["app_lang"])
        prefs_changed = True
    if payload.get("ui_mode") in SUPPORTED_UI_MODES:
        state.ui_mode = str(payload["ui_mode"])
        prefs_changed = True
    online_opts_changed = False
    for opt_key in ("online_covers", "online_lyrics", "online_previews"):
        if opt_key in payload:
            setattr(state, opt_key, bool(payload[opt_key]))
            prefs_changed = True
            online_opts_changed = True
    if online_opts_changed and recognizer is not None and hasattr(recognizer, "set_online_options"):
        recognizer.set_online_options(
            covers=bool(getattr(state, "online_covers", True)),
            lyrics=bool(getattr(state, "online_lyrics", True)),
            previews=bool(getattr(state, "online_previews", True)),
        )
    if "allow_model_downloads" in payload:
        state.allow_model_downloads = bool(payload["allow_model_downloads"])
        prefs_changed = True
    if isinstance(payload.get("library_dir"), str):
        state.library_dir = payload["library_dir"].strip()[:360]
        prefs_changed = True
    prefs_saved = _save_app_prefs(state) if prefs_changed else True
    scene_graph = getattr(state, "scene_graph", None)
    if scene_graph is not None and any(k in payload for k in ("sensitivity", "dedupe_events", "group_sounds")):
        scene_graph.configure(
            sensitivity=payload.get("sensitivity"),
            dedupe_events=payload.get("dedupe_events"),
            group_sounds=payload.get("group_sounds"),
        )
    credentials = payload.get("credentials")
    if isinstance(credentials, dict):
        state.ui_credentials = {**getattr(state, "ui_credentials", {}), **credentials}
        if recognizer is not None:
            recognizer.update_credentials(credentials)
    publish(state)
    return {
        # False: the change works now but was not written, so a restart brings the old value back.
        "prefs_saved": prefs_saved,
        "mode": getattr(state, "mode", "auto"),
        "rescue_mode": getattr(state, "rescue_mode", "auto"),
        "device": getattr(state, "device", "default"),
        "active_device": current_device_info(),
        "privacy_mode": bool(getattr(state, "privacy_mode", False)),
        "offline_mode": bool(getattr(state, "offline_mode", False)),
        "privacy_forced_by_env": bool(getattr(state, "privacy_forced_by_env", False)),
        "offline_forced_by_env": bool(getattr(state, "offline_forced_by_env", False)),
        "listening_paused": bool(getattr(state, "listening_paused", False)),
        "persist_history": bool(getattr(state, "persist_history", False)),
        "app_lang": str(getattr(state, "app_lang", "ru") or "ru"),
        "ui_mode": str(getattr(state, "ui_mode", "standard") or "standard"),
        "setup_completed": bool(getattr(state, "setup_completed", False)),
        "online_covers": bool(getattr(state, "online_covers", True)),
        "online_lyrics": bool(getattr(state, "online_lyrics", True)),
        "online_previews": bool(getattr(state, "online_previews", True)),
        "allow_model_downloads": bool(getattr(state, "allow_model_downloads", False)),
        "library_dir": str(getattr(state, "library_dir", "") or ""),
        "library_status": dict(getattr(state, "library_status", None) or {}),
        "has_saved_archive": _has_history_archive(state),
        "scene_settings": scene_graph.settings() if scene_graph is not None else {},
        "credentials_status": recognizer.credentials_status() if (recognizer is not None and hasattr(recognizer, "credentials_status")) else {},
    }


SETTINGS_BUNDLE_SECTIONS = (
    "visual",
    "effects",
    "overlay",
    "themes",
    "presets",
    "widget",
    "app_prefs",
    "collections",
)


@app.get("/api/settings/export")
async def export_settings_bundle(request: Request, parts: str = ""):
    if not is_local_host(request):
        return JSONResponse({"message": "Forbidden"}, status_code=403)
    state = app.state
    requested = [p.strip().lower() for p in str(parts or "").split(",") if p.strip()]
    wanted = [p for p in requested if p in SETTINGS_BUNDLE_SECTIONS] or list(SETTINGS_BUNDLE_SECTIONS)
    cfg = state.visual_config or {}
    vis_full = dict(cfg.get("visual") or {})
    bundle: dict = {
        "schema": "hearshape-settings-bundle/v1",
        "exported_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "parts": wanted,
        "sections": {},
    }
    if "visual" in wanted:
        bundle["sections"]["visual"] = {k: v for k, v in vis_full.items() if k != "effectLayers"}
    if "effects" in wanted:
        bundle["sections"]["effects"] = dict(vis_full.get("effectLayers") or {})
    if "overlay" in wanted:
        ov = dict(cfg.get("overlay") or {})
        for pk in ("musicDevice", "musicDeviceName"):
            ov.pop(pk, None)
        bundle["sections"]["overlay"] = ov
    if "themes" in wanted:
        bundle["sections"]["themes"] = {
            k: {tk: tv for tk, tv in (v or {}).items() if tk not in ("enabled", "musicOnly", "musicDevice", "musicDeviceName")}
            for k, v in (cfg.get("themes") or {}).items()
            if isinstance(v, dict)
        }
    if "presets" in wanted:
        bundle["sections"]["presets"] = dict(cfg.get("presets") or {})
    if "widget" in wanted:
        w = dict(cfg.get("widget") or {})
        for pk in ("x", "y", "monitor"):
            w.pop(pk, None)
        bundle["sections"]["widget"] = w
    if "app_prefs" in wanted:
        scene_graph = getattr(state, "scene_graph", None)
        bundle["sections"]["app_prefs"] = {
            "app_lang": str(getattr(state, "app_lang", "ru") or "ru"),
            "ui_mode": str(getattr(state, "ui_mode", "standard") or "standard"),
            "privacy_mode": bool(getattr(state, "privacy_mode", False)),
            "offline_mode": bool(getattr(state, "offline_mode", False)),
            "persist_history": bool(getattr(state, "persist_history", False)),
            "online_covers": bool(getattr(state, "online_covers", True)),
            "online_lyrics": bool(getattr(state, "online_lyrics", True)),
            "online_previews": bool(getattr(state, "online_previews", True)),
            "mode": str(getattr(state, "mode", "auto") or "auto"),
            "rescue_mode": str(getattr(state, "rescue_mode", "auto") or "auto"),
            "scene_settings": scene_graph.settings() if scene_graph is not None else {},
        }
    if "collections" in wanted:
        cols = getattr(state, "collections", None)
        if not isinstance(cols, dict):
            cols = load_collections(getattr(state, "collections_path", None))
        bundle["sections"]["collections"] = cols
    body = json.dumps(bundle, ensure_ascii=False, indent=2).encode("utf-8")
    stamp = datetime.now().strftime("%Y%m%d")
    return Response(
        content=body,
        media_type="application/json; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="hearshape-settings-{stamp}.json"',
            "Cache-Control": "no-store",
        },
    )


def _merge_collections(state, incoming_cols: dict) -> dict[str, list[dict]]:
    cur_cols = getattr(state, "collections", None)
    if not isinstance(cur_cols, dict):
        cur_cols = load_collections(getattr(state, "collections_path", None))
    prepared_collections = {k: list(v) for k, v in cur_cols.items() if isinstance(k, str) and isinstance(v, list)}
    for cname, items in incoming_cols.items():
        clean_name = cname.strip()[:48]
        if not clean_name:
            continue
        if clean_name not in prepared_collections:
            if len(prepared_collections) >= 24:
                raise ValueError("Подборок получится больше 24 — удалите лишние и повторите импорт")
            prepared_collections[clean_name] = []
        existing_keys = {_collection_entry_key(r) for r in prepared_collections[clean_name]}
        for tr_item in items:
            if not str(tr_item.get("title") or "").strip():
                continue
            entry = _collection_entry_from_track(tr_item)
            ekey = _collection_entry_key(entry)
            if ekey not in existing_keys:
                prepared_collections[clean_name].append(entry)
                existing_keys.add(ekey)
        if len(prepared_collections[clean_name]) > 500:
            raise ValueError(f"В подборке «{clean_name}» получится больше 500 треков — удалите лишние и повторите импорт")
    return prepared_collections


@app.post("/api/settings/import")
async def import_settings_bundle(request: Request):
    if not is_same_origin(request):
        return JSONResponse({"message": "Forbidden"}, status_code=403)
    raw = await request.body()
    if len(raw) > 2 * 1024 * 1024:
        return JSONResponse({"message": "Settings file too large"}, status_code=413)
    try:
        payload = json.loads(raw)
    except (ValueError, UnicodeError):
        return JSONResponse({"message": "Invalid JSON"}, status_code=400)
    bundle = payload.get("bundle") if isinstance(payload, dict) else None
    if not isinstance(bundle, dict) and isinstance(payload, dict):
        bundle = payload.get("data")
    if not isinstance(bundle, dict):
        return JSONResponse({"message": "Expected {\"bundle\": {...}}"}, status_code=400)
    schema = current_schema(bundle.get("schema"))
    if schema == "hearshape-theme-bundle/v1":
        # Backwards-compatible mapping from theme bundle -> settings sections
        sections: dict = {}
        if isinstance(bundle.get("visual"), dict):
            sections["visual"] = bundle["visual"]
        if isinstance(bundle.get("effectLayers"), dict):
            sections["effects"] = bundle["effectLayers"]
        if isinstance(bundle.get("theme"), dict):
            sections["overlay"] = bundle["theme"]
    elif schema == "hearshape-settings-bundle/v1" and isinstance(bundle.get("sections"), dict):
        sections = bundle["sections"]
    else:
        return JSONResponse({"message": "Unsupported settings file format"}, status_code=400)

    available = [k for k in SETTINGS_BUNDLE_SECTIONS if isinstance(sections.get(k), dict)]
    if not available:
        return JSONResponse({"message": "No importable settings sections found in file"}, status_code=400)

    counts = {
        "themes": len(sections.get("themes") or {}) if "themes" in available else 0,
        "presets": len(sections.get("presets") or {}) if "presets" in available else 0,
        "effects": len(sections.get("effects") or {}) if "effects" in available else 0,
        "collections": len(sections.get("collections") or {}) if "collections" in available else 0,
    }
    if bool(payload.get("preview_only")):
        return JSONResponse(
            {
                "ok": True,
                "available": available,
                "available_parts": available,
                "counts": counts,
                "exported_at": str(bundle.get("exported_at") or ""),
            },
            headers={"Cache-Control": "no-store"},
        )

    req_parts = payload.get("parts")
    selected = [str(p).strip().lower() for p in req_parts if str(p).strip().lower() in available] if isinstance(req_parts, list) and req_parts else list(available)
    if not selected:
        return JSONResponse({"message": "Select at least one section to import"}, status_code=400)

    state = app.state
    visual_keys = {"visual", "effects", "overlay", "themes", "presets", "widget"}
    need_visual = any(k in visual_keys for k in selected)

    # ── Phase 1: Validate & prepare ALL selected sections in memory BEFORE mutating state or disk ──
    prepared_collections: dict | None = None
    if "collections" in selected:
        incoming_cols = sections.get("collections")
        if not isinstance(incoming_cols, dict):
            return JSONResponse({"message": "Некорректный раздел подборок (collections)"}, status_code=400)
        for cname, items in incoming_cols.items():
            if not isinstance(cname, str) or not isinstance(items, list):
                return JSONResponse({"message": "Некорректный формат списка подборок"}, status_code=400)
            for tr_item in items:
                if not isinstance(tr_item, dict):
                    return JSONResponse({"message": "Некорректная запись трека в подборке"}, status_code=400)
        try:
            _merge_collections(app.state, incoming_cols)  # reject before anything is changed
        except ValueError as err:
            return JSONResponse({"message": str(err)}, status_code=400)
        prepared_collections = incoming_cols

    prepared_app_prefs: dict | None = None
    if "app_prefs" in selected:
        ap = sections.get("app_prefs")
        if not isinstance(ap, dict):
            return JSONResponse({"message": "Некорректный раздел настроек приложения (app_prefs)"}, status_code=400)
        if "scene_settings" in ap and ap["scene_settings"] is not None and not isinstance(ap["scene_settings"], dict):
            return JSONResponse({"message": "Некорректный формат scene_settings"}, status_code=400)
        prepared_app_prefs = ap

    # ── Phase 2: Atomic commit (visual config under lock, then app_prefs & collections) ──
    applied: list[str] = []
    collections_error: JSONResponse | None = None

    def commit_collections() -> None:
        # No await between reading and replacing: edits from another tab must not be lost.
        nonlocal collections_error
        try:
            merged = _merge_collections(state, prepared_collections)
        except ValueError as err:
            collections_error = JSONResponse({"message": str(err)}, status_code=400)
            return
        try:
            save_collections(getattr(state, "collections_path", None), merged)
        except OSError:
            collections_error = JSONResponse({"message": COLLECTIONS_NOT_SAVED}, status_code=500)
            return
        state.collections = merged

    if need_visual:
        async with state.visual_config_lock:
            cur = state.visual_config or {}
            next_visual = dict(cur.get("visual") or {})
            next_overlay = dict(cur.get("overlay") or {})
            next_widget = dict(cur.get("widget") or {})
            next_themes = dict(cur.get("themes") or {})
            next_versions = dict(cur.get("themeVersions") or {})
            next_presets = dict(cur.get("presets") or {})
            vis_applied: list[str] = []
            try:
                if "visual" in selected:
                    next_visual.update({k: v for k, v in sections["visual"].items() if k != "effectLayers"})
                    vis_applied.append("visual")
                if "effects" in selected:
                    next_visual["effectLayers"] = dict(sections["effects"])
                    vis_applied.append("effects")
                if "overlay" in selected:
                    clean_ov = {k: v for k, v in sections["overlay"].items() if k not in ("musicDevice", "musicDeviceName")}
                    next_overlay.update(clean_ov)
                    vis_applied.append("overlay")
                if "themes" in selected:
                    for tname, tval in sections["themes"].items():
                        if isinstance(tname, str) and tname.strip() and isinstance(tval, dict):
                            clean_t = {k: v for k, v in tval.items() if k not in ("enabled", "musicOnly", "musicDevice", "musicDeviceName")}
                            next_themes[tname.strip()[:48]] = clean_t
                            next_versions[tname.strip()[:48]] = int(next_versions.get(tname.strip()[:48], 0)) + 1
                    if len(next_themes) > 24:
                        return JSONResponse({"message": "Тем получится больше 24 — удалите лишние и повторите импорт"}, status_code=400)
                    vis_applied.append("themes")
                if "presets" in selected:
                    for pname, pval in sections["presets"].items():
                        if isinstance(pname, str) and pname.strip() and isinstance(pval, dict):
                            next_presets[pname.strip()[:48]] = dict(pval)
                    if len(next_presets) > 24:
                        return JSONResponse({"message": "Пресетов получится больше 24 — удалите лишние и повторите импорт"}, status_code=400)
                    vis_applied.append("presets")
                if "widget" in selected:
                    clean_w = {k: v for k, v in sections["widget"].items() if k not in ("x", "y", "monitor")}
                    next_widget.update(clean_w)
                    vis_applied.append("widget")
                config = normalize_config(
                    cur
                    | {
                        "configVersion": int(cur.get("configVersion", 1)) + 1,
                        "visual": next_visual,
                        "overlay": next_overlay,
                        "widget": next_widget,
                        "themes": next_themes,
                        "themeVersions": next_versions,
                        "presets": next_presets,
                    }
                )
            except (TypeError, ValueError) as err:
                return JSONResponse({"message": f"Некорректные параметры визуализации: {err}"}, status_code=400)
            # Both files or neither: the visual file is written first and put back if collections are refused.
            vpath = getattr(state, "visual_config_path", None) or getattr(state, "visual_path", None)
            if vpath is not None:
                try:
                    await asyncio.to_thread(write_config, vpath, config)
                except OSError as err:
                    log.warning("Could not save visual settings from an import: %s", err)
                    return JSONResponse({"message": IMPORT_NOT_SAVED}, status_code=500)
            if prepared_collections is not None:
                commit_collections()
                if collections_error is not None:
                    if vpath is not None:
                        try:
                            await asyncio.to_thread(write_config, vpath, cur)
                        except OSError as err:
                            log.warning("Could not put the visual settings back: %s", err)
                    return collections_error
            state.visual_config = config
            applied.extend(vis_applied)
        vengine = getattr(state, "visual_state", None)
        if vengine is not None and ("visual" in selected or "effects" in selected):
            vengine.set_config(state.visual_config["visual"])

    if prepared_collections is not None and not need_visual:
        commit_collections()
        if collections_error is not None:
            return collections_error

    if prepared_app_prefs is not None:
        ap = prepared_app_prefs
        recognizer = getattr(state, "recognizer", None)
        if ap.get("app_lang") in SUPPORTED_APP_LANGS:
            state.app_lang = str(ap["app_lang"])
        if ap.get("ui_mode") in SUPPORTED_UI_MODES:
            state.ui_mode = str(ap["ui_mode"])
        if "privacy_mode" in ap and not getattr(state, "privacy_forced_by_env", False):
            _apply_privacy_mode(state, bool(ap["privacy_mode"]))
        if "offline_mode" in ap and not getattr(state, "offline_forced_by_env", False):
            # Same floor as at startup: nothing goes online before first-run setup is confirmed.
            state.offline_mode = bool(ap["offline_mode"]) or not getattr(state, "setup_completed", True)
            if recognizer is not None and hasattr(recognizer, "set_offline"):
                recognizer.set_offline(state.offline_mode)
        if "persist_history" in ap:
            set_persist_history(state, ap["persist_history"])
        for opt_key in ("online_covers", "online_lyrics", "online_previews"):
            if opt_key in ap:
                setattr(state, opt_key, bool(ap[opt_key]))
        if recognizer is not None and hasattr(recognizer, "set_online_options"):
            recognizer.set_online_options(
                covers=bool(getattr(state, "online_covers", True)),
                lyrics=bool(getattr(state, "online_lyrics", True)),
                previews=bool(getattr(state, "online_previews", True)),
            )
        if ap.get("mode") in ("auto", "audio_only"):
            state.mode = str(ap["mode"])
            if recognizer is not None:
                recognizer.set_mode(state.mode)
        if ap.get("rescue_mode") in ("auto", "slowed", "spedup", "noisy", "off"):
            state.rescue_mode = str(ap["rescue_mode"])
            if recognizer is not None:
                recognizer.set_rescue_mode(state.rescue_mode)
        sg = getattr(state, "scene_graph", None)
        if sg is not None and isinstance(ap.get("scene_settings"), dict):
            sgs = ap["scene_settings"]
            sg.configure(
                sensitivity=sgs.get("sensitivity"),
                dedupe_events=sgs.get("dedupe_events"),
                group_sounds=sgs.get("group_sounds"),
            )
        _save_app_prefs(state)
        applied.append("app_prefs")

    if prepared_collections is not None:
        applied.append("collections")

    publish(state)
    return JSONResponse(
        {
            "ok": True,
            "applied": applied,
            "applied_parts": applied,
            "config": state.visual_config,
            "collections": getattr(state, "collections", {}),
        },
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/listening")
async def toggle_listening(request: Request):
    if not is_same_origin(request):
        return JSONResponse({"message": "Forbidden"}, status_code=403)
    try:
        payload = await request.json()
    except ValueError:
        return JSONResponse({"message": "Invalid JSON"}, status_code=400)
    if not isinstance(payload, dict) or "paused" not in payload:
        return JSONResponse({"message": "Expected {\"paused\": bool}"}, status_code=400)
    paused = bool(payload["paused"])
    setter = getattr(app.state, "set_listening_paused", None)
    if setter is not None:
        setter(paused)
    else:
        app.state.listening_paused = paused
        app.state.status = "Paused" if paused else "Waiting for audio..."
        app.state.playback_state = "paused" if paused else "waiting"
        publish(app.state)
    return {"listening_paused": bool(getattr(app.state, "listening_paused", False)), "status": app.state.status}


def _csv_safe_cell(value) -> str:
    """Neutralize spreadsheet formula triggers (=, +, -, @, tab, CR) while preserving Unicode text cleanly."""
    text = "" if value is None else str(value).replace("\x00", "")
    if not text:
        return ""
    stripped = text.lstrip(" \t\r\n")
    if text[0] in ("=", "+", "-", "@", "\t", "\r") or (stripped and stripped[0] in ("=", "+", "-", "@")):
        return "'" + text
    return text


@app.get("/api/history/export.csv")
async def export_history_csv(request: Request):
    if not is_local_host(request):
        return JSONResponse({"message": "Forbidden"}, status_code=403)
    privacy = bool(getattr(app.state, "privacy_mode", False))
    offline = effective_offline(app.state)
    rows = [
        _redact_entry(item, privacy, offline_mode=offline)
        for item in getattr(app.state, "history", [])
    ] if (privacy or offline) else list(getattr(app.state, "history", []))
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Время", "Исполнитель", "Название", "Альбом", "Способ распознавания", "Источник", "Контекст"])
    for item in rows:
        if not isinstance(item, dict):
            continue
        orig = item.get("origin") or {}
        orig_label = orig.get("app") or ""
        if orig.get("domain") and not privacy:
            orig_label = f"{orig_label} ({orig['domain']})" if orig_label else orig["domain"]
        writer.writerow([
            _csv_safe_cell(item.get("time", "")),
            _csv_safe_cell(item.get("artist", "")),
            _csv_safe_cell(item.get("title", "")),
            _csv_safe_cell(item.get("album", "")),
            _csv_safe_cell(item.get("source", "")),
            _csv_safe_cell(item.get("lookup_label", "") or "Поток"),
            _csv_safe_cell(orig_label),
        ])
    csv_bytes = ("\ufeff" + buf.getvalue()).encode("utf-8")
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="hearshape-history.csv"',
            "Cache-Control": "no-store",
        },
    )


@app.exception_handler(CollectionsUnreadable)
async def collections_unreadable(request: Request, err: CollectionsUnreadable):
    return JSONResponse({"message": str(err)}, status_code=503)


@app.get("/api/collections")
async def get_collections(request: Request):
    if not is_local_host(request):
        return JSONResponse({"message": "Forbidden"}, status_code=403)
    cols = getattr(app.state, "collections", None)
    if not isinstance(cols, dict):
        cols = load_collections(getattr(app.state, "collections_path", None))
        app.state.collections = cols
    return {"collections": cols}


COLLECTIONS_NOT_SAVED = "Не удалось записать подборки на диск, изменение не применено"
IMPORT_NOT_SAVED = "Не удалось записать настройки на диск, импорт не применён"


@app.post("/api/collections")
async def update_collections(request: Request):
    if not is_same_origin(request):
        return JSONResponse({"message": "Forbidden"}, status_code=403)
    try:
        payload = await request.json()
    except ValueError:
        return JSONResponse({"message": "Invalid JSON"}, status_code=400)
    if not isinstance(payload, dict):
        return JSONResponse({"message": "Expected JSON object"}, status_code=400)
    try:
        cols, msg = mutate_collections(
            app.state,
            str(payload.get("action") or ""),
            name=str(payload.get("name") or ""),
            new_name=str(payload.get("new_name") or ""),
            track=payload.get("track") if isinstance(payload.get("track"), dict) else None,
            tracks=payload.get("tracks") if isinstance(payload.get("tracks"), list) else None,
            index=payload.get("index") if isinstance(payload.get("index"), int) else None,
        )
    except ValueError as err:
        return JSONResponse({"message": str(err)}, status_code=400)
    except OSError:
        return JSONResponse({"message": COLLECTIONS_NOT_SAVED}, status_code=500)
    return {"collections": cols, "message": msg}


@app.get("/api/collections/export.csv")
async def export_collection_csv(request: Request, name: str = "Избранное"):
    if not is_local_host(request):
        return JSONResponse({"message": "Forbidden"}, status_code=403)
    cols = getattr(app.state, "collections", None)
    if not isinstance(cols, dict):
        cols = load_collections(getattr(app.state, "collections_path", None))
        app.state.collections = cols
    cname = str(name or "").strip() or next(iter(cols.keys()), "Избранное")
    rows = cols.get(cname)
    if rows is None:
        return JSONResponse({"message": "Подборка не найдена"}, status_code=404)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Подборка", "Время", "Исполнитель", "Название", "Альбом", "Источник"])
    for item in rows:
        if not isinstance(item, dict):
            continue
        writer.writerow([
            _csv_safe_cell(cname),
            _csv_safe_cell(item.get("time", "")),
            _csv_safe_cell(item.get("artist", "")),
            _csv_safe_cell(item.get("title", "")),
            _csv_safe_cell(item.get("album", "")),
            _csv_safe_cell(item.get("source", "")),
        ])
    csv_bytes = ("\ufeff" + buf.getvalue()).encode("utf-8")
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="hearshape-collection.csv"',
            "Cache-Control": "no-store",
        },
    )


@app.post("/api/history/clear")
async def clear_history(request: Request):
    if not is_same_origin(request):
        return JSONResponse({"message": "Forbidden"}, status_code=403)
    scope = "session"
    try:
        body = await request.body()
        if body:
            parsed = json.loads(body)
            if isinstance(parsed, dict) and parsed.get("scope") in ("session", "archive", "all"):
                scope = parsed["scope"]
    except (ValueError, TypeError):
        pass

    archive_deleted = False
    if scope in ("session", "all"):
        if scope == "session":
            _retain_history_archive(app.state)
        app.state.history.clear()
        if hasattr(app.state, "_archive_excluded_ids"):
            app.state._archive_excluded_ids.clear()
    if scope in ("archive", "all"):
        archive_deleted = _delete_history_archive(app.state)
    has_archive = _has_history_archive(app.state)
    publish(app.state)
    if scope in ("archive", "all") and has_archive:
        return JSONResponse(
            {
                "cleared": False,
                "scope": scope,
                "archive_deleted": False,
                "has_saved_archive": True,
                "message": "Не удалось удалить архив с диска",
            },
            status_code=500,
        )
    return {
        "cleared": True,
        "scope": scope,
        "archive_deleted": archive_deleted,
        "has_saved_archive": has_archive,
    }


@app.post("/shutdown")
async def shutdown(request: Request):
    if not is_same_origin(request):
        return JSONResponse({"message": "Forbidden"}, status_code=403)
    server = getattr(app.state, "server", None)
    if server is None:
        return JSONResponse({"message": "Stop HearShape from the terminal"}, status_code=503)
    if getattr(app.state, "desktop_windows", None) is not None:
        await asyncio.to_thread(app.state.desktop_windows.close_all)
    server.should_exit = True
    return {"message": "Server is shutting down"}


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    if not is_same_origin(websocket):
        await websocket.close(code=1008)
        return

    state = app.state
    event = asyncio.Event()
    event.set()
    await websocket.accept()
    state.clients.add(event)

    async def send_updates():
        while True:
            await event.wait()
            event.clear()
            await asyncio.wait_for(websocket.send_json(_snapshot_payload(state)), timeout=5)

    sender = asyncio.create_task(send_updates())
    receiver = asyncio.create_task(websocket.receive())
    try:
        done, _ = await asyncio.wait((sender, receiver), return_when=asyncio.FIRST_COMPLETED)
        if receiver in done and receiver.result()["type"] != "websocket.disconnect":
            await websocket.close(code=1008)
        elif sender in done:
            sender.result()
    except (WebSocketDisconnect, TimeoutError, OSError):
        pass
    finally:
        state.clients.discard(event)
        sender.cancel()
        receiver.cancel()
        await asyncio.gather(sender, receiver, return_exceptions=True)


@app.websocket("/ws/viz")
async def websocket_viz_endpoint(websocket: WebSocket):
    """Fan out the existing capture telemetry, with curated metadata for OBS clients."""
    if not is_same_origin(websocket):
        await websocket.close(code=1008)
        return

    state = app.state
    overlay = websocket.query_params.get("overlay") == "1"
    preview = overlay and websocket.query_params.get("preview") == "1"
    desktop = overlay and websocket.query_params.get("surface") == "desktop"
    preview = preview or desktop
    mode = websocket.query_params.get("mode", "")
    if mode not in MODES:
        mode = None
    theme_name = (websocket.query_params.get("theme") or "").strip()[:48] or None
    queue: asyncio.Queue = asyncio.Queue(maxsize=1)
    await websocket.accept()
    state.viz_clients.add(queue)

    async def send_viz():
        signature = None
        last_clock = -1e9
        frame = None
        source = None
        sent_initial_state = False
        while True:
            vengine = getattr(state, "visual_state", None)
            src_key = _visual_source_key(state, source)
            if overlay:
                config = state.visual_config
                is_widget_surface = mode in {"desktop", "floating"}
                if is_widget_surface:
                    allowed, live_reason = True, ""
                else:
                    allowed, live_reason = source_status(
                        config["overlay"], state.visual_source, available_devices=list_audio_devices(),
                    )
                    if not config["overlay"]["enabled"] and not preview:
                        live_reason = "disabled"
                    elif allowed and getattr(state, "playback_state", "waiting") == "waiting":
                        live_reason = "no_signal"
                entry = state.current if state.playback_state == "playing" else None
                if not is_widget_surface and config["overlay"]["musicOnly"] and entry is state.visual_prior_track:
                    entry = None
                track_key = tuple(entry.get(name) for name in (
                    "title", "artist", "cover", "genre", "source", "kind", "catalog_verified",
                )) if entry else None
                offline_mode = effective_offline(state)
                app_lang = str(getattr(state, "app_lang", "ru") or "ru")
                online_covers = bool(getattr(state, "online_covers", True))
                doubted = entry is not None and title_in_doubt(state)
                key = id(config), track_key, doubted, allowed, live_reason, theme_name, offline_mode, app_lang, online_covers
                update = {}
                eff_overlay_pub = None
                if key != signature:
                    eff_overlay_pub = public_overlay(
                        config, entry, preview, allowed, mode,
                        live_reason=live_reason, theme_name=theme_name, offline_mode=offline_mode,
                        app_lang=app_lang, online_covers=online_covers, doubted=doubted,
                    )
                    update["overlay"] = eff_overlay_pub
                    if vengine is not None and (allowed or preview) and (config["overlay"]["enabled"] or preview):
                        update["visual_state"] = vengine.snapshot(src_key)
                    signature = key
                now = time.monotonic()
                eff_theme_cfg = (config.get("themes") or {}).get(theme_name) if (theme_name and not is_widget_surface) else None
                eff_mode = mode or (eff_theme_cfg or config["overlay"]).get("mode", "now")
                eff_show_lyrics = (eff_theme_cfg or config["overlay"]).get("showLyrics", True)
                if eff_mode == "lyrics" and allowed and (config["overlay"]["enabled"] or preview) and now - last_clock >= .45:
                    update["clock"] = clock_position(state, entry, now) if eff_show_lyrics and track_matches(entry, config.get("lyrics")) else None
                    last_clock = now
                audio_ok = is_widget_surface or (allowed and source_allowed(config["overlay"], source))
                if frame is not None and audio_ok and (config["overlay"]["enabled"] or preview):
                    update["audio"] = frame
                    if isinstance(frame.get("visual_state"), dict):
                        update["visual_state"] = frame["visual_state"]
                if update:
                    await asyncio.wait_for(websocket.send_json(update), timeout=2)
            else:
                if not sent_initial_state and vengine is not None:
                    sent_initial_state = True
                    await asyncio.wait_for(websocket.send_json({"visual_state": vengine.snapshot(src_key)}), timeout=2)
                if frame is not None:
                    await asyncio.wait_for(websocket.send_json(frame), timeout=2)
            try:
                frame, source = await asyncio.wait_for(queue.get(), timeout=0.35) if overlay else await queue.get()
            except TimeoutError:
                frame = None

    sender = asyncio.create_task(send_viz())
    receiver = asyncio.create_task(websocket.receive())
    try:
        done, _ = await asyncio.wait((sender, receiver), return_when=asyncio.FIRST_COMPLETED)
        if receiver in done and receiver.result()["type"] != "websocket.disconnect":
            await websocket.close(code=1008)
        elif sender in done:
            sender.result()
    except (WebSocketDisconnect, TimeoutError, OSError):
        pass
    finally:
        state.viz_clients.discard(queue)
        sender.cancel()
        receiver.cancel()
        await asyncio.gather(sender, receiver, return_exceptions=True)


def port_is_busy(host: str, port: int) -> bool:
    with socket.socket() as probe:
        probe.settimeout(1.0)
        if probe.connect_ex((host, port)) == 0:
            return True
    with socket.socket() as probe:
        try:
            probe.bind((host, port))
        except OSError:
            return True
    return False


def hearshape_answers(url: str) -> bool:
    try:
        # No proxy: the address is this machine.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url, timeout=2) as response:
            return b"HearShape" in response.read(4096)
    except (OSError, ValueError, http.client.HTTPException):
        return False


def check_port(host: str = HOST, port: int = PORT) -> int | None:
    """None when the server can start, otherwise the exit code to leave with."""
    if not port_is_busy(host, port):
        return None
    url = f"http://{host}:{port}"
    if hearshape_answers(url):
        log.info("HearShape is already running at %s; opening it", url)
        webbrowser.open(url)
        return 0
    message = (
        f"Порт {port} занят другой программой. Закройте её и запустите HearShape снова.\n"
        f"Port {port} is used by another program. Close it and start HearShape again."
    )
    log.error(message)
    print(message, file=sys.stderr)
    return 1


class HearShapeServer(uvicorn.Server):
    async def startup(self, sockets=None):
        await super().startup(sockets=sockets)
        if self.started:
            threading.Thread(target=webbrowser.open, args=(f"http://{HOST}:{PORT}",), daemon=True).start()


if __name__ == "__main__":
    setup_logging()
    exit_code = check_port()
    if exit_code is not None:
        sys.exit(exit_code)
    log.info("HearShape starting at http://%s:%d (log file: %s)", HOST, PORT, get_log_file_path() or "none")
    server = HearShapeServer(uvicorn.Config(
        app, host=HOST, port=PORT, log_level="warning", proxy_headers=False,
        ws="websockets-sansio", ws_max_size=1024, timeout_graceful_shutdown=5,
    ))
    app.state.server = server
    server.run()
