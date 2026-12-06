-- AI 股票分析系统 SQLite 数据库 DDL
-- 所有时间戳使用 datetime('now','localtime') 匹配现有 JSON 格式

-- 股票分析记忆 (替代 data/stock_memory.json)
CREATE TABLE IF NOT EXISTS stock_memory (
    symbol TEXT NOT NULL,
    name TEXT,
    verdict TEXT,           -- 看多/看空/观望/偏多/偏空
    score REAL,
    summary TEXT,
    feedback_up INTEGER DEFAULT 0,
    feedback_down INTEGER DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    PRIMARY KEY (symbol, created_at)
);

-- AI分析结果 (替代 data/signal_results/*.json)
CREATE TABLE IF NOT EXISTS analysis_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL,
    strategy TEXT NOT NULL,
    result_json TEXT NOT NULL,
    score REAL,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS idx_analysis_symbol ON analysis_results(symbol, strategy);

-- 收藏夹 (替代 data/favorites.json 或 favorites.json)
CREATE TABLE IF NOT EXISTS favorites (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL UNIQUE,
    name TEXT,
    group_name TEXT DEFAULT '默认',
    notes TEXT,
    added_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at TEXT
);

-- 交易记录 (替代 data/trade_records.json)
CREATE TABLE IF NOT EXISTS trade_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL,
    name TEXT,
    direction TEXT NOT NULL,  -- buy/sell
    price REAL NOT NULL,
    quantity INTEGER NOT NULL,
    fee REAL DEFAULT 0,
    note TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

-- AI会话 (替代 data/ai_sessions.json)
CREATE TABLE IF NOT EXISTS ai_sessions (
    id TEXT PRIMARY KEY,  -- session UUID
    symbol TEXT,
    name TEXT,
    title TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

-- AI消息 (会话消息)
CREATE TABLE IF NOT EXISTS ai_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    role TEXT NOT NULL,  -- user/assistant/system
    content TEXT NOT NULL,
    model TEXT,
    tokens INTEGER DEFAULT 0,
    -- T171：AI 可见性提示胶囊（M63/T151/T155/T168 的 `__NOTICE__` 文案）随会话持久化。
    --   原缺失 ⇒ 硬刷新 / 切会话回读后胶囊消失（用户把「AI 没带上历史」误当「AI 看过」）。
    --   不在本 DDL 的旧库由 connection._ensure_schema_columns() 幂等 ALTER 补齐。
    notice TEXT DEFAULT '',
    -- T185：会话消息「半消费字段」收口 —— 前端 `AnalysisView.persistSession` 白名单里
    --   这些字段（共 7 个）虽然每轮都写进 `s.messages` 并发给后端，但后端既无列也无回读键
    --   ⇒ 硬刷新后「策略框架徽章（T154）/ 数据卡 / agent 标记 / 思考过程 / 折叠态」凭空消失。
    --   布尔一律 INTEGER 0/1（回读时 `keys()` 守卫取默认值，缺列不抛错）。
    agent INTEGER DEFAULT 0,
    show_card INTEGER DEFAULT 0,
    collapsed INTEGER DEFAULT 0,
    show_thinking INTEGER DEFAULT 0,
    strategy_name TEXT DEFAULT '',
    strategy TEXT DEFAULT '',
    thinking_content TEXT DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    FOREIGN KEY (session_id) REFERENCES ai_sessions(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_messages_session ON ai_messages(session_id, created_at);

-- AI用量统计 (替代 data/ai_usage.json)
CREATE TABLE IF NOT EXISTS ai_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    model TEXT NOT NULL,
    prompt_tokens INTEGER DEFAULT 0,
    completion_tokens INTEGER DEFAULT 0,
    total_tokens INTEGER DEFAULT 0,
    latency_ms INTEGER DEFAULT 0,
    request_type TEXT,  -- stream/query/agent/auto
    symbol TEXT,
    success INTEGER DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS idx_usage_date ON ai_usage(created_at);

-- 选股计划 (替代 data/selection_plans.json)
CREATE TABLE IF NOT EXISTS selection_plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    strategies_json TEXT NOT NULL,  -- JSON array of strategy names
    params_json TEXT,               -- JSON object of params
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

-- 回测结果 (backtesting framework)
CREATE TABLE IF NOT EXISTS backtest_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    strategy_id TEXT NOT NULL,
    strategy_name TEXT,
    symbol TEXT,
    start_date TEXT,
    end_date TEXT,
    initial_capital REAL,
    final_capital REAL,
    total_return REAL,
    total_return_pct REAL,
    annualized_return REAL,
    max_drawdown REAL,
    max_drawdown_pct REAL,
    sharpe_ratio REAL,
    sortino_ratio REAL,
    calmar_ratio REAL,
    win_rate REAL,
    profit_factor REAL,
    total_trades INTEGER,
    winning_trades INTEGER,
    losing_trades INTEGER,
    avg_win REAL,
    avg_loss REAL,
    avg_holding_days REAL,
    max_consecutive_wins INTEGER,
    max_consecutive_losses INTEGER,
    trades_json TEXT,
    equity_curve_json TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS idx_backtest_strategy ON backtest_results(strategy_id);
CREATE INDEX IF NOT EXISTS idx_backtest_symbol ON backtest_results(symbol);
CREATE INDEX IF NOT EXISTS idx_backtest_date ON backtest_results(created_at);
