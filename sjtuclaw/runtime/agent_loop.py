"""Agent 的核心循环。

这个文件只负责协调“模型消息”和“工具消息”的顺序，不负责实现具体工具，
也不负责保存待审批状态。具体工具执行和暂停 turn 的暂存分别通过回调交给
ClawRuntime；这样 AgentLoop 可以专注于原生 Tool Calling 协议。

一次完整的 turn 通常是：

1. 调用模型；
2. 模型直接回答时，保存 assistant 消息；
3. 如果模型请求工具，则执行工具或创建审批；
4. 没有审批时，把 assistant 与全部 role=tool 消息成批保存；
5. 有审批时，把整个未闭合批次暂存在 Runtime 内存并暂停；
6. 模型不再请求工具时，返回最终文本。
"""

from __future__ import annotations

import json
from collections.abc import Callable

from ..llm import LLMClient, LLMResponse, LLMToolCall, Message
from ..sessions import SessionStore
from ..tools import ToolRegistry, ToolResult
from .models import SkillInvocation, ToolExecution, TurnResult
from .trace import TraceRecorder


# Runtime 提供的回调类型。
# AgentLoop 不直接调用某个具体工具，只把模型的 Tool Call 交给 Runtime。
ExecuteTool = Callable[
    [int, LLMToolCall, str, str, str, str, SkillInvocation | None],
    ToolExecution,
]
StagePendingTurn = Callable[
    [
        Message,
        list[ToolExecution],
        str,
        str,
        str,
        str,
        SkillInvocation | None,
    ],
    None,
]


class AgentLoop:
    """驱动一次 Agent turn，直到得到最终回答或遇到待审批操作。"""

    def __init__(
        self,
        *,
        llm: LLMClient,
        sessions: SessionStore,
        tools: Callable[[str], ToolRegistry],
        execute_tool: ExecuteTool,
        stage_pending_turn: StagePendingTurn,
        trace: TraceRecorder,
        max_tool_calls_per_batch: int,
    ) -> None:
        """保存 AgentLoop 需要的依赖。

        ``tools`` 根据 session_id 返回 ToolRegistry。Workspace 属于 Session，因此模型
        每次调用都通过目标 Session 取得与其 Workspace 对应的工具集合。
        """
        self.llm = llm
        self.sessions = sessions
        self.tools = tools
        self.execute_tool = execute_tool
        self.stage_pending_turn = stage_pending_turn
        self.trace = trace
        self.max_tool_calls_per_batch = max_tool_calls_per_batch

    def run(
        self,
        messages: list[Message],
        session_id: str,
        *,
        turn_id: str,
        user_task: str,
        origin_task_id: str,
        skill_invocation: SkillInvocation | None,
    ) -> TurnResult:
        """运行一次完整的模型—工具循环。

        ``messages`` 进入本函数时已经包含 system prompt、历史消息和当前用户消息。
        完整的 assistant/tool 批次会同时追加到内存列表和 SessionStore。遇到审批时，
        未闭合批次只保存在当前 Runtime 内存中；进程退出就取消，不污染持久化消息协议。
        """

        step = 0
        while True:
            step += 1

            # 第 1 步： 调用模型，得到 LLMResponse 和可持久化的 assistant 消息。
            response, assistant = self._complete(messages, session_id)
            self._trace_response(step, response)

            # 第 2 步：模型没有请求工具，说明它已经生成最终回答。
            if not response.tool_calls:
                messages.append(assistant)
                self.sessions.append_messages(session_id, [assistant])
                self.trace.add(step, "final", content=response.content)
                return TurnResult(reply=response.content, task_id=origin_task_id)

            # 第 3 步：处理模型返回的这一批 Tool Call。
            if len(response.tool_calls) > self.max_tool_calls_per_batch:
                executions = self._reject_batch(response.tool_calls)
            else:
                
                executions = [
                    self.execute_tool(
                        step,
                        call,
                        session_id,
                        turn_id,
                        user_task,
                        origin_task_id,
                        skill_invocation,
                    )
                    for call in response.tool_calls
                ]

            # 第 4 步：检查这一批调用中是否有待审批工具。
            pending = [
                (execution.name, execution.approval_id)
                for execution in executions
                if execution.waiting_approval
            ]
            if pending:
                # 未闭合的 assistant/tool 批次不能写进持久化 Session。Runtime 会把
                # assistant、已完成结果和待审批调用一起暂存在 ApprovalRegistry。
                self.stage_pending_turn(
                    assistant,
                    executions,
                    session_id,
                    turn_id,
                    user_task,
                    origin_task_id,
                    skill_invocation,
                )
                self.trace.add(step, "approval_pending", approvals=pending)
                return TurnResult(
                    reply=approval_pending_reply(pending),
                    pending_approvals=tuple(approval_id for _, approval_id in pending),
                    task_id=origin_task_id,
                )

            # 第 5 步：没有审批时，assistant 与全部工具结果作为一个完整协议批次保存。
            tool_messages = [execution.message() for execution in executions]
            completed_batch = [assistant, *tool_messages]
            messages.extend(completed_batch)
            self.sessions.append_messages(session_id, completed_batch)


    def _complete(
        self, messages: list[Message], session_id: str
    ) -> tuple[LLMResponse, Message]:
        """调用 LLM，并把内部响应转换为可持久化的 assistant 消息。

        LLMClient 返回的是便于 Python 使用的 ``LLMResponse``；Session 中保存的则是
        OpenAI-compatible 原生消息格式。因此这里需要把 ``LLMToolCall`` 重新序列化。
        """

        # tools(session_id) 取得该 Session Workspace 对应的 ToolRegistry，再转为 API schema。
        response = self.llm.complete_with_tools(
            messages, self.tools(session_id).openai_tools()
        )

        # 先创建普通 assistant 消息；模型只有文本时，这就是完整的历史消息。
        assistant: Message = {"role": "assistant", "content": response.content or ""}

        if response.tool_calls:
            # 原生协议要求 assistant.tool_calls.function.arguments 是 JSON 字符串，
            # 所以 Python dict 需要在持久化前 json.dumps 一次。
            assistant["tool_calls"] = [
                {
                    "id": call.call_id,
                    "type": "function",
                    "function": {
                        "name": call.name,
                        "arguments": json.dumps(call.arguments, ensure_ascii=False),
                    },
                }
                for call in response.tool_calls
            ]
        return response, assistant

    def _reject_batch(self, calls: tuple[LLMToolCall, ...]) -> list[ToolExecution]:
        """为超过数量上限的每个 Tool Call 生成失败结果，但不执行任何工具。"""

        error = ToolResult.failure(
            f"Too many tool calls in one batch: maximum is {self.max_tool_calls_per_batch}."
        )
        self.trace.add(0, "tool_batch_rejected", count=len(calls))
        return [ToolExecution(call.call_id, call.name, result=error) for call in calls]

    def _trace_response(self, step: int, response: LLMResponse) -> None:
        """记录模型响应，供调试和测试使用，不参与后续推理。"""

        self.trace.add(
            step,
            "llm_response",
            raw=response.content,
            tool_calls=[
                {"name": call.name, "arguments": call.arguments}
                for call in response.tool_calls
            ],
        )


def approval_pending_reply(pending: list[tuple[str, str]]) -> str:
    """生成 CLI/Gateway 用来提示用户审批的文本。"""

    return "\n".join(
        [
            "Approval required before running requested tool(s).",
            *[f"- {name}: {approval_id}" for name, approval_id in pending],
            "In CLI, reply `yes` to approve the current request or `no` to deny it.",
            "Use `/approval approve <approval_id>` to execute or "
            "`/approval deny <approval_id>` to reject.",
        ]
    )
