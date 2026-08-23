# DD-SJTUClaw

SJTUClaw 是一个基于 SJTU OpenAI-compatible 模型接口的轻量级 Agent Runtime，提供：

- Python CLI：单次提问或多轮交互式会话；
- FastAPI Gateway：为 Web UI 提供会话、记忆、审批、附件和定时任务 API；
- React + TypeScript + Vite Web UI；
- 工具调用、审批流、持久化会话、长期记忆、技能加载和任务调度。

## 运行环境

推荐在 Windows 10/11、macOS 或 Linux 上运行：

- Python 3.10 或更高版本；
- Node.js 18 或更高版本（仅在需要重新构建前端时使用）；
- Git（可选）；
- 可访问 SJTU OpenAI-compatible API 的网络环境。

后端使用 Python，主要依赖 FastAPI、Uvicorn 和 OpenAI Python SDK；前端使用 React、TypeScript 和 Vite。

## 配置

复制配置模板并填写模型 API 信息：

```text
LLM_API_KEY=你的_API_Key
LLM_BASE_URL=https://models.sjtu.edu.cn/api/v1
LLM_MODEL=deepseek-chat
```

将以上内容保存为项目根目录的 `.env`。`.env` 可能包含密钥，禁止提交或放入压缩包；提交时只保留 `.env.example`。

## 安装依赖

### Python 依赖（推荐使用 uv）

```bash
uv sync
```

如果没有安装 uv，也可以使用 Python 虚拟环境和 pip 安装 `pyproject.toml` 中的依赖。

### 前端依赖（仅需重新构建前端时）

```bash
npm install
```

压缩包已包含 `sjtuclaw/gateway/static/` 下的前端构建结果，通常无需先执行 `npm install`。

## 启动方法

所有命令均在项目根目录执行。

### 交互式 CLI

```bash
uv run python main.py
```

启动后可以连续输入问题。常用命令包括 `/session list`、`/session new <标题>`、`/memory list`、`/task list` 和 `/exit`。

### 单次提问

```bash
uv run python main.py "请用一句话介绍你自己"
```

### Web UI（推荐演示方式）

```bash
uv run python main.py --gateway
```

然后在浏览器打开 <http://127.0.0.1:8000>。

可选参数：

```text
--host 127.0.0.1   监听地址
--port 8000        监听端口
--model <名称>     覆盖 .env 中的模型名称
--workspace <路径> 设置新会话的工作区
--session <ID>     继续已有会话
```

### 前端开发模式

需要修改 `frontend/` 后实时预览时，在另一个终端执行：

```bash
npm run dev
```

发布或提交前重新生成后端静态资源：

```bash
npm run build
```

## 测试

运行离线回归测试：

```bash
uv run python -m unittest discover -v
```

检查前端 TypeScript：

```bash
npm run typecheck
```

## 项目结构

```text
main.py                         命令行入口
sjtuclaw/                       Python 后端与运行时
  cli/                          交互式 CLI
  gateway/                      FastAPI 网关及已构建静态前端
  runtime/                      AgentLoop、Runtime、审批流
  tools/                        内置工具
  memory/, scheduler/, sessions/ 持久化记忆、任务和会话
frontend/                       React + TypeScript 前端源码
prompts/                        稳定系统提示词
skills/                         可加载技能（每个技能含 SKILL.md）
tests/                          离线测试
docs/, reports/                 项目设计、答辩和实现说明
pyproject.toml, uv.lock         Python 依赖与锁定版本
package.json, package-lock.json 前端依赖与锁定版本
```

运行过程中生成的会话、任务、记忆和附件位于 `runtime_data/`，该目录属于本地运行数据，不包含在源码提交包中。

## 源码压缩包说明

提交的压缩包应包含 Python 源码、前端源码、后端静态资源、提示词、技能、测试、文档以及依赖清单；应排除：

- `.git/`、`.venv/`、`.venv-wsl/`、`node_modules/`；
- `runtime_data/`、`tmp/`、`__pycache__/` 和构建缓存；
- `.env`、API Key、个人会话/附件数据；
- 历史版本的 `.zip` 文件和临时实验文件。

解压后进入包含 `main.py` 和 `pyproject.toml` 的目录，按本 README 的配置、安装和启动命令运行即可。

## 注意事项

本项目是课程演示/研究原型。工具执行、文件写入和下载等操作会进入审批流程；请不要在未审查的环境中执行不可信命令，也不要把真实密钥或个人数据放入提交包。
