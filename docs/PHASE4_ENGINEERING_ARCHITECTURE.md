# Ibex / Fox AI IDE — Phase 4 Autonomous Software Engineering Architecture

This document captures the verified Phase 4 audit and design extending Phases 1–3 (`HermesOrchestrator`, `CodebaseIndex`, `CodeKnowledgeGraph`, `HybridRetriever`, `BackendRouterClient`, `ProjectMemoryManager`, and `approval_service`).

## 1. Existing Baseline Audit Summary

- **Test Engine (`hermes/hermes/testing_engine.py`)**: Currently provides `discover_test_files`, `prioritize_tests`, and `build_requirement_test_plan`. Lacks AST branch/signature analysis, duplicate-test detection, boundary/negative/property test synthesis, and execution coverage/delta tracking.
- **Debugging Engine (`hermes/hermes/debugging.py`)**: Provides `parse_stack_trace` and exception classification. Needs multi-candidate root-cause ranking, dependency-aware GraphRAG impact expansion, minimal patch scoring, repair history tracking, and bounded escalation.
- **Refactoring & Code Quality**: No AST refactoring analyzer existed yet for duplicate code blocks, high cyclomatic complexity, oversized classes/modules, unused imports, or behavior-preserving targeted patches.
- **Architecture Advisor**: `hermes/hermes/intelligence/architecture.py` generates structural diagrams; needs deep coupling/cohesion scoring, API-to-DB boundary tracing via `CodeKnowledgeGraph`, risk scoring, and concrete file/symbol recommendations.
- **Smart Task Scheduling (`hermes/hermes/brain/dag_scheduler.py`)**: Already provides `DAGNode`, `compute_critical_path`, `topological_waves`, `schedule_ready_batches` with target-file conflict gating. Needs priority + resource-weight scheduling budgets, scheduling overhead telemetry, and conflict merge awareness.
- **Long-Term Memory (`hermes/hermes/memory.py`)**: Supports semantic retrieval, provenance, versioning, and conflict resolution. Needs explicit expiration (`expires_at`), `refactoring_history` category, and repository-state precedence guarantees.
- **Git Tools (`local_agent/agent/tools/git_tools.py` & `backend/app/services/approval_service.py`)**: Provides sandboxed `git_status`, `git_diff`, and `git_commit` (behind `high`-risk `ApprovalRequest` bound by SHA-256 `compute_operation_hash`). Missing an intelligence layer (`git_intelligence.py`) to explain diffs, summarize commits, analyze branch impact, flag risky edits/missing tests, and explain merge conflicts without mutating uncommitted user work.
- **Multi-Model Debate / Perf / Docs / Dependency / Regression**: Not yet modularized into dedicated verified engines wired to Hermes and existing Workbench tabs.

## 2. Windows `.venv` Runtime Constraints

Verified packages in `e:\Fox\.venv`: `pytest 9.2.0`, `pytest-asyncio 1.5.0`. `pytest-cov`, `pip-audit`, and `radon` are not installed, and unsigned native extensions face Windows Application Control. Therefore all Phase 4 AST static analysis, cyclomatic complexity scoring, duplicate-AST detection, `trace`-based line execution measurement, lockfile/manifest auditing, and Mermaid generation use pure Python stdlib (`ast`, `difflib`, `trace`, `tokenize`, `json`, `tomllib`, `re`) with optional gated subprocess execution (`pytest`, `npm audit --json`).

## 3. Phase 4 Module Map

1. **Module 1 — `hermes/hermes/testing_engine.py`**: AST symbol/branch extraction, duplicate test detection, unit/boundary/negative/property test generation, `trace`/pytest delta measurement.
2. **Module 2 — `hermes/hermes/debugging.py`**: Multi-candidate root-cause diagnosis, GraphRAG blast-radius integration, minimal candidate patch scoring, repair history loop guard.
3. **Module 3 — `hermes/hermes/refactoring.py`**: AST duplicate detection, cyclomatic complexity, oversized classes/modules, unused imports, circular imports, behavior-preserving patch synthesis + before/after verification.
4. **Module 4 — `hermes/hermes/architecture_advisor.py`**: Coupling/cohesion metrics, circular dependency report, API-to-DB graph tracing, risk findings referencing actual files/symbols, Mermaid architecture diagrams.
5. **Module 5 — `hermes/hermes/brain/dag_scheduler.py`**: Resource-weight/priority-aware `schedule_ready_batches`, `scheduling_overhead_ms` measurement, critical path metrics.
6. **Module 6 — `hermes/hermes/memory.py`**: Expiration (`expires_at`), `refactoring_history` memory kind, active codebase state validation.
7. **Module 7 — `hermes/hermes/git_intelligence.py`**: Read-only Git diff explanation, commit history summary, branch change analysis, missing-test detector, commit message suggester, conflict marker explainer, strictly gated mutating suggestions.
8. **Module 8 — `hermes/hermes/debate.py`**: Optional complexity-gated multi-model free-tier code debate with `ReviewerAgent` evaluation, token/latency budgets, and test/evidence tie-breaking.
9. **Module 9 — `hermes/hermes/performance_agent.py`**: Static bottleneck scanner + repeatable before/after timing harness requiring measured speedup before claiming optimization.
10. **Module 10 — `hermes/hermes/doc_agent.py`**: Verified README, API endpoint, DB schema, module/function doc generator and stale-doc detector.
11. **Module 11 — `hermes/hermes/dependency_intel.py`**: Metadata parser for `pyproject.toml`, `requirements*.txt`, `package.json`, `pnpm-lock.yaml`, `package-lock.json` plus optional audit checks; never auto-upgrades production dependencies without approval.
12. **Module 12 — `hermes/hermes/regression_engine.py`**: Graph-guided affected-test selection, baseline comparison separating pre-existing failures from newly introduced regressions, API/perf/security delta checks.
13. **Module 13 & 14 — Unified Workflow & Frontend**: Role-scoped tool schemas in `hermes/agents/contracts.py` & `hermes/prompts.py`, orchestrator helpers in `hermes/agent.py`, API router `backend/app/routers/engineering.py` (workspace-owned, approval-safe), extended seamlessly inside `ArchitecturePanel` & `DiffViewer` in `frontend/src/components/ide/ide-workbench.tsx`.

## 4. Measured Benchmark Results (`benchmark_phase4_engineering.py`)

Evaluated on the deterministic fixture workspace (`src/auth.py`, `tests/test_auth.py`, `README.md`, `requirements.txt`, 12-node DAG):

| Metric | Baseline | Phase 4 |
|---|---:|---:|
| Synthesized boundary/property/negative cases | 0 | 12 |
| Duplicate test cases skipped cleanly | No guard | 1 |
| Test-generation latency (ms) | 0.03 | 2.39 |
| Refactoring smells detected (`unused_imports` / `duplicates`) | 0 (0 / 0) | 4 (3 / 1) |
| Refactoring analysis latency (ms) | — | 3.58 |
| Regression isolation (`pre_existing` vs `new`) | `False` | `True` (1 pre-existing, 1 new) |
| Dependency issues detected (`auto_upgrade_blocked=True`) | 0 | 2 |
| Stale documentation references detected | 0 | 1 |
| 12-node DAG scheduling latency (ms) | 0.12 | 0.14 |
