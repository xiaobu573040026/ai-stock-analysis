"""
回测引擎核心模块

模拟真实交易环境，支持：
- 手续费（买入 0.03%，卖出 0.03% + 印花税 0.05%）
- 滑点模拟（0.1%）
- 止损 / 止盈 / 最大持仓天数
- 权益曲线逐日跟踪
- 完整性能指标计算
"""

import logging
import math
from datetime import datetime
from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional

from ..strategies.base import IndicatorData
from .metrics import (
    calc_sharpe_ratio,
    calc_max_drawdown,
    calc_win_rate,
    calc_profit_factor,
    calc_annualized_return,
    calc_sortino_ratio,
    calc_calmar_ratio,
)

log = logging.getLogger('stock-app')


# 回测入口要求的 K 线字段（缺任一项 IndicatorData 会直接 KeyError）
_REQUIRED_KEYS = ('time', 'open', 'high', 'low', 'close', 'volume')


def _finite_or_none(v):
    """把非有限浮点（NaN / ±inf）转成 None，保证 to_dict 输出【合法 JSON】。

    DM-165：与 DM-130 同源（当年 profit_factor=inf 序列化成裸 "Infinity"，
    前端 res.json() 抛 SyntaxError 整页崩）。全 NaN 输入下 sharpe/equity 等
    字段会变成 NaN，json.dumps 默认输出裸 "NaN" —— 同样非法。
    出口统一转 None，前端用 "—" 兜底。
    """
    if isinstance(v, float) and not math.isfinite(v):
        return None
    return v


# ============================================================
# 数据结构
# ============================================================

@dataclass
class Trade:
    """单笔已完成交易"""
    entry_date: str
    entry_price: float
    exit_date: str = ''
    exit_price: float = 0.0
    direction: str = 'long'
    shares: int = 0
    pnl: float = 0.0
    pnl_pct: float = 0.0
    holding_days: int = 0
    entry_reason: str = ''
    exit_reason: str = ''
    entry_fee: float = 0.0
    exit_fee: float = 0.0

    def to_dict(self) -> dict:
        return {
            'entry_date': self.entry_date,
            'entry_price': _finite_or_none(round(self.entry_price, 3)),
            'exit_date': self.exit_date,
            'exit_price': _finite_or_none(round(self.exit_price, 3)),
            'direction': self.direction,
            'shares': self.shares,
            'pnl': _finite_or_none(round(self.pnl, 2)),
            'pnl_pct': _finite_or_none(round(self.pnl_pct, 2)),
            'holding_days': self.holding_days,
            'entry_reason': self.entry_reason,
            'exit_reason': self.exit_reason,
            'entry_fee': _finite_or_none(round(self.entry_fee, 2)),
            'exit_fee': _finite_or_none(round(self.exit_fee, 2)),
        }


@dataclass
class BacktestResult:
    """回测结果汇总"""
    strategy_name: str
    strategy_id: str
    symbol: str
    start_date: str
    end_date: str
    initial_capital: float
    final_capital: float
    total_return: float
    total_return_pct: float
    annualized_return: float
    max_drawdown: float
    max_drawdown_pct: float
    sharpe_ratio: float
    sortino_ratio: float
    calmar_ratio: float
    win_rate: float
    profit_factor: float
    total_trades: int
    winning_trades: int
    losing_trades: int
    avg_win: float
    avg_loss: float
    avg_holding_days: float
    max_consecutive_wins: int
    max_consecutive_losses: int
    trades: List[Trade] = field(default_factory=list)
    equity_curve: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            'strategy_name': self.strategy_name,
            'strategy_id': self.strategy_id,
            'symbol': self.symbol,
            'start_date': self.start_date,
            'end_date': self.end_date,
            'initial_capital': _finite_or_none(self.initial_capital),
            'final_capital': _finite_or_none(round(self.final_capital, 2)),
            'total_return': _finite_or_none(round(self.total_return, 2)),
            'total_return_pct': _finite_or_none(round(self.total_return_pct, 2)),
            'annualized_return': _finite_or_none(self.annualized_return),
            'max_drawdown': _finite_or_none(self.max_drawdown),
            'max_drawdown_pct': _finite_or_none(self.max_drawdown_pct),
            'sharpe_ratio': _finite_or_none(self.sharpe_ratio),
            'sortino_ratio': _finite_or_none(self.sortino_ratio),
            'calmar_ratio': _finite_or_none(self.calmar_ratio),
            'win_rate': _finite_or_none(self.win_rate),
            # DM-130：全胜策略盈亏比为 +∞ → 非标准 Infinity，前端 res.json() 抛 SyntaxError 整页崩。
            # DM-165：同一出口统一用 _finite_or_none 处理 NaN / ±inf（含 sharpe 在 NaN 收益下的 NaN）。
            'profit_factor': _finite_or_none(self.profit_factor),
            'total_trades': self.total_trades,
            'winning_trades': self.winning_trades,
            'losing_trades': self.losing_trades,
            'avg_win': _finite_or_none(round(self.avg_win, 2)),
            'avg_loss': _finite_or_none(round(self.avg_loss, 2)),
            'avg_holding_days': _finite_or_none(round(self.avg_holding_days, 1)),
            'max_consecutive_wins': self.max_consecutive_wins,
            'max_consecutive_losses': self.max_consecutive_losses,
            'trades': [t.to_dict() for t in self.trades],
            # 权益曲线逐点消毒：NaN / inf → None，杜绝裸 "NaN" 流到前端
            'equity_curve': [{'date': p.get('date'),
                              'equity': _finite_or_none(p.get('equity'))}
                             for p in self.equity_curve],
        }


# ============================================================
# 回测引擎
# ============================================================

class BacktestEngine:
    """回测引擎

    模拟 A 股交易环境，根据策略信号进行回测。
    交易执行使用"次日开盘价"模型（信号日收盘后决策，次日开盘执行）。

    Args:
        commission: 佣金费率（买卖各收，默认 0.03%）
        stamp_tax: 印花税费率（仅卖出收取，默认 0.05%）
        slippage: 滑点比例（默认 0.1%）
        stop_loss_pct: 止损百分比（默认 8%）
        take_profit_pct: 止盈百分比（默认 20%）
        max_holding_days: 最大持仓天数（默认 20 天）
        min_fee: 最低佣金（默认 5 元）
        transfer_fee: 过户费率（默认 0.001%）
        lot_size: 最小交易单位（A 股 100 股/手）
    """

    def __init__(
        self,
        commission: float = 0.0003,
        stamp_tax: float = 0.0005,
        slippage: float = 0.001,
        stop_loss_pct: float = 0.08,
        take_profit_pct: float = 0.20,
        max_holding_days: int = 20,
        min_fee: float = 5.0,
        transfer_fee: float = 0.00001,
        lot_size: int = 100,
    ):
        # DM-850：引擎直调（脚本 / MCP）同样不允许非法阈值 —— 负止损或负持仓天数会让
        # 「pnl <= -阈值」「holding >= 天数」条件恒真，每笔立刻平仓，产出荒谬结论。
        from .params import (parse_ratio, parse_fee, parse_int,
                             MAX_STOP_LOSS, MAX_TAKE_PROFIT, MAX_HOLDING_DAYS)
        commission = parse_fee(commission, 0.0003, 'commission')
        stamp_tax = parse_fee(stamp_tax, 0.0005, 'stamp_tax')
        slippage = parse_fee(slippage, 0.001, 'slippage')
        stop_loss_pct = parse_ratio(stop_loss_pct, 0.08, 'stop_loss_pct', MAX_STOP_LOSS)
        take_profit_pct = parse_ratio(take_profit_pct, 0.20, 'take_profit_pct', MAX_TAKE_PROFIT)
        max_holding_days = parse_int(max_holding_days, 20, 'max_holding_days', 1, MAX_HOLDING_DAYS)

        self.commission = commission
        self.stamp_tax = stamp_tax
        self.slippage = slippage
        self.stop_loss_pct = stop_loss_pct
        self.take_profit_pct = take_profit_pct
        self.max_holding_days = max_holding_days
        self.min_fee = min_fee
        self.transfer_fee = transfer_fee
        self.lot_size = lot_size

    def run(
        self,
        strategy,
        kline_data: list,
        initial_capital: float = 100000,
        symbol: str = '',
    ) -> BacktestResult:
        """运行回测。

        Args:
            strategy: 策略实例（需有 evaluate(indicators, scan_start) 方法）
            kline_data: K 线数据列表，每条为 dict，含 time/open/close/high/low/volume
            initial_capital: 初始资金（默认 10 万）
            symbol: 股票代码（可选，用于结果展示）

        Returns:
            BacktestResult 回测结果

        Raises:
            ValueError: K 线数据不足（< 65 条）
        """
        # ── 1. 数据预检 ──
        if not kline_data or len(kline_data) < 65:
            raise ValueError(
                f"K 线数据不足：需要至少 65 条（含 60 条指标预热），"
                f"当前 {len(kline_data) if kline_data else 0} 条"
            )

        # 过滤实时数据
        kline = [k for k in kline_data if not k.get('is_realtime', False)]
        if len(kline) < 65:
            raise ValueError(f"过滤实时数据后不足 65 条: {len(kline)} 条")

        # ── 1.5 输入体检（退化输入防呆，DM-165）──
        #  · 缺字段：原实现会让 IndicatorData 抛裸 KeyError，无上下文难排查；
        #  · 时间乱序：原实现静默跑完，产出【负持仓天数】+ 年化=0 的假结果
        #    （holding = (exit-entry).days 在倒序输入下为负）。
        #  两者都在入口转成带定位信息的 ValueError，与"数据不足 65 条"同一风格。
        for _idx, _k in enumerate(kline):
            _missing = [key for key in _REQUIRED_KEYS if key not in _k]
            if _missing:
                raise ValueError(f"K 线第 {_idx} 条缺少字段 {_missing}")
        _times = [str(_k.get('time', ''))[:10] for _k in kline]
        for _idx in range(1, len(_times)):
            if _times[_idx] < _times[_idx - 1]:
                raise ValueError(
                    f"K 线时间未按升序排列：第 {_idx - 1} 条 {_times[_idx - 1]} "
                    f"> 第 {_idx} 条 {_times[_idx]}（回测要求时间升序，"
                    f"否则持仓天数/年化收益率会算错）"
                )

        # ── 2. 构建指标 & 获取信号 ──
        indicators = IndicatorData(kline)
        scan_start = 60  # 前 60 根作为指标预热

        try:
            raw_signals = strategy.evaluate(indicators, scan_start)
        except Exception as e:
            log.error(f"策略 {getattr(strategy, 'name', '?')} evaluate 失败: {e}")
            raw_signals = []

        if not raw_signals:
            log.info(f"策略 {getattr(strategy, 'name', '?')} 在回测区间内无信号")

        # ── 3. 构建信号索引（date -> list of signals）──
        signal_map: Dict[str, List[dict]] = {}
        for sig in raw_signals:
            sig_date = str(sig.get('date', ''))[:10]
            signal_map.setdefault(sig_date, []).append(sig)

        # ── 4. 构建日期 -> 索引映射 ──
        date_to_idx: Dict[str, int] = {}
        for idx, k in enumerate(kline):
            date_to_idx[str(k.get('time', ''))[:10]] = idx

        # ── 5. 模拟交易 ──
        capital = initial_capital
        shares = 0
        buy_price = 0.0
        entry_date = ''
        entry_reason = ''
        entry_fee_total = 0.0
        holding_days = 0

        trades: List[Trade] = []
        equity_curve: List[Dict[str, Any]] = []
        last_valid_close = 0.0  # 最近一个有效收盘价（全 NaN / 停牌段估值兜底）

        for i in range(scan_start, len(kline)):
            bar = kline[i]
            close_price = bar.get('close', 0)
            bar_date = str(bar.get('time', ''))[:10]
            if self._is_valid_price(close_price):
                last_valid_close = close_price

            # ── 持仓管理（止损 / 止盈 / 最大持仓天数）──
            if shares > 0 and buy_price > 0:
                holding_days += 1
                pnl_pct = (close_price - buy_price) / buy_price

                # 止损：当日收盘触发，次日开盘执行
                if pnl_pct <= -self.stop_loss_pct:
                    if i + 1 < len(kline):
                        exit_price = kline[i + 1].get('open', close_price)
                        exit_price = self._apply_slippage(exit_price, is_sell=True)
                        exit_date_val = str(kline[i + 1].get('time', ''))[:10]
                    else:
                        exit_price = self._apply_slippage(close_price, is_sell=True)
                        exit_date_val = bar_date
                    # DM-165：次根无有效报价（停牌/NaN）时退回当根收盘价 ——
                    # 能走到这里说明 close_price 有限（触发条件由 close 计算），故兜底必有效。
                    if not self._is_valid_price(exit_price):
                        exit_price = close_price
                        exit_date_val = bar_date
                    trade = self._close_position(
                        entry_date, buy_price, exit_date_val, exit_price,
                        shares, f'止损({pnl_pct:.1%})', entry_reason,
                        entry_fee_total,
                    )
                    trades.append(trade)
                    capital += shares * exit_price - trade.exit_fee
                    shares, buy_price, holding_days = 0, 0.0, 0
                    entry_fee_total = 0.0
                    # 记录权益
                    equity_curve.append({'date': bar_date, 'equity': capital})
                    continue

                # 止盈
                if pnl_pct >= self.take_profit_pct:
                    if i + 1 < len(kline):
                        exit_price = kline[i + 1].get('open', close_price)
                        exit_price = self._apply_slippage(exit_price, is_sell=True)
                        exit_date_val = str(kline[i + 1].get('time', ''))[:10]
                    else:
                        exit_price = self._apply_slippage(close_price, is_sell=True)
                        exit_date_val = bar_date
                    # DM-165：次根无有效报价（停牌/NaN）时退回当根收盘价 ——
                    # 能走到这里说明 close_price 有限（触发条件由 close 计算），故兜底必有效。
                    if not self._is_valid_price(exit_price):
                        exit_price = close_price
                        exit_date_val = bar_date
                    trade = self._close_position(
                        entry_date, buy_price, exit_date_val, exit_price,
                        shares, f'止盈({pnl_pct:.1%})', entry_reason,
                        entry_fee_total,
                    )
                    trades.append(trade)
                    capital += shares * exit_price - trade.exit_fee
                    shares, buy_price, holding_days = 0, 0.0, 0
                    entry_fee_total = 0.0
                    equity_curve.append({'date': bar_date, 'equity': capital})
                    continue

                # 最大持仓天数
                if holding_days >= self.max_holding_days:
                    # DM-119：与止盈/止损口径统一——次日开盘价成交（原用当日收盘价，
                    # 现实中收盘后才知道超期，不可能当天收盘卖出 → 高估回测收益）
                    if i + 1 < len(kline):
                        exit_price = kline[i + 1].get('open', close_price)
                        exit_price = self._apply_slippage(exit_price, is_sell=True)
                        exit_date_val = str(kline[i + 1].get('time', ''))[:10]
                    else:
                        exit_price = self._apply_slippage(close_price, is_sell=True)
                        exit_date_val = bar_date
                    # DM-165：次根无有效报价（停牌/NaN）时退回当根收盘价 ——
                    # 能走到这里说明 close_price 有限（触发条件由 close 计算），故兜底必有效。
                    if not self._is_valid_price(exit_price):
                        exit_price = close_price
                        exit_date_val = bar_date
                    exit_fee = self._calc_sell_fee(shares * exit_price)
                    trade = self._close_position(
                        entry_date, buy_price, exit_date_val, exit_price,
                        shares, f'持仓超{self.max_holding_days}天',
                        entry_reason, entry_fee_total,
                    )
                    trades.append(trade)
                    capital += shares * exit_price - trade.exit_fee
                    shares, buy_price, holding_days = 0, 0.0, 0
                    entry_fee_total = 0.0
                    equity_curve.append({'date': bar_date, 'equity': capital})
                    continue

            # ── 检查信号 ──
            day_signals = signal_map.get(bar_date, [])
            for sig in day_signals:
                sig_type = sig.get('type', '')
                sig_indicator = sig.get('indicator', '')

                if sig_type == 'buy' and shares == 0:
                    # 次日开盘买入
                    if i + 1 < len(kline):
                        exec_bar = kline[i + 1]
                        exec_price_raw = exec_bar.get('open', close_price)
                        exec_date = str(exec_bar.get('time', ''))[:10]
                    else:
                        exec_price_raw = close_price
                        exec_date = bar_date

                    exec_price = self._apply_slippage(exec_price_raw, is_sell=False)
                    # DM-117：成交价为 0（开盘价 0=停牌/数据源异常）时除零崩溃 → 跳过该信号
                    # DM-165：同一守卫扩到 NaN/inf（NaN 不满足 <=0 会漏网，后续 int(nan) 抛异常）
                    if not self._is_valid_price(exec_price):
                        continue

                    # 计算可买股数（整手）
                    affordable = int(capital / exec_price / self.lot_size) * self.lot_size
                    if affordable <= 0:
                        continue

                    cost = affordable * exec_price
                    fee = self._calc_buy_fee(cost)
                    total_cost = cost + fee

                    if total_cost > capital:
                        affordable -= self.lot_size
                        if affordable <= 0:
                            continue
                        cost = affordable * exec_price
                        fee = self._calc_buy_fee(cost)
                        total_cost = cost + fee

                    capital -= total_cost
                    shares = affordable
                    buy_price = exec_price
                    entry_date = exec_date
                    entry_reason = sig_indicator
                    entry_fee_total = fee
                    holding_days = 0
                    break  # 每天只执行一个买入信号

                elif sig_type == 'sell' and shares > 0:
                    # 次日开盘卖出
                    if i + 1 < len(kline):
                        exec_bar = kline[i + 1]
                        exec_price_raw = exec_bar.get('open', close_price)
                        exec_date = str(exec_bar.get('time', ''))[:10]
                    else:
                        exec_price_raw = close_price
                        exec_date = bar_date

                    exec_price = self._apply_slippage(exec_price_raw, is_sell=True)
                    # DM-165：卖出价非有限（NaN/inf/0）时无法成交 → 跳过，持到下一根
                    if not self._is_valid_price(exec_price):
                        continue
                    exit_fee = self._calc_sell_fee(shares * exec_price)

                    trade = self._close_position(
                        entry_date, buy_price, exec_date, exec_price,
                        shares, sig_indicator, entry_reason, entry_fee_total,
                    )
                    trades.append(trade)
                    capital += shares * exec_price - exit_fee
                    shares, buy_price, holding_days = 0, 0.0, 0
                    entry_fee_total = 0.0
                    break  # 每天只执行一个卖出信号

            # ── 记录每日权益 ──
            # DM-165：空仓时不得把 NaN 收盘价乘进来 —— 0 * NaN = NaN 会污染整条
            # 权益曲线（max_drawdown 假报 0、to_dict 输出非法 JSON "NaN"）。
            # 持仓时若当根收盘价非有限（全 NaN / 停牌），退回最近有效价估值。
            if shares == 0:
                current_equity = float(capital)
            else:
                _px = close_price if self._is_valid_price(close_price) else last_valid_close
                current_equity = capital + shares * _px
            equity_curve.append({'date': bar_date, 'equity': round(current_equity, 2)})

        # ── 6. 未平仓处理（按最后一根 K 线收盘价）──
        if shares > 0:
            last_close = kline[-1].get('close', 0)
            # DM-165：末根收盘价非有限（全 NaN / 停牌）时退回最近有效价，避免 NaN 污染本金
            if not self._is_valid_price(last_close):
                last_close = last_valid_close
            last_date = str(kline[-1].get('time', ''))[:10]
            exit_fee = self._calc_sell_fee(shares * last_close)
            trade = self._close_position(
                entry_date, buy_price, last_date, last_close,
                shares, '回测结束平仓', entry_reason, entry_fee_total,
            )
            trades.append(trade)
            capital += shares * last_close - exit_fee
            shares, buy_price, holding_days = 0, 0.0, 0

        final_capital = capital

        # ── 7. 计算性能指标 ──
        result = self._calc_metrics(
            strategy=strategy,
            symbol=symbol,
            kline=kline,
            initial_capital=initial_capital,
            final_capital=final_capital,
            trades=trades,
            equity_curve=equity_curve,
        )

        return result

    # ── 辅助方法 ──

    @staticmethod
    def _is_valid_price(p) -> bool:
        """价格必须是【有限正数】。

        NaN / ±inf / 0 / 负数一律视为无有效报价（全 NaN 数据源、停牌 0 价、除零特例）。
        DM-165：原 buy 分支只挡 `<= 0`，漏了 NaN —— NaN<=0 为 False 会放行，
        随后 `int(capital / nan / lot_size)` 抛 "cannot convert float NaN to integer"。
        """
        return isinstance(p, (int, float)) and not isinstance(p, bool) and \
            math.isfinite(p) and p > 0

    def _apply_slippage(self, price: float, is_sell: bool = False) -> float:
        """应用滑点"""
        if is_sell:
            return round(price * (1 - self.slippage), 3)
        return round(price * (1 + self.slippage), 3)

    def _calc_buy_fee(self, amount: float) -> float:
        """计算买入费用（佣金 + 过户费）"""
        commission = max(amount * self.commission, self.min_fee)
        transfer = amount * self.transfer_fee
        return round(commission + transfer, 2)

    def _calc_sell_fee(self, amount: float) -> float:
        """计算卖出费用（佣金 + 印花税 + 过户费）"""
        commission = max(amount * self.commission, self.min_fee)
        stamp = amount * self.stamp_tax
        transfer = amount * self.transfer_fee
        return round(commission + stamp + transfer, 2)

    def _close_position(
        self,
        entry_date: str,
        entry_price: float,
        exit_date: str,
        exit_price: float,
        shares: int,
        exit_reason: str,
        entry_reason: str,
        entry_fee: float,
    ) -> Trade:
        """创建已平仓交易记录"""
        exit_fee = self._calc_sell_fee(shares * exit_price)
        pnl = (exit_price - entry_price) * shares - entry_fee - exit_fee
        pnl_pct = (exit_price - entry_price) / entry_price * 100 if entry_price > 0 else 0

        # 计算持仓天数
        holding = 0
        try:
            d1 = datetime.strptime(str(entry_date)[:10], '%Y-%m-%d')
            d2 = datetime.strptime(str(exit_date)[:10], '%Y-%m-%d')
            holding = (d2 - d1).days
        except (ValueError, TypeError):
            pass

        return Trade(
            entry_date=entry_date,
            entry_price=entry_price,
            exit_date=exit_date,
            exit_price=exit_price,
            direction='long',
            shares=shares,
            pnl=round(pnl, 2),
            pnl_pct=round(pnl_pct, 2),
            holding_days=holding,
            entry_reason=entry_reason,
            exit_reason=exit_reason,
            entry_fee=round(entry_fee, 2),
            exit_fee=round(exit_fee, 2),
        )

    def _calc_metrics(
        self,
        strategy,
        symbol: str,
        kline: list,
        initial_capital: float,
        final_capital: float,
        trades: List[Trade],
        equity_curve: List[Dict[str, Any]],
    ) -> BacktestResult:
        """计算所有回测指标"""
        total_return = final_capital - initial_capital
        total_return_pct = (total_return / initial_capital * 100) if initial_capital > 0 else 0

        # 天数
        start_date = str(kline[0].get('time', ''))[:10]
        end_date = str(kline[-1].get('time', ''))[:10]
        try:
            days = (datetime.strptime(end_date, '%Y-%m-%d') - datetime.strptime(start_date, '%Y-%m-%d')).days
        except (ValueError, TypeError):
            days = len(kline)

        annualized_return = calc_annualized_return(total_return_pct, days)

        # 交易统计
        eq_values = [p['equity'] for p in equity_curve]
        dd = calc_max_drawdown(eq_values)

        trade_pnl_list = [{'pnl': t.pnl} for t in trades]
        win_rate = calc_win_rate(trade_pnl_list)
        profit_factor = calc_profit_factor(trade_pnl_list)

        winning_trades = [t for t in trades if t.pnl > 0]
        losing_trades = [t for t in trades if t.pnl <= 0]

        avg_win = (sum(t.pnl for t in winning_trades) / len(winning_trades)) if winning_trades else 0
        avg_loss = (sum(t.pnl for t in losing_trades) / len(losing_trades)) if losing_trades else 0

        avg_holding = (sum(t.holding_days for t in trades) / len(trades)) if trades else 0

        # Sharpe / Sortino（使用每笔交易收益率）
        # 2026-10-09：传 period_days 把年化无风险利率折算到单笔周期。
        # 原实现不折算 → 单笔收益(约1.9%)永远低于年化无风险(3%) → Sharpe 恒为负，
        # 实测 macd_above_zero_cross/600036 报 -0.11 但总收益 +98.89%（符号反了）。
        trade_returns = [t.pnl_pct for t in trades]
        sharpe = calc_sharpe_ratio(trade_returns, period_days=avg_holding)
        sortino = calc_sortino_ratio(trade_returns, period_days=avg_holding)
        calmar = calc_calmar_ratio(annualized_return, dd['max_drawdown_pct'])

        # 最大连胜 / 连亏
        max_wins, max_losses, cur_wins, cur_losses = 0, 0, 0, 0
        for t in trades:
            if t.pnl > 0:
                cur_wins += 1
                cur_losses = 0
                max_wins = max(max_wins, cur_wins)
            else:
                cur_losses += 1
                cur_wins = 0
                max_losses = max(max_losses, cur_losses)

        strategy_name = getattr(strategy, 'description', '') or getattr(strategy, 'name', 'unknown')
        strategy_id = getattr(strategy, 'name', 'unknown')

        return BacktestResult(
            strategy_name=strategy_name,
            strategy_id=strategy_id,
            symbol=symbol,
            start_date=start_date,
            end_date=end_date,
            initial_capital=initial_capital,
            final_capital=round(final_capital, 2),
            total_return=round(total_return, 2),
            total_return_pct=round(total_return_pct, 2),
            annualized_return=annualized_return,
            max_drawdown=dd['max_drawdown'],
            max_drawdown_pct=dd['max_drawdown_pct'],
            sharpe_ratio=sharpe,
            sortino_ratio=sortino,
            calmar_ratio=calmar,
            win_rate=win_rate,
            profit_factor=profit_factor,
            total_trades=len(trades),
            winning_trades=len(winning_trades),
            losing_trades=len(losing_trades),
            avg_win=avg_win,
            avg_loss=avg_loss,
            avg_holding_days=avg_holding,
            max_consecutive_wins=max_wins,
            max_consecutive_losses=max_losses,
            trades=trades,
            equity_curve=equity_curve,
        )
