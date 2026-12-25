"""Zero-dependency HTTP translators (Bing Free, Google Free, MyMemory Free, OpenAI-compatible AI)."""

from __future__ import annotations

import base64
import http.cookiejar
import json
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Callable

from .cache import TranslationCache
from .config import ConfigManager
from .lang import (
    GOOGLE_CODE_MAP,
    MYMEMORY_CODE_MAP,
    detect_language,
    lang_label,
    normalize_text,
    resolve_target_lang,
)
from .pricing import (
    TokenUsage,
    calculate_cost,
    estimate_chat_usage,
    estimate_text_tokens,
    parse_api_usage,
)
from .word_entry import (
    WordTranslation,
    build_word_system_prompt,
    is_single_word_or_term,
    parse_word_translation,
)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0"
)

ENGINE_LABELS: dict[str, str] = {
    "bing": "Bing 免费",
    "google": "Google 免费",
    "mymemory": "MyMemory 免费",
    "ai": "AI 翻译",
}


class TranslationError(Exception):
    pass


@dataclass
class TranslationResult:
    source_text: str
    translated_text: str
    source_lang: str
    target_lang: str
    detected_lang: str
    engine: str
    model: str = ""
    from_cache: bool = False
    elapsed_ms: int = 0
    hit_count: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cost: float = 0.0
    currency: str = "CNY"
    usage_estimated: bool = False
    word_entry: WordTranslation | None = None


def build_opener(proxy: str = "") -> urllib.request.OpenerDirector:
    handlers: list[urllib.request.BaseHandler] = []
    proxy = (proxy or "").strip()
    if proxy:
        handlers.append(
            urllib.request.ProxyHandler({"http": proxy, "https": proxy})
        )
    ctx = ssl.create_default_context()
    handlers.append(urllib.request.HTTPSHandler(context=ctx))
    return urllib.request.build_opener(*handlers)


class BingFreeTranslator:
    """Microsoft Bing Web free translate API (cn.bing.com/ttranslatev3, direct in China)."""

    HOME_URL = "https://cn.bing.com/translator"

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cj: http.cookiejar.CookieJar | None = None
        self._base: str = ""
        self._referer: str = ""
        self._ig: str = ""
        self._iid: str = ""
        self._key: str = ""
        self._token: str = ""
        self._counter: int = 0
        self._expires: float = 0.0
        self._proxy_used: str = ""

    def _build_session_opener(
        self, proxy: str, cj: http.cookiejar.CookieJar
    ) -> urllib.request.OpenerDirector:
        handlers: list[urllib.request.BaseHandler] = [
            urllib.request.HTTPCookieProcessor(cj)
        ]
        proxy = (proxy or "").strip()
        if proxy:
            handlers.append(
                urllib.request.ProxyHandler({"http": proxy, "https": proxy})
            )
        ctx = ssl.create_default_context()
        handlers.append(urllib.request.HTTPSHandler(context=ctx))
        return urllib.request.build_opener(*handlers)

    def _ensure_session(self, proxy: str, timeout: int, force: bool = False) -> tuple:
        now = time.monotonic()
        with self._lock:
            if (
                not force
                and self._token
                and self._cj is not None
                and self._proxy_used == proxy
                and now < self._expires
            ):
                self._counter += 1
                return (
                    self._cj,
                    self._base,
                    self._referer,
                    self._ig,
                    self._iid,
                    self._key,
                    self._token,
                    self._counter,
                )

        cj = http.cookiejar.CookieJar()
        opener = self._build_session_opener(proxy, cj)
        req = urllib.request.Request(
            self.HOME_URL,
            headers={
                "User-Agent": USER_AGENT,
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            },
            method="GET",
        )
        with opener.open(req, timeout=timeout) as resp:
            html = resp.read().decode("utf-8", errors="ignore")
            final_url = resp.geturl()

        m_ig = re.search(r'IG:"([A-Za-z0-9]+)"', html)
        m_iid = re.search(r'data-iid="([^"]+)"', html)
        m_params = re.search(
            r'params_AbusePreventionHelper\s*=\s*\[(\d+),"([^"]+)"(?:,(\d+))?', html
        )
        if not m_ig or not m_params:
            raise TranslationError("Bing 翻译初始化令牌解析失败")

        ig = m_ig.group(1)
        iid = m_iid.group(1) if m_iid else "translator.5023"
        key = m_params.group(1)
        token = m_params.group(2)
        ttl_ms = int(m_params.group(3)) if m_params.group(3) else 600000
        base = final_url.split("/translator")[0].rstrip("/")

        with self._lock:
            self._cj = cj
            self._base = base
            self._referer = final_url
            self._ig = ig
            self._iid = iid
            self._key = key
            self._token = token
            self._counter = 1
            self._proxy_used = proxy
            # Refresh slightly ahead of server expiry (usually 10~60 min)
            self._expires = time.monotonic() + max(180, min(ttl_ms / 1000.0 - 60, 1800))
            return cj, base, final_url, ig, iid, key, token, self._counter

    def translate(
        self,
        text: str,
        source_lang: str,
        target_lang: str,
        proxy: str = "",
        timeout: int = 15,
    ) -> tuple[str, str]:
        from_lang = "auto-detect" if (not source_lang or source_lang == "auto") else source_lang

        def _call(force_refresh: bool) -> dict | list:
            cj, base, referer, ig, iid, key, token, cnt = self._ensure_session(
                proxy, timeout, force=force_refresh
            )
            opener = self._build_session_opener(proxy, cj)
            turl = f"{base}/ttranslatev3?isVertical=1&&IG={ig}&IID={iid}.{cnt}"
            form = urllib.parse.urlencode(
                {
                    "fromLang": from_lang,
                    "text": text,
                    "to": target_lang,
                    "token": token,
                    "key": key,
                    "tryFetchingGenderDebiasedTranslations": "true",
                }
            ).encode("utf-8")
            req = urllib.request.Request(
                turl,
                data=form,
                headers={
                    "User-Agent": USER_AGENT,
                    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                    "Referer": referer,
                    "Origin": base,
                    "Accept": "*/*",
                },
                method="POST",
            )
            with opener.open(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8")
            return json.loads(raw)

        data = _call(force_refresh=False)
        # Bing returns {"statusCode": 205/401, ...} if session expired; retry once cleanly
        if isinstance(data, dict) and data.get("statusCode"):
            data = _call(force_refresh=True)

        if not isinstance(data, list) or not data or "translations" not in data[0]:
            raise TranslationError(f"Bing 翻译返回异常: {str(data)[:160]}")

        translated = data[0]["translations"][0]["text"]
        detected = (data[0].get("detectedLanguage") or {}).get("language") or (
            source_lang if source_lang != "auto" else detect_language(text)
        )
        return translated, detected


class GoogleFreeTranslator:
    """Google Translate free endpoint (with dict-chrome-ex fallback for 429 rate-limits)."""

    API_URL = "https://translate.googleapis.com/translate_a/single"
    ALT_URL = "https://clients5.google.com/translate_a/t"

    def translate(
        self,
        text: str,
        source_lang: str,
        target_lang: str,
        proxy: str = "",
        timeout: int = 15,
    ) -> tuple[str, str]:
        opener = build_opener(proxy)
        sl = GOOGLE_CODE_MAP.get(source_lang, source_lang or "auto")
        tl = GOOGLE_CODE_MAP.get(target_lang, target_lang)

        # Primary: translate.googleapis.com
        try:
            query = urllib.parse.urlencode(
                {"client": "gtx", "sl": sl, "tl": tl, "dt": "t"}
            )
            body = urllib.parse.urlencode({"q": text}).encode("utf-8")
            req = urllib.request.Request(
                f"{self.API_URL}?{query}",
                data=body,
                headers={
                    "User-Agent": USER_AGENT,
                    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                },
                method="POST",
            )
            with opener.open(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if data and isinstance(data, list) and data[0]:
                translated = "".join(
                    seg[0] for seg in data[0] if isinstance(seg, list) and seg and seg[0]
                )
                detected = (
                    data[2]
                    if len(data) > 2 and isinstance(data[2], str)
                    else detect_language(text)
                )
                if detected == "zh-CN":
                    detected = "zh-Hans"
                return translated, detected
        except urllib.error.HTTPError as e:
            if e.code != 429:
                raise

        # Secondary: clients5 dict-chrome-ex (less aggressive rate limit)
        query2 = urllib.parse.urlencode(
            {"client": "dict-chrome-ex", "sl": sl, "tl": tl}
        )
        body2 = urllib.parse.urlencode({"q": text}).encode("utf-8")
        req2 = urllib.request.Request(
            f"{self.ALT_URL}?{query2}",
            data=body2,
            headers={
                "User-Agent": USER_AGENT,
                "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            },
            method="POST",
        )
        with opener.open(req2, timeout=timeout) as resp:
            data2 = json.loads(resp.read().decode("utf-8"))

        if isinstance(data2, list) and data2:
            first = data2[0]
            if isinstance(first, list) and len(first) >= 1:
                translated = first[0]
                detected = first[1] if len(first) > 1 else detect_language(text)
            elif isinstance(first, str):
                translated = first
                detected = detect_language(text)
            else:
                raise TranslationError("Google 翻译返回格式异常")
            if detected == "zh-CN":
                detected = "zh-Hans"
            return translated, detected

        raise TranslationError("Google 翻译返回数据为空")


class MyMemoryFreeTranslator:
    """MyMemory free translation API (zero auth, 500-byte chunked)."""

    API_URL = "https://api.mymemory.translated.net/get"

    def _split_chunks(self, text: str, max_bytes: int = 420) -> list[str]:
        if len(text.encode("utf-8")) <= max_bytes:
            return [text]
        chunks: list[str] = []
        current = ""
        for line in text.splitlines(keepends=True):
            if len((current + line).encode("utf-8")) <= max_bytes:
                current += line
            else:
                if current:
                    chunks.append(current)
                    current = ""
                if len(line.encode("utf-8")) <= max_bytes:
                    current = line
                else:
                    buf = ""
                    for ch in line:
                        if len((buf + ch).encode("utf-8")) > max_bytes:
                            chunks.append(buf)
                            buf = ch
                        else:
                            buf += ch
                    current = buf
        if current:
            chunks.append(current)
        return chunks

    def translate(
        self,
        text: str,
        source_lang: str,
        target_lang: str,
        proxy: str = "",
        timeout: int = 15,
    ) -> tuple[str, str]:
        opener = build_opener(proxy)
        detected = detect_language(text) if source_lang == "auto" else source_lang
        src_code = MYMEMORY_CODE_MAP.get(detected, detected)
        tgt_code = MYMEMORY_CODE_MAP.get(target_lang, target_lang)
        if src_code.split("-")[0] == tgt_code.split("-")[0]:
            return text, detected

        parts: list[str] = []
        for chunk in self._split_chunks(text):
            params = urllib.parse.urlencode(
                {"q": chunk, "langpair": f"{src_code}|{tgt_code}"}
            )
            req = urllib.request.Request(
                f"{self.API_URL}?{params}",
                headers={"User-Agent": USER_AGENT},
                method="GET",
            )
            with opener.open(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            status = data.get("responseStatus")
            if status not in (200, "200"):
                detail = data.get("responseDetails", "未知错误")
                raise TranslationError(f"MyMemory 翻译失败: {detail}")
            parts.append(data.get("responseData", {}).get("translatedText", ""))

        return "".join(parts), detected


class OpenAICompatTranslator:
    """OpenAI-compatible LLM translator supporting SSE streaming, token accounting, and Vision OCR."""

    def translate(
        self,
        text: str,
        source_lang: str,
        target_lang: str,
        base_url: str,
        api_key: str,
        model: str,
        system_prompt: str,
        temperature: float = 0.2,
        stream: bool = True,
        proxy: str = "",
        timeout: int = 45,
        on_delta: Callable[[str], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> tuple[str, str]:
        translated, detected, _usage = self.translate_with_usage(
            text=text,
            source_lang=source_lang,
            target_lang=target_lang,
            base_url=base_url,
            api_key=api_key,
            model=model,
            system_prompt=system_prompt,
            temperature=temperature,
            stream=stream,
            proxy=proxy,
            timeout=timeout,
            on_delta=on_delta,
            cancel_event=cancel_event,
        )
        return translated, detected

    def translate_with_usage(
        self,
        text: str,
        source_lang: str,
        target_lang: str,
        base_url: str,
        api_key: str,
        model: str,
        system_prompt: str,
        temperature: float = 0.2,
        stream: bool = True,
        proxy: str = "",
        timeout: int = 45,
        on_delta: Callable[[str], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> tuple[str, str, TokenUsage]:
        base_url = (base_url or "").strip().rstrip("/")
        if not base_url:
            raise TranslationError("AI Base URL 未配置，请在设置中填写")
        is_local = "127.0.0.1" in base_url or "localhost" in base_url
        if not api_key and not is_local:
            raise TranslationError("AI API Key 未配置，请在「设置 → AI 翻译」中填写")
        if not model:
            raise TranslationError("AI 模型名称未配置")

        endpoint = (
            base_url
            if base_url.endswith("/chat/completions")
            else f"{base_url}/chat/completions"
        )
        detected = detect_language(text) if source_lang == "auto" else source_lang
        target_name = lang_label(target_lang)
        sys_msg = system_prompt.replace("{target_lang}", target_name)

        use_stream = bool(stream and on_delta is not None)
        payload_dict: dict = {
            "model": model,
            "temperature": float(temperature),
            "stream": use_stream,
            "messages": [
                {"role": "system", "content": sys_msg},
                {"role": "user", "content": text},
            ],
        }
        if use_stream:
            # Request exact token usage in final SSE chunk (OpenAI / DeepSeek / Qwen / Moonshot)
            payload_dict["stream_options"] = {"include_usage": True}

        headers = {
            "Content-Type": "application/json; charset=UTF-8",
            "User-Agent": USER_AGENT,
        }
        if api_key:
            headers["Authorization"] = f"Bearer {api_key.strip()}"

        opener = build_opener(proxy)

        def _open_request(body_dict: dict):
            body = json.dumps(body_dict, ensure_ascii=False).encode("utf-8")
            req = urllib.request.Request(endpoint, data=body, headers=headers, method="POST")
            return opener.open(req, timeout=timeout)

        try:
            resp = _open_request(payload_dict)
        except urllib.error.HTTPError as e:
            # Some older/custom OpenAI-compatible gateways reject stream_options -> retry cleanly without it
            if use_stream and "stream_options" in payload_dict and e.code in (400, 422):
                payload_dict.pop("stream_options", None)
                try:
                    resp = _open_request(payload_dict)
                except urllib.error.HTTPError as e2:
                    err_body = ""
                    try:
                        err_body = e2.read().decode("utf-8", errors="ignore")[:300]
                    except Exception:
                        pass
                    raise TranslationError(
                        f"AI 接口请求失败 (HTTP {e2.code}): {err_body or e2.reason}"
                    ) from e2
                except Exception as e2:
                    raise TranslationError(f"AI 接口连接失败: {e2}") from e2
            else:
                err_body = ""
                try:
                    err_body = e.read().decode("utf-8", errors="ignore")[:300]
                except Exception:
                    pass
                raise TranslationError(
                    f"AI 接口请求失败 (HTTP {e.code}): {err_body or e.reason}"
                ) from e
        except Exception as e:
            raise TranslationError(f"AI 接口连接失败: {e}") from e

        api_usage: TokenUsage | None = None
        with resp:
            if payload_dict["stream"]:
                chunks: list[str] = []
                for raw_line in resp:
                    if cancel_event and cancel_event.is_set():
                        break
                    line = raw_line.decode("utf-8", errors="ignore").strip()
                    if not line or not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        obj = json.loads(data_str)
                        parsed_usage = parse_api_usage(obj.get("usage"))
                        if parsed_usage is not None:
                            api_usage = parsed_usage
                        choices = obj.get("choices") or []
                        if not choices:
                            continue
                        delta = choices[0].get("delta") or {}
                        piece = delta.get("content")
                        if piece:
                            chunks.append(piece)
                            if on_delta:
                                on_delta(piece)
                    except json.JSONDecodeError:
                        continue
                full_text = "".join(chunks).strip()
                if not full_text and not (cancel_event and cancel_event.is_set()):
                    raise TranslationError("AI 返回内容为空")
                usage = api_usage or estimate_chat_usage(sys_msg, text, full_text)
                return full_text, detected, usage
            else:
                data = json.loads(resp.read().decode("utf-8"))
                api_usage = parse_api_usage(data.get("usage"))
                choices = data.get("choices") or []
                if not choices:
                    raise TranslationError("AI 返回结果缺少 choices 字段")
                content = (choices[0].get("message") or {}).get("content", "").strip()
                if not content:
                    raise TranslationError("AI 返回内容为空")
                usage = api_usage or estimate_chat_usage(sys_msg, text, content)
                return content, detected, usage

    def vision_ocr(
        self,
        png_bytes: bytes,
        base_url: str,
        api_key: str,
        model: str,
        proxy: str = "",
        timeout: int = 45,
    ) -> str:
        text, _usage = self.vision_ocr_with_usage(
            png_bytes=png_bytes,
            base_url=base_url,
            api_key=api_key,
            model=model,
            proxy=proxy,
            timeout=timeout,
        )
        return text

    def vision_ocr_with_usage(
        self,
        png_bytes: bytes,
        base_url: str,
        api_key: str,
        model: str,
        proxy: str = "",
        timeout: int = 45,
    ) -> tuple[str, TokenUsage]:
        """Extract text from screenshot PNG using a multimodal OpenAI-compatible model."""
        base_url = (base_url or "").strip().rstrip("/")
        if not base_url:
            raise TranslationError("AI Vision OCR 需要在设置中配置 AI Base URL")
        is_local = "127.0.0.1" in base_url or "localhost" in base_url
        if not api_key and not is_local:
            raise TranslationError("AI Vision OCR 需要在设置中配置 AI API Key")
        endpoint = (
            base_url
            if base_url.endswith("/chat/completions")
            else f"{base_url}/chat/completions"
        )
        b64 = base64.b64encode(png_bytes).decode("ascii")
        prompt_text = (
            "请精准识别并提取这张图片中的所有文字内容。"
            "仅输出识别出的原文，保持原有换行，不要翻译也不要添加任何解释。"
        )
        payload = {
            "model": model,
            "temperature": 0.0,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": prompt_text,
                        },
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:image/png;base64,{b64}"},
                        },
                    ],
                }
            ],
        }
        headers = {
            "Content-Type": "application/json; charset=UTF-8",
            "User-Agent": USER_AGENT,
        }
        if api_key:
            headers["Authorization"] = f"Bearer {api_key.strip()}"
        opener = build_opener(proxy)
        req = urllib.request.Request(
            endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with opener.open(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            err = e.read().decode("utf-8", errors="ignore")[:240]
            raise TranslationError(f"AI Vision OCR 失败 (HTTP {e.code}): {err}") from e
        choices = data.get("choices") or []
        if not choices:
            raise TranslationError("AI Vision OCR 未返回结果")
        content = (choices[0].get("message") or {}).get("content", "").strip()
        api_usage = parse_api_usage(data.get("usage"))
        if api_usage is None:
            est_prompt = estimate_text_tokens(prompt_text) + 256
            est_comp = estimate_text_tokens(content)
            api_usage = TokenUsage(
                prompt_tokens=est_prompt,
                completion_tokens=est_comp,
                total_tokens=est_prompt + est_comp,
                estimated=True,
            )
        return content, api_usage


class TranslationService:
    """High-level coordinator uniting caching, free engines, fallbacks, and AI streaming."""

    def __init__(self, config: ConfigManager, cache: TranslationCache) -> None:
        self.config = config
        self.cache = cache
        self.bing = BingFreeTranslator()
        self.google = GoogleFreeTranslator()
        self.mymemory = MyMemoryFreeTranslator()
        self.ai = OpenAICompatTranslator()

    def _get_ai_pricing(self, ai_cfg: dict) -> tuple[str, float, float, bool]:
        pricing = ai_cfg.get("pricing") or {}
        currency = str(pricing.get("currency", "CNY") or "CNY").upper()
        try:
            in_price = max(0.0, float(pricing.get("input_per_1m", 2.0)))
        except (TypeError, ValueError):
            in_price = 0.0
        try:
            out_price = max(0.0, float(pricing.get("output_per_1m", 3.0)))
        except (TypeError, ValueError):
            out_price = 0.0
        base_url = str(ai_cfg.get("base_url", "") or "").lower()
        is_local = "127.0.0.1" in base_url or "localhost" in base_url
        return currency, in_price, out_price, is_local

    def translate(
        self,
        text: str,
        engine: str | None = None,
        source_lang: str | None = None,
        target_lang: str | None = None,
        force_refresh: bool = False,
        on_delta: Callable[[str], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> TranslationResult:
        t0 = time.monotonic()
        norm = normalize_text(text)
        if not norm:
            raise TranslationError("没有可翻译的文本内容")

        eng = engine or self.config.get("engine", default="bing")
        src = source_lang or self.config.get("source_lang", default="auto")
        req_tgt = target_lang or self.config.get("target_lang", default="auto")
        resolved_tgt = resolve_target_lang(norm, req_tgt)

        proxy = self.config.get("proxy", default="")
        timeout = int(self.config.get("timeout_sec", default=15))
        cache_enabled = bool(self.config.get("cache", "enabled", default=True))

        ai_cfg = self.config.get("ai", default={}) or {}
        model = ai_cfg.get("model", "") if eng == "ai" else ""
        base_prompt = ai_cfg.get("system_prompt", "") if eng == "ai" else ""
        word_mode = bool(self.config.get("word_mode", default=True))
        is_word_query = word_mode and is_single_word_or_term(norm)
        detected_src = detect_language(norm) if src == "auto" else src
        prompt = (
            build_word_system_prompt(base_prompt, detected_src, resolved_tgt)
            if (eng == "ai" and is_word_query)
            else base_prompt
        )
        currency, in_price, out_price, is_local = self._get_ai_pricing(ai_cfg)

        cache_key = TranslationCache.make_key(
            text=norm,
            source_lang=src,
            target_lang=resolved_tgt,
            engine=eng,
            model=model,
            prompt=prompt,
        )

        # 1. Cache lookup (saves API cost & gives <1ms response!)
        if cache_enabled and not force_refresh:
            cached = self.cache.get(cache_key)
            if cached is None and eng == "ai" and is_word_query and prompt != base_prompt:
                # Gracefully reuse legacy cached word translations (created before structured word_mode)
                legacy_key = TranslationCache.make_key(
                    text=norm,
                    source_lang=src,
                    target_lang=resolved_tgt,
                    engine=eng,
                    model=model,
                    prompt=base_prompt,
                )
                legacy_cached = self.cache.get(legacy_key)
                if legacy_cached is not None and parse_word_translation(
                    legacy_cached.translated_text,
                    source_text=norm,
                    detected_lang=legacy_cached.detected_lang,
                    target_lang=resolved_tgt,
                ) is not None:
                    cached = legacy_cached
            if cached is not None and cached.engine == eng:
                saved_p = 0
                saved_c = 0
                saved_cost = 0.0
                saved_est = False
                if cached.engine == "ai":
                    if cached.prompt_tokens > 0 or cached.completion_tokens > 0:
                        saved_p = cached.prompt_tokens
                        saved_c = cached.completion_tokens
                    else:
                        est_u = estimate_chat_usage(prompt, norm, cached.translated_text)
                        saved_p = est_u.prompt_tokens
                        saved_c = est_u.completion_tokens
                        saved_est = True
                    saved_cost = calculate_cost(
                        saved_p, saved_c, in_price, out_price, is_local=is_local
                    )
                    self.cache.record_ai_usage(
                        model=cached.model or model,
                        preset=str(ai_cfg.get("preset", "")),
                        prompt_tokens=saved_p,
                        completion_tokens=saved_c,
                        total_tokens=saved_p + saved_c,
                        input_chars=len(norm),
                        output_chars=len(cached.translated_text),
                        cost=saved_cost,
                        currency=currency,
                        kind="translate",
                        estimated=saved_est,
                        from_cache=True,
                    )
                cached_word = WordTranslation.from_json(
                    cached.word_data, raw_text=cached.translated_text
                ) or parse_word_translation(
                    cached.translated_text,
                    source_text=norm,
                    detected_lang=cached.detected_lang,
                    target_lang=resolved_tgt,
                )
                return TranslationResult(
                    source_text=norm,
                    translated_text=cached.translated_text,
                    source_lang=src,
                    target_lang=resolved_tgt,
                    detected_lang=cached.detected_lang,
                    engine=cached.engine,
                    model=cached.model,
                    from_cache=True,
                    elapsed_ms=int((time.monotonic() - t0) * 1000),
                    hit_count=cached.hit_count,
                    prompt_tokens=saved_p,
                    completion_tokens=saved_c,
                    total_tokens=saved_p + saved_c,
                    cost=saved_cost,
                    currency=currency,
                    usage_estimated=saved_est,
                    word_entry=cached_word,
                )

        # 2. Execute translation
        used_engine = eng
        ai_usage: TokenUsage | None = None
        ai_cost = 0.0
        if eng == "ai":
            translated, detected, ai_usage = self.ai.translate_with_usage(
                text=norm,
                source_lang=src,
                target_lang=resolved_tgt,
                base_url=ai_cfg.get("base_url", ""),
                api_key=ai_cfg.get("api_key", ""),
                model=model,
                system_prompt=prompt,
                temperature=float(ai_cfg.get("temperature", 0.2)),
                stream=bool(ai_cfg.get("stream", True)),
                proxy=proxy,
                timeout=max(timeout, 45),
                on_delta=on_delta,
                cancel_event=cancel_event,
            )
            ai_cost = calculate_cost(
                ai_usage.prompt_tokens,
                ai_usage.completion_tokens,
                in_price,
                out_price,
                is_local=is_local,
            )
        else:
            # Free engine with automatic fallback among configured free engines
            fallbacks = list(
                self.config.get("fallback_engines", default=["bing", "google", "mymemory"])
            )
            order = [eng] + [f for f in fallbacks if f != eng and f != "ai"]
            last_err: Exception | None = None
            translated, detected = "", ""
            for candidate in order:
                if cancel_event and cancel_event.is_set():
                    raise TranslationError("已取消翻译")
                try:
                    if candidate == "bing":
                        translated, detected = self.bing.translate(
                            norm, src, resolved_tgt, proxy=proxy, timeout=timeout
                        )
                    elif candidate == "google":
                        translated, detected = self.google.translate(
                            norm, src, resolved_tgt, proxy=proxy, timeout=timeout
                        )
                    elif candidate == "mymemory":
                        translated, detected = self.mymemory.translate(
                            norm, src, resolved_tgt, proxy=proxy, timeout=timeout
                        )
                    else:
                        continue
                    used_engine = candidate
                    last_err = None
                    break
                except Exception as e:
                    last_err = e
                    continue
            if last_err is not None:
                raise TranslationError(f"免费翻译引擎均失败: {last_err}") from last_err

        # 3. Parse structured word entry & store in cache under the actual engine
        word_entry = parse_word_translation(
            translated,
            source_text=norm,
            detected_lang=detected,
            target_lang=resolved_tgt,
        )
        word_data = word_entry.to_json() if word_entry is not None else ""

        if not (cancel_event and cancel_event.is_set()):
            if cache_enabled:
                store_key = (
                    cache_key
                    if used_engine == eng
                    else TranslationCache.make_key(
                        text=norm,
                        source_lang=src,
                        target_lang=resolved_tgt,
                        engine=used_engine,
                        model=model,
                        prompt=prompt,
                    )
                )
                self.cache.put(
                    cache_key=store_key,
                    source_text=norm,
                    translated_text=translated,
                    source_lang=src,
                    target_lang=resolved_tgt,
                    detected_lang=detected,
                    engine=used_engine,
                    model=model,
                    prompt_tokens=ai_usage.prompt_tokens if ai_usage else 0,
                    completion_tokens=ai_usage.completion_tokens if ai_usage else 0,
                    word_data=word_data,
                )
            else:
                self.cache.record_api_call_only()

            if used_engine == "ai" and ai_usage is not None:
                self.cache.record_ai_usage(
                    model=model,
                    preset=str(ai_cfg.get("preset", "")),
                    prompt_tokens=ai_usage.prompt_tokens,
                    completion_tokens=ai_usage.completion_tokens,
                    total_tokens=ai_usage.total_tokens,
                    cached_prompt_tokens=ai_usage.cached_prompt_tokens,
                    input_chars=len(norm),
                    output_chars=len(translated),
                    cost=ai_cost,
                    currency=currency,
                    kind="translate",
                    estimated=ai_usage.estimated,
                    from_cache=False,
                )

        return TranslationResult(
            source_text=norm,
            translated_text=translated,
            source_lang=src,
            target_lang=resolved_tgt,
            detected_lang=detected,
            engine=used_engine,
            model=model,
            from_cache=False,
            elapsed_ms=int((time.monotonic() - t0) * 1000),
            hit_count=0,
            prompt_tokens=ai_usage.prompt_tokens if ai_usage else 0,
            completion_tokens=ai_usage.completion_tokens if ai_usage else 0,
            total_tokens=ai_usage.total_tokens if ai_usage else 0,
            cost=ai_cost if used_engine == "ai" else 0.0,
            currency=currency,
            usage_estimated=ai_usage.estimated if ai_usage else False,
            word_entry=word_entry,
        )
