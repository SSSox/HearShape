"""Standalone frameless transparent Windows WebView2 host for the HearShape desktop widget.

Uses the built-in Windows EdgeWebView2 runtime (EmbeddedBrowserWebView.dll) with
DwmExtendFrameIntoClientArea and ICoreWebView2Controller2::put_DefaultBackgroundColor(0,0,0,0)
so the orb and compact track card float transparently over the desktop with zero Edge chrome.
"""

from __future__ import annotations

import argparse
import ctypes
from ctypes import POINTER, Structure, WINFUNCTYPE, byref, c_int, c_long, c_size_t, c_uint, c_uint32, c_ulong, c_void_p, c_wchar_p, cast, sizeof
from ctypes import wintypes
import glob
import json
import os
from pathlib import Path
import sys


# Win32 constants
WS_POPUP = 0x80000000
WS_THICKFRAME = 0x00040000
WS_CLIPCHILDREN = 0x02000000
WS_VISIBLE = 0x10000000
WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOREDIRECTIONBITMAP = 0x00200000
GWL_EXSTYLE = -20

DWM_BB_ENABLE = 0x00000001
DWM_BB_BLURREGION = 0x00000002
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_BORDER_COLOR = 34
DWMWCP_DONOTROUND = 1
DWMWA_COLOR_NONE = 0xFFFFFFFE
DWMWA_COLOR_DEFAULT = 0xFFFFFFFF

SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2

WM_DESTROY = 0x0002
WM_SIZE = 0x0005
WM_PAINT = 0x000F
WM_CLOSE = 0x0010
WM_ERASEBKGND = 0x0014
WM_GETMINMAXINFO = 0x0024
WM_NCCALCSIZE = 0x0083
WM_NCHITTEST = 0x0084
WM_NCLBUTTONDOWN = 0x00A1
WM_TIMER = 0x0113
WM_EXITSIZEMOVE = 0x0232
WM_APP = 0x8000

TIMER_PARENT_WATCHDOG = 1
SYNCHRONIZE = 0x00100000
WAIT_OBJECT_0 = 0x00000000
WAIT_TIMEOUT = 0x00000102

WM_HEARSHAPE_PIN = WM_APP + 1
WM_HEARSHAPE_CLICKTHROUGH = WM_APP + 2
WM_HEARSHAPE_RESIZE = WM_APP + 3
WM_HEARSHAPE_MOVE = WM_APP + 4
WM_HEARSHAPE_REPOSITION = WM_APP + 5
WM_HEARSHAPE_RESIZE_EDGE = WM_APP + 6
WM_HEARSHAPE_BORDER = WM_APP + 7
WM_HEARSHAPE_SNAP = WM_APP + 8

HTCLIENT = 1
HTCAPTION = 2
HTLEFT = 10
HTRIGHT = 11
HTTOP = 12
HTTOPLEFT = 13
HTTOPRIGHT = 14
HTBOTTOM = 15
HTBOTTOMLEFT = 16
HTBOTTOMRIGHT = 17
RESIZE_HT_CODES = frozenset({
    HTLEFT, HTRIGHT, HTTOP, HTTOPLEFT, HTTOPRIGHT, HTBOTTOM, HTBOTTOMLEFT, HTBOTTOMRIGHT,
})

COINIT_APARTMENTTHREADED = 0x2


class GUID(Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_string(cls, text: str) -> "GUID":
        clean = text.strip("{}")
        parts = clean.split("-")
        d1 = int(parts[0], 16)
        d2 = int(parts[1], 16)
        d3 = int(parts[2], 16)
        tail = bytes.fromhex(parts[3] + parts[4])
        return cls(d1, d2, d3, (ctypes.c_ubyte * 8)(*tail))


class MARGINS(Structure):
    _fields_ = [("cxLeftWidth", c_int), ("cxRightWidth", c_int), ("cyTopHeight", c_int), ("cyBottomHeight", c_int)]


class DWM_BLURBEHIND(Structure):
    _fields_ = [
        ("dwFlags", wintypes.DWORD),
        ("fEnable", wintypes.BOOL),
        ("hRgnBlur", wintypes.HRGN),
        ("fTransitionOnMaximized", wintypes.BOOL),
    ]


class PAINTSTRUCT(Structure):
    _fields_ = [
        ("hdc", wintypes.HDC),
        ("fErase", wintypes.BOOL),
        ("rcPaint", wintypes.RECT),
        ("fRestore", wintypes.BOOL),
        ("fIncUpdate", wintypes.BOOL),
        ("rgbReserved", ctypes.c_ubyte * 32),
    ]


class COREWEBVIEW2_COLOR(Structure):
    _fields_ = [("A", ctypes.c_ubyte), ("R", ctypes.c_ubyte), ("G", ctypes.c_ubyte), ("B", ctypes.c_ubyte)]


class WNDCLASSEXW(Structure):
    _fields_ = [
        ("cbSize", c_uint),
        ("style", c_uint),
        ("lpfnWndProc", c_void_p),
        ("cbClsExtra", c_int),
        ("cbWndExtra", c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", c_wchar_p),
        ("lpszClassName", c_wchar_p),
        ("hIconSm", wintypes.HICON),
    ]


class MONITORINFO(Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


class MINMAXINFO(Structure):
    _fields_ = [
        ("ptReserved", wintypes.POINT),
        ("ptMaxSize", wintypes.POINT),
        ("ptMaxPosition", wintypes.POINT),
        ("ptMinTrackSize", wintypes.POINT),
        ("ptMaxTrackSize", wintypes.POINT),
    ]


# COM IIDs
IID_ICoreWebView2Controller2 = GUID.from_string("C979903E-D4CA-4228-92EB-47EE3FA96EAB")

# COM callback handler vtable (IUnknown + Invoke)
QI_PROTO = WINFUNCTYPE(ctypes.c_long, c_void_p, POINTER(GUID), POINTER(c_void_p))
ADDREF_PROTO = WINFUNCTYPE(c_ulong, c_void_p)
RELEASE_PROTO = WINFUNCTYPE(c_ulong, c_void_p)
INVOKE_PROTO = WINFUNCTYPE(ctypes.c_long, c_void_p, ctypes.c_long, c_void_p)


class _HandlerVTable(Structure):
    _fields_ = [
        ("QueryInterface", QI_PROTO),
        ("AddRef", ADDREF_PROTO),
        ("Release", RELEASE_PROTO),
        ("Invoke", INVOKE_PROTO),
    ]


class _HandlerObj(Structure):
    _fields_ = [("lpVtbl", POINTER(_HandlerVTable))]


def _make_com_handler(invoke_fn):
    refs = {"count": 1}

    @QI_PROTO
    def qi(this, _riid, out_ptr):
        if out_ptr:
            out_ptr[0] = this
            refs["count"] += 1
            return 0
        return -2147467261  # E_POINTER

    @ADDREF_PROTO
    def addref(_this):
        refs["count"] += 1
        return refs["count"]

    @RELEASE_PROTO
    def release(_this):
        refs["count"] = max(0, refs["count"] - 1)
        return refs["count"]

    @INVOKE_PROTO
    def invoke(_this, hr, obj):
        try:
            invoke_fn(hr, obj)
        except Exception:
            pass
        return 0

    vtable = _HandlerVTable(qi, addref, release, invoke)
    obj = _HandlerObj(ctypes.pointer(vtable))
    # Return strong references so Python GC never collects the vtable or callbacks
    return obj, vtable, (qi, addref, release, invoke)


def _vcall(com_ptr: int, index: int, restype, argtypes, *args):
    vtbl_ptr = ctypes.cast(com_ptr, POINTER(POINTER(c_void_p))).contents
    fn_addr = vtbl_ptr[index]
    fn = WINFUNCTYPE(restype, c_void_p, *argtypes)(fn_addr)
    return fn(com_ptr, *args)


# A browser started with a profile of its own fetches components and reports back unasked: measured on a
# fresh Edge profile, 454 MB in five minutes without these switches and 32 MB with them. HearShape shows
# a local page only, in Local-Only mode too, so its windows must not go online by themselves.
QUIET_NETWORK_ARGS = (
    "--disable-component-update",
    "--disable-background-networking",
    "--disable-sync",
    "--disable-domain-reliability",
    "--no-default-browser-check",
)


def find_webview2_dll() -> Path | None:
    """Locate the installed Windows EdgeWebView2 EmbeddedBrowserWebView.dll."""
    arch = "x64" if sizeof(c_void_p) == 8 else "x86"
    roots = [
        os.getenv("ProgramFiles(x86)"),
        os.getenv("ProgramFiles"),
        os.getenv("LOCALAPPDATA"),
    ]
    candidates: list[Path] = []
    for root in roots:
        if not root:
            continue
        pattern = str(Path(root) / "Microsoft" / "EdgeWebView" / "Application" / "*" / "EBWebView" / arch / "EmbeddedBrowserWebView.dll")
        for match in glob.glob(pattern):
            candidates.append(Path(match))
    if not candidates:
        return None
    candidates.sort(key=lambda p: p.parent.parent.parent.name)
    return candidates[-1]


def _get_monitor_work_rects(user32) -> list[tuple[int, int, int, int]]:
    rects: list[tuple[int, int, int, int]] = []
    cb_type = WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, POINTER(wintypes.RECT), wintypes.LPARAM)

    @cb_type
    def _enum(hmon, _hdc, _lprect, _lparam):
        info = MONITORINFO(cbSize=sizeof(MONITORINFO))
        if user32.GetMonitorInfoW(hmon, byref(info)):
            r = info.rcWork
            rects.append((r.left, r.top, r.right, r.bottom))
        return True

    user32.EnumDisplayMonitors(None, None, _enum, 0)
    return rects or [(0, 0, 1920, 1080)]


def _snap_rect_to_work(x: int, y: int, w: int, h: int, work: tuple[int, int, int, int], margin: int = 24) -> tuple[int, int]:
    left, top, right, bottom = work
    nx = max(left, min(x, max(left, right - w)))
    ny = max(top, min(y, max(top, bottom - h)))
    if abs(nx - left) <= margin:
        nx = left + 12
    elif abs((nx + w) - right) <= margin:
        nx = right - w - 12
    if abs(ny - top) <= margin:
        ny = top + 12
    elif abs((ny + h) - bottom) <= margin:
        ny = bottom - h - 12
    return nx, ny


def is_parent_process_exited(parent_handle: int, kernel32) -> bool:
    """Return True if the monitored parent server process handle has terminated."""
    if not parent_handle:
        return False
    res = kernel32.WaitForSingleObject(parent_handle, 0)
    return res != WAIT_TIMEOUT


def run_host(args: argparse.Namespace) -> int:
    dll_path = find_webview2_dll()
    if dll_path is None:
        return 2

    # Ensure WebView2 initializes with transparent alpha=0 from the very first frame (no white flash)
    os.environ["WEBVIEW2_DEFAULT_BACKGROUND_COLOR"] = "00000000"
    os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = " ".join(
        (os.environ.get("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", ""), *QUIET_NETWORK_ARGS)
    ).strip()

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ole32 = ctypes.WinDLL("ole32", use_last_error=True)
    dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)

    # Enable per-monitor DPI awareness so bounds and coordinates stay crisp on scaled displays
    try:
        user32.SetProcessDpiAwarenessContext(c_void_p(-4))  # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
    except Exception:
        pass

    ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED)

    user32.DefWindowProcW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    user32.DefWindowProcW.restype = ctypes.c_ssize_t
    user32.GetClientRect.argtypes = (wintypes.HWND, POINTER(wintypes.RECT))
    user32.GetWindowRect.argtypes = (wintypes.HWND, POINTER(wintypes.RECT))
    user32.SetWindowPos.argtypes = (wintypes.HWND, wintypes.HWND, c_int, c_int, c_int, c_int, c_uint)
    user32.GetWindowLongW.argtypes = (wintypes.HWND, c_int)
    user32.SetWindowLongW.argtypes = (wintypes.HWND, c_int, c_long)
    user32.MonitorFromWindow.argtypes = (wintypes.HWND, wintypes.DWORD)
    user32.MonitorFromWindow.restype = wintypes.HMONITOR
    user32.GetMonitorInfoW.argtypes = (wintypes.HMONITOR, POINTER(MONITORINFO))
    user32.GetCursorPos.argtypes = (POINTER(wintypes.POINT),)
    user32.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    user32.ReleaseCapture.argtypes = ()
    user32.SetTimer.argtypes = (wintypes.HWND, c_size_t, wintypes.UINT, c_void_p)
    user32.KillTimer.argtypes = (wintypes.HWND, c_size_t)
    user32.BeginPaint.argtypes = (wintypes.HWND, POINTER(PAINTSTRUCT))
    user32.BeginPaint.restype = wintypes.HDC
    user32.EndPaint.argtypes = (wintypes.HWND, POINTER(PAINTSTRUCT))
    gdi32.CreateRectRgn.argtypes = (c_int, c_int, c_int, c_int)
    gdi32.CreateRectRgn.restype = wintypes.HRGN
    gdi32.DeleteObject.argtypes = (wintypes.HGDIOBJ,)
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    dwmapi.DwmExtendFrameIntoClientArea.argtypes = (wintypes.HWND, POINTER(MARGINS))
    dwmapi.DwmEnableBlurBehindWindow.argtypes = (wintypes.HWND, POINTER(DWM_BLURBEHIND))
    dwmapi.DwmSetWindowAttribute.argtypes = (wintypes.HWND, wintypes.DWORD, c_void_p, wintypes.DWORD)

    parent_pid = int(getattr(args, "parent_pid", 0) or 0)
    parent_handle = kernel32.OpenProcess(SYNCHRONIZE, False, parent_pid) if parent_pid > 0 else None
    if parent_pid > 0 and not parent_handle:
        # Parent server already exited before the host finished starting
        ole32.CoUninitialize()
        return 0

    state_path = Path(args.state_file) if args.state_file else None
    state = {
        "controller": 0,
        "webview": 0,
        "hwnd": 0,
        "pinned": bool(args.pinned),
        "click_through": bool(args.click_through),
        "show_border": bool(getattr(args, "show_border", False)),
        "snap": bool(getattr(args, "snap", True)),
        "keepalive": [],
    }

    def persist_geometry(hwnd: int) -> None:
        if state_path is None:
            return
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, byref(rect)):
            return
        w = max(140, rect.right - rect.left)
        h = max(140, rect.bottom - rect.top)
        x, y = rect.left, rect.top
        mon = user32.MonitorFromWindow(hwnd, 2)
        minfo = MONITORINFO(cbSize=sizeof(MONITORINFO))
        mon_rect = None
        if user32.GetMonitorInfoW(mon, byref(minfo)):
            r = minfo.rcWork
            mon_rect = [r.left, r.top, r.right, r.bottom]
            if state["snap"]:
                nx, ny = _snap_rect_to_work(x, y, w, h, (r.left, r.top, r.right, r.bottom))
                if (nx, ny) != (x, y):
                    x, y = nx, ny
                    user32.SetWindowPos(hwnd, None, x, y, 0, 0, SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE)
        payload = {
            "x": int(x),
            "y": int(y),
            "width": int(w),
            "height": int(h),
            "monitor": mon_rect,
            "pinned": bool(state["pinned"]),
            "clickThrough": bool(state["click_through"]),
        }
        try:
            state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload), encoding="utf-8")
            tmp.replace(state_path)
        except OSError:
            pass

    def sync_bounds(hwnd: int) -> None:
        ctrl = state["controller"]
        if not ctrl:
            return
        rc = wintypes.RECT()
        if user32.GetClientRect(hwnd, byref(rc)):
            # ICoreWebView2Controller::put_Bounds is vtable slot 6
            _vcall(ctrl, 6, ctypes.c_long, (wintypes.RECT,), rc)

    def apply_border_attr(hwnd: int) -> None:
        try:
            # DWMWA_COLOR_NONE (0xFFFFFFFE) completely removes the Win11 1px grey WS_THICKFRAME border
            # while keeping full native edge/corner resizing!
            border_col = c_uint32(DWMWA_COLOR_DEFAULT if state["show_border"] else DWMWA_COLOR_NONE)
            dwmapi.DwmSetWindowAttribute(hwnd, DWMWA_BORDER_COLOR, byref(border_col), sizeof(border_col))
        except Exception:
            pass

    def apply_ex_style(hwnd: int) -> None:
        ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        if state["click_through"] and state["pinned"]:
            ex |= WS_EX_LAYERED | WS_EX_TRANSPARENT
        else:
            ex &= ~WS_EX_TRANSPARENT
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex)
        z_order = wintypes.HWND(HWND_TOPMOST if state["pinned"] else HWND_NOTOPMOST)
        user32.SetWindowPos(hwnd, z_order, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED)

    WNDPROC = WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    @WNDPROC
    def wnd_proc(hwnd, msg, wparam, lparam):
        if msg == WM_ERASEBKGND:
            return 1
        if msg == WM_PAINT:
            ps = PAINTSTRUCT()
            user32.BeginPaint(hwnd, byref(ps))
            user32.EndPaint(hwnd, byref(ps))
            return 0
        if msg == WM_NCCALCSIZE and wparam:
            # Remove the default WS_THICKFRAME non-client border so the window stays 100% frameless and transparent
            return 0
        if msg == WM_GETMINMAXINFO and lparam:
            mmi = cast(lparam, POINTER(MINMAXINFO)).contents
            mmi.ptMinTrackSize.x = 140
            mmi.ptMinTrackSize.y = 140
            mmi.ptMaxTrackSize.x = 1280
            mmi.ptMaxTrackSize.y = 1280
            return 0
        if msg == WM_SIZE:
            sync_bounds(hwnd)
            return 0
        if msg == WM_EXITSIZEMOVE:
            persist_geometry(hwnd)
            return 0
        if msg == WM_NCHITTEST:
            if state["click_through"] and state["pinned"]:
                return -1  # HTTRANSPARENT
            rc = wintypes.RECT()
            user32.GetWindowRect(hwnd, byref(rc))
            px = ctypes.c_short(lparam & 0xFFFF).value
            py = ctypes.c_short((lparam >> 16) & 0xFFFF).value
            border = 8
            left = px < rc.left + border
            right = px >= rc.right - border
            top = py < rc.top + border
            bottom = py >= rc.bottom - border
            if top and left:
                return HTTOPLEFT
            if top and right:
                return HTTOPRIGHT
            if bottom and left:
                return HTBOTTOMLEFT
            if bottom and right:
                return HTBOTTOMRIGHT
            if left:
                return HTLEFT
            if right:
                return HTRIGHT
            if top:
                return HTTOP
            if bottom:
                return HTBOTTOM
            return HTCLIENT
        if msg == WM_HEARSHAPE_BORDER:
            state["show_border"] = bool(wparam)
            apply_border_attr(hwnd)
            return 0
        if msg == WM_HEARSHAPE_SNAP:
            state["snap"] = bool(wparam)
            return 0
        if msg == WM_HEARSHAPE_PIN:
            state["pinned"] = bool(wparam)
            if not state["pinned"]:
                state["click_through"] = False
            apply_ex_style(hwnd)
            persist_geometry(hwnd)
            return 0
        if msg == WM_HEARSHAPE_CLICKTHROUGH:
            state["click_through"] = bool(wparam) and state["pinned"]
            apply_ex_style(hwnd)
            persist_geometry(hwnd)
            return 0
        if msg == WM_HEARSHAPE_RESIZE:
            nw = max(140, int(wparam))
            nh = max(140, int(lparam))
            rc = wintypes.RECT()
            user32.GetWindowRect(hwnd, byref(rc))
            # Keep bottom-right anchor steady when shrinking/expanding
            nx = rc.right - nw
            ny = rc.bottom - nh
            user32.SetWindowPos(hwnd, None, nx, ny, nw, nh, SWP_NOZORDER | SWP_NOACTIVATE)
            sync_bounds(hwnd)
            persist_geometry(hwnd)
            return 0
        if msg == WM_HEARSHAPE_REPOSITION:
            nx = ctypes.c_short(wparam & 0xFFFF).value
            ny = ctypes.c_short(lparam & 0xFFFF).value
            user32.SetWindowPos(hwnd, None, nx, ny, 0, 0, SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE)
            persist_geometry(hwnd)
            return 0
        if msg == WM_HEARSHAPE_MOVE:
            if not (state["click_through"] and state["pinned"]):
                pt = wintypes.POINT()
                if user32.GetCursorPos(byref(pt)):
                    user32.ReleaseCapture()
                    loc = (pt.x & 0xFFFF) | ((pt.y & 0xFFFF) << 16)
                    user32.PostMessageW(hwnd, WM_NCLBUTTONDOWN, HTCAPTION, loc)
            return 0
        if msg == WM_HEARSHAPE_RESIZE_EDGE:
            if not (state["click_through"] and state["pinned"]):
                ht = int(wparam)
                if ht in RESIZE_HT_CODES:
                    pt = wintypes.POINT()
                    if user32.GetCursorPos(byref(pt)):
                        user32.ReleaseCapture()
                        loc = (pt.x & 0xFFFF) | ((pt.y & 0xFFFF) << 16)
                        user32.PostMessageW(hwnd, WM_NCLBUTTONDOWN, ht, loc)
            return 0
        if msg == WM_TIMER and wparam == TIMER_PARENT_WATCHDOG:
            if parent_handle and is_parent_process_exited(parent_handle, kernel32):
                user32.KillTimer(hwnd, TIMER_PARENT_WATCHDOG)
                user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            return 0
        if msg == WM_CLOSE:
            if parent_handle:
                user32.KillTimer(hwnd, TIMER_PARENT_WATCHDOG)
            persist_geometry(hwnd)
            ctrl = state["controller"]
            if ctrl:
                try:
                    # ICoreWebView2Controller::Close is vtable slot 24
                    _vcall(ctrl, 24, ctypes.c_long, ())
                except Exception:
                    pass
                state["controller"] = 0
            user32.DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    hinst = kernel32.GetModuleHandleW(None)
    cls_name = f"HearShapeWidget_{os.getpid()}"
    wc = WNDCLASSEXW()
    wc.cbSize = sizeof(WNDCLASSEXW)
    wc.lpfnWndProc = cast(wnd_proc, c_void_p)
    wc.hInstance = hinst
    wc.hCursor = user32.LoadCursorW(None, 32512)  # IDC_ARROW
    wc.lpszClassName = cls_name
    if not user32.RegisterClassExW(byref(wc)):
        return 3

    ex_style = WS_EX_TOOLWINDOW | WS_EX_NOREDIRECTIONBITMAP | (WS_EX_TOPMOST if state["pinned"] else 0)
    if state["click_through"] and state["pinned"]:
        ex_style |= WS_EX_LAYERED | WS_EX_TRANSPARENT

    hwnd = user32.CreateWindowExW(
        ex_style,
        cls_name,
        "HearShape",  # the title the app waits for is set once WebView2 is running
        WS_POPUP | WS_THICKFRAME | WS_CLIPCHILDREN | WS_VISIBLE,
        int(args.x),
        int(args.y),
        int(args.width),
        int(args.height),
        None,
        None,
        hinst,
        None,
    )
    if not hwnd:
        return 4
    state["hwnd"] = hwnd

    # True per-pixel desktop transparency:
    # 1. WS_EX_NOREDIRECTIONBITMAP removes the opaque white GDI redirection bitmap behind WebView2.
    # 2. DwmEnableBlurBehindWindow with an empty HRGN + DwmExtendFrameIntoClientArea(-1) enables clean DWM alpha compositing.
    # 3. Disable Win11 DWM shadow/rounding chrome on the invisible container so only the orb/card renders.
    margins = MARGINS(-1, -1, -1, -1)
    dwmapi.DwmExtendFrameIntoClientArea(hwnd, byref(margins))
    rgn = gdi32.CreateRectRgn(0, 0, -1, -1)
    if rgn:
        bb = DWM_BLURBEHIND(DWM_BB_ENABLE | DWM_BB_BLURREGION, True, rgn, False)
        dwmapi.DwmEnableBlurBehindWindow(hwnd, byref(bb))
        gdi32.DeleteObject(rgn)
    try:
        dark = c_int(1)
        dwmapi.DwmSetWindowAttribute(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, byref(dark), sizeof(dark))
        no_round = c_int(DWMWCP_DONOTROUND)
        dwmapi.DwmSetWindowAttribute(hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, byref(no_round), sizeof(no_round))
    except Exception:
        pass
    apply_border_attr(hwnd)
    if parent_handle:
        user32.SetTimer(hwnd, TIMER_PARENT_WATCHDOG, 400, None)
    user32.ShowWindow(hwnd, 5)
    user32.UpdateWindow(hwnd)

    # Boot EmbeddedBrowserWebView2
    wv_dll = ctypes.WinDLL(str(dll_path))
    create_env = wv_dll.CreateWebViewEnvironmentWithOptionsInternal
    create_env.argtypes = (wintypes.BOOL, c_int, c_wchar_p, c_void_p, c_void_p)
    create_env.restype = ctypes.c_long

    def on_controller_created(hr: int, ctrl_ptr: int):
        if hr != 0 or not ctrl_ptr:
            user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            return
        # AddRef controller to keep it alive for window lifetime (slot 1)
        _vcall(ctrl_ptr, 1, c_ulong, ())
        state["controller"] = ctrl_ptr
        user32.SetWindowTextW(wintypes.HWND(hwnd), args.title or "HearShape")

        # Set transparent background via ICoreWebView2Controller2::put_DefaultBackgroundColor (slot 27)
        # Slots 0..25 are IUnknown + ICoreWebView2Controller (25=get_CoreWebView2); 26=get_DefaultBackgroundColor, 27=put_DefaultBackgroundColor.
        ctrl2 = c_void_p(0)
        qhr = _vcall(ctrl_ptr, 0, ctypes.c_long, (POINTER(GUID), POINTER(c_void_p)), byref(IID_ICoreWebView2Controller2), byref(ctrl2))
        if qhr == 0 and ctrl2.value:
            _vcall(ctrl2.value, 27, ctypes.c_long, (c_uint32,), 0)
            _vcall(ctrl2.value, 2, c_ulong, ())  # Release ctrl2

        sync_bounds(hwnd)
        # put_IsVisible(True) -> slot 4
        _vcall(ctrl_ptr, 4, ctypes.c_long, (wintypes.BOOL,), True)

        wv = c_void_p(0)
        ghr = _vcall(ctrl_ptr, 25, ctypes.c_long, (POINTER(c_void_p),), byref(wv))
        if ghr == 0 and wv.value:
            state["webview"] = wv.value
            # ICoreWebView2::Navigate is slot 5
            _vcall(wv.value, 5, ctypes.c_long, (c_wchar_p,), args.url)

    def on_env_created(hr: int, env_ptr: int):
        if hr != 0 or not env_ptr:
            user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            return
        handler_bundle = _make_com_handler(on_controller_created)
        state["keepalive"].append(handler_bundle)
        # ICoreWebView2Environment::CreateCoreWebView2Controller is slot 3
        _vcall(env_ptr, 3, ctypes.c_long, (wintypes.HWND, c_void_p), hwnd, byref(handler_bundle[0]))

    env_bundle = _make_com_handler(on_env_created)
    state["keepalive"].append(env_bundle)
    hr = create_env(True, 0, args.user_data_dir or "", None, byref(env_bundle[0]))
    if hr != 0:
        user32.DestroyWindow(hwnd)
        return 5

    msg = wintypes.MSG()
    while user32.GetMessageW(byref(msg), None, 0, 0) > 0:
        user32.TranslateMessage(byref(msg))
        user32.DispatchMessageW(byref(msg))

    if parent_handle:
        kernel32.CloseHandle(parent_handle)
    ole32.CoUninitialize()
    return 0


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="HearShape frameless transparent WebView2 widget host")
    parser.add_argument("--url", required=True)
    parser.add_argument("--title", default="HearShape")
    parser.add_argument("--x", type=int, default=100)
    parser.add_argument("--y", type=int, default=100)
    parser.add_argument("--width", type=int, default=260)
    parser.add_argument("--height", type=int, default=260)
    parser.add_argument("--pinned", action="store_true")
    parser.add_argument("--click-through", action="store_true")
    parser.add_argument("--show-border", action="store_true")
    parser.add_argument("--snap", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--user-data-dir", default="")
    parser.add_argument("--state-file", default="")
    parser.add_argument("--parent-pid", type=int, default=0)
    return parser


def main(argv: list[str] | None = None) -> int:
    return run_host(build_arg_parser().parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
