# SJTUClaw Pre 答辩教师提问与参考回答

> 依据 `SJTUClaw - CodiMD.pdf` 的总要求、Step 0-9、评分标准，以及当前仓库实现和回归测试整理。
>
> 本文模拟老师在 presentation、现场演示和代码追问中的提问方式。参考回答不是唯一措辞，答辩时应优先说明自己的真实实现。

## 使用方法

建议每道题都按下面四步回答：

1. **先给结论**：一句话直接回答老师的问题。
2. **再讲流程**：说明请求经过哪些模块，状态在哪里变化。
3. **给代码证据**：指出类、函数、字段或测试。
4. **主动说边界**：区分已经完成的闭环和生产级改进方向。

推荐优先练习带有以下标签的问题：

- `[必问]`：与 PDF 核心要求直接对应。
- `[高频]`：很容易由演示自然引出。
- `[追问]`：老师通常会在第一层回答之后继续深入。
- `[故障题]`：考察是否真正理解状态和失败恢复。
- `[现场题]`：可能要求当场操作或指出代码。

## 一页速记

SJTUClaw 的一句话定位：

> SJTUClaw 是一个面向教学的最小 Agent Runtime。CLI、Gateway、Scheduler 和 Skill 都把明确的 `session_id` 和任务交给同一个 `ClawRuntime`，再复用同一套 ContextBuilder、AgentLoop、ToolRegistry、ApprovalFlow 和持久化 Store 完成任务。

最重要的四个类：

| 类 | 一句话职责 |
| --- | --- |
| `ClawRuntime` | 总协调器，连接 Session、Context、AgentLoop、Approval、Skill 和 Scheduler |
| `AgentLoop` | 反复执行 LLM -> Tool -> Observation，直到最终回答或等待审批 |
| `ToolRegistry` | 管理 Tool、生成 Schema、校验参数并执行 handler |
| `ApprovalFlow` | 收集决定、闭合原生 Tool 消息批次并恢复原回合 |

最重要的 ID：

| ID | 作用 |
| --- | --- |
| `session_id` | 决定历史、Workspace、附件、Shell 和 Skill usage 属于哪个会话 |
| `turn_id` | 标识一次完整用户回合，Approval 后仍恢复同一回合 |
| `tool_call_id` | 精确关联 assistant 的 Tool Call 与对应 `role=tool` Observation |
| `approval_id` | 供用户批准或拒绝某个高风险 Tool Call |
| `task_id` | 将 Scheduler 运行和等待审批的 Agent 回合关联起来 |

## CLI 命令速查

```text
/help
/exit
/session list|new|switch|rename|delete|show
/memory add|list|show|set|delete
/compact
/task list|add|cancel|history|run-due
/skill list|show|usage|<name> <task>
/workspace show|set
/approval list|approve|deny
```

---

## 1. 项目定位与总体架构

### Q001 `[必问]` 你们实现的 SJTUClaw 到底是什么？

**参考回答：** SJTUClaw 不是一个只把输入转发给 LLM 的聊天页面，而是一个最小 Agent Runtime。它负责维护 Session、构造上下文、调用模型、执行 Tool、处理 Approval、保存结果，并让 CLI、Web UI 和 Scheduler 复用同一条执行链。

**代码证据：** `sjtuclaw/runtime/runtime.py` 中的 `ClawRuntime`。

### Q002 `[必问]` 普通聊天机器人和 Agent 的核心区别是什么？

**参考回答：** 普通聊天机器人主要完成一次输入到文本输出；Agent 还需要根据模型的结构化意图与外部环境交互，并把真实 Tool Result 重新交给模型继续推理。SJTUClaw 中的闭环是 `LLM -> Tool Call -> Runtime 执行 -> role=tool Observation -> LLM 最终回答`。

### Q003 `[高频]` 为什么不能让 CLI、Gateway 和 Scheduler 各自直接调用 LLM？

**参考回答：** 那样会复制 Session、Context、Tool 和 Approval 逻辑，导致入口之间行为不一致。当前实现把入口限制为协议适配器，统一调用 `ClawRuntime.send_message_result()`，因此同一个 Session 从不同入口触发时仍遵循相同规则。

**可能追问：** 老师可能要求指出 Gateway 或 Scheduler 进入 Runtime 的具体位置。

### Q004 `[追问]` `ClawRuntime` 和 `AgentLoop` 有什么区别？

**参考回答：** `ClawRuntime` 是业务协调器，负责读取 Session、触发 Compaction、构造 Context、决定 Tool Registry、管理 Approval 和 Skill；`AgentLoop` 只负责一次 Agent 回合中的模型与工具循环。把两者拆开后，AgentLoop 不需要知道 Gateway、Memory 文件或 Scheduler Store 的细节。

### Q005 `[追问]` 为什么还需要 `ApprovalFlow`，全部写进 Runtime 不行吗？

**参考回答：** Approval 包含独立的状态迁移：记录决定、等待同批其他决定、执行批准项、为拒绝项生成失败 Observation、闭合消息协议、恢复原回合。单独的 `ApprovalFlow` 让这套流程可测试，也避免 Runtime 继续膨胀。

### Q006 `[必问]` PDF 要求“复用同一套 Runtime”，你们如何证明？

**参考回答：** CLI 普通消息、Gateway `/api/chat`、Scheduler `run_due_tasks()`、显式 Skill 都最终进入 `ClawRuntime.send_message_result()` 或它的薄包装。Tool、Context、Session、Compaction 和 Approval 不在这些入口中重复实现。

**测试证据：** `test_due_task_uses_runtime_and_records_history`、`test_explicit_skill_is_directly_injected_and_recorded`。

### Q007 `[现场题]` 请从用户点击网页发送按钮开始，讲一次没有 Tool 的完整路径。

**参考回答：** Web UI 提交 `{message, session_id}` 到 Gateway；Gateway 调用 `send_message_result()`；Runtime 读取 Session、检查 Approval 和 Compaction、先保存 user message、用 ContextBuilder 构造 messages；AgentLoop 调用 LLM；没有 Tool Call 时保存 assistant message；Gateway 返回 `reply`、`pendingApprovals`、`compactionSummary` 和最新 Session。

### Q008 `[高频]` 你认为项目中最关键的设计决定是什么？

**参考回答：** 最关键的是把所有入口统一到同一个 Runtime，同时坚持原生消息协议。这样 Tool、Approval、Scheduler 和 Skill 不是互相独立的演示功能，而是能组合成同一个可追踪回合。

### Q009 `[追问]` 哪些状态是持久化事实，哪些只是进程状态？

**参考回答：** Session、Memory、Task 和附件 metadata 是持久化事实；CLI 当前选择、浏览器当前标签页、正在运行的 Task、PendingTurn、ApprovalRegistry、活动 Download token 和 Shell 进程是进程状态。答辩时必须说清楚生命周期，不能把内存状态说成可重启恢复。

### Q010 `[高频]` 你们的数据流中为什么总是显式传 `session_id`？

**参考回答：** 因为服务端不保存全局 current session。每个请求显式指定 Session，可以避免两个浏览器标签页、两个终端或 Scheduler 互相改变选择，也让 Workspace、附件和 Shell 的归属明确。

---

## 2. Step 0：配置与最小 LLM 调用

### Q011 `[必问]` API Key 从哪里读取，优先级是什么？

**参考回答：** `load_settings()` 的优先级是操作系统环境变量高于项目 `.env`，最后才使用 base URL 和 model 的代码默认值。API Key 没有默认值，缺失时直接抛出 `ConfigError`。

### Q012 `[必问]` 如何保证 API Key 不进入 Git？

**参考回答：** 真实 Key 只放在 `.env` 或系统环境变量中，仓库只提供 `.env.example`，`.gitignore` 忽略 `.env`。前端和 Gateway payload 也不返回或保存 Key。

### Q013 `[故障题]` API Key 缺失时程序会怎样？

**参考回答：** 配置阶段立即抛出带修复提示的 `ConfigError`，不会继续创建一个不可用的 LLMClient。错误提示会告诉用户在 `.env` 或环境变量设置 `LLM_API_KEY`。

### Q014 `[故障题]` 网络失败、HTTP 错误或 SDK 异常如何处理？

**参考回答：** `LLMClient._request_message()` 捕获底层异常并包装成 `LLMError`。CLI 负责打印可读错误，Gateway 在统一异常边界映射为 HTTP 400，不会伪造 assistant 回复。

### Q015 `[追问]` 模型响应中没有 `choices[0].message` 怎么办？

**参考回答：** LLMClient 会检查 `choices` 和 `message`。缺少 assistant message 时抛出明确 `LLMError`，而不是访问空对象或返回空字符串冒充正常结果。

### Q016 `[追问]` 为什么 LLMClient 不直接把 OpenAI SDK 对象传给上层？

**参考回答：** 上层只依赖项目自己的 `LLMResponse` 和 `LLMToolCall`。这样可以统一协议校验、降低 SDK 耦合，并在离线测试中使用 Fake LLM 替换真实客户端。

### Q017 `[必问]` 最小 messages 结构是什么？

**参考回答：** 最小结构是一组按顺序排列的消息字典，每条至少有 `role` 和 `content`。普通对话会使用 `system`、`user`、`assistant`；工具闭环还会使用 assistant 的 `tool_calls` 和 `role=tool` 消息。

### Q018 `[现场题]` 如何用固定命令证明 Step 0 已完成？

**参考回答：** 可以运行 `uv run python main.py "你好，请用一句话介绍你自己"`，程序创建新 Session、执行一次完整调用并打印 assistant 回复。也可以用 `--model` 临时覆盖默认模型。

---

## 3. Step 1：CLI 多轮对话

### Q019 `[必问]` LLM 自己会记住上一轮吗？

**参考回答：** 不会。每一次 Chat Completions 都是新请求，多轮记忆来自程序把当前 Session 的历史 messages 重新发给模型。

### Q020 `[现场题]` 请解释“我叫小明”之后模型为什么能回答“我叫什么”。

**参考回答：** 第一轮的 user 和 assistant message 已写入 Session。第二轮 Runtime 先追加新 user message，再由 ContextBuilder 把旧 user、旧 assistant 和新 user 一起构造成本轮模型输入。

### Q021 `[追问]` 为什么历史中的 assistant message 也必须发送？

**参考回答：** 如果只发送 user 历史，模型看不到自己以前说过什么，无法保持承诺、引用旧答案或纠正前文。完整对话语义需要 user 和 assistant 成对保存。

### Q022 `[必问]` `/session`、`/memory` 等命令会发给模型吗？

**参考回答：** 不会。CLI 先判断是否以 `/` 开头，再由内部命令表处理。只有普通文本才会进入 `send_message_result()`。

### Q023 `[故障题]` 用户按 Ctrl+C 时会怎样？

**参考回答：** CLI 捕获键盘中断并提示用户可以用 `/exit` 退出，而不是让整个进程打印堆栈崩溃。`/exit` 和 `/quit` 是正常退出路径。

### Q024 `[故障题]` LLM 调用失败时本轮 user message 会丢失吗？

**参考回答：** 不会。Runtime 在调用模型前先把 user message 写入 Session，因此失败请求仍可追踪；只有不存在的 assistant 回复不会写入。

**测试证据：** `test_user_message_is_durable_when_llm_call_fails`。

### Q025 `[追问]` 为什么要先保存 user message，而不是模型成功后一起保存？

**参考回答：** 这样网络错误、模型错误或进程异常不会抹掉用户已经提出的请求，也便于复盘失败。代价是 Session 中可能出现末尾只有 user message 的状态，但这比静默丢请求更可解释。

### Q026 `[现场题]` CLI 默认启动时选择哪个 Session？

**参考回答：** 当前实现默认创建一个新 Session，避免无意继续旧上下文；传 `--session <id>` 才继续指定 Session。CLI 当前选择只在该进程内存在。

---

## 4. Step 2：多 Session、持久化与 Context Builder

### Q027 `[必问]` Session 至少保存哪些字段？

**参考回答：** 当前 `Session` 保存 `session_id`、`title`、`workspace`、活动 `messages`、`summary`、`archived_messages`、`skill_usage`、`created_at` 和 `updated_at`。持久化时转换为 camelCase JSON。

### Q028 `[必问]` 多个 Session 如何实现历史隔离？

**参考回答：** 每个 Session 使用独立 JSON 文件，每次 Runtime 调用都根据显式 `session_id` 读取目标文件。ContextBuilder 只接收目标 Session 的历史，不会扫描并合并其他 Session。

### Q029 `[高频]` 为什么不把所有 Session 放进一个 JSON？

**参考回答：** PDF 允许不同组织方式，但当前逐 Session 文件更容易按 ID 定位、独立查看和隔离损坏范围，也避免每次修改一个会话都重写所有会话。

### Q030 `[追问]` 为什么服务端不持久化 current session？

**参考回答：** current session 是入口选择，不是业务事实。若服务端保存一个全局指针，浏览器标签页 A 的切换会影响标签页 B 或 CLI；现在由每个调用方保存自己的选择。

### Q031 `[必问]` `/session new/list/switch/rename/delete/show` 分别做什么？

**参考回答：** `new` 创建并选择新会话；`list` 列摘要；`switch` 只改变当前 CLI 选择；`rename` 更新标题；`delete` 删除会话并清理相关 Shell 和 Pending Approval；`show` 查看当前会话详情。这些都不发送给 LLM。

### Q032 `[故障题]` Session JSON 损坏会怎样？

**参考回答：** `Session.from_dict()` 校验必需字段和消息协议，损坏时抛出 `SessionStoreError`，不会把错误文件当成空 Session 并静默覆盖。

**测试证据：** `test_damaged_session_file_reports_error`。

### Q033 `[追问]` 为什么最后一个 Session 不能删除？

**参考回答：** Store 始终保证至少一个可用 Session，这样 CLI 和 Web UI 不会进入没有任何目标会话的异常状态。

### Q034 `[追问]` 老版本 Session 没有 workspace 字段怎么办？

**参考回答：** `Session.from_dict()` 允许这一个迁移缺口，用默认 Workspace 补齐，并由 Store 立即重新保存。其他关键字段缺失仍然报错。

**测试证据：** `test_old_session_is_migrated_to_a_bound_workspace`。

### Q035 `[必问]` 为什么 Session 存储结构不能直接作为模型输入？

**参考回答：** Session 还包含 title、时间、workspace 和归档历史等模型不需要的字段。ContextBuilder 负责从完整事实记录中选择并排序本轮允许模型看到的内容。

### Q036 `[现场题]` 请指出 Session 列表和 Session 详情的区别。

**参考回答：** 列表只返回标题、Workspace、消息数量、归档数量、摘要标记和时间等轻量信息；详情才返回活动 messages 和 summary。这样侧栏不需要下载完整历史。

---

## 5. Step 3：System Prompt、Soul 与 Memory

### Q037 `[必问]` System Prompt、Soul、Memory 和 Session History 有什么区别？

**参考回答：** System Prompt 是运行规则和安全边界；Soul 是稳定身份与表达方式；Memory 是跨 Session 的长期事实和偏好；Session History 是当前会话的具体过程。它们的生命周期和修改权限不同，不能混成同一个列表管理。

### Q038 `[追问]` 为什么 System Prompt 和 Soul 要分成两个 system message？

**参考回答：** 这样可以分别检查系统约束和人格风格，也让 Soul 用 `<soul>` 边界明确注入。修改 prompts 文件后重启即可生效，不需要改 AgentLoop 代码。

### Q039 `[必问]` ContextBuilder 的消息顺序是什么？

**参考回答：** 首先是主 System Prompt，其中包含 Tool 策略、Skill 目录、Memory 目录、附件描述和 Workspace；然后是 Soul；如果有 Session Summary，再放 Summary；最后追加当前 Session 的活动 messages。

### Q040 `[追问]` 为什么 Skill、Memory 和附件只放目录，不直接放全部正文？

**参考回答：** 这些资源会持续增长，全部注入会浪费上下文并增加干扰。目录只提供名称和短描述，模型认为相关时再调用 `load_skill`、`read_memory` 或附件复制 Tool。

### Q041 `[必问]` Memory 为什么能跨 Session？

**参考回答：** MemoryLoader 不属于某一个 Session，它读取统一的持久化 Memory 目录。每次 ContextBuilder 为任何 Session 构造上下文时都会加入同一个 Memory catalog。

### Q042 `[追问]` 模型可以自己写 Memory 吗？

**参考回答：** 当前不可以。`save_memory` 没有注册为 Tool，只有用户显式 CLI 命令能修改长期 Memory；模型只能通过只读 `read_memory` 按 key 获取正文。

**测试证据：** `test_save_memory_is_not_exposed_to_model`。

### Q043 `[高频]` 为什么 Memory catalog 只保存 key 和 summary？

**参考回答：** 这样正常请求只承担很小的上下文成本。真正相关时，模型用精确 key 调 `read_memory` 获取完整正文，并留下 Tool Trace。

### Q044 `[追问]` `/memory add` 为什么还要调用一次 LLM？

**参考回答：** 写入时 LLM 生成一句稳定摘要，后续构建 catalog 直接读取这个持久摘要，不需要每轮重新总结 Memory 正文。

### Q045 `[故障题]` Memory key 不存在时怎么办？

**参考回答：** `read_memory` 返回 `ToolResult.failure`，AgentLoop 把失败 Observation 交给模型，模型可以说明未找到或请求用户确认 key，而不是抛出未处理异常。

### Q046 `[现场题]` 如何证明 Memory 是跨 Session 的？

**参考回答：** 在 Session A 用 `/memory add` 保存偏好，切到新建的 Session B 后提问相关任务；模型可以从 catalog 看到 key，并通过 `read_memory` 读取相同正文。展示两份 Session JSON 都没有复制 Memory 正文。

---

## 6. Step 4：Compaction

### Q047 `[必问]` 为什么需要 Compaction？

**参考回答：** 长对话会增加模型成本、超过上下文限制并降低相关性。Compaction 把较旧的当前 Session 对话总结为 summary，同时保留最近消息继续工作。

### Q048 `[必问]` 当前自动触发条件是什么？

**参考回答：** 活动消息数量超过 24，或粗略字符数超过 16000，任一满足就触发。默认保留最近 8 条活动消息，摘要上限 5000 字符。

### Q049 `[追问]` 为什么用字符数而不是精确 token？

**参考回答：** 字符数是简单、跨模型且适合教学实现的近似。它不是精确 token budget，生产版可接模型 tokenizer 或按模型上下文窗口动态计算。

### Q050 `[必问]` Compaction 如何保证失败不丢历史？

**参考回答：** 它采用先计算、后提交。先从旧消息生成并验证非空且不过长的 summary，全部成功后才修改 Session；任何异常都只记录 `compaction_failed` Trace，原 messages、summary 和 archive 保持不变。

### Q051 `[追问]` 为什么不能截断 older 中间部分再生成摘要？

**参考回答：** 如果未参与摘要的中间消息也被归档，就会真实丢失可用信息。当前实现把完整 older 批次交给摘要模型，只有真正参与摘要的消息才移动到 archivedMessages。

### Q052 `[高频]` Tool Call 恰好落在压缩边界上怎么办？

**参考回答：** `split_for_compaction()` 如果发现 recent 的第一条是 `role=tool`，会向前移动边界，把对应 assistant Tool Call 一起保留。这样不会留下孤立 Observation。

**测试证据：** `test_compaction_does_not_split_native_tool_protocol`。

### Q053 `[追问]` archivedMessages 还有什么用，既然已经有 summary？

**参考回答：** summary 用于模型当前上下文，archivedMessages 保存原始历史以便审计、调试和未来重新压缩。压缩控制活动上下文，不等于删除事实记录。

### Q054 `[现场题]` 如何演示自动压缩和手动压缩？

**参考回答：** 自动演示可准备超过阈值的 Session，再发送一条消息并观察 `compactionSummary`；手动演示执行 `/compact`。两者都应展示 summary、messages 和 archivedMessages 的前后变化。

### Q055 `[故障题]` 摘要模型返回空串或超长内容怎么办？

**参考回答：** 都视为压缩失败，不提交 Session 修改。原任务仍可基于未压缩历史继续执行，前提是底层模型上下文仍能接受该请求。

---

## 7. Step 5：Tool Registry 与 Agent Loop

### Q056 `[必问]` Tool、ToolResult 和 ToolRegistry 分别是什么？

**参考回答：** Tool 是能力声明，包含名称、描述、Schema、handler 和 SafetyLevel；ToolResult 是某一次执行的结构化成功或失败结果；ToolRegistry 管理 Tool、向模型生成原生 Schema、校验参数并执行 handler。

### Q057 `[必问]` 三个必做只读 Tool 是什么？

**参考回答：** `current_time` 返回带时区的本地时间，`list_files` 列出 Workspace 内文件，`read_file` 分页读取 Workspace 内 UTF-8 文本。当前实现还提供只读 `read_memory`。

### Q058 `[追问]` Tool Schema 是怎么提供给模型的？

**参考回答：** `ToolRegistry.openai_tools()` 把每个 Tool 转为 OpenAI-compatible function schema，通过 API 的 `tools` 字段传递。System Prompt 中的人类可读 Tool docs 只说明调用策略和审批语义，不能代替原生 Schema。

### Q059 `[必问]` 一次 read_file 调用为什么需要两次 LLM 请求？

**参考回答：** 第一次模型只能返回 `read_file` Tool Call；Runtime 真正读取文件后生成 `role=tool` Observation；第二次模型看到真实内容，才能总结启动方式并给最终回答。

### Q060 `[必问]` `tool_call_id` 为什么重要？

**参考回答：** 它把 assistant 发出的某个 Tool Call 与对应 Observation 精确关联，尤其在同批多个 Tool Call 时不能靠顺序或名字猜测。`ToolExecution.message()` 会原样写入同一个 call ID。

### Q061 `[追问]` Tool Result 为什么不能伪装成 user message？

**参考回答：** 原生协议要求 Observation 使用 `role=tool`，并携带 `tool_call_id` 和 Tool name。伪装成 user 会破坏消息语义，也无法可靠支持并行 Tool Call、Compaction 和 Approval 恢复。

### Q062 `[故障题]` 模型调用一个不存在的 Tool 会怎样？

**参考回答：** Registry 返回 `ToolResult.failure("Unknown tool")`，AgentLoop 把它作为 Observation 交给模型。预期业务错误不会让 Runtime 直接崩溃。

### Q063 `[故障题]` Tool 参数缺失、类型错误或不是 JSON Object 怎么办？

**参考回答：** LLMClient 首先保证 function arguments 是合法 JSON Object；Registry 再执行轻量 JSON Schema 校验。任一阶段失败都会产生明确错误，handler 不会在未经校验时执行。

### Q064 `[追问]` 一次模型响应最多允许几个 Tool Call？为什么？

**参考回答：** 默认最多 5 个。超过时整批一个都不执行，而是为每个调用生成失败 Observation，防止执行前几个、拒绝后几个造成部分副作用和状态歧义。

**测试证据：** `test_tool_batch_over_five_is_rejected_without_execution`。

### Q065 `[高频]` AgentLoop 的停止条件是什么？

**参考回答：** 模型不再请求 Tool 时，以 assistant 文本结束；遇到需要 Approval 的 Tool 时，返回等待状态并暂停；不可恢复异常则由入口边界展示错误。当前实现没有总 step 上限，这是需要主动说明的工程边界。

### Q066 `[故障题]` Tool handler 自己抛异常会怎样？

**参考回答：** `ToolRegistry.run()` 捕获异常并转换为 `ToolResult.failure`，保证 AgentLoop 仍能把错误作为 Observation 交给模型，而不是破坏整个进程。

### Q067 `[追问]` Tool 是如何自动发现的？

**参考回答：** Tool Builder 扫描 `sjtuclaw/tools/*.py`，寻找暴露 `make_tool(...)` 的模块，根据构造函数需要注入 Workspace、MemoryLoader、SkillLoader、ShellPool、DownloadStore 和当前 Session provider，再注册到 Registry。

### Q068 `[现场题]` 如何证明模型不能读取 `.env`？

**参考回答：** 当模型请求 `read_file({path: ".env"})` 时，路径先经过 `Workspace.resolve()` 和敏感路径过滤，Tool 返回失败。`list_files` 也会跳过 `.env`、密钥名称、runtime_data 和虚拟环境目录。

---

## 8. Step 6：Gateway、Web UI 与附件

### Q069 `[必问]` Gateway 在架构中的职责是什么？

**参考回答：** Gateway 负责 HTTP 参数校验、领域对象到 JSON payload 的转换、错误码映射和静态前端服务。它不自己拼 Context、不直接调用底层 LLM，也不执行 Scheduler 任务。

### Q070 `[高频]` 为什么 Web UI 不能保存 API Key？

**参考回答：** Key 属于服务端运行配置，前端只调用 Gateway API。如果 Key 进入浏览器存储、前端 bundle 或网络响应，就会暴露给用户和开发者工具。

### Q071 `[现场题]` `/api/chat` 的请求和响应包含什么？

**参考回答：** 请求包含 `message` 和 `session_id`。响应包含 `reply`、`pendingApprovals`、`compactionSummary` 和最新 Session 详情。当前接口是同步响应，请求期间前端显示忙碌状态。

### Q072 `[追问]` Gateway 如何集中处理错误？

**参考回答：** Session 不存在映射为 404；SessionStore、LLM、Workspace、Scheduler 和 Approval 等可预期领域异常在统一 handler 中映射为 400；路由不重复写 try-catch 文案。

**测试证据：** `test_gateway_maps_domain_errors_at_one_boundary`。

### Q073 `[必问]` 附件为什么不能上传后直接成为 Workspace 文件？

**参考回答：** 上传只代表文件进入当前 Session 的附件区，不代表用户批准模型修改 Workspace。模型要使用附件，必须调用 `copy_attachment_to_workspace`，并经过 WRITE Approval。

### Q074 `[必问]` 附件 metadata 如何按 Session 隔离？

**参考回答：** AttachmentStore 按 `session_id` 分配目录和 metadata 索引。复制 Tool 不接受任意源路径，只接受附件名，并通过当前 active session 解析源文件。

**测试证据：** `test_attachment_copy_is_bound_to_active_session`。

### Q075 `[故障题]` 上传文件超过大小限制怎么办？

**参考回答：** Gateway 以 1 MiB 块流式接收，累计超过 25 MiB 时关闭并删除半成品，返回 HTTP 413。只有完整写入后才记录 metadata。

### Q076 `[追问]` 两个浏览器标签页能否同时查看不同 Session？

**参考回答：** 可以。服务端没有 current-session 指针，每个请求都携带自己的 `session_id`，标签页的选择保存在客户端。

### Q077 `[现场题]` 图形化入口至少应该演示哪些功能？

**参考回答：** 发送消息、展示历史与错误、列出/创建/切换 Session、上传附件；高阶部分还应展示 Workspace、Approval、Task、Skill 和 Download。演示时要证明这些操作通过 Gateway 进入同一 Runtime。

---

## 9. Step 7：Scheduler 与定时任务

### Q078 `[必问]` Scheduler 是不是另一个 Agent？

**参考回答：** 不是。Scheduler 只负责保存计划、发现到期任务和触发；任务内容仍作为 user message 进入现有 `ClawRuntime.send_message_result()`。

### Q079 `[必问]` 支持哪些任务类型？

**参考回答：** 支持指定时间或延迟执行的一次性任务，以及固定秒数间隔的周期任务。CLI 表达式包括时间、`in <seconds>` 和 `every <seconds>`。

### Q080 `[必问]` ScheduledTask 保存哪些字段？

**参考回答：** 保存 `task_id`、content、`session_id`、`next_run_at`、kind、`interval_seconds`、status、创建/更新时间和完整 history。每次实际触发用 TaskRun 记录 run ID、开始、结束、outcome 和 result。

### Q081 `[追问]` 到期任务怎样进入正确 Session？

**参考回答：** Task 持久保存 `session_id`。Runner 调用 Runtime 时显式传该 ID，并把 `task_id` 作为 `origin_task_id`，所以结果写回对应 Session，Approval 完成后也能回写正确 TaskRun。

### Q082 `[必问]` 一次到期执行的流程是什么？

**参考回答：** `due()` 找到到期任务，`claim()` 创建未结束 TaskRun 并标记 running，Runner 调 Runtime；成功或失败后 `record_run()` 收束历史，finally 释放 running；周期任务再计算下一次时间。

### Q083 `[追问]` 周期任务如何避免重叠？

**参考回答：** SchedulerStore 在进程内维护 running 集合，`due()` 会排除已领取任务。下一次时间按上一轮完成时间加 interval 计算，因此同一个 Task 不会并发触发。

### Q084 `[故障题]` 任务执行中进程被杀，会不会永久卡在 running？

**参考回答：** 不会。running 只存在内存，磁盘上的 Task 仍是 scheduled，未闭合 TaskRun 在新进程展示为 interrupted。任务仍然到期，下一次轮询可以重跑，不需要启动修复 pass。

**测试证据：** `test_interrupted_run_reruns_without_a_repair_pass`。

### Q085 `[必问]` 哪些任务可以取消？

**参考回答：** 只有尚未领取且状态为 scheduled 的未来任务可以取消。running 或 waiting_approval 的任务已经开始执行，取消会造成副作用状态不确定，因此 Store 明确拒绝。

### Q086 `[追问]` 周期任务失败后还会继续吗？

**参考回答：** 会记录本次 failed outcome，然后按完成时间加 interval 安排下一次，Task 状态回到 scheduled。一次性任务失败则进入 failed，不再自动触发。

### Q087 `[高频]` 定时任务触发写文件并等待 Approval 时怎么办？

**参考回答：** Runner 将本次 TaskRun 标记为进程内 waiting_approval，不把它记录为失败。用户通过 CLI 或 Web 完成审批并恢复 Agent 后，Gateway 用 TurnResult 中的 task ID 调 `finish_approval_task()` 收束同一个 TaskRun。

### Q088 `[故障题]` Gateway 关闭后 Scheduler 是否继续运行？

**参考回答：** 不继续。当前 Scheduler Worker 跟随 Gateway lifespan 启停，这是教学版边界。Task 数据不会丢，但需要 Gateway 再启动后才继续检查到期任务。

### Q089 `[现场题]` 如何证明 Scheduler 复用了 Context、Tool 和 Memory？

**参考回答：** 创建一个需要引用当前 Session 历史或调用 read_file 的到期任务，执行后展示 Session 中新增的 user、assistant 和 Tool 消息。代码上 Runner 只调用 Runtime，不直接调用 LLMClient。

---

## 10. Step 8：Workspace、Advanced Tool 与 Approval

### Q090 `[必问]` Workspace 是什么？

**参考回答：** Workspace 是当前 Session 的项目根目录，也是文件 Tool、Shell cwd、附件复制和下载入口的默认边界。相对路径都基于它解析。

### Q091 `[高频]` Workspace 为什么绑定到 Session，而不是 Runtime 全局？

**参考回答：** 不同 Session 可能服务不同项目。Session 级 Workspace 可以保证历史、文件操作和 Shell 归属一致，也避免一个标签页切换目录影响其他会话。

**测试证据：** `test_each_session_uses_its_own_workspace`。

### Q092 `[故障题]` 模型传入 `../outside.txt` 会怎样？

**参考回答：** `Workspace.resolve()` 先组合并规范化路径，再检查结果是否等于 Workspace 根或位于其子目录。越界时抛出 `Path escapes workspace`，Tool 不执行。

### Q093 `[必问]` Update Tool 覆盖了哪些操作？

**参考回答：** `create_file` 只创建不存在的文件；`overwrite_file` 明确允许整体创建或覆盖；`edit_file` 用精确 old_text 替换第一个匹配项。三者都是 WRITE SafetyLevel，执行前必须 Approval。

### Q094 `[追问]` 为什么 create 和 overwrite 要拆成两个 Tool？

**参考回答：** 它们的风险语义不同。拆开后 Approval 面板能明确告诉用户模型是创建新文件，还是可能覆盖已有内容，避免把覆盖风险藏在一个布尔参数里。

### Q095 `[追问]` edit_file 为什么使用精确文本替换而不是固定行号？

**参考回答：** 行号容易在文件变化后漂移。精确 old_text 能先验证当前内容，再只替换第一个匹配；结果还返回 remaining_matches，方便模型判断是否仍有同样片段。

### Q096 `[必问]` 哪些 SafetyLevel 需要 Approval？

**参考回答：** WRITE、EXECUTE 和 CONTEXT_EXTENSION 需要；READ_ONLY 和 DOWNLOAD 不需要。安全策略由 Tool 的 SafetyLevel 集中决定，不靠名称硬编码。

### Q097 `[必问]` Approval 的核心数据结构是什么？

**参考回答：** `ApprovalRequest` 是入口看到的快照；`PendingCall` 保存单个 Tool Call 的结果或审批状态；`PendingTurn` 保存尚未闭合的完整 assistant Tool 批次；`ApprovalRegistry` 是当前 Runtime 进程内的事实来源。

### Q098 `[必问]` 为什么等待 Approval 时不能把 assistant Tool Call 直接写进 Session？

**参考回答：** 因为原生协议要求 assistant Tool Call 后必须有匹配的 `role=tool` Observation。审批尚未决定时写入一半，会留下未闭合协议，影响后续模型请求和 Compaction。

### Q099 `[追问]` user message 在等待 Approval 时是否已经保存？

**参考回答：** 已经保存。只有未闭合的 assistant Tool Call 批次暂存在 PendingTurn 内存中。这样用户请求可追踪，同时持久化消息协议保持闭合。

### Q100 `[必问]` 用户批准后发生什么？

**参考回答：** Registry 记录 approved；同批全部决定完成后，ApprovalFlow 按原顺序执行批准项；为 ToolResult 增加 approval ID 和状态；assistant 与全部 tool messages 一次性写入 Session；删除 PendingTurn；重建 Context 并恢复同一个 AgentLoop。

### Q101 `[必问]` 用户拒绝后发生什么？

**参考回答：** 真实 Tool handler 不执行。ApprovalFlow 生成 `ok=false`、包含拒绝原因的 ToolResult，闭合原 Tool Call，然后让模型基于拒绝结果解释或提出替代方案。

### Q102 `[追问]` 同一模型响应里有多个需要审批的 Tool 怎么处理？

**参考回答：** 每个 Tool Call 有独立 approval ID，但属于同一个 turn。ApprovalFlow 先收集完同批全部决定，最后才统一解析和执行，只有最后一个决定完成后才恢复模型。

**测试证据：** `test_multiple_approvals_resume_only_after_last_decision`。

### Q103 `[故障题]` 等待审批时用户又发送普通聊天会怎样？

**参考回答：** Runtime 检查目标 Session 的 pending approvals，直接返回等待提示，不插入新的普通 user message，防止在未闭合 Tool 协议中间插入对话。

**测试证据：** `test_plain_text_is_not_sent_to_model_while_approval_is_pending`。

### Q104 `[故障题]` Pending Approval 期间能切换 Workspace 吗？

**参考回答：** 不能。Runtime 明确要求先解决当前 Session 的 Approval，避免审批时展示的路径语义和实际执行时 Workspace 不一致。

### Q105 `[故障题]` Runtime 重启后 Pending Approval 会怎样？

**参考回答：** PendingTurn 和 ApprovalRegistry 是进程内状态，重启后会消失；已落盘的 user message 仍保留，未闭合 assistant Tool Call 从未写入，因此 Session 协议保持干净。这是当前设计边界，不应声称审批可跨重启恢复。

### Q106 `[必问]` new_shell 和 run_command 分别做什么？

**参考回答：** `new_shell` 为当前 Session 启动或替换一个 Workspace-bound 持久 Shell；`run_command` 在已经存在的同一个 Shell 中执行命令。两者都是 EXECUTE Tool，每次调用都需要 Approval。

### Q107 `[追问]` 如何证明 Shell 状态是持久的？

**参考回答：** 先运行命令改变 cwd 或设置环境变量，再运行第二条命令读取它们；第二次结果仍看到前一条状态，说明复用了同一个 Shell 进程。

### Q108 `[追问]` 不同 Session 会共享同一个 Shell 吗？

**参考回答：** 不会。SessionShellPool 用 active session ID 选择对应 ShellManager，不同 Session 有独立进程、cwd 和环境状态。

**测试证据：** `test_sessions_have_independent_persistent_shells`。

### Q109 `[故障题]` Shell 离开 Workspace 会怎样？

**参考回答：** 命令前后都检查 cwd。若结果 cwd 越界，当前 Shell 被关闭并返回失败，后续必须重新 new_shell。

### Q110 `[高频]` Shell 是不是绝对安全？

**参考回答：** 不是。当前实现有 Approval、Session 隔离、超时、输出截断和 cwd 边界，但不是操作系统沙箱，无法阻止命令通过其他绝对路径或网络访问系统资源。生产环境应使用容器或真正的 sandbox。

### Q111 `[必问]` create_download 为什么不需要显式 Approval？

**参考回答：** 它不修改文件内容，也不把文件正文返回模型，只为已有 Workspace 文件注册限时下载入口。用户的最终确认发生在前端点击下载时。

### Q112 `[追问]` Download Entry 保存在哪里，多久过期？

**参考回答：** DownloadStore 在 Gateway 进程内保存随机 ID、文件路径、session ID 和过期时间，默认一小时。Gateway 重启后旧 token 失效，但 Workspace 文件仍存在，可重新创建入口。

---

## 11. Step 9：Skill System

### Q113 `[必问]` Skill 是什么，和 System Prompt、Memory 有什么区别？

**参考回答：** Skill 是某一类任务的可复用工作方法，包含说明、模板和参考资料；System Prompt 是通用规则；Memory 是长期事实和偏好。Skill 只在相关任务中进入当前 Agent 回合。

### Q114 `[必问]` Skill 目录至少包含什么？

**参考回答：** 每个 Skill 至少有 `SKILL.md`，frontmatter 中包含 name 和 description，正文包含 instructions。可选 `assets/` 和 `references/` 文本资源。

### Q115 `[必问]` 当前实现了哪些 Skill？

**参考回答：** `course-report`、`material-summary` 和 `presentation-outline`。其中 course-report 满足 PDF 的必做要求，可生成结构化 Markdown 草稿并通过 Update Tool 和 Approval 保存。

### Q116 `[必问]` 显式调用和自动选择有什么区别？

**参考回答：** 显式调用由用户指定 Skill，Runtime 直接加载完整内容并构造 selected_skill Prompt；自动选择时模型先看到轻量索引，再调用 `load_skill(name, reason)`，因为它属于 CONTEXT_EXTENSION，必须先 Approval。

### Q117 `[追问]` 为什么自动选择 Skill 也需要 Approval？

**参考回答：** 虽然它不直接修改文件，但会显著扩展模型上下文和工作方式。Approval 让用户知道模型为何选择该 Skill，并符合 PDF 对自动选择可见性的要求。

### Q118 `[追问]` 用户拒绝自动 Skill 后会怎样？

**参考回答：** `load_skill` handler 不执行，模型收到 denied ToolResult；该 Skill 不会被视为已加载，也不会写入成功使用记录。

**测试证据：** `test_denied_auto_skill_is_not_recorded_as_used`。

### Q119 `[必问]` Skill 会不会绕过 AgentLoop 直接生成文件？

**参考回答：** 不会。Skill 只补充上下文和步骤，读取材料仍用只读 Tool，写文件仍用 Update Tool，执行命令仍用 Shell Tool，所有副作用继续经过 Approval。

### Q120 `[必问]` Skill usage 记录保存什么？

**参考回答：** 保存 Skill 名称、所属 Session、用户任务、来源 explicit/auto、自动选择原因、使用时间、最终结果和输出路径。只有完整回合结束后才记录成功使用。

---

## 12. 代码质量、测试与工程边界加试题

### Q121 `[高频]` 你们如何测试而不真实调用 LLM？

**参考回答：** LLMClient 对上层暴露项目自己的响应类型，测试可注入 Fake LLM，按预设顺序返回文本或 Tool Calls。Session、Task 和 Workspace 路径也可指向临时目录，实现离线、可重复测试。

### Q122 `[现场题]` 你认为最有价值的三个测试是什么？

**参考回答：** 可以选择：Approval 批次直到最后一个决定才恢复；Compaction 失败保留历史且不拆 Tool 协议；Scheduler 中断后无需修复 pass 就能重跑。这三类测试覆盖状态机、数据安全和跨模块组合。

### Q123 `[追问]` 为什么测试不仅检查最终文本，还检查 Session messages？

**参考回答：** 最终文本可能看起来正确，但消息协议、tool_call_id 或持久化顺序可能已经损坏。检查 Session 才能证明 Agent 回合在重启、Compaction 和后续对话中仍然可用。

### Q124 `[故障题]` 当前 JSON Store 能安全处理并发写吗？

**参考回答：** 不能保证。当前是教学用的简单整文件读写，没有文件锁和原子替换；两个重叠请求修改同一 Session 或 tasks.json 时可能发生后写覆盖。生产版应使用数据库、事务或按 Session 串行化。

### Q125 `[追问]` 为什么仍然选择 JSON 文件？

**参考回答：** 它透明、易验收、易手工查看，适合课程项目展示状态结构。答辩时要明确这是可解释性优先的教学选择，不代表生产系统最佳方案。

### Q126 `[故障题]` AgentLoop 会不会无限调用 Tool？

**参考回答：** 当前只限制单批最多 5 个 Tool Call，没有总 step 上限，异常模型可能持续循环。这是已知边界，改进方案是在 AgentLoop 增加总步数、总 Tool 数或时间预算，并用结构化停止原因返回。

### Q127 `[追问]` Trace 记录什么，是否持久化？

**参考回答：** Trace 记录 LLM response、Tool Call、Approval、Compaction、Memory 读取和 final 等事件。默认保存在内存，可通过 `runtime.save_trace(path)` 写成 JSONL；生产版可接日志系统和 request ID。

### Q128 `[高频]` 当前 Web Chat 为什么不做流式输出？

**参考回答：** 同步接口更容易保证教学版的状态和错误边界，尤其是 Tool 和 Approval 的完整回合语义。流式是后续改进，可用 SSE 或 WebSocket，但必须仍由 Runtime 控制消息提交时机。

### Q129 `[追问]` 如果要支持生产级安全，你会先改什么？

**参考回答：** 优先加入真正的 Shell sandbox、数据库事务和并发控制、持久化 Approval、精确 token budget、Agent 总步数限制、鉴权与审计日志。顺序应先保护副作用和数据一致性，再优化体验。

### Q130 `[高频]` 你们项目的主要技术债是什么？

**参考回答：** JSON 无并发锁、Shell 不是 OS 沙箱、Approval 和 Download token 是进程内状态、AgentLoop 无总 step 上限、Scheduler 依赖 Gateway 常驻、Web 非流式、Trace 默认内存。主动说明这些边界比声称“全部生产可用”更可信。

### Q131 `[追问]` 为什么说“功能完成”和“生产成熟”不是同一件事？

**参考回答：** Lab 验收关注闭环和模块复用，当前实现已经完成这些；生产成熟还要求鉴权、隔离、事务、可观测性、限流、容灾和部署治理。两者评价维度不同。

### Q132 `[现场题]` 如果老师随机打开一个文件，你最希望从哪里开始讲？

**参考回答：** 从 `runtime/runtime.py` 的 `send_message_result()` 开始，它能连接 Session、Compaction、ContextBuilder 和 AgentLoop；然后进入 `agent_loop.py` 看 Tool 循环，再进入 `approval_flow.py` 看暂停恢复。

---

## 13. 现场演示与压力追问题

### Q133 `[现场题]` 请用两分钟演示基础对话和 Session 隔离。

**参考回答：** 新建 Session A，输入名字和任务；新建 Session B，询问名字，证明不知道；切回 A 再问，证明能从 A 历史回答；最后重启并用 `--session` 继续 A，证明持久化。

### Q134 `[现场题]` 请现场演示一个只读 Tool。

**参考回答：** 请求“读取 README.md 并总结启动方式”，展示 LLM Tool Call、read_file 的 Observation 和最终回答。若有 Trace 面板，可指出同一个 tool_call_id 的配对。

### Q135 `[现场题]` 请现场演示 Approval 的批准分支。

**参考回答：** 请求创建一个新文件，先证明文件不存在；模型请求 create_file 后展示 approval ID；批准；再证明文件存在并展示最终 assistant 确认。重点说明批准前 handler 没有执行。

### Q136 `[现场题]` 请现场演示 Approval 的拒绝分支。

**参考回答：** 请求覆盖已有文件，拒绝并给原因；证明文件内容没变；展示 Session 中的 denied ToolResult 和模型基于拒绝原因给出的后续回答。

### Q137 `[现场题]` 请现场演示 Compaction 不丢历史。

**参考回答：** 使用预置长 Session 或 `/compact`；压缩前后比较 active messages、summary 和 archivedMessages；再问一个旧决定，证明模型能从 summary 继续；同时说明原文仍在 archive。

### Q138 `[现场题]` 请现场演示 Shell 的持久状态。

**参考回答：** new_shell 后运行第一条命令改变 cwd 或环境变量，再运行第二条命令读取状态。随后尝试离开 Workspace，展示 Shell 被关闭和错误结果。

### Q139 `[现场题]` 请现场演示附件到下载的完整闭环。

**参考回答：** 在 Session A 上传材料；让模型申请复制附件并批准；读取材料、生成报告、批准写入；调用 create_download；前端点击链接下载。再切 Session B 证明看不到 A 的附件 metadata。

### Q140 `[现场题]` 请现场演示一次性和周期任务。

**参考回答：** 创建一个短延时 once Task 和一个较短 interval 的 periodic Task；查看 list 和 history；执行 due；展示结果进入所属 Session；取消周期任务未来触发。

### Q141 `[现场题]` 请现场演示显式 Skill 和自动 Skill。

**参考回答：** 先用 `/skill course-report ...` 展示显式加载；再普通输入一个明显的报告任务，让模型请求 load_skill，展示 reason 和 Approval。最后查看 `/skill usage` 中 explicit 与 auto 记录。

### Q142 `[故障题]` 如果现场 LLM 网络失败，你怎么继续答辩？

**参考回答：** 先说明错误由 LLMError 清晰展示，user message 已持久化；再运行离线回归测试或使用预置 Session/Trace 讲消息路径。不要假装网络调用成功，也不要临时暴露 API Key。

### Q143 `[故障题]` 如果老师发现某个设计不是生产级，你怎么回答？

**参考回答：** 先承认边界，再说明 Lab 闭环、当前保护措施和具体升级方案。例如 Shell 不是 OS sandbox，但已有 Approval、cwd 检查、超时和 Session 隔离，生产版会增加容器沙箱。

### Q144 `[高频]` 你在这个项目里最难的部分是什么？

**参考回答：** 推荐回答 Approval 与原生 Tool 协议的组合：既要在用户决定前暂停副作用，又不能把未闭合 assistant Tool Call 写进 Session；决定完成后还必须恢复同一个 Agent 回合。回答时给出 PendingTurn 和 tool_call_id 证据。

### Q145 `[追问]` 如果重新做一次，你会最先重构哪里？

**参考回答：** 可以选择 Store 事务与并发控制、Agent step budget 或持久化 Approval。答案应说明优先级依据，例如数据一致性和副作用安全优先于 UI 动画。

### Q146 `[现场题]` CLI 等待单个 Approval 时有哪些快捷输入？

**参考回答：** 可以输入 `yes` 或直接回车批准当前单个请求，输入 `no` 或支持的中文取消表达拒绝。快捷输入只在确实存在 pending approval 时解释，不会作为普通 user message 发送给模型。

### Q147 `[追问]` 同时有多个 Pending Approval 时输入 yes 会怎样？

**参考回答：** CLI 只处理当前列表中的第一个请求，不会把一个模糊 yes 当成对全部高风险操作的批准。其他请求仍保持 pending，直到用户逐个决定。

### Q148 `[追问]` 为什么 CLI 不直接打印完整 Compaction Summary？

**参考回答：** 普通用户只需要知道本轮发生了压缩，完整 summary 可能很长并干扰对话输出。Session 和结构化 TurnResult 仍保存 summary 信息，需要调试时可从详情或数据文件查看。

### Q149 `[现场题]` `--workspace` 在新 Session 和已有 Session 中分别怎样工作？

**参考回答：** 默认新建 Session 时，`--workspace` 只决定该新 Session 的初始 Workspace；如果同时传 `--session <id>`，则只重新绑定那个指定 Session，不修改其他 Session。

### Q150 `[故障题]` 启动时传入不存在的 `--session` 会怎样？

**参考回答：** 启动明确失败并报告 Session not found，不会悄悄创建同名会话或退回另一个 Session。这样可以避免用户以为自己继续了旧上下文，实际却在空会话中工作。

### Q151 `[追问]` 一个回合审批恢复后还能再次产生新的 Approval 吗？

**参考回答：** 可以。ApprovalFlow 闭合当前批次并恢复 AgentLoop 后，模型可能基于第一个 Tool Result 再请求另一个高风险 Tool，于是形成新的 PendingTurn 和 approval ID。这仍属于同一个用户任务的后续步骤。

### Q152 `[追问]` 自动 Skill 的完整正文会不会在加载时被 Runtime 截断？

**参考回答：** SkillLoader 在用户批准后加载完整 SKILL.md 和文本资源，Runtime 不对 Skill 正文做静默裁剪。上下文长度控制应由更上层预算策略明确处理，不能加载一半却声称使用了完整 Skill。

### Q153 `[追问]` ContextBuilder 为什么复制 Session message 字典？

**参考回答：** 它用 `dict(message)` 把活动历史加入模型输入，避免后续调用方为请求添加临时字段时污染 Session 中的原对象。Store 仍然是完整事实来源。

### Q154 `[故障题]` Session 保存失败时会怎样？

**参考回答：** SessionStore 抛出带目标 Session 信息的 `SessionStoreError`，入口负责展示；不会把保存失败当成成功。生产版还应使用原子替换和事务，避免进程在整文件写入中途退出。

### Q155 `[必问]` 请用一分钟总结整个项目。

**参考回答：**

> SJTUClaw 是一个面向教学的最小 Agent Runtime。它从基础 LLM 调用扩展到多 Session、稳定上下文、Memory、Compaction、原生 Tool Calling、Gateway、Scheduler、Workspace、Approval 和 Skill。项目的关键不在单个功能，而在所有入口都复用同一个 ClawRuntime，并用标准 messages、tool_call_id 和结构化 Store 保持状态可追踪。对于 Shell 沙箱、JSON 并发、持久化 Approval 和 Agent step budget，我们也明确区分了当前闭环与生产级改进方向。

---

## 14. 老师可能要求你当场指出的代码位置

| 老师问什么 | 优先打开的文件 | 关键位置 |
| --- | --- | --- |
| 一次聊天如何开始 | `sjtuclaw/runtime/runtime.py` | `send_message_result()` |
| 模型和 Tool 如何循环 | `sjtuclaw/runtime/agent_loop.py` | `AgentLoop.run()`、`_complete()` |
| Approval 如何恢复 | `sjtuclaw/runtime/approval_flow.py` | `decide()`、`_resolve_turn()` |
| PendingTurn 保存什么 | `sjtuclaw/approval.py` | `PendingCall`、`PendingTurn`、`ApprovalRegistry` |
| 上下文顺序 | `sjtuclaw/context/builder.py` | `ContextBuilder.build()` |
| 压缩为何不丢历史 | `sjtuclaw/context/compaction.py` | `split_for_compaction()`、`compact_messages_with_llm()` |
| Session 字段与持久化 | `sjtuclaw/sessions/store.py` | `Session`、`SessionStore` |
| Tool 安全级别 | `sjtuclaw/tools/base.py` | `SafetyLevel`、`Tool.requires_approval` |
| Workspace 路径检查 | `sjtuclaw/tools/base.py` | `Workspace.resolve()` |
| Shell 状态与输出 | `sjtuclaw/shell.py` | `SessionShellPool`、`command_result()` |
| Scheduler 如何复用 Runtime | `sjtuclaw/scheduler/runner.py` | `run_due_tasks()` |
| Task 状态 | `sjtuclaw/scheduler/store.py` | `ScheduledTask`、`TaskRun`、`SchedulerStore` |
| Gateway 做什么 | `sjtuclaw/gateway/app.py` | `create_app()`、`chat()`、异常 handler |
| Skill 如何加载 | `sjtuclaw/skills/loader.py` | `SkillLoader.reload()`、`content()` |
| LLM 协议错误 | `sjtuclaw/llm/client.py` | `_request_message()`、`_parse_tool_call()` |

## 15. 答辩前最后检查清单

- [ ] 能在 30 秒内说清项目定位和统一 Runtime。
- [ ] 能画出 `入口 -> Runtime -> ContextBuilder -> AgentLoop -> Tool/Approval -> Session`。
- [ ] 能解释 `session_id`、`turn_id`、`tool_call_id`、`approval_id`、`task_id`。
- [ ] 能演示一个无 Tool 回合和一个只读 Tool 回合。
- [ ] 能分别演示 Approval 批准和拒绝。
- [ ] 能说明等待 Approval 时磁盘和内存各保存什么。
- [ ] 能说明 Compaction 的触发条件、提交时机和失败保护。
- [ ] 能说明 Memory catalog 与正文按需读取。
- [ ] 能证明 Scheduler、Gateway 和 Skill 没有绕过 Runtime。
- [ ] 能说明附件、Workspace 文件和 Download Entry 的区别。
- [ ] 能说明 Shell 不是 OS sandbox。
- [ ] 能主动说明 JSON 并发、Agent step 上限、持久化 Approval 等边界。
- [ ] 已准备网络失败时的离线测试或预置数据演示。
- [ ] `.env`、日志和截图中没有 API Key。
- [ ] 已运行完整离线回归测试，并知道关键测试验证什么。

## 16. 推荐练习顺序

1. 先练 Q001-Q010，保证架构不乱。
2. 再练 Q047-Q068，掌握 Compaction、Tool 和消息协议。
3. 重点练 Q090-Q112，Approval、Workspace 和 Shell 最容易被连续追问。
4. 练 Q078-Q089 和 Q113-Q120，准备高阶功能。
5. 最后用 Q133-Q155 做模拟答辩，要求自己脱稿回答并当场指代码。
