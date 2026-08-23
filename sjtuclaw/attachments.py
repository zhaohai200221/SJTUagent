"""按 Session 隔离的附件文件与元数据索引。

上传文件本身和元数据分开保存。模型上下文只看到元数据；若要读取文件，必须
通过受 Approval 保护的工具把附件复制到 Workspace。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .storage import read_json, write_json
from .workspace import safe_name


@dataclass(frozen=True)
class AttachmentEntry:
    """返回给 Gateway 与前端的附件元数据。"""
    name: str
    size: int
    content_type: str
    uploaded_at: str

    def to_dict(self) -> dict[str, str | int]:
        """转换为 Gateway 返回给前端的附件元数据，不暴露绝对路径。"""
        return {
            "name": self.name,
            "size": self.size,
            "contentType": self.content_type,
            "uploadedAt": self.uploaded_at,
        }


class AttachmentStore:
    """管理附件命名、Session 目录和元数据索引。"""
    def __init__(self, root: Path) -> None:
        """由 Runtime 启动时绑定 ``RuntimePaths.attachments_root``。"""
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def allocate(self, session_id: str, filename: str) -> Path:
        """为一次上传分配安全且不覆盖旧文件的目标路径。"""
        directory = self._session_root(session_id)
        directory.mkdir(parents=True, exist_ok=True)
        clean = safe_name(filename)
        target = directory / clean
        if target.exists():
            # 保留用户可识别的原文件名，仅在冲突时追加短随机后缀。
            target = directory / f"{target.stem}-{uuid4().hex[:8]}{target.suffix}"
        return target

    def record(
        self, session_id: str, path: Path, *, content_type: str = "application/octet-stream"
    ) -> AttachmentEntry:
        """文件落盘后记录大小、类型和时间，并更新 Session 索引。"""
        entry = AttachmentEntry(
            name=path.name,
            size=path.stat().st_size,
            content_type=content_type or "application/octet-stream",
            uploaded_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        )
        index = self._index_path(session_id)
        entries = self._load(session_id)
        entries.append(entry.to_dict())
        write_json(index, entries)
        return entry

    def list(self, session_id: str) -> list[dict[str, str | int]]:
        """Gateway 快照和 ContextBuilder 调用，返回指定 Session 元数据。"""
        return self._load(session_id)

    def descriptions(self, session_id: str) -> str:
        """生成注入 Context 的轻量目录，不读取或注入附件正文。"""
        entries = self.list(session_id)
        if not entries:
            return "(no attachments)"
        return "\n".join(
            f"- {item['name']} ({item['size']} bytes, {item.get('contentType', '')}, uploaded {item.get('uploadedAt', '')})"
            for item in entries
        )

    def _load(self, session_id: str) -> list[dict[str, str | int]]:
        """读取元数据；索引损坏时直接暴露错误。"""
        index = self._index_path(session_id)
        if not index.exists():
            return []
        data = read_json(index, label="Attachment index")
        if not isinstance(data, list):
            raise ValueError(f"Attachment index must contain a list: {index}")
        return data

    def _session_root(self, session_id: str) -> Path:
        """把外部 Session id 清洗后映射为附件子目录。"""
        return self.root / safe_name(session_id)

    def _index_path(self, session_id: str) -> Path:
        """返回与附件文件分离的 Session 元数据索引路径。"""
        return self.root / "_metadata" / f"{safe_name(session_id)}.json"
