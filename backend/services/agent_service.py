# -*- coding: utf-8 -*-
"""AI 智能体分析服务：自主规划 → 系统执行本地工具 → 流式撰写 → 动态补查。

独立模块，供 /api/analysis/ai/agent 路由调用。

v2：重构为结构化工具框架，委托 backend.ai.agent.StockAgent 执行。
    外部 API 不变（stream_agent_analysis 生成器 yield 协议保持一致）。
"""
import logging

log = logging.getLogger('stock-app')


def stream_agent_analysis(code, name, model_id=None, strategy=None):
    """AI 智能体分析（流式）。

    委托 StockAgent 运行编排循环，保持与前端 SSE 完全兼容的 yield 协议：
      ('__AGENT_PHASE__', 'planning' | 'executing:工具列表' | 'writing')
      ('__AGENT_QUERY__', 工具名)
      ('__AGENT_THINKING__', piece)
      (None, piece)            — 文本流
      ('__ERROR__', msg)       — 错误
    """
    from backend.ai.agent import StockAgent
    agent = StockAgent()
    yield from agent.run(code, name, model_id=model_id, strategy=strategy)
