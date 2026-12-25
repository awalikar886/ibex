# Phase 11: Advanced Autonomous Intelligence & Decision Engine Architecture

**Milestone Status**: Foundation Implemented (Milestone 11.1)  
**Primary Orchestrator**: `hermes.agent.HermesOrchestrator`  
**Canonical Reasoning Module**: `hermes.reasoning`

---

## 1. Repository & Existing Intelligence Audit (11-Point Assessment)

Before introducing Phase 11 capabilities, the active `hermes`, `backend`, `local_agent`, and `frontend` modules were audited against Phases 1–10:

| Area | Existing Implementation | Confirmed Strengths | Phase 11 Gaps |
| :--- | :--- | :--- | :--- |
| **Hermes Orchestration** | `hermes/hermes/agent.py` (`HermesOrchestrator`) | State machine (`ANALYSING -> PLANNING -> EXECUTING -> TESTING -> FIXING -> COMPLETED`), stage timings, follow-up injection, checkpoint persistence | Lacks a pre-plan structured reasoning artifact separating grounded workspace facts from unverified assumptions |
| **Intent & Complexity** | `hermes/hermes/brain/intent.py` (`classify_intent`), `planner.py` (`select_complexity_budget`) | Deterministic keyword/domain heuristics (`low/medium/high/critical`) and DAG concurrency limits | No unified 4-tier `simple | moderate | complex | critical` reasoning budget (`max_tokens`, `max_model_calls`, `max_tool_calls`, `max_parallel_agents`, `max_time_seconds`, `verification_depth`) incorporating GraphRAG blast radius and target risk signals |
| **DAG Planning & Scheduler** | `hermes/hermes/brain/planner.py` (`StructuredPlanner`), `dag_scheduler.py` (`DAGExecutor`) | Workspace path sanitization (`validate_workspace_paths`), `compute_critical_path`, wave parallelism, file-conflict awareness | Single-level DAG only; Milestone 11.2 will add 4-level hierarchical plans (`Objective -> Milestone -> Subtask -> Action`) |
| **P-E-C-V Loop & Agents** | `hermes/hermes/agents/specialized.py`, `contracts.py`, `communication.py` | Distinct `Planner`, `ReviewerAgent`, `DebuggerAgent`, `TesterAgent`, `DocumentationAgent`, `IndependentVerifierAgent` using typed `TypedAgentMessage` bus | Critic and Verifier outcomes are stored ad hoc inside run checkpoints rather than tied to formal reasoning claims, assumptions, and open gaps |
| **Code Intelligence & GraphRAG** | `hermes/hermes/intelligence/indexer.py`, `retrieval.py` (`HybridRetriever`), `knowledge_graph.py` (`CodeKnowledgeGraph`) | AST symbol indexing, hybrid lexical/vector search, RRF fusion, impact radius graph traversal (`impact_analysis`) | Evidence retrieved for planning was passed transiently as prompt text rather than persisted as queryable, citation-backed `EvidenceItem` records |
| **Debugging, Repair & Multi-Model Debate** | `hermes/hermes/debugging.py` (`BoundedRepairTracker`, `diagnose_with_graph`), `debate.py` (`run_multi_model_debate`) | Bounded retries and multi-model critique primitives | Hypothesis testing, counterfactual checks, and causal chain rankings are not unified into causal trees yet (Milestones 11.3–11.4) |
| **Memory & Governance** | `hermes/hermes/memory/`, `backend/app/services/tenancy.py`, `approvals.py` | Tenant/workspace access checks (`resolve_workspace_for_caller`), durable approvals, semantic/episodic memory separation | Needs an explicit rule preventing hidden model chain-of-thought (`<think>`, `<thought>`) or secrets from entering persistent memory or API outputs |
| **Frontend Observability** | `frontend/src/components/ide/architecture-panel.tsx` | Tabbed right-pane Architecture / Engineering / Teams / Research view | No **Reasoning** panel for viewing complexity budget, verified evidence vs assumptions, missing information, or uncertainty status |

---

## 2. How Phase 11 Integrates with Hermes

Phase 11 **extends** `HermesOrchestrator` rather than replacing it or introducing a competing orchestrator or DAG scheduler:

```
User Request
   │
   ▼
[1. ANALYSING]
   ├── HybridRetriever + CodeKnowledgeGraph + ProjectMemoryManager
   └── hermes.reasoning.classify_reasoning_complexity(...)  ──► ComplexityTier + ReasoningBudget
   │
   ▼
[2. REASONING FOUNDATION]
   └── hermes.reasoning.build_reasoning_session(...)
         ├── Structured EvidenceItem[] (verified AST / RAG / Graph / Memory facts)
         ├── Explicit assumptions[] vs missing_info[] vs conflicting_evidence[]
         ├── UncertaintyAssessment (calibrated coverage heuristics, NOT raw LLM confidence)
         └── Safe auditable summary (no hidden CoT, secrets redacted)
   │
   ▼
[3. PLANNING] StructuredPlanner.build_plan(...)  (bounded by ReasoningBudget)
   │
   ▼
[4. EXECUTING -> CRITIQUE -> VERIFY] DAGExecutor + IndependentVerifierAgent
   └── finalize_reasoning_session(...) updates completion verification into ReasoningSession
```

---

## 3. Non-Negotiable Architecture Principles

1. **No Raw Chain-of-Thought Storage**: Hidden reasoning tags (`<think>`, `<thought>`, `<reasoning>`) and internal scratchpads are stripped by `sanitize_reasoning_text()`. Only concise, structured, auditable artifacts (`EvidenceItem`, assumptions, decisions, trade-offs, missing info, verification outcome) are saved.
2. **Executable Evidence Over Model Assertions**: Workspace evidence items are derived from `CodebaseIndex` files, `HybridRetriever` hits, `CodeKnowledgeGraph.impact_analysis()`, and verified memory records (`source_ref`, `line_range`, `verified_by`).
3. **Calibrated Uncertainty, Never Raw LLM Confidence**: Uncertainty level (`low | medium | high`) is computed deterministically from missing info ratio, conflicting evidence, unverified assumptions, and high-risk flags (`security_sensitive`, `schema_migration`, etc.).
4. **Bounded Resource Budgets**: Every session enforces deterministic limits based on `ComplexityTier`:
   - `simple`: `max_tokens=8000`, `max_model_calls=2`, `max_tool_calls=6`, `max_parallel_agents=1`, `max_time_seconds=45`, `verification_depth="light"`
   - `moderate`: `max_tokens=24000`, `max_model_calls=6`, `max_tool_calls=18`, `max_parallel_agents=2`, `max_time_seconds=120`, `verification_depth="standard"`
   - `complex`: `max_tokens=64000`, `max_model_calls=14`, `max_tool_calls=45`, `max_parallel_agents=3`, `max_time_seconds=300`, `verification_depth="thorough"`
   - `critical`: `max_tokens=120000`, `max_model_calls=24`, `max_tool_calls=80`, `max_parallel_agents=4`, `max_time_seconds=600`, `verification_depth="strict"`
5. **Security & Tenant Isolation**: FastAPI routes (`/ide/workspaces/{workspace_id}/reasoning/*`) enforce `resolve_workspace_for_caller()` and apply secret scrubbing before DB persistence (`ide_reasoning_sessions`).

---

## 4. Phase 11 Roadmap (Milestones 11.1 – 11.9)

- **Milestone 11.1 (Current — Implemented)**: Reasoning Architecture Foundation (`hermes/reasoning.py`, `ComplexityTier` + `ReasoningBudget`, `ReasoningSession` & `ReasoningArtifact` schemas, secret/CoT sanitizer, `HermesOrchestrator` integration, Alembic `0008_phase11_reasoning_foundation.py`, `/ide/workspaces/{id}/reasoning/*` APIs, `ArchitecturePanel` Reasoning view).
- **Milestone 11.2**: 4-Level Hierarchical Planning (`Objective -> Milestone -> Subtask -> Action`) & localized partial DAG replanning without discarding completed milestones.
- **Milestone 11.3**: Causal Reasoning Graphs & Root-Cause Evidence Engine binding logs, traces, commits, and code dependencies.
- **Milestone 11.4**: Multi-Approach Hypothesis & Trade-Off Decision Engine + Counterexample Checks (`multi_approach`).
- **Milestone 11.5**: Evidence-Verified Context Grounding & Missing-Context Active Acquisition Loop.
- **Milestone 11.6**: Multi-Model Cross-Verification & Independent Adversarial Critic Gates.
- **Milestone 11.7**: Calibrated Uncertainty Quantification & Clarifying-Question / Escalation Policies.
- **Milestone 11.8**: Reasoning-Aware Model Routing & Adaptive Context Compression.
- **Milestone 11.9**: Full Reasoning Timeline Inspector, Benchmark Harness, & Continuous Evaluation Metrics.
