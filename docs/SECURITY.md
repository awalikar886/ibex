# Ibex Security Architecture & Production Deployment Guide

## 1. Production Configuration Validation (Fail-Closed)
When `APP_ENV` is set to `production`, `prod`, or `staging`, the backend enforces `Settings.validate_runtime_security()` at startup and refuses to boot if any of the following fail:
- `BACKEND_AUTH_SECRET`: Missing, `< 32` characters, or matching development defaults.
- `PROVIDER_ENCRYPTION_KEY`: Missing or invalid Fernet key (dev fallback key derivation from `BACKEND_AUTH_SECRET` is disabled in production).
- `HERMES_INTERNAL_SECRET`: Default/weak secret when `HERMES_EMBEDDED=false`.
- `DATABASE_URL`: Contains default `hermes_dev_password` or uses `sqlite` instead of PostgreSQL.
- `FRONTEND_ORIGIN` / `CORS_ORIGINS`: Empty or contains wildcard `*`.

On the Next.js frontend, `buildBackendAuthHeaders()` fails closed in `NODE_ENV=production` if `BACKEND_AUTH_SECRET` is unset, and `/api/ide/[...path]` rejects `..`, `.`, `\`, and null-byte path segments.

## 2. Authentication, JWT & Rate Limiting
- Supports signed BFF HMAC headers (`X-Hermes-User-ID`, `X-Hermes-TS`, `X-Hermes-Signature`) and HS256 JWT Bearer tokens (`iss`, `aud`, `iat`, `nbf`, `exp`, `jti`).
- Sliding-window rate limiting (`RATE_LIMIT_ENABLED=true`, Redis-backed with in-memory fallback) enforces tighter caps (`RATE_LIMIT_SENSITIVE_PER_MINUTE`) on mutating routes (`/ide/runs`, `/ide/providers`, `/ide/agents`, `/terminal/exec`, `/ide/ws-token`).
- Provider API keys and passwords are encrypted with Fernet at rest and masked by `redact_sensitive_text()` across logs and error responses.

## 3. Terminal Execution Policy & Windows Environment Limitations
`local_agent/agent/tools/shell.py` classifies commands via `evaluate_shell_command()`:
- **blocked**: Catastrophic OS commands (`rm -rf /`, `mkfs`, `format`, `reg delete`, `shutdown`, encoded PowerShell, `curl | bash`), disallowed binaries (`diskpart`, `bcdedit`, `vssadmin`, `cipher`, `runas`, `sudo`, etc.), and malformed quotes.
- **read_only**: Strictly allowlisted read-only commands (`git status/diff/log/branch/show`, `pwd`, `ls`, `dir`, `where`, `which`) with zero shell metacharacters. Executed directly without a shell when resolved to a `.exe`/POSIX binary.
- **safe_dev**: Strictly allowlisted test/lint tools (`pytest`, `vitest`, `ruff`, `mypy`, `tsc`, `eslint`, `python -m pytest|ruff|mypy`, `pnpm|npm|corepack test|lint|typecheck`) without shell chaining.
- **restricted / high_risk**: Runtime executors or chained shell commands requiring explicit user approval.

**Process & Environment Isolation**:
- Child processes receive `build_sanitized_env()`, stripping variables matching `*SECRET*`, `*KEY*`, `*TOKEN*`, `*PASSWORD*`, `*CREDENTIAL*`, `*AUTH*`, `DATABASE_URL`, and `DSN`.
- Streaming stdout/stderr caps (`max_output_bytes`) truncate noisy output mid-stream.
- On Windows, processes are placed in a Win32 Job Object (`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` and `JOB_OBJECT_LIMIT_PROCESS_MEMORY`) and terminated recursively via `taskkill /F /T /PID` on timeout or cancellation.
- **Windows Limitation**: Unlike Linux namespaces/cgroups, Windows Job Objects do not provide filesystem mount isolation (`chroot`/overlayfs) or CPU namespace isolation without containers/Hyper-V. Workspace isolation relies on `PathSandbox` checks plus Job Object memory/process-tree lifetime limits.

## 4. File-System Security
- `PathSandbox` enforces workspace-root containment, blocks `.git/` metadata edits, blocks Windows reserved device names (`CON`, `NUL`, etc.) and NTFS Alternate Data Streams (`:`), walks components to reject symlink/junction escapes outside the workspace, blocks `.env`/`.pem`/`.key`/`id_rsa`/`.npmrc` reads/searches/writes, and supports `read_only` workspace permissions.
- `write_file` and `apply_patch` use atomic temp-file + `os.replace` writes and optional `expected_sha256` optimistic locking to prevent TOCTOU overwrites. All file operations emit structured audit logs via `record_file_audit`.

## 5. Durable Execution & Operation-Bound Approvals
- `AgentRun` uses Redis distributed locks (`ibex:lock:run:{run_id}`), periodic DB/Redis leases, persistent control flags (`cancel_requested`), Redis follow-up queues, and startup `recover_interrupted_runs()`.
- `ApprovalRequest` computes a SHA-256 `operation_hash` over `{workspace_id, action_type, arguments}` so modified arguments can never reuse an unrelated approval, deduplicates identical pending requests, enforces expiration (`expires_at`), wakes across workers via Redis Pub/Sub + DB fallback, and writes `SecurityAuditLog` entries on every transition.
