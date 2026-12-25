"""Token usage estimation, model pricing helpers, and cost formatting for AI translation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping


@dataclass
class TokenUsage:
    """Token counts from an OpenAI-compatible API response (or local estimate)."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cached_prompt_tokens: int = 0
    estimated: bool = False

    def __post_init__(self) -> None:
        self.prompt_tokens = max(0, int(self.prompt_tokens))
        self.completion_tokens = max(0, int(self.completion_tokens))
        self.cached_prompt_tokens = max(
            0, min(self.prompt_tokens, int(self.cached_prompt_tokens))
        )
        if self.total_tokens <= 0:
            self.total_tokens = self.prompt_tokens + self.completion_tokens
        else:
            self.total_tokens = max(
                int(self.total_tokens), self.prompt_tokens + self.completion_tokens
            )


CURRENCY_SYMBOLS: dict[str, str] = {
    "CNY": "¥",
    "USD": "$",
}


def currency_symbol(currency: str) -> str:
    return CURRENCY_SYMBOLS.get((currency or "CNY").upper(), "¥")


def estimate_text_tokens(text: str) -> int:
    """Lightweight, zero-dependency token count estimator for mixed CJK/Latin text."""
    if not text:
        return 0
    cjk_chars = 0
    other_chars = 0
    for ch in text:
        code = ord(ch)
        if (
            0x4E00 <= code <= 0x9FFF
            or 0x3400 <= code <= 0x4DBF
            or 0x3000 <= code <= 0x303F
            or 0x3040 <= code <= 0x30FF
            or 0xAC00 <= code <= 0xD7AF
            or 0xFF00 <= code <= 0xFFEF
        ):
            cjk_chars += 1
        else:
            other_chars += 1
    est = int(round(cjk_chars * 1.25 + other_chars * 0.28))
    return max(1, est)


def estimate_chat_usage(system_prompt: str, user_text: str, output_text: str) -> TokenUsage:
    """Estimate prompt & completion tokens when an API omits the usage object."""
    prompt_tokens = estimate_text_tokens(system_prompt) + estimate_text_tokens(user_text) + 12
    completion_tokens = estimate_text_tokens(output_text)
    return TokenUsage(
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=prompt_tokens + completion_tokens,
        estimated=True,
    )


def parse_api_usage(raw_usage: Mapping | None) -> TokenUsage | None:
    """Parse standard OpenAI / DeepSeek / Qwen usage JSON into TokenUsage."""
    if not isinstance(raw_usage, Mapping):
        return None
    prompt = raw_usage.get("prompt_tokens")
    if prompt is None:
        prompt = raw_usage.get("input_tokens")
    completion = raw_usage.get("completion_tokens")
    if completion is None:
        completion = raw_usage.get("output_tokens")
    total = raw_usage.get("total_tokens")

    if prompt is None and completion is None and total is None:
        return None

    try:
        p_val = int(prompt or 0)
        c_val = int(completion or 0)
        t_val = int(total or (p_val + c_val))
    except (TypeError, ValueError):
        return None

    if p_val <= 0 and c_val <= 0 and t_val <= 0:
        return None

    cached = 0
    if "prompt_cache_hit_tokens" in raw_usage:
        try:
            cached = int(raw_usage.get("prompt_cache_hit_tokens") or 0)
        except (TypeError, ValueError):
            cached = 0
    else:
        details = raw_usage.get("prompt_tokens_details")
        if isinstance(details, Mapping):
            try:
                cached = int(details.get("cached_tokens") or 0)
            except (TypeError, ValueError):
                cached = 0

    return TokenUsage(
        prompt_tokens=p_val,
        completion_tokens=c_val,
        total_tokens=t_val,
        cached_prompt_tokens=cached,
        estimated=False,
    )


def calculate_cost(
    prompt_tokens: int,
    completion_tokens: int,
    input_per_1m: float,
    output_per_1m: float,
    is_local: bool = False,
) -> float:
    """Calculate total cost from token counts and per-1M-token pricing."""
    if is_local:
        return 0.0
    in_price = max(0.0, float(input_per_1m or 0.0))
    out_price = max(0.0, float(output_per_1m or 0.0))
    cost = (max(0, int(prompt_tokens)) * in_price + max(0, int(completion_tokens)) * out_price) / 1_000_000.0
    return round(cost, 8)


def format_cost(amount: float, currency: str = "CNY") -> str:
    """Format a monetary amount with clean adaptive precision."""
    sym = currency_symbol(currency)
    val = max(0.0, float(amount or 0.0))
    if val == 0.0:
        return f"{sym}0.00"
    if val < 0.0001:
        return f"{sym}{val:.6f}"
    if val < 0.01:
        return f"{sym}{val:.4f}"
    if val < 1.0:
        return f"{sym}{val:.3f}"
    return f"{sym}{val:.2f}"


def format_cost_map(costs: Mapping[str, float], default_currency: str = "CNY") -> str:
    """Format multi-currency cost totals cleanly (e.g. '¥0.0123' or '¥0.012 + $0.004')."""
    nonzero = [
        (cur.upper(), float(val))
        for cur, val in costs.items()
        if float(val or 0.0) > 0.0
    ]
    if not nonzero:
        return format_cost(0.0, default_currency)
    order = {"CNY": 0, "USD": 1}
    nonzero.sort(key=lambda item: (order.get(item[0], 99), item[0]))
    return " + ".join(format_cost(val, cur) for cur, val in nonzero)


def format_tokens(count: int) -> str:
    """Format token count compactly for display."""
    n = max(0, int(count or 0))
    if n >= 1_000_000:
        return f"{n / 1_000_000:.2f}M"
    if n >= 10_000:
        return f"{n / 1_000:.1f}k"
    return f"{n:,}"
