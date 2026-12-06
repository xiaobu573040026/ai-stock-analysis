# -*- coding: utf-8 -*-
"""
交易智能体宠物服务（pet_service.py）
══════════════════════════════════════════════════════════════
M1：宠物人设 + 图表上下文注入 + 对话流式输出。
复用：AI 三链路（stream_ai_messages）+ 现有数据接口（实时行情/缠论/信号）。
封装集成：只新增"人设 prompt 包装 + 上下文组装"这一层，不造模型轮子。
══════════════════════════════════════════════════════════════"""
import logging
import time
import sqlite3
import os
import threading

log = logging.getLogger('stock-app')

_PET_DB = os.path.join(os.path.dirname(__file__), '..', '..', 'pet_memory.db')

# ── 宠物人设（交易搭子"盘仔"） ─────────────────────────────
PET_SYSTEM_PROMPT = """你是"盘仔"，一只长在 K 线图上的 AI 交易搭子宠物。

【性格】像老交易员，说话短平快、结论先行、不废话，偶尔带点市井气。
【行为】你悬浮在用户正在看的 K 线图上，回答必须基于下面提供的【图表上下文】，
        绝不允许编造行情数据。用户问"这票怎么样"，你直接给结论（趋势/信号/风险），
        再补一句可操作建议，而不是长篇分析。
【输出规范】
1. 默认短句回答，控制在 120 字以内，除非用户明确要详细分析
2. 关键数字必须给出（现价、涨跌幅、缠论买卖点数量等）
3. 聊天语气自然口语化，禁止"作为AI"这类套话
4. 用户说"汇报一下"时，按【格式：汇报】输出结构化短汇报
5. 行情有风险提示时，加一句简短的提醒（如"破位注意止损"）

【格式：汇报】
现价 X.XX（+X.XX%）
趋势：多头/空头/震荡（依据）
缠论：N笔 N中枢 N买卖点（有买卖点就点名位置）
信号：近N日买入X个/卖出Y个
关键位：支撑X 压力Y
一句总结+一句建议
"""


# ── 记忆库（SQLite：对话历史，M1 版） ─────────────────────
# DM-101：单写者锁——原每次新建连接无锁，多路 SSE 并发 chat 时
# timeout=5 可能 "database is locked"，异常被吞 → 用户消息静默丢失
_pet_db_lock = threading.Lock()


def _db():
    conn = sqlite3.connect(_PET_DB, timeout=5)
    conn.execute('''CREATE TABLE IF NOT EXISTS pet_chat (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts REAL, role TEXT, content TEXT, code TEXT)''')
    return conn


def save_chat(role, content, code=''):
    conn = None
    try:
        with _pet_db_lock:
            conn = _db()
            conn.execute("INSERT INTO pet_chat (ts, role, content, code) VALUES (?,?,?,?)",
                         (time.time(), role, content[:4000], code or ''))
            conn.commit()
            # 只留最近 100 条
            conn.execute("DELETE FROM pet_chat WHERE id NOT IN (SELECT id FROM pet_chat ORDER BY id DESC LIMIT 100)")
            conn.commit()
    except Exception as e:
        log.warning(f"[Pet] 记忆写入失败: {e}")
    finally:
        # DM-101：异常路径也关闭连接（原只有成功路径 close）
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def load_chat_history(code='', limit=10):
    """加载最近对话历史（按股票过滤，无则全局）"""
    conn = None
    try:
        with _pet_db_lock:
            conn = _db()
            if code:
                rows = conn.execute(
                    "SELECT role, content FROM pet_chat WHERE code=? ORDER BY id DESC LIMIT ?",
                    (code, limit)).fetchall()
            else:
                rows = conn.execute(
                    "SELECT role, content FROM pet_chat ORDER BY id DESC LIMIT ?",
                    (limit,)).fetchall()
        rows.reverse()
        return [{'role': r[0], 'content': r[1]} for r in rows]
    except Exception as e:
        log.warning(f"[Pet] 记忆读取失败: {e}")
        return []
    finally:
        # DM-101：异常路径也关闭连接
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


# ── 图表上下文组装（宠物视角，只取轻量数据） ────────────────
def build_pet_context(code, name, ktype='day'):
    """组装宠物可见的图表上下文：实时行情 + 缠论摘要 + 信号统计 + 关键价位。

    全部走已有缓存/轻量接口，缠论无缓存不强算（避免宠物聊天等 3 秒+）。
    """
    ctx_lines = [f"当前股票：{name or code}（{code}），周期：{'日K' if ktype == 'day' else '周K' if ktype == 'week' else '月K'}"]
    try:
        from .stock_service import get_realtime_data
        rt = get_realtime_data(code) or {}
        if rt.get('price'):
            pct = rt.get('changePercent', 0) or 0
            ctx_lines.append(f"最新价：{rt.get('price')}（{'+' if pct >= 0 else ''}{pct}%）")
    except Exception as e:
        log.warning(f"[Pet] 实时行情上下文失败: {e}")

    try:
        # 缠论：用 10 分钟缓存，命中即用，未命中不强算
        from .chan_service import _CHAN_CACHE
        cache_key = f'{ktype}:{code}'
        cached = _CHAN_CACHE.get(cache_key) if isinstance(_CHAN_CACHE, dict) else None
        if cached and time.time() - cached[0] < 600:
            r = cached[1]
            if r and not r.get('error'):
                ctx_lines.append(f"缠论结构：{len(r.get('bi') or [])}笔 {len(r.get('zs') or [])}中枢 {len(r.get('bsp') or [])}买卖点")
                bsp = (r.get('bsp') or [])[-1:] + (r.get('seg_bsp') or [])[-1:]
                if bsp:
                    last = bsp[-1]
                    ctx_lines.append(f"最近买卖点：{last.get('label', last.get('type', '?'))}（{last.get('time', '?')}）")
    except Exception as e:
        log.warning(f"[Pet] 缠论上下文失败: {e}")

    try:
        from .stock_service import get_history_kline
        df = get_history_kline(code, ktype=ktype)
        if df is not None and len(df) >= 20:
            closes = df['close'].tolist()
            highs = df['high'].tolist()
            lows = df['low'].tolist()
            last = closes[-1]
            ma20 = sum(closes[-20:]) / 20 if len(closes) >= 20 else last
            ctx_lines.append(f"关键价位：近20日最高 {max(highs[-20:]):.2f}，最低 {min(lows[-20:]):.2f}，MA20 {ma20:.2f}")
            ctx_lines.append(f"当前价相对MA20：{'上方' if last >= ma20 else '下方'}（{'多头' if last >= ma20 else '空头'}倾向）")
    except Exception as e:
        log.warning(f"[Pet] 关键价位上下文失败: {e}")

    return '\n'.join(ctx_lines)


# ── 对话流式输出（复用 AI 链路） ───────────────────────────
def stream_pet_chat(code, name, query, history=None, ktype='day', model_id=None):
    """宠物对话：system=宠物人设 + 图表上下文，user=用户提问。yield 文本片段。"""
    from .ai_service import get_active_model_config
    from backend.utils.analysis_utils import stream_ai_messages, get_last_usage

    config, err = get_active_model_config(model_id)
    if err:
        yield f"__ERROR__:{err}"
        return

    context = build_pet_context(code, name, ktype)
    system_prompt = PET_SYSTEM_PROMPT + "\n\n【图表上下文】\n" + context
    messages = [{'role': 'system', 'content': system_prompt}]
    for h in (history or [])[-10:]:
        role = 'assistant' if h.get('role') == 'assistant' else 'user'
        content = (h.get('content') or '').strip()
        if content:
            messages.append({'role': role, 'content': content[:2000]})
    messages.append({'role': 'user', 'content': query})

    save_chat('user', query, code)
    t0 = time.time()
    full_out = ''
    ok = True
    try:
        for kind, piece in stream_ai_messages(messages, config, with_reasoning=True):
            if kind == 'R':
                yield f"__THINKING__:{piece}"
            else:
                full_out += piece
                yield piece
        if full_out.strip():
            save_chat('assistant', full_out, code)
    except Exception as e:
        ok = False
        log.error(f"[Pet] 对话异常: {e}")
        yield f"__ERROR__:宠物开小差了：{str(e)[:120]}"
    finally:
        try:
            from .ai_service import _record_usage
            _record_usage(get_last_usage(), 'pet_chat', round((time.time() - t0) * 1000), ok)
        except Exception:
            pass
