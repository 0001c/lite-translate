"""Lightweight TTS manager: Windows WinRT OneCore offline + Youdao/Google/MiMo-V2.5-TTS online
with disk cache, chunk pipelining, HTTP keep-alive, in-flight deduplication, word prefetch, and native Win32 MCI playback.
"""

from __future__ import annotations

import base64
import ctypes
import hashlib
import http.client
import json
import queue
import re
import ssl
import subprocess
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

from .cache import AudioDiskCache
from .config import ConfigManager
from .lang import detect_language
from .translators import USER_AGENT, build_opener

CREATE_NO_WINDOW = 0x08000000

ONLINE_TTS_PROVIDERS: list[tuple[str, str]] = [
    ("youdao", "有道语音 (国内直连)"),
    ("google", "Google 语音 (全语种)"),
    ("mimo", "小米 MiMo-V2.5-TTS (免费 AI 自然语音)"),
]

MIMO_TTS_MODELS: list[str] = [
    "mimo-v2.5-tts",
    "mimo-v2.5-tts-voicedesign",
]

MIMO_TTS_VOICES: list[tuple[str, str]] = [
    ("auto", "自动匹配 (中文:冰糖 / 英文:Mia)"),
    ("mimo_default", "mimo_default (平台默认)"),
    ("冰糖", "冰糖 (中文·清澈甜美女声)"),
    ("茉莉", "茉莉 (中文·温柔知性女声)"),
    ("苏打", "苏打 (中文·阳光活力男声)"),
    ("白桦", "白桦 (中文·沉稳磁性男声)"),
    ("Mia", "Mia (英文·清亮活力女声)"),
    ("Chloe", "Chloe (英文·温暖知性女声)"),
    ("Milo", "Milo (英文·活力友善男声)"),
    ("Dean", "Dean (英文·低沉权威男声)"),
]

_winmm = ctypes.windll.winmm
_mciSendStringW = _winmm.mciSendStringW
_mciSendStringW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_void_p]
_mciSendStringW.restype = ctypes.c_uint


def _mci(cmd: str) -> tuple[int, str]:
    buf = ctypes.create_unicode_buffer(256)
    rc = _mciSendStringW(cmd, buf, 255, None)
    return rc, buf.value


_SPLIT_RE = re.compile(r"(?<=[。！？.!?;；\n])\s*")
_CLAUSE_RE = re.compile(r"(?<=[,，、:：])\s*")


def split_tts_chunks(
    text: str,
    max_len: int = 160,
    first_chunk_max_len: int | None = None,
) -> list[str]:
    """Split text along sentence boundaries for online TTS endpoints.

    When *first_chunk_max_len* is smaller than *max_len*, the first chunk is kept
    shorter to minimize time-to-first-audio (TTFA) during pipelined playback.
    """
    cleaned = " ".join(text.strip().split())
    if not cleaned:
        return []
    first_limit = max(24, int(first_chunk_max_len)) if first_chunk_max_len else max_len
    if len(cleaned) <= first_limit:
        return [cleaned]

    chunks: list[str] = []
    cur = ""

    def _cur_limit() -> int:
        return first_limit if not chunks else max_len

    def _emit_long(part: str) -> None:
        nonlocal cur
        # Try splitting long sentence on clause punctuation before hard-wrapping
        sub_parts = [p.strip() for p in _CLAUSE_RE.split(part) if p.strip()]
        if len(sub_parts) > 1:
            for sp in sub_parts:
                lim = _cur_limit()
                if len(cur) + len(sp) + (1 if cur else 0) <= lim:
                    cur = f"{cur} {sp}".strip() if cur else sp
                else:
                    if cur:
                        chunks.append(cur)
                        cur = ""
                    lim = _cur_limit()
                    if len(sp) <= lim:
                        cur = sp
                    else:
                        for i in range(0, len(sp), lim):
                            seg = sp[i : i + lim].strip()
                            if seg:
                                chunks.append(seg)
            return
        lim = _cur_limit()
        for i in range(0, len(part), lim):
            seg = part[i : i + lim].strip()
            if seg:
                chunks.append(seg)

    for part in _SPLIT_RE.split(cleaned):
        part = part.strip()
        if not part:
            continue
        lim = _cur_limit()
        if len(cur) + len(part) + (1 if cur else 0) <= lim:
            cur = f"{cur} {part}".strip() if cur else part
        else:
            if cur:
                chunks.append(cur)
                cur = ""
            lim = _cur_limit()
            if len(part) <= lim:
                cur = part
            else:
                _emit_long(part)
    if cur:
        chunks.append(cur)
    return chunks


_WINRT_TTS_PS = r"""
param(
    [string]$TextFile,
    [string]$OutWav,
    [string]$LangPrefix,
    [double]$Rate = 1.0
)
$ErrorActionPreference = 'Stop'
$text = [System.IO.File]::ReadAllText($TextFile, [System.Text.Encoding]::UTF8)

Add-Type -AssemblyName System.Runtime.WindowsRuntime
[Windows.Media.SpeechSynthesis.SpeechSynthesizer, Windows.Media.SpeechSynthesis, ContentType = WindowsRuntime] | Out-Null
[Windows.Storage.Streams.DataReader, Windows.Storage.Streams, ContentType = WindowsRuntime] | Out-Null

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]

function Await-WinRT($WinRtTask, $ResultType) {
    $netTask = $asTaskGeneric.MakeGenericMethod($ResultType).Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    return $netTask.Result
}

$synth = New-Object Windows.Media.SpeechSynthesis.SpeechSynthesizer
try {
    $synth.Options.SpeakingRate = [Math]::Max(0.5, [Math]::Min(2.0, $Rate))
} catch {}

if ($LangPrefix) {
    $voices = [Windows.Media.SpeechSynthesis.SpeechSynthesizer]::AllVoices
    $match = $voices | Where-Object { $_.Language -like "$LangPrefix*" } | Select-Object -First 1
    if ($match) { $synth.Voice = $match }
}

$stream = Await-WinRT ($synth.SynthesizeTextToStreamAsync($text)) ([Windows.Media.SpeechSynthesis.SpeechSynthesisStream])
$size = [uint32]$stream.Size
$reader = New-Object Windows.Storage.Streams.DataReader($stream.GetInputStreamAt(0))
$loadTask = $reader.LoadAsync($size)
$asTaskUint = $asTaskGeneric.MakeGenericMethod([uint32]).Invoke($null, @($loadTask))
$asTaskUint.Wait(-1) | Out-Null
$bytes = New-Object byte[] $size
$reader.ReadBytes($bytes)
[System.IO.File]::WriteAllBytes($OutWav, $bytes)
$reader.Dispose()
$stream.Dispose()
$synth.Dispose()
"""


class _KeepAliveHTTPSPool:
    """Tiny thread-safe HTTP/HTTPS keep-alive pool using stdlib http.client.

    Avoids paying TCP + TLS handshake latency on back-to-back TTS clicks.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._conns: dict[tuple[str, str, int], http.client.HTTPConnection] = {}
        self._ssl_ctx = ssl.create_default_context()

    def post_json(
        self, url: str, body: bytes, headers: dict[str, str], timeout: int
    ) -> tuple[int, str, bytes]:
        parsed = urllib.parse.urlsplit(url)
        scheme = (parsed.scheme or "https").lower()
        host = parsed.hostname or ""
        port = parsed.port or (443 if scheme == "https" else 80)
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"
        key = (scheme, host, port)

        req_headers = dict(headers)
        req_headers.setdefault("Connection", "keep-alive")

        last_err: Exception | None = None
        for attempt in range(2):
            conn: http.client.HTTPConnection | None = None
            with self._lock:
                conn = self._conns.pop(key, None)
            if conn is None:
                if scheme == "https":
                    conn = http.client.HTTPSConnection(
                        host, port, timeout=timeout, context=self._ssl_ctx
                    )
                else:
                    conn = http.client.HTTPConnection(host, port, timeout=timeout)
            else:
                conn.timeout = timeout
            try:
                conn.request("POST", path, body=body, headers=req_headers)
                resp = conn.getresponse()
                status = resp.status
                reason = resp.reason
                data = resp.read()
                conn_hdr = (resp.getheader("Connection") or "").lower()
                if "close" not in conn_hdr and status < 500:
                    with self._lock:
                        old = self._conns.get(key)
                        self._conns[key] = conn
                    if old is not None and old is not conn:
                        try:
                            old.close()
                        except Exception:
                            pass
                else:
                    try:
                        conn.close()
                    except Exception:
                        pass
                return status, reason, data
            except (
                http.client.RemoteDisconnected,
                http.client.BadStatusLine,
                http.client.CannotSendRequest,
                ConnectionResetError,
                BrokenPipeError,
                OSError,
            ) as e:
                last_err = e
                try:
                    conn.close()
                except Exception:
                    pass
                if attempt == 0:
                    continue
                raise
        raise last_err or RuntimeError("HTTP keep-alive request failed")


class _InFlightEntry:
    def __init__(self) -> None:
        self.done = threading.Event()
        self.path: Path | None = None
        self.error: Exception | None = None


class TTSManager:
    """Asynchronous TTS controller with instant stop/interrupt, pipelining, prefetch, and local audio cache."""

    def __init__(self, config: ConfigManager, audio_cache: AudioDiskCache) -> None:
        self.config = config
        self.audio_cache = audio_cache
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._worker: threading.Thread | None = None
        self._current_tag: str | None = None
        self._play_seq = 0

        self._inflight_lock = threading.Lock()
        self._inflight: dict[str, _InFlightEntry] = {}
        self._prefetch_stop = threading.Event()
        self._http_pool = _KeepAliveHTTPSPool()

    @property
    def is_playing(self) -> bool:
        with self._lock:
            return self._worker is not None and self._worker.is_alive()

    @property
    def current_tag(self) -> str | None:
        with self._lock:
            return self._current_tag if self.is_playing else None

    def stop(self) -> None:
        with self._lock:
            self._play_seq += 1
            self._stop_event.set()
            self._current_tag = None

    def prefetch(self, text: str, lang: str = "auto") -> None:
        """Warm the disk cache for a short word/phrase in the background so clicking 朗读 is instant."""
        cleaned = (text or "").strip()
        if not cleaned or len(cleaned) > 80:
            return
        if not bool(self.config.get("tts", "cache_enabled", default=True)):
            return
        if not bool(self.config.get("tts", "prefetch_word", default=True)):
            return

        # Cancel any previous pending prefetch
        with self._lock:
            self._prefetch_stop.set()
            stop_evt = threading.Event()
            self._prefetch_stop = stop_evt

        def _worker() -> None:
            try:
                if stop_evt.is_set():
                    return
                resolved_lang = detect_language(cleaned) if (not lang or lang == "auto") else lang
                mode = self.config.get("tts", "mode", default="offline")
                rate = float(self.config.get("tts", "rate", default=1.0))
                if mode == "online":
                    self._synthesize_online_chunk(cleaned, resolved_lang, use_cache=True, stop_evt=stop_evt)
                else:
                    self._synthesize_offline(cleaned, resolved_lang, rate, use_cache=True, stop_evt=stop_evt)
            except Exception:
                # Prefetch is purely best-effort; never surface errors
                pass

        threading.Thread(
            target=_worker, daemon=True, name="LiteTranslate-TTS-Prefetch"
        ).start()

    def speak(
        self,
        text: str,
        lang: str = "auto",
        tag: str = "",
        on_start: Callable[[], None] | None = None,
        on_playing: Callable[[], None] | None = None,
        on_end: Callable[[], None] | None = None,
        on_error: Callable[[str], None] | None = None,
        fallback_to_offline: bool = True,
    ) -> None:
        """Speak text asynchronously. Calling again with same active tag toggles stop."""
        cleaned = (text or "").strip()
        if not cleaned:
            return

        with self._lock:
            if tag and self._current_tag == tag and self._worker and self._worker.is_alive():
                self._play_seq += 1
                self._stop_event.set()
                self._current_tag = None
                if on_end:
                    # Ensure UI immediately leaves speaking/loading state on toggle-off
                    threading.Thread(target=on_end, daemon=True).start()
                return
            # Interrupt any ongoing playback immediately without blocking caller UI thread
            self._stop_event.set()
            self._play_seq += 1
            seq = self._play_seq
            stop_evt = threading.Event()
            self._stop_event = stop_evt
            self._current_tag = tag
            t = threading.Thread(
                target=self._run_speak,
                args=(
                    cleaned,
                    lang,
                    stop_evt,
                    seq,
                    on_start,
                    on_playing,
                    on_end,
                    on_error,
                    fallback_to_offline,
                ),
                daemon=True,
                name="LiteTranslate-TTS",
            )
            self._worker = t
            t.start()

    def _is_current(self, seq: int) -> bool:
        with self._lock:
            return seq == self._play_seq

    def _run_speak(
        self,
        text: str,
        lang: str,
        stop_evt: threading.Event,
        seq: int,
        on_start: Callable[[], None] | None,
        on_playing: Callable[[], None] | None,
        on_end: Callable[[], None] | None,
        on_error: Callable[[str], None] | None,
        fallback_to_offline: bool = True,
    ) -> None:
        temp_files: list[Path] = []
        try:
            if on_start and self._is_current(seq):
                on_start()

            resolved_lang = detect_language(text) if (not lang or lang == "auto") else lang
            mode = self.config.get("tts", "mode", default="offline")
            rate = float(self.config.get("tts", "rate", default=1.0))
            volume = float(self.config.get("tts", "volume", default=1.0))
            use_cache = bool(self.config.get("tts", "cache_enabled", default=True))
            self.audio_cache.set_max_mb(int(self.config.get("tts", "cache_max_mb", default=50)))
            vol_mci = max(50, min(1000, int(volume * 1000)))

            if mode == "online":
                self._run_pipelined_online(
                    text=text,
                    lang=resolved_lang,
                    rate=rate,
                    vol_mci=vol_mci,
                    use_cache=use_cache,
                    stop_evt=stop_evt,
                    seq=seq,
                    on_playing=on_playing,
                    fallback_to_offline=fallback_to_offline,
                    temp_files=temp_files,
                )
            else:
                path, is_temp = self._synthesize_offline(
                    text, resolved_lang, rate, use_cache=use_cache, stop_evt=stop_evt
                )
                if is_temp:
                    temp_files.append(path)
                if not stop_evt.is_set():
                    if on_playing and self._is_current(seq):
                        on_playing()
                    self._play_file_mci(path, f"lt_tts_{seq}_0", vol_mci, stop_evt)

            if use_cache:
                self.audio_cache.prune()
            else:
                for p in temp_files:
                    try:
                        p.unlink(missing_ok=True)
                    except OSError:
                        pass
        except Exception as e:
            if on_error and not stop_evt.is_set() and self._is_current(seq):
                on_error(str(e))
        finally:
            is_cur = False
            with self._lock:
                if seq == self._play_seq:
                    self._current_tag = None
                    is_cur = True
            if is_cur and on_end:
                on_end()

    def _run_pipelined_online(
        self,
        *,
        text: str,
        lang: str,
        rate: float,
        vol_mci: int,
        use_cache: bool,
        stop_evt: threading.Event,
        seq: int,
        on_playing: Callable[[], None] | None,
        fallback_to_offline: bool,
        temp_files: list[Path],
    ) -> None:
        provider = self.config.get("tts", "online_provider", default="youdao")
        if provider == "mimo":
            # Shorter first chunk minimizes TTFA; subsequent chunks synthesize while chunk 0 plays
            chunks = split_tts_chunks(text, max_len=240, first_chunk_max_len=120)
        else:
            chunks = split_tts_chunks(text, max_len=160, first_chunk_max_len=110)

        if not chunks:
            return

        # Fast path: single chunk (all words and single example sentences!) — no extra thread needed
        if len(chunks) == 1:
            try:
                path, is_temp = self._synthesize_online_chunk(
                    chunks[0], lang, use_cache=use_cache, stop_evt=stop_evt
                )
            except Exception:
                if not fallback_to_offline or stop_evt.is_set():
                    raise
                path, is_temp = self._synthesize_offline(
                    text, lang, rate, use_cache=use_cache, stop_evt=stop_evt
                )
            if is_temp:
                temp_files.append(path)
            if not stop_evt.is_set():
                if on_playing and self._is_current(seq):
                    on_playing()
                self._play_file_mci(path, f"lt_tts_{seq}_0", vol_mci, stop_evt)
            return

        # Multi-chunk pipelined path: synthesize chunk i+1 while chunk i is playing
        q: queue.Queue[tuple[str, object]] = queue.Queue(maxsize=2)

        def _producer() -> None:
            try:
                for idx, chunk in enumerate(chunks):
                    if stop_evt.is_set():
                        break
                    try:
                        path, is_temp = self._synthesize_online_chunk(
                            chunk, lang, use_cache=use_cache, stop_evt=stop_evt
                        )
                    except Exception as err:
                        if fallback_to_offline and not stop_evt.is_set():
                            path, is_temp = self._synthesize_offline(
                                chunk, lang, rate, use_cache=use_cache, stop_evt=stop_evt
                            )
                        else:
                            q.put(("error", err))
                            return
                    if stop_evt.is_set():
                        break
                    while not stop_evt.is_set():
                        try:
                            q.put(("chunk", (idx, path, is_temp)), timeout=0.1)
                            break
                        except queue.Full:
                            continue
            finally:
                try:
                    q.put(("done", None), timeout=0.2)
                except queue.Full:
                    pass

        prod = threading.Thread(
            target=_producer, daemon=True, name="LiteTranslate-TTS-Fetch"
        )
        prod.start()

        started_playing = False
        while not stop_evt.is_set():
            try:
                kind, payload = q.get(timeout=0.1)
            except queue.Empty:
                continue
            if kind == "done":
                break
            if kind == "error":
                raise payload  # type: ignore[misc]
            idx, path, is_temp = payload  # type: ignore[misc]
            if is_temp:
                temp_files.append(path)
            if stop_evt.is_set():
                break
            if not started_playing:
                started_playing = True
                if on_playing and self._is_current(seq):
                    on_playing()
            self._play_file_mci(path, f"lt_tts_{seq}_{idx}", vol_mci, stop_evt)

    def _run_dedup(
        self,
        dedup_key: str,
        stop_evt: threading.Event,
        synth_fn: Callable[[], Path],
    ) -> Path:
        """Deduplicate concurrent synthesis of the same cache key (e.g. prefetch + user click)."""
        is_owner = False
        with self._inflight_lock:
            entry = self._inflight.get(dedup_key)
            if entry is None:
                entry = _InFlightEntry()
                self._inflight[dedup_key] = entry
                is_owner = True

        if not is_owner:
            while not entry.done.wait(timeout=0.05):
                if stop_evt.is_set():
                    raise RuntimeError("TTS cancelled")
            if entry.error is not None:
                raise entry.error
            if entry.path is not None and entry.path.exists():
                return entry.path
            # Fall through if file was removed
            return synth_fn()

        try:
            path = synth_fn()
            entry.path = path
            return path
        except Exception as e:
            entry.error = e
            raise
        finally:
            entry.done.set()
            with self._inflight_lock:
                if self._inflight.get(dedup_key) is entry:
                    self._inflight.pop(dedup_key, None)

    def _synthesize_offline(
        self,
        text: str,
        lang: str,
        rate: float,
        use_cache: bool,
        stop_evt: threading.Event,
    ) -> tuple[Path, bool]:
        lang_prefix = self._winrt_lang_prefix(lang)
        key = f"winrt|{lang_prefix}|{rate:.2f}|{text}"
        out_path = self.audio_cache.get_path(key, ext=".wav")

        if use_cache and out_path.exists() and out_path.stat().st_size > 100:
            self.audio_cache.touch(out_path)
            return out_path, False

        def _do() -> Path:
            if use_cache and out_path.exists() and out_path.stat().st_size > 100:
                self.audio_cache.touch(out_path)
                return out_path
            txt_path = out_path.with_suffix(".txt")
            tmp_wav = out_path.with_suffix(".tmp.wav")
            try:
                txt_path.write_text(text, encoding="utf-8")
                script_path = self.audio_cache.cache_dir / "_winrt_tts.ps1"
                if not script_path.exists() or script_path.read_text(encoding="utf-8") != _WINRT_TTS_PS:
                    script_path.write_text(_WINRT_TTS_PS, encoding="utf-8")
                cmd = [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(script_path),
                    "-TextFile",
                    str(txt_path),
                    "-OutWav",
                    str(tmp_wav),
                    "-LangPrefix",
                    lang_prefix,
                    "-Rate",
                    f"{rate:.2f}",
                ]
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=25,
                    creationflags=CREATE_NO_WINDOW,
                )
                if proc.returncode != 0 or not tmp_wav.exists() or tmp_wav.stat().st_size < 100:
                    err = (proc.stderr or proc.stdout or "").strip()[:200]
                    raise RuntimeError(f"系统离线朗读合成失败: {err}")
                tmp_wav.replace(out_path)
                return out_path
            finally:
                try:
                    txt_path.unlink(missing_ok=True)
                    tmp_wav.unlink(missing_ok=True)
                except OSError:
                    pass

        path = self._run_dedup(key, stop_evt, _do)
        return path, (not use_cache)

    def _synthesize_online_chunk(
        self, chunk: str, lang: str, use_cache: bool, stop_evt: threading.Event
    ) -> tuple[Path, bool]:
        provider = self.config.get("tts", "online_provider", default="youdao")
        if provider == "mimo":
            return self._synthesize_mimo_chunk(chunk, lang, use_cache, stop_evt)

        key = f"online|{provider}|{lang}|{chunk}"
        out_path = self.audio_cache.get_path(key, ext=".mp3")
        if use_cache and out_path.exists() and out_path.stat().st_size > 200:
            self.audio_cache.touch(out_path)
            return out_path, False

        proxy = self.config.get("proxy", default="")
        timeout = int(self.config.get("timeout_sec", default=15))

        def _do() -> Path:
            if use_cache and out_path.exists() and out_path.stat().st_size > 200:
                self.audio_cache.touch(out_path)
                return out_path
            opener = build_opener(proxy)
            url = self._online_tts_url(provider, chunk, lang)
            req = urllib.request.Request(
                url,
                headers={"User-Agent": USER_AGENT, "Referer": "https://dict.youdao.com/"},
                method="GET",
            )
            with opener.open(req, timeout=timeout) as resp:
                data = resp.read()
            if len(data) < 200:
                raise RuntimeError("在线语音接口返回音频为空")
            tmp_mp3 = out_path.with_suffix(".tmp.mp3")
            tmp_mp3.write_bytes(data)
            tmp_mp3.replace(out_path)
            return out_path

        path = self._run_dedup(key, stop_evt, _do)
        return path, (not use_cache)

    def _synthesize_mimo_chunk(
        self, chunk: str, lang: str, use_cache: bool, stop_evt: threading.Event
    ) -> tuple[Path, bool]:
        """Synthesize a single chunk using Xiaomi MiMo-V2.5-TTS via OpenAI-compatible Chat Completions API."""
        mimo_cfg = self.config.get("tts", "mimo", default={}) or {}
        base_url = (
            mimo_cfg.get("base_url") or "https://api.xiaomimimo.com/v1"
        ).strip().rstrip("/")
        api_key = (mimo_cfg.get("api_key") or "").strip()
        model = (mimo_cfg.get("model") or "mimo-v2.5-tts").strip()
        voice_cfg = (mimo_cfg.get("voice") or "auto").strip()
        style = (mimo_cfg.get("style") or "").strip()
        fmt = (mimo_cfg.get("format") or "mp3").strip().lower()
        if fmt not in ("mp3", "wav"):
            fmt = "mp3"

        if not base_url:
            raise RuntimeError("MiMo TTS Base URL 未配置")
        if not api_key:
            raise RuntimeError("MiMo TTS API Key 未配置，请在「设置 → 朗读与截图 OCR」中填写")

        endpoint = (
            base_url
            if base_url.endswith("/chat/completions")
            else f"{base_url}/chat/completions"
        )
        is_voicedesign = model == "mimo-v2.5-tts-voicedesign"
        if is_voicedesign:
            resolved_voice = ""
            effective_style = style or "自然、清晰、语速适中的标准人声"
        else:
            resolved_voice = (
                ("冰糖" if lang.startswith("zh") else "Mia")
                if (not voice_cfg or voice_cfg == "auto")
                else voice_cfg
            )
            effective_style = style

        style_hash = (
            hashlib.sha256(effective_style.encode("utf-8")).hexdigest()[:12]
            if effective_style
            else ""
        )
        ext = f".{fmt}"
        key = f"mimo|{model}|{resolved_voice}|{fmt}|{style_hash}|{chunk}"
        out_path = self.audio_cache.get_path(key, ext=ext)

        def _check_cached() -> Path | None:
            if not use_cache:
                return None
            if out_path.exists() and out_path.stat().st_size > 200:
                self.audio_cache.touch(out_path)
                return out_path
            if ext != ".wav":
                alt_wav = out_path.with_suffix(".wav")
                if alt_wav.exists() and alt_wav.stat().st_size > 200:
                    self.audio_cache.touch(alt_wav)
                    return alt_wav
            return None

        hit = _check_cached()
        if hit is not None:
            return hit, False

        proxy = (self.config.get("proxy", default="") or "").strip()
        timeout = max(int(self.config.get("timeout_sec", default=15)), 30)

        def _do() -> Path:
            hit2 = _check_cached()
            if hit2 is not None:
                return hit2

            messages: list[dict[str, str]] = []
            if effective_style:
                messages.append({"role": "user", "content": effective_style})
            messages.append({"role": "assistant", "content": chunk})

            audio_obj: dict[str, str] = {"format": fmt}
            if not is_voicedesign and resolved_voice:
                audio_obj["voice"] = resolved_voice

            payload = {
                "model": model,
                "messages": messages,
                "audio": audio_obj,
                "stream": False,
            }
            body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers = {
                "Content-Type": "application/json; charset=UTF-8",
                "Authorization": f"Bearer {api_key}",
                "User-Agent": USER_AGENT,
            }

            if not proxy:
                try:
                    status, reason, raw_bytes = self._http_pool.post_json(
                        endpoint, body_bytes, headers, timeout=timeout
                    )
                except Exception as e:
                    raise RuntimeError(f"MiMo TTS 连接失败: {e}") from e
                raw = raw_bytes.decode("utf-8", errors="ignore")
                if status >= 400:
                    raise RuntimeError(
                        f"MiMo TTS 请求失败 (HTTP {status}): {raw[:240] or reason}"
                    )
            else:
                opener = build_opener(proxy)
                req = urllib.request.Request(
                    endpoint, data=body_bytes, headers=headers, method="POST"
                )
                try:
                    with opener.open(req, timeout=timeout) as resp:
                        raw = resp.read().decode("utf-8", errors="ignore")
                except urllib.error.HTTPError as e:
                    err_body = ""
                    try:
                        err_body = e.read().decode("utf-8", errors="ignore")[:240]
                    except Exception:
                        pass
                    raise RuntimeError(
                        f"MiMo TTS 请求失败 (HTTP {e.code}): {err_body or e.reason}"
                    ) from e
                except Exception as e:
                    raise RuntimeError(f"MiMo TTS 连接失败: {e}") from e

            try:
                data = json.loads(raw)
            except json.JSONDecodeError as e:
                raise RuntimeError(f"MiMo TTS 返回非 JSON 数据: {raw[:160]}") from e

            choices = data.get("choices") or [] if isinstance(data, dict) else []
            if not choices:
                err_msg = (
                    (data.get("error") or {}).get("message")
                    if isinstance(data, dict) and isinstance(data.get("error"), dict)
                    else ""
                )
                raise RuntimeError(f"MiMo TTS 返回异常: {err_msg or str(data)[:180]}")

            msg = choices[0].get("message") or {}
            audio_info = msg.get("audio") or {}
            audio_b64 = audio_info.get("data") or ""
            if not audio_b64:
                raise RuntimeError("MiMo TTS 未返回音频数据 (message.audio.data 为空)")

            try:
                audio_bytes = base64.b64decode(audio_b64)
            except Exception as e:
                raise RuntimeError(f"MiMo TTS 音频 Base64 解码失败: {e}") from e
            if len(audio_bytes) < 200:
                raise RuntimeError("MiMo TTS 返回音频内容为空")

            # Ensure file extension matches container header for Windows MCI compatibility
            actual_ext = ".wav" if audio_bytes[:4] == b"RIFF" else ext
            final_path = out_path if actual_ext == ext else out_path.with_suffix(actual_ext)
            tmp_path = final_path.with_suffix(f".tmp{actual_ext}")
            tmp_path.write_bytes(audio_bytes)
            tmp_path.replace(final_path)
            return final_path

        path = self._run_dedup(key, stop_evt, _do)
        return path, (not use_cache)

    @staticmethod
    def _online_tts_url(provider: str, chunk: str, lang: str) -> str:
        q = urllib.parse.quote(chunk)
        if provider == "google":
            tl = "zh-CN" if lang.startswith("zh") else lang
            return f"https://translate.google.com/translate_tts?ie=UTF-8&client=tw-ob&tl={tl}&q={q}"

        # Default: Youdao dictvoice (fast & direct in China)
        if lang.startswith("zh"):
            return f"https://dict.youdao.com/dictvoice?audio={q}&le=zh"
        if lang == "ja":
            return f"https://dict.youdao.com/dictvoice?audio={q}&le=jap"
        if lang == "ko":
            return f"https://dict.youdao.com/dictvoice?audio={q}&le=ko"
        if lang == "fr":
            return f"https://dict.youdao.com/dictvoice?audio={q}&le=fr"
        # English (type=2 = US English, type=1 = UK English)
        return f"https://dict.youdao.com/dictvoice?audio={q}&type=2"

    @staticmethod
    def _winrt_lang_prefix(lang: str) -> str:
        if lang.startswith("zh"):
            return "zh"
        if lang in ("en", "ja", "ko", "fr", "de", "es", "ru"):
            return lang
        return ""

    @staticmethod
    def _play_file_mci(
        path: Path, alias: str, volume_mci: int, stop_evt: threading.Event
    ) -> None:
        path_str = str(path.resolve())
        rc, _ = _mci(f'open "{path_str}" type mpegvideo alias {alias}')
        if rc != 0:
            # Fallback for WAV via waveaudio
            rc, _ = _mci(f'open "{path_str}" type waveaudio alias {alias}')
            if rc != 0:
                raise RuntimeError(f"无法打开音频文件 (MCI code {rc})")
        try:
            _mci(f"setaudio {alias} volume to {volume_mci}")
            rc, _ = _mci(f"play {alias}")
            if rc != 0:
                raise RuntimeError(f"音频播放失败 (MCI code {rc})")
            # Wait cleanly while playing, zero busy-spin, instant wakeup on stop
            while not stop_evt.is_set():
                rc_s, mode = _mci(f"status {alias} mode")
                if rc_s != 0 or mode.strip().lower() not in ("playing", "seeking"):
                    break
                stop_evt.wait(0.05)
        finally:
            _mci(f"stop {alias}")
            _mci(f"close {alias}")
