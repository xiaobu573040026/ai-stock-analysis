# -*- coding: utf-8 -*-
"""股票记忆层：越用越准的自我增强。

每次 AI 分析后自动沉淀结论（倾向/评分/摘要），下次分析同股票时注入历史结论，
AI 做"前后对比"——上次判断是否兑现、需要修正什么。用户 👍👎 反馈也记录在案，
影响后续分析的参考权重。这就是"越用越准"的闭环。
"""
import os
import json
import time
import logging

from ..database.connection import get_db

log = logging.getLogger('stock-app')


def _prune_memory(symbol, keep=10):
    """Keep only the latest `keep` entries per symbol in stock_memory."""
    try:
        with get_db() as db:
            db.execute(
                'DELETE FROM stock_memory WHERE symbol = ? AND created_at NOT IN '
                '(SELECT created_at FROM stock_memory WHERE symbol = ? ORDER BY created_at DESC LIMIT ?)',
                (symbol, symbol, keep)
            )
            db.commit()
    except Exception as e:
        log.warning(f"[Memory] 清理记忆失败 ({symbol}): {e}")


def _rows_to_entry(rows):
    """将多行 sqlite3.Row 重构为旧 JSON 格式的 memory entry dict。

    返回格式: {name, analyses: [{time, verdict, score, summary}], feedback: {up, down}, last_time}
    """
    if not rows:
        return {}
    analyses = []
    feedback_up = 0
    feedback_down = 0
    name = ''
    last_time = ''
    for r in rows:
        name = r['name'] or name
        last_time = r['created_at'] or last_time
        feedback_up = r['feedback_up'] or 0
        feedback_down = r['feedback_down'] or 0
        # 有分析内容的行才算 analysis
        if r['verdict'] or r['score'] is not None or r['summary']:
            analyses.append({
                'time': r['created_at'] or '',
                'verdict': r['verdict'] or '',
                'score': r['score'],
                'summary': r['summary'] or '',
            })
    return {
        'name': name,
        'analyses': analyses,
        'feedback': {'up': feedback_up, 'down': feedback_down},
        'last_time': last_time,
    }


def get_stock_memory(code):
    """获取某只股票的全部记忆"""
    with get_db() as db:
        rows = db.execute(
            'SELECT name, verdict, score, summary, feedback_up, feedback_down, created_at '
            'FROM stock_memory WHERE symbol = ? ORDER BY created_at',
            (code,)
        ).fetchall()
        return _rows_to_entry(rows)


def record_analysis(code, name, verdict='', score=None, summary=''):
    """分析完成后沉淀本次结论（最多保留最近 8 条）"""
    try:
        with get_db() as db:
            # 获取当前反馈计数（从最新一条记录继承）
            latest = db.execute(
                'SELECT feedback_up, feedback_down FROM stock_memory WHERE symbol = ? ORDER BY created_at DESC LIMIT 1',
                (code,)
            ).fetchone()
            fb_up = (latest['feedback_up'] or 0) if latest else 0
            fb_down = (latest['feedback_down'] or 0) if latest else 0

            # DM-119：秒级时间戳——原分钟精度 + PRIMARY KEY(symbol, created_at)，同分钟二次写入主键冲突被静默吞 → 记忆/反馈丢失
            now = time.strftime('%Y-%m-%d %H:%M:%S')
            if verdict or score is not None or summary:
                db.execute(
                    'INSERT INTO stock_memory (symbol, name, verdict, score, summary, feedback_up, feedback_down, created_at) '
                    'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                    (code, name, verdict or '', score, (summary or '')[:150], fb_up, fb_down, now)
                )
            else:
                # 无分析内容，仍更新 name / last_time（通过插入一条纯元数据行）
                db.execute(
                    'INSERT OR REPLACE INTO stock_memory (symbol, name, verdict, score, summary, feedback_up, feedback_down, created_at) '
                    'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                    (code, name, '', None, '', fb_up, fb_down, now)
                )
            db.commit()

            # 只保留最近 8 条有分析内容的记录
            rows = db.execute(
                'SELECT created_at FROM stock_memory WHERE symbol = ? AND (verdict != "" OR score IS NOT NULL OR summary != "") '
                'ORDER BY created_at DESC',
                (code,)
            ).fetchall()
            if len(rows) > 8:
                cutoff = rows[7]['created_at']
                db.execute(
                    'DELETE FROM stock_memory WHERE symbol = ? AND created_at < ? AND (verdict != "" OR score IS NOT NULL OR summary != "")',
                    (code, cutoff)
                )
                db.commit()
            # T2.6: 全局上限——每只股票最多保留最新 10 条
            _prune_memory(code, keep=10)
            return True
    except Exception as e:
        log.warning(f"[Memory] 记录分析失败: {e}")
        return False


def add_feedback(code, up=True):
    """用户反馈：👍（up=true）或 👎（up=false）"""
    try:
        with get_db() as db:
            latest = db.execute(
                'SELECT created_at, feedback_up, feedback_down FROM stock_memory WHERE symbol = ? ORDER BY created_at DESC LIMIT 1',
                (code,)
            ).fetchone()
            # DM-119：秒级时间戳——原分钟精度 + PRIMARY KEY(symbol, created_at)，同分钟二次写入主键冲突被静默吞 → 记忆/反馈丢失
            now = time.strftime('%Y-%m-%d %H:%M:%S')
            if latest:
                fb_up = (latest['feedback_up'] or 0) + (1 if up else 0)
                fb_down = (latest['feedback_down'] or 0) + (0 if up else 1)
                db.execute(
                    'UPDATE stock_memory SET feedback_up = ?, feedback_down = ?, created_at = ? WHERE symbol = ? AND created_at = ?',
                    (fb_up, fb_down, now, code, latest['created_at'])
                )
            else:
                fb_up = 1 if up else 0
                fb_down = 0 if up else 1
                db.execute(
                    'INSERT INTO stock_memory (symbol, name, verdict, score, summary, feedback_up, feedback_down, created_at) '
                    'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                    (code, '', '', None, '', fb_up, fb_down, now)
                )
            db.commit()
            return {'up': fb_up, 'down': fb_down}
    except Exception as e:
        log.warning(f"[Memory] 记录反馈失败: {e}")
        return None


def build_memory_prompt(code):
    """构建记忆上下文注入文本：上次分析结论 + 用户反馈（无记忆返回空串）"""
    entry = get_stock_memory(code)
    if not entry:
        return ''
    parts = []
    analyses = entry.get('analyses') or []
    feedback = entry.get('feedback') or {}
    ups, downs = feedback.get('up', 0), feedback.get('down', 0)
    if analyses:
        last = analyses[-1]
        parts.append(
            f"【历史分析记忆】\n上次分析时间：{last.get('time', '--')}\n"
            f"上次结论倾向：{last.get('verdict') or '--'}\n"
            f"上次综合评分：{last.get('score') if last.get('score') is not None else '--'}/100\n"
            f"上次结论摘要：{last.get('summary') or '--'}\n"
            f"历史分析次数：{len(analyses)} 次"
        )
    if ups or downs:
        parts.append(f"用户历史反馈：👍 有用 {ups} 次，👎 没用 {downs} 次")
    if not parts:
        return ''
    parts.append(
        "【要求】请结合本次最新数据，与历史分析做前后对比：哪些判断已被市场验证、"
        "哪些需要修正（行情已变/判断失误），并在报告中用『上次 vs 本次』视角提示变化。"
        "不要简单复述历史结论，重点是识别变化。"
    )
    return '\n'.join(parts)


def extract_verdict_from_report(text):
    """从 AI 报告文本提取倾向/评分/摘要（宽松解析，失败返回 None 不阻塞）"""
    verdict = ''
    score = None
    summary = ''
    try:
        for kw in ['看多', '谨慎偏多', '偏多', '看空', '谨慎偏空', '偏空', '观望', '中性']:
            if kw in text[:600]:
                verdict = kw
                break
        import re
        # 评分提取（保守优化）：优先定位在「综合评分/评分」标签或倾向词（决策仪表盘/结论段）
        # 附近的 X/100，避免误抓正文中随机的 "<N>/100"；全部落空才回退全文首个（保证不退化）。
        def _parse_score(m):
            try:
                s = int(m.group(1))
                return s if 0 <= s <= 100 else None
            except Exception:
                return None
        m = re.search(r'[^。\n]{0,24}(?:综合评分|评分)[^\n]{0,12}(\d{1,3})\s*/\s*100', text[:1600])
        if m:
            score = _parse_score(m)
        if score is None:
            for kw in ['看多', '谨慎偏多', '偏多', '看空', '谨慎偏空', '偏空', '观望', '中性']:
                idx = text.find(kw)
                if idx < 0 or idx > 1600:
                    continue
                seg = text[max(0, idx - 30): idx + 90]
                m = re.search(r'(\d{1,3})\s*/\s*100', seg)
                if m:
                    score = _parse_score(m)
                    break
        if score is None:
            m = re.search(r'(\d{1,3})\s*/\s*100', text)
            if m:
                score = _parse_score(m)
        # 摘要：取"核心结论/一句话定性"后的一句，或报告首行
        for kw in ['一句话定性', '核心结论', '核心判断']:
            idx = text.find(kw)
            if idx >= 0:
                seg = text[idx:idx + 200].replace('\n', ' ')
                m2 = re.search(r'[：:]\s*([^。！？]{5,60})', seg)
                if m2:
                    summary = m2.group(1).strip()
                    break
        if not summary:
            first_line = text.strip().split('\n')[0][:60] if text.strip() else ''
            if first_line:
                summary = first_line
    except Exception:
        pass
    return verdict, score, summary
