"""Fullscreen drag-to-select screenshot capture overlay (lazy-loads Pillow only when invoked)."""

from __future__ import annotations

import gc
import tkinter as tk
from typing import Callable

from ..ocr import pil_image_to_png_bytes
from ..win32_host import get_virtual_screen_rect, trim_working_set
from .widgets import paint_dot, paint_round_rect


class ScreenshotSnipOverlay:
    """Translucent fullscreen snipping overlay spanning all monitors."""

    def __init__(
        self,
        root: tk.Tk,
        on_captured: Callable[[bytes, int, int], None],
        on_cancel: Callable[[], None] | None = None,
    ) -> None:
        self.root = root
        self.on_captured = on_captured
        self.on_cancel = on_cancel
        self._active = False
        self._win: tk.Toplevel | None = None

    def start(self) -> None:
        if self._active:
            return
        self._active = True

        # Lazy import PIL so idle background RAM stays minimal
        from PIL import ImageEnhance, ImageGrab, ImageTk

        vx, vy, vw, vh = get_virtual_screen_rect()
        try:
            full_img = ImageGrab.grab(all_screens=True)
        except Exception:
            full_img = ImageGrab.grab()
            vx, vy = 0, 0
            vw, vh = full_img.size

        dim_img = ImageEnhance.Brightness(full_img).enhance(0.45)

        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.geometry(f"{vw}x{vh}+{vx}+{vy}")
        win.configure(cursor="crosshair", bg="black")
        self._win = win

        canvas = tk.Canvas(
            win,
            width=vw,
            height=vh,
            highlightthickness=0,
            bd=0,
            cursor="crosshair",
        )
        canvas.pack(fill="both", expand=True)

        tk_dim = ImageTk.PhotoImage(dim_img, master=win)
        tk_full = ImageTk.PhotoImage(full_img, master=win)
        canvas.create_image(0, 0, anchor="nw", image=tk_dim)

        # Keep strong references on window until closed
        win._img_refs = (tk_dim, tk_full, full_img, dim_img)  # type: ignore[attr-defined]

        # ---- Top instruction pill (rounded glass hint) ----
        hint_cx = vw // 2
        hint_cy = 36
        font_hint = ("Microsoft YaHei UI", 10)
        hint_text_id = canvas.create_text(
            hint_cx,
            hint_cy,
            text="拖拽框选需要识别翻译的文字区域  ·  右键 / ESC 取消",
            fill="#F0F3FF",
            font=font_hint,
            tags="hint",
        )
        bx1, by1, bx2, by2 = canvas.bbox(hint_text_id)
        pad_x, pad_y = 18, 9
        paint_round_rect(
            canvas,
            bx1 - pad_x,
            by1 - pad_y,
            bx2 + pad_x,
            by2 + pad_y,
            (by2 - by1 + pad_y * 2) / 2.0,
            "#141A30",
            tags="hint_bg",
        )
        # subtle accent hairline + top highlight
        hx1, hy1, hx2, hy2 = bx1 - pad_x, by1 - pad_y, bx2 + pad_x, by2 + pad_y
        canvas.create_line(hx1 + 18, hy1 + 1.2, hx2 - 18, hy1 + 1.2, fill="#3A447A", width=1, tags="hint_bg")
        # small accent dot before the text
        paint_dot(canvas, hx1 + 12.5, hint_cy, 5.0, "#7C8CFF", tags="hint_bg")
        canvas.tag_lower("hint_bg", hint_text_id)
        canvas.tag_raise("hint")

        state: dict = {
            "x0": 0,
            "y0": 0,
            "sel_ids": [],
            "crop_photo": None,
            "dragging": False,
        }

        def _clear_selection() -> None:
            for item in state["sel_ids"]:
                canvas.delete(item)
            state["sel_ids"] = []
            if state["crop_photo"] is not None:
                # keep python ref until replaced
                state["crop_photo"] = None

        def _cleanup() -> None:
            self._active = False
            if self._win and self._win.winfo_exists():
                self._win._img_refs = None  # type: ignore[attr-defined]
                self._win.destroy()
            self._win = None
            state["crop_photo"] = None
            gc.collect()
            trim_working_set()

        def _cancel(_e=None) -> None:
            _cleanup()
            if self.on_cancel:
                self.on_cancel()

        def _on_press(e) -> None:
            state["dragging"] = True
            state["x0"] = e.x
            state["y0"] = e.y
            canvas.delete("hint")
            canvas.delete("hint_bg")

        def _on_move(e) -> None:
            if not state["dragging"]:
                return
            x1, y1 = min(state["x0"], e.x), min(state["y0"], e.y)
            x2, y2 = max(state["x0"], e.x), max(state["y0"], e.y)
            w, h = x2 - x1, y2 - y1

            _clear_selection()

            if w >= 4 and h >= 4:
                # Show bright un-dimmed preview inside selection rectangle
                crop = full_img.crop((x1, y1, x2, y2))
                photo = ImageTk.PhotoImage(crop, master=win)
                state["crop_photo"] = photo
                img_id = canvas.create_image(x1, y1, anchor="nw", image=photo)
                state["sel_ids"].append(img_id)

            sel = state["sel_ids"]
            # Outer glow ring + crisp accent frame
            sel.append(canvas.create_rectangle(x1 - 3, y1 - 3, x2 + 3, y2 + 3, outline="#3E4BB0", width=2))
            sel.append(canvas.create_rectangle(x1, y1, x2, y2, outline="#9AA9FF", width=2))

            # Corner handles
            for hx, hy in ((x1, y1), (x2, y1), (x1, y2), (x2, y2)):
                sel.append(
                    canvas.create_rectangle(
                        hx - 4, hy - 4, hx + 4, hy + 4,
                        fill="#FFFFFF", outline="#5B63F5", width=2,
                    )
                )

            # Size badge pill
            label = f"{w} × {h}"
            label_y = y1 - 24 if y1 > 46 else y2 + 24
            label_y = max(20, min(vh - 20, label_y))
            t_id = canvas.create_text(
                x1 + 14, label_y, anchor="w", text=label,
                fill="#DDE3FF", font=("Consolas", 9, "bold"), tags="size_lbl_tmp",
            )
            tb = canvas.bbox(t_id)
            if tb:
                pill = canvas.create_rectangle(
                    tb[0] - 9, tb[1] - 5, tb[2] + 9, tb[3] + 5,
                    fill="#0B1020", outline="#39447A", width=1,
                )
                sel.append(pill)
                canvas.tag_raise(t_id)
                sel.append(t_id)
                canvas.itemconfigure(t_id, tags=())

        def _on_release(e) -> None:
            if not state["dragging"]:
                return
            state["dragging"] = False
            x1, y1 = min(state["x0"], e.x), min(state["y0"], e.y)
            x2, y2 = max(state["x0"], e.x), max(state["y0"], e.y)
            if (x2 - x1) < 10 or (y2 - y1) < 10:
                _cancel()
                return

            # Crop original crisp image before destroying overlay
            cropped = full_img.crop((x1, y1, x2, y2))
            png_bytes = pil_image_to_png_bytes(cropped)
            popup_x = vx + x2
            popup_y = vy + y2
            _cleanup()
            self.on_captured(png_bytes, popup_x, popup_y)

        canvas.bind("<ButtonPress-1>", _on_press)
        canvas.bind("<B1-Motion>", _on_move)
        canvas.bind("<ButtonRelease-1>", _on_release)
        canvas.bind("<Button-3>", _cancel)
        win.bind("<Escape>", _cancel)

        win.lift()
        try:
            win.focus_force()
        except Exception:
            pass
