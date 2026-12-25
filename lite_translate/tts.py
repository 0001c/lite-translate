"""Lightweight TTS manager: Windows WinRT OneCore offline + Youdao/Google/MiMo-V2.5-TTS online with disk cache and native Win32 MCI playback."""

from __future__ import annotations

import base64
import ctypes
import hashlib
import json
import re
import subprocess
import threading
import time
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


def split_tts_chunks(text: str, max_len: int = 160) -> list[str]:
    """Split text along sentence boundaries for online TTS endpoints."""
    cleaned = " ".join(text.strip().split())
    if not cleaned:
        return []
    if len(cleaned) <= max_len:
        return [cleaned]

    chunks: list[str] = []
    cur = ""
    for part in _SPLIT_RE.split(cleaned):
        part = part.strip()
        if not part:
            continue
        if len(cur) + len(part) + 1 <= max_len:
            cur = f"{cur} {part}".strip() if cur else part
        else:
            if cur:
                chunks.append(cur)
                cur = ""
            if len(part) <= max_len:
                cur = part
            else:
                # Hard wrap overly long clause
                for i in range(0, len(part), max_len):
                    seg = part[i : i + max_len].strip()
                    if seg:
                        chunks.append(seg)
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


class TTSManager:
    """Asynchronous TTS controller with instant stop/interrupt and local audio cache."""

    def __init__(self, config: ConfigManager, audio_cache: AudioDiskCache) -> None:
        self.config = config
        self.audio_cache = audio_cache
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._worker: threading.Thread | None = None
        self._current_tag: str | None = None
        self._play_seq = 0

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
            self._stop_event.set()
            self._current_tag = None

    def speak(
        self,
        text: str,
        lang: str = "auto",
        tag: str = "",
        on_start: Callable[[], None] | None = None,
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
                self._stop_event.set()
                self._current_tag = None
                return
            # Interrupt any ongoing playback
            self._stop_event.set()
            old_worker = self._worker
            self._play_seq += 1
            seq = self._play_seq

        if old_worker and old_worker.is_alive():
            old_worker.join(timeout=0.5)

        stop_evt = threading.Event()
        with self._lock:
            if seq != self._play_seq:
                return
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
                    on_end,
                    on_error,
                    fallback_to_offline,
                ),
                daemon=True,
                name="LiteTranslate-TTS",
            )
            self._worker = t
            t.start()

    def _run_speak(
        self,
        text: str,
        lang: str,
        stop_evt: threading.Event,
        seq: int,
        on_start: Callable[[], None] | None,
        on_end: Callable[[], None] | None,
        on_error: Callable[[str], None] | None,
        fallback_to_offline: bool = True,
    ) -> None:
        try:
            if on_start:
                on_start()

            resolved_lang = detect_language(text) if (not lang or lang == "auto") else lang
            mode = self.config.get("tts", "mode", default="offline")
            rate = float(self.config.get("tts", "rate", default=1.0))
            volume = float(self.config.get("tts", "volume", default=1.0))
            use_cache = bool(self.config.get("tts", "cache_enabled", default=True))
            self.audio_cache.set_max_mb(int(self.config.get("tts", "cache_max_mb", default=50)))

            files: list[Path] = []
            temp_files: list[Path] = []

            if mode == "online":
                try:
                    files, temp_files = self._prepare_online(
                        text, resolved_lang, use_cache, stop_evt
                    )
                except Exception:
                    if not fallback_to_offline:
                        raise
                    # Seamless fallback to offline Windows OneCore voice
                    if not stop_evt.is_set():
                        files, temp_files = self._prepare_offline(
                            text, resolved_lang, rate, use_cache
                        )
            else:
                files, temp_files = self._prepare_offline(
                    text, resolved_lang, rate, use_cache
                )

            if stop_evt.is_set():
                return

            vol_mci = max(50, min(1000, int(volume * 1000)))
            for idx, audio_path in enumerate(files):
                if stop_evt.is_set():
                    break
                alias = f"lt_tts_{seq}_{idx}"
                self._play_file_mci(audio_path, alias, vol_mci, stop_evt)

            if use_cache:
                self.audio_cache.prune()
            else:
                for p in temp_files:
                    try:
                        p.unlink(missing_ok=True)
                    except OSError:
                        pass
        except Exception as e:
            if on_error and not stop_evt.is_set():
                on_error(str(e))
        finally:
            with self._lock:
                if seq == self._play_seq:
                    self._current_tag = None
            if on_end:
                on_end()

    def _prepare_offline(
        self, text: str, lang: str, rate: float, use_cache: bool
    ) -> tuple[list[Path], list[Path]]:
        lang_prefix = self._winrt_lang_prefix(lang)
        key = f"winrt|{lang_prefix}|{rate:.2f}|{text}"
        out_path = self.audio_cache.get_path(key, ext=".wav")
        temp_list: list[Path] = []

        if use_cache and out_path.exists() and out_path.stat().st_size > 100:
            self.audio_cache.touch(out_path)
            return [out_path], temp_list

        # Write text to temp utf-8 file so quotes/newlines never break CLI args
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
            if not use_cache:
                temp_list.append(out_path)
            return [out_path], temp_list
        finally:
            try:
                txt_path.unlink(missing_ok=True)
                tmp_wav.unlink(missing_ok=True)
            except OSError:
                pass

    def _prepare_online(
        self, text: str, lang: str, use_cache: bool, stop_evt: threading.Event
    ) -> tuple[list[Path], list[Path]]:
        provider = self.config.get("tts", "online_provider", default="youdao")
        if provider == "mimo":
            return self._prepare_mimo(text, lang, use_cache, stop_evt)

        proxy = self.config.get("proxy", default="")
        timeout = int(self.config.get("timeout_sec", default=15))
        opener = build_opener(proxy)

        chunks = split_tts_chunks(text, max_len=160)
        files: list[Path] = []
        temp_list: list[Path] = []

        for chunk in chunks:
            if stop_evt.is_set():
                break
            key = f"online|{provider}|{lang}|{chunk}"
            out_path = self.audio_cache.get_path(key, ext=".mp3")
            if use_cache and out_path.exists() and out_path.stat().st_size > 200:
                self.audio_cache.touch(out_path)
                files.append(out_path)
                continue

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
            files.append(out_path)
            if not use_cache:
                temp_list.append(out_path)

        return files, temp_list

    def _prepare_mimo(
        self, text: str, lang: str, use_cache: bool, stop_evt: threading.Event
    ) -> tuple[list[Path], list[Path]]:
        """Synthesize speech using Xiaomi MiMo-V2.5-TTS via OpenAI-compatible Chat Completions API."""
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

        proxy = self.config.get("proxy", default="")
        timeout = max(int(self.config.get("timeout_sec", default=15)), 30)
        opener = build_opener(proxy)

        chunks = split_tts_chunks(text, max_len=600)
        files: list[Path] = []
        temp_list: list[Path] = []

        style_hash = (
            hashlib.sha256(effective_style.encode("utf-8")).hexdigest()[:12]
            if effective_style
            else ""
        )
        ext = f".{fmt}"

        for chunk in chunks:
            if stop_evt.is_set():
                break
            key = f"mimo|{model}|{resolved_voice}|{fmt}|{style_hash}|{chunk}"
            out_path = self.audio_cache.get_path(key, ext=ext)
            cached_path = out_path
            if not (cached_path.exists() and cached_path.stat().st_size > 200) and ext != ".wav":
                alt_wav = out_path.with_suffix(".wav")
                if alt_wav.exists() and alt_wav.stat().st_size > 200:
                    cached_path = alt_wav
            if use_cache and cached_path.exists() and cached_path.stat().st_size > 200:
                self.audio_cache.touch(cached_path)
                files.append(cached_path)
                continue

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
            req = urllib.request.Request(
                endpoint,
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers={
                    "Content-Type": "application/json; charset=UTF-8",
                    "Authorization": f"Bearer {api_key}",
                    "User-Agent": USER_AGENT,
                },
                method="POST",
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
            files.append(final_path)
            if not use_cache:
                temp_list.append(final_path)

        return files, temp_list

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
            # Wait cleanly while playing, zero busy-spin
            while not stop_evt.is_set():
                rc_s, mode = _mci(f"status {alias} mode")
                if rc_s != 0 or mode.strip().lower() not in ("playing", "seeking"):
                    break
                stop_evt.wait(0.08)
        finally:
            _mci(f"stop {alias}")
            _mci(f"close {alias}")
