"""
回测框架 (Backtesting Framework)
================================

提供基于 class-based 策略引擎的完整回测能力：
- BacktestEngine: 核心回测引擎，模拟真实交易（手续费、印花税、滑点、止损/止盈）
- BacktestResult: 回测结果数据结构（收益率、夏普比率、最大回撤等）
- metrics: 性能指标计算工具函数
- report: 回测报告生成器（文本摘要 + 交易明细 + 权益曲线数据）

用法::

    from backend.backtesting.engine import BacktestEngine
    from backend.strategies.registry import default_registry

    strategy = default_registry.get('macd_cross')
    engine = BacktestEngine()
    result = engine.run(strategy, kline_data)
    print(result.total_return_pct)
"""

from .engine import BacktestEngine, BacktestResult, Trade
from .metrics import (
    calc_sharpe_ratio,
    calc_max_drawdown,
    calc_win_rate,
    calc_profit_factor,
    calc_annualized_return,
    TRADING_DAYS_PER_YEAR,
    CALENDAR_DAYS_PER_YEAR,
)
from .report import generate_report

__all__ = [
    'BacktestEngine',
    'BacktestResult',
    'Trade',
    'calc_sharpe_ratio',
    'calc_max_drawdown',
    'calc_win_rate',
    'calc_profit_factor',
    'calc_annualized_return',
    'TRADING_DAYS_PER_YEAR',
    'CALENDAR_DAYS_PER_YEAR',
    'generate_report',
]
