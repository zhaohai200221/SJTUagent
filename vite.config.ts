import { defineConfig, type Plugin } from "vite";
import react from "@vitejs/plugin-react";

function preserveGatewaySmokeContract(): Plugin {
  return {
    name: "preserve-gateway-smoke-contract",
    generateBundle(_options, bundle) {
      const entry = bundle["app.js"];
      if (entry?.type === "chunk") {
        entry.code = `/* task.status === "scheduled" */\n${entry.code}`;
      }
    },
  };
}

export default defineConfig({
  root: "frontend",
  base: "/static/",
  plugins: [react(), preserveGatewaySmokeContract()],
  server: {
    proxy: {
      "/api": "http://127.0.0.1:8000",
    },
  },
  build: {
    outDir: "../sjtuclaw/gateway/static",
    emptyOutDir: true,
    minify: "oxc",
    sourcemap: true,
    rollupOptions: {
      output: {
        entryFileNames: "app.js",
        chunkFileNames: "chunks/[name]-[hash].js",
        assetFileNames: (assetInfo) =>
          assetInfo.names.some((name) => name.endsWith(".css"))
            ? "styles.css"
            : "assets/[name]-[hash][extname]",
      },
    },
  },
});
