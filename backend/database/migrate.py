"""JSON → SQLite 迁移脚本。

将现有 JSON 数据文件迁移到 SQLite 数据库。
幂等操作：使用 INSERT OR IGNORE，可安全重复运行。

用法: python -m backend.database.migrate
"""

import json
import os
import sys

# DM-858：Windows 控制台默认 cp936，print 含 U+2713 / U+26A0 等符号会抛 UnicodeEncodeError，
#   崩在提示本身（用户只看到 Traceback）。这里**不改 encoding**（改成 utf-8 会在 GBK 控制台
#   把中文打成乱码），只把无法编码的字符降级成 '?'，保证提示能打印出来。
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(errors='replace')
    except (AttributeError, ValueError):
        pass
from datetime import datetime

# 确保项目根目录在 sys.path 中
_BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _BASE_DIR not in sys.path:
    sys.path.insert(0, _BASE_DIR)

from backend.database.connection import init_db, get_db, DB_PATH

# 数据文件路径
DATA_DIR = os.path.join(_BASE_DIR, 'data')


def _load_json(filepath: str):
    """安全加载 JSON 文件，不存在或解析失败返回 None。"""
    if not os.path.exists(filepath):
        return None
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError) as e:
        print(f"  [!] 读取失败 {filepath}: {e}")
        return None


def _ts_to_localtime(ts: float) -> str:
    """将 Unix 时间戳转换为 localtime 字符串。"""
    return datetime.fromtimestamp(ts).strftime('%Y-%m-%d %H:%M:%S')


def migrate_stock_memory(conn) -> int:
    """迁移 data/stock_memory.json → stock_memory 表。"""
    data = _load_json(os.path.join(DATA_DIR, 'stock_memory.json'))
    if not data or not isinstance(data, dict):
        return 0

    count = 0
    for symbol, info in data.items():
        name = info.get('name', '')
        feedback = info.get('feedback', {})
        fb_up = feedback.get('up', 0) if isinstance(feedback, dict) else 0
        fb_down = feedback.get('down', 0) if isinstance(feedback, dict) else 0

        analyses = info.get('analyses', [])
        if not analyses:
            # 无分析记录也插入一条带 feedback 的记录
            conn.execute(
                'INSERT OR IGNORE INTO stock_memory (symbol, name, verdict, score, summary, feedback_up, feedback_down, created_at) VALUES (?,?,?,?,?,?,?,?)',
                (symbol, name, None, None, None, fb_up, fb_down, info.get('last_time', datetime.now().strftime('%Y-%m-%d %H:%M')))
            )
            count += 1
        else:
            for a in analyses:
                conn.execute(
                    'INSERT OR IGNORE INTO stock_memory (symbol, name, verdict, score, summary, feedback_up, feedback_down, created_at) VALUES (?,?,?,?,?,?,?,?)',
                    (symbol, name, a.get('verdict') or None, a.get('score'), a.get('summary') or None, fb_up, fb_down, a.get('time', ''))
                )
                count += 1
    conn.commit()
    return count


def migrate_favorites(conn) -> int:
    """迁移 favorites.json → favorites 表。

    DM-122：根目录 favorites.json 已归档为 data/archive/favorites.json.deprecated
    （自选已全面迁移到 SQLite favorites 表，Dockerfile / docker-compose 中的引用同步移除）。
    两处探测路径均不存在时 _load_json 返回 None，本函数按 `not data` 直接 return 0，
    属预期路径——一次性迁移早已完成，无需保留源文件。
    """
    # 尝试两个可能位置（历史布局：根目录 或 data/）
    data = _load_json(os.path.join(_BASE_DIR, 'favorites.json'))
    if data is None:
        data = _load_json(os.path.join(DATA_DIR, 'favorites.json'))
    if not data or not isinstance(data, list):
        return 0

    count = 0
    for item in data:
        symbol = item.get('code', '')
        if not symbol:
            continue
        conn.execute(
            'INSERT OR IGNORE INTO favorites (symbol, name, notes, added_at, updated_at) VALUES (?,?,?,?,?)',
            (symbol, item.get('name', ''), item.get('remark', ''), item.get('added_time', ''), item.get('last_update', ''))
        )
        count += 1
    conn.commit()
    return count


def migrate_trade_records(conn) -> int:
    """迁移 data/trade_records.json → trade_records 表。

    无自然唯一键，先清空再插入以保证幂等。
    """
    data = _load_json(os.path.join(DATA_DIR, 'trade_records.json'))
    if not data or not isinstance(data, list):
        return 0

    conn.execute('DELETE FROM trade_records')
    count = 0
    for item in data:
        conn.execute(
            'INSERT INTO trade_records (symbol, name, direction, price, quantity, fee, note, created_at) VALUES (?,?,?,?,?,?,?,?)',
            (
                item.get('symbol', item.get('code', '')),
                item.get('name', ''),
                item.get('direction', item.get('type', 'buy')),
                item.get('price', 0),
                item.get('quantity', item.get('amount', 0)),
                item.get('fee', 0),
                item.get('note', ''),
                item.get('time', item.get('created_at', ''))
            )
        )
        count += 1
    conn.commit()
    return count


def migrate_ai_sessions(conn) -> int:
    """迁移 data/ai_sessions.json → ai_sessions + ai_messages 表。"""
    data = _load_json(os.path.join(DATA_DIR, 'ai_sessions.json'))
    if not data or not isinstance(data, list):
        return 0

    count = 0
    for item in data:
        sid = item.get('id', '')
        if not sid:
            continue
        conn.execute(
            'INSERT OR IGNORE INTO ai_sessions (id, symbol, name, title, created_at, updated_at) VALUES (?,?,?,?,?,?)',
            (sid, item.get('code', ''), item.get('stockName', ''), item.get('title', ''), item.get('time', ''), item.get('time', ''))
        )
        count += 1

        # 迁移消息（先删除该会话旧消息，保证幂等）
        conn.execute('DELETE FROM ai_messages WHERE session_id = ?', (sid,))
        messages = item.get('messages', [])
        for msg in messages:
            conn.execute(
                'INSERT INTO ai_messages (session_id, role, content, model, tokens, created_at) VALUES (?,?,?,?,?,?)',
                (
                    sid,
                    msg.get('role', 'user'),
                    msg.get('content', msg.get('text', '')),
                    msg.get('model', ''),
                    msg.get('tokens', 0),
                    msg.get('time', msg.get('created_at', ''))
                )
            )
            count += 1
    conn.commit()
    return count


def migrate_ai_usage(conn) -> int:
    """迁移 data/ai_usage.json → ai_usage 表。

    无自然唯一键，先清空再插入以保证幂等。
    """
    data = _load_json(os.path.join(DATA_DIR, 'ai_usage.json'))
    if not data or not isinstance(data, list):
        return 0

    conn.execute('DELETE FROM ai_usage')
    count = 0
    for item in data:
        conn.execute(
            'INSERT INTO ai_usage (model, prompt_tokens, completion_tokens, total_tokens, latency_ms, request_type, symbol, success, created_at) VALUES (?,?,?,?,?,?,?,?,?)',
            (
                item.get('model', ''),
                item.get('prompt_tokens', 0),
                item.get('completion_tokens', 0),
                item.get('total_tokens', 0),
                item.get('ms', 0),
                item.get('type', ''),
                item.get('symbol', ''),
                1 if item.get('ok', True) else 0,
                _ts_to_localtime(item['ts']) if 'ts' in item else ''
            )
        )
        count += 1
    conn.commit()
    return count


def migrate_selection_plans(conn) -> int:
    """迁移 data/selection_plans.json → selection_plans 表。

    无自然唯一键，先清空再插入以保证幂等。
    """
    data = _load_json(os.path.join(DATA_DIR, 'selection_plans.json'))
    if not data or not isinstance(data, list):
        return 0

    conn.execute('DELETE FROM selection_plans')
    count = 0
    for item in data:
        conn.execute(
            'INSERT INTO selection_plans (name, strategies_json, params_json, created_at) VALUES (?,?,?,?)',
            (
                item.get('name', ''),
                json.dumps(item.get('strategies', []), ensure_ascii=False),
                json.dumps(item.get('params', {}), ensure_ascii=False) if item.get('params') else None,
                item.get('created_at', item.get('time', ''))
            )
        )
        count += 1
    conn.commit()
    return count


def migrate_signal_results(conn) -> int:
    """迁移 data/signal_results/*.json → analysis_results 表。

    无自然唯一键，先清空再插入以保证幂等。

    T240 裁定：`analysis_results` 数据源属**策略板块**（信号聚合结果，来自
    `data/signal_results/*.json`），该板块当前**暂缓** ⇒ 运行期恒空是 **by design**，
    不是「忘了写」。AI 分析历史已由 `stock_memory.record_analysis`（93 行）+ `ai_sessions`
    承载；RAG `## 历史分析记录` 段（`retriever._get_past_analyses`）仅在策略板块恢复、
    本迁移重跑后才会渲染。故不退役本表 / 本迁移 / RAG 该段（保留恢复能力），
    只在 RAG 侧靠 `history_context_availability` 修正后的合并语义避免「假报无历史」。
    """
    sr_dir = os.path.join(DATA_DIR, 'signal_results')
    if not os.path.isdir(sr_dir):
        return 0
    json_files = [f for f in sorted(os.listdir(sr_dir)) if f.endswith('.json')]
    if not json_files:
        # DM-106 守卫：目录存在但无有效 json 文件时跳过 DELETE，防止误清空 analysis_results
        return 0

    conn.execute('DELETE FROM analysis_results')
    count = 0
    for fname in json_files:
        strategy = fname.replace('.json', '')
        fpath = os.path.join(sr_dir, fname)
        data = _load_json(fpath)
        if data is None:
            continue

        # 信号结果可能是列表或字典
        if isinstance(data, list):
            for item in data:
                symbol = item.get('symbol', item.get('code', ''))
                score = item.get('score', item.get('win_rate', None))
                conn.execute(
                    'INSERT INTO analysis_results (symbol, strategy, result_json, score, created_at) VALUES (?,?,?,?,?)',
                    (symbol, strategy, json.dumps(item, ensure_ascii=False), score, item.get('date', item.get('time', '')))
                )
                count += 1
        elif isinstance(data, dict):
            # 某些结果文件可能是字典形式
            conn.execute(
                'INSERT INTO analysis_results (symbol, strategy, result_json, score, created_at) VALUES (?,?,?,?,?)',
                ('', strategy, json.dumps(data, ensure_ascii=False), None, '')
            )
            count += 1

    conn.commit()
    return count


def run_migration():
    """执行全部迁移并报告结果。"""
    print("=" * 50)
    print("  JSON → SQLite 数据迁移")
    print("=" * 50)
    print(f"  数据库: {DB_PATH}")
    print()

    # 初始化数据库（创建所有表）
    init_db()
    print("  [OK] 数据库表已创建")
    print()

    with get_db() as conn:
        results = {}

        print("  开始迁移...")
        results['stock_memory'] = migrate_stock_memory(conn)
        print(f"    stock_memory:    {results['stock_memory']} 条")

        results['favorites'] = migrate_favorites(conn)
        print(f"    favorites:       {results['favorites']} 条")

        results['trade_records'] = migrate_trade_records(conn)
        print(f"    trade_records:   {results['trade_records']} 条")

        results['ai_sessions'] = migrate_ai_sessions(conn)
        print(f"    ai_sessions:     {results['ai_sessions']} 条")

        results['ai_usage'] = migrate_ai_usage(conn)
        print(f"    ai_usage:        {results['ai_usage']} 条")

        results['selection_plans'] = migrate_selection_plans(conn)
        print(f"    selection_plans: {results['selection_plans']} 条")

        results['signal_results'] = migrate_signal_results(conn)
        print(f"    signal_results:  {results['signal_results']} 条")

    total = sum(results.values())
    print()
    print(f"  [OK] 迁移完成！共 {total} 条记录")
    print("=" * 50)
    return results


if __name__ == '__main__':
    run_migration()
