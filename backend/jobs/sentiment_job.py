"""AI Sentiment & Summary Job: Scores news articles, updates market_metrics_latest & generates ai_summaries."""

import time
from typing import Any, Dict, List, Optional

from backend.db.repository import repo
from backend.services.ai_service import ai_service


def run_sentiment_job(
    market_id: Optional[str] = None,
    force_recalculate: bool = False,
    trigger_source: str = "cron",
) -> Dict[str, Any]:
    """Mirror of video's sentimentJob: analyzes news, fuses technicals, writes metrics & AI summary."""
    t0 = time.time()
    run_id = repo.start_system_run("sentiment", trigger_source=trigger_source)

    if market_id:
        m = repo.get_market_by_id(market_id)
        markets = [m] if m else []
    else:
        markets = repo.get_active_markets()

    market_map = {m["id"]: m for m in markets}
    target_news = repo.get_unanalyzed_news(market_id=market_id, force_all=force_recalculate)

    analyzed_count = 0
    for art in target_news:
        mkt = market_map.get(art["market_id"]) or repo.get_market_by_id(art["market_id"])
        if not mkt:
            continue
        analysis = ai_service.analyze_news_sentiment(art, mkt)
        repo.upsert_news_analysis(analysis)
        analyzed_count += 1

    summaries_generated = 0
    for mkt in markets:
        mid = mkt["id"]
        news_items = repo.get_news_for_market(mid, limit=18)
        scored = [n for n in news_items if n.get("sentiment_score") is not None]

        if scored:
            # Recency-weighted sentiment score (newer articles have higher weight)
            weighted_sum = 0.0
            weight_total = 0.0
            conf_sum = 0.0
            bull_cnt = bear_cnt = neut_cnt = 0
            for idx, item in enumerate(scored):
                w = max(0.35, 1.0 - idx * 0.05)
                sc = float(item["sentiment_score"])
                weighted_sum += sc * w
                weight_total += w
                conf_sum += float(item.get("confidence") or 0.7)
                lbl = item.get("sentiment_label", "Neutral")
                if lbl == "Bullish":
                    bull_cnt += 1
                elif lbl == "Bearish":
                    bear_cnt += 1
                else:
                    neut_cnt += 1
            avg_sentiment = round(weighted_sum / max(weight_total, 1e-6), 3)
            avg_conf = round(conf_sum / len(scored), 2)
        else:
            avg_sentiment = 0.0
            avg_conf = 0.62
            bull_cnt = bear_cnt = neut_cnt = 0

        if avg_sentiment >= 0.12:
            sent_label = "Bullish"
        elif avg_sentiment <= -0.12:
            sent_label = "Bearish"
        else:
            sent_label = "Neutral"

        current_metrics = repo.get_market_metrics(mid) or {"index_price": 0, "change_percent": 0}
        trade_signal, risk_level, _ = ai_service.generate_trade_signal(avg_sentiment, current_metrics)

        updated_metrics = {
            "sentiment_label": sent_label,
            "sentiment_score": avg_sentiment,
            "confidence_score": avg_conf,
            "trade_signal": trade_signal,
            "risk_level": risk_level,
            "news_count": len(news_items),
            "bullish_count": bull_cnt,
            "bearish_count": bear_cnt,
            "neutral_count": neut_cnt,
        }
        repo.upsert_market_metrics(mid, updated_metrics)

        full_metrics = repo.get_market_metrics(mid) or updated_metrics
        summary = ai_service.generate_market_summary(mkt, full_metrics, news_items)
        repo.insert_ai_summary(mid, summary)
        summaries_generated += 1

    alerts_triggered = repo.evaluate_alerts()
    duration_ms = int((time.time() - t0) * 1000)
    details = (
        f"完成 {analyzed_count} 条新闻情绪评分，更新 {summaries_generated} 个标的 AI 投资洞察与交易信号，"
        f"模型：{ai_service.active_model_label()}"
    )
    repo.finish_system_run(
        run_id=run_id,
        status="success",
        records_processed=analyzed_count + summaries_generated,
        duration_ms=duration_ms,
        details=details,
    )
    return {
        "run_id": run_id,
        "status": "success",
        "articles_analyzed": analyzed_count,
        "summaries_generated": summaries_generated,
        "alerts_triggered": alerts_triggered,
        "duration_ms": duration_ms,
        "model_used": ai_service.active_model_label(),
        "details": details,
    }


def run_regenerate_summary_job(market_id: str, trigger_source: str = "manual_api") -> Dict[str, Any]:
    """Regenerates AI investment summary for a specific market immediately."""
    t0 = time.time()
    run_id = repo.start_system_run("summary", trigger_source=trigger_source)
    mkt = repo.get_market_by_id(market_id)
    if not mkt:
        repo.finish_system_run(run_id, "failed", 0, int((time.time() - t0) * 1000), error_message="Market not found")
        raise ValueError("未找到目标标的")

    metrics = repo.get_market_metrics(market_id) or {}
    news_items = repo.get_news_for_market(market_id, limit=18)
    summary = ai_service.generate_market_summary(mkt, metrics, news_items)
    saved = repo.insert_ai_summary(market_id, summary)

    duration_ms = int((time.time() - t0) * 1000)
    details = f"已重新生成 {mkt['symbol']} 的 AI 投资洞察报告（{summary['model_used']}）"
    repo.finish_system_run(run_id, "success", 1, duration_ms, details=details)
    return {"run_id": run_id, "summary": saved, "duration_ms": duration_ms}
