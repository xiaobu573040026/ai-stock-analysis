# -*- coding: utf-8 -*-
"""RAG 上下文检索器：从 SQLite 数据库中提取与目标股票相关的历史上下文。

设计（T87）：RAG 只注入「实时数据快照之外」的互补面 ——
历史分析记录（past_analyses）+ 记忆中的研判（stock_memory），二者来自本地库；
新闻与资金流已由 ai_service._build_data_snapshot 联网抓取并注入快照，
此处不再重复抓取（避免同一份数据在同一 prompt 内被塞两遍 + 网络白抓一遍）。
"""

import json
import logging

from backend.database.connection import get_db

log = logging.getLogger('stock-app')


class ContextRetriever:
    """从数据库检索股票分析所需的历史上下文。

    Args:
        max_tokens: 上下文总 token 预算（按中文 ~4 字符/token 粗估）。
    """

    def __init__(self, max_tokens=4000):
        self.max_tokens = max_tokens

    def retrieve(self, symbol: str) -> dict:
        """Retrieve relevant context for a stock analysis.

        Returns:
            dict with keys: past_analyses, stock_memory
            （news / capital_flow 不再检索 —— 实时快照已提供，避免重复，见 T87）
        """
        context = {
            'past_analyses': self._get_past_analyses(symbol),
            'stock_memory': self._get_stock_memory(symbol),
        }
        return self._trim_to_budget(context)

    def _get_past_analyses(self, symbol):
        """Get recent analysis results for this stock."""
        try:
            with get_db() as db:
                rows = db.execute(
                    'SELECT strategy, result_json, score, created_at '
                    'FROM analysis_results WHERE symbol = ? '
                    'ORDER BY created_at DESC LIMIT 5',
                    (symbol,)
                ).fetchall()
                return [
                    {
                        'strategy': r[0],
                        'result': r[1],
                        'score': r[2],
                        'date': r[3],
                    }
                    for r in rows
                ]
        except Exception as e:
            log.warning(f"[RAG] 获取历史分析失败 ({symbol}): {e}")
            return []

    def _get_stock_memory(self, symbol):
        """Get stock memory (past verdicts and feedback)."""
        try:
            with get_db() as db:
                rows = db.execute(
                    'SELECT verdict, score, summary, feedback_up, feedback_down, created_at '
                    'FROM stock_memory WHERE symbol = ? '
                    'ORDER BY created_at DESC LIMIT 5',
                    (symbol,)
                ).fetchall()
                return [
                    {
                        'verdict': r[0],
                        'score': r[1],
                        'summary': r[2],
                        'feedback_up': r[3] or 0,
                        'feedback_down': r[4] or 0,
                        'date': r[5],
                    }
                    for r in rows
                ]
        except Exception as e:
            log.warning(f"[RAG] 获取股票记忆失败 ({symbol}): {e}")
            return []

    def _trim_to_budget(self, context):
        """Trim context to fit within token budget.

        Strategy: 先砍 past_analyses 再砍 stock_memory（后者分析价值更高）。
        T87 起 context 只含 past_analyses / stock_memory 两面。
        """
        text = json.dumps(context, ensure_ascii=False)
        est_tokens = len(text) // 4  # rough estimate: ~4 chars per token for Chinese
        if est_tokens <= self.max_tokens:
            return context

        # Priority order for trimming (lowest priority first):
        trim_order = ['past_analyses', 'stock_memory']
        # Number of items to keep per section when trimming
        item_limits = {'past_analyses': 3, 'stock_memory': 3}

        for key in trim_order:
            val = context.get(key)
            if isinstance(val, list) and len(val) > item_limits[key]:
                context[key] = val[:item_limits[key]]
                text = json.dumps(context, ensure_ascii=False)
                if len(text) // 4 <= self.max_tokens:
                    return context

        # Still over budget: truncate each list to 1 item
        for key in trim_order:
            val = context.get(key)
            if isinstance(val, list) and len(val) > 1:
                context[key] = val[:1]

        # Final safety: if still over, truncate result_json strings in past_analyses
        for a in context.get('past_analyses', []):
            if isinstance(a.get('result'), str) and len(a['result']) > 200:
                a['result'] = a['result'][:200] + '...'

        return context
