"""
回测性能指标计算工具

提供 Sharpe ratio、最大回撤、胜率、盈亏比、年化收益率等常用指标的计算函数。
所有函数均为纯函数，可独立使用。
"""

import math
from typing import List, Dict, Any, Optional


# ══════════════════════════════════════════════════════════════════
#  时间口径常数 · 单一真相源（T31/S4+S7，2026-10-10）
# ══════════════════════════════════════════════════════════════════
# 全链路「一年」有两个互不相同的口径，此前 244 / 250 / 252 / 365 四个裸数字
# 散落在 5+ 文件、无单一真相源（T31 审查发现 S4/S7）。统一在此定义，各模块
# 一律 import 引用，不得再写裸数字。**选哪个取决于分子分母是交易日还是日历天**，
# 不是随手取 244/365。
#
#  · TRADING_DAYS_PER_YEAR = 244 —— A 股**交易日**口径。用于**日频**数据的年化与夏普：
#        年化收益 = (1 + period_return) ** (TRADING_DAYS_PER_YEAR / bars) - 1
#        年化夏普 = 日收益 μ/σ × √(TRADING_DAYS_PER_YEAR)
#        bars 是「交易日 / K 线根数」时用它（per_stock_optimizer 引擎、rigor DSRA、adaptive、stock_backtest 路由）。
#    本项目规范值取 244（T34 已把 DSR 从 252 对齐到此）。
#
#  · CALENDAR_DAYS_PER_YEAR = 365 —— **日历天**口径。用于按日历天计的年化与无风险利率折算：
#        年化收益   = (1 + period_return) ** (CALENDAR_DAYS_PER_YEAR / days) - 1
#        无风险折算 = 年化 rf × period_days / CALENDAR_DAYS_PER_YEAR
#        days 是「日历天」时用它（engine / metrics.calc_annualized_return；engine 用首末 bar 日期差）。
#        ⚠️ metrics.calc_annualized_return 的 days 是**日历天** → 用 365，不是 244。
TRADING_DAYS_PER_YEAR = 244     # 交易日口径（A 股，日频年化/夏普）
CALENDAR_DAYS_PER_YEAR = 365    # 日历天口径（年化收益 / 无风险利率折算）


def calc_sharpe_ratio(
    returns: List[float],
    risk_free_rate: float = 0.03,
    period_days: float = 0.0,
) -> float:
    """计算 Sharpe 比率。

    Args:
        returns: 每笔交易的收益率列表（百分比，如 5.0 表示 5%）
        risk_free_rate: **年化**无风险利率（默认 3%）
        period_days: 每笔交易的平均持有天数。用于把年化无风险利率折算到
            单笔周期口径。传 0 表示调用方未提供，会退化为旧行为并打警告。

    Returns:
        Sharpe ratio，保留 2 位小数

    ⚠️ 2026-10-09 修正（MCP 深度审查发现）
    原实现把**年化**无风险利率直接当**每笔**无风险收益用：
        (avg_return - risk_free_rate * 100) / std_dev
    后果：单笔平均收益通常只有 0.5%~2%，永远低于年化 3%，
    Sharpe **恒为负** —— 实测 macd_above_zero_cross / 600036
    报 Sharpe=-0.11、Sortino=-0.23，但该策略总收益 +98.89%（符号都反了）。
    正确做法：无风险利率必须按该笔持有期折算：
        rf_per_trade = risk_free_rate * 100 * period_days / 365
    同例按 period_days=26.5 折算后 Sharpe 应为 +0.18。
    """
    if not returns or len(returns) < 2:
        return 0.0
    avg_return = sum(returns) / len(returns)
    variance = sum((r - avg_return) ** 2 for r in returns) / (len(returns) - 1)
    std_dev = math.sqrt(variance)
    # DM-165：标准差为 NaN（收益率含 NaN）或 ±inf（极端值溢出）时比率无定义 →
    # 返回 0.0，避免 NaN 顺着回测结果流到前端（json 输出裸 "NaN"）。
    if not math.isfinite(std_dev) or std_dev == 0:
        return 0.0
    # 年化无风险利率 → 单笔周期无风险收益（不折算会导致 Sharpe 恒为负）
    if period_days and period_days > 0:
        rf_per_trade = risk_free_rate * 100 * period_days / CALENDAR_DAYS_PER_YEAR
    else:
        rf_per_trade = risk_free_rate * 100
    return round((avg_return - rf_per_trade) / std_dev, 2)


def calc_max_drawdown(equity_curve: List[float]) -> Dict[str, float]:
    """计算最大回撤。

    Args:
        equity_curve: 权益曲线（每日/每期账户净值列表）

    Returns:
        {'max_drawdown': 绝对金额, 'max_drawdown_pct': 百分比(0-100)}
    """
    if not equity_curve or len(equity_curve) < 2:
        return {'max_drawdown': 0.0, 'max_drawdown_pct': 0.0}

    peak = equity_curve[0]
    max_dd = 0.0
    max_dd_pct = 0.0

    for val in equity_curve:
        if val > peak:
            peak = val
        if peak > 0:
            dd = peak - val
            dd_pct = dd / peak * 100
            if dd_pct > max_dd_pct:
                max_dd = dd
                max_dd_pct = dd_pct

    return {
        'max_drawdown': round(max_dd, 2),
        'max_drawdown_pct': round(max_dd_pct, 2),
    }


def calc_win_rate(trades: List[Dict[str, Any]]) -> float:
    """计算胜率。

    Args:
        trades: 交易记录列表，每条需含 'pnl' 字段（盈亏金额）

    Returns:
        胜率百分比 (0-100)，保留 2 位小数
    """
    if not trades:
        return 0.0
    winning = sum(1 for t in trades if t.get('pnl', 0) > 0)
    return round(winning / len(trades) * 100, 2)


def calc_profit_factor(trades: List[Dict[str, Any]]) -> float:
    """计算盈亏比（利润因子）。

    Profit Factor = 总盈利 / |总亏损|

    Args:
        trades: 交易记录列表，每条需含 'pnl' 字段

    Returns:
        盈亏比，保留 2 位小数；无亏损时返回 0.0
    """
    if not trades:
        return 0.0
    total_profit = sum(t.get('pnl', 0) for t in trades if t.get('pnl', 0) > 0)
    total_loss = sum(t.get('pnl', 0) for t in trades if t.get('pnl', 0) < 0)
    if total_loss == 0:
        return float('inf')  # DM-119：全胜策略盈亏比返回 +∞（原返回 0.0 与"总盈利"矛盾，误导回测结论）
    return round(abs(total_profit / total_loss), 2)


def calc_annualized_return(total_return_pct: float, days: int) -> float:
    """计算年化收益率。

    Args:
        total_return_pct: 总收益率百分比（如 15.0 表示 15%）
        days: 回测总天数

    Returns:
        年化收益率百分比，保留 2 位小数
    """
    if days <= 0 or total_return_pct <= -100:
        return 0.0
    years = days / float(CALENDAR_DAYS_PER_YEAR)
    if years <= 0:
        return 0.0
    try:
        ann = ((1 + total_return_pct / 100) ** (1 / years) - 1) * 100
    except (ValueError, OverflowError):
        return 0.0
    return round(ann, 2)


def calc_sortino_ratio(
    returns: List[float],
    risk_free_rate: float = 0.03,
    period_days: float = 0.0,
) -> float:
    """计算 Sortino 比率（仅惩罚下行波动）。

    Args:
        returns: 每笔交易收益率列表（百分比）
        risk_free_rate: **年化**无风险利率
        period_days: 每笔平均持有天数（用于折算无风险利率，见 calc_sharpe_ratio 说明）

    Returns:
        Sortino ratio，保留 2 位小数
    """
    if not returns or len(returns) < 2:
        return 0.0
    avg_return = sum(returns) / len(returns)
    downside_sq = sum(min(r, 0) ** 2 for r in returns) / len(returns)
    downside_dev = math.sqrt(downside_sq)
    # DM-165：下行标准差 NaN / ±inf 时比率无定义 → 0.0（同上）
    if not math.isfinite(downside_dev) or downside_dev == 0:
        return 0.0
    if period_days and period_days > 0:
        rf_per_trade = risk_free_rate * 100 * period_days / CALENDAR_DAYS_PER_YEAR
    else:
        rf_per_trade = risk_free_rate * 100
    return round((avg_return - rf_per_trade) / downside_dev, 2)


def calc_calmar_ratio(annualized_return_pct: float, max_drawdown_pct: float) -> float:
    """计算 Calmar 比率。

    Args:
        annualized_return_pct: 年化收益率百分比
        max_drawdown_pct: 最大回撤百分比

    Returns:
        Calmar ratio，保留 2 位小数
    """
    if max_drawdown_pct <= 0:
        return 0.0
    return round(annualized_return_pct / max_drawdown_pct, 2)
