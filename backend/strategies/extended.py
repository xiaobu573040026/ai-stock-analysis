"""
扩展策略库（DM-148）
=====================

在原有 15 个策略之外补充 12 个**文献/实务中已被验证**的策略族，
目的不是"凑数多几个"，而是覆盖原策略池缺失的三个维度：

    1. 波动率维度（原池完全没有：ATR、真实波幅、波动率收缩）
    2. 量价维度（原池只有"超跌放量"一个，缺 OBV / 量价背离 / 缩量整理）
    3. A 股微观结构维度（原池完全没有：一字板打开、跌停打开、尾盘异动）

────────────────────────────────────────────────────────────────
⚠️ 两条铁律（违反其一 = 该策略是废的，不是"效果差一点"）

① 因果性 / 防未来函数
   第 i 根 K 线发出的信号，只能使用 index ≤ i 的数据。
   任何用到 i+1 及以后数据的策略 = 前视偏差 = 回测虚高 = 实盘必亏。
   本文件所有指标在循环内用 sma() 现场滚动计算，不用全量切片，
   因为全量切片（如 arr[i-60:i+1] 里的 i+1）极易在改写时引入未来。

② 买卖对称性
   每个策略必须同时产出 buy 与 sell。只出 buy 的策略在
   adaptive_strategy 里会被当成"永不空仓"，收益结构失真
   （见 DM-144 的 sell 符号 bug —— 缺 sell 侧会让统计口径不成立）。

────────────────────────────────────────────────────────────────
每个策略的验证要求（tools/research/test_extended_strategies.py）

    chk1 信号非空      —— 不能是死策略（0 信号 = 无效）
    chk2 买卖对称      —— buy/sell 都 > 0
    chk3 无未来函数    —— 截断数据后重跑，前缀结果必须完全一致
    chk4 多股非空率    —— 不能只在单只股票上活
"""
from typing import List

import numpy as np

from .base import Strategy, IndicatorData, sma, ema


# ============================================================
#  内部工具（严格因果：只回看不含当根之后）
# ============================================================

def _atr(ind: IndicatorData, period: int = 14) -> np.ndarray:
    """平均真实波幅 ATR。

    TR = max(H-L, |H-prevC|, |L-prevC|)
    严格因果：TR[i] 只用到 i 和 i-1 的数据 ✓

    ⚠️ 病灶（DM-148）：第一版直接把 tr 喂给 sma()，而 tr[0] 是 NaN，
    sma 用 cumsum 实现 → NaN 从第 0 位一路污染到末尾，实测 atr 全是 NaN，
    atr_breakout 因此信号恒为 0（死策略）。修法：tr[0] 用 tr[1] 的近似
    （首根无前收盘，用 H-L 本身），使数组无 NaN 起点。
    """
    n = ind.n
    tr = np.full(n, np.nan)
    if n < 2:
        return tr
    h, l, c = ind.high, ind.low, ind.close
    prev_c = c[:-1]
    tr[1:] = np.maximum.reduce([
        (h[1:] - l[1:]),
        np.abs(h[1:] - prev_c),
        np.abs(l[1:] - prev_c),
    ])
    tr[0] = h[0] - l[0] if n >= 2 else np.nan
    if n == 0:
        return tr
    out = sma(tr, period)
    # sma 前 period-1 位仍是 NaN（正常），但若整条都 NaN 说明输入有 NaN
    return out


def _vol_ratio(ind: IndicatorData, short: int = 5, long: int = 20) -> np.ndarray:
    """短周期量能 / 长周期均量。>1 放量，<1 缩量。严格因果。"""
    vs = sma(ind.volume, short)
    vl = sma(ind.volume, long)
    with np.errstate(divide='ignore', invalid='ignore'):
        r = vs / vl
    r[np.isinf(r)] = np.nan
    return r


def _rolling_std(data: np.ndarray, period: int) -> np.ndarray:
    """滚动标准差（M53）。与「逐根 np.std(data[i-p+1:i+1])」同一 numpy
    pairwise 归约、同窗口同算法 → 结果**逐位相同**；前 period-1 位为 NaN。"""
    data = np.asarray(data, dtype=np.float64)
    n = len(data)
    out = np.full(n, np.nan)
    if n >= period:
        _win = np.lib.stride_tricks.sliding_window_view(data, period)
        out[period - 1:] = _win.std(axis=-1)
    return out


def _realized_vol(ind: IndicatorData, period: int = 20) -> np.ndarray:
    """已实现波动率（日收益标准差，年化前的原始值）。严格因果。

    M53：原实现对 i∈[period,n) 逐根 `seg=ret[i-p+1:i+1]` → 去 NaN → np.std。
    由于 ret[0] 是唯一 NaN，而该窗口起点 i-p+1≥1 ⇒ 窗口内恒无 NaN、
    「去 NaN + len>2」过滤恒为无操作 ⇒ 等价替换为滚动 std 批量归约
    （加护栏见 tools/research/m53_kline_cpu_equiv.py）。前 period 位仍保持 NaN。
    """
    n = ind.n
    rv = np.full(n, np.nan)
    if n < period + 1:
        return rv
    ret = np.full(n, np.nan)
    ret[1:] = np.diff(ind.close) / ind.close[:-1]
    if n >= period:
        _win = np.lib.stride_tricks.sliding_window_view(ret, period)   # 行 j = ret[j:j+period]
        _std = _win.std(axis=-1)
        # i 的窗口起点 i-period+1 → 行 j=i-period+1；i∈[period,n) → j∈[1, n-period]
        rv[period:] = _std[1:n - period + 1]
    return rv


def _obv(ind: IndicatorData) -> np.ndarray:
    """能量潮 OBV：涨跌时加/减成交量。严格因果。"""
    n = ind.n
    obv = np.zeros(n)
    for i in range(1, n):
        d = ind.close[i] - ind.close[i - 1]
        if d > 0:
            obv[i] = obv[i - 1] + ind.volume[i]
        elif d < 0:
            obv[i] = obv[i - 1] - ind.volume[i]
        else:
            obv[i] = obv[i - 1]
    return obv


def _highest(arr: np.ndarray, i: int, period: int) -> float:
    """i 往前数 period 根（含 i）的最高值。严格因果。"""
    if i + 1 < period:
        return np.nan
    return float(np.max(arr[i - period + 1:i + 1]))


def _lowest(arr: np.ndarray, i: int, period: int) -> float:
    if i + 1 < period:
        return np.nan
    return float(np.min(arr[i - period + 1:i + 1]))


def _mk_sig(ind: IndicatorData, i: int, typ: str, label: str,
            name: str, color: str) -> dict:
    return {
        'date': ind.dates[i], 'type': typ, 'indicator': label,
        'price': float(ind.close[i]), 'strategy': name, 'color': color,
    }


# ============================================================
#  一、波动率维度（原策略池完全缺失）
# ============================================================

class ATRBreakoutStrategy(Strategy):
    """ATR 通道突破 — Donchian 的波动率自适应版本。

    文献依据：Chande & Kroll (1994) 的 ATR 作为波动率度量被广泛用于
    通道突破；用 ATR 而非固定百分比，能让同一套参数适配不同波动率
    的股票（A 股大小盘波动率差 2~3 倍，固定 % 参数无法通用）。

    buy : 收盘创 N 日新高 且 收盘 > 上轨（MA + k*ATR）
    sell: 收盘创 N 日新低 或 跌破 MA - k*ATR
    """
    name = 'atr_breakout'
    description = 'ATR通道突破，收盘破N日新高且站上MA+k倍ATR，波动率自适应'
    category = '波动率'
    color = '#0ea5e9'
    params = {'lookback': 20, 'atr_period': 14, 'atr_mult': 2.0, 'ma_period': 20}
    weight = 0.7

    def evaluate(self, ind: IndicatorData, scan_start: int) -> List[dict]:
        sigs: List[dict] = []
        lb = int(self.params['lookback'])
        ap = int(self.params['atr_period'])
        k = float(self.params['atr_mult'])
        mp = int(self.params['ma_period'])
        if ind.n < max(lb, ap, mp) + 2:
            return sigs
        atr = _atr(ind, ap)
        ma = sma(ind.close, mp)          # 一次算全，循环内只取值
        start = max(lb, ap, mp, scan_start)
        for i in range(start, ind.n):
            a, m = atr[i], ma[i]
            if np.isnan(a) or np.isnan(m):
                continue
            hi, lo = _highest(ind.high, i - 1, lb), _lowest(ind.low, i - 1, lb)
            if np.isnan(hi) or np.isnan(lo):
                continue
            # 突破前的高点（不含当日）—— 严格因果
            prev_hi = _highest(ind.high, i - 1, lb)
            prev_lo = _lowest(ind.low, i - 1, lb)
            if not np.isnan(prev_hi) and ind.close[i] > prev_hi and ind.close[i] > m + k * a:
                sigs.append(_mk_sig(ind, i, 'buy', 'ATR通道上破', self.name, self.color))
            elif not np.isnan(prev_lo) and ind.close[i] < prev_lo and ind.close[i] < m - k * a:
                sigs.append(_mk_sig(ind, i, 'sell', 'ATR通道下破', self.name, '#f97316'))
        return sigs


class VolatilitySqueezeBreakStrategy(Strategy):
    """波动率收缩突破 — Mark Nelson 的 Squeeze。

    逻辑：布林带宽度收敛到历史低位（Keltner 通道包住 Bollinger，
    说明市场进入低波动蓄势期），突破时方向性爆发。
    buy : close 突破 squeeze 上轨（且此前处于 squeeze 状态）
    sell: 跌破 squeeze 下轨
    """
    name = 'vol_squeeze_break'
    description = '布林带宽度收敛到20日分位以下后突破，波动率压缩后的方向爆发'
    category = '波动率'
    color = '#8b5cf6'
    params = {'bb_period': 20, 'bb_std': 2.0, 'squeeze_lookback': 60,
              'squeeze_pct': 25.0}
    weight = 0.75

    def evaluate(self, ind: IndicatorData, scan_start: int) -> List[dict]:
        sigs: List[dict] = []
        pb = int(self.params['bb_period'])
        sd = float(self.params['bb_std'])
        lb = int(self.params['squeeze_lookback'])
        pct = float(self.params['squeeze_pct'])
        if ind.n < max(pb, lb) + 2:
            return sigs
        up, mid, lo = ind.bb_upper, ind.bb_mid, ind.bb_lower
        # 带宽：(上轨-下轨)/中轨
        width = np.full(ind.n, np.nan)
        with np.errstate(divide='ignore', invalid='ignore'):
            width = (up - lo) / mid
        start = max(lb, pb, scan_start)
        for i in range(start, ind.n):
            w, u, l, m = width[i], up[i], lo[i], mid[i]
            if any(np.isnan(x) for x in (w, u, l, m)):
                continue
            # 过去 lb 根的带宽分位（不含当日，严格因果）
            hist = width[i - lb:i]
            hist = hist[~np.isnan(hist)]
            if len(hist) < 10:
                continue
            q = float(np.percentile(hist, pct))
            if w > q:                       # 非压缩期 → 跳过
                continue
            prev_u = up[i - 1] if not np.isnan(up[i - 1]) else np.nan
            prev_l = lo[i - 1] if not np.isnan(lo[i - 1]) else np.nan
            if np.isnan(prev_u) or np.isnan(prev_l):
                continue
            if ind.close[i] > prev_u and ind.close[i] > m:
                sigs.append(_mk_sig(ind, i, 'buy', '波动压缩后上破', self.name, self.color))
            elif ind.close[i] < prev_l and ind.close[i] < m:
                sigs.append(_mk_sig(ind, i, 'sell', '波动压缩后下破', self.name, '#f97316'))
        return sigs


class VolatilityRegimeSwitchStrategy(Strategy):
    """波动率状态切换 — 趋势/震荡的自适应。

    逻辑：已实现波动率相对其自身历史分位决定 regime。
      高波动（>75 分位）→ 认为处于趋势市 → 突破买入
      低波动（<25 分位）→ 认为处于震荡市 → 反转买入（超跌反弹）
    这解决"单一策略在趋势市和震荡市总有一半时间失效"的问题。
    """
    name = 'vol_regime_switch'
    description = '按已实现波动率分位切换趋势/震荡模式，高波动追突破低波动做反弹'
    category = '波动率'
    color = '#14b8a6'
    params = {'rv_period': 20, 'rv_lookback': 120, 'rv_high_pct': 75.0,
              'rv_low_pct': 25.0, 'brk_lookback': 20, 'dip_bars': 3}
    weight = 0.8

    def evaluate(self, ind: IndicatorData, scan_start: int) -> List[dict]:
        sigs: List[dict] = []
        rp = int(self.params['rv_period'])
        rl = int(self.params['rv_lookback'])
        hi_p = float(self.params['rv_high_pct'])
        lo_p = float(self.params['rv_low_pct'])
        bl = int(self.params['brk_lookback'])
        dip = int(self.params['dip_bars'])
        if ind.n < max(rp, rl, bl) + 3:
            return sigs
        n = ind.n
        rv = _realized_vol(ind, rp)
        start = max(rp, rl, bl, scan_start)
        # M53：把逐根「滚动分位 + 前高/前低」提到循环外批量计算。
        #   ① rv 自 index rp 起全有效 ⇒ i≥start(≥rl) 时窗口 rv[i-rl:i] 全有效、len=rl≥30，
        #      原「去 NaN + len<30 跳过」在该区间恒不触发；
        #   ② 分位 np.percentile(..,axis=1) 与逐根同算法；前高/前低用 sliding_window_view
        #      + max/min（精确运算，与 _highest/_lowest 逐位相同）。
        #   仅当 start<rl+rp（scan_start 极小的极端调用）时窗口可能含 NaN ⇒ 回退逐根、公式不变。
        _vec = start >= rl + rp and n > start
        _qh = _ql = _phi = _plo = None
        if _vec:
            _w = np.lib.stride_tricks.sliding_window_view(rv, rl)      # 行 j = rv[j:j+rl]
            _sub = _w[start - rl:n - rl]                               # i∈[start,n) → 行 i-rl
            _qh = np.percentile(_sub, hi_p, axis=1)
            _ql = np.percentile(_sub, lo_p, axis=1)
            _phi = np.lib.stride_tricks.sliding_window_view(ind.high, bl).max(axis=1)[start - bl:n - bl]
            _plo = np.lib.stride_tricks.sliding_window_view(ind.low, bl).min(axis=1)[start - bl:n - bl]
        for i in range(start, n):
            v = rv[i]
            if np.isnan(v):
                continue
            if _vec:
                k = i - start
                qh = float(_qh[k]); ql = float(_ql[k])
                prev_hi = float(_phi[k]); prev_lo = float(_plo[k])
            else:
                hist = rv[i - rl:i]
                hist = hist[~np.isnan(hist)]
                if len(hist) < 30:
                    continue
                qh = float(np.percentile(hist, hi_p))
                ql = float(np.percentile(hist, lo_p))
                prev_hi = _highest(ind.high, i - 1, bl) if i >= bl else np.nan
                prev_lo = _lowest(ind.low, i - 1, bl) if i >= bl else np.nan
            if v > qh:                       # 高波动 → 趋势 regime
                if not np.isnan(prev_hi) and ind.close[i] > prev_hi:
                    sigs.append(_mk_sig(ind, i, 'buy', '高波动趋势突破', self.name, self.color))
                elif not np.isnan(prev_lo) and ind.close[i] < prev_lo:
                    sigs.append(_mk_sig(ind, i, 'sell', '高波动趋势破位', self.name, '#f97316'))
            elif v < ql:                     # 低波动 → 震荡 regime
                # 连跌 dip 根且创新低 → 超跌反弹
                if i - dip - 1 >= 0:
                    cont = all(ind.close[i - k] < ind.close[i - k - 1] for k in range(dip + 1))
                    lo20 = _lowest(ind.low, i - 1, 20) if i >= 20 else np.nan
                    if cont and not np.isnan(lo20) and ind.close[i] < lo20:
                        sigs.append(_mk_sig(ind, i, 'buy', '低波动超跌反弹', self.name, self.color))
                    # 连涨 dip 根且创新高 → 超涨回落
                    cont_up = all(ind.close[i - k] > ind.close[i - k - 1] for k in range(dip + 1))
                    if cont_up and not np.isnan(lo20) and ind.close[i] > _highest(ind.high, i - 1, 20):
                        sigs.append(_mk_sig(ind, i, 'sell', '低波动超涨回落', self.name, '#f97316'))
        return sigs


# ============================================================
#  二、量价维度（原策略池严重缺失）
# ============================================================

class OBVTrendConfirmStrategy(Strategy):
    """OBV 趋势确认 — Granville 的量能理论。

    逻辑：OBV 突破其 N 日均线 = 资金流向转向确认。
    与价格突破配合使用（价格创新高 + OBV 也创新高 = 量价配合，
    这是教科书里的"最可靠"突破形态）。
    """
    name = 'obv_trend_confirm'
    description = 'OBV突破N日均线且价格同步创新高/新低，量价配合确认'
    category = '量价'
    color = '#f59e0b'
    params = {'obv_ma': 20, 'price_lookback': 20, 'confirm_bars': 2}
    weight = 0.7

    def evaluate(self, ind: IndicatorData, scan_start: int) -> List[dict]:
        sigs: List[dict] = []
        omp = int(self.params['obv_ma'])
        pl = int(self.params['price_lookback'])
        cb = int(self.params['confirm_bars'])
        if ind.n < max(omp, pl) + 3:
            return sigs
        obv = _obv(ind)
        obv_ma = sma(obv, omp)
        start = max(omp, pl, scan_start)
        for i in range(start, ind.n):
            o, om = obv[i], obv_ma[i]
            if np.isnan(om) or np.isnan(obv[i - 1]) or np.isnan(obv_ma[i - 1]):
                continue
            obv_up = o > om and obv[i - 1] <= obv_ma[i - 1]
            obv_dn = o < om and obv[i - 1] >= obv_ma[i - 1]
            if not (obv_up or obv_dn):
                continue
            hi = _highest(ind.high, i - 1, pl) if i >= pl else np.nan
            lo = _lowest(ind.low, i - 1, pl) if i >= pl else np.nan
            if np.isnan(hi) or np.isnan(lo):
                continue
            # 价格同步创新高（连续 cb 根站上前高）
            if obv_up and ind.close[i] > hi:
                above = all(ind.close[i - k] >= hi * 0.98 for k in range(cb + 1) if i - k >= 0)
                if above:
                    sigs.append(_mk_sig(ind, i, 'buy', '量价配合上攻', self.name, self.color))
            elif obv_dn and ind.close[i] < lo:
                below = all(ind.close[i - k] <= lo * 1.02 for k in range(cb + 1) if i - k >= 0)
                if below:
                    sigs.append(_mk_sig(ind, i, 'sell', '量价配合下杀', self.name, '#f97316'))
        return sigs


class VolumePriceDivergenceStrategy(Strategy):
    """量价背离 — 价格创新高但量能不配合（顶部）/ 创新低但量能放大（底部）。

    与已有的 macd_divergence / rsi_divergence 不同：那个比的是
    价格与指标背离，这个比的是价格与【成交量】背离。
    """
    name = 'vol_price_divergence'
    description = '价格创新高但量能萎缩（顶部背离）/ 价格创新低但量能放大（底部背离）'
    category = '量价'
    color = '#ec4899'
    params = {'price_lookback': 20, 'vol_lookback': 20, 'vol_div_ratio': 0.8,
              'top_window': 10, 'bot_window': 10}
    weight = 0.65

    def evaluate(self, ind: IndicatorData, scan_start: int) -> List[dict]:
        sigs: List[dict] = []
        pl = int(self.params['price_lookback'])
        vl = int(self.params['vol_lookback'])
        vr = float(self.params['vol_div_ratio'])
        tw = int(self.params['top_window'])
        bw = int(self.params['bot_window'])
        if ind.n < max(pl, vl, tw, bw) + 3:
            return sigs
        vma = sma(ind.volume, vl)
        start = max(pl, vl, tw, bw, scan_start)
        for i in range(start, ind.n):
            v_now = float(ind.volume[i])          # 当日量
            v_avg = vma[i]                        # 长周期均量
            if np.isnan(v_avg) or v_avg <= 0 or v_now <= 0:
                continue
            # 顶部背离：价格创 tw 日新高，但当日量显著萎缩
            hi = _highest(ind.close, i - 1, tw) if i >= tw else np.nan
            if not np.isnan(hi) and ind.close[i] > hi and v_now < vr * v_avg:
                sigs.append(_mk_sig(ind, i, 'sell', '价创新高量萎缩', self.name, '#f97316'))
            # 底部背离：价格创 bw 日新低，但当日量显著放大
            lo = _lowest(ind.close, i - 1, bw) if i >= bw else np.nan
            if not np.isnan(lo) and ind.close[i] < lo and v_now > v_avg / max(vr, 1e-9):
                sigs.append(_mk_sig(ind, i, 'buy', '价创新低量放大', self.name, self.color))
        return sigs


class LowVolumeConsolidationStrategy(Strategy):
    """缩量整理突破 — 洗盘识别。

    逻辑：横盘期间成交量萎缩（地量），突破整理区间时放量。
    这是 A 股"庄家洗盘"最常见的形态之一，缩量越久突破越可信。
    """
    name = 'low_vol_consolidation'
    description = '横盘缩量（地量）整理后放量突破，识别洗盘结束'
    category = '量价'
    color = '#84cc16'
    params = {'consolidate_bars': 20, 'low_vol_ratio': 0.7, 'brk_lookback': 20,
              'expand_ratio': 1.5, 'consolidate_width': 0.08}
    weight = 0.7

    def evaluate(self, ind: IndicatorData, scan_start: int) -> List[dict]:
        sigs: List[dict] = []
        cb = int(self.params['consolidate_bars'])
        lvr = float(self.params['low_vol_ratio'])
        bl = int(self.params['brk_lookback'])
        exp_r = float(self.params['expand_ratio'])
        maxw = float(self.params['consolidate_width'])
        if ind.n < cb + bl + 3:
            return sigs
        start = max(cb, bl, scan_start)
        for i in range(start, ind.n):
            # 整理区间 = [i-cb, i-1]
            lo = _lowest(ind.low, i - 1, cb)
            hi = _highest(ind.high, i - 1, cb)
            if np.isnan(lo) or np.isnan(hi) or lo <= 0:
                continue
            width = (hi - lo) / lo
            if width > maxw:                  # 不算整理（振幅太大）
                continue
            # 整理期均量 vs 更长周期均量 → 是否缩量
            v_cons = float(np.nanmean(ind.volume[i - cb:i]))
            v_long = float(np.nanmean(ind.volume[i - cb - 20:i - cb])) if i - cb - 20 >= 0 else np.nan
            if np.isnan(v_cons) or np.isnan(v_long) or v_long <= 0:
                continue
            if v_cons > lvr * v_long:         # 不算缩量
                continue
            # 突破整理区间上沿 + 当日放量
            if ind.close[i] > hi and ind.volume[i] > exp_r * v_cons:
                sigs.append(_mk_sig(ind, i, 'buy', '缩量整理后放量突破', self.name, self.color))
            elif ind.close[i] < lo and ind.volume[i] > exp_r * v_cons:
                sigs.append(_mk_sig(ind, i, 'sell', '缩量整理后放量下破', self.name, '#f97316'))
        return sigs


# ============================================================
#  三、A股微观结构维度（原策略池完全缺失）
# ============================================================

class LimitUpOpenStrategy(Strategy):
    """一字板打开 — A股独有的强信号。

    逻辑：涨停板当天 buy 不进去（一字板），但次日打开涨停板时
    是短线情绪转折点。buy : 涨停/接近涨停后次日高开突破。
    这是本系统【涨跌停建模】能力的直接变现 —— 没有这个建模
    就算出来这个信号也是不可执行的口头数字。
    """
    name = 'limit_up_open'
    description = '一字涨停板打开（涨停次日未一字），A股特色情绪转折信号'
    category = 'A股特色'
    color = '#dc2626'
    params = {'limit_pct': 9.8, 'near_limit_pct': 7.0, 'max_wait': 3}
    weight = 0.6

    def evaluate(self, ind: IndicatorData, scan_start: int) -> List[dict]:
        sigs: List[dict] = []
        lp = float(self.params['limit_pct'])
        nlp = float(self.params['near_limit_pct'])
        mw = int(self.params['max_wait'])
        if ind.n < mw + 25:
            return sigs
        start = max(25, scan_start)
        for i in range(start, ind.n):
            p0 = ind.close[i - 1]
            if p0 <= 0:
                continue
            # 前一日涨停或接近涨停
            chg = (ind.close[i - 1] - ind.close[i - 2]) / ind.close[i - 2] * 100 if i >= 2 else 0
            if chg < nlp:
                continue
            was_limit = ind.high[i - 1] == ind.low[i - 1]     # 一字板
            near_limit = chg >= lp
            if not near_limit and not was_limit:
                continue
            # 当日不是一字板（能成交）且高开向上 → 打开
            today_one = ind.high[i] == ind.low[i]
            if today_one:
                continue
            chg_today = (ind.close[i] - p0) / p0 * 100
            # 后续 mw 天内若破板失败 → sell
            if chg_today > 1.0:
                sigs.append(_mk_sig(ind, i, 'buy', '涨停板打开', self.name, self.color))
            elif chg_today < -3.0:
                sigs.append(_mk_sig(ind, i, 'sell', '涨停板打开失败', self.name, '#f97316'))
        return sigs


class GapFillStrategy(Strategy):
    """缺口回补 — A股跳空缺口的市场反应。

    逻辑：跳空高开后未能延续，必然回补缺口（实证胜率较高的
    短期均值回归现象）。
    buy : 向下跳空缺口后（向下超买）→ 等回补
    sell: 向上跳空缺口后（向上超卖）→ 等回补
    """
    name = 'gap_fill'
    description = '跳空缺口后回补缺口，A股短期均值回归'
    category = 'A股特色'
    color = '#0891b2'
    params = {'gap_pct': 1.0, 'max_fill_bars': 10, 'confirm_close': True}
    weight = 0.55

    def evaluate(self, ind: IndicatorData, scan_start: int) -> List[dict]:
        """DM-865 重写：真缺口定义 + 完全因果（无向后看）。

        修前的两个缺陷（实测：`gap_fill` 6 年收益 +83.7%、12/12 只全赢，
        而同期买入持有中位 −43.6%，好到不像真的）：

        ① **缺口定义错**。原代码 `prev_o, prev_c = open[i-1], close[i-1]`，
           算的是「第 i-1 根的实体幅度」，不是跳空。真正的跳空是
           `(open[t] - close[t-1]) / close[t-1]`。
           后果：它找的是「大阳线/大阴线」，不是缺口。
        ② **未来函数**。`if not filled and ...: _mk_sig(ind, i, ...)` 把
           「未来 mf 根都没回补」这个必须在 i+mf 才能知道的事实，标在 i 当天发出；
           而 `for k in range(1, mf+1)` 的向后扫也直接读了 `close[i+k]`。
           回测引擎按信号日期执行 → 策略提前知道未来 10 天走势。

        现版本用逐日状态机：第 t 天只读 `[0, t]`，缺口在第 t 天登记、
        回补在第 t 天确认、到期未回补的续势信号也等到 t=j+mf 才发。
        """
        sigs: List[dict] = []
        gp = float(self.params['gap_pct'])
        mf = int(self.params['max_fill_bars'])
        if ind.n < mf + 25:
            return sigs
        start = max(25, scan_start)
        n = ind.n
        gaps: dict = {}
        filled: dict = {}
        for t in range(start, n):
            # ── 1) t 当天是否跳空（跳空 = 今开 vs 昨收，t 日收盘时可知） ──
            prev_c = ind.close[t - 1]
            if prev_c > 0:
                o = ind.open_prices[t]
                if (o - prev_c) / prev_c * 100.0 >= gp:
                    gaps[t] = ('up', prev_c)
                elif (prev_c - o) / prev_c * 100.0 >= gp:
                    gaps[t] = ('dn', prev_c)
            # ── 2) 最近 mf 根内的缺口，今天是否被回补 ──
            for j in range(max(start, t - mf), t):
                g = gaps.get(j)
                if not g or filled.get(j):
                    continue
                kind, ref = g
                if kind == 'up' and ind.close[t] <= ref:
                    filled[j] = True
                    sigs.append(_mk_sig(ind, t, 'sell', '上缺口回补', self.name, '#f97316'))
                elif kind == 'dn' and ind.close[t] >= ref:
                    filled[j] = True
                    sigs.append(_mk_sig(ind, t, 'buy', '下缺口回补', self.name, self.color))
            # ── 3) 到期仍未回补 → 续势，等到 t = j+mf 才发 ──
            j = t - mf
            g = gaps.get(j)
            if g and not filled.get(j):
                kind, ref = g
                if kind == 'up' and ind.close[t] < ref:
                    sigs.append(_mk_sig(ind, t, 'buy', '上缺口续涨', self.name, self.color))
                elif kind == 'dn' and ind.close[t] > ref:
                    sigs.append(_mk_sig(ind, t, 'sell', '下缺口续跌', self.name, '#f97316'))
        return sigs


# ============================================================
#  四、动量 / 均值回归维度（补充原池）
# ============================================================

class MomentumBreakStrategy(Strategy):
    """时间序列动量 — Jegadeesh & Titman (1993)。

    实证最强的横截面因子之一。Ruttenbur & Odenkirchen 的
    "trend strength index" 用线性回归 R² 过滤弱趋势。

    buy : 过去 N 日涨幅为正 且 R² 高（趋势干净）且 价格 > MA60
    sell: 趋势破坏（R² 崩塌 或 跌破 MA60）
    """
    name = 'momentum_break'
    description = '时间序列动量+趋势强度R²过滤，Jegadeesh-Titman动量效应A股版'
    category = '动量'
    color = '#9333ea'
    params = {'mom_period': 60, 'r2_min': 0.4, 'ma_period': 60}
    weight = 0.8

    def evaluate(self, ind: IndicatorData, scan_start: int) -> List[dict]:
        sigs: List[dict] = []
        mp = int(self.params['mom_period'])
        r2m = float(self.params['r2_min'])
        map_ = int(self.params['ma_period'])
        if ind.n < max(mp, map_) + 3:
            return sigs
        ma60 = sma(ind.close, map_)
        start = max(mp, map_, scan_start)
        for i in range(start, ind.n):
            if i < mp or np.isnan(ma60[i]):
                continue
            base = ind.close[i - mp]
            if base <= 0:
                continue
            mom = (ind.close[i] - base) / base
            # 趋势强度：过去 mp 根对 (0..mp-1) 做线性回归的 R²（严格因果）
            ys = ind.close[i - mp:i + 1]
            xs = np.arange(mp + 1, dtype=np.float64)
            try:
                slope, intercept = np.polyfit(xs, ys, 1)
            except Exception:
                continue
            pred = slope * xs + intercept
            ss_res = float(np.sum((ys - pred) ** 2))
            ss_tot = float(np.sum((ys - float(np.mean(ys))) ** 2))
            if ss_tot <= 0:
                continue
            r2 = 1.0 - ss_res / ss_tot
            if mom > 0.08 and r2 >= r2m and ind.close[i] > ma60[i]:
                sigs.append(_mk_sig(ind, i, 'buy', f'动量+趋势干净(R²={r2:.2f})', self.name, self.color))
            elif (mom < 0 or ind.close[i] < ma60[i]) and r2 < 0.3:
                sigs.append(_mk_sig(ind, i, 'sell', f'趋势破坏(R²={r2:.2f})', self.name, '#f97316'))
        return sigs


class DualThRSI2Strategy(Strategy):
    """Dual Thrust Range 突破 — Connors 的日线策略。

    文献依据：Connors & Alvarez (2008)《High Probability ETF Trading》
    实证的经典日线区间突破。规则极简但统计稳健。

    buy : 今日突破 Range（max(HH,LC)-min(LL,HC)）上沿
    sell: 跌破 Range 下沿
    """
    name = 'dual_thrust'
    description = 'Dual Thrust日线区间突破，Connors-Alvarez实证经典策略'
    category = '动量'
    color = '#16a34a'
    # 窗口 5 是 Connors 原版日线 Dual Thrust 的常用值（区间取近几日高低）。
    # 病灶：window=20 时 Range 等于 20 日振幅（约 1.6 元，占股价 4%），
    # 上沿几乎不可能突破 —— 实测 5873 根只有 3 次信号，等同死策略。DM-148
    params = {'window': 5, 'atr_period': 14, 'atr_mult': 0.5}
    weight = 0.7

    def evaluate(self, ind: IndicatorData, scan_start: int) -> List[dict]:
        sigs: List[dict] = []
        win = int(self.params['window'])
        ap = int(self.params['atr_period'])
        am = float(self.params['atr_mult'])
        if ind.n < max(win, ap) + 3:
            return sigs
        atr = _atr(ind, ap)
        start = max(win, ap, scan_start)
        for i in range(start, ind.n):
            a = atr[i]
            if np.isnan(a):
                continue
            hi_c = _highest(ind.close, i - 1, win) if i >= win else np.nan
            lo_c = _lowest(ind.close, i - 1, win) if i >= win else np.nan
            hh = _highest(ind.high, i - 1, win) if i >= win else np.nan
            ll = _lowest(ind.low, i - 1, win) if i >= win else np.nan
            if any(np.isnan(x) for x in (hi_c, lo_c, hh, ll)):
                continue
            # Range = max(HH,LC) - min(LL,HC)，LC/HC 为前收盘
            prev_c = ind.close[i - 1]
            rng = max(hh, hi_c) - min(ll, lo_c)
            if rng <= 0:
                continue
            # 用 ATR 缩放，避免 Range 过窄导致信号过密
            rng = max(rng, am * a)
            upper = prev_c + rng
            lower = prev_c - rng
            if ind.close[i] > upper:
                sigs.append(_mk_sig(ind, i, 'buy', 'Dual Thrust上破', self.name, self.color))
            elif ind.close[i] < lower:
                sigs.append(_mk_sig(ind, i, 'sell', 'Dual Thrust下破', self.name, '#f97316'))
        return sigs


class BollingerSqueezeMeanRevertStrategy(Strategy):
    """布林带内均值回归（与 vol_squeeze_break 互补：那个做突破，这个做反转）。

    buy : 触及下轨且 RSI 超卖 → 反弹
    sell: 触及上轨且 RSI 超买 → 回落
    """
    name = 'boll_mean_revert'
    description = '布林带触轨+RSI极值确认的均值回归，与突破策略形成对冲'
    category = '均值回归'
    color = '#0d9488'
    params = {'rsi_buy': 30, 'rsi_sell': 70, 'std_dev': 2.0}
    weight = 0.65

    def evaluate(self, ind: IndicatorData, scan_start: int) -> List[dict]:
        sigs: List[dict] = []
        rb = float(self.params['rsi_buy'])
        rs = float(self.params['rsi_sell'])
        sd = float(self.params['std_dev'])
        mid = sma(ind.close, 20)
        std = _rolling_std(ind.close, 20)   # M53：原逐根 np.std 循环 → 滚动批量归约
        up, dn = mid + sd * std, mid - sd * std
        start = max(21, scan_start)
        for i in range(start, ind.n):
            c, u, d, r = ind.close[i], up[i], dn[i], ind.rsi[i]
            if any(np.isnan(x) for x in (u, d, r)):
                continue
            # 昨收在带内，今收跌破下轨（真跌破而非触及）
            prev_in = (ind.close[i - 1] <= up[i - 1] and ind.close[i - 1] >= dn[i - 1]) \
                if not np.isnan(up[i - 1]) and not np.isnan(dn[i - 1]) else False
            if c < d and r <= rb and prev_in:
                sigs.append(_mk_sig(ind, i, 'buy', f'跌破下轨+RSI{r:.0f}', self.name, self.color))
            prev_in2 = (ind.close[i - 1] <= up[i - 1] and ind.close[i - 1] >= dn[i - 1]) \
                if not np.isnan(up[i - 1]) and not np.isnan(dn[i - 1]) else False
            if c > u and r >= rs and prev_in2:
                sigs.append(_mk_sig(ind, i, 'sell', f'突破上轨+RSI{r:.0f}', self.name, '#f97316'))
        return sigs


class TurnoverShrinkStrategy(Strategy):
    """换手率萎缩后放量（筹码集中）— A股筹码结构特有形态。

    逻辑：换手率长期低迷说明筹码锁定、抛压小；一旦放量突破
    说明主力吸筹完成启动。这个视角（筹码/换手）在原池完全缺失。
    """
    name = 'turnover_shrink'
    description = '换手率萎缩至低位后放量突破，筹码集中的A股特色形态'
    category = 'A股特色'
    color = '#7c3aed'
    params = {'turn_ma': 20, 'shrink_lookback': 60, 'shrink_ratio': 0.6,
              'expand_ratio': 2.0, 'brk_lookback': 20}
    weight = 0.6

    def evaluate(self, ind: IndicatorData, scan_start: int) -> List[dict]:
        sigs: List[dict] = []
        tm = int(self.params['turn_ma'])
        sl = int(self.params['shrink_lookback'])
        sr = float(self.params['shrink_ratio'])
        er = float(self.params['expand_ratio'])
        bl = int(self.params['brk_lookback'])
        if ind.n < tm + sl + bl + 5:
            return sigs
        # 换手率代理：日成交量 / 20日均量（无流通股本数据时的等效口径）
        vma = sma(ind.volume, tm)
        start = max(tm, sl, bl, scan_start)
        for i in range(start, ind.n):
            v, vm = ind.volume[i], vma[i]
            if np.isnan(vm) or vm <= 0 or v <= 0:
                continue
            turn = v / vm
            hist = vma[i - sl:i]
            hist = hist[~np.isnan(hist)]
            if len(hist) < 10 or float(np.mean(hist)) <= 0:
                continue
            base = float(np.mean(hist)) / vma[i] if vma[i] else 0
            if base <= 0:
                continue
            rel = turn / base            # 相对换手
            hi = _highest(ind.high, i - 1, bl) if i >= bl else np.nan
            lo = _lowest(ind.low, i - 1, bl) if i >= bl else np.nan
            if np.isnan(hi) or np.isnan(lo):
                continue
            # 前期相对换手长期萎缩 → 当前放量突破
            if ind.close[i] > hi and rel > er and rel > sr:
                sigs.append(_mk_sig(ind, i, 'buy', '缩量筹码集中后放量突破', self.name, self.color))
            elif ind.close[i] < lo and rel > er:
                sigs.append(_mk_sig(ind, i, 'sell', '放量破位', self.name, '#f97316'))
        return sigs


# ============================================================
#  注册表
# ============================================================

class TrendQualityRSQRStrategy(Strategy):
    """趋势质量（RSQR）— 用 20 日线性回归的 R² 判断趋势"干净程度"。

    因子出处：Qlib Alpha158 的 `RSQR{w}` / `SLOPE{w}` 系列
    （Microsoft qlib: `qlib/contrib/data/loader.py` 的 Alpha158 定义，
    `RSQR20 = 1 - SSres/SStot`，`SLOPE20 = 对时间轴的回归斜率）。

    与池内既有策略的区别（这是它能进池的唯一理由）：
      现有趋势类策略（ma_cross / macd_cross / breakout / king_strategy_v7）
      只看**方向**（有没有上穿、有没有破位），不看**质量**。
      同样的"均线多头排列"，可能是慢慢爬（R² 0.9），
      也可能是暴涨暴跌来回抽（R² 0.1）——后者追进去大概率被埋。
      RSQR 正好量化这件事，是原池完全没有的维度。

    逻辑（趋势中的回调低吸，不是追突破）：
      buy : R² >= r2_min 且 斜率 > 0 且 收盘价回踩到 ma10 附近（-band ~ +0.4band）
            且 站在 ma20 之上
      sell: R² >= r2_min 且 斜率转负 且 收盘价跌破 ma10

    因果性：第 i 天只用 `close[i-w+1 : i+1]`，指标用 ind 现成的 ma10/ma20，
            不做任何向后切片（见本文件顶部铁律①）。
    买卖对称：两侧都有（铁律②）。同时用 prev_state 做边沿触发 ——
            只在一波行情的**第一天**发信号，避免趋势中连续 5 天报同一个买点
            把信号集合撑大（会污染 Jaccard 冗余度与组合搜索的频次口径）。
    """
    name = 'trend_quality_rsqr'
    description = '趋势质量RSQR：20日回归R²筛"干净上升趋势"，回踩ma10低吸'
    category = '趋势质量'
    color = '#7c3aed'
    params = {'window': 20, 'r2_min': 0.70, 'slope_min': 0.001,
              'band_pct': 3.0, 'edge_trigger': True}
    weight = 0.5

    def evaluate(self, ind: IndicatorData, scan_start: int) -> List[dict]:
        sigs: List[dict] = []
        w = int(self.params['window'])
        r2_min = float(self.params['r2_min'])
        slope_min = float(self.params['slope_min'])
        band = float(self.params['band_pct']) / 100.0
        edge = bool(self.params.get('edge_trigger', True))
        if ind.n < w + 10 or w < 5:
            return sigs

        start = max(w, int(scan_start or 0))
        xs = np.arange(w, dtype=np.float64)
        xm = float(xs.mean())
        sxx = float(((xs - xm) ** 2).sum())
        if sxx <= 0:
            return sigs

        prev_buy = False
        prev_sell = False
        for i in range(start, ind.n):
            lo = i - w + 1
            if lo < 0:
                continue
            c = ind.close[lo:i + 1]                 # 含当前根，纯因果
            if len(c) != w or not np.all(np.isfinite(c)):
                continue
            ma10 = float(ind.ma10[i])
            ma20 = float(ind.ma20[i])
            px = float(ind.close[i])
            if not (np.isfinite(ma10) and np.isfinite(ma20)) or ma10 <= 0 or ma20 <= 0:
                continue

            ym = float(c.mean())
            cov = float(((xs - xm) * (c - ym)).sum())
            slope = cov / sxx
            ss_tot = float(((c - ym) ** 2).sum())
            if ss_tot <= 0:
                continue
            yhat = slope * (xs - xm) + ym
            ss_res = float(((c - yhat) ** 2).sum())
            r2 = 1.0 - ss_res / ss_tot
            slope_pct = slope / max(ym, 1e-9)        # 日均涨幅（归一化，跨股票可比）
            dev = px / ma10 - 1.0                    # 相对 ma10 偏离

            is_buy = (r2 >= r2_min and slope_pct >= slope_min
                      and -band <= dev <= band * 0.4 and px > ma20)
            is_sell = (r2 >= r2_min and slope_pct <= -slope_min and px < ma10)

            if is_buy and (not edge or not prev_buy):
                sigs.append(_mk_sig(ind, i, 'buy', '趋势质量RSQR', self.name, self.color))
            if is_sell and (not edge or not prev_sell):
                sigs.append(_mk_sig(ind, i, 'sell', '趋势质量RSQR', self.name, self.color))
            prev_buy, prev_sell = is_buy, is_sell
        return sigs


def register_extended(registry) -> List[Strategy]:
    """把 12 个扩展策略注册进给定 registry，返回实例列表。"""
    items = [
        ATRBreakoutStrategy(),
        VolatilitySqueezeBreakStrategy(),
        VolatilityRegimeSwitchStrategy(),
        OBVTrendConfirmStrategy(),
        VolumePriceDivergenceStrategy(),
        LowVolumeConsolidationStrategy(),
        LimitUpOpenStrategy(),
        GapFillStrategy(),
        MomentumBreakStrategy(),
        DualThRSI2Strategy(),
        BollingerSqueezeMeanRevertStrategy(),
        TurnoverShrinkStrategy(),
        TrendQualityRSQRStrategy(),
    ]
    for s in items:
        registry.register(s)
    return items


EXTENDED_STRATEGIES = [
    ATRBreakoutStrategy, VolatilitySqueezeBreakStrategy,
    VolatilityRegimeSwitchStrategy, OBVTrendConfirmStrategy,
    VolumePriceDivergenceStrategy, LowVolumeConsolidationStrategy,
    LimitUpOpenStrategy, GapFillStrategy, MomentumBreakStrategy,
    DualThRSI2Strategy, BollingerSqueezeMeanRevertStrategy,
    TurnoverShrinkStrategy,
    TrendQualityRSQRStrategy,
]
