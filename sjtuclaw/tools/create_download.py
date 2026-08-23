"""为 Workspace 中已有文件创建限时下载 id，不复制文件内容。"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..workspace import DownloadStore
from .base import SafetyLevel, Tool, ToolResult, Workspace


def make_tool(
    workspace: Workspace,
    download_store: DownloadStore,
    session_id_provider: Callable[[], str],
) -> Tool:
    """构造绑定 DownloadStore 和当前 Session 的临时下载 Tool。"""
    def handler(arguments: dict[str, Any]) -> ToolResult:
        """确认 Workspace 文件存在后创建一小时有效的 Gateway 下载入口。

        模型在生成报告等文件后调用。这里不复制文件，只保存随机 id、文件
        绝对路径、所属 Session 与过期时间，前端再访问返回的 URL。
        """
        path_arg = arguments["path"]
        path = workspace.resolve(path_arg)
        if not path.is_file():
            return ToolResult.failure(f"Not a file: {path_arg}")
        session_id = session_id_provider()
        if not session_id:
            return ToolResult.failure("No active session for download.")
        entry = download_store.create(path, session_id)
        return ToolResult.success(
            path=path.relative_to(workspace.resolved_root).as_posix(),
            download_id=entry.download_id,
            download_url=f"/api/downloads/{entry.download_id}",
            expires_at=entry.expires_at,
        )

    return Tool(
        name="create_download",
        description="Create a Gateway download entry for an existing workspace file.",
        schema={
            "type": "object",
            "required": ["path"],
            "properties": {"path": {"type": "string"}},
        },
        handler=handler,
        safety_level=SafetyLevel.DOWNLOAD,
    )
