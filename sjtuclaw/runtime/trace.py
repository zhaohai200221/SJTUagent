"""轻量 Runtime Trace 记录。

事件默认保留在内存，便于测试断言和现场诊断；需要时再显式导出 JSONL。
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from ..storage import write_text


@dataclass
class TraceEvent:
    """某个 Agent step 中发生的一项结构化事件。"""
    step: int
    event: str
    data: dict[str, Any]


class TraceRecorder:
    """按发生顺序追加事件，不影响主业务状态。"""
    def __init__(self) -> None:
        """创建当前 Runtime 私有的内存事件序列。"""
        self.events: list[TraceEvent] = []

    def add(self, step: int, event: str, **data: Any) -> None:
        """由 AgentLoop、Runtime 和 ApprovalFlow 在关键状态变化后调用。"""
        self.events.append(TraceEvent(step=step, event=event, data=data))

    def save_jsonl(self, path: Path) -> None:
        """显式导出全部 Trace；每行一个事件，便于流式分析和 diff。"""
        write_text(
            path,
            "".join(
                json.dumps(asdict(event), ensure_ascii=False) + "\n"
                for event in self.events
            ),
        )
