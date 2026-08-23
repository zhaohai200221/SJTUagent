"""模型上下文子包，统一导出稳定 Prompt、ContextBuilder 和 Compaction。"""

from .builder import ContextBuilder, DEFAULT_SYSTEM_PROMPT
from .compaction import (
    CompactionConfig,
    build_summary_messages,
    compact_messages_with_llm,
    should_compact,
    split_for_compaction,
)
from .stable import DEFAULT_SOUL_PROMPT, StableContext, StableContextLoader

__all__ = [
    "ContextBuilder",
    "DEFAULT_SYSTEM_PROMPT",
    "CompactionConfig",
    "build_summary_messages",
    "compact_messages_with_llm",
    "should_compact",
    "split_for_compaction",
    "DEFAULT_SOUL_PROMPT",
    "StableContext",
    "StableContextLoader",
]
