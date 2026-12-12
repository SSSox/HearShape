from collections import deque
from contextlib import closing
from datetime import datetime, timedelta
import inspect
import queue
import threading
import time

import numpy as np
import pyaudiowpatch as pyaudio

from logging_setup import get_logger
from viz_audio import VisualAudioAnalyzer, silence_frame

log = get_logger("capture")

_DEVICES_LOCK = threading.Lock()
_CACHED_DEVICES: list[dict] = [{
    "id": "default",
    "name": "Default System Audio (Loopback)",
    "kind": "loopback",
    "is_default": True,
}]
_DEVICES_LOADED = False
_CURRENT_DEVICE_NAME = ""
_CURRENT_DEVICE_ID = ""
_CURRENT_DEVICE_FALLBACK = False


def current_device_name() -> str:
    with _DEVICES_LOCK:
        return _CURRENT_DEVICE_NAME


def current_device_info() -> dict:
    """Return actual active WASAPI capture device id, name, and whether fallback occurred."""
    with _DEVICES_LOCK:
        return {
            "id": _CURRENT_DEVICE_ID,
            "name": _CURRENT_DEVICE_NAME,
            "fallback": _CURRENT_DEVICE_FALLBACK,
        }

WINDOW_SECONDS = 12
STEP_SECONDS = 1.8
SHORT_WINDOW_SECONDS = 6
FIRST_WINDOW_SECONDS = 2.6
SILENCE_RMS = 45
GAP_RMS = 55
GAP_BLOCKS = 6          # 0.6 s low-energy pause -> hard track boundary (avoids wiping buffer on 0.4s musical breaks)
SOFT_DIP_BLOCKS = 2     # 0.2 s deep relative -22 dB drop -> soft track-skip hint (keeps buffer, flags fresh tail)
SOFT_DIP_COOLDOWN_BLOCKS = 50  # 5.0 s minimum spacing between soft-dip hints so dynamic songs don't spam re-checks
DEFAULT_DEVICE_RECHECK_BLOCKS = 100  # 10 s of silence
SILENCE_BLOCKS = 32     # 3.2 s true silence before switching status to "Waiting for audio…" (tolerates dramatic pauses)
MIN_TAIL_BLOCKS = 35    # 3.5 s minimum trailing clip to check when a track ends abruptly
NEW_TAIL_BLOCKS = 10    # 1.0 s of fresh audio since last check
MIN_ACTIVE_FOR_GAP = 15 # 1.5 s of music before a dip counts as an inter-track gap


def _enumerate_devices(audio: pyaudio.PyAudio) -> list[dict]:
    """Enumerate WASAPI loopback and microphone devices using an existing PyAudio instance."""
    devices = [{
        "id": "default",
        "name": "Default System Audio (Loopback)",
        "kind": "loopback",
        "is_default": True,
    }]
    try:
        try:
            wasapi_index = audio.get_host_api_info_by_type(pyaudio.paWASAPI)["index"]
        except OSError:
            wasapi_index = None
        try:
            default_lb = audio.get_default_wasapi_loopback()
            default_lb_index = int(default_lb["index"])
        except (OSError, LookupError, ValueError):
            default_lb_index = -1

        seen = set()
        for idx in range(audio.get_device_count()):
            info = audio.get_device_info_by_index(idx)
            if wasapi_index is not None and info.get("hostApi") != wasapi_index:
                continue
            is_lb = bool(info.get("isLoopbackDevice"))
            max_in = int(info.get("maxInputChannels", 0))
            if not is_lb and max_in <= 0:
                continue
            name = str(info.get("name", f"Device {idx}")).strip()
            key = (is_lb, name)
            if key in seen:
                continue
            seen.add(key)
            devices.append({
                "id": str(idx),
                "name": name,
                "kind": "loopback" if is_lb else "microphone",
                "is_default": idx == default_lb_index,
                "channels": max_in,
                "rate": int(info.get("defaultSampleRate", 48000)),
            })
    except (OSError, ValueError, LookupError):
        pass
    return devices


def list_audio_devices() -> list[dict]:
    """Return cached WASAPI loopback outputs and input microphones without colliding with capture PortAudio."""
    with _DEVICES_LOCK:
        return [dict(item) for item in _CACHED_DEVICES]


def diagnose_audio_devices(*, selected_id: str = "default", status: str = "", playback_state: str = "waiting", recent_seconds: float = 0.0) -> dict:
    """Inspect cached WASAPI loopback, microphones, and Voicemeeter devices and return actionable diagnostics."""
    devices = list_audio_devices()
    active = current_device_info()
    selectable = [d for d in devices if d.get("id") != "default"]
    loopbacks = [d for d in selectable if d.get("kind") == "loopback"]
    mics = [d for d in selectable if d.get("kind") == "microphone"]
    voicemeeter = [
        d for d in selectable
        if any(tok in str(d.get("name", "")).lower() for tok in ("voicemeeter", "vb-audio", "cable input", "cable output"))
    ]
    default_lb = next((d for d in loopbacks if d.get("is_default")), loopbacks[0] if loopbacks else None)
    status_low = str(status or "").lower()
    if "unavailable" in status_low or "waiting for windows audio" in status_low or not selectable:
        state_code = "disconnected"
    elif active.get("fallback"):
        state_code = "device_fallback"
    elif playback_state == "paused":
        state_code = "paused"
    elif playback_state in ("listening", "identifying", "playing") or recent_seconds >= 0.5:
        state_code = "signal_ok"
    else:
        state_code = "no_signal"

    checks = [
        {
            "id": "loopback",
            "ok": bool(loopbacks),
            "count": len(loopbacks),
            "default_name": default_lb.get("name", "") if default_lb else "",
        },
        {
            "id": "microphone",
            "ok": bool(mics),
            "count": len(mics),
            "names": [m.get("name", "") for m in mics[:6]],
        },
        {
            "id": "voicemeeter",
            "detected": bool(voicemeeter),
            "count": len(voicemeeter),
            "recommended_id": str(voicemeeter[0].get("id", "")) if voicemeeter else "",
            "names": [v.get("name", "") for v in voicemeeter[:6]],
        },
    ]
    return {
        "state": state_code,
        "selected_id": str(selected_id or "default"),
        "active_device": active,
        "total_devices": len(selectable),
        "loopback_count": len(loopbacks),
        "microphone_count": len(mics),
        "voicemeeter_detected": bool(voicemeeter),
        "checks": checks,
    }


def _resolve_device(audio: pyaudio.PyAudio, device_id: str):
    if not device_id or device_id == "default":
        return audio.get_default_wasapi_loopback()
    try:
        idx = int(device_id)
        info = audio.get_device_info_by_index(idx)
        if int(info.get("maxInputChannels", 0)) > 0:
            return info
    except (ValueError, OSError, LookupError):
        pass
    return audio.get_default_wasapi_loopback()


def compute_viz_frame(raw, rate, channels, *, n_bins=48, prev_bass_ema=0.0):
    """One-shot spectrum for callers without a continuous capture stream."""
    if not raw or rate <= 0 or channels <= 0 or len(raw) < 128 * channels:
        frame = silence_frame()
        next_bass = prev_bass_ema * 0.85
    else:
        frame = VisualAudioAnalyzer(rate, channels).read(raw)
        next_bass = prev_bass_ema * 0.78 + frame["bass"] * 0.22
    if n_bins != len(frame["bins"]):
        frame["bins"] = np.interp(
            np.linspace(0, 1, n_bins), np.linspace(0, 1, len(frame["bins"])), frame["bins"],
        ).round(3).tolist()
    return frame, next_bass


class _CallbackAudioStream:
    """Non-blocking PortAudio callback wrapper: off-thread 30fps FFT viz + gapless PCM + pause silence timeout."""

    def __init__(self, audio: pyaudio.PyAudio, *, device_index: int, channels: int, rate: int, block: int, on_viz=None):
        self._block_bytes = block * channels * 2
        self._silence = bytes(self._block_bytes)
        self._poll_timeout = max(0.08, block / max(1, rate))
        # Only synthesize silence after PortAudio callbacks have genuinely stopped (>= 0.32s idle)
        self._idle_silence_after = max(0.32, (block / max(1, rate)) * 3.2)
        self._queue: queue.Queue[bytes] = queue.Queue(maxsize=48)
        self._closed = False
        self._on_viz = on_viz
        self._accum = bytearray()
        self._last_cb_mono = 0.0
        self._viz_queue: queue.Queue[tuple[bytes, float] | None] | None = None
        self._viz_thread: threading.Thread | None = None

        if on_viz is not None:
            self._viz_queue = queue.Queue(maxsize=1)

            analyzer = VisualAudioAnalyzer(rate, channels)

            def _viz_worker():
                while not self._closed:
                    try:
                        chunk = self._viz_queue.get(timeout=0.2)
                    except queue.Empty:
                        continue
                    if chunk is None or self._closed:
                        break
                    try:
                        wanted = getattr(on_viz, "wanted", None)
                        if wanted is None or wanted():  # no open window: skip the FFT
                            on_viz(analyzer.read(*chunk))
                    except Exception:
                        pass

            self._viz_thread = threading.Thread(target=_viz_worker, name="hearshape-viz", daemon=True)
            self._viz_thread.start()

        # Exact divisor of 100ms block (4800/3=1600 -> 33.3ms = 30 FPS; 4410/3=1470 -> 30 FPS)
        cb_frames = max(256, block // 3)

        def _callback(in_data, frame_count, time_info, status_flags):
            if not self._closed and in_data:
                now = time.monotonic()
                prev = self._last_cb_mono
                self._last_cb_mono = now
                if prev > 0.0 and (now - prev) > 0.35:
                    # Drop stale partial tail from before a pause so tracks never splice together
                    self._accum.clear()
                raw_chunk = bytes(in_data)
                if self._viz_queue is not None:
                    try:
                        self._viz_queue.put_nowait((raw_chunk, now))
                    except queue.Full:
                        try:
                            self._viz_queue.get_nowait()
                        except queue.Empty:
                            pass
                        try:
                            self._viz_queue.put_nowait((raw_chunk, now))
                        except queue.Full:
                            pass
                self._accum.extend(raw_chunk)
                while len(self._accum) >= self._block_bytes:
                    pkt = bytes(self._accum[:self._block_bytes])
                    del self._accum[:self._block_bytes]
                    try:
                        self._queue.put_nowait(pkt)
                    except queue.Full:
                        try:
                            self._queue.get_nowait()
                        except queue.Empty:
                            pass
                        try:
                            self._queue.put_nowait(pkt)
                        except queue.Full:
                            pass
            return (None, pyaudio.paContinue)

        try:
            self._stream = audio.open(
                format=pyaudio.paInt16,
                channels=channels,
                rate=rate,
                input=True,
                input_device_index=device_index,
                frames_per_buffer=cb_frames,
                stream_callback=_callback,
            )
            self._stream.start_stream()
        except BaseException:
            self._closed = True  # lets the visualizer thread exit
            raise

    def read(self, _block: int) -> bytes:
        while not self._closed:
            try:
                return self._queue.get(timeout=self._poll_timeout)
            except queue.Empty:
                # NEVER splice synthetic silence into a live stream while callbacks are still arriving!
                if self._last_cb_mono > 0.0 and (time.monotonic() - self._last_cb_mono) < self._idle_silence_after:
                    continue
                # Windows WASAPI loopback emits no packets when all audio pauses/mutes -> synthesize true silence!
                if self._on_viz is not None:
                    try:
                        self._on_viz(silence_frame())
                    except Exception:
                        pass
                return self._silence
        return self._silence

    def close(self) -> None:
        self._closed = True
        if self._viz_queue is not None:
            try:
                self._viz_queue.put_nowait(None)
            except queue.Full:
                try:
                    self._viz_queue.get_nowait()
                except queue.Empty:
                    pass
                try:
                    self._viz_queue.put_nowait(None)
                except queue.Full:
                    pass
        try:
            if self._stream.is_active():
                self._stream.stop_stream()
        except Exception:
            pass
        try:
            self._stream.close()
        except Exception:
            pass


def _viz_with_source(on_viz, source):
    """Tag each frame with its device and keep `wanted`, which lets the reader skip the FFT with no viewer."""
    def publish_viz(frame):
        on_viz(frame | {"_source": source})

    publish_viz.wanted = getattr(on_viz, "wanted", None)
    return publish_viz


def capture_audio(
    stop,
    on_status,
    on_window,
    get_device=None,
    device_changed=None,
    on_level=None,
    on_viz=None,
    on_pcm=None,
    paused_event=None,
):
    global _CACHED_DEVICES, _DEVICES_LOADED, _CURRENT_DEVICE_NAME, _CURRENT_DEVICE_ID, _CURRENT_DEVICE_FALLBACK
    _was_prolonged_silence = [False]
    _prev_device_key = [""]
    while not stop.is_set():
        if paused_event is not None and paused_event.is_set():
            _was_prolonged_silence[0] = False
            log.info("Audio capture stream closed (listening paused)")
            while not stop.is_set() and paused_event.is_set():
                stop.wait(0.15)
            if device_changed is not None:
                device_changed.clear()
            continue
        if device_changed is not None:
            if device_changed.is_set():
                _was_prolonged_silence[0] = False
            device_changed.clear()
        device_id = get_device() if get_device else "default"
        try:
            with pyaudio.PyAudio() as audio:
                enumerated = _enumerate_devices(audio)
                device = _resolve_device(audio, device_id)
                dev_name = str(device.get("name", "")).strip()
                dev_idx_str = str(device.get("index", ""))
                fell_back = bool(device_id and device_id != "default" and dev_idx_str != str(device_id))
                with _DEVICES_LOCK:
                    _CACHED_DEVICES = enumerated
                    _DEVICES_LOADED = True
                    _CURRENT_DEVICE_NAME = dev_name
                    _CURRENT_DEVICE_ID = dev_idx_str
                    _CURRENT_DEVICE_FALLBACK = fell_back
                log.debug("Enumerated %d selectable audio devices", len(enumerated) - 1)
                channels = max(1, int(device["maxInputChannels"]))
                rate = int(device["defaultSampleRate"])
                block = max(1, rate // 10)
                isolated_candidate = bool(device.get("isLoopbackDevice")) and not any(
                    item["is_default"] and item["id"] == str(device["index"]) for item in enumerated
                ) and device_id != "default"
                source = str(device["index"]), dev_name, isolated_candidate

                publish_viz = _viz_with_source(on_viz, source) if on_viz is not None else None

                stream = _CallbackAudioStream(
                    audio,
                    device_index=int(device["index"]),
                    channels=channels,
                    rate=rate,
                    block=block,
                    on_viz=publish_viz,
                )
                with closing(stream):
                    cur_key = f"{dev_idx_str}:{dev_name}"
                    if _was_prolonged_silence[0] and cur_key == _prev_device_key[0]:
                        log.debug(
                            "Audio capture refreshed during silence: %s (%d ch, %d Hz)",
                            device.get("name", "unknown"), channels, rate,
                        )
                    else:
                        log.info(
                            "Audio capture started: %s (%d ch, %d Hz, block=%d)",
                            device.get("name", "unknown"), channels, rate, block,
                        )
                    _prev_device_key[0] = cur_key
                    if not _was_prolonged_silence[0]:
                        on_status("Listening")
                    _was_prolonged_silence[0] = bool(read_windows(
                        stream,
                        stop,
                        on_status,
                        on_window,
                        block,
                        rate,
                        channels,
                        device_changed=device_changed,
                        on_level=on_level,
                        on_pcm=on_pcm,
                        start_silent=_was_prolonged_silence[0],
                        paused_event=paused_event,
                        allow_silent_refresh=(device_id == "default"),
                    ))
        except Exception as error:  # anything else would end the thread while the UI still says "Listening"
            if not stop.is_set():
                if isinstance(error, (OSError, ValueError, LookupError)):
                    log.warning("Audio capture unavailable: %s", error)
                else:
                    log.exception("Audio capture failed; reopening the stream")
                on_status("Waiting for Windows audio output…")
                stop.wait(1.5)


def _accepts_meta(callback) -> bool:
    try:
        sig = inspect.signature(callback)
    except (TypeError, ValueError):
        return False
    params = list(sig.parameters.values())
    if any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params):
        return True
    return len(params) >= 5


def read_windows(
    stream,
    stop,
    on_status,
    on_window,
    block,
    rate,
    channels,
    device_changed=None,
    on_level=None,
    on_pcm=None,
    start_silent: bool = False,
    paused_event=None,
    allow_silent_refresh: bool = True,
):
    window_blocks = int(round(rate * WINDOW_SECONDS / block))
    step_blocks = max(1, int(round(rate * STEP_SECONDS / block)))
    short_blocks = max(1, int(round(rate * SHORT_WINDOW_SECONDS / block)))
    first_blocks = max(1, int(round(rate * FIRST_WINDOW_SECONDS / block)))

    pass_meta = _accepts_meta(on_window)
    frames = deque(maxlen=window_blocks)
    blocks_since_lookup = 0
    lookups = 0
    quiet = SILENCE_BLOCKS if start_silent else 0
    gap = 0
    soft_dip = 0
    soft_dip_cooldown = 0
    active_blocks = 0
    active_rms_ema = 0.0
    segment_id = 1
    boundary_pending = True
    soft_boundary_pending = False
    blocks_since_soft_dip = 0
    level_tick = 0

    def emit(captured_at, raw_bytes, *, boundary=False, soft_boundary=False, trailing=False, rms=0.0):
        duration = len(raw_bytes) / max(1, 2 * channels * rate)
        if pass_meta:
            meta = {
                "segment_id": segment_id,
                "boundary": boundary,
                "soft_boundary": soft_boundary,
                "trailing": trailing,
                "duration": round(duration, 2),
                "window_index": lookups,
                "rms": round(float(rms), 1),
            }
            on_window(captured_at, raw_bytes, rate, channels, meta)
        else:
            on_window(captured_at, raw_bytes, rate, channels)

    while not stop.is_set():
        if paused_event is not None and paused_event.is_set():
            return False
        if device_changed is not None and device_changed.is_set():
            return False

        try:
            raw = stream.read(block)
        except OSError as err:
            # Handle transient buffer overflow without tearing down the WASAPI stream.
            if getattr(err, "errno", None) == -9981 or "overflow" in str(err).lower():
                log.debug("WASAPI input buffer overflow; resetting capture window")
                frames.clear()
                blocks_since_lookup = 0
                continue
            raise
        if stop.is_set() or (paused_event is not None and paused_event.is_set()):
            return False

        samples = np.frombuffer(raw, dtype="<i2").astype(np.float32)
        mean_sq = float(np.mean(samples ** 2)) if len(samples) else 0.0
        rms = float(np.sqrt(mean_sq))

        if on_level is not None:
            level_tick += 1
            if level_tick >= 2:
                level_tick = 0
                # Map RMS to 0..1 perceptual level
                norm_level = min(1.0, max(0.0, (np.log1p(rms) - 3.5) / 6.5))
                on_level(norm_level)

        is_silent = mean_sq < SILENCE_RMS ** 2
        is_dip = mean_sq < GAP_RMS ** 2
        rel_dip_threshold = max(GAP_RMS, active_rms_ema * 0.08) if active_rms_ema > 500.0 else GAP_RMS
        is_rel_dip = rms < rel_dip_threshold
        if soft_dip_cooldown > 0:
            soft_dip_cooldown -= 1

        if is_silent:
            quiet += 1
            gap += 1
            soft_dip += 1
            if quiet == SILENCE_BLOCKS:
                # A song can end between two scheduled checks: flush any un-checked trailing audio.
                silent_tail = quiet - 1
                trailing = list(frames)[:-silent_tail] if silent_tail < len(frames) else []
                if len(trailing) >= MIN_TAIL_BLOCKS and (
                    not lookups or blocks_since_lookup - silent_tail >= NEW_TAIL_BLOCKS
                ):
                    end = datetime.now() - timedelta(seconds=quiet * block / rate)
                    emit(end, b"".join(trailing[-short_blocks:]), trailing=True, rms=rms)
                frames.clear()
                blocks_since_lookup = 0
                lookups = 0
                active_blocks = 0
                active_rms_ema = 0.0
                soft_dip = 0
                soft_boundary_pending = False
                segment_id += 1
                boundary_pending = True
                log.debug("Sustained silence (%.1fs); switching to waiting state (next segment=%d)",
                          quiet * block / rate, segment_id)
                on_status("Waiting for audio…")
            if allow_silent_refresh and quiet >= DEFAULT_DEVICE_RECHECK_BLOCKS:
                return True  # The user may have switched the output device: reopen the default one, no status flap.
            if quiet >= SILENCE_BLOCKS:
                continue
        else:
            if quiet >= SILENCE_BLOCKS:
                on_status("Listening")
            quiet = 0

            if is_dip:
                gap += 1
                soft_dip += 1
            else:
                # Hard inter-track pause (0.4 s .. 3.4 s) after active music -> clean segment reset.
                if GAP_BLOCKS <= gap < SILENCE_BLOCKS and active_blocks >= MIN_ACTIVE_FOR_GAP:
                    dip_tail = gap
                    trailing = list(frames)[:-dip_tail] if dip_tail < len(frames) else []
                    if len(trailing) >= MIN_TAIL_BLOCKS and (
                        not lookups or blocks_since_lookup - dip_tail >= NEW_TAIL_BLOCKS
                    ):
                        end = datetime.now() - timedelta(seconds=gap * block / rate)
                        emit(end, b"".join(trailing[-short_blocks:]), trailing=True, rms=rms)
                    log.debug("Inter-track dip detected (%.2fs after %.1fs active); new segment=%d",
                              gap * block / rate, active_blocks * block / rate, segment_id + 1)
                    frames.clear()
                    blocks_since_lookup = 0
                    lookups = 0
                    active_blocks = 0
                    active_rms_ema = 0.0
                    soft_dip = 0
                    soft_boundary_pending = False
                    segment_id += 1
                    boundary_pending = True
                elif is_rel_dip:
                    soft_dip += 1
                else:
                    # Soft relative dip (0.2 s .. 0.59 s, deep -22 dB drop followed by strong attack) -> likely track skip!
                    if (
                        SOFT_DIP_BLOCKS <= soft_dip < SILENCE_BLOCKS
                        and soft_dip_cooldown <= 0
                        and active_blocks >= MIN_ACTIVE_FOR_GAP
                        and rms > active_rms_ema * 0.30
                    ):
                        log.debug(
                            "Micro-dip transition detected (%.2fs drop, rms=%.0f vs ema=%.0f); flagging fast re-check",
                            soft_dip * block / rate, rms, active_rms_ema,
                        )
                        soft_boundary_pending = True
                        blocks_since_soft_dip = 0
                        soft_dip_cooldown = SOFT_DIP_COOLDOWN_BLOCKS
                    soft_dip = 0
                    if active_rms_ema <= 0.0:
                        active_rms_ema = rms
                    else:
                        active_rms_ema = 0.92 * active_rms_ema + 0.08 * rms
                gap = 0
                active_blocks += 1

        frames.append(raw)
        if on_pcm is not None:
            on_pcm(raw, rate, channels)
        blocks_since_lookup += 1
        if soft_boundary_pending:
            blocks_since_soft_dip += 1

        # Trigger immediately once 3.5 s of post-micro-dip audio is ready, or on normal progressive schedule.
        soft_ready = soft_boundary_pending and blocks_since_soft_dip >= first_blocks
        normal_ready = len(frames) >= first_blocks and (not lookups or blocks_since_lookup >= step_blocks)

        if quiet == 0 and (soft_ready or normal_ready):
            if soft_ready:
                length = min(len(frames), max(first_blocks, blocks_since_soft_dip))
            elif lookups == 0:
                length = first_blocks
            elif lookups == 1:
                length = min(len(frames), short_blocks)
            elif lookups % 3 == 2:
                length = min(len(frames), short_blocks)
            else:
                length = min(len(frames), window_blocks)
            emit(
                datetime.now(),
                b"".join(list(frames)[-length:]),
                boundary=boundary_pending,
                soft_boundary=soft_ready,
                rms=rms,
            )
            boundary_pending = False
            if soft_ready:
                soft_boundary_pending = False
                blocks_since_soft_dip = 0
            blocks_since_lookup = 0
            lookups += 1
