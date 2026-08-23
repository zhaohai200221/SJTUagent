"""进程内 Approval 请求与暂停 turn 的临时状态。"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from threading import RLock
from typing import Any

from .llm.client import Message
from .tools.base import ToolResult


class ApprovalError(RuntimeError):
    """审批不存在、状态冲突或暂停 turn 无法恢复时抛出。"""


@dataclass(frozen=True)
class ApprovalRequest:
    """从 PendingTurn 临时生成、供 CLI/Gateway 使用的审批快照。"""

    approval_id: str
    tool: str
    arguments: dict[str, Any]
    session_id: str
    turn_id: str
    tool_call_id: str
    task_id: str = ""
    status: str = "pending"
    decision_reason: str = ""


@dataclass(frozen=True)
class PendingCall:
    """暂停 turn 中一次 Tool Call 的结果或审批状态。"""

    call_id: str
    name: str
    result: ToolResult | None = None
    approval_id: str = ""
    arguments: dict[str, Any] = field(default_factory=dict)
    status: str = ""
    decision_reason: str = ""

    def message(self) -> Message:
        """把已经完成的结果转换为标准 role=tool 消息。"""
        if self.result is None:
            raise ApprovalError(f"Pending call has no result: {self.call_id}")
        return {
            "role": "tool",
            "tool_call_id": self.call_id,
            "name": self.name,
            "content": self.result.to_json(),
        }

    def approval_request(self, turn: "PendingTurn") -> ApprovalRequest:
        """根据所属 turn 生成一个不参与存储的 ApprovalRequest 视图。"""
        return ApprovalRequest(
            approval_id=self.approval_id,
            tool=self.name,
            arguments=dict(self.arguments),
            session_id=turn.session_id,
            turn_id=turn.turn_id,
            tool_call_id=self.call_id,
            task_id=turn.task_id,
            status=self.status,
            decision_reason=self.decision_reason,
        )


@dataclass(frozen=True)
class PendingTurn:
    """尚未闭合、因此暂不写入 Session 的完整工具调用批次。"""

    turn_id: str
    session_id: str
    user_task: str
    task_id: str
    assistant_message: Message
    calls: tuple[PendingCall, ...]
    skill_name: str = ""
    skill_source: str = ""
    skill_reason: str = ""


class ApprovalRegistry:
    """以 PendingTurn 为唯一事实来源管理当前 Runtime 的审批。"""

    def __init__(self) -> None:
        self._turns: dict[str, PendingTurn] = {}
        self._lock = RLock()

    def stage_turn(self, turn: PendingTurn) -> None:
        """保存等待审批的完整批次，供全部决定后一次性提交。"""
        with self._lock:
            if turn.turn_id in self._turns:
                raise ApprovalError(f"Pending turn already exists: {turn.turn_id}")
            if not any(call.approval_id for call in turn.calls):
                raise ApprovalError("Pending turn must contain an approval request.")
            self._turns[turn.turn_id] = turn

    def pending_turn(self, turn_id: str) -> PendingTurn:
        """返回一个暂停 turn；它只在创建它的 Runtime 进程中存在。"""

        with self._lock:
            turn = self._turns.get(turn_id)
            if turn is None:
                raise ApprovalError(f"Pending turn not found: {turn_id}")
            return turn

    def complete_turn(self, turn_id: str) -> None:
        """工具批次写入 Session 后释放对应的临时 turn。"""
        with self._lock:
            self._turns.pop(turn_id, None)

    def list(self, status: str | None = None) -> list[ApprovalRequest]:
        """返回当前进程审批快照，可选按状态过滤。"""
        with self._lock:
            requests = [
                call.approval_request(turn)
                for turn in self._turns.values()
                for call in turn.calls
                if call.approval_id
            ]
            if status is not None:
                requests = [item for item in requests if item.status == status]
            return requests

    def list_active(self) -> list[ApprovalRequest]:
        """返回当前仍等待用户决定的请求。"""

        return self.list("pending")

    def pending_for_turn(self, turn_id: str) -> list[ApprovalRequest]:
        """返回同一模型工具批次中尚未决定的请求。"""

        if not turn_id:
            return []
        return [item for item in self.list_active() if item.turn_id == turn_id]

    def pending_for_session(self, session_id: str) -> list[ApprovalRequest]:
        """判断 Session 是否仍有尚未闭合的工具调用批次。"""

        return [item for item in self.list_active() if item.session_id == session_id]

    def get(self, approval_id: str) -> ApprovalRequest:
        """按 id 返回当前进程中的最新审批快照。"""
        with self._lock:
            turn, _index, call = self._find_call(approval_id)
            return call.approval_request(turn)

    def record_decision(
        self,
        approval_id: str,
        *,
        approved: bool,
        reason: str = "",
    ) -> ApprovalRequest:
        """把 pending 请求改为 approved 或 denied，但暂不执行工具。"""
        with self._lock:
            turn, index, call = self._find_call(approval_id)
            if call.status != "pending":
                raise ApprovalError(
                    f"Approval {approval_id} is already {call.status}."
                )
            updated_call = replace(
                call,
                status="approved" if approved else "denied",
                decision_reason=reason,
            )
            calls = list(turn.calls)
            calls[index] = updated_call
            updated_turn = replace(turn, calls=tuple(calls))
            self._turns[turn.turn_id] = updated_turn
            return updated_call.approval_request(updated_turn)

    def discard_session(self, session_id: str) -> None:
        """删除 Session 时同步清理只属于该 Session 的临时运行状态。"""

        with self._lock:
            self._turns = {
                turn_id: turn
                for turn_id, turn in self._turns.items()
                if turn.session_id != session_id
            }

    def clear(self) -> None:
        """Runtime 关闭时丢弃全部未完成审批和进程内审批历史。"""

        with self._lock:
            self._turns.clear()

    def _find_call(
        self, approval_id: str
    ) -> tuple[PendingTurn, int, PendingCall]:
        """在唯一的 PendingTurn 集合中定位一个 Approval Call。"""
        for turn in self._turns.values():
            for index, call in enumerate(turn.calls):
                if call.approval_id == approval_id:
                    return turn, index, call
        raise ApprovalError(f"Approval not found: {approval_id}")
