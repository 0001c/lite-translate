"""Pure ctypes Win32 background engine: tray icon, global hotkeys, Double-Ctrl+C, selection capture, and multi-monitor helpers."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import struct
import threading
import time
import zlib
from pathlib import Path
from typing import Callable

from .config import ConfigManager, get_data_dir
from .startup import is_auto_start_enabled

# 64-bit safe types
LRESULT = ctypes.c_ssize_t
WPARAM = ctypes.c_size_t
LPARAM = ctypes.c_ssize_t
ULONG_PTR = ctypes.c_size_t

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
shell32 = ctypes.windll.shell32

# Constants
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_COMMAND = 0x0111
WM_HOTKEY = 0x0312
WM_CLIPBOARDUPDATE = 0x031D
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205
WM_CONTEXTMENU = 0x007B
WM_APP = 0x8000
WM_TRAYICON = WM_APP + 1
WM_RELOAD_HOTKEYS = WM_APP + 2
WM_UPDATE_TIP = WM_APP + 3

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

HOTKEY_ID_TRANSLATE = 101
HOTKEY_ID_OCR = 102
HOTKEY_ID_INPUT = 103

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002

VK_CONTROL = 0x11
VK_SHIFT = 0x10
VK_MENU = 0x12  # Alt
VK_LWIN = 0x5B
VK_RWIN = 0x5C

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004

MF_STRING = 0x00000000
MF_SEPARATOR = 0x00000800
MF_CHECKED = 0x00000008
MF_POPUP = 0x00000010
TPM_LEFTALIGN = 0x0000
TPM_BOTTOMALIGN = 0x0020
TPM_RIGHTBUTTON = 0x0002

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010
LR_DEFAULTSIZE = 0x0040
IDI_APPLICATION = 32512

MONITOR_DEFAULTTONEAREST = 2
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

ERROR_ALREADY_EXISTS = 183

# Tray menu command IDs
CMD_QUICK_INPUT = 1001
CMD_OCR = 1002
CMD_CLIPBOARD = 1003
CMD_ENG_BING = 1010
CMD_ENG_GOOGLE = 1011
CMD_ENG_MYMEMORY = 1012
CMD_ENG_AI = 1013
CMD_TOGGLE_DOUBLE_COPY = 1020
CMD_TOGGLE_AUTO_START = 1021
CMD_SETTINGS = 1030
CMD_EXIT = 1099

# Win32 Structures
WNDPROCTYPE = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, WPARAM, LPARAM)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.UINT),
        ("style", wt.UINT),
        ("lpfnWndProc", WNDPROCTYPE),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wt.HINSTANCE),
        ("hIcon", wt.HICON),
        ("hCursor", wt.HANDLE),
        ("hbrBackground", wt.HBRUSH),
        ("lpszMenuName", wt.LPCWSTR),
        ("lpszClassName", wt.LPCWSTR),
        ("hIconSm", wt.HICON),
    ]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("hWnd", wt.HWND),
        ("uID", wt.UINT),
        ("uFlags", wt.UINT),
        ("uCallbackMessage", wt.UINT),
        ("hIcon", wt.HICON),
        ("szTip", wt.WCHAR * 128),
        ("dwState", wt.DWORD),
        ("dwStateMask", wt.DWORD),
        ("szInfo", wt.WCHAR * 256),
        ("uTimeoutOrVersion", wt.UINT),
        ("szInfoTitle", wt.WCHAR * 64),
        ("dwInfoFlags", wt.DWORD),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wt.WORD),
        ("wScan", wt.WORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wt.LONG),
        ("dy", wt.LONG),
        ("mouseData", wt.DWORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wt.DWORD),
        ("wParamL", wt.WORD),
        ("wParamH", wt.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("ki", KEYBDINPUT),
        ("mi", MOUSEINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _anonymous_ = ("_union",)
    _fields_ = [
        ("type", wt.DWORD),
        ("_union", _INPUT_UNION),
    ]


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("rcMonitor", wt.RECT),
        ("rcWork", wt.RECT),
        ("dwFlags", wt.DWORD),
    ]


# Configure critical Win32 signatures for 64-bit safety
user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, WPARAM, LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
user32.RegisterClassExW.restype = wt.ATOM
user32.CreateWindowExW.argtypes = [
    wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID,
]
user32.CreateWindowExW.restype = wt.HWND
user32.DestroyWindow.argtypes = [wt.HWND]
user32.DestroyWindow.restype = wt.BOOL
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, WPARAM, LPARAM]
user32.PostMessageW.restype = wt.BOOL
user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
user32.GetMessageW.restype = wt.BOOL
user32.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
user32.DispatchMessageW.restype = LRESULT
user32.RegisterHotKey.argtypes = [wt.HWND, ctypes.c_int, wt.UINT, wt.UINT]
user32.RegisterHotKey.restype = wt.BOOL
user32.UnregisterHotKey.argtypes = [wt.HWND, ctypes.c_int]
user32.UnregisterHotKey.restype = wt.BOOL
user32.AddClipboardFormatListener.argtypes = [wt.HWND]
user32.AddClipboardFormatListener.restype = wt.BOOL
user32.RemoveClipboardFormatListener.argtypes = [wt.HWND]
user32.RemoveClipboardFormatListener.restype = wt.BOOL
user32.CreatePopupMenu.restype = wt.HMENU
user32.DestroyMenu.argtypes = [wt.HMENU]
user32.AppendMenuW.argtypes = [wt.HMENU, wt.UINT, WPARAM, wt.LPCWSTR]
user32.TrackPopupMenu.argtypes = [wt.HMENU, wt.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND, wt.LPVOID]
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.LoadIconW.argtypes = [wt.HINSTANCE, wt.LPCWSTR]
user32.LoadIconW.restype = wt.HICON
user32.LoadImageW.argtypes = [wt.HINSTANCE, wt.LPCWSTR, wt.UINT, ctypes.c_int, ctypes.c_int, wt.UINT]
user32.LoadImageW.restype = wt.HANDLE
user32.DestroyIcon.argtypes = [wt.HICON]
user32.RegisterWindowMessageW.argtypes = [wt.LPCWSTR]
user32.RegisterWindowMessageW.restype = wt.UINT
user32.SendInput.argtypes = [wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wt.UINT
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.GetClipboardSequenceNumber.restype = wt.DWORD
user32.OpenClipboard.argtypes = [wt.HWND]
user32.OpenClipboard.restype = wt.BOOL
user32.CloseClipboard.restype = wt.BOOL
user32.EmptyClipboard.restype = wt.BOOL
user32.GetClipboardData.argtypes = [wt.UINT]
user32.GetClipboardData.restype = wt.HANDLE
user32.SetClipboardData.argtypes = [wt.UINT, wt.HANDLE]
user32.SetClipboardData.restype = wt.HANDLE
user32.IsClipboardFormatAvailable.argtypes = [wt.UINT]
user32.IsClipboardFormatAvailable.restype = wt.BOOL
user32.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
user32.GetCursorPos.restype = wt.BOOL
user32.MonitorFromPoint.argtypes = [wt.POINT, wt.DWORD]
user32.MonitorFromPoint.restype = wt.HMONITOR
user32.GetMonitorInfoW.argtypes = [wt.HMONITOR, ctypes.POINTER(MONITORINFO)]
user32.GetMonitorInfoW.restype = wt.BOOL
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int

shell32.Shell_NotifyIconW.argtypes = [wt.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
shell32.Shell_NotifyIconW.restype = wt.BOOL

kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
kernel32.GetModuleHandleW.restype = wt.HMODULE
kernel32.GlobalLock.argtypes = [wt.HGLOBAL]
kernel32.GlobalLock.restype = wt.LPVOID
kernel32.GlobalUnlock.argtypes = [wt.HGLOBAL]
kernel32.GlobalUnlock.restype = wt.BOOL
kernel32.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wt.HGLOBAL
kernel32.CreateMutexW.argtypes = [wt.LPVOID, wt.BOOL, wt.LPCWSTR]
kernel32.CreateMutexW.restype = wt.HANDLE
kernel32.GetLastError.restype = wt.DWORD
kernel32.GetCurrentProcess.restype = wt.HANDLE
kernel32.SetProcessWorkingSetSize.argtypes = [wt.HANDLE, ctypes.c_size_t, ctypes.c_size_t]
kernel32.SetProcessWorkingSetSize.restype = wt.BOOL


def enable_dpi_awareness() -> None:
    """Enable Per-Monitor V2 DPI awareness for crisp UI and accurate screenshots."""
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


def trim_working_set() -> None:
    """Ask Windows to trim unused memory pages from working set."""
    try:
        hproc = kernel32.GetCurrentProcess()
        max_sz = ctypes.c_size_t(-1).value
        kernel32.SetProcessWorkingSetSize(hproc, max_sz, max_sz)
    except Exception:
        pass


def acquire_single_instance_mutex(
    name: str = "Local\\LiteTranslate_SingleInstance_v1",
) -> int | None:
    """Return mutex handle if this is the sole instance, else None."""
    handle = kernel32.CreateMutexW(None, False, name)
    if not handle:
        return None
    if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return None
    return handle


def get_cursor_pos() -> tuple[int, int]:
    pt = wt.POINT()
    if user32.GetCursorPos(ctypes.byref(pt)):
        return int(pt.x), int(pt.y)
    return 400, 300


def get_monitor_work_area(x: int, y: int) -> tuple[int, int, int, int]:
    """Return (left, top, right, bottom) work area for the monitor containing (x, y)."""
    pt = wt.POINT(x, y)
    hmon = user32.MonitorFromPoint(pt, MONITOR_DEFAULTTONEAREST)
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    if hmon and user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
        r = mi.rcWork
        return int(r.left), int(r.top), int(r.right), int(r.bottom)
    return 0, 0, 1920, 1040


def get_virtual_screen_rect() -> tuple[int, int, int, int]:
    """Return (left, top, width, height) spanning all monitors."""
    return (
        int(user32.GetSystemMetrics(SM_XVIRTUALSCREEN)),
        int(user32.GetSystemMetrics(SM_YVIRTUALSCREEN)),
        int(user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)),
        int(user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)),
    )


def get_clipboard_text() -> str | None:
    """Read Unicode text from Windows clipboard safely with brief retries."""
    if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
        return None
    for _ in range(6):
        if user32.OpenClipboard(None):
            try:
                handle = user32.GetClipboardData(CF_UNICODETEXT)
                if not handle:
                    return None
                ptr = kernel32.GlobalLock(handle)
                if not ptr:
                    return None
                try:
                    return ctypes.wstring_at(ptr)
                finally:
                    kernel32.GlobalUnlock(handle)
            finally:
                user32.CloseClipboard()
        time.sleep(0.015)
    return None


def set_clipboard_text(text: str) -> bool:
    """Write Unicode text to Windows clipboard safely."""
    data = (text + "\x00").encode("utf-16-le")
    for _ in range(6):
        if user32.OpenClipboard(None):
            try:
                user32.EmptyClipboard()
                hmem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
                if not hmem:
                    return False
                ptr = kernel32.GlobalLock(hmem)
                if not ptr:
                    return False
                try:
                    ctypes.memmove(ptr, data, len(data))
                finally:
                    kernel32.GlobalUnlock(hmem)
                if user32.SetClipboardData(CF_UNICODETEXT, hmem):
                    return True
            finally:
                user32.CloseClipboard()
        time.sleep(0.015)
    return False


def _send_key_event(vk: int, key_up: bool = False) -> INPUT:
    flags = KEYEVENTF_KEYUP if key_up else 0
    return INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=0))


def _release_held_modifiers() -> None:
    """Wait briefly or send key-up for Alt/Shift/Win so synthetic Ctrl+C works reliably."""
    deadline = time.monotonic() + 0.18
    while time.monotonic() < deadline:
        alt_down = bool(user32.GetAsyncKeyState(VK_MENU) & 0x8000)
        shift_down = bool(user32.GetAsyncKeyState(VK_SHIFT) & 0x8000)
        win_down = bool(
            (user32.GetAsyncKeyState(VK_LWIN) & 0x8000)
            or (user32.GetAsyncKeyState(VK_RWIN) & 0x8000)
        )
        if not (alt_down or shift_down or win_down):
            return
        time.sleep(0.015)
    # Explicitly send key-up for any still-held modifier
    ups = []
    for vk in (VK_MENU, VK_SHIFT, VK_LWIN, VK_RWIN):
        if user32.GetAsyncKeyState(vk) & 0x8000:
            ups.append(_send_key_event(vk, key_up=True))
    if ups:
        arr = (INPUT * len(ups))(*ups)
        user32.SendInput(len(ups), arr, ctypes.sizeof(INPUT))
        time.sleep(0.015)


def send_ctrl_c() -> None:
    events = (INPUT * 4)(
        _send_key_event(VK_CONTROL, False),
        _send_key_event(ord("C"), False),
        _send_key_event(ord("C"), True),
        _send_key_event(VK_CONTROL, True),
    )
    user32.SendInput(4, events, ctypes.sizeof(INPUT))


def capture_selected_text(
    restore_clipboard: bool = True,
    suppress_fn: Callable[[float], None] | None = None,
) -> tuple[str, bool]:
    """Send Ctrl+C to active window and return (captured_text, got_selection)."""
    _release_held_modifiers()

    old_text = get_clipboard_text() if restore_clipboard else None
    seq_before = user32.GetClipboardSequenceNumber()

    if suppress_fn:
        suppress_fn(0.8)

    send_ctrl_c()

    changed = False
    deadline = time.monotonic() + 0.28
    while time.monotonic() < deadline:
        if user32.GetClipboardSequenceNumber() != seq_before:
            changed = True
            break
        time.sleep(0.015)

    if not changed:
        return "", False

    # Small settle delay for slow apps (Electron/browsers)
    time.sleep(0.025)
    new_text = (get_clipboard_text() or "").strip()

    if restore_clipboard and old_text is not None:
        if suppress_fn:
            suppress_fn(0.6)
        set_clipboard_text(old_text)

    return new_text, bool(new_text)


_SPECIAL_VK: dict[str, int] = {
    "SPACE": 0x20,
    "TAB": 0x09,
    "ENTER": 0x0D,
    "RETURN": 0x0D,
    "ESC": 0x1B,
    "ESCAPE": 0x1B,
    "BACKSPACE": 0x08,
    "DELETE": 0x2E,
    "DEL": 0x2E,
    "INSERT": 0x2D,
    "INS": 0x2D,
    "HOME": 0x24,
    "END": 0x23,
    "PGUP": 0x21,
    "PGDN": 0x22,
    "UP": 0x26,
    "DOWN": 0x28,
    "LEFT": 0x25,
    "RIGHT": 0x27,
    "`": 0xC0,
    "TILDE": 0xC0,
    "-": 0xBD,
    "=": 0xBB,
    "[": 0xDB,
    "]": 0xDD,
    ";": 0xBA,
    "'": 0xDE,
    ",": 0xBC,
    ".": 0xBE,
    "/": 0xBF,
}


def parse_hotkey(hotkey_str: str) -> tuple[int, int] | None:
    """Parse strings like 'Alt+Q', 'Ctrl+Shift+T', 'F8' into (modifiers, vk)."""
    if not hotkey_str or not hotkey_str.strip():
        return None
    parts = [p.strip().upper() for p in hotkey_str.split("+") if p.strip()]
    if not parts:
        return None
    mods = MOD_NOREPEAT
    vk = 0
    for p in parts:
        if p in ("CTRL", "CONTROL"):
            mods |= MOD_CONTROL
        elif p == "ALT":
            mods |= MOD_ALT
        elif p == "SHIFT":
            mods |= MOD_SHIFT
        elif p in ("WIN", "SUPER", "META"):
            mods |= MOD_WIN
        elif len(p) == 1 and ("A" <= p <= "Z" or "0" <= p <= "9"):
            vk = ord(p)
        elif p.startswith("F") and p[1:].isdigit():
            n = int(p[1:])
            if 1 <= n <= 12:
                vk = 0x70 + (n - 1)
        elif p in _SPECIAL_VK:
            vk = _SPECIAL_VK[p]
        else:
            return None
    if vk == 0:
        return None
    return mods, vk


def _ensure_tray_icon_file() -> Path | None:
    """Generate a crisp 32x32 PNG-embedded ICO file in pure stdlib (zero deps)."""
    try:
        ico_path = get_data_dir() / "tray_icon.ico"
        if ico_path.exists() and ico_path.stat().st_size > 100:
            return ico_path

        w, h = 32, 32
        # Draw a sleek indigo rounded badge with a crisp white 'T' glyph
        rows = bytearray()
        for y in range(h):
            rows.append(0)  # PNG filter type None
            for x in range(w):
                # Rounded square mask (radius 7)
                dx = max(0, 7 - x, x - (w - 8))
                dy = max(0, 7 - y, y - (h - 8))
                dist2 = dx * dx + dy * dy
                if dist2 > 49:
                    rows.extend((0, 0, 0, 0))
                    continue

                # Gradient from indigo (#4F46E5) to cyan-blue (#0EA5E9)
                t = (x + y) / (w + h)
                r = int(79 * (1 - t) + 14 * t)
                g = int(70 * (1 - t) + 165 * t)
                b = int(229 * (1 - t) + 233 * t)
                a = 255

                # Crisp white 'T' + subtle accent bar for translation glyph
                in_top_bar = (7 <= y <= 10) and (7 <= x <= 24)
                in_stem = (10 <= y <= 25) and (14 <= x <= 17)
                in_dot = (22 <= y <= 25) and (21 <= x <= 24)
                if in_top_bar or in_stem:
                    r, g, b = 255, 255, 255
                elif in_dot:
                    r, g, b = 125, 249, 255  # bright cyan accent dot

                rows.extend((r, g, b, a))

        def _png_chunk(tag: bytes, data: bytes) -> bytes:
            return (
                struct.pack(">I", len(data))
                + tag
                + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
            )

        ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
        idat = zlib.compress(bytes(rows), 9)
        png_bytes = (
            b"\x89PNG\r\n\x1a\n"
            + _png_chunk(b"IHDR", ihdr)
            + _png_chunk(b"IDAT", idat)
            + _png_chunk(b"IEND", b"")
        )

        # ICO container wrapping PNG image (supported natively since Windows Vista)
        ico_header = struct.pack("<HHH", 0, 1, 1)
        ico_entry = struct.pack(
            "<BBBBHHII", w, h, 0, 0, 1, 32, len(png_bytes), 6 + 16
        )
        ico_path.write_bytes(ico_header + ico_entry + png_bytes)
        return ico_path
    except Exception:
        return None


# A single physical copy (Ctrl+C) can produce several WM_CLIPBOARDUPDATE
# notifications: Chromium/Edge write the clipboard in multiple passes (copying a
# URL in the address bar posts one notification when the clipboard is emptied
# and another after the last format is written, ~1 ms apart). Notifications that
# arrive closer than this gap belong to the same copy gesture and must never
# satisfy the "double copy" condition on their own. Kept below the 200 ms
# minimum configurable double-copy interval so a real fast double press still fires.
COPY_BURST_GAP_SEC = 0.15


class DoubleCopyDetector:
    """Decide when two distinct Ctrl+C copy gestures happened.

    Feed every WM_CLIPBOARDUPDATE with a monotonic timestamp and the current
    Ctrl key state; ``update()`` returns True exactly once when a second,
    separate copy arrives within ``interval_sec`` of the first one.
    """

    def __init__(self, burst_gap_sec: float = COPY_BURST_GAP_SEC) -> None:
        self.burst_gap_sec = max(0.0, float(burst_gap_sec))
        self._last_notify = 0.0
        self._first_copy = 0.0

    def reset(self) -> None:
        self._last_notify = 0.0
        self._first_copy = 0.0

    def update(self, now: float, ctrl_held: bool, interval_sec: float) -> bool:
        if not ctrl_held:
            # Notifications only count as a copy gesture while Ctrl is still
            # down; anything else disarms a pending first copy.
            self.reset()
            return False

        # Coalesce every notification of the same copy into one burst.
        if self._last_notify > 0.0 and (now - self._last_notify) < self.burst_gap_sec:
            self._last_notify = now
            return False
        self._last_notify = now

        if self._first_copy > 0.0 and (now - self._first_copy) <= interval_sec:
            # Consume the pair. Keep _last_notify so trailing notifications of
            # this second copy are absorbed by the burst window instead of
            # arming a phantom first copy for the next copy to pair with.
            self._first_copy = 0.0
            return True

        self._first_copy = now
        return False


class Win32BackgroundHost:
    """Zero-CPU event-driven Win32 host for system tray, hotkeys, and Double-Ctrl+C."""

    def __init__(
        self,
        config: ConfigManager,
        on_action: Callable[[str, dict], None],
    ) -> None:
        self.config = config
        self.on_action = on_action
        self._thread: threading.Thread | None = None
        self._hwnd: int | None = None
        self._hicon: int | None = None
        self._ready = threading.Event()
        self._wndproc_ref = None
        self._wm_taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")

        self._ignore_clip_until = 0.0
        self._double_copy = DoubleCopyDetector()
        self._last_copy_seq = 0
        self._registered_ids: set[int] = set()
        self._hotkey_errors: list[str] = []

    def suppress_clipboard_listener(self, duration_sec: float = 0.7) -> None:
        self._ignore_clip_until = max(
            self._ignore_clip_until, time.monotonic() + duration_sec
        )
        self._double_copy.reset()

    def start(self) -> list[str]:
        self._thread = threading.Thread(
            target=self._run_loop,
            daemon=True,
            name="LiteTranslate-Win32Host",
        )
        self._thread.start()
        self._ready.wait(timeout=3.0)
        return list(self._hotkey_errors)

    def reload_hotkeys(self) -> None:
        if self._hwnd:
            user32.PostMessageW(self._hwnd, WM_RELOAD_HOTKEYS, 0, 0)

    def stop(self) -> None:
        if self._hwnd:
            user32.PostMessageW(self._hwnd, WM_CLOSE, 0, 0)
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.5)

    def _run_loop(self) -> None:
        hinst = kernel32.GetModuleHandleW(None)
        class_name = f"LiteTranslateHost_{id(self)}"

        self._wndproc_ref = WNDPROCTYPE(self._wndproc)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinst
        wc.lpszClassName = class_name
        user32.RegisterClassExW(ctypes.byref(wc))

        self._hwnd = user32.CreateWindowExW(
            0, class_name, "LiteTranslateHost", 0,
            0, 0, 0, 0, None, None, hinst, None,
        )

        # Load custom tray icon
        ico_path = _ensure_tray_icon_file()
        if ico_path and ico_path.exists():
            self._hicon = user32.LoadImageW(
                None, str(ico_path), IMAGE_ICON, 32, 32, LR_LOADFROMFILE
            )
        if not self._hicon:
            self._hicon = user32.LoadIconW(None, ctypes.cast(IDI_APPLICATION, wt.LPCWSTR))

        self._add_tray_icon()
        self._register_all_hotkeys()
        user32.AddClipboardFormatListener(self._hwnd)
        self._ready.set()

        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

    def _add_tray_icon(self) -> None:
        if not self._hwnd:
            return
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = self._hicon or 0
        hk_tr = self.config.get("hotkeys", "translate", default="Alt+Q")
        hk_ocr = self.config.get("hotkeys", "screenshot_ocr", default="Alt+S")
        nid.szTip = f"LiteTranslate 轻译 | 翻译:{hk_tr} 截图:{hk_ocr}"[:127]
        shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))

    def _remove_tray_icon(self) -> None:
        if not self._hwnd:
            return
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = 1
        shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))

    def _unregister_all_hotkeys(self) -> None:
        if not self._hwnd:
            return
        for hid in list(self._registered_ids):
            user32.UnregisterHotKey(self._hwnd, hid)
        self._registered_ids.clear()

    def _register_all_hotkeys(self) -> None:
        self._unregister_all_hotkeys()
        self._hotkey_errors.clear()
        if not self._hwnd:
            return
        mapping = [
            (HOTKEY_ID_TRANSLATE, "translate", "划词翻译"),
            (HOTKEY_ID_OCR, "screenshot_ocr", "截图取词"),
            (HOTKEY_ID_INPUT, "quick_input", "快速输入"),
        ]
        for hid, key_name, label in mapping:
            hk_str = (self.config.get("hotkeys", key_name, default="") or "").strip()
            if not hk_str:
                continue
            parsed = parse_hotkey(hk_str)
            if not parsed:
                self._hotkey_errors.append(f"{label}快捷键格式无效: {hk_str}")
                continue
            mods, vk = parsed
            if user32.RegisterHotKey(self._hwnd, hid, mods, vk):
                self._registered_ids.add(hid)
            else:
                self._hotkey_errors.append(f"{label}快捷键已被占用: {hk_str}")

    def _show_tray_menu(self) -> None:
        hmenu = user32.CreatePopupMenu()
        if not hmenu:
            return
        try:
            hk_in = self.config.get("hotkeys", "quick_input", default="Alt+I")
            hk_ocr = self.config.get("hotkeys", "screenshot_ocr", default="Alt+S")
            cur_eng = self.config.get("engine", default="bing")
            dbl_on = bool(self.config.get("hotkeys", "double_copy_enabled", default=True))

            user32.AppendMenuW(hmenu, MF_STRING, CMD_QUICK_INPUT, f"快速输入翻译 ({hk_in})")
            user32.AppendMenuW(hmenu, MF_STRING, CMD_OCR, f"截图取词翻译 ({hk_ocr})")
            user32.AppendMenuW(hmenu, MF_STRING, CMD_CLIPBOARD, "翻译剪贴板内容")
            user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)

            # Engine submenu
            sub = user32.CreatePopupMenu()
            for cmd_id, eng_id, title in (
                (CMD_ENG_BING, "bing", "Bing 免费 (国内直连)"),
                (CMD_ENG_GOOGLE, "google", "Google 免费"),
                (CMD_ENG_MYMEMORY, "mymemory", "MyMemory 免费"),
                (CMD_ENG_AI, "ai", "AI 翻译 (自定义模型)"),
            ):
                flags = MF_STRING | (MF_CHECKED if cur_eng == eng_id else 0)
                user32.AppendMenuW(sub, flags, cmd_id, title)
            user32.AppendMenuW(hmenu, MF_POPUP, sub, "切换翻译引擎")

            dbl_flags = MF_STRING | (MF_CHECKED if dbl_on else 0)
            user32.AppendMenuW(hmenu, dbl_flags, CMD_TOGGLE_DOUBLE_COPY, "双击 Ctrl+C 触发翻译")
            auto_flags = MF_STRING | (MF_CHECKED if is_auto_start_enabled() else 0)
            user32.AppendMenuW(hmenu, auto_flags, CMD_TOGGLE_AUTO_START, "开机自动启动")
            user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
            user32.AppendMenuW(hmenu, MF_STRING, CMD_SETTINGS, "设置与费用统计...")
            user32.AppendMenuW(hmenu, MF_STRING, CMD_EXIT, "退出 LiteTranslate")

            pt = wt.POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            user32.SetForegroundWindow(self._hwnd)
            user32.TrackPopupMenu(
                hmenu,
                TPM_LEFTALIGN | TPM_BOTTOMALIGN | TPM_RIGHTBUTTON,
                pt.x,
                pt.y,
                0,
                self._hwnd,
                None,
            )
            user32.PostMessageW(self._hwnd, 0, 0, 0)
        finally:
            user32.DestroyMenu(hmenu)

    def _handle_clipboard_update(self) -> None:
        now = time.monotonic()
        if now < self._ignore_clip_until:
            return
        if not self.config.get("hotkeys", "double_copy_enabled", default=True):
            return

        seq = user32.GetClipboardSequenceNumber()
        if seq == self._last_copy_seq:
            return
        self._last_copy_seq = seq

        # Only a notification while Ctrl is held can belong to a Ctrl+C copy.
        ctrl_held = bool(user32.GetAsyncKeyState(VK_CONTROL) & 0x8000)
        interval_sec = (
            int(self.config.get("hotkeys", "double_copy_interval_ms", default=550)) / 1000.0
        )
        if self._double_copy.update(now, ctrl_held, interval_sec):
            # Trigger clipboard translation at current cursor
            x, y = get_cursor_pos()
            self.on_action("double_copy", {"x": x, "y": y})

    def _wndproc(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        if msg == self._wm_taskbar_created and self._wm_taskbar_created != 0:
            self._add_tray_icon()
            return 0

        if msg == WM_HOTKEY:
            x, y = get_cursor_pos()
            if wparam == HOTKEY_ID_TRANSLATE:
                self.on_action("hotkey_translate", {"x": x, "y": y})
            elif wparam == HOTKEY_ID_OCR:
                self.on_action("hotkey_ocr", {"x": x, "y": y})
            elif wparam == HOTKEY_ID_INPUT:
                self.on_action("hotkey_input", {"x": x, "y": y})
            return 0

        if msg == WM_CLIPBOARDUPDATE:
            self._handle_clipboard_update()
            return 0

        if msg == WM_TRAYICON:
            evt = lparam & 0xFFFF
            if evt == WM_LBUTTONUP:
                self.on_action("tray_quick_input", {})
            elif evt in (WM_RBUTTONUP, WM_CONTEXTMENU):
                self._show_tray_menu()
            return 0

        if msg == WM_COMMAND:
            cmd = wparam & 0xFFFF
            if cmd == CMD_QUICK_INPUT:
                self.on_action("tray_quick_input", {})
            elif cmd == CMD_OCR:
                self.on_action("hotkey_ocr", {})
            elif cmd == CMD_CLIPBOARD:
                x, y = get_cursor_pos()
                self.on_action("translate_clipboard", {"x": x, "y": y})
            elif cmd == CMD_ENG_BING:
                self.on_action("set_engine", {"engine": "bing"})
            elif cmd == CMD_ENG_GOOGLE:
                self.on_action("set_engine", {"engine": "google"})
            elif cmd == CMD_ENG_MYMEMORY:
                self.on_action("set_engine", {"engine": "mymemory"})
            elif cmd == CMD_ENG_AI:
                self.on_action("set_engine", {"engine": "ai"})
            elif cmd == CMD_TOGGLE_DOUBLE_COPY:
                self.on_action("toggle_double_copy", {})
            elif cmd == CMD_TOGGLE_AUTO_START:
                self.on_action("toggle_auto_start", {})
            elif cmd == CMD_SETTINGS:
                self.on_action("open_settings", {})
            elif cmd == CMD_EXIT:
                self.on_action("exit", {})
            return 0

        if msg == WM_RELOAD_HOTKEYS:
            self._register_all_hotkeys()
            self._remove_tray_icon()
            self._add_tray_icon()
            return 0

        if msg == WM_CLOSE:
            self._unregister_all_hotkeys()
            user32.RemoveClipboardFormatListener(hwnd)
            self._remove_tray_icon()
            if self._hicon:
                user32.DestroyIcon(self._hicon)
                self._hicon = None
            user32.DestroyWindow(hwnd)
            return 0

        if msg == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0

        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)
