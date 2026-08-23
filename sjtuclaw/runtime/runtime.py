"""SJTUClaw 的统一 Agent Runtime。

CLI、Gateway、Scheduler、Skill 和 Approval 都进入本模块。这里负责业务
编排，但把消息协议循环交给 AgentLoop、审批迁移交给 ApprovalFlow、具体能力
交给 ToolRegistry。Approval 决策后会恢复同一个逻辑 turn。
"""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from ..approval import (
    ApprovalRegistry,
    ApprovalRequest,
    PendingCall,
    PendingTurn,
)
from ..attachments import AttachmentStore
from ..config import PROJECT_ROOT
from ..context import (
    ContextBuilder,
    StableContextLoader,
    compact_messages_with_llm,
    should_compact,
)
from ..llm import LLMClient, LLMToolCall, Message
from ..memory import Memory, MemoryLoader
from ..paths import RuntimePaths
from ..sessions import Session, SessionStore
from ..shell import SessionShellPool
from ..skills import SkillLoader
from ..tools import ToolRegistry, ToolResult, build_default_tools
from ..workspace import DownloadStore, WorkspaceError
from .agent_loop import AgentLoop, approval_pending_reply
from .approval_flow import ApprovalFlow
from .models import RuntimeConfig, SkillInvocation, ToolExecution, TurnResult
from .trace import TraceRecorder


class ClawRuntime:
    """项目的统一业务门面，持有所有 Store、服务和运行期资源。"""

    def __init__(
        self,
        llm: LLMClient | None = None,
        *,
        paths: RuntimePaths | None = None,
        sessions_dir: Path | None = None,
        workspace: Path | None = None,
        skills_dir: Path | None = None,
        memory_dir: Path | None = None,
        system_prompt_path: Path | None = None,
        soul_prompt_path: Path | None = None,
        context_builder: ContextBuilder | None = None,
        tools: ToolRegistry | None = None,
        trace: TraceRecorder | None = None,
        config: RuntimeConfig | None = None,
    ) -> None:
        """装配一次完整的 Agent 运行环境。

        调用时机：``main.py``、Gateway 测试或其他入口在进程启动时创建一次。
        这里把 Session、Memory、Skill、Workspace、Tool、AgentLoop 与
        ApprovalFlow 连接起来，并通过回调让后两者不依赖整个 Runtime。
        ``paths`` 和各目录参数主要用于测试把持久化状态隔离到临时目录。
        ``workspace`` 只决定新建 Session 的默认目录，不会改动任何已有 Session。
        """
        self.paths = paths or RuntimePaths()
        self.llm = llm or LLMClient()
        self.default_workspace = (workspace or PROJECT_ROOT).expanduser().resolve()
        self.default_workspace.mkdir(parents=True, exist_ok=True)
        self.sessions = SessionStore(
            sessions_dir or self.paths.sessions_dir,
            default_workspace=self.default_workspace,
        )
        self.skill_loader = SkillLoader(skills_dir or self.paths.skills_dir)
        self.memory_loader = MemoryLoader(memory_dir or self.paths.memory_dir)
        self.download_store = DownloadStore()
        self.attachment_store = AttachmentStore(self.paths.attachments_root)
        # 未完成的审批属于当前进程中的 active turn，不写入持久化文件。
        self.approvals = ApprovalRegistry()
        # ContextVar 让 Tool handler 能取得当前 Session，又不会串扰并发上下文。
        self._active_session_id: ContextVar[str] = ContextVar(
            "sjtuclaw_active_session_id", default=""
        )
        self._shell_pools: dict[str, SessionShellPool] = {}
        self._tool_registries: dict[str, ToolRegistry] = {}
        self._custom_tools = tools
        tool_docs = (
            tools or self._tools_for_workspace(self.default_workspace)
        ).docs()
        # System Prompt 和 Soul 在启动时形成稳定快照，不在每轮重复读磁盘。
        stable_context = StableContextLoader(
            system_prompt_path=system_prompt_path
            or (self.paths.prompts_dir / "system.md"),
            soul_prompt_path=soul_prompt_path or (self.paths.prompts_dir / "soul.md"),
        ).load()
        self.context_builder = context_builder or ContextBuilder(
            system_prompt=stable_context.system_prompt,
            soul_prompt=stable_context.soul_prompt,
            tool_docs=tool_docs,
        )
        self.trace = trace or TraceRecorder()
        self.config = config or RuntimeConfig()
        self.agent_loop = AgentLoop(
            llm=self.llm,
            sessions=self.sessions,
            tools=self._tools_for_session,
            execute_tool=self._execute_tool,
            stage_pending_turn=self._stage_pending_turn,
            trace=self.trace,
            max_tool_calls_per_batch=self.config.max_tool_calls_per_batch,
        )
        self.approval_flow = ApprovalFlow(
            approvals=self.approvals,
            sessions=self.sessions,
            trace=self.trace,
            execute=self._execute_approved_tool,
            resume=self._resume_after_approval,
            record_skill=self._record_skill_usage,
        )

    def save_trace(self, path: Path) -> None:
        """把当前进程内 Trace 事件导出为 JSONL。"""
        self.trace.save_jsonl(path)

    def close(self) -> None:
        """释放长生命周期的运行时资源，例如持久化的 shell"""

        for pool in self._shell_pools.values():
            pool.close()
        self.approvals.clear()

    def delete_session(self, session_id: str) -> None:
        """删除会话并释放其拥有的任何持久化 shell"""

        self.sessions.delete(session_id)
        self.approvals.discard_session(session_id)
        for pool in self._shell_pools.values():
            pool.close_session(session_id)

    def create_session(
        self, title: str | None = None, *, workspace: Path | None = None
    ) -> Session:
        """创建 Session；``workspace`` 省略时使用 Runtime 的默认目录。

        想让新会话延续某个已有会话的目录时，由调用方显式把那个路径传进来。
        """
        return self.sessions.create(title, workspace=workspace)

    def workspace_for(self, session_id: str) -> Path:
        """返回指定 Session 自己持有的 Workspace。"""
        return self._workspace_for_session(self.sessions.get(session_id))

    def tools_for(self, session_id: str) -> ToolRegistry:
        """返回指定 Session 的 Workspace 所绑定的工具集合。"""
        return self._tools_for_session(session_id)

    def set_workspace(self, path: Path, session_id: str) -> Path:
        """只修改目标 Session 的 Workspace，并关闭该 Session 的旧 Shell。"""
        session = self.sessions.get(session_id)
        if self.approvals.pending_for_session(session.session_id):
            raise WorkspaceError(
                "Resolve pending approvals before changing this session's workspace."
            )
        root = path.expanduser().resolve()
        if not root.is_dir():
            raise WorkspaceError(f"Workspace directory does not exist: {root}")
        for pool in self._shell_pools.values():
            pool.close_session(session.session_id)
        self.sessions.set_workspace(session.session_id, root)
        return root

    def approve(self, approval_id: str) -> TurnResult:
        """批准请求，并在同 turn 全部请求完成后继续 Agent。"""
        return self._decide_approval(approval_id, approved=True)

    def deny(self, approval_id: str, reason: str = "") -> TurnResult:
        """拒绝请求；原因会作为工具执行结果反馈给模型。"""
        return self._decide_approval(
            approval_id, approved=False, reason=reason or "Denied by user."
        )

    def _decide_approval(
        self, approval_id: str, *, approved: bool, reason: str = ""
    ) -> TurnResult:
        """执行完整审批状态迁移，并按结果恢复 Agent。"""
        request = self.approvals.get(approval_id)
        return self.approval_flow.decide(
            request, approved=approved, reason=reason
        )

    def _execute_approved_tool(self, request: ApprovalRequest) -> ToolResult:
        """在请求所属 Session 的当前 Workspace 中执行已批准 Tool。"""
        session = self.sessions.get(request.session_id)
        tools = self._tools_for_workspace(self._workspace_for_session(session))
        token = self._active_session_id.set(request.session_id)
        try:
            return tools.run(request.tool, request.arguments)
        finally:
            self._active_session_id.reset(token)

    def _resume_after_approval(
        self, turn: PendingTurn, invocation: SkillInvocation | None
    ) -> TurnResult:
        """重建上下文，从已写入工具执行结果的位置继续原 AgentLoop。"""
        session = self.sessions.get(turn.session_id)
        messages = self._messages_for_session(session, invocation)
        return self.agent_loop.run(
            messages,
            session.session_id,
            turn_id=turn.turn_id,
            user_task=turn.user_task,
            origin_task_id=turn.task_id,
            skill_invocation=invocation,
        )
    #主函数
    def send_message_result(
        self,
        user_input: str,
        session_id: str,
        *,
        origin_task_id: str = "",
        skill_invocation: SkillInvocation | None = None,
    ) -> TurnResult:
        """执行普通用户回合，并返回审批与压缩信息。"""

        # 1. 读取当前 Session。
        session = self.sessions.get(session_id)
        # 2. 检查该 Session 是否有尚未处理的审批；有审批时不能插入新的用户消息。
        pending = self.approvals.pending_for_session(session.session_id)
        if pending:
            pairs = [(item.tool, item.approval_id) for item in pending]
            return TurnResult(
                reply=approval_pending_reply(pairs),
                pending_approvals=tuple(item.approval_id for item in pending),
                task_id=origin_task_id,
            )
        # 3. 判断是否需要压缩历史消息。
        session, compaction_summary = self._compact_session_if_needed(session)
        user_message: Message = {"role": "user", "content": user_input}
        # 4. 把用户消息写入 Session；先持久化，保证 LLM 调用失败时请求仍然可追踪。
        session = self.sessions.append_messages(session.session_id, [user_message])
        # 5. ContextBuilder 从更新后的 Session 构造完整模型输入。
        messages = self._messages_for_session(session, skill_invocation)
        # 6. AgentLoop 执行本轮 LLM 调用和工具调用，返回最终结果。
        result = self.agent_loop.run(
            messages,
            session.session_id,
            turn_id=f"turn_{uuid4().hex[:12]}",
            user_task=user_input,
            origin_task_id=origin_task_id,
            skill_invocation=skill_invocation,
        )
        return TurnResult(
            reply=result.reply,
            pending_approvals=result.pending_approvals,
            compaction_summary=compaction_summary,
            task_id=origin_task_id,
        )

    def send_skill_message(
        self, name: str, task: str, session_id: str
    ) -> TurnResult:
        """显式选择 Skill，并把用户任务交给共享的消息发送路径。"""
        task = task.strip()
        if not task:
            raise ValueError("Skill task is empty.")
        self.skill_loader.reload()
        skill = self.skill_loader.skills.get(name)
        if skill is None:
            raise KeyError(f"Unknown skill: {name}")
        invocation = SkillInvocation(name=name, source="explicit")
        result = self.send_message_result(
            task,
            session_id,
            skill_invocation=invocation,
        )
        if not result.waiting_approval:
            self._record_skill_usage(session_id, invocation, task, result.reply)
        return result

    def send_message(self, user_input: str, session_id: str) -> str:
        """兼容只需要文本的旧调用方，内部仍执行完整 ``send_message_result``。

        CLI、Gateway 和 Scheduler 应优先使用结构化版本，以免丢失 pending
        approvals、Compaction 摘要和 task id。
        """
        return self.send_message_result(user_input, session_id).reply

    def compact_session(self, session_id: str) -> str:
        """忽略自动阈值，手动压缩指定 Session。"""
        session = self.sessions.get(session_id)
        _session, summary = self._compact_session_if_needed(session, force=True)
        return summary

    def save_memory(self, key: str, content: str) -> Memory:
        """由用户命令写长期 Memory，并先生成可检索的短摘要。"""

        key = key.strip()
        content = content.strip()
        if not key:
            raise ValueError("Memory key must not be empty.")
        if not content:
            raise ValueError("Memory content must not be empty.")

        summary = self.llm.complete(
            [
                {
                    "role": "system",
                    "content": (
                        "Summarize one long-term memory for a lightweight agent memory "
                        "catalog. Return exactly one concise sentence. Preserve the key "
                        "fact or preference, do not add new information, and do not use "
                        "Markdown."
                    ),
                },
                {
                    "role": "user",
                    "content": f"Memory key: {key}\nMemory content:\n{content}",
                },
            ]
        ).strip()
        memory = self.memory_loader.save(key, content, summary=summary)
        self.trace.add(0, "memory_write", key=memory.key, summary=memory.summary)
        return memory

    def _messages_for_session(
        self,
        session: Session,
        skill_invocation: SkillInvocation | None = None,
    ) -> list[Message]:
        """读取动态资源目录，并构造本轮完整模型输入。"""
        workspace = self._workspace_for_session(session)
        return self.context_builder.build(
            session.messages,
            summary=session.summary,
            skill_docs=self.skill_loader.descriptions(),
            selected_skill=self._selected_skill_prompt(skill_invocation),
            memory_catalog=self.memory_loader.catalog(),
            attachment_docs=self.attachment_store.descriptions(session.session_id),
            workspace_path=str(workspace),
        )

    def _selected_skill_prompt(
        self, invocation: SkillInvocation | None
    ) -> str:
        """加载当前 turn 选中的完整 Skill，作为临时 system context。"""
        if invocation is None:
            return ""
        self.skill_loader.reload()
        skill = self.skill_loader.skills.get(invocation.name)
        if skill is None:
            raise KeyError(f"Unknown skill: {invocation.name}")
        reason = f"\nreason: {invocation.reason}" if invocation.reason else ""
        return (
            f'<selected_skill name="{skill.name}" source="{invocation.source}">\n'
            f"description: {skill.description}{reason}\n"
            f"instructions:\n{self.skill_loader.content(skill.name)}\n"
            "</selected_skill>"
        )

    def _execute_tool(
        self,
        step: int,
        call: LLMToolCall,
        session_id: str,
        turn_id: str,
        user_task: str,
        origin_task_id: str,
        skill_invocation: SkillInvocation | None,
    ) -> ToolExecution:
        """执行安全 Tool，或为高风险 Tool 创建 Approval。"""
        session = self.sessions.get(session_id)
        workspace = self._workspace_for_session(session)
        tools = self._tools_for_workspace(workspace)
        tool = tools.get(call.name)
        if tool is not None and tool.requires_approval:
            # 这里只创建进程内 id；完整调用稍后随 PendingTurn 一次登记。
            approval_id = f"approval_{uuid4().hex[:10]}"
            self.trace.add(
                step,
                "approval_created",
                approval_id=approval_id,
                tool=call.name,
                arguments=call.arguments,
            )
            return ToolExecution(
                call.call_id,
                call.name,
                approval_id=approval_id,
                arguments=dict(call.arguments),
            )

        # READ_ONLY/DOWNLOAD Tool 可立即执行；ContextVar 绑定本次 Session。
        token = self._active_session_id.set(session_id)
        try:
            result = tools.run(call.name, call.arguments)
        finally:
            self._active_session_id.reset(token)
        self.trace.add(
            step,
            "tool_call",
            name=call.name,
            arguments=call.arguments,
            result=result.to_dict(),
        )
        if call.name == "read_memory":
            self.trace.add(step, "memory_retrieve", key=call.arguments.get("key"))
        return ToolExecution(
            call.call_id,
            call.name,
            result=result,
            arguments=dict(call.arguments),
        )

    def _stage_pending_turn(
        self,
        assistant: Message,
        executions: list[ToolExecution],
        session_id: str,
        turn_id: str,
        user_task: str,
        origin_task_id: str,
        skill_invocation: SkillInvocation | None,
    ) -> None:
        """把尚未闭合的 assistant/tool 批次暂存在当前 Runtime 内存。"""

        calls = tuple(
            PendingCall(
                call_id=execution.call_id,
                name=execution.name,
                result=execution.result,
                approval_id=execution.approval_id,
                arguments=dict(execution.arguments),
                status="pending" if execution.approval_id else "",
            )
            for execution in executions
        )

        invocation = skill_invocation
        if invocation is None:
            load_skill = next(
                (
                    call
                    for call in calls
                    if call.name == "load_skill" and call.approval_id
                ),
                None,
            )
            if load_skill is not None:
                invocation = SkillInvocation(
                    name=str(load_skill.arguments.get("name", "")),
                    source="auto",
                    reason=str(load_skill.arguments.get("reason", "")),
                )

        self.approvals.stage_turn(
            PendingTurn(
                turn_id=turn_id,
                session_id=session_id,
                user_task=user_task,
                task_id=origin_task_id,
                assistant_message=assistant,
                calls=calls,
                skill_name=invocation.name if invocation else "",
                skill_source=invocation.source if invocation else "",
                skill_reason=invocation.reason if invocation else "",
            )
        )

    def _workspace_for_session(self, session: Session) -> Path:
        """解析并校验 Session 自己持有的 Workspace，目录不存在时明确报错。"""
        workspace = Path(session.workspace).expanduser().resolve()
        if not workspace.is_dir():
            raise WorkspaceError(
                f"Workspace does not exist for session {session.session_id}: {workspace}"
            )
        return workspace

    def _tools_for_session(self, session_id: str) -> ToolRegistry:
        """返回绑定到目标 Session Workspace 的 ToolRegistry。"""
        return self._tools_for_workspace(self.workspace_for(session_id))

    def _workspace_context(self, workspace: Path):
        """把路径包装成带逃逸和敏感文件检查的 Tool Workspace。

        仅由 ``_shell_pool_for`` 创建 ShellPool 时使用。Shell 与文件 Tool
        必须共享相同的 Workspace 解析规则，不能直接使用裸 ``Path``。
        """
        from ..tools import Workspace

        return Workspace(workspace)

    def _shell_pool_for(self, workspace: Path) -> SessionShellPool:
        """按规范化 Workspace 复用 SessionShellPool。"""
        key = str(workspace.resolve())
        pool = self._shell_pools.get(key)
        if pool is None:
            pool = SessionShellPool(
                self._workspace_context(workspace), self._active_session_id.get
            )
            self._shell_pools[key] = pool
        return pool

    def _tools_for_workspace(self, workspace: Path) -> ToolRegistry:
        """构造绑定路径与当前 Session provider 的默认 Tool 集合。"""
        if self._custom_tools is not None:
            return self._custom_tools
        key = str(workspace.resolve())
        registry = self._tool_registries.get(key)
        if registry is not None:
            return registry
        registry = build_default_tools(
            Path(key),
            skill_loader=self.skill_loader,
            memory_loader=self.memory_loader,
            shell_manager=self._shell_pool_for(Path(key)),
            download_store=self.download_store,
            session_id_provider=self._active_session_id.get,
            attachments_root=self.paths.attachments_root,
        )
        self._tool_registries[key] = registry
        return registry

    def _compact_session_if_needed(
        self, session: Session, *, force: bool = False
    ) -> tuple[Session, str]:
        """在模型调用前压缩过长活动历史并更新 Session。

        ``send_message_result`` 每个新 turn 调用一次；CLI ``/compact`` 会以
        ``force=True`` 调用。摘要生成失败时保留原 Session，只写失败 Trace；
        成功时才把真正参与摘要的消息移入 ``archived_messages``。
        """
        config = self.config.compaction
        if force:
            config = replace(config, max_active_messages=0, max_active_chars=0)
        if not should_compact(session.messages, config):
            return session, ""
        try:
            summary, recent, archived = compact_messages_with_llm(
                session.messages,
                session.summary,
                config,
                self.llm.complete,
            )
        except Exception as exc:
            self.trace.add(0, "compaction_failed", error=str(exc))
            return session, ""
        if not archived:
            return session, ""
        session.summary = summary
        session.archived_messages.extend(archived)
        session.messages = recent
        session.touch()
        self.sessions.save(session)
        self.trace.add(
            0,
            "context_compacted",
            archived=len(archived),
            kept_recent=len(recent),
            summary=summary,
        )
        return session, summary

    def _record_skill_usage(
        self,
        session_id: str,
        invocation: SkillInvocation,
        task: str,
        final_result: str,
        *tool_results: ToolResult,
    ) -> None:
        """在 Skill turn 完整结束后写入 Session 的使用记录。

        显式 Skill 由 ``send_skill_message`` 调用；自动 Skill 则由
        ``ApprovalFlow`` 在 load_skill 获批且续跑完成后通过回调调用。
        ToolResult 中若包含输出路径，会一并记录供前端展示。
        """
        output_path = next(
            (result.output_path for result in tool_results if result.output_path),
            "",
        )
        self.sessions.record_skill_usage(
            session_id,
            skill=invocation.name,
            task=task,
            source=invocation.source,
            reason=invocation.reason,
            result=final_result,
            output_path=output_path,
        )

 
