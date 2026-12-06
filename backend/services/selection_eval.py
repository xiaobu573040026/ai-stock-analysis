# -*- coding: utf-8 -*-
"""选股策略历史有效性（自动生成，勿手改）。

来源：`_audit/eval_selection_strategies.py`（DM-872）
口径：100 只股票 × 1200 根日线 × 持有 20 日；基准 = 同一交易日、同一批样本股票的均值；
      超额 = 触发组均值 − 全体均值；按股票聚合做单样本 t（n = 股票数）；
      `tier` 判定：t >= 2 且安慰剂 z >= 1.5 → positive；t <= -2 → negative；其余 neutral；
      该策略在所有样本上从未触发 → no_signal（当日线窗口内无信号，不代表策略本身坏）。

重新生成：
    python _audit/eval_selection_strategies.py 100 1200 20
    python _audit/gen_selection_eval_const.py

⚠ 这是**单策略独立触发**的统计，不含多策略共振，也不含择时；
  用它做 UI 提示（提醒用户该信号历史上不具备超额），不要用它自动删策略。
"""

EVAL_ASOF = '2026-12-06'
EVAL_SOURCE = 'eval_selection_strategies.py 100x1200x20 (DM-872)'

# sid -> {n, med, t, z, tier}
SELECTION_EVAL = {
    'boll_lower_bounce': {'n': 1132, 'med': -0.72, 't': -1.53, 'z': 0.47, 'tier': 'neutral'},
    'bottom_volume': {'n': 4086, 'med': -1.33, 't': -4.89, 'z': 0.31, 'tier': 'negative'},
    'breakout_high': {'n': 3598, 'med': -3.75, 't': -10.77, 'z': -2.18, 'tier': 'negative'},
    'breakout_pullback': {'n': 1075, 'med': -2.01, 't': -4.6, 'z': 0.23, 'tier': 'negative'},
    'chan_buy_select': {'n': 0, 'med': 0.0, 't': 0.0, 'z': 0.0, 'tier': 'no_signal'},
    'consecutive_drop_select': {'n': 3552, 'med': -0.58, 't': -0.78, 'z': 1.07, 'tier': 'neutral'},
    'convergence_break': {'n': 10301, 'med': -1.45, 't': -6.72, 'z': -0.22, 'tier': 'negative'},
    'doji_at_support': {'n': 2097, 'med': -1.1, 't': -4.29, 'z': 0.35, 'tier': 'negative'},
    'double_bottom': {'n': 4644, 'med': -2.45, 't': -7.39, 'z': -1.19, 'tier': 'negative'},
    'double_cross_resonance': {'n': 836, 'med': -1.64, 't': -2.58, 'z': -0.67, 'tier': 'negative'},
    'head_shoulders': {'n': 1321, 'med': -1.83, 't': -3.1, 'z': -0.35, 'tier': 'negative'},
    'high_roe_growth': {'n': 0, 'med': 0.0, 't': 0.0, 'z': 0.0, 'tier': 'no_signal'},
    'high_tight_flag': {'n': 224, 'med': -5.06, 't': -3.58, 'z': -4.59, 'tier': 'negative'},
    'kdj_oversold': {'n': 2470, 'med': -0.87, 't': -3.05, 'z': 1.02, 'tier': 'negative'},
    'king_select': {'n': 35, 'med': -4.57, 't': -1.91, 'z': -1.16, 'tier': 'neutral'},
    'limitdown_reversal': {'n': 75, 'med': -7.65, 't': -3.81, 'z': -3.86, 'tier': 'negative'},
    'limitup_shakeout': {'n': 2957, 'med': -3.34, 't': -6.95, 'z': -0.26, 'tier': 'negative'},
    'low_golden_cross': {'n': 1225, 'med': -1.24, 't': -1.88, 'z': 0.96, 'tier': 'neutral'},
    'low_pe_value': {'n': 0, 'med': 0.0, 't': 0.0, 'z': 0.0, 'tier': 'no_signal'},
    'ma20_deviation_select': {'n': 12528, 'med': -0.97, 't': -3.56, 'z': 1.15, 'tier': 'negative'},
    'ma_bull_align': {'n': 2673, 'med': -2.29, 't': -8.78, 'z': -0.38, 'tier': 'negative'},
    'ma_pullback': {'n': 1638, 'med': -1.65, 't': -5.49, 'z': -0.17, 'tier': 'negative'},
    'ma_volume_break': {'n': 2551, 'med': -3.83, 't': -10.07, 'z': -2.3, 'tier': 'negative'},
    'macd_hist_turn': {'n': 2553, 'med': -1.94, 't': -8.09, 'z': -0.19, 'tier': 'negative'},
    'macd_reversal_select': {'n': 4125, 'med': -1.65, 't': -9.11, 'z': -0.06, 'tier': 'negative'},
    'morning_star_bottom': {'n': 1435, 'med': -1.54, 't': -4.89, 'z': 0.3, 'tier': 'negative'},
    'multi_confirm': {'n': 12356, 'med': -1.48, 't': -8.03, 'z': 0.0, 'tier': 'negative'},
    'oversold_volume_rebound_select': {'n': 753, 'med': 1.06, 't': 4.89, 'z': 4.0, 'tier': 'positive'},
    'platform_break': {'n': 818, 'med': -1.58, 't': -1.85, 'z': -0.28, 'tier': 'neutral'},
    'price_channel_break': {'n': 375, 'med': -3.86, 't': -2.51, 'z': -0.4, 'tier': 'negative'},
    'profit_growth': {'n': 0, 'med': 0.0, 't': 0.0, 'z': 0.0, 'tier': 'no_signal'},
    'profit_positive': {'n': 0, 'med': 0.0, 't': 0.0, 'z': 0.0, 'tier': 'no_signal'},
    'revenue_growth': {'n': 0, 'med': 0.0, 't': 0.0, 'z': 0.0, 'tier': 'no_signal'},
    'roe_high': {'n': 0, 'med': 0.0, 't': 0.0, 'z': 0.0, 'tier': 'no_signal'},
    'rps_breakout': {'n': 1291, 'med': -4.62, 't': -4.14, 'z': -1.81, 'tier': 'negative'},
    'rsi_bounce': {'n': 1919, 'med': -0.31, 't': 1.83, 'z': 1.65, 'tier': 'neutral'},
    'rsi_divergence_select': {'n': 4175, 'med': -1.04, 't': -1.11, 'z': 0.73, 'tier': 'neutral'},
    'smart_money_flow': {'n': 9777, 'med': -1.46, 't': -7.1, 'z': -0.08, 'tier': 'negative'},
    'strong_stock_pullback': {'n': 250, 'med': -1.69, 't': -0.17, 'z': 0.34, 'tier': 'neutral'},
    'trend_strength': {'n': 13433, 'med': -2.39, 't': -13.98, 'z': -1.02, 'tier': 'negative'},
    'turtle_break': {'n': 5509, 'med': -3.65, 't': -11.96, 'z': -1.94, 'tier': 'negative'},
    'vol_shrink_pullback': {'n': 3500, 'med': -1.72, 't': -6.42, 'z': -0.48, 'tier': 'negative'},
    'vol_squeeze_break': {'n': 200, 'med': -2.38, 't': -2.07, 'z': -0.35, 'tier': 'negative'},
}

TIER_LABELS = {
    'positive': '历史正向',
    'negative': '历史负向',
    'neutral': '无显著差异',
    'no_signal': '样本内无信号',
}


def ev(sid):
    """取某策略的实证记录（无记录返回 None）。"""
    return SELECTION_EVAL.get(sid)


def tier(sid):
    """取某策略的实证分级（无记录返回空串，便于直接渲染）。"""
    r = SELECTION_EVAL.get(sid)
    return r['tier'] if r else ''
