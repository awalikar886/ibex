import crypto from "node:crypto";
import type { ProjectContextEngine } from "@fox/context-engine";
import {
  checkpoints,
  eq,
  type FoxDatabase,
  taskEvents,
  tasks,
  taskSteps,
  toolCalls,
} from "@fox/database";
import type { ModelRouter } from "@fox/model-router";
import { generateTaskPlan, getReadySteps, replanFailedStep } from "@fox/planner";
import type { ChatMessage } from "@fox/provider-adapters";
import {
  type AgentRole,
  LEGAL_TASK_TRANSITIONS,
  type ProviderId,
  type TaskState,
  type TaskStep,
} from "@fox/shared-types";
import type { ToolRuntime } from "@fox/tool-runtime";
import { diagnoseVerificationFailure, verifyWorkspaceChanges } from "@fox/verification-engine";
import type { WorkspaceSandbox } from "@fox/workspace-engine";

export const AGENT_PROFILES: Record<AgentRole, { description: string; systemInstruction: string }> = {
  research: { description: "Researches project files, symbols, and APIs", systemInstruction: "Inspect files and symbols factually." },
  architect: { description: "Designs system structure and dependencies", systemInstruction: "Preserve modularity and avoid cycles." },
  planner: { description: "Decomposes tasks into dependency-aware DAGs", systemInstruction: "Create concise project-specific DAG plans." },
  frontend: { description: "Builds React/TypeScript/Monaco UI", systemInstruction: "Write accessible, typed React components." },
  backend: { description: "Builds Node/TypeScript services and APIs", systemInstruction: "Use Zod validation and explicit error handling." },
  database: { description: "Manages SQLite Drizzle schema and migrations", systemInstruction: "Ensure foreign keys, indexes, and safety." },
  coding: { description: "Implements features with minimal targeted patches", systemInstruction: "Read files first, edit minimally." },
  debugging: { description: "Diagnoses errors and applies targeted fixes", systemInstruction: "Analyze root cause before changing code." },
  testing: { description: "Runs checks, unit tests, and verification", systemInstruction: "Verify all acceptance criteria with real tests." },
  security: { description: "Audits permissions, paths, and secret hygiene", systemInstruction: "Never allow path escapes or exposed secrets." },
  code_review: { description: "Reviews diffs for regressions and quality", systemInstruction: "Check correctness and edge cases." },
};

export interface OrchestratorControl {
  paused: boolean;
  cancelled: boolean;
  onResumeWaiters: (() => void)[];
}

export class FoxAgentOrchestrator {
  private readonly controls = new Map<string, OrchestratorControl>();
  private readonly maxRepairAttempts = 3;

  constructor(
    private readonly db: FoxDatabase,
    private readonly router: ModelRouter,
    private readonly toolRuntime: ToolRuntime,
  ) {}

  private getControl(taskId: string): OrchestratorControl {
    let ctrl = this.controls.get(taskId);
    if (!ctrl) {
      ctrl = { paused: false, cancelled: false, onResumeWaiters: [] };
      this.controls.set(taskId, ctrl);
    }
    return ctrl;
  }

  public async pause(taskId: string): Promise<void> {
    this.getControl(taskId).paused = true;
    await this.transitionState(taskId, "PAUSED", { reason: "Paused by user" });
  }

  public async resume(taskId: string): Promise<void> {
    const ctrl = this.getControl(taskId);
    ctrl.paused = false;
    while (ctrl.onResumeWaiters.length > 0) ctrl.onResumeWaiters.shift()?.();
    await this.transitionState(taskId, "EXECUTING", { reason: "Resumed by user" });
  }

  public async cancel(taskId: string): Promise<void> {
    const ctrl = this.getControl(taskId);
    ctrl.cancelled = true;
    ctrl.paused = false;
    while (ctrl.onResumeWaiters.length > 0) ctrl.onResumeWaiters.shift()?.();
    await this.transitionState(taskId, "CANCELLED", { reason: "Cancelled by user" });
  }

  private async checkControl(taskId: string): Promise<void> {
    const ctrl = this.getControl(taskId);
    if (ctrl.cancelled) throw new Error("TASK_CANCELLED");
    if (ctrl.paused) {
      await new Promise<void>((resolve) => {
        ctrl.onResumeWaiters.push(resolve);
      });
      if (ctrl.cancelled) throw new Error("TASK_CANCELLED");
    }
  }

  public async transitionState(taskId: string, target: TaskState, payload: Record<string, unknown> = {}): Promise<void> {
    const row = await this.db.query.tasks.findFirst({ where: eq(tasks.id, taskId) });
    if (!row) throw new Error(`Task not found: ${taskId}`);
    const current = row.state as TaskState;
    if (current !== target && !LEGAL_TASK_TRANSITIONS[current].includes(target)) {
      throw new Error(`Illegal state transition: ${current} -> ${target}`);
    }
    const now = new Date().toISOString();
    await this.db
      .update(tasks)
      .set({
        state: target,
        updatedAt: now,
        completedAt: target === "COMPLETED" || target === "FAILED" || target === "CANCELLED" ? now : null,
      })
      .where(eq(tasks.id, taskId));
    await this.db.insert(taskEvents).values({
      taskId,
      eventType: "state_change",
      state: target,
      payloadJson: JSON.stringify(payload),
      createdAt: now,
    });
  }

  private async saveCheckpoint(taskId: string, state: TaskState, steps: TaskStep[], changedFiles: string[]): Promise<void> {
    const existing = await this.db.select().from(checkpoints).where(eq(checkpoints.taskId, taskId));
    const version = existing.length + 1;
    await this.db.insert(checkpoints).values({
      id: crypto.randomUUID(),
      taskId,
      version,
      state,
      snapshotJson: JSON.stringify({ steps, changedFiles }),
      createdAt: new Date().toISOString(),
    });
  }

  public async runTask(params: {
    taskId?: string;
    workspaceId: string;
    prompt: string;
    sandbox: WorkspaceSandbox;
    contextEngine: ProjectContextEngine;
    getApiKey: (providerId: ProviderId) => Promise<string | null> | string | null;
    enabledProviders: Set<ProviderId>;
    testCommand?: string;
  }): Promise<{ taskId: string; state: TaskState; changedFiles: string[]; summary: string }> {
    const now = new Date().toISOString();
    const taskId = params.taskId ?? crypto.randomUUID();
    const existingTask = await this.db.query.tasks.findFirst({ where: eq(tasks.id, taskId) });

    if (!existingTask) {
      await this.db.insert(tasks).values({
        id: taskId,
        workspaceId: params.workspaceId,
        title: params.prompt.slice(0, 120),
        prompt: params.prompt,
        state: "QUEUED",
        complexityScore: 0.3,
        planJson: "{}",
        createdAt: now,
        updatedAt: now,
      });
    }

    const changedFiles = new Set<string>();
    let steps: TaskStep[] = [];

    try {
      await this.checkControl(taskId);
      await this.transitionState(taskId, "UNDERSTANDING");
      params.contextEngine.indexWorkspace();
      const ctx = params.contextEngine.retrieveContext(params.prompt, { tokenBudget: 5000, topK: 8 });

      await this.checkControl(taskId);
      await this.transitionState(taskId, "PLANNING", { includedFiles: ctx.includedFiles });
      const plan = await generateTaskPlan({
        taskId,
        prompt: params.prompt,
        contextFiles: ctx.includedFiles,
        router: this.router,
        getApiKey: params.getApiKey,
        enabledProviders: params.enabledProviders,
      });
      steps = plan.steps;

      await this.db.update(tasks).set({ planJson: JSON.stringify(plan), complexityScore: plan.complexityScore }).where(eq(tasks.id, taskId));
      for (let i = 0; i < steps.length; i++) {
        await this.db.insert(taskSteps).values({
          id: `${taskId}:${steps[i].id}`,
          taskId,
          stepOrder: i + 1,
          title: steps[i].title,
          description: steps[i].description,
          status: "pending",
          dependenciesJson: JSON.stringify(steps[i].dependencies),
          assignedAgent: steps[i].assignedAgent,
          requiredToolsJson: JSON.stringify(steps[i].requiredTools),
          targetFilesJson: JSON.stringify(steps[i].targetFiles),
          verificationJson: JSON.stringify(steps[i].verificationCriteria),
          createdAt: now,
          updatedAt: now,
        });
      }

      await this.transitionState(taskId, "EXECUTING");
      await this.saveCheckpoint(taskId, "EXECUTING", steps, []);

      while (steps.some((s) => s.status === "pending")) {
        await this.checkControl(taskId);
        const batch = getReadySteps(steps);
        if (batch.length === 0) break;

        for (const step of batch) {
          step.status = "in_progress";
          try {
            const roleProfile = AGENT_PROFILES[step.assignedAgent] ?? AGENT_PROFILES.coding;
            const messages: ChatMessage[] = [
              { role: "system", content: `${roleProfile.systemInstruction} Use provided tools for real edits.` },
              {
                role: "user",
                content: JSON.stringify({ step, retrievedHits: ctx.hits.slice(0, 4) }),
              },
            ];

            for (let turn = 0; turn < 6; turn++) {
              await this.checkControl(taskId);
              const resp = await this.router.routeAndComplete({
                requirements: { taskType: "coding", needsTools: true },
                messages,
                tools: this.toolRuntime.listSchemas(),
                getApiKey: params.getApiKey,
                enabledProviders: params.enabledProviders,
              });
              if (resp.toolCalls.length === 0) break;
              messages.push({ role: "assistant", content: resp.content, toolCalls: resp.toolCalls });
              for (const tc of resp.toolCalls) {
                const execRes = await this.toolRuntime.execute(tc.name, tc.arguments, {
                  workspaceId: params.workspaceId,
                  sandbox: params.sandbox,
                  contextEngine: params.contextEngine,
                });
                await this.db.insert(toolCalls).values({
                  id: crypto.randomUUID(),
                  taskId,
                  toolName: tc.name,
                  riskLevel: execRes.riskLevel,
                  argumentsJson: JSON.stringify(tc.arguments),
                  resultJson: JSON.stringify(execRes.result ?? { error: execRes.error }),
                  status: execRes.ok ? "completed" : "failed",
                  durationMs: execRes.durationMs,
                  createdAt: new Date().toISOString(),
                });
                if (execRes.ok && (tc.name === "write_file" || tc.name === "edit_file")) {
                  const p = String(tc.arguments.path ?? "");
                  if (p) changedFiles.add(p);
                }
                messages.push({
                  role: "tool",
                  toolCallId: tc.id,
                  name: tc.name,
                  content: JSON.stringify(execRes),
                });
              }
            }
            step.status = "done";
          } catch (err) {
            if (String(err).includes("TASK_CANCELLED")) throw err;
            step.status = "failed";
            steps = replanFailedStep(steps, step.id, err instanceof Error ? err.message : String(err));
          }
          await this.saveCheckpoint(taskId, "EXECUTING", steps, Array.from(changedFiles));
        }
      }

      const runVerification = () =>
        verifyWorkspaceChanges({
          sandbox: params.sandbox,
          changedFiles: Array.from(changedFiles),
          testCommand: params.testCommand,
          runCommand: params.testCommand
            ? async (cmd) => {
                const r = await this.toolRuntime.execute(
                  "execute_command",
                  { command: cmd },
                  {
                    workspaceId: params.workspaceId,
                    sandbox: params.sandbox,
                    contextEngine: params.contextEngine,
                    alwaysAllow: new Set(["execute_command"]),
                  },
                );
                return (
                  (r.result as { exitCode: number; stdout: string; stderr: string }) ?? {
                    exitCode: 1,
                    stdout: "",
                    stderr: r.error ?? "failed",
                  }
                );
              }
            : undefined,
        });

      await this.transitionState(taskId, "VERIFYING");
      let report = await runVerification();

      let repairAttempt = 0;
      while (!report.passed && repairAttempt < this.maxRepairAttempts) {
        await this.checkControl(taskId);
        repairAttempt += 1;
        await this.transitionState(taskId, "REPAIRING", { attempt: repairAttempt, failures: report.failures });
        const diag = diagnoseVerificationFailure(report);
        const fixResp = await this.router.routeAndComplete({
          requirements: { taskType: "coding", needsTools: true },
          messages: [
            { role: "system", content: AGENT_PROFILES.debugging.systemInstruction },
            { role: "user", content: JSON.stringify({ diag, failures: report.failures }) },
          ],
          tools: this.toolRuntime.listSchemas(),
          getApiKey: params.getApiKey,
          enabledProviders: params.enabledProviders,
        });
        for (const tc of fixResp.toolCalls) {
          const r = await this.toolRuntime.execute(tc.name, tc.arguments, {
            workspaceId: params.workspaceId,
            sandbox: params.sandbox,
            contextEngine: params.contextEngine,
          });
          if (r.ok && (tc.name === "write_file" || tc.name === "edit_file")) {
            const p = String(tc.arguments.path ?? "");
            if (p) changedFiles.add(p);
          }
        }
        await this.transitionState(taskId, "VERIFYING");
        report = await runVerification();
      }

      const finalState: TaskState = report.passed ? "COMPLETED" : "FAILED";
      const summary = `Task ${finalState}: modified ${changedFiles.size} file(s); verification passed=${report.passed}.`;
      await this.transitionState(taskId, finalState, { summary });
      await this.db.update(tasks).set({ summary }).where(eq(tasks.id, taskId));
      await this.saveCheckpoint(taskId, finalState, steps, Array.from(changedFiles));

      return { taskId, state: finalState, changedFiles: Array.from(changedFiles), summary };
    } catch (err) {
      const cancelled = String(err).includes("TASK_CANCELLED");
      const targetState: TaskState = cancelled ? "CANCELLED" : "FAILED";
      const curRow = await this.db.query.tasks.findFirst({ where: eq(tasks.id, taskId) });
      if (curRow && curRow.state !== targetState && LEGAL_TASK_TRANSITIONS[curRow.state as TaskState].includes(targetState)) {
        await this.transitionState(taskId, targetState, { error: String(err) });
      }
      return { taskId, state: targetState, changedFiles: Array.from(changedFiles), summary: String(err) };
    } finally {
      this.controls.delete(taskId);
    }
  }
}
