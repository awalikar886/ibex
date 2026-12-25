# Phase 14 & Phase 15 Architecture — Distributed AI Infrastructure & Next-Generation Human–AI Collaboration

**Status**: Implemented across `hermes/`, `backend/`, `local_agent/`, and `frontend/`  
**Foundation Preserved**: Next.js 15 + React 19 TypeScript frontend, Python FastAPI + SQLAlchemy + Alembic + Redis backend, Hermes multi-agent orchestrator, Windows Python Local Agent, and Phase 13 deterministic security boundaries.

---

## Phase 14 — Distributed Computing, Scheduling, Inference & Cost Governance

1. **Distributed Agent Pools (`hermes/hermes/distributed.py`)**:
   - Supports 8 specialized pools: `planning`, `coding`, `testing`, `debugging`, `research`, `security`, `documentation`, `deployment`.
   - Workers track live CPU %, RAM MB, GPU availability, latency ms, active load, capabilities, and heartbeat status (`healthy | degraded | offline`).
2. **Hybrid Deterministic + AI-Safe Workload Scheduler (`schedule_workload`)**:
   - Evaluates priority, complexity tier, GPU/RAM pressure, network latency, estimated tokens/cost, deadlines, and remaining budget to route between `local`, `remote`, `cloud`, `distributed`, and `deferred_background`.
   - Enforces hard workspace budget limits (`hard_enforce=True`) and Phase 13 security policy gates; AI workload estimates never override financial caps or security policies.
3. **Distributed Task Queue & Idempotency**:
   - Enforces workspace-scoped idempotency keys (`uq_ide_dist_task_ws_idem`), priority ordering, bounded retries with exponential backoff, Dead-Letter Queue (`dlq`), cancellation, and restart recovery.
4. **Model Performance Intelligence & Request Deduplication**:
   - Aggregates TTFT, tokens/sec, success rate, timeout rate, and cost estimates per model; generates task-aligned recommendations without violating free-tier/budget constraints.
5. **Cloud Execution Environments & Workspace Conflict-Safe Sync**:
   - Isolated remote workspace containers/runtimes gated by Phase 13 `SecurityPolicyRecord` (`isolated_audit` blocks write/exec; `strict_sandbox` requires approval).
   - Optimistic SHA-256 manifest comparison detects conflicting edits (`conflict`) so user-authored files are never silently overwritten.
6. **Typed Event Bus & Persistence (`ide_platform_events`)**:
   - Bridges `event_bus.publish(...)` (WebSocket + Redis Pub/Sub) with persisted schema-versioned events, filtering, replay, and DLQ tracking.

---

## Phase 15 — Next-Generation Human–AI Collaboration & IDE Experience

1. **Unified Workspace & Infrastructure Operations (`frontend/src/components/ide/infrastructure-panel.tsx`, `/infra`)**:
   - Live workbench tab + dedicated `/infra` view for worker pools, scheduler, queue/DLQ, cloud environments, cost budget caps, and event replay.
2. **Interactive Visual Planner & Downstream Impact Recomputation (`/ide/workspaces/{id}/planner/recompute`)**:
   - Allows inspecting DAG tasks, changing dependencies/priorities/assignees, recomputing topological waves + critical paths (`dag_scheduler.py`), and highlighting impacted downstream tasks before execution.
3. **Multimodal & Voice-First Workflows (`/ide/workspaces/{id}/multimodal-analyze`, `/ide/workspaces/{id}/voice-command`)**:
   - Supports screenshot/diagram analysis with mime/size validation and structured UI/error findings, plus Web Speech / transcript voice intent resolution enforcing explicit user confirmation for high-risk actions (`delete`, `deploy`, `commit`, `shell`).
4. **Personalization, Accessibility & Notification Center (`ide_user_preferences`, `ide_platform_events`)**:
   - Persists explicit language/framework/style/model/theme/accessibility settings (`font_size`, `high_contrast`, `reduced_motion`) via `GET/PUT /ide/preferences`.
   - Adds persistent priority-filtered Notification Center in `AppShell`, expanded `⌘K` Command Palette shortcuts, and high-contrast / reduced-motion document attributes.
