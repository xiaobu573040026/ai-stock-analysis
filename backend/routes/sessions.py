"""
AI 会话持久化
存储到 SQLite ai_sessions + ai_messages 表，支持多会话的加载/保存/删除。
"""
import sys
import os
import json
import logging
import sqlite3
from flask import Blueprint, jsonify, request

from ..database.connection import get_db

log = logging.getLogger('stock-app')

bp = Blueprint('ai_sessions', __name__)

# DM-126：每会话只保留最近 200 条消息（保存侧 `[-200:]`，读取侧同口径）
_MAX_MSGS_PER_SESSION = 200


def _session_to_dict(row, messages=None):
    """将 sqlite3.Row 转为前端期望的 dict 格式（字段名与原 JSON 保持一致）"""
    return {
        'id': row['id'],
        'code': row['symbol'] or '',
        'stockName': row['name'] or '',
        'title': row['title'] or '',
        # DM-121：回传完整时间戳——原切片 [11:16] 只回 HH:MM，前端全量保存把 time=HH:MM 写回 created_at → 日期永久丢失、排序错乱（DM-120 前端改完整后此处仍未闭环）
        'time': (row['created_at'] or '') if row['created_at'] else '',
        'messages': messages or [],
    }


def _msg_to_dict(row):
    """将消息 sqlite3.Row 转为 dict。

    键集必须与前端 `AnalysisView.persistSession` 的白名单**逐一对齐**（T171 补 notice，T185 补其余 7 项）：
    凡前端写进 `s.messages` 并 POST 上来的字段，回读时都必须在返回体中（否则硬刷新后该字段恒为默认值）。
    所有新列一律 `keys()` 守卫（兼容「行对象无该列」的极端场景，绝不因缺列抛错丢整段消息）。
    """
    keys = row.keys()

    def _b(col):
        return bool(row[col]) if col in keys else False

    def _s(col):
        return (row[col] or '') if col in keys else ''

    return {
        'role': row['role'] or '',
        'content': row['content'] or '',
        'model': row['model'] or '',
        'tokens': row['tokens'] or 0,
        # T171：可见性提示胶囊文案随会话持久化。
        'notice': _s('notice'),
        # T185：以下 7 项原缺失 ⇒ 硬刷新后「策略框架徽章 / 数据卡 / agent 标记 / 思考过程 / 折叠态」消失。
        'agent': _b('agent'),
        'showCard': _b('show_card'),
        'collapsed': _b('collapsed'),
        'showThinking': _b('show_thinking'),
        'strategyName': _s('strategy_name'),
        'strategy': _s('strategy'),
        'thinkingContent': _s('thinking_content'),
    }


def _fetch_messages_grouped(db):
    """T149：一次性取回全部会话的消息并按 session_id 分组（各保留最近 `_MAX_MSGS_PER_SESSION` 条）。

    原实现是 **N+1 查询**——`_load_sessions` 先查会话表，再**逐会话**发一条
    `SELECT ... FROM ai_messages WHERE session_id=?`；会话一多（实测 1489 个时整端点
    5147ms，见 `logs/m76_server.log:19` 的 `slow` 实录）侧栏加载即卡。

    改为**固定条数**的批量查询（与会话数无关）：
      · 首选窗口函数 `ROW_NUMBER() OVER (PARTITION BY session_id ORDER BY id DESC)`
        只取每会话最近 200 条 → 查询数 1、回传量有界（SQLite ≥ 3.25，本机 3.53）；
      · 若运行环境 SQLite 无窗口函数（< 3.25）→ 回退为单条全表扫描（**仍为 1 条语句**），
        再在内存里按会话切片。

    返回 {session_id: [msg_dict, ...]}，组内按 id 升序（等价原
    `... ORDER BY id` 后 `[-200:]`）。孤儿消息（session_id 不在 ai_sessions 中）不受影响：
    只会落进分组字典，因无对应会话行而不会被挂载——与原实现「按会话逐条查」等价。
    """
    grouped = {}
    try:
        rows = db.execute(
            'SELECT session_id, role, content, model, tokens, notice, agent, show_card, collapsed, '
            '       show_thinking, strategy_name, strategy, thinking_content FROM ('
            '  SELECT session_id, role, content, model, tokens, notice, agent, show_card, collapsed,'
            '         show_thinking, strategy_name, strategy, thinking_content,'
            '         ROW_NUMBER() OVER (PARTITION BY session_id ORDER BY id DESC) AS _rn'
            '  FROM ai_messages'
            ') WHERE _rn <= ? ORDER BY session_id, id',
            (_MAX_MSGS_PER_SESSION,)
        ).fetchall()
    except sqlite3.OperationalError:
        # 无窗口函数的老 SQLite：单条全表扫描（依旧 1 条语句，非 N+1）
        rows = db.execute(
            'SELECT session_id, role, content, model, tokens, notice, agent, show_card, collapsed, '
            '       show_thinking, strategy_name, strategy, thinking_content '
            'FROM ai_messages ORDER BY session_id, id'
        ).fetchall()
    for m in rows:
        grouped.setdefault(m['session_id'], []).append(_msg_to_dict(m))
    for sid in grouped:
        grouped[sid] = grouped[sid][-_MAX_MSGS_PER_SESSION:]
    return grouped


def _load_sessions():
    """从 SQLite 加载全部会话（含消息），返回与原 JSON 格式一致的 list[dict]

    DM-848：原实现 `except Exception: log.warning(...); return []` 把「读失败」伪装成
    「一个会话都没有」。前端 AnalysisView.loadSessions 的 M34 防护判的是 `r.error`，
    被这个 200+[] 绕过 → 侧边栏渲染成「暂无历史会话」假空态（用户以为历史丢了，
    还可能新建重复会话）。数据本身因 `_save_sessions` 已改增量 UPSERT 而不会丢，
    但「故障被渲染成正常空态」是可观测性错误。修法：异常透传，由路由返回 500 + error。
    """
    with get_db() as db:
        session_rows = db.execute(
            'SELECT id, symbol, name, title, created_at, updated_at FROM ai_sessions ORDER BY created_at DESC'
        ).fetchall()
        if not session_rows:
            return []
        # T149：消息由「逐会话一条查询」（O(N)）改为「一次性批量取回 + 分组」（O(1)）
        grouped = _fetch_messages_grouped(db)
        result = []
        for sr in session_rows:
            messages = grouped.get(sr['id'], [])[-_MAX_MSGS_PER_SESSION:]  # DM-126 截断
            result.append(_session_to_dict(sr, messages))
        return result


def _is_content_free(s) -> bool:
    """T147：判断一个会话是否「无任何识别内容」——symbol/name/title 全空且无 messages。

    正常会话永远不会命中：前端新建即带 `title='新对话'`（`AnalysisView.newSession`），
    重命名只在非空时写回（`finishRename` 有 `if (v)` 守卫），真实会话至少带股票或标题。
    该判据用于在**服务端**挡掉任何客户端（历史压测脚本 / 畸形请求）批量写入的空行——
    避免一次 `POST 2000 条 {'id': str(i)}` 就把侧边栏撑爆（见 T147）。
    """
    def _blank(v):
        return v is None or str(v).strip() == ''
    if not (_blank(s.get('code')) and _blank(s.get('stockName')) and _blank(s.get('title'))):
        return False
    msgs = s.get('messages')
    if isinstance(msgs, list) and len(msgs) > 0:
        return False
    return True


def _save_sessions(sessions, deleted_ids=None) -> int:
    """保存会话列表。返回**被跳过的空会话数**（T147 服务端守卫，见 `_is_content_free`）。

    2026-10-09 修正（MCP 深度审查 + 二次实测确认）：
    原实现是 `DELETE FROM ai_sessions` 再全量插入，属于「全量替换」语义——
    客户端只要提交的列表缺了一项，那些会话当场消失且无法恢复。
    本轮审查中两次实测触发：POST 1 条会话 → 原有 9 条被删到只剩 1 条。

    改为增量语义：
      1) 只删除调用方显式声明删除的 deleted_ids
      2) 其余按 id 做 UPSERT（新增或更新），不碰未提及的行
      3) 若客户端显式传 replace=true 才走全量替换（旧行为，供必要场景保留）

    注：ai_messages 的 ON DELETE CASCADE 依赖 PRAGMA foreign_keys=ON，
    本项目 SQLite 默认关闭外键，因此删除会话时要显式删消息（见下）。
    """
    with get_db() as db:
        skipped_empty = 0
        # 1) 显式删除（前端 deleteSession 已单独调 DELETE 端点，这里是兜底路径）
        for sid in (deleted_ids or []):
            if not isinstance(sid, str) or not sid:
                continue
            db.execute('DELETE FROM ai_messages WHERE session_id = ?', (sid,))
            db.execute('DELETE FROM ai_sessions WHERE id = ?', (sid,))

        for s in sessions:
            if not isinstance(s, dict):
                continue
            sid = s.get('id', '')
            if not sid:
                continue
            # T147 服务端守卫：无任何识别内容的会话（symbol/name/title 全空且无 messages）
            # 直接跳过，不落库——挡掉压测/畸形请求批量写入的空行污染。
            if _is_content_free(s):
                skipped_empty += 1
                continue
            code = s.get('code', '')
            name = s.get('stockName', '')
            title = s.get('title', '')
            # DM-111：前端会话对象字段是 time（不是 created_at）——必须兼容读取，
            # 否则每次全量保存 created_at 都被重置为当前时间，侧边栏时间错乱/排序失效
            created_at = s.get('created_at') or s.get('time', '')
            updated_at = s.get('updated_at') or s.get('time', '')
            # 如果没有时间字段，用当前时间
            if not created_at:
                from datetime import datetime
                created_at = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            if not updated_at:
                updated_at = created_at
            db.execute(
                'INSERT INTO ai_sessions (id, symbol, name, title, created_at, updated_at) '
                'VALUES (?, ?, ?, ?, ?, ?) '
                'ON CONFLICT(id) DO UPDATE SET symbol=excluded.symbol, name=excluded.name, '
                'title=excluded.title, updated_at=excluded.updated_at',
                (sid, code, name, title, created_at, updated_at)
            )
            # 消息：先清该会话旧消息再写（增量语义下必须清，否则每次保存都追加一遍）
            db.execute('DELETE FROM ai_messages WHERE session_id = ?', (sid,))
            # 插入消息（DM-126：每会话截断最近 200 条——原无限累积，长期运行 ai_messages 膨胀；超长对话只留最近上下文）
            messages = (s.get('messages', []) or [])[-200:]
            if isinstance(messages, list):
                for msg in messages:
                    if not isinstance(msg, dict):
                        continue
                    # DM-111：前端 assistant 消息正文在 raw 字段（content 只用于 user 消息）——
                    # 原只读 content 导致 AI 回复保存为空 → 刷新后"结果没了"
                    # T185：列集与前端 `persistSession` 白名单逐一对齐（布尔一律 INTEGER 0/1）。
                    _agent = 1 if msg.get('agent') else 0
                    _show_card = 1 if msg.get('showCard') else 0
                    _collapsed = 1 if msg.get('collapsed') else 0
                    _show_thinking = 1 if msg.get('showThinking') else 0
                    _strategy_name = msg.get('strategyName') or ''
                    _strategy = msg.get('strategy') or ''
                    _thinking_content = msg.get('thinkingContent') or ''
                    db.execute(
                        'INSERT INTO ai_messages (session_id, role, content, model, tokens, notice, agent, show_card, collapsed, show_thinking, strategy_name, strategy, thinking_content) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                        (sid, msg.get('role', ''), msg.get('content') or msg.get('raw') or '',
                         msg.get('model', ''), msg.get('tokens', 0), msg.get('notice', '') or '',
                         _agent, _show_card, _collapsed, _show_thinking,
                         _strategy_name, _strategy, _thinking_content)
                    )
        db.commit()
        return skipped_empty


@bp.route('/api/analysis/sessions')
def api_sessions_get():
    """获取全部会话"""
    # DM-848：读失败必须 500 + error（原回 200 + []，前端 M34 防护被绕过 → 假空态）
    try:
        sessions = _load_sessions()
    except Exception as e:
        log.error(f"[Sessions] ✗ 读取会话列表失败: {e}")
        return jsonify({'error': f'读取会话列表失败: {e}'}), 500
    log.info(f"[Sessions] ── 获取会话列表 ── {len(sessions)} 个")
    return jsonify({'sessions': sessions})


@bp.route('/api/analysis/sessions', methods=['POST'])
def api_sessions_save():
    """全量保存会话列表

    2026-08-26 修复：空数组守卫。原实现空列表直接 DELETE 全表——
    前端 loadSessions 失败导致 sessions=[] 时，任何防抖保存都会误删全部 AI 会话
    （历史上 ai_sessions 已被清空一次）。单个会话删除走 DELETE /<session_id>。

    2026-10-09 二次加固（MCP 深度审查两次实测确认）：守卫只挡「空数组」，
    挡不住「非空但缺项」——POST 1 条会话会把其余全删。改为增量语义后本问题消失。
    仍保留 deleted_ids / replace 两个可选参数以支持显式删除与全量替换。"""
    body = request.json or {}
    sessions = body.get('sessions', [])
    if not isinstance(sessions, list):
        return jsonify({'error': '无效数据'}), 400
    deleted_ids = body.get('deleted_ids') or None
    replace = bool(body.get('replace', False))

    if replace:
        # 显式全量替换（旧行为，仅在调用方明确要求时走）
        if len(sessions) == 0:
            return jsonify({'error': '拒绝空列表保存（防误删全部会话），删除请逐条操作'}), 400
        with get_db() as db:
            db.execute('DELETE FROM ai_messages')
            db.execute('DELETE FROM ai_sessions')
        skipped = _save_sessions(sessions)
        log.info(f"[Sessions] ── 全量替换会话 ── {len(sessions)} 个" +
                 (f"（跳过空会话 {skipped}）" if skipped else ""))
        return jsonify({'message': '保存成功', 'count': len(sessions),
                        'skipped_empty': skipped, 'mode': 'replace'})

    # 增量语义：空列表 + 无删除请求 = 无事可做（不是错误）
    if len(sessions) == 0 and not deleted_ids:
        return jsonify({'message': '无变更', 'count': 0})

    skipped = _save_sessions(sessions, deleted_ids=deleted_ids)
    log.info(f"[Sessions] ── 增量保存 ── upsert {len(sessions)} 个 / 删除 {len(deleted_ids or [])} 个" +
             (f" / 跳过空会话 {skipped} 个" if skipped else ""))
    return jsonify({'message': '保存成功', 'count': len(sessions),
                    'deleted': len(deleted_ids or []), 'skipped_empty': skipped,
                    'mode': 'incremental'})


@bp.route('/api/analysis/sessions/<session_id>', methods=['DELETE'])
def api_sessions_delete(session_id):
    """删除单个会话"""
    with get_db() as db:
        # 先查存在性
        row = db.execute('SELECT id FROM ai_sessions WHERE id = ?', (session_id,)).fetchone()
        if not row:
            log.info(f"[Sessions] ── 删除会话 ── {session_id} (不存在)")
            return jsonify({'message': '删除成功', 'count': 0})
        # ai_messages 的 ON DELETE CASCADE 依赖 PRAGMA foreign_keys=ON，
        # 本项目 SQLite 默认关闭外键 → 必须显式删消息，否则残留孤儿数据
        db.execute('DELETE FROM ai_messages WHERE session_id = ?', (session_id,))
        db.execute('DELETE FROM ai_sessions WHERE id = ?', (session_id,))
        db.commit()
        # 统计剩余数量
        count = db.execute('SELECT COUNT(*) as cnt FROM ai_sessions').fetchone()['cnt']
    log.info(f"[Sessions] ── 删除会话 ── {session_id} (剩余 {count})")
    return jsonify({'message': '删除成功', 'count': count})
