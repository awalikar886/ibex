from __future__ import annotations

from pathlib import Path
from typing import Any
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.security import AuthenticatedCaller, require_caller
from app.db import get_db
from app.models import IdeWorkspace
from app.router_engine.model_router import BackendRouterClient
from app.services.tenancy import authorize_mutation
from hermes.architecture_advisor import analyze_architecture_advice
from hermes.debate import run_multi_model_debate
from hermes.dependency_intel import analyze_dependencies
from hermes.doc_agent import detect_stale_docs
from hermes.git_intelligence import analyze_repository_git_intelligence
from hermes.intelligence import get_or_update_cached_index, intelligence_cache
from hermes.performance_agent import scan_performance_hotspots
from hermes.refactoring import analyze_refactoring_opportunities
from hermes.regression_engine import analyze_post_edit_regression_risk, compare_test_runs
from hermes.testing_engine import analyze_test_gaps, generate_tests_for_file

router = APIRouter(prefix="/ide", tags=["engineering"])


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


def _load_workspace_index_and_graph(ws: IdeWorkspace, *, force: bool = False):
    root = Path(ws.root_path)
    if not root.exists() or not root.is_dir():
        raise HTTPException(status_code=400, detail="Workspace directory is not accessible locally.")
    idx, _ = get_or_update_cached_index(ws.id, root, force_rescan=force)
    onboarding, _ = intelligence_cache.get_or_update_onboarding(ws.id, root, force=force)
    kg = intelligence_cache.get_or_build_graph(ws.id, root, index=idx, onboarding=onboarding, force=force)
    return root, idx, kg


class TargetFilesIn(BaseModel):
    target_files: list[str] | None = None


class TestGenIn(BaseModel):
    file_path: str = Field(min_length=1, max_length=500)
    include_property_tests: bool = True


class RegressionCompareIn(BaseModel):
    baseline_passed: list[str] = Field(default_factory=list)
    baseline_failed: list[str] = Field(default_factory=list)
    current_passed: list[str] = Field(default_factory=list)
    current_failed: list[str] = Field(default_factory=list)
    baseline_latency_ms: float | None = None
    current_latency_ms: float | None = None


class DebateIn(BaseModel):
    task_prompt: str = Field(min_length=5, max_length=4000)
    complexity_score: float = Field(default=0.7, ge=0.0, le=1.0)
    force: bool = False
    candidate_models: list[str] | None = None


@router.get("/workspaces/{workspace_id}/engineering/overview")
async def get_engineering_overview(
    workspace_id: str,
    refresh: bool = Query(default=False),
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Consolidated read-only Phase 4 autonomous engineering audit for a workspace."""
    ws = await _get_owned_workspace(workspace_id, caller.user_id, db)
    root, idx, kg = _load_workspace_index_and_graph(ws, force=refresh)

    arch = analyze_architecture_advice(idx, graph=kg)
    ref = analyze_refactoring_opportunities(idx)
    perf = scan_performance_hotspots(idx)
    deps = analyze_dependencies(root)
    docs = detect_stale_docs(idx, root)
    git_intel = analyze_repository_git_intelligence(root, index=idx, graph=kg)
    test_gaps = analyze_test_gaps(idx)

    return {
        "workspace_id": ws.id,
        "architecture_advice": arch.to_dict(),
        "refactoring": ref.to_dict(),
        "performance": perf.to_dict(),
        "dependencies": deps.to_dict(),
        "documentation": docs.to_dict(),
        "git_intelligence": git_intel.to_dict(),
        "test_gaps": test_gaps.to_dict(),
    }


@router.post("/workspaces/{workspace_id}/engineering/refactor-scan")
async def post_refactor_scan(
    workspace_id: str,
    body: TargetFilesIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = (await authorize_mutation(caller, db, workspace_id=workspace_id)).workspace
    assert ws is not None
    _, idx, _ = _load_workspace_index_and_graph(ws)
    return analyze_refactoring_opportunities(idx, target_files=body.target_files).to_dict()


@router.post("/workspaces/{workspace_id}/engineering/test-generate")
async def post_test_generate(
    workspace_id: str,
    body: TestGenIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = (await authorize_mutation(caller, db, workspace_id=workspace_id)).workspace
    assert ws is not None
    _, idx, _ = _load_workspace_index_and_graph(ws)
    return generate_tests_for_file(
        idx,
        body.file_path,
        include_property_tests=body.include_property_tests,
    ).to_dict()


@router.get("/workspaces/{workspace_id}/engineering/git-intelligence")
async def get_git_intelligence(
    workspace_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = await _get_owned_workspace(workspace_id, caller.user_id, db)
    root, idx, kg = _load_workspace_index_and_graph(ws)
    return analyze_repository_git_intelligence(root, index=idx, graph=kg).to_dict()


@router.get("/workspaces/{workspace_id}/engineering/dependencies")
async def get_dependency_audit(
    workspace_id: str,
    run_npm_audit: bool = Query(default=False),
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = await _get_owned_workspace(workspace_id, caller.user_id, db)
    root = Path(ws.root_path)
    if not root.exists():
        raise HTTPException(status_code=400, detail="Workspace directory not accessible.")
    return analyze_dependencies(root, run_npm_audit=run_npm_audit).to_dict()


@router.get("/workspaces/{workspace_id}/engineering/docs-audit")
async def get_docs_audit(
    workspace_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = await _get_owned_workspace(workspace_id, caller.user_id, db)
    root, idx, _ = _load_workspace_index_and_graph(ws)
    return detect_stale_docs(idx, root).to_dict()


@router.post("/workspaces/{workspace_id}/engineering/regression-check")
async def post_regression_check(
    workspace_id: str,
    body: TargetFilesIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = (await authorize_mutation(caller, db, workspace_id=workspace_id)).workspace
    assert ws is not None
    _, idx, kg = _load_workspace_index_and_graph(ws)
    return analyze_post_edit_regression_risk(idx, body.target_files or [], graph=kg)


@router.post("/workspaces/{workspace_id}/engineering/regression-compare")
async def post_regression_compare(
    workspace_id: str,
    body: RegressionCompareIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await authorize_mutation(caller, db, workspace_id=workspace_id)
    return compare_test_runs(
        baseline_passed=set(body.baseline_passed),
        baseline_failed=set(body.baseline_failed),
        current_passed=set(body.current_passed),
        current_failed=set(body.current_failed),
        baseline_latency_ms=body.baseline_latency_ms,
        current_latency_ms=body.current_latency_ms,
    ).to_dict()


@router.post("/workspaces/{workspace_id}/engineering/debate")
async def post_multi_model_debate(
    workspace_id: str,
    body: DebateIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = (await authorize_mutation(caller, db, workspace_id=workspace_id)).workspace
    assert ws is not None
    _, idx, kg = _load_workspace_index_and_graph(ws)
    llm = BackendRouterClient(user_id=caller.user_id, routing_mode="auto")
    ctx_summary = f"Workspace={ws.name}; Files={len(idx.file_hashes)}; Graph={kg.summary()}"
    verdict = await run_multi_model_debate(
        llm=llm,
        task_prompt=body.task_prompt,
        context_summary=ctx_summary,
        index=idx,
        candidate_models=body.candidate_models,
        complexity_score=body.complexity_score,
        force=body.force,
    )
    return verdict.to_dict()
