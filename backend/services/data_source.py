# -*- coding: utf-8 -*-
"""
统一多源弹性数据层（data_source.py）
══════════════════════════════════════════════════════════════
数据源可用性（2026-08 实测验证）：
  ✅ vip.stock.finance.sina.com.cn — 资金流向（主力/超大单 + 历史序列）
  ✅ datacenter-web.eastmoney.com  — 龙虎榜/融资融券/股东户数/基本面
  ✅ akshare stock_news_em         — 个股新闻（东财搜索API，实测可用）
  ✅ hq.sinajs.cn                  — 实时行情
  ✅ qt.gtimg.cn                   — 腾讯实时行情（备用）
  ✅ feed.mix.sina.com.cn          — 新浪滚动新闻（兜底）
  ❌ push2.eastmoney.com           — 本网络被稳定阻断
  ❌ push2his.eastmoney.com        — 本网络被稳定阻断
  ❌ push2delay.eastmoney.com      — 本网络被稳定阻断（M14/2026-10-12 复测，原标"可用"已失效）

方案：
  每个数据类型配置多个数据源，按优先级级联降级；全局限速避免触发风控；
  带重试+退避+内存缓存；结果标注来源(source)与数据日期。
══════════════════════════════════════════════════════════════"""
import os
import time
import logging
import threading
from contextlib import contextmanager

import requests

log = logging.getLogger('stock-app')

# DM-122：本模块数据源（新浪/腾讯/东财/akshare）均为境内站点，不应经系统代理。
# requests 默认 trust_env=True，会读取 HTTP_PROXY/HTTPS_PROXY；若代理软件已退出而
# 环境变量仍留在进程里，请求会直接失败（ConnectionError / WinError 10061），
# 个股基本面、资金流向、新闻等全线拿不到数据。显式传 None 强制直连。
_NO_PROXY = {'http': None, 'https': None}


@contextmanager
def _no_proxy_env():
    """第三方库（akshare 等）自行发请求、无法传 proxies 参数，
    只能在其调用期间临时摘除代理环境变量（requests 每次请求都会重读环境）。
    """
    keys = ('HTTP_PROXY', 'HTTPS_PROXY', 'http_proxy', 'https_proxy',
            'ALL_PROXY', 'all_proxy')
    saved = {k: os.environ.pop(k, None) for k in keys}
    try:
        yield
    finally:
        for k, v in saved.items():
            if v is not None:
                os.environ[k] = v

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

# ── 全局限速：避免短时间大量请求触发数据源风控 ──────────────────
_MIN_INTERVAL = 0.20
_LAST_REQ_TIME = 0.0
_RATE_LOCK = threading.Lock()

# ── 限速优先级（R1 性能专项）：后台批量扫描线程 vs 用户交互线程 ──
# 根因：选股全池扫描（数百个请求）与用户交互请求共用同一限速队列，
# 交互请求（自选批量行情/K线查询）被扫描任务排队 40s+ → "点击很慢/卡死"。
# 方案：扫描线程（thread-local 标记）继续遵守 0.2s 限速保护数据源；
#       交互线程（未标记）跳过限速等待直接放行——交互请求量小，不会触发风控。
_THREAD_STATE = threading.local()


def mark_scan_thread():
    """标记当前线程为后台批量扫描线程（选股缓存/增量/全池扫描/财务刷新等）。
    该线程的 HTTP 请求遵守全局限速；未标记线程（用户 API 请求）优先放行。"""
    _THREAD_STATE.scanning = True


def is_scan_thread():
    return bool(getattr(_THREAD_STATE, 'scanning', False))


def _throttle():
    if not is_scan_thread():
        return  # 交互请求优先放行（量小；扫描线程仍持限速，数据源总压力可控）
    global _LAST_REQ_TIME
    wait = 0
    with _RATE_LOCK:
        now = time.time()
        # DM-078：扫描线程限速 0.2s→0.4s——全市场缓存并发拉腾讯K线会把本机 IP 打到
        # 腾讯/新浪限流（实测交互批量行情被连累 25s+ 超时），放慢后台节奏保护交互体验
        wait = 0.4 - (now - _LAST_REQ_TIME)
        if wait <= 0:
            _LAST_REQ_TIME = time.time()  # 无需等待：立即占用当前时刻
    if wait > 0:
        # DM-099：锁外 sleep——原实现锁内 sleep，扫描线程持锁休眠 0.4s 使全局限速
        # 退化为串行队列（其他扫描线程全阻塞等锁）；锁外睡 + 醒来回锁更新时刻
        time.sleep(wait)
        with _RATE_LOCK:
            _LAST_REQ_TIME = time.time()


# DM-111：http 失败日志降噪——同 URL 首次失败 WARNING，后续 DEBUG（防腾讯 WAF 501 刷屏）
_http_warned = set()


def http_get(url, params=None, headers=None, timeout=8, retries=2):
    """带全局限速 + 重试退避的 GET。失败返回 None。"""
    h = dict(_SINA_HEADERS)
    if headers:
        h.update(headers)
    last_err = None
    _key = url.split('?')[0][:80]
    for attempt in range(retries + 1):
        _throttle()
        try:
            r = requests.get(url, params=params, headers=h, timeout=timeout,
                             proxies=_NO_PROXY)
            if r.status_code == 200:
                _http_warned.discard(_key)
                return r
            last_err = f'HTTP {r.status_code}'
        except Exception as e:
            last_err = f'{type(e).__name__}: {str(e)[:60]}'
        time.sleep(0.4 * (attempt + 1))
    if _key in _http_warned:
        log.debug(f"[data_source] 请求失败 {url[:60]} <- {last_err}")
    else:
        _http_warned.add(_key)
        log.warning(f"[data_source] 请求失败 {url[:60]} <- {last_err}")
    return None


def http_json(url, params=None, headers=None, timeout=8, retries=2):
    r = http_get(url, params=params, headers=headers, timeout=timeout, retries=retries)
    if r is None:
        return None
    try:
        return r.json()
    except Exception:
        return None


def pure_code(code):
    for pre in ('sh', 'sz', 'bj'):
        if str(code).startswith(pre):
            return str(code)[2:]
    return str(code)


def sina_full_code(code):
    """新浪完整代码：shXXXXXX / szXXXXXX / bjXXXXXX

    DM-122：920 是北交所 2023 年后启用的新代码段。原实现只认 4x/8x 传统段，
    920 会落到末尾 `return f'sh{p}'` → 拼成 'sh920725'，新浪/腾讯/东财三源
    均查不到该代码，日志中大量 "三源均无有效数据: 920xxx" 即由此产生。
    """
    p = pure_code(code)
    if p.startswith('6'):
        return f'sh{p}'
    if p.startswith(('0', '3')):
        return f'sz{p}'
    if p.startswith(('4', '8', '920')):
        return f'bj{p}'
    return f'sh{p}'


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


# ══════════════════════════════════════════════════════════════
# 资金流向（多源）
#   Source A: 新浪资金流向 zjlrqs（主力/超大单 + 历史序列，实测可靠）
#   Source B: push2 实时资金流（本网络常被阻断，保留尝试）
# ══════════════════════════════════════════════════════════════
def get_capital_flow(code):
    """个股资金流。返回 {date, main_net, main_pct, super_net, big_net,
    mid_net, small_net, main_5d, source}；全失败返回 None。
    单位说明（实测确认 2026-08-20，勿改）：所有资金净额字段单位为【元】。
      - 东财 push2 的 f62/f78 单位天然为元；
      - 新浪 MoneyFlow.ssl_qsfx_zjlrqs 的 netamount/r0_net 实测同样为元
        （茅台600519 netamount=31,737,975≈3174万元，量级与 push2 的 -2.64亿 元一致；
        若按「万元」误读×1e4 会放大 1 万倍成 -3174亿，明显违背市场量级）。
      两源已同单位对齐，无需 ×1e4 换算。"""
    # Source A：东财实时（push2delay/push2 两域名实测均被 WAF 拦 → 有 host 级熔断，M14）
    snap = _capital_flow_push2(code)
    if snap is None:
        # Source B：新浪资金流向（无大/中/小单分级，兜底）
        snap = _capital_flow_sina(code)
    return snap


def _capital_flow_sina(code, timeout=8, retries=2):
    """新浪资金流向（主力/超大单 + 历史序列，可算5日主力合计）。
    字段：netamount=主力净额, ratioamount=主力占比(小数),
          r0_net=超大单净额, r0x_ratio=超大单占比。
    单位：netamount/r0_net 均为【元】（实测确认，与东财 push2 的 f62/f78 同单位）。
    timeout/retries 可调低用作「快速尝试」补 5 日（见 _capital_flow_push2）。"""
    full = sina_full_code(code)
    url = ('http://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/'
           'MoneyFlow.ssl_qsfx_zjlrqs?daima={}')
    r = http_get(url.format(full), headers=_SINA_HEADERS, timeout=timeout, retries=retries)
    if r is None:
        return None
    try:
        data = r.json()
        if not isinstance(data, list) or not data:
            return None
        row = data[0]  # 新浪返回最新在前
        # 5日主力净流入合计（最新在前，取前5条）
        main_5d = None
        try:
            main_5d = sum(float(x.get('netamount') or 0) for x in data[:5])
        except Exception:
            main_5d = None
        # 近5日超大单合计（用 r0_net）
        super_5d = None
        try:
            super_5d = sum(float(x.get('r0_net') or 0) for x in data[:5])
        except Exception:
            super_5d = None
        return {
            'source': '新浪财经',
            'date': str(row.get('opendate', ''))[:10],
            'main_net': _num(row.get('netamount')),
            'main_pct': round(_num(row.get('ratioamount')) * 100.0, 2),
            'super_net': _num(row.get('r0_net')),
            'big_net': None,   # 新浪不直接提供大单/中单/小单分级
            'mid_net': None,
            'small_net': None,
            'main_5d': main_5d,
            'super_5d': super_5d,
        }
    except Exception as e:
        log.warning(f"[资金流] 新浪解析失败 {code}: {str(e)[:80]}")
        return None


# ── M14：push2 家族「host 级失败熔断」 ────────────────────────────────
# 实测（tools/research/m14_reach_probe.py，2026-10-12）：push2delay / push2 / push2his
# **三个域名全部被 WAF 拦**（requests 直接 ConnectionError: RemoteDisconnected），
# 旧注释「push2delay 实测可用」已过时。原实现逐 host 试、retries=1 → 每次冷启白等
# ~3.8s（两跳 × 2 次尝试）且恒返回 None（必落 _capital_flow_sina 兜底）。
# 加 host 级熔断：失败后 _PUSH2_BREAKER_TTL 秒内直接跳过该 host；TTL 过后自动重试，
# 成功即清标记（源恢复即复活）。语义同 stock_service._push2_breaker（M13/DM-111）。
_PUSH2_HOSTS = ('push2delay.eastmoney.com', 'push2.eastmoney.com')
_PUSH2_BREAKER_TTL = 300.0     # 秒；与 stock_service._PUSH2_FAIL_TTL 对齐
_push2_dead_until = {}         # host -> 冷却截止时间戳
_push2_breaker_lock = threading.Lock()


def _push2_host_dead(host):
    """该 host 是否处于熔断冷却期（True=TTL 内直接跳过，不再发请求）。"""
    with _push2_breaker_lock:
        return _push2_dead_until.get(host, 0.0) > time.time()


def _push2_host_mark(host, ok):
    """记账一次 host 调用结果：成功清标记（立即复活），失败记 TTL 冷却。"""
    with _push2_breaker_lock:
        if ok:
            _push2_dead_until.pop(host, None)
        else:
            _push2_dead_until[host] = time.time() + _PUSH2_BREAKER_TTL


def _capital_flow_push2(code):
    """东财实时资金流快照（push2delay → push2 两跳；两域名实测均被 WAF 拦 → host 级熔断）。
    f62主力净额 f184主力占比 f78超大净额 f72大单净额 f84中单净额 f66小单净额 f124时间戳"""
    p_ = pure_code(code)
    secid = f"{'1' if p_.startswith('6') else '0'}.{p_}"
    p = {
        'secids': secid,
        'fields': 'f2,f12,f62,f66,f69,f72,f75,f78,f81,f84,f87,f124,f184',
    }
    d = None
    for host in _PUSH2_HOSTS:
        if _push2_host_dead(host):
            log.debug(f"[资金流] push2 host 熔断中，跳过 {host}")
            continue
        try:
            d = http_json(f'https://{host}/api/qt/ulist.np/get', params=p, headers=_EA_HEADERS, timeout=5, retries=1)
            if d:
                _push2_host_mark(host, True)
                break
            _push2_host_mark(host, False)
        except Exception:
            _push2_host_mark(host, False)
            continue
    if d is None:
        return None
    try:
        it = (d.get('data') or {}).get('diff') or []
        if not it:
            return None
        row = it[0]
        _ts = _num(row.get('f124'))
        _date = time.strftime('%Y-%m-%d', time.localtime(_ts)) if _ts > 1e9 else None
        result = {
            'source': '东财实时',
            'date': _date,
            'main_net': _num(row.get('f62')),
            'main_pct': round(_num(row.get('f184')) / 100.0, 2),
            'super_net': _num(row.get('f78')),
            'big_net': _num(row.get('f72')),
            'mid_net': _num(row.get('f84')),
            'small_net': _num(row.get('f66')),
            'main_5d': None,
            'super_5d': None,   # DM-054：东财快照无 5 日字段，原漏初始化致前端"超大5日"恒 --
        }
        # 5日主力/超大单：新浪接口补（若可用）
        # DO-041：改为快速尝试（retries=0, timeout≤3s）——原固定 timeout=8/retries=2 同步拖慢整链；
        # 5 日缺失前端有 "--" 兜底。新浪慢/断时不阻塞 get_capital_flow 返回。
        sina = _capital_flow_sina(code, timeout=3, retries=0)
        if sina:
            if sina.get('main_5d') is not None:
                result['main_5d'] = sina['main_5d']
            if sina.get('super_5d') is not None:
                result['super_5d'] = sina['super_5d']
        return result
    except Exception as e:
        log.warning(f"[资金流] push2解析失败 {code}: {str(e)[:80]}")
        return None


# ══════════════════════════════════════════════════════════════
# 新闻舆情（多源）
#   Source A: 东财搜索 search-api-web（R1：实测稳定且快，提前为首选）
#   Source B: akshare stock_news_em（本网络偶发慢拖累首拉，降为第二兜底）
#   Source C: 新浪滚动新闻（通用兜底）
# ══════════════════════════════════════════════════════════════
def get_stock_news(code, limit=8):
    """个股新闻。返回 [{title,time,source,url}]；失败返回 None。"""
    pure = pure_code(code)
    # R1 性能：东财搜索优先（稳定且快），akshare 偶发慢拖累首拉 → 降为第二兜底，新浪最后
    items = _news_eastmoney_search(pure, limit)
    if items:
        return _clean_news_titles(items)
    items = _news_akshare(pure, limit)
    if items:
        return _clean_news_titles(items)
    return _clean_news_titles(_news_sina_fallback(pure, limit) or [])


def _clean_news_titles(items):
    """清理新闻标题的搜索高亮标签（东财搜索返回标题带 <em>xxx</em> 高亮标记，
    前端直接显示会出现『丽尚国潮(<em>600738</em>.SH)』这类原文标签）。统一出口清理，覆盖所有源。
    注意：源函数先做 title[:90] 截断可能把标签切半（如 '</em>' 被切成 '</'）——
    完整标签正则匹配不到残缺尾巴，需额外删除末尾未闭合的 '<...' 片段。"""
    import re as _re
    _tag_re = _re.compile(r'</?[a-zA-Z][^>]*>')
    _tail_re = _re.compile(r'<[^>]*$')  # 末尾残缺标签（截断切半产生的孤立 '<' 或 '</'）
    for it in items or []:
        if it and it.get('title'):
            t = _tag_re.sub('', str(it['title']))
            t = _tail_re.sub('', t)
            it['title'] = t.strip()
    return items


def _news_akshare(code, limit):
    try:
        import akshare as ak
    except Exception:
        return None
    try:
        # DM-122：akshare 内部用 requests 且无法传 proxies，临时摘除代理环境变量
        with _no_proxy_env():
            df = ak.stock_news_em(symbol=code)
        if df is None or len(df) == 0:
            return None
        items = []
        for _, r in df.head(limit).iterrows():
            title = str(r.get('新闻标题', '') or '')
            if not title:
                continue
            items.append({
                'title': title[:90],
                'time': str(r.get('发布时间', ''))[:16],
                'source': str(r.get('文章来源', ''))[:20],
                'url': str(r.get('新闻链接', '')),
            })
        return items or None
    except Exception as e:
        log.warning(f"[新闻] akshare失败 {code}: {str(e)[:60]}")
        return None


def _news_eastmoney_search(code, limit):
    import json as _json
    param = {
        'uid': '', 'keyword': code, 'type': ['cmsArticleWebOld'],
        'client': 'web', 'clientType': 'web',
        'param': {'cmsArticleWebOld': {'searchScope': 'default', 'sort': 'default',
                                        'pageIndex': 1, 'pageSize': limit}},
    }
    url = 'https://search-api-web.eastmoney.com/search/jsonp'
    r = http_get(url, params={'cb': 'cb', 'param': _json.dumps(param, ensure_ascii=False)},
                 headers={'Referer': 'https://so.eastmoney.com/'}, timeout=8)
    if r is None:
        return None
    try:
        txt = r.text
        s = txt.find('(')
        e = txt.rfind(')')
        if s == -1 or e == -1:
            return None
        d = _json.loads(txt[s + 1:e])
        arts = ((d.get('result') or {}).get('cmsArticleWebOld')) or []
        items = []
        for a in arts[:limit]:
            t = a.get('title') or ''
            if not t:
                continue
            items.append({
                'title': t[:90],
                'time': str(a.get('date', ''))[:16],
                'source': str(a.get('mediaName', ''))[:20],
                'url': str(a.get('url', '')),
            })
        return items or None
    except Exception as e:
        log.warning(f"[新闻] 东财搜索解析失败 {code}: {str(e)[:60]}")
        return None


def _news_sina_fallback(code, limit):
    """新浪财经滚动新闻（通用兜底，不保证个股相关）。"""
    url = 'https://feed.mix.sina.com.cn/api/roll/get'
    p = {'pageid': '153', 'lid': '2516', 'num': str(limit), 'page': '1'}
    r = http_get(url, params=p, headers={'Referer': 'https://finance.sina.com.cn/'}, timeout=8)
    if r is None:
        return None
    try:
        d = r.json()
        arts = (d.get('result') or {}).get('data') or []
        items = []
        for a in arts[:limit]:
            t = a.get('title') or ''
            if not t:
                continue
            _c = a.get('ctime')
            try:
                _ct = float(_c)
                _time = time.strftime('%Y-%m-%d %H:%M', time.localtime(_ct)) if _ct > 1e9 else str(_c)[:16]
            except (TypeError, ValueError):
                _time = str(_c)[:16]
            items.append({
                'title': t[:90],
                'time': _time,
                'source': '新浪财经',
                'url': str(a.get('url', '')),
            })
        return items or None
    except Exception:
        return None


# ══════════════════════════════════════════════════════════════
# 龙虎榜（datacenter-web，实测可用）
# ══════════════════════════════════════════════════════════════
def get_lhb_record(code, limit=5):
    """个股龙虎榜历史上榜记录。返回 {count, records:[交易日], latest}。失败返回 None。"""
    pure = pure_code(code)
    url = 'https://datacenter-web.eastmoney.com/api/data/v1/get'
    p = {
        'reportName': 'RPT_DAILYBILLBOARD_DETAILSNEW',
        'columns': 'ALL',
        'filter': f'(SECURITY_CODE="{pure}")',
        'pageNumber': '1', 'pageSize': str(limit),
        'sortColumns': 'TRADE_DATE', 'sortTypes': '-1',
        'source': 'WEB', 'client': 'WEB',
    }
    d = http_json(url, params=p, headers=_EA_HEADERS, timeout=12)
    if d is None:
        return None
    try:
        rows = (d.get('result') or {}).get('data')
        if not rows:
            return {'count': 0, 'records': [], 'latest': None, 'source': '东财数据中心'}
        dates = [str(r.get('TRADE_DATE', ''))[:10] for r in rows if r.get('TRADE_DATE')]
        cnt = (d.get('result') or {}).get('count')
        return {
            'count': int(cnt) if cnt else len(rows),
            'records': dates,
            'latest': dates[0] if dates else None,
            'source': '东财数据中心',
        }
    except Exception as e:
        log.warning(f"[龙虎榜] 解析失败 {code}: {str(e)[:60]}")
        return None


# ══════════════════════════════════════════════════════════════
# 融资融券（datacenter-web，实测可用）
# ══════════════════════════════════════════════════════════════
def get_margin(code):
    """个股融资融券余额。返回 {date, rzye, rqye, rzmre, rqyl, rzyezb, rqmc, rzrqye}；失败返回 None。"""
    pure = pure_code(code)
    url = 'https://datacenter-web.eastmoney.com/api/data/v1/get'
    p = {
        'reportName': 'RPTA_WEB_RZRQ_GGMX',
        'columns': 'ALL',
        'filter': f'(SCODE="{pure}")',
        'pageNumber': '1', 'pageSize': '1',
        'sortColumns': 'DATE', 'sortTypes': '-1',
        'source': 'WEB', 'client': 'WEB',
    }
    d = http_json(url, params=p, headers=_EA_HEADERS, timeout=12)
    if d is None:
        return None
    try:
        rows = (d.get('result') or {}).get('data')
        if not rows:
            return None
        r = rows[0]
        return {
            'date': str(r.get('DATE', ''))[:10],
            'rzye': _num(r.get('RZYE')),
            'rqye': _num(r.get('RQYE')),
            'rzmre': _num(r.get('RZMRE')),
            'rqyl': _num(r.get('RQYL')),
            'rzyezb': round(_num(r.get('RZYEZB')), 2),
            'rqmc': _num(r.get('RQMCL')),
            'rzrqye': _num(r.get('RZRQYE')),
        }
    except Exception as e:
        log.warning(f"[融资融券] 解析失败 {code}: {str(e)[:60]}")
        return None


# ══════════════════════════════════════════════════════════════
# 股东户数（datacenter-web，实测可用）
# ══════════════════════════════════════════════════════════════
def get_shareholders(code, limit=1):
    """股东户数变化。返回 {date, holder_num, holder_num_ratio, change}；失败返回 None。"""
    pure = pure_code(code)
    url = 'https://datacenter-web.eastmoney.com/api/data/v1/get'
    p = {
        'reportName': 'RPT_HOLDERNUM_DET',
        'columns': 'ALL',
        'filter': f'(SECURITY_CODE="{pure}")',
        'pageNumber': '1', 'pageSize': str(limit),
        'sortColumns': 'END_DATE', 'sortTypes': '-1',
        'source': 'WEB', 'client': 'WEB',
    }
    d = http_json(url, params=p, headers=_EA_HEADERS, timeout=12)
    if d is None:
        return None
    try:
        rows = (d.get('result') or {}).get('data')
        if not rows:
            return None
        r = rows[0]
        return {
            'date': str(r.get('END_DATE', ''))[:10],
            'holder_num': _num(r.get('HOLDER_NUM')),
            'pre_holder_num': _num(r.get('PRE_HOLDER_NUM')),
            'holder_num_ratio': round(_num(r.get('HOLDER_NUM_RATIO')), 2),
            'change': _num(r.get('HOLDER_NUM_CHANGE')),
        }
    except Exception as e:
        log.warning(f"[股东户数] 解析失败 {code}: {str(e)[:60]}")
        return None


# ══════════════════════════════════════════════════════════════
# 股票基本信息（datacenter-web，实测可用）
# ══════════════════════════════════════════════════════════════
_EA_DC_URL = 'https://datacenter-web.eastmoney.com/api/data/v1/get'


def _f10_secucode_candidates(pure):
    """东财 F10 的 `SECUCODE` 候选（按序尝试，命中即止）。

    T191 根因：北交所**旧码**（43xxxx/83xxxx 等 4/8 段非 920）在东财登记为 **`.NQ`**
    （全国中小企业股份转让系统），用 `.BJ` 查恒空 —— 这正是「43/83 在 F10 侧
    `fundamental=None`、`总股本/流通股/行业` 恒 `--`」的根因：**数据在，只是后缀错配**。
    920 新码与沪/深/创业板/科创板分别为 `.BJ`/`.SH`/`.SZ`（各只 1 次请求，不多打网络）。
    """
    p = str(pure)
    if p.startswith('6'):
        return [f'{p}.SH']
    if p.startswith(('0', '3')):
        return [f'{p}.SZ']
    if p.startswith('920'):
        return [f'{p}.BJ']
    if p.startswith(('4', '8')):
        return [f'{p}.BJ', f'{p}.NQ']
    return [p]


def _f10_rows(report_name, pure, sort_columns=None, timeout=8):
    """按 `_f10_secucode_candidates` 依次查 F10 报告，返回 (首个非空行, 命中的 SECUCODE)。"""
    base = {
        'reportName': report_name, 'columns': 'ALL',
        'pageNumber': '1', 'pageSize': '1',
        'source': 'WEB', 'client': 'WEB',
    }
    if sort_columns:
        base['sortColumns'] = sort_columns
        base['sortTypes'] = '-1'
    for sec in _f10_secucode_candidates(pure):
        try:
            d = http_json(_EA_DC_URL, params={**base, 'filter': f'(SECUCODE="{sec}")'},
                          headers=_EA_HEADERS, timeout=timeout)
        except Exception:
            continue
        rows = (d.get('result') or {}).get('data') if d else None
        if rows:
            return rows[0], sec
    return None, None


def get_stock_fundamental(code):
    """东财数据中心基本面（EPS/ROE/营收/利润增速）+ 股本（总股本/流通股）+ 行业。失败返回 None。

    T191：**不再因业绩报表无行而早退** —— 北交所旧码（43/83）在 `RPT_LICO_FN_CPD`
    （业绩报表）无行，但 `RPT_F10_BASIC_ORGINFO`（注册股本/行业，`.NQ` 后缀）与
    `RPT_F10_EH_EQUITY`（股本结构）**有记录**；原实现在 LICO 无行时直接 `return None`，
    把「总股本/流通股/行业」一并丢掉（这也是 T187 的 profile 兜底对这批股无效的原因）。
    三个字段全部来自东财**真值**，不做「市值÷现价」派生（DM-608 裁决）。
    """
    pure = pure_code(code)

    # ① 业绩报表（原主查询；无行不再早退）
    r = None
    try:
        d = http_json(_EA_DC_URL, params={
            'reportName': 'RPT_LICO_FN_CPD', 'columns': 'ALL',
            'filter': f'(SECURITY_CODE="{pure}")',
            'pageNumber': '1', 'pageSize': '1',
            'sortColumns': 'REPORTDATE', 'sortTypes': '-1',   # DM-049：强制最新报告期排前
            'source': 'WEB', 'client': 'WEB',
        }, headers=_EA_HEADERS, timeout=10)
        if d:
            rows = (d.get('result') or {}).get('data')
            r = rows[0] if rows else None
    except Exception as e:
        log.warning(f"[基本面] 业绩报表失败 {code}: {str(e)[:60]}")

    # ② 组织机构（注册股本 → 总股本；证监会行业 → 行业）
    org, _org_sec = _f10_rows('RPT_F10_BASIC_ORGINFO', pure, timeout=8)
    # ③ 股本结构（TOTAL_SHARES → 总股本；LISTED_A_SHARES → 流通股；单位＝股）
    eq, _eq_sec = _f10_rows('RPT_F10_EH_EQUITY', pure, sort_columns='END_DATE', timeout=8)

    if r is None and org is None and eq is None:
        return None
    # 备注：北交所旧码在 .NQ 下有记录（见 _f10_secucode_candidates 注释）

    # 总股本：优先 REG_CAPITAL（万元）× 1e4（既有口径，主板逐位不变）；缺则用股本结构精确值
    total_share = 0
    try:
        reg = (org or {}).get('REG_CAPITAL')
        if reg:
            total_share = float(reg) * 1e4
    except Exception:
        total_share = 0
    if not total_share:
        try:
            if eq and eq.get('TOTAL_SHARES'):
                total_share = float(eq['TOTAL_SHARES'])
        except Exception:
            total_share = 0

    # 流通股：东财股本结构 `LISTED_A_SHARES`（A 股上市流通股，单位＝股）—— 真值，非派生；
    # 与既有「流通市值 ÷ 现价」口径一致（实测 430047 1.801 亿 / 600036 206.29 亿 逐位吻合）。
    circulate_share = 0
    try:
        if eq and eq.get('LISTED_A_SHARES'):
            circulate_share = float(eq['LISTED_A_SHARES'])
    except Exception:
        circulate_share = 0

    # 行业：证监会行业分类（与本地 industry_cache 同族口径），回落东财行业 EM2016
    industry = ''
    if org:
        industry = org.get('INDUSTRYCSRC1') or org.get('EM2016') or ''

    try:
        return {
            'name': (r or {}).get('SECURITY_NAME_ABBR') or (org or {}).get('SECURITY_NAME_ABBR', ''),
            'code': (r or {}).get('SECURITY_CODE') or (org or {}).get('SECURITY_CODE', ''),
            'report_date': str((r or {}).get('REPORTDATE', ''))[:10],
            'eps': (r or {}).get('BASIC_EPS'),
            'bps': (r or {}).get('BPS'),
            'roe': (r or {}).get('WEIGHTAVG_ROE'),
            'revenue': (r or {}).get('TOTAL_OPERATE_INCOME'),
            'net_profit': (r or {}).get('PARENT_NETPROFIT'),
            'rev_growth': (r or {}).get('YSTZ'),
            'profit_growth': (r or {}).get('SJLTZ'),
            'total_share': total_share,
            'circulate_share': circulate_share,
            'industry': industry,
        }
    except Exception as e:
        log.warning(f"[基本面] datacenter 解析失败 {code}: {str(e)[:60]}")
        return None
