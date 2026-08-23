"""交互式 CLI 适配器；所有 Agent 行为仍属于共享 Runtime。

斜杠命令由本地直接处理，不会作为普通 user message 发送给模型。"当前会话"
是这个 REPL 进程自己的状态，保存在 ``ShellState`` 里，退出即失效，不写入磁盘
也不影响同时运行的 Gateway。
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from ..approval import ApprovalError
from ..llm import LLMError
from ..runtime import ClawRuntime, TurnResult
from ..scheduler import (
    SchedulerError,
    SchedulerStore,
    fail_approval_task,
    finish_approval_task,
    parse_schedule,
    run_due_tasks,
)
from ..sessions import Session, SessionStoreError
from ..workspace import WorkspaceError


@dataclass
class ShellState:
    """一次 REPL 的可变状态：Runtime 是共享的，当前会话只属于本进程。"""

    runtime: ClawRuntime
    session_id: str

    @property
    def session(self) -> Session:
        """读取当前会话的最新快照；命令展示和继承 Workspace 时使用。"""
        return self.runtime.sessions.get(self.session_id)


CommandHandler = Callable[[ShellState, str], None]


@dataclass(frozen=True)
class CommandSpec:
    """命令处理器及其预期错误类型和用户可读标签。"""

    handler: CommandHandler
    error_label: str = "Command"
    errors: tuple[type[Exception], ...] = ()


def run_shell(runtime: ClawRuntime, session_id: str) -> int:
    """运行可中断的 REPL，并把普通文本交给 Runtime。

    ``session_id`` 由入口层决定（新建或 ``--session`` 指定），之后只有
    ``/session`` 命令能改变它。
    """
    state = ShellState(runtime=runtime, session_id=session_id)
    print("SJTUClaw started. Type /help for commands, /exit to quit.")
    _print_current_session(state)
    while True:
        try:
            user_input = input("User> ").strip()
        except EOFError:
            print("\nbye.")
            return 0
        except KeyboardInterrupt:
            print("\nInterrupted. Type /exit to quit.")
            continue

        if not user_input:
            if _handle_pending_approval_input(state, user_input):
                continue
            continue
        if user_input in {"/exit", "/quit"}:
            print("bye.")
            return 0
        if user_input.startswith("/"):
            handle_command(state, user_input)
            continue
        if _handle_pending_approval_input(state, user_input):
            continue

        try:
            _print_turn(
                state.runtime.send_message_result(user_input, state.session_id), state
            )
        except (LLMError, SessionStoreError, WorkspaceError) as exc:
            print(f"Error: {exc}", file=sys.stderr)


def handle_command(state: ShellState, command: str) -> None:
    """按第一个单词分派斜杠命令，未知命令只给出提示。"""
    name = command.split(maxsplit=1)[0]
    spec = _COMMANDS.get(name)
    if spec is None:
        print(f"Unknown command: {command}")
        return
    if not spec.errors:
        spec.handler(state, command)
        return
    try:
        spec.handler(state, command)
    except spec.errors as exc:
        print(f"{spec.error_label} error: {exc}", file=sys.stderr)


def _help(_state: ShellState, _command: str) -> None:
    """处理 ``/help``，只输出本地命令表，不调用模型。"""
    print(_HELP)


def _compact(state: ShellState, _command: str) -> None:
    """处理 ``/compact``，强制压缩当前 Session 并显示新摘要。"""
    summary = state.runtime.compact_session(state.session_id)
    print(f"[system] summary:\n{summary}" if summary else "Nothing to compact.")


def _session(state: ShellState, command: str) -> None:
    """处理 Session 的 show/list/new/switch/rename/delete 子命令。

    这里只解析命令文本并调用 Runtime/SessionStore；预期错误由
    ``handle_command`` 根据 CommandSpec 统一捕获，正常分支保持直线结构。
    切换只改 ``state.session_id``，不写任何共享状态。
    """
    parts = command.split(maxsplit=3)
    action = parts[1] if len(parts) >= 2 else "show"
    if action == "show":
        _print_current_session(state)
    elif action == "list":
        _list_sessions(state)
    elif action == "new":
        # 新会话延续当前会话的 Workspace，但这是显式传值而非隐式全局默认。
        session = state.runtime.create_session(
            parts[2] if len(parts) >= 3 else None,
            workspace=Path(state.session.workspace),
        )
        state.session_id = session.session_id
        print(f"Created and switched to session: {session.session_id}")
    elif action == "switch":
        _require(parts, 3, "/session switch <sessionId>")
        # get() 会在 id 不存在时抛 SessionNotFoundError，避免切到一个死 id。
        state.session_id = state.runtime.sessions.get(parts[2]).session_id
        _print_current_session(state)
    elif action == "rename":
        _require(parts, 4, "/session rename <sessionId> <title>")
        session = state.runtime.sessions.rename(parts[2], parts[3])
        print(f"Renamed {session.session_id}: {session.title}")
    elif action == "delete":
        _require(parts, 3, "/session delete <sessionId>")
        if parts[2] == state.session_id:
            raise ValueError(
                "Switch to another session before deleting the one you are using."
            )
        state.runtime.delete_session(parts[2])
        print(f"Deleted session: {parts[2]}")
    else:
        print(f"Unknown session command: {action}")


def _list_sessions(state: ShellState) -> None:
    """为 ``/session list`` 格式化所有会话，并用星号标记本进程当前项。"""
    for session in state.runtime.sessions.list():
        marker = "*" if session.session_id == state.session_id else " "
        print(
            f"{marker} {session.session_id:<18} {session.title:<24} "
            f"messages={session.message_count:<3} workspace={session.workspace} "
            f"updated={session.updated_at}"
        )


def _memory(state: ShellState, command: str) -> None:
    """处理长期 Memory 的 list/show/add/set/delete。

    add/set 最终调用 ``runtime.save_memory`` 生成摘要并写盘；读取和删除直接
    使用 MemoryLoader。模型本身不能通过 Tool 进入这些写操作。
    """
    parts = command.split(maxsplit=3)
    action = parts[1] if len(parts) >= 2 else "list"
    if action == "list":
        print(state.runtime.memory_loader.catalog())
    elif action == "show":
        _require(parts, 3, "/memory show <key>")
        print(state.runtime.memory_loader.content(parts[2]))
    elif action in {"set", "add"}:
        key, content = _memory_value(parts, action)
        saved = state.runtime.save_memory(key, content)
        print(f"Saved memory: {saved.key}\nSummary: {saved.summary}")
    elif action == "delete":
        _require(parts, 3, "/memory delete <key>")
        state.runtime.memory_loader.delete(parts[2])
        print(f"Deleted memory: {parts[2]}")
    else:
        print(f"Unknown memory command: {action}")


def _memory_value(parts: list[str], action: str) -> tuple[str, str]:
    """校验 Memory 写命令并返回 key/content；add 自动生成随机 key。"""
    if action == "add":
        _require(parts, 3, "/memory add <content>")
        return f"memory-{uuid4().hex[:8]}", " ".join(parts[2:])
    _require(parts, 4, "/memory set <key> <content>")
    return parts[2], parts[3]


def _task(state: ShellState, command: str) -> None:
    """处理任务 list/add/cancel/history/run-due。

    CLI 不启动后台 Worker，因此 ``run-due`` 是命令行模式手动触发到期任务的
    唯一入口；持续调度只在 Gateway lifespan 中运行。
    """
    store = SchedulerStore(state.runtime.paths.tasks_path)
    parts = command.split(maxsplit=2)
    action = parts[1] if len(parts) >= 2 else "list"
    if action == "list":
        _list_tasks(store)
    elif action == "add":
        _add_task(state, store, parts)
    elif action == "cancel":
        _require(parts, 3, "/task cancel <taskId>")
        print(f"Cancelled task: {store.cancel(parts[2]).task_id}")
    elif action == "history":
        _require(parts, 3, "/task history <taskId>")
        history = store.display(store.get(parts[2]))["history"]
        lines = [
            f"{run['startedAt']} {run['status']} result={run['result']}"
            for run in history
        ]
        print("\n".join(lines) or "(no runs yet)")
    elif action == "run-due":
        results = run_due_tasks(state.runtime, store)
        lines = [f"{task_id}: ok={ok} result={result}" for task_id, ok, result in results]
        print("\n".join(lines) or "(no due tasks)")
    else:
        print(f"Unknown task command: {action}")


def _list_tasks(store: SchedulerStore) -> None:
    """为 ``/task list`` 显示状态、类型、下次时间、Session 和任务正文。"""
    tasks = store.list()
    for task in tasks:
        # 用展示状态而不是磁盘状态，正在执行的任务才会显示 running。
        status = "running" if store.is_running(task.task_id) else task.status
        print(
            f"{task.task_id:<14} {status:<18} {task.kind:<8} "
            f"next={task.next_run_at} session={task.session_id} content={task.content}"
        )
    if not tasks:
        print("(no scheduled tasks)")


def _add_task(state: ShellState, store: SchedulerStore, parts: list[str]) -> None:
    """解析 ``/task add <schedule> | <content>`` 并绑定当前 Session。"""
    if len(parts) < 3 or " | " not in parts[2]:
        raise ValueError("Usage: /task add <time> | <content>")
    schedule, content = parts[2].split(" | ", 1)
    kind, value = parse_schedule(schedule)
    session_id = state.session_id
    task = (
        store.create_periodic(content, session_id, int(value))
        if kind == "periodic"
        else store.create_once(content, session_id, value)
    )
    print(f"Created task: {task.task_id}")


def _skill(state: ShellState, command: str) -> None:
    """处理 Skill list/show/usage 或 ``/skill <name> <task>`` 显式执行。

    显式执行代表用户已经选择 Skill，所以不再创建 load_skill Approval；任务
    仍通过 Runtime 的同一 AgentLoop 和 Tool 安全策略运行。
    """
    parts = command.split(maxsplit=2)
    action = parts[1] if len(parts) >= 2 else "list"
    if action == "list":
        print(state.runtime.skill_loader.descriptions())
    elif action == "show":
        _require(parts, 3, "/skill show <name>")
        state.runtime.skill_loader.reload()
        skill = state.runtime.skill_loader.skills.get(parts[2])
        print(
            f"{skill.name}: {skill.description}\n{skill.path}"
            if skill
            else f"Unknown skill: {parts[2]}"
        )
    elif action == "usage":
        _print_skill_usage(state)
    else:
        _require(parts, 3, "/skill <name> <task>")
        _print_turn(
            state.runtime.send_skill_message(action, parts[2], state.session_id), state
        )


def _print_skill_usage(state: ShellState) -> None:
    """显示当前 Session 已完成 Skill 的来源、原因、输出和任务记录。"""
    usage = state.session.skill_usage
    for item in usage:
        print(
            f"{item.get('usedAt')} {item.get('skill')} source={item.get('source')} "
            f"reason={item.get('reason')} output={item.get('outputPath')} "
            f"task={item.get('task')}"
        )
    if not usage:
        print("(no skill usage)")


def _workspace(state: ShellState, command: str) -> None:
    """查看或修改当前 Session 自己绑定的 Workspace。"""
    parts = command.split(maxsplit=2)
    action = parts[1] if len(parts) >= 2 else "show"
    if action == "show":
        print(state.runtime.workspace_for(state.session_id))
    elif action == "set":
        _require(parts, 3, "/workspace set <path>")
        target = state.runtime.set_workspace(Path(parts[2]), state.session_id)
        print(f"Workspace set: {target}")
    else:
        print(f"Unknown workspace command: {action}")


def _approval(state: ShellState, command: str) -> None:
    """处理 Approval list/approve/deny，并同步可能关联的 Scheduler run。

    此函数保留专用异常边界，因为失败时除打印错误外，还必须调用
    ``fail_approval_task`` 收束等待中的定时任务记录。
    """
    store = SchedulerStore(state.runtime.paths.tasks_path)
    parts = command.split(maxsplit=3)
    action = parts[1] if len(parts) >= 2 else "list"
    request = None
    try:
        if action == "list":
            _list_approvals(state)
        elif action in {"approve", "deny"}:
            _require(parts, 3, f"/approval {action} <id>")
            request = state.runtime.approvals.get(parts[2])
            result = (
                state.runtime.approve(parts[2])
                if action == "approve"
                else state.runtime.deny(parts[2], parts[3] if len(parts) >= 4 else "")
            )
            finish_approval_task(store, request.task_id, result)
            _print_turn(result, state)
        else:
            print(f"Unknown approval command: {action}")
    except (ApprovalError, LLMError, SchedulerError, ValueError) as exc:
        fail_approval_task(store, request.task_id if request else "", exc)
        print(f"Approval error: {exc}", file=sys.stderr)


def _handle_pending_approval_input(state: ShellState, user_input: str) -> bool:
    """把一句普通的是/否回答翻译成对当前审批的决定。

    当前 Session 有待审批时返回 True，此时输入不会作为新的 user message 发给
    模型；无法判断意图时只重新显示审批提示。
    """
    pending = state.runtime.approvals.pending_for_session(state.session_id)
    if not pending:
        return False
    decision = _approval_decision_from_text(user_input)
    if decision is None:
        _print_next_approval(state)
        return True
    action = "approve" if decision else "deny"
    _approval(state, f"/approval {action} {pending[0].approval_id}")
    return True


def _approval_decision_from_text(text: str) -> bool | None:
    """识别中英文的同意/拒绝说法；无法判断时返回 None 交给调用方重新提示。"""
    normalized = text.strip().lower()
    if not normalized:
        return True
    if normalized in {"y", "yes", "approve", "ok", "同意", "批准", "可以", "是"}:
        return True
    if normalized in {
        "n",
        "no",
        "deny",
        "reject",
        "cancel",
        "取消",
        "拒绝",
        "不同意",
        "不用",
        "不用了",
        "算了",
    }:
        return False
    if any(
        phrase in normalized
        for phrase in ("不用执行", "不要执行", "别执行", "不执行", "算了")
    ):
        return False
    return None


def _print_next_approval(state: ShellState) -> None:
    """把下一个待审批请求显示为一个简单的命令行选择提示。"""
    pending = state.runtime.approvals.pending_for_session(state.session_id)
    if not pending:
        return
    approval = pending[0]
    turn = state.runtime.approvals.pending_turn(approval.turn_id)
    workspace = state.runtime.workspace_for(approval.session_id)
    total = len(pending)
    print(
        f"Approval {1 if total == 1 else f'1/{total}'}: "
        f"{approval.tool} ({approval.approval_id})"
    )
    if turn.user_task:
        print(f"Requested by: {turn.user_task}")
    print(f"Workspace: {workspace}")
    print("Arguments:")
    print(_format_approval_arguments(approval.arguments))
    print("Choose:")
    print("  [Enter/y] Approve")
    print("  [n] Deny")


def _format_approval_arguments(arguments: dict) -> str:
    text = json.dumps(arguments, ensure_ascii=False, indent=2)
    if len(text) > 1200:
        text = f"{text[:1197]}..."
    return text


def _list_approvals(state: ShellState) -> None:
    """显示 active Approval 的状态、Tool、Session、Workspace 和参数。"""
    approvals = state.runtime.approvals.list_active()
    for approval in approvals:
        workspace = state.runtime.workspace_for(approval.session_id)
        print(
            f"{approval.approval_id:<22} status={approval.status:<10} tool={approval.tool} "
            f"session={approval.session_id} workspace={workspace} "
            f"args={approval.arguments}"
        )
    if not approvals:
        print("(no active approvals)")


def _print_turn(result: TurnResult, state: ShellState | None = None) -> None:
    """统一打印 Compaction 通知和 assistant 回复。"""
    if result.compaction_summary:
        print("[system] conversation history compacted.")
    print(f"Assistant> {result.reply}")
    if state is not None and result.waiting_approval:
        _print_next_approval(state)


def _print_current_session(state: ShellState) -> None:
    """显示当前 Session 的 id、标题和活动消息数。"""
    session = state.session
    print(
        f"Current session: {session.session_id} "
        f"({session.title}, messages={session.message_count}, "
        f"workspace={session.workspace})"
    )


def _require(parts: list[str], count: int, usage: str) -> None:
    """子命令参数不足时抛 ValueError，由统一命令边界打印 usage。"""
    if len(parts) < count:
        raise ValueError(f"Usage: {usage}")


_COMMANDS: dict[str, CommandSpec] = {
    "/help": CommandSpec(_help),
    "/compact": CommandSpec(
        _compact, "Compaction", (LLMError, SessionStoreError)
    ),
    "/session": CommandSpec(
        _session, "Session", (SessionStoreError, ValueError)
    ),
    "/memory": CommandSpec(
        _memory, "Memory", (KeyError, LLMError, ValueError)
    ),
    "/task": CommandSpec(
        _task, "Task", (SchedulerError, SessionStoreError, ValueError)
    ),
    "/skill": CommandSpec(
        _skill, "Skill", (KeyError, LLMError, SessionStoreError, ValueError)
    ),
    "/workspace": CommandSpec(
        _workspace, "Workspace", (WorkspaceError, ValueError)
    ),
    # Approval 失败还需更新其 Scheduler run，因此保留处理器内部的专用边界。
    "/approval": CommandSpec(_approval),
}


_HELP = """Commands:
  /exit, /help, /compact
  /session list|new|switch|rename|delete|show
  /memory add|list|show|set|delete
  /task list|add|cancel|history|run-due
  /skill list|show|usage|<name> <task>
  /workspace show|set
  /approval list|approve|deny
"""
