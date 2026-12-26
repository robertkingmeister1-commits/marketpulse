/* ==========================================================================
   MarketPulse AI Micro-SaaS Frontend Controller
   ========================================================================== */

const state = {
  token: localStorage.getItem("mp_token") || "",
  user: null,
  markets: [],
  activeMarketId: null,
  overview: null,
  timeframe: "5d",
  chartMode: "area",
  newsFilter: "all",
  sidebarFilter: "all",
  deskSide: "BUY",
  portfolio: null,
  systemStatus: null,
  authMode: "login",
  chartHoverIdx: -1,
};

// --------------------------------------------------------------------------
// API Client & Helpers
// --------------------------------------------------------------------------
async function apiFetch(url, options = {}) {
  const headers = { "Content-Type": "application/json", ...(options.headers || {}) };
  if (state.token) {
    headers["Authorization"] = `Bearer ${state.token}`;
  }
  const resp = await fetch(url, { ...options, headers });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(data.error || `请求失败 (${resp.status})`);
  }
  return data;
}

function showToast(msg, type = "success") {
  const wrap = document.getElementById("toast-container");
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = msg;
  wrap.appendChild(el);
  setTimeout(() => el.remove(), 3600);
}

function fmtPrice(v, currency = "USD") {
  if (v === null || v === undefined || isNaN(v)) return "--";
  const num = Number(v);
  const prefix = currency === "USD" ? "$" : currency === "HKD" ? "HK$" : currency === "CNY" ? "¥" : "";
  const decimals = num >= 1000 ? 2 : num >= 10 ? 2 : 4;
  return `${prefix}${num.toLocaleString("en-US", { minimumFractionDigits: decimals, maximumFractionDigits: decimals })}`;
}

function fmtVol(v) {
  if (!v) return "--";
  if (v >= 1e9) return (v / 1e9).toFixed(2) + "B";
  if (v >= 1e6) return (v / 1e6).toFixed(2) + "M";
  if (v >= 1e3) return (v / 1e3).toFixed(1) + "K";
  return String(v);
}

function fmtTimeShort(iso) {
  if (!iso) return "--";
  try {
    const d = new Date(iso);
    return d.toLocaleString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
  } catch {
    return iso;
  }
}

function sentCn(label) {
  return { Bullish: "看涨偏多", Bearish: "看跌承压", Neutral: "中性震荡" }[label] || "中性震荡";
}

function setBtnLoading(btn, loading) {
  if (!btn) return;
  btn.disabled = loading;
  btn.classList.toggle("loading", loading);
}

// --------------------------------------------------------------------------
// Initialization & SSE Live Updates
// --------------------------------------------------------------------------
async function bootstrap() {
  initTheme();
  bindEvents();
  await Promise.all([loadUser(), loadMarkets(), loadPortfolio(), loadSystemStatus()]);
  if (state.markets.length > 0) {
    await selectMarket(state.markets[0].id);
  }
  connectSSE();
  // Periodic UI status countdown tick
  setInterval(() => {
    if (state.systemStatus?.scheduler?.next_run_in_seconds > 0) {
      state.systemStatus.scheduler.next_run_in_seconds -= 1;
      const el = document.getElementById("pipe-next-run");
      if (el) el.textContent = `${state.systemStatus.scheduler.next_run_in_seconds}s`;
    }
  }, 1000);
}

function connectSSE() {
  const pill = document.getElementById("sse-pill");
  const txt = document.getElementById("sse-status-text");
  try {
    const es = new EventSource("/api/v1/stream");
    es.addEventListener("connected", () => {
      txt.textContent = "实时推送在线";
      pill.style.opacity = "1";
    });
    es.addEventListener("market_update", async () => {
      await loadMarkets();
      if (state.activeMarketId) await loadOverview(state.activeMarketId);
      await loadPortfolio();
      await loadSystemStatus();
    });
    es.onerror = () => {
      txt.textContent = "重连中...";
    };
  } catch {
    txt.textContent = "轮询模式";
  }
}

// --------------------------------------------------------------------------
// Data Loaders
// --------------------------------------------------------------------------
async function loadUser() {
  try {
    const res = await apiFetch("/api/v1/auth/me");
    state.user = res.authenticated ? res.user : null;
  } catch {
    state.token = "";
    localStorage.removeItem("mp_token");
    state.user = null;
  }
  renderUserUI();
}

async function loadMarkets() {
  const res = await apiFetch("/api/v1/markets");
  state.markets = res.markets || [];
  if (res.ai_engine) {
    document.getElementById("sidebar-ai-engine").textContent = res.ai_engine;
  }
  if (res.market_data_provider) {
    const badge = document.getElementById("data-source-badge");
    if (badge) badge.textContent = res.market_data_provider.label;
  }
  renderMarketSidebar();
  renderDeskMarketSelect();
}

async function selectMarket(marketId) {
  state.activeMarketId = marketId;
  renderMarketSidebar();
  await loadOverview(marketId);
}

async function loadOverview(marketId) {
  const res = await apiFetch(`/api/v1/markets/${encodeURIComponent(marketId)}/overview?timeframe=${state.timeframe}`);
  state.overview = res;
  renderDashboard();
}

async function loadPortfolio() {
  if (!state.user) {
    state.portfolio = null;
    renderPortfolio();
    return;
  }
  try {
    state.portfolio = await apiFetch("/api/v1/paper-trading/portfolio");
  } catch {
    state.portfolio = null;
  }
  renderPortfolio();
}

async function loadSystemStatus() {
  if (!state.user?.is_admin) {
    state.systemStatus = null;
    renderSystemStatus();
    return;
  }
  try {
    state.systemStatus = await apiFetch("/api/v1/system-status");
  } catch {
    state.systemStatus = null;
  }
  renderSystemStatus();
}

async function loadProviders() {
  if (!state.user?.is_admin) return;
  try {
    const res = await apiFetch("/api/v1/settings/providers");
    const form = document.getElementById("providers-form");
    if (!form) return;
    Object.entries(res.providers || {}).forEach(([key, info]) => {
      const input = form.querySelector(`[name="${key}"]`);
      if (input) {
        input.value = info.is_secret ? "" : info.preview || "";
        input.placeholder = info.configured ? `已配置 (${info.preview})，留空保持不变` : input.placeholder;
      }
    });
  } catch {}
}

// --------------------------------------------------------------------------
// Renderers
// --------------------------------------------------------------------------
function renderUserUI() {
  const u = state.user;
  const keyEl = document.getElementById("dev-api-key");
  const curlEl = document.getElementById("curl-example");
  const origin = window.location.origin;

  if (!u) {
    document.getElementById("user-name").textContent = "登录 / 注册";
    document.getElementById("user-avatar").textContent = "?";
    document.getElementById("user-plan").textContent = "访客预览模式";
    document.getElementById("modal-cur-email").textContent = "未登录（访客预览）";
    document.getElementById("btn-logout").classList.add("hidden");
    if (keyEl) keyEl.textContent = "请先登录后获取您的专属 API Key";
    if (curlEl) curlEl.textContent = `curl -H "X-API-Key: <YOUR_API_KEY>" \\\n  "${origin}/api/v1/public/sentiment?symbol=NVDA"`;
    return;
  }
  document.getElementById("user-name").textContent = u.name;
  document.getElementById("user-avatar").textContent = (u.name || "U")[0].toUpperCase();
  document.getElementById("user-plan").textContent = u.is_admin ? "ADMIN 管理员" : `${u.plan.toUpperCase()} 会员`;
  document.getElementById("modal-cur-email").textContent = `${u.email} (${u.role})`;
  document.getElementById("btn-logout").classList.remove("hidden");

  if (keyEl) keyEl.textContent = u.api_key;
  if (curlEl) {
    curlEl.textContent = `curl -H "X-API-Key: ${u.api_key}" \\\n  "${origin}/api/v1/public/sentiment?symbol=NVDA"`;
  }
}

function renderMarketSidebar() {
  const container = document.getElementById("market-list");
  let list = state.markets;
  if (state.sidebarFilter === "watch") {
    list = list.filter((m) => m.in_watchlist);
  }
  if (!list.length) {
    container.innerHTML = `<div class="empty-hint">${state.sidebarFilter === "watch" ? "暂未收藏自选股，点击标的旁星标添加" : "暂无标的"}</div>`;
    return;
  }
  container.innerHTML = list
    .map((m) => {
      const chg = Number(m.change_percent || 0);
      const cls = chg >= 0 ? "text-bull" : "text-bear";
      const sent = m.sentiment_label || "Neutral";
      const active = m.id === state.activeMarketId ? "active" : "";
      return `
        <div class="market-item ${active}" data-mid="${m.id}">
          <div class="mkt-left">
            <div class="mkt-sym-row">
              <span class="sent-dot ${sent}" title="AI 情绪: ${sentCn(sent)}"></span>
              <span class="mkt-sym">${m.symbol}</span>
              ${m.in_watchlist ? '<span style="color:var(--warn);font-size:11px;">★</span>' : ""}
            </div>
            <div class="mkt-name">${m.display_name}</div>
          </div>
          <div class="mkt-right">
            <span class="mkt-price mono">${m.index_price ? fmtPrice(m.index_price, m.currency) : "--"}</span>
            <span class="mkt-chg mono ${cls}">${chg >= 0 ? "+" : ""}${chg.toFixed(2)}%</span>
          </div>
        </div>
      `;
    })
    .join("");

  container.querySelectorAll(".market-item").forEach((el) => {
    el.addEventListener("click", () => selectMarket(el.dataset.mid));
  });
}

function renderDashboard() {
  const ov = state.overview;
  if (!ov) return;
  const { market, metrics, summary, news, alerts } = ov;
  const m = metrics || {};

  // Hero Header
  document.getElementById("asset-title").textContent = market.display_name;
  document.getElementById("asset-symbol").textContent = market.symbol;
  document.getElementById("asset-exchange").textContent = `${market.exchange} · ${market.asset_type}`;
  const stateEl = document.getElementById("asset-market-state");
  const isOpen = (m.market_state || "").toUpperCase() === "REGULAR";
  stateEl.textContent = isOpen ? "交易时段" : "已休市";
  stateEl.className = `tag-pill state-pill ${isOpen ? "open" : "closed"}`;
  const starBtn = document.getElementById("watchlist-toggle-btn");
  starBtn.textContent = market.in_watchlist ? "★" : "☆";

  document.getElementById("asset-price").textContent = fmtPrice(m.index_price, market.currency);
  const chgPct = Number(m.change_percent || 0);
  const chgAmt = Number(m.change_amount || 0);
  const chgEl = document.getElementById("asset-change");
  chgEl.textContent = `${chgAmt >= 0 ? "+" : ""}${chgAmt.toFixed(2)} (${chgPct >= 0 ? "+" : ""}${chgPct.toFixed(2)}%)`;
  chgEl.className = `hero-change mono ${chgPct >= 0 ? "up" : "down"}`;

  document.getElementById("asset-high").textContent = fmtPrice(m.day_high, market.currency);
  document.getElementById("asset-low").textContent = fmtPrice(m.day_low, market.currency);
  document.getElementById("asset-vol").textContent = fmtVol(m.volume);
  const qtEl = document.getElementById("asset-quote-time");
  if (qtEl) qtEl.textContent = fmtTimeShort(m.quote_timestamp || m.updated_at);
  const dsEl = document.getElementById("data-source-badge");
  if (dsEl && ov.market_data_provider) dsEl.textContent = ov.market_data_provider.label;

  // Indicators
  document.getElementById("ind-rsi").textContent = m.rsi_14 ? Number(m.rsi_14).toFixed(1) : "--";
  document.getElementById("ind-ma5").textContent = fmtPrice(m.ma_5, market.currency);
  document.getElementById("ind-ma20").textContent = fmtPrice(m.ma_20, market.currency);
  document.getElementById("ind-vol").textContent = m.volatility_pct ? `${Number(m.volatility_pct).toFixed(1)}%` : "--";
  const riskMap = { Low: "低风险", Medium: "中等风险", High: "高波动风险" };
  const riskEl = document.getElementById("ind-risk");
  riskEl.textContent = riskMap[m.risk_level] || "中等风险";
  riskEl.className = m.risk_level === "High" ? "text-bear" : m.risk_level === "Low" ? "text-bull" : "";

  // Sentiment Gauge
  const score = Number(m.sentiment_score || 0);
  const label = m.sentiment_label || "Neutral";
  const conf = Math.round(Number(m.confidence_score || 0.65) * 100);
  const signal = m.trade_signal || "HOLD";

  const sigBadge = document.getElementById("ai-trade-signal");
  sigBadge.textContent = signal;
  sigBadge.className = `signal-badge ${signal.replace(/\s+/g, "-")}`;

  const angle = Math.max(-86, Math.min(86, score * 90));
  document.getElementById("gauge-needle").setAttribute("transform", `rotate(${angle} 110 108)`);
  const gLabel = document.getElementById("gauge-sentiment-label");
  gLabel.textContent = sentCn(label);
  gLabel.className = `gauge-label ${label === "Bullish" ? "text-bull" : label === "Bearish" ? "text-bear" : ""}`;
  document.getElementById("gauge-sentiment-score").textContent = `${score >= 0 ? "+" : ""}${score.toFixed(2)}`;
  document.getElementById("gauge-confidence").textContent = `${conf}%`;

  const bull = Number(m.bullish_count || 0);
  const neut = Number(m.neutral_count || 0);
  const bear = Number(m.bearish_count || 0);
  const totalN = Math.max(1, bull + neut + bear);
  document.getElementById("dist-bull").style.width = `${(bull / totalN) * 100}%`;
  document.getElementById("dist-neut").style.width = `${(neut / totalN) * 100}%`;
  document.getElementById("dist-bear").style.width = `${(bear / totalN) * 100}%`;
  document.getElementById("cnt-bull").textContent = bull;
  document.getElementById("cnt-neut").textContent = neut;
  document.getElementById("cnt-bear").textContent = bear;

  // AI Summary Card
  if (summary) {
    document.getElementById("summary-model").textContent = summary.model_used || "QuantNLP-v2";
    document.getElementById("summary-time").textContent = `更新于 ${fmtTimeShort(summary.generated_at)}`;
    document.getElementById("ai-summary-text").textContent = summary.summary_text;
    document.getElementById("ai-bull-factors").innerHTML = (summary.bullish_factors || [])
      .map((f) => `<li>${escapeHtml(f)}</li>`)
      .join("");
    document.getElementById("ai-bear-factors").innerHTML = (summary.bearish_factors || [])
      .map((f) => `<li>${escapeHtml(f)}</li>`)
      .join("");
    document.getElementById("ai-trend-outlook").textContent = summary.trend_outlook || "--";
    document.getElementById("ai-key-risks").textContent = summary.key_risks || "--";
    document.getElementById("ai-action-plan").textContent = summary.action_plan || "--";
  } else {
    document.getElementById("ai-summary-text").textContent = "暂无 AI 投资摘要，请点击右上角「重生成洞察」。";
  }

  // News Feed
  renderNewsList(news || []);
  // Alerts
  renderAlertsList(alerts || []);
  // Chart
  drawPriceChart();
}

function renderNewsList(news) {
  const container = document.getElementById("news-list");
  let list = news;
  if (state.newsFilter !== "all") {
    list = news.filter((n) => n.sentiment_label === state.newsFilter);
  }
  if (!list.length) {
    container.innerHTML = `<div class="empty-hint">当前筛选条件下暂无新闻</div>`;
    return;
  }
  container.innerHTML = list
    .map((n) => {
      const lbl = n.sentiment_label || "Neutral";
      const sc = n.sentiment_score !== null && n.sentiment_score !== undefined ? Number(n.sentiment_score) : 0;
      const topics = (n.key_topics || []).map((t) => `<span class="topic-tag">${escapeHtml(t)}</span>`).join("");
      return `
        <article class="news-card">
          <div class="news-top">
            <a class="news-title" href="${escapeHtml(n.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(n.title)}</a>
            <span class="news-sent-pill ${lbl} mono">${sentCn(lbl)} ${sc >= 0 ? "+" : ""}${sc.toFixed(2)}</span>
          </div>
          ${n.ai_reasoning ? `<div class="news-reasoning">🤖 ${escapeHtml(n.ai_reasoning)}</div>` : ""}
          <div class="news-foot">
            <div class="topic-tags">${topics}</div>
            <span>${escapeHtml(n.source || "")} · ${fmtTimeShort(n.published_at)}</span>
          </div>
        </article>
      `;
    })
    .join("");
}

function renderAlertsList(alerts) {
  const container = document.getElementById("alerts-list");
  if (!alerts.length) {
    container.innerHTML = `<div class="empty-hint">暂未为该标的设置预警</div>`;
    return;
  }
  const typeNames = {
    price_above: "价格上穿",
    price_below: "价格跌破",
    sentiment_bullish: "AI 情绪 ≥",
    sentiment_bearish: "AI 情绪 ≤",
  };
  container.innerHTML = alerts
    .map(
      (a) => `
      <div class="alert-item ${a.triggered_at ? "triggered" : ""}">
        <div>
          <strong>${typeNames[a.alert_type] || a.alert_type} ${a.threshold}</strong>
          <div class="text-muted">${a.triggered_at ? `✅ 已触发 (${fmtTimeShort(a.triggered_at)})` : "⏳ 监控中"} ${a.note ? "· " + escapeHtml(a.note) : ""}</div>
        </div>
        <button class="icon-btn del-alert-btn" data-aid="${a.id}" title="删除预警">✕</button>
      </div>
    `
    )
    .join("");

  container.querySelectorAll(".del-alert-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await apiFetch(`/api/v1/alerts/${btn.dataset.aid}`, { method: "DELETE" });
      showToast("已删除预警规则");
      if (state.activeMarketId) await loadOverview(state.activeMarketId);
    });
  });
}

function renderPortfolio() {
  const p = state.portfolio;
  if (!p) {
    document.getElementById("quick-cash").textContent = "登录后可用 $100,000";
    document.getElementById("pt-positions-body").innerHTML = `<tr><td colspan="7" class="empty-cell">请点击右上角「登录 / 注册」开启独立模拟交易账户</td></tr>`;
    document.getElementById("pt-trades-body").innerHTML = `<tr><td colspan="9" class="empty-cell">登录后查看您的个人成交流水</td></tr>`;
    return;
  }
  document.getElementById("quick-cash").textContent = `可用 $${p.cash_balance.toLocaleString("en-US", { minimumFractionDigits: 2 })}`;
  document.getElementById("pt-equity").textContent = `$${p.total_equity.toLocaleString("en-US", { minimumFractionDigits: 2 })}`;
  document.getElementById("pt-cash").textContent = `$${p.cash_balance.toLocaleString("en-US", { minimumFractionDigits: 2 })}`;
  document.getElementById("pt-holdings").textContent = `$${p.holdings_value.toLocaleString("en-US", { minimumFractionDigits: 2 })}`;

  const retEl = document.getElementById("pt-return");
  retEl.textContent = `${p.total_return >= 0 ? "+" : ""}$${p.total_return.toFixed(2)} (${p.total_return_pct >= 0 ? "+" : ""}${p.total_return_pct.toFixed(2)}%)`;
  retEl.className = `kpi-val mono ${p.total_return >= 0 ? "text-bull" : "text-bear"}`;

  const posBody = document.getElementById("pt-positions-body");
  if (!p.positions.length) {
    posBody.innerHTML = `<tr><td colspan="7" class="empty-cell">暂无持仓，可在左侧或看板一键模拟买入</td></tr>`;
  } else {
    posBody.innerHTML = p.positions
      .map((pos) => {
        const cls = pos.unrealized_pnl >= 0 ? "text-bull" : "text-bear";
        return `
          <tr>
            <td><strong>${pos.symbol}</strong> <span class="text-muted small">${pos.display_name}</span></td>
            <td class="mono">${pos.quantity}</td>
            <td class="mono">${fmtPrice(pos.avg_cost, pos.currency)}</td>
            <td class="mono">${fmtPrice(pos.current_price, pos.currency)}</td>
            <td class="mono">$${pos.market_value.toLocaleString("en-US", { minimumFractionDigits: 2 })}</td>
            <td class="mono ${cls}">${pos.unrealized_pnl >= 0 ? "+" : ""}$${pos.unrealized_pnl.toFixed(2)} (${pos.unrealized_pnl_pct >= 0 ? "+" : ""}${pos.unrealized_pnl_pct.toFixed(2)}%)</td>
            <td><span class="signal-badge ${pos.trade_signal.replace(/\s+/g, "-")}">${pos.trade_signal}</span></td>
          </tr>
        `;
      })
      .join("");
  }

  const trBody = document.getElementById("pt-trades-body");
  if (!p.trades.length) {
    trBody.innerHTML = `<tr><td colspan="9" class="empty-cell">暂无成交记录</td></tr>`;
  } else {
    trBody.innerHTML = p.trades
      .map(
        (t) => `
        <tr>
          <td class="mono small">${fmtTimeShort(t.executed_at)}</td>
          <td><strong>${t.symbol}</strong></td>
          <td><span class="${t.side === "BUY" ? "text-bull" : "text-bear"}" style="font-weight:700;">${t.side}</span></td>
          <td class="mono">${t.quantity}</td>
          <td class="mono">$${Number(t.price).toFixed(2)}</td>
          <td class="mono">$${Number(t.total_value).toLocaleString("en-US", { minimumFractionDigits: 2 })}</td>
          <td>${sentCn(t.sentiment_at_trade)}</td>
          <td><span class="signal-badge ${(t.signal_at_trade || "HOLD").replace(/\s+/g, "-")}">${t.signal_at_trade}</span></td>
          <td class="mono ${t.realized_pnl > 0 ? "text-bull" : t.realized_pnl < 0 ? "text-bear" : ""}">${t.side === "SELL" ? (t.realized_pnl >= 0 ? "+" : "") + "$" + Number(t.realized_pnl).toFixed(2) : "--"}</td>
        </tr>
      `
      )
      .join("");
  }
  updateDeskPreview();
}

function renderDeskMarketSelect() {
  const sel = document.getElementById("desk-market-select");
  if (!sel) return;
  const cur = sel.value || state.activeMarketId;
  sel.innerHTML = state.markets
    .map((m) => `<option value="${m.id}">${m.symbol} — ${m.display_name} (${fmtPrice(m.index_price, m.currency)})</option>`)
    .join("");
  if (cur && state.markets.some((m) => m.id === cur)) sel.value = cur;
  updateDeskPreview();
}

function updateDeskPreview() {
  const sel = document.getElementById("desk-market-select");
  const qty = Number(document.getElementById("desk-qty-input")?.value || 0);
  const m = state.markets.find((x) => x.id === sel?.value);
  const box = document.getElementById("desk-order-preview");
  if (!box || !m) return;
  const est = (Number(m.index_price || 0) * qty).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  box.innerHTML = `预估成交额：<strong class="mono">$${est}</strong> · 当前信号：<strong>${m.trade_signal || "HOLD"}</strong>`;
}

function renderSystemStatus() {
  const s = state.systemStatus;
  if (!s) {
    document.getElementById("pipe-db-msg").textContent = "仅管理员（admin）登录后可查看系统调度日志与全表统计";
    document.getElementById("db-stats-grid").innerHTML = `<div class="empty-hint" style="grid-column:1/-1;">请使用管理员账户登录查看实时运维监控</div>`;
    document.getElementById("system-runs-body").innerHTML = `<tr><td colspan="7" class="empty-cell">需管理员权限</td></tr>`;
    return;
  }
  document.getElementById("sidebar-ai-engine").textContent = s.ai_engine;
  document.getElementById("sidebar-db-mode").textContent = s.database.connected ? "Supabase + SQLite 双写" : "SQLite 持久化";
  document.getElementById("pipe-cron-status").textContent = s.scheduler.running_now ? "正在同步..." : s.scheduler.active ? "自动运行中" : "已停止";
  document.getElementById("pipe-next-run").textContent = `${s.scheduler.next_run_in_seconds}s`;
  document.getElementById("pipe-cycles").textContent = String(s.scheduler.cycle_count);
  document.getElementById("pipe-db-mode").textContent = s.database.connected ? "Hybrid Cloud" : "Local SQLite";
  document.getElementById("pipe-db-msg").textContent = s.database.message;

  const coreSet = new Set(["markets", "market_ticks", "news_raw", "news_ai_analysis", "market_metrics_latest", "ai_summaries", "system_runs"]);
  const grid = document.getElementById("db-stats-grid");
  grid.innerHTML = Object.entries(s.table_stats || {})
    .map(
      ([tbl, cnt]) => `
      <div class="db-stat-tile ${coreSet.has(tbl) ? "core" : ""}">
        <code>${tbl}</code>
        <strong>${cnt.toLocaleString()}</strong>
      </div>
    `
    )
    .join("");

  const runsBody = document.getElementById("system-runs-body");
  const runs = s.recent_runs || [];
  if (!runs.length) {
    runsBody.innerHTML = `<tr><td colspan="7" class="empty-cell">暂无执行日志</td></tr>`;
    return;
  }
  runsBody.innerHTML = runs
    .map((r) => {
      const stCls = r.status === "success" ? "text-bull" : r.status === "failed" ? "text-bear" : "";
      return `
        <tr>
          <td class="mono small">${fmtTimeShort(r.started_at)}</td>
          <td><code>${r.job_type}</code></td>
          <td>${r.trigger_source}</td>
          <td class="${stCls}" style="font-weight:700;">${r.status.toUpperCase()}</td>
          <td class="mono">${r.records_processed}</td>
          <td class="mono">${r.duration_ms}ms</td>
          <td style="white-space:normal;max-width:380px;">${escapeHtml(r.details || r.error_message || "")}</td>
        </tr>
      `;
    })
    .join("");
}

// --------------------------------------------------------------------------
// Interactive HiDPI Canvas Price Chart (Area & Candlestick + MA20 + Volume)
// --------------------------------------------------------------------------
function drawPriceChart() {
  const canvas = document.getElementById("price-chart");
  if (!canvas || !state.overview) return;
  const ticks = state.overview.ticks || [];
  const dpr = window.devicePixelRatio || 1;
  const rect = canvas.parentElement.getBoundingClientRect();
  const W = Math.max(300, rect.width);
  const H = 290;
  canvas.width = W * dpr;
  canvas.height = H * dpr;
  const ctx = canvas.getContext("2d");
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, W, H);

  if (ticks.length < 2) {
    ctx.fillStyle = getComputedStyle(document.documentElement).getPropertyValue("--text-muted");
    ctx.font = "13px Inter, sans-serif";
    ctx.fillText("暂无足够 K 线数据，请点击「同步实时行情」", 24, H / 2);
    return;
  }

  const cs = getComputedStyle(document.documentElement);
  const bullColor = cs.getPropertyValue("--bull").trim();
  const bearColor = cs.getPropertyValue("--bear").trim();
  const accentColor = cs.getPropertyValue("--accent").trim();
  const mutedColor = cs.getPropertyValue("--text-muted").trim();
  const gridColor = cs.getPropertyValue("--border").trim();

  const padL = 12, padR = 64, padT = 16, padB = 34;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;
  const volH = 44;
  const priceH = plotH - volH - 10;

  let minP = Infinity, maxP = -Infinity, maxV = 1;
  ticks.forEach((t) => {
    minP = Math.min(minP, t.low_price ?? t.price);
    maxP = Math.max(maxP, t.high_price ?? t.price);
    maxV = Math.max(maxV, t.volume || 0);
  });
  const rangeP = Math.max(maxP - minP, maxP * 0.004 || 1);
  minP -= rangeP * 0.06;
  maxP += rangeP * 0.06;

  const xOf = (i) => padL + (i / (ticks.length - 1)) * plotW;
  const yOf = (p) => padT + (1 - (p - minP) / (maxP - minP)) * priceH;

  // Horizontal Grid & Y Axis
  ctx.strokeStyle = gridColor;
  ctx.lineWidth = 1;
  ctx.fillStyle = mutedColor;
  ctx.font = "11px JetBrains Mono, monospace";
  for (let i = 0; i <= 4; i++) {
    const y = padT + (i / 4) * priceH;
    const pVal = maxP - (i / 4) * (maxP - minP);
    ctx.beginPath();
    ctx.moveTo(padL, y);
    ctx.lineTo(W - padR, y);
    ctx.stroke();
    ctx.fillText(pVal.toFixed(pVal >= 100 ? 1 : 2), W - padR + 7, y + 4);
  }

  // Volume Bars
  const barW = Math.max(2, (plotW / ticks.length) * 0.62);
  ticks.forEach((t, i) => {
    const vh = ((t.volume || 0) / maxV) * volH;
    const x = xOf(i) - barW / 2;
    const y = padT + priceH + 10 + (volH - vh);
    const up = (t.price ?? 0) >= (t.open_price ?? t.price ?? 0);
    ctx.fillStyle = up ? "rgba(16,185,129,0.28)" : "rgba(239,68,68,0.28)";
    ctx.fillRect(x, y, barW, vh);
  });

  // Main Series: Area or Candlestick
  const isUp = ticks[ticks.length - 1].price >= ticks[0].price;
  const lineColor = isUp ? bullColor : bearColor;

  if (state.chartMode === "area") {
    ctx.beginPath();
    ticks.forEach((t, i) => {
      const x = xOf(i), y = yOf(t.price);
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.strokeStyle = lineColor;
    ctx.lineWidth = 2.2;
    ctx.stroke();

    // Area Gradient
    ctx.lineTo(xOf(ticks.length - 1), padT + priceH);
    ctx.lineTo(xOf(0), padT + priceH);
    ctx.closePath();
    const grad = ctx.createLinearGradient(0, padT, 0, padT + priceH);
    grad.addColorStop(0, isUp ? "rgba(16, 185, 129, 0.28)" : "rgba(239, 68, 68, 0.26)");
    grad.addColorStop(1, "rgba(0, 0, 0, 0)");
    ctx.fillStyle = grad;
    ctx.fill();
  } else {
    const cw = Math.max(3, Math.min(12, (plotW / ticks.length) * 0.65));
    ticks.forEach((t, i) => {
      const x = xOf(i);
      const o = t.open_price ?? t.price;
      const c = t.price;
      const h = t.high_price ?? Math.max(o, c);
      const l = t.low_price ?? Math.min(o, c);
      const up = c >= o;
      ctx.strokeStyle = up ? bullColor : bearColor;
      ctx.fillStyle = up ? bullColor : bearColor;
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      ctx.moveTo(x, yOf(h));
      ctx.lineTo(x, yOf(l));
      ctx.stroke();
      const topY = yOf(Math.max(o, c));
      const botY = yOf(Math.min(o, c));
      ctx.fillRect(x - cw / 2, topY, cw, Math.max(1.5, botY - topY));
    });
  }

  // Rolling MA-10 / MA-20 Overlay
  ctx.beginPath();
  let started = false;
  for (let i = 0; i < ticks.length; i++) {
    const win = Math.min(20, i + 1);
    if (win < 4) continue;
    let sum = 0;
    for (let j = i - win + 1; j <= i; j++) sum += ticks[j].price;
    const ma = sum / win;
    const x = xOf(i), y = yOf(ma);
    if (!started) { ctx.moveTo(x, y); started = true; }
    else ctx.lineTo(x, y);
  }
  ctx.strokeStyle = accentColor;
  ctx.setLineDash([4, 4]);
  ctx.lineWidth = 1.4;
  ctx.stroke();
  ctx.setLineDash([]);

  // X Axis Dates
  ctx.fillStyle = mutedColor;
  ctx.font = "10.5px JetBrains Mono, monospace";
  const labelSteps = 5;
  for (let i = 0; i <= labelSteps; i++) {
    const idx = Math.min(ticks.length - 1, Math.round((i / labelSteps) * (ticks.length - 1)));
    const x = Math.min(W - padR - 45, Math.max(padL, xOf(idx) - 24));
    ctx.fillText(fmtTimeShort(ticks[idx].captured_at), x, H - 10);
  }

  // Hover Crosshair
  if (state.chartHoverIdx >= 0 && state.chartHoverIdx < ticks.length) {
    const idx = state.chartHoverIdx;
    const t = ticks[idx];
    const x = xOf(idx);
    const y = yOf(t.price);
    ctx.strokeStyle = mutedColor;
    ctx.setLineDash([3, 3]);
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(x, padT);
    ctx.lineTo(x, padT + priceH);
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(padL, y);
    ctx.lineTo(W - padR, y);
    ctx.stroke();
    ctx.setLineDash([]);

    ctx.fillStyle = lineColor;
    ctx.beginPath();
    ctx.arc(x, y, 4.5, 0, Math.PI * 2);
    ctx.fill();

    const cur = state.overview.market.currency;
    document.getElementById("chart-hover-info").textContent =
      `${fmtTimeShort(t.captured_at)}  |  开 ${fmtPrice(t.open_price, cur)}  高 ${fmtPrice(t.high_price, cur)}  低 ${fmtPrice(t.low_price, cur)}  收 ${fmtPrice(t.price, cur)}  |  量 ${fmtVol(t.volume)}`;
  }
}

// --------------------------------------------------------------------------
// Event Wiring
// --------------------------------------------------------------------------
function bindEvents() {
  // Navigation tabs
  document.querySelectorAll(".nav-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".nav-tab").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      const view = btn.dataset.view;
      document.querySelectorAll(".view-section").forEach((s) => s.classList.remove("active"));
      document.getElementById(`view-${view}`).classList.add("active");
      if (view === "trading") loadPortfolio();
      if (view === "pipeline") loadSystemStatus();
      if (view === "developer") loadProviders();
      if (view === "dashboard") setTimeout(drawPriceChart, 30);
    });
  });

  // Theme Toggle
  document.getElementById("theme-toggle").addEventListener("click", () => {
    const cur = document.documentElement.getAttribute("data-theme") || "dark";
    const next = cur === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    localStorage.setItem("mp_theme", next);
    drawPriceChart();
  });

  // Sidebar Filters
  document.getElementById("filter-all").addEventListener("click", (e) => {
    state.sidebarFilter = "all";
    e.target.classList.add("active");
    document.getElementById("filter-watch").classList.remove("active");
    renderMarketSidebar();
  });
  document.getElementById("filter-watch").addEventListener("click", (e) => {
    state.sidebarFilter = "watch";
    e.target.classList.add("active");
    document.getElementById("filter-all").classList.remove("active");
    renderMarketSidebar();
  });

  // Add Custom Ticker
  document.getElementById("add-ticker-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const input = document.getElementById("new-ticker-input");
    const sym = input.value.trim().toUpperCase();
    if (!sym) return;
    const btn = document.getElementById("add-ticker-btn");
    btn.disabled = true;
    btn.textContent = "…";
    try {
      const res = await apiFetch("/api/v1/markets/add", {
        method: "POST",
        body: JSON.stringify({ symbol: sym }),
      });
      input.value = "";
      showToast(`已成功接入 ${res.market.symbol} 并完成 AI 情绪建模！`);
      await loadMarkets();
      await selectMarket(res.market.id);
      await loadSystemStatus();
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "+";
    }
  });

  // Watchlist Star Toggle
  document.getElementById("watchlist-toggle-btn").addEventListener("click", async () => {
    if (!state.activeMarketId) return;
    try {
      const res = await apiFetch("/api/v1/watchlist/toggle", {
        method: "POST",
        body: JSON.stringify({ market_id: state.activeMarketId }),
      });
      showToast(res.in_watchlist ? "已加入我的自选" : "已移出我的自选");
      await loadMarkets();
      await loadOverview(state.activeMarketId);
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  // 3 Orchestration Buttons (Exact Video APIs)
  document.getElementById("btn-sync-data").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    setBtnLoading(btn, true);
    try {
      const res = await apiFetch("/api/v1/refresh-data", {
        method: "POST",
        body: JSON.stringify({ market_id: state.activeMarketId }),
      });
      showToast(res.ingestion?.details || "实时行情与新闻已同步");
      await Promise.all([loadMarkets(), loadOverview(state.activeMarketId), loadSystemStatus()]);
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      setBtnLoading(btn, false);
    }
  });

  document.getElementById("btn-recalc-sentiment").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    setBtnLoading(btn, true);
    try {
      const res = await apiFetch("/api/v1/generate-sentiment", {
        method: "POST",
        body: JSON.stringify({ market_id: state.activeMarketId, force: true }),
      });
      showToast(`AI 情绪重算完成：分析 ${res.articles_analyzed} 条资讯`);
      await Promise.all([loadMarkets(), loadOverview(state.activeMarketId), loadSystemStatus()]);
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      setBtnLoading(btn, false);
    }
  });

  document.getElementById("btn-regen-summary").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    setBtnLoading(btn, true);
    try {
      await apiFetch("/api/v1/regenerate-summary", {
        method: "POST",
        body: JSON.stringify({ market_id: state.activeMarketId }),
      });
      showToast("已重新生成最新 AI 投资洞察摘要");
      await Promise.all([loadOverview(state.activeMarketId), loadSystemStatus()]);
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      setBtnLoading(btn, false);
    }
  });

  // Timeframe & Chart Mode Tabs
  document.querySelectorAll("#timeframe-tabs .seg-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      document.querySelectorAll("#timeframe-tabs .seg-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.timeframe = btn.dataset.tf;
      if (state.activeMarketId) await loadOverview(state.activeMarketId);
    });
  });

  document.querySelectorAll("#chart-mode-tabs .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#chart-mode-tabs .seg-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.chartMode = btn.dataset.mode;
      drawPriceChart();
    });
  });

  // Canvas Hover Tooltip
  const canvas = document.getElementById("price-chart");
  canvas.addEventListener("mousemove", (e) => {
    const ticks = state.overview?.ticks || [];
    if (ticks.length < 2) return;
    const rect = canvas.getBoundingClientRect();
    const x = e.clientX - rect.left;
    const plotW = rect.width - 76;
    const ratio = Math.max(0, Math.min(1, (x - 12) / plotW));
    state.chartHoverIdx = Math.round(ratio * (ticks.length - 1));
    drawPriceChart();
  });
  canvas.addEventListener("mouseleave", () => {
    state.chartHoverIdx = -1;
    drawPriceChart();
  });
  window.addEventListener("resize", drawPriceChart);

  // News Filter Tabs
  document.querySelectorAll("#news-filter-tabs .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#news-filter-tabs .seg-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.newsFilter = btn.dataset.nf;
      renderNewsList(state.overview?.news || []);
    });
  });

  // Quick Paper Trade Buttons
  document.getElementById("quick-buy-btn").addEventListener("click", () => submitQuickTrade("BUY"));
  document.getElementById("quick-sell-btn").addEventListener("click", () => submitQuickTrade("SELL"));

  // Create Alert Form
  document.getElementById("create-alert-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!state.activeMarketId) return;
    try {
      await apiFetch("/api/v1/alerts", {
        method: "POST",
        body: JSON.stringify({
          market_id: state.activeMarketId,
          alert_type: document.getElementById("alert-type-select").value,
          threshold: Number(document.getElementById("alert-threshold-input").value),
          note: document.getElementById("alert-note-input").value,
        }),
      });
      document.getElementById("alert-threshold-input").value = "";
      document.getElementById("alert-note-input").value = "";
      showToast("预警规则已写入数据库并开始监控");
      await loadOverview(state.activeMarketId);
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  // Full Paper Trading Desk
  document.getElementById("desk-side-buy").addEventListener("click", () => setDeskSide("BUY"));
  document.getElementById("desk-side-sell").addEventListener("click", () => setDeskSide("SELL"));
  document.getElementById("desk-market-select").addEventListener("change", updateDeskPreview);
  document.getElementById("desk-qty-input").addEventListener("input", updateDeskPreview);
  document.getElementById("desk-order-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const res = await apiFetch("/api/v1/paper-trading/order", {
        method: "POST",
        body: JSON.stringify({
          market_id: document.getElementById("desk-market-select").value,
          side: state.deskSide,
          quantity: Number(document.getElementById("desk-qty-input").value),
        }),
      });
      state.portfolio = res.portfolio;
      renderPortfolio();
      showToast(`模拟成交成功：${res.side} ${res.quantity} ${res.symbol} @ $${res.price.toFixed(2)}`);
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  document.getElementById("btn-reset-paper").addEventListener("click", async () => {
    const res = await apiFetch("/api/v1/paper-trading/reset", { method: "POST" });
    state.portfolio = res.portfolio;
    renderPortfolio();
    showToast("模拟账户已重置为 $100,000.00");
  });

  // Pipeline Manual Full Jobs
  document.getElementById("pipe-run-ingest").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    try {
      const res = await apiFetch("/api/v1/refresh-data", { method: "POST", body: JSON.stringify({}) });
      showToast(res.ingestion?.details || "全量采集任务完成");
      await Promise.all([loadMarkets(), loadSystemStatus()]);
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
    }
  });

  document.getElementById("pipe-run-sent").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    try {
      const res = await apiFetch("/api/v1/generate-sentiment", { method: "POST", body: JSON.stringify({ force: true }) });
      showToast(res.details || "全量情绪计算完成");
      await Promise.all([loadMarkets(), loadSystemStatus()]);
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
    }
  });

  // Developer API Keys & Online Tester
  document.getElementById("btn-copy-key").addEventListener("click", async () => {
    if (!state.user?.api_key) return;
    await navigator.clipboard.writeText(state.user.api_key).catch(() => {});
    showToast("已复制 API Key 到剪贴板");
  });

  document.getElementById("btn-rotate-key").addEventListener("click", async () => {
    const res = await apiFetch("/api/v1/auth/rotate-api-key", { method: "POST" });
    state.user.api_key = res.api_key;
    renderUserUI();
    showToast("API Key 已轮换重置");
  });

  document.querySelectorAll(".test-api-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const out = document.getElementById("api-test-output");
      if (!state.user?.api_key) {
        out.textContent = "请先点击右上角「登录 / 注册」获取您的专属 X-API-Key 后再测试。";
        return;
      }
      out.textContent = "正在调用对外开放 API...";
      try {
        const resp = await fetch(btn.dataset.url, { headers: { "X-API-Key": state.user.api_key } });
        const json = await resp.json();
        out.textContent = JSON.stringify(json, null, 2);
      } catch (err) {
        out.textContent = `调用出错: ${err.message}`;
      }
    });
  });

  // Providers Configuration Form
  document.getElementById("providers-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const payload = {};
    for (const [k, v] of fd.entries()) {
      const trimmed = String(v).trim();
      if (trimmed !== "") payload[k] = trimmed;
      else if (!k.includes("KEY")) payload[k] = "";
      else payload[k] = "__KEEP__";
    }
    try {
      const res = await apiFetch("/api/v1/settings/providers", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      showToast(`配置已保存！当前 AI 引擎：${res.ai_engine}`);
      await Promise.all([loadProviders(), loadSystemStatus()]);
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  // Auth Modal
  const modal = document.getElementById("auth-modal");
  document.getElementById("open-auth-btn").addEventListener("click", () => modal.classList.remove("hidden"));
  document.getElementById("close-auth-btn").addEventListener("click", () => modal.classList.add("hidden"));
  modal.addEventListener("click", (e) => {
    if (e.target === modal) modal.classList.add("hidden");
  });

  document.getElementById("auth-tab-login").addEventListener("click", () => switchAuthMode("login"));
  document.getElementById("auth-tab-register").addEventListener("click", () => switchAuthMode("register"));

  document.getElementById("auth-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const endpoint = state.authMode === "register" ? "/api/v1/auth/register" : "/api/v1/auth/login";
    try {
      const res = await apiFetch(endpoint, {
        method: "POST",
        body: JSON.stringify({
          email: document.getElementById("auth-email-input").value,
          password: document.getElementById("auth-pass-input").value,
          name: document.getElementById("auth-name-input").value,
        }),
      });
      state.token = res.token;
      localStorage.setItem("mp_token", res.token);
      state.user = res.user;
      renderUserUI();
      modal.classList.add("hidden");
      showToast(state.authMode === "register" ? "SaaS 账号注册成功，已发放 $100,000 模拟资金！" : `欢迎回来，${res.user.name}`);
      await Promise.all([loadMarkets(), loadPortfolio(), loadSystemStatus(), loadProviders(), loadOverview(state.activeMarketId)]);
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  document.getElementById("btn-logout").addEventListener("click", async () => {
    state.token = "";
    localStorage.removeItem("mp_token");
    await loadUser();
    await Promise.all([loadMarkets(), loadPortfolio(), loadSystemStatus(), loadOverview(state.activeMarketId)]);
    modal.classList.add("hidden");
    showToast("已退出登录，当前为访客预览模式");
  });
}

async function submitQuickTrade(side) {
  if (!state.activeMarketId) return;
  const qty = Number(document.getElementById("quick-trade-qty").value);
  try {
    const res = await apiFetch("/api/v1/paper-trading/order", {
      method: "POST",
      body: JSON.stringify({ market_id: state.activeMarketId, side, quantity: qty }),
    });
    state.portfolio = res.portfolio;
    renderPortfolio();
    showToast(`模拟${side === "BUY" ? "买入" : "卖出"} ${res.quantity} ${res.symbol} @ $${res.price.toFixed(2)}`);
  } catch (err) {
    showToast(err.message, "error");
  }
}

function setDeskSide(side) {
  state.deskSide = side;
  document.getElementById("desk-side-buy").classList.toggle("active", side === "BUY");
  document.getElementById("desk-side-sell").classList.toggle("active", side === "SELL");
}

function switchAuthMode(mode) {
  state.authMode = mode;
  document.getElementById("auth-tab-login").classList.toggle("active", mode === "login");
  document.getElementById("auth-tab-register").classList.toggle("active", mode === "register");
  document.getElementById("auth-name-wrap").classList.toggle("hidden", mode === "login");
  document.getElementById("auth-submit-btn").textContent = mode === "register" ? "注册并开启 SaaS 工作区" : "登录";
}

function initTheme() {
  const saved = localStorage.getItem("mp_theme") || "dark";
  document.documentElement.setAttribute("data-theme", saved);
}

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

document.addEventListener("DOMContentLoaded", bootstrap);
