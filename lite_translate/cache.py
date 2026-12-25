"""Two-tier translation cache (in-memory LRU + SQLite WAL) and TTS disk cache."""

from __future__ import annotations

import csv
import hashlib
import sqlite3
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import get_data_dir
from .lang import normalize_text


@dataclass
class CacheEntry:
    cache_key: str
    source_text: str
    translated_text: str
    source_lang: str
    target_lang: str
    detected_lang: str
    engine: str
    model: str
    hit_count: int
    created_at: float
    last_used_at: float
    prompt_tokens: int = 0
    completion_tokens: int = 0
    word_data: str = ""


@dataclass
class AIUsageEntry:
    id: int
    created_at: float
    kind: str
    preset: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    cached_prompt_tokens: int
    input_chars: int
    output_chars: int
    cost: float
    currency: str
    estimated: bool
    from_cache: bool


class TranslationCache:
    """Thread-safe two-tier cache (hot OrderedDict LRU + SQLite WAL persistence).

    Dramatically cuts API latency and eliminates duplicate AI/API billing.
    """

    def __init__(
        self,
        db_path: Path | None = None,
        memory_lru_size: int = 256,
        max_entries: int = 10000,
        ttl_days: int = 30,
    ) -> None:
        self.db_path = db_path or (get_data_dir() / "cache.db")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.memory_lru_size = max(16, int(memory_lru_size))
        self.max_entries = max(100, int(max_entries))
        self.ttl_days = max(0, int(ttl_days))

        self._lock = threading.RLock()
        self._mem: OrderedDict[str, CacheEntry] = OrderedDict()
        self._conn = sqlite3.connect(
            str(self.db_path),
            check_same_thread=False,
            timeout=10.0,
        )
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute("PRAGMA synchronous=NORMAL;")
        self._conn.execute("PRAGMA temp_store=MEMORY;")
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS translations (
                    cache_key TEXT PRIMARY KEY,
                    source_text TEXT NOT NULL,
                    translated_text TEXT NOT NULL,
                    source_lang TEXT NOT NULL,
                    target_lang TEXT NOT NULL,
                    detected_lang TEXT NOT NULL,
                    engine TEXT NOT NULL,
                    model TEXT NOT NULL,
                    char_count INTEGER NOT NULL DEFAULT 0,
                    hit_count INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL,
                    last_used_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_translations_last_used
                    ON translations(last_used_at);
                CREATE TABLE IF NOT EXISTS stats (
                    key TEXT PRIMARY KEY,
                    value INTEGER NOT NULL DEFAULT 0
                );
                INSERT OR IGNORE INTO stats(key, value) VALUES ('cache_hits', 0);
                INSERT OR IGNORE INTO stats(key, value) VALUES ('api_calls', 0);
                INSERT OR IGNORE INTO stats(key, value) VALUES ('saved_chars', 0);
                INSERT OR IGNORE INTO stats(key, value) VALUES ('ai_cache_hits', 0);
                INSERT OR IGNORE INTO stats(key, value) VALUES ('ai_saved_chars', 0);
                CREATE TABLE IF NOT EXISTS ai_usage_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at REAL NOT NULL,
                    kind TEXT NOT NULL DEFAULT 'translate',
                    preset TEXT NOT NULL DEFAULT '',
                    model TEXT NOT NULL DEFAULT '',
                    prompt_tokens INTEGER NOT NULL DEFAULT 0,
                    completion_tokens INTEGER NOT NULL DEFAULT 0,
                    total_tokens INTEGER NOT NULL DEFAULT 0,
                    cached_prompt_tokens INTEGER NOT NULL DEFAULT 0,
                    input_chars INTEGER NOT NULL DEFAULT 0,
                    output_chars INTEGER NOT NULL DEFAULT 0,
                    cost REAL NOT NULL DEFAULT 0.0,
                    currency TEXT NOT NULL DEFAULT 'CNY',
                    estimated INTEGER NOT NULL DEFAULT 0,
                    from_cache INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_ai_usage_created_at
                    ON ai_usage_logs(created_at);
                CREATE INDEX IF NOT EXISTS idx_ai_usage_model
                    ON ai_usage_logs(model);
                """
            )
            # Safe migration for existing cache.db files
            cols = {
                row[1]
                for row in self._conn.execute("PRAGMA table_info(translations)").fetchall()
            }
            if "prompt_tokens" not in cols:
                self._conn.execute(
                    "ALTER TABLE translations ADD COLUMN prompt_tokens INTEGER NOT NULL DEFAULT 0"
                )
            if "completion_tokens" not in cols:
                self._conn.execute(
                    "ALTER TABLE translations ADD COLUMN completion_tokens INTEGER NOT NULL DEFAULT 0"
                )
            if "word_data" not in cols:
                self._conn.execute(
                    "ALTER TABLE translations ADD COLUMN word_data TEXT NOT NULL DEFAULT ''"
                )
            self._conn.commit()

    def update_limits(
        self, memory_lru_size: int, max_entries: int, ttl_days: int
    ) -> None:
        with self._lock:
            self.memory_lru_size = max(16, int(memory_lru_size))
            self.max_entries = max(100, int(max_entries))
            self.ttl_days = max(0, int(ttl_days))
            while len(self._mem) > self.memory_lru_size:
                self._mem.popitem(last=False)

    @staticmethod
    def make_key(
        text: str,
        source_lang: str,
        target_lang: str,
        engine: str,
        model: str = "",
        prompt: str = "",
    ) -> str:
        norm = normalize_text(text)
        prompt_hash = (
            hashlib.sha256(prompt.strip().encode("utf-8")).hexdigest()[:12]
            if prompt
            else ""
        )
        raw = f"{engine}|{model}|{prompt_hash}|{source_lang}|{target_lang}|{norm}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _is_expired(self, created_at: float, now: float) -> bool:
        if self.ttl_days <= 0:
            return False
        return (now - created_at) > (self.ttl_days * 86400)

    def _inc_stat(self, key: str, delta: int = 1) -> None:
        self._conn.execute(
            "INSERT INTO stats(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = value + excluded.value",
            (key, delta),
        )

    def get(self, cache_key: str) -> CacheEntry | None:
        now = time.time()
        with self._lock:
            entry = self._mem.get(cache_key)
            if entry is not None:
                if self._is_expired(entry.created_at, now):
                    del self._mem[cache_key]
                    self._conn.execute(
                        "DELETE FROM translations WHERE cache_key = ?", (cache_key,)
                    )
                    self._conn.commit()
                    return None
                self._mem.move_to_end(cache_key)
                entry.hit_count += 1
                entry.last_used_at = now
                self._record_hit_db(entry, now)
                return entry

            row = self._conn.execute(
                """
                SELECT cache_key, source_text, translated_text, source_lang,
                       target_lang, detected_lang, engine, model, hit_count,
                       created_at, last_used_at, prompt_tokens, completion_tokens, word_data
                FROM translations
                WHERE cache_key = ?
                """,
                (cache_key,),
            ).fetchone()
            if row is None:
                return None

            entry = CacheEntry(*row)
            if self._is_expired(entry.created_at, now):
                self._conn.execute(
                    "DELETE FROM translations WHERE cache_key = ?", (cache_key,)
                )
                self._conn.commit()
                return None

            entry.hit_count += 1
            entry.last_used_at = now
            self._put_mem(entry)
            self._record_hit_db(entry, now)
            return entry

    def _record_hit_db(self, entry: CacheEntry, now: float) -> None:
        chars = len(entry.source_text)
        self._conn.execute(
            "UPDATE translations SET hit_count = hit_count + 1, last_used_at = ? "
            "WHERE cache_key = ?",
            (now, entry.cache_key),
        )
        self._inc_stat("cache_hits", 1)
        self._inc_stat("saved_chars", chars)
        if entry.engine == "ai":
            self._inc_stat("ai_cache_hits", 1)
            self._inc_stat("ai_saved_chars", chars)
        self._conn.commit()

    def _put_mem(self, entry: CacheEntry) -> None:
        self._mem[entry.cache_key] = entry
        self._mem.move_to_end(entry.cache_key)
        while len(self._mem) > self.memory_lru_size:
            self._mem.popitem(last=False)

    def put(
        self,
        cache_key: str,
        source_text: str,
        translated_text: str,
        source_lang: str,
        target_lang: str,
        detected_lang: str,
        engine: str,
        model: str = "",
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        word_data: str = "",
    ) -> CacheEntry:
        now = time.time()
        norm_src = normalize_text(source_text)
        entry = CacheEntry(
            cache_key=cache_key,
            source_text=norm_src,
            translated_text=translated_text,
            source_lang=source_lang,
            target_lang=target_lang,
            detected_lang=detected_lang,
            engine=engine,
            model=model,
            hit_count=0,
            created_at=now,
            last_used_at=now,
            prompt_tokens=max(0, int(prompt_tokens)),
            completion_tokens=max(0, int(completion_tokens)),
            word_data=str(word_data or ""),
        )
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO translations (
                    cache_key, source_text, translated_text, source_lang,
                    target_lang, detected_lang, engine, model, char_count,
                    hit_count, created_at, last_used_at, prompt_tokens, completion_tokens,
                    word_data
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    translated_text = excluded.translated_text,
                    detected_lang = excluded.detected_lang,
                    created_at = excluded.created_at,
                    last_used_at = excluded.last_used_at,
                    prompt_tokens = excluded.prompt_tokens,
                    completion_tokens = excluded.completion_tokens,
                    word_data = excluded.word_data
                """,
                (
                    entry.cache_key,
                    entry.source_text,
                    entry.translated_text,
                    entry.source_lang,
                    entry.target_lang,
                    entry.detected_lang,
                    entry.engine,
                    entry.model,
                    len(entry.source_text),
                    now,
                    now,
                    entry.prompt_tokens,
                    entry.completion_tokens,
                    entry.word_data,
                ),
            )
            self._inc_stat("api_calls", 1)
            self._evict_if_needed()
            self._conn.commit()
            self._put_mem(entry)
        return entry

    def record_api_call_only(self) -> None:
        with self._lock:
            self._inc_stat("api_calls", 1)
            self._conn.commit()

    def _evict_if_needed(self) -> None:
        row = self._conn.execute("SELECT COUNT(*) FROM translations").fetchone()
        count = row[0] if row else 0
        if count > self.max_entries:
            overflow = count - self.max_entries + max(10, self.max_entries // 20)
            self._conn.execute(
                """
                DELETE FROM translations WHERE cache_key IN (
                    SELECT cache_key FROM translations
                    ORDER BY last_used_at ASC
                    LIMIT ?
                )
                """,
                (overflow,),
            )

    def get_stats(self) -> dict[str, Any]:
        with self._lock:
            total_entries = (
                self._conn.execute("SELECT COUNT(*) FROM translations").fetchone()[0]
            )
            stats_rows = self._conn.execute("SELECT key, value FROM stats").fetchall()
            stats = {k: v for k, v in stats_rows}
            db_size_kb = (
                round(self.db_path.stat().st_size / 1024, 1)
                if self.db_path.exists()
                else 0.0
            )
            hits = stats.get("cache_hits", 0)
            calls = stats.get("api_calls", 0)
            total_req = hits + calls
            hit_rate = round((hits / total_req) * 100, 1) if total_req > 0 else 0.0
            return {
                "entries": total_entries,
                "memory_entries": len(self._mem),
                "cache_hits": hits,
                "api_calls": calls,
                "hit_rate": hit_rate,
                "saved_chars": stats.get("saved_chars", 0),
                "ai_cache_hits": stats.get("ai_cache_hits", 0),
                "ai_saved_chars": stats.get("ai_saved_chars", 0),
                "db_size_kb": db_size_kb,
            }

    def list_recent(self, limit: int = 50, query: str = "") -> list[CacheEntry]:
        with self._lock:
            if query.strip():
                like = f"%{query.strip()}%"
                rows = self._conn.execute(
                    """
                    SELECT cache_key, source_text, translated_text, source_lang,
                           target_lang, detected_lang, engine, model, hit_count,
                           created_at, last_used_at, prompt_tokens, completion_tokens, word_data
                    FROM translations
                    WHERE source_text LIKE ? OR translated_text LIKE ?
                    ORDER BY last_used_at DESC
                    LIMIT ?
                    """,
                    (like, like, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT cache_key, source_text, translated_text, source_lang,
                           target_lang, detected_lang, engine, model, hit_count,
                           created_at, last_used_at, prompt_tokens, completion_tokens, word_data
                    FROM translations
                    ORDER BY last_used_at DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
            return [CacheEntry(*r) for r in rows]

    # ---------- AI Usage & Cost Statistics ----------

    def record_ai_usage(
        self,
        *,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        cost: float,
        currency: str = "CNY",
        kind: str = "translate",
        preset: str = "",
        total_tokens: int | None = None,
        cached_prompt_tokens: int = 0,
        input_chars: int = 0,
        output_chars: int = 0,
        estimated: bool = False,
        from_cache: bool = False,
        created_at: float | None = None,
    ) -> None:
        ts = time.time() if created_at is None else float(created_at)
        p_tok = max(0, int(prompt_tokens))
        c_tok = max(0, int(completion_tokens))
        t_tok = max(p_tok + c_tok, int(total_tokens or 0))
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO ai_usage_logs (
                    created_at, kind, preset, model,
                    prompt_tokens, completion_tokens, total_tokens, cached_prompt_tokens,
                    input_chars, output_chars, cost, currency, estimated, from_cache
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ts,
                    kind,
                    preset or "",
                    model or "(未命名模型)",
                    p_tok,
                    c_tok,
                    t_tok,
                    max(0, int(cached_prompt_tokens)),
                    max(0, int(input_chars)),
                    max(0, int(output_chars)),
                    max(0.0, float(cost)),
                    (currency or "CNY").upper(),
                    1 if estimated else 0,
                    1 if from_cache else 0,
                ),
            )
            self._conn.commit()

    def _aggregate_ai_bucket(
        self, *, since_ts: float | None = None, from_cache: int = 0
    ) -> dict[str, Any]:
        where = ["from_cache = ?"]
        params: list[Any] = [from_cache]
        if since_ts is not None:
            where.append("created_at >= ?")
            params.append(since_ts)
        clause = " AND ".join(where)

        row = self._conn.execute(
            f"""
            SELECT COUNT(*),
                   COALESCE(SUM(prompt_tokens), 0),
                   COALESCE(SUM(completion_tokens), 0),
                   COALESCE(SUM(total_tokens), 0),
                   COALESCE(SUM(input_chars), 0),
                   COALESCE(SUM(output_chars), 0)
            FROM ai_usage_logs
            WHERE {clause}
            """,
            params,
        ).fetchone()
        cur_rows = self._conn.execute(
            f"""
            SELECT currency, COALESCE(SUM(cost), 0.0)
            FROM ai_usage_logs
            WHERE {clause}
            GROUP BY currency
            """,
            params,
        ).fetchall()
        costs = {str(cur or "CNY").upper(): float(val or 0.0) for cur, val in cur_rows}
        return {
            "calls": int(row[0] or 0),
            "prompt_tokens": int(row[1] or 0),
            "completion_tokens": int(row[2] or 0),
            "total_tokens": int(row[3] or 0),
            "input_chars": int(row[4] or 0),
            "output_chars": int(row[5] or 0),
            "costs": costs,
        }

    def get_ai_cost_summary(self) -> dict[str, Any]:
        """Return today, this-month, all-time AI spend and total cache savings."""
        now_dt = datetime.now()
        today_ts = now_dt.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        month_ts = now_dt.replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp()
        with self._lock:
            return {
                "today": self._aggregate_ai_bucket(since_ts=today_ts, from_cache=0),
                "month": self._aggregate_ai_bucket(since_ts=month_ts, from_cache=0),
                "total": self._aggregate_ai_bucket(since_ts=None, from_cache=0),
                "saved": self._aggregate_ai_bucket(since_ts=None, from_cache=1),
                "saved_today": self._aggregate_ai_bucket(since_ts=today_ts, from_cache=1),
                "saved_month": self._aggregate_ai_bucket(since_ts=month_ts, from_cache=1),
            }

    def get_ai_usage_by_model(self, since_ts: float | None = None) -> list[dict[str, Any]]:
        """Aggregate AI calls, tokens, spend, and cache savings grouped by model."""
        where = "WHERE created_at >= ?" if since_ts is not None else ""
        params = [since_ts] if since_ts is not None else []
        with self._lock:
            rows = self._conn.execute(
                f"""
                SELECT model,
                       currency,
                       from_cache,
                       COUNT(*),
                       COALESCE(SUM(prompt_tokens), 0),
                       COALESCE(SUM(completion_tokens), 0),
                       COALESCE(SUM(total_tokens), 0),
                       COALESCE(SUM(cost), 0.0)
                FROM ai_usage_logs
                {where}
                GROUP BY model, currency, from_cache
                """,
                params,
            ).fetchall()

        by_model: dict[str, dict[str, Any]] = {}
        for model, currency, from_cache, cnt, p_tok, c_tok, t_tok, cost in rows:
            key = str(model or "(未命名模型)")
            item = by_model.setdefault(
                key,
                {
                    "model": key,
                    "calls": 0,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                    "costs": {},
                    "cache_hits": 0,
                    "saved_tokens": 0,
                    "saved_costs": {},
                },
            )
            cur = str(currency or "CNY").upper()
            if from_cache:
                item["cache_hits"] += int(cnt or 0)
                item["saved_tokens"] += int(t_tok or 0)
                item["saved_costs"][cur] = item["saved_costs"].get(cur, 0.0) + float(cost or 0.0)
            else:
                item["calls"] += int(cnt or 0)
                item["prompt_tokens"] += int(p_tok or 0)
                item["completion_tokens"] += int(c_tok or 0)
                item["total_tokens"] += int(t_tok or 0)
                item["costs"][cur] = item["costs"].get(cur, 0.0) + float(cost or 0.0)

        result = list(by_model.values())
        result.sort(
            key=lambda x: (
                sum(x["costs"].values()),
                x["calls"],
                x["cache_hits"],
            ),
            reverse=True,
        )
        return result

    def get_ai_usage_by_day(self, since_ts: float | None = None) -> list[dict[str, Any]]:
        """Aggregate AI calls, tokens, spend, and cache savings grouped by local date."""
        where = "WHERE created_at >= ?" if since_ts is not None else ""
        params = [since_ts] if since_ts is not None else []
        with self._lock:
            rows = self._conn.execute(
                f"""
                SELECT strftime('%Y-%m-%d', created_at, 'unixepoch', 'localtime') AS day,
                       currency,
                       from_cache,
                       COUNT(*),
                       COALESCE(SUM(prompt_tokens), 0),
                       COALESCE(SUM(completion_tokens), 0),
                       COALESCE(SUM(total_tokens), 0),
                       COALESCE(SUM(cost), 0.0)
                FROM ai_usage_logs
                {where}
                GROUP BY day, currency, from_cache
                ORDER BY day DESC
                """,
                params,
            ).fetchall()

        by_day: dict[str, dict[str, Any]] = {}
        for day, currency, from_cache, cnt, p_tok, c_tok, t_tok, cost in rows:
            dkey = str(day or "")
            item = by_day.setdefault(
                dkey,
                {
                    "day": dkey,
                    "calls": 0,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                    "costs": {},
                    "cache_hits": 0,
                    "saved_costs": {},
                },
            )
            cur = str(currency or "CNY").upper()
            if from_cache:
                item["cache_hits"] += int(cnt or 0)
                item["saved_costs"][cur] = item["saved_costs"].get(cur, 0.0) + float(cost or 0.0)
            else:
                item["calls"] += int(cnt or 0)
                item["prompt_tokens"] += int(p_tok or 0)
                item["completion_tokens"] += int(c_tok or 0)
                item["total_tokens"] += int(t_tok or 0)
                item["costs"][cur] = item["costs"].get(cur, 0.0) + float(cost or 0.0)

        result = list(by_day.values())
        result.sort(key=lambda x: x["day"], reverse=True)
        return result

    def list_ai_usage_logs(
        self, limit: int = 100, since_ts: float | None = None
    ) -> list[AIUsageEntry]:
        where = "WHERE created_at >= ?" if since_ts is not None else ""
        params: list[Any] = [since_ts] if since_ts is not None else []
        params.append(max(1, int(limit)))
        with self._lock:
            rows = self._conn.execute(
                f"""
                SELECT id, created_at, kind, preset, model,
                       prompt_tokens, completion_tokens, total_tokens, cached_prompt_tokens,
                       input_chars, output_chars, cost, currency, estimated, from_cache
                FROM ai_usage_logs
                {where}
                ORDER BY created_at DESC, id DESC
                LIMIT ?
                """,
                params,
            ).fetchall()
        return [
            AIUsageEntry(
                id=int(r[0]),
                created_at=float(r[1]),
                kind=str(r[2]),
                preset=str(r[3]),
                model=str(r[4]),
                prompt_tokens=int(r[5]),
                completion_tokens=int(r[6]),
                total_tokens=int(r[7]),
                cached_prompt_tokens=int(r[8]),
                input_chars=int(r[9]),
                output_chars=int(r[10]),
                cost=float(r[11]),
                currency=str(r[12]),
                estimated=bool(r[13]),
                from_cache=bool(r[14]),
            )
            for r in rows
        ]

    def export_ai_usage_csv(self, path: Path) -> int:
        """Export all AI usage records to a UTF-8 BOM CSV file (Excel-friendly)."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, created_at, kind, preset, model,
                       prompt_tokens, completion_tokens, total_tokens, cached_prompt_tokens,
                       input_chars, output_chars, cost, currency, estimated, from_cache
                FROM ai_usage_logs
                ORDER BY created_at DESC, id DESC
                """
            ).fetchall()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(
                [
                    "ID",
                    "时间",
                    "类型",
                    "服务商预设",
                    "模型",
                    "输入Token",
                    "输出Token",
                    "总Token",
                    "缓存命中Token",
                    "输入字符数",
                    "输出字符数",
                    "费用",
                    "币种",
                    "计费来源",
                ]
            )
            for r in rows:
                ts_str = datetime.fromtimestamp(float(r[1])).strftime("%Y-%m-%d %H:%M:%S")
                kind_lbl = "AI 视觉 OCR" if r[2] == "ocr" else "AI 翻译"
                if r[14]:
                    src_lbl = "本地缓存节省"
                elif r[13]:
                    src_lbl = "估算Token"
                else:
                    src_lbl = "API精确Token"
                writer.writerow(
                    [
                        r[0],
                        ts_str,
                        kind_lbl,
                        r[3],
                        r[4],
                        r[5],
                        r[6],
                        r[7],
                        r[8],
                        r[9],
                        r[10],
                        f"{float(r[11]):.8f}",
                        r[12],
                        src_lbl,
                    ]
                )
        return len(rows)

    def clear_ai_usage(self) -> None:
        """Delete all AI usage and cost ledger records."""
        with self._lock:
            self._conn.execute("DELETE FROM ai_usage_logs")
            self._conn.commit()

    def delete_entry(self, cache_key: str) -> None:
        with self._lock:
            self._mem.pop(cache_key, None)
            self._conn.execute(
                "DELETE FROM translations WHERE cache_key = ?", (cache_key,)
            )
            self._conn.commit()

    def clear_all(self, reset_stats: bool = False) -> None:
        with self._lock:
            self._mem.clear()
            self._conn.execute("DELETE FROM translations")
            if reset_stats:
                self._conn.execute("UPDATE stats SET value = 0")
            self._conn.commit()
            self._conn.execute("VACUUM")

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass


class AudioDiskCache:
    """Simple LRU disk cache for TTS audio files."""

    def __init__(self, cache_dir: Path | None = None, max_mb: int = 50) -> None:
        self.cache_dir = cache_dir or (get_data_dir() / "tts_cache")
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.max_bytes = max(5, int(max_mb)) * 1024 * 1024
        self._lock = threading.Lock()

    def set_max_mb(self, max_mb: int) -> None:
        self.max_bytes = max(5, int(max_mb)) * 1024 * 1024

    def get_path(self, key_material: str, ext: str = ".mp3") -> Path:
        digest = hashlib.sha256(key_material.encode("utf-8")).hexdigest()[:32]
        return self.cache_dir / f"{digest}{ext}"

    def touch(self, path: Path) -> None:
        try:
            now = time.time()
            path.touch(exist_ok=True)
            import os

            os.utime(path, (now, now))
        except Exception:
            pass

    def prune(self) -> None:
        with self._lock:
            files = []
            total = 0
            for p in self.cache_dir.iterdir():
                if p.is_file():
                    try:
                        st = p.stat()
                        total += st.st_size
                        files.append((st.st_mtime, st.st_size, p))
                    except OSError:
                        pass
            if total <= self.max_bytes:
                return
            files.sort(key=lambda x: x[0])  # oldest first
            target = int(self.max_bytes * 0.8)
            for _, size, p in files:
                if total <= target:
                    break
                try:
                    p.unlink()
                    total -= size
                except OSError:
                    pass

    def clear(self) -> int:
        removed = 0
        with self._lock:
            for p in self.cache_dir.iterdir():
                if p.is_file():
                    try:
                        p.unlink()
                        removed += 1
                    except OSError:
                        pass
        return removed

    def size_mb(self) -> float:
        total = 0
        for p in self.cache_dir.iterdir():
            if p.is_file():
                try:
                    total += p.stat().st_size
                except OSError:
                    pass
        return round(total / (1024 * 1024), 2)
