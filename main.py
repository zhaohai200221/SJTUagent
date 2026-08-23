"""SJTUClaw 进程入口。

这个文件刻意保持轻量：它只负责解析启动参数、创建唯一的
``ClawRuntime``，再把控制权交给单次调用、交互式 CLI 或 Gateway。
Session、Tool、Approval 等业务逻辑都不应写在入口中，否则不同入口会
逐渐产生不一致的行为。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from sjtuclaw.cli import run_shell
from sjtuclaw.config import DEFAULT_MODEL, ConfigError
from sjtuclaw.llm import LLMClient, LLMError
from sjtuclaw.runtime import ClawRuntime
from sjtuclaw.sessions import SessionStoreError
from sjtuclaw.workspace import WorkspaceError


def build_parser() -> argparse.ArgumentParser:
    """定义单次调用、交互 CLI 和 Gateway 三种模式共用的启动参数。

    ``main`` 只读取解析结果来选择入口；参数本身不进入 Agent 消息历史。
    """
    parser = argparse.ArgumentParser(description="Run the SJTUClaw runtime.")
    parser.add_argument("prompt", nargs="*", help="Prompt to send once to the LLM.")
    parser.add_argument("--model", default=None, help=f"Model name; default {DEFAULT_MODEL}.")
    parser.add_argument("--gateway", action="store_true", help="Start the FastAPI Gateway.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument(
        "--session",
        help="Continue a specific session id instead of starting a new CLI session.",
    )
    parser.add_argument(
        "--workspace",
        type=Path,
        help="Workspace for new sessions; with --session it rebinds that session.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """创建 Runtime 并根据参数选择运行模式，返回进程退出码。"""
    args = build_parser().parse_args(argv)
    try:
        # Runtime 管理所有会话，但不保存“当前选中哪一个”。
        # CLI 把当前选择记在自己的内存中；
        # 网页每次请求都明确带上要操作的 session id。
        runtime = ClawRuntime(LLMClient(model=args.model), workspace=args.workspace)
        session_id = None if args.gateway else _select_startup_session(runtime, args)
    except (ConfigError, LLMError, SessionStoreError, WorkspaceError, OSError) as exc:
        print(f"Startup error: {exc}", file=sys.stderr)
        return 1
    if args.gateway:
        # Gateway 的生命周期由 Uvicorn 管理，因此由 create_app() 负责关闭 Runtime。
        #Uvicorn负责启动服务器，fastAPI是一种接口格式
        return run_gateway(runtime, args)
    try:
        if args.prompt:
            # 位置参数存在时执行一次性调用，否则进入可持续交互的 CLI。
            result = runtime.send_message_result(" ".join(args.prompt), session_id)
            if result.compaction_summary:
                print("[system] conversation history compacted.")
            print(result.reply)
            return 0
        return run_shell(runtime, session_id)
    except (LLMError, SessionStoreError, WorkspaceError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        # 主要用于关闭各 Session 持有的长期 Shell 进程；重复调用 close() 是安全的。
        runtime.close()


def _select_startup_session(runtime: ClawRuntime, args: argparse.Namespace) -> str:
    """决定本次命令行运行使用哪个会话，并返回它的 id。

    ``--session`` 指定已有会话（不存在时启动即报错），否则新建一个。会话的选择
    只在本进程内有效，不会写入磁盘，因此不影响同时运行的 Gateway。
    """
    if not args.session:
        # 新会话直接使用 Runtime 的默认 Workspace，即 --workspace 的取值。
        return runtime.create_session().session_id
    session = runtime.sessions.get(args.session)
    if args.workspace is not None:
        runtime.set_workspace(args.workspace, session.session_id)
    return session.session_id


def run_gateway(runtime: ClawRuntime, args: argparse.Namespace) -> int:
    """延迟导入 Web 依赖并启动 Gateway，避免纯 CLI 模式承担额外启动成本。"""
    try:
        import uvicorn
        from sjtuclaw.gateway import create_app
        uvicorn.run(create_app(runtime), host=args.host, port=args.port)
        return 0
    except Exception as exc:
        print(f"Gateway error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
