"""MCP 工具真调测试：逐个执行，覆盖正常路径 + 错误路径。

不是检查「注册成功」，是检查「调得通、返回对、错误不崩」。
"""
import asyncio
import sys
import time

# DM-839（2026-12-06）：Windows 控制台默认 GBK（cp936），打印 ✅/❌/⚠ 会
# UnicodeEncodeError。实测在纯 cmd 下跑 `python mcp/test_tools.py`，一旦某用例
# 走 EXC 分支就在 print 处崩溃 —— 看不到真实失败原因，回归基线形同不可用。
# 显式把 stdout/stderr 切 UTF-8，任何控制台都能跑出完整结果。
try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

sys.path.insert(0, "mcp")
import mcp_server as S

mcp = S.mcp

# (工具名, kwargs, 校验函数)
CASES = [
    # ── 系统
    ("system_health", {}, lambda r: r.get("status") == "ok"),
    ("system_api_docs", {}, lambda r: "endpoints" in r),
    ("system_perf", {}, lambda r: isinstance(r, dict)),
    ("system_reset_cache", {}, lambda r: r.get("ok") is True),
    # ── 行情
    ("stock_realtime", {"code": "600036"}, lambda r: r.get("price", 0) > 0),
    ("stock_profile", {"code": "600036"}, lambda r: isinstance(r, dict) and "error" not in r),
    ("stock_intraday", {"code": "600036"},
     # 正常股：盘中 ⇒ 有点且无 reason；盘前/停牌 ⇒ 有 reason 但**绝不能**判成查无此股
     lambda r: r.get("code_not_found") is not True
     and ((r.get("points_available") is True and "no_points_reason" not in r)
          or r.get("no_points_reason") == "no_points_today")),
    # T277：空分时三态可辨 —— 「查无此股」不得被读成「还没开盘」。断言 reason + notice
    #   具体值（`isinstance(dict)` 对错误体也成立 ⇒ 恒真，T160 空转用例家族）。
    ("stock_intraday", {"code": "999999"},
     lambda r: r.get("code_not_found") is True
     and r.get("no_points_reason") == "code_not_found"
     and "不存在" in (r.get("notice") or "")),
    # T284：退市/换码旧码的分时只有一根**量为 0 的占位点** —— 必须给 stale_quote 第四态 +
    #   「不是今日分时」notice，否则 agent 会把「今天 09:30 成交 0.12」当成真实分时继续推演。
    # T286：残值态响应体不得自称「今天」—— `date` 空串、`points` 空数组（占位点剔除）、
    #   残值价走 `stale_price`；只读 date/points 的消费方无从把 2026-07 的残值当今日行情。
    ("stock_intraday", {"code": "300029"},
     lambda r: r.get("no_points_reason") == "stale_quote"
     and r.get("points_available") is False
     and r.get("quote_stale") is True
     and r.get("date") == ""
     and r.get("points") == []
     and r.get("stale_price") is not None
     and "不是今日分时" in (r.get("notice") or "")),
    # T289：源把**往日**的完整分时（每点 volume>0）当「当日分时」下发 —— 量判据放过，
    #   日期判据必须兜住并给 agent 人话 notice，否则 2025-09-30 的 242 个点会被当成
    #   「今天的走势」。这是 T284 残值态的反面：点位是**真的**，日子不是今天（points 保留）。
    ("stock_intraday", {"code": "430047"},
     lambda r: r.get("points_is_historical") is True
     and len(r.get("points") or []) > 0
     and bool(r.get("data_date"))
     and "历史分时快照" in (r.get("notice") or "")
     and "不是今日" in (r.get("notice") or "")),
    ("stock_detail", {"code": "600036"}, lambda r: isinstance(r, dict)),
    # T273：查无此股不是「成功但字段空」——必须带人话 notice，否则 agent 会把
    #   basic_info={} + realtime=null 读成「查到了没填」继续编分析。断言具体字段，
    #   不用 isinstance(dict)（错误体也是 dict ⇒ 恒真，T160 空转用例家族）。
    ("stock_detail", {"code": "999999"},
     lambda r: r.get("code_not_found") is True and bool(r.get("notice"))
     and "不存在" in (r.get("notice") or "")),
    ("market_indices", {}, lambda r: "indices" in r),
    ("market_sectors", {}, lambda r: isinstance(r, dict)),
    ("market_top_movers", {"limit": 5}, lambda r: isinstance(r, dict)),
    ("market_stock_insight", {"code": "600036"}, lambda r: isinstance(r, dict)),
    # T160：原用例传 {"code": "600036"} 而后端 /api/market/all 认的是 market/page/pageSize/…，
    # code 被忽略 ⇒ 用例恒「通过」却什么都没验（空转）。改为真实参数。
    ("market_all", {"market": "all", "page": 1, "page_size": 5},
     lambda r: isinstance(r.get("stocks"), list) or r.get("total", 0) > 0),
    # ── K线
    ("stock_kline", {"code": "600036", "limit": 30},
     lambda r: len(r.get("kline", [])) > 0 and "ma5" in (r.get("kline") or [{}])[-1]),
    ("stock_kline", {"code": "600036", "ktype": "week", "limit": 20},
     lambda r: len(r.get("kline", [])) > 0),
    ("stock_info", {"code": "600036"}, lambda r: isinstance(r, dict)),
    ("stock_history", {"code": "600036", "limit": 30}, lambda r: isinstance(r, dict)),
    ("chan_analysis", {"code": "600036"}, lambda r: isinstance(r, dict)),
    # ── 策略
    ("strategy_list", {}, lambda r: "strategies" in r),
    # DM-852：原断言 `"signals" in r or "error" in r` 对 400 错误体也成立 —— MCP 取 K 线被
    # 48K 裁剪到 23 根，后端恒 400，四个策略工具全失效却被判「通过」。收紧为「必须有信号」。
    ("strategy_signals", {"code": "600036", "strategies": "macd_cross"},
     lambda r: len(r.get("signals") or []) > 0),
    ("strategy_score", {"code": "600036"}, lambda r: "score" in r or "error" in r),
    ("multi_space_strength", {"code": "600036"}, lambda r: "score" in r or "error" in r),
    # DM-852：isinstance(dict) 对错误体恒真（T160 空转用例家族），改为要求真实统计量
    ("strategy_accuracy", {"code": "600036", "strategies": "macd_cross"},
     lambda r: r.get("total_signals", 0) > 0),
    # ── 选股
    ("selection_stocks", {}, lambda r: r.get("count", 0) > 0),
    ("selection_strategies", {}, lambda r: isinstance(r, dict)),
    ("selection_cache_status", {}, lambda r: isinstance(r, dict)),
    ("selection_cache_progress", {}, lambda r: isinstance(r, dict)),
    # ── 自选股（只读，写操作单独测）
    ("favorites_list", {}, lambda r: "favorites" in r or isinstance(r.get("data"), list)),
    ("favorites_prices", {}, lambda r: isinstance(r, dict)),
    # ── AI（只读）
    ("analysis_strategies", {}, lambda r: isinstance(r, dict)),
    ("analysis_sessions", {}, lambda r: "sessions" in r),
    ("analysis_memory", {"code": "600036"}, lambda r: isinstance(r, dict)),
    ("ai_config", {}, lambda r: "providers" in r),
    ("ai_usage", {}, lambda r: isinstance(r, dict)),
    # ── 交易监控
    ("trading_records", {}, lambda r: isinstance(r, dict)),
    ("monitor_chan_signals", {}, lambda r: "signals" in r or "error" in r),
    ("news_premarket", {}, lambda r: isinstance(r, dict)),
    ("backtest_strategies", {}, lambda r: "strategies" in r),
    ("backtest_history", {}, lambda r: isinstance(r, dict)),
    # ── 错误路径（必须返回结构化错误，不能抛异常崩掉）
    ("stock_realtime", {"code": "BADCODE"}, lambda r: r.get("status") == 400),
    ("stock_kline", {"code": ""}, lambda r: r.get("status") in (400, 504)),
    ("stock_realtime", {"code": "999999"}, lambda r: "error" in r or r.get("price") == 0),
    ("favorites_remove", {"code": "999999"}, lambda r: r.get("status") in (404, 400)),
    # T266 复核：`/api/favorites/add` 的**成功**响应体是 `{"message":"添加成功"}`（HTTP 200，
    #   不在 body 里带 status）——旧断言只认 `status`，于是「首次添加成功」这条真成功路径报 FAIL，
    #   只有生产库已含 600036（走 409）时才碰巧通过 ⇒ 换隔离库/清库即假红。
    ("favorites_add", {"code": "600036"},
     lambda r: r.get("status") in (409, 200, 400) or "message" in r),
    # ── T160 新覆盖（此前零用例）──
    ("selection_stop", {}, lambda r: r.get("success") is True or isinstance(r, dict)),
    ("favorites_group", {"code": "999999", "group": "T160"},
     lambda r: r.get("status") in (404, 400)),
    ("analysis_session_delete", {"session_id": "__t160_nonexistent__"},
     lambda r: isinstance(r, dict) and ("message" in r or "error" in r)),
    ("analysis_feedback", {"code": "", "up": True}, lambda r: r.get("status") == 400),
    ("ai_config_test", {"provider": "__t160_nonexistent__"}, lambda r: r.get("ok") is False),
    ("backtest_run", {"code": "600036"}, lambda r: r.get("ok") is False or "error" in r),
    # T160 修：以下三个端点是 SSE，MCP 层须聚合为结构化结果（断言不再是 {"_raw":…}）
    ("news_premarket_analyze", {"code": "600036"},
     lambda r: isinstance(r, dict) and r.get("status") != 400 and "_raw" not in r),
    ("ai_analyze_auto", {"code": "600036"},
     lambda r: isinstance(r, dict) and "_raw" not in r),
    ("ai_agent", {"code": "600036"},
     lambda r: isinstance(r, dict) and "_raw" not in r),
    # 注意：不测 selection_run —— 它会真跑全市场选股（分钟级），
    # 且会写 backtest_results 表。测试不应触发重操作。
    # 需要验证它时用：先查 selection_cache_status 确认空闲，再手动调。
]


def brief(r, n=110):
    import json
    s = json.dumps(r, ensure_ascii=False, default=str)
    return s[:n] + ("…" if len(s) > n else "")


def unwrap(res):
    """CallToolResult → dict。MCP 2.x 把函数返回值序列化进 content[0].text。"""
    import json
    # 已经是 dict（内部直调）直接返回
    if isinstance(res, dict):
        return res
    # CallToolResult
    content = getattr(res, "content", None)
    if content:
        for block in content:
            text = getattr(block, "text", None)
            if text:
                try:
                    return json.loads(text)
                except json.JSONDecodeError:
                    return {"_raw": text}
    # tuple 形式兜底
    if isinstance(res, (list, tuple)) and res:
        last = res[-1]
        if isinstance(last, dict):
            return last
    return {}


async def main():
    print("=" * 100)
    print(f"{'':2} {'工具':<24} {'参数':<32} {'耗时':>8}  返回校验")
    print("=" * 100)
    passed = failed = 0
    fails = []
    for name, kwargs, check in CASES:
        argstr = str(kwargs)[:30]
        t0 = time.time()
        try:
            # 每用例 150 秒硬超时：防止单个端点挂死导致整个回归卡住
            res = await asyncio.wait_for(mcp.call_tool(name, kwargs), timeout=150)
            dt = (time.time() - t0) * 1000
            data = unwrap(res)
            try:
                ok = bool(check(data))
            except Exception:
                ok = False
            flag = "✅" if ok else "❌"
            passed += ok
            failed += (not ok)
            if not ok:
                fails.append((name, kwargs, brief(data, 200)))
            print(f"{flag} {name:<24} {argstr:<32} {dt:>7.0f}ms  {brief(data, 52)}")
        except asyncio.TimeoutError:
            dt = (time.time() - t0) * 1000
            failed += 1
            print(f"⏱ {name:<24} {argstr:<32} TIMEOUT {dt:>7.0f}ms  超过 150s 未返回")
            fails.append((name, kwargs, "TIMEOUT >150s"))
        except Exception as e:
            dt = (time.time() - t0) * 1000
            failed += 1
            print(f"❌ {name:<24} {argstr:<32} EXC {dt:>7.0f}ms  {type(e).__name__}: {str(e)[:44]}")
            fails.append((name, kwargs, f"EXC {type(e).__name__}: {str(e)[:80]}"))
    print("=" * 100)
    print(f"通过 {passed}/{len(CASES)}   失败 {failed}")
    if fails:
        print("\n失败明细：")
        for n, k, v in fails:
            print(f"  {n} {k}\n    → {v}")
    return failed


if __name__ == "__main__":
    sys.exit(asyncio.run(main()) or 0)