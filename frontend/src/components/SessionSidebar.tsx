// 左栏管理 Session 生命周期；移动端操作成功后主动关闭抽屉回到对话。
import { useMemo, useState, type FormEvent } from "react";
import {
  Badge,
  Button,
  Dialog,
  DropdownMenu,
  IconButton,
  Text,
  TextField,
  Tooltip,
} from "@radix-ui/themes";
import { ChatsCircle } from "@phosphor-icons/react/ChatsCircle";
import { Clock } from "@phosphor-icons/react/Clock";
import { DotsThree } from "@phosphor-icons/react/DotsThree";
import { MagnifyingGlass } from "@phosphor-icons/react/MagnifyingGlass";
import { PencilSimple } from "@phosphor-icons/react/PencilSimple";
import { Plus } from "@phosphor-icons/react/Plus";
import { ShieldCheck } from "@phosphor-icons/react/ShieldCheck";
import { SidebarSimple } from "@phosphor-icons/react/SidebarSimple";
import { Trash } from "@phosphor-icons/react/Trash";
import { X } from "@phosphor-icons/react/X";
import { ApprovalsDialog, ScheduledTasksDialog } from "./AgentDialogs";
import type { AgentWorkspaceModel } from "../useAgentWorkspace";
import type { SessionSummary } from "../types";

type SessionSidebarProps = {
  model: AgentWorkspaceModel;
  collapsed: boolean;
  onCollapse: () => void;
  onMobileClose: () => void;
};

export function SessionSidebar({
  model,
  collapsed,
  onCollapse,
  onMobileClose,
}: SessionSidebarProps) {
  const [query, setQuery] = useState("");
  const [newOpen, setNewOpen] = useState(false);
  const [newTitle, setNewTitle] = useState("");
  const [renameTarget, setRenameTarget] = useState<SessionSummary | null>(null);
  const [renameTitle, setRenameTitle] = useState("");
  const [deleteTarget, setDeleteTarget] = useState<SessionSummary | null>(null);
  const [approvalsOpen, setApprovalsOpen] = useState(false);
  const [tasksOpen, setTasksOpen] = useState(false);

  const sessions = model.snapshot?.sessions ?? [];
  const currentId = model.snapshot?.currentSession.sessionId;
  const pendingApprovals =
    model.snapshot?.approvals.filter((item) => item.status === "pending").length ?? 0;
  const filteredSessions = useMemo(() => {
    // 同时搜索标题和稳定 id，方便标题重复时准确定位会话。
    const needle = query.trim().toLocaleLowerCase();
    if (!needle) return sessions;
    return sessions.filter((session) =>
      `${session.title} ${session.sessionId}`.toLocaleLowerCase().includes(needle),
    );
  }, [query, sessions]);

  async function createSession(event: FormEvent) {
    event.preventDefault();
    await model.createSession(newTitle.trim());
    setNewTitle("");
    setNewOpen(false);
    onMobileClose();
  }

  async function renameSession(event: FormEvent) {
    event.preventDefault();
    if (!renameTarget || !renameTitle.trim()) return;
    await model.renameSession(renameTarget.sessionId, renameTitle.trim());
    setRenameTarget(null);
  }

  async function deleteSession() {
    if (!deleteTarget) return;
    await model.deleteSession(deleteTarget.sessionId);
    setDeleteTarget(null);
  }

  return (
    <aside className="session-sidebar" aria-label="Conversation navigation">
      <div className="sidebar-brand-row">
        <div className="brand-lockup">
          <span className="brand-mark" aria-hidden="true">S</span>
          <div className="brand-copy">
            <strong>SJTUClaw</strong>
            <span>Local agent</span>
          </div>
        </div>
        <Tooltip content={collapsed ? "Expand navigation" : "Collapse navigation"}>
          <IconButton
            className="desktop-collapse"
            variant="ghost"
            color="gray"
            onClick={onCollapse}
            aria-label={collapsed ? "Expand navigation" : "Collapse navigation"}
          >
            <SidebarSimple />
          </IconButton>
        </Tooltip>
        <IconButton
          className="mobile-close"
          variant="ghost"
          color="gray"
          onClick={onMobileClose}
          aria-label="Close navigation"
        >
          <X />
        </IconButton>
      </div>

      <Dialog.Root open={newOpen} onOpenChange={setNewOpen}>
        <Tooltip content="New conversation">
          <Dialog.Trigger>
            <Button className="new-chat" size="3" highContrast>
              <Plus />
              <span className="collapsible-label">New conversation</span>
            </Button>
          </Dialog.Trigger>
        </Tooltip>
        <Dialog.Content maxWidth="420px">
          <Dialog.Title>New conversation</Dialog.Title>
          <Dialog.Description size="2" color="gray">
            Add a title now, or leave it empty and rename the session later.
          </Dialog.Description>
          <form className="dialog-form" onSubmit={(event) => void createSession(event)}>
            <label className="field-label" htmlFor="new-session-title">Title</label>
            <TextField.Root
              id="new-session-title"
              value={newTitle}
              onChange={(event) => setNewTitle(event.target.value)}
              placeholder="Research notes"
              autoFocus
            />
            <div className="dialog-actions">
              <Dialog.Close>
                <Button variant="soft" color="gray" type="button">Cancel</Button>
              </Dialog.Close>
              <Button type="submit" loading={model.pendingAction === "session-create"}>
                Create
              </Button>
            </div>
          </form>
        </Dialog.Content>
      </Dialog.Root>

      <div className="session-search collapsible-label">
        <TextField.Root
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="Search conversations"
          aria-label="Search conversations"
          size="2"
        >
          <TextField.Slot><MagnifyingGlass /></TextField.Slot>
        </TextField.Root>
      </div>

      <div className="sidebar-section-heading collapsible-label">
        <Text size="1" weight="medium" color="gray">CONVERSATIONS</Text>
        <Text size="1" color="gray">{sessions.length}</Text>
      </div>

      <div className="session-scroll">
        {filteredSessions.length ? (
          filteredSessions.map((session) => (
            <div
              className={`session-row ${session.sessionId === currentId ? "active" : ""}`}
              key={session.sessionId}
            >
              <button
                className="session-select"
                onClick={() => {
                  void model.switchSession(session.sessionId).then(onMobileClose);
                }}
                aria-current={session.sessionId === currentId ? "page" : undefined}
                title={collapsed ? session.title : undefined}
              >
                <ChatsCircle className="session-icon" />
                <span className="session-copy collapsible-label">
                  <strong>{session.title || "Untitled"}</strong>
                  <small>{session.messageCount} messages</small>
                </span>
              </button>
              <DropdownMenu.Root>
                <DropdownMenu.Trigger>
                  <IconButton
                    className="session-menu collapsible-label"
                    variant="ghost"
                    color="gray"
                    size="1"
                    aria-label={`Actions for ${session.title}`}
                  >
                    <DotsThree />
                  </IconButton>
                </DropdownMenu.Trigger>
                <DropdownMenu.Content align="start">
                  <DropdownMenu.Item
                    onSelect={() => {
                      setRenameTarget(session);
                      setRenameTitle(session.title);
                    }}
                  >
                    <PencilSimple /> Rename
                  </DropdownMenu.Item>
                  <DropdownMenu.Separator />
                  <DropdownMenu.Item color="red" onSelect={() => setDeleteTarget(session)}>
                    <Trash /> Delete
                  </DropdownMenu.Item>
                </DropdownMenu.Content>
              </DropdownMenu.Root>
            </div>
          ))
        ) : (
          <div className="sidebar-empty collapsible-label">No matching conversations.</div>
        )}
      </div>

      <div className="sidebar-action-stack">
        <button
          type="button"
          className={`sidebar-action-button ${pendingApprovals > 0 ? "attention" : ""}`}
          onClick={() => {
            setApprovalsOpen(true);
            onMobileClose();
          }}
          title={collapsed ? "Approvals" : undefined}
        >
          <ShieldCheck />
          <span className="collapsible-label">Approvals</span>
          <Badge color={pendingApprovals > 0 ? "jade" : "gray"} variant={pendingApprovals > 0 ? "solid" : "soft"} radius="full">
            {pendingApprovals}
          </Badge>
        </button>
        <button
          type="button"
          className="sidebar-action-button"
          onClick={() => {
            setTasksOpen(true);
            onMobileClose();
          }}
          title={collapsed ? "Scheduled tasks" : undefined}
        >
          <Clock />
          <span className="collapsible-label">Scheduled tasks</span>
          <Badge color="gray" variant="soft" radius="full">
            {model.snapshot?.tasks.length ?? 0}
          </Badge>
        </button>
      </div>

      <div className="gateway-status collapsible-label">
        <span className="status-indicator" aria-hidden="true" />
        <span>Gateway connected</span>
      </div>

      <ApprovalsDialog model={model} open={approvalsOpen} onOpenChange={setApprovalsOpen} />
      <ScheduledTasksDialog model={model} open={tasksOpen} onOpenChange={setTasksOpen} />

      <Dialog.Root open={Boolean(renameTarget)} onOpenChange={(open) => !open && setRenameTarget(null)}>
        <Dialog.Content maxWidth="420px">
          <Dialog.Title>Rename conversation</Dialog.Title>
          <form className="dialog-form" onSubmit={(event) => void renameSession(event)}>
            <label className="field-label" htmlFor="rename-session-title">Title</label>
            <TextField.Root
              id="rename-session-title"
              value={renameTitle}
              onChange={(event) => setRenameTitle(event.target.value)}
              autoFocus
            />
            <div className="dialog-actions">
              <Dialog.Close><Button variant="soft" color="gray" type="button">Cancel</Button></Dialog.Close>
              <Button type="submit" loading={model.pendingAction === "session-rename"}>Save</Button>
            </div>
          </form>
        </Dialog.Content>
      </Dialog.Root>

      <Dialog.Root open={Boolean(deleteTarget)} onOpenChange={(open) => !open && setDeleteTarget(null)}>
        <Dialog.Content maxWidth="420px">
          <Dialog.Title>Delete conversation?</Dialog.Title>
          <Dialog.Description size="2" color="gray">
            This removes the saved session and its active conversation history.
          </Dialog.Description>
          <div className="dialog-actions">
            <Dialog.Close><Button variant="soft" color="gray">Keep it</Button></Dialog.Close>
            <Button
              color="red"
              onClick={() => void deleteSession()}
              loading={model.pendingAction === "session-delete"}
            >
              Delete
            </Button>
          </div>
        </Dialog.Content>
      </Dialog.Root>
    </aside>
  );
}
