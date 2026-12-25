# Fox AI IDE — Target Monorepo Architecture

## 1. High-Level Process Architecture

```text
+-----------------------------------------------------------------------+
| Electron Main Process (apps/desktop/electron)                         |
| - BrowserWindow & CSP, native dialogs, OS credential store            |
| - Strict IPC Router (Zod-validated)                                   |
| - Supervises agent-runtime child process & execution-worker           |
+------------------------+-----------------------------+----------------+
                         | contextBridge (Preload)     | stdio / IPC / WS RPC
+------------------------v-----------+     +-----------v----------------+
| Renderer UI (apps/desktop/renderer)|     | Agent Runtime Service      |
| - React + Vite + Tailwind + Zustand|     | (services/agent-runtime)   |
| - Monaco Editor + Terminal + Git   |     | - Orchestrator State Mach. |
| - Agent Activity & Approval Modal  |     | - Planner, Multi-Agent DAG |
+------------------------------------+     | - Model Router & Context   |
                                           | - SQLite + Drizzle DB      |
                                           +-----------+----------------+
                                                       | Policy-checked
                                           +-----------v----------------+
                                           | Execution Worker           |
                                           | (services/execution-worker)|
                                           | - Sandboxed FS, Git, PTY   |
                                           | - Playwright / ComputerUse |
                                           +----------------------------+
```

## 2. Monorepo Layout (`e:\Fox\fox-ai-ide\`)

```text
fox-ai-ide/
  package.json                 # pnpm workspace scripts & shared devDependencies
  pnpm-workspace.yaml
  tsconfig.base.json
  apps/
    desktop/
      electron/                # Electron main, IPC handlers, process supervisor, OS credentials
      preload/                 # Locked-down contextBridge API (nodeIntegration: false)
      renderer/                # Vite + React + Monaco + Tailwind + Zustand IDE interface
  services/
    agent-runtime/             # Orchestrator daemon + WebSocket / JSON-RPC server
    execution-worker/          # Isolated process for shell/PTY, tests, Playwright, desktop ops
  packages/
    shared-types/              # Zod schemas, state enums, IPC/RPC contracts
    database/                  # SQLite + Drizzle ORM schema, migrations, vector/index tables
    provider-adapters/         # Groq, Gemini, NVIDIA NIM, OpenRouter, Ollama unified interface
    model-router/              # Scoring (0.30Q + 0.25C + 0.20R + 0.15L + 0.10B) & fallback
    context-engine/            # Workspace indexer, TS Compiler API symbols, hybrid retrieval
    memory-engine/             # Project/task/decision/preference memory + secret redaction
    planner/                   # Dependency-aware DAG task decomposition & targeted replanning
    agent-core/                # State machine, orchestrator, 11 specialist agent profiles
    agent-scheduler/           # Parallel dependency scheduler + Git worktree isolation
    tool-runtime/              # Typed tool registry (fs, terminal, git, dev, browser, intel)
    permission-engine/         # 4-tier risk classifier (SAFE/MODERATE/HIGH/CRITICAL) + policy
    verification-engine/       # Syntax, tsc, lint, tests, build, diff, self-healing loop
    workspace-engine/          # Path sandbox, file tree, git ops, checkpoints, worktrees
    browser-engine/            # Playwright + CDP automation, console/network/DOM inspection
    computer-engine/           # Observe -> validate -> act -> observe + takeover gating
  tests/
    unit/
    integration/
    e2e/
    security/
    agent-evaluation/
  docs/
```

## 3. Non-Negotiable Security & Engineering Boundaries

- **Electron Renderer**: `contextIsolation: true`, `nodeIntegration: false`, `sandbox: true`, strict CSP, validated `ipcMain.handle` channels.
- **Credential Isolation**: API keys stored via OS credential storage (`safeStorage` in Electron / Windows DPAPI) or encrypted store referenced by ID — never passed to renderer state or persisted in plaintext SQLite rows.
- **Path & Command Policy**: Every file, Git, shell, browser, and computer-use tool validates arguments via Zod and `permission-engine` independently of LLM text.
- **Windows Native Compatibility**: SQLite layer supports pure-JS/WASM SQLite fallback if Windows Application Control blocks unsigned `.node` addons, while keeping Drizzle ORM identical across drivers.
