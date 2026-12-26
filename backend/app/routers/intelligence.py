from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import time
from typing import Any
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.security import AuthenticatedCaller, require_caller
from app.db import get_db
from app.models import (
    CodeChunkRecord,
    IdeWorkspace,
    IndexingJobRecord,
    KnowledgeGraphEdge,
    KnowledgeGraphNode,
    MemoryEntry,
    MemoryRelationship,
    ProjectSnapshot,
    SecurityAuditLog,
)
from app.routers.workspaces import resolve_workspace_and_agent
from app.services.agent_gateway import agent_gateway
from app.services.indexing_service import schedule_background_indexing, sync_workspace_intelligence
from app.services.tenancy import authorize_mutation
from app.services.vector_store import vector_store
from app.telemetry import PerformanceSpan, telemetry_store
from hermes.intelligence import (
    ContextBuilder,
    HybridRetriever,
    get_embedding_backend,
    get_or_update_cached_index,
    get_reranker_backend,
    intelligence_cache,
    onboard_project,
)
from hermes.memory import (
    VALID_CATEGORIES,
    VALID_LAYERS,
    ProjectMemoryManager,
    content_digest,
    default_layer_for_category,
    redact_secrets,
)
from hermes.visualizer import generate_architecture_mermaid

router = APIRouter(prefix="/ide", tags=["intelligence"])


class HybridSearchIn(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    focus_files: list[str] = Field(default_factory=list)
    token_budget: int = Field(default=6000, ge=500, le=32000)
    top_k: int = Field(default=12, ge=1, le=30)
    mode: str = Field(default="hybrid_graph")  # lexical | semantic | hybrid | hybrid_graph
    language: str | None = Field(default=None, max_length=40)
    symbol_type: str | None = Field(default=None, max_length=40)
    use_reranker: bool = False
    embedding_model: str | None = Field(default=None, max_length=120)


class IndexSyncIn(BaseModel):
    background: bool = False
    force: bool = False
    embedding_model: str = Field(default="Xenova/bge-small-en-v1.5", max_length=120)


class GraphImpactIn(BaseModel):
    target_files: list[str] = Field(min_length=1)
    max_hops: int = Field(default=3, ge=1, le=5)


class ContextPackageIn(BaseModel):
    user_request: str = Field(min_length=1, max_length=4000)
    focus_files: list[str] = Field(default_factory=list)
    token_budget: int = Field(default=5000, ge=800, le=32000)
    top_k: int = Field(default=10, ge=1, le=24)
    use_reranker: bool = False
    embedding_model: str | None = Field(default=None, max_length=120)


class BrowserTestIn(BaseModel):
    url: str = Field(min_length=7, max_length=500)
    routes: list[str] = Field(default_factory=lambda: ["/"])
    actions: list[dict[str, Any]] = Field(default_factory=list)
    check_mobile: bool = True


class MemoryCreateIn(BaseModel):
    tier: str = Field(default="project")
    memory_layer: str | None = Field(default=None)
    category: str = Field(default="decision")
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=4000)
    source_files: list[str] = Field(default_factory=list)
    importance: float = Field(default=1.0, ge=0.1, le=3.0)
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    verified_fact: bool = False
    provenance: str = Field(default="user", max_length=120)
    expires_in_hours: float | None = Field(default=None, gt=0.0, le=8760.0)
    metadata: dict[str, Any] = Field(default_factory=dict)


class MemoryCorrectIn(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=4000)
    verified_fact: bool = True


async def _get_owned_workspace(workspace_id: str, user_id: str, db: AsyncSession) -> IdeWorkspace:
    ws = await db.scalar(
        select(IdeWorkspace).where(
            IdeWorkspace.id == workspace_id,
            IdeWorkspace.user_id == user_id,
        )
    )
    if not ws:
        raise HTTPException(status_code=404, detail="Workspace not found")
    return ws


async def _build_or_load_snapshot(
    ws: IdeWorkspace,
    db: AsyncSession,
    *,
    force: bool = False,
) -> ProjectSnapshot:
    snap = await db.scalar(select(ProjectSnapshot).where(ProjectSnapshot.workspace_id == ws.id))
    root = Path(ws.root_path)
    if not root.exists() or not root.is_dir():
        if snap:
            return snap
        raise HTTPException(status_code=400, detail="Workspace directory not accessible locally for indexing.")

    prev = (
        {"fingerprint": snap.fingerprint, "overview": snap.overview_json}
        if snap
        else None
    )
    started = time.perf_counter()
    overview = onboard_project(root, previous_snapshot=prev, force=force)
    if snap and overview.get("incremental_hit") and snap.mermaid_diagrams_json:
        telemetry_store.record_cache(True)
        telemetry_store.record_span(
            PerformanceSpan(
                category="rag",
                name="onboarding_snapshot",
                duration_ms=(time.perf_counter() - started) * 1000.0,
                metadata={"workspace_id": ws.id, "cache_hit": True},
            )
        )
        return snap

    telemetry_store.record_cache(False)
    idx, _idx_hit = get_or_update_cached_index(ws.id, root, force_rescan=force)
    dep_graph = idx.dependency_graph_summary()
    mermaid_data = generate_architecture_mermaid(overview, idx)
    telemetry_store.record_span(
        PerformanceSpan(
            category="rag",
            name="onboarding_index",
            duration_ms=(time.perf_counter() - started) * 1000.0,
            metadata={"workspace_id": ws.id, "cache_hit": False, "chunks": len(idx.all_chunks())},
        )
    )

    # Strip large per-file hash blob from stored JSON summary while keeping fingerprint
    stored_overview = dict(overview)
    stored_overview.pop("file_hashes", None)

    if not snap:
        snap = ProjectSnapshot(
            workspace_id=ws.id,
            user_id=ws.user_id,
            fingerprint=overview["fingerprint"],
            overview_json=stored_overview,
            dependency_graph_json=dep_graph,
            mermaid_diagrams_json=mermaid_data,
        )
        db.add(snap)
    else:
        snap.fingerprint = overview["fingerprint"]
        snap.overview_json = stored_overview
        snap.dependency_graph_json = dep_graph
        snap.mermaid_diagrams_json = mermaid_data
        snap.updated_at = datetime.now(timezone.utc)

    await db.commit()
    await db.refresh(snap)
    return snap


@router.get("/workspaces/{workspace_id}/onboarding")
async def get_workspace_onboarding(
    workspace_id: str,
    force: bool = Query(default=False),
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = await _get_owned_workspace(workspace_id, caller.user_id, db)
    snap = await _build_or_load_snapshot(ws, db, force=force)
    return {
        "workspace_id": ws.id,
        "fingerprint": snap.fingerprint,
        "overview": snap.overview_json,
        "dependency_graph": {
            "node_count": (snap.dependency_graph_json or {}).get("node_count", 0),
            "edge_count": (snap.dependency_graph_json or {}).get("edge_count", 0),
            "circular_dependencies": (snap.dependency_graph_json or {}).get("circular_dependencies", []),
        },
        "updated_at": snap.updated_at,
    }


@router.get("/workspaces/{workspace_id}/architecture")
async def get_workspace_architecture(
    workspace_id: str,
    refresh: bool = Query(default=False),
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = await _get_owned_workspace(workspace_id, caller.user_id, db)
    snap = await _build_or_load_snapshot(ws, db, force=refresh)
    return {
        "workspace_id": ws.id,
        "fingerprint": snap.fingerprint,
        **(snap.mermaid_diagrams_json or {}),
        "updated_at": snap.updated_at,
    }


@router.post("/workspaces/{workspace_id}/search-hybrid")
async def search_workspace_hybrid(
    workspace_id: str,
    body: HybridSearchIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = (await authorize_mutation(caller, db, workspace_id=workspace_id)).workspace
    assert ws is not None
    root = Path(ws.root_path)
    agent_online = bool(ws.agent_id and agent_gateway.is_online(ws.agent_id))
    if not agent_online and not root.exists():
        raise HTTPException(status_code=400, detail="Workspace directory not accessible")
    started = time.perf_counter()
    emb_model = body.embedding_model or "Xenova/bge-small-en-v1.5"
    idx, idx_hit = get_or_update_cached_index(ws.id, root, embedding_model=emb_model if body.mode != "lexical" else None)
    overview, _ = intelligence_cache.get_or_update_onboarding(ws.id, root)
    kg = intelligence_cache.get_or_build_graph(ws.id, root, index=idx, onboarding=overview)
    reranker = get_reranker_backend() if body.use_reranker else None
    retriever = HybridRetriever(idx, knowledge_graph=kg, reranker_backend=reranker)
    res = retriever.search(
        body.query,
        focus_files=body.focus_files,
        token_budget=body.token_budget,
        top_k=body.top_k,
        language=body.language,
        symbol_type=body.symbol_type,
        use_reranker=body.use_reranker,
        mode=body.mode,
    )

    # Also query persisted vector store when populated so DB vector hits are tracked
    if body.mode != "lexical" and idx.embedding_backend is not None:
        try:
            qvec = get_embedding_backend(emb_model).embed_queries([body.query])[0]
            db_hits = await vector_store.similarity_search(
                db,
                workspace_id=ws.id,
                query_vector=qvec,
                embedding_model=res.get("embedding_model") or emb_model,
                top_k=min(10, body.top_k),
                language=body.language,
                symbol_type=body.symbol_type,
            )
            res["vector_store_hits"] = len(db_hits)
        except Exception:
            res["vector_store_hits"] = 0

    query_hit = bool(res.get("cache_hit", False))
    telemetry_store.record_cache(query_hit or idx_hit)
    telemetry_store.record_span(
        PerformanceSpan(
            category="rag",
            name="hybrid_search",
            duration_ms=(time.perf_counter() - started) * 1000.0,
            model_id=res.get("embedding_model"),
            metadata={"workspace_id": ws.id, "cache_hit": query_hit, "hits": len(res.get("hits", [])), "mode": body.mode},
        )
    )
    return res


@router.post("/workspaces/{workspace_id}/index/sync")
async def sync_workspace_index_endpoint(
    workspace_id: str,
    body: IndexSyncIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = (await authorize_mutation(caller, db, workspace_id=workspace_id)).workspace
    assert ws is not None
    root = Path(ws.root_path)
    agent_online = bool(ws.agent_id and agent_gateway.is_online(ws.agent_id))
    if not agent_online and not root.exists():
        raise HTTPException(status_code=400, detail="Workspace directory not accessible")
    if body.background:
        schedule_background_indexing(
            workspace_id=ws.id,
            user_id=caller.user_id,
            root_path=ws.root_path,
            agent_id=ws.agent_id,
            trigger="manual_async",
            embedding_model=body.embedding_model,
        )
        return {"status": "queued", "workspace_id": ws.id, "embedding_model": body.embedding_model}
    return await sync_workspace_intelligence(
        workspace_id=ws.id,
        user_id=caller.user_id,
        root_path=ws.root_path,
        agent_id=ws.agent_id,
        trigger="manual",
        embedding_model=body.embedding_model,
        force_rescan=body.force,
    )


@router.get("/workspaces/{workspace_id}/index/status")
async def get_workspace_index_status(
    workspace_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = await _get_owned_workspace(workspace_id, caller.user_id, db)
    latest_job = await db.scalar(
        select(IndexingJobRecord)
        .where(IndexingJobRecord.workspace_id == ws.id)
        .order_by(IndexingJobRecord.created_at.desc())
    )
    chunk_count = await db.scalar(
        select(func.count()).select_from(CodeChunkRecord).where(CodeChunkRecord.workspace_id == ws.id)
    )
    node_count = await db.scalar(
        select(func.count()).select_from(KnowledgeGraphNode).where(KnowledgeGraphNode.workspace_id == ws.id)
    )
    edge_count = await db.scalar(
        select(func.count()).select_from(KnowledgeGraphEdge).where(KnowledgeGraphEdge.workspace_id == ws.id)
    )
    return {
        "workspace_id": ws.id,
        "persisted_chunks": int(chunk_count or 0),
        "persisted_kg_nodes": int(node_count or 0),
        "persisted_kg_edges": int(edge_count or 0),
        "latest_job": (
            {
                "id": latest_job.id,
                "status": latest_job.status,
                "trigger": latest_job.trigger,
                "embedding_model": latest_job.embedding_model,
                "embedding_version": latest_job.embedding_version,
                "index_version": latest_job.index_version,
                "files_total": latest_job.files_total,
                "files_updated": latest_job.files_updated,
                "files_removed": latest_job.files_removed,
                "chunks_total": latest_job.chunks_total,
                "graph_nodes": latest_job.graph_nodes,
                "graph_edges": latest_job.graph_edges,
                "error_message": latest_job.error_message,
                "completed_at": latest_job.completed_at,
            }
            if latest_job
            else None
        ),
    }


@router.post("/workspaces/{workspace_id}/graph/impact")
async def analyze_workspace_graph_impact(
    workspace_id: str,
    body: GraphImpactIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = (await authorize_mutation(caller, db, workspace_id=workspace_id)).workspace
    assert ws is not None
    root = Path(ws.root_path)
    agent_online = bool(ws.agent_id and agent_gateway.is_online(ws.agent_id))
    if not agent_online and not root.exists():
        raise HTTPException(status_code=400, detail="Workspace directory not accessible")
    idx, _ = get_or_update_cached_index(ws.id, root)
    overview, _ = intelligence_cache.get_or_update_onboarding(ws.id, root)
    kg = intelligence_cache.get_or_build_graph(ws.id, root, index=idx, onboarding=overview)
    return kg.impact_analysis(body.target_files, max_hops=body.max_hops)


@router.get("/workspaces/{workspace_id}/graph/summary")
async def get_workspace_graph_summary(
    workspace_id: str,
    symbol: str | None = Query(default=None),
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = await _get_owned_workspace(workspace_id, caller.user_id, db)
    root = Path(ws.root_path)
    agent_online = bool(ws.agent_id and agent_gateway.is_online(ws.agent_id))
    if not agent_online and not root.exists():
        raise HTTPException(status_code=400, detail="Workspace directory not accessible")
    idx, _ = get_or_update_cached_index(ws.id, root)
    overview, _ = intelligence_cache.get_or_update_onboarding(ws.id, root)
    kg = intelligence_cache.get_or_build_graph(ws.id, root, index=idx, onboarding=overview)
    out = {"workspace_id": ws.id, **kg.summary()}
    if symbol:
        out["related_symbols"] = kg.related_symbols(symbol)
    return out


@router.post("/workspaces/{workspace_id}/context-package")
async def build_workspace_context_package(
    workspace_id: str,
    body: ContextPackageIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = (await authorize_mutation(caller, db, workspace_id=workspace_id)).workspace
    assert ws is not None
    root = Path(ws.root_path)
    agent_online = bool(ws.agent_id and agent_gateway.is_online(ws.agent_id))
    if not agent_online and not root.exists():
        raise HTTPException(status_code=400, detail="Workspace directory not accessible")
    emb_model = body.embedding_model or "Xenova/bge-small-en-v1.5"
    idx, _ = get_or_update_cached_index(ws.id, root, embedding_model=emb_model)
    overview, _ = intelligence_cache.get_or_update_onboarding(ws.id, root)
    kg = intelligence_cache.get_or_build_graph(ws.id, root, index=idx, onboarding=overview)
    reranker = get_reranker_backend() if body.use_reranker else None
    retriever = HybridRetriever(idx, knowledge_graph=kg, reranker_backend=reranker)
    mem_rows = (
        await db.scalars(
            select(MemoryEntry).where(
                MemoryEntry.user_id == caller.user_id,
                MemoryEntry.workspace_id == ws.id,
            )
        )
    ).all()
    mem_mgr = ProjectMemoryManager()
    from hermes.memory import MemoryRecord
    mem_mgr.load_records(
        [
            MemoryRecord(
                id=m.id,
                tier=m.tier if m.tier in ("short_term", "project", "long_term") else "project",  # type: ignore[arg-type]
                memory_layer=m.memory_layer if m.memory_layer in VALID_LAYERS else default_layer_for_category(m.category, m.tier),  # type: ignore[arg-type]
                category=m.category if m.category in VALID_CATEGORIES else "decision",  # type: ignore[arg-type]
                title=m.title,
                content=m.content,
                workspace_id=m.workspace_id,
                source_files=list(m.source_files_json or []),
                stale=bool(m.stale),
                relevance_weight=float(m.relevance_weight or 1.0),
                importance=float(m.importance or 1.0),
                confidence=float(m.confidence if m.confidence is not None else 0.8),
                verified_fact=bool(m.verified_fact),
                version=int(m.version or 1),
                provenance=m.provenance or "hermes",
                superseded_by=m.superseded_by,
                expires_at=m.expires_at,
            )
            for m in mem_rows
        ]
    )
    builder = ContextBuilder(
        index=idx,
        retriever=retriever,
        knowledge_graph=kg,
        onboarding=overview,
        memory=mem_mgr,
        workspace_id=ws.id,
    )
    return builder.build_context_package(
        user_request=body.user_request,
        focus_files=body.focus_files,
        token_budget=body.token_budget,
        top_k=body.top_k,
        use_reranker=body.use_reranker,
    )


@router.post("/workspaces/{workspace_id}/browser-test")
async def trigger_browser_verification(
    workspace_id: str,
    body: BrowserTestIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    _, agent_id = await resolve_workspace_and_agent(workspace_id, caller, db, require_write=True)
    res = await agent_gateway.call_tool(
        agent_id,
        "browser_test",
        {
            "url": body.url,
            "routes": body.routes,
            "actions": body.actions,
            "check_mobile": body.check_mobile,
        },
        timeout=60.0,
    )
    db.add(
        SecurityAuditLog(
            user_id=caller.user_id,
            workspace_id=workspace_id,
            event_type="browser_verification",
            risk_level="low",
            tool_name="browser_test",
            target=body.url,
            allowed=not bool(res.get("blocked")),
            reason=res.get("error"),
            metadata_json={"routes": body.routes, "passed": res.get("passed")},
        )
    )
    await db.commit()
    return res


def _serialize_memory_row(r: MemoryEntry) -> dict[str, Any]:
    return {
        "id": r.id,
        "tier": r.tier,
        "memory_layer": r.memory_layer or default_layer_for_category(r.category, r.tier),
        "category": r.category,
        "title": r.title,
        "content": r.content,
        "source_files": r.source_files_json or [],
        "stale": r.stale,
        "relevance_weight": r.relevance_weight,
        "importance": r.importance,
        "confidence": r.confidence,
        "verified_fact": r.verified_fact,
        "version": r.version,
        "provenance": r.provenance,
        "superseded_by": r.superseded_by,
        "expires_at": r.expires_at,
        "created_at": r.created_at,
        "updated_at": r.updated_at,
    }


@router.get("/workspaces/{workspace_id}/memory")
async def list_workspace_memory(
    workspace_id: str,
    layer: str | None = Query(default=None),
    category: str | None = Query(default=None),
    q: str | None = Query(default=None),
    verified_only: bool = Query(default=False),
    include_stale: bool = Query(default=True),
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    await _get_owned_workspace(workspace_id, caller.user_id, db)
    now = datetime.now(timezone.utc)
    stmt = select(MemoryEntry).where(MemoryEntry.user_id == caller.user_id, MemoryEntry.workspace_id == workspace_id)
    if layer:
        stmt = stmt.where(MemoryEntry.memory_layer == layer)
    if category:
        stmt = stmt.where(MemoryEntry.category == category)
    if verified_only:
        stmt = stmt.where(MemoryEntry.verified_fact.is_(True))
    if not include_stale:
        stmt = stmt.where(MemoryEntry.stale.is_(False))
    rows = (await db.scalars(stmt.order_by(MemoryEntry.updated_at.desc()))).all()
    active_rows = [
        r
        for r in rows
        if not (r.expires_at and (r.expires_at if r.expires_at.tzinfo else r.expires_at.replace(tzinfo=timezone.utc)) <= now)
    ]

    if q and q.strip():
        from hermes.memory import MemoryRecord
        mgr = ProjectMemoryManager()
        mgr.load_records(
            [
                MemoryRecord(
                    id=r.id,
                    tier=r.tier if r.tier in ("short_term", "project", "long_term") else "project",  # type: ignore[arg-type]
                    memory_layer=r.memory_layer if r.memory_layer in VALID_LAYERS else default_layer_for_category(r.category, r.tier),  # type: ignore[arg-type]
                    category=r.category if r.category in VALID_CATEGORIES else "decision",  # type: ignore[arg-type]
                    title=r.title,
                    content=r.content,
                    workspace_id=r.workspace_id,
                    source_files=list(r.source_files_json or []),
                    stale=bool(r.stale),
                    relevance_weight=float(r.relevance_weight or 1.0),
                    importance=float(r.importance or 1.0),
                    confidence=float(r.confidence if r.confidence is not None else 0.8),
                    verified_fact=bool(r.verified_fact),
                    version=int(r.version or 1),
                    provenance=r.provenance or "hermes",
                    superseded_by=r.superseded_by,
                    expires_at=r.expires_at,
                )
                for r in active_rows
            ]
        )
        ranked = mgr.retrieve(q.strip(), workspace_id=workspace_id, include_stale=include_stale, top_k=50)
        by_id = {r.id: r for r in active_rows}
        return [
            {**_serialize_memory_row(by_id[item["id"]]), "retrieval_score": item["retrieval_score"]}
            for item in ranked
            if item["id"] in by_id
        ]

    return [_serialize_memory_row(r) for r in active_rows]


@router.get("/workspaces/{workspace_id}/memory/stats")
async def get_workspace_memory_stats(
    workspace_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await _get_owned_workspace(workspace_id, caller.user_id, db)
    rows = (
        await db.scalars(
            select(MemoryEntry).where(MemoryEntry.user_id == caller.user_id, MemoryEntry.workspace_id == workspace_id)
        )
    ).all()
    by_layer: dict[str, int] = {}
    by_category: dict[str, int] = {}
    verified = 0
    stale = 0
    for r in rows:
        lyr = r.memory_layer or default_layer_for_category(r.category, r.tier)
        by_layer[lyr] = by_layer.get(lyr, 0) + 1
        by_category[r.category] = by_category.get(r.category, 0) + 1
        if r.verified_fact:
            verified += 1
        if r.stale:
            stale += 1
    return {
        "workspace_id": workspace_id,
        "total": len(rows),
        "verified_count": verified,
        "stale_count": stale,
        "by_layer": by_layer,
        "by_category": by_category,
    }


@router.post("/workspaces/{workspace_id}/memory")
async def create_workspace_memory(
    workspace_id: str,
    body: MemoryCreateIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await authorize_mutation(caller, db, workspace_id=workspace_id)
    safe_title = redact_secrets(body.title)[:200]
    safe_content = redact_secrets(body.content)[:4000]
    digest = content_digest(safe_title, safe_content)
    tier = body.tier if body.tier in ("short_term", "project", "long_term") else "project"
    cat = body.category if body.category in VALID_CATEGORIES else "decision"
    layer = body.memory_layer if body.memory_layer in VALID_LAYERS else default_layer_for_category(cat, tier)
    eff_conf = body.confidence if body.confidence is not None else (0.95 if body.verified_fact else 0.65)
    exp_at = (datetime.now(timezone.utc) + timedelta(hours=body.expires_in_hours)) if body.expires_in_hours else None

    existing = await db.scalar(
        select(MemoryEntry).where(
            MemoryEntry.user_id == caller.user_id,
            MemoryEntry.workspace_id == workspace_id,
            MemoryEntry.content_hash == digest,
        )
    )
    if existing:
        if body.verified_fact and not existing.verified_fact:
            existing.verified_fact = True
            existing.confidence = max(float(existing.confidence or 0.0), eff_conf)
            await db.commit()
        return {**_serialize_memory_row(existing), "deduplicated": True}

    row = MemoryEntry(
        user_id=caller.user_id,
        workspace_id=workspace_id,
        tier=tier,
        memory_layer=layer,
        category=cat,
        title=safe_title,
        content=safe_content,
        source_files_json=body.source_files,
        content_hash=digest,
        importance=body.importance,
        confidence=eff_conf,
        verified_fact=body.verified_fact,
        provenance=body.provenance,
        metadata_json=body.metadata,
        expires_at=exp_at,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return {**_serialize_memory_row(row), "deduplicated": False}


@router.patch("/memory/{memory_id}")
async def correct_memory_entry(
    memory_id: str,
    body: MemoryCorrectIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await authorize_mutation(caller, db)
    target = await db.scalar(
        select(MemoryEntry).where(MemoryEntry.id == memory_id, MemoryEntry.user_id == caller.user_id)
    )
    if target and target.workspace_id:
        await authorize_mutation(caller, db, workspace_id=target.workspace_id)
    if not target:
        raise HTTPException(status_code=404, detail="Memory entry not found")

    safe_title = redact_secrets(body.title or target.title)[:200]
    safe_content = redact_secrets(body.content)[:4000]
    replacement = MemoryEntry(
        user_id=caller.user_id,
        workspace_id=target.workspace_id,
        run_id=target.run_id,
        tier=target.tier,
        memory_layer=target.memory_layer or default_layer_for_category(target.category, target.tier),
        category=target.category,
        title=safe_title,
        content=safe_content,
        source_files_json=list(target.source_files_json or []),
        content_hash=content_digest(safe_title, safe_content),
        relevance_weight=max(1.2, float(target.relevance_weight or 1.0)),
        importance=max(1.2, float(target.importance or 1.0)),
        confidence=1.0 if body.verified_fact else 0.75,
        verified_fact=body.verified_fact,
        version=int(target.version or 1) + 1,
        provenance="user_correction",
        metadata_json={**(target.metadata_json or {}), "corrected_from": target.id},
    )
    db.add(replacement)
    await db.flush()
    target.superseded_by = replacement.id
    target.stale = True
    db.add(
        MemoryRelationship(
            workspace_id=target.workspace_id,
            user_id=caller.user_id,
            src_memory_id=replacement.id,
            dst_memory_id=target.id,
            rel_type="supersedes",
            weight=1.0,
        )
    )
    await db.commit()
    await db.refresh(replacement)
    return _serialize_memory_row(replacement)


@router.post("/workspaces/{workspace_id}/memory/consolidate")
async def consolidate_workspace_memory(
    workspace_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await authorize_mutation(caller, db, workspace_id=workspace_id)
    rows = (
        await db.scalars(
            select(MemoryEntry).where(
                MemoryEntry.user_id == caller.user_id,
                MemoryEntry.workspace_id == workspace_id,
                MemoryEntry.stale.is_(False),
                MemoryEntry.superseded_by.is_(None),
            )
        )
    ).all()
    from hermes.memory import MemoryRecord
    mgr = ProjectMemoryManager()
    by_id = {r.id: r for r in rows}
    mgr.load_records(
        [
            MemoryRecord(
                id=r.id,
                tier=r.tier if r.tier in ("short_term", "project", "long_term") else "project",  # type: ignore[arg-type]
                memory_layer=r.memory_layer if r.memory_layer in VALID_LAYERS else default_layer_for_category(r.category, r.tier),  # type: ignore[arg-type]
                category=r.category if r.category in VALID_CATEGORIES else "decision",  # type: ignore[arg-type]
                title=r.title,
                content=r.content,
                workspace_id=r.workspace_id,
                source_files=list(r.source_files_json or []),
                stale=bool(r.stale),
                relevance_weight=float(r.relevance_weight or 1.0),
                importance=float(r.importance or 1.0),
                confidence=float(r.confidence if r.confidence is not None else 0.8),
                verified_fact=bool(r.verified_fact),
                version=int(r.version or 1),
                provenance=r.provenance or "hermes",
                superseded_by=r.superseded_by,
                expires_at=r.expires_at,
                created_at=r.created_at if r.created_at.tzinfo else r.created_at.replace(tzinfo=timezone.utc),
            )
            for r in rows
        ]
    )
    summary = mgr.consolidate_memories(workspace_id)
    for rec in mgr._records:
        db_row = by_id.get(rec.id)
        if db_row and rec.superseded_by and db_row.superseded_by != rec.superseded_by:
            db_row.superseded_by = rec.superseded_by
            db_row.stale = True
            db.add(
                MemoryRelationship(
                    workspace_id=workspace_id,
                    user_id=caller.user_id,
                    src_memory_id=rec.superseded_by,
                    dst_memory_id=db_row.id,
                    rel_type="supersedes",
                    weight=0.9,
                )
            )
    await db.commit()
    return {"workspace_id": workspace_id, **summary}


@router.delete("/memory/{memory_id}")
async def delete_memory_entry(
    memory_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    await authorize_mutation(caller, db)
    row = await db.scalar(
        select(MemoryEntry).where(MemoryEntry.id == memory_id, MemoryEntry.user_id == caller.user_id)
    )
    if row and row.workspace_id:
        await authorize_mutation(caller, db, workspace_id=row.workspace_id)
    if not row:
        raise HTTPException(status_code=404, detail="Memory entry not found")
    await db.delete(row)
    await db.commit()
    return {"status": "deleted", "id": memory_id}


@router.get("/security/audit")
async def list_security_audit_logs(
    limit: int = Query(default=50, ge=1, le=200),
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    rows = (
        await db.scalars(
            select(SecurityAuditLog)
            .where(SecurityAuditLog.user_id == caller.user_id)
            .order_by(SecurityAuditLog.created_at.desc())
            .limit(limit)
        )
    ).all()
    return [
        {
            "id": r.id,
            "workspace_id": r.workspace_id,
            "run_id": r.run_id,
            "event_type": r.event_type,
            "risk_level": r.risk_level,
            "tool_name": r.tool_name,
            "target": r.target,
            "allowed": r.allowed,
            "reason": r.reason,
            "metadata_json": r.metadata_json,
            "created_at": r.created_at,
        }
        for r in rows
    ]
