# MarketPulse AI — 实时行情追踪与 AI 市场情绪投资洞察微型 SaaS (PRD)

> 架构参考：基于数据库优先（Database-First）+ 三层解耦（数据采集与后端引擎 / 持久化数据库 / 实时交互看板）+ 定时调度与按需 API 编排模式构建。

## 1. 产品目标
构建一个可对外直接使用的金融微型 SaaS（Micro-SaaS）平台，打通「实时行情与财经新闻采集 -> AI 情绪评分与投资洞察生成 -> 持久化后端数据库 -> 多用户模拟交易、预警与对外 API」完整闭环。

## 2. 系统三层架构

```text
[数据源层]                          [后端引擎层 (Backend Engine)]             [持久化数据库层]              [SaaS 前端 & 对外 API]
Yahoo Finance / Alpha Vantage  ---> MarketService  \                       +------------------------+    +-------------------------+
Yahoo RSS / Google News / API  ---> NewsService     +--> Cron Scheduler -->| 7 核心业务表            |<---| 实时看板 (SPA Dashboard)|
OpenAI / Gemini / Quant-NLP    ---> AIService      /     & 编排 REST API   | + 7 SaaS/交易/预警表   |    | 模拟交易台 / 预警中心    |
                                                   |                       | (SQLite / Supabase PG) |    | 对外开放 REST API       |
                                                   +--- Auth / Trading --->+------------------------+    +-------------------------+
```

## 3. 数据库优先设计 (Database-First Schema)

### 核心业务 7 表（严格对齐视频架构）
1. `markets` — 跟踪标的池（股票、指数、加密资产、自定义新增标的，支持 `is_active` 开关）
2. `market_ticks` — 实时与历史 OHLCV 行情切片（价格、涨跌幅、成交量、时间戳）
3. `news_raw` — 原始财经新闻流（标题、摘要、来源、链接、发布时间）
4. `news_ai_analysis` — 逐条新闻 AI 情绪分析结果（Bullish/Neutral/Bearish、分数 -1~1、置信度、AI 推理依据）
5. `market_metrics_latest` — 各标的最新聚合指标（现价、涨跌幅、综合情绪分、置信度、RSI-14、MA-20、波动率、交易信号、风险等级）
6. `ai_summaries` — 市场级 AI 投资洞察报告（核心摘要、看涨催化、看跌风险、趋势展望、操作建议、模型标识）
7. `system_runs` — 定时任务与手动同步审计日志（任务类型、状态、处理条数、耗时、错误信息）

### 微型 SaaS 扩展表
8. `users` — 多用户体系（邮箱、密码哈希、套餐等级 Free/Pro、个人对外 API Key）
9. `watchlists` — 用户自选关注列表
10. `price_alerts` — 价格突破 / AI 情绪反转预警规则与触发状态
11. `paper_accounts` — 模拟交易账户（初始 $100,000 虚拟资金）
12. `paper_positions` — 实时持仓均价与数量
13. `paper_trades` — 模拟买卖成交流水（关联下单时的 AI 情绪信号）
14. `provider_configs` — 动态 API 密钥配置（支持 Supabase、OpenAI、Gemini、Alpha Vantage、NewsAPI）

## 4. 核心编排 API 与定时任务
- **后台 Cron 调度器**：每 5 分钟自动执行行情+新闻入库（`ingestion_job`）与 AI 情绪/洞察计算（`sentiment_job`），所有执行记录写入 `system_runs`。
- **四大核心编排接口（绑定前端 Sync / Recalculate / Regenerate / Status 按钮）**：
  - `POST /api/v1/refresh-data` — 立即拉取活跃标的最新实时行情与财经新闻
  - `POST /api/v1/generate-sentiment` — 对未分析或最新新闻重算 AI 情绪与技术指标融合信号
  - `POST /api/v1/regenerate-summary` — 立即重新生成 AI 投资洞察摘要与操作建议
  - `GET /api/v1/system-status` — 获取调度器状态、数据库各表统计及最近 `system_runs` 执行记录
- **对外开放 SaaS API（通过 `X-API-Key` 鉴权）**：
  - `GET /api/v1/public/markets`
  - `GET /api/v1/public/sentiment?symbol=NVDA`
  - `GET /api/v1/public/signals`
