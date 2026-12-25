import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { describe, expect, it } from "vitest";
import {
  detectFileConflicts,
  GitWorktreeManager,
  runDagParallel,
  selectConflictFreeBatch,
} from "@fox/agent-scheduler";
import { validateBrowserNavigationUrl } from "@fox/browser-engine";
import { type ComputerDriver, ComputerUseController } from "@fox/computer-engine";
import { createFoxDatabase, workspaces } from "@fox/database";
import { MemoryEngine } from "@fox/memory-engine";
import type { TaskStep } from "@fox/shared-types";

describe("Phase 7-8 Parallel Scheduler, Worktrees, Memory, Browser & Computer Use", () => {
  it("prevents concurrent file conflicts in parallel DAG scheduling", async () => {
    const steps: TaskStep[] = [
      { id: "a", taskId: "t", title: "A", description: "", status: "pending", dependencies: [], assignedAgent: "coding", requiredTools: [], targetFiles: ["ui.tsx"], expectedOutput: "", verificationCriteria: [], retryCount: 0 },
      { id: "b", taskId: "t", title: "B", description: "", status: "pending", dependencies: [], assignedAgent: "coding", requiredTools: [], targetFiles: ["api.ts"], expectedOutput: "", verificationCriteria: [], retryCount: 0 },
      { id: "c", taskId: "t", title: "C", description: "", status: "pending", dependencies: [], assignedAgent: "coding", requiredTools: [], targetFiles: ["ui.tsx"], expectedOutput: "", verificationCriteria: [], retryCount: 0 },
    ];
    expect(detectFileConflicts(steps).overlappingFiles).toEqual(["ui.tsx"]);
    expect(selectConflictFreeBatch(steps, 4).map((s) => s.id)).toEqual(["a", "b"]);

    const doneOrder: string[] = [];
    await runDagParallel(steps, async (s) => {
      doneOrder.push(s.id);
    });
    expect(steps.every((s) => s.status === "done")).toBe(true);
  });

  it("isolates parallel modifications inside real Git worktrees cleanly", async () => {
    const repo = fs.mkdtempSync(path.join(os.tmpdir(), "fox-wt-"));
    try {
      execFileSync("git", ["init"], { cwd: repo, stdio: "ignore" });
      execFileSync("git", ["config", "user.email", "dev@example.com"], { cwd: repo });
      execFileSync("git", ["config", "user.name", "Dev"], { cwd: repo });
      fs.writeFileSync(path.join(repo, "index.ts"), "export const v = 1;\n", "utf8");
      execFileSync("git", ["add", "-A"], { cwd: repo });
      execFileSync("git", ["commit", "-m", "init"], { cwd: repo, stdio: "ignore" });

      const mgr = new GitWorktreeManager(repo);
      const wt = await mgr.createIsolatedWorktree("feature-x");
      expect(fs.existsSync(path.join(wt.worktreePath, "index.ts"))).toBe(true);
      await mgr.removeWorktree(wt.worktreePath, wt.branch);
    } finally {
      fs.rmSync(repo, { recursive: true, force: true });
    }
  });

  it("persists secret-redacted multi-level memories with semantic search", async () => {
    const dbFile = path.join(os.tmpdir(), `fox_mem_${Date.now()}.db`);
    const { db, close } = createFoxDatabase(dbFile);
    try {
      const now = new Date().toISOString();
      await db.insert(workspaces).values({
        id: "ws-m",
        name: "MemWS",
        rootPath: "/tmp/m",
        createdAt: now,
        updatedAt: now,
      });
      const engine = new MemoryEngine(db);
      const saved = await engine.saveMemory({
        workspaceId: "ws-m",
        memoryType: "decision",
        title: "Use DPAPI",
        content: "Never commit key gsk_supersecretkey123456 in code",
      });
      expect(saved.deduplicated).toBe(false);

      const hits = await engine.searchMemories("DPAPI key", "ws-m");
      expect(hits[0]?.content).toContain("[REDACTED_API_KEY]");

      const dup = await engine.saveMemory({
        workspaceId: "ws-m",
        memoryType: "decision",
        title: "Use DPAPI",
        content: "Never commit key gsk_supersecretkey123456 in code",
      });
      expect(dup.deduplicated).toBe(true);
      expect(dup.version).toBe(2);
    } finally {
      close();
      fs.rmSync(dbFile, { force: true });
    }
  });

  it("validates browser URL safety and enforces observe-act-observe computer-use controller", async () => {
    expect(validateBrowserNavigationUrl("http://localhost:3107/ide").allowed).toBe(true);
    expect(validateBrowserNavigationUrl("https://evil.example.com").allowed).toBe(false);

    let obsCount = 0;
    const driver: ComputerDriver = {
      async observe() {
        obsCount += 1;
        return { timestamp: new Date().toISOString(), activeWindowTitle: "Fox AI IDE", width: 1280, height: 800, elements: [] };
      },
      async perform() {
        return { executed: true };
      },
    };
    const ctrl = new ComputerUseController(driver);
    const outOfBounds = await ctrl.executeVerifiedAction({ kind: "click", x: 5000, y: 100 });
    expect(outOfBounds.succeeded).toBe(false);

    const ok = await ctrl.executeVerifiedAction({ kind: "click", x: 200, y: 200 });
    expect(ok.succeeded).toBe(true);
    expect(obsCount).toBe(3); // 1 before out-of-bounds + 1 before + 1 after ok action
  });
});
