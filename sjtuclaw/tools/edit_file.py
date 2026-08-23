"""用精确文本匹配修改文件，避免模型依赖不稳定的行号补丁。"""

from __future__ import annotations

from typing import Any

from ..storage import write_text
from .base import SafetyLevel, Tool, ToolResult, Workspace


def make_tool(workspace: Workspace) -> Tool:
    """构造按精确旧文本替换第一个匹配项的 WRITE Tool。"""
    def handler(arguments: dict[str, Any]) -> ToolResult:
        """读取当前内容、验证匹配并提交一次替换。

        返回 remaining_matches 让模型知道相同文本是否仍存在。精确匹配避免
        文件变化后行号漂移，也避免一次无意修改所有重复片段。
        """
        path_arg = arguments["path"]
        path = workspace.resolve(path_arg)
        if not path.is_file():
            return ToolResult.failure(f"Not a file: {path_arg}")
        old_text = arguments["old_text"]
        new_text = arguments["new_text"]
        text = path.read_text(encoding="utf-8", errors="replace")
        count = text.count(old_text)
        if count == 0:
            return ToolResult.failure("old_text not found")
        write_text(path, text.replace(old_text, new_text, 1))
        return ToolResult.success(
            path=path.relative_to(workspace.resolved_root).as_posix(),
            replacements=1,
            remaining_matches=count - 1,
        )

    return Tool(
        name="edit_file",
        description="Replace the first exact text match in a UTF-8 workspace file.",
        schema={
            "type": "object",
            "required": ["path", "old_text", "new_text"],
            "properties": {
                "path": {"type": "string"},
                "old_text": {"type": "string"},
                "new_text": {"type": "string"},
            },
        },
        handler=handler,
        safety_level=SafetyLevel.WRITE,
    )
