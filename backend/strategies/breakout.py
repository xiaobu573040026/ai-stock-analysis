"""
突破信号策略
包含：突破压力位、均线粘合突破
"""
import numpy as np
from .base import Strategy, IndicatorData


class BreakoutStrategy(Strategy):
    name = 'breakout'
    description = '放量突破20日高点买入，跌破20日低点卖出'
    category = '突破信号'
    color = '#ef4444'
    params = {'lookback': 20, 'volume_mult': 1.5}
    weight = 0.85

    def evaluate(self, ind: IndicatorData, scan_start: int) -> list:
        signals = []
        lb = self.params['lookback']
        vol_mult = self.params['volume_mult']
        start = max(lb, scan_start)
        for i in range(start, ind.n):
            high_lb = ind.high[i - lb:i].max()
            low_lb = ind.low[i - lb:i].min()
            vol_ma = ind.volume[i - lb:i].mean()
            if (ind.close[i] > high_lb and ind.close[i - 1] <= high_lb and
                    vol_ma > 0 and ind.volume[i] > vol_ma * vol_mult):
                signals.append({
                    'date': ind.dates[i], 'type': 'buy',
                    'indicator': f'突破{lb}日高点', 'price': ind.close[i],
                    'strategy': 'breakout', 'color': '#ef4444'
                })
            elif ind.close[i] < low_lb and ind.close[i - 1] >= low_lb:
                signals.append({
                    'date': ind.dates[i], 'type': 'sell',
                    'indicator': f'跌破{lb}日低点', 'price': ind.close[i],
                    'strategy': 'breakout', 'color': '#22c55e'
                })
        return signals


class MAConvergenceBreakStrategy(Strategy):
    """均线粘合突破"""
    name = 'ma_convergence_break'
    description = 'MA5/10/20粘合后放量向上突破，趋势启动'
    category = '突破信号'
    color = '#f59e0b'
    params = {'convergence_pct': 0.02, 'volume_mult': 1.3}
    weight = 0.8

    def evaluate(self, ind: IndicatorData, scan_start: int) -> list:
        signals = []
        conv_pct = self.params['convergence_pct']
        vol_mult = self.params['volume_mult']
        start = max(30, scan_start)
        for i in range(start, ind.n):
            if any(np.isnan(v) for v in [ind.ma5[i], ind.ma10[i], ind.ma20[i]]):
                continue
            ma_avg = (ind.ma5[i] + ind.ma10[i] + ind.ma20[i]) / 3
            if ma_avg <= 0:
                continue
            max_dev = max(abs(ind.ma5[i] - ma_avg), abs(ind.ma10[i] - ma_avg),
                         abs(ind.ma20[i] - ma_avg)) / ma_avg
            # 均线粘合后向上突破
            if max_dev < conv_pct and ind.ma5[i] > ind.ma10[i] > ind.ma20[i]:
                prev_avg = (ind.ma5[i - 1] + ind.ma10[i - 1] + ind.ma20[i - 1]) / 3
                if prev_avg > 0:
                    prev_dev = max(abs(ind.ma5[i - 1] - prev_avg),
                                   abs(ind.ma10[i - 1] - prev_avg),
                                   abs(ind.ma20[i - 1] - prev_avg)) / prev_avg
                    if prev_dev < conv_pct * 1.5:  # 之前是粘合状态
                        vol_ma = np.mean(ind.volume[max(0, i - 5):i])
                        if vol_ma > 0 and ind.volume[i] > vol_ma * vol_mult:
                            signals.append({
                                'date': ind.dates[i], 'type': 'buy',
                                'indicator': '均线粘合突破', 'price': ind.close[i],
                                'strategy': 'ma_convergence_break', 'color': '#f59e0b'
                            })
            # 2026-10-09（待办 T-4）：补 sell 分支（原策略只发买信号，sell.total=0）。
            # 离场逻辑：收盘价跌破 MA20 —— 均线粘合突破失败 / 趋势终结的自然判定，
            # 比「MA5 下穿 MA20」更早预警（不等均线自己走坏）。
            elif (not np.isnan(ind.ma20[i]) and not np.isnan(ind.ma20[i - 1])
                  and ind.close[i] < ind.ma20[i] and ind.close[i - 1] >= ind.ma20[i - 1]):
                signals.append({
                    'date': ind.dates[i], 'type': 'sell',
                    'indicator': '跌破MA20', 'price': ind.close[i],
                    'strategy': 'ma_convergence_break', 'color': '#3b82f6'
                })
        return signals
