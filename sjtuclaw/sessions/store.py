"""Session 的 JSON 持久化与消息协议校验。

每个 Session 独立保存为一个 JSON 文件。Store 不持有"当前是哪个会话"这类
共享状态，调用方必须显式指明操作对象：CLI 把它记在进程内，Gateway 由请求
携带。活动消息、压缩摘要和归档原文分开存放，使上下文可以缩小而原始历史仍
可审计。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from ..config import PROJECT_ROOT
from ..llm import Message
from ..storage import read_json, write_json


DEFAULT_SESSIONS_DIR = PROJECT_ROOT / "runtime_data" / "sessions"
INITIAL_SESSION_ID = "default"
# 早期版本在同一目录用 index.json 记录"当前会话"。该指针已经删除，这里只是
# 让 list() 忽略旧安装留下的文件；确认无用后可以直接删掉那个文件。
LEGACY_INDEX_FILE = "index.json"


class SessionStoreError(RuntimeError):
    """Session 数据无法安全读取或保存时抛出，由入口层转换为用户错误。"""


class SessionNotFoundError(SessionStoreError):
    """请求的 Session id 不存在。入口层可将它稳定映射为 404。"""


def _now_iso() -> str:
    """生成 Session 创建、修改和 Skill 使用记录的统一 UTC 时间。"""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _normalize_messages(value: Any, label: str) -> list[Message]:
    """从磁盘恢复消息，并严格校验原生 Tool Calling 关联字段。"""
    if not isinstance(value, list):
        raise SessionStoreError(f"{label} must be a list.")
    normalized: list[Message] = []
    for item in value:
        if not isinstance(item, dict):
            raise SessionStoreError(f"{label} item must be an object.")
        role = item.get("role")
        content = item.get("content")
        if content is None:
            # OpenAI 格式允许只带 tool_calls 的 assistant 消息把 content 存成
            # null，这里统一读成空字符串。
            content = ""
        if role not in {"user", "assistant", "system", "tool"} or not isinstance(content, str):
            raise SessionStoreError(f"{label} item has invalid role/content.")
        message: Message = {"role": role, "content": content}
        if role == "assistant" and "tool_calls" in item:
            calls = item["tool_calls"]
            if not isinstance(calls, list):
                raise SessionStoreError(f"{label} assistant tool_calls must be a list.")
            normalized_calls = []
            for call in calls:
                if not isinstance(call, dict) or not isinstance(call.get("id"), str):
                    raise SessionStoreError(f"{label} has an invalid assistant tool call.")
                function = call.get("function")
                if not isinstance(function, dict):
                    raise SessionStoreError(f"{label} tool call is missing function data.")
                name = function.get("name")
                arguments = function.get("arguments")
                if not isinstance(name, str) or not isinstance(arguments, str):
                    raise SessionStoreError(f"{label} tool call has invalid function data.")
                normalized_calls.append(
                    {
                        "id": call["id"],
                        "type": "function",
                        "function": {"name": name, "arguments": arguments},
                    }
                )
            message["tool_calls"] = normalized_calls
        if role == "tool":
            tool_call_id = item.get("tool_call_id")
            if not isinstance(tool_call_id, str) or not tool_call_id:
                raise SessionStoreError(f"{label} tool message is missing tool_call_id.")
            message["tool_call_id"] = tool_call_id
            if isinstance(item.get("name"), str) and item["name"]:
                message["name"] = item["name"]
        normalized.append(message)
    return normalized


@dataclass
class Session:
    """一个会话的 Workspace、活动历史、摘要、归档与 Skill 使用记录。"""
    session_id: str
    title: str
    workspace: str
    messages: list[Message] = field(default_factory=list)
    summary: str = ""
    archived_messages: list[Message] = field(default_factory=list)
    skill_usage: list[dict[str, Any]] = field(default_factory=list)
    created_at: str = field(default_factory=_now_iso)
    updated_at: str = field(default_factory=_now_iso)

    @classmethod
    def from_dict(
        cls, data: dict[str, Any], *, default_workspace: Path = PROJECT_ROOT
    ) -> "Session":
        """把磁盘 JSON 恢复成 Session，并校验所有活动和归档消息。

        由 ``SessionStore.get`` 调用。必填元数据缺失或消息协议损坏时抛出
        SessionStoreError。旧版 Session 唯独允许缺少 workspace，Store 会用迁移
        默认值补齐并立即重新保存；迁移完成后 Session 自身是唯一数据来源。
        """
        required = (
            "sessionId",
            "title",
            "messages",
            "summary",
            "archivedMessages",
            "skillUsage",
            "createdAt",
            "updatedAt",
        )
        missing = next((key for key in required if key not in data), None)
        if missing:
            raise SessionStoreError(f"Session file missing field: {missing}")
        session_id = str(data["sessionId"])
        title = str(data["title"])
        workspace = data.get("workspace", str(default_workspace.resolve()))
        if not isinstance(workspace, str) or not workspace.strip():
            raise SessionStoreError("Session file has invalid workspace.")
        messages = data["messages"]
        summary = data["summary"]
        archived_messages = data["archivedMessages"]
        skill_usage = data["skillUsage"]
        if not isinstance(summary, str) or not isinstance(skill_usage, list):
            raise SessionStoreError("Session file has invalid summary or skillUsage.")
        created_at = str(data["createdAt"])
        updated_at = str(data["updatedAt"])
        normalized = _normalize_messages(messages, "Session messages")
        normalized_archive = _normalize_messages(
            archived_messages, "Archived session messages"
        )
        return cls(
            session_id=session_id,
            title=title,
            workspace=str(Path(workspace).expanduser().resolve()),
            messages=normalized,
            summary=summary,
            archived_messages=normalized_archive,
            skill_usage=skill_usage,
            created_at=created_at,
            updated_at=updated_at,
        )

    def to_dict(self) -> dict[str, Any]:
        """转换为持久化与 Gateway 共用的 camelCase JSON 结构。"""
        return {
            "sessionId": self.session_id,
            "title": self.title,
            "workspace": self.workspace,
            "messages": self.messages,
            "summary": self.summary,
            "archivedMessages": self.archived_messages,
            "skillUsage": self.skill_usage,
            "createdAt": self.created_at,
            "updatedAt": self.updated_at,
        }

    @property
    def message_count(self) -> int:
        """活动消息数量；Session 列表和前端侧栏使用，不包含归档。"""
        return len(self.messages)

    @property
    def archived_message_count(self) -> int:
        """已经参加 Compaction 但仍保留原文的消息数量。"""
        return len(self.archived_messages)

    def touch(self) -> None:
        """消息、标题、摘要或 Skill usage 变化后更新时间。"""
        self.updated_at = _now_iso()


class SessionStore:
    """逐 Session 保存 JSON；Store 自身不记录任何"当前会话"状态。"""

    def __init__(
        self,
        root: Path = DEFAULT_SESSIONS_DIR,
        *,
        default_workspace: Path = PROJECT_ROOT,
    ) -> None:
        """创建 Session 目录，并保证至少存在一个可用会话。

        ClawRuntime 启动时调用一次；测试通过传入临时 root 获得完全隔离的状态。
        """
        self.root = root
        self.default_workspace = default_workspace.expanduser().resolve()
        self.default_workspace.mkdir(parents=True, exist_ok=True)
        self.root.mkdir(parents=True, exist_ok=True)
        self._ensure_initial_session()

    def create(
        self, title: str | None = None, *, workspace: Path | None = None
    ) -> Session:
        """生成唯一 id 并保存一个空 Session；不改变任何调用方的选择。"""
        session_id = self._new_session_id()
        target_workspace = (workspace or self.default_workspace).expanduser().resolve()
        target_workspace.mkdir(parents=True, exist_ok=True)
        session = Session(
            session_id=session_id,
            title=title or session_id,
            workspace=str(target_workspace),
        )
        self.save(session)
        return session

    def get(self, session_id: str) -> Session:
        """读取指定 Session 的最新磁盘快照。

        几乎所有 Runtime turn、Gateway 详情和 CLI 展示都会调用。每次重新读取
        而非返回长期缓存，确保调用者看到最近一次落盘的消息。
        """
        path = self._session_path(session_id)
        if not path.exists():
            raise SessionNotFoundError(f"Session not found: {session_id}")
        data = self._read_object(path, label="Session file", kind="Session file")
        needs_workspace_migration = "workspace" not in data
        session = Session.from_dict(data, default_workspace=self.default_workspace)
        if needs_workspace_migration:
            self.save(session)
        return session

    def set_workspace(self, session_id: str, workspace: Path) -> Session:
        """修改单个 Session 的 Workspace；Session 自身是唯一数据来源。"""
        root = workspace.expanduser().resolve()
        root.mkdir(parents=True, exist_ok=True)
        session = self.get(session_id)
        session.workspace = str(root)
        session.touch()
        self.save(session)
        return session

    def save(self, session: Session) -> None:
        """保存一个完整 Session；Compaction 和修改操作最终使用此入口。"""
        path = self._session_path(session.session_id)
        self._write_object(
            path,
            session.to_dict(),
            error=f"Failed to save session {session.session_id}",
        )

    def list(self) -> list[Session]:
        """读取并按更新时间列出全部 Session；损坏文件直接报错。"""
        sessions = [self.get(path.stem) for path in self._session_paths()]
        sessions.sort(key=lambda session: session.updated_at, reverse=True)
        return sessions

    def rename(self, session_id: str, title: str) -> Session:
        """重新读取 Session，修改标题并保存。"""
        session = self.get(session_id)
        session.title = title
        session.touch()
        self.save(session)
        return session

    def delete(self, session_id: str) -> None:
        """删除一个 Session；Runtime 随后还会关闭其持久 Shell。

        永远保留最后一个会话，这样 CLI 和 Gateway 都不会面对一个空列表。删除
        后 Store 没有需要修补的指针，正在使用该会话的调用方自己决定去哪。
        """
        path = self._session_path(session_id)
        if not path.exists():
            raise SessionNotFoundError(f"Session not found: {session_id}")
        if len(self._session_paths()) <= 1:
            raise SessionStoreError("The last remaining session cannot be deleted.")
        path.unlink()

    def append_messages(self, session_id: str, messages: list[Message]) -> Session:
        """重新读取 Session，追加消息并保存。"""
        session = self.get(session_id)
        session.messages.extend(messages)
        session.touch()
        self.save(session)
        return session

    def record_skill_usage(
        self,
        session_id: str,
        *,
        skill: str,
        task: str,
        source: str,
        result: str,
        reason: str = "",
        output_path: str = "",
    ) -> Session:
        """追加一次已完成 Skill 的审计记录。

        ``ClawRuntime._record_skill_usage`` 调用。记录任务、来源、选择原因、
        最终结果与输出路径，但不会把这些字段重新注入普通消息历史。
        """
        session = self.get(session_id)
        session.skill_usage.append(
            {
                "skill": skill,
                "sessionId": session.session_id,
                "task": task,
                "source": source,
                "reason": reason,
                "result": result,
                "outputPath": output_path,
                "usedAt": _now_iso(),
            }
        )
        session.touch()
        self.save(session)
        return session

    def exists(self, session_id: str) -> bool:
        """快速检查 Session 文件是否存在，不解析内容。"""
        return self._session_path(session_id).exists()

    def _ensure_initial_session(self) -> None:
        """首个 Session 只在目录为空时补齐，它此后不再有任何特殊地位。"""
        if self._session_paths():
            return
        self.save(
            Session(
                session_id=INITIAL_SESSION_ID,
                title="Default",
                workspace=str(self.default_workspace),
            )
        )

    def _session_paths(self) -> list[Path]:
        """列出全部 Session 文件路径，不解析内容。"""
        return [
            path
            for path in sorted(self.root.glob("*.json"))
            if path.name != LEGACY_INDEX_FILE
        ]

    @staticmethod
    def _read_object(path: Path, *, label: str, kind: str) -> dict[str, Any]:
        """集中完成 JSON 损坏和顶层类型检查，公开方法只保留正常流程。"""
        try:
            data = read_json(path, label=label)
        except ValueError as exc:
            raise SessionStoreError(
                f"{kind} is damaged and was not modified: {path}"
            ) from exc
        if not isinstance(data, dict):
            raise SessionStoreError(f"{kind} must contain an object: {path}")
        return data

    @staticmethod
    def _write_object(path: Path, data: dict[str, Any], *, error: str) -> None:
        """集中把底层 I/O 错误转换成 Session 领域错误。"""
        try:
            write_json(path, data)
        except OSError as exc:
            raise SessionStoreError(f"{error}: {exc}") from exc

    def _new_session_id(self) -> str:
        """生成短随机 id，并在极低概率碰撞时继续重试。"""
        while True:
            session_id = f"session_{uuid4().hex[:8]}"
            if not self.exists(session_id):
                return session_id

    def _session_path(self, session_id: str) -> Path:
        """把 id 映射成单个 JSON 文件，并拒绝目录分隔符和特殊路径。"""
        if "/" in session_id or "\\" in session_id or session_id in {"", ".", ".."}:
            raise SessionStoreError(f"Invalid session id: {session_id}")
        return self.root / f"{session_id}.json"
