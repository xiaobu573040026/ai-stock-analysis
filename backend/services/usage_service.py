"""
AI 调用用量统计服务
记录每次 LLM 调用（token/耗时/成败），存储到 SQLite ai_usage 表，
提供汇总统计（总 token、按模型、按天、成功率、平均耗时）。
"""
import os
import json
import time
import logging
import threading
from datetime import datetime, timedelta

from ..database.connection import get_db

log = logging.getLogger('stock-app')

_lock = threading.Lock()
_MAX_RECORDS = 3000  # 只保留最近 3000 条，防止无限膨胀
# T233：高水位余量——仅当行数 > _MAX_RECORDS + _TRIM_MARGIN 才修剪（而非每插入一行都修剪）。
# 给「真服务探针」的清理信号（persist_isolation.mark/cleanup）留出回撤窗口：合成写入的瞬态尖峰
# （如 t198 一次写 30~60 行）会把最旧的真实历史行永久挤出保留窗，而清理信号只在事后删合成行、
# 无法恢复被挤出的真实行（实测 2983→2970，净丢 13 行真实用量）。
_TRIM_MARGIN = 300


def record_usage(entry):
    """记录一次调用。entry: {ts, model, prompt_tokens, completion_tokens, total_tokens, ms, type, ok}"""
    if not entry or not entry.get('ts'):
        return
    with _lock:
        try:
            # 将 unix timestamp 转为 datetime 字符串
            ts = entry.get('ts', 0)
            created_at = datetime.fromtimestamp(ts).strftime('%Y-%m-%d %H:%M:%S') if ts else ''
            with get_db() as db:
                db.execute(
                    'INSERT INTO ai_usage (model, prompt_tokens, completion_tokens, total_tokens, '
                    'latency_ms, request_type, symbol, success, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                    (
                        entry.get('model', ''),
                        entry.get('prompt_tokens', 0),
                        entry.get('completion_tokens', 0),
                        entry.get('total_tokens', 0),
                        entry.get('ms', 0),
                        entry.get('type', ''),
                        entry.get('symbol', ''),
                        1 if entry.get('ok') else 0,
                        created_at,
                    )
                )
                # T233 高水位修剪：仅当行数显著超出保留窗才修剪。原实现每插入一行都修剪，
                # 合成写入的瞬态尖峰会把最旧的真实行永久挤出保留窗（清理信号删合成行后无法恢复）。
                n = db.execute('SELECT COUNT(*) FROM ai_usage').fetchone()[0]
                if n > _MAX_RECORDS + _TRIM_MARGIN:
                    db.execute(
                        'DELETE FROM ai_usage WHERE id NOT IN '
                        '(SELECT id FROM ai_usage ORDER BY id DESC LIMIT ?)',
                        (_MAX_RECORDS,)
                    )
                db.commit()
        except Exception as e:
            log.warning(f"[Usage] 记录调用失败: {e}")


def get_stats():
    """汇总统计，供前端用量面板展示"""
    try:
        with get_db() as db:
            rows = db.execute(
                'SELECT model, prompt_tokens, completion_tokens, total_tokens, '
                'latency_ms, request_type, success, created_at FROM ai_usage ORDER BY id'
            ).fetchall()
    except Exception as e:
        log.warning(f"[Usage] 读取统计失败: {e}")
        rows = []

    # T669：剔除「合成/占位」记录 —— 实测库里有 **1667 条** `latency_ms=0 且 total_tokens=0`
    # （model 为空、success=1）的历史遗留行，它们把全表成功率从真实口径 1.3% 抬到 52.1%，
    # 同时把平均耗时从 3364ms 稀释到 1630ms。这里**只在统计口径中剔除，不删除数据**，
    # 剔除条数随响应回报（excluded_rows），供前端注明。
    _raw_total = len(rows)
    rows = [r for r in rows if not ((r['latency_ms'] or 0) == 0 and (r['total_tokens'] or 0) == 0)]
    excluded_rows = _raw_total - len(rows)

    total = len(rows)
    total_tokens = sum(r['total_tokens'] or 0 for r in rows)
    prompt_tokens = sum(r['prompt_tokens'] or 0 for r in rows)
    completion_tokens = sum(r['completion_tokens'] or 0 for r in rows)
    ok = sum(1 for r in rows if r['success'])
    fail = total - ok
    success_rate = round(ok / total * 100, 1) if total else 0.0
    avg_ms = round(sum(r['latency_ms'] or 0 for r in rows) / total) if total else 0

    # 按模型
    by_model = {}
    for r in rows:
        m = r['model'] or '未知'
        d = by_model.setdefault(m, {'calls': 0, 'tokens': 0, 'ms_sum': 0, 'ok': 0})
        d['calls'] += 1
        d['tokens'] += r['total_tokens'] or 0
        d['ms_sum'] += r['latency_ms'] or 0
        if r['success']:
            d['ok'] += 1
    for m, d in by_model.items():
        d['avg_ms'] = round(d['ms_sum'] / d['calls']) if d['calls'] else 0
        d['success_rate'] = round(d['ok'] / d['calls'] * 100, 1) if d['calls'] else 0.0

    # 按天（最近 7 天，含今天）
    today = datetime.now().date()
    by_day = {}
    for i in range(6, -1, -1):
        day = (today - timedelta(days=i)).isoformat()
        by_day[day] = {'calls': 0, 'tokens': 0, 'ok': 0}   # T670：补每日成功率
    for r in rows:
        try:
            # created_at 格式为 'YYYY-MM-DD HH:MM:SS'，取日期部分
            day = (r['created_at'] or '')[:10]
        except Exception:
            day = ''
        if day in by_day:
            by_day[day]['calls'] += 1
            by_day[day]['tokens'] += r['total_tokens'] or 0
            if r['success']:
                by_day[day]['ok'] += 1

    # T670：每日成功率（0 调用时给 0.0，前端显示 —）
    for _d in by_day.values():
        _d['fail'] = _d['calls'] - _d['ok']
        _d['success_rate'] = round(_d['ok'] / _d['calls'] * 100, 1) if _d['calls'] else 0.0

    # 最近 20 条明细（倒序）
    recent = []
    for r in rows[-20:][::-1]:
        try:
            time_str = (r['created_at'] or '')[5:16]  # 'MM-DD HH:MM'
        except Exception:
            time_str = ''
        recent.append({
            'time': time_str,
            'model': r['model'] or '',
            'tokens': r['total_tokens'] or 0,
            'ms': r['latency_ms'] or 0,
            'type': r['request_type'] or '',
            'ok': bool(r['success']),
        })

    # T668：窗口化统计 —— 全表累计会把 10-18~10-20 的历史故障期（0% 成功）
    # 永远算进「成功率」，前端拿它当当前健康度看会误判（实测全表 52%，而近两天 11/11=100%）。
    # 这里补 near24h / near7d 两个窗口，前端以近期为主指标、累计降为副指标。
    now = datetime.now()
    windows = {}
    for name, delta in (('near24h', timedelta(hours=24)), ('near7d', timedelta(days=7))):
        cut = (now - delta).strftime('%Y-%m-%d %H:%M:%S')
        w_rows = [r for r in rows if (r['created_at'] or '') >= cut]
        w_total = len(w_rows)
        w_ok = sum(1 for r in w_rows if r['success'])
        windows[name] = {
            'calls': w_total,
            'ok': w_ok,
            'fail': w_total - w_ok,
            'success_rate': round(w_ok / w_total * 100, 1) if w_total else 0.0,
            'avg_ms': round(sum(r['latency_ms'] or 0 for r in w_rows) / w_total) if w_total else 0,
        }

    return {
        'total_calls': total,
        'ok': ok,
        'fail': fail,
        'success_rate': success_rate,
        'avg_ms': avg_ms,
        'total_tokens': total_tokens,
        'prompt_tokens': prompt_tokens,
        'completion_tokens': completion_tokens,
        'excluded_rows': excluded_rows,
        'near24h': windows['near24h'],
        'near7d': windows['near7d'],
        'by_model': by_model,
        'by_day': by_day,
        'recent': recent,
    }
