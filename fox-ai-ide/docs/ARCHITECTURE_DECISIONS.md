# Fox AI IDE — Architecture Decisions Log

## ADR-001: Preserve Existing Stack & Build New Monorepo in `e:\Fox\fox-ai-ide\`
- **Decision**: Keep the live Next.js + FastAPI + Hermes + Windows Local Agent application (`e:\Fox/{frontend,backend,hermes,local_agent}`) running and untouched; build the new unified Electron + TypeScript + Vite + Monaco + SQLite/Drizzle monorepo cleanly inside `e:\Fox\fox-ai-ide\`.
- **Rationale**: Zero downtime for the active workspace while enabling clean TypeScript monorepo architecture (`apps/`, `services/`, `packages/`, `tests/`, `docs/`).

## ADR-002: Independent Agent Runtime + Execution Worker Process Split
- **Decision**: Run orchestration/DB/LLM routing in `services/agent-runtime` and filesystem/PTY/Git/browser/OS tools in `services/execution-worker`, managed by Electron Main (`apps/desktop/electron`).
- **Rationale**: Matches observed process-isolation best practices (keeping heavy AI/indexing/execution off the Electron UI thread and enabling future remote worker execution without rewriting agent logic).

## ADR-003: Windows-Safe SQLite Driver Compatibility with Drizzle ORM
- **Decision**: Structure `@fox/database` on `drizzle-orm` with SQLite schema + versioned SQL migrations, supporting a Node native SQLite / pure-WASM `sql.js` driver strategy if Windows Application Control (WDAC) restricts unsigned `.node` binaries like `better-sqlite3` on local machines.
- **Rationale**: Earlier workspace diagnostics showed WDAC can block newly compiled `.node`/`.pyd` binaries inside arbitrary folders; abstracting the Drizzle client connection guarantees identical SQLite/Drizzle semantics across environments.

## ADR-004: Zod-Validated IPC & Tool Contracts
- **Decision**: Define all state machine statuses, events, tool inputs/outputs, and Electron IPC payloads as Zod schemas in `@fox/shared-types`.
- **Rationale**: Enforces compile-time TypeScript types plus runtime validation at every trust boundary (Renderer <-> Electron <-> Agent Runtime <-> Execution Worker <-> LLM tool calls).

## ADR-005: Pre-Execution Permission Gate Independent of LLM Output
- **Decision**: All tool executions pass through `@fox/permission-engine` deterministic path, command, URL, and 4-level risk rules (`SAFE`, `MODERATE`, `HIGH`, `CRITICAL`) regardless of LLM prompt context.
- **Rationale**: Prevents prompt injection or model hallucinations from triggering unapproved destructive mutations or credential exfiltration.
