// 主栏只展示 user/assistant 可读对话；Tool 协议细节放到 Inspector Activity。
import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
  type FormEvent,
  type KeyboardEvent,
} from "react";
import { DropdownMenu, IconButton, Spinner, Tooltip } from "@radix-ui/themes";
import { ArrowClockwise } from "@phosphor-icons/react/ArrowClockwise";
import { ArrowUp } from "@phosphor-icons/react/ArrowUp";
import { Brain } from "@phosphor-icons/react/Brain";
import { CaretDown } from "@phosphor-icons/react/CaretDown";
import { DownloadSimple } from "@phosphor-icons/react/DownloadSimple";
import { File } from "@phosphor-icons/react/File";
import { FolderOpen } from "@phosphor-icons/react/FolderOpen";
import { List } from "@phosphor-icons/react/List";
import { Paperclip } from "@phosphor-icons/react/Paperclip";
import { Plus } from "@phosphor-icons/react/Plus";
import { PuzzlePiece } from "@phosphor-icons/react/PuzzlePiece";
import { Robot } from "@phosphor-icons/react/Robot";
import { X } from "@phosphor-icons/react/X";
import { formatBytes } from "../format";
import type { AgentWorkspaceModel } from "../useAgentWorkspace";
import type { DownloadEntry, Message, SkillUsage } from "../types";
import { WorkspaceDialog } from "./WorkspaceDialog";
import { MemoryDialog } from "./MemoryDialog";

type ChatPanelProps = {
  model: AgentWorkspaceModel;
  onOpenNavigation: () => void;
};

const STARTERS = [
  "Summarize the current workspace structure",
  "Find the most important unfinished implementation",
  "Review the active project for risky code paths",
];

type ChatEntry = {
  message: Message;
  skillUsage?: SkillUsage;
  downloads?: DownloadArtifact[];
};

type DownloadArtifact = {
  id: string;
  name: string;
  url: string;
};

function workspaceLabel(path: string): string {
  const normalized = path.replace(/[\\/]+$/, "");
  return normalized.split(/[\\/]/).pop() || normalized || "Workspace";
}

function downloadFromToolResult(
  message: Message,
  activeDownloads: Record<string, DownloadEntry>,
): DownloadArtifact | null {
  if (message.role !== "tool" || message.name !== "create_download" || !message.content) {
    return null;
  }
  try {
    const result = JSON.parse(message.content) as Record<string, unknown>;
    const id = typeof result.download_id === "string" ? result.download_id : "";
    if (result.ok !== true || !id || !activeDownloads[id]) return null;
    const path = typeof result.path === "string" ? result.path : id;
    const name = path.split(/[\\/]/).pop() || id;
    return {
      id,
      name,
      url: `/api/downloads/${encodeURIComponent(id)}`,
    };
  } catch {
    return null;
  }
}

function visibleMessages(
  messages: Message[],
  skillUsage: SkillUsage[],
  activeDownloads: Record<string, DownloadEntry>,
): ChatEntry[] {
  // system 与 tool 协议不显示为普通气泡。create_download 的成功结果会被
  // 转成文件卡片，并归到随后给用户的 assistant 回复下。
  const entries: ChatEntry[] = [];
  let pendingDownloads: DownloadArtifact[] = [];
  messages.forEach((message) => {
    const download = downloadFromToolResult(message, activeDownloads);
    if (download) pendingDownloads.push(download);
    if (
      message.role === "tool" ||
      message.role === "system" ||
      !message.content?.trim()
    ) {
      return;
    }
    const entry: ChatEntry = { message };
    if (message.role === "assistant" && pendingDownloads.length) {
      entry.downloads = pendingDownloads;
      pendingDownloads = [];
    }
    entries.push(entry);
  });

  // SkillUsage 与用户任务分开持久化。由后向前匹配相同任务，可以让最近一次
  // 重复请求优先关联最近一条消息，而无需给通用 Message 协议增加 UI 字段。
  const remaining = skillUsage.map((usage) => ({ usage, assigned: false }));
  for (let entryIndex = entries.length - 1; entryIndex >= 0; entryIndex -= 1) {
    const entry = entries[entryIndex];
    if (entry.message.role !== "user") continue;
    const content = entry.message.content?.trim() ?? "";
    for (let usageIndex = remaining.length - 1; usageIndex >= 0; usageIndex -= 1) {
      const candidate = remaining[usageIndex];
      if (!candidate.assigned && candidate.usage.task.trim() === content) {
        candidate.assigned = true;
        entry.skillUsage = candidate.usage;
        break;
      }
    }
  }
  return entries;
}

export function ChatPanel({
  model,
  onOpenNavigation,
}: ChatPanelProps) {
  const [draft, setDraft] = useState("");
  const [selectedSkillName, setSelectedSkillName] = useState("");
  const [workspaceOpen, setWorkspaceOpen] = useState(false);
  const [memoriesOpen, setMemoriesOpen] = useState(false);
  // 同步 HTTP 等待期间先显示用户消息，刷新成功后由后端 Session 快照替换。
  const [optimisticMessage, setOptimisticMessage] = useState<{
    content: string;
    skillName: string;
  } | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const session = model.snapshot?.currentSession;
  const messages = useMemo(
    () => visibleMessages(
      session?.messages ?? [],
      session?.skillUsage ?? [],
      model.snapshot?.downloads ?? {},
    ),
    [model.snapshot?.downloads, session?.messages, session?.skillUsage],
  );
  const selectedSkill = model.snapshot?.skills.find(
    (skill) => skill.name === selectedSkillName,
  );
  const sending = model.pendingAction === "chat";

  useEffect(() => {
    const input = textareaRef.current;
    if (!input) return;
    input.style.height = "0px";
    input.style.height = `${Math.min(input.scrollHeight, 180)}px`;
  }, [draft]);

  useEffect(() => {
    const viewport = scrollRef.current;
    if (!viewport) return;
    viewport.scrollTo({ top: viewport.scrollHeight, behavior: "smooth" });
  }, [messages.length, optimisticMessage]);

  async function submit(event?: FormEvent) {
    // 失败时恢复草稿，保证用户输入不会因为网络异常丢失。
    event?.preventDefault();
    const message = draft.trim();
    if (!message || sending) return;
    const skillName = selectedSkill?.name ?? "";
    setDraft("");
    setOptimisticMessage({ content: message, skillName });
    try {
      await model.sendMessage(message, skillName);
      setSelectedSkillName("");
    } catch {
      setDraft(message);
    } finally {
      setOptimisticMessage(null);
      textareaRef.current?.focus();
    }
  }

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    // 中文输入法组合阶段不能把 Enter 误判为发送；Shift+Enter 保留换行。
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      void submit();
    }
  }

  async function uploadFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if (!file) return;
    try {
      await model.uploadAttachment(file);
    } finally {
      event.target.value = "";
    }
  }

  return (
    <main className="chat-workspace">
      <header className="chat-toolbar">
        <div className="chat-toolbar-left">
          <Tooltip content="Open conversations">
            <IconButton
              className="nav-open-button"
              variant="ghost"
              color="gray"
              onClick={onOpenNavigation}
              aria-label="Open conversations"
            >
              <List />
            </IconButton>
          </Tooltip>
          <div className="chat-title-block">
            <strong>{session?.title || "SJTUClaw"}</strong>
            <span>
              {session
                ? `${session.messageCount} active / ${session.archivedMessageCount} archived`
                : "Loading session"}
            </span>
          </div>
        </div>
        <div className="chat-toolbar-actions">
          <Tooltip content="Refresh">
            <IconButton
              variant="ghost"
              color="gray"
              disabled={model.pendingAction === "refresh"}
              onClick={() => void model.refresh()}
              aria-label="Refresh workspace"
            >
              <ArrowClockwise className={model.pendingAction === "refresh" ? "spin" : ""} />
            </IconButton>
          </Tooltip>
        </div>
      </header>

      <div className="message-scroll" ref={scrollRef}>
        <div className="message-column">
          {model.error && (
            <div className="inline-banner error-banner" role="alert">
              <span>{model.error}</span>
              <IconButton
                variant="ghost"
                color="red"
                size="1"
                onClick={model.clearError}
                aria-label="Dismiss error"
              >
                <X />
              </IconButton>
            </div>
          )}
          {model.notice && (
            <div className="inline-banner notice-banner" role="status">
              <span>{model.notice}</span>
              <IconButton
                variant="ghost"
                color="gray"
                size="1"
                onClick={model.clearNotice}
                aria-label="Dismiss notice"
              >
                <X />
              </IconButton>
            </div>
          )}

          {!messages.length && !optimisticMessage ? (
            <section className="empty-chat">
              <div className="empty-chat-mark"><Robot /></div>
              <h1>What should we work on?</h1>
              <p>
                Ask about the codebase, use a tool, or choose a skill from the plus menu.
              </p>
              <div className="starter-list">
                {STARTERS.map((starter) => (
                  <button key={starter} onClick={() => setDraft(starter)}>
                    {starter}
                    <ArrowUp />
                  </button>
                ))}
              </div>
            </section>
          ) : (
            <div className="message-list">
              {messages.map((entry, index) => (
                <MessageRow
                  key={`${entry.message.role}-${index}`}
                  message={entry.message}
                  skillUsage={entry.skillUsage}
                  downloads={entry.downloads}
                />
              ))}
              {optimisticMessage && (
                <MessageRow
                  message={{ role: "user", content: optimisticMessage.content }}
                  skillUsage={
                    optimisticMessage.skillName
                      ? {
                          skill: optimisticMessage.skillName,
                          sessionId: session?.sessionId ?? "",
                          task: optimisticMessage.content,
                          source: "explicit",
                          usedAt: "",
                        }
                      : undefined
                  }
                  pending
                />
              )}
            </div>
          )}
        </div>
      </div>

      <div className="composer-zone">
        <form className="composer" onSubmit={(event) => void submit(event)}>
          {selectedSkill && (
            <div className="selected-skill" role="status">
              <PuzzlePiece />
              <span>
                <strong>{selectedSkill.name}</strong>
                <small>{selectedSkill.description}</small>
              </span>
              <IconButton
                type="button"
                variant="ghost"
                color="gray"
                size="1"
                onClick={() => setSelectedSkillName("")}
                aria-label={`Remove ${selectedSkill.name} skill`}
              >
                <X />
              </IconButton>
            </div>
          )}
          {(model.snapshot?.attachments.length ?? 0) > 0 && (
            <div className="composer-attachments" aria-label="Current session attachments">
              {model.snapshot?.attachments.map((attachment) => (
                <div
                  className="attachment-chip"
                  key={`${attachment.name}-${attachment.uploadedAt}`}
                  title={`${attachment.name} (${formatBytes(attachment.size)})`}
                >
                  <File />
                  <span>
                    <strong>{attachment.name}</strong>
                    <small>{formatBytes(attachment.size)}</small>
                  </span>
                </div>
              ))}
            </div>
          )}
          <label className="visually-hidden" htmlFor="message-input">Message SJTUClaw</label>
          <textarea
            id="message-input"
            ref={textareaRef}
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={handleKeyDown}
            placeholder="Message SJTUClaw"
            rows={1}
            disabled={sending}
          />
          <div className="composer-actions">
            <DropdownMenu.Root>
              <DropdownMenu.Trigger>
                <IconButton
                  type="button"
                  variant="ghost"
                  color="gray"
                  disabled={sending}
                  aria-label="Add an attachment, manage memories, or use a skill"
                >
                  <Plus />
                </IconButton>
              </DropdownMenu.Trigger>
              <DropdownMenu.Content className="composer-menu" side="top" align="start">
                <DropdownMenu.Item
                  onSelect={() => fileInputRef.current?.click()}
                  disabled={model.pendingAction === "attachment-upload"}
                >
                  <Paperclip />
                  Attach file
                </DropdownMenu.Item>
                <DropdownMenu.Item onSelect={() => setMemoriesOpen(true)}>
                  <Brain />
                  Memories
                  <span className="menu-count">{model.snapshot?.memories.length ?? 0}</span>
                </DropdownMenu.Item>
                <DropdownMenu.Separator />
                <DropdownMenu.Label>Use a skill</DropdownMenu.Label>
                {model.snapshot?.skills.map((skill) => (
                  <DropdownMenu.Item
                    className="skill-menu-item"
                    key={skill.name}
                    onSelect={() => setSelectedSkillName(skill.name)}
                  >
                    <PuzzlePiece />
                    <span>
                      <strong>{skill.name}</strong>
                      <small>{skill.description}</small>
                    </span>
                  </DropdownMenu.Item>
                ))}
                {!model.snapshot?.skills.length && (
                  <DropdownMenu.Item disabled>No skills available</DropdownMenu.Item>
                )}
              </DropdownMenu.Content>
            </DropdownMenu.Root>
            <button
              className="workspace-trigger"
              type="button"
              title={model.snapshot?.workspace || "Choose a workspace"}
              aria-label={`Choose workspace. Current: ${model.snapshot?.workspace || "none"}`}
              onClick={() => setWorkspaceOpen(true)}
              disabled={model.pendingAction === "workspace-set"}
            >
              {model.pendingAction === "workspace-set" ? <Spinner size="1" /> : <FolderOpen />}
              <span>{workspaceLabel(model.snapshot?.workspace ?? "")}</span>
              <CaretDown />
            </button>
            <span className="composer-hint">Enter to send / Shift+Enter for a new line</span>
            <IconButton
              className="send-button"
              type="submit"
              disabled={!draft.trim() || sending}
              loading={sending}
              aria-label="Send message"
            >
              <ArrowUp />
            </IconButton>
          </div>
          <input
            ref={fileInputRef}
            className="visually-hidden"
            type="file"
            onChange={(event) => void uploadFile(event)}
          />
        </form>
        <p className="composer-caption">Tool actions that change state may require approval.</p>
      </div>
      <WorkspaceDialog
        model={model}
        open={workspaceOpen}
        onOpenChange={setWorkspaceOpen}
      />
      <MemoryDialog
        model={model}
        open={memoriesOpen}
        onOpenChange={setMemoriesOpen}
      />
    </main>
  );
}

function MessageRow({
  message,
  skillUsage,
  downloads = [],
  pending = false,
}: {
  message: Message;
  skillUsage?: SkillUsage;
  downloads?: DownloadArtifact[];
  pending?: boolean;
}) {
  if (message.role === "user") {
    return (
      <article className="message-row user-message">
        {pending && (
          <span className="message-pending" role="status" aria-label="SJTUClaw is working">
            <Spinner size="2" />
          </span>
        )}
        <div className="user-message-content">
          {skillUsage && (
            <div className="message-skill-meta">
              <PuzzlePiece />
              <strong>{skillUsage.skill}</strong>
              <span>
                {skillUsage.source === "auto"
                  ? skillUsage.reason || "Selected automatically"
                  : "Selected by you"}
              </span>
            </div>
          )}
          <div className="message-body">{message.content}</div>
        </div>
      </article>
    );
  }

  return (
    <article className="message-row assistant-message">
      <span className="assistant-avatar" aria-label="SJTUClaw"><Robot /></span>
      <div className="assistant-message-content">
        <div className="message-body">{message.content}</div>
        {downloads.length > 0 && (
          <div className="message-artifacts" aria-label="Generated files">
            {downloads.map((download) => (
              <a className="artifact-card" href={download.url} download key={download.id}>
                <span className="artifact-icon"><File /></span>
                <span className="artifact-copy">
                  <strong>{download.name}</strong>
                  <small>Download file</small>
                </span>
                <DownloadSimple />
              </a>
            ))}
          </div>
        )}
      </div>
    </article>
  );
}
