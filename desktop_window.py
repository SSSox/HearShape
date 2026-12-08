"""Manage the compact frameless transparent HearShape desktop widget and fullscreen window."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import threading
import time

from widget_host import (
    HTBOTTOM,
    HTBOTTOMLEFT,
    HTBOTTOMRIGHT,
    HTLEFT,
    HTRIGHT,
    HTTOP,
    HTTOPLEFT,
    HTTOPRIGHT,
    WM_HEARSHAPE_BORDER,
    WM_HEARSHAPE_CLICKTHROUGH,
    WM_HEARSHAPE_MOVE,
    WM_HEARSHAPE_PIN,
    WM_HEARSHAPE_REPOSITION,
    WM_HEARSHAPE_RESIZE,
    WM_HEARSHAPE_RESIZE_EDGE,
    WM_HEARSHAPE_SNAP,
    QUIET_NETWORK_ARGS,
    find_webview2_dll,
)

QUIET_BROWSER_ARGS = ("--no-first-run", "--disable-extensions", *QUIET_NETWORK_ARGS)

RESIZE_EDGE_HT = {
    "w": HTLEFT,
    "e": HTRIGHT,
    "n": HTTOP,
    "nw": HTTOPLEFT,
    "ne": HTTOPRIGHT,
    "s": HTBOTTOM,
    "sw": HTBOTTOMLEFT,
    "se": HTBOTTOMRIGHT,
}


class MonitorInfo(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("display", wintypes.RECT), ("work", wintypes.RECT), ("flags", wintypes.DWORD)]


def widget_target_size(variant: str = "orb", compact: bool = False) -> tuple[int, int]:
    """Return compact frameless widget dimensions for 'orb' or 'track' variants."""
    if variant == "track":
        return (320, 156) if compact else (420, 200)
    return (180, 180) if compact else (260, 260)


def _rect_intersection_area(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> int:
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    return ix * iy


def clamp_window_rect(
    x: int | None,
    y: int | None,
    width: int,
    height: int,
    monitors: list[tuple[int, int, int, int]],
    *,
    saved_monitor: list[int] | tuple[int, int, int, int] | None = None,
    snap: bool = True,
    snap_margin: int = 24,
) -> tuple[int, int, int, int, list[int]]:
    """Restore a widget rect onto its saved monitor, clamp if disconnected, and snap to corners."""
    work_areas = [tuple(int(v) for v in m) for m in monitors if len(m) == 4 and m[2] > m[0] and m[3] > m[1]]
    if not work_areas:
        work_areas = [(0, 0, 1920, 1080)]

    primary = work_areas[0]
    chosen = None
    if saved_monitor and len(saved_monitor) == 4:
        saved_tuple = tuple(int(v) for v in saved_monitor)
        for area in work_areas:
            if area == saved_tuple:
                chosen = area
                break

    w = max(140, int(width))
    h = max(140, int(height))

    if x is None or y is None:
        target = chosen or primary
        w = min(w, max(140, target[2] - target[0] - 24))
        h = min(h, max(140, target[3] - target[1] - 24))
        rx = target[2] - w - 20
        ry = target[3] - h - 20
        return rx, ry, w, h, list(target)

    # If saved monitor is missing (disconnected), check whether rect still lives on any active monitor;
    # otherwise bring it safely back onto the primary monitor's visible work area!
    if chosen is None:
        cand_rect = (int(x), int(y), int(x) + w, int(y) + h)
        best_area = 0
        for area in work_areas:
            overlap = _rect_intersection_area(cand_rect, area)
            if overlap > best_area:
                best_area = overlap
                chosen = area
        if chosen is None or best_area < (w * h) * 0.25:
            chosen = primary

    left, top, right, bottom = chosen
    w = min(w, max(140, right - left))
    h = min(h, max(140, bottom - top))
    nx = max(left, min(int(x), right - w))
    ny = max(top, min(int(y), bottom - h))

    if snap and snap_margin > 0:
        if abs(nx - left) <= snap_margin:
            nx = left + 12
        elif abs((nx + w) - right) <= snap_margin:
            nx = right - w - 12
        if abs(ny - top) <= snap_margin:
            ny = top + 12
        elif abs((ny + h) - bottom) <= snap_margin:
            ny = bottom - h - 12
        nx = max(left, min(nx, right - w))
        ny = max(top, min(ny, bottom - h))

    return nx, ny, w, h, list(chosen)


def default_widget_rect(
    variant: str,
    compact: bool,
    monitors: list[tuple[int, int, int, int]],
) -> tuple[int, int, int, int, list[int]]:
    w, h = widget_target_size(variant, compact)
    return clamp_window_rect(None, None, w, h, monitors, snap=True)


class DesktopWindows:
    """Manages one unified frameless transparent desktop widget + optional fullscreen display."""

    def __init__(self, base, host, port):
        self.base = Path(base)
        self.url = f"http://{host}:{port}/overlay"
        self.state_path = self.base / "widget_state.json"
        self.windows: dict[str, dict] = {}
        self.widget_ticket: str | None = None
        self.lock = threading.Lock()

    @staticmethod
    def browser():
        for root in (os.getenv("ProgramFiles(x86)"), os.getenv("ProgramFiles"), os.getenv("LOCALAPPDATA")):
            if root:
                edge = Path(root) / "Microsoft/Edge/Application/msedge.exe"
                if edge.is_file():
                    return edge
        return shutil.which("msedge")

    @staticmethod
    def win32():
        api = ctypes.WinDLL("user32", use_last_error=True)
        api.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
        api.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
        api.SetWindowPos.argtypes = (wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT)
        api.GetWindowLongW.argtypes = (wintypes.HWND, ctypes.c_int)
        api.SetWindowLongW.argtypes = (wintypes.HWND, ctypes.c_int, ctypes.c_long)
        api.IsWindow.argtypes = (wintypes.HWND,)
        api.GetCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)
        api.MonitorFromWindow.argtypes = (wintypes.HWND, wintypes.DWORD)
        api.MonitorFromWindow.restype = wintypes.HANDLE
        api.GetMonitorInfoW.argtypes = (wintypes.HANDLE, ctypes.POINTER(MonitorInfo))
        api.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        api.SetForegroundWindow.argtypes = (wintypes.HWND,)
        api.ReleaseCapture.argtypes = ()
        return api

    def enumerate_monitors(self, api) -> list[tuple[int, int, int, int]]:
        primary: list[tuple[int, int, int, int]] = []
        others: list[tuple[int, int, int, int]] = []
        cb_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

        @cb_type
        def _collect(hmon, _hdc, _rect, _lparam):
            info = MonitorInfo(size=ctypes.sizeof(MonitorInfo))
            if api.GetMonitorInfoW(hmon, ctypes.byref(info)):
                r = info.work
                box = (int(r.left), int(r.top), int(r.right), int(r.bottom))
                if info.flags & 1:  # MONITORINFOF_PRIMARY
                    primary.append(box)
                else:
                    others.append(box)
            return True

        try:
            api.EnumDisplayMonitors(None, None, _collect, 0)
        except Exception:
            pass
        return primary + others or [(0, 0, 1920, 1080)]

    def find_window(self, api, title: str):
        found = None
        callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        api.EnumWindows.argtypes = (callback_type, wintypes.LPARAM)

        @callback_type
        def find(hwnd, _):
            nonlocal found
            buffer = ctypes.create_unicode_buffer(256)
            if api.GetWindowTextW(hwnd, buffer, len(buffer)) and buffer.value.startswith(title):
                found = hwnd
                return False
            return True

        api.EnumWindows(find, 0)
        return found

    def _read_saved_geometry(self) -> dict:
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            pass
        return {}

    def _write_saved_geometry(self, data: dict) -> None:
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
            tmp.replace(self.state_path)
        except OSError:
            pass

    def _prune_unlocked(self, api) -> None:
        self.windows = {k: v for k, v in self.windows.items() if api.IsWindow(v["hwnd"])}
        if self.widget_ticket and self.widget_ticket not in self.windows:
            self.widget_ticket = None

    def status(self) -> dict:
        saved = self._read_saved_geometry()
        if sys.platform != "win32":
            return {"open": False, "pinned": False, "clickThrough": False, "geometry": saved}
        with self.lock:
            api = self.win32()
            self._prune_unlocked(api)
            win = self.windows.get(self.widget_ticket) if self.widget_ticket else None
            if not win:
                return {"open": False, "pinned": bool(saved.get("pinned")), "clickThrough": False, "geometry": saved}
            return {
                "open": True,
                "ticket": self.widget_ticket,
                "host": win["host"],
                "pinned": bool(win["pinned"]),
                "clickThrough": bool(win["click_through"]),
                "variant": win.get("variant", "orb"),
                "compact": bool(win.get("compact", False)),
                "geometry": saved,
            }

    def open(self, mode: str, widget_cfg: dict | None = None) -> dict:
        if sys.platform != "win32" or mode not in {"desktop", "floating", "fullscreen"}:
            raise RuntimeError("Этот режим окна доступен только в Windows.")
        cfg = dict(widget_cfg or {})
        is_widget = mode in {"desktop", "floating"}
        pinned = True if mode == "floating" else bool(cfg.get("pinned", False))
        click_through = bool(cfg.get("clickThrough", False)) and pinned
        variant = cfg.get("variant") if cfg.get("variant") in ("orb", "track") else "orb"
        compact = bool(cfg.get("compact", False))
        snap = bool(cfg.get("snap", True))

        with self.lock:
            api = self.win32()
            self._prune_unlocked(api)

            # Reuse the single unified widget window for both 'desktop' and 'floating' (pin on top)!
            if is_widget and self.widget_ticket and self.widget_ticket in self.windows:
                win = self.windows[self.widget_ticket]
                self._apply_live_flags_unlocked(api, win, pinned=pinned, click_through=click_through)
                api.SetForegroundWindow(win["hwnd"])
                return {
                    "mode": "floating" if win["pinned"] else "desktop",
                    "ticket": self.widget_ticket,
                    "pinned": win["pinned"],
                    "clickThrough": win["click_through"],
                    "host": win["host"],
                    "reused": True,
                }

            if len(self.windows) >= 5:
                raise RuntimeError("Закройте одно из окон HearShape перед открытием нового.")

            ticket = secrets.token_hex(9)
            monitors = self.enumerate_monitors(api)

            if is_widget:
                saved = self._read_saved_geometry()
                def_w, def_h = widget_target_size(variant, compact)
                sx = cfg.get("x") if cfg.get("x") is not None else saved.get("x")
                sy = cfg.get("y") if cfg.get("y") is not None else saved.get("y")
                sw = int(saved.get("width") or cfg.get("width") or def_w)
                sh = int(saved.get("height") or cfg.get("height") or def_h)
                smon = cfg.get("monitor") or saved.get("monitor")
                x, y, w, h, mon = clamp_window_rect(sx, sy, sw, sh, monitors, saved_monitor=smon, snap=snap)
                self._write_saved_geometry({
                    "x": x, "y": y, "width": w, "height": h, "monitor": mon,
                    "pinned": pinned, "clickThrough": click_through,
                })

                widget_url = f"{self.url}?mode=desktop&window={ticket}"
                title = f"HearShape Widget {ticket}"
                hwnd = None
                host_kind = "webview2"

                if find_webview2_dll() is not None and Path(__file__).with_name("widget_host.py").is_file():
                    cmd = [
                        sys.executable,
                        str(Path(__file__).with_name("widget_host.py")),
                        "--url", widget_url,
                        "--title", title,
                        "--x", str(x),
                        "--y", str(y),
                        "--width", str(w),
                        "--height", str(h),
                        "--user-data-dir", str(self.base / "widget-webview2"),
                        "--state-file", str(self.state_path),
                        "--parent-pid", str(os.getpid()),
                    ]
                    if pinned:
                        cmd.append("--pinned")
                    if click_through:
                        cmd.append("--click-through")
                    if bool(cfg.get("showBorder", False)):
                        cmd.append("--show-border")
                    cmd.append("--snap" if snap else "--no-snap")
                    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=creationflags)
                    stop_at = time.monotonic() + 15.0  # a first WebView2 start can be slow
                    while time.monotonic() < stop_at:
                        hwnd = self.find_window(api, title)
                        if hwnd:
                            break
                        if proc.poll() is not None:
                            break
                        time.sleep(0.08)
                else:
                    proc = None

                if not hwnd and proc is not None and proc.poll() is None:
                    proc.terminate()  # still starting: do not leave it to open a second window
                    proc = None

                if not hwnd:
                    # Fallback to frameless Edge --app host if WebView2 host wasn't available
                    host_kind = "edge"
                    exe = self.browser()
                    if not exe:
                        raise RuntimeError("Для окна виджета требуется WebView2 или Microsoft Edge.")
                    args = [
                        exe,
                        f"--app={widget_url}",
                        f"--user-data-dir={self.base / 'presentation-browser'}",
                        *QUIET_BROWSER_ARGS,
                        f"--window-position={x},{y}",
                        f"--window-size={w},{h}",
                    ]
                    subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    stop_at = time.monotonic() + 8.0
                    while time.monotonic() < stop_at:
                        hwnd = self.find_window(api, f"HearShape {ticket}") or self.find_window(api, title)
                        if hwnd:
                            break
                        time.sleep(0.12)
                    if not hwnd:
                        raise RuntimeError("Не удалось открыть окно виджета.")
                    style = api.GetWindowLongW(hwnd, -16)
                    # Remove caption bar while preserving WS_THICKFRAME (0x00040000) so user can resize smoothly
                    api.SetWindowLongW(hwnd, -16, (style & ~0x00C00000) | 0x00040000)
                    api.SetWindowPos(hwnd, wintypes.HWND(-1 if pinned else -2), x, y, w, h, 0x0020)

                self.widget_ticket = ticket
                self.windows[ticket] = {
                    "hwnd": hwnd,
                    "proc": proc if host_kind == "webview2" else None,
                    "mode": "desktop",
                    "host": host_kind,
                    "title": title if host_kind == "webview2" else f"HearShape {ticket}",
                    "pinned": pinned,
                    "click_through": click_through,
                    "snap": snap,
                    "variant": variant,
                    "compact": compact,
                }
                return {
                    "mode": "floating" if pinned else "desktop",
                    "ticket": ticket,
                    "pinned": pinned,
                    "clickThrough": click_through,
                    "host": host_kind,
                    "geometry": {"x": x, "y": y, "width": w, "height": h, "monitor": mon},
                }

            # Fullscreen presentation window (Edge)
            exe = self.browser()
            if not exe:
                raise RuntimeError("Для полноэкранного режима требуется Microsoft Edge.")
            args = [
                exe,
                f"--app={self.url}?mode=fullscreen&window={ticket}",
                f"--user-data-dir={self.base / 'presentation-browser'}",
                *QUIET_BROWSER_ARGS,
                "--start-maximized",
            ]
            subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            title = f"HearShape {ticket}"
            stop_at = time.monotonic() + 8.0
            hwnd = None
            while time.monotonic() < stop_at:
                hwnd = self.find_window(api, title)
                if hwnd:
                    break
                time.sleep(0.12)
            if not hwnd:
                raise RuntimeError("Полноэкранное окно не открылось.")
            style = api.GetWindowLongW(hwnd, -16)
            api.SetWindowLongW(hwnd, -16, style & ~(0x00C00000 | 0x00040000))
            monitor = MonitorInfo(size=ctypes.sizeof(MonitorInfo))
            positioned = api.GetMonitorInfoW(api.MonitorFromWindow(hwnd, 2), ctypes.byref(monitor))
            if positioned:
                box = monitor.display
                positioned = api.SetWindowPos(hwnd, None, box.left, box.top, box.right - box.left, box.bottom - box.top, 0x24)
            if not positioned:
                raise RuntimeError("Windows не смогла разместить полноэкранное окно.")
            self.windows[ticket] = {
                "hwnd": hwnd,
                "mode": "fullscreen",
                "host": "edge",
                "title": title,
                "pinned": False,
                "click_through": False,
            }
            return {"mode": "fullscreen", "ticket": ticket, "host": "edge"}

    def _apply_live_flags_unlocked(self, api, win: dict, *, pinned: bool | None = None, click_through: bool | None = None) -> None:
        hwnd = win["hwnd"]
        if pinned is not None:
            win["pinned"] = bool(pinned)
            if not win["pinned"]:
                win["click_through"] = False
        if click_through is not None:
            win["click_through"] = bool(click_through) and bool(win["pinned"])
        if win["host"] == "webview2":
            api.PostMessageW(hwnd, WM_HEARSHAPE_PIN, 1 if win["pinned"] else 0, 0)
            api.PostMessageW(hwnd, WM_HEARSHAPE_CLICKTHROUGH, 1 if win["click_through"] else 0, 0)
        else:
            ex = api.GetWindowLongW(hwnd, -20)
            if win["click_through"]:
                ex |= 0x00080000 | 0x00000020
            else:
                ex &= ~0x00000020
            api.SetWindowLongW(hwnd, -20, ex)
            api.SetWindowPos(hwnd, wintypes.HWND(-1 if win["pinned"] else -2), 0, 0, 0, 0, 0x0033)

    def _resize_unlocked(self, api, win: dict, width: int, height: int) -> None:
        hwnd = win["hwnd"]
        if win["host"] == "webview2":
            api.PostMessageW(hwnd, WM_HEARSHAPE_RESIZE, int(width), int(height))
        else:
            api.SetWindowPos(hwnd, None, 0, 0, int(width), int(height), 0x0016)

    def command(self, ticket: str | None, command: str, payload: dict | None = None) -> bool:
        if sys.platform != "win32":
            return False
        payload = payload or {}
        with self.lock:
            api = self.win32()
            self._prune_unlocked(api)
            target_ticket = ticket or self.widget_ticket
            if not target_ticket:
                return False
            win = self.windows.get(target_ticket)
            if not win:
                return False
            hwnd = win["hwnd"]
            if not api.IsWindow(hwnd):
                return False

            if command == "close":
                sent = api.PostMessageW(hwnd, 0x0010, 0, 0)
                if sent:
                    self.windows.pop(target_ticket, None)
                    if self.widget_ticket == target_ticket:
                        self.widget_ticket = None
                return bool(sent)

            if command == "move":
                if win["click_through"]:
                    return False
                if win["host"] == "webview2":
                    return bool(api.PostMessageW(hwnd, WM_HEARSHAPE_MOVE, 0, 0))
                point = wintypes.POINT()
                if not api.GetCursorPos(ctypes.byref(point)):
                    return False
                api.ReleaseCapture()
                location = (point.x & 0xFFFF) | ((point.y & 0xFFFF) << 16)
                return bool(api.PostMessageW(hwnd, 0x00A1, 2, location))

            if command == "resize_edge":
                if win["click_through"]:
                    return False
                ht = RESIZE_EDGE_HT.get(str(payload.get("edge", "")).lower())
                if not ht:
                    return False
                if win["host"] == "webview2":
                    return bool(api.PostMessageW(hwnd, WM_HEARSHAPE_RESIZE_EDGE, ht, 0))
                point = wintypes.POINT()
                if not api.GetCursorPos(ctypes.byref(point)):
                    return False
                style = api.GetWindowLongW(hwnd, -16)
                if not (style & 0x00040000):
                    api.SetWindowLongW(hwnd, -16, style | 0x00040000)
                api.ReleaseCapture()
                location = (point.x & 0xFFFF) | ((point.y & 0xFFFF) << 16)
                return bool(api.PostMessageW(hwnd, 0x00A1, ht, location))

            if command == "border":
                show_b = bool(payload.get("showBorder", False))
                win["show_border"] = show_b
                if win["host"] == "webview2":
                    api.PostMessageW(hwnd, WM_HEARSHAPE_BORDER, 1 if show_b else 0, 0)
                return True

            if command == "snap":
                snap_on = bool(payload.get("snap", True))
                win["snap"] = snap_on
                if win["host"] == "webview2":
                    api.PostMessageW(hwnd, WM_HEARSHAPE_SNAP, 1 if snap_on else 0, 0)
                return True

            if command == "center":
                monitors = self.enumerate_monitors(api)
                work = monitors[0] if monitors else (0, 0, 1920, 1040)
                variant = win.get("variant", "orb")
                compact = bool(win.get("compact", False))
                w = int(payload.get("width") or 0)
                h = int(payload.get("height") or 0)
                if w < 140 or h < 140:
                    w, h = widget_target_size(variant, compact)
                x = int(work[0] + max(0, (work[2] - work[0] - w) // 2))
                y = int(work[1] + max(0, (work[3] - work[1] - h) // 2))
                if win["click_through"]:
                    self._apply_live_flags_unlocked(api, win, click_through=False)
                self._write_saved_geometry({
                    "x": x, "y": y, "width": w, "height": h, "monitor": list(work),
                    "pinned": win["pinned"], "clickThrough": win["click_through"],
                })
                if win["host"] == "webview2":
                    api.PostMessageW(hwnd, WM_HEARSHAPE_REPOSITION, x & 0xFFFF, y & 0xFFFF)
                else:
                    api.SetWindowPos(hwnd, None, x, y, 0, 0, 0x0015)
                api.SetForegroundWindow(hwnd)
                return True

            if command in ("pin", "unpin", "toggle_pin"):
                next_pin = (not win["pinned"]) if command == "toggle_pin" else (command == "pin")
                self._apply_live_flags_unlocked(api, win, pinned=next_pin)
                return True

            if command in ("click_through", "interactive"):
                want_ct = command == "click_through"
                if want_ct and not win["pinned"]:
                    self._apply_live_flags_unlocked(api, win, pinned=True, click_through=True)
                else:
                    self._apply_live_flags_unlocked(api, win, click_through=want_ct)
                return True

            if command == "resize":
                variant = payload.get("variant") or win.get("variant", "orb")
                compact = bool(payload.get("compact", win.get("compact", False)))
                win["variant"] = variant
                win["compact"] = compact
                if payload.get("custom_size") and payload.get("width") and payload.get("height"):
                    w = max(140, min(1280, int(payload["width"])))
                    h = max(140, min(1280, int(payload["height"])))
                else:
                    w, h = widget_target_size(variant, compact)
                self._resize_unlocked(api, win, w, h)
                return True

            if command == "reset_position":
                monitors = self.enumerate_monitors(api)
                variant = win.get("variant", "orb")
                compact = bool(win.get("compact", False))
                x, y, w, h, mon = default_widget_rect(variant, compact, monitors)
                self._write_saved_geometry({
                    "x": x, "y": y, "width": w, "height": h, "monitor": mon,
                    "pinned": win["pinned"], "clickThrough": win["click_through"],
                })
                if win["host"] == "webview2":
                    api.PostMessageW(hwnd, WM_HEARSHAPE_RESIZE, w, h)
                    api.PostMessageW(hwnd, WM_HEARSHAPE_REPOSITION, x & 0xFFFF, y & 0xFFFF)
                else:
                    api.SetWindowPos(hwnd, None, x, y, w, h, 0x0014)
                return True

            return False

    def close_all(self, timeout: float = 1.2) -> int:
        """Close every open widget / fullscreen window cleanly when the server stops."""
        with self.lock:
            items = list(self.windows.values())
            self.windows.clear()
            self.widget_ticket = None
        if not items:
            return 0
        closed = 0
        api = self.win32() if sys.platform == "win32" else None
        procs = []
        for win in items:
            hwnd = win.get("hwnd")
            if api is not None and hwnd and api.IsWindow(hwnd):
                try:
                    api.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
                    closed += 1
                except Exception:
                    pass
            proc = win.get("proc")
            if proc is not None and proc.poll() is None:
                procs.append(proc)
        deadline = time.monotonic() + max(0.1, float(timeout))
        for proc in procs:
            remaining = max(0.0, deadline - time.monotonic())
            try:
                proc.wait(timeout=remaining)
            except Exception:
                try:
                    proc.terminate()
                except Exception:
                    pass
        return closed
