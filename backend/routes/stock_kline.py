import sys
import os
import time
import logging
import traceback
import threading
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
from flask import Blueprint, jsonify, request, Response

log = logging.getLogger('stock-app')

LOG_SEP = "─" * 50
LOG_BORDER = "═" * 60

PARENT_DIR = os.path.join(os.path.dirname(__file__), '..', '..')

from ..services.stock_service import get_realtime_data, get_stock_info, get_history_kline, is_trading_hours, merge_realtime_to_history, market_phase
from ..services.swr_cache import SWRCache   # M113：进程级 single-flight + SWR 单一真相源

_executor = ThreadPoolExecutor(max_workers=48)  # P4 压测优化：8 股票并发下 16 线程被打满致 504 → 48

# 指标+信号结果缓存：**进程级 single-flight + SWR**（M113 收敛到公共 `SWRCache`）。
# 原实现：手写 30s TTL + `_ind_sig_building` 防击穿 + `_ind_sig_done` 事件 —— 只解决了
#   「并发冷各算一遍」，TTL 到期后首个请求仍**同步阻塞**重建。M113 统一为 SWRCache：
#   age<30 直返 / 30≤age<120 返旧值 + 后台重建 / 超 120 或冷则单飞；失败不缓存。
_ind_sig_store = SWRCache(ttl=30, max_age=120, name='kline', max_entries=24)
# 兼容旧探针（tools/research/m5_kline_cold_profile.py::force_cold 的 `.clear()`；其 try/except 已兜底）
_ind_sig_cache = _ind_sig_store.store
_ind_sig_lock = _ind_sig_store.lock


# ============================================================
# M53：kline_for_strategy 组装（纯函数，便于字节级等价性回归）
# ============================================================
# 指标字段 → round 位数（与原内联循环逐字对应）
_IND_K2 = ('ma5', 'ma10', 'ma20', 'ma30', 'ma60', 'ma120', 'ma250', 'ema12', 'ema26',
           'rsi6', 'rsi12', 'rsi', 'k', 'd', 'j', 'bb_upper', 'bb_mid', 'bb_lower',
           'cci', 'wr14', 'wr28', 'plus_di', 'minus_di', 'adx', 'sar', 'obv',
           'hist_high', 'hist_low')
_IND_K4 = ('macd', 'macd_signal', 'macd_hist', 'dma_diff', 'trix')


def _assemble_kline_rows(df, ind, tail_n):
    """组装 kline_for_strategy（与旧内联循环**逐字节等价**，仅消除逐字段开销）。

    旧实现每根 × 每字段调用 `_safe = lambda arr,i,r: round(float(arr[i]),r) if not np.isnan(arr[i]) else None`
    —— 6018 根 × 35 字段 ≈ 21 万次 `np.isnan(numpy 标量)` 的 ufunc 分派。本实现一次性把每条
    指标数组预转 Python float 列表（`_col`）并完成 NaN→None / round，循环内只做列表索引。

    ind: dict，键为上面两组字段名（ma5..hist_low + vr/psy），值为与 df 等长的 numpy 数组。
    """
    n = len(df)
    dates_arr = [str(d) for d in df['date'].values]
    _raw_flags = df['is_realtime'].tolist() if 'is_realtime' in df.columns else [False] * n
    rt_flag_arr = [True if v is True else False for v in _raw_flags]
    _inc_refresh = bool(tail_n) and tail_n <= 50   # 与路由同：盘中增量刷新(limit≤50)
    _full_start = max(0, n - 500) if _inc_refresh else 0

    def _col(a, r=2):          # NaN → None（对应原 _safe）
        return [round(x, r) if x == x else None for x in a.tolist()]

    def _plain(a, r=2):        # 无 NaN 分支（对应原 round(float(...),r)）
        return [round(x, r) for x in a.tolist()]

    c_open = _plain(df['open'].values)
    c_high = _plain(df['high'].values)
    c_low = _plain(df['low'].values)
    c_close = _plain(df['close'].values)
    c_vol = _plain(df['volume'].values)
    c_ma5 = _col(ind['ma5']); c_ma10 = _col(ind['ma10']); c_ma20 = _col(ind['ma20'])
    c_ma30 = _col(ind['ma30']); c_ma60 = _col(ind['ma60']); c_ma120 = _col(ind['ma120'])
    c_ma250 = _col(ind['ma250'])
    c_ema12 = _col(ind['ema12']); c_ema26 = _col(ind['ema26'])
    c_macd = _col(ind['macd'], 4); c_sig = _col(ind['macd_signal'], 4); c_hist = _col(ind['macd_hist'], 4)
    c_rsi6 = _col(ind['rsi6']); c_rsi12 = _col(ind['rsi12']); c_rsi = _col(ind['rsi'])
    c_k = _col(ind['k']); c_d = _col(ind['d']); c_j = _col(ind['j'])
    c_bu = _col(ind['bb_upper']); c_bm = _col(ind['bb_mid']); c_bl = _col(ind['bb_lower'])
    c_cci = _col(ind['cci']); c_wr14 = _col(ind['wr14']); c_wr28 = _col(ind['wr28'])
    c_pdi = _col(ind['plus_di']); c_mdi = _col(ind['minus_di']); c_adx = _col(ind['adx'])
    c_sar = _col(ind['sar']); c_obv = _col(ind['obv'])
    c_vr = _plain(ind['vr']); c_psy = _plain(ind['psy'])
    c_dma = _col(ind['dma_diff'], 4); c_trix = _col(ind['trix'], 4)
    c_hh = _col(ind['hist_high']); c_hl = _col(ind['hist_low'])

    rows = []
    for i in range(n):
        _item = {
            'time': dates_arr[i],
            'open': c_open[i], 'high': c_high[i], 'low': c_low[i],
            'close': c_close[i], 'volume': c_vol[i],
            'is_realtime': bool(rt_flag_arr[i]),
        }
        if i >= _full_start:
            _item.update({
                'ma5': c_ma5[i], 'ma10': c_ma10[i], 'ma20': c_ma20[i],
                'ma30': c_ma30[i], 'ma60': c_ma60[i], 'ma120': c_ma120[i], 'ma250': c_ma250[i],
                'ema12': c_ema12[i], 'ema26': c_ema26[i],
                'macd': c_macd[i], 'macd_signal': c_sig[i], 'macd_hist': c_hist[i],
                'rsi6': c_rsi6[i], 'rsi12': c_rsi12[i], 'rsi': c_rsi[i],
                'k': c_k[i], 'd': c_d[i], 'j': c_j[i],
                'bb_upper': c_bu[i], 'bb_mid': c_bm[i], 'bb_lower': c_bl[i],
                'cci': c_cci[i], 'wr14': c_wr14[i], 'wr28': c_wr28[i],
                'plus_di': c_pdi[i], 'minus_di': c_mdi[i], 'adx': c_adx[i],
                'sar': c_sar[i], 'obv': c_obv[i], 'vr': c_vr[i], 'psy': c_psy[i],
                'dma_diff': c_dma[i], 'trix': c_trix[i],
                'hist_high': c_hh[i], 'hist_low': c_hl[i],
            })
        rows.append(_item)
    return rows


def _compute_ind_sig(df, tail_n, enabled_strategies):
    """计算技术指标 + 检测交易信号 + 统计摘要 —— **纯函数**（df 进、三元组出）。

    返回 `(kline_for_strategy, signals, summary)`；无请求上下文依赖（可被 SWR 后台线程调用）。
    talib 缺失时抛 `ImportError`（由路由按原语义降级为原始 OHLCV）。
    （M113 从路由内联体抽出：既供请求路径调用，也供 SWR 后台重建复用。）
    """
    import talib
    import numpy as np

    log.info(f"  │   └─ 库加载成功，开始计算各项指标...")
    t1 = time.time()

    close = np.array(df['close'].values, dtype=np.float64)
    high = np.array(df['high'].values, dtype=np.float64)
    low = np.array(df['low'].values, dtype=np.float64)
    volume = np.array(df['volume'].values, dtype=np.float64)
    open_prices = np.array(df['open'].values, dtype=np.float64)

    # ========== 均线系统 ==========
    log.info(f"  │   ├─ [2.1] 计算均线系统 MA5/10/20/30/60/120/250...")
    ma5 = talib.SMA(close, timeperiod=5)
    ma10 = talib.SMA(close, timeperiod=10)
    ma20 = talib.SMA(close, timeperiod=20)
    ma30 = talib.SMA(close, timeperiod=30)
    ma60 = talib.SMA(close, timeperiod=60) if len(close) >= 60 else np.full(len(close), np.nan)
    ma120 = talib.SMA(close, timeperiod=120) if len(close) >= 120 else np.full(len(close), np.nan)
    ma250 = talib.SMA(close, timeperiod=250) if len(close) >= 250 else np.full(len(close), np.nan)

    # EMA指数移动平均
    log.info(f"  │   ├─ [2.2] 计算指数移动平均 EMA12/26...")
    ema12 = talib.EMA(close, timeperiod=12)
    ema26 = talib.EMA(close, timeperiod=26)

    # ========== MACD系列 ==========
    log.info(f"  │   ├─ [2.3] 计算MACD指标...")
    macd, macd_signal, macd_hist = talib.MACD(close, fastperiod=12, slowperiod=26, signalperiod=9)

    # ========== 超买超卖指标 ==========
    log.info(f"  │   ├─ [2.4] 计算RSI指标 RSI6/12/14/24...")
    rsi6 = talib.RSI(close, timeperiod=6)
    rsi12 = talib.RSI(close, timeperiod=12)
    rsi24 = talib.RSI(close, timeperiod=24)
    rsi = talib.RSI(close, timeperiod=14)  # 标准RSI

    # 威廉指标（np.errstate 吞掉一字板除零警告——np.where 两分支都会先算）
    log.info(f"  │   ├─ [2.5] 计算威廉指标 WR14/28...")
    with np.errstate(divide='ignore', invalid='ignore'):
        wr14 = np.where(talib.MAX(high, 14) - talib.MIN(low, 14) != 0,
            100 - (talib.MAX(high, 14) - close) / (talib.MAX(high, 14) - talib.MIN(low, 14)) * 100, 50)
        wr28 = np.where(talib.MAX(high, 28) - talib.MIN(low, 28) != 0,
            100 - (talib.MAX(high, 28) - close) / (talib.MAX(high, 28) - talib.MIN(low, 28)) * 100, 50)

    # CCI顺势指标
    log.info(f"  │   ├─ [2.6] 计算CCI顺势指标...")
    cci = talib.CCI(high, low, close, timeperiod=14)

    # ========== KDJ随机指标 ==========
    log.info(f"  │   ├─ [2.7] 计算KDJ随机指标...")
    k, d = talib.STOCH(high, low, close, fastk_period=9, slowk_period=3, slowd_period=3)
    j = 3 * k - 2 * d

    # ========== 布林带 ==========
    log.info(f"  │   ├─ [2.8] 计算布林带 BOLL...")
    bb_upper, bb_mid, bb_lower = talib.BBANDS(close, timeperiod=20, nbdevup=2, nbdevdn=2)

    # ========== DMI趋向指标 ==========
    log.info(f"  │   ├─ [2.9] 计算DMI趋向指标...")
    plus_di = talib.PLUS_DI(high, low, close, timeperiod=14)
    minus_di = talib.MINUS_DI(high, low, close, timeperiod=14)
    adx = talib.ADX(high, low, close, timeperiod=14)

    # ========== SAR抛物转向 ==========
    log.info(f"  │   ├─ [2.10] 计算SAR抛物转向指标...")
    sar = talib.SAR(high, low, acceleration=0.02, maximum=0.2)

    # ========== 能量潮指标 ==========
    log.info(f"  │   ├─ [2.11] 计算OBV能量潮指标...")
    obv = talib.OBV(close, volume)

    # ========== 成交量变异率 ==========
    log.info(f"  │   ├─ [2.12] 计算成交量变异率 VR...")
    # DM-119：标准 VR(26)=近26日上涨量/(下跌量+平量折半)×100（>450 超买 / <70 超卖）。
    # 原实现 np.cumsum(direction*volume) 是 OBV 式累计净值，曲线单调膨胀，超买超卖判读完全失效
    vr = np.full(len(close), 100.0)
    vr_period = 26
    _up_vol = np.zeros(len(close)); _dn_vol = np.zeros(len(close)); _fl_vol = np.zeros(len(close))
    _up_vol[1:] = np.where(close[1:] > close[:-1], volume[1:], 0)
    _dn_vol[1:] = np.where(close[1:] < close[:-1], volume[1:], 0)
    _fl_vol[1:] = np.where(close[1:] == close[:-1], volume[1:], 0)
    for i in range(vr_period, len(close)):
        up_s = _up_vol[i - vr_period:i].sum(); dn_s = _dn_vol[i - vr_period:i].sum(); fl_s = _fl_vol[i - vr_period:i].sum()
        _denom = dn_s + 0.5 * fl_s
        vr[i] = (up_s + 0.5 * fl_s) / _denom * 100 if _denom > 0 else 100.0

    # ========== 心理线 ==========
    log.info(f"  │   ├─ [2.13] 计算心理线 PSY...")
    psy = np.full(len(close), 50.0)
    up_mask = close[1:] > close[:-1]
    # DM-102：PSY(12) 窗口修正——up_mask[j] 表示第 j+1 天涨跌，近 12 天上涨数应为
    # sum(up_mask[i-12:i])；原 [i-13:i-1] 偏移一天（统计到第 i-1 天的旧数据）
    for i in range(12, len(close)):
        psy[i] = np.sum(up_mask[i-12:i]) / 12 * 100

    # ========== DMA平均线差 ==========
    log.info(f"  │   ├─ [2.14] 计算DMA平均线差...")
    dma10 = talib.SMA(close, timeperiod=10)
    dma50 = talib.SMA(close, timeperiod=50)
    dma_diff = dma10 - dma50

    # ========== TRIX三重指数平滑 ==========
    log.info(f"  │   ├─ [2.15] 计算TRIX三重指数平滑...")
    ema1 = talib.EMA(close, timeperiod=12)
    ema2 = talib.EMA(ema1, timeperiod=12)
    ema3 = talib.EMA(ema2, timeperiod=12)
    trix = np.zeros(len(close))
    mask = (~np.isnan(ema3)) & (~np.isnan(np.roll(ema3, 1))) & (np.roll(ema3, 1) != 0)
    mask[0] = False
    trix[mask] = (ema3[mask] - np.roll(ema3, 1)[mask]) / np.roll(ema3, 1)[mask] * 100

    # ========== 历史高低点 ==========
    log.info(f"  │   ├─ [2.16] 计算历史高低点 (250日)...")
    lookback = min(250, len(close))
    hist_high = np.full(len(close), np.nan)
    hist_low = np.full(len(close), np.nan)
    for i in range(lookback - 1, len(close)):
        hist_high[i] = high[i-lookback+1:i+1].max()
        hist_low[i] = low[i-lookback+1:i+1].min()

    log.info(f"  │   ✓ [成功] 技术指标计算完成 (MA/MACD/RSI/KDJ/BOLL/DMI/SAR/OBV/VR/PSY/DMA/TRIX/历史高低点)")
    elapsed_indicators = (time.time() - t1) * 1000
    log.info(f"  │   └─ 指标计算耗时: {elapsed_indicators:.0f}ms")

    # 阶段3: 使用策略系统检测交易信号
    log.info(f"  ┌─ [步骤3] 使用策略系统检测交易信号")
    t2 = time.time()

    # 向量化构建K线数据（替代逐行iterrows）
    # M53：整段组装抽到 _assemble_kline_rows（纯函数），指标字段一次性预转
    # Python float 列表，消除原逐字段 `_safe` 的 np.isnan(numpy 标量) ufunc 开销；
    # 输出与原内联循环逐字节一致（护栏 tools/research/m53_kline_cpu_equiv.py）。
    kline_for_strategy = _assemble_kline_rows(df, {
        'ma5': ma5, 'ma10': ma10, 'ma20': ma20, 'ma30': ma30, 'ma60': ma60,
        'ma120': ma120, 'ma250': ma250, 'ema12': ema12, 'ema26': ema26,
        'macd': macd, 'macd_signal': macd_signal, 'macd_hist': macd_hist,
        'rsi6': rsi6, 'rsi12': rsi12, 'rsi': rsi, 'k': k, 'd': d, 'j': j,
        'bb_upper': bb_upper, 'bb_mid': bb_mid, 'bb_lower': bb_lower,
        'cci': cci, 'wr14': wr14, 'wr28': wr28,
        'plus_di': plus_di, 'minus_di': minus_di, 'adx': adx,
        'sar': sar, 'obv': obv, 'vr': vr, 'psy': psy,
        'dma_diff': dma_diff, 'trix': trix,
        'hist_high': hist_high, 'hist_low': hist_low,
    }, tail_n)

    # 使用策略系统检测信号
    from ..services.strategy import detect_signals_by_strategies
    log.info(f"  ├─ 传入策略过滤: {enabled_strategies}")
    # 性能优化：K线接口只检测最近 500 根信号（指标全量计算，历史信号不返回，耗时 -80%）
    signals = detect_signals_by_strategies(kline_for_strategy, enabled_strategies, scan_window=500)
    log.info(f"  ├─ 返回信号数: {len(signals)}, 策略分布: {dict((s, sum(1 for x in signals if x.get('strategy')==s)) for s in set(x.get('strategy','') for x in signals))}")

    elapsed_signals = (time.time() - t2) * 1000
    log.info(f"  │   ✓ [成功] 检测到 {len(signals)} 个交易信号")
    log.info(f"  │     ├─ 买入信号: {len([s for s in signals if s['type'] == 'buy'])} 个")
    log.info(f"  │     └─ 卖出信号: {len([s for s in signals if s['type'] == 'sell'])} 个")
    log.info(f"  └─ 耗时: {elapsed_signals:.0f}ms")

    kline = kline_for_strategy
    latest = kline[-1] if kline else {}
    buy_signals = [s for s in signals if s['type'] == 'buy']
    sell_signals = [s for s in signals if s['type'] == 'sell']

    # M95：次新股（K线不足 RSI14 的 15 根 / BOLL20 的 20 根）对应指标全为 NaN，
    #   _assemble_kline_rows 把 NaN 转成 None 存入 kline 行 —— 而 dict.get(k, 默认) 只在
    #   **键缺失**时生效，键存在但值是 None 时照样返回 None ⇒ `None > 70` 抛 TypeError，
    #   整个 /api/stock/kline（全量带指标）500（实测 601091 沈鼓集团 13 根 → 500）。
    #   此处把两个比较改成显式 None 判定（指标未成形 → 归「正常 / 中轨」，与无数值同口径）。
    _rsi_v = latest.get('rsi')
    _cl_v = latest.get('close')
    _bbu_v = latest.get('bb_upper')
    _bbl_v = latest.get('bb_lower')
    # M98：`current_rsi` 等原写作 `latest.get('rsi', 0)` —— 与 M95 同源的陷阱：
    #   `dict.get(k, 默认)` 只在**键缺失**时生效，而 kline 行的指标键**存在、值为 None**
    #   （_assemble_kline_rows 把 NaN 转 None；次新股整段指标全为 None）⇒ 实际返回
    #   None 而非 0。此处去掉**误导性的 `, 0`**：`latest` 恒为末根行，恒落在含指标区间
    #   （`i >= _full_start`）内 ⇒ 指标键恒存在，故 `.get('rsi')` 与 `.get('rsi', 0)`
    #   在「键存在」时**逐字节等价**，「键缺失」分支不可达 ⇒ 运行时零变化。
    #   语义裁决：指标未成形 ⇒ None（诚实「不可用」；**不冒充 0**——0 会被读成极端超卖，
    #   对照 M93/M97/M99「不冒充数值」原则）。消费方需自行判 None。
    summary = {
        'total_signals': len(signals),
        'buy_signals': len(buy_signals),
        'sell_signals': len(sell_signals),
        'current_price': latest.get('close', 0),
        'current_rsi': latest.get('rsi'),
        'current_macd': latest.get('macd'),
        'current_cci': latest.get('cci'),
        'current_wr14': latest.get('wr14'),
        'trend': '多头' if not np.isnan(ma5[-1]) and not np.isnan(ma20[-1]) and ma5[-1] > ma20[-1] else '空头' if not np.isnan(ma5[-1]) and not np.isnan(ma20[-1]) and ma5[-1] < ma20[-1] else '震荡',
        'position': '超买' if (_rsi_v is not None and _rsi_v > 70) else ('超卖' if (_rsi_v is not None and _rsi_v < 30) else '正常'),
        'boll_position': '上轨' if (_bbu_v is not None and _cl_v is not None and _cl_v > _bbu_v) else ('下轨' if (_bbl_v is not None and _cl_v is not None and _cl_v < _bbl_v) else '中轨'),
    }
    return kline_for_strategy, signals, summary


bp = Blueprint('stock_kline', __name__)


@bp.before_request
def _validate_kline_code():
    """DM-126：与 stock_data 蓝图对齐——code 格式统一校验（原仅 stock_data 覆盖，
    /api/stock/kline 绕过，脏代码直接进缓存路径与数据源 URL，DM-101"路由层统一校验"未闭环）"""
    from ..core.code_utils import _valid_code
    code = request.args.get('code', '')
    if code and not _valid_code(code):
        log.warning(f"  ✗ [参数错误] 非法股票代码格式: {str(code)[:50]}")
        return jsonify({'error': '无效的股票代码格式（应为 6 位数字）'}), 400


@bp.route('/api/stock/kline')
def api_stock_kline():
    """获取K线数据+技术指标（ktype: day/week/month）

    limit=N：只返回末尾 N 根 K 线（指标仍基于全量计算，保证指标值准确）。
    盘中实时增量刷新用（拿末根带指标字段），避免传输/解析全量 1 万条。
    indicators=0（M9）：轻量模式——只返回 OHLCV（time/open/high/low/close/volume/is_realtime），
    跳过 talib 全量指标计算 + 信号检测 + 逐根 40 字段组装；仍合并当日实时 bar。
    供只需近期 K 线的看板（如自选详情面板）使用，实测 3.96MB→33KB、warm 2.6s→0.07s。
    默认（未传）→ 全量带指标，行为不变。
    """
    code = request.args.get('code', '')
    ktype = request.args.get('ktype', 'day')
    if ktype not in ('day', 'week', 'month'):
        ktype = 'day'
    strategies_param = request.args.get('strategies', '')
    enabled_strategies = [s for s in strategies_param.split(',') if s] if strategies_param else None
    limit_param = request.args.get('limit', '')
    # 2026-10-09 修复（边界巡检发现 · 两处 500）：
    # 原写法 `int(limit_param) if limit_param.isdigit() and int(limit_param) > 0 else 0`
    # 有两类输入会穿透 .isdigit() 但让 int() 抛异常（此处不在 try 块内 → 直接 500）：
    #   ① 超长数字串 '9'*5000：int() 抛 "Exceeds the limit (4300 digits)"（Py3.11+ 整数转换上限）
    #   ② Unicode 上标数字 '²'：.isdigit() 返回 True，但 int('²') 抛 ValueError
    # 实测均返回 500「服务器内部错误」。
    # 修法：长度上限 7 位 + try 兜底。不限制 ASCII——Unicode 数字（全角'５'）int() 能正常转换，
    # 中文输入法下是合理输入，应当支持（'²' 这类会被 try 拦下）。
    tail_n = 0
    _lp = limit_param.strip()
    if _lp.isdigit() and len(_lp) <= 7:
        try:
            _v = int(_lp)
            tail_n = _v if _v > 0 else 0
        except ValueError:
            tail_n = 0
    # 2026-10-09（端到端一致性测试发现）：signals 独立裁剪条数参数。
    # 原先 signals 固定返回末尾 100 条，调用方（MCP）想少拿几条只能在**自己那层**再裁一次，
    # 于是出现两个语义相反的标记：后端 `signals_truncated:false`（79<100 未触发）
    # 与 MCP `_signals_truncated:"共79条仅返回末尾5条"`（按 limit=5 裁了）。
    # AI/前端读到会困惑。根治办法：让后端自己按参数裁，MCP 层不再二次裁剪。
    _sig_limit = 100
    _slp = (request.args.get('signals_limit') or '').strip()
    if _slp.isdigit() and len(_slp) <= 7:
        try:
            _v = int(_slp)
            if _v > 0:
                _sig_limit = _v
        except ValueError:
            pass
    log.info(f"▶ [API] /api/stock/kline code={code} ktype={ktype} strategies={enabled_strategies or '全部'} limit={tail_n or '全量'} signals_limit={_sig_limit}")
    
    if not code:
        log.warning(f"  ✗ [参数错误] 缺少股票代码参数")
        return jsonify({'error': '缺少股票代码'}), 400
    
    try:
        # 并行获取历史数据和实时行情
        log.info(f"{LOG_SEP}")
        log.info(f"  ┌─ [步骤1] 并行获取历史数据 + 实时行情")
        t0 = time.time()

        future_hist = _executor.submit(get_history_kline, code, ktype=ktype)
        future_rt = _executor.submit(get_realtime_data, code)

        try:
            # 历史 K线拉全量（腾讯分页）在慢网络可能 15-30s，放宽到 50s（正常 1-3s）
            df = future_hist.result(timeout=50)
        except Exception as e:
            log.error(f"获取历史数据超时: {e}")
            return jsonify({'error': '获取数据超时，请重试'}), 504
        elapsed_get_data = (time.time() - t0) * 1000

        # ── 先取实时行情：新上市判定需要它（有实时价但无历史K线 = 新上市，非源故障） ──
        try:
            rt_data = future_rt.result(timeout=30)
        except Exception as e:
            log.error(f"获取实时行情超时: {e}")
            rt_data = None  # 降级：不合并实时，继续拼装

        if df.empty:
            # 新上市：历史K线为空但有实时价（历史数据源尚无该代码的日K记录）。
            # 原实现无条件返回「获取数据失败」，把「新上市暂无历史K线」冒充成「数据源故障」。
            if rt_data and rt_data.get('price', 0) > 0:
                log.warning(f"  │   ⚠ [新上市] 有实时价但无历史K线（{rt_data.get('name','')} 价={rt_data.get('price')}）")
                log.warning(f"  └─ 总耗时: {elapsed_get_data:.0f}ms")
                log.warning(f"{LOG_SEP}")
                return jsonify({'error': '新上市，暂无历史K线', 'kline': [], 'signals': [],
                                'indicators': {}, 'is_new_listing': True,
                                'name': rt_data.get('name', '')})
            log.warning(f"  │   ✗ [失败] K线数据为空")
            log.warning(f"  └─ 总耗时: {elapsed_get_data:.0f}ms")
            log.warning(f"{LOG_SEP}")
            return jsonify({'error': '获取数据失败', 'kline': [], 'signals': [], 'indicators': {}})
        
        log.info(f"  │   ✓ [成功] 获取到 {len(df)} 条K线数据")
        log.info(f"  └─ 耗时: {elapsed_get_data:.0f}ms")

        stock_name = rt_data.get('name', '') if rt_data else ''
        is_realtime = False
        # 三阶段：盘前(pre)/盘中(intraday)/盘后(post)/休市(weekend,holiday)
        _phase = market_phase()
        # K线末根日期（数据源当前提供到哪天）
        _last_date = str(df['date'].iloc[-1])[:10] if not df.empty and 'date' in df.columns else ''
        _data_time = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        if _phase['phase'] == 'intraday' and rt_data and rt_data.get('price', 0) > 0:
            # 盘中：实时价格合并进当日K线（历史数据源无当日行则追加实时行）
            df = merge_realtime_to_history(df, rt_data)
            is_realtime = True
            log.info(f"  ├─ [盘中] 已合并实时数据，当前价格: {rt_data.get('price')}")
        elif _phase['phase'] == 'post' and rt_data and rt_data.get('price', 0) > 0:
            # 盘后：数据源当日完整日线已出 → 保持完整日数据；当日未出 → 实时收盘快照兜底
            if _last_date != _phase['today']:
                df = merge_realtime_to_history(df, rt_data)
                is_realtime = True
                log.info(f"  ├─ [盘后] 当日完整日线未出，用收盘快照兜底（末根={_last_date}）")
                # ── DM-043：bs 缓存已弃用，盘后兜底由「实时快照合并」负责，不再后台补拉 ──
                pass
            else:
                log.info(f"  ├─ [盘后] 数据源已含当日完整日线（末根={_last_date}）")
        else:
            log.info(f"  ├─ [{_phase['label']}] 不合并实时（末根={_last_date}）")

        # DM-090：_last_date 必须在合并实时之后重算！原逻辑在合并前取末根（盘中显示昨日 08-21），
        # 合并实时后 df 已追加今日行（08-24），但 data_date 仍报旧值 → 前端误显"今日未出（回退盘中）"
        try:
            if not df.empty and 'date' in df.columns:
                _last_date = str(df['date'].iloc[-1])[:10]
        except Exception:
            pass
        log.debug(f"  ├─ [合并后] 末根日期更新为 {_last_date}")
        
        # 阶段2: 计算技术指标（高并发防抖：30s 内同股票同周期复用指标+信号结果）
        # 防御：线上源偶发空/缺列 df（DM-043 移除 bs 兜底后冷启动首次易触发），避免 df['date'] KeyError 500
        if df.empty or 'date' not in df.columns:
            log.warning(f"  │   ✗ [失败] K线数据为空或缺 date 列（{len(df)} 行）")
            return jsonify({'error': '获取数据失败', 'kline': [], 'signals': [], 'indicators': {}})

        # ── M9 轻量模式（indicators=0）：只要 OHLCV、不要技术指标/信号 ──
        # 场景：自选详情看板 / 任何只需"近期 K 线"的消费者——原实现无差别跑 talib 全量指标
        #   + detect_signals_by_strategies（6018 根≈1.7s warm CPU）+ 逐根组装 40+ 字段（1.6MB）。
        #   本分支复用上面的「历史 + 实时合并」（当日实时 bar 不丢），只吐前 7 个基础字段，
        #   跳过指标/信号/缓存写。默认（未传 indicators）→ 走原全量路径，零回归。
        if (request.args.get('indicators', '1') == '0'):
            _rtf = df['is_realtime'].tolist() if 'is_realtime' in df.columns else [False] * len(df)
            _o = df['open'].values; _h = df['high'].values
            _l = df['low'].values; _c = df['close'].values; _v = df['volume'].values
            _dts = [str(d)[:10] for d in df['date'].values]
            _r2 = lambda a, i: round(float(a[i]), 2)
            _light_rows = [
                {
                    'time': _dts[i], 'open': _r2(_o, i), 'high': _r2(_h, i),
                    'low': _r2(_l, i), 'close': _r2(_c, i), 'volume': _r2(_v, i),
                    'is_realtime': True if _rtf[i] is True else False,
                }
                for i in range(len(df))
            ]
            if tail_n:
                _light_rows = _light_rows[-tail_n:]
            log.info(f"  └─ [轻量模式] indicators=0 → 返回 {len(_light_rows)} 根 OHLCV（跳过指标/信号）")
            return jsonify({
                'kline': _light_rows, 'signals': [], 'signals_total': 0,
                'signals_truncated': False, 'signals_note': '', 'summary': {},
                'name': stock_name, 'is_realtime': is_realtime,
                'trading_hours': _phase['phase'] == 'intraday', 'ktype': ktype,
                'data_time': _data_time, 'data_date': _last_date,
                'phase': _phase['phase'], 'phase_label': _phase['label'],
                'trading_day': _phase['trading_day'], 'today': _phase['today'],
                'light': True,
            })

        # DM-106 修复：缓存 key 必须含 enabled_strategies——原 key 只含 code/ktype/日期，
        # 首个带 strategies 过滤的请求把"过滤后的 signals"写入缓存 body，30s TTL 内其他
        # 策略过滤的请求命中缓存会拿到错误信号集。并入策略串后各过滤互不污染。
        _ind_key = f"{code}_{ktype}_{str(df['date'].iloc[-1])[:10]}_{','.join(sorted(enabled_strategies)) if enabled_strategies else 'all'}_{tail_n or 'full'}"  # DM-118：并入 tail_n——原 key 漏 limit，tail_n>50 的增量请求会命中全量缓存返回错误条数（前端现只传 10000/5 未触发，属接口契约隐患）
        _inc_refresh = bool(tail_n) and tail_n <= 50   # 盘中增量刷新(limit≤50)；页面全量(limit=10000)非增量
        # M113：指标+信号核心（纯函数 `_compute_ind_sig`）走「进程级 single-flight + SWR」——
        #   原 DM-076 防击穿（_ind_sig_building）+ 30s TTL 收敛到公共 `SWRCache`：
        #   TTL 内直返 / TTL<age<MAX 返旧值 + 后台重建 / 冷则单飞；失败不缓存。
        #   小 limit（增量刷新 tail_n≤50）要求最新指标 → 跳过缓存走全量重算（行为不变）。
        if _inc_refresh:
            kline_for_strategy, signals, summary = _compute_ind_sig(df, tail_n, enabled_strategies)
        else:
            _core, _ind_err = _ind_sig_store.get_or_build(
                _ind_key, lambda: _compute_ind_sig(df, tail_n, enabled_strategies))
            if _ind_err is not None:
                raise _ind_err
            kline_for_strategy, signals, summary = _core
        kline = kline_for_strategy
        latest = kline[-1] if kline else {}
        buy_signals = [s for s in signals if s['type'] == 'buy']
        sell_signals = [s for s in signals if s['type'] == 'sell']

        total_elapsed = (time.time() - t0) * 1000
        log.info(f"{LOG_SEP}")
        log.info(f"✓ [完成] K线数据+技术指标获取成功")
        log.info(f"  ├─ 股票代码: {code}")
        log.info(f"  ├─ 股票名称: {stock_name}")
        log.info(f"  ├─ K线数据: {len(kline)} 条")
        log.info(f"  ├─ 技术指标: MA/MACD/RSI/KDJ/BOLL等 40+ 个字段")
        log.info(f"  ├─ 交易信号: {len(signals)} 个 (买入{len(buy_signals)}/卖出{len(sell_signals)})")
        log.info(f"  ├─ 当前价格: {latest.get('close', 0)}")
        log.info(f"  ├─ 当前趋势: {summary['trend']}")
        log.info(f"  ├─ 市场位置: {summary['position']}")
        log.info(f"  └─ 总耗时: {total_elapsed:.0f}ms")
        log.info(f"{LOG_SEP}")

        # 按策略过滤后再取最后100条
        if enabled_strategies:
            signals = [s for s in signals if s.get('strategy') in enabled_strategies]

        # 2026-10-09（待办 T-8）：原 `signals[-100:]` 静默截断——summary.total_signals
        # 报 323 但数组只给 100 条，前端图上标记缺失且用户不知情（实测 600519 差 223 条）。
        # 补两个显式字段，让前端/调用方能区分「就这么多」和「被截断了」。
        _sig_total = len(signals)
        _sig_shown = signals[-_sig_limit:]

        _payload = {
            # T662：limit 语义与 docstring 对齐 —— 任意 tail_n 都只返回末尾 N 根。
            # 原实现 `kline if not _inc_refresh else kline[-tail_n:]`，而 _inc_refresh 只在
            # tail_n ≤ 50（盘中增量刷新）时为真 ⇒ **limit=100/1000 等同被忽略**（实测
            # limit=100 与 limit=10000 都返回 5893 根 / 3.64MB），MCP `stock_kline` 默认取 30 根
            # 也要传全量再在客户端裁。指标与信号仍基于全量 df 计算，这里只裁响应数组。
            'kline': (kline[-tail_n:] if (tail_n and len(kline) > tail_n) else kline),
            'signals': _sig_shown,
            'signals_total': _sig_total,
            'signals_truncated': _sig_total > len(_sig_shown),
            'signals_note': (f'共 {_sig_total} 个信号，仅返回最近 {len(_sig_shown)} 个'
                             if _sig_total > len(_sig_shown) else ''),
            'summary': summary,
            'name': stock_name,
            'is_realtime': is_realtime,
            'trading_hours': _phase['phase'] == 'intraday',
            'ktype': ktype,
            # 问题5/6：数据生成时间 + 交易日/阶段标注（前端据此显示"数据时间"与"今日"判断）
            'data_time': _data_time,
            'data_date': _last_date,
            'phase': _phase['phase'],
            'phase_label': _phase['label'],
            'trading_day': _phase['trading_day'],
            'today': _phase['today'],
        }
        # M113：原「路由内手写 body 预序列化/gzip 缓存」随 `_ind_sig_cache` 手写层一并移除 ——
        # 指标+信号核心改由 `_ind_sig_store`（SWRCache）缓存；响应体压缩仍由全局
        # backend/app.py `after_request`（>1KB JSON 自动 gzip）负责，故无需路由内手工压缩。
        return jsonify(_payload)

    except ImportError:
        # M113：talib 缺失时降级为原始 OHLCV（原语义由内层 `except ImportError` 承载；
        # 指标计算抽出为 `_compute_ind_sig` 后，其 ImportError 冒泡到此处）。
        log.warning(f"  │   ✗ [失败] talib未安装, 返回原始K线数据")
        try:
            kline = []
            for _, row in df.iterrows():
                kline.append({
                    'time': str(row.get('date', '')),
                    'open': float(row.get('open', 0)),
                    'high': float(row.get('high', 0)),
                    'low': float(row.get('low', 0)),
                    'close': float(row.get('close', 0)),
                    'volume': float(row.get('volume', 0)),
                })
            return jsonify({'kline': kline, 'signals': [], 'summary': {}})
        except Exception:
            return jsonify({'error': '获取数据失败', 'kline': [], 'signals': [], 'indicators': {}})

    except Exception as e:
        log.error(f"  ✗ [异常] {e}")
        traceback.print_exc()
        return jsonify({'error': str(e)}), 500
