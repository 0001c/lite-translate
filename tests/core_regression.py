"""Logic regression checks for core translation paths touched indirectly by the UI refactor.

Run: .venv/Scripts/python.exe tests/core_regression.py
Uses isolated temp config/cache; makes no network calls.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.gettempdir()) / "lt_core_regression"
TMP.mkdir(parents=True, exist_ok=True)
os.environ["LITETRANSLATE_DATA_DIR"] = str(TMP / "data")

import tkinter as tk  # noqa: E402
from tkinter import ttk  # noqa: E402

from lite_translate.cache import AudioDiskCache, TranslationCache  # noqa: E402
from lite_translate.config import ConfigManager  # noqa: E402
from lite_translate.lang import normalize_text  # noqa: E402
from lite_translate.translators import TranslationResult  # noqa: E402
from lite_translate.ui.popup import FloatingPopup  # noqa: E402
from lite_translate.ui.theme import (  # noqa: E402
    DARK_THEME,
    LIGHT_THEME,
    apply_glass_window,
    blend,
    hex_to_rgb,
)
from lite_translate.ui.widgets import _parent_bg  # noqa: E402
from lite_translate.win32_host import enable_dpi_awareness, parse_hotkey  # noqa: E402


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)
    print(f"  ok  {msg}")


def test_theme_tokens() -> None:
    print("[theme tokens]")
    for t in (DARK_THEME, LIGHT_THEME):
        for field in (
            "win_tint", "surface", "inset", "glass_stroke", "glass_stroke_strong",
            "text", "text_muted", "text_secondary", "accent", "accent_hover",
            "accent_line", "accent_soft", "success", "info", "danger", "blur_tint",
        ):
            val = getattr(t, field)
            r, g, b = hex_to_rgb(val)
            check(len(val) == 7 and val.startswith("#"), f"{t.name}.{field}={val} is #RRGGBB")
    check(blend("#000000", "#FFFFFF", 0.5) == "#808080", "blend midpoint")
    check(blend("#123456", "#ABCDEF", 0.0) == "#123456", "blend t=0")
    check(blend("#123456", "#ABCDEF", 1.0) == "#ABCDEF", "blend t=1")


def test_hotkeys_and_norm() -> None:
    print("[core helpers]")
    check(normalize_text("  Hello   World \n") == "Hello   World", "normalize_text trims outer/line-end spaces, keeps case")
    check(normalize_text("A  \r\nB  ") == "A\nB", "normalize_text normalizes CRLF and line endings")
    check(parse_hotkey("Alt+Q") is not None, "parse_hotkey Alt+Q")
    check(parse_hotkey("Ctrl+Shift+T") is not None, "parse_hotkey Ctrl+Shift+T")
    check(parse_hotkey("F8") is not None, "parse_hotkey F8")
    check(parse_hotkey("Ctrl+NotAKey") is None, "parse_hotkey rejects invalid")


def test_cache_roundtrip() -> None:
    print("[cache roundtrip]")
    db = TMP / "cache_regression.db"
    for p in (db, db.with_name(db.name + "-wal"), db.with_name(db.name + "-shm")):
        if p.exists():
            p.unlink()
    cache = TranslationCache(db_path=db)
    cache.put(
        cache_key="k1",
        source_text="Good design",
        translated_text="好的设计",
        source_lang="en",
        target_lang="zh-Hans",
        detected_lang="en",
        engine="ai",
        model="deepseek-chat",
        prompt_tokens=10,
        completion_tokens=8,
    )
    entry = cache.get("k1")
    check(entry is not None and entry.translated_text == "好的设计", "cache put/get returns translation")
    stats = cache.get_stats()
    check(stats["entries"] >= 1, "cache stats count entries")
    audio = AudioDiskCache(TMP / "tts_regression")
    check(audio.size_mb() >= 0, "audio cache readable")
    cache.close()


def test_popup_edit_flow() -> None:
    print("[popup interaction logic]")
    enable_dpi_awareness()
    root = tk.Tk()
    root.withdraw()
    cfg = ConfigManager(TMP / "popup_cfg.json")
    cfg.set("ui", "theme", "dark")
    cfg.set("ui", "popup_width", 480)
    cfg.set("engine", "bing")
    cfg.set("target_lang", "zh-Hans")
    cfg.set("ui", "blur", False)
    calls: list[tuple] = []

    popup = FloatingPopup(
        root,
        cfg,
        on_retranslate=lambda *a: calls.append(a),
        on_speak=lambda *a: None,
        on_stop_speak=lambda: None,
        on_open_settings=lambda: None,
        on_suppress_clipboard=lambda _d: None,
    )
    popup.show_loading("Hello world", 120, 120, engine="bing", target_lang="zh-Hans")
    for _ in range(10):
        root.update()
        time.sleep(0.03)
    popup.win.withdraw()  # keep the desktop quiet for the rest of the test
    check(popup._get_current_source_text() == "Hello world", "loading state fills editable source")

    # Editing the source marks it dirty and flips the action button to 翻译
    popup._src_box.focus_set()
    popup._src_box.insert("end", "!")
    popup._on_src_modified()
    check(popup._src_dirty is True, "editing marks source dirty")
    check(popup._btn_edit_src is not None and popup._btn_edit_src._text == "翻译", "edit chip becomes 翻译 when dirty")

    # Enter / 翻译 submits the edited text with current engine/target, no force refresh
    popup._submit_source_edit()
    check(
        len(calls) == 1 and calls[-1] == ("Hello world!", "bing", "zh-Hans", False),
        "retranslate called with edited text, engine, target, force=False",
    )

    # A late result for the original text must not clobber the dirty edited source
    result = TranslationResult(
        source_text="Hello world",
        translated_text="你好，世界！",
        source_lang="en",
        target_lang="zh-Hans",
        detected_lang="en",
        engine="ai",
        model="deepseek-chat",
        from_cache=True,
        elapsed_ms=9,
        hit_count=1,
        prompt_tokens=10,
        completion_tokens=8,
        total_tokens=18,
        cost=0.0001,
    )
    popup.show_result(result)
    check(popup._get_current_source_text() == "Hello world!", "dirty source preserved on result")
    check(popup._translated_text == "你好，世界！", "translation stored from result")
    check(popup._badge is not None and "缓存" in popup._badge._text, "cache badge text updated")
    check(popup._btn_engine is not None and "AI" in popup._btn_engine._text, "engine pill follows result engine")

    # Refresh, engine switch and target switch keep original semantics
    popup._force_refresh()
    check(calls[-1] == ("Hello world!", "ai", "zh-Hans", True), "force refresh sets force=True")
    popup._switch_engine("bing")
    check(calls[-1] == ("Hello world!", "bing", "zh-Hans", False), "engine switch retranslates")
    popup._switch_target("en")
    check(calls[-1] == ("Hello world!", "bing", "en", False), "target switch retranslates")

    # Speaking state toggles labels/icons without raising
    popup.set_speaking_state("target")
    check(popup._btn_speak_tgt is not None and popup._btn_speak_tgt._text == "停止", "speaking state shows 停止")
    popup.set_speaking_state(None)
    check(popup._btn_speak_tgt is not None and popup._btn_speak_tgt._text == "朗读", "speaking state restores 朗读")
    popup.set_speaking_state("source")
    popup.set_speaking_state(None)

    # Error state
    popup.show_error("请求超时")
    check(popup._badge is not None and popup._badge._text == "请求失败", "error badge updated")
    check("请求超时" in popup._tgt_box.get("1.0", "end-1c"), "error message shown in target box")

    popup.win.destroy()
    root.destroy()


def test_glass_window_fallback_and_ttk_parent_bg() -> None:
    """Regression: Acrylic stays disabled and ttk parents resolve their style background.

    Acrylic (SetWindowCompositionAttribute) could leave dark Tk windows as a
    blank blurred slab on Windows 11 26300 until a foreign repaint occurred;
    ttk.Frame has no ``bg`` option, and a dark fallback produced black corner
    wedges around rounded light-theme cards.
    """
    print("[glass fallback / ttk parent bg]")
    root = tk.Tk()
    root.withdraw()
    try:
        style = ttk.Style(root)
        style.configure("TFrame", background="#F5F7FE")
        holder = tk.Frame(root, bg="#F5F7FE")
        frame = ttk.Frame(holder)
        frame.pack()
        root.update_idletasks()
        check(_parent_bg(frame) == "#F5F7FE", "ttk.Frame parent resolves TFrame background")
        check(_parent_bg(holder) == "#F5F7FE", "tk.Frame parent resolves bg directly")

        win = tk.Toplevel(root)
        win.withdraw()
        for theme, opacity, expected in ((DARK_THEME, 0.75, 0.92), (LIGHT_THEME, 0.97, 0.97)):
            applied = apply_glass_window(win, theme, opacity=opacity, allow_blur=True)
            root.update_idletasks()
            check(applied is False, f"{theme.name}: acrylic backdrop disabled")
            check(str(win.cget("bg")).upper() == theme.win_tint.upper(), f"{theme.name}: tint bg restored")
            alpha = float(win.attributes("-alpha"))
            check(abs(alpha - expected) < 0.03, f"{theme.name}: alpha {alpha:.2f} ~ {expected:.2f}")
        win.destroy()
    finally:
        root.destroy()


def test_aa_rasterization() -> None:
    """Canvas anti-aliasing layer: transparent corners, visible strokes, cached images."""
    print("[aa rasterization]")
    from lite_translate.ui import aa  # noqa: PLC0415

    check(aa.pil_available(), "Pillow raster helper is available")
    rr = aa.round_rect_image(60, 32, 14, "#5B63F5", "#1E293B", 1.0, "#9AA6FF")
    check(rr is not None and rr.size == (60, 32), "rounded rect raster has requested size")
    check(rr is aa.round_rect_image(60, 32, 14, "#5B63F5", "#1E293B", 1.0, "#9AA6FF"), "identical raster reused from cache")
    check(rr.getpixel((0, 0))[3] == 0, "rounded corner pixel is transparent")
    check(rr.getpixel((30, 16))[3] == 255, "rounded rect centre is opaque")
    edge_alpha = {rr.getpixel((x, 0))[3] for x in range(10, 50)}
    check(any(0 < a < 255 for a in edge_alpha), "curved edge contains anti-aliased alpha values")

    icon, side = aa.icon_image("refresh", 22, "#111827", 2.4)
    check(icon is not None and side == 24, "icon raster has size + 1px margin per side")
    alphas = {icon.getpixel((x, y))[3] for x in range(side) for y in range(side)}
    check(0 in alphas and 255 in alphas and any(0 < a < 255 for a in alphas), "icon has transparent, opaque and AA edge pixels")


def test_ai_presets_and_profiles() -> None:
    print("[ai presets / saved profiles]")
    from lite_translate.config import (  # noqa: PLC0415
        AI_PRESETS,
        ai_profile_matches,
        ai_profile_snapshot,
        get_ai_profiles,
    )
    from lite_translate.ui import settings as settings_mod  # noqa: PLC0415

    check(len(AI_PRESETS) >= 12, f"provider preset catalog expanded ({len(AI_PRESETS)} presets)")
    for name, p in AI_PRESETS.items():
        check("http" in str(p.get("base_url", "")) and "://" in str(p.get("base_url", "")), f"{name}: base_url present")
        check(bool(p.get("model")), f"{name}: default model present")
        check(str(p["model"]) in list(p.get("models") or []), f"{name}: default model listed in suggestions")
        check(p.get("needs_key", True) in (True, False), f"{name}: needs_key flag valid")

    # Config roundtrip + snapshot matching
    pfile = TMP / "ai_profiles_cfg.json"
    if pfile.exists():
        pfile.unlink()
    cfg = ConfigManager(pfile)
    snap = ai_profile_snapshot(
        {
            "preset": "DeepSeek",
            "base_url": "https://api.deepseek.com/v1",
            "api_key": "sk-abc",
            "model": "deepseek-chat",
            "temperature": 0.2,
            "stream": True,
            "pricing": {"currency": "CNY", "input_per_1m": 2, "output_per_1m": 3},
        }
    )
    profiles = get_ai_profiles(cfg)
    profiles["DeepSeek 主力"] = snap
    cfg.set("ai", "profiles", profiles)
    cfg.set("ai", "active_profile", "DeepSeek 主力")
    for _k, _v in snap.items():
        cfg.set("ai", _k, _v)
    cfg.save()
    reloaded = ConfigManager(pfile)
    check(get_ai_profiles(reloaded)["DeepSeek 主力"]["api_key"] == "sk-abc", "profile persists key across reload")
    check(reloaded.get("ai", "active_profile") == "DeepSeek 主力", "active_profile persisted")
    cur = ai_profile_snapshot(reloaded.get("ai", default={}))
    check(ai_profile_matches(cur, snap), "default ai snapshot matches saved profile")

    # Settings UI: preset autofill -> fill only key -> save scheme -> switch -> restore
    enable_dpi_awareness()
    root = tk.Tk()
    root.withdraw()
    from lite_translate.cache import AudioDiskCache, TranslationCache  # noqa: PLC0415
    from lite_translate.translators import OpenAICompatTranslator  # noqa: PLC0415
    from lite_translate.tts import TTSManager  # noqa: PLC0415
    from lite_translate.ui.settings import SettingsDialog  # noqa: PLC0415

    uicfg_path = TMP / "ai_ui_cfg.json"
    for p in (uicfg_path, TMP / "ai_ui_cache.db", TMP / "ai_ui_cache.db-wal", TMP / "ai_ui_cache.db-shm"):
        if p.exists():
            p.unlink()
    uicfg = ConfigManager(uicfg_path)
    cache_ui = TranslationCache(db_path=TMP / "ai_ui_cache.db")
    audio_ui = AudioDiskCache(TMP / "ai_ui_tts")
    tts_ui = TTSManager(uicfg, audio_ui)
    dlg = SettingsDialog(root, uicfg, cache_ui, audio_ui, tts_ui, OpenAICompatTranslator(), on_saved=lambda: None)
    dlg.show()
    dlg.win.withdraw()
    try:
        v = dlg._vars
        v["ai_preset"].set("OpenAI")
        dlg._ai_preset_cb.event_generate("<<ComboboxSelected>>")
        root.update()
        check(v["ai_base_url"].get() == "https://api.openai.com/v1", "preset switch fills base_url")
        check(v["ai_model"].get() == "gpt-4o-mini", "preset switch fills default model")
        check("USD" in v["ai_currency"].get(), "preset switch fills currency")
        check("gpt-4o" in list(dlg._ai_model_cb.cget("values")), "model suggestions follow preset")
        check(dlg._ai_key_url[0].startswith("https://platform.openai.com"), "key acquisition link follows preset")
        check(v["ai_api_key"].get() == "", "switching to a provider with no saved key clears old key")

        v["ai_api_key"].set("sk-openai-test")
        orig_ask = settings_mod.simpledialog.askstring
        orig_yesno = settings_mod.messagebox.askyesno
        settings_mod.simpledialog.askstring = lambda *a, **k: "OpenAI 备用"
        settings_mod.messagebox.askyesno = lambda *a, **k: True
        try:
            dlg._ai_save_profile()
        finally:
            settings_mod.simpledialog.askstring = orig_ask
            settings_mod.messagebox.askyesno = orig_yesno
        saved = get_ai_profiles(ConfigManager(TMP / "ai_ui_cfg.json"))
        check(saved.get("OpenAI 备用", {}).get("api_key") == "sk-openai-test", "scheme saved to config.json immediately")

        # Switch to another provider, then back via saved scheme
        v["ai_preset"].set("Moonshot (Kimi)")
        dlg._ai_preset_cb.event_generate("<<ComboboxSelected>>")
        root.update()
        check(v["ai_api_key"].get() == "", "new provider starts without a key")
        v["ai_profile"].set("OpenAI 备用")
        dlg._ai_profile_cb.event_generate("<<ComboboxSelected>>")
        root.update()
        check(v["ai_base_url"].get() == "https://api.openai.com/v1", "scheme restores base_url")
        check(v["ai_api_key"].get() == "sk-openai-test", "scheme restores API key")
        check(v["ai_model"].get() == "gpt-4o-mini", "scheme restores model")
        check(dlg._ai_key_url[0].startswith("https://platform.openai.com"), "scheme restores key link")

        # Switching by preset alone should also reuse a previously saved provider key
        v["ai_preset"].set("DeepSeek")
        dlg._ai_preset_cb.event_generate("<<ComboboxSelected>>")
        root.update()
        check(v["ai_api_key"].get() == "", "no saved DeepSeek profile → key empty")
        # Save DeepSeek key, switch away and back to test key memory
        v["ai_api_key"].set("sk-ds-test")
        settings_mod.simpledialog.askstring = lambda *a, **k: "DeepSeek 主力"
        settings_mod.messagebox.askyesno = lambda *a, **k: True
        try:
            dlg._ai_save_profile()
        finally:
            settings_mod.simpledialog.askstring = orig_ask
            settings_mod.messagebox.askyesno = orig_yesno
        v["ai_preset"].set("Ollama (本地免费)")
        dlg._ai_preset_cb.event_generate("<<ComboboxSelected>>")
        root.update()
        check(v["ai_base_url"].get() == "http://127.0.0.1:11434/v1", "local preset fills localhost url")
        check("无需 API Key" in dlg._ai_key_url[0] or dlg._ai_key_url[0] == "", "local preset needs no key")
        v["ai_preset"].set("DeepSeek")
        dlg._ai_preset_cb.event_generate("<<ComboboxSelected>>")
        root.update()
        check(v["ai_api_key"].get() == "sk-ds-test", "preset switch reuses saved provider key")

        # Saving settings updates selected scheme in place
        v["ai_profile"].set("DeepSeek 主力")
        dlg._ai_profile_cb.event_generate("<<ComboboxSelected>>")
        root.update()
        v["ai_model"].set("deepseek-reasoner")
        dlg._save_all()
        reloaded2 = ConfigManager(TMP / "ai_ui_cfg.json")
        check(
            get_ai_profiles(reloaded2)["DeepSeek 主力"]["model"] == "deepseek-reasoner",
            "保存并应用 updates selected scheme",
        )
        check(reloaded2.get("ai", "model") == "deepseek-reasoner", "保存并应用 writes active fields")
        check(reloaded2.get("ai", "active_profile") == "DeepSeek 主力", "active profile retained")
    finally:
        dlg._close()
        cache_ui.close()
        root.destroy()


def test_double_copy_detector() -> None:
    """Regression: one browser copy emitting several clipboard notifications must not fire."""
    print("[double-copy detector]")
    from lite_translate.win32_host import COPY_BURST_GAP_SEC, DoubleCopyDetector  # noqa: PLC0415

    check(COPY_BURST_GAP_SEC < 0.2, "burst gap stays below the 200 ms configurable minimum")

    # Chromium address-bar copy: one Ctrl+C -> notifications ~1 ms apart.
    d = DoubleCopyDetector()
    fired = [d.update(t, True, 0.55) for t in (0.000, 0.001, 0.003)]
    check(not any(fired), "single copy burst (3 notifications within ms) never triggers")

    # Two distinct copies, each with its own burst, fire exactly once at the second.
    d = DoubleCopyDetector()
    fired = [d.update(t, True, 0.55) for t in (0.000, 0.002, 0.300, 0.301, 0.303)]
    check(fired == [False, False, True, False, False], "second copy fires once; its trailing notifications are absorbed")

    # Continuing copies keep alternating arm / fire; tails never arm phantom copies.
    fired = [d.update(t, True, 0.55) for t in (0.600, 0.602, 0.900, 0.901, 0.903)]
    check(fired == [False, False, True, False, False], "subsequent copy bursts still alternate arm/fire")

    # Slow copies beyond interval do not pair with a stale first copy.
    d = DoubleCopyDetector()
    check(not d.update(0.00, True, 0.55), "first copy arms")
    check(not d.update(0.60, True, 0.55), "copy past interval does not pair with stale first copy")
    check(d.update(0.90, True, 0.55), "fresh pair (0.60 + 0.90) still triggers")

    # Ctrl released clears pending state.
    d = DoubleCopyDetector()
    check(not d.update(0.00, True, 0.55), "copy arms")
    check(not d.update(0.05, False, 0.55), "notification without Ctrl clears state")
    check(not d.update(0.30, True, 0.55), "next copy after interruption only arms")

    # A burst spanning several tens of ms is still one copy.
    d = DoubleCopyDetector()
    fired = [d.update(t, True, 0.55) for t in (0.000, 0.020, 0.045, 0.090)]
    check(not any(fired), "sliding burst window coalesces slower multi-format writes")


def main() -> int:
    tests = (
        test_theme_tokens,
        test_hotkeys_and_norm,
        test_cache_roundtrip,
        test_double_copy_detector,
        test_glass_window_fallback_and_ttk_parent_bg,
        test_aa_rasterization,
        test_popup_edit_flow,
        test_ai_presets_and_profiles,
    )
    for fn in tests:
        fn()
    print("CORE REGRESSION OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
