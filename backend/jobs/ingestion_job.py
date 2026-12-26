"""Data Ingestion Job: Syncs live quotes, multi-timeframe candles & financial news into DB."""

import concurrent.futures
import time
from typing import Any, Dict, List, Optional

from backend.db.repository import repo
from backend.services.market_service import market_service
from backend.services.news_service import news_service


def _ingest_single_market(market: Dict[str, Any], timeframes: List[str]) -> Dict[str, Any]:
    mid = market["id"]
    sym = market["symbol"]
    ticks_saved = 0
    news_saved = 0
    quote_ok = False
    error = ""

    try:
        live_quote: Dict[str, Any] = {}
        daily_indicators: Dict[str, Any] = {}
        for tf in timeframes:
            chart = market_service.fetch_chart_and_quote(sym, timeframe=tf)
            if chart:
                ticks_saved += repo.upsert_market_ticks(mid, tf, chart["ticks"])
                q = chart["quote"]
                if not live_quote:
                    live_quote = dict(q)
                    quote_ok = True
                # Always source RSI-14, MA-5, MA-20, and annualized volatility from daily bars (1mo/3mo)
                if tf in ("1mo", "3mo"):
                    daily_indicators = {
                        "rsi_14": q["rsi_14"],
                        "ma_5": q["ma_5"],
                        "ma_20": q["ma_20"],
                        "volatility_pct": q["volatility_pct"],
                    }
        if live_quote:
            merged_quote = {**live_quote, **daily_indicators}
            repo.upsert_market_metrics(mid, merged_quote)
        articles = news_service.fetch_market_news(market, limit=12)
        news_saved = repo.upsert_news_raw(mid, articles)
    except Exception as exc:
        error = f"{sym}: {exc}"

    return {
        "market_id": mid,
        "symbol": sym,
        "quote_ok": quote_ok,
        "ticks_saved": ticks_saved,
        "news_saved": news_saved,
        "error": error,
    }


def run_ingestion_job(
    market_id: Optional[str] = None,
    trigger_source: str = "cron",
    timeframes: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Mirror of video's runInjectionJob: fetches active markets, pulls quotes & news, logs to system_runs."""
    t0 = time.time()
    run_id = repo.start_system_run("ingestion", trigger_source=trigger_source)
    tf_list = timeframes or ["5d", "1mo"]

    if market_id:
        m = repo.get_market_by_id(market_id)
        markets = [m] if m else []
    else:
        markets = repo.get_active_markets()

    results: List[Dict[str, Any]] = []
    errors: List[str] = []

    with concurrent.futures.ThreadPoolExecutor(max_workers=min(6, max(1, len(markets)))) as pool:
        futures = [pool.submit(_ingest_single_market, m, tf_list) for m in markets]
        for fut in concurrent.futures.as_completed(futures):
            res = fut.result()
            results.append(res)
            if res["error"]:
                errors.append(res["error"])

    total_ticks = sum(r["ticks_saved"] for r in results)
    total_news = sum(r["news_saved"] for r in results)
    ok_quotes = sum(1 for r in results if r["quote_ok"])
    alerts_triggered = repo.evaluate_alerts()
    duration_ms = int((time.time() - t0) * 1000)

    status = "success" if ok_quotes == len(markets) and not errors else ("partial" if ok_quotes > 0 else "failed")
    details = (
        f"已同步 {ok_quotes}/{len(markets)} 个标的实时行情（{total_ticks} 条 K 线切片），"
        f"新增 {total_news} 条财经新闻，触发预警 {alerts_triggered} 条"
    )
    repo.finish_system_run(
        run_id=run_id,
        status=status,
        records_processed=total_ticks + total_news,
        duration_ms=duration_ms,
        details=details,
        error_message="; ".join(errors[:5]),
    )
    return {
        "run_id": run_id,
        "status": status,
        "markets_synced": ok_quotes,
        "total_ticks": total_ticks,
        "news_added": total_news,
        "alerts_triggered": alerts_triggered,
        "duration_ms": duration_ms,
        "details": details,
    }
