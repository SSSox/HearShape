"""Windows Media Session (SMTC) + Win32 desktop player watcher for instant track recognition & change signals."""

from dataclasses import dataclass
import json
import re
import subprocess
import sys
import threading

from logging_setup import get_logger, private

log = get_logger("media_session")

DEDICATED_PLAYERS = (
    "spotify",
    "applemusic",
    "apple music",
    "yandexmusic",
    "yandex.music",
    "aimp",
    "foobar2000",
    "musicbee",
    "vlc",
    "tidal",
    "deezer",
    "soundcloud",
    "vk",
    "zune",
    "winamp",
    "itunes",
    "mediamonkey",
    "clementine",
    "strawberry",
    "potplayer",
    "mpv",
    "ytmdesktop",
    "youtube music",
    "qobuz",
    "plexamp",
)

BROWSER_APPS = (
    "chrome",
    "msedge",
    "edge",
    "firefox",
    "opera",
    "brave",
    "vivaldi",
    "yandex",
    "arc",
    "waterfox",
    "chromium",
)

# Patterns that strongly indicate a video/mix/stream rather than a single clean track title.
NON_TRACK_PATTERNS = re.compile(
    r"(?i)(?:"
    r"\b\d+\s*(?:hour|hours|hr|hrs|час|часа|часов)\b|"
    r"\b(?:full\s+album|playlist|megamix|non[- ]?stop|compilation|podcast|livestream|live\s+stream|"
    r"gameplay|walkthrough|playthrough|episode\s*\d+|ep\.\s*\d+|reaction|trailer|tutorial|review|"
    r"interview|audiobook|asmr|ambient\s+sounds|white\s+noise|rain\s+sounds|study\s+beats|"
    r"lofi\s+hip\s+hop\s+radio|beats\s+to\s+relax|twitch|discord|zoom\s+meeting|google\s+meet)\b|"
    r"(?:плейлист|сборник|подкаст|прямой\s+эфир|прохождение|альбом\s+целиком|лучшие\s+песни|"
    r"топ\s+\d+|подборка|микс\s+\d{4})"
    r")"
)

NOISE_BRACKETS = re.compile(
    r"(?i)\s*[\(\[]"
    r"(?:official\s*(?:music\s*)?(?:video|audio|lyric\s*video|visualizer|mv|hd|4k|clip)|"
    r"music\s*video|lyric\s*video|lyrics?|audio|visualizer|hd|4k|hq|explicit|clean|"
    r"remastered(?:\s*\d{4})?|m/?v|премьера\s*(?:клипа|трека)?|официальный\s*клип)"
    r"[^\)\]]*[\)\]]"
)

TRAILING_SITE_NOISE = re.compile(
    r"(?i)\s*(?:-|\||—|–)\s*(?:youtube(?:\s+music)?|soundcloud|spotify|yandex\s+music|vk\s+music|tiktok|vimeo)\s*$"
)

CHANNEL_SUFFIX = re.compile(r"(?i)\s*(?:-\s*topic|vevo|official\s*(?:channel|music)?)\s*$")


@dataclass(frozen=True)
class MediaInfo:
    title: str
    artist: str
    album: str
    app_id: str
    app_label: str
    status: str            # "Playing", "Paused", "Stopped", "Unknown"
    position: float | None
    duration: float | None
    is_dedicated_player: bool
    is_clean_track: bool
    needs_verification: bool
    raw_title: str
    raw_artist: str

    @property
    def identity(self) -> tuple[str, str, str]:
        return (self.app_id.casefold(), self.raw_artist.casefold(), self.raw_title.casefold())


def _friendly_app_label(app_id: str) -> str:
    low = (app_id or "").lower()
    mapping = [
        ("spotify", "Spotify"),
        ("applemusic", "Apple Music"),
        ("yandexmusic", "Yandex Music"),
        ("aimp", "AIMP"),
        ("foobar2000", "foobar2000"),
        ("musicbee", "MusicBee"),
        ("vlc", "VLC"),
        ("tidal", "TIDAL"),
        ("deezer", "Deezer"),
        ("msedge", "Edge"),
        ("chrome", "Chrome"),
        ("firefox", "Firefox"),
        ("opera", "Opera"),
        ("brave", "Brave"),
        ("vivaldi", "Vivaldi"),
        ("yandex", "Yandex Browser"),
        ("zune", "Media Player"),
    ]
    for needle, label in mapping:
        if needle in low:
            return label
    base = app_id.rsplit("\\", 1)[-1].rsplit("!", 1)[-1]
    base = re.sub(r"\.exe$", "", base, flags=re.IGNORECASE)
    return base[:40] or "Windows Media"


def clean_media_metadata(
    raw_title: str,
    raw_artist: str,
    app_id: str,
    *,
    album: str = "",
    status: str = "Playing",
    position: float | None = None,
    duration: float | None = None,
) -> MediaInfo | None:
    """Parse and validate raw SMTC / player metadata into a structured MediaInfo."""
    raw_title = (raw_title or "").strip()
    raw_artist = (raw_artist or "").strip()
    app_id = (app_id or "").strip()
    if not raw_title:
        return None

    low_app = app_id.lower()
    is_dedicated = any(p in low_app for p in DEDICATED_PLAYERS)
    is_browser = any(b in low_app for b in BROWSER_APPS) and not is_dedicated
    app_label = _friendly_app_label(app_id)

    title = TRAILING_SITE_NOISE.sub("", raw_title).strip()
    artist = CHANNEL_SUFFIX.sub("", raw_artist).strip()

    # Reject obvious mixes, streams, episodes, or meetings.
    if NON_TRACK_PATTERNS.search(title):
        return MediaInfo(
            title=title[:300],
            artist=artist[:300],
            album=album[:300],
            app_id=app_id,
            app_label=app_label,
            status=status,
            position=position,
            duration=duration,
            is_dedicated_player=is_dedicated,
            is_clean_track=False,
            needs_verification=False,
            raw_title=raw_title,
            raw_artist=raw_artist,
        )

    title = NOISE_BRACKETS.sub("", title).strip()
    # Remove trailing " | Official ..." or " // ..."
    title = re.sub(r"\s*(?:\||//)\s*(?:official|lyrics|audio|hd|4k|music\s*video).*$", "", title, flags=re.IGNORECASE).strip()

    # For browsers (YouTube, SoundCloud, VK, etc.), "Artist - Song" is often embedded in the title.
    parsed_pair = False
    for sep in (" - ", " – ", " — "):
        if sep in title:
            left, right = title.split(sep, 1)
            left, right = left.strip(), right.strip()
            if left and right and len(left) <= 80 and len(right) <= 140:
                # Prefer embedded artist if raw_artist is missing, looks like a channel, or is a browser label.
                if (
                    not artist
                    or is_browser
                    or artist.casefold() in left.casefold()
                    or left.casefold() in artist.casefold()
                ):
                    artist = left
                    title = right
                    parsed_pair = True
                break

    # Clean stray leading/trailing punctuation.
    title = title.strip(" -–—|\"'")
    artist = artist.strip(" -–—|\"'")

    # Reject suspiciously long durations (> 15 min) from browsers (usually mixes/streams/podcasts).
    long_browser_video = is_browser and duration is not None and duration > 900

    if is_dedicated:
        is_clean = bool(title) and len(title) <= 180
        needs_verify = not bool(artist)
    elif is_browser:
        # Browser tracks need both artist and title (either from YouTube Music metadata or "Artist - Title").
        is_clean = bool(title and artist) and not long_browser_video and len(title) <= 140
        # Verify browser tracks against iTunes/Deezer unless already structured like YouTube Music (had raw_artist + album).
        needs_verify = is_clean and not (bool(raw_artist) and bool(album)) and not parsed_pair
    else:
        is_clean = bool(title and artist) and len(title) <= 160
        needs_verify = is_clean

    return MediaInfo(
        title=title[:300],
        artist=artist[:300] or "Unknown artist",
        album=album[:300],
        app_id=app_id,
        app_label=app_label,
        status=status,
        position=position,
        duration=duration,
        is_dedicated_player=is_dedicated,
        is_clean_track=is_clean,
        needs_verification=needs_verify,
        raw_title=raw_title,
        raw_artist=raw_artist,
    )


_PS_SMTC_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
try {
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
        $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
    })[0]
    function Await($WinRtTask, $ResultType) {
        $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
        $netTask = $asTask.Invoke($null, @($WinRtTask))
        $netTask.Wait(3000) | Out-Null
        return $netTask.Result
    }
    [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager,Windows.Media.Control,ContentType=WindowsRuntime] | Out-Null
    [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties,Windows.Media.Control,ContentType=WindowsRuntime] | Out-Null
    $mgr = Await ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager]::RequestAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager])
    if ($null -eq $mgr) {
        [Console]::Out.WriteLine('{"error":"no_manager"}')
        [Console]::Out.Flush()
        exit 2
    }
    [Console]::Out.WriteLine('{"ready":true}')
    [Console]::Out.Flush()
    $lastErr = ''
    while ($true) {
        try {
            $sessions = $mgr.GetSessions()
            $chosen = $null
            foreach ($s in $sessions) {
                $pb = $s.GetPlaybackInfo()
                if ($pb -and ($pb.PlaybackStatus.ToString() -eq 'Playing' -or [int]$pb.PlaybackStatus -eq 4)) {
                    $chosen = $s
                    break
                }
            }
            if ($null -eq $chosen) {
                $chosen = $mgr.GetCurrentSession()
            }
            if ($null -ne $chosen) {
                $pb = $chosen.GetPlaybackInfo()
                $st = if ($pb) {
                    if ([int]$pb.PlaybackStatus -eq 4) { 'Playing' } else { [string]$pb.PlaybackStatus }
                } else { 'Unknown' }
                $props = Await ($chosen.TryGetMediaPropertiesAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties])
                $tl = $chosen.GetTimelineProperties()
                $obj = @{
                    active = $true
                    app = [string]$chosen.SourceAppUserModelId
                    status = $st
                    title = if ($props) { [string]$props.Title } else { '' }
                    artist = if ($props) { [string]$props.Artist } else { '' }
                    album = if ($props) { [string]$props.AlbumTitle } else { '' }
                    position = if ($tl) { [math]::Round($tl.Position.TotalSeconds, 1) } else { $null }
                    duration = if ($tl -and $tl.EndTime.TotalSeconds -gt 0) { [math]::Round($tl.EndTime.TotalSeconds, 1) } else { $null }
                }
                [Console]::Out.WriteLine(($obj | ConvertTo-Json -Compress))
                $lastErr = ''
            } else {
                [Console]::Out.WriteLine('{"active":false}')
            }
            [Console]::Out.Flush()
        } catch {
            $msg = ($_.Exception.Message -replace '["\r\n]', ' ')
            if ($msg -ne $lastErr) {
                $lastErr = $msg
                [Console]::Out.WriteLine(('{"active":false,"loop_error":"' + $msg + '"}'))
            } else {
                [Console]::Out.WriteLine('{"active":false}')
            }
            [Console]::Out.Flush()
        }
        Start-Sleep -Milliseconds 700
    }
} catch {
    [Console]::Out.WriteLine(('{"error":"' + ($_.Exception.Message -replace '["\r\n]', ' ') + '"}'))
    [Console]::Out.Flush()
    exit 1
}
"""


def _scan_win32_player_titles() -> MediaInfo | None:
    """Lightweight Win32 window-title fallback for known desktop players (zero subprocesses)."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        titles: list[tuple[str, str]] = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def enum_proc(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 3 or length > 300:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            cls = ctypes.create_unicode_buffer(128)
            user32.GetClassNameW(hwnd, cls, 128)
            titles.append((cls.value, buf.value))
            return True

        user32.EnumWindows(enum_proc, 0)
    except Exception:
        return None

    for cls, text in titles:
        for suffix, app_id in (
            (" - VLC media player", "vlc.exe"),
            (" - AIMP", "aimp.exe"),
            (" - foobar2000", "foobar2000.exe"),
            (" - MusicBee", "musicbee.exe"),
            (" - Winamp", "winamp.exe"),
            (" - Яндекс Музыка", "yandexmusic.exe"),
            (" — Яндекс Музыка", "yandexmusic.exe"),
        ):
            if text.endswith(suffix):
                core = text[:-len(suffix)].strip()
                if core and core.lower() not in ("vlc media player", "aimp", "foobar2000", "яндекс музыка"):
                    return clean_media_metadata(core, "", app_id, status="Playing")

    # Fallback: check visible browser windows playing a music site (YouTube / YouTube Music / SoundCloud / VK / Spotify Web)
    browser_site_patterns = (
        (re.compile(r"^(?:\(\d+\)\s*)?(.+?)\s*[-–—]\s*YouTube(?:\s+Music)?\s*[-–—]\s*(?:Google Chrome|Microsoft Edge|Mozilla Firefox|Opera|Brave|Vivaldi|Yandex).*$", re.I), "chrome.exe"),
        (re.compile(r"^(?:\(\d+\)\s*)?(.+?)\s*[•·|—–-]\s*(?:SoundCloud|Spotify|VK Музыка|Яндекс Музыка)\s*[-–—]\s*(?:Google Chrome|Microsoft Edge|Mozilla Firefox|Opera|Brave|Vivaldi|Yandex).*$", re.I), "chrome.exe"),
    )
    for _cls, text in titles:
        for pattern, app_id in browser_site_patterns:
            match = pattern.match(text)
            if match:
                info = clean_media_metadata(match.group(1), "", app_id, status="Playing")
                if info and info.is_clean_track:
                    return info
    return None


class WindowsMediaWatcher:
    """Monitors active Windows media playback via SMTC (with graceful Win32 fallback)."""

    def __init__(self, stop: threading.Event, enabled: bool = True, on_track_change=None):
        self._stop = stop
        self._enabled = enabled and sys.platform == "win32"
        self._on_track_change = on_track_change
        self._lock = threading.Lock()
        self._current: MediaInfo | None = None
        self._last_identity: tuple[str, str, str] | None = None
        self._last_logged_raw: tuple[str, str, str, str] | None = None
        self._last_position: float | None = None
        self._low_pos_streak: int = 0
        self._change_pending = False
        self._backend = "disabled" if not self._enabled else "starting"
        self._state = "disabled" if not self._enabled else "starting"
        self._detail = ""
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if not self._enabled:
            return
        self._thread = threading.Thread(target=self._run, name="hearshape-smtc", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        proc = self._proc
        if proc is not None:
            try:
                proc.terminate()
            except OSError:
                pass
        if self._thread is not None:
            self._thread.join(timeout=1.5)

    def current_media(self) -> MediaInfo | None:
        with self._lock:
            return self._current

    def consume_track_change(self) -> bool:
        with self._lock:
            changed = self._change_pending
            self._change_pending = False
            return changed

    def health(self) -> dict:
        with self._lock:
            return {
                "state": self._state,
                "backend": self._backend,
                "detail": self._detail,
            }

    def _update(self, info: MediaInfo | None) -> None:
        changed = False
        with self._lock:
            self._current = info
            if info is not None:
                raw_sig = (info.app_label, info.status, info.raw_artist, info.raw_title)
                if raw_sig != self._last_logged_raw:
                    self._last_logged_raw = raw_sig
                    log.debug(
                        "SMTC session: app=%s status=%s clean=%s verify=%s raw='%s - %s'",
                        info.app_label, info.status, info.is_clean_track,
                        info.needs_verification, private(info.raw_artist), private(info.raw_title),
                    )
            if info is None or info.status != "Playing":
                self._state = "idle"
                self._detail = info.app_label if info else ""
                return
            self._state = "active"
            self._detail = info.app_label
            ident = info.identity
            if self._last_identity is not None and ident != self._last_identity:
                changed = True
                self._low_pos_streak = 0
                log.debug(
                    "SMTC track changed (%s): %s - %s",
                    info.app_label, private(info.artist), private(info.title),
                )
            elif (
                self._last_position is not None
                and info.position is not None
                and self._last_position > 15.0
                and info.position < 4.0
            ):
                # Dedicated players report clean seek restarts immediately; browsers sometimes momentarily report 0.0 on buffer jitter.
                if info.is_dedicated_player:
                    changed = True
                    self._low_pos_streak = 0
                    log.debug("SMTC timeline restarted on %s", info.app_label)
                else:
                    self._low_pos_streak += 1
                    if self._low_pos_streak >= 2:
                        changed = True
                        self._low_pos_streak = 0
                        log.debug("SMTC browser timeline restarted on %s", info.app_label)
            else:
                self._low_pos_streak = 0
            self._last_identity = ident
            if info.position is not None and (info.position >= 4.0 or self._low_pos_streak == 0):
                self._last_position = info.position
            if changed:
                self._change_pending = True

        if changed and self._on_track_change is not None:
            try:
                self._on_track_change(info)
            except Exception:
                pass

    def _run(self) -> None:
        # Try resident PowerShell WinRT SMTC first; fall back cleanly to Win32 title scan if blocked.
        delay = 2.0
        while self._run_powershell_smtc():
            # It worked and then ended: start it again, backing off while it keeps dying.
            if self._stop.wait(delay):
                return
            delay = min(delay * 2, 60.0)
        if self._stop.is_set():
            return
        log.debug("Windows SMTC unavailable; falling back to Win32 player watcher")
        with self._lock:
            self._backend = "win32"
            self._state = "idle"
        while not self._stop.is_set():
            info = _scan_win32_player_titles()
            self._update(info)
            self._stop.wait(1.0)

    def _run_powershell_smtc(self) -> bool:
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.Popen(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-ExecutionPolicy", "Bypass",
                    "-Command", _PS_SMTC_SCRIPT,
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=creation_flags,
            )
        except OSError as err:
            log.debug("Could not launch SMTC helper: %s", err)
            return False

        self._proc = proc
        ready = False
        try:
            assert proc.stdout is not None
            for raw_line in proc.stdout:
                if self._stop.is_set():
                    break
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if msg.get("error"):
                    log.debug("SMTC helper reported error: %s", msg["error"])
                    return False
                if msg.get("ready"):
                    ready = True
                    with self._lock:
                        self._backend = "smtc"
                        self._state = "idle"
                    log.info("Windows Media Session (SMTC) watcher ready")
                    continue
                if msg.get("loop_error"):
                    log.debug("SMTC poll error: %s", msg["loop_error"])
                if not msg.get("active"):
                    # When SMTC has no active session, check Win32 desktop player / browser music tab titles.
                    self._update(_scan_win32_player_titles())
                    continue
                info = clean_media_metadata(
                    msg.get("title", ""),
                    msg.get("artist", ""),
                    msg.get("app", ""),
                    album=msg.get("album", ""),
                    status=msg.get("status", "Unknown"),
                    position=msg.get("position"),
                    duration=msg.get("duration"),
                )
                self._update(info)
        except Exception as err:
            log.debug("SMTC watcher loop ended: %s", err)
        finally:
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            self._proc = None
        return ready
