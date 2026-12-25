"""UI smoke render + state-transition harness for the Liquid Glass Tkinter surfaces.

Run with the project venv (Python 3.12, has tkinter + Pillow):
    .venv/Scripts/python.exe tests/ui_smoke.py [output_dir]

The script uses an isolated temporary config and data directory, never touches the
user's real config.json / cache.db, and takes real screenshots of every window.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else (Path(tempfile.gettempdir()) / "lt_ui_shots")
OUT.mkdir(parents=True, exist_ok=True)
TMP = Path(tempfile.gettempdir()) / "lt_ui_smoke_work"
TMP.mkdir(parents=True, exist_ok=True)
os.environ["LITETRANSLATE_DATA_DIR"] = str(TMP / "data")

import tkinter as tk  # noqa: E402

from PIL import ImageGrab  # noqa: E402

from lite_translate.cache import AudioDiskCache, TranslationCache  # noqa: E402
from lite_translate.config import ConfigManager  # noqa: E402
from lite_translate.translators import OpenAICompatTranslator, TranslationResult  # noqa: E402
from lite_translate.tts import TTSManager  # noqa: E402
from lite_translate.ui.popup import FloatingPopup  # noqa: E402
from lite_translate.ui.quick_input import QuickInputBar  # noqa: E402
from lite_translate.ui.settings import SettingsDialog  # noqa: E402
from lite_translate.ui.snip_overlay import ScreenshotSnipOverlay  # noqa: E402
from lite_translate.win32_host import enable_dpi_awareness  # noqa: E402
from lite_translate.word_entry import parse_word_translation  # noqa: E402


def log(msg: str) -> None:
    print(f"[ui-smoke] {msg}", flush=True)


def make_config(theme: str) -> ConfigManager:
    path = TMP / f"config_{theme}.json"
    if path.exists():
        path.unlink()
    cfg = ConfigManager(path)
    cfg.set("ui", "theme", theme)
    cfg.set("ui", "opacity", 0.96)
    cfg.set("ui", "popup_width", 480)
    cfg.set("ui", "popup_max_height", 560)
    cfg.set("engine", "ai")
    cfg.set("target_lang", "zh-Hans")
    cfg.set("ai", "model", "deepseek-chat")
    cfg.set("ai", "api_key", "sk-test-not-a-real-key")
    cfg.save()
    return cfg


def grab(win: tk.Misc, name: str, pad_top: int = 0, settle: float = 0.35) -> None:
    win.update_idletasks()
    try:
        win.update()
    except Exception:
        pass
    time.sleep(settle)
    win.update()
    x = win.winfo_rootx()
    y = win.winfo_rooty()
    w = win.winfo_width()
    h = win.winfo_height()
    img = ImageGrab.grab(bbox=(x - 10, y - 10 - pad_top, x + w + 10, y + h + 10))
    path = OUT / name
    img.save(path)
    log(f"saved {path}  size={img.size}  window={w}x{h}")


SAMPLE_SRC = "Good design is as little design as possible. Less, but better."
SAMPLE_TGT = "好的设计是尽可能少的设计。少，却更好。"
SAMPLE_WORD_RAW = (
    "词义：\n"
    "- [adj.] local; partial\n"
    "- [n.] part\n"
    "例句：\n"
    "1. The doctor used a local anesthetic during the procedure.\n"
    "译文：医生在手术过程中使用了局部麻醉剂。\n"
    "2. The damage is limited to a small part of the building.\n"
    "译文：损坏仅限于建筑物的一个小局部。\n"
    "3. We need to address both the overall plan and its local details.\n"
    "译文：我们需要同时处理总体规划和局部细节。"
)


def fake_word_result() -> TranslationResult:
    we = parse_word_translation(
        SAMPLE_WORD_RAW, source_text="局部", detected_lang="zh-Hans", target_lang="en"
    )
    return TranslationResult(
        source_text="局部",
        translated_text=SAMPLE_WORD_RAW,
        source_lang="auto",
        target_lang="en",
        detected_lang="zh-Hans",
        engine="ai",
        model="deepseek-flash",
        from_cache=False,
        elapsed_ms=420,
        hit_count=0,
        prompt_tokens=96,
        completion_tokens=128,
        total_tokens=224,
        cost=0.0006,
        currency="CNY",
        usage_estimated=False,
        word_entry=we,
    )


def fake_result(theme_cfg: ConfigManager, *, error: bool = False) -> TranslationResult:
    return TranslationResult(
        source_text=SAMPLE_SRC,
        translated_text=SAMPLE_TGT,
        source_lang="en",
        target_lang="zh-Hans",
        detected_lang="en",
        engine="ai",
        model="deepseek-chat",
        from_cache=True,
        elapsed_ms=12,
        hit_count=2,
        prompt_tokens=18,
        completion_tokens=24,
        total_tokens=42,
        cost=0.0001,
        currency="CNY",
        usage_estimated=False,
    )


def pump(root: tk.Misc, seconds: float = 0.2) -> None:
    end = time.time() + seconds
    while time.time() < end:
        root.update()
        time.sleep(0.02)


def scenario_popup(root: tk.Tk, theme: str) -> None:
    cfg = make_config(theme)
    popup = FloatingPopup(
        root,
        cfg,
        on_retranslate=lambda *a: None,
        on_speak=lambda *a: None,
        on_stop_speak=lambda: None,
        on_open_settings=lambda: None,
        on_suppress_clipboard=lambda _d: None,
    )
    popup.show_loading(SAMPLE_SRC, 260, 180, engine="ai", target_lang="zh-Hans")
    assert popup.is_visible, "popup should be visible after show_loading"
    grab(popup.win, f"popup_{theme}_loading.png")

    popup.show_result(fake_result(cfg))

    # interaction feedback: hover animates fill, press/release invokes command
    pin = popup._btn_pin
    assert pin is not None
    pinned_before = popup.pinned
    pin.event_generate("<Enter>", x=8, y=8)
    pump(root, 0.22)
    assert pin._cur_fill.lower() != pin._base_fill.lower(), "hover should animate fill"
    pin.event_generate("<ButtonPress-1>", x=8, y=8)
    pump(root, 0.05)
    pin.event_generate("<ButtonRelease-1>", x=8, y=8)
    pump(root, 0.12)
    assert popup.pinned != pinned_before, "pin click should toggle state"
    pin.event_generate("<Leave>", x=8, y=8)
    pump(root, 0.22)
    popup._toggle_pin()  # restore unpinned
    pump(root, 0.1)
    grab(popup.win, f"popup_{theme}_result.png")

    # interaction states: stream delta, speaking state, pin toggle, error
    popup.show_loading(SAMPLE_SRC, 260, 180, engine="ai", target_lang="zh-Hans")
    popup.append_stream_delta("好的设计")
    popup.append_stream_delta("是尽可能少的设计。")
    grab(popup.win, f"popup_{theme}_streaming.png")
    popup.set_speaking_state("target")
    assert popup._btn_speak_tgt is not None
    popup.set_speaking_state(None)
    popup._toggle_pin()
    assert popup.pinned is True
    popup._toggle_pin()
    assert popup.pinned is False
    popup.show_error("请求超时：请检查网络代理或 AI 配置")
    grab(popup.win, f"popup_{theme}_error.png")

    # Word dictionary mode with separate examples card & per-sentence TTS buttons
    popup.show_loading("局部", 260, 140, engine="ai", target_lang="auto")
    popup.show_result(fake_word_result())
    pump(root, 0.15)
    grab(popup.win, f"popup_{theme}_word.png")

    popup.win.destroy()
    log(f"popup[{theme}] states OK")


def scenario_quick_input(root: tk.Tk) -> None:
    cfg = make_config("dark")
    bar = QuickInputBar(root, cfg, on_submit=lambda *a: None, on_trigger_ocr=lambda: None, on_open_settings=lambda: None)
    bar.show(prefill_clipboard=False)
    bar._text.insert("1.0", "Paste or type text to translate…")
    bar._update_count()
    grab(bar.win, "quick_input_dark.png")
    assert bar._count_lbl is not None
    bar.hide()
    log("quick_input OK")


def make_settings(root: tk.Tk, theme: str) -> SettingsDialog:
    cfg = make_config(theme)
    cache = TranslationCache(db_path=TMP / f"cache_{theme}.db")
    audio = AudioDiskCache(cache_dir=TMP / f"tts_{theme}")
    tts = TTSManager(cfg, audio)
    ai = OpenAICompatTranslator()
    return SettingsDialog(root, cfg, cache, audio, tts, ai, on_saved=lambda: None)


def scenario_settings(root: tk.Tk, theme: str) -> None:
    dlg = make_settings(root, theme)
    dlg.show()
    dlg.win.attributes("-topmost", True)
    dlg.win.lift()
    grab(dlg.win, f"settings_{theme}_general.png", pad_top=28)
    # Capture every page for both themes so style regressions (e.g. dark
    # corner wedges around KPI cards, black tree borders) show up in review.
    for page_name, idx in (("ai", 1), ("tts", 2), ("cost", 3), ("cache", 4)):
        dlg._select_tab(idx)
        grab(dlg.win, f"settings_{theme}_{page_name}.png", pad_top=28)
    dlg._close()
    log(f"settings[{theme}] OK")


def scenario_snip(root: tk.Tk) -> None:
    captured: dict = {}
    overlay = ScreenshotSnipOverlay(
        root,
        on_captured=lambda png, x, y: captured.update(png=len(png), x=x, y=y),
        on_cancel=lambda: captured.update(cancelled=True),
    )
    overlay.start()
    win = overlay._win
    assert win is not None
    win.update()
    time.sleep(0.25)
    grab(win, "snip_overlay_hint.png", settle=0.2)
    canvas = win.winfo_children()[0]
    canvas.event_generate("<ButtonPress-1>", x=420, y=330)
    win.update()
    canvas.event_generate("<B1-Motion>", x=1010, y=520)
    win.update()
    time.sleep(0.2)
    grab(win, "snip_overlay_selecting.png", settle=0.2)
    box = canvas.bbox("all")
    log(f"snip canvas bbox={box}")
    # cancel instead of capture so no OCR pipeline is triggered
    win.event_generate("<Escape>")
    win.update()
    time.sleep(0.2)
    assert captured.get("cancelled") is True, "ESC should cancel snip overlay"
    log("snip_overlay OK")


def main() -> int:
    log(f"output dir: {OUT}")
    enable_dpi_awareness()
    root = tk.Tk()
    root.withdraw()
    ok = True
    for name, fn, args in (
        ("popup_dark", scenario_popup, (root, "dark")),
        ("popup_light", scenario_popup, (root, "light")),
        ("quick_input", scenario_quick_input, (root,)),
        ("settings_dark", scenario_settings, (root, "dark")),
        ("settings_light", scenario_settings, (root, "light")),
        ("snip_overlay", scenario_snip, (root,)),
    ):
        try:
            fn(*args)
        except Exception:
            ok = False
            log(f"FAILED {name}:")
            traceback.print_exc()
    try:
        root.destroy()
    except Exception:
        pass
    log("ALL OK" if ok else "SOME SCENARIOS FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
