"""返回运行机器的当前时间；无副作用，因此无需 Approval。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .base import SafetyLevel, Tool, ToolResult


def make_tool() -> Tool:
    """构造无需任何外部依赖的只读时间 Tool。"""
    def handler(_arguments: dict[str, Any]) -> ToolResult:
        """在真正执行时读取本机带时区时间，而不是在 Registry 构建时缓存。"""
        return ToolResult.success(
            now=datetime.now().astimezone().isoformat(timespec="seconds"),
        )

    return Tool(
        name="current_time",
        description="Return the current local time as ISO 8601 text.",
        schema={"type": "object", "properties": {}, "required": []},
        handler=handler,
        safety_level=SafetyLevel.READ_ONLY,
    )
