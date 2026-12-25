"""Liquid-glass quick input & clipboard translate bar (Alt+I / tray click)."""

from __future__ import annotations

import tkinter as tk
from typing import Callable

from ..config import ConfigManager
from ..win32_host import get_clipboard_text, get_cursor_pos, get_monitor_work_area
from .theme import (
    apply_glass_window,
    apply_win11_window_style,
    dp,
    get_dpi_scale,
    get_theme,
)
from .widgets import PillButton, RoundedPanel, draw_brand_mark, sync_panels


class QuickInputBar:
    """Fast borderless input box shown when no text is selected or via Alt+I / tray click."""

    MAX_CHARS = 3000

    def __init__(
        self,
        root: tk.Tk,
        config: ConfigManager,
        on_submit: Callable[[str, int, int], None],
        on_trigger_ocr: Callable[[], None],
        on_open_settings: Callable[[], None],
    ) -> None:
        self.root = root
        self.config = config
        self.on_submit = on_submit
        self.on_trigger_ocr = on_trigger_ocr
        self.on_open_settings = on_open_settings
        self.win: tk.Toplevel | None = None
        self._text: tk.Text | None = None
        self._count_lbl: tk.Label | None = None
        self._clip_preview: str = ""

    def show(self, prefill_clipboard: bool = False) -> None:
        if self.win is not None and self.win.winfo_exists():
            self.win.destroy()

        t = get_theme(self.config.get("ui", "theme", default="dark"))
        s = get_dpi_scale(self.root)
        allow_blur = bool(self.config.get("ui", "blur", default=True))

        win = tk.Toplevel(self.root)
        win.withdraw()
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        apply_glass_window(win, t, opacity=0.97, allow_blur=allow_blur)

        outer = tk.Frame(win, bg=t.win_tint, padx=dp(s, 14), pady=dp(s, 12))
        outer.pack(fill="both", expand=True)

        # ---- Header ----
        hdr = tk.Frame(outer, bg=t.win_tint)
        hdr.pack(fill="x", pady=(0, dp(s, 10)))

        brand_cv = tk.Canvas(
            hdr, width=dp(s, 26), height=dp(s, 26), bg=t.win_tint, highlightthickness=0, bd=0
        )
        brand_cv.pack(side="left", padx=(0, dp(s, 4)))
        draw_brand_mark(brand_cv, dp(s, 13), dp(s, 13), dp(s, 24), t)

        tk.Label(
            hdr,
            text="快速翻译",
            bg=t.win_tint,
            fg=t.text,
            font=(t.font_family, 10, "bold"),
        ).pack(side="left", padx=(0, dp(s, 8)))

        tk.Label(
            hdr,
            text="Alt + I",
            bg=t.btn_bg,
            fg=t.text_secondary,
            font=(t.font_family, 7, "bold"),
            padx=dp(s, 6),
            pady=dp(s, 1),
        ).pack(side="left")

        hk_ocr = self.config.get("hotkeys", "screenshot_ocr", default="Alt+S")

        PillButton(
            hdr, "", self.hide, t, kind="neutral", icon="close", icon_size=dp(s, 12),
            width=dp(s, 28), height=dp(s, 28), padx=0, pady=0, radius=dp(s, 9),
        ).pack(side="right", padx=(dp(s, 4), 0))
        PillButton(
            hdr, "", self._open_settings, t, kind="neutral", icon="gear", icon_size=dp(s, 13),
            width=dp(s, 28), height=dp(s, 28), padx=0, pady=0, radius=dp(s, 9),
        ).pack(side="right", padx=(dp(s, 4), 0))
        PillButton(
            hdr,
            f"截图 OCR  {hk_ocr}",
            self._start_ocr,
            t,
            kind="neutral",
            icon="camera",
            icon_size=dp(s, 12),
            font_size=8,
            padx=dp(s, 10),
            pady=dp(s, 4),
            radius=dp(s, 999),
        ).pack(side="right", padx=(dp(s, 4), 0))

        # ---- Footer action bar (packed BEFORE input card so buttons never clip) ----
        foot = tk.Frame(outer, bg=t.win_tint)
        foot.pack(side="bottom", fill="x", pady=(dp(s, 10), 0))

        tk.Label(
            foot,
            text="Enter 翻译 · Shift+Enter 换行 · ESC 取消",
            bg=t.win_tint,
            fg=t.text_muted,
            font=(t.font_family, 8),
        ).pack(side="left")

        PillButton(
            foot,
            "翻译",
            self._submit,
            t,
            kind="primary",
            icon="enter",
            icon_side="right",
            icon_size=dp(s, 12),
            font_size=9,
            bold=True,
            padx=dp(s, 14),
            pady=dp(s, 5),
            radius=dp(s, 999),
        ).pack(side="right", padx=(dp(s, 8), 0))

        clip = (get_clipboard_text() or "").strip()
        self._clip_preview = clip
        if clip:
            snippet = clip.replace("\n", " ").replace("\r", " ")[:14]
            if len(clip) > 14:
                snippet += "…"
            PillButton(
                foot,
                f"译剪贴板「{snippet}」",
                self._translate_clipboard,
                t,
                kind="soft",
                icon="clipboard",
                icon_size=dp(s, 12),
                font_size=8,
                padx=dp(s, 10),
                pady=dp(s, 4),
                radius=dp(s, 999),
            ).pack(side="right")

        # ---- Input card (focused inset glass) ----
        card = RoundedPanel(
            outer,
            radius=dp(s, 16),
            fill=t.inset,
            stroke=t.accent_line,
            padding=(dp(s, 12), dp(s, 10)),
            auto_height=False,
            highlight=False,
        )
        card.pack(fill="both", expand=True)

        txt = tk.Text(
            card.body,
            bg=t.inset,
            fg=t.text,
            insertbackground=t.text,
            selectbackground=t.select_bg,
            selectforeground=t.text,
            font=(t.font_family, 11),
            relief="flat",
            wrap="word",
            width=42,
            height=3,
            borderwidth=0,
            highlightthickness=0,
            padx=0,
            pady=0,
            spacing1=2,
            spacing3=3,
        )
        txt.pack(fill="both", expand=True)
        self._text = txt

        meta = tk.Frame(card.body, bg=t.inset)
        meta.pack(fill="x", pady=(dp(s, 6), 0))
        tk.Label(
            meta,
            text="支持多行输入 · 最多 3000 字符",
            bg=t.inset,
            fg=t.text_muted,
            font=(t.font_family, 8),
        ).pack(side="left")
        self._count_lbl = tk.Label(
            meta,
            text="0 / 3000",
            bg=t.inset,
            fg=t.text_muted,
            font=(t.font_family, 8),
        )
        self._count_lbl.pack(side="right")

        if prefill_clipboard and clip:
            txt.insert("1.0", clip[: self.MAX_CHARS])
            txt.tag_add("sel", "1.0", "end")
        self._update_count()

        txt.bind("<<Modified>>", self._on_modified)
        txt.bind("<Return>", self._on_enter)
        txt.bind("<Shift-Return>", lambda _e: None)
        win.bind("<Escape>", lambda _e: self.hide())
        win.bind("<FocusOut>", self._on_focus_out)

        win.update_idletasks()
        sync_panels(win)
        win.update_idletasks()
        cx, cy = get_cursor_pos()
        left, top, right, bottom = get_monitor_work_area(cx, cy)
        mon_w, mon_h = right - left, bottom - top

        width = min(int(mon_w * 0.85), max(dp(s, 580), win.winfo_reqwidth() + dp(s, 16)))
        height = min(int(mon_h * 0.60), max(dp(s, 220), win.winfo_reqheight() + dp(s, 12)))
        px = left + (mon_w - width) // 2
        py = top + max(dp(s, 60), mon_h // 5)
        win.geometry(f"{width}x{height}+{px}+{py}")

        self.win = win
        apply_win11_window_style(win, dark=(t.name == "dark"), rounded=True)
        win.deiconify()
        win.lift()
        try:
            win.focus_force()
            txt.focus_set()
        except Exception:
            pass

    def _on_modified(self, _event=None) -> None:
        if self._text is not None and self._text.edit_modified():
            self._text.edit_modified(False)
            self._update_count()

    def _update_count(self) -> None:
        if self._text is None or self._count_lbl is None:
            return
        try:
            n = len(self._text.get("1.0", "end-1c"))
        except tk.TclError:
            return
        self._count_lbl.configure(text=f"{n} / {self.MAX_CHARS}")

    def hide(self) -> None:
        if self.win and self.win.winfo_exists():
            self.win.destroy()
        self.win = None
        self._text = None
        self._count_lbl = None

    def _on_enter(self, event) -> str | None:
        if event.state & 0x0001:  # Shift held -> allow newline
            return None
        self._submit()
        return "break"

    def _submit(self) -> None:
        if not self._text:
            return
        content = self._text.get("1.0", "end").strip()[: self.MAX_CHARS]
        if not content:
            return
        px = self.win.winfo_x() + 30 if self.win else 400
        py = self.win.winfo_y() + 20 if self.win else 200
        self.hide()
        self.on_submit(content, px, py)

    def _translate_clipboard(self) -> None:
        clip = (get_clipboard_text() or "").strip()
        if not clip:
            return
        px = self.win.winfo_x() + 30 if self.win else 400
        py = self.win.winfo_y() + 20 if self.win else 200
        self.hide()
        self.on_submit(clip[: self.MAX_CHARS], px, py)

    def _start_ocr(self) -> None:
        self.hide()
        self.root.after(120, self.on_trigger_ocr)

    def _open_settings(self) -> None:
        self.hide()
        self.on_open_settings()

    def _on_focus_out(self, _event) -> None:
        if self.win and self.win.winfo_exists():
            self.win.after(90, self._check_blur)

    def _check_blur(self) -> None:
        if self.win and self.win.winfo_exists():
            if self.win.focus_displayof() is None:
                self.hide()
