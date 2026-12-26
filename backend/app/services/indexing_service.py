from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from sqlalchemy import delete, func, select

from app.db import get_session_factory
from app.models import (
    CodeChunkRecord,
    IdeWorkspace,
    IndexingJobRecord,
    KnowledgeGraphEdge,
    KnowledgeGraphNode,
)
from app.observability import log_event
from app.services.agent_gateway import agent_gateway
from app.services.event_bus import event_bus
from app.services.vector_store import vector_store
from app.telemetry import PerformanceSpan, telemetry_store
from hermes.intelligence.cache import get_or_update_cached_index, intelligence_cache
from hermes.intelligence.embeddings import get_embedding_backend
from hermes.intelligence.onboarding import is_sensitive_file

_ACTIVE_INDEX_TASKS: dict[str, asyncio.Task[None]] = {}
_WORKSPACE_LOCKS: dict[str, asyncio.Lock] = {}


async def sync_workspace_intelligence(
    *,
    workspace_id: str,
    user_id: str,
    root_path: str,
    agent_id: str | None = None,
    trigger: str = "manual",
    embedding_model: str = "Xenova/bge-small-en-v1.5",
    force_rescan: bool = False,
) -> dict[str, Any]:
    """Incrementally parses AST, generates neural embeddings, persists pgvector/SQLite chunks + Knowledge Graph."""
    lock = _WORKSPACE_LOCKS.setdefault(workspace_id, asyncio.Lock())
    async with lock:
        started_perf = asyncio.get_running_loop().time()
        factory = get_session_factory()
        root = Path(root_path)
        use_agent_scan = bool(agent_id and agent_gateway.is_online(agent_id))
        if not use_agent_scan and (not root.exists() or not root.is_dir()):
            raise FileNotFoundError(f"Workspace directory not accessible: {root_path}")

        async with factory() as db:
            job = IndexingJobRecord(
                workspace_id=workspace_id,
                user_id=user_id,
                status="running",
                trigger=trigger,
                embedding_model=embedding_model,
                started_at=datetime.now(timezone.utc),
            )
            db.add(job)
            await db.commit()
            await db.refresh(job)
            job_id = job.id

        try:
            backend = get_embedding_backend(embedding_model)

            if use_agent_scan and agent_id:
                known_hashes = (
                    {} if force_rescan else intelligence_cache.get_known_hashes(workspace_id, root_path)
                )
                if not known_hashes and not force_rescan:
                    async with factory() as db:
                        rows = (
                            await db.execute(
                                select(CodeChunkRecord.file_path, CodeChunkRecord.content_hash).where(
                                    CodeChunkRecord.workspace_id == workspace_id
                                )
                            )
                        ).all()
                        for fp, chash in rows:
                            if fp and chash and fp not in known_hashes:
                                known_hashes[str(fp)] = str(chash)

                scan_res = await agent_gateway.call_tool(
                    agent_id,
                    "scan_manifest",
                    {"root_path": root_path, "known_hashes": known_hashes},
                    timeout=60.0,
                )
                manifest = [
                    item
                    for item in (scan_res.get("manifest") or [])
                    if isinstance(item, dict)
                    and item.get("path")
                    and not is_sensitive_file(str(item["path"]))
                ]
                changed_paths = [
                    str(item["path"])
                    for item in manifest
                    if force_rescan or known_hashes.get(str(item["path"])) != str(item.get("sha256") or "")
                ]
                uploaded_files: dict[str, str] = {}
                if changed_paths:
                    batch_res = await agent_gateway.call_tool(
                        agent_id,
                        "read_files_batch",
                        {"root_path": root_path, "paths": changed_paths},
                        timeout=60.0,
                    )
                    for fitem in batch_res.get("files") or []:
                        if isinstance(fitem, dict) and fitem.get("path") and not is_sensitive_file(str(fitem["path"])):
                            uploaded_files[str(fitem["path"])] = str(fitem.get("content") or "")

                def _run_agent_manifest_indexing() -> tuple[Any, Any]:
                    idx, _ = intelligence_cache.update_index_from_agent_manifest(
                        workspace_id,
                        root_path,
                        manifest=manifest,
                        uploaded_files=uploaded_files,
                        embedding_model=backend.model_id,
                    )
                    kg = intelligence_cache.get_or_build_graph(
                        workspace_id,
                        root_path,
                        index=idx,
                        onboarding={},
                        force=force_rescan or idx.last_changes.get("updated", 0) > 0,
                    )
                    return idx, kg

                idx, kg = await asyncio.to_thread(_run_agent_manifest_indexing)
            else:
                def _run_cpu_indexing() -> tuple[Any, dict[str, Any], Any]:
                    idx, _hit = get_or_update_cached_index(
                        workspace_id,
                        root,
                        force_rescan=force_rescan,
                        embedding_model=backend.model_id,
                    )
                    overview, _ = intelligence_cache.get_or_update_onboarding(workspace_id, root, force=force_rescan)
                    kg = intelligence_cache.get_or_build_graph(
                        workspace_id,
                        root,
                        index=idx,
                        onboarding=overview,
                        force=force_rescan or idx.last_changes.get("updated", 0) > 0,
                    )
                    return idx, overview, kg

                # Run synchronous AST + ONNX encoding off the event loop so HTTP requests never stall
                idx, _overview, kg = await asyncio.to_thread(_run_cpu_indexing)

            changes = idx.last_changes
            removed_and_renamed_old = list(changes.get("removed") or []) + [
                r["from"] for r in (changes.get("renamed") or [])
            ]
            # First run or forced rescan persists all chunks; incremental only persists added/modified/renamed files
            if force_rescan or idx.version <= 1:
                chunks_to_store = idx.all_chunks()
            else:
                changed_paths = (
                    set(changes.get("added") or ())
                    | set(changes.get("modified") or ())
                    | {r["to"] for r in (changes.get("renamed") or ())}
                )
                chunks_to_store = [
                    ch for fp in changed_paths for ch in idx.chunks_by_file.get(fp, ())
                ]

            async with factory() as db:
                vec_res = await vector_store.upsert_chunks(
                    db,
                    workspace_id=workspace_id,
                    user_id=user_id,
                    chunks=chunks_to_store,
                    embedding_model=backend.model_id,
                    embedding_version=backend.version,
                    removed_files=removed_and_renamed_old,
                )

                # Sync Knowledge Graph entities & relationships for this workspace
                await db.execute(delete(KnowledgeGraphEdge).where(KnowledgeGraphEdge.workspace_id == workspace_id))
                await db.execute(delete(KnowledgeGraphNode).where(KnowledgeGraphNode.workspace_id == workspace_id))
                for node in kg.nodes.values():
                    db.add(
                        KnowledgeGraphNode(
                            workspace_id=workspace_id,
                            user_id=user_id,
                            node_key=node.key,
                            entity_type=node.entity_type,
                            name=node.name[:240],
                            file_path=node.file_path,
                            metadata_json=node.metadata,
                        )
                    )
                for edge in kg.edges:
                    db.add(
                        KnowledgeGraphEdge(
                            workspace_id=workspace_id,
                            user_id=user_id,
                            src_key=edge.src_key,
                            dst_key=edge.dst_key,
                            rel_type=edge.rel_type,
                            is_direct=edge.is_direct,
                            evidence=edge.evidence[:500],
                            confidence=edge.confidence,
                        )
                    )

                job_row = await db.get(IndexingJobRecord, job_id)
                total_chunks = await db.scalar(
                    select(func.count()).select_from(CodeChunkRecord).where(CodeChunkRecord.workspace_id == workspace_id)
                )
                if job_row:
                    job_row.status = "completed"
                    job_row.embedding_model = backend.model_id
                    job_row.embedding_version = backend.version
                    job_row.index_version = idx.version
                    job_row.files_total = len(idx.file_hashes)
                    job_row.files_updated = int(len(chunks_to_store) > 0) and (
                        len(changes.get("added") or ()) + len(changes.get("modified") or ()) + len(changes.get("renamed") or ())
                    )
                    job_row.files_removed = len(removed_and_renamed_old)
                    job_row.chunks_total = int(total_chunks or len(idx.all_chunks()))
                    job_row.graph_nodes = len(kg.nodes)
                    job_row.graph_edges = len(kg.edges)
                    job_row.completed_at = datetime.now(timezone.utc)
                await db.commit()

            dur_ms = (asyncio.get_running_loop().time() - started_perf) * 1000.0
            telemetry_store.record_span(
                PerformanceSpan(
                    category="rag",
                    name=f"sync_workspace:{trigger}",
                    duration_ms=dur_ms,
                    model_id=backend.model_id,
                    metadata={
                        "workspace_id": workspace_id,
                        "files_total": len(idx.file_hashes),
                        "chunks_upserted": vec_res["upserted"],
                        "chunks_deleted": vec_res["deleted"],
                        "graph_nodes": len(kg.nodes),
                        "graph_edges": len(kg.edges),
                    },
                )
            )
            payload = {
                "job_id": job_id,
                "status": "completed",
                "workspace_id": workspace_id,
                "embedding_model": backend.model_id,
                "embedding_is_neural": backend.is_neural,
                "index_version": idx.version,
                "files_total": len(idx.file_hashes),
                "chunks_upserted": vec_res["upserted"],
                "chunks_deleted": vec_res["deleted"],
                "graph_nodes": len(kg.nodes),
                "graph_edges": len(kg.edges),
                "duration_ms": round(dur_ms, 2),
                "changes": changes,
            }
            await event_bus.publish(f"ide:workspace:{workspace_id}", {"type": "index_updated", **payload})
            return payload
        except Exception as exc:
            async with factory() as db:
                job_row = await db.get(IndexingJobRecord, job_id)
                if job_row:
                    job_row.status = "failed"
                    job_row.error_message = str(exc)[:1000]
                    job_row.completed_at = datetime.now(timezone.utc)
                    await db.commit()
            log_event("warning", "Workspace indexing failed", workspace_id=workspace_id, error=str(exc))
            raise


def schedule_background_indexing(
    *,
    workspace_id: str,
    user_id: str,
    root_path: str,
    agent_id: str | None = None,
    trigger: str = "watcher",
    embedding_model: str = "Xenova/bge-small-en-v1.5",
) -> None:
    existing = _ACTIVE_INDEX_TASKS.get(workspace_id)
    if existing and not existing.done():
        return

    async def _runner() -> None:
        try:
            await sync_workspace_intelligence(
                workspace_id=workspace_id,
                user_id=user_id,
                root_path=root_path,
                agent_id=agent_id,
                trigger=trigger,
                embedding_model=embedding_model,
            )
        except Exception:
            pass
        finally:
            _ACTIVE_INDEX_TASKS.pop(workspace_id, None)

    _ACTIVE_INDEX_TASKS[workspace_id] = asyncio.create_task(_runner())


async def recover_stalled_indexing_jobs() -> list[str]:
    """Marks interrupted indexing jobs on startup and schedules non-blocking re-sync if accessible."""
    factory = get_session_factory()
    recovered: list[str] = []
    async with factory() as db:
        stalled = (
            await db.scalars(
                select(IndexingJobRecord).where(IndexingJobRecord.status.in_(("queued", "running")))
            )
        ).all()
        for job in stalled:
            job.status = "failed"
            job.error_message = "Interrupted by backend restart; queued for incremental recovery."
            job.completed_at = datetime.now(timezone.utc)
            recovered.append(job.id)
            ws = await db.get(IdeWorkspace, job.workspace_id)
            if ws and (Path(ws.root_path).exists() or (ws.agent_id and agent_gateway.is_online(ws.agent_id))):
                schedule_background_indexing(
                    workspace_id=ws.id,
                    user_id=ws.user_id,
                    root_path=ws.root_path,
                    agent_id=ws.agent_id,
                    trigger="startup_recovery",
                    embedding_model=job.embedding_model or "Xenova/bge-small-en-v1.5",
                )
        if stalled:
            await db.commit()
    return recovered
