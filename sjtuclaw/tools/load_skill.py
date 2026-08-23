"""按名称读取完整 Skill；自动扩展模型上下文前需要 Approval。"""

from __future__ import annotations

from typing import Any

from ..skills import SkillLoader
from .base import SafetyLevel, Tool, ToolResult


def make_tool(skill_loader: SkillLoader | None) -> Tool:
    """构造 CONTEXT_EXTENSION Tool；Runtime 会在 handler 前创建 Approval。"""
    def handler(arguments: dict[str, Any]) -> ToolResult:
        """确认 Skill 存在；Runtime 在恢复 turn 时把正文加入 system prompt。

        ToolResult 会进入 Session 历史，所以这里只记录加载成功，不返回完整
        SKILL.md。这样 Skill 指令只属于当前 turn，不会变成持久聊天消息。
        """
        if skill_loader is None:
            return ToolResult.failure("Skill loader is not configured.")
        name = arguments["name"]
        try:
            skill_loader.content(name)
        except KeyError as exc:
            return ToolResult.failure(str(exc))
        return ToolResult.success(name=name, loaded=True)

    return Tool(
        name="load_skill",
        description="Load the full body of a named skill from skills/<name>/SKILL.md.",
        schema={
            "type": "object",
            "required": ["name", "reason"],
            "properties": {
                "name": {"type": "string"},
                "reason": {
                    "type": "string",
                    "description": "Why this skill is relevant to the current user task.",
                },
            },
        },
        handler=handler,
        safety_level=SafetyLevel.CONTEXT_EXTENSION,
    )
