"""在当前 Session 的持久 Shell 中执行命令；每次调用都需要 Approval。"""

from __future__ import annotations

from typing import Any

from ..shell import ShellController
from .base import SafetyLevel, Tool, ToolResult


def make_tool(shell_manager: ShellController) -> Tool:
    """构造在当前 Session 持久 Shell 中执行命令的 EXECUTE Tool。"""
    def handler(arguments: dict[str, Any]) -> ToolResult:
        """Approval 通过后委托 ShellPool，并把稳定 dict 转回 ToolResult。

        本 Tool 不自行解析命令，也不是 OS 沙箱；cwd 检查、超时和进程状态由
        ShellManager 负责，每次调用的风险确认由 Approval 负责。
        """
        return ToolResult.from_dict(
            shell_manager.run_command(
                arguments["command"], int(arguments.get("timeout", 10))
            )
        )

    return Tool(
        name="run_command",
        description=(
            "Run a shell command in the active workspace shell. Call this tool "
            "directly when execution is needed, including destructive commands. "
            "The Runtime requests approval before execution, so do not ask for "
            "approval in plain text first."
        ),
        schema={
            "type": "object",
            "required": ["command"],
            "properties": {
                "command": {"type": "string"},
                "timeout": {"type": "integer"},
            },
        },
        handler=handler,
        safety_level=SafetyLevel.EXECUTE,
    )
