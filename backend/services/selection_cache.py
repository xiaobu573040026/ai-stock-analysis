# -*- coding: utf-8 -*-
"""选股缓存层 —— 股票池 / K线缓存 / 指标预计算 / 缓存元数据管理。

2026-10-09（待办 T-12）从 `routes/selection.py` 拆出：原文件 2027 行，
其中缓存管理占约 600 行且与路由逻辑无关（19 个函数、纯文件 IO + 指标计算）。
拆出后 routes/selection.py 只保留路由与选股编排。

模块边界（为什么这样切）：
  · 本模块只做「股票的磁盘缓存的读写与新鲜度判断」，不含任何 Flask 路由，
    也不含选股决策逻辑（决策在 routes/selection.py 的 _generate_selection_with_update）。
  · `_stop_flags` / `_cache_progress` 定义在本模块，因为缓存任务（cache_start）
    与选股任务（run）都要读写它们；routes/selection.py 以 import 方式共享同一
    对象（注意：这些 dict 只在模块加载时初始化一次，运行期无重新绑定，
    所以跨模块共享是安全的）。
  · 缓存目录布局：data/stock_cache/{code}.csv（5333 个）+ data/cache_meta.json。
"""
import os
import json
import time
import logging
import threading
from datetime import datetime, timedelta

from .data_source import mark_scan_thread

log = logging.getLogger('stock-app')

PARENT_DIR = os.path.join(os.path.dirname(__file__), '..', '..')

STOCK_LIST_FILE = os.path.join(PARENT_DIR, 'stock_list.json')
CACHE_DIR = os.path.join(PARENT_DIR, 'data', 'stock_cache')
CACHE_META_FILE = os.path.join(PARENT_DIR, 'data', 'cache_meta.json')

# 优化：使用读写锁减少竞争
_cache_meta_lock = threading.RLock()
_stop_flags = {}
# 缓存文件写锁：串行化 data/stock_cache/** 的磁盘写入，避免与 cache_start 线程并发写坏文件
_cache_write_lock = threading.RLock()
_cache_progress = {}

# 内存缓存，减少文件读取
_meta_cache = {'data': None, 'time': 0}
_META_CACHE_TTL = 5  # 5秒缓存

# DM-098：meta 写盘节流状态——更新线程高频成功（每只股票）时只更新内存，
# 每 3s 或累计 20 次才真写盘一次，防写风暴饿死读端（cache_status 卡 10s+ 的根因）
_meta_dirty = {'count': 0, 'last_write': 0}
_META_FLUSH_INTERVAL = 3      # 秒
_META_FLUSH_THRESHOLD = 20    # 脏条数阈值

# DM-098：cached 计数统计——优先读内存（任务驱动增量更新，零磁盘），
# 仅统计失效（任务未运行时/超时）才全量 stat 4672 只；
# 原实现每次请求全量 stat，选股/缓存任务写文件风暴时 stat 被拖到秒级（实测 cache_status 卡 8s+）
_cache_stats_cache = {'cached': 0, 'total': 0, 'time': 0}
_CACHE_STATS_TTL = 5


def _count_cached_stocks(stocks, meta):
    """统计有效缓存数量（优先内存统计，失效才全量 stat）"""
    now = time.time()
    c = _cache_stats_cache
    if c['time'] and now - c['time'] < _CACHE_STATS_TTL and c['total'] == len(stocks):
        return c['cached']
    # 全量 stat（仅任务未运行/统计失效时；写风暴期间由 _bump_cache_stats 增量维护）
    cached = sum(1 for s in stocks if _is_cache_fresh(s.get('code', ''), meta))
    c.update({'cached': cached, 'total': len(stocks), 'time': now})
    return cached


def _bump_cache_stats(delta=1, total=None):
    """任务驱动：更新线程成功一只 → 内存计数 +1（零磁盘，任务运行中 cache_status 秒回）"""
    c = _cache_stats_cache
    c['cached'] += delta
    if total is not None:
        c['total'] = total
    c['time'] = time.time()


def _invalidate_cache_stats():
    """任务收尾时作废统计——下次请求全量 stat（此时写风暴已停，stat 快）"""
    _cache_stats_cache['time'] = 0
    _cache_state_cache['time'] = 0      # DM-844：三态统计同样作废


# DM-844：三态统计缓存（与 _cache_stats_cache 同 TTL），供 cache_status 报真口径
_cache_state_cache = {'data': None, 'time': 0.0, 'n': 0}


def _count_cache_states(stocks, meta):
    """统计 fresh / cooldown / stale 三态数量（DM-844）。

    cache_status 的 cached 原取「_is_cache_fresh 为真」的数量，而 failed 条目曾被判新鲜 ⇒
    数字虚高（实测 5382/5386，实际末行 99.9% 停在 11-30~12-02）。这里给出可对账的口径：
      fresh    = 真新鲜（成功且未超 TTL）
      cooldown = 上次失败、4h 冷却中（暂不重试，但数据可能是旧的）
      stale    = 需要重拉
    """
    now = time.time()
    c = _cache_state_cache
    if c['data'] is not None and now - c['time'] < _CACHE_STATS_TTL and c['n'] == len(stocks):
        return dict(c['data'])
    cnt = {'fresh': 0, 'cooldown': 0, 'stale': 0, 'files': 0}
    for s in stocks:
        code = s.get('code', '') if isinstance(s, dict) else ''
        if not code:
            continue
        st = _cache_state(code, meta)
        if st in cnt:
            cnt[st] += 1
        # DM-844：files = 有缓存文件的只数（与「今天成功更新」分开，界面主数字用它）
        try:
            if os.path.exists(_cache_path(code, compressed=False)):
                cnt['files'] += 1
        except OSError:
            pass
    c.update({'data': dict(cnt), 'time': now, 'n': len(stocks)})
    return cnt


def _flush_meta_to_disk(meta):
    """强制把 meta 落盘（节流写 + 任务结束/停止时调用）
    DM-099：自身加锁——_save_cache_meta（持锁内）、stop 接口、生成器 finally 可能并发调用，
    原实现无锁直接 open('w') 截断写，并发会写坏 JSON → _load_cache_meta 返回 {} → 全市场误判过期"""
    with _cache_meta_lock:
        _ensure_cache_dir()
        with open(CACHE_META_FILE, 'w', encoding='utf-8') as f:
            json.dump(meta, f, ensure_ascii=False)
        _meta_dirty['count'] = 0
        _meta_dirty['last_write'] = time.time()


def _ensure_cache_dir():
    os.makedirs(CACHE_DIR, exist_ok=True)


def _load_cache_meta():
    """加载缓存元数据，使用内存缓存"""
    now = time.time()
    if _meta_cache['data'] is not None and now - _meta_cache['time'] < _META_CACHE_TTL:
        return _meta_cache['data'].copy()
    
    with _cache_meta_lock:
        try:
            if os.path.exists(CACHE_META_FILE):
                with open(CACHE_META_FILE, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    _meta_cache['data'] = data
                    _meta_cache['time'] = now
                    return data.copy()
        except FileNotFoundError:
            pass  # 首次运行/文件被清 → 正常，静默
        except json.JSONDecodeError as e:
            # 2026-10-09（异常注入测试发现）：原实现把 JSONDecodeError 与 FileNotFoundError
            # 合并静默吞掉。后果：元数据文件损坏时返回 {}，`_count_cached_stocks` 变 0，
            # 用户看到"缓存 0 只"却没有任何线索（磁盘上其实还有 5333 个 CSV）。
            # 现在分离开并留痕，便于排查；行为仍是优雅降级（返回 {} 不抛）。
            log.warning(f"  ⚠ [缓存元数据] {CACHE_META_FILE} 解析失败（文件可能损坏），"
                        f"本次按空元数据处理；磁盘上的 CSV 缓存仍在，可通过重新扫描重建。错误: {str(e)[:80]}")
        except OSError as e:
            log.warning(f"  ⚠ [缓存元数据] 读取失败（{type(e).__name__}）: {str(e)[:80]}")
        return {}


def _save_cache_meta(meta):
    """保存缓存元数据（DM-098：节流批量落盘——内存即时更新，
    每 3s 或累计 20 次才真写盘一次；任务结束用 _flush_meta_to_disk 兜底）"""
    with _cache_meta_lock:
        _meta_cache['data'] = meta.copy()
        _meta_cache['time'] = time.time()
        _meta_dirty['count'] += 1
        now = time.time()
        if _meta_dirty['count'] >= _META_FLUSH_THRESHOLD or now - _meta_dirty['last_write'] >= _META_FLUSH_INTERVAL:
            _flush_meta_to_disk(meta)


_STOCK_LIST_UPDATING = threading.Event()
_STOCK_LIST_LAST_FAIL = 0.0   # T297：上次自动刷新失败时刻（30 分钟冷却）

def _stock_list_age_hours():
    """股票池更新时间距今小时数（解析失败视为过期）"""
    try:
        with open(STOCK_LIST_FILE, 'r', encoding='utf-8') as f:
            data = json.load(f)
        up = data.get('stats', {}).get('last_updated') or data.get('updated') or ''
        if up:
            import time as _t
            t = _t.mktime(_t.strptime(str(up)[:19], '%Y-%m-%d %H:%M:%S'))
            return (_t.time() - t) / 3600
    except Exception:
        pass
    return 9999


_STOCK_LIST_MIN_OK = 4500    # T335：全市场 A 股正常 5400~5700；低于此视为拉取残缺，拒绝覆盖旧数据


def _fetch_stock_list_sina():
    """新浪分页拉全市场 A 股（node=hs_a）。

    T335（2026-11-05）重写：单页失败重试 3 次（0.6/1.2/1.8s 退避），仍失败则 continue 下一页
    （原实现 break → 实测只拉到 3570/5379，缺创业板 300 段）；seen 去重；空数组/不足 100 才判到底。
    实测 hs_a 完整 5577 只 / 约 37s。
    """
    import json as _json
    import requests as _rq
    base = 'https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeData'
    hdr = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120',
           'Referer': 'https://finance.sina.com.cn/'}
    out, seen = [], set()
    for page in range(1, 70):
        arr = None
        for attempt in range(3):
            try:
                r = _rq.get(base, params={'page': page, 'num': 100, 'sort': 'symbol', 'asc': 1, 'node': 'hs_a'},
                            headers=hdr, timeout=12)
                r.encoding = 'gbk'
                txt = (r.text or '').strip()
                if txt.startswith('['):
                    arr = _json.loads(txt)
                    break
                log.debug(f'[股票池] sina page{page} 非数组（{txt[:30]!r}）重试')
            except Exception as e:
                log.debug(f'[股票池] sina page{page} 第{attempt+1}次失败: {str(e)[:50]}')
            time.sleep(0.6 * (attempt + 1))
        if arr is None:
            log.warning(f'[股票池] sina page{page} 重试 3 次仍失败 → 跳过该页继续')
            continue
        if not arr:
            break
        for x in arr:
            code = str(x.get('code') or '').strip()
            name = str(x.get('name') or '').strip()
            if not code or not name or code in seen:
                continue
            if name.startswith('*') or name.upper().startswith('ST'):
                continue
            seen.add(code)
            market, full_code = _market_of_code(code)
            out.append({'code': code, 'name': name, 'market': market, 'full_code': full_code})
        if len(arr) < 100:
            break
        time.sleep(0.25)
    return out


def _maybe_refresh_stock_list():
    """DM-111：股票池超 24h 未更新 → 后台异步用 akshare 全量刷新（不阻塞请求）"""
    if _stock_list_age_hours() < 24:
        return
    if _STOCK_LIST_UPDATING.is_set():
        return
    # T297（2026-10-22）：失败冷却 30 分钟 —— akshare 外部故障时原实现每个请求都重试
    # 并打一条 WARNING（实测 10:04~10:18 每 2 分钟一条刷屏）。冷却期内静默跳过。
    global _STOCK_LIST_LAST_FAIL
    if (time.time() - _STOCK_LIST_LAST_FAIL) < 1800:   # T297 修正：模块 import 的是 time，不是 _t（NameError 实测）
        return
    _STOCK_LIST_UPDATING.set()

    def _do():
        try:
            stocks = []
            src = 'akshare'
            try:
                import akshare as ak
                df = ak.stock_zh_a_spot_em()
                if df is not None and len(df) > 0:
                    for _, row in df.iterrows():
                        code = str(row.get('代码', ''))
                        name = str(row.get('名称', ''))
                        if code and name and not name.startswith('*') and not name.startswith('ST'):
                            market, full_code = _market_of_code(code)
                            stocks.append({'code': code, 'name': name, 'market': market, 'full_code': full_code})
            except Exception as _e:
                log.info(f"[股票池] akshare 不可用（{str(_e)[:60]}）→ 改用新浪分页刷新")
            if not stocks:
                stocks = _fetch_stock_list_sina()
                src = 'sina'
            if not stocks:
                raise RuntimeError('akshare 与 sina 均未取到股票池')
            # T335：完整性校验 —— 残缺数据绝不覆盖旧数据（实测曾被 2899 只覆盖）
            if len(stocks) < _STOCK_LIST_MIN_OK:
                raise RuntimeError(f'股票池仅 {len(stocks)} 只（< {_STOCK_LIST_MIN_OK}），判定残缺，保留旧数据')
            n = _save_stock_list(stocks)
            log.info(f"[股票池] 24h 自动刷新完成: {n} 只（来源={src}）")
        except Exception as e:
            _STOCK_LIST_LAST_FAIL = time.time()   # T297 修正：模块级 time（`_t` 仅 _stock_list_age_hours 内局部 import）
            log.warning(f"[股票池] 自动刷新失败（30 分钟内不再重试）: {str(e)[:100]}")
        finally:
            _STOCK_LIST_UPDATING.clear()

    threading.Thread(target=_do, daemon=True, name='stock-list-refresh').start()


def _get_stock_list():
    _maybe_refresh_stock_list()
    if not os.path.exists(STOCK_LIST_FILE):
        return []
    try:
        with open(STOCK_LIST_FILE, 'r', encoding='utf-8') as f:
            data = json.load(f)
        return data.get('stocks', [])
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def stock_list_membership(pure):
    """股票代码「存在性」三态判定：True=在清单 / False=清单非空且确实不在 / None=无法判定。

    T277：把 T264（自选详情）里的私有实现提升为**唯一实现**，供分时三态
    （`stock_service.get_intraday`）复用 —— 三处各写一份 membership 是「手抄清单」家族
    的复发面，一处改判据另两处不知道就会给出互相矛盾的「查无此股」。

    ⚠️ `_get_stock_list()` 对「文件缺失 / JSON 损坏」是 **return []**（不抛异常，T263b
    实证），若直接 `pure in set()` 会得到 False ⇒ 把「清单本身读不到」误判成
    「查无此股」。清单为空一律返回 None（保守）。
    """
    try:
        codes = {str(s.get('code') or '') for s in (_get_stock_list() or [])}
    except Exception:
        return None
    codes.discard('')
    if not codes:
        return None
    return str(pure) in codes


# DM-710：北交所代码段性质 —— 920 为 2023 年后新段（迁移终点），
# 43/83/87/88 为传统段（2024-10 已统一迁移至 920，akshare 残留者 = 转板/退市死码，
# 如 833994 翰博高新→301321 / 833874 泰祥股份→301192 / 832317 观典防务→688287 已退市），
# 81 为定向可转债段（非股票，如 810014 莱特定转）。列表生成时按代码段性质剔除，守性质不硬编码。
_BJ_DEAD_PREFIXES = ('43', '83', '87', '88')   # 北交所传统段：已迁移至 920，残留即死码
_BJ_BOND_PREFIX = '81'                          # 北交所定向可转债：非股票


def _market_of_code(code):
    """按代码段性质返回 (market, full_code)。守性质不硬编码具体代码：
    6 开头=沪市、3 开头=深创业板、0/2 开头=深主板、4/8/9 开头=北交所
    （其中 4/8 传统段与 81 可转债随后由 _filter_stock_list 剔除）。
    两条生成路径（`_do` 24h 刷新 / `api_update_stock_list` 手动刷新）共用，
    防「自动刷新有 market/full_code、手动刷新缺字段」的契约漂移。
    """
    if code.startswith('6'):
        market = 'sh'
    elif code.startswith('3'):
        market = 'sz_gem'
    elif code.startswith(('0', '2')):
        market = 'sz_main'
    else:
        market = 'bj'
    full = ('sh.' if market == 'sh' else 'bj.' if market == 'bj' else 'sz.') + code
    return market, full


def _filter_stock_list(stocks):
    """按代码段性质剔除北交所死码与非股票（守性质，不硬编码具体代码）。

    返回过滤后的列表。判据只依赖 `code` 字段（两条生成路径 `_do`/`api_update_stock_list`
    均产出 code，不依赖 market 字段，故对两条路径都生效）。
    """
    kept, dropped = [], []
    for s in stocks:
        code = str(s.get('code', ''))
        if code.startswith(_BJ_BOND_PREFIX):
            dropped.append(f"{code}({s.get('name', '')})可转债")
        elif code.startswith(_BJ_DEAD_PREFIXES):
            dropped.append(f"{code}({s.get('name', '')})北交所传统段")
        else:
            kept.append(s)
    if dropped:
        log.info(f"[股票池] 剔除死码/非股票 {len(dropped)} 只: " + ', '.join(dropped))
    return kept


def _save_stock_list(stocks):
    stocks = _filter_stock_list(stocks)
    os.makedirs(os.path.dirname(STOCK_LIST_FILE), exist_ok=True)
    with open(STOCK_LIST_FILE, 'w', encoding='utf-8') as f:
        json.dump({'stocks': stocks, 'updated': time.strftime('%Y-%m-%d %H:%M:%S')}, f, ensure_ascii=False)
    return len(stocks)


def _cache_path(code, compressed=False):
    if compressed:
        return os.path.join(CACHE_DIR, f'{code}.csv.gz')
    return os.path.join(CACHE_DIR, f'{code}.csv')


def _compute_indicators_for_cache(kline_list):
    import numpy as np
    """预计算技术指标，保存到缓存"""
    n = len(kline_list)
    if n < 60:
        return None

    close = np.array([k['close'] for k in kline_list], dtype=float)
    high = np.array([k['high'] for k in kline_list], dtype=float)
    low = np.array([k['low'] for k in kline_list], dtype=float)
    volume = np.array([k['volume'] for k in kline_list], dtype=float)

    ma5 = np.full(n, np.nan)
    ma10 = np.full(n, np.nan)
    ma20 = np.full(n, np.nan)
    ma60 = np.full(n, np.nan)
    for i in range(4, n): ma5[i] = np.mean(close[i-4:i+1])
    for i in range(9, n): ma10[i] = np.mean(close[i-9:i+1])
    for i in range(19, n): ma20[i] = np.mean(close[i-19:i+1])
    for i in range(59, n): ma60[i] = np.mean(close[i-59:i+1])

    ema12 = np.full(n, np.nan)
    ema26 = np.full(n, np.nan)
    ema12[0] = close[0]; ema26[0] = close[0]
    for i in range(1, n):
        ema12[i] = ema12[i-1] * 11/13 + close[i] * 2/13
        ema26[i] = ema26[i-1] * 25/27 + close[i] * 2/27
    dif = ema12 - ema26
    dea = np.full(n, np.nan)
    dea[0] = dif[0]
    for i in range(1, n):
        dea[i] = dea[i-1] * 8/10 + dif[i] * 2/10
    macd_hist = (dif - dea) * 2

    rsi = np.full(n, np.nan)
    if n > 15:
        gains = np.zeros(n)
        losses = np.zeros(n)
        for i in range(1, n):
            chg = close[i] - close[i-1]
            if chg > 0: gains[i] = chg
            else: losses[i] = -chg
        ag = np.mean(gains[1:15])
        al = np.mean(losses[1:15])
        if al > 0: rsi[14] = 100 - 100 / (1 + ag / al)
        else: rsi[14] = 100
        for i in range(15, n):
            ag = (ag * 13 + gains[i]) / 14
            al = (al * 13 + losses[i]) / 14
            rsi[i] = 100 - 100 / (1 + ag / al) if al > 0 else 100

    k_vals = np.full(n, np.nan)
    d_vals = np.full(n, np.nan)
    for i in range(8, n):
        period_low = low[i-8:i+1].min()
        period_high = high[i-8:i+1].max()
        rsv = (close[i] - period_low) / (period_high - period_low) * 100 if period_high > period_low else 50
        k_vals[i] = 2/3 * (k_vals[i-1] if not np.isnan(k_vals[i-1]) else 50) + 1/3 * rsv
        d_vals[i] = 2/3 * (d_vals[i-1] if not np.isnan(d_vals[i-1]) else 50) + 1/3 * k_vals[i]

    bb_upper = np.full(n, np.nan)
    bb_mid = np.full(n, np.nan)
    bb_lower = np.full(n, np.nan)
    for i in range(19, n):
        bb_mid[i] = np.mean(close[i-19:i+1])
        std = np.std(close[i-19:i+1])
        bb_upper[i] = bb_mid[i] + 2 * std
        bb_lower[i] = bb_mid[i] - 2 * std

    return {
        'ma5': ma5, 'ma10': ma10, 'ma20': ma20, 'ma60': ma60,
        'dif': dif, 'dea': dea, 'macd_hist': macd_hist,
        'rsi': rsi, 'k': k_vals, 'd': d_vals,
        'bb_upper': bb_upper, 'bb_mid': bb_mid, 'bb_lower': bb_lower,
    }


def _load_cached_kline(code, with_indicators=False):
    import numpy as np
    import pandas as pd
    """加载缓存的K线数据，支持预计算指标"""
    path = _cache_path(code, compressed=False)

    df = None
    try:
        if os.path.exists(path):
            df = pd.read_csv(path, encoding='utf-8')
        else:
            return None
    except Exception:
        return None

    if df is None or len(df) < 60:
        return None

    # DM-078 GIL 治理：iterrows 遍历前先截取最近 250 行——原全量 6000 行 iterrows
    # 每行构造 Series 极慢且占死 GIL（py-spy 实证），选股只用近期数据 250 根足够
    if len(df) > 250:
        df = df.tail(250)

    kline = []
    indicator_cols = ['ma5', 'ma10', 'ma20', 'ma60', 'dif', 'dea', 'macd_hist', 'rsi', 'k', 'd', 'bb_upper', 'bb_mid', 'bb_lower']
    has_indicators = all(col in df.columns for col in indicator_cols)

    # 获取日期列：优先time，其次date
    date_col = None
    if 'time' in df.columns:
        date_col = 'time'
    elif 'date' in df.columns:
        date_col = 'date'

    for idx, row in df.iterrows():
        # 确保time字段是正确的日期格式
        if date_col:
            time_val = row[date_col]
        else:
            time_val = idx

        # 转换为字符串日期
        if pd.isna(time_val):
            time_str = ''
        elif isinstance(time_val, (int, float)):
            # 数字格式，可能是行索引或Excel序列号
            if time_val > 40000:  # Excel日期序列号范围
                try:
                    base_date = datetime(1899, 12, 30)
                    time_str = (base_date + timedelta(days=int(time_val))).strftime('%Y-%m-%d')
                except:
                    time_str = ''
            else:
                # 可能是行索引
                time_str = ''
        else:
            time_str = str(time_val)[:10]
            # 验证是否是有效日期格式
            if not (len(time_str) == 10 and time_str[4] == '-' and time_str[7] == '-'):
                # 尝试其他格式
                for fmt in ['%Y/%m/%d', '%Y%m%d', '%m/%d/%Y']:
                    try:
                        time_str = datetime.strptime(str(time_val)[:10], fmt).strftime('%Y-%m-%d')
                        break
                    except:
                        continue

        item = {
            'time': time_str,
            'open': float(row.get('open', 0)),
            'high': float(row.get('high', 0)),
            'low': float(row.get('low', 0)),
            'close': float(row.get('close', 0)),
            'volume': float(row.get('volume', 0)),
        }
        if with_indicators and has_indicators:
            for col in indicator_cols:
                val = row.get(col)
                item[col] = float(val) if pd.notna(val) else None
        kline.append(item)

    if with_indicators and not has_indicators:
        # 需要指标但缓存中没有，动态计算
        indicators = _compute_indicators_for_cache(kline)
        if indicators:
            for i, item in enumerate(kline):
                for col in indicator_cols:
                    val = indicators[col][i]
                    item[col] = float(val) if not np.isnan(val) else None

    return kline


def _save_cached_kline(code, df, precompute=True):
    import pandas as pd
    """保存K线数据到缓存，预计算指标"""
    _ensure_cache_dir()
    path = _cache_path(code, compressed=False)
    try:
        # 确保time列是日期格式
        if 'date' in df.columns:
            time_col = df['date'].astype(str).str[:10]
        elif 'time' in df.columns:
            # 检查time列是否已经是日期格式
            first_val = str(df['time'].iloc[0]) if len(df) > 0 else ''
            if len(first_val) == 10 and first_val[4] == '-':
                time_col = df['time'].astype(str)
            else:
                # time列是索引，需要重新获取数据
                log.warning(f"  ⚠ [缓存] {code}: time列格式异常，重新获取数据")
                return False
        else:
            # 没有date或time列，需要重新获取数据
            log.warning(f"  ⚠ [缓存] {code}: 缺少日期列，重新获取数据")
            return False

        save_data = {
            'time': time_col,
            'open': df['open'].astype(float),
            'high': df['high'].astype(float),
            'low': df['low'].astype(float),
            'close': df['close'].astype(float),
            'volume': df['volume'].astype(float),
        }

        if precompute:
            kline_list = []
            for _, row in df.iterrows():
                kline_list.append({
                    'open': float(row['open']),
                    'high': float(row['high']),
                    'low': float(row['low']),
                    'close': float(row['close']),
                    'volume': float(row['volume']),
                })
            indicators = _compute_indicators_for_cache(kline_list)
            if indicators:
                for col in ['ma5', 'ma10', 'ma20', 'ma60', 'dif', 'dea', 'macd_hist', 'rsi', 'k', 'd', 'bb_upper', 'bb_mid', 'bb_lower']:
                    save_data[col] = indicators[col]

        save_df = pd.DataFrame(save_data)
        # T300（2026-10-26）合并保护：缓存任务 days=250 只拉近期，直接覆盖会把 30 年历史冲成 8 个月
        # （实测全市场 5338 只从 8000+ 行缩到 164 行，历史数据丢失、长期指标失效）。
        # 旧 CSV 行数 > 新数据时，保留旧历史，只把新数据按日期覆盖/追加，并基于合并后的全量重算指标。
        try:
            if os.path.exists(path):
                old = pd.read_csv(path, dtype={'time': str})
                if len(old) > len(save_df):
                    core = ['time', 'open', 'high', 'low', 'close', 'volume']
                    merged = pd.concat([old[core], save_df[core]], ignore_index=True)
                    merged['time'] = merged['time'].astype(str).str[:10]
                    merged = merged.drop_duplicates(subset='time', keep='last')
                    merged = merged.sort_values('time').reset_index(drop=True)
                    if len(merged) > len(save_df):
                        kl = merged[['open', 'high', 'low', 'close', 'volume']].to_dict('records')
                        save_data = {c: merged[c] for c in core}
                        ind = _compute_indicators_for_cache(kl)
                        if ind:
                            for col in ['ma5', 'ma10', 'ma20', 'ma60', 'dif', 'dea', 'macd_hist',
                                        'rsi', 'k', 'd', 'bb_upper', 'bb_mid', 'bb_lower']:
                                save_data[col] = ind[col]
                        save_df = pd.DataFrame(save_data)
        except Exception as _m:
            log.warning("合并旧缓存失败 %s: %s", code, _m)
        with _cache_write_lock:
            save_df.to_csv(path, index=False, encoding='utf-8')

            # 删除旧的gzip版本（如果存在）
            old_path = _cache_path(code, compressed=True)
            if os.path.exists(old_path):
                try:
                    os.remove(old_path)
                except OSError:
                    pass
            _CACHE_WRITE_SEQ['n'] += 1   # T343：写盘计数（相似索引新鲜度判定用）

        return True
    except Exception as e:
        log.warning(f"保存缓存失败 {code}: {e}")
        return False


# ── T343（2026-11-05）：缓存写入序号（O(1) 判断「索引是否落后于缓存」）──────────
#   病灶：similar_service._index_fresh() 用 `os.listdir(CACHE_DIR)[:2000]` 逐只 getmtime
#   与索引 mtime 比较 —— ① **只覆盖前 2000 个文件**（实测目录 5390 个，后 3390 个的更新
#   完全检测不到 → 索引该重建却没重建）；② 每次请求都跑 2000 次 stat（实测 53ms）。
#   修法：写盘时递增一个进程内序号，索引构建时记下当时的序号，比较序号即可 —— O(1)、零漏判。
#   注：序号只在进程内有效；重启后 seq 归零，故 payload 里的 write_seq 与当前 seq 都从 0 起。
_CACHE_WRITE_SEQ = {'n': 0}


def cache_write_seq():
    """当前缓存写入序号（每成功写盘一只 +1）。"""
    return _CACHE_WRITE_SEQ['n']


# ── T336（2026-11-05）：交易日判定 + 缓存健康度（按「数据末根日期」而非写入时间）──
_LATEST_TD_CACHE = {'date': '', 'ts': 0.0}
_LATEST_TD_TTL = 600   # T341：10 分钟缓存


def get_latest_trading_day(force=False):
    """A 股最近交易日 = 上证指数(sh000001)日线末根日期。

    比维护节假日表可靠：指数每个交易日必有一根 K 线，周末/节假日自动跳过。
    走 get_history_kline（含 5min 缓存），失败返回 ''（调用方按"未知"降级处理）。

    T341：本函数被 `cache_health` / `cache_target_date` / 启动检查反复调用，
    单次耗时实测 6.5s（上证日线要全量分页）。加 10 分钟内存缓存 ——
    交易日日内不会变，收盘后 10 分钟内自然刷新。
    """
    import time as _t
    if not force and _LATEST_TD_CACHE['date'] and (_t.time() - _LATEST_TD_CACHE['ts']) < _LATEST_TD_TTL:
        return _LATEST_TD_CACHE['date']
    try:
        from .stock_service import get_history_kline
        df = get_history_kline('sh000001', ktype='day')
        if df is not None and len(df):
            _d = str(df['date'].iloc[-1])[:10]
            _LATEST_TD_CACHE['date'] = _d
            _LATEST_TD_CACHE['ts'] = _t.time()
            return _d
    except Exception as e:
        log.debug(f'[交易日] 获取失败: {str(e)[:60]}')
    return _LATEST_TD_CACHE['date'] or ''


def is_trading_day(d=None):
    """日历判断 d（默认今天）是否 A 股交易日。

    T336 修正：原实现用「d <= 上证末根日期」——盘中（未收盘）末根还是上一交易日，
    会把今天误判成非交易日（实测 11-05 周四 14:16 被判 False）。
    改用日历：周一~周五即交易日。法定节假日不单独维护 —— 节假日上证无新 K 线，
    `cache_target_date()` 自然停在上一交易日，不会误触发更新。
    """
    import datetime as _dt
    d = d or _dt.date.today()
    return d.weekday() < 5


def cache_target_date():
    """缓存应达到的目标日期 = 上证最近交易日（收盘后才会是当天）。

    启动检查/增量更新都以它为基准：缓存末根 < 它 → 该更新。
    """
    return get_latest_trading_day()


def _csv_last_date(code):
    """读缓存 CSV 末根 K 线日期（只读尾部 32KB，毫秒级）。无文件/异常返回 ''。"""
    path = _cache_path(code, compressed=False)
    if not os.path.exists(path):
        return ''
    try:
        size = os.path.getsize(path)
        block = min(size, 32768)
        with open(path, 'rb') as fh:
            fh.seek(size - block)
            raw = fh.read().decode('utf-8', 'replace')
        for ln in reversed(raw.splitlines()):
            p = ln.split(',')
            if len(p) < 6 or p[0] in ('time', 'date'):
                continue
            return p[0][:10]
    except Exception:
        pass
    return ''


def cache_health(stocks, meta=None, sample_limit=None):
    """扫描每只股票缓存状态，按「末根 K 线日期 vs 最近交易日」分类。

    返回 dict：
      latest      最近交易日（'' = 未知）
      missing     无 CSV 文件（→ 需全量重建）
      corrupt     文件存在但读不出日期或行数过少（→ 需全量重建）
      stale       数据落后者（末根 < latest，或有文件但日期读不出）
      ok          已跟上最近交易日
      detail      每类最多 8 个样例，便于日志定位

    sample_limit：只检查前 N 只（调试用，默认全量）。
    """
    meta = meta if meta is not None else _load_cache_meta()
    latest = get_latest_trading_day()
    missing, corrupt, stale, ok = [], [], [], []
    pool = stocks[:sample_limit] if sample_limit else stocks

    def _probe(s):
        """单只探测 → (分类, code)。T341：抽出以便并发。"""
        code = str(s.get('code') or '')
        if not code:
            return (None, '')
        path = _cache_path(code, compressed=False)
        if not os.path.exists(path):
            return ('missing', code)
        try:
            # T341：原实现 `sum(1 for _ in open())` 数全量行数（6000 行 ≈ 数 6000 次），
            #   5379 只串行实测 24s。改为**文件大小**快速判残缺：10 行 ≈ 400 字节，
            #   低于此值才需要精确判断。正常股（>500 行）直接过。
            if os.path.getsize(path) < 400:
                n_lines = sum(1 for _ in open(path, 'rb'))
                if n_lines < 10:
                    return ('corrupt', code)
        except Exception:
            return ('corrupt', code)
        last = _csv_last_date(code)
        if not last:
            return ('corrupt', code)
        if latest and last < latest:
            return ('stale', code)
        return ('ok', code)

    # T341：并发探测（纯 I/O，释放 GIL）—— 5379 只 24s → 约 2s
    try:
        from concurrent.futures import ThreadPoolExecutor as _TPE
        with _TPE(max_workers=16) as _ex:
            _results = list(_ex.map(_probe, pool, chunksize=32))
    except Exception:
        _results = [_probe(s) for s in pool]
    for _cat, code in _results:
        if _cat == 'missing':
            missing.append(code)
        elif _cat == 'corrupt':
            corrupt.append(code)
        elif _cat == 'stale':
            stale.append(code)
        elif _cat == 'ok':
            ok.append(code)
    return {
        'latest': latest,
        'missing': missing, 'corrupt': corrupt, 'stale': stale, 'ok': ok,
        'counts': {'missing': len(missing), 'corrupt': len(corrupt),
                   'stale': len(stale), 'ok': len(ok), 'total': len(pool)},
    }


# DM-844：失败重试冷却窗口（T341 原值，语义未变）
_FAILED_TTL = 4 * 3600


def _cache_state(code, meta, max_age_hours=24):
    """缓存三态：把「真新鲜」与「失败冷却中」彻底分开。

    DM-844（2026-12-06）病灶：失败分支写的是 `{'updated': 尝试时间, 'failed': True}`，
    而本函数原先对 failed 条目直接套 4h TTL **返回 True** ⇒ 「抓取失败」被 cache_status
    计成「已缓存」。实测：cached=5382/5386 而文件末行 99.9% 停在 11-30~12-02
    （全库只有 5 只到 12-04）。后果有二：
      1) 界面/接口谎报数据新鲜度（用户以为已是最新，其实差 2 个交易日）；
      2) 用户手动点「缓存/增量更新」也被 failed 条目骗过 → 直接判「全部数据已是最新」，
         手动修复通道被自己堵死（这是本 bug 最难受的地方）。
    DM-098 的零磁盘 stat 设计保持不变（仍是 meta 判断优先，仅补一次 exists 兜底）。

    返回：
      'fresh'    成功写入（无 failed 标记）且未超 max_age_hours —— 真新鲜，可跳过
      'cooldown' 本轮失败未满 _FAILED_TTL（T341 防死循环重试）—— 暂不重试，但**不算新鲜**
      'stale'    该重拉（无文件 / 上次失败且冷却已过 / 超过 TTL）
    """
    info = meta.get(code) or {}
    now = time.time()
    updated = info.get('updated') or 0
    attempt = info.get('attempt') or updated
    path = _cache_path(code, compressed=False)
    try:
        exists = os.path.exists(path)
    except OSError:
        exists = False

    if not exists:
        return 'cooldown' if (attempt and now - attempt < _FAILED_TTL) else 'stale'
    # DM-099：meta 有记录但文件被删/损坏时不能误判"新鲜"（否则永不重拉，
    #   选股时 _load_cached_kline 返回 None 静默 skip）——上面 exists 已兜底。
    if info.get('failed'):
        return 'cooldown' if (attempt and now - attempt < _FAILED_TTL) else 'stale'
    if updated > 0:
        return 'fresh' if (now - updated) < max_age_hours * 3600 else 'stale'

    # 无 updated 记录（老数据/异常写入）：回退文件检查
    try:
        # T341：按**行数**判定（原按字节数 <3000 ≈ 60 行，会把新股 25 行全部判不新鲜 → 无限重拉）。
        #   10 行是下限（更少说明文件损坏/无数据）。
        with open(path, 'rb') as _f:
            if sum(1 for _ in _f) < 10:
                return 'stale'
        mtime = os.path.getmtime(path)
    except OSError:
        return 'stale'
    return 'fresh' if (now - mtime) < max_age_hours * 3600 else 'stale'


def _is_cache_fresh(code, meta, max_age_hours=24):
    """缓存是否**真新鲜**。

    DM-844：failed 条目一律不算新鲜（原先按 4h TTL 返回 True，等于把失败认成新鲜）。
    批量作业请用 _cache_skippable 判断「是否该跳过」，否则冷却期内的失败条目会被
    每轮重试（T341 的防死循环意图会被破坏）。
    """
    return _cache_state(code, meta, max_age_hours) == 'fresh'


def _cache_skippable(code, meta, max_age_hours=24):
    """后台批处理是否应跳过：真新鲜，或失败冷却未满 _FAILED_TTL。

    与 _is_cache_fresh 的差别只在这里：冷却中的失败条目「不新鲜、但也不该马上重试」。
    自动缓存 worker / 选股前置分流用它（保留 T341）；
    用户手动触发的全量/增量缓存用 _is_cache_fresh（无视冷却、直接重抓）。
    """
    return _cache_state(code, meta, max_age_hours) in ('fresh', 'cooldown')


def _fetch_and_cache_single(code, days=250, stop_flag='cache'):
    """获取并缓存股票数据（T305：先校验完整性——缺失则完整拉取，完整则增量）。

    DM-845（2026-12-06）：新增 stop_flag 参数——原实现两处停止检查都硬编码读
    `_stop_flags.get('selection')`，而该标志的**常态语义是 True=选股空闲**
    （api_selection_stop 与生成器 finally 都置 True，api_selection_run 开始时置 False）。
    结果：进程内只要跑过一次选股（含 MCP 选股工具），`selection` 就停在 True，
    此后**任何**缓存任务（cache_start / 自动缓存 / 启动检查）每只都在第一个检查点
    立即 return False → 整轮 0 成功。实测对照（_audit/probe_stopflag_hypothesis.py）：
      刚重启 done=27/success=26（96.3%）→ POST /api/selection/stop 后 done=631/success=0
    每只 7.5~24ms（根本没联网），40 秒扫完 5359 只，且只留一条整轮 warning。
    修法：让调用方声明自己受哪个标志控制——
      · 手动全量/增量缓存、后台自动缓存、启动检查 → 'cache'
      · 选股任务内的缓存线程                      → 'selection'
    """
    mark_scan_thread()  # R1：批量缓存 worker，遵守限速（让路给交互请求）
    from .stock_service import get_history_kline, _cache_kline_pool
    # T305（2026-10-26）：先校验数据完整性 —— 本地 CSV <500 行（T300 事故缩水 / 新股未缓存）则拉
    # 完整历史补齐；否则增量拉近期。这样「完整缓存 + 增量更新」自动切换，缩水的数据会被自愈。
    _path = _cache_path(code, compressed=False)
    _existing = 0
    if os.path.exists(_path):
        try:
            _existing = sum(1 for _ in open(_path, 'rb'))
        except Exception:
            _existing = 0
    _need_full = _existing < 500
    # P0-1 远程快速路径：线上历史K线（DM-043：bs 缓存已弃用，改走 stock_service）
    try:
        # DM-098：停止检查点（模块级函数，只查 flag——停止后不再发起新网络请求）
        # DM-845：改读调用方声明的 stop_flag（原来硬编码 'selection' → 跑过选股后缓存永久秒失败）
        if _stop_flags.get(stop_flag):
            return False
        # DM-078 修复：原 `get_history_kline(code, pool=_cache_kline_pool())` 不传日期 → 全量分页 10s+/只 × 全市场
        # ≈ 网络被占 13 小时（实测 5000 只排队）。缓存更新只需近期数据：
        # 传 [今天-days, 今天] 区间，腾讯 begin=start_date 短区间秒回（R3 修复），每只 ≤3s。
        if _need_full:
            df = get_history_kline(code, ktype='day', no_cache=True, pool=_cache_kline_pool())      # 完整历史
        else:
            end_d = datetime.now().strftime('%Y-%m-%d')
            start_d = (datetime.now() - timedelta(days=days)).strftime('%Y-%m-%d')
            df = get_history_kline(code, start_d, end_d, ktype='day', pool=_cache_kline_pool())
        # T341：门槛 60 → 10 —— 北交所 920 段新股真实历史只有 9~56 根（实测 920176=67、
        #   920025=25、920285=9），原 60 条门槛把它们全部判死 → 文件不落盘 →
        #   cache_health 判 missing → 每次启动全量重建 → 永远失败死循环。
        #   <60 根的股票存下来也进不了选股（_load_cached_kline 仍要 ≥60 才能算 MA60），
        #   但 K线页可查、且不再无限重试。
        if df is not None and len(df) >= 10:
            import pandas as pd
            rows = df.to_dict('records')
            df = pd.DataFrame([{
                'date': r['date'], 'open': r['open'], 'high': r['high'],
                'low': r['low'], 'close': r['close'], 'volume': r['volume'],
                'amount': r.get('amount', 0), 'turn': r.get('turn', 0),
            } for r in rows])
            _save_cached_kline(code, df, precompute=True)
            log.info(f"  ├─ [缓存·线上] {code}: {len(df)}条（远程 K线，含额/换手）")
            return True
    except Exception as e:
        log.warning(f"  ├─ [缓存·线上失败] {code}: {e} → 回退原数据源")
    # 结束日期设为昨天，确保只获取完整的收盘数据
    end = (datetime.now() - timedelta(days=1)).strftime('%Y%m%d')
    start = (datetime.now() - timedelta(days=days)).strftime('%Y%m%d')
    # DM-098：停止检查点——回退源请求前也检查（停止后不再发起新请求）
    # DM-845：同上，改读 stop_flag
    if _stop_flags.get(stop_flag):
        return False
    try:
        log.info(f"  ├─ [缓存] {code}: 获取{days}天数据 ({start} ~ {end})")
        t0 = time.time()
        if _need_full:
            df = get_history_kline(code, ktype='day', no_cache=True, pool=_cache_kline_pool())      # 完整历史
        else:
            df = get_history_kline(code, start, end, pool=_cache_kline_pool())
        elapsed = (time.time() - t0) * 1000

        if df is not None and len(df) >= 10:
            _save_cached_kline(code, df, precompute=True)
            _tag = '' if len(df) >= 60 else '（历史不足60根，仅存档不参与选股）'
            log.info(f"  │   ✓ [缓存成功] {code}: {len(df)}条数据, {elapsed:.0f}ms{_tag}")
            return True
        else:
            log.warning(f"  │   ✗ [缓存失败] {code}: 数据不足 ({len(df) if df is not None else 0}条)")
    except Exception as e:
        log.error(f"  │   ✗ [缓存异常] {code}: {e}")
    return False


def _incremental_append(code, new_df):
    import pandas as pd
    """增量追加新数据到缓存"""
    csv_path = _cache_path(code, compressed=False)

    existing_df = None
    try:
        if os.path.exists(csv_path):
            existing_df = pd.read_csv(csv_path, encoding='utf-8')
    except Exception:
        pass

    if existing_df is None or len(existing_df) == 0:
        # 没有旧数据，直接保存新数据
        log.info(f"  ├─ [增量] {code}: 无旧数据，直接保存")
        return _save_cached_kline(code, new_df, precompute=True)

    # 检查现有缓存的time列格式
    first_time = str(existing_df['time'].iloc[0]) if len(existing_df) > 0 else ''
    if not (len(first_time) == 10 and first_time[4] == '-'):
        # time列格式异常（是索引而不是日期），删除旧缓存，重新获取
        log.warning(f"  ⚠ [增量] {code}: 现有缓存time列格式异常，重新获取完整数据")
        try:
            with _cache_write_lock:
                os.remove(csv_path)
        except:
            pass
        return False  # 返回False，让调用者重新获取完整数据

    # 合并数据，去重
    new_df = new_df.copy()
    if 'date' in new_df.columns:
        new_df['time'] = new_df['date'].astype(str).str[:10]
    elif 'time' not in new_df.columns:
        log.warning(f"  ⚠ [增量] {code}: 新数据缺少日期列")
        return False

    existing_times = set(existing_df['time'].astype(str))
    new_rows = new_df[~new_df['time'].isin(existing_times)]

    if len(new_rows) == 0:
        log.info(f"  ├─ [增量] {code}: 无新数据需要追加")
        return True  # 没有新数据需要追加

    # 合并并重新计算指标
    log.info(f"  ├─ [增量] {code}: 追加{len(new_rows)}条新数据")
    combined = pd.concat([existing_df[['time', 'open', 'high', 'low', 'close', 'volume']], new_rows[['time', 'open', 'high', 'low', 'close', 'volume']]], ignore_index=True)
    combined = combined.sort_values('time').reset_index(drop=True)

    return _save_cached_kline(code, combined, precompute=True)


def _analyze_from_cache(stock, enabled_strategies, exclude_st=True, fund_map=None, ktype='day', industry_map=None):
    """从缓存分析股票，使用预计算的指标。
    exclude_st: 排雷过滤（剔除 ST/*ST/退市风险）。
    fund_map: 全市场财务数据 {code: {...}}，基本面策略用。
    ktype: 'day'/'week'/'month' 多周期选股（非日线从 stock_service 现拉现算）。"""
    from .selection_engine import analyze_stock, _compute_indicators
    code = stock.get('code', '')
    name = stock.get('name', '')
    try:
        # ── 排雷过滤：ST/退市风险（名称判定，零成本） ──
        if exclude_st and name:
            up = name.upper()
            if 'ST' in up or '*ST' in up or '退' in up:
                return {'skip': True, 'code': code, 'name': name}
        if ktype and ktype != 'day':
            # 多周期：从数据源现拉现算（周/月线），bs_cache 日线缓存不适用
            try:
                from .stock_service import get_history_kline
                df = get_history_kline(code, ktype=ktype)
                if df is None or df.empty:
                    return {'skip': True, 'code': code, 'name': name}
                recs = [{'time': str(k['date'])[:10], 'open': k['open'], 'high': k['high'],
                         'low': k['low'], 'close': k['close'], 'volume': k['volume']}
                        for k in df.to_dict('records')]
                # DM-078：截取最近 250 根——选股决策只看近期形态/指标，全量 6000 根
                # 的纯 Python 指标循环占死 GIL，交互请求被饿死（py-spy 实证）
                recs = recs[-250:]
                if len(recs) < 60:
                    return {'skip': True, 'code': code, 'name': name}
                # DM-123：停牌过滤——末根成交量/收盘价 0（停牌/数据异常）不入选，防 change=-100%/指标失真
                _last = recs[-1]
                if (_last.get('volume') or 0) <= 0 or (_last.get('close') or 0) <= 0:
                    return {'skip': True, 'code': code, 'name': name}
                ind = _compute_indicators(recs)
                if ind is None:
                    return {'skip': True, 'code': code, 'name': name}
                fund = (fund_map or {}).get(code)
                result = analyze_stock(code, name, recs, enabled_strategies, fund=fund, ind_override=ind)
            except Exception as e:
                log.warning(f"  ↳ {code} 多周期({ktype})失败: {e}")
                return {'skip': True, 'code': code, 'name': name}
        else:
            # 加载带预计算指标的K线数据
            kline = _load_cached_kline(code, with_indicators=True)
            if not kline:
                return {'skip': True, 'code': code, 'name': name}
            # DM-078：截取最近 250 根（同上，GIL 治理关键）
            kline = kline[-250:]
            # DM-123：停牌过滤——末根成交量/收盘价 0（停牌/数据异常）不入选
            _last = kline[-1]
            if (_last.get('volume') or 0) <= 0 or (_last.get('close') or 0) <= 0:
                return {'skip': True, 'code': code, 'name': name}
            fund = (fund_map or {}).get(code)
            result = analyze_stock(code, name, kline, enabled_strategies, fund=fund)
        if result:
            # P1-4 行业维度：结果注入行业
            if industry_map:
                ind_meta = industry_map.get(code)
                if ind_meta:
                    result['industry'] = ind_meta.get('industry', '').split(' ')[-1] if ind_meta.get('industry') else ''
            # 添加数据截止时间：从K线获取
            data_date = ''
            if ktype and ktype != 'day':
                data_date = '周线'
            else:
                last_k = kline[-1] if 'kline' in dir() and kline else None
                if last_k:
                    last_time = last_k.get('time', '')
                    if last_time and len(last_time) == 10 and last_time[4] == '-':
                        data_date = last_time
            result['data_date'] = data_date
            return {'result': result, 'code': code, 'name': name}
        return {'skip': True, 'code': code, 'name': name}
    except Exception as e:
        return {'error': str(e), 'code': code, 'name': name}
