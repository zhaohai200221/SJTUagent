"""把到期任务交给 ClawRuntime 的同步执行辅助函数。"""

from __future__ import annotations

from .store import SchedulerStore


def run_due_tasks(runtime, store: SchedulerStore) -> list[tuple[str, bool, str]]:
    """领取到期任务；等待 Approval 时保留未完成运行记录。

    ``claim``/``release`` 是一对进程内标记，用 finally 配平，保证任务不会因为
    某次异常而永久留在"正在运行"集合里。
    """
    results = []
    for task in store.due():
        # Session 正等待审批时不插入新 user 消息，保持消息协议闭合。
        if runtime.approvals.pending_for_session(task.session_id):
            continue
        try:
            store.claim(task.task_id)
            result = runtime.send_message_result(
                task.content,
                session_id=task.session_id,
                origin_task_id=task.task_id,
            )
            if result.waiting_approval:
                store.record_waiting_approval(task.task_id, result.reply)
                results.append((task.task_id, False, result.reply))
                continue
            store.record_run(task.task_id, True, result.reply)
            results.append((task.task_id, True, result.reply))
        except Exception as exc:
            store.record_run(task.task_id, False, str(exc))
            results.append((task.task_id, False, str(exc)))
        finally:
            store.release(task.task_id)
    return results


def finish_approval_task(store: SchedulerStore, task_id: str, result) -> None:
    """审批续跑完成后收束其所属 Scheduler run。"""

    if (
        task_id
        and not result.waiting_approval
        and store.is_waiting_approval(task_id)
    ):
        store.record_run(task_id, True, result.reply)


def fail_approval_task(store: SchedulerStore, task_id: str, error: Exception) -> None:
    """审批续跑异常时把等待中的 Scheduler run 标记失败。"""
    if task_id and store.is_waiting_approval(task_id):
        store.record_run(task_id, False, str(error))
