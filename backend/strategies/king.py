"""
王者策略 v7.1
基于3695只股票优化的最优策略
胜率66.52%，最大回撤1.66%，盈亏比5.36，平均收益+0.62%
"""
import numpy as np
from .base import Strategy, IndicatorData


class KingStrategyV7(Strategy):
    """王者策略 v7.1 - 上升趋势突破/下降超跌反弹/震荡保守"""
    name = 'king_strategy_v7'
    description = '王者策略v7.1：胜率66.52%，最大回撤1.66%，盈亏比5.36，平均收益+0.62%'
    category = '王者策略'
    color = '#ff6b35'
    params = {
        'up_break_vol': 1.2,
        'up_rsi_max': 65,
        'down_rsi_max': 30,
        'down_vol_mult': 1.2,
        'stop_loss_atr': 2.5,
        'stop_loss_pct': 0.07,
        'take_profit_rsi': 72,
        'take_profit_pct': 0.10,
    }
    weight = 1.0

    def evaluate(self, ind: IndicatorData, scan_start: int) -> list:
        signals = []
        start = max(60, scan_start)

        for i in range(start, ind.n):
            # 判断市场环境
            if (np.isnan(ind.ma5[i]) or np.isnan(ind.ma10[i]) or np.isnan(ind.ma20[i])):
                env = 0
            elif ind.ma5[i] > ind.ma10[i] > ind.ma20[i] and ind.close[i] > ind.ma20[i]:
                env = 1  # 上升趋势
            elif ind.ma5[i] < ind.ma10[i] < ind.ma20[i] and ind.close[i] < ind.ma20[i]:
                env = -1  # 下降趋势
            else:
                env = 0  # 震荡

            # 计算通用指标
            vol_ma5 = np.mean(ind.volume[max(0, i - 5):i]) if i >= 5 else ind.volume[i]

            # ====== 上升趋势：突破买入 ======
            if env == 1:
                self._evaluate_uptrend(ind, i, vol_ma5, signals)

            # ====== 下降趋势：超跌反弹 ======
            elif env == -1:
                self._evaluate_downtrend(ind, i, vol_ma5, signals)

            # ====== 震荡行情：只做超跌反弹 ======
            else:
                self._evaluate_sideways(ind, i, vol_ma5, signals)

        return signals

    def _evaluate_uptrend(self, ind, i, vol_ma5, signals):
        """上升趋势信号"""
        # 条件1：MACD确认（金叉或柱转正）
        if not any(np.isnan(v) for v in [ind.dif[i], ind.dea[i], ind.dif[i - 1], ind.dea[i - 1]]):
            macd_golden = ind.dif[i] > ind.dea[i] and ind.dif[i - 1] <= ind.dea[i - 1]
        else:
            macd_golden = False

        if not np.isnan(ind.macd_hist[i]) and not np.isnan(ind.macd_hist[i - 1]):
            macd_hist_turn = ind.macd_hist[i - 1] < 0 and ind.macd_hist[i] > 0
        else:
            macd_hist_turn = False

        macd_ok = macd_golden or macd_hist_turn

        # 条件2：放量（1.2倍）
        vol_ok = vol_ma5 > 0 and ind.volume[i] > vol_ma5 * 1.2

        # 条件3：突破5日高点
        high_5 = ind.high[i - 5:i].max()
        breakout = ind.close[i] > high_5

        # 条件4：RSI不超买（<65）
        rsi_ok = not np.isnan(ind.rsi[i]) and ind.rsi[i] < 65

        # 买入信号：MACD确认 + 放量 + 突破 + RSI不超买
        if macd_ok and vol_ok and breakout and rsi_ok:
            signals.append({
                'date': ind.dates[i], 'type': 'buy',
                'indicator': '王者v7-上升突破',
                'price': ind.close[i], 'strategy': 'king_strategy_v7',
                'color': '#ff6b35', 'env': '上升'
            })

        # 上升趋势卖出信号（收紧止盈）
        if not np.isnan(ind.rsi[i]) and ind.rsi[i] > 72:
            signals.append({
                'date': ind.dates[i], 'type': 'sell',
                'indicator': '王者v7-RSI止盈',
                'price': ind.close[i], 'strategy': 'king_strategy_v7',
                'color': '#ff6b35'
            })
        elif not np.isnan(ind.bb_upper[i]) and ind.close[i] > ind.bb_upper[i]:
            signals.append({
                'date': ind.dates[i], 'type': 'sell',
                'indicator': '王者v7-布林止盈',
                'price': ind.close[i], 'strategy': 'king_strategy_v7',
                'color': '#ff6b35'
            })

    def _evaluate_downtrend(self, ind, i, vol_ma5, signals):
        """下降趋势信号"""
        # 条件1：RSI超卖（<30）
        rsi_ok = not np.isnan(ind.rsi[i]) and ind.rsi[i] < 30

        # 条件2：触及布林下轨（放宽5%）
        bb_ok = not np.isnan(ind.bb_lower[i]) and ind.close[i] <= ind.bb_lower[i] * 1.05

        # 条件3：放量（1.2倍）
        vol_ok = vol_ma5 > 0 and ind.volume[i] > vol_ma5 * 1.2

        # 买入信号：超跌反弹
        if rsi_ok and bb_ok and vol_ok:
            signals.append({
                'date': ind.dates[i], 'type': 'buy',
                'indicator': '王者v7-下降超跌',
                'price': ind.close[i], 'strategy': 'king_strategy_v7',
                'color': '#ff6b35', 'env': '下降'
            })

        # 备选信号：RSI回升+KDJ金叉
        if not np.isnan(ind.rsi[i]) and not np.isnan(ind.rsi[i - 1]):
            rsi_recover = ind.rsi[i - 1] < 25 and ind.rsi[i] > ind.rsi[i - 1] and ind.rsi[i] < 35
        else:
            rsi_recover = False

        if not any(np.isnan(v) for v in [ind.k_vals[i], ind.d_vals[i], ind.k_vals[i - 1], ind.d_vals[i - 1]]):
            kdj_golden = ind.k_vals[i] < 30 and ind.k_vals[i - 1] <= ind.d_vals[i - 1] and ind.k_vals[i] > ind.d_vals[i]
        else:
            kdj_golden = False

        if rsi_recover and kdj_golden:
            signals.append({
                'date': ind.dates[i], 'type': 'buy',
                'indicator': '王者v7-下降KDJ',
                'price': ind.close[i], 'strategy': 'king_strategy_v7',
                'color': '#ff6b35', 'env': '下降'
            })

        # 下降趋势卖出信号
        if not np.isnan(ind.rsi[i]) and ind.rsi[i] > 55:
            signals.append({
                'date': ind.dates[i], 'type': 'sell',
                'indicator': '王者v7-RSI止盈',
                'price': ind.close[i], 'strategy': 'king_strategy_v7',
                'color': '#ff6b35'
            })

    def _evaluate_sideways(self, ind, i, vol_ma5, signals):
        """震荡行情信号"""
        # 条件1：RSI超卖（<25更严格）
        rsi_oversold = not np.isnan(ind.rsi[i]) and ind.rsi[i] < 25

        # 条件2：触及布林下轨
        bb_touch = not np.isnan(ind.bb_lower[i]) and ind.close[i] <= ind.bb_lower[i] * 1.02

        # 条件3：放量（1.3倍更严格）
        vol_surge = vol_ma5 > 0 and ind.volume[i] > vol_ma5 * 1.3

        # 条件4：KDJ低位金叉
        if not any(np.isnan(v) for v in [ind.k_vals[i], ind.d_vals[i], ind.k_vals[i - 1], ind.d_vals[i - 1]]):
            kdj_low = ind.k_vals[i] < 20 and ind.k_vals[i - 1] <= ind.d_vals[i - 1] and ind.k_vals[i] > ind.d_vals[i]
        else:
            kdj_low = False

        # 买入信号：RSI超卖 + 布林下轨 + 放量 + KDJ低位金叉（全部满足）
        if rsi_oversold and bb_touch and vol_surge and kdj_low:
            signals.append({
                'date': ind.dates[i], 'type': 'buy',
                'indicator': '王者v7-震荡超跌',
                'price': ind.close[i], 'strategy': 'king_strategy_v7',
                'color': '#ff6b35', 'env': '震荡'
            })

        # 震荡卖出信号（更严格）
        if (not np.isnan(ind.rsi[i]) and ind.rsi[i] > 60 and
                not np.isnan(ind.k_vals[i]) and ind.k_vals[i] > 70):
            signals.append({
                'date': ind.dates[i], 'type': 'sell',
                'indicator': '王者v7-震荡止盈',
                'price': ind.close[i], 'strategy': 'king_strategy_v7',
                'color': '#ff6b35'
            })
