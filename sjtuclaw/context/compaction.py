"""由 LLM 生成摘要的 Session 历史压缩。

压缩采用“先计算、成功后提交”的事务式思路：本模块只返回新摘要、近期消息和
真正参与摘要的旧消息；Runtime 仅在全部校验通过后更新 Session。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
import json

from ..llm import Message


SummaryFn = Callable[[list[Message]], str]


@dataclass(frozen=True)
class CompactionConfig:
    """活动历史阈值、保留数量和摘要大小限制。"""
    max_active_messages: int = 24
    keep_recent_messages: int = 8
    max_active_chars: int = 16000
    summary_limit: int = 5000


def should_compact(messages: Sequence[Message], config: CompactionConfig) -> bool:
    """消息数或粗略字符预算任一超限即触发压缩。"""
    return (
        len(messages) > config.max_active_messages
        or _messages_chars(messages) > config.max_active_chars
    )


def split_for_compaction(
    messages: Sequence[Message], config: CompactionConfig
) -> tuple[list[Message], list[Message]]:
    """切出完整 older/recent 批次，不破坏 Tool Call 协议单元。"""
    keep = min(config.keep_recent_messages, max(1, len(messages) - 1))
    boundary = len(messages) - keep
    # assistant tool_calls 与紧随其后的 tool results 是一个协议单元，不能把
    # assistant 归档却只留下孤立的工具执行结果。
    while boundary > 0 and messages[boundary].get("role") == "tool":
        boundary -= 1
    return list(messages[:boundary]), list(messages[boundary:])


def compact_messages_with_llm(
    messages: Sequence[Message],
    existing_summary: str,
    config: CompactionConfig,
    summarize: SummaryFn,
) -> tuple[str, list[Message], list[Message]]:
    """返回摘要、继续活动的近期消息和本次真正摘要过的旧消息。

    summarize 抛错、返回空串或超长时直接失败，调用者因此不会移动任何历史。
    """

    if not should_compact(messages, config):
        return existing_summary, list(messages), []

    older, recent = split_for_compaction(messages, config)
    if not older:
        return existing_summary, list(messages), []

    # 不对 older 做字符裁断，否则未参与摘要的中间消息可能被错误归档。
    prompt = build_summary_messages(
        older,
        existing_summary=existing_summary,
        summary_limit=config.summary_limit,
    )
    summary = summarize(prompt).strip()
    if not summary:
        raise RuntimeError("LLM compaction returned an empty summary.")
    if len(summary) > config.summary_limit:
        raise RuntimeError(
            "LLM compaction exceeded the configured summary limit "
            f"of {config.summary_limit} characters."
        )
    return summary, recent, older


def build_summary_messages(
    older: Sequence[Message],
    *,
    existing_summary: str,
    summary_limit: int,
) -> list[Message]:
    """构造增量摘要提示，要求继承旧摘要并保留可继续工作的关键状态。"""
    source = _render_messages(older)
    previous = existing_summary.strip() or "(none)"
    return [
        {
            "role": "system",
            "content": (
                "You compact SJTUClaw session history. Produce only a concise "
                "session summary, not a chat reply. Preserve user goals, stable "
                "facts, decisions, constraints, file paths, tool observations, "
                "errors, unresolved tasks, and the latest useful state. Do not "
                "invent facts. Do not include Markdown fences."
            ),
        },
        {
            "role": "user",
            "content": (
                f"Previous summary:\n{previous}\n\n"
                f"Older messages to compact:\n{source}\n\n"
                f"Write an updated summary within {summary_limit} characters."
            ),
        },
    ]


def _render_messages(messages: Sequence[Message]) -> str:
    """无损渲染角色、正文、Tool Call 和工具执行结果关联信息。"""
    parts = []
    for index, message in enumerate(messages, start=1):
        role = message.get("role", "message")
        content = message.get("content", "")
        if message.get("tool_calls"):
            content += "\nTool calls: " + json.dumps(
                message["tool_calls"], ensure_ascii=False
            )
        if role == "tool":
            content = (
                f"tool_call_id={message.get('tool_call_id', '')} "
                f"name={message.get('name', '')}\n{content}"
            )
        parts.append(f"[{index}] {role}:\n{content}")
    return "\n\n".join(parts)


def _messages_chars(messages: Sequence[Message]) -> int:
    """用正文与 Tool Call JSON 字符数作为轻量上下文预算近似值。"""
    return sum(
        len(message.get("content", ""))
        + len(json.dumps(message.get("tool_calls", []), ensure_ascii=False))
        for message in messages
    )
