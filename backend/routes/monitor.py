# -*- coding: utf-8 -*-
# 缠论信号监测接口（CHAN_MONITOR_RD）
import os
import json
import time
import logging
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from flask import Blueprint, jsonify, request
import pandas as pd

from ..cache import CountedDict  # M48：裸 dict 缓存补命中/未命中计数（零侵入）
from ..services.stock_service import data_trading_date as _data_trading_date  # M58：数据所属交易日兜底

bp = Blueprint('monitor', __name__)
log = logging.getLogger(__name__)

# ── M58：响应级「数据日」────────────────────────────────────────────────────────
# 病灶（M55 发现④ / M6 同族）：`/api/monitor/chan_signals` 只下发 `updated`（服务端刷新时刻，M48
#   起另含 `stale`），**无 `data_date`**——缠论信号基于日 K（停牌/盘前/隔日时信号对应的 bar 日
#   可能 ≠ 刷新日），`MonitorView` 只能渲「更新于 X」，用户无法判断"这条信号是不是隔日的"。
# 口径（**M6 先例**：`data_date` = 数据/指标所依据的 bar 日，而非恒定 `data_trading_date()`）：
#   本接口的信号来自各股 K 线，故 `data_date` = **本轮分析所依据 K 线末根 bar 日**（各股取最大，
#   即"数据新鲜到哪一天"）；无任何可用 bar 日（全失败/仅缓存）时回落到 `data_trading_date()`。
#   单条信号各自的 bar 日另由响应项 `time` 字段承载（前端已显示）。
_BAR_DATE = {}   # code -> 'YYYY-MM-DD'：最近一次成功分析所依据的 K 线末根 bar 日

# 30s 内存缓存：{code: {ts, last_signal_key}}——同股票 30s 内不重复计算
_CACHE = CountedDict()   # M48：带 hit/miss 计数（命中的是条目对象，与"有无信号"无关）
_CACHE_LOCK = threading.Lock()
_CACHE_TTL = 30

# ── M48：慢接口抗退化（chan_signals 冷启动 15s + 半数自选被丢）────────────────
# 实测（tools/research/m48_slow_endpoint_profile.py，31 只自选）：
#   · 冷路径 kline 拉取合计 58.8s（中位 1.74s/只）+ 缠论 CPU 合计 35.4s（中位 0.77s/只）；
#     8 并发下 wall 12~15s → 触发 as_completed(timeout=15) → 日志「N 只未完成已跳过」。
#   · 后果：**每次冷启动/空闲 >5min 后的首轮轮询，15s 卡顿 + 约半数自选信号凭空消失**
#     （信号列表按完成顺序返回，被丢的票这一轮无任何信号，下一轮又可能出现在别的票上）。
# 两道措施：
#   ① `_LAST_GOOD`（30min）——「上次成功结果」超时兜底（stale-while-revalidate）：
#      本轮未完成的 code 用上一轮结果兜底返回，信号不再在轮询之间"闪没"；
#   ② 后台预热线程——启动即把自选全部算一遍并周期（240s < kline 300s TTL）重建，
#      用户首轮即命中、不再吃 15s（对标 market.py 的 mall/top_movers 预热，DM-115）。
_LAST_GOOD = CountedDict()         # code -> {ts, sig(list)}；M48 带 hit/miss 计数
_LAST_GOOD_TTL = 1800              # 30min：日线缠论信号当日有效，远长于 30s 快缓存

# ── T659：跨重启 SWR（持久化「上次成功结果」）──────────────────────────────
# 病灶（实测 DM-658）：`_LAST_GOOD` 只在内存，后端一重启就空 ⇒ 监控页首个请求必须现扫，
#   实测冷启动 15153ms（热态 122ms）。预热线程虽在补，但 31 只串行需 ~60s，这段时间用户干等。
# 修法：① `_remember()` 去抖落盘（`data/monitor_last_good.json`，原子替换）；
#       ② 启动时加载 TTL 内的条目；
#       ③ 进程启动后 `_COLD_SWR_WINDOW` 秒内，若请求的 code 全都有新鲜持久化结果 →
#          **直接返回上次结果并标 stale/swr**，跳过冷扫（预热随后把 ts 刷新为最新）。
_DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), 'data')
_LAST_GOOD_FILE = os.path.join(_DATA_DIR, 'monitor_last_good.json')
_PROCESS_START = time.time()
# T674：90 → 180s。实测 1 并发预热需 97~114s，原 90s 窗口会在预热完成前失效，
#   那 20 秒里首个请求要走 13.6s 冷扫（实测）。窗口覆盖到预热结束即无此空窗。
_COLD_SWR_WINDOW = float(os.environ.get('MONITOR_COLD_SWR_WINDOW', '180'))
# 覆盖率达到该比例即可用 SWR 早退。为什么不是「全覆盖」：
#   `_remember()` 只在"有确定结论"时写，长期无 K 线的票（实测 sz002739）永远没有条目，
#   严格全覆盖会让早退永不触发（等于没做）。
_COLD_SWR_MIN_COVER = float(os.environ.get('MONITOR_COLD_SWR_COVER', '0.8'))
_SAVE_DEBOUNCE = 2.0
_save_lock = threading.Lock()
_last_save_ts = 0.0


def _last_good_load():
    """启动时加载上次成功结果（只收 TTL 内的条目，过期不伪造）。"""
    try:
        with open(_LAST_GOOD_FILE, encoding='utf-8') as f:
            raw = json.load(f)
    except FileNotFoundError:
        return
    except Exception as e:
        log.warning(f"[Monitor] 加载持久化信号失败: {type(e).__name__}: {e}")
        return
    items = raw.get('items') if isinstance(raw, dict) else None
    if not isinstance(items, dict):
        return
    now = time.time()
    n = 0
    for code, item in items.items():
        try:
            ts = float(item.get('ts') or 0)
            sig = item.get('sig')
            if now - ts < _LAST_GOOD_TTL and isinstance(sig, list):
                _LAST_GOOD[code] = {'ts': ts, 'sig': sig}
                n += 1
        except Exception:
            continue
    if n:
        log.info(f"[Monitor] ✓ 已加载持久化信号 {n} 只（跨重启 SWR：冷启动首请求不再现扫）")


def _last_good_save():
    """原子写盘（tmp + os.replace），失败只记 debug 不抛。"""
    try:
        os.makedirs(_DATA_DIR, exist_ok=True)
        payload = {'saved_at': time.time(),
                   'items': {k: v for k, v in _LAST_GOOD.items()}}
        tmp = _LAST_GOOD_FILE + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(payload, f, ensure_ascii=False)
        os.replace(tmp, _LAST_GOOD_FILE)
    except Exception as e:
        log.debug(f"[Monitor] 持久化信号失败: {type(e).__name__}: {e}")


def _schedule_save():
    """去抖：2s 内最多落盘一次（31 只预热逐只调用，不能每次写盘）。"""
    global _last_save_ts
    with _save_lock:
        if time.time() - _last_save_ts < _SAVE_DEBOUNCE:
            return
        _last_save_ts = time.time()
    threading.Thread(target=_last_good_save, daemon=True, name='monitor-save').start()
_MONITOR_PREWARM_INTERVAL = int(os.environ.get('MONITOR_PREWARM_INTERVAL', '180'))
# T657：预热并发与让路策略（实测依据见 DM-658）
#   8 并发强制刷 31 只 K 线时，重启后 30s 内用户接口出现 12.2s / 16.3s 长尾（稳态 104ms）；
#   同环境禁用预热后同一组采样最大 322ms ⇒ 长尾由预热争抢造成。
_PREWARM_WORKERS = max(1, min(int(os.environ.get('MONITOR_PREWARM_WORKERS', '1')), 8))
_PREWARM_YIELD = os.environ.get('MONITOR_PREWARM_YIELD', '1') != '0'
_PREWARM_IDLE_WINDOW = 2.0     # 最近 2s 内有 API 请求 → 视为用户活跃
_PREWARM_MAX_WAIT = 8.0        # 单只最多让路 8s，避免用户持续点击时永不预热
_SCAN_TIMEOUT = float(os.environ.get('MONITOR_SCAN_TIMEOUT', '15'))  # M48：扫描墙钟上限（可调，便于测试）


def _wait_user_idle(max_wait=_PREWARM_MAX_WAIT, window=_PREWARM_IDLE_WINDOW):
    """T657：用户活跃时让路。判据复用 app.before_request 全站打点的 selection._LAST_API_TIME。

    必须**读模块属性**而不是 `from ... import _LAST_API_TIME`（后者是快照，永不更新）。
    """
    t0 = time.time()
    while time.time() - t0 < max_wait:
        try:
            from . import selection as _sel
            if (time.time() - _sel._LAST_API_TIME) >= window:
                return
        except Exception:
            return
        time.sleep(0.3)

def _load_favorites_codes():
    """读自选列表，返回 code 列表（可能带 sh/sz/bj 前缀，直接透传）。

    M4：**读取失败返回 `None`**（不再是 `[]`）——原实现把"数据库不可用"与"确实没有自选"
    统一成 `[]`，路由据此渲染成"暂无缠论信号"假空态（用户看不出是故障）。
    调用方必须区分：`None`=故障（应报错）/ `[]`=真的没有自选。
    """
    try:
        from ..database.connection import get_db
        with get_db() as db:
            rows = db.execute('SELECT symbol FROM favorites').fetchall()
            return [r['symbol'] for r in rows if r['symbol']]
    except Exception as e:
        log.warning(f"[Monitor] 自选读取失败: {e}")
        return None


def _signal_label(bsp_item):
    """bsp 项 → '1买'/'2卖' 等中文标签。chan_service._bsp_list 字段 {time, price, type, buy, label}。"""
    label = bsp_item.get('label')
    if label:
        return str(label)
    tp = str(bsp_item.get('type', '?'))
    buy = bsp_item.get('buy')
    if buy is not None:
        return f"{tp}{'买' if buy else '卖'}"
    return tp


def _remember(code, sig):
    """M48：一次写入「30s 快缓存」+「30min 上次成功结果」。

    sig：信号列表（可为空列表）/ None（确认无信号）。仅在有"确定结论"处调用
     （成功出信号、确认无 bsp、确认无近期候选）——异常/失败路径不写，避免污染。
    """
    now = time.time()
    with _CACHE_LOCK:
        _CACHE[code] = {'ts': now, 'sig': sig}
        _LAST_GOOD[code] = {'ts': now, 'sig': list(sig) if sig else []}
    _schedule_save()   # T659：去抖落盘，供下次启动的冷启动 SWR 使用


def _resolve_data_date(codes=None):
    """M58：响应级「数据日」——本轮分析所依据 K 线的最新 bar 日（各股取最大）。

    口径见文件头 M58 注释：结构性保证"数据日 = 实际用到的行情 bar 日"，而非恒定"今天"；
    传入 codes 时只看这些 code（未完成/被丢弃的 code 不计入），否则看全部已记录 bar 日；
    无任何可用 bar 日（全失败 / 仅命中缓存 / 进程刚起）时回落到 `data_trading_date()`。
    """
    bds = []
    with _CACHE_LOCK:
        if codes:
            for c in codes:
                bd = _BAR_DATE.get(c)
                if bd:
                    bds.append(bd)
        else:
            bds = [v for v in _BAR_DATE.values() if v]
    if bds:
        return max(bds)
    try:
        return _data_trading_date()
    except Exception:
        return ''


def _analyze_one(code, force=False, kline_nocache=False):
    """分析单只股票，返回近 7 日全部买卖点信号列表；无信号/失败返回 None。
    DM-120：原只取最新一条——最新一条已被前端通知去重时，同股更早信号永远不报（遗漏）；
    改返回全部候选，由前端 sessionStorage 指纹去重。
    M48：force=True 跳过 30s 快缓存（后台预热用；kline/缠论各自 300s/600s 缓存仍生效）；
         kline_nocache=True 让 K 线拉取绕过 300s 缓存**并刷新其时间戳**——
         预热用它可保证「kline 缓存年龄 < 预热间隔(180s) < TTL(300s)」恒成立 ⇒ 用户轮询永不冷启。"""
    # R1：批量监测 worker（8并发×自选），标记扫描线程守限速，让路给交互请求
    from ..services.data_source import mark_scan_thread
    mark_scan_thread()
    # 1. 缓存检查：30s 内命中 → 跳过
    now = time.time()
    if not force:
        with _CACHE_LOCK:
            cached = _CACHE.get(code)
            if cached and now - cached.get('ts', 0) < _CACHE_TTL:
                return cached.get('sig')  # DM-CHAN-01：命中返回缓存的完整信号（原实现返回 None 致二次调用丢信号）

    try:
        # 2. 拉日 K（DataFrame 列含 date/time/open/high/low/close/volume），取最近 300 条
        from ..services.stock_service import get_history_kline
        df = get_history_kline(code, no_cache=kline_nocache)
        if df is None or len(df) == 0:
            log.warning(f"[Monitor] {code} 无 K 线，跳过")
            return {'code': code, 'error': '无K线数据'}
        tcol = 'time' if 'time' in df.columns else 'date'
        df = df.tail(300)

        # M58：记录「本股分析所依据 K 线末根 bar 日」——供路由聚合出响应级 data_date。
        #   放在缠论分析**之前**：即便后续 bsp 为空 / 分析失败，bar 日本身仍是真实的（"数据新鲜到"）。
        try:
            with _CACHE_LOCK:
                _BAR_DATE[code] = str(pd.Timestamp(df[tcol].max()))[:10]
        except Exception:
            pass

        # 3. 缠论分析
        from ..services.chan_service import analyze_chan
        r = analyze_chan(df, code, 'day')
        if not r or r.get('error'):
            err = (r.get('error') if r else '') or '分析失败'
            log.warning(f"[Monitor] {code} 缠论失败: {err}")
            # DM-111：失败原因返回前端可见（如"K线数据不足"），不再静默吞掉
            return {'code': code, 'error': err}

        # 4. 提取买卖点（bsp 同时含买点和卖点，靠 buy/label 字段区分）
        # DM-099：缓存写入延迟到确认结果——原实现缠论成功即写 sig=None，后续 bsp 提取/转换
        # 异常走 except 时缓存已被"无信号"污染 → 30s 内真实信号被吞
        bsp = r.get('bsp') or []
        if not bsp:
            _remember(code, None)  # M48：确认无信号才写缓存（DM-099 语义不变）
            return None

        # 5. 筛选近 5 个交易日：time >= 最近 K 线时间 - 7 自然日
        last_kl = pd.Timestamp(df[tcol].max())
        threshold = (last_kl - pd.Timedelta(days=7)).strftime('%Y-%m-%d')

        candidates = []
        for item in bsp:
            t = str(item.get('time', ''))[:10]
            if not t or t < threshold:
                continue
            candidates.append({
                'time': t,
                'price': float(item.get('price', 0)),
                'type': _signal_label(item),
            })
        if not candidates:
            _remember(code, None)  # M48：确认无近期信号才写缓存（DM-099 语义不变）
            return None

        # 6. 生成全部候选信号（DM-120：不再只取最新一条，前端按指纹去重防遗漏）
        name = code
        prev_close = 0.0
        try:
            from ..services.stock_service import get_realtime_data
            rt = get_realtime_data(code)
            if rt and rt.get('name'):
                name = str(rt['name'])
            if rt:
                prev_close = float(rt.get('prev_close') or 0)
        except Exception:
            pass

        sigs = []
        for cand in candidates:
            change_pct = round((cand['price'] - prev_close) / prev_close * 100, 2) if prev_close > 0 else 0.0
            sigs.append({
                'code': code,
                'name': name,
                'type': cand['type'],
                'price': round(cand['price'], 3),
                'time': cand['time'],
                'prev_close': round(prev_close, 3),
                'change_pct': change_pct,
            })

        # 7. 更新缓存（缓存完整信号列表，命中时直接返回）——ts 用完成时间（原用分析开始时间，缠论耗时数秒致 TTL 虚短）
        _remember(code, sigs)  # M48：同时写 30s 快缓存 + 30min 上次成功结果
        log.info(f"[Monitor] ✓ {code} {name} 近7日 {len(sigs)} 条信号")
        return sigs
    except Exception as e:
        log.warning(f"[Monitor] {code} 分析异常: {type(e).__name__}: {e}")
        return None


@bp.route('/api/monitor/chan_signals', methods=['GET', 'POST'])
def api_monitor_chan_signals():
    """并发分析自选股缠论，返回近 5 个交易日内出现的最新买卖点信号。

    返回 {updated, data_date, signals: [{code, name, type, price, time, prev_close, change_pct}]}
    type: 1买/2买/3买/1卖/2卖/3卖（中文）
    只报最新一条信号/股（历史信号由前端记录去重）。
    M58：`data_date` = 本轮分析所依据 K 线的最新 bar 日（各股取最大；见 `_resolve_data_date`），
         与 `updated`（服务端刷新时刻）语义不同——凌晨/盘前/停牌时二者分叉，供前端判"信号是否隔日"。
    """
    codes = None
    try:
        body = request.get_json(silent=True)
        if isinstance(body, dict):
            codes = body.get('codes')
        elif isinstance(body, list):
            codes = body
    except Exception:
        codes = None
    if codes is None:
        codes = _load_favorites_codes()
    # M4：codes is None 表示「自选列表读取失败」（数据库不可用），与「确实没有自选」([]) 区分——
    #   原来两者都走 `if not codes: return {signals: []}` ⇒ 数据库故障被前端渲染成"暂无缠论信号"假空态。
    if codes is None:
        return jsonify({'updated': time.strftime('%Y-%m-%d %H:%M:%S'),
                        'data_date': _resolve_data_date(None), 'signals': [],
                        'errors': [], 'stale': [],
                        'error': '自选列表读取失败（本地数据库不可用）'})
    if not codes:
        return jsonify({'updated': time.strftime('%Y-%m-%d %H:%M:%S'),
                        'data_date': _resolve_data_date(None), 'signals': [], 'errors': [], 'stale': []})

    codes = [str(c).strip() for c in codes if str(c).strip()]

    # ── T659：冷启动 SWR 早退 ─────────────────────────────────────────────
    # 条件：进程启动未超过 `_COLD_SWR_WINDOW` 秒，且**本次请求的每只 code** 都有
    #       TTL 内的持久化结果 → 直接返回上次信号（stale=True, swr=True），跳过冷扫。
    # 为什么只在冷启动窗口：正常运行时用户要的是"现扫"，缓存命中由 `_CACHE`(30s) 负责；
    #   窗口过后恢复原语义，避免把 180s 的预热结果当成实时扫描结果长期下发。
    if (time.time() - _PROCESS_START) < _COLD_SWR_WINDOW:
        _now = time.time()
        _swr_signals = []
        _missing = []
        for _c in codes:
            with _CACHE_LOCK:
                _lg = _LAST_GOOD.get(_c)
            if _lg and (_now - _lg.get('ts', 0)) < _LAST_GOOD_TTL:
                _swr_signals.extend(_lg.get('sig') or [])
            else:
                _missing.append(_c)
        if not _missing or (len(codes) - len(_missing)) / max(1, len(codes)) >= _COLD_SWR_MIN_COVER:
            _swr_signals.sort(key=lambda s: s.get('time', ''), reverse=True)
            log.info(f"[Monitor] ⚡ 冷启动 SWR：直接返回上次结果"
                     f"（覆盖 {len(codes) - len(_missing)}/{len(codes)} 只，跳过冷扫）")
            return jsonify({'updated': time.strftime('%Y-%m-%d %H:%M:%S'),
                            'data_date': _resolve_data_date(codes),
                            'signals': _swr_signals, 'errors': [],
                            'stale': [c for c in codes if c not in _missing],
                            'pending': _missing, 'swr': True, 'error': None})

    signals = []
    errors = []
    seen = set()          # M48：本轮真正跑完（无论有无信号）的 code
    stale_codes = []      # M48：本轮未完成、用「上次成功结果」兜底的 code
    scan_error = None     # M4：整轮扫描本身失败（线程池/依赖异常）→ 下发 error，前端不再渲成"暂无信号"
    try:
        # DM-078：initializer 标记限速（缠论分析线程池工作线程不继承 thread-local）
        from ..services.data_source import mark_scan_thread as _mark_scan
        pool = ThreadPoolExecutor(max_workers=8, initializer=_mark_scan)
        try:
            futs = {pool.submit(_analyze_one, c): c for c in codes}
            # DM-120：as_completed 加 timeout + shutdown(wait=False)——原无超时 + with 隐式 wait=True，
            # 最慢一只股票的网络拉取（get_history_kline 可达数秒）拖住整个请求，前端 30s 轮询被堵
            for fut in as_completed(futs, timeout=_SCAN_TIMEOUT):
                try:
                    sig = fut.result()
                    seen.add(futs[fut])   # M48：拿到结果即算"跑完"（含 None=无信号）
                    if not sig:
                        continue
                    if isinstance(sig, dict) and 'error' in sig:
                        errors.append(sig)
                    else:
                        signals.extend(sig)  # DM-120：_analyze_one 返回列表（近7日全部信号），原 append 单条
                except Exception:
                    continue
        except TimeoutError:
            _pending = [f for f in futs if not f.done()]
            log.warning(f"[Monitor] 缠论扫描超时（{_SCAN_TIMEOUT:g}s），{len(_pending)} 只未完成，改用上次结果兜底")
        finally:
            pool.shutdown(wait=False)  # 不等待未完成任务（daemon 线程自然回收），防请求线程阻塞

        # M48：本轮未完成的 code → 用 30min 上次成功结果兜底（stale-while-revalidate）
        # 原实现直接丢（该票本轮零信号），导致"同一只票的信号在轮询之间凭空消失"。
        now = time.time()
        for c in codes:
            if c in seen:
                continue
            with _CACHE_LOCK:
                lg = _LAST_GOOD.get(c)
            if lg and lg.get('sig') and now - lg.get('ts', 0) < _LAST_GOOD_TTL:
                signals.extend(lg['sig'])
                stale_codes.append(c)
        if stale_codes:
            log.info(f"[Monitor] ↺ {len(stale_codes)} 只本轮未完成，用上次结果兜底（stale）")
        signals.sort(key=lambda s: s['time'], reverse=True)
    except Exception as e:
        # M4：原实现只 log 后返回 200 空 signals ⇒ 前端渲染成"暂无缠论信号"（假空态，用户看不出故障）。
        #   现在把失败原因作为 error 下发，前端据此显示错误态 + 重试。
        scan_error = f'扫描失败：{type(e).__name__}'
        log.warning(f"[Monitor] 并发任务异常: {type(e).__name__}: {e}")

    return jsonify({'updated': time.strftime('%Y-%m-%d %H:%M:%S'),
                    'data_date': _resolve_data_date(codes), 'signals': signals,
                    'errors': errors, 'stale': stale_codes, 'error': scan_error})


# ═══════════════ M48：后台预热线程（对标 market.py DM-115 预热）═══════════════
def _safe_prewarm_one(code):
    """预热单只：跳过 30s 快缓存（force）+ 强制刷新 K 线缓存时间戳（kline_nocache），
    使「kline 缓存年龄 < 预热间隔 < TTL」恒成立 ⇒ 用户轮询永不冷启。异常自吞。

    T657：执行前先让路 —— 用户正在浏览时优先保证交互接口，最多等 8s 再强行预热。"""
    try:
        if _PREWARM_YIELD:
            _wait_user_idle()
        _analyze_one(code, force=True, kline_nocache=True)
    except Exception as e:
        log.debug(f"[Monitor] 预热 {code} 异常: {type(e).__name__}: {e}")


def _prewarm_monitor_worker():
    """后端启动即把自选全部算一遍，并周期重建 → 前端首轮轮询恒命中，不再吃冷启动 15s。"""
    log.info("▶ [Monitor] 缠论信号预热线程启动（自选全量预计算，前端首轮秒开）")
    time.sleep(2)  # 等 app 就绪（与市场预热同节奏）
    while True:
        try:
            codes = _load_favorites_codes()
            if codes:
                t0 = time.time()
                # T657：8 并发 → 3 并发（8 并发实测把用户接口拖到 12~16s；见 DM-658）
                with ThreadPoolExecutor(max_workers=_PREWARM_WORKERS) as _p:
                    list(_p.map(_safe_prewarm_one, codes))
                log.info(f"✓ [Monitor] 预热完成：{len(codes)} 只自选缠论信号已缓存"
                         f"（{int(time.time() - t0)}s，并发 {_PREWARM_WORKERS}"
                         f"{'，活跃让路' if _PREWARM_YIELD else ''}）")
        except Exception as e:
            log.warning(f"[Monitor] 预热异常: {type(e).__name__}: {e}")
        time.sleep(_MONITOR_PREWARM_INTERVAL)


def _start_monitor_prewarm():
    """幂等：模块加载即启动预热线程（后端启动自动接管，前端无需等待）。

    T657：`DISABLE_MONITOR_PREWARM=1` 可关闭预热（A/B 排查与低配机器降载用）。
    """
    if os.environ.get('DISABLE_MONITOR_PREWARM') == '1':
        log.info('[Monitor] 预热线程已禁用（DISABLE_MONITOR_PREWARM=1）')
        return
    if not getattr(_start_monitor_prewarm, '_started', False):
        _start_monitor_prewarm._started = True
        threading.Thread(target=_prewarm_monitor_worker, daemon=True,
                         name='monitor-prewarm').start()


# T659：先加载持久化的「上次成功结果」，再起预热线程 ——
#   顺序不能反：预热会 `_remember()` 覆盖 `_LAST_GOOD`，先加载才能保证冷启动窗口内立刻可服务。
_last_good_load()
_start_monitor_prewarm()
