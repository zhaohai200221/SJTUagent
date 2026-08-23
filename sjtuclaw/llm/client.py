"""对 OpenAI-compatible Chat Completions 的最小封装。

上层只依赖这里定义的 LLMResponse/LLMToolCall，不直接依赖 SDK 对象，因此
测试可以替换客户端，协议解析错误也统一转换为 LLMError。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
import json
from typing import Any

from ..config import LLMSettings, load_settings

Message = dict[str, Any]


@dataclass(frozen=True)
class LLMToolCall:
    """已解析且 arguments 确认为 JSON object 的函数调用。"""
    call_id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class LLMResponse:
    """一次 assistant 文本与零个或多个原生 Tool Call。"""
    content: str
    tool_calls: tuple[LLMToolCall, ...] = ()


class LLMError(RuntimeError):
    """模型请求失败或响应不符合协议时抛出，由 CLI/Gateway 边界统一展示。"""


class LLMClient:
    """OpenAI-compatible chat completions 的轻量同步客户端。"""

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        base_url: str | None = None,
        settings: LLMSettings | None = None,
    ) -> None:
        """解析配置并创建 OpenAI SDK 客户端。

        ``main.py`` 通常只传可选 model；测试可传完整 settings 避免读取 .env。
        延迟导入 SDK，使只运行静态工具或导入数据模型时不会提前依赖 openai。
        """
        loaded = settings or load_settings(model=model)
        self.api_key = api_key or loaded.api_key
        self.model = model or loaded.model
        self.base_url = base_url or loaded.base_url
        try:
            from openai import OpenAI
        except ModuleNotFoundError as exc:
            raise LLMError(
                "The openai package is required for LLM calls. "
                "Run `uv sync` in the project directory."
            ) from exc
        self.client = OpenAI(api_key=self.api_key, base_url=self.base_url)

    def complete(self, messages: Iterable[Message]) -> str:
        """执行无 Tool 的普通补全，用于摘要等内部文本任务。"""
        message = self._request_message(
            messages,
            request_error="Chat completion request failed",
            response_error="LLM response did not contain assistant content.",
        )
        content = message.content
        if content is None:
            raise LLMError("LLM response content is empty.")
        return content

    def complete_with_tools(
        self, messages: Iterable[Message], tools: list[dict[str, Any]]
    ) -> LLMResponse:
        """返回 assistant 文本与模型接口原生 Tool Calls。"""
        message = self._request_message(
            messages,
            request_error="Tool chat completion request failed",
            response_error="LLM response did not contain an assistant message.",
            tools=tools,
            tool_choice="auto",
        )
        content = message.content or ""
        calls = [self._parse_tool_call(item) for item in message.tool_calls or []]
        return LLMResponse(content=content, tool_calls=tuple(calls))

    def _request_message(
        self,
        messages: Iterable[Message],
        *,
        request_error: str,
        response_error: str,
        **options: Any,
    ) -> Any:
        """集中调用 SDK，并从响应中取出第一条 assistant message。"""
        try:
            response = self.client.chat.completions.create(
                model=self.model,
                messages=list(messages),
                **options,
            )
        except Exception as exc:
            raise LLMError(f"{request_error}: {exc}") from exc
        choices = getattr(response, "choices", None)
        message = getattr(choices[0], "message", None) if choices else None
        if message is None:
            raise LLMError(response_error)
        return message

    @staticmethod
    def _parse_tool_call(item: Any) -> LLMToolCall:
        """解析单个原生 Tool Call，并保证 arguments 是 JSON object。"""
        function = item.function
        try:
            arguments = json.loads(function.arguments or "{}")
        except json.JSONDecodeError as exc:
            raise LLMError(
                f"Tool call arguments for {function.name} are not valid JSON."
            ) from exc
        if not isinstance(arguments, dict):
            raise LLMError(f"Tool call arguments for {function.name} must be an object.")
        return LLMToolCall(
            call_id=str(item.id),
            name=str(function.name),
            arguments=arguments,
        )
