import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { describe, expect, it, vi } from "vitest";
import { FoxAgentOrchestrator } from "@fox/agent-core";
import { ProjectContextEngine } from "@fox/context-engine";
import { createFoxDatabase, eq, tasks, workspaces } from "@fox/database";
import { ModelRouter } from "@fox/model-router";
import { evaluateToolPermission } from "@fox/permission-engine";
import { ADAPTERS, DEFAULT_MODEL_REGISTRY, type ProviderAdapter, ProviderError } from "@fox/provider-adapters";
import type { ProviderId } from "@fox/shared-types";
import { z } from "@fox/shared-types";
import { ToolRuntime } from "@fox/tool-runtime";
import { WorkspaceSandbox } from "@fox/workspace-engine";

describe("Comprehensive QA Security, Repair, Timeout & Concurrency Suite", () => {
  it("BUG-03: blocks .env bypasses via directory names containing .example while allowing exact .env.example", () => {
    expect(evaluateToolPermission("write_file", { path: "examples/.env" }).blocked).toBe(true);
    expect(evaluateToolPermission("write_file", { path: "foo.example/.env" }).blocked).toBe(true);
    expect(evaluateToolPermission("write_file", { path: ".env.example.secret" }).blocked).toBe(true);
    expect(evaluateToolPermission("write_file", { path: "certs/server.pfx" }).blocked).toBe(true);
    expect(evaluateToolPermission("write_file", { path: ".env.example" }).blocked).toBe(false);
    expect(evaluateToolPermission("write_file", { path: "config/.env.template" }).blocked).toBe(false);
  });

  it("BUG-06: normalizes Windows backslashes on inspect_imports and enforces tool timeoutMs", async () => {
    const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "fox-tool-"));
    try {
      fs.writeFileSync(path.join(tmpDir, "a.ts"), "export const x = 1;\n", "utf8");
      fs.writeFileSync(path.join(tmpDir, "b.ts"), "import { x } from './a';\nexport const y = x + 1;\n", "utf8");

      const sb = new WorkspaceSandbox(tmpDir);
      const ctxEngine = new ProjectContextEngine(sb);
      const rt = new ToolRuntime();

      const res = await rt.execute(
        "inspect_imports",
        { path: "sub\\..\\b.ts" },
        { workspaceId: "w1", sandbox: sb, contextEngine: ctxEngine },
      );
      expect(res.ok).toBe(true);
      expect(res.result?.imports).toContain("a.ts");

      rt.register({
        name: "slow_tool",
        description: "hangs",
        inputSchema: z.object({}),
        jsonSchema: { type: "object" },
        timeoutMs: 40,
        handler: () => new Promise(() => {}),
      });
      const timed = await rt.execute("slow_tool", {}, { workspaceId: "w1", sandbox: sb, contextEngine: ctxEngine });
      expect(timed.ok).toBe(false);
      expect(timed.error).toContain("timed out");
    } finally {
      fs.rmSync(tmpDir, { recursive: true, force: true });
    }
  });

  it("BUG-06: formats multi-turn Gemini tool results without empty text parts", async () => {
    let capturedBody: Record<string, unknown> | null = null;
    const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
      capturedBody = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
      return new Response(
        JSON.stringify({
          candidates: [{ content: { parts: [{ text: "Verified" }] } }],
          usageMetadata: { promptTokenCount: 12, completionTokenCount: 4 },
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    });
    vi.stubGlobal("fetch", fetchMock);
    try {
      const geminiSpec = DEFAULT_MODEL_REGISTRY.find((m) => m.providerId === "gemini")!;
      const res = await ADAPTERS.gemini.complete(
        {
          spec: geminiSpec,
          messages: [
            { role: "system", content: "Sys" },
            { role: "user", content: "Inspect a.ts" },
            { role: "assistant", content: "", toolCalls: [{ id: "1", name: "read_file", arguments: { path: "a.ts" } }] },
            { role: "tool", name: "read_file", toolCallId: "1", content: "export const a = 1;" },
          ],
        },
        "AIzaFakeTestKey1234567890",
      );
      expect(res.content).toBe("Verified");
      const contents = (capturedBody?.contents as { parts: { text: string }[] }[]) ?? [];
      expect(contents.every((c) => c.parts[0].text.length > 0)).toBe(true);
      expect(contents[2]?.parts[0]?.text).toContain("Tool `read_file` result");
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("BUG-05: re-runs testCommand inside self-healing re-verification loop", async () => {
    const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "fox-repair-cmd-"));
    const dbFile = path.join(os.tmpdir(), `fox_repair_${Date.now()}.db`);
    const { db, close } = createFoxDatabase(dbFile);
    try {
      // Valid syntax TypeScript file that triggers a failing script until repaired
      fs.writeFileSync(path.join(tmpDir, "calc.ts"), "export const bug = true;\n", "utf8");
      const now = new Date().toISOString();
      await db.insert(workspaces).values({
        id: "ws-rep",
        name: "RepairWS",
        rootPath: tmpDir,
        createdAt: now,
        updatedAt: now,
      });

      const rt = new ToolRuntime();
      rt.register({
        name: "execute_command",
        description: "mock cmd checker",
        inputSchema: z.object({ command: z.string() }),
        jsonSchema: { type: "object", properties: { command: { type: "string" } } },
        timeoutMs: 5000,
        handler: async (_args, ctx) => {
          const text = fs.readFileSync(ctx.sandbox.resolveInside("calc.ts"), "utf8");
          const ok = text.includes("bug = false");
          return { exitCode: ok ? 0 : 1, stdout: ok ? "PASS" : "", stderr: ok ? "" : "calc.ts assertion failed" };
        },
      });

      let turn = 0;
      const adapter: ProviderAdapter = {
        providerId: "gemini",
        defaultBaseUrl: "http://mock",
        async complete(req) {
          turn += 1;
          const sys = req.messages[0]?.content ?? "";
          if (sys.includes("Return JSON plan")) {
            return {
              content: JSON.stringify({
                objective: "Fix calc.ts",
                steps: [{ id: "s1", title: "Step 1", description: "Check", dependencies: [], assignedAgent: "coding", targetFiles: ["calc.ts"] }],
              }),
              modelId: req.spec.id,
              providerId: "gemini",
              toolCalls: [],
              promptTokens: 5,
              completionTokens: 5,
              estimatedCostUsd: 0,
              latencyMs: 5,
            };
          }
          if (JSON.stringify(req.messages).includes("failures")) {
            return {
              content: "Fixed calc.ts",
              modelId: req.spec.id,
              providerId: "gemini",
              toolCalls: [{ id: "r1", name: "write_file", arguments: { path: "calc.ts", content: "export const bug = false;\n" } }],
              promptTokens: 5,
              completionTokens: 5,
              estimatedCostUsd: 0,
              latencyMs: 5,
            };
          }
          return {
            content: "Done step " + turn,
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
        gemini: adapter,
        groq: adapter,
        nvidia_nim: adapter,
        openrouter: adapter,
        ollama: adapter,
      });

      const orchestrator = new FoxAgentOrchestrator(db, router, rt);
      const outcome = await orchestrator.runTask({
        workspaceId: "ws-rep",
        prompt: "Fix bug in calc.ts",
        sandbox: new WorkspaceSandbox(tmpDir),
        contextEngine: new ProjectContextEngine(new WorkspaceSandbox(tmpDir)),
        getApiKey: () => "mock",
        enabledProviders: new Set<ProviderId>(["gemini"]),
        testCommand: "check-calc",
      });

      expect(outcome.state).toBe("COMPLETED");
      expect(fs.readFileSync(path.join(tmpDir, "calc.ts"), "utf8")).toContain("bug = false");
      const taskRow = await db.query.tasks.findFirst({ where: eq(tasks.id, outcome.taskId) });
      expect(taskRow?.state).toBe("COMPLETED");
    } finally {
      close();
      fs.rmSync(tmpDir, { recursive: true, force: true });
      fs.rmSync(dbFile, { force: true });
    }
  });

  it("handles concurrent ModelRouter bursts with rate-limit fallback without infinite loops", async () => {
    const adapterFor = (pid: ProviderId, rateLimited = false): ProviderAdapter => ({
      providerId: pid,
      defaultBaseUrl: "http://mock",
      async complete(req) {
        if (rateLimited) throw new ProviderError("rate limited", "rate_limit", true, 429);
        return {
          content: `ok-${pid}`,
          modelId: req.spec.id,
          providerId: pid,
          toolCalls: [],
          promptTokens: 2,
          completionTokens: 2,
          estimatedCostUsd: 0,
          latencyMs: 5,
        };
      },
      async *stream() {
        yield { type: "delta", delta: "ok" };
      },
      async healthCheck() {
        return { ok: !rateLimited, message: pid };
      },
    });

    const router = new ModelRouter(DEFAULT_MODEL_REGISTRY, {
      gemini: adapterFor("gemini", true),
      nvidia_nim: adapterFor("nvidia_nim", true),
      groq: adapterFor("groq", false),
      openrouter: adapterFor("openrouter", false),
      ollama: adapterFor("ollama", false),
    });

    const started = performance.now();
    const results = await Promise.all(
      Array.from({ length: 12 }, (_, idx) =>
        router.routeAndComplete({
          requirements: { taskType: "coding", needsTools: true },
          messages: [{ role: "user", content: `Prompt ${idx}` }],
          getApiKey: () => "k",
          enabledProviders: new Set<ProviderId>(["gemini", "nvidia_nim", "groq"]),
        }),
      ),
    );
    const elapsed = performance.now() - started;
    expect(results).toHaveLength(12);
    expect(results.every((r) => r.providerId === "groq")).toBe(true);
    expect(elapsed).toBeLessThan(2000);
  });
});
