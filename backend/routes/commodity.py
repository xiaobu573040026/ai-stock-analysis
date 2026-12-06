# -*- coding: utf-8 -*-
"""大宗商品（外盘期货）路由 —— 复用股票 K 线的指标/信号计算链路。

端点：
  GET /api/commodity/list                       全部品种快照（列表页）
  GET /api/commodity/realtime?codes=hf_GC,...   指定品种实时
  GET /api/commodity/detail?code=hf_GC          品种元信息 + 快照
  GET /api/commodity/kline?code=hf_GC&ktype=day|week|month&limit=N
  GET /api/commodity/intraday?code=hf_GC        当日分时

复用点（不重造）：
  · 指标/信号：`stock_kline._compute_ind_sig`（同一套 MA/MACD/KDJ/BOLL/DMI/SAR/OBV… + 策略信号）
  · 前端 K 线页：`market=commodity` 时改打本模块接口，图表/指标开关/缠论全部沿用
"""
import logging
import threading
import time

import pandas as pd
from flask import Blueprint, jsonify, request

from ..services import commodity_service as cs

log = logging.getLogger('stock-app')
bp = Blueprint('commodity', __name__)

# 指标/信号结果缓存（T704）：key=(code, ktype, tail_n, 末根日期) → (ts, kline, signals, summary)
# 60s 内且末根日期未变即命中；实时价不缓存（在数组层并入），所以不影响末根跳动。
_ind_cache = {}
_IND_TTL = 60.0
# 单飞锁池（T705）：同一 key 的并发请求只让一个线程算指标，其余等它算完直接命中缓存。
#   实测未加锁时 20 并发 p50 = 26s（20 个线程同时跑 1s 的 talib 计算 + GIL 争抢）。
_ind_locks = {}
_ind_locks_guard = threading.Lock()


def _ind_lock(key):
    with _ind_locks_guard:
        lk = _ind_locks.get(key)
        if lk is None:
            lk = threading.Lock()
            _ind_locks[key] = lk
        return lk


def _clean(raw, max_len=32):
    if raw is None:
        return ''
    return str(raw).strip()[:max_len]


def _to_df(rows):
    """[[dict]] → DataFrame（date 为 datetime，供指标函数使用）。"""
    if not rows:
        return None
    df = pd.DataFrame(rows)
    for col in ('open', 'high', 'low', 'close', 'volume'):
        df[col] = pd.to_numeric(df[col], errors='coerce').fillna(0.0)
    df['date'] = pd.to_datetime(df['date'], errors='coerce')
    df = df.dropna(subset=['date']).sort_values('date').reset_index(drop=True)
    return df if len(df) else None


def _agg(df, ktype):
    """日线 → 周线 / 月线（open=first, high=max, low=min, close=last, volume=sum）。"""
    if ktype == 'day' or df is None or df.empty:
        return df
    work = df.copy()
    if ktype == 'week':
        iso = work['date'].dt.isocalendar()
        work['_k'] = iso['year'].astype(str) + '-' + iso['week'].astype(str).str.zfill(2)
    elif ktype == 'month':
        work['_k'] = work['date'].dt.strftime('%Y-%m')
    else:
        return df
    out = []
    for key, g in work.groupby('_k', sort=True):
        last = g.iloc[-1]
        out.append({
            'date': last['date'],
            'open': float(g.iloc[0]['open']),
            'high': float(g['high'].max()),
            'low': float(g['low'].min()),
            'close': float(last['close']),
            'volume': float(g['volume'].sum()),
        })
    res = pd.DataFrame(out)
    return res.reset_index(drop=True) if len(res) else df


@bp.route('/api/commodity/list')
def api_commodity_list():
    """列表页：全部品种 + 现价 + 涨跌幅（口径：国内较昨结算 / 外盘较日K前收）。

    ?lite=1 → 不返回 spark（也不拉国内品种的日K），首屏更快；前端随后再请求完整版补 spark。
    """
    try:
        lite = str(request.args.get('lite') or '') in ('1', 'true', 'yes')
        snap = cs.list_snapshot(request.args.get('market') or None, lite=lite)
        return jsonify(snap)
    except Exception as e:
        log.error(f"[Commodity] 列表失败: {type(e).__name__}: {e}")
        return jsonify({'items': [], 'groups': [], 'total': 0, 'error': '行情获取失败'}), 502


@bp.route('/api/commodity/realtime')
def api_commodity_realtime():
    raw = _clean(request.args.get('codes'), 400)
    # DM-837：缺省 codes 时 codes 原为 None，下面 `[c for c in codes ...]` 会迭代 None
    # 直接 TypeError→500（实测 GET /api/commodity/realtime 无参 = 500）。改为先判空再过滤。
    codes = [cs.resolve_code(c) for c in raw.split(',') if c.strip()] if raw else []
    codes = [c for c in codes if c] or None
    data = cs.get_realtime(codes)
    return jsonify({'quotes': data, 'updated': time.strftime('%Y-%m-%d %H:%M:%S')})


@bp.route('/api/commodity/detail')
def api_commodity_detail():
    code = cs.resolve_code(_clean(request.args.get('code')))
    if not code:
        return jsonify({'error': '未知品种代码'}), 400
    meta = cs.meta_of(code)
    s = cs.scale_of(meta)

    def _s(v):
        return round(v * s, 6) if isinstance(v, (int, float)) else v

    rt = cs.get_realtime([code]).get(code) or {}
    rows = cs.fetch_daily(meta)
    prev = cs.get_prev_close(meta)
    price = rt.get('price')
    chg = pct = None
    settle = rt.get('prev_settle')
    base = settle if (meta.get('market') == 'cn' and settle) else prev
    if price is not None and base:
        chg = round(price - base, 4)
        pct = round(chg / base * 100, 2)
    today = time.strftime('%Y-%m-%d')
    open_px = None
    if rows:
        last = rows[-1]
        open_px = last['open'] if str(last['date'])[:10] == today else None
    return jsonify({
        **meta,
        'unit_raw': meta.get('unit_raw'),
        'price': _s(price), 'prev_close': _s(prev), 'prev_settle': _s(settle),
        'change': _s(chg), 'pct': pct, 'pct_base': 'settle' if base is settle else 'prev_close',
        'open': _s(open_px if open_px is not None else rt.get('open')),
        'high': _s(rt.get('high')), 'low': _s(rt.get('low')),
        'volume': rt.get('volume'), 'oi': rt.get('oi'),
        'time': rt.get('time'), 'date': rt.get('date'),
        'market': meta.get('market', 'intl'), 'anchor_code': meta.get('anchor'),
        'anchor_name': (cs.meta_of(meta['anchor']) or {}).get('name') if meta.get('anchor') else None,
        'bars': len(rows),
        'first_date': rows[0]['date'] if rows else None,
        'last_date': rows[-1]['date'] if rows else None,
    })


@bp.route('/api/commodity/kline')
def api_commodity_kline():
    """K 线 + 技术指标 + 策略信号（与 /api/stock/kline 同构，前端可直接复用）。"""
    code = cs.resolve_code(_clean(request.args.get('code')))
    if not code:
        return jsonify({'error': '未知品种代码'}), 400
    meta = cs.meta_of(code)
    ktype = _clean(request.args.get('ktype')) or 'day'
    if ktype not in ('day', 'week', 'month'):
        ktype = 'day'
    try:
        tail_n = max(0, int(request.args.get('limit') or 0))
    except (TypeError, ValueError):
        tail_n = 0
    tail_n = min(tail_n, 20000)

    rows = cs.fetch_daily(meta)
    df = _to_df(rows)
    if df is None:
        return jsonify({'error': '该品种暂无历史数据', 'code': code}), 404
    df = _agg(df, ktype)
    # 单位换算：原始价 → 常规展示单位（如 元/千克 → 元/克、美分/磅 → 美元/吨）。
    # 等比缩放对 MA/BOLL（线性）与 RSI/KDJ/MACD（比率型）无影响，成交量不缩放。
    s = cs.scale_of(meta)
    if s != 1.0:
        for _c in ('open', 'high', 'low', 'close'):
            df[_c] = df[_c] * s

    # ── 指标 + 信号：结果缓存 60s（T704）──
    # 实测 `_compute_ind_sig` 对 4595 根要 1048ms；而用户的实际操作是「同一品种反复看/切指标/缩放」，
    # 每次重算纯属浪费。缓存 key 含「末根日期」⇒ 新交易日自动失效，不会用旧指标。
    # 实时价**不进缓存**：并入动作移到下面的 kline 数组上做（见「实时价并入末根」）。
    last_date = str(df.iloc[-1]['date'])[:10]
    ckey = (code, ktype, tail_n, last_date)
    now_ts = time.time()
    signals, summary, kline = [], {}, []
    hit = _ind_cache.get(ckey)
    if hit and now_ts - hit[0] < _IND_TTL:
        kline, signals, summary = hit[1], hit[2], hit[3]
    else:
        # single-flight：同 key 只算一次（T705）
        with _ind_lock(ckey):
            hit = _ind_cache.get(ckey)
            now_ts = time.time()
            if hit and now_ts - hit[0] < _IND_TTL:
                kline, signals, summary = hit[1], hit[2], hit[3]
            else:
                try:
                    from .stock_kline import _compute_ind_sig
                    kline, signals, summary = _compute_ind_sig(df, tail_n, None)
                    if kline:
                        if len(_ind_cache) > 60:      # 简单上限，防内存堆积
                            _ind_cache.clear()
                        _ind_cache[ckey] = (now_ts, kline, signals, summary)
                except ImportError as e:
                    log.warning(f"[Commodity] talib 不可用，降级为纯 OHLCV: {e}")
                except Exception as e:
                    log.error(f"[Commodity] 指标计算失败 {code}: {type(e).__name__}: {e}")

    if not kline:
        sub = df.tail(tail_n) if tail_n else df
        kline = [{
            'time': str(r['date'])[:10],
            'open': float(r['open']), 'high': float(r['high']),
            'low': float(r['low']), 'close': float(r['close']),
            'volume': float(r['volume']),
        } for _, r in sub.iterrows()]

    # tail_n 裁尾：_compute_ind_sig 返回全量（指标仍基于全序列计算），与股票接口同口径
    if tail_n and len(kline) > tail_n:
        kline = kline[-tail_n:]

    # ── 实时价并入末根（T704 改进：24h 交易品种补「当日临时 bar」）──
    # 注意：这里**拷贝最后一根再改**，绝不能原地改 —— kline 可能是缓存对象，原地改会把实时价写进缓存。
    # 场景差异（实测）：商品日K的最后一根常是「上一交易日」（11-21 06:5x 时末根是 11-20），
    #   而外盘 24h 仍在交易 ⇒ 原逻辑「末根日期==今天才并入」永远不成立，K线末根完全静止。
    #   现在：末根是今天 → 替换；末根早于今天（且是日线）→ **追加一根当日 partial bar**（只影响展示层，不进指标缓存）。
    rt = cs.get_realtime([code]).get(code) or {}
    price = rt.get('price')
    # ★ 关键：kline 数组里的其它 bar 已经乘过 scale（df 层换算），临时/替换 bar 也必须换算，
    #   否则图上门最后一根会跳到原始量级（实测沪银 10.038 → 9687，视觉上是灾难）。
    #   这个漏是 `probe_scale_exits.py` 抓出来的（第 1 轮加当日临时 bar 时引入）。
    price_s = round(float(price) * s, 6) if isinstance(price, (int, float)) else None
    updated = time.strftime('%Y-%m-%d %H:%M:%S')
    if price_s is not None and kline:
        today = time.strftime('%Y-%m-%d')
        lt = str(kline[-1].get('time') or '')[:10]
        if lt == today:
            last = dict(kline[-1])
            last['close'] = price_s
            hi, lo = rt.get('high'), rt.get('low')
            hi_s = round(float(hi) * s, 6) if isinstance(hi, (int, float)) else None
            lo_s = round(float(lo) * s, 6) if isinstance(lo, (int, float)) else None
            if hi_s and hi_s > float(last.get('high') or 0):
                last['high'] = hi_s
            if lo_s and (not last.get('low') or lo_s < float(last['low'])):
                last['low'] = lo_s
            kline = kline[:-1] + [last]
        elif lt and lt < today and ktype == 'day':
            prev_close = float(kline[-1].get('close') or price_s)
            _o = rt.get('open')
            kline = kline + [{
                'time': today,
                'open': round(float(_o) * s, 6) if isinstance(_o, (int, float)) else prev_close,
                'high': round(float(rt['high']) * s, 6) if isinstance(rt.get('high'), (int, float)) else price_s,
                'low': round(float(rt['low']) * s, 6) if isinstance(rt.get('low'), (int, float)) else price_s,
                'close': price_s,
                'volume': float(rt.get('volume') or 0),
                'is_partial': True,          # 标记：当日未收（前端可据此画成半透明/虚框）
                'is_realtime': True,
            }]

    prev = cs.get_prev_close(meta)
    settle = rt.get('prev_settle')
    base = settle if (meta.get('market') == 'cn' and settle) else prev
    _s = (lambda v: round(v * s, 6) if isinstance(v, (int, float)) else v)
    return jsonify({
        'code': code, 'name': meta['name'], 'unit': meta.get('unit', ''),
        'unit_raw': meta.get('unit_raw'),
        'group': meta.get('group', ''), 'ktype': ktype,
        'kline': kline, 'signals': signals[-100:], 'signals_total': len(signals),
        'summary': summary,
        'price': _s(price), 'prev_close': _s(prev), 'prev_settle': _s(settle),
        'pct': round((price - base) / base * 100, 2) if (price and base) else None,
        'change': round((_s(price) - _s(base)), 6) if (price and base) else None,
        'pct_base': 'settle' if base is settle else 'prev_close',
        'volume': rt.get('volume'), 'oi': rt.get('oi'),
        'exchange': meta.get('exchange', ''),
        'data_date': str(df.iloc[-1]['date'])[:10],
        'updated': updated,
        'bars': len(kline),
    })


@bp.route('/api/commodity/intraday')
def api_commodity_intraday():
    code = cs.resolve_code(_clean(request.args.get('code')))
    if not code:
        return jsonify({'error': '未知品种代码'}), 400
    meta = cs.meta_of(code)
    s = cs.scale_of(meta)
    pts = cs.fetch_minline(meta)
    if s != 1.0 and pts:
        pts = [{'time': p.get('time'), 'price': round(float(p['price']) * s, 6)} for p in pts if p.get('price') is not None]
    prev = cs.get_prev_close(meta)
    settle = None
    rt = cs.get_realtime([code]).get(code) or {}
    settle = rt.get('prev_settle')
    base = settle if (meta.get('market') == 'cn' and settle) else prev
    _s = (lambda v: round(v * s, 6) if isinstance(v, (int, float)) else v)
    return jsonify({
        'code': code, 'name': meta['name'], 'unit': meta.get('unit', ''),
        'points': pts, 'prev_close': _s(base),
        'price': _s(rt.get('price')), 'date': rt.get('date'),
        'updated': time.strftime('%Y-%m-%d %H:%M:%S'),
    })
