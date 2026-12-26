from __future__ import annotations

import base64
from pathlib import Path
from typing import Any
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.security import AuthenticatedCaller, require_caller
from app.db import get_db
from app.models import (
    IdeWorkspace,
    ResearchClaimRecord,
    ResearchSourceRecord,
    ResearchTaskRecord,
)
from app.services.tenancy import authorize_mutation
from hermes.intelligence import HybridRetriever, get_or_update_cached_index, intelligence_cache
from hermes.research import (
    MAX_RESEARCH_DOC_BYTES,
    ResearchSource,
    analyze_research_paper,
    build_research_foundation_brief,
    extract_pdf_text,
    validate_claim_against_sources,
)

router = APIRouter(prefix="/ide", tags=["research"])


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


class ResearchTaskIn(BaseModel):
    query: str = Field(min_length=4, max_length=4000)
    title: str | None = Field(default=None, max_length=240)
    include_workspace_rag: bool = True


class PaperAnalyzeIn(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    authors: str = Field(default="", max_length=240)
    publication_date: str = Field(default="", max_length=48)
    source_ref: str = Field(default="uploaded_document", max_length=512)
    text_content: str | None = Field(default=None, max_length=300_000)
    pdf_base64: str | None = Field(default=None)
    workspace_relative_path: str | None = Field(default=None, max_length=512)
    research_task_id: str | None = None


class VerifyClaimIn(BaseModel):
    claim_text: str = Field(min_length=4, max_length=2000)


@router.post("/workspaces/{workspace_id}/research/tasks")
async def create_research_task(
    workspace_id: str,
    body: ResearchTaskIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = (await authorize_mutation(caller, db, workspace_id=workspace_id)).workspace
    assert ws is not None
    idx = None
    retriever = None
    if body.include_workspace_rag:
        root = Path(ws.root_path)
        if root.exists() and root.is_dir():
            idx, _ = get_or_update_cached_index(ws.id, root)
            overview, _ = intelligence_cache.get_or_update_onboarding(ws.id, root)
            kg = intelligence_cache.get_or_build_graph(ws.id, root, index=idx, onboarding=overview)
            retriever = HybridRetriever(idx, knowledge_graph=kg)

    brief = build_research_foundation_brief(query=body.query, index=idx, retriever=retriever)

    task_row = ResearchTaskRecord(
        workspace_id=workspace_id,
        user_id=caller.user_id,
        title=(body.title or body.query[:120]).strip(),
        query=body.query,
        problem_category=brief["problem_category"],
        status="completed",
        selected_agents_json=brief["selected_agents"],
        plan_json=brief["plan"],
        report_markdown=brief["report_markdown"],
        limitations_json=brief["limitations"],
    )
    db.add(task_row)
    await db.flush()

    src_row_by_sid: dict[str, str] = {}
    for src in brief["sources"]:
        srow = ResearchSourceRecord(
            workspace_id=workspace_id,
            user_id=caller.user_id,
            research_task_id=task_row.id,
            source_id=src["source_id"],
            source_type=src["source_type"],
            title=src["title"],
            authors=src.get("authors", ""),
            publication_date=src.get("publication_date", ""),
            source_ref=src["source_ref"],
            content_hash=src.get("content_hash", ""),
            citation=src.get("citation", ""),
            passages_json=src.get("passages", []),
            structured_paper_json={},
        )
        db.add(srow)
        await db.flush()
        src_row_by_sid[src["source_id"]] = srow.id

    for clm in brief["claims"]:
        db.add(
            ResearchClaimRecord(
                workspace_id=workspace_id,
                user_id=caller.user_id,
                research_task_id=task_row.id,
                source_row_id=src_row_by_sid.get(clm.get("source_id") or ""),
                claim_text=clm["claim_text"],
                claim_kind=clm["claim_kind"],
                confidence=float(clm["confidence"]),
                verified_grounded=bool(clm["verified_grounded"]),
                evidence_passage=clm.get("evidence_passage", ""),
            )
        )

    await db.commit()
    await db.refresh(task_row)
    return {
        "id": task_row.id,
        "workspace_id": workspace_id,
        "title": task_row.title,
        **brief,
        "created_at": task_row.created_at,
    }


@router.get("/workspaces/{workspace_id}/research/tasks")
async def list_research_tasks(
    workspace_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    await _get_owned_workspace(workspace_id, caller.user_id, db)
    rows = (
        await db.scalars(
            select(ResearchTaskRecord)
            .where(ResearchTaskRecord.workspace_id == workspace_id, ResearchTaskRecord.user_id == caller.user_id)
            .order_by(ResearchTaskRecord.created_at.desc())
            .limit(30)
        )
    ).all()
    return [
        {
            "id": r.id,
            "title": r.title,
            "query": r.query,
            "problem_category": r.problem_category,
            "status": r.status,
            "selected_agents": r.selected_agents_json or [],
            "report_markdown": r.report_markdown,
            "limitations": r.limitations_json or [],
            "created_at": r.created_at,
        }
        for r in rows
    ]


@router.get("/workspaces/{workspace_id}/research/tasks/{task_id}")
async def get_research_task_detail(
    workspace_id: str,
    task_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await _get_owned_workspace(workspace_id, caller.user_id, db)
    task = await db.scalar(
        select(ResearchTaskRecord).where(
            ResearchTaskRecord.id == task_id,
            ResearchTaskRecord.workspace_id == workspace_id,
            ResearchTaskRecord.user_id == caller.user_id,
        )
    )
    if not task:
        raise HTTPException(status_code=404, detail="Research task not found")
    sources = (
        await db.scalars(
            select(ResearchSourceRecord).where(ResearchSourceRecord.research_task_id == task.id)
        )
    ).all()
    claims = (
        await db.scalars(
            select(ResearchClaimRecord).where(ResearchClaimRecord.research_task_id == task.id)
        )
    ).all()
    return {
        "id": task.id,
        "title": task.title,
        "query": task.query,
        "problem_category": task.problem_category,
        "status": task.status,
        "selected_agents": task.selected_agents_json or [],
        "plan": task.plan_json or [],
        "report_markdown": task.report_markdown,
        "limitations": task.limitations_json or [],
        "sources": [
            {
                "id": s.id,
                "source_id": s.source_id,
                "source_type": s.source_type,
                "title": s.title,
                "authors": s.authors,
                "publication_date": s.publication_date,
                "source_ref": s.source_ref,
                "citation": s.citation,
                "passages": s.passages_json or [],
                "structured_paper": s.structured_paper_json or {},
            }
            for s in sources
        ],
        "claims": [
            {
                "id": c.id,
                "claim_text": c.claim_text,
                "claim_kind": c.claim_kind,
                "confidence": c.confidence,
                "verified_grounded": c.verified_grounded,
                "evidence_passage": c.evidence_passage,
            }
            for c in claims
        ],
        "created_at": task.created_at,
    }


@router.post("/workspaces/{workspace_id}/research/papers/analyze")
async def analyze_paper_upload(
    workspace_id: str,
    body: PaperAnalyzeIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = (await authorize_mutation(caller, db, workspace_id=workspace_id)).workspace
    assert ws is not None
    raw_text = ""

    if body.pdf_base64:
        try:
            raw_bytes = base64.b64decode(body.pdf_base64, validate=True)
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid base64 PDF payload") from exc
        try:
            raw_text = extract_pdf_text(raw_bytes)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    elif body.workspace_relative_path:
        root = Path(ws.root_path).resolve()
        candidate = (root / body.workspace_relative_path).resolve()
        if not str(candidate).startswith(str(root)) or not candidate.is_file():
            raise HTTPException(status_code=400, detail="Invalid workspace document path")
        if candidate.stat().st_size > MAX_RESEARCH_DOC_BYTES:
            raise HTTPException(status_code=400, detail="Document exceeds maximum allowed size")
        if candidate.suffix.lower() == ".pdf":
            try:
                raw_text = extract_pdf_text(candidate.read_bytes())
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        else:
            raw_text = candidate.read_text(encoding="utf-8", errors="replace")
    elif body.text_content:
        raw_text = body.text_content
    else:
        raise HTTPException(status_code=400, detail="Provide pdf_base64, workspace_relative_path, or text_content")

    analysis = analyze_research_paper(
        title=body.title,
        raw_text=raw_text,
        source_ref=body.workspace_relative_path or body.source_ref,
        authors=body.authors,
        publication_date=body.publication_date,
    )

    src = analysis["source"]
    srow = ResearchSourceRecord(
        workspace_id=workspace_id,
        user_id=caller.user_id,
        research_task_id=body.research_task_id,
        source_id=src["source_id"],
        source_type=src["source_type"],
        title=src["title"],
        authors=src.get("authors", ""),
        publication_date=src.get("publication_date", ""),
        source_ref=src["source_ref"],
        content_hash=src.get("content_hash", ""),
        citation=src.get("citation", ""),
        passages_json=src.get("passages", []),
        structured_paper_json=analysis["structured_summary"],
    )
    db.add(srow)
    await db.flush()

    for clm in analysis["claims"]:
        db.add(
            ResearchClaimRecord(
                workspace_id=workspace_id,
                user_id=caller.user_id,
                research_task_id=body.research_task_id,
                source_row_id=srow.id,
                claim_text=clm["claim_text"],
                claim_kind=clm["claim_kind"],
                confidence=float(clm["confidence"]),
                verified_grounded=bool(clm["verified_grounded"]),
                evidence_passage=clm.get("evidence_passage", ""),
            )
        )
    await db.commit()
    return {"workspace_id": workspace_id, "source_row_id": srow.id, **analysis}


@router.post("/workspaces/{workspace_id}/research/sources/verify-claim")
async def verify_claim_grounding(
    workspace_id: str,
    body: VerifyClaimIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await authorize_mutation(caller, db, workspace_id=workspace_id)
    rows = (
        await db.scalars(
            select(ResearchSourceRecord)
            .where(ResearchSourceRecord.workspace_id == workspace_id, ResearchSourceRecord.user_id == caller.user_id)
            .order_by(ResearchSourceRecord.created_at.desc())
            .limit(50)
        )
    ).all()
    sources = [
        ResearchSource(
            source_id=r.source_id,
            source_type=r.source_type,  # type: ignore[arg-type]
            title=r.title,
            source_ref=r.source_ref,
            authors=r.authors,
            publication_date=r.publication_date,
            citation=r.citation,
            passages=list(r.passages_json or []),
            content_hash=r.content_hash,
        )
        for r in rows
    ]
    return validate_claim_against_sources(body.claim_text, sources)
