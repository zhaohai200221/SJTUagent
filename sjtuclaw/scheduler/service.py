"""由 Gateway lifespan 管理的长期异步 Scheduler Worker。"""

from __future__ import annotations

import asyncio
from contextlib import suppress

from .runner import run_due_tasks
from .store import SchedulerStore


class SchedulerWorker:
    """定时唤醒同步 runner，并支持幂等启动与可等待停止。"""
    def __init__(self, runtime, store: SchedulerStore, interval_seconds: float = 1.0) -> None:
        """绑定共享 Runtime 和 Store，并限制轮询间隔至少 0.1 秒。

        Gateway ``create_app`` 创建 Worker，但只有 lifespan 启动时才真正生成
        asyncio task；普通 CLI 不启动它。
        """
        self.runtime = runtime
        self.store = store
        self.interval_seconds = max(0.1, interval_seconds)
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()

    async def start(self) -> None:
        """创建唯一后台 asyncio task。

        不需要恢复上次中断的运行：被打断的任务在磁盘上依然是 scheduled 且已过期，
        下一次轮询会自然重跑。
        """
        if self._task is not None:
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._run(), name="sjtuclaw-scheduler")

    async def stop(self) -> None:
        """Gateway 关闭时设置停止信号、取消后台任务并等待清理完成。"""
        self._stop.set()
        if self._task is None:
            return
        self._task.cancel()
        with suppress(asyncio.CancelledError):
            await self._task
        self._task = None

    async def _run(self) -> None:
        """在线程中运行同步 Runtime，避免阻塞 FastAPI 事件循环。"""
        while not self._stop.is_set():
            await asyncio.to_thread(run_due_tasks, self.runtime, self.store)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.interval_seconds)
            except TimeoutError:
                pass
