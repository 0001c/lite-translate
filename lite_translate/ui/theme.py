"""Liquid-glass design tokens, color helpers and Windows 11 DWM / backdrop helpers."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import sys
import tkinter as tk
from dataclasses import dataclass

_dwmapi = None
try:
    _dwmapi = ctypes.windll.dwmapi
except Exception:
    _dwmapi = None

_user32 = ctypes.windll.user32
try:
    _set_window_composition_attr = _user32.SetWindowCompositionAttribute
    _set_window_composition_attr.argtypes = [wt.HWND, ctypes.c_void_p]
    _set_window_composition_attr.restype = wt.BOOL
except Exception:
    _set_window_composition_attr = None


@dataclass(frozen=True)
class Theme:
    # ---- Core palette (kept compatible with earlier UI code) ----
    name: str
    bg: str
    surface: str
    surface_alt: str
    border: str
    text: str
    text_muted: str
    accent: str
    accent_hover: str
    accent_fg: str
    cache_bg: str
    cache_fg: str
    online_bg: str
    online_fg: str
    error_fg: str
    btn_bg: str
    btn_hover: str
    select_bg: str
    font_family: str = "Microsoft YaHei UI"
    # ---- Liquid-glass tokens ----
    win_tint: str = "#0E1226"
    win_tint_alt: str = "#151B38"
    page_bg: str = "#121730"
    inset: str = "#10152A"
    glass_stroke: str = "#333C60"
    glass_stroke_strong: str = "#4B5687"
    highlight_soft: str = "#2B3354"
    text_secondary: str = "#B7C0DA"
    accent_2: str = "#9C8BFF"
    accent_soft: str = "#2A3068"
    accent_soft_hover: str = "#343C80"
    accent_line: str = "#7C8CFF"
    success: str = "#5EEAD4"
    success_bg: str = "#173B3A"
    info: str = "#8CD8FF"
    info_bg: str = "#1B2F52"
    danger: str = "#FF9E9E"
    danger_bg: str = "#3B1E2B"
    kpi_accent: str = "#C7D0FF"
    blur_tint: str = "#10152B"
    blur_alpha: float = 0.86


DARK_THEME = Theme(
    name="dark",
    bg="#0E1226",
    surface="#1A2138",
    surface_alt="#232B47",
    border="#333C60",
    text="#F5F7FF",
    text_muted="#8A94B0",
    accent="#5F6BF2",
    accent_hover="#505BE0",
    accent_fg="#FFFFFF",
    cache_bg="#173B3A",
    cache_fg="#5EEAD4",
    online_bg="#1B2F52",
    online_fg="#8CD8FF",
    error_fg="#FF9E9E",
    btn_bg="#232B47",
    btn_hover="#2D3658",
    select_bg="#3E478F",
    win_tint="#0E1226",
    win_tint_alt="#151B38",
    page_bg="#121730",
    inset="#10152A",
    glass_stroke="#333C60",
    glass_stroke_strong="#4B5687",
    highlight_soft="#2B3354",
    text_secondary="#B7C0DA",
    accent_2="#9C8BFF",
    accent_soft="#2A3068",
    accent_soft_hover="#343C80",
    accent_line="#7C8CFF",
    success="#5EEAD4",
    success_bg="#173B3A",
    info="#8CD8FF",
    info_bg="#1B2F52",
    danger="#FF9E9E",
    danger_bg="#3B1E2B",
    kpi_accent="#C7D0FF",
    blur_tint="#10152B",
    blur_alpha=0.86,
)

LIGHT_THEME = Theme(
    name="light",
    bg="#EEF2FB",
    surface="#FFFFFF",
    surface_alt="#F1F4FD",
    border="#D5DCEF",
    text="#0F172A",
    text_muted="#64708C",
    accent="#5B63F5",
    accent_hover="#4B52E0",
    accent_fg="#FFFFFF",
    cache_bg="#DCF7EF",
    cache_fg="#047857",
    online_bg="#E0EEFF",
    online_fg="#1D4ED8",
    error_fg="#DC2626",
    btn_bg="#FFFFFF",
    btn_hover="#EEF2FF",
    select_bg="#C7D2FE",
    win_tint="#EEF2FB",
    win_tint_alt="#F8FAFF",
    page_bg="#F5F7FE",
    inset="#EDF1FA",
    glass_stroke="#D3DBEF",
    glass_stroke_strong="#B4C0E0",
    highlight_soft="#FFFFFF",
    text_secondary="#3F4A66",
    accent_2="#7C6BF5",
    accent_soft="#E3E7FF",
    accent_soft_hover="#D3DAFF",
    accent_line="#5B63F5",
    success="#047857",
    success_bg="#DCF7EF",
    info="#1D4ED8",
    info_bg="#E0EEFF",
    danger="#DC2626",
    danger_bg="#FDE8E8",
    kpi_accent="#3F45C9",
    blur_tint="#F4F7FF",
    blur_alpha=0.82,
)


def get_theme(name: str) -> Theme:
    return LIGHT_THEME if name == "light" else DARK_THEME


# ---------------------------------------------------------------------------
# Color helpers
# ---------------------------------------------------------------------------


def _clamp_byte(value: float) -> int:
    return max(0, min(255, int(round(value))))


def hex_to_rgb(color: str) -> tuple[int, int, int]:
    """Convert '#RRGGBB' (or '#RGB') to an (r, g, b) tuple in 0..255."""
    c = color.strip().lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def rgb_to_hex(r: int, g: int, b: int) -> str:
    return f"#{_clamp_byte(r):02X}{_clamp_byte(g):02X}{_clamp_byte(b):02X}"


def blend(color_a: str, color_b: str, t: float) -> str:
    """Linearly mix two hex colors. t=0 returns color_a, t=1 returns color_b."""
    t = max(0.0, min(1.0, float(t)))
    ar, ag, ab = hex_to_rgb(color_a)
    br, bg, bb = hex_to_rgb(color_b)
    return rgb_to_hex(
        ar + (br - ar) * t,
        ag + (bg - ag) * t,
        ab + (bb - ab) * t,
    )


def lighten(color: str, amount: float) -> str:
    return blend(color, "#FFFFFF", amount)


def darken(color: str, amount: float) -> str:
    return blend(color, "#000000", amount)


def is_light(color: str) -> bool:
    r, g, b = hex_to_rgb(color)
    return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0 > 0.62


# ---------------------------------------------------------------------------
# DPI helpers
# ---------------------------------------------------------------------------


def get_dpi_scale(widget: tk.Misc) -> float:
    """Return Windows DPI scaling factor relative to 96 DPI (e.g. 1.0, 1.25, 1.5, 2.0)."""
    try:
        dpi = float(widget.winfo_fpixels("1i"))
        if dpi > 60:
            return max(1.0, min(3.0, dpi / 96.0))
    except Exception:
        pass
    return 1.0


def dp(scale: float, logical_px: int) -> int:
    """Convert logical design pixels to physical pixels using current DPI scale."""
    return max(1, int(round(logical_px * scale)))


# ---------------------------------------------------------------------------
# Windows 11 DWM helpers
# ---------------------------------------------------------------------------


def apply_win11_window_style(
    window: tk.Misc,
    dark: bool = True,
    rounded: bool = True,
    caption_hex: str | None = None,
) -> None:
    """Apply Windows 11 native rounded corners, dark titlebar and optional caption tint."""
    if _dwmapi is None:
        return
    try:
        window.update_idletasks()
        hwnd = _user32.GetParent(window.winfo_id()) or window.winfo_id()
        if rounded:
            # DWMWA_WINDOW_CORNER_PREFERENCE = 33, DWMWCP_ROUND = 2
            pref = ctypes.c_int(2)
            _dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd), 33, ctypes.byref(pref), ctypes.sizeof(pref)
            )
        # DWMWA_USE_IMMERSIVE_DARK_MODE = 20
        val = ctypes.c_int(1 if dark else 0)
        _dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(hwnd), 20, ctypes.byref(val), ctypes.sizeof(val)
        )
        if caption_hex and sys.platform == "win32":
            try:
                if sys.getwindowsversion().build >= 22000:
                    r, g, b = hex_to_rgb(caption_hex)
                    color_ref = (b << 16) | (g << 8) | r
                    cap = ctypes.c_int(color_ref)
                    # DWMWA_CAPTION_COLOR = 35, DWMWA_TEXT_COLOR = 36
                    _dwmapi.DwmSetWindowAttribute(
                        ctypes.c_void_p(hwnd), 35, ctypes.byref(cap), ctypes.sizeof(cap)
                    )
                    tr, tg, tb = hex_to_rgb("#F5F7FF" if dark else "#0F172A")
                    text_ref = (tb << 16) | (tg << 8) | tr
                    tval = ctypes.c_int(text_ref)
                    _dwmapi.DwmSetWindowAttribute(
                        ctypes.c_void_p(hwnd), 36, ctypes.byref(tval), ctypes.sizeof(tval)
                    )
            except Exception:
                pass
    except Exception:
        pass


class _AccentPolicy(ctypes.Structure):
    _fields_ = [
        ("AccentState", wt.DWORD),
        ("AccentFlags", wt.DWORD),
        ("GradientColor", wt.DWORD),
        ("AnimationId", wt.DWORD),
    ]


class _WinCompAttrData(ctypes.Structure):
    _fields_ = [
        ("Attribute", wt.DWORD),
        ("Data", ctypes.c_void_p),
        ("SizeOfData", ctypes.c_size_t),
    ]


def apply_glass_backdrop(
    window: tk.Misc, tint_hex: str = "#10152B", tint_alpha: float = 0.86, dark: bool = True
) -> bool:
    """Best-effort Acrylic frosted backdrop for a borderless Toplevel.

    Uses the undocumented ``SetWindowCompositionAttribute`` (WCA_ACCENT_POLICY)
    with ``ACCENT_ENABLE_ACRYLICBLURBEHIND``. Returns True only when the call
    succeeded; callers must fall back to layered ``-alpha`` translucency when
    False. The Tk window background should be black when enabled so DWM can
    composite the blur behind child widgets.
    """
    if _set_window_composition_attr is None or sys.platform != "win32":
        return False
    try:
        if sys.getwindowsversion().build < 17134:
            return False
        window.update_idletasks()
        hwnd = _user32.GetParent(window.winfo_id()) or window.winfo_id()
        if not hwnd:
            return False
        r, g, b = hex_to_rgb(tint_hex)
        alpha = _clamp_byte(tint_alpha * 255)
        # GradientColor is AABBGGRR
        gradient = (alpha << 24) | (b << 16) | (g << 8) | r
        policy = _AccentPolicy(4, 2, gradient, 0)
        data = _WinCompAttrData(
            19,
            ctypes.cast(ctypes.pointer(policy), ctypes.c_void_p),
            ctypes.sizeof(policy),
        )
        ok = _set_window_composition_attr(ctypes.c_void_p(hwnd), ctypes.byref(data))
        if ok:
            apply_win11_window_style(window, dark=dark, rounded=True)
        return bool(ok)
    except Exception:
        return False


def apply_glass_window(
    window: tk.Toplevel,
    theme: Theme,
    opacity: float = 0.96,
    allow_blur: bool = True,
) -> bool:
    """Configure a borderless glass window: real backdrop blur with alpha fallback.

    Returns True when the acrylic backdrop is active, False when the window
    falls back to layered ``-alpha`` translucency.
    """
    opacity = max(0.75, min(1.0, float(opacity)))
    # NOTE: the undocumented Acrylic backdrop (SetWindowCompositionAttribute)
    # is intentionally NOT used anymore. On Windows 11 build 26300 it can be
    # composited above Tk's own child widgets, leaving the window as a blank
    # blurred slab until an unrelated window forces a repaint. The layered
    # ``-alpha`` path below is deterministic and keeps text crisp, so both
    # themes use it. ``allow_blur`` is kept for API compatibility only.
    _ = allow_blur
    apply_win11_window_style(window, dark=(theme.name == "dark"), rounded=True)
    # Keep a floor on the alpha so text never turns translucent-grey and the
    # desktop behind cannot bleed visibly through the glass cards; the result
    # still reads as a frosted translucent panel rather than an opaque box.
    alpha = max(0.92, opacity)
    window.configure(bg=theme.win_tint)
    try:
        window.attributes("-alpha", alpha)
    except Exception:
        pass
    return False
