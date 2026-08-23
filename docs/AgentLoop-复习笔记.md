# AgentLoop 复习笔记

这份笔记只讲当前实现里一次 CLI 对话如何进入 `AgentLoop`，以及 `AgentLoop` 内部如何判断继续、暂停或结束。暂时不考虑前端细节。

## CLI 到 AgentLoop

CLI 模式下，用户输入一句话后，大致流程是：

```text
run_shell()
  -> runtime.send_message_result(user_input)
  -> Runtime 读取 Session、检查审批、写入 user message、构造 messages
  -> agent_loop.run(messages, session_id, ...)
  -> 返回 TurnResult
  -> CLI 打印 Assistant> ...
```

也就是说，`AgentLoop` 不是从用户输入字符串开始工作的。进入 `AgentLoop.run()` 时，Runtime 已经准备好了本轮模型需要看的 `messages`，里面包含 system prompt、workspace、历史消息和当前 user message。

## AgentLoop 的核心职责

`AgentLoop` 的核心职责是维护“模型消息和工具消息”的顺序。它不直接实现工具，不直接决定 workspace，也不直接处理审批持久化。它只负责这个循环：

```text
问模型
  -> 如果模型要工具，就执行工具或创建审批
  -> 把工具结果写回 messages
  -> 再问模型
  -> 直到模型不再要工具
```

可以把 `while True` 理解成：一次用户输入可能需要多次模型调用才能完成。模型第一次可能只是决定要读文件，工具结果回来后，模型第二次才真正总结。

## 一个 Loop Iteration

`AgentLoop.run()` 里的每一轮循环都从 `_complete()` 开始：

```python
response, assistant = self._complete(messages, session_id)
```

这一步就是调用模型。它把当前 `messages` 和当前 Session 对应工具 schema 一起发给模型，让模型决定：直接回答，还是调用工具。

`_complete()` 返回两个东西：

```text
response: 程序内部判断用，里面有 content 和 tool_calls。
assistant: 要写入 Session 的标准 assistant 消息。
```

如果模型直接回答，`assistant` 大概是：

```json
{"role": "assistant", "content": "这是最终回答"}
```

如果模型要调用工具，`assistant` 会带 `tool_calls`：

```json
{
  "role": "assistant",
  "content": "",
  "tool_calls": [
    {
      "id": "call_123",
      "type": "function",
      "function": {
        "name": "read_file",
        "arguments": "{\"path\":\"README.md\"}"
      }
    }
  ]
}
```

## 为什么先保存 Assistant

模型返回后，代码会立刻保存 assistant 消息：

```python
messages.append(assistant)
self.sessions.append_messages(session_id, [assistant])
```

这个顺序很重要。原生 tool calling 协议要求先有 assistant 的 `tool_calls`，再有对应的 `role=tool` 工具结果。即使工具需要审批、暂时不会执行，也要先保存 assistant tool call。这样程序中断或等待审批后，后续仍然能根据原始 `tool_call_id` 补上工具结果。

你可以理解成：先记录“模型提出了什么工具请求”，再记录“这个请求的处理结果”。

## 如何判断一轮对话结束

判断一轮 Agent turn 是否结束，不是看调用了几次模型，而是看模型这次还有没有 `tool_calls`：

```python
if not response.tool_calls:
    return TurnResult(reply=response.content, task_id=origin_task_id)
```

如果没有 `tool_calls`，说明模型不再请求工具，这次用户输入对应的 Agent turn 结束。此时返回普通文本给 CLI/Gateway。

如果有 `tool_calls`，说明模型还不能最终回答，或者它认为需要先使用工具。此时进入工具处理逻辑。

## Tool Call 和 Tool Result

`assistant` 可以理解为模型/Agent 的输出，但它不一定是最终给用户看的回答。它可能只是工具请求。

`tool` 消息是工具执行结果。它不是用户说的，也不是模型说的，而是程序执行工具后给模型看的 observation。

工具结果消息大概是：

```json
{
  "role": "tool",
  "tool_call_id": "call_123",
  "name": "read_file",
  "content": "README 文件内容..."
}
```

`tool_call_id` 用来把工具结果和前面的某个工具请求精确配对。一次模型响应可能同时包含多个 tool call，只靠顺序不够稳，尤其是其中一部分工具可以立即执行，另一部分工具需要审批时。`tool_call_id` 是 OpenAI-compatible 原生 tool calling 协议的一部分。

## Role 类型

当前后端 Session 主要接受四种 role：

```text
system: 系统指令。包含规则、工具说明、workspace 等稳定上下文。
user: 用户输入。
assistant: 模型输出。可能是最终回答，也可能是工具调用请求。
tool: 工具执行结果，用 tool_call_id 对应 assistant tool_calls。
```

前端类型里预留了 `error`，但当前后端持久化 Session 校验只接受 `user`、`assistant`、`system`、`tool`。

## 审批时为什么也返回 TurnResult

当模型请求高风险工具时，比如写文件或执行命令，Runtime 不会立即执行，而是创建 approval。此时 `AgentLoop` 会返回：

```python
TurnResult(
    reply="Approval required...",
    pending_approvals=("approval_xxx",)
)
```

这个 `TurnResult` 不代表任务最终完成，而是代表这次 `run()` 调用的当前状态是“暂停等待审批”。CLI/Gateway 需要这个结果来告诉用户审批 id。如果什么都不返回，外层就不知道是还在运行、失败了，还是正在等用户批准。

所以暂停不是“没有结果”，而是“结果是等待审批”。

## 非流式和串行行为

当前项目没有流式输出。CLI 和 Gateway 都是同步等待完整结果。

CLI 模式下，`run_shell()` 会等 `runtime.send_message_result()` 完成后才再次进入 `input()`。所以程序逻辑上不支持“上一条还没完成时继续处理下一条输入”。

Web UI 也是普通 `/api/chat` POST，不是流式接口。发送期间前端会设置 `pendingAction === "chat"`，禁用输入框和发送按钮。

正常使用下，一轮对话是串行的：

```text
用户输入一条
  -> 后端完整跑完 AgentLoop
  -> 返回 TurnResult
  -> 显示结果
  -> 才允许下一条
```

如果有人绕过前端直接并发请求 `/api/chat`，当前代码没有明显的 per-session turn lock。简单展示场景下问题不大；如果要做严谨并发，后续应该补会话级锁。

## AgentLoop 一句话总结

`AgentLoop` 不断问模型“你现在要回答还是要工具”。如果模型要工具，就把 tool call 交给 Runtime 执行或创建审批；如果工具有结果，就把结果写回 messages 再继续问模型；如果需要审批，就返回等待审批的 `TurnResult`；如果模型不再要工具，就返回最终回答。
