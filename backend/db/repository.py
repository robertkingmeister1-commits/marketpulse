"""Clean Repository Layer with SQLite persistence + optional Supabase Cloud dual-sync."""

import json
import sqlite3
import threading
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from backend.config import settings
from backend.db.schema import SCHEMA_SQL, SEED_MARKETS


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class DatabaseRepository:
    """Thread-safe repository managing all 14 database tables + optional Supabase sync."""

    CORE_TABLES = (
        "markets",
        "market_ticks",
        "news_raw",
        "news_ai_analysis",
        "market_metrics_latest",
        "ai_summaries",
        "system_runs",
    )

    ALL_TABLES = CORE_TABLES + (
        "users",
        "watchlists",
        "price_alerts",
        "paper_accounts",
        "paper_positions",
        "paper_trades",
        "provider_configs",
    )

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = db_path or settings.db_path
        self._lock = threading.RLock()
        self.sync_stats: Dict[str, Any] = {
            "success_count": 0,
            "failure_count": 0,
            "last_error": "",
            "last_synced_at": "",
        }
        self._init_db()
        self._load_provider_overrides()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=20.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_db(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(SCHEMA_SQL)
                # Non-destructive column migrations for existing SQLite databases
                existing_user_cols = {r["name"] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
                if "role" not in existing_user_cols:
                    conn.execute("ALTER TABLE users ADD COLUMN role TEXT DEFAULT 'user'")
                existing_mm_cols = {r["name"] for r in conn.execute("PRAGMA table_info(market_metrics_latest)").fetchall()}
                if "market_state" not in existing_mm_cols:
                    conn.execute("ALTER TABLE market_metrics_latest ADD COLUMN market_state TEXT DEFAULT 'CLOSED'")
                if "quote_timestamp" not in existing_mm_cols:
                    conn.execute("ALTER TABLE market_metrics_latest ADD COLUMN quote_timestamp TEXT DEFAULT ''")
                if "data_source" not in existing_mm_cols:
                    conn.execute("ALTER TABLE market_metrics_latest ADD COLUMN data_source TEXT DEFAULT 'Yahoo Finance (Dev/Research)'")

                now = utc_now_iso()
                for row in SEED_MARKETS:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO markets
                        (id, symbol, name, display_name, exchange, asset_type, currency, sector, is_active, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                        """,
                        (*row, now),
                    )
                conn.commit()
            finally:
                conn.close()

    def _load_provider_overrides(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT key, value FROM provider_configs").fetchall()
                overrides = {r["key"]: settings.decrypt_value(r["value"]) for r in rows}
                if overrides:
                    settings.apply_overrides(overrides)
            finally:
                conn.close()

    # ------------------------------------------------------------------
    # Optional Supabase Cloud Dual-Sync (PostgREST upsert with retry & telemetry)
    # ------------------------------------------------------------------
    def _supabase_upsert_async(self, table: str, records: List[Dict[str, Any]], on_conflict: str = "id") -> None:
        sb_url = settings.get_provider("SUPABASE_URL").rstrip("/")
        sb_key = settings.get_provider("SUPABASE_SERVICE_ROLE_KEY")
        if not sb_url or not sb_key or not records:
            return

        def _worker() -> None:
            import time
            endpoint = f"{sb_url}/rest/v1/{table}?on_conflict={on_conflict}"
            payload = json.dumps(records, ensure_ascii=False).encode("utf-8")
            headers = {
                "Content-Type": "application/json",
                "apikey": sb_key,
                "Prefer": "resolution=merge-duplicates,return=minimal",
            }
            if sb_key.startswith("eyJ"):
                headers["Authorization"] = f"Bearer {sb_key}"
            last_exc = ""
            for attempt in range(3):
                try:
                    req = urllib.request.Request(endpoint, data=payload, method="POST", headers=headers)
                    urllib.request.urlopen(req, timeout=10)
                    self.sync_stats["success_count"] += 1
                    self.sync_stats["last_synced_at"] = utc_now_iso()
                    self.sync_stats["last_error"] = ""
                    return
                except Exception as exc:
                    last_exc = f"{table}: {exc}"
                    time.sleep(0.5 * (attempt + 1))
            self.sync_stats["failure_count"] += 1
            self.sync_stats["last_error"] = last_exc

        threading.Thread(target=_worker, daemon=True).start()

    def test_supabase_connection(self) -> Dict[str, Any]:
        sb_url = settings.get_provider("SUPABASE_URL").rstrip("/")
        sb_srv = settings.get_provider("SUPABASE_SERVICE_ROLE_KEY")
        sb_pub = settings.get_provider("SUPABASE_PUBLISHABLE_KEY")
        active_key = sb_srv or sb_pub
        if not sb_url or not active_key:
            return {"connected": False, "mode": "local_sqlite", "message": "未配置 Supabase，当前使用本地 SQLite 持久化数据库"}
        try:
            headers = {"apikey": active_key}
            if active_key.startswith("eyJ"):
                headers["Authorization"] = f"Bearer {active_key}"
            req = urllib.request.Request(
                f"{sb_url}/rest/v1/markets?select=id&limit=1",
                headers=headers,
            )
            with urllib.request.urlopen(req, timeout=6) as resp:
                if resp.status == 200:
                    if sb_srv:
                        return {
                            "connected": True,
                            "mode": "hybrid_supabase_sync",
                            "message": f"Supabase 云端已连接 ({sb_url})，已启用实时双写同步",
                        }
                    return {
                        "connected": True,
                        "mode": "supabase_cloud_connected",
                        "message": f"Supabase 云端已连接 ({sb_url})，已验证只读访问；填入 Secret/Service Role Key 可开启后端自动双写",
                    }
                return {"connected": False, "mode": "local_sqlite_fallback", "message": f"Supabase HTTP {resp.status}"}
        except Exception as exc:
            return {"connected": False, "mode": "local_sqlite_fallback", "message": f"Supabase 连接失败 ({exc})，已自动降级为本地 SQLite"}

    # ------------------------------------------------------------------
    # Provider Configs
    # ------------------------------------------------------------------
    def save_provider_configs(self, updates: Dict[str, str]) -> None:
        now = utc_now_iso()
        with self._lock:
            conn = self._connect()
            try:
                for k, v in updates.items():
                    if k in settings.PROVIDER_KEYS:
                        val = str(v).strip()
                        stored_val = settings.encrypt_value(val) if ("KEY" in k and val) else val
                        conn.execute(
                            """
                            INSERT INTO provider_configs (key, value, updated_at)
                            VALUES (?, ?, ?)
                            ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
                            """,
                            (k, stored_val, now),
                        )
                conn.commit()
            finally:
                conn.close()
        settings.apply_overrides(updates)

    # ------------------------------------------------------------------
    # Table 1: markets
    # ------------------------------------------------------------------
    def get_active_markets(self) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT m.*, mm.index_price, mm.prev_close, mm.change_amount, mm.change_percent,
                           mm.day_high, mm.day_low, mm.volume, mm.sentiment_label, mm.sentiment_score,
                           mm.confidence_score, mm.rsi_14, mm.ma_5, mm.ma_20, mm.volatility_pct,
                           mm.trade_signal, mm.risk_level, mm.news_count, mm.bullish_count,
                           mm.bearish_count, mm.neutral_count, mm.market_state, mm.quote_timestamp,
                           mm.data_source, mm.updated_at AS metrics_updated_at
                    FROM markets m
                    LEFT JOIN market_metrics_latest mm ON mm.market_id = m.id
                    WHERE m.is_active = 1
                    ORDER BY CASE m.id
                        WHEN 'mkt_nvda' THEN 1
                        WHEN 'mkt_gspc' THEN 2
                        WHEN 'mkt_ixic' THEN 3
                        WHEN 'mkt_aapl' THEN 4
                        WHEN 'mkt_tsla' THEN 5
                        WHEN 'mkt_msft' THEN 6
                        WHEN 'mkt_btc'  THEN 7
                        WHEN 'mkt_0700' THEN 8
                        ELSE 99
                    END, m.created_at ASC
                    """
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def get_market_by_id(self, market_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM markets WHERE id = ?", (market_id,)).fetchone()
                return dict(row) if row else None
            finally:
                conn.close()

    def get_market_by_symbol(self, symbol: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM markets WHERE UPPER(symbol) = UPPER(?)", (symbol.strip(),)).fetchone()
                return dict(row) if row else None
            finally:
                conn.close()

    def create_market(
        self,
        symbol: str,
        name: str,
        display_name: str,
        exchange: str = "NASDAQ",
        asset_type: str = "STOCK",
        currency: str = "USD",
        sector: str = "Equities",
    ) -> Dict[str, Any]:
        existing = self.get_market_by_symbol(symbol)
        if existing:
            with self._lock:
                conn = self._connect()
                try:
                    conn.execute("UPDATE markets SET is_active = 1 WHERE id = ?", (existing["id"],))
                    conn.commit()
                finally:
                    conn.close()
            existing["is_active"] = 1
            return existing

        clean_sym = symbol.upper().strip()
        slug = "".join(ch.lower() if ch.isalnum() else "_" for ch in clean_sym).strip("_")
        market_id = f"mkt_{slug}_{uuid.uuid4().hex[:4]}"
        now = utc_now_iso()
        record = {
            "id": market_id,
            "symbol": clean_sym,
            "name": name,
            "display_name": display_name,
            "exchange": exchange,
            "asset_type": asset_type,
            "currency": currency,
            "sector": sector,
            "is_active": 1,
            "created_at": now,
        }
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO markets (id, symbol, name, display_name, exchange, asset_type, currency, sector, is_active, created_at)
                    VALUES (:id, :symbol, :name, :display_name, :exchange, :asset_type, :currency, :sector, :is_active, :created_at)
                    """,
                    record,
                )
                conn.commit()
            finally:
                conn.close()

        sb_rec = dict(record, is_active=True)
        self._supabase_upsert_async("markets", [sb_rec], on_conflict="id")
        return record

    # ------------------------------------------------------------------
    # Table 2: market_ticks
    # ------------------------------------------------------------------
    def upsert_market_ticks(self, market_id: str, timeframe: str, ticks: List[Dict[str, Any]]) -> int:
        if not ticks:
            return 0
        with self._lock:
            conn = self._connect()
            try:
                conn.executemany(
                    """
                    INSERT INTO market_ticks
                    (market_id, price, open_price, high_price, low_price, prev_close,
                     change_amount, change_percent, volume, timeframe, captured_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(market_id, timeframe, captured_at) DO UPDATE SET
                        price=excluded.price,
                        open_price=excluded.open_price,
                        high_price=excluded.high_price,
                        low_price=excluded.low_price,
                        volume=excluded.volume
                    """,
                    [
                        (
                            market_id,
                            t["price"],
                            t.get("open_price", t["price"]),
                            t.get("high_price", t["price"]),
                            t.get("low_price", t["price"]),
                            t.get("prev_close", t["price"]),
                            t.get("change_amount", 0.0),
                            t.get("change_percent", 0.0),
                            int(t.get("volume", 0) or 0),
                            timeframe,
                            t["captured_at"],
                        )
                        for t in ticks
                    ],
                )
                conn.commit()
            finally:
                conn.close()
        # Sync recent ticks batch to Supabase when service key is configured
        sb_ticks = [
            {
                "market_id": market_id,
                "price": t["price"],
                "open_price": t.get("open_price", t["price"]),
                "high_price": t.get("high_price", t["price"]),
                "low_price": t.get("low_price", t["price"]),
                "prev_close": t.get("prev_close", t["price"]),
                "change_amount": t.get("change_amount", 0.0),
                "change_percent": t.get("change_percent", 0.0),
                "volume": int(t.get("volume", 0) or 0),
                "timeframe": timeframe,
                "captured_at": t["captured_at"],
            }
            for t in ticks[-40:]
        ]
        self._supabase_upsert_async("market_ticks", sb_ticks, on_conflict="market_id,timeframe,captured_at")
        return len(ticks)

    def get_market_ticks(self, market_id: str, timeframe: str = "5d", limit: int = 160) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT price, open_price, high_price, low_price, prev_close,
                           change_amount, change_percent, volume, timeframe, captured_at
                    FROM market_ticks
                    WHERE market_id = ? AND timeframe = ?
                    ORDER BY captured_at DESC
                    LIMIT ?
                    """,
                    (market_id, timeframe, limit),
                ).fetchall()
                return [dict(r) for r in reversed(rows)]
            finally:
                conn.close()

    # ------------------------------------------------------------------
    # Table 3: news_raw
    # ------------------------------------------------------------------
    def upsert_news_raw(self, market_id: str, articles: List[Dict[str, Any]]) -> int:
        if not articles:
            return 0
        now = utc_now_iso()
        inserted = 0
        sb_batch: List[Dict[str, Any]] = []
        with self._lock:
            conn = self._connect()
            try:
                for art in articles:
                    news_id = art.get("id") or f"news_{uuid.uuid4().hex[:12]}"
                    cur = conn.execute(
                        """
                        INSERT OR IGNORE INTO news_raw
                        (id, market_id, title, summary, source, url, published_at, fetched_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            news_id,
                            market_id,
                            art["title"],
                            art.get("summary", ""),
                            art.get("source", "Financial Feed"),
                            art["url"],
                            art.get("published_at", now),
                            now,
                        ),
                    )
                    if cur.rowcount > 0:
                        inserted += 1
                        sb_batch.append(
                            {
                                "id": news_id,
                                "market_id": market_id,
                                "title": art["title"],
                                "summary": art.get("summary", ""),
                                "source": art.get("source", "Financial Feed"),
                                "url": art["url"],
                                "published_at": art.get("published_at", now),
                                "fetched_at": now,
                            }
                        )
                conn.commit()
            finally:
                conn.close()
        if sb_batch:
            self._supabase_upsert_async("news_raw", sb_batch, on_conflict="id")
        return inserted

    def get_news_for_market(self, market_id: str, limit: int = 20) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT n.id, n.market_id, n.title, n.summary, n.source, n.url,
                           n.published_at, n.fetched_at,
                           a.sentiment_label, a.sentiment_score, a.confidence,
                           a.impact_level, a.ai_reasoning, a.key_topics, a.model_used, a.analyzed_at
                    FROM news_raw n
                    LEFT JOIN news_ai_analysis a ON a.news_id = n.id
                    WHERE n.market_id = ?
                    ORDER BY n.published_at DESC
                    LIMIT ?
                    """,
                    (market_id, limit),
                ).fetchall()
                result = []
                for r in rows:
                    item = dict(r)
                    try:
                        item["key_topics"] = json.loads(item["key_topics"]) if item.get("key_topics") else []
                    except Exception:
                        item["key_topics"] = []
                    result.append(item)
                return result
            finally:
                conn.close()

    def get_unanalyzed_news(self, market_id: Optional[str] = None, force_all: bool = False) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                if force_all:
                    if market_id:
                        rows = conn.execute(
                            "SELECT * FROM news_raw WHERE market_id = ? ORDER BY published_at DESC LIMIT 25",
                            (market_id,),
                        ).fetchall()
                    else:
                        rows = conn.execute(
                            "SELECT * FROM news_raw ORDER BY published_at DESC LIMIT 120"
                        ).fetchall()
                else:
                    if market_id:
                        rows = conn.execute(
                            """
                            SELECT n.* FROM news_raw n
                            LEFT JOIN news_ai_analysis a ON a.news_id = n.id
                            WHERE n.market_id = ? AND a.id IS NULL
                            ORDER BY n.published_at DESC LIMIT 25
                            """,
                            (market_id,),
                        ).fetchall()
                    else:
                        rows = conn.execute(
                            """
                            SELECT n.* FROM news_raw n
                            LEFT JOIN news_ai_analysis a ON a.news_id = n.id
                            WHERE a.id IS NULL
                            ORDER BY n.published_at DESC LIMIT 120
                            """
                        ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    # ------------------------------------------------------------------
    # Table 4: news_ai_analysis
    # ------------------------------------------------------------------
    def upsert_news_analysis(self, record: Dict[str, Any]) -> None:
        now = utc_now_iso()
        rec_id = record.get("id") or f"ana_{uuid.uuid4().hex[:12]}"
        topics_str = json.dumps(record.get("key_topics", []), ensure_ascii=False)
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO news_ai_analysis
                    (id, news_id, market_id, sentiment_label, sentiment_score, confidence,
                     impact_level, ai_reasoning, key_topics, model_used, analyzed_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(news_id) DO UPDATE SET
                        sentiment_label=excluded.sentiment_label,
                        sentiment_score=excluded.sentiment_score,
                        confidence=excluded.confidence,
                        impact_level=excluded.impact_level,
                        ai_reasoning=excluded.ai_reasoning,
                        key_topics=excluded.key_topics,
                        model_used=excluded.model_used,
                        analyzed_at=excluded.analyzed_at
                    """,
                    (
                        rec_id,
                        record["news_id"],
                        record["market_id"],
                        record["sentiment_label"],
                        float(record["sentiment_score"]),
                        float(record["confidence"]),
                        record.get("impact_level", "Medium"),
                        record["ai_reasoning"],
                        topics_str,
                        record.get("model_used", "MarketPulse-QuantNLP-v2"),
                        now,
                    ),
                )
                conn.commit()
            finally:
                conn.close()

        self._supabase_upsert_async(
            "news_ai_analysis",
            [
                {
                    "id": rec_id,
                    "news_id": record["news_id"],
                    "market_id": record["market_id"],
                    "sentiment_label": record["sentiment_label"],
                    "sentiment_score": float(record["sentiment_score"]),
                    "confidence": float(record["confidence"]),
                    "impact_level": record.get("impact_level", "Medium"),
                    "ai_reasoning": record["ai_reasoning"],
                    "key_topics": record.get("key_topics", []),
                    "model_used": record.get("model_used", "MarketPulse-QuantNLP-v2"),
                    "analyzed_at": now,
                }
            ],
            on_conflict="news_id",
        )

    # ------------------------------------------------------------------
    # Table 5: market_metrics_latest
    # ------------------------------------------------------------------
    def upsert_market_metrics(self, market_id: str, metrics: Dict[str, Any]) -> None:
        now = utc_now_iso()
        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute(
                    "SELECT * FROM market_metrics_latest WHERE market_id = ?", (market_id,)
                ).fetchone()
                merged = dict(existing) if existing else {
                    "market_id": market_id,
                    "index_price": 0.0,
                    "prev_close": 0.0,
                    "change_amount": 0.0,
                    "change_percent": 0.0,
                    "day_high": 0.0,
                    "day_low": 0.0,
                    "volume": 0,
                    "sentiment_label": "Neutral",
                    "sentiment_score": 0.0,
                    "confidence_score": 0.6,
                    "rsi_14": 50.0,
                    "ma_5": 0.0,
                    "ma_20": 0.0,
                    "volatility_pct": 0.0,
                    "trade_signal": "HOLD",
                    "risk_level": "Medium",
                    "news_count": 0,
                    "bullish_count": 0,
                    "bearish_count": 0,
                    "neutral_count": 0,
                    "market_state": "CLOSED",
                    "quote_timestamp": "",
                    "data_source": "Yahoo Finance (Dev/Research)",
                }
                for k, v in metrics.items():
                    if k in merged and v is not None:
                        merged[k] = v
                merged["updated_at"] = now

                conn.execute(
                    """
                    INSERT INTO market_metrics_latest (
                        market_id, index_price, prev_close, change_amount, change_percent,
                        day_high, day_low, volume, sentiment_label, sentiment_score,
                        confidence_score, rsi_14, ma_5, ma_20, volatility_pct,
                        trade_signal, risk_level, news_count, bullish_count,
                        bearish_count, neutral_count, market_state, quote_timestamp,
                        data_source, updated_at
                    ) VALUES (
                        :market_id, :index_price, :prev_close, :change_amount, :change_percent,
                        :day_high, :day_low, :volume, :sentiment_label, :sentiment_score,
                        :confidence_score, :rsi_14, :ma_5, :ma_20, :volatility_pct,
                        :trade_signal, :risk_level, :news_count, :bullish_count,
                        :bearish_count, :neutral_count, :market_state, :quote_timestamp,
                        :data_source, :updated_at
                    )
                    ON CONFLICT(market_id) DO UPDATE SET
                        index_price=excluded.index_price,
                        prev_close=excluded.prev_close,
                        change_amount=excluded.change_amount,
                        change_percent=excluded.change_percent,
                        day_high=excluded.day_high,
                        day_low=excluded.day_low,
                        volume=excluded.volume,
                        sentiment_label=excluded.sentiment_label,
                        sentiment_score=excluded.sentiment_score,
                        confidence_score=excluded.confidence_score,
                        rsi_14=excluded.rsi_14,
                        ma_5=excluded.ma_5,
                        ma_20=excluded.ma_20,
                        volatility_pct=excluded.volatility_pct,
                        trade_signal=excluded.trade_signal,
                        risk_level=excluded.risk_level,
                        news_count=excluded.news_count,
                        bullish_count=excluded.bullish_count,
                        bearish_count=excluded.bearish_count,
                        neutral_count=excluded.neutral_count,
                        market_state=excluded.market_state,
                        quote_timestamp=excluded.quote_timestamp,
                        data_source=excluded.data_source,
                        updated_at=excluded.updated_at
                    """,
                    merged,
                )
                conn.commit()
            finally:
                conn.close()
        sb_merged = dict(merged)
        if not sb_merged.get("quote_timestamp"):
            sb_merged["quote_timestamp"] = None
        self._supabase_upsert_async("market_metrics_latest", [sb_merged], on_conflict="market_id")

    def get_market_metrics(self, market_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM market_metrics_latest WHERE market_id = ?", (market_id,)
                ).fetchone()
                return dict(row) if row else None
            finally:
                conn.close()

    # ------------------------------------------------------------------
    # Table 6: ai_summaries
    # ------------------------------------------------------------------
    def insert_ai_summary(self, market_id: str, summary: Dict[str, Any], force_insert: bool = False) -> Dict[str, Any]:
        now = utc_now_iso()
        bull_list = summary.get("bullish_factors", [])
        bear_list = summary.get("bearish_factors", [])
        rec = {
            "id": f"sum_{uuid.uuid4().hex[:12]}",
            "market_id": market_id,
            "summary_text": summary["summary_text"],
            "bullish_factors": json.dumps(bull_list, ensure_ascii=False),
            "bearish_factors": json.dumps(bear_list, ensure_ascii=False),
            "key_risks": summary.get("key_risks", ""),
            "trend_outlook": summary.get("trend_outlook", ""),
            "action_plan": summary.get("action_plan", ""),
            "sentiment_label": summary.get("sentiment_label", "Neutral"),
            "trade_signal": summary.get("trade_signal", "HOLD"),
            "model_used": summary.get("model_used", "MarketPulse-QuantNLP-v2"),
            "generated_at": now,
        }
        with self._lock:
            conn = self._connect()
            try:
                if not force_insert:
                    latest = conn.execute(
                        "SELECT * FROM ai_summaries WHERE market_id = ? ORDER BY generated_at DESC LIMIT 1",
                        (market_id,),
                    ).fetchone()
                    if latest and latest["summary_text"] == rec["summary_text"] and latest["trade_signal"] == rec["trade_signal"]:
                        conn.execute("UPDATE ai_summaries SET generated_at = ? WHERE id = ?", (now, latest["id"]))
                        conn.commit()
                        updated = dict(latest)
                        updated["generated_at"] = now
                        return self._deserialize_summary(updated)

                conn.execute(
                    """
                    INSERT INTO ai_summaries (
                        id, market_id, summary_text, bullish_factors, bearish_factors,
                        key_risks, trend_outlook, action_plan, sentiment_label,
                        trade_signal, model_used, generated_at
                    ) VALUES (
                        :id, :market_id, :summary_text, :bullish_factors, :bearish_factors,
                        :key_risks, :trend_outlook, :action_plan, :sentiment_label,
                        :trade_signal, :model_used, :generated_at
                    )
                    """,
                    rec,
                )
                # Keep at most 25 latest summaries per market to prevent unbounded bloat
                conn.execute(
                    """
                    DELETE FROM ai_summaries
                    WHERE market_id = ? AND id NOT IN (
                        SELECT id FROM ai_summaries WHERE market_id = ? ORDER BY generated_at DESC LIMIT 25
                    )
                    """,
                    (market_id, market_id),
                )
                conn.commit()
            finally:
                conn.close()
        # Pass native JSON arrays for PostgreSQL JSONB columns
        sb_rec = dict(rec, bullish_factors=bull_list, bearish_factors=bear_list)
        self._supabase_upsert_async("ai_summaries", [sb_rec], on_conflict="id")
        return self._deserialize_summary(rec)

    def get_latest_ai_summary(self, market_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM ai_summaries WHERE market_id = ? ORDER BY generated_at DESC LIMIT 1",
                    (market_id,),
                ).fetchone()
                return self._deserialize_summary(dict(row)) if row else None
            finally:
                conn.close()

    @staticmethod
    def _deserialize_summary(rec: Dict[str, Any]) -> Dict[str, Any]:
        out = dict(rec)
        for field in ("bullish_factors", "bearish_factors"):
            if isinstance(out.get(field), str):
                try:
                    out[field] = json.loads(out[field])
                except Exception:
                    out[field] = []
        return out

    # ------------------------------------------------------------------
    # Table 7: system_runs
    # ------------------------------------------------------------------
    def start_system_run(self, job_type: str, trigger_source: str = "cron") -> str:
        run_id = f"run_{uuid.uuid4().hex[:12]}"
        now = utc_now_iso()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO system_runs (id, job_type, trigger_source, status, started_at)
                    VALUES (?, ?, ?, 'running', ?)
                    """,
                    (run_id, job_type, trigger_source, now),
                )
                conn.commit()
            finally:
                conn.close()
        return run_id

    def finish_system_run(
        self,
        run_id: str,
        status: str,
        records_processed: int,
        duration_ms: int,
        details: str = "",
        error_message: str = "",
    ) -> None:
        now = utc_now_iso()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    UPDATE system_runs
                    SET status = ?, records_processed = ?, details = ?,
                        error_message = ?, duration_ms = ?, finished_at = ?
                    WHERE id = ?
                    """,
                    (status, records_processed, details, error_message, duration_ms, now, run_id),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM system_runs WHERE id = ?", (run_id,)).fetchone()
                if row:
                    self._supabase_upsert_async("system_runs", [dict(row)], on_conflict="id")
            finally:
                conn.close()

    def get_system_runs(self, limit: int = 25) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM system_runs ORDER BY started_at DESC LIMIT ?", (limit,)
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def get_table_stats(self) -> Dict[str, int]:
        stats: Dict[str, int] = {}
        with self._lock:
            conn = self._connect()
            try:
                for table in self.ALL_TABLES:
                    row = conn.execute(f"SELECT COUNT(*) AS cnt FROM {table}").fetchone()
                    stats[table] = int(row["cnt"]) if row else 0
            finally:
                conn.close()
        return stats

    # ------------------------------------------------------------------
    # SaaS Watchlists & Alerts
    # ------------------------------------------------------------------
    def get_watchlist(self, user_id: str) -> List[str]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT market_id FROM watchlists WHERE user_id = ?", (user_id,)
                ).fetchall()
                return [r["market_id"] for r in rows]
            finally:
                conn.close()

    def toggle_watchlist(self, user_id: str, market_id: str) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute(
                    "SELECT 1 FROM watchlists WHERE user_id = ? AND market_id = ?",
                    (user_id, market_id),
                ).fetchone()
                if existing:
                    conn.execute(
                        "DELETE FROM watchlists WHERE user_id = ? AND market_id = ?",
                        (user_id, market_id),
                    )
                    conn.commit()
                    return False
                conn.execute(
                    "INSERT INTO watchlists (user_id, market_id, added_at) VALUES (?, ?, ?)",
                    (user_id, market_id, utc_now_iso()),
                )
                conn.commit()
                return True
            finally:
                conn.close()

    def create_alert(
        self, user_id: str, market_id: str, alert_type: str, threshold: float, note: str = ""
    ) -> Dict[str, Any]:
        rec = {
            "id": f"alt_{uuid.uuid4().hex[:10]}",
            "user_id": user_id,
            "market_id": market_id,
            "alert_type": alert_type,
            "threshold": float(threshold),
            "is_active": 1,
            "triggered_at": None,
            "note": note,
            "created_at": utc_now_iso(),
        }
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO price_alerts
                    (id, user_id, market_id, alert_type, threshold, is_active, triggered_at, note, created_at)
                    VALUES (:id, :user_id, :market_id, :alert_type, :threshold, :is_active, :triggered_at, :note, :created_at)
                    """,
                    rec,
                )
                conn.commit()
            finally:
                conn.close()
        return rec

    def get_alerts(self, user_id: str) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT a.*, m.symbol, m.display_name, mm.index_price, mm.sentiment_score
                    FROM price_alerts a
                    JOIN markets m ON m.id = a.market_id
                    LEFT JOIN market_metrics_latest mm ON mm.market_id = a.market_id
                    WHERE a.user_id = ?
                    ORDER BY a.created_at DESC
                    """,
                    (user_id,),
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def delete_alert(self, user_id: str, alert_id: str) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "DELETE FROM price_alerts WHERE id = ? AND user_id = ?", (alert_id, user_id)
                )
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def evaluate_alerts(self) -> int:
        triggered = 0
        now = utc_now_iso()
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT a.*, mm.index_price, mm.sentiment_score
                    FROM price_alerts a
                    JOIN market_metrics_latest mm ON mm.market_id = a.market_id
                    WHERE a.is_active = 1 AND a.triggered_at IS NULL
                    """
                ).fetchall()
                for r in rows:
                    hit = False
                    atype = r["alert_type"]
                    thresh = float(r["threshold"])
                    price = float(r["index_price"] or 0)
                    sent = float(r["sentiment_score"] or 0)
                    if atype == "price_above" and price >= thresh:
                        hit = True
                    elif atype == "price_below" and price > 0 and price <= thresh:
                        hit = True
                    elif atype == "sentiment_bullish" and sent >= thresh:
                        hit = True
                    elif atype == "sentiment_bearish" and sent <= thresh:
                        hit = True
                    if hit:
                        conn.execute(
                            "UPDATE price_alerts SET triggered_at = ? WHERE id = ?",
                            (now, r["id"]),
                        )
                        triggered += 1
                conn.commit()
            finally:
                conn.close()
        return triggered


repo = DatabaseRepository()
