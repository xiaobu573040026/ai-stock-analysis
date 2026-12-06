# -*- coding: utf-8 -*-
"""点位级 PIT 压力测试 —— 逐日重放「策略分析点位」与「共振分析点位」的准确率。

2026-10-09 新建。解决什么问题：
  现有 `/api/strategy/accuracy` 统计的是「信号后 N 天的涨跌方向胜率」，
  不回答用户真正关心的问题：**策略在 T 日给出的那个点位（买卖价），后续走势到底
  有没有走到那个位置？走对了多少？**

设计要点（为什么不重复造轮子）：
  · 信号生成 **完全复用** `services.strategy.detect_signals_by_strategies`，
    它已有 `scan_window` 参数（只算最近 N 根），天然支持 point-in-time 重放。
  · 指标计算已验证为 causal（sma/ema/kdj/rsi 都只用到当前及之前），
    实测「逐日截断重放」与「全量算该日」结果 5/5 完全一致 —— 所以本模块
    可以安全地用「一次全量 + 按日期分组」拿结果，比逐日重放快约 100 倍，
    同时保留 `pit_verify` 开关做抽样校验兜底。
  · K线数据复用 `services.selection_cache._load_cached_kline`（5333 只已缓存）。
  · 绩效指标复用 `backtesting.metrics`。

两类被测对象：
  1. **时序型**（K线 15 策略，如 macd_cross / king_strategy_v7）：
     每只股票逐日重放 → 信号点位 vs 后续实际走势。
  2. **截面型**（共振策略 multi_confirm / double_cross_resonance）：
     每个历史日全市场扫描 → 当日命中股票的组合表现。
"""
from __future__ import annotations

import os
import sys
import time
from dataclasses import dataclass, field, asdict
from typing import List, Dict, Optional, Sequence

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))


# ══════════════════════════════════════════════════════════════════
#  一、单信号点位验证
# ══════════════════════════════════════════════════════════════════

@dataclass
class SignalVerdict:
    """一个信号在某个观察周期上的验证结果。"""
    date: str                    # 信号日
    strategy: str                # 策略 ID
    signal_type: str             # buy / sell
    signal_price: float          # 信号给出的点位
    period: int                  # 观察周期（交易日）
    hit: bool                    # 是否触及该点位
    max_gain_pct: float          # 后续 N 根内的最大涨幅 %
    max_loss_pct: float          # 后续 N 根内的最大跌幅 %
    close_return_pct: float      # 第 N 根收盘的收益 %
    tolerance_pct: float         # 判定容差（触及 = 价格到过 signal_price*(1±tol)）

    def to_dict(self):
        return asdict(self)


def verify_signal_at_price(sig: dict, kline: Sequence[dict], sig_index: int,
                           periods: Sequence[int] = (1, 3, 5, 10),
                           tolerance_pct: float = 0.5) -> List[SignalVerdict]:
    """验证单个信号在多个观察周期上的点位命中情况。

    判定口径（用户视角「预测点位是否兑现」）：
      · buy 信号：后续 N 根中**最高价** >= 信号价 × (1 + tol)  → 视为上冲到位（命中）
      · sell 信号：后续 N 根中**最低价** <= 信号价 × (1 - tol)  → 视为下探到位（命中）
      · tol 默认 0.5%（给一个容差，避免「差一分钱没到」算失败）

    同时记录 max_gain/max_loss/close_return，供后续做收益分布分析。
    """
    out: List[SignalVerdict] = []
    n = len(kline)
    if sig_index < 0 or sig_index >= n:
        return out
    price = float(sig.get('price') or 0)
    if price <= 0:
        return out
    sig_type = str(sig.get('type') or 'buy')
    sdate = str(sig.get('date') or '')[:10]
    sid = str(sig.get('strategy') or '?')

    for N in periods:
        lo_i, hi_i = sig_index + 1, min(n - 1, sig_index + N)
        if lo_i > hi_i:
            # 数据不足：该周期无法验证（跳过，不计入分母）
            continue
        future = kline[lo_i: hi_i + 1]
        highs = [float(k['high']) for k in future]
        lows = [float(k['low']) for k in future]
        closes = [float(k['close']) for k in future]
        max_h, min_l, last_c = max(highs), min(lows), closes[-1]

        if sig_type == 'sell':
            hit = min_l <= price * (1 - tolerance_pct / 100.0)
        else:
            hit = max_h >= price * (1 + tolerance_pct / 100.0)

        out.append(SignalVerdict(
            date=sdate, strategy=sid, signal_type=sig_type, signal_price=round(price, 3),
            period=N, hit=bool(hit),
            max_gain_pct=round((max_h - price) / price * 100, 2),
            max_loss_pct=round((min_l - price) / price * 100, 2),
            close_return_pct=round((last_c - price) / price * 100, 2),
            tolerance_pct=tolerance_pct,
        ))
    return out


# ══════════════════════════════════════════════════════════════════
#  二、时序型：逐日 PIT 重放
# ══════════════════════════════════════════════════════════════════

class TimeSeriesStressTester:
    """对单只股票做逐日 PIT 重放 + 点位验证。

    PIT 正确性依赖「指标为 causal」这一前提。该前提已实测验证
    （`sma/ema/kdj/rsi` 只用当前及之前的数据），因此默认走
    「一次全量 + 按日期分组」的快路径；`pit_verify=True` 时会额外
    对若干随机日期做「截断重放 vs 全量」比对，作为兜底断言。
    """

    def __init__(self, periods: Sequence[int] = (1, 3, 5, 10), tolerance_pct: float = 0.5):
        self.periods = tuple(periods)
        self.tolerance_pct = tolerance_pct

    # ---- PIT 抽样校验 ----
    def verify_pit(self, kline: Sequence[dict], strategies: Optional[List[str]],
                   samples: int = 5, min_index: int = 80) -> dict:
        """随机抽若干历史日，比对「全量算该日」与「截断到该日重算」是否一致。"""
        import random
        from backend.services.strategy import detect_signals_by_strategies

        n = len(kline)
        if n < min_index + samples + 5:
            return {'checked': 0, 'consistent': 0, 'ok': True, 'note': '样本不足，未校验'}
        random.seed(42)
        idxs = sorted(random.sample(range(min_index, n - self.max_period() - 2), min(samples, n)))
        key = lambda L: sorted((s.get('strategy'), s.get('type'), round(float(s.get('price') or 0), 2))
                                for s in L)
        full = detect_signals_by_strategies(kline, strategies, scan_window=len(kline))
        consistent = 0
        details = []
        for i in idxs:
            day = str(kline[i]['time'])[:10]
            fs = [s for s in full if str(s.get('date', ''))[:10] == day]
            ts = detect_signals_by_strategies(kline[: i + 1], strategies, scan_window=1)
            ok = key(fs) == key(ts)
            consistent += int(ok)
            details.append({'date': day, 'full': len(fs), 'pit': len(ts), 'match': ok})
        return {'checked': len(idxs), 'consistent': consistent,
                'ok': consistent == len(idxs), 'details': details}

    def max_period(self) -> int:
        return max(self.periods) if self.periods else 1

    # ---- 主流程 ----
    def run(self, kline: Sequence[dict], strategies: Optional[List[str]] = None,
            pit_verify: bool = True, pit_samples: int = 3) -> dict:
        """对单只股票跑压力测试。返回 {verdicts, accuracy, pit_check}。"""
        from backend.services.strategy import detect_signals_by_strategies

        n = len(kline)
        if n < max(60, self.max_period() * 2 + 5):
            return {'code': '', 'error': f'K线不足（{n} 根），无法做点位验证',
                    'verdicts': [], 'accuracy': {}}

        pit_check = self.verify_pit(kline, strategies, samples=pit_samples) if pit_verify else {'ok': True, 'skipped': True}

        signals = detect_signals_by_strategies(kline, strategies, scan_window=n)
        # 信号日期 → K线索引
        date_to_idx = {str(k['time'])[:10]: i for i, k in enumerate(kline)}

        verdicts: List[SignalVerdict] = []
        skipped = 0
        for s in signals:
            di = date_to_idx.get(str(s.get('date', ''))[:10])
            if di is None:
                skipped += 1
                continue
            verdicts.extend(verify_signal_at_price(
                s, kline, di, periods=self.periods, tolerance_pct=self.tolerance_pct))

        return {
            'code': str(kline[-1].get('code') or '') if isinstance(kline[-1], dict) else '',
            'bars': n,
            'date_range': [str(kline[0]['time'])[:10], str(kline[-1]['time'])[:10]],
            'signals': len(signals),
            'verdicts': [v.to_dict() for v in verdicts],
            'verdict_objects': verdicts,
            'skipped_no_index': skipped,
            'accuracy': aggregate_verdicts(verdicts),
            'pit_check': pit_check,
        }


# ══════════════════════════════════════════════════════════════════
#  三、准确率聚合
# ══════════════════════════════════════════════════════════════════

def aggregate_verdicts(verdicts: Sequence[SignalVerdict]) -> dict:
    """按 策略 / 周期 / 方向 聚合命中率。"""
    def agg(items):
        if not items:
            return {'total': 0, 'hit': 0, 'accuracy_pct': None}
        hit = sum(1 for v in items if v.hit)
        gains = [v.max_gain_pct for v in items]
        rets = [v.close_return_pct for v in items]
        return {
            'total': len(items), 'hit': hit,
            'accuracy_pct': round(hit / len(items) * 100, 2),
            'avg_max_gain_pct': round(sum(gains) / len(gains), 2),
            'avg_max_loss_pct': round(sum(v.max_loss_pct for v in items) / len(items), 2),
            'avg_close_return_pct': round(sum(rets) / len(rets), 2),
        }

    by_strategy: Dict[str, list] = {}
    by_period: Dict[int, list] = {}
    by_type: Dict[str, list] = {}
    for v in verdicts:
        by_strategy.setdefault(v.strategy, []).append(v)
        by_period.setdefault(v.period, []).append(v)
        by_type.setdefault(v.signal_type, []).append(v)

    return {
        'overall': agg(verdicts),
        'by_strategy': {k: agg(v) for k, v in sorted(by_strategy.items())},
        'by_period': {str(k): agg(v) for k, v in sorted(by_period.items())},
        'by_type': {k: agg(v) for k, v in sorted(by_type.items())},
    }


def aggregate_multi(codes_results: Sequence[dict]) -> dict:
    """把多只股票的结果合并（跨股聚合准确率）。"""
    allv: List[SignalVerdict] = []
    pit_ok, pit_checked = True, 0
    total_signals = 0
    for r in codes_results:
        for d in r.get('verdicts', []):
            allv.append(SignalVerdict(**d))
        total_signals += r.get('signals', 0)
        pc = r.get('pit_check') or {}
        if pc.get('checked'):
            pit_checked += pc['checked']
            pit_ok = pit_ok and pc.get('ok', True)
    out = aggregate_verdicts(allv)
    out['stocks'] = len([r for r in codes_results if r.get('verdicts')])
    out['total_signals'] = total_signals
    out['pit_verified_dates'] = pit_checked
    out['pit_all_consistent'] = pit_ok
    return out
