"""Anti-aliased raster helpers for Tk Canvas widgets (lazy Pillow + supersampling).

Tk 8.6's Canvas has no anti-aliasing, so rounded corners, pills and vector line
icons come out visibly jagged ("像素感"). We rasterise those few primitives with
Pillow at 3-4x and downsample with Lanczos, then place the resulting transparent
images as Canvas image items.

Pillow is imported lazily on first use so the tray/hotkey idle path keeps its
original footprint; if Pillow is unavailable callers fall back to the old
Canvas-primitive drawing.
"""

from __future__ import annotations

import math
import tkinter as tk
from collections import OrderedDict
from typing import Any

from .theme import blend, hex_to_rgb, lighten

_CACHE: "OrderedDict[tuple, Any]" = OrderedDict()
_CACHE_MAX = 420
_CACHE_PIXELS = 0
_CACHE_PIXEL_BUDGET = 6_000_000  # ~24 MB of RGBA bitmaps worst case
_pil_mods: tuple | None = None
_pil_loaded = False


def _pil():
    global _pil_mods, _pil_loaded
    if not _pil_loaded:
        _pil_loaded = True
        try:
            from PIL import Image, ImageDraw, ImageTk  # type: ignore

            _pil_mods = (Image, ImageDraw, ImageTk)
        except Exception:
            _pil_mods = None
    return _pil_mods


def pil_available() -> bool:
    return _pil() is not None


def _lanczos(Image):
    return getattr(getattr(Image, "Resampling", Image), "LANCZOS")


def _rgba(color: str, alpha: int = 255) -> tuple[int, int, int, int]:
    r, g, b = hex_to_rgb(color)
    return (r, g, b, max(0, min(255, int(alpha))))


def _cache_get(key):
    img = _CACHE.get(key)
    if img is not None:
        _CACHE.move_to_end(key)
    return img


def _img_pixels(img) -> int:
    try:
        return int(img.width) * int(img.height)
    except Exception:
        return 0


def _cache_put(key, img) -> None:
    global _CACHE_PIXELS
    old = _CACHE.pop(key, None)
    if old is not None:
        _CACHE_PIXELS -= _img_pixels(old)
    _CACHE[key] = img
    _CACHE_PIXELS += _img_pixels(img)
    while _CACHE and (len(_CACHE) > _CACHE_MAX or _CACHE_PIXELS > _CACHE_PIXEL_BUDGET):
        _, dropped = _CACHE.popitem(last=False)
        _CACHE_PIXELS -= _img_pixels(dropped)
    if _CACHE_PIXELS < 0:
        _CACHE_PIXELS = 0


# ---------------------------------------------------------------------------
# PhotoImage plumbing (one Tk image per Canvas slot; old refs are dropped on
# redraw so Tk frees them)
# ---------------------------------------------------------------------------


def clear_refs(cv: tk.Misc) -> None:
    """Drop per-redraw PhotoImage references for ``cv`` (call right after delete)."""
    try:
        setattr(cv, "_aa_refs", [])
    except Exception:
        pass


def _attach_photo(cv: tk.Misc, img) -> Any | None:
    mods = _pil()
    if mods is None:
        return None
    _, _, ImageTk = mods
    try:
        photo = ImageTk.PhotoImage(img, master=cv)
    except Exception:
        return None
    refs = getattr(cv, "_aa_refs", None)
    if not isinstance(refs, list):
        refs = []
        try:
            setattr(cv, "_aa_refs", refs)
        except Exception:
            return photo
    refs.append(photo)
    return photo


def _supersample(w: int, h: int) -> int:
    area = w * h
    if area <= 60000:
        return 4
    if area <= 220000:
        return 3
    return 2


# ---------------------------------------------------------------------------
# Rounded rectangles / pills
# ---------------------------------------------------------------------------


def round_rect_image(
    w: int,
    h: int,
    radius: float,
    fill: str,
    stroke: str | None = None,
    stroke_w: float = 1.0,
    highlight: str | None = None,
):
    """Return a cached RGBA image of a (possibly stroked) rounded rectangle."""
    w = max(1, int(round(w)))
    h = max(1, int(round(h)))
    r = max(0.0, min(float(radius), w / 2.0, h / 2.0))
    key = (
        "rr",
        w,
        h,
        round(r, 2),
        fill.lower(),
        (stroke or "").lower(),
        round(float(stroke_w), 2) if stroke else 0.0,
        (highlight or "").lower(),
    )
    img = _cache_get(key)
    if img is not None:
        return img
    mods = _pil()
    if mods is None:
        return None
    Image, ImageDraw, _ = mods

    s = _supersample(w, h)
    big = Image.new("RGBA", (w * s, h * s), (0, 0, 0, 0))
    d = ImageDraw.Draw(big)
    bbox = [0, 0, w * s - 1, h * s - 1]
    rad = r * s
    if stroke and stroke_w > 0:
        d.rounded_rectangle(
            bbox,
            radius=rad,
            fill=_rgba(fill),
            outline=_rgba(stroke),
            width=max(1, int(round(float(stroke_w) * s))),
        )
    elif fill:
        d.rounded_rectangle(bbox, radius=rad, fill=_rgba(fill))
    if highlight:
        x_inset = max(r * 0.85, 1.0)
        x1 = int(round(x_inset * s))
        x2 = int(round((w - x_inset) * s))
        y = int(round(1.25 * s))
        if x2 - x1 > 2 and h > 4:
            d.line([x1, y, x2, y], fill=_rgba(highlight, 220), width=max(1, s))
    img = big.resize((w, h), _lanczos(Image))
    _cache_put(key, img)
    return img


def attach_round_rect(
    cv: tk.Canvas,
    w: float,
    h: float,
    radius: float,
    fill: str,
    stroke: str | None = None,
    stroke_w: float = 1.0,
    highlight: str | None = None,
):
    """Build (or reuse) a rounded-rect PhotoImage and keep it alive on ``cv``."""
    img = round_rect_image(w, h, radius, fill, stroke, stroke_w, highlight)
    if img is None:
        return None
    return _attach_photo(cv, img)


# ---------------------------------------------------------------------------
# Vector line icons (24x24 design grid)
# ---------------------------------------------------------------------------


class _Painter:
    """Draws 24-grid icon primitives into a supersampled ImageDraw canvas."""

    def __init__(self, draw, ox: float, oy: float, ss: int, grid_scale: float, color: str, lw_screen: float):
        self.d = draw
        self.ss = ss
        self.g = grid_scale * ss  # painter px per grid unit
        self.ox = ox
        self.oy = oy
        self.col = _rgba(color)
        self.lw = max(1.0, float(lw_screen) * ss)

    def X(self, v: float) -> float:
        return self.ox + v * self.g

    def Y(self, v: float) -> float:
        return self.oy + v * self.g

    def _dot(self, x: float, y: float, width: float, fill) -> None:
        r = width / 2.0
        self.d.ellipse([x - r, y - r, x + r, y + r], fill=fill)

    def ln(self, *vals: float) -> None:
        pts = [(self.X(vals[i]), self.Y(vals[i + 1])) for i in range(0, len(vals) - 1, 2)]
        if len(pts) < 2:
            return
        w = int(round(self.lw))
        self.d.line(pts, fill=self.col, width=w, joint="curve")
        for x, y in pts:
            self._dot(x, y, self.lw, self.col)

    def oval(self, vx: float, vy: float, r: float) -> None:
        pad = self.lw / 2.0
        box = [self.X(vx - r) - pad, self.Y(vy - r) - pad, self.X(vx + r) + pad, self.Y(vy + r) + pad]
        self.d.ellipse(box, outline=self.col, width=int(round(self.lw)))

    def fill_oval(self, vx1: float, vy1: float, vx2: float, vy2: float) -> None:
        self.d.ellipse([self.X(vx1), self.Y(vy1), self.X(vx2), self.Y(vy2)], fill=self.col)

    def arc(self, x1: float, y1: float, x2: float, y2: float, start: float, extent: float) -> None:
        w = max(1.0, self.lw)
        pad = w / 2.0
        box = [self.X(x1) - pad, self.Y(y1) - pad, self.X(x2) + pad, self.Y(y2) + pad]
        # Tk angles run counter-clockwise (visual) from 3 o'clock; Pillow runs clockwise.
        s = (-(start + extent)) % 360.0
        e = (-start) % 360.0
        if e <= s:
            e += 360.0
        self.d.arc(box, start=s, end=e, fill=self.col, width=int(round(w)))
        # round caps on the original (mid-line) ellipse
        cx = (self.X(x1) + self.X(x2)) / 2.0
        cy = (self.Y(y1) + self.Y(y2)) / 2.0
        rx = (self.X(x2) - self.X(x1)) / 2.0
        ry = (self.Y(y2) - self.Y(y1)) / 2.0
        for ang in (start, start + extent):
            a = math.radians(ang)
            px = cx + rx * math.cos(a)
            py = cy - ry * math.sin(a)
            self._dot(px, py, w, self.col)

    def rect(self, vx1: float, vy1: float, vx2: float, vy2: float, radius: float = 0.0, fill: str = "") -> None:
        f = _rgba(fill) if fill else None
        w = int(round(self.lw))
        pad = self.lw / 2.0
        box = [self.X(vx1) - pad, self.Y(vy1) - pad, self.X(vx2) + pad, self.Y(vy2) + pad]
        if radius > 0:
            self.d.rounded_rectangle(box, radius=radius * self.g + pad, outline=self.col, fill=f, width=w)
        else:
            self.d.rectangle(box, outline=self.col, fill=f, width=w)

    def frect(self, vx1: float, vy1: float, vx2: float, vy2: float, radius: float) -> None:
        self.d.rounded_rectangle(
            [self.X(vx1), self.Y(vy1), self.X(vx2), self.Y(vy2)],
            radius=radius * self.g,
            fill=self.col,
        )

    def dot(self, vx: float, vy: float, diameter_screen: float) -> None:
        self._dot(self.X(vx), self.Y(vy), max(1.0, diameter_screen * self.ss), self.col)


def _paint_icon(p: _Painter, name: str, size_screen: float, lw_screen: float) -> None:
    """Port of the original Canvas icon set using the antialiased painter."""
    ln = p.ln
    oval = p.oval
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
        p.arc(4, 4, 20, 20, 55, 275)
        ln(20, 4, 20, 9)
        ln(20, 4, 15, 4)
    elif name == "pin":
        ln(9, 3.5, 15, 3.5, 14, 10, 17.5, 13.5, 6.5, 13.5, 10, 10, 9, 3.5)
        ln(12, 13.5, 12, 20.5)
    elif name == "gear":
        ln(4, 6.5, 20, 6.5)
        ln(4, 12, 20, 12)
        ln(4, 17.5, 20, 17.5)
        knob = max(lw_screen * 2.0, size_screen * 0.17)
        for kx, ky in ((9, 6.5), (15, 12), (7.5, 17.5)):
            p.dot(kx, ky, knob)
    elif name == "copy":
        p.rect(8.5, 8.5, 20, 20, radius=2.6)
        ln(5, 15, 5, 6.5, 6.5, 5, 15, 5)
    elif name == "check":
        ln(5, 12.5, 10, 17.5, 19, 7)
    elif name == "sound":
        ln(4, 9.5, 8, 9.5, 13, 5.5, 13, 18.5, 8, 14.5, 4, 14.5, 4, 9.5)
        p.arc(12, 8, 18, 16, -55, 110)
        p.arc(13, 5, 22, 19, -52, 104)
    elif name == "stop":
        p.frect(6.5, 6.5, 17.5, 17.5, 2.2)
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
        p.rect(3, 7, 21, 19, radius=2.2)
        ln(8, 7, 9.6, 4.5, 14.4, 4.5, 16, 7)
        oval(12, 13, 3.1)
    elif name == "clipboard":
        p.rect(6, 5, 18, 21, radius=2)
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
        p.fill_oval(11.1, 6.8, 12.9, 8.6)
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
        # top ellipse (outline) + side rails + two bottom arcs
        pad = p.lw / 2.0
        p.d.ellipse(
            [p.X(4) - pad, p.Y(4) - pad, p.X(20) + pad, p.Y(10) + pad],
            outline=p.col,
            width=int(round(p.lw)),
        )
        ln(4, 7, 4, 17)
        ln(20, 7, 20, 17)
        p.arc(4, 11, 20, 17, 180, 180)
        p.arc(4, 14.5, 20, 20.5, 180, 180)
    else:
        oval(12, 12, 8)


def icon_image(name: str, size: float, color: str, lw: float):
    """Return (RGBA image, side) for a line icon, cached by visual parameters."""
    base = max(8, int(round(float(size))))
    side = base + 2
    key = ("icon", name, base, color.lower(), round(float(lw), 3))
    img = _cache_get(key)
    if img is not None:
        return img, side
    mods = _pil()
    if mods is None:
        return None, side
    Image, ImageDraw, _ = mods
    ss = 4
    px = side * ss
    canvas = Image.new("RGBA", (px, px), (0, 0, 0, 0))
    d = ImageDraw.Draw(canvas)
    grid_scale = base / 24.0
    painter = _Painter(d, ox=1.0 * ss, oy=1.0 * ss, ss=ss, grid_scale=grid_scale, color=color, lw_screen=lw)
    _paint_icon(painter, name, base, lw)
    img = canvas.resize((side, side), _lanczos(Image))
    _cache_put(key, img)
    return img, side


def icon_photo(cv: tk.Canvas, name: str, size: float, color: str, lw: float):
    img, side = icon_image(name, size, color, lw)
    if img is None:
        return None, side
    return _attach_photo(cv, img), side


# ---------------------------------------------------------------------------
# Brand mark (gradient rounded square + white translate glyph)
# ---------------------------------------------------------------------------


def brand_image(size: float, theme):
    """Return (RGBA image, side) for the app logo; includes a 2px glow margin."""
    base = max(12, int(round(float(size))))
    side = base + 4
    key = ("brand", base, theme.name, theme.accent, theme.accent_2, theme.win_tint)
    img = _cache_get(key)
    if img is not None:
        return img, side
    mods = _pil()
    if mods is None:
        return None, side
    Image, ImageDraw, _ = mods
    ss = 4
    px = side * ss
    canvas = Image.new("RGBA", (px, px), (0, 0, 0, 0))
    d = ImageDraw.Draw(canvas)

    # soft glow underneath
    glow = blend(theme.win_tint, theme.accent, 0.35)
    d.rounded_rectangle(
        [0.4 * ss, 0.8 * ss, (side - 0.4) * ss - 1, (side - 0.2) * ss - 1],
        radius=base * 0.34 * ss,
        fill=_rgba(glow, 150),
    )

    # gradient tile masked by a rounded rectangle
    x0, y0 = 2 * ss, 2 * ss
    size_px = base * ss
    grad = Image.new("RGBA", (size_px, size_px), (0, 0, 0, 0))
    top = lighten(theme.accent, 0.22)
    bottom = blend(theme.accent, theme.accent_2, 0.85)
    tr, tg, tb = hex_to_rgb(top)
    br, bg, bb = hex_to_rgb(bottom)
    gpx = grad.load()
    for yy in range(size_px):
        t = yy / max(1, size_px - 1)
        row = (int(round(tr + (br - tr) * t)), int(round(tg + (bg - tg) * t)), int(round(tb + (bb - tb) * t)), 255)
        for xx in range(size_px):
            gpx[xx, yy] = row
    mask = Image.new("L", (size_px, size_px), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [0, 0, size_px - 1, size_px - 1], radius=base * 0.3 * ss, fill=255
    )
    canvas.paste(grad, (x0, y0), mask)

    # inner top highlight ring sheen
    d = ImageDraw.Draw(canvas)
    d.rounded_rectangle(
        [x0 + 0.6 * ss, y0 + 0.6 * ss, x0 + size_px - 0.6 * ss, y0 + size_px - 0.6 * ss],
        radius=base * 0.29 * ss,
        outline=_rgba("#FFFFFF", 70),
        width=max(1, int(round(0.8 * ss))),
    )

    # white translate glyph (same 58% proportion as the original Canvas mark)
    glyph = base * 0.58
    sx = glyph / 24.0
    ox = x0 + (size_px - glyph * ss) / 2.0
    oy = y0 + (size_px - glyph * ss) / 2.0
    painter = _Painter(d, ox=ox, oy=oy, ss=ss, grid_scale=sx, color="#FFFFFF", lw_screen=max(1.25, glyph / 10.5))
    _paint_icon(painter, "translate", glyph, painter.lw / ss)

    img = canvas.resize((side, side), _lanczos(Image))
    _cache_put(key, img)
    return img, side


def brand_photo(cv: tk.Canvas, size: float, theme):
    img, side = brand_image(size, theme)
    if img is None:
        return None, side
    return _attach_photo(cv, img), side


def dot_photo(cv: tk.Canvas, diameter: float, color: str):
    """Anti-aliased filled circle of ``diameter`` physical pixels."""
    d = max(2, int(round(float(diameter))))
    key = ("dot", d, color.lower())
    img = _cache_get(key)
    if img is None:
        mods = _pil()
        if mods is None:
            return None
        Image, ImageDraw, _ = mods
        ss = 4
        canvas = Image.new("RGBA", (d * ss, d * ss), (0, 0, 0, 0))
        ImageDraw.Draw(canvas).ellipse([0, 0, d * ss - 1, d * ss - 1], fill=_rgba(color))
        img = canvas.resize((d, d), _lanczos(Image))
        _cache_put(key, img)
    return _attach_photo(cv, img)
