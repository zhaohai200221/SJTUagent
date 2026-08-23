"""Skill Registry 子包，对外导出 Skill 元数据和本地 Loader。"""

from .loader import Skill, SkillLoader

__all__ = ["Skill", "SkillLoader"]
