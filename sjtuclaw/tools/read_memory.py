"""按 System Prompt 目录中的精确 key 读取长期 Memory 正文。"""

from __future__ import annotations

from typing import Any

from ..memory import MemoryLoader
from .base import SafetyLevel, Tool, ToolResult


def make_tool(memory_loader: MemoryLoader | None) -> Tool:
    """构造从 Memory 轻量目录按需进入正文的 READ_ONLY Tool。"""
    def handler(arguments: dict[str, Any]) -> ToolResult:
        """使用精确 key 读取完整长期记忆；未知 key 作为普通 Tool 失败返回。

        Runtime 会为成功调用额外记录 memory_retrieve Trace，便于验证模型没有
        在无关情况下加载全部 Memory。
        """
        if memory_loader is None:
            return ToolResult.failure("Memory loader is not configured.")
        key = arguments["key"]
        try:
            content = memory_loader.content(key)
        except KeyError as exc:
            return ToolResult.failure(str(exc), key=key)
        return ToolResult.success(key=key, content=content)

    return Tool(
        name="read_memory",
        description="Load the complete content of one persistent memory by exact key.",
        schema={
            "type": "object",
            "required": ["key"],
            "properties": {"key": {"type": "string"}},
        },
        handler=handler,
        safety_level=SafetyLevel.READ_ONLY,
    )
