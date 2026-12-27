import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

const dir = (p: string) => fileURLToPath(new URL(p, import.meta.url));

// The pages of the web client are used as they are. Their libraries come from this folder, so that there is one copy of each.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { "@web": dir("../web/src") }, dedupe: ["react", "react-dom", "react-router-dom", "@tanstack/react-query", "@xyflow/react", "@testing-library/react"] },
  server: { fs: { allow: [dir("."), dir("../web/src")] } },
  build: { target: "es2022", chunkSizeWarningLimit: 900 },
  test: { environment: "jsdom", setupFiles: "./src/test/setup.ts" },
});
