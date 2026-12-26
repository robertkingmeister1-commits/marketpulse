"""REST API Router with Strict Bearer Auth, Admin RBAC, Rate Limiting, Concurrency Locks & Compliance Disclaimers."""

import re
import threading
import time
from collections import deque
from typing import Any, Deque, Dict, Optional, Tuple

from backend.config import settings
from backend.db.repository import repo
from backend.jobs.ingestion_job import run_ingestion_job
from backend.jobs.scheduler import scheduler
from backend.jobs.sentiment_job import run_regenerate_summary_job, run_sentiment_job
from backend.services.ai_service import ai_service
from backend.services.auth_service import auth_service
from backend.services.market_service import market_service
from backend.services.trading_service import paper_trading_service

DISCLAIMER_TEXT = "所有行情、AI 情绪评分与策略摘要仅供研究与模拟参考，不构成任何投资或交易建议。"


class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter."""

    def __init__(self) -> None:
        self._buckets: Dict[str, Deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str, limit: int, window_sec: int = 60) -> Tuple[bool, int]:
        now = time.time()
        cutoff = now - window_sec
        with self._lock:
            dq = self._buckets.setdefault(key, deque())
            while dq and dq[0] < cutoff:
                dq.popleft()
            if len(dq) >= limit:
                retry_after = max(1, int(dq[0] + window_sec - now))
                return False, retry_after
            dq.append(now)
            return True, 0


rate_limiter = SlidingWindowRateLimiter()


def _require_auth(user: Optional[Dict[str, Any]]) -> Optional[Tuple[int, Dict[str, Any]]]:
    if not user:
        return 401, {"error": "请先登录 SaaS 账户后再执行此操作"}
    return None


def _require_admin(user: Optional[Dict[str, Any]]) -> Optional[Tuple[int, Dict[str, Any]]]:
    if not user:
        return 401, {"error": "请先以管理员身份登录"}
    if not user.get("is_admin"):
        return 403, {"error": "Forbidden: 该操作仅限管理员（admin）角色访问"}
    return None


def handle_api_request(
    method: str,
    path: str,
    query: Dict[str, str],
    headers: Dict[str, str],
    body: Dict[str, Any],
    client_ip: str = "127.0.0.1",
) -> Tuple[int, Dict[str, Any]]:
    """Pure HTTP router returning (status_code, json_dict)."""
    norm_headers = {k.lower(): v for k, v in headers.items()}

    # Strict Bearer resolution: tampered/expired tokens immediately fail with 401!
    user, token_err = auth_service.resolve_bearer(norm_headers.get("authorization", ""))
    if token_err and not path.startswith("/api/v1/public/") and path not in ("/api/health", "/api/v1/auth/login", "/api/v1/auth/register"):
        return 401, {"error": token_err}

    try:
        # --------------------------------------------------------------
        # Health Check (Public)
        # --------------------------------------------------------------
        if method == "GET" and path == "/api/health":
            return 200, {
                "status": "ok",
                "service": "MarketPulse AI Micro-SaaS",
                "market_data_provider": market_service.active_provider_info(),
            }

        # --------------------------------------------------------------
        # Auth & Account Endpoints
        # --------------------------------------------------------------
        if method == "GET" and path == "/api/v1/auth/me":
            if not user:
                return 200, {"authenticated": False, "user": None}
            return 200, {"authenticated": True, "user": user}

        if method == "POST" and path == "/api/v1/auth/register":
            ok, retry = rate_limiter.allow(f"reg:{client_ip}", limit=10, window_sec=60)
            if not ok:
                return 429, {"error": f"请求过于频繁，请 {retry} 秒后再试", "retry_after": retry}
            res = auth_service.register(
                email=str(body.get("email") or ""),
                password=str(body.get("password") or ""),
                name=str(body.get("name") or ""),
            )
            return 201, {"ok": True, **res}

        if method == "POST" and path == "/api/v1/auth/login":
            ok, retry = rate_limiter.allow(f"login:{client_ip}", limit=15, window_sec=60)
            if not ok:
                return 429, {"error": f"登录尝试过于频繁，请 {retry} 秒后再试", "retry_after": retry}
            res = auth_service.login(
                email=str(body.get("email") or ""),
                password=str(body.get("password") or ""),
            )
            return 200, {"ok": True, **res}

        if method == "POST" and path == "/api/v1/auth/rotate-api-key":
            err = _require_auth(user)
            if err:
                return err
            new_key = auth_service.rotate_api_key(user["id"])
            return 200, {"ok": True, "api_key": new_key}

        # --------------------------------------------------------------
        # 4 Core Orchestration Endpoints (Admin RBAC + Job Mutex Lock + Rate Limit)
        # --------------------------------------------------------------
        if method == "POST" and path == "/api/v1/refresh-data":
            err = _require_admin(user)
            if err:
                return err
            ok, retry = rate_limiter.allow(f"orch:{user['id']}", limit=10, window_sec=60)
            if not ok:
                return 429, {"error": f"同步触发过于频繁，请 {retry} 秒后再试", "retry_after": retry}
            if not scheduler.acquire_job_lock(blocking=False):
                return 409, {"error": "后台同步任务正在执行中，请稍候片刻再试"}
            try:
                mid = body.get("market_id")
                res = run_ingestion_job(market_id=mid, trigger_source="manual_api")
                sent = run_sentiment_job(market_id=mid, force_recalculate=False, trigger_source="manual_api")
                scheduler.broadcast("market_update", {"trigger": "refresh-data", "market_id": mid})
                return 200, {"ok": True, "ingestion": res, "sentiment": sent}
            finally:
                scheduler.release_job_lock()

        if method == "POST" and path == "/api/v1/generate-sentiment":
            err = _require_admin(user)
            if err:
                return err
            ok, retry = rate_limiter.allow(f"orch:{user['id']}", limit=10, window_sec=60)
            if not ok:
                return 429, {"error": f"操作过于频繁，请 {retry} 秒后再试", "retry_after": retry}
            if not scheduler.acquire_job_lock(blocking=False):
                return 409, {"error": "后台情绪计算任务正在执行中，请稍候再试"}
            try:
                mid = body.get("market_id")
                force = bool(body.get("force", True))
                res = run_sentiment_job(market_id=mid, force_recalculate=force, trigger_source="manual_api")
                scheduler.broadcast("market_update", {"trigger": "generate-sentiment", "market_id": mid})
                return 200, {"ok": True, **res}
            finally:
                scheduler.release_job_lock()

        if method == "POST" and path == "/api/v1/regenerate-summary":
            err = _require_admin(user)
            if err:
                return err
            mid = body.get("market_id")
            if not mid:
                return 400, {"error": "缺少 market_id 参数"}
            res = run_regenerate_summary_job(market_id=mid, trigger_source="manual_api")
            scheduler.broadcast("market_update", {"trigger": "regenerate-summary", "market_id": mid})
            return 200, {"ok": True, **res}

        if method == "GET" and path == "/api/v1/system-status":
            err = _require_admin(user)
            if err:
                return err
            return 200, {
                "scheduler": scheduler.status(),
                "ai_engine": ai_service.active_model_label(),
                "market_data_provider": market_service.active_provider_info(),
                "database": repo.test_supabase_connection(),
                "cloud_sync_telemetry": repo.sync_stats,
                "table_stats": repo.get_table_stats(),
                "recent_runs": repo.get_system_runs(limit=20),
            }

        # --------------------------------------------------------------
        # Publicly Readable Market Intelligence Endpoints
        # --------------------------------------------------------------
        if method == "GET" and path == "/api/v1/markets":
            markets = repo.get_active_markets()
            watch_ids = set(repo.get_watchlist(user["id"])) if user else set()
            for m in markets:
                m["in_watchlist"] = m["id"] in watch_ids
            return 200, {
                "markets": markets,
                "count": len(markets),
                "ai_engine": ai_service.active_model_label(),
                "market_data_provider": market_service.active_provider_info(),
                "disclaimer": DISCLAIMER_TEXT,
            }

        m_overview = re.match(r"^/api/v1/markets/([^/]+)/overview$", path)
        if method == "GET" and m_overview:
            mid = m_overview.group(1)
            timeframe = query.get("timeframe", "5d")
            if timeframe not in ("1d", "5d", "1mo", "3mo"):
                timeframe = "5d"
            market = repo.get_market_by_id(mid)
            if not market:
                return 404, {"error": "未找到该标的"}

            ticks = repo.get_market_ticks(mid, timeframe=timeframe, limit=180)
            if len(ticks) < 3:
                chart = market_service.fetch_chart_and_quote(market["symbol"], timeframe=timeframe)
                if chart and chart["ticks"]:
                    repo.upsert_market_ticks(mid, timeframe, chart["ticks"])
                    ticks = repo.get_market_ticks(mid, timeframe=timeframe, limit=180)

            metrics = repo.get_market_metrics(mid)
            summary = repo.get_latest_ai_summary(mid)
            news = repo.get_news_for_market(mid, limit=18)
            watch_ids = set(repo.get_watchlist(user["id"])) if user else set()
            alerts = [a for a in repo.get_alerts(user["id"]) if a["market_id"] == mid] if user else []

            return 200, {
                "market": {**market, "in_watchlist": mid in watch_ids},
                "metrics": metrics,
                "summary": summary,
                "ticks": ticks,
                "timeframe": timeframe,
                "news": news,
                "alerts": alerts,
                "market_data_provider": market_service.active_provider_info(),
                "disclaimer": DISCLAIMER_TEXT,
            }

        if method == "POST" and path == "/api/v1/markets/add":
            err = _require_admin(user)
            if err:
                return err
            symbol = str(body.get("symbol") or "").strip().upper()
            if not symbol:
                return 400, {"error": "请输入有效的股票或资产代码（如 AMZN, SPY, 600519.SS, ETH-USD）"}
            existing = repo.get_market_by_symbol(symbol)
            if existing:
                return 200, {"ok": True, "market": existing, "already_exists": True}
            resolved = market_service.resolve_symbol(symbol)
            if not resolved:
                return 404, {"error": f"未能从行情源解析代码 '{symbol}'，请检查代码格式（港股加 .HK，A股加 .SS/.SZ）"}
            custom_name = str(body.get("display_name") or "").strip()
            created = repo.create_market(
                symbol=resolved["symbol"],
                name=resolved["name"],
                display_name=custom_name or resolved["display_name"],
                exchange=resolved["exchange"],
                asset_type=resolved["asset_type"],
                currency=resolved["currency"],
            )
            run_ingestion_job(market_id=created["id"], trigger_source="manual_api")
            run_sentiment_job(market_id=created["id"], force_recalculate=True, trigger_source="manual_api")
            scheduler.broadcast("market_update", {"trigger": "market-added", "market_id": created["id"]})
            return 201, {"ok": True, "market": created}

        # --------------------------------------------------------------
        # Watchlist & Alerts (Authenticated User Only)
        # --------------------------------------------------------------
        if method == "POST" and path == "/api/v1/watchlist/toggle":
            err = _require_auth(user)
            if err:
                return err
            mid = str(body.get("market_id") or "")
            if not mid:
                return 400, {"error": "缺少 market_id"}
            in_wl = repo.toggle_watchlist(user["id"], mid)
            return 200, {"ok": True, "market_id": mid, "in_watchlist": in_wl}

        if method == "GET" and path == "/api/v1/alerts":
            err = _require_auth(user)
            if err:
                return err
            return 200, {"alerts": repo.get_alerts(user["id"])}

        if method == "POST" and path == "/api/v1/alerts":
            err = _require_auth(user)
            if err:
                return err
            mid = str(body.get("market_id") or "")
            atype = str(body.get("alert_type") or "")
            if atype not in ("price_above", "price_below", "sentiment_bullish", "sentiment_bearish"):
                return 400, {"error": "预警类型无效"}
            threshold = float(body.get("threshold"))
            note = str(body.get("note") or "")[:120]
            created = repo.create_alert(user["id"], mid, atype, threshold, note)
            repo.evaluate_alerts()
            return 201, {"ok": True, "alert": created, "alerts": repo.get_alerts(user["id"])}

        m_del_alert = re.match(r"^/api/v1/alerts/([^/]+)$", path)
        if method == "DELETE" and m_del_alert:
            err = _require_auth(user)
            if err:
                return err
            aid = m_del_alert.group(1)
            deleted = repo.delete_alert(user["id"], aid)
            return 200, {"ok": deleted}

        # --------------------------------------------------------------
        # Paper Trading Desk (Authenticated User Only)
        # --------------------------------------------------------------
        if method == "GET" and path == "/api/v1/paper-trading/portfolio":
            err = _require_auth(user)
            if err:
                return err
            return 200, paper_trading_service.get_portfolio(user["id"])

        if method == "POST" and path == "/api/v1/paper-trading/order":
            err = _require_auth(user)
            if err:
                return err
            res = paper_trading_service.execute_order(
                user_id=user["id"],
                market_id=str(body.get("market_id") or ""),
                side=str(body.get("side") or ""),
                quantity=body.get("quantity"),
            )
            return 200, {"ok": True, **res}

        if method == "POST" and path == "/api/v1/paper-trading/reset":
            err = _require_auth(user)
            if err:
                return err
            portfolio = paper_trading_service.reset_account(user["id"])
            return 200, {"ok": True, "portfolio": portfolio}

        # --------------------------------------------------------------
        # Provider Settings (STRICT ADMIN RBAC ONLY!)
        # --------------------------------------------------------------
        if method == "GET" and path == "/api/v1/settings/providers":
            err = _require_admin(user)
            if err:
                return err
            return 200, {
                "providers": settings.masked_providers(),
                "ai_engine": ai_service.active_model_label(),
                "market_data_provider": market_service.active_provider_info(),
                "database": repo.test_supabase_connection(),
            }

        if method == "POST" and path == "/api/v1/settings/providers":
            err = _require_admin(user)
            if err:
                return err
            updates: Dict[str, str] = {}
            for k in settings.PROVIDER_KEYS:
                if k in body:
                    val = str(body[k]).strip()
                    if val != "__KEEP__":
                        updates[k] = val
            if updates:
                repo.save_provider_configs(updates)
            return 200, {
                "ok": True,
                "providers": settings.masked_providers(),
                "ai_engine": ai_service.active_model_label(),
                "market_data_provider": market_service.active_provider_info(),
                "database": repo.test_supabase_connection(),
            }

        # --------------------------------------------------------------
        # Public External Micro-SaaS Developer API (X-API-Key Header ONLY + Rate Limited)
        # --------------------------------------------------------------
        if path.startswith("/api/v1/public/"):
            if "api_key" in query:
                return 401, {
                    "error": "安全策略限制：禁止通过 URL 查询参数传递 api_key，请使用请求头 X-API-Key",
                }
            api_key = norm_headers.get("x-api-key", "").strip()
            key_user = auth_service.verify_api_key(api_key)
            if not key_user:
                return 401, {
                    "error": "Unauthorized: 请在请求头提供有效的 X-API-Key",
                    "docs": "登录后在控制台「对外 API 与集成」页面获取您的专属 API Key",
                }

            ok, retry = rate_limiter.allow(f"pub:{key_user['id']}", limit=60, window_sec=60)
            if not ok:
                return 429, {"error": f"API 调用超过每分钟 60 次限流，请 {retry} 秒后重试", "retry_after": retry}

            if method == "GET" and path == "/api/v1/public/markets":
                mkts = repo.get_active_markets()
                return 200, {
                    "plan": key_user["plan"],
                    "disclaimer": DISCLAIMER_TEXT,
                    "data_provider": market_service.active_provider_info(),
                    "count": len(mkts),
                    "data": [
                        {
                            "symbol": m["symbol"],
                            "name": m["name"],
                            "currency": m["currency"],
                            "price": m.get("index_price"),
                            "change_percent": m.get("change_percent"),
                            "market_state": m.get("market_state"),
                            "quote_timestamp": m.get("quote_timestamp"),
                            "sentiment_label": m.get("sentiment_label"),
                            "sentiment_score": m.get("sentiment_score"),
                            "trade_signal": m.get("trade_signal"),
                            "updated_at": m.get("metrics_updated_at"),
                        }
                        for m in mkts
                    ],
                }

            if method == "GET" and path == "/api/v1/public/sentiment":
                sym = (query.get("symbol") or "NVDA").upper().strip()
                m = repo.get_market_by_symbol(sym)
                if not m:
                    return 404, {"error": f"标的 {sym} 不在追踪池中"}
                metrics = repo.get_market_metrics(m["id"])
                summary = repo.get_latest_ai_summary(m["id"])
                return 200, {
                    "symbol": m["symbol"],
                    "name": m["name"],
                    "disclaimer": DISCLAIMER_TEXT,
                    "metrics": metrics,
                    "ai_summary": summary,
                }

            if method == "GET" and path == "/api/v1/public/signals":
                mkts = repo.get_active_markets()
                return 200, {
                    "generated_for": key_user["email"],
                    "disclaimer": DISCLAIMER_TEXT,
                    "signals": [
                        {
                            "symbol": m["symbol"],
                            "currency": m["currency"],
                            "price": m.get("index_price"),
                            "market_state": m.get("market_state"),
                            "rsi_14_daily": m.get("rsi_14"),
                            "volatility_pct_daily": m.get("volatility_pct"),
                            "sentiment_label": m.get("sentiment_label"),
                            "sentiment_score": m.get("sentiment_score"),
                            "confidence": m.get("confidence_score"),
                            "trade_signal": m.get("trade_signal"),
                            "risk_level": m.get("risk_level"),
                        }
                        for m in mkts
                    ],
                }

        return 404, {"error": f"未找到接口: {method} {path}"}

    except ValueError as ve:
        return 400, {"error": str(ve)}
    except Exception as exc:
        return 500, {"error": f"服务器内部错误: {exc}"}
