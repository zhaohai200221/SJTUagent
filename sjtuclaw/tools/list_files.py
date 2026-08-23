"""在 Workspace 边界内列出文件，并跳过敏感名称。"""

from __future__ import annotations

from typing import Any

from .base import SENSITIVE_PARTS, SafetyLevel, Tool, ToolResult, Workspace, is_secret_name


def make_tool(workspace: Workspace) -> Tool:
    """构造受数量上限和敏感路径过滤保护的 READ_ONLY Tool。"""
    def handler(arguments: dict[str, Any]) -> ToolResult:
        """列出单个文件或递归目录，并按稳定顺序返回相对路径。

        模型通常先调用它了解 Workspace。最大返回 300 项，超出的文件不会
        进入上下文；``_hidden`` 同时过滤 runtime_data、.env 和疑似密钥。
        """
        path_arg = arguments.get("path", ".")
        path = workspace.resolve(path_arg)
        if not path.exists():
            return ToolResult.failure(f"Path not found: {path_arg}")
        limit = int(arguments.get("limit", 120))
        if limit <= 0:
            limit = 120
        limit = min(limit, 300)

        root = workspace.resolved_root
        if path.is_file():
            files = [path.relative_to(root).as_posix()]
        else:
            files = []
            for child in path.rglob("*"):
                if not child.is_file():
                    continue
                relative = child.relative_to(root)
                if _hidden(relative.parts):
                    continue
                files.append(relative.as_posix())
        files.sort()
        return ToolResult.success(
            path=path_arg,
            files=files[:limit],
            count=len(files),
            truncated=len(files) > limit,
        )

    return Tool(
        name="list_files",
        description="List file paths inside the workspace. Use path='.' for the root.",
        schema={
            "type": "object",
            "required": [],
            "properties": {
                "path": {"type": "string", "description": "Workspace-relative path."},
                "limit": {"type": "integer", "description": "Maximum paths to return."},
            },
        },
        handler=handler,
        safety_level=SafetyLevel.READ_ONLY,
    )


def _hidden(parts: tuple[str, ...]) -> bool:
    """判断相对路径任一段是否属于敏感运行数据或疑似密钥名称。"""
    if SENSITIVE_PARTS & set(parts):
        return True
    lowered = {part.lower() for part in parts}
    if "__pycache__" in lowered or ".venv" in lowered:
        return True
    return any(is_secret_name(part) for part in parts)
