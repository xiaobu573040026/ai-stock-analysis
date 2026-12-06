# -*- coding: utf-8 -*-
"""RAG 上下文构建器：将检索结果格式化为结构化 prompt 片段注入 AI 提示词。

T87：只渲染实时快照之外的互补面（past_analyses + stock_memory）——
新闻/资金流已由 ai_service._build_data_snapshot 注入快照，
此处不再重复渲染，避免同一请求内同题材出现两遍。
"""


def build_context_block(context: dict) -> str:
    """Format context dict into a readable block for AI prompts.

    Args:
        context: dict from ContextRetriever.retrieve()
                 （仅消费 past_analyses / stock_memory；news、capital_flow 被忽略）

    Returns:
        str: formatted context block (empty string if no data)
    """
    parts = []

    if context.get('past_analyses'):
        parts.append('## 历史分析记录')
        for a in context['past_analyses']:
            result_preview = (a.get('result') or '')[:200]
            score_str = f"评分{a['score']}" if a.get('score') is not None else '无评分'
            parts.append(f"- {a.get('date', '--')} {a.get('strategy', '--')}: {score_str} - {result_preview}")

    if context.get('stock_memory'):
        parts.append('## 记忆中的研判')
        for m in context['stock_memory']:
            score_str = f"(评分{m['score']})" if m.get('score') is not None else ''
            verdict = m.get('verdict') or '无倾向'
            summary = (m.get('summary') or '')[:100]
            fb = ''
            if m.get('feedback_up') or m.get('feedback_down'):
                fb = f" [👍{m.get('feedback_up', 0)} 👎{m.get('feedback_down', 0)}]"
            parts.append(f"- {m.get('date', '--')}: {verdict}{score_str} - {summary}{fb}")

    if not parts:
        return ''

    header = '【RAG 检索增强上下文】以下是从历史数据中检索的相关信息，供分析参考（与最新数据互补，如有冲突以最新数据为准）：'
    return header + '\n\n' + '\n'.join(parts)
