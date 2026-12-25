# Ibex Phase 3 — Advanced AI Brain, Multi-Agent & Orchestration Architecture

## 1. Existing Hermes Architecture Audit

Inspected directly in `hermes/hermes/` and `backend/app/router_engine/`:

- **Central Orchestrator (`hermes/hermes/agent.py`)**:
  - `HermesOrchestrator` runs `ANALYSING -> PLANNING -> READY -> RUNNING -> VALIDATING -> RETRYING -> COMPLETED`.
  - `_inspect_workspace()` uses `WorkspaceIntelligenceCache` (Phase 2 index + onboarding + `CodeKnowledgeGraph`).
  - `_execute_node()` builds context via `ContextBuilder`, passes **all `TOOL_SCHEMAS`** indiscriminately to every subtask role, and loops tool calls via `_run_tool_guarded` + `LoopDetector`.
  - Validation currently runs heuristic `ArchitectureAgent.evaluate`, regex `SecurityAgent.audit_files`, `prioritize_tests` + `run_tests` + `parse_stack_trace` repair, and one prose `REVIEWER_SYSTEM_PROMPT` summary.
- **Specialized Agents (`hermes/hermes/agents/specialized.py`)**:
  - Defines `PlannerAgent`, `WorkerRoleAgent`, `SecurityAgent`, `ArchitectureAgent`, and a minimal `AgentMessage(sender, recipient, kind, payload)`.
  - Gaps: No dedicated `CoderAgent`, `DebuggerAgent`, `ReviewerAgent`, `TesterAgent`, or `DocumentationAgent` contracts; no per-agent tool allowlists, permission tiers, token budgets, or timeouts; `PlannerAgent` does not validate LLM-proposed `target_files` against authorized workspace files; no structured Critic vs Verifier gate separating confirmed evidence from speculative notes.
- **DAG & Decomposition (`hermes/hermes/brain/dag_scheduler.py`)**:
  - Kahn's topological waves (`topological_waves`), cycle detection (`detect_dag_cycle`), and file-conflict batching (`schedule_ready_batches`), skipping dependents on upstream failure.
  - Gaps: Lacks hierarchical task IDs/groups, critical-path length scoring, priority scheduling, and coordinated file-merge locking metadata.
- **Model Router (`backend/app/router_engine/model_router.py`)**:
  - Enforces free-only policy (`assert_model_is_verified_free`), weights capability/rank/reliability/context/latency/quota, tracks EMA latency & circuit breakers.
  - Gaps: No human/API selection explanation string per decision, no per-strategy weight profiles (`coding` vs `complex_reasoning` vs `debugging` vs `code_review` vs `summarization` vs `classification` vs `tool_calling`), and no historical task success feedback tracking.
- **Debugging, Testing & Memory (`debugging.py`, `testing_engine.py`, `memory.py`)**:
  - `parse_stack_trace` handles Python/JS tracebacks; `prioritize_tests` + `build_requirement_test_plan` rank existing tests; `ProjectMemoryManager` handles 3-tier memory + secret redaction + staleness checks.
  - Gaps: No multi-candidate fix evaluation / checkpoint rollback inside self-repair, no memory versioning/conflict tracking/retention limits, and `classify_intent` base score (`0.33`) prevents `"low"` complexity even on single-step read-only tasks.

---

## 2. Upgraded Phase 3 Multi-Agent Architecture

```
USER REQUEST
  └─> TaskUnderstanding + ComplexityClassifier (modules, depth, tools, steps, history, reasoning)
        └─> Hierarchical PlannerAgent (validates paths against workspace, builds Priority DAG + Critical Path)
              └─> Approval Check (Phase 1 Risk + Hash Binding — never bypassed by agent delegation)
                    └─> Executor (Role-Scoped Agents: Architect / Coder / Debugger / Tester / Documentation)
                          └─> Independent Critic / ReviewerAgent (confirmed bugs vs speculative advice, diff inspection)
                                └─> Independent VerifierAgent (files + tests executed + security + criteria)
                                      ├─ PASS -> Memory Update + Completion Report
                                      └─ FAIL -> Diagnose (RCA + RAG) -> Replan/Repair -> Reverify (bounded retries/budget)
```

### Agent Contracts & Least-Privilege Tool Scoping (`hermes/agents/contracts.py`)
| Agent Role | Allowed Tools | Permission Tier | Preferred Capabilities | Verification |
|---|---|---|---|---|
| `planner` | `list_files`, `search_code`, `semantic_search`, `graph_impact`, `related_symbols`, `read_file` | Read-only | `planning`, `reasoning` | Schema + workspace path validation |
| `architect` | `list_files`, `read_file`, `search_code`, `semantic_search`, `graph_impact`, `related_symbols` | Read-only | `reasoning` | Cycle/impact evidence |
| `coder` | `list_files`, `read_file`, `search_code`, `semantic_search`, `graph_impact`, `related_symbols`, `write_file`, `apply_patch` | Write (guarded + file-locked) | `coding`, `tool_calling` | Syntax + diff verification |
| `debugger` | `read_file`, `search_code`, `semantic_search`, `graph_impact`, `apply_patch`, `run_tests`, `git_diff` | Repair + Test | `debugging`, `coding` | Re-run failing tests |
| `reviewer` | `read_file`, `search_code`, `semantic_search`, `graph_impact`, `git_diff` | Read-only | `code_review`, `reasoning` | Evidence + line/symbol citation |
| `tester` | `list_files`, `read_file`, `search_code`, `write_file`, `apply_patch`, `run_tests`, `browser_test` | Test + Test-file write | `coding`, `debugging` | Executed test exit code |
| `security` | `read_file`, `search_code`, `graph_impact`, `git_diff` | Read-only | `code_review`, `reasoning` | Policy & secret scan |
| `documentation` | `list_files`, `read_file`, `search_code`, `semantic_search`, `write_file`, `apply_patch` | Doc-write | `documentation` | Verified implementation alignment |
| `verifier` | `list_files`, `read_file`, `git_status`, `git_diff`, `run_tests` | Read + Test Exec | `reasoning` | Deterministic criteria gate |
