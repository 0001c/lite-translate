"""Main application coordinator uniting Win32 background host, caching, translators, TTS, OCR, and UI."""

from __future__ import annotations

import gc
import queue
import sys
import threading
import tkinter as tk
from tkinter import messagebox

from .cache import AudioDiskCache, TranslationCache
from .config import ConfigManager
from .ocr import OCRService
from .startup import is_auto_start_enabled, set_auto_start
from .translators import TranslationService
from .tts import TTSManager
from .ui.popup import FloatingPopup
from .ui.quick_input import QuickInputBar
from .ui.settings import SettingsDialog
from .ui.snip_overlay import ScreenshotSnipOverlay
from .win32_host import (
    Win32BackgroundHost,
    acquire_single_instance_mutex,
    capture_selected_text,
    enable_dpi_awareness,
    get_clipboard_text,
    trim_working_set,
)


class LiteTranslateApp:
    """Ultra-lightweight background translation app."""

    def __init__(self) -> None:
        enable_dpi_awareness()
        self._mutex = acquire_single_instance_mutex()
        if not self._mutex:
            sys.exit(0)

        self.config = ConfigManager()
        self.cache = TranslationCache(
            memory_lru_size=int(self.config.get("cache", "memory_lru_size", default=256)),
            max_entries=int(self.config.get("cache", "max_entries", default=10000)),
            ttl_days=int(self.config.get("cache", "ttl_days", default=30)),
        )
        self.audio_cache = AudioDiskCache(
            max_mb=int(self.config.get("tts", "cache_max_mb", default=50))
        )
        self.translator = TranslationService(self.config, self.cache)
        self.tts = TTSManager(self.config, self.audio_cache)
        self.ocr = OCRService(self.config, self.translator.ai, cache=self.cache)

        self._events: queue.Queue[tuple[str, dict]] = queue.Queue()
        self._cancel_event = threading.Event()
        self._req_seq = 0
        self._running = True

        # Hidden lightweight Tk root
        self.root = tk.Tk()
        self.root.withdraw()

        self.host = Win32BackgroundHost(self.config, on_action=self._enqueue_action)
        self.popup = FloatingPopup(
            root=self.root,
            config=self.config,
            on_retranslate=self._handle_retranslate,
            on_speak=self._handle_speak,
            on_stop_speak=self._handle_stop_speak,
            on_open_settings=self._open_settings,
            on_suppress_clipboard=self.host.suppress_clipboard_listener,
        )
        self.quick_input = QuickInputBar(
            root=self.root,
            config=self.config,
            on_submit=self._translate_text_at,
            on_trigger_ocr=self._start_ocr_snip,
            on_open_settings=self._open_settings,
        )
        self.snip_overlay = ScreenshotSnipOverlay(
            root=self.root,
            on_captured=self._handle_ocr_image,
        )
        self.settings_dialog = SettingsDialog(
            root=self.root,
            config=self.config,
            cache=self.cache,
            audio_cache=self.audio_cache,
            tts=self.tts,
            ai_translator=self.translator.ai,
            on_saved=self._on_settings_saved,
        )

    def run(self) -> None:
        errors = self.host.start()
        if errors:
            self.root.after(
                300,
                lambda: messagebox.showwarning(
                    "LiteTranslate 快捷键提示",
                    "\n".join(errors) + "\n\n可在托盘右键 → 设置中修改快捷键。",
                ),
            )
        # Trim initial startup memory footprint
        self.root.after(500, self._trim_memory)
        self._drain_events()
        try:
            self.root.mainloop()
        finally:
            self._shutdown()

    def _trim_memory(self) -> None:
        gc.collect()
        trim_working_set()

    def _enqueue_action(self, action: str, payload: dict) -> None:
        self._events.put((action, payload))

    def _drain_events(self) -> None:
        if not self._running:
            return
        processed = False
        while True:
            try:
                action, payload = self._events.get_nowait()
                processed = True
                self._dispatch(action, payload)
            except queue.Empty:
                break
        # Adaptive polling: ultra-responsive when popup active or streaming, 0% CPU when idle
        interval_ms = 20 if (processed or self.popup.is_visible) else 120
        self.root.after(interval_ms, self._drain_events)

    def _dispatch(self, action: str, payload: dict) -> None:
        if action == "hotkey_translate":
            x, y = payload.get("x", 400), payload.get("y", 300)
            threading.Thread(
                target=self._capture_and_translate_worker,
                args=(x, y),
                daemon=True,
            ).start()

        elif action == "double_copy":
            x, y = payload.get("x", 400), payload.get("y", 300)
            text = (get_clipboard_text() or "").strip()
            if text:
                self._translate_text_at(text[:8000], x, y)

        elif action == "translate_clipboard":
            x, y = payload.get("x", 400), payload.get("y", 300)
            text = (get_clipboard_text() or "").strip()
            if text:
                self._translate_text_at(text[:8000], x, y)
            else:
                self.quick_input.show(prefill_clipboard=False)

        elif action in ("hotkey_input", "tray_quick_input"):
            self.popup.hide()
            self.quick_input.show(prefill_clipboard=False)

        elif action == "hotkey_ocr":
            self.popup.hide()
            self.quick_input.hide()
            self._start_ocr_snip()

        elif action == "set_engine":
            eng = payload.get("engine", "bing")
            self.config.set("engine", eng)
            self.config.save()

        elif action == "toggle_double_copy":
            cur = bool(self.config.get("hotkeys", "double_copy_enabled", default=True))
            self.config.set("hotkeys", "double_copy_enabled", not cur)
            self.config.save()

        elif action == "toggle_auto_start":
            try:
                set_auto_start(not is_auto_start_enabled())
            except Exception as ex:
                messagebox.showerror(
                    "LiteTranslate 开机自启设置失败",
                    f"无法更新开机自启动设置：\n{ex}",
                )

        elif action == "open_settings":
            self._open_settings()

        elif action == "captured_text":
            text = payload.get("text", "")
            x, y = payload.get("x", 400), payload.get("y", 300)
            if text:
                self._translate_text_at(text, x, y)
            else:
                # No text selected -> open quick input / clipboard bar!
                self.quick_input.show(prefill_clipboard=False)

        elif action == "stream_delta":
            if payload.get("seq") == self._req_seq:
                self.popup.append_stream_delta(payload.get("chunk", ""))

        elif action == "translate_done":
            if payload.get("seq") == self._req_seq:
                res = payload["result"]
                self.popup.show_result(res)
                if res.word_entry is not None and res.word_entry.speak_text:
                    self.tts.prefetch(res.word_entry.speak_text, lang=res.target_lang)

        elif action == "translate_error":
            if payload.get("seq") == self._req_seq:
                self.popup.show_error(payload.get("error", "翻译失败"))

        elif action == "ocr_done":
            text = payload.get("text", "")
            x, y = payload.get("x", 400), payload.get("y", 300)
            self._translate_text_at(
                text, x, y, keep_position=self.popup.is_visible
            )

        elif action == "ocr_error":
            self.popup.show_error(payload.get("error", "OCR 识别失败"))

        elif action == "tts_state":
            self.popup.set_speaking_state(
                payload.get("tag"),
                status=str(payload.get("status", "playing")),
            )

        elif action == "tts_error":
            self.popup.set_speaking_state(None)
            self.popup.show_tts_error(str(payload.get("error", "")))

        elif action == "exit":
            self._running = False
            self.root.quit()

    def _capture_and_translate_worker(self, x: int, y: int) -> None:
        restore = bool(self.config.get("hotkeys", "restore_clipboard", default=True))
        text, got = capture_selected_text(
            restore_clipboard=restore,
            suppress_fn=self.host.suppress_clipboard_listener,
        )
        self._events.put(
            ("captured_text", {"text": text if got else "", "x": x, "y": y})
        )

    def _translate_text_at(
        self,
        text: str,
        x: int,
        y: int,
        engine: str | None = None,
        target_lang: str | None = None,
        force_refresh: bool = False,
        keep_position: bool = False,
    ) -> None:
        self.tts.stop()
        self._cancel_event.set()
        self._cancel_event = threading.Event()
        self._req_seq += 1
        seq = self._req_seq
        cancel_ev = self._cancel_event

        self.popup.show_loading(
            source_text=text,
            x=x,
            y=y,
            engine=engine,
            target_lang=target_lang,
            keep_position=keep_position,
        )

        def _worker() -> None:
            try:
                res = self.translator.translate(
                    text=text,
                    engine=engine,
                    target_lang=target_lang,
                    force_refresh=force_refresh,
                    on_delta=lambda ch: self._events.put(
                        ("stream_delta", {"seq": seq, "chunk": ch})
                    ),
                    cancel_event=cancel_ev,
                )
                if not cancel_ev.is_set():
                    self._events.put(("translate_done", {"seq": seq, "result": res}))
            except Exception as ex:
                if not cancel_ev.is_set():
                    self._events.put(("translate_error", {"seq": seq, "error": str(ex)}))

        threading.Thread(target=_worker, daemon=True, name="LiteTranslate-Net").start()

    def _handle_retranslate(
        self, text: str, engine: str, target_lang: str, force_refresh: bool
    ) -> None:
        x = self.popup.win.winfo_x() if (self.popup.win and self.popup.win.winfo_exists()) else 400
        y = self.popup.win.winfo_y() if (self.popup.win and self.popup.win.winfo_exists()) else 300
        # Keep popup at current position instead of jumping
        self._translate_text_at(
            text=text,
            x=x,
            y=y,
            engine=engine,
            target_lang=target_lang,
            force_refresh=force_refresh,
            keep_position=True,
        )

    def _start_ocr_snip(self) -> None:
        self.snip_overlay.start()

    def _handle_ocr_image(self, png_bytes: bytes, x: int, y: int) -> None:
        self.popup.show_ocr_loading(x, y)

        def _worker() -> None:
            try:
                text, _src = self.ocr.recognize_png_bytes(png_bytes)
                self._events.put(("ocr_done", {"text": text, "x": x, "y": y}))
            except Exception as ex:
                self._events.put(("ocr_error", {"error": str(ex)}))

        threading.Thread(target=_worker, daemon=True, name="LiteTranslate-OCR").start()

    def _handle_speak(self, text: str, lang: str, tag: str) -> None:
        self.tts.speak(
            text=text,
            lang=lang,
            tag=tag,
            on_start=lambda: self._events.put(
                ("tts_state", {"tag": tag, "status": "loading"})
            ),
            on_playing=lambda: self._events.put(
                ("tts_state", {"tag": tag, "status": "playing"})
            ),
            on_end=lambda: self._events.put(
                ("tts_state", {"tag": None, "status": "idle"})
            ),
            on_error=lambda err: self._events.put(("tts_error", {"error": err})),
        )

    def _handle_stop_speak(self) -> None:
        self.tts.stop()
        self.popup.set_speaking_state(None)

    def _open_settings(self) -> None:
        self.settings_dialog.show()

    def _on_settings_saved(self) -> None:
        self.host.reload_hotkeys()

    def _shutdown(self) -> None:
        self._running = False
        self._cancel_event.set()
        self.tts.stop()
        self.host.stop()
        self.cache.close()


def main() -> None:
    app = LiteTranslateApp()
    app.run()


if __name__ == "__main__":
    main()
