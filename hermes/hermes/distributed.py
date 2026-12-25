"""Phase 14 Distributed Agent Pools, Workload Scheduler, Cost Intelligence, and Conflict-Safe Sync Engine."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
from typing import Any, Literal

AgentPoolRole = Literal[
    "planning",
    "coding",
    "testing",
    "debugging",
    "research",
    "security",
    "documentation",
    "deployment",
]

ALL_AGENT_POOLS: tuple[AgentPoolRole, ...] = (
    "planning",
    "coding",
    "testing",
    "debugging",
    "research",
    "security",
    "documentation",
    "deployment",
)

ExecutionLocation = Literal["local", "remote", "cloud", "distributed", "deferred_background"]


@dataclass
class WorkerSnapshot:
    worker_id: str
    worker_name: str
    pool_role: str
    execution_location: Literal["local", "remote", "cloud"]
    capabilities: list[str]
    cpu_pct: float
    ram_mb: int
    gpu_available: bool
    active_tasks: int
    max_concurrency: int
    latency_ms: float
    health_status: Literal["healthy", "degraded", "offline"] = "healthy"


@dataclass
class WorkloadScheduleDecision:
    allowed: bool
    execution_target: ExecutionLocation
    selected_worker_id: str | None
    selected_worker_name: str | None
    estimated_cost_usd: float
    estimated_tokens: int
    budget_remaining_usd: float
    reasons: list[str] = field(default_factory=list)
    blocked_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "execution_target": self.execution_target,
            "selected_worker_id": self.selected_worker_id,
            "selected_worker_name": self.selected_worker_name,
            "estimated_cost_usd": round(self.estimated_cost_usd, 6),
            "estimated_tokens": self.estimated_tokens,
            "budget_remaining_usd": round(self.budget_remaining_usd, 4),
            "reasons": self.reasons,
            "blocked_reason": self.blocked_reason,
        }


def estimate_workload_cost_usd(
    *,
    estimated_tokens: int,
    price_per_million_usd: float = 0.0,
    execution_target: str = "local",
    duration_minutes: float = 1.0,
) -> float:
    token_cost = (max(0, estimated_tokens) / 1_000_000.0) * max(0.0, price_per_million_usd)
    compute_cost = 0.002 * max(0.25, duration_minutes) if execution_target in ("cloud", "remote", "distributed") else 0.0
    return round(token_cost + compute_cost, 6)


def schedule_workload(
    *,
    pool_role: str,
    complexity_tier: str,
    priority: int,
    requires_gpu: bool = False,
    requires_local_fs: bool = False,
    estimated_tokens: int = 4000,
    price_per_million_usd: float = 0.0,
    deadline_seconds: int | None = None,
    workers: list[WorkerSnapshot] | None = None,
    monthly_limit_usd: float = 10.0,
    spent_usd: float = 0.0,
    hard_enforce_budget: bool = True,
) -> WorkloadScheduleDecision:
    """Deterministic hybrid scheduler obeying hard spending limits and resource constraints."""
    remaining = max(0.0, monthly_limit_usd - spent_usd)
    reasons: list[str] = []

    pool_workers = [
        w
        for w in (workers or [])
        if w.health_status != "offline"
        and (w.pool_role == pool_role or pool_role in w.capabilities)
        and w.active_tasks < max(1, w.max_concurrency)
    ]

    if requires_gpu:
        gpu_workers = [w for w in pool_workers if w.gpu_available]
        if gpu_workers:
            pool_workers = gpu_workers
            reasons.append("Filtered to GPU-capable healthy workers")

    # Sort healthy & least-loaded/lowest-latency workers first
    pool_workers.sort(
        key=lambda w: (
            0 if w.health_status == "healthy" else 1,
            w.active_tasks / max(1, w.max_concurrency),
            w.cpu_pct,
            w.latency_ms,
        )
    )

    chosen = pool_workers[0] if pool_workers else None

    if requires_local_fs:
        local_candidates = [w for w in pool_workers if w.execution_location == "local"]
        if local_candidates:
            chosen = local_candidates[0]
        target: ExecutionLocation = "local"
        reasons.append("Requires authorized local workspace filesystem -> pinned to local execution")
    elif complexity_tier == "critical" and len(pool_workers) >= 2:
        target = "distributed"
        reasons.append("Critical multi-step complexity -> allocated distributed pool execution")
    elif chosen is not None:
        target = "cloud" if chosen.execution_location == "cloud" else ("remote" if chosen.execution_location == "remote" else "local")
        reasons.append(f"Selected worker `{chosen.worker_name}` ({chosen.execution_location}, load={chosen.active_tasks}/{chosen.max_concurrency})")
    elif priority <= 30 or (deadline_seconds and deadline_seconds > 300):
        target = "deferred_background"
        reasons.append("Low urgency or relaxed deadline without idle workers -> queued as deferred_background")
    else:
        target = "local"
        reasons.append("Defaulted to local execution (no external cloud compute needed)")

    est_cost = estimate_workload_cost_usd(
        estimated_tokens=estimated_tokens,
        price_per_million_usd=price_per_million_usd,
        execution_target=target,
    )

    if hard_enforce_budget and est_cost > remaining + 1e-9:
        # Never bypass hard spending limits; degrade to $0 local execution only if possible or block
        if target in ("cloud", "remote", "distributed") and price_per_million_usd == 0.0:
            est_cost_local = 0.0
            if est_cost_local <= remaining:
                return WorkloadScheduleDecision(
                    allowed=True,
                    execution_target="local",
                    selected_worker_id=None,
                    selected_worker_name=None,
                    estimated_cost_usd=0.0,
                    estimated_tokens=estimated_tokens,
                    budget_remaining_usd=remaining,
                    reasons=[*reasons, "Cloud compute budget exhausted -> safely degraded to $0 local execution"],
                )
        return WorkloadScheduleDecision(
            allowed=False,
            execution_target=target,
            selected_worker_id=None,
            selected_worker_name=None,
            estimated_cost_usd=est_cost,
            estimated_tokens=estimated_tokens,
            budget_remaining_usd=remaining,
            reasons=reasons,
            blocked_reason=f"Hard budget cap reached: estimated cost ${est_cost:.4f} exceeds remaining ${remaining:.4f}.",
        )

    return WorkloadScheduleDecision(
        allowed=True,
        execution_target=target,
        selected_worker_id=chosen.worker_id if chosen else None,
        selected_worker_name=chosen.worker_name if chosen else None,
        estimated_cost_usd=est_cost,
        estimated_tokens=estimated_tokens,
        budget_remaining_usd=remaining,
        reasons=reasons,
    )


def detect_workspace_sync_conflicts(
    local_manifest: dict[str, str],
    remote_manifest: dict[str, str],
    base_manifest: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Three-way SHA-256 sync analysis so concurrent remote/local edits never overwrite user changes silently."""
    base = base_manifest or {}
    all_paths = sorted(set(local_manifest) | set(remote_manifest) | set(base))

    push_to_remote: list[str] = []
    pull_to_local: list[str] = []
    conflicts: list[dict[str, str]] = []
    in_sync: int = 0

    for p in all_paths:
        l_hash = local_manifest.get(p)
        r_hash = remote_manifest.get(p)
        b_hash = base.get(p)
        if l_hash == r_hash:
            in_sync += 1
            continue
        if b_hash is not None:
            local_changed = l_hash != b_hash
            remote_changed = r_hash != b_hash
            if local_changed and remote_changed:
                conflicts.append(
                    {
                        "path": p,
                        "reason": "Both local and remote modified file since common snapshot; manual merge/patch required.",
                        "local_hash": l_hash or "<deleted>",
                        "remote_hash": r_hash or "<deleted>",
                    }
                )
            elif local_changed:
                push_to_remote.append(p)
            else:
                pull_to_local.append(p)
        else:
            # No common base snapshot: treat diverging non-null hashes conservatively as conflict
            if l_hash and r_hash:
                conflicts.append(
                    {
                        "path": p,
                        "reason": "File differs between local and remote with no common base hash.",
                        "local_hash": l_hash,
                        "remote_hash": r_hash,
                    }
                )
            elif l_hash:
                push_to_remote.append(p)
            elif r_hash:
                pull_to_local.append(p)

    return {
        "has_conflicts": bool(conflicts),
        "in_sync_count": in_sync,
        "push_to_remote": push_to_remote,
        "pull_to_local": pull_to_local,
        "conflicts": conflicts,
        "safe_to_auto_sync": not bool(conflicts),
    }


def make_idempotency_key(workspace_id: str, title: str, pool_role: str) -> str:
    raw = f"{workspace_id}:{pool_role}:{title.strip()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]
