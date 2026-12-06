# MCP 服务 · 使用说明

把智能交易分析系统的 **53 个功能**包装成 MCP 工具，让 AI 能直接操作网页任意功能——
用于自动化测试、回归验证、批量数据采集、真实交易决策辅助。

## 文件

| 文件 | 行数 | 职责 |
|---|---|---|
| `mcp_server.py` | ~560 | 工具定义（53 个），薄封装，不含业务逻辑 |
| `stock_api.py` | ~210 | HTTP 客户端：token 管理、错误归一化、响应缓存、输出裁剪 |
| `test_tools.py` | ~130 | 真调测试：45 个用例逐个执行并校验返回值 |

## 安装

MCP SDK 已装到 workbuddy venv（`mcp 2.3.0`）：
```
<PROJECT_ROOT>\.workbuddy\binaries\python\envs\default\Scripts\python.exe
```

> ⚠️ **必须用这个解释器**。系统 Python312 里没有 mcp 包，且网络栈访问数据源奇慢（DM-076）。

## 注册到 WorkBuddy

编辑 `<PROJECT_ROOT>\.workbuddy\mcp.json`：

```json
{
  "mcpServers": {
    "stock-analysis": {
      "command": "<PROJECT_ROOT>\\.workbuddy\\binaries\\python\\envs\\default\\Scripts\\python.exe",
      "args": ["<PROJECT_ROOT>\\Desktop\\AI股票\\mcp\\mcp_server.py"],
      "env": {
        "STOCK_API_BASE": "http://127.0.0.1:8080"
      }
    }
  }
}
```

**生效机制**：客户端启动时读 `mcp.json` 并拉起其中的 MCP server。
若某个 server 被手动停用过，会出现在 `disabledMcpServers` 列表里——
把它从该列表移除（或设为 `[]`）即可恢复。本项目配置未写该字段，即默认启用。

**改了 mcp.json 后需重开会话**：`mcp.json` 在会话启动时加载，本会话内改不会生效。

## 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `STOCK_API_BASE` | `http://127.0.0.1:8080` | 后端地址。后端换端口时改这个 |
| `STOCK_AUTH_TOKEN_FILE` | `<项目>/data/.auth_token` | token 文件路径 |
| `STOCK_API_TIMEOUT` | `90` | 默认超时（秒）。AI 类工具单独覆盖 |
| `STOCK_MCP_CACHE_TTL` | `20` | 响应缓存秒数。设 0 关闭缓存 |

## 工具总览（53 个）

### 系统（4）
| 工具 | 说明 |
|---|---|
| `system_health` | 健康检查 + 构建版本号。排查问题的第一步 |
| `system_api_docs` | 接口文档与端点清单 |
| `system_perf` | 各接口耗时排行、缓存命中率 |
| `system_reset_cache` | 重读 token + 清缓存（后端重启后用） |

### 行情（8）
`stock_realtime` · `stock_profile` · `stock_intraday` · `stock_detail` ·
`market_indices` · `market_sectors` · `market_top_movers` · `market_stock_insight` · `market_all`

### K线与指标（5）
| 工具 | 说明 |
|---|---|
| `stock_kline` | **核心工具**。K线 + 40 项指标 + 信号。`ktype` day/week/month，`limit` 控制条数，`strategies` 过滤 |
| `stock_info` | 基本面财务 |
| `stock_history` | 纯 OHLCV（比 stock_kline 快） |
| `chan_analysis` | 缠论：分型/笔/线段/中枢/买卖点 |

### 策略（5）
`strategy_list` · `strategy_signals` · `strategy_score` · `multi_space_strength` · `strategy_accuracy`

### 选股（6）
`selection_stocks` · `selection_strategies` · `selection_run` · `selection_cache_status` ·
`selection_cache_start` · `selection_cache_stop` · `selection_cache_progress`

### 自选股（5）
`favorites_list` · `favorites_add` · `favorites_remove` · `favorites_prices` · `favorites_group`

### AI 分析（12）
`ai_analyze` · `ai_analyze_auto` · `ai_query` · `ai_agent` · `analysis_strategies` ·
`analysis_sessions` · `analysis_session_delete` · `analysis_memory` · `analysis_feedback` ·
`ai_config` · `ai_config_test` · `ai_usage`

### 交易与监控（5）
`trading_records` · `monitor_chan_signals` · `news_premarket` · `news_premarket_analyze` ·
`backtest_run` · `backtest_strategies` · `backtest_history`

## 设计要点

### 1. token 自动管理
后端 `/api/*` 要求 Bearer token（DM-106）。`stock_api.py` 三层兜底：
```
data/.auth_token 文件 → /api/health 端点 → 401 时自动刷新重试一次
```
后端重启换 token 后，客户端**无需人工干预**。

### 2. 错误不静默
所有工具返回结构化错误，能区分参数错还是后端挂了：
```json
{"ok": false, "status": 400, "error": "无效的股票代码格式（应为 6 位数字）",
 "detail": {"error": "无效的股票代码格式（应为 6 位数字）"}}
```
实测覆盖 6 类错误路径：格式非法 400 / 缺少参数 400 / 不存在 404 / 已存在 409 /
数据源失败 200+error / 后端未启动 0。

### 3. 响应裁剪（关键）
K线全量 6016 条 × 42 字段 ≈ **3.5MB**，直接返回会撑爆模型上下文。
`stock_api.trim()` 自动裁剪并**注入裁剪标记**：
```json
{"kline": [...最近 N 条...], "_truncated": "kline 共 5873 条，仅返回末尾 30 条"}
```
调用方能明确知道「数据被裁了」，不会误以为是全量。

### 4. 密钥脱敏
`/api/health` 和 `/api/ai/config` 都会返回完整 API key。工具层强制打码：
```
"api_key": "sk-csu...08kv"
"auth_token": "<已脱敏，客户端内部使用>"
```

### 5. 缓存策略
| 端点 | 缓存 | 理由 |
|---|---|---|
| `stock_realtime` | ✅ 20s | 盘中价格，20 秒内差异无意义 |
| `market_indices` | ✅ 20s | 同上 |
| `strategy_list` | ✅ 20s | 静态配置 |
| `stock_kline` | ✅ 仅传 limit 时 | 后端自身有 30s 指标缓存 |
| AI 类 | ❌ | 每次调用都可能不同，且本身很慢 |
| 写操作 | ❌ | 无缓存 |

缓存 20 秒短于后端 K线缓存 30 秒，避免拿到过期信号。

## 测试

```bash
cd <PROJECT_ROOT>\Desktop\AI股票
<PROJECT_ROOT>\.workbuddy\binaries\python\envs\default\Scripts\python.exe mcp\test_tools.py
```

**当前实测：45/45 通过**（含 6 条错误路径校验）。

测试是真调——`mcp.call_tool()` 逐个执行，校验返回值结构，不是检查「注册成功」。

## 已知限制

| 限制 | 说明 |
|---|---|
| **月K 无数据** | 后端 `ktype=month` 实测 5/5 股票返回空（P1-10）。用 week |
| **缠论监控慢** | 冷启动实测 15 秒。已配 120s 超时 |
| **AI 类很慢** | `ai_query` 实测 147 秒、`ai_analyze` 51 秒。已配 300-400s 超时，但调用方要耐心 |
| **选股会被缓存任务挡** | 缓存预热中返回 409，先查 `selection_cache_status` |
| **不能删会话** | 只有 `analysis_session_delete`（逐条删）。**没有**全量保存工具——后端那个接口有 P0 缺陷（会删掉未提交的会话） |
| **无写操作审计** | MCP 工具直接改数据。需要安全边界时用只读子集 |

## 实测性能（本次验证）

| 工具 | 耗时 |
|---|---|
| `system_health` | 140ms |
| `market_indices` | 197ms |
| `stock_realtime` | 253ms |
| `stock_kline`（缓存） | 1016ms |
| `stock_kline`（冷） | 4068ms |
| `backtest_run` | 7724ms |
| `ai_config_test` | 530ms |
| `monitor_chan_signals` | 15308ms |

## 典型用法

### 批量对比 10 只股票的估值
```
对 600036 600519 000001 601318 300750 分别调 stock_profile，
提取 PE / PB / ROE，做成对比表
```

### 找今天放量上涨且 MACD 金叉的股票
```
1. selection_stocks 拿股票池
2. 对候选逐个调 stock_kline(limit=30)
3. 筛 volume > 前5日均量1.5倍 且 macd > macd_signal
```

### 回归测试：修完策略后对比信号变化
```
1. strategy_list 记录策略清单
2. 改代码前后各调一次 stock_kline(code, strategies=xxx)
3. 对比 signals 的 date + type 列表，找差异
```

### 策略有效性验证
```
对 20 只股票批量调 backtest_run(strategy=xxx)，
统计 total_return_pct / win_rate / sharpe_ratio 分布
```

---

*实测环境：后端 PID 运行中，Flask :8080，2026-10-08。测试脚本可复现验证。*