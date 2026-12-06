"""
背离信号策略
包含：MACD背离、RSI背离
"""
import numpy as np
from .base import Strategy, IndicatorData


class MACDDivergenceStrategy(Strategy):
    name = 'macd_divergence'
    description = '价格创新低但MACD没创新低为底背离，反之顶背离'
    category = '背离信号'
    color = '#ec4899'
    params = {'threshold': 0.05}
    weight = 0.9

    def evaluate(self, ind: IndicatorData, scan_start: int) -> list:
        signals = []
        threshold = self.params['threshold']
        start = max(20, scan_start)
        for i in range(start, ind.n):
            if np.isnan(ind.macd_hist[i]) or np.isnan(ind.macd_hist[i - 10]):
                continue
            if (ind.close[i] < ind.close[i - 10] * (1 - threshold) and
                    ind.macd_hist[i] > ind.macd_hist[i - 10] * 0.8):
                signals.append({
                    'date': ind.dates[i], 'type': 'buy',
                    'indicator': 'MACD底背离', 'price': ind.close[i],
                    'strategy': 'macd_divergence', 'color': '#ec4899'
                })
            elif (ind.close[i] > ind.close[i - 10] * (1 + threshold) and
                  ind.macd_hist[i] < ind.macd_hist[i - 10] * 0.8):
                signals.append({
                    'date': ind.dates[i], 'type': 'sell',
                    'indicator': 'MACD顶背离', 'price': ind.close[i],
                    'strategy': 'macd_divergence', 'color': '#14b8a6'
                })
        return signals


class RSIDivergenceStrategy(Strategy):
    name = 'rsi_divergence'
    description = '价格创新低但RSI没创新低为底背离，反之顶背离'
    category = '背离信号'
    color = '#14b8a6'
    params = {'threshold': 0.05}
    weight = 0.85

    def evaluate(self, ind: IndicatorData, scan_start: int) -> list:
        signals = []
        threshold = self.params['threshold']
        start = max(20, scan_start)
        for i in range(start, ind.n):
            if np.isnan(ind.rsi[i]) or np.isnan(ind.rsi[i - 10]):
                continue
            if (ind.close[i] < ind.close[i - 10] * (1 - threshold) and
                    ind.rsi[i] > ind.rsi[i - 10] * 0.95):
                signals.append({
                    'date': ind.dates[i], 'type': 'buy',
                    'indicator': 'RSI底背离', 'price': ind.close[i],
                    'strategy': 'rsi_divergence', 'color': '#14b8a6'
                })
            elif (ind.close[i] > ind.close[i - 10] * (1 + threshold) and
                  ind.rsi[i] < ind.rsi[i - 10] * 1.05):
                signals.append({
                    'date': ind.dates[i], 'type': 'sell',
                    'indicator': 'RSI顶背离', 'price': ind.close[i],
                    'strategy': 'rsi_divergence', 'color': '#ec4899'
                })
        return signals
