"""Tool 自动发现与按函数签名注入依赖。

每个工具模块只声明 ``make_tool`` 所需参数，Builder 从统一 context 中匹配；
因此新增工具无需修改中央注册列表，也不会让 handler 依赖全局单例。
"""

from __future__ import annotations

import importlib
import inspect
import pkgutil
from pathlib import Path
from types import ModuleType
from typing import Any

from ..memory import MemoryLoader
from ..shell import ShellController, ShellManager
from ..skills import SkillLoader
from ..workspace import DownloadStore
from .base import Tool, ToolRegistry, Workspace


SKIP_MODULES = {"base", "builder"}


def build_default_tools(
    workspace: Path,
    *,
    skill_loader: SkillLoader | None = None,
    memory_loader: MemoryLoader | None = None,
    shell_manager: ShellController | None = None,
    download_store: DownloadStore | None = None,
    session_id_provider=None,
    attachments_root: Path | None = None,
) -> ToolRegistry:
    """为指定 Workspace 构造一套依赖完整的默认 ToolRegistry。"""
    registry = ToolRegistry()
    workspace_context = Workspace(workspace)
    # context 的键就是 make_tool 可声明的依赖名；未知依赖会在启动时立即报错。
    context = {
        "workspace": workspace_context,
        "skill_loader": skill_loader,
        "memory_loader": memory_loader,
        "shell_manager": shell_manager or ShellManager(workspace_context),
        "download_store": download_store or DownloadStore(),
        "session_id_provider": session_id_provider or (lambda: ""),
        "attachments_root": attachments_root,
    }
    for module in discover_tool_modules():
        registry.register(make_tool_from_module(module, context))
    return registry


def discover_tool_modules() -> list[ModuleType]:
    """按模块名稳定排序，导入所有提供 make_tool 的非私有模块。"""
    modules = []
    package_name = __package__
    if package_name is None:
        raise RuntimeError("Tool builder must be imported as a package module.")
    package = importlib.import_module(package_name)
    for module_info in sorted(pkgutil.iter_modules(package.__path__), key=lambda item: item.name):
        if module_info.ispkg or module_info.name.startswith("_") or module_info.name in SKIP_MODULES:
            continue
        module = importlib.import_module(f"{package_name}.{module_info.name}")
        if hasattr(module, "make_tool"):
            modules.append(module)
    return modules


def make_tool_from_module(module: ModuleType, context: dict[str, Any]) -> Tool:
    """检查工厂签名，完成显式依赖注入，并验证返回类型。"""
    make_tool = getattr(module, "make_tool", None)
    if make_tool is None or not callable(make_tool):
        raise TypeError(f"{module.__name__} does not define callable make_tool().")
    kwargs = {}
    for name in inspect.signature(make_tool).parameters:
        if name not in context:
            raise TypeError(
                f"{module.__name__}.make_tool() asks for unknown dependency `{name}`."
            )
        kwargs[name] = context[name]
    tool = make_tool(**kwargs)
    if not isinstance(tool, Tool):
        raise TypeError(f"{module.__name__}.make_tool() must return Tool.")
    return tool
