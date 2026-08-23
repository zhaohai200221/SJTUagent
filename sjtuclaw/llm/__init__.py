"""LLM 协议适配层，导出消息类型、原生 Tool Call 数据和同步客户端。"""

from .client import LLMClient, LLMError, LLMResponse, LLMToolCall, Message

__all__ = ["LLMClient", "LLMError", "LLMResponse", "LLMToolCall", "Message"]
