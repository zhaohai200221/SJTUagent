// 长期 Memory 是跨 Session 的用户资料，由输入区加号菜单打开管理，不占用常驻布局。
import { useEffect, useState, type FormEvent } from "react";
import {
  AlertDialog,
  Badge,
  Button,
  Dialog,
  IconButton,
  Spinner,
  TextArea,
  TextField,
} from "@radix-ui/themes";
import { ArrowLeft } from "@phosphor-icons/react/ArrowLeft";
import { Brain } from "@phosphor-icons/react/Brain";
import { PencilSimple } from "@phosphor-icons/react/PencilSimple";
import { Plus } from "@phosphor-icons/react/Plus";
import { Trash } from "@phosphor-icons/react/Trash";
import type { LongTermMemory } from "../types";
import type { AgentWorkspaceModel } from "../useAgentWorkspace";
import { ManagementDialogHeader } from "./AgentDialogs";

type MemoryDialogProps = {
  model: AgentWorkspaceModel;
  open: boolean;
  onOpenChange: (open: boolean) => void;
};

type MemoryView = "list" | "detail" | "form";

export function MemoryDialog({ model, open, onOpenChange }: MemoryDialogProps) {
  const [view, setView] = useState<MemoryView>("list");
  const [selected, setSelected] = useState<LongTermMemory | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<LongTermMemory | null>(null);
  const [key, setKey] = useState("");
  const [content, setContent] = useState("");
  const memories = model.snapshot?.memories ?? [];
  const memoryAction = model.pendingAction?.startsWith("memory-") ?? false;

  useEffect(() => {
    if (open) return;
    setView("list");
    setSelected(null);
    setDeleteTarget(null);
    setKey("");
    setContent("");
  }, [open]);

  function startCreate() {
    setSelected(null);
    setKey("");
    setContent("");
    setView("form");
  }

  async function loadMemory(memory: LongTermMemory, targetView: "detail" | "form") {
    const full = await model.getMemory(memory.key);
    setSelected(full);
    setKey(full.key);
    setContent(full.content ?? "");
    setView(targetView);
  }

  async function saveMemory(event: FormEvent) {
    event.preventDefault();
    if (!key.trim() || !content.trim()) return;
    await model.saveMemory(key.trim(), content.trim());
    setSelected(null);
    setView("list");
  }

  async function deleteMemory() {
    if (!deleteTarget) return;
    await model.deleteMemory(deleteTarget.key);
    if (selected?.key === deleteTarget.key) {
      setSelected(null);
      setView("list");
    }
    setDeleteTarget(null);
  }

  function returnToList() {
    setSelected(null);
    setView("list");
  }

  function changeDialogOpen(nextOpen: boolean) {
    // AlertDialog 抢占焦点时 Radix 可能请求关闭底层 Dialog。删除决定完成前
    // 保持管理窗口打开，用户取消后仍会回到原来的 Memory 列表。
    if (!nextOpen && deleteTarget) return;
    onOpenChange(nextOpen);
  }

  return (
    <>
      <Dialog.Root open={open} onOpenChange={changeDialogOpen}>
        <Dialog.Content className="management-dialog memory-dialog" maxWidth="680px">
          <ManagementDialogHeader
            title="Memories"
            description="Save long-term facts and preferences for every session."
          />
          <div className="management-dialog-body">
            {view === "list" && (
              <>
                <div className="memory-toolbar">
                  <div>
                    <strong>Saved memories</strong>
                    <Badge color="gray" variant="soft" radius="full">
                      {memories.length}
                    </Badge>
                  </div>
                  <Button size="2" onClick={startCreate} disabled={memoryAction}>
                    <Plus /> Add memory
                  </Button>
                </div>
                {memories.length ? (
                  <div className="data-list memory-list">
                    {memories.map((memory) => (
                      <div className="data-row memory-row" key={memory.key}>
                        <div className="memory-row-copy">
                          <div className="memory-key"><Brain /> <strong>{memory.key}</strong></div>
                          <p>{memory.summary}</p>
                        </div>
                        <div className="row-actions memory-row-actions">
                          <Button
                            size="1"
                            variant="soft"
                            color="gray"
                            onClick={() => void loadMemory(memory, "detail")}
                            disabled={memoryAction}
                          >
                            View
                          </Button>
                          <IconButton
                            size="1"
                            variant="ghost"
                            color="gray"
                            aria-label={`Edit memory ${memory.key}`}
                            onClick={() => void loadMemory(memory, "form")}
                            disabled={memoryAction}
                          >
                            <PencilSimple />
                          </IconButton>
                          <IconButton
                            size="1"
                            variant="ghost"
                            color="red"
                            aria-label={`Delete memory ${memory.key}`}
                            onClick={() => setDeleteTarget(memory)}
                            disabled={memoryAction}
                          >
                            <Trash />
                          </IconButton>
                        </div>
                      </div>
                    ))}
                  </div>
                ) : (
                  <div className="memory-empty">
                    <Brain />
                    <strong>No memories saved</strong>
                    <p>Add a durable preference or project fact to use across sessions.</p>
                  </div>
                )}
              </>
            )}

            {view === "detail" && selected && (
              <div className="memory-detail">
                <Button variant="ghost" color="gray" onClick={returnToList}>
                  <ArrowLeft /> Back to memories
                </Button>
                <div className="memory-detail-heading">
                  <div>
                    <span className="field-label">Key</span>
                    <h3>{selected.key}</h3>
                  </div>
                  <Button size="2" variant="soft" onClick={() => setView("form")}>
                    <PencilSimple /> Edit
                  </Button>
                </div>
                <div>
                  <span className="field-label">Summary</span>
                  <p className="memory-summary">{selected.summary}</p>
                </div>
                <div>
                  <span className="field-label">Full content</span>
                  <pre className="memory-content">{selected.content}</pre>
                </div>
              </div>
            )}

            {view === "form" && (
              <form className="memory-form" onSubmit={(event) => void saveMemory(event)}>
                <Button type="button" variant="ghost" color="gray" onClick={returnToList}>
                  <ArrowLeft /> Back to memories
                </Button>
                <div>
                  <label className="field-label" htmlFor="memory-key">Key</label>
                  <TextField.Root
                    id="memory-key"
                    value={key}
                    onChange={(event) => setKey(event.target.value)}
                    placeholder="preferred-language"
                    disabled={Boolean(selected)}
                    autoFocus={!selected}
                  />
                </div>
                <div>
                  <label className="field-label" htmlFor="memory-content">Content</label>
                  <TextArea
                    id="memory-content"
                    value={content}
                    onChange={(event) => setContent(event.target.value)}
                    placeholder="Describe a long-term preference, fact, or project constraint."
                    rows={8}
                    autoFocus={Boolean(selected)}
                  />
                </div>
                <p className="memory-form-note">
                  SJTUClaw will generate a short catalog summary when this memory is saved.
                </p>
                <div className="dialog-actions memory-form-actions">
                  <Button type="button" variant="soft" color="gray" onClick={returnToList}>
                    Cancel
                  </Button>
                  <Button
                    type="submit"
                    loading={model.pendingAction === "memory-save"}
                    disabled={!key.trim() || !content.trim()}
                  >
                    {selected ? "Save changes" : "Save memory"}
                  </Button>
                </div>
              </form>
            )}

            {model.pendingAction === "memory-load" && (
              <div className="memory-loading" role="status">
                <Spinner /> Loading memory
              </div>
            )}
          </div>
        </Dialog.Content>
      </Dialog.Root>

      <AlertDialog.Root
        open={Boolean(deleteTarget)}
        onOpenChange={(nextOpen) => !nextOpen && setDeleteTarget(null)}
      >
        <AlertDialog.Content maxWidth="430px">
          <AlertDialog.Title>Delete memory?</AlertDialog.Title>
          <AlertDialog.Description size="2" color="gray">
            This permanently removes {deleteTarget?.key}. It will no longer be available in any
            session.
          </AlertDialog.Description>
          <div className="dialog-actions">
            <AlertDialog.Cancel>
              <Button variant="soft" color="gray">Keep it</Button>
            </AlertDialog.Cancel>
            <Button
              color="red"
              onClick={() => void deleteMemory()}
              loading={model.pendingAction === "memory-delete"}
            >
              <Trash /> Delete
            </Button>
          </div>
        </AlertDialog.Content>
      </AlertDialog.Root>
    </>
  );
}
