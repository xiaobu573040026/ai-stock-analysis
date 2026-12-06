# -*- coding: utf-8 -*-
"""
统一股票数据服务（stock_service.py）
══════════════════════════════════════════════════════════════
数据源可用性（实测验证）：
  ✅ hq.sinajs.cn                 — 实时行情（主要）
  ✅ qt.gtimg.cn (Tencent)       — 实时行情（备用）
  ✅ money.finance.sina.com.cn    — 历史 K 线
  ✅ vip.stock.finance.sina.com.cn — 资金流向
  ✅ datacenter-web.eastmoney.com — 龙虎榜/融资融券/股东户数/股票基本面
  ✅ akshare stock_news_em        — 新闻（东财搜索API）
  ✅ akshare stock_financial_analysis_indicator — 财务指标（新浪源）
  ❌ push2.eastmoney.com          — 被阻断
  ❌ push2his.eastmoney.com       — 被阻断

每个数据类型配置多源级联降级，确保在网络环境变化时仍可获取数据。
══════════════════════════════════════════════════════════════"""
import sys
import os
import logging
import requests
import time
import json
from datetime import datetime
from ..core.code_utils import _pure_code, _prefix_code

# 关闭 akshare 下载 K 线时的 tqdm 进度条刷屏
os.environ.setdefault('TQDM_DISABLE', '1')

log = logging.getLogger('stock-app')

LOG_SEP = "─" * 50
LOG_BORDER = "═" * 60

PARENT_DIR = os.path.join(os.path.dirname(__file__), '..', '..')

# ── 内存缓存（线程安全） ─────────────────────────────────────
import threading
from ..cache import stock_quote_cache  # TTLCache 实例，200 容量，默认 60s TTL
from .swr_cache import SWRCache  # T205：基本面快照冷路径进程级 single-flight（M113 单一真相源）

_cache = {}
_cache_time = {}
_cache_lock = threading.Lock()
# ── T157：`/api/stock/info` 缓存条目的**逐条 TTL**（缓存钉住收口）──────────────
# 病灶（T112/DM-541）：`_fetch_stock_info` 的成功分支**无条件**写 `_cache`，而读路径 TTL
# 硬编码 120s ⇒ 冷启「实时源瞬断」得到的**降级版（缺 12 个实时块键）**被钉住 ≤120s ——
# 实时源恢复后同 key 仍返回降级版，越过 TTL 才升级。用户后果：KlineQuotePanel 的
# 成交额/振幅/换手率/pe 在降级窗口内持续 `--`（这 4 项无 K 线兜底，其余 6 项由前端
# `refreshLastBar` 部分自愈）。
# 收口（T112 候选①）：降级结果写**极短 TTL**（≈5s），正常结果仍 120s；单飞不变。
# `_cache_ttl_map[key]` 缺省 = `_INFO_TTL`（仅 `info_` 系列读路径消费该表）。
_INFO_TTL = 120.0           # 富集版（含实时块）正常缓存 TTL
_INFO_DEGRADED_TTL = 5.0    # 降级版（缺实时块）极短 TTL：实时源恢复即尽快升级，不再钉满 120s
_cache_ttl_map = {}         # cache_key -> 该条目的 TTL（秒）
# ── 单飞（single-flight）：同 key 冷启动并发只真正拉一次，其余等待并复用结果 ──
# DM-170 元发现②：原「防 stampede」用 20×50ms=1s 轮询窗，远短于冷拉取耗时
# （实测 2~20s）→ 等待线程超时后各自返回 None → 上层拿到缺行情字段的结果 →
# 20 并发响应 md5>1（新旧混返）。改为 Event 门：等待方阻塞到 leader 写完缓存为止。
_inflight = {}                   # key -> threading.Event
_inflight_lock = threading.Lock()


def _single_flight(key):
    """返回 (is_leader, event)。leader 拉取完成后**必须**调 `_single_flight_done`。"""
    with _inflight_lock:
        ev = _inflight.get(key)
        if ev is not None:
            return False, ev
        ev = threading.Event()
        _inflight[key] = ev
        return True, ev


def _single_flight_done(key, ev):
    with _inflight_lock:
        _inflight.pop(key, None)
    ev.set()
CACHE_TTL = 30  # 盘中实时行情缓存（秒）
CACHE_TTL_OFFHOURS = 300  # 非交易时段缓存（秒）：盘后/节假日价格不变，5分钟刷新足够


def _cache_ttl():
    """动态 TTL：盘中 30s 高频刷新，非盘中 300s 省网络。"""
    try:
        return CACHE_TTL if is_trading_hours() else CACHE_TTL_OFFHOURS
    except Exception:
        return CACHE_TTL


# ── T186：实时行情缓存条目的**逐条 TTL**（降级钉住收口，T172/T157 家族）────────────
# 病灶：`get_realtime_data` / `get_realtime_batch` 原**无条件**用 `_cache_ttl()`（盘中 30s /
#   盘后 300s）写 `stock_quote_cache`。但腾讯挂掉走**新浪兜底档**时，快照缺
#   `market_cap`/`pe`/`turnover`/`volume_ratio`（`_parse_sina_line` 无这些键、`turnover` 恒 0）
#   ⇒ 降级值被钉满盘后 **300s**：市值/PE/换手在降级窗口内持续 `--`，腾讯恢复也要 5 分钟后才自愈。
# 收口：降级档写**极短 TTL**（15s），正常档不变。判据 `market_cap` 真值 —— 腾讯档恒含该键
#   （`_parse_tencent_line`）、新浪档无（`_parse_sina_line` 只含 13 键），与 T157 的
#   `'最新价' not in data` 同一「按 payload 形态判降级」口径。
_RT_DEGRADED_TTL = 15.0


def _rt_degraded(item):
    """实时行情 payload 是否**降级档**（缺 `market_cap` ⇒ 新浪兜底 / 腾讯字段不全）。"""
    return not (isinstance(item, dict) and item.get('market_cap'))


def _rt_ttl(item):
    """实时行情条目的逐条 TTL：降级档 15s；正常档走 `_cache_ttl()`（盘中 30s / 盘后 300s）。"""
    return _RT_DEGRADED_TTL if _rt_degraded(item) else _cache_ttl()


MAX_CACHE_SIZE = 200


def _evict_cache():
    """清理过期缓存，超过上限时清理最旧的。
    DO-041：淘汰阈值用当前动态 TTL(_cache_ttl()*2) 而非固定 CACHE_TTL*2(=60s)——
    盘后/节假日动态 TTL=300s，固定 60s 会把刚缓存的行情过早逐出，导致每次请求都重拉。"""
    now = time.time()
    with _cache_lock:
        ttl_x2 = _cache_ttl() * 2
        expired = [k for k, t in _cache_time.items() if now - t > ttl_x2]
        for k in expired:
            _cache.pop(k, None)
            _cache_time.pop(k, None)
            _cache_ttl_map.pop(k, None)
        while len(_cache) > MAX_CACHE_SIZE:
            oldest_key = min(_cache_time, key=_cache_time.get)
            _cache.pop(oldest_key, None)
            _cache_time.pop(oldest_key, None)
            _cache_ttl_map.pop(oldest_key, None)


# ── T157：`info_` 系列缓存的「逐条 TTL」读写（降级钉住收口）──────────────────
def _info_cache_peek(cache_key):
    """info 缓存读：按**条目自身 TTL**判命中（降级 5s / 正常 120s），命中返回值否则 None。

    与旧实现（硬编码 `time.time() - _cache_time < 120`）等价于富集版，但对降级版
    会在 `_INFO_DEGRADED_TTL` 秒后判定过期 ⇒ 下一次请求重新拉取并升级为富集版。
    """
    with _cache_lock:
        if cache_key in _cache:
            ttl = _cache_ttl_map.get(cache_key, _INFO_TTL)
            if time.time() - _cache_time.get(cache_key, 0) < ttl:
                return _cache[cache_key]
    return None


def _info_cache_put(cache_key, data):
    """info 缓存写：**按是否降级选 TTL** —— 缺实时块（`'最新价' not in data`）⇒ 极短 TTL。

    ⚠️ 判据 `'最新价' not in data` 与 T112/DM-541 一致：Source A 的实时块（含 `最新价`）
    只在 `get_realtime_data` 返回真值时整体 `data.update(...)`，故「缺该键」⇔ 实时源失败。
    Source B 恒含 `最新价`（正常 TTL）；Source C（akshare）无实时块 ⇒ 同样极短 TTL
    （二者都属「未富集」，不该被钉住）。
    """
    degraded = not (isinstance(data, dict) and '最新价' in data)
    ttl = _INFO_DEGRADED_TTL if degraded else _INFO_TTL
    with _cache_lock:
        _cache[cache_key] = data
        _cache_time[cache_key] = time.time()
        _cache_ttl_map[cache_key] = ttl
    return data


# ── HTTP 请求工具 ────────────────────────────────────────────
_UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
_SINA_HEADERS = {
    'User-Agent': _UA,
    'Referer': 'http://finance.sina.com.cn',
    'Accept-Encoding': 'identity',
}
_EA_HEADERS = {
    'User-Agent': _UA,
    'Referer': 'https://data.eastmoney.com/',
}
# 共享 HTTP 工具复用 data_source 的实现
from .data_source import is_scan_thread as _is_scan_thread
from .data_source import _throttle, http_get as _http_get, http_json as _http_json




def _prepare_df(df):
    import pandas as pd
    """预处理DataFrame"""
    if df is None or df.empty:
        return df
    if 'date' in df.columns:
        try:
            df['date'] = pd.to_datetime(df['date'])
        except Exception:
            pass
    df = df.reset_index(drop=True)
    # 剔除 OHLC 为负的行——数据源前复权溢出会产生负价格垃圾数据。
    # 实测腾讯 qfqmonth 接口：600519 月K 的 2001-08~2016-09 共 180 根价格为负
    # （open=-314.30 / close=-313.86），直接污染 MA250 / hist_low / 信号价格
    # （实测 hist_low 算成 -315.83，MA250 算成 90~460）。
    #
    # DM-131 更正原注释（"日K 不受影响（6016条 0 负），仅月K 链路出现"）：
    # 该前提【已不成立】——实测 600036 日K 腾讯 qfq 7023 行里 4579 行为负（65%），
    # 说明日K 同样会中招。因此在【选源阶段】加了质量门 _kline_neg_ratio
    # （负价>10% 直接判废该源换源）。本函数降级为最后兜底：只在所有源都脏时生效，
    # 届时丢行好过让负价污染指标。但要知道它的代价 —— 丢 65% 数据等于在残缺历史上回测。
    cols = [c for c in ('open', 'high', 'low', 'close') if c in df.columns]
    if cols:
        before = len(df)
        try:
            df = df[(df[cols] > 0).all(axis=1)]
            dropped = before - len(df)
            if dropped:
                log.warning(f"  ⚠ [数据清洗] 剔除 {dropped} 行负价K线（前复权溢出），{before} → {len(df)}")
        except Exception as e:
            log.warning(f"  ⚠ [数据清洗] 负价过滤异常（跳过）: {e}")
    # T297（2026-10-22）：OHLC 不变式收敛 —— 历史脏根修复（治「大盘指数解析不正常」）。
    # 实测上证 1994 年 6 根违背不变式（如 1994-02-18 open=768.13 < low=771.8），
    # 直接触发 CChan 构造降级：`CChanException: low price=771.8 is not min of [low=771.8, open=768.13, ...]`
    # 修法：low 收敛到四值最小、high 收敛到四值最大（正常行恒等，脏根被拉回合法区间，
    # 保留数据点优于剔除——1990s 指数数据本就稀少）。
    if len(cols) == 4:
        try:
            lo = df[cols].min(axis=1)
            hi = df[cols].max(axis=1)
            n_fix = int((df['low'] > lo).sum() + (df['high'] < hi).sum())
            if n_fix:
                log.info(f"  ↻ [数据清洗] 收敛 {n_fix} 处 OHLC 越界（low/high 拉回 open/close 区间，多为 1990s 历史脏根）")
                df = df.copy()
                df['low'] = lo
                df['high'] = hi
        except Exception as e:
            log.warning(f"  ⚠ [数据清洗] OHLC 收敛异常（跳过）: {e}")
    return df


# ══════════════════════════════════════════════════════════════
#  实时行情（多源：Tencent 主 → Sina 备用）
#  2026-08-17 P1 对调：实测 Tencent 302ms 最快且字段最全（市值/PE/换手/量比），
#  Sina 1.2s 且 turnover=0 无市值——由 REFRACTOR_RD 数据源矩阵决定。
# ══════════════════════════════════════════════════════════════
def get_realtime_data(code):
    """获取股票实时数据：Tencent(主) → Sina(备用)。"""
    _evict_cache()
    full_code = _prefix_code(code)
    log.info(f"{LOG_BORDER}")
    log.info(f"▶ [实时行情] 获取 {code} ({full_code})")

    cache_key = f"realtime_{full_code}"
    # ── TTLCache 命中（线程安全 LRU + 自动过期） ──
    cached = stock_quote_cache.get(cache_key)
    if cached is not None:
        log.info(f"  └─ 缓存命中 (TTLCache)")
        return cached

    # ── 单飞：同一股票并发拉取时只拉一次，其余阻塞到 leader 写完缓存 ──
    leader, ev = _single_flight(cache_key)
    if not leader:
        ev.wait(timeout=45)
        return stock_quote_cache.get(cache_key)
    try:
        # ── Source A: Tencent 实时行情（主源：字段最全，含市值/PE/换手/量比） ──
        # DM-078：retries 2→1——腾讯偶发瞬时超时不放大成 15s，快速转新浪兜底
        result = _realtime_tencent(full_code, timeout=5, retries=1)
        if result is None:
            log.warning(f"  ├─ Tencent 失败，尝试 Sina...")
            # ── Source B: Sina 实时行情（备源：保底，字段少） ──
            result = _realtime_sina(full_code)
            if result and not result.get('market_cap'):
                # Sina 无市值/PE/换手字段：腾讯补全（快速尝试 timeout=3/retries=0，
                # DM-078：原同步等腾讯默认 5s×3 重试=15s，真挂时整链白等）
                try:
                    tq = _realtime_tencent(full_code, timeout=3, retries=0)
                    if tq and tq.get('market_cap'):
                        result['market_cap'] = tq.get('market_cap', 0)
                        result['float_market_cap'] = tq.get('float_market_cap', 0)
                        result['pe'] = tq.get('pe', 0)
                        result['turnover'] = tq.get('turnover', 0)
                        result['volume_ratio'] = tq.get('volume_ratio', 0)
                except Exception:
                    pass
    finally:
        _single_flight_done(cache_key, ev)

    if result:
        # DM-122：统一返回纯 6 位 code——原返回入参原样（可能带 sh/sz 前缀），
        # AI分析页显示 sh600519 与自选/K线/大盘全站纯数字格式不一致，跳转/导出混两种格式
        result['code'] = _pure_code(code)
        stock_quote_cache.set(cache_key, result, ttl=_rt_ttl(result))   # T186：降级档短 TTL
        log.info(f"  ✓ 成功: {result.get('name', '?')} 价格={result.get('price', 0)} 来源={result.get('source', '?')}")
        return result

    log.error(f"  ✗ 所有数据源均失败")
    return None


def _parse_sina_line(line_content, full_code):
    """解析新浪行情单行内容（逗号分隔字段串），返回 dict 或 None。
    单只（_realtime_sina）与批量（_realtime_sina_batch）共用。"""
    data = line_content.split(',')
    if len(data) < 32 or not data[3] or float(data[3]) <= 0:
        return None

    price = float(data[3])
    prev_close = float(data[2]) if data[2] else 0
    change = price - prev_close if prev_close > 0 else 0
    change_pct = (change / prev_close * 100) if prev_close > 0 else 0

    return {
        'name': data[0],
        'open': float(data[1]) if data[1] else 0,
        'prev_close': prev_close,
        'price': price,
        'high': float(data[4]) if data[4] else 0,
        'low': float(data[5]) if data[5] else 0,
        'volume': float(data[8]) if data[8] else 0,
        'amount': float(data[9]) if data[9] else 0,
        'change': round(change, 2),
        'changePercent': round(change_pct, 2),
        'turnover': 0,
        'time': data[31] if len(data) > 31 else datetime.now().strftime('%H:%M:%S'),
        'source': 'Sina',
    }


def _realtime_sina(full_code):
    """Sina 实时行情接口（单只）"""
    url = f"http://hq.sinajs.cn/list={full_code}"
    try:
        r = _http_get(url, headers=_SINA_HEADERS, timeout=5)
        if r is None:
            return None
        r.encoding = 'gbk'
        data_str = r.text
        parts = data_str.split('"')
        if len(parts) < 2:
            return None
        return _parse_sina_line(parts[1], full_code)
    except Exception as e:
        log.warning(f"[实时] Sina 解析失败: {str(e)[:80]}")
        return None


def _f(p):
    """腾讯偶发返回 '4.36/538111/234859829' 组合格式（价格/量/额），取 / 前部分。
    单只（_realtime_tencent）与批量（_realtime_tencent_batch）共用。"""
    try:
        return float(str(p).split('/')[0].strip())
    except Exception:
        return 0


def _tencent_decode_response(raw):
    """DM-036 编码修复：腾讯按请求头返回不同编码（带 Accept-Encoding: identity → UTF-8 响应），
    旧代码硬编码 gbk 把 UTF-8 字节按 GBK 解 → 名称全乱码（自选列表"涓婅瘉鎸囨暟"可见）。
    智能解码：先 UTF-8 后 GBK（腾讯可能随服务器/时段切换编码）。单只/批量响应共用。"""
    try:
        return raw.decode('utf-8').strip()
    except UnicodeDecodeError:
        return raw.decode('gbk', errors='replace').strip()


def _parse_tencent_line(line_content, full_code):
    """解析腾讯行情单行内容（~ 分隔字段串），返回 dict 或 None。
    单只（_realtime_tencent）与批量（_realtime_tencent_batch）共用。
    v_sz000001="51~平安银行~000001~..." → line_content 为引号内字段串。"""
    parts = line_content.split('~')
    if len(parts) < 45:
        return None
    name = parts[1]
    price = _f(parts[3])
    prev_close = _f(parts[4])
    if price <= 0:
        return None
    open_p = _f(parts[5])
    high = _f(parts[33]) if len(parts) > 33 else 0   # DM-050：腾讯 33/34 恒有值；原 41/42 fallback 是不可达死代码且语义混淆 → 清理
    low = _f(parts[34]) if len(parts) > 34 else 0
    volume = _f(parts[6]) * 100  # Tencent 单位是手
    amount = _f(parts[37]) * 1e4 if len(parts) > 37 and parts[37] else 0   # DM-049：腾讯 part[37] 单位是万元 → 转元（原未换算致成交额小 1 万倍）
    change = price - prev_close
    change_pct = (change / prev_close * 100) if prev_close > 0 else 0

    # 审计修正(DM-033)：腾讯 [44]=A股流通市值（实测 601390=886亿/600594=30.43亿 均正确）；
    # [46][47] 并非股本字段（此前误用致总股本错误），总股本改由东财 F10 REG_CAPITAL 提供，
    # 流通股本 = 流通市值/现价 在前端计算。
    market_cap = _f(parts[44]) * 1e8 if len(parts) > 44 and parts[44] else 0   # A股流通市值（元）
    # 动态市盈率：腾讯 [52] 稳定（[39] 部分股票空，实测 601390/000001 均 [39]空 [52]有值）
    pe_ttm = _f(parts[52]) if len(parts) > 52 and parts[52] else (_f(parts[39]) if len(parts) > 39 and parts[39] else 0)
    turnover = _f(parts[38]) if len(parts) > 38 else 0                           # 换手率(%)
    volume_ratio = _f(parts[49]) if len(parts) > 49 else 0                       # 量比

    return {
        'name': name,
        'open': open_p,
        'prev_close': prev_close,
        'price': price,
        'high': high,
        'low': low,
        'volume': volume,
        'amount': amount,
        'change': round(change, 2),
        'changePercent': round(change_pct, 2),
        'turnover': turnover,
        'volume_ratio': volume_ratio,
        'market_cap': market_cap,
        'float_market_cap': market_cap,
        'pe': pe_ttm,
        # DM：腾讯 time 原始格式 '20260817161440'（YYYYMMDDHHMMSS），统一格式化为 'YYYY-MM-DD HH:mm:ss'
        'time': _fmt_tencent_time(parts[30]) if len(parts) > 30 and parts[30] else datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'source': 'Tencent',
    }


def _realtime_tencent(full_code, timeout=5, retries=2):
    """Tencent 实时行情接口（单只）。timeout/retries 可调低用作「快速补字段」场景。"""
    url = f"http://qt.gtimg.cn/q={full_code}"
    try:
        r = _http_get(url, headers={'User-Agent': _UA, 'Referer': 'http://stockpage.10jqka.com.cn/'}, timeout=timeout, retries=retries)
        if r is None:
            return None
        # v_sz000001="51~平安银行~000001~..." → 提取引号内字段串，解析复用 _parse_tencent_line
        text = _tencent_decode_response(r.content)
        s = text.find('"')
        e = text.rfind('"')
        if s == -1 or e <= s:
            return None
        return _parse_tencent_line(text[s + 1:e], full_code)
    except Exception as e:
        log.warning(f"[实时] Tencent 解析失败: {str(e)[:80]}")
        return None


def _fmt_tencent_time(raw):
    """腾讯时间串 '20260817161440' → '2026-08-17 16:14:40'；非 14 位数字原样返回。"""
    if not raw:
        return ''
    s = str(raw).strip()
    if len(s) == 14 and s.isdigit():
        return f'{s[0:4]}-{s[4:6]}-{s[6:8]} {s[8:10]}:{s[10:12]}:{s[12:14]}'
    if len(s) == 8 and s.isdigit():
        return f'{s[0:4]}-{s[4:6]}-{s[6:8]}'
    return s


# ══════════════════════════════════════════════════════════════
#  批量实时行情（R1 性能：favorites prices 原串行 20 只 ≈44s → 批量 <1.5s）
#  腾讯批量(主) → 新浪批量(兜底) → 逐只 get_realtime_data(限量)
#  指数代码（sh000001 等）腾讯/新浪批量同样支持
# ══════════════════════════════════════════════════════════════
def _realtime_tencent_batch(full_codes, timeout=8, retries=2):
    """腾讯批量行情：一次 HTTP 拉多只，返回 {full_code: result}（响应中缺失的 code 不在结果里）。
    URL: http://qt.gtimg.cn/q=sh600519,sz000001,...（逗号拼接）
    响应多行 `v_sh600519="...";` 每行一只，按 ; 分行、找 v_xxx= 前缀提取，
    字段解析复用 _parse_tencent_line（含 DM-036 智能解码 + 组合价格 _f 处理）。
    timeout/retries 可调低（DM-078：批量行情快速失败转新浪兜底）。"""
    if not full_codes:
        return {}
    url = f"http://qt.gtimg.cn/q={','.join(full_codes)}"
    try:
        # 批量一次 HTTP 只过一次 _throttle
        r = _http_get(url, headers={'User-Agent': _UA, 'Referer': 'http://stockpage.10jqka.com.cn/'}, timeout=timeout, retries=retries)
        if r is None:
            return {}
        text = _tencent_decode_response(r.content)
        out = {}
        for seg in text.split(';'):
            seg = seg.strip()
            if not seg or '"' not in seg:
                continue
            head = seg.split('=', 1)[0].strip()      # v_sh600519
            if not head.startswith('v_'):
                continue
            fc = head[2:]
            if fc not in full_codes:                 # 只收请求过的代码，防响应串位
                continue
            s = seg.find('"')
            e = seg.rfind('"')
            if s == -1 or e <= s:
                continue
            item = _parse_tencent_line(seg[s + 1:e], fc)
            if item:
                out[fc] = item
        return out
    except Exception as e:
        log.warning(f"[实时] Tencent 批量失败: {str(e)[:80]}")
        return {}


def _realtime_sina_batch(full_codes, timeout=8, retries=2):
    """新浪批量行情（腾讯批量的兜底）：返回 {full_code: result}。
    URL: http://hq.sinajs.cn/list=sh600519,sz000001,...
    响应多行 `var hq_str_sh600519="...";`，字段解析复用 _parse_sina_line。
    timeout/retries 可调低（DM-078：批量行情快速失败）。"""
    if not full_codes:
        return {}
    url = f"http://hq.sinajs.cn/list={','.join(full_codes)}"
    try:
        r = _http_get(url, headers=_SINA_HEADERS, timeout=timeout, retries=retries)
        if r is None:
            return {}
        r.encoding = 'gbk'
        out = {}
        for seg in r.text.split(';'):
            seg = seg.strip()
            if not seg or '"' not in seg:
                continue
            head = seg.split('=', 1)[0].strip()      # var hq_str_sh600519
            if 'hq_str_' not in head:
                continue
            fc = head.split('hq_str_')[-1].strip()
            if fc not in full_codes:
                continue
            s = seg.find('"')
            e = seg.rfind('"')
            if s == -1 or e <= s:
                continue
            item = _parse_sina_line(seg[s + 1:e], fc)
            if item:
                out[fc] = item
        return out
    except Exception as e:
        log.warning(f"[实时] Sina 批量失败: {str(e)[:80]}")
        return {}


def get_realtime_batch(codes, max_fallback=5):
    """批量实时行情：缓存命中 → 腾讯批量(主) → 新浪批量(兜底) → 逐只 get_realtime_data(限量防慢)。

    R1 性能：原 favorites prices 串行 20 只 ×(0.2s 全局 throttle + 网络往返) ≈ 44s，
    批量一次 HTTP 拉全量 → <1.5s。单批 ≤40 只（URL 长度安全），超出自动分批。

    返回 {full_code: result_dict}；逐只结果写入与单只路径共享的 _cache
    （key=realtime_{full_code}），后续 /api/stock/detail 等单只请求可直接命中缓存。
    max_fallback: 批量两源均缺失时逐只兜底的数量上限（0=不逐只兜底，防慢）。
    """
    if not codes:
        return {}
    _evict_cache()
    full_codes, seen = [], set()
    for c in codes:
        fc = _prefix_code(str(c).strip())
        if fc and fc not in seen:
            seen.add(fc)
            full_codes.append(fc)
    if not full_codes:
        return {}

    t0 = time.time()
    results = {}

    # ── 1) 新鲜缓存直接命中（与单只路径 get_realtime_data 共享 TTLCache） ──
    pending = []
    for fc in full_codes:
        ck = f'realtime_{fc}'
        hit = stock_quote_cache.get(ck)
        if hit is not None:
            results[fc] = hit
        else:
            pending.append(fc)

    def _accept(fc, item):
        if not item:
            return
        # DM-099：统一 code 为纯 6 位——原实现存 fc（sh600519），与单只路径（600519）
        # 共用 realtime_{fc} 缓存，命中时 code 字段随首写路径变化（前端回拼请求不稳定）
        item['code'] = ''.join(ch for ch in fc if ch.isdigit())
        results[fc] = item
        stock_quote_cache.set(f'realtime_{fc}', item, ttl=_rt_ttl(item))   # T186：降级档短 TTL

    # ── 2) 腾讯批量主源（每批一次 HTTP / 一次 throttle） ──
    BATCH_SIZE = 40
    missing = []
    for i in range(0, len(pending), BATCH_SIZE):
        chunk = pending[i:i + BATCH_SIZE]
        # DM-078：timeout 8→4、retries 2→1——偶发网络抖动（腾讯瞬时超时）不再被
        # 3 次重试放大成 24s+，快速失败转新浪兜底（新浪快且稳，兜底链路完整）
        got = _realtime_tencent_batch(chunk, timeout=4, retries=1)
        for fc in chunk:
            item = got.get(fc)
            if item:
                _accept(fc, item)
            else:
                missing.append(fc)

    # ── 3) 新浪批量兜底（仅对腾讯批量缺失的代码再发一次批量） ──
    if missing:
        left = []
        for i in range(0, len(missing), BATCH_SIZE):
            chunk = missing[i:i + BATCH_SIZE]
            got = _realtime_sina_batch(chunk, timeout=4, retries=1)
            for fc in chunk:
                item = got.get(fc)
                if item:
                    _accept(fc, item)
                else:
                    left.append(fc)
        missing = left

    # ── 4) 逐只兜底（限量防慢；get_realtime_data 自带缓存 + 单只多源级联） ──
    fallback_ok = 0
    if missing and max_fallback:
        for fc in missing[:max_fallback]:
            item = get_realtime_data(fc)
            if item:
                results[fc] = item
                fallback_ok += 1

    cached_n = len(full_codes) - len(pending)
    log.info(f"[批量行情] 请求 {len(full_codes)} 只（缓存命中 {cached_n}，批量拉取 {len(pending)}）"
             f" → 成功 {len(results)} 只（逐只兜底 {fallback_ok}）耗时 {(time.time() - t0) * 1000:.0f}ms")
    return results


# ══════════════════════════════════════════════════════════════
#  股票基本信息（多源：datacenter-web → Sina 实时构造 → akshare）
# ══════════════════════════════════════════════════════════════
def get_stock_info(code):
    """股票基本信息：内存缓存 + 并发单飞（DM-170 元发现②）。

    冷 key 高并发时原实现**无任何并发保护** —— 20 个线程各自跑完整多源链
    （datacenter-web → 实时 → push2 → akshare）：① 外网负载 ×N（实测冷拉 ~20s）；
    ② 结果不一致（部分线程的 `get_realtime_data` 单飞等待窗超时而拿不到行情字段
    → 响应体少 12 个字段）→ 20 并发响应 md5>1。这里加「单飞」：同 key 只有第一个
    线程真正拉取，其余阻塞等待并复用其写入缓存的结果。
    """
    cache_key = f"info_{code}"
    # T157：按条目 TTL 判命中（降级 5s / 正常 120s），避免降级结果被钉住 120s。
    hit = _info_cache_peek(cache_key)
    if hit is not None:
        return hit

    leader, ev = _single_flight(cache_key)
    if not leader:
        ev.wait(timeout=45)
        with _cache_lock:
            hit = _cache.get(cache_key)
        return hit if hit is not None else {}
    try:
        return _fetch_stock_info(code)
    finally:
        _single_flight_done(cache_key, ev)


# ── M13：push2 增值源「失败熔断」（进程内，无跨进程状态） ──────────────
# M11 已把 push2 从 retries=2(两次重试白等 ~3.6s) 降到单次(~0.8s)，但当前网络下该源
# 被 WAF 恒拦 → **每次冷启仍白花 ~0.8s**（M11 实测 push2 段 808ms）。此处加一个进程内
# 熔断：push2 失败后 _PUSH2_FAIL_TTL 秒内**直接跳过**该调用（省掉整段网络往返）；TTL
# 过期后首次调用自动重试，成功即清标记（源恢复即复活）。push2 是增值源非主数据，
# 跳过等价于"本次失败"——市净率仍由 BPS 兜底、市值由实时/财报源覆盖。
_push2_last_fail_ts = 0.0
_push2_breaker_lock = threading.Lock()
_PUSH2_FAIL_TTL = 300.0   # 秒；与既有数据源熔断档位(600s)同量级偏短，兼顾源恢复后快速复活


def _push2_breaker_open():
    """熔断是否打开（打开=TTL 内仍跳过 push2 调用）。"""
    with _push2_breaker_lock:
        return _push2_last_fail_ts > 0 and (time.time() - _push2_last_fail_ts) < _PUSH2_FAIL_TTL


def _push2_mark_fail():
    global _push2_last_fail_ts
    with _push2_breaker_lock:
        _push2_last_fail_ts = time.time()


def _push2_mark_ok():
    global _push2_last_fail_ts
    with _push2_breaker_lock:
        _push2_last_fail_ts = 0.0


# ── T173：push2 增值源被 WAF 恒拦时，`行业` 走本地缓存兜底 ────────────────────
def _fill_industry(data, pure):
    """`行业` 缺失时用本地行业缓存补一档（`industry_cache`：baostock 全市场 5558 只，7 天 TTL，**零网络**）。

    病灶（T173 真链路实测）：push2 的 `f127` 是本机**唯一在线**的行业源，实测 8 只标的
    （600036/600000/000001/000858/300750/688981/920819/430047）**行业恒缺**（0/8）⇒
    KlineQuotePanel 的「所属行业」行 `v-if` **永远不渲染**、`FavoritesView.loadDetail` 里
    「行业兜底」分支（`detail.basic_info['行业']`）**永不触发**（死路径）。
    这里补的是「离线本就可得」的那一档：缓存有值即填，无值保持缺省（前端统一显 `--`）。
    """
    if not isinstance(data, dict):
        return data
    if data.get('行业') or data.get('所属行业'):
        return data
    try:
        from . import industry_cache
        ind = industry_cache.get_industry(pure)
        if ind:
            data['行业'] = ind
    except Exception:
        pass
    return data


def _is_bj_code(pure):
    """北交所代码段：43xxxx/83xxxx/87xxxx/88xxxx（旧码）与 920xxx（新码）。"""
    return str(pure or '').startswith(('4', '8', '920'))


def _fill_share_fields(data, pure, fund=None):
    """T191：北交所（43/83 旧码 + 920 新码）`总股本 / 流通股 / 行业` 三键恒缺的收口。

    根因两层：① 唯一在线源 push2（f84 总股本 / f85 流通股 / f127 行业）在本机被 WAF 恒拦；
    ② `industry_cache`（baostock）**不含任何北交所代码** ⇒ T173 的本地行业兜底对这批股无效。
    这里改用东财 F10 的**真值**（`REG_CAPITAL`→总股本、`LISTED_A_SHARES`→流通股、
    `INDUSTRYCSRC1`→行业）**只补缺失键**：已给不覆盖、取不到不伪造（保持 `--`）。
    **不派生**：`流通股` 取东财股本结构真值，**不用** `流通市值 ÷ 现价`（会把总股本冒充流通股，DM-608）。
    **只对北交所代码触发** —— 主板/创业板走既有链路，不给冷启多加 datacenter-web 往返（M11 / T173）。
    """
    if not isinstance(data, dict) or not _is_bj_code(pure):
        return data
    if data.get('总股本') and data.get('流通股') and (data.get('行业') or data.get('所属行业')):
        return data                       # 三键齐 ⇒ 零请求
    try:
        if fund is None:
            from .data_source import get_stock_fundamental
            fund = get_stock_fundamental(pure) or {}
        if not data.get('总股本') and _share_positive(fund.get('total_share')):
            data['总股本'] = fund['total_share']
        if not data.get('流通股') and _share_positive(fund.get('circulate_share')):
            data['流通股'] = fund['circulate_share']
        if not (data.get('行业') or data.get('所属行业')) and fund.get('industry'):
            data['行业'] = fund['industry']
    except Exception:
        pass
    return data


def _share_positive(v):
    """股数值有效性：非空且 > 0（`0` 是 Source B 的占位，视为缺）。"""
    try:
        return v is not None and float(v) > 0
    except Exception:
        return False


def _fetch_stock_info(code):
    """（原 get_stock_info 主体）多源级联：datacenter-web → Sina 实时 → akshare。"""
    log.info(f"{LOG_BORDER}")
    log.info(f"▶ [基本信息] 获取 {code}")

    cache_key = f"info_{code}"
    # T157：与 get_stock_info 同口径，按条目 TTL 判命中（降级 5s / 正常 120s）。
    _hit = _info_cache_peek(cache_key)
    if _hit is not None:
        log.debug("  └─ 缓存命中")
        return _hit

    pure = _pure_code(code)

    # ── Source A: datacenter-web 东财数据中心（丰富基本面） ──
    try:
        url = 'https://datacenter-web.eastmoney.com/api/data/v1/get'
        p = {
            'reportName': 'RPT_LICO_FN_CPD',
            'columns': 'ALL',
            'filter': f'(SECURITY_CODE="{pure}")',
            'pageNumber': '1', 'pageSize': '1',
            'sortColumns': 'REPORTDATE', 'sortTypes': '-1',   # DM-049：强制最新报告期排前（缺省排序不稳定会拿错期）
            'source': 'WEB', 'client': 'WEB',
        }
        d = _http_json(url, params=p, headers=_EA_HEADERS, timeout=10)
        if d and (d.get('result') or {}).get('data'):
            r = d['result']['data'][0]
            data = {
                '股票简称': r.get('SECURITY_NAME_ABBR', ''),
                'SECURITY_CODE': r.get('SECURITY_CODE', ''),
                'BASIC_EPS': r.get('BASIC_EPS', ''),
                'TOTAL_OPERATE_INCOME': r.get('TOTAL_OPERATE_INCOME', ''),
                'PARENT_NETPROFIT': r.get('PARENT_NETPROFIT', ''),
                'WEIGHTAVG_ROE': r.get('WEIGHTAVG_ROE', ''),
                'YSTZ': r.get('YSTZ', ''),
                'SJLTZ': r.get('SJLTZ', ''),
                'UPDATE_DATE': str(r.get('UPDATE_DATE', ''))[:10],
                'REPORTDATE': str(r.get('REPORTDATE', ''))[:10],
                'source': 'datacenter-web',
            }
            # 补充实时行情数据（DM-091：腾讯主源含 换手率/市值/PE，之前未透出 → 行情面板显示 --）
            rt = get_realtime_data(code)
            if rt:
                data.update({
                    '最新价': rt.get('price', 0),
                    '昨收': rt.get('prev_close', 0),
                    '今开': rt.get('open', 0),
                    '最高': rt.get('high', 0),
                    '最低': rt.get('low', 0),
                    '涨跌额': rt.get('change', 0),
                    '涨跌幅': rt.get('changePercent', 0),
                    '成交量': rt.get('volume', 0),
                    '成交额': rt.get('amount', 0),
                    '振幅': round(((rt.get('high', 0) - rt.get('low', 0)) / rt.get('prev_close', 1) * 100), 2) if rt.get('prev_close', 0) > 0 else 0,
                    '换手率': rt.get('turnover', 0),
                    '总市值': rt.get('market_cap', 0),
                    '流通市值': rt.get('float_market_cap', 0) or rt.get('market_cap', 0),
                    'pe': rt.get('pe', 0),
                })
            # DM-091：补全 市净率/总股本/流通股/行业（东财 push2 实时，akshare stock_individual_info_em 已反爬失效；
            # 失败不影响主结果）
            try:
                _secid = ('1.' if str(pure).startswith('6') else '0.') + str(pure)
                _pu = ('https://push2.eastmoney.com/api/qt/stock/get?secid=' + _secid +
                       '&fields=f57,f58,f84,f85,f116,f117,f127,f162,f167,f168')
                # M11：push2 是「补市净率/股本/行业」的增值源，非主数据。实测被 WAF 拦时
                # 默认 retries=2 → 3 次尝试（含 0.4s/0.8s 退避）白等 ~3.6s（占冷启 80%），
                # 且失败后 市净率 仍由下方 BPS 兜底、市值由实时/财报源覆盖。故降为**单次**
                # （retries=0 + timeout=4），把 WAF 态下的白等从 ~3.6s 压到 ~0.4s；
                # 源正常时仍一次命中、字段不变。
                # M13：失败熔断——TTL 内直接跳过（WAF 恒拦常态下省掉每次冷启 ~0.8s）。
                if _push2_breaker_open():
                    _r = {}
                    log.debug("  ├─ push2 熔断中，跳过增值源调用")
                else:
                    _d = _http_json(_pu, headers=_EA_HEADERS, timeout=4, retries=0)
                    _r = (_d or {}).get('data') or {}
                    if _r:
                        _push2_mark_ok()
                    else:
                        _push2_mark_fail()
                # 东财 f167 市净率/f168 换手率 为 ×100 整数（58 → 0.58）
                if _r.get('f167') not in (None, '-', '--'):
                    try: data['市净率'] = round(float(_r['f167']) / 100, 2)
                    except Exception: pass
                if _r.get('f84') not in (None, '-', '--'):
                    data['总股本'] = _r['f84']
                if _r.get('f85') not in (None, '-', '--'):
                    data['流通股'] = _r['f85']
                if _r.get('f127'):
                    data['行业'] = _r['f127']
                if data.get('总市值') in (None, '', '--', 0) or _r.get('f116') not in (None, '', '--', 0):
                    # DM-118：东财 f116=总市值 强制覆盖——原"总市值为 0 才补"逻辑从不触发，
                    # 因腾讯 market_cap 实为流通市值（恒非 0），导致 KlineQuotePanel "总市值=流通市值" 两行同值
                    data['总市值'] = _r.get('f116', data.get('总市值'))
                if data.get('流通市值') in (None, '', '--', 0) and _r.get('f117'):
                    data['流通市值'] = _r['f117']
                # DM-111：东财 push2 偶发被 WAF 拦截（f167 市净率拿不到）时，用新浪财务
                # BPS（每股净资产）兜底计算：市净率 = 最新价 / BPS（实测康希诺 85.62/19.94≈4.29）
                if data.get('市净率') in (None, '', '--', 0):
                    # M11：优先用**本次财报行自带**的 BPS（东财 RPT_LICO_FN_CPD 同一行就含 BPS，
                    # 实测 600000=22.63 / 000001=24.13）→ 市净率=最新价/BPS，零额外网络；
                    # 原实现直接调 get_stock_fundamental，其内部又打 2 次 datacenter-web
                    # （RPT_LICO_FN_CPD 与刚拉过的完全重复 + RPT_F10_BASIC_ORGINFO，实测 ~0.7s）。
                    # 仅当本行 BPS 缺失时才回落多源，保持既有兜底链不变。
                    try:
                        _bps = r.get('BPS')
                        if _bps in (None, '', '--', 0):
                            from .data_source import get_stock_fundamental
                            _fund = get_stock_fundamental(pure) or {}
                            _bps = _fund.get('bps')
                        _px = data.get('最新价') or 0
                        if _bps and _px > 0:
                            data['市净率'] = round(_px / float(_bps), 2)
                            log.info(f"  ✓ 市净率 BPS 兜底: {data['市净率']} (px={_px} bps={_bps})")
                    except Exception:
                        pass
            except Exception:
                pass
            _fill_share_fields(data, pure)   # T191：北交所三键兜底（东财 F10 真值；仅北交所触发）
            _fill_industry(data, pure)   # T173：行业兜底（本地缓存，零网络）
            _info_cache_put(cache_key, data)
            log.info(f"  ✓ datacenter-web: {len(data)} 个字段")
            return data
    except Exception as e:
        log.warning(f"  ├─ datacenter-web 失败: {str(e)[:80]}")

    # ── Source B: Sina 实时数据构造基本信息 ──
    try:
        rt = get_realtime_data(code)
        if rt and rt.get('price', 0) > 0:
            data = {
                '股票简称': rt.get('name', ''),
                '最新价': rt.get('price', 0),
                '昨收': rt.get('prev_close', 0),
                '今开': rt.get('open', 0),
                '最高': rt.get('high', 0),
                '最低': rt.get('low', 0),
                '涨跌额': rt.get('change', 0),
                '涨跌幅': rt.get('changePercent', 0),
                '成交量': rt.get('volume', 0),
                '成交额': rt.get('amount', 0),
                '振幅': round(((rt.get('high', 0) - rt.get('low', 0)) / rt.get('prev_close', 1) * 100), 2) if rt.get('prev_close', 0) > 0 else 0,
                '换手率': rt.get('turnover', 0),
                '市盈率-动态': rt.get('pe', 0) or '--',
                '市净率': '--',
                '总股本': 0,
                '流通股': 0,
                '总市值': rt.get('market_cap', 0),
                '流通市值': rt.get('float_market_cap', 0) or rt.get('market_cap', 0),
                'source': 'Sina实时',
            }
            # DM-111：Sina 分支同样用 BPS 兜底市净率
            try:
                from .data_source import get_stock_fundamental
                _fund = get_stock_fundamental(pure) or {}
                _bps = _fund.get('bps')
                _px = data.get('最新价') or 0
                if _bps and _px > 0:
                    data['市净率'] = round(_px / float(_bps), 2)
            except Exception:
                pass
            # 退市股市值口径兜底：名称以「退」结尾（退市整理期/终止上市命名规则），
            # 总股本/流通股本就缺（Source B 硬编码 0），此时腾讯残留的 market_cap 快照
            # 与总股本=0 自相矛盾（实测「天龙退」总股本 0 却总市值 2400 万）→ 市值一并归 0，
            # 前端 `formatAmount` 对 0 显 `--`，与总股本 `--` 口径一致，不再同屏矛盾。
            if str(data.get('股票简称', '')).rstrip().endswith('退'):
                data['总市值'] = 0
                data['流通市值'] = 0
            _fill_share_fields(data, pure)   # T191：北交所三键兜底（东财 F10 真值；仅北交所触发）
            _fill_industry(data, pure)   # T173：行业兜底（本地缓存，零网络）
            _info_cache_put(cache_key, data)
            log.info(f"  ✓ Sina 实时构造: {data['股票简称']}")
            return data
    except Exception as e:
        log.warning(f"  ├─ Sina 实时构造失败: {str(e)[:80]}")

    # ── Source C: akshare stock_individual_info_em ──
    try:
        import akshare as ak
        df = ak.stock_individual_info_em(symbol=pure)
        if df is not None and not df.empty:
            data = {}
            for _, row in df.iterrows():
                data[row.iloc[0]] = row.iloc[1]
            data['source'] = 'akshare'
            _fill_share_fields(data, pure)   # T191：北交所三键兜底（东财 F10 真值；仅北交所触发）
            _fill_industry(data, pure)   # T173：行业兜底（本地缓存，零网络）
            _info_cache_put(cache_key, data)
            log.info(f"  ✓ akshare: {len(data)} 个字段")
            return data
    except Exception as e:
        log.warning(f"  ├─ akshare 失败: {str(e)[:80]}")

    log.error(f"  ✗ 所有数据源均无法获取数据")
    return {}


# ══════════════════════════════════════════════════════════════
#  历史 K 线数据（多源：Sina K线 → Sina 分页K线 → datacenter-web）
# ══════════════════════════════════════════════════════════════
def _agg_from_day(df_day, ktype='month'):
    """日K 聚合为周/月K。

    2026-10-09（待办 T-7）：月K 原本直接请求数据源，但三源都不给力——
    腾讯 fqkline 对 day/week/month 全线 HTTP 501（WAF 拦截，实测三次全 501）、
    sina 不提供月K、akshare 常被东财限流；即便腾讯通，其 qfqmonth 在
    2001-2016 段返回负价（-314，前复权溢出，实测 180 行）。
    改为用日K 本地聚合：日K 有多源冗余 + 磁盘缓存（data/stock_cache/），
    聚合结果无复权溢出。
    实测 600519：日K 6016 条 → 月K 302 条，首条 2001-08-31 open=34.51（真实发行价），
    0 条负价，比腾讯月K 的 122 条正价段更完整。

    聚合口径：open=区间首、high=区间最大、low=区间最小、close=区间末、volume=区间和。
    """
    import pandas as pd
    if df_day is None or df_day.empty:
        return None
    cols = [c for c in ('date', 'open', 'high', 'low', 'close', 'volume') if c in df_day.columns]
    if len(cols) < 6:
        return None
    x = df_day[cols].copy()
    x['date'] = pd.to_datetime(x['date'])
    x = x.set_index('date').sort_index()
    # pandas 3.x 只认 'ME'（'M' 已废弃报 ValueError）；周线用 'W-FRI' 对齐自然周
    rule = 'W-FRI' if ktype == 'week' else 'ME'
    agg = x.resample(rule).agg({
        'open': 'first', 'high': 'max', 'low': 'min',
        'close': 'last', 'volume': 'sum',
    }).dropna(subset=['open', 'close'])
    if agg.empty:
        return None
    # 2026-10-09（端到端一致性测试发现）：resample 的标签是【区间右边界】（月末/周五），
    # 对未走完的区间会标出未来日期 —— 实测当月最后一根标成 `2026-10-31`，而当天是 10-09，
    # 用户看到 K 线 X 轴出现"未来的日期"会困惑。
    # 改用**区间内最后一个实际交易日**作为标签（与日K/原生周K 的口径一致）。
    # 注意：赋值 index 时必须保留 .name，否则后续 reset_index() 列名会变成 'index' 而不是 'date'。
    _last_days = x.index.to_series().resample(rule).last()
    _new_idx = pd.to_datetime(_last_days.reindex(agg.index).values)
    _new_idx.name = agg.index.name or 'date'
    agg.index = _new_idx
    out = agg.reset_index()
    out.attrs['source'] = f'{df_day.attrs.get("source", "?")}·{ktype}聚合'
    log.info(f"  ✓ [{ktype}聚合] 日K {len(df_day)} 条 → {ktype} {len(out)} 条")
    return out


def get_history_kline(code, start_date=None, end_date=None, ktype='day', no_cache=False, pool=None):
    """获取历史K线数据 - 多源降级。个股/指数通用。

    ktype: 'day' 日线 / 'week' 周线 / 'month' 月线（透传各数据源周期参数）
    no_cache: True 时跳过 5 分钟内存缓存强制读源（缠论实时重算用，保证盘中最新价进入分析）
    """
    import pandas as pd

    ktype = ktype if ktype in ('day', 'week', 'month') else 'day'

    # 后台预取基本面（5 分钟节流），AI 提问时直接命中缓存
    prefetch_fundamental(code)

    cache_key = f"history_{ktype}_{code}_{start_date}_{end_date}"
    if not no_cache:
        with _cache_lock:
            if cache_key in _cache:
                cache_age = time.time() - _cache_time.get(cache_key, 0)
                if cache_age < 300:
                    # DM-117：返回副本防调用方原地改列污染全局缓存（miss 路径同样存引用，副本隔离）
                    return _cache[cache_key].copy()

    full_code = _prefix_code(code)
    is_index = full_code.startswith('sh000') or full_code.startswith('sz399')

    # 2026-10-09（待办 T-7）：月K 改走「日K 本地聚合」。
    # 原因：月K 三源全不可靠（腾讯 fqkline 全线 501、sina 无月K、akshare 被限流），
    # 且腾讯月K 自身有前复权溢出（2001-2016 段返回 -314 负价，实测 180 行）。
    # 日K 有多源冗余与磁盘缓存，聚合结果完整且干净（实测 302 条 vs 腾讯正价段 122 条）。
    if ktype == 'month':
        try:
            df_day = get_history_kline(code, start_date, end_date, ktype='day', no_cache=no_cache)
            df = _agg_from_day(df_day, 'month')
            if df is not None and not df.empty:
                df = _prepare_df(df)
                if start_date:
                    df = df[df['date'] >= pd.to_datetime(start_date)]
                if end_date:
                    df = df[df['date'] <= pd.to_datetime(end_date)]
                df = df.reset_index(drop=True)
                with _cache_lock:
                    _cache[cache_key] = df
                    _cache_time[cache_key] = time.time()
                log.info(f"  ✓ K线: {code} {len(df)} 条 来源={df.attrs.get('source', '?') if hasattr(df, 'attrs') else '?'}")
                return df.copy()
            log.warning(f"  ⚠ [月K聚合] 日K 不可用，回退原生月K请求: {code}")
        except Exception as e:
            log.warning(f"  ⚠ [月K聚合] 异常（回退原生月K请求）: {type(e).__name__}: {e}")

    if is_index:
        df = _get_index_kline(full_code, start_date, end_date, ktype)
    else:
        df = _get_stock_kline(full_code, start_date, end_date, ktype, pool=pool)

    if df is not None and not df.empty:
        df = _prepare_df(df)
        with _cache_lock:
            _cache[cache_key] = df
            _cache_time[cache_key] = time.time()
        log.info(f"  ✓ K线: {code} {len(df)} 条 来源={df.attrs.get('source', '?') if hasattr(df, 'attrs') else '?'}")
        return df.copy()

    log.error(f"  ✗ 所有数据源均无法获取历史数据: {code}")
    return pd.DataFrame()


# ══════════════════════════════════════════════════════════════
#  T268：末根 K 线日「轻探针」（detail 的 data_date 专用）
# ══════════════════════════════════════════════════════════════
# 病灶（真链路实测 2026-10-19，冷启动单请求）：`GET /api/stock/detail/430047` **26.2s**、
#   `830799` 10.5s —— 大头花在 `_stock_data_date` 为了拿一个**日期**而走
#   `get_history_kline(code)` 的**全量三源链**：
#     · 三源并发（tencent/akshare/sina）+ 每源 `http_get(retries=2, timeout=10)`
#       ⇒ 单源最坏 3×10s + 退避 ≈ 31s，整链 `as_completed(timeout=30)`；
#     · 链上还有「等腾讯 3s grace」；
#     · 三源共享 `_kline_pool`（6 worker）—— 冷启动时批量刷新先把 worker 占满，
#       交互请求只能排队（实测 sina 那一源直到 +23s 才返回，日志见 T268 报告）。
#   而 detail 的 data_date **只需要「末根 bar 在哪一天」**：
#     · **与复权口径无关**（末根日期在前复权/不复权下完全相同）⇒ 单一源足够；
#     · 只要最后 1 根 ⇒ `datalen=5`（接口返回最近 5 根，载荷 ~400B 而非 1900 行）。
#   故新增本探针：单源（新浪，实测 sh/sz/bj 全段含 43/83 旧码都返回末根）+ 单次尝试
#   （retries=0）+ 硬墙钟（`result(timeout=)`）+ **独占小线程池**（不与批量刷新抢 6 个 worker）。
#   实测：430047 2.56s→2025-09-30 / 830799 0.68s→2025-04-30 / 920047 0.53s→2026-10-16 /
#   600036 0.55s→2026-10-16 / 300029 0.33s→2026-07-09（与旧链口径逐字一致）；
#   301569（新股，三源皆空）0.40s→''（取不到就当取不到，不编造）。
_DATE_MEMO_TTL = 30.0
_date_memo = SWRCache(ttl=_DATE_MEMO_TTL, max_age=_DATE_MEMO_TTL,
                      name='last-bar-date', max_entries=256)
_DATE_PROBE_POOL = None
_DATE_PROBE_LOCK = threading.Lock()


def _date_probe_pool():
    """末根日期探针专用小池（4 worker）—— 与 `_kline_pool`（6 worker，批量刷新共用）隔离。"""
    global _DATE_PROBE_POOL
    if _DATE_PROBE_POOL is None:
        with _DATE_PROBE_LOCK:
            if _DATE_PROBE_POOL is None:
                from concurrent.futures import ThreadPoolExecutor
                _DATE_PROBE_POOL = ThreadPoolExecutor(max_workers=4,
                                                      thread_name_prefix='dateprobe')
    return _DATE_PROBE_POOL


def get_last_bar_date(code, timeout=6.0):
    """T268：只取「末根 K 线日」（个股口径），**不取价格**、不跑三源链。

    返回 'YYYY-MM-DD' 或 ''（取不到/超时）。**只缓存取到的日期**（成功档 30s）：
    「取不到」一律不写缓存（源故障期不许把失败钉住 —— DM-373 / T264 同口径），
    故「新股当日刚出 bar」这类形态不会被 30s 负缓存遮蔽。
    """
    pure = _pure_code(code)
    if not pure:
        return ''
    hit = _date_memo.peek(pure)
    if hit:
        age = _date_memo.age(pure)
        if age is not None and age < _DATE_MEMO_TTL:
            return hit
    fut = None
    try:
        fut = _date_probe_pool().submit(_sina_kline, _prefix_code(code),
                                        datalen=5, ktype='day',
                                        timeout=timeout, retries=0)
        df = fut.result(timeout=timeout + 1.5)
    except Exception as e:          # 超时 / 源异常 / 池拒绝 —— 一律「取不到」
        if fut is not None:
            fut.cancel()
        log.warning(f"[LastBarDate]   ↳ 末根日探针未取到 {code}: {type(e).__name__}")
        return ''
    if df is None or getattr(df, 'empty', True):
        return ''
    try:
        col = 'date' if 'date' in df.columns else ('time' if 'time' in df.columns else None)
        if not col:
            return ''
        d = str(df[col].iloc[-1])[:10]
    except Exception:
        return ''
    # 形状校验：非 'YYYY-MM-DD' 一律当取不到（防把异常串当日期下发）
    if len(d) == 10 and d[4] == '-' and d[7] == '-':
        _date_memo.put(pure, d, ttl=_DATE_MEMO_TTL)
        return d
    return ''


# DM-111：数据源失败日志降噪——同一进程内某源首次失败打 WARNING，后续降为 DEBUG
# （如腾讯 WAF 拦截 501 时每只股票刷一条，22 只就 22 条噪音；新浪/akshare 兜底正常时无需反复告警）
_source_failed = set()

def _source_warn(name, msg):
    if name in _source_failed:
        log.debug(f"  ⚠ [{name}] {msg}")
    else:
        _source_failed.add(name)
        log.warning(f"  ⚠ [{name}] {msg}")

def _source_ok(name):
    _source_failed.discard(name)


# ══════════════════════════════════════════════════════════════
#  数据源熔断（2026-10-09 · 待办 T-9）
# ══════════════════════════════════════════════════════════════
# 背景：腾讯 fqkline 因 WAF 长期返回 HTTP 501、akshare 被东财限流（日志累计 2000+ 次
# ConnectionError），两者每次 K 线请求都失败。但调度层仍会提交它们的任务、并让 sina
# 先完成后为腾讯多等 3 秒 grace → 每次请求白等约 3 秒（实测总耗时 3.7s，sina 本身仅 ~0.3s）。
#
# 与 _source_warn/_source_ok 的区别：那两个只管日志降噪（避免刷屏），不影响调度。
# 这层管调度：连续失败达到阈值 → 冷却期内不提交该源、也不为它等 grace。
_source_fail_cnt = {}
_source_cooldown_until = {}
_SRC_FAIL_THRESHOLD = 3      # 连续失败 3 次触发
_SRC_COOLDOWN_SEC = 600      # 冷却 10 分钟（WAF 拦截通常持续数分钟到数十分钟）
_src_lock = threading.Lock()


def _src_available(name):
    """该源当前是否可用（未处于熔断冷却期）。"""
    with _src_lock:
        return time.time() >= _source_cooldown_until.get(name, 0)


def _src_report(name, ok, code='', kind='error'):
    """上报一次源调用结果，驱动熔断状态。

    ⚠️ DM-161 修复（P0 双保险）：**非法代码导致的"无数据"不计入熔断**。
    实测事故链：全角数字 '６０００３６' 因 `\\d` 宽松通过路由校验
    → 进数据源 → 必然查不到 → 连续 3 次"无数据" → **熔断 600 秒**
    → 全部请求走慢源 → synthesize 从 13s 变 152s。
    即"一个非法输入拖慢整个系统 10 分钟"。
    路由层已修（`[0-9]{6}`），这里再加一道：即使有别的路径漏进非法代码，
    也只记日志、不熔断 —— **数据源的健康不能用非法查询来判定**。
    """
    if not ok and code:
        try:
            from ..core.code_utils import _valid_code, _pure_code
            if not _valid_code(_pure_code(code)):
                log.warning(f'  ⚠ [熔断保护] {code!r} 不是合法代码，'
                            f'本次失败不计入 {name} 的熔断计数')
                return
        except Exception:
            pass
    # ── DM-841（2026-12-06）：合法标的的「无数据 / 质量不合格」不计入源健康 ────────
    # 病灶（实测）：_task 的三条失败路径（异常 / 数据不足 / 负价质量门）原先共用同一个
    #   `_src_report(name, False, code=...)` ⇒ 熔断器把「这个标的本源就没有数据」当成
    #   「这个数据源坏了」。批量扫描新股（920 段 356 只、688 段 609 只，sina 无历史）时
    #   连续 3 只即熔断主源 600s ⇒ 其后**全部**个股降到腾讯(501)/akshare(限流) ⇒ 一只都抓不到。
    #   实测证据（backend-20261206.log）：05:48 akshare 熔断、05:56 腾讯 501、05:59 akshare
    #   再熔断；同期 /api/selection/cache_progress 显示 done=1672、**success=0**，
    #   且 data/cache_meta.json 里 3395 只「文件行数>=500（数据完好）」被标 failed —— 自动缓存
    #   整轮空转、每 4h 重来一次，用户侧表现为全站 K 线变慢。
    # 与 DM-161（非法代码不计入）同一原则的自然延伸：**源的健康只能用「请求是否成功」
    #   判定，不能用「某个标的是否有数据」判定**。
    # 口径：kind='error'（网络失败/超时/HTTP 错误/抛异常）才计熔断计数；
    #   kind='empty'（该源对该标的返回空/不足）与 kind='quality'（该标的负价污染）只记日志。
    if not ok and code and kind != 'error':
        log.debug(f'  · [熔断计数豁免] {name} {kind} {code}（标的自身问题，不计入源健康）')
        return
    with _src_lock:
        if ok:
            _source_fail_cnt.pop(name, None)
            _source_cooldown_until.pop(name, None)
        else:
            n = _source_fail_cnt.get(name, 0) + 1
            _source_fail_cnt[name] = n
            # M5 修复（2026-10-12）：冷却必须可「重新武装」。
            # 原条件 `n >= 阈值 and name not in _source_cooldown_until` 只在【首次】武装时为真——
            # `_source_cooldown_until[name]` 仅在本函数的 ok 分支被删除，冷却过期后 key 仍残留
            # ⇒ 第一次 600s 冷却一过，后续失败**永不重臂** ⇒ 腾讯（WAF 恒 501）被**每次请求**
            # 重新提交、每次冷拉都白等 ~2–3s grace（M5 实测 pull 3643ms vs sina 自身 1517ms）。
            # 改为：达阈值即刷新冷却窗口（源恢复时由上方 ok 分支清零；日志仅在「由不可用→可用
            # 状态」转变时打一次，避免每 600s 一次的重臂刷屏）。
            _now = time.time()
            if n >= _SRC_FAIL_THRESHOLD:
                _was_inactive = _source_cooldown_until.get(name, 0) <= _now
                _source_cooldown_until[name] = _now + _SRC_COOLDOWN_SEC
                if _was_inactive:
                    log.warning(f"  ⚡ [熔断] 数据源 {name} 连续 {n} 次无数据，"
                                f"{_SRC_COOLDOWN_SEC}s 内跳过该源（恢复正常后自动解除）")


def _src_state():
    """当前熔断状态（排查用）。"""
    now = time.time()
    with _src_lock:
        return {n: round(until - now) for n, until in _source_cooldown_until.items() if until > now}


# 2026-10-09（资源泄漏修复）：K线三源并发改用【模块级共享线程池】。
# 原实现每次调用 `ThreadPoolExecutor(max_workers=3)` 新建池，配 `shutdown(wait=False)`——
# 实测 400 次混合请求后进程句柄 264→416（+152）、线程 13→22。
# 原因：每次新建池会创建 worker 线程 + 每任务一个 Future（含 threading.Event），
# 而 wait=False 不等待在跑的任务，这些对象在线程结束前无法回收。
# 共享池只建一次，worker 复用，Future 在任务完成后即释放。
_KLINE_POOL = None
_KLINE_POOL_LOCK = threading.Lock()


def _kline_pool():
    """懒加载共享线程池（首次调用时创建，避免 import 期起线程）。"""
    global _KLINE_POOL
    if _KLINE_POOL is None:
        with _KLINE_POOL_LOCK:
            if _KLINE_POOL is None:
                from concurrent.futures import ThreadPoolExecutor
                # 6 worker：三源 × 2 只股票并发不缺档；不设上限会与 Flask 线程叠加过多
                _KLINE_POOL = ThreadPoolExecutor(max_workers=12, thread_name_prefix='kline')   # T332：6→12（监控页并发扫 30+ 只）
    return _KLINE_POOL


# ── T338（2026-11-05）：缓存专用独立线程池 ──
# 病灶：自动缓存（5000+ 只）× 每请求 3 源并发，与交互请求共用 `_KLINE_POOL`(12)——
#   6 个缓存 worker × 3 源 = 18 > 12 ⇒ 池被占满，页面 K线/缠论/相似股全部排队超时。
# 解法：缓存任务走本池（独立 6 worker），交互请求仍用 `_KLINE_POOL`，两条通道互不抢占。
_CACHE_KLINE_POOL = None
_CACHE_KLINE_POOL_LOCK = threading.Lock()


def _cache_kline_pool():
    """缓存任务专用池（与交互池隔离）。"""
    global _CACHE_KLINE_POOL
    if _CACHE_KLINE_POOL is None:
        with _CACHE_KLINE_POOL_LOCK:
            if _CACHE_KLINE_POOL is None:
                from concurrent.futures import ThreadPoolExecutor
                _CACHE_KLINE_POOL = ThreadPoolExecutor(max_workers=3, thread_name_prefix='kline-cache')   # T338：6→3（GIL 让路）
    return _CACHE_KLINE_POOL


def _kline_neg_ratio(df):
    """K线负价行占比（0.0~1.0）。非 DataFrame / 无 OHLC 列 / 空表 → 0.0（不当异常处理）。

    DM-131：用于【源级质量门】—— 前复权溢出会让某个源的整段历史价格为负。
    与 _prepare_df 的行级过滤不同：那一层只能把坏行丢掉，
    实测 600036 腾讯 qfq 被丢 4579/7023 行（65%），而同一天新浪源 5873 行全干净。
    即"脏源 + 丢行"产出的是**残缺样本**，回测在残缺历史上找最优配方，
    比直接换干净源更糟。所以这里在【选源阶段】就判废。
    """
    if df is None or not hasattr(df, 'columns') or len(df) == 0:
        return 0.0
    cols = [c for c in ('open', 'high', 'low', 'close') if c in df.columns]
    if len(cols) < 4:
        return 0.0
    try:
        sub = df[cols]
        bad = (sub <= 0).any(axis=1)
        return float(bad.sum()) / float(len(sub))
    except Exception:
        return 0.0


# 负价占比超过此阈值 → 判定该源不可用，换下一个源（DM-131 实测阈值）
# 依据：真实行情不可能有 10% 以上负价；前复权溢出是整段污染，会达 60%~100%。
# 单点坏数据（偶发1~2 行）不触发，避免因个别脏点否掉一个好源。
_KLINE_NEG_RATIO_MAX = 0.10


# ── T331（2026-10-29）：sina 本地前复权源 ──────────────────────────────────
# 病灶：腾讯 fqkline 被反爬（HTTP 501，换域名后仍会因频率封禁复现）；
#      东财 push2his 连接被断（RemoteDisconnected，akshare 同源同错）⇒ 只剩 sina 单源且不复权。
# 解法：sina K线（不复权）+ sina `qfq.js` 因子 → 本地算前复权。
#      实测 600036：除权日跳空 -1.78% → 复权后 +0.91%（填权，合理）；茅台 -3.59% → -1.30%。
#      成本：K线 0.6~4s + 因子 0.1~0.4s，无第三方依赖、无频率封禁。
_SINA_QFQ_CACHE = {}          # {full_code: (ts, [(date, factor)...] 降序)}
_SINA_QFQ_LOCK = threading.Lock()   # T332：并发 12 时防同 key 重复拉取 / 半初始化
_SINA_QFQ_TTL = 3600.0        # 因子一天至多变一次，缓存 1 小时


def _sina_qfq_factors(full_code, timeout=6):
    """sina 前复权因子，降序 [(date, factor)]。响应形如
    `var sh600036qfq={"total":32,"data":[{"d":"2026-07-10","f":"1.0"},...]}`。
    语义：某日 d 的前复权价 = 不复权价 / factor(d)，
    factor(d) = 降序遍历里「第一个 date <= d」的因子（早于全部除权日则用最早那条）。"""
    now = time.time()
    hit = _SINA_QFQ_CACHE.get(full_code)
    if hit and now - hit[0] < _SINA_QFQ_TTL:
        return hit[1]
    try:
        r = _http_get(f'https://finance.sina.com.cn/realstock/company/{full_code}/qfq.js',
                     headers=_SINA_HEADERS, timeout=timeout, retries=1)
        if r is None:
            return []
        try:
            r.encoding = 'gbk'
        except Exception:
            pass
        txt = r.text or ''
        i, j = txt.find('{'), txt.rfind('}')
        if i < 0 or j <= i:
            return []
        import json as _json
        data = (_json.loads(txt[i:j + 1]) or {}).get('data') or []
        fs = []
        for x in data:
            d, f = x.get('d'), x.get('f')
            if d and f:
                try:
                    fs.append((str(d)[:10], float(f)))
                except (TypeError, ValueError):
                    continue
        fs.sort(reverse=True)
        if fs:
            _SINA_QFQ_CACHE[full_code] = (now, fs)
        return fs
    except Exception as e:
        log.debug(f'[sina-qfq] {full_code} 因子失败: {str(e)[:60]}')
        return []


def _sina_qfq_kline(full_code, start_date=None, end_date=None, ktype='day'):
    """sina 不复权 K线 + 本地前复权（除法口径）。任何环节失败都退回不复权，不阻断主链。"""
    df = _sina_kline(full_code, start_date, end_date, ktype=ktype)
    if df is None or len(df) <= 10:
        return df
    fs = _sina_qfq_factors(full_code)
    if not fs:
        df.attrs['source'] = '新浪K线(不复权·无因子)'
        return df
    try:
        import pandas as pd
        fdf = pd.DataFrame(fs, columns=['fdate', 'factor'])
        fdf['_d'] = pd.to_datetime(fdf['fdate'], errors='coerce')
        fdf = fdf.dropna(subset=['_d']).sort_values('_d')
        if fdf.empty:
            return df
        work = df.copy()
        work['_d'] = pd.to_datetime(work['date'], errors='coerce')
        merged = pd.merge_asof(work.sort_values('_d'), fdf[['_d', 'factor']], on='_d', direction='backward')
        # 早于所有除权日 → 用最早那条因子
        merged['factor'] = merged['factor'].fillna(float(fdf['factor'].iloc[0]))
        n_adj = 0
        for col in ('open', 'high', 'low', 'close'):
            if col in merged.columns:
                base = merged[col].astype(float)
                merged[col] = base / merged['factor']
                n_adj += 1
        merged = merged.drop(columns=['_d', 'factor']).reset_index(drop=True)
        # T332：复权质量门 —— 并发限流时偶发因子异常会算出负价，宁可退回不复权也不出脏数据
        _cl = merged['close'].astype(float)
        if len(_cl) and (_cl < 0).mean() > 0.10:
            log.warning(f'  [sina-qfq] {full_code} 复权后负价 {(_cl < 0).mean()*100:.0f}% → 退回不复权')
            df.attrs['source'] = '新浪K线(不复权·复权异常回退)'
            return df
        merged.attrs['source'] = '新浪K线(前复权·本地计算)'
        merged.attrs['raw_neg_ratio'] = 0.0          # 前复权后恒正，跳过源质量门
        merged.attrs['qfq_factors'] = len(fs)
        log.debug(f'[sina-qfq] {full_code} {len(merged)} 行 × {len(fs)} 因子，复权列 {n_adj} 个')
        return merged
    except Exception as e:
        log.warning(f'  [sina-qfq] {full_code} 复权失败，退回不复权: {str(e)[:70]}')
        df.attrs['source'] = '新浪K线(不复权·复权失败)'
        return df


def _get_stock_kline(full_code, start_date=None, end_date=None, ktype='day', pool=None):
    """个股历史K线：Sina/腾讯/akshare 三源并发拉取，任一成功立即返回
    （DM-043：移除本地 bs_cache 依赖，性能靠多线程并发而非本地缓存）

    DM-131：新增源级质量门 —— 负价占比 >10% 的源直接判废（见 _kline_neg_ratio），
    不再让脏数据流到 _prepare_df 被行级过滤成残缺样本。
    """
    from concurrent.futures import as_completed
    pure = _pure_code(full_code)
    period_map = {'day': 'daily', 'week': 'weekly', 'month': 'monthly'}

    def _task(name, fn):
        try:
            df = fn()
            if df is not None and len(df) > 10:
                # DM-131：源级质量门。负价占比过高 = 前复权溢出污染整个源，
                # 此时返回 None 让降级链换源，而不是让 _prepare_df 丢行后用残缺样本。
                # M95：优先用源函数上报的【原始】负价率（akshare 在返回前已 _prepare_df 清洗，
                #   直接量会得到 ≈0 ⇒ 严重污染的源被判"干净"绕过质量门）。无上报时回退现量。
                neg = df.attrs.get('raw_neg_ratio')
                if neg is None:
                    neg = _kline_neg_ratio(df)
                if neg > _KLINE_NEG_RATIO_MAX:
                    msg = f'{full_code} 负价占比 {neg*100:.0f}%（前复权溢出，该源判废）'
                    _source_warn(name, msg)
                    _src_report(name, False, code=full_code, kind='quality')
                    log.warning(f'  ⚠ [源质量门] {msg}')
                    return None
                _source_ok(name)
                _src_report(name, True)
                log.info(f"  ✓ K线 {full_code}: {len(df)} 条 来源={name}")
                return df
            _source_warn(name, f"{full_code} 数据不足（{0 if df is None else len(df)} 条）")
            _src_report(name, False, code=full_code, kind='empty')
            return None
        except Exception as e:
            _source_warn(name, f"{full_code} 失败: {str(e)[:80]}")
            _src_report(name, False, code=full_code)
            return None

    # T331：sina_qfq 为主源（腾讯被反爬限流 / 东财断连时它仍稳定，且自带前复权）
    _all_sources = {
        'sina_qfq': lambda: _sina_qfq_kline(full_code, start_date, end_date, ktype=ktype),
        'tencent': lambda: _tencent_kline(full_code, start_date, end_date, ktype),
        'akshare': lambda: _akshare_kline(pure, period_map[ktype], start_date, end_date),
    }
    # 待办 T-9：熔断期内不提交该源的任务（省掉它的超时等待）。
    # 若全部被熔断则放开限制全试一遍——避免「都熔断了就永远试不回来」的死锁。
    sources = {n: fn for n, fn in _all_sources.items() if _src_available(n)}
    if not sources:
        log.warning(f"  ⚡ [熔断] 全部数据源处于冷却期，本轮强制重试全部")
        sources = dict(_all_sources)

    # ── 三源并发（max_workers=3） ──
    # DM-053：复权口径统一——Sina getKLineData 返回【不复权】原价，腾讯/akshare 为前复权(qfq)；
    # 原"最快成功源优先"导致同一股票历史 K线口径随源漂移（指标/缠论计算结果不稳定）。
    # 修复：腾讯(qfq)优先（6s 内成功立即返回），否则按 [akshare(qfq), sina(不复权兜底)] 取。
    PRIORITY = ['sina_qfq', 'tencent', 'akshare']
    pool = pool or _kline_pool()  # T338：外部可传独立池（缓存通道），默认交互池
    futs = {pool.submit(_task, name, fn): name for name, fn in sources.items()}
    got = {}
    t0 = time.time()
    try:
        # R5 性能（DM-078）：腾讯全量分页老股需 8-12s（茅台实测 12.6s），sina 3s 即完成。
        # 原 as_completed 逻辑下「sina 完成也要干等腾讯」→ K线页冷加载慢。
        # 改：腾讯为主源；sina 先完成时给腾讯最多 3s grace——期间腾讯完成即用（口径统一），
        # 否则立即用 sina 兜底（不复权），避免 10s+ 级等待。
        for fut in as_completed(futs, timeout=12):   # T331：30s→12s（sina 全历史 4s，腾讯分页 8s）
            name = futs[fut]
            try:
                df = fut.result()
            except Exception:
                df = None
            if df is None:
                continue
            got[name] = df
            # T332（2026-11-05）：sina_qfq 是主源且自带前复权（口径与腾讯 qfq 一致），
            # 完成即返回。原逻辑漏了它 → 拿到数据仍干等腾讯到 12s 超时（日志「已获 ['sina_qfq']」+超时）。
            if name == 'sina_qfq':
                return df
            if name == 'tencent':
                return df  # 腾讯 qfq 主源成功：口径统一 + 立即返回
            if (name == 'sina' or name == 'akshare') and 'tencent' not in got and 'tencent' in sources:
                # sina/akshare 先完成：给腾讯 3s grace——期间腾讯完成即用（qfq 口径统一），避免 10s+ 级等待
                # 待办 T-9：仅当腾讯本轮真的被提交了才等。它被熔断时不等，
                # 否则 _tfut 为 None → 下面 while 空转满 3 秒（实测就是这么白等掉的）。
                _grace_end = time.time() + 3
                while time.time() < _grace_end:
                    _tfut = next((f for f, n in futs.items() if n == 'tencent'), None)
                    if _tfut and _tfut.done():
                        _tdf = _tfut.result()
                        if _tdf is not None:
                            return _tdf
                        break
                    time.sleep(0.05)
                # DM-123：grace 结束优先 akshare(qfq) 兜底——原一律 sina（不复权）除权日产生假笔/假买卖点；
                # akshare 不可用（东财被拦）时自然落 sina
                #
                # 2026-10-09（P0-1 修复 · 深度审查报告）：原写法是 `got.get('akshare') or df`，
                # 而 `or` 会对左侧取真值 —— got 里存的是 **DataFrame**，pandas 抛
                # `ValueError: The truth value of a DataFrame is ambiguous`（报告实测累计 198 次，
                # 表现为 K线 504 / 缠论 500）。触发条件：akshare 成功返回了 DataFrame（哪怕为空）
                # 且腾讯未成功。改用显式 None 判断。
                _ak = got.get('akshare')
                return _ak if _ak is not None else df
        # 走完循环仍未返回（罕见）：按优先级取已完成源
        for name in PRIORITY:
            if name in got:
                return got[name]
        log.error(f"  ✗ 三源均无有效数据: {full_code}")
    except TimeoutError:
        log.warning(f"  ⚠ 三源并发超时: {full_code}（已获 {list(got.keys())}）")
        for name in PRIORITY:
            if name in got:
                return got[name]
    finally:
        # 只取消未开始的任务；共享池不 shutdown（关了后续请求就没池用了）
        for fut in futs:
            fut.cancel()

    return None


def _akshare_kline(pure, period, start, end):
    """akshare 历史K线（独立函数供并发调度，仅作兜底源）。
    SMART_DATA：start_date 默认 19900101（A股最早上市日前）——保证兜底源也返回上市至今全量历史，
    而非原默认 20200101（只到 2020 年，老股历史缺失）。"""
    try:
        import akshare as ak
        df = ak.stock_zh_a_hist(symbol=pure, period=period, start_date=start or "19900101",
                                end_date=end or datetime.now().strftime('%Y%m%d'), adjust="qfq")
        if df is not None and not df.empty:
            # DM-118：东财中文列 → 系统英文列（原返回中文列，下游 df['close']/df['volume'] KeyError，兜底源从未真正可用）
            df = df.rename(columns={'日期': 'date', '开盘': 'open', '收盘': 'close', '最高': 'high', '最低': 'low', '成交量': 'volume'})
            # M95：在 _prepare_df 剔负价【之前】先量原始负价率并挂 attrs —— 源质量门（_get_stock_kline._task）
            #   原先看到的是本函数已清洗过的 df（负价率≈0）⇒ 严重污染的源被判"干净"直接放行。
            #   实测 600519：akshare qfq 原始 6019 行里 3532 行为负（58.7%），清洗后只剩 2487 行
            #   （2001-2016 整段丢失、早段价格错乱），却绕过质量门被返回 ⇒ 同一 /api/stock/kline 全量
            #   请求 3 次随机给出 2487 / 0 / 6019 行。原始率须在 rename 之后量（_kline_neg_ratio 认英文列名）。
            _raw_neg = _kline_neg_ratio(df)
            # T297（2026-10-22）：qfq 前复权溢出自愈（与 _tencent_kline 同规）——
            # 溢出源原路判废后 akshare 在老股上形同虚设；改用不复权(adjust="")重拉，
            # 不复权数据恒正，质量门放行 ⇒ 三源冗余恢复（实测 600036 akshare qfq 负价率 49%）。
            if _raw_neg > _KLINE_NEG_RATIO_MAX:
                log.info(f"  ↻ [akshare] {pure} qfq 负价率 {_raw_neg*100:.0f}%（前复权溢出）→ 改用不复权重拉")
                try:
                    df2 = None
                    for _attempt in range(2):   # T297：东财对全历史大请求易断连，重试一次
                        try:
                            df2 = ak.stock_zh_a_hist(symbol=pure, period=period, start_date=start or "19900101",
                                                     end_date=end or datetime.now().strftime('%Y%m%d'), adjust="")
                            if df2 is not None and not df2.empty:
                                break
                        except Exception:
                            if _attempt == 0:
                                time.sleep(1.5)
                    if df2 is not None and not df2.empty:
                        df2 = df2.rename(columns={'日期': 'date', '开盘': 'open', '收盘': 'close', '最高': 'high', '最低': 'low', '成交量': 'volume'})
                        df = df2
                        _raw_neg = _kline_neg_ratio(df)
                except Exception as e:
                    log.warning(f"  ├─ [akshare] {pure} 不复权重拉失败: {str(e)[:60]}")
            df = _prepare_df(df)
            if 'volume' in df.columns:
                df['volume'] = df['volume'] * 100  # DM-118：东财 volume 单位手→股（与腾讯K线/实时统一）
            df.attrs['source'] = 'akshare' + ('' if _raw_neg > _KLINE_NEG_RATIO_MAX else '')
            df.attrs['raw_neg_ratio'] = _raw_neg  # M95：供源头质量门判废（清洗后挂，防被行过滤丢掉）
            return df
    except Exception as e:
        _source_warn("akshare", f"stock_zh_a_hist 失败: {str(e)[:80]}")
    return None


def _get_index_kline(full_code, start_date=None, end_date=None, ktype='day'):
    """指数历史K线：Sina K线API → 腾讯K线 → akshare"""
    import pandas as pd
    pure = _pure_code(full_code)
    period_map = {'day': 'daily', 'week': 'weekly', 'month': 'monthly'}

    # ── Source A: Sina K线 API（datalen=8000，接口硬上限约 6999 条） ──
    df = _sina_kline(full_code, start_date, end_date, ktype=ktype)
    if df is not None and len(df) > 10:
        # R2 全历史：长历史指数（如上证 1990 起 8700+ 条）会被新浪 6999 上限截断，
        # 疑似截断（≥6500）时尝试腾讯全量（begin=1990 分页），更长则用腾讯
        if len(df) < 6500:
            return df
        try:
            tq = _tencent_kline(full_code, start_date, end_date, ktype)
            if tq is not None and len(tq) > len(df):
                log.info(f"  ├─ [指数] 新浪 {len(df)} 条疑似截断，改用腾讯全量 {len(tq)} 条")
                return tq
        except Exception:
            pass
        return df

    # ── Source B: 腾讯复权K线（指数也支持 fqkline） ──
    df = _tencent_kline(full_code, start_date, end_date, ktype)
    if df is not None and len(df) > 10:
        return df

    # ── Source C: akshare index_zh_a_hist ──
    try:
        import akshare as ak
        df = ak.index_zh_a_hist(symbol=pure, period=period_map[ktype],
                                 start_date=start_date or "20200101",
                                 end_date=end_date or datetime.now().strftime('%Y%m%d'))
        if df is not None and not df.empty:
            # DM-118：东财中文列 → 系统英文列 + 成交量手→股（与个股 akshare 修复一致）
            df = df.rename(columns={'日期': 'date', '开盘': 'open', '收盘': 'close', '最高': 'high', '最低': 'low', '成交量': 'volume'})
            df = _prepare_df(df)
            if 'volume' in df.columns:
                df['volume'] = df['volume'] * 100
            df.attrs['source'] = 'akshare'
            return df
    except Exception as e:
        _source_warn("akshare", f"index_zh_a_hist 失败: {str(e)[:80]}")

    # ── Source D: akshare stock_zh_index_daily (新浪源) ──
    try:
        import akshare as ak
        df = ak.stock_zh_index_daily(symbol=full_code)
        if df is not None and not df.empty:
            df = _prepare_df(df)
            df.attrs['source'] = 'akshare(新浪)'
            if start_date and 'date' in df.columns:
                df = df[df['date'] >= pd.to_datetime(start_date)]
            if end_date and 'date' in df.columns:
                df = df[df['date'] <= pd.to_datetime(end_date)]
            return df
    except Exception as e:
        _source_warn("akshare", f"stock_zh_index_daily 失败: {str(e)[:80]}")

    return None


def _sina_kline(full_code, start_date=None, end_date=None, datalen=8000, ktype='day',
                timeout=10, retries=2):
    """Sina K线 API（日线 scale=240 / 周线 scale=1200 / 月线 scale=4800）。

    datalen 实测：单次上限 6999 条（约 1996 年至今全历史），旧值 1023 只能拿近 4 年
    → 修复为 8000（接口自动截断到 6999，覆盖历史至今）。

    T268：`timeout` / `retries` 上提为形参（默认值与 `http_get` 一致，既有调用方零变化）——
    `get_last_bar_date` 的「只取末根日期」探针用 `datalen=5 + retries=0 + timeout=6`，
    把最坏尾延迟从「三源 × 3 次重试 × 10s」压到单次单源（见该函数注释）。
    """
    import pandas as pd
    scale_map = {'day': 240, 'week': 1200, 'month': 4800}
    scale = scale_map.get(ktype, 240)
    try:
        url = (f'https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/'
               f'CN_MarketData.getKLineData?symbol={full_code}&scale={scale}&ma=no&datalen={datalen}')
        r = _http_get(url, headers={'User-Agent': _UA, 'Referer': 'https://finance.sina.com.cn'},
                      timeout=timeout, retries=retries)
        if r is None:
            return None
        data = r.json()
        if not data or len(data) < 5:
            return None
        rows = []
        for item in data:
            rows.append({
                'date': item.get('day', ''),
                'open': float(item.get('open', 0)),
                'high': float(item.get('high', 0)),
                'low': float(item.get('low', 0)),
                'close': float(item.get('close', 0)),
                'volume': float(item.get('volume', 0)),
            })
        df = pd.DataFrame(rows)
        df.attrs['source'] = '新浪K线'  # 标注来源，消除日志"来源=?"
        if 'date' in df.columns:
            df['date'] = pd.to_datetime(df['date'])
            if start_date:
                df = df[df['date'] >= pd.to_datetime(start_date)]
            if end_date:
                df = df[df['date'] <= pd.to_datetime(end_date)]
        return df
    except Exception as e:
        log.warning(f"  ├─ Sina K线失败 {full_code}: {str(e)[:80]}")
        return None


# ═══════════════════════════════════════════════════════════════
# T342（2026-11-05）：腾讯 K 线域名自动选择
#   病灶：2026-10-29 的记录「web.ifzq 被反爬 → 去掉 web. 前缀可用」，但 2026-11-05 实测**正好相反**：
#     ifzq.gtimg.cn        → HTTP 501 Not Implemented
#     web.ifzq.gtimg.cn    → 200，360ms，返回 qfqday 正常
#     proxy.finance.qq.com → 200，335ms，同上
#   说明腾讯在这几个域名间**来回切策略**，硬编码任何一个都必然周期性踩雷（三源塌成 sina 单点的真因）。
#   改为：按优先级探测 + 结果缓存 10 分钟，任一可用即用；全不可用才判定该源不可用。
#   （实测 12 并发 384ms 全成功，比 sina 还稳；北交所只给 1 根 → 北交所仍走 sina）
# ═══════════════════════════════════════════════════════════════
_TX_KLINE_HOSTS = [
    'https://web.ifzq.gtimg.cn/appstock/app/fqkline/get',
    'https://ifzq.gtimg.cn/appstock/app/fqkline/get',
    'https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get',
]
_TX_HOST_CACHE = {'url': '', 'ts': 0.0, 'dead': {}}
_TX_HOST_TTL = 600


def _tencent_pick_host(force=False):
    """探测可用域名（结果缓存 10 分钟）。返回 base_url 或 ''。"""
    import time as _t
    if not force and _TX_HOST_CACHE['url'] and (_t.time() - _TX_HOST_CACHE['ts']) < _TX_HOST_TTL:
        return _TX_HOST_CACHE['url']
    for url in _TX_KLINE_HOSTS:
        # 跳过 10 分钟内已判定不可用的域名（避免每轮都白试一遍）
        if _t.time() - _TX_HOST_CACHE['dead'].get(url, 0) < _TX_HOST_TTL:
            continue
        try:
            r = _http_get(url, params={'param': 'sh600036,day,,,2,qfq'},
                          headers={'User-Agent': _UA, 'Referer': 'https://gu.qq.com/'}, timeout=6)
            if r is None:
                _TX_HOST_CACHE['dead'][url] = _t.time()
                continue
            node = ((r.json().get('data') or {}).get('sh600036') or {})
            if node.get('qfqday') or node.get('day'):
                _TX_HOST_CACHE['url'] = url
                _TX_HOST_CACHE['ts'] = _t.time()
                log.info(f'[tencent] 选用 K线域名: {url.split("/")[2]}')
                return url
            _TX_HOST_CACHE['dead'][url] = _t.time()
        except Exception:
            _TX_HOST_CACHE['dead'][url] = _t.time()
    _TX_HOST_CACHE['url'] = ''
    return ''


def _tencent_kline(full_code, start_date=None, end_date=None, ktype='day', _fq='qfq'):
    """腾讯K线（fqkline，默认 qfq 复权）。ktype: day/week/month。

    实测：qfq 日K单次约 800 条 → 按日期偏移分页补全（最多 12 页 ≈ 9600 条，覆盖全历史）。
    腾讯接口稳定（实时行情 qt.gtimg.cn 已被本系统使用），
    替代已失效的 datacenter RPT_DAILYSTOCKPICESUMMARY（报表名已废弃，返回"报表配置不存在"）。

    T297（2026-10-22）：**qfq 前复权溢出自愈** —— 长历史个股（多次大额分红送转，如 600036/600085）
    的 qfq 早期价格会被调成负数（实测 600036 负价率 49%~65%），原实现只能靠源级质量门判废整源
    ⇒ 腾讯源在老股上形同虚设，akshare(qfq) 同病 ⇒ 三源塌成 sina 单点（实测 sz000090/159 全源失败）。
    修法：qfq 拉完自查负价率，>10% 时自动改用**不复权(bfq)**重拉一遍——不复权数据恒为正，
    代价仅是历史价格含除权缺口（对图表/指标/信号的正确性远好于负价或残缺样本）。
    """
    import pandas as pd
    from datetime import timedelta
    _td1 = timedelta(days=1)  # 前退一天实例（注意：不能直接减 timedelta 类本身）
    ktype = ktype if ktype in ('day', 'week', 'month') else 'day'
    try:
        records = []
        end_off = end_date or datetime.now().strftime('%Y-%m-%d')  # 腾讯要求 begin/end 同时给值
        # R2 全历史修复：begin 原 2000-01-01 → 1990-01-01（1990s 上市的老股数据全丢的根因）
        # R3 性能修复（DM 2026-08-20）：begin 恒写死 1990-01-01 导致「短区间请求」也要
        #   逐页翻到 1990 年才停（实测短区间 28.7s / 40s 超时）。begin 改为 start_date：
        #   腾讯语义「返回 begin~end 间最后 count 条」，短区间首页即覆盖全部，秒回。
        begin_off = start_date or '1990-01-01'
        earliest_prev = '9999-12-31'  # 哨兵远期日期（初始为空串会让第一页就误判"无进展"）
        empty_retry = 0
        for _ in range(60):
            time.sleep(0.25)  # R2：腾讯对连续分页请求有限流，页间隔 0.25s 显著提高长历史成功率
            # 参数语义：code,day,begin,end,count,qfq —— 返回 begin~end 之间最后 count 条（正序）
            # 分页：end 用上一页最早一天，逐页向前补全
            # T297：fq 参数化（qfq→bfq 自愈用）；bfq 响应键为裸 ktype（不带前缀）
            param = f'{full_code},{ktype},{begin_off},{end_off},800,{_fq}'
            # T342：域名不再硬编码 —— 腾讯在 web.ifzq / ifzq / proxy.finance 之间来回切策略，
            #   硬编码必然周期性 501（原注释「去掉 web. 前缀可用」在 11-05 实测已反转）。
            _url = _tencent_pick_host()
            if not _url:
                raise RuntimeError('腾讯 K线所有域名均不可用')
            r = _http_get(_url, params={'param': param},
                          headers={'User-Agent': _UA, 'Referer': 'https://gu.qq.com/'}, timeout=10)
            if r is None:
                # 单页失败可能撞上限流/域名临时抽风 → 强制重探一次再重试本页
                _url2 = _tencent_pick_host(force=True)
                if not _url2:
                    break
                r = _http_get(_url2, params={'param': param},
                              headers={'User-Agent': _UA, 'Referer': 'https://gu.qq.com/'}, timeout=10)
                if r is None:
                    break
            d = r.json()
            node = ((d.get('data') or {}).get(full_code) or {})
            klines = node.get(f'{_fq}{ktype}') or node.get(ktype) or []
            if not klines:
                # R2 停牌日怪癖：腾讯对「end 落在该股停牌日/非交易日」返回空页（600738 实测
                # end=2020-01-08 停牌段恒 0 条、end=2019-12-31 正常 800 条）。
                # 空页 ≠ 到头：end 逐日前退重试（退到最近交易日即恢复；停牌日无K线，无数据洞）
                # R4 性能修复（DM-078）：上限 30→7——上市日前一天起的空页会白等 30 次×0.7s≈21s
                #（茅台 2001-08-27 上市实测全历史 27.6s→应 ≤10s）。停牌 ≥7 个交易日属极端，
                # 且停牌区间本无K线，7 天后判定"到历史最早"不产生数据洞。
                if empty_retry < 7:
                    empty_retry += 1
                    try:
                        end_off = (datetime.strptime(end_off, '%Y-%m-%d') - _td1).strftime('%Y-%m-%d')
                    except ValueError:
                        break
                    continue
                break  # 连续 7 天空页 = 真到历史最早
            empty_retry = 0
            records = klines + records  # 正序返回，本页在前页之后，拼到头部
            # T342：**不足一页 = 该区间已无更早数据**。腾讯 count=800 语义是「返回区间内最后 800 条」，
            #   返回 <800 说明区间内就这么多，再往前翻必然空页。原实现缺这条出口 →
            #   短区间（如 2026-08-01~11-05 共 62 条）翻完后还要空转 7 次「空页重试」（每次 0.25s sleep
            #   + 0.4s 请求）→ 实测 6~7s，而 sina 只需 0.75s。加上后应降到 <1s。
            if len(klines) < 800:
                break
            # R2 终止条件修复：原 `len(klines) < 800: break` 有坑——区间内因停牌交易日恰好
            # 少于 800 时（如宁德 2020-01-14~2023-05-04 实际 799 个交易日）被误判"已到最早"
            # 提前截断。改为「无进展检测」：本页最早日期不再前移（或与上页相同）才停。
            new_earliest = str(klines[0][0])
            if new_earliest >= earliest_prev:
                break  # 分页无进展（防死循环兜底）
            # R3 短区间终止：begin=start_date 时，首页已覆盖全部所需区间 → 直接收工（秒回）
            if start_date and new_earliest <= begin_off:
                break
            earliest_prev = new_earliest
            # 分页 end 用前一自然日（避开 end=页边界日的偶发空页）
            try:
                end_off = (datetime.strptime(new_earliest, '%Y-%m-%d') - _td1).strftime('%Y-%m-%d')
            except ValueError:
                break
            if len(records) >= 16000:
                break  # 总量上限（A股最长 35 年 ≈ 8800 条，16000 富余）
        if not records:
            return None
        rows = []
        for item in records:
            try:
                rows.append({
                    'date': item[0],
                    'open': float(item[1]),
                    'close': float(item[2]),
                    'high': float(item[3]),
                    'low': float(item[4]),
                    'volume': float(item[5]) * 100 if len(item) > 5 and float(item[5]) > 0 else 0,  # DM-118：腾讯K线单位手→股（与实时量/新浪股统一；原手单位与实时合并 100 倍错位）
                })
            except (TypeError, ValueError, IndexError):
                continue
        if not rows:
            return None
        df = pd.DataFrame(rows)
        df.attrs['source'] = '腾讯K线' + ('' if _fq == 'qfq' else f'({_fq})')
        df['date'] = pd.to_datetime(df['date'])
        df = df.drop_duplicates(subset='date').sort_values('date').reset_index(drop=True)
        if start_date:
            df = df[df['date'] >= pd.to_datetime(start_date)]
        if end_date:
            df = df[df['date'] <= pd.to_datetime(end_date)]
        # T297：qfq 前复权溢出自愈 —— 负价率超门限则改用不复权重拉（见函数 docstring）
        if _fq == 'qfq' and len(df) > 0:
            _neg = _kline_neg_ratio(df)
            if _neg > _KLINE_NEG_RATIO_MAX:
                log.info(f"  ↻ [tencent] {full_code} qfq 负价率 {_neg*100:.0f}%（前复权溢出）→ 改用不复权(bfq)重拉")
                try:
                    return _tencent_kline(full_code, start_date, end_date, ktype, _fq='bfq')
                except Exception as e:
                    log.warning(f"  ├─ [tencent] {full_code} bfq 重拉失败，回落 qfq 清洗后数据: {str(e)[:60]}")
        return df
    except Exception as e:
        _source_warn("tencent", f"K线失败 {full_code}: {str(e)[:80]}")
        return None



# ══════════════════════════════════════════════════════════════
#  分时数据（腾讯 minute 源，30s 缓存）
# ══════════════════════════════════════════════════════════════
def _intraday_missing_points(full_code, name):
    """T277：分时「无点」的三态判定（互斥、可辨）。

    旧行为：`points=[] + points_available=False`，**无任何 reason** —— AI agent / 前端
    无法区分「这只股票不存在」与「今天还没有分时点（未开盘/停牌）」，前者会被读成
    「还没开盘，等会儿再看」，进而对错码继续编分析（T270/T273 同族：失败与无数据不可混）。

    判据（复用 T264 的 `stock_list_membership`，唯一实现）：
      · name 非空                  ⇒ 标的存续（有名字）→ `no_points_today`（未开盘/停牌）
      · name 为空 ∧ 不在非空清单    ⇒ `code_not_found`（查无此股 / 已换码）
      · name 为空 ∧ 无法判定不存在  ⇒ `data_unavailable`（在清单但源无点 / 清单读不到）
    清单读不到一律**不判**「查无此股」（清单故障不是股票不存在）。
    """
    pure = full_code[2:] if full_code[:2] in ('sh', 'sz', 'bj') else full_code
    in_list = None
    try:
        from .selection_cache import stock_list_membership
        in_list = stock_list_membership(pure)
    except Exception:      # 清单故障不影响分时响应体（降级为「无法判定」）
        in_list = None
    if name:
        reason = 'no_points_today'
    elif in_list is False:
        reason = 'code_not_found'
    else:
        reason = 'data_unavailable'
    return {'points_available': False,
            'no_points_reason': reason,
            'code_not_found': reason == 'code_not_found',
            'in_stock_list': in_list}


def _intraday_stale_placeholder(full_code, points, pre_close):
    """T284：分时「残值占位」判定 —— 退市/换码旧码的「今日分时」是**一根量为 0 的占位点**。

    真链路（2026-10-19）：
      · 300029（天龙退）`points=[{time:'0930', price:0.12, avg:0, volume:0}]`、
        `date='20261019'`（源把当天日期套在旧价上）、`pre_close=0.12`
      · 430047（换码旧码）同形 8.17
    旧实现 `points_available=bool(points)` ⇒ 这一根占位点被判成「有分时」，前端
    `useKline.js` 直接画成「今天 09:30 成交 0.12」的假分时线（`intraday-date-bar`
    还会写「分时 · 当日」）。

    判据（**有成交才不是占位**）：
      · 全部点 `volume==0`（累计量 0 ⇔ 该日无成交）∧ price>0（残值价仍在）
      · 单点形态：`price == pre_close`（源占位点的形状）
      · 多点形态：末根 K 线日**早于**市场交易日（全天 0 量）
    末根 K 线日**已等于/晚于**市场交易日 ⇒ **今日有 K 线，不是停更**（T284rev：防
    开盘首 tick「价=昨收 ∧ 量=0」的正常股被误标「数据已停更（最后成交 今天）」）。
    取不到末根日**不阻断**单点判定（形状已足够），只让 `data_date` 留空。

    返回 dict（`quote_stale / points_available=False / no_points_reason='stale_quote'`
    / `data_date` / `date=''` / `points=[]` / `stale_price`）或 None。
    **第四态，不进 T277 三态互斥集**（那三态 = 无点）。
    """
    if not points:
        return None
    try:
        total_vol = sum(float(p.get('volume') or 0) for p in points)
        price = float(points[-1].get('price') or 0)
    except (TypeError, ValueError):
        return None
    if total_vol > 0 or price <= 0:
        return None
    single = len(points) == 1
    if single:
        try:
            if pre_close is None or abs(price - float(pre_close)) > 1e-9:
                return None
        except (TypeError, ValueError):
            return None
    # 末根 K 线日（个股口径）：T268 单源小载荷探针（实测 0.4~0.7s），仅在本形态触发
    last_date = ''
    try:
        last_date = get_last_bar_date(full_code, timeout=3.0) or ''
    except Exception:      # 探针失败不影响判定（单点形态自证）
        last_date = ''
    try:
        # T284rev：末根日 == 市场交易日 ⇒ 今天已有 K 线（只是开盘首 tick 无成交），不是停更
        if last_date and last_date >= data_trading_date():
            return None
    except Exception:
        pass
    if not single:
        try:
            if not last_date or last_date >= data_trading_date():
                return None
        except Exception:
            return None
    # T286：残值态**不得自称「今天」**。原实现把源给的「当天日期」（实测 `20261019`）原样
    #   下发，且 `points` 里留着那一根全 0 量占位点（`{time:'0930', price:0.12, volume:0}`）
    #   —— `quote_stale` 是**唯一**纠正信号，任何只读 `date` / `points[0].price` 的消费方
    #   （AI agent / 导出 / 第三方脚本）都会得出「今天 09:30 成交 0.12」。
    #   这里把两个承载「今日行情」的字段清空，残值价改由显式 `stale_price` 承载
    #   （信息不丢，但语义上不再含「今日」）；真实日期只看 `data_date`（YYYY-MM-DD，最后成交日）。
    return {'quote_stale': True,
            'points_available': False,
            'no_points_reason': 'stale_quote',
            'code_not_found': False,
            'data_date': last_date,
            'date': '',            # T286：不再下发「今天」
            'points': [],          # T286：占位点不进响应体（只读点位的消费方无从误解）
            'stale_price': price}  # T286：残值价（最后成交价，**不是今日价**）


def _intraday_historical(date_raw, points):
    """T289：分时点属于**非当前交易日** ⇒ 历史快照标记（与 T284「残值占位」并列的形态）。

    真链路（2026-10-20）：`GET /api/stock/intraday?code=430047`（诺思兰德旧码）返回
    `date:'20250930'` + **全天 242 个点**（每点 `volume>0`、价格 24.8→8.17），
    `quote_stale` 缺失、`points_available=true`。T284 的判据只看「全 0 量」⇒
    `total_vol>0` 直接放过 ⇒ 消费方（AI agent / 导出 / 第三方脚本）会把
    2025-09-30 的整日分时当成「今天的走势」。

    **判据以日期为主、量为辅**（这正是 T284 只按量判的结构性缺陷）：
      · `date` 可解析（8 位数字）∧ `date != data_trading_date()` ⇒ 历史快照
      · 日期不可解析（源未给）⇒ **不标**（宁可不标，也不把正常股误标成历史）
    量判据（`_intraday_stale_placeholder`）仍是**并列分支**，先执行：全 0 量的占位点
    语义更强（今日无成交），会清空 points 并给出 `stale_price`。

    返回 dict（`points_is_historical / data_date / market_date`）或 None。
    与 T286 的差异：本形态的 points 是**真实历史数据**，故**保留**（不清空）——
    只在响应体里显式声明「这批点属于哪个历史交易日」，让任何消费方都能一眼分辨。
    """
    if not points:
        return None
    ds = str(date_raw or '').strip()
    if len(ds) != 8 or not ds.isdigit():
        return None
    iso = f'{ds[:4]}-{ds[4:6]}-{ds[6:]}'
    try:
        market = data_trading_date()
    except Exception:      # 交易日推算失败 ⇒ 无法判定，不标
        return None
    if not market or iso == market:
        return None
    return {'points_is_historical': True,
            'data_date': iso,
            'market_date': market}


def get_intraday(code):
    """分时数据（腾讯源）。

    返回: {name, code, date, pre_close, points:[{time, price, avg, volume}]}
    points 时间格式 '0930'/'1130'/'1300'，价格/均价元，成交量手。
    """
    full_code = _prefix_code(str(code).strip())
    cache_key = f"intraday_{full_code}"
    with _cache_lock:
        if cache_key in _cache:
            cache_age = time.time() - _cache_time.get(cache_key, 0)
            if cache_age < 30:
                return _cache[cache_key]

    try:
        url = 'https://web.ifzq.gtimg.cn/appstock/app/minute/query'
        d = _http_json(url, params={'code': full_code},
                       headers={'User-Agent': _UA, 'Referer': 'https://gu.qq.com/'}, timeout=8)
        node = ((d or {}).get('data') or {}).get(full_code) or {}
        dd = node.get('data') or {}
        rows = dd.get('data') or []
        points = []
        prev_cum = 0.0
        for line in rows:
            # 腾讯分时：空格分隔字符串 "0930 1355.00 227 30758500.00"
            # = 时间 价格 累计成交量(手) 累计成交额(元) → 差分出每分钟量，成交额/量=均价
            parts = str(line).split()
            if len(parts) < 3:
                continue
            try:
                t = parts[0]
                price = float(parts[1])
                cum_vol = float(parts[2])
                cum_amt = float(parts[3]) if len(parts) > 3 else 0.0
                vol = max(cum_vol - prev_cum, 0)
                prev_cum = cum_vol
                # 累计量单位是"手"，成交额单位是元 → 均价 = 额/(量×100股)
                avg = round(cum_amt / (cum_vol * 100), 2) if cum_vol > 0 else 0.0
                points.append({'time': t, 'price': price, 'avg': avg, 'volume': vol})
            except (TypeError, ValueError, IndexError):
                continue
        qt = ((node.get('qt') or {}).get(full_code)) or []
        name = str(qt[1]) if len(qt) > 1 and qt[1] else ''
        # T270：昨天收盘价「取不到」时置 None（原写 0.0）—— MCP `stock_intraday` 把该 dict
        # 原样交给 AI agent，`pre_close=0` 会被读成「昨收 0 元」、进而算出 0.00% 涨跌幅。
        # 保留键 + 另给 `points_available`（分时点是否真的取到），0 不再承担「未知」语义。
        pre_close = None
        if len(qt) > 4 and qt[4]:
            try:
                pre_close = float(qt[4])
            except (TypeError, ValueError):
                pre_close = None
        result = {'name': name, 'code': full_code, 'date': dd.get('date', ''),
                  'pre_close': pre_close, 'points': points,
                  'points_available': bool(points)}
        # T284：全 0 量 ⇒ 残值占位（退市/换码旧码），**先于**「有点」判定 ——
        #   否则 `bool(points)` 把一根 0930 占位点当成今日成交流（前端画假分时线）。
        _stale = _intraday_stale_placeholder(full_code, points, pre_close)
        if _stale:
            result.update(_stale)
            with _cache_lock:
                _cache[cache_key] = result
                _cache_time[cache_key] = time.time()
            log.warning(f"  ├─ Tencent 分时残值占位 {full_code}"
                        f"（全 0 量 / 最后成交日 {_stale.get('data_date') or '未知'}）")
            return result
        # T289：源把**往日**的完整分时（每点 volume>0）当「当日分时」返回 —— 量判据放过，
        #   必须由日期判据兜住：`date != 市场交易日` ⇒ 显式标 `points_is_historical`。
        _hist = _intraday_historical(result.get('date'), points)
        if _hist:
            result.update(_hist)
            with _cache_lock:
                _cache[cache_key] = result
                _cache_time[cache_key] = time.time()
            log.warning(f"  ├─ Tencent 分时为历史快照 {full_code}"
                        f"（date={_hist.get('data_date')} ≠ 市场交易日 {_hist.get('market_date')}"
                        f" / {len(points)} 点）")
            return result
        if not points:
            # T277：空分时三态 —— 「查无此股 / 今日无点 / 源无数据」必须各自可辨
            result.update(_intraday_missing_points(full_code, name))
            log.warning(f"  ├─ Tencent 分时无数据 {full_code}"
                        f"（{result.get('no_points_reason')} / in_list={result.get('in_stock_list')}）")
            return result
        with _cache_lock:
            _cache[cache_key] = result
            _cache_time[cache_key] = time.time()
        log.info(f"  ✓ 分时: {full_code} {len(points)} 点 pre_close={pre_close}")
        return result
    except Exception as e:
        log.warning(f"  ├─ Tencent 分时失败 {full_code}: {str(e)[:80]}")
        # T270：失败态不写 pre_close=0（见上）；补 `error` 让 MCP/前端能分辨「源失败」
        # 与「盘前尚无分时点」（后者 points_available=False 但无 error）。
        return {'name': '', 'code': full_code, 'date': '', 'pre_close': None,
                'points': [], 'points_available': False, 'error': '分时数据获取失败',
                # T277：源异常也是「无点」的一种，但**不是**三态之一（三态=可判定的无点）。
                # 保留 `error` 为主信号，另给 reason 让只读一个字段的消费方也不会误读成「还没开盘」。
                'no_points_reason': 'source_error', 'code_not_found': False,
                'in_stock_list': None}


# ══════════════════════════════════════════════════════════════
#  交易时间判断 & 实时数据合并（三阶段：盘前/盘中/盘后 + 节假日）
# ══════════════════════════════════════════════════════════════
# 中国法定节假日休市日（近 3 年，口径：周末 + 以下日期休市）。
# 数据源：国务院办公厅放假通知（仅休市日期，不含调休上班的周六——A股周末必休，
# 调休补班日（如 2026-02-14 周六上班）仍休市，故只需记录"非周末但休市"的法定节假日）。
_HOLIDAYS = {
    # 2025 法定节假日（非周末部分）
    '2025-01-01', '2025-01-28', '2025-01-29', '2025-01-30', '2025-01-31',
    '2025-02-03', '2025-02-04', '2025-04-04', '2025-05-01', '2025-05-02',
    '2025-05-05', '2025-06-02', '2025-10-01', '2025-10-02', '2025-10-03',
    '2025-10-06', '2025-10-07', '2025-10-08',
    # 2026 法定节假日（依据国务院放假通知，2026-10-08 起按交易日处理——放假安排以官方为准，
    # 原则：宁可漏判节假日（按交易日走，数据源无数据自然回退），不可错判（假K线污染当日））
    '2026-01-01', '2026-01-02',
    '2026-02-16', '2026-02-17', '2026-02-18', '2026-02-19', '2026-02-20', '2026-02-23', '2026-02-24',
    '2026-04-06',
    '2026-05-01', '2026-05-04', '2026-05-05',
    '2026-06-19',
    '2026-09-25',
    '2026-10-01', '2026-10-02', '2026-10-05', '2026-10-06', '2026-10-07',
    # 2027 法定节假日（国务院尚未发布，按 2026 近似预填，届时可更新）
    '2027-01-01',
    '2027-02-08', '2027-02-09', '2027-02-10', '2027-02-11', '2027-02-12', '2027-02-15', '2027-02-16',
    '2027-05-03', '2027-05-04', '2027-05-05',
    '2027-10-01', '2027-10-04', '2027-10-05', '2027-10-06', '2027-10-07', '2027-10-08',
}


def is_trading_day(dt=None):
    """是否交易日：周末（周六/周日）休市 + 法定节假日休市。"""
    if dt is None:
        dt = datetime.now()
    if dt.weekday() >= 5:
        return False
    return dt.strftime('%Y-%m-%d') not in _HOLIDAYS


def data_trading_date(dt=None):
    """行情数据所属的交易日（区别于"今天"）。

    2026-10-09（MCP 巡检）：跨接口时间语义不统一 —— `market/*` 的 `updated` 是
    **服务端刷新时刻**（凌晨请求会显示 02:20，看着像"凌晨有行情"），而
    `stock/kline` 有 `data_date`。补这个函数给 market 系列接口加 `data_date`。

    注意不能用 `market_phase()['today']`：那是"今天"，不是"数据所属日"——
    凌晨 02:20 请求时 today=10-09，但行情数据实际是 10-08 收盘的。

    规则：盘中/盘后 → 当天；盘前/周末/节假日 → 回溯到最近一个交易日。
    """
    from datetime import timedelta
    if dt is None:
        dt = datetime.now()
    ph = market_phase(dt)
    if ph['phase'] in ('intraday', 'post'):
        return ph['today']
    # 盘前/周末/节假日：行情停留在上一个交易日
    d = dt - timedelta(days=1) if ph['phase'] == 'pre' else dt
    for _ in range(30):          # 最多回溯 30 天，覆盖春节/国庆长假
        if is_trading_day(d):
            return d.strftime('%Y-%m-%d')
        d = d - timedelta(days=1)
    return ''


def is_trading_hours(dt=None):
    """是否盘中（9:30-11:30 / 13:00-15:00，含收盘瞬间）。"""
    if dt is None:
        dt = datetime.now()
    if not is_trading_day(dt):
        return False
    t = dt.hour * 60 + dt.minute
    return (9 * 60 + 30 <= t <= 11 * 60 + 30) or (13 * 60 <= t <= 15 * 60)


def market_phase(dt=None):
    """当前市场阶段（三阶段动态切换，供前后端标注"今日"数据）。

    返回 dict:
      phase:  'pre' | 'intraday' | 'post' | 'weekend' | 'holiday'
      label:  中文标签（盘前/盘中/盘后/周末/节假日）
      trading_day: 今天是否交易日
      today:  今天 'YYYY-MM-DD'
    """
    if dt is None:
        dt = datetime.now()
    today = dt.strftime('%Y-%m-%d')
    if not is_trading_day(dt):
        return {'phase': 'holiday' if dt.weekday() < 5 else 'weekend',
                'label': '节假日' if dt.weekday() < 5 else '周末',
                'trading_day': False, 'today': today}
    t = dt.hour * 60 + dt.minute
    if t < 9 * 60 + 30:
        return {'phase': 'pre', 'label': '盘前', 'trading_day': True, 'today': today}
    if t <= 11 * 60 + 30 or (13 * 60 <= t <= 15 * 60):
        return {'phase': 'intraday', 'label': '盘中', 'trading_day': True, 'today': today}
    # 11:30-13:00 午休归入盘中（交易日且处于交易时段包围内，数据实时）
    if t < 13 * 60:
        return {'phase': 'intraday', 'label': '盘中', 'trading_day': True, 'today': today}
    return {'phase': 'post', 'label': '盘后', 'trading_day': True, 'today': today}


def merge_realtime_to_history(df, realtime_data):
    import pandas as pd
    """将盘中实时数据合并到历史K线数据中"""
    if df is None or df.empty:
        return df
    if not realtime_data or not realtime_data.get('price') or realtime_data.get('price', 0) <= 0:
        return df

    price = float(realtime_data['price'])
    open_p = float(realtime_data.get('open', 0))
    high = float(realtime_data.get('high', 0))
    low = float(realtime_data.get('low', 0))
    volume = float(realtime_data.get('volume', 0))

    if price <= 0 or open_p <= 0:
        return df

    today_str = datetime.now().strftime('%Y-%m-%d')
    today_ts = pd.to_datetime(today_str)

    df = df.copy()

    if 'date' in df.columns and today_ts in df['date'].values:
        idx = df[df['date'] == today_ts].index[0]
        old_high = float(df.at[idx, 'high']) if not pd.isna(df.at[idx, 'high']) else 0
        old_low = float(df.at[idx, 'low']) if not pd.isna(df.at[idx, 'low']) else 999999
        df.at[idx, 'high'] = max(high, old_high)
        df.at[idx, 'low'] = min(low, old_low) if old_low > 0 else low
        df.at[idx, 'close'] = price
        df.at[idx, 'volume'] = volume
        df.at[idx, 'is_realtime'] = True
    else:
        new_row = {
            'date': today_ts, 'open': open_p, 'high': high, 'low': low,
            'close': price, 'volume': volume, 'is_realtime': True
        }
        new_df = pd.DataFrame([new_row])
        df = pd.concat([df, new_df], ignore_index=True)

    log.info(f"  ├─ 已合并实时数据 (今日: {today_str}, 价格: {price})")
    return df


# ══════════════════════════════════════════════════════════════
#  基本面快照（akshare 财务指标 + datacenter-web 基本面）
# ══════════════════════════════════════════════════════════════
# ── T205：基本面快照收敛到公共 SWRCache（key=纯代码；ttl==max_age ⇒ 纯单飞、不 stale-serve）──
# 原实现 = `_FUND_CACHE`（裸 dict + `_FUND_LOCK`）+ 一段「等预取线程 40×0.15s」轮询兜底：
#   · ① **并发冷调用各自 fan-out 一遍**（同 code 多个请求 / 预取线程与请求线程同时冷）——无进程级去重；
#   · ② 去重靠「等预取线程」这一条**只覆盖预取在途**的窄路径，直接请求线程之间仍互不复用。
# T172 已把「失败不写缓存」修好（`if snapshot:` 门），本卡收敛到 SWRCache（M113 单一真相源）：
# 失败 **抛异常** ⇒ SWR 层天然不落缓存、同批 waiter 共享该错误、下次请求即重试（语义与 T172 一致）。
# `wait_timeout=20`：源码侧单次抓取上限 `_FUND_FETCH_TIMEOUT=15s`，waiter 等待窗口略大于它即可，
# 不沿用默认 60s（避免源挂时请求被拖到 60s）。
_fund_swr = SWRCache(ttl=3600, max_age=3600, name='fundamental', wait_timeout=20.0)


def _build_fundamental(pure):
    """纯构建基本面快照（不落缓存、不 jsonify）。抓取失败/超时/无结果 ⇒ **抛异常**（SWR 不缓存）。"""
    from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout
    ex = ThreadPoolExecutor(max_workers=2)
    try:
        fut = ex.submit(_fetch_fundamental_impl, pure)
        try:
            snapshot = fut.result(timeout=_FUND_FETCH_TIMEOUT)
        except FuturesTimeout:
            fut.cancel()
            raise FuturesTimeout(f'基本面抓取超时({_FUND_FETCH_TIMEOUT}s)')
    finally:
        ex.shutdown(wait=False)   # 不等慢源，后台自然结束
    if not snapshot:
        raise RuntimeError('基本面抓取无结果')
    return snapshot


def _fund_akshare(pure):
    """基本面源A：akshare 财务指标（新浪源）。成功返回快照 dict，失败返回 None（带日志）。"""
    import akshare as ak
    import pandas as pd
    t0 = time.time()
    try:
        df = ak.stock_financial_analysis_indicator(symbol=pure, start_year=str(datetime.now().year - 1))
        if df is None or not len(df):
            log.warning(f"[DataSource] ✗ 基本面 akshare(新浪) {pure} 空数据 耗时={(time.time()-t0)*1000:.0f}ms")
            return None
        row = df.iloc[-1]  # DM-049：新浪返回正序（旧→新），最新报告期在末尾；原 iloc[0] 取到最旧期

        def g(*keys, default='--'):
            for k in keys:
                if k in df.columns:
                    v = row[k]
                    try:
                        if pd.isna(v) or v in (None, '', '-'):
                            continue
                        return f'{float(v):.2f}'
                    except (TypeError, ValueError):
                        return str(v)
            return default

        snap = {
            'report_date': str(row.get('日期', ''))[:10],
            'eps': g('摊薄每股收益(元)'),
            'bvps': g('每股净资产_调整后(元)'),
            'roe': g('净资产收益率(%)'),
            'gross_margin': g('销售毛利率(%)', '主营业务利润率(%)'),
            'net_margin': g('销售净利率(%)'),
            'debt_ratio': g('资产负债率(%)'),
            'rev_growth': g('主营业务收入增长率(%)'),
            'profit_growth': g('净利润增长率(%)'),
            # T257：value/financial preset 框架要求 现金流/周转率/流动比率，
            # akshare 同表即含这三列，此前未提取 ⇒ AI 被要求分析现金流/杜邦/财务结构却无数据。
            'ocf_per_share': g('每股经营性现金流(元)'),
            'asset_turnover': g('总资产周转率(次)'),
            'current_ratio': g('流动比率'),
        }
        log.info(f"[DataSource] ✓ 基本面 akshare(新浪) {pure} 报告期={snap['report_date']} ROE={snap['roe']}% 耗时={(time.time()-t0)*1000:.0f}ms")
        return snap
    except Exception as e:
        log.warning(f"[DataSource] ✗ 基本面 akshare(新浪) {pure} 失败: {str(e)[:80]} 耗时={(time.time()-t0)*1000:.0f}ms")
        return None


def _fund_datacenter(pure):
    """基本面源B：datacenter-web（EPS/ROE/营收/利润，字段较少，作兜底）。失败返回 None（带日志）。"""
    t0 = time.time()
    try:
        url = 'https://datacenter-web.eastmoney.com/api/data/v1/get'
        p = {
            'reportName': 'RPT_LICO_FN_CPD',
            'columns': 'ALL',
            'filter': f'(SECURITY_CODE="{pure}")',
            'pageNumber': '1', 'pageSize': '1',
            'sortColumns': 'REPORTDATE', 'sortTypes': '-1',   # DM-049：强制最新报告期排前（缺省排序不稳定会拿错期）
            'source': 'WEB', 'client': 'WEB',
        }
        d = _http_json(url, params=p, headers=_EA_HEADERS, timeout=8)
        if d and (d.get('result') or {}).get('data'):
            r = d['result']['data'][0]

            def _fmt(v):
                if v is None or v == '-':
                    return '--'
                try:
                    return f'{float(v):.2f}'
                except (TypeError, ValueError):
                    return str(v)

            snap = {
                'report_date': str(r.get('REPORTDATE', ''))[:10],
                'eps': _fmt(r.get('BASIC_EPS')),
                'roe': _fmt(r.get('WEIGHTAVG_ROE')),
                'rev_growth': _fmt(r.get('YSTZ')),
                'profit_growth': _fmt(r.get('SJLTZ')),
            }
            log.info(f"[DataSource] ✓ 基本面 datacenter-web {pure} 报告期={snap['report_date']} ROE={snap['roe']}% 耗时={(time.time()-t0)*1000:.0f}ms")
            return snap
        log.warning(f"[DataSource] ✗ 基本面 datacenter-web {pure} 无数据 耗时={(time.time()-t0)*1000:.0f}ms")
        return None
    except Exception as e:
        log.warning(f"[DataSource] ✗ 基本面 datacenter-web {pure} 失败: {str(e)[:80]} 耗时={(time.time()-t0)*1000:.0f}ms")
        return None


def _fetch_fundamental_impl(pure):
    """并行双源抓取基本面：akshare(新浪) 与 datacenter-web 同时发起，先回者胜。

    原串行实现：akshare 失败(可能耗时数秒~10s+)后才轮到 datacenter，15s 总超时内容易整链超时
    → 改为并行，任何一源先成功即返回（akshare 优先，字段更全）。
    """
    from concurrent.futures import ThreadPoolExecutor, as_completed
    ex = ThreadPoolExecutor(max_workers=2)
    futs = {
        ex.submit(_fund_akshare, pure): 'akshare',
        ex.submit(_fund_datacenter, pure): 'datacenter',
    }
    result = None
    try:
        for fut in as_completed(futs, timeout=13):
            try:
                s = fut.result(timeout=1)
            except Exception:
                s = None
            if s:
                result = s
                break  # 先回者胜
    except TimeoutError:
        pass
    finally:
        ex.shutdown(wait=False)  # 不等慢源，后台自然结束
    return result


_FUND_FETCH_TIMEOUT = 15  # 基本面抓取超时秒数

# 预取节流
_PREFETCH_LOCK = threading.Lock()
_PREFETCH_LAST = {}


def prefetch_fundamental(code):
    """后台线程预取基本面"""
    if not code:
        return
    try:
        now = time.time()
        with _PREFETCH_LOCK:
            last = _PREFETCH_LAST.get(code, 0)
            if now - last < 300:
                return
            _PREFETCH_LAST[code] = now
        threading.Thread(target=get_fundamental_snapshot, args=(code,), daemon=True).start()
    except Exception:
        pass


def get_fundamental_snapshot(code):
    """获取基本面快照；超时/失败返回 None（**不缓存失败** —— 下次请求即重试）。

    T205：经 `_fund_swr` 进程级 single-flight —— 同 code 的并发冷调用（含预取线程与请求线程
    同时冷）共享同一次抓取；原实现两边各抓一遍。
    """
    pure = _pure_code(code)
    snapshot, err = _fund_swr.get_or_build(pure, lambda: _build_fundamental(pure))
    if err is not None:
        log.warning(f"[Fundamental] ✗ {code} 获取失败/超时 → 不写缓存（下次请求重试）: {str(err)[:100]}")
        return None
    if snapshot:
        log.info(f"[Fundamental] ✓ {code} 报告期={snapshot.get('report_date')} ROE={snapshot.get('roe')}%")
    return snapshot


# ══════════════════════════════════════════════════════════════
#  扩展数据源（资金流 / 新闻舆情 / 龙虎榜 / 融资融券 / 股东户数）
#  统一走 data_source.py 多源弹性层
# ══════════════════════════════════════════════════════════════
_CAPITAL_CACHE = {}
_NEWS_CACHE = {}
_LHB_CACHE = {}
_MARGIN_CACHE = {}
_SHAREHOLDER_CACHE = {}
_EXT_LOCK = threading.Lock()


def _ext_cache_get(cache, code, max_age=3600):
    now = time.time()
    with _EXT_LOCK:
        cached = cache.get(code)
        if cached and now - cached[0] < max_age:
            return cached[1]
    return None


def _ext_cache_set(cache, code, data):
    with _EXT_LOCK:
        cache[code] = (time.time(), data)
        # DM-118：容量控制——超 2000 条时清理 1 小时前的过期项（原只存不删，盘前扫全市场长期运行内存持续增长）
        if len(cache) > 2000:
            now = time.time()
            _expired = [k for k, (t, _) in cache.items() if now - t > 3600]
            for k in _expired:
                cache.pop(k, None)


def get_capital_flow(code):
    """个股资金流（多源：Sina 主 → push2（如可用））。"""
    t0 = time.time()
    cached = _ext_cache_get(_CAPITAL_CACHE, code, max_age=600)
    if cached is not None:
        log.info(f"[DataSource] ✓ 资金流向 {code} (缓存命中 来源={cached.get('source','?')})")
        return cached
    from .data_source import get_capital_flow as _ds_cf
    result = _ds_cf(code)
    ms = (time.time() - t0) * 1000
    if result:
        _ext_cache_set(_CAPITAL_CACHE, code, result)
        log.info(f"[DataSource] ✓ 资金流向 {code} 来源={result.get('source','?')} 日期={result.get('date','--')} "
                 f"主力净流入={result.get('main_net', 0):,.0f}元 5日主力={result.get('main_5d') or '--'} 耗时={ms:.0f}ms")
    else:
        log.warning(f"[DataSource] ✗ 资金流向 {code} 所有数据源均失败 耗时={ms:.0f}ms")
    return result


def get_stock_news(code, limit=8):
    """个股新闻舆情（多源：东财搜索 → akshare → 新浪，顺序见 data_source.get_stock_news）。"""
    t0 = time.time()
    cached = _ext_cache_get(_NEWS_CACHE, code, max_age=1800)
    if cached is not None:
        log.info(f"[DataSource] ✓ 新闻舆情 {code} (缓存命中 {len(cached)}条)")
        return cached
    from .data_source import get_stock_news as _ds_news
    items = _ds_news(code, limit=limit)
    ms = (time.time() - t0) * 1000
    if items:
        _ext_cache_set(_NEWS_CACHE, code, items)
        log.info(f"[DataSource] ✓ 新闻舆情 {code} 获取 {len(items)} 条 最新: {items[0].get('time','')} {items[0].get('title','')[:30]} 耗时={ms:.0f}ms")
    else:
        log.warning(f"[DataSource] ✗ 新闻舆情 {code} 所有数据源均失败 耗时={ms:.0f}ms")
    return items


def get_lhb_record(code, limit=5):
    """个股龙虎榜历史上榜记录（datacenter-web）。"""
    t0 = time.time()
    cached = _ext_cache_get(_LHB_CACHE, code, max_age=7200)
    if cached is not None:
        log.info(f"[DataSource] ✓ 龙虎榜 {code} (缓存命中 共{cached.get('count',0)}次)")
        return cached
    from .data_source import get_lhb_record as _ds_lhb
    result = _ds_lhb(code, limit=limit)
    ms = (time.time() - t0) * 1000
    if result is not None:
        _ext_cache_set(_LHB_CACHE, code, result)
        log.info(f"[DataSource] ✓ 龙虎榜 {code} 历史上榜 {result.get('count',0)} 次 "
                 f"最近={result.get('latest','--')} 记录={result.get('records',[])} 耗时={ms:.0f}ms")
    else:
        log.warning(f"[DataSource] ✗ 龙虎榜 {code} 数据源失败 耗时={ms:.0f}ms")
    return result


def get_margin_flow(code):
    """个股融资融券余额。"""
    t0 = time.time()
    cached = _ext_cache_get(_MARGIN_CACHE, code, max_age=3600)
    if cached is not None:
        log.info(f"[DataSource] ✓ 融资融券 {code} (缓存命中 融资余额={cached.get('rzye',0):,.0f})")
        return cached
    from .data_source import get_margin as _ds_margin
    result = _ds_margin(code)
    ms = (time.time() - t0) * 1000
    if result:
        _ext_cache_set(_MARGIN_CACHE, code, result)
        log.info(f"[DataSource] ✓ 融资融券 {code} 日期={result.get('date','--')} "
                 f"融资余额={result.get('rzye',0):,.0f} 融券余额={result.get('rqye',0):,.0f} "
                 f"融资占比={result.get('rzyezb','--')}% 耗时={ms:.0f}ms")
    else:
        log.warning(f"[DataSource] ✗ 融资融券 {code} 数据源失败 耗时={ms:.0f}ms")
    return result


def get_shareholder_count(code):
    """股东户数变化。"""
    t0 = time.time()
    cached = _ext_cache_get(_SHAREHOLDER_CACHE, code, max_age=3600)
    if cached is not None:
        log.info(f"[DataSource] ✓ 股东户数 {code} (缓存命中 户数={cached.get('holder_num',0):,.0f})")
        return cached
    from .data_source import get_shareholders as _ds_holder
    result = _ds_holder(code)
    ms = (time.time() - t0) * 1000
    if result:
        _ext_cache_set(_SHAREHOLDER_CACHE, code, result)
        log.info(f"[DataSource] ✓ 股东户数 {code} 日期={result.get('date','--')} "
                 f"户数={result.get('holder_num',0):,.0f} 环比={result.get('holder_num_ratio','--')}% "
                 f"变化={result.get('change',0):+,.0f} 耗时={ms:.0f}ms")
    else:
        log.warning(f"[DataSource] ✗ 股东户数 {code} 数据源失败 耗时={ms:.0f}ms")
    return result
