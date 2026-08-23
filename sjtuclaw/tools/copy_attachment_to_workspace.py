"""把当前 Session 的附件复制到 Workspace；写入前必须经过 Approval。"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..workspace import ATTACHMENTS_ROOT, attachment_path
from .base import SafetyLevel, Tool, ToolResult, Workspace


def make_tool(
    workspace: Workspace,
    session_id_provider: Callable[[], str],
    attachments_root: Path | None,
) -> Tool:
    """由 Tool Builder 注入 Workspace、当前 Session provider 和附件根目录。"""
    def handler(arguments: dict[str, Any]) -> ToolResult:
        """批准后复制当前 Session 的指定附件，并返回 Workspace 相对路径。

        handler 不信任模型提供的源路径，只接受附件文件名并通过
        ``attachment_path`` 绑定当前 Session；目标仍经过 Workspace.resolve。
        """
        session_id = session_id_provider()
        if not session_id:
            return ToolResult.failure("No active session for attachment copy.")
        source = attachment_path(
            session_id,
            arguments["attachment_name"],
            attachments_root=attachments_root or ATTACHMENTS_ROOT,
        )
        if not source.is_file():
            return ToolResult.failure("Attachment not found.")
        target = workspace.resolve(arguments["target_path"])
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        return ToolResult.success(
            attachment=source.name,
            path=target.relative_to(workspace.resolved_root).as_posix(),
        )

    return Tool(
        name="copy_attachment_to_workspace",
        description="Copy an uploaded session attachment into the workspace.",
        schema={
            "type": "object",
            "required": ["attachment_name", "target_path"],
            "properties": {
                "attachment_name": {"type": "string"},
                "target_path": {"type": "string"},
            },
        },
        handler=handler,
        safety_level=SafetyLevel.WRITE,
    )
