"""收集 Approval 决定，并在同批决定完整后提交暂停 turn。"""

from __future__ import annotations

from collections.abc import Callable

from ..approval import (
    ApprovalError,
    ApprovalRegistry,
    ApprovalRequest,
    PendingCall,
    PendingTurn,
)
from ..sessions import SessionStore
from ..tools import ToolResult
from .agent_loop import approval_pending_reply
from .models import SkillInvocation, TurnResult
from .trace import TraceRecorder


ExecuteApproved = Callable[[ApprovalRequest], ToolResult]
ResumeTurn = Callable[[PendingTurn, SkillInvocation | None], TurnResult]
RecordSkill = Callable[[str, SkillInvocation, str, str, ToolResult], None]


class ApprovalFlow:
    """编排用户决定、完整 Tool 批次写回和 Agent 回合恢复。"""

    def __init__(
        self,
        *,
        approvals: ApprovalRegistry,
        sessions: SessionStore,
        trace: TraceRecorder,
        execute: ExecuteApproved,
        resume: ResumeTurn,
        record_skill: RecordSkill,
    ) -> None:
        """注入进程内审批表，以及 Runtime 的执行、恢复和 Skill 记录回调。"""

        self.approvals = approvals
        self.sessions = sessions
        self.trace = trace
        self.execute = execute
        self.resume = resume
        self.record_skill = record_skill

    def decide(
        self, request: ApprovalRequest, *, approved: bool, reason: str
    ) -> TurnResult:
        """记录一个决定；同 turn 全部决定完成后统一执行并恢复 Agent。"""

        # Registry 在锁内重新定位请求并校验 pending，调用方的快照不参与迁移。
        request = self.approvals.record_decision(
            request.approval_id,
            approved=approved,
            reason=reason,
        )

        # 只收集决定，不提前执行同批中的某一个工具。
        pending = self.approvals.pending_for_turn(request.turn_id)
        if pending:
            pairs = [(item.tool, item.approval_id) for item in pending]
            return TurnResult(
                reply=approval_pending_reply(pairs),
                pending_approvals=tuple(item.approval_id for item in pending),
                task_id=request.task_id,
            )

        turn = self.approvals.pending_turn(request.turn_id)
        calls, approval_results = self._resolve_turn(turn)
        completed_batch = [
            turn.assistant_message,
            *[call.message() for call in calls],
        ]
        self.sessions.append_messages(turn.session_id, completed_batch)
        self.approvals.complete_turn(turn.turn_id)

        invocation = _skill_invocation(turn, approval_results)
        result = self.resume(turn, invocation)
        if invocation and not result.waiting_approval:
            self.record_skill(
                turn.session_id,
                invocation,
                turn.user_task,
                result.reply,
                _skill_result(approval_results),
            )
        return result

    def _resolve_turn(
        self, turn: PendingTurn
    ) -> tuple[tuple[PendingCall, ...], list[tuple[ApprovalRequest, ToolResult]]]:
        """按模型原始顺序执行批准项，并为拒绝项生成失败结果。"""

        resolved: list[PendingCall] = []
        approval_results: list[tuple[ApprovalRequest, ToolResult]] = []
        for call in turn.calls:
            if call.result is not None:
                resolved.append(call)
                continue
            if not call.approval_id:
                raise ApprovalError(f"Pending call has no approval: {call.call_id}")
            request = call.approval_request(turn)
            result = self._resolve_request(request)
            approval_results.append((request, result))
            resolved.append(
                PendingCall(
                    call_id=call.call_id,
                    name=call.name,
                    result=result,
                    approval_id=call.approval_id,
                )
            )
        return tuple(resolved), approval_results

    def _resolve_request(self, request: ApprovalRequest) -> ToolResult:
        """把已经记录的 approved/denied 决定转换为真正的 ToolResult。"""

        if request.status == "approved":
            result = self.execute(request)
            resolved = ToolResult(
                ok=result.ok,
                data={
                    **result.data,
                    "approval_id": request.approval_id,
                    "approval_status": "approved",
                },
                error=result.error,
            )
            self.trace.add(
                0,
                "approval_approved",
                approval_id=request.approval_id,
                tool=request.tool,
                result=resolved.to_dict(),
            )
            return resolved

        if request.status == "denied":
            reason = request.decision_reason or "Denied by user."
            resolved = ToolResult.failure(
                reason,
                approval_id=request.approval_id,
                approval_status="denied",
            )
            self.trace.add(
                0,
                "approval_denied",
                approval_id=request.approval_id,
                tool=request.tool,
                reason=reason,
            )
            return resolved

        raise ApprovalError(
            f"Approval is unresolved: {request.approval_id} ({request.status})"
        )


def _skill_invocation(
    turn: PendingTurn,
    approval_results: list[tuple[ApprovalRequest, ToolResult]],
) -> SkillInvocation | None:
    """恢复 Skill 上下文；被拒绝的自动 load_skill 不能视为已加载。"""

    if not turn.skill_name:
        return None
    load_skill = next(
        (request for request, _result in approval_results if request.tool == "load_skill"),
        None,
    )
    if load_skill is not None and load_skill.status != "approved":
        return None
    return SkillInvocation(
        name=turn.skill_name,
        source=turn.skill_source or "auto",
        reason=turn.skill_reason,
    )


def _skill_result(
    approval_results: list[tuple[ApprovalRequest, ToolResult]],
) -> ToolResult:
    """为 Skill 使用记录选择最有信息量的相关工具结果。"""

    results = [result for _request, result in approval_results]
    return next(
        (result for result in results if result.output_path),
        results[0] if results else ToolResult.success(),
    )
