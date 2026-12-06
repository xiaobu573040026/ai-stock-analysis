# -*- coding: utf-8 -*-
"""工具注册中心。

集中管理所有可用工具，提供注册、查找、schema 导出和统一执行入口。
default_registry 在模块加载时自动注册所有内置股票工具。
"""
import logging
from typing import Optional

from .base import Tool, ToolResult

log = logging.getLogger('stock-app')


class ToolRegistry:
    """工具注册中心。

    用法：
        registry = ToolRegistry()
        registry.register(MyTool())
        result = registry.execute('my_tool', arg1='value')
    """

    def __init__(self):
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool):
        """注册一个工具实例。同名工具会被覆盖。"""
        self._tools[tool.name] = tool

    def get(self, name: str) -> Optional[Tool]:
        """按名称获取工具，未找到返回 None。"""
        return self._tools.get(name)

    def all_schemas(self) -> list:
        """导出所有已注册工具的 OpenAI function-calling schema 列表。"""
        return [t.to_schema() for t in self._tools.values()]

    def all_names(self) -> list:
        """返回所有已注册工具名称列表。"""
        return list(self._tools.keys())

    def execute(self, tool_name: str, **kwargs) -> ToolResult:
        """按名称执行工具。未找到返回失败 ToolResult。

        DM-111 修复：参数名 tool_name（原为 name）——agent.py 调用时同时传位置
        (internal_name) 和 kwargs name=股票名，原签名 name 与 kwargs['name'] 冲突
        报 "got multiple values for argument 'name'"。工具内部用 kwargs['name'] 读股票名，
        故注册中心参数改名 tool_name 彻底隔离。"""
        tool = self.get(tool_name)
        if not tool:
            return ToolResult(False, None, f'Tool {tool_name} not found')
        try:
            return tool.execute(**kwargs)
        except Exception as e:
            log.error(f"[ToolRegistry] 执行 {tool_name} 异常: {e}")
            return ToolResult(False, None, str(e)[:300])


def _build_default_registry() -> ToolRegistry:
    """构建默认注册中心，注册所有内置股票工具。"""
    from .stock_tools import (
        GetRealtimeQuoteTool,
        GetKlineDataTool,
        GetTechnicalIndicatorsTool,
        GetFundamentalDataTool,
        GetCapitalFlowTool,
        GetNewsTool,
        GetLhbRecordTool,
        GetMarginFlowTool,
        GetShareholderCountTool,
        GetChanStructureTool,
    )
    registry = ToolRegistry()
    for tool_cls in (
        GetRealtimeQuoteTool,
        GetKlineDataTool,
        GetTechnicalIndicatorsTool,
        GetFundamentalDataTool,
        GetCapitalFlowTool,
        GetNewsTool,
        GetLhbRecordTool,
        GetMarginFlowTool,
        GetShareholderCountTool,
        GetChanStructureTool,
    ):
        registry.register(tool_cls())
    return registry


# 默认注册中心（模块级单例，包含所有内置工具）
default_registry = _build_default_registry()
