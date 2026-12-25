"""Liquid-glass floating translation popup with streaming, TTS, cache badge, and pinning."""

from __future__ import annotations

import tkinter as tk
from typing import Callable

from ..config import ConfigManager
from ..lang import TARGET_LANGUAGES, lang_label, normalize_text
from ..pricing import format_cost, format_tokens
from ..translators import ENGINE_LABELS, TranslationResult
from ..win32_host import get_monitor_work_area, set_clipboard_text
from .theme import (
    Theme,
    apply_glass_window,
    apply_win11_window_style,
    dp,
    get_dpi_scale,
    get_theme,
)
from .widgets import (
    GlassBadge,
    PillButton,
    RoundedPanel,
    draw_brand_mark,
    make_theme_menu,
    sync_panels,
)


class FloatingPopup:
    """Modern DPI-aware floating translation card positioned near the cursor."""

    def __init__(
        self,
        root: tk.Tk,
        config: ConfigManager,
        on_retranslate: Callable[[str, str, str, bool], None],
        on_speak: Callable[[str, str, str], None],
        on_stop_speak: Callable[[], None],
        on_open_settings: Callable[[], None],
        on_suppress_clipboard: Callable[[float], None],
    ) -> None:
        self.root = root
        self.config = config
        self.on_retranslate = on_retranslate
        self.on_speak = on_speak
        self.on_stop_speak = on_stop_speak
        self.on_open_settings = on_open_settings
        self.on_suppress_clipboard = on_suppress_clipboard

        self.win: tk.Toplevel | None = None
        self.theme: Theme = get_theme(config.get("ui", "theme", default="dark"))
        self._scale: float = 1.0
        self.pinned = False
        self._suppress_focus_out = False
        self._drag_x = 0
        self._drag_y = 0

        self._source_text = ""
        self._translated_text = ""
        self._detected_lang = "auto"
        self._target_lang = config.get("target_lang", default="auto")
        self._engine = config.get("engine", default="bing")
        self._speaking_tag: str | None = None
        self._src_focused = False
        self._src_dirty = False
        self._ocr_loading = False
        self._updating_src = False
        self._base_status_text = "ESC 关闭 · 自动缓存 · 点原文可编辑"

        # Widget refs
        self._btn_engine: PillButton | None = None
        self._btn_target: PillButton | None = None
        self._badge: GlassBadge | None = None
        self._btn_pin: PillButton | None = None
        self._src_card: RoundedPanel | None = None
        self._src_lang_lbl: tk.Label | None = None
        self._tgt_lang_lbl: tk.Label | None = None
        self._src_box: tk.Text | None = None
        self._tgt_box: tk.Text | None = None
        self._btn_edit_src: PillButton | None = None
        self._btn_speak_src: PillButton | None = None
        self._btn_speak_tgt: PillButton | None = None
        self._btn_copy_src: PillButton | None = None
        self._btn_copy_tgt: PillButton | None = None
        self._status_lbl: tk.Label | None = None

    @property
    def is_visible(self) -> bool:
        return (
            self.win is not None
            and self.win.winfo_exists()
            and bool(self.win.winfo_viewable())
        )

    def _build_window(self) -> None:
        if self.win is not None and self.win.winfo_exists():
            self.win.destroy()

        self.theme = get_theme(self.config.get("ui", "theme", default="dark"))
        t = self.theme
        self._scale = get_dpi_scale(self.root)
        s = self._scale

        font_sz = int(self.config.get("ui", "font_size", default=10))
        opacity = float(self.config.get("ui", "opacity", default=0.96))
        allow_blur = bool(self.config.get("ui", "blur", default=True))

        win = tk.Toplevel(self.root)
        win.withdraw()
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        apply_glass_window(win, t, opacity=opacity, allow_blur=allow_blur)

        outer = tk.Frame(win, bg=t.win_tint, padx=dp(s, 14), pady=dp(s, 12))
        outer.pack(fill="both", expand=True)

        # ---- Header bar (draggable) ----
        header = tk.Frame(outer, bg=t.win_tint)
        header.pack(fill="x", pady=(0, dp(s, 10)))

        brand_cv = tk.Canvas(
            header,
            width=dp(s, 28),
            height=dp(s, 28),
            bg=t.win_tint,
            highlightthickness=0,
            bd=0,
            cursor="fleur",
        )
        brand_cv.pack(side="left", padx=(0, dp(s, 4)))
        draw_brand_mark(brand_cv, dp(s, 14), dp(s, 14), dp(s, 26), t)

        title_lbl = tk.Label(
            header,
            text="轻译",
            bg=t.win_tint,
            fg=t.text,
            font=(t.font_family, 10, "bold"),
            cursor="fleur",
        )
        title_lbl.pack(side="left", padx=(0, dp(s, 8)))

        self._btn_engine = PillButton(
            header,
            f"{ENGINE_LABELS.get(self._engine, self._engine)}",
            self._open_engine_menu,
            t,
            kind="soft",
            icon="chevron_down",
            icon_side="right",
            icon_size=dp(s, 10),
            font_size=8,
            padx=dp(s, 10),
            pady=dp(s, 3),
            radius=dp(s, 999),
        )
        self._btn_engine.pack(side="left", padx=(0, dp(s, 6)))

        self._btn_target = PillButton(
            header,
            f"→ {self._target_display()}",
            self._open_target_menu,
            t,
            kind="neutral",
            icon="chevron_down",
            icon_side="right",
            icon_size=dp(s, 10),
            font_size=8,
            padx=dp(s, 10),
            pady=dp(s, 3),
            radius=dp(s, 999),
        )
        self._btn_target.pack(side="left")

        # Right-side icon buttons (packed right-to-left: close, settings, pin, refresh)
        btn_close = PillButton(
            header, "", self.hide, t, kind="neutral", icon="close", icon_size=dp(s, 12),
            width=dp(s, 28), height=dp(s, 28), padx=0, pady=0, radius=dp(s, 9),
        )
        btn_close.pack(side="right", padx=(dp(s, 4), 0))

        btn_settings = PillButton(
            header, "", self._click_settings, t, kind="neutral", icon="gear", icon_size=dp(s, 13),
            width=dp(s, 28), height=dp(s, 28), padx=0, pady=0, radius=dp(s, 9),
        )
        btn_settings.pack(side="right", padx=(dp(s, 4), 0))

        self._btn_pin = PillButton(
            header, "", self._toggle_pin, t, kind="neutral", icon="pin", icon_size=dp(s, 13),
            width=dp(s, 28), height=dp(s, 28), padx=0, pady=0, radius=dp(s, 9),
        )
        self._btn_pin.pack(side="right", padx=(dp(s, 4), 0))

        btn_refresh = PillButton(
            header, "", self._force_refresh, t, kind="neutral", icon="refresh", icon_size=dp(s, 13),
            width=dp(s, 28), height=dp(s, 28), padx=0, pady=0, radius=dp(s, 9),
        )
        btn_refresh.pack(side="right", padx=(dp(s, 4), 0))

        for w in (header, title_lbl, brand_cv):
            w.bind("<ButtonPress-1>", self._start_drag)
            w.bind("<B1-Motion>", self._do_drag)

        # ---- Footer status (packed BEFORE expanding cards so it never clips) ----
        footer = tk.Frame(outer, bg=t.win_tint)
        footer.pack(side="bottom", fill="x", pady=(dp(s, 8), 0))

        key_esc = tk.Label(
            footer,
            text="ESC",
            bg=t.btn_bg,
            fg=t.text_secondary,
            font=(t.font_family, 7, "bold"),
            padx=dp(s, 6),
            pady=dp(s, 1),
        )
        key_esc.pack(side="right", padx=(dp(s, 4), 0))
        lbl_esc = tk.Label(
            footer,
            text="关闭",
            bg=t.win_tint,
            fg=t.text_muted,
            font=(t.font_family, 8),
        )
        lbl_esc.pack(side="right")

        self._status_lbl = tk.Label(
            footer,
            text=self._base_status_text,
            bg=t.win_tint,
            fg=t.text_muted,
            font=(t.font_family, 8),
            anchor="w",
        )
        self._status_lbl.pack(side="left", fill="x", expand=True)

        # ---- Source Card (inset glass) ----
        src_card = RoundedPanel(
            outer,
            radius=dp(s, 16),
            fill=t.inset,
            stroke=t.glass_stroke,
            padding=(dp(s, 12), dp(s, 10)),
            auto_height=True,
        )
        src_card.pack(fill="x", pady=(0, dp(s, 8)))
        self._src_card = src_card

        src_bar = tk.Frame(src_card.body, bg=t.inset)
        src_bar.pack(fill="x", pady=(0, dp(s, 6)))

        self._src_lang_lbl = tk.Label(
            src_bar,
            text="原文",
            bg=t.inset,
            fg=t.text_muted,
            font=(t.font_family, 8, "bold"),
        )
        self._src_lang_lbl.pack(side="left")

        self._btn_copy_src = PillButton(
            src_bar, "复制", self._copy_source, t, kind="neutral", icon="copy",
            icon_size=dp(s, 11), font_size=8, padx=dp(s, 8), pady=dp(s, 3), radius=dp(s, 8),
        )
        self._btn_copy_src.pack(side="right", padx=(dp(s, 5), 0))

        self._btn_speak_src = PillButton(
            src_bar, "朗读", self._speak_source, t, kind="neutral", icon="sound",
            icon_size=dp(s, 11), font_size=8, padx=dp(s, 8), pady=dp(s, 3), radius=dp(s, 8),
        )
        self._btn_speak_src.pack(side="right", padx=(dp(s, 5), 0))

        self._btn_edit_src = PillButton(
            src_bar, "编辑", self._on_src_action_click, t, kind="neutral", icon="edit",
            icon_size=dp(s, 11), font_size=8, padx=dp(s, 8), pady=dp(s, 3), radius=dp(s, 8),
        )
        self._btn_edit_src.pack(side="right")

        self._src_box = tk.Text(
            src_card.body,
            bg=t.inset,
            fg=t.text_secondary,
            insertbackground=t.text,
            selectbackground=t.select_bg,
            selectforeground=t.text,
            font=(t.font_family, max(9, font_sz - 1)),
            relief="flat",
            wrap="word",
            width=36,
            height=2,
            borderwidth=0,
            highlightthickness=0,
            padx=0,
            pady=0,
            spacing1=1,
            spacing3=2,
            undo=True,
            autoseparators=True,
            maxundo=-1,
        )
        self._src_box.pack(fill="x")
        self._src_box.bind("<FocusIn>", self._on_src_focus_in)
        self._src_box.bind("<FocusOut>", self._on_src_focus_out)
        self._src_box.bind("<<Modified>>", self._on_src_modified)
        self._src_box.bind("<Return>", self._on_src_enter)
        self._src_box.bind("<KP_Enter>", self._on_src_enter)
        self._src_box.bind("<Control-Return>", self._on_src_ctrl_enter)
        self._src_box.bind("<Control-a>", self._on_src_select_all)
        self._src_box.bind("<Control-A>", self._on_src_select_all)
        self._src_box.bind("<<Copy>>", lambda _e: self.on_suppress_clipboard(0.8))
        self._src_box.bind("<<Cut>>", lambda _e: self.on_suppress_clipboard(0.8))
        self._src_box.bind("<Button-3>", self._open_src_context_menu)
        self._src_focused = False
        self._src_dirty = False

        # ---- Translated Card (regular glass) ----
        tgt_card = RoundedPanel(
            outer,
            radius=dp(s, 16),
            fill=t.surface,
            stroke=t.glass_stroke,
            padding=(dp(s, 14), dp(s, 12)),
            auto_height=False,
        )
        tgt_card.pack(fill="both", expand=True)

        tgt_bar = tk.Frame(tgt_card.body, bg=t.surface)
        tgt_bar.pack(fill="x", pady=(0, dp(s, 8)))

        tgt_left = tk.Frame(tgt_bar, bg=t.surface)
        tgt_left.pack(side="left")

        self._tgt_lang_lbl = tk.Label(
            tgt_left,
            text="译文",
            bg=t.surface,
            fg=t.accent_line,
            font=(t.font_family, 8, "bold"),
        )
        self._tgt_lang_lbl.pack(side="left", padx=(0, dp(s, 8)))

        self._badge = GlassBadge(
            tgt_left,
            t,
            text="就绪",
            bg=t.info_bg,
            fg=t.info,
            font_size=8,
            padx=dp(s, 8),
            pady=dp(s, 2),
        )
        self._badge.pack(side="left")

        tgt_right = tk.Frame(tgt_bar, bg=t.surface)
        tgt_right.pack(side="right")

        self._btn_copy_tgt = PillButton(
            tgt_right, "复制译文", self._copy_target, t, kind="primary", icon="copy",
            icon_size=dp(s, 12), font_size=8, bold=True, padx=dp(s, 12), pady=dp(s, 4),
            radius=dp(s, 999),
        )
        self._btn_copy_tgt.pack(side="right", padx=(dp(s, 6), 0))

        self._btn_speak_tgt = PillButton(
            tgt_right, "朗读", self._speak_target, t, kind="neutral", icon="sound",
            icon_size=dp(s, 12), font_size=8, padx=dp(s, 10), pady=dp(s, 4), radius=dp(s, 999),
        )
        self._btn_speak_tgt.pack(side="right")

        self._tgt_box = tk.Text(
            tgt_card.body,
            bg=t.surface,
            fg=t.text,
            insertbackground=t.text,
            selectbackground=t.select_bg,
            selectforeground=t.text,
            font=(t.font_family, font_sz + 1),
            relief="flat",
            wrap="word",
            width=34,
            height=3,
            borderwidth=0,
            highlightthickness=0,
            padx=0,
            pady=0,
            spacing1=2,
            spacing3=3,
        )
        self._tgt_box.pack(fill="both", expand=True)
        self._tgt_box.configure(state="disabled")
        self._tgt_box.bind("<<Copy>>", lambda _e: self.on_suppress_clipboard(0.8))

        win.bind("<Escape>", lambda _e: self.hide())
        win.bind("<FocusOut>", self._on_focus_out)

        self.win = win
        apply_win11_window_style(win, dark=(t.name == "dark"), rounded=True)

    def _ensure_window(self) -> None:
        desired_theme = self.config.get("ui", "theme", default="dark")
        if (
            self.win is None
            or not self.win.winfo_exists()
            or self.theme.name != desired_theme
        ):
            self._build_window()
        self._sync_pin_visual()

    def _target_display(self) -> str:
        for code, label in TARGET_LANGUAGES:
            if code == self._target_lang:
                return "自动" if code == "auto" else label
        return lang_label(self._target_lang)

    def show_loading(
        self,
        source_text: str,
        x: int,
        y: int,
        engine: str | None = None,
        target_lang: str | None = None,
        status_note: str = "",
        keep_position: bool = False,
    ) -> None:
        self._source_text = source_text
        self._translated_text = ""
        self._ocr_loading = False
        self._src_dirty = False
        self._src_focused = False
        self._engine = engine or self.config.get("engine", default="bing")
        self._target_lang = (
            target_lang
            if target_lang is not None
            else self.config.get("target_lang", default="auto")
        )

        self._ensure_window()
        assert self.win is not None
        was_visible = self.is_visible

        if self._btn_engine:
            self._btn_engine.configure(
                text=f"{ENGINE_LABELS.get(self._engine, self._engine)}"
            )
        if self._btn_target:
            self._btn_target.configure(text=f"→ {self._target_display()}")
        if self._badge:
            self._badge.configure(text="翻译中", bg=self.theme.info_bg, fg=self.theme.info)
        if self._src_lang_lbl:
            self._src_lang_lbl.configure(text="原文")
        if self._tgt_lang_lbl:
            self._tgt_lang_lbl.configure(text="译文")

        self._set_source_text(source_text, editable=True, reset_undo=True)
        self._set_text(self._tgt_box, status_note or "正在翻译...", max_lines=3, muted=True)
        self._base_status_text = status_note or "正在请求翻译服务..."
        self._sync_src_edit_ui()

        if keep_position and was_visible:
            self._auto_fit_height()
        else:
            self._resize_and_place(x, y)
        self.win.deiconify()
        self.win.lift()
        try:
            self.win.focus_force()
        except Exception:
            pass

    def show_ocr_loading(self, x: int, y: int) -> None:
        self.show_loading(
            source_text="正在识别截图文字...",
            x=x,
            y=y,
            status_note="正在调用 OCR 识别区域内容...",
        )
        self._ocr_loading = True
        self._set_source_text("正在识别截图文字...", editable=False, reset_undo=True)
        if self._badge:
            self._badge.configure(text="OCR 识别中")
        self._sync_src_edit_ui()

    def append_stream_delta(self, chunk: str) -> None:
        if not self.win or not self.win.winfo_exists() or not self._tgt_box:
            return
        if not self._translated_text:
            self._tgt_box.configure(state="normal", fg=self.theme.text)
            self._tgt_box.delete("1.0", "end")
            if self._badge:
                self._badge.configure(
                    text="AI 流式生成中", bg=self.theme.info_bg, fg=self.theme.info
                )
        else:
            self._tgt_box.configure(state="normal", fg=self.theme.text)
        self._translated_text += chunk
        self._tgt_box.insert("end", chunk)
        self._tgt_box.see("end")
        self._tgt_box.configure(state="disabled")
        self._auto_fit_height()

    def show_result(self, result: TranslationResult) -> None:
        if not self.win or not self.win.winfo_exists():
            return
        self._ocr_loading = False
        self._translated_text = result.translated_text
        self._detected_lang = result.detected_lang
        self._engine = result.engine

        if self._btn_engine:
            self._btn_engine.configure(
                text=f"{ENGINE_LABELS.get(result.engine, result.engine)}"
            )
        if self._src_lang_lbl:
            self._src_lang_lbl.configure(text=f"原文 · {lang_label(result.detected_lang)}")
        if self._tgt_lang_lbl:
            self._tgt_lang_lbl.configure(text=f"译文 · {lang_label(result.target_lang)}")

        if not self._src_dirty:
            self._source_text = result.source_text
            if not self._src_focused:
                self._set_source_text(result.source_text, editable=True, reset_undo=True)
        self._set_text(self._tgt_box, result.translated_text, max_lines=10, muted=False)

        if self._badge:
            if result.from_cache:
                self._badge.configure(
                    text=f"缓存命中 · {result.elapsed_ms}ms",
                    bg=self.theme.cache_bg,
                    fg=self.theme.cache_fg,
                )
            elif result.engine == "ai":
                tag = f"AI · {result.model}" if result.model else "AI 翻译"
                self._badge.configure(
                    text=tag[:24],
                    bg=self.theme.online_bg,
                    fg=self.theme.online_fg,
                )
            else:
                self._badge.configure(
                    text=f"{ENGINE_LABELS.get(result.engine, result.engine)} · {result.elapsed_ms}ms",
                    bg=self.theme.online_bg,
                    fg=self.theme.online_fg,
                )

        if result.from_cache:
            if result.engine == "ai" and result.cost > 0:
                saved_txt = format_cost(result.cost, result.currency)
                self._base_status_text = (
                    f"命中缓存 {result.hit_count} 次（省 {saved_txt}）· 点原文可编辑 · 刷新可重译"
                )
            else:
                self._base_status_text = (
                    f"命中本地缓存 {result.hit_count} 次（零费用）· 点原文可编辑"
                )
        elif result.engine == "ai" and result.total_tokens > 0:
            est_prefix = "约" if result.usage_estimated else ""
            cost_txt = format_cost(result.cost, result.currency)
            tok_txt = format_tokens(result.total_tokens)
            self._base_status_text = (
                f"{est_prefix}{tok_txt} tok (入{result.prompt_tokens}/出{result.completion_tokens})"
                f" · {cost_txt} · 点原文可编辑"
            )
        else:
            self._base_status_text = "已自动缓存 · 点击原文可编辑 · ESC 关闭"
        self._sync_src_edit_ui()
        self._auto_fit_height()

    def show_error(self, message: str) -> None:
        if not self.win or not self.win.winfo_exists():
            return
        if self._ocr_loading:
            self._ocr_loading = False
            self._source_text = ""
            self._set_source_text("", editable=True, reset_undo=True)
        if self._badge:
            self._badge.configure(text="请求失败", bg=self.theme.danger_bg, fg=self.theme.danger)
        if self._tgt_box:
            self._tgt_box.configure(state="normal", fg=self.theme.error_fg)
            self._tgt_box.delete("1.0", "end")
            self._tgt_box.insert("1.0", message)
            self._tgt_box.configure(height=3, state="disabled")
        self._base_status_text = "点右上角设置按钮检查网络代理或 AI API 配置"
        self._sync_src_edit_ui()
        self._auto_fit_height()

    def set_speaking_state(self, tag: str | None) -> None:
        self._speaking_tag = tag
        t = self.theme
        if self._btn_speak_src and self._btn_speak_src.winfo_exists():
            if tag == "source":
                self._btn_speak_src.configure(
                    text="停止", icon="stop", bg=t.accent_soft, fg=t.accent_line
                )
            else:
                self._btn_speak_src.configure(
                    text="朗读", icon="sound", bg=t.btn_bg, fg=t.text
                )
        if self._btn_speak_tgt and self._btn_speak_tgt.winfo_exists():
            if tag == "target":
                self._btn_speak_tgt.configure(
                    text="停止", icon="stop", bg=t.accent, fg=t.accent_fg
                )
            else:
                self._btn_speak_tgt.configure(
                    text="朗读", icon="sound", bg=t.btn_bg, fg=t.text_secondary
                )

    @staticmethod
    def _calc_text_lines(
        text: str, approx_chars: int = 34, min_lines: int = 1, max_lines: int = 6
    ) -> int:
        lines = 0
        for paragraph in text.split("\n"):
            visual_len = sum(1.8 if ord(ch) > 127 else 1.0 for ch in paragraph)
            lines += max(1, int(visual_len / approx_chars) + 1)
        return max(min_lines, min(max_lines, lines))

    def _set_source_text(
        self, text: str, editable: bool = True, reset_undo: bool = True
    ) -> None:
        if self._src_box is None:
            return
        self._updating_src = True
        try:
            self._src_box.configure(state="normal")
            self._src_box.delete("1.0", "end")
            self._src_box.insert("1.0", text)
            lines = self._calc_text_lines(text, approx_chars=40, min_lines=1, max_lines=6)
            self._src_box.configure(height=lines)
            if reset_undo:
                try:
                    self._src_box.edit_reset()
                except tk.TclError:
                    pass
            self._src_box.edit_modified(False)
            if not editable:
                self._src_box.configure(state="disabled")
        finally:
            self._updating_src = False

    def _get_current_source_text(self) -> str:
        if self._ocr_loading:
            return ""
        if self._src_box is not None and self._src_box.winfo_exists():
            return self._src_box.get("1.0", "end-1c").strip()
        return self._source_text.strip()

    def _set_text(
        self, box: tk.Text | None, text: str, max_lines: int = 6, muted: bool = False
    ) -> None:
        if box is None:
            return
        box.configure(state="normal")
        if muted:
            box.configure(fg=self.theme.text_muted)
        else:
            box.configure(
                fg=self.theme.text_muted if box is self._src_box else self.theme.text
            )
        box.delete("1.0", "end")
        box.insert("1.0", text)
        approx_chars = 40 if box is self._src_box else 34
        lines = self._calc_text_lines(
            text, approx_chars=approx_chars, min_lines=1, max_lines=max_lines
        )
        box.configure(height=lines)
        box.configure(state="disabled")

    def _compute_size(self, monitor_w: int, monitor_h: int) -> tuple[int, int]:
        assert self.win is not None
        s = self._scale
        self.win.update_idletasks()
        sync_panels(self.win)
        self.win.update_idletasks()
        base_w = dp(s, max(480, int(self.config.get("ui", "popup_width", default=480))))
        max_w = int(monitor_w * 0.85)
        width = min(max_w, max(base_w, self.win.winfo_reqwidth() + dp(s, 12)))

        max_h_cfg = dp(s, max(520, int(self.config.get("ui", "popup_max_height", default=520))))
        max_h = min(max_h_cfg, int(monitor_h * 0.80))
        req_h = self.win.winfo_reqheight() + dp(s, 10)
        height = min(max_h, max(dp(s, 230), req_h))
        return width, height

    def _auto_fit_height(self) -> None:
        if not self.win or not self.win.winfo_exists():
            return
        if self._tgt_box and self._translated_text:
            lines = self._calc_text_lines(
                self._translated_text, approx_chars=34, min_lines=2, max_lines=10
            )
            self._tgt_box.configure(height=lines)

        cur_x = self.win.winfo_x()
        cur_y = self.win.winfo_y()
        left, top, right, bottom = get_monitor_work_area(cur_x + 20, cur_y + 20)
        width, height = self._compute_size(right - left, bottom - top)
        pad = dp(self._scale, 8)
        new_x = max(left + pad, min(cur_x, right - width - pad))
        new_y = max(top + pad, min(cur_y, bottom - height - pad))
        self.win.geometry(f"{width}x{height}+{new_x}+{new_y}")

    def _resize_and_place(self, x: int, y: int) -> None:
        assert self.win is not None
        left, top, right, bottom = get_monitor_work_area(x, y)
        width, height = self._compute_size(right - left, bottom - top)
        s = self._scale
        pad = dp(s, 8)

        px = x + dp(s, 14)
        py = y + dp(s, 18)
        if px + width > right - pad:
            px = max(left + pad, x - width - dp(s, 14))
        if py + height > bottom - pad:
            py = max(top + pad, y - height - dp(s, 14))
        self.win.geometry(f"{width}x{height}+{px}+{py}")

    def hide(self) -> None:
        self.on_stop_speak()
        self._src_focused = False
        self._src_dirty = False
        self._ocr_loading = False
        if self.win and self.win.winfo_exists():
            self.win.withdraw()

    def _on_src_focus_in(self, _event=None) -> None:
        if self._ocr_loading:
            return
        self._src_focused = True
        self._sync_src_edit_ui()

    def _on_src_focus_out(self, _event=None) -> None:
        self._src_focused = False
        self._sync_src_edit_ui()

    def _on_src_modified(self, _event=None) -> None:
        if not self._src_box or self._updating_src or self._ocr_loading:
            return
        if not self._src_box.edit_modified():
            return
        self._src_box.edit_modified(False)
        raw = self._src_box.get("1.0", "end-1c")
        new_h = self._calc_text_lines(raw, approx_chars=40, min_lines=1, max_lines=6)
        if int(self._src_box.cget("height")) != new_h:
            self._src_box.configure(height=new_h)
            self._auto_fit_height()
        self._src_dirty = normalize_text(raw) != normalize_text(self._source_text)
        self._sync_src_edit_ui()

    def _on_src_enter(self, event) -> str | None:
        if event.state & 0x0001:  # Shift held -> allow newline
            return None
        self._submit_source_edit()
        return "break"

    def _on_src_ctrl_enter(self, _event=None) -> str:
        self._submit_source_edit()
        return "break"

    def _on_src_select_all(self, _event=None) -> str:
        if self._src_box and not self._ocr_loading:
            self._src_box.tag_add("sel", "1.0", "end-1c")
            self._src_box.mark_set("insert", "end-1c")
            self._src_box.see("insert")
        return "break"

    def _focus_source_edit(self) -> None:
        if self._ocr_loading or not self._src_box or not self._src_box.winfo_exists():
            return
        self._src_box.focus_set()
        self._src_box.mark_set("insert", "end-1c")
        self._src_box.see("insert")

    def _on_src_action_click(self) -> None:
        if self._ocr_loading:
            return
        if self._src_dirty or self._src_focused:
            self._submit_source_edit()
        else:
            self._focus_source_edit()

    def _submit_source_edit(self) -> None:
        if self._ocr_loading:
            return
        text = self._get_current_source_text()
        if not text:
            if self._status_lbl and self._status_lbl.winfo_exists():
                self._status_lbl.configure(text="原文不能为空，请输入要翻译的内容")
            return
        self.on_retranslate(text, self._engine, self._target_lang, False)

    def _sync_src_edit_ui(self) -> None:
        t = self.theme
        active = (self._src_focused or self._src_dirty) and not self._ocr_loading
        if self._src_card and self._src_card.winfo_exists():
            self._src_card.set_style(stroke=t.accent_line if active else t.glass_stroke)
        if self._src_box and self._src_box.winfo_exists():
            self._src_box.configure(fg=t.text if active else t.text_secondary)
        if self._btn_edit_src and self._btn_edit_src.winfo_exists():
            if self._src_dirty and not self._ocr_loading:
                self._btn_edit_src.configure(
                    text="翻译", icon="enter", icon_side="right", bg=t.accent, fg=t.accent_fg
                )
                self._btn_edit_src._hover_bg = t.accent_hover  # type: ignore[attr-defined]
            elif self._src_focused and not self._ocr_loading:
                self._btn_edit_src.configure(
                    text="翻译", icon="enter", icon_side="right", bg=t.accent_soft, fg=t.accent_line
                )
                self._btn_edit_src._hover_bg = t.accent_soft_hover  # type: ignore[attr-defined]
            else:
                self._btn_edit_src.configure(
                    text="编辑", icon="edit", icon_side="left", bg=t.btn_bg, fg=t.text
                )
                self._btn_edit_src._hover_bg = t.btn_hover  # type: ignore[attr-defined]
        if self._status_lbl and self._status_lbl.winfo_exists():
            if self._ocr_loading:
                self._status_lbl.configure(text=self._base_status_text)
            elif self._src_dirty:
                self._status_lbl.configure(
                    text="原文已修改 · Enter 重新翻译 · Shift+Enter 换行"
                )
            elif self._src_focused:
                self._status_lbl.configure(
                    text="编辑原文 · Enter 翻译 · Shift+Enter 换行 · ESC 关闭"
                )
            else:
                self._status_lbl.configure(text=self._base_status_text)

    def _open_src_context_menu(self, event) -> str | None:
        if self._ocr_loading or not self.win or not self._src_box:
            return None
        self._src_box.focus_set()
        self._suppress_focus_out = True
        menu = make_theme_menu(self.win, self.theme)

        def _gen(ev: str, suppress_clip: bool = False) -> None:
            if not self._src_box:
                return
            if suppress_clip:
                self.on_suppress_clipboard(0.8)
            try:
                self._src_box.event_generate(ev)
            except tk.TclError:
                pass

        menu.add_command(label="撤销", command=lambda: _gen("<<Undo>>"))
        menu.add_separator()
        menu.add_command(label="剪切", command=lambda: _gen("<<Cut>>", suppress_clip=True))
        menu.add_command(label="复制", command=lambda: _gen("<<Copy>>", suppress_clip=True))
        menu.add_command(label="粘贴", command=lambda: _gen("<<Paste>>"))
        menu.add_command(label="全选", command=self._on_src_select_all)
        menu.add_separator()
        menu.add_command(label="翻译原文 ↵", command=self._submit_source_edit)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
            self.win.after(150, self._clear_focus_guard)
        return "break"

    def _on_focus_out(self, _event) -> None:
        if self.pinned or self._suppress_focus_out:
            return
        if not self.config.get("ui", "auto_hide", default=True):
            return
        if self.win and self.win.winfo_exists():
            self.win.after(80, self._check_hide_on_blur)

    def _check_hide_on_blur(self) -> None:
        if self.pinned or self._suppress_focus_out:
            return
        if not self.win or not self.win.winfo_exists():
            return
        if self.win.focus_displayof() is None:
            self.hide()

    def _toggle_pin(self) -> None:
        self.pinned = not self.pinned
        self._sync_pin_visual()

    def _sync_pin_visual(self) -> None:
        if not self._btn_pin or not self._btn_pin.winfo_exists():
            return
        if self.pinned:
            self._btn_pin.configure(bg=self.theme.accent, fg=self.theme.accent_fg)
            self._btn_pin._hover_bg = self.theme.accent_hover  # type: ignore[attr-defined]
        else:
            self._btn_pin.configure(bg=self.theme.btn_bg, fg=self.theme.text)
            self._btn_pin._hover_bg = self.theme.btn_hover  # type: ignore[attr-defined]

    def _start_drag(self, event) -> None:
        self._drag_x = event.x_root - self.win.winfo_x()  # type: ignore[union-attr]
        self._drag_y = event.y_root - self.win.winfo_y()  # type: ignore[union-attr]

    def _do_drag(self, event) -> None:
        if self.win:
            nx = event.x_root - self._drag_x
            ny = event.y_root - self._drag_y
            self.win.geometry(f"+{nx}+{ny}")

    def _open_engine_menu(self) -> None:
        if not self.win or not self._btn_engine:
            return
        self._suppress_focus_out = True
        menu = make_theme_menu(self.win, self.theme)
        for eng_id, label in ENGINE_LABELS.items():
            prefix = "✓  " if eng_id == self._engine else "     "
            menu.add_command(
                label=f"{prefix}{label}",
                command=lambda e=eng_id: self._switch_engine(e),
            )
        try:
            rx = self._btn_engine.winfo_rootx()
            ry = self._btn_engine.winfo_rooty() + self._btn_engine.winfo_height() + 4
            menu.tk_popup(rx, ry)
        finally:
            menu.grab_release()
            self.win.after(150, self._clear_focus_guard)

    def _open_target_menu(self) -> None:
        if not self.win or not self._btn_target:
            return
        self._suppress_focus_out = True
        menu = make_theme_menu(self.win, self.theme)
        for code, label in TARGET_LANGUAGES:
            prefix = "✓  " if code == self._target_lang else "     "
            menu.add_command(
                label=f"{prefix}{label}",
                command=lambda c=code: self._switch_target(c),
            )
        try:
            rx = self._btn_target.winfo_rootx()
            ry = self._btn_target.winfo_rooty() + self._btn_target.winfo_height() + 4
            menu.tk_popup(rx, ry)
        finally:
            menu.grab_release()
            self.win.after(150, self._clear_focus_guard)

    def _clear_focus_guard(self) -> None:
        self._suppress_focus_out = False

    def _switch_engine(self, engine: str) -> None:
        self._engine = engine
        if self._btn_engine:
            self._btn_engine.configure(text=f"{ENGINE_LABELS.get(engine, engine)}")
        text = self._get_current_source_text()
        if text:
            self.on_retranslate(text, self._engine, self._target_lang, False)

    def _switch_target(self, target: str) -> None:
        self._target_lang = target
        if self._btn_target:
            self._btn_target.configure(text=f"→ {self._target_display()}")
        text = self._get_current_source_text()
        if text:
            self.on_retranslate(text, self._engine, self._target_lang, False)

    def _force_refresh(self) -> None:
        text = self._get_current_source_text()
        if text:
            self.on_retranslate(text, self._engine, self._target_lang, True)

    def _speak_source(self) -> None:
        text = self._get_current_source_text()
        if text:
            lang = "auto" if self._src_dirty else (self._detected_lang or "auto")
            self.on_speak(text, lang, "source")

    def _speak_target(self) -> None:
        if self._translated_text:
            tgt = self._target_lang if self._target_lang != "auto" else "auto"
            self.on_speak(self._translated_text, tgt, "target")

    def _copy_source(self) -> None:
        text = self._get_current_source_text()
        if not text:
            return
        self.on_suppress_clipboard(0.8)
        set_clipboard_text(text)
        if self._btn_copy_src and self.win:
            self._btn_copy_src.configure(text="已复制", icon="check", fg=self.theme.success)
            self.win.after(
                1000,
                lambda: self._btn_copy_src
                and self._btn_copy_src.winfo_exists()
                and self._btn_copy_src.configure(text="复制", icon="copy", fg=self.theme.text),
            )

    def _copy_target(self) -> None:
        if not self._translated_text:
            return
        self.on_suppress_clipboard(0.8)
        set_clipboard_text(self._translated_text)
        if self._btn_copy_tgt and self.win:
            self._btn_copy_tgt.configure(text="已复制", icon="check")
            self.win.after(
                1000,
                lambda: self._btn_copy_tgt
                and self._btn_copy_tgt.winfo_exists()
                and self._btn_copy_tgt.configure(text="复制译文", icon="copy"),
            )

    def _click_settings(self) -> None:
        self.hide()
        self.on_open_settings()
