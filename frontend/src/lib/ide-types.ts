export interface LocalAgentInfo {
  id: string;
  name: string;
  token_prefix: string;
  authorized_folders: string[];
  status: string;
  hostname?: string | null;
  os_info?: string | null;
  last_seen_at?: string | null;
  revoked_at?: string | null;
  created_at: string;
}

export interface IdeWorkspace {
  id: string;
  name: string;
  root_path: string;
  agent_id: string | null;
  agent_status: string;
  is_active: boolean;
  git_branch?: string | null;
  created_at: string;
  updated_at: string;
}

export interface ProviderInfo {
  provider_id: string;
  display_name: string;
  has_key: boolean;
  key_prefix?: string | null;
  base_url?: string | null;
  account_identifier?: string | null;
  is_enabled: boolean;
  verified_free_tier: boolean;
  status_message?: string | null;
  quota_metadata: {
    requests_today?: number;
    tokens_today?: number;
    daily_free_request_cap?: number | null;
    daily_free_neuron_cap?: number | null;
    free_tier_terms?: string;
    docs_url?: string;
    requires_api_key?: boolean;
    requires_account_id?: boolean;
    [key: string]: unknown;
  };
  last_checked_at?: string | null;
}

export interface FreeModelInfo {
  id: string;
  provider_id: string;
  display_name: string;
  capabilities: string[];
  context_window: number;
  input_cost_per_million: number;
  output_cost_per_million: number;
  free_tier_verified: boolean;
  rpm_limit?: number | null;
  daily_request_limit?: number | null;
  terms_note: string;
  available: boolean;
  unavailable_reason?: string | null;
}

export interface PlanStepItem {
  id: string;
  title: string;
  description: string;
  capability: string;
  agent_role?: string;
  depends_on?: string[];
  target_files?: string[];
  status: "pending" | "in_progress" | "done" | "failed" | "skipped";
}

export interface RunMessageItem {
  id: string;
  role: "user" | "hermes" | "system";
  content: string;
  model_used?: string | null;
  provider_used?: string | null;
  created_at: string;
}

export interface ToolActivityItem {
  id: string;
  step_id?: string | null;
  tool_name: string;
  arguments_json?: Record<string, unknown>;
  status: "pending" | "waiting_approval" | "running" | "completed" | "failed" | "rejected";
  output_json?: Record<string, unknown> | null;
  error_message?: string | null;
  duration_ms?: number | null;
  created_at?: string;
}

export interface ApprovalItem {
  id: string;
  run_id: string;
  action_type: string;
  title: string;
  description: string;
  risk_level: "low" | "medium" | "high";
  payload_json: Record<string, unknown>;
  status: "pending" | "approved" | "rejected" | "expired";
  decision_note?: string | null;
  created_at: string;
  decided_at?: string | null;
}

export interface AgentRunInfo {
  id: string;
  workspace_id: string;
  prompt: string;
  status: string;
  state_machine_state?: string;
  current_phase?: string | null;
  checkpoint_version?: number;
  routing_mode: "auto" | "manual";
  approval_policy?: "default" | "confirm_all";
  selected_model_id?: string | null;
  active_model_id?: string | null;
  active_provider_id?: string | null;
  plan_json: PlanStepItem[];
  summary?: string | null;
  error_message?: string | null;
  iterations_used: number;
  max_iterations: number;
  created_at: string;
  updated_at: string;
  completed_at?: string | null;
}

export interface StagedPatchItem {
  path: string;
  action: string;
  diff: string;
  additions: number;
  deletions: number;
  description: string;
  risk_level: "low" | "medium" | "high";
  syntax_valid: boolean;
  validation_error?: string | null;
  status: "pending" | "approved" | "rejected" | "applied" | "rolled_back";
}

export interface StagedPatchSetInfo {
  id: string;
  run_id?: string | null;
  workspace_id: string;
  title: string;
  description: string;
  status: string;
  risk_level: string;
  items: StagedPatchItem[];
  has_rollback: boolean;
  created_at: string;
  updated_at: string;
}

export interface OnboardingOverviewInfo {
  workspace_id: string;
  fingerprint: string;
  overview: {
    file_count: number;
    total_lines: number;
    frameworks: string[];
    languages: Record<string, { files: number; lines: number }>;
    api_endpoints: { method: string; path: string; file: string; framework: string }[];
    database_schemas: { name: string; orm: string; file: string }[];
    auth_mechanisms: string[];
    test_frameworks: string[];
  };
  dependency_graph: {
    node_count: number;
    edge_count: number;
    circular_dependencies: string[][];
  };
}

export interface ArchitectureInfo {
  workspace_id: string;
  health_score: number;
  circular_dependencies: string[][];
  metrics: {
    files: number;
    lines: number;
    endpoints: number;
    models: number;
    dependency_edges: number;
    circular_dependency_count: number;
  };
  diagrams: Record<string, string>;
}

export interface MemoryItemInfo {
  id: string;
  tier: string;
  category: string;
  title: string;
  content: string;
  source_files: string[];
  stale: boolean;
  created_at: string;
}

export interface FileEntry {
  path: string;
  name: string;
  type: "file" | "dir";
  size?: number;
  depth: number;
}
