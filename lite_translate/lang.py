"""Lightweight language detection, normalization, and language code mapping."""

from __future__ import annotations

import re

# Canonical language codes used internally
LANGUAGES: list[tuple[str, str]] = [
    ("auto", "自动检测"),
    ("zh-Hans", "简体中文"),
    ("en", "English"),
    ("ja", "日本語"),
    ("ko", "한국어"),
    ("fr", "Français"),
    ("de", "Deutsch"),
    ("es", "Español"),
    ("ru", "Русский"),
]

TARGET_LANGUAGES: list[tuple[str, str]] = [
    ("auto", "自动 (中⇄英)"),
    ("zh-Hans", "简体中文"),
    ("en", "English"),
    ("ja", "日本語"),
    ("ko", "한국어"),
    ("fr", "Français"),
    ("de", "Deutsch"),
    ("es", "Español"),
    ("ru", "Русский"),
]

LANG_DISPLAY_NAME: dict[str, str] = {
    "auto": "自动",
    "zh-Hans": "简体中文",
    "zh": "简体中文",
    "zh-CN": "简体中文",
    "en": "英语",
    "ja": "日语",
    "ko": "韩语",
    "fr": "法语",
    "de": "德语",
    "es": "西班牙语",
    "ru": "俄语",
}

GOOGLE_CODE_MAP: dict[str, str] = {
    "auto": "auto",
    "zh-Hans": "zh-CN",
    "en": "en",
    "ja": "ja",
    "ko": "ko",
    "fr": "fr",
    "de": "de",
    "es": "es",
    "ru": "ru",
}

MYMEMORY_CODE_MAP: dict[str, str] = {
    "zh-Hans": "zh-CN",
    "en": "en-US",
    "ja": "ja-JP",
    "ko": "ko-KR",
    "fr": "fr-FR",
    "de": "de-DE",
    "es": "es-ES",
    "ru": "ru-RU",
}

_RE_CJK = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")
_RE_HIRAGANA_KATAKANA = re.compile(r"[\u3040-\u30ff\u31f0-\u31ff]")
_RE_HANGUL = re.compile(r"[\uac00-\ud7af\u1100-\u11ff]")
_RE_CYRILLIC = re.compile(r"[\u0400-\u04ff]")
_RE_LATIN = re.compile(r"[A-Za-z]")


def normalize_text(text: str) -> str:
    """Normalize text for cache key consistency without breaking semantics."""
    t = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    # Collapse trailing spaces on lines
    t = "\n".join(line.rstrip() for line in t.split("\n"))
    return t


def detect_language(text: str) -> str:
    """Fast zero-dependency heuristic language detection.

    Returns canonical code: 'zh-Hans', 'ja', 'ko', 'ru', or 'en'.
    """
    if not text:
        return "en"
    kana = len(_RE_HIRAGANA_KATAKANA.findall(text))
    if kana >= 2:
        return "ja"
    hangul = len(_RE_HANGUL.findall(text))
    if hangul >= 2:
        return "ko"
    cyrillic = len(_RE_CYRILLIC.findall(text))
    if cyrillic >= 3:
        return "ru"
    cjk = len(_RE_CJK.findall(text))
    latin = len(_RE_LATIN.findall(text))
    total = cjk + latin
    if total == 0:
        return "en"
    if cjk / total >= 0.25 or (cjk >= 1 and latin == 0):
        return "zh-Hans"
    return "en"


def resolve_target_lang(text: str, target_lang: str) -> str:
    """Resolve 'auto' target into 'en' (for Chinese source) or 'zh-Hans' (otherwise)."""
    if target_lang and target_lang != "auto":
        return target_lang
    src = detect_language(text)
    return "en" if src == "zh-Hans" else "zh-Hans"


def lang_label(code: str) -> str:
    return LANG_DISPLAY_NAME.get(code, code)
