"""Structured session-separated debug logging (per-session file + master rotating file + ring buffer)."""

from collections import deque
from datetime import datetime
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import re
import threading
import time
import uuid

LOG_FORMAT = "%(asctime)s.%(msecs)03d [%(levelname)-5s] [%(session_id)s] %(name)s: %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
CONSOLE_FORMAT = "  %(asctime)s [%(levelname)s] %(name)s: %(message)s"
CONSOLE_DATE = "%H:%M:%S"
MAX_SESSION_FILES = 25


_SENSITIVE_URL_RE = re.compile(r"https?://(?!(?:127\.0\.0\.1|localhost)(?::\d+)?\b)\S+", re.IGNORECASE)
_SENSITIVE_KV_RE = re.compile(r"\b(domain|url|title)=([^\s\r\n]+)", re.IGNORECASE)


def _scrub_sensitive_text(text: str) -> str:
    text = _SENSITIVE_URL_RE.sub("<redacted-url>", text)
    text = _SENSITIVE_KV_RE.sub(r"\1=<redacted>", text)
    return text


def private(value) -> str:
    """Hide a track or window name from the log while privacy mode is on."""
    return "<redacted>" if _PRIVACY_MODE else str(value)


class _SessionFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.session_id = _SESSION_ID or "init"
        if _PRIVACY_MODE:
            try:
                formatted = record.getMessage()
                scrubbed = _scrub_sensitive_text(formatted)
                if scrubbed != formatted:
                    record.msg = scrubbed
                    record.args = ()
            except Exception:
                pass
        return True


class RingBufferHandler(logging.Handler):
    """Stores recent formatted log lines in memory for live diagnostics."""

    def __init__(self, capacity: int = 400):
        super().__init__(level=logging.DEBUG)
        self._lock = threading.Lock()
        self._records: deque[dict] = deque(maxlen=capacity)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            entry = {
                "ts": self.formatter.formatTime(record, "%H:%M:%S") if self.formatter else "",
                "level": record.levelname,
                "session": getattr(record, "session_id", _SESSION_ID),
                "logger": record.name,
                "message": record.getMessage(),
            }
            with self._lock:
                self._records.append(entry)
        except Exception:
            pass

    def recent(self, limit: int = 120, level: str | None = None) -> list[dict]:
        with self._lock:
            items = list(self._records)
        if level:
            # getattr alone would also return non-level attributes such as logging.BASIC_FORMAT.
            min_lvl = logging.getLevelNamesMapping().get(level.upper(), logging.DEBUG)
            items = [item for item in items if getattr(logging, item["level"], 0) >= min_lvl]
        items = items[-limit:]
        if _PRIVACY_MODE:
            items = [{**item, "message": _scrub_sensitive_text(str(item.get("message", "")))} for item in items]
        return items

    def clear(self) -> None:
        with self._lock:
            self._records.clear()


_RING_HANDLER = RingBufferHandler(capacity=400)
_SESSION_FILTER = _SessionFilter()
_CONFIGURED = False
_LOG_FILE_PATH: Path | None = None
_SESSION_LOG_PATH: Path | None = None
_SESSION_ID: str = ""
_SESSION_STARTED_AT: float = 0.0
_LOG_DIR: Path | None = None
_PRIVACY_MODE: bool = False


def set_log_privacy_mode(enabled: bool) -> bool:
    """When enabled, scrub external URLs, domains, and tab titles from file and UI debug logs."""
    global _PRIVACY_MODE
    _PRIVACY_MODE = bool(enabled)
    return _PRIVACY_MODE


def _prune_old_sessions(sessions_dir: Path) -> None:
    try:
        files = sorted(sessions_dir.glob("hearshape_*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
        for stale in files[MAX_SESSION_FILES:]:
            try:
                stale.unlink()
            except OSError:
                pass
    except OSError:
        pass


def setup_logging(
    log_dir: Path | None = None,
    *,
    debug: bool | None = None,
    enable_file: bool = True,
) -> logging.Logger:
    """Configure 'hearshape' logger with per-session file, combined rotating log, ring buffer, and console."""
    global _CONFIGURED, _LOG_FILE_PATH, _SESSION_LOG_PATH, _SESSION_ID, _SESSION_STARTED_AT, _LOG_DIR

    if debug is None:
        debug = (
            os.getenv("HEARSHAPE_DEBUG") == "1"
            or os.getenv("HEARSHAPE_TIMING") == "1"
            or os.getenv("HEARSHAPE_LOG_LEVEL", "").strip().upper() == "DEBUG"
        )

    level_name = os.getenv("HEARSHAPE_LOG_LEVEL", "").strip().upper()
    console_level = getattr(logging, level_name, logging.DEBUG if debug else logging.INFO)

    logger = logging.getLogger("hearshape")
    logger.setLevel(logging.DEBUG)
    logger.propagate = False

    if _CONFIGURED:
        for handler in logger.handlers:
            if isinstance(handler, logging.StreamHandler) and not isinstance(handler, logging.FileHandler):
                handler.setLevel(console_level)
        return logger

    now_dt = datetime.now()
    _SESSION_ID = f"{now_dt.strftime('%H%M%S')}-{uuid.uuid4().hex[:4]}"
    _SESSION_STARTED_AT = time.monotonic()

    if _SESSION_FILTER not in logger.filters:
        logger.addFilter(_SESSION_FILTER)

    file_formatter = logging.Formatter(LOG_FORMAT, datefmt=DATE_FORMAT)

    # In-memory ring buffer always records DEBUG for the active session
    _RING_HANDLER.clear()
    _RING_HANDLER.setFormatter(file_formatter)
    _RING_HANDLER.addFilter(_SESSION_FILTER)
    logger.addHandler(_RING_HANDLER)

    # Console handler
    console = logging.StreamHandler()
    console.setLevel(console_level)
    console.setFormatter(logging.Formatter(CONSOLE_FORMAT, datefmt=CONSOLE_DATE))
    console.addFilter(_SESSION_FILTER)
    logger.addHandler(console)

    # File handlers: combined rotating hearshape.log + dedicated per-session file in logs/sessions/
    if enable_file and os.getenv("HEARSHAPE_NO_FILE_LOG") != "1":
        target_dir = log_dir or Path(os.getenv("HEARSHAPE_LOG_DIR") or Path(__file__).with_name("logs"))
        _LOG_DIR = target_dir
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
            log_file = target_dir / "hearshape.log"
            master_handler = RotatingFileHandler(
                log_file,
                maxBytes=3 * 1024 * 1024,
                backupCount=3,
                encoding="utf-8",
            )
            master_handler.setLevel(logging.DEBUG)
            master_handler.setFormatter(file_formatter)
            master_handler.addFilter(_SESSION_FILTER)
            logger.addHandler(master_handler)
            _LOG_FILE_PATH = log_file

            sessions_dir = target_dir / "sessions"
            sessions_dir.mkdir(parents=True, exist_ok=True)
            stamp = now_dt.strftime("%Y-%m-%d_%H-%M-%S")
            session_file = sessions_dir / f"hearshape_{stamp}_{_SESSION_ID}.log"
            session_handler = logging.FileHandler(session_file, encoding="utf-8")
            session_handler.setLevel(logging.DEBUG)
            session_handler.setFormatter(file_formatter)
            session_handler.addFilter(_SESSION_FILTER)
            logger.addHandler(session_handler)
            _SESSION_LOG_PATH = session_file
            _prune_old_sessions(sessions_dir)
        except OSError:
            pass

    _CONFIGURED = True
    banner = "=" * 76
    logger.info(banner)
    logger.info(
        "=== SESSION START | id=%s | pid=%d | time=%s ===",
        _SESSION_ID, os.getpid(), now_dt.strftime("%Y-%m-%d %H:%M:%S"),
    )
    logger.info(banner)
    logger.debug(
        "Logging initialized (console=%s, session_file=%s, master_file=%s)",
        logging.getLevelName(console_level),
        str(_SESSION_LOG_PATH) if _SESSION_LOG_PATH else "disabled",
        str(_LOG_FILE_PATH) if _LOG_FILE_PATH else "disabled",
    )
    return logger


def close_session_log() -> None:
    """Write a clean session-end delimiter when HearShape shuts down."""
    if not _CONFIGURED:
        return
    logger = logging.getLogger("hearshape")
    duration = max(0.0, time.monotonic() - _SESSION_STARTED_AT) if _SESSION_STARTED_AT else 0.0
    logger.info(
        "=== SESSION END   | id=%s | duration=%.1fs ===",
        _SESSION_ID, duration,
    )
    for handler in logger.handlers:
        try:
            handler.flush()
        except Exception:
            pass


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"hearshape.{name}")


def _scrub_log_file(path: Path) -> None:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return
    clean = "\n".join(_scrub_sensitive_text(line) for line in text.split("\n"))
    if clean == text:
        return
    try:
        # In place, not os.replace: Windows refuses to replace a file the log handler holds open.
        with path.open("r+", encoding="utf-8", newline="") as fh:
            fh.write(clean)
            fh.truncate()
    except OSError:
        pass


def scrub_recent_logs(*, wait: bool = False) -> None:
    """Privacy mode is on: forget earlier diagnostic lines and strip addresses from log files.

    The files are rewritten on a background thread unless wait is set: many old logs take seconds.
    """
    _RING_HANDLER.clear()
    if wait:
        _scrub_log_files()
    else:
        threading.Thread(target=_scrub_log_files, name="hearshape-log-scrub", daemon=True).start()


def _scrub_log_files() -> None:
    logger = logging.getLogger("hearshape")
    file_handlers = [h for h in logger.handlers if isinstance(h, logging.FileHandler)]
    for handler in file_handlers:
        handler.acquire()
    try:
        for handler in file_handlers:
            try:
                handler.flush()
            except Exception:
                pass
        if _LOG_DIR is not None:
            paths = list(_LOG_DIR.glob("hearshape.log*")) + list((_LOG_DIR / "sessions").glob("hearshape_*.log"))
            for path in paths:
                _scrub_log_file(path)
    finally:
        for handler in file_handlers:
            handler.release()


def get_recent_logs(limit: int = 120, level: str | None = None) -> list[dict]:
    return _RING_HANDLER.recent(limit=limit, level=level)


def get_session_id() -> str:
    return _SESSION_ID


def get_log_file_path() -> str:
    return str(_SESSION_LOG_PATH or _LOG_FILE_PATH or "")


def get_master_log_path() -> str:
    return str(_LOG_FILE_PATH or "")


def list_recent_session_logs(limit: int = 10) -> list[str]:
    if _LOG_DIR is None:
        return []
    sessions_dir = _LOG_DIR / "sessions"
    if not sessions_dir.exists():
        return []
    try:
        files = sorted(sessions_dir.glob("hearshape_*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
        return [str(p) for p in files[:limit]]
    except OSError:
        return []
