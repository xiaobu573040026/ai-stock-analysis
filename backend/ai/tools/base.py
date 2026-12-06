# -*- coding: utf-8 -*-
"""工具基类定义。

所有 AI Agent 可调用的工具均需继承 Tool 并实现 execute() 方法。
ToolResult 封装执行结果，携带成功/失败状态和结构化数据。
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class ToolResult:
    """工具执行结果。

    Attributes:
        success: 执行是否成功
        data: 成功时返回的结构化数据（通常是格式化文本）
        error: 失败时的错误描述
    """
    success: bool
    data: Any
    error: str = ''


class Tool(ABC):
    """工具基类。

    子类必须定义：
      - name:         工具唯一标识（英文，用于函数调用路由）
      - description:  工具描述（中文，供 AI 理解工具用途）
      - parameters:   JSON Schema 格式的参数定义
      - execute():    执行逻辑，返回 ToolResult
    """
    name: str = ''
    description: str = ''
    parameters: dict = field(default_factory=dict)

    @abstractmethod
    def execute(self, **kwargs) -> ToolResult:
        """执行工具，返回 ToolResult。"""
        ...

    def to_schema(self) -> dict:
        """转换为 OpenAI function-calling schema 格式。"""
        return {
            'type': 'function',
            'function': {
                'name': self.name,
                'description': self.description,
                'parameters': self.parameters,
            }
        }
