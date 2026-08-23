from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from sjtuclaw.llm import LLMResponse, LLMToolCall
from sjtuclaw.runtime import ClawRuntime, RuntimeConfig
from sjtuclaw.sessions import SessionStore, SessionStoreError
from sjtuclaw.tools import SafetyLevel, ToolResult
from sjtuclaw.workspace import WorkspaceError
from sjtuclaw.context import (
    CompactionConfig,
    ContextBuilder,
    build_summary_messages,
    split_for_compaction,
)

from .helpers import (
    SequenceLLM,
    build_runtime,
    demo_tool,
    runtime_paths,
    tool_registry,
)


class RuntimeTests(unittest.TestCase):
    def test_context_requires_real_tool_call_before_approval_message(self):
        builder = ContextBuilder(system_prompt="base", tool_docs="- write_demo()")
        messages = builder.build([], workspace_path="C:\\workspace")
        system_prompt = messages[0]["content"] or ""

        self.assertIn("call the tool immediately", system_prompt)
        self.assertIn("never invent, guess, or print a placeholder approval id", system_prompt)
        self.assertIn("Runtime handles the approval boundary", system_prompt)

    def test_each_session_uses_its_own_workspace(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            workspace_a = root / "workspace-a"
            workspace_b = root / "workspace-b"
            workspace_a.mkdir()
            workspace_b.mkdir()
            (workspace_a / "marker.txt").write_text("FROM_A", encoding="utf-8")
            (workspace_b / "marker.txt").write_text("FROM_B", encoding="utf-8")
            llm = SequenceLLM(
                [
                    LLMResponse("", (LLMToolCall("a1", "read_file", {"path": "marker.txt"}),)),
                    LLMResponse("read A"),
                    LLMResponse("", (LLMToolCall("b1", "read_file", {"path": "marker.txt"}),)),
                    LLMResponse("read B"),
                ]
            )
            runtime = ClawRuntime(
                llm, paths=runtime_paths(root), workspace=workspace_a
            )
            session_b = runtime.create_session("B")
            runtime.set_workspace(workspace_b, session_b.session_id)

            runtime.send_message_result("read marker", "default")
            runtime.send_message_result("read marker", session_b.session_id)

            self.assertEqual(runtime.workspace_for("default"), workspace_a.resolve())
            self.assertEqual(runtime.workspace_for(session_b.session_id), workspace_b.resolve())
            result_a = next(
                item["content"]
                for item in runtime.sessions.get("default").messages
                if item["role"] == "tool"
            )
            result_b = next(
                item["content"]
                for item in runtime.sessions.get(session_b.session_id).messages
                if item["role"] == "tool"
            )
            self.assertIn("FROM_A", result_a)
            self.assertIn("FROM_B", result_b)

    def test_startup_workspace_only_seeds_new_sessions(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            workspace_a = root / "workspace-a"
            workspace_b = root / "workspace-b"
            workspace_a.mkdir()
            workspace_b.mkdir()
            first = ClawRuntime(
                SequenceLLM([]), paths=runtime_paths(root), workspace=workspace_a
            )
            session_a = first.create_session("A")
            first.close()

            second = ClawRuntime(
                SequenceLLM([]), paths=runtime_paths(root), workspace=workspace_b
            )
            session_b = second.create_session("B")

            # 启动参数只决定新会话的默认目录，不会改写任何已有会话。
            self.assertEqual(
                second.workspace_for(session_a.session_id), workspace_a.resolve()
            )
            self.assertEqual(
                second.workspace_for(session_b.session_id), workspace_b.resolve()
            )
            second.close()

    def test_approval_executes_and_resumes_llm(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            llm = SequenceLLM(
                [
                    LLMResponse("", (LLMToolCall("call-1", "write_demo", {}),)),
                    LLMResponse("continued after approval"),
                ]
            )
            runtime = build_runtime(root, llm, tools=tool_registry(demo_tool()))

            pending = runtime.send_message_result("do it", "default")

            self.assertTrue(pending.waiting_approval)
            waiting_messages = runtime.sessions.get("default").messages
            self.assertEqual(
                [item["role"] for item in waiting_messages], ["user"]
            )

            result = runtime.approve(pending.pending_approvals[0])

            self.assertEqual(result.reply, "continued after approval")
            self.assertEqual(runtime.approvals.list_active(), [])
            self.assertEqual(llm.calls, 2)
            saved = runtime.sessions.get("default").messages
            self.assertEqual(saved[-1]["content"], "continued after approval")
            self.assertEqual(
                [item["role"] for item in saved],
                ["user", "assistant", "tool", "assistant"],
            )
            self.assertEqual(saved[2]["tool_call_id"], "call-1")

    def test_session_waits_for_pending_approval(self):
        with tempfile.TemporaryDirectory() as raw:
            llm = SequenceLLM([LLMResponse("", (LLMToolCall("c1", "write_demo", {}),))])
            runtime = build_runtime(
                Path(raw), llm, tools=tool_registry(demo_tool())
            )

            first = runtime.send_message_result("write", "default")
            second = runtime.send_message_result("new message", "default")

            self.assertEqual(first.pending_approvals, second.pending_approvals)
            self.assertEqual(llm.calls, 1)

    def test_session_cannot_change_workspace_while_approval_is_pending(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            runtime = build_runtime(
                root,
                SequenceLLM([LLMResponse("", (LLMToolCall("c1", "write_demo", {}),))]),
                tools=tool_registry(demo_tool()),
            )
            runtime.send_message_result("write", "default")

            with self.assertRaisesRegex(WorkspaceError, "pending approvals"):
                runtime.set_workspace(root / "other", "default")

    def test_session_workspace_must_already_exist(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            runtime = build_runtime(root, SequenceLLM([]))
            missing = root / "missing-workspace"

            with self.assertRaisesRegex(WorkspaceError, "does not exist"):
                runtime.set_workspace(missing, "default")

            self.assertFalse(missing.exists())

    def test_default_shell_tools_do_not_share_processes_between_sessions(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            workspace = root / "workspace"
            workspace.mkdir()
            set_command = "set CLAW_SESSION_TEST=kept" if os.name == "nt" else "export CLAW_SESSION_TEST=kept"
            probe_command = "echo %CLAW_SESSION_TEST%" if os.name == "nt" else "echo $CLAW_SESSION_TEST"
            llm = SequenceLLM(
                [
                    LLMResponse("", (LLMToolCall("a1", "new_shell", {}),)),
                    LLMResponse("shell ready"),
                    LLMResponse("", (LLMToolCall("a2", "run_command", {"command": set_command}),)),
                    LLMResponse("state set"),
                    LLMResponse("", (LLMToolCall("b1", "run_command", {"command": probe_command}),)),
                    LLMResponse("session checked"),
                ]
            )
            runtime = ClawRuntime(llm, paths=runtime_paths(root), workspace=workspace)

            start = runtime.send_message_result("start shell", "default")
            runtime.approve(start.pending_approvals[0])
            set_state = runtime.send_message_result("set shell state", "default")
            runtime.approve(set_state.pending_approvals[0])

            session_b = runtime.sessions.create("B")
            probe = runtime.send_message_result("check shell state", session_b.session_id)
            runtime.approve(probe.pending_approvals[0])
            observation = next(
                message
                for message in runtime.sessions.get(session_b.session_id).messages
                if message["role"] == "tool"
            )
            result = json.loads(observation["content"])

            self.assertFalse(result["ok"])
            self.assertIn("new_shell", result["error"])
            runtime.close()

    def test_user_message_is_durable_when_llm_call_fails(self):
        with tempfile.TemporaryDirectory() as raw:
            runtime = build_runtime(
                Path(raw),
                SequenceLLM([RuntimeError("llm unavailable")]),
                tools=tool_registry(),
            )

            with self.assertRaisesRegex(RuntimeError, "llm unavailable"):
                runtime.send_message_result("keep this request", "default")

            # LLM 调用失败前用户消息已经落盘，请求不会凭空消失。
            self.assertEqual(
                runtime.sessions.get("default").messages,
                [{"role": "user", "content": "keep this request"}],
            )

    def test_multiple_approvals_resume_only_after_last_decision(self):
        with tempfile.TemporaryDirectory() as raw:
            seen = []
            llm = SequenceLLM(
                [
                    LLMResponse(
                        "",
                        (
                            LLMToolCall("c1", "write_demo", {"value": 1}),
                            LLMToolCall("c2", "write_demo", {"value": 2}),
                        ),
                    ),
                    LLMResponse("all approved"),
                ]
            )
            runtime = build_runtime(
                Path(raw),
                llm,
                tools=tool_registry(
                    demo_tool(
                        properties={"value": {"type": "integer"}},
                        handler=lambda a: seen.append(a["value"])
                        or ToolResult.success(),
                    )
                ),
            )

            first = runtime.send_message_result("two writes", "default")
            middle = runtime.approve(first.pending_approvals[0])

            # 同一批里还有未决定的审批，所以 turn 不能继续。
            self.assertTrue(middle.waiting_approval)
            self.assertEqual(
                runtime.approvals.get(first.pending_approvals[0]).status, "approved"
            )
            self.assertEqual(
                runtime.approvals.get(first.pending_approvals[1]).status, "pending"
            )
            self.assertEqual(llm.calls, 1)
            self.assertEqual(seen, [])
            self.assertEqual(
                [item["role"] for item in runtime.sessions.get("default").messages],
                ["user"],
            )

            final = runtime.approve(first.pending_approvals[1])

            self.assertEqual(final.reply, "all approved")
            self.assertEqual(runtime.approvals.list(), [])
            self.assertEqual(seen, [1, 2])
            saved = runtime.sessions.get("default").messages
            self.assertEqual(
                [item["role"] for item in saved],
                ["user", "assistant", "tool", "tool", "assistant"],
            )
            self.assertEqual(
                [item["tool_call_id"] for item in saved if item["role"] == "tool"],
                ["c1", "c2"],
            )

    def test_new_approval_can_be_created_after_resuming_a_turn(self):
        with tempfile.TemporaryDirectory() as raw:
            llm = SequenceLLM(
                [
                    LLMResponse("", (LLMToolCall("c1", "write_demo", {}),)),
                    LLMResponse("", (LLMToolCall("c2", "write_demo", {}),)),
                    LLMResponse("finished"),
                ]
            )
            runtime = build_runtime(
                Path(raw), llm, tools=tool_registry(demo_tool())
            )

            first = runtime.send_message_result("two sequential writes", "default")
            second = runtime.approve(first.pending_approvals[0])
            self.assertTrue(second.waiting_approval)
            self.assertEqual(
                [item.approval_id for item in runtime.approvals.list_active()],
                list(second.pending_approvals),
            )
            final = runtime.approve(second.pending_approvals[0])

            self.assertEqual(final.reply, "finished")
            self.assertEqual(llm.calls, 3)

    def test_pending_approval_disappears_cleanly_after_runtime_restart(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            tools = tool_registry(demo_tool())
            first_runtime = build_runtime(
                root,
                SequenceLLM(
                    [LLMResponse("", (LLMToolCall("c1", "write_demo", {}),))]
                ),
                tools=tools,
            )

            pending = first_runtime.send_message_result("unfinished write", "default")
            self.assertTrue(pending.waiting_approval)
            self.assertEqual(
                first_runtime.sessions.get("default").messages,
                [{"role": "user", "content": "unfinished write"}],
            )
            first_runtime.close()

            restarted = build_runtime(
                root,
                SequenceLLM([LLMResponse("new turn works")]),
                tools=tools,
            )
            self.assertEqual(restarted.approvals.list_active(), [])
            self.assertFalse((root / "data" / "approvals.json").exists())

            result = restarted.send_message_result("continue normally", "default")

            self.assertEqual(result.reply, "new turn works")
            self.assertEqual(
                [item["role"] for item in restarted.sessions.get("default").messages],
                ["user", "user", "assistant"],
            )
            restarted.close()

    def test_tool_batch_over_five_is_rejected_without_execution(self):
        with tempfile.TemporaryDirectory() as raw:
            seen = []
            probe = demo_tool(
                "probe",
                safety_level=SafetyLevel.READ_ONLY,
                properties={"i": {"type": "integer"}},
                handler=lambda a: seen.append(a["i"]) or ToolResult.success(),
            )
            calls = tuple(LLMToolCall(f"c{i}", "probe", {"i": i}) for i in range(6))
            llm = SequenceLLM([LLMResponse("", calls), LLMResponse("recovered")])
            runtime = build_runtime(Path(raw), llm, tools=tool_registry(probe))

            result = runtime.send_message_result("probe", "default")

            # 整批超过上限时一个都不执行，模型只拿到失败 observation。
            self.assertEqual(seen, [])
            self.assertEqual(result.reply, "recovered")

    def test_compaction_success_is_reported_and_failure_preserves_history(self):
        with tempfile.TemporaryDirectory() as raw:
            config = RuntimeConfig(
                compaction=CompactionConfig(
                    max_active_messages=2,
                    keep_recent_messages=1,
                    max_active_chars=100000,
                )
            )
            history = [
                {"role": "user", "content": "a"},
                {"role": "assistant", "content": "b"},
                {"role": "user", "content": "c"},
            ]
            runtime = build_runtime(
                Path(raw),
                SequenceLLM([LLMResponse("final")], summary="compact summary"),
                tools=tool_registry(),
                config=config,
            )
            runtime.sessions.append_messages("default", history)

            result = runtime.send_message_result("d", "default")

            self.assertEqual(result.compaction_summary, "compact summary")
            self.assertEqual(
                runtime.sessions.get("default").summary, "compact summary"
            )

        with tempfile.TemporaryDirectory() as raw:
            # 摘要生成失败时保留原始活动历史，不能既丢消息又没有摘要。
            runtime = build_runtime(
                Path(raw),
                SequenceLLM(
                    [LLMResponse("final")], summary=RuntimeError("summary failed")
                ),
                tools=tool_registry(),
                config=config,
            )
            runtime.sessions.append_messages("default", history)

            runtime.send_message_result("d", "default")

            session = runtime.sessions.get("default")
            self.assertEqual(session.messages[:3], history)
            self.assertEqual(session.archived_messages, [])

    def test_compaction_does_not_split_native_tool_protocol(self):
        messages = [
            {"role": "user", "content": "do work"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "c1",
                        "type": "function",
                        "function": {"name": "probe", "arguments": "{}"},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "c1", "name": "probe", "content": "{}"},
            {"role": "assistant", "content": "done"},
        ]

        older, recent = split_for_compaction(
            messages, CompactionConfig(keep_recent_messages=2)
        )

        # keep_recent=2 会落在 tool_calls 和它的 observation 之间，切分点必须往前移。
        self.assertEqual([item["role"] for item in older], ["user"])
        self.assertEqual(
            [item["role"] for item in recent], ["assistant", "tool", "assistant"]
        )

    def test_compaction_prompt_keeps_complete_older_history(self):
        middle = "MIDDLE_SENTINEL"
        content = "A" * 13000 + middle + "Z" * 13000

        prompt = build_summary_messages(
            [{"role": "user", "content": content}],
            existing_summary="previous summary",
            summary_limit=5000,
        )

        self.assertIn(middle, prompt[-1]["content"])
        self.assertNotIn("[truncated", prompt[-1]["content"])

    def test_save_memory_is_not_exposed_to_model(self):
        with tempfile.TemporaryDirectory() as raw:
            runtime = build_runtime(Path(raw), SequenceLLM([LLMResponse("ok")]))

            # save_memory 只能由 CLI 命令触发，不进入模型可见的 Tool 集合。
            self.assertIsNone(runtime.tools_for("default").get("save_memory"))
            self.assertIsNotNone(runtime.tools_for("default").get("read_memory"))

    def test_memory_catalog_uses_summary_and_tool_loads_full_content(self):
        with tempfile.TemporaryDirectory() as raw:
            llm = SequenceLLM(
                [
                    LLMResponse(
                        "", (LLMToolCall("m1", "read_memory", {"key": "preference"}),)
                    ),
                    LLMResponse("memory loaded"),
                ]
            )
            runtime = build_runtime(Path(raw), llm)
            runtime.memory_loader.save(
                "preference",
                "User prefers concise Chinese replies.\n\nFULL_MEMORY_SENTINEL",
                summary="User prefers concise Chinese replies.",
            )

            runtime.send_message_result("hello", "default")

            # 稳定上下文只带摘要，正文要模型显式调用 read_memory 才拿到。
            system = llm.messages[0][0]["content"]
            self.assertIn("preference", system)
            self.assertIn("User prefers concise Chinese replies.", system)
            self.assertNotIn("FULL_MEMORY_SENTINEL", system)
            tool_message = next(
                item for item in llm.messages[1] if item["role"] == "tool"
            )
            self.assertIn(
                "FULL_MEMORY_SENTINEL",
                json.loads(tool_message["content"])["content"],
            )

    def test_manual_memory_save_generates_and_persists_summary(self):
        with tempfile.TemporaryDirectory() as raw:
            runtime = build_runtime(
                Path(raw),
                SequenceLLM([], summary="User prefers concise Chinese replies."),
            )

            saved = runtime.save_memory(
                "preference",
                "The complete preference has more details than its catalog summary.",
            )
            runtime.memory_loader.reload()
            loaded = runtime.memory_loader.memories["preference"]

            self.assertEqual(saved.summary, "User prefers concise Chinese replies.")
            self.assertEqual(loaded.summary, saved.summary)
            self.assertIn(
                'summary: "User prefers concise Chinese replies."',
                saved.path.read_text(encoding="utf-8"),
            )

    def test_tool_safety_level_drives_approval(self):
        tool = demo_tool(safety_level=SafetyLevel.WRITE)

        self.assertEqual(tool.safety_level, SafetyLevel.WRITE)
        self.assertTrue(tool.requires_approval)

    def test_damaged_session_file_reports_error(self):
        with tempfile.TemporaryDirectory() as raw:
            store = SessionStore(Path(raw) / "sessions")
            (store.root / "default.json").write_text("{", encoding="utf-8")
            with self.assertRaisesRegex(SessionStoreError, "damaged"):
                store.get("default")

    def test_old_session_is_migrated_to_a_bound_workspace(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            workspace = root / "workspace"
            store = SessionStore(root / "sessions", default_workspace=workspace)
            path = store.root / "default.json"
            data = json.loads(path.read_text(encoding="utf-8"))
            data.pop("workspace")
            path.write_text(json.dumps(data), encoding="utf-8")

            session = store.get("default")

            self.assertEqual(Path(session.workspace), workspace.resolve())
            migrated = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(Path(migrated["workspace"]), workspace.resolve())

    def test_attachment_copy_is_bound_to_active_session(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            llm = SequenceLLM(
                [
                    LLMResponse(
                        "",
                        (
                            LLMToolCall(
                                "c1",
                                "copy_attachment_to_workspace",
                                {
                                    "attachment_name": "notes.txt",
                                    "target_path": "copied.txt",
                                },
                            ),
                        ),
                    ),
                    LLMResponse("copy attempted"),
                ]
            )
            runtime = build_runtime(root, llm)

            # 附件属于 A，但请求发生在 B 的回合里。
            session_a = runtime.sessions.create("A")
            source = runtime.attachment_store.allocate(
                session_a.session_id, "notes.txt"
            )
            source.write_text("A secret")
            runtime.attachment_store.record(
                session_a.session_id, source, content_type="text/plain"
            )
            session_b = runtime.sessions.create("B")

            schema = (
                runtime.tools_for("default")
                .get("copy_attachment_to_workspace")
                .schema
            )
            # Session 不是模型参数，它由 Runtime 的 ContextVar 决定。
            self.assertNotIn("session_id", schema["properties"])

            pending = runtime.send_message_result(
                "copy attachment", session_b.session_id
            )
            runtime.approve(pending.pending_approvals[0])

            self.assertFalse((root / "workspace" / "copied.txt").exists())


if __name__ == "__main__":
    unittest.main()
