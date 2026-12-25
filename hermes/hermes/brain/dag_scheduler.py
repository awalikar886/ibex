from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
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


def topological_waves(nodes: list[DAGNode]) -> list[list[DAGNode]]:
    """Kahn's topological sort grouped into dependency waves. Rejects cycles."""
    if not nodes:
        return []
    if detect_dag_cycle(nodes):
        raise ValueError("Task dependency graph contains a cycle.")

    by_id = {n.id: n for n in nodes}
    indegree = {n.id: 0 for n in nodes}
    adj: dict[str, list[str]] = {n.id: [] for n in nodes}

    for n in nodes:
        for dep in n.depends_on:
            if dep in by_id:
                adj[dep].append(n.id)
                indegree[n.id] += 1

    waves: list[list[DAGNode]] = []
    ready = [by_id[nid] for nid, deg in indegree.items() if deg == 0]
    while ready:
        waves.append(ready)
        next_ready: list[DAGNode] = []
        for cur in ready:
            for nxt_id in adj[cur.id]:
                indegree[nxt_id] -= 1
                if indegree[nxt_id] == 0:
                    next_ready.append(by_id[nxt_id])
        ready = next_ready
    return waves


def schedule_ready_batches(
    nodes: list[DAGNode],
    max_concurrency: int = 3,
) -> list[DAGNode]:
    """Selects pending nodes whose deps are done AND have no overlapping target_files."""
    by_id = {n.id: n for n in nodes}
    active_files: set[str] = {
        f
        for n in nodes
        if n.status == "in_progress"
        for f in n.target_files
    }

    batch: list[DAGNode] = []
    for n in nodes:
        if len(batch) >= max_concurrency:
            break
        if n.status != "pending":
            continue
        deps_ok = all(
            dep in by_id and by_id[dep].status == "done"
            for dep in n.depends_on
            if dep in by_id
        )
        if not deps_ok:
            continue
        node_files = set(n.target_files)
        if node_files and (node_files & active_files):
            # Shared-file modification conflict -> serialize safely!
            continue
        batch.append(n)
        active_files.update(node_files)
    return batch


class DAGExecutor:
    """Executes DAG subtasks concurrently where safe, preserving dependency order and file locking."""

    def __init__(self, max_concurrency: int = 3) -> None:
        self.max_concurrency = max(1, max_concurrency)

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

        while any(n.status == "pending" for n in nodes):
            if check_control:
                await check_control()

            # Mark dependents of failed nodes as skipped so execution doesn't deadlock
            by_id = {n.id: n for n in nodes}
            changed_skip = False
            for n in nodes:
                if n.status == "pending" and any(
                    dep in by_id and by_id[dep].status in ("failed", "skipped")
                    for dep in n.depends_on
                ):
                    n.status = "skipped"
                    n.error = "Skipped because upstream dependency failed."
                    changed_skip = True
            if changed_skip and on_update:
                await on_update(nodes)

            batch = schedule_ready_batches(nodes, max_concurrency=self.max_concurrency)
            if not batch:
                break

            for n in batch:
                n.status = "in_progress"
            if on_update:
                await on_update(nodes)

            async def _run_one(node: DAGNode) -> None:
                try:
                    node.result = await run_node(node)
                    node.status = "done"
                except Exception as exc:
                    if str(exc) == "RUN_STOPPED":
                        raise
                    node.status = "failed"
                    node.error = str(exc)

            await asyncio.gather(*(_run_one(n) for n in batch))
            if on_update:
                await on_update(nodes)

        return nodes
