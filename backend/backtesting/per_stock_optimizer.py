# -*- coding: utf-8 -*-
"""Per-stock 策略寻优器 —— 针对单只股票搜索最优策略组合与参数。

2026-10-09 新建。直接对应用户需求：
    「通过 AI 或机器学习的方式，针对每个股票进行压力回测模拟测试的过程来调整学习，
      得出更好的策略分析组合，或者演变出针对某个股票的策略分析组合」

与前面几个模块的关键区别
------------------------
`stress_test` / `adaptive_strategy` 回答的是「**这些信号有没有预测能力**」——
结论是没有。本模块回答的是完全不同的问题：

    「**给定一个必须交易的场景，每只股票用哪套规则、什么参数，收益/回撤最好？**」

这是**搜索优化**问题，不是**统计推断**问题。目标函数不同：
    统计推断：方向对不对（accuracy）
    搜索优化：钱赚得多、亏得少（收益 / 回撤 / 交易频率）

核心设计
--------
1. **fitness = 多目标**：收益、夏普、最大回撤、交易次数。用户可调权重。
2. **搜索算法**：随机搜索 + 局部爬山 + 遗传式交叉（适应度选择），无需 ML 框架。
3. **PIT 严格**：walk-forward 切分，训练段选参数、测试段验证，杜绝前视偏差。
4. **不预设 buy/sell 对称**：买点与卖点可分别指定不同策略集合 ——
   实测发现卖点与买点特性不同（见模块 docstring 的市场实测数据）。

市场实测背景（2026-10-09，150 只股票 × 约 28 年，39.9 万个 SELL 信号）
    · SELL 信号后 T+1 平均 +0.02%、T+10 +0.50% → **卖出的时机中性**
    · 卖点的「最高点」43% 落在信号当天、59% 落在当天+次日
    · 结论：**卖出需要的是「减仓纪律」而不是「更准的卖点」** ——
      所以本模块把「何时平仓」显式做成可搜参数（持有天数、止盈止损、ATR 通道）。
"""
from __future__ import annotations

import math
import os
import random
import sys
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from .metrics import TRADING_DAYS_PER_YEAR

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

# T10（2026-10-10）：backtest 空手性优化用的共享空集合。
# 原代码 `signals.get(i, set())` 每根 bar 都新建一个空 set —— 一次回测 ~3500 根
# → 3500 次无谓分配；全链路 1231 次回测累计 ~4.4M 次。改用模块级 frozenset 单例：
# `frozenset() & set(x)` 返回 set，语义与 `set() & set(x)` 完全一致（逐位相同）。
_EMPTY_SET = frozenset()

# T141（2026-10-11）：search 的爬山精英数默认值。提为**模块常量单一来源**，
# 供 evolve 计算 DSR 的 n_trials 声明上界（n_random + elite×n_hill + n_evol）时引用，
# 避免将来改默认值时两处漂移。背景：evolve 原声明 n_trials=n_random+n_hill+n_evol(=130)
# 漏算爬山（search 对 TOP `elite` 个创始各做 n_hill 步变异）→ 少报 ≈1.95×（T140 实测）。
SEARCH_DEFAULT_ELITE = 6


# ══════════════════════════════════════════════════════════════════
#  一、交易成本与执行模型
# ══════════════════════════════════════════════════════════════════

@dataclass
class CostModel:
    """A股交易成本（2026 年常见费率量级）。"""
    commission: float = 0.00025      # 佣金 万2.5（双边）
    stamp_tax: float = 0.0005        # 印花税 万5（仅卖出）
    slippage: float = 0.001          # 滑点 万1（双边）
    min_commission: float = 5.0      # 单笔最低佣金 5 元

    def round_trip_cost(self, price: float, shares: float = 1.0) -> float:
        """一次完整买卖的成本（相对比例）。"""
        buy = self.commission + self.slippage
        sell = self.commission + self.slippage + self.stamp_tax
        return buy + sell


# ══════════════════════════════════════════════════════════════════
#  二、策略组合（基因）
# ══════════════════════════════════════════════════════════════════

# 策略 ID → 中文名缓存（registry 的 name 属性本身就是英文 ID，中文名在
# services.strategy.STRATEGIES 的 'name' 字段里）。
# 放模块级而非 dataclass 字段：dataclass 拒绝可变默认值。
_LABEL_CACHE: Dict[str, str] = {}


@dataclass
class StrategyCombo:
    """一只股票的一套「策略配方」。

    buy_strategies : 允许触发买入的策略集合（空 = 不做买入）
    sell_strategies: 允许触发卖出的策略集合（空 = 只靠止盈止损/持有到期）
    hold_days      : 最长持有交易日数（0 = 不限）
    take_profit    : 止盈比例（0 = 关闭）
    stop_loss      : 止损比例（0 = 关闭）
    atr_channel   : ATR 通道离场倍数（0 = 关闭）；用 N 倍 ATR 从持仓期最高价回落触发
    """
    buy_strategies: Tuple[str, ...] = ()
    sell_strategies: Tuple[str, ...] = ()
    hold_days: int = 0
    take_profit: float = 0.0
    stop_loss: float = 0.0
    atr_channel: float = 0.0
    # 2026-09-10 修正：原设计用 buy_strategies=('__never__',) 哨兵表示「永不开仓」，
    # 但「空 buy_strategies = 满仓持有」这个修复让哨兵也等不到买点 → 永不开仓 → 收益恒为 0，
    # 导致 compare_benchmarks 的「空仓/仅止损/仅持N日」三个基准全部退化为空仓，归因失效。
    # 改为显式开关。
    allow_entry: bool = True          # False = 永不开仓（空仓基准）

    def key(self) -> Tuple:
        return (tuple(sorted(self.buy_strategies)),
                tuple(sorted(self.sell_strategies)),
                self.hold_days, self.take_profit, self.stop_loss, self.atr_channel,
                self.allow_entry)

    def describe(self) -> str:
        b = '+'.join(self.label_of(x) for x in self.buy_strategies) or '—'
        s = '+'.join(self.label_of(x) for x in self.sell_strategies) or '—'
        exits = []
        if self.hold_days: exits.append(f'持≤{self.hold_days}日')
        if self.take_profit: exits.append(f'止盈{self.take_profit*100:.0f}%')
        if self.stop_loss: exits.append(f'止损{self.stop_loss*100:.0f}%')
        if self.atr_channel: exits.append(f'ATR×{self.atr_channel:.1f}')
        e = '+'.join(exits) or '仅信号'
        if not self.allow_entry:
            return '空仓不动（基准）'
        return f'买[{b}] 卖[{s}] 出场[{e}]'

    @classmethod
    def label_of(cls, strategy_id: str) -> str:
        """策略 ID → 中文名。用户看不懂 macd_above_zero_cross 这种英文 ID。

        2026-09-10 实测踩坑：先试 `registry.get(id).name`，但那个 name 存的就是英文 ID
        （class 属性 name='macd_cross'），不是中文。中文名在 services.strategy.STRATEGIES。
        """
        if strategy_id == 'chan_bsp':
            return '缠论买卖点'
        if strategy_id in _LABEL_CACHE:
            return _LABEL_CACHE[strategy_id]
        try:
            from backend.services.strategy import STRATEGIES
            entry = STRATEGIES.get(strategy_id) or {}
            cn = entry.get('name') or entry.get('description') or strategy_id
            _LABEL_CACHE[strategy_id] = str(cn)
            return str(cn)
        except Exception:
            return strategy_id


# ══════════════════════════════════════════════════════════════════
#  三、单股票回测引擎
# ══════════════════════════════════════════════════════════════════

@dataclass
class BacktestResult:
    # ⚠️ 口径警告（T36，2026-10-10）：`total_return` 字段名是「区间收益」语义，但当回测
    #     跨度 > 12 个交易日（yrs>0.05）时，backtest() 会把它**覆盖成「年化收益」**
    #     （`equity**(1/yrs)-1`，244 交易日/年）—— 名实不符，已致 DM-154 / DM-157 两次误用。
    #     需要**区间（累计）收益**时请读 `period_return`（下方新增），**不要读 total_return**。
    #     需要年化时读 total_return（或对 period_return 幂年化）。生产消费方（component_audit /
    #     cpcv / rigor_audit / walk_forward / compare_benchmarks）全部按**年化**消费 —— 勿假定区间。
    total_return: float = 0.0          # ⚠️ bars>12 时为年化；区间值见 period_return
    period_return: float = 0.0         # 区间（累计）收益 = equity-1，始终区间口径（T36 新增）
    win_rate: float = 0.0
    trades: int = 0
    max_drawdown: float = 0.0
    sharpe: float = 0.0
    avg_hold_days: float = 0.0
    equity_curve: List[float] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    # DM-134 可执行性：被涨跌停阻断的入场/出场次数。
    # 与 trades 分开计 —— 阻断次数本身是信息（信号经常撞涨停 → 该策略实盘难执行）。
    blocked_entry: int = 0
    blocked_exit: int = 0

    def period_return_of(self, bars: int, periods_per_year: int = TRADING_DAYS_PER_YEAR) -> float:
        """从 `total_return`（可能是年化）反推区间（累计）收益 —— 与 backtest() 内部幂年化互逆。

        T36 提供的纯 helper：当只有 `total_return` 可用、又需要区间口径时调用，避免各处
        各写一遍 `(1+ann)**yrs - 1`（cpcv.py 里曾手写过一遍）。`period_return` 字段已直接给出
        同一数值，优先直接读字段；本方法用于「手上只有 total_return 值」的场景。
        """
        yrs = max(bars, 0) / float(periods_per_year)
        if yrs <= 0.05:
            return self.total_return                 # 未触发年化 → total_return 即区间值
        return (1.0 + self.total_return) ** yrs - 1.0

    def fitness(self, w_ret: float = 1.0, w_dd: float = 1.0,
                w_trade: float = 0.02, w_sharpe: float = 0.3) -> float:
        """多目标适应度。回撤以负号计入（越小越好 → 惩罚越大）。"""
        return (w_ret * self.total_return
                + w_dd * self.max_drawdown          # max_drawdown 为负数
                + w_trade * min(self.trades, 200) / 200
                + w_sharpe * self.sharpe)


def limit_pct_of(code: str, is_st: bool = False) -> float:
    """按代码前缀返回涨跌停幅度（DM-134）。

    实测依据：000651 抽查 6 个涨幅≈10% 的日子，5 个 close 精确等于 round(前收×1.1, 2)
    （另 1 个为 1997 年早期数据，当时规则不同），确认主板 10% + 四舍五入到分。
    本项目 kline 无股票名称字段，ST 需调用方显式告知，默认不判 ST。
    """
    c = str(code).strip().lower()
    for p in ('sh', 'sz', 'bj'):
        if c.startswith(p):
            c = c[len(p):]
            break
    c = c.zfill(6)
    if c.startswith(('688', '689')):
        return 0.20                      # 科创板
    if c.startswith(('300', '301')):
        return 0.20                      # 创业板
    if c.startswith(('8', '4', '920')):
        return 0.30                      # 北交所
    if is_st:
        return 0.05
    return 0.10                          # 主板/中小板


def board_state(high: float, low: float, close: float,
                prev_close: Optional[float], limit_pct: float) -> int:
    """判断该 bar 是否被一字板封死（DM-134）。

    返回  1 = 一字涨停（买不进）  -1 = 一字跌停（卖不出）  0 = 可正常成交

    口径说明：只有【一字板】（high == low，全天一个价）才判定为无法成交。
    盘中打开过的涨跌停（high != low）可以成交 —— 那是真实可交易的情形，
    判成不可成交会低估交易频率、反向失真。
    """
    if prev_close is None or prev_close <= 0:
        return 0
    if high != low:                      # 有波动 → 能成交
        return 0
    # 用 98% 幅度做容差：涨跌停价四舍五入到分，且一字板涨幅不可能明显低于上限
    if close >= prev_close * (1.0 + limit_pct * 0.98):
        return 1
    if close <= prev_close * (1.0 - limit_pct * 0.98):
        return -1
    return 0


def backtest(kline: Sequence[dict],
             combo: StrategyCombo,
             buy_signals: Dict[int, set],
             sell_signals: Dict[int, set],
             atr: Optional[Sequence[float]] = None,
             cost: Optional[CostModel] = None,
             start_idx: int = 120,
             signal_lag: int = 0,
             code: str = '',
             limit_check: bool = False) -> BacktestResult:
    """在单只股票的历史上回测一个策略组合。

    buy_signals / sell_signals: {bar_index: {strategy_id, ...}}
    atr: 与 kline 等长的 ATR 序列（atr_channel > 0 时必需）
    signal_lag: 信号出现后延迟 N 根K线才执行（DM-133 前视校正）。
        0 = 信号当日收盘成交（原行为，隐含"当日收盘即知信号"假设）。
        ≥1 = 信号出现后第 N 根才成交 —— 逼近实盘：收盘后看到信号，次日才能下单。
        实测（tools/research/quant_lag_cost.py）：缠论信号日 100% 是局部极值点，
        lag=1 时 80% 的信号成本变差、均值 +1.65%；lag=3 均值 +4.58%。
        故 lag=0 的回测对"信号日=极值点"类策略系统性偏乐观。
    code: 股票代码，用于推断涨跌停幅度（limit_check=True 时必需）。
    limit_check: 是否启用一字板不可成交约束（DM-134）。
        True = 一字涨停买不进 / 一字跌停卖不出（A股硬约束，回测必须建模）。
        False = 原行为（任何价格都能成交，隐含无限流动性假设）。
        实测（tools/research/audit_executability.py）：600036 一个含缠论买点的组合，
        开启后收益 +5.00% → +3.44%，被阻断入场 4 次。
    """
    cost = cost or CostModel()
    n = len(kline)
    if n < start_idx + 20:
        return BacktestResult(errors=['K线过短'])
    # 执行索引：信号在 i-signal_lag 产生，在第 i 根成交。lag=0 时 sig_i == i（原行为）。
    _lag = max(0, int(signal_lag))
    _limit = limit_pct_of(code) if (limit_check and code) else 0.0

    # T10（2026-10-10）：把每次 bar 都要重建的量提到循环外（语义等价，逐位相同）。
    # 原写法在循环体内 `& set(combo.sell_strategies)` / `.get(sig_i, set())`，
    # 每根 bar 构造一次 set —— 一次回测 ~3500 根。提到循环外后：
    #   · 结果完全不变（集合运算、空集默认值与原来一致）
    #   · 实测 002583 单次回测 4.70ms → 3.83ms（−18.5%）
    _bset = set(combo.buy_strategies)
    _sset = set(combo.sell_strategies)
    _no_buy = not _bset                    # 等价于 `not combo.buy_strategies`

    rt = cost.round_trip_cost(0.0)          # 比例形式，与价格无关
    equity = 1.0
    peak = 1.0
    curve = [equity]
    trades = 0
    wins = 0
    blocked_entry = 0        # DM-134：一字涨停错过的入场
    blocked_exit = 0         # DM-134：一字跌停错过的出场
    holds: List[int] = []
    pos = 0.0            # 持仓价，0 = 空仓
    entry_i = -1
    entry_eq = 1.0
    peak_since_entry = 0.0

    for i in range(start_idx, n):
        c = float(kline[i]['close'])
        hi = float(kline[i]['high'])
        lo = float(kline[i]['low'])
        pc = float(kline[i - 1]['close']) if i > 0 else None
        sig_i = i - _lag                             # DM-133：信号产生索引（lag 前）
        _bs = board_state(hi, lo, c, pc, _limit) if _limit else 0   # DM-134 一字板

        if pos > 0:                                   # ---- 持仓中 ----
            if hi > peak_since_entry:
                peak_since_entry = hi
            exit_now = False
            if combo.sell_strategies and (sell_signals.get(sig_i, _EMPTY_SET) & _sset):
                exit_now = True
            if combo.hold_days and (i - entry_i) >= combo.hold_days:
                exit_now = True
            if combo.take_profit and c >= entry_i and (c / pos - 1) >= combo.take_profit:
                exit_now = True
            if combo.stop_loss and pos and (c / pos - 1) <= -combo.stop_loss:
                exit_now = True
            if combo.atr_channel and atr and i < len(atr) and atr[i]:
                if c <= peak_since_entry - combo.atr_channel * atr[i]:
                    exit_now = True
            if exit_now:
                # DM-134：一字跌停卖不出 → 本次不卖，继续持有（下一根自然重判）。
                # 这是"顺延"而非"取消"：持仓还在，下一根若仍满足出场条件会再触发。
                if _bs == -1:
                    blocked_exit += 1
                else:
                    gross = (c * (1 - cost.slippage)) / (pos * (1 + cost.slippage)) - 1 \
                            - (cost.commission + cost.stamp_tax)
                    equity *= (1 + gross)
                    holds.append(i - entry_i)
                    if equity > entry_eq:
                        wins += 1
                    trades += 1
                    pos = 0.0
                    entry_i = -1
                    peak_since_entry = 0.0

        else:                                          # ---- 空仓 ----
            # 2026-10-09 修正（关键）：空 buy_strategies 时原本永不建仓 → 「买入持有基准」
            # 跑出 +0.00%/回撤0%，使所有结果失去参照。改为：**无买点约束即视为满仓持有**，
            # 这样 StrategyCombo() 就是真正的 buy&hold 基准。
            # 若要「空仓不动」，用 buy_strategies=('__never__',) 这种不可能命中的哨兵值。
            if combo.allow_entry and                     (_no_buy or
                     (buy_signals.get(sig_i, _EMPTY_SET) & _bset)):
                # DM-134：一字涨停买不进 → 本次信号作废（不挂单）。
                # 选"作废"而非"顺延"：涨停说明已启动，追进去与信号本意（低吸）相反，
                # 顺延等于替策略做了"追涨"决定，是替用户预设答案。
                if _bs == 1:
                    blocked_entry += 1
                else:
                    pos = c * (1 + cost.slippage) * (1 + cost.commission)
                    entry_i = i
                    entry_eq = equity
                    peak_since_entry = c

        # 2026-10-09 修正（关键记账设计缺陷）：原实现只在【平仓那一刻】更新 equity，
        # 持仓期间 curve 一直是旧值 → 基准 buy&hold 的 curve 几乎水平，
        # 回撤/夏普全算成 0，回测结果完全失真。
        # 正确做法：equity = 现金 + 持仓市值，每根 bar 重算。
        #   cash : 已实现盈亏后的净值（不持仓时 = equity）
        #   pos  : 持仓成本价；持仓市值 = equity / pos * c * (1-slippage)
        if pos > 0:
            mark = c * (1 - cost.slippage)
            curve.append((equity / pos) * mark)
        else:
            curve.append(equity)

    # 2026-10-09 修正（关键记账 bug）：循环结束时若仍持仓，equity 从未反映这段涨跌
    # → 任何「买入持有」类组合都跑出 +0.00%/回撤0%，基准失去意义。
    # 改为按最后一根收盘强制平仓，把未实现的盈亏计入 equity 与 trade 统计。
    if pos > 0:
        c_last = float(kline[-1]['close'])
        gross = (c_last * (1 - cost.slippage)) / (pos * (1 + cost.slippage)) - 1                 - (cost.commission + cost.stamp_tax)
        equity *= (1 + gross)
        holds.append(n - 1 - entry_i)
        if equity > entry_eq:
            wins += 1
        trades += 1
        pos = 0.0

    res = BacktestResult()
    res.trades = trades
    res.blocked_entry = blocked_entry
    res.blocked_exit = blocked_exit
    res.win_rate = wins / trades if trades else 0.0
    res.avg_hold_days = sum(holds) / len(holds) if holds else 0.0
    res.equity_curve = curve
    # 年化（按每年约 TRADING_DAYS_PER_YEAR=244 交易日，口径见 metrics.py）
    bars = len(curve)
    # T36：period_return 始终是区间（累计）收益 = equity-1，与 total_return 的年化口径分开存。
    res.period_return = equity - 1.0
    if bars > 1 and equity > 0:
        res.total_return = equity - 1.0
        yrs = bars / float(TRADING_DAYS_PER_YEAR)
        if yrs > 0.05:
            res.total_return = equity ** (1.0 / yrs) - 1.0    # 年化收益（区间值另见 period_return）
    # 2026-10-09 修正：原来 peakv 从 max(curve) 起算 → 首次下跌就算不回撤。
    # 正确做法：peakv 从 1.0（初始净值）起，逐点更新，回撤=(v-peakv)/peakv。
    mdd = 0.0
    peakv = curve[0] if curve else 1.0
    for v in curve:
        if v > peakv:
            peakv = v
        if peakv > 0:
            dd = (v - peakv) / peakv
            if dd < mdd:
                mdd = dd
    res.max_drawdown = mdd
    rets = [curve[k + 1] / curve[k] - 1 for k in range(len(curve) - 1) if curve[k] > 0]
    if len(rets) > 5:
        mu = sum(rets) / len(rets)
        sd = math.sqrt(sum((r - mu) ** 2 for r in rets) / (len(rets) - 1))
        if sd > 0:
            res.sharpe = (mu / sd) * math.sqrt(TRADING_DAYS_PER_YEAR)
    return res


# ══════════════════════════════════════════════════════════════════
#  四、信号预计算（一次算好，多次搜索复用）
# ══════════════════════════════════════════════════════════════════

def prepare_symbol(kline: Sequence[dict], all_strategies: Optional[List[str]] = None,
                   code: Optional[str] = None) -> Dict:
    """把一只股票的信号/ATR 预计算成搜索可复用的紧凑结构。

    code: 股票代码（DM-150 新增）。**强烈建议显式传入** —— 因为缓存 CSV
        存在两套格式：一套只有 time/OHLCV（如 600036/000001），另一套含
        「股票代码」列（如 002583）。只靠 kline 字段推断会在第一套格式上失败，
        导致缠论静默不接入（这就是 DM-150 那个 P0 bug 的形态）。
        显式传入时它与 kline 内容无关，永远可靠。
    """
    from backend.services.strategy import detect_signals_by_strategies
    sigs = detect_signals_by_strategies(kline, all_strategies, scan_window=len(kline))
    buy: Dict[int, set] = {}
    sell: Dict[int, set] = {}
    # 2026-10-09 修正：原实现对每个信号做一次 O(n) 线性查找 → 8000 根K线实测 8.1 秒
    # （信号约 4000 个 × 8000 次比较 = 3200 万次）。改为先建 date→index 字典，O(1) 查找。
    d2i = {str(k['time'])[:10]: i for i, k in enumerate(kline)}
    for s in sigs:
        d = str(s.get('date', ''))[:10]
        idx = d2i.get(d)
        if idx is None:
            continue
        (buy if s['type'] != 'sell' else sell).setdefault(idx, set()).add(str(s.get('strategy')))
    atr = _atr(kline, 14)
    out = {'kline': kline, 'buy': buy, 'sell': sell, 'atr': atr}

    # 2026-09-10：接入缠论买卖点作为可选策略（用户实际用法：买入用缠论找点位）。
    # 用 force=False 走 chan_service 的模块级缓存（实测 0ms vs force=True 1601ms）——
    # 进化引擎会对同一只股票重复评估几十个组合，不能每次重算。
    #
    # ⚠️⚠️ 2026-10-09 修复 P0 bug（DM-150）：
    # 原写法 `code = kline[0].get('code')` —— 但本项目 CSV 的列名是「股票代码」
    # （实测 keys: time/股票代码/open/close/...），取 'code' 恒为 None
    # → 整个 attach_chan 分支从未执行 → **缠论从未进入过任何策略进化搜索**。
    #
    # 危害不只是"少一个策略"：SearchSpace 里含 chan_bsp，
    # 但信号池里没有它 → 选中 chan_bsp 的组合 = 永不开仓 = 收益恒 0，
    # 在下跌区间会被寻优误判成"好组合"，污染寻优结果与安慰剂检验。
    #
    # 修法：兼容多种字段名，并规范成 6 位纯数字（chan 服务内部按此缓存）。
    try:
        from backend.strategies.chan_bsp import attach_chan, chan_signal_stats
        # 优先级：显式传入的 code > kline 字段推断（两套缓存格式都兼容）
        _raw = None
        if code is not None and str(code).strip():
            _raw = str(code).strip()
        elif isinstance(kline[0], dict):
            for _k in ('code', '股票代码', 'ts_code', 'symbol'):
                _v = kline[0].get(_k)
                # 注意 np.nan：CSV 空单元格读出来是 float('nan')，不是 None
                if _v is not None and str(_v).strip() and str(_v).lower() != 'nan':
                    _raw = str(_v).strip()
                    break
        if _raw:
            # 去市场前缀 + 只留数字 + 补零到 6 位
            # （002583 的 CSV 里「股票代码」存的是 int 2583，前导零已丢，必须补回）
            _c = _raw.lower()
            for _p in ('sh', 'sz', 'bj'):
                if _c.startswith(_p):
                    _c = _c[len(_p):]
                    break
            # T12 修复：原 `from ...core.code_utils`（三连点）从本模块（backend.backtesting.*）
            # 上溯一级到 backend 之外 → ImportError: attempted relative import beyond top-level
            # package → 被下方 except 吞成 chan_stats.error → **缠论再次静默不接入**
            # （与 DM-150 完全同一形态）。正确层数是两连点（..core = backend.core）。
            from ..core.code_utils import _ascii_digits as _ad
            _c = _ad(_c)   # DM-161：只留 ASCII 数字（isdigit 会放过全角）
            if _c:
                code = _c.zfill(6)
                out = attach_chan(out, code)
                out['chan_stats'] = chan_signal_stats(kline, code)
            else:
                out['chan_stats'] = {'error': f'code 无法规范化: {_raw!r}'}
        else:
            out['chan_stats'] = {
                'error': 'kline 无 code 字段且未显式传入 code → 缠论未接入'
                         '（调用方请传 prepare_symbol(kl, code=...)）',
            }
    except Exception as e:
        out['chan_stats'] = {'error': f'{type(e).__name__}: {e}'}
    return out


def _atr(kline: Sequence[dict], n: int = 14) -> List[float]:
    n_ = len(kline)
    trs = [0.0] * n_
    for i in range(1, n_):
        h = float(kline[i]['high']); l = float(kline[i]['low']); pc = float(kline[i - 1]['close'])
        trs[i] = max(h - l, abs(h - pc), abs(l - pc))
    out = [0.0] * n_
    if n_ <= n:
        return out
    acc = sum(trs[1:n + 1]) / n
    out[n] = acc
    for i in range(n + 1, n_):
        acc = (acc * (n - 1) + trs[i]) / n
        out[i] = acc
    return out


# ══════════════════════════════════════════════════════════════════
#  五、搜索器：在单只股票上寻优最优策略组合
# ══════════════════════════════════════════════════════════════════

@dataclass
class SearchSpace:
    """搜索空间定义。买点与卖点策略可独立选 —— 市场实测两者特性不同。"""
    strategies: List[str]
    max_buy: int = 3
    max_sell: int = 2
    hold_days: List[int] = field(default_factory=lambda: [0, 5, 10, 20, 40])
    take_profits: List[float] = field(default_factory=lambda: [0.0, 0.05, 0.10, 0.20, 0.35])
    stop_losses: List[float] = field(default_factory=lambda: [0.0, 0.03, 0.06, 0.10, 0.20])
    atr_channels: List[float] = field(default_factory=lambda: [0.0, 1.5, 2.5, 4.0])
    w_ret: float = 1.0
    w_dd: float = 1.0
    w_trade: float = 0.05
    w_sharpe: float = 0.5


class PerStockOptimizer:
    """对单只股票搜索最优策略组合。

    三阶段搜索（纯启发式 + 进化，无需 ML 框架）：
      1. 随机采样 n_random 个组合
      2. 局部爬山：从 TOP-N 各做 n_hill 步单参数变异
      3. 精英进化：按适应度选择，做交叉 + 变异
    """

    def __init__(self, space: SearchSpace, cost: Optional[CostModel] = None,
                 limit_check: bool = False, code: str = ''):
        self.sp = space
        self.cost = cost or CostModel()
        # DM-134：涨跌停约束。默认 False 保持旧行为；evolve 链路显式开启。
        self.limit_check = limit_check
        self.code = code

    def _random_combo(self, rng: random.Random) -> StrategyCombo:
        sp = self.sp
        nb = rng.randint(0, min(sp.max_buy, len(sp.strategies)))
        ns = rng.randint(0, min(sp.max_sell, len(sp.strategies)))
        return StrategyCombo(
            buy_strategies=tuple(rng.sample(sp.strategies, nb)),
            sell_strategies=tuple(rng.sample(sp.strategies, ns)),
            hold_days=rng.choice(sp.hold_days),
            take_profit=rng.choice(sp.take_profits),
            stop_loss=rng.choice(sp.stop_losses),
            atr_channel=rng.choice(sp.atr_channels),
        )

    def _mutate(self, base: StrategyCombo, rng: random.Random) -> StrategyCombo:
        sp = self.sp
        b = list(base.buy_strategies)
        s = list(base.sell_strategies)
        for _ in range(rng.randint(1, 3)):
            op = rng.randint(0, 5)
            if op == 0 and len(b) < sp.max_buy:
                cand = rng.choice(sp.strategies)
                if cand not in b:
                    b.append(cand)
            elif op == 1 and b:
                b.pop(rng.randrange(len(b)))
            elif op == 2 and len(s) < sp.max_sell:
                cand = rng.choice(sp.strategies)
                if cand not in s:
                    s.append(cand)
            elif op == 3 and s:
                s.pop(rng.randrange(len(s)))
            elif op == 4:
                return StrategyCombo(
                    buy_strategies=tuple(b), sell_strategies=tuple(s),
                    hold_days=rng.choice(sp.hold_days),
                    take_profit=rng.choice(sp.take_profits),
                    stop_loss=rng.choice(sp.stop_losses),
                    atr_channel=rng.choice(sp.atr_channels))
        return StrategyCombo(
            buy_strategies=tuple(b), sell_strategies=tuple(s),
            hold_days=base.hold_days, take_profit=base.take_profit,
            stop_loss=base.stop_loss, atr_channel=base.atr_channel)

    def _fitness(self, res: BacktestResult) -> float:
        return res.fitness(self.sp.w_ret, self.sp.w_dd, self.sp.w_trade, self.sp.w_sharpe)

    def search(self, prep: Dict, start_idx: int = 120, end_idx: Optional[int] = None,
               n_random: int = 60, n_hill: int = 40, n_evol: int = 30,
               elite: int = SEARCH_DEFAULT_ELITE, seed: int = 42,
               progress=None):
        """在 [start_idx, end_idx) 区间搜索。返回 (最优组合, 结果, TOP20历史)。"""
        rng = random.Random(seed)
        kl = prep['kline']
        n = len(kl)
        end = end_idx or n
        if end - start_idx < 200:
            return StrategyCombo(), BacktestResult(errors=['区间过短']), []

        cache: Dict[Tuple, BacktestResult] = {}
        history: List[Tuple[float, StrategyCombo, BacktestResult]] = []
        # T10（2026-10-10）：裁剪后的 kline 只依赖 end，与候选组合无关 ——
        # 提到循环外切一次，避免每个候选都 `kl[:end]` 复制一遍数组
        # （原为每次 consider 一次切片，搜索上百个候选 = 上百次无谓复制）。
        kl_end = kl[:end]

        def consider(c: StrategyCombo) -> float:
            k = c.key()
            if k not in cache:
                cache[k] = backtest(kl_end, c, prep['buy'], prep['sell'],
                                    prep['atr'], self.cost, start_idx=start_idx,
                                    code=self.code, limit_check=self.limit_check)
            r = cache[k]
            if r.errors:
                return -1e9
            f = self._fitness(r)
            history.append((f, c, r))
            return f

        pool: List[Tuple[float, StrategyCombo]] = []
        seen = set()
        for _ in range(n_random):
            c = self._random_combo(rng)
            if c.key() in seen:
                continue
            seen.add(c.key())
            pool.append((consider(c), c))
        if progress:
            progress('  随机 %d 个组合完成' % len(pool))

        pool.sort(key=lambda x: -x[0])
        for rank, (_, base) in enumerate(pool[:max(3, elite)]):
            base_c = base
            for _ in range(n_hill):
                c = self._mutate(base_c, rng)
                if c.key() in seen:
                    continue
                seen.add(c.key())
                f = consider(c)
                if f > rank and f > 0:
                    base_c = c
        if progress:
            progress('  爬山完成，累计 %d 个组合' % len(cache))

        pool.sort(key=lambda x: -x[0])
        for _ in range(n_evol):
            if len(pool) < 3:
                break
            el = pool[:elite]
            a, b = rng.choice(el)[1], rng.choice(el)[1]
            child = StrategyCombo(
                # T13/T21（2026-10-10）：`set(...)` 迭代顺序随 PYTHONHASHSEED 变（str 哈希随机化）
                # → 同输入不同进程选中的配方不同（实测 dsr 0.634↔0.274）。sorted 归一化后
                # 顺序确定，跨进程逐位可复现。StrategyCombo.key() 本就 sorted，去重/缓存不受影响；
                # 唯一下游消费者是 _mutate() 的按下标删除，故此处必须显式定序。
                buy_strategies=tuple(sorted(set(a.buy_strategies) | set(b.buy_strategies))) or a.buy_strategies,
                sell_strategies=tuple(sorted(set(a.sell_strategies) & set(b.sell_strategies))) or a.sell_strategies,
                hold_days=rng.choice(self.sp.hold_days),
                take_profit=rng.choice(self.sp.take_profits),
                stop_loss=rng.choice(self.sp.stop_losses),
                atr_channel=rng.choice(self.sp.atr_channels))
            child = self._mutate(child, rng)
            if child.key() in seen:
                continue
            seen.add(child.key())
            pool.append((consider(child), child))
            pool.sort(key=lambda x: -x[0])
            pool = pool[:elite * 2]
        if progress:
            progress('  进化 %d 代完成' % n_evol)

        pool.sort(key=lambda x: -x[0])
        history.sort(key=lambda x: -x[0])
        best_f, best_c = pool[0]
        return best_c, cache[best_c.key()], history[:20]


def walk_forward_validate(opt: PerStockOptimizer, prep: Dict,
                         n_folds: int = 3, train_min: int = 800,
                         start_idx: int = 120, embargo: int = 20,
                         **search_kw) -> dict:
    """Walk-forward：训练段寻优 → 测试段验证。

    这是判断「寻优结果是否真实有效」的唯一可靠方式 —— 样本内最优几乎必然
    跑赢样本内基准，但能否在未见过的数据上保持才是关键。

    embargo: 训练段末尾留出的缓冲根数（DM-153，默认 20 = 常见最大持仓天数）。
        **为什么需要它**（实测依据）：
        训练段回测在最后一根会**强制平仓**所有未完成持仓，按当日收盘价结算。
        若某组合恰好在训练段末尾浮盈，这个"账面收益"会被计入训练评分，
        诱导搜索选中"末尾恰好浮盈"的组合 —— 这不是未来函数泄露
        （没用未来数据），而是**边界效应导致的评估偏差**。

        实测（002583，train_end=1620）：
          embargo=0  → 训练 +20.86%  测试 -19.64%
          embargo=20 → 训练 +10.78%  测试 -11.17%
        训练收益直接砍半，说明有相当一部分"成绩"来自边界强制平仓。
        （600036 / 000001 上该效应不显著，但存在风险的场景必须防。）

        注意：embargo **只影响训练段的评估终点**，测试段起点不变 ——
        这样不会牺牲测试样本量。
    """
    kl = prep['kline']
    n = len(kl)
    folds = []
    if n - start_idx - train_min < n_folds * 200:
        return {'folds': [], 'note': '数据不足以做 %d 折 walk-forward' % n_folds,
                'have': n - start_idx, 'need': train_min + n_folds * 200}
    test_len = max(200, (n - start_idx - train_min) // n_folds)
    _last_combo = None
    for f in range(n_folds):
        tr_end = start_idx + train_min + f * test_len
        te_end = min(n, tr_end + test_len)
        if te_end - tr_end < 100:
            break
        # DM-153：训练段评估终点回退 embargo 根，避开边界强制平仓的污染。
        # 至少保留 train_min 的一半，避免小样本上把训练段压得太短。
        tr_use = max(start_idx + train_min // 2, tr_end - max(0, int(embargo)))
        sub = dict(prep)
        sub['kline'] = kl[:tr_use]
        best_c, best_r, _ = opt.search(sub, start_idx=start_idx, end_idx=tr_use, **search_kw)
        _last_combo = best_c
        te_buy = {i: v for i, v in prep['buy'].items() if tr_end <= i < te_end}
        te_sell = {i: v for i, v in prep['sell'].items() if tr_end <= i < te_end}
        oos = backtest(kl[:te_end], best_c, te_buy, te_sell, prep['atr'], opt.cost,
                       start_idx=tr_end, code=opt.code, limit_check=opt.limit_check)
        bh = backtest(kl[:te_end], StrategyCombo(), te_buy, te_sell, prep['atr'], opt.cost,
                      start_idx=tr_end, code=opt.code, limit_check=opt.limit_check)
        folds.append({
            'fold': f,
            'train_range': [str(kl[start_idx]['time'])[:10], str(kl[tr_use - 1]['time'])[:10]],
            'test_range': [str(kl[tr_end]['time'])[:10], str(kl[te_end - 1]['time'])[:10]],
            'combo': best_c.describe(),
            'is_train_return': best_r.total_return,
            'oos_return': oos.total_return,
            'oos_bh_return': bh.total_return,
            'oos_dd': oos.max_drawdown,
            'oos_bh_dd': bh.max_drawdown,
            'oos_sharpe': oos.sharpe,
            'trades': oos.trades,
            'excess': oos.total_return - bh.total_return,
        })
    return {
        'folds': folds,
        # DM-157：把最后一折选中的配方【对象】也带出来 ——
        # 零件诊断需要它（folds 里只存了 describe() 字符串）。
        # 注意：调用方用完应把它从最终 report 里剔除（不可 JSON 序列化）。
        'last_combo': _last_combo,
        'oos_mean': (sum(x['oos_return'] for x in folds) / len(folds)) if folds else None,
        'bh_mean': (sum(x['oos_bh_return'] for x in folds) / len(folds)) if folds else None,
        'excess_mean': (sum(x['excess'] for x in folds) / len(folds)) if folds else None,
        'beat_bh': sum(1 for x in folds if x['excess'] > 0),
        'total_folds': len(folds),
        'embargo': int(embargo),
    }


# ══════════════════════════════════════════════════════════════════
#  六、多基准对照：判定「寻优成果是否只是市场红利」
# ══════════════════════════════════════════════════════════════════

@dataclass
class BenchmarkSet:
    """一组基准方案。用于回答：这个组合的超额，是它自己的功劳，还是市场给的？

    2026-09-10 实测发现（重要）：溯源时发现「空仓不动」相对「买入持有」有 +3.60% 超额，
    与「只用止损」数值完全相同 → 说明相当一部分「优化成果」其实是**空仓避险的市场红利**，
    与策略信号无关。且该红利跨子期符号不一致（有些年份为负）。
    所以评估必须同时对多个基准比较，且要区分「相对收益」与「绝对收益」。
    """
    name: str
    combo: StrategyCombo
    note: str = ''


def default_benchmarks() -> List[BenchmarkSet]:
    """默认基准集。第一个是主基准（buy&hold），其余为对照。"""
    return [
        BenchmarkSet('买入持有', StrategyCombo(), '一直满仓不动，等于什么都没优化'),
        BenchmarkSet('空仓不动', StrategyCombo(allow_entry=False), '永远不交易，用来测「躲过下跌」的价值'),
        BenchmarkSet('满仓+仅止损10%', StrategyCombo(stop_loss=0.10),
                     '满仓买入，只有止损，测「纯风控」的价值'),
        BenchmarkSet('满仓+仅持20日', StrategyCombo(hold_days=20),
                     '满仓买入，定期换手，测「单纯减少持有时间」的价值'),
    ]


def _attr_verdict(signal_edge: float, passive_avg: float) -> str:
    """判断超额来自「买点选择」还是「被动风控/少交易」。

    2026-09-10 修正：原实现用 `abs(passive) > abs(signal)` 判断，导致 signal=-6.43%、
    passive=+4.23% 时输出「超额主要来自买点选择」——与自身数值矛盾。
    正确逻辑：先看信号本身是不是正贡献，再看被动风控是否更大。
    """
    if signal_edge <= 0 and passive_avg > 0:
        return '结论不可信：买点选择是负贡献，超额完全来自「少交易/降暴露」'
    if signal_edge > 0 and passive_avg > signal_edge:
        return '超额主要来自「少交易/降暴露」，买点选择贡献次之'
    if signal_edge > 0:
        return '超额主要来自「买点选择」，被动风控贡献有限'
    return '买点与风控均无正贡献'


def compare_benchmarks(combo: StrategyCombo, prep: Dict, start_idx: int,
                      cost: Optional[CostModel] = None,
                      benchmarks: Optional[List[BenchmarkSet]] = None,
                      code: str = '', limit_check: bool = False) -> Dict:
    """把一个组合与多个基准在同一区间上对比。

    返回：
        combo_result      组合自身表现
        benchmarks        [{name, return, drawdown, sharpe, trades,
                            win_rate, avg_hold_days, note}]
        excess_vs         {基准名: 超额}
        beats_all         是否跑赢所有基准
        attribution      超额归因提示（是否主要来自「少交易」而非「选对买点」）
    """
    cost = cost or CostModel()
    kl = prep['kline']
    combo_r = backtest(kl, combo, prep['buy'], prep['sell'], prep['atr'], cost,
                       start_idx=start_idx, code=code, limit_check=limit_check)
    bs = []
    for b in (benchmarks or default_benchmarks()):
        r = backtest(kl, b.combo, prep['buy'], prep['sell'], prep['atr'], cost,
                     start_idx=start_idx, code=code, limit_check=limit_check)
        bs.append({'name': b.name, 'note': b.note,
                   'return': r.total_return, 'drawdown': r.max_drawdown,
                   'sharpe': r.sharpe, 'trades': r.trades,
                   # T130：combo_result 早已带 win_rate/avg_hold_days，基准项却漏了 →
                   # EvolveView 想并排展示「寻优 vs 各基准」的胜率/均持仓时基准恒空。
                   # 补上（纯新增字段，向后兼容；旧消费点按需读取不影响）。
                   'win_rate': r.win_rate, 'avg_hold_days': r.avg_hold_days,
                   'blocked_entry': r.blocked_entry, 'blocked_exit': r.blocked_exit})
    excess = {b['name']: round(combo_r.total_return - b['return'], 4) for b in bs}
    # 归因：若「仅止损」「仅持20日」这类无买点约束的基准也拿到高超额，
    # 说明超额主要来自「降低暴露」而不是「买点选得准」
    passive = [excess.get('满仓+仅止损10%'), excess.get('满仓+仅持20日')]
    passive = [x for x in passive if x is not None]
    passive_avg = sum(passive) / len(passive) if passive else 0.0
    signal_edge = excess.get('买入持有', 0.0) - passive_avg
    return {
        'combo': combo.describe(),
        'combo_result': {
            'return': combo_r.total_return, 'drawdown': combo_r.max_drawdown,
            'sharpe': combo_r.sharpe, 'win_rate': combo_r.win_rate,
            'trades': combo_r.trades, 'avg_hold_days': combo_r.avg_hold_days,
            'blocked_entry': combo_r.blocked_entry, 'blocked_exit': combo_r.blocked_exit,
        },
        'benchmarks': bs,
        'excess_vs': excess,
        'beats_all': all(v > 0 for v in excess.values()),
        'attribution': {
            'passive_avg_excess': round(passive_avg, 4),
            'signal_edge': round(signal_edge, 4),
            'verdict': _attr_verdict(signal_edge, passive_avg),
        },
    }
