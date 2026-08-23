// App 只负责会话导航与主聊天外壳，业务数据集中在 useAgentWorkspace。
import { useEffect, useState } from "react";
import { Skeleton } from "@radix-ui/themes";
import { ChatPanel } from "./components/ChatPanel";
import { SessionSidebar } from "./components/SessionSidebar";
import { useAgentWorkspace } from "./useAgentWorkspace";

export function App() {
  // model 是页面的唯一业务状态来源，子组件只接收数据和动作，不重复请求 API。
  const model = useAgentWorkspace();
  const [navigationCollapsed, setNavigationCollapsed] = useState(
    () => localStorage.getItem("sjtuclaw-navigation-collapsed") === "true",
  );
  const [navigationOpen, setNavigationOpen] = useState(false);

  useEffect(() => {
    localStorage.setItem("sjtuclaw-navigation-collapsed", String(navigationCollapsed));
  }, [navigationCollapsed]);

  useEffect(() => {
    function closeOverlays(event: globalThis.KeyboardEvent) {
      if (event.key !== "Escape") return;
      setNavigationOpen(false);
    }
    document.addEventListener("keydown", closeOverlays);
    return () => document.removeEventListener("keydown", closeOverlays);
  }, []);

  if (model.initialLoading && !model.snapshot) {
    return <LoadingShell />;
  }

  // CSS 根据这些状态类在桌面导航与移动抽屉之间切换。
  const shellClass = [
    "app-shell",
    navigationCollapsed ? "navigation-collapsed" : "",
    navigationOpen ? "navigation-open" : "",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <div className={shellClass}>
      <SessionSidebar
        model={model}
        collapsed={navigationCollapsed}
        onCollapse={() => setNavigationCollapsed((value) => !value)}
        onMobileClose={() => setNavigationOpen(false)}
      />
      <ChatPanel
        model={model}
        onOpenNavigation={() => {
          setNavigationCollapsed(false);
          setNavigationOpen(true);
        }}
      />
      <button
        className="app-backdrop"
        onClick={() => setNavigationOpen(false)}
        aria-label="Close open panel"
      />
    </div>
  );
}

function LoadingShell() {
  return (
    <div className="loading-shell" aria-label="Loading SJTUClaw">
      <aside>
        <div className="loading-brand"><Skeleton width="38px" height="38px" /><Skeleton width="112px" height="20px" /></div>
        <Skeleton height="40px" />
        <Skeleton height="34px" />
        <Skeleton height="54px" />
        <Skeleton height="54px" />
        <Skeleton height="54px" />
      </aside>
      <main>
        <div className="loading-toolbar"><Skeleton width="180px" height="28px" /></div>
        <div className="loading-message-column">
          <Skeleton width="72%" height="84px" />
          <Skeleton width="48%" height="64px" />
          <Skeleton width="64%" height="110px" />
        </div>
        <Skeleton className="loading-composer" height="108px" />
      </main>
    </div>
  );
}
