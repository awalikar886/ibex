"""Phase 15 Next-Generation Collaboration APIs: Preferences, Accessibility, Notifications, Voice, Multimodal & Planner."""

from __future__ import annotations

from typing import Any
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.security import AuthenticatedCaller, require_caller
from app.db import get_db
from app.models import PlatformEventRecord, UserPreferenceRecord
from app.services.tenancy import authorize_mutation
from hermes.collaboration_ux import (
    analyze_multimodal_payload,
    recompute_visual_plan_impact,
    resolve_voice_command,
)

router = APIRouter(prefix="/ide", tags=["collaboration-ux"])


class PreferencesIn(BaseModel):
    preferred_language: str = Field(default="TypeScript", max_length=40)
    preferred_framework: str = Field(default="Next.js + FastAPI", max_length=40)
    coding_style: str = Field(default="clean_modular", max_length=40)
    preferred_model_id: str | None = Field(default=None, max_length=120)
    theme_variant: str = Field(default="system", max_length=32)
    font_size: int = Field(default=14, ge=11, le=22)
    high_contrast: bool = False
    reduced_motion: bool = False
    voice_enabled: bool = True
    layout_json: dict[str, Any] = Field(default_factory=dict)


class VoiceCommandIn(BaseModel):
    transcript: str = Field(min_length=2, max_length=2000)
    active_file: str | None = Field(default=None, max_length=260)


class MultimodalAnalyzeIn(BaseModel):
    filename: str = Field(min_length=1, max_length=200)
    mime_type: str = Field(default="image/png", max_length=64)
    image_base64: str | None = None
    notes: str = Field(default="", max_length=4000)


class PlannerRecomputeIn(BaseModel):
    steps: list[dict[str, Any]] = Field(min_length=1, max_length=50)
    modified_step_id: str = Field(min_length=1, max_length=64)


def _serialize_prefs(r: UserPreferenceRecord) -> dict[str, Any]:
    return {
        "user_id": r.user_id,
        "preferred_language": r.preferred_language,
        "preferred_framework": r.preferred_framework,
        "coding_style": r.coding_style,
        "preferred_model_id": r.preferred_model_id,
        "theme_variant": r.theme_variant,
        "font_size": r.font_size,
        "high_contrast": r.high_contrast,
        "reduced_motion": r.reduced_motion,
        "voice_enabled": r.voice_enabled,
        "layout_json": r.layout_json or {},
        "updated_at": r.updated_at.isoformat() if r.updated_at else None,
    }


@router.get("/preferences")
async def get_user_preferences(
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    row = await db.scalar(select(UserPreferenceRecord).where(UserPreferenceRecord.user_id == caller.user_id))
    if not row:
        row = UserPreferenceRecord(user_id=caller.user_id)
        db.add(row)
        await db.commit()
        await db.refresh(row)
    return _serialize_prefs(row)


@router.put("/preferences")
async def update_user_preferences(
    body: PreferencesIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await authorize_mutation(caller, db)
    row = await db.scalar(select(UserPreferenceRecord).where(UserPreferenceRecord.user_id == caller.user_id))
    if not row:
        row = UserPreferenceRecord(user_id=caller.user_id)
        db.add(row)
    row.preferred_language = body.preferred_language
    row.preferred_framework = body.preferred_framework
    row.coding_style = body.coding_style
    row.preferred_model_id = body.preferred_model_id
    row.theme_variant = body.theme_variant
    row.font_size = body.font_size
    row.high_contrast = body.high_contrast
    row.reduced_motion = body.reduced_motion
    row.voice_enabled = body.voice_enabled
    row.layout_json = body.layout_json
    await db.commit()
    await db.refresh(row)
    return _serialize_prefs(row)


@router.get("/notifications")
async def list_notifications(
    severity: str | None = Query(default=None),
    unread_only: bool = Query(default=False),
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    q = select(PlatformEventRecord).where(PlatformEventRecord.user_id == caller.user_id)
    if severity:
        q = q.where(PlatformEventRecord.severity == severity)
    if unread_only:
        q = q.where(PlatformEventRecord.read.is_(False))
    rows = list((await db.scalars(q.order_by(desc(PlatformEventRecord.created_at)).limit(40))).all())
    return {
        "unread_count": sum(1 for r in rows if not r.read),
        "notifications": [
            {
                "id": r.id,
                "workspace_id": r.workspace_id,
                "event_type": r.event_type,
                "severity": r.severity,
                "read": r.read,
                "title": r.title,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ],
    }


@router.post("/notifications/{notification_id}/read")
async def mark_notification_read(
    notification_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await authorize_mutation(caller, db)
    row = await db.scalar(
        select(PlatformEventRecord).where(
            PlatformEventRecord.id == notification_id,
            PlatformEventRecord.user_id == caller.user_id,
        )
    )
    if not row:
        raise HTTPException(status_code=404, detail="Notification not found")
    row.read = True
    await db.commit()
    return {"id": row.id, "read": True}


@router.post("/workspaces/{workspace_id}/voice-command")
async def interpret_voice_command(
    workspace_id: str,
    body: VoiceCommandIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = (await authorize_mutation(caller, db, workspace_id=workspace_id)).workspace
    assert ws is not None
    res = resolve_voice_command(body.transcript, active_file=body.active_file)
    return {"workspace_id": ws.id, **res.to_dict()}


@router.post("/workspaces/{workspace_id}/multimodal-analyze")
async def multimodal_analyze_workspace_artifact(
    workspace_id: str,
    body: MultimodalAnalyzeIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = (await authorize_mutation(caller, db, workspace_id=workspace_id)).workspace
    assert ws is not None
    try:
        analysis = analyze_multimodal_payload(
            filename=body.filename,
            mime_type=body.mime_type,
            image_base64=body.image_base64,
            notes=body.notes,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"workspace_id": ws.id, **analysis}


@router.post("/workspaces/{workspace_id}/planner/recompute")
async def recompute_visual_plan(
    workspace_id: str,
    body: PlannerRecomputeIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = (await authorize_mutation(caller, db, workspace_id=workspace_id)).workspace
    assert ws is not None
    return {"workspace_id": ws.id, **recompute_visual_plan_impact(body.steps, modified_step_id=body.modified_step_id)}
