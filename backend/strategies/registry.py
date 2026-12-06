"""
策略注册中心
管理所有策略类的注册、查询和批量执行
"""
import logging
from typing import Dict, List, Optional

import numpy as np

from .base import Strategy, IndicatorData

log = logging.getLogger('stock-app')


# ══════════════════════════════════════════════════════════════════
#  策略启用 / 停用（DM-157）
# ══════════════════════════════════════════════════════════════════
# 判据与实测依据见 DM-157（`tools/research/strategy_triage.py`
# 扫 15 只存续股得出的裁决）：
#     保留 = 独立跑为正 或 作为零件（买点/卖点）进过 TOP3
#     停用 = 三条全不满足
#
# ⚠️ 默认【不自动应用】—— 用户可能对这些策略有自己的用法。
#    要应用建议，显式调用 apply_recommended_disabled()。
# ⚠️ "停用" = 在策略池里排除（enabled=False），**不是物理删除** —— 代码和数据都留着。
_DISABLED: set = set()

# 扫描给出的停用建议（仅记录，不自动生效）
RECOMMENDED_DISABLED = [
    'macd_above_zero_cross',   # MACD零轴上金叉：独立跑 OOS 中位 +0.23%（白干）· 零件测试从未进 TOP3
    'rsi_obos',                # RSI超买超卖：独立跑 -0.07% · 零件测试从未进 TOP3
    'obv_trend_confirm',       # OBV量价确认：独立跑 -0.09% · 零件测试从未进 TOP3
    'low_vol_consolidation',   # 缩量整理突破：独立跑 -0.17% · 零件测试从未进 TOP3
    # DM-866：跨期双段体检（2026-12-06，18 只 × 各 1500 根 × 2 段）
    #   dual_thrust 是 27 个策略里**唯一两段超额都为负**的：最近段 -2.8pp（正超额 39%）、
    #   早期段 -32.1pp（33%）⇒ 不是某段行情的问题，是策略本身不成立。
    'dual_thrust',
]

# T62：给「建议停用」策略配一句人话原因（前端角标 tooltip 用）。
# 数据来源 = DM-157 `strategy_triage.py` 扫 15 只存续股的裁决；与上方注释同源。
DISABLED_REASONS = {
    'macd_above_zero_cross': '独立回测年化中位仅 +0.23%（约等于白干），且从未进过买/卖点零件测试 TOP3',
    'rsi_obos': '独立回测年化为负（-0.07%），且从未进过买/卖点零件测试 TOP3',
    'obv_trend_confirm': '独立回测年化为负（-0.09%），且从未进过买/卖点零件测试 TOP3',
    'low_vol_consolidation': '独立回测年化为负（-0.17%），且从未进过买/卖点零件测试 TOP3',
    # DM-866：唯一「两段都跑不过基准」的策略（不是单段运气差）
    'dual_thrust': '跨两段各 18 只体检：最近段超额 -2.8pp（正超额 39%）、早期段 -32.1pp（33%），唯一两段皆为负',
}


# ══════════════════════════════════════════════════════════════════
#  冗余策略族（DM-869 · 组合搜索去重用）
# ══════════════════════════════════════════════════════════════════
# 病灶：27 个策略**不是** 27 个独立维度。`_audit/analyze_strategy_overlap.py` 实测
#   （8 只 × 1500 根，买点+卖点合并后的 Jaccard 中位数）有两对高度重叠：
#     macd_bottom_reversal ≈ macd_cross  0.841
#         —— 触发事件本质相同：MACD 柱由负转正 ⟺ DIF 上穿 DEA（hist = dif - dea 的符号变化），
#            差别只有 macd_cross 的买点多了「成交量 > 近 5 日均量」这道过滤。
#     atr_breakout ≈ breakout            0.698
#         —— 同一突破事件，仅阈值改用 ATR；跨期体检 atr_breakout +3.0pp/-5.8pp（符号翻转）
#            vs breakout +6.8pp/+6.0pp（两段皆正）⇒ 是劣化变体。
# ⇒ 组合搜索里同时勾这两个 = 同一个零件算两票，只会让搜索空间虚胖 + 多重比较膨胀。
# 处置：**不隐藏、不删除**（用户仍可单独回测、手动在池里选），只给组合搜索提供去重池。
REDUNDANT_WITH = {
    # DM-869 更正：去重要保留「更稳的那个」，不是「名字更基础的那个」。
    # 跨两段体检（18 只 × 1500 根）：macd_bottom_reversal +35.8/+13.6（两段皆正，stable_good）
    #   vs macd_cross +21.2/-7.4（早期段符号翻转，unstable）⇒ 代表选前者。
    'macd_cross': 'macd_bottom_reversal',
    'atr_breakout': 'breakout',
}

REDUNDANT_REASONS = {
    'macd_cross': '与 macd_bottom_reversal 是同一事件（DIF/DEA 穿越 ≡ MACD 柱符号翻转），'
                  '但缺「量能放大」过滤；跨两段体检 +21.2/-7.4（符号翻转）vs +35.8/+13.6（两段皆正）',
    'atr_breakout': '与 breakout 是同一突破事件（阈值改 ATR），且跨两段体检符号翻转（+3.0/-5.8 vs +6.8/+6.0）',
}


def redundant_of(name: str):
    """若 name 属于冗余族，返回该族的「代表策略」id；否则 None。"""
    return REDUNDANT_WITH.get(name)


def independent_names(names=None) -> list:
    """去掉冗余族成员，每个族只留一个代表（组合搜索用）。

    保留入参顺序；`names` 为空时用 `default_registry.names()`。
    """
    src = list(names) if names else sorted(default_registry.names())
    return [n for n in src if n not in REDUNDANT_WITH]


# ══════════════════════════════════════════════════════════════════
#  选股「回测对比」默认候选策略（T170 · 单一真相源）
# ══════════════════════════════════════════════════════════════════
# 病灶：候选集曾在 3 处各自硬编码同一份三元候选（含 'rsi_obos'，一个「建议停用」策略）
#   （前端 `SelectionView.runBacktestCompare` + `routes/selection.py::api_selection_backtest` +
#   `routes/stock_backtest.py::api_stock_backtest`）——含「建议停用」策略
#   ⇒ 回测对比会把一个 App 自己都标了「建议停用」的策略当默认候选（实测 `best=rsi_obos`）。
# 收敛：默认候选 = 原始候选剔除 `RECOMMENDED_DISABLED`（唯一真相源）。
#   ⚠️ 以下 id 属 **K线策略命名空间**（`backend/strategies/`），非 `selection_engine` 选股策略。
_BT_COMPARE_BASE = ('ma_cross', 'macd_cross', 'rsi_obos')   # 原始候选（含历史遗留的停用策略）
BACKTEST_COMPARE_STRATEGIES = [s for s in _BT_COMPARE_BASE if s not in RECOMMENDED_DISABLED]
# T266：收窄后的**信息缺口** —— 候选只剩 2 个后，前端仍只显示「最佳策略」，
#   用户无法区分「2 个策略里的最优」与「全部 15 个策略里的最优」，也不知道少了一个、为什么少。
#   `BACKTEST_COMPARE_EXCLUDED` = 从原始候选里被剔掉的（派生自同一真相源，禁手抄）。
BACKTEST_COMPARE_EXCLUDED = [s for s in _BT_COMPARE_BASE if s not in BACKTEST_COMPARE_STRATEGIES]


def backtest_compare_scope(strategies=None) -> dict:
    """回测对比「本次跑了哪些策略 / 排除了哪些、为什么」（T266 · 前端披露用）。

    参数 `strategies` = 本次实际生效的候选（None ⇒ 默认候选）；显式传入时按传入值算排除项，
    保证「披露的就是真跑了的」。返回结构与 `/api/selection/backtest` 响应字段同名：
    `candidates`（带中文名）/ `excluded_strategies`（带中文名 + 人话原因）。
    """
    actual = list(strategies if strategies is not None else BACKTEST_COMPARE_STRATEGIES)
    names = {k: (v.get('name') or k) for k, v in default_registry.to_strategies_dict().items()}
    return {
        'candidates': [{'id': s, 'name': names.get(s, s)} for s in actual],
        # ⚠️ 只收「因建议停用而没跑」的项 —— 调用方显式传入而漏掉的**非停用**策略不属于
        #   「被排除」（那是调用方自己的选择），塞进来会被前端渲成「建议停用 N 个」的错误文案。
        'excluded_strategies': [
            {
                'id': s,
                'name': names.get(s, s),
                'reason': DISABLED_REASONS.get(s) or '独立回测为负·建议停用',
            }
            for s in _BT_COMPARE_BASE if s not in actual and s in RECOMMENDED_DISABLED
        ],
    }


def validate_backtest_strategies(strategies) -> list:
    """T271：返回 `strategies` 里**不是已注册 K 线策略**的 id（空列表 = 全部合法）。

    病灶（2026-10-19 真链路实测）：`POST /api/selection/backtest` 对未知 id 不校验，
    下游 `/api/stock/backtest` 也静默忽略 ⇒ 响应 200，`candidates[].name` 退化成 id，
    `best` 是一整行 0 的假指标（`total_return_pct:0.0 / win_rate:0 / total_trades:0`）——
    网络层的「查无此策略」被包装成「该策略收益为 0」，属于 T265「无值≠0」同族。
    """
    known = default_registry.to_strategies_dict()
    return [s for s in (strategies or []) if s not in known]


def disable_strategies(sids) -> list:
    """停用指定策略（从默认启用列表排除）。返回当前停用清单。"""
    for s in (sids or []):
        if s:
            _DISABLED.add(str(s))
    return sorted(_DISABLED)


def enable_strategies(sids) -> list:
    """重新启用指定策略。返回当前停用清单。"""
    for s in (sids or []):
        _DISABLED.discard(str(s))
    return sorted(_DISABLED)


def apply_recommended_disabled() -> list:
    """应用 strategy_triage 扫描得出的停用建议。"""
    return disable_strategies(RECOMMENDED_DISABLED)


def disabled_strategies() -> list:
    return sorted(_DISABLED)


class StrategyRegistry:
    """策略注册中心"""

    def __init__(self):
        self._strategies: Dict[str, Strategy] = {}
    def register(self, strategy: Strategy):
        """注册一个策略实例"""
        self._strategies[strategy.name] = strategy

    def get(self, name: str) -> Optional[Strategy]:
        """按名称获取策略"""
        return self._strategies.get(name)

    def all(self) -> List[Strategy]:
        """获取所有已注册策略"""
        return list(self._strategies.values())

    def names(self) -> List[str]:
        """获取所有策略名称"""
        return list(self._strategies.keys())

    def by_category(self, category: str) -> List[Strategy]:
        """按分类筛选策略"""
        return [s for s in self._strategies.values() if s.category == category]

    def categories(self) -> Dict[str, List[Strategy]]:
        """按分类分组"""
        result: Dict[str, List[Strategy]] = {}
        for s in self._strategies.values():
            result.setdefault(s.category, []).append(s)
        return result

    def evaluate(self, kline_data: list, enabled_strategies: Optional[List[str]] = None,
                 scan_window: Optional[int] = None) -> list:
        """
        执行策略信号检测（兼容原 detect_signals_by_strategies 接口）

        参数:
            kline_data: K线数据列表
            enabled_strategies: 启用的策略ID列表，None=全部
            scan_window: 只扫描最近N根K线

        返回:
            信号列表（与原格式完全一致）
        """
        if not kline_data or len(kline_data) < 30:
            return []

        if enabled_strategies is None:
            enabled_strategies = list(self._strategies.keys())

        # 白名单过滤
        enabled_strategies = [sid for sid in enabled_strategies if sid in self._strategies]

        # 预计算指标
        indicators = IndicatorData(kline_data)
        n = indicators.n
        scan_start = max(60, n - scan_window) if scan_window else 60

        all_signals = []
        for sid in enabled_strategies:
            strategy = self._strategies[sid]
            try:
                strategy_signals = strategy.evaluate(indicators, scan_start)
                all_signals.extend(strategy_signals)
            except Exception as e:
                log.error(f"策略 {sid} 执行出错: {e}")

        return all_signals

    def to_strategies_dict(self) -> dict:
        """导出为原 STRATEGIES dict 格式（向后兼容）"""
        result = {}
        for name, strategy in self._strategies.items():
            result[name] = {
                'id': strategy.name,
                'name': _strategy_display_name(strategy),
                'category': strategy.category,
                'enabled': name not in _DISABLED,
                'params': strategy.params,
                'description': strategy.description,
                'color': strategy.color,
                # T62：建议停用标记（纯新增字段，供前端角标/灰显；不改任何既有字段语义）
                'recommended_disabled': name in RECOMMENDED_DISABLED,
                'disabled_reason': DISABLED_REASONS.get(name),
            }
        return result

    def strategy_weights(self) -> dict:
        """导出策略权重 dict（向后兼容 STRATEGY_WEIGHTS）"""
        return {name: s.weight for name, s in self._strategies.items()}

    def category_weights(self) -> dict:
        """导出分类权重 dict（向后兼容 CATEGORY_WEIGHTS）"""
        cat_map = {
            '趋势跟踪': 1.0, '超买超卖': 0.8,
            '突破信号': 0.85, '背离信号': 0.95,
            'A股特色': 0.95,
            '数据验证策略': 1.05,
            '王者策略': 1.15,
        }
        result = {}
        for s in self._strategies.values():
            if s.category not in result and s.category in cat_map:
                result[s.category] = cat_map[s.category]
        return result


def _strategy_display_name(strategy: Strategy) -> str:
    """从策略对象提取中文显示名称"""
    name_map = {
        'macd_cross': 'MACD金叉死叉',
        'ma_cross': 'MA5/20金叉死叉',
        'rsi_obos': 'RSI超买超卖',
        'boll_break': '布林带突破',
        'breakout': '突破压力位',
        'ma_convergence_break': '均线粘合突破',
        'macd_divergence': 'MACD背离',
        'rsi_divergence': 'RSI背离',
        'macd_above_zero_cross': 'MACD零轴上金叉',
        'double_golden_cross': '双金叉共振',
        'oversold_volume_rebound': '超跌放量反弹',
        'ma20_deviation_repair': '均线偏离修复',
        'consecutive_drop_stabilize': '连跌企稳',
        'macd_bottom_reversal': 'MACD底部反转',
        'king_strategy_v7': '王者策略 v7.1',
        # DM-149：扩展策略（12 个）的中文名。
        # 病灶：这是硬编码映射表，加策略时漏了它 → 前端显示成英文 ID
        # （`atr_breakout` 而不是「ATR通道突破」）。
        # 更好的做法是给 Strategy 加 display_name 类属性、从这里自动取，
        # 但为不改动 15 个老策略的类定义，先补表。
        # ⚠️ 以后新增策略必须同步补这里，否则前端只显示 ID。
        'atr_breakout': 'ATR通道突破',
        'vol_squeeze_break': '波动压缩突破',
        'vol_regime_switch': '波动率状态切换',
        'obv_trend_confirm': 'OBV量价确认',
        'vol_price_divergence': '量价背离',
        'low_vol_consolidation': '缩量整理突破',
        'limit_up_open': '一字板打开',
        'gap_fill': '缺口回补',
        'turnover_shrink': '换手萎缩启动',
        'momentum_break': '动量突破',
        'dual_thrust': 'Dual Thrust区间',
        'boll_mean_revert': '布林带回归',
    }
    return name_map.get(strategy.name, strategy.name)


# ============================================================
# 默认注册中心：自动注册所有内置策略
# ============================================================

def _build_default_registry() -> StrategyRegistry:
    """构建并返回默认注册中心"""
    registry = StrategyRegistry()

    # 趋势策略
    from .trend import MACDCrossStrategy, MACrossStrategy, MACDAboveZeroCrossStrategy
    registry.register(MACDCrossStrategy())
    registry.register(MACrossStrategy())
    registry.register(MACDAboveZeroCrossStrategy())

    # 超买超卖策略
    from .overbought import RSIOverboughtOversoldStrategy, BollingerBreakStrategy
    registry.register(RSIOverboughtOversoldStrategy())
    registry.register(BollingerBreakStrategy())

    # 突破策略
    from .breakout import BreakoutStrategy, MAConvergenceBreakStrategy
    registry.register(BreakoutStrategy())
    registry.register(MAConvergenceBreakStrategy())

    # 背离策略
    from .divergence import MACDDivergenceStrategy, RSIDivergenceStrategy
    registry.register(MACDDivergenceStrategy())
    registry.register(RSIDivergenceStrategy())

    # 复合策略
    from .composite import (
        DoubleGoldenCrossStrategy,
        OversoldVolumeReboundStrategy,
        MA20DeviationRepairStrategy,
        ConsecutiveDropStabilizeStrategy,
        MACDBottomReversalStrategy,
    )
    registry.register(DoubleGoldenCrossStrategy())
    registry.register(OversoldVolumeReboundStrategy())
    registry.register(MA20DeviationRepairStrategy())
    registry.register(ConsecutiveDropStabilizeStrategy())
    registry.register(MACDBottomReversalStrategy())

    # 王者策略
    from .king import KingStrategyV7
    registry.register(KingStrategyV7())

    # 扩展策略（DM-148）：12 个，覆盖原池缺失的
    # 波动率(ATR/波动压缩/状态切换) + 量价(OBV/量价背离/缩量整理)
    # + A股微观结构(涨停打开/缺口回补/换手萎缩) + 动量(Jegadeesh-Titman/Dual Thrust)
    from .extended import register_extended
    register_extended(registry)

    return registry


# 默认全局注册中心
default_registry = _build_default_registry()
