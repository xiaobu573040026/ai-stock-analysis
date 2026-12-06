# -*- coding: utf-8 -*-
"""RAG (Retrieval-Augmented Generation) 检索增强模块。

为 AI 股票分析提供历史上下文注入能力：
  retriever.py      — ContextRetriever：从 SQLite 检索历史分析、记忆等互补上下文
  context_builder.py — build_context_block：将检索结果格式化为结构化 prompt 片段

集成方式：在 ai_service.py 构建 prompt 时自动注入 RAG 上下文，
使 AI 能参考历史分析与记忆生成更精准的报告（新闻/资金流由实时快照提供，RAG 不重复抓取，见 T87）。
"""
