# Phase 13 — Advanced Cybersecurity, AI Security Intelligence & Autonomous Defensive Engineering

**Status**: Implemented  
**Target Stack**: Next.js 15 + React 19 + TypeScript (`frontend/`), Python FastAPI + SQLAlchemy + Alembic (`backend/`), Hermes Multi-Agent Engine (`hermes/hermes/security/`), Windows Python Local Agent (`local_agent/`).  
*(Note: Cloud AI reasoning in `hermes/` and `backend/` remains strictly separated from local workspace execution in `local_agent/` via authenticated WebSocket RPC, workspace sandboxing, and deterministic policy gates.)*

---

## 1. Existing Security Audit & Architecture Placement

| Layer | Existing Controls | Phase 13 Extensions |
| :--- | :--- | :--- |
| **Auth & Crypto** (`backend/app/auth/security.py`) | Fernet secret encryption, PBKDF2-SHA256 (`310,000` rounds), HS256 JWTs, HMAC-SHA256 BFF signing | Added RFC 6238 TOTP MFA (`generate_totp_secret`, `generate_totp_uri`, `verify_totp_code`) and `UserSessionRecord` session tracking & revocation |
| **Hermes Agents** (`hermes/hermes/agent.py`, `contracts.py`) | Per-role tool allowlists, `LoopDetector`, `assess_operation_risk`, workspace path validation | Added `hermes.security`: 12-permission RBAC/ABAC policy matrix, `PromptInjectionDefense` over untrusted RAG/tool outputs, behavioral anomaly correlation, and `review_code_changes` pre-apply security gate |
| **Local Execution** (`local_agent/agent/security.py`, `tools/shell.py`) | `PathSandbox` (symlink/junction check, NTFS ADS/reserved names, SHA256 TOCTOU checks), tiered shell allowlist, `build_sanitized_env`, Win32 Job Objects | Integrated execution security profiles (`strict_sandbox`, `standard_dev`, `isolated_audit`), explicit Windows Job Object / process boundary guarantees, and runtime incident alerting |
| **Supply Chain & Patches** (`hermes/dependency_intel.py`, `backend/app/routers/patches.py`) | Dependency pin/duplicate checks (`auto_upgrade_blocked=True`), staged patch preview/rollback | Added offline CVE advisory matching, npm/Python install-script risk detection, license compliance, lockfile integrity, CycloneDX-style SBOM generation, and automatic SAST/secret pre-scan on staged patches |
| **Observability & UI** (`backend/app/routers/intelligence.py`, `frontend/`) | `/ide/security/audit`, approval banners | Added dedicated `/ide/workspaces/{id}/security/*` APIs, tamper-evident hash-chained audit events (`prev_hash -> entry_hash`), and full `SecurityCenterPanel` in both IDE Workbench and `/security` |

---

## 2. Core Architecture Modules (`hermes/hermes/security/`)

1. **`knowledge_base.py`**: Structured defensive repository covering OWASP Top 10 (2021), OWASP API Security Top 10 (2023), OWASP LLM Top 10 (2025), OWASP ASVS L2 controls, CWE classifications, MITRE ATT&CK defensive mappings, and curated offline CVE advisories (`refresh_advisory_metadata`).
2. **`risk_scoring.py`**: Transparent 0–100 internal Ibex Risk Score (`severity_weight * exploitability * exposure * confidence * (1 - control_mitigation)`) with explicit human-readable factor breakdown. Never mislabeled as an official CVSS score.
3. **`sast_engine.py`**: AST + taint/data-flow + rule correlation engine scanning Python (`ast` parameter-to-sink tracking for SQLi, shell command injection, `eval`/`exec`, `pickle`/`yaml.load`, weak hashes, SSRF, unsafe file ops), JS/TS (`dangerouslySetInnerHTML`, `innerHTML`, `child_process.exec`, template SQL concatenation, SSRF), hardcoded secrets/keys, and Infrastructure/IaC (`Dockerfile`, `docker-compose`, Kubernetes manifests, GitHub Actions workflows, permissive `.env`/CORS).
4. **`prompt_defense.py`**: Trust-hierarchy enforcement (`system_policy > authenticated_user > workspace_code > retrieved_doc > tool_output > web_content`), direct/indirect prompt injection detection, secret leakage prevention, and untrusted tool-output isolation (`sanitize_untrusted_context`).
5. **`supply_chain.py`**: Package manifest & lockfile analyzer + CycloneDX-style SBOM generator + safe remediation patch proposals (`requires_approval=True`).
6. **`dast_engine.py`**: Controlled DAST analyzer scoped strictly to explicitly authorized localhost/127.0.0.1/staging URLs or captured HTTP response snapshots (security headers, cookies, CORS credentials, stack trace / debug exposure).
7. **`agent_security.py`**: Granular 12-permission policy engine (`file_read`, `file_write`, `file_delete`, `terminal_exec`, `package_install`, `network_access`, `db_access`, `env_access`, `browser_ops`, `external_api`, `git_ops`, `deploy_ops`), agent revocation, behavioral anomaly detection, and `SecurityIntelligenceEngine`.
8. **`remediation_and_forensics.py`**: Pre-apply `review_code_changes` pipeline, isolated autonomous remediation patch generator (with before/after preview, test requirement, and rollback metadata — never mutating security-critical infra unapproved), incident lifecycle management, and tamper-evident SHA-256 hash-chained forensic logs.

---

## 3. Windows Local Execution Isolation Notes

- Python `local_agent` enforces filesystem containment (`PathSandbox`) before every file or terminal operation, checking every path component for symlinks/junctions, alternate data streams (`:`), and Windows reserved device names.
- Shell commands run inside Win32 Job Objects (`KILL_ON_JOB_CLOSE` + memory limit) with sanitized environment variables (stripping `*SECRET*`, `*KEY*`, `*TOKEN*`, `*PASSWORD*`, `*DATABASE_URL*`).
- **Known OS Limitation**: Without Hyper-V / Windows Sandbox containers enabled on a host, Win32 Job Objects do not provide full kernel namespace/network isolation by themselves; therefore high-risk or network-capable commands ALWAYS trigger explicit human approval + `strict_sandbox` policy checks when untrusted workloads are detected.
