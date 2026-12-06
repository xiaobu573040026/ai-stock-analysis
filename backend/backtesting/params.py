"""回测参数校验（DM-850 / DM-851）

背景（2026-12-06 实测）：
  · `POST /api/backtest/run` 的 `params` 里传 `null` → `float(None)` TypeError → 500；
  · 传 `stop_loss_pct = -0.05` / `max_holding_days = -1` → 阈值条件恒真，
    每笔立刻「止损/超期」平仓，返回 200 但结论荒谬（-2.85% / 4 笔 / 25% 胜率）；
  · 传 `commission = -1` → 每笔交易倒赚手续费，结果被静默美化；
  · `POST /api/stock/backtest` 传 `initial_capital = 0` → `float division by zero` 500；
    传 `-100000` → 200，负本金「不亏钱」（收益 0%）。

原则：**非法入参必须在入口拒绝并给出可读原因**，绝不静默算出错误数字。
本模块是唯一真相源，路由层与 `BacktestEngine.__init__` 共用同一套判据。
"""

import math


class ParamError(ValueError):
    """参数非法。继承 ValueError，使既有 `except ValueError → 400` 分支自动生效。"""


# 资金上限：1 万亿（远超任何个人/组合回测，用于挡住 1e308 这类溢出值）
MAX_CAPITAL = 1e12
# 止损/止盈比例上限：止损 100%（= 永不止损），止盈 1000%
MAX_STOP_LOSS = 1.0
MAX_TAKE_PROFIT = 10.0
# 费率上限：10%（A 股实际佣金 0.03%、印花税 0.05%，10% 是极端压力测试的边界）
MAX_FEE = 0.1
# 最大持仓天数上限：2000 个交易日（约 8 年）
MAX_HOLDING_DAYS = 2000

_FEE_KEYS = ('commission', 'stamp_tax', 'slippage', 'min_fee', 'transfer_fee')


def _to_float(value, name):
    """把入参转成有限浮点；None / 空串视为「未提供」返回 None。"""
    if value is None or (isinstance(value, str) and value.strip() == ''):
        return None
    if isinstance(value, bool):
        raise ParamError(f'{name} 必须是数字，收到布尔值 {value}')
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise ParamError(f'{name} 必须是数字，收到 {value!r}')
    if not math.isfinite(v):
        raise ParamError(f'{name} 必须是有限数字，收到 {value!r}')
    return v


def parse_capital(value, default=100000.0, name='initial_capital'):
    """初始资金：必须 > 0 且 <= MAX_CAPITAL。"""
    v = _to_float(value, name)
    if v is None:
        return float(default)
    if v <= 0:
        raise ParamError(f'{name} 必须大于 0，收到 {v:g}')
    if v > MAX_CAPITAL:
        raise ParamError(f'{name} 超出合理上限 {MAX_CAPITAL:,.0f}，收到 {v:,.0f}')
    return v


def parse_ratio(value, default, name, upper):
    """比例类阈值：必须落在 (0, upper]。0 或负数会让「≤ -阈值」这类条件恒真。"""
    v = _to_float(value, name)
    if v is None:
        return float(default)
    if v <= 0:
        raise ParamError(f'{name} 必须大于 0，收到 {v:g}（0 或负数会让阈值条件恒真）')
    if v > upper:
        raise ParamError(f'{name} 超出上限 {upper:g}，收到 {v:g}')
    return v


def parse_fee(value, default, name):
    """费率：必须落在 [0, MAX_FEE]。负数等于每笔倒赚手续费。"""
    v = _to_float(value, name)
    if v is None:
        return float(default)
    if v < 0:
        raise ParamError(f'{name} 不能为负，收到 {v:g}（负费率等于交易倒赚手续费）')
    if v > MAX_FEE:
        raise ParamError(f'{name} 超出上限 {MAX_FEE:g}，收到 {v:g}')
    return v


def parse_int(value, default, name, lo, hi):
    """整数类参数：必须落在 [lo, hi]，且不得带小数。"""
    v = _to_float(value, name)
    if v is None:
        return int(default)
    if v != int(v):
        raise ParamError(f'{name} 必须是整数，收到 {v:g}')
    iv = int(v)
    if iv < lo or iv > hi:
        raise ParamError(f'{name} 必须在 [{lo}, {hi}] 区间，收到 {iv}')
    return iv


def parse_engine_kwargs(params, engine_kwargs: dict):
    """把请求体 params 里的引擎参数逐项校验后合并进 engine_kwargs。

    Args:
        params: 请求里的 params（dict，可能为空）
        engine_kwargs: 目标字典（原地写入）

    Raises:
        ParamError: 任一项非法
    """
    if not isinstance(params, dict):
        raise ParamError('params 必须为 JSON 对象')

    if 'stop_loss_pct' in params:
        engine_kwargs['stop_loss_pct'] = parse_ratio(
            params['stop_loss_pct'], 0.08, 'stop_loss_pct', MAX_STOP_LOSS)
    if 'take_profit_pct' in params:
        engine_kwargs['take_profit_pct'] = parse_ratio(
            params['take_profit_pct'], 0.20, 'take_profit_pct', MAX_TAKE_PROFIT)
    if 'max_holding_days' in params:
        engine_kwargs['max_holding_days'] = parse_int(
            params['max_holding_days'], 20, 'max_holding_days', 1, MAX_HOLDING_DAYS)
    for key in ('commission', 'stamp_tax', 'slippage'):
        if key in params:
            engine_kwargs[key] = parse_fee(params[key], 0.0, key)
    return engine_kwargs
