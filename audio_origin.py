"""Inspect active Windows audio applications/browsers, browser URLs, and independent audio sources."""

from dataclasses import dataclass
import json
import os
import re
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qsl, urlencode, urlparse

from logging_setup import get_logger

log = get_logger("audio_origin")

IGNORED_PROCESSES = frozenset({
    "python",
    "pythonw",
    "py",
    "pyw",
    "audiodg",
    "svchost",
    "idle",
    "system",
    "dwm",
    "csrss",
    "conhost",
    "powershell",
    "pwsh",
    "windowsterminal",
    "cmd",
    "hearshape",
    "ffmpeg",
    "fpcalc",
})

BROWSER_PROCESSES = {
    "chrome": "Google Chrome",
    "msedge": "Microsoft Edge",
    "firefox": "Mozilla Firefox",
    "opera": "Opera",
    "opera_gx": "Opera GX",
    "brave": "Brave",
    "vivaldi": "Vivaldi",
    "browser": "Yandex Browser",
    "yandex": "Yandex Browser",
    "arc": "Arc",
    "waterfox": "Waterfox",
    "chromium": "Chromium",
    "zen": "Zen Browser",
    "librewolf": "LibreWolf",
    "floorp": "Floorp",
}

MEDIA_APPS = {
    "spotify": "Spotify",
    "applemusic": "Apple Music",
    "yandexmusic": "Yandex Music",
    "aimp": "AIMP",
    "foobar2000": "foobar2000",
    "musicbee": "MusicBee",
    "vlc": "VLC Media Player",
    "mpv": "mpv",
    "potplayermini64": "PotPlayer",
    "potplayermini": "PotPlayer",
    "winamp": "Winamp",
    "itunes": "iTunes",
    "tidal": "TIDAL",
    "deezer": "Deezer",
    "microsoft.media.player": "Windows Media Player",
    "wmplayer": "Windows Media Player",
    "soundcloud": "SoundCloud",
    "qobuz": "Qobuz",
    "cider": "Cider",
    "audacious": "Audacious",
}

COMM_APPS = {
    "discord": ("Discord", "Голосовой канал"),
    "discordptb": ("Discord PTB", "Голосовой канал"),
    "discordcanary": ("Discord Canary", "Голосовой канал"),
    "vesktop": ("Vesktop", "Голосовой канал"),
    "telegram": ("Telegram", "Голосовой / медиапоток"),
    "teams": ("Microsoft Teams", "Звонок / конференция"),
    "ms-teams": ("Microsoft Teams", "Звонок / конференция"),
    "zoom": ("Zoom", "Конференция"),
    "skype": ("Skype", "Звонок"),
    "slack": ("Slack", "Аудиовызов"),
    "whatsapp": ("WhatsApp", "Звонок / голосовое"),
    "viber": ("Viber", "Звонок"),
    "ts3client_win64": ("TeamSpeak", "Голосовой канал"),
    "mumble": ("Mumble", "Голосовой канал"),
}

SYSTEM_APPS = {
    "explorer": ("Windows", "Системные звуки"),
    "shellexperiencehost": ("Windows", "Уведомление"),
    "startmenuexperiencehost": ("Windows", "Системный звук"),
    "systemsettings": ("Windows", "Системный звук"),
    "runtimebroker": ("Windows", "Системный звук"),
}

OTHER_KNOWN_APPS = {
    "obs64": ("OBS Studio", "Запись / стрим"),
    "obs32": ("OBS Studio", "Запись / стрим"),
    "steamwebhelper": ("Steam", "Клиент Steam"),
    "steam": ("Steam", "Клиент Steam"),
    "fl64": ("FL Studio", "Аудиоредактор (DAW)"),
    "ableton live": ("Ableton Live", "Аудиоредактор (DAW)"),
    "reaper": ("REAPER", "Аудиоредактор (DAW)"),
    "audacity": ("Audacity", "Аудиоредактор"),
}

TITLE_DOMAIN_HINTS = (
    (re.compile(r"(?i)\byoutube\s+music\b"), "music.youtube.com"),
    (re.compile(r"(?i)\byoutube\b"), "youtube.com"),
    (re.compile(r"(?i)(?:яндекс\s*музык|yandex\s*music)"), "music.yandex.ru"),
    (re.compile(r"(?i)(?:vk\s*музык|вконтакте|\bvk\s*видео|\bvk\b)"), "vk.com"),
    (re.compile(r"(?i)\bsoundcloud\b"), "soundcloud.com"),
    (re.compile(r"(?i)\bspotify\b"), "open.spotify.com"),
    (re.compile(r"(?i)\bapple\s+music\b"), "music.apple.com"),
    (re.compile(r"(?i)\bdeezer\b"), "deezer.com"),
    (re.compile(r"(?i)\btwitch\b"), "twitch.tv"),
    (re.compile(r"(?i)\btiktok\b"), "tiktok.com"),
    (re.compile(r"(?i)\brutube\b"), "rutube.ru"),
    (re.compile(r"(?i)\bbilibili\b"), "bilibili.com"),
    (re.compile(r"(?i)\binstagram\b"), "instagram.com"),
    (re.compile(r"(?i)\btelegram\b"), "web.telegram.org"),
    (re.compile(r"(?i)\bdiscord\b"), "discord.com"),
    (re.compile(r"(?i)\bnetflix\b"), "netflix.com"),
    (re.compile(r"(?i)\bkinopoisk|кинопоиск\b"), "hd.kinopoisk.ru"),
    (re.compile(r"(?i)\bbandcamp\b"), "bandcamp.com"),
    (re.compile(r"(?i)\bmixcloud\b"), "mixcloud.com"),
)

MEDIA_DOMAINS = frozenset({
    "youtube.com",
    "music.youtube.com",
    "music.yandex.ru",
    "vk.com",
    "soundcloud.com",
    "open.spotify.com",
    "music.apple.com",
    "deezer.com",
    "twitch.tv",
    "tiktok.com",
    "rutube.ru",
    "bilibili.com",
    "bandcamp.com",
    "mixcloud.com",
    "netflix.com",
    "hd.kinopoisk.ru",
    "vimeo.com",
    "kick.com",
    "instagram.com",
})

_HEARSHAPE_TITLE_RE = re.compile(r"(?i)\bhearshape\b")


def is_hearshape_title(window_title: str) -> bool:
    return bool(_HEARSHAPE_TITLE_RE.search(window_title or ""))


def is_media_browser_origin(origin: "AudioOrigin | None") -> bool:
    """True when a browser origin clearly represents an audio/media tab (not GitHub, HearShape, etc.)."""
    if origin is None or not origin.is_browser:
        return False
    if origin.via_companion:
        return True
    if origin.domain and origin.domain.lower() in MEDIA_DOMAINS:
        return True
    if origin.window_title and not is_hearshape_title(origin.window_title) and infer_domain_from_title(origin.window_title):
        return True
    return False


@dataclass(frozen=True)
class AudioOrigin:
    app: str
    process: str
    is_browser: bool
    domain: str = ""
    url: str = ""
    window_title: str = ""
    device: str = ""
    role: str = "app"       # "browser" | "media" | "comm" | "system" | "app"
    role_hint: str = ""     # e.g. "Голосовой канал", "Системные звуки"
    peak: float = 0.0
    pid: int = 0
    via_companion: bool = False

    def to_dict(self, *, privacy_mode: bool = False) -> dict:
        return {
            "app": self.app,
            "process": self.process,
            "is_browser": self.is_browser,
            "domain": "" if privacy_mode else self.domain,
            "url": "" if privacy_mode else self.url,
            "window_title": "" if privacy_mode else self.window_title,
            "device": self.device,
            "role": self.role,
            "role_hint": self.role_hint,
            "peak": round(float(self.peak), 4),
            "via_companion": self.via_companion,
        }


def is_ignored_process(process_name: str, pid: int = 0, ignore_pids: set[int] | None = None) -> bool:
    if pid and ignore_pids and pid in ignore_pids:
        return True
    proc = re.sub(r"\.exe$", "", (process_name or "").strip().lower())
    if not proc:
        return True
    if proc in IGNORED_PROCESSES:
        return True
    if proc.startswith(("python3", "python2")):
        return True
    return False


# Parameter names that may carry a login, a session or a one-time code. Matched anywhere in the name,
# so id_token, sessionid and access-token go too; the same list is in browser_extension/background.js.
SENSITIVE_QUERY_NAME = re.compile(
    r"token|auth|key|secret|pass|session|sid|sig|code|cookie|jwt|credential|otp|nonce|state|ticket",
    re.IGNORECASE,
)


def _safe_query(query: str) -> str:
    pairs = parse_qsl(query, keep_blank_values=True)
    return urlencode([(name, value) for name, value in pairs if not SENSITIVE_QUERY_NAME.search(name)])


def sanitize_browser_url(raw_url: str) -> tuple[str, str]:
    """Return (domain, clean_url) from a browser address bar string, without credentials or secret parameters."""
    text = (raw_url or "").strip()
    if not text or " " in text:
        return "", ""
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", text):
        # Chromium & Firefox address bars often omit https:// for normal sites.
        if "." in text.split("/", 1)[0] and not text.startswith(("about:", "chrome:", "edge:", "file:", "moz-extension:")):
            text = "https://" + text
        else:
            return "", ""
    try:
        parsed = urlparse(text)
    except ValueError:
        return "", ""
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return "", ""
    host = parsed.hostname.lower()
    if host in ("127.0.0.1", "localhost"):
        return "", ""
    if host.startswith("www."):
        host = host[4:]
    # Strip any embedded userinfo for privacy/safety
    try:
        port = parsed.port
    except ValueError:
        port = None
    netloc = parsed.hostname + (f":{port}" if port else "")
    clean = f"{parsed.scheme}://{netloc}{parsed.path or ''}"
    query = _safe_query(parsed.query) if parsed.query else ""
    if query:
        clean += f"?{query}"
    return host[:120], clean[:512]


def infer_domain_from_title(window_title: str) -> str:
    title = (window_title or "").strip()
    if not title:
        return ""
    for pattern, domain in TITLE_DOMAIN_HINTS:
        if pattern.search(title):
            return domain
    return ""


def parse_origin_record(
    process_name: str,
    window_title: str = "",
    raw_url: str = "",
    device: str = "",
    *,
    peak: float = 0.0,
    pid: int = 0,
    ignore_pids: set[int] | None = None,
    via_companion: bool = False,
) -> AudioOrigin | None:
    if is_ignored_process(process_name, pid=pid, ignore_pids=ignore_pids):
        return None
    proc = re.sub(r"\.exe$", "", (process_name or "").strip().lower())
    if not proc:
        return None

    is_browser = proc in BROWSER_PROCESSES
    role = "app"
    role_hint = ""
    if is_browser:
        app_label = BROWSER_PROCESSES[proc]
        role = "browser"
    elif proc in MEDIA_APPS:
        app_label = MEDIA_APPS[proc]
        role = "media"
    elif proc in COMM_APPS:
        app_label, role_hint = COMM_APPS[proc]
        role = "comm"
    elif proc in SYSTEM_APPS:
        app_label, role_hint = SYSTEM_APPS[proc]
        role = "system"
    elif proc in OTHER_KNOWN_APPS:
        app_label, role_hint = OTHER_KNOWN_APPS[proc]
        role = "app"
    else:
        app_label = proc[:1].upper() + proc[1:]
        role = "app"

    clean_title = (window_title or "").strip()[:220]
    if is_browser and is_hearshape_title(clean_title):
        clean_title = ""

    domain, clean_url = sanitize_browser_url(raw_url) if is_browser else ("", "")
    if is_browser and not domain:
        domain = infer_domain_from_title(clean_title)

    return AudioOrigin(
        app=app_label[:80],
        process=proc[:60],
        is_browser=is_browser,
        domain=domain,
        url=clean_url,
        window_title=clean_title,
        device=(device or "").strip()[:120],
        role=role,
        role_hint=role_hint,
        peak=max(0.0, float(peak or 0.0)),
        pid=int(pid or 0),
        via_companion=via_companion,
    )


def split_primary_and_independent(
    sessions: list[AudioOrigin],
) -> tuple[AudioOrigin | None, list[AudioOrigin]]:
    """Choose the dominant media/browser origin and separate simultaneous independent audio apps."""
    if not sessions:
        return None, []

    # Deduplicate by process name, keeping highest peak (or richer URL/title info on tie).
    by_proc: dict[str, AudioOrigin] = {}
    for item in sessions:
        prev = by_proc.get(item.process)
        if prev is None or (item.peak, bool(item.url), bool(item.domain)) > (prev.peak, bool(prev.url), bool(prev.domain)):
            by_proc[item.process] = item

    unique = sorted(
        by_proc.values(),
        key=lambda o: (
            1 if o.peak >= 0.0015 else 0,
            1 if o.role in ("browser", "media") else 0,
            o.peak,
            1 if o.url else 0,
        ),
        reverse=True,
    )
    if not unique:
        return None, []

    # Prefer active browser/media player as primary audio accompaniment source.
    primary = unique[0]
    for cand in unique:
        if cand.role in ("browser", "media") and (cand.peak >= 0.0015 or primary.peak < 0.0015):
            primary = cand
            break

    independent: list[AudioOrigin] = []
    for cand in unique:
        if cand.process == primary.process:
            continue
        # Only list genuinely active independent sources (avoid stale silent background sessions).
        if cand.peak >= 0.0012 or cand.role == "comm":
            independent.append(cand)
        if len(independent) >= 5:
            break
    return primary, independent


_PS_ORIGIN_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
try {
    Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
    $ignorePidSet = New-Object 'System.Collections.Generic.HashSet[int]'
    if ($env:HEARSHAPE_IGNORE_PIDS) {
        foreach ($p in ($env:HEARSHAPE_IGNORE_PIDS -split ',')) {
            $parsed = 0
            if ([int]::TryParse($p.Trim(), [ref]$parsed) -and $parsed -gt 0) {
                [void]$ignorePidSet.Add($parsed)
            }
        }
    }
    $cs = @'
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Text;

public static class HearShapeAudioOrigin {
    [ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")]
    private class MMDeviceEnumerator {}

    [Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IMMDeviceEnumerator {
        int NotImpl1();
        [PreserveSig] int GetDefaultAudioEndpoint(int dataFlow, int role, out IMMDevice ppDevice);
    }

    [Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IMMDevice {
        [PreserveSig] int Activate(ref Guid iid, int dwClsCtx, IntPtr pActivationParams, [MarshalAs(UnmanagedType.IUnknown)] out object ppInterface);
    }

    [Guid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IAudioSessionManager2 {
        int NotImpl1();
        int NotImpl2();
        [PreserveSig] int GetSessionEnumerator(out IAudioSessionEnumerator SessionEnum);
    }

    [Guid("E2F5BB11-0570-40CA-ACDD-3AA01277DEE8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IAudioSessionEnumerator {
        [PreserveSig] int GetCount(out int SessionCount);
        [PreserveSig] int GetSession(int SessionCount, out IAudioSessionControl Session);
    }

    [Guid("F4B1A599-7266-4319-A8CA-E70ACB11E8CD"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IAudioSessionControl {
        [PreserveSig] int GetState(out int pRetVal);
    }

    [Guid("bfb7ff88-7239-4fc9-8fa2-07c950be9c6d"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IAudioSessionControl2 {
        [PreserveSig] int GetState(out int pRetVal);
        int NotImpl1(); int NotImpl2(); int NotImpl3(); int NotImpl4(); int NotImpl5(); int NotImpl6(); int NotImpl7(); int NotImpl8();
        [PreserveSig] int GetSessionIdentifier([MarshalAs(UnmanagedType.LPWStr)] out string pRetVal);
        [PreserveSig] int GetSessionInstanceIdentifier([MarshalAs(UnmanagedType.LPWStr)] out string pRetVal);
        [PreserveSig] int GetProcessId(out uint pRetVal);
    }

    [Guid("C02216F6-8C67-4B5B-9D00-D008E73E0064"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IAudioMeterInformation {
        [PreserveSig] int GetPeakValue(out float pfPeak);
    }

    private delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
    [DllImport("user32.dll")] private static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);
    [DllImport("user32.dll")] private static extern bool IsWindowVisible(IntPtr hWnd);
    [DllImport("user32.dll")] private static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] private static extern int GetWindowText(IntPtr hWnd, StringBuilder sb, int maxCount);
    [DllImport("user32.dll")] private static extern int GetWindowTextLength(IntPtr hWnd);

    public struct SessionEntry {
        public int Pid;
        public string Process;
        public float Peak;
        public string Title;
        public IntPtr Hwnd;
    }

    private static Tuple<IntPtr, string> FindBestWindowForProcess(string pname, int primaryPid) {
        var pidSet = new HashSet<uint>();
        try {
            foreach (var p in Process.GetProcessesByName(pname)) {
                pidSet.Add((uint)p.Id);
            }
        } catch {}
        if (primaryPid > 0) pidSet.Add((uint)primaryPid);

        IntPtr bestHwnd = IntPtr.Zero;
        string bestTitle = "";
        int bestScore = -1;

        EnumWindows((hWnd, lParam) => {
            if (!IsWindowVisible(hWnd)) return true;
            uint wpid = 0;
            GetWindowThreadProcessId(hWnd, out wpid);
            if (!pidSet.Contains(wpid)) return true;
            int len = GetWindowTextLength(hWnd);
            if (len <= 0) return true;
            var sb = new StringBuilder(len + 2);
            GetWindowText(hWnd, sb, sb.Capacity);
            string title = sb.ToString().Trim();
            if (string.IsNullOrEmpty(title)) return true;
            int score = 1;
            string low = title.ToLowerInvariant();
            if (low.Contains("youtube") || low.Contains("spotify") || low.Contains("soundcloud")
                || low.Contains("twitch") || low.Contains("music") || low.Contains("музык")
                || low.Contains("vk") || low.Contains("vimeo") || low.Contains("tiktok")) {
                score += 10;
            }
            if (low.Contains("hearshape")) {
                score -= 5;
            }
            if (score > bestScore) {
                bestScore = score;
                bestHwnd = hWnd;
                bestTitle = title;
            }
            return true;
        }, IntPtr.Zero);

        return Tuple.Create(bestHwnd, bestTitle);
    }

    public static List<SessionEntry> GetActive() {
        var list = new List<SessionEntry>();
        try {
            var enumerator = (IMMDeviceEnumerator)(new MMDeviceEnumerator());
            IMMDevice device;
            if (enumerator.GetDefaultAudioEndpoint(0, 1, out device) != 0 || device == null) return list;
            Guid iid = typeof(IAudioSessionManager2).GUID;
            object mgrObj;
            if (device.Activate(ref iid, 23, IntPtr.Zero, out mgrObj) != 0 || mgrObj == null) return list;
            var mgr = (IAudioSessionManager2)mgrObj;
            IAudioSessionEnumerator sessionEnum;
            if (mgr.GetSessionEnumerator(out sessionEnum) != 0 || sessionEnum == null) return list;
            int count;
            sessionEnum.GetCount(out count);
            for (int i = 0; i < count; i++) {
                IAudioSessionControl ctl;
                if (sessionEnum.GetSession(i, out ctl) != 0 || ctl == null) continue;
                int state = 0;
                ctl.GetState(out state);
                if (state != 1) continue;
                var ctl2 = ctl as IAudioSessionControl2;
                var meter = ctl as IAudioMeterInformation;
                uint pid = 0;
                float peak = 0f;
                if (ctl2 != null) ctl2.GetProcessId(out pid);
                if (meter != null) meter.GetPeakValue(out peak);
                if (pid == 0) continue;
                try {
                    var proc = Process.GetProcessById((int)pid);
                    string pname = proc.ProcessName;
                    string title = proc.MainWindowTitle ?? "";
                    IntPtr hwnd = proc.MainWindowHandle;
                    if (hwnd == IntPtr.Zero || string.IsNullOrEmpty(title)) {
                        var found = FindBestWindowForProcess(pname, (int)pid);
                        if (found.Item1 != IntPtr.Zero) {
                            hwnd = found.Item1;
                            title = found.Item2;
                        }
                    }
                    list.Add(new SessionEntry { Pid = (int)pid, Process = pname, Peak = peak, Title = title ?? "", Hwnd = hwnd });
                } catch {}
            }
        } catch {}
        return list;
    }
}
'@
    Add-Type -TypeDefinition $cs -Language CSharp
    $browsers = @('chrome','msedge','firefox','opera','opera_gx','brave','vivaldi','browser','yandex','arc','waterfox','chromium','zen','librewolf','floorp')
    $ignored = @('python','pythonw','py','pyw','audiodg','svchost','idle','system','dwm','csrss','conhost','powershell','pwsh','windowsterminal','cmd','hearshape')
    $toolbarCond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::ToolBar)
    $editCond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Edit)

    function Test-LooksLikeUrl([string]$v) {
        if (-not $v) { return $false }
        $t = $v.Trim()
        if ($t -match '\s') { return $false }
        if ($t -match '^https?://[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}') { return $true }
        if ($t -match '^[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}(/|\?|$)' -and $t -notmatch '^(about|chrome|edge|file):') { return $true }
        return $false
    }

    function Read-EditUrl([System.Windows.Automation.AutomationElement]$el) {
        $pat = $null
        if ($el.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$pat)) {
            $val = [string]$pat.Current.Value
            if ($val -and (Test-LooksLikeUrl $val)) { return $val.Trim() }
        }
        return ''
    }

    function Get-BrowserUrl([IntPtr]$hwnd) {
        if ($hwnd -eq [IntPtr]::Zero) { return '' }
        try {
            $root = [System.Windows.Automation.AutomationElement]::FromHandle($hwnd)
            if ($null -eq $root) { return '' }
            # Fast pass: search ToolBar controls first (ignores webpage DOM, works reliably on Firefox & Chrome!).
            $toolbars = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $toolbarCond)
            foreach ($tb in $toolbars) {
                $edits = $tb.FindAll([System.Windows.Automation.TreeScope]::Descendants, $editCond)
                foreach ($el in $edits) {
                    $u = Read-EditUrl $el
                    if ($u) { return $u }
                }
            }
            # Fallback pass: scan Edit controls matching address bar identifiers.
            $edits = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $editCond)
            foreach ($el in $edits) {
                $name = [string]$el.Current.Name
                $aid = [string]$el.Current.AutomationId
                if ($aid -match '(?i)(urlbar|address|omnibox)' -or $name -match '(?i)(address|url|search|адрес|поисков)') {
                    $u = Read-EditUrl $el
                    if ($u) { return $u }
                }
            }
        } catch {}
        return ''
    }

    $urlCache = @{}
    [Console]::Out.WriteLine('{"ready":true}')
    [Console]::Out.Flush()
    while ($true) {
        $sessions = [HearShapeAudioOrigin]::GetActive()
        $outSessions = @()
        foreach ($s in $sessions) {
            $pl = $s.Process.ToLowerInvariant()
            if ($ignorePidSet.Contains($s.Pid) -or ($ignored -contains $pl) -or $pl.StartsWith('python')) {
                continue
            }
            $url = ''
            if ($browsers -contains $pl -and $s.Hwnd -ne [IntPtr]::Zero) {
                $cacheKey = [string]$s.Hwnd + '|' + [string]$s.Title
                if ($urlCache.ContainsKey($cacheKey)) {
                    $url = $urlCache[$cacheKey]
                } else {
                    $url = Get-BrowserUrl $s.Hwnd
                    if ($urlCache.Count -gt 40) { $urlCache.Clear() }
                    $urlCache[$cacheKey] = $url
                }
            }
            $outSessions += @{
                pid = [int]$s.Pid
                process = [string]$s.Process
                title = [string]$s.Title
                url = [string]$url
                peak = [math]::Round([double]$s.Peak, 4)
            }
        }
        if ($outSessions.Count -gt 0) {
            $payload = @{ active = $true; sessions = $outSessions }
            [Console]::Out.WriteLine(($payload | ConvertTo-Json -Compress -Depth 4))
        } else {
            [Console]::Out.WriteLine('{"active":false,"sessions":[]}')
        }
        [Console]::Out.Flush()
        Start-Sleep -Milliseconds 1100
    }
} catch {
    [Console]::Out.WriteLine(('{"error":"' + ($_.Exception.Message -replace '["\r\n]', ' ') + '"}'))
    [Console]::Out.Flush()
    exit 1
}
"""


MAX_HELPER_START_FAILURES = 5


class AudioOriginWatcher:
    """Monitors active Windows audio processes/browsers, URLs, and independent audio sources."""

    def __init__(self, stop: threading.Event, enabled: bool = True, get_device_name=None, on_change=None):
        self._stop = stop
        self._enabled = enabled and sys.platform == "win32"
        self._get_device_name = get_device_name
        self._on_change = on_change
        self._lock = threading.Lock()
        self._ignore_pids: set[int] = {os.getpid()}
        try:
            ppid = os.getppid()
            if ppid > 0:
                self._ignore_pids.add(ppid)
        except OSError:
            pass
        self._current: AudioOrigin | None = None
        self._independent: list[AudioOrigin] = []
        self._all_sessions: list[AudioOrigin] = []
        self._companion_tabs: dict[str, dict] = {}
        self._pinned_browser: dict[str, AudioOrigin] = {}
        self._smtc_browser_media: dict[str, dict] = {}
        self._privacy_mode: bool = False
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None

    def set_privacy_mode(self, enabled: bool) -> None:
        with self._lock:
            self._privacy_mode = bool(enabled)

    def on_silence(self) -> None:
        """Release pinned foreground/media browser tab attributions when audio genuinely stops."""
        with self._lock:
            self._pinned_browser.clear()
            self._smtc_browser_media.clear()

    def update_smtc_media(self, app_id: str, title: str, artist: str = "", status: str = "Playing") -> None:
        """Accept background media-tab title from Windows SMTC so switching browser tabs keeps real audio origin."""
        raw_app = (app_id or "").lower()
        proc = ""
        for key in BROWSER_PROCESSES:
            if key in raw_app or BROWSER_PROCESSES[key].lower() in raw_app:
                proc = key
                break
        if not proc:
            return
        with self._lock:
            if status != "Playing" or not (title or "").strip():
                self._smtc_browser_media.pop(proc, None)
                return
            full_title = f"{title.strip()} — {artist.strip()}" if artist and artist.strip() else title.strip()
            self._smtc_browser_media[proc] = {
                "title": full_title[:220],
                "domain": infer_domain_from_title(full_title) or infer_domain_from_title(artist or ""),
                "updated_at": time.monotonic(),
            }

    def start(self) -> None:
        if not self._enabled:
            return
        self._thread = threading.Thread(target=self._run, name="hearshape-origin", daemon=True)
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

    def update_browser_tab(self, payload: dict) -> AudioOrigin | None:
        """Accept live audible tab metadata from the optional HearShape Browser Companion extension."""
        if not isinstance(payload, dict):
            return None
        browser_raw = str(payload.get("browser") or "chrome").strip().lower()
        browser_alias = {
            "google chrome": "chrome",
            "chrome": "chrome",
            "firefox": "firefox",
            "mozilla firefox": "firefox",
            "edge": "msedge",
            "microsoft edge": "msedge",
            "brave": "brave",
            "opera": "opera",
            "opera gx": "opera_gx",
            "yandex": "yandex",
            "yandex browser": "yandex",
            "vivaldi": "vivaldi",
        }
        proc = browser_alias.get(browser_raw, browser_raw)
        if proc not in BROWSER_PROCESSES:
            proc = "chrome"

        audible = bool(payload.get("audible", True))
        raw_url = str(payload.get("url") or "").strip()
        title = str(payload.get("title") or "").strip()[:220]
        domain, clean_url = sanitize_browser_url(raw_url)
        now = time.monotonic()

        with self._lock:
            if not audible or (not clean_url and not domain):
                self._companion_tabs.pop(proc, None)
            else:
                self._companion_tabs[proc] = {
                    "process": proc,
                    "url": clean_url,
                    "domain": domain,
                    "title": title,
                    "updated_at": now,
                }
            sessions = list(self._all_sessions)

        # Re-merge companion metadata immediately so UI updates in <50ms!
        device_name = self._get_device_name() if self._get_device_name else ""
        merged = self._merge_companion_into_sessions(sessions, device_name)
        primary, independent = split_primary_and_independent(merged)
        self._set_sources(primary, independent, merged)
        return primary

    def _active_companion_tabs(self) -> dict[str, dict]:
        now = time.monotonic()
        with self._lock:
            expired = [k for k, v in self._companion_tabs.items() if now - v.get("updated_at", 0.0) > 20.0]
            for k in expired:
                self._companion_tabs.pop(k, None)
            return {k: dict(v) for k, v in self._companion_tabs.items()}

    def _merge_companion_into_sessions(
        self,
        sessions: list[AudioOrigin],
        device_name: str,
    ) -> list[AudioOrigin]:
        companion = self._active_companion_tabs()
        now = time.monotonic()
        with self._lock:
            pinned_snapshot = dict(self._pinned_browser)
            smtc_snapshot = {
                k: dict(v)
                for k, v in self._smtc_browser_media.items()
                if now - v.get("updated_at", 0.0) <= 60.0
            }

        updated: list[AudioOrigin] = []
        matched_procs: set[str] = set()
        new_pins: dict[str, AudioOrigin] = {}
        # A report under an unknown browser name belongs to the only browser playing, never to one of several.
        lone_browser = sum(1 for item in sessions if item.is_browser) == 1

        for item in sessions:
            if not item.is_browser:
                updated.append(item)
                continue

            # Priority 1: Exact audible tab from HearShape Browser Companion extension
            tab = companion.get(item.process)
            if tab is None and lone_browser and len(companion) == 1:
                tab = next(iter(companion.values()))
            if tab is not None:
                matched_procs.add(tab["process"])
                merged_item = AudioOrigin(
                    app=item.app,
                    process=item.process,
                    is_browser=True,
                    domain=tab["domain"] or item.domain,
                    url=tab["url"] or item.url,
                    window_title=tab["title"] or item.window_title,
                    device=item.device or device_name,
                    role="browser",
                    role_hint=item.role_hint,
                    peak=max(item.peak, 0.05),
                    pid=item.pid,
                    via_companion=True,
                )
                new_pins[item.process] = merged_item
                updated.append(merged_item)
                continue

            # Priority 2: Current window IS a genuine media tab (YouTube, Spotify, VK, SoundCloud, etc.) -> pin it!
            if is_media_browser_origin(item):
                new_pins[item.process] = item
                updated.append(item)
                continue

            # Priority 3: User switched to a non-media tab (e.g. GitHub, HearShape) while audio keeps playing ->
            # preserve the pinned media tab instead of hijacking origin with the foreground non-media window!
            pinned = pinned_snapshot.get(item.process)
            if pinned is not None:
                preserved = AudioOrigin(
                    app=item.app,
                    process=item.process,
                    is_browser=True,
                    domain=pinned.domain,
                    url=pinned.url,
                    window_title=pinned.window_title,
                    device=item.device or pinned.device or device_name,
                    role="browser",
                    role_hint=item.role_hint,
                    peak=item.peak,
                    pid=item.pid,
                    via_companion=pinned.via_companion,
                )
                updated.append(preserved)
                continue

            # Priority 4: Windows SMTC background-tab media title (when HearShape started while on another tab)
            smtc = smtc_snapshot.get(item.process)
            if smtc is not None and smtc.get("title"):
                smtc_item = AudioOrigin(
                    app=item.app,
                    process=item.process,
                    is_browser=True,
                    domain=smtc.get("domain") or item.domain,
                    url="",
                    window_title=smtc["title"],
                    device=item.device or device_name,
                    role="browser",
                    role_hint=item.role_hint,
                    peak=item.peak,
                    pid=item.pid,
                    via_companion=False,
                )
                new_pins[item.process] = smtc_item
                updated.append(smtc_item)
                continue

            # Fallback: non-media foreground browser tab with no known media tab -> keep app/device without leaking unrelated non-media title
            clean_fallback = AudioOrigin(
                app=item.app,
                process=item.process,
                is_browser=True,
                domain=item.domain if item.domain in MEDIA_DOMAINS else "",
                url=item.url if item.domain in MEDIA_DOMAINS else "",
                window_title="",
                device=item.device or device_name,
                role="browser",
                role_hint=item.role_hint,
                peak=item.peak,
                pid=item.pid,
                via_companion=False,
            )
            updated.append(clean_fallback)

        if new_pins:
            with self._lock:
                self._pinned_browser.update(new_pins)

        # If WASAPI missed the browser briefly while companion says a tab is actively audible, add it.
        if not updated:
            for proc, tab in companion.items():
                if proc in matched_procs:
                    continue
                origin = parse_origin_record(
                    proc,
                    tab.get("title", ""),
                    tab.get("url", ""),
                    device=device_name,
                    peak=0.05,
                    via_companion=True,
                )
                if origin is not None:
                    with self._lock:
                        self._pinned_browser[proc] = origin
                    updated.append(origin)
        return updated

    def current_origin(self, *, privacy_mode: bool = False) -> dict | None:
        with self._lock:
            return self._current.to_dict(privacy_mode=privacy_mode) if self._current is not None else None

    def current_sources(self, *, privacy_mode: bool = False) -> dict:
        with self._lock:
            return {
                "primary": self._current.to_dict(privacy_mode=privacy_mode) if self._current is not None else None,
                "independent": [o.to_dict(privacy_mode=privacy_mode) for o in self._independent],
            }

    def _set_sources(
        self,
        primary: AudioOrigin | None,
        independent: list[AudioOrigin],
        all_sessions: list[AudioOrigin],
    ) -> None:
        changed = False
        with self._lock:
            prev_sig = (
                self._current.app if self._current else "",
                self._current.domain if self._current else "",
                self._current.url if self._current else "",
                tuple(o.process for o in self._independent),
            )
            next_sig = (
                primary.app if primary else "",
                primary.domain if primary else "",
                primary.url if primary else "",
                tuple(o.process for o in independent),
            )
            self._current = primary
            self._independent = independent
            self._all_sessions = all_sessions
            changed = next_sig != prev_sig

        if changed:
            if primary:
                if self._privacy_mode:
                    log.debug(
                        "Active audio origin: app=%s domain=<redacted> url=<redacted> independent=%s",
                        primary.app,
                        [o.app for o in independent] if independent else "none",
                    )
                else:
                    log.debug(
                        "Active audio origin: app=%s domain=%s url=%s independent=%s",
                        primary.app,
                        primary.domain or "-",
                        primary.url[:90] if primary.url else "-",
                        [o.app for o in independent] if independent else "none",
                    )
            if self._on_change is not None:
                try:
                    self._on_change(primary.to_dict() if primary else None)
                except Exception:
                    pass

    def _run(self) -> None:
        delay = 2.0
        failed = 0
        self._helper_ready = True
        while self._run_helper():
            # The helper ended on its own: start it again, backing off while it keeps dying.
            if self._helper_ready:
                failed = 0
            else:
                failed += 1
                if failed >= MAX_HELPER_START_FAILURES:
                    # PowerShell is blocked or broken here: another attempt will not start either.
                    log.warning("Audio origin helper never became ready; giving up")
                    return
            if self._stop.wait(delay):
                return
            delay = min(delay * 2, 60.0)

    def _run_helper(self) -> bool:
        """Read one helper process to the end; False means starting another one is pointless."""
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        env = os.environ.copy()
        env["HEARSHAPE_IGNORE_PIDS"] = ",".join(str(p) for p in sorted(self._ignore_pids))
        try:
            proc = subprocess.Popen(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-ExecutionPolicy", "Bypass",
                    "-Command", _PS_ORIGIN_SCRIPT,
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
                creationflags=creation_flags,
            )
        except OSError as err:
            log.debug("Could not launch audio origin helper: %s", err)
            return False

        self._proc = proc
        self._helper_ready = False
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
                    log.debug("Audio origin helper error: %s", msg["error"])
                    return False
                if msg.get("ready"):
                    self._helper_ready = True
                    log.info("Windows Audio Origin multi-session inspector ready")
                    continue

                device_name = self._get_device_name() if self._get_device_name else ""
                raw_sessions = msg.get("sessions")
                if not isinstance(raw_sessions, list):
                    # Backward-compatible single-record format
                    raw_sessions = [msg] if msg.get("active") else []

                parsed: list[AudioOrigin] = []
                for item in raw_sessions:
                    if not isinstance(item, dict):
                        continue
                    origin = parse_origin_record(
                        item.get("process", ""),
                        item.get("title", ""),
                        item.get("url", ""),
                        device=device_name,
                        peak=float(item.get("peak", 0.0) or 0.0),
                        pid=int(item.get("pid", 0) or 0),
                        ignore_pids=self._ignore_pids,
                    )
                    if origin is not None:
                        parsed.append(origin)

                merged = self._merge_companion_into_sessions(parsed, device_name)
                if merged:
                    primary, independent = split_primary_and_independent(merged)
                    self._set_sources(primary, independent, merged)
                elif not msg.get("active"):
                    # Keep companion tabs if active; otherwise clear independent sources cleanly.
                    primary, independent = split_primary_and_independent(merged)
                    self._set_sources(primary, independent, merged)
        except Exception as err:
            log.debug("Audio origin watcher loop ended: %s", err)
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
        return not self._stop.is_set()
