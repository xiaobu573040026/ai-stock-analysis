# -*- coding: utf-8 -*-
"""相似股票引擎（T298 · 2026-10-22）

目标：给一只股票，在全市场里找出**走势形态相近**的同类股。
不触网——全部基于本地缓存（`data/stock_cache/*.csv` 5380 只 + `industry_cache.db` 行业），
首次构建特征索引约 20-40s，之后查询毫秒级。

特征（每只股票，取最近 LOOKBACK=120 根日线）：
  · curve      归一化收盘曲线（首日=1.0），形状比价、与绝对价位无关
  · ret_std    日收益率标准差（波动率）
  · vol_ratio  近 20 日均量 / 近 120 日均量（量能放大程度）
  · ma_pos     (close - ma20) / ma20（离均线位置）
  · rsi14      相对强弱
  · industry   证监会行业（同行业加分）

相似度（默认权重，可经 API 覆盖）：
  shape  0.50  Pearson(curve_a, curve_b)           —— 形态像不像
  vol    0.15  1 - |ln(std_a/std_b)| / 0.8         —— 波动率量级
  energy 0.10  1 - |ln(vr_a/vr_b)|                 —— 量能节奏
  trend  0.15  1 - |ma_pos_a - ma_pos_b| / 0.15    —— 趋势位置
  rsi    0.10  1 - |rsi_a - rsi_b| / 40            —— 强弱位置
  + 同行业 0.10 加分（封顶 1.0）
"""
import json
import math
import os
import threading
import time

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CACHE_DIR = os.path.join(ROOT, 'data', 'stock_cache')
INDUSTRY_DB = os.path.join(ROOT, 'data', 'industry_cache.db')
INDEX_FILE = os.path.join(ROOT, 'data', 'similar_features.json')
STOCK_LIST = os.path.join(ROOT, 'stock_list.json')   # 注意：在项目根，不在 data/（selection_cache.STOCK_LIST_FILE 同源）

LOOKBACK = 120          # 参与比对的交易日数
DTW_POOL = 320          # DTW 精算池（粗排前 N 名；全量 DTW 太慢）
MIN_BARS = 60           # 少于这个根数不进索引（新股/停牌太久）
INDEX_MAX_AGE = 6 * 3600  # 索引超过 6 小时视为过期（日线一天一变足够）

_LOCK = threading.Lock()
_BUILDING = {'on': False, 't0': 0.0, 'err': None}
_MEM = {'data': None, 't': 0.0}

# 默认权重（前端可调；总和建议 =1，行业加分另算）
DEFAULT_W = {'shape': 0.50, 'vol': 0.15, 'energy': 0.10, 'trend': 0.15, 'rsi': 0.10,
             'industry_bonus': 0.10}


# ---------------------------------------------------------------- 读数据

def _industry_map():
    """code(6位) → 行业名（证监会分类）。缺失返回空串。"""
    out = {}
    try:
        import sqlite3
        c = sqlite3.connect(INDUSTRY_DB, timeout=5)
        for code, ind in c.execute('select code, industry from industry'):
            if ind:
                out[str(code)] = str(ind)
        c.close()
    except Exception:
        pass
    return out


def _name_map():
    try:
        with open(STOCK_LIST, encoding='utf-8') as f:
            d = json.load(f)
        return {str(s.get('code')): str(s.get('name') or '') for s in d.get('stocks', [])}
    except Exception:
        return {}


def _read_tail(path, n=LOOKBACK + 40):
    """从文件尾部读 n 行（避免整份读 210MB 缓存）；返回 [(date, close, volume), ...]。

    T343（2026-11-05）：**字节/行估算从 96 修正为 320 + 不足翻倍重读**。
      病灶：缓存 CSV 含指标列（ma5/ma10/ma20/ma60/dif/dea/macd/rsi/k/d/boll 等），
      实测每行 **260~265 字节**，而原估算按 96 字节/行 ⇒ 16KB 只读到 48~62 行，
      恰好卡在 `MIN_BARS = 60` 附近 ⇒ **重建索引随机掉队**。
      实测 2026-11-05 一次重建：5280 → 4421（掉 875 只，含 000001 平安银行）。
      修法：① 每行按 320 字节预留（留 20% 余量）；② 读到行数不足 n 且还没从头读，
      就**翻倍重读**（最多 4 轮）——列数将来再变也不会掉队。
    """
    try:
        size = os.path.getsize(path)
        blk = min(size, max(16384, n * 320))
        rows = []
        for _ in range(4):
            with open(path, 'rb') as f:
                f.seek(max(0, size - blk))
                raw = f.read().decode('utf-8', 'replace')
            lines = raw.splitlines()
            if len(lines) > 1 and not lines[0].startswith('time'):
                lines = lines[1:]          # 首行可能是被截断的半个数据行
            rows = []
            for ln in lines:
                p = ln.split(',')
                if len(p) < 6 or p[0] == 'time':
                    continue
                try:
                    rows.append((p[0], float(p[4]), float(p[5])))
                except (ValueError, IndexError):
                    continue
            if len(rows) >= n or blk >= size:
                break
            blk = min(size, blk * 2)        # 行宽变大/行数不够 → 翻倍重读
        return rows[-n:]
    except Exception:
        return []


def _read_full(path):
    """读整份 CSV 的 (date, close, volume)，供 history_probe 全历史滑动窗口用。"""
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            lines = f.read().splitlines()
        rows = []
        for ln in lines[1:]:
            p = ln.split(',')
            if len(p) < 6:
                continue
            try:
                rows.append((p[0], float(p[4]), float(p[5])))
            except (ValueError, IndexError):
                continue
        return rows
    except Exception:
        return []


def _rsi(closes, period=14):
    if len(closes) < period + 1:
        return None
    diffs = np.diff(np.asarray(closes, dtype=float))
    up = np.where(diffs > 0, diffs, 0.0)
    dn = np.where(diffs < 0, -diffs, 0.0)
    au = up[:period].mean()
    ad = dn[:period].mean()
    for i in range(period, len(diffs)):
        au = (au * (period - 1) + up[i]) / period
        ad = (ad * (period - 1) + dn[i]) / period
    if ad == 0:
        return 100.0
    rs = au / ad
    return float(100.0 - 100.0 / (1.0 + rs))


def _features_from_rows(rows):
    if len(rows) < MIN_BARS:
        return None
    rows = rows[-LOOKBACK:]
    closes = np.asarray([r[1] for r in rows], dtype=float)
    vols = np.asarray([r[2] for r in rows], dtype=float)
    if closes.min() <= 0 or not np.isfinite(closes).all():
        return None
    curve = closes / closes[0]
    rets = np.diff(closes) / closes[:-1]
    ret_std = float(np.std(rets)) if len(rets) > 2 else 0.0
    if ret_std <= 0 or not math.isfinite(ret_std):
        return None
    v20 = float(np.mean(vols[-20:])) if len(vols) >= 20 else float(np.mean(vols))
    v_all = float(np.mean(vols)) or 1.0
    vol_ratio = v20 / v_all if v_all > 0 else 1.0
    ma20 = float(np.mean(closes[-20:])) if len(closes) >= 20 else float(np.mean(closes))
    ma_pos = (float(closes[-1]) - ma20) / ma20 if ma20 > 0 else 0.0
    rsi = _rsi(closes.tolist())

    # T298c（2026-10-22 用户「不完整实用」）：补「当前表现」与「形态标签」——
    # 只给相似度数字没法决策，用户要看「像的那几只现在什么状态」。
    last = float(closes[-1])
    chg5 = (last / float(closes[-6]) - 1.0) if len(closes) >= 6 else 0.0
    chg20 = (last / float(closes[-21]) - 1.0) if len(closes) >= 21 else 0.0
    return {
        # 曲线降采样到 60 点：内存减半，形态信息基本无损
        'curve': [round(float(x), 4) for x in curve[::max(1, LOOKBACK // 60)]],
        'ret_std': round(ret_std, 6),
        'vol_ratio': round(vol_ratio, 4),
        'ma_pos': round(ma_pos, 5),
        'rsi': None if rsi is None else round(rsi, 1),
        'last': round(last, 3),
        'date': rows[-1][0],
        'chg5': round(chg5, 4),
        'chg20': round(chg20, 4),
        'label': _pattern_label(chg5, chg20, vol_ratio, ma_pos, rsi),
    }


def _pattern_label(chg5, chg20, vol_ratio, ma_pos, rsi):
    """形态标签（规则型，零额外计算）—— 让用户一眼看出"这只是什么状态"。

    参考 PAST / screener 的做法：相似度只回答"像不像"，标签回答"像的那只现在在干什么"。
    规则按优先级命中（先强趋势，再震荡，最后兜底），阈值保守（避免大多数都贴同一标签）。
    """
    try:
        if chg20 >= 0.12 and vol_ratio >= 1.15:
            return '放量上攻'
        if chg20 <= -0.10 and vol_ratio >= 1.15:
            return '放量下杀'
        if chg20 >= 0.08 and vol_ratio < 0.9:
            return '缩量上涨'
        if chg20 <= -0.06 and vol_ratio < 0.85:
            return '缩量回调'
        if rsi is not None and rsi >= 72:
            return '超买区'
        if rsi is not None and rsi <= 28:
            return '超卖区'
        if abs(ma_pos) <= 0.02 and 0.8 <= vol_ratio <= 1.25:
            return '均线缠绕'
        if abs(chg20) <= 0.05:
            return '区间震荡'
    except Exception:
        pass
    return '趋势延续'


# ---------------------------------------------------------------- 索引

def index_path():
    return INDEX_FILE


def build_index(force=False):
    """全市场扫一遍缓存 → 特征索引（幂等；非 force 时若索引新鲜直接跳过）。"""
    t0 = time.time()
    ind = _industry_map()
    names = _name_map()
    feats = {}
    files = [f for f in os.listdir(CACHE_DIR) if f.endswith('.csv')] if os.path.isdir(CACHE_DIR) else []
    for fn in files:
        code = fn[:-4]
        rows = _read_tail(os.path.join(CACHE_DIR, fn))
        f = _features_from_rows(rows)
        if not f:
            continue
        f['name'] = names.get(code, '')
        f['industry'] = ind.get(code, '')
        feats[code] = f
    # T343：记下构建时的缓存写入序号，_index_fresh 用它 O(1) 判断"构建后有没有新写盘"
    try:
        from .selection_cache import cache_write_seq
        _wseq = cache_write_seq()
    except Exception:
        _wseq = -1
    payload = {'built_at': int(time.time()), 'lookback': LOOKBACK,
               'count': len(feats), 'features': feats, 'write_seq': _wseq}
    tmp = INDEX_FILE + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump(payload, fh, ensure_ascii=False, separators=(',', ':'))
    os.replace(tmp, INDEX_FILE)          # 原子替换（同 QUEUE 铁律）
    _MEM['data'] = payload
    _MEM['t'] = time.time()
    return payload, round(time.time() - t0, 1)


def _index_fresh():
    """索引是否新鲜。T343：改用**缓存写入序号**判定，不再遍历 2000 个文件。

    原实现 `os.listdir(CACHE_DIR)[:2000]` 逐只 getmtime 与索引 mtime 比：
      ① 只覆盖前 2000 个（实测 5390 个）—— 实测更新第 3000 个文件时 `_index_fresh()` 仍
         返回 True（**漏判**），索引该重建而不重建，用户查到的是旧形态；
      ② 每次请求 2000 次 stat（实测 53ms）。
    现做法：索引 payload 记 `write_seq`，与 `selection_cache.cache_write_seq()` 比。
      - 序号相同 → 构建后**没有任何写盘** → 新鲜（O(1)）
      - 序号不同 → 有写盘 → 过期
      - payload 无 `write_seq`（旧索引文件）→ 回退 mtime 判断
    兜底仍保留 6 小时 mtime 上限（进程重启后 seq 归零，靠它兜底）。
    """
    try:
        st = os.stat(INDEX_FILE)
        if time.time() - st.st_mtime > INDEX_MAX_AGE:
            return False
        d = load_index() or {}
        _wseq = d.get('write_seq')
        if _wseq is None:
            return True          # 旧索引无序号 → 交给 mtime 上限，不再逐文件扫
        try:
            from .selection_cache import cache_write_seq
            _cur = cache_write_seq()
        except Exception:
            return True
        # _cur < _wseq 说明进程重启过（seq 归零）→ 用 mtime 兜底，视为新鲜
        if _cur < _wseq:
            return True
        return _cur == _wseq
    except Exception:
        return False


def load_index():
    if _MEM['data'] is not None and time.time() - _MEM['t'] < 300:
        return _MEM['data']
    try:
        with open(INDEX_FILE, encoding='utf-8') as f:
            d = json.load(f)
        _MEM['data'] = d
        _MEM['t'] = time.time()
        return d
    except Exception:
        return None


def ensure_index_async():
    """索引缺失/过期 → 后台构建（不阻塞请求）。返回当前索引或 None。"""
    if _index_fresh():
        return load_index()
    with _LOCK:
        if _BUILDING['on']:
            return load_index()
        _BUILDING['on'] = True
        _BUILDING['t0'] = time.time()
        _BUILDING['err'] = None

    def _work():
        try:
            build_index(force=True)
        except Exception as exc:
            _BUILDING['err'] = str(exc)[:200]
        finally:
            _BUILDING['on'] = False
    threading.Thread(target=_work, daemon=True, name='similar-index').start()
    return load_index()


def status():
    d = load_index()
    building = _BUILDING['on']
    return {'ready': bool(d and d.get('features')), 'building': building,
            'building_s': round(time.time() - _BUILDING['t0'], 1) if building else 0,
            'count': (d or {}).get('count', 0),
            'built_at': (d or {}).get('built_at'),
            'built_at_str': time.strftime('%Y-%m-%d %H:%M', time.localtime((d or {}).get('built_at', 0)))
                            if (d or {}).get('built_at') else None,
            'index_file': INDEX_FILE, 'err': _BUILDING['err']}


# ---------------------------------------------------------------- 查询

def _pearson(a, b):
    n = min(len(a), len(b))
    if n < 10:
        return 0.0
    x = np.asarray(a[:n], dtype=float)
    y = np.asarray(b[:n], dtype=float)
    x = x - x.mean()
    y = y - y.mean()
    d = math.sqrt(float((x * x).sum()) * float((y * y).sum()))
    return float((x * y).sum() / d) if d > 0 else 0.0


def _dtw_similarity(a, b, band=8):
    """DTW（Sakoe-Chiba 带宽约束）→ 0..1 相似度。

    T298c（2026-10-22 用户「不完整实用」→ 对齐 GitHub 成熟做法）：Pearson 只衡量"同涨同跌"，
    对**时间轴伸缩**不敏感——同样的"圆弧底"，一个用 40 天走完、一个用 60 天，Pearson 会偏低，
    而人眼看就是同一个形态。PAST / market-sim-search / jayhormes/screener 全用 DTW，
    正是因为它允许时间轴对齐。这里用 60 点曲线 + band=8（约 ±13% 时长弹性），
    归一化后映射到 0..1（距离越小越像）。
    """
    n = min(len(a), len(b))
    if n < 10:
        return 0.0
    x = np.asarray(a[:n], dtype=float)
    y = np.asarray(b[:n], dtype=float)
    INF = float('inf')
    prev = np.full(n + 1, INF)
    prev[0] = 0.0
    for i in range(1, n + 1):
        cur = np.full(n + 1, INF)
        lo = max(1, i - band)
        hi = min(n, i + band)
        for j in range(lo, hi + 1):
            cost = abs(float(x[i - 1] - y[j - 1]))
            best = prev[j]
            if cur[j - 1] < best:
                best = cur[j - 1]
            if prev[j - 1] < best:
                best = prev[j - 1]
            cur[j] = cost + best
        prev = cur
    dist = float(prev[n]) / n          # 每步平均距离（归一化曲线，量级 ~0.0x）
    # 阈值标定（实测 2026-10-22）：0.035 过严 —— 同行业同走势的银行股 dtw 只拿 36 分；
    # 0.06 下平安银行≈68 / 光大≈72，与 pearson(85/55) 融合后综合分保持在 85 上下，
    # 与用户直觉一致（肉眼几乎重合的形态应>80）。
    return max(0.0, 1.0 - min(1.0, dist / 0.06))


def _norm_code(code):
    """接受 600036 / sh600036 / 600036.SH → 6 位纯数字；同时上报市场前缀。

    T298b（2026-10-22 实测缺陷）：原实现**无条件剥前缀**，于是 `sh000001`（上证指数）
    被剥成 `000001` 命中了**平安银行**（sz000001）—— 大盘页右键指数 → 找同类股，
    出来的是一堆银行股。指数与个股存在同号（sh000001/sz000001、sh000300/sz000300…），
    前缀必须保留用于「指数/个股」判别。
    返回 (digits, market)，market 为 '' / 'sh' / 'sz' / 'bj'。
    """
    s = str(code or '').strip().lower()
    market = ''
    for p in ('sh', 'sz', 'bj'):
        if s.startswith(p):
            market = p
            s = s[len(p):]
            break
        if s.endswith('.' + p):
            market = p
            s = s[:-(len(p) + 1)]
            break
    s = s.replace('.', '')
    return ''.join(ch for ch in s if ch.isdigit())[:6], market


# 指数号段（前缀 + 号段）—— 本地 stock_cache 只有个股，指数不参与相似匹配
_INDEX_SEGMENTS = {
    ('sh', '000'): 'index',    # 上证系列（000001 上证指数 / 000300 / 000688 / 000905 / 000016…）
    ('sz', '399'): 'index',    # 深证系列（399001 深证成指 / 399006 创业板指…）
}


def is_index_code(digits, market):
    """按「市场前缀 + 号段」判指数。无前缀时只有 sz399xxx 能确定，其它保守当个股。"""
    if not digits:
        return False
    if (market, digits[:3]) in _INDEX_SEGMENTS:
        return True
    return False



def find_similar(code, limit=20, weights=None, same_industry_only=False):
    """核心：返回 [{code,name,industry,score,dims{...},...}]，按 score 降序。

    T298c（2026-10-22 用户「查询没有结果 / 不完整实用」）四项改造：
      ① 名称三级匹配（精确 → 包含 → 简称被包含）：原实现只做精确匹配，输入「茅台」一律 404。
      ② 索引外回退：目标不在索引（新股/未入池/不足 60 根）时，用本地 CSV 现算特征返回自身画像，
         不再一律「未找到」。
      ③ DTW 精排（两阶段）：全量按 Pearson 粗排，再对前 DTW_POOL 只用 DTW 重算形态分并融合——
         DTW 能对齐时间轴伸缩，是 PAST / market-sim-search / screener 对齐的做法；全量算 DTW 太慢。
      ④ 每个结果补「当前表现」（近 5/20 日涨跌幅 + 形态标签），让用户能判断"像的那只现在能不能碰"。
    """
    d = load_index()
    if not d or not d.get('features'):
        return None, 'index_not_ready'
    feats = d['features']
    # 先判指数 —— 本地缓存只有个股，指数（sh000001 上证 / sz399006 创业板…）
    # 与个股存在同号，剥离前缀会错配（实测 sh000001 → 平安银行）。
    _digits, _mkt = _norm_code(code)
    if is_index_code(_digits, _mkt):
        return None, 'is_index'
    key = _digits
    raw_q = str(code or '').strip()

    if key not in feats and raw_q:
        cands = [(k, v) for k, v in feats.items() if v.get('name')]
        hit = None
        for k, v in cands:                      # ① 精确
            if v['name'] == raw_q:
                hit = k
                break
        if not hit:                             # ② 全名包含查询词：「银行」→ 招商银行
            for k, v in cands:
                if raw_q in v['name']:
                    hit = k
                    break
        if not hit and len(raw_q) >= 2:         # ③ 查询词包含全名：「茅台」→ 贵州茅台
            for k, v in cands:
                if v['name'] in raw_q:
                    hit = k
                    break
        if hit:
            key = hit

    if key not in feats:
        # ②③ 索引外回退 + 实时拉取回退（T301）
        if not (key and len(key) == 6):
            return None, 'not_found'
        rows = []
        try:
            rows = _read_tail(os.path.join(CACHE_DIR, key + '.csv'))
        except Exception:
            rows = []
        if not rows:
            # ③ 实时拉取回退（T301 · 2026-10-26）：缓存漏掉的股票（数据源临时失败/代理断档那次
            #    全量缓存成功率 99%，约 300 只失败）实时拉一次，拉到就现算特征参与比对。
            #    实测 sz000056：本地无 CSV，但 get_history_kline 实时拉到 7044 行（腾讯源失败、
            #    其它源成功），说明数据源已恢复 —— 实时回退能把「查不到」救回来。
            try:
                from .stock_service import get_history_kline
                df = get_history_kline(key, ktype='day', no_cache=True)
                if df is not None and len(df) >= 60:
                    rows = [(str(r['date'])[:10], float(r['close']), float(r.get('volume') or 0))
                            for r in df.to_dict('records')]
            except Exception:
                rows = []
        f = _features_from_rows(rows) if rows else None
        if f:
            ind = _industry_map().get(key, '')
            nm = _name_map().get(key, '')
            f['name'] = nm
            f['industry'] = ind
            feats = dict(feats)          # 复制，避免污染 _MEM 缓存里的索引
            feats[key] = f
        else:
            return None, 'no_local_data' if not rows else 'not_found'

    tgt = feats[key]
    w = dict(DEFAULT_W)
    if isinstance(weights, dict):
        for k, v in weights.items():
            if k in w:
                try:
                    w[k] = max(0.0, min(1.0, float(v)))
                except (TypeError, ValueError):
                    pass

    tcurve = tgt['curve']
    t_ind = tgt.get('industry') or ''
    coarse = []
    for ck, f in feats.items():
        if ck == key:
            continue
        if same_industry_only and (not t_ind or f.get('industry') != t_ind):
            continue
        shape_p = _pearson(tcurve, f['curve'])
        vol = 1.0 - min(1.0, abs(math.log(max(1e-9, f['ret_std']) / max(1e-9, tgt['ret_std']))) / 0.8)
        energy = 1.0 - min(1.0, abs(math.log(max(1e-9, f['vol_ratio']) / max(1e-9, tgt['vol_ratio']))))
        trend = 1.0 - min(1.0, abs(f['ma_pos'] - tgt['ma_pos']) / 0.15)
        if f.get('rsi') is None or tgt.get('rsi') is None:
            rsi_s = 0.5
        else:
            rsi_s = 1.0 - min(1.0, abs(f['rsi'] - tgt['rsi']) / 40.0)
        same_ind = bool(t_ind) and f.get('industry') == t_ind
        base = (w['shape'] * shape_p + w['vol'] * vol + w['energy'] * energy
                + w['trend'] * trend + w['rsi'] * rsi_s
                + (w['industry_bonus'] if same_ind else 0.0))
        coarse.append({'key': ck, 'f': f, 'shape_p': shape_p, 'vol': vol, 'energy': energy,
                       'trend': trend, 'rsi_s': rsi_s, 'same_ind': same_ind, 'base': base})

    coarse.sort(key=lambda x: -x['base'])
    # ③ 两阶段：只有前 DTW_POOL 名进入 DTW 精算（全量 DTW 约 5289*3600 次，太慢）
    pool_n = max(DTW_POOL, min(len(coarse), int(limit or 20) * 3))
    pool = coarse[:pool_n]
    shaped = []
    for r in pool:
        dtw = _dtw_similarity(tcurve, r['f']['curve'])
        shape = 0.5 * r['shape_p'] + 0.5 * dtw          # 形态 = 相关 + 时间弹性对齐 各半
        score = r['base'] - w['shape'] * r['shape_p'] + w['shape'] * shape
        f = r['f']
        shaped.append({
            'code': r['key'], 'name': f.get('name') or '', 'industry': f.get('industry') or '',
            'score': round(min(1.0, score) * 100, 1),
            'dims': {'shape': round(shape * 100, 1), 'pearson': round(r['shape_p'] * 100, 1),
                     'dtw': round(dtw * 100, 1), 'vol': round(r['vol'] * 100, 1),
                     'energy': round(r['energy'] * 100, 1), 'trend': round(r['trend'] * 100, 1),
                     'rsi': round(r['rsi_s'] * 100, 1), 'same_industry': r['same_ind']},
            'last': f.get('last'), 'ret_std': f.get('ret_std'),
            'vol_ratio': f.get('vol_ratio'), 'ma_pos': f.get('ma_pos'), 'rsi': f.get('rsi'),
            'chg5': f.get('chg5'), 'chg20': f.get('chg20'), 'label': f.get('label'),
            'date': f.get('date'),
        })
    shaped.sort(key=lambda x: -x['score'])
    out = shaped[:max(1, min(200, int(limit or 20)))]
    return {'target': {'code': key, 'name': tgt.get('name') or '', 'industry': t_ind,
                       'last': tgt.get('last'), 'ret_std': tgt.get('ret_std'),
                       'vol_ratio': tgt.get('vol_ratio'), 'ma_pos': tgt.get('ma_pos'),
                       'rsi': tgt.get('rsi'), 'date': tgt.get('date'),
                       'chg5': tgt.get('chg5'), 'chg20': tgt.get('chg20'),
                       'label': tgt.get('label'),
                       'curve': tgt['curve']},
            'weights': w, 'count': len(coarse),
            'group': _group_stats(out[:10]),
            'results': out}, None


def _group_stats(top):
    """相似群体表现统计（T298e）—— 参考 jayhormes/screener 的「同形态群体后续表现」思路：
    单看一只像不算证据，**一组像的股票现在整体在涨还是在跌**才是可用的参照。
    """
    if not top:
        return None
    vals = [x.get('chg20') for x in top if x.get('chg20') is not None]
    if not vals:
        return None
    ups = sum(1 for v in vals if v > 0)
    return {'n': len(vals), 'avg_chg20': round(sum(vals) / len(vals), 4),
            'up': ups, 'down': len(vals) - ups,
            'max_chg20': round(max(vals), 4), 'min_chg20': round(min(vals), 4)}


def find_by_pattern(label, limit=100, industry=''):
    """形态选股：扫索引里 label 匹配的股票，按近20日涨幅降序返回（零额外计算）。

    T299（2026-10-26）：用户「找同类股 ≈ 形态选股」——不用指定股票，直接选形态标签全市场筛。
    label 来自 _pattern_label（放量上攻/缩量回调/均线缠绕/超买/超卖/区间震荡/趋势延续…）。
    """
    d = load_index()
    if not d or not d.get('features'):
        return None, 'index_not_ready'
    out = []
    for ck, f in d['features'].items():
        if f.get('label') != label:
            continue
        if industry and f.get('industry') != industry:
            continue
        out.append({'code': ck, 'name': f.get('name') or '', 'industry': f.get('industry') or '',
                    'label': f.get('label'), 'chg5': f.get('chg5'), 'chg20': f.get('chg20'),
                    'vol_ratio': f.get('vol_ratio'), 'ma_pos': f.get('ma_pos'),
                    'rsi': f.get('rsi'), 'last': f.get('last'), 'date': f.get('date')})
    out.sort(key=lambda x: -(x.get('chg20') or 0))
    return {'pattern': label, 'count': len(out), 'results': out[:max(1, min(300, int(limit or 100)))]}, None


def history_probe(code, top=10, win=60):
    """历史形态回测：目标股当前 win 日形态，在它自己全历史里滑窗找最相似片段，
    统计每个片段之后 5/10/20 日的涨跌 → 回答「历史上走出这个形态后通常怎么走」。

    T299：对齐 jayhormes/screener 的预测思路。样本=自身历史，可信度取决于历史长度。
    """
    key, _mkt = _norm_code(code)
    if not key:
        return None, 'not_found'
    rows = _read_full(os.path.join(CACHE_DIR, key + '.csv'))
    if len(rows) < win + 30:
        return None, 'not_enough_history'
    closes = [r[1] for r in rows]
    if min(closes) <= 0:
        return None, 'bad_data'
    cur = np.asarray(closes[-win:], dtype=float)
    cur = cur / cur[0]
    cur_curve = cur[::max(1, win // 60)]

    # 滑动窗口：步长 5，跳过最后 win 根（就是当前形态自己）
    step = 5
    cands = []
    for i in range(0, len(closes) - win - 20, step):
        seg = np.asarray(closes[i:i + win], dtype=float)
        if seg[0] <= 0:
            continue
        seg_n = seg / seg[0]
        sim = _dtw_similarity(cur_curve, seg_n[::max(1, win // 60)])
        cands.append((sim, i))
    cands.sort(key=lambda x: -x[0])
    top_cands = cands[:max(1, min(50, int(top or 10)))]

    windows = []
    stats = {5: [], 10: [], 20: []}
    for sim, i in top_cands:
        base = closes[i + win - 1]
        if base <= 0:
            continue
        rec = {'date': rows[i + win - 1][0], 'sim': round(sim * 100, 1)}
        for n in (5, 10, 20):
            if i + win - 1 + n < len(closes):
                ret = closes[i + win - 1 + n] / base - 1.0
                rec['ret%d' % n] = round(ret, 4)
                stats[n].append(ret)
        windows.append(rec)

    periods = []
    for n in (5, 10, 20):
        v = stats[n]
        if not v:
            periods.append({'n': n, 'up': 0, 'down': 0, 'avg': 0, 'samples': 0})
            continue
        ups = sum(1 for x in v if x > 0)
        periods.append({'n': n, 'up': ups, 'down': len(v) - ups,
                        'avg': round(sum(v) / len(v), 4), 'samples': len(v)})
    nm = _name_map().get(key, '')
    tgt = _features_from_rows(rows[-LOOKBACK:])
    return {'target': {'code': key, 'name': nm, 'label': (tgt or {}).get('label'),
                       'date': rows[-1][0]},
            'windows': windows, 'periods': periods,
            'win': win, 'windows_count': len(windows)}, None


def curve_of(code):
    """单只股票的归一化曲线（前端对比图用）。"""
    d = load_index()
    if not d:
        return None
    _digits, _mkt = _norm_code(code)
    if is_index_code(_digits, _mkt):
        return None
    f = (d.get('features') or {}).get(_digits)
    if not f:
        return None
    return {'code': _digits, 'name': f.get('name'), 'curve': f.get('curve'),
            'last': f.get('last'), 'date': f.get('date'), 'industry': f.get('industry')}
