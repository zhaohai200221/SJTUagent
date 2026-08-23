"""命令行适配层，对外导出使用共享 ClawRuntime 的交互式 Shell。"""

from .commands import run_shell

__all__ = ["run_shell"]
