"""
趋势跟踪策略
包含：MACD金叉死叉、MA5/20金叉死叉、MACD零轴上金叉
"""
import numpy as np
from .base import Strategy, IndicatorData, cross_up, cross_down


class MACDCrossStrategy(Strategy):
    name = 'macd_cross'
    description = 'DIF上穿DEA金叉买入，下穿死叉卖出（成交量确认）'
    category = '趋势跟踪'
    color = '#3b82f6'
    params = {'fast': 12, 'slow': 26, 'signal': 9}
    weight = 0.8

    def evaluate(self, ind: IndicatorData, scan_start: int) -> list:
        signals = []
        start = max(20, scan_start)
        for i in range(start, ind.n):
            if cross_up(ind.dif, ind.dea, i):
                vol_ok = ind.volume[i] > np.mean(ind.volume[max(0, i - 5):i]) * 1.0
                if vol_ok:
                    signals.append({
                        'date': ind.dates[i], 'type': 'buy',
                        'indicator': 'MACD金叉', 'price': ind.close[i],
                        'strategy': 'macd_cross', 'color': '#3b82f6'
                    })
            elif cross_down(ind.dif, ind.dea, i):
                signals.append({
                    'date': ind.dates[i], 'type': 'sell',
                    'indicator': 'MACD死叉', 'price': ind.close[i],
                    'strategy': 'macd_cross', 'color': '#f97316'
                })
        return signals


class MACrossStrategy(Strategy):
    name = 'ma_cross'
    description = 'MA5上穿MA20买入，下穿卖出（成交量确认）'
    category = '趋势跟踪'
    color = '#f97316'
    params = {'fast_ma': 5, 'slow_ma': 20}
    weight = 0.85

    def evaluate(self, ind: IndicatorData, scan_start: int) -> list:
        signals = []
        start = max(20, scan_start)
        for i in range(start, ind.n):
            if cross_up(ind.ma5, ind.ma20, i):
                vol_ok = ind.volume[i] > np.mean(ind.volume[max(0, i - 5):i]) * 1.0
                if vol_ok:
                    signals.append({
                        'date': ind.dates[i], 'type': 'buy',
                        'indicator': 'MA5上穿MA20', 'price': ind.close[i],
                        'strategy': 'ma_cross', 'color': '#f97316'
                    })
            elif cross_down(ind.ma5, ind.ma20, i):
                signals.append({
                    'date': ind.dates[i], 'type': 'sell',
                    'indicator': 'MA5下穿MA20', 'price': ind.close[i],
                    'strategy': 'ma_cross', 'color': '#3b82f6'
                })
        return signals


class MACDAboveZeroCrossStrategy(Strategy):
    """MACD零轴上方金叉 - A股特色"""
    name = 'macd_above_zero_cross'
    description = 'MACD在零轴上方二次金叉，强势中继信号'
    category = 'A股特色'
    color = '#3b82f6'
    params = {}
    weight = 0.85

    def evaluate(self, ind: IndicatorData, scan_start: int) -> list:
        signals = []
        start = max(30, scan_start)
        for i in range(start, ind.n):
            if (np.isnan(ind.dif[i]) or np.isnan(ind.dea[i]) or
                    np.isnan(ind.dif[i - 1]) or np.isnan(ind.dea[i - 1])):
                continue
            # DIF在零轴上方金叉
            if ind.dif[i] > 0 and ind.dif[i] > ind.dea[i] and ind.dif[i - 1] <= ind.dea[i - 1]:
                vol_ma = np.mean(ind.volume[max(0, i - 5):i])
                if vol_ma > 0 and ind.volume[i] > vol_ma * 1.0:
                    signals.append({
                        'date': ind.dates[i], 'type': 'buy',
                        'indicator': 'MACD零轴上金叉', 'price': ind.close[i],
                        'strategy': 'macd_above_zero_cross', 'color': '#3b82f6'
                    })
            # 2026-10-09（待办 T-4）：补 sell 分支。原策略只发买信号，
            # `strategy_accuracy` 实测 sell.total=0，回测只能靠「持仓超 N 天」强制平仓，
            # 违背策略本意（转弱了却不提示离场）。
            # 卖出取「DIF 跌破零轴」——与买入的「零轴上金叉」对称（强势确立 → 强势终结），
            # 且刻意不用「DIF 下穿 DEA」，避免与 macd_cross 的死叉卖点重复发信号。
            elif ind.dif[i] < 0 and ind.dif[i - 1] >= 0:
                signals.append({
                    'date': ind.dates[i], 'type': 'sell',
                    'indicator': 'DIF跌破零轴', 'price': ind.close[i],
                    'strategy': 'macd_above_zero_cross', 'color': '#f97316'
                })
        return signals
