import { index, integer, real, sqliteTable, text, uniqueIndex } from "drizzle-orm/sqlite-core";

export const workspaces = sqliteTable(
  "workspaces",
  {
    id: text("id").primaryKey(),
    name: text("name").notNull(),
    rootPath: text("root_path").notNull().unique(),
    gitBranch: text("git_branch"),
    profileJson: text("profile_json").notNull().default("{}"),
    createdAt: text("created_at").notNull(),
    updatedAt: text("updated_at").notNull(),
  },
  (t) => [index("idx_workspaces_updated").on(t.updatedAt)],
);

export const tasks = sqliteTable(
  "tasks",
  {
    id: text("id").primaryKey(),
    workspaceId: text("workspace_id")
      .notNull()
      .references(() => workspaces.id, { onDelete: "cascade" }),
    title: text("title").notNull(),
    prompt: text("prompt").notNull(),
    state: text("state").notNull().default("QUEUED"),
    complexityScore: real("complexity_score").notNull().default(0.3),
    planJson: text("plan_json").notNull().default("{}"),
    summary: text("summary"),
    errorMessage: text("error_message"),
    createdAt: text("created_at").notNull(),
    updatedAt: text("updated_at").notNull(),
    completedAt: text("completed_at"),
  },
  (t) => [index("idx_tasks_workspace_state").on(t.workspaceId, t.state)],
);

export const taskSteps = sqliteTable(
  "task_steps",
  {
    id: text("id").primaryKey(),
    taskId: text("task_id")
      .notNull()
      .references(() => tasks.id, { onDelete: "cascade" }),
    stepOrder: integer("step_order").notNull(),
    title: text("title").notNull(),
    description: text("description").notNull(),
    status: text("status").notNull().default("pending"),
    dependenciesJson: text("dependencies_json").notNull().default("[]"),
    assignedAgent: text("assigned_agent").notNull().default("coding"),
    requiredToolsJson: text("required_tools_json").notNull().default("[]"),
    targetFilesJson: text("target_files_json").notNull().default("[]"),
    verificationJson: text("verification_json").notNull().default("[]"),
    retryCount: integer("retry_count").notNull().default(0),
    outputSummary: text("output_summary"),
    createdAt: text("created_at").notNull(),
    updatedAt: text("updated_at").notNull(),
  },
  (t) => [index("idx_task_steps_task").on(t.taskId, t.stepOrder)],
);

// Append-only event history
export const taskEvents = sqliteTable(
  "task_events",
  {
    id: integer("id").primaryKey({ autoIncrement: true }),
    taskId: text("task_id")
      .notNull()
      .references(() => tasks.id, { onDelete: "cascade" }),
    eventType: text("event_type").notNull(),
    state: text("state"),
    payloadJson: text("payload_json").notNull().default("{}"),
    createdAt: text("created_at").notNull(),
  },
  (t) => [index("idx_task_events_task").on(t.taskId, t.id)],
);

// Stores ONLY non-secret config + OS credential vault reference key (never plaintext API keys)
export const providers = sqliteTable("providers", {
  id: text("id").primaryKey(),
  displayName: text("display_name").notNull(),
  baseUrl: text("base_url").notNull(),
  credentialRef: text("credential_ref"),
  isEnabled: integer("is_enabled", { mode: "boolean" }).notNull().default(true),
  healthStatus: text("health_status").notNull().default("unknown"),
  lastError: text("last_error"),
  updatedAt: text("updated_at").notNull(),
});

export const modelConfigs = sqliteTable(
  "model_configs",
  {
    id: text("id").primaryKey(),
    providerId: text("provider_id")
      .notNull()
      .references(() => providers.id, { onDelete: "cascade" }),
    upstreamModel: text("upstream_model").notNull(),
    displayName: text("display_name").notNull(),
    contextWindow: integer("context_window").notNull().default(32768),
    qualityScore: real("quality_score").notNull().default(0.75),
    capabilitiesJson: text("capabilities_json").notNull().default("{}"),
    isPreferred: integer("is_preferred", { mode: "boolean" }).notNull().default(false),
    isEnabled: integer("is_enabled", { mode: "boolean" }).notNull().default(true),
    updatedAt: text("updated_at").notNull(),
  },
  (t) => [index("idx_model_configs_provider").on(t.providerId)],
);

export const conversations = sqliteTable(
  "conversations",
  {
    id: text("id").primaryKey(),
    workspaceId: text("workspace_id")
      .notNull()
      .references(() => workspaces.id, { onDelete: "cascade" }),
    taskId: text("task_id").references(() => tasks.id, { onDelete: "set null" }),
    title: text("title").notNull(),
    createdAt: text("created_at").notNull(),
    updatedAt: text("updated_at").notNull(),
  },
  (t) => [index("idx_conversations_ws").on(t.workspaceId)],
);

export const messages = sqliteTable(
  "messages",
  {
    id: text("id").primaryKey(),
    conversationId: text("conversation_id")
      .notNull()
      .references(() => conversations.id, { onDelete: "cascade" }),
    role: text("role").notNull(),
    content: text("content").notNull(),
    modelId: text("model_id"),
    createdAt: text("created_at").notNull(),
  },
  (t) => [index("idx_messages_conv").on(t.conversationId, t.createdAt)],
);

export const agentRuns = sqliteTable(
  "agent_runs",
  {
    id: text("id").primaryKey(),
    taskId: text("task_id")
      .notNull()
      .references(() => tasks.id, { onDelete: "cascade" }),
    agentRole: text("agent_role").notNull(),
    modelId: text("model_id"),
    status: text("status").notNull().default("running"),
    startedAt: text("started_at").notNull(),
    finishedAt: text("finished_at"),
    errorMessage: text("error_message"),
  },
  (t) => [index("idx_agent_runs_task").on(t.taskId)],
);

export const toolCalls = sqliteTable(
  "tool_calls",
  {
    id: text("id").primaryKey(),
    taskId: text("task_id")
      .notNull()
      .references(() => tasks.id, { onDelete: "cascade" }),
    agentRunId: text("agent_run_id").references(() => agentRuns.id, { onDelete: "set null" }),
    toolName: text("tool_name").notNull(),
    riskLevel: text("risk_level").notNull().default("SAFE"),
    argumentsJson: text("arguments_json").notNull().default("{}"),
    resultJson: text("result_json"),
    status: text("status").notNull().default("pending"),
    durationMs: integer("duration_ms"),
    createdAt: text("created_at").notNull(),
  },
  (t) => [index("idx_tool_calls_task").on(t.taskId, t.createdAt)],
);

export const approvals = sqliteTable(
  "approvals",
  {
    id: text("id").primaryKey(),
    workspaceId: text("workspace_id")
      .notNull()
      .references(() => workspaces.id, { onDelete: "cascade" }),
    taskId: text("task_id")
      .notNull()
      .references(() => tasks.id, { onDelete: "cascade" }),
    toolCallId: text("tool_call_id").references(() => toolCalls.id, { onDelete: "set null" }),
    actionTitle: text("action_title").notNull(),
    reason: text("reason").notNull(),
    riskLevel: text("risk_level").notNull(),
    payloadJson: text("payload_json").notNull().default("{}"),
    status: text("status").notNull().default("pending"),
    decisionNote: text("decision_note"),
    createdAt: text("created_at").notNull(),
    decidedAt: text("decided_at"),
  },
  (t) => [index("idx_approvals_task_status").on(t.taskId, t.status)],
);

export const memories = sqliteTable(
  "memories",
  {
    id: text("id").primaryKey(),
    workspaceId: text("workspace_id").references(() => workspaces.id, { onDelete: "cascade" }),
    memoryType: text("memory_type").notNull(), // project | task | decision | preference
    title: text("title").notNull(),
    content: text("content").notNull(),
    contentHash: text("content_hash").notNull(),
    version: integer("version").notNull().default(1),
    metadataJson: text("metadata_json").notNull().default("{}"),
    createdAt: text("created_at").notNull(),
    updatedAt: text("updated_at").notNull(),
  },
  (t) => [
    index("idx_memories_ws_type").on(t.workspaceId, t.memoryType),
    index("idx_memories_hash").on(t.contentHash),
  ],
);

export const modelUsage = sqliteTable(
  "model_usage",
  {
    id: text("id").primaryKey(),
    providerId: text("provider_id").notNull(),
    modelId: text("model_id").notNull(),
    windowDate: text("window_date").notNull(),
    requestsCount: integer("requests_count").notNull().default(0),
    promptTokens: integer("prompt_tokens").notNull().default(0),
    completionTokens: integer("completion_tokens").notNull().default(0),
    avgLatencyMs: real("avg_latency_ms").notNull().default(0),
    failureCount: integer("failure_count").notNull().default(0),
    updatedAt: text("updated_at").notNull(),
  },
  (t) => [uniqueIndex("uq_model_usage_daily").on(t.providerId, t.modelId, t.windowDate)],
);

export const projectIndex = sqliteTable(
  "project_index",
  {
    id: text("id").primaryKey(),
    workspaceId: text("workspace_id")
      .notNull()
      .references(() => workspaces.id, { onDelete: "cascade" }),
    filePath: text("file_path").notNull(),
    fileHash: text("file_hash").notNull(),
    language: text("language").notNull(),
    symbolsJson: text("symbols_json").notNull().default("[]"),
    importsJson: text("imports_json").notNull().default("[]"),
    vectorJson: text("vector_json").notNull().default("[]"),
    updatedAt: text("updated_at").notNull(),
  },
  (t) => [uniqueIndex("uq_project_index_file").on(t.workspaceId, t.filePath)],
);

export const agentSessions = sqliteTable(
  "agent_sessions",
  {
    id: text("id").primaryKey(),
    workspaceId: text("workspace_id")
      .notNull()
      .references(() => workspaces.id, { onDelete: "cascade" }),
    status: text("status").notNull().default("active"),
    activeTaskId: text("active_task_id"),
    metadataJson: text("metadata_json").notNull().default("{}"),
    createdAt: text("created_at").notNull(),
    updatedAt: text("updated_at").notNull(),
  },
  (t) => [index("idx_agent_sessions_ws").on(t.workspaceId)],
);

export const checkpoints = sqliteTable(
  "checkpoints",
  {
    id: text("id").primaryKey(),
    taskId: text("task_id")
      .notNull()
      .references(() => tasks.id, { onDelete: "cascade" }),
    version: integer("version").notNull(),
    state: text("state").notNull(),
    gitCommitRef: text("git_commit_ref"),
    snapshotJson: text("snapshot_json").notNull().default("{}"),
    createdAt: text("created_at").notNull(),
  },
  (t) => [uniqueIndex("uq_checkpoints_task_ver").on(t.taskId, t.version)],
);
