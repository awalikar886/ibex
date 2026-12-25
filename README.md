# Ibex — Autonomous AI Software Engineering IDE

Ibex (Fox AI IDE) is a hybrid autonomous AI software engineering environment combining:

- **Web IDE Frontend (`frontend/`)**: Next.js 15, React 19, Tailwind CSS v4, Prisma + Better Auth, Antigravity-inspired 3-region workbench (`/ide`), run history (`/runs`), free AI provider registry (`/providers`), local agent pairing (`/agents`), and settings (`/settings`).
- **Control Plane (`backend/`)**: FastAPI, async SQLAlchemy ORM (PostgreSQL in production / SQLite in local dev), Alembic migrations, Redis Pub/Sub & distributed run locks, strict free-only model router, durable task coordinator, and cryptographic operation-bound approval engine.
- **Hermes AI Brain (`hermes/`)**: Independent orchestration engine featuring intent classification, AST + semantic hybrid codebase retrieval, DAG parallel scheduling, transactional patch validation/rollback, self-repair debugging, and Mermaid architecture visualizer.
- **Windows Local Agent (`local_agent/`)**: WebSocket RPC execution agent providing sandboxed workspace filesystem access, Git operations, and policy-gated terminal execution.
- **Desktop Standalone IDE (`fox-ai-ide/`)**: Electron + TypeScript + Monaco Editor + SQLite/Drizzle + OS DPAPI credential vault monorepo.

## Quick Start (Local Development)

1. **Infrastructure (PostgreSQL & Redis)**
   ```bash
   docker compose up -d
   ```
2. **Backend Control Plane**
   ```bash
   cp backend/.env.example backend/.env
   cd backend
   alembic upgrade head
   uvicorn app.main:app --host 127.0.0.1 --port 8000
   ```
3. **Frontend Web IDE**
   ```bash
   cp frontend/.env.example frontend/.env.local
   cd frontend
   pnpm install
   pnpm exec prisma generate
   pnpm dev
   ```
4. **Windows Local Agent**
   ```bash
   python -m agent.main pair --token <PAIRING_TOKEN> --url ws://127.0.0.1:8000/ws/agent --folder E:\YourRepo
   python -m agent.main start
   ```

## Security & Operations

See [docs/SECURITY.md](docs/SECURITY.md) for production startup requirements, terminal sandboxing tiers, file-system security rules, approval hash binding, and Windows environment isolation notes.

See [DEVELOPMENT.md](DEVELOPMENT.md) for architectural notes, Phase 1 hardening summary, and test verification records.
