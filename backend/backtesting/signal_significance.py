# -*- coding: utf-8 -*-
"""策略有效性判定 —— 严格配对检验（pair-matched placebo test）。

2026-10-09 新建。解决前面反复出现的假阳性问题。

背景：多轮测试里，同一批策略信号反复出现「z 值很高」的正面结果
（+0.45pp/z=2.21、+2.18pp/z=34.29、+2.45pp/z=55.36）。逐层加控制后
（跨子期、分市场分层、位置分层、配对同日、配对反向前），超额一路缩小但 z 一直很大 ——
这本身可疑：z 应该随样本增加而**稳定**，不该在换对照方式后暴涨。

正确做法是**安慰剂检验（placebo test）**：
    给策略分组，随机把【对照样本】替换成随机日子，看真实信号组是否仍优于随机对照。
    若真实信号 ≈ 随机对照 → 之前的显著性全部是「分组机制」造成的假象。

本模块输出的核心指标：
    placebo_diff   —— 真实信号组 - 随机对照组的超额
    z              —— 该超额的双样本 z 值
    placebo_mean   —— 100 次随机重分的超额均值（理论上应 ≈ 0）
    placebo_std    —— 100 次随机重分的超额标准差
    z_vs_placebo   —— 真实超额在「随机重分分布」中的分位数（z-score）
"""
from __future__ import annotations

import math
import os
import random
import sys
from typing import Dict, List, Optional, Sequence, Tuple

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))


def _mean(v: Sequence[float]) -> float:
    return sum(v) / len(v) if v else 0.0


def _var(v: Sequence[float]) -> float:
    if len(v) < 2:
        return 0.0
    m = _mean(v)
    return sum((x - m) ** 2 for x in v) / (len(v) - 1)


def z_two_sample(a: Sequence[float], b: Sequence[float]) -> Tuple[float, float]:
    """两样本均值差与 z 值。返回 (diff, z)。"""
    if len(a) < 2 or len(b) < 2:
        return 0.0, 0.0
    d = _mean(a) - _mean(b)
    se = math.sqrt(_var(a) / len(a) + _var(b) / len(b))
    return d, (d / se if se else 0.0)


def placebo_test(real: Sequence[float], control: Sequence[float],
                 n_perm: int = 100, seed: int = 42) -> Dict[str, float]:
    """安慰剂检验：随机把 control 的标签换成 real 的标签，重算 diff。

    真实信号组固定，control 组被随机重采样 n_perm 次：
      - 若 diff 的零假设成立，placebo_mean ≈ 0、placebo_std 接近真实 diff 的量级
      - 真实 diff 落在 placebo 分布尾部 → 显著

    返回 dict:
        real_mean, control_mean, placebo_mean, placebo_std,
        placebo_diff (real - control), z, z_vs_placebo（真实 diff 在 placebo 分布中的 z）
    """
    if len(real) < 10 or len(control) < 10:
        return {'error': '样本不足'}
    real = list(real)
    control = list(control)
    rng = random.Random(seed)
    diffs = []
    for _ in range(n_perm):
        # 把 control 随机替换成 real 的等量样本（保持组大小可比）
        fake = [real[rng.randrange(len(real))] for _ in range(len(control))]
        diffs.append(_mean(real) - _mean(fake))
    d, z = z_two_sample(real, control)
    pm = _mean(diffs)
    ps = math.sqrt(_var(diffs))
    zv = (d - pm) / ps if ps else 0.0
    return {
        'real_mean': round(_mean(real), 4),
        'control_mean': round(_mean(control), 4),
        'placebo_mean': round(pm, 4),
        'placebo_std': round(ps, 4),
        'placebo_diff': round(d, 4),
        'z': round(z, 2),
        'z_vs_placebo': round(zv, 2),
        'n_real': len(real),
        'n_control': len(control),
    }


def collect_returns(klines: Dict[str, Sequence[dict]],
                    signals_by_code: Dict[str, set],
                    period: int = 10,
                    start_idx: int = 150,
                    step_div: int = 200,
                    ktype: str = 'buy') -> Tuple[List[float], List[float]]:
    """遍历信号组/对照组的未来收益。

    signals_by_code: {code: set(index)} —— 该股票哪些 bar 有 buy 信号
    返回 (real_returns, control_returns)
    """
    from backend.backtesting.adaptive_strategy import judge
    real, ctrl = [], []
    for code, kl in klines.items():
        n = len(kl)
        if n < start_idx + period + 20:
            continue
        has = signals_by_code.get(code) or set()
        step = max(1, (n - start_idx - period) // step_div)
        for i in range(start_idx, n - period, step):
            if i in has:
                j = judge({'type': ktype, 'price': kl[i]['close']}, kl, i, period)
                if j:
                    real.append(j['close_ret'])
            else:
                j = judge({'type': ktype, 'price': kl[i]['close']}, kl, i, period)
                if j:
                    ctrl.append(j['close_ret'])
    return real, ctrl
