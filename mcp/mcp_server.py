"""智能交易分析系统 · MCP 服务端

把后端 67 个 /api 端点包装成 MCP 工具，让 AI 能直接操作网页的任意功能——
用于自动化测试、回归验证、批量数据采集。

工具分 8 组：
  系统 / 行情 / K线与指标 / 策略 / 选股 / 自选股 / AI分析 / 交易与监控

运行：python mcp/mcp_server.py          （stdio，供 MCP 客户端拉起）
配置：~/.workbuddy/mcp.json 里加 { "mcpServers": { "stock-analysis": {...} } }
"""
from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Annotated, Any

sys.path.insert(0, str(Path(__file__).parent))

from mcp.server.mcpserver import MCPServer

import stock_api as api

mcp = MCPServer(
    name="stock-analysis",
    version="1.0.0",
    description="智能交易分析系统的 MCP 服务端，覆盖行情/策略/选股/AI 全功能",
    instructions=(
        "智能交易分析系统的 MCP 服务。覆盖行情、K线、指标、策略信号、选股、"
        "自选股、AI 分析、缠论监控全部功能。\n\n"
        "股票代码格式：6 位数字（600036 / 000001），也可带前缀（sh600036 / sz000001）。\n"
        "所有工具都返回 JSON。错误会明确报出后端状态码与原因，不会静默失败。\n"
        "K 线类工具默认裁剪输出避免撑爆上下文，需要全量用 limit 参数控制。"
    ),
)

Code = Annotated[str, "股票代码，如 600036 或 sh600036"]
Date = Annotated[str, "日期 YYYY-MM-DD"]


def _e(err: Exception) -> dict:
    """把异常转成结构化错误，让调用方能分辨是参数错还是后端挂了。"""
    if isinstance(err, api.ApiError):
        return {"ok": False, "status": err.status, "error": err.message, "detail": err.body}
    return {"ok": False, "status": -1, "error": f"{type(err).__name__}: {err}"}


# ══════════════════════════════════════════════════════════
# 一、系统
# ══════════════════════════════════════════════════════════

@mcp.tool(description="后端健康检查。返回运行状态、构建版本号（版本变化=后端已重启）。排查一切问题的第一步。")
def system_health() -> dict:
    try:
        d = api.get("/api/health")
        # 脱敏：health 端点会返回完整 auth_token，不该出现在对话/日志里
        if isinstance(d, dict) and d.get("auth_token"):
            d = {**d, "auth_token": "<已脱敏，客户端内部使用>"}
        return d
    except Exception as e:
        return _e(e)


@mcp.tool(description="接口文档与自检清单。返回所有可用端点列表，可用于确认某个功能的服务端路径。")
def system_api_docs() -> dict:
    try:
        return api.get("/api/docs")
    except Exception as e:
        return _e(e)


@mcp.tool(description="性能统计：各接口耗时排行、缓存命中率。用于定位慢接口。")
def system_perf() -> dict:
    try:
        return api.get("/api/perf")
    except Exception as e:
        return _e(e)


@mcp.tool(description=(
    "重新读取认证 token 并清空响应缓存。后端重启后调用，避免 401。"
    "正常使用不需要手动调——客户端会在 401 时自动刷新。"
))
def system_reset_cache() -> dict:
    api.reset_token_cache()
    return {"ok": True, "message": "token 缓存与响应缓存已清空"}


# ══════════════════════════════════════════════════════════
# 二、行情
# ══════════════════════════════════════════════════════════

@mcp.tool(description=(
    "实时行情：最新价、涨跌幅、开高低收、成交量额、市值。单个股票快照。\n"
    "取不到数据时返回 error，且 **price / prev_close 为 null（不是 0 元）**、"
    "quote_available=false —— 不得把 null 当 0 元股票继续推断（T270）。"
))
def stock_realtime(code: Code) -> dict:
    try:
        return api.get("/api/stock/realtime", {"code": code}, use_cache=True)
    except Exception as e:
        return _e(e)


@mcp.tool(description="个股详细资料：公司简介、财务摘要、所属行业、上市信息。")
def stock_profile(code: Code) -> dict:
    try:
        return api.get("/api/stock/profile", {"code": code})
    except Exception as e:
        return _e(e)


@mcp.tool(description=(
    "找同类股（T298 · 2026-10-22）：按 **形态 / 趋势位置 / 波动水平 / 量能节奏** 四维相似度，"
    "在全市场（本地 5289 只日K缓存，不触网）找出与目标股最像的股票。\n"
    "用途：用户说「我喜欢这只，找找同类的」「走势图形差不多的还有哪些」时直接调用。\n"
    "返回：target（目标股画像 + 60 点归一化曲线）、results[]（score 0-100 + dims 各维度 0-100 + "
    "same_industry 标记）、weights（实际生效权重）。\n"
    "score 是加权综合分：shape(形态) 默认 0.5 权重，趋势/波动/量能各 0.15/0.15/0.10，同行业另加 0.10。\n"
    "索引未就绪时返回 building=true（首次构建约 7 秒），稍后重试即可。"
))
def similar_stocks(
    code: Annotated[str, "股票代码或名称：600036 / sh600036 / 招商银行"],
    limit: Annotated[int, "返回条数，默认 20，最大 200"] = 20,
    same_industry: Annotated[bool, "只看同行业，默认 false"] = False,
    shape: Annotated[float, "形态相似权重 0-1（默认 0.5，最影响结果）"] = 0.5,
    trend: Annotated[float, "趋势位置权重 0-1（默认 0.15）"] = 0.15,
    vol: Annotated[float, "波动水平权重 0-1（默认 0.15）"] = 0.15,
    energy: Annotated[float, "量能节奏权重 0-1（默认 0.10）"] = 0.10,
) -> dict:
    try:
        return api.trim(api.get("/api/similar", {
            "code": code, "limit": limit,
            "same_industry": "1" if same_industry else "",
            "shape": shape, "trend": trend, "vol": vol, "energy": energy,
        }), max_items=limit)
    except Exception as e:
        return _e(e)


@mcp.tool(description=(
    "相似股索引状态（T298g）：ready/building/count/built_at。"
    "调用 similar_stocks 前若返回 building=true 或结果为空，先用它确认索引是否就绪；"
    "count=0 或 built_at 过旧（>6h）则调用 similar_index_rebuild 重建。"
))
def similar_index_status() -> dict:
    try:
        return api.get("/api/similar/status")
    except Exception as e:
        return _e(e)


@mcp.tool(description=(
    "重建相似股形态索引（T298g，约 7-15 秒）。"
    "适用：索引为空 / 过期 / 新增股票后需立即参与匹配。返回 {ok,count,seconds}。"
))
def similar_index_rebuild() -> dict:
    try:
        return api.post("/api/similar/rebuild")
    except Exception as e:
        return _e(e)



@mcp.tool(description=(
    "分时数据：当日逐分钟价格与均价，用于画分时图。\n"
    "points_available=false 时**必须看 no_points_reason 判断是哪一种空**（互斥，T277）：\n"
    "  · code_not_found=true ⇒ 该代码**查无此股**（不在市场清单，可能已退市/换码）——"
    "不是「还没开盘」，请核对代码，勿据此编造分析；\n"
    "  · no_points_reason='no_points_today' ⇒ 标的存续（有 name）但今日无分时点（未开盘/停牌）；\n"
    "  · no_points_reason='data_unavailable' ⇒ 标的在清单中、源本次未返回点（疑似源故障，可重试）；\n"
    "  · no_points_reason='stale_quote'（T284）⇒ **今日全 0 量**（退市/换码旧码常只有一根 0930 占位点；"
    "长期停牌股可能返回全天多点、每点 volume 都是 0），data_date 是最后成交日 —— "
    "这**不是今日分时**，不得当作当日走势或据此判断涨跌；**不得据此断言该股已退市**"
    "（停牌、退市、换码都会出现这一形态，需另查公告或上市状态）；\n"
    "    该态下（T286）`date` 为**空串**、`points` 为**空数组**（源返回的占位点已剔除，"
    "不再有「今天 0930 成交 X 元」的点位），残值价见 `stale_price`（最后成交价，**不是今日价**）；"
    "要日期只看 `data_date`（YYYY-MM-DD）；\n"
    "  · no_points_reason='source_error'（另带 error）⇒ 分时源请求失败。\n"
    "  · points_is_historical=true（T289）⇒ **这不是今日分时**：源把某个历史交易日"
    "（见 data_date，YYYY-MM-DD）的**完整分时**当成当日返回（每点 volume>0，所以不是 stale_quote）；"
    "points 保留原样但**属于 data_date 那一天**，不得当作今日走势 / 成交量 / 涨跌幅，"
    "也不得用今日 pre_close 计算涨跌幅；market_date 是当前市场交易日，二者不等就是历史快照。\n"
    "**pre_close 为 null 表示昨收取不到，不是 0 元**（T270）。"
))
def stock_intraday(code: Code) -> dict:
    try:
        r = api.trim(api.get("/api/stock/intraday", {"code": code}), max_items=300)
        # T277：后端已下发三态标记，MCP 层补一句人话 —— 只给 `points=[]` 时 agent 会把
        #   「查无此股」读成「还没开盘」（T273 的 notice 约定：布尔标记不裸奔）。
        if isinstance(r, dict):
            _reason = r.get('no_points_reason')
            if r.get('points_is_historical') is True:
                # T289：历史快照（往日完整分时被当「当日分时」下发）—— 点位是真的，日子不是今天
                r = dict(r)
                _hdd = r.get('data_date') or '某个历史交易日'
                _mkt = r.get('market_date') or '未知'
                r['notice'] = (f"这是 **{_hdd} 的历史分时快照**，不是今日（市场交易日 {_mkt}）行情："
                               "points 里的点位属于那一个历史交易日，"
                               "**不得当作今日走势 / 成交量 / 涨跌幅**，也不得用今日 pre_close 计算涨跌幅；"
                               "要看最新行情请用日K或 realtime")
            elif r.get('code_not_found') is True:
                r = dict(r)
                r['notice'] = ("该代码查无此股：不在市场清单中（可能已退市或换码），"
                               "points 为空表示这只股票不存在，**不是「还没开盘」**，"
                               "请核对代码、勿据此编造行情或分析")
            elif _reason == 'no_points_today':
                r = dict(r)
                r['notice'] = (f"标的「{r.get('name')}」存续，但今日暂无分时点"
                               "（未开盘或停牌）；这不是查无此股，可稍后重试或改看日K")
            elif _reason == 'data_unavailable':
                r = dict(r)
                r['notice'] = ("分时源本次未返回任何点，但该标的在市场清单中（疑似源故障）；"
                               "这不代表股票不存在，可稍后重试")
            elif _reason == 'stale_quote':
                # T284：今日全 0 量 ≠ 今日分时（退市/换码/长期停牌都可能，禁止断言退市）
                r = dict(r)
                _dd = r.get('data_date') or '未知'
                # T286：残值价走 `stale_price`（`points` 已清空、`pre_close` 可能缺）
                _px = r.get('stale_price')
                if _px is None:
                    _px = r.get('pre_close')
                r['notice'] = (f"该标的**今日无成交**（点量全为 0，最后成交日 {_dd}"
                               + (f"、残值价 {_px}" if _px is not None else "")
                               + "）—— 可能是**停牌 / 退市 / 换码**，这**不是今日分时行情**，"
                               "不得当作当日走势、成交量或据此判断涨跌；"
                               "也不得仅凭此断言该股已退市；要看历史请用日K。"
                               "（`date` 为空、`points` 为空表示无今日分时点，"
                               "不是「今天 0 点」；真实日期只看 data_date）")
        return r
    except Exception as e:
        return _e(e)


def _valid_code(code) -> bool:
    """股票代码格式校验（与 backend.core.code_utils._valid_code 保持一致）。

    T262：stock_detail 是本层唯一把 code 拼进 URL path 的工具，非法输入（空 / 非 ASCII /
    特殊字符）会在 _with_prefix / urlopen 处崩成 IndexError / UnicodeEncodeError，
    而不是结构化 400。前置校验，非法 code 直接返回统一失败形态。
    """
    c = str(code or '').strip().lower()
    return bool(re.fullmatch(r'(sh|sz|bj)?[0-9]{6}', c))


@mcp.tool(description=(
    "股票详情聚合（basic_info + realtime 一次拿全）。\n"
    "code_not_found=true 表示**该代码不存在于市场清单**（查无此股 / 已退市换码）："
    "此时 basic_info 为空对象、realtime 为 null —— 这是「没有这只股票」，"
    "**不是「查到了但字段没填」**，不得据此编造行情或分析（T273）。\n"
    "negative_cached=true 表示本次结果来自 30 秒负缓存（同一错码刚查过，结论相同、返回更快）。"
    "delisted=true 表示**已退市**（名称以「退」结尾）：realtime.price 是最后成交价，"
    "**不是今日实时价**（数据日见 data_date），涨跌幅不适用（T273）。"
))
def stock_detail(code: Code) -> dict:
    code = str(code or '').strip().lower()
    if not _valid_code(code):
        return {"ok": False, "status": 400, "error": "无效的股票代码格式（应为 6 位数字）"}
    full = code if code[:2] in ("sh", "sz", "bj") else _with_prefix(code)
    try:
        r = api.get(f"/api/stock/detail/{full}")
        # T273：查无此股必须给 agent 一句人话 —— 后端已下发 code_not_found，但原样透传时
        #   AI 会把 basic_info={} + realtime=null 读成「查到了但字段空」继续编分析。
        #   只给布尔不给解释 = 不可解释标记裸奔；对齐 T265 的 notice 约定（不混入业务字段）。
        if isinstance(r, dict) and r.get("code_not_found") is True:
            r = dict(r)
            _cache = "（本次来自 30 秒负缓存）" if r.get("negative_cached") is True else ""
            r["notice"] = (
                f"该代码查无此股{_cache}：不在市场清单中（可能已退市或换码），"
                "basic_info 为空、realtime 为 null 表示这只股票不存在，不是字段缺失，"
                "请勿据此编造行情或分析"
            )
        elif isinstance(r, dict) and r.get("delisted") is True:
            # T273 扩展：`delisted` 是同一族「无消费方的裸布尔」——后端按「名称以退结尾」判定，
            #   全仓前端/MCP 零消费点（grep 实证）。实测 300029 返回 realtime.price=0.12 /
            #   turnover=0 / data_date=2026-07-09：agent 若把 0.12 当今日价，就是 T269 的
            #   「残值价当实时价」在 stock_detail 面的复现。补一句人话 + description 说明。
            r = dict(r)
            _dd = r.get("data_date") or "未知"
            _px = (r.get("realtime") or {}).get("price")
            r["notice"] = (
                f"该标的已退市，realtime.price={_px} 为最后成交价（数据日 {_dd}），"
                "不是今日实时价、涨跌幅不适用；如已换码请查新代码"
            )
        return r
    except Exception as e:
        return _e(e)


def _with_prefix(code: str) -> str:
    c = code[-6:]
    return ("sh" if c[0] == "6" else "sz") + c


@mcp.tool(description="大盘指数：上证/深证/创业板等主要指数实时点位与涨跌幅。")
def market_indices() -> dict:
    try:
        return api.get("/api/market/indices", use_cache=True)
    except Exception as e:
        return _e(e)


@mcp.tool(description="板块涨跌排行：各行业/概念板块的涨跌幅与领涨股。")
def market_sectors() -> dict:
    try:
        return api.get("/api/market/sectors")
    except Exception as e:
        return _e(e)


@mcp.tool(description="市场涨跌榜：涨幅榜、跌幅榜、成交额榜、振幅榜。limit 控制每榜条数（默认 20）。")
def market_top_movers(
    limit: Annotated[int, "每榜返回条数，默认 20"] = 20,
) -> dict:
    try:
        return api.trim(api.get("/api/market/top_movers", {"limit": limit}), max_items=limit)
    except Exception as e:
        return _e(e)


@mcp.tool(description=(
    "个股市场洞察：关键指标、资金归因、买卖建议。\n"
    "无数据时 no_data=true 且 no_data_reason∈{code_not_found, data_unavailable}；"
    "此时 quote 各字段为 **null（不是 0 元，不可当作现价）**、advice.action=暂无法评估"
    "（T263/T265）。quote_available=false 表示现价不可用（停牌/实时源缺失），"
    "此时同样不得把缺值当 0 元。\n"
    "quote_stale=true 表示**有价但不是今日成交价**（停牌/退市/换码的残值价，零成交且数据日"
    "远早于今日）：price 可读但涨跌幅不适用，**不可当作今日实时价**；此时趋势与建议不适用，"
    "`advice.action=暂不评估`、`trend.verdict=数据已停更，暂不判断趋势`，不可当作当前买卖信号（T269/T275）。"
))
def market_stock_insight(code: Code) -> dict:
    try:
        r = api.get("/api/market/stock_insight", {"code": code})
        # T265：空态显式 notice —— MCP 是本口径的**真实下游**（AI agent 直接读 quote.price
        # 就下结论），故在结构化结果里补一句人可读的「不可当 0 元」，与 no_data/quote_available
        # 标记互补（与 T252 的 `notice` 约定一致，不混入业务字段）。
        if isinstance(r, dict) and r.get("no_data"):
            r = dict(r)
            r["notice"] = (
                "该代码不在市场清单中，无任何行情数据（quote 各字段为 null，不可当作 0 元）"
                if r.get("no_data_reason") == "code_not_found"
                else "该标的行情数据暂不可用（quote 各字段为 null，不可当作 0 元），可稍后重试"
            )
        elif isinstance(r, dict) and r.get("quote_available") is False:
            # T265：**兄弟形态**（K 线在、实时源缺失/停牌 ⇒ no_data=false 但 quote 全 null）。
            # 只按 no_data 加 notice 会漏掉这条路径 —— 而它恰恰是「agent 拿到 None 现价
            # 继续算」最容易踩的一条（no_data=false 看上去像一次正常分析）。
            r = dict(r)
            r["notice"] = (
                "该标的现价暂不可用（实时源缺失/停牌），quote 各字段为 null，"
                "不可当作 0 元；其余指标仍可参考"
            )
        elif isinstance(r, dict) and r.get("quote_stale") is True:
            # T269：**第三态** —— 有价（quote_available=true）但零成交 + 数据日停更 ⇒
            # 这个价是停牌/退市/换码前的残值。只按 quote_available 判会把 0.12 / 8.17
            # 当「今日现价」交给 agent（实测 300029 / 430047）。
            r = dict(r)
            _dd = r.get("data_date") or "未知"
            r["notice"] = (
                f"该标的当前无成交（停牌/退市/换码），quote.price 为最后成交价（数据日 {_dd}），"
                "涨跌幅不适用 —— 不可当作今日实时价；其余指标为该日收盘后的静态值，"
                "advice.action=暂不评估（不构成当前买卖信号）"
            )
        return r
    except Exception as e:
        return _e(e)


@mcp.tool(description=(
    "A股全市场列表（股票池 + 当前页批量行情）。约 5600 只，支持板块过滤/搜索/排序/分页。\n"
    "注意：这是【个股列表】不是【市场总览】——要指数用 market_indices，要板块用 market_sectors，"
    "要涨跌统计用 market_top_movers。"
))
def market_all(
    market: Annotated[str, "市场过滤：all=全部 / sh=沪市 / sz_main=深主板 / sz_gem=创业板 / kcb=科创板 / bj=北交所"] = "all",
    page: Annotated[int, "页码，从 1 开始"] = 1,
    page_size: Annotated[int, "每页条数 10~10000，默认 50"] = 50,
    sort: Annotated[str, "排序字段：code / price / pct / amount / turnover"] = "code",
    order: Annotated[str, "排序方向：asc / desc"] = "asc",
    search: Annotated[str, "按代码或名称模糊搜索"] = "",
) -> dict:
    # 2026-10-09（MCP 巡检）：原描述写作「市场总览：指数+板块+涨跌统计的聚合数据」，
    # 与后端实现完全不符——后端 /api/market/all 的 docstring 是「A股全市场列表（股票池+
    # 当前页批量行情）」，返回 {stats, stocks[50], total}。且原参数只有 code，
    # 而后端认的是 market/page/pageSize/sort/order/search，code 被直接忽略。
    # 描述误导 + 参数无效，两者一并修正。
    try:
        params = {"market": market, "page": page, "pageSize": page_size,
                  "sort": sort, "order": order}
        if search:
            params["search"] = search
        return api.get("/api/market/all", params)
    except Exception as e:
        return _e(e)


# ══════════════════════════════════════════════════════════
# 三、K 线与指标
# ══════════════════════════════════════════════════════════

@mcp.tool(description=(
    "K线 + 40 项技术指标 + 交易信号。核心工具。\n"
    "ktype: day / week / month；limit: 返回末尾 N 根（默认 30，传 0 取全量）。\n"
    "strategies: 逗号分隔的策略 key，可选（如 macd_cross,king_strategy_v7）。\n"
    "注1：月K 为日K 本地聚合（302 条，2001 年起，数据源原生月K 不可靠）。\n"
    "注2：limit 过大时响应会被裁剪，返回体里 _truncated_fields 会说明裁了哪个字段。"
))
def stock_kline(
    code: Code,
    ktype: Annotated[str, "周期：day / week / month"] = "day",
    limit: Annotated[int, "返回末尾 N 根，默认 30，传 0 取全量"] = 30,
    strategies: Annotated[str, "策略 key 逗号分隔，留空=全部"] = "",
) -> dict:
    try:
        # 2026-10-09（端到端一致性测试发现）：signals_limit 传给后端，让**后端**裁剪信号。
        # 原先只在 MCP 这层按 limit 裁，导致返回里同时出现两个语义相反的标记：
        #   后端 signals_truncated:false（79<100 未触发）
        #   MCP  _signals_truncated:"共79条仅返回末尾5条"（按 limit 裁了）
        # AI/前端读到会困惑。改由后端统一裁剪，MCP 层不再二次裁。
        data = api.get(
            "/api/stock/kline",
            {"code": code, "ktype": ktype, "limit": limit or "",
             "signals_limit": limit or "", "strategies": strategies or None},
            use_cache=bool(limit),
        )
        # trim 只裁 kline/signals 这类已知长数组（且标在顶层、数组保持纯净），
        # 未列入的字段交给 stock_api._enforce_limit 的出口兜底
        return api.trim(data, max_items=limit or 30)
    except Exception as e:
        return _e(e)


CmdCode = Annotated[str, "商品代码：hf_GC/hf_SI/hf_CL/hf_OIL/nf_AU0/nf_AG0/nf_SC0/nf_CU0/AU0，也可传中文名（纽约黄金、沪金主力）"]


@mcp.tool(description="大宗商品实时行情：贵金属/能源/基本金属/农产品，国内与国际并列，含涨跌幅、国际锚点折算价与内外价差（已按增值税还原）。")
def commodity_list(market: Annotated[str, "intl=仅国际 / cn=仅国内 / 空=全部"] = "") -> dict:
    try:
        data = api.get("/api/commodity/list", {"market": market} if market else None)
        return api.trim(data, max_items=60)
    except Exception as e:
        return _e(e)


@mcp.tool(description="大宗商品K线+技术指标（MA/MACD/KDJ/BOLL/DMI/SAR 与策略信号）。ktype=day/week/month；24 小时交易品种，日线末根随盘中实时更新。")
def commodity_kline(code: CmdCode,
                    ktype: Annotated[str, "周期：day / week / month"] = "day",
                    limit: Annotated[int, "返回末尾 N 根，默认 60，传 0 取全量"] = 60) -> dict:
    try:
        data = api.get("/api/commodity/kline",
                       {"code": code, "ktype": ktype, "limit": limit or ""})
        return api.trim(data, max_items=limit or 60)
    except Exception as e:
        return _e(e)


@mcp.tool(description="大宗商品当日分时（逐分钟价格），返回点位与昨收，用于盘中走势。")
def commodity_intraday(code: CmdCode) -> dict:
    try:
        return api.get("/api/commodity/intraday", {"code": code})
    except Exception as e:
        return _e(e)


@mcp.tool(description="基本面财务数据：ROE、净利、营收及同比增速。")
def stock_info(code: Code) -> dict:
    try:
        return api.get("/api/stock/info", {"code": code})
    except Exception as e:
        return _e(e)


@mcp.tool(description="历史K线（不含指标计算，比 stock_kline 快）。用于只要 OHLCV 的场景。")
def stock_history(
    code: Code,
    limit: Annotated[int, "末尾 N 条，默认 120"] = 120,
) -> dict:
    try:
        return api.trim(api.get("/api/stock/history", {"code": code, "limit": limit}), max_items=limit)
    except Exception as e:
        return _e(e)


@mcp.tool(description="缠论分析：分型、笔、线段、中枢、买卖点。nc=1 强制重算。")
def chan_analysis(
    code: Code,
    ktype: Annotated[str, "周期：day / week / month"] = "day",
    no_cache: Annotated[bool, "true=跳过缓存强制重算"] = False,
) -> dict:
    try:
        return api.get("/api/kline/chan",
                       {"code": code, "ktype": ktype, "nc": "1" if no_cache else ""})
    except Exception as e:
        return _e(e)


# ══════════════════════════════════════════════════════════
# 四、策略
# ══════════════════════════════════════════════════════════

@mcp.tool(description="策略清单：所有已注册策略的 key、名称、分类、说明。新增策略后用它确认 key。")
def strategy_list() -> dict:
    try:
        return api.get("/api/strategy/list", use_cache=True)
    except Exception as e:
        return _e(e)


@mcp.tool(description=(
    "检测交易信号。传代码+策略即可（服务端自动拉K线），"
    "或直接传自己的 kline 数组做离线检测。\n"
    "返回买卖信号列表，含策略名、价格、日期、强度权重。"
))
def strategy_signals(
    code: Annotated[str, "股票代码；与 kline 二选一"] = "",
    strategies: Annotated[str, "策略 key 列表"] = "",
    kline: Annotated[list | None, "可选：自行提供的 K 线数组"] = None,
) -> dict:
    try:
        strategies_list = [s.strip() for s in strategies.split(",") if s.strip()]
        if kline:
            payload = {"kline": kline, "strategies": strategies_list}
        elif code:
            kd = api.get("/api/stock/kline", {"code": code, "limit": 10000}, raw=True)
            payload = {"kline": kd.get("kline", []), "strategies": strategies_list}
        else:
            return {"ok": False, "error": "必须提供 code 或 kline 其中之一"}
        return api.trim(api.post("/api/strategy/signals", payload), max_items=100)
    except Exception as e:
        return _e(e)


@mcp.tool(description="信号强度评分：多空分值、情绪、置信度、分类得分。传代码自动取信号。")
def strategy_score(
    code: Code = "",
    signals: Annotated[list | None, "可选：自行提供的信号数组"] = None,
) -> dict:
    try:
        if signals is None:
            kd = api.get("/api/stock/kline", {"code": code, "limit": 10000}, raw=True)
            signals = kd.get("signals", [])
        return api.post("/api/strategy/score", {"signals": signals})
    except Exception as e:
        return _e(e)


@mcp.tool(description="多空力量综合评分：资金流、均线、动量多维打分。")
def multi_space_strength(
    code: Code = "",
    kline: Annotated[list | None, "可选：自行提供的 K 线数组（需 ≥20 条）"] = None,
) -> dict:
    try:
        if kline is None:
            kd = api.get("/api/stock/kline", {"code": code, "limit": 10000}, raw=True)
            kline = kd.get("kline", [])
        return api.post("/api/strategy/multi_space_strength", {"kline": kline})
    except Exception as e:
        return _e(e)


@mcp.tool(description="信号准确性回测：按 1/3/5/10 日窗口统计各策略胜率。需 ≥30 根 K 线。")
def strategy_accuracy(
    code: Code = "",
    strategies: Annotated[str, "策略 key 列表，留空=全部"] = "",
    kline: Annotated[list | None, "可选：自行提供的 K 线数组"] = None,
) -> dict:
    try:
        strat_list = [s.strip() for s in strategies.split(",") if s.strip()]
        if kline is None:
            kd = api.get("/api/stock/kline", {"code": code, "limit": 10000}, raw=True)
            kline = kd.get("kline", [])
        return api.post("/api/strategy/accuracy",
                        {"kline": kline, "strategies": strat_list or None})
    except Exception as e:
        return _e(e)


# ══════════════════════════════════════════════════════════
# 五、选股
# ══════════════════════════════════════════════════════════

@mcp.tool(description="全市场股票池：全部可选股票的代码、名称、市场。约 5600 只。返回前 200 条 + 总数。")
def selection_stocks() -> dict:
    try:
        # 后端返回全量 5597 只（449KB），这里只要前 200 条，
        # 直接取字段避免把 44 万字符传回再裁剪。
        d = api.get("/api/selection/stocks", raw=True)
        stocks = d.get("stocks", [])
        return {
            "count": d.get("count"),
            "cached": d.get("cached"),
            "returned": len(stocks[:200]),
            "stocks": stocks[:200],
            "_note": f"共 {len(stocks)} 只，返回前 200",
        }
    except Exception as e:
        return _e(e)


@mcp.tool(description="选股策略清单（选股引擎的独立策略体系，与 strategy_list 不同）。")
def selection_strategies() -> dict:
    try:
        return api.get("/api/selection/strategies", use_cache=True)
    except Exception as e:
        return _e(e)


@mcp.tool(description=(
    "执行全市场选股。耗时较长（分钟级），会阻塞直到完成。\n"
    "注意：缓存任务进行中会返回 409，需先查 selection_cache_status。"
))
def selection_run(strategies: Annotated[str, "策略 key 列表，留空=引擎默认"] = "") -> dict:
    try:
        strat_list = [s.strip() for s in strategies.split(",") if s.strip()]
        return api.post("/api/selection/run", {"strategies": strat_list or None}, timeout=600)
    except Exception as e:
        return _e(e)


@mcp.tool(description="选股缓存状态：是否运行中、已缓存 / 待更新股票数。选股前先查这个。")
def selection_cache_status() -> dict:
    try:
        return api.get("/api/selection/cache_status", use_cache=True)
    except Exception as e:
        return _e(e)


@mcp.tool(description="停止正在运行的选股任务。")
def selection_stop() -> dict:
    try:
        return api.post("/api/selection/stop")
    except Exception as e:
        return _e(e)


@mcp.tool(description="启动选股缓存预热（后台异步，立即返回）。")
def selection_cache_start() -> dict:
    try:
        return api.post("/api/selection/cache_start")
    except Exception as e:
        return _e(e)


@mcp.tool(description="查看选股缓存进度百分比。")
def selection_cache_progress() -> dict:
    try:
        return api.get("/api/selection/cache_progress")
    except Exception as e:
        return _e(e)


# ══════════════════════════════════════════════════════════
# 六、自选股
# ══════════════════════════════════════════════════════════

@mcp.tool(description="自选股列表（含分组、备注、加入时间）。")
def favorites_list() -> dict:
    try:
        return api.get("/api/favorites")
    except Exception as e:
        return _e(e)


@mcp.tool(description="添加自选股。已存在会返回 409。code 支持 600036 或 sh600036。")
def favorites_add(
    code: Code,
    name: Annotated[str, "股票名称，可留空（服务端会自动查）"] = "",
    group: Annotated[str, "分组名，默认「默认组」"] = "默认组",
) -> dict:
    try:
        # T652：键名对齐后端 —— 原发 stockName 而后端只读 name，AI 传入的股票名称被静默丢弃
        # （服务端兜底自动查名掩盖了症状，但显式名称应生效，如「招商银行(港股)」这类自定义名）。
        return api.post("/api/favorites/add", {"code": code, "name": name, "group": group})
    except Exception as e:
        return _e(e)


@mcp.tool(description="删除自选股。不存在返回 404。")
def favorites_remove(code: Code) -> dict:
    try:
        return api.post("/api/favorites/remove", {"code": code})
    except Exception as e:
        return _e(e)


@mcp.tool(description=(
    "批量查股票最新价与涨跌幅。codes 逗号分隔（**不必在自选里**，任意 A 股代码均可，"
    "T651 修复后按请求集合精确返回）；留空=全部自选股。\n"
    "turnover / volume_ratio / market_cap 为 null 表示该字段取不到（不是 0）——"
    "0 只代表真实 0（T270）。"
))
def favorites_prices(codes: Annotated[str, "代码列表，逗号分隔；留空=全部自选股"] = "") -> dict:
    try:
        return api.get("/api/favorites/prices", {"codes": codes or None})
    except Exception as e:
        return _e(e)


@mcp.tool(description=(
    "设置某只自选股的分组（把 code 这只票归到 group 组）。\n"
    "⚠️ 后端没有「建组 / 改名 / 删组」独立端点：分组集合 = 已有自选股的 group 名集合，"
    "给一只票设一个新 group 名即等于新建该组；组内无股票后该组自然消失。\n"
    "分组名统一用「默认组」，不要写「默认」。\n"
    "T160 修：原实现发 {action,name,old_name}，而后端只认 {code,group} ⇒ 恒 404（且 move 会静默落到「默认组」）。"
))
def favorites_group(
    code: Code,
    group: Annotated[str, "目标分组名，默认「默认组」"] = "默认组",
) -> dict:
    try:
        return api.post("/api/favorites/group", {"code": code, "group": group})
    except Exception as e:
        return _e(e)


# ══════════════════════════════════════════════════════════
# 七、AI 分析
# ══════════════════════════════════════════════════════════

@mcp.tool(description=(
    "AI 投资分析报告（非流式，一次性返回完整报告）。\n"
    "⚠️ 实测耗时 51–147 秒，请给足超时。返回完整 markdown 研报。"
))
def ai_analyze(
    code: Code,
    name: Annotated[str, "股票名称，可留空"] = "",
    instruction: Annotated[str, "分析指令 / 策略 preset key（先查 analysis_strategies），留空=comprehensive"] = "",
    model: Annotated[str, "模型 id，留空=用当前默认"] = "",
) -> dict:
    try:
        # T160 修：后端 /api/analysis/ai 读的是 instruction（不是 strategy）；原实现发 strategy ⇒ 参数被静默忽略。
        body = {"code": code, "name": name, "instruction": instruction or None, "model": model or None}
        r = api.post("/api/analysis/ai", body, timeout=300)
        if isinstance(r, dict) and isinstance(r.get("content"), str):
            return {"ok": True, "code": code, "name": name,
                    "report": r["content"], "_note": "耗时可能达 2 分钟"}
        return r
    except Exception as e:
        return _e(e)


@mcp.tool(description=(
    "AI 智能分析（4 步流式）。MCP 层把 SSE 事件流聚合为结构化结果：\n"
    "content=各步骤正文拼接、steps=步骤标题、thinking=思考片段、error=错误。\n"
    "比 ai_analyze 更结构化：给的是分步骤推演 + 结论。"
))
def ai_analyze_auto(
    code: Code,
    name: Annotated[str, "股票名称"] = "",
    strategy: Annotated[str, "分析策略 key"] = "",
) -> dict:
    try:
        # T160 修：该端点是 text/event-stream，原实现当 JSON 读 ⇒ 返回被截断的原始 SSE 文本。
        return api.post_sse("/api/analysis/ai/auto",
                            {"code": code, "name": name, "strategy": strategy or None},
                            timeout=300)
    except Exception as e:
        return _e(e)


@mcp.tool(description=(
    "向 AI 提问（走检索增强，会带上该股的实时数据作为上下文）。\n"
    "⚠️ 实测 147 秒。返回 AI 的回答文本。"
))
def ai_query(
    code: Code,
    question: Annotated[str, "你的问题，如「这只票能买吗」「为什么 MACD 金叉」"],
    name: Annotated[str, "股票名称"] = "",
    strategy: Annotated[str, "分析策略 key"] = "",
) -> dict:
    try:
        body = {"code": code, "name": name, "query": question, "strategy": strategy or None}
        r = api.post("/api/analysis/ai/query", body, timeout=400)
        if isinstance(r, dict) and isinstance(r.get("content"), str):
            return {"ok": True, "question": question, "answer": r["content"],
                    "_note": "耗时可能达 2.5 分钟"}
        return r
    except Exception as e:
        return _e(e)


@mcp.tool(description=(
    "AI 智能体分析：多轮自主工具调用（查数据→算指标→出结论），SSE 事件流由 MCP 聚合为结构化结果"
    "（content/steps/thinking/queries/error）。耗时较长。"
))
def ai_agent(
    code: Code,
    name: Annotated[str, "股票名称"] = "",
    strategy: Annotated[str, "分析策略 key"] = "",
) -> dict:
    try:
        # T160 修：同 ai_analyze_auto——该端点是 SSE，原实现当 JSON 读 ⇒ 返回原始 SSE 文本。
        return api.post_sse("/api/analysis/ai/agent",
                            {"code": code, "name": name, "strategy": strategy or None},
                            timeout=400)
    except Exception as e:
        return _e(e)


@mcp.tool(description="可用分析策略清单（AI 分析用的策略，与选股策略不同）。")
def analysis_strategies() -> dict:
    try:
        return api.get("/api/analysis/strategies", use_cache=True)
    except Exception as e:
        return _e(e)


@mcp.tool(description="AI 会话列表（含消息历史）。测试会话管理用。")
def analysis_sessions() -> dict:
    try:
        return api.get("/api/analysis/sessions")
    except Exception as e:
        return _e(e)


@mcp.tool(description=(
    "删除一个 AI 会话。⚠️ 这是唯一安全的删除路径——"
    "不要用全量保存接口，那会删掉所有未提交的会话（已知 P0 缺陷）。"
))
def analysis_session_delete(session_id: str) -> dict:
    try:
        return api.delete(f"/api/analysis/sessions/{session_id}")
    except Exception as e:
        return _e(e)


@mcp.tool(description="某只股票的历史分析记忆：分析次数、评分、反馈统计、最后结论。")
def analysis_memory(code: Code) -> dict:
    try:
        return api.get("/api/analysis/memory", {"code": code})
    except Exception as e:
        return _e(e)


@mcp.tool(description="对某次分析点赞/点踩（影响后续 AI 建议）。up=true 赞。")
def analysis_feedback(
    code: Code,
    up: Annotated[bool, "true=点赞，false=点踩"] = True,
) -> dict:
    try:
        return api.post("/api/analysis/feedback", {"code": code, "up": up})
    except Exception as e:
        return _e(e)


@mcp.tool(description="AI 模型配置：已配置的厂商、模型列表。⚠️ 返回值含明文 API key，仅本地调试用。")
def ai_config() -> dict:
    try:
        cfg = api.get("/api/ai/config")
        # 脱敏：避免 key 出现在对话/日志里
        for p in cfg.get("providers", []):
            k = p.get("api_key", "")
            if k:
                p["api_key"] = f"{k[:6]}...{k[-4:]}" if len(k) > 12 else "***"
        cfg["_warning"] = "API key 已脱敏"
        return cfg
    except Exception as e:
        return _e(e)


@mcp.tool(description=(
    "测试 AI 模型连通性：发一个最小请求看能否连通，返回耗时与错误信息。\n"
    "provider 留空=用配置里的第一个。内部会自动取 base_url 与 key，"
    "不用手动传（后端该端点要求请求体自带 base_url）。"
))
def ai_config_test(
    provider: Annotated[str, "provider id（如 mimo），留空=用第一个已配置的"] = "",
) -> dict:
    try:
        cfg = api.get("/api/ai/config")
        providers = cfg.get("providers", [])
        if not providers:
            return {"ok": False, "error": "未配置任何 AI provider，先调 ai_config 看现状"}
        target = next((p for p in providers if p.get("id") == provider), None) if provider else providers[0]
        if target is None:
            return {"ok": False, "error": f"provider {provider} 不存在",
                    "available": [p.get("id") for p in providers]}
        model = next((m.get("id") for m in target.get("models", []) if m.get("enabled")), None)
        body = {"id": target.get("id"), "name": target.get("id"),
                "base_url": target.get("base_url"), "api_key": target.get("api_key"),
                "api_type": target.get("api_type")}
        if model:
            body["model"] = model
        r = api.post("/api/ai/config/test", body, timeout=90)
        if isinstance(r, dict):
            r = {**r, "tested_provider": target.get("id"), "tested_model": model}
        return r
    except Exception as e:
        return _e(e)


@mcp.tool(description="AI 用量统计：调用次数、token 消耗、按日/按模型统计。")
def ai_usage() -> dict:
    try:
        return api.get("/api/ai/usage")
    except Exception as e:
        return _e(e)


# ══════════════════════════════════════════════════════════
# 八、交易与监控
# ══════════════════════════════════════════════════════════

@mcp.tool(description="交易记录：历史买卖流水。")
def trading_records() -> dict:
    try:
        return api.get("/api/trading/records")
    except Exception as e:
        return _e(e)


@mcp.tool(description="缠论信号监控：扫描结果与错误列表。⚠️ 冷启动实测 15 秒。")
def monitor_chan_signals() -> dict:
    try:
        return api.get("/api/monitor/chan_signals", timeout=120)
    except Exception as e:
        return _e(e)


@mcp.tool(description="盘前资讯：隔夜外盘、重要消息、预期影响。")
def news_premarket() -> dict:
    try:
        return api.trim(api.get("/api/news/premarket"), max_items=50)
    except Exception as e:
        return _e(e)


@mcp.tool(description=(
    "个股新闻 AI 解读：拉取该股最近数条新闻，让 AI 逐条判「利好/利空/中性」并给短线影响。\n"
    "SSE 事件流由 MCP 聚合为结构化结果（rating=利好/利空/中性、summary、items）。\n"
    "T160 修：后端该端点**必须带 code**（原 MCP 实现无参调用 ⇒ 恒 400「缺少 code」）；"
    "它是「单股新闻解读」不是「大盘盘前资讯」。"
))
def news_premarket_analyze(
    code: Code,
    name: Annotated[str, "股票名称，可留空"] = "",
) -> dict:
    try:
        return api.post_sse("/api/news/premarket/analyze",
                            {"code": code, "name": name or code}, timeout=300)
    except Exception as e:
        return _e(e)


@mcp.tool(description=(
    "回测：按策略在历史K线上回测，返回收益、胜率、交易明细。\n"
    "策略 key 先用 backtest_strategies 查。内部自动拉全量K线（后端要求 ≥65 根）。\n"
    "口径：次日开盘成交 + 0.1% 滑点 + 买卖各 0.03% 佣金 + 卖出 0.05% 印花税；"
    "未模拟涨跌停不可成交与停牌。"
))
def backtest_run(
    code: Code,
    strategy: Annotated[str, "策略 key，如 macd_cross（先用 backtest_strategies 查）"] = "",
    stop_loss: Annotated[float, "止损比例，0.08 表示 -8%"] = 0.08,
    take_profit: Annotated[float, "止盈比例"] = 0.20,
    max_holding: Annotated[int, "最大持仓天数"] = 20,
    initial_capital: Annotated[float, "初始资金，默认 100000"] = 100000,
) -> dict:
    try:
        if not strategy:
            return {"ok": False, "error": "必须提供 strategy，先调 backtest_strategies 查可用值"}
        # DM-852：raw=True 跳过 _enforce_limit 的 48K 裁剪。否则 5914 根 K 线（4.1MB）
        # 会被裁到约 23 根，后端「≥65 根」直接拒绝，回测工具在真实链路上恒失败。
        kd = api.get("/api/stock/kline", {"code": code, "limit": 10000}, raw=True)
        kline = kd.get("kline", [])
        body = {
            "strategy": strategy,
            "symbol": code,
            "kline": kline,
            "initial_capital": initial_capital,
            "params": {"stop_loss_pct": stop_loss, "take_profit_pct": take_profit,
                       "max_holding_days": max_holding},
        }
        return api.trim(api.post("/api/backtest/run", body, timeout=300), max_items=50)
    except Exception as e:
        return _e(e)


@mcp.tool(description="可回测的策略清单。")
def backtest_strategies() -> dict:
    try:
        return api.get("/api/backtest/strategies", use_cache=True)
    except Exception as e:
        return _e(e)


@mcp.tool(description="回测历史记录。")
def backtest_history() -> dict:
    try:
        return api.get("/api/backtest/history")
    except Exception as e:
        return _e(e)


# ══════════════════════════════════════════════════════════

if __name__ == "__main__":
    mcp.run(transport="stdio")

# ══════════════════════════════════════════════════════════════════
#  第九组：单股策略自进化（2026-09-10 新增）
# ══════════════════════════════════════════════════════════════════

@mcp.tool(description=(
    "单股策略自进化（完整版）：自动搜索该股票最优的策略配方，并用未参与训练的历史年份验证。\n"
    "这是本系统最重的分析工具，单只股票需 8~60 秒（取决于 search 强度）。\n"
    "返回含：策略配方、逐折诚实验证、多基准对照、超额归因、四级结论"
    "（值得使用/勉强可用/没有优势/不要用）。\n"
    "注意：这是异步任务，本工具会自动轮询直到完成。"
))
def evolve_symbol(
    code: Code,
    search: Annotated[float, "搜索强度：0.3=快速(约3秒) / 1.0=标准(约8秒) / 2.0=彻底(约30秒)"] = 1.0,
    folds: Annotated[int, "验证折数，2~6，默认 3"] = 3,
    slippage_mult: Annotated[float, "滑点倍数，>1 模拟更差的实际成交，默认 1.0"] = 1.0,
    auto_fetch: Annotated[bool, "数据不足时是否自动补齐历史，默认 True"] = True,
) -> dict:
    import time as _t
    try:
        r = api.post("/api/evolve/submit", {
            "code": code, "search": search, "folds": folds,
            "slippage_mult": slippage_mult, "auto_fetch": auto_fetch,
        })
        if r.get("cached"):
            return r.get("report") or {}
        tid = r.get("task_id")
        if not tid:
            return r
        # 轮询直到完成（上限 300 秒）
        deadline = _t.time() + 300
        while _t.time() < deadline:
            s = api.get(f"/api/evolve/status/{tid}")
            if s.get("status") in ("done", "error"):
                rep = s.get("report") or {}
                if rep.get("error"):
                    return {"error": rep["error"], "code": code}
                return rep
            _t.sleep(1.0)
        return {"error": "演化超时（>300秒），可降低 search 后重试", "task_id": tid, "code": code}
    except Exception as e:
        return _e(e)


@mcp.tool(description=(
    "策略自进化·快速体检：只检查该股票历史数据够不够（多少根 K 线），不跑搜索，1 秒内返回。\n"
    "用途：用户要分析某股票前先探数据，避免干等。\n"
    "quality: full=充足(≥2500根) / thin=偏短(800~2500) / insufficient=不足(<800，不足以出结论)"
))
def evolve_preview(code: Code) -> dict:
    try:
        return api.post("/api/evolve/preview", {"code": code})
    except Exception as e:
        return _e(e)


@mcp.tool(description="策略自进化·参数说明：策略池、成本模型、评级含义、默认参数与搜索档位。")
def evolve_options() -> dict:
    try:
        return api.get("/api/evolve/options")
    except Exception as e:
        return _e(e)
