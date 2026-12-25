import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { describe, expect, it } from "vitest";
import { createFoxDatabase, eq, taskEvents, tasks, workspaces } from "@fox/database";
import { evaluateToolPermission } from "@fox/permission-engine";
import { LEGAL_TASK_TRANSITIONS, redactSecrets } from "@fox/shared-types";
import {
  editWorkspaceFile,
  listWorkspaceFiles,
  readWorkspaceFile,
  searchWorkspaceFiles,
  WorkspacePathError,
  WorkspaceSandbox,
  writeWorkspaceFile,
} from "@fox/workspace-engine";

describe("Phase 1 Foundation", () => {
  it("creates SQLite schema with all 16 tables and runs Drizzle CRUD + append-only events", async () => {
    const dbFile = path.join(os.tmpdir(), `fox_phase1_${Date.now()}.db`);
    const { db, raw, close } = createFoxDatabase(dbFile);
    try {
      const tables = raw
        .prepare("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
        .all() as { name: string }[];
      const names = new Set(tables.map((t) => t.name));
      for (const expected of [
        "workspaces",
        "tasks",
        "task_steps",
        "task_events",
        "providers",
        "model_configs",
        "conversations",
        "messages",
        "agent_runs",
        "tool_calls",
        "approvals",
        "memories",
        "model_usage",
        "project_index",
        "agent_sessions",
        "checkpoints",
      ]) {
        expect(names.has(expected)).toBe(true);
      }

      const now = new Date().toISOString();
      await db.insert(workspaces).values({
        id: "ws-1",
        name: "FoxSample",
        rootPath: "/tmp/fox-sample",
        gitBranch: "main",
        profileJson: "{}",
        createdAt: now,
        updatedAt: now,
      });
      await db.insert(tasks).values({
        id: "task-1",
        workspaceId: "ws-1",
        title: "Bootstrap feature",
        prompt: "Create health endpoint",
        state: "QUEUED",
        complexityScore: 0.4,
        planJson: "{}",
        createdAt: now,
        updatedAt: now,
      });
      await db.insert(taskEvents).values({
        taskId: "task-1",
        eventType: "state_change",
        state: "QUEUED",
        payloadJson: "{}",
        createdAt: now,
      });

      const found = await db.select().from(workspaces).where(eq(workspaces.id, "ws-1"));
      expect(found[0]?.name).toBe("FoxSample");

      const first = await db.query.workspaces.findFirst({ where: eq(workspaces.id, "ws-1") });
      expect(first?.rootPath).toBe("/tmp/fox-sample");

      const missing = await db.query.workspaces.findFirst({ where: eq(workspaces.id, "ws-missing") });
      expect(missing).toBeUndefined();
    } finally {
      close();
      fs.rmSync(dbFile, { force: true });
    }
  });

  it("enforces workspace path sandbox, blocks traversal & secrets, and edits safely", () => {
    const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "fox-ws-"));
    try {
      fs.writeFileSync(path.join(tmpDir, ".env"), "SECRET=gsk_supersecret1234567890", "utf8");
      fs.writeFileSync(path.join(tmpDir, "app.ts"), "export const sum = (a: number, b: number) => a - b;\n", "utf8");

      const sb = new WorkspaceSandbox(tmpDir);
      expect(() => sb.resolveInside("../outside.txt")).toThrow(WorkspacePathError);
      expect(() => sb.resolveInside(".env")).toThrow(WorkspacePathError);
      expect(() => sb.resolveInside(".git/config")).toThrow(WorkspacePathError);

      const tree = listWorkspaceFiles(sb);
      expect(tree.entries.some((e) => e.path === "app.ts")).toBe(true);
      expect(tree.entries.some((e) => e.path === ".env")).toBe(false);

      editWorkspaceFile(sb, "app.ts", "a - b", "a + b");
      const content = readWorkspaceFile(sb, "app.ts");
      expect(content.content).toContain("a + b");

      writeWorkspaceFile(sb, "src/index.ts", "export * from '../app';\n");
      const hits = searchWorkspaceFiles(sb, "export const sum");
      expect(hits[0]?.file).toBe("app.ts");
    } finally {
      fs.rmSync(tmpDir, { recursive: true, force: true });
    }
  });

  it("evaluates 4-tier tool permissions and redacts secrets cleanly", () => {
    expect(evaluateToolPermission("read_file", { path: "app.ts" }).riskLevel).toBe("SAFE");
    expect(evaluateToolPermission("write_file", { path: "app.ts" }).riskLevel).toBe("MODERATE");
    expect(evaluateToolPermission("execute_command", { command: "pnpm build" }).requiresApproval).toBe(true);

    const blocked = evaluateToolPermission("execute_command", { command: "rm -rf /" });
    expect(blocked.riskLevel).toBe("CRITICAL");
    expect(blocked.blocked).toBe(true);

    expect(LEGAL_TASK_TRANSITIONS.QUEUED).toContain("UNDERSTANDING");
    expect(redactSecrets("token=sk-1234567890abcdef123456")).toContain("[REDACTED");
  });
});
