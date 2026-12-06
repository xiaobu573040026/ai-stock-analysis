"""
受约束策略合成器（DM-149）
===========================

回答的问题：**这套系统能不能自己造出更优的策略，针对某只股票？**

────────────────────────────────────────────────────────────────
先讲清楚方法论边界（这决定实现长什么样）

「针对某只股票造出更优策略」这句话里藏着一个陷阱：
如果按【回测结果好】去挑生成出来的策略，那就是数据挖掘，
必然产生过拟合假阳性 —— 换句话说，**能"造出更优"，但那个"更优"是假的**。

所以本模块的做法是：
    生成可以自由，但**判定必须可证伪**。

具体三条铁律：
  ① 原子库【预先声明、写死】。不动态扩原子 —— 否则原子本身也是搜索出来的，
     等于把数据挖掘往前推了一层，更难发现。
  ② 每一次生成都**精确记账**（n_trials），DSR 靠这个数字算惩罚。
     少记一次 = DSR 高估 = 假阳性。这是本模块最容易出错的地方。
  ③ 生成的策略与手写策略走**完全相同的审计链**，不做任何优待。
     "造出来的"和"写出来的"在同一把尺子下竞争。

────────────────────────────────────────────────────────────────
产物三种状态（不通过不许叫"可用"）

    usable      过全部四关（WF + DSR + 安慰剂 + 邻域）→ 可用
    candidate   过 2~3 关                                → 候选（需人工复核）
    rejected    过 ≤1 关                                 → 淘汰

⚠️ 注意：正常情况下的期望结果是 **绝大多数甚至全部都是 candidate/rejected**。
如果某次生成出来一大堆 usable，那首先要怀疑的是审计参数配错了，不是运气好。
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

from .base import Strategy, IndicatorData
from .extended import _atr, _vol_ratio


# ══════════════════════════════════════════════════════════════════
#  一、原子信号库（预先声明，写死，不可动态扩展）
# ══════════════════════════════════════════════════════════════════
# 每个原子：id → (中文名, 方向提示, 判定函数(ind, i) -> bool)
#
# ⚠️ 因果性要求：判定函数只能使用 index ≤ i 的数据。
#    这里全部基于 IndicatorData 的预计算指标（本身因果）+ 现场回看窗口。
#
# ⚠️ 方向提示 dir_hint 只用来做"合理性约束"，不参与打分：
#    'bull' 表示该原子偏多头（适合做买点条件）
#    'bear' 表示偏空头（适合做卖点条件）
#    'neutral' 都可用

def _highest(arr, i, period):
    if i + 1 < period:
        return np.nan
    return float(np.max(arr[i - period + 1:i + 1]))


def _lowest(arr, i, period):
    if i + 1 < period:
        return np.nan
    return float(np.min(arr[i - period + 1:i + 1]))


def _vol_ma_ref(ind: IndicatorData, i: int, period: int = 20) -> float:
    """i 之前 period 根的均量（不含 i 本身，用于当日量比）。严格因果。"""
    if i < period:
        return np.nan
    seg = ind.volume[i - period:i]
    if len(seg) == 0:
        return np.nan
    return float(np.mean(seg))


def _a_rsi_lt30(ind, i):
    v = ind.rsi[i]
    return (not np.isnan(v)) and v < 30.0


def _a_rsi_gt70(ind, i):
    v = ind.rsi[i]
    return (not np.isnan(v)) and v > 70.0


def _a_rsi_lt40(ind, i):
    v = ind.rsi[i]
    return (not np.isnan(v)) and v < 40.0


def _a_rsi_gt60(ind, i):
    v = ind.rsi[i]
    return (not np.isnan(v)) and v > 60.0


def _a_close_gt_ma5(ind, i):
    m = ind.ma5[i]
    return (not np.isnan(m)) and ind.close[i] > m


def _a_close_gt_ma20(ind, i):
    m = ind.ma20[i]
    return (not np.isnan(m)) and ind.close[i] > m


def _a_close_lt_ma20(ind, i):
    m = ind.ma20[i]
    return (not np.isnan(m)) and ind.close[i] < m


def _a_ma5_gt_ma20(ind, i):
    a, b = ind.ma5[i], ind.ma20[i]
    return (not np.isnan(a)) and (not np.isnan(b)) and a > b


def _a_ma5_cross_up(ind, i):
    a0, b0 = ind.ma5[i - 1], ind.ma20[i - 1]
    a1, b1 = ind.ma5[i], ind.ma20[i]
    if any(np.isnan(x) for x in (a0, b0, a1, b1)):
        return False
    return a1 > b1 and a0 <= b0


def _a_ma5_cross_dn(ind, i):
    a0, b0 = ind.ma5[i - 1], ind.ma20[i - 1]
    a1, b1 = ind.ma5[i], ind.ma20[i]
    if any(np.isnan(x) for x in (a0, b0, a1, b1)):
        return False
    return a1 < b1 and a0 >= b0


def _a_dif_gt_dea(ind, i):
    a, b = ind.dif[i], ind.dea[i]
    return (not np.isnan(a)) and (not np.isnan(b)) and a > b


def _a_dif_cross_up(ind, i):
    a0, b0 = ind.dif[i - 1], ind.dea[i - 1]
    a1, b1 = ind.dif[i], ind.dea[i]
    if any(np.isnan(x) for x in (a0, b0, a1, b1)):
        return False
    return a1 > b1 and a0 <= b0


def _a_dif_cross_dn(ind, i):
    a0, b0 = ind.dif[i - 1], ind.dea[i - 1]
    a1, b1 = ind.dif[i], ind.dea[i]
    if any(np.isnan(x) for x in (a0, b0, a1, b1)):
        return False
    return a1 < b1 and a0 >= b0


def _a_vol_expand_15(ind, i):
    ref = _vol_ma_ref(ind, i)
    if np.isnan(ref) or ref <= 0:
        return False
    return float(ind.volume[i]) > 1.5 * ref


def _a_vol_shrink_07(ind, i):
    ref = _vol_ma_ref(ind, i)
    if np.isnan(ref) or ref <= 0:
        return False
    return float(ind.volume[i]) < 0.7 * ref


def _a_new_high_20(ind, i):
    h = _highest(ind.close, i - 1, 20)
    return (not np.isnan(h)) and ind.close[i] > h


def _a_new_low_20(ind, i):
    l = _lowest(ind.close, i - 1, 20)
    return (not np.isnan(l)) and ind.close[i] < l


def _a_kdj_golden(ind, i):
    a0, b0 = ind.k_vals[i - 1], ind.d_vals[i - 1]
    a1, b1 = ind.k_vals[i], ind.d_vals[i]
    if any(np.isnan(x) for x in (a0, b0, a1, b1)):
        return False
    return a1 > b1 and a0 <= b0


def _a_kdj_dead(ind, i):
    a0, b0 = ind.k_vals[i - 1], ind.d_vals[i - 1]
    a1, b1 = ind.k_vals[i], ind.d_vals[i]
    if any(np.isnan(x) for x in (a0, b0, a1, b1)):
        return False
    return a1 < b1 and a0 >= b0


def _a_break_bb_up(ind, i):
    u = ind.bb_upper[i]
    return (not np.isnan(u)) and ind.close[i] > u


def _a_break_bb_dn(ind, i):
    l = ind.bb_lower[i]
    return (not np.isnan(l)) and ind.close[i] < l


def _a_above_ma60(ind, i):
    m = ind.ma60[i]
    return (not np.isnan(m)) and ind.close[i] > m


def _a_below_ma60(ind, i):
    m = ind.ma60[i]
    return (not np.isnan(m)) and ind.close[i] < m


# ── 原子注册表 ─────────────────────────────────────────────────
# 结构：id → (中文名, 方向, 判定函数)
ATOMS: Dict[str, Tuple[str, str, Callable]] = {
    'rsi_lt30':      ('RSI<30（超卖）',        'bull',    _a_rsi_lt30),
    'rsi_lt40':      ('RSI<40（偏弱）',        'bull',    _a_rsi_lt40),
    'rsi_gt60':      ('RSI>60（偏强）',        'neutral', _a_rsi_gt60),
    'rsi_gt70':      ('RSI>70（超买）',        'bear',    _a_rsi_gt70),
    'close_gt_ma5':  ('收盘价>MA5',            'bull',    _a_close_gt_ma5),
    'close_gt_ma20': ('收盘价>MA20',           'bull',    _a_close_gt_ma20),
    'close_lt_ma20': ('收盘价<MA20',           'bear',    _a_close_lt_ma20),
    'ma5_gt_ma20':   ('短均线在长均线上方',     'bull',    _a_ma5_gt_ma20),
    'ma5_cross_up':  ('MA5上穿MA20（金叉）',   'bull',    _a_ma5_cross_up),
    'ma5_cross_dn':  ('MA5下穿MA20（死叉）',   'bear',    _a_ma5_cross_dn),
    'dif_gt_dea':    ('MACD多头（DIF>DEA）',   'bull',    _a_dif_gt_dea),
    'dif_cross_up':  ('MACD金叉',              'bull',    _a_dif_cross_up),
    'dif_cross_dn':  ('MACD死叉',              'bear',    _a_dif_cross_dn),
    'vol_expand':    ('放量（>1.5倍均量）',     'neutral', _a_vol_expand_15),
    'vol_shrink':    ('缩量（<0.7倍均量）',     'neutral', _a_vol_shrink_07),
    'new_high_20':   ('创20日新高',            'bull',    _a_new_high_20),
    'new_low_20':    ('创20日新低',            'bear',    _a_new_low_20),
    'kdj_golden':    ('KDJ金叉',               'bull',    _a_kdj_golden),
    'kdj_dead':      ('KDJ死叉',               'bear',    _a_kdj_dead),
    'break_bb_up':   ('突破布林上轨',           'bear',    _a_break_bb_up),
    'break_bb_dn':   ('跌破布林下轨',           'bull',    _a_break_bb_dn),
    'above_ma60':    ('站上MA60（中长期多头）', 'bull',    _a_above_ma60),
    'below_ma60':    ('跌破MA60（中长期空头）', 'bear',    _a_below_ma60),
}

ATOM_IDS = sorted(ATOMS.keys())


# ── 互斥表（DM-149）────────────────────────────────────────────
# 病灶：AND 语义下如果抽到逻辑互斥的原子对（如 "RSI<30" 且 "RSI>70"），
# 该配方永远不可能触发 —— 实测 40 个配方里 6 个是空信号（15%），纯属浪费搜索预算。
#
# ⚠️ 关键：这张表是**纯逻辑推导**出来的，不含任何市场数据统计。
#    如果改成"用数据统计哪些原子对不出信号"再排除，那就是又一轮数据挖掘 ——
#    等于用数据挑配方，后面所有审计的 n_trials 都不成立了。
MUTEX: Dict[str, set] = {
    # RSI 不可能同时既 <30 又 >70；<40 与 >60 也不共存
    'rsi_lt30': {'rsi_gt70', 'rsi_gt60'},
    'rsi_lt40': {'rsi_gt60', 'rsi_gt70'},
    'rsi_gt60': {'rsi_lt30', 'rsi_lt40'},
    'rsi_gt70': {'rsi_lt30', 'rsi_lt40'},
    # 同一天收盘价不可能既在 MA20 上方又在下方
    'close_gt_ma20': {'close_lt_ma20'},
    'close_lt_ma20': {'close_gt_ma20'},
    # 同一天不可能既 MA5 上穿又下穿 MA20
    'ma5_cross_up': {'ma5_cross_dn'},
    'ma5_cross_dn': {'ma5_cross_up'},
    # 同一天不可能既 MACD 金叉又死叉
    'dif_cross_up': {'dif_cross_dn'},
    'dif_cross_dn': {'dif_cross_up'},
    # 同一天不可能既放量又缩量
    'vol_expand': {'vol_shrink'},
    'vol_shrink': {'vol_expand'},
    # 同一天不可能既创 20 日新高又创 20 日新低
    'new_high_20': {'new_low_20'},
    'new_low_20': {'new_high_20'},
    # 同一天不可能既 KDJ 金叉又死叉
    'kdj_golden': {'kdj_dead'},
    'kdj_dead': {'kdj_golden'},
    # 同一天不可能既破布林上轨又破下轨
    'break_bb_up': {'break_bb_dn'},
    'break_bb_dn': {'break_bb_up'},
    # 同一天不可能既站上 MA60 又跌破 MA60
    'above_ma60': {'below_ma60'},
    'below_ma60': {'above_ma60'},
}


def _is_mutex_combo(atoms: Sequence[str]) -> bool:
    """检测一组原子内部是否存在互斥对。纯集合运算，不看数据。"""
    s = set(atoms)
    for a in s:
        if MUTEX.get(a, set()) & s:
            return True
    return False


# ── 蕴含表（DM-149 补）────────────────────────────────────────
# 病灶：实测合成出「买[RSI<30（超卖） 且 RSI<40（偏弱）]」——
# RSI<30 成立时 RSI<40 必然成立，这个原子占了一个槽位却零信息量。
# 同理「RSI>60 且 RSI>70」也是冗余。
#
# 处理：若组合里同时存在 a 和它蕴含的 b，则**丢掉 b**（保留更严的 a）。
# 这样既不改变策略语义，又能把槽位留给真正有信息量的原子。
#
# ⚠️ 同样是纯逻辑推导（阈值包含关系 + 指标定义），不含任何数据统计。
IMPLY: Dict[str, set] = {
    'rsi_lt30': {'rsi_lt40'},          # 更严的超卖 → 蕴含较松的偏弱
    'rsi_gt70': {'rsi_gt60'},          # 更强的超买 → 蕴含较松的偏强
    'ma5_cross_up': {'ma5_gt_ma20'},   # 金叉当天必然 ma5>ma20（cross 定义使然）
    'dif_cross_up': {'dif_gt_dea'},    # 金叉当天必然 DIF>DEA
}


def _reduce_implied(atoms: Sequence[str]) -> Tuple[str, ...]:
    """去掉被组内其它原子蕴含的原子（保留更严的那个）。纯逻辑，不看数据。"""
    s = set(atoms)
    drop: set = set()
    for a in s:
        drop |= (IMPLY.get(a, set()) & s)
    return tuple(sorted(s - drop))


# ── 原子类型（用于组合配比，同样不是数据统计出来的）────────────
# state  : 状态型，会连续多天为真（如 收盘>MA20）
# event  : 事件型，通常只在 1 天为真（如 金叉、创新高）
# level  : 水平型，视阈值而定（如 RSI<30）
#
# 配比原则：两个 event 型原子同日触发的概率极低（AND 后几乎无信号），
# 所以组合里**至多允许 1 个 event 型原子**。这也是纯逻辑约束。
ATOM_KIND: Dict[str, str] = {
    'rsi_lt30': 'level', 'rsi_lt40': 'level', 'rsi_gt60': 'level', 'rsi_gt70': 'level',
    'close_gt_ma5': 'state', 'close_gt_ma20': 'state', 'close_lt_ma20': 'state',
    'ma5_gt_ma20': 'state',
    'ma5_cross_up': 'event', 'ma5_cross_dn': 'event',
    'dif_gt_dea': 'state', 'dif_cross_up': 'event', 'dif_cross_dn': 'event',
    'vol_expand': 'event', 'vol_shrink': 'event',
    'new_high_20': 'event', 'new_low_20': 'event',
    'kdj_golden': 'event', 'kdj_dead': 'event',
    'break_bb_up': 'event', 'break_bb_dn': 'event',
    'above_ma60': 'state', 'below_ma60': 'state',
}

MAX_EVENT_ATOMS = 1        # 一组条件里最多几个 event 型原子


# ══════════════════════════════════════════════════════════════════
#  二、合成策略
# ══════════════════════════════════════════════════════════════════

@dataclass
class Recipe:
    """一个合成配方：买点条件组 + 卖点条件组。

    buy_atoms:  2~4 个原子，**全部满足**才发买点（AND 语义）
    sell_atoms: 2~4 个原子，**全部满足**才发卖点（AND 语义）

    ⚠️ 为什么用 AND 而不是 OR：
    AND 组合会大幅降低信号频率，天然抑制"信号太多导致统计不显著"的问题；
    而且多条件确认本身就是实务里降低假信号的标准手段。
    OR 组合会让信号爆炸，且更容易撞上噪声。
    """
    buy_atoms: Tuple[str, ...]
    sell_atoms: Tuple[str, ...]

    @property
    def sid(self) -> str:
        """稳定唯一 ID，可追溯（顺序无关，排序后哈希）。"""
        b = '+'.join(sorted(self.buy_atoms))
        s = '+'.join(sorted(self.sell_atoms))
        return f'syn::{b}||{s}'

    @property
    def label(self) -> str:
        b = ' 且 '.join(ATOMS[a][0] for a in sorted(self.buy_atoms))
        s = ' 且 '.join(ATOMS[a][0] for a in sorted(self.sell_atoms))
        return f'买[{b}] 卖[{s}]'


class SynthesizedStrategy(Strategy):
    """把 Recipe 包成一个标准 Strategy，能注册、能评估、能走审计链。

    唯一要点：信号格式与手写策略完全一致 —— 这样它才能进入同一套
    walk-forward / DSR / 安慰剂 / 邻域审计，不做任何优待。
    """

    category = '合成策略'
    color = '#a855f7'
    weight = 0.5

    def __init__(self, recipe: Recipe):
        self.recipe = recipe
        self.name = recipe.sid
        self.description = recipe.label
        self.params = {
            'buy_atoms': list(recipe.buy_atoms),
            'sell_atoms': list(recipe.sell_atoms),
        }

    def evaluate(self, ind: IndicatorData, scan_start: int) -> List[dict]:
        sigs: List[dict] = []
        ba = [ATOMS[a][2] for a in self.recipe.buy_atoms]
        sa = [ATOMS[a][2] for a in self.recipe.sell_atoms]
        start = max(62, scan_start)          # 62 = ma60 预热 + 1
        for i in range(start, ind.n):
            try:
                if all(f(ind, i) for f in ba):
                    sigs.append({
                        'date': ind.dates[i], 'type': 'buy',
                        'indicator': self.description[:40],
                        'price': float(ind.close[i]),
                        'strategy': self.name, 'color': self.color,
                    })
                    continue
                if all(f(ind, i) for f in sa):
                    sigs.append({
                        'date': ind.dates[i], 'type': 'sell',
                        'indicator': self.description[:40],
                        'price': float(ind.close[i]),
                        'strategy': self.name, 'color': '#f97316',
                    })
            except (IndexError, TypeError, ValueError):
                # 指标未预热时某些原子会越界 —— 跳过该根，不影响因果性
                continue
        return sigs


# ══════════════════════════════════════════════════════════════════
#  三、生成器（记账是本模块的灵魂）
# ══════════════════════════════════════════════════════════════════

@dataclass
class GenerationLedger:
    """生成账本。DSR 的 n_trials 必须从这里取，不能拿"最终留下的数量"顶替。

    ⚠️ 最常见的错误：生成了 500 个，只评估了 50 个，就按 50 记 n_trials。
       这等于假装另外 450 次搜索没发生过 → DSR 严重高估 → 假阳性。
       本类强制记录【每一次生成尝试】，无论它后来是否被评估/淘汰。
    """
    generated: int = 0          # 生成出来的配方数（含重复）
    unique: int = 0             # 去重后的配方数
    evaluated: int = 0          # 实际跑过回测的配方数
    survivors: int = 0          # 进入候选池的数量

    def as_trials(self) -> int:
        """给 DSR 用的试错次数。取【生成本身】的数量，不是留下的数量。"""
        return max(self.generated, 1)

    def report(self) -> str:
        return (f'生成 {self.generated} 次 / 去重 {self.unique} 个 / '
                f'评估 {self.evaluated} 个 / 存活 {self.survivors} 个 '
                f'→ DSR 记账 n_trials={self.as_trials()}')


class StrategySynthesizer:
    """受约束的配方生成器。

    三条约束（对应模块头的三条铁律）：
      ① 原子只能从 ATOMS 里取（预声明，写死）
      ② 每次生成都走配方向量变异，不允许"按结果反推"的定向生成
      ③ 生成计数无条件记账
    """

    def __init__(self, seed: int = 20261009,
                 min_atoms: int = 2, max_atoms: int = 4):
        self.rng = random.Random(seed)
        self.min_atoms = min_atoms
        self.max_atoms = max_atoms
        self.ledger = GenerationLedger()
        self._seen: set = set()

    # ── 生成 ──────────────────────────────────────────────────
    def _pick_atoms(self, dir_pref: str) -> Tuple[str, ...]:
        """按方向偏好抽原子，并施加两条【纯逻辑】约束。

        约束①：组内不得含互斥对（MUTEX）—— 互斥 = 永不触发 = 废配方
        约束②：event 型原子至多 1 个 —— 两个事件型同日触发概率极低

        ⚠️ 两条约束都不看任何市场数据，是生成阶段就写死的领域知识。
           若改成"跑一遍数据看哪些组合没信号再排除"，就变成用数据挑配方，
           n_trials 记账随即失效，后续所有审计结论都不成立。
        """
        pool = [a for a in ATOM_IDS
                if ATOMS[a][1] == dir_pref or ATOMS[a][1] == 'neutral']
        lo = min(self.min_atoms, len(pool))
        hi = min(self.max_atoms, len(pool))
        for _ in range(30):                       # 拒绝采样，最多重试 30 次
            n = self.rng.randint(lo, hi)
            cand = self.rng.sample(pool, n)
            if _is_mutex_combo(cand):
                continue
            if sum(1 for a in cand if ATOM_KIND.get(a) == 'event') > MAX_EVENT_ATOMS:
                continue
            # 去掉被蕴含的冗余原子（如 RSI<30 已含 RSI<40）。若因此缩到
            # 少于 min_atoms，说明这次抽样信息量不足，重抽而不是硬用。
            reduced = _reduce_implied(cand)
            if len(reduced) < lo:
                continue
            return reduced
        # 兜底：只用 state/level 型原子（二者互斥少、触发率高），保证一定有解
        safe = [a for a in pool if ATOM_KIND.get(a) != 'event'
                and not (MUTEX.get(a, set()) & set(pool))]
        if len(safe) < lo:
            safe = [a for a in pool if ATOM_KIND.get(a) != 'event'] or list(pool)
        n = min(lo, len(safe)) if safe else 0
        return _reduce_implied(self.rng.sample(safe, n)) if n else tuple(pool[:lo])

    def generate(self, n: int) -> List[Recipe]:
        """生成 n 个**不重复**的配方。

        病灶（DM-149）：第一版是 `for _ in range(n)` + 撞重就 continue，
        去重后可能返回少于 n 个、极端情况返回空列表 —— 调用方取 [0] 直接
        IndexError。现在改成"尽力凑够 n 个"，最多重试 n*30 次。

        ⚠️ 记账仍按【每一次尝试】累计（ledger.generated），
           包括那些撞重被丢弃的 —— 撞重也是一次采样，也要算进 n_trials。
        """
        out: List[Recipe] = []
        tries = 0
        limit = max(n * 30, 60)
        while len(out) < n and tries < limit:
            tries += 1
            self.ledger.generated += 1
            r = Recipe(buy_atoms=self._pick_atoms('bull'),
                       sell_atoms=self._pick_atoms('bear'))
            if r.sid in self._seen:
                continue
            self._seen.add(r.sid)
            out.append(r)
        self.ledger.unique = len(self._seen)
        return out

    def mutate(self, base: Recipe, n_mut: int = 1) -> List[Recipe]:
        """对配方做邻域变异（用于参数稳定性审计，不是用于"继续找更好的"）。"""
        out: List[Recipe] = []
        for _ in range(n_mut):
            self.ledger.generated += 1
            b = list(base.buy_atoms)
            s = list(base.sell_atoms)
            for _ in range(self.rng.randint(1, 2)):
                tgt = b if self.rng.random() < 0.5 else s
                if tgt and self.rng.random() < 0.5:
                    tgt.pop(self.rng.randrange(len(tgt)))
                else:
                    cand = self.rng.choice(ATOM_IDS)
                    if cand not in tgt and len(tgt) < self.max_atoms:
                        tgt.append(cand)
            # 保证两侧都不为空（空一侧 = 只出单边信号，收益口径失真）
            if not b:
                b.append(self.rng.choice(ATOM_IDS))
            if not s:
                s.append(self.rng.choice(ATOM_IDS))
            out.append(Recipe(buy_atoms=tuple(sorted(set(b))),
                              sell_atoms=tuple(sorted(set(s)))))
        self.ledger.unique = len(self._seen)
        return out


# ══════════════════════════════════════════════════════════════════
#  四、标记（过不了四关不许叫"可用"）
# ══════════════════════════════════════════════════════════════════

USABLE, CANDIDATE, REJECTED = 'usable', 'candidate', 'rejected'

# 信号健康度（评估前的分类，不是"定级"）
SIG_OK = 'ok'                  # 买卖双出、可评估
SIG_NO_SIGNAL = 'no_signal'    # 零信号（AND 组合过严，或全为稀有原子）
SIG_ONE_SIDED = 'one_sided'    # 只出单边信号


def classify_signal_health(n_buy: int, n_sell: int) -> str:
    """按信号数量给配方做健康度分类。

    ⚠️ 关键认知：no_signal / one_sided **不是可以过滤掉的废品**。
       它们是搜索成本的一部分 —— 每生成一个配方就是一次采样尝试，
       无论它后来是否产出信号，都必须计入 n_trials。
       把它们从记账里剔除 = 假装那几次搜索没发生 = DSR 高估。

    本函数只做【分类标记】，不做过滤。过滤留在调用方，且过滤后
    n_trials 仍取 ledger.as_trials()（生成本数）。
    """
    if n_buy + n_sell == 0:
        return SIG_NO_SIGNAL
    if n_buy == 0 or n_sell == 0:
        return SIG_ONE_SIDED
    return SIG_OK


def classify_synthesized(
    n_pass: int,
    detail: Optional[Dict] = None,
) -> Dict:
    """按通过关卡数给合成策略定级。

    n_pass: 通过了几道关（0~4），来自 walk-forward / DSR / 安慰剂 / 邻域。

    ⚠️ 经验值：真实数据上绝大多数合成配方会落在 candidate / rejected。
       这不是"合成器不行"，这是市场有效性 + 多重比较惩罚的正常表现。
       如果一口气出现十几个 usable，先查审计参数，不要庆祝。
    """
    if n_pass >= 4:
        level, note = USABLE, '四关全过，可用'
    elif n_pass >= 2:
        level, note = CANDIDATE, f'过 {n_pass}/4 关，仅作候选（需人工复核）'
    else:
        level, note = REJECTED, f'仅过 {n_pass}/4 关，淘汰'
    out = {'level': level, 'n_pass': n_pass, 'note': note}
    if detail:
        out['detail'] = detail
    return out


# ══════════════════════════════════════════════════════════════════
#  五、合成挑战（合成策略 vs 手写策略，同一条回测链路）
# ══════════════════════════════════════════════════════════════════

def run_synthesis_challenge(
    kl: List[dict],
    prep: Dict,
    n_gen: int = 30,
    seed: int = 20261009,
    is_ratio: float = 0.60,
    hold_days: int = 10,
    max_eval: int = 60,
) -> Dict:
    """跑一次「合成策略挑战手写策略」的对抗实验。

    流程：
      ① 生成 n_gen 个合成配方（记账 n_trials）
      ② 每个配方在 IS 段（前 is_ratio）和 OOS 段（后 1-is_ratio）各回测一次
      ③ 手写策略（27 个注册策略 + 缠论）在同一 OOS 段跑一遍作对照
      ④ 返回分布对比 —— 不比"最好那个"，比分布

    ⚠️ 为什么比分布而不是比"最好的那个"：
       挑最好的单个结果本身就是多重比较。比中位数/超中位比例更诚实。

    ⚠️ 为什么合成策略不在 IS 段"选优"后再看 OOS：
       那才是标准的 walk-forward。本函数为了对比分布的公平性，
       让全部合成策略都进 OOS（不预筛），这样两边样本量可比。
       预筛会把 n_trials 之外的"选择"引入，反而更难解释。

    返回：
        {
          'ledger': {...},              # 记账
          'syn': [{sid, label, is_ret, oos_ret, health, n_buy, n_sell}],
          'hw':  [{sid, label, oos_ret}],
          'compare': {...},             # 分布对比
          'disclaimer': str,
        }
    """
    # 懒加载，避免 strategies ← backtesting 的循环导入
    from backend.backtesting.per_stock_optimizer import (
        backtest, CostModel, StrategyCombo,
    )
    from backend.backtesting.evolve import REG
    from backend.strategies.chan_bsp import CHAN_STRATEGY_NAMES

    cost = CostModel()
    n = len(kl)
    split = int(n * is_ratio)
    d2i = {str(k['time'])[:10]: i for i, k in enumerate(kl)}

    syn = StrategySynthesizer(seed=seed)
    recipes = syn.generate(n_gen)

    def _eval(sid: str, bmap: Dict, smap: Dict, start: int) -> Optional[float]:
        if not bmap:
            return None
        combo = StrategyCombo(buy_strategies=(sid,), sell_strategies=(sid,),
                              hold_days=hold_days)
        try:
            res = backtest(kl, combo, bmap, smap, prep.get('atr'), cost,
                           start_idx=start, limit_check=False)
            return float(res.total_return)
        except Exception:
            return None

    # ① + ② 合成策略两段评估
    syn_rows: List[Dict] = []
    eval_budget = 0
    for r in recipes:
        if eval_budget >= max_eval:
            break
        st = SynthesizedStrategy(r)
        sigs = st.evaluate(IndicatorData(kl), 62)
        b_all, s_all = {}, {}
        for x in sigs:
            i = d2i.get(str(x['date'])[:10])
            if i is None:
                continue
            (b_all if x['type'] == 'buy' else s_all).setdefault(i, set()).add(st.name)
        nb, ns = len(b_all), len(s_all)
        health = classify_signal_health(nb, ns)
        if health == SIG_NO_SIGNAL:
            syn_rows.append({'sid': r.sid, 'label': r.label, 'health': health,
                             'n_buy': 0, 'n_sell': 0, 'is_ret': None, 'oos_ret': None})
            continue
        eval_budget += 1
        b_is = {i: v for i, v in b_all.items() if split > i >= 62}
        s_is = {i: v for i, v in s_all.items() if split > i >= 62}
        b_oos = {i: v for i, v in b_all.items() if i >= split}
        s_oos = {i: v for i, v in s_all.items() if i >= split}
        syn_rows.append({
            'sid': r.sid, 'label': r.label, 'health': health,
            'n_buy': nb, 'n_sell': ns,
            'is_ret': _eval(st.name, b_is, s_is, 62),
            'oos_ret': _eval(st.name, b_oos, s_oos, split),
        })
    syn.ledger.evaluated = eval_budget

    # ③ 手写策略对照组（同一 OOS 段）
    hw_rows: List[Dict] = []
    for sid in list(REG.names()) + list(CHAN_STRATEGY_NAMES):
        bmap = {i: {sid} for i, ss in prep['buy'].items() if sid in ss and i >= split}
        smap = {i: {sid} for i, ss in prep['sell'].items() if sid in ss and i >= split}
        r_ = _eval(sid, bmap, smap, split)
        if r_ is None:
            continue
        hw_rows.append({'sid': sid, 'label': StrategyCombo.label_of(sid),
                        'oos_ret': r_})

    # ④ 分布对比
    import statistics as _stat
    syn_ok = [r for r in syn_rows if r.get('oos_ret') is not None]
    hw_vals = [r['oos_ret'] for r in hw_rows]
    syn_vals = [r['oos_ret'] for r in syn_ok]
    compare: Dict = {
        'syn_evaluated': len(syn_vals),
        'syn_generated': syn.ledger.generated,
        'hw_count': len(hw_vals),
        'n_trials_for_dsr': syn.ledger.as_trials(),
        'health_mix': dict(__import__('collections').Counter(
            r['health'] for r in syn_rows)),
    }
    if syn_vals and hw_vals:
        hw_med = float(_stat.median(hw_vals))
        hw_best = float(max(hw_vals))
        syn_med = float(_stat.median(syn_vals))
        syn_best = float(max(syn_vals))
        compare.update({
            'hw_median': hw_med, 'hw_best': hw_best,
            'syn_median': syn_med, 'syn_best': syn_best,
            'syn_beat_hw_median': sum(1 for v in syn_vals if v > hw_med),
            'syn_beat_hw_best': sum(1 for v in syn_vals if v > hw_best),
            'verdict': (
                '合成策略跑赢手写最优 —— 罕见，请先复核审计链再采信'
                if syn_best > hw_best else
                '手写策略仍占优 —— 这是预期结果：合成器补的是覆盖面，不是替代手写策略'
            ),
        })
    return {
        'ledger': {
            'generated': syn.ledger.generated, 'unique': syn.ledger.unique,
            'evaluated': syn.ledger.evaluated,
            'n_trials': syn.ledger.as_trials(),
        },
        'syn': syn_rows, 'hw': hw_rows, 'compare': compare,
        'disclaimer': (
            '合成策略用预声明的原子库随机组合，全部计入 n_trials 多重比较惩罚。'
            '「合成」不等于「更好」—— 它的价值是覆盖手写策略没想到的组合，'
            '任何要采信的合成结果都必须单独走完整 walk-forward + DSR + 安慰剂审计。'
        ),
    }
