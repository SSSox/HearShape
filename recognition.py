"""Resilient, multi-engine song recognition pipeline with smart track-locking and rate-limit protection."""

import asyncio
from collections import deque
from contextvars import ContextVar
from dataclasses import dataclass
import hashlib
import io
import json
import math
import os
import random
import re
import shutil
import sys
import tempfile
import threading
import time
import wave

import aiohttp
import numpy as np
from shazamio_core import SignatureError

from audio_analysis import (
    AcousticChangeDetector,
    compute_audio_features,
    decode_audio,
    wav_sample,
)
from audio_rescue import (
    analyze_audio_condition,
    apply_rescue_variant,
    build_rescue_plan,
    enhance_vocals_for_lyrics,
    extract_stereo,
    select_best_music_window,
)
from cloud_engines import (
    acoustid_recognize,
    acrcloud_recognize,
    audd_recognize,
    audd_recognize_humming,
    audd_recognize_lyrics,
    audiotag_recognize,
    parse_audd_track,
)
from enrichment import (
    MetadataEnricher, clean_whisper_lyrics, has_catalog_metadata, is_safe_cover_url, lyrics_confirm, lyrics_overlap,
    lyrics_verdict, other_script, parse_cover_relation, same_lyrics,
)
from logging_setup import get_logger
from melody_matcher import NAMED_SONG_SCORE, base_title, is_strong_match, song_key
from model_manager import gpu_pack_dir, gpu_pack_status, has_gpu_pack, nvidia_driver_present
from shazam_client import (
    SHAZAM_COUNTRIES,
    SHAZAM_HOSTS,
    SHAZAM_MAX_IN_WINDOW,
    SHAZAM_WINDOW_SEC,
    SHAZAM_RATE_LIMIT_BASE,
    ShazamBudgetSpent,
    ShazamHTTPClient,
    ShazamRateLimited,
    _parse_proxy_list,
    retry_after_seconds,
)
from track_models import (
    AMBIENT_ARTIST_PATTERNS,
    AMBIENT_TITLE_PATTERNS,
    SHAZAM_SKIPPED,
    SHAZAM_UNAVAILABLE,
    RecognitionOutcome,
    _norm_song_key,
    same_artist,
    classify_track_kind,
    same_song,
    same_work,
    song,
)
from whisper_worker import (
    _WHISPER_WORKER_SCRIPT,
    _WhisperWorker,
    detect_whisper_python,
    has_cached_whisper_model,
)

log = get_logger("recognition")
_whisper_start_lock = threading.Lock()
_file_block_reason: ContextVar[str] = ContextVar("file_block_reason", default="")

SHAZAM_TIMEOUT = 8.0
SHAZAM_MIN_INTERVAL = 2.2          # Fast round-robin spacing across amp/cdn hosts (each host stays >=4.4s apart)
SHAZAM_MAX_RETRY_HINT = 12.0       # How long a retryms request from Shazam is honoured after the second miss
LOCKED_RECHECK_INTERVAL = 45.0     # Background safety-net heartbeat (acoustic/dip/SMTC catch real switches in 2-4s)
RATE_LIMIT_MEMORY_SECONDS = 600.0  # After a 429, for this long...
HEARTBEAT_AFTER_LIMIT_SECONDS = 150.0  # ...a song already named is rechecked only this often
REVERIFY_PATIENCE_SECONDS = 45.0   # Shazam naming nothing is weak proof: no title is dropped on it sooner
REVERIFY_ASK_GAPS = (4.0, 20.0)    # A doubted title is asked about at once, then this much later, then no more
REVERIFY_MIN_CLIP_SECONDS = 5.0    # Less sound than this after a signal is rarely named: not worth a request
SEARCH_BACKOFF_STEP = 1.5          # Each further miss on the same unnamed sound waits this many times longer
SEARCH_BACKOFF_MAX_SECONDS = 90.0  # ...up to this: about four requests in five minutes, under what earns a 429
SEARCH_BACKOFF_SPEECH_SECONDS = 240.0  # Talk without music is asked about more rarely still
VERSION_LEARN_SECONDS = 30.0  # how much of a cover or an edited copy is remembered at once
FOREIGN_NOTES_DISTANCE = 0.10  # a piece whose notes differ by this much from the song is another track
SONG_END_MARGIN_SECONDS = 8.0      # A track this close to its length counts as finished
REVERIFY_ENDED_SECONDS = 12.0      # A finished track still gets this long: it may have been started over
REVERIFY_CLIP_WAIT_SECONDS = 6.0   # How long a due request waits for a window that holds what was heard
REVERIFY_AFRESH_SECONDS = 12.0     # A pause this long after the last request may be asked about afresh
SOUND_BEFORE_DOUBT_SECONDS = 2.8   # The drift that raises a doubt is measured on this much of the tail
DOUBT_SHOWN_AFTER_SECONDS = 10.0   # A doubt no check has settled by then is said on screen
FRESH_TAIL_LOCAL_SECONDS = 4.5     # Always check local cache on the freshest 4.5s tail (never stale 12s!)
TITLE_SWITCH_SECONDS = 12.0  # a tab title follows the new video a few seconds late
SPEED_VARIANTS = ("slowed_", "spedup_", "tempo_")  # filter names that change the speed
TWO_NAMES_TIMEOUT = 3.0  # nothing else is recognized while two titles are compared
FRESH_TAIL_CLOUD_SECONDS = 5.5     # Tail length for heartbeat / manual re-scan / soft-dip / acoustic-change checks
FALLBACK_MIN_INTERVAL = 4.0        # Spacing for configured cloud fallbacks during active search
CONFIRM_SKEW = 0.02                # A clean match skewed more than this waits for a second window
HEAD_LEARN_MIN_SECONDS = 3.5       # The local cache cannot learn anything shorter
SMTC_VERIFY_AFTER_SECONDS = 6.0    # By then the audio tail no longer holds the previous track

SOURCE_ERRORS = (
    aiohttp.ClientError,
    TimeoutError,
    SignatureError,
    ValueError,
    TypeError,
    AttributeError,
    KeyError,
    IndexError,
    RuntimeError,
    OSError,
)


def _clip_seconds(wav: bytes) -> float:
    """Length of a clip sent to Shazam; 0 for bytes that are not a WAV."""
    try:
        with wave.open(io.BytesIO(wav)) as clip:
            return clip.getnframes() / clip.getframerate()
    except (wave.Error, EOFError):
        return 0.0


def _titles_named(hints: list[str], titles) -> frozenset[str]:
    from online_melody import titles_named_in  # imported late: online_melody imports this module

    return titles_named_in(hints, titles)


@dataclass
class _Doubt:
    """The locked song after a pause, until something heard settles whether it still plays."""
    title_moved: bool = False
    misses: int = 0  # readings whose words were not this song's
    reads: int = 0
    next_read: float = 0.0
    no_text: bool = False  # nothing published to compare the words with
    task: asyncio.Task | None = None


class Recognition:
    """Orchestrates local cache, SMTC, Shazam, AudD, ACRCloud, AcoustID, AudioTag, and optional Lyrics."""

    # Why the last file lookup of the current task was refused; concurrent searches do not share it.
    last_file_block_reason = property(
        lambda self: _file_block_reason.get(),
        lambda self, value: _file_block_reason.set(value),
    )

    def __init__(
        self,
        shazam,
        session: aiohttp.ClientSession | None,
        local,
        *,
        media_watcher=None,
        enricher: MetadataEnricher | None = None,
        on_enriched=None,
    ):
        self.shazam = shazam
        self.session = session
        self.local = local
        self.media_watcher = media_watcher
        self.enricher = enricher if enricher is not None else MetadataEnricher(session)
        self.on_enriched = on_enriched

        # Configuration from environment
        self.audd_token = os.getenv("HEARSHAPE_AUDD_TOKEN", "").strip()
        self.acr_host = os.getenv("HEARSHAPE_ACRCLOUD_HOST", "").strip()
        self.acr_key = os.getenv("HEARSHAPE_ACRCLOUD_KEY", "").strip()
        self.acr_secret = os.getenv("HEARSHAPE_ACRCLOUD_SECRET", "").strip()
        self.acoustid_key = os.getenv("HEARSHAPE_ACOUSTID_KEY", "").strip()
        self.fpcalc_path = os.getenv("HEARSHAPE_FPCALC_PATH", "").strip() or (shutil.which("fpcalc") or "")
        self.audiotag_key = os.getenv("HEARSHAPE_AUDIOTAG_KEY", "").strip()
        self.lyrics_enabled = os.getenv("HEARSHAPE_LYRICS", "auto").strip().lower() not in ("0", "false", "off")
        self.offline = os.getenv("HEARSHAPE_OFFLINE") == "1"
        self.timing = os.getenv("HEARSHAPE_TIMING") == "1"
        self.mode = os.getenv("HEARSHAPE_MODE", "auto").strip().lower()
        if self.mode not in ("auto", "audio_only"):
            self.mode = "auto"
        self.rescue_mode = os.getenv("HEARSHAPE_RESCUE", "auto").strip().lower()
        if self.rescue_mode not in ("auto", "slowed", "spedup", "noisy", "off"):
            self.rescue_mode = "auto"

        if self.acr_host and not re.fullmatch(r"identify-[a-z0-9-]+\.acrcloud\.com", self.acr_host):
            log.warning("ACRCloud disabled: expected an identify-*.acrcloud.com hostname")
            self.acr_host = ""

        # Rate-limit & circuit-breaker state
        self.next_attempt: dict[str, float] = {}
        self.failures: dict[str, int] = {}
        self.shazam_next_request = 0.0
        self.shazam_pause_until = 0.0
        self.shazam_rate_limits = 0
        self.shazam_interval = SHAZAM_MIN_INTERVAL
        self.shazam_successes = 0
        self.shazam_busy = False
        self.shazam_next_log = 0.0
        self.shazam_requests_total = 0

        # Smart track-lock state (eliminates 90%+ of redundant Shazam requests!)
        self.acoustic_detector = AcousticChangeDetector()
        self.locked_song: dict | None = None
        self.locked_segment_id: int | None = None
        self.locked_at: float = 0.0
        self.next_locked_recheck: float = 0.0
        self.rate_limited_at: float = float("-inf")
        self._position: tuple[float, float] | None = None  # place in the track, and when it was heard there
        self._reverify_asked: int = 0
        self._reverify_next_ask: float = 0.0
        self._doubt_quiet_until: float = 0.0
        self._reverify_asked_at: float = 0.0
        self.locked_misses: int = 0
        self.segment_misses: int = 0
        self.current_segment_id: int | None = None
        self.next_search_after_misses: float = 0.0
        self._backoff_hints: tuple[str, ...] = ()
        self._version_learn: tuple[int, dict, np.ndarray, int] | None = None
        self._backoff_start = self._backoff_seen = 0  # the misses at the first and at the latest search pause
        self._whisper_warmed = False
        self._reverify_pending: bool = False
        self._reverify_reason: str = ""
        self._reverify_misses: int = 0
        self._reverify_started: float = 0.0
        # When the current track began, and when the next live cover check may run.
        self._segment_started = time.monotonic()
        self._live_cover_next = 0.0
        # Bumped whenever the lock changes hands, so a slower lookup does not overwrite a newer one.
        self._lock_generation = 0
        self._locked_since = 0.0
        self._confirmations = 0
        self._reverify_score = 0.0
        self._false_alarm_score = 0.0
        self._unconfirmed: dict | None = None
        self._head_learn: tuple[int, int, dict] | None = None
        self._clean_long_missed = False
        self._speech_only = False
        self.network_down = False
        self._lyrics_task: asyncio.Task | None = None
        self._cover_task: asyncio.Task | None = None
        self._words_task: asyncio.Task | None = None
        self._doubt: _Doubt | None = None
        self._lyrics_result: tuple[int | None, int, dict] | None = None
        # What the audio said about a Windows media title: True agrees, False contradicts.
        self._smtc_audio: dict[tuple[str, str], bool] = {}
        self._smtc_tries: dict[tuple[str, str], int] = {}
        self.context_hints_provider = None
        self._lock_hints: tuple[str, ...] = ()  # tab or player titles that named the locked song
        self._lock_player = False  # the Windows player itself named it
        self._title_check_until = 0.0
        self.recent_audio_provider = None  # seconds -> (pcm, rate, channels) from the rolling buffer
        self._last_smtc_verified: dict[tuple[str, str, str], dict | None] = {}
        self._whisper_model = None
        self._whisper_worker = None
        # "auto": the graphics card when its library is installed. The app sets it from the saved choice.
        self.whisper_device = "cpu"
        self._whisper_checking = False
        self._whisper_python: str | None = self._detect_whisper_python()
        self._whisper_unavailable = self._whisper_python is None
        # Adaptive audio rescue state (slowed, reverb, rain, background voices, mixed tracks)
        self._rescue_plan: list = []
        self._rescue_cursor: int = 0
        self._sticky_rescue: str | None = None
        self._locked_rescue_variant: str | None = None
        self.last_file_block_reason = ""
        self._recent_failed_hashes: deque[tuple[float, str]] = deque(maxlen=24)
        self.privacy_mode: bool = os.getenv("HEARSHAPE_PRIVACY", "0").strip().lower() in ("1", "true", "on")

        log.debug(
            "Recognition initialized (mode=%s, rescue=%s, offline=%s, audd=%s, acr=%s, acoustid=%s, audiotag=%s, lyrics=%s)",
            self.mode,
            self.rescue_mode,
            self.offline,
            bool(self.audd_token),
            bool(self.acr_host and self.acr_key and self.acr_secret),
            bool(self.acoustid_key and self.fpcalc_path),
            bool(self.audiotag_key),
            self.lyrics_enabled and not self._whisper_unavailable,
        )

    @staticmethod
    def _has_cached_whisper_model() -> bool:
        return has_cached_whisper_model()

    @classmethod
    def _detect_whisper_python(cls) -> str | None:
        if not cls._has_cached_whisper_model():
            return None
        return detect_whisper_python()

    def set_rescue_mode(self, rescue_mode: str) -> str:
        if rescue_mode in ("auto", "slowed", "spedup", "noisy", "off"):
            self.rescue_mode = rescue_mode
            self._rescue_plan = []
            self._rescue_cursor = 0
            if rescue_mode == "off":
                self._sticky_rescue = None
            self.unlock(reason=f"rescue switched to {rescue_mode}")
            log.info("Audio rescue mode set to %s", rescue_mode)
        return self.rescue_mode

    def update_credentials(self, cfg: dict) -> None:
        """Update optional backup recognition API credentials live without restarting."""
        if "audd_token" in cfg:
            self.audd_token = str(cfg["audd_token"] or "").strip()
            self.failures.pop("AudD", None)
            self.next_attempt.pop("AudD", None)
        if "acr_host" in cfg:
            host = str(cfg["acr_host"] or "").strip()
            self.acr_host = host if re.fullmatch(r"identify-[a-z0-9-]+\.acrcloud\.com", host) else ""
        if "acr_key" in cfg:
            self.acr_key = str(cfg["acr_key"] or "").strip()
        if "acr_secret" in cfg:
            self.acr_secret = str(cfg["acr_secret"] or "").strip()
        if any(k in cfg for k in ("acr_host", "acr_key", "acr_secret")):
            self.failures.pop("ACRCloud", None)
            self.next_attempt.pop("ACRCloud", None)
        if "acoustid_key" in cfg:
            self.acoustid_key = str(cfg["acoustid_key"] or "").strip()
            self.failures.pop("AcoustID", None)
            self.next_attempt.pop("AcoustID", None)
        if "audiotag_key" in cfg:
            self.audiotag_key = str(cfg["audiotag_key"] or "").strip()
            self.failures.pop("AudioTag", None)
            self.next_attempt.pop("AudioTag", None)
        if "shazam_proxies" in cfg and self.shazam is not None:
            http_client = getattr(self.shazam, "http_client", None)
            if http_client is not None and hasattr(http_client, "set_proxies"):
                http_client.set_proxies(str(cfg["shazam_proxies"] or ""))
        log.info("Updated backup recognition engine configuration")

    def credentials_status(self) -> dict:
        """Return safe boolean status of configured backup engines (never exposes raw secrets)."""
        http_client = getattr(self.shazam, "http_client", None) if self.shazam is not None else None
        proxies = list(getattr(http_client, "proxies", None) or [])
        return {
            "audd": bool(self.audd_token),
            "acoustid": bool(self.acoustid_key),
            "acrcloud": bool(self.acr_host and self.acr_key and self.acr_secret),
            "acr_host": self.acr_host or "",
            "audiotag": bool(self.audiotag_key),
            "proxies": bool(proxies),
            "proxy_count": len(proxies),
        }

    def set_privacy_mode(self, enabled: bool) -> bool:
        self.privacy_mode = bool(enabled)
        log.info("Privacy mode %s", "enabled" if self.privacy_mode else "disabled")
        return self.privacy_mode

    def set_offline(self, enabled: bool) -> bool:
        self.offline = bool(enabled)
        log.info("Local-only (offline) mode %s", "enabled" if self.offline else "disabled")
        return self.offline

    def set_online_options(
        self,
        *,
        covers: bool | None = None,
        lyrics: bool | None = None,
        previews: bool | None = None,
    ) -> dict:
        if covers is not None:
            self.online_covers = bool(covers)
        if lyrics is not None:
            self.online_lyrics = bool(lyrics)
        if previews is not None:
            self.online_previews = bool(previews)
        return {
            "online_covers": bool(getattr(self, "online_covers", True)),
            "online_lyrics": bool(getattr(self, "online_lyrics", True)),
            "online_previews": bool(getattr(self, "online_previews", True)),
        }

    def _previews_allowed(self) -> bool:
        return not self.offline and not self.privacy_mode and bool(getattr(self, "online_previews", True))

    def set_mode(self, mode: str) -> str:
        if mode in ("auto", "audio_only"):
            self.mode = mode
            self.unlock(reason=f"mode switched to {mode}")
            log.info("Recognition mode set to %s", mode)
        return self.mode

    def mark_reverify(self, reason: str = "reverify") -> None:
        """Schedule immediate non-destructive verification while keeping the current song visible."""
        if self.locked_song is None:
            self.segment_misses = 0
            self.next_search_after_misses = 0.0
            return
        log.debug("Marking soft re-verification (%s) while keeping '%s'", reason, self.locked_song["title"])
        self._reverify_pending = True
        self._reverify_reason = reason
        if self._reverify_started <= 0.0:
            self._reverify_started = time.monotonic()
        self.segment_misses = 0
        self.next_search_after_misses = 0.0
        self._rescue_plan = []
        self._rescue_cursor = 0

    def unlock(self, reason: str = "manual") -> None:
        """Break the current track lock so the very next window triggers an immediate lookup."""
        log.debug("Unlocking track state (%s)", reason)
        self.locked_song = None
        self.locked_segment_id = None
        self._lock_hints = ()
        self._lock_player = False
        self._title_check_until = 0.0
        self._doubt = None
        self.locked_at = 0.0
        self.next_locked_recheck = 0.0
        self.locked_misses = 0
        self.segment_misses = 0
        self.next_search_after_misses = 0.0
        self._clear_reverify()
        self._rescue_plan = []
        self._rescue_cursor = 0
        self._locked_rescue_variant = None
        self._lock_generation += 1
        self._unconfirmed = None
        self._head_learn = None
        self._confirmations = 0
        self._false_alarm_score = 0.0
        self.acoustic_detector.reset()

    def export_session(self) -> dict:
        """What a restarted pipeline needs to carry on with the same track."""
        return {
            "locked_song": self.locked_song,
            "segment_id": self.current_segment_id,
            "segment_misses": self.segment_misses,
            "rescue_plan": list(self._rescue_plan),
            "rescue_cursor": self._rescue_cursor,
            "sticky_rescue": self._sticky_rescue,
            "locked_rescue_variant": self._locked_rescue_variant,
        }

    def restore_session(self, session: dict) -> None:
        self.current_segment_id = session.get("segment_id")
        if session.get("locked_song"):
            self._lock_track(session["locked_song"], self.current_segment_id)
        self.segment_misses = session.get("segment_misses", 0)
        self._rescue_plan = list(session.get("rescue_plan") or [])
        self._rescue_cursor = session.get("rescue_cursor", 0)
        self._sticky_rescue = session.get("sticky_rescue")
        self._locked_rescue_variant = session.get("locked_rescue_variant")

    def on_silence(self) -> None:
        """Reset lock state when sustained silence occurs."""
        self.unlock(reason="sustained silence")

    @property
    def title_in_doubt(self) -> bool:
        """Something changed in the sound and the title on screen has not been heard in it since."""
        return self.locked_song is not None and self._reverify_pending and (
            self._reverify_misses > 0
            or time.monotonic() - self._reverify_started >= DOUBT_SHOWN_AFTER_SECONDS
        )

    def _locked_heartbeat_interval(self) -> float:
        """Check a track that keeps being confirmed less often (45 s, then up to 90 s).

        Once Shazam has refused a request, the ones still allowed are kept for finding the next song.
        """
        if time.monotonic() - self.rate_limited_at < RATE_LIMIT_MEMORY_SECONDS:
            return HEARTBEAT_AFTER_LIMIT_SECONDS
        return LOCKED_RECHECK_INTERVAL * min(2.0, 1.0 + 0.5 * self._confirmations)

    def _lock_track(self, track: dict, segment_id: int | None, features=None, *, from_local: bool = False) -> None:
        now = time.monotonic()
        is_new = not same_song(self.locked_song, track)
        if is_new:
            self._lock_generation += 1
            self._locked_since = now
            self._confirmations = 0
            self._false_alarm_score = 0.0
            self._head_learn = None
            self._position = None
            self._doubt_quiet_until = 0.0
        if is_new:
            self._unconfirmed = None
            self._lock_hints = ()
            self._lock_player = False
            self._version_learn = None
        elif self._version_learn is not None and not from_local:
            generation, entry, clip, clip_rate = self._version_learn
            self._version_learn = None
            if generation == self._lock_generation:  # named a second time: now it may be remembered
                self._schedule_learn(entry, clip, clip_rate, whole=True)
        hints = self._context_hints()
        if _titles_named(hints, [track.get("title", "")]):
            self._lock_hints = tuple(hints)
            self._lock_player = bool(_titles_named([self._player_title()], [track.get("title", "")]))
        self._title_check_until = 0.0
        self._doubt = None
        self.locked_song = track
        self.locked_segment_id = segment_id
        self.locked_at = now
        self.locked_misses = 0
        self.segment_misses = 0
        self.next_search_after_misses = 0.0
        self._clear_reverify()

        wait = self._locked_heartbeat_interval()
        if from_local and not is_new:
            if features is not None:
                self.acoustic_detector.blend_confirm(features)
            # Never push next_locked_recheck out further on local re-confirmations (keeps check reliable!).
            if self.next_locked_recheck > now:
                return
            self.next_locked_recheck = now + wait
            return
        else:
            duration = track.get("duration")
            offset = track.get("offset")
            if isinstance(duration, (int, float)) and duration > 20 and isinstance(offset, (int, float)):
                remaining = duration - offset
                if 3.0 <= remaining < wait:
                    wait = max(4.0, remaining + 1.5)
        self.next_locked_recheck = now + wait

        if is_new:
            self.acoustic_detector.seed(features)
            log.debug(
                "Locked onto '%s - %s' (%s); next recheck in %.0fs",
                track["artist"], track["title"], track["source"], wait,
            )
        else:
            if features is not None:
                self.acoustic_detector.blend_confirm(features)
            log.debug("Re-confirmed '%s - %s'; next recheck in %.0fs",
                      track["artist"], track["title"], wait)

    @property
    def segment_misses(self) -> int:
        """How many times in a row nothing named the sound that plays now."""
        return self._segment_misses

    @segment_misses.setter
    def segment_misses(self, count: int) -> None:
        if count < getattr(self, "_segment_misses", 0):
            self._backoff_seen = 0  # another sound: its search pauses start short again
        self._segment_misses = count

    def _learn_version(self, track: dict, samples: np.ndarray, rate: int, *, edited: bool) -> None:
        """Remember a cover or an edited copy, so that its next play is named from the first window.

        A wrong answer learned would come back at once every time, so one sign is not enough: the title
        and the sound must both name the song, or a later check must name it again.
        """
        # The mark is for this decision only: it must not reach the screen, the history or the cache.
        two_signs = bool(track.pop("two_signs", False))
        if self.locked_song is not None:
            self.locked_song.pop("two_signs", None)
        entry = {**track, "learn_as": "edit" if edited else "cover"}
        # All of this track heard so far, not the one window that took the answer: the next play starts
        # at the beginning, and six seconds from the middle would not name it there.
        heard = self._segment_audio(VERSION_LEARN_SECONDS)
        if heard is not None and len(heard[0]) / heard[1] > len(samples) / rate:
            samples, rate = self._without_foreign_start(*heard), heard[1]
        if not edited and two_signs:
            self._schedule_learn(entry, samples, rate, whole=True)
        elif len(samples) >= rate * HEAD_LEARN_MIN_SECONDS:
            self._version_learn = (self._lock_generation, entry, samples.copy(), rate)

    def _without_foreign_start(self, samples: np.ndarray, rate: int) -> np.ndarray:
        """Drop the beginning that is another track: a change of songs noticed late leaves the end of
        the song before in this one's sound, and it would be remembered under the cover's name.

        A piece is told by the notes it is played in, against the end of the sound, where the answer
        came. On 48 covers from the catalogue this left out 89% of another song's pieces and 12% of
        the cover's own; how loud or bright a piece is told far worse (31% and 3%). A wrong name costs
        more than a beginning that is not known at once, so the line is drawn on the careful side.
        """
        from melody_matcher import extract_chroma_sequence

        def notes(piece: np.ndarray) -> np.ndarray | None:
            chroma = extract_chroma_sequence(piece, rate, max_frames=260)
            profile = chroma.mean(axis=0) if len(chroma) else np.zeros(12)
            size = float(np.linalg.norm(profile))
            return profile / size if size > 1e-6 else None  # silence has no notes

        step = int(rate * 10)
        last, own = max(0, len(samples) - step), None
        while last > 0 and (own := notes(samples[last:last + step])) is None:
            last -= step  # the song has gone quiet at the end: its last piece with notes speaks for it
        last, at = max(0, last), 0
        if own is not None:
            for at in range(0, last, step):
                piece = notes(samples[at:at + step])
                if piece is not None and 1.0 - float(piece @ own) < FOREIGN_NOTES_DISTANCE:
                    break
            else:
                at = last
        if at:
            log.debug("Left %.0f s that sound like another track out of what is remembered", at / rate)
        return samples[at:]

    def _schedule_learn(self, track: dict, samples: np.ndarray, rate: int, *, whole: bool = False) -> None:
        """Remember the last 10 s of the sound, or with `whole` all of it in pieces of 10 s."""
        if self.local is None or not hasattr(self.local, "learn"):
            return
        if len(samples) < rate * 3.5:
            return
        step = int(rate * 10)
        starts = range(0, len(samples), step) if whole else (max(0, len(samples) - step),)
        # Copies, so that the background thread owns immutable data.
        clips = [samples[at:at + step].copy() for at in starts if len(samples) - at >= rate * 3.5]
        try:
            asyncio.create_task(self._learn_bg(dict(track), clips, rate))
        except RuntimeError:
            pass

    async def _learn_bg(self, track: dict, clips: list[np.ndarray], rate: int) -> None:
        try:
            learned = [await asyncio.to_thread(self.local.learn, track, clip, rate) for clip in clips]
            if any(learned):
                log.debug("Auto-learned local fingerprints for '%s - %s'", track["artist"], track["title"])
        except Exception as err:
            log.debug("Background fingerprint learn failed: %s", err)

    async def _enrich_track(self, track: dict) -> dict:
        if self.offline or self.enricher is None:
            return track
        allow_covers = bool(getattr(self, "online_covers", True))
        need_cover = allow_covers and not track.get("cover")
        need_duration = not track.get("duration")
        if not need_cover and not need_duration:
            return track
        extra = await self.enricher.enrich(track["title"], track["artist"])
        if not extra:
            return track
        updated = dict(track)
        if need_cover and extra.get("cover"):
            updated["cover"] = extra["cover"]
        elif not allow_covers:
            updated["cover"] = ""
        if need_duration and extra.get("duration"):
            updated["duration"] = extra["duration"]
        if not updated.get("album") and extra.get("album"):
            updated["album"] = extra["album"]
        if not updated.get("genre") and extra.get("genre"):
            updated["genre"] = extra["genre"]
        if not has_catalog_metadata(track) and extra.get("title") and extra.get("artist") and same_song(track, extra):
            updated["catalog_verified"] = True
        return updated

    def _schedule_enrich(self, track: dict) -> None:
        """Enrich artwork/album/duration/genre in the background so recognition displays with 0ms extra wait."""
        if self.offline or self.enricher is None:
            return
        if track.get("cover") and track.get("duration") and track.get("album") and track.get("genre"):
            return
        try:
            asyncio.create_task(self._enrich_bg(dict(track)))
        except RuntimeError:
            pass

    async def _enrich_bg(self, track: dict) -> None:
        try:
            enriched = await self._enrich_track(track)
            if enriched == track:
                return
            if same_song(self.locked_song, enriched):
                self.locked_song = {**self.locked_song, **{k: v for k, v in enriched.items() if v}}
            if self.on_enriched is not None:
                self.on_enriched(enriched)
        except Exception as err:
            log.debug("Background metadata enrichment failed: %s", err)

    async def _try_smtc(self) -> dict | None:
        """Check Windows SMTC media metadata when enabled and in auto mode."""
        if self.mode != "auto" or self.media_watcher is None:
            return None
        info = self.media_watcher.current_media()
        if info is None or info.status != "Playing" or not info.is_clean_track:
            return None

        ident = info.identity
        if info.needs_verification:
            if ident in self._last_smtc_verified:
                cached = self._last_smtc_verified[ident]
                return dict(cached) if cached else None
            if self.offline or self.enricher is None:
                return None
            verified = await self.enricher.enrich(info.title, info.artist, verify_only=True)
            if not verified:
                self._last_smtc_verified[ident] = None
                return None
            result = song(
                verified["title"],
                verified["artist"],
                f"Media ({info.app_label})",
                cover=verified.get("cover", ""),
                album=verified.get("album") or info.album,
                duration=verified.get("duration") or info.duration,
                offset=info.position,
                confidence="high",
            )
            if result:
                result["catalog_verified"] = True
            self._last_smtc_verified[ident] = result
            if len(self._last_smtc_verified) > 100:
                self._last_smtc_verified.pop(next(iter(self._last_smtc_verified)))
            return dict(result) if result else None

        result = song(
            info.title,
            info.artist,
            f"Media ({info.app_label})",
            album=info.album,
            duration=info.duration,
            offset=info.position,
            confidence="high",
        )
        if result:
            self._schedule_enrich(result)
        return result

    @staticmethod
    def _smtc_key(track: dict) -> tuple[str, str]:
        return _norm_song_key(track.get("title", "")), _norm_song_key(track.get("artist", ""))

    async def recognize_smtc_instant(self) -> dict | None:
        """Resolve current SMTC metadata immediately on a track-change event (without touching audio cache)."""
        match = await self._try_smtc()
        if match and self._smtc_audio.get(self._smtc_key(match)) is False:
            return None
        if match:
            self._lock_track(match, self.current_segment_id, features=None)
        return match

    async def recognize(self, raw: bytes, rate: int, channels: int) -> dict | None:
        """Simple recognition entry point returning a track dict or None."""
        outcome = await self.recognize_window(raw, rate, channels, meta=None, force=True)
        return outcome.song if outcome.action == "match" else None

    async def recognize_window(
        self,
        raw: bytes,
        rate: int,
        channels: int,
        meta: dict | None = None,
        *,
        force: bool = False,
        privacy_speech_present: bool = False,
    ) -> RecognitionOutcome:
        """Full live-window recognition with track-locking, acoustic change detection, and multi-engine failover."""
        meta = meta or {}
        segment_id = meta.get("segment_id")
        boundary = bool(meta.get("boundary"))
        soft_boundary = bool(meta.get("soft_boundary"))
        now = time.monotonic()

        # Remember previously locked song before unlocking (used to avoid stale-cache re-lock on manual scan).
        previous_locked = self.locked_song

        # 1. Detect track change signals BEFORE doing any network call.
        #    VERIFY-BEFORE-DROP: keep locked_song visible while verifying dips/boundaries/acoustic changes
        #    so transient musical pauses never erase a song that is still playing!
        smtc_changed = bool(self.media_watcher and self.media_watcher.consume_track_change())
        segment_changed = (
            segment_id is not None
            and self.current_segment_id is not None
            and segment_id != self.current_segment_id
        )
        if segment_id is not None:
            if segment_changed:
                self._segment_started = now
                self._live_cover_next = 0.0
                self._unconfirmed = None
            self.current_segment_id = segment_id
        self._speech_only = bool(meta.get("speech_only"))

        signal_reason = (
            "manual" if force
            else "smtc_change" if smtc_changed
            else "micro_dip" if soft_boundary
            else "inter_track_boundary" if (boundary or segment_changed)
            else ""
        )
        track_changed = bool(signal_reason)
        if signal_reason in ("inter_track_boundary", "smtc_change"):
            self._title_check_until = now + TITLE_SWITCH_SECONDS
            if smtc_changed:
                self._segment_started = now  # the words must be read from the new sound only
            if self.locked_song and self.locked_song.get("kind", "music") != "ambient":
                # Every pause starts the listening over, so a reading of the sound before it settles nothing.
                # Misses stay: a new song with pauses of its own would otherwise never be noticed.
                self._doubt = _Doubt(misses=self._doubt.misses if self._doubt else 0)
        if signal_reason and self.locked_song is not None:
            log.debug("Track change signal (%s); verifying before dropping '%s'", signal_reason, self.locked_song["title"])
            self._reverify_pending = True
            if self._reverify_reason != "smtc_change":  # what the player said is not weakened by what we hear
                self._reverify_reason = signal_reason
            if self._reverify_started <= 0.0:
                self._reverify_started = now
            self.segment_misses = 0
            self.next_search_after_misses = 0.0
            self._rescue_plan = []
            self._rescue_cursor = 0
            self._reverify_score = 0.0
            if signal_reason == "inter_track_boundary" and now - self._reverify_asked_at >= REVERIFY_AFRESH_SECONDS:
                self._reverify_asked = 0
                self._reverify_next_ask = 0.0
        elif track_changed:
            self.segment_misses = 0
            self.next_search_after_misses = 0.0
            self._rescue_plan = []
            self._rescue_cursor = 0

        generation = self._lock_generation
        started = time.perf_counter()
        samples = decode_audio(raw, channels)
        if len(samples) == 0:
            return RecognitionOutcome(action="searching", reason="empty_audio")
        after_decode = time.perf_counter()

        # 2. Extract lightweight acoustic features (~0.5 ms) for gapless song-change & continuity detection.
        features = compute_audio_features(samples, rate, tail_seconds=2.8)
        acoustic_changed = False
        acoustic_score = 0.0
        if self.locked_song is not None:
            if not signal_reason:
                acoustic_changed, acoustic_score = self.acoustic_detector.observe(features)
                log.debug("Acoustic drift score=%.3f while locked on '%s'", acoustic_score, self.locked_song["title"])
                if acoustic_changed:
                    log.debug(
                        "Acoustic change detected (score=%.2f) while locked on '%s'; verifying",
                        acoustic_score, self.locked_song["title"],
                    )
                    self._reverify_pending = True
                    if self._reverify_reason != "smtc_change":
                        self._reverify_reason = f"acoustic_change:{acoustic_score:.2f}"
                    self._reverify_score = acoustic_score
                    if self._reverify_started <= 0.0:
                        self._reverify_started = now
                    self._rescue_plan = []
                    self._rescue_cursor = 0
                    track_changed = True
            else:
                acoustic_score = self.acoustic_detector.peek_distance(features)
                self._reverify_score = acoustic_score

        # A title that stops naming the song right after a pause hints at a switch. Where the words can
        # be read they decide (below); where they cannot, this is the only sign left.
        if (not force and self._reverify_pending and now < self._title_check_until
                and self._title_moved_on()):
            if self._doubt is None or not self._can_read_words():
                log.debug("Title no longer names '%s' after a change in the sound", self.locked_song["title"])
                self.unlock(reason="title changed")
                return RecognitionOutcome(action="searching", reason="title_changed", track_changed=True)
            self._doubt.title_moved = True

        # ALWAYS check local cache on the freshest 4.5s tail so an old song's tail in a 12s buffer
        # can NEVER falsely re-match after switching tracks!
        fresh_tail_local = samples[-int(rate * FRESH_TAIL_LOCAL_SECONDS):] if len(samples) > int(rate * FRESH_TAIL_LOCAL_SECONDS) else samples
        fresh_tail_cloud = samples[-int(rate * FRESH_TAIL_CLOUD_SECONDS):] if len(samples) > int(rate * FRESH_TAIL_CLOUD_SECONDS) else samples
        use_fresh_tail = force or soft_boundary or acoustic_changed or (self.locked_song is not None)

        # 3. Local Fingerprint Catalog & Auto-Learned Session Cache (~5-10 ms, 0 network!).
        local_match = None
        if self.local is not None and self.local.index:
            need_strict = self.locked_song is not None and not (force or acoustic_changed or self._reverify_pending)
            local_match = await asyncio.to_thread(self._call_local_recognize, fresh_tail_local, rate, need_strict)
            # On manual "Identify Now", SMTC change, or strong acoustic shift, ignore stale local cache hit
            # matching the previously locked song so cloud verifies fresh audio. On mild dips (same timbre),
            # allow fresh-tail local cache to instantly re-confirm the same song in 5 ms!
            bypass_stale_local = force or smtc_changed or ((acoustic_changed or soft_boundary) and acoustic_score >= 0.22)
            if bypass_stale_local and local_match and same_song(previous_locked, local_match):
                log.debug("Bypassed stale local cache hit for '%s' after track-change trigger", local_match["title"])
                local_match = None
            # CRITICAL GUARD: During steady locked playback (no boundary/dip/acoustic change/reverify),
            # never let a noisy auto-learned Local cache entry hijack a different playing song!
            if (
                local_match is not None
                and self.locked_song is not None
                and not track_changed
                and not self._reverify_pending
                and not same_song(self.locked_song, local_match)
                and local_match.get("source") != "Local catalog"
                and acoustic_score < 0.12
            ):
                log.debug(
                    "Blocked steady-state Local cache hijack '%s' while locked on '%s' (drift=%.3f)",
                    local_match["title"], self.locked_song["title"], acoustic_score,
                )
                local_match = None
        after_local = time.perf_counter()

        if self.timing:
            log.info(
                "Timing: decode %.1f ms, local %.1f ms (segment=%s, locked=%s, reverify=%s, fresh_tail=%s)",
                (after_decode - started) * 1000.0,
                (after_local - after_decode) * 1000.0,
                segment_id,
                bool(self.locked_song),
                self._reverify_pending,
                use_fresh_tail,
            )

        if local_match:
            local_kind = local_match.get("kind") or classify_track_kind(
                local_match["title"], local_match["artist"], local_match.get("album", "")
            )
            local_match = {**local_match, "kind": local_kind}
            # Background rain/ambient cache hit MUST NEVER override an active primary music track!
            if (
                local_kind == "ambient"
                and previous_locked is not None
                and previous_locked.get("kind", "music") == "music"
                and not force
            ):
                if self.locked_song is None:
                    self._lock_track(previous_locked, segment_id, features)
                return RecognitionOutcome(
                    action="layer",
                    song=self.locked_song,
                    layer=local_match,
                    reason="ambient_layer",
                    track_changed=False,
                )
            known = same_song(self.locked_song, local_match)
            if not known and not force:
                known = await self._is_song_on_screen(local_match)
                if self._lock_generation != generation:
                    return self._superseded()
            if known:
                # Same locked song confirmed locally! Clear any pending soft re-verification cleanly.
                self._doubt = None
                if self._reverify_pending:
                    self._clear_reverify()
                    self._position = None  # confirmed by sound alone: it may have been rewound
                    if features is not None:
                        self.acoustic_detector.blend_confirm(features)
                if now >= self.next_locked_recheck and not self.offline:
                    pass  # Let heartbeat run cleanly if due!
                else:
                    return RecognitionOutcome(
                        action="locked_keep",
                        song=self.locked_song,
                        reason="local_confirmed",
                        track_changed=False,
                    )
            else:
                self._schedule_enrich(local_match)
                self._lock_track(local_match, segment_id, features, from_local=True)
                return RecognitionOutcome(action="match", song=local_match, reason="local", track_changed=True)

        # 4. Windows Media Session (SMTC) — instant (<50 ms), zero Shazam quota used!
        #    The title is shown at once, then checked against the audio once; only a confirmed
        #    title teaches the local cache, and a contradicted one is no longer believed.
        smtc_match = await self._try_smtc()
        verify_smtc = None
        if smtc_match:
            key = self._smtc_key(smtc_match)
            verdict = self._smtc_audio.get(key)
            was_already_locked = same_song(self.locked_song, smtc_match)
            if verdict is False:
                smtc_match = None
            elif (
                verdict is None
                and was_already_locked
                and not track_changed
                and not self.offline
                and now - self._locked_since >= SMTC_VERIFY_AFTER_SECONDS
                and self._smtc_tries.get(key, 0) < 2
                and self.shazam_ready()
                and (self._shazam_available_tokens() is None or self._shazam_available_tokens() >= 2)
            ):
                verify_smtc = smtc_match
            else:
                clean_audio_frame = was_already_locked or (not smtc_changed and not track_changed)
                self._lock_track(smtc_match, segment_id, features if clean_audio_frame else None)
                if verdict and clean_audio_frame:
                    self._schedule_learn(smtc_match, fresh_tail_cloud, rate)
                return RecognitionOutcome(
                    action="match", song=smtc_match, reason="smtc", track_changed=not was_already_locked
                )

        lyrics_match = self._take_lyrics_result()
        # Words that name a song also count while the one on screen is going unheard.
        if lyrics_match and (self.locked_song is None or (self._reverify_pending and self._reverify_misses >= 2)):
            on_screen = self.locked_song is not None and await self._is_song_on_screen(lyrics_match)
            if self._lock_generation != generation:
                return self._superseded()
            if on_screen:
                self._song_still_heard(features)
                return RecognitionOutcome(action="locked_keep", song=self.locked_song, reason="lyrics_confirmed")
            self._lock_track(lyrics_match, segment_id, features)
            self._schedule_enrich(lyrics_match)
            self._learn_version(lyrics_match, samples, rate, edited=False)
            return RecognitionOutcome(action="match", song=lyrics_match, reason="lyrics", track_changed=True)

        # Enough unheard answers and the patience is up: no further one is needed, Shazam may be pausing.
        if (
            self.locked_song is not None and not force and self._reverify_pending and self._reverify_misses >= 3
            and now - self._reverify_started >= REVERIFY_PATIENCE_SECONDS
        ):
            log.debug("Track unheard for too long (%s); unlocking '%s'", self._reverify_reason, self.locked_song["title"])
            self.unlock(reason=f"reverify_misses:{self._reverify_reason}")
            return RecognitionOutcome(action="searching", reason="no_match", track_changed=True)

        if self._doubt is not None and self.locked_song is not None and not force:
            dropped = self._settle_doubt(now, features)
            if dropped:
                log.info("The song on screen stopped playing (%s)", dropped)
                self.unlock(reason=dropped)
                return RecognitionOutcome(action="searching", reason=dropped, track_changed=True)

        # The first window of a track is too short for the cache: learn from the next one,
        # which still starts where the track did.
        if self._head_learn is not None:
            head_segment, head_generation, head_track = self._head_learn
            if head_segment != segment_id or head_generation != self._lock_generation or track_changed:
                self._head_learn = None
            elif not self._reverify_pending and len(samples) >= rate * HEAD_LEARN_MIN_SECONDS:
                self._head_learn = None
                self._schedule_learn(head_track, samples, rate)

        # A weak micro-dip, or drift no bigger than one already shown to be a false alarm,
        # is not worth a request.
        if (
            self.locked_song is not None
            and not force
            and self._reverify_pending
            and (self._reverify_reason == "micro_dip" or self._reverify_reason.startswith("acoustic_change"))
            and self.acoustic_detector.has_baseline  # without one every distance reads as zero
        ):
            floor = 0.10 if self._reverify_reason == "micro_dip" else 0.0
            if self._false_alarm_score > 0.0:
                floor = max(floor, min(0.2, self._false_alarm_score + 0.03))
            if acoustic_score < floor or now < self._doubt_quiet_until:
                self._clear_reverify()
                return RecognitionOutcome(action="locked_keep", song=self.locked_song, reason="weak_trigger")

        # 5. Track-Lock Gate: if we are ALREADY locked on a playing song and no re-verification is pending,
        #    do NOT hammer Shazam or cloud APIs until the heartbeat timer expires!
        #    Apart from the track head above, nothing is learned during locked_keep.
        if (
            self.locked_song is not None
            and not force
            and not self._reverify_pending
            and verify_smtc is None
            and now < self.next_locked_recheck
        ):
            return RecognitionOutcome(
                action="locked_keep",
                song=self.locked_song,
                reason="track_locked",
                track_changed=False,
                rescue_variant=self._locked_rescue_variant or "",
            )

        if self.offline:
            return RecognitionOutcome(
                action="locked_keep" if self.locked_song else "searching",
                song=self.locked_song,
                reason="offline",
                track_changed=False,
            )

        # 6. Adaptive backoff on repeatedly unidentifiable audio (podcasts, speech, game SFX).
        #    Allow enough cycles for DSP rescue variants before slowing down!
        if not force and self.locked_song is None and now < self.next_search_after_misses:
            if self._steady_hints() != self._backoff_hints:
                # Another tab or player title: most likely another sound, so the search starts over.
                self.segment_misses = 0
                self.next_search_after_misses = 0.0
                self._rescue_plan = []
                self._rescue_cursor = 0
        if not force and self.locked_song is None and now < self.next_search_after_misses:
            # Shazam rests, the checks that cost no request go on: a cover is found by them, not by it.
            if self.segment_misses >= 2:
                free = await self._run_fallbacks(b"", samples, rate, raw=raw, channels=channels, free_only=True)
                if self._lock_generation != generation:
                    return self._superseded()
                if free and self._lyrics_result is None:
                    self._lyrics_result = (segment_id, generation, free)
            return RecognitionOutcome(
                action="searching",
                reason="search_backoff",
                track_changed=track_changed,
                retry_in=max(0.0, self.next_search_after_misses - now),
            )

        # 7. Check priority & Shazam sliding-window token budget BEFORE doing expensive work.
        is_heartbeat = self.locked_song is not None and not force and not self._reverify_pending
        shazam_tokens = self._shazam_available_tokens()
        if is_heartbeat and shazam_tokens is not None and shazam_tokens < 2:
            # Preserve scarce Shazam quota for real song switches instead of a low-priority heartbeat!
            self.next_locked_recheck = now + 8.0
            return RecognitionOutcome(
                action="locked_keep",
                song=self.locked_song,
                reason="budget_defer",
            )

        if not (self.shazam_ready(bypass_min_interval=force) or self.any_fallback_ready(force=force)):
            retry_in = self.shazam_retry_in()
            if self.locked_song is not None:
                return RecognitionOutcome(
                    action="locked_keep",
                    song=self.locked_song,
                    reason="shazam_cooldown" if retry_in > 0 else "reverify_wait",
                    retry_in=retry_in,
                )
            return RecognitionOutcome(
                action="searching",
                reason="shazam_cooldown" if retry_in > 0 else "throttled",
                track_changed=track_changed,
                retry_in=retry_in,
            )

        # 8. Diagnose audio effects/noise & decide whether to run clean pass or a DSP rescue pass!
        active_variant = None
        condition = None
        # After a dip or a pause, ask first with the filter that heard this song, not with the clean audio.
        recheck_rescued = (
            self._reverify_pending and not force and self._reverify_misses == 0
            and not str(self._locked_rescue_variant or "").startswith(SPEED_VARIANTS)
        )
        if self._locked_rescue_variant and (is_heartbeat or recheck_rescued):
            # If the currently playing primary song was recognized via DSP rescue (e.g. Slowed+DeReverb),
            # keep using that rescue filter on heartbeats so Shazam hears the primary song instead of background rain!
            from audio_rescue import RESCUE_VARIANTS
            active_variant = RESCUE_VARIANTS.get(self._locked_rescue_variant)
        elif not is_heartbeat:
            condition = await asyncio.to_thread(analyze_audio_condition, raw, rate, channels)
            # Zero-waste gate: skip dead flat hiss/static so we never burn Shazam quota on non-music.
            if not force and not condition.has_music_content:
                log.debug("Skipped Shazam call on flat non-musical noise (floor=%.2f)", condition.noise_floor_ratio)
                if self.locked_song is not None:
                    return RecognitionOutcome(
                        action="locked_keep",
                        song=self.locked_song,
                        reason="non_music",
                        condition=condition,
                    )
                return RecognitionOutcome(action="searching", reason="non_music", condition=condition)

        # Shared Privacy gate: runs BEFORE any external cloud lookup (auto, manual force=True, and heartbeat).
        blocked, condition = await self._check_privacy_speech_gate(
            raw,
            rate,
            channels,
            privacy_speech_present=privacy_speech_present,
            condition=condition,
        )
        if blocked:
            if self.locked_song is not None and not force:
                return RecognitionOutcome(
                    action="locked_keep",
                    song=self.locked_song,
                    reason="privacy_speech_skip",
                    condition=condition,
                )
            return RecognitionOutcome(
                action="searching",
                reason="privacy_speech_skip",
                track_changed=False,
                condition=condition,
            )

        if not is_heartbeat and condition is not None:
            if self.rescue_mode != "off":
                if not self._rescue_plan:
                    self._rescue_plan = build_rescue_plan(
                        condition, rescue_mode=self.rescue_mode, sticky_hint=self._sticky_rescue
                    )
                    self._rescue_cursor = 0
                # In dedicated 'slowed'/'spedup'/'noisy' mode, run top rescue immediately.
                # In 'auto' mode a long clean window is tried first: an ordinary track that the
                # short first window missed usually matches it. Only then step through the variants.
                if self.segment_misses == 0:
                    self._clean_long_missed = False
                use_rescue_now = self._rescue_cursor < len(self._rescue_plan) and (
                    self.rescue_mode in ("slowed", "spedup", "noisy")
                    or (
                        self.rescue_mode == "auto"
                        and (self.segment_misses >= 3 or (self.segment_misses >= 1 and self._clean_long_missed))
                        # A doubted title is first asked about as it sounds. Filters work on the whole window,
                        # so a cleaning one joins only when a pause left nothing older than the doubt in it,
                        # and a changed speed waits: most songs play at their own.
                        and not (
                            self._reverify_pending and self._reverify_asked < len(REVERIFY_ASK_GAPS)
                            and (
                                self._segment_started < self._reverify_started
                                or self._rescue_plan[self._rescue_cursor].name.startswith(SPEED_VARIANTS)
                            )
                        )
                    )
                )
                # No point computing a variant for a request the throttle is about to skip.
                if use_rescue_now and (force or self.shazam_ready() or self.shazam_retry_in() > 0):
                    active_variant = self._rescue_plan[self._rescue_cursor]
                    log.debug(
                        "Trying DSP rescue variant '%s' (%s) [cond: side=%.2f noise=%.2f rev=%.2f hz=%.0f speech=%.2f]",
                        active_variant.name, active_variant.label,
                        condition.stereo_side_ratio, condition.noise_floor_ratio,
                        condition.reverb_ratio, condition.centroid_hz, condition.speech_mod_ratio,
                    )

        # 9. Prepare 16 kHz mono WAV (either clean fresh tail OR DSP-rescued audio for slowed/reverb/rain/voices!).
        result = None
        shazam_was_skipped = False
        shazam_down = False
        if active_variant is not None:
            cloud_samples, cloud_rate = await asyncio.to_thread(
                apply_rescue_variant, raw, rate, channels, active_variant.name
            )
            # Zero-network fast path: check restored/noise-shielded audio against local fingerprint catalog first!
            if (
                self.local is not None
                and self.local.index
                and (
                    active_variant.name.startswith(SPEED_VARIANTS)
                    or active_variant.name in ("noise_shield", "harmonic_music", "backing_extract", "clean_rain_reverb")
                )
                and len(cloud_samples) >= int(cloud_rate * 2.5)
            ):
                local_rescued = await asyncio.to_thread(self._call_local_recognize, cloud_samples, cloud_rate, True)
                if local_rescued:
                    result = dict(local_rescued)
                    if not is_heartbeat:
                        self._rescue_cursor += 1
            wav_16k = b"" if result else wav_sample(cloud_samples, cloud_rate, target_rate=16000)
        else:
            cloud_samples = fresh_tail_cloud if use_fresh_tail else samples
            if self._reverify_pending and not force:
                # Everything heard since the doubt arose, up to the whole window: more sound is named far more often.
                heard = time.monotonic() - self._reverify_started + SOUND_BEFORE_DOUBT_SECONDS
                cloud_samples = samples[-int(rate * max(FRESH_TAIL_CLOUD_SECONDS, heard)):]
            # On long noisy windows while actively searching, focus on the cleanest tonal 7.5s slice
            # so a brief click, Discord ping, or game explosion at the buffer edge doesn't spoil Shazam!
            if (
                not use_fresh_tail
                and condition is not None
                and len(cloud_samples) >= int(rate * 9.0)
                and (condition.noise_floor_ratio >= 0.24 or condition.transient_noise_ratio >= 0.32)
            ):
                best_slices = await asyncio.to_thread(
                    select_best_music_window, cloud_samples, rate, target_seconds=7.5, max_candidates=1,
                )
                if best_slices:
                    s0, s1 = best_slices[0]
                    if s1 - s0 >= int(rate * 4.0):
                        cloud_samples = cloud_samples[s0:s1]
            cloud_rate = rate
            wav_16k = wav_sample(cloud_samples, cloud_rate, target_rate=16000)

        # Deduplicate identical recently-failed audio clips (avoids burning Shazam quota on unchanged buffer).
        clip_hash = hashlib.blake2b(wav_16k, digest_size=8).hexdigest() if wav_16k else ""
        if not result and not force and clip_hash and self._was_recently_failed(clip_hash):
            if self.locked_song is not None:
                return RecognitionOutcome(action="locked_keep", song=self.locked_song, reason="duplicate_clip")
            return RecognitionOutcome(action="searching", reason="duplicate_clip")

        # 10. Primary acoustic cloud engine: Shazam (with stateless round-robin amp/cdn & sliding-window governor).
        if not result:
            if not force and self._recheck_must_wait(len(samples) / rate):
                result = SHAZAM_SKIPPED
            else:
                result = await self.lookup_shazam(wav_16k, bypass_min_interval=force)
            shazam_was_skipped = result is SHAZAM_SKIPPED
            shazam_down = result is SHAZAM_UNAVAILABLE
            if self._reverify_pending and not (shazam_was_skipped or shazam_down):
                if self._reverify_asked < len(REVERIFY_ASK_GAPS):
                    self._reverify_next_ask = time.monotonic() + REVERIFY_ASK_GAPS[self._reverify_asked]
                self._reverify_asked += 1
                self._reverify_asked_at = time.monotonic()
            if shazam_was_skipped or shazam_down:
                result = None
            elif active_variant is not None and not is_heartbeat:
                # Advance rescue cursor ONLY when this variant actually ran against Shazam (never skip slowed_115!).
                self._rescue_cursor += 1

        # Reject borderline-skewed false positives on rescued speed/pitch clips (e.g. accidental sped-up bootlegs).
        if result is not None and active_variant is not None:
            match_skew = float(result.get("skew", 0.0) or 0.0)
            if match_skew > 0.045:
                log.debug(
                    "Rejected borderline-skewed rescued match '%s' (variant=%s, skew=%.4f)",
                    result.get("title"), active_variant.name, match_skew,
                )
                result = None

        # The lock changed while we waited (Windows media event, silence, a settings change).
        if self._lock_generation != generation:
            return self._superseded()

        if verify_smtc is not None and result is None:
            key = self._smtc_key(verify_smtc)
            if not (shazam_was_skipped or shazam_down):
                self._smtc_tries[key] = self._smtc_tries.get(key, 0) + 1
            return RecognitionOutcome(action="locked_keep", song=self.locked_song, reason="smtc_unverified")
        # The audio agrees with Windows (another edition of the song counts): keep the Windows title.
        if verify_smtc is not None and same_work(verify_smtc, result):
            self._remember_smtc_verdict(verify_smtc, True)
            if active_variant is None:
                self._schedule_learn(verify_smtc, fresh_tail_cloud, rate)
            return RecognitionOutcome(action="locked_keep", song=self.locked_song, reason="smtc_confirmed")

        # A doubtful match for a new song is accepted only when a second window agrees: a skewed one,
        # or one heard through a filter that the tab or player title does not mention.
        if (
            result is not None
            and not force
            and (
                float(result.get("skew", 0.0) or 0.0) > CONFIRM_SKEW
                if active_variant is None else self._title_disagrees(result)
            )
            and not same_song(self.locked_song, result)
            and not same_song(self._unconfirmed, result)
        ):
            first_doubt = self._unconfirmed is None
            # Named in the log: whether such answers were right can only be told from there.
            log.info(
                "Match '%s - %s' (%s, skew=%.4f) %s",
                result.get("artist"), result.get("title"),
                active_variant.name if active_variant is not None else "clean",
                float(result.get("skew", 0.0) or 0.0),
                "waits for a second window" if active_variant is None or first_doubt
                else f"dropped: the window before named '{self._unconfirmed.get('title')}'",
            )
            self._unconfirmed = result
            if active_variant is None or first_doubt:
                if active_variant is not None:
                    self._rescue_cursor = max(0, self._rescue_cursor - 1)  # ask with the same filter again
                if self._reverify_pending:
                    self._reverify_misses += 1  # or a title with no requests left would stay for good
                return RecognitionOutcome(
                    action="locked_keep" if self.locked_song else "searching",
                    song=self.locked_song,
                    reason="confirming",
                )
            result = None  # two different answers: trust neither and carry on with the other checks
        if verify_smtc is not None:
            self._remember_smtc_verdict(verify_smtc, False)

        # 11. Multi-engine fallback cascade whenever Shazam missed, failed, or is cooling down.
        #     Pass ORIGINAL clean audio (raw + samples) so Whisper Lyrics & Cover Matcher NEVER receive
        #     voice-cancelled or speed-distorted DSP audio!
        # While Shazam is only being spaced out, the free cover checks keep going.
        waiting = shazam_was_skipped and self.shazam_retry_in() <= 0 and not force
        if not result and (not waiting or self.segment_misses >= 2):
            result = await self._run_fallbacks(
                wav_16k,
                samples,
                rate,
                raw=raw,
                channels=channels,
                bypass_interval=force,
                free_only=waiting,
            )
            if self._lock_generation != generation:
                return self._superseded()

        if result:
            matched_via_rescue_audio = (
                active_variant is not None
                and result.get("match_kind", "recording") == "recording"
            )
            active_variant_name = active_variant.name if matched_via_rescue_audio else ""
            if matched_via_rescue_audio and not result.get("rescue_variant"):
                result = dict(result)
                if active_variant.label not in str(result.get("source", "")):
                    result["source"] = f"{result['source']} · {active_variant.label}"
                result["rescue_variant"] = active_variant_name

            # Annotate published cover/instrumental versions cleanly for UI clarity
            rel = parse_cover_relation(result.get("title", ""), result.get("artist", ""))
            if rel["is_cover_version"] and not result.get("cover_version"):
                result = dict(result)
                result["cover_version"] = rel["version_tag"]
                result["original_title"] = rel["base_title"]

            result_kind = result.get("kind") or classify_track_kind(
                result["title"], result["artist"], result.get("album", "")
            )
            result = {**result, "kind": result_kind}

            # If a background rain/ambient sound matched while a PRIMARY music song is playing,
            # attach it as an accompaniment layer instead of overwriting the main song!
            if (
                result_kind == "ambient"
                and previous_locked is not None
                and previous_locked.get("kind", "music") == "music"
            ):
                if self.locked_song is None:
                    self._lock_track(previous_locked, segment_id, features)
                elif self._reverify_pending:
                    self._song_still_heard(features)
                log.debug(
                    "Grouped background ambient '%s - %s' under primary '%s'",
                    result["artist"], result["title"], previous_locked["title"],
                )
                return RecognitionOutcome(
                    action="layer",
                    song=self.locked_song,
                    layer=result,
                    reason="ambient_layer",
                    track_changed=False,
                    rescue_variant=self._locked_rescue_variant or "",
                    condition=condition,
                )

            if matched_via_rescue_audio and result_kind == "music":
                self._sticky_rescue = active_variant.name
                self._locked_rescue_variant = active_variant.name
                log.info("Audio rescue succeeded via '%s': %s - %s", active_variant.label, result["artist"], result["title"])
            elif result_kind == "music" and self.rescue_mode == "auto" and self.segment_misses == 0:
                self._sticky_rescue = None
                self._locked_rescue_variant = None

            # When an ambient/rain match arrives with NO music locked yet, keep rescue active on the next window
            # so a slowed/buried primary song underneath the rain can still be discovered and promoted!
            if result_kind == "ambient":
                self._lock_track(result, segment_id, features)
                self.next_locked_recheck = time.monotonic() + 5.0
                self.segment_misses = max(1, self.segment_misses)
                return RecognitionOutcome(
                    action="match",
                    song=result,
                    reason="ambient",
                    track_changed=track_changed,
                    rescue_variant=active_variant_name,
                    condition=condition,
                )

            speed_changed = matched_via_rescue_audio and active_variant.name.startswith(SPEED_VARIANTS)
            was_newly_locked = not same_song(self.locked_song, result)
            if was_newly_locked and not force:
                on_screen = await self._is_song_on_screen(result)
                if self._lock_generation != generation:
                    return self._superseded()
                was_newly_locked = not on_screen
            if not was_newly_locked and self.locked_song is not None:
                # Same song re-confirmed during background heartbeat/reverify:
                # merge any newly enriched fields quietly and return locked_keep so OBS/Widget text NEVER jumps!
                merged = dict(self.locked_song)
                for fk in ("cover", "album", "duration", "genre", "offset"):
                    if result.get(fk) and not merged.get(fk):
                        merged[fk] = result[fk]
                self._unconfirmed = None
                if is_heartbeat or self._reverify_pending:
                    self._confirmations += 1
                if self._reverify_pending:
                    self._false_alarm_score = max(self._false_alarm_score, self._reverify_score)
                self._lock_track(merged, segment_id, features)
                self._note_position(result, len(cloud_samples) / cloud_rate, speed_changed)
                if not matched_via_rescue_audio and result.get("match_kind", "recording") == "recording":
                    learn_samples = fresh_tail_cloud if use_fresh_tail else samples
                    self._schedule_learn(merged, learn_samples, rate)
                return RecognitionOutcome(
                    action="locked_keep",
                    song=self.locked_song,
                    reason="heartbeat_confirmed",
                    track_changed=False,
                    rescue_variant=active_variant_name or (self._locked_rescue_variant or ""),
                    condition=condition,
                )
            self._lock_track(result, segment_id, features)
            self._note_position(result, len(cloud_samples) / cloud_rate, speed_changed)
            # First-time speed-rescued matches get a quicker 8s verification check to self-correct any fluke hit fast.
            if was_newly_locked and speed_changed:
                self.next_locked_recheck = min(self.next_locked_recheck, time.monotonic() + 8.0)
            self._schedule_enrich(result)
            # Only auto-learn clean (un-rescued) exact recordings into local cache:
            # rescued audio (heavy rain/reverb/voice-mix/slowed) or composition-only covers can otherwise
            # introduce cross-song collisions in exact-landmark lookup!
            if not matched_via_rescue_audio and result.get("match_kind", "recording") == "recording":
                learn_samples = fresh_tail_cloud if use_fresh_tail else samples
                self._schedule_learn(result, learn_samples, rate)
                if was_newly_locked and segment_id is not None and len(samples) < rate * HEAD_LEARN_MIN_SECONDS:
                    self._head_learn = (segment_id, self._lock_generation, result)
            else:
                self._learn_version(result, samples, rate, edited=matched_via_rescue_audio)
            return RecognitionOutcome(
                action="match",
                song=result,
                reason="cloud",
                track_changed=was_newly_locked,
                rescue_variant=active_variant_name,
                condition=condition,
            )

        # No answer from Shazam says nothing about the track: keep the lock and count no miss.
        if shazam_down:
            retry_in = self.shazam_retry_in()
            return RecognitionOutcome(
                action="locked_keep" if self.locked_song and not force else "searching",
                song=self.locked_song if not force else None,
                reason="shazam_cooldown" if retry_in > 0 else "network",
                track_changed=track_changed and self.locked_song is None,
                retry_in=retry_in,
            )

        if not shazam_was_skipped:
            self._remember_failed(clip_hash)
            if active_variant is None and len(cloud_samples) >= int(rate * 5.0):
                self._clean_long_missed = True

        # No match on this attempt.
        if self.locked_song is not None:
            if force:
                # Manual "Identify Now" missed: report no_match to manual_scan WITHOUT erasing current playing song!
                return RecognitionOutcome(action="searching", reason="no_match", track_changed=False)
            if self._reverify_pending:
                if not shazam_was_skipped:
                    # Acoustic continuity guard: if a dip, brief mid-song pause, or temporary noise spike happened
                    # and the live audio STILL sounds like the locked song, cancel re-verification instead of
                    # flickering/dropping the song title off screen for 1-2s!
                    non_explicit_trigger = (
                        self._reverify_reason == "micro_dip"
                        or self._reverify_reason == "inter_track_boundary"
                        or self._reverify_reason.startswith("acoustic_change")
                    )
                    continuity_limit = 0.18 if self._reverify_reason == "micro_dip" else 0.145
                    if non_explicit_trigger and acoustic_score < continuity_limit:
                        log.debug(
                            "Reverify (%s) cancelled by acoustic continuity (score=%.3f) for '%s'",
                            self._reverify_reason, acoustic_score, self.locked_song["title"],
                        )
                        if self._reverify_reason == "inter_track_boundary":
                            # A similar-sounding next song may not be named from its first seconds: look again soon.
                            self.next_locked_recheck = min(self.next_locked_recheck, time.monotonic() + LOCKED_RECHECK_INTERVAL)
                        self._clear_reverify()
                        self._position = None
                        return RecognitionOutcome(
                            action="locked_keep",
                            song=self.locked_song,
                            reason="acoustic_continuity_keep",
                            track_changed=False,
                        )
                    self._reverify_misses += 1
                    self.segment_misses += 1
                    # Quick misses prove little, however different the sound: a new section of a song Shazam
                    # cannot name looks just like that. The words and the title notice real switches sooner.
                    # A track that has ended by its own length needs no such patience.
                    over = self._song_is_over()
                    unheard = time.monotonic() - self._reverify_started
                    patience = REVERIFY_ENDED_SECONDS if over else REVERIFY_PATIENCE_SECONDS
                    if self._reverify_misses >= (2 if over else 3) and (
                        unheard >= patience or self._reverify_reason == "smtc_change"
                    ):
                        log.debug(
                            "Confirmed track ended after %d misses (%s, drift=%.2f); unlocking '%s'",
                            self._reverify_misses, self._reverify_reason, acoustic_score, self.locked_song["title"],
                        )
                        self.unlock(reason=f"reverify_misses:{self._reverify_reason}")
                        return RecognitionOutcome(action="searching", reason="no_match", track_changed=True)
                    if self._reverify_misses >= 2 and self._doubt is None and self.locked_song.get("kind", "music") != "ambient":
                        # No pause announced this change: let the words of the sound since then judge it too.
                        self._doubt = _Doubt()
                        self._segment_started = max(self._segment_started, self._reverify_started)
                return RecognitionOutcome(
                    action="locked_keep",
                    song=self.locked_song,
                    reason="reverify_keep",
                    track_changed=False,
                )

            if not shazam_was_skipped:
                if acoustic_score < 0.16:
                    # Audio timbre & chroma still closely match the locked song (e.g. quiet bridge/noise/solo),
                    # so asking again within seconds only spends the quota. Rain keeps being asked about:
                    # a song may be hiding under it.
                    self.locked_misses = 0
                    ambient = self.locked_song.get("kind") == "ambient"
                    self.next_locked_recheck = time.monotonic() + (12.0 if ambient else self._locked_heartbeat_interval())
                    return RecognitionOutcome(
                        action="locked_keep",
                        song=self.locked_song,
                        reason="acoustic_continuity_keep",
                        track_changed=False,
                    )
                self.locked_misses += 1
                if self.locked_misses >= 4:
                    log.debug("4 consecutive misses during heartbeat; unlocking '%s'", self.locked_song["title"])
                    self.unlock(reason="heartbeat_misses")
                    return RecognitionOutcome(action="searching", reason="no_match", track_changed=True)
                self.next_locked_recheck = time.monotonic() + 6.0
            return RecognitionOutcome(
                action="locked_keep",
                song=self.locked_song,
                reason="heartbeat_keep",
                track_changed=False,
            )

        if not shazam_was_skipped:
            self.segment_misses += 1
            if self.segment_misses == 1:
                self._warm_whisper()
            # In Auto mode, explore up to 6 rescue variants when Shazam tokens are healthy,
            # or back off at 4 misses when tokens are low / no governor (protects against 429 on speech/podcasts).
            tokens_left = self._shazam_available_tokens()
            if self.rescue_mode == "slowed":
                max_fast_tries = 8 if (tokens_left is None or tokens_left >= 2) else 5
            elif tokens_left is not None and tokens_left >= 2 and self.rescue_mode != "off":
                max_fast_tries = 7
            elif self.rescue_mode in ("spedup", "noisy"):
                max_fast_tries = 5
            else:
                max_fast_tries = 4
            if self.segment_misses >= max_fast_tries:
                # The sound that nothing names keeps being asked about, but ever more rarely: at a steady
                # pace it used up the requests and the pause after a 429 fell on the next song.
                longest = SEARCH_BACKOFF_SPEECH_SECONDS if self._speech_only else SEARCH_BACKOFF_MAX_SECONDS
                # Counted from the first pause of this sound: how many quick tries are allowed moves with
                # the requests left, and counted from there a pause of 40 s was followed by one of 18 s.
                if not self._backoff_seen:
                    self._backoff_start = self.segment_misses
                self._backoff_seen = self.segment_misses
                backoff = min(longest, 12.0 * SEARCH_BACKOFF_STEP ** (self.segment_misses - self._backoff_start))
                if self._speech_only:
                    backoff = min(longest, backoff * 2.0)
                self.next_search_after_misses = time.monotonic() + backoff
                self._backoff_hints = self._steady_hints()
                log.debug(
                    "Segment %s had %d consecutive misses (incl. rescue); slowing search to %.0fs",
                    segment_id, self.segment_misses, backoff,
                )

        retry_in = self.shazam_retry_in()
        return RecognitionOutcome(
            action="searching",
            reason="shazam_cooldown" if retry_in > 0 else "no_match",
            track_changed=track_changed,
            retry_in=retry_in,
        )

    def _remember_smtc_verdict(self, track: dict, agrees: bool) -> None:
        self._smtc_audio[self._smtc_key(track)] = agrees
        if len(self._smtc_audio) > 200:
            self._smtc_audio.pop(next(iter(self._smtc_audio)))

    def _clear_reverify(self) -> None:
        self._reverify_pending = False
        self._reverify_reason = ""
        self._reverify_misses = 0
        self._reverify_started = 0.0
        self._reverify_asked = 0
        self._reverify_next_ask = 0.0

    def _song_still_heard(self, features) -> None:
        """Something other than Shazam heard the song on screen: end the doubt and do not raise it again at once."""
        now = time.monotonic()
        self._clear_reverify()
        self._position = None  # it may have been rewound or started over
        self._doubt_quiet_until = now + REVERIFY_PATIENCE_SECONDS
        if features is not None:
            self.acoustic_detector.seed(features)
        self.next_locked_recheck = max(self.next_locked_recheck, now + self._locked_heartbeat_interval())

    def _note_position(self, result: dict, seconds: float, speed_changed: bool) -> None:
        """Remember where in the track Shazam heard us, when that says anything about its end."""
        offset = result.get("offset")
        usable = isinstance(offset, (int, float)) and not speed_changed and result.get("match_kind", "recording") == "recording"
        self._position = (offset + seconds, time.monotonic()) if usable else None

    def _song_is_over(self) -> bool:
        """By its length, the locked track had ended when the doubt about it arose."""
        duration = (self.locked_song or {}).get("duration")
        if not self._position or not self._reverify_pending or not isinstance(duration, (int, float)):
            return False
        position, at = self._position
        return position + (self._reverify_started - at) >= duration - SONG_END_MARGIN_SECONDS

    def _recheck_must_wait(self, seconds: float) -> bool:
        """A doubted title costs a few well-spaced requests; the rest are kept for finding the next song."""
        if self.locked_song is None or not self._reverify_pending or self._reverify_reason == "smtc_change":
            return False
        if self._song_is_over():
            return False
        if self._unconfirmed is not None:  # a doubtful new name gets its second hearing, once, without waiting
            return self._reverify_asked > len(REVERIFY_ASK_GAPS) + 1
        if self._reverify_asked > len(REVERIFY_ASK_GAPS):
            return True
        now = time.monotonic()
        late = now - max(self._reverify_next_ask, self._reverify_started)
        if late < 0:
            return True
        # Capture mixes short windows in, so wait a little for one that holds what has been heard.
        # Not for good: between frequent pauses no window ever grows long.
        wanted = max(REVERIFY_MIN_CLIP_SECONDS, min(10.0, now - max(self._reverify_started, self._segment_started)))
        return (
            seconds < wanted and late < REVERIFY_CLIP_WAIT_SECONDS
            and (self._reverify_asked > 0 or now - self._reverify_started < 2 * REVERIFY_CLIP_WAIT_SECONDS)
        )

    def _superseded(self) -> RecognitionOutcome:
        return RecognitionOutcome(
            action="locked_keep" if self.locked_song else "searching",
            song=self.locked_song,
            reason="superseded",
        )

    def _start_lyrics_lookup(self, lookup) -> None:
        """Whisper takes seconds: run it beside the window pipeline, which picks the answer up later."""
        if self._whisper_busy():
            return
        segment_id, generation = self.current_segment_id, self._lock_generation

        def keep(task: asyncio.Task) -> None:
            if task.cancelled():
                return
            if task.exception() is not None:
                log.warning("Background lyrics lookup failed: %s", task.exception())
            elif task.result():
                self._lyrics_result = (segment_id, generation, task.result())

        self._lyrics_task = asyncio.create_task(lookup())
        self._lyrics_task.add_done_callback(keep)

    def _start_cover_check(self, samples: np.ndarray, rate: int) -> None:
        """Previews take seconds to fetch and compare: the next window picks the answer up."""
        if self._cover_task is not None and not self._cover_task.done():
            return
        segment_id, generation = self.current_segment_id, self._lock_generation

        def keep(task: asyncio.Task) -> None:
            if task.cancelled():
                return
            if task.exception() is not None:
                log.warning("Background cover check failed: %s", task.exception())
            elif task.result() and self._lyrics_result is None:
                self._lyrics_result = (segment_id, generation, task.result())

        self._cover_task = asyncio.create_task(self._check_cover_by_previews(samples, rate, live=True))
        self._cover_task.add_done_callback(keep)

    def _whisper_busy(self) -> bool:
        return any(task is not None and not task.done() for task in (self._lyrics_task, self._words_task))

    def _may_fetch_lyrics(self) -> bool:
        return bool(self.enricher is not None and not self.offline and not self.privacy_mode
                    and getattr(self, "online_lyrics", True))

    def _can_read_words(self) -> bool:
        return bool(
            self.lyrics_enabled and not self._whisper_unavailable and self._whisper_python
            and self.recent_audio_provider is not None and self._may_fetch_lyrics()
        )

    async def _is_song_on_screen(self, found: dict) -> bool:
        """The locked song under another name, which must not rename what is on screen."""
        shown = self.locked_song
        if shown is None or "ambient" in (shown.get("kind"), found.get("kind")):
            return False
        titles = [str(track.get("title", "")) for track in (shown, found)]
        # A melody or words match cannot tell whose recording plays; a fingerprint can.
        if found.get("match_kind") == "composition_unknown_version":
            if song_key(titles[0]) == song_key(titles[1]):
                return True
        elif (not same_artist(shown.get("artist", ""), found.get("artist", ""))
                or any(base_title(title) != title.strip() for title in titles)):  # a remix is its own track
            return False
        if not other_script(*titles) or not self._may_fetch_lyrics():
            return False
        async def compare() -> bool:
            for artist in dict.fromkeys((shown.get("artist", ""), found.get("artist", ""))):
                texts = [await self.enricher.fetch_lyrics(artist, base_title(title)) for title in titles]
                if all(texts):
                    return same_lyrics(*texts)
            return False

        try:
            return await asyncio.wait_for(compare(), TWO_NAMES_TIMEOUT)
        except Exception as err:  # unanswered in time: show what was just recognized
            log.info("Could not compare two titles: %s", type(err).__name__)
            return False

    def _settle_doubt(self, now: float, features=None) -> str:
        """Listen for the locked song's words after a pause. Returns why to drop it, or ""."""
        doubt = self._doubt
        if not self._can_read_words():
            return ""
        if doubt.task is not None:
            if not doubt.task.done():
                return ""
            task, doubt.task = doubt.task, None
            verdict = None if task.cancelled() or task.exception() else task.result()
            if verdict:
                self._doubt = None
                self._title_check_until = 0.0  # the sound has answered: a tab switch says nothing now
                if self._reverify_pending:  # and Shazam naming nothing says nothing either
                    self._song_still_heard(features)
                return ""
            if verdict is False:
                doubt.misses += 1
            # One reading can mishear, so it takes two, unless the title moved on as well.
            if doubt.misses >= (1 if doubt.title_moved else 2):
                return "words_changed"
            if verdict is None and doubt.title_moved:
                return "title_changed"
            if doubt.no_text or doubt.reads >= 4:
                self._doubt = None  # words cannot tell here: leave it to the fingerprint checks
                return ""
            doubt.next_read = now + 6.0
        if now >= doubt.next_read and not self._whisper_busy():
            clip = self._segment_clip(14.0)
            if clip is not None and len(clip[0]) >= clip[1] * clip[2] * 2 * 8:  # 8 s of 16-bit sound
                doubt.reads += 1
                self._words_task = doubt.task = asyncio.create_task(
                    self._hear_locked_song(doubt, dict(self.locked_song), clip)
                )
        return ""

    async def _hear_locked_song(self, doubt: _Doubt, track: dict, clip: tuple) -> bool | None:
        """Whether the words sung since the pause are the locked song's own."""
        try:
            text = await self.enricher.fetch_lyrics(track["artist"], base_title(track["title"]))
            if not text:
                doubt.no_text = True
                return None
            raw, rate, channels = clip
            heard = await asyncio.to_thread(self._transcribe, decode_audio(raw, channels), rate, raw, channels)
            heard = clean_whisper_lyrics(heard)
            verdict = lyrics_verdict(heard, text)
            log.info(
                "Words after a pause: %.0f%% fit the song on screen (%s)",
                lyrics_overlap(heard, text)[0] * 100, {True: "same", False: "different", None: "unclear"}[verdict],
            )
            return verdict
        except Exception as err:
            log.info("Words after a pause skipped: %s", type(err).__name__)
            return None

    def _take_lyrics_result(self) -> dict | None:
        if self._lyrics_result is None:
            return None
        segment_id, generation, track = self._lyrics_result
        self._lyrics_result = None
        stale = segment_id != self.current_segment_id or generation != self._lock_generation
        return None if stale or self.offline or self.privacy_mode else track

    def _call_local_recognize(self, samples: np.ndarray, rate: int, strict: bool) -> dict | None:
        try:
            return self.local.recognize(samples, rate, strict=strict)
        except TypeError:
            return self.local.recognize(samples, rate)

    def _shazam_available_tokens(self) -> int | None:
        http_client = getattr(self.shazam, "http_client", None) if self.shazam is not None else None
        if http_client is not None and hasattr(http_client, "available_tokens"):
            return int(http_client.available_tokens())
        return None

    def _was_recently_failed(self, clip_hash: str) -> bool:
        now = time.monotonic()
        while self._recent_failed_hashes and now - self._recent_failed_hashes[0][0] > 45.0:
            self._recent_failed_hashes.popleft()
        return any(h == clip_hash for _, h in self._recent_failed_hashes)

    def _remember_failed(self, clip_hash: str) -> None:
        self._recent_failed_hashes.append((time.monotonic(), clip_hash))

    async def _check_privacy_speech_gate(
        self,
        raw: bytes,
        rate: int,
        channels: int,
        *,
        privacy_speech_present: bool = False,
        condition=None,
    ) -> tuple[bool, object]:
        """Shared privacy gate before any external cloud call (auto, manual Identify Now, retroactive, or file)."""
        if not self.privacy_mode:
            return False, condition
        if privacy_speech_present:
            log.debug("Privacy Mode: blocked external cloud upload (active speech/comm signal)")
            return True, condition
        if condition is None and raw and rate > 0 and channels > 0:
            condition = await asyncio.to_thread(analyze_audio_condition, raw, rate, channels)
        if condition is not None and getattr(condition, "speech_mod_ratio", 0.0) >= 0.30:
            log.debug(
                "Privacy Mode: blocked external cloud upload (speech_mod_ratio=%.2f)",
                condition.speech_mod_ratio,
            )
            return True, condition
        return False, condition

    async def recognize_file(
        self,
        samples: np.ndarray,
        rate: int,
        *,
        privacy_speech_present: bool = False,
        allow_cover_fallbacks: bool = True,
    ) -> dict | None:
        """Identify an uploaded or buffered audio clip via local catalog, smart offsets, and DSP rescue variants."""
        self.last_file_block_reason = ""
        if len(samples) == 0 or rate <= 0:
            return None

        if self.local is not None and self.local.index:
            local_match = await asyncio.to_thread(self.local.recognize, samples, rate)
            if local_match:
                return await self._enrich_track(local_match)

        if self.offline:
            return None

        # Shared Privacy gate before calling any external cloud engine on buffered/uploaded audio.
        if self.privacy_mode:
            check_samples = samples[-int(rate * 20.0):] if len(samples) > int(rate * 20.0) else samples
            raw_clip = np.clip(check_samples, -32767, 32767).astype("<i2").tobytes()
            blocked, _ = await self._check_privacy_speech_gate(
                raw_clip,
                rate,
                1,
                privacy_speech_present=privacy_speech_present,
            )
            if blocked:
                self.last_file_block_reason = "privacy_speech_skip"
                return None

        total_sec = len(samples) / rate
        clip_len = int(rate * min(11.0, total_sec))
        if total_sec > 12.5:
            best_windows = await asyncio.to_thread(
                select_best_music_window, samples, rate, target_seconds=min(11.0, total_sec), max_candidates=3,
            )
            offsets = [st for st, _ in best_windows]
            if 0 not in offsets and len(offsets) < 3:
                offsets.append(0)
        else:
            offsets = [0]

        for idx, start in enumerate(offsets):
            segment = samples[start:start + clip_len]
            if len(segment) < rate * 2:
                continue
            if self.privacy_mode:
                raw_seg = np.clip(segment, -32767, 32767).astype("<i2").tobytes()
                seg_blocked, _ = await self._check_privacy_speech_gate(raw_seg, rate, 1)
                if seg_blocked:
                    self.last_file_block_reason = "privacy_speech_skip"
                    return None
            wav_16k = wav_sample(segment, rate, target_rate=16000)
            result = await self.lookup_shazam(wav_16k, bypass_min_interval=(idx == 0))
            if result is SHAZAM_SKIPPED or result is SHAZAM_UNAVAILABLE:
                result = None
            if not result:
                result = await self._run_fallbacks(
                    wav_16k, segment, rate, bypass_interval=True, allow_cover_fallbacks=allow_cover_fallbacks,
                )
            if result:
                result = await self._enrich_track(result)
                self._schedule_learn(result, segment, rate)
                return result

        # If standard clean offsets missed, run Audio Rescue DSP (rain/reverb, harmonic, slowed, sped-up)!
        if self.rescue_mode != "off":
            mid_start = offsets[0]
            mid_seg = samples[mid_start:mid_start + clip_len]
            if len(mid_seg) >= rate * 2:
                raw_mono = np.clip(mid_seg, -32767, 32767).astype("<i2").tobytes()
                cond = await asyncio.to_thread(analyze_audio_condition, raw_mono, rate, 1)
                blocked, cond = await self._check_privacy_speech_gate(raw_mono, rate, 1, condition=cond)
                if blocked:
                    self.last_file_block_reason = "privacy_speech_skip"
                    return None
                plan = build_rescue_plan(cond, rescue_mode=self.rescue_mode, sticky_hint=self._sticky_rescue)[:12]
                for variant in plan:
                    rescued, r_rate = await asyncio.to_thread(apply_rescue_variant, raw_mono, rate, 1, variant.name)
                    result = None
                    if (
                        self.local is not None
                        and self.local.index
                        and variant.name.startswith(SPEED_VARIANTS)
                        and len(rescued) >= int(r_rate * 2.5)
                    ):
                        result = await asyncio.to_thread(self._call_local_recognize, rescued, r_rate, True)
                    if not result:
                        wav_16k = wav_sample(rescued, r_rate, target_rate=16000)
                        result = await self.lookup_shazam(wav_16k, bypass_min_interval=True)
                        if result is SHAZAM_SKIPPED or result is SHAZAM_UNAVAILABLE:
                            result = None
                        if not result:
                            result = await self._run_fallbacks(
                                wav_16k,
                                mid_seg,
                                rate,
                                bypass_interval=True,
                                allow_cover_fallbacks=False,
                            )
                    if result:
                        result = dict(result)
                        result["source"] = f"{result['source']} · {variant.label}"
                        result = await self._enrich_track(result)
                        self._schedule_learn(result, mid_seg, rate)
                        return result

        # Final file fallback: local melody chroma cover match + vocal Whisper lyrics!
        if allow_cover_fallbacks and self.local is not None and hasattr(self.local, "recognize_melody") and len(samples) >= rate * 4:
            try:
                mel = await asyncio.to_thread(self.local.recognize_melody, samples, rate)
                if mel.get("match_kind") == "composition_unknown_version" and mel.get("best"):
                    best_mel = dict(mel["best"])
                    if (
                        float(best_mel.get("score") or 0.0) >= 0.68
                        and float(best_mel.get("aligned_sim") or 0.0) >= 0.68
                        and float(best_mel.get("contrast") or 0.0) >= 0.18
                    ):
                        return await self._enrich_track(best_mel)
            except Exception as err:
                log.debug("File melody fallback failed: %s", err)
        if allow_cover_fallbacks and self.lyrics_enabled and not self._whisper_unavailable and not self.privacy_mode and len(samples) >= rate * 5:
            lyr = await self.try_source(
                "Lyrics",
                lambda _: self.recognize_lyrics(samples, rate),
                b"",
                interval=0.0,
                timeout=22.0,
            )
            if lyr:
                return await self._enrich_track(lyr)
        return None

    async def _run_fallbacks(
        self,
        wav: bytes,
        samples: np.ndarray,
        rate: int,
        *,
        raw: bytes = b"",
        channels: int = 1,
        bypass_interval: bool = False,
        allow_cover_fallbacks: bool = True,
        free_only: bool = False,
    ) -> dict | None:
        interval = 0.0 if bypass_interval else FALLBACK_MIN_INTERVAL
        if self.audd_token and not free_only:
            res = await self.try_source("AudD", self.recognize_audd, wav, interval=interval)
            if res:
                return res
            if allow_cover_fallbacks and (self.segment_misses >= 1 or bypass_interval):
                res_hum = await self.try_source("AudD-Humming", self.recognize_audd_humming, wav, interval=max(interval, 6.0))
                if res_hum:
                    return res_hum
        if self.acr_host and self.acr_key and self.acr_secret and not free_only:
            res = await self.try_source("ACRCloud", self.recognize_acrcloud, wav, interval=interval)
            if res:
                return res
        if self.acoustid_key and self.fpcalc_path and not free_only:
            res = await self.try_source("AcoustID", self.recognize_acoustid, wav, interval=interval)
            if res:
                return res
        if self.audiotag_key and not free_only:
            res = await self.try_source("AudioTag", self.recognize_audiotag, wav, interval=max(interval, 10.0))
            if res:
                return res
        if allow_cover_fallbacks and self.lyrics_enabled and not self._whisper_unavailable and not self.privacy_mode and len(samples) >= rate * 5:
            # Trigger local Whisper+LRCLIB when Shazam is rate-limited OR after 2+ fingerprint misses (vocal covers/remixes).
            if self.shazam_retry_in() > 0 or self.segment_misses >= 2 or bypass_interval:
                def lookup():
                    return self.try_source(
                        "Lyrics",
                        lambda _: self.recognize_lyrics(samples, rate, raw=raw, channels=channels),
                        wav,
                        interval=18.0,
                        timeout=30.0 if bypass_interval else 45.0,
                    )

                # A manual scan or a file waits for the answer; live windows must not.
                if bypass_interval:
                    res = await lookup()
                    if res:
                        return res
                elif not self._speech_only:
                    self._start_lyrics_lookup(lookup)

        # Automatic Live Cover / Instrumental Recognition (when exact acoustic fingerprints miss):
        # 1) Local multi-section melody chroma (fast ~25 ms, zero network, works even in Privacy Mode)
        # 2) Free online studio-preview acoustic melody verification (only when Privacy Mode is OFF)
        cover_trigger = (
            allow_cover_fallbacks
            and len(samples) >= rate * 5
            and (self.segment_misses >= 2 or self.shazam_retry_in() > 0 or self.network_down or bypass_interval)
        )
        if cover_trigger and self.local is not None and hasattr(self.local, "recognize_melody"):
            try:
                mel_res = await asyncio.to_thread(self.local.recognize_melody, samples, rate)
                if mel_res.get("match_kind") == "composition_unknown_version" and mel_res.get("best"):
                    best_mel = dict(mel_res["best"])
                    # Automatic background matching only takes a match that stands by itself.
                    if is_strong_match(best_mel):
                        best_mel["source"] = "Кавер / Мелодия (локально)"
                        log.info(
                            "Automatic live local cover match: %s - %s (score=%.2f, aligned=%.2f, contrast=%.2f, shift=%+d, tempo=%.2fx)",
                            best_mel["artist"], best_mel["title"],
                            best_mel.get("score", 0.0), best_mel.get("aligned_sim", 0.0),
                            best_mel.get("contrast", 0.0), best_mel.get("transposition", 0),
                            best_mel.get("tempo_ratio", 1.0),
                        )
                        return best_mel
            except Exception as err:
                log.debug("Live local cover melody check failed: %s", err)

        if (
            cover_trigger
            and self._previews_allowed()
            and self.enricher is not None
            and self.session is not None
            and self.context_hints_provider is not None
            and (bypass_interval or time.monotonic() >= self._live_cover_next)
        ):
            if bypass_interval:  # a manual scan or a file waits for the answer; live windows must not
                found = await self._check_cover_by_previews(samples, rate, live=False)
                if found:
                    return found
            else:
                self._start_cover_check(samples, rate)
        return None

    def _context_hints(self) -> list[str]:
        """Tab and player titles, empty when none are available or allowed."""
        try:
            return [str(h) for h in (self.context_hints_provider() or [])] if self.context_hints_provider else []
        except Exception:
            return []

    def _steady_hints(self) -> tuple[str, ...]:
        """The titles without what changes by itself: an unread counter or a clock in a tab title."""
        # A title of digits alone ("1984") has nothing else to go by, so it stays as it is.
        return tuple(
            (re.sub(r"[\W\d_]+", " ", hint).strip() or hint.strip()).casefold() for hint in self._context_hints()
        )

    def _player_title(self) -> str:
        """What Windows says is playing, empty when it says nothing."""
        info = self.media_watcher.current_media() if self.media_watcher is not None else None
        if info is None or info.status != "Playing":
            return ""
        return f"{info.raw_artist} {info.raw_title}".strip()

    def _title_moved_on(self) -> bool:
        """The title that named the locked song now names something else."""
        hints = self._context_hints()
        if self.locked_song is None or not self._lock_hints or not hints:  # no hints in private mode
            return False
        title = [self.locked_song.get("title", "")]
        player = self._player_title()
        if player and self._lock_player:
            # The player knows what is playing; a window title follows whichever tab is in front.
            return not _titles_named([player], title)
        new = [hint for hint in hints if hint not in self._lock_hints]
        return bool(new) and not _titles_named(new, title)

    def _title_disagrees(self, track: dict) -> bool:
        """The tab or player title exists and mentions neither the song nor the artist."""
        hints = self._context_hints()
        if not hints:
            return False
        return not _titles_named(hints, [track.get("title", ""), track.get("artist", "")])

    def _segment_clip(self, seconds: float) -> tuple[bytes, int, int] | None:
        """The sound since the last pause from the rolling buffer, at most `seconds` of it."""
        if self.recent_audio_provider is None:
            return None
        age = min(seconds, time.monotonic() - self._segment_started)
        return self.recent_audio_provider(age) if age >= 2.0 else None

    def _segment_audio(self, seconds: float) -> tuple[np.ndarray, int] | None:
        """More of the current track than one window holds, as mono samples."""
        clip = self._segment_clip(seconds)
        if clip is None:
            return None
        raw, rate, channels = clip
        return decode_audio(raw, channels), rate

    async def _check_cover_by_previews(self, samples: np.ndarray, rate: int, *, live: bool) -> dict | None:
        """Compare the melody with 30 s previews of the songs the tab or player titles mention."""
        try:
            hints = [str(h) for h in self.context_hints_provider() or []]
        except Exception:
            hints = []
        if not hints:
            log.debug("Cover check: no tab or player title to search by")
            return None
        if live and self.recent_audio_provider is not None:
            longer = self._segment_audio(30.0)
            # Short clips cannot tell songs apart, so wait until there is enough of this track.
            if longer is None or len(longer[0]) < longer[1] * 18:
                return None
            samples, rate = longer
        self._live_cover_next = time.monotonic() + 15.0
        try:
            from melody_matcher import extract_chroma_sequence
            from online_melody import expand_search_queries, match_online_previews, titles_named_in

            queries: list[str] = []
            for hint in hints:
                for query in expand_search_queries(hint):
                    if query.casefold() not in {x.casefold() for x in queries}:
                        queries.append(query)
            if not queries:
                return None
            chroma = await asyncio.to_thread(extract_chroma_sequence, samples, rate, max_frames=260)
            # Previews may have been switched off during the analysis.
            if len(chroma) < 12 or not self._previews_allowed():
                return None
            result, compared = await asyncio.wait_for(
                match_online_previews(chroma, queries[:3], self.enricher, self.session, max_previews=14, hints=hints),
                timeout=15.0,
            )
            best = result.get("best") if result.get("match_kind") == "composition_unknown_version" else None
            # Nobody asked for this answer, so it needs the title behind it or a clear match.
            if best and not (is_strong_match(best) or (
                float(best.get("score") or 0.0) >= NAMED_SONG_SCORE and titles_named_in(hints, [best.get("title", "")])
            )):
                best = None
            if not compared:  # the search gave nothing to compare with: ask again soon, not after the usual wait
                self._live_cover_next = time.monotonic() + 5.0
            top = (result.get("candidates") or [{}])[0]
            log.info(
                "Cover check by melody: %d title(s), %.0f s of sound, %d preview(s), best score %.2f, %s",
                len(hints), len(samples) / rate, compared, float(top.get("score") or 0.0),
                "match" if best else "no match",
            )
            if not best or not self._previews_allowed():
                return None
            best = dict(best)
            best["source"] = f"Кавер / Мелодия ({best.get('provider') or 'Deezer/iTunes'})"
            best["two_signs"] = bool(titles_named_in(hints, [best.get("title", "")]))
            return best
        except Exception as err:
            log.info("Cover check by melody skipped: %s", type(err).__name__)
            return None

    async def _confirm_named_song(self, heard: str, tightened) -> dict | None:
        """The title names a song and the sung words are its words: two independent signs."""
        if self.context_hints_provider is None or not self._previews_allowed():
            return None
        try:
            hints = [str(h) for h in self.context_hints_provider() or []]
            if not hints:
                return None
            from online_melody import named_candidates

            candidates = await named_candidates(hints, self.enricher)
            for item in candidates:
                if tightened():
                    return None
                title = base_title(item["title"])
                text = await self.enricher.fetch_lyrics(item["artist"], title)
                if not text:
                    log.info("Cover check by words: no text of a named song was found")
                    continue
                share, shared = lyrics_overlap(heard, text)
                log.info("Cover check by words: %.0f%% of the heard text fits a named song (%d fragments)", share * 100, shared)
                if lyrics_confirm(heard, text):
                    found = song(
                        title, item["artist"], "Кавер · по словам песни", item.get("cover", ""),
                        album=item.get("album", ""), genre=item.get("genre", ""), confidence="medium",
                    )
                    if found:
                        found.update(match_kind="composition_unknown_version", catalog_verified=True, two_signs=True)
                    return found
            if not candidates:
                log.info("Cover check by words: the titles name no song from the catalogue")
        except Exception as err:
            log.info("Cover check by words skipped: %s", type(err).__name__)
        return None

    def shazam_retry_in(self) -> float:
        return max(0.0, self.shazam_pause_until - time.monotonic())

    def shazam_ready(self, *, bypass_min_interval: bool = False) -> bool:
        now = time.monotonic()
        if self.shazam_busy or now < self.shazam_pause_until:
            return False
        if bypass_min_interval:
            return True
        return now >= self.shazam_next_request

    def fallback_ready(self) -> bool:
        now = time.monotonic()
        if now >= self.shazam_pause_until:
            return False
        return self.any_fallback_ready()

    def any_fallback_ready(self, *, force: bool = False) -> bool:
        now = time.monotonic()
        lyrics_allowed = (
            self.lyrics_enabled
            and not self._whisper_unavailable
            and not self.privacy_mode
            and (force or not self._speech_only)
            and (force or self.shazam_retry_in() > 0 or self.segment_misses >= 2)
        )
        checks = [
            ("AudD", bool(self.audd_token)),
            ("ACRCloud", bool(self.acr_host and self.acr_key and self.acr_secret)),
            ("AcoustID", bool(self.acoustid_key and self.fpcalc_path)),
            ("AudioTag", bool(self.audiotag_key)),
            ("Lyrics", lyrics_allowed),
        ]
        for name, enabled in checks:
            if enabled and (force or now >= self.next_attempt.get(name, 0.0)):
                return True
        return False

    def engine_status(self) -> dict:
        """Return live engine health snapshot for the Web UI and diagnostics."""
        now = time.monotonic()
        shazam_cd = max(0, int(math.ceil(self.shazam_pause_until - now)))
        status = {
            "local": {
                "state": "ready",
                "library": getattr(self.local, "library_count", 0) if self.local else 0,
                "cached": getattr(self.local, "learned_count", 0) if self.local else 0,
            },
            "smtc": (
                self.media_watcher.health()
                if self.media_watcher is not None
                else {"state": "disabled", "backend": "none", "detail": ""}
            ),
            "shazam": {
                "state": "offline" if self.offline else ("cooldown" if shazam_cd > 0 else ("busy" if self.shazam_busy else "ready")),
                "retry_in": shazam_cd,
                "requests": self.shazam_requests_total,
                "tokens": self._shazam_available_tokens(),
            },
            "rescue": {
                "mode": self.rescue_mode,
                "active": self._sticky_rescue or "",
            },
        }
        if self.mode == "audio_only":
            status["smtc"] = {"state": "bypassed", "backend": status["smtc"].get("backend", "none"), "detail": "Audio-only mode"}

        for key, name, configured in (
            ("audd", "AudD", bool(self.audd_token)),
            ("acrcloud", "ACRCloud", bool(self.acr_host and self.acr_key and self.acr_secret)),
            ("acoustid", "AcoustID", bool(self.acoustid_key and self.fpcalc_path)),
            ("audiotag", "AudioTag", bool(self.audiotag_key)),
            ("lyrics", "Lyrics", bool(self.lyrics_enabled and not self._whisper_unavailable)),
        ):
            if not configured:
                status[key] = {"state": "unconfigured", "retry_in": 0}
            else:
                cd = max(0, int(math.ceil(self.next_attempt.get(name, 0.0) - now)))
                status[key] = {
                    "state": "offline" if self.offline else ("cooldown" if cd > 0 and self.failures.get(name, 0) > 0 else "ready"),
                    "retry_in": cd if self.failures.get(name, 0) > 0 else 0,
                }
        return status

    async def lookup_shazam(self, wav: bytes, *, bypass_min_interval: bool = False):
        if self.offline:  # may have been switched on while the clip was being prepared
            return SHAZAM_SKIPPED
        now = time.monotonic()
        if now < self.shazam_pause_until:
            return SHAZAM_UNAVAILABLE
        if self.shazam_busy or (not bypass_min_interval and now < self.shazam_next_request):
            return SHAZAM_SKIPPED

        self.shazam_next_request = now + self.shazam_interval
        self.shazam_busy = True
        self.shazam_requests_total += 1
        try:
            result = await asyncio.wait_for(self.recognize_shazam(wav), timeout=SHAZAM_TIMEOUT)
        except ShazamBudgetSpent as wait:
            # Our own request budget, not an answer from Shazam: no cooldown, no escalation.
            self.shazam_next_request = time.monotonic() + float(wait.retry_after or 0.0)
            return SHAZAM_SKIPPED
        except ShazamRateLimited as error:
            self.shazam_rate_limits += 1
            self.shazam_successes = 0
            self.shazam_interval = min(20.0, max(SHAZAM_MIN_INTERVAL, self.shazam_interval) * 1.5)
            base_delay = min(300.0, SHAZAM_RATE_LIMIT_BASE * (2 ** min(self.shazam_rate_limits - 1, 3)))
            jitter = random.uniform(0.9, 1.1)
            delay = max(float(error.retry_after or 0.0), base_delay * jitter)
            self.shazam_pause_until = time.monotonic() + delay
            self.rate_limited_at = time.monotonic()
            if (self.locked_song or {}).get("kind") != "ambient":  # a song may still be hiding under the rain
                self.next_locked_recheck = max(self.next_locked_recheck, self.rate_limited_at + HEARTBEAT_AFTER_LIMIT_SECONDS)
            log.warning(
                "Shazam rate limit (HTTP 429); pausing Shazam for %.0f s (streak=%d)",
                delay, self.shazam_rate_limits,
            )
            self.network_down = False
            return SHAZAM_UNAVAILABLE
        except (aiohttp.ClientError, TimeoutError, OSError) as error:
            self.log_shazam_failure(error)
            self.network_down = True
            return SHAZAM_UNAVAILABLE
        except SOURCE_ERRORS as error:
            self.log_shazam_failure(error)
            return None
        finally:
            self.shazam_busy = False
            elapsed = (time.monotonic() - now) * 1000.0
            log.debug("Shazam lookup finished in %.1f ms (clip %.1f s)", elapsed, _clip_seconds(wav))
            if self.timing:
                print(f"  Shazam lookup {elapsed:.1f} ms")

        # Successful HTTP response: recover quickly from prior rate-limit backoff!
        self.network_down = False
        self.shazam_successes += 1
        if self.shazam_rate_limits > 0 or self.shazam_successes >= 2:
            self.shazam_rate_limits = 0
            self.shazam_interval = max(SHAZAM_MIN_INTERVAL, self.shazam_interval * 0.75)
            self.shazam_successes = 0
        return result

    def log_shazam_failure(self, error):
        now = time.monotonic()
        if now >= self.shazam_next_log:
            log.warning("Shazam lookup failed (%s); trying a fresh audio window", type(error).__name__)
            self.shazam_next_log = now + 15

    async def try_source(self, name: str, recognize, wav: bytes, interval: float = 0.0, timeout: float = 8.0):
        if self.offline:
            return None
        now = time.monotonic()
        if now < self.next_attempt.get(name, 0.0):
            return None
        self.next_attempt[name] = now + interval
        try:
            result = await asyncio.wait_for(recognize(wav), timeout=timeout)
        except SOURCE_ERRORS as error:
            failures = self.failures.get(name, 0) + 1
            self.failures[name] = failures
            delay = min(300.0, 15.0 * (2 ** min(failures - 1, 5)))
            wait = max(interval, delay)
            self.next_attempt[name] = time.monotonic() + wait
            log.warning("%s unavailable (%s); retry in %.0f s", name, type(error).__name__, wait)
            return None
        self.failures.pop(name, None)
        return result

    async def recognize_shazam(self, wav: bytes) -> dict | None:
        result = await self.shazam.recognize(wav)
        if not isinstance(result, dict):
            return None
        # Respect Shazam's server-suggested retryms hint on non-matches.
        retry_ms = result.get("retryms")
        matches = result.get("matches") or []
        track = result.get("track")
        if track and matches:
            first = matches[0]
            # Reject wildly skewed false positives (> 8% time/frequency skew).
            skew = 0.0
            try:
                skew = max(abs(float(first.get("timeskew", 0.0))), abs(float(first.get("frequencyskew", 0.0))))
                if skew > 0.08:
                    log.debug("Rejected heavily skewed Shazam match (skew=%.4f)", skew)
                    return None
            except (TypeError, ValueError):
                pass
            images = track.get("images") or {}
            album = ""
            for section in track.get("sections") or []:
                for meta in section.get("metadata") or []:
                    if str(meta.get("title", "")).casefold() == "album" and meta.get("text"):
                        album = str(meta["text"])
                        break
                if album:
                    break
            offset = first.get("offset")
            genre = str((track.get("genres") or {}).get("primary") or "").strip()
            matched = song(
                track.get("title"),
                track.get("subtitle"),
                "Shazam",
                images.get("coverarthq") or images.get("coverart") or "",
                album=album,
                genre=genre,
                offset=offset,
                confidence_score=round(max(0.68, min(0.98, 0.96 - skew * 3.0)), 2),
            )
            if matched is not None:
                matched["skew"] = round(skew, 4)
            return matched
        if isinstance(retry_ms, (int, float)) and retry_ms > 0:
            # The short first window and the long clean one are both followed at once: the third request is
            # the first filter, which named most songs the clean sound did not. After that, wait as asked.
            limit = SHAZAM_MAX_RETRY_HINT if self.segment_misses >= 2 else SHAZAM_MIN_INTERVAL
            hint_sec = min(limit, retry_ms / 1000.0)
            self.shazam_next_request = max(self.shazam_next_request, time.monotonic() + hint_sec)
            log.debug("Shazam returned no_match (server retryms=%s, capped_wait=%.1fs)", retry_ms, hint_sec)
        return None

    @staticmethod
    def _parse_audd_track(track: dict, source_label: str = "AudD") -> dict | None:
        return parse_audd_track(track, source_label)

    async def recognize_audd(self, wav: bytes) -> dict | None:
        return await audd_recognize(self.post_audio, self.audd_token, wav)

    async def recognize_audd_humming(self, wav: bytes) -> dict | None:
        """AudD recognizeWithOffset endpoint: supports humming, live, covers & offset-tolerant neural matching."""
        return await audd_recognize_humming(self.post_audio, self.audd_token, wav)

    async def recognize_audd_lyrics(self, lyrics_text: str) -> dict | None:
        """AudD findLyrics endpoint as a strong backup for vocal covers when AudD token is configured."""
        return await audd_recognize_lyrics(self.session, self._read_json, self.audd_token, lyrics_text, SOURCE_ERRORS)

    async def recognize_acrcloud(self, wav: bytes, *, include_humming: bool = True) -> dict | None:
        return await acrcloud_recognize(
            self.post_audio,
            self.acr_host,
            self.acr_key,
            self.acr_secret,
            wav,
            include_humming=include_humming,
        )

    async def recognize_acoustid(self, wav: bytes) -> dict | None:
        """Free Chromaprint + AcoustID (MusicBrainz) recognition when fpcalc & key are configured."""
        return await acoustid_recognize(self.session, self._read_json, self.fpcalc_path, self.acoustid_key, wav)

    async def recognize_audiotag(self, wav: bytes) -> dict | None:
        """Optional AudioTag.info REST API fallback."""
        return await audiotag_recognize(self.session, self.post_audio, self._read_json, self.audiotag_key, wav)

    def close(self) -> None:
        """Cleanly terminate resident helper workers (e.g. Whisper subprocess) on shutdown."""
        for task in (self._lyrics_task, self._words_task, self._cover_task):
            if task is not None:
                task.cancel()
        if self._whisper_worker is not None:
            try:
                self._whisper_worker.close()
            except Exception:
                pass
            self._whisper_worker = None

    def _whisper_gpu_dir(self) -> str:
        if self.whisper_device == "cpu" or not (nvidia_driver_present() and has_gpu_pack()):
            return ""
        return str(gpu_pack_dir())

    def _get_whisper_worker(self, gpu_dir: str) -> _WhisperWorker:
        with _whisper_start_lock:  # two searches must not start two workers
            if self._whisper_worker is not None and getattr(self._whisper_worker, "gpu_dir", "") != gpu_dir:
                self._whisper_worker.close()  # the setting changed
                self._whisper_worker = None
            if self._whisper_worker is None:
                python = sys.executable if self._whisper_python == "inprocess" else self._whisper_python
                self._whisper_worker = _WhisperWorker(python, gpu_dir)
            return self._whisper_worker

    def _warm_whisper(self) -> None:
        """Load the words reader at the first miss: by the second, when it is asked, it is ready."""
        if (
            self._whisper_warmed or not self.lyrics_enabled or self._whisper_unavailable or self._speech_only
            or self.offline or self.privacy_mode or not self._whisper_python
        ):
            return
        gpu_dir = self._whisper_gpu_dir()
        if self._whisper_python == "inprocess" and not gpu_dir:
            return  # the words are read inside this process: a separate one would load the model for nothing
        self._whisper_warmed = True
        worker = self._get_whisper_worker(gpu_dir)
        threading.Thread(target=worker.start, name="hearshape-whisper-warm", daemon=True).start()

    def apply_whisper_device(self) -> None:
        """Act on the setting now: try the card at once, or let go of it and its video memory."""
        if not self._whisper_python:
            return
        gpu_dir = self._whisper_gpu_dir()
        if not gpu_dir:
            if getattr(self._whisper_worker, "gpu_dir", ""):
                self._get_whisper_worker("")  # closes the card's process
            return
        self._whisper_checking = True
        try:
            self._get_whisper_worker(gpu_dir).start()
        finally:
            self._whisper_checking = False

    def whisper_gpu_status(self) -> dict:
        worker = self._whisper_worker
        current = worker is not None and getattr(worker, "gpu_dir", "") == self._whisper_gpu_dir()
        return {
            "available": bool(self._whisper_python) and nvidia_driver_present(),
            "choice": self.whisper_device,
            "active": getattr(worker, "device", "") if current else "",
            "checking": self._whisper_checking,
            **gpu_pack_status(),
        }

    def _transcribe(self, samples: np.ndarray, rate: int, raw: bytes, channels: int) -> str:
        """Local Whisper on the vocals of the last 14 seconds. Blocking: run it in a thread."""
        from audio_analysis import resample_audio
        if raw and channels == 2:
            left, right = extract_stereo(raw, channels)
            enhanced = enhance_vocals_for_lyrics(left, rate, right)
        else:
            enhanced = enhance_vocals_for_lyrics(samples, rate)
        # Use up to last 14 seconds so Whisper hears 1-3 complete vocal lines
        max_len = int(rate * 14.0)
        if len(enhanced) > max_len:
            enhanced = enhanced[-max_len:]
        audio_16k, _ = resample_audio(enhanced, rate, 16000)

        gpu_dir = self._whisper_gpu_dir()
        # The card always runs in its own process: a driver crash must not take HearShape down.
        if self._whisper_python == "inprocess" and not gpu_dir:
            if self._whisper_model is None:
                try:
                    from faster_whisper import WhisperModel  # type: ignore
                except ImportError:
                    self._whisper_unavailable = True
                    return ""
                preferred = [os.getenv("HEARSHAPE_WHISPER_MODEL", "").strip(), "small", "base", "tiny"]
                loaded = None
                for model_name in [m for m in preferred if m]:
                    try:
                        loaded = WhisperModel(model_name, device="cpu", compute_type="int8", local_files_only=True)
                        log.info("Loaded local Whisper model %r for Lyrics backup recognition", model_name)
                        break
                    except Exception:
                        continue
                if loaded is None:
                    self._whisper_unavailable = True
                    log.debug("Lyrics fallback disabled: no cached local Whisper model found")
                    return ""
                self._whisper_model = loaded
            audio_norm = np.clip(audio_16k / 32768.0, -1.0, 1.0).astype(np.float32)
            segments, _ = self._whisper_model.transcribe(
                audio_norm,
                vad_filter=False,
                condition_on_previous_text=False,
                no_speech_threshold=0.78,
                log_prob_threshold=-1.2,
                beam_size=2,
                temperature=[0.0, 0.4],
            )
            return " ".join(seg.text.strip() for seg in segments if seg.text.strip())

        # Persistent resident cross-environment worker (loads model ONCE instead of 2.3s cold boot every call!)
        worker = self._get_whisper_worker(gpu_dir)
        wav_bytes = wav_sample(audio_16k, 16000)
        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                tmp.write(wav_bytes)
                tmp_path = tmp.name
            out_text = worker.transcribe_file(tmp_path)
            if worker.unavailable:
                self._whisper_unavailable = True
            return out_text
        except OSError:
            return ""
        finally:
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    async def recognize_lyrics(
        self,
        samples: np.ndarray,
        rate: int,
        *,
        raw: bytes = b"",
        channels: int = 1,
    ) -> dict | None:
        """Free local Whisper transcription (in-process or resident system-Python worker) + CJK/RU/EN LRCLIB match."""
        if self._whisper_unavailable or self.enricher is None or not self._whisper_python:
            return None
        private_at_entry = self.privacy_mode

        def tightened() -> bool:
            # Transcription takes seconds: the user may have forbidden sending its text meanwhile.
            return (self.offline or (self.privacy_mode and not private_at_entry)
                    or not getattr(self, "online_lyrics", True))

        raw_text = await asyncio.to_thread(self._transcribe, samples, rate, raw, channels)
        text = clean_whisper_lyrics(raw_text)
        if not text or tightened():
            return None
        log.debug("Lyrics transcription candidate: %r", text[:120])
        matched = await self._confirm_named_song(text, tightened)
        if not matched and not tightened():
            matched = await self.enricher.search_lyrics(text)
        if not matched and self.audd_token and not tightened():
            matched = await self.recognize_audd_lyrics(text)
        if matched:
            matched = dict(matched)
            matched.setdefault("match_kind", "composition_unknown_version")
        return matched

    async def _read_json(self, response: aiohttp.ClientResponse):
        try:
            await response.content.readexactly(256 * 1024)
        except asyncio.IncompleteReadError as end:
            return json.loads(end.partial)
        raise ValueError("Recognition response exceeded 256 KiB")

    async def post_audio(self, url: str, fields: dict, field: str, wav: bytes):
        form = aiohttp.FormData(fields)
        form.add_field(field, wav, filename="sample.wav", content_type="audio/wav")
        async with self.session.post(url, data=form, allow_redirects=False) as response:
            if response.status != 200:
                raise ValueError(f"Unexpected HTTP status {response.status}")
            return await self._read_json(response)
