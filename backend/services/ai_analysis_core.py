"""
AI 综合分析核心
perform_comprehensive_analysis：基于历史 K 线与技术指标，调用 LLM 生成综合研报。
输出 Markdown 文本（前端 marked 渲染）。
"""
import logging
import time

log = logging.getLogger('stock-app')

from backend.utils.analysis_utils import (
    prepare_analysis_params, call_ai_api, simplify_prompt,
    calc_ma, calc_macd, calc_rsi, calc_cci, calc_adx, calc_support_resistance,
)


# T181：默认「综合全面分析」的逐节报告要求（**保持与改动前逐字一致** —— 默认档输出不变）。
_DEFAULT_REQUIREMENTS = """【报告要求】（借鉴成熟 AI 决策报告框架，逐节输出）
1. ## 核心结论：一句话定调（看多/看空/观望）+ 综合评分（0-100 分，说明评分依据）
2. ## 趋势研判：MA/MACD 判断当前趋势与阶段（上升/下降/震荡，初期/中期/末期）
3. ## 技术信号：RSI/CCI/ADX 的超买超卖与强度解读
4. ## 关键价位：支撑、阻力的有效性，给出明确的买入区间与止损位
5. ## 基本面：财务数据点评盈利质量、成长性、估值水平（数据不足则说明）
6. ## 催化因素：近期可能推动股价的催化剂（业绩/行业/政策/资金面）
7. ## 风险警报：列出主要风险（技术面+基本面+退市风险等）
8. ## 操作检查清单：买入/持有/卖出前逐项核对（价格、指标、仓位、纪律）
9. ## 操作建议：短线/中线明确倾向 + 仓位参考，说明理由
语气专业、直白、确定，不要模糊；但数据确实缺失的维度必须明确标注「本地数据源未提供」，绝不编造。"""

# T181：命中策略 preset 时，逐节结构由 preset 框架自身承载（不再叠加综合档的 9 节要求，
# 否则同一 prompt 内两套输出规范互相打架 —— 与 T88 在 /ai/stream 的处置同口径）。
_PRESET_REQUIREMENTS = """【报告要求】严格按上方【策略框架】的结构与「统一排版规范」输出；每个结论必须带具体数字支撑，
数据缺失的维度明确标注「本地数据源未提供」，绝不编造。"""


def _resolve_instruction(instruction, name, code):
    """T181：把 `/api/analysis/ai` 的 `instruction` 解析成 (preset_framework, free_text)。

    - 空 / `comprehensive` → `('', '')`（走默认综合档，**行为与改动前一致**）
    - 命中 `STRATEGY_PRESETS` 的 preset key（trend/swing/value/sentiment/risk/financial/bull_bear）
      → `(rendered_framework, '')`；与 /ai/stream、/ai/agent 的 `strategy` 语义同一真相源
      （同样 `.format(name=…, code=…)` 渲染；模板占位符异常时降级原样，不崩链路）
    - 其它非空自由文本 → `('', 原文)`（作为附加指令**置顶**注入 —— 尾部会被 simplify_prompt 截掉）
    """
    _instr = instruction.strip() if isinstance(instruction, str) else ''
    if not _instr or _instr == 'comprehensive':
        return '', ''
    try:
        from backend.services.ai_service import STRATEGY_PRESETS
        preset = STRATEGY_PRESETS.get(_instr)
    except Exception:
        preset = None
    if preset:
        try:
            return preset['prompt'].format(name=name, code=code), ''
        except Exception:
            return preset['prompt'], ''
    return '', _instr


def _build_analysis_prompt(params, name, code, frequency, df, instruction=None):
    """构建综合分析 prompt

    T181：`instruction` 透传 —— 此前 `/api/analysis/ai` 收下 `instruction` 却从未使用
    （`run_ai_analysis` 只在日志里打它）⇒ 调用方（MCP `ai_analyze`、外部 API）选了策略 preset
    也只会拿到「综合全面分析」。现在：preset key → 换用该策略框架；自由文本 → 作为附加指令置顶。
    """
    recent = df.tail(10)
    rows = []
    for _, r in recent.iterrows():
        d = str(r.get('date', ''))[:10]
        rows.append(f"{d} O:{r['open']:.2f} H:{r['high']:.2f} L:{r['low']:.2f} C:{r['close']:.2f} V:{r['volume']:.0f}")
    kline_snippet = "\n".join(rows)

    p = params

    # 基本面数据（尽力获取，失败降级为纯技术面）
    try:
        from backend.services.stock_service import get_fundamental_snapshot
        fund = get_fundamental_snapshot(code) or {}
    except Exception:
        fund = {}
    # T257：估值维度（PE/PB/总市值）—— get_fundamental_snapshot 只含财报每股指标，无估值字段；
    # 估值走 get_stock_info（腾讯动态 PE + push2/BPS 市净率 + 总市值）。value preset 要求
    # 「PE/PB 历史分位」、默认档第 5 节要求「估值水平」，此前无 PE/PB 数据 ⇒ AI 被迫编造。
    _val = {}
    try:
        from backend.services.stock_service import get_stock_info
        _info = get_stock_info(code) or {}
        _pe = _info.get('pe') or _info.get('市盈率-动态') or _info.get('市盈率')
        _pb = _info.get('市净率')
        _mc = _info.get('总市值')
        _val = {
            'pe': '--' if _pe in (None, '', '--', 0) else f'{float(_pe):.2f}',
            'pb': '--' if _pb in (None, '', '--', 0) else f'{float(_pb):.2f}',
            'market_cap': '--' if _mc in (None, '', '--', 0) else _mc,
        }
    except Exception:
        pass
    if fund or _val:
        fund_block = f"""
【基本面数据】（报告期 {fund.get('report_date', '--')}）
每股收益：{fund.get('eps', '--')}元  每股净资产：{fund.get('bvps', '--')}元
ROE：{fund.get('roe', '--')}%  毛利率：{fund.get('gross_margin', '--')}%  净利率：{fund.get('net_margin', '--')}%
资产负债率：{fund.get('debt_ratio', '--')}%  总市值：{_val.get('market_cap', '--')}
营收同比：{fund.get('rev_growth', '--')}%  净利润同比：{fund.get('profit_growth', '--')}%
市盈率：{_val.get('pe', '--')}  市净率：{_val.get('pb', '--')}
每股经营现金流：{fund.get('ocf_per_share', '--')}元  总资产周转率：{fund.get('asset_turnover', '--')}  流动比率：{fund.get('current_ratio', '--')}
"""
    else:
        fund_block = ''

    # T255：复用 _build_data_snapshot 的资金流/新闻/龙虎榜块，对齐默认档第 6 节「催化因素
    # （业绩/行业/政策/资金面）」—— 此前只喂 K线/技术指标/基本面，无资金面/新闻数据却要求
    # 分析，AI 被迫编造催化因素。失败模块自动降级（为空则不影响原 prompt 结构）。
    market_block = ''
    try:
        from backend.services.ai_service import _build_market_flow_blocks
        _mf = _build_market_flow_blocks(code)
        if _mf:
            market_block = '\n\n' + '\n\n'.join(_mf)
    except Exception:
        market_block = ''

    # T181：instruction 落点 —— preset key 换策略框架 / 自由文本置顶；默认档与改动前逐字一致。
    _preset_fw, _free_instr = _resolve_instruction(instruction, name, code)
    if _preset_fw:
        _head = (f"你是资深A股分析师，请对 {name}({code}) 严格按以下【策略框架】执行分析，"
                 f"输出结构化 Markdown 报告。\n\n【策略框架】\n{_preset_fw}")
        _req_tail = _PRESET_REQUIREMENTS
    elif _free_instr:
        _head = (f"你是资深A股分析师，请对 {name}({code}) 进行综合全面分析，输出结构化 Markdown 报告。\n\n"
                 f"【用户附加分析指令】{_free_instr}\n"
                 f"（在满足下方报告要求的前提下，优先满足该附加指令。）")
        _req_tail = _DEFAULT_REQUIREMENTS
    else:
        _head = f"你是资深A股分析师，请对 {name}({code}) 进行综合全面分析，输出结构化 Markdown 报告。"
        _req_tail = _DEFAULT_REQUIREMENTS

    prompt = f"""{_head}

【近期K线（最近10日）】
{kline_snippet}

【技术指标快照】
收盘价：{p['cur']:.2f}，成交量：{p['volume']:.0f}
MA5={p['ma5']:.2f} MA20={p['ma20']:.2f} MA60={p['ma60']:.2f}
MACD(DIF)={p['macd']:.3f} DEA={p['dea']:.3f} 柱={p['macd_hist']:.3f}
RSI(14)={p['rsi']:.1f} CCI(14)={p['cci']:.1f}
KDJ: K={p['kdj_k']:.1f} D={p['kdj_d']:.1f} J={p['kdj_j']:.1f} 量比={p['vol_ratio']:.2f}
ADX={p['adx']:.1f} +DI={p['plus_di']:.1f} -DI={p['minus_di']:.1f}
支撑={p['support']:.2f} 阻力={p['resistance']:.2f} 止损位={p['stop_loss']:.2f}
多空信号：看涨{p['bull_count']}项 看跌{p['bear_count']}项 净得分={p['net']}（阈值{p['threshold']}）
{fund_block}{market_block}
{_req_tail}"""
    return simplify_prompt(prompt, max_chars=4500)


def perform_comprehensive_analysis(df, name, pure_code, config, frequency='日线', rag_block=None,
                                   instruction=None):
    """综合分析入口，返回 Markdown 文本。

    Args:
        rag_block: 可选的 RAG 检索增强上下文块，将注入到分析 prompt 中。
        instruction: T181 —— 分析指令 / 策略 preset key（留空 / 'comprehensive' = 默认综合档）。
    """
    t0 = time.time()
    log.info(f"[AICore] 综合分析开始: {name}({pure_code}) 数据{len(df)}条 {frequency}"
             f" instruction={instruction or 'comprehensive'}")

    params = prepare_analysis_params(df, name, pure_code)
    prompt = _build_analysis_prompt(params, name, pure_code, frequency, df, instruction=instruction)

    # RAG 检索增强：将历史上下文注入到分析 prompt 末尾
    if rag_block:
        prompt = rag_block + '\n\n' + prompt
        log.info(f"[AICore] RAG 上下文已注入 ({len(rag_block)} 字符)")

    system_prompt = (
        "你是一位拥有15年经验的A股首席分析师，擅长技术分析与趋势研判。"
        "回答使用中文，输出规范的 Markdown 结构，结论明确不含糊；"
        "但数据确实缺失的维度必须明确标注'本地数据源未提供'，绝不编造数字。"
    )

    log.info(f"[AICore] 调用 LLM...")
    result = call_ai_api(prompt, config, system_prompt=system_prompt)
    elapsed = time.time() - t0
    log.info(f"[AICore] 综合分析完成，{len(result)} 字，耗时 {elapsed:.1f}s")

    header = f"> **{name}（{pure_code}）综合技术分析报告** · {frequency} · 由 AI 生成，仅供参考\n\n"
    return header + result
