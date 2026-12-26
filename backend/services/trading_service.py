"""Paper Trading Service: Strict Input Validation, FX-Converted Multi-Currency Ledger & Index Guard."""

import math
import uuid
from typing import Any, Dict, List

from backend.db.repository import repo, utc_now_iso
from backend.services.market_service import market_service


class PaperTradingService:
    """Executes USD-settled paper orders with live FX conversion for non-USD instruments."""

    def get_portfolio(self, user_id: str) -> Dict[str, Any]:
        now = utc_now_iso()
        with repo._lock:
            conn = repo._connect()
            try:
                acc = conn.execute("SELECT * FROM paper_accounts WHERE user_id = ?", (user_id,)).fetchone()
                if not acc:
                    conn.execute(
                        "INSERT INTO paper_accounts (user_id, cash_balance, initial_capital, updated_at) VALUES (?, 100000.0, 100000.0, ?)",
                        (user_id, now),
                    )
                    conn.commit()
                    acc = conn.execute("SELECT * FROM paper_accounts WHERE user_id = ?", (user_id,)).fetchone()

                pos_rows = conn.execute(
                    """
                    SELECT p.market_id, p.quantity, p.avg_cost, p.updated_at,
                           m.symbol, m.display_name, m.currency,
                           mm.index_price, mm.change_percent, mm.sentiment_label, mm.trade_signal
                    FROM paper_positions p
                    JOIN markets m ON m.id = p.market_id
                    LEFT JOIN market_metrics_latest mm ON mm.market_id = p.market_id
                    WHERE p.user_id = ? AND p.quantity > 0
                    ORDER BY (p.quantity * COALESCE(mm.index_price, p.avg_cost)) DESC
                    """,
                    (user_id,),
                ).fetchall()

                trade_rows = conn.execute(
                    """
                    SELECT t.*, m.symbol, m.display_name, m.currency
                    FROM paper_trades t
                    JOIN markets m ON m.id = t.market_id
                    WHERE t.user_id = ?
                    ORDER BY t.executed_at DESC
                    LIMIT 30
                    """,
                    (user_id,),
                ).fetchall()
            finally:
                conn.close()

        cash = float(acc["cash_balance"])
        initial = float(acc["initial_capital"])
        positions: List[Dict[str, Any]] = []
        holdings_value = 0.0
        unrealized_pnl_total = 0.0

        for r in pos_rows:
            qty = float(r["quantity"])
            avg_cost_usd = float(r["avg_cost"])  # Stored in USD settlement currency
            currency = r["currency"] or "USD"
            fx_to_usd = market_service.get_fx_to_usd(currency)
            cur_native = float(r["index_price"] or 0)
            cur_price_usd = round(cur_native * fx_to_usd, 4) if cur_native > 0 else avg_cost_usd
            mkt_val = qty * cur_price_usd
            cost_basis = qty * avg_cost_usd
            u_pnl = mkt_val - cost_basis
            u_pnl_pct = (u_pnl / cost_basis * 100.0) if cost_basis > 0 else 0.0
            holdings_value += mkt_val
            unrealized_pnl_total += u_pnl
            positions.append(
                {
                    "market_id": r["market_id"],
                    "symbol": r["symbol"],
                    "display_name": r["display_name"],
                    "currency": currency,
                    "fx_to_usd": fx_to_usd,
                    "quantity": round(qty, 4),
                    "avg_cost": round(avg_cost_usd, 4),
                    "current_price_native": round(cur_native, 4),
                    "current_price": round(cur_price_usd, 4),
                    "market_value": round(mkt_val, 2),
                    "unrealized_pnl": round(u_pnl, 2),
                    "unrealized_pnl_pct": round(u_pnl_pct, 2),
                    "sentiment_label": r["sentiment_label"] or "Neutral",
                    "trade_signal": r["trade_signal"] or "HOLD",
                }
            )

        total_equity = cash + holdings_value
        total_return = total_equity - initial
        total_return_pct = (total_return / initial * 100.0) if initial > 0 else 0.0

        return {
            "settlement_currency": "USD",
            "disclaimer": "模拟交易仅供策略研究与教育演示，不涉及真实资金且不构成投资建议。",
            "cash_balance": round(cash, 2),
            "initial_capital": round(initial, 2),
            "holdings_value": round(holdings_value, 2),
            "total_equity": round(total_equity, 2),
            "total_return": round(total_return, 2),
            "total_return_pct": round(total_return_pct, 2),
            "unrealized_pnl": round(unrealized_pnl_total, 2),
            "positions": positions,
            "trades": [dict(t) for t in trade_rows],
        }

    def execute_order(self, user_id: str, market_id: str, side: str, quantity: Any) -> Dict[str, Any]:
        side = side.upper().strip()
        if side not in ("BUY", "SELL"):
            raise ValueError("交易方向必须为 BUY 或 SELL")

        try:
            qty = float(quantity)
        except (TypeError, ValueError):
            raise ValueError("下单数量必须为有效数字")
        if not math.isfinite(qty) or qty <= 0 or qty > 1_000_000:
            raise ValueError("下单数量必须为大于 0 且不超过 1,000,000 的有限数值")

        market = repo.get_market_by_id(market_id)
        if not market:
            raise ValueError("未找到目标交易标的")

        # Guard: market indices cannot be traded spot directly
        if str(market.get("asset_type", "")).upper() == "INDEX" or str(market.get("symbol", "")).startswith("^"):
            raise ValueError(
                f"指数标的 {market['symbol']} 不可直接现货买卖，请通过侧边栏添加对应 ETF（如 SPY、QQQ）进行模拟交易"
            )

        metrics = repo.get_market_metrics(market_id)
        if not metrics or float(metrics.get("index_price") or 0) <= 0:
            raise ValueError("该标的暂无最新行情报价，请联系管理员先同步行情")

        native_price = float(metrics["index_price"])
        currency = market.get("currency") or "USD"
        fx_to_usd = market_service.get_fx_to_usd(currency)
        price_usd = round(native_price * fx_to_usd, 4)
        total_value = round(price_usd * qty, 2)
        if not math.isfinite(total_value) or total_value <= 0:
            raise ValueError("订单成交额计算无效")

        sent = metrics.get("sentiment_label", "Neutral")
        sig = metrics.get("trade_signal", "HOLD")
        now = utc_now_iso()
        realized_pnl = 0.0

        with repo._lock:
            conn = repo._connect()
            try:
                acc = conn.execute("SELECT * FROM paper_accounts WHERE user_id = ?", (user_id,)).fetchone()
                if not acc:
                    conn.execute(
                        "INSERT INTO paper_accounts (user_id, cash_balance, initial_capital, updated_at) VALUES (?, 100000.0, 100000.0, ?)",
                        (user_id, now),
                    )
                    cash = 100000.0
                else:
                    cash = float(acc["cash_balance"])

                pos = conn.execute(
                    "SELECT * FROM paper_positions WHERE user_id = ? AND market_id = ?",
                    (user_id, market_id),
                ).fetchone()
                cur_qty = float(pos["quantity"]) if pos else 0.0
                cur_avg = float(pos["avg_cost"]) if pos else 0.0

                if side == "BUY":
                    if total_value > cash + 0.01:
                        raise ValueError(f"可用资金不足：需要 ${total_value:,.2f} USD，当前余额 ${cash:,.2f} USD")
                    new_cash = max(0.0, cash - total_value)
                    new_qty = cur_qty + qty
                    new_avg = ((cur_qty * cur_avg) + total_value) / new_qty
                    conn.execute(
                        "UPDATE paper_accounts SET cash_balance = ?, updated_at = ? WHERE user_id = ?",
                        (round(new_cash, 2), now, user_id),
                    )
                    conn.execute(
                        """
                        INSERT INTO paper_positions (user_id, market_id, quantity, avg_cost, updated_at)
                        VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(user_id, market_id) DO UPDATE SET
                            quantity=excluded.quantity, avg_cost=excluded.avg_cost, updated_at=excluded.updated_at
                        """,
                        (user_id, market_id, round(new_qty, 6), round(new_avg, 4), now),
                    )
                else:  # SELL
                    if qty > cur_qty + 1e-6:
                        raise ValueError(f"可卖持仓不足：当前持有 {cur_qty:.4f} 股")
                    new_cash = cash + total_value
                    new_qty = max(0.0, cur_qty - qty)
                    realized_pnl = round((price_usd - cur_avg) * qty, 2)
                    conn.execute(
                        "UPDATE paper_accounts SET cash_balance = ?, updated_at = ? WHERE user_id = ?",
                        (round(new_cash, 2), now, user_id),
                    )
                    if new_qty <= 1e-6:
                        conn.execute(
                            "DELETE FROM paper_positions WHERE user_id = ? AND market_id = ?",
                            (user_id, market_id),
                        )
                    else:
                        conn.execute(
                            "UPDATE paper_positions SET quantity = ?, updated_at = ? WHERE user_id = ? AND market_id = ?",
                            (round(new_qty, 6), now, user_id, market_id),
                        )

                trade_id = f"trd_{uuid.uuid4().hex[:10]}"
                conn.execute(
                    """
                    INSERT INTO paper_trades
                    (id, user_id, market_id, side, quantity, price, total_value,
                     sentiment_at_trade, signal_at_trade, realized_pnl, executed_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (trade_id, user_id, market_id, side, round(qty, 6), price_usd, total_value, sent, sig, realized_pnl, now),
                )
                conn.commit()
            finally:
                conn.close()

        return {
            "trade_id": trade_id,
            "symbol": market["symbol"],
            "currency": currency,
            "fx_to_usd": fx_to_usd,
            "native_price": native_price,
            "side": side,
            "quantity": qty,
            "price": price_usd,
            "total_value": total_value,
            "realized_pnl": realized_pnl,
            "portfolio": self.get_portfolio(user_id),
        }

    def reset_account(self, user_id: str) -> Dict[str, Any]:
        now = utc_now_iso()
        with repo._lock:
            conn = repo._connect()
            try:
                conn.execute("DELETE FROM paper_positions WHERE user_id = ?", (user_id,))
                conn.execute("DELETE FROM paper_trades WHERE user_id = ?", (user_id,))
                conn.execute(
                    """
                    INSERT INTO paper_accounts (user_id, cash_balance, initial_capital, updated_at)
                    VALUES (?, 100000.0, 100000.0, ?)
                    ON CONFLICT(user_id) DO UPDATE SET cash_balance=100000.0, initial_capital=100000.0, updated_at=excluded.updated_at
                    """,
                    (user_id, now),
                )
                conn.commit()
            finally:
                conn.close()
        return self.get_portfolio(user_id)


paper_trading_service = PaperTradingService()
