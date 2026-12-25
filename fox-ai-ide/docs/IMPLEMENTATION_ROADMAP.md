# Fox AI IDE — Implementation Roadmap

## Phase 0 — Project Audit & Planning (Current)
- Inspect `e:\Fox` existing Fox AI IDE stack and Antigravity (`v2.35.1`) Electron package layout.
- Publish `PROJECT_AUDIT.md`, `ANTIGRAVITY_ARCHITECTURE_ANALYSIS.md`, `FEATURE_GAP_ANALYSIS.md`, `FOX_IDE_ARCHITECTURE.md`, `IMPLEMENTATION_ROADMAP.md`, `IMPLEMENTATION_STATUS.md`, and `ARCHITECTURE_DECISIONS.md`.

## Phase 1 — Monorepo Foundation, Desktop Shell & Persistence
- Initialize pnpm monorepo (`pnpm-workspace.yaml`, `tsconfig.base.json`, `vitest.config.ts`).
- Build `@fox/shared-types`, `@fox/database` (all 16 SQLite Drizzle tables + append-only `task_events`), `@fox/workspace-engine` (sandboxed path validation, tree, read/write/patch, git basics).
- Build `apps/desktop` (Electron main + strict preload + Vite/React/Tailwind/Zustand + Monaco Editor), opening local projects cleanly and persisting workspaces in SQLite.
- **Acceptance**: Workspace CRUD, file explorer, Monaco editing/saving, and SQLite persistence tested cleanly via Vitest + TypeScript compilation.

## Phase 2 — Multi-Model AI Infrastructure
- Build `@fox/provider-adapters` (Groq, Google Gemini, NVIDIA NIM, OpenRouter, Ollama + streaming, tool calling, structured JSON, health checks, cancellation).
- Build `@fox/model-router` implementing `0.30 Quality + 0.25 Capability + 0.20 Reliability + 0.15 Latency + 0.10 Budget` scoring, error-aware fallback, and UI selector + secure key vault.

## Phase 3 — Agent Intelligence Engine
- Build `@fox/permission-engine` (4-tier risk classification + workspace grants).
- Build `@fox/tool-runtime` (Zod-typed fs, terminal, git, dev, browser, intel tools) & `services/execution-worker`.
- Build `@fox/planner` (dependency DAG + selective replanner) and `@fox/agent-core` state machine (`QUEUED` -> `COMPLETED`, restart recovery) + `services/agent-runtime`.

## Phase 4 — Context Engine
- Build `@fox/context-engine`: TypeScript Compiler API + AST indexer, import graph, hybrid retrieval (`35% keyword + 30% semantic + 20% dependency + 15% freshness`), `.env`/secret exclusion, token budgeting, and request provenance tracking.

## Phase 5 — Autonomous Coding Engine
- Minimal targeted patch engine, diff preview, conflict detection, Git checkpoints, and live approval UI.

## Phase 6 — Verification & Self-Healing Engine
- Build `@fox/verification-engine`: syntax, `tsc`, lint, unit/integration tests, build check, Git diff inspection, requirement coverage, and bounded 3-attempt self-healing loop.

## Phase 7 — Multi-Agent System & Worktree Isolation
- Implement 11 specialized agent contracts + `@fox/agent-scheduler` parallel runner using isolated `git worktree` sandboxes, conflict detection, and integration review.

## Phase 8 — Browser Automation, Computer-Use, Memory & Advanced IDE Features
- Build `@fox/browser-engine` (Playwright + CDP), `@fox/computer-engine` (observe/act/observe + human takeover), `@fox/memory-engine`, MCP client integration, Task Replay, Custom Agent Builder, Workflow Automation, Knowledge Graph, and comprehensive end-to-end/security/evaluation suites.
