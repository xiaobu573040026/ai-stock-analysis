"""
策略配置和信号检测模块 v8.0
重构为类化架构，使用 backend.strategies 包
保持完全向后兼容：所有原有导出名称不变
"""
import sys
import os
import logging

import numpy as np

log = logging.getLogger('stock-app')

PARENT_DIR = os.path.join(os.path.dirname(__file__), '..', '..')

# ============================================================
# 从类化策略引擎导入注册中心
# ============================================================
from ..strategies.registry import default_registry as _registry

# ============================================================
# 向后兼容：导出原 STRATEGIES dict（从注册中心自动生成）
# ============================================================
STRATEGIES = _registry.to_strategies_dict()


def get_strategies():
    return STRATEGIES


def get_strategy_categories():
    categories = {}
    for sid, s in STRATEGIES.items():
        cat = s['category']
        if cat not in categories:
            categories[cat] = []
        categories[cat].append({
            'id': s['id'], 'name': s['name'], 'enabled': s['enabled'],
            'description': s['description'], 'params': s['params'], 'color': s['color'],
            # T62：建议停用标记透传（前端角标/灰显用）
            'recommended_disabled': s.get('recommended_disabled', False),
            'disabled_reason': s.get('disabled_reason'),
        })
    return categories


# ============================================================
# 指标计算（保留原接口，内部委托给 base 模块）
# ============================================================
from ..strategies.base import sma as _sma, ema as _ema, kdj as _kdj, rsi as _rsi, boll as _boll

# 向后兼容：保留原有私有函数名（供外部可能直接调用的场景）
_sma = _sma
_ema = _ema
_kdj = _kdj
_rsi = _rsi
_boll = _boll


# ============================================================
# 信号检测（核心重构：15个策略委托注册中心，4个遗留策略保留内联）
# ============================================================

def detect_signals_by_strategies(kline_data, enabled_strategies=None, scan_window=None):
    """
    检测信号。scan_window: 只检测最近 N 根K线的信号（性能优化，历史信号不返回）；None=全量

    重构说明：
    - 15个注册策略委托给类化注册中心
    - 4个遗留策略（ma_arrange, morning_star, evening_star, triple_confirm）
      保留内联逻辑（未纳入STRATEGIES dict，无对应类）
    """
    if not kline_data or len(kline_data) < 30:
        return []

    if enabled_strategies is None:
        enabled_strategies = [sid for sid, s in STRATEGIES.items() if s['enabled']]

    # ── 分离：注册中心管理的策略 vs 遗留内联策略 ──
    registry_names = set(_registry.names())
    legacy_ids = {'ma_arrange', 'morning_star', 'evening_star', 'triple_confirm'}
    reg_strategies = [sid for sid in enabled_strategies if sid in registry_names]
    leg_strategies = [sid for sid in enabled_strategies if sid in legacy_ids]

    signals = []

    # ── 第一部分：注册中心策略（类化执行）──
    if reg_strategies:
        reg_signals = _registry.evaluate(kline_data, reg_strategies, scan_window)
        signals.extend(reg_signals)

    # ── 第二部分：遗留策略（内联逻辑保持不变）──
    if leg_strategies:
        close = np.array([k['close'] for k in kline_data], dtype=np.float64)
        high = np.array([k['high'] for k in kline_data], dtype=np.float64)
        low = np.array([k['low'] for k in kline_data], dtype=np.float64)
        open_prices = np.array([k['open'] for k in kline_data], dtype=np.float64)
        volume = np.array([k['volume'] for k in kline_data], dtype=np.float64)
        dates = [k['time'] for k in kline_data]
        n = len(close)
        _scan_start = max(60, n - scan_window) if scan_window else 60

        # 预计算指标（遗留策略需要）
        ma5 = _sma(close, 5); ma10 = _sma(close, 10); ma20 = _sma(close, 20)
        ma60 = _sma(close, 60) if n >= 60 else np.full(n, np.nan)
        ema12 = _ema(close, 12); ema26 = _ema(close, 26)
        dif = ema12 - ema26; dea = _ema(dif, 9); macd_hist = (dif - dea) * 2
        k_vals, d_vals = _kdj(high, low, close, 9, 3)
        rsi = _rsi(close, 14)

        def _cross_up(fast, slow, i):
            return (not np.isnan(fast[i]) and not np.isnan(slow[i]) and
                    not np.isnan(fast[i-1]) and not np.isnan(slow[i-1]) and
                    fast[i] > slow[i] and fast[i-1] <= slow[i-1])

        def _cross_down(fast, slow, i):
            return (not np.isnan(fast[i]) and not np.isnan(slow[i]) and
                    not np.isnan(fast[i-1]) and not np.isnan(slow[i-1]) and
                    fast[i] < slow[i] and fast[i-1] >= slow[i-1])

        # ── 均线排列 ──
        if 'ma_arrange' in leg_strategies:
            for i in range(max(60, _scan_start), n):
                if any(np.isnan(v) for v in [ma5[i], ma10[i], ma20[i], ma60[i]]): continue
                if ma5[i] > ma10[i] > ma20[i] > ma60[i]:
                    if not (ma5[i-1] > ma10[i-1] > ma20[i-1] > ma60[i-1]):
                        signals.append({'date': dates[i], 'type': 'buy', 'indicator': '均线多头排列', 'price': close[i], 'strategy': 'ma_arrange', 'color': '#f59e0b'})
                elif ma5[i] < ma10[i] < ma20[i] < ma60[i]:
                    if not (ma5[i-1] < ma10[i-1] < ma20[i-1] < ma60[i-1]):
                        signals.append({'date': dates[i], 'type': 'sell', 'indicator': '均线空头排列', 'price': close[i], 'strategy': 'ma_arrange', 'color': '#6b7280'})

        # ── 早晨之星 ──
        if 'morning_star' in leg_strategies:
            for i in range(max(2, _scan_start), n):
                body1 = abs(close[i-2] - open_prices[i-2])
                body2 = abs(close[i-1] - open_prices[i-1])
                body3 = abs(close[i] - open_prices[i])
                range2 = high[i-1] - low[i-1]
                vol_ma5 = np.mean(volume[max(0,i-5):i])
                if (close[i-2] < open_prices[i-2] and body1 > 0 and close[i] > open_prices[i] and body3 > 0 and
                    range2 > 0 and body2/range2 < 0.3 and body2 < body1*0.5 and body2 < body3*0.5 and
                    close[i] > (open_prices[i-2] + close[i-2])/2 and
                    vol_ma5 > 0 and volume[i] > vol_ma5 * 0.8):
                    signals.append({'date': dates[i], 'type': 'buy', 'indicator': '早晨之星', 'price': close[i], 'strategy': 'morning_star', 'color': '#22c55e'})

        # ── 黄昏之星 ──
        if 'evening_star' in leg_strategies:
            for i in range(max(2, _scan_start), n):
                body1 = abs(close[i-2] - open_prices[i-2])
                body2 = abs(close[i-1] - open_prices[i-1])
                body3 = abs(close[i] - open_prices[i])
                range2 = high[i-1] - low[i-1]
                if (close[i-2] > open_prices[i-2] and body1 > 0 and close[i] < open_prices[i] and body3 > 0 and
                    range2 > 0 and body2/range2 < 0.3 and body2 < body1*0.5 and body2 < body3*0.5 and
                    close[i] < (open_prices[i-2] + close[i-2])/2):
                    signals.append({'date': dates[i], 'type': 'sell', 'indicator': '黄昏之星', 'price': close[i], 'strategy': 'evening_star', 'color': '#dc2626'})

        # ── 三重确认 ──
        if 'triple_confirm' in leg_strategies:
            for i in range(max(1, _scan_start), n):
                if any(np.isnan(v) for v in [dif[i], dea[i], dif[i-1], dea[i-1], k_vals[i], d_vals[i], k_vals[i-1], d_vals[i-1], rsi[i], rsi[i-1]]): continue
                if dif[i] > dea[i] and dif[i-1] <= dea[i-1] and k_vals[i] > d_vals[i] and k_vals[i-1] <= d_vals[i-1] and rsi[i] < 40 and rsi[i] > rsi[i-1]:
                    signals.append({'date': dates[i], 'type': 'buy', 'indicator': '三重确认买入', 'price': close[i], 'strategy': 'triple_confirm', 'color': '#1d4ed8'})
                elif dif[i] < dea[i] and dif[i-1] >= dea[i-1] and k_vals[i] < d_vals[i] and k_vals[i-1] >= d_vals[i-1] and rsi[i] > 60 and rsi[i] < rsi[i-1]:
                    signals.append({'date': dates[i], 'type': 'sell', 'indicator': '三重确认卖出', 'price': close[i], 'strategy': 'triple_confirm', 'color': '#1d4ed8'})

    return signals


# ============================================================
# 信号强度评分系统（保持不变）
# ============================================================

STRATEGY_WEIGHTS = _registry.strategy_weights()
CATEGORY_WEIGHTS = _registry.category_weights()


def compute_signal_strength(signals, kline=None):
    if not signals:
        return {
            'bull_score': 0, 'bear_score': 0, 'net_score': 0,
            'sentiment': '数据不足', 'signal_count': {'buy': 0, 'sell': 0},
            'category_scores': {}, 'top_buy_signals': [], 'top_sell_signals': [],
            'confidence': 0, 'recent_trend': '未知'
        }

    sorted_signals = sorted(signals, key=lambda s: str(s.get('date', '')))
    total_signals = len(sorted_signals)
    buy_score = 0.0; sell_score = 0.0
    buy_count = 0; sell_count = 0
    category_buy = {}; category_sell = {}
    buy_signals_weighted = []; sell_signals_weighted = []

    for i, s in enumerate(sorted_signals):
        strategy_id = s.get('strategy', 'unknown')
        signal_type = s.get('type', '')
        base_weight = STRATEGY_WEIGHTS.get(strategy_id, 0.5)
        position_weight = 0.3 + 0.7 * (i / max(total_signals - 1, 1))
        combined_weight = base_weight * position_weight
        cat = STRATEGIES.get(strategy_id, {}).get('category', '其他')

        if signal_type == 'buy':
            buy_score += combined_weight * 5; buy_count += 1
            category_buy[cat] = category_buy.get(cat, 0) + combined_weight
            buy_signals_weighted.append({'strategy': strategy_id, 'name': s.get('indicator', ''), 'date': s.get('date', ''), 'price': s.get('price', 0), 'weight': round(combined_weight, 3)})
        else:
            sell_score += combined_weight * 5; sell_count += 1
            category_sell[cat] = category_sell.get(cat, 0) + combined_weight
            sell_signals_weighted.append({'strategy': strategy_id, 'name': s.get('indicator', ''), 'date': s.get('date', ''), 'price': s.get('price', 0), 'weight': round(combined_weight, 3)})

    max_possible = max(buy_score, sell_score, 1) * 1.5
    bull_score = min(round(buy_score / max_possible * 100, 1), 100) if max_possible else 0
    bear_score = min(round(sell_score / max_possible * 100, 1), 100) if max_possible else 0
    net_score = round(bull_score - bear_score, 1)

    if net_score > 50: sentiment = '强烈看多'
    elif net_score > 20: sentiment = '看多'
    elif net_score > 5: sentiment = '中性偏多'
    elif net_score > -5: sentiment = '中性震荡'
    elif net_score > -20: sentiment = '中性偏空'
    elif net_score > -50: sentiment = '看空'
    else: sentiment = '强烈看空'

    category_scores = {}
    all_cats = set(list(category_buy.keys()) + list(category_sell.keys()))
    for cat in all_cats:
        b = category_buy.get(cat, 0); s_val = category_sell.get(cat, 0)
        total = b + s_val
        cat_net = round((b - s_val) / max(total, 0.01) * 50, 1)
        category_scores[cat] = {'buy_weight': round(b, 2), 'sell_weight': round(s_val, 2), 'net': cat_net, 'direction': '多' if cat_net > 5 else '空' if cat_net < -5 else '平衡'}

    total_count = buy_count + sell_count
    if total_count > 0:
        agreement_ratio = max(buy_score, sell_score) / max(buy_score + sell_score, 0.01)
        count_factor = min(total_count / 10, 1.0)
        confidence = min(round(agreement_ratio * count_factor * 100, 1), 100)
    else:
        confidence = 0

    top_buy = sorted(buy_signals_weighted, key=lambda x: x['weight'], reverse=True)[:5]
    top_sell = sorted(sell_signals_weighted, key=lambda x: x['weight'], reverse=True)[:5]

    recent_signals = sorted_signals[-5:]
    # M3：同函数上方用 s.get('type','') 取值，此处却裸 s['type'] → 缺字段时 KeyError 直出 500
    recent_buy = sum(1 for s in recent_signals if s.get('type', '') == 'buy')
    recent_sell = sum(1 for s in recent_signals if s.get('type', '') == 'sell')
    if recent_buy > recent_sell + 1: recent_trend = '近期偏多'
    elif recent_sell > recent_buy + 1: recent_trend = '近期偏空'
    else: recent_trend = '近期震荡'

    return {
        'bull_score': bull_score, 'bear_score': bear_score, 'net_score': net_score,
        'sentiment': sentiment, 'signal_count': {'buy': buy_count, 'sell': sell_count},
        'category_scores': category_scores, 'top_buy_signals': top_buy,
        'top_sell_signals': top_sell, 'confidence': confidence, 'recent_trend': recent_trend
    }
