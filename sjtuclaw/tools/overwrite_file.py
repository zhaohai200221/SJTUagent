"""整体创建或覆盖 UTF-8 文件；副作用通过 WRITE Approval 保护。"""

from __future__ import annotations

from typing import Any

from ..storage import write_text
from .base import SafetyLevel, Tool, ToolResult, Workspace


def make_tool(workspace: Workspace) -> Tool:
    """构造明确允许整体覆盖的 WRITE Tool。"""
    def handler(arguments: dict[str, Any]) -> ToolResult:
        """创建父目录并写入文件，返回 created/overwritten。

        与 create_file 分开注册，是为了让 Approval 面板清楚展示模型是否意图
        覆盖已有内容，而不是把两种风险语义隐藏在一个参数中。
        """
        path = workspace.resolve(arguments["path"])
        path.parent.mkdir(parents=True, exist_ok=True)
        existed = path.exists()
        write_text(path, arguments["content"])
        return ToolResult.success(
            path=path.relative_to(workspace.resolved_root).as_posix(),
            action="overwritten" if existed else "created",
        )

    return Tool(
        name="overwrite_file",
        description="Overwrite or create a UTF-8 file inside the workspace.",
        schema={
            "type": "object",
            "required": ["path", "content"],
            "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
        },
        handler=handler,
        safety_level=SafetyLevel.WRITE,
    )
