# -*- coding: utf-8 -*-
"""分层自适应策略选择 —— 「每个股票演化出适合自己的策略」的可落地实现。

2026-10-09 新建。对应用户需求：
    每个股票适用的策略不同 → 跑全市场训练 → 逐日验证 → 自我演化出适合该股的策略。

为什么不是「每只股票独立优化」
--------------------------------
实测约束（见 knowledge/02-技术文档/GitHub同类项目调研与per-symbol可行性-2026-10-09.md）：
    每只股票 K线中位 161 根 / 信号中位 102 条，而策略组合空间 2^15 = 32768。
    纯随机假设下「32768 个组合里最幸运的那个」表观胜率可达 72.6%（虚高 22.6pp）。
    → per-symbol 完全独立的优化在当前数据量下**必然过拟合**。

本模块的做法（分层收缩 hierarchical shrinkage）
------------------------------------------------
    Layer 1（全局）：学 W[市场状态][策略] 的有效性矩阵，用全市场数据估，样本充足。
    Layer 2（个股）：per-symbol 权重 = 全局权重 × (1 + λ × 该股偏移)，
                    λ = n/(n+k) 由该股样本量决定 —— 样本越少越靠近全局。
    有效自由度从 32768 降到 ~几十，样本需求从 ~13 年降到 ~3.5 年。

目标函数为什么不用「准确率」
--------------------------
实测（299 只 / 29371 信号）：策略的「点位触及率」81.88%，但**随机买点 81.19%**；
「期末方向正确率」48.09%~48.79% ≈ 抛硬币。
所以绝对准确率没有区分度，**必须用相对基准的超额**作为优化目标。

Walk-Forward 协议（借鉴 akashdeepo/Interpretable-Hypothesis-Driven-Trading）
--------------------------------------------------------------------------
    每 fold：训练段学权重 W → 冻结 → 测试段只用 W 排名靠前的策略出信号 → 记 OOS 成绩。
    窗口前移重复。**测试段的成绩才是真实水平**。

参考实现（已 WebFetch 验证）：
    - github.com/akashdeepo/Interpretable-Hypothesis-Driven-Trading  （WalkForwardValidator）
    - github.com/LaVonDavis/Algorithmic_Trading_System                 （tournament + ensemble）

DM-144 修复记录（2026-10-09 晚）
---------------------------
本模块曾有两个口径缺陷，二者叠加让「策略无优势」的结论被错误得出：

1. **sell 信号收益符号未对齐（第五类口径错配）**
   `judge()` 的 `close_ret = (last_c - p)/p*100` 对 buy 是盈亏，对 sell 只是**标的涨跌**：
   sell 信号跌了（=避开下跌=盈利）却记成负数。`_summarize` 又把两类混在一个列表求平均
   → **sell 的盈利被当亏损**，实测 sell 占比 53.1% 时 10 日周期低估 **132bp**。
   且基准全为 buy，两组口径不对称 → 与基准相减本身无效。
   **修复**：新增 `signed_ret`（buy 取原值 / sell 取反），所有收益统计改用它；
   `close_ret` 原值保留（`avg_raw_close_return_pct`）供追溯，不破坏既有调用方。

2. **零成本模型**
   本模块 386 行无任何 cost/slippage 建模，而同项目 `per_stock_optimizer.CostModel`
   明确建模了 A 股成本（往返 ≈ 0.30%）。修复前所有收益都是**毛收益**。
   **修复**：`__init__` 新增 `cost_pct`（单边），输出 `avg_net_return_pct` /
   `excess_net_vs_b_pp`；不传时保持旧行为（net 字段为 None）。

修复后实测（247 只 / walk-forward 3 折，sign_fix_check.py）：
    周期   毛超额(修正)   扣0.30%成本净      判定
    1日        +0.070%        -0.230%        负
    3日        +0.415%        +0.115%        正
    5日        +0.946%        +0.646%        正
    10日       +1.272%        +0.972%        正
"""
from __future__ import annotations

import math
import os
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from .metrics import TRADING_DAYS_PER_YEAR

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))


# ══════════════════════════════════════════════════════════════════
#  一、市场状态（regime）定义
# ══════════════════════════════════════════════════════════════════

def define_regime(closes: Sequence[float], i: int, lookback: int = 60,
                  low_q: float = 0.33, high_q: float = 0.67) -> str:
    """用「个股自身滚动波动率分位」划分市场状态。

    为什么不用大盘指数：缓存里没有 `sh000001.csv`（上证指数历史），
    拉大盘历史又要走不稳定的数据源。而个股自身的波动率状态是标准做法，
    且不引入外部依赖 —— 每只股票根据自己的波动环境选择策略。

    三档：low_vol（低波）/ mid_vol（中波）/ high_vol（高波）。
    在 i 时刻只用 [0..i] 的数据（causal，不含未来）。
    """
    lo = max(0, i - lookback + 1)
    seg = [c for c in closes[lo:i + 1] if c and c > 0]
    if len(seg) < 20:
        return 'unknown'
    rets = []
    for a, b in zip(seg[:-1], seg[1:]):
        if a > 0:
            rets.append(math.log(b / a))
    if len(rets) < 10:
        return 'unknown'
    m = sum(rets) / len(rets)
    var = sum((r - m) ** 2 for r in rets) / (len(rets) - 1)
    vol = math.sqrt(var * TRADING_DAYS_PER_YEAR)          # 年化
    # 用该股自身历史的波动率分位数作阈值（滚动）
    hist = []
    for j in range(max(1, i - lookback * 3 + 1), i + 1, 5):
        s2 = [c for c in closes[max(0, j - lookback + 1):j + 1] if c and c > 0]
        if len(s2) < 20:
            continue
        r2 = [math.log(b / a) for a, b in zip(s2[:-1], s2[1:]) if a > 0]
        if len(r2) < 10:
            continue
        mm = sum(r2) / len(r2)
        hist.append(math.sqrt(sum((x - mm) ** 2 for x in r2) / (len(r2) - 1) * TRADING_DAYS_PER_YEAR))
    if len(hist) < 5:
        return 'mid_vol'
    hist.sort()
    lo_thr = hist[int(len(hist) * low_q)]
    hi_thr = hist[int(len(hist) * high_q)]
    if vol <= lo_thr:
        return 'low_vol'
    if vol >= hi_thr:
        return 'high_vol'
    return 'mid_vol'


# ══════════════════════════════════════════════════════════════════
#  二、单信号判定（与 stress_test 同口径）
# ══════════════════════════════════════════════════════════════════

def judge(sig: dict, kline: Sequence[dict], idx: int, period: int) -> Optional[dict]:
    """判定单信号在 `period` 日后的表现。

    返回 {'dir_ok': bool, 'close_ret': float, 'signed_ret': float,
           'hit_loose': bool, 'hit_strict': bool, 'is_buy': bool}
    dir_ok    ：buy 看涨 / sell 看跌（**主口径**，区分度最高）
    close_ret ：**标的涨跌**（原始 `(last_c-p)/p`）。对 sell 信号符号【不代表盈亏】，
                只表示跌了多少 —— **统计收益时必须用 signed_ret**（DM-144）。
    signed_ret：**站在信号持有方视角的真实盈亏**，buy 取原值 / sell 取反，
                两类信号口径一致，可与基准直接相减。
    hit_*     ：点位触及（辅助口径）
    """
    n = len(kline)
    lo, hi = idx + 1, min(n - 1, idx + period)
    if lo > hi:
        return None
    fut = kline[lo:hi + 1]
    p = float(sig.get('price') or 0)
    if p <= 0:
        return None
    closes = [float(k['close']) for k in fut]
    highs = [float(k['high']) for k in fut]
    lows = [float(k['low']) for k in fut]
    last_c = closes[-1]
    is_buy = str(sig.get('type')) != 'sell'
    raw = (last_c - p) / p * 100.0
    # ─────────────────────────────────────────────────────────────────
    #  DM-144：sign 修正 —— close_ret 对 sell 信号符号未对齐（第五类口径错配）
    #  close_ret 是「标的涨跌」，对 buy 而言 = 盈亏 ✅；
    #  但 sell 信号跌了是【避开下跌 = 盈利】，close_ret<0 却是负数 ❌。
    #  _summarize 混在一个列表平均 → sell 的盈利被当亏损，10 日周期低估 132bp。
    #  最小复现：信号日收 100、之后收 90 → sell dir_ok=True 但 close_ret=-10.00%。
    #  signed_ret = 站在【信号持有方】视角的真实盈亏，两类信号口径一致。
    #  保留 close_ret 原值以兼容既有调用方（signal_significance 等）。
    # ─────────────────────────────────────────────────────────────────
    return {
        'dir_ok': (last_c > p) if is_buy else (last_c < p),
        'close_ret': raw,
        'signed_ret': raw if is_buy else -raw,
        'hit_loose': (max(highs) >= p * 1.005) if is_buy else (min(lows) <= p * 0.995),
        'hit_strict': (max(highs) >= p * 1.02) if is_buy else (min(lows) <= p * 0.98),
        'is_buy': is_buy,
    }


# ══════════════════════════════════════════════════════════════════
#  三、核心：自适应策略选择器
# ══════════════════════════════════════════════════════════════════

class AdaptiveStrategySelector:
    """分层自适应策略选择：全局权重（L1）+ 个股收缩偏移（L2）。"""

    def __init__(self,
                 periods: Sequence[int] = (1, 3, 5, 10),
                 shrink_k: float = 30.0,
                 top_n_strategies: int = 5,
                 min_train_signals: int = 20,
                 cost_pct: Optional[float] = None):
        """
        periods            : 观察周期（交易日）
        shrink_k           : 收缩常数。λ = n/(n+k)，n=该股信号数。
                             k 越大越保守（越靠近全局权重）。默认 30。
        top_n_strategies   : 测试段每只股票最多启用几个策略（按训练段权重排名）
        min_train_signals  : 训练段某 (regime,strategy) 组合样本不足则不给权重（视为 0）
        cost_pct           : **单边**成本（百分比，DM-144 新增）。
                             None = 不扣（保持历史行为）；传入如 0.15 表示买卖各 0.15%。
                             A股往返实算 ≈ 0.30%（佣金万2.5×2 + 滑点万1×2 + 印花税万5）。
                             扣除后输出 *_net 字段（毛收益仍在 *_pct 里）。
        """
        self.periods = tuple(periods)
        self.shrink_k = float(shrink_k)
        self.top_n = int(top_n_strategies)
        self.min_train = int(min_train_signals)
        self.cost_pct = None if cost_pct is None else float(cost_pct)

    # ---------- 训练段：学 W[regime][strategy] ----------
    def learn_weights(self, samples: Sequence[tuple]) -> Dict[str, Dict[str, float]]:
        """从训练段样本学权重矩阵。

        samples: [(regime, strategy, is_buy, dir_ok, close_ret), ...]
        返回 {regime: {strategy: weight}}，weight = 该组合的**方向正确率 - 0.5**
        （减 0.5 是为了「剔除无信息策略」：0 表示与随机无异，>0 表示优于随机）
        """
        acc = defaultdict(lambda: [0, 0])   # (regime,strategy) -> [hit, total]
        rets = defaultdict(list)
        for regime, strat, _is_buy, dir_ok, close_ret in samples:
            acc[(regime, strat)][1] += 1
            if dir_ok:
                acc[(regime, strat)][0] += 1
            rets[(regime, strat)].append(close_ret)
        W: Dict[str, Dict[str, float]] = defaultdict(dict)
        for (regime, strat), (hit, tot) in acc.items():
            if tot < self.min_train:
                continue                      # 样本不足 → 不给权重（宁缺毋滥）
            W[regime][strat] = hit / tot - 0.5
        return dict(W)

    # ---------- 全局权重 → 每只股票的启用策略 ----------
    def pick_for_symbol(self, W: Dict[str, Dict[str, float]],
                        regime_seq: Sequence[str],
                        n_signals: int,
                        own_scores: Optional[Dict[str, float]] = None) -> Dict[str, float]:
        """把全局权重落到某只股票上（L2 收缩）。

        做法：该股每日的 regime → 查 W[regime] → 取该股出现过的 regime 的平均权重，
        排名前 top_n；再按 λ = n/(n+k) 把该股自身的实测表现向它收缩。
        """
        lam = n_signals / (n_signals + self.shrink_k)
        # 该股在各 regime 上的全局权重（按出现频次加权平均）
        agg = defaultdict(lambda: [0.0, 0])
        for r in regime_seq:
            for s, w in (W.get(r) or {}).items():
                agg[s][0] += w
                agg[s][1] += 1
        base = {s: (v[0] / v[1]) for s, v in agg.items() if v[1] > 0}
        # 收缩：w = (1-λ)*全局 + λ*个股实测（own_scores 需为 {strategy: 方向正确率 0~1}）
        own = own_scores or {}
        merged = {}
        for s, w in base.items():
            o = own.get(s)
            merged[s] = (1 - lam) * w + lam * (o - 0.5) if o is not None else w
        top = sorted(merged.items(), key=lambda kv: -kv[1])[: self.top_n]
        return dict(top)

    # ---------- 主流程：walk-forward ----------
    def run(self, klines: Dict[str, Sequence[dict]],
            n_folds: int = 3,
            train_ratio: float = 0.6) -> dict:
        """对多只股票跑 walk-forward。

        klines: {code: kline_records}（每条含 time/open/high/low/close/volume）
        返回权重矩阵、各 fold 的 OOS 成绩、与基准的对比。
        """
        from backend.services.strategy import detect_signals_by_strategies

        codes = sorted(klines.keys())
        # 预先算好每只的信号与 regime（只算一次，全 fold 复用）
        pre = {}
        for code in codes:
            kl = klines[code]
            if len(kl) < 90:
                continue
            sigs = detect_signals_by_strategies(kl, scan_window=len(kl))
            if not sigs:
                continue
            d2i = {str(k['time'])[:10]: i for i, k in enumerate(kl)}
            closes = [float(k['close']) for k in kl]
            items = []
            for s in sigs:
                i = d2i.get(str(s.get('date', ''))[:10])
                if i is None or i < 60:
                    continue
                items.append((i, s, define_regime(closes, i)))
            if items:
                pre[code] = (kl, items)

        if not pre:
            return {'error': '无可用样本（每只股票需 ≥90 根K线且至少 1 个信号）',
                    'stocks': 0, 'folds': []}

        n = min(len(v[0]) for v in pre.values())
        # fold 边界（滚动）：train_ratio 划分，步长 = 测试段长度
        test_len = max(15, int(n * (1 - train_ratio) / max(1, n_folds)))
        train_len = n - test_len * n_folds
        folds = []
        oos_all = []      # (strategy, regime, is_buy, dir_ok, close_ret, fold, P, signed_ret)
        bench_all = []    # 基准A：信号日买入
        bench_all_b = []  # 基准B：测试段每个交易日买入（与信号完全解耦）

        for f in range(n_folds):
            tr0, tr1 = f * test_len, train_len + f * test_len
            te0, te1 = tr1, min(n, tr1 + test_len)
            if te1 - te0 < 10:
                break
            # ---- 训练 ----
            samples, own = [], defaultdict(lambda: [0, 0])
            for code, (kl, items) in pre.items():
                for i, s, rg in items:
                    if not (tr0 <= i < tr1):
                        continue
                    for P in (self.periods[0],):     # 训练只用最短周期，够快
                        j = judge(s, kl, i, P)
                        if j:
                            # DM-144：训练样本也走 signed_ret 口径
                            samples.append((rg, str(s.get('strategy')), j['is_buy'],
                                            j['dir_ok'], j.get('signed_ret', j['close_ret'])))
                            own[(code, str(s.get('strategy')))][1] += 1
                            own[(code, str(s.get('strategy')))][0] += int(j['dir_ok'])
            if not samples:
                continue
            W = self.learn_weights(samples)
            # 该股自身实测得分（供 L2 收缩用）：{code: {strategy: 方向正确率}}
            own_by_code = {}
            for (code_, strat_), v in own.items():
                if v[1]:
                    own_by_code.setdefault(code_, {})[strat_] = v[0] / v[1]
            # ---- 测试（冻结 W）----
            fold_stat = defaultdict(lambda: [0, 0])   # strategy -> [hit,total]
            fold_total = [0, 0]
            for code, (kl, items) in pre.items():
                sel = self.pick_for_symbol(W, [rg for i, s, rg in items if te0 <= i < te1],
                                           n_signals=len(items),
                                           own_scores=own_by_code.get(code))
                chosen = set(sel.keys())
                for i, s, rg in items:
                    if not (te0 <= i < te1):
                        continue
                    # ---- 基准 A：信号日买入（必须在 chosen 过滤【之前】，否则样本集与策略重合）----
                    # 2026-10-09 修正（第二次）：上一版把基准 A 加在了 chosen 过滤之后，
                    # 导致「策略平均收益 == 基准A平均收益」（实测均 -0.876%）——
                    # 因为两者算的是同一批信号日。基准必须在「策略选不中它都要计入」的位置。
                    for P in self.periods:
                        bs = {'type': 'buy', 'price': kl[i]['close']}
                        jb = judge(bs, kl, i, P)
                        if jb:
                            bench_all.append((True, jb['dir_ok'], jb['close_ret'], f, P))
                    if str(s.get('strategy')) not in chosen:
                        continue                    # 未被选中的策略不出手
                    for P in self.periods:
                        j = judge(s, kl, i, P)
                        if not j:
                            continue
                        # DM-144：末位追加 signed_ret（真实盈亏口径）
                        key = (str(s.get('strategy')), rg, j['is_buy'], j['dir_ok'],
                               j['close_ret'], f, P, j['signed_ret'])
                        oos_all.append(key)
                        fs = fold_stat[(str(s.get('strategy')), P)]
                        fs[1] += 1; fs[0] += int(j['dir_ok'])
                        fold_total[1] += 1; fold_total[0] += int(j['dir_ok'])
                # ---- 基准 B：测试段【每个交易日】买入（完全与信号解耦，衡量"整体是否值得出手"）----
                # 2026-10-09 修正：原基准写在 `if ... not in chosen: continue` 之后，
                # 导致基准只在策略出信号的信号日计入 —— 样本集与策略高度重合，
                # 表现为「策略平均收益 == 基准平均收益」（实测均为 -0.876%），
                # 看起来像策略毫无效果，实际是比较口径本身有问题。
                # 现在基准 B 遍历测试段全部交易日，与信号/chosen 完全无关。
                for i in range(te0, te1 - self.periods[0]):
                    bs = {'type': 'buy', 'price': kl[i]['close']}
                    for P in self.periods:
                        jb = judge(bs, kl, i, P)
                        if jb:
                            bench_all_b.append((True, jb['dir_ok'], jb['close_ret'], f, P))
            folds.append({
                'fold': f, 'train': [str(pre[list(pre)[0]][0][tr0]['time'])[:10],
                                     str(pre[list(pre)[0]][0][min(tr1, len(pre[list(pre)[0]][0]) - 1)]['time'])[:10]],
                'test': [str(pre[list(pre)[0]][0][te0]['time'])[:10],
                         str(pre[list(pre)[0]][0][te1 - 1]['time'])[:10]],
                'train_samples': len(samples),
                'weights': {r: dict(sorted(w.items(), key=lambda kv: -kv[1])[:6])
                            for r, w in W.items()},
                'oos_dir_accuracy_pct': round(fold_total[0] / fold_total[1] * 100, 2) if fold_total[1] else None,
                'oos_n': fold_total[1],
            })

        return self._summarize(folds, oos_all, bench_all, bench_all_b, W if folds else {}, len(pre))

    def _summarize(self, folds, oos_all, bench_all, bench_all_b, W, nstocks) -> dict:
        by_ps = defaultdict(lambda: [0, 0])
        by_p = defaultdict(lambda: [0, 0])
        by_s = defaultdict(lambda: [0, 0])
        # DM-144：主口径从 close_ret 换成 signed_ret（真实盈亏）。
        # close_ret 仍保留（raw_*）供追溯，但**不再用于任何相减/平均**。
        rets, raw_rets = [], []
        net_rets = []
        buy_n, sell_n = [0], [0]
        cost = self.cost_pct
        net_b_rets = []
        by_p_ret = defaultdict(list)
        for item in oos_all:
            if len(item) == 8:
                strat, rg, is_buy, ok, ret, f, P, sret = item
            else:                                    # 兼容旧 7 元组
                strat, rg, is_buy, ok, ret, f, P = item
                sret = ret if is_buy else -ret
            by_ps[(strat, P)][1] += 1; by_ps[(strat, P)][0] += int(ok)
            by_p[P][1] += 1; by_p[P][0] += int(ok)
            by_s[strat][1] += 1; by_s[strat][0] += int(ok)
            rets.append(sret)
            raw_rets.append(ret)
            by_p_ret[P].append(sret)
            (buy_n if is_buy else sell_n)[0] += 1
            if cost is not None:
                net_rets.append(sret - cost * 2)      # 往返 = 单边×2
        bench_by_p = defaultdict(lambda: [0, 0])
        bench_rets = []
        for is_buy, ok, ret, f, P in bench_all:
            bench_by_p[P][1] += 1; bench_by_p[P][0] += int(ok)
            bench_rets.append(ret if is_buy else -ret)   # 基准恒为 buy，符号无影响
            if cost is not None:
                net_b_rets.append((ret if is_buy else -ret) - cost * 2)
        bench_b_by_p = defaultdict(lambda: [0, 0])
        bench_b_rets = []
        for is_buy, ok, ret, f, P in bench_all_b:
            bench_b_by_p[P][1] += 1; bench_b_by_p[P][0] += int(ok)
            bench_b_rets.append(ret if is_buy else -ret)
            if cost is not None:
                net_b_rets.append((ret if is_buy else -ret) - cost * 2)

        def pct(h, t):
            return round(h / t * 100, 2) if t else None

        def avg(v):
            return round(sum(v) / len(v), 3) if v else None

        out = {
            'stocks': nstocks,
            'folds': folds,
            'weight_matrix_top': {r: dict(sorted(w.items(), key=lambda kv: -kv[1])[:6])
                                  for r, w in W.items()},
            'by_period': {}, 'by_strategy': {}, 'by_strategy_period': {},
            # ── DM-144 新语义（signed_ret = 真实盈亏）──
            'avg_signed_return_pct': avg(rets),
            'avg_raw_close_return_pct': avg(raw_rets),
            'cost_pct_round_trip': round(cost * 2, 4) if cost is not None else None,
            'avg_net_return_pct': avg(net_rets),
            'bench_b_avg_net_return_pct': avg(net_b_rets),
            'excess_net_vs_b_pp': (round(avg(net_rets) - avg(net_b_rets), 3)
                                   if (cost is not None and net_rets and net_b_rets) else None),
            'signal_mix': {'buy_n': buy_n[0], 'sell_n': sell_n[0],
                           'sell_pct': round(sell_n[0] / (buy_n[0] + sell_n[0]) * 100, 2)
                           if (buy_n[0] + sell_n[0]) else None},
            # ── 旧字段名保留（值已切换为 signed_ret 口径，语义更正确）──
            'avg_close_return_pct': avg(rets),
            'bench_a_avg_close_return_pct': avg(bench_rets),
            'bench_b_avg_close_return_pct': avg(bench_b_rets),
            'bench_b_note': '基准B = 测试段每个交易日买入（与信号完全解耦），是策略「整体是否值得出手」的对照',
            'sign_fix_note': ('DM-144：avg_close_return_pct 现为 signed_ret 口径'
                              '（sell 信号取反），修复前 sell 盈利被当亏损、10 日周期低估 132bp'),
        }
        for P, (h, t) in sorted(by_p.items()):
            bh, bt = bench_by_p[P]
            a, b = pct(h, t), pct(bh, bt)
            bh2, bt2 = bench_b_by_p[P]
            b2 = pct(bh2, bt2)
            s = avg(by_p_ret.get(P))
            item = {
                'oos_dir_accuracy_pct': a,
                'bench_a_signal_day_pct': b,
                'bench_b_all_day_pct': b2,
                'excess_vs_a_pp': round(a - b, 2) if (a is not None and b is not None) else None,
                'excess_vs_b_pp': round(a - b2, 2) if (a is not None and b2 is not None) else None,
                'n': t, 'bench_a_n': bt, 'bench_b_n': bt2,
                # DM-144：收益维度拆出毛/净，与正确率维度分开看
                'avg_signed_return_pct': s,
            }
            if cost is not None:
                ns = avg([x - cost * 2 for x in by_p_ret.get(P, [])])
                item['avg_net_return_pct'] = ns
            out['by_period'][str(P)] = item
        for s, (h, t) in sorted(by_s.items(), key=lambda kv: -(kv[1][0] / kv[1][1] if kv[1][1] else 0)):
            out['by_strategy'][s] = {'dir_accuracy_pct': pct(h, t), 'n': t}
        for (s, P), (h, t) in sorted(by_ps.items(), key=lambda kv: -(kv[1][0] / kv[1][1] if kv[1][1] else 0)):
            if t >= 20:
                out['by_strategy_period'][f'{s}@{P}d'] = {'dir_accuracy_pct': pct(h, t), 'n': t}
        return out
