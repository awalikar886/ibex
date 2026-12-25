import { z } from "zod";
export { z };

export const TASK_STATES = [
  "QUEUED",
  "UNDERSTANDING",
  "PLANNING",
  "AWAITING_APPROVAL",
  "EXECUTING",
  "OBSERVING",
  "VERIFYING",
  "COMPLETED",
  "PAUSED",
  "REPAIRING",
  "FAILED",
  "CANCELLED",
] as const;

export const TaskStateSchema = z.enum(TASK_STATES);
export type TaskState = z.infer<typeof TaskStateSchema>;

export const LEGAL_TASK_TRANSITIONS: Record<TaskState, readonly TaskState[]> = {
  QUEUED: ["UNDERSTANDING", "PAUSED", "CANCELLED", "FAILED"],
  UNDERSTANDING: ["PLANNING", "PAUSED", "CANCELLED", "FAILED"],
  PLANNING: ["AWAITING_APPROVAL", "EXECUTING", "PAUSED", "CANCELLED", "FAILED"],
  AWAITING_APPROVAL: ["EXECUTING", "PLANNING", "PAUSED", "CANCELLED", "FAILED"],
  EXECUTING: ["OBSERVING", "AWAITING_APPROVAL", "VERIFYING", "PAUSED", "CANCELLED", "FAILED"],
  OBSERVING: ["EXECUTING", "PLANNING", "VERIFYING", "REPAIRING", "PAUSED", "CANCELLED", "FAILED"],
  VERIFYING: ["COMPLETED", "REPAIRING", "FAILED", "PAUSED", "CANCELLED"],
  REPAIRING: ["EXECUTING", "VERIFYING", "FAILED", "PAUSED", "CANCELLED"],
  PAUSED: ["UNDERSTANDING", "PLANNING", "EXECUTING", "VERIFYING", "CANCELLED", "FAILED"],
  FAILED: ["PLANNING", "EXECUTING", "REPAIRING", "CANCELLED"],
  COMPLETED: [],
  CANCELLED: [],
};

export const RISK_LEVELS = ["SAFE", "MODERATE", "HIGH", "CRITICAL"] as const;
export const RiskLevelSchema = z.enum(RISK_LEVELS);
export type RiskLevel = z.infer<typeof RiskLevelSchema>;

export const PROVIDER_IDS = ["groq", "gemini", "nvidia_nim", "openrouter", "ollama"] as const;
export const ProviderIdSchema = z.enum(PROVIDER_IDS);
export type ProviderId = z.infer<typeof ProviderIdSchema>;

export const AGENT_ROLES = [
  "research",
  "architect",
  "planner",
  "frontend",
  "backend",
  "database",
  "coding",
  "debugging",
  "testing",
  "security",
  "code_review",
] as const;
export const AgentRoleSchema = z.enum(AGENT_ROLES);
export type AgentRole = z.infer<typeof AgentRoleSchema>;

export const WorkspaceSchema = z.object({
  id: z.string(),
  name: z.string().min(1).max(160),
  rootPath: z.string().min(1),
  gitBranch: z.string().nullable().optional(),
  profileJson: z.record(z.unknown()).default({}),
  createdAt: z.string(),
  updatedAt: z.string(),
});
export type WorkspaceRecord = z.infer<typeof WorkspaceSchema>;

export const TaskStepSchema = z.object({
  id: z.string(),
  taskId: z.string(),
  title: z.string(),
  description: z.string(),
  status: z.enum(["pending", "in_progress", "done", "failed", "skipped"]),
  dependencies: z.array(z.string()).default([]),
  assignedAgent: AgentRoleSchema.default("coding"),
  requiredTools: z.array(z.string()).default([]),
  targetFiles: z.array(z.string()).default([]),
  expectedOutput: z.string().default(""),
  verificationCriteria: z.array(z.string()).default([]),
  retryCount: z.number().int().nonnegative().default(0),
});
export type TaskStep = z.infer<typeof TaskStepSchema>;

export const TaskPlanSchema = z.object({
  objective: z.string(),
  taskType: z.string(),
  complexityScore: z.number().min(0).max(1),
  filesLikelyModified: z.array(z.string()).default([]),
  risks: z.array(z.string()).default([]),
  verificationCriteria: z.array(z.string()).default([]),
  steps: z.array(TaskStepSchema),
});
export type TaskPlan = z.infer<typeof TaskPlanSchema>;

export const ModelCapabilitiesSchema = z.object({
  coding: z.boolean().default(true),
  reasoning: z.boolean().default(true),
  vision: z.boolean().default(false),
  toolCalling: z.boolean().default(true),
  structuredOutput: z.boolean().default(true),
  streaming: z.boolean().default(true),
});

export const ModelSpecSchema = z.object({
  id: z.string(),
  providerId: ProviderIdSchema,
  upstreamModel: z.string(),
  displayName: z.string(),
  contextWindow: z.number().int().positive(),
  qualityScore: z.number().min(0).max(1),
  inputCostPerMillion: z.number().nonnegative().default(0),
  outputCostPerMillion: z.number().nonnegative().default(0),
  capabilities: ModelCapabilitiesSchema,
});
export type ModelSpec = z.infer<typeof ModelSpecSchema>;

export const ApprovalDecisionSchema = z.object({
  approvalId: z.string(),
  decision: z.enum(["approved", "rejected", "cancelled"]),
  alwaysAllowWorkspace: z.boolean().default(false),
  note: z.string().max(1000).optional(),
});
export type ApprovalDecision = z.infer<typeof ApprovalDecisionSchema>;

// Electron IPC channel contracts
export const IpcOpenWorkspaceSchema = z.object({
  rootPath: z.string().min(1),
  name: z.string().min(1).max(160).optional(),
});

export const IpcReadFileSchema = z.object({
  workspaceId: z.string().min(1),
  relativePath: z.string().min(1),
});

export const IpcWriteFileSchema = z.object({
  workspaceId: z.string().min(1),
  relativePath: z.string().min(1),
  content: z.string(),
});

export function redactSecrets(input: string): string {
  return input
    .replace(/\b(sk-[A-Za-z0-9_-]{14,}|nvapi-[A-Za-z0-9_-]{14,}|gsk_[A-Za-z0-9_-]{14,}|AIza[0-9A-Za-z_-]{20,})\b/g, "[REDACTED_API_KEY]")
    .replace(/(Bearer\s+)[A-Za-z0-9._-]{14,}/gi, "$1[REDACTED_TOKEN]")
    .replace(/((?:API_KEY|SECRET|PASSWORD|TOKEN|PRIVATE_KEY)\s*[=:]\s*)["']?[^\s"']{6,}["']?/gi, "$1[REDACTED]");
}
