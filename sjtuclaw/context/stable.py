"""加载稳定 System Prompt 与 Soul。

二者只在 Runtime 启动时读取，避免同一进程中的不同回合因文件临时变化而拥有
不同人格或安全规则；文件缺失或为空时回退到代码内默认值。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..config import PROJECT_ROOT
from .builder import DEFAULT_SYSTEM_PROMPT


DEFAULT_SOUL_PROMPT = (
    "你说话时保持清晰、友好、可靠。优先帮助用户推进当前任务；"
    "遇到不确定信息时坦诚说明，并给出下一步可执行建议。"
)


@dataclass(frozen=True)
class StableContext:
    """一次启动期间保持不变的两段系统上下文。"""
    system_prompt: str
    soul_prompt: str


class StableContextLoader:
    """允许生产使用默认 prompts 目录，测试注入临时文件。"""
    def __init__(
        self,
        system_prompt_path: Path | None = None,
        soul_prompt_path: Path | None = None,
    ) -> None:
        """确定 System Prompt 与 Soul 文件位置，允许测试注入临时路径。"""
        prompts_dir = PROJECT_ROOT / "prompts"
        self.system_prompt_path = system_prompt_path or (prompts_dir / "system.md")
        self.soul_prompt_path = soul_prompt_path or (prompts_dir / "soul.md")

    def load(self) -> StableContext:
        """一次性读取两段内容并返回不可变快照。"""
        return StableContext(
            system_prompt=_read_or_default(
                self.system_prompt_path, DEFAULT_SYSTEM_PROMPT
            ),
            soul_prompt=_read_or_default(self.soul_prompt_path, DEFAULT_SOUL_PROMPT),
        )


def _read_or_default(path: Path, default: str) -> str:
    """启动时读取 UTF-8 Prompt；缺失或空文件回退到安全默认值。"""
    if not path.exists():
        return default
    text = path.read_text(encoding="utf-8").strip()
    return text or default
