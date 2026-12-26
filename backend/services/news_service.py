"""Live Financial News Service with Entity Relevance Filtering & Canonical URL Deduplication."""

import email.utils
import html
import json
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any, Dict, List

from backend.config import settings

USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"

# Curated entity alias keywords for high-precision headline relevance filtering
ENTITY_ALIASES: Dict[str, List[str]] = {
    "NVDA": ["nvidia", "nvda", "blackwell", "jensen huang", "geforce", "cuda", "hopper", "rubin"],
    "^GSPC": ["s&p", "s&p 500", "sp500", "wall street", "stock market", "stocks", "fed", "federal reserve", "dow", "economy", "inflation"],
    "^IXIC": ["nasdaq", "tech stocks", "big tech", "wall street", "stock market", "semiconductor", "fed", "magnificent seven"],
    "AAPL": ["apple", "aapl", "iphone", "ipad", "macbook", "tim cook", "airpods", "ios", "app store"],
    "TSLA": ["tesla", "tsla", "elon musk", "cybercab", "cybertruck", "model y", "model 3", "robotaxi", "megapack"],
    "MSFT": ["microsoft", "msft", "azure", "copilot", "nadella", "windows", "xbox", "github"],
    "BTC-USD": ["bitcoin", "btc", "crypto", "cryptocurrency", "satoshi", "spot bitcoin", "halving"],
    "0700.HK": ["tencent", "0700", "wechat", "weixin", "prosus", "pony ma", "tencent holdings"],
}


def _clean_html(text: str) -> str:
    if not text:
        return ""
    stripped = re.sub(r"<[^>]+>", " ", text)
    stripped = html.unescape(stripped)
    return re.sub(r"\s+", " ", stripped).strip()


def _canonicalize_url(raw_url: str) -> str:
    """Strip RSS/UTM tracking parameters so identical articles deduplicate cleanly."""
    try:
        parts = urllib.parse.urlsplit(raw_url.strip())
        qs = urllib.parse.parse_qsl(parts.query, keep_blank_values=False)
        drop_prefixes = ("utm_", ".tsrc", "tsrc", "ref", "tlnk", "guccounter", "guce_")
        filtered = [(k, v) for k, v in qs if not any(k.lower().startswith(p) for p in drop_prefixes)]
        new_query = urllib.parse.urlencode(filtered)
        return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, new_query, ""))
    except Exception:
        return raw_url.strip()


def _parse_pub_date(raw: str) -> str:
    if not raw:
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        dt = email.utils.parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _is_relevant_to_market(article: Dict[str, Any], market: Dict[str, Any]) -> bool:
    """Reject off-topic/cross-contaminated headlines that do not mention the tracked entity."""
    sym = market["symbol"].upper()
    title = (article.get("title") or "").lower()
    summary = (article.get("summary") or "").lower()
    combined = f"{title} {summary}"

    aliases = list(ENTITY_ALIASES.get(sym, []))
    # Dynamically add symbol root & company name words for custom user-added tickers
    base_sym = sym.split(".")[0].split("-")[0].lstrip("^").lower()
    if len(base_sym) >= 2:
        aliases.append(base_sym)
    corp_words = [
        w.lower()
        for w in re.findall(r"[A-Za-z0-9]+", market.get("name", ""))
        if len(w) >= 4 and w.lower() not in {"corp", "corporation", "holdings", "group", "index", "composite", "limited"}
    ]
    aliases.extend(corp_words[:2])

    # Title match is strongest; summary match accepted only if symbol/company explicitly named
    for alias in aliases:
        if re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", title):
            return True
    # Allow explicit ticker/brand mention in summary if it's a stock/crypto (not generic noise)
    if not sym.startswith("^"):
        for alias in aliases[:3]:
            if re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", summary):
                return True
    return False


class NewsService:
    """Ingests entity-verified financial news from live RSS & optional NewsAPI/MarketAux."""

    def fetch_market_news(self, market: Dict[str, Any], limit: int = 12) -> List[Dict[str, Any]]:
        symbol = market["symbol"]
        name = market["name"]
        collected: List[Dict[str, Any]] = []
        seen_urls = set()
        seen_titles = set()

        def _add(items: List[Dict[str, Any]], enforce_relevance: bool = True) -> None:
            for item in items:
                raw_url = item.get("url", "").strip()
                title = item.get("title", "").strip()
                if not raw_url or not title:
                    continue
                canon_url = _canonicalize_url(raw_url)
                norm_title = re.sub(r"\W+", "", title.lower())[:60]
                if canon_url in seen_urls or norm_title in seen_titles:
                    continue
                if enforce_relevance and not _is_relevant_to_market(item, market):
                    continue
                seen_urls.add(canon_url)
                seen_titles.add(norm_title)
                item["url"] = canon_url
                collected.append(item)

        # 1. Optional MarketAux
        maux_key = settings.get_provider("MARKETAUX_API_KEY")
        if maux_key and not symbol.startswith("^"):
            _add(self._fetch_marketaux(symbol, maux_key, limit * 2))

        # 2. Optional NewsAPI.org
        newsapi_key = settings.get_provider("NEWS_API_KEY")
        if newsapi_key and len(collected) < limit:
            _add(self._fetch_newsapi(f'"{name}" OR "{symbol}" stock', newsapi_key, limit * 2))

        # 3. Live Yahoo Finance Ticker RSS (fetch wider pool then filter strictly for relevance!)
        if len(collected) < limit:
            _add(self._fetch_yahoo_rss(symbol, limit * 2), enforce_relevance=True)

        # 4. Live Google News Targeted Financial RSS supplement when filtered Yahoo results < 6
        if len(collected) < 6:
            query_term = name if symbol.startswith("^") else f'"{name.split()[0]}" "{symbol.split(".")[0]}" stock'
            _add(self._fetch_google_news_rss(query_term, limit * 2), enforce_relevance=True)

        collected.sort(key=lambda x: x.get("published_at", ""), reverse=True)
        return collected[:limit]

    def _fetch_yahoo_rss(self, symbol: str, limit: int) -> List[Dict[str, Any]]:
        encoded = urllib.parse.quote(symbol, safe="")
        url = f"https://feeds.finance.yahoo.com/rss/2.0/headline?s={encoded}&region=US&lang=en-US"
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                xml_data = resp.read().decode("utf-8", errors="ignore")
            root = ET.fromstring(xml_data)
        except Exception:
            return []

        items: List[Dict[str, Any]] = []
        for item in root.findall(".//item")[:limit]:
            title = _clean_html(item.findtext("title") or "")
            link = (item.findtext("link") or "").strip()
            desc = _clean_html(item.findtext("description") or "")
            pub = _parse_pub_date(item.findtext("pubDate") or "")
            if not title or not link:
                continue
            items.append(
                {
                    "title": title,
                    "summary": desc[:420],
                    "source": "Yahoo Finance",
                    "url": link,
                    "published_at": pub,
                }
            )
        return items

    def _fetch_google_news_rss(self, query: str, limit: int) -> List[Dict[str, Any]]:
        encoded = urllib.parse.quote(query)
        url = f"https://news.google.com/rss/search?q={encoded}+when:7d&hl=en-US&gl=US&ceid=US:en"
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                xml_data = resp.read().decode("utf-8", errors="ignore")
            root = ET.fromstring(xml_data)
        except Exception:
            return []

        items: List[Dict[str, Any]] = []
        for item in root.findall(".//item")[:limit]:
            raw_title = _clean_html(item.findtext("title") or "")
            source = "Google Finance News"
            if " - " in raw_title:
                parts = raw_title.rsplit(" - ", 1)
                raw_title = parts[0].strip()
                source = parts[1].strip() or source
            link = (item.findtext("link") or "").strip()
            desc = _clean_html(item.findtext("description") or "")
            pub = _parse_pub_date(item.findtext("pubDate") or "")
            if not raw_title or not link:
                continue
            items.append(
                {
                    "title": raw_title,
                    "summary": desc[:380] if desc and desc != raw_title else "",
                    "source": source,
                    "url": link,
                    "published_at": pub,
                }
            )
        return items

    def _fetch_marketaux(self, symbol: str, api_key: str, limit: int) -> List[Dict[str, Any]]:
        encoded = urllib.parse.quote(symbol)
        url = f"https://api.marketaux.com/v1/news/all?symbols={encoded}&filter_entities=true&language=en&limit={limit}&api_token={api_key}"
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception:
            return []
        items: List[Dict[str, Any]] = []
        for art in data.get("data") or []:
            items.append(
                {
                    "title": _clean_html(art.get("title", "")),
                    "summary": _clean_html(art.get("description") or art.get("snippet") or "")[:420],
                    "source": art.get("source") or "MarketAux",
                    "url": art.get("url", ""),
                    "published_at": art.get("published_at") or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                }
            )
        return items

    def _fetch_newsapi(self, query: str, api_key: str, limit: int) -> List[Dict[str, Any]]:
        encoded = urllib.parse.quote(query)
        url = f"https://newsapi.org/v2/everything?q={encoded}&language=en&sortBy=publishedAt&pageSize={limit}&apiKey={api_key}"
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception:
            return []
        items: List[Dict[str, Any]] = []
        for art in data.get("articles") or []:
            items.append(
                {
                    "title": _clean_html(art.get("title", "")),
                    "summary": _clean_html(art.get("description") or "")[:420],
                    "source": (art.get("source") or {}).get("name") or "NewsAPI",
                    "url": art.get("url", ""),
                    "published_at": art.get("publishedAt") or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                }
            )
        return items


news_service = NewsService()
