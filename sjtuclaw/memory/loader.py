"""以 Markdown 保存的长期 Memory Registry。

每条 Memory 同时保存 key、短 summary 和完整 content。System Prompt 只注入
目录，模型确认相关后再用 read_memory 精确读取正文。
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

from ..storage import write_text


@dataclass(frozen=True)
class Memory:
    """内存中的不可变 Memory 条目，连接目录摘要、完整正文和源文件路径。"""
    key: str
    summary: str
    content: str
    path: Path


class MemoryLoader:
    """扫描、查询和写入 Memory Markdown 文件。"""
    def __init__(self, memory_dir: Path) -> None:
        """绑定 Memory 目录并立即构建 key 到 Memory 的内存索引。

        ClawRuntime 启动时创建。后续公开读取方法仍会 ``reload``，因此用户
        在程序外手动编辑 Markdown 后无需重启即可被发现。
        """
        self.memory_dir = memory_dir
        self.memories: dict[str, Memory] = {}
        self.reload()

    def reload(self) -> None:
        """从磁盘重建 Registry；用于观察用户在进程外的文件修改。"""
        self.memories = {}
        if not self.memory_dir.exists():
            return
        for path in sorted(self.memory_dir.glob("*.md")):
            text = path.read_text(encoding="utf-8", errors="replace")
            key, summary, content = _parse_memory(text, path.stem)
            if key:
                self.memories[key] = Memory(
                    key=key,
                    summary=summary or _legacy_summary(content),
                    content=content,
                    path=path,
                )

    def catalog(self) -> str:
        """只渲染 key 与 summary，供稳定上下文低成本检索。"""

        memories = self.list()
        if not memories:
            return "(no memories saved)"
        return "\n".join(
            f"- {memory.key}: {memory.summary}"
            for memory in memories
        )

    def list(self) -> list[Memory]:
        """返回按 key 排序的最新 Memory 快照，供 CLI 和 Gateway 共用。"""
        self.reload()
        return sorted(self.memories.values(), key=lambda item: item.key)

    def get(self, key: str) -> Memory:
        """按精确 key 返回完整条目。"""
        self.reload()
        memory = self.memories.get(key)
        if memory is None:
            raise KeyError(f"Unknown memory: {key}")
        return memory

    def content(self, key: str) -> str:
        """按精确 key 返回正文，避免模糊匹配读取错误记忆。"""
        return self.get(key).content

    def save(self, key: str, content: str, *, summary: str) -> Memory:
        """校验并保存 front matter 与正文，然后刷新 Registry。"""
        key = key.strip()
        content = content.strip()
        summary = _normalize_summary(summary)
        if not key:
            raise ValueError("Memory key must not be empty.")
        if not content:
            raise ValueError("Memory content must not be empty.")
        if not summary:
            raise ValueError("Memory summary must not be empty.")

        self.memory_dir.mkdir(parents=True, exist_ok=True)
        path = self.memory_dir / _filename_for_key(key)
        metadata = (
            "---\n"
            f"key: {json.dumps(key, ensure_ascii=False)}\n"
            f"summary: {json.dumps(summary, ensure_ascii=False)}\n"
            "---\n"
        )
        write_text(path, f"{metadata}\n{content}\n")
        self.reload()
        return self.memories[key]

    def delete(self, key: str) -> None:
        """由 CLI 显式删除长期记忆；模型没有对应写删除 Tool。"""
        memory = self.get(key)
        memory.path.unlink()
        self.reload()


def _parse_memory(text: str, fallback: str) -> tuple[str, str, str]:
    """解析带 YAML 风格 front matter 的 Memory 文件。

    新格式读取 key、summary、正文；旧格式或损坏头部退化为文件名 key 和
    原始正文，随后 ``reload`` 会用首段生成兼容摘要。
    """
    if text.startswith("---"):
        match = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", text, flags=re.DOTALL)
        if match is not None:
            metadata: dict[str, str] = {}
            for line in match.group(1).splitlines():
                if ":" not in line:
                    continue
                name, raw_value = line.split(":", 1)
                metadata[name.strip()] = _metadata_value(raw_value.strip())
            key = metadata.get("key", fallback).strip()
            summary = metadata.get("summary", "").strip()
            return key, summary, match.group(2).strip()

    lines = text.splitlines()
    if lines and lines[0].startswith("# "):
        key = lines[0][2:].strip()
        content = "\n".join(lines[1:]).strip()
        return key, "", content
    return fallback, "", text.strip()


def _filename_for_key(key: str) -> str:
    """生成可读 slug 加稳定 hash，避免特殊字符和不同 key 文件名碰撞。"""
    slug = re.sub(r"[^A-Za-z0-9_.-]+", "-", key.strip().lower()).strip("-")
    if not slug:
        slug = "memory"
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:8]
    return f"{slug[:48]}-{digest}.md"


def _metadata_value(value: str) -> str:
    """解析 front matter 中可能由 JSON 引号包裹的字符串值。"""
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return value.strip("\"'")
    return str(parsed)


def _normalize_summary(summary: str, limit: int = 240) -> str:
    """把模型摘要压成单行并限制长度，防止目录本身不断膨胀。"""
    normalized = re.sub(r"\s+", " ", summary).strip()
    if len(normalized) <= limit:
        return normalized
    return normalized[: limit - 1].rstrip() + "…"


def _legacy_summary(content: str, limit: int = 160) -> str:
    """为没有 summary 的旧 Memory 取正文首段，仅作只读兼容目录项。"""

    first_paragraph = re.split(r"\n\s*\n", content.strip(), maxsplit=1)[0]
    summary = _normalize_summary(first_paragraph, limit)
    if not summary:
        return "(empty memory)"
    return summary
