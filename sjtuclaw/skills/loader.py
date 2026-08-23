"""本地 ``skills/<name>/SKILL.md`` 的 Skill Registry。

Registry 阶段只解析名称、描述和资源路径；完整指令与文本资源只在显式选择
或通过 Approval 的自动 load_skill 时进入上下文。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Skill:
    """一个 Skill 的说明、正文、路径和附属资源。"""
    name: str
    description: str
    body: str
    path: Path
    resources: tuple[Path, ...] = ()


class SkillLoader:
    """发现 Skill、生成轻量目录并按名称装载完整内容。"""
    def __init__(self, skills_dir: Path) -> None:
        """绑定项目 Skill 目录并建立名称索引；Runtime 启动时调用。"""
        self.skills_dir = skills_dir
        self.skills: dict[str, Skill] = {}
        self.reload()

    def reload(self) -> None:
        """重新扫描一级 Skill 目录和 assets/references 文件。"""
        self.skills = {}
        if not self.skills_dir.exists():
            return
        for path in sorted(self.skills_dir.glob("*/SKILL.md")):
            body = path.read_text(encoding="utf-8", errors="replace").strip()
            metadata, content = _parse_frontmatter(body)
            name = metadata.get("name") or path.parent.name
            description = metadata.get("description") or "No description."
            self.skills[name] = Skill(
                name=name,
                description=description,
                body=content.strip() or body,
                path=path,
                resources=tuple(
                    resource
                    for folder in (path.parent / "assets", path.parent / "references")
                    if folder.is_dir()
                    for resource in sorted(folder.rglob("*"))
                    if resource.is_file()
                ),
            )

    def descriptions(self) -> str:
        """生成仅含名称与 description 的上下文目录。"""
        self.reload()
        if not self.skills:
            return "(no skills available)"
        return "\n".join(
            f"- {skill.name}: {skill.description}" for skill in self.skills.values()
        )

    def content(self, name: str) -> str:
        """拼接 SKILL.md 和可读取文本资源，供选中后注入。"""
        self.reload()
        skill = self.skills.get(name)
        if skill is None:
            raise KeyError(f"Unknown skill: {name}")
        sections = [skill.body]
        for resource in skill.resources:
            if resource.suffix.lower() not in {".md", ".txt", ".json", ".yaml", ".yml", ".csv"}:
                continue
            content = resource.read_text(encoding="utf-8", errors="replace")
            relative = resource.relative_to(skill.path.parent).as_posix()
            sections.append(f"\n<skill_resource path=\"{relative}\">\n{content}\n</skill_resource>")
        return "\n".join(sections)


def _parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    """拆分 SKILL.md 的简单 front matter 与指令正文。

    Loader 只需要字符串 metadata，不实现完整 YAML；格式不完整时保留全文
    作为正文，让单个 Skill 的头部错误不会阻止其他 Skill 加载。
    """
    if not text.startswith("---"):
        return {}, text
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", text, flags=re.DOTALL)
    if match is None:
        return {}, text
    metadata: dict[str, str] = {}
    for line in match.group(1).splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        metadata[key.strip()] = value.strip().strip("\"'")
    return metadata, match.group(2)
