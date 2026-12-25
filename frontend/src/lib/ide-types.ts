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
  workspace_id?: string | null;
  action_type: string;
  operation_hash?: string | null;
  title: string;
  description: string;
  risk_level: "low" | "medium" | "high";
  payload_json: Record<string, unknown>;
  status: "pending" | "approved" | "rejected" | "expired" | "cancelled";
  decision_note?: string | null;
  expires_at?: string | null;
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
  progress_percent?: number;
  current_step_title?: string | null;
  cancel_requested?: boolean;
  retry_count?: number;
  started_at?: string | null;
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
  memory_layer?: "working" | "episodic" | "semantic" | "procedural" | string;
  category: string;
  title: string;
  content: string;
  source_files: string[];
  stale: boolean;
  importance?: number;
  confidence?: number;
  verified_fact?: boolean;
  version?: number;
  provenance?: string;
  superseded_by?: string | null;
  created_at: string;
}

export interface FileEntry {
  path: string;
  name: string;
  type: "file" | "dir";
  size?: number;
  depth: number;
}

export interface EngineeringFinding {
  finding_id?: string;
  bottleneck_id?: string;
  risk_id?: string;
  category: string;
  severity: string;
  file_path?: string;
  manifest_file?: string;
  symbol?: string;
  line_start?: number;
  message?: string;
  detail?: string;
  recommendation?: string;
  evidence?: string;
}

export interface EngineeringOverviewInfo {
  workspace_id: string;
  architecture_advice: {
    health_score: number;
    summary: string;
    risks: EngineeringFinding[];
    circular_dependencies: string[][];
  };
  refactoring: {
    summary: string;
    findings: EngineeringFinding[];
  };
  performance: {
    summary: string;
    bottleneck_count: number;
    bottlenecks: EngineeringFinding[];
  };
  dependencies: {
    summary: string;
    finding_count: number;
    auto_upgrade_blocked: boolean;
    findings: EngineeringFinding[];
  };
  documentation: {
    stale_count: number;
    stale_references: {
      doc_file: string;
      line: number;
      referenced_token: string;
      message: string;
    }[];
  };
  git_intelligence: {
    is_git_repo: boolean;
    branch: string | null;
    changed_files: string[];
    explanation: string;
    suggested_commit_message: string;
    potentially_missing_tests: string[];
    risky_modifications: { file_path: string; reason: string }[];
  };
  test_gaps: {
    estimated_symbol_coverage_pct: number;
    existing_test_count: number;
    untested_symbols: { file_path: string; symbol_name: string; branch_count: number }[];
  };
}

export interface CollaborationWorkflowInfo {
  kind: string;
  title: string;
  description: string;
  roles: string[];
}

export interface CollaborationHistoryInfo {
  workspace_id: string;
  team_runs: {
    id: string;
    workflow_kind: string;
    goal: string;
    selected_roles: string[];
    critical_path: string[];
    status: string;
    created_at: string;
  }[];
  conflicts: {
    id: string;
    conflict_type: string;
    involved_agents: string[];
    affected_files: string[];
    description: string;
    resolved: boolean;
    chosen_proposal_id: string | null;
    chosen_agent_role: string | null;
    resolution_strategy: string;
    requires_approval: boolean;
    rationale: string;
    created_at: string;
  }[];
}

export interface ResearchTaskInfo {
  id: string;
  title: string;
  query: string;
  problem_category: string;
  status: string;
  selected_agents: string[];
  report_markdown: string;
  limitations: string[];
  created_at: string;
}

export interface PaperAnalysisInfo {
  source: {
    source_id: string;
    title: string;
    citation: string;
  };
  structured_summary: {
    research_problem: string;
    proposed_solution: string;
    core_algorithms: string[];
    datasets: string[];
    citations: string[];
    reproduction_feasibility_inferred: string;
  };
  claims: {
    claim_id: string;
    claim_text: string;
    claim_kind: "extracted_fact" | "inferred_hypothesis" | string;
    verified_grounded: boolean;
  }[];
}

export interface ReasoningBudgetInfo {
  complexity_tier: "simple" | "moderate" | "complex" | "critical" | string;
  max_tokens: number;
  max_model_calls: number;
  max_tool_calls: number;
  max_parallel_agents: number;
  max_time_seconds: number;
  verification_depth: string;
  max_fix_iterations: number;
}

export interface ReasoningEvidenceItemInfo {
  id: string;
  source_type: string;
  source_ref: string;
  excerpt: string;
  verified: boolean;
  verified_by: string;
  line_range: string | null;
  relevance_score: number;
}

export interface ReasoningSessionInfo {
  session_id: string;
  workspace_id: string;
  prompt_summary: string;
  status: string;
  uncertainty_level: "low" | "medium" | "high" | string;
  evidence_coverage: number;
  classification: {
    tier: string;
    score: number;
    task_type: string;
    budget: ReasoningBudgetInfo;
    risk_signals?: string[];
    reasons?: string[];
    requires_human_approval?: boolean;
  };
  artifact: {
    objective?: string;
    known_facts?: ReasoningEvidenceItemInfo[];
    assumptions?: string[];
    missing_info?: string[];
    conflicting_evidence?: string[];
    uncertainty?: {
      level: string;
      evidence_coverage: number;
      reasons?: string[];
    };
    verification_status?: string;
    safe_summary?: string;
  };
  created_at: string | null;
}

export interface SecurityFindingInfo {
  id: string;
  workspace_id: string;
  finding_key: string;
  engine: string;
  rule_id: string;
  category: string;
  severity: "critical" | "high" | "medium" | "low" | "info" | string;
  risk_score: number;
  cwe_id: string | null;
  cve_id: string | null;
  owasp_ref: string | null;
  file_path: string;
  line_number: number;
  title: string;
  description: string;
  remediation: string;
  status: string;
  metadata?: Record<string, unknown>;
  updated_at?: string | null;
}

export interface SecurityIncidentInfo {
  id: string;
  workspace_id: string;
  reported_by: string;
  title: string;
  severity: string;
  stage: string;
  trigger_type: string;
  affected_resources: string[];
  timeline: { stage: string; actor: string; at: string; note: string }[];
  containment_actions: string[];
  recovery_notes: string | null;
  created_at: string | null;
}

export interface SecurityPolicyInfo {
  workspace_id: string;
  sandbox_profile: "strict_sandbox" | "standard_dev" | "isolated_audit" | string;
  network_allowlist: string[];
  blocked_tools: string[];
  agent_permissions: Record<string, string[]>;
  revoked_agents: string[];
  block_on_critical_sast: boolean;
  block_on_secret_leak: boolean;
  prompt_defense_mode: string;
  available_permissions?: string[];
  updated_by?: string;
}

export interface SecurityOverviewInfo {
  workspace_id: string;
  posture: {
    posture_score: number;
    posture_grade: string;
    severity_counts: Record<string, number>;
    total_findings: number;
    active_incidents_count: number;
    recommendations: string[];
  };
  policy: SecurityPolicyInfo;
  last_scan: {
    files_scanned: number;
    duration_ms: number;
    created_at: string;
  } | null;
  forensic_chain: {
    intact: boolean;
    verified_count?: number;
    head_hash?: string;
  };
  agent_trust: {
    revoked_agents: string[];
    denied_operations: number;
    sandbox_profile: string;
  };
  recent_audit_events: {
    id: string;
    event_type: string;
    risk_level: string;
    tool_name: string | null;
    target: string | null;
    allowed: boolean;
    reason: string | null;
    entry_hash?: string | null;
    created_at: string | null;
  }[];
}

export interface UserSessionInfo {
  id: string;
  device_label: string;
  ip_hint: string;
  mfa_verified: boolean;
  revoked: boolean;
  expires_at: string | null;
  created_at: string | null;
}

export interface InfraOverviewInfo {
  workspace_id: string;
  available_pools: string[];
  workers: {
    id: string;
    worker_name: string;
    pool_role: string;
    execution_location: string;
    capabilities: string[];
    cpu_pct: number;
    ram_mb: number;
    gpu_available: boolean;
    active_tasks: number;
    max_concurrency: number;
    latency_ms: number;
    health_status: string;
  }[];
  queue_stats: Record<string, number>;
  tasks: {
    id: string;
    title: string;
    pool_role: string;
    execution_target: string;
    priority: number;
    status: string;
    attempts: number;
    estimated_cost_usd: number;
    scheduled_reason: string;
    created_at: string | null;
  }[];
  environments: {
    id: string;
    name: string;
    runtime_image: string;
    cpu_cores: number;
    memory_mb: number;
    status: string;
    sandbox_profile: string;
    logs: string[];
  }[];
  budget: {
    monthly_limit_usd: number;
    spent_usd: number;
    remaining_usd: number;
    hard_enforce: boolean;
    alert_threshold_pct: number;
  };
  resources: {
    worker_count: number;
    avg_cpu_pct: number;
    total_ram_mb: number;
  };
  model_health: {
    model_id: string;
    provider_id: string;
    avg_latency_ms: number;
    success_count: number;
    failure_count: number;
  }[];
  events: {
    id: string;
    event_type: string;
    schema_version: string;
    severity: string;
    title: string;
    created_at: string | null;
  }[];
}

export interface UserPreferencesInfo {
  user_id: string;
  preferred_language: string;
  preferred_framework: string;
  coding_style: string;
  preferred_model_id: string | null;
  theme_variant: string;
  font_size: number;
  high_contrast: boolean;
  reduced_motion: boolean;
  voice_enabled: boolean;
  layout_json: Record<string, unknown>;
}

export interface PlatformNotificationInfo {
  id: string;
  workspace_id: string | null;
  event_type: string;
  severity: string;
  read: boolean;
  title: string;
  created_at: string | null;
}
