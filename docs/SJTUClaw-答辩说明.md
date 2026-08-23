# SJTUClaw 项目答辩详细说明

本文面向项目答辩准备，说明 SJTUClaw 的目标、工程组织、核心数据结构、端到端执行流程、各项功能的实现位置、当前边界以及建议的现场演示顺序。内容以当前主工程代码为准。

## 1. 项目定位

SJTUClaw 是一个本地 Agent Runtime。它并非只把用户输入转发给大模型，而是在模型前后增加了完整的运行时能力：

- 维护多个可持久化 Session；
- 组合 System Prompt、Soul、Memory、Skill、附件和会话历史；
- 通过 OpenAI-compatible 原生 Tool Calling 协议调用环境能力；
- 对写文件、运行命令和自动加载 Skill 等操作进行 Approval；
- 在长对话中压缩旧历史，同时保留原始归档；
- 通过 Gateway 同时服务 CLI、Web UI 和 Scheduler；
- 将定时任务、附件、下载入口、Skill 使用记录等状态统一保存。

最重要的设计原则是：**CLI、Gateway、Web UI、Scheduler、Skill 和 Approval 都复用同一个 `ClawRuntime`，没有各自直接调用 LLM。**

## 2. 技术栈与规模

| 层次 | 技术 |
| --- | --- |
| 后端语言 | Python 3.10+ |
| 模型协议 | OpenAI-compatible Chat Completions |
| Web 服务 | FastAPI + Uvicorn |
| 前端 | React 19 + TypeScript + Vite |
| UI 基础 | Radix Themes、Radix Accordion、Phosphor Icons |
| 持久化 | JSON、Markdown、本地文件系统 |
| 测试 | Python `unittest`、FastAPI TestClient |
| 依赖管理 | uv、npm |

当前主工程约包含 5500 行后端模块代码、3020 行前端源码和 641 行测试代码，共有 31 个自动化测试用例。

## 3. 总体架构

```text
CLI / Web UI / Scheduler
          |
          v
    FastAPI Gateway 或 CLI Adapter
          |
          v
       ClawRuntime
          |
   +------+------+----------------+
   |             |                |
   v             v                v
ContextBuilder  AgentLoop     ApprovalFlow
   |             |                |
   |             v                |
   |          LLMClient           |
   |             |                |
   +------> ToolRegistry <--------+
                 |
       Session / Memory / Skill
       Workspace / Shell / Files
       Attachment / Download
       Scheduler / Trace / Stores
```

### 各层职责

1. **入口层**只接收输入和展示输出。CLI 位于 `sjtuclaw/cli/`，HTTP API 位于 `sjtuclaw/gateway/`，Web UI 位于 `frontend/`。
2. **Runtime 层**负责业务编排。`ClawRuntime` 是所有入口的统一门面。
3. **Agent 层**负责模型与工具之间的循环。`AgentLoop` 只理解消息协议，不理解具体工具实现。
4. **上下文层**负责决定模型每轮能看到什么。
5. **能力层**包含 Tool、Memory、Skill、Workspace、Shell、Attachment、Scheduler 等模块。
6. **存储层**集中处理 UTF-8 文本和 JSON 的直接读写。

## 4. 工程目录组织

```text
DD-SJTUClaw/
├─ main.py                       进程入口和模式选择
├─ pyproject.toml                Python 依赖
├─ uv.lock                       Python 锁文件
├─ package.json                  前端依赖与构建命令
├─ vite.config.ts                Vite 开发代理与静态构建配置
├─ prompts/
│  ├─ system.md                  身份、行为与安全规则
│  └─ soul.md                    稳定表达风格与协作姿态
├─ skills/
│  ├─ course-report/SKILL.md
│  ├─ material-summary/SKILL.md
│  └─ presentation-outline/SKILL.md
├─ frontend/
│  ├─ index.html
│  └─ src/
│     ├─ App.tsx                 三栏应用壳与响应式面板状态
│     ├─ api.ts                  HTTP 请求封装
│     ├─ types.ts                前端 API 类型
│     ├─ useAgentWorkspace.ts    页面数据与动作模型
│     ├─ components/
│     │  ├─ SessionSidebar.tsx   Session 导航与管理
│     │  ├─ ChatPanel.tsx        消息区、输入区、附件上传
│     │  └─ InspectorPanel.tsx   Approval、Tool、Skill、Task 等面板
│     └─ styles.css              三栏独立滚动与响应式样式
├─ sjtuclaw/
│  ├─ config.py                  `.env` 与模型配置
│  ├─ paths.py                   Runtime 路径集中定义
│  ├─ storage.py                 JSON 与文本读写
│  ├─ approval.py                Approval 数据与状态迁移
│  ├─ attachments.py             Session 附件及元数据
│  ├─ workspace.py               Workspace、Download 与安全文件名
│  ├─ shell.py                   按 Session 隔离的持久 Shell
│  ├─ cli/commands.py            CLI 命令适配器
│  ├─ context/                   稳定上下文、组装、压缩
│  ├─ gateway/app.py             FastAPI 路由与 Scheduler 生命周期
│  ├─ llm/client.py              OpenAI-compatible 客户端
│  ├─ memory/loader.py           Markdown Memory
│  ├─ runtime/                   Runtime、AgentLoop、ApprovalFlow、Trace
│  ├─ scheduler/                 定时任务存储、执行与后台 Worker
│  ├─ sessions/store.py          Session JSON 存储
│  ├─ skills/loader.py           Skill Registry
│  └─ tools/                     Tool Registry 与 12 个内置 Tool
├─ tests/                         31 个回归测试
└─ runtime_data/                  运行时生成的数据，不应提交真实数据
```

## 5. 进程入口与配置

### `main.py`

`main.py` 只做四件事：

1. 使用 `argparse` 解析 `--model`、`--gateway`、`--host`、`--port`、`--session`、`--workspace`；
2. 创建 `LLMClient` 和 `ClawRuntime`；
3. 根据参数选择单次调用、交互式 CLI 或 Gateway；
4. 在退出时调用 `runtime.close()`，释放持久 Shell。

命令行模式下由 `_select_startup_session()` 决定本次使用哪个会话并返回它的 id：`--session <id>` 继续一个已有会话（id 不存在直接启动失败），不给参数则新建一个。这个 id 只在本进程内传递，因此在终端里跑一次不会影响正在运行的 Gateway。`--workspace` 决定新会话的默认目录；与 `--session` 同时给出时改绑那一个会话。

运行方式：

```powershell
# 交互式 CLI
uv run python main.py

# 单次调用
uv run python main.py "总结当前项目"

# Gateway、Web UI 与后台 Scheduler
uv run python main.py --gateway
```

### `sjtuclaw/config.py`

配置读取顺序为操作系统环境变量优先，其次项目根目录 `.env`，最后使用默认值。API Key 缺失会抛出 `ConfigError`，不会把 Key 写死在源码中。

```dotenv
LLM_API_KEY=
LLM_BASE_URL=https://models.sjtu.edu.cn/api/v1
LLM_MODEL=deepseek-chat
```

## 6. LLM 原生 Tool Calling

### `sjtuclaw/llm/client.py`

`LLMClient.complete()` 用于普通文本补全，例如 Memory 摘要和会话压缩；`complete_with_tools()` 用于 Agent Loop。

核心请求形态是：

```python
response = client.chat.completions.create(
    model=self.model,
    messages=list(messages),
    tools=tools,
    tool_choice="auto",
)
```

因此当前实现使用的是模型接口原生的 `tools`、`tool_choice` 和 `message.tool_calls`，不是让模型在文本中伪造 JSON 指令。

模型返回的每个 Tool Call 被解析为：

```python
LLMToolCall(call_id, name, arguments)
```

其中 `arguments` 必须是 JSON object，否则抛出 `LLMError`。

## 7. 一次普通 Agent 回合

入口最终调用 `ClawRuntime.send_message_result()`，执行顺序如下：

1. 找到并读取目标 Session；
2. 如果当前 Session 有未完成 Approval，则拒绝开始新回合；
3. 检查是否需要 Compaction；
4. 通过 Context Builder 构造模型消息；
5. 先把用户消息持久化到 Session；
6. 调用 `AgentLoop.run()`；
7. 模型若直接回答，保存 assistant 消息并结束；
8. 模型若请求 Tool，执行 Tool 或创建 Approval；
9. 若整批没有审批，把 assistant 与全部 `role=tool` 结果作为完整批次写回 Session；
10. 若包含审批，把整个未闭合批次暂存在 Runtime 内存，等决定齐全后再批量写回；
11. 再次调用模型，直到模型返回不含 Tool Call 的最终回答。

用户消息在 LLM 调用前保存。因此即使模型请求失败，用户输入仍然留在会话中，便于恢复和诊断。

## 8. Context Builder 与稳定上下文

### `sjtuclaw/context/stable.py`

启动时读取：

- `prompts/system.md`：身份、事实约束、工具规则和敏感信息边界；
- `prompts/soul.md`：长期稳定的语气和协作方式。

文件缺失或为空时使用代码内默认值。它们只在 Runtime 启动时读取，修改后需要重启。

### `sjtuclaw/context/builder.py`

每次模型调用的上下文顺序为：

```text
system prompt
  + Tool 文档
  + Skill 名称与摘要
  + Memory key 与 summary
  + 当前 Session 附件元数据
  + Workspace 路径
soul system message
session_summary system message（如果存在）
当前活动 Session messages
```

重要设计点：

- Session 文件与模型输入分开。Session 保存原始业务状态，Context Builder 负责转换；
- Memory 正文不会全部进入上下文，只有 key 和 summary；
- Skill 正文不会全部进入上下文，只有名称和 description；
- 附件只把元数据加入上下文，文件本体仍需通过 Tool 复制到 Workspace。

## 9. Session 管理

### 核心数据结构

`sjtuclaw/sessions/store.py` 中的 `Session` 包含：

| 字段 | 含义 |
| --- | --- |
| `session_id` | 唯一标识 |
| `title` | 展示标题 |
| `workspace` | 该 Session 唯一绑定的项目根目录 |
| `messages` | 当前活动消息 |
| `summary` | Compaction 生成的会话摘要 |
| `archived_messages` | 已压缩但仍保留的原始消息 |
| `skill_usage` | Skill 使用记录 |
| `created_at`、`updated_at` | 时间戳 |

每个 Session 独立保存为 `runtime_data/sessions/<id>.json`，磁盘上没有任何记录"当前是哪个 Session"的共享状态：CLI 把选择放在进程内存里，Gateway 由每个 HTTP 请求自带 Session id。旧版 Session 首次读取时会补入默认 Workspace 并立即重新保存。

`_normalize_messages()` 对磁盘数据进行协议校验：

- role 只能是 `user`、`assistant`、`system` 或 `tool`；
- assistant Tool Call 必须保留 id、function name 和字符串 arguments；
- Tool observation 必须含原始 `tool_call_id`；
- 仅包含 Tool Call 的 assistant 消息允许 `content=null`，读取时转为空字符串。

Session 支持创建、列出、切换、重命名和删除。切换只改变调用方自己的选择，不写磁盘。最后一个 Session 不允许删除，CLI 还会拒绝删除当前所在的 Session。删除 Session 时，Runtime 还会关闭该 Session 拥有的持久 Shell。

## 10. Compaction

### 触发条件

`CompactionConfig` 默认设置：

- 活动消息超过 24 条；或
- 活动内容超过 16000 字符；
- 最近保留约 8 条消息；
- Summary 最长 5000 字符。

### 安全压缩流程

1. `split_for_compaction()` 分为 older 与 recent；
2. 如果边界落在 Tool observation 上，向前移动边界，避免拆开 assistant Tool Call 与对应结果；
3. 把旧 Summary 和完整 older 消息提交给 LLM；
4. Summary 为空或超长则判定失败；
5. 只有摘要成功后才更新 Session；
6. older 进入 `archivedMessages`，recent 留在活动消息中；
7. 失败时 Runtime 捕获异常，原 Session 完全不变。

当前实现不裁剪待摘要消息的中间部分，因此不会发生消息未参与摘要却被归档的问题。后续再次压缩时，旧 Summary 会和新一批 older 一起生成增量摘要。

## 11. Tool、ToolResult 与 ToolRegistry

### 三者关系

```text
ToolRegistry 管理多个 Tool
Tool 描述一个可调用能力
ToolResult 表示一次执行结果
```

`Tool` 包含名称、描述、JSON Schema、handler 和 SafetyLevel。`ToolResult` 统一表示成功数据或失败原因。`ToolRegistry` 负责：

- 防止重复注册；
- 生成 OpenAI function schema；
- 校验必填参数、未知参数和基础类型；
- 查找并调用 handler；
- 把异常转为 `ToolResult.failure()`。

### 自动发现

`sjtuclaw/tools/builder.py` 扫描 `sjtuclaw/tools/*.py`。只要模块实现 `make_tool()`，Builder 就根据函数签名注入 Workspace、MemoryLoader、SkillLoader、ShellController 等依赖，并注册返回的 `Tool`。因此新增工具不需要修改中央注册列表。

### 内置 Tool

| Tool | SafetyLevel | 是否审批 | 功能 |
| --- | --- | --- | --- |
| `current_time` | READ_ONLY | 否 | 返回本地 ISO 时间 |
| `list_files` | READ_ONLY | 否 | 列出 Workspace 文件 |
| `read_file` | READ_ONLY | 否 | 分页读取 UTF-8 文本 |
| `read_memory` | READ_ONLY | 否 | 按精确 key 读取 Memory 正文 |
| `create_download` | DOWNLOAD | 否 | 创建一小时有效的下载入口 |
| `create_file` | WRITE | 是 | 创建不存在的文件 |
| `overwrite_file` | WRITE | 是 | 创建或整体覆盖文件 |
| `edit_file` | WRITE | 是 | 替换第一个精确文本匹配 |
| `copy_attachment_to_workspace` | WRITE | 是 | 复制当前 Session 附件 |
| `new_shell` | EXECUTE | 是 | 为当前 Session 创建持久 Shell |
| `run_command` | EXECUTE | 是 | 在持久 Shell 中执行命令 |
| `load_skill` | CONTEXT_EXTENSION | 是 | 自动加载 Skill 正文与文本资源 |

当前只限制单个模型响应最多 5 个 Tool Call。超过后整批返回结构化错误。Agent Loop 当前没有总 LLM step 上限，它在模型返回无 Tool Call 的消息时结束。

### Tool observation

工具执行后形成标准消息：

```json
{
  "role": "tool",
  "tool_call_id": "call_xxx",
  "name": "read_file",
  "content": "{\"ok\":true,\"path\":\"README.md\"}"
}
```

结果不是 user 消息，也不是 Runtime 伪造的自然语言。

## 12. Workspace、文件与 Shell

### Workspace

Workspace 是文件 Tool 的根目录。每个 Session 在自己的 JSON 中保存 `workspace`，因此历史、附件、Shell、定时任务和文件操作共享同一个 Session 边界。`Workspace.resolve()` 将模型给出的相对路径解析为绝对路径，并拒绝：

- 使用 `..` 等方式逃出 Workspace；
- `.env` 与 `runtime_data`；
- 名称中含 `key` 的文件；
- `.pem`、`.p12`、`.pfx` 等密钥文件。

存在待审批请求时不允许修改该 Session 的 Workspace，避免 Approval 保存的目录快照与恢复后的 Agent 上下文不一致。

### 持久 Shell

`ShellManager` 启动一个真实的长期进程：Windows 使用隐藏 `cmd.exe`，其他系统使用 bash 或 sh。每次命令后通过随机 marker 从 stdout/stderr 中分离：

- 可见输出；
- return code；
- 当前 cwd；
- 当前环境变量。

因此 `cd`、环境变量和 shell 状态可以延续到下一条命令。

`SessionShellPool` 在每个 Workspace 内按 Session 保存独立 `ShellManager`，防止两个 Session 共享 cwd、环境变量或 PID。修改某个 Session 的 Workspace 或删除 Session，只关闭该 Session 对应的 Shell。

必须如实说明：当前 Shell 的安全边界主要是 Approval 和执行前后 cwd 必须位于 Workspace。它不会静态过滤每个命令参数，也不是操作系统级沙箱。不可信命令仍应放入真正的容器或沙箱执行。

## 13. Approval 流程

需要审批的 SafetyLevel：

- WRITE；
- EXECUTE；
- CONTEXT_EXTENSION。

审批运行态只有一个事实来源：`ApprovalRegistry._turns`。每个 `PendingTurn` 保存整个尚未闭合的 assistant/tool 批次、用户任务和 Skill 元数据，其中 `PendingCall` 保存单个调用的参数、结果或审批决定。CLI/Gateway 需要展示时，才从 PendingCall 和 PendingTurn 临时生成 `ApprovalRequest` 快照。执行工具时，Runtime 根据 session 重新取得当前 Workspace，不在审批状态里复制路径。

状态只有三种：

```text
pending
  -> approved
  -> denied
```

详细过程：

1. 模型请求高风险 Tool；
2. Runtime 生成进程内 approval_id，并把 assistant 消息、同批已完成结果和待审批调用一起保存为唯一的 PendingTurn；
3. 此时不把未闭合的 assistant/tool 批次写入 Session；
4. 用户的批准或拒绝只先记录决定，不单独执行其中一个工具；
5. 同一 turn 的全部 Approval 都有决定后，按原始顺序执行批准项，并为拒绝项生成失败 ToolResult；
6. assistant 与全部 `role=tool` 消息使用原 `tool_call_id` 配对，作为一个完整批次写回 Session；
7. Runtime 删除 PendingTurn，恢复 Agent 回合；
8. 模型根据真实 Tool Result 继续回答。

PendingTurn 不落盘，ApprovalRequest 只是它的临时展示快照。进程退出后旧审批直接取消，Session 保留已经写入的用户消息和此前完成的对话，但不会留下缺少 Tool Result 的 assistant tool_calls。这样避免恢复一项用户已经看不到、上下文也可能变化的旧授权。当前演示版本仍不处理“Tool 已执行但进程在保存结果前崩溃”的事务恢复问题。

## 14. Memory

Memory 使用 Markdown 文件保存于 `runtime_data/memory/`，每条包含：

```yaml
---
key: "preferred-language"
summary: "用户希望默认使用中文回答。"
---

完整正文
```

手动 `/memory add` 或 `/memory set` 时，Runtime 先调用 LLM 生成一句不超过 240 字符的摘要，再保存 key、summary 和 content。

每轮上下文只加入 `key: summary` 目录。模型需要正文时调用 `read_memory(key)`。这样 Memory 数量增加后不会把所有正文永久塞进 System Prompt。

模型没有 `save_memory` Tool。只有用户显式 CLI 命令可以修改长期 Memory，避免模型自行污染稳定记忆。旧格式 Memory 没有 summary 时，Loader 使用第一段作为兼容摘要。

## 15. Skill System

Skill 位于 `skills/<name>/SKILL.md`，front matter 至少包含 name 和 description。`SkillLoader` 扫描目录并收集 `assets/`、`references/` 中的文本资源。

### 两种调用方式

1. **显式调用**：`/skill course-report <task>`。用户已明确选择，所以 Runtime 直接加载完整指令。
2. **自动选择**：模型看到 Skill 名称和 description 后调用 `load_skill(name, reason)`。因为完整内容会扩展上下文，所以需要 Approval。

无论哪种方式，最终任务仍由同一个 Agent Loop 执行。Skill 不是另一个 Agent，也不会绕过 Tool、Workspace 或 Approval。

Session 记录 Skill 名称、来源 explicit/auto、选择原因、用户任务、最终结果、输出路径和使用时间。

内置 Skill：

- `course-report`；
- `material-summary`；
- `presentation-outline`。

## 16. 附件与下载

### 附件

Gateway 接受 multipart 上传，单文件上限 25 MiB。文件按 Session 保存到 `runtime_data/attachments/<session>/`，元数据包含名称、大小、Content-Type 和上传时间。

模型上下文只看到附件元数据。若要处理附件，模型调用 `copy_attachment_to_workspace`，经 Approval 后复制到 Workspace。Tool 从当前活动 Session 取附件，避免跨 Session 访问同名文件。

### 下载

`create_download` 为 Workspace 中已有文件创建 DownloadEntry，包括 download_id、session_id、创建时间和过期时间。默认 TTL 为 3600 秒。Gateway 通过 `/api/downloads/<id>` 返回文件，查询时自动丢弃过期记录。

下载令牌只保存在 Gateway 进程的内存里，不写磁盘：它只在用户这次使用期间有意义，Gateway 重启后全部失效，前端重新拉一次列表即可。TTL 保留下来是链接自身的安全约束，不是为了清理文件。

## 17. Scheduler

### 数据结构

`ScheduledTask` 保存 task_id、content、session_id、next_run_at、kind、interval_seconds、status 和 history。每次运行对应一个 `TaskRun`。

磁盘上只记录重启后依然为真的状态：`scheduled`、`done`、`failed`、`cancelled`。**"正在运行"和"等待审批"都不落盘**：前者保存在 `SchedulerStore._running`，后者保存在 `_waiting_approval`。因此任务执行或等待审批时，磁盘上的 task 仍是 `scheduled`，当前 `TaskRun.outcome` 仍为空；同一进程的 `display()` 会补算出 `running` 或 `waiting_approval`。进程退出后两个集合和 Runtime 的 PendingTurn 一起消失，未结束 run 显示为 `interrupted`，到期任务自然重跑，不需要启动修复扫描。

支持三种计划表达式：

```text
in 30
every 3600
2026-07-23T20:00:00+08:00
```

### 执行流程

```text
SchedulerWorker 每秒检查
-> SchedulerStore.due()           只返回 scheduled、到期、本进程未领取的任务
-> claim()                        写一条未结束的运行记录 + 内存标记
-> ClawRuntime.send_message_result(task.content, session_id)
-> 正常完成: record_run()
-> 等待审批: record_waiting_approval()  仅在内存标记 waiting_approval
-> Approval 完成后: finish_approval_task()
-> finally: release()             配平内存标记
```

定时任务使用同一个 Session、Context Builder、Memory、Tool Registry 和 Agent Loop，结果写回所属 Session。

一次性任务成功后为 `done`，失败后为 `failed`。周期任务每次完成后按“完成时间 + interval”计算下一次时间并回到 `scheduled`。只有 `scheduled` 且本进程既没在跑、也没等待审批的任务能取消。

Gateway lifespan 启动 `SchedulerWorker`，普通 CLI 模式不会持续轮询，只能执行 `/task run-due`。重启后不需要修复磁盘状态：新的 Store 没有 `_running` / `_waiting_approval` 标记，因此会把未结束 run 展示为 `interrupted`，并重新领取仍然到期的 scheduled 任务。当前不支持完整 cron，只支持 ISO 时间、延迟秒数和固定秒数间隔。

## 18. Gateway 与 Web UI

### Gateway

`sjtuclaw/gateway/app.py` 创建 FastAPI 应用，并在 lifespan 中启动和停止 SchedulerWorker。主要 API 分组：

| 分组 | 路由能力 |
| --- | --- |
| Session | 列表、详情、创建、重命名、删除 |
| Chat | 发送消息并返回 TurnResult 与 Session |
| Workspace | 按 Session 查询和设置路径 |
| Approval | 列表、批准、拒绝 |
| Download | 按 Session 列表和文件下载 |
| Attachment | 按 Session 列表和上传 |
| Task | 列表、创建、取消 |
| Skill | 列表、详情、显式运行 |

Gateway 只是适配器，所有 Agent 行为都调用 ClawRuntime。

Gateway 自身不保存"当前是哪个 Session"，因此没有"切换会话"这类服务端路由：凡是触碰会话状态的请求都必须自带 Session id（`/api/chat`、`/api/skills/{name}/run`、`/api/tasks` 放在 body 里，`/api/downloads` 放在查询参数里，Workspace 与附件放在路径里）。切换会话只是前端换一个自己记住的 id，不产生任何写操作，所以两个标签页可以同时停在不同会话上。

### Web UI

前端生产构建输出到 `sjtuclaw/gateway/static/`，FastAPI 根路由返回构建后的 `index.html`。开发模式下 Vite 把 `/api` 代理到 8000 端口。

页面结构：

- `SessionSidebar`：Session 搜索、创建、切换（纯前端选择）、重命名、删除；
- `ChatPanel`：对话历史、错误提示、压缩通知、忙碌状态、附件上传和消息输入；
- `InspectorPanel`：Approval、Tool Activity、Skill、Task、Files、Downloads、Workspace；
- `useAgentWorkspace`：集中获取页面快照，并封装所有用户动作；
- `api.ts`：统一处理 HTTP 非 2xx 错误；
- `types.ts`：保持前端与 Gateway payload 一致。

三栏区域独立滚动，1200px 以下 Inspector 变为抽屉，760px 以下 Session Sidebar 也变为抽屉。页面提供 Loading、Empty、Error、Notice 和 Pending 状态，并支持 `prefers-reduced-motion`。

当前消息请求是同步 HTTP POST，不是流式输出。Scheduler 后台变化也不会自动推送到浏览器，需要用户刷新或完成其他动作后重新拉取快照。

## 19. 持久化与并发边界

`sjtuclaw/storage.py` 只保留三个简单函数：读取 JSON、写入 JSON、写入文本。写入通过 `Path.write_text()` 直接完成，不实现文件锁、原子替换或 Windows 重试。

因此演示时应避免同时修改同一个 Session 或任务文件，也应正常关闭程序。后续如需面向生产环境运行，可以增加数据库事务或临时文件原子替换。

## 20. Trace

`TraceRecorder` 在内存中记录：

- `llm_response`；
- `tool_call`；
- `tool_batch_rejected`；
- `approval_created`、`approval_approved`、`approval_denied`；
- `context_compacted`、`compaction_failed`；
- `memory_write`、`memory_retrieve`；
- `final`。

调用 `runtime.save_trace(path)` 可输出 JSONL。当前 Trace 不会自动持久化。

## 21. CLI 命令

```text
/help
/compact
/session list|new|switch|rename|delete|show
/memory add|list|show|set|delete
/task list|add|cancel|history|run-due
/skill list|show|usage|<name> <task>
/workspace show|set
/approval list|approve|deny
/exit
```

内部命令由 CLI 直接处理，不会当作普通 user message 发送给模型。

## 22. 测试策略

项目当前有 30 个自动化测试，重点覆盖：

- Approval 执行、拒绝、多 Approval 和续跑后二次 Approval；
- Session 有未决 Approval 时阻止新回合；
- 用户消息在 LLM 失败时仍然持久化；
- 单次响应超过 5 个 Tool Call 时整批拒绝；
- Compaction 成功、失败、Tool 协议边界和完整旧历史；
- Memory 目录与正文按需读取；
- Skill 显式调用、自动审批、拒绝和资源完整加载；
- Session 保存和损坏数据错误提示；
- Session 间 Shell 隔离、cwd 与环境持久化；
- 附件 Session 绑定、下载 TTL；
- Scheduler 到期执行、历史、取消限制、后台 Worker；
- Gateway 的 Task、Skill、Attachment、Approval 和静态资源。

运行测试：

```powershell
uv run python -m unittest discover -s tests -t . -q
npm run typecheck
npm run build
```

## 23. 建议的答辩演示顺序

### 演示一：基础对话与 Session

1. 启动 `uv run python main.py --gateway`；
2. 打开 `http://127.0.0.1:8000`；
3. 新建两个 Session，分别提问；
4. 来回切换，证明历史隔离和持久化。

### 演示二：原生 Tool Call

1. 设置一个安全的演示 Workspace；
2. 询问“列出当前目录并读取 README.md”；
3. 在 Inspector 的 Activity 中展示 assistant Tool Call 与 Tool Result；
4. 强调结果以 `role=tool` 写回，而不是伪装成 user。

### 演示三：Approval 闭环

1. 请求 Agent 创建一个小文件；
2. 展示 pending Approval 的工具名、参数和 Workspace；
3. 先演示一次拒绝，让模型看到拒绝 observation；
4. 再发起并批准，展示 Tool 执行和同一回合续跑。

### 演示四：Memory 与 Skill

1. CLI 执行 `/memory set answer-language 默认使用中文回答`；
2. 展示 Memory 文件中的 key、summary 和正文；
3. 让模型在需要时调用 `read_memory`；
4. 显式运行 `course-report`，再展示 Skill Usage。

### 演示五：Scheduler

1. 创建 `in 10` 的一次性任务；
2. 等待后台 Worker 触发；
3. 展示任务从 scheduled 到 running 再到 done；
4. 切回所属 Session，展示任务内容和 assistant 结果已进入历史。

### 演示六：Compaction

由于现场堆积 24 条消息耗时较长，建议准备一个测试 Session，或通过 `/compact` 手动触发。展示 summary、active messages 和 archivedMessages 的变化，并说明失败时原历史不会修改。

## 24. 答辩常见问题

### 为什么要有 ClawRuntime，入口直接调用 LLM 不行吗？

直接调用会导致 CLI、Gateway 和 Scheduler 各自实现 Session、Context、Tool 和 Approval，产生行为不一致。ClawRuntime 把这些能力集中在一条执行链中，入口只做协议适配。

### Tool Registry、Tool 和 ToolResult 有什么区别？

Tool 是一个能力定义，ToolResult 是一次执行结果，ToolRegistry 管理所有 Tool、生成模型 schema、校验参数并调用 handler。

### 为什么 Tool Result 不能伪装成 user？

原生协议通过 `tool_call_id` 把 assistant 请求和 observation 精确关联。伪装成 user 会破坏消息语义，也不利于并行 Tool Call 和 Approval 续跑。

### 为什么 Memory 不把正文全部放入 Prompt？

长期 Memory 会持续增长。只放 key 与 summary 能控制上下文体积，真正相关时再通过 `read_memory` 获取正文。

### Approval 为什么要恢复原回合？

工具执行不是最终回答。模型必须看到批准、拒绝或执行结果，才能解释结果并完成用户任务，所以需要写入 observation 后继续 Agent Loop。

### Scheduler 是不是另一个 Agent？

不是。Scheduler 只负责何时触发，把任务内容作为 user message 交给现有 ClawRuntime。

### Shell 是否绝对安全？

不是。当前实现提供用户 Approval、Session 隔离、超时和 cwd 边界，但不是 OS 沙箱。答辩时应主动说明这个边界。

## 25. 当前边界与后续改进

- Agent Loop 无总 step 上限，异常模型可能持续调用工具；
- 上下文预算使用字符数和消息数，不是精确 token；
- Shell 不是操作系统沙箱；
- 当前 JSON Store 没有并发锁，同时修改同一文件可能发生更新覆盖；
- Scheduler 依赖 Gateway 进程持续运行，不支持 cron；
- Web Chat 使用同步响应，不支持流式输出；
- 前端没有服务器推送，后台任务变化需要刷新；
- Trace 默认只保存在内存。

这些属于工程增强点，不影响当前主要功能闭环。答辩时应把“已经完成的闭环”和“生产级强化方向”区分开。

## 26. 一分钟项目总结

SJTUClaw 的核心不是某个页面或某个 Tool，而是一个统一的 Agent Runtime：它把稳定上下文、Session、Memory、Compaction、原生 Tool Calling、Approval、Workspace、Skill 和 Scheduler 组合成一条可持久化、可恢复、可从多个入口复用的执行链。项目最有代表性的实现是 `ClawRuntime + AgentLoop + ApprovalFlow + ToolRegistry` 四层分工，以及所有结果都回到标准 Session 消息协议中。
