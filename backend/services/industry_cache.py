"""行业分类缓存（baostock query_stock_industry，全市场 5540 条）
- refresh_industry_map(): 拉全市场行业分类 → SQLite
- get_industry_map(): {code: {industry, classification}} 缓存 7 天
"""
import os
import json
import sqlite3
import logging
import threading
import time

log = logging.getLogger('stock-app')

_INDUSTRY_DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'data', 'industry_cache.db')
_META_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'data', 'industry_cache_meta.json')
_CACHE_TTL = 7 * 24 * 3600

_lock = threading.Lock()
_refreshing = threading.Event()


def _ensure_db():
    os.makedirs(os.path.dirname(_INDUSTRY_DB), exist_ok=True)
    conn = sqlite3.connect(_INDUSTRY_DB, timeout=10)
    conn.execute('CREATE TABLE IF NOT EXISTS industry ('
                 'code TEXT PRIMARY KEY, name TEXT, industry TEXT, classification TEXT, updated_at REAL)')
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
    meta = _read_meta()
    return bool(meta.get('updated_at')) and (time.time() - meta.get('updated_at', 0)) < _CACHE_TTL


def get_industry_map():
    """返回 {code: {name, industry, classification}}，code 为 6 位纯数字"""
    if not os.path.exists(_INDUSTRY_DB):
        return {}
    conn = None
    try:
        # DM-079：只读路径禁止 _ensure_db——其 CREATE TABLE IF NOT EXISTS 即使表已存在
        # 也争写锁，并发请求互相等锁最长 timeout=10s（py-spy 实证卡在 SELECT 等锁）。
        # 直接只读连接 + 短超时，写路径（refresh）才建表。
        conn = sqlite3.connect(_INDUSTRY_DB, timeout=3)
        cur = conn.execute('SELECT code, name, industry, classification FROM industry')
        out = {}
        for row in cur.fetchall():
            out[row[0]] = {'name': row[1], 'industry': row[2], 'classification': row[3]}
        return out
    except Exception as e:
        log.warning(f"[行业缓存] 读取失败: {e}")
        return {}
    finally:
        # DM-079：异常路径也关闭连接（Windows sqlite 文件锁滞留到 GC 问题）
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def get_industry(code):
    """单只行业查询（T173）：`code` 为 6 位纯数字，返回行业字符串，查不到返回 ''。

    与 `get_industry_map()` 的区别：**不整表物化**（5000+ 行的 dict 分配），只取一行 ——
    供 `/api/stock/info` 的 push2 增值源被 WAF 拦时做**零网络的行业兜底**（每只 ≤1 次/缓存周期）。
    同样遵守 DM-079：只读路径不建表、短超时、异常路径也关连接。
    """
    if not code:
        return ''
    if not os.path.exists(_INDUSTRY_DB):
        return ''
    conn = None
    try:
        conn = sqlite3.connect(_INDUSTRY_DB, timeout=3)
        row = conn.execute('SELECT industry FROM industry WHERE code = ?', (str(code),)).fetchone()
        return (row[0] or '') if row else ''
    except Exception as e:
        log.warning(f"[行业缓存] 单只查询失败 {code}: {e}")
        return ''
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def refresh_industry_map():
    """baostock 拉全市场行业分类。返回条数。"""
    if _refreshing.is_set():
        return 0
    with _lock:
        if _refreshing.is_set():
            return 0
        _refreshing.set()
    try:
        import baostock as bs
        lg = bs.login()
        if lg.error_code != '0':
            log.warning(f"[行业缓存] baostock 登录失败: {lg.error_msg}")
            return 0
        rs = bs.query_stock_industry()
        rows = []
        while rs.error_code == '0' and rs.next():
            r = rs.get_row_data()
            try:
                code = str(r[1])
                # sh.600000 → 600000
                pure = code.split('.')[-1] if '.' in code else code
                rows.append((pure, str(r[2]), str(r[3]), str(r[4]), time.time()))
            except (IndexError, ValueError):
                continue
        # DM-099：bs.logout/conn.close 移到 finally（异常路径也清理，防会话/文件锁滞留）
        conn = _ensure_db()
        conn.executemany('INSERT OR REPLACE INTO industry VALUES (?,?,?,?,?)', rows)
        conn.commit()
        if rows:
            _write_meta({'updated_at': time.time(), 'rows': len(rows)})
        else:
            # ── T172：0 行时**不刷新** `updated_at` ──────────────────────────
            # 原实现把「登录成功但查询返回空」也标成新鲜（`_CACHE_TTL`=7 天）⇒
            # `is_fresh()` 恒 True，行业列全空却被当成「缓存有效」，7 天内不再重试。
            log.warning("[行业缓存] ⚠ 拉取 0 行 → 不刷新 updated_at（保留旧时间戳，下次重试）")
        log.info(f"[行业缓存] 刷新完成: {len(rows)} 只")
        return len(rows)
    except Exception as e:
        log.error(f"[行业缓存] 刷新异常: {e}")
        return 0
    finally:
        # DM-099：异常路径也清理 baostock 会话 + sqlite 连接（原实现只在正常路径 logout/close）
        try:
            if 'bs' in locals() and bs is not None:
                try:
                    bs.logout()
                except Exception:
                    pass
        except Exception:
            pass
        try:
            if 'conn' in locals() and conn is not None:
                conn.close()
        except Exception:
            pass
        _refreshing.clear()


if __name__ == '__main__':
    n = refresh_industry_map()
    m = get_industry_map()
    sample = m.get('600519') or m.get('000001')
    print(f'刷新 {n} 条，缓存 {len(m)} | 样例: {sample}')
