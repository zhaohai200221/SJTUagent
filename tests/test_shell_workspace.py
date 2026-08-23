from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from sjtuclaw.shell import SessionShellPool, ShellManager
from sjtuclaw.tools import Workspace
from sjtuclaw.workspace import DownloadStore, WorkspaceError


@unittest.skipUnless(os.name == "nt", "PowerShell workspace uses Windows shell semantics")
class ShellTests(unittest.TestCase):
    def test_cwd_and_environment_persist_and_leaving_workspace_closes_shell(self):
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw); workspace=root/"workspace"; workspace.mkdir(); (workspace/"sub").mkdir()
            shell=ShellManager(Workspace(workspace)); shell.new_shell(".")
            process_id=shell.process.pid
            self.assertTrue(shell.run_command("set CLAW_TEST=kept")["ok"])
            self.assertTrue(shell.run_command("cd sub")["ok"])
            self.assertEqual(shell.run_command("echo %CLAW_TEST%")["stdout"].strip(),"kept")
            self.assertTrue(shell.run_command("cd")["stdout"].strip().endswith("sub"))
            self.assertEqual(shell.process.pid,process_id)
            # The real boundary: leaving the workspace via cd closes the shell.
            left=shell.run_command("cd ..\\..")
            self.assertFalse(left["ok"])
            self.assertIn("workspace",left["error"])
            self.assertFalse(shell.active)
            shell.close()

    def test_sessions_have_independent_persistent_shells(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            workspace = root / "workspace"
            workspace.mkdir()
            (workspace / "sub").mkdir()
            active = {"session_id": "session-a"}
            shells = SessionShellPool(
                Workspace(workspace), lambda: active["session_id"]
            )

            self.assertTrue(shells.new_shell(".")["ok"])
            self.assertTrue(shells.run_command("set CLAW_TEST=kept")["ok"])
            self.assertTrue(shells.run_command("cd sub")["ok"])

            active["session_id"] = "session-b"
            missing = shells.run_command("echo %CLAW_TEST%")
            self.assertFalse(missing["ok"])
            self.assertIn("new_shell", missing["error"])
            self.assertTrue(shells.new_shell(".")["ok"])
            self.assertFalse(shells.run_command("cd")["stdout"].strip().endswith("sub"))

            active["session_id"] = "session-a"
            self.assertEqual(
                shells.run_command("echo %CLAW_TEST%")["stdout"].strip(), "kept"
            )
            self.assertTrue(shells.run_command("cd")["stdout"].strip().endswith("sub"))

            shells.close_session("session-a")
            self.assertFalse(shells.run_command("cd")["ok"])
            shells.close()


class WorkspaceStoreTests(unittest.TestCase):
    def test_downloads_are_session_scoped_and_live_only_in_memory(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            target = root / "file.txt"
            target.write_text("x")
            store = DownloadStore(ttl_seconds=60)

            entry = store.create(target, "session-a")

            self.assertIn(entry.download_id, store.list("session-a"))
            self.assertNotIn(entry.download_id, store.list("session-b"))
            self.assertEqual(store.resolve(entry.download_id), target.resolve())
            # 令牌不落盘，所以一个新的 Store（等于重启进程）看不到它。
            self.assertEqual(DownloadStore().list("session-a"), {})
            self.assertEqual(list(root.glob("*.json")), [])

    def test_expired_downloads_are_dropped(self):
        with tempfile.TemporaryDirectory() as raw:
            target = Path(raw) / "file.txt"
            target.write_text("x")
            store = DownloadStore(ttl_seconds=0)

            entry = store.create(target, "session-a")

            self.assertEqual(store.list("session-a"), {})
            with self.assertRaisesRegex(WorkspaceError, "Unknown download id"):
                store.resolve(entry.download_id)


if __name__ == "__main__":
    unittest.main()
