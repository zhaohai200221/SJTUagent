"""Workspace 相关错误、临时下载入口和附件路径辅助函数。

Workspace 是模型可操作文件的逻辑根目录；DownloadStore 只为已经存在的
Workspace 文件创建短期下载令牌，不复制文件内容。令牌只在本进程内存里，
Gateway 停止后自然全部失效，因此没有需要清理的残留文件。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from .config import PROJECT_ROOT


RUNTIME_DATA = PROJECT_ROOT / "runtime_data"
ATTACHMENTS_ROOT = RUNTIME_DATA / "attachments"


class WorkspaceError(RuntimeError):
    """Workspace、附件路径或下载入口无效。"""
    pass


@dataclass(frozen=True)
class DownloadEntry:
    """一个有时效的下载令牌及其归属 Session。"""
    download_id: str
    path: str
    session_id: str
    created_at: str
    expires_at: str


class DownloadStore:
    """在进程内存中保存临时下载映射，并在每次查询时丢弃过期项。

    下载令牌只在用户当前这次使用期间有意义，所以不写磁盘：进程退出即全部失效，
    前端重连后会重新获取列表。过期时间仍然保留，它是链接本身的安全约束。
    """

    def __init__(self, ttl_seconds: int = 3600) -> None:
        """设置令牌有效期；由 ClawRuntime 启动时创建一次。"""
        self.ttl_seconds = ttl_seconds
        self._entries: dict[str, dict[str, str]] = {}

    def create(self, file_path: Path, session_id: str) -> DownloadEntry:
        """为文件生成难以猜测的短 id，并设置 UTC 过期时间。"""
        self._purge_expired()
        download_id = f"download_{uuid4().hex[:10]}"
        created = datetime.now(timezone.utc)
        entry = {
            "path": str(file_path.resolve()),
            "sessionId": session_id,
            "createdAt": created.isoformat(timespec="seconds"),
            "expiresAt": (created + timedelta(seconds=self.ttl_seconds)).isoformat(
                timespec="seconds"
            ),
        }
        self._entries[download_id] = entry
        return DownloadEntry(
            download_id=download_id,
            path=entry["path"],
            session_id=session_id,
            created_at=entry["createdAt"],
            expires_at=entry["expiresAt"],
        )

    def resolve(self, download_id: str) -> Path:
        """解析有效下载 id；过期、未知或目标消失都会明确失败。"""
        self._purge_expired()
        entry = self._entries.get(download_id)
        if not entry:
            raise WorkspaceError(f"Unknown download id: {download_id}")
        target = Path(entry["path"]).resolve()
        if not target.is_file():
            raise WorkspaceError(f"Download target is not a file: {download_id}")
        return target

    def list(self, session_id: str) -> dict[str, dict[str, str]]:
        """返回指定 Session 仍然有效的下载入口。

        按 Session 过滤，防止不同会话互相看到彼此的临时下载链接。
        """
        self._purge_expired()
        return {
            key: value
            for key, value in self._entries.items()
            if value.get("sessionId") == session_id
        }

    def _purge_expired(self) -> None:
        """丢弃已经过期的下载记录。"""
        now = datetime.now(timezone.utc)
        self._entries = {
            key: entry
            for key, entry in self._entries.items()
            if datetime.fromisoformat(entry["expiresAt"]) > now
        }


def attachment_path(
    session_id: str, filename: str, attachments_root: Path = ATTACHMENTS_ROOT
) -> Path:
    """构造 Session 内附件路径，并再次验证最终父目录没有逃逸。"""
    safe_session = safe_name(session_id)
    safe_file = safe_name(filename)
    path = (attachments_root / safe_session / safe_file).resolve()
    root = (attachments_root / safe_session).resolve()
    if root != path.parent:
        raise WorkspaceError("Attachment path escapes session attachment directory.")
    return path


def safe_name(name: str) -> str:
    """将外部名称压缩为单个安全文件名，而不是允许任意相对路径。"""
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", name).strip("._")
    return cleaned or "file"
