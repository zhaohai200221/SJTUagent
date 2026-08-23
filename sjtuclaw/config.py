"""SJTUClaw 配置加载。

配置优先级为：操作系统环境变量 > 项目根目录 ``.env`` > 代码默认值。
这里只解析最小的 ``KEY=VALUE`` 格式，避免为了三个配置项引入额外依赖。
真实 API Key 只存在于运行环境或未提交的 ``.env`` 中。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
API_BASE_URL = "https://models.sjtu.edu.cn/api/v1"

DEFAULT_MODEL = "deepseek-chat"


class ConfigError(RuntimeError):
    """必需配置缺失或非法时抛出，入口会把它转成可读的启动错误。"""


@dataclass(frozen=True)
class LLMSettings:
    """传给 LLMClient 的不可变配置快照。"""
    api_key: str
    base_url: str = API_BASE_URL
    model: str = DEFAULT_MODEL


def load_settings(model: str | None = None) -> LLMSettings:
    """加载模型配置；显式 ``model`` 参数拥有最高优先级。"""

    env = _load_env()
    api_key = os.getenv("LLM_API_KEY") or env.get("LLM_API_KEY")
    if not api_key:
        raise ConfigError(
            "LLM API key is missing. Set LLM_API_KEY in .env or the environment, "
            "then rerun SJTUClaw."
        )

    base_url = (
        os.getenv("LLM_BASE_URL")
        or env.get("LLM_BASE_URL")
        or API_BASE_URL
    )
    selected_model = model or os.getenv("LLM_MODEL") or env.get("LLM_MODEL") or DEFAULT_MODEL
    return LLMSettings(api_key=api_key, base_url=base_url, model=selected_model)


def _load_env() -> dict[str, str]:
    """读取项目根目录的本地配置；文件不存在时按空配置处理。"""
    path = PROJECT_ROOT / ".env"
    return _parse_env_file(path) if path.exists() else {}


def _parse_env_file(path: Path) -> dict[str, str]:
    """解析简单 dotenv 文件，忽略空行、注释和不含等号的行。"""
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        # 只在第一个等号处分割，保证 URL、Token 等值仍可包含等号。
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            values[key] = value
    return values
