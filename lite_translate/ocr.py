"""Zero-idle-RAM screenshot OCR via Windows 10/11 native WinRT OcrEngine or AI Vision OCR."""

from __future__ import annotations

import io
import json
import subprocess
import tempfile
from pathlib import Path

from .cache import TranslationCache
from .config import ConfigManager, get_data_dir
from .pricing import calculate_cost
from .translators import OpenAICompatTranslator

CREATE_NO_WINDOW = 0x08000000

_WINRT_OCR_PS = r"""
param(
    [string]$ImagePath,
    [string]$LanguageTag = "auto"
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Add-Type -AssemblyName System.Runtime.WindowsRuntime
[Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType = WindowsRuntime] | Out-Null
[Windows.Globalization.Language, Windows.Foundation, ContentType = WindowsRuntime] | Out-Null

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]

function Await-WinRT($WinRtTask, $ResultType) {
    $netTask = $asTaskGeneric.MakeGenericMethod($ResultType).Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    return $netTask.Result
}

$fs = [System.IO.File]::OpenRead($ImagePath)
$stream = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($fs)
$decoder = Await-WinRT ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap = Await-WinRT ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])

$engine = $null
if ($LanguageTag -and $LanguageTag -ne "auto") {
    try {
        $lang = New-Object Windows.Globalization.Language($LanguageTag)
        $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
    } catch {}
}
if (-not $engine) {
    # Prefer zh-Hans-CN if installed because it accurately reads mixed Chinese + English
    $avail = [Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages
    $zh = $avail | Where-Object { $_.LanguageTag -like "zh*" } | Select-Object -First 1
    if ($zh) {
        $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($zh)
    }
}
if (-not $engine) {
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
}
if (-not $engine) {
    throw "No Windows OCR language pack available."
}

$result = Await-WinRT ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
$rawJoined = ($result.Lines | ForEach-Object { $_.Text }) -join "`n"
if (($LanguageTag -eq "auto" -or -not $LanguageTag) -and $engine.RecognizerLanguage.LanguageTag -like "zh*" -and ($rawJoined -notmatch '[\u4e00-\u9fff]')) {
    $en = [Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | Where-Object { $_.LanguageTag -like "en*" } | Select-Object -First 1
    if ($en) {
        $enEngine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($en)
        if ($enEngine) {
            $enResult = Await-WinRT ($enEngine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
            if ($enResult.Lines.Count -gt 0) {
                $result = $enResult
                $engine = $enEngine
            }
        }
    }
}
$lines = @()
foreach ($line in $result.Lines) {
    $lineText = $line.Text
    # Windows Chinese OCR inserts spaces between adjacent CJK characters; clean them up naturally
    $lineText = [regex]::Replace($lineText, '(?<=[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef])\s+(?=[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef])', '')
    $lines += $lineText
}

$payload = @{
    language = $engine.RecognizerLanguage.LanguageTag
    text = ($lines -join "`n")
}
$payload | ConvertTo-Json -Compress

$bitmap.Dispose()
$stream.Dispose()
$fs.Dispose()
"""


class OCRError(Exception):
    pass


class OCRService:
    """Extracts text from a PIL Image or PNG bytes with zero permanent RAM overhead."""

    def __init__(
        self,
        config: ConfigManager,
        ai_translator: OpenAICompatTranslator,
        cache: TranslationCache | None = None,
    ) -> None:
        self.config = config
        self.ai_translator = ai_translator
        self.cache = cache
        self._script_path = get_data_dir() / "_winrt_ocr.ps1"

    def recognize_png_bytes(self, png_bytes: bytes) -> tuple[str, str]:
        """Return (recognized_text, source_label)."""
        mode = self.config.get("ocr", "mode", default="windows")
        if mode == "ai_vision":
            return self._recognize_ai_vision(png_bytes), "AI Vision OCR"
        return self._recognize_windows(png_bytes), "Windows 原生 OCR"

    def _recognize_windows(self, png_bytes: bytes) -> str:
        if not self._script_path.exists() or self._script_path.read_text(encoding="utf-8") != _WINRT_OCR_PS:
            self._script_path.write_text(_WINRT_OCR_PS, encoding="utf-8")

        lang_tag = self.config.get("ocr", "language", default="auto")
        tmp_file = None
        try:
            with tempfile.NamedTemporaryFile(
                prefix="lt_ocr_", suffix=".png", delete=False
            ) as f:
                f.write(png_bytes)
                tmp_file = Path(f.name)

            cmd = [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(self._script_path),
                "-ImagePath",
                str(tmp_file.resolve()),
                "-LanguageTag",
                str(lang_tag),
            ]
            proc = subprocess.run(
                cmd,
                capture_output=True,
                timeout=20,
                creationflags=CREATE_NO_WINDOW,
            )
            stdout = proc.stdout.decode("utf-8", errors="replace").strip()
            stderr = proc.stderr.decode("utf-8", errors="replace").strip()
            if proc.returncode != 0 or not stdout:
                raise OCRError(f"Windows OCR 识别失败: {stderr or '未知错误'}")

            # Extract JSON line
            json_line = stdout.splitlines()[-1]
            data = json.loads(json_line)
            text = (data.get("text") or "").strip()
            if not text:
                raise OCRError("截图中未识别到文字，请尝试放大选区或切换为 AI 视觉 OCR")
            return text
        finally:
            if tmp_file is not None:
                try:
                    tmp_file.unlink(missing_ok=True)
                except OSError:
                    pass

    def _recognize_ai_vision(self, png_bytes: bytes) -> str:
        ai_cfg = self.config.get("ai", default={}) or {}
        model = (
            self.config.get("ocr", "ai_vision_model", default="") or ai_cfg.get("model", "")
        )
        base_url = ai_cfg.get("base_url", "")
        text, usage = self.ai_translator.vision_ocr_with_usage(
            png_bytes=png_bytes,
            base_url=base_url,
            api_key=ai_cfg.get("api_key", ""),
            model=model,
            proxy=self.config.get("proxy", default=""),
            timeout=45,
        )
        if self.cache is not None:
            pricing = ai_cfg.get("pricing") or {}
            currency = str(pricing.get("currency", "CNY") or "CNY").upper()
            try:
                in_p = max(0.0, float(pricing.get("input_per_1m", 2.0)))
                out_p = max(0.0, float(pricing.get("output_per_1m", 3.0)))
            except (TypeError, ValueError):
                in_p, out_p = 0.0, 0.0
            is_local = "127.0.0.1" in str(base_url).lower() or "localhost" in str(base_url).lower()
            cost = calculate_cost(
                usage.prompt_tokens, usage.completion_tokens, in_p, out_p, is_local=is_local
            )
            self.cache.record_ai_usage(
                model=model,
                preset=str(ai_cfg.get("preset", "")),
                prompt_tokens=usage.prompt_tokens,
                completion_tokens=usage.completion_tokens,
                total_tokens=usage.total_tokens,
                cached_prompt_tokens=usage.cached_prompt_tokens,
                input_chars=0,
                output_chars=len(text),
                cost=cost,
                currency=currency,
                kind="ocr",
                estimated=usage.estimated,
                from_cache=False,
            )
        if not text:
            raise OCRError("AI 视觉 OCR 未识别到文字")
        return text


def pil_image_to_png_bytes(image) -> bytes:
    """Upscale tiny captures slightly for higher Windows OCR accuracy and encode PNG."""
    w, h = image.size
    if w < 180 or h < 60:
        from PIL import Image

        scale = 2 if (w < 900 and h < 600) else 1
        if scale > 1:
            image = image.resize((w * scale, h * scale), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()
