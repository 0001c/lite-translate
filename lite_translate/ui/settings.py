"""Settings and Cache Statistics / History Manager window."""

from __future__ import annotations

import gc
import threading
import tkinter as tk
import webbrowser
from datetime import datetime, timedelta
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Callable

from ..cache import AudioDiskCache, TranslationCache
from ..config import (
    AI_PRESETS,
    CUSTOM_AI_PRESET,
    ConfigManager,
    ai_profile_matches,
    ai_profile_snapshot,
    get_ai_profiles,
)
from ..lang import TARGET_LANGUAGES
from ..pricing import format_cost, format_cost_map, format_tokens
from ..startup import is_auto_start_enabled, set_auto_start
from ..translators import ENGINE_LABELS, OpenAICompatTranslator
from ..tts import MIMO_TTS_MODELS, MIMO_TTS_VOICES, ONLINE_TTS_PROVIDERS, TTSManager
from ..win32_host import get_cursor_pos, get_monitor_work_area, trim_working_set
from .theme import apply_win11_window_style, dp, get_dpi_scale, get_theme
from .widgets import NavItem, PillButton, RoundedPanel, draw_brand_mark, sync_panels


class SettingsDialog:
    """Five-section settings and cache analytics window with glass sidebar navigation."""

    _TAB_META = (
        ("常规与快捷键", "默认引擎 · 目标语言 · 触发方式 · 外观与动效"),
        ("AI 翻译配置", "OpenAI 兼容接口 · 流式输出 · 系统提示词 · 计费单价"),
        ("朗读与截图 OCR", "离线 / 在线语音合成 · MiMo 音色 · 取词识别引擎"),
        ("AI 费用统计", "精确 Token 计费 · 自动统计缓存节省 · 支持 CSV 导出"),
        ("缓存管理", "双层缓存状态 · 过期策略 · 搜索与一键清理"),
    )
    _NAV_ITEMS = (
        ("常规与快捷键", "gear"),
        ("AI 翻译配置", "spark"),
        ("朗读与 OCR", "sound"),
        ("AI 费用统计", "chart"),
        ("缓存管理", "database"),
    )

    def __init__(
        self,
        root: tk.Tk,
        config: ConfigManager,
        cache: TranslationCache,
        audio_cache: AudioDiskCache,
        tts: TTSManager,
        ai_translator: OpenAICompatTranslator,
        on_saved: Callable[[], None],
    ) -> None:
        self.root = root
        self.config = config
        self.cache = cache
        self.audio_cache = audio_cache
        self.tts = tts
        self.ai_translator = ai_translator
        self.on_saved = on_saved
        self.win: tk.Toplevel | None = None

    def show(self) -> None:
        if self.win is not None and self.win.winfo_exists():
            self._refresh_cost_view()
            if hasattr(self, "_cache_query_var"):
                self._refresh_cache_view(self._cache_query_var.get())
            self.win.deiconify()
            self.win.lift()
            self.win.focus_force()
            return

        t = get_theme(self.config.get("ui", "theme", default="dark"))
        s = get_dpi_scale(self.root)
        self._scale = s

        win = tk.Toplevel(self.root)
        win.withdraw()
        win.title("LiteTranslate 轻译 · 设置与费用统计")
        win.configure(bg=t.page_bg)
        self.win = win

        self._configure_ttk(win, t, s)

        # Bottom Save / Cancel bar packed FIRST so it is NEVER clipped on any DPI
        bar = tk.Frame(win, bg=t.page_bg)
        bar.pack(side="bottom", fill="x", padx=dp(s, 18), pady=(dp(s, 8), dp(s, 14)))

        tk.Label(
            bar,
            text="配置保存在 config.json，修改后立即生效",
            bg=t.page_bg,
            fg=t.text_muted,
            font=(t.font_family, 8),
        ).pack(side="left")

        PillButton(
            bar,
            "取消",
            self._close,
            t,
            kind="neutral",
            font_size=9,
            padx=dp(s, 16),
            pady=dp(s, 5),
            radius=dp(s, 999),
        ).pack(side="right", padx=(dp(s, 8), 0))
        PillButton(
            bar,
            "保存并应用",
            self._save_all,
            t,
            kind="primary",
            font_size=9,
            bold=True,
            padx=dp(s, 18),
            pady=dp(s, 5),
            radius=dp(s, 999),
        ).pack(side="right")

        body = tk.Frame(win, bg=t.page_bg)
        body.pack(fill="both", expand=True, padx=dp(s, 16), pady=(dp(s, 16), 0))

        # ---- Sidebar (rounded glass rail) ----
        side = RoundedPanel(
            body,
            radius=dp(s, 18),
            fill=t.win_tint,
            stroke=t.glass_stroke,
            padding=(dp(s, 10), dp(s, 12)),
            auto_height=False,
            width=dp(s, 188),
        )
        side.pack(side="left", fill="y", padx=(0, dp(s, 14)))
        sb = side.body

        brand = tk.Frame(sb, bg=t.win_tint)
        brand.pack(fill="x", padx=dp(s, 4), pady=(0, dp(s, 12)))
        brand_cv = tk.Canvas(
            brand,
            width=dp(s, 30),
            height=dp(s, 30),
            bg=t.win_tint,
            highlightthickness=0,
            bd=0,
        )
        brand_cv.pack(side="left", padx=(0, dp(s, 8)))
        draw_brand_mark(brand_cv, dp(s, 15), dp(s, 15), dp(s, 28), t)
        brand_txt = tk.Frame(brand, bg=t.win_tint)
        brand_txt.pack(side="left")
        tk.Label(
            brand_txt,
            text="轻译",
            bg=t.win_tint,
            fg=t.text,
            font=(t.font_family, 10, "bold"),
        ).pack(anchor="w")
        tk.Label(
            brand_txt,
            text="设置与统计",
            bg=t.win_tint,
            fg=t.text_muted,
            font=(t.font_family, 8),
        ).pack(anchor="w")

        self._nav_items: list[NavItem] = []

        # ---- Main column ----
        main = tk.Frame(body, bg=t.page_bg)
        main.pack(side="left", fill="both", expand=True)

        head = tk.Frame(main, bg=t.page_bg)
        head.pack(fill="x", pady=(0, dp(s, 10)))
        self._page_title = tk.Label(
            head,
            text="",
            bg=t.page_bg,
            fg=t.text,
            font=(t.font_family, 15, "bold"),
            anchor="w",
        )
        self._page_title.pack(anchor="w")
        self._page_sub = tk.Label(
            head,
            text="",
            bg=t.page_bg,
            fg=t.text_muted,
            font=(t.font_family, 8),
            anchor="w",
        )
        self._page_sub.pack(anchor="w", pady=(dp(s, 2), 0))

        self._page_host = tk.Frame(main, bg=t.page_bg)
        self._page_host.pack(fill="both", expand=True)
        self._page_host.rowconfigure(0, weight=1)
        self._page_host.columnconfigure(0, weight=1)

        # Bindings / tk variables
        self._vars: dict[str, tk.Variable] = {}
        self._pages: list[tk.Frame] = []
        builders = (
            self._build_general_tab,
            self._build_ai_tab,
            self._build_tts_ocr_tab,
            self._build_cost_tab,
            self._build_cache_tab,
        )
        for builder in builders:
            page = tk.Frame(self._page_host, bg=t.page_bg)
            page.grid(row=0, column=0, sticky="nsew")
            builder(page, t)
            self._pages.append(page)

        for idx, (label, icon) in enumerate(self._NAV_ITEMS):
            item = NavItem(
                sb,
                label,
                icon,
                lambda i=idx: self._select_tab(i),
                t,
                height=dp(s, 38),
                font_size=9,
                radius=dp(s, 12),
                icon_size=dp(s, 16),
                padx=dp(s, 12),
                outer_bg=t.win_tint,
            )
            item.pack(fill="x", pady=(0, dp(s, 4)))
            self._nav_items.append(item)

        spacer = tk.Frame(sb, bg=t.win_tint)
        spacer.pack(fill="both", expand=True)

        note = RoundedPanel(
            sb,
            radius=dp(s, 12),
            fill=t.surface,
            stroke=t.glass_stroke,
            padding=(dp(s, 10), dp(s, 8)),
            auto_height=True,
        )
        note.pack(fill="x")
        tk.Label(
            note.body,
            text="配置保存在 config.json",
            bg=t.surface,
            fg=t.text_secondary,
            font=(t.font_family, 8, "bold"),
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            note.body,
            text="v2.0 · 本地优先 · 零遥测",
            bg=t.surface,
            fg=t.text_muted,
            font=(t.font_family, 7),
            anchor="w",
        ).pack(fill="x", pady=(dp(s, 2), 0))

        self._select_tab(0)

        # Auto-size window to fit ALL tabs comfortably at current DPI
        win.update_idletasks()
        sync_panels(win)
        win.update_idletasks()
        cx, cy = get_cursor_pos()
        left, top, right, bottom = get_monitor_work_area(cx, cy)
        mon_w, mon_h = right - left, bottom - top

        req_w = max(dp(s, 900), win.winfo_reqwidth() + dp(s, 32))
        req_h = max(dp(s, 640), win.winfo_reqheight() + dp(s, 24))
        final_w = min(int(mon_w * 0.92), req_w)
        final_h = min(int(mon_h * 0.92), req_h)
        win.minsize(min(final_w, dp(s, 760)), min(final_h, dp(s, 560)))
        px = left + (mon_w - final_w) // 2
        py = top + (mon_h - final_h) // 2
        win.geometry(f"{final_w}x{final_h}+{px}+{py}")

        win.protocol("WM_DELETE_WINDOW", self._close)
        apply_win11_window_style(
            win,
            dark=(t.name == "dark"),
            rounded=True,
            caption_hex=t.win_tint_alt,
        )
        win.deiconify()
        win.lift()
        win.focus_force()

    def _configure_ttk(self, win: tk.Toplevel, t, s: float) -> None:
        style = ttk.Style(win)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        bg = t.page_bg
        style.configure("TFrame", background=bg, borderwidth=0)
        style.configure("Card.TFrame", background=t.surface)
        style.configure("TLabel", background=bg, foreground=t.text, font=(t.font_family, 9))
        style.configure("Muted.TLabel", background=bg, foreground=t.text_muted, font=(t.font_family, 8))
        style.configure("Section.TLabel", background=bg, foreground=t.text_secondary, font=(t.font_family, 9, "bold"))
        style.configure("TCheckbutton", background=bg, foreground=t.text, font=(t.font_family, 9), focuscolor=bg)
        style.map(
            "TCheckbutton",
            background=[("active", bg)],
            foreground=[("disabled", t.text_muted)],
        )
        style.configure(
            "TEntry",
            fieldbackground=t.inset,
            foreground=t.text,
            insertcolor=t.text,
            bordercolor=t.glass_stroke,
            lightcolor=t.glass_stroke,
            darkcolor=t.glass_stroke,
            padding=(dp(s, 8), dp(s, 5)),
        )
        style.map(
            "TEntry",
            bordercolor=[("focus", t.accent_line)],
            lightcolor=[("focus", t.accent_line)],
            darkcolor=[("focus", t.accent_line)],
            fieldbackground=[("readonly", t.inset), ("disabled", t.surface_alt)],
            foreground=[("disabled", t.text_muted)],
        )
        style.configure(
            "TCombobox",
            fieldbackground=t.inset,
            background=t.btn_bg,
            foreground=t.text,
            arrowcolor=t.text_muted,
            bordercolor=t.glass_stroke,
            lightcolor=t.glass_stroke,
            darkcolor=t.glass_stroke,
            selectbackground=t.inset,
            selectforeground=t.text,
            padding=(dp(s, 8), dp(s, 5)),
            arrowsize=dp(s, 13),
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", t.inset), ("disabled", t.surface_alt)],
            foreground=[("readonly", t.text), ("disabled", t.text_muted)],
            bordercolor=[("focus", t.accent_line)],
            lightcolor=[("focus", t.accent_line)],
            darkcolor=[("focus", t.accent_line)],
            arrowcolor=[("disabled", t.text_muted)],
            selectbackground=[("readonly", t.inset)],
            selectforeground=[("readonly", t.text)],
        )
        style.configure(
            "Treeview",
            background=t.surface,
            fieldbackground=t.surface,
            foreground=t.text,
            bordercolor=t.surface,
            lightcolor=t.surface,
            darkcolor=t.surface,
            borderwidth=0,
            relief="flat",
            rowheight=dp(s, 30),
            font=(t.font_family, 9),
        )
        try:
            # Strip the clam theme's outer field border/relief so only the
            # rounded glass cards frame the table.
            style.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        except Exception:
            pass
        style.map(
            "Treeview",
            background=[("selected", t.accent_soft_hover)],
            foreground=[("selected", t.text)],
        )
        style.configure(
            "Treeview.Heading",
            background=t.surface_alt,
            foreground=t.text_secondary,
            bordercolor=t.surface_alt,
            lightcolor=t.surface_alt,
            darkcolor=t.surface_alt,
            relief="flat",
            borderwidth=0,
            font=(t.font_family, 9, "bold"),
            padding=(dp(s, 6), dp(s, 6)),
        )
        style.map(
            "Treeview.Heading",
            background=[("active", t.surface_alt)],
            lightcolor=[("active", t.surface_alt)],
            darkcolor=[("active", t.surface_alt)],
        )
        for sb_style in ("Vertical.TScrollbar", "TScrollbar"):
            style.configure(
                sb_style,
                background=t.btn_bg,
                troughcolor=t.surface,
                bordercolor=t.surface,
                lightcolor=t.surface_alt,
                darkcolor=t.surface_alt,
                arrowcolor=t.text_muted,
                gripcount=0,
                relief="flat",
                borderwidth=0,
                arrowsize=dp(s, 9),
                width=dp(s, 10),
            )
            style.map(
                sb_style,
                background=[("active", t.btn_hover), ("pressed", t.btn_hover)],
                darkcolor=[("active", t.btn_hover)],
                lightcolor=[("active", t.surface_alt)],
            )
        style.configure("TSeparator", background=t.glass_stroke)
        for opt, val in (
            ("*TCombobox*Listbox.background", t.surface),
            ("*TCombobox*Listbox.foreground", t.text),
            ("*TCombobox*Listbox.selectBackground", t.accent),
            ("*TCombobox*Listbox.selectForeground", "#FFFFFF"),
            ("*TCombobox*Listbox.font", (t.font_family, 9)),
        ):
            try:
                win.option_add(opt, val)
            except Exception:
                pass

    def _select_tab(self, idx: int) -> None:
        if not getattr(self, "_pages", None):
            return
        idx = max(0, min(len(self._pages) - 1, idx))
        try:
            self._pages[idx].tkraise()
        except Exception:
            pass
        for i, item in enumerate(getattr(self, "_nav_items", [])):
            item.set_active(i == idx)
        title, sub = self._TAB_META[idx]
        if getattr(self, "_page_title", None) is not None:
            self._page_title.configure(text=title)
            self._page_sub.configure(text=sub)

    def _build_general_tab(self, parent: ttk.Frame, t) -> None:
        cfg = self.config
        r = 0

        def add_row(label: str, widget: tk.Widget, hint: str = "") -> None:
            nonlocal r
            ttk.Label(parent, text=label).grid(row=r, column=0, sticky="w", pady=6, padx=(0, 12))
            widget.grid(row=r, column=1, sticky="ew", pady=6)
            if hint:
                ttk.Label(parent, text=hint, style="Muted.TLabel").grid(
                    row=r, column=2, sticky="w", padx=(10, 0)
                )
            r += 1

        parent.columnconfigure(1, weight=1)

        # Default Engine
        eng_keys = list(ENGINE_LABELS.keys())
        eng_labels = [ENGINE_LABELS[k] for k in eng_keys]
        cur_eng = cfg.get("engine", default="bing")
        v_eng = tk.StringVar(value=ENGINE_LABELS.get(cur_eng, eng_labels[0]))
        self._vars["engine"] = v_eng
        add_row(
            "默认翻译引擎",
            ttk.Combobox(parent, textvariable=v_eng, values=eng_labels, state="readonly"),
            "免费源失败时自动回退备用免费源",
        )

        # Target Language
        tgt_labels = [lbl for _, lbl in TARGET_LANGUAGES]
        cur_tgt = cfg.get("target_lang", default="auto")
        cur_tgt_lbl = next((lbl for code, lbl in TARGET_LANGUAGES if code == cur_tgt), tgt_labels[0])
        v_tgt = tk.StringVar(value=cur_tgt_lbl)
        self._vars["target_lang"] = v_tgt
        add_row(
            "默认目标语言",
            ttk.Combobox(parent, textvariable=v_tgt, values=tgt_labels, state="readonly"),
            "自动 = 中文译英文，其他译简体中文",
        )

        # Proxy
        v_proxy = tk.StringVar(value=cfg.get("proxy", default=""))
        self._vars["proxy"] = v_proxy
        add_row(
            "HTTP 代理 (可选)",
            ttk.Entry(parent, textvariable=v_proxy),
            "如 http://127.0.0.1:7890，留空走系统代理",
        )

        # Hotkeys
        v_hk_tr = tk.StringVar(value=cfg.get("hotkeys", "translate", default="Alt+Q"))
        v_hk_ocr = tk.StringVar(value=cfg.get("hotkeys", "screenshot_ocr", default="Alt+S"))
        v_hk_in = tk.StringVar(value=cfg.get("hotkeys", "quick_input", default="Alt+I"))
        self._vars["hk_translate"] = v_hk_tr
        self._vars["hk_ocr"] = v_hk_ocr
        self._vars["hk_input"] = v_hk_in

        add_row("划词翻译快捷键", ttk.Entry(parent, textvariable=v_hk_tr), "无选中文本时自动弹出快速输入框")
        add_row("截图取词快捷键", ttk.Entry(parent, textvariable=v_hk_ocr), "拖拽框选屏幕区域进行 OCR 翻译")
        add_row("快速输入快捷键", ttk.Entry(parent, textvariable=v_hk_in), "手动输入或一键翻译剪贴板")

        # Double Ctrl+C
        v_dbl = tk.BooleanVar(value=bool(cfg.get("hotkeys", "double_copy_enabled", default=True)))
        v_dbl_ms = tk.StringVar(value=str(cfg.get("hotkeys", "double_copy_interval_ms", default=550)))
        self._vars["double_copy"] = v_dbl
        self._vars["double_copy_ms"] = v_dbl_ms

        dbl_frame = ttk.Frame(parent)
        ttk.Checkbutton(dbl_frame, text="启用快速双击 Ctrl+C 触发翻译", variable=v_dbl).pack(side="left")
        ttk.Label(dbl_frame, text="  间隔(ms):").pack(side="left")
        ttk.Entry(dbl_frame, textvariable=v_dbl_ms, width=7).pack(side="left", padx=(4, 0))
        add_row("双击复制触发", dbl_frame)

        # Restore clipboard, auto-hide & auto-start
        v_restore = tk.BooleanVar(value=bool(cfg.get("hotkeys", "restore_clipboard", default=True)))
        v_autohide = tk.BooleanVar(value=bool(cfg.get("ui", "auto_hide", default=True)))
        v_word_mode = tk.BooleanVar(value=bool(cfg.get("word_mode", default=True)))
        v_autostart = tk.BooleanVar(value=is_auto_start_enabled())
        self._vars["restore_clipboard"] = v_restore
        self._vars["auto_hide"] = v_autohide
        self._vars["word_mode"] = v_word_mode
        self._vars["auto_start"] = v_autostart

        opt_frame = ttk.Frame(parent)
        ttk.Checkbutton(opt_frame, text="划词取词后恢复原剪贴板", variable=v_restore).pack(side="left", padx=(0, 14))
        ttk.Checkbutton(opt_frame, text="点击外部自动隐藏浮窗", variable=v_autohide).pack(side="left")
        add_row("交互行为", opt_frame)

        add_row(
            "单词词典模式",
            ttk.Checkbutton(
                parent,
                text="单词/词语自动标注词性，并在独立例句区展示双语例句",
                variable=v_word_mode,
            ),
            "朗读单词译文时仅朗读译文本身，支持单句朗读",
        )

        add_row(
            "开机自启动",
            ttk.Checkbutton(parent, text="随 Windows 开机自动静默启动", variable=v_autostart),
            "写入当前用户启动项，可在任务管理器管理",
        )

        # Theme & opacity
        v_theme = tk.StringVar(value="暗色主题" if cfg.get("ui", "theme", default="dark") == "dark" else "亮色主题")
        v_opacity = tk.StringVar(value=str(cfg.get("ui", "opacity", default=0.96)))
        self._vars["theme"] = v_theme
        self._vars["opacity"] = v_opacity

        ui_frame = ttk.Frame(parent)
        ttk.Combobox(
            ui_frame,
            textvariable=v_theme,
            values=["暗色主题", "亮色主题"],
            state="readonly",
            width=12,
        ).pack(side="left")
        ttk.Label(ui_frame, text="   浮窗不透明度 (0.75~1.0):").pack(side="left")
        ttk.Entry(ui_frame, textvariable=v_opacity, width=6).pack(side="left", padx=(4, 0))
        add_row("外观设置", ui_frame)

    def _build_ai_tab(self, parent: ttk.Frame, t) -> None:
        cfg = self.config
        parent.columnconfigure(1, weight=1)
        r = 0
        scale = getattr(self, "_scale", 1.0)

        def add_row(label: str, widget: tk.Widget) -> None:
            nonlocal r
            ttk.Label(parent, text=label).grid(row=r, column=0, sticky="w", pady=5, padx=(0, 12))
            widget.grid(row=r, column=1, sticky="ew", pady=5)
            r += 1

        preset_names = list(AI_PRESETS.keys()) + [CUSTOM_AI_PRESET]
        cur_preset = str(cfg.get("ai", "preset", default="DeepSeek") or "DeepSeek")
        if cur_preset not in preset_names:
            preset_names.append(cur_preset)

        v_preset = tk.StringVar(value=cur_preset)
        v_url = tk.StringVar(value=cfg.get("ai", "base_url", default="https://api.deepseek.com/v1"))
        v_key = tk.StringVar(value=cfg.get("ai", "api_key", default=""))
        v_model = tk.StringVar(value=cfg.get("ai", "model", default="deepseek-chat"))
        v_temp = tk.StringVar(value=str(cfg.get("ai", "temperature", default=0.2)))
        v_stream = tk.BooleanVar(value=bool(cfg.get("ai", "stream", default=True)))
        cur_currency = str(cfg.get("ai", "pricing", "currency", default="CNY") or "CNY").upper()
        v_currency = tk.StringVar(value="USD ($)" if cur_currency == "USD" else "CNY (¥)")
        v_in_price = tk.StringVar(value=str(cfg.get("ai", "pricing", "input_per_1m", default=2.0)))
        v_out_price = tk.StringVar(value=str(cfg.get("ai", "pricing", "output_per_1m", default=3.0)))
        v_profile = tk.StringVar(value="")
        self._vars["ai_preset"] = v_preset
        self._vars["ai_profile"] = v_profile
        self._vars["ai_base_url"] = v_url
        self._vars["ai_api_key"] = v_key
        self._vars["ai_model"] = v_model
        self._vars["ai_temp"] = v_temp
        self._vars["ai_stream"] = v_stream
        self._vars["ai_currency"] = v_currency
        self._vars["ai_in_price"] = v_in_price
        self._vars["ai_out_price"] = v_out_price
        self._ai_key_url = [""]

        def _current_snapshot() -> dict:
            return ai_profile_snapshot(
                {
                    "preset": v_preset.get(),
                    "base_url": v_url.get(),
                    "api_key": v_key.get(),
                    "model": v_model.get(),
                    "temperature": v_temp.get(),
                    "stream": bool(v_stream.get()),
                    "pricing": {
                        "currency": "USD" if "USD" in v_currency.get() else "CNY",
                        "input_per_1m": v_in_price.get(),
                        "output_per_1m": v_out_price.get(),
                    },
                }
            )

        # ---- Widgets referenced by callbacks ----
        profile_status_holder: list[ttk.Label] = []
        key_hint_holder: list[tk.Label] = []

        def _update_key_hint(preset_name: str) -> None:
            if not key_hint_holder:
                return
            key_hint = key_hint_holder[0]
            p = AI_PRESETS.get(preset_name) or {}
            if p and not p.get("needs_key", True):
                self._ai_key_url[0] = ""
                key_hint.configure(text="本地服务，无需 API Key", fg=t.text_muted, cursor="")
            elif p.get("key_url"):
                url = str(p["key_url"])
                self._ai_key_url[0] = url
                key_hint.configure(text="获取 API Key ↗", fg=t.accent, cursor="hand2")
            else:
                self._ai_key_url[0] = ""
                key_hint.configure(text="", fg=t.text_muted, cursor="")

        _EMPTY_PROFILE_HINT = "填好 API Key 后点「保存方案」，之后可在此一键切换"

        def _set_profile_status(text: str) -> None:
            if profile_status_holder:
                if not text and not profiles:
                    text = _EMPTY_PROFILE_HINT
                profile_status_holder[0].configure(text=text)

        profile_frame = ttk.Frame(parent)
        profile_cb = ttk.Combobox(profile_frame, textvariable=v_profile, values=[], state="readonly", width=20)
        preset_cb = ttk.Combobox(parent, textvariable=v_preset, values=preset_names, state="readonly")
        model_cb = ttk.Combobox(parent, textvariable=v_model, values=[], state="normal")

        profiles: dict[str, dict] = get_ai_profiles(cfg)

        def _refresh_profile_values(select: str = "") -> None:
            profile_cb.configure(values=list(profiles.keys()))
            v_profile.set(select if select in profiles else "")

        def _apply_preset_fields(preset_name: str, *, load_saved_key: bool = True) -> None:
            p = AI_PRESETS.get(preset_name)
            if not p:
                if preset_name == CUSTOM_AI_PRESET:
                    model_cb.configure(values=list(dict.fromkeys([v_model.get().strip()] if v_model.get().strip() else [])))
                _update_key_hint(preset_name)
                return
            v_url.set(str(p["base_url"]))
            v_model.set(str(p["model"]))
            models = list(p.get("models") or [p["model"]])
            if v_model.get() not in models:
                models.insert(0, v_model.get())
            model_cb.configure(values=models)
            cur = str(p.get("currency", "CNY")).upper()
            v_currency.set("USD ($)" if cur == "USD" else "CNY (¥)")
            v_in_price.set(str(p.get("input_per_1m", 0.0)))
            v_out_price.set(str(p.get("output_per_1m", 0.0)))
            if load_saved_key:
                key = ""
                if p.get("needs_key", True):
                    # Reuse a key the user already saved for this provider
                    for prof in reversed(list(profiles.values())):
                        if prof.get("preset") == preset_name and prof.get("api_key"):
                            key = str(prof["api_key"])
                            break
                v_key.set(key)
            _update_key_hint(preset_name)

        def _on_preset_change(_e=None):
            v_profile.set("")
            _apply_preset_fields(v_preset.get(), load_saved_key=True)
            _set_profile_status("")

        preset_cb.bind("<<ComboboxSelected>>", _on_preset_change)

        def _on_profile_select(_e=None):
            name = v_profile.get().strip()
            prof = profiles.get(name)
            if not prof:
                return
            preset = str(prof.get("preset", "") or "")
            if preset and preset not in list(preset_cb.cget("values")):
                preset_cb.configure(values=list(preset_cb.cget("values")) + [preset])
            v_preset.set(preset)
            v_url.set(str(prof.get("base_url", "")))
            v_key.set(str(prof.get("api_key", "")))
            v_model.set(str(prof.get("model", "")))
            v_temp.set(str(prof.get("temperature", 0.2)))
            v_stream.set(bool(prof.get("stream", True)))
            pricing = prof.get("pricing") or {}
            cur = str(pricing.get("currency", "CNY")).upper()
            v_currency.set("USD ($)" if cur == "USD" else "CNY (¥)")
            v_in_price.set(str(pricing.get("input_per_1m", 0.0)))
            v_out_price.set(str(pricing.get("output_per_1m", 0.0)))
            p = AI_PRESETS.get(preset)
            models = list((p or {}).get("models") or [])
            if v_model.get() and v_model.get() not in models:
                models.insert(0, v_model.get())
            model_cb.configure(values=models)
            _update_key_hint(preset)
            _set_profile_status(f"已切换到方案「{name}」")

        profile_cb.bind("<<ComboboxSelected>>", _on_profile_select)

        def _save_profile():
            snap = _current_snapshot()
            default_name = v_profile.get().strip()
            if not default_name:
                default_name = str(v_preset.get() or "").strip()
                if not default_name or default_name == CUSTOM_AI_PRESET:
                    default_name = "我的配置"
            name = simpledialog.askstring(
                "保存 API 配置方案",
                "为当前 API 配置起个名字（之后可一键切换）：",
                initialvalue=default_name,
                parent=self.win,
            )
            if name is None:
                return
            name = name.strip()[:40]
            if not name:
                return
            if name in profiles and not messagebox.askyesno(
                "覆盖方案", f"方案「{name}」已存在，是否覆盖？", parent=self.win
            ):
                return
            profiles[name] = snap
            cfg.set("ai", "profiles", profiles)
            cfg.set("ai", "active_profile", name)
            cfg.save()
            _refresh_profile_values(select=name)
            _set_profile_status(f"✓ 已保存方案「{name}」")

        def _delete_profile():
            name = v_profile.get().strip()
            if not name or name not in profiles:
                messagebox.showinfo("删除方案", "请先在下拉框选择要删除的已保存方案。", parent=self.win)
                return
            if not messagebox.askyesno(
                "删除方案",
                f"确定删除已保存的方案「{name}」？\n仅移除保存记录，不会清空当前输入内容。",
                parent=self.win,
            ):
                return
            del profiles[name]
            cfg.set("ai", "profiles", profiles)
            if str(cfg.get("ai", "active_profile", default="")) == name:
                cfg.set("ai", "active_profile", "")
            cfg.save()
            _refresh_profile_values()
            _set_profile_status(f"已删除方案「{name}」")

        profile_cb.pack(side="left")
        PillButton(
            profile_frame,
            "保存方案",
            _save_profile,
            t,
            kind="neutral",
            font_size=8,
            padx=dp(scale, 10),
            pady=dp(scale, 3),
            radius=dp(scale, 999),
        ).pack(side="left", padx=(6, 0))
        PillButton(
            profile_frame,
            "删除方案",
            _delete_profile,
            t,
            kind="neutral",
            font_size=8,
            padx=dp(scale, 10),
            pady=dp(scale, 3),
            radius=dp(scale, 999),
        ).pack(side="left", padx=(4, 0))
        profile_status = ttk.Label(profile_frame, text="", style="Muted.TLabel")
        profile_status_holder.append(profile_status)
        profile_status.pack(side="left", padx=(8, 0))
        add_row("配置方案", profile_frame)
        # Hooks for regression tests (and lightweight introspection)
        self._ai_preset_cb = preset_cb
        self._ai_profile_cb = profile_cb
        self._ai_model_cb = model_cb
        self._ai_save_profile = _save_profile
        self._ai_delete_profile = _delete_profile

        active_name = str(cfg.get("ai", "active_profile", default="") or "")
        if active_name in profiles and ai_profile_matches(cfg.get("ai", default={}) or {}, profiles[active_name]):
            _refresh_profile_values(select=active_name)
        else:
            _refresh_profile_values()
        _set_profile_status("")

        add_row("服务商预设", preset_cb)
        add_row("Base URL", ttk.Entry(parent, textvariable=v_url))

        key_frame = ttk.Frame(parent)
        key_entry = ttk.Entry(key_frame, textvariable=v_key, show="•")
        key_entry.pack(side="left", fill="x", expand=True)
        show_key = tk.BooleanVar(value=False)

        def _toggle_key():
            key_entry.configure(show="" if show_key.get() else "•")

        ttk.Checkbutton(key_frame, text="显示", variable=show_key, command=_toggle_key).pack(
            side="left", padx=(6, 0)
        )
        key_hint = tk.Label(
            key_frame,
            text="",
            bg=t.page_bg,
            fg=t.accent,
            font=(t.font_family, 8),
            cursor="hand2",
        )
        key_hint.bind(
            "<Button-1>",
            lambda _e: webbrowser.open(self._ai_key_url[0]) if self._ai_key_url[0] else None,
        )
        key_hint_holder.append(key_hint)
        key_hint.pack(side="left", padx=(8, 0))
        add_row("API Key", key_frame)

        # Initialise model suggestions / key hint from the loaded preset without
        # touching the user's saved fields.
        _init_p = AI_PRESETS.get(cur_preset) or {}
        if _init_p:
            _models = list(_init_p.get("models") or [_init_p.get("model", "")])
            if v_model.get().strip() and v_model.get().strip() not in _models:
                _models.insert(0, v_model.get().strip())
            model_cb.configure(values=_models)
        else:
            model_cb.configure(values=list(dict.fromkeys([v_model.get().strip()] if v_model.get().strip() else [])))
        _update_key_hint(cur_preset)
        add_row("模型名称", model_cb)

        param_frame = ttk.Frame(parent)
        ttk.Entry(param_frame, textvariable=v_temp, width=8).pack(side="left")
        ttk.Checkbutton(param_frame, text="  启用 SSE 流式输出（边生成边显示）", variable=v_stream).pack(
            side="left", padx=(8, 0)
        )
        add_row("Temperature", param_frame)

        price_frame = ttk.Frame(parent)
        ttk.Combobox(
            price_frame,
            textvariable=v_currency,
            values=["CNY (¥)", "USD ($)"],
            state="readonly",
            width=9,
        ).pack(side="left")
        ttk.Label(price_frame, text="  输入:").pack(side="left")
        ttk.Entry(price_frame, textvariable=v_in_price, width=7).pack(side="left", padx=(3, 0))
        ttk.Label(price_frame, text="  输出:").pack(side="left")
        ttk.Entry(price_frame, textvariable=v_out_price, width=7).pack(side="left", padx=(3, 0))
        ttk.Label(price_frame, text="  / 百万 Token (按实际账单可微调)", style="Muted.TLabel").pack(
            side="left"
        )
        add_row("计费单价", price_frame)

        ttk.Label(parent, text="系统提示词\n({target_lang})").grid(
            row=r, column=0, sticky="nw", pady=6, padx=(0, 12)
        )
        prompt_box = tk.Text(
            parent,
            height=5,
            bg=t.inset,
            fg=t.text,
            insertbackground=t.text,
            selectbackground=t.select_bg,
            selectforeground=t.text,
            font=(t.font_family, 9),
            relief="flat",
            wrap="word",
            padx=dp(getattr(self, "_scale", 1.0), 8),
            pady=dp(getattr(self, "_scale", 1.0), 6),
            highlightbackground=t.glass_stroke,
            highlightcolor=t.accent_line,
            highlightthickness=1,
        )
        prompt_box.insert("1.0", cfg.get("ai", "system_prompt", default=""))
        prompt_box.grid(row=r, column=1, sticky="ew", pady=6)
        self._prompt_box = prompt_box
        r += 1

        test_frame = tk.Frame(parent, bg=t.page_bg)
        test_lbl = ttk.Label(test_frame, text="", style="Muted.TLabel")

        def _test_ai():
            test_lbl.configure(text="正在测试连接...")

            def _worker():
                try:
                    out, _ = self.ai_translator.translate(
                        text="Hello",
                        source_lang="en",
                        target_lang="zh-Hans",
                        base_url=v_url.get().strip(),
                        api_key=v_key.get().strip(),
                        model=v_model.get().strip(),
                        system_prompt=self._prompt_box.get("1.0", "end").strip(),
                        temperature=float(v_temp.get() or 0.2),
                        stream=False,
                        proxy=self._vars["proxy"].get().strip(),
                        timeout=20,
                    )
                    msg = f"✓ 连接成功，译文: {out[:40]}"
                except Exception as ex:
                    msg = f"✕ 失败: {ex}"
                if self.win and self.win.winfo_exists():
                    self.win.after(0, lambda m=msg: test_lbl.configure(text=m))

            threading.Thread(target=_worker, daemon=True).start()

        PillButton(
            test_frame,
            "测试 AI 连接",
            _test_ai,
            t,
            kind="neutral",
            icon="spark",
            icon_size=dp(getattr(self, "_scale", 1.0), 13),
            font_size=9,
            padx=dp(getattr(self, "_scale", 1.0), 12),
            pady=dp(getattr(self, "_scale", 1.0), 4),
            radius=dp(getattr(self, "_scale", 1.0), 999),
        ).pack(side="left")
        test_lbl.pack(side="left", padx=(10, 0))
        add_row("连接测试", test_frame)

    def _build_tts_ocr_tab(self, parent: ttk.Frame, t) -> None:
        cfg = self.config
        parent.columnconfigure(1, weight=1)
        r = 0

        def add_row(label: str, widget: tk.Widget, hint: str = "") -> None:
            nonlocal r
            ttk.Label(parent, text=label).grid(row=r, column=0, sticky="w", pady=6, padx=(0, 12))
            widget.grid(row=r, column=1, sticky="ew", pady=6)
            if hint:
                ttk.Label(parent, text=hint, style="Muted.TLabel").grid(
                    row=r, column=2, sticky="w", padx=(10, 0)
                )
            r += 1

        ttk.Label(parent, text="── 朗读 (TTS) ──", font=(t.font_family, 9, "bold")).grid(
            row=r, column=0, columnspan=3, sticky="w", pady=(0, 6)
        )
        r += 1

        tts_mode_map = {
            "offline": "系统原生离线语音 (Windows OneCore，零流量)",
            "online": "在线自然语音 (有道 / Google / 小米 MiMo，带本地缓存)",
        }
        cur_tts = cfg.get("tts", "mode", default="offline")
        v_tts_mode = tk.StringVar(value=tts_mode_map.get(cur_tts, tts_mode_map["offline"]))

        prov_labels = [lbl for _, lbl in ONLINE_TTS_PROVIDERS]
        cur_prov = cfg.get("tts", "online_provider", default="youdao")
        cur_prov_lbl = next(
            (lbl for code, lbl in ONLINE_TTS_PROVIDERS if code == cur_prov), prov_labels[0]
        )
        v_tts_prov = tk.StringVar(value=cur_prov_lbl)
        v_tts_rate = tk.StringVar(value=str(cfg.get("tts", "rate", default=1.0)))
        v_tts_vol = tk.StringVar(value=str(cfg.get("tts", "volume", default=1.0)))
        v_tts_cache = tk.BooleanVar(value=bool(cfg.get("tts", "cache_enabled", default=True)))
        v_tts_prefetch = tk.BooleanVar(value=bool(cfg.get("tts", "prefetch_word", default=True)))

        # MiMo-V2.5-TTS vars
        mimo_cfg = cfg.get("tts", "mimo", default={}) or {}
        voice_labels = [lbl for _, lbl in MIMO_TTS_VOICES]
        cur_voice = str(mimo_cfg.get("voice", "auto") or "auto")
        cur_voice_lbl = next(
            (lbl for code, lbl in MIMO_TTS_VOICES if code == cur_voice), cur_voice
        )
        v_mimo_url = tk.StringVar(
            value=str(mimo_cfg.get("base_url") or "https://api.xiaomimimo.com/v1")
        )
        v_mimo_key = tk.StringVar(value=str(mimo_cfg.get("api_key") or ""))
        v_mimo_model = tk.StringVar(value=str(mimo_cfg.get("model") or "mimo-v2.5-tts"))
        v_mimo_voice = tk.StringVar(value=cur_voice_lbl)
        v_mimo_style = tk.StringVar(value=str(mimo_cfg.get("style") or ""))
        v_mimo_fmt = tk.StringVar(value=str(mimo_cfg.get("format") or "mp3"))

        self._vars["tts_mode"] = v_tts_mode
        self._vars["tts_provider"] = v_tts_prov
        self._vars["tts_rate"] = v_tts_rate
        self._vars["tts_volume"] = v_tts_vol
        self._vars["tts_cache"] = v_tts_cache
        self._vars["tts_prefetch"] = v_tts_prefetch
        self._vars["mimo_base_url"] = v_mimo_url
        self._vars["mimo_api_key"] = v_mimo_key
        self._vars["mimo_model"] = v_mimo_model
        self._vars["mimo_voice"] = v_mimo_voice
        self._vars["mimo_style"] = v_mimo_style
        self._vars["mimo_format"] = v_mimo_fmt

        add_row(
            "朗读模式",
            ttk.Combobox(parent, textvariable=v_tts_mode, values=list(tts_mode_map.values()), state="readonly"),
        )
        prov_cb = ttk.Combobox(
            parent,
            textvariable=v_tts_prov,
            values=prov_labels,
            state="readonly",
        )
        add_row("在线语音源", prov_cb, "在线失败自动降级到系统离线语音")

        # Collapsible MiMo-V2.5-TTS config panel (shown when MiMo provider is selected)
        s = getattr(self, "_scale", 1.0)
        mimo_panel = RoundedPanel(
            parent,
            radius=dp(s, 14),
            fill=t.surface,
            stroke=t.glass_stroke,
            padding=(dp(s, 12), dp(s, 10)),
            auto_height=True,
        )
        mp = mimo_panel.body
        mp.columnconfigure(1, weight=1)
        mimo_row = r
        mimo_panel.grid(row=mimo_row, column=0, columnspan=3, sticky="ew", pady=(2, 8), padx=(0, dp(s, 4)))
        r += 1

        def _mimo_lbl(text: str, muted: bool = False) -> tk.Label:
            return tk.Label(
                mp,
                text=text,
                bg=t.surface,
                fg=t.text_muted if muted else t.text,
                font=(t.font_family, 8 if muted else 9),
            )

        _mimo_lbl("MiMo API Key").grid(row=0, column=0, sticky="w", pady=4, padx=(0, 10))
        mimo_key_wrap = tk.Frame(mp, bg=t.surface)
        mimo_key_wrap.grid(row=0, column=1, sticky="ew", pady=4)
        mimo_key_entry = ttk.Entry(mimo_key_wrap, textvariable=v_mimo_key, show="•")
        mimo_key_entry.pack(side="left", fill="x", expand=True)
        show_mimo_key = tk.BooleanVar(value=False)

        def _toggle_mimo_key():
            mimo_key_entry.configure(show="" if show_mimo_key.get() else "•")

        tk.Checkbutton(
            mimo_key_wrap,
            text="显示",
            variable=show_mimo_key,
            command=_toggle_mimo_key,
            bg=t.surface,
            fg=t.text,
            activebackground=t.surface,
            activeforeground=t.text,
            selectcolor=t.surface_alt,
            font=(t.font_family, 8),
        ).pack(side="left", padx=(6, 0))
        _mimo_lbl("免费申请: platform.xiaomimimo.com", muted=True).grid(
            row=0, column=2, sticky="w", padx=(8, 0)
        )

        _mimo_lbl("模型与音色").grid(row=1, column=0, sticky="w", pady=4, padx=(0, 10))
        mv_wrap = tk.Frame(mp, bg=t.surface)
        mv_wrap.grid(row=1, column=1, columnspan=2, sticky="ew", pady=4)
        mimo_model_cb = ttk.Combobox(
            mv_wrap, textvariable=v_mimo_model, values=MIMO_TTS_MODELS, width=22
        )
        mimo_model_cb.pack(side="left", padx=(0, 8))
        mimo_voice_cb = ttk.Combobox(
            mv_wrap, textvariable=v_mimo_voice, values=voice_labels, width=26
        )
        mimo_voice_cb.pack(side="left", fill="x", expand=True, padx=(0, 8))
        ttk.Combobox(
            mv_wrap, textvariable=v_mimo_fmt, values=["mp3", "wav"], state="readonly", width=5
        ).pack(side="left")

        _mimo_lbl("风格/音色提示").grid(row=2, column=0, sticky="w", pady=4, padx=(0, 10))
        ttk.Entry(mp, textvariable=v_mimo_style).grid(row=2, column=1, sticky="ew", pady=4)
        _mimo_lbl("可选语气/语速；voicedesign 必填音色描述", muted=True).grid(
            row=2, column=2, sticky="w", padx=(8, 0)
        )

        _mimo_lbl("Base URL").grid(row=3, column=0, sticky="w", pady=4, padx=(0, 10))
        ttk.Entry(mp, textvariable=v_mimo_url).grid(row=3, column=1, sticky="ew", pady=4)
        _mimo_lbl("默认 https://api.xiaomimimo.com/v1", muted=True).grid(
            row=3, column=2, sticky="w", padx=(8, 0)
        )

        def _sync_mimo_visibility(auto_enable_online: bool = False) -> None:
            is_mimo = "MiMo" in str(v_tts_prov.get())
            if is_mimo:
                mimo_panel.grid(row=mimo_row, column=0, columnspan=3, sticky="ew", pady=(2, 8), padx=(0, dp(s, 4)))
                if auto_enable_online and "在线" not in str(v_tts_mode.get()):
                    v_tts_mode.set(tts_mode_map["online"])
                if self.win and self.win.winfo_exists() and self.win.winfo_viewable():
                    self.win.update_idletasks()
                    sync_panels(self.win)
                    self.win.update_idletasks()
                    req_h = self.win.winfo_reqheight() + dp(s, 16)
                    if req_h > self.win.winfo_height():
                        self.win.geometry(f"{self.win.winfo_width()}x{req_h}")
            else:
                mimo_panel.grid_remove()

        def _sync_mimo_voice_state(_e=None) -> None:
            is_design = v_mimo_model.get().strip() == "mimo-v2.5-tts-voicedesign"
            mimo_voice_cb.configure(state="disabled" if is_design else "normal")

        prov_cb.bind("<<ComboboxSelected>>", lambda _e: _sync_mimo_visibility(auto_enable_online=True))
        mimo_model_cb.bind("<<ComboboxSelected>>", _sync_mimo_voice_state)
        mimo_model_cb.bind("<FocusOut>", _sync_mimo_voice_state)
        _sync_mimo_visibility(auto_enable_online=False)
        _sync_mimo_voice_state()

        rv_frame = ttk.Frame(parent)
        ttk.Label(rv_frame, text="语速 (0.6~1.8):").pack(side="left")
        ttk.Entry(rv_frame, textvariable=v_tts_rate, width=6).pack(side="left", padx=(4, 12))
        ttk.Label(rv_frame, text="音量 (0.1~1.0):").pack(side="left")
        ttk.Entry(rv_frame, textvariable=v_tts_vol, width=6).pack(side="left", padx=(4, 12))
        ttk.Checkbutton(rv_frame, text="缓存音频", variable=v_tts_cache).pack(side="left", padx=(0, 10))
        ttk.Checkbutton(rv_frame, text="预加载单词发音", variable=v_tts_prefetch).pack(side="left")
        add_row("语音参数", rv_frame, "单词查词后后台预加载发音，点击朗读更快")

        tts_test_frame = tk.Frame(parent, bg=t.page_bg)
        tts_test_lbl = ttk.Label(tts_test_frame, text="", style="Muted.TLabel")

        def _test_tts():
            self._apply_tts_vars_temporarily()
            if "proxy" in self._vars:
                self.config.set("proxy", str(self._vars["proxy"].get()).strip())
            tts_test_lbl.configure(text="正在合成并试听...")
            err_flag = {"failed": False}

            def _set_msg(msg: str) -> None:
                if self.win and self.win.winfo_exists() and tts_test_lbl.winfo_exists():
                    self.win.after(0, lambda m=msg: tts_test_lbl.configure(text=m))

            def _on_err(err: str) -> None:
                err_flag["failed"] = True
                _set_msg(f"✕ {err[:70]}")

            def _on_end() -> None:
                if not err_flag["failed"]:
                    _set_msg("✓ 试听完成")

            self.tts.speak(
                "Hello, LiteTranslate 轻译语音测试正常。",
                lang="zh-Hans",
                tag="settings_test",
                on_end=_on_end,
                on_error=_on_err,
                fallback_to_offline=False,
            )

        PillButton(
            tts_test_frame,
            "试听当前语音配置",
            _test_tts,
            t,
            kind="neutral",
            icon="sound",
            icon_size=dp(getattr(self, "_scale", 1.0), 13),
            font_size=9,
            padx=dp(getattr(self, "_scale", 1.0), 12),
            pady=dp(getattr(self, "_scale", 1.0), 4),
            radius=dp(getattr(self, "_scale", 1.0), 999),
        ).pack(side="left")
        tts_test_lbl.pack(side="left", padx=(10, 0))
        tts_test_frame.grid(row=r, column=1, columnspan=2, sticky="w", pady=(2, 10))
        r += 1

        ttk.Label(parent, text="── 截图取词 (OCR) ──", font=(t.font_family, 9, "bold")).grid(
            row=r, column=0, columnspan=3, sticky="w", pady=(8, 6)
        )
        r += 1

        ocr_mode_map = {
            "windows": "Windows 原生离线 OCR (零额外内存占用)",
            "ai_vision": "AI 多模态视觉 OCR (需配置支持视觉的 AI 模型)",
        }
        cur_ocr = cfg.get("ocr", "mode", default="windows")
        v_ocr_mode = tk.StringVar(value=ocr_mode_map.get(cur_ocr, ocr_mode_map["windows"]))
        v_ocr_lang = tk.StringVar(value=cfg.get("ocr", "language", default="auto"))
        v_ocr_model = tk.StringVar(value=cfg.get("ocr", "ai_vision_model", default=""))

        self._vars["ocr_mode"] = v_ocr_mode
        self._vars["ocr_lang"] = v_ocr_lang
        self._vars["ocr_ai_model"] = v_ocr_model

        add_row(
            "OCR 引擎",
            ttk.Combobox(parent, textvariable=v_ocr_mode, values=list(ocr_mode_map.values()), state="readonly"),
        )
        add_row(
            "Windows OCR 语言",
            ttk.Combobox(
                parent,
                textvariable=v_ocr_lang,
                values=["auto", "zh-Hans-CN", "en-US"],
                state="readonly",
            ),
            "auto 自动兼顾中英文",
        )
        add_row(
            "AI 视觉模型 (可选)",
            ttk.Entry(parent, textvariable=v_ocr_model),
            "留空则复用 AI 翻译模型 (如 gpt-4o / qwen-vl)",
        )

    def _build_cost_tab(self, parent: ttk.Frame, t) -> None:
        s = getattr(self, "_scale", 1.0)
        self._cost_theme = t

        # KPI Cards (4-column grid)
        kpi_wrap = tk.Frame(parent, bg=t.page_bg)
        kpi_wrap.pack(fill="x", pady=(0, dp(s, 10)))
        self._kpi_widgets: dict[str, tuple[tk.Label, tk.Label]] = {}
        card_specs = [
            ("today", "今日 AI 费用", t.online_fg),
            ("month", "本月 AI 费用", t.accent),
            ("total", "累计总费用", t.text),
            ("saved", "缓存累计节省", t.cache_fg),
        ]
        for col, (key, title, val_fg) in enumerate(card_specs):
            kpi_wrap.columnconfigure(col, weight=1, uniform="kpi")
            card = RoundedPanel(
                kpi_wrap,
                radius=dp(s, 16),
                fill=t.surface,
                stroke=t.glass_stroke,
                padding=(dp(s, 14), dp(s, 11)),
                auto_height=True,
                min_height=dp(s, 82),
                outer_bg=t.page_bg,
            )
            pad_r = 0 if col == len(card_specs) - 1 else dp(s, 8)
            card.grid(row=0, column=col, sticky="nsew", padx=(0, pad_r))
            tk.Label(
                card.body,
                text=title,
                bg=t.surface,
                fg=t.text_muted,
                font=(t.font_family, 8),
                anchor="w",
            ).pack(fill="x")
            val_lbl = tk.Label(
                card.body,
                text="¥0.00",
                bg=t.surface,
                fg=val_fg,
                font=(t.font_family, 14, "bold"),
                anchor="w",
            )
            val_lbl.pack(fill="x", pady=(dp(s, 3), dp(s, 2)))
            sub_lbl = tk.Label(
                card.body,
                text="0 次 · 0 tok",
                bg=t.surface,
                fg=t.text_muted,
                font=(t.font_family, 8),
                anchor="w",
            )
            sub_lbl.pack(fill="x")
            self._kpi_widgets[key] = (val_lbl, sub_lbl)

        # Controls row: range filter + breakdown view + actions
        ctrl_row = tk.Frame(parent, bg=t.page_bg)
        ctrl_row.pack(fill="x", pady=(0, dp(s, 8)))

        v_range = tk.StringVar(value="全部时间")
        v_view = tk.StringVar(value="按模型汇总")
        self._cost_range_var = v_range
        self._cost_view_var = v_view

        ttk.Label(ctrl_row, text="统计范围:").pack(side="left")
        range_cb = ttk.Combobox(
            ctrl_row,
            textvariable=v_range,
            values=["全部时间", "今日", "近 7 天", "本月"],
            state="readonly",
            width=10,
        )
        range_cb.pack(side="left", padx=(dp(s, 6), dp(s, 14)))

        ttk.Label(ctrl_row, text="查看维度:").pack(side="left")
        view_cb = ttk.Combobox(
            ctrl_row,
            textvariable=v_view,
            values=["按模型汇总", "按日期汇总", "最近调用明细"],
            state="readonly",
            width=12,
        )
        view_cb.pack(side="left", padx=(dp(s, 6), dp(s, 10)))

        range_cb.bind("<<ComboboxSelected>>", lambda _e: self._refresh_cost_view())
        view_cb.bind("<<ComboboxSelected>>", lambda _e: self._refresh_cost_view())

        PillButton(
            ctrl_row,
            "重置统计",
            self._clear_ai_usage_stats,
            t,
            kind="danger",
            icon="trash",
            icon_size=dp(s, 11),
            font_size=8,
            padx=dp(s, 10),
            pady=dp(s, 4),
            radius=dp(s, 999),
        ).pack(side="right")

        PillButton(
            ctrl_row,
            "导出 CSV",
            self._export_ai_usage_csv,
            t,
            kind="neutral",
            icon="download",
            icon_size=dp(s, 11),
            font_size=8,
            padx=dp(s, 10),
            pady=dp(s, 4),
            radius=dp(s, 999),
        ).pack(side="right", padx=(0, dp(s, 6)))

        PillButton(
            ctrl_row,
            "刷新",
            self._refresh_cost_view,
            t,
            kind="neutral",
            icon="refresh",
            icon_size=dp(s, 11),
            font_size=8,
            padx=dp(s, 10),
            pady=dp(s, 4),
            radius=dp(s, 999),
        ).pack(side="right", padx=(0, dp(s, 6)))

        # Breakdown Treeview
        tree_wrap = tk.Frame(parent, bg=t.page_bg)
        tree_wrap.pack(fill="both", expand=True)

        cols = ("c1", "c2", "c3", "c4", "c5", "c6", "c7")
        tree = ttk.Treeview(tree_wrap, columns=cols, show="headings", height=10)
        vsb = ttk.Scrollbar(tree_wrap, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self._cost_tree = tree

        # Footer hint showing current unit price
        self._cost_footer_lbl = ttk.Label(parent, text="", style="Muted.TLabel")
        self._cost_footer_lbl.pack(fill="x", pady=(dp(s, 6), 0))

        self._refresh_cost_view()

    def _cost_since_timestamp(self) -> float | None:
        sel = self._cost_range_var.get() if hasattr(self, "_cost_range_var") else "全部时间"
        now = datetime.now()
        if sel == "今日":
            return now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        if sel == "近 7 天":
            return (now - timedelta(days=6)).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        if sel == "本月":
            return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp()
        return None

    def _refresh_cost_view(self) -> None:
        if not hasattr(self, "_cost_tree") or not self._cost_tree.winfo_exists():
            return
        s = getattr(self, "_scale", 1.0)
        cur_currency = str(self.config.get("ai", "pricing", "currency", default="CNY") or "CNY").upper()
        summary = self.cache.get_ai_cost_summary()

        for key in ("today", "month", "total", "saved"):
            bucket = summary[key]
            val_lbl, sub_lbl = self._kpi_widgets[key]
            val_lbl.configure(text=format_cost_map(bucket["costs"], default_currency=cur_currency))
            if key == "saved":
                sub_lbl.configure(
                    text=f"命中 {bucket['calls']} 次 · 省 {format_tokens(bucket['total_tokens'])} tok"
                )
            elif key == "total":
                sub_lbl.configure(
                    text=f"{bucket['calls']} 次 · 入{format_tokens(bucket['prompt_tokens'])}/出{format_tokens(bucket['completion_tokens'])}"
                )
            else:
                sub_lbl.configure(
                    text=f"{bucket['calls']} 次 · {format_tokens(bucket['total_tokens'])} tok"
                )

        since_ts = self._cost_since_timestamp()
        view = self._cost_view_var.get()
        tree = self._cost_tree
        for item in tree.get_children():
            tree.delete(item)

        if view == "按模型汇总":
            headers = [
                ("c1", "模型", dp(s, 175), "w", True),
                ("c2", "调用", dp(s, 58), "center", False),
                ("c3", "输入 Token", dp(s, 86), "e", False),
                ("c4", "输出 Token", dp(s, 86), "e", False),
                ("c5", "实际费用", dp(s, 96), "e", False),
                ("c6", "缓存命中", dp(s, 68), "center", False),
                ("c7", "缓存节省", dp(s, 96), "e", False),
            ]
            for cid, text, w, anchor, stretch in headers:
                tree.heading(cid, text=text)
                tree.column(cid, width=w, anchor=anchor, stretch=stretch)
            rows = self.cache.get_ai_usage_by_model(since_ts=since_ts)
            for row in rows:
                tree.insert(
                    "",
                    "end",
                    values=(
                        row["model"],
                        row["calls"],
                        format_tokens(row["prompt_tokens"]),
                        format_tokens(row["completion_tokens"]),
                        format_cost_map(row["costs"], cur_currency),
                        row["cache_hits"],
                        format_cost_map(row["saved_costs"], cur_currency),
                    ),
                )
        elif view == "按日期汇总":
            headers = [
                ("c1", "日期", dp(s, 110), "center", False),
                ("c2", "调用", dp(s, 64), "center", False),
                ("c3", "输入 Token", dp(s, 96), "e", False),
                ("c4", "输出 Token", dp(s, 96), "e", False),
                ("c5", "当日费用", dp(s, 108), "e", True),
                ("c6", "缓存命中", dp(s, 72), "center", False),
                ("c7", "当日节省", dp(s, 108), "e", False),
            ]
            for cid, text, w, anchor, stretch in headers:
                tree.heading(cid, text=text)
                tree.column(cid, width=w, anchor=anchor, stretch=stretch)
            rows = self.cache.get_ai_usage_by_day(since_ts=since_ts)
            for row in rows:
                tree.insert(
                    "",
                    "end",
                    values=(
                        row["day"],
                        row["calls"],
                        format_tokens(row["prompt_tokens"]),
                        format_tokens(row["completion_tokens"]),
                        format_cost_map(row["costs"], cur_currency),
                        row["cache_hits"],
                        format_cost_map(row["saved_costs"], cur_currency),
                    ),
                )
        else:
            headers = [
                ("c1", "时间", dp(s, 122), "center", False),
                ("c2", "类型", dp(s, 68), "center", False),
                ("c3", "模型", dp(s, 138), "w", True),
                ("c4", "输入 Token", dp(s, 74), "e", False),
                ("c5", "输出 Token", dp(s, 74), "e", False),
                ("c6", "费用", dp(s, 88), "e", False),
                ("c7", "来源", dp(s, 88), "center", False),
            ]
            for cid, text, w, anchor, stretch in headers:
                tree.heading(cid, text=text)
                tree.column(cid, width=w, anchor=anchor, stretch=stretch)
            logs = self.cache.list_ai_usage_logs(limit=120, since_ts=since_ts)
            for log in logs:
                ts_str = datetime.fromtimestamp(log.created_at).strftime("%m-%d %H:%M:%S")
                kind_str = "视觉OCR" if log.kind == "ocr" else "AI 翻译"
                cost_str = format_cost(log.cost, log.currency)
                if log.from_cache:
                    src_str = "⚡ 缓存省"
                    cost_str = f"省 {cost_str}"
                elif log.estimated:
                    src_str = "≈ 估算"
                else:
                    src_str = "✓ 精确"
                tree.insert(
                    "",
                    "end",
                    values=(
                        ts_str,
                        kind_str,
                        log.model,
                        format_tokens(log.prompt_tokens),
                        format_tokens(log.completion_tokens),
                        cost_str,
                        src_str,
                    ),
                )

        if hasattr(self, "_cost_footer_lbl") and self._cost_footer_lbl.winfo_exists():
            model_name = self.config.get("ai", "model", default="") or "(未配置模型)"
            in_p = self.config.get("ai", "pricing", "input_per_1m", default=2.0)
            out_p = self.config.get("ai", "pricing", "output_per_1m", default=3.0)
            sym = "$" if cur_currency == "USD" else "¥"
            self._cost_footer_lbl.configure(
                text=(
                    f"当前模型: {model_name} · 计费单价: 输入 {sym}{in_p} / 输出 {sym}{out_p} (每百万 Token，"
                    "可在「AI 翻译配置」中调整) · 优先使用 API 返回精确 Token"
                )
            )

    def _export_ai_usage_csv(self) -> None:
        default_name = f"litetranslate_ai_cost_{datetime.now().strftime('%Y%m%d')}.csv"
        filepath = filedialog.asksaveasfilename(
            parent=self.win,
            title="导出 AI 费用统计明细",
            initialfile=default_name,
            defaultextension=".csv",
            filetypes=[("CSV 表格文件", "*.csv"), ("所有文件", "*.*")],
        )
        if not filepath:
            return
        try:
            count = self.cache.export_ai_usage_csv(Path(filepath))
            messagebox.showinfo(
                "导出成功", f"已导出 {count} 条 AI 调用与缓存节省记录到：\n{filepath}", parent=self.win
            )
        except Exception as ex:
            messagebox.showerror("导出失败", f"导出 CSV 失败：\n{ex}", parent=self.win)

    def _clear_ai_usage_stats(self) -> None:
        if messagebox.askyesno(
            "确认重置",
            "确定清空所有 AI 费用与 Token 统计记录吗？\n（不会删除已保存的翻译缓存）",
            parent=self.win,
        ):
            self.cache.clear_ai_usage()
            self._refresh_cost_view()

    def _build_cache_tab(self, parent: ttk.Frame, t) -> None:
        cfg = self.config
        s = getattr(self, "_scale", 1.0)

        # Stats summary card
        stats_card = RoundedPanel(
            parent,
            radius=dp(s, 16),
            fill=t.surface,
            stroke=t.glass_stroke,
            padding=(dp(s, 14), dp(s, 12)),
            auto_height=True,
        )
        stats_card.pack(fill="x", pady=(0, dp(s, 10)))
        self._stats_lbl = tk.Label(
            stats_card.body,
            text="",
            bg=t.surface,
            fg=t.text,
            font=(t.font_family, 9),
            justify="left",
            anchor="w",
            padx=0,
            pady=0,
        )
        self._stats_lbl.pack(fill="x")

        # Cache config row
        opt_row = ttk.Frame(parent)
        opt_row.pack(fill="x", pady=(0, 8))

        v_enabled = tk.BooleanVar(value=bool(cfg.get("cache", "enabled", default=True)))
        v_ttl = tk.StringVar(value=str(cfg.get("cache", "ttl_days", default=30)))
        v_max = tk.StringVar(value=str(cfg.get("cache", "max_entries", default=10000)))
        self._vars["cache_enabled"] = v_enabled
        self._vars["cache_ttl"] = v_ttl
        self._vars["cache_max"] = v_max

        ttk.Checkbutton(opt_row, text="启用翻译缓存", variable=v_enabled).pack(side="left", padx=(0, 14))
        ttk.Label(opt_row, text="过期天数(0=永久):").pack(side="left")
        ttk.Entry(opt_row, textvariable=v_ttl, width=6).pack(side="left", padx=(4, 14))
        ttk.Label(opt_row, text="最大条数:").pack(side="left")
        ttk.Entry(opt_row, textvariable=v_max, width=8).pack(side="left", padx=(4, 0))

        # Search + action buttons
        search_row = tk.Frame(parent, bg=t.page_bg)
        search_row.pack(fill="x", pady=(0, dp(s, 8)))
        v_query = tk.StringVar()
        ttk.Label(search_row, text="搜索缓存:").pack(side="left")
        search_entry = ttk.Entry(search_row, textvariable=v_query)
        search_entry.pack(side="left", fill="x", expand=True, padx=(dp(s, 6), dp(s, 10)))

        def _refresh_list(*_args):
            self._refresh_cache_view(v_query.get())

        search_entry.bind("<Return>", _refresh_list)
        PillButton(
            search_row,
            "刷新",
            _refresh_list,
            t,
            kind="neutral",
            icon="refresh",
            icon_size=dp(s, 11),
            font_size=8,
            padx=dp(s, 10),
            pady=dp(s, 4),
            radius=dp(s, 999),
        ).pack(side="left", padx=(0, dp(s, 6)))

        PillButton(
            search_row,
            "清空翻译缓存",
            self._clear_translation_cache,
            t,
            kind="danger",
            icon="trash",
            icon_size=dp(s, 11),
            font_size=8,
            padx=dp(s, 10),
            pady=dp(s, 4),
            radius=dp(s, 999),
        ).pack(side="left", padx=(0, dp(s, 6)))

        PillButton(
            search_row,
            "清空音频缓存",
            self._clear_audio_cache,
            t,
            kind="neutral",
            icon="trash",
            icon_size=dp(s, 11),
            font_size=8,
            padx=dp(s, 10),
            pady=dp(s, 4),
            radius=dp(s, 999),
        ).pack(side="left")

        # Treeview for recent cache entries (DPI-scaled columns + scrollbar)
        tree_wrap = tk.Frame(parent, bg=t.page_bg)
        tree_wrap.pack(fill="both", expand=True)

        cols = ("engine", "hits", "src", "tgt")
        tree = ttk.Treeview(tree_wrap, columns=cols, show="headings", height=9)
        tree.heading("engine", text="引擎")
        tree.heading("hits", text="命中")
        tree.heading("src", text="原文")
        tree.heading("tgt", text="译文")
        tree.column("engine", width=dp(s, 80), stretch=False)
        tree.column("hits", width=dp(s, 52), stretch=False, anchor="center")
        tree.column("src", width=dp(s, 250))
        tree.column("tgt", width=dp(s, 270))
        vsb = ttk.Scrollbar(tree_wrap, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self._cache_tree = tree
        self._cache_query_var = v_query

        self._refresh_cache_view("")

    def _refresh_cache_view(self, query: str = "") -> None:
        st = self.cache.get_stats()
        tts_mb = self.audio_cache.size_mb()
        summary = (
            f"翻译缓存  {st['entries']} 条（热内存 LRU {st['memory_entries']} 条）    ·    "
            f"缓存命中率  {st['hit_rate']}%（{st['cache_hits']} 次命中 / {st['api_calls']} 次请求）\n"
            f"累计节省字符  {st['saved_chars']} 字符（其中 AI 节省 {st['ai_saved_chars']} 字符）    ·    "
            f"磁盘占用  翻译库 {st['db_size_kb']} KB · 语音缓存 {tts_mb} MB"
        )
        if hasattr(self, "_stats_lbl") and self._stats_lbl.winfo_exists():
            self._stats_lbl.configure(text=summary)

        if hasattr(self, "_cache_tree") and self._cache_tree.winfo_exists():
            for item in self._cache_tree.get_children():
                self._cache_tree.delete(item)
            for entry in self.cache.list_recent(limit=60, query=query):
                s = entry.source_text.replace("\n", " ")[:48]
                tr = entry.translated_text.replace("\n", " ")[:48]
                eng = entry.model if (entry.engine == "ai" and entry.model) else entry.engine
                self._cache_tree.insert(
                    "", "end", iid=entry.cache_key, values=(eng[:12], entry.hit_count, s, tr)
                )

    def _clear_translation_cache(self) -> None:
        if messagebox.askyesno("确认清空", "确定清空所有本地翻译缓存吗？", parent=self.win):
            self.cache.clear_all(reset_stats=False)
            self._refresh_cache_view(self._cache_query_var.get())

    def _clear_audio_cache(self) -> None:
        removed = self.audio_cache.clear()
        self._refresh_cache_view(self._cache_query_var.get())
        messagebox.showinfo("已清空", f"已清理 {removed} 个语音缓存文件。", parent=self.win)

    def _apply_tts_vars_temporarily(self) -> None:
        tts_mode_txt = str(self._vars["tts_mode"].get())
        self.config.set("tts", "mode", "online" if "在线" in tts_mode_txt else "offline")

        prov_lbl = str(self._vars["tts_provider"].get())
        prov_code = next(
            (code for code, lbl in ONLINE_TTS_PROVIDERS if lbl == prov_lbl),
            "mimo" if "MiMo" in prov_lbl else ("google" if "Google" in prov_lbl else "youdao"),
        )
        self.config.set("tts", "online_provider", prov_code)

        if "mimo_base_url" in self._vars:
            self.config.set(
                "tts",
                "mimo",
                "base_url",
                str(self._vars["mimo_base_url"].get()).strip() or "https://api.xiaomimimo.com/v1",
            )
            self.config.set("tts", "mimo", "api_key", str(self._vars["mimo_api_key"].get()).strip())
            self.config.set(
                "tts",
                "mimo",
                "model",
                str(self._vars["mimo_model"].get()).strip() or "mimo-v2.5-tts",
            )
            voice_lbl = str(self._vars["mimo_voice"].get()).strip()
            voice_code = next(
                (code for code, lbl in MIMO_TTS_VOICES if lbl == voice_lbl),
                voice_lbl or "auto",
            )
            self.config.set("tts", "mimo", "voice", voice_code)
            self.config.set("tts", "mimo", "style", str(self._vars["mimo_style"].get()).strip())
            fmt = str(self._vars["mimo_format"].get()).strip().lower()
            self.config.set("tts", "mimo", "format", fmt if fmt in ("mp3", "wav") else "mp3")

        try:
            self.config.set("tts", "rate", float(self._vars["tts_rate"].get()))
        except ValueError:
            pass
        try:
            self.config.set("tts", "volume", float(self._vars["tts_volume"].get()))
        except ValueError:
            pass

    def _save_all(self) -> None:
        cfg = self.config
        # Engine reverse lookup
        eng_lbl = str(self._vars["engine"].get())
        eng_id = next((k for k, v in ENGINE_LABELS.items() if v == eng_lbl), "bing")
        cfg.set("engine", eng_id)

        tgt_lbl = str(self._vars["target_lang"].get())
        tgt_code = next((c for c, l in TARGET_LANGUAGES if l == tgt_lbl), "auto")
        cfg.set("target_lang", tgt_code)
        cfg.set("proxy", str(self._vars["proxy"].get()).strip())

        cfg.set("hotkeys", "translate", str(self._vars["hk_translate"].get()).strip())
        cfg.set("hotkeys", "screenshot_ocr", str(self._vars["hk_ocr"].get()).strip())
        cfg.set("hotkeys", "quick_input", str(self._vars["hk_input"].get()).strip())
        cfg.set("hotkeys", "double_copy_enabled", bool(self._vars["double_copy"].get()))
        try:
            cfg.set("hotkeys", "double_copy_interval_ms", max(200, min(1500, int(self._vars["double_copy_ms"].get()))))
        except ValueError:
            pass
        cfg.set("hotkeys", "restore_clipboard", bool(self._vars["restore_clipboard"].get()))

        cfg.set("ui", "auto_hide", bool(self._vars["auto_hide"].get()))
        cfg.set("word_mode", bool(self._vars["word_mode"].get()))
        cfg.set("ui", "theme", "light" if "亮色" in str(self._vars["theme"].get()) else "dark")
        try:
            cfg.set("ui", "opacity", max(0.75, min(1.0, float(self._vars["opacity"].get()))))
        except ValueError:
            pass

        # AI
        cfg.set("ai", "preset", str(self._vars["ai_preset"].get()))
        cfg.set("ai", "base_url", str(self._vars["ai_base_url"].get()).strip())
        cfg.set("ai", "api_key", str(self._vars["ai_api_key"].get()).strip())
        cfg.set("ai", "model", str(self._vars["ai_model"].get()).strip())
        try:
            cfg.set("ai", "temperature", max(0.0, min(1.5, float(self._vars["ai_temp"].get()))))
        except ValueError:
            pass
        cfg.set("ai", "stream", bool(self._vars["ai_stream"].get()))
        cfg.set("ai", "system_prompt", self._prompt_box.get("1.0", "end").strip())
        cur_txt = str(self._vars["ai_currency"].get())
        cfg.set("ai", "pricing", "currency", "USD" if "USD" in cur_txt else "CNY")
        try:
            cfg.set("ai", "pricing", "input_per_1m", max(0.0, float(self._vars["ai_in_price"].get())))
        except ValueError:
            pass
        try:
            cfg.set("ai", "pricing", "output_per_1m", max(0.0, float(self._vars["ai_out_price"].get())))
        except ValueError:
            pass

        # Save/refresh named API schemes: if a scheme is selected it is updated
        # in place; otherwise active_profile is cleared unless it still matches.
        profiles = get_ai_profiles(cfg)
        snap = ai_profile_snapshot(cfg.get("ai", default={}) or {})
        selected_profile = str(self._vars.get("ai_profile").get() if "ai_profile" in self._vars else "").strip()
        if selected_profile and selected_profile in profiles:
            profiles[selected_profile] = snap
            cfg.set("ai", "profiles", profiles)
            cfg.set("ai", "active_profile", selected_profile)
        else:
            active = str(cfg.get("ai", "active_profile", default="") or "")
            if active in profiles and ai_profile_matches(snap, profiles[active]):
                cfg.set("ai", "active_profile", active)
            else:
                cfg.set("ai", "active_profile", "")

        # TTS & OCR
        self._apply_tts_vars_temporarily()
        cfg.set("tts", "cache_enabled", bool(self._vars["tts_cache"].get()))
        cfg.set("tts", "prefetch_word", bool(self._vars["tts_prefetch"].get()))
        ocr_txt = str(self._vars["ocr_mode"].get())
        cfg.set("ocr", "mode", "ai_vision" if "AI" in ocr_txt else "windows")
        cfg.set("ocr", "language", str(self._vars["ocr_lang"].get()))
        cfg.set("ocr", "ai_vision_model", str(self._vars["ocr_ai_model"].get()).strip())

        # Cache
        cfg.set("cache", "enabled", bool(self._vars["cache_enabled"].get()))
        try:
            ttl = max(0, int(self._vars["cache_ttl"].get()))
            mx = max(100, int(self._vars["cache_max"].get()))
            cfg.set("cache", "ttl_days", ttl)
            cfg.set("cache", "max_entries", mx)
            self.cache.update_limits(
                cfg.get("cache", "memory_lru_size", default=256), mx, ttl
            )
        except ValueError:
            pass

        cfg.save()
        if "auto_start" in self._vars:
            want_auto = bool(self._vars["auto_start"].get())
            if want_auto != is_auto_start_enabled():
                try:
                    set_auto_start(want_auto)
                except Exception as ex:
                    messagebox.showerror(
                        "开机自启设置失败",
                        f"已保存其他配置，但更新开机自启动失败：\n{ex}",
                        parent=self.win,
                    )
        self.on_saved()
        self._close()

    def _close(self) -> None:
        if self.win and self.win.winfo_exists():
            self.win.destroy()
        self.win = None
        gc.collect()
        trim_working_set()
