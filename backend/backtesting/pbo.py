"""
PBO —— 回测过拟合概率（DM-152）
==================================

回答的问题：**「从 N 个策略里挑最好的那个」这个动作本身，有多大过拟合风险？**

学术出处：Bailey, Borwein, López de Prado & Zhu (2014, 2017)
    "The Probability of Backtest Overfitting"
    Journal of Computational Finance

────────────────────────────────────────────────────────────────
核心思想（用一句话说清）

把时间切成 S 块。取一半块当"训练"、另一半当"考试"。
在训练上挑出表现最好的策略，看它在考试上排第几。
换遍所有"一半一半"的分法，统计"训练冠军在考试中落到后半段"的频率。
这个频率就是 PBO。

    PBO ≈ 0.5  →  挑出来的"冠军"跟抛硬币没区别（流程完全无效）
    PBO < 0.2  →  流程基本可信（训练上的优势能延续到考试）
    PBO > 0.5  →  比随机还糟（训练越好的，考试越差）

⚠️ 关键认知：PBO 衡量的**不是某个策略好不好，而是"选择流程"本身可不可信**。
   这跟 DSR 是两件事：
     DSR  —— 惩罚多重比较带来的夏普高估（针对"这一个结果"）
     PBO  —— 衡量选择流程的稳定性（针对"选择这个动作"）
   两个都要看，缺一不可。

────────────────────────────────────────────────────────────────
实现要点

① **预先算好"策略 × 块"业绩矩阵**，然后组合枚举只是矩阵求和 —— O(1) 量级。
   不要在每个组合里重新回测（那是 C(16,8)=12870 次回测，慢且无必要）。
② 组合枚举用 C(S, S/2)。S=16 → 12870 种，秒级完成。
   S 越大结论越稳但组合数爆炸，16 是学界常用折中。
③ 每个块的业绩默认用**块内累计收益**（比 Sharpe 在短块上更稳）。
"""
from __future__ import annotations

from itertools import combinations
from typing import Dict, List, Optional, Sequence

import numpy as np


# ══════════════════════════════════════════════════════════════════
#  一、核心实现
# ══════════════════════════════════════════════════════════════════

def _perf_of_block(block: np.ndarray) -> np.ndarray:
    """一个块内各策略的业绩。

    block 形状 (T_block, N)。默认用【累计收益】（等权复利近似）：
    比 Sharpe 在短块上更稳 —— 短块算出的 Sharpe 方差极大，
    会让 PBO 的估计噪声压倒信号。
    """
    # 用简单累加（几何平均近似）足够做排名用途
    return block.sum(axis=0)


def pbo_from_perf(perf: np.ndarray,
                  max_combos: int = 20000,
                  seed: int = 42) -> Dict:
    """从「每块每策略业绩」矩阵直接算 PBO。

    perf 形状 (S, N)：S 个时间块 × N 个策略，每个元素是该策略在该块的业绩。

    ⚠️ 这个函数单独暴露出来是有原因的（DM-152）：
       实测发现 PBO 对【任何时间维度的打乱都免疫】——
       因为 (a) 块内业绩用 sum，与顺序无关；
           (b) 组合枚举穷举了所有"一半一半"分法，与块的顺序无关。
       所以想做 placebo 检验（验证"低 PBO 是否来自真实的强弱分层"），
       必须**直接打乱 perf 矩阵本身**（比如把每个策略的 16 个块值随机重排，
       破坏"某策略在所有块都强"的结构），而不是打乱原始收益序列。
    """
    p = np.asarray(perf, dtype=np.float64)
    if p.ndim != 2:
        raise ValueError('perf 必须是 (S, N) 二维矩阵')
    S, N = p.shape
    if N < 3:
        return {'error': f'策略数 {N} 太少（<3），PBO 无意义'}
    if S % 2 != 0:
        p = p[:-1]
        S -= 1
    if S < 4:
        return {'error': f'块数 {S} 太少（<4）'}

    half = S // 2
    from math import comb as _comb
    n_total = _comb(S, half)
    if n_total <= max_combos:
        combos = list(combinations(range(S), half))
    else:
        rng = np.random.default_rng(seed)
        combos = []
        seen = set()
        while len(combos) < max_combos:
            pick = tuple(sorted(rng.choice(S, half, replace=False).tolist()))
            if pick in seen:
                continue
            seen.add(pick)
            combos.append(pick)

    logits: List[float] = []
    oos_ranks: List[float] = []
    is_best_counter: Dict[int, int] = {}
    for is_idx in combos:
        is_set = set(is_idx)
        oos_idx = [i for i in range(S) if i not in is_set]
        is_perf = p[list(is_idx)].mean(axis=0)
        oos_perf = p[oos_idx].mean(axis=0)
        best = int(np.argmax(is_perf))
        is_best_counter[best] = is_best_counter.get(best, 0) + 1
        rank = float(np.sum(oos_perf <= oos_perf[best]))
        omega = rank / (N + 1.0)
        omega = min(max(omega, 1e-9), 1.0 - 1e-9)
        logits.append(float(np.log(omega / (1.0 - omega))))
        oos_ranks.append(omega)

    la = np.array(logits)
    pbo = float(np.mean(la <= 0.0))
    if pbo < 0.20:
        verdict = '✅ 选择流程可信（训练优势能延续到考试）'
    elif pbo < 0.50:
        verdict = '△ 选择流程偏弱（冠军的中位表现仍在后半段附近）'
    else:
        verdict = '✗ 选择流程无效（训练冠军在考试中落到后半段）'
    return {
        'pbo': pbo,
        'n_combos': len(combos),
        'n_total_combos': int(n_total),
        'n_splits': S,
        'n_strategies': N,
        'median_omega': float(np.median(oos_ranks)),
        'mean_logit': float(la.mean()),
        'logits': [round(x, 4) for x in logits[:200]],
        'oos_ranks': [round(x, 4) for x in oos_ranks[:200]],
        'is_best_counter': {int(k): int(v) for k, v in
                            sorted(is_best_counter.items(), key=lambda kv: -kv[1])[:10]},
        'verdict': verdict,
    }


def compute_pbo(returns: np.ndarray,
                n_splits: int = 16,
                max_combos: int = 20000,
                seed: int = 42) -> Dict:
    """计算回测过拟合概率。

    参数
        returns : (T, N) 矩阵 —— T 个时间点、N 个策略的逐期收益
        n_splits: 切块数（必须为偶数，默认 16 → C(16,8)=12870 种分割）
        max_combos: 组合数上限。C(S,S/2) 超过它时随机抽样（保可复现）

    返回见 pbo_from_perf（两者结构一致，本函数额外带 n_periods）。
    """
    r = np.asarray(returns, dtype=np.float64)
    if r.ndim != 2:
        raise ValueError('returns 必须是 (T, N) 二维矩阵')
    T, N = r.shape
    if N < 3:
        return {'error': f'策略数 {N} 太少（<3），PBO 无意义'}
    if n_splits % 2 != 0:
        n_splits -= 1
    if n_splits < 4 or T < n_splits * 4:
        n_splits = max(4, min(16, T // 4) // 2 * 2)
    if n_splits < 4:
        return {'error': f'样本太短（{T} 期），无法切 {n_splits} 块'}
    # ⚠️ 守卫（DM-152）：块内期数太少时 PBO 无统计意义。
    # 实测 T=10、n_splits=4 时块内只有 2 期，算出来的"业绩"全是噪声。
    # 判据：块内至少 5 期，且总期数至少 100（PBO 需要足够的时间分辨率）。
    if T < 100 or T // n_splits < 5:
        return {'error': f'样本太短（{T} 期 / {n_splits} 块 = 块内 {T // n_splits} 期，'
                         f'需 ≥100 期且块内 ≥5 期）'}

    # 切块 → 每块每策略业绩（只算一次，组合枚举只是矩阵求和）
    bs = T // n_splits
    perf = np.zeros((n_splits, N), dtype=np.float64)
    for s in range(n_splits):
        seg = r[s * bs:(s + 1) * bs]
        if seg.shape[0] == 0:
            return {'error': '块为空'}
        perf[s] = _perf_of_block(seg)

    out = pbo_from_perf(perf, max_combos=max_combos, seed=seed)
    out['n_periods'] = T
    return out


def compute_pbo_stable(returns: np.ndarray,
                       n_splits_list: Sequence[int] = (8, 10, 12, 14, 16),
                       max_combos: int = 20000,
                       seed: int = 42) -> Dict:
    """多分辨率 PBO —— 解决"单次估计噪声大"的问题。

    ⚠️ 为什么需要这个（实测依据，DM-152）：
       20 组独立纯噪声实验下，单次 PBO 的均值 0.527（理论 0.5，正确），
       但 **标准差高达 0.174、范围 [0.20, 0.88]**。
       原因是 C(16,8)=12870 个组合**高度相关**（任意两个组合平均共享 4 块），
       有效样本量远小于组合数 → 单次估计的噪声很大。

       **只报一个 PBO 数字是会误导人的** —— 必须看它在不同切块下的分布。

    做法：用 8/10/12/14/16 块各算一次，报告中位数、范围、一致性。

    返回：
        {pbo_median, pbo_min, pbo_max, pbo_std, by_splits{...},
         stable(bool), verdict}
    """
    rs = []
    by = {}
    for s in n_splits_list:
        if s % 2 != 0:
            s -= 1
        if s < 4:
            continue
        r = compute_pbo(returns, n_splits=s, max_combos=max_combos, seed=seed)
        if 'error' in r:
            by[s] = {'error': r['error']}
            continue
        by[s] = {'pbo': round(r['pbo'], 4), 'n_combos': r['n_combos']}
        rs.append(r['pbo'])
    if not rs:
        return {'error': '所有分辨率都算不出 PBO', 'by_splits': by}
    a = np.array(rs)
    med = float(np.median(a))
    # 一致性判据（预先声明）：各分辨率结果跨度 ≤ 0.25 认为稳定
    span = float(a.max() - a.min())
    stable = span <= 0.25
    if not stable:
        verdict = f'△ 各分辨率结果不一致（跨度 {span:.2f}）—— 样本对切块方式敏感，结论不牢'
    elif med < 0.20:
        verdict = '✅ 选择流程可信（多分辨率一致偏低）'
    elif med < 0.50:
        verdict = '△ 选择流程偏弱（多分辨率一致落在中等区间）'
    else:
        verdict = '✗ 选择流程无效（多分辨率一致偏高）'
    return {
        'pbo_median': med,
        'pbo_min': float(a.min()),
        'pbo_max': float(a.max()),
        'pbo_std': float(a.std()),
        'span': span,
        'by_splits': by,
        'stable': stable,
        'n_resolutions': len(rs),
        'verdict': verdict,
    }


# ══════════════════════════════════════════════════════════════════
#  二、从"每策略逐期收益"构造矩阵（回测链路适配）
# ══════════════════════════════════════════════════════════════════

def strategy_returns_matrix(kl: Sequence[dict], prep: Dict,
                            strategy_ids: Sequence[str],
                            start_idx: int, end_idx: int,
                            cost=None, hold_days: int = 10,
                            limit_check: bool = True,
                            code: str = '') -> np.ndarray:
    """用主链路 backtest() 跑出 (T, N) 的策略收益矩阵。

    做法：每个策略单独回测，用其 **资金曲线** 的逐期差分作为该策略的收益序列。

    ⚠️ 对齐问题：各策略的交易次数不同，资金曲线长度都是 T
       （backtest 内部按 bar 记权益），所以可以直接对齐 ✓
    """
    from backend.backtesting.per_stock_optimizer import (
        backtest, CostModel, StrategyCombo,
    )
    cost = cost or CostModel()
    T = end_idx - start_idx
    mat = np.zeros((T, len(strategy_ids)), dtype=np.float64)
    for j, sid in enumerate(strategy_ids):
        bmap = {i: {sid} for i, ss in prep['buy'].items()
                if sid in ss and start_idx <= i < end_idx}
        smap = {i: {sid} for i, ss in prep['sell'].items()
                if sid in ss and start_idx <= i < end_idx}
        if not bmap and not smap:
            continue
        try:
            combo = StrategyCombo(buy_strategies=(sid,), sell_strategies=(sid,),
                                  hold_days=hold_days)
            res = backtest(kl, combo, bmap, smap, prep.get('atr'), cost,
                           start_idx=start_idx, limit_check=limit_check, code=code)
        except Exception:
            continue
        eq = np.asarray(res.equity_curve, dtype=np.float64)
        if eq.size < 3:
            continue
        # 权益曲线 → 逐期收益（对齐到 T）
        r = np.zeros(T, dtype=np.float64)
        d = np.diff(eq)
        base = eq[:-1].copy()
        base[base == 0] = 1.0
        rr = d / base
        k = min(T, rr.size)
        r[:k] = rr[:k]
        mat[:, j] = r
    return mat
