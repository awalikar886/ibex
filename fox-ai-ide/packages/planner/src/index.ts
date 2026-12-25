import type { AgentRole, ProviderId, TaskPlan, TaskStep } from "@fox/shared-types";
import type { ModelRouter } from "@fox/model-router";

export function classifyTaskAndComplexity(prompt: string): {
  taskType: string;
  complexityScore: number;
  agents: AgentRole[];
} {
  const lower = prompt.toLowerCase();
  const agents = new Set<AgentRole>(["planner"]);
  let taskType = "feature_implementation";
  let score = 0.35;

  if (/\b(fix|bug|error|debug|fail|broken)\b/.test(lower)) {
    taskType = "bug_fixing";
    agents.add("debugging");
    agents.add("coding");
    agents.add("testing");
  } else if (/\b(analy[sz]e|architect|audit|inspect|explain)\b/.test(lower)) {
    taskType = "architecture_analysis";
    agents.add("research");
    agents.add("architect");
    score -= 0.05;
  } else {
    agents.add("coding");
    agents.add("testing");
  }

  if (/\b(frontend|react|ui|component|monaco|tailwind)\b/.test(lower)) {
    agents.add("frontend");
    score += 0.15;
  }
  if (/\b(backend|api|endpoint|server|database|sql|drizzle)\b/.test(lower)) {
    agents.add("backend");
    score += 0.15;
  }
  if (/\b(security|auth|permission|secret|token)\b/.test(lower)) {
    agents.add("security");
    score += 0.15;
  }
  if (agents.has("coding")) agents.add("code_review");

  return {
    taskType,
    complexityScore: Math.max(0.1, Math.min(1, score)),
    agents: Array.from(agents),
  };
}

export function getReadySteps(steps: TaskStep[]): TaskStep[] {
  const byId = new Map(steps.map((s) => [s.id, s]));
  return steps.filter((s) => {
    if (s.status !== "pending") return false;
    return s.dependencies.every((depId) => byId.get(depId)?.status === "done");
  });
}

export function validateStepDag(steps: TaskStep[]): void {
  const byId = new Map(steps.map((s) => [s.id, s]));
  const indegree = new Map<string, number>();
  const adj = new Map<string, string[]>();
  for (const s of steps) {
    indegree.set(s.id, 0);
    adj.set(s.id, []);
  }
  for (const s of steps) {
    for (const d of s.dependencies) {
      if (d === s.id) throw new Error(`Self-dependency in step ${s.id}`);
      if (byId.has(d)) {
        adj.get(d)!.push(s.id);
        indegree.set(s.id, (indegree.get(s.id) ?? 0) + 1);
      }
    }
  }
  const q: string[] = [];
  for (const [id, deg] of indegree.entries()) {
    if (deg === 0) q.push(id);
  }
  let visited = 0;
  while (q.length > 0) {
    const cur = q.shift()!;
    visited += 1;
    for (const nxt of adj.get(cur) ?? []) {
      const nextDeg = (indegree.get(nxt) ?? 1) - 1;
      indegree.set(nxt, nextDeg);
      if (nextDeg === 0) q.push(nxt);
    }
  }
  if (visited !== steps.length) {
    throw new Error("Task step dependency graph contains a cycle.");
  }
}

export function replanFailedStep(
  steps: TaskStep[],
  failedStepId: string,
  error: string,
  maxRetries = 2,
): TaskStep[] {
  const next = steps.map((s) => ({ ...s }));
  const target = next.find((s) => s.id === failedStepId);
  if (!target) return next;
  if (target.retryCount >= maxRetries) return next;

  target.status = "pending";
  target.retryCount += 1;
  target.assignedAgent = "debugging";
  target.description = `${target.description}\nRepair previous error: ${error.slice(0, 300)}`;
  // Completed upstream steps stay `done`; dependent downstream steps remain `pending`.
  return next;
}

export async function generateTaskPlan(params: {
  taskId: string;
  prompt: string;
  contextFiles: string[];
  router?: ModelRouter;
  getApiKey?: (providerId: ProviderId) => Promise<string | null> | string | null;
  enabledProviders?: Set<ProviderId>;
}): Promise<TaskPlan> {
  const { taskType, complexityScore, agents } = classifyTaskAndComplexity(params.prompt);

  if (params.router && params.getApiKey && params.enabledProviders && params.enabledProviders.size > 0) {
    try {
      const res = await params.router.routeAndComplete({
        requirements: { taskType: "reasoning", needsStructuredOutput: true },
        messages: [
          {
            role: "system",
            content:
              'Return JSON plan: {"objective":"...","risks":[],"verificationCriteria":[],"steps":[{"id":"s1","title":"...","description":"...","dependencies":[],"assignedAgent":"coding","requiredTools":["read_file","edit_file"],"targetFiles":[],"expectedOutput":"...","verificationCriteria":[]}]}',
          },
          {
            role: "user",
            content: JSON.stringify({ prompt: params.prompt, relevantFiles: params.contextFiles }),
          },
        ],
        getApiKey: params.getApiKey,
        enabledProviders: params.enabledProviders,
      });
      const s = res.content.indexOf("{");
      const e = res.content.lastIndexOf("}");
      if (s !== -1 && e > s) {
        const raw = JSON.parse(res.content.slice(s, e + 1)) as {
          objective?: string;
          risks?: string[];
          verificationCriteria?: string[];
          steps?: Partial<TaskStep>[];
        };
        if (Array.isArray(raw.steps) && raw.steps.length > 0) {
          const steps: TaskStep[] = raw.steps.map((st, idx) => ({
            id: st.id || `step-${idx + 1}`,
            taskId: params.taskId,
            title: st.title || `Step ${idx + 1}`,
            description: st.description || params.prompt,
            status: "pending",
            dependencies: Array.isArray(st.dependencies) ? st.dependencies : [],
            assignedAgent: st.assignedAgent ?? "coding",
            requiredTools: Array.isArray(st.requiredTools) ? st.requiredTools : ["read_file"],
            targetFiles: Array.isArray(st.targetFiles) ? st.targetFiles : [],
            expectedOutput: st.expectedOutput || "Verified update",
            verificationCriteria: Array.isArray(st.verificationCriteria) ? st.verificationCriteria : [],
            retryCount: 0,
          }));
          validateStepDag(steps);
          return {
            objective: raw.objective || params.prompt,
            taskType,
            complexityScore,
            filesLikelyModified: Array.from(new Set(steps.flatMap((x) => x.targetFiles))).concat(
              params.contextFiles.slice(0, 5),
            ),
            risks: raw.risks ?? [],
            verificationCriteria: raw.verificationCriteria ?? ["Checks and tests pass"],
            steps,
          };
        }
      }
    } catch {
      // Fall back to deterministic project-specific plan
    }
  }

  const steps: TaskStep[] = [
    {
      id: "step-1",
      taskId: params.taskId,
      title: "Inspect relevant workspace files & dependencies",
      description: `Analyze files: ${params.contextFiles.slice(0, 5).join(", ") || "workspace root"}`,
      status: "pending",
      dependencies: [],
      assignedAgent: agents.includes("research") ? "research" : "architect",
      requiredTools: ["list_files", "read_file", "find_symbol"],
      targetFiles: params.contextFiles.slice(0, 5),
      expectedOutput: "Verified context understanding",
      verificationCriteria: ["Target symbols and entrypoints located"],
      retryCount: 0,
    },
    {
      id: "step-2",
      taskId: params.taskId,
      title: "Implement requested changes cleanly",
      description: params.prompt,
      status: "pending",
      dependencies: ["step-1"],
      assignedAgent: agents.includes("debugging") ? "debugging" : "coding",
      requiredTools: ["read_file", "edit_file", "write_file"],
      targetFiles: params.contextFiles.slice(0, 4),
      expectedOutput: "Minimal targeted edits applied",
      verificationCriteria: ["Syntax and typecheck pass"],
      retryCount: 0,
    },
    {
      id: "step-3",
      taskId: params.taskId,
      title: "Verify diff, checks, and tests",
      description: "Run type checks, tests, and inspect Git diff against requirements.",
      status: "pending",
      dependencies: ["step-2"],
      assignedAgent: "testing",
      requiredTools: ["git_diff", "execute_command"],
      targetFiles: [],
      expectedOutput: "Passing verification evidence",
      verificationCriteria: ["All checks passed without regressions"],
      retryCount: 0,
    },
  ];
  validateStepDag(steps);
  return {
    objective: params.prompt,
    taskType,
    complexityScore,
    filesLikelyModified: params.contextFiles.slice(0, 5),
    risks: [],
    verificationCriteria: ["File syntax valid", "Automated tests pass"],
    steps,
  };
}
