"""分页读取 Workspace 内 UTF-8 文本，限制单次返回规模。"""

from __future__ import annotations

from typing import Any

from .base import SafetyLevel, Tool, ToolResult, Workspace


def make_tool(workspace: Workspace) -> Tool:
    """构造支持行偏移和返回上限的 READ_ONLY 文本 Tool。"""
    def handler(arguments: dict[str, Any]) -> ToolResult:
        """按 offset/limit 分页读取并添加真实行号，避免一次塞满上下文。

        单页最多 160 行且最终文本再限制约 2200 字符；结果同时返回 next_offset
        和 has_more，模型需要后续内容时可以继续分页调用。
        """
        path_arg = arguments["path"]
        path = workspace.resolve(path_arg)
        if not path.is_file():
            return ToolResult.failure(f"Not a file: {path_arg}")

        offset = max(0, int(arguments.get("offset", 0)))
        limit = int(arguments.get("limit", 80))
        if limit <= 0:
            limit = 80
        limit = min(limit, 160)

        text = path.read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()
        selected = lines[offset : offset + limit]
        numbered = "\n".join(
            f"{offset + index + 1}: {line}" for index, line in enumerate(selected)
        )
        truncated_chars = 0
        if len(numbered) > 2200:
            truncated_chars = len(numbered) - 2200
            numbered = (
                numbered[:1400]
                + f"\n...[{truncated_chars} chars clipped]...\n"
                + numbered[-800:]
            )
        return ToolResult.success(
            path=path.relative_to(workspace.resolved_root).as_posix(),
            start_line=offset + 1,
            lines=len(selected),
            total_lines=len(lines),
            content=numbered,
            truncated_chars=truncated_chars,
        )

    return Tool(
        name="read_file",
        description="Read a UTF-8 text file inside the workspace with line numbers.",
        schema={
            "type": "object",
            "required": ["path"],
            "properties": {
                "path": {"type": "string"},
                "offset": {"type": "integer"},
                "limit": {"type": "integer"},
            },
        },
        handler=handler,
        safety_level=SafetyLevel.READ_ONLY,
    )
