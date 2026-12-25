# Existing Fox AI IDE — Project Audit (`e:\Fox`)

> Phase 0 inspection of the existing Fox AI IDE (`Hermes AI IDE`) codebase at `e:\Fox`.

## 1. Repository & Stack Inventory

The existing workspace at `e:\Fox` uses a 4-component hybrid web + local-agent architecture:

| Component | Path | Technology Stack | Verified Status |
| :--- | :--- | :--- | :--- |
| Web Frontend | `e:\Fox\frontend\` | Next.js `15.5.29`, React `19.1.10`, Tailwind CSS v4, Radix UI / ShadCN, Better Auth `1.7.17`, Prisma (`sqlite` / PostgreSQL) | Running live at `http://localhost:3107` (`tsc` & `eslint` clean, 7/7 Vitest pass) |
| Control Plane Backend | `e:\Fox\backend\` | Python `3.12`, FastAPI, SQLAlchemy `2.0.36` async (`aiosqlite` / `asyncpg`), Redis (`memory://` fallback), WebSockets, HMAC BFF auth, Fernet key encryption | Running live at `http://127.0.0.1:8000` |
| Hermes AI Orchestrator | `e:\Fox\hermes\` | Python modular package (`intelligence/`, `brain/`, `agents/`, `memory.py`, `patching.py`, `debugging.py`, `testing_engine.py`, `visualizer.py`) | Reusable architectural reference & live Python engine |
| Windows Local Agent | `e:\Fox\local_agent\` | Python WebSocket RPC client (`PathSandbox`, `files.py`, `search.py`, `shell.py`, `git_tools.py`, `watcher.py`, `web_tester.py` via Playwright) | Connected over `/ws/agent` |

## 2. Existing Provider, Routing & AI Capabilities

- **Providers Implemented (`backend/app/router_engine/`)**:
  - NVIDIA NIM (`nvidia_nim`), Google AI Studio Gemini (`gemini`), Groq (`groq`), OpenRouter (`openrouter` `:free` only), Cloudflare Workers AI (`cloudflare`), and local Ollama (`ollama`).
- **Routing Logic (`model_router.py`, `free_policy.py`)**:
  - Enforces verified `$0` cost invariant.
  - Weighted suitability scoring (`score_model_suitability`), `ProviderHealthMetric` latency EMA, exponential 429 cooldowns, and circuit breaking with zero retry on `ProviderPermanentError` (400/401/403/404).
- **Agent Intelligence (`hermes/`)**:
  - Project onboarding & SHA-256 fingerprinting (`onboarding.py`).
  - Python AST + JS/TS structural indexer + Tarjan cycle detection + 128-dim hashed-ngram vectors (`indexer.py`).
  - Hybrid retriever (`retrieval.py`), intent classification (`intent.py`), Kahn DAG wave scheduler (`dag_scheduler.py`), loop detection & completion verification (`algorithms.py`), multi-file syntax-checked transactional patching (`patching.py`), stack-trace RCA (`debugging.py`), and Mermaid diagramming (`visualizer.py`).

## 3. Existing Database, Auth & Security Assessment

- **Databases**: Dual SQLite databases (`frontend/prisma/hermes_auth.db` for Better Auth users/sessions; `backend/hermes_ide.db` for workspaces, local agents, provider configs, runs, messages, tool executions, approvals, quota, project snapshots, task checkpoints, memory entries, staged patches, provider health, and security audit logs).
- **Authentication & Encryption**: HMAC-signed `x-hermes-*` headers between Next.js BFF (`/api/ide/[...path]`) and FastAPI; Fernet symmetric encryption for stored API keys; short-lived signed WebSocket tickets (`/api/ide/ws-token`).
- **Local Filesystem Sandbox**: `PathSandbox` resolves workspace roots against user-authorized folders and blocks traversal and direct `.git` internal metadata access.

## 4. Weaknesses, Duplication & Target Migration Considerations

1. **Multi-Language Operational Friction**: Splitting the desktop IDE across Node/Next.js + Python FastAPI + Python Hermes + separate Windows Local Agent complicates packaging, installer distribution, Electron native IPC, Monaco Editor IntelliSense, and `node-pty` terminal sessions.
2. **Legacy Unused Frontend Dependencies (`frontend/package.json`)**: Still contains leftover unused packages (`mediabunny`, `stripe`, `@posthog/*`, `@napi-rs/canvas`, `build:fx-core` script) alongside unneeded legacy Prisma migration files.
3. **Browser-Hosted Editor Limitations**: Current `CodeEditor` (`frontend/src/components/ide/code-editor.tsx`) is a textarea/pre-based viewer without full Monaco Language Server Protocol integration, hover diagnostics, inline AI edits, or `node-pty` PTY streaming.
4. **Windows Native Binary Environment Constraint**: Windows Application Control (WDAC) on this workstation blocks unapproved newly compiled `.pyd`/`.node`/`.exe` binaries inside arbitrary folders unless using pure-JS/system-trusted runtimes or explicitly permitted builds — an important factor when selecting Electron/SQLite drivers (`sql.js` / WASM or bundled Node SQLite vs unsigned `.node` builds).
5. **Preserve Existing Live Stack**: Per project agreement, `e:\Fox/{frontend,backend,hermes,local_agent}` remains intact and operational while the new unified **Electron + TypeScript + Vite + Monaco + SQLite/Drizzle** monorepo is built cleanly inside `e:\Fox\fox-ai-ide\`.
