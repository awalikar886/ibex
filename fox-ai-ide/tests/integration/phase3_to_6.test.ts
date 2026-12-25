import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { describe, expect, it } from "vitest";
import { FoxAgentOrchestrator } from "@fox/agent-core";
import { ProjectContextEngine } from "@fox/context-engine";
import { checkpoints, createFoxDatabase, eq, taskEvents, tasks, workspaces } from "@fox/database";
import { ModelRouter } from "@fox/model-router";
import { generateTaskPlan, replanFailedStep, validateStepDag } from "@fox/planner";
import { DEFAULT_MODEL_REGISTRY, type ProviderAdapter } from "@fox/provider-adapters";
import type { ProviderId } from "@fox/shared-types";
import { ToolRuntime } from "@fox/tool-runtime";
import { validateFileSyntax } from "@fox/verification-engine";
import { WorkspaceSandbox } from "@fox/workspace-engine";

describe("Phase 3-6 Agent Intelligence, Context Engine & Self-Healing", () => {
  it("indexes TypeScript AST symbols & imports and ranks hybrid context within token budget", () => {
    const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "fox-ctx-"));
    try {
      fs.writeFileSync(
        path.join(tmpDir, "auth.ts"),
        "export function verifyToken(token: string): boolean {\n  return token.startsWith('fox_');\n}\n",
        "utf8",
      );
      fs.writeFileSync(
        path.join(tmpDir, "routes.ts"),
        "import { verifyToken } from './auth';\nexport function handleRequest(tok: string) { return verifyToken(tok); }\n",
        "utf8",
      );
      fs.writeFileSync(path.join(tmpDir, "readme.md"), "# Unrelated notes\nJust docs.\n", "utf8");

      const ctxEngine = new ProjectContextEngine(new WorkspaceSandbox(tmpDir));
      const stats = ctxEngine.indexWorkspace();
      expect(stats.totalFiles).toBe(3);
      expect(ctxEngine.findSymbol("verifyToken")[0]?.filePath).toBe("auth.ts");
      expect(ctxEngine.inspectImports("routes.ts").imports).toContain("auth.ts");
      expect(ctxEngine.inspectImports("auth.ts").importedBy).toContain("routes.ts");

      const ret = ctxEngine.retrieveContext("verifyToken token", { focusFiles: ["auth.ts"], tokenBudget: 2000 });
      expect(ret.includedFiles[0]).toBe("auth.ts");
      expect(ret.includedFiles).toContain("routes.ts");
    } finally {
      fs.rmSync(tmpDir, { recursive: true, force: true });
    }
  });

  it("executes full orchestrator workflow with self-healing repair loop, checkpoints, and SQLite state events", async () => {
    const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "fox-e2e-"));
    const dbFile = path.join(os.tmpdir(), `fox_orch_${Date.now()}.db`);
    const { db, close } = createFoxDatabase(dbFile);

    try {
      fs.writeFileSync(path.join(tmpDir, "math.ts"), "export function add(a: number, b: number) { return a - b; }\n", "utf8");
      const now = new Date().toISOString();
      await db.insert(workspaces).values({
        id: "ws-e2e",
        name: "E2E",
        rootPath: tmpDir,
        createdAt: now,
        updatedAt: now,
      });

      let turn = 0;
      const mockAdapter: ProviderAdapter = {
        providerId: "gemini",
        defaultBaseUrl: "http://mock",
        async complete(req) {
          turn += 1;
          const sys = req.messages[0]?.content ?? "";
          if (sys.includes("Return JSON plan")) {
            return {
              content: JSON.stringify({
                objective: "Fix add()",
                steps: [
                  { id: "s1", title: "Fix math.ts", description: "Patch add() to a + b", dependencies: [], assignedAgent: "coding", targetFiles: ["math.ts"] },
                ],
              }),
              modelId: req.spec.id,
              providerId: "gemini",
              toolCalls: [],
              promptTokens: 10,
              completionTokens: 20,
              estimatedCostUsd: 0,
              latencyMs: 10,
            };
          }
          if (sys.includes("Analyze root cause") || JSON.stringify(req.messages).includes("failures")) {
            return {
              content: "Repairing syntax error in math.ts",
              modelId: req.spec.id,
              providerId: "gemini",
              toolCalls: [
                {
                  id: "tc-repair",
                  name: "write_file",
                  arguments: { path: "math.ts", content: "export function add(a: number, b: number) { return a + b; }\n" },
                },
              ],
              promptTokens: 10,
              completionTokens: 20,
              estimatedCostUsd: 0,
              latencyMs: 10,
            };
          }
          if (turn === 2) {
            // Deliberately inject a syntax error first so Phase 6 Verification + Self-Healing triggers!
            return {
              content: "",
              modelId: req.spec.id,
              providerId: "gemini",
              toolCalls: [
                {
                  id: "tc-broken",
                  name: "write_file",
                  arguments: { path: "math.ts", content: "export function add(a: number, b: number) { return a + b;" },
                },
              ],
              promptTokens: 10,
              completionTokens: 10,
              estimatedCostUsd: 0,
              latencyMs: 10,
            };
          }
          return {
            content: "Applied fix.",
            modelId: req.spec.id,
            providerId: "gemini",
            toolCalls: [],
            promptTokens: 5,
            completionTokens: 5,
            estimatedCostUsd: 0,
            latencyMs: 5,
          };
        },
        async *stream() {
          yield { type: "delta", delta: "ok" };
        },
        async healthCheck() {
          return { ok: true, message: "ok" };
        },
      };

      const router = new ModelRouter(DEFAULT_MODEL_REGISTRY, {
        gemini: mockAdapter,
        groq: mockAdapter,
        nvidia_nim: mockAdapter,
        openrouter: mockAdapter,
        ollama: mockAdapter,
      });

      const sandbox = new WorkspaceSandbox(tmpDir);
      const contextEngine = new ProjectContextEngine(sandbox);
      const orchestrator = new FoxAgentOrchestrator(db, router, new ToolRuntime());

      const outcome = await orchestrator.runTask({
        workspaceId: "ws-e2e",
        prompt: "Fix add() in math.ts",
        sandbox,
        contextEngine,
        getApiKey: () => "mock-key",
        enabledProviders: new Set<ProviderId>(["gemini"]),
      });

      expect(outcome.state).toBe("COMPLETED");
      expect(outcome.changedFiles).toContain("math.ts");
      expect(fs.readFileSync(path.join(tmpDir, "math.ts"), "utf8")).toContain("return a + b;");

      const events = await db.select().from(taskEvents).where(eq(taskEvents.taskId, outcome.taskId));
      const statesSeen = events.map((e) => e.state);
      expect(statesSeen).toContain("UNDERSTANDING");
      expect(statesSeen).toContain("PLANNING");
      expect(statesSeen).toContain("REPAIRING");
      expect(statesSeen).toContain("COMPLETED");

      const cpList = await db.select().from(checkpoints).where(eq(checkpoints.taskId, outcome.taskId));
      expect(cpList.length).toBeGreaterThanOrEqual(2);

      const savedTask = await db.query.tasks.findFirst({ where: eq(tasks.id, outcome.taskId) });
      expect(savedTask?.state).toBe("COMPLETED");
    } finally {
      close();
      fs.rmSync(tmpDir, { recursive: true, force: true });
      fs.rmSync(dbFile, { force: true });
    }
  });

  it("validates DAG cycles, syntax validator, and selective failure replanning", async () => {
    const plan = await generateTaskPlan({ taskId: "t1", prompt: "Fix auth", contextFiles: ["auth.ts"] });
    validateStepDag(plan.steps);
    plan.steps[0].status = "done";
    const replanned = replanFailedStep(plan.steps, "step-2", "TypeError");
    expect(replanned[0].status).toBe("done"); // Preserved completed upstream work!
    expect(replanned[1].retryCount).toBe(1);
    expect(validateFileSyntax("broken.ts", "function x( {").valid).toBe(false);
    expect(validateFileSyntax("good.ts", "export const x = 1;").valid).toBe(true);
  });
});
