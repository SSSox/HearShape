"""FastAPI router for file recognition, retroactive ring-buffer scan, waveform/preview, and cover/melody search."""

from __future__ import annotations

import asyncio
from datetime import datetime
import io
import json
import math
from pathlib import Path
import secrets
import time
from urllib.parse import unquote
import wave

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
import numpy as np

from audio_analysis import decode_audio
from local_catalog import AudioDurationLimitError, decode_audio_file_with_meta
from logging_setup import get_logger
from native_dsp import waveform_peaks_native
from online_melody import recognize_hybrid_melody
from session_store import (
    RING_BUFFER_SECONDS,
    _collect_context_hints,
    effective_offline,
    _record_history,
    get_melody_snapshot_store,
    is_same_origin,
    publish,
    verify_ui_session,
)

log = get_logger("app")

MAX_DECODED_SECONDS = 600.0
MAX_CONCURRENT_SEARCHES = 2


def _forget_search(active_map: dict, search_id: str, task) -> None:
    """Drop a finished search, unless a newer one took over the same id and must stay cancellable."""
    entry = active_map.get(search_id) if search_id else None
    if entry is not None and entry.get("task") is task:
        del active_map[search_id]


async def _read_bounded_body(request: Request, max_bytes: int) -> bytes | None:
    """Read request body incrementally and abort immediately once max_bytes is exceeded."""
    raw_cl = request.headers.get("content-length")
    if raw_cl:
        try:
            if int(raw_cl) > max_bytes:
                return None
        except ValueError:
            pass
    buf = bytearray()
    async for chunk in request.stream():
        if not chunk:
            continue
        if len(buf) + len(chunk) > max_bytes:
            return None
        buf.extend(chunk)
    return bytes(buf)


async def detect_privacy_speech_in_pcm(
    state,
    raw: bytes,
    rate: int,
    channels: int,
    *,
    include_live_context: bool,
) -> bool:
    """Detect speech/comm activity before any external lookup when Privacy Mode is enabled."""
    if not getattr(state, "privacy_mode", False):
        return False
    if include_live_context:
        scene_graph = getattr(state, "scene_graph", None)
        if scene_graph is not None and scene_graph.has_active_speech():
            return True
        origin_watcher = getattr(state, "origin_watcher", None)
        if origin_watcher is not None:
            ind = (origin_watcher.current_sources() or {}).get("independent") or []
            if any(s.get("role") == "comm" for s in ind):
                return True
    classifier = getattr(state, "classifier", None)
    if classifier is not None and raw and rate > 0 and channels > 0:
        try:
            cls_frame = await asyncio.to_thread(classifier.classify, raw, rate, channels)
            if any(d.group_id in ("speech", "whisper") and d.confidence >= 0.35 for d in cls_frame.detections):
                return True
        except Exception:
            pass
    return False


def parse_melody_range(raw_start, raw_end, *, header_mode: bool = False) -> tuple[float, float | None]:
    """Strictly parse and validate melody start/end seconds (raises ValueError -> HTTP 400, never 500)."""
    def _to_float(raw, field_name: str, *, allow_empty: bool) -> float | None:
        if raw is None:
            return None if allow_empty else 0.0
        if isinstance(raw, bool):
            raise ValueError(f"Некорректное значение поля «{field_name}»")
        if isinstance(raw, str):
            trimmed = raw.strip()
            if trimmed == "":
                return None if allow_empty else 0.0
            try:
                val = float(trimmed)
            except ValueError as err:
                raise ValueError(f"Некорректное числовое значение поля «{field_name}»") from err
        elif isinstance(raw, (int, float)):
            val = float(raw)
        else:
            raise ValueError(f"Некорректное значение поля «{field_name}»")
        if not math.isfinite(val):
            raise ValueError(f"Некорректное числовое значение поля «{field_name}»")
        return val

    start_val = _to_float(raw_start, "От (с)", allow_empty=False)
    assert start_val is not None
    if start_val < 0.0:
        raise ValueError("Начало фрагмента не может быть отрицательным")

    end_val = _to_float(raw_end, "До (с)", allow_empty=True)
    if header_mode and end_val == 0.0 and start_val == 0.0:
        end_val = None
    if end_val is not None:
        if end_val <= start_val:
            raise ValueError("Конец фрагмента («До») должен быть строго больше начала («От»)")
        if end_val - start_val < 2.5:
            raise ValueError("Выбранный фрагмент слишком короткий — нужно минимум 2.5 с")
    return start_val, end_val


def _release_search_slot_when_settled(state, thread_futures: list) -> None:
    """Decrement _active_search_count only after every spawned worker thread has actually finished."""
    pending = [f for f in thread_futures if f is not None and not f.done()]
    if not pending:
        state._active_search_count = max(0, int(getattr(state, "_active_search_count", 1) or 1) - 1)
        return
    watcher = asyncio.gather(*pending, return_exceptions=True)

    def _on_done(_fut):
        state._active_search_count = max(0, int(getattr(state, "_active_search_count", 1) or 1) - 1)

    watcher.add_done_callback(_on_done)


def _drop_previous_lookup(state) -> None:
    """A search that finds nothing must not leave the previous answer on screen."""
    if getattr(state, "last_lookup", None) is not None:
        state.last_lookup = None
        publish(state)


def buffer_lookup_label(raw: bytes, rate: int, channels: int) -> str:
    """Name the length that was analysed: a buffer still filling holds less than was asked for."""
    seconds = len(raw) / float(2 * max(1, rate) * max(1, channels))
    return f"Из буфера (последние {int(round(seconds))}с)"


def build_melody_router(*, max_upload_bytes: int) -> APIRouter:
    """Create the retroactive scan, file upload, waveform, and melody/cover search router."""
    router = APIRouter()

    @router.post("/api/retroactive")
    async def retroactive_scan(request: Request):
        """Retroactively recognize audio from the rolling 30-second buffer without overwriting the live track."""
        if not is_same_origin(request):
            return JSONResponse({"message": "Forbidden"}, status_code=403)
        state = request.app.state
        recognizer = getattr(state, "recognizer", None)
        ring_buf = getattr(state, "ring_buffer", None)
        if recognizer is None or ring_buf is None:
            return JSONResponse({"message": "Распознаватель ещё запускается"}, status_code=503)
        seconds = 15.0
        try:
            body = await request.body()
            if body:
                parsed = json.loads(body)
                if isinstance(parsed, dict) and isinstance(parsed.get("seconds"), (int, float)):
                    requested = float(parsed["seconds"])
                    if math.isfinite(requested):
                        # The same limits as RollingAudioBuffer.get_recent, so the label names what was analysed.
                        seconds = min(RING_BUFFER_SECONDS, max(4.0, requested))
        except (ValueError, TypeError, OverflowError):
            pass

        clip = ring_buf.get_recent(seconds)
        if clip is None:
            return JSONResponse({"message": "В буфере пока недостаточно аудио (нужно минимум 2 секунды)"}, status_code=400)
        _drop_previous_lookup(state)
        raw, rate, channels = clip
        samples = decode_audio(raw, channels)
        speech_present = await detect_privacy_speech_in_pcm(state, raw, rate, channels, include_live_context=True)
        if getattr(state, "privacy_mode", False) and speech_present:
            local_match = None
            if getattr(recognizer, "local", None) is not None and getattr(recognizer.local, "index", None):
                local_match = await asyncio.to_thread(recognizer.local.recognize, samples, rate)
            if not local_match:
                return {
                    "match": None,
                    "blocked": True,
                    "reason": "privacy_speech_skip",
                    "message": "Режим приватности: в буфере обнаружена речь, фрагмент не отправлен в облако",
                }
            match = local_match
        else:
            log.info("Retroactive scan triggered on last %.1fs of ring buffer", len(samples) / max(1, rate))
            match = await recognizer.recognize_file(samples, rate)
            if not match and getattr(recognizer, "last_file_block_reason", "") == "privacy_speech_skip":
                return {
                    "match": None,
                    "blocked": True,
                    "reason": "privacy_speech_skip",
                    "message": "Режим приватности: в буфере обнаружена речь, фрагмент не отправлен в облако",
                }

        if match:
            entry = {
                **match,
                "time": datetime.now().strftime("%H:%M:%S"),
                "lookup_kind": "retroactive",
                "lookup_label": buffer_lookup_label(raw, rate, channels),
            }
            state.last_lookup = entry
            _record_history(state, entry, attach_live_scene=False)
            publish(state)
            return {"match": entry, "lookup": entry}
        return {"match": None}

    @router.post("/api/recognize-file")
    async def recognize_file_endpoint(request: Request):
        if not is_same_origin(request):
            return JSONResponse({"message": "Forbidden"}, status_code=403)
        state = request.app.state
        recognizer = getattr(state, "recognizer", None)
        if recognizer is None:
            return JSONResponse({"message": "Распознаватель ещё запускается"}, status_code=503)

        body = await _read_bounded_body(request, max_upload_bytes)
        if body is None:
            return JSONResponse({"message": "Размер файла превышает лимит 20 МБ"}, status_code=413)
        if not body:
            return JSONResponse({"message": "Файл пуст"}, status_code=400)

        active_searches = int(getattr(state, "_active_search_count", 0) or 0)
        if active_searches >= MAX_CONCURRENT_SEARCHES:
            return JSONResponse(
                {"message": "Уже выполняется 2 поиска — дождитесь завершения или отмените текущий"},
                status_code=429,
            )
        state._active_search_count = active_searches + 1
        in_flight_threads: list[asyncio.Future] = []
        try:
            raw_name = unquote(request.headers.get("x-filename", "upload.wav"))
            filename = Path(raw_name).name or "upload.wav"
            try:
                dec_fut = asyncio.ensure_future(
                    asyncio.to_thread(decode_audio_file_with_meta, body, filename, max_seconds=MAX_DECODED_SECONDS)
                )
                in_flight_threads.append(dec_fut)
                samples, rate, file_meta = await dec_fut
            except AudioDurationLimitError as err:
                return JSONResponse(
                    {
                        "message": str(err),
                        "duration_status": "exceeds_limit",
                        "original_duration_sec": round(err.original_duration_sec, 2),
                        "limit_sec": err.max_seconds,
                    },
                    status_code=400,
                )
            except ValueError as err:
                return JSONResponse({"message": str(err)}, status_code=400)
            except Exception as err:
                log.warning("Unexpected audio decode error for %r: %s", filename, err)
                return JSONResponse({"message": "Не удалось прочитать аудиофайл — возможно, он повреждён"}, status_code=400)

            decoded_seconds = len(samples) / max(1, rate)
            if decoded_seconds > MAX_DECODED_SECONDS:
                return JSONResponse(
                    {
                        "message": f"Аудиофайл слишком длинный ({decoded_seconds / 60:.1f} мин) — максимум 10 минут",
                        "duration_status": "exceeds_limit",
                        "original_duration_sec": round(decoded_seconds, 2),
                        "limit_sec": MAX_DECODED_SECONDS,
                    },
                    status_code=400,
                )

            _drop_previous_lookup(state)
            if getattr(state, "privacy_mode", False):
                probe = samples[:int(rate * 15.0)]
                raw_mono = np.clip(probe, -32767, 32767).astype("<i2").tobytes()
                speech_present = await detect_privacy_speech_in_pcm(state, raw_mono, rate, 1, include_live_context=False)
                if speech_present:
                    local_match = None
                    if getattr(recognizer, "local", None) is not None and getattr(recognizer.local, "index", None):
                        loc_fut = asyncio.ensure_future(asyncio.to_thread(recognizer.local.recognize, samples, rate))
                        in_flight_threads.append(loc_fut)
                        local_match = await loc_fut
                    if not local_match:
                        return {
                            "match": None,
                            "blocked": True,
                            "reason": "privacy_speech_skip",
                            "message": "Режим приватности: в файле обнаружена речь, он не отправлен в облако",
                        }
                    match = local_match
                else:
                    log.info("Recognizing uploaded file %r (%.1fs @ %d Hz)", filename, decoded_seconds, rate)
                    match = await recognizer.recognize_file(samples, rate)
            else:
                log.info("Recognizing uploaded file %r (%.1fs @ %d Hz)", filename, decoded_seconds, rate)
                match = await recognizer.recognize_file(samples, rate)

            if not match and getattr(recognizer, "last_file_block_reason", "") == "privacy_speech_skip":
                return {
                    "match": None,
                    "blocked": True,
                    "reason": "privacy_speech_skip",
                    "message": "Режим приватности: в файле обнаружена речь, он не отправлен в облако",
                }

            if match:
                entry = {
                    **match,
                    "time": datetime.now().strftime("%H:%M:%S"),
                    "lookup_kind": "file",
                    "lookup_label": f"Файл · {filename}",
                }
                state.last_lookup = entry
                _record_history(state, entry, attach_live_scene=False)
                publish(state)
                return {
                    "match": entry,
                    "lookup": entry,
                    "duration_status": file_meta.get("status", "full"),
                    "original_duration_sec": file_meta.get("original_duration_sec"),
                    "decoded_duration_sec": file_meta.get("decoded_duration_sec"),
                }
            return {
                "match": None,
                "duration_status": file_meta.get("status", "full"),
                "original_duration_sec": file_meta.get("original_duration_sec"),
                "decoded_duration_sec": file_meta.get("decoded_duration_sec"),
            }
        finally:
            _release_search_slot_when_settled(state, in_flight_threads)

    @router.get("/api/melody/waveform")
    async def get_melody_waveform(request: Request, snapshot_id: str | None = None, refresh: int = 0):
        """Capture and pin an immutable buffer snapshot bound to the calling authorized UI session."""
        sid = verify_ui_session(request.app.state, request)
        if sid is None:
            return JSONResponse({"message": "Требуется авторизованная сессия интерфейса"}, status_code=403)
        state = request.app.state
        store = get_melody_snapshot_store(state)
        ring_buf = getattr(state, "ring_buffer", None)
        cur_seq, cur_written = ring_buf.revision() if ring_buf is not None else (0, 0.0)
        if snapshot_id and not refresh:
            existing = store.get(snapshot_id, owner_sid=sid)
            if existing is not None:
                delta_written = max(0.0, cur_written - float(existing.get("ring_written_sec", 0.0)))
                return JSONResponse(
                    {
                        "available": True,
                        "snapshot_id": existing["id"],
                        "duration_sec": existing["duration_sec"],
                        "peaks": existing["peaks"],
                        "captured_at": existing.get("captured_at", ""),
                        "ring_written_sec": round(float(existing.get("ring_written_sec", 0.0)), 2),
                        "is_stale": delta_written >= 25.0,
                        "new_audio_sec": round(delta_written, 1),
                    },
                    headers={"Cache-Control": "no-store"},
                )

        avail = ring_buf.available_seconds() if ring_buf is not None else 0.0
        if ring_buf is None or avail < 0.5:
            return JSONResponse(
                {"available": False, "snapshot_id": None, "duration_sec": 0.0, "peaks": [], "captured_at": "", "is_stale": False},
                headers={"Cache-Control": "no-store"},
            )
        window = ring_buf.get_recent(min(30.0, avail))
        if window is None:
            return JSONResponse(
                {"available": False, "snapshot_id": None, "duration_sec": 0.0, "peaks": [], "captured_at": "", "is_stale": False},
                headers={"Cache-Control": "no-store"},
            )
        raw, rate, channels = window
        samples = await asyncio.to_thread(decode_audio, raw, channels)
        duration_sec = round(len(samples) / max(1, rate), 2)
        bars = 140
        if len(samples) == 0:
            peaks = []
        else:
            peaks = waveform_peaks_native(samples, bars)
            if peaks is None:
                chunks = np.array_split(np.abs(samples), min(bars, len(samples)))
                raw_peaks = np.array([float(np.max(c)) if len(c) else 0.0 for c in chunks], dtype=np.float32)
                vmax = float(np.max(raw_peaks)) if len(raw_peaks) else 1.0
                scale = vmax if vmax > 1e-4 else 1.0
                peaks = [round(float(v / scale), 3) for v in raw_peaks]
        captured_at = datetime.now().strftime("%H:%M:%S")
        snap = store.create(
            samples,
            rate,
            peaks,
            duration_sec,
            owner_sid=sid,
            captured_at=captured_at,
            ring_seq=cur_seq,
            ring_written_sec=cur_written,
        )
        return JSONResponse(
            {
                "available": True,
                "snapshot_id": snap["id"],
                "duration_sec": duration_sec,
                "peaks": peaks,
                "captured_at": captured_at,
                "ring_written_sec": round(cur_written, 2),
                "is_stale": False,
                "new_audio_sec": 0.0,
            },
            headers={"Cache-Control": "no-store"},
        )

    @router.get("/api/melody/preview.wav")
    async def get_melody_preview_wav(
        request: Request,
        start: float = 0.0,
        end: float | None = None,
        snapshot_id: str | None = None,
    ):
        """Stream the exact selected slice of a pinned buffer snapshot for the owning authorized UI session (header token only)."""
        state = request.app.state
        sid = verify_ui_session(state, request)
        if sid is None:
            return JSONResponse({"message": "Требуется авторизованная сессия интерфейса"}, status_code=403)
        store = get_melody_snapshot_store(state)
        snap = store.get(snapshot_id, owner_sid=sid) if snapshot_id else None
        if snap is None:
            return JSONResponse(
                {"message": "Снимок буфера не найден или устарел — нажмите «Обновить волну»"},
                status_code=404,
            )
        samples = snap["samples"]
        rate = int(snap["rate"])
        total_dur = len(samples) / max(1, rate)
        s0 = max(0.0, min(total_dur, float(start) if math.isfinite(start) else 0.0))
        s1 = total_dur if (end is None or not math.isfinite(end)) else max(s0 + 0.2, min(total_dur, float(end)))
        i0 = int(round(s0 * rate))
        i1 = max(i0 + 1, min(len(samples), int(round(s1 * rate))))
        sliced = samples[i0:i1]
        pcm = np.clip(sliced, -32767, 32767).astype("<i2").tobytes()
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(rate)
            wf.writeframes(pcm)
        return Response(buf.getvalue(), media_type="audio/wav", headers={"Cache-Control": "no-store"})

    @router.post("/api/recognize-melody/cancel")
    async def cancel_melody_search_endpoint(request: Request):
        """Cancel an in-flight melody/cover search on the server so it stops work and never writes late history."""
        if not is_same_origin(request):
            return JSONResponse({"message": "Forbidden"}, status_code=403)
        state = request.app.state
        search_id = ""
        try:
            body = await request.body()
            if body:
                parsed = json.loads(body)
                if isinstance(parsed, dict):
                    search_id = str(parsed.get("search_id") or "").strip()
        except (ValueError, TypeError):
            pass
        active_map = getattr(state, "_active_melody_searches", None)
        cancelled_ids: list[str] = []
        if isinstance(active_map, dict):
            targets = [search_id] if (search_id and search_id != "*") else list(active_map.keys())
            for sid in targets:
                entry = active_map.get(sid)
                if entry is None:
                    continue
                ev = entry.get("event")
                if ev is not None:
                    ev.set()
                task = entry.get("task")
                if task is not None and not task.done():
                    task.cancel()
                cancelled_ids.append(sid)
        return {"cancelled": bool(cancelled_ids), "cancelled_ids": cancelled_ids}

    @router.post("/api/recognize-melody")
    async def recognize_melody_endpoint(request: Request):
        """Hybrid online + local cover, instrumental, remix & melody search on a pinned snapshot or uploaded audio file."""
        if not is_same_origin(request):
            return JSONResponse({"message": "Forbidden"}, status_code=403)
        state = request.app.state
        recognizer = getattr(state, "recognizer", None)
        catalog = getattr(state, "catalog", None)
        if catalog is None and recognizer is not None:
            catalog = getattr(recognizer, "local", None)
        if catalog is None and recognizer is None:
            return JSONResponse({"message": "Распознаватель ещё загружается"}, status_code=503)

        content_type = (request.headers.get("content-type") or "").lower()
        start_sec = 0.0
        end_sec: float | None = None
        hint = ""
        mode = "hybrid"
        task = "composition"
        label_prefix = "Кавер / мелодия (буфер)"
        from_buffer = False
        search_id = str(request.headers.get("x-search-id") or "").strip()
        file_meta: dict = {"status": "full", "truncated": False}

        # Check concurrency BEFORE decoding any uploaded audio file so oversized/heavy decodes cannot bypass throttling!
        active_searches = int(getattr(state, "_active_search_count", 0) or 0)
        if active_searches >= MAX_CONCURRENT_SEARCHES:
            return JSONResponse(
                {"message": "Уже выполняется 2 поиска — дождитесь завершения или отмените текущий"},
                status_code=429,
            )
        state._active_search_count = active_searches + 1
        in_flight_threads: list[asyncio.Future] = []
        active_map = getattr(state, "_active_melody_searches", None)
        if not isinstance(active_map, dict):
            active_map = {}
            state._active_melody_searches = active_map
        registered_sid = ""
        work_task = None

        try:
            if "application/json" in content_type or not content_type:
                from_buffer = True
                raw_json = await _read_bounded_body(request, 256 * 1024)
                if raw_json is None:
                    return JSONResponse({"message": "Слишком большой JSON-запрос"}, status_code=413)
                try:
                    payload = json.loads(raw_json) if raw_json else {}
                except ValueError:
                    return JSONResponse({"message": "Некорректный JSON-запрос"}, status_code=400)
                if not isinstance(payload, dict):
                    return JSONResponse({"message": "Ожидался JSON-объект"}, status_code=400)
                try:
                    start_sec, end_sec = parse_melody_range(payload.get("start_sec"), payload.get("end_sec"), header_mode=False)
                except ValueError as err:
                    return JSONResponse({"message": str(err)}, status_code=400)
                hint = str(payload.get("hint") or "").strip()[:120]
                mode = str(payload.get("mode") or "hybrid").strip().lower()
                task = "recording" if str(payload.get("task") or "").strip().lower() == "recording" else "composition"
                if not search_id:
                    search_id = str(payload.get("search_id") or "").strip()
                snapshot_id = str(payload.get("snapshot_id") or "").strip()
                if snapshot_id:
                    owner_sid = verify_ui_session(state, request)
                    if owner_sid is None:
                        return JSONResponse({"message": "Требуется авторизованная сессия интерфейса"}, status_code=403)
                    snap = get_melody_snapshot_store(state).get(snapshot_id, owner_sid=owner_sid)
                    if snap is None:
                        return JSONResponse(
                            {"message": "Снимок буфера устарел — нажмите «Обновить волну»"},
                            status_code=404,
                        )
                    samples = snap["samples"]
                    rate = int(snap["rate"])
                else:
                    ring_buf = getattr(state, "ring_buffer", None)
                    avail = ring_buf.available_seconds() if ring_buf is not None else 0.0
                    if ring_buf is None or avail < 2.5:
                        return JSONResponse({"message": "В буфере пока недостаточно аудио (нужно минимум 2.5 с)"}, status_code=400)
                    window = ring_buf.get_recent(min(30.0, avail))
                    if window is None:
                        return JSONResponse({"message": "В буфере пока недостаточно аудио"}, status_code=400)
                    raw, rate, channels = window
                    samples = decode_audio(raw, channels)
                if end_sec is not None:
                    label_prefix = f"{'Поиск записи' if task == 'recording' else 'Кавер / мелодия'} ({start_sec:.0f}–{end_sec:.0f} с)"
            else:
                body = await _read_bounded_body(request, max_upload_bytes)
                if body is None:
                    return JSONResponse({"message": "Размер файла превышает лимит 20 МБ"}, status_code=413)
                if not body:
                    return JSONResponse({"message": "Файл пуст"}, status_code=400)
                filename = Path(unquote(request.headers.get("x-filename", "upload.wav"))).name or "upload.wav"
                hint = unquote(request.headers.get("x-melody-hint", "")).strip()[:120]
                mode = (request.headers.get("x-melody-mode") or "hybrid").strip().lower()
                task = "recording" if (request.headers.get("x-melody-task") or "").strip().lower() == "recording" else "composition"
                try:
                    start_sec, end_sec = parse_melody_range(
                        request.headers.get("x-start-sec"),
                        request.headers.get("x-end-sec"),
                        header_mode=True,
                    )
                except ValueError as err:
                    return JSONResponse({"message": str(err)}, status_code=400)
                try:
                    dec_fut = asyncio.ensure_future(
                        asyncio.to_thread(decode_audio_file_with_meta, body, filename, max_seconds=MAX_DECODED_SECONDS)
                    )
                    in_flight_threads.append(dec_fut)
                    samples, rate, file_meta = await dec_fut
                except AudioDurationLimitError as err:
                    return JSONResponse(
                        {
                            "message": str(err),
                            "duration_status": "exceeds_limit",
                            "original_duration_sec": round(err.original_duration_sec, 2),
                            "limit_sec": err.max_seconds,
                        },
                        status_code=400,
                    )
                except ValueError as err:
                    return JSONResponse({"message": str(err)}, status_code=400)
                except Exception:
                    return JSONResponse({"message": "Не удалось прочитать аудиофайл"}, status_code=400)
                if len(samples) / max(1, rate) > MAX_DECODED_SECONDS:
                    return JSONResponse(
                        {
                            "message": f"Аудиофайл слишком длинный ({(len(samples) / max(1, rate)) / 60:.1f} мин) — максимум 10 минут",
                            "duration_status": "exceeds_limit",
                            "limit_sec": MAX_DECODED_SECONDS,
                        },
                        status_code=400,
                    )
                label_prefix = f"{'Запись' if task == 'recording' else 'Кавер / мелодия'} · {filename}"

            total_duration = len(samples) / max(1, rate)
            if start_sec >= max(0.0, total_duration - 2.0):
                return JSONResponse(
                    {"message": f"Начало фрагмента ({start_sec:.1f} с) выходит за доступную длительность ({total_duration:.1f} с)"},
                    status_code=400,
                )
            eff_end = min(total_duration, end_sec) if end_sec is not None else total_duration
            if eff_end - start_sec < 2.5:
                return JSONResponse(
                    {"message": f"Выбранный фрагмент слишком короткий ({eff_end - start_sec:.1f} с) — нужно минимум 2.5 с"},
                    status_code=400,
                )

            if not search_id:
                search_id = secrets.token_hex(8)
            cancel_event = asyncio.Event()

            async def _execute_search() -> dict:
                privacy_mode = bool(getattr(state, "privacy_mode", False))
                offline = effective_offline(state) or mode == "local_only"
                s0 = max(0, int(round(start_sec * rate)))
                s1 = min(len(samples), int(round(eff_end * rate)))
                sliced_samples = samples[s0:s1]
                privacy_speech_present = False
                if privacy_mode and not offline:
                    probe = sliced_samples[:int(rate * 15.0)]
                    raw_probe = np.clip(probe, -32767, 32767).astype("<i2").tobytes()
                    privacy_speech_present = await detect_privacy_speech_in_pcm(
                        state, raw_probe, rate, 1, include_live_context=from_buffer,
                    )
                if cancel_event.is_set():
                    raise asyncio.CancelledError()

                if task == "recording":
                    started_rec = time.perf_counter()
                    stages_rec: list[dict] = []
                    best_rec = None
                    if catalog is not None and getattr(catalog, "index", None):
                        cat_fut = asyncio.ensure_future(asyncio.to_thread(catalog.recognize, sliced_samples, rate, strict=True))
                        in_flight_threads.append(cat_fut)
                        best_rec = await cat_fut
                        stages_rec.append({"id": "local_exact", "label": "Локальный точный отпечаток", "status": "hit" if best_rec else "miss"})
                    if cancel_event.is_set():
                        raise asyncio.CancelledError()
                    if best_rec is None and not offline and recognizer is not None:
                        if privacy_mode and privacy_speech_present:
                            stages_rec.append({"id": "privacy", "label": "Режим приватности: обнаружена речь (облако отключено)", "status": "blocked"})
                        else:
                            best_rec = await recognizer.recognize_file(sliced_samples, rate, allow_cover_fallbacks=False)
                            if not best_rec and getattr(recognizer, "last_file_block_reason", "") == "privacy_speech_skip":
                                stages_rec.append({"id": "privacy", "label": "Режим приватности: обнаружена речь (облако отключено)", "status": "blocked"})
                            else:
                                stages_rec.append({"id": "recording_scan", "label": "Поиск точной записи (Shazam / Резервные)", "status": "hit" if best_rec else "miss"})
                    # A backup engine can answer with a composition match; that is not this recording.
                    if best_rec and best_rec.get("match_kind", "recording") != "recording":
                        best_rec = None
                    return {
                        "match_kind": "recording" if best_rec else "none",
                        "best": ({**best_rec, "match_kind": "recording"} if best_rec else None),
                        "candidates": ([{**best_rec, "match_kind": "recording"}] if best_rec else []),
                        "stages": stages_rec,
                        "tip": "" if best_rec else "Точная запись не найдена — переключите задачу на «Найти композицию» для каверов и инструменталов.",
                        "elapsed_ms": round((time.perf_counter() - started_rec) * 1000.0, 1),
                    }
                context_hints = [] if (privacy_mode or offline) else _collect_context_hints(state)
                return await recognize_hybrid_melody(
                    samples,
                    rate,
                    start_sec=start_sec,
                    end_sec=end_sec,
                    hint=hint,
                    context_hints=context_hints,
                    catalog=catalog,
                    recognizer=recognizer,
                    offline=offline,
                    privacy_mode=privacy_mode,
                    privacy_speech_present=privacy_speech_present,
                )

            _drop_previous_lookup(state)
            work_task = asyncio.create_task(_execute_search())
            registered_sid = search_id
            active_map[search_id] = {"event": cancel_event, "task": work_task}
            try:
                res = await work_task
            except asyncio.CancelledError:
                return {
                    "cancelled": True,
                    "search_id": search_id,
                    "match": None,
                    "match_kind": "cancelled",
                    "match_label": "Поиск отменён",
                    "candidates": [],
                    "stages": [],
                    "tip": "",
                }

            if cancel_event.is_set():
                return {
                    "cancelled": True,
                    "search_id": search_id,
                    "match": None,
                    "match_kind": "cancelled",
                    "match_label": "Поиск отменён",
                    "candidates": [],
                    "stages": [],
                    "tip": "",
                }

            match_kind = res.get("match_kind", "none")
            best = res.get("best")
            candidates = res.get("candidates") or []
            stages = res.get("stages") or []
            tip = res.get("tip") or ""
            tier_labels = {
                "recording": "Найдена запись",
                "composition_unknown_version": "Вероятно, эта композиция",
                "ambiguous_candidates": "Есть похожие варианты",
                "none": "Совпадений по мелодии не найдено",
            }
            dur_fields = {
                "duration_status": file_meta.get("status", "full"),
                "original_duration_sec": file_meta.get("original_duration_sec", round(total_duration, 2)),
                "decoded_duration_sec": file_meta.get("decoded_duration_sec", round(total_duration, 2)),
            }

            if best is not None:
                entry = {
                    **best,
                    "time": datetime.now().strftime("%H:%M:%S"),
                    "lookup_kind": "melody",
                    "lookup_label": label_prefix,
                    "match_kind": match_kind,
                    "match_label": tier_labels[match_kind],
                    "candidates": candidates,
                }
                state.last_lookup = entry
                _record_history(state, entry, attach_live_scene=False)
                publish(state)
                return {
                    "match": entry,
                    "lookup": entry,
                    "search_id": search_id,
                    "match_kind": match_kind,
                    "match_label": tier_labels[match_kind],
                    "candidates": candidates,
                    "stages": stages,
                    "tip": tip,
                    "elapsed_ms": res.get("elapsed_ms", 0),
                    **dur_fields,
                }
            if match_kind == "ambiguous_candidates" and candidates:
                amb_card = {
                    "title": candidates[0]["title"],
                    "artist": candidates[0]["artist"],
                    "source": candidates[0].get("source") or "Поиск по мелодии",
                    "time": datetime.now().strftime("%H:%M:%S"),
                    "lookup_kind": "melody",
                    "lookup_label": label_prefix,
                    "match_kind": "ambiguous_candidates",
                    "match_label": tier_labels["ambiguous_candidates"],
                    "candidates": candidates,
                }
                state.last_lookup = amb_card
                publish(state)
                return {
                    "match": None,
                    "lookup": amb_card,
                    "search_id": search_id,
                    "match_kind": "ambiguous_candidates",
                    "match_label": tier_labels["ambiguous_candidates"],
                    "candidates": candidates,
                    "stages": stages,
                    "tip": tip,
                    "elapsed_ms": res.get("elapsed_ms", 0),
                    **dur_fields,
                }
            return {
                "match": None,
                "search_id": search_id,
                "match_kind": "none",
                "match_label": tier_labels["none"],
                "candidates": [],
                "stages": stages,
                "tip": tip,
                "elapsed_ms": res.get("elapsed_ms", 0),
                **dur_fields,
            }
        finally:
            _forget_search(active_map, registered_sid, work_task)
            _release_search_slot_when_settled(state, in_flight_threads)

    return router
