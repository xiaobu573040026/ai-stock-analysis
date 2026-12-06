"""
backend.strategies - 类化策略引擎
===================================

提供标准化的策略接口，所有策略继承自 Strategy 基类。

用法::

    from backend.strategies.registry import default_registry

    # 获取所有策略
    strategies = default_registry.all()

    # 执行信号检测（兼容原 detect_signals_by_strategies 接口）
    signals = default_registry.evaluate(kline_data)

    # 按分类获取
    trend_strategies = default_registry.by_category('趋势跟踪')

    # 向后兼容：导出原 STRATEGIES dict
    strategies_dict = default_registry.to_strategies_dict()
"""

from .base import Strategy, Signal, SignalType, IndicatorData
from .registry import default_registry, StrategyRegistry

__all__ = [
    'Strategy',
    'Signal',
    'SignalType',
    'IndicatorData',
    'StrategyRegistry',
    'default_registry',
]
