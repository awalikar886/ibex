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
