"""SQLite schema mirroring the Supabase PostgreSQL 14-table architecture 1:1."""

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

-- 1. Core Table: markets
CREATE TABLE IF NOT EXISTS markets (
    id TEXT PRIMARY KEY,
    symbol TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    display_name TEXT NOT NULL,
    exchange TEXT DEFAULT 'NASDAQ',
    asset_type TEXT DEFAULT 'STOCK',
    currency TEXT DEFAULT 'USD',
    sector TEXT DEFAULT 'Technology',
    is_active INTEGER DEFAULT 1,
    created_at TEXT NOT NULL
);

-- 2. Core Table: market_ticks
CREATE TABLE IF NOT EXISTS market_ticks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    market_id TEXT NOT NULL REFERENCES markets(id) ON DELETE CASCADE,
    price REAL NOT NULL,
    open_price REAL,
    high_price REAL,
    low_price REAL,
    prev_close REAL,
    change_amount REAL DEFAULT 0,
    change_percent REAL DEFAULT 0,
    volume INTEGER DEFAULT 0,
    timeframe TEXT DEFAULT '5d',
    captured_at TEXT NOT NULL,
    UNIQUE(market_id, timeframe, captured_at)
);
CREATE INDEX IF NOT EXISTS idx_market_ticks_lookup
    ON market_ticks(market_id, timeframe, captured_at DESC);

-- 3. Core Table: news_raw
CREATE TABLE IF NOT EXISTS news_raw (
    id TEXT PRIMARY KEY,
    market_id TEXT NOT NULL REFERENCES markets(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    summary TEXT DEFAULT '',
    source TEXT DEFAULT 'Market Feed',
    url TEXT NOT NULL,
    published_at TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    UNIQUE(market_id, url)
);
CREATE INDEX IF NOT EXISTS idx_news_raw_market
    ON news_raw(market_id, published_at DESC);

-- 4. Core Table: news_ai_analysis
CREATE TABLE IF NOT EXISTS news_ai_analysis (
    id TEXT PRIMARY KEY,
    news_id TEXT NOT NULL UNIQUE REFERENCES news_raw(id) ON DELETE CASCADE,
    market_id TEXT NOT NULL REFERENCES markets(id) ON DELETE CASCADE,
    sentiment_label TEXT NOT NULL,
    sentiment_score REAL NOT NULL,
    confidence REAL NOT NULL,
    impact_level TEXT DEFAULT 'Medium',
    ai_reasoning TEXT NOT NULL,
    key_topics TEXT DEFAULT '[]',
    model_used TEXT DEFAULT 'MarketPulse-QuantNLP-v2',
    analyzed_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_news_ai_market
    ON news_ai_analysis(market_id, analyzed_at DESC);

-- 5. Core Table: market_metrics_latest
CREATE TABLE IF NOT EXISTS market_metrics_latest (
    market_id TEXT PRIMARY KEY REFERENCES markets(id) ON DELETE CASCADE,
    index_price REAL NOT NULL,
    prev_close REAL DEFAULT 0,
    change_amount REAL DEFAULT 0,
    change_percent REAL DEFAULT 0,
    day_high REAL DEFAULT 0,
    day_low REAL DEFAULT 0,
    volume INTEGER DEFAULT 0,
    sentiment_label TEXT DEFAULT 'Neutral',
    sentiment_score REAL DEFAULT 0,
    confidence_score REAL DEFAULT 0.5,
    rsi_14 REAL DEFAULT 50,
    ma_5 REAL DEFAULT 0,
    ma_20 REAL DEFAULT 0,
    volatility_pct REAL DEFAULT 0,
    trade_signal TEXT DEFAULT 'HOLD',
    risk_level TEXT DEFAULT 'Medium',
    news_count INTEGER DEFAULT 0,
    bullish_count INTEGER DEFAULT 0,
    bearish_count INTEGER DEFAULT 0,
    neutral_count INTEGER DEFAULT 0,
    market_state TEXT DEFAULT 'CLOSED',
    quote_timestamp TEXT DEFAULT '',
    data_source TEXT DEFAULT 'Yahoo Finance (Dev/Research)',
    updated_at TEXT NOT NULL
);

-- 6. Core Table: ai_summaries
CREATE TABLE IF NOT EXISTS ai_summaries (
    id TEXT PRIMARY KEY,
    market_id TEXT NOT NULL REFERENCES markets(id) ON DELETE CASCADE,
    summary_text TEXT NOT NULL,
    bullish_factors TEXT DEFAULT '[]',
    bearish_factors TEXT DEFAULT '[]',
    key_risks TEXT DEFAULT '',
    trend_outlook TEXT DEFAULT '',
    action_plan TEXT DEFAULT '',
    sentiment_label TEXT DEFAULT 'Neutral',
    trade_signal TEXT DEFAULT 'HOLD',
    model_used TEXT DEFAULT 'MarketPulse-QuantNLP-v2',
    generated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ai_summaries_market
    ON ai_summaries(market_id, generated_at DESC);

-- 7. Core Table: system_runs
CREATE TABLE IF NOT EXISTS system_runs (
    id TEXT PRIMARY KEY,
    job_type TEXT NOT NULL,
    trigger_source TEXT DEFAULT 'cron',
    status TEXT NOT NULL,
    records_processed INTEGER DEFAULT 0,
    details TEXT DEFAULT '',
    error_message TEXT DEFAULT '',
    duration_ms INTEGER DEFAULT 0,
    started_at TEXT NOT NULL,
    finished_at TEXT
);

-- 8. SaaS Table: users
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT DEFAULT 'user',
    plan TEXT DEFAULT 'pro',
    api_key TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
);

-- 9. SaaS Table: watchlists
CREATE TABLE IF NOT EXISTS watchlists (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    market_id TEXT NOT NULL REFERENCES markets(id) ON DELETE CASCADE,
    added_at TEXT NOT NULL,
    PRIMARY KEY (user_id, market_id)
);

-- 10. SaaS Table: price_alerts
CREATE TABLE IF NOT EXISTS price_alerts (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    market_id TEXT NOT NULL REFERENCES markets(id) ON DELETE CASCADE,
    alert_type TEXT NOT NULL,
    threshold REAL NOT NULL,
    is_active INTEGER DEFAULT 1,
    triggered_at TEXT,
    note TEXT DEFAULT '',
    created_at TEXT NOT NULL
);

-- 11. Paper Trading: paper_accounts
CREATE TABLE IF NOT EXISTS paper_accounts (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    cash_balance REAL DEFAULT 100000.0,
    initial_capital REAL DEFAULT 100000.0,
    updated_at TEXT NOT NULL
);

-- 12. Paper Trading: paper_positions
CREATE TABLE IF NOT EXISTS paper_positions (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    market_id TEXT NOT NULL REFERENCES markets(id) ON DELETE CASCADE,
    quantity REAL NOT NULL DEFAULT 0,
    avg_cost REAL NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, market_id)
);

-- 13. Paper Trading: paper_trades
CREATE TABLE IF NOT EXISTS paper_trades (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    market_id TEXT NOT NULL REFERENCES markets(id) ON DELETE CASCADE,
    side TEXT NOT NULL,
    quantity REAL NOT NULL,
    price REAL NOT NULL,
    total_value REAL NOT NULL,
    sentiment_at_trade TEXT DEFAULT 'Neutral',
    signal_at_trade TEXT DEFAULT 'HOLD',
    realized_pnl REAL DEFAULT 0,
    executed_at TEXT NOT NULL
);

-- 14. Dynamic Runtime Provider Settings
CREATE TABLE IF NOT EXISTS provider_configs (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

SEED_MARKETS = [
    ("mkt_nvda", "NVDA",    "NVIDIA Corporation", "英伟达 (NVDA)",    "NASDAQ", "STOCK",  "USD", "Semiconductors"),
    ("mkt_gspc", "^GSPC",   "S&P 500 Index",      "标普 500 指数",    "INDEX",  "INDEX",  "USD", "Broad Market"),
    ("mkt_ixic", "^IXIC",   "NASDAQ Composite",   "纳斯达克综合指数",  "INDEX",  "INDEX",  "USD", "Technology"),
    ("mkt_aapl", "AAPL",    "Apple Inc.",         "苹果 (AAPL)",      "NASDAQ", "STOCK",  "USD", "Consumer Tech"),
    ("mkt_tsla", "TSLA",    "Tesla, Inc.",        "特斯拉 (TSLA)",    "NASDAQ", "STOCK",  "USD", "EV & Energy"),
    ("mkt_msft", "MSFT",    "Microsoft Corp.",    "微软 (MSFT)",      "NASDAQ", "STOCK",  "USD", "Cloud & AI"),
    ("mkt_btc",  "BTC-USD", "Bitcoin USD",        "比特币 (BTC)",     "CRYPTO", "CRYPTO", "USD", "Digital Asset"),
    ("mkt_0700", "0700.HK", "Tencent Holdings",   "腾讯控股 (0700)",  "HKEX",   "STOCK",  "HKD", "Internet"),
]
