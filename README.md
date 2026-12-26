# MarketPulse AI — 实时行情追踪、AI 市场情绪与投资洞察微型金融 SaaS

基于数据库优先（Database-First）与三层解耦架构（数据采集与后端调度引擎 + 持久化关系数据库 + 交互式 SaaS 看板）构建的微型金融 SaaS 平台。

## 核心能力
- **实时行情追踪与日线量化指标**：支持全球指数、美股/港股龙头、加密资产与自定义代码接入，基于日线精确计算 `RSI-14`、`MA-5`、`MA-20` 与年化波动率，并实时标注交易时段/休市状态。
- **AI 市场情绪与投资洞察**：逐条新闻实体相关性过滤与 AI 情绪评分（Bullish / Neutral / Bearish）、多因子信号融合（STRONG BUY / BUY / HOLD / SELL / STRONG SELL）与结构化投研摘要；默认内置零密钥量化情绪引擎，也可配置 OpenAI / Gemini。
- **数据库优先 + Supabase 云端双写**：本地内置 SQLite WAL 持久化（14 张表），配套 [supabase/schema.sql](supabase/schema.sql) 与 [supabase/seed.sql](supabase/seed.sql)，配置 `SUPABASE_URL` 与 `SUPABASE_SERVICE_ROLE_KEY` 即可同步至云端 PostgreSQL。
- **安全与微型 SaaS 闭环**：严格 Bearer 鉴权与 `admin` / `user` RBAC 权限隔离、Fernet 落库密钥加密、多币种实时汇率换算模拟交易、价格与情绪预警、基于 `X-API-Key` 请求头的对外开放 REST API，以及在线 WAL 备份脚本 [scripts/backup_db.py](scripts/backup_db.py)。

## 快速启动

1. 安装依赖并准备环境变量：

```bash
pip install -r requirements.txt
cp .env.example .env
```

2. 按需在 `.env` 中配置 `AUTH_SECRET` 及初始管理员初始化变量（本仓库**不含任何硬编码默认账号口令**）：

```env
AUTH_SECRET=<your-64-char-hex-secret>
BOOTSTRAP_ADMIN_EMAIL=<your-admin-email>
BOOTSTRAP_ADMIN_PASSWORD=<strong-password-min-8-chars>
```

3. 启动服务：

```bash
python3 run.py
```

访问 `http://localhost:8787`，可通过界面右上角「登录 / 注册」创建独立账户或使用环境变量初始化的管理员账户登录。

## Docker 部署

```bash
cp .env.example .env
docker compose up -d --build
```

## 免责声明
本系统展示的行情数据、AI 市场情绪评分、策略摘要及模拟交易功能仅供研究与教育参考，不构成任何投资建议，也不涉及真实资金交易。对外商业发布请接入持牌商用行情数据源（如 Twelve Data / Polygon.io）。
