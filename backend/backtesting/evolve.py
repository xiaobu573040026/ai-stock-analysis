# -*- coding: utf-8 -*-
"""单股策略自进化系统 —— 一条命令产出完整报告。

2026-09-10 新建。把已有五层组件串成可直接使用的成品：

    python -m backend.backtesting.evolve 600036

系统分层：
    第1层 数据准备   ensure_symbol_data()   —— 检查数据够不够，不够自动去拉
    第2层 进化引擎   PerStockOptimizer      —— 遗传算法搜索策略配方
    第3层 压力回测   backtest()              —— 含真实费用，逐 bar 模拟
    第4层 诚实验证   walk_forward_validate() —— 训练段找配方，测试段考试
    第5层 输出报告   本模块                 —— 多基准对照 + 可读结论

设计要点（均由实测数据驱动，非拍脑袋）：
    · **买卖点解耦**：实测 SELL 后 T+1 平均仅 +0.02%（时机中性），
      43% 的最高点落在信号当天 → 卖出端应靠出场纪律而非更准的卖点，
      所以配方把 止盈/止损/ATR通道/持有天数 设为独立可搜参数。
    · **多基准对照**：实测发现「空仓不动」相对买入持有有 +3.60% 超额，
      与「只用止损10%」数值完全相同 → 部分「优化成果」其实是空仓避险的市场红利。
      报告必须同时对比多个基准，并做超额归因，否则会给出误导性结论。
    · **交易成本**：默认按 A股实际费率（佣金万2.5、印花税万5、滑点万1），
      可用 --slippage-mult 调高模拟散户实际成交的不利情形。
"""
from __future__ import annotations

import argparse
import glob
import os
import sys
import time
from typing import Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from backend.backtesting.per_stock_optimizer import (
    SEARCH_DEFAULT_ELITE,
    CostModel, SearchSpace, PerStockOptimizer, StrategyCombo, backtest,
    compare_benchmarks, default_benchmarks, prepare_symbol, walk_forward_validate,
)
from backend.strategies.registry import default_registry as REG

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CACHE_DIR = os.path.join(_PROJECT_ROOT, 'data', 'stock_cache')

# 训练/测试的最短要求。低于此数据量，任何寻优结果都不可信。
MIN_BARS_ABSOLUTE = 800      # 绝对下限
MIN_BARS_TRUSTWORTHY = 2500  # 达到此长度才敢给「可用」结论


# ══════════════════════════════════════════════════════════════════
#  第1层 数据准备
# ══════════════════════════════════════════════════════════════════

def ensure_symbol_data(code: str, auto_fetch: bool = True,
                      min_bars: int = MIN_BARS_TRUSTWORTHY) -> Dict:
    """检查并按需补齐该股的历史日K。

    返回 {ok, bars, need_fetch, message, data_quality}
    data_quality: full=达到可信长度 / thin=偏短 / insufficient=严重不足
    """
    fp = os.path.join(CACHE_DIR, f'{code}.csv')
    bars = 0
    if os.path.exists(fp):
        try:
            import pandas as pd
            bars = len(pd.read_csv(fp))
        except Exception:
            bars = 0
    if bars >= min_bars:
        return {'ok': True, 'bars': bars, 'need_fetch': False,
                'message': f'数据充足（{bars} 根）', 'data_quality': 'full'}
    if not auto_fetch:
        return {'ok': False, 'bars': bars, 'need_fetch': True,
                'message': f'数据不足（{bars} < {min_bars}），需要补齐',
                'data_quality': 'insufficient' if bars < MIN_BARS_ABSOLUTE else 'thin'}
    # 自动补齐（复用 backfill_kline 的核心逻辑，避免两处实现漂移）
    try:
        from backend.tools.backfill_kline import backfill_one
        c, old, new, err = backfill_one(code, min_gain=min(min_bars // 2, 500))
        if err:
            return {'ok': False, 'bars': old, 'need_fetch': True,
                    'message': f'补齐失败：{err}', 'data_quality': 'insufficient'}
        bars = new
    except Exception as e:
        return {'ok': False, 'bars': bars, 'need_fetch': True,
                'message': f'补齐异常：{type(e).__name__}', 'data_quality': 'insufficient'}
    q = 'full' if bars >= MIN_BARS_TRUSTWORTHY else ('thin' if bars >= MIN_BARS_ABSOLUTE else 'insufficient')
    return {'ok': bars >= MIN_BARS_ABSOLUTE, 'bars': bars, 'need_fetch': False,
            'message': f'补齐后 {bars} 根', 'data_quality': q}


# ══════════════════════════════════════════════════════════════════
#  第5层 报告
# ══════════════════════════════════════════════════════════════════

GRADE = {
    'strong':  ('值得使用', 'OOS 跑赢全部基准，且优势来自买点选择'),
    'weak':    ('勉强可用', 'OOS 跑赢部分基准，但优势主要来自少交易/降暴露'),
    'wash':    ('没有优势', 'OOS 未稳定跑赢买入持有'),
    'fail':    ('不要用', 'OOS 跑输买入持有，或数据不足以下结论'),
}


def build_report(code: str, wf: Dict, bench: Dict,
                 n_eval: int, elapsed: float, cost: CostModel) -> Dict:
    """把验证结果压成一句可执行结论 + 分级。"""
    folds = wf.get('folds') or []
    if not folds:
        return {'grade': 'fail', 'headline': '数据不足，无法给出结论',
                'reasons': [wf.get('note', '训练或测试段太短')], 'folds': []}

    beat_all = sum(1 for x in folds if x['excess'] > 0)
    oos = wf['oos_mean'] or 0.0
    bh = wf['bh_mean'] or 0.0
    signal_edge = bench['attribution']['signal_edge']
    passive = bench['attribution']['passive_avg_excess']

    if beat_all == len(folds) and signal_edge > 0 and oos > 0:
        grade = 'strong'
    elif beat_all >= len(folds) * 0.6 and oos > 0:
        grade = 'weak'
    elif oos > bh:
        grade = 'wash'
    else:
        grade = 'fail'

    headline, meaning = GRADE[grade]
    reasons = [
        f'{len(folds)} 折验证中 {beat_all}/{len(folds)} 折跑赢买入持有',
        f'OOS 平均年化 {oos:+.2%}，买入持有 {bh:+.2%}',
        f'买点选择的独立贡献 {signal_edge:+.2%}，被动风控贡献 {passive:+.2%}',
        f'评估组合数 {n_eval}，耗时 {elapsed:.1f}s',
    ]
    return {
        'code': code,
        'grade': grade,
        'headline': headline,
        'verdict': meaning,
        'reasons': reasons,
        'cost_assumption': {
            'commission': cost.commission, 'stamp_tax': cost.stamp_tax,
            'slippage': cost.slippage, 'min_commission': cost.min_commission,
        },
        'folds': folds,
        'benchmark': bench,
        # DM-153：把 embargo 传到最终报告，让人知道训练段末尾留了多少缓冲
        # （无缓冲时训练评分会被"边界强制平仓"抬高 —— 实测 002583 fold0 虚高 17pp）
        'embargo': wf.get('embargo'),
    }


def format_text_report(rep: Dict) -> str:
    """给人看的报告（不是给机器的）。"""
    L = []
    A = L.append
    A('=' * 74)
    A(f'  {rep["code"]}  策略自进化报告')
    A('=' * 74)
    A('')
    A(f'  结论：{rep["headline"]}  ——  {rep["verdict"]}')
    A('')
    A('  依据')
    for r in rep['reasons']:
        A(f'    · {r}')
    A('')
    A('  逐折明细（训练段找配方 → 测试段考试）')
    A(f'    {"fold":<6}{"测试区间":<26}{"训练表现":>10}{"考试表现":>10}{"买入持有":>10}{"超额":>9}')
    for f in rep['folds']:
        te = f'{f["test_range"][0]}~{f["test_range"][1]}'
        A(f'    {f["fold"]:<6}{te:<26}{f["is_train_return"]:>+10.2%}{f["oos_return"]:>+10.2%}'
          f'{f["oos_bh_return"]:>+10.2%}{f["excess"]:>+9.2%}')
    A('')
    A('  选中的策略配方')
    for f in rep['folds'][:1]:
        A(f'    {f["combo"]}')
    A('')
    b = rep['benchmark']
    A('  多基准对照（同一区间）')
    A(f'    {"方案":<16}{"年化":>10}{"最大回撤":>11}{"夏普":>8}{"交易次数":>10}')
    A(f'    {"【寻优结果】":<14}{b["combo_result"]["return"]:>+10.2%}'
      f'{b["combo_result"]["drawdown"]:>11.1%}{b["combo_result"]["sharpe"]:>8.2f}'
      f'{b["combo_result"]["trades"]:>10}')
    for x in b['benchmarks']:
        A(f'    {x["name"]:<16}{x["return"]:>+10.2%}{x["drawdown"]:>11.1%}'
          f'{x["sharpe"]:>8.2f}{x["trades"]:>10}')
    A('')
    A('  超额归因')
    A(f'    买点选择的独立贡献 : {b["attribution"]["signal_edge"]:+.2%}')
    A(f'    被动风控的贡献     : {b["attribution"]["passive_avg_excess"]:+.2%}')
    A(f'    → {b["attribution"]["verdict"]}')
    A('')
    c = rep['cost_assumption']
    A('  成本假设（可调整）')
    A(f'    佣金 {c["commission"]*1e4:.1f}‱  印花税 {c["stamp_tax"]*1e4:.1f}‱（卖出）'
      f'  滑点 {c["slippage"]*1e4:.1f}‱  最低佣金 {c["min_commission"]:.0f} 元')
    A('')

    # ── 严谨性审计（DM-133）──
    ra = rep.get('rigor')
    if ra and not ra.get('error'):
        A('  严谨性审计')
        lag = ra.get('lag')
        if isinstance(lag, list) and lag:
            A('    执行时点（信号后延迟 N 根成交，逼近实盘）')
            A(f'      {"延迟":<6}{"收益":>10}{"回撤":>11}{"夏普":>8}{"较lag0":>10}')
            for x in lag:
                d = x.get('delta_vs_lag0')
                ds = f'{d:+.2%}' if d is not None else '—'
                A(f'      {x["lag"]:<6}{x["return"]:>+10.2%}{x["drawdown"]:>11.1%}'
                  f'{x["sharpe"]:>8.2f}{ds:>10}')
        dsr = ra.get('dsr')
        if isinstance(dsr, dict) and 'dsr' in dsr:
            A(f'    多重比较（搜索 {dsr["n_trials"]} 个组合）')
            A(f'      样本年化夏普 {dsr["sr_annual"]:+.2f}  vs  纯运气期望上限 {dsr["sr0_annual"]:+.2f}')
            A(f'      Deflated Sharpe = {dsr["dsr"]:.3f}  '
              f'({"通过" if dsr["passes"] else "不通过"}，阈值 0.95)')
        ci = ra.get('excess_ci')
        if isinstance(ci, dict) and 'lo' in ci:
            A(f'    OOS 超额 95% 置信区间 [{ci["lo"]:+.2%}, {ci["hi"]:+.2%}]'
              f'（n={ci["n"]} 折{"，跨 0" if ci["crosses_zero"] else ""}）')
        ex = ra.get('exec')
        if isinstance(ex, dict) and 'delta_return' in ex:
            w = ex['with_limit']
            A(f'    可执行性（一字板不可成交）')
            A(f'      无限流动性假设 收益 {ex["no_limit"]["return"]:+.2%} / '
              f'交易 {ex["no_limit"]["trades"]} 次')
            A(f'      计入涨跌停     收益 {w["return"]:+.2%} / 交易 {w["trades"]} 次'
              f'  （阻断 入{w["blocked_entry"]}/出{w["blocked_exit"]}）')
            A(f'      差额 {ex["delta_return"]:+.2%}')
        pb = ra.get('placebo')
        if isinstance(pb, dict) and 'z' in pb:
            A(f'    安慰剂检验（{pb["n_perm"]} 个随机组合对照，测试段 {pb["test_range"][0]}~{pb["test_range"][1]}）')
            A(f'      选中组合超额 {pb["best_excess"]:+.2%}  vs  '
              f'随机组合均值 {pb["placebo_mean"]:+.2%}（σ={pb["placebo_std"]:.2%}）')
            A(f'      z = {pb["z"]:.2f}  分位 {pb["percentile"]:.0%}  '
              f'({"显著优于随机" if pb["significant"] else "与随机无法区分"}）')
        nb = ra.get('neighborhood')
        if isinstance(nb, dict) and 'grade' in nb:
            cn = {'robust': '平台（参数稳健）', 'moderate': '一般（有敏感维度）',
                  'fragile': '孤峰（过拟合到特定参数）'}.get(nb['grade'], nb['grade'])
            A(f'    参数稳定性（{nb["n_variants"]} 个单参数邻域变体）')
            # DM-147：base 实测是 dict{return,sharpe,trades}，兼容裸数字形态。
            _bs = nb.get('base')
            _bsr = (_bs.get('return') if isinstance(_bs, dict) else _bs)
            A(f'      基准 {(_bsr or 0.0):+.2%}  邻域中位 {nb["return_median"]:+.2%}')
            A(f'      扰动 Δ（变体−基准）：最好 {nb["delta_max"]:+.2%}  最差 {nb["delta_min"]:+.2%}')
            # DM-147：worst_variant 实测是 dict，但旧数据/降级路径可能是字符串，
            # 硬取 ["desc"] 会 KeyError/TypeError 把整份报告打挂。
            _wv = nb.get('worst_variant')
            _wvd = (_wv.get('desc') if isinstance(_wv, dict) else _wv) or '—'
            A(f'      最差变体：{_wvd}')
            A(f'      判定：{cn}' + (f'  脆弱维度：{"、".join(nb["fragile_dims"])}'
                                    if nb.get('fragile_dims') else ''))
        ind = ra.get('independence')
        if isinstance(ind, dict) and 'rho1' in ind:
            A(f'    样本独立性（日收益自相关 → 常规检验是否失真）')
            A(f'      一阶自相关 ρ₁ = {ind["rho1"]:+.3f}')
            A(f'      普通自助区间宽 {ind["naive_width"]:.2%}  vs  '
              f'块自助 {ind["block_width"]:.2%}（块长 {ind["block_size"]}）'
              f'  → 宽 {ind["width_ratio"]:.2f} 倍')
            A(f'      有效样本量 {ind["n_eff"]:.0f}/{ind["n"]}'
              f'  → {"独立性成立" if ind["independent"] else "独立性不成立，常规检验高估显著性"}')
        bd = ra.get('boundary')
        if isinstance(bd, dict) and bd.get('pool', {}).get('available'):
            p = bd['pool']
            A(f'    数据边界')
            A(f'      复权口径 {bd["adjust"]}；{bd["suspension"]}')
            A(f'      {bd["price_limit"]}')
            A(f'      股票池覆盖 {p["pool_with_data"]}/{p["pool_total"]}'
              f'，其中退市股 {p["delisted_with_data"]}/{p["delisted_total"]}')
            A(f'      → {bd["bias_scope"]}')
        for line in (ra.get('verdict') or []):
            A(f'    · {line}')
        A('')
    elif ra and ra.get('error'):
        A(f'  严谨性审计：失败（{ra["error"]}）')
        A('')

    A('=' * 74)
    return '\n'.join(L)


# ══════════════════════════════════════════════════════════════════
#  主流程：串起五层
# ══════════════════════════════════════════════════════════════════

def evolve_symbol(code: str, n_folds: int = 3, train_min: int = 1500,
                  n_random: int = 60, n_hill: int = 40, n_evol: int = 30,
                  slippage_mult: float = 1.0,
                  auto_fetch: bool = True, verbose: bool = True,
                  progress=None) -> Dict:
    """对单只股票跑完整流程，返回报告 dict。

    progress: 可选回调 fn(str)，用于网页端展示阶段进度。
    """
    t0 = time.time()
    def say(msg):
        if verbose:
            print(msg)
        if progress:
            try:
                progress(msg)
            except Exception:
                pass

    say(f'[{code}] 第1层 数据准备 …')
    info = ensure_symbol_data(code, auto_fetch=auto_fetch)
    say(f'  {info["message"]}  质量={info["data_quality"]}')
    if not info['ok']:
        return {'error': info['message'], 'quality': info['data_quality'], 'bars': info['bars']}

    import pandas as pd
    kl = pd.read_csv(os.path.join(CACHE_DIR, f'{code}.csv')).to_dict('records')
    for k in kl:
        k['is_realtime'] = False
    say(f'  区间 {kl[120]["time"][:10]} ~ {kl[-1]["time"][:10]}  共 {len(kl)} 根')

    # DM-148：原来硬编码"15 个策略"，扩展策略池后变成 27，文案会说错。
    # 改成从注册中心动态取长度。
    say(f'[{code}] 预计算 {len(REG.names())} 个策略的每日信号 …')
    tp = time.time()
    # DM-150：显式传 code —— 缓存 CSV 有两套格式（一套无 code 字段），
    # 只靠字段推断会让缠论静默不接入（曾经就是这么坏的）。
    prep = prepare_symbol(kl, code=code)
    say(f'  完成  buy点 {len(prep["buy"])}  sell点 {len(prep["sell"])}'
        f'  耗时 {time.time()-tp:.1f}s')

    cost = CostModel(slippage=CostModel().slippage * slippage_mult)
    # 缠论买卖点与 15 个技术策略并列，让进化引擎能自己决定这只股票适不适合用缠论。
    # 不做「缠论优先」的特殊处理 —— 那等于替用户预设了答案。
    # DM-867：笔级别 + 线段级别两级都进池（analyze_chan 一次计算同时产出，零额外成本）
    # DM-869：去掉冗余族成员（macd_bottom_reversal / atr_breakout），它们与代表策略
    #   信号重叠 0.84 / 0.70，同池等于同一零件算两票
    from backend.strategies.chan_bsp import CHAN_STRATEGY_NAMES
    from backend.strategies.registry import independent_names as _independent_names
    strategies = sorted(set(_independent_names()) | set(CHAN_STRATEGY_NAMES))
    sp = SearchSpace(strategies=strategies, max_buy=3, max_sell=2)
    # DM-134：开启一字板不可成交约束（A股硬约束）。
    # 不开启 = 假设任何价格都能成交（无限流动性），回测会系统性偏乐观。
    opt = PerStockOptimizer(sp, cost, limit_check=True, code=code)

    say(f'[{code}] 第2~4层 进化寻优 + 诚实验证 …')
    wf = walk_forward_validate(opt, prep, n_folds=n_folds, train_min=train_min,
                              start_idx=120, n_random=n_random,
                              n_hill=n_hill, n_evol=n_evol)
    if not wf.get('folds'):
        return {'error': wf.get('note', '无法验证'), 'quality': info['data_quality'],
                'bars': info['bars']}
    for f in wf['folds']:
        say(f'  fold{f["fold"]}: 训练{f["is_train_return"]:+.2%}'
            f' → 考试{f["oos_return"]:+.2%}  基准{f["oos_bh_return"]:+.2%}'
            f'  超额{f["excess"]:+.2%}')

    # 用最后一折选中的配方，在最后一段做多基准归因
    last = wf['folds'][-1]
    te_end = len(kl)
    tr_end = len(kl) - max(200, (len(kl) - 120 - train_min) // n_folds)
    sub = dict(prep)
    sub['kline'] = kl[:tr_end]
    best_c, _, _ = opt.search(sub, start_idx=120, end_idx=tr_end,
                              n_random=n_random, n_hill=n_hill, n_evol=n_evol)
    say(f'[{code}] 第5层 多基准归因 …')
    bench = compare_benchmarks(best_c, prep, start_idx=120, cost=cost,
                               code=code, limit_check=True)
    say(f'  寻优 {bench["combo_result"]["return"]:+.2%}  vs 买入持有 '
        f'{bench["excess_vs"].get("买入持有", 0):+.2%}')
    say(f'  {bench["attribution"]["verdict"]}')

    # ── T141：DSR 多重比较的 n_trials 声明值 = 搜索候选数的**确定性上界** ──
    # 旧值写 `n_random + n_hill + n_evol`(=130)，漏算爬山：search 对 TOP `elite`(=6)
    # 个创始各做 `n_hill` 步局部变异（per_stock_optimizer.search 的 `pool[:max(3,elite)]`
    # 循环）→ 真实候选上界 = n_random + elite×n_hill + n_evol(=330)，去重后实测 ≈241~263
    # （T140）。声明值偏低会使 DSR 偏乐观（门槛 0.95 邻域可翻转 passes）→ 取确定性上界。
    n_trials_declared = n_random + SEARCH_DEFAULT_ELITE * n_hill + n_evol
    rep = build_report(code, wf, bench, n_trials_declared,
                       time.time() - t0, cost)
    rep['bars'] = len(kl)
    rep['quality'] = info['data_quality']

    # ── 可复现性记录（DM-133）──
    # 报告必须能被人拿同样的输入重跑出同样的数字。缺了 seed/区间/参数，
    # "可复现"就只是一句口号。git 版本可能取不到（非仓库/无 git），失败不阻断。
    try:
        import subprocess
        git_rev = subprocess.run(['git', 'rev-parse', '--short', 'HEAD'],
                                 capture_output=True, text=True, timeout=5,
                                 cwd=os.path.dirname(os.path.dirname(os.path.dirname(
                                     os.path.abspath(__file__))))).stdout.strip() or None
    except Exception:
        git_rev = None
    rep['reproducibility'] = {
        'seed': 42,                       # SearchSpace.search 默认 seed
        'bars': len(kl),
        'data_range': [str(kl[120]['time'])[:10], str(kl[-1]['time'])[:10]],
        'n_folds': n_folds,
        'train_min': train_min,
        'search': {'n_random': n_random, 'n_hill': n_hill, 'n_evol': n_evol,
                   'elite': SEARCH_DEFAULT_ELITE,
                   'n_trials_basis': 'declared(n_random + elite*n_hill + n_evol)'},
        'slippage_mult': slippage_mult,
        'signal_lag': 0,                  # 主结论口径；审计里另给 lag≥1 对照
        'git': git_rev,
    }

    # ── 第6层：严谨性审计（DM-133）──
    # 回答三个"报告看起来对、统计上未必站得住"的问题：
    #   ① 执行时点前视（信号日成交 vs 实盘延迟成交）
    #   ② 多重比较（从 N 个组合挑最优，有多少是搜索运气）—— Deflated Sharpe
    #   ③ 不确定性（OOS 超额置信区间，3 折点估计不可信）
    # 旁路审计，失败不影响主报告（用 try 兜住，不让审计拖垮结论）。
    say(f'[{code}] 第6层 严谨性审计（前视 / 多重比较 / 置信区间）…')
    try:
        from backend.backtesting.rigor_audit import rigor_audit, verdict_lines
        ra = rigor_audit(kl, prep, best_c, cost,
                         n_trials=n_trials_declared,
                         folds=wf['folds'], start_idx=120, code=code, opt=opt)
        ra['verdict'] = verdict_lines(ra)
        rep['rigor'] = ra
        for line in ra['verdict']:
            say(f'  {line}')
    except Exception as e:
        rep['rigor'] = {'error': f'{type(e).__name__}: {e}'}
        say(f'  ⚠ 严谨性审计失败（不影响主结论）: {e}')

    # ── DM-147：挂上人话版报告（V2）────────────────────────────────
    # 原 format_text_report 是给机器/终端看的：术语无解释、审计平铺、
    # 结论被埋在第 5 行。V2 给「30 秒结论 → 分级证据 → 术语对照」三层结构，
    # 挂成独立字段而非替换 text_report —— 老逻辑保留，向后兼容。
    # ── DM-157：零件诊断（回答"到底哪个零件不能用、换成什么"）──
    # 用户反馈："只做检验然后告诉我不能用 哪个不能用？不能用你要解决问题呀"
    # 所以除了"能不能用"，还要给出"动哪个零件、换成什么"。
    try:
        from backend.backtesting.component_audit import (
            audit_components, format_component_audit,
        )
        # DM-157 修复：之前漏了这个导入 → 零件诊断整体抛 NameError
        # （被下面的 except 兜住，表现为"零件诊断失败"，但功能实际没生效）。
        from backend.strategies.chan_bsp import (
            CHAN_DISPLAY_NAME, CHAN_SEG_DISPLAY_NAME, CHAN_STRATEGY_NAMES)
        from backend.strategies.registry import independent_names as _independent_names
        _CHAN_LABELS = {'chan_bsp': CHAN_DISPLAY_NAME,
                        'chan_seg_bsp': CHAN_SEG_DISPLAY_NAME}
        # DM-869：组合搜索用去重池（同族只留代表）
        _pool = sorted(set(_independent_names()) | set(CHAN_STRATEGY_NAMES))
        _best_combo = wf.get('last_combo')      # DM-157：walk-forward 已选出，直接复用
        if _best_combo is not None:
            _ca = audit_components(
                kl, prep, _best_combo, _pool, cost,
                start_idx=120, code=code,
                label_fn=lambda s: (_CHAN_LABELS.get(s)
                                    or StrategyCombo.label_of(s)),
                limit_check=True)
            rep['component_audit'] = _ca
            rep['component_audit_text'] = format_component_audit(_ca)
            for _line in (_ca.get('suggestions') or []):
                say(f'  {_line}')

            # ── DM-158：把诊断建议拿去跑样本外验证 ──
            # 诊断只说"换成 X 可能 +5%"，那是同区间结果；这里补上"样本外到底成不成立"。
            # 用 top_n=2 控制成本（每次候选 × 3 折回测）。
            try:
                from backend.backtesting.component_audit import (
                    validate_improvements, format_improve_validation,
                )
                _iv = validate_improvements(
                    kl, prep, _best_combo, _ca, cost,
                    top_n=2, n_folds=3, start_idx=120,
                    limit_check=True, code=code)
                if 'error' not in _iv:
                    rep['improve_validation'] = _iv
                    rep['improve_validation_text'] = format_improve_validation(_iv)
                    _nv = len(_iv.get('verified') or [])
                    say(f'  改善验证：样本外成立 {_nv} 个 / '
                        f'不成立 {len(_iv.get("rejected") or [])} 个')
            except Exception as e2:
                rep['improve_validation'] = {'error': f'{type(e2).__name__}: {e2}'}
                say(f'  ⚠ 改善验证失败: {e2}')
    except Exception as e:
        rep['component_audit'] = {'error': f'{type(e).__name__}: {e}'}
        say(f'  ⚠ 零件诊断失败（不影响主结论）: {e}')

    # ── DM-155：结论可信度合成（放在 V2 报告之前，报告才能渲染它）──
    try:
        from backend.backtesting.confidence import assess_confidence
        rep['confidence'] = assess_confidence(
            rep.get('rigor'), walk_forward=rep)
        say(f'  结论可信度：{rep["confidence"]["level"]} '
            f'（评分 {rep["confidence"]["score"]}/100）'
            f' —— {rep["confidence"]["summary"]}')
    except Exception as e:
        rep['confidence'] = {'level': 'unreliable',
                             'summary': f'可信度评估失败：{e}'}
        say(f'  ⚠ 可信度评估失败: {e}')

    # ── DM-160：配方生命周期状态（把五段结论收成一个词）──
    try:
        from backend.backtesting.lifecycle import assess_lifecycle
        rep['lifecycle'] = assess_lifecycle(rep)
        say(f'  配方状态：{rep["lifecycle"]["label"]}'
            f'（{rep["lifecycle"].get("trend", {}).get("direction", "")}）')
    except Exception as e:
        rep['lifecycle'] = {'state': 'failed', 'label': '🔴 失效',
                            'reasons': [f'状态判定失败：{e}'], 'actions': []}
        say(f'  ⚠ 生命周期判定失败: {e}')

    try:
        from backend.backtesting.report_v2 import (
            format_report_v2, build_verdict, cards_for_api, build_plain_summary,
        )
        rep['verdict_v2'] = build_verdict(rep)
        rep['plain_summary'] = build_plain_summary(rep)   # T60 人话版摘要
        rep['report_v2'] = format_report_v2(rep)
        # cards_for_api 而非 classify_rigor：后者带 lambda，json.dump 会炸 —— DM-147
        rep['rigor_cards'] = cards_for_api(rep.get('rigor'))
    except Exception as e:
        rep['report_v2'] = f'(V2 报告生成失败：{type(e).__name__}: {e})'
        say(f'  ⚠ V2 报告生成失败（不影响主结论）: {e}')
    return rep


def main():
    ap = argparse.ArgumentParser(
        description='单股策略自进化系统：输入股票代码，输出该股的策略配方与诚实验证结论')
    ap.add_argument('code', help='股票代码，如 600036')
    ap.add_argument('--folds', type=int, default=3, help='验证折数（默认3）')
    ap.add_argument('--train-min', type=int, default=1500, help='每折训练段最少K线根数')
    ap.add_argument('--search', type=float, default=1.0,
                    help='搜索强度倍率（0.5=快/粗，2=慢/细）')
    ap.add_argument('--slippage-mult', type=float, default=1.0,
                    help='滑点倍数（>1 模拟更差的实际成交）')
    ap.add_argument('--no-fetch', action='store_true', help='不自动补数据')
    ap.add_argument('--json', action='store_true', help='以 JSON 输出（供程序调用）')
    args = ap.parse_args()

    k = max(0.2, args.search)
    rep = evolve_symbol(
        args.code, n_folds=args.folds, train_min=args.train_min,
        n_random=int(60 * k), n_hill=int(40 * k), n_evol=int(30 * k),
        slippage_mult=args.slippage_mult, auto_fetch=not args.no_fetch,
        verbose=not args.json)
    if args.json:
        import json
        print(json.dumps(rep, ensure_ascii=False, indent=2, default=str))
        return
    if rep.get('error'):
        print(f'\n无法完成：{rep["error"]}（数据 {rep.get("bars")} 根，质量 {rep.get("quality")}）')
        return
    print()
    print(format_text_report(rep))


if __name__ == '__main__':
    main()
