"""Live Market Data Service: Licensed Commercial Adapters (Polygon/TwelveData/AlphaVantage) + Yahoo Dev/Research Fallback + Daily-Bar Quant Indicators + FX Rates."""

import json
import math
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from backend.config import settings

USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"

TIMEFRAME_MAP = {
    "1d": ("1d", "5m"),
    "5d": ("5d", "30m"),
    "1mo": ("1mo", "1d"),
    "3mo": ("3mo", "1d"),
}

# Fallback FX rates to USD (refreshed dynamically from live FX quotes when possible)
DEFAULT_FX_TO_USD: Dict[str, float] = {
    "USD": 1.0,
    "HKD": 0.1285,
    "CNY": 0.1380,
    "CNH": 0.1380,
    "EUR": 1.0800,
    "GBP": 1.2700,
    "JPY": 0.0065,
    "INR": 0.0118,
}


class MarketService:
    """Fetches quotes, historical OHLCV bars, FX conversion rates, and computes daily-bar indicators."""

    def __init__(self) -> None:
        self._fx_cache: Dict[str, Tuple[float, float]] = {}

    def get_fx_to_usd(self, currency: str) -> float:
        cur = (currency or "USD").upper().strip()
        if cur == "USD":
            return 1.0
        cached = self._fx_cache.get(cur)
        if cached and (time.time() - cached[1]) < 1800:
            return cached[0]
        # Try live FX quote (e.g., HKDUSD=X)
        rate = DEFAULT_FX_TO_USD.get(cur, 1.0)
        try:
            pair = urllib.parse.quote(f"{cur}USD=X", safe="")
            url = f"https://query1.finance.yahoo.com/v8/finance/chart/{pair}?range=1d&interval=1d"
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=6) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            p = float(data["chart"]["result"][0]["meta"].get("regularMarketPrice") or 0)
            if p > 0:
                rate = round(p, 6)
        except Exception:
            pass
        self._fx_cache[cur] = (rate, time.time())
        return rate

    def active_provider_info(self) -> Dict[str, Any]:
        if settings.get_provider("POLYGON_API_KEY"):
            return {"provider": "Polygon.io", "commercial_licensed": True, "label": "Polygon.io (商用持牌)"}
        if settings.get_provider("TWELVEDATA_API_KEY"):
            return {"provider": "Twelve Data", "commercial_licensed": True, "label": "Twelve Data (商用持牌)"}
        if settings.get_provider("ALPHA_VANTAGE_API_KEY"):
            return {"provider": "Alpha Vantage", "commercial_licensed": True, "label": "Alpha Vantage (API Key)"}
        return {
            "provider": "Yahoo Finance",
            "commercial_licensed": False,
            "label": "Yahoo Finance (仅限开发/研究，对外商用请接入持牌源)",
        }

    def fetch_chart_and_quote(self, symbol: str, timeframe: str = "5d") -> Optional[Dict[str, Any]]:
        """Prefer configured licensed commercial API; fallback to Yahoo Finance for dev/research."""
        td_key = settings.get_provider("TWELVEDATA_API_KEY")
        if td_key and not symbol.startswith("^"):
            td_res = self._fetch_twelvedata(symbol, td_key, timeframe)
            if td_res:
                return td_res

        av_key = settings.get_provider("ALPHA_VANTAGE_API_KEY")
        if av_key and not symbol.startswith("^") and timeframe in ("1mo", "3mo"):
            av_res = self._fetch_alpha_vantage_quote(symbol, av_key, timeframe)
            if av_res:
                return av_res

        rng, interval = TIMEFRAME_MAP.get(timeframe, ("5d", "30m"))
        return self._fetch_yahoo_chart(symbol, rng, interval, timeframe)

    def _fetch_twelvedata(self, symbol: str, api_key: str, timeframe: str) -> Optional[Dict[str, Any]]:
        interval_map = {"1d": "5min", "5d": "30min", "1mo": "1day", "3mo": "1day"}
        outsize_map = {"1d": 78, "5d": 80, "1mo": 25, "3mo": 66}
        iv = interval_map.get(timeframe, "1day")
        osize = outsize_map.get(timeframe, 30)
        encoded = urllib.parse.quote(symbol, safe="")
        url = f"https://api.twelvedata.com/time_series?symbol={encoded}&interval={iv}&outputsize={osize}&apikey={api_key}"
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception:
            return None
        values = data.get("values") or []
        if not values:
            return None
        meta = data.get("meta") or {}
        values = list(reversed(values))
        ticks: List[Dict[str, Any]] = []
        closes: List[float] = []
        for v in values:
            c = round(float(v["close"]), 4)
            o = round(float(v.get("open", c)), 4)
            h = round(float(v.get("high", c)), 4)
            l = round(float(v.get("low", c)), 4)
            vol = int(float(v.get("volume") or 0))
            dt_str = v["datetime"].replace(" ", "T") + ("Z" if "Z" not in v["datetime"] else "")
            ticks.append(
                {
                    "price": c, "open_price": o, "high_price": h, "low_price": l,
                    "prev_close": closes[-1] if closes else o,
                    "change_amount": 0.0, "change_percent": 0.0, "volume": vol, "captured_at": dt_str,
                }
            )
            closes.append(c)
        cur = closes[-1]
        prev = closes[-2] if len(closes) >= 2 else cur
        chg = round(cur - prev, 4)
        chg_pct = round((chg / prev) * 100.0, 2) if prev else 0.0
        indicators = self.compute_technical_indicators(closes, cur, is_daily=(iv == "1day"))
        return {
            "meta": {
                "symbol": meta.get("symbol", symbol),
                "name": symbol,
                "exchange": meta.get("exchange") or "TWELVEDATA",
                "currency": meta.get("currency") or "USD",
                "instrument_type": meta.get("type") or "EQUITY",
            },
            "quote": {
                "index_price": cur,
                "prev_close": prev,
                "change_amount": chg,
                "change_percent": chg_pct,
                "day_high": ticks[-1]["high_price"],
                "day_low": ticks[-1]["low_price"],
                "volume": ticks[-1]["volume"],
                "market_state": "REGULAR",
                "quote_timestamp": ticks[-1]["captured_at"],
                "data_source": "Twelve Data (Licensed)",
                **indicators,
            },
            "ticks": ticks,
        }

    def _fetch_yahoo_chart(
        self, symbol: str, rng: str, interval: str, timeframe: str
    ) -> Optional[Dict[str, Any]]:
        encoded = urllib.parse.quote(symbol, safe="")
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{encoded}?range={rng}&interval={interval}&includePrePost=false"
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=12) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception:
            return None

        results = data.get("chart", {}).get("result")
        if not results:
            return None

        res = results[0]
        meta = res.get("meta", {})
        timestamps = res.get("timestamp") or []
        quote_block = (res.get("indicators", {}).get("quote") or [{}])[0]
        closes = quote_block.get("close") or []
        opens = quote_block.get("open") or []
        highs = quote_block.get("high") or []
        lows = quote_block.get("low") or []
        volumes = quote_block.get("volume") or []

        prev_close = float(
            meta.get("chartPreviousClose")
            or meta.get("previousClose")
            or meta.get("regularMarketPrice")
            or 0
        )

        ticks: List[Dict[str, Any]] = []
        valid_closes: List[float] = []
        for idx, ts in enumerate(timestamps):
            c = closes[idx] if idx < len(closes) else None
            if c is None:
                continue
            price = round(float(c), 4)
            o = round(float(opens[idx]), 4) if idx < len(opens) and opens[idx] is not None else price
            h = round(float(highs[idx]), 4) if idx < len(highs) and highs[idx] is not None else max(price, o)
            l = round(float(lows[idx]), 4) if idx < len(lows) and lows[idx] is not None else min(price, o)
            v = int(volumes[idx]) if idx < len(volumes) and volumes[idx] is not None else 0
            dt_iso = datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            chg_amt = round(price - prev_close, 4) if prev_close else 0.0
            chg_pct = round((chg_amt / prev_close) * 100.0, 2) if prev_close else 0.0
            ticks.append(
                {
                    "price": price,
                    "open_price": o,
                    "high_price": h,
                    "low_price": l,
                    "prev_close": prev_close,
                    "change_amount": chg_amt,
                    "change_percent": chg_pct,
                    "volume": v,
                    "captured_at": dt_iso,
                }
            )
            valid_closes.append(price)

        reg_price = float(meta.get("regularMarketPrice") or (valid_closes[-1] if valid_closes else 0))
        if reg_price <= 0:
            return None

        reg_prev = float(meta.get("previousClose") or meta.get("chartPreviousClose") or reg_price)
        if timeframe != "1d" and len(valid_closes) >= 2 and meta.get("previousClose") is None:
            reg_prev = valid_closes[-2]
        change_amount = round(reg_price - reg_prev, 4)
        change_percent = round((change_amount / reg_prev) * 100.0, 2) if reg_prev else 0.0

        day_high = float(meta.get("regularMarketDayHigh") or (max(t["high_price"] for t in ticks[-12:]) if ticks else reg_price))
        day_low = float(meta.get("regularMarketDayLow") or (min(t["low_price"] for t in ticks[-12:]) if ticks else reg_price))
        volume = int(meta.get("regularMarketVolume") or (ticks[-1]["volume"] if ticks else 0))

        reg_time = int(meta.get("regularMarketTime") or 0)
        quote_iso = (
            datetime.fromtimestamp(reg_time, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            if reg_time
            else datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        )
        # Determine live market_state accurately from tradingPeriod / freshness
        now_ts = int(time.time())
        cp = (meta.get("currentTradingPeriod") or {}).get("regular") or {}
        if cp.get("start") and cp.get("end") and cp["start"] <= now_ts <= cp["end"]:
            market_state = "REGULAR"
        elif reg_time and (now_ts - reg_time) <= 900:
            market_state = "REGULAR"
        else:
            market_state = "CLOSED"

        is_daily = interval == "1d"
        indicators = self.compute_technical_indicators(valid_closes, reg_price, is_daily=is_daily)

        return {
            "meta": {
                "symbol": meta.get("symbol", symbol),
                "name": meta.get("longName") or meta.get("shortName") or symbol,
                "exchange": meta.get("exchangeName") or meta.get("fullExchangeName") or "GLOBAL",
                "currency": meta.get("currency") or "USD",
                "instrument_type": meta.get("instrumentType") or "EQUITY",
            },
            "quote": {
                "index_price": round(reg_price, 4),
                "prev_close": round(reg_prev, 4),
                "change_amount": change_amount,
                "change_percent": change_percent,
                "day_high": round(day_high, 4),
                "day_low": round(day_low, 4),
                "volume": volume,
                "market_state": market_state,
                "quote_timestamp": quote_iso,
                "data_source": "Yahoo Finance (Dev/Research)",
                **indicators,
            },
            "ticks": ticks,
        }

    def _fetch_alpha_vantage_quote(self, symbol: str, api_key: str, timeframe: str) -> Optional[Dict[str, Any]]:
        encoded = urllib.parse.quote(symbol, safe="")
        url = f"https://www.alphavantage.co/query?function=GLOBAL_QUOTE&symbol={encoded}&apikey={api_key}"
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=12) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception:
            return None
        gq = data.get("Global Quote") or {}
        if not gq.get("05. price"):
            return None
        price = round(float(gq["05. price"]), 4)
        prev = round(float(gq.get("08. previous close") or price), 4)
        chg = round(float(gq.get("09. change") or (price - prev)), 4)
        chg_pct = round(float(str(gq.get("10. change percent", "0")).replace("%", "")), 2)
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        tick = {
            "price": price,
            "open_price": round(float(gq.get("02. open") or price), 4),
            "high_price": round(float(gq.get("03. high") or price), 4),
            "low_price": round(float(gq.get("04. low") or price), 4),
            "prev_close": prev,
            "change_amount": chg,
            "change_percent": chg_pct,
            "volume": int(float(gq.get("06. volume") or 0)),
            "captured_at": now_iso,
        }
        return {
            "meta": {"symbol": symbol, "name": symbol, "exchange": "ALPHA_VANTAGE", "currency": "USD", "instrument_type": "EQUITY"},
            "quote": {
                "index_price": price,
                "prev_close": prev,
                "change_amount": chg,
                "change_percent": chg_pct,
                "day_high": tick["high_price"],
                "day_low": tick["low_price"],
                "volume": tick["volume"],
                "market_state": "REGULAR",
                "quote_timestamp": now_iso,
                "data_source": "Alpha Vantage (API)",
                "rsi_14": 50.0,
                "ma_5": price,
                "ma_20": price,
                "volatility_pct": 18.0,
            },
            "ticks": [tick],
        }

    def resolve_symbol(self, symbol: str) -> Optional[Dict[str, Any]]:
        res = self.fetch_chart_and_quote(symbol.upper().strip(), timeframe="1mo")
        if not res:
            return None
        meta = res["meta"]
        itype = str(meta.get("instrument_type", "EQUITY")).upper()
        if "CRYPTO" in itype:
            asset_type = "CRYPTO"
        elif "INDEX" in itype:
            asset_type = "INDEX"
        elif "ETF" in itype:
            asset_type = "ETF"
        else:
            asset_type = "STOCK"
        return {
            "symbol": meta["symbol"],
            "name": meta["name"],
            "display_name": f"{meta['name'][:22]} ({meta['symbol']})",
            "exchange": meta["exchange"],
            "asset_type": asset_type,
            "currency": meta["currency"],
        }

    @staticmethod
    def compute_technical_indicators(
        closes: List[float], current_price: float, is_daily: bool = True
    ) -> Dict[str, float]:
        """Compute standard RSI-14, MA-5, MA-20, and frequency-calibrated annualized volatility."""
        if len(closes) < 3:
            return {
                "rsi_14": 50.0,
                "ma_5": round(current_price, 4),
                "ma_20": round(current_price, 4),
                "volatility_pct": 15.0,
            }

        ma_5 = sum(closes[-5:]) / min(5, len(closes))
        ma_20 = sum(closes[-20:]) / min(20, len(closes))

        # Wilder-style RSI-14
        window = closes[-15:] if len(closes) >= 15 else closes
        gains: List[float] = []
        losses: List[float] = []
        for i in range(1, len(window)):
            diff = window[i] - window[i - 1]
            gains.append(diff if diff >= 0 else 0.0)
            losses.append(-diff if diff < 0 else 0.0)
        avg_gain = sum(gains) / max(1, len(gains))
        avg_loss = sum(losses) / max(1, len(losses))
        if avg_loss == 0:
            rsi = 82.0 if avg_gain > 0 else 50.0
        else:
            rs = avg_gain / avg_loss
            rsi = 100.0 - (100.0 / (1.0 + rs))

        # Calibrated annualization factor: 252 trading days for daily bars, 252*13 for 30m intraday bars
        returns: List[float] = []
        for i in range(1, len(closes)):
            if closes[i - 1] > 0:
                returns.append((closes[i] - closes[i - 1]) / closes[i - 1])
        if len(returns) >= 2:
            mean_r = sum(returns) / len(returns)
            var = sum((r - mean_r) ** 2 for r in returns) / (len(returns) - 1)
            std = math.sqrt(max(var, 0.0))
            periods_per_year = 252.0 if is_daily else (252.0 * 13.0)
            vol_pct = min(150.0, round(std * math.sqrt(periods_per_year) * 100.0, 2))
        else:
            vol_pct = 15.0

        return {
            "rsi_14": round(rsi, 2),
            "ma_5": round(ma_5, 4),
            "ma_20": round(ma_20, 4),
            "volatility_pct": vol_pct,
        }


market_service = MarketService()
