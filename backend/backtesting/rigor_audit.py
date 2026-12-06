# -*- coding: utf-8 -*-
"""严谨性审计（Rigor Audit）—— DM-133

回答三个"报告看起来对、但统计上未必站得住"的问题：

  1. 执行时点前视：回测在信号日成交，比实盘延迟成交好多少？
     实测依据 tools/research/quant_lag_cost.py —— 缠论信号日 100% 是局部极值点，
     lag=1 时 80% 信号成本变差、均值 +1.65%。

  2. 多重比较：从 N 个组合里挑最优，这个"最优"有多少来自搜索广度而非真实 edge？
     用 López de Prado (2014) Deflated Sharpe Ratio。搜上百个组合取最优（标准档候选上界 330），
     即使真实 SR=0，最大值也会显著为正 —— 不校正就是数据窥探。

  3. 不确定性：OOS 超额只有 3 折点估计。给 bootstrap 置信区间，
     让"看起来 +2%"变成"区间跨 0，不能下结论"。

设计原则
--------
· 只依赖 numpy + 标准库 statistics.NormalDist（本项目无 scipy，已核实）。
· 不改动搜索/回测主逻辑，纯旁路审计，接入成本低、风险小。
· 任何指标算不出（样本不足/零方差）返回 {'error': ...}，绝不静默填 0 ——
  静默填 0 会把"无法判断"伪装成"没有优势"，是比缺指标更糟的错。
"""
from __future__ import annotations

import math
import random
from statistics import NormalDist
from typing import Dict, List, Optional, Sequence

from .metrics import TRADING_DAYS_PER_YEAR

_N = NormalDist()
EULER = 0.5772156649015329          # Euler-Mascheroni 常数 γ
# 安慰剂检验显著性判定线（单侧正超额）：z ≥ 此值算显著。
# 单一来源 —— placebo_audit 与复核脚本 review_evolve_report 共用，防两处漂移（T143）。
PLACEBO_Z_LINE: float = 1.96


# ── 向量化自助内层（T20）──────────────────────────────────────────────
# 原实现逐点 rng.randrange 累加（naive 2000×3558 ≈ 7.1M 次 Python 层调用，
# DM-172 剖析占 evolve 全程 32% / 3.1s）。改为一次抽 (m, n) 索引矩阵 →
# arr[idx].mean(axis=1)（C 级向量化），返回结构、分位取法、判定语义全不变。
_BOOT_MAX_CELLS = 2_000_000        # 单批索引矩阵上限（约 16MB int64），防大样本爆内存


def _bootstrap_means(arr, n_boot: int, seed: int):
    """n_boot 次「有放回抽 n 个点、取均值」的向量化结果（未排序）。"""
    import numpy as np
    n = arr.size
    rng = np.random.default_rng(seed)
    out = np.empty(n_boot, dtype=float)
    chunk = max(1, _BOOT_MAX_CELLS // n)
    i = 0
    while i < n_boot:
        m = min(chunk, n_boot - i)
        idx = rng.integers(0, n, size=(m, n))
        out[i:i + m] = arr[idx].mean(axis=1)
        i += m
    return out


def _block_bootstrap_means(arr, n_boot: int, L: int, seed: int):
    """移动块自助均值（未排序）。块起点 rng.integers(0, hi_start+1)、每块取 L 个、
    末尾截断到 n —— 与原逐块实现同语义，改由 (m, n_blocks, L) 索引矩阵向量化。"""
    import numpy as np
    n = arr.size
    n_blocks = (n + L - 1) // L
    hi_start = n - L                       # 块起点上界（含），保证块不越界
    rng = np.random.default_rng(seed)
    out = np.empty(n_boot, dtype=float)
    cells = max(1, n_blocks * L)
    chunk = max(1, _BOOT_MAX_CELLS // cells)
    offs = np.arange(L)
    i = 0
    while i < n_boot:
        m = min(chunk, n_boot - i)
        st = rng.integers(0, hi_start + 1, size=(m, n_blocks))
        idx = (st[:, :, None] + offs[None, None, :]).reshape(m, -1)[:, :n]
        out[i:i + m] = arr[idx].mean(axis=1)
        i += m
    return out


def bootstrap_ci(values: Sequence[float], n_boot: int = 5000,
                 alpha: float = 0.05, seed: int = 42) -> Optional[Dict]:
    """Bootstrap 百分位置信区间（对均值）。

    样本极小时（n<2）返回 None —— 一个点没有区间可言。
    n_boot 固定、seed 固定 → 结果可复现（严谨性审计自身也必须可复现）。
    """
    import numpy as np
    arr = np.asarray([float(v) for v in values if v is not None and v == v], dtype=float)
    n = arr.size
    if n < 2:
        return None
    means = _bootstrap_means(arr, n_boot, seed)
    means.sort()
    lo = float(means[max(0, int(alpha / 2 * n_boot))])
    hi = float(means[min(n_boot - 1, int((1 - alpha / 2) * n_boot) - 1)])
    return {
        'mean': float(arr.mean()), 'lo': lo, 'hi': hi,
        'n': n, 'n_boot': n_boot, 'alpha': alpha,
        'width': hi - lo,                      # 与 block_bootstrap_ci 对齐，便于宽度比对比
        'crosses_zero': lo <= 0.0 <= hi,
    }


def deflated_sharpe(daily_returns: Sequence[float], n_trials: int,
                    periods_per_year: int = TRADING_DAYS_PER_YEAR) -> Dict:
    """López de Prado (2014) Deflated Sharpe Ratio。

    参数
        daily_returns  逐日收益序列（非累计），来自 equity 曲线
        n_trials       搜索过的组合数（多重比较广度）；越大惩罚越重
        periods_per_year 年化周期数（**日频 244**，A 股交易日口径）
            —— T31/S1（2026-10-10）：原默认 252 与 `per_stock_optimizer.backtest()`
               年化夏普用的 √244 不一致，导致报告里同为「夏普」的两个数字口径不同源。
               统一到 244 = 回测引擎口径。注：本常数只影响展示的 sr_annual/sr0_annual，
               **不影响 dsr 判定**（dsr 用逐期 sr 与 e_max，与年长无关）。

    返回
        sr_annual    样本年化夏普
        sr0_annual   N 次试验下"纯运气"能达到的期望最大年化夏普
        dsr          Deflated Sharpe（0~1）；<0.95 视为不能排除搜索运气
    """
    import numpy as np
    r = np.asarray([float(x) for x in daily_returns if x is not None and x == x],
                   dtype=float)
    T = len(r)
    if T < 30:
        return {'error': f'样本不足（T={T}，需≥30）'}
    mu = float(r.mean())
    sd = float(r.std(ddof=1))
    # 用 1e-12 而非 0 判零方差：全常数序列的浮点 std 不是精确 0
    # （实测 [0.01]*100 → std=1.74e-18），若按 sd<=0 判会漏过，随后 SR=mu/sd 爆炸。
    if sd <= 1e-12:
        return {'error': f'零方差（std={sd:.2e}），无法定义夏普'}
    sr = mu / sd                                   # 每期（日）夏普
    m3 = float(((r - mu) ** 3).mean())
    m4 = float(((r - mu) ** 4).mean())
    skew = m3 / sd ** 3
    kurt = m4 / sd ** 4                            # 非超额峰度（正态 = 3）

    # Var(SR_hat) 的一阶近似（Lo 2002 / López de Prado 2014）
    var_sr = (1.0 - skew * sr + (kurt - 1.0) / 4.0 * sr ** 2) / (T - 1)
    if var_sr <= 0:
        var_sr = 1.0 / (T - 1)
    sr_std = math.sqrt(var_sr)

    N = max(2, int(n_trials))
    # 期望最大夏普：E[max] ≈ sr_std * [(1-γ)·Φ⁻¹(1-1/N) + γ·Φ⁻¹(1-1/(N·e))]
    z1 = _N.inv_cdf(1.0 - 1.0 / N)
    z2 = _N.inv_cdf(1.0 - 1.0 / (N * math.e))
    e_max = sr_std * ((1.0 - EULER) * z1 + EULER * z2)

    denom = math.sqrt(max(1e-12, 1.0 - skew * sr + (kurt - 1.0) / 4.0 * sr ** 2))
    dsr = _N.cdf((sr - e_max) * math.sqrt(T - 1) / denom)
    return {
        'sr_annual': sr * math.sqrt(periods_per_year),
        'sr0_annual': e_max * math.sqrt(periods_per_year),
        'dsr': dsr, 'T': T, 'n_trials': N,
        'skew': skew, 'kurt': kurt,
        'passes': dsr >= 0.95,
    }


def daily_returns_from_curve(curve: Sequence[float]) -> List[float]:
    """equity 曲线 → 逐期收益。前值为非正时跳过（防除零/符号翻转）。"""
    out = []
    for i in range(1, len(curve)):
        prev, cur = curve[i - 1], curve[i]
        if prev and prev > 0 and cur == cur:
            out.append(cur / prev - 1.0)
    return out


def execution_lag_audit(kline, prep, combo, cost, start_idx: int = 120,
                        lags: Sequence[int] = (0, 1, 2, 3),
                        code: str = '', limit_check: bool = False) -> List[Dict]:
    """执行时点前视审计：同一组合在 lag=0..k 下的表现对照。

    lag=0 是原行为（信号当日收盘成交）；lag≥1 逼近实盘（收盘见信号→次日成交）。
    差额 delta_vs_lag0 即"当日成交"相对"延迟成交"的虚高。
    """
    from .per_stock_optimizer import backtest
    out = []
    for lag in lags:
        r = backtest(kline, combo, prep['buy'], prep['sell'],
                     atr=prep.get('atr'), cost=cost,
                     start_idx=start_idx, signal_lag=int(lag),
                     code=code, limit_check=limit_check)
        out.append({'lag': int(lag), 'return': r.total_return,
                    'drawdown': r.max_drawdown, 'sharpe': r.sharpe,
                    'trades': r.trades})
    if out and out[0]['trades']:
        base = out[0]['return']
        for x in out:
            x['delta_vs_lag0'] = x['return'] - base
    return out


def executability_audit(kline, prep, combo, cost, start_idx: int = 120,
                        code: str = '') -> Dict:
    """可执行性审计（DM-134）：涨跌停约束对结果的影响。

    同一组合跑两遍：无限流动性假设 vs 一字板不可成交。
    差额 = "假设随时能成交"带来的虚高。
    """
    from .per_stock_optimizer import backtest
    off = backtest(kline, combo, prep['buy'], prep['sell'], atr=prep.get('atr'),
                   cost=cost, start_idx=start_idx, code=code, limit_check=False)
    on = backtest(kline, combo, prep['buy'], prep['sell'], atr=prep.get('atr'),
                  cost=cost, start_idx=start_idx, code=code, limit_check=True)
    return {
        'code': code,
        'no_limit': {'return': off.total_return, 'drawdown': off.max_drawdown,
                     'sharpe': off.sharpe, 'trades': off.trades},
        'with_limit': {'return': on.total_return, 'drawdown': on.max_drawdown,
                       'sharpe': on.sharpe, 'trades': on.trades,
                       'blocked_entry': on.blocked_entry,
                       'blocked_exit': on.blocked_exit},
        'delta_return': on.total_return - off.total_return,
        'blocked_entry': on.blocked_entry,
        'blocked_exit': on.blocked_exit,
    }


_POOL_CACHE: Dict = {'ts': 0.0, 'data': None}
_POOL_TTL = 600.0          # 秒；池覆盖扫描约 20ms，但每轮 evolve 都扫没必要


def _proj_root() -> str:
    import os
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def pool_coverage(force: bool = False) -> Dict:
    """股票池的K线缓存覆盖率（DM-137）。带 600s 缓存。

    存在的意义：把"生存偏差有多大"从口号变成数字。
    实测（2026-10-09）：全池 5333/5597（95%）有数据，但**退市股只有 13/153（8%）**。
    """
    import json
    import os
    import time as _t
    now = _t.time()
    if not force and _POOL_CACHE.get('data') and now - _POOL_CACHE['ts'] < _POOL_TTL:
        return _POOL_CACHE['data']
    root = _proj_root()
    cache = os.path.join(root, 'data', 'stock_cache')
    sl = os.path.join(root, 'stock_list.json')
    try:
        with open(sl, encoding='utf-8') as f:
            raw = json.load(f)
        pool = raw.get('stocks') or []
        delisted = [s for s in pool if '退' in str(s.get('name', ''))]
        n_ok = sum(1 for s in pool
                   if os.path.exists(os.path.join(cache, f"{s.get('code')}.csv")))
        n_del_ok = sum(1 for s in delisted
                       if os.path.exists(os.path.join(cache, f"{s.get('code')}.csv")))
        out = {
            'available': True,
            'pool_total': len(pool),
            'pool_with_data': n_ok,
            'delisted_total': len(delisted),
            'delisted_with_data': n_del_ok,
            'updated': raw.get('updated'),
        }
    except Exception as e:
        out = {'available': False, 'error': f'{type(e).__name__}: {e}'}
    _POOL_CACHE['ts'] = now
    _POOL_CACHE['data'] = out
    return out


def data_boundary(bars: int = 0, quality: str = '',
                  data_range: Optional[Sequence] = None) -> Dict:
    """数据边界与偏差声明（DM-137）。

    把"数据在哪些地方不完美"如实写进报告。三项：

    1. **生存/数据可得性偏差** —— 股票池含 153 只退市股，但只有 13 只（8%）有缓存数据。
       方向：退市股整体表现偏差，缺失它们 → 全市场扫描结果偏乐观。
       **范围限定：单股分析不受此影响**（分析的是该股自身历史，只要它有数据）。
    2. **停牌** —— 数据源已剔除停牌日（实测 volume=0 行数为 0），持仓天数按交易日计。
    3. **成交可行性** —— 一字板不可成交已建模（DM-134）；盘中打开过的涨跌停可成交。
    """
    cov = pool_coverage()
    # 偏差范围按退市股覆盖率动态表述 —— 补拉后 100% 覆盖时，还写"数据缺失"就过时了。
    if cov.get('available'):
        ratio = cov['delisted_with_data'] / max(1, cov['delisted_total'])
        if ratio >= 0.90:
            scope = (f'退市股已纳入（{cov["delisted_with_data"]}/{cov["delisted_total"]}），'
                     f'生存偏差已大幅缓解；单股分析不受影响')
        elif ratio >= 0.50:
            scope = (f'退市股部分纳入（{cov["delisted_with_data"]}/{cov["delisted_total"]}），'
                     f'全市场扫描仍受缺失退市股影响（方向偏乐观）；单股分析不受影响')
        else:
            scope = (f'退市股仅 {cov["delisted_with_data"]}/{cov["delisted_total"]} 有数据，'
                     f'全市场扫描受生存偏差影响（方向偏乐观）；单股分析不受影响')
    else:
        scope = '单股分析不受生存偏差影响；全市场扫描受退市股数据缺失影响（方向偏乐观）'
    return {
        'adjust': 'qfq（前复权）',
        'suspension': '停牌日已被数据源剔除（实测 volume=0 行数为 0），持仓按交易日计',
        'price_limit': '一字板不可成交已建模（盘中打开过的涨跌停仍可成交）',
        'pool': cov,
        'bias_scope': scope,
        'bars': bars,
        'quality': quality,
        'data_range': list(data_range) if data_range else None,
    }


def autocorr_lag1(values: Sequence[float]) -> float:
    """一阶自相关系数 ρ₁（DM-137）。

    用途：判断日收益是否独立。回测里持仓跨越多个 bar，日收益天然带正自相关，
    而"独立同分布"是常规 z 检验 / 普通 bootstrap 的隐含前提。
    """
    import numpy as np
    r = np.asarray([float(v) for v in values if v is not None and v == v], dtype=float)
    n = len(r)
    if n < 10:
        return 0.0
    a = r[:-1] - r[:-1].mean()
    b = r[1:] - r[1:].mean()
    d = math.sqrt(float((a ** 2).sum()) * float((b ** 2).sum()))
    if d <= 0:
        return 0.0
    return float((a * b).sum()) / d


def block_bootstrap_ci(values: Sequence[float], block_size: Optional[int] = None,
                       n_boot: int = 2000, alpha: float = 0.05,
                       seed: int = 42) -> Optional[Dict]:
    """移动块自助（Moving Block Bootstrap）均值置信区间 —— 保留块内时序结构。

    与 bootstrap_ci 的唯一区别：**抽的是连续块而非单个点**。
    因此块内自相关被保留，CI 会更宽（当数据确实自相关时）。

    若 block CI 明显宽于 naive CI → 数据不独立，naive CI 低估不确定性、高估显著性。

    block_size: None → 用 MBB 经验规则 max(2, round(n**(1/3)))。块越长保留的自相关越多，
                但可用于重采样的样本也越少（方差-偏差权衡）。
    """
    import numpy as np
    vals = [float(v) for v in values if v is not None and v == v]
    n = len(vals)
    if n < 20:
        return None
    L = int(block_size) if block_size else max(2, int(round(n ** (1.0 / 3.0))))
    L = max(1, min(L, n))
    arr = np.asarray(vals, dtype=float)
    means = _block_bootstrap_means(arr, n_boot, L, seed)
    means.sort()
    lo = float(means[max(0, int(alpha / 2 * n_boot))])
    hi = float(means[min(n_boot - 1, int((1 - alpha / 2) * n_boot) - 1)])
    return {
        'mean': float(arr.mean()), 'lo': lo, 'hi': hi,
        'n': n, 'n_boot': n_boot, 'alpha': alpha,
        'block_size': L,
        'width': hi - lo,
        'crosses_zero': lo <= 0.0 <= hi,
    }


def independence_audit(daily_returns: Sequence[float], n_boot: int = 2000,
                       seed: int = 42) -> Dict:
    """样本独立性审计（DM-137）。

    回答：报告的置信区间 / z 检验是否因"日收益不自相关"这个假设不成立而失真。

    三件事：
      1. 一阶自相关 ρ₁
      2. AR(1) 近似有效样本量 n_eff = n·(1-ρ₁)/(1+ρ₁)
      3. naive bootstrap vs 块 bootstrap 的 CI 宽度对比 —— 宽度比即"被低估的不确定性倍数"
    """
    vals = [float(v) for v in daily_returns if v is not None and v == v]
    n = len(vals)
    if n < 20:
        return {'error': f'样本不足（n={n}，需≥20）'}
    rho = autocorr_lag1(vals)
    naive = bootstrap_ci(vals, n_boot=n_boot, seed=seed)
    block = block_bootstrap_ci(vals, n_boot=n_boot, seed=seed)
    if not naive or not block:
        return {'error': 'bootstrap 失败'}
    nw = naive['width']
    bw = block['width']
    ratio = (bw / nw) if nw > 1e-12 else 1.0
    n_eff = n * (1.0 - rho) / (1.0 + rho) if abs(rho) < 1.0 else 1.0
    n_eff = max(1.0, min(n_eff, float(n)))
    return {
        'rho1': rho, 'n': n, 'n_eff': n_eff,
        'naive_width': nw, 'block_width': bw, 'width_ratio': ratio,
        'block_size': block['block_size'],
        'naive_ci': [naive['lo'], naive['hi']],
        'block_ci': [block['lo'], block['hi']],
        # ρ₁ 显著（|ρ|>0.1）或宽度比 >1.3 → 独立性假设不成立
        'independent': abs(rho) <= 0.10 and ratio <= 1.30,
    }


def _neighborhood_grade(base_ret: float, delta_min: float) -> str:
    """相对化邻域稳定性判定（DM-138）。

    为什么相对化：绝对阈值 -5%/-15% 在 base 收益接近 0 时失真。
    实测反例：base=+3%、某变体 delta=-13%（跌到 -10%，方向反转）—— 绝对阈值判 moderate，
    但"从赚变亏"显然是 fragile。

    判据（三个层次，无冲突）：
      fragile  = 方向反转（base>2% 且最差变体收益为负）或 绝对跌幅 >15pp
      moderate = 绝对跌幅 >5pp
      robust   = 其余

    ⚠️ 方向反转的 base 阈值用 2%（不是 0.5%）—— 实测 base=+1%、delta=-2% 会被误判 fragile，
    因为 base 本来就在盈亏线上晃，-2% 只是噪声。阈值太低 = 过度敏感。
    """
    worst_ret = base_ret + delta_min
    if base_ret > 0.02 and worst_ret < 0:
        return 'fragile'
    if delta_min < -0.15:
        return 'fragile'
    if delta_min < -0.05:
        return 'moderate'
    return 'robust'


def _variant_is_fragile(delta: float, base_ret: float) -> bool:
    """单个变体是否达到 fragile 级（与 _neighborhood_grade 判据一致）。"""
    if base_ret > 0.02 and (base_ret + delta) < 0:
        return True
    return delta < -0.15


def neighborhood_audit(kline, prep, combo, cost, start_idx: int = 120,
                       code: str = '', limit_check: bool = False) -> Dict:
    """参数邻域稳定性：最优组合是「孤峰」还是「平台」（DM-136）。

    做法：对最优组合做单参数扰动（数值参数各 ±2 档 + 逐个剔除策略），
    看邻域内的表现分布。

    · 邻域普遍接近 base → **平台**（真信号，参数不敏感）
    · 某个方向一动就大幅掉 → **孤峰**（过拟合到特定参数值，实盘参数略有偏差即失效）

    判据（delta = 变体收益 − base 收益）：
      robust   ：最差 delta ≥ -5%   → 平台，参数稳健
      moderate ：最差 delta ≥ -15%  → 有敏感维度但未崩
      fragile  ：最差 delta < -15%  → 存在孤峰维度，实盘风险高
    """
    from dataclasses import replace
    from .per_stock_optimizer import backtest, StrategyCombo

    def run(c):
        r = backtest(kline, c, prep['buy'], prep['sell'], prep.get('atr'), cost,
                     start_idx=start_idx, code=code, limit_check=limit_check)
        return r

    base = run(combo)
    if base.errors:
        return {'error': f'基准回测失败：{base.errors[0]}'}
    base_ret = base.total_return
    variants: List[Dict] = []

    def add(desc: str, c, dim: str):
        r = run(c)
        if r.errors:
            return
        variants.append({'desc': desc, 'dim': dim, 'return': r.total_return,
                         'sharpe': r.sharpe, 'trades': r.trades,
                         'delta': r.total_return - base_ret})

    def _pct(x):
        return f'{x:+.0%}' if x else '关'

    # ── 持仓上限 ──
    if combo.hold_days:
        for d in (-10, -5, 5, 10):
            nd = max(0, combo.hold_days + d)
            if nd != combo.hold_days:
                add(f'持有 {combo.hold_days}→{nd or "不限"} 日',
                    replace(combo, hold_days=nd), 'hold_days')
    else:
        for d in (10, 20, 40):
            add(f'持有 不限→{d} 日', replace(combo, hold_days=d), 'hold_days')

    # ── 止盈 ──
    for d in (-0.10, -0.05, 0.05, 0.10):
        nt = round(max(0.0, combo.take_profit + d), 4)
        if nt != combo.take_profit:
            add(f'止盈 {_pct(combo.take_profit)}→{_pct(nt)}',
                replace(combo, take_profit=nt), 'take_profit')

    # ── 止损 ──
    for d in (-0.04, -0.02, 0.02, 0.04):
        ns = round(max(0.0, combo.stop_loss + d), 4)
        if ns != combo.stop_loss:
            add(f'止损 {_pct(combo.stop_loss)}→{_pct(ns)}',
                replace(combo, stop_loss=ns), 'stop_loss')

    # ── ATR 通道 ──
    for d in (-1.0, -0.5, 0.5, 1.0):
        na = round(max(0.0, combo.atr_channel + d), 2)
        if na != combo.atr_channel:
            add(f'ATR {combo.atr_channel:.1f}→{na:.1f}',
                replace(combo, atr_channel=na), 'atr_channel')

    # ── 逐个剔除策略（策略集合对单个成分的依赖度）──
    for i, s in enumerate(combo.buy_strategies):
        nb = tuple(combo.buy_strategies[:i]) + tuple(combo.buy_strategies[i + 1:])
        add(f'去掉买点 {StrategyCombo.label_of(s)}',
            replace(combo, buy_strategies=nb), 'buy_set')
    for i, s in enumerate(combo.sell_strategies):
        ns_ = tuple(combo.sell_strategies[:i]) + tuple(combo.sell_strategies[i + 1:])
        add(f'去掉卖点 {StrategyCombo.label_of(s)}',
            replace(combo, sell_strategies=ns_), 'sell_set')

    if not variants:
        return {'error': '组合无可扰动参数（策略集为空且数值参数全关）'}

    deltas = [v['delta'] for v in variants]
    rets = [v['return'] for v in variants]
    n = len(variants)
    worst = min(variants, key=lambda v: v['delta'])
    best = max(variants, key=lambda v: v['delta'])
    mean_d = sum(deltas) / n
    var_d = sum((x - mean_d) ** 2 for x in deltas) / (n - 1) if n > 1 else 0.0
    sd_d = math.sqrt(var_d)
    better = sum(1 for x in deltas if x > 0)

    grade = _neighborhood_grade(base_ret, min(deltas))
    fragile_dims = sorted({v['dim'] for v in variants
                           if _variant_is_fragile(v['delta'], base_ret)})
    return {
        'base': {'return': base_ret, 'sharpe': base.sharpe, 'trades': base.trades},
        'n_variants': n,
        'best_variant': best, 'worst_variant': worst,
        'delta_mean': mean_d, 'delta_std': sd_d,
        'delta_min': min(deltas), 'delta_max': max(deltas),
        'better_count': better,
        'return_median': sorted(rets)[n // 2],
        'grade': grade,
        'fragile_dims': fragile_dims,
        'variants': variants,
    }


def placebo_audit(opt, prep, best_combo, folds: Sequence[Dict],
                  n_perm: int = 60, seed: int = 42) -> Dict:
    """安慰剂检验：选中组合的测试段超额 vs 随机组合分布（DM-135）。

    回答的问题：**"搜索选出的最优组合"在未见过的测试段上，真的比随机组合好吗？**

    做法：在最后一折的测试段上，跑 n_perm 个随机组合，收集其超额分布；
    再看选中组合的超额落在分布的哪个位置（z 值 + 分位）。

    · z 高（>1.96）→ 选择过程有效，选出的组合确实优于随机
    · z 低 → 选中的组合与随机组合无法区分，训练段寻优没有泛化到测试段
      （注意：这不等于"策略无效"，而是"这套搜索+评分没能在该股上挑出更好的"）

    ⚠️ 与 signal_significance.placebo_test 的区别：那个检验的是"两组信号收益差异"，
    本函数检验的是"组合选择过程"，语义不同，不可混用。
    """
    from .per_stock_optimizer import backtest, StrategyCombo
    kl = prep['kline']
    if not folds:
        return {'error': '无折数据'}
    idx_of = {str(k['time'])[:10]: i for i, k in enumerate(kl)}
    f = folds[-1]
    te_start = idx_of.get(str(f['test_range'][0])[:10])
    te_end = idx_of.get(str(f['test_range'][1])[:10])
    if te_start is None or te_end is None or te_end - te_start < 60:
        return {'error': '测试段定位失败或过短'}

    te_buy = {i: v for i, v in prep['buy'].items() if te_start <= i < te_end}
    te_sell = {i: v for i, v in prep['sell'].items() if te_start <= i < te_end}
    bh = backtest(kl[:te_end], StrategyCombo(), te_buy, te_sell, prep['atr'],
                  opt.cost, start_idx=te_start, code=opt.code,
                  limit_check=opt.limit_check)
    best = backtest(kl[:te_end], best_combo, te_buy, te_sell, prep['atr'],
                    opt.cost, start_idx=te_start, code=opt.code,
                    limit_check=opt.limit_check)
    best_excess = best.total_return - bh.total_return

    rng = random.Random(seed)
    dist = []
    for _ in range(max(10, int(n_perm))):
        c = opt._random_combo(rng)
        r = backtest(kl[:te_end], c, te_buy, te_sell, prep['atr'], opt.cost,
                     start_idx=te_start, code=opt.code, limit_check=opt.limit_check)
        if not r.errors:
            dist.append(r.total_return - bh.total_return)
    if len(dist) < 10:
        return {'error': f'随机组合有效样本不足（{len(dist)}）'}

    m = sum(dist) / len(dist)
    var = sum((x - m) ** 2 for x in dist) / (len(dist) - 1)
    sd = math.sqrt(var) if var > 0 else 0.0
    z = (best_excess - m) / sd if sd > 0 else 0.0
    pct = sum(1 for x in dist if x < best_excess) / len(dist)
    return {
        'test_range': [str(f['test_range'][0])[:10], str(f['test_range'][1])[:10]],
        'best_excess': best_excess,
        'placebo_mean': m, 'placebo_std': sd,
        'z': z, 'percentile': pct, 'n_perm': len(dist),
        'significant': z >= PLACEBO_Z_LINE,
    }


def rigor_audit(kline, prep, combo, cost, n_trials: int,
                folds: Sequence[Dict], start_idx: int = 120,
                lags: Sequence[int] = (0, 1, 2, 3), code: str = '',
                opt=None, n_perm: int = 60, pbo_enabled: bool = True) -> Dict:
    """把审计项汇总成报告可直接渲染的结构。

    n_trials: 本次搜索评估过的组合数（build_report 的 n_eval）。
    folds:    逐折结果（含 oos_return / excess），用于 bootstrap。
    code:     股票代码（可执行性审计推断涨跌停幅度用）。
    opt:      PerStockOptimizer 实例；提供时才做安慰剂检验（需要它生成随机组合）。
    pbo_enabled: 是否做 PBO 审计（DM-152）。默认开，但它需要为每个策略单独
              回测一次（约 2~3 秒），对速度敏感的场景可关。
    """
    rep: Dict = {}

    # ── 1. 执行时点前视 ──
    try:
        rep['lag'] = execution_lag_audit(kline, prep, combo, cost,
                                         start_idx=start_idx, lags=lags, code=code)
    except Exception as e:
        rep['lag'] = {'error': f'{type(e).__name__}: {e}'}

    # ── 2. 多重比较校正（DSR，用全样本日收益）+ 样本独立性 ──
    try:
        from .per_stock_optimizer import backtest
        r0 = backtest(kline, combo, prep['buy'], prep['sell'],
                      atr=prep.get('atr'), cost=cost, start_idx=start_idx,
                      signal_lag=0, code=code)
        dr = daily_returns_from_curve(r0.equity_curve or [])
        # T31/S1：显式对齐回测引擎的 √244（per_stock_optimizer.backtest），
        # 让报告里 DSR「样本夏普」与 benchmark 表「夏普」是同一个「一年」。
        rep['dsr'] = deflated_sharpe(dr, n_trials=n_trials, periods_per_year=TRADING_DAYS_PER_YEAR)
        rep['independence'] = independence_audit(dr)      # 复用同一日收益序列
    except Exception as e:
        rep['dsr'] = {'error': f'{type(e).__name__}: {e}'}

    # ── 3. OOS 超额的 bootstrap 置信区间 ──
    try:
        excess = [f.get('excess') for f in (folds or [])]
        rep['excess_ci'] = bootstrap_ci(excess)
    except Exception as e:
        rep['excess_ci'] = {'error': f'{type(e).__name__}: {e}'}

    # ── 4. 可执行性（涨跌停约束）──
    try:
        rep['exec'] = executability_audit(kline, prep, combo, cost,
                                          start_idx=start_idx, code=code)
    except Exception as e:
        rep['exec'] = {'error': f'{type(e).__name__}: {e}'}

    # ── 5. 安慰剂检验（组合选择过程是否有效）──
    if opt is not None:
        try:
            rep['placebo'] = placebo_audit(opt, prep, combo, folds, n_perm=n_perm)
        except Exception as e:
            rep['placebo'] = {'error': f'{type(e).__name__}: {e}'}

    # ── 6. 参数邻域稳定性（孤峰 vs 平台）──
    try:
        rep['neighborhood'] = neighborhood_audit(kline, prep, combo, cost,
                                                 start_idx=start_idx, code=code,
                                                 limit_check=bool(opt and opt.limit_check))
    except Exception as e:
        rep['neighborhood'] = {'error': f'{type(e).__name__}: {e}'}

    # ── 7. 数据边界声明（生存偏差 / 停牌 / 复权口径）──
    try:
        _rng_ = None
        if len(kline) > 121:
            _rng_ = [str(kline[start_idx]['time'])[:10], str(kline[-1]['time'])[:10]]
        rep['boundary'] = data_boundary(bars=len(kline), data_range=_rng_)
    except Exception as e:
        rep['boundary'] = {'error': f'{type(e).__name__}: {e}'}

    # ── 8. PBO：选择流程本身的可信度（DM-152）──
    # 与前面七项的区别：前七项审的是"这一个组合"，PBO 审的是
    # "从 N 个策略里挑组合"这个动作 —— 训练段冠军在考试段是否还站得住。
    # 成本：需要为每个策略单独回测一次（约 2~3 秒），故设为可关闭。
    if pbo_enabled:
        try:
            from .pbo import strategy_returns_matrix, compute_pbo_stable
            # 策略列表从 prep 里自然收集（实际有信号的那些）
            _sids: set = set()
            for _ss in prep.get('buy', {}).values():
                _sids |= set(_ss)
            for _ss in prep.get('sell', {}).values():
                _sids |= set(_ss)
            _sids = sorted(_sids)
            if len(_sids) >= 5:
                _mat = strategy_returns_matrix(kline, prep, _sids,
                                               start_idx, len(kline),
                                               cost=cost, code=code)
                _live = _mat[:, _mat.std(axis=0) > 0]
                if _live.shape[1] >= 5:
                    _st = compute_pbo_stable(_live)
                    # 冠军归属翻译成中文名（报告要给人看）
                    _cnt = _st.pop('_raw_counter', None)
                    rep['pbo'] = _st
                else:
                    rep['pbo'] = {'error': f'有交易的策略仅 {_live.shape[1]} 个（<5）'}
            else:
                rep['pbo'] = {'error': f'策略仅 {len(_sids)} 个（<5）'}
        except Exception as e:
            rep['pbo'] = {'error': f'{type(e).__name__}: {e}'}

    rep['n_trials'] = n_trials
    return rep


def _verdict_lag(rep: Dict):
    """执行时点卡片 → 一行结论文案；无内容返回 None。"""
    lag = rep.get('lag')
    if isinstance(lag, list) and lag:
        # delta_vs_lag0 = lag_k 收益 − lag_0 收益。
        # delta < 0 → 延迟后变差 → lag=0 吃到了"当日极值红利"= 前视偏乐观（要找的方向）
        # delta > 0 → 延迟后反而更好 → 不存在极值红利，lag=0 口径偏保守
        # ⚠️ 不能用 abs 取最大再无条件说"偏乐观"—— 那样正 delta 会被误读成前视（实测 000651
        #    lag=1 为 +0.68%，若按原逻辑会输出"回测偏乐观"，方向完全反）。
        # ⚠️ 必须排除 lag=0：它的 delta 恒为 0，若不排除则 min 永远选中它，
        #    所有"延迟后更好"的情况都会被误判成"无实质变化"（单元测试抓出的漏洞）。
        cand = [x for x in lag
                if x.get('lag') != 0 and x.get('delta_vs_lag0') is not None]
        worst = min(cand, key=lambda x: x['delta_vs_lag0']) if cand else None
        d = worst.get('delta_vs_lag0') if worst else None
        if worst is None or d is None or abs(d) < 0.005:
            return '执行时点：延迟 1~3 根后表现无实质变化 → 信号不依赖"当日极值点"'
        elif d < 0:
            return (f'执行时点：延迟 {worst["lag"]} 根后收益 {d:+.2%} '
                    f'→ 回测在信号日成交对实盘偏乐观（吃到当日极值红利）')
        else:
            return (f'执行时点：延迟后收益反而更高（{d:+.2%}）'
                    f'→ 不存在当日极值红利，lag=0 口径偏保守')
    elif isinstance(lag, dict) and lag.get('error'):
        return f'执行时点：未测（{lag["error"]}）'
    return None


def _verdict_dsr(rep: Dict):
    """多重比较（DSR）卡片 → 一行结论文案；无内容返回 None。"""
    dsr = rep.get('dsr')
    if isinstance(dsr, dict) and 'dsr' in dsr:
        p = dsr
        if p['passes']:
            return f'多重比较：DSR={p["dsr"]:.3f} ≥0.95 → 扣除 {p["n_trials"]} 次搜索的运气后仍显著'
        else:
            return (f'多重比较：DSR={p["dsr"]:.3f} <0.95 → 扣除 {p["n_trials"]} 次搜索后'
                    f'不能排除"这是搜出来的最好运气"（运气上限年化 {p["sr0_annual"]:+.1%}）')
    elif isinstance(dsr, dict) and dsr.get('error'):
        return f'多重比较：未测（{dsr["error"]}）'
    return None


def _verdict_ci(rep: Dict):
    """不确定性（OOS 超额 CI）卡片 → 一行结论文案；无内容返回 None。"""
    ci = rep.get('excess_ci')
    if isinstance(ci, dict) and 'lo' in ci:
        # DM-174：不通过有两种独立原因 —— 区间跨 0 / 折数过少（n<10）。
        # 旧版只用 crosses_zero 一个 bool：跨 0 时把原因一律写成「样本太少」
        # （跨 0 ≠ 样本少），不跨 0 时又完全丢掉「折数过少」这一态（与
        # report_v2 已修的三态 CI 卡口径不一致）。这里显式分开说。
        _n = ci.get('n')
        _too_few = isinstance(_n, (int, float)) and _n < 10
        _rng = f'[{ci["lo"]:+.2%}, {ci["hi"]:+.2%}]'
        if ci['crosses_zero']:
            _why = '区间跨过 0 → 无法断言有优势'
            if _too_few:
                _why += '；且折数过少，区间宽得没有意义'
            return f'不确定性：OOS 超额 95% 区间 {_rng} 跨 0 （n={_n} 折）→ {_why}'
        else:
            _tail = '；但折数过少（<10），此区间不足以判定显著' if _too_few else ''
            return f'不确定性：OOS 超额 95% 区间 {_rng} 不含 0 （n={_n} 折）{_tail}'
    elif ci is None:
        return '不确定性：折数不足 2，无法给区间'
    return None


def _verdict_exec(rep: Dict):
    """可执行性卡片 → 一行结论文案；无内容返回 None。"""
    ex = rep.get('exec')
    if isinstance(ex, dict) and 'delta_return' in ex:
        be, bx = ex['blocked_entry'], ex['blocked_exit']
        if be == 0 and bx == 0:
            return '可执行性：无涨跌停阻断 → 该组合的交易在实盘中都能成交'
        else:
            return (f'可执行性：一字板阻断 入场 {be} 次 / 出场 {bx} 次，'
                    f'收益较"无限流动性"假设差 {ex["delta_return"]:+.2%}')
    elif isinstance(ex, dict) and ex.get('error'):
        return f'可执行性：未测（{ex["error"]}）'
    return None


def _verdict_placebo(rep: Dict):
    """安慰剂检验卡片 → 一行结论文案；无内容返回 None。"""
    pb = rep.get('placebo')
    if isinstance(pb, dict) and 'z' in pb:
        if pb['significant']:
            return (f'安慰剂检验：选中组合测试段超额 {pb["best_excess"]:+.2%} 显著优于 '
                    f'{pb["n_perm"]} 个随机组合（z={pb["z"]:.2f}，分位 {pb["percentile"]:.0%}）')
        else:
            return (f'安慰剂检验：选中组合超额 {pb["best_excess"]:+.2%} 与随机组合无法区分'
                    f'（z={pb["z"]:.2f} < 1.96，分位 {pb["percentile"]:.0%}）'
                    f'→ 寻优没能在该股上挑出真正更好的组合')
    elif isinstance(pb, dict) and pb.get('error'):
        return f'安慰剂检验：未测（{pb["error"]}）'
    return None


def _verdict_neighborhood(rep: Dict):
    """参数稳定性卡片 → 一行结论文案；无内容返回 None。"""
    nb = rep.get('neighborhood')
    if isinstance(nb, dict) and 'grade' in nb:
        cn = {'robust': '平台（参数稳健）', 'moderate': '一般（有敏感维度）',
              'fragile': '孤峰（过拟合到特定参数）'}.get(nb['grade'], nb['grade'])
        line = (f'参数稳定性：{nb["n_variants"]} 个邻域变体中位收益 {nb["return_median"]:+.2%}，'
                f'最差扰动 {nb["worst_variant"]["desc"]}（{nb["delta_min"]:+.2%}）'
                f'→ {cn}')
        if nb.get('fragile_dims'):
            line += f'；脆弱维度：{"、".join(nb["fragile_dims"])}'
        return line
    elif isinstance(nb, dict) and nb.get('error'):
        return f'参数稳定性：未测（{nb["error"]}）'
    return None


def _verdict_independence(rep: Dict):
    """样本独立性卡片 → 一行结论文案；无内容返回 None。"""
    ind = rep.get('independence')
    if isinstance(ind, dict) and 'rho1' in ind:
        rho, ratio = ind['rho1'], ind['width_ratio']
        # DM-148：原文案有两个毛病 ——
        #  ① ratio<1 时仍说「宽 X 倍」（实际更窄），语义反了；
        #  ② independent=False 可能只因 |ρ₁|>0.10，与 ratio 无关，
        #     却把两者混成一句并归因"重叠持仓"，让人误以为是 ratio 导致的。
        # 现在按判据 `abs(rho)<=0.10 and ratio<=1.30` 分别说明谁超标。
        rho_ok = abs(rho) <= 0.10
        ratio_txt = (f'块自助/普通自助区间宽度比 {ratio:.2f}'
                     f'（{"更宽，保守估计" if ratio > 1.0 else "更窄"}）')
        if ind['independent']:
            return (f'样本独立性：日收益一阶自相关 ρ₁={rho:+.3f}（|ρ₁|≤0.10 通过），'
                    f'{ratio_txt} → 独立性假设成立，常规检验有效')
        else:
            reasons = []
            if not rho_ok:
                reasons.append(f'|ρ₁|={abs(rho):.3f} > 0.10（收益存在自相关）')
            if ratio > 1.30:
                reasons.append(f'块自助区间是普通自助的 {ratio:.2f} 倍（过宽）')
            return (f'样本独立性：ρ₁={rho:+.3f}，{ratio_txt}，'
                    f'有效样本量 {ind["n_eff"]:.0f}/{ind["n"]} '
                    f'→ 独立性假设不成立，常规检验高估显著性。'
                    f'不达标的原因：{"；".join(reasons)}')
    elif isinstance(ind, dict) and ind.get('error'):
        return f'样本独立性：未测（{ind["error"]}）'
    return None


def _verdict_boundary(rep: Dict):
    """数据边界卡片 → 一行结论文案；无内容返回 None。"""
    bd = rep.get('boundary')
    if isinstance(bd, dict) and bd.get('pool', {}).get('available'):
        p = bd['pool']
        return (f'数据边界：{bd["adjust"]}；{bd["suspension"]}；'
                f'池覆盖 {p["pool_with_data"]}/{p["pool_total"]}，'
                f'其中退市股 {p["delisted_with_data"]}/{p["delisted_total"]} '
                f'→ {bd["bias_scope"]}')
    return None


def _verdict_pbo(rep: Dict):
    """选择流程（PBO）卡片 → 一行结论文案；无内容返回 None。"""
    pb = rep.get('pbo')
    if isinstance(pb, dict) and 'pbo_median' in pb:
        span_txt = '多分辨率一致' if pb.get('stable') else '多分辨率不一致'
        return (
            f'选择流程（PBO）：{pb["pbo_median"]:.3f} '
            f'（{pb["n_resolutions"]} 个分辨率下范围 '
            f'[{pb["pbo_min"]:.2f}, {pb["pbo_max"]:.2f}]，{span_txt}）'
            f' → {pb["verdict"]}。'
            f'衡量的是"从策略池里挑组合"这个动作本身 —— '
            f'0.5 表示等于抛硬币，越低说明训练段选出的冠军在考试段越站得住')
    elif isinstance(pb, dict) and pb.get('error'):
        return f'选择流程（PBO）：未测（{pb["error"]}）'
    return None


# 卡片顺序 = 报告渲染顺序（lag → dsr → ci → exec → placebo → nb → ind → boundary → pbo）
_VERDICT_CARDS = (
    _verdict_lag,
    _verdict_dsr,
    _verdict_ci,
    _verdict_exec,
    _verdict_placebo,
    _verdict_neighborhood,
    _verdict_independence,
    _verdict_boundary,
    _verdict_pbo,
)


def verdict_lines(rep: Dict) -> List[str]:
    """把审计结果翻成人话（给报告渲染用）。

    T29：每个审计项的结论文案各自封成独立小函数（lag/dsr/ci/exec/placebo/
    neighborhood/independence/boundary/pbo），本函数只做「按卡片顺序收集
    非空行」。这样「同一判定的兄弟文案」局部化在同一函数里，避免单一大函数
    把不同审计项的中间态提示混在一起（T24 发现的交叉污染）。
    """
    out = []
    for _card in _VERDICT_CARDS:
        _line = _card(rep)
        if _line:
            out.append(_line)
    return out
