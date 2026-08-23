"""创建不存在的 UTF-8 文本文件；拒绝静默覆盖，属于 WRITE Tool。"""

from __future__ import annotations

from typing import Any

from ..storage import write_text
from .base import SafetyLevel, Tool, ToolResult, Workspace


def make_tool(workspace: Workspace) -> Tool:
    """构造“只创建、不覆盖”语义的 WRITE Tool。"""
    def handler(arguments: dict[str, Any]) -> ToolResult:
        """Approval 通过后检查文件不存在，再写入内容。

        若调用者确实要覆盖已有文件，应明确选择 overwrite_file。
        """
        path_arg = arguments["path"]
        path = workspace.resolve(path_arg)
        if path.exists():
            return ToolResult.failure(f"File already exists: {path_arg}")
        write_text(path, arguments["content"])
        return ToolResult.success(
            path=path.relative_to(workspace.resolved_root).as_posix(),
            action="created",
        )

    return Tool(
        name="create_file",
        description="Create a new UTF-8 file inside the workspace.",
        schema={
            "type": "object",
            "required": ["path", "content"],
            "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
        },
        handler=handler,
        safety_level=SafetyLevel.WRITE,
    )
