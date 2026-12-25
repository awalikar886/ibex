# Fox AI IDE (Hermes AI IDE) — Architecture Audit & Development Log

> Next-generation autonomous multi-agent AI software engineering platform: **Next.js 15 + React 19 + Tailwind v4** (`frontend/`), **FastAPI + WebSockets + SQLAlchemy + Redis** control plane (`backend/`), **Hermes AI Brain & Multi-Agent System** (`hermes/`), and **Windows Local Agent** (`local_agent/`), powered by a strict zero-cost (`$0`) multi-provider Model Router.

---

## Part 1: Phase 1 Existing Project Audit & Gap Analysis

### 1.1 Existing Architecture & Working Foundation
- **Frontend (`frontend/`)**: Next.js 15.5.29 + React 19.1.10 + Tailwind CSS v4 + Better Auth (`sqlite`/`postgresql` Prisma schema). Routes: `/`, `/ide`, `/runs`, `/providers`, `/agents`, `/settings`, `/sign-in`, `/sign-up`, BFF proxy `/api/ide/[...path]`, `/api/ide/ws-token`.
- **Backend (`backend/`)**: FastAPI (`app/main.py`), SQLAlchemy 2.0.36 async ORM, Redis Pub/Sub + in-process fallback, HMAC BFF auth, Fernet key encryption, free-only policy & router, and blocking `ApprovalCoordinator`.
- **Hermes (`hermes/`)**: Independent orchestration package (`HermesOrchestrator`) now upgraded into a modular multi-agent AI Brain.
- **Windows Local Agent (`local_agent/`)**: WebSocket RPC client with `PathSandbox` and 15 local tools (now including Playwright `browser_test`).

### 1.2 Audited Gaps Resolved in Phases 2–18
1. **Task Understanding & AI Brain**: Replaced single linear loop with `classify_intent` (14 task types, requirement/constraint/acceptance extraction, complexity scoring, dynamic role selection), `LoopDetector`, `analyze_change_impact`, `assess_operation_risk`, `evaluate_completion`, and `LEGAL_STATE_TRANSITIONS`.
2. **Project Onboarding & Codebase Intelligence**: Built `hermes/intelligence/` (`onboarding.py` fingerprinting & stack/endpoint/DB/auth/test discovery; `indexer.py` Python AST + JS/TS/Prisma parser, dependency graph, Tarjan circular-dependency detector, L2 hashed-ngram vectors; `retrieval.py` hybrid scorer `Keyword + Semantic + Symbol + Dependency + Recency` with token-budget packing).
3. **Multi-Agent System & DAG Scheduling**: Built Kahn topological waves, conflict-checked parallel `DAGExecutor`, and specialized roles (`PlannerAgent`, `ArchitectureAgent`, `SecurityAgent`, `WorkerRoleAgent`, `ManagerAgent` coordination).
4. **Disconnected Follow-ups & Checkpoints**: Wired `POST /ide/runs/{id}/messages` into live `consume_followups`, persisted `TaskCheckpoint` snapshots, and added `GET /ide/runs/{id}/checkpoints` + `POST /ide/runs/{id}/resume-checkpoint`.
5. **Multi-File Patch Preview & Atomic Rollback**: Added `hermes/patching.py`, `StagedPatchSet` DB persistence, syntax pre-validation, conflict hash checking, selective apply, and rollback (`/ide/workspaces/{id}/patches`, `/ide/patches/{id}/apply`, `/ide/patches/{id}/rollback`).
6. **Debugging & Test Engine**: Added `hermes/debugging.py` (`parse_stack_trace` root-cause ranking) and `hermes/testing_engine.py` (dependency-prioritized tests & requirement-to-test boundary specs).
7. **Architecture Visualizer & Browser Testing Agent**: Added `hermes/visualizer.py` (Mermaid diagrams + health score), `local_agent/agent/tools/web_tester.py` (origin-restricted headless Playwright verifier), and `/ide/workspaces/{id}/{onboarding,architecture,search-hybrid,browser-test,memory}` + `/ide/security/audit` endpoints.
8. **Model Router Reliability**: Added `ProviderPermanentError` (zero-retry circuit trip on 401/403/400), `ProviderHealthMetric` tracking, exponential cooldowns, latency EMA, `score_model_suitability`, and `GET /ide/models/health`.
9. **Persistent Memory & Security**: Added 3-tier `MemoryEntry` with secret redaction, deduplication, staleness detection, ranked retrieval, and `SecurityAuditLog` + hardened `classify_tool_risk`.
10. **Frontend IDE Panels**: Integrated `PatchesPanel`, `ArchitecturePanel`, `BrowserAndMemoryPanel`, `state_machine` + `checkpoint_saved` live updates, Resume Checkpoint controls, and follow-up chat input into `ide-workbench.tsx` & `hermes-panel.tsx`.

---

## Files Added & Modified

### New Files Created
- `hermes/hermes/intelligence/{__init__.py,onboarding.py,indexer.py,retrieval.py}`
- `hermes/hermes/brain/{__init__.py,intent.py,dag_scheduler.py,algorithms.py}`
- `hermes/hermes/agents/{__init__.py,specialized.py}`
- `hermes/hermes/{memory.py,patching.py,debugging.py,testing_engine.py,visualizer.py}`
- `hermes/tests/{test_intelligence.py,test_brain_and_agents.py,test_patching_and_debugging.py}`
- `backend/app/routers/{intelligence.py,patches.py}`
- `backend/tests/test_platform_scenarios.py`
- `local_agent/agent/tools/web_tester.py`
- `frontend/src/components/ide/{architecture-panel.tsx,patches-panel.tsx,browser-memory-panel.tsx}`

### Modified Files
- `backend/app/models/{ide.py,__init__.py}`, `backend/app/db.py`, `backend/app/schemas/ide.py`, `backend/app/main.py`
- `backend/app/router_engine/{providers.py,model_router.py}`
- `backend/app/routers/{models.py,runs.py}`
- `backend/app/services/{approval_service.py,run_orchestrator.py}`
- `hermes/hermes/{agent.py,prompts.py}`, `hermes/pyproject.toml`
- `local_agent/agent/ws_client.py`
- `frontend/src/lib/ide-types.ts`
- `frontend/src/components/ide/{hermes-panel.tsx,ide-workbench.tsx}`

---

## Part 2: Ibex Phase 1 — Security, Stability & Reliability Hardening

- **Module 1 (Production Security)**: Added `Settings.validate_runtime_security()` fail-closed checks (`APP_ENV=production`), strict Fernet key enforcement, HS256 JWT issue/verify + PBKDF2 password hashing utilities in `backend/app/auth/security.py`, strict CORS method/header lists in `backend/app/main.py`, sliding-window rate limiting, frontend fail-closed BFF signing (`frontend/src/lib/backend-auth.ts`), Better Auth password bounds (`frontend/src/lib/auth.ts`), and path segment validation in `/api/ide/[...path]`. Added `.env.example` updates (`backend/.env.example`, `frontend/.env.example`) and [docs/SECURITY.md](docs/SECURITY.md).
- **Module 2 (Secure Terminal Execution)**: Replaced regex-only checks in `local_agent/agent/tools/shell.py` with tiered `evaluate_shell_command()` policy (`read_only`, `safe_dev`, `restricted`, `high_risk`, `blocked`), direct binary execution for safe commands, `build_sanitized_env()` stripping secret env vars, Win32 Job Object memory + kill-on-close guard, `taskkill /F /T` / process-group cleanup, streaming byte caps, and `cancel_event` cancellation.
- **Module 3 (File-System Security)**: Hardened `local_agent/agent/security.py` and `files.py` with component-level symlink/junction escape validation, NTFS ADS & Windows reserved device name blocking, workspace `read_only` mode, atomic `os.replace` writes + `expected_sha256` TOCTOU conflict detection, and `record_file_audit()` ring/logs.
- **Module 4 (Durable Task Execution)**: Added Redis distributed locks (`ibex:lock:run:{id}`), lease heartbeat renewal, durable `cancel_requested`/`progress_percent`/`current_step_title`/`timeout_seconds`/`worker_id`/`retry_count` columns on `AgentRun`, startup `recover_interrupted_runs()`, durable Redis follow-up queues, and Alembic migration setup (`backend/alembic.ini`, `backend/alembic/versions/0001_phase1_durable_tasks_and_approvals.py`).
- **Module 5 (Approval Reliability)**: Added `workspace_id`, `operation_hash`, and `expires_at` on `ApprovalRequest`, deduplication for identical pending requests, exact `operation_hash` authorization checks, Redis Pub/Sub cross-worker wakeups, automatic expiration/cancellation cleanup, `POST /ide/approvals/{id}/cancel`, and immutable `SecurityAuditLog` entries.
- **Module 6 & 7 (Testing & CI/CD)**: Added `backend/tests/test_phase1_hardening.py`, `local_agent/tests/test_phase1_terminal_and_fs.py`, `frontend/src/components/ide/phase1-controls.test.tsx`, Ruff lint rules in `backend/pyproject.toml`, and GitHub Actions workflow `.github/workflows/ci.yml`.
- **Module 8 (Observability)**: Added `backend/app/observability.py` (`StructuredJsonFormatter` with secret redaction, `TraceAndRateLimitMiddleware`, `MetricsRegistry`, standardized error handlers), plus `/health/ready` and `/metrics` in `backend/app/routers/health.py`.

---

## Part 3: Ibex Module 9 — Latency Optimization & Performance Engineering

- **Telemetry & Distributed Tracing**: Added `backend/app/telemetry.py` (`TelemetryStore`, `PerformanceSpan`, OpenTelemetry tracer integration, `p50`/`p95`/`p99`, TTFT, tokens/sec, cache hit rate, RSS memory, per-run correlation timelines) wired across `observability.py`, `model_router.py`, `run_orchestrator.py`, `agent_gateway.py`, `event_bus.py`, `intelligence.py`, and `runs.py`.
- **LLM & Backend Optimization**: Added event-loop-scoped `httpx.AsyncClient` HTTP keep-alive connection pooling and SSE token streaming (`token_delta` over WebSockets + TTFT/tokens-per-sec telemetry) in `backend/app/router_engine/providers.py`, combined usage+health DB commits inside `backend/app/router_engine/model_router.py`, and added pagination (`offset`/`limit`) to `runs.py` & `patches.py`.
- **Hermes & RAG Optimization**: Added `hermes/hermes/intelligence/cache.py` (`WorkspaceIntelligenceCache`, strictly keyed by `(scope_key, resolved_root)`), incremental stat-cached file scanning in `onboarding.py` & `indexer.py`, pre-indexed chunk token sets + `@lru_cache` embedding buckets + versioned `HybridRetriever._query_cache`, per-file `asyncio.Lock` write serialization + concurrent inspection RPCs + fast-path direct research planning + stage timing/time budgets in `hermes/hermes/agent.py`.
- **Performance API & Dashboard**: Added `backend/app/routers/performance.py` (`/ide/performance/summary`, `/ide/performance/runs/{run_id}`, `/ide/performance/benchmarks`, `/ide/performance/frontend-beacon`) and `frontend/src/app/performance/page.tsx` + `frontend/src/components/ide/performance-dashboard.tsx`.
- **Benchmarks & Tests**: Added repeatable benchmark suite (`backend/benchmarks/benchmark_module9.py`, `results_baseline.json`, `results_optimized.json`), `backend/tests/test_module9_performance.py`, and `frontend/src/components/ide/performance-dashboard.test.tsx`.

---

## Part 4: Ibex Phase 2 — Advanced Code Intelligence, Semantic Search, RAG & GraphRAG

- **Architecture & Evaluation Docs**: Added [docs/PHASE2_INTELLIGENCE_ARCHITECTURE.md](docs/PHASE2_INTELLIGENCE_ARCHITECTURE.md) documenting the initial lexer/hash audit, ONNX model selection rationale (`jinaai/jina-embeddings-v2-base-code`, `Xenova/bge-small-en-v1.5`, `Xenova/ms-marco-MiniLM-L-6-v2`), and Windows Application Control findings (`py_rust_stemmers` blocked in `fastembed`, replaced cleanly by direct `onnxruntime` + `tokenizers`).
- **Advanced AST Indexer & Semantic Embeddings**: Upgraded `hermes/hermes/intelligence/indexer.py` (methods, `parent_symbol`, AST call & inheritance edges, brace-aware JS/TS/Prisma boundaries, SQL/Markdown blocks, SHA256 rename detection, extensible `register_language_parser`) and created `hermes/hermes/intelligence/embeddings.py` + `hermes/hermes/intelligence/reranker.py`.
- **pgvector Vector DB & Alembic Schema**: Switched Postgres image in `docker-compose.yml` to `pgvector/pgvector:pg16`, added `PortableVector`, `CodeChunkRecord`, `KnowledgeGraphNode`, `KnowledgeGraphEdge`, and `IndexingJobRecord` in `backend/app/models/ide.py`, Alembic migration `backend/alembic/versions/0002_phase2_rag_and_graph.py`, and `backend/app/services/vector_store.py`.
- **Knowledge Graph, GraphRAG, Hybrid RRF & Context Engine**: Created `hermes/hermes/intelligence/knowledge_graph.py`, `hermes/hermes/intelligence/context_engine.py`, `hermes/hermes/intelligence/evaluation.py`, and upgraded `hermes/hermes/intelligence/retrieval.py` (IDF-weighted lexical, neural dense cosine, AST symbol, GraphRAG direct vs inferred edges, RRF fusion, confidence-gated cross-encoder reranking).
- **Incremental Sync & Hermes Integration**: Created `backend/app/services/indexing_service.py` (background sync + startup stalled job recovery + watcher trigger in `agent_gateway.py`), added `/index/sync`, `/index/status`, `/graph/impact`, `/graph/summary`, `/context-package` routes in `backend/app/routers/intelligence.py`, and added `semantic_search` / `graph_impact` / `related_symbols` + `ContextBuilder` framing to `hermes/hermes/agent.py` & `prompts.py`.
- **Tests & Benchmarks**: Added `backend/tests/test_phase2_rag_and_graph.py` and `backend/benchmarks/benchmark_phase2_retrieval.py`.

---

## Part 5: Ibex Phase 3 — Advanced AI Brain, Autonomous Agents & Intelligent Orchestration

- **Architecture Docs**: Added [docs/PHASE3_HERMES_BRAIN_ARCHITECTURE.md](docs/PHASE3_HERMES_BRAIN_ARCHITECTURE.md).
- **Agent Contracts & Inter-Agent Bus**: Created `hermes/hermes/agents/contracts.py` (least-privilege `AgentProfile` contracts, per-role tool schema filtering, privilege-escalation guard `is_tool_authorized_for_role`) and `hermes/hermes/agents/communication.py` (`TypedAgentMessage`, `AgentMessageBus` with context-digest deduplication).
- **Structured Planner & DAG Critical-Path Scheduling**: Created `hermes/hermes/brain/planner.py` (`StructuredPlanner`, workspace boundary path sanitizer `validate_workspace_paths`, hierarchical decomposition), updated `hermes/hermes/brain/intent.py` complexity estimation, and upgraded `hermes/hermes/brain/dag_scheduler.py` with `compute_critical_path`, priority scheduling, bounded node retries, and transitive failure propagation.
- **Planner–Executor–Critic–Verifier & Specialized Agents**: Upgraded `hermes/hermes/agents/specialized.py` and `hermes/hermes/agent.py` with `ReviewerAgent` (Critic separating `confirmed_issues` vs `speculative_recommendations` + static diff checks), `DebuggerAgent`, `TesterAgent`, `DocumentationAgent`, and `IndependentVerifierAgent` (disk file + test + critic + acceptance checks), plus memory versioning/conflict superseding/retention in `hermes/hermes/memory.py` and strategy-aware explanations in `backend/app/router_engine/model_router.py`.
- **Benchmarks & Tests**: Added `backend/benchmarks/benchmark_phase3_brain.py` (`phase3_baseline.json`, `phase3_phase3.json`) and `backend/tests/test_phase3_brain.py`.

---

## Part 6: Ibex Phase 4 — Autonomous Software Engineering & Advanced Developer Capabilities

- **Architecture & Benchmark Baseline**: Added [docs/PHASE4_ENGINEERING_ARCHITECTURE.md](docs/PHASE4_ENGINEERING_ARCHITECTURE.md) and `backend/benchmarks/benchmark_phase4_engineering.py` (`phase4_baseline.json`, `phase4_phase4.json`).
- **Modules 1–3 (Testing, Debugging, Refactoring)**: Upgraded `hermes/hermes/testing_engine.py` (AST branch/exception gap analysis, duplicate-test skip guard, unit/boundary/negative/parametric property generation, real `execute_pytest_suite` metrics), `hermes/hermes/debugging.py` (`diagnose_with_graph` with Knowledge Graph blast radius & minimal candidate fix ranking + `BoundedRepairTracker` repeated-failure escalation guard), and created `hermes/hermes/refactoring.py` (AST cyclomatic complexity, nesting depth, normalized-AST structural duplicate detection, safe unused-import cleanup, targeted scope isolation, before/after delta).
- **Modules 4–7 (Architecture, DAG Scheduling, Memory, Git Intelligence)**: Created `hermes/hermes/architecture_advisor.py` (fan-in/fan-out coupling, instability, API-to-DB graph tracing, Mermaid diagrams), upgraded `hermes/hermes/brain/dag_scheduler.py` with `resource_weight` budgets and `scheduling_overhead_ms` telemetry, added `expires_at`/`purge_expired`/`refactoring_history` and live-code precedence in `hermes/hermes/memory.py`, and created read-only `hermes/hermes/git_intelligence.py` (diff explanation, commit suggestions, risky-edit & missing-test hints, merge conflict marker parser, approval-gated mutations).
- **Modules 8–12 (Debate, Perf, Docs, Dependencies, Regression)**: Created `hermes/hermes/debate.py` (complexity-gated optional multi-model free-tier debate with evidence weighting + reviewer evaluation), `hermes/hermes/performance_agent.py` (AST bottleneck scan + repeatable before/after timing harness), `hermes/hermes/doc_agent.py` (stale doc detector + verified API/schema/module docs), `hermes/hermes/dependency_intel.py` (`requirements*.txt`/`pyproject.toml`/`package.json` audit with `auto_upgrade_blocked=True`), and `hermes/hermes/regression_engine.py` (separating `pre_existing_failures` from `new_regressions` and graph-guided risk scaling).
- **Modules 13–14 (Unified Hermes Wiring, API & Workbench UI)**: Registered Phase 4 read-only tools in `hermes/hermes/prompts.py`, `hermes/hermes/agents/contracts.py`, and `hermes/hermes/agent.py`; added workspace-owned `backend/app/routers/engineering.py` (`/ide/workspaces/{id}/engineering/*`) mounted in `backend/app/main.py`; extended existing `ArchitecturePanel` (`frontend/src/components/ide/architecture-panel.tsx`) & `frontend/src/lib/ide-types.ts` with an `Eng Audit` sub-view instead of duplicating dashboards; added `backend/tests/test_phase4_engineering.py` and `frontend/src/components/ide/architecture-panel.test.tsx`.

---

## Part 7: Ibex Phase 6 — Milestone 6.1 Advanced Cognitive Memory

- **Architecture & Gap Docs**: Added [docs/PHASE6_INTELLIGENCE_ARCHITECTURE.md](docs/PHASE6_INTELLIGENCE_ARCHITECTURE.md).
- **4-Layer Cognitive Memory (`hermes/hermes/memory.py`)**: Added `working`, `episodic`, `semantic`, and `procedural` cognitive layers, expanded to 18 categories (`architecture`, `requirement`, `decision`, `convention`, `tech_stack`, `error_resolution`, `task_outcome`, `solution`, `failed_approach`, `known_bug`, `debugging_history`, `test_result`, `dependency`, `tool_usage`, `deployment`, `preference`, `refactoring_history`, `known_limitation`), hybrid semantic + keyword + recency + confidence + importance retrieval, `verified_fact` vs hypothesis separation, `correct_memory`, `consolidate_memories`, and `MemoryLink` provenance relationships.
- **Database Schema & Migration**: Extended `MemoryEntry` and added `MemoryRelationship` (`ide_memory_links`) in `backend/app/models/ide.py` with `backend/alembic/versions/0003_phase6_advanced_memory.py`.
- **APIs & UI (`backend/app/routers/intelligence.py`, `frontend/src/components/ide/browser-memory-panel.tsx`)**: Added hybrid memory search/layer/verified filtering, `/memory/stats`, `/memory/consolidate`, `PATCH /memory/{id}` fact correction/verification, updated `context-package` memory loader, and extended `BrowserAndMemoryPanel` into a Cognitive Memory Explorer with unit/API/Vitest tests (`backend/tests/test_phase6_memory.py`, `frontend/src/components/ide/browser-memory-panel.test.tsx`).

---

## Part 8: Ibex Phase 7 — Milestone 7.1 Advanced Multi-Agent Collaboration

- **Architecture & Plan**: Added [docs/PHASE7_DISTRIBUTED_ARCHITECTURE.md](docs/PHASE7_DISTRIBUTED_ARCHITECTURE.md).
- **Specialized Teams, Protocol & Evidence Conflict Resolution**: Expanded `hermes/hermes/agents/contracts.py` (`product_manager`, `requirements_engineer`, `frontend_engineer`, `backend_engineer`, `database_engineer`, `ai_ml_engineer`, `devops_engineer`, `performance_engineer`), expanded `hermes/hermes/agents/communication.py` (`VALID_MESSAGE_TYPES`, `validate_protocol_message`, `correlation_id`, `timeline`), and created `hermes/hermes/agents/collaboration.py` (5 team workflow DAG builders, complexity-gated `select_team_for_task`, `detect_agent_conflicts`, and `resolve_conflict_by_evidence` prioritizing security > tests > requirements rather than majority vote).
- **Database, APIs & Workbench UI**: Added `AgentTeamRunRecord`, `AgentConflictRecord`, and `AgentMessageRecord` (`backend/alembic/versions/0004_phase7_collaboration.py`), workspace-owned `backend/app/routers/collaboration.py` (`/collaboration/{workflows,plan-team,resolve-conflict,history}`) with live `event_bus` WS notifications, extended `ArchitecturePanel` (`frontend/src/components/ide/architecture-panel.tsx`) with an **Agent Teams** view, and verified via `backend/tests/test_phase7_collaboration.py` and `frontend/src/components/ide/architecture-panel.test.tsx`.

---

## Part 9: Ibex Phase 8 — Milestone 8.1 AI Research Lab Foundation

- **Architecture & Roadmap**: Added [docs/PHASE8_RESEARCH_ARCHITECTURE.md](docs/PHASE8_RESEARCH_ARCHITECTURE.md).
- **Research & Paper Engine (`hermes/hermes/research.py`, `contracts.py`)**: Added problem classification, complexity-minimal specialist roles (`research_planner`, `literature_reviewer`, `algorithm_researcher`, `research_reviewer`, `report_generator`), stdlib compressed PDF text extraction with size/magic-byte guards, structured paper summarization separating `extracted_fact` from `inferred_hypothesis`, anti-fabrication claim grounding (`validate_claim_against_sources`), and RAG-backed `build_research_foundation_brief`.
- **Database, APIs & UI (`backend/app/routers/research.py`, `frontend/src/components/ide/architecture-panel.tsx`)**: Added `ResearchTaskRecord`, `ResearchSourceRecord`, and `ResearchClaimRecord` (`backend/alembic/versions/0005_phase8_research_foundation.py`), workspace-owned `/research/{tasks,papers/analyze,sources/verify-claim}` APIs enforcing path isolation, extended `ArchitecturePanel` with a **Research Lab** view, and verified via `backend/tests/test_phase8_research.py` and `frontend/src/components/ide/architecture-panel.test.tsx`.

---

## Part 10: Ibex Phase 9 — Milestone 9.1 Multi-Tenant SaaS Foundation

- **Architecture & Roadmap**: Added [docs/PHASE9_SAAS_ARCHITECTURE.md](docs/PHASE9_SAAS_ARCHITECTURE.md) detailing SaaS readiness, multi-tenancy security gaps, control-plane/data-plane separation, DB additions, and Milestones 9.1–9.9 dependency map.
- **Tenant Hierarchy & Isolation (`backend/app/models/ide.py`, `backend/alembic/versions/0006_phase9_multitenant_foundation.py`, `backend/app/services/tenancy.py`)**: Added `Organization`, `OrganizationMember`, `Team`, `TeamMember`, nullable `organization_id` columns on `IdeWorkspace`, `AgentRun`, `MemoryEntry`, and `SecurityAuditLog`, plus `get_active_org_and_member`, `require_org_role`, `resolve_workspace_for_caller`, and `scoped_redis_key`.
- **Organization & Workspace APIs + Settings UI (`backend/app/routers/organizations.py`, `workspaces.py`, `frontend/src/components/app/org-workspace-manager.tsx`, `frontend/src/app/settings/page.tsx`)**: Added org CRUD + soft delete, atomic ownership transfer, role-checked member & team management, sole-owner protection, optional personal-workspace migration (`migrate-workspaces`) preserving single-user local execution, Settings UI integration, and verified via `backend/tests/test_phase9_multitenant.py` and `frontend/src/components/app/org-workspace-manager.test.tsx`.

---

## Part 11: Ibex Phase 10 — Milestone 10.1 Open Extension SDK & Manifest Standard

- **Architecture & Threat Model**: Added [docs/PHASE10_ECOSYSTEM_ARCHITECTURE.md](docs/PHASE10_ECOSYSTEM_ARCHITECTURE.md) documenting the unified extension registry (shared with Phase 9 Marketplace), `ibex.extension.json` manifest standard, risk tiers, and Milestones 10.1–10.9.
- **TypeScript & Python SDK + CLI (`packages/ibex-extension-sdk/src/index.ts`, `hermes/hermes/extension_sdk.py`, `hermes/hermes/extension_cli.py`, `hermes/pyproject.toml`)**: Implemented strict SemVer & entrypoint validation, permission risk classification (`low`/`medium`/`high` + `requires_approval`), static AST source safety scanner, HMAC-SHA256 signing & verification, deterministic `.ibexext.zip` packager, isolated pytest test runner, and `ibex extension {init,validate,test,package,inspect}` CLI commands.
- **Database, APIs & UI (`backend/app/models/ide.py`, `0007_phase10_extension_ecosystem.py`, `backend/app/routers/extensions.py`, `frontend/src/components/app/extension-registry-panel.tsx`)**: Added `ExtensionRecord` (`ide_extensions`) and `ExtensionInstallationRecord` (`ide_extension_installations`), workspace/org-isolated `/ide/extensions/{validate,publish,install,toggle}` endpoints enforcing `explicit_approval` on high-risk permissions, Settings panel UI, and verified via `backend/tests/test_phase10_extensions.py` and `frontend/src/components/app/extension-registry-panel.test.tsx`.

---

## Part 12: Ibex Phase 11 — Milestone 11.1 Reasoning Architecture Foundation

- **Architecture & 11-Point Audit**: Added [docs/PHASE11_REASONING_ARCHITECTURE.md](docs/PHASE11_REASONING_ARCHITECTURE.md) documenting the Phase 1–10 intelligence/P-E-C-V audit, Hermes integration boundaries, bounded resource budgets (`simple`, `moderate`, `complex`, `critical`), non-CoT persistence guarantees, and Milestones 11.1–11.9 roadmap.
- **Core Reasoning Foundation (`hermes/hermes/reasoning.py`, `hermes/hermes/types.py`, `hermes/hermes/agent.py`)**: Added 4-tier complexity classification + `ReasoningBudget` limits (`classify_reasoning_complexity`), raw `<think>`/`<thought>` + secret redactor (`sanitize_reasoning_text`), GraphRAG/RAG/memory workspace evidence collector separating verified facts from assumptions and open gaps (`build_reasoning_session`, `record_reasoning_decision`, `finalize_reasoning_session`), calibrated heuristic uncertainty assessment (`compute_uncertainty`), and non-destructive `HermesOrchestrator.run` / `HermesOutcome.reasoning_summary` integration.
- **Database, APIs & Workbench UI (`backend/app/models/ide.py`, `0008_phase11_reasoning_foundation.py`, `backend/app/routers/reasoning.py`, `frontend/src/components/ide/architecture-panel.tsx`)**: Added `ReasoningSessionRecord` (`ide_reasoning_sessions`), workspace-isolated `/ide/workspaces/{id}/reasoning/{classify,sessions}` endpoints enforcing `resolve_workspace_for_caller`, extended `ArchitecturePanel` with a **Reasoning** sub-view, and verified via `backend/tests/test_phase11_reasoning.py` and `frontend/src/components/ide/architecture-panel.test.tsx`.

---

## Part 13: Ibex Phase 13 — Advanced Cybersecurity, AI Security Intelligence & Autonomous Defensive Engineering

- **Architecture & Threat Model**: Added [docs/PHASE13_SECURITY_ARCHITECTURE.md](docs/PHASE13_SECURITY_ARCHITECTURE.md) mapping real repository layers, OWASP/ASVS/LLM/CWE/MITRE controls, normalized 0–100 risk scoring (separate from official CVSS), and Windows local isolation boundaries.
- **Modular Security Engine (`hermes/hermes/security/`)**: Built `knowledge_base.py`, `risk_scoring.py`, `sast_engine.py` (Python AST taint/data-flow, JS/TS rules, secret signatures, Dockerfile/Compose/GitHub Actions IaC scanner), `prompt_defense.py` (trust hierarchy & indirect injection neutralization + secret redaction), `supply_chain.py` (offline CVE advisories, npm lifecycle install-script audit, CycloneDX-Lite SBOM with `auto_upgrade_blocked=True`), `dast_engine.py` (authorized localhost/staging header/CORS/cookie/leak scanner), `agent_security.py` (12-permission agent matrix, revocation, `BehavioralTelemetryMonitor`, execution profiles), and `remediation_and_forensics.py` (`review_code_changes` gate, approval-gated remediation proposals, incident lifecycle, tamper-evident SHA-256 hash chain).
- **Hermes, Auth & Patch Integration (`hermes/hermes/agent.py`, `backend/app/auth/security.py`, `backend/app/routers/patches.py`)**: Enforced 12-permission & behavioral checks in `_run_tool_guarded`, isolated RAG/prompt contexts via `inspect_untrusted_content`, wired `review_code_changes` pre-completion/pre-apply security gates, and added RFC 6238 TOTP MFA helpers (`generate_totp_secret`, `verify_totp_code`).
- **Database, APIs & Security Center UI (`backend/app/models/ide.py`, `0009_phase13_cybersecurity.py`, `backend/app/routers/security.py`, `frontend/src/components/ide/security-center-panel.tsx`, `frontend/src/app/security/page.tsx`)**: Added `SecurityFindingRecord`, `SecurityIncidentRecord`, `SecurityPolicyRecord`, `SecurityScanRecord`, `UserSessionRecord`; mounted workspace-owned `/ide/workspaces/{id}/security/*` and `/ide/security/*` APIs; integrated `SecurityCenterPanel` into `ide-workbench.tsx` + `/security`; and verified via `backend/tests/test_phase13_security.py` and `frontend/src/components/ide/security-center-panel.test.tsx`.

---

## Part 14: Ibex Phase 14 & Phase 15 — Distributed Infrastructure & Next-Generation Human–AI Collaboration

- **Architecture & Spec**: Added [docs/PHASE14_15_INFRA_AND_COLLAB_ARCHITECTURE.md](docs/PHASE14_15_INFRA_AND_COLLAB_ARCHITECTURE.md).
- **Distributed Infra, Scheduling & Sync (`hermes/hermes/distributed.py`, `backend/app/routers/infrastructure.py`)**: Implemented 8 specialized agent pools (`planning`, `coding`, `testing`, `debugging`, `research`, `security`, `documentation`, `deployment`), hybrid workload scheduler (`schedule_workload` selecting `local`/`remote`/`cloud`/`distributed`/`deferred_background` under hard workspace cost limits), idempotent task queue + DLQ/retry APIs, authorized cloud environments gated by `SecurityPolicyRecord`, 3-way conflict-safe workspace sync (`detect_workspace_sync_conflicts`), and `InfrastructurePanel` (`frontend/src/components/ide/infrastructure-panel.tsx`, `/infra`, `ide-workbench.tsx`).
- **Next-Gen Collaboration, Voice, Multimodal & UX (`hermes/hermes/collaboration_ux.py`, `backend/app/routers/collaboration_ux.py`)**: Implemented voice intent resolution with confirmation guards on risky commands (`resolve_voice_command`), multimodal screenshot/architecture analysis (`analyze_multimodal_payload`), visual DAG downstream impact recomputation (`recompute_visual_plan_impact`), multimodal + voice controls in `AntigravityComposer`, persistent Notification Center in `AppShell`, and developer personalization/accessibility preferences (`PreferencesPanel` in `/settings`, `ide_user_preferences`).
- **Database Migration & Tests**: Added `DistributedWorkerRecord`, `DistributedTaskRecord`, `CloudEnvironmentRecord`, `WorkspaceBudgetRecord`, `PlatformEventRecord`, `UserPreferenceRecord` via [0010_phase14_15_infra_and_ux.py](file:///e:/Fox/backend/alembic/versions/0010_phase14_15_infra_and_ux.py), verified via `backend/tests/test_phase14_15_infra_and_collab.py` and `frontend/src/components/ide/infrastructure-panel.test.tsx`.
