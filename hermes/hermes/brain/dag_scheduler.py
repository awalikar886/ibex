from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
import time
from typing import Any, Literal

from hermes.brain.intent import AgentRole
from hermes.types import Capability

DAGStatus = Literal["pending", "in_progress", "done", "failed", "skipped"]


@dataclass
class DAGNode:
    id: str
    title: str
    description: str
    agent_role: AgentRole = "coding"
    capability: Capability = "coding"
    depends_on: list[str] = field(default_factory=list)
    target_files: list[str] = field(default_factory=list)
    status: DAGStatus = "pending"
    priority: int = 100
    resource_weight: float = 1.0
    critical_path_depth: int = 0
    parent_task_id: str | None = None
    retries: int = 0
    max_retries: int = 1
    permissions_required: list[str] = field(default_factory=list)
    verification_criteria: list[str] = field(default_factory=list)
    result: dict[str, Any] | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "agent_role": self.agent_role,
            "capability": self.capability,
            "depends_on": list(self.depends_on),
            "target_files": list(self.target_files),
            "status": self.status,
            "priority": self.priority,
            "resource_weight": self.resource_weight,
            "critical_path_depth": self.critical_path_depth,
            "parent_task_id": self.parent_task_id,
            "permissions_required": list(self.permissions_required),
            "verification_criteria": list(self.verification_criteria),
            "error": self.error,
        }


def detect_dag_cycle(nodes: list[DAGNode]) -> bool:
    id_set = {n.id for n in nodes}
    indegree = {n.id: 0 for n in nodes}
    adj: dict[str, list[str]] = {n.id: [] for n in nodes}
    for n in nodes:
        for dep in n.depends_on:
            if dep in id_set and dep != n.id:
                adj[dep].append(n.id)
                indegree[n.id] += 1
            elif dep == n.id:
                return True

    q = deque([nid for nid, deg in indegree.items() if deg == 0])
    visited = 0
    while q:
        cur = q.popleft()
        visited += 1
        for nxt in adj[cur]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                q.append(nxt)
    return visited != len(nodes)


def compute_critical_path(nodes: list[DAGNode]) -> list[str]:
    """Calculates downstream critical-path depth per node and returns node IDs on the longest path."""
    if not nodes or detect_dag_cycle(nodes):
        return []
    by_id = {n.id: n for n in nodes}
    adj: dict[str, list[str]] = {n.id: [] for n in nodes}
    indegree = {n.id: 0 for n in nodes}
    for n in nodes:
        for dep in n.depends_on:
            if dep in by_id:
                adj[dep].append(n.id)
                indegree[n.id] += 1

    # Reverse topological pass to compute longest remaining chain from each node
    topo: list[str] = []
    q = deque([nid for nid, deg in indegree.items() if deg == 0])
    while q:
        cur = q.popleft()
        topo.append(cur)
        for nxt in adj[cur]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                q.append(nxt)

    dist: dict[str, int] = {n.id: 1 for n in nodes}
    next_hop: dict[str, str | None] = {n.id: None for n in nodes}
    for nid in reversed(topo):
        best_child_len = 0
        best_child: str | None = None
        for child_id in adj[nid]:
            if dist[child_id] > best_child_len:
                best_child_len = dist[child_id]
                best_child = child_id
        dist[nid] = 1 + best_child_len
        next_hop[nid] = best_child
        by_id[nid].critical_path_depth = dist[nid]

    if not dist:
        return []
    start = max(dist.keys(), key=lambda k: dist[k])
    path: list[str] = []
    cur: str | None = start
    while cur is not None:
        path.append(cur)
        cur = next_hop[cur]
    return path


def topological_waves(nodes: list[DAGNode]) -> list[list[DAGNode]]:
    """Kahn's topological sort grouped into dependency waves. Rejects cycles."""
    if not nodes:
        return []
    if detect_dag_cycle(nodes):
        raise ValueError("Task dependency graph contains a cycle.")
    compute_critical_path(nodes)

    by_id = {n.id: n for n in nodes}
    indegree = {n.id: 0 for n in nodes}
    adj: dict[str, list[str]] = {n.id: [] for n in nodes}

    for n in nodes:
        for dep in n.depends_on:
            if dep in by_id:
                adj[dep].append(n.id)
                indegree[n.id] += 1

    waves: list[list[DAGNode]] = []
    ready = sorted(
        [by_id[nid] for nid, deg in indegree.items() if deg == 0],
        key=lambda x: (-x.critical_path_depth, -x.priority, x.id),
    )
    while ready:
        waves.append(ready)
        next_ready: list[DAGNode] = []
        for cur in ready:
            for nxt_id in adj[cur.id]:
                indegree[nxt_id] -= 1
                if indegree[nxt_id] == 0:
                    next_ready.append(by_id[nxt_id])
        ready = sorted(next_ready, key=lambda x: (-x.critical_path_depth, -x.priority, x.id))
    return waves


def schedule_ready_batches(
    nodes: list[DAGNode],
    max_concurrency: int = 3,
    *,
    max_resource_weight: float | None = None,
) -> list[DAGNode]:
    """Selects pending nodes ordered by critical-path depth, priority & resource budget whose deps are done and target_files don't conflict."""
    by_id = {n.id: n for n in nodes}
    active_nodes = [n for n in nodes if n.status == "in_progress"]
    active_files: set[str] = {
        f
        for n in active_nodes
        for f in n.target_files
    }
    used_weight = sum(n.resource_weight for n in active_nodes)

    candidates = [
        n
        for n in nodes
        if n.status == "pending"
        and all(dep in by_id and by_id[dep].status == "done" for dep in n.depends_on if dep in by_id)
    ]
    candidates.sort(key=lambda x: (-x.critical_path_depth, -x.priority, x.id))

    batch: list[DAGNode] = []
    for n in candidates:
        if len(batch) >= max_concurrency:
            break
        node_files = set(n.target_files)
        if node_files and (node_files & active_files):
            continue
        if max_resource_weight is not None and batch and (used_weight + n.resource_weight) > max_resource_weight:
            continue
        batch.append(n)
        active_files.update(node_files)
        used_weight += n.resource_weight
    return batch


class DAGExecutor:
    """Executes DAG subtasks concurrently where safe, preserving dependency order, retries, file locks, and resource budgets."""

    def __init__(self, max_concurrency: int = 3, max_resource_weight: float = 4.0) -> None:
        self.max_concurrency = max(1, max_concurrency)
        self.max_resource_weight = max(1.0, max_resource_weight)
        self.last_scheduling_metrics: dict[str, Any] = {}

    async def execute(
        self,
        nodes: list[DAGNode],
        run_node: Callable[[DAGNode], Awaitable[dict[str, Any]]],
        *,
        on_update: Callable[[list[DAGNode]], Awaitable[None]] | None = None,
        check_control: Callable[[], Awaitable[None]] | None = None,
    ) -> list[DAGNode]:
        if detect_dag_cycle(nodes):
            raise ValueError("Cannot execute cyclic task DAG.")
        t_sched0 = time.perf_counter()
        critical_path = compute_critical_path(nodes)
        scheduling_ms = (time.perf_counter() - t_sched0) * 1000.0
        waves_executed = 0

        while any(n.status == "pending" for n in nodes):
            if check_control:
                await check_control()

            # Propagate failures transitively so dependent tasks are skipped without deadlock
            by_id = {n.id: n for n in nodes}
            changed_skip = True
            any_skipped = False
            while changed_skip:
                changed_skip = False
                for n in nodes:
                    if n.status == "pending" and any(
                        dep in by_id and by_id[dep].status in ("failed", "skipped")
                        for dep in n.depends_on
                    ):
                        n.status = "skipped"
                        n.error = "Skipped because upstream dependency failed."
                        changed_skip = True
                        any_skipped = True
            if any_skipped and on_update:
                await on_update(nodes)

            t_b0 = time.perf_counter()
            batch = schedule_ready_batches(
                nodes,
                max_concurrency=self.max_concurrency,
                max_resource_weight=self.max_resource_weight,
            )
            scheduling_ms += (time.perf_counter() - t_b0) * 1000.0
            if not batch:
                break
            waves_executed += 1

            for n in batch:
                n.status = "in_progress"
            if on_update:
                await on_update(nodes)

            async def _run_one(node: DAGNode) -> None:
                while True:
                    try:
                        node.result = await run_node(node)
                        node.status = "done"
                        return
                    except Exception as exc:
                        if str(exc) == "RUN_STOPPED":
                            raise
                        if node.retries < node.max_retries:
                            node.retries += 1
                            await asyncio.sleep(0.05)
                            continue
                        node.status = "failed"
                        node.error = str(exc)
                        return

            await asyncio.gather(*(_run_one(n) for n in batch))
            if on_update:
                await on_update(nodes)

        self.last_scheduling_metrics = {
            "node_count": len(nodes),
            "critical_path": critical_path,
            "waves_executed": waves_executed,
            "scheduling_overhead_ms": round(scheduling_ms, 3),
        }
        return nodes
