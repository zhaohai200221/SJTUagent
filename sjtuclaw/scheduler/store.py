"""定时任务、单次运行历史和状态迁移的持久化 Store。

Scheduler 只决定何时触发，任务正文最终仍作为 user message 进入同一个
ClawRuntime。运行历史嵌在任务中，便于一次读取完整状态。

磁盘只保存重启后依然为真的事实：任务排期以及已经结束的运行结果。
"正在运行"和"等待审批"都属于当前进程的 active turn，分别只记在
``SchedulerStore._running`` 与 ``_waiting_approval`` 内存集合里。进程退出后，
未结束的运行自然显示为 interrupted，到期任务可以重新执行。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from ..config import PROJECT_ROOT
from ..storage import read_json, write_json


DEFAULT_TASKS_PATH = PROJECT_ROOT / "runtime_data" / "tasks.json"


class SchedulerError(RuntimeError):
    """时间表达式、任务状态或任务 id 无效。"""
    pass


def _now() -> datetime:
    """Scheduler 内部统一使用带时区 UTC datetime 做比较和计算。"""
    return datetime.now(timezone.utc)


def _now_iso() -> str:
    """生成写入 JSON 的秒级 UTC 字符串。"""
    return _now().isoformat(timespec="seconds")


# 早期版本把 running/interrupted 也写进磁盘。读取旧文件时折算成持久事实：
# running 表示这次运行没有结束，interrupted 表示它最终失败了。
_LEGACY_OUTCOMES = {
    "running": "",
    "waiting_approval": "",
    "interrupted": "failed",
}


@dataclass
class TaskRun:
    """一次实际触发的开始时间、结束时间和最终结果。

    ``outcome`` 为空表示这次运行还没有结束。磁盘上不区分"正在运行"和"被中断"，
    因为那取决于此刻还有没有进程在跑它 —— 由 ``display_status`` 现算。
    """
    run_id: str
    started_at: str
    finished_at: str = ""
    outcome: str = ""
    result: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TaskRun":
        """从 history 恢复一次运行记录，并兼容旧版的 status 字段。"""
        outcome = str(data.get("outcome", data.get("status", "")))
        return cls(
            run_id=str(data.get("runId", "")),
            started_at=str(data.get("startedAt", "")),
            finished_at=str(data.get("finishedAt", "")),
            outcome=_LEGACY_OUTCOMES.get(outcome, outcome),
            result=str(data.get("result", "")),
        )

    def to_dict(self) -> dict[str, Any]:
        """序列化一次触发记录，嵌入所属任务的 history。"""
        return {
            "runId": self.run_id,
            "startedAt": self.started_at,
            "finishedAt": self.finished_at,
            "outcome": self.outcome,
            "result": self.result,
        }

    def display_status(self, *, running: bool) -> str:
        """给 CLI 和前端看的状态；只有这里会说出 running 或 interrupted。"""
        if self.outcome:
            return self.outcome
        return "running" if running else "interrupted"


@dataclass
class ScheduledTask:
    """一次性或固定间隔任务及其全部运行历史。

    ``status`` 只取重启后依然为真的值：``scheduled``、``done``、``failed``、
    ``cancelled``。任务正在执行或等待审批时，磁盘上仍是 ``scheduled``；
    当前进程的 SchedulerStore 用内存集合补充展示状态。
    """
    task_id: str
    content: str
    session_id: str
    next_run_at: str
    kind: str = "once"
    interval_seconds: int | None = None
    status: str = "scheduled"
    created_at: str = field(default_factory=_now_iso)
    updated_at: str = field(default_factory=_now_iso)
    history: list[TaskRun] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ScheduledTask":
        """从 tasks.json 恢复任务及全部运行历史。"""
        history = [TaskRun.from_dict(item) for item in data.get("history", [])]
        status = str(data.get("status", "scheduled"))
        # 旧文件可能留下 running/waiting_approval；两者都依赖已经消失的进程内
        # 执行上下文，读取时恢复为 scheduled，让到期任务可以重新执行。
        if status in {"running", "waiting_approval"}:
            status = "scheduled"
        return cls(
            task_id=str(data["taskId"]),
            content=str(data["content"]),
            session_id=str(data["sessionId"]),
            next_run_at=str(data["nextRunAt"]),
            kind=str(data.get("kind", "once")),
            interval_seconds=data.get("intervalSeconds"),
            status=status,
            created_at=str(data.get("createdAt", _now_iso())),
            updated_at=str(data.get("updatedAt", _now_iso())),
            history=history,
        )

    def to_dict(self) -> dict[str, Any]:
        """转换为持久化和 Gateway 返回共用的任务结构。"""
        return {
            "taskId": self.task_id,
            "content": self.content,
            "sessionId": self.session_id,
            "nextRunAt": self.next_run_at,
            "kind": self.kind,
            "intervalSeconds": self.interval_seconds,
            "status": self.status,
            "createdAt": self.created_at,
            "updatedAt": self.updated_at,
            "history": [item.to_dict() for item in self.history],
        }

    def touch(self) -> None:
        """任务状态、下次时间或 history 变化后刷新更新时间。"""
        self.updated_at = _now_iso()


class SchedulerStore:
    """持久化任务事实，并在内存维护 active run 的临时状态。"""
    def __init__(self, path: Path = DEFAULT_TASKS_PATH) -> None:
        """绑定 tasks.json；Gateway 与 CLI 必须使用同一 RuntimePaths 路径。"""
        self.path = path
        # 本进程正在执行的任务 id。进程结束即消失，因此磁盘上永远不会残留
        # 一条声称自己在运行的记录。
        self._running: set[str] = set()
        self._waiting_approval: set[str] = set()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self._save_all([])

    def is_running(self, task_id: str) -> bool:
        """任务是否正在本进程执行；这是内存状态，不落盘。"""
        return task_id in self._running

    def is_waiting_approval(self, task_id: str) -> bool:
        """任务是否暂停在本进程的 Approval turn；这是内存状态。"""
        return task_id in self._waiting_approval

    def display(self, task: ScheduledTask) -> dict[str, Any]:
        """展示用结构：与磁盘格式的唯一区别是把 running 算了出来。

        Gateway 的任务 payload 和 CLI 的任务列表都用它，因此"正在运行"这件事
        只在这一处从内存状态推导，不会被写回任何文件。
        """
        running = self.is_running(task.task_id)
        waiting = self.is_waiting_approval(task.task_id)
        data = task.to_dict()
        if waiting:
            data["status"] = "waiting_approval"
        elif running:
            data["status"] = "running"
        else:
            data["status"] = task.status
        last = len(task.history) - 1
        data["history"] = [
            {
                **run.to_dict(),
                "status": (
                    "waiting_approval"
                    if waiting and index == last and not run.outcome
                    else run.display_status(running=running and index == last)
                ),
            }
            for index, run in enumerate(task.history)
        ]
        return data

    def list(self) -> list[ScheduledTask]:
        """Gateway、CLI 和测试读取按下次执行时间排序的最新任务快照。"""
        return sorted(self._load_all(), key=lambda task: task.next_run_at)

    def get(self, task_id: str) -> ScheduledTask:
        """按 id 查找最新的持久化任务快照。"""
        for task in self._load_all():
            if task.task_id == task_id:
                return task
        raise SchedulerError(f"Task not found: {task_id}")

    def create_once(self, content: str, session_id: str, run_at: datetime) -> ScheduledTask:
        """创建只执行一次的任务；入口已经把表达式解析为 datetime。"""
        return self._create(
            content=content,
            session_id=session_id,
            next_run_at=run_at,
            kind="once",
            interval_seconds=None,
        )

    def create_periodic(
        self, content: str, session_id: str, interval_seconds: int
    ) -> ScheduledTask:
        """创建固定秒数间隔任务，首次运行安排在当前时间加 interval。"""
        if interval_seconds <= 0:
            raise SchedulerError("Interval must be positive.")
        return self._create(
            content=content,
            session_id=session_id,
            next_run_at=_now() + timedelta(seconds=interval_seconds),
            kind="periodic",
            interval_seconds=interval_seconds,
        )

    def cancel(self, task_id: str) -> ScheduledTask:
        """仅允许取消尚未领取的 scheduled 任务。

        正在执行或 waiting_approval 表示执行已经开始，此时取消会让副作用结果
        不确定，因此 Gateway 和 CLI 都会收到明确 SchedulerError。
        """
        tasks = self._load_all()
        for task in tasks:
            if task.task_id == task_id:
                if self.is_running(task_id):
                    raise SchedulerError(
                        f"Task {task_id} cannot be cancelled while running. "
                        "Wait for the current run to finish."
                    )
                if self.is_waiting_approval(task_id):
                    raise SchedulerError(
                        f"Task {task_id} cannot be cancelled while waiting_approval. "
                        "Resolve the active run first."
                    )
                if task.status != "scheduled":
                    raise SchedulerError(
                        f"Task {task_id} cannot be cancelled while "
                        f"{task.status}. Resolve the active run first."
                    )
                task.status = "cancelled"
                task.touch()
                self._save_all(tasks)
                return task
        raise SchedulerError(f"Task not found: {task_id}")

    def delete(self, task_id: str) -> ScheduledTask:
        """永久删除已经结束的任务记录。

        删除与取消是两个独立动作：scheduled 任务必须先取消，当前进程中正在
        运行或等待审批的任务也不能删除。只有 done 和 cancelled 记录属于可以
        安全清理的历史数据。
        """
        tasks = self._load_all()
        for index, task in enumerate(tasks):
            if task.task_id != task_id:
                continue
            display_status = self.display(task)["status"]
            if display_status not in {"done", "cancelled"}:
                raise SchedulerError(
                    f"Task {task_id} cannot be deleted while {display_status}. "
                    "Only done or cancelled tasks can be deleted."
                )
            deleted = tasks.pop(index)
            self._save_all(tasks)
            return deleted
        raise SchedulerError(f"Task not found: {task_id}")

    def due(self, now: datetime | None = None) -> list[ScheduledTask]:
        """只返回 scheduled、到期且本进程尚未领取的任务快照。"""
        now = now or _now()
        tasks = []
        for task in self._load_all():
            if (
                task.status != "scheduled"
                or self.is_running(task.task_id)
                or self.is_waiting_approval(task.task_id)
            ):
                continue
            if _parse_time(task.next_run_at) <= now:
                tasks.append(task)
        return tasks

    def record_run(self, task_id: str, ok: bool, result: str) -> ScheduledTask:
        """完成当前 TaskRun，并计算一次性或周期任务的后续状态。

        Runner 正常结束、捕获失败和 Approval 后续完成都使用此入口。周期任务
        按“完成时间 + interval”重新排期，一次性任务进入 done 或 failed。
        """
        tasks = self._load_all()
        task = self._find(tasks, task_id)
        finished = _now()
        run = self._open_run(task)
        if run is None:
            run = TaskRun(
                run_id=f"run_{uuid4().hex[:8]}",
                started_at=task.updated_at,
            )
            task.history.append(run)
        run.finished_at = finished.isoformat(timespec="seconds")
        run.outcome = "succeeded" if ok else "failed"
        run.result = result
        if task.kind == "periodic" and task.interval_seconds:
            task.next_run_at = (
                finished + timedelta(seconds=task.interval_seconds)
            ).isoformat(timespec="seconds")
            task.status = "scheduled"
        else:
            task.status = "done" if ok else "failed"
        task.touch()
        self._save_all(tasks)
        self._waiting_approval.discard(task_id)
        return task

    def claim(self, task_id: str) -> ScheduledTask:
        """领取一个到期任务：写入一条未结束的运行记录，并在内存里标记正在执行。

        磁盘上任务仍是 ``scheduled``，只有本进程的 ``_running`` 知道它正在跑，
        所以进程中途退出后不需要任何修复：任务依然到期，下次直接重跑。
        """
        tasks = self._load_all()
        task = self._find(tasks, task_id)
        if (
            task.status != "scheduled"
            or self.is_running(task_id)
            or self.is_waiting_approval(task_id)
        ):
            raise SchedulerError(f"Task is not scheduled: {task_id}")
        task.history.append(
            TaskRun(
                run_id=f"run_{uuid4().hex[:8]}",
                started_at=_now_iso(),
            )
        )
        task.touch()
        self._save_all(tasks)
        self._running.add(task_id)
        return task

    def release(self, task_id: str) -> None:
        """执行结束后取消内存标记；由 Runner 在 finally 中调用，可重复调用。"""
        self._running.discard(task_id)

    def record_waiting_approval(self, task_id: str, result: str) -> ScheduledTask:
        """把已启动运行在本进程内标记为 waiting_approval。

        持久化任务仍为 scheduled、run outcome 仍为空。进程退出会同时丢失
        Runtime 的 PendingTurn 和这里的等待标记，下一次启动便把旧 run 视为
        interrupted，并让已到期任务重新执行。
        """
        tasks = self._load_all()
        task = self._find(tasks, task_id)
        run = self._open_run(task)
        if run is None:
            raise SchedulerError(f"Task has no active run: {task_id}")
        run.result = result
        task.touch()
        self._save_all(tasks)
        self._waiting_approval.add(task_id)
        return task

    @staticmethod
    def _find(tasks: list[ScheduledTask], task_id: str) -> ScheduledTask:
        """在任务快照中查找对象，供后续修改和保存。"""
        for task in tasks:
            if task.task_id == task_id:
                return task
        raise SchedulerError(f"Task not found: {task_id}")

    @staticmethod
    def _open_run(task: ScheduledTask) -> TaskRun | None:
        """返回最后一条尚未结束的运行记录；没有则返回 None。

        "尚未结束"就是 ``finished_at`` 为空，既包含正在执行，也包含停在
        waiting_approval 上等用户决定的那条；后者的等待状态仅存在于内存。
        """
        if task.history and not task.history[-1].finished_at:
            return task.history[-1]
        return None

    def _create(
        self,
        *,
        content: str,
        session_id: str,
        next_run_at: datetime,
        kind: str,
        interval_seconds: int | None,
    ) -> ScheduledTask:
        """完成两种任务共用的校验、构造、追加和保存。"""
        content = content.strip()
        if not content:
            raise SchedulerError("Task content must not be empty.")
        tasks = self._load_all()
        task = ScheduledTask(
            task_id=f"task_{uuid4().hex[:8]}",
            content=content,
            session_id=session_id,
            next_run_at=next_run_at.astimezone(timezone.utc).isoformat(timespec="seconds"),
            kind=kind,
            interval_seconds=interval_seconds,
        )
        tasks.append(task)
        self._save_all(tasks)
        return task

    def _load_all(self) -> list[ScheduledTask]:
        """读取 tasks.json，并把损坏或顶层类型错误转换为领域异常。"""
        try:
            data = read_json(self.path, label="Task file")
        except ValueError as exc:
            raise SchedulerError(f"Task file is damaged: {self.path}") from exc
        if not isinstance(data, list):
            raise SchedulerError("Task file must contain a list.")
        return [ScheduledTask.from_dict(item) for item in data]

    def _save_all(self, tasks: list[ScheduledTask]) -> None:
        """保存完整任务列表。"""
        write_json(self.path, [task.to_dict() for task in tasks])


def parse_schedule(text: str) -> tuple[str, datetime | int]:
    """解析 Gateway/CLI 接收的 ``in N``、``every N`` 或 ISO 时间。

    返回 kind 与 datetime/int，使入口只负责选择 create_once 或
    create_periodic，不重复处理时间格式与未来时间校验。
    """
    text = text.strip()
    if text.startswith("in "):
        seconds = _parse_seconds(text[3:], "Delay")
        if seconds <= 0:
            raise SchedulerError("Delay must be positive.")
        return "once", _now() + timedelta(seconds=seconds)
    if text.startswith("every "):
        seconds = _parse_seconds(text[6:], "Interval")
        if seconds <= 0:
            raise SchedulerError("Interval must be positive.")
        return "periodic", seconds
    value = _parse_time(text)
    if value <= _now():
        raise SchedulerError("One-time task must be scheduled in the future.")
    return "once", value


def _parse_seconds(text: str, label: str) -> int:
    """把数字格式错误也收束为 Scheduler 领域异常。"""
    try:
        return int(text.strip())
    except ValueError as exc:
        raise SchedulerError(f"{label} must be an integer number of seconds.") from exc


def _parse_time(text: str) -> datetime:
    """解析 ISO 时间、补齐缺失时区并统一转换为 UTC。"""
    try:
        value = datetime.fromisoformat(text)
    except ValueError as exc:
        raise SchedulerError(
            "Time must be ISO format, 'in <seconds>', or 'every <seconds>'."
        ) from exc
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)
