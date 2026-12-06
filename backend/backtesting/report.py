"""
回测报告生成器

提供文本摘要、交易明细表和权益曲线数据，
用于 API 返回或前端可视化。
"""

from typing import Dict, Any, List, Optional
from .engine import BacktestResult


def generate_report(result: BacktestResult) -> Dict[str, Any]:
    """生成完整回测报告。

    Args:
        result: BacktestResult 回测结果

    Returns:
        包含 summary（文本摘要）、metrics（指标 dict）、
        trades（交易明细）、equity_curve（权益曲线数据）的字典
    """
    return {
        'summary': _text_summary(result),
        'metrics': _metrics_dict(result),
        'trades': _trade_table(result),
        'equity_curve': _equity_curve_data(result),
    }



# ── 内部辅助 ──

def _text_summary(result: BacktestResult) -> str:
    """生成简洁的文本摘要（用于 API 返回）"""
    return (
        f"策略 [{result.strategy_name}] 在 {result.start_date}~{result.end_date} 回测期间: "
        f"总收益 {result.total_return_pct:+.2f}%, "
        f"年化 {result.annualized_return:+.2f}%, "
        f"最大回撤 {result.max_drawdown_pct:.2f}%, "
        f"Sharpe {result.sharpe_ratio:.2f}, "
        f"胜率 {result.win_rate:.1f}%, "
        f"共 {result.total_trades} 笔交易"
    )


def _metrics_dict(result: BacktestResult) -> Dict[str, Any]:
    """提取核心指标为 dict"""
    return {
        'strategy_id': result.strategy_id,
        'strategy_name': result.strategy_name,
        'symbol': result.symbol,
        'start_date': result.start_date,
        'end_date': result.end_date,
        'initial_capital': result.initial_capital,
        'final_capital': round(result.final_capital, 2),
        'total_return': round(result.total_return, 2),
        'total_return_pct': round(result.total_return_pct, 2),
        'annualized_return': result.annualized_return,
        'max_drawdown': result.max_drawdown,
        'max_drawdown_pct': result.max_drawdown_pct,
        'sharpe_ratio': result.sharpe_ratio,
        'sortino_ratio': result.sortino_ratio,
        'calmar_ratio': result.calmar_ratio,
        'win_rate': result.win_rate,
        'profit_factor': result.profit_factor,
        'total_trades': result.total_trades,
        'winning_trades': result.winning_trades,
        'losing_trades': result.losing_trades,
        'avg_win': round(result.avg_win, 2),
        'avg_loss': round(result.avg_loss, 2),
        'avg_holding_days': round(result.avg_holding_days, 1),
        'max_consecutive_wins': result.max_consecutive_wins,
        'max_consecutive_losses': result.max_consecutive_losses,
    }


def _trade_table(result: BacktestResult) -> List[Dict[str, Any]]:
    """生成交易明细表"""
    return [t.to_dict() for t in result.trades]


def _equity_curve_data(result: BacktestResult) -> List[Dict[str, Any]]:
    """提取权益曲线数据（用于前端图表渲染）"""
    if not result.equity_curve:
        return []

    base_equity = result.equity_curve[0]['equity'] if result.equity_curve else result.initial_capital
    data = []
    for point in result.equity_curve:
        eq = point['equity']
        data.append({
            'date': point['date'],
            'equity': round(eq, 2),
            'return_pct': round((eq - base_equity) / base_equity * 100, 2) if base_equity > 0 else 0,
        })
    return data
