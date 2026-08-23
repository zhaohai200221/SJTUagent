"""Tool 数据模型、Registry、参数校验与 Workspace 安全边界。"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable


class SafetyLevel(str, Enum):
    """风险分类决定 Tool 是否必须经过用户 Approval。"""
    READ_ONLY = "read_only"
    WRITE = "write"
    EXECUTE = "execute"
    DOWNLOAD = "download"
    CONTEXT_EXTENSION = "context_extension"


@dataclass(frozen=True)
class ToolResult:
    """结构化执行结果；只在 LLM 消息边界序列化为 JSON。"""

    ok: bool
    data: dict[str, Any] = field(default_factory=dict)
    error: str = ""

    @classmethod
    def success(cls, **data: Any) -> "ToolResult":
        """Tool handler 用它返回成功数据，自动补上 ``ok=true``。"""
        return cls(ok=True, data=data)

    @classmethod
    def failure(cls, error: str, **data: Any) -> "ToolResult":
        """把预期业务失败表示为工具执行结果，而不是让 AgentLoop 崩溃。"""
        return cls(ok=False, data=data, error=error)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "ToolResult":
        """从已解析的工具执行结果恢复 ToolResult，主要供内部兼容使用。"""
        values = dict(payload)
        ok = bool(values.pop("ok", False))
        error = str(values.pop("error", ""))
        return cls(ok=ok, data=values, error=error)

    def to_dict(self) -> dict[str, Any]:
        """生成 Trace、测试和 JSON 序列化共用的扁平结果。"""
        payload = {"ok": self.ok, **self.data}
        if self.error:
            payload["error"] = self.error
        return payload

    def to_json(self) -> str:
        """在写入 ``role=tool`` 消息的最后边界序列化一次。"""
        return json.dumps(self.to_dict(), ensure_ascii=False)

    @property
    def output_path(self) -> str:
        """Skill 使用记录从常见 ``path`` 字段提取输出文件位置。"""
        value = self.data.get("path", "")
        return str(value) if value else ""


ToolHandler = Callable[[dict[str, Any]], ToolResult]


@dataclass(frozen=True)
class Tool:
    """模型可调用能力的声明，包括 Schema、handler 与风险级别。"""
    name: str
    description: str
    schema: dict[str, Any]
    handler: ToolHandler
    safety_level: SafetyLevel

    @property
    def requires_approval(self) -> bool:
        """Runtime 在执行前据此决定立即运行还是创建 ApprovalRequest。"""
        return self.safety_level in {
            SafetyLevel.WRITE,
            SafetyLevel.EXECUTE,
            SafetyLevel.CONTEXT_EXTENSION,
        }

    def docs(self) -> str:
        """生成注入 System Prompt 的简洁人类可读目录。"""
        properties = self.schema.get("properties", {})
        required = set(self.schema.get("required", []))
        args = []
        for name, spec in properties.items():
            mark = "" if name in required else "?"
            args.append(f"{name}{mark}:{spec.get('type', 'any')}")
        approval = " approval=required" if self.requires_approval else " approval=none"
        return (
            f"- {self.name}({', '.join(args)}): {self.description} "
            f"[safety={self.safety_level.value}{approval}]"
        )


@dataclass(frozen=True)
class Workspace:
    """所有文件 Tool 共用的逻辑根目录与敏感路径过滤器。"""
    root: Path

    def __post_init__(self) -> None:
        """Tool Registry 构建时确保根目录存在并可被解析。"""
        self.root.resolve().mkdir(parents=True, exist_ok=True)

    @property
    def resolved_root(self) -> Path:
        """每次返回规范化绝对根目录，供路径边界比较和 Shell cwd 使用。"""
        return self.root.resolve()

    def resolve(self, path: str) -> Path:
        """解析模型给出的相对路径，并阻止目录逃逸和敏感文件访问。"""
        root = self.resolved_root
        candidate = (root / path).resolve()
        if candidate != root and root not in candidate.parents:
            raise ValueError("Path escapes workspace.")
        _reject_sensitive_path(candidate, root)
        return candidate


class ToolRegistry:
    """集中管理 Tool，向模型暴露 Schema，并统一校验和捕获异常。"""
    def __init__(self) -> None:
        """Builder 每次为一个 Workspace 创建空 Registry 后逐个注册 Tool。"""
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        """注册唯一名称，启动时就暴露重复定义错误。"""
        if tool.name in self._tools:
            raise ValueError(f"Duplicate tool name: {tool.name}")
        self._tools[tool.name] = tool

    def docs(self) -> str:
        """ContextBuilder 使用，生成模型可读但不包含 handler 的 Tool 目录。"""
        return "\n".join(tool.docs() for tool in self._tools.values())

    def all(self) -> list[Tool]:
        """返回注册顺序稳定的 Tool 列表，主要供测试和检查器使用。"""
        return list(self._tools.values())

    def openai_tools(self) -> list[dict[str, Any]]:
        """转换为 OpenAI-compatible API 原生 function tool schema。"""
        return [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": (
                        f"{tool.description} Safety level: {tool.safety_level.value}. "
                        f"Approval: {'required' if tool.requires_approval else 'not required'}."
                    ),
                    "parameters": tool.schema,
                },
            }
            for tool in self._tools.values()
        ]

    def get(self, name: str) -> Tool | None:
        """Runtime 在执行前读取 SafetyLevel；未知名称返回 None。"""
        return self._tools.get(name)

    def run(self, name: str, arguments: dict[str, Any]) -> ToolResult:
        """查找、校验并执行 Tool，把 handler 异常稳定转换为失败结果。"""
        tool = self._tools.get(name)
        if tool is None:
            return ToolResult.failure(f"Unknown tool: {name}")
        validation_error = _validate_arguments(tool.schema, arguments)
        if validation_error:
            return ToolResult.failure(validation_error)
        try:
            result = tool.handler(arguments)
        except Exception as exc:
            return ToolResult.failure(str(exc))
        if not isinstance(result, ToolResult):
            return ToolResult.failure(
                f"Tool {name} returned {type(result).__name__}; expected ToolResult."
            )
        return result


def _validate_arguments(schema: dict[str, Any], arguments: dict[str, Any]) -> str | None:
    """实现项目所需的轻量 JSON Schema 子集校验。"""
    if not isinstance(arguments, dict):
        return "Tool arguments must be an object."
    properties = schema.get("properties", {})
    for key in schema.get("required", []):
        if key not in arguments:
            return f"Missing required argument: {key}"
    for key, value in arguments.items():
        spec = properties.get(key)
        if spec is None:
            return f"Unexpected argument: {key}"
        expected = spec.get("type")
        if expected == "string" and not isinstance(value, str):
            return f"Argument {key} must be a string."
        if expected == "integer" and not isinstance(value, int):
            return f"Argument {key} must be an integer."
    return None


SENSITIVE_PARTS = {".env", "runtime_data"}
SECRET_SUFFIXES = (".pem", ".p12", ".pfx")


def is_secret_name(name: str) -> bool:
    """判断单个路径段是否像密钥文件，供 resolve 和目录列表共同过滤。"""

    lowered = name.lower()
    return "key" in lowered or lowered.endswith(SECRET_SUFFIXES)


def _reject_sensitive_path(path: Path, root: Path) -> None:
    """在已确认不逃逸 Workspace 后，再拒绝运行数据和疑似密钥文件。

    ``Workspace.resolve`` 对所有文件 Tool 统一调用，因此具体 handler 无需重复
    检查 ``.env``、``runtime_data`` 或 key/pem 等敏感名称。
    """
    relative = path.relative_to(root)
    if SENSITIVE_PARTS & set(relative.parts):
        raise ValueError("Sensitive runtime path is not readable by tools.")
    if is_secret_name(path.name):
        raise ValueError("Potential secret file is not readable by tools.")
