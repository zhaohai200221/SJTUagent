from __future__ import annotations

import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from sjtuclaw.cli.commands import (
    ShellState,
    _handle_pending_approval_input,
    _print_turn,
)
from sjtuclaw.llm import LLMResponse, LLMToolCall
from sjtuclaw.runtime import ClawRuntime, TurnResult
from sjtuclaw.tools import SafetyLevel, Tool, ToolRegistry, ToolResult

from .helpers import SequenceLLM, runtime_paths


class CliApprovalShortcutTests(unittest.TestCase):
    def test_yes_approves_single_pending_approval(self):
        with tempfile.TemporaryDirectory() as raw:
            state, llm = self._runtime_with_pending_approval(Path(raw))
            pending_id = state.runtime.approvals.list_active()[0].approval_id

            with redirect_stdout(io.StringIO()):
                handled = _handle_pending_approval_input(state,"yes")

            self.assertTrue(handled)
            self.assertNotIn(
                pending_id,
                [item.approval_id for item in state.runtime.approvals.list()],
            )
            self.assertEqual(llm.calls, 2)

    def test_plain_text_is_not_sent_to_model_while_approval_is_pending(self):
        with tempfile.TemporaryDirectory() as raw:
            state, llm = self._runtime_with_pending_approval(Path(raw))
            before = llm.calls
            output = io.StringIO()

            with redirect_stdout(output):
                handled = _handle_pending_approval_input(state,"你好")

            self.assertTrue(handled)
            self.assertEqual(llm.calls, before)
            self.assertIn("Approval 1:", output.getvalue())
            self.assertIn("write_demo", output.getvalue())
            self.assertIn("Arguments:", output.getvalue())

    def test_enter_approves_single_pending_approval(self):
        with tempfile.TemporaryDirectory() as raw:
            state, llm = self._runtime_with_pending_approval(Path(raw))
            pending_id = state.runtime.approvals.list_active()[0].approval_id

            with redirect_stdout(io.StringIO()):
                handled = _handle_pending_approval_input(state,"")

            self.assertTrue(handled)
            self.assertNotIn(
                pending_id,
                [item.approval_id for item in state.runtime.approvals.list()],
            )
            self.assertEqual(llm.calls, 2)

    def test_chinese_cancel_phrase_denies_single_pending_approval(self):
        with tempfile.TemporaryDirectory() as raw:
            state, _llm = self._runtime_with_pending_approval(Path(raw))
            pending_id = state.runtime.approvals.list_active()[0].approval_id

            with redirect_stdout(io.StringIO()):
                handled = _handle_pending_approval_input(state,"算了，不用执行了")

            self.assertTrue(handled)
            self.assertNotIn(
                pending_id,
                [item.approval_id for item in state.runtime.approvals.list()],
            )

    def test_yes_approves_only_first_pending_approval(self):
        with tempfile.TemporaryDirectory() as raw:
            state, llm = self._runtime_with_two_pending_approvals(Path(raw))
            pending_ids = [
                item.approval_id for item in state.runtime.approvals.list_active()
            ]

            with redirect_stdout(io.StringIO()):
                handled = _handle_pending_approval_input(state,"yes")

            self.assertTrue(handled)
            self.assertEqual(state.runtime.approvals.get(pending_ids[0]).status, "approved")
            self.assertEqual(state.runtime.approvals.get(pending_ids[1]).status, "pending")
            self.assertEqual(llm.calls, 1)

    def test_compaction_summary_body_is_hidden_in_cli_turn_output(self):
        output = io.StringIO()

        with redirect_stdout(output):
            _print_turn(TurnResult(reply="hello", compaction_summary="internal summary"))

        text = output.getvalue()
        self.assertIn("conversation history compacted", text)
        self.assertNotIn("internal summary", text)
        self.assertIn("Assistant> hello", text)

    def _runtime_with_pending_approval(self, root: Path):
        workspace = root / "workspace"
        workspace.mkdir()
        registry = ToolRegistry()
        registry.register(
            Tool(
                "write_demo",
                "demo",
                {"type": "object", "properties": {}, "required": []},
                lambda _: ToolResult.success(),
                SafetyLevel.WRITE,
            )
        )
        llm = SequenceLLM(
            [
                LLMResponse("", (LLMToolCall("call-1", "write_demo", {}),)),
                LLMResponse("continued after approval"),
            ]
        )
        runtime = ClawRuntime(
            llm, paths=runtime_paths(root), workspace=workspace, tools=registry
        )
        runtime.send_message_result("do it", "default")
        return ShellState(runtime=runtime, session_id="default"), llm

    def _runtime_with_two_pending_approvals(self, root: Path):
        workspace = root / "workspace"
        workspace.mkdir()
        registry = ToolRegistry()
        registry.register(
            Tool(
                "write_demo",
                "demo",
                {
                    "type": "object",
                    "properties": {"value": {"type": "integer"}},
                    "required": ["value"],
                },
                lambda _: ToolResult.success(),
                SafetyLevel.WRITE,
            )
        )
        llm = SequenceLLM(
            [
                LLMResponse(
                    "",
                    (
                        LLMToolCall("call-1", "write_demo", {"value": 1}),
                        LLMToolCall("call-2", "write_demo", {"value": 2}),
                    ),
                ),
                LLMResponse("continued after approvals"),
            ]
        )
        runtime = ClawRuntime(
            llm, paths=runtime_paths(root), workspace=workspace, tools=registry
        )
        runtime.send_message_result("do it", "default")
        return ShellState(runtime=runtime, session_id="default"), llm
