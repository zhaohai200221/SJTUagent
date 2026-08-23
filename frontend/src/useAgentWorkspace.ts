// 页面级状态与动作模型。组件不直接 fetch，所有写操作完成后统一刷新快照。
// 「当前会话」完全由这里持有：服务端不记录任何选择，每个请求自己带 session_id，
// 因此两个标签页可以各看各的会话而互不影响。
import { useCallback, useEffect, useRef, useState } from "react";
import { api, jsonRequest } from "./api";
import type {
  Approval,
  Attachment,
  DownloadEntry,
  LongTermMemory,
  ScheduledTask,
  SessionDetail,
  SessionSummary,
  Skill,
  TurnResponse,
  WorkspaceDirectoryListing,
} from "./types";

type SessionsResponse = {
  sessions: SessionSummary[];
};

type WorkspaceSnapshot = {
  // 一次快照覆盖三栏所需数据，避免组件各自保存可能互相矛盾的副本。
  sessions: SessionSummary[];
  currentSession: SessionDetail;
  approvals: Approval[];
  attachments: Attachment[];
  downloads: Record<string, DownloadEntry>;
  skills: Skill[];
  memories: LongTermMemory[];
  tasks: ScheduledTask[];
  workspace: string;
};

export function useAgentWorkspace() {
  const [snapshot, setSnapshot] = useState<WorkspaceSnapshot | null>(null);
  const [initialLoading, setInitialLoading] = useState(true);
  const [pendingAction, setPendingAction] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  // 用 ref 保存选择，动作回调才能保持稳定引用而不用重建整套 useCallback。
  const selectedSessionId = useRef<string | null>(null);

  const fetchSnapshot = useCallback(
    async (preferredId: string | null): Promise<WorkspaceSnapshot> => {
      // 先取列表才能决定目标会话：会话可能已被别处删除，或者这是首次打开。
      let sessions = (await api<SessionsResponse>("/api/sessions")).sessions;
      if (!sessions.length) {
        await api<SessionDetail>("/api/sessions", jsonRequest("POST", { title: null }));
        sessions = (await api<SessionsResponse>("/api/sessions")).sessions;
      }
      // 列表按更新时间倒序，因此没有有效选择时落到最近用过的那个会话。
      const sessionId =
        preferredId && sessions.some((item) => item.sessionId === preferredId)
          ? preferredId
          : sessions[0].sessionId;
      const scoped = encodeURIComponent(sessionId);

      const [
        currentSession,
        approvalsData,
        skillsData,
        memoriesData,
        tasksData,
        attachmentsData,
        downloadsData,
      ] = await Promise.all([
        api<SessionDetail>(`/api/sessions/${scoped}`),
        api<{ approvals: Approval[] }>("/api/approvals"),
        api<{ skills: Skill[] }>("/api/skills"),
        api<{ memories: LongTermMemory[] }>("/api/memories"),
        api<{ tasks: ScheduledTask[] }>("/api/tasks"),
        api<{ attachments: Attachment[] }>(`/api/sessions/${scoped}/attachments`),
        api<{ downloads: Record<string, DownloadEntry> }>(
          `/api/downloads?session_id=${scoped}`,
        ),
      ]);

      return {
        sessions,
        currentSession,
        approvals: approvalsData.approvals,
        attachments: attachmentsData.attachments,
        downloads: downloadsData.downloads,
        skills: skillsData.skills,
        memories: memoriesData.memories,
        tasks: tasksData.tasks,
        workspace: currentSession.workspace,
      };
    },
    [],
  );

  const load = useCallback(
    async (preferredId: string | null) => {
      try {
        const next = await fetchSnapshot(preferredId);
        selectedSessionId.current = next.currentSession.sessionId;
        setSnapshot(next);
        setError(null);
        return next;
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : "Unable to load the workspace.");
        throw cause;
      } finally {
        setInitialLoading(false);
      }
    },
    [fetchSnapshot],
  );

  useEffect(() => {
    void load(null).catch(() => undefined);
  }, [load]);

  const run = useCallback(
    async <T,>(label: string, action: () => Promise<T>, shouldRefresh = true) => {
      // pendingAction 同时驱动禁用状态和聊天区忙碌指示，防止重复提交。
      setPendingAction(label);
      setError(null);
      try {
        const result = await action();
        const turn = result as Partial<TurnResponse>;
        if (turn.compactionSummary) {
          setNotice(`Context compacted: ${turn.compactionSummary}`);
        }
        if (shouldRefresh) await load(selectedSessionId.current);
        return result;
      } catch (cause) {
        const message = cause instanceof Error ? cause.message : "The action failed.";
        setError(message);
        throw cause;
      } finally {
        setPendingAction(null);
      }
    },
    [load],
  );

  const sessionId = snapshot?.currentSession.sessionId ?? null;

  return {
    snapshot,
    initialLoading,
    pendingAction,
    error,
    notice,
    clearError: () => setError(null),
    clearNotice: () => setNotice(null),
    refresh: () => run("refresh", () => load(selectedSessionId.current), false),
    createSession: (title: string) =>
      // 新会话延续当前会话的 Workspace，路径显式传给服务端而非依赖服务端状态。
      run("session-create", async () => {
        const created = await api<SessionDetail>(
          "/api/sessions",
          jsonRequest("POST", {
            title: title || null,
            workspace: snapshot?.currentSession.workspace ?? null,
          }),
        );
        await load(created.sessionId);
        return created;
      }, false),
    switchSession: (targetId: string) =>
      // 切换只是换一个前端选择，不产生任何服务端写操作。
      run("session-switch", () => load(targetId), false),
    renameSession: (targetId: string, title: string) =>
      run("session-rename", () =>
        api<SessionDetail>(
          `/api/sessions/${encodeURIComponent(targetId)}/rename`,
          jsonRequest("POST", { title }),
        ),
      ),
    deleteSession: (targetId: string) =>
      run("session-delete", async () => {
        const result = await api<{ ok: boolean }>(
          `/api/sessions/${encodeURIComponent(targetId)}`,
          { method: "DELETE" },
        );
        // 删掉正在看的会话时放弃当前选择，让加载逻辑回落到最近使用的会话。
        const keep =
          targetId === selectedSessionId.current ? null : selectedSessionId.current;
        await load(keep);
        return result;
      }, false),
    sendMessage: (message: string, skillName = "") =>
      run("chat", () => {
        // 网页和 CLI 使用相同的显式 Skill 命令；Gateway 只负责解析入口，
        // 最终两者都会调用 Runtime.send_skill_message()。
        const wireMessage = skillName
          ? `/skill ${skillName} ${message}`
          : message;
        return api<TurnResponse>(
          "/api/chat",
          jsonRequest("POST", { message: wireMessage, session_id: sessionId }),
        );
      }),
    uploadAttachment: (file: File) =>
      run("attachment-upload", async () => {
        if (!sessionId) throw new Error("No active session.");
        const form = new FormData();
        form.append("file", file);
        return api<{ ok: boolean }>(
          `/api/sessions/${encodeURIComponent(sessionId)}/attachments`,
          { method: "POST", body: form },
        );
      }),
    approve: (approvalId: string) =>
      run("approval", () =>
        api<TurnResponse>(
          `/api/approvals/${encodeURIComponent(approvalId)}/approve`,
          { method: "POST" },
        ),
      ),
    deny: (approvalId: string) =>
      run("approval", () =>
        api<TurnResponse>(
          `/api/approvals/${encodeURIComponent(approvalId)}/deny`,
          jsonRequest("POST", { reason: "Denied in UI" }),
        ),
      ),
    createTask: (schedule: string, content: string) =>
      run("task-create", () =>
        api<ScheduledTask>(
          "/api/tasks",
          jsonRequest("POST", { schedule, content, session_id: sessionId }),
        ),
      ),
    cancelTask: (taskId: string) =>
      run("task-cancel", () =>
        api<ScheduledTask>(`/api/tasks/${encodeURIComponent(taskId)}/cancel`, {
          method: "POST",
        }),
      ),
    deleteTask: (taskId: string) =>
      run("task-delete", () =>
        api<{ ok: boolean; taskId: string }>(`/api/tasks/${encodeURIComponent(taskId)}`, {
          method: "DELETE",
        }),
      ),
    getMemory: (key: string) =>
      run(
        "memory-load",
        () => api<LongTermMemory>(`/api/memories/${encodeURIComponent(key)}`),
        false,
      ),
    saveMemory: (key: string, content: string) =>
      run("memory-save", () =>
        api<LongTermMemory>(
          "/api/memories",
          jsonRequest("POST", { key, content }),
        ),
      ),
    deleteMemory: (key: string) =>
      run("memory-delete", () =>
        api<{ ok: boolean; key: string }>(`/api/memories/${encodeURIComponent(key)}`, {
          method: "DELETE",
        }),
      ),
    browseWorkspace: (path?: string) => {
      if (!sessionId) return Promise.reject(new Error("No active session."));
      const query = path ? `?path=${encodeURIComponent(path)}` : "";
      return api<WorkspaceDirectoryListing>(
        `/api/sessions/${encodeURIComponent(sessionId)}/workspace/browse${query}`,
      );
    },
    setWorkspace: (path: string) =>
      run("workspace-set", () => {
        if (!sessionId) throw new Error("No active session.");
        return api<{ workspace: string; sessionId: string }>(
          `/api/sessions/${encodeURIComponent(sessionId)}/workspace`,
          jsonRequest("POST", { path }),
        );
      }),
  };
}

export type AgentWorkspaceModel = ReturnType<typeof useAgentWorkspace>;
