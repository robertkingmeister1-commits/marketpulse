"""AI Sentiment & Investment Insights Service (OpenAI / Gemini / Built-in Quant-NLP v2)."""

import json
import re
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

from backend.config import settings

# Weighted financial sentiment lexicon (English & Chinese finance terms)
BULLISH_TERMS: Dict[str, float] = {
    "beat": 0.45, "beats": 0.45, "outperform": 0.50, "upgrade": 0.55, "upgraded": 0.55,
    "surge": 0.55, "surges": 0.55, "surged": 0.55, "soar": 0.55, "soars": 0.55, "soared": 0.55,
    "rally": 0.45, "rallies": 0.45, "rallied": 0.45, "climb": 0.42, "climbs": 0.42, "climbed": 0.42,
    "rise": 0.35, "rises": 0.35, "rose": 0.35, "risen": 0.35, "cools": 0.35, "cooling": 0.30,
    "record": 0.35, "breakout": 0.50, "bullish": 0.60, "strong": 0.30, "growth": 0.30,
    "boom": 0.45, "demand": 0.25, "buy": 0.45, "buys": 0.40, "bought": 0.30, "overweight": 0.45,
    "raise": 0.30, "raised": 0.35, "raises": 0.35, "profit": 0.30, "profits": 0.30,
    "jump": 0.40, "jumps": 0.40, "jumped": 0.40, "gain": 0.35, "gains": 0.35, "gained": 0.35,
    "higher": 0.25, "expand": 0.30, "expansion": 0.30, "partnership": 0.35, "deal": 0.25,
    "innovation": 0.30, "ai": 0.15, "buyback": 0.45, "buybacks": 0.45, "dividend": 0.30,
    "accelerate": 0.35, "accelerating": 0.35, "momentum": 0.30, "upside": 0.45, "rebound": 0.40,
    "rebounded": 0.40, "recovery": 0.35, "optimism": 0.40, "optimistic": 0.40, "approve": 0.35,
    "approved": 0.40, "launch": 0.25, "milestone": 0.35, "leader": 0.25, "dominance": 0.35,
    "tops": 0.40, "exceeds": 0.45, "exceed": 0.45, "boost": 0.35, "boosts": 0.35, "positive": 0.35,
    "上涨": 0.45, "大涨": 0.55, "利好": 0.55, "看涨": 0.60, "超预期": 0.55, "回购": 0.45, "突破": 0.45,
}

BEARISH_TERMS: Dict[str, float] = {
    "miss": -0.50, "misses": -0.50, "missed": -0.50, "downgrade": -0.55, "downgraded": -0.55,
    "plunge": -0.60, "plunges": -0.60, "crash": -0.65, "slump": -0.50, "slumps": -0.50,
    "drop": -0.40, "drops": -0.40, "fall": -0.35, "falls": -0.35, "decline": -0.40, "declines": -0.40,
    "bearish": -0.60, "sell": -0.45, "selloff": -0.55, "underweight": -0.45, "cut": -0.35,
    "cuts": -0.35, "warning": -0.45, "warns": -0.45, "risk": -0.25, "risks": -0.25,
    "lawsuit": -0.50, "probe": -0.45, "investigation": -0.45, "antitrust": -0.45, "ban": -0.50,
    "tariff": -0.40, "tariffs": -0.40, "sanction": -0.45, "recall": -0.45, "loss": -0.40,
    "losses": -0.40, "weak": -0.35, "weaker": -0.40, "slowdown": -0.40, "slowing": -0.35,
    "fear": -0.40, "fears": -0.40, "concern": -0.30, "concerns": -0.30, "volatility": -0.20,
    "recession": -0.45, "inflation": -0.25, "layoff": -0.40, "layoffs": -0.40, "delay": -0.35, "delays": -0.35,
    "overvalued": -0.45, "bubble": -0.50, "tumble": -0.55, "tumbles": -0.55, "sink": -0.50,
    "sinks": -0.50, "retreat": -0.35, "headwind": -0.40, "headwinds": -0.40, "downside": -0.45,
    "pressure": -0.30, "debt": -0.25, "deficit": -0.30, "shortfall": -0.45, "lower": -0.25,
    "下跌": -0.45, "大跌": -0.55, "利空": -0.55, "看跌": -0.60, "承压": -0.35, "下调": -0.45, "调查": -0.45,
}

TOPIC_RULES: List[Tuple[str, List[str]]] = [
    ("财报业绩", ["earnings", "revenue", "eps", "quarter", "q1", "q2", "q3", "q4", "guidance", "profit", "margin", "财报"]),
    ("AI与算力", ["ai", "chip", "gpu", "data center", "cloud", "model", "semiconductor", "openai", "blackwell", "算力"]),
    ("机构评级", ["analyst", "wall street", "price target", "upgrade", "downgrade", "rating", "goldman", "morgan", "jpmorgan"]),
    ("宏观政策", ["fed", "rate", "inflation", "cpi", "tariff", "treasury", "yield", "economy", "gdp", "recession"]),
    ("监管合规", ["sec", "antitrust", "lawsuit", "regulation", "probe", "ban", "china", "export", "court"]),
    ("资本运作", ["buyback", "dividend", "merger", "acquisition", "ipo", "split", "stake", "deal", "partnership"]),
    ("技术走势", ["rally", "breakout", "support", "resistance", "all-time high", "correction", "selloff", "volume"]),
]


class AIService:
    """Multi-provider AI Financial Analyst implementing analyze_news_sentiment, generate_market_summary & generate_trade_signal."""

    def active_model_label(self) -> str:
        if settings.get_provider("OPENAI_API_KEY"):
            return f"OpenAI ({settings.get_provider('OPENAI_MODEL', 'gpt-4o-mini')})"
        if settings.get_provider("GEMINI_API_KEY"):
            return f"Gemini ({settings.get_provider('GEMINI_MODEL', 'gemini-2.5-flash')})"
        return "MarketPulse-QuantNLP-v2 (内置金融情绪引擎)"

    # ------------------------------------------------------------------
    # Method 1: analyze_news_sentiment (per article)
    # ------------------------------------------------------------------
    def analyze_news_sentiment(self, article: Dict[str, Any], market: Dict[str, Any]) -> Dict[str, Any]:
        # Try LLM provider first if configured
        llm_res = self._try_llm_article_sentiment(article, market)
        if llm_res:
            return llm_res
        return self._quant_nlp_article_sentiment(article, market)

    def _quant_nlp_article_sentiment(self, article: Dict[str, Any], market: Dict[str, Any]) -> Dict[str, Any]:
        title = article.get("title", "")
        summary = article.get("summary", "")
        text = f"{title}. {summary}".lower()
        tokens = re.findall(r"[a-zA-Z0-9\u4e00-\u9fff-]+", text)

        score = 0.0
        hits_pos: List[str] = []
        hits_neg: List[str] = []
        negators = {"not", "no", "never", "despite", "without", "fails", "failed", "unlikely", "easing", "eases"}

        if "buys back" in text or "buy back" in text:
            score += 0.45
        if "inflation cools" in text or "inflation eases" in text:
            score += 0.65

        for idx, tok in enumerate(tokens):
            window_prev = set(tokens[max(0, idx - 3):idx])
            negated = bool(window_prev & negators)
            if tok in BULLISH_TERMS:
                val = BULLISH_TERMS[tok] * (-0.5 if negated else 1.0)
                score += val
                if val > 0:
                    hits_pos.append(tok)
                else:
                    hits_neg.append(f"not-{tok}")
            elif tok in BEARISH_TERMS:
                val = BEARISH_TERMS[tok] * (-0.6 if negated else 1.0)
                score += val
                if val < 0:
                    hits_neg.append(tok)
                else:
                    hits_pos.append(f"relief-{tok}")

        title_lower = title.lower()
        title_tokens = re.findall(r"[a-zA-Z0-9\u4e00-\u9fff-]+", title_lower)
        for idx, tok in enumerate(title_tokens):
            t_neg = bool(set(title_tokens[max(0, idx - 3):idx]) & negators)
            if tok in BULLISH_TERMS:
                score += BULLISH_TERMS[tok] * (-0.2 if t_neg else 0.35)
            elif tok in BEARISH_TERMS:
                score += BEARISH_TERMS[tok] * (-0.25 if t_neg else 0.35)

        # Normalize to [-0.95, 0.95]
        normalized = max(-0.95, min(0.95, round(score / 1.45, 3)))

        if normalized >= 0.14:
            label = "Bullish"
        elif normalized <= -0.14:
            label = "Bearish"
        else:
            label = "Neutral"

        # Extract topics
        topics: List[str] = []
        for topic_name, kws in TOPIC_RULES:
            if any(kw in text for kw in kws):
                topics.append(topic_name)
        if not topics:
            topics = ["市场动态"]
        topics = topics[:3]

        signal_strength = abs(normalized)
        confidence = round(min(0.94, 0.58 + signal_strength * 0.38), 2)
        if signal_strength >= 0.45 or any(t in topics for t in ("财报业绩", "宏观政策", "监管合规")):
            impact = "High"
        elif signal_strength >= 0.20:
            impact = "Medium"
        else:
            impact = "Low"

        sym = market.get("symbol", "")
        if label == "Bullish":
            reason = f"偏多催化（{', '.join(topics)}）：标题与正文释放积极信号，有助于提振 {sym} 短期估值与买盘预期。"
        elif label == "Bearish":
            reason = f"偏空扰动（{', '.join(topics)}）：报道涉及风险/承压因子，可能对 {sym} 短期情绪与波动率带来压制。"
        else:
            reason = f"中性观察（{', '.join(topics)}）：信息偏陈述性或多空信号均衡，对 {sym} 短期方向性影响有限。"

        return {
            "news_id": article["id"],
            "market_id": article["market_id"],
            "sentiment_label": label,
            "sentiment_score": normalized,
            "confidence": confidence,
            "impact_level": impact,
            "ai_reasoning": reason,
            "key_topics": topics,
            "model_used": "MarketPulse-QuantNLP-v2",
        }

    # ------------------------------------------------------------------
    # Method 2: generate_trade_signal (multi-factor quantitative fusion)
    # ------------------------------------------------------------------
    def generate_trade_signal(
        self,
        sentiment_score: float,
        metrics: Dict[str, Any],
    ) -> Tuple[str, str, float]:
        """Fuse AI news sentiment (55%) + Technical MA trend (25%) + RSI/Momentum (20%)."""
        price = float(metrics.get("index_price") or 0)
        ma_5 = float(metrics.get("ma_5") or price)
        ma_20 = float(metrics.get("ma_20") or price)
        rsi = float(metrics.get("rsi_14") or 50.0)
        chg_pct = float(metrics.get("change_percent") or 0.0)
        vol = float(metrics.get("volatility_pct") or 20.0)

        # Trend factor in [-1, 1]
        trend_score = 0.0
        if ma_20 > 0 and price > 0:
            diff_20 = (price - ma_20) / ma_20
            trend_score += max(-0.6, min(0.6, diff_20 * 12.0))
        if ma_5 > 0 and ma_20 > 0:
            trend_score += 0.35 if ma_5 >= ma_20 else -0.35
        trend_score = max(-1.0, min(1.0, trend_score))

        # RSI / Momentum factor in [-1, 1]
        mom_score = max(-0.7, min(0.7, chg_pct / 4.0))
        if rsi < 32:
            mom_score += 0.35  # Oversold bounce bias
        elif rsi > 74:
            mom_score -= 0.30  # Overbought caution
        mom_score = max(-1.0, min(1.0, mom_score))

        composite = 0.55 * sentiment_score + 0.25 * trend_score + 0.20 * mom_score
        composite = round(max(-1.0, min(1.0, composite)), 3)

        if composite >= 0.38:
            signal = "STRONG BUY"
        elif composite >= 0.14:
            signal = "BUY"
        elif composite <= -0.38:
            signal = "STRONG SELL"
        elif composite <= -0.14:
            signal = "SELL"
        else:
            signal = "HOLD"

        # Risk level based on volatility + extreme RSI + negative sentiment
        if vol >= 42.0 or abs(chg_pct) >= 4.5 or rsi >= 78 or rsi <= 22:
            risk = "High"
        elif vol >= 24.0 or abs(chg_pct) >= 2.0 or sentiment_score <= -0.25:
            risk = "Medium"
        else:
            risk = "Low"

        return signal, risk, composite

    # ------------------------------------------------------------------
    # Method 3: generate_market_summary (executive AI investment report)
    # ------------------------------------------------------------------
    def generate_market_summary(
        self,
        market: Dict[str, Any],
        metrics: Dict[str, Any],
        analyzed_news: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        llm_summary = self._try_llm_market_summary(market, metrics, analyzed_news)
        if llm_summary:
            return llm_summary
        return self._quant_market_summary(market, metrics, analyzed_news)

    def _quant_market_summary(
        self,
        market: Dict[str, Any],
        metrics: Dict[str, Any],
        analyzed_news: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        sym = market["symbol"]
        dname = market["display_name"]
        price = float(metrics.get("index_price") or 0)
        chg_pct = float(metrics.get("change_percent") or 0)
        sent_label = metrics.get("sentiment_label", "Neutral")
        sent_score = float(metrics.get("sentiment_score") or 0)
        conf = int(round(float(metrics.get("confidence_score") or 0.65) * 100))
        rsi = float(metrics.get("rsi_14") or 50.0)
        ma_5 = float(metrics.get("ma_5") or price)
        ma_20 = float(metrics.get("ma_20") or price)
        vol = float(metrics.get("volatility_pct") or 20.0)
        signal = metrics.get("trade_signal", "HOLD")
        risk = metrics.get("risk_level", "Medium")
        currency = market.get("currency", "USD")

        sent_cn = {"Bullish": "偏多看涨", "Bearish": "偏空承压", "Neutral": "中性震荡"}.get(sent_label, "中性震荡")
        trend_pos = "站稳 20 周期均线上方，短中期多头结构占优" if price >= ma_20 and ma_20 > 0 else "位于 20 周期均线下方，短期仍处整理或筑底阶段"
        rsi_desc = (
            f"RSI(14) 达 {rsi:.1f}（偏超买区，需防冲高回落）"
            if rsi >= 70
            else f"RSI(14) 为 {rsi:.1f}（偏超卖区，具备反弹赔率）"
            if rsi <= 32
            else f"RSI(14) 为 {rsi:.1f}（处于健康动能区间）"
        )

        bull_news = [n for n in analyzed_news if n.get("sentiment_label") == "Bullish"]
        bear_news = [n for n in analyzed_news if n.get("sentiment_label") == "Bearish"]

        summary_text = (
            f"综合最新 {len(analyzed_news)} 条实时财经资讯与量价技术指标，{dname} 当前报 {price:,.2f} {currency}（{chg_pct:+.2f}%），"
            f"AI 市场情绪判定为【{sent_cn}】（综合情绪分 {sent_score:+.2f}，置信度 {conf}%）。"
            f"技术面上价格{trend_pos}，{rsi_desc}，年化波动率约 {vol:.1f}%，当前多因子交易信号为 {signal}。"
        )

        bullish_factors: List[str] = []
        for n in bull_news[:2]:
            bullish_factors.append(f"资讯利好：{n['title'][:68]}")
        if price >= ma_20 and ma_20 > 0:
            bullish_factors.append(f"均线多头支撑：现价 {price:,.2f} 高于 MA20（{ma_20:,.2f}），短线趋势偏强")
        if rsi <= 35:
            bullish_factors.append(f"超卖修复弹性：RSI(14) 降至 {rsi:.1f}，均值回归动能积聚")
        if not bullish_factors:
            bullish_factors.append(f"资金关注度维持高位，{sym} 流动性充足且基本面逻辑稳定")

        bearish_factors: List[str] = []
        for n in bear_news[:2]:
            bearish_factors.append(f"资讯扰动：{n['title'][:68]}")
        if price < ma_20 and ma_20 > 0:
            bearish_factors.append(f"均线反压：现价低于 MA20（{ma_20:,.2f}），上行需成交量配合突破")
        if rsi >= 70:
            bearish_factors.append(f"短线过热：RSI(14)={rsi:.1f} 接近超买阈值，追高盈亏比下降")
        if vol >= 35:
            bearish_factors.append(f"波动率偏高（{vol:.1f}%），日内回撤幅度可能放大")
        if not bearish_factors:
            bearish_factors.append("宏观利率预期与大盘轮动仍可能引发阶段性估值波动")

        risk_cn = {"Low": "低风险", "Medium": "中等风险", "High": "高波动风险"}.get(risk, "中等风险")
        key_risks = f"当前风险评级【{risk_cn}】：重点防范高波动期情绪反转、业绩/宏观事件落地后的“买预期卖事实”回撤。"

        if signal in ("STRONG BUY", "BUY"):
            trend_outlook = f"基于日线技术结构，短中期偏向震荡上行，可观察 5 日均线（{ma_5:,.2f}）与 20 日均线（{ma_20:,.2f}）支撑。"
            action_plan = f"研究参考（非投资建议）：模拟策略可关注回踩 {ma_5:,.2f} 附近分批观察，若跌破 {ma_20 * 0.97:,.2f} 需注意风控止损。"
        elif signal in ("STRONG SELL", "SELL"):
            trend_outlook = f"短期空头情绪占主导，价格重返 20 日均线（{ma_20:,.2f}）上方前偏向防御结构。"
            action_plan = "研究参考（非投资建议）：模拟策略建议控制仓位，等待情绪分回升至 0 轴上方及企稳信号。"
        else:
            trend_outlook = f"多空分歧阶段，预计在 {ma_20 * 0.97:,.2f} - {ma_20 * 1.04:,.2f} 区间内震荡博弈，等待新催化打破平衡。"
            action_plan = "研究参考（非投资建议）：以观望与区间跟踪为主，可设置价格/情绪预警等待信号明确。"

        return {
            "summary_text": summary_text,
            "bullish_factors": bullish_factors[:3],
            "bearish_factors": bearish_factors[:3],
            "key_risks": key_risks,
            "trend_outlook": trend_outlook,
            "action_plan": action_plan,
            "sentiment_label": sent_label,
            "trade_signal": signal,
            "model_used": "MarketPulse-QuantNLP-v2",
        }

    # ------------------------------------------------------------------
    # Optional External LLM Integrations (OpenAI / Gemini)
    # ------------------------------------------------------------------
    def _call_llm_json(self, system_prompt: str, user_prompt: str) -> Optional[Tuple[Dict[str, Any], str]]:
        openai_key = settings.get_provider("OPENAI_API_KEY")
        if openai_key:
            model = settings.get_provider("OPENAI_MODEL", "gpt-4o-mini")
            payload = json.dumps(
                {
                    "model": model,
                    "temperature": 0.2,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                }
            ).encode("utf-8")
            req = urllib.request.Request(
                "https://api.openai.com/v1/chat/completions",
                data=payload,
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {openai_key}"},
            )
            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                content = data["choices"][0]["message"]["content"]
                return json.loads(content), f"OpenAI/{model}"
            except Exception:
                pass

        gemini_key = settings.get_provider("GEMINI_API_KEY")
        if gemini_key:
            model = settings.get_provider("GEMINI_MODEL", "gemini-2.5-flash")
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={gemini_key}"
            payload = json.dumps(
                {
                    "systemInstruction": {"parts": [{"text": system_prompt}]},
                    "contents": [{"parts": [{"text": user_prompt}]}],
                    "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"},
                }
            ).encode("utf-8")
            req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                text = data["candidates"][0]["content"]["parts"][0]["text"]
                return json.loads(text), f"Gemini/{model}"
            except Exception:
                pass

        return None

    def _try_llm_article_sentiment(self, article: Dict[str, Any], market: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if not settings.get_provider("OPENAI_API_KEY") and not settings.get_provider("GEMINI_API_KEY"):
            return None
        sys_p = (
            "You are an expert institutional financial analyst. Analyze the stock news article and return JSON with keys: "
            "sentiment_label ('Bullish'|'Neutral'|'Bearish'), sentiment_score (float -1.0 to 1.0), "
            "confidence (float 0.5 to 0.99), impact_level ('High'|'Medium'|'Low'), "
            "ai_reasoning (concise Chinese sentence <= 55 chars), key_topics (array of 1-3 short Chinese tags)."
        )
        usr_p = f"Ticker: {market['symbol']} ({market['name']})\nTitle: {article['title']}\nSummary: {article.get('summary', '')}"
        res = self._call_llm_json(sys_p, usr_p)
        if not res:
            return None
        parsed, model_name = res
        label = parsed.get("sentiment_label", "Neutral")
        if label not in ("Bullish", "Neutral", "Bearish"):
            label = "Neutral"
        return {
            "news_id": article["id"],
            "market_id": article["market_id"],
            "sentiment_label": label,
            "sentiment_score": max(-1.0, min(1.0, float(parsed.get("sentiment_score", 0.0)))),
            "confidence": max(0.5, min(0.99, float(parsed.get("confidence", 0.75)))),
            "impact_level": parsed.get("impact_level", "Medium"),
            "ai_reasoning": str(parsed.get("ai_reasoning", "AI 综合新闻语境完成情绪评估"))[:180],
            "key_topics": parsed.get("key_topics", ["市场动态"])[:3],
            "model_used": model_name,
        }

    def _try_llm_market_summary(
        self, market: Dict[str, Any], metrics: Dict[str, Any], analyzed_news: List[Dict[str, Any]]
    ) -> Optional[Dict[str, Any]]:
        if not settings.get_provider("OPENAI_API_KEY") and not settings.get_provider("GEMINI_API_KEY"):
            return None
        sys_p = (
            "You are a chief investment strategist. Return JSON in Chinese with keys: "
            "summary_text (2-3 sentences), bullish_factors (array of 2-3 strings), "
            "bearish_factors (array of 2-3 strings), key_risks (1 sentence), "
            "trend_outlook (1 sentence), action_plan (1 concrete strategy sentence)."
        )
        headlines = "\n".join(
            f"- [{n.get('sentiment_label','Neutral')} {n.get('sentiment_score',0):+.2f}] {n['title']}"
            for n in analyzed_news[:8]
        )
        usr_p = (
            f"Asset: {market['display_name']} ({market['symbol']})\n"
            f"Price: {metrics.get('index_price')} ({metrics.get('change_percent')}%)\n"
            f"RSI-14: {metrics.get('rsi_14')}, MA5: {metrics.get('ma_5')}, MA20: {metrics.get('ma_20')}, Vol: {metrics.get('volatility_pct')}%\n"
            f"Aggregated Sentiment: {metrics.get('sentiment_label')} ({metrics.get('sentiment_score')}), Signal: {metrics.get('trade_signal')}\n"
            f"Recent Headlines:\n{headlines}"
        )
        res = self._call_llm_json(sys_p, usr_p)
        if not res:
            return None
        parsed, model_name = res
        return {
            "summary_text": str(parsed.get("summary_text", "")),
            "bullish_factors": parsed.get("bullish_factors", [])[:3],
            "bearish_factors": parsed.get("bearish_factors", [])[:3],
            "key_risks": str(parsed.get("key_risks", "")),
            "trend_outlook": str(parsed.get("trend_outlook", "")),
            "action_plan": str(parsed.get("action_plan", "")),
            "sentiment_label": metrics.get("sentiment_label", "Neutral"),
            "trade_signal": metrics.get("trade_signal", "HOLD"),
            "model_used": model_name,
        }


ai_service = AIService()
