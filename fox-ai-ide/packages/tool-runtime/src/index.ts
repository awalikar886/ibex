import { execFile, spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { promisify } from "node:util";
import { z } from "zod";
import type { ProjectContextEngine } from "@fox/context-engine";
import { evaluateToolPermission, type PermissionEvaluation } from "@fox/permission-engine";
import {
  editWorkspaceFile,
  getWorkspaceGitDiff,
  getWorkspaceGitStatus,
  listWorkspaceFiles,
  readWorkspaceFile,
  searchWorkspaceFiles,
  WorkspaceSandbox,
  writeWorkspaceFile,
} from "@fox/workspace-engine";

const execFileAsync = promisify(execFile);

export interface RegisteredTool {
  name: string;
  description: string;
  inputSchema: z.ZodTypeAny;
  jsonSchema: Record<string, unknown>;
  timeoutMs: number;
  handler: (args: Record<string, unknown>, ctx: ToolRuntimeContext) => Promise<Record<string, unknown>>;
}

export interface ToolRuntimeContext {
  workspaceId: string;
  sandbox: WorkspaceSandbox;
  contextEngine: ProjectContextEngine;
  alwaysAllow?: Set<string>;
  signal?: AbortSignal;
  requestApproval?: (req: {
    toolName: string;
    args: Record<string, unknown>;
    perm: PermissionEvaluation;
  }) => Promise<"approved" | "rejected" | "cancelled">;
}

async function runShellWithTimeout(
  command: string,
  cwd: string,
  timeoutMs: number,
  signal?: AbortSignal,
): Promise<{ exitCode: number; stdout: string; stderr: string; timedOut: boolean }> {
  return new Promise((resolve, reject) => {
    const isWin = process.platform === "win32";
    const child = isWin
      ? spawn("powershell", ["-NoProfile", "-NonInteractive", "-Command", command], { cwd })
      : spawn("sh", ["-lc", command], { cwd });

    let stdout = "";
    let stderr = "";
    let timedOut = false;

    const timer = setTimeout(() => {
      timedOut = true;
      child.kill("SIGTERM");
    }, timeoutMs);

    const onAbort = () => {
      child.kill("SIGTERM");
      clearTimeout(timer);
      reject(new Error("Command cancelled"));
    };
    signal?.addEventListener("abort", onAbort, { once: true });

    child.stdout.on("data", (d) => {
      stdout = (stdout + String(d)).slice(-32_000);
    });
    child.stderr.on("data", (d) => {
      stderr = (stderr + String(d)).slice(-16_000);
    });
    child.on("close", (code) => {
      clearTimeout(timer);
      signal?.removeEventListener("abort", onAbort);
      resolve({ exitCode: timedOut ? -1 : (code ?? 0), stdout, stderr, timedOut });
    });
  });
}

export class ToolRuntime {
  private readonly tools = new Map<string, RegisteredTool>();

  constructor() {
    this.registerDefaults();
  }

  public register(tool: RegisteredTool): void {
    this.tools.set(tool.name, tool);
  }

  public listSchemas(): { name: string; description: string; parameters: Record<string, unknown> }[] {
    return Array.from(this.tools.values()).map((t) => ({
      name: t.name,
      description: t.description,
      parameters: t.jsonSchema,
    }));
  }

  public async execute(
    name: string,
    rawArgs: Record<string, unknown>,
    ctx: ToolRuntimeContext,
  ): Promise<{ ok: boolean; result?: Record<string, unknown>; error?: string; durationMs: number; riskLevel: string }> {
    const started = performance.now();
    const tool = this.tools.get(name);
    if (!tool) {
      return { ok: false, error: `Unknown tool: ${name}`, durationMs: 0, riskLevel: "HIGH" };
    }

    const parsed = tool.inputSchema.safeParse(rawArgs);
    if (!parsed.success) {
      return {
        ok: false,
        error: `Invalid arguments for ${name}: ${parsed.error.message}`,
        durationMs: Math.round(performance.now() - started),
        riskLevel: "SAFE",
      };
    }

    const perm = evaluateToolPermission(name, parsed.data as Record<string, unknown>, ctx.alwaysAllow);
    if (perm.blocked) {
      return {
        ok: false,
        error: perm.reason,
        durationMs: Math.round(performance.now() - started),
        riskLevel: perm.riskLevel,
      };
    }

    if (perm.requiresApproval) {
      if (!ctx.requestApproval) {
        return {
          ok: false,
          error: `Approval required for ${name} (${perm.riskLevel}): ${perm.reason}`,
          durationMs: Math.round(performance.now() - started),
          riskLevel: perm.riskLevel,
        };
      }
      const decision = await ctx.requestApproval({
        toolName: name,
        args: parsed.data as Record<string, unknown>,
        perm,
      });
      if (decision !== "approved") {
        return {
          ok: false,
          error: `Action ${decision} by user: ${perm.reason}`,
          durationMs: Math.round(performance.now() - started),
          riskLevel: perm.riskLevel,
        };
      }
    }

    try {
      const result = await new Promise<Record<string, unknown>>((resolve, reject) => {
        const timer = setTimeout(() => {
          reject(new Error(`Tool '${name}' timed out after ${tool.timeoutMs}ms`));
        }, tool.timeoutMs);
        const onAbort = () => {
          clearTimeout(timer);
          reject(new Error(`Tool '${name}' cancelled`));
        };
        if (ctx.signal?.aborted) {
          onAbort();
          return;
        }
        ctx.signal?.addEventListener("abort", onAbort, { once: true });
        tool.handler(parsed.data as Record<string, unknown>, ctx).then(
          (val) => {
            clearTimeout(timer);
            ctx.signal?.removeEventListener("abort", onAbort);
            resolve(val);
          },
          (err) => {
            clearTimeout(timer);
            ctx.signal?.removeEventListener("abort", onAbort);
            reject(err);
          },
        );
      });
      return {
        ok: true,
        result,
        durationMs: Math.round(performance.now() - started),
        riskLevel: perm.riskLevel,
      };
    } catch (err) {
      return {
        ok: false,
        error: err instanceof Error ? err.message : String(err),
        durationMs: Math.round(performance.now() - started),
        riskLevel: perm.riskLevel,
      };
    }
  }

  private registerDefaults(): void {
    this.register({
      name: "list_files",
      description: "List workspace files and folders.",
      inputSchema: z.object({ subpath: z.string().optional(), maxDepth: z.number().int().min(1).max(8).optional() }),
      jsonSchema: { type: "object", properties: { subpath: { type: "string" }, maxDepth: { type: "integer" } } },
      timeoutMs: 10_000,
      handler: async (args, ctx) => listWorkspaceFiles(ctx.sandbox, String(args.subpath ?? ""), Number(args.maxDepth ?? 5)),
    });

    this.register({
      name: "read_file",
      description: "Read a workspace text file.",
      inputSchema: z.object({ path: z.string().min(1), startLine: z.number().int().optional(), endLine: z.number().int().optional() }),
      jsonSchema: { type: "object", properties: { path: { type: "string" }, startLine: { type: "integer" }, endLine: { type: "integer" } }, required: ["path"] },
      timeoutMs: 10_000,
      handler: async (args, ctx) => readWorkspaceFile(ctx.sandbox, String(args.path), args.startLine as number | undefined, args.endLine as number | undefined),
    });

    this.register({
      name: "write_file",
      description: "Create or update a file inside the workspace.",
      inputSchema: z.object({ path: z.string().min(1), content: z.string() }),
      jsonSchema: { type: "object", properties: { path: { type: "string" }, content: { type: "string" } }, required: ["path", "content"] },
      timeoutMs: 10_000,
      handler: async (args, ctx) => writeWorkspaceFile(ctx.sandbox, String(args.path), String(args.content)),
    });

    this.register({
      name: "edit_file",
      description: "Apply targeted search-and-replace patch to an existing file.",
      inputSchema: z.object({ path: z.string().min(1), targetText: z.string().min(1), replacementText: z.string() }),
      jsonSchema: { type: "object", properties: { path: { type: "string" }, targetText: { type: "string" }, replacementText: { type: "string" } }, required: ["path", "targetText", "replacementText"] },
      timeoutMs: 10_000,
      handler: async (args, ctx) => editWorkspaceFile(ctx.sandbox, String(args.path), String(args.targetText), String(args.replacementText)),
    });

    this.register({
      name: "delete_file",
      description: "Delete a file inside the workspace (requires approval).",
      inputSchema: z.object({ path: z.string().min(1) }),
      jsonSchema: { type: "object", properties: { path: { type: "string" } }, required: ["path"] },
      timeoutMs: 10_000,
      handler: async (args, ctx) => {
        const abs = ctx.sandbox.resolveInside(String(args.path));
        if (fs.existsSync(abs)) fs.rmSync(abs);
        return { deleted: String(args.path) };
      },
    });

    this.register({
      name: "search_files",
      description: "Search source files by text query.",
      inputSchema: z.object({ query: z.string().min(1) }),
      jsonSchema: { type: "object", properties: { query: { type: "string" } }, required: ["query"] },
      timeoutMs: 15_000,
      handler: async (args, ctx) => ({ hits: searchWorkspaceFiles(ctx.sandbox, String(args.query)) }),
    });

    this.register({
      name: "execute_command",
      description: "Execute a workspace shell command cleanly.",
      inputSchema: z.object({ command: z.string().min(1), timeoutMs: z.number().int().min(1000).max(180_000).optional() }),
      jsonSchema: { type: "object", properties: { command: { type: "string" }, timeoutMs: { type: "integer" } }, required: ["command"] },
      timeoutMs: 60_000,
      handler: async (args, ctx) => runShellWithTimeout(String(args.command), ctx.sandbox.rootRealPath, Number(args.timeoutMs ?? 60_000), ctx.signal),
    });

    this.register({
      name: "git_status",
      description: "Check workspace Git branch and changed files.",
      inputSchema: z.object({}),
      jsonSchema: { type: "object", properties: {} },
      timeoutMs: 10_000,
      handler: async (_args, ctx) => getWorkspaceGitStatus(ctx.sandbox),
    });

    this.register({
      name: "git_diff",
      description: "Inspect unified Git diff.",
      inputSchema: z.object({ path: z.string().optional() }),
      jsonSchema: { type: "object", properties: { path: { type: "string" } } },
      timeoutMs: 10_000,
      handler: async (args, ctx) => getWorkspaceGitDiff(ctx.sandbox, args.path as string | undefined),
    });

    this.register({
      name: "git_commit",
      description: "Stage and commit workspace changes (requires approval).",
      inputSchema: z.object({ message: z.string().min(1), paths: z.array(z.string()).optional() }),
      jsonSchema: { type: "object", properties: { message: { type: "string" }, paths: { type: "array", items: { type: "string" } } }, required: ["message"] },
      timeoutMs: 15_000,
      handler: async (args, ctx) => {
        const files = (args.paths as string[] | undefined) ?? [];
        for (const p of files) ctx.sandbox.resolveInside(p);
        await execFileAsync("git", files.length ? ["add", "--", ...files] : ["add", "-A"], { cwd: ctx.sandbox.rootRealPath });
        const { stdout } = await execFileAsync("git", ["commit", "-m", String(args.message)], { cwd: ctx.sandbox.rootRealPath });
        return { committed: true, output: stdout.trim() };
      },
    });

    this.register({
      name: "find_symbol",
      description: "Find indexed AST symbols matching a name.",
      inputSchema: z.object({ name: z.string().min(1) }),
      jsonSchema: { type: "object", properties: { name: { type: "string" } }, required: ["name"] },
      timeoutMs: 5_000,
      handler: async (args, ctx) => {
        ctx.contextEngine.indexWorkspace();
        return { symbols: ctx.contextEngine.findSymbol(String(args.name)) };
      },
    });

    this.register({
      name: "inspect_imports",
      description: "Inspect forward and reverse dependencies of a workspace file.",
      inputSchema: z.object({ path: z.string().min(1) }),
      jsonSchema: { type: "object", properties: { path: { type: "string" } }, required: ["path"] },
      timeoutMs: 5_000,
      handler: async (args, ctx) => {
        ctx.contextEngine.indexWorkspace();
        const normalized = path.posix.normalize(String(args.path).replace(/\\/g, "/")).replace(/^\/+/, "");
        return ctx.contextEngine.inspectImports(normalized);
      },
    });
  }
}
