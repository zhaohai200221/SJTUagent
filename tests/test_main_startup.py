from __future__ import annotations

import argparse
import tempfile
import unittest
from pathlib import Path

from main import _select_startup_session
from sjtuclaw.runtime import ClawRuntime
from sjtuclaw.sessions import SessionNotFoundError

from .helpers import SequenceLLM, runtime_paths


class MainStartupTests(unittest.TestCase):
    def test_cli_startup_creates_new_session_by_default(self):
        with tempfile.TemporaryDirectory() as raw:
            runtime = self._runtime(Path(raw))
            existing = {item.session_id for item in runtime.sessions.list()}

            session_id = _select_startup_session(runtime, self._args())

            self.assertNotIn(session_id, existing)
            self.assertEqual(runtime.sessions.get(session_id).messages, [])

    def test_session_argument_continues_requested_session(self):
        with tempfile.TemporaryDirectory() as raw:
            runtime = self._runtime(Path(raw))
            target = runtime.create_session("target")

            session_id = _select_startup_session(
                runtime, self._args(session=target.session_id)
            )

            self.assertEqual(session_id, target.session_id)

    def test_unknown_session_argument_fails_startup(self):
        with tempfile.TemporaryDirectory() as raw:
            runtime = self._runtime(Path(raw))

            with self.assertRaises(SessionNotFoundError):
                _select_startup_session(runtime, self._args(session="missing"))

    def test_default_new_session_uses_workspace_override(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            workspace = root / "custom-workspace"
            # main() 把 --workspace 交给 Runtime 作为新会话的默认目录。
            runtime = ClawRuntime(
                SequenceLLM([]), paths=runtime_paths(root), workspace=workspace
            )

            session_id = _select_startup_session(
                runtime, self._args(workspace=workspace)
            )

            self.assertEqual(runtime.workspace_for(session_id), workspace.resolve())

    def test_session_argument_with_workspace_rebinds_only_that_session(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            runtime = self._runtime(root)
            target = runtime.create_session("target")
            other = root / "other-workspace"
            other.mkdir()

            session_id = _select_startup_session(
                runtime, self._args(session=target.session_id, workspace=other)
            )

            self.assertEqual(session_id, target.session_id)
            self.assertEqual(runtime.workspace_for(session_id), other.resolve())
            self.assertEqual(
                runtime.workspace_for("default"), (root / "workspace").resolve()
            )

    def _runtime(self, root: Path) -> ClawRuntime:
        workspace = root / "workspace"
        workspace.mkdir()
        return ClawRuntime(
            SequenceLLM([]),
            paths=runtime_paths(root),
            workspace=workspace,
        )

    def _args(self, **overrides):
        values = {"session": None, "workspace": None}
        values.update(overrides)
        return argparse.Namespace(**values)
