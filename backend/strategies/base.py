"""
策略基类和公共工具
提供指标计算、信号类型定义和策略抽象基类
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import List, Dict, Any, Optional
import numpy as np


# ============================================================
# 信号类型与数据结构
# ============================================================

class SignalType(Enum):
    BUY = 'buy'
    SELL = 'sell'
    HOLD = 'hold'


@dataclass
class Signal:
    date: str
    type: str  # 'buy' | 'sell'
    indicator: str
    price: float
    strategy: str
    color: str = ''
    # 可选扩展字段
    extra: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = {
            'date': self.date,
            'type': self.type,
            'indicator': self.indicator,
            'price': self.price,
            'strategy': self.strategy,
            'color': self.color,
        }
        if self.extra:
            d.update(self.extra)
        return d


# ============================================================
# 指标计算（从 strategy.py 原样迁移）
# ============================================================

def sma(data, period):
    result = np.full(len(data), np.nan)
    if len(data) < period:
        return result
    cumsum = np.cumsum(data)
    cumsum[period:] = cumsum[period:] - cumsum[:-period]
    result[period - 1:] = cumsum[period - 1:] / period
    return result


def ema(data, period):
    result = np.zeros(len(data))
    alpha = 2 / (period + 1)
    if len(data) >= period:
        result[period - 1] = np.mean(data[:period])
        for i in range(period, len(data)):
            result[i] = alpha * data[i] + (1 - alpha) * result[i - 1]
    else:
        result[0] = data[0]
        for i in range(1, len(data)):
            result[i] = alpha * data[i] + (1 - alpha) * result[i - 1]
    return result


def kdj(high, low, close, k_period=9, d_period=3):
    # M53：滚动窗口 min/max 由逐根 Python 切片改为 sliding_window_view 批量归约
    # （min/max 为精确运算，结果与原逐根 `low[i-k+1:i+1].min()` **逐位相同**；
    #  仅递归部分保留循环——KDJ 平滑本质是递推，无法向量化且非瓶颈）。
    high = np.asarray(high, dtype=np.float64)
    low = np.asarray(low, dtype=np.float64)
    close = np.asarray(close, dtype=np.float64)
    n = len(close)
    k_vals = np.full(n, np.nan)
    d_vals = np.full(n, np.nan)
    k_vals[k_period - 1] = 50.0
    d_vals[k_period - 1] = 50.0
    if n >= k_period:
        _low_win = np.lib.stride_tricks.sliding_window_view(low, k_period)   # 行 j = low[j:j+k]
        _high_win = np.lib.stride_tricks.sliding_window_view(high, k_period)
        _low_n = _low_win.min(axis=-1)
        _high_n = _high_win.max(axis=-1)
        for i in range(k_period, n):
            j = i - k_period + 1                  # 窗口 low[i-k+1:i+1] ↔ 行 j
            low_n = _low_n[j]
            high_n = _high_n[j]
            if high_n != low_n:
                rsv = (close[i] - low_n) / (high_n - low_n) * 100
            else:
                rsv = 50.0
            k_vals[i] = 2 / 3 * k_vals[i - 1] + 1 / 3 * rsv
            d_vals[i] = 2 / 3 * d_vals[i - 1] + 1 / 3 * k_vals[i]
    return k_vals, d_vals


def rsi(close, period=14):
    # M53：涨跌幅 gains/losses 由逐根 if 循环改为 np.where 批量（结果同原值；
    #  change==0 时原写 losses[i]=-change=+0.0，两者算术等价）；
    #  平滑部分保留循环（Wilder EMA 递推，无法向量化且非瓶颈）。
    close = np.asarray(close, dtype=np.float64)
    n = len(close)
    rsi_arr = np.full(n, np.nan)
    gains = np.zeros(n)
    losses = np.zeros(n)
    if n > 1:
        change = close[1:] - close[:-1]
        gains[1:] = np.where(change > 0, change, 0.0)
        losses[1:] = np.where(change < 0, -change, 0.0)
    avg_gain = np.mean(gains[1:period + 1])
    avg_loss = np.mean(losses[1:period + 1])
    if avg_loss == 0:
        rsi_arr[period] = 100
    else:
        rsi_arr[period] = 100 - 100 / (1 + avg_gain / avg_loss)
    for i in range(period + 1, n):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
        if avg_loss == 0:
            rsi_arr[i] = 100
        else:
            rsi_arr[i] = 100 - 100 / (1 + avg_gain / avg_loss)
    return rsi_arr


def boll(data, period=20, std_dev=2):
    # M53：滚动标准差由逐根 `np.std(data[i-p+1:i+1])` Python 循环改为
    # sliding_window_view(...).std(axis=-1)。二者同为 numpy pairwise 归约、
    # 同一窗口同一算法 → 结果**逐位相同**（护栏 A1 断言）。
    data = np.asarray(data, dtype=np.float64)
    mid = sma(data, period)
    n = len(data)
    std = np.full(n, np.nan)
    if n >= period:
        _win = np.lib.stride_tricks.sliding_window_view(data, period)
        std[period - 1:] = _win.std(axis=-1)
    upper = mid + std_dev * std
    lower = mid - std_dev * std
    return upper, mid, lower


# ============================================================
# 交叉检测工具
# ============================================================

def cross_up(fast, slow, i):
    """fast 上穿 slow"""
    return (not np.isnan(fast[i]) and not np.isnan(slow[i]) and
            not np.isnan(fast[i - 1]) and not np.isnan(slow[i - 1]) and
            fast[i] > slow[i] and fast[i - 1] <= slow[i - 1])


def cross_down(fast, slow, i):
    """fast 下穿 slow"""
    return (not np.isnan(fast[i]) and not np.isnan(slow[i]) and
            not np.isnan(fast[i - 1]) and not np.isnan(slow[i - 1]) and
            fast[i] < slow[i] and fast[i - 1] >= slow[i - 1])


# ============================================================
# 预计算指标数据容器
# ============================================================

class IndicatorData:
    """预计算的指标缓存，避免重复计算"""

    def __init__(self, kline_data):
        self.close = np.array([k['close'] for k in kline_data], dtype=np.float64)
        self.high = np.array([k['high'] for k in kline_data], dtype=np.float64)
        self.low = np.array([k['low'] for k in kline_data], dtype=np.float64)
        self.open_prices = np.array([k['open'] for k in kline_data], dtype=np.float64)
        self.volume = np.array([k['volume'] for k in kline_data], dtype=np.float64)
        self.dates = [k['time'] for k in kline_data]
        self.n = len(self.close)

        # 均线
        self.ma5 = sma(self.close, 5)
        self.ma10 = sma(self.close, 10)
        self.ma20 = sma(self.close, 20)
        self.ma30 = sma(self.close, 30)
        self.ma60 = sma(self.close, 60) if self.n >= 60 else np.full(self.n, np.nan)

        # EMA
        self.ema8 = ema(self.close, 8)
        self.ema13 = ema(self.close, 13)
        self.ema21 = ema(self.close, 21)
        self.ema34 = ema(self.close, 34)
        self.ema55 = ema(self.close, 55)
        self.ema12 = ema(self.close, 12)
        self.ema26 = ema(self.close, 26)

        # MACD
        self.dif = self.ema12 - self.ema26
        self.dea = ema(self.dif, 9)
        self.macd_hist = (self.dif - self.dea) * 2

        # KDJ
        self.k_vals, self.d_vals = kdj(self.high, self.low, self.close, 9, 3)

        # RSI
        self.rsi = rsi(self.close, 14)

        # 布林带
        self.bb_upper, self.bb_mid, self.bb_lower = boll(self.close, 20, 2)


# ============================================================
# 策略抽象基类
# ============================================================

class Strategy(ABC):
    """策略基类，所有具体策略必须继承此类"""
    name: str = ''
    description: str = ''
    category: str = ''
    color: str = ''
    params: Dict[str, Any] = {}
    weight: float = 0.5

    @abstractmethod
    def evaluate(self, indicators: IndicatorData, scan_start: int) -> List[dict]:
        """
        在预计算指标上运行策略，返回信号列表。
        每个信号是一个 dict，格式与原 strategy.py 一致：
        {'date': ..., 'type': 'buy'|'sell', 'indicator': ..., 'price': ..., 'strategy': ..., 'color': ...}
        """
        ...

    def to_dict(self) -> dict:
        return {
            'id': self.name,
            'name': self.description.split('，')[0] if self.description else self.name,
            'category': self.category,
            'enabled': True,
            'params': self.params,
            'description': self.description,
            'color': self.color,
        }
