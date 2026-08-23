"""本地文本和 JSON 的简单读写函数。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def read_json(path: Path, *, label: str) -> Any:
    """读取 JSON，并把解析错误转换为带业务标签的异常。"""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{label} is damaged: {path}") from exc


def write_json(path: Path, data: Any) -> None:
    """以 UTF-8、保留中文且便于人工检查的格式保存 JSON。"""
    write_text(path, json.dumps(data, ensure_ascii=False, indent=2))


def write_text(path: Path, payload: str) -> None:
    """创建父目录并直接保存 UTF-8 文本。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(payload, encoding="utf-8", newline="\n")
