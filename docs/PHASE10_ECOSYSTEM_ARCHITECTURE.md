# Ibex / Fox AI IDE — Phase 10 Global Ecosystem Architecture & Milestone 10.1 Plan

## 1. Repository & Phase 9 Reuse Assessment

- **Verified Existing Foundations**:
  - FastAPI backend with async SQLAlchemy (`0001`–`0006`), Next.js 15 + React 19 + BetterAuth BFF proxy, Redis Pub/Sub + NX run locks, Hermes P-E-C-V orchestration (`hermes/`), free-only `BackendRouterClient`, local agent sandbox (`local_agent`), Cognitive Memory (`6.1`), Agent Teams (`7.1`), Research Lab (`8.1`), and Multi-Tenant Organizations/Teams (`9.1`).
- **Phase 9 Marketplace Gap Found (Real Repo Check)**:
  - Phase 9 Milestone `9.1` (`ide_organizations`, `ide_org_members`, `ide_teams`, `ide_team_members`) is implemented, whereas Milestone `9.6` (Marketplace) is not implemented yet.
  - Therefore **Milestone 10.1** introduces the canonical `ExtensionRecord` (`ide_extensions`) and `ExtensionInstallationRecord` (`ide_extension_installations`) schema + SDK/Manifest Standard so Phase 9 Marketplace and Phase 10 Open Ecosystem share one registry cleanly with zero duplication.

## 2. Extension Manifest Standard (`ibex.extension.json`)

Required fields enforced by `ExtensionManifest` (Python Pydantic + TypeScript SDK validator):
- `extension_id`: reverse-domain / slug identifier (`^[a-z0-9][a-z0-9._-]{2,80}$`)
- `name`, `publisher`, `version` (strict SemVer `MAJOR.MINOR.PATCH`)
- `category`: `agent | tool | provider | code_analysis | testing | documentation | database | devops | browser | research | workflow | ui`
- `description`, `entrypoint` (relative workspace-safe path, rejecting `..` and absolute paths)
- `capabilities`, `dependencies`, `config_schema` (JSON Schema object)
- `permissions`: explicit scoped grants (`workspace:read`, `workspace:write`, `terminal:exec`, `network:egress`, `secrets:read`, `deployment:trigger`, `browser:control`, `memory:read`, `memory:write`, `mcp:tool`, `ui:panel`)
- `execution_environment`: `python_sandbox | node_sandbox | browser_sandbox | remote_mcp`
- `resource_limits`: `max_memory_mb`, `max_timeout_seconds`, `max_cpu_seconds`, `max_network_requests`
- `compatibility`: `min_ibex_version`, `supported_os`
- `integrity`: `sha256`, `signature`

## 3. Agent/Tool Interoperability & Permission / Threat Model

- **Risk Classification (`classify_extension_risk`)**:
  - `low`: read-only docs, UI panels, read-only inspection (`workspace:read`, `memory:read`, `ui:panel`).
  - `medium`: file writes, memory writes, browser DOM control, MCP read/safe tools (`workspace:write`, `browser:control`, `memory:write`, `mcp:tool`).
  - `high`: shell execution, external network egress, secret access, or deployment triggers (`terminal:exec`, `network:egress`, `secrets:read`, `deployment:trigger`) — always sets `requires_approval=True` and blocks installation unless explicit user consent is provided and audited in `SecurityAuditLog`.
- **Untrusted-by-Default & Anti-Spoofing**:
  - Signed digests verify integrity only—never implicit trust.
  - Static package checks flag unsafe constructs (`eval`, `exec`, `os.system`, undeclared `subprocess`, path traversal).
  - Tenant isolation enforces `tenancy.py` (`OrganizationMember` / `workspace` ownership) so private org extensions never leak across tenants.

## 4. Database, API & SDK Design (Milestones 10.1–10.9)

- **SDKs**: TypeScript SDK types & validator in `packages/ibex-extension-sdk/src/index.ts`; Python SDK, packager, signer, and validator in `hermes/hermes/extension_sdk.py`.
- **CLI Toolkit**: `hermes/hermes/extension_cli.py` registered in `hermes/pyproject.toml` as `ibex` (`ibex extension {init,validate,test,package,inspect}`).
- **DB & APIs**: `0007_phase10_extension_ecosystem.py` adds `ide_extensions` and `ide_extension_installations`; `/ide/extensions` router exposes catalog discovery, validation, publishing, and approval-gated installation/uninstall/toggle.
- **Milestones Map**: `10.1` Manifest/SDK/CLI *(current)* -> `10.2` Isolated Runtime Sandbox -> `10.3` External Agent & MCP Tool Interop -> `10.4` Full TypeScript/Python Client SDKs -> `10.5` OAuth/External Service Connectors -> `10.6` Workflow Templates -> `10.7` Developer Portal -> `10.8` Community & Quality Analytics -> `10.9` Production Readiness.
