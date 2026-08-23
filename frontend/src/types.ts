// 本文件镜像 Gateway payload。字段名保持后端 camelCase，不在组件中二次转换。
export type ToolCall = {
  id?: string;
  function: {
    name: string;
    arguments: string;
  };
};

export type Message = {
  // tool_call_id 将 observation 与 assistant 的原生 Tool Call 精确关联。
  role: "assistant" | "user" | "system" | "tool" | "error";
  content?: string | null;
  name?: string;
  tool_call_id?: string;
  tool_calls?: ToolCall[];
};

export type SkillUsage = {
  skill: string;
  sessionId: string;
  task: string;
  source: string;
  reason?: string;
  result?: string;
  outputPath?: string;
  usedAt: string;
};

export type SessionSummary = {
  sessionId: string;
  title: string;
  workspace: string;
  messageCount: number;
  archivedMessageCount: number;
  hasSummary: boolean;
  createdAt: string;
  updatedAt: string;
  skillUsage: SkillUsage[];
};

export type SessionDetail = SessionSummary & {
  // 列表页只用 Summary；进入当前会话时才携带完整活动消息和压缩摘要。
  messages: Message[];
  summary?: string | null;
};

export type Approval = {
  approvalId: string;
  tool: string;
  arguments: Record<string, unknown>;
  sessionId: string;
  workspace: string;
  status: string;
  reason?: string;
};

export type Attachment = {
  name: string;
  size: number;
  contentType: string;
  uploadedAt: string;
};

export type DownloadEntry = {
  expiresAt: string;
  [key: string]: unknown;
};

export type Skill = {
  name: string;
  description: string;
};

export type LongTermMemory = {
  key: string;
  summary: string;
  content?: string;
};

export type WorkspaceDirectory = {
  name: string;
  path: string;
};

export type WorkspaceDirectoryListing = {
  sessionId: string;
  current: string;
  parent?: string | null;
  roots: WorkspaceDirectory[];
  directories: WorkspaceDirectory[];
};

export type TaskRun = {
  status: string;
  result?: string | null;
  startedAt?: string;
  finishedAt?: string;
};

export type ScheduledTask = {
  taskId: string;
  status: string;
  kind: string;
  intervalSeconds?: number | null;
  nextRunAt?: string | null;
  sessionId: string;
  content: string;
  history: TaskRun[];
};

export type TurnResponse = {
  reply: string;
  pendingApprovals: string[];
  compactionSummary?: string | null;
  session: SessionDetail;
};
