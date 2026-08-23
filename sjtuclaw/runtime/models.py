"""Runtime 各服务共享的轻量不可变数据模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..context import CompactionConfig
from ..llm import Message
from ..tools import ToolResult


@dataclass(frozen=True)
class RuntimeConfig:
    """控制单批 Tool Call 与 Compaction 的运行参数。"""
    max_tool_calls_per_batch: int = 5
    compaction: CompactionConfig = field(default_factory=CompactionConfig)


@dataclass(frozen=True)
class TurnResult:
    """一次用户回合对 CLI、Gateway 和 Scheduler 的统一返回值。"""
    reply: str
    pending_approvals: tuple[str, ...] = ()
    compaction_summary: str = ""
    task_id: str = ""

    @property
    def waiting_approval(self) -> bool:
        """供 CLI、Gateway 和 Scheduler 判断当前 turn 是否暂停。"""
        return bool(self.pending_approvals)


@dataclass(frozen=True)
class SkillInvocation:
    """本轮已选择 Skill 的来源与原因，用于上下文和使用记录。"""
    name: str
    source: str
    reason: str = ""


@dataclass(frozen=True)
class ToolExecution:
    """一个 Tool Call 的执行状态：已有结果，或正在等待 Approval。"""
    call_id: str
    name: str
    result: ToolResult | None = None
    approval_id: str = ""
    arguments: dict[str, Any] = field(default_factory=dict)

    @property
    def waiting_approval(self) -> bool:
        """有 approval_id 表示 Tool 尚未执行，因此不能生成工具执行结果。"""
        return bool(self.approval_id)

    def message(self) -> Message:
        """把完成结果转换为与 assistant tool_call 精确配对的工具执行结果。"""
        if self.result is None:
            raise ValueError("A pending approval does not have a tool result yet.")
        return {
            "role": "tool",
            "tool_call_id": self.call_id,
            "name": self.name,
            "content": self.result.to_json(),
        }
