import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";
import tsconfigPaths from "vite-tsconfig-paths";

export default defineConfig({
  plugins: [react(), tsconfigPaths()],
  test: {
    environment: "jsdom",
    globals: true,
    testTimeout: 15000,
    setupFiles: ["./src/test/setup.ts"],
    include: ["src/**/*.test.ts", "src/**/*.test.tsx"],
    exclude: ["e2e/**", "playwright.config.ts", "playwright.polish.config.ts"],
    coverage: {
      provider: "v8",
      reporter: ["text", "html"],
      include: [
        "src/app/api/ide/[...path]/route.ts",
        "src/app/api/ide/ws-token/route.ts",
        "src/lib/backend-auth.ts",
        "src/hooks/use-hermes-stream.ts",
        "src/components/ide/ide-workbench.tsx",
      ],
      thresholds: {
        lines: 60,
        branches: 45,
        functions: 55,
        statements: 60,
      },
    },
  },
});
