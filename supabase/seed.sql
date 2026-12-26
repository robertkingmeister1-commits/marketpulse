-- Seed initial tracked global markets & flagship tech/crypto instruments
INSERT INTO public.markets (id, symbol, name, display_name, exchange, asset_type, currency, sector, is_active) VALUES
  ('mkt_gspc', '^GSPC',   'S&P 500 Index',        '标普 500 指数',    'INDEX',  'INDEX',  'USD', 'Broad Market',  TRUE),
  ('mkt_ixic', '^IXIC',   'NASDAQ Composite',     '纳斯达克综合指数',  'INDEX',  'INDEX',  'USD', 'Technology',    TRUE),
  ('mkt_nvda', 'NVDA',    'NVIDIA Corporation',   '英伟达 (NVDA)',    'NASDAQ', 'STOCK',  'USD', 'Semiconductors', TRUE),
  ('mkt_aapl', 'AAPL',    'Apple Inc.',           '苹果 (AAPL)',      'NASDAQ', 'STOCK',  'USD', 'Consumer Tech', TRUE),
  ('mkt_tsla', 'TSLA',    'Tesla, Inc.',          '特斯拉 (TSLA)',    'NASDAQ', 'STOCK',  'USD', 'EV & Energy',   TRUE),
  ('mkt_msft', 'MSFT',    'Microsoft Corp.',      '微软 (MSFT)',      'NASDAQ', 'STOCK',  'USD', 'Cloud & AI',    TRUE),
  ('mkt_btc',  'BTC-USD', 'Bitcoin USD',          '比特币 (BTC)',     'CRYPTO', 'CRYPTO', 'USD', 'Digital Asset', TRUE),
  ('mkt_0700', '0700.HK', 'Tencent Holdings',     '腾讯控股 (0700)',  'HKEX',   'STOCK',  'HKD', 'Internet',      TRUE)
ON CONFLICT (symbol) DO NOTHING;
