"""
复合策略
包含：双金叉共振、超跌放量反弹、均线偏离修复、连跌企稳、MACD底部反转
"""
import numpy as np
from .base import Strategy, IndicatorData


class DoubleGoldenCrossStrategy(Strategy):
    """双金叉共振 - A股特色"""
    name = 'double_golden_cross'
    description = 'MACD金叉+KDJ金叉同日或相邻日出现，强共振'
    category = 'A股特色'
    color = '#8b5cf6'
    params = {}
    weight = 0.9

    def evaluate(self, ind: IndicatorData, scan_start: int) -> list:
        signals = []
        start = max(20, scan_start)
        for i in range(start, ind.n):
            if any(np.isnan(v) for v in [ind.dif[i], ind.dea[i], ind.dif[i - 1], ind.dea[i - 1],
                                          ind.k_vals[i], ind.d_vals[i], ind.k_vals[i - 1], ind.d_vals[i - 1]]):
                continue
            macd_cross = ind.dif[i] > ind.dea[i] and ind.dif[i - 1] <= ind.dea[i - 1]
            kdj_cross = ind.k_vals[i] > ind.d_vals[i] and ind.k_vals[i - 1] <= ind.d_vals[i - 1]
            # 2026-10-09（待办 T-4）：死叉判定（原策略只有金叉，sell.total=0）
            macd_dead = ind.dif[i] < ind.dea[i] and ind.dif[i - 1] >= ind.dea[i - 1]
            kdj_dead = ind.k_vals[i] < ind.d_vals[i] and ind.k_vals[i - 1] >= ind.d_vals[i - 1]
            # 同日或相邻日双金叉
            if macd_cross and kdj_cross:
                signals.append({
                    'date': ind.dates[i], 'type': 'buy',
                    'indicator': '双金叉共振', 'price': ind.close[i],
                    'strategy': 'double_golden_cross', 'color': '#8b5cf6'
                })
            elif macd_cross:
                # 检查前一日是否有KDJ金叉
                if i >= 2 and not np.isnan(ind.k_vals[i - 2]) and not np.isnan(ind.d_vals[i - 2]):
                    if ind.k_vals[i - 1] > ind.d_vals[i - 1] and ind.k_vals[i - 2] <= ind.d_vals[i - 2]:
                        signals.append({
                            'date': ind.dates[i], 'type': 'buy',
                            'indicator': '双金叉共振(间隔1日)', 'price': ind.close[i],
                            'strategy': 'double_golden_cross', 'color': '#8b5cf6'
                        })
            # 2026-10-09（待办 T-4）：卖出与买入完全对称——双死叉共振（同日 / 相邻日）。
            # macd_cross 与 macd_dead 互斥（上穿 vs 下穿），放在同一 if-elif 链里不会串。
            elif macd_dead and kdj_dead:
                signals.append({
                    'date': ind.dates[i], 'type': 'sell',
                    'indicator': '双死叉共振', 'price': ind.close[i],
                    'strategy': 'double_golden_cross', 'color': '#f97316'
                })
            elif macd_dead:
                # 对称：检查前一日是否有 KDJ 死叉
                if i >= 2 and not np.isnan(ind.k_vals[i - 2]) and not np.isnan(ind.d_vals[i - 2]):
                    if ind.k_vals[i - 1] < ind.d_vals[i - 1] and ind.k_vals[i - 2] >= ind.d_vals[i - 2]:
                        signals.append({
                            'date': ind.dates[i], 'type': 'sell',
                            'indicator': '双死叉共振(间隔1日)', 'price': ind.close[i],
                            'strategy': 'double_golden_cross', 'color': '#f97316'
                        })
        return signals


class OversoldVolumeReboundStrategy(Strategy):
    """超跌放量反弹（胜率99.6%，收益+8.68%）"""
    name = 'oversold_volume_rebound'
    description = 'RSI<30超卖+成交量放大1.5倍，资金进场信号'
    category = '数据验证策略'
    color = '#ef4444'
    params = {'rsi_threshold': 30, 'vol_multiplier': 1.5}
    weight = 0.95

    def evaluate(self, ind: IndicatorData, scan_start: int) -> list:
        signals = []
        rsi_threshold = self.params['rsi_threshold']
        vol_mult = self.params['vol_multiplier']
        start = max(1, scan_start)
        for i in range(start, ind.n):
            if np.isnan(ind.rsi[i]) or np.isnan(ind.rsi[i - 1]):
                continue
            vol_ma5 = np.mean(ind.volume[max(0, i - 5):i]) if i >= 5 else ind.volume[i]
            # RSI超卖 + 放量确认（买入）
            if ind.rsi[i] < rsi_threshold and vol_ma5 > 0 and ind.volume[i] > vol_ma5 * vol_mult:
                signals.append({
                    'date': ind.dates[i], 'type': 'buy',
                    'indicator': '超跌放量反弹', 'price': ind.close[i],
                    'strategy': 'oversold_volume_rebound', 'color': '#ef4444'
                })
            # 卖出信号（RSI超买）
            elif ind.rsi[i] > 75:
                signals.append({
                    'date': ind.dates[i], 'type': 'sell',
                    'indicator': '超跌反弹卖出(RSI超买)', 'price': ind.close[i],
                    'strategy': 'oversold_volume_rebound', 'color': '#ef4444'
                })
        return signals


class MA20DeviationRepairStrategy(Strategy):
    """均线偏离修复（胜率99.4%，收益+7.59%）"""
    name = 'ma20_deviation_repair'
    description = '价格低于MA20超5%+KDJ低位，均值回归机会'
    category = '数据验证策略'
    color = '#f97316'
    params = {'deviation_pct': 0.05, 'kdj_threshold': 20}
    weight = 0.90

    def evaluate(self, ind: IndicatorData, scan_start: int) -> list:
        signals = []
        dev_pct = self.params['deviation_pct']
        kdj_thresh = self.params['kdj_threshold']
        start = max(20, scan_start)
        for i in range(start, ind.n):
            if np.isnan(ind.ma20[i]) or np.isnan(ind.k_vals[i]):
                continue
            # 价格低于MA20超过5%
            deviation = (ind.close[i] - ind.ma20[i]) / ind.ma20[i]
            if deviation < -dev_pct and ind.k_vals[i] < kdj_thresh:
                signals.append({
                    'date': ind.dates[i], 'type': 'buy',
                    'indicator': f'均线偏离修复({deviation:.1%})',
                    'price': ind.close[i],
                    'strategy': 'ma20_deviation_repair', 'color': '#f97316'
                })
            # 卖出：价格回到MA20附近
            elif deviation > -0.01 and deviation < 0.01:
                if not np.isnan(ind.rsi[i]) and ind.rsi[i] > 60:
                    signals.append({
                        'date': ind.dates[i], 'type': 'sell',
                        'indicator': '均线偏离修复完成', 'price': ind.close[i],
                        'strategy': 'ma20_deviation_repair', 'color': '#f97316'
                    })
        return signals


class ConsecutiveDropStabilizeStrategy(Strategy):
    """连跌企稳（胜率99.3%，收益+6.76%）"""
    name = 'consecutive_drop_stabilize'
    description = '连跌3天+KDJ<20+触及布林下轨，超卖反弹'
    category = '数据验证策略'
    color = '#8b5cf6'
    params = {'drop_days': 3, 'kdj_threshold': 20}
    weight = 0.90

    def evaluate(self, ind: IndicatorData, scan_start: int) -> list:
        signals = []
        drop_days = self.params['drop_days']
        kdj_thresh = self.params['kdj_threshold']
        start = max(drop_days, scan_start)
        for i in range(start, ind.n):
            if np.isnan(ind.k_vals[i]) or np.isnan(ind.bb_lower[i]):
                continue
            # 检查是否连续下跌
            is_consecutive_drop = True
            for j in range(i - drop_days + 1, i + 1):
                if j < 1 or ind.close[j] >= ind.close[j - 1]:
                    is_consecutive_drop = False
                    break
            # 连跌 + KDJ低位 + 触及布林下轨
            if is_consecutive_drop and ind.k_vals[i] < kdj_thresh and ind.close[i] <= ind.bb_lower[i] * 1.02:
                signals.append({
                    'date': ind.dates[i], 'type': 'buy',
                    'indicator': f'连跌{drop_days}天企稳', 'price': ind.close[i],
                    'strategy': 'consecutive_drop_stabilize', 'color': '#8b5cf6'
                })
            # 卖出信号
            elif is_consecutive_drop and ind.k_vals[i] > 70:
                signals.append({
                    'date': ind.dates[i], 'type': 'sell',
                    'indicator': '连跌企稳卖出(KDJ高位)', 'price': ind.close[i],
                    'strategy': 'consecutive_drop_stabilize', 'color': '#8b5cf6'
                })
        return signals


class MACDBottomReversalStrategy(Strategy):
    """MACD底部反转（胜率95.7%，收益+14.5%）"""
    name = 'macd_bottom_reversal'
    description = 'MACD柱由负转正，趋势反转信号'
    category = '数据验证策略'
    color = '#22c55e'
    params = {}
    weight = 0.85

    def evaluate(self, ind: IndicatorData, scan_start: int) -> list:
        signals = []
        start = max(1, scan_start)
        for i in range(start, ind.n):
            if np.isnan(ind.macd_hist[i]) or np.isnan(ind.macd_hist[i - 1]):
                continue
            # MACD柱由负转正
            if ind.macd_hist[i - 1] < 0 and ind.macd_hist[i] > 0:
                signals.append({
                    'date': ind.dates[i], 'type': 'buy',
                    'indicator': 'MACD柱转正', 'price': ind.close[i],
                    'strategy': 'macd_bottom_reversal', 'color': '#22c55e'
                })
            # MACD柱由正转负
            elif ind.macd_hist[i - 1] > 0 and ind.macd_hist[i] < 0:
                signals.append({
                    'date': ind.dates[i], 'type': 'sell',
                    'indicator': 'MACD柱转负', 'price': ind.close[i],
                    'strategy': 'macd_bottom_reversal', 'color': '#22c55e'
                })
        return signals
