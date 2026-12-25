import { FoxAgentOrchestrator } from "@fox/agent-core";
import { ProjectContextEngine } from "@fox/context-engine";
import { createFoxDatabase, desc, eq, taskEvents, tasks, taskSteps, toolCalls } from "@fox/database";
import { MemoryEngine } from "@fox/memory-engine";
import { ModelRouter } from "@fox/model-router";
import type { ProviderId } from "@fox/shared-types";
import { ToolRuntime } from "@fox/tool-runtime";
import { WorkspaceSandbox } from "@fox/workspace-engine";

export class AgentRuntimeService {
  public readonly dbHandle: ReturnType<typeof createFoxDatabase>;
  public readonly router = new ModelRouter();
  public readonly toolRuntime = new ToolRuntime();
  public readonly orchestrator: FoxAgentOrchestrator;
  public readonly memory: MemoryEngine;

  constructor(dbPath: string) {
    this.dbHandle = createFoxDatabase(dbPath);
    this.orchestrator = new FoxAgentOrchestrator(this.dbHandle.db, this.router, this.toolRuntime);
    this.memory = new MemoryEngine(this.dbHandle.db);
  }

  public async listTasks(workspaceId: string) {
    return this.dbHandle.db
      .select()
      .from(tasks)
      .where(eq(tasks.workspaceId, workspaceId))
      .orderBy(desc(tasks.createdAt));
  }

  public async getTaskDetails(taskId: string) {
    const task = await this.dbHandle.db.query.tasks.findFirst({ where: eq(tasks.id, taskId) });
    const steps = await this.dbHandle.db.select().from(taskSteps).where(eq(taskSteps.taskId, taskId));
    const events = await this.dbHandle.db.select().from(taskEvents).where(eq(taskEvents.taskId, taskId));
    const tools = await this.dbHandle.db.select().from(toolCalls).where(eq(toolCalls.taskId, taskId));
    return { task, steps, events, tools };
  }

  public async executePrompt(params: {
    workspaceId: string;
    rootPath: string;
    prompt: string;
    getApiKey: (providerId: ProviderId) => Promise<string | null> | string | null;
    enabledProviders: Set<ProviderId>;
  }) {
    const sandbox = new WorkspaceSandbox(params.rootPath);
    const contextEngine = new ProjectContextEngine(sandbox);
    const outcome = await this.orchestrator.runTask({
      workspaceId: params.workspaceId,
      prompt: params.prompt,
      sandbox,
      contextEngine,
      getApiKey: params.getApiKey,
      enabledProviders: params.enabledProviders,
    });
    await this.memory.saveMemory({
      workspaceId: params.workspaceId,
      memoryType: "task",
      title: params.prompt.slice(0, 120),
      content: outcome.summary,
    });
    return outcome;
  }

  public close(): void {
    this.dbHandle.close();
  }
}
