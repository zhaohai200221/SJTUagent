"""HTTP Gateway 子包，对外只暴露 FastAPI 应用工厂。"""

from .app import create_app

__all__ = ["create_app"]
