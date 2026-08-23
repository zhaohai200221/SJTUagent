"""受 Workspace cwd 边界约束的真实持久 Shell。

每个 Session 在每个 Workspace 中拥有独立的长期 cmd/bash 进程。命令通过
stdin 写入并等待随机 marker，因此 cwd、环境变量和 Shell 状态可以延续，
又不会泄漏给另一 Session。这里不是操作系统级沙箱，安全仍依赖 Approval。
"""

from __future__ import annotations

import locale
import os
import queue
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, TextIO
from uuid import uuid4


# 单条命令返回给模型的 stdout/stderr 上限，超出部分截断并置 truncated。
OUTPUT_LIMIT = 2000


class ShellController(Protocol):
    """Tool handler 依赖的最小 Shell 接口，便于测试替换。"""

    def new_shell(self, cwd: str = ".") -> dict[str, Any]:
        """创建或重置当前调用上下文所属的 Shell。"""
        ...

    def run_command(self, command: str, timeout: int = 10) -> dict[str, Any]:
        """在已经创建的 Shell 中执行一条命令。"""
        ...


@dataclass
class ShellManager:
    """维护一个长期子进程，并串行发送命令与解析输出。"""
    workspace: Any
    cwd: Path | None = None
    environment: dict[str, str] = field(default_factory=dict)
    active: bool = False
    process: subprocess.Popen[str] | None = field(default=None, init=False, repr=False)
    _stdout: queue.Queue[str | None] = field(default_factory=queue.Queue, init=False, repr=False)
    _stderr: queue.Queue[str | None] = field(default_factory=queue.Queue, init=False, repr=False)
    _lock: threading.RLock = field(default_factory=threading.RLock, repr=False)

    def new_shell(self, cwd: str = ".") -> dict[str, Any]:
        """关闭旧进程，在 Workspace 内指定目录启动干净 Shell。"""
        with self._lock:
            self.close()
            target = self.workspace.resolve(cwd)
            if not target.exists() or not target.is_dir():
                return {"ok": False, "error": f"Not a directory: {cwd}"}
            environment = dict(os.environ)
            if os.name == "nt":
                # 空白 Prompt 让 cmd.exe 在重定向 stdin 下保持存活且不污染输出。
                environment["PROMPT"] = "$S"
                args = ["cmd.exe", "/d", "/q", "/v:on"]
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            else:
                bash = shutil.which("bash")
                args = [bash, "--noprofile", "--norc"] if bash else ["/bin/sh"]
                creationflags = 0
            try:
                process = subprocess.Popen(
                    args,
                    cwd=target,
                    env=environment,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding=locale.getpreferredencoding(False),
                    errors="replace",
                    bufsize=1,
                    creationflags=creationflags,
                )
            except OSError as exc:
                return {"ok": False, "error": f"Could not start shell: {exc}"}
            assert process.stdout is not None and process.stderr is not None
            self.process = process
            self._stdout = queue.Queue()
            self._stderr = queue.Queue()
            threading.Thread(
                target=_pump_stream, args=(process.stdout, self._stdout), daemon=True
            ).start()
            threading.Thread(
                target=_pump_stream, args=(process.stderr, self._stderr), daemon=True
            ).start()
            assert process.stdin is not None
            # 启动握手确认 stdout/stderr 两个读取线程已经可以工作。
            ready = f"__SJTUCLAW_READY_{uuid4().hex}__"
            process.stdin.write(
                f"echo {ready}OUT_END:0\n"
                f"echo {ready}ERR_END 1>&2\n"
            )
            process.stdin.flush()
            try:
                _collect_until_markers(process, self._stdout, self._stderr, ready, 3)
            except TimeoutError:
                self.process = process
                self.close()
                return {
                    "ok": False,
                    "error": "Shell started but did not become ready.",
                }
            _drain(self._stdout)
            _drain(self._stderr)
            self.cwd = target
            self.environment = environment
            self.active = True
            return {"ok": True, "cwd": self._relative(target), "pid": process.pid}

    def close(self) -> None:
        """终止子进程并清空状态；Runtime 退出或 Session 切换 Workspace 时调用。

        方法可重复调用，并在正常 terminate 超时后升级为 kill，防止后台进程
        在 Agent 退出后继续占用 cwd、文件句柄或系统资源。
        """
        process = self.process
        if process is not None and process.poll() is None:
            try:
                if process.stdin is not None:
                    process.stdin.write("exit\n")
                    process.stdin.flush()
                process.wait(timeout=0.5)
            except (OSError, subprocess.TimeoutExpired):
                process.terminate()
                try:
                    process.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=0.5)
        if process is not None:
            for stream in (process.stdin, process.stdout, process.stderr):
                if stream is not None and not stream.closed:
                    stream.close()
        self.process = None
        self.cwd = None
        self.environment = {}
        self.active = False

    def run_command(self, command: str, timeout: int = 10) -> dict[str, Any]:
        """在锁内执行命令，避免两个请求交叉读写同一进程。"""
        with self._lock:
            return self._run_command_locked(command, timeout)

    def _run_command_locked(self, command: str, timeout: int) -> dict[str, Any]:
        """校验进程和 cwd 边界，再执行并更新持久状态。"""
        process = self.process
        if not self.active or self.cwd is None or process is None or process.poll() is not None:
            self.close()
            return {"ok": False, "error": "No shell is active. Call new_shell first."}
        before = self.cwd.resolve()
        if not _inside(before, self.workspace.resolved_root):
            self.close()
            return {
                "ok": False,
                "error": "Shell cwd is outside workspace; shell was closed.",
            }

        # Workspace 边界真正的实现是"执行前后各查一次 cwd"加上 run_command 本身
        # 需要 Approval。这里刻意不去静态过滤命令字符串里的"危险内容"：那既容易
        # 绕过，又会误拦正常命令。不可信命令仍应放进真正的操作系统沙箱。
        timeout = max(1, min(timeout, 30))
        try:
            stdout, stderr, returncode, state = self._execute(command, timeout)
        except TimeoutError:
            self.close()
            return command_result(
                ok=False,
                command=command,
                cwd=self._relative(before),
                timeout=True,
                error="Command timed out; the shell was closed.",
            )
        except OSError as exc:
            self.close()
            return command_result(
                ok=False, command=command, cwd=self._relative(before), error=str(exc)
            )

        if state is None:
            self.close()
            return command_result(
                ok=False,
                command=command,
                cwd=self._relative(before),
                returncode=returncode,
                stdout=stdout,
                stderr=stderr,
                error="Shell exited before its state could be recovered.",
            )

        cwd_after, environment = state
        if not _inside(cwd_after, self.workspace.resolved_root):
            self.close()
            return command_result(
                ok=False,
                command=command,
                cwd=self._relative(before),
                returncode=returncode,
                stdout=stdout,
                stderr=stderr,
                error="Shell left workspace and was closed.",
            )
        self.cwd = cwd_after
        self.environment = environment
        return command_result(
            ok=returncode == 0,
            command=command,
            cwd=self._relative(cwd_after),
            returncode=returncode,
            stdout=stdout,
            stderr=stderr,
            error="" if returncode == 0 else "Command failed.",
        )

    def _execute(
        self, command: str, timeout: int
    ) -> tuple[str, str, int, tuple[Path, dict[str, str]] | None]:
        """向长期 Shell 写入命令和随机控制 marker，并解析完整结果。

        ``run_command`` 在命令后附加退出码、cwd 和环境快照。随机 marker
        防止用户输出中的普通文本被误识别成控制行或命令结束。
        """
        process = self.process
        assert process is not None and process.stdin is not None
        _drain(self._stdout)
        _drain(self._stderr)
        marker = f"__SJTUCLAW_{uuid4().hex}__"
        if os.name == "nt":
            script = (
                f"{command}\n"
                "set \"__SJTUCLAW_RC=!errorlevel!\"\n"
                f"echo {marker}CWD\n"
                "cd\n"
                f"echo {marker}ENV\n"
                "set\n"
                f"echo {marker}OUT_END:!__SJTUCLAW_RC!\n"
                f"echo {marker}ERR_END 1>&2\n"
            )
        else:
            script = (
                f"{command}\n"
                "__sjtuclaw_rc=$?\n"
                f"printf '\\n{marker}CWD\\n'\n"
                "pwd\n"
                f"printf '{marker}ENV\\n'\n"
                "env\n"
                f"printf '{marker}OUT_END:%s\\n' \"$__sjtuclaw_rc\"\n"
                f"printf '{marker}ERR_END\\n' >&2\n"
            )
        process.stdin.write(script)
        process.stdin.flush()
        stdout, stderr = _collect_until_markers(
            process, self._stdout, self._stderr, marker, timeout
        )
        return _parse_output(stdout, stderr, marker)

    def _relative(self, path: Path) -> str:
        """把内部绝对 cwd 转成相对 Workspace 的前端友好形式。"""
        try:
            relative = path.resolve().relative_to(self.workspace.resolved_root).as_posix()
        except ValueError:
            return str(path)
        return relative or "."


@dataclass
class SessionShellPool:
    """在同一 Workspace 内按 Session 惰性创建并隔离 ShellManager。"""

    workspace: Any
    session_id_provider: Callable[[], str]
    _managers: dict[str, ShellManager] = field(default_factory=dict, init=False, repr=False)
    _lock: threading.RLock = field(default_factory=threading.RLock, init=False, repr=False)

    def new_shell(self, cwd: str = ".") -> dict[str, Any]:
        """由 new_shell Tool 调用，为当前 ContextVar Session 创建进程。"""
        session_id = self._session_id()
        if not session_id:
            return {"ok": False, "error": "No active session for shell creation."}
        with self._lock:
            manager = self._managers.get(session_id)
            if manager is None:
                manager = ShellManager(self.workspace)
                self._managers[session_id] = manager
        return manager.new_shell(cwd)

    def run_command(self, command: str, timeout: int = 10) -> dict[str, Any]:
        """由 run_command Tool 调用，只访问当前 Session 自己的 Shell。"""
        session_id = self._session_id()
        if not session_id:
            return {"ok": False, "error": "No active session for shell command."}
        with self._lock:
            manager = self._managers.get(session_id)
        if manager is None:
            return {"ok": False, "error": "No shell is active. Call new_shell first."}
        return manager.run_command(command, timeout)

    def close_session(self, session_id: str) -> None:
        """Session 删除时只关闭其自身长期进程。"""
        with self._lock:
            manager = self._managers.pop(session_id, None)
        if manager is not None:
            manager.close()

    def close(self) -> None:
        """Runtime 退出时关闭池内全部进程并清空映射。"""
        with self._lock:
            managers = list(self._managers.values())
            self._managers.clear()
        for manager in managers:
            manager.close()

    def _session_id(self) -> str:
        """从 Runtime 注入的 ContextVar provider 取得当前 Session id。"""
        return str(self.session_id_provider() or "").strip()


def _pump_stream(stream: TextIO, target: queue.Queue[str | None]) -> None:
    """后台逐行读取管道，EOF 用 None 通知消费者。"""
    try:
        for line in iter(stream.readline, ""):
            target.put(line)
    finally:
        target.put(None)


def _drain(source: queue.Queue[str | None]) -> None:
    """新命令发送前清空队列中可能残留的旧输出。"""
    while True:
        try:
            source.get_nowait()
        except queue.Empty:
            return


def _collect_until_markers(
    process: subprocess.Popen[str],
    stdout_queue: queue.Queue[str | None],
    stderr_queue: queue.Queue[str | None],
    marker: str,
    timeout: int,
) -> tuple[str, str]:
    """轮询两个输出队列，直到 stdout/stderr 都出现本次结束标记。

    后台线程持续向队列写行；这里用短轮询同时检查子进程是否退出，以及
    总 deadline 是否到达，超时后由 ShellManager 负责终止失控进程。
    """
    stdout: list[str] = []
    stderr: list[str] = []
    stdout_done = stderr_done = False
    deadline = time.monotonic() + timeout
    while not (stdout_done and stderr_done):
        for source, destination, suffix in (
            (stdout_queue, stdout, "OUT_END:"),
            (stderr_queue, stderr, "ERR_END"),
        ):
            while True:
                try:
                    line = source.get_nowait()
                except queue.Empty:
                    break
                if line is None:
                    continue
                destination.append(line)
                if f"{marker}{suffix}" in line:
                    if suffix == "OUT_END:":
                        stdout_done = True
                    else:
                        stderr_done = True
        if stdout_done and stderr_done:
            break
        if time.monotonic() >= deadline:
            raise TimeoutError
        if process.poll() is not None and stdout_queue.empty() and stderr_queue.empty():
            break
        time.sleep(0.005)
    return "".join(stdout), "".join(stderr)


def _parse_output(
    stdout: str, stderr: str, marker: str
) -> tuple[str, str, int, tuple[Path, dict[str, str]] | None]:
    """提取退出码、cwd、环境变量，并从结果中剥离私有控制行。

    只认可带本次随机 marker 的字段，所以用户命令打印相似文字也不会篡改
    ShellManager 的内部 cwd 或环境状态。
    """
    cwd_marker = f"{marker}CWD"
    env_marker = f"{marker}ENV"
    end_marker = f"{marker}OUT_END:"
    error_marker = f"{marker}ERR_END"
    if cwd_marker not in stdout or env_marker not in stdout or end_marker not in stdout:
        return stdout, stderr, -1, None
    visible, remainder = stdout.split(cwd_marker, 1)
    cwd_text, remainder = remainder.split(env_marker, 1)
    env_text, end_text = remainder.split(end_marker, 1)
    match = re.match(r"\s*(-?\d+)", end_text)
    returncode = int(match.group(1)) if match else -1
    cwd_lines = [
        line.strip()
        for line in cwd_text.splitlines()
        if line.strip() and Path(line.strip()).is_dir()
    ]
    if not cwd_lines:
        return visible, stderr, returncode, None
    environment: dict[str, str] = {}
    for line in env_text.splitlines():
        if "=" not in line or line.startswith("="):
            continue
        key, value = line.split("=", 1)
        if key not in {"__SJTUCLAW_RC", "__sjtuclaw_rc"}:
            environment[key] = value
    visible_stderr = stderr.split(error_marker, 1)[0]
    return (
        visible.rstrip("\r\n"),
        visible_stderr.rstrip("\r\n"),
        returncode,
        (Path(cwd_lines[-1]).resolve(), environment),
    )


def _inside(path: Path, root: Path) -> bool:
    """判断规范化路径是否等于或位于 Workspace 根目录内。"""
    resolved = path.resolve()
    root = root.resolve()
    return resolved == root or root in resolved.parents


def command_result(
    *,
    ok: bool,
    command: str,
    cwd: str,
    returncode: int = -1,
    stdout: str = "",
    stderr: str = "",
    error: str = "",
    timeout: bool = False,
) -> dict[str, Any]:
    """构造一条命令的执行结果，并在这一处统一完成输出截断。

    ``_run_command_locked`` 的四个出口（超时、Shell 退出、离开 Workspace、正常
    结束）都经过它，所以 ``OUTPUT_LIMIT`` 和 ``truncated`` 的计算只有一份。
    """
    return {
        "ok": ok,
        "command": command,
        "cwd": cwd,
        "returncode": returncode,
        "stdout": stdout[:OUTPUT_LIMIT],
        "stderr": stderr[:OUTPUT_LIMIT],
        "timeout": timeout,
        "truncated": len(stdout) > OUTPUT_LIMIT or len(stderr) > OUTPUT_LIMIT,
        "error": error,
    }
