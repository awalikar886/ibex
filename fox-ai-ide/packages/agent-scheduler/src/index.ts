import { execFile } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { promisify } from "node:util";
import { getReadySteps, validateStepDag } from "@fox/planner";
import type { TaskStep } from "@fox/shared-types";

const execFileAsync = promisify(execFile);

export function detectFileConflicts(steps: TaskStep[]): { hasConflict: boolean; overlappingFiles: string[] } {
  const counts = new Map<string, number>();
  for (const s of steps) {
    for (const f of s.targetFiles) {
      counts.set(f, (counts.get(f) ?? 0) + 1);
    }
  }
  const overlappingFiles = Array.from(counts.entries())
    .filter(([, count]) => count > 1)
    .map(([f]) => f);
  return { hasConflict: overlappingFiles.length > 0, overlappingFiles };
}

export function selectConflictFreeBatch(steps: TaskStep[], maxConcurrency = 3): TaskStep[] {
  const ready = getReadySteps(steps);
  const lockedFiles = new Set<string>(
    steps.filter((s) => s.status === "in_progress").flatMap((s) => s.targetFiles),
  );
  const batch: TaskStep[] = [];
  for (const step of ready) {
    if (batch.length >= maxConcurrency) break;
    const conflict = step.targetFiles.some((f) => lockedFiles.has(f));
    if (conflict) continue;
    batch.push(step);
    for (const f of step.targetFiles) lockedFiles.add(f);
  }
  return batch;
}

export async function runDagParallel(
  steps: TaskStep[],
  executor: (step: TaskStep) => Promise<void>,
  options?: { maxConcurrency?: number; onProgress?: (steps: TaskStep[]) => void },
): Promise<TaskStep[]> {
  validateStepDag(steps);
  const maxConcurrency = options?.maxConcurrency ?? 3;

  while (steps.some((s) => s.status === "pending")) {
    const byId = new Map(steps.map((s) => [s.id, s]));
    for (const s of steps) {
      if (
        s.status === "pending" &&
        s.dependencies.some((d) => ["failed", "skipped"].includes(byId.get(d)?.status ?? ""))
      ) {
        s.status = "skipped";
      }
    }

    const batch = selectConflictFreeBatch(steps, maxConcurrency);
    if (batch.length === 0) break;

    for (const s of batch) s.status = "in_progress";
    options?.onProgress?.(steps);

    await Promise.all(
      batch.map(async (s) => {
        try {
          await executor(s);
          s.status = "done";
        } catch {
          s.status = "failed";
        }
      }),
    );
    options?.onProgress?.(steps);
  }
  return steps;
}

export class GitWorktreeManager {
  constructor(private readonly repoRoot: string) {}

  public async createIsolatedWorktree(taskSlug: string): Promise<{ worktreePath: string; branch: string }> {
    const safeSlug = taskSlug.replace(/[^A-Za-z0-9_-]/g, "-").slice(0, 40);
    const branch = `fox/${safeSlug}-${Date.now()}`;
    const wtDir = path.join(this.repoRoot, ".fox-worktrees", safeSlug);
    fs.mkdirSync(path.dirname(wtDir), { recursive: true });
    await execFileAsync("git", ["worktree", "add", "-b", branch, wtDir], { cwd: this.repoRoot });
    return { worktreePath: wtDir, branch };
  }

  public async removeWorktree(worktreePath: string, branch?: string): Promise<void> {
    await execFileAsync("git", ["worktree", "remove", "--force", worktreePath], { cwd: this.repoRoot }).catch(() => {});
    if (branch) {
      await execFileAsync("git", ["branch", "-D", branch], { cwd: this.repoRoot }).catch(() => {});
    }
  }
}
