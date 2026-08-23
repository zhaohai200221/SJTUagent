from __future__ import annotations

from pathlib import Path
from typing import Any

from sjtuclaw.llm import LLMResponse
from sjtuclaw.paths import RuntimePaths
from sjtuclaw.runtime import ClawRuntime
from sjtuclaw.tools import SafetyLevel, Tool, ToolRegistry, ToolResult


class SequenceLLM:
    """按顺序返回预设响应的假 LLM；元素是异常时直接抛出。"""

    def __init__(self, responses, summary="summary"):
        self.responses = list(responses)
        self.summary = summary
        self.calls = 0
        self.messages = []

    def complete_with_tools(self, messages, tools):
        self.calls += 1
        self.messages.append(list(messages))
        if not self.responses:
            return LLMResponse("done")
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def complete(self, messages):
        if isinstance(self.summary, Exception):
            raise self.summary
        return self.summary


def runtime_paths(root: Path) -> RuntimePaths:
    """把全部运行期路径重定向到临时目录，保证测试之间完全隔离。"""
    return RuntimePaths(
        root=root / "data",
        skills_dir=root / "skills",
        prompts_dir=root / "prompts",
    )


def build_runtime(root: Path, llm: SequenceLLM, **kwargs: Any) -> ClawRuntime:
    """在临时目录里装配一个隔离的 Runtime；workspace 子目录按需创建。"""
    workspace = root / "workspace"
    workspace.mkdir(exist_ok=True)
    return ClawRuntime(llm, paths=runtime_paths(root), workspace=workspace, **kwargs)


def demo_tool(
    name: str = "write_demo",
    *,
    safety_level: SafetyLevel = SafetyLevel.WRITE,
    properties: dict[str, Any] | None = None,
    handler=None,
) -> Tool:
    """构造测试用 Tool：默认无参数、需要审批、直接返回成功。"""
    properties = properties or {}
    return Tool(
        name=name,
        description="demo",
        schema={
            "type": "object",
            "properties": properties,
            "required": list(properties),
        },
        handler=handler or (lambda _: ToolResult.success()),
        safety_level=safety_level,
    )


def tool_registry(*tools: Tool) -> ToolRegistry:
    """把若干 Tool 装进一个 Registry，省掉测试里重复的 register 调用。"""
    registry = ToolRegistry()
    for tool in tools:
        registry.register(tool)
    return registry
