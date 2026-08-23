"""集中定义运行时路径。

生产环境使用项目下的 ``runtime_data``，测试则可注入临时根目录。
其他模块不再各自拼接全局路径，因此同一套 Runtime 能安全用于隔离测试。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .config import PROJECT_ROOT


@dataclass(frozen=True)
class RuntimePaths:
    """从一个根目录派生所有持久化路径的不可变值对象。"""
    root: Path = PROJECT_ROOT / "runtime_data"
    skills_dir: Path = PROJECT_ROOT / "skills"
    prompts_dir: Path = PROJECT_ROOT / "prompts"

    @property
    def sessions_dir(self) -> Path:
        """每个 Session 一个 JSON 文件所在的目录。"""
        return self.root / "sessions"

    @property
    def memory_dir(self) -> Path:
        """长期 Memory Markdown 文件目录。"""
        return self.root / "memory"

    @property
    def tasks_path(self) -> Path:
        """Scheduler 任务及运行历史文件。"""
        return self.root / "tasks.json"

    @property
    def attachments_root(self) -> Path:
        """按 Session 隔离保存上传附件的根目录。"""
        return self.root / "attachments"
