"""
CPCV —— 组合清洗交叉验证（DM-154）
=====================================

学术出处：López de Prado (2018) *Advances in Financial Machine Learning* 第 12 章
    "Combinatorial Purged Cross-Validation"

────────────────────────────────────────────────────────────────
它比 walk-forward 强在哪

**walk-forward**：训练段 → 测试段，只有一条时间路径。
    3 折就只有 3 个观测，你无法知道"换一种切法会怎样"。

**CPCV**：把数据切 N 组，取 k 组做测试（其余做训练），
    枚举全部 C(N,k) 种分法。
    N=6, k=2 → C(6,2)=15 条路径 → **15 个观测，能给出分布**。

这直接回答一个 walk-forward 答不了的问题：
    **"这个策略的表现在不同时间切法下稳不稳？最差能差到什么程度？"**

⚠️ 与 walk-forward 的关系不是替代，是互补：
    · walk-forward  → "按时间顺序，它站得住吗"（贴近真实使用方式）
    · CPCV          → "换各种切法，它的表现分布是什么"（衡量稳健性）
    两个都看，才既知道"能不能用"，又知道"用的风险有多大"。

────────────────────────────────────────────────────────────────
实现要点

① **分段回测**：训练段由多个不连续的组构成，不能拼成一条序列
   （拼接处持仓会跨越边界 → 拿前段的尾和后段的头当连续，错误）。
   做法：每段独立回测，段间收益复合相乘。这样段末持仓被正确强制平仓。

② **清洗（Purge）+ 缓冲（Embargo）**：每个训练段的末尾回退 embargo 根，
   避开"训练段末尾强制平仓"抬分（DM-153 已验证的偏差）。

③ 搜索用**候选池随机采样**（不调 PerStockOptimizer.search）——
   因为 search 内部硬编码单区间 backtest，而 CPCV 需要分段评分。
   采样数由调用方控制，且**计入 n_trials**（多重比较记账）。
"""
from __future__ import annotations

from itertools import combinations
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from .metrics import TRADING_DAYS_PER_YEAR


# ══════════════════════════════════════════════════════════════════
#  一、切组与路径枚举
# ══════════════════════════════════════════════════════════════════

def make_groups(n: int, n_groups: int, start_idx: int = 120) -> List[Tuple[int, int]]:
    """把 [start_idx, n) 切成 n_groups 个连续组，返回 [(s, e), ...]。

    末组吸收余数，保证覆盖到 n。
    """
    span = n - start_idx
    if span < n_groups * 30:
        raise ValueError(f'样本太短：{span} 期分不了 {n_groups} 组')
    size = span // n_groups
    out = []
    for g in range(n_groups):
        s = start_idx + g * size
        e = start_idx + (g + 1) * size if g < n_groups - 1 else n
        out.append((int(s), int(e)))
    return out


def cpcv_paths(n_groups: int, n_test: int, max_paths: int = 200,
               seed: int = 42) -> List[Tuple[int, ...]]:
    """枚举所有「测试组」组合 C(n_groups, n_test)。

    超过 max_paths 时随机抽样（保可复现）。
    """
    from math import comb
    total = comb(n_groups, n_test)
    if total <= max_paths:
        return [tuple(c) for c in combinations(range(n_groups), n_test)]
    rng = np.random.default_rng(seed)
    out, seen = [], set()
    while len(out) < max_paths:
        pick = tuple(sorted(rng.choice(n_groups, n_test, replace=False).tolist()))
        if pick in seen:
            continue
        seen.add(pick)
        out.append(pick)
    return out


# ══════════════════════════════════════════════════════════════════
#  二、分段回测
# ══════════════════════════════════════════════════════════════════

def seg_backtest(kl: Sequence[dict], prep: Dict, combo, cost,
                 segments: Sequence[Tuple[int, int]],
                 embargo: int = 20,
                 limit_check: bool = True, code: str = '') -> Dict:
    """在一组**不连续**的段上回测同一组合，收益复合相乘。

    segments: [(s, e), ...] —— 每段独立回测（段内连续）。

    ⚠️ 语义提示（DM-154 实测踩过）：传入空的 `StrategyCombo()`
       得到的是**买入持有**，不是"不开仓"——
       项目里「空 buy_strategies = 满仓持有」（见 per_stock_optimizer 的修正注释）。
       本函数正是用它来构造 buy&hold 基准。

    embargo: **只作用于每段的末尾** —— 把评估终点回退 embargo 根，
        避开"段末强制平仓"把评分抬高（DM-153 在单区间上验证过这个偏差，
        分段场景同理：每段末尾都会有一个强制平仓点）。

    返回 {total_return, trades, per_seg:[...], dd}
    """
    from .per_stock_optimizer import backtest

    if not segments:
        return {'total_return': 0.0, 'trades': 0, 'per_seg': [], 'dd': 0.0}

    total = 1.0
    trades = 0
    per_seg = []
    worst_dd = 0.0
    for (s, e) in segments:
        e_use = max(s + 20, e - max(0, int(embargo)))
        if e_use - s < 20:
            continue
        bmap = {i: v for i, v in prep['buy'].items() if s <= i < e_use}
        smap = {i: v for i, v in prep['sell'].items() if s <= i < e_use}
        # ⚠️ 这里【不能】因为"该段无信号"就跳过回测（DM-154 踩过）：
        #    "买入持有"组合（空 buy_strategies）不依赖任何信号，它照样要建仓。
        #    第一版加了 `if not bmap and not smap: ret=0; continue`，
        #    结果市场跌 54% 的段被记成 0 收益，基准彻底失真。
        #    现在一律调 backtest —— 无信号时它自己会返回 trades=0/收益 0，
        #    既正确又不会算错（不交易的循环很快）。
        try:
            # ⚠️ 必须传 kl[:e_use] 而不是 kl —— backtest 的循环是
            # `for i in range(start_idx, len(kline))`，传完整 kl 会一路跑到
            # 序列末尾，段就没被限制住（实际会看到 e_use 之后的数据）。
            # DM-153 验证过：截断 kl 才能保证越界信号不被访问。
            r = backtest(kl[:e_use], combo, bmap, smap, prep.get('atr'), cost,
                         start_idx=s, code=code, limit_check=limit_check)
        except Exception as ex:
            per_seg.append({'s': s, 'e': e_use, 'ret': 0.0, 'trades': 0,
                            'error': f'{type(ex).__name__}'})
            continue
        # ⚠️⚠️ 关键陷阱（DM-154 实测踩到）：
        # backtest() 返回的 `total_return` 字段**实际存的是【年化收益】**，不是区间总收益！
        # 源码（per_stock_optimizer.py）：
        #     res.total_return = equity - 1.0
        #     yrs = bars / 244.0
        #     if yrs > 0.05:
        #         res.total_return = equity ** (1.0 / yrs) - 1.0   # ← 年化
        # 实测对照：100 根涨 167.8%（总）→ 字段返回 980%（年化 2.678^(244/100)-1）✓
        #
        # 后果：**年化收益不能跨段直接复合相乘**。必须先转回区间总收益。
        # 第一版直接 `total *= (1 + r.total_return)` → 各段年化被当成总收益复合，
        # 结果系统性偏大。这里显式转回再复合。
        bars_seg = max(1, e_use - s)
        yrs_seg = bars_seg / float(TRADING_DAYS_PER_YEAR)
        seg_total = ((1.0 + r.total_return) ** yrs_seg - 1.0) if yrs_seg > 0.05 \
            else r.total_return
        total *= (1.0 + seg_total)
        trades += r.trades
        worst_dd = min(worst_dd, r.max_drawdown)
        per_seg.append({'s': s, 'e': e_use, 'ret': seg_total,
                        'ret_annual': r.total_return, 'trades': r.trades})
    return {'total_return': total - 1.0, 'trades': trades,
            'per_seg': per_seg, 'dd': worst_dd}


# ══════════════════════════════════════════════════════════════════
#  三、主流程
# ══════════════════════════════════════════════════════════════════

def cpcv_validate(kl: Sequence[dict], prep: Dict, candidates: Sequence,
                  cost,
                  n_groups: int = 6, n_test: int = 2,
                  embargo: int = 20, start_idx: int = 120,
                  max_paths: int = 200, seed: int = 42,
                  limit_check: bool = True, code: str = '') -> Dict:
    """跑完整的 CPCV。

    参数
        candidates: 候选组合列表（StrategyCombo）。**含搜索预算语义** ——
            每个路径都会在训练段上评估全部候选，所以总评估次数
            = len(candidates) × n_paths，这个数要计入 n_trials。

    返回
        {
          'paths': [{test_groups, train_groups, combo, is_ret, oos_ret,
                     oos_excess, trades}, ...],
          'stats': {mean, median, std, min, max, beat_rate, ...},
          'n_paths', 'n_groups', 'n_test', 'n_candidates',
          'n_trials', 'verdict'
        }
    """
    n = len(kl)
    groups = make_groups(n, n_groups, start_idx=start_idx)
    paths = cpcv_paths(n_groups, n_test, max_paths=max_paths, seed=seed)
    from .per_stock_optimizer import StrategyCombo

    all_g = list(range(n_groups))
    results: List[Dict] = []
    n_eval = 0

    for pi, test_g in enumerate(paths):
        test_set = set(test_g)
        train_g = [g for g in all_g if g not in test_set]
        train_segs = [groups[g] for g in train_g]
        test_segs = [groups[g] for g in test_g]

        # ── 训练段：从候选里挑最好的 ──
        best = None
        best_score = -1e18
        for c in candidates:
            r = seg_backtest(kl, prep, c, cost, train_segs, embargo=embargo,
                             limit_check=limit_check, code=code)
            n_eval += 1
            score = r['total_return']
            if score > best_score:
                best_score = score
                best = c
        if best is None:
            continue

        # ── 测试段：评估冠军 + 基准 ──
        oos = seg_backtest(kl, prep, best, cost, test_segs, embargo=embargo,
                           limit_check=limit_check, code=code)
        bh = seg_backtest(kl, prep, StrategyCombo(), cost, test_segs,
                          embargo=embargo, limit_check=limit_check, code=code)
        results.append({
            'path': pi,
            'test_groups': list(test_g),
            'train_groups': train_g,
            'combo': best.describe(),
            'is_ret': best_score,
            'oos_ret': oos['total_return'],
            'oos_bh_ret': bh['total_return'],
            'oos_excess': oos['total_return'] - bh['total_return'],
            'trades': oos['trades'],
            'test_segs': [f'{s}-{e}' for s, e in test_segs],
        })

    if not results:
        return {'error': '没有生成任何路径'}

    oos = np.array([r['oos_ret'] for r in results])
    exc = np.array([r['oos_excess'] for r in results])
    isr = np.array([r['is_ret'] for r in results])

    # IS→OOS 秩相关（有没有预测力）
    rank_corr = _spearman(isr.tolist(), oos.tolist())

    stats = {
        'oos_mean': float(oos.mean()),
        'oos_median': float(np.median(oos)),
        'oos_std': float(oos.std()),
        'oos_min': float(oos.min()),
        'oos_max': float(oos.max()),
        'excess_mean': float(exc.mean()),
        'excess_median': float(np.median(exc)),
        'beat_rate': float((exc > 0).mean()),      # 跑赢买入持有的路径占比
        'positive_rate': float((oos > 0).mean()),  # 正收益路径占比
        'is_oos_rank_corr': rank_corr,
    }
    if stats['beat_rate'] >= 0.6 and stats['excess_mean'] > 0:
        verdict = '✅ 多数路径跑赢基准，表现稳健'
    elif stats['beat_rate'] >= 0.4:
        verdict = '△ 表现分化 —— 取决于时段，不是稳定优势'
    else:
        verdict = '✗ 多数路径跑输基准，无可信优势'

    return {
        'paths': results,
        'stats': stats,
        'n_paths': len(results),
        'n_groups': n_groups,
        'n_test': n_test,
        'n_candidates': len(candidates),
        'n_trials': n_eval,
        'embargo': embargo,
        'verdict': verdict,
    }


def _spearman(a: List[float], b: List[float]) -> float:
    """斯皮尔曼秩相关（无 scipy）。"""
    n = len(a)
    if n < 3:
        return float('nan')
    ra = np.argsort(np.argsort(np.asarray(a, dtype=float))).astype(float)
    rb = np.argsort(np.argsort(np.asarray(b, dtype=float))).astype(float)
    ra -= ra.mean()
    rb -= rb.mean()
    den = np.sqrt((ra ** 2).sum() * (rb ** 2).sum())
    return float((ra * rb).sum() / den) if den > 0 else float('nan')
