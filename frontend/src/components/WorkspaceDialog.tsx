// 浏览器无法直接提供绝对路径，因此由本地 Gateway 列出目录，前端只负责导航与确认。
import { useEffect, useRef, useState } from "react";
import { Button, Dialog, Spinner } from "@radix-ui/themes";
import { ArrowUp } from "@phosphor-icons/react/ArrowUp";
import { FolderSimple } from "@phosphor-icons/react/FolderSimple";
import { HardDrives } from "@phosphor-icons/react/HardDrives";
import type { WorkspaceDirectoryListing } from "../types";
import type { AgentWorkspaceModel } from "../useAgentWorkspace";
import { ManagementDialogHeader } from "./AgentDialogs";

type WorkspaceDialogProps = {
  model: AgentWorkspaceModel;
  open: boolean;
  onOpenChange: (open: boolean) => void;
};

export function WorkspaceDialog({ model, open, onOpenChange }: WorkspaceDialogProps) {
  const [listing, setListing] = useState<WorkspaceDirectoryListing | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const requestId = useRef(0);
  const sessionId = model.snapshot?.currentSession.sessionId;

  async function browse(path?: string) {
    const currentRequest = requestId.current + 1;
    requestId.current = currentRequest;
    setLoading(true);
    setError(null);
    try {
      const next = await model.browseWorkspace(path);
      if (requestId.current === currentRequest) setListing(next);
    } catch (cause) {
      if (requestId.current === currentRequest) {
        setError(cause instanceof Error ? cause.message : "Unable to browse this folder.");
      }
    } finally {
      if (requestId.current === currentRequest) setLoading(false);
    }
  }

  useEffect(() => {
    if (!open) return;
    setListing(null);
    void browse(model.snapshot?.workspace);
    // 重新打开或切换 Session 时从该 Session 当前绑定的 Workspace 开始。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, sessionId]);

  async function useCurrentFolder() {
    if (!listing || loading) return;
    setError(null);
    try {
      await model.setWorkspace(listing.current);
      onOpenChange(false);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Unable to use this folder.");
    }
  }

  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Content className="management-dialog workspace-browser-dialog" maxWidth="640px">
        <ManagementDialogHeader
          title="Choose workspace"
          description="Browse folders on this computer, then use the open folder as this Session's workspace."
        />
        <div className="management-dialog-body workspace-browser-body">
          <div className="workspace-browser-location" title={listing?.current}>
            <FolderSimple />
            <span>{listing?.current ?? model.snapshot?.workspace ?? "Loading folder"}</span>
          </div>

          {listing && listing.roots.length > 0 && (
            <div className="workspace-root-list" aria-label="Available drives">
              {listing.roots.map((root) => (
                <button
                  type="button"
                  key={root.path}
                  className={root.path === listing.current ? "active" : ""}
                  onClick={() => void browse(root.path)}
                >
                  <HardDrives /> {root.name}
                </button>
              ))}
            </div>
          )}

          <div className="workspace-browser-toolbar">
            <Button
              type="button"
              variant="soft"
              color="gray"
              size="2"
              disabled={!listing?.parent || loading}
              onClick={() => listing?.parent && void browse(listing.parent)}
            >
              <ArrowUp /> Up one level
            </Button>
            {loading && <span className="workspace-browser-loading"><Spinner size="1" /> Loading</span>}
          </div>

          {error && <p className="workspace-browser-error" role="alert">{error}</p>}
          <div className="workspace-directory-list" aria-label="Folders">
            {listing?.directories.map((directory) => (
              <button
                type="button"
                key={directory.path}
                onClick={() => void browse(directory.path)}
                title={directory.path}
              >
                <FolderSimple />
                <span>{directory.name}</span>
              </button>
            ))}
            {!loading && listing && listing.directories.length === 0 && (
              <p className="workspace-browser-empty">This folder has no subfolders.</p>
            )}
          </div>

          <div className="workspace-browser-actions">
            <Dialog.Close>
              <Button type="button" variant="soft" color="gray">Cancel</Button>
            </Dialog.Close>
            <Button
              type="button"
              onClick={() => void useCurrentFolder()}
              disabled={!listing || loading}
              loading={model.pendingAction === "workspace-set"}
            >
              Use this folder
            </Button>
          </div>
        </div>
      </Dialog.Content>
    </Dialog.Root>
  );
}
