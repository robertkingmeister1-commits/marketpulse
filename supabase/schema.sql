-- ============================================================================
-- MarketPulse AI - Complete PostgreSQL / Supabase Database Schema
-- 7 Core Market/AI Tables + 7 Micro-SaaS/Trading Tables + Full RLS & FK Indexes
-- ============================================================================

-- 1. Core Table: markets
CREATE TABLE IF NOT EXISTS public.markets (
    id TEXT PRIMARY KEY,
    symbol TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    display_name TEXT NOT NULL,
    exchange TEXT NOT NULL DEFAULT 'NASDAQ',
    asset_type TEXT NOT NULL DEFAULT 'STOCK',
    currency TEXT NOT NULL DEFAULT 'USD',
    sector TEXT NOT NULL DEFAULT 'Technology',
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 2. Core Table: market_ticks
CREATE TABLE IF NOT EXISTS public.market_ticks (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    market_id TEXT NOT NULL REFERENCES public.markets(id) ON DELETE CASCADE,
    price DOUBLE PRECISION NOT NULL,
    open_price DOUBLE PRECISION,
    high_price DOUBLE PRECISION,
    low_price DOUBLE PRECISION,
    prev_close DOUBLE PRECISION,
    change_amount DOUBLE PRECISION NOT NULL DEFAULT 0,
    change_percent DOUBLE PRECISION NOT NULL DEFAULT 0,
    volume BIGINT NOT NULL DEFAULT 0,
    timeframe TEXT NOT NULL DEFAULT '5d',
    captured_at TIMESTAMPTZ NOT NULL,
    UNIQUE(market_id, timeframe, captured_at)
);
CREATE INDEX IF NOT EXISTS idx_market_ticks_lookup
    ON public.market_ticks (market_id, timeframe, captured_at DESC);

-- 3. Core Table: news_raw
CREATE TABLE IF NOT EXISTS public.news_raw (
    id TEXT PRIMARY KEY,
    market_id TEXT NOT NULL REFERENCES public.markets(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'Market Feed',
    url TEXT NOT NULL,
    published_at TIMESTAMPTZ NOT NULL,
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(market_id, url)
);
CREATE INDEX IF NOT EXISTS idx_news_raw_market
    ON public.news_raw (market_id, published_at DESC);

-- 4. Core Table: news_ai_analysis
CREATE TABLE IF NOT EXISTS public.news_ai_analysis (
    id TEXT PRIMARY KEY,
    news_id TEXT NOT NULL UNIQUE REFERENCES public.news_raw(id) ON DELETE CASCADE,
    market_id TEXT NOT NULL REFERENCES public.markets(id) ON DELETE CASCADE,
    sentiment_label TEXT NOT NULL CHECK (sentiment_label IN ('Bullish', 'Neutral', 'Bearish')),
    sentiment_score DOUBLE PRECISION NOT NULL,
    confidence DOUBLE PRECISION NOT NULL,
    impact_level TEXT NOT NULL DEFAULT 'Medium',
    ai_reasoning TEXT NOT NULL,
    key_topics JSONB NOT NULL DEFAULT '[]'::jsonb,
    model_used TEXT NOT NULL DEFAULT 'MarketPulse-QuantNLP-v2',
    analyzed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_news_ai_market
    ON public.news_ai_analysis (market_id, analyzed_at DESC);

-- 5. Core Table: market_metrics_latest
CREATE TABLE IF NOT EXISTS public.market_metrics_latest (
    market_id TEXT PRIMARY KEY REFERENCES public.markets(id) ON DELETE CASCADE,
    index_price DOUBLE PRECISION NOT NULL,
    prev_close DOUBLE PRECISION NOT NULL DEFAULT 0,
    change_amount DOUBLE PRECISION NOT NULL DEFAULT 0,
    change_percent DOUBLE PRECISION NOT NULL DEFAULT 0,
    day_high DOUBLE PRECISION NOT NULL DEFAULT 0,
    day_low DOUBLE PRECISION NOT NULL DEFAULT 0,
    volume BIGINT NOT NULL DEFAULT 0,
    sentiment_label TEXT NOT NULL DEFAULT 'Neutral',
    sentiment_score DOUBLE PRECISION NOT NULL DEFAULT 0,
    confidence_score DOUBLE PRECISION NOT NULL DEFAULT 0.5,
    rsi_14 DOUBLE PRECISION NOT NULL DEFAULT 50,
    ma_5 DOUBLE PRECISION NOT NULL DEFAULT 0,
    ma_20 DOUBLE PRECISION NOT NULL DEFAULT 0,
    volatility_pct DOUBLE PRECISION NOT NULL DEFAULT 0,
    trade_signal TEXT NOT NULL DEFAULT 'HOLD',
    risk_level TEXT NOT NULL DEFAULT 'Medium',
    news_count INTEGER NOT NULL DEFAULT 0,
    bullish_count INTEGER NOT NULL DEFAULT 0,
    bearish_count INTEGER NOT NULL DEFAULT 0,
    neutral_count INTEGER NOT NULL DEFAULT 0,
    market_state TEXT NOT NULL DEFAULT 'CLOSED',
    quote_timestamp TIMESTAMPTZ,
    data_source TEXT NOT NULL DEFAULT 'Yahoo Finance (Dev/Research)',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 6. Core Table: ai_summaries
CREATE TABLE IF NOT EXISTS public.ai_summaries (
    id TEXT PRIMARY KEY,
    market_id TEXT NOT NULL REFERENCES public.markets(id) ON DELETE CASCADE,
    summary_text TEXT NOT NULL,
    bullish_factors JSONB NOT NULL DEFAULT '[]'::jsonb,
    bearish_factors JSONB NOT NULL DEFAULT '[]'::jsonb,
    key_risks TEXT NOT NULL DEFAULT '',
    trend_outlook TEXT NOT NULL DEFAULT '',
    action_plan TEXT NOT NULL DEFAULT '',
    sentiment_label TEXT NOT NULL DEFAULT 'Neutral',
    trade_signal TEXT NOT NULL DEFAULT 'HOLD',
    model_used TEXT NOT NULL DEFAULT 'MarketPulse-QuantNLP-v2',
    generated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_ai_summaries_market
    ON public.ai_summaries (market_id, generated_at DESC);

-- 7. Core Table: system_runs
CREATE TABLE IF NOT EXISTS public.system_runs (
    id TEXT PRIMARY KEY,
    job_type TEXT NOT NULL,
    trigger_source TEXT NOT NULL DEFAULT 'cron',
    status TEXT NOT NULL,
    records_processed INTEGER NOT NULL DEFAULT 0,
    details TEXT NOT NULL DEFAULT '',
    error_message TEXT NOT NULL DEFAULT '',
    duration_ms INTEGER NOT NULL DEFAULT 0,
    started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_system_runs_started
    ON public.system_runs (started_at DESC);

-- 8. SaaS Table: users
CREATE TABLE IF NOT EXISTS public.users (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'user',
    plan TEXT NOT NULL DEFAULT 'pro',
    api_key TEXT NOT NULL UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 9. SaaS Table: watchlists
CREATE TABLE IF NOT EXISTS public.watchlists (
    user_id TEXT NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    market_id TEXT NOT NULL REFERENCES public.markets(id) ON DELETE CASCADE,
    added_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (user_id, market_id)
);
CREATE INDEX IF NOT EXISTS idx_watchlists_market ON public.watchlists (market_id);

-- 10. SaaS Table: price_alerts
CREATE TABLE IF NOT EXISTS public.price_alerts (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    market_id TEXT NOT NULL REFERENCES public.markets(id) ON DELETE CASCADE,
    alert_type TEXT NOT NULL,
    threshold DOUBLE PRECISION NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    triggered_at TIMESTAMPTZ,
    note TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_price_alerts_user ON public.price_alerts (user_id);
CREATE INDEX IF NOT EXISTS idx_price_alerts_market ON public.price_alerts (market_id);

-- 11. Paper Trading: paper_accounts
CREATE TABLE IF NOT EXISTS public.paper_accounts (
    user_id TEXT PRIMARY KEY REFERENCES public.users(id) ON DELETE CASCADE,
    cash_balance DOUBLE PRECISION NOT NULL DEFAULT 100000.0,
    initial_capital DOUBLE PRECISION NOT NULL DEFAULT 100000.0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 12. Paper Trading: paper_positions
CREATE TABLE IF NOT EXISTS public.paper_positions (
    user_id TEXT NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    market_id TEXT NOT NULL REFERENCES public.markets(id) ON DELETE CASCADE,
    quantity DOUBLE PRECISION NOT NULL DEFAULT 0,
    avg_cost DOUBLE PRECISION NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (user_id, market_id)
);
CREATE INDEX IF NOT EXISTS idx_paper_positions_market ON public.paper_positions (market_id);

-- 13. Paper Trading: paper_trades
CREATE TABLE IF NOT EXISTS public.paper_trades (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    market_id TEXT NOT NULL REFERENCES public.markets(id) ON DELETE CASCADE,
    side TEXT NOT NULL CHECK (side IN ('BUY', 'SELL')),
    quantity DOUBLE PRECISION NOT NULL,
    price DOUBLE PRECISION NOT NULL,
    total_value DOUBLE PRECISION NOT NULL,
    sentiment_at_trade TEXT NOT NULL DEFAULT 'Neutral',
    signal_at_trade TEXT NOT NULL DEFAULT 'HOLD',
    realized_pnl DOUBLE PRECISION NOT NULL DEFAULT 0,
    executed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_paper_trades_user ON public.paper_trades (user_id, executed_at DESC);
CREATE INDEX IF NOT EXISTS idx_paper_trades_market ON public.paper_trades (market_id);

-- 14. Dynamic Runtime Provider Configs (server-only)
CREATE TABLE IF NOT EXISTS public.provider_configs (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Enable Row Level Security on ALL 14 public tables
ALTER TABLE public.markets ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.market_ticks ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.news_raw ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.news_ai_analysis ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.market_metrics_latest ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.ai_summaries ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.system_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.users ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.watchlists ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.price_alerts ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.paper_accounts ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.paper_positions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.paper_trades ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.provider_configs ENABLE ROW LEVEL SECURITY;

-- Public read-only access for the 7 market intelligence tables
CREATE POLICY "Public read markets" ON public.markets FOR SELECT TO anon, authenticated USING (true);
CREATE POLICY "Public read market_ticks" ON public.market_ticks FOR SELECT TO anon, authenticated USING (true);
CREATE POLICY "Public read news_raw" ON public.news_raw FOR SELECT TO anon, authenticated USING (true);
CREATE POLICY "Public read news_ai_analysis" ON public.news_ai_analysis FOR SELECT TO anon, authenticated USING (true);
CREATE POLICY "Public read market_metrics_latest" ON public.market_metrics_latest FOR SELECT TO anon, authenticated USING (true);
CREATE POLICY "Public read ai_summaries" ON public.ai_summaries FOR SELECT TO anon, authenticated USING (true);
CREATE POLICY "Public read system_runs" ON public.system_runs FOR SELECT TO anon, authenticated USING (true);
