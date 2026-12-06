"""
技术指标计算（prepare_analysis_params）与 prompt 精简（simplify_prompt）。
纯 numpy/pandas 实现，不依赖 ta-lib。
"""
import logging

log = logging.getLogger('stock-app')


def _series(col):
    return col.astype(float).values


# ── M99：无涨跌幅交易日口径（与前端 M97 `FavoritesView::irregularDays` 同判据） ──
# 任意板块单日涨跌幅上限：主板 10% / 创业板·科创 20% / 北交所 30% ⇒ |单日涨跌| > 31%
# 必为「无涨跌幅交易日」（新股上市前 5 日 / 退市整理期 / 1996 前无限价市场）。
# 【已知边界 m99-b1】该判据在**不复权**数据上亦会命中「除权除息日」的跳变（价格级差非涨跌幅）
#   —— 前端 M97 已把 除权跳变 一并计入并注记为「无涨跌幅交易日」；本轮**沿用同一判据**以保
#   「口径统一」（M99 明令不得各自造词），并已立卡另修（见 QUEUE / DM-482 边界②）。
# 该形态是**真实数据、不得删除**；但它会让 52 周高低 / 区间涨跌幅 / 最大单日涨跌 等
# **派生值显得离谱** ⇒ 消费这些派生值的展示位给一句**中性口径注记**
# （对照 DM-373「失败 vs 真实数值」家族 / M97 / DM-479：只注明口径，不宣称异常、不改数字）。
IRREGULAR_CHG_PCT = 31.0


def irregular_days(closes, threshold=IRREGULAR_CHG_PCT):
    """返回「无涨跌幅交易日」在序列中的下标列表（判据同前端 M97）。"""
    out = []
    for i in range(1, len(closes)):
        prev = closes[i - 1]
        if not prev:
            continue
        chg = (closes[i] - prev) / prev * 100.0
        if abs(chg) > threshold:
            out.append(i)
    return out


def irregular_note(count):
    """口径注记文案（单一口径源：任何消费『含无涨跌幅交易日的窗口派生值』的展示位共用，
    与前端 M97 `FavoritesView.vue` ⑦卡 `.range-note` 措辞同款，不得各自造词）。
    返回空串表示无需注记（count=0）。"""
    if not count:
        return ''
    return (f"含 {count} 个无涨跌幅交易日（新股上市前5日 / 退市整理等），"
            f"区间派生值（52周高低 / 区间涨跌幅 / 最大单日涨跌）已含该口径")


def calc_ma(close, n):
    import numpy as np
    # M99：pandas 3.x 下 Series[-1] 抛 KeyError（不再有整数位置回退）——
    # 当历史不足 n 根（如次新股 11 根 < ma60 的 60）时，整块【技术指标】会被
    # _build_data_snapshot 的 except 静默丢弃。此处统一转 ndarray 再做位置索引。
    c = np.asarray(close, dtype=float)
    if len(c) < n:
        return float(c[-1]) if len(c) else 0.0
    return float(np.mean(c[-n:]))


def calc_kdj(high, low, close, n=9):
    """KDJ 随机指标，返回最后一天 (K, D, J)。递推 SMA(3,1)。"""
    import numpy as np
    h = _series(high)
    l = _series(low)
    c = _series(close)
    m = len(c)
    if m < n + 1:
        return 50.0, 50.0, 50.0
    k, d = 50.0, 50.0
    for i in range(n - 1, m):
        hh = float(np.max(h[i - n + 1:i + 1]))
        ll = float(np.min(l[i - n + 1:i + 1]))
        rsv = 50.0 if hh == ll else (c[i] - ll) / (hh - ll) * 100.0
        k = 2 / 3 * k + 1 / 3 * rsv
        d = 2 / 3 * d + 1 / 3 * k
    j = 3 * k - 2 * d
    return float(k), float(d), float(j)


def calc_volume_ratio(volume, n=5):
    """量比：当日成交量 / 前 n 日均量（近似量比）"""
    import numpy as np
    v = _series(volume)
    if len(v) < n + 1:
        return 1.0
    avg = float(np.mean(v[-n - 1:-1]))
    return float(v[-1] / avg) if avg > 0 else 1.0


def calc_macd(close, fast=12, slow=26, signal=9):
    import numpy as np
    """返回 (DIF, DEA, MACD柱) 的最后值"""
    c = _series(close)
    if len(c) < slow + signal:
        return 0.0, 0.0, 0.0
    ema_fast = np.zeros(len(c))
    ema_slow = np.zeros(len(c))
    ema_fast[0] = c[0]
    ema_slow[0] = c[0]
    k_f = 2.0 / (fast + 1)
    k_s = 2.0 / (slow + 1)
    for i in range(1, len(c)):
        ema_fast[i] = c[i] * k_f + ema_fast[i - 1] * (1 - k_f)
        ema_slow[i] = c[i] * k_s + ema_slow[i - 1] * (1 - k_s)
    dif = ema_fast - ema_slow
    dea = np.zeros(len(dif))
    dea[0] = dif[0]
    k_d = 2.0 / (signal + 1)
    for i in range(1, len(dif)):
        dea[i] = dif[i] * k_d + dea[i - 1] * (1 - k_d)
    macd = (dif - dea) * 2
    return float(dif[-1]), float(dea[-1]), float(macd[-1])


def calc_rsi(close, n=14):
    import numpy as np
    c = _series(close)
    if len(c) <= n:
        return 50.0
    diff = np.diff(c)
    gains = np.where(diff > 0, diff, 0.0)
    losses = np.where(diff < 0, -diff, 0.0)
    avg_gain = np.mean(gains[-n:])
    avg_loss = np.mean(losses[-n:])
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return float(100 - 100 / (1 + rs))


def calc_cci(high, low, close, n=14):
    import numpy as np
    h = _series(high)
    l = _series(low)
    c = _series(close)
    if len(c) < n:
        return 0.0
    tp = (h + l + c) / 3
    tp_n = tp[-n:]
    ma = np.mean(tp_n)
    md = np.mean(np.abs(tp_n - ma))
    if md == 0:
        return 0.0
    return float((tp[-1] - ma) / (0.015 * md))


def calc_adx(high, low, close, n=14):
    import numpy as np
    """返回 (ADX, +DI, -DI) 的最后值"""
    h = _series(high)
    l = _series(low)
    c = _series(close)
    if len(c) < n + 1:
        return 0.0, 0.0, 0.0
    tr = np.zeros(len(c))
    plus_dm = np.zeros(len(c))
    minus_dm = np.zeros(len(c))
    for i in range(1, len(c)):
        tr[i] = max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
        up = h[i] - h[i - 1]
        dn = l[i - 1] - l[i]
        plus_dm[i] = up if (up > dn and up > 0) else 0.0
        minus_dm[i] = dn if (dn > up and dn > 0) else 0.0
    atr = np.convolve(tr, np.ones(n) / n, mode='valid')
    plus = np.convolve(plus_dm, np.ones(n) / n, mode='valid')
    minus = np.convolve(minus_dm, np.ones(n) / n, mode='valid')
    if len(atr) == 0 or atr[-1] == 0:
        return 0.0, 0.0, 0.0
    pdi = 100 * plus[-1] / atr[-1]
    mdi = 100 * minus[-1] / atr[-1]
    if pdi + mdi == 0:
        adx = 0.0
    else:
        dx = 100 * abs(pdi - mdi) / (pdi + mdi)
        adx = dx  # 简化：取最后 DX 作为 ADX 近似
    return float(adx), float(pdi), float(mdi)


def calc_support_resistance(df, lookback=60):
    import numpy as np
    """基于近期高低点计算支撑/阻力/止损位"""
    high = _series(df['high'])
    low = _series(df['low'])
    close = _series(df['close'])
    n = min(lookback, len(close))
    if n < 5:
        return float(close[-1]), float(close[-1]), float(close[-1])
    recent_high = high[-n:]
    recent_low = low[-n:]
    resistance = float(np.percentile(recent_high, 80))
    support = float(np.percentile(recent_low, 20))
    stop_loss = float(min(recent_low[-10:])) if len(recent_low) >= 10 else float(recent_low[0])
    return support, resistance, stop_loss


def prepare_analysis_params(data, name, pure_code):
    """构建技术指标上下文参数 dict"""
    close = data['close']
    high = data['high'] if 'high' in data.columns else data['close']
    low = data['low'] if 'low' in data.columns else data['close']
    volume = data['volume'] if 'volume' in data.columns else pd_zeros(len(data))

    ma5 = calc_ma(close, 5)
    ma20 = calc_ma(close, 20)
    ma60 = calc_ma(close, 60)
    dif, dea, macd = calc_macd(close)
    rsi = calc_rsi(close, 14)
    cci = calc_cci(high, low, close, 14)
    adx, pdi, mdi = calc_adx(high, low, close, 14)
    kdj_k, kdj_d, kdj_j = calc_kdj(high, low, close, 9)
    vol_ratio = calc_volume_ratio(volume, 5)
    support, resistance, stop_loss = calc_support_resistance(data)

    # 多空信号计数（简化规则）
    bull = 0
    bear = 0
    if dif > dea:
        bull += 1
    else:
        bear += 1
    if close.iloc[-1] > ma20:
        bull += 1
    else:
        bear += 1
    if rsi > 50:
        bull += 1
    else:
        bear += 1
    if pdi > mdi:
        bull += 1
    else:
        bear += 1
    net = bull - bear
    threshold = 2

    # ── 补全字段：涨跌幅/52周高低/振幅（供 AI 完整数据包，避免"数据不足"） ──
    def _pct(a, b):
        return round((a - b) / b * 100, 2) if b else None
    close_list = [float(x) for x in close]
    chg_5d = _pct(close_list[-1], close_list[-6]) if len(close_list) >= 6 else None
    chg_20d = _pct(close_list[-1], close_list[-21]) if len(close_list) >= 21 else None
    high_list = [float(x) for x in high]
    low_list = [float(x) for x in low]
    high_52w = max(high_list[-250:]) if high_list else None
    low_52w = min(low_list[-250:]) if low_list else None
    prev_close = close_list[-2] if len(close_list) >= 2 else None
    amplitude = round((high_list[-1] - low_list[-1]) / prev_close * 100, 2) if (high_list and low_list and prev_close) else None

    # ── M99：无涨跌幅交易日计数（供消费派生值的展示位给中性口径注记） ──
    _irr = irregular_days(close_list)
    irregular_cnt = len(_irr)
    irregular_recent20 = len([i for i in _irr if i >= len(close_list) - 20])

    return {
        'cur': float(close.iloc[-1]),
        'volume': float(volume.iloc[-1]),
        'ma5': ma5, 'ma20': ma20, 'ma60': ma60,
        'macd': dif, 'dea': dea, 'macd_hist': macd,
        'rsi': rsi, 'cci': cci,
        'adx': adx, 'plus_di': pdi, 'minus_di': mdi,
        'support': support, 'resistance': resistance, 'stop_loss': stop_loss,
        'kdj_k': kdj_k, 'kdj_d': kdj_d, 'kdj_j': kdj_j,
        'vol_ratio': vol_ratio,
        'chg_5d': chg_5d, 'chg_20d': chg_20d,
        'high_52w': high_52w, 'low_52w': low_52w, 'amplitude': amplitude,
        'irregular_days': irregular_cnt, 'irregular_recent20': irregular_recent20,
        'bull_count': bull, 'bear_count': bear, 'net': net, 'threshold': threshold,
    }


def pd_zeros(n):
    import numpy as np
    import pandas as pd
    return pd.Series(np.zeros(n))


def simplify_prompt(context, max_chars=3000):
    """精简 prompt，控制 token 消耗"""
    if not context:
        return context
    return context if len(context) <= max_chars else context[:max_chars]
