import { defineConfig } from "vitest/config";
import path from "node:path";

export default defineConfig({
  resolve: {
    alias: {
      "@fox/shared-types": path.resolve(__dirname, "packages/shared-types/src/index.ts"),
      "@fox/database": path.resolve(__dirname, "packages/database/src/index.ts"),
      "@fox/workspace-engine": path.resolve(__dirname, "packages/workspace-engine/src/index.ts"),
      "@fox/permission-engine": path.resolve(__dirname, "packages/permission-engine/src/index.ts"),
      "@fox/provider-adapters": path.resolve(__dirname, "packages/provider-adapters/src/index.ts"),
      "@fox/model-router": path.resolve(__dirname, "packages/model-router/src/index.ts"),
      "@fox/context-engine": path.resolve(__dirname, "packages/context-engine/src/index.ts"),
      "@fox/tool-runtime": path.resolve(__dirname, "packages/tool-runtime/src/index.ts"),
      "@fox/planner": path.resolve(__dirname, "packages/planner/src/index.ts"),
      "@fox/agent-core": path.resolve(__dirname, "packages/agent-core/src/index.ts"),
      "@fox/verification-engine": path.resolve(__dirname, "packages/verification-engine/src/index.ts"),
      "@fox/agent-scheduler": path.resolve(__dirname, "packages/agent-scheduler/src/index.ts"),
      "@fox/memory-engine": path.resolve(__dirname, "packages/memory-engine/src/index.ts"),
      "@fox/browser-engine": path.resolve(__dirname, "packages/browser-engine/src/index.ts"),
      "@fox/computer-engine": path.resolve(__dirname, "packages/computer-engine/src/index.ts"),
    },
  },
  test: {
    environment: "node",
    include: ["tests/**/*.test.ts", "packages/**/tests/**/*.test.ts"],
  },
});
