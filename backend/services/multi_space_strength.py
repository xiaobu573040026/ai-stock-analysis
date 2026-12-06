"""
多空力量评分系统
基于5个维度综合评估股票的多空力量：
1. 技术指标信号 (30%)
2. 资金流向 (25%)
3. 成交量分析 (20%)
4. 市场情绪 (15%)
5. 波动率 (10%)
"""

from datetime import datetime
import logging
import math

log = logging.getLogger('stock-app')

# 评分维度权重
DIMENSION_WEIGHTS = {
    'signal': 0.30,
    'money_flow': 0.25,
    'volume': 0.20,
    'sentiment': 0.15,
    'volatility': 0.10
}

# 情绪标签映射
SENTIMENT_LABELS = {
    (70, 100): '强烈看多',
    (60, 70): '看多',
    (55, 60): '中性偏多',
    (45, 55): '中性震荡',
    (40, 45): '中性偏空',
    (30, 40): '看空',
    (0, 30): '强烈看空'
}

# 策略权重配置（基于历史胜率）
STRATEGY_WEIGHTS = {
    'macd_cross': 0.8,
    'ma_cross': 0.85,
    'rsi_obos': 0.7,
    'boll_break': 0.75,
    'breakout': 0.85,
    'ma_convergence_break': 0.8,
    'macd_divergence': 0.9,
    'rsi_divergence': 0.85,
    'macd_above_zero_cross': 0.85,
    'double_golden_cross': 0.9,
    'oversold_volume_rebound': 0.95,
    'ma20_deviation_repair': 0.90,
    'consecutive_drop_stabilize': 0.90,
    'macd_bottom_reversal': 0.85,
    'king_strategy_v7': 1.0,
}


def get_sentiment_label(score):
    """根据分数获取情绪标签"""
    for (low, high), label in SENTIMENT_LABELS.items():
        if low <= score < high:
            return label
    return '中性震荡'


def calculate_signal_score(signals):
    """
    计算技术指标信号评分
    
    Args:
        signals: 策略信号列表，每个信号包含 strategy, type, date 字段
    
    Returns:
        float: 0-100的评分
        dict: 评分详情
    """
    if not signals:
        return 50.0, {'buy_count': 0, 'sell_count': 0, 'recent_trend': '无信号'}
    
    # 按日期排序
    sorted_signals = sorted(signals, key=lambda s: str(s.get('date', '')))
    total_signals = len(sorted_signals)
    
    buy_score = 0.0
    sell_score = 0.0
    buy_count = 0
    sell_count = 0
    
    # 计算最近5天的信号
    recent_signals = sorted_signals[-5:]
    recent_buy = sum(1 for s in recent_signals if s.get('type') == 'buy')
    recent_sell = sum(1 for s in recent_signals if s.get('type') == 'sell')
    
    # 计算今天日期（用于时间衰减）
    today = datetime.now().date()
    
    for i, signal in enumerate(sorted_signals):
        strategy_id = signal.get('strategy', 'unknown')
        signal_type = signal.get('type', '')
        
        # 基础权重（基于策略胜率）
        base_weight = STRATEGY_WEIGHTS.get(strategy_id, 0.5)
        
        # 时间衰减因子（7天半衰期）
        try:
            signal_date = datetime.strptime(str(signal.get('date', ''))[:10], '%Y-%m-%d').date()
            days_ago = (today - signal_date).days
            time_weight = math.exp(-days_ago / 7)
        except:
            time_weight = 0.5  # 默认权重
        
        # 信号确认加成（同一天有多个信号）
        concurrent_signals = sum(1 for s in sorted_signals 
                               if str(s.get('date', ''))[:10] == str(signal.get('date', ''))[:10])
        confirmation_bonus = 1 + 0.2 * (concurrent_signals - 1)
        
        # 计算综合权重
        combined_weight = base_weight * time_weight * confirmation_bonus
        
        if signal_type == 'buy':
            buy_score += combined_weight
            buy_count += 1
        else:
            sell_score += combined_weight
            sell_count += 1
    
    # 归一化到0-100（DM-056：原 buy/max(buy,sell)*1.2 在多头主导时恒=83.3，强度区分度不足；
    # 改比例式 bull=buy/(buy+sell)，3买2卖=60、5买0卖=100，区分度连续且对称）
    total_score = buy_score + sell_score
    if total_score > 0:
        bull_score = round(buy_score / total_score * 100, 1)
        bear_score = round(sell_score / total_score * 100, 1)
    else:
        bull_score = 50.0
        bear_score = 50.0
    
    # 综合信号分数（多头分数）
    signal_score = bull_score
    
    # 近期趋势判断
    if recent_buy > recent_sell + 1:
        recent_trend = '近期偏多'
    elif recent_sell > recent_buy + 1:
        recent_trend = '近期偏空'
    else:
        recent_trend = '近期震荡'
    
    details = {
        'buy_count': buy_count,
        'sell_count': sell_count,
        'recent_trend': recent_trend,
        'bull_score': round(bull_score, 1),
        'bear_score': round(bear_score, 1)
    }
    
    return round(signal_score, 1), details


def calculate_money_flow_score(kline):
    import numpy as np
    """
    计算资金流向评分
    基于成交量和价格变化模拟资金流向
    
    Args:
        kline: K线数据列表，每条包含 time, open, high, low, close, volume
    
    Returns:
        float: 0-100的评分
        dict: 评分详情
    """
    if not kline or len(kline) < 20:
        return 50.0, {'net_flow': 0, 'flow_direction': '数据不足', 'strength': '无'}
    
    # 提取最近20天的数据
    recent_data = kline[-20:]
    closes = [d['close'] for d in recent_data]
    volumes = [d['volume'] for d in recent_data]
    
    # 计算20日平均成交量
    avg_volume_20 = np.mean(volumes) if volumes else 1
    
    # 计算近5日的资金流向
    money_flow = 0.0
    flow_details = []
    
    for i in range(-5, 0):
        if i-1 < -len(closes):
            continue
            
        price_change = (closes[i] - closes[i-1]) / closes[i-1] if closes[i-1] > 0 else 0
        volume_ratio = volumes[i] / avg_volume_20 if avg_volume_20 > 0 else 1
        
        # 资金流向计算（使用连续函数）
        # 基础流向 = 价格变化 * 成交量放大系数
        volume_factor = max(0.5, volume_ratio)  # 成交量因子，最低0.5
        
        if price_change > 0:
            # 上涨
            if volume_ratio > 1.5:
                flow = price_change * volume_factor * 1.5  # 放量上涨，主力资金流入
                flow_type = '主力流入'
            elif volume_ratio > 1.0:
                flow = price_change * volume_factor  # 温和放量上涨
                flow_type = '温和流入'
            elif volume_ratio > 0.7:
                flow = price_change * volume_factor * 0.7  # 缩量上涨
                flow_type = '缩量上涨'
            else:
                flow = price_change * volume_factor * 0.3  # 显著缩量上涨
                flow_type = '缩量上涨'
        else:
            # 下跌
            if volume_ratio > 1.5:
                flow = price_change * volume_factor * 1.5  # 放量下跌，主力资金流出
                flow_type = '主力流出'
            elif volume_ratio > 1.0:
                flow = price_change * volume_factor  # 温和放量下跌
                flow_type = '温和流出'
            elif volume_ratio > 0.7:
                flow = price_change * volume_factor * 0.7  # 缩量下跌
                flow_type = '缩量下跌'
            else:
                flow = price_change * volume_factor * 0.3  # 显著缩量下跌
                flow_type = '缩量下跌'
        
        money_flow += flow
        flow_details.append({
            'price_change': round(price_change * 100, 2),
            'volume_ratio': round(volume_ratio, 2),
            'flow': round(flow, 4),
            'type': flow_type
        })
    
    # 归一化到0-100
    # money_flow范围大约在-0.5到0.5之间
    money_flow_score = 50 + money_flow * 200
    money_flow_score = max(0, min(100, money_flow_score))
    
    # 流向判断
    if money_flow > 0.05:
        flow_direction = '净流入'
        strength = '强'
    elif money_flow > 0.01:
        flow_direction = '净流入'
        strength = '中等'
    elif money_flow > 0:
        flow_direction = '净流入'
        strength = '弱'
    elif money_flow < -0.05:
        flow_direction = '净流出'
        strength = '强'
    elif money_flow < -0.01:
        flow_direction = '净流出'
        strength = '中等'
    elif money_flow < 0:
        flow_direction = '净流出'
        strength = '弱'
    else:
        flow_direction = '平衡'
        strength = '无'
    
    details = {
        'net_flow': round(money_flow, 4),
        'flow_direction': flow_direction,
        'strength': strength,
        'recent_flows': flow_details
    }
    
    return round(money_flow_score, 1), details


def calculate_volume_score(kline):
    import numpy as np
    """
    计算成交量分析评分
    
    Args:
        kline: K线数据列表
    
    Returns:
        float: 0-100的评分
        dict: 评分详情
    """
    if not kline or len(kline) < 10:
        return 50.0, {'volume_ratio': 1.0, 'volume_trend': '数据不足', 'price_volume_harmony': False}
    
    # 提取数据
    closes = [d['close'] for d in kline]
    volumes = [d['volume'] for d in kline]
    
    # 计算5日平均成交量
    avg_volume_5 = np.mean(volumes[-6:-1]) if len(volumes) > 5 else np.mean(volumes)
    
    # 今日成交量和价格
    volume_today = volumes[-1]
    close_today = closes[-1]
    close_yesterday = closes[-2] if len(closes) > 1 else close_today
    
    # 计算量比
    volume_ratio = volume_today / avg_volume_5 if avg_volume_5 > 0 else 1.0
    
    # 计算价格变化
    price_change = (close_today - close_yesterday) / close_yesterday if close_yesterday > 0 else 0
    
    # 量比评分
    if volume_ratio > 2.0:
        vr_score = 80
        volume_trend = '显著放量'
    elif volume_ratio > 1.5:
        vr_score = 70
        volume_trend = '放量'
    elif volume_ratio > 1.0:
        vr_score = 60
        volume_trend = '温和放量'
    elif volume_ratio > 0.5:
        vr_score = 40
        volume_trend = '缩量'
    else:
        vr_score = 30
        volume_trend = '显著缩量'
    
    # 量价协同性评分（使用更细粒度的判断）
    if price_change > 0:
        # 上涨
        if volume_ratio > 1.5:
            vp_score = 85  # 显著放量上涨
            harmony = True
            harmony_desc = '显著放量上涨'
        elif volume_ratio > 1.2:
            vp_score = 75  # 放量上涨
            harmony = True
            harmony_desc = '放量上涨'
        elif volume_ratio > 1.0:
            vp_score = 65  # 温和放量上涨
            harmony = True
            harmony_desc = '温和放量上涨'
        elif volume_ratio > 0.8:
            vp_score = 55  # 平量上涨
            harmony = True
            harmony_desc = '平量上涨'
        elif volume_ratio > 0.5:
            vp_score = 45  # 缩量上涨
            harmony = True
            harmony_desc = '缩量上涨'
        else:
            vp_score = 35  # 显著缩量上涨
            harmony = True
            harmony_desc = '显著缩量上涨'
    else:
        # 下跌
        if volume_ratio > 1.5:
            vp_score = 15  # 显著放量下跌
            harmony = False
            harmony_desc = '显著放量下跌'
        elif volume_ratio > 1.2:
            vp_score = 25  # 放量下跌
            harmony = False
            harmony_desc = '放量下跌'
        elif volume_ratio > 1.0:
            vp_score = 35  # 温和放量下跌
            harmony = False
            harmony_desc = '温和放量下跌'
        elif volume_ratio > 0.8:
            vp_score = 45  # 平量下跌
            harmony = False
            harmony_desc = '平量下跌'
        elif volume_ratio > 0.5:
            vp_score = 55  # 缩量下跌
            harmony = False
            harmony_desc = '缩量下跌'
        else:
            vp_score = 65  # 显著缩量下跌（可能是底部）
            harmony = False
            harmony_desc = '显著缩量下跌'
    
    # 综合评分
    volume_score = (vr_score + vp_score) / 2
    
    details = {
        'volume_ratio': round(volume_ratio, 2),
        'volume_trend': volume_trend,
        'price_volume_harmony': harmony,
        'harmony_desc': harmony_desc,
        'vr_score': vr_score,
        'vp_score': vp_score
    }
    
    return round(volume_score, 1), details


def calculate_sentiment_score(market_data):
    """
    计算市场情绪评分
    
    Args:
        market_data: 市场数据，包含 up, down, flat, limit_up, limit_down, total
    
    Returns:
        float: 0-100的评分
        dict: 评分详情
    """
    if not market_data:
        return 50.0, {'up_down_ratio': 1.0, 'limit_ratio': 1.0, 'breadth': 0.5}
    
    up = market_data.get('up', 0)
    down = market_data.get('down', 0)
    limit_up = market_data.get('limit_up', 0)
    limit_down = market_data.get('limit_down', 0)
    total = market_data.get('total', 1)
    
    # 涨跌比评分
    up_down_ratio = up / max(down, 1)
    if up_down_ratio > 2.0:
        adr_score = 80
    elif up_down_ratio > 1.5:
        adr_score = 70
    elif up_down_ratio > 1.0:
        adr_score = 60
    elif up_down_ratio > 0.5:
        adr_score = 40
    else:
        adr_score = 20
    
    # 涨停跌停比评分
    limit_ratio = limit_up / max(limit_down, 1)
    if limit_ratio > 3.0:
        lr_score = 80
    elif limit_ratio > 1.5:
        lr_score = 65
    elif limit_ratio > 0.5:
        lr_score = 50
    elif limit_ratio > 0.2:
        lr_score = 35
    else:
        lr_score = 20
    
    # 市场宽度评分
    breadth = up / total if total > 0 else 0.5
    breadth_score = breadth * 100
    
    # 综合评分
    sentiment_score = (adr_score + lr_score + breadth_score) / 3
    
    details = {
        'up_down_ratio': round(up_down_ratio, 2),
        'limit_ratio': round(limit_ratio, 2),
        'breadth': round(breadth, 2),
        'adr_score': adr_score,
        'lr_score': lr_score,
        'breadth_score': round(breadth_score, 1)
    }
    
    return round(sentiment_score, 1), details


def calculate_volatility_score(kline):
    import numpy as np
    """
    计算波动率评分
    
    Args:
        kline: K线数据列表
    
    Returns:
        float: 0-100的评分
        dict: 评分详情
    """
    if not kline or len(kline) < 20:
        return 50.0, {'atr': 0, 'atr_pct': 0, 'volatility_level': '数据不足'}
    
    # 计算ATR（平均真实波幅）
    atr_values = []
    for i in range(1, len(kline)):
        high = kline[i]['high']
        low = kline[i]['low']
        prev_close = kline[i-1]['close']
        
        tr = max(
            high - low,
            abs(high - prev_close),
            abs(low - prev_close)
        )
        atr_values.append(tr)
    
    # 14日ATR
    atr_14 = np.mean(atr_values[-14:]) if len(atr_values) >= 14 else np.mean(atr_values)
    
    # 计算ATR占价格的百分比
    current_price = kline[-1]['close'] if kline[-1]['close'] > 0 else 1
    atr_pct = (atr_14 / current_price) * 100
    
    # 使用ATR百分比来评估波动率（更稳定的方法）
    # 正常股票的ATR%通常在1-5%之间
    if atr_pct < 1.0:
        volatility_score = 85  # 低波动，非常稳定
        volatility_level = '低波动'
    elif atr_pct < 2.0:
        volatility_score = 70  # 较低波动
        volatility_level = '较低波动'
    elif atr_pct < 3.5:
        volatility_score = 55  # 正常波动
        volatility_level = '正常波动'
    elif atr_pct < 5.0:
        volatility_score = 40  # 较高波动
        volatility_level = '较高波动'
    elif atr_pct < 8.0:
        volatility_score = 25  # 高波动
        volatility_level = '高波动'
    else:
        volatility_score = 10  # 极高波动
        volatility_level = '极高波动'
    
    # 计算波动率变化趋势（最近5天 vs 之前）
    if len(atr_values) > 10:
        recent_atr = np.mean(atr_values[-5:])
        historical_atr = np.mean(atr_values[:-5])
        if historical_atr > 0:
            volatility_change = (recent_atr - historical_atr) / historical_atr
            if volatility_change > 0.2:
                volatility_trend = '波动加剧'
            elif volatility_change < -0.2:
                volatility_trend = '波动减弱'
            else:
                volatility_trend = '波动平稳'
        else:
            volatility_trend = '数据不足'
    else:
        volatility_trend = '数据不足'
    
    details = {
        'atr': round(atr_14, 2),
        'atr_pct': round(atr_pct, 2),
        'volatility_level': volatility_level,
        'volatility_trend': volatility_trend
    }
    
    return round(volatility_score, 1), details


def calculate_multi_space_strength(kline, signals=None, market_data=None):
    """
    计算多空力量综合评分
    
    Args:
        kline: K线数据列表
        signals: 策略信号列表（可选）
        market_data: 市场数据（可选）
    
    Returns:
        dict: 综合评分结果
    """
    # 1. 技术指标信号评分 (30%)
    signal_score, signal_details = calculate_signal_score(signals or [])
    
    # 2. 资金流向评分 (25%)
    money_flow_score, money_flow_details = calculate_money_flow_score(kline)
    
    # 3. 成交量分析评分 (20%)
    volume_score, volume_details = calculate_volume_score(kline)
    
    # 4. 市场情绪评分 (15%)
    sentiment_score, sentiment_details = calculate_sentiment_score(market_data or {})
    
    # 5. 波动率评分 (10%)
    volatility_score, volatility_details = calculate_volatility_score(kline)
    
    # 综合评分
    total_score = (
        signal_score * DIMENSION_WEIGHTS['signal'] +
        money_flow_score * DIMENSION_WEIGHTS['money_flow'] +
        volume_score * DIMENSION_WEIGHTS['volume'] +
        sentiment_score * DIMENSION_WEIGHTS['sentiment'] +
        volatility_score * DIMENSION_WEIGHTS['volatility']
    )
    
    # 确保分数在0-100范围内
    total_score = max(0, min(100, total_score))
    
    return {
        'total_score': round(total_score, 1),
        'signal_score': round(signal_score, 1),
        'money_flow_score': round(money_flow_score, 1),
        'volume_score': round(volume_score, 1),
        'sentiment_score': round(sentiment_score, 1),
        'volatility_score': round(volatility_score, 1),
        'sentiment': get_sentiment_label(total_score),
        'details': {
            'signal': signal_details,
            'money_flow': money_flow_details,
            'volume': volume_details,
            'sentiment': sentiment_details,
            'volatility': volatility_details
        },
        'weights': DIMENSION_WEIGHTS
    }
