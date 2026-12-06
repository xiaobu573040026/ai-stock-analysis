# -*- coding: utf-8 -*-
"""AI 智能体工具框架（backend.ai）

提供结构化的工具定义、注册与执行机制，供 AI Agent 调用本地数据服务。

架构：
  tools/base.py      — 工具基类 Tool + ToolResult
  tools/stock_tools.py — 股票数据工具（实时行情/K线/技术指标/基本面/资金流等）
  tools/registry.py   — 工具注册中心 ToolRegistry
  agent.py            — 智能体编排器 StockAgent（plan → execute → write loop）
"""
