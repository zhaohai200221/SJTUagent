"""共享 ClawRuntime 的 FastAPI Gateway。

路由只负责 HTTP 校验、payload 转换和错误码，不复制 Agent 业务逻辑。Gateway
lifespan 同时管理 SchedulerWorker 和 Runtime 长期资源。服务端不保存"当前是哪个
会话"，每个请求都必须自己带上 Session id，因此多个标签页互不干扰。
"""

from __future__ import annotations

from contextlib import asynccontextmanager
import os
from pathlib import Path
import string
from typing import Any

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from ..approval import ApprovalError
from ..llm import LLMClient, LLMError
from ..runtime import ClawRuntime
from ..scheduler import (
    SchedulerError,
    SchedulerStore,
    SchedulerWorker,
    fail_approval_task,
    finish_approval_task,
    parse_schedule,
)
from ..sessions import SessionNotFoundError, SessionStoreError
from ..workspace import WorkspaceError


STATIC_DIR = Path(__file__).resolve().parent / "static"
INDEX_PATH = STATIC_DIR / "index.html"


class ChatRequest(BaseModel):
    """ChatPanel 发送消息时提交的正文与目标 Session。"""
    message: str
    session_id: str


class SessionCreateRequest(BaseModel):
    """左侧栏新建 Session 的可选标题，以及可选的初始 Workspace。

    前端把当前会话的 Workspace 传过来即可让新会话延续同一目录；留空则使用
    Runtime 启动时的默认 Workspace。
    """
    title: str | None = None
    workspace: str | None = None


class SessionRenameRequest(BaseModel):
    """SessionSidebar 重命名对话时提交的新标题，id 仍来自 URL。"""
    title: str


class WorkspaceSetRequest(BaseModel):
    """调用方明确切换 Workspace 时提交的现有本地路径。"""
    path: str


class ApprovalDenyRequest(BaseModel):
    """用户拒绝高风险操作时可附带的原因，随后会进入工具执行结果。"""
    reason: str = ""


class TaskCreateRequest(BaseModel):
    """Inspector 创建定时任务所需的计划表达式、内容和 Session。"""
    schedule: str
    content: str
    session_id: str


class MemorySaveRequest(BaseModel):
    """图形化入口创建或更新长期 Memory 时提交的稳定 key 与完整正文。"""
    key: str
    content: str


def create_app(
    runtime: ClawRuntime | None = None,
    scheduler_store: SchedulerStore | None = None,
    *,
    start_scheduler: bool = True,
) -> FastAPI:
    """组装 API、静态前端与可选的 Scheduler 生命周期。"""
    claw = runtime or ClawRuntime(LLMClient())
    scheduler = scheduler_store or SchedulerStore(claw.paths.tasks_path)
    worker = SchedulerWorker(claw, scheduler)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        """随 Gateway 启停 Scheduler Worker，并最终关闭全部 Runtime Shell。"""
        # 测试可关闭后台 Worker；生产 Gateway 启停时确保 Worker 与 Shell 一起清理。
        if start_scheduler:
            await worker.start()
        try:
            yield
        finally:
            if start_scheduler:
                await worker.stop()
            claw.close()

    app = FastAPI(title="SJTUClaw Gateway", lifespan=lifespan)
    app.state.claw = claw
    app.state.scheduler = scheduler
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    async def not_found(_request, exc: Exception) -> JSONResponse:
        """把明确的资源不存在领域异常统一翻译为 HTTP 404。"""
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    async def bad_request(_request, exc: Exception) -> JSONResponse:
        """把可预期领域错误统一翻译为前端可显示的 HTTP 400 detail。"""
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    # 领域异常在 HTTP 边界集中翻译，路由本身只展示正常业务流程。
    app.add_exception_handler(SessionNotFoundError, not_found)
    for error_type in (
        SessionStoreError,
        LLMError,
        WorkspaceError,
        SchedulerError,
        ApprovalError,
    ):
        app.add_exception_handler(error_type, bad_request)

    @app.get("/")
    def index() -> FileResponse:
        """浏览器打开 Gateway 根地址时返回 Vite 生产构建入口。"""
        return FileResponse(INDEX_PATH)

    @app.get("/api/sessions")
    def list_sessions() -> dict[str, Any]:
        """SessionSidebar 首次加载和刷新时取得会话摘要，按更新时间倒序。"""
        return {"sessions": [_session_payload(item) for item in claw.sessions.list()]}

    @app.get("/api/sessions/{session_id}")
    def get_session(session_id: str) -> dict[str, Any]:
        """前端切换或刷新某个 Session 时返回其完整详情。"""
        return _session_payload(claw.sessions.get(session_id), include_messages=True)

    @app.post("/api/sessions")
    def create_session(request: SessionCreateRequest) -> dict[str, Any]:
        """创建新 Session 并返回详情；选中与否由前端自己决定。"""
        session = claw.create_session(
            request.title,
            workspace=Path(request.workspace) if request.workspace else None,
        )
        return _session_payload(session, include_messages=True)

    @app.post("/api/sessions/{session_id}/rename")
    def rename_session(session_id: str, request: SessionRenameRequest) -> dict[str, Any]:
        """由侧栏重命名对话，并通过 SessionStore 保存修改。"""
        return _session_payload(
            claw.sessions.rename(session_id, request.title), include_messages=True
        )

    @app.delete("/api/sessions/{session_id}")
    def delete_session(session_id: str) -> dict[str, Any]:
        """删除会话并通过 Runtime 同时释放它拥有的持久 Shell。

        服务端没有需要修补的选择状态；删掉自己正在看的会话后，由前端重新挑一个。
        """
        claw.delete_session(session_id)
        return {"ok": True}

    @app.post("/api/chat")
    def chat(request: ChatRequest) -> dict[str, Any]:
        """同步执行一个普通或显式 Skill turn，供 ChatPanel 发送按钮调用。

        返回最终回复、待审批 id、可选 Compaction 摘要和最新 Session。当前不是
        流式接口，所以前端在请求期间显示忙碌状态。
        """
        message = request.message.strip()
        if not message:
            raise HTTPException(status_code=400, detail="Message is empty.")
        skill_request = _parse_skill_message(message)
        if skill_request is None:
            result = claw.send_message_result(message, request.session_id)
        else:
            name, task = skill_request
            claw.skill_loader.reload()
            if name not in claw.skill_loader.skills:
                raise HTTPException(status_code=404, detail=f"Unknown skill: {name}")
            result = claw.send_skill_message(name, task, request.session_id)
        session = claw.sessions.get(request.session_id)
        return _turn_payload(result, session)

    @app.get("/api/sessions/{session_id}/workspace")
    def get_workspace(session_id: str) -> dict[str, Any]:
        """返回指定 Session 自己绑定的 Workspace。"""
        return {
            "sessionId": session_id,
            "workspace": str(claw.workspace_for(session_id)),
        }

    @app.post("/api/sessions/{session_id}/workspace")
    def set_workspace(session_id: str, request: WorkspaceSetRequest) -> dict[str, Any]:
        """只修改指定 Session 的 Workspace。"""
        return {
            "sessionId": session_id,
            "workspace": str(claw.set_workspace(Path(request.path), session_id)),
        }

    @app.get("/api/sessions/{session_id}/workspace/browse")
    def browse_workspace(session_id: str, path: str | None = None) -> dict[str, Any]:
        """为本地网页目录对话框列出真实文件系统中的子目录。"""
        current = Path(path).expanduser().resolve() if path else claw.workspace_for(session_id)
        if not current.is_dir():
            raise WorkspaceError(f"Workspace directory does not exist: {current}")
        try:
            directories = []
            for child in current.iterdir():
                try:
                    if child.is_dir():
                        directories.append({"name": child.name, "path": str(child.resolve())})
                except OSError:
                    # 单个受保护目录不应让整个父目录无法浏览。
                    continue
        except OSError as exc:
            raise WorkspaceError(f"Unable to browse directory: {current}") from exc
        directories.sort(key=lambda item: item["name"].casefold())
        parent = None if current.parent == current else str(current.parent)
        return {
            "sessionId": session_id,
            "current": str(current),
            "parent": parent,
            "roots": _filesystem_roots(),
            "directories": directories,
        }

    @app.get("/api/approvals")
    def list_approvals() -> dict[str, Any]:
        """Inspector 获取仍在等待用户决定的 ApprovalRequest。"""
        return {
            "approvals": [
                _approval_payload(
                    item,
                    workspace=str(claw.workspace_for(item.session_id)),
                )
                for item in claw.approvals.list_active()
            ]
        }

    def decide_approval(
        approval_id: str, *, approved: bool, reason: str = ""
    ) -> dict[str, Any]:
        """共享批准/拒绝流程，并在失败时同步其 Scheduler run。"""
        request = None
        try:
            request = claw.approvals.get(approval_id)
            result = (
                claw.approve(approval_id)
                if approved
                else claw.deny(approval_id, reason)
            )
            finish_approval_task(scheduler, request.task_id, result)
            return _turn_payload(result, claw.sessions.get(request.session_id))
        except (ApprovalError, LLMError, SessionStoreError, SchedulerError) as exc:
            fail_approval_task(scheduler, request.task_id if request else "", exc)
            raise

    @app.post("/api/approvals/{approval_id}/approve")
    def approve(approval_id: str) -> dict[str, Any]:
        """用户点击批准后执行副作用并恢复原 Agent turn。"""
        return decide_approval(approval_id, approved=True)

    @app.post("/api/approvals/{approval_id}/deny")
    def deny(approval_id: str, request_body: ApprovalDenyRequest) -> dict[str, Any]:
        """用户点击拒绝后写入失败的工具执行结果并让模型继续回答。"""
        return decide_approval(
            approval_id, approved=False, reason=request_body.reason
        )

    @app.get("/api/downloads")
    def list_downloads(session_id: str) -> dict[str, Any]:
        """ChatPanel 获取指定 Session 尚未过期的下载入口。"""
        return {"downloads": claw.download_store.list(session_id)}

    @app.get("/api/downloads/{download_id}")
    def download(download_id: str):
        """浏览器真正下载文件时解析临时 id 并返回 FileResponse。"""
        try:
            return FileResponse(claw.download_store.resolve(download_id))
        except WorkspaceError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/sessions/{session_id}/attachments")
    def list_attachments(session_id: str) -> dict[str, Any]:
        """ChatPanel 获取指定 Session 的附件元数据。"""
        _ensure_session(claw, session_id)
        return {
            "sessionId": session_id,
            "attachments": claw.attachment_store.list(session_id),
        }

    @app.post("/api/sessions/{session_id}/attachments")
    async def upload_attachment(
        session_id: str, file: UploadFile = File(...)
    ) -> dict[str, Any]:
        """流式接收单个附件并限制为 25 MiB。

        先写入 Session 附件区，超限立即删除半成品；完成后才更新元数据索引。
        文件不会自动进入 Workspace，模型需申请 copy_attachment Tool。
        """
        _ensure_session(claw, session_id)
        target = claw.attachment_store.allocate(session_id, file.filename or "attachment")
        size = 0
        with target.open("wb") as handle:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > 25 * 1024 * 1024:
                    handle.close()
                    target.unlink(missing_ok=True)
                    raise HTTPException(status_code=413, detail="Attachment exceeds 25 MiB.")
                handle.write(chunk)
        entry = claw.attachment_store.record(
            session_id, target, content_type=file.content_type or "application/octet-stream"
        )
        return {"ok": True, "sessionId": session_id, "attachment": entry.to_dict()}

    @app.get("/api/tasks")
    def list_tasks() -> dict[str, Any]:
        """Inspector 刷新任务状态和运行历史。"""
        return {"tasks": [scheduler.display(item) for item in scheduler.list()]}

    @app.post("/api/tasks")
    def create_task(request: TaskCreateRequest) -> dict[str, Any]:
        """解析用户计划表达式并创建绑定 Session 的一次性或周期任务。"""
        _ensure_session(claw, request.session_id)
        kind, value = parse_schedule(request.schedule)
        task = (
            scheduler.create_periodic(request.content, request.session_id, int(value))
            if kind == "periodic"
            else scheduler.create_once(request.content, request.session_id, value)
        )
        return scheduler.display(task)

    @app.post("/api/tasks/{task_id}/cancel")
    def cancel_task(task_id: str) -> dict[str, Any]:
        """取消尚未运行的 scheduled 任务；活动任务由 Store 明确拒绝。"""
        return scheduler.display(scheduler.cancel(task_id))

    @app.delete("/api/tasks/{task_id}")
    def delete_task(task_id: str) -> dict[str, Any]:
        """永久删除 done 或 cancelled 任务的历史记录。"""
        deleted = scheduler.delete(task_id)
        return {"ok": True, "taskId": deleted.task_id}

    @app.get("/api/memories")
    def list_memories() -> dict[str, Any]:
        """返回轻量 Memory 目录；完整正文只在查看单条时传输。"""
        return {
            "memories": [
                _memory_payload(item) for item in claw.memory_loader.list()
            ]
        }

    @app.get("/api/memories/{key:path}")
    def get_memory(key: str) -> dict[str, Any]:
        """按精确 key 返回一条 Memory 的摘要与完整正文。"""
        return _memory_payload(_memory_or_404(claw, key), include_content=True)

    @app.post("/api/memories")
    def save_memory(request: MemorySaveRequest) -> dict[str, Any]:
        """复用 Runtime 的摘要生成与 Markdown 持久化路径保存 Memory。"""
        try:
            memory = claw.save_memory(request.key, request.content)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _memory_payload(memory, include_content=True)

    @app.delete("/api/memories/{key:path}")
    def delete_memory(key: str) -> dict[str, Any]:
        """删除用户明确选中的长期 Memory。"""
        memory = _memory_or_404(claw, key)
        claw.memory_loader.delete(memory.key)
        return {"ok": True, "key": memory.key}

    @app.get("/api/skills")
    def list_skills() -> dict[str, Any]:
        """聊天输入菜单获取 Skill 名称和简介，不返回完整正文。"""
        claw.skill_loader.reload()
        return {
            "skills": [
                {
                    "name": item.name,
                    "description": item.description,
                }
                for item in claw.skill_loader.skills.values()
            ]
        }

    @app.get("/api/skills/{name}")
    def get_skill(name: str) -> dict[str, Any]:
        """查看单个 Skill 的名称和 description，仍不加载指令正文。"""
        claw.skill_loader.reload()
        skill = claw.skill_loader.skills.get(name)
        if skill is None:
            raise HTTPException(status_code=404, detail=f"Unknown skill: {name}")
        return {"name": skill.name, "description": skill.description}

    return app


def _ensure_session(runtime: ClawRuntime, session_id: str) -> None:
    """附件路由在触碰磁盘前确认 Session 存在。"""
    runtime.sessions.get(session_id)


def _memory_or_404(runtime: ClawRuntime, key: str):
    """把 MemoryLoader 的精确 key 查询失败翻译为 HTTP 404。"""
    try:
        return runtime.memory_loader.get(key)
    except KeyError as exc:
        detail = exc.args[0] if exc.args else f"Unknown memory: {key}"
        raise HTTPException(status_code=404, detail=str(detail)) from exc


def _filesystem_roots() -> list[dict[str, str]]:
    """返回网页目录浏览器可以直接跳转的本机文件系统根目录。"""
    if os.name != "nt":
        return [{"name": "/", "path": "/"}]
    roots = []
    for letter in string.ascii_uppercase:
        root = Path(f"{letter}:\\")
        if root.is_dir():
            roots.append({"name": f"{letter}:", "path": str(root)})
    return roots


def _parse_skill_message(message: str) -> tuple[str, str] | None:
    """解析网页聊天中的 ``/skill <name> <task>`` 显式调用。"""
    parts = message.split(maxsplit=2)
    if not parts or parts[0] != "/skill":
        return None
    if len(parts) < 3 or not parts[2].strip():
        raise HTTPException(
            status_code=400,
            detail="Usage: /skill <skill-name> <task>",
        )
    return parts[1], parts[2].strip()


def _turn_payload(result, session) -> dict[str, Any]:
    """把 Runtime TurnResult 与最新 Session 合并为 Chat/Skill/Approval 响应。"""
    return {
        "reply": result.reply,
        "pendingApprovals": list(result.pending_approvals),
        "compactionSummary": result.compaction_summary,
        "session": _session_payload(session, include_messages=True),
    }


def _session_payload(session, include_messages: bool = False) -> dict[str, Any]:
    """生成 Session 列表摘要或包含消息的详情 payload。"""
    payload = {
        "sessionId": session.session_id,
        "title": session.title,
        "workspace": session.workspace,
        "messageCount": session.message_count,
        "archivedMessageCount": session.archived_message_count,
        "hasSummary": bool(session.summary),
        "createdAt": session.created_at,
        "updatedAt": session.updated_at,
        "skillUsage": session.skill_usage,
    }
    if include_messages:
        payload["messages"] = session.messages
        payload["summary"] = session.summary
    return payload


def _approval_payload(item, *, workspace: str) -> dict[str, Any]:
    """向前端暴露审批所需信息，但不包含内部对象引用。"""
    return {
        "approvalId": item.approval_id,
        "tool": item.tool,
        "arguments": item.arguments,
        "sessionId": item.session_id,
        "workspace": workspace,
        "status": item.status,
        "reason": item.decision_reason,
    }


def _memory_payload(item, *, include_content: bool = False) -> dict[str, Any]:
    """向前端暴露 Memory 的稳定字段，列表请求默认不携带完整正文。"""
    payload = {
        "key": item.key,
        "summary": item.summary,
    }
    if include_content:
        payload["content"] = item.content
    return payload
