# AI 股票分析系统（AI Stock Analysis）

> 一个本地运行、自带 AI 分析的全栈 A 股研究工作台：K 线 + 指标 + 策略信号 + 选股 + 回测 + 监控 + 产业链，全部跑在自己电脑上。

[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Flask](https://img.shields.io/badge/Flask-3.x-000000?logo=flask&logoColor=white)](https://flask.palletsprojects.com/)
[![Vue](https://img.shields.io/badge/Vue-3.5-42B883?logo=vuedotjs&logoColor=white)](https://vuejs.org/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

> **English tl;dr** — A self-hosted A-share research workbench: Flask + SQLite backend, Vue 3 front end,
> 92 REST endpoints, 62 MCP tools, 27 chart strategies, 43 stock-picking strategies, a walk-forward-ready
> backtest engine, and an LLM analysis layer. Everything runs on your own machine; no cloud account required.

---

## 目录

- [它解决什么问题](#它解决什么问题)
- [功能一览](#功能一览)
- [快速开始](#快速开始)
- [配置](#配置)
- [目录结构](#目录结构)
- [MCP 集成（给 AI 客户端用）](#mcp-集成给-ai-客户端用)
- [工程约定](#工程约定)
- [常见问题](#常见问题)
- [致谢与第三方声明](#致谢与第三方声明)
- [免责声明](#免责声明)
- [License](#license)

---

## 它解决什么问题

散户做研究最常见的三个坑：

1. **数据散**：行情在一个软件、指标在另一个网页、财报再换一个地方，拼不起来。
2. **策略无法验证**：看到一个「MACD 金叉」的说法，没法快速知道它在自己关注的票上、在自己设定的成本口径下到底赚不赚。
3. **AI 只会聊天**：把 K 线贴给 ChatGPT，它看不懂 5000 根 bar，更算不出最大回撤。

这个项目把上面三件事串成一条链路：**取数 → 指标 → 策略 → 选股 → 回测 → 复盘 → AI 解读**，
每一步都在同一个界面里，且每个数字都能追到复现命令。

## 功能一览

| 模块 | 能做什么 |
|---|---|
| **行情看盘** | 日 K / 周 K / 分时，前复权本地计算，MACD、KDJ、RSI、BOLL、ADX、CCI 等指标全部服务端算好后下发 |
| **策略信号** | 27 个注册策略（均线、MACD、KDJ、布林、突破、量价、缠论买点等），在 K 线图上直接标出买卖点 |
| **策略回测** | 次日开盘成交、整手取整、佣金/印花税/过户费/滑点/最小手续费全套摩擦；输出收益、年化、最大回撤、Sharpe、Sortino、Calmar、胜率、盈亏比、逐笔明细、权益曲线 |
| **智能选股** | 43 个选股策略（强势进攻 / 缠论 / 超跌抄底 / 稳健防守 / 趋势跟随…），全市场扫描 + 打分排序 + CSV 导出 |
| **自选与交易记录** | 自选股分组、持仓成本、买卖流水、盈亏统计 |
| **AI 分析** | 把结构化行情喂给大模型，产出「买入/观望/卖出 + 评分 + 置信度 + 关键价位」；支持 DeepSeek / 通义千问 / 智谱 / Kimi / MiniMax / SiliconFlow / Anthropic / Gemini 等 OpenAI 兼容或原生接口 |
| **大盘监控** | 指数、涨跌家数、资金流、板块轮动快照，定时采集并落盘 |
| **产业链 / 商品** | 期货主力合约行情、行业产业链上下游映射 |
| **MCP 服务** | 62 个 MCP 工具，让 Claude / Cursor 等 AI 客户端直接调用本项目的行情、选股、回测能力 |

**几个刻意的设计取舍**（也是踩坑换来的）：

- **回测不使用未来数据**：信号在第 i 根 bar 收盘产生，第 i+1 根开盘成交；止损止盈同样「当日触发、次日执行」。
- **指标做前视偏差校验**：同一根 bar 在 `limit=120` 与 `limit=140` 窗口下必须逐值相同。
- **一套信号只留一份实现**：注册策略库是唯一真相源，界面回测与 AI 工具都调它，避免「两套代码两个收益率」。
- **失败不伪装成空**：读数据库失败返回 500 并说明原因，绝不返回 `200 + []` —— 否则前端下一次保存会把历史全量覆盖掉。

## 快速开始

### 环境要求

- Python **3.10+**（推荐 3.11 / 3.12）
- Node.js **18+**（构建前端）
- Windows / macOS / Linux 均可，Windows 有一键启动脚本

### 方式一：Windows 一键启动

```bat
启动.bat
```

脚本会依次：探测 Python → 安装后端依赖 → 安装前端依赖并构建 → 启动 Flask（默认 `http://127.0.0.1:8080`）。

### 方式二：手动启动（任意平台）

```bash
# 1. 后端依赖
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# 2. 前端构建
cd frontend
npm install
npm run build
cd ..

# 3. 启动（Flask 同时托管 frontend/dist 与 /api）
python -m backend
# 或：python dev.py
```

打开 <http://127.0.0.1:8080> 即可。

### 方式三：Docker

```bash
docker compose up -d
```

### 首次启动会发生什么

- 自动创建 `data/` 目录与 SQLite 库（WAL 模式）
- 自动生成 API 认证 token → `data/.auth_token`（前端通过 `/api/health` 自动获取，无需手工配置）
- 首次访问 K 线页会开始**按需缓存**日线数据到 `data/stock_cache/*.csv`；全市场预热需要较长时间，可以在「选股」页看到缓存进度
- 不配置任何 API Key 也能用（行情、指标、策略、回测全部离线可算），只有 AI 分析模块需要 Key

## 配置

复制 `.env.example` 为 `.env`（或直接设置系统环境变量），按需填 Key：

```ini
DEEPSEEK_API_KEY=sk-xxxxxxxx
DASHSCOPE_API_KEY=sk-xxxxxxxx
ZHIPU_API_KEY=xxxxxxxx
```

AI 供应商配置在首次运行后自动生成于 `ai_config.json`，也可以在界面「设置」里改。
`api_key` 支持 `env:变量名` 写法，避免把明文密钥写进文件。

> ⚠️ **永远不要提交 `.env` 与 `ai_config.json`**。仓库的 `.gitignore` 已经排除它们。

## 目录结构

```
.
├── backend/                 Flask 后端
│   ├── app.py               应用工厂 + 路由注册
│   ├── auth/                token 鉴权中间件
│   ├── backtesting/         回测引擎、指标计算、过拟合检验（PBO/CPCV）、参数校验
│   ├── database/            SQLite 连接与迁移
│   ├── indicators/          技术指标实现
│   ├── routes/              REST 端点（行情/策略/选股/回测/监控/交易…）
│   ├── services/            数据源、缓存、AI 配置、策略编排
│   └── strategies/          27 个注册策略（K 线信号）
├── frontend/                Vue 3 + Vite 前端
│   └── src/                 14 个页面 + composables + stores
├── mcp/                     MCP 服务器（62 个工具）与自检脚本
├── third_party/chanpy/      缠论计算库（MIT，见致谢）
├── tools/                   启动器、图标检查、历史回填等运维脚本
├── tests/                   pytest 用例（接口契约、编码、真值守卫）
├── docker/                  nginx 配置
├── stock_list.json          全市场股票基础清单（代码/名称/市场）
├── dev.py                   一键开发启动器（装依赖 + 构建 + 起服务）
└── 启动.bat                 Windows 双击启动
```

运行时产生的目录（**都不进仓库**）：`data/`（行情缓存与 SQLite）、`logs/`、`frontend/dist/`、`frontend/node_modules/`、`.venv/`。

## MCP 集成（给 AI 客户端用）

`mcp/mcp_server.py` 实现了 62 个 MCP 工具，覆盖行情、指标、选股、回测、监控、交易记录、AI 分析。

以 Claude Desktop 为例，在 `claude_desktop_config.json` 里加：

```json
{
  "mcpServers": {
    "ai-stock": {
      "command": "<PYTHON_PATH>",
      "args": ["<PROJECT_ROOT>/mcp/mcp_server.py"],
      "env": { "AI_STOCK_BASE_URL": "http://127.0.0.1:8080" }
    }
  }
}
```

先启动主服务，再连 MCP。工具自检：

```bash
python mcp/test_tools.py      # 57 个用例全链路自检
python mcp/verify_stdio.py    # MCP stdio 握手 + 工具发现
```

## 工程约定

这个仓库里有一批「不写清楚就会踩第二次」的规则，详见 [`CONTRIBUTING.md`](CONTRIBUTING.md)：

- 回归基线：`python mcp/test_tools.py`（57 用例）
- 改动后必须重跑：接口契约、畸形输入、前端路由探针
- 量化结论必须配基准、做子期稳定性与安慰剂检验（`backend/backtesting/signal_significance.py`）
- 数据库读失败不许伪装成空数据

## 常见问题

**Q：为什么界面显示「数据截止 12-02」而不是今天？**
A：选股用的是本地缓存，缓存有 TTL（默认 24h）。界面会显式标注数据截止日，避免把旧数据当实时。点「更新缓存」可强制刷新。

**Q：必须联网吗？**
A：行情需要。指标计算、策略信号、回测、选股打分全部在本地算，不依赖外部服务。

**Q：AI 分析必须买 API 吗？**
A：可以接任意 OpenAI 兼容网关，包括本地部署的模型。不配 Key 时 AI 模块会明确提示，不影响其他功能。

**Q：为什么 K 线第一次打开很慢？**
A：首次需要从数据源拉全历史并计算指标，之后走本地 CSV 缓存。缓存命中通常在百毫秒级。

## 致谢与第三方声明

完整清单见 [`docs/THIRD_PARTY_NOTICES.md`](docs/THIRD_PARTY_NOTICES.md)。核心几项：

- **[chan.py](https://github.com/Vespa314/chan.py)**（MIT © 2022 Memos）— 缠论笔/线段/中枢/买卖点计算，位于 `third_party/chanpy/`，未改动核心算法，仅作为库调用。**本项目缠论相关信号建立在它的实现之上，特此致谢。**
- **[lightweight-charts](https://github.com/tradingview/lightweight-charts)**（Apache-2.0 © TradingView）— K 线渲染。
- **[Font Awesome Free](https://fontawesome.com/)**（图标 CC BY 4.0 / 字体 SIL OFL 1.1 / 代码 MIT）— 界面图标。
- **Vue 3 / Vite / Pinia / Vue Router / marked / markdown-it / KaTeX / Shiki** — 前端基础设施，均为 MIT。
- **Flask / pandas / NumPy / requests / httpx / akshare** — 后端基础设施（BSD-3 或 MIT）。
- **数据来源**：新浪财经、腾讯财经、东方财富等公开行情接口。本项目只做个人研究用途的数据聚合，不存储、不转售原始行情。

如果你认为某处引用未恰当署名，请开 issue，会立即修正。

## 免责声明

**本项目仅用于技术学习与个人研究，不构成任何投资建议。**

- 所有回测收益均为历史模拟结果，不代表未来表现；回测收益受参数、样本区间、交易成本假设影响，换个区间可能符号相反。
- 数据来自公开第三方接口，可能存在延迟、缺失、错误。
- 据此操作，风险自负。详见 [`DISCLAIMER.md`](DISCLAIMER.md)。

## License

[MIT](LICENSE) © 2026 AI Stock Analysis contributors

第三方组件遵循其各自许可证；`third_party/chanpy/LICENSE` 为原始 MIT 许可，未做修改。
