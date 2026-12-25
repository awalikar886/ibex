# Ibex / Fox AI IDE — Phase 9 SaaS Architecture & Milestone 9.1 Plan

## 1. Current Architecture & Implementation Audit

- **Verified Implemented (Phases 1–4, Module 9, 6.1, 7.1, 8.1)**:
  - **Backend**: FastAPI (`backend/app/main.py`) with async SQLAlchemy (`sqlite+aiosqlite` dev/test, PostgreSQL + pgvector production), Alembic (`0001`–`0005`), Redis Pub/Sub + NX run locks, signed HMAC/JWT auth (`backend/app/auth/security.py`), free-only LLM router (`model_router.py`), Hermes brain + Phase 4–8 capabilities (`hermes/`), Windows Local Agent WS/RPC gateway (`agent_gateway.py`).
  - **Frontend**: Next.js 15 + React 19 + BetterAuth (`frontend/src/app/api/ide/[...path]/route.ts` forwarding signed `x-hermes-user-id` headers to FastAPI), AppShell (`/ide`, `/runs`, `/providers`, `/agents`, `/performance`, `/settings`).
- **Not Yet Implemented (from prior Phase specs)**:
  - Phase 5 (Multimodal/Computer-Use loop/Builder/Deploy), Phase 6.2–6.8 (Drift/Learning/Optimization/RBAC/Evals), Phase 7.2–7.9 (Distributed worker fleet/extensions), Phase 8.2–8.9 (Algorithm discovery/Experimentation/SciPy sandbox).

## 2. SaaS Readiness & Multi-Tenancy Security Gap Analysis

- **Identity & Tenancy Gap**: Currently every table (`IdeWorkspace`, `ProviderConfig`, `AgentRun`, `MemoryEntry`, `ApprovalRequest`) scopes purely by `user_id` (plus unused `IdeWorkspace.team_id`). No `Organization`, `OrganizationMember`, `Team`, `TeamMember`, role/permission matrix, or workspace-sharing across team members exists.
- **IDOR & Cross-Tenant Risks**:
  - Filtering by a client-supplied `organization_id` without server-side membership & role validation creates Insecure Direct Object Reference (IDOR) vulnerabilities.
  - Background workers, Redis Pub/Sub channels (`ide:workspace:{id}`), and `WorkspaceIntelligenceCache` need tenant-aware cache/lock key isolation (`scoped_redis_key`).
- **Control Plane vs Data Plane Boundary**:
  - **Control Plane**: Auth/IAM, Organizations, Teams, Subscriptions/Entitlements, Usage/Billing, API Keys/Webhooks, Governance Policies, Admin Console.
  - **Data Plane**: Hermes Orchestrator, RAG/Knowledge Graph (`pgvector`), Windows Local & Cloud Workers, Playwright Browser Verification, Free/Enterprise Model Router.
  - Both remain modular inside the FastAPI + `hermes` monolith initially (preserving single-user local IDE deployment) with clean service interfaces (`tenancy.py`) before any future service extraction.

## 3. Database & API Architecture Roadmap (Milestones 9.1–9.9)

- **DB Additions**: `0006_phase9_multitenant` adds `ide_organizations`, `ide_org_members`, `ide_teams`, `ide_team_members` plus nullable `organization_id` FKs (`ON DELETE SET NULL`) on `ide_workspaces`, `ide_agent_runs`, and `ide_memory_entries` so existing single-user local workspaces continue working seamlessly.
- **Milestone Dependency Map**:
  - `9.1 Multi-Tenant Foundation` *(current)* -> `9.2 Enterprise IAM & Custom Permissions` -> `9.3 SaaS Control Plane & Policies` -> `9.4 Billing & Entitlements` -> `9.5 Versioned API Keys & Webhooks` -> `9.6 Marketplace` -> `9.7 Cloud IaC/CI-CD` -> `9.8 Enterprise Admin Console & Cost Intelligence` -> `9.9 Global Multi-Region Placement & Onboarding`.
- **Infrastructure Baseline**: Existing `docker-compose.yml` (Postgres+pgvector, Redis), `backend/Dockerfile`, `frontend/Dockerfile`, and `.github/workflows/ci.yml`; later milestones (`9.7`/`9.9`) will extend these with health/readiness probes, backup scripts, and regional placement configs without removing zero-cost local execution.

## 4. Detailed Plan — Milestone 9.1 (Multi-Tenant Foundation)

1. Add `Organization`, `OrganizationMember`, `Team`, `TeamMember` + nullable `organization_id` on `IdeWorkspace`, `AgentRun`, `MemoryEntry` via [ide.py](file:///e:/Fox/backend/app/models/ide.py) and `backend/alembic/versions/0006_phase9_multitenant_foundation.py`.
2. Create [tenancy.py](file:///e:/Fox/backend/app/services/tenancy.py) enforcing membership (`404` across non-member orgs), role authorization (`403` on insufficient role, preventing self-escalation or sole-owner orphan states), `resolve_workspace_for_caller`, and `scoped_redis_key`.
3. Create [organizations.py](file:///e:/Fox/backend/app/routers/organizations.py) (`/ide/organizations/*`: org CRUD + soft delete, ownership transfer, member/role CRUD, team & team-member CRUD, safe personal-workspace migration) and update [workspaces.py](file:///e:/Fox/backend/app/routers/workspaces.py) to support optional `organization_id`/`team_id` without breaking local-only accounts.
4. Extend `/settings` ([settings/page.tsx](file:///e:/Fox/frontend/src/app/settings/page.tsx) + `org-workspace-manager.tsx`) with Organization & Team management UI.
5. Verify via `backend/tests/test_phase9_multitenant.py` (tenant A vs B isolation, IDOR rejection, ownership transfer, sole-owner guard, workspace migration, Alembic `0006`) + Vitest + full regression suite.
