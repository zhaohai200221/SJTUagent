from __future__ import annotations

import asyncio
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from sjtuclaw.gateway import create_app
from sjtuclaw.llm import LLMResponse, LLMToolCall
from sjtuclaw.runtime import ClawRuntime
from sjtuclaw.scheduler import (
    SchedulerError,
    SchedulerStore,
    SchedulerWorker,
    run_due_tasks,
)
from .helpers import (
    SequenceLLM,
    build_runtime,
    demo_tool,
    runtime_paths,
    tool_registry,
)


def write_skill(root: Path, name: str = "course-report") -> None:
    directory = root / "skills" / name
    directory.mkdir(parents=True)
    (directory / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: useful skill\n---\n\n"
        "# Instructions\nDo the task.",
        encoding="utf-8",
    )
    resources = directory / "references"
    resources.mkdir()
    (resources / "checklist.md").write_text("check result", encoding="utf-8")


class SkillTests(unittest.TestCase):
    def test_explicit_skill_is_directly_injected_and_recorded(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            write_skill(root)
            llm = SequenceLLM([LLMResponse("report ready")])
            runtime = build_runtime(root, llm)

            result = runtime.send_skill_message(
                "course-report", "write report", "default"
            )

            self.assertEqual(result.reply, "report ready")
            system_prompt = llm.messages[0][0]["content"]
            self.assertIn("<selected_skill", system_prompt)
            self.assertIn("check result", system_prompt)
            self.assertEqual(llm.messages[0][-1]["content"], "write report")
            session = runtime.sessions.get("default")
            self.assertEqual(session.messages[0]["content"], "write report")
            self.assertNotIn("<selected_skill", str(session.messages))
            usage = session.skill_usage[-1]
            self.assertEqual(usage["source"], "explicit")
            self.assertEqual(usage["sessionId"], "default")

    def test_gateway_skill_command_uses_the_shared_runtime_path(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            write_skill(root)
            llm = SequenceLLM([LLMResponse("report ready")])
            runtime = build_runtime(root, llm)
            store = SchedulerStore(root / "data" / "tasks.json")

            with TestClient(create_app(runtime, store, start_scheduler=False)) as client:
                response = client.post(
                    "/api/chat",
                    json={
                        "message": "/skill course-report write report",
                        "session_id": "default",
                    },
                )

            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["reply"], "report ready")
            self.assertEqual(llm.messages[0][-1]["content"], "write report")
            self.assertEqual(
                response.json()["session"]["skillUsage"][-1]["skill"],
                "course-report",
            )

    def test_auto_skill_requires_approval_and_records_reason(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            write_skill(root)
            llm = SequenceLLM(
                [
                    LLMResponse(
                        "",
                        (
                            LLMToolCall(
                                "c1",
                                "load_skill",
                                {"name": "course-report", "reason": "report task"},
                            ),
                        ),
                    ),
                    LLMResponse("used skill"),
                ]
            )
            runtime = build_runtime(root, llm)

            first = runtime.send_message_result("write report", "default")
            self.assertTrue(first.waiting_approval)
            final = runtime.approve(first.pending_approvals[0])

            self.assertEqual(final.reply, "used skill")
            usage = runtime.sessions.get("default").skill_usage[-1]
            self.assertEqual(usage["source"], "auto")
            self.assertEqual(usage["reason"], "report task")

    def test_denied_auto_skill_is_not_recorded_as_used(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            write_skill(root)
            llm = SequenceLLM(
                [
                    LLMResponse(
                        "",
                        (
                            LLMToolCall(
                                "c1",
                                "load_skill",
                                {"name": "course-report", "reason": "report task"},
                            ),
                        ),
                    ),
                    LLMResponse("continued without skill"),
                ]
            )
            runtime = build_runtime(root, llm)

            first = runtime.send_message_result("write report", "default")
            runtime.deny(first.pending_approvals[0], "not now")

            self.assertEqual(runtime.sessions.get("default").skill_usage, [])

    def test_auto_skill_loads_complete_content_without_runtime_clipping(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            write_skill(root)
            long_resource = "A" * 7000 + "MIDDLE_SENTINEL" + "Z" * 7000
            (root / "skills" / "course-report" / "references" / "long.md").write_text(
                long_resource, encoding="utf-8"
            )
            llm = SequenceLLM(
                [
                    LLMResponse(
                        "",
                        (
                            LLMToolCall(
                                "c1",
                                "load_skill",
                                {"name": "course-report", "reason": "report task"},
                            ),
                        ),
                    ),
                    LLMResponse("used complete skill"),
                ]
            )
            runtime = build_runtime(root, llm)

            pending = runtime.send_message_result("write report", "default")
            runtime.approve(pending.pending_approvals[0])

            resumed_messages = llm.messages[1]
            self.assertIn("MIDDLE_SENTINEL", resumed_messages[0]["content"])
            tool_result = next(
                item for item in resumed_messages if item["role"] == "tool"
            )
            self.assertNotIn("MIDDLE_SENTINEL", tool_result["content"])
            self.assertIn('"loaded": true', tool_result["content"])
            self.assertNotIn(
                "MIDDLE_SENTINEL",
                str(runtime.sessions.get("default").messages),
            )


class SchedulerGatewayTests(unittest.TestCase):
    def test_gateway_lists_active_runtime_approval(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            llm = SequenceLLM(
                [
                    LLMResponse(
                        "",
                        (LLMToolCall("call-1", "write_demo", {"path": "a.txt"}),),
                    ),
                    LLMResponse("request denied"),
                ]
            )
            runtime = build_runtime(
                root,
                llm,
                tools=tool_registry(
                    demo_tool(
                        name="write_demo",
                        properties={"path": {"type": "string"}},
                    )
                ),
            )
            pending = runtime.send_message_result("write a file", "default")
            approval_id = pending.pending_approvals[0]
            store = SchedulerStore(root / "data" / "tasks.json")

            with TestClient(create_app(runtime, store, start_scheduler=False)) as client:
                response = client.get("/api/approvals")
                self.assertEqual(response.status_code, 200)
                approval = response.json()["approvals"][0]
                self.assertEqual(approval["approvalId"], approval_id)
                self.assertEqual(approval["tool"], "write_demo")
                self.assertEqual(approval["arguments"], {"path": "a.txt"})
                self.assertEqual(
                    Path(approval["workspace"]), runtime.workspace_for("default")
                )
                denied = client.post(
                    f"/api/approvals/{approval_id}/deny",
                    json={"reason": "test cleanup"},
                )
                self.assertEqual(denied.status_code, 200)

    def test_gateway_workspace_is_scoped_to_the_requested_session(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            workspace_a = root / "workspace-a"
            workspace_b = root / "workspace-b"
            workspace_a.mkdir()
            workspace_b.mkdir()
            nested = workspace_b / "nested"
            nested.mkdir()
            runtime = ClawRuntime(
                SequenceLLM([LLMResponse("unused")]),
                paths=runtime_paths(root),
                workspace=workspace_a,
            )
            store = SchedulerStore(root / "data" / "tasks.json")
            with TestClient(
                create_app(
                    runtime,
                    store,
                    start_scheduler=False,
                )
            ) as client:
                # 新会话延续调用方显式传入的 Workspace，服务端不记录任何选择。
                created = client.post(
                    "/api/sessions", json={"title": "B", "workspace": str(workspace_a)}
                ).json()
                session_b = created["sessionId"]
                self.assertEqual(Path(created["workspace"]), workspace_a.resolve())

                changed = client.post(
                    f"/api/sessions/{session_b}/workspace",
                    json={"path": str(workspace_b)},
                ).json()
                self.assertEqual(changed["sessionId"], session_b)
                self.assertEqual(Path(changed["workspace"]), workspace_b.resolve())

                missing = root / "missing-workspace"
                rejected = client.post(
                    f"/api/sessions/{session_b}/workspace",
                    json={"path": str(missing)},
                )
                self.assertEqual(rejected.status_code, 400)
                self.assertFalse(missing.exists())

                browsed = client.get(
                    f"/api/sessions/{session_b}/workspace/browse"
                ).json()
                self.assertEqual(Path(browsed["current"]), workspace_b.resolve())
                self.assertEqual(Path(browsed["parent"]), root.resolve())
                self.assertEqual(
                    browsed["directories"],
                    [{"name": "nested", "path": str(nested.resolve())}],
                )
                browsed_parent = client.get(
                    f"/api/sessions/{session_b}/workspace/browse",
                    params={"path": str(root)},
                ).json()
                self.assertEqual(Path(browsed_parent["current"]), root.resolve())
                parent_names = {
                    item["name"] for item in browsed_parent["directories"]
                }
                self.assertTrue({"workspace-a", "workspace-b"} <= parent_names)

                # 改一个会话不影响另一个，两个端点各自按 URL 里的 id 作答。
                self.assertEqual(
                    Path(client.get("/api/sessions/default/workspace").json()["workspace"]),
                    workspace_a.resolve(),
                )
                self.assertEqual(
                    Path(client.get("/api/sessions/default").json()["workspace"]),
                    workspace_a.resolve(),
                )

    def test_due_task_uses_runtime_and_records_history(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            runtime = build_runtime(
                root, SequenceLLM([LLMResponse("scheduled result")])
            )
            store = SchedulerStore(root / "data" / "tasks.json")
            task = store.create_once(
                "do scheduled work",
                "default",
                datetime.now(timezone.utc) - timedelta(seconds=1),
            )

            result = run_due_tasks(runtime, store)

            self.assertTrue(result[0][1])
            saved = store.get(task.task_id)
            self.assertEqual(saved.status, "done")
            self.assertEqual(saved.history[-1].result, "scheduled result")
            # 运行结束后内存标记也已经清掉，任务可以再次被领取。
            self.assertFalse(store.is_running(task.task_id))

    def test_only_scheduled_tasks_can_be_cancelled(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            store = SchedulerStore(root / "tasks.json")
            future = datetime.now(timezone.utc) + timedelta(minutes=5)
            scheduled = store.create_once("cancel me", "default", future)

            cancelled = store.cancel(scheduled.task_id)

            self.assertEqual(cancelled.status, "cancelled")

            active = store.create_once("active", "default", future)
            store.claim(active.task_id)
            # 正在执行只体现在内存里，磁盘上仍然是 scheduled。
            self.assertEqual(store.get(active.task_id).status, "scheduled")
            with self.assertRaisesRegex(SchedulerError, "while running"):
                store.cancel(active.task_id)

            store.record_waiting_approval(active.task_id, "approval required")
            store.release(active.task_id)
            with self.assertRaises(SchedulerError):
                store.cancel(active.task_id)
            self.assertEqual(store.get(active.task_id).status, "scheduled")
            self.assertEqual(
                store.display(store.get(active.task_id))["status"],
                "waiting_approval",
            )

            restarted = SchedulerStore(root / "tasks.json")
            self.assertFalse(restarted.is_waiting_approval(active.task_id))
            self.assertEqual(restarted.get(active.task_id).status, "scheduled")
            self.assertEqual(
                restarted.display(restarted.get(active.task_id))["history"][-1][
                    "status"
                ],
                "interrupted",
            )

    def test_only_done_and_cancelled_tasks_can_be_deleted(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            store = SchedulerStore(root / "tasks.json")
            future = datetime.now(timezone.utc) + timedelta(minutes=5)

            done = store.create_once("done", "default", future)
            store.claim(done.task_id)
            store.record_run(done.task_id, True, "finished")
            store.release(done.task_id)
            cancelled = store.create_once("cancelled", "default", future)
            store.cancel(cancelled.task_id)

            self.assertEqual(store.delete(done.task_id).status, "done")
            self.assertEqual(store.delete(cancelled.task_id).status, "cancelled")
            self.assertEqual(store.list(), [])

            scheduled = store.create_once("scheduled", "default", future)
            with self.assertRaisesRegex(SchedulerError, "while scheduled"):
                store.delete(scheduled.task_id)

            running = store.create_once("running", "default", future)
            store.claim(running.task_id)
            with self.assertRaisesRegex(SchedulerError, "while running"):
                store.delete(running.task_id)

            waiting = store.create_once("waiting", "default", future)
            store.claim(waiting.task_id)
            store.record_waiting_approval(waiting.task_id, "approval required")
            store.release(waiting.task_id)
            with self.assertRaisesRegex(SchedulerError, "while waiting_approval"):
                store.delete(waiting.task_id)

    def test_gateway_separates_task_cancellation_and_history_deletion(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            runtime = build_runtime(root, SequenceLLM([LLMResponse("unused")]))
            store = SchedulerStore(root / "data" / "tasks.json")
            future = datetime.now(timezone.utc) + timedelta(minutes=5)
            done = store.create_once("done", "default", future)
            store.claim(done.task_id)
            store.record_run(done.task_id, True, "finished")
            store.release(done.task_id)
            scheduled = store.create_once("scheduled", "default", future)

            with TestClient(create_app(runtime, store, start_scheduler=False)) as client:
                deleted = client.delete(f"/api/tasks/{done.task_id}")
                self.assertEqual(deleted.status_code, 200)
                self.assertEqual(deleted.json(), {"ok": True, "taskId": done.task_id})
                self.assertEqual(len(client.get("/api/tasks").json()["tasks"]), 1)

                rejected = client.delete(f"/api/tasks/{scheduled.task_id}")
                self.assertEqual(rejected.status_code, 400)
                self.assertIn("Only done or cancelled", rejected.json()["detail"])

                cancelled = client.post(f"/api/tasks/{scheduled.task_id}/cancel")
                self.assertEqual(cancelled.status_code, 200)
                self.assertEqual(cancelled.json()["status"], "cancelled")
                removed = client.delete(f"/api/tasks/{scheduled.task_id}")
                self.assertEqual(removed.status_code, 200)
                self.assertEqual(client.get("/api/tasks").json()["tasks"], [])

    def test_interrupted_run_reruns_without_a_repair_pass(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            path = root / "tasks.json"
            store = SchedulerStore(path)
            task = store.create_once(
                "do work",
                "default",
                datetime.now(timezone.utc) - timedelta(seconds=5),
            )
            store.claim(task.task_id)

            # 换一个 Store 读同一个文件，等于进程重启后没有任何修复代码。
            restarted = SchedulerStore(path)

            self.assertEqual(restarted.get(task.task_id).status, "scheduled")
            self.assertEqual(
                [item.task_id for item in restarted.due()], [task.task_id]
            )
            view = restarted.display(restarted.get(task.task_id))
            self.assertEqual(view["status"], "scheduled")
            self.assertEqual(view["history"][0]["status"], "interrupted")
            # 磁盘上从来没有出现过 running。
            self.assertNotIn("running", path.read_text(encoding="utf-8"))

    def test_gateway_exposes_tasks_skills_attachments_and_metadata(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            write_skill(root)
            runtime = build_runtime(root, SequenceLLM([LLMResponse("ok")]))
            store = SchedulerStore(root / "data" / "tasks.json")
            with TestClient(create_app(runtime, store, start_scheduler=False)) as client:
                self.assertEqual(client.get("/").status_code, 200)
                self.assertEqual(client.get("/static/app.js").status_code, 200)
                javascript = client.get("/static/app.js").text
                self.assertIn('task.status === "scheduled"', javascript)
                self.assertEqual(client.get("/static/styles.css").status_code, 200)
                self.assertEqual(client.get("/api/skills").status_code, 200)

                created = client.post(
                    "/api/tasks",
                    json={
                        "schedule": "in 30",
                        "content": "later",
                        "session_id": "default",
                    },
                )
                self.assertEqual(created.status_code, 200)

                upload = client.post(
                    "/api/sessions/default/attachments",
                    files={"file": ("notes.txt", b"hello", "text/plain")},
                )
                self.assertEqual(upload.status_code, 200)
                metadata = client.get(
                    "/api/sessions/default/attachments"
                ).json()["attachments"][0]
                self.assertEqual(metadata["contentType"], "text/plain")
                self.assertIn("uploadedAt", metadata)

    def test_gateway_manages_long_term_memories_without_exposing_list_content(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            runtime = build_runtime(
                root,
                SequenceLLM([LLMResponse("unused")], summary="Prefers Chinese"),
            )
            store = SchedulerStore(root / "data" / "tasks.json")

            with TestClient(create_app(runtime, store, start_scheduler=False)) as client:
                self.assertEqual(client.get("/api/memories").json(), {"memories": []})

                invalid = client.post(
                    "/api/memories", json={"key": "", "content": "ignored"}
                )
                self.assertEqual(invalid.status_code, 400)
                self.assertIn("must not be empty", invalid.json()["detail"])

                created = client.post(
                    "/api/memories",
                    json={
                        "key": "preferred/language",
                        "content": "Use concise Chinese explanations.",
                    },
                )
                self.assertEqual(created.status_code, 200)
                self.assertEqual(created.json()["key"], "preferred/language")
                self.assertEqual(created.json()["summary"], "Prefers Chinese")
                self.assertEqual(
                    created.json()["content"], "Use concise Chinese explanations."
                )

                catalog = client.get("/api/memories").json()["memories"]
                self.assertEqual(
                    catalog,
                    [{"key": "preferred/language", "summary": "Prefers Chinese"}],
                )
                self.assertNotIn("content", catalog[0])

                detail = client.get("/api/memories/preferred%2Flanguage")
                self.assertEqual(detail.status_code, 200)
                self.assertEqual(
                    detail.json()["content"], "Use concise Chinese explanations."
                )

                missing = client.get("/api/memories/missing")
                self.assertEqual(missing.status_code, 404)
                self.assertIn("Unknown memory", missing.json()["detail"])

                deleted = client.delete("/api/memories/preferred%2Flanguage")
                self.assertEqual(deleted.status_code, 200)
                self.assertEqual(
                    deleted.json(), {"ok": True, "key": "preferred/language"}
                )
                self.assertEqual(client.get("/api/memories").json(), {"memories": []})

    def test_gateway_maps_domain_errors_at_one_boundary(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            runtime = build_runtime(root, SequenceLLM([LLMResponse("unused")]))
            store = SchedulerStore(root / "data" / "tasks.json")
            with TestClient(create_app(runtime, store, start_scheduler=False)) as client:
                missing = client.get("/api/sessions/missing")
                self.assertEqual(missing.status_code, 404)
                self.assertIn("Session not found", missing.json()["detail"])

                # 只剩一个会话时不允许删除，前端和 CLI 都不会面对空列表。
                protected = client.delete("/api/sessions/default")
                self.assertEqual(protected.status_code, 400)
                self.assertIn("last remaining", protected.json()["detail"])

                invalid_schedule = client.post(
                    "/api/tasks",
                    json={
                        "schedule": "in nope",
                        "content": "later",
                        "session_id": "default",
                    },
                )
                self.assertEqual(invalid_schedule.status_code, 400)
                self.assertIn("integer", invalid_schedule.json()["detail"])

    def test_gateway_approval_completes_waiting_scheduled_task(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            runtime = build_runtime(
                root,
                SequenceLLM(
                    [
                        LLMResponse("", (LLMToolCall("c1", "write_demo", {}),)),
                        LLMResponse("scheduled final"),
                    ]
                ),
                tools=tool_registry(demo_tool()),
            )
            store = SchedulerStore(root / "data" / "tasks.json")
            task = store.create_once(
                "scheduled write",
                "default",
                datetime.now(timezone.utc) - timedelta(seconds=1),
            )

            run_due_tasks(runtime, store)

            waiting = store.get(task.task_id)
            self.assertEqual(waiting.status, "scheduled")
            self.assertEqual(len(waiting.history), 1)
            self.assertEqual(waiting.history[0].outcome, "")
            self.assertEqual(store.display(waiting)["status"], "waiting_approval")

            restarted_store = SchedulerStore(root / "data" / "tasks.json")
            self.assertEqual(
                [item.task_id for item in restarted_store.due()],
                [task.task_id],
            )
            self.assertEqual(
                restarted_store.display(restarted_store.get(task.task_id))["history"][
                    -1
                ]["status"],
                "interrupted",
            )

            approval = runtime.approvals.list("pending")[0]
            with TestClient(create_app(runtime, store, start_scheduler=False)) as client:
                response = client.post(
                    f"/api/approvals/{approval.approval_id}/approve"
                )
                self.assertEqual(response.status_code, 200)

            saved = store.get(task.task_id)
            self.assertEqual(saved.status, "done")
            self.assertEqual(len(saved.history), 1)
            self.assertEqual(saved.history[0].outcome, "succeeded")
            self.assertEqual(saved.history[-1].result, "scheduled final")


class SchedulerWorkerTests(unittest.IsolatedAsyncioTestCase):
    async def test_worker_continuously_runs_due_tasks(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            runtime = build_runtime(
                root, SequenceLLM([LLMResponse("background result")])
            )
            store = SchedulerStore(root / "data" / "tasks.json")
            task = store.create_once(
                "background",
                "default",
                datetime.now(timezone.utc) - timedelta(seconds=1),
            )
            worker = SchedulerWorker(runtime, store, interval_seconds=0.05)

            await worker.start()
            await asyncio.sleep(0.2)
            await worker.stop()

            self.assertEqual(store.get(task.task_id).status, "done")


if __name__ == "__main__":
    unittest.main()
