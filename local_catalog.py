"""Match audio snippets against user recordings and an auto-learning local fingerprint cache."""

from collections import Counter, defaultdict
import gzip
import importlib.util
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import threading
import time
import wave
import zlib

import numpy as np

from enrichment import has_catalog_metadata
from logging_setup import get_logger
from media_decoder import (
    MF_SUPPORTED_EXTENSIONS,
    decode_bytes_media_foundation,
    decode_file_media_foundation,
    is_media_foundation_available,
)
from melody_matcher import dequantize_chroma, extract_chroma_sequence, match_melody_candidates, quantize_chroma
from native_dsp import extract_fingerprints_native

log = get_logger("local_catalog")

RATE = 8000
FRAME = 1024
HOP = 256
WINDOW = np.hanning(FRAME).astype(np.float32)
FREQUENCY_BANDS = ((16, 48), (48, 112), (112, 224), (224, 384))
EXTRA_AUDIO_EXTENSIONS = (".mp3", ".flac", ".ogg", ".m4a", ".aac", ".opus")
MAX_POSTINGS = 120
MAX_LEARNED_TRACKS = 500
MAX_LEARNED_SEGMENTS_PER_TRACK = 6
CACHE_VERSION = 5


def fingerprints(samples: np.ndarray, rate: int):
    """Yield ((band, peak_before, peak_after), frame_idx) spectral landmarks."""
    if len(samples) == 0 or rate <= 0:
        return
    native = extract_fingerprints_native(samples, rate)
    if native is not None:
        packed_arr, frame_arr = native
        for packed, frame in zip(packed_arr.tolist(), frame_arr.tolist()):
            yield ((packed >> 20) & 0x3, (packed >> 10) & 0x3FF, packed & 0x3FF), frame
        return
    if rate != RATE:
        out_len = len(samples) * RATE // rate
        if out_len < FRAME + 4 * HOP:
            return
        positions = np.arange(out_len, dtype=np.float64) * (rate / RATE)
        left = positions.astype(np.intp)
        weight = (positions - left).astype(np.float32)
        right = np.minimum(left + 1, len(samples) - 1)
        samples = samples[left] * (1.0 - weight) + samples[right] * weight
    if len(samples) < FRAME + 4 * HOP:
        return

    frames = np.lib.stride_tricks.sliding_window_view(samples, FRAME)[::HOP]
    for start in range(0, len(frames) - 4, 256):
        end = min(start + 256, len(frames) - 4)
        spectrum = np.abs(np.fft.rfft(frames[start:end + 4] * WINDOW))
        peaks = np.stack([
            spectrum[:, low:high].argmax(axis=1) + low
            for low, high in FREQUENCY_BANDS
        ], axis=1)
        for frame in np.flatnonzero(spectrum[:end - start].max(axis=1) > 1000):
            for band, (before, after) in enumerate(zip(peaks[frame], peaks[frame + 4])):
                yield (band, int(before), int(after)), start + int(frame)


def _decode_extra_audio(path: Path) -> tuple[np.ndarray, int] | None:
    """Decode non-WAV audio files via PyAV or ffmpeg when available."""
    try:
        import av  # type: ignore
        with av.open(str(path)) as container:
            stream = next((s for s in container.streams if s.type == "audio"), None)
            if stream is None:
                return None
            resampler = av.audio.resampler.AudioResampler(format="s16", layout="mono", rate=RATE)
            chunks = []
            total_samples = 0
            max_samples = 600 * RATE
            for frame in container.decode(stream):
                for resampled in resampler.resample(frame):
                    arr = resampled.to_ndarray().reshape(-1).astype(np.float32)
                    chunks.append(arr)
                    total_samples += len(arr)
                    if total_samples >= max_samples:
                        break
                if total_samples >= max_samples:
                    break
            if not chunks:
                return None
            return np.concatenate(chunks)[:max_samples], RATE
    except Exception:
        pass

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        try:
            proc = subprocess.run(
                [
                    # Only the file itself: a playlist-like file must not make ffmpeg open other files or addresses.
                    ffmpeg, "-v", "error", "-protocol_whitelist", "file", "-i", str(path),
                    "-t", "600", "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-",
                ],
                capture_output=True,
                timeout=20,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout:
                usable = (len(proc.stdout) // 2) * 2
                return np.frombuffer(proc.stdout[:usable], dtype="<i2").astype(np.float32), RATE
        except (OSError, subprocess.SubprocessError):
            pass

    if is_media_foundation_available() and path.suffix.lower() in MF_SUPPORTED_EXTENSIONS:
        try:
            return decode_file_media_foundation(path, max_seconds=600.0)
        except Exception:
            return None
    return None


def supported_upload_formats() -> dict:
    """Inspect actually available audio decoders in the current runtime."""
    has_pyav = importlib.util.find_spec("av") is not None
    has_ffmpeg = shutil.which("ffmpeg") is not None
    has_mf = is_media_foundation_available()
    decoders = ["wav"]
    if has_pyav:
        decoders.append("pyav")
    if has_ffmpeg:
        decoders.append("ffmpeg")
    if has_mf:
        decoders.append("media_foundation")
    has_extra = has_pyav or has_ffmpeg or has_mf
    if has_pyav or has_ffmpeg:
        extensions = [".wav", *EXTRA_AUDIO_EXTENSIONS]
        label = "WAV / MP3 / FLAC / OGG / M4A"
    elif has_mf:
        extensions = [".wav", ".mp3", ".m4a", ".aac", ".flac", ".wma", ".mp4"]
        label = "WAV / MP3 / M4A / AAC / FLAC"
    else:
        extensions = [".wav"]
        label = "WAV"
    accept_parts = list(extensions) + (["audio/*"] if has_extra else ["audio/wav", "audio/x-wav"])
    return {
        "extensions": extensions,
        "extra_decoders": has_extra,
        "decoders": decoders,
        "accept": ",".join(accept_parts),
        "label": label,
    }


class AudioDurationLimitError(ValueError):
    """Raised when an uploaded audio file exceeds the maximum allowed duration."""

    def __init__(self, original_duration_sec: float, max_seconds: float):
        self.original_duration_sec = float(original_duration_sec)
        self.max_seconds = float(max_seconds)
        super().__init__(
            f"Аудиофайл слишком длинный ({self.original_duration_sec / 60:.1f} мин / "
            f"{int(round(self.original_duration_sec))} с) — максимум {int(round(self.max_seconds / 60))} минут"
        )


def decode_audio_file_with_meta(
    data: bytes,
    filename: str = "upload.wav",
    *,
    max_seconds: float = 600.0,
) -> tuple[np.ndarray, int, dict]:
    """Decode uploaded audio into mono float32 with explicit original duration and limit checks."""
    import io
    if not data:
        raise ValueError("Файл пуст")
    ext = Path(filename).suffix.lower()
    cap_sec = max(10.0, float(max_seconds))

    if ext == ".wav" or data[:4] == b"RIFF":
        try:
            with wave.open(io.BytesIO(data), "rb") as audio:
                channels = audio.getnchannels()
                rate = audio.getframerate()
                width = audio.getsampwidth()
                if width != 2 or channels not in (1, 2) or not 8000 <= rate <= 192000:
                    raise ValueError("Неподдерживаемый формат WAV (ожидается 16-бит PCM, моно или стерео, 8–192 кГц)")
                nframes = max(0, int(audio.getnframes()))
                orig_dur = nframes / float(rate)
                if orig_dur > cap_sec + 1e-3:
                    raise AudioDurationLimitError(orig_dur, cap_sec)
                frames = audio.readframes(nframes)
        except ValueError:
            raise
        except (wave.Error, EOFError, OSError, struct.error) as err:
            raise ValueError("Повреждённый или некорректный WAV-файл") from err
        frame_bytes = width * channels
        usable = (len(frames) // frame_bytes) * frame_bytes
        if usable == 0:
            raise ValueError("WAV-файл повреждён или не содержит аудиоданных")
        samples = np.frombuffer(frames[:usable], dtype="<i2").reshape(-1, channels).mean(axis=1, dtype=np.float32)
        dec_dur = len(samples) / float(rate)
        # A cut-off file declares more audio than it holds.
        cut_off = len(samples) < nframes
        return samples, rate, {
            "status": "truncated" if cut_off else "full",
            "truncated": cut_off,
            "original_duration_sec": round(orig_dur, 2),
            "decoded_duration_sec": round(dec_dur, 2),
            "limit_sec": cap_sec,
        }

    attempted_decoder = False
    probe_cap = cap_sec + 1.0

    # Try PyAV on in-memory bytes
    if importlib.util.find_spec("av") is not None:
        attempted_decoder = True
        try:
            import av  # type: ignore
            with av.open(io.BytesIO(data)) as container:
                stream = next((s for s in container.streams if s.type == "audio"), None)
                if stream is not None:
                    orig_dur = None
                    if getattr(container, "duration", None):
                        orig_dur = float(container.duration) / 1_000_000.0
                    elif getattr(stream, "duration", None) and getattr(stream, "time_base", None):
                        orig_dur = float(stream.duration * stream.time_base)
                    if orig_dur is not None and orig_dur > cap_sec + 0.5:
                        raise AudioDurationLimitError(orig_dur, cap_sec)
                    resampler = av.audio.resampler.AudioResampler(format="s16", layout="mono", rate=16000)
                    chunks = []
                    total = 0
                    limit_samples = int(round(probe_cap * 16000))
                    for frame in container.decode(stream):
                        for resampled in resampler.resample(frame):
                            arr = resampled.to_ndarray().reshape(-1).astype(np.float32)
                            chunks.append(arr)
                            total += len(arr)
                            if total >= limit_samples:
                                break
                        if total >= limit_samples:
                            break
                    if chunks:
                        merged = np.concatenate(chunks)
                        dec_dur = len(merged) / 16000.0
                        if dec_dur > cap_sec + 0.25:
                            raise AudioDurationLimitError(orig_dur or dec_dur, cap_sec)
                        return merged, 16000, {
                            "status": "full",
                            "truncated": False,
                            "original_duration_sec": round(orig_dur or dec_dur, 2),
                            "decoded_duration_sec": round(dec_dur, 2),
                            "limit_sec": cap_sec,
                        }
        except AudioDurationLimitError:
            raise
        except Exception:
            pass

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        attempted_decoder = True
        try:
            proc = subprocess.run(
                [ffmpeg, "-v", "error", "-protocol_whitelist", "pipe", "-i", "pipe:0", "-t", str(int(probe_cap)), "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
                input=data,
                capture_output=True,
                timeout=30,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout:
                usable = (len(proc.stdout) // 2) * 2
                if usable > 0:
                    samples = np.frombuffer(proc.stdout[:usable], dtype="<i2").astype(np.float32)
                    dec_dur = len(samples) / 16000.0
                    if dec_dur > cap_sec + 0.25:
                        raise AudioDurationLimitError(dec_dur, cap_sec)
                    return samples, 16000, {
                        "status": "full",
                        "truncated": False,
                        "original_duration_sec": round(dec_dur, 2),
                        "decoded_duration_sec": round(dec_dur, 2),
                        "limit_sec": cap_sec,
                    }
        except AudioDurationLimitError:
            raise
        except (OSError, subprocess.SubprocessError):
            pass

    if is_media_foundation_available() and (ext in MF_SUPPORTED_EXTENSIONS or not ext):
        attempted_decoder = True
        try:
            samples, rate = decode_bytes_media_foundation(data, suffix=ext or ".mp3", max_seconds=probe_cap)
            dec_dur = len(samples) / float(max(1, rate))
            if dec_dur > cap_sec + 0.25:
                raise AudioDurationLimitError(dec_dur, cap_sec)
            return samples, rate, {
                "status": "full",
                "truncated": False,
                "original_duration_sec": round(dec_dur, 2),
                "decoded_duration_sec": round(dec_dur, 2),
                "limit_sec": cap_sec,
            }
        except AudioDurationLimitError:
            raise
        except Exception:
            pass

    if attempted_decoder:
        raise ValueError(f"Не удалось декодировать файл {ext or '(без расширения)'}: файл повреждён или не содержит аудио")
    if ext in EXTRA_AUDIO_EXTENSIONS:
        raise ValueError(f"Формат {ext.upper()} сейчас недоступен: не установлены декодеры ffmpeg или PyAV. Загрузите WAV-файл.")
    raise ValueError(f"Неподдерживаемый формат {ext or '(неизвестный)'}. Поддерживается WAV (для MP3/FLAC/OGG установите ffmpeg или PyAV).")


def decode_audio_file_bytes(data: bytes, filename: str = "upload.wav") -> tuple[np.ndarray, int]:
    """Decode uploaded WAV (or other audio formats if ffmpeg/PyAV/Media Foundation available) into mono float32."""
    samples, rate, _ = decode_audio_file_with_meta(data, filename, max_seconds=600.0)
    return samples, rate


LEARNED_VERSIONS = ("cover", "edit")  # another performance; the recording slowed, sped up or drowned in noise
REMEMBERED_COVER_SOURCE = "Кавер / Local cache"


def _track_key(title: str, artist: str, version: str = "") -> tuple[str, ...]:
    key = (title.casefold(), artist.casefold())
    return (*key, version) if version else key


class LocalCatalog:
    """Indexes user audio files plus an auto-learning cache of recently recognized tracks."""

    def __init__(self, directory: Path | None, stop=None, cache_path: Path | None = None):
        self._lock = threading.RLock()
        self.tracks: list[dict] = []
        self.index: dict[tuple[int, int, int], list[tuple[int, int]]] = defaultdict(list)
        self._track_keys: dict[tuple[str, ...], int] = {}
        self._learned_segments: dict[int, int] = {}
        self._learned_landmarks: dict[int, list[tuple[int, int, int, int]]] = {}
        self._melody_chroma: dict[int, np.ndarray] = {}
        self._cache_path = cache_path
        self._dirty = False
        self._last_save = 0.0
        self.library_count = 0
        self.learned_count = 0

        if directory is not None and directory.exists():
            self._load_directory(directory, stop)
        if self._cache_path is not None:
            self._load_cache()

        if self.library_count or self.learned_count:
            log.info(
                "Local catalog ready: %d library file(s), %d cached track(s)",
                self.library_count, self.learned_count,
            )

    def _load_directory(self, directory: Path, stop) -> None:
        wav_files = sorted(directory.glob("*.wav"))
        extra_files = []
        for ext in EXTRA_AUDIO_EXTENSIONS:
            extra_files.extend(sorted(directory.glob(f"*{ext}")))

        for path in wav_files:
            if stop is not None and stop.is_set():
                break
            try:
                with wave.open(str(path), "rb") as audio:
                    channels = audio.getnchannels()
                    rate = audio.getframerate()
                    if (audio.getsampwidth() != 2 or channels not in (1, 2)
                            or not 8000 <= rate <= 96000
                            or audio.getnframes() > 600 * rate):
                        raise ValueError("expected 16-bit mono/stereo PCM WAV up to 10 minutes")
                    samples = np.frombuffer(
                        audio.readframes(audio.getnframes()), dtype="<i2"
                    ).reshape(-1, channels).mean(axis=1, dtype=np.float32)
            except (OSError, ValueError, wave.Error, EOFError) as error:
                log.warning("Skipping local recording %r: %s", path.name, error)
                continue
            self._index_library_track(path, samples, rate)

        for path in extra_files:
            if stop is not None and stop.is_set():
                break
            decoded = _decode_extra_audio(path)
            if decoded is None:
                continue
            samples, rate = decoded
            self._index_library_track(path, samples, rate)

    def _index_library_track(self, path: Path, samples: np.ndarray, rate: int) -> None:
        artist, separator, title = path.stem.partition(" - ")
        track_meta = {
            "title": (title if separator else artist).strip(),
            "artist": (artist if separator else "Unknown artist").strip(),
            "cover": "",
            "album": "",
            "source": "Local catalog",
        }
        track_id = len(self.tracks)
        self.tracks.append(track_meta)
        self._track_keys[(track_meta["title"].casefold(), track_meta["artist"].casefold())] = track_id
        for fingerprint, frame in fingerprints(samples, rate):
            entries = self.index[fingerprint]
            if len(entries) <= MAX_POSTINGS:
                entries.append((track_id, frame))
        chroma = extract_chroma_sequence(samples, rate)
        if len(chroma) >= 10:
            self._melody_chroma[track_id] = chroma
        self.library_count += 1

    def attach_cache(self, cache_path: Path | None) -> None:
        """Load the learned tracks after indexing, so nothing learned meanwhile is left out."""
        with self._lock:
            self._cache_path = cache_path
            if cache_path is not None:
                self._load_cache()

    def learn(self, track_meta: dict, samples: np.ndarray, rate: int) -> bool:
        """Store audio landmarks for an identified music track so future plays match offline in ~10 ms."""
        if track_meta.get("kind") == "ambient":
            return False
        title = (track_meta.get("title") or "").strip()
        artist = (track_meta.get("artist") or "").strip()
        if not title or not artist or len(samples) == 0 or rate <= 0:
            return False

        # Avoid duplicating landmarks if the snippet already matches this exact track locally.
        existing = self.recognize(samples, rate)
        if existing and (
            existing["title"].casefold() == title.casefold()
            and existing["artist"].casefold() == artist.casefold()
        ):
            return False

        lms = list(fingerprints(samples, rate))
        if len({fp for fp, _ in lms}) < 15:
            return False

        # Another performance or an edited copy sounds unlike the recording: it is kept as an entry of its own,
        # so its landmarks never mix with the original's and the answer still says what was heard.
        version = track_meta.get("learn_as") if track_meta.get("learn_as") in LEARNED_VERSIONS else ""
        key = _track_key(title, artist, version)
        with self._lock:
            track_id = self._track_keys.get(key)
            if track_id is None:
                if self.learned_count >= MAX_LEARNED_TRACKS:
                    return False
                track_id = len(self.tracks)
                stored = {
                    "title": title[:300],
                    "artist": artist[:300],
                    "album": str(track_meta.get("album") or "")[:300],
                    "cover": str(track_meta.get("cover") or "")[:2048],
                    "duration": track_meta.get("duration"),
                    "source": "Local cache",
                    "catalog_verified": has_catalog_metadata(track_meta),
                    "learned": True,
                    "version": version,
                }
                self.tracks.append(stored)
                self._track_keys[key] = track_id
                self._learned_segments[track_id] = 0
                self._learned_landmarks[track_id] = []
                self.learned_count += 1
            else:
                # Never mutate library tracks, only update metadata/cover on learned tracks.
                if not self.tracks[track_id].get("learned"):
                    return False
                if has_catalog_metadata(track_meta):
                    self.tracks[track_id]["catalog_verified"] = True
                    self._dirty = True
                if not self.tracks[track_id].get("cover") and track_meta.get("cover"):
                    self.tracks[track_id]["cover"] = str(track_meta["cover"])[:2048]
                if not self.tracks[track_id].get("duration") and track_meta.get("duration"):
                    self.tracks[track_id]["duration"] = track_meta["duration"]

            seg_count = self._learned_segments.get(track_id, 0)
            if seg_count >= MAX_LEARNED_SEGMENTS_PER_TRACK:
                return False

            # Offset each learned segment by a large frame stride so segments don't collide in time.
            frame_offset = seg_count * 10000
            stored_lms = self._learned_landmarks.setdefault(track_id, [])
            added = 0
            for fp, frame in lms:
                pos = frame + frame_offset
                entries = self.index[fp]
                if len(entries) <= MAX_POSTINGS:
                    entries.append((track_id, pos))
                    stored_lms.append((fp[0], fp[1], fp[2], pos))
                    added += 1

            if added == 0:
                return False
            chroma = extract_chroma_sequence(samples, rate, max_frames=240)
            if len(chroma) >= 10:
                existing_chroma = self._melody_chroma.get(track_id)
                if existing_chroma is None:
                    self._melody_chroma[track_id] = chroma
                elif seg_count < 3 and len(existing_chroma) + len(chroma) + 3 <= 320:
                    # Keep multiple distinct sections (verse + chorus) separated by 3 zero frames for cover matching!
                    sep = np.zeros((3, 12), dtype=np.float32)
                    self._melody_chroma[track_id] = np.concatenate([existing_chroma, sep, chroma], axis=0)
                elif len(existing_chroma) < len(chroma):
                    self._melody_chroma[track_id] = chroma
            self._learned_segments[track_id] = seg_count + 1
            self._dirty = True
            self._maybe_save_cache()
            return True

    def _maybe_save_cache(self, force: bool = False) -> None:
        if self._cache_path is None or not self._dirty:
            return
        now = time.monotonic()
        if not force and now - self._last_save < 10.0:
            return
        self.save_cache()

    def save_cache(self) -> None:
        if self._cache_path is None:
            return
        with self._lock:
            if not self._dirty:
                return
            saved = [
                    {
                        "title": self.tracks[tid]["title"],
                        "artist": self.tracks[tid]["artist"],
                        "album": self.tracks[tid].get("album", ""),
                        "cover": self.tracks[tid].get("cover", ""),
                        "duration": self.tracks[tid].get("duration"),
                        "catalog_verified": self.tracks[tid].get("catalog_verified") is True,
                        "version": self.tracks[tid].get("version", ""),
                        "segments": self._learned_segments.get(tid, 1),
                        "landmarks": self._learned_landmarks.get(tid, []),
                        "chroma": quantize_chroma(self._melody_chroma.get(tid)),
                    }
                    for tid in sorted(self._learned_landmarks)
                    if tid < len(self.tracks) and self.tracks[tid].get("learned")
            ]
            # Covers and edits live under their own key: a program from before them reads "tracks" only,
            # and there an entry with the song's own name would take the place of the original recording.
            payload = {
                "version": CACHE_VERSION,
                "tracks": [item for item in saved if not item["version"]],
                "versions": [item for item in saved if item["version"]],
            }
            self._dirty = False
            self._last_save = time.monotonic()

        try:
            self._cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = self._cache_path.with_suffix(self._cache_path.suffix + ".tmp")
            with gzip.open(tmp_path, "wt", encoding="utf-8", compresslevel=4) as fh:
                json.dump(payload, fh, separators=(",", ":"))
            os.replace(tmp_path, self._cache_path)
        except OSError as err:
            log.warning("Could not save local fingerprint cache: %s", err)
            with self._lock:
                self._dirty = True  # still unsaved: the next save, or the one at exit, tries again

    def _load_cache(self) -> None:
        if self._cache_path is None or not self._cache_path.exists():
            return
        try:
            with gzip.open(self._cache_path, "rt", encoding="utf-8") as fh:
                payload = json.load(fh)
            if not isinstance(payload, dict) or payload.get("version") != CACHE_VERSION:
                return
            stored = [
                item for part in ("tracks", "versions") if isinstance(payload.get(part), list)
                for item in payload[part] if isinstance(item, dict)
            ]
            # Learning stops at the limit, so only a file from elsewhere can hold more. The originals come
            # first on purpose: a cover is found again by its melody, a recording only by its fingerprint.
            for item in stored[:MAX_LEARNED_TRACKS]:
                title = str(item.get("title") or "").strip()
                artist = str(item.get("artist") or "").strip()
                landmarks = item.get("landmarks") or []
                if not title or not artist or not landmarks:
                    continue
                version = item.get("version") if item.get("version") in LEARNED_VERSIONS else ""
                key = _track_key(title, artist, version)
                if key in self._track_keys:
                    continue
                # Read everything that can be malformed first: a track is added whole or not at all,
                # and one bad record does not cost the records after it.
                try:
                    segments = int(item.get("segments") or 1)
                    parsed_lms = [
                        (int(entry[0]), int(entry[1]), int(entry[2]), int(entry[3]))
                        for entry in landmarks
                        if isinstance(entry, list) and len(entry) == 4
                    ]
                    chroma = dequantize_chroma(item["chroma"]) if item.get("chroma") else None
                except (ValueError, TypeError, KeyError, OverflowError):
                    continue
                tid = len(self.tracks)
                self.tracks.append({
                    "title": title[:300],
                    "artist": artist[:300],
                    "album": str(item.get("album") or "")[:300],
                    "cover": str(item.get("cover") or "")[:2048],
                    "duration": item.get("duration"),
                    "source": "Local cache",
                    "catalog_verified": item.get("catalog_verified") is True,
                    "learned": True,
                    "version": version,
                })
                self._track_keys[key] = tid
                self._learned_segments[tid] = segments
                valid_lms = []
                for b, p1, p2, pos in parsed_lms:
                    postings = self.index[(b, p1, p2)]
                    if len(postings) <= MAX_POSTINGS:
                        postings.append((tid, pos))
                        valid_lms.append((b, p1, p2, pos))
                self._learned_landmarks[tid] = valid_lms
                if chroma is not None and len(chroma) >= 10:
                    self._melody_chroma[tid] = chroma
                self.learned_count += 1
        except (OSError, ValueError, TypeError, KeyError, EOFError, zlib.error):
            pass

    def remove_track(self, title: str, artist: str) -> bool:
        """Remove a learned track from the local fingerprint cache (used for user corrections)."""
        removed = [
            self._remove_learned(_track_key((title or "").strip(), (artist or "").strip(), version))
            for version in ("", *LEARNED_VERSIONS)  # a correction takes the song's other versions with it
        ]
        if any(removed):
            log.info("Removed '%s - %s' from local fingerprint cache", artist, title)
        return any(removed)

    def _remove_learned(self, key: tuple[str, ...]) -> bool:
        with self._lock:
            tid = self._track_keys.get(key)
            if tid is None or not self.tracks[tid].get("learned"):
                return False
            removed_lms = self._learned_landmarks.pop(tid, [])
            self._learned_segments.pop(tid, None)
            self._melody_chroma.pop(tid, None)
            self._track_keys.pop(key, None)
            self.tracks[tid]["learned"] = False
            self.tracks[tid]["removed"] = True
            self.learned_count = max(0, self.learned_count - 1)
            for b, p1, p2, _ in removed_lms:
                fp = (b, p1, p2)
                entries = self.index.get(fp)
                if entries:
                    kept = [e for e in entries if e[0] != tid]
                    if kept:
                        self.index[fp] = kept
                    else:
                        self.index.pop(fp, None)
            self._dirty = True
            self._maybe_save_cache(force=True)
            return True

    def clear_learned(self) -> int:
        """Purge all auto-learned cache tracks while keeping user library recordings."""
        with self._lock:
            learned_ids = set(self._learned_landmarks.keys())
            if not learned_ids:
                return 0
            removed = len(learned_ids)
            for tid in learned_ids:
                track = self.tracks[tid]
                self._track_keys.pop(_track_key(track["title"], track["artist"], track.get("version", "")), None)
                track["learned"] = False
                track["removed"] = True
            self._learned_landmarks.clear()
            self._learned_segments.clear()
            for tid in learned_ids:
                self._melody_chroma.pop(tid, None)
            for fp in list(self.index.keys()):
                kept = [e for e in self.index[fp] if e[0] not in learned_ids]
                if kept:
                    self.index[fp] = kept
                else:
                    self.index.pop(fp, None)
            self.learned_count = 0
            self._dirty = True
            self._maybe_save_cache(force=True)
            log.info("Cleared %d auto-learned track(s) from local cache", removed)
            return removed

    def recognize(self, samples: np.ndarray, rate: int, *, strict: bool = False) -> dict | None:
        if not self.index:
            return None
        query = list(fingerprints(samples, rate))
        min_unique_query = 18 if strict else 12
        if len({fp for fp, _ in query}) < min_unique_query:
            return None

        votes = Counter()
        landmarks = 0
        with self._lock:
            index = self.index
            for fp, frame in query:
                entries = index.get(fp, ())
                if not entries or len(entries) > MAX_POSTINGS:
                    continue
                landmarks += 1
                for track, position in entries:
                    votes[track, position - frame] += 1
            if not votes:
                return None

            ranked = {}
            for (track, offset), count in votes.items():
                nearby = count + votes.get((track, offset - 1), 0) + votes.get((track, offset + 1), 0)
                if nearby > ranked.get(track, (0, 0))[0]:
                    ranked[track] = (nearby, offset)
            best = max(ranked, key=ranked.get)
            count, offset = ranked[best]
            runner_up = max((score for track, (score, _) in ranked.items() if track != best), default=0)
            if strict:
                min_votes = max(44, landmarks * 0.34, len(query) * 0.22, runner_up * 2.5)
                min_aligned = 26
            else:
                min_votes = max(28, landmarks * 0.26, len(query) * 0.15, runner_up * 1.9)
                min_aligned = 18
            if count < min_votes:
                return None
            aligned = {
                fp for fp, frame in query
                if len(index.get(fp, ())) <= MAX_POSTINGS
                and any(candidate == best and abs(position - frame - offset) <= 1
                        for candidate, position in index.get(fp, ()))
            }
            if len(aligned) >= min_aligned:
                track = self.tracks[best]
                if track.get("removed"):
                    return None
                conf_score = round(min(0.99, 0.58 + (len(aligned) / 65.0)), 2)
                cover = track.get("version") == "cover"
                return {
                    "title": track["title"],
                    "artist": track["artist"],
                    "album": track.get("album", ""),
                    "cover": track.get("cover", ""),
                    "duration": track.get("duration"),
                    "source": REMEMBERED_COVER_SOURCE if cover else track.get("source", "Local catalog"),
                    "catalog_verified": track.get("catalog_verified") is True,
                    "confidence_score": conf_score,
                    "match_kind": "composition_unknown_version" if cover else "recording",
                }
        return None

    def recognize_melody(
        self,
        samples: np.ndarray,
        rate: int,
        *,
        start_sec: float = 0.0,
        end_sec: float | None = None,
    ) -> dict:
        """Identify exact recording first, then fallback to transposition/tempo-invariant melody matching."""
        arr = np.asarray(samples, dtype=np.float32).reshape(-1)
        if len(arr) == 0 or rate <= 0:
            return {"match_kind": "none", "best": None, "candidates": []}
        s_idx = max(0, int(round(max(0.0, float(start_sec)) * rate)))
        e_idx = len(arr) if end_sec is None or end_sec <= 0 else min(len(arr), int(round(float(end_sec) * rate)))
        if e_idx - s_idx < int(rate * 1.5):
            sliced = arr
        else:
            sliced = arr[s_idx:e_idx]

        # 1. Exact recording match via strict audio fingerprints (never misclassifies covers as exact recordings)
        exact = self.recognize(sliced, rate, strict=True)
        if exact is not None:
            exact_entry = {**exact, "match_kind": "recording"}
            return {"match_kind": "recording", "best": exact_entry, "candidates": [exact_entry]}

        # 2. Key/tempo-invariant melody & harmony matching across local library & learned cache
        query_chroma = extract_chroma_sequence(sliced, rate, max_frames=320)
        if len(query_chroma) < 10:
            return {"match_kind": "none", "best": None, "candidates": []}

        with self._lock:
            entries = [
                (self.tracks[tid], chroma)
                for tid, chroma in self._melody_chroma.items()
                if tid < len(self.tracks) and not self.tracks[tid].get("removed")
            ]
        return match_melody_candidates(query_chroma, entries, top_k=3)
