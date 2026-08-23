"""把稳定上下文和 Session 状态组装为本轮模型输入。

Session 是完整事实记录，ContextBuilder 是“本轮允许模型看到什么”的策略层。
二者分开后，可以在不改写历史的前提下控制 Memory、Skill 和附件的注入粒度。
"""

from __future__ import annotations

from collections.abc import Sequence

from ..llm import Message


DEFAULT_SYSTEM_PROMPT = (
    "你是 SJTUClaw，一个面向学习与软件工程任务的本地 agent。"
    "基于已有上下文回答用户，不能伪造工具结果或外部执行结果。"
    "如果上下文不足，需要明确说明。回答应清晰、直接，并优先帮助用户完成当前任务。"
)


class ContextBuilder:
    """按固定顺序构造 Chat Completions 所需的消息列表。"""

    def __init__(
        self,
        system_prompt: str = DEFAULT_SYSTEM_PROMPT,
        *,
        soul_prompt: str = "",
        tool_docs: str = "",
    ) -> None:
        """保存进程级稳定 Prompt 和当前 Tool 文档快照。

        Runtime 启动时创建。Memory、Skill、附件、Session 和它绑定的 Workspace
        摘要属于动态内容，不在这里缓存，而是在每次 ``build`` 时传入。
        """
        self.system_prompt = system_prompt
        self.soul_prompt = soul_prompt
        self.tool_docs = tool_docs

    def build(
        self,
        session_messages: Sequence[Message],
        *,
        summary: str = "",
        skill_docs: str = "(no skills available)",
        selected_skill: str = "",
        memory_catalog: str = "(no memories saved)",
        attachment_docs: str = "(no attachments)",
        workspace_path: str = "",
    ) -> list[Message]:
        """组合工具说明、资源目录、稳定 Soul、摘要和活动历史。"""
        system_prompt = self.system_prompt
        if self.tool_docs:
            # Tool schema 由 API 的 tools 字段发送；这里的文本用于说明调用策略和审批语义。
            system_prompt += "\n\nAvailable tools:\n" + self.tool_docs
            system_prompt += (
                "\nWhen a tool is needed, use the provided native tool-calling "
                "interface. Do not write tool calls as plain text. "
                "When a requested tool requires approval, call the tool immediately. "
                "The Runtime will intercept it before execution and create the real "
                "approval request. Never ask for approval before the tool call, and "
                "never invent, guess, or print a placeholder approval id. Only report "
                "an approval id after the Runtime has actually returned one. "
                "After tool observations, answer normally when ready. "
                "Only persistent-memory keys and summaries are included below. "
                "Use read_memory with an exact key when the full content is relevant. "
                "If a listed skill is relevant, "
                "request load_skill with its name and a concise reason. Automatic skill "
                "selection requires approval before the skill content is loaded."
            )
        # 平时只注入轻量 Skill 目录。显式选择或自动加载成功后，完整内容只在
        # 当前 turn 的 system prompt 中出现，不写入 Session messages。
        system_prompt += f"\n\nSkills:\n{skill_docs}"
        if selected_skill.strip():
            system_prompt += "\n\nSelected skill for this turn:\n" + selected_skill.strip()
        system_prompt += f"\n\nPersistent memory catalog:\n{memory_catalog}"
        system_prompt += f"\n\nCurrent session attachments:\n{attachment_docs}"
        if workspace_path:
            system_prompt += f"\n\nWorkspace:\n{workspace_path}"
            system_prompt += (
                "\nFile-writing, shell, and attachment-copy tools require user "
                "approval before they execute. Call those tools normally; the Runtime "
                "handles the approval boundary. If the Runtime returns a pending "
                "approval, tell the user the exact returned id."
            )
        messages: list[Message] = [
            {"role": "system", "content": system_prompt},
        ]
        if self.soul_prompt.strip():
            # Soul 独立为 system message，便于检查稳定行为与业务指令的边界。
            messages.append(
                {
                    "role": "system",
                    "content": "<soul>\n"
                    + self.soul_prompt.strip()
                    + "\n</soul>",
                }
            )
        if summary.strip():
            # Summary 表示已归档历史的压缩事实，应排在当前活动消息之前。
            messages.append(
                {
                    "role": "system",
                    "content": "<session_summary>\n"
                    + summary.strip()
                    + "\n</session_summary>",
                }
            )
        # 复制每个 dict，避免后续调用方修改模型输入时污染 Session 中的原对象。
        messages.extend(dict(message) for message in session_messages)
        return messages
