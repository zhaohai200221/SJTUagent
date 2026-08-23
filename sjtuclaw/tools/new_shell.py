"""为当前 Session 启动持久 Shell，属于需要 Approval 的执行能力。"""

from __future__ import annotations

from typing import Any

from ..shell import ShellController
from .base import SafetyLevel, Tool, ToolResult


def make_tool(shell_manager: ShellController) -> Tool:
    """构造启动 Session 级持久 Shell 的 EXECUTE Tool。"""
    def handler(arguments: dict[str, Any]) -> ToolResult:
        """Approval 通过后委托 SessionShellPool 创建或重置当前 Shell。"""
        return ToolResult.from_dict(shell_manager.new_shell(arguments.get("cwd", ".")))

    return Tool(
        name="new_shell",
        description="Start a workspace-bound shell state at a workspace directory.",
        schema={
            "type": "object",
            "required": [],
            "properties": {"cwd": {"type": "string"}},
        },
        handler=handler,
        safety_level=SafetyLevel.EXECUTE,
    )
