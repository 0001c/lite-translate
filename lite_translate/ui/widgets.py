"""Reusable liquid-glass widgets for Tkinter: rounded panels, animated pills, badges, vector icons.

All widgets are pure Tk (Canvas primitives, zero new runtime dependencies) and DPI-aware
through the logical pixel sizes passed by callers.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk
from typing import Callable

from . import aa
from .theme import Theme, blend, is_light, lighten


def _parent_bg(parent: tk.Misc, fallback: str = "#0E1226") -> str:
    """Resolve the effective background colour of a parent widget.

    Classic Tk widgets expose ``bg`` directly; ttk widgets do not, so we look
    up their style background (falling back to TFrame) before walking up the
    widget tree. Returning the dark fallback for a light-theme ttk parent is
    what produced dark corner wedges around rounded cards.
    """
    w: tk.Misc | None = parent
    for _ in range(8):
        if w is None:
            break
        try:
            return str(w.cget("bg"))
        except Exception:
            pass
        try:
            style = ttk.Style(w)
            cls = w.winfo_class()
            bg = style.lookup(cls, "background") or style.lookup("TFrame", "background")
            if bg:
                return str(bg)
        except Exception:
            pass
        w = getattr(w, "master", None)
    return fallback


def _norm_pad(padding) -> tuple[int, int, int, int]:
    if isinstance(padding, (int, float)):
        p = int(padding)
        return p, p, p, p
    vals = [int(v) for v in padding]
    if len(vals) == 2:
        return vals[0], vals[1], vals[0], vals[1]
    if len(vals) == 4:
        return vals[0], vals[1], vals[2], vals[3]
    return 0, 0, 0, 0


def _shade(fill: str, amount: float = 0.08) -> str:
    """Hover shade that works for both dark and light surfaces."""
    if is_light(fill):
        return blend(fill, "#0F172A", amount * 0.6)
    return lighten(fill, amount)


def paint_round_rect(
    cv: tk.Canvas,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    r: float,
    fill: str,
    tags: str | tuple[str, ...] = "bgshape",
    *,
    stroke: str | None = None,
    stroke_w: float = 1.0,
    highlight: str | None = None,
) -> None:
    """Paint a rounded rectangle on a Canvas.

    Prefers a Lanczos-antialiased Pillow raster (transparent corners, optional
    stroke and inner top highlight) for smooth edges; falls back to the old
    aliased Tk arcs/rectangles when Pillow is unavailable.
    """
    if x2 <= x1 or y2 <= y1 or (not fill and not stroke):
        return
    rr = max(0.0, min(float(r), (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    if rr <= 0.5 and not stroke and not highlight:
        cv.create_rectangle(x1, y1, x2, y2, fill=fill, outline=fill, width=0, tags=tags)
        return
    try:
        photo = aa.attach_round_rect(
            cv, x2 - x1, y2 - y1, rr, fill, stroke, stroke_w, highlight
        )
    except Exception:
        photo = None
    if photo is not None:
        cv.create_image(int(round(x1)), int(round(y1)), anchor="nw", image=photo, tags=tags)
        return
    # --- Pillow-less fallback (aliased Tk primitives) ---
    if stroke and stroke_w > 0:
        paint_round_rect(cv, x1, y1, x2, y2, rr, stroke, tags=tags)
        sw = float(stroke_w)
        paint_round_rect(cv, x1 + sw, y1 + sw, x2 - sw, y2 - sw, max(0.0, rr - sw), fill, tags=tags)
        return
    if not fill:
        return
    if rr <= 0.5:
        cv.create_rectangle(x1, y1, x2, y2, fill=fill, outline=fill, width=0, tags=tags)
        return
    common = dict(outline=fill, fill=fill, width=0, tags=tags)
    cv.create_arc(x1, y1, x1 + 2 * rr, y1 + 2 * rr, start=90, extent=90, style="pieslice", **common)
    cv.create_arc(x2 - 2 * rr, y1, x2, y1 + 2 * rr, start=0, extent=90, style="pieslice", **common)
    cv.create_arc(x2 - 2 * rr, y2 - 2 * rr, x2, y2, start=270, extent=90, style="pieslice", **common)
    cv.create_arc(x1, y2 - 2 * rr, x1 + 2 * rr, y2, start=180, extent=90, style="pieslice", **common)
    cv.create_rectangle(x1 + rr, y1, x2 - rr, y2, fill=fill, outline=fill, width=0, tags=tags)
    cv.create_rectangle(x1, y1 + rr, x2, y2 - rr, fill=fill, outline=fill, width=0, tags=tags)
    if highlight and y2 - y1 > 10 and highlight.lower() != fill.lower():
        cv.create_line(
            x1 + min(rr, (x2 - x1) / 3.0),
            y1 + 1.4,
            x2 - min(rr, (x2 - x1) / 3.0),
            y1 + 1.4,
            fill=highlight,
            width=1.0,
            capstyle="round",
            tags=tags,
        )


def paint_round_box(
    cv: tk.Canvas,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    r: float,
    fill: str,
    stroke: str | None,
    stroke_w: float = 1.0,
    tags: str | tuple[str, ...] = "bgshape",
    *,
    highlight: str | None = None,
) -> None:
    """Rounded rectangle with an optional hairline stroke and top highlight."""
    paint_round_rect(
        cv, x1, y1, x2, y2, r, fill, tags=tags, stroke=stroke, stroke_w=stroke_w, highlight=highlight
    )


def paint_dot(cv: tk.Canvas, cx: float, cy: float, diameter: float, fill: str, tags: str = "dot") -> None:
    """Anti-aliased filled circle; falls back to a Tk oval."""
    d = max(2.0, float(diameter))
    try:
        photo = aa.dot_photo(cv, d, fill)
    except Exception:
        photo = None
    if photo is not None:
        size = d
        cv.create_image(int(round(cx - size / 2.0)), int(round(cy - size / 2.0)), anchor="nw", image=photo, tags=tags)
        return
    cv.create_oval(cx - d / 2.0, cy - d / 2.0, cx + d / 2.0, cy + d / 2.0, fill=fill, outline=fill, tags=tags)


# ---------------------------------------------------------------------------
# Vector line icons (24x24 design grid, drawn on Canvas)
# ---------------------------------------------------------------------------


def draw_icon(
    cv: tk.Canvas,
    name: str,
    cx: float,
    cy: float,
    size: float,
    color: str,
    tags: str | tuple[str, ...] = "icon",
    width: float | None = None,
) -> None:
    """Draw a compact line icon centred at (cx, cy).

    Uses a supersampled Pillow raster for smooth strokes; falls back to Tk
    Canvas primitives if Pillow is unavailable.
    """
    s = float(size) / 24.0
    x0 = cx - size / 2.0
    y0 = cy - size / 2.0
    lw = width if width is not None else max(1.25, size / 10.5)

    try:
        photo, side = aa.icon_photo(cv, name, size, color, lw)
    except Exception:
        photo = None
    if photo is not None:
        base = side - 2
        cv.create_image(
            int(round(cx - base / 2.0)) - 1,
            int(round(cy - base / 2.0)) - 1,
            anchor="nw",
            image=photo,
            tags=tags,
        )
        return

    def X(v: float) -> float:
        return x0 + v * s

    def Y(v: float) -> float:
        return y0 + v * s

    def ln(*pts: float) -> None:
        coords: list[float] = []
        for i in range(0, len(pts) - 1, 2):
            coords.extend((X(pts[i]), Y(pts[i + 1])))
        cv.create_line(*coords, fill=color, width=lw, capstyle="round", joinstyle="round", tags=tags)

    def oval(vx: float, vy: float, r: float) -> None:
        cv.create_oval(X(vx - r), Y(vy - r), X(vx + r), Y(vy + r), outline=color, width=lw, tags=tags)

    def rect(vx1: float, vy1: float, vx2: float, vy2: float, radius: float = 0.0, fill: str = "") -> None:
        if radius > 0:
            paint_round_box(
                cv, X(vx1), Y(vy1), X(vx2), Y(vy2), radius * s, fill or "", color, lw, tags=tags
            )
        else:
            cv.create_rectangle(
                X(vx1), Y(vy1), X(vx2), Y(vy2), outline=color, width=lw, fill=fill, tags=tags
            )

    if name == "close":
        ln(6, 6, 18, 18)
        ln(18, 6, 6, 18)
    elif name == "chevron_down":
        ln(6, 9, 12, 15)
        ln(12, 15, 18, 9)
    elif name == "chevron_right":
        ln(9, 6, 15, 12)
        ln(15, 12, 9, 18)
    elif name == "refresh":
        cv.create_arc(
            X(4), Y(4), X(20), Y(20), start=55, extent=275, style="arc", outline=color, width=lw, tags=tags
        )
        ln(20, 4, 20, 9)
        ln(20, 4, 15, 4)
    elif name == "pin":
        ln(9, 3.5, 15, 3.5, 14, 10, 17.5, 13.5, 6.5, 13.5, 10, 10, 9, 3.5)
        ln(12, 13.5, 12, 20.5)
    elif name == "gear":
        # sliders / settings glyph: three rails with round knobs
        ln(4, 6.5, 20, 6.5)
        ln(4, 12, 20, 12)
        ln(4, 17.5, 20, 17.5)
        knob = max(lw * 2.0, size * 0.17)
        for kx, ky in ((9, 6.5), (15, 12), (7.5, 17.5)):
            cv.create_line(
                X(kx), Y(ky), X(kx) + 0.1, Y(ky),
                fill=color, width=knob, capstyle="round", tags=tags,
            )
    elif name == "copy":
        paint_round_box(
            cv, X(8.5), Y(8.5), X(20), Y(20), 2.6 * s, "", color, lw, tags=tags
        )
        ln(5, 15, 5, 6.5, 6.5, 5, 15, 5)
    elif name == "check":
        ln(5, 12.5, 10, 17.5, 19, 7)
    elif name == "sound":
        ln(4, 9.5, 8, 9.5, 13, 5.5, 13, 18.5, 8, 14.5, 4, 14.5, 4, 9.5)
        cv.create_arc(X(12), Y(8), X(18), Y(16), start=-55, extent=110, style="arc", outline=color, width=lw, tags=tags)
        cv.create_arc(X(13), Y(5), X(22), Y(19), start=-52, extent=104, style="arc", outline=color, width=lw, tags=tags)
    elif name == "stop":
        paint_round_rect(cv, X(6.5), Y(6.5), X(17.5), Y(17.5), 2.2 * s, color, tags=tags)
    elif name == "edit":
        ln(4, 20, 4, 16, 15, 5, 19, 9, 8, 20, 4, 20)
        ln(12.5, 7.5, 16.5, 11.5)
    elif name == "translate":
        ln(4, 6, 13, 6)
        ln(8.5, 4, 8.5, 6)
        ln(11.5, 6, 10.5, 9, 8.5, 12, 6, 14.2)
        ln(6.2, 9, 8.4, 11.4, 11, 13.2)
        ln(13, 20, 17, 10, 21, 20)
        ln(14.4, 16.8, 19.6, 16.8)
    elif name == "camera":
        rect(3, 7, 21, 19, 2.2)
        ln(8, 7, 9.6, 4.5, 14.4, 4.5, 16, 7)
        oval(12, 13, 3.1)
    elif name == "clipboard":
        rect(6, 5, 18, 21, 2)
        ln(9, 5, 9, 3, 15, 3, 15, 5)
        ln(9, 11, 15, 11)
        ln(9, 15, 13.5, 15)
    elif name == "spark":
        ln(12, 3, 13.8, 10.2, 21, 12, 13.8, 13.8, 12, 21, 10.2, 13.8, 3, 12, 10.2, 10.2, 12, 3)
    elif name == "enter":
        ln(20, 5, 20, 13, 6, 13)
        ln(6, 13, 10, 9)
        ln(6, 13, 10, 17)
    elif name == "search":
        oval(10.5, 10.5, 6.2)
        ln(15.2, 15.2, 20, 20)
    elif name == "trash":
        ln(4, 7, 20, 7)
        ln(9, 7, 9, 4, 15, 4, 15, 7)
        ln(6, 7, 7, 20, 17, 20, 18, 7)
        ln(10, 11, 10, 16)
        ln(14, 11, 14, 16)
    elif name == "info":
        oval(12, 12, 9)
        ln(12, 11, 12, 16.5)
        cv.create_oval(X(11.1), Y(6.8), X(12.9), Y(8.6), fill=color, outline=color, tags=tags)
    elif name == "download":
        ln(12, 4, 12, 15)
        ln(7.5, 10.5, 12, 15, 16.5, 10.5)
        ln(5, 19.5, 19, 19.5)
    elif name == "chart":
        ln(4, 20, 4, 4)
        ln(4, 20, 20, 20)
        ln(8, 16, 8, 11)
        ln(12.5, 16, 12.5, 7)
        ln(17, 16, 17, 12)
    elif name == "database":
        cv.create_oval(X(4), Y(4), X(20), Y(10), outline=color, width=lw, tags=tags)
        ln(4, 7, 4, 17)
        ln(20, 7, 20, 17)
        cv.create_arc(X(4), Y(11), X(20), Y(17), start=180, extent=180, style="arc", outline=color, width=lw, tags=tags)
        cv.create_arc(X(4), Y(14.5), X(20), Y(20.5), start=180, extent=180, style="arc", outline=color, width=lw, tags=tags)
    else:
        oval(12, 12, 8)


# ---------------------------------------------------------------------------
# Rounded glass panel
# ---------------------------------------------------------------------------


class RoundedPanel(tk.Canvas):
    """Canvas-backed card with rounded corners, hairline stroke and top highlight.

    Put child widgets inside ``panel.body``. With ``auto_height=True`` the canvas
    grows to fit the body's requested height; with ``auto_height=False`` the body
    expands to fill the canvas (for content areas packed with ``expand=True``).
    """

    def __init__(
        self,
        parent: tk.Misc,
        *,
        radius: int = 16,
        fill: str = "#1A2138",
        stroke: str | None = None,
        stroke_width: int = 1,
        highlight: bool = True,
        auto_height: bool = True,
        padding: int | tuple[int, ...] = (12, 10),
        min_height: int = 0,
        outer_bg: str | None = None,
        **kw,
    ) -> None:
        self._outer_bg = outer_bg or _parent_bg(parent)
        kw.setdefault("width", 1)
        kw.setdefault("height", 1)
        super().__init__(parent, bg=self._outer_bg, highlightthickness=0, bd=0, **kw)
        self._radius = int(radius)
        self._fill = fill
        self._stroke = stroke
        self._stroke_w = int(stroke_width)
        self._highlight = highlight
        self._auto_height = auto_height
        self._min_height = int(min_height)
        self._pad_l, self._pad_t, self._pad_r, self._pad_b = _norm_pad(padding)
        self.body = tk.Frame(self, bg=fill, bd=0, highlightthickness=0)
        self._win_id = self.create_window(self._pad_l, self._pad_t, anchor="nw", window=self.body)
        self._last_need = -1
        self._last_draw_key: tuple | None = None
        self._watch_job: str | None = None
        self.bind("<Configure>", self._on_canvas_configure, add="+")
        self.body.bind("<Configure>", self._on_body_configure, add="+")
        self.after(30, self._watch)

    # -- geometry -----------------------------------------------------------
    def _requested_height(self) -> int:
        return max(self._min_height, self.body.winfo_reqheight() + self._pad_t + self._pad_b)

    def _sync_requested_height(self) -> None:
        if not self.winfo_exists():
            return
        need = self._requested_height()
        if need != self._last_need:
            self._last_need = need
            try:
                if int(self.cget("height")) != need:
                    self.configure(height=need)
            except Exception:
                return
        if self._auto_height:
            w = max(1, self.winfo_width())
            h = max(need, self.winfo_height() if self.winfo_ismapped() else need)
            self._redraw(w, h)

    def _watch(self) -> None:
        self._watch_job = None
        if not self.winfo_exists():
            return
        try:
            self._sync_requested_height()
        except Exception:
            return
        try:
            interval = 90 if self.winfo_viewable() else 600
            self._watch_job = self.after(interval, self._watch)
        except Exception:
            self._watch_job = None

    def destroy(self) -> None:
        if self._watch_job is not None:
            try:
                self.after_cancel(self._watch_job)
            except Exception:
                pass
            self._watch_job = None
        super().destroy()

    def _on_canvas_configure(self, event=None) -> None:
        if not self.winfo_exists():
            return
        w = max(1, self.winfo_width())
        h = max(1, self.winfo_height())
        inner_w = max(1, w - self._pad_l - self._pad_r)
        self.itemconfigure(self._win_id, width=inner_w)
        if not self._auto_height:
            self.itemconfigure(self._win_id, height=max(1, h - self._pad_t - self._pad_b))
        self._redraw(w, h)

    def _on_body_configure(self, _event=None) -> None:
        self._sync_requested_height()

    # -- style --------------------------------------------------------------
    def set_style(
        self,
        *,
        fill: str | None = None,
        stroke: str | None = None,
        stroke_width: int | None = None,
    ) -> None:
        changed = False
        if fill is not None and fill != self._fill:
            self._fill = fill
            self.body.configure(bg=fill)
            changed = True
        if stroke is not None and stroke != self._stroke:
            self._stroke = stroke or None
            changed = True
        if stroke_width is not None and stroke_width != self._stroke_w:
            self._stroke_w = int(stroke_width)
            changed = True
        if changed:
            self._redraw(max(1, self.winfo_width()), max(1, self.winfo_height()))

    @property
    def fill(self) -> str:
        return self._fill

    # -- painting -----------------------------------------------------------
    def _redraw(self, w: int, h: int) -> None:
        if w <= 2 or h <= 2:
            return
        w, h = int(w), int(h)
        key = (w, h, self._fill, self._stroke, self._stroke_w, self._highlight)
        if key == self._last_draw_key:
            return
        self._last_draw_key = key
        self.delete("bgshape")
        aa.clear_refs(self)
        x2, y2 = w - 1, h - 1
        r = min(self._radius, w / 2.0, h / 2.0)
        hi = None
        if self._highlight and h > 10:
            candidate = lighten(self._fill, 0.12)
            if candidate.lower() != self._fill.lower():
                hi = candidate
        if self._stroke:
            paint_round_box(
                self, 0, 0, x2, y2, r, self._fill, self._stroke, self._stroke_w,
                tags="bgshape", highlight=hi,
            )
        else:
            paint_round_rect(self, 0, 0, x2, y2, r, self._fill, tags="bgshape", highlight=hi)
        self.tag_lower("bgshape")


# ---------------------------------------------------------------------------
# Animated pill button
# ---------------------------------------------------------------------------


class PillButton(tk.Canvas):
    """Rounded button with animated hover/press feedback and optional vector icon.

    ``kind``: ``primary`` (accent gradient feel), ``neutral`` (glass), ``soft``
    (accent tint), ``danger`` (soft red), ``ghost`` (transparent until hover).
    """

    _KINDS = ("primary", "neutral", "soft", "danger", "ghost")

    def __init__(
        self,
        parent: tk.Misc,
        text: str = "",
        command: Callable[[], None] | None = None,
        theme: Theme | None = None,
        *,
        kind: str = "neutral",
        icon: str | None = None,
        icon_side: str = "left",
        icon_size: int | None = None,
        font_size: int = 9,
        bold: bool = False,
        padx: int = 10,
        pady: int = 4,
        radius: int | None = None,
        width: int | None = None,
        height: int | None = None,
        min_width: int = 0,
        bg: str | None = None,
        fg: str | None = None,
        outer_bg: str | None = None,
        **kw,
    ) -> None:
        self._outer_bg = outer_bg or _parent_bg(parent)
        super().__init__(parent, bg=self._outer_bg, highlightthickness=0, bd=0, **kw)
        self._theme = theme
        self._text = text
        self._command = command
        self._kind = kind if kind in self._KINDS else "neutral"
        self._icon: str | None = icon
        self._icon_side = icon_side
        self._icon_size = icon_size
        self._font_size = font_size
        self._bold = bold
        self._font = tkfont.Font(family=theme.font_family if theme else "Microsoft YaHei UI", size=font_size, weight="bold" if bold else "normal")
        self._padx = padx
        self._pady = pady
        self._fixed_w = width
        self._fixed_h = height
        self._min_w = min_width
        self._radius = radius
        self._enabled = True
        self._hovered = False
        self._pressed = False
        self._selected = False
        self._anim_job: str | None = None
        self._cur_fill = self._outer_bg

        base, hover, text_fg = self._palette()
        self._base_fill = bg or base
        self._hover_fill = blend(self._base_fill, "#FFFFFF", 0.09) if is_light(self._base_fill) else lighten(self._base_fill, 0.1)
        if bg and not fg:
            self._hover_fill = _shade(bg)
        if bg and self._kind in ("primary", "soft", "danger") and not fg:
            self._hover_fill = lighten(bg, 0.1) if not is_light(bg) else blend(bg, "#0F172A", 0.07)
        self._fg = fg or text_fg
        self._cur_fill = self._base_fill
        self._cur_fg = self._fg

        self._layout()
        self.configure(cursor="hand2", takefocus=0)
        self.bind("<Configure>", lambda _e: self._redraw())
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)

    # -- palette ------------------------------------------------------------
    def _palette(self) -> tuple[str, str, str]:
        t = self._theme
        if t is None:
            return "#232B47", "#2D3658", "#F5F7FF"
        if self._kind == "primary":
            return t.accent, t.accent_hover, t.accent_fg
        if self._kind == "soft":
            return t.accent_soft, t.accent_soft_hover, t.accent_line
        if self._kind == "danger":
            return t.danger_bg, blend(t.danger_bg, t.danger, 0.16), t.danger
        if self._kind == "ghost":
            return self._outer_bg, t.btn_hover, t.text_secondary
        return t.btn_bg, t.btn_hover, t.text

    # -- layout -------------------------------------------------------------
    def _layout(self) -> None:
        linespace = self._font.metrics("linespace")
        h = self._fixed_h or (linespace + self._pady * 2 + 2)
        tw = self._font.measure(self._text) if self._text else 0
        iz = self._icon_size or max(10, int(round(linespace * 0.95)))
        gap = 5 if (self._icon and self._text) else 0
        content_w = tw + (iz + gap if (self._icon and self._text) else (iz if self._icon else 0))
        w = self._fixed_w or max(self._min_w, content_w + self._padx * 2)
        self.configure(width=w, height=h)
        self._bw, self._bh = w, h
        self._icon_px = iz
        self._gap = gap
        self._text_w = tw
        self._redraw()

    # -- animation ----------------------------------------------------------
    def _cancel_anim(self) -> None:
        if self._anim_job is not None:
            try:
                self.after_cancel(self._anim_job)
            except Exception:
                pass
            self._anim_job = None

    def _animate_to(self, target: str, steps: int = 6, interval: int = 18) -> None:
        self._cancel_anim()
        if not self.winfo_exists():
            return
        start = self._cur_fill
        if start.lower() == target.lower():
            self._cur_fill = target
            self._redraw()
            return

        def _step(i: int) -> None:
            self._anim_job = None
            if not self.winfo_exists():
                return
            t = i / float(steps)
            self._cur_fill = blend(start, target, t)
            self._redraw()
            if i < steps:
                self._anim_job = self.after(interval, lambda: _step(i + 1))

        _step(1)

    def _target_fill(self) -> str:
        if not self._enabled:
            return blend(self._base_fill, self._outer_bg, 0.45)
        if self._pressed:
            return _shade(self._hover_fill, 0.12)
        if self._hovered or self._selected:
            return self._hover_fill
        return self._base_fill

    # -- events -------------------------------------------------------------
    def _on_enter(self, _e=None) -> None:
        if not self._enabled:
            return
        self._hovered = True
        self._cur_fg = self._fg
        self._animate_to(self._target_fill())

    def _on_leave(self, _e=None) -> None:
        self._hovered = False
        if self._pressed:
            self._pressed = False
        self._animate_to(self._target_fill())

    def _on_press(self, _e=None) -> None:
        if not self._enabled:
            return
        self._pressed = True
        self._cancel_anim()
        self._cur_fill = self._target_fill()
        self._redraw()

    def _on_release(self, event=None) -> None:
        if not self._enabled:
            return
        was_pressed = self._pressed
        self._pressed = False
        inside = True
        if event is not None:
            inside = 0 <= event.x <= self._bw and 0 <= event.y <= self._bh
        self._hovered = inside
        self._animate_to(self._target_fill())
        if was_pressed and inside and self._command:
            self._command()

    def invoke(self) -> None:
        if self._enabled and self._command:
            self._command()

    def destroy(self) -> None:
        self._cancel_anim()
        super().destroy()

    # -- public API compatible with tk.Label.configure(text=, bg=, fg=) -----
    def configure(self, cnf=None, **kw):
        if cnf:
            kw.update(cnf)
        text = kw.pop("text", None)
        bg = kw.pop("bg", None)
        fg = kw.pop("fg", None)
        icon = kw.pop("icon", "__keep__")
        icon_side = kw.pop("icon_side", None)
        enabled = kw.pop("enabled", None)
        selected = kw.pop("selected", None)
        padx = kw.pop("padx", None)
        pady = kw.pop("pady", None)
        changed = False
        if text is not None and text != self._text:
            self._text = str(text)
            changed = True
        if icon != "__keep__":
            self._icon = icon
            changed = True
        if icon_side is not None:
            self._icon_side = icon_side
            changed = True
        if bg is not None:
            self._base_fill = bg
            self._hover_fill = _shade(bg, 0.1)
            self._cur_fill = bg
            changed = True
        if fg is not None:
            self._fg = fg
            self._cur_fg = fg
            changed = True
        if enabled is not None:
            self._enabled = bool(enabled)
            self.configure(cursor="hand2" if self._enabled else "arrow")
            changed = True
        if selected is not None:
            self._selected = bool(selected)
            target = self._target_fill()
            self._cur_fill = target
            changed = True
        if padx is not None:
            self._padx = int(padx)
            changed = True
        if pady is not None:
            self._pady = int(pady)
            changed = True
        result = super().configure(**kw) if kw else None
        if changed and hasattr(self, "_font"):
            self._layout()
        return result

    config = configure

    @property
    def _normal_bg(self) -> str:
        return self._base_fill

    @_normal_bg.setter
    def _normal_bg(self, value: str) -> None:
        self._base_fill = value
        if not self._hovered:
            self._cur_fill = value
        self._layout()

    @property
    def _hover_bg(self) -> str:
        return self._hover_fill

    @_hover_bg.setter
    def _hover_bg(self, value: str) -> None:
        self._hover_fill = value

    # -- painting -----------------------------------------------------------
    def _redraw(self) -> None:
        if not self.winfo_exists() or not hasattr(self, "_w"):
            return
        w, h = self._bw, self._bh
        self.delete("all")
        aa.clear_refs(self)
        r = self._radius if self._radius is not None else h / 2.0
        r = min(r, h / 2.0, w / 2.0)
        fill = self._cur_fill if self._enabled else blend(self._cur_fill, self._outer_bg, 0.45)
        if self._kind == "ghost" and not self._hovered and not self._selected:
            # transparent until hovered
            if fill.lower() != self._outer_bg.lower():
                paint_round_rect(self, 0, 0, w, h, r, fill, tags="pill")
        else:
            hi = None
            if h > 8 and self._kind in ("primary", "neutral", "soft", "danger"):
                candidate = lighten(fill, 0.2)
                if candidate.lower() != fill.lower():
                    hi = candidate
            paint_round_rect(self, 0, 0, w, h, r, fill, tags="pill", highlight=hi)
        dy = 1 if self._pressed else 0
        fg = self._cur_fg if self._enabled else blend(self._cur_fg, fill, 0.5)
        cy = h / 2.0 + dy
        has_text = bool(self._text)
        has_icon = bool(self._icon)
        if has_icon and has_text:
            total = self._icon_px + self._gap + self._text_w
            start_x = (w - total) / 2.0
            if self._icon_side == "right":
                tx = start_x
                ix = start_x + self._text_w + self._gap + self._icon_px / 2.0
            else:
                ix = start_x + self._icon_px / 2.0
                tx = start_x + self._icon_px + self._gap
            draw_icon(self, self._icon, ix, cy, self._icon_px, fg, tags="content")
            self.create_text(tx, cy, text=self._text, anchor="w", fill=fg, font=self._font, tags="content")
        elif has_icon:
            draw_icon(self, self._icon, w / 2.0, cy, min(self._icon_px, h * 0.62), fg, tags="content")
        elif has_text:
            self.create_text(w / 2.0, cy, text=self._text, anchor="center", fill=fg, font=self._font, tags="content")


# ---------------------------------------------------------------------------
# Status badge (pill label)
# ---------------------------------------------------------------------------


class GlassBadge(tk.Canvas):
    """Compact pill badge; supports ``configure(text=, bg=, fg=)`` like tk.Label."""

    def __init__(
        self,
        parent: tk.Misc,
        theme: Theme,
        text: str = "",
        *,
        bg: str | None = None,
        fg: str | None = None,
        font_size: int = 8,
        bold: bool = False,
        padx: int = 7,
        pady: int = 2,
        dot: bool = True,
        outer_bg: str | None = None,
        **kw,
    ) -> None:
        self._outer_bg = outer_bg or _parent_bg(parent)
        super().__init__(parent, bg=self._outer_bg, highlightthickness=0, bd=0, **kw)
        self._theme = theme
        self._text = text
        self._bg = bg or theme.info_bg
        self._fg = fg or theme.info
        self._font = tkfont.Font(family=theme.font_family, size=font_size, weight="bold" if bold else "normal")
        self._padx = padx
        self._pady = pady
        self._dot = dot
        self._gw = 0
        self._gh = 0
        self._relayout()

    def _relayout(self) -> None:
        linespace = self._font.metrics("linespace")
        tw = self._font.measure(self._text) if self._text else 0
        dot_w = 9 if (self._dot and self._text) else 0
        w = self._padx * 2 + dot_w + tw
        h = linespace + self._pady * 2 + 2
        self._gw, self._gh = w, h
        self.configure(width=w, height=h)
        self._redraw()

    def _redraw(self) -> None:
        if not self.winfo_exists():
            return
        self.delete("all")
        aa.clear_refs(self)
        paint_round_rect(self, 0, 0, self._gw, self._gh, self._gh / 2.0, self._bg, tags="badge")
        cy = self._gh / 2.0
        x = self._padx
        if self._dot and self._text:
            paint_dot(self, x + 2.2, cy, 4.4, self._fg, tags="badge")
            x += 9
        if self._text:
            self.create_text(x, cy, text=self._text, anchor="w", fill=self._fg, font=self._font, tags="badge")

    def configure(self, cnf=None, **kw):
        if cnf:
            kw.update(cnf)
        changed = False
        for key in ("text", "bg", "fg"):
            if key in kw:
                val = kw.pop(key)
                attr = "_" + key
                if val is not None and str(val) != str(getattr(self, attr)):
                    setattr(self, attr, str(val))
                    changed = True
        result = super().configure(**kw) if kw else None
        if changed:
            self._relayout()
        return result

    config = configure


# ---------------------------------------------------------------------------
# Settings sidebar navigation item
# ---------------------------------------------------------------------------


class NavItem(tk.Canvas):
    """Sidebar navigation entry with icon, hover tint and active pill state."""

    def __init__(
        self,
        parent: tk.Misc,
        text: str,
        icon: str,
        command: Callable[[], None] | None,
        theme: Theme,
        *,
        height: int = 38,
        font_size: int = 9,
        radius: int = 12,
        icon_size: int = 16,
        padx: int = 12,
        outer_bg: str | None = None,
    ) -> None:
        self._outer_bg = outer_bg or _parent_bg(parent)
        super().__init__(parent, bg=self._outer_bg, highlightthickness=0, bd=0, height=height)
        self._text = text
        self._icon = icon
        self._command = command
        self._theme = theme
        self._nw = 180
        self._nh = height
        self._radius = radius
        self._icon_size = icon_size
        self._padx = padx
        self._font = tkfont.Font(family=theme.font_family, size=font_size, weight="bold")
        self._active = False
        self._hovered = False
        self._cur_fill = self._outer_bg
        self._anim_job: str | None = None
        self.configure(cursor="hand2")
        self.bind("<Configure>", self._on_configure)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonRelease-1>", self._on_click)

    def _on_configure(self, event) -> None:
        self._nw = max(1, event.width)
        if event.height > 1:
            self._nh = max(self._nh, event.height)
        self._redraw()

    def _idle_fill(self) -> str:
        if self._active:
            return self._theme.accent_soft
        if self._hovered:
            return blend(self._outer_bg, self._theme.text_muted, 0.12)
        return self._outer_bg

    def _on_enter(self, _e=None) -> None:
        self._hovered = True
        self._animate(self._idle_fill())

    def _on_leave(self, _e=None) -> None:
        self._hovered = False
        self._animate(self._idle_fill())

    def _on_click(self, _e=None) -> None:
        if self._command:
            self._command()

    def _animate(self, target: str) -> None:
        if self._anim_job:
            try:
                self.after_cancel(self._anim_job)
            except Exception:
                pass
            self._anim_job = None
        start = self._cur_fill
        if start.lower() == target.lower():
            self._cur_fill = target
            self._redraw()
            return

        def _step(i: int) -> None:
            self._anim_job = None
            if not self.winfo_exists():
                return
            self._cur_fill = blend(start, target, i / 5.0)
            self._redraw()
            if i < 5:
                self._anim_job = self.after(16, lambda: _step(i + 1))

        _step(1)

    def set_active(self, active: bool) -> None:
        self._active = bool(active)
        self._cur_fill = self._idle_fill()
        self._redraw()

    def destroy(self) -> None:
        if self._anim_job:
            try:
                self.after_cancel(self._anim_job)
            except Exception:
                pass
            self._anim_job = None
        super().destroy()

    def _redraw(self) -> None:
        if not self.winfo_exists():
            return
        self.delete("all")
        aa.clear_refs(self)
        w, h = self._nw, self._nh
        t = self._theme
        fill = self._cur_fill
        if fill.lower() != self._outer_bg.lower():
            if self._active:
                paint_round_box(self, 0, 0, w - 1, h - 1, self._radius, fill, t.accent_line, 1, tags="nav")
            else:
                paint_round_rect(self, 0, 0, w - 1, h - 1, self._radius, fill, tags="nav")
        cy = h / 2.0
        icon_color = t.accent_line if self._active else (t.text if self._hovered else t.text_muted)
        draw_icon(self, self._icon, self._padx + self._icon_size / 2.0, cy, self._icon_size, icon_color, tags="nav")
        label_color = t.text if (self._active or self._hovered) else t.text_secondary
        self.create_text(
            self._padx + self._icon_size + 9,
            cy,
            text=self._text,
            anchor="w",
            fill=label_color,
            font=self._font,
            tags="nav",
        )


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def sync_panels(widget: tk.Misc) -> None:
    """Force every RoundedPanel under ``widget`` to propagate its body height now."""
    try:
        for child in widget.winfo_children():
            if isinstance(child, RoundedPanel):
                try:
                    child._sync_requested_height()
                except Exception:
                    pass
            sync_panels(child)
    except Exception:
        pass


def make_theme_menu(win: tk.Misc, theme: Theme) -> tk.Menu:
    """Themed popup menu matching the glass palette."""
    return tk.Menu(
        win,
        tearoff=0,
        bg=theme.surface,
        fg=theme.text,
        activebackground=theme.accent,
        activeforeground="#FFFFFF",
        disabledforeground=theme.text_muted,
        bd=0,
        relief="flat",
        activeborderwidth=0,
        font=(theme.font_family, 9),
    )


def draw_brand_mark(cv: tk.Canvas, cx: float, cy: float, size: float, theme: Theme) -> None:
    """Draw the gradient rounded brand mark with the translate glyph."""
    try:
        photo, side = aa.brand_photo(cv, size, theme)
    except Exception:
        photo = None
    if photo is not None:
        base = side - 4
        cv.create_image(
            int(round(cx - base / 2.0)) - 2,
            int(round(cy - base / 2.0)) - 2,
            anchor="nw",
            image=photo,
            tags="brand",
        )
        return
    x1, y1 = cx - size / 2.0, cy - size / 2.0
    x2, y2 = cx + size / 2.0, cy + size / 2.0
    # soft outer glow
    paint_round_rect(cv, x1 - 1, y1, x2 + 1, y2 + 1, size * 0.32, blend(theme.win_tint, theme.accent, 0.35), tags="brand")
    paint_round_rect(cv, x1, y1, x2, y2, size * 0.30, theme.accent, tags="brand")
    # bottom iris tint for a subtle vertical gradient feel
    paint_round_rect(cv, x1 + 1, y1 + size * 0.55, x2 - 1, y2 - 1, size * 0.24, blend(theme.accent, theme.accent_2, 0.65), tags="brand")
    paint_round_rect(cv, x1 + 2, y1 + 1.2, x2 - 2, y1 + size * 0.28, size * 0.14, lighten(theme.accent, 0.28), tags="brand")
    draw_icon(cv, "translate", cx, cy, size * 0.58, "#FFFFFF", tags="brand")
