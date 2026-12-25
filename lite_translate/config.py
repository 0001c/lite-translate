"""Configuration management for LiteTranslate."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any


def get_base_dir() -> Path:
    """Return project root directory (parent of lite_translate package)."""
    return Path(__file__).resolve().parent.parent


def get_data_dir() -> Path:
    """Return runtime data directory (cache DB, TTS cache, helper scripts)."""
    env_dir = os.environ.get("LITETRANSLATE_DATA_DIR", "").strip()
    d = Path(env_dir) if env_dir else (get_base_dir() / "data")
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_config_path() -> Path:
    return get_base_dir() / "config.json"


CUSTOM_AI_PRESET = "自定义 OpenAI 兼容接口"

# Provider presets for OpenAI-compatible chat endpoints.
# Selecting one auto-fills base_url / model / pricing so users normally only
# need to paste an API Key.  Pricing values are editable estimates in the UI.
AI_PRESETS: dict[str, dict[str, Any]] = {
    "DeepSeek": {
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "models": ["deepseek-chat", "deepseek-reasoner"],
        "currency": "CNY",
        "input_per_1m": 2.0,
        "output_per_1m": 3.0,
        "key_url": "https://platform.deepseek.com/api_keys",
    },
    "OpenAI": {
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
        "models": ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini", "gpt-4.1"],
        "currency": "USD",
        "input_per_1m": 0.15,
        "output_per_1m": 0.60,
        "key_url": "https://platform.openai.com/api-keys",
    },
    "通义千问 (DashScope)": {
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "model": "qwen-turbo",
        "models": ["qwen-turbo", "qwen-plus", "qwen-max", "qwen-mt-plus"],
        "currency": "CNY",
        "input_per_1m": 0.3,
        "output_per_1m": 0.6,
        "key_url": "https://bailian.console.aliyun.com/?apiKey=1",
    },
    "火山方舟 (豆包)": {
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "model": "doubao-1-5-pro-32k-250115",
        "models": [
            "doubao-1-5-pro-32k-250115",
            "doubao-seed-1-6-250615",
            "doubao-seed-1-6-flash-250615",
        ],
        "currency": "CNY",
        "input_per_1m": 0.8,
        "output_per_1m": 2.0,
        "key_url": "https://console.volcengine.com/ark/region:ark+cn-beijing/apiKey",
    },
    "智谱 GLM": {
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "model": "glm-4-flash",
        "models": ["glm-4-flash", "glm-4-air", "glm-4-plus"],
        "currency": "CNY",
        "input_per_1m": 0.0,
        "output_per_1m": 0.0,
        "key_url": "https://open.bigmodel.cn/usercenter/apikeys",
    },
    "Moonshot (Kimi)": {
        "base_url": "https://api.moonshot.cn/v1",
        "model": "moonshot-v1-8k",
        "models": ["moonshot-v1-8k", "moonshot-v1-32k", "moonshot-v1-128k", "kimi-latest"],
        "currency": "CNY",
        "input_per_1m": 2.0,
        "output_per_1m": 10.0,
        "key_url": "https://platform.moonshot.cn/console/api-keys",
    },
    "MiniMax": {
        "base_url": "https://api.minimaxi.com/v1",
        "model": "MiniMax-Text-01",
        "models": ["MiniMax-Text-01", "MiniMax-M1", "abab6.5s-chat"],
        "currency": "CNY",
        "input_per_1m": 1.0,
        "output_per_1m": 8.0,
        "key_url": "https://platform.minimaxi.com/user-center/basic-information/interface-key",
    },
    "百度千帆 (文心)": {
        "base_url": "https://qianfan.baidubce.com/v2",
        "model": "ernie-4.5-turbo-128k",
        "models": ["ernie-4.5-turbo-128k", "ernie-4.5-8k-preview", "ernie-speed-128k"],
        "currency": "CNY",
        "input_per_1m": 0.8,
        "output_per_1m": 3.2,
        "key_url": "https://console.bce.baidu.com/iam/#/iam/apikey/list",
    },
    "腾讯混元": {
        "base_url": "https://api.hunyuan.cloud.tencent.com/v1",
        "model": "hunyuan-turbos-latest",
        "models": ["hunyuan-turbos-latest", "hunyuan-lite", "hunyuan-t1-latest"],
        "currency": "CNY",
        "input_per_1m": 0.8,
        "output_per_1m": 2.0,
        "key_url": "https://console.cloud.tencent.com/hunyuan/api-key",
    },
    "零一万物 (Yi)": {
        "base_url": "https://api.lingyiwanwu.com/v1",
        "model": "yi-lightning",
        "models": ["yi-lightning", "yi-large"],
        "currency": "CNY",
        "input_per_1m": 0.99,
        "output_per_1m": 0.99,
        "key_url": "https://platform.lingyiwanwu.com/apikeys",
    },
    "SiliconFlow (硅基流动)": {
        "base_url": "https://api.siliconflow.cn/v1",
        "model": "Qwen/Qwen2.5-7B-Instruct",
        "models": [
            "Qwen/Qwen2.5-7B-Instruct",
            "Qwen/Qwen2.5-72B-Instruct",
            "deepseek-ai/DeepSeek-V3",
        ],
        "currency": "CNY",
        "input_per_1m": 0.0,
        "output_per_1m": 0.0,
        "key_url": "https://cloud.siliconflow.cn/account/ak",
    },
    "Groq": {
        "base_url": "https://api.groq.com/openai/v1",
        "model": "llama-3.3-70b-versatile",
        "models": ["llama-3.3-70b-versatile", "llama-3.1-8b-instant", "qwen/qwen3-32b"],
        "currency": "USD",
        "input_per_1m": 0.59,
        "output_per_1m": 0.79,
        "key_url": "https://console.groq.com/keys",
    },
    "OpenRouter": {
        "base_url": "https://openrouter.ai/api/v1",
        "model": "openai/gpt-4o-mini",
        "models": [
            "openai/gpt-4o-mini",
            "google/gemini-2.5-flash",
            "anthropic/claude-3.5-haiku",
        ],
        "currency": "USD",
        "input_per_1m": 0.15,
        "output_per_1m": 0.60,
        "key_url": "https://openrouter.ai/keys",
    },
    "Google Gemini (OpenAI 兼容)": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "model": "gemini-2.5-flash",
        "models": ["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.5-pro"],
        "currency": "USD",
        "input_per_1m": 0.30,
        "output_per_1m": 2.50,
        "key_url": "https://aistudio.google.com/apikey",
    },
    "Ollama (本地免费)": {
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "qwen2.5:7b",
        "models": ["qwen2.5:7b", "qwen3:8b", "deepseek-r1:7b", "gemma3:4b"],
        "currency": "CNY",
        "input_per_1m": 0.0,
        "output_per_1m": 0.0,
        "needs_key": False,
    },
    "LM Studio (本地免费)": {
        "base_url": "http://127.0.0.1:1234/v1",
        "model": "local-model",
        "models": ["local-model"],
        "currency": "CNY",
        "input_per_1m": 0.0,
        "output_per_1m": 0.0,
        "needs_key": False,
    },
}

PROFILE_FIELDS = ("preset", "base_url", "api_key", "model", "temperature", "stream", "pricing")


def ai_profile_snapshot(ai_cfg: dict[str, Any]) -> dict[str, Any]:
    """Extract the switchable part of an AI config (credentials + model + billing)."""
    pricing = ai_cfg.get("pricing") or {}
    try:
        temperature = float(ai_cfg.get("temperature", 0.2))
    except (TypeError, ValueError):
        temperature = 0.2
    try:
        in_price = float(pricing.get("input_per_1m", 0.0))
    except (TypeError, ValueError):
        in_price = 0.0
    try:
        out_price = float(pricing.get("output_per_1m", 0.0))
    except (TypeError, ValueError):
        out_price = 0.0
    currency = str(pricing.get("currency", "CNY") or "CNY").upper()
    return {
        "preset": str(ai_cfg.get("preset", "") or ""),
        "base_url": str(ai_cfg.get("base_url", "") or "").strip(),
        "api_key": str(ai_cfg.get("api_key", "") or "").strip(),
        "model": str(ai_cfg.get("model", "") or "").strip(),
        "temperature": temperature,
        "stream": bool(ai_cfg.get("stream", True)),
        "pricing": {
            "currency": "USD" if currency == "USD" else "CNY",
            "input_per_1m": in_price,
            "output_per_1m": out_price,
        },
    }


def get_ai_profiles(cfg: ConfigManager) -> dict[str, dict[str, Any]]:
    """Return a clean copy of saved named AI configs."""
    raw = cfg.get("ai", "profiles", default={})
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for name, prof in raw.items():
        if isinstance(prof, dict) and str(name).strip():
            out[str(name)] = ai_profile_snapshot(prof)
    return out


def ai_profile_matches(ai_cfg: dict[str, Any], profile: dict[str, Any]) -> bool:
    """Whether current ai config equals a saved profile snapshot."""
    a = ai_profile_snapshot(ai_cfg)
    b = ai_profile_snapshot(profile)
    for key in PROFILE_FIELDS:
        if key == "pricing":
            if a["pricing"] != b["pricing"]:
                return False
        elif key == "temperature":
            if abs(float(a["temperature"]) - float(b["temperature"])) > 1e-6:
                return False
        elif a[key] != b[key]:
            return False
    return True

DEFAULT_CONFIG: dict[str, Any] = {
    "engine": "bing",  # bing | google | mymemory | ai
    "fallback_engines": ["bing", "google", "mymemory"],
    "source_lang": "auto",
    "target_lang": "auto",  # auto = zh<->en smart switch; or zh-Hans, en, ja, ko, fr, de, es, ru
    "word_mode": True,  # single word/term -> structured POS + bilingual examples
    "proxy": "",  # e.g. "http://127.0.0.1:7890" (empty = use system proxy)
    "timeout_sec": 15,
    "hotkeys": {
        "translate": "Alt+Q",
        "screenshot_ocr": "Alt+S",
        "quick_input": "Alt+I",
        "double_copy_enabled": True,
        "double_copy_interval_ms": 550,
        "restore_clipboard": True,
    },
    "ai": {
        "preset": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "api_key": "",
        "model": "deepseek-chat",
        "temperature": 0.2,
        "stream": True,
        "system_prompt": (
            "你是一个精准、自然的专业翻译助手。"
            "请将用户输入的文本准确翻译为{target_lang}。"
            "仅输出译文内容，不要添加任何解释、引号或多余前后缀；"
            "保留原有段落格式、专业术语和代码标识符。"
        ),
        "pricing": {
            "currency": "CNY",  # CNY | USD
            "input_per_1m": 2.0,
            "output_per_1m": 3.0,
        },
        "active_profile": "",  # name of the saved scheme currently in use
        "profiles": {},  # name -> {preset, base_url, api_key, model, ...}
    },
    "tts": {
        "mode": "offline",  # offline (Windows WinRT OneCore) | online (Youdao/Google/MiMo)
        "online_provider": "youdao",  # youdao | google | mimo
        "rate": 1.0,  # 0.6 ~ 1.8
        "volume": 1.0,  # 0.1 ~ 1.0
        "cache_enabled": True,
        "cache_max_mb": 50,
        "prefetch_word": True,  # background prefetch clean word pronunciation for instant playback
        "mimo": {
            "base_url": "https://api.xiaomimimo.com/v1",
            "api_key": "",
            "model": "mimo-v2.5-tts",  # mimo-v2.5-tts | mimo-v2.5-tts-voicedesign
            "voice": "auto",  # auto | mimo_default | 冰糖 | 茉莉 | 苏打 | 白桦 | Mia | Chloe | Milo | Dean
            "style": "",  # optional tone/style prompt (required for voicedesign)
            "format": "mp3",  # mp3 | wav
        },
    },
    "ocr": {
        "mode": "windows",  # windows | ai_vision
        "language": "auto",  # auto | zh-Hans-CN | en-US
        "ai_vision_model": "",  # empty = reuse ai.model
        "auto_translate": True,
    },
    "cache": {
        "enabled": True,
        "ttl_days": 30,  # 0 = never expire
        "max_entries": 10000,
        "memory_lru_size": 256,
    },
    "ui": {
        "theme": "dark",  # dark | light
        "opacity": 0.96,
        "popup_width": 440,
        "popup_max_height": 460,
        "font_size": 10,
        "auto_hide": True,
    },
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(base)
    for k, v in override.items():
        if k in result and isinstance(result[k], dict) and isinstance(v, dict):
            result[k] = _deep_merge(result[k], v)
        else:
            result[k] = copy.deepcopy(v)
    return result


class ConfigManager:
    """Thread-safe JSON configuration loader/saver with defaults."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or get_config_path()
        self.data: dict[str, Any] = copy.deepcopy(DEFAULT_CONFIG)
        self.load()

    def load(self) -> dict[str, Any]:
        if self.path.exists():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self.data = _deep_merge(DEFAULT_CONFIG, raw)
                    return self.data
            except Exception:
                pass
        else:
            self.save()
        return self.data

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps(self.data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(tmp, self.path)

    def get(self, *keys: str, default: Any = None) -> Any:
        cur: Any = self.data
        for k in keys:
            if isinstance(cur, dict) and k in cur:
                cur = cur[k]
            else:
                return default
        return cur

    def set(self, *keys_and_value: Any) -> None:
        if len(keys_and_value) < 2:
            raise ValueError("Need at least one key and a value")
        *keys, value = keys_and_value
        cur = self.data
        for k in keys[:-1]:
            if k not in cur or not isinstance(cur[k], dict):
                cur[k] = {}
            cur = cur[k]
        cur[keys[-1]] = value
