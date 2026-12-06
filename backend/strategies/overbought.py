"""
超买超卖策略
包含：RSI超买超卖、布林带突破
"""
import numpy as np
from .base import Strategy, IndicatorData


class RSIOverboughtOversoldStrategy(Strategy):
    name = 'rsi_obos'
    description = 'RSI<30超卖买入，>70超买卖出（MACD确认+冷却期3日）'
    category = '超买超卖'
    color = '#06b6d4'
    params = {'period': 14, 'oversold': 30, 'overbought': 70}
    weight = 0.7

    def evaluate(self, ind: IndicatorData, scan_start: int) -> list:
        signals = []
        start = max(1, scan_start)
        last_rsi_signal = -20
        for i in range(start, ind.n):
            if np.isnan(ind.rsi[i]) or np.isnan(ind.rsi[i - 1]):
                continue
            if i - last_rsi_signal < 3:
                continue  # 3日冷却期
            if ind.rsi[i] < self.params['oversold'] and ind.rsi[i - 1] >= self.params['oversold']:
                # 趋势确认：MACD柱状图在回升
                if (not np.isnan(ind.macd_hist[i]) and not np.isnan(ind.macd_hist[i - 1]) and
                        ind.macd_hist[i] > ind.macd_hist[i - 1]):
                    signals.append({
                        'date': ind.dates[i], 'type': 'buy',
                        'indicator': f'RSI超卖({ind.rsi[i]:.0f})',
                        'price': ind.close[i],
                        'strategy': 'rsi_obos', 'color': '#06b6d4'
                    })
                    last_rsi_signal = i
            elif ind.rsi[i] > self.params['overbought'] and ind.rsi[i - 1] <= self.params['overbought']:
                if (not np.isnan(ind.macd_hist[i]) and not np.isnan(ind.macd_hist[i - 1]) and
                        ind.macd_hist[i] < ind.macd_hist[i - 1]):
                    signals.append({
                        'date': ind.dates[i], 'type': 'sell',
                        'indicator': f'RSI超买({ind.rsi[i]:.0f})',
                        'price': ind.close[i],
                        'strategy': 'rsi_obos', 'color': '#ef4444'
                    })
                    last_rsi_signal = i
        return signals


class BollingerBreakStrategy(Strategy):
    name = 'boll_break'
    description = '触及下轨买入，触及上轨卖出（成交量确认）'
    category = '超买超卖'
    color = '#22c55e'
    params = {'period': 20, 'std_dev': 2}
    weight = 0.75

    def evaluate(self, ind: IndicatorData, scan_start: int) -> list:
        signals = []
        start = max(20, scan_start)
        for i in range(start, ind.n):
            if np.isnan(ind.bb_upper[i]) or np.isnan(ind.bb_lower[i]):
                continue
            vol_ma = np.mean(ind.volume[max(0, i - 5):i])
            if ind.close[i] < ind.bb_lower[i] and ind.close[i - 1] >= ind.bb_lower[i - 1]:
                if vol_ma > 0 and ind.volume[i] > vol_ma * 1.0:
                    signals.append({
                        'date': ind.dates[i], 'type': 'buy',
                        'indicator': '触及布林下轨', 'price': ind.close[i],
                        'strategy': 'boll_break', 'color': '#22c55e'
                    })
            elif ind.close[i] > ind.bb_upper[i] and ind.close[i - 1] <= ind.bb_upper[i - 1]:
                signals.append({
                    'date': ind.dates[i], 'type': 'sell',
                    'indicator': '触及布林上轨', 'price': ind.close[i],
                    'strategy': 'boll_break', 'color': '#dc2626'
                })
        return signals
