// 浏览器入口只安装全局主题、字体和图标默认值，页面状态由 App 向下管理。
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { IconContext } from "@phosphor-icons/react/dist/lib/context";
import { Theme } from "@radix-ui/themes";
import "@fontsource-variable/manrope";
import "@fontsource/ibm-plex-mono/400.css";
import "@radix-ui/themes/styles.css";
import "./styles.css";
import { App } from "./App";

// StrictMode 在开发环境帮助发现非幂等副作用，不影响生产构建行为。
createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <Theme
      appearance="dark"
      accentColor="jade"
      grayColor="sage"
      radius="large"
      scaling="95%"
      panelBackground="solid"
    >
      <IconContext.Provider value={{ size: 18, weight: "regular" }}>
        <App />
      </IconContext.Provider>
    </Theme>
  </StrictMode>,
);
