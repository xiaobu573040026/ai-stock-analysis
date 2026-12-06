"""全市场财务数据缓存（东财 datacenter 业绩报表，最新报告期）
- refresh_fund_cache(): 拉全市场最新报告期（EPS/ROE/营收/净利/增速），SQLite 幂等存储
- get_fundamental_map(): 返回 {code: {name, report_date, eps, roe, revenue, net_profit, rev_growth, profit_growth}}
- 缓存 24h；多线程安全（全局锁）
"""
import os
import json
import sqlite3
import logging
import threading
import time
import urllib.request

log = logging.getLogger('stock-app')

_FUND_DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'data', 'fund_cache.db')
_META_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'data', 'fund_cache_meta.json')
_CACHE_TTL = 24 * 3600  # 24 小时

_lock = threading.Lock()
_refreshing = threading.Event()

_EA_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36',
    'Referer': 'https://data.eastmoney.com/',
}

# DM-122：东财为境内站点，不应经系统代理。urllib 默认读 HTTP_PROXY/HTTPS_PROXY，
# 代理软件退出后环境变量仍在会导致请求失败（WinError 10061）。
_direct_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _http_json(url, params, timeout=10, retries=1):
    import urllib.request
    import urllib.parse
    for attempt in range(retries + 1):
        try:
            qs = urllib.parse.urlencode(params)
            req = urllib.request.Request(f'{url}?{qs}', headers=_EA_HEADERS)
            with _direct_opener.open(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode('utf-8', 'replace'))
        except Exception:
            if attempt >= retries:
                return None
            time.sleep(0.5)
    return None


def _ensure_db():
    os.makedirs(os.path.dirname(_FUND_DB), exist_ok=True)
    conn = sqlite3.connect(_FUND_DB, timeout=10)
    conn.execute('CREATE TABLE IF NOT EXISTS fundamentals ('
                 'code TEXT PRIMARY KEY, name TEXT, report_date TEXT,'
                 'eps REAL, roe REAL, revenue REAL, net_profit REAL,'
                 'rev_growth REAL, profit_growth REAL, updated_at REAL)')
    conn.commit()
    return conn


def _read_meta():
    try:
        with open(_META_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}


def _write_meta(meta):
    try:
        with open(_META_FILE, 'w', encoding='utf-8') as f:
            json.dump(meta, f, ensure_ascii=False)
    except Exception:
        pass


def is_fresh():
    """缓存是否新鲜（24h 内）"""
    meta = _read_meta()
    updated = meta.get('updated_at', 0)
    return bool(updated) and (time.time() - updated) < _CACHE_TTL


def get_fundamental_map():
    """返回 {code: {name, report_date, eps, roe, revenue, net_profit, rev_growth, profit_growth}}"""
    if not os.path.exists(_FUND_DB):
        return {}
    conn = None
    try:
        # DM-079：只读路径不走 _ensure_db（CREATE TABLE 争写锁），直接只读连接 + 短超时
        conn = sqlite3.connect(_FUND_DB, timeout=3)
        cur = conn.execute('SELECT code, name, report_date, eps, roe, revenue, net_profit, rev_growth, profit_growth FROM fundamentals')
        out = {}
        for row in cur.fetchall():
            code = row[0]
            out[code] = {
                'code': code, 'name': row[1], 'report_date': row[2],
                'eps': row[3], 'roe': row[4], 'revenue': row[5],
                'net_profit': row[6], 'rev_growth': row[7], 'profit_growth': row[8],
            }
        return out
    except Exception as e:
        log.warning(f"[财务缓存] 读取失败: {e}")
        return {}
    finally:
        # DM-079：异常路径也关闭连接
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def refresh_fund_cache(codes_filter=None):
    """拉取全市场最新报告期财务数据。codes_filter: 限定拉取范围（减少请求量）。返回成功条数。"""
    if _refreshing.is_set():
        return 0
    with _lock:
        if _refreshing.is_set():
            return 0
        _refreshing.set()
    try:
        url = 'https://datacenter-web.eastmoney.com/api/data/v1/get'
        conn = _ensure_db()
        total_rows = 0
        seen_codes = set()
        no_new_pages = 0
        page = 1
        page_size = 500
        last_report_date = ''
        _incomplete = False   # T172：本轮刷新是否「中途失败/被截断」
        while page <= 60:
            d = _http_json(url, {
                'reportName': 'RPT_LICO_FN_CPD', 'columns': 'ALL',
                'pageNumber': str(page), 'pageSize': str(page_size),
                'source': 'WEB', 'client': 'WEB',
                'sortColumns': 'REPORTDATE', 'sortTypes': '-1',
            })
            rows = ((d or {}).get('result') or {}).get('data') or []
            if not rows:
                # 空页：`_http_json` 失败返回 None ⇒ rows=[]（源挂），或正常翻页到底。
                # T172：正常收尾只有「上一页不满一页」这一条路（`len(rows) < page_size`
                # 分支）——走到这里说明是**中途中断**（含第 1 页就失败），标为不完整。
                _incomplete = True
                break
            report_date = str(rows[0].get('REPORTDATE', ''))[:10]
            if not last_report_date:
                last_report_date = report_date
            batch = []
            new_codes = 0
            for r in rows:
                code = str(r.get('SECURITY_CODE', ''))
                if not code:
                    continue
                if codes_filter is not None and code not in codes_filter:
                    continue
                if code not in seen_codes:
                    seen_codes.add(code)
                    new_codes += 1
                batch.append((
                    code, str(r.get('SECURITY_NAME_ABBR', '')), report_date,
                    r.get('BASIC_EPS'), r.get('WEIGHTAVG_ROE'),
                    r.get('TOTAL_OPERATE_INCOME'), r.get('PARENT_NETPROFIT'),
                    r.get('YSTZ'), r.get('SJLTZ'), time.time(),
                ))
            cur = conn.cursor()
            cur.executemany('INSERT OR REPLACE INTO fundamentals VALUES (?,?,?,?,?,?,?,?,?,?)', batch)
            conn.commit()
            total_rows += len(batch)
            # 连续 3 页无新股票 → 已覆盖全市场，停止
            if new_codes == 0:
                no_new_pages += 1
                if no_new_pages >= 3:
                    break
            else:
                no_new_pages = 0
            if len(rows) < page_size:
                break
            page += 1
        # DM-099：连接关闭移到 finally（异常路径也关，防 sqlite 文件锁滞留至 GC）
        # ── T172：「失败结果写进成功缓存」收口 ────────────────────────────────
        # 原实现无条件 `_write_meta({'updated_at': time.time(), ...})` ⇒ 源挂时
        # `_http_json` 返回 None → rows=[] → 立即 break → **空/残缺数据被标成新鲜 24 小时**
        # （`is_fresh()` True ⇒ selection 路由不再触发重试，用户 24h 看不到基本面/行业）。
        # 修法：只有「完整翻页收尾且确有数据」才刷新 `updated_at`；否则保留旧时间戳 ⇒
        # `is_fresh()` 仍为 False ⇒ 下一次选股请求继续后台重试（数据本身仍增量写库，不丢）。
        if _incomplete or total_rows == 0:
            log.warning(f"[财务缓存] ⚠ 刷新不完整（写入 {total_rows} 条 / 停在第 {page} 页）"
                        f"→ 不刷新 updated_at（保留旧时间戳，下次重试）")
        else:
            _write_meta({'updated_at': time.time(), 'rows': total_rows, 'codes': len(seen_codes), 'report_date': last_report_date})
        log.info(f"[财务缓存] 刷新完成: {len(seen_codes)} 只 (写入 {total_rows} 条, 最新报告期 {last_report_date})")
        return len(seen_codes)
    except Exception as e:
        log.error(f"[财务缓存] 刷新异常: {e}")
        return 0
    finally:
        # DM-099：异常路径也关闭连接（原实现正常路径 169 行 close，异常时 conn 滞留）
        try:
            if conn is not None:
                conn.close()
        except Exception:
            pass
        _refreshing.clear()


if __name__ == '__main__':
    n = refresh_fund_cache()
    print(f'刷新 {n} 条')
    m = get_fundamental_map()
    sample = m.get('600519') or m.get('000001')
    print('样例:', sample)
