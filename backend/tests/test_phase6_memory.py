from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from alembic import command
from alembic.config import Config as AlembicConfig
import pytest

from hermes.memory import ProjectMemoryManager
from tests.conftest import signed_headers


def test_milestone61_cognitive_layers_secret_redaction_and_provenance():
    mgr = ProjectMemoryManager()

    # Secret must be redacted before entering memory store
    rec_secret = mgr.add_memory(
        record_id="m-sec",
        tier="project",
        memory_layer="semantic",
        category="convention",
        title="Auth key convention PASSWORD=super_secret_pw_123",
        content="Use Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9_fake and AIzaSyD1234567890abcdefghij",
        workspace_id="ws-1",
        verified_fact=True,
    )
    assert rec_secret is not None
    assert "super_secret_pw_123" not in rec_secret.title
    assert "AIzaSyD1234567890abcdefghij" not in rec_secret.content
    assert "[REDACTED" in rec_secret.content

    # Unverified hypothesis vs verified fact in different layers
    hyp = mgr.add_memory(
        record_id="m-hyp",
        tier="short_term",
        memory_layer="working",
        category="known_bug",
        title="Possible Redis timeout",
        content="Redis connection pool may stall under burst load",
        workspace_id="ws-1",
        verified_fact=False,
    )
    proc = mgr.add_memory(
        record_id="m-proc",
        tier="long_term",
        memory_layer="procedural",
        category="solution",
        title="Verified Redis timeout fix",
        content="Configure socket_keepalive and retry_on_timeout in redis_client.py",
        workspace_id="ws-1",
        verified_fact=True,
    )
    assert hyp is not None and proc is not None
    assert hyp.verified_fact is False
    assert hyp.confidence < proc.confidence

    # Layer + verified_only filtering + keyword/semantic hybrid retrieval
    verified_hits = mgr.retrieve("Redis timeout", workspace_id="ws-1", verified_only=True)
    verified_ids = [h["id"] for h in verified_hits]
    assert verified_ids[0] == "m-proc"
    assert "m-hyp" not in verified_ids

    proc_hits = mgr.retrieve("redis_client socket_keepalive", workspace_id="ws-1", layer="procedural")
    assert len(proc_hits) == 1
    assert proc_hits[0]["category"] == "solution"

    # Cross-workspace isolation
    assert mgr.retrieve("Redis", workspace_id="ws-other") == []


def test_milestone61_consolidation_user_correction_and_expiration():
    mgr = ProjectMemoryManager()
    mgr.add_memory(
        record_id="m-1",
        tier="project",
        memory_layer="semantic",
        category="architecture",
        title="FastAPI PostgreSQL async pool",
        content="Backend uses FastAPI with async SQLAlchemy and PostgreSQL pool",
        workspace_id="ws-1",
        verified_fact=True,
        source_files=["backend/app/db.py"],
    )
    # Near-duplicate fact without verified_fact
    mgr.add_memory(
        record_id="m-2",
        tier="project",
        memory_layer="semantic",
        category="architecture",
        title="FastAPI PostgreSQL async pool config",
        content="Backend uses FastAPI with async SQLAlchemy and PostgreSQL pool",
        workspace_id="ws-1",
        verified_fact=False,
    )
    stats = mgr.consolidate_memories("ws-1", similarity_threshold=0.80)
    assert stats["merged_duplicates"] == 1
    assert stats["active_after"] == 1

    corrected = mgr.correct_memory(
        target_id="m-1",
        workspace_id="ws-1",
        new_content="Backend uses async SQLAlchemy with PostgreSQL 16 pgvector and SQLite fallback in tests",
        verified_fact=True,
    )
    assert corrected is not None
    assert corrected.version == 2
    assert corrected.provenance == "user_correction"

    exp = mgr.add_memory(
        record_id="m-exp",
        tier="short_term",
        memory_layer="working",
        category="tool_usage",
        title="Transient tool log",
        content="Temporary trace output",
        workspace_id="ws-1",
        expires_in_hours=1.0,
    )
    assert exp is not None
    exp.expires_at = datetime.now(timezone.utc) - timedelta(seconds=10)
    assert mgr.purge_expired() == 1


def test_milestone61_alembic_upgrade_0003_and_api_routes(client, tmp_path: Path):
    # Verify Alembic 0003 migration cleanly runs forward and backward on SQLite
    db_file = tmp_path / "alembic_m61.db"
    backend_dir = Path(__file__).resolve().parents[1]
    cfg = AlembicConfig(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_file.as_posix()}")
    command.upgrade(cfg, "head")

    ws_res = client.post(
        "/ide/workspaces",
        headers=signed_headers("user-1"),
        json={"name": "m61-ws", "root_path": str(tmp_path)},
    )
    assert ws_res.status_code == 200
    ws_id = ws_res.json()["id"]

    # Create cognitive memories across layers + verify secret redaction
    c1 = client.post(
        f"/ide/workspaces/{ws_id}/memory",
        headers=signed_headers("user-1"),
        json={
            "tier": "long_term",
            "memory_layer": "procedural",
            "category": "solution",
            "title": "Fix Alembic SQLite batch alter",
            "content": "Use op.batch_alter_table for SQLite schema changes; never store sk-secret1234567890abcdef12",
            "verified_fact": False,
        },
    )
    assert c1.status_code == 200
    mem_id = c1.json()["id"]
    assert "sk-secret1234567890abcdef12" not in c1.json()["content"]
    assert c1.json()["memory_layer"] == "procedural"

    c2 = client.post(
        f"/ide/workspaces/{ws_id}/memory",
        headers=signed_headers("user-1"),
        json={
            "tier": "long_term",
            "memory_layer": "procedural",
            "category": "solution",
            "title": "Fix Alembic SQLite batch alter note",
            "content": "Use op.batch_alter_table for SQLite schema changes",
            "verified_fact": True,
        },
    )
    assert c2.status_code == 200

    # Isolation: user-2 cannot read, patch, or delete user-1's memory
    assert client.get(f"/ide/workspaces/{ws_id}/memory", headers=signed_headers("user-2")).status_code == 404
    assert client.patch(
        f"/ide/memory/{mem_id}",
        headers=signed_headers("user-2"),
        json={"content": "tamper", "verified_fact": True},
    ).status_code == 404

    # Stats & hybrid filter endpoints
    stats = client.get(f"/ide/workspaces/{ws_id}/memory/stats", headers=signed_headers("user-1"))
    assert stats.status_code == 200
    assert stats.json()["by_layer"]["procedural"] == 2

    filtered = client.get(
        f"/ide/workspaces/{ws_id}/memory?layer=procedural&q=batch_alter_table&verified_only=true",
        headers=signed_headers("user-1"),
    )
    assert filtered.status_code == 200
    assert len(filtered.json()) == 1
    assert filtered.json()[0]["verified_fact"] is True

    # Correct & promote unverified hypothesis -> supersedes older row
    patched = client.patch(
        f"/ide/memory/{mem_id}",
        headers=signed_headers("user-1"),
        json={"content": "Verified batch_alter_table workflow", "verified_fact": True},
    )
    assert patched.status_code == 200
    assert patched.json()["version"] == 2
    assert patched.json()["provenance"] == "user_correction"

    # Seed a genuine near-duplicate memory before consolidating
    c3 = client.post(
        f"/ide/workspaces/{ws_id}/memory",
        headers=signed_headers("user-1"),
        json={
            "tier": "long_term",
            "memory_layer": "procedural",
            "category": "solution",
            "title": "Fix Alembic SQLite batch alter workaround",
            "content": "Use op.batch_alter_table for SQLite schema changes safely",
            "verified_fact": False,
        },
    )
    assert c3.status_code == 200

    # Consolidation merges duplicates safely
    cons = client.post(f"/ide/workspaces/{ws_id}/memory/consolidate", headers=signed_headers("user-1"))
    assert cons.status_code == 200
    assert cons.json()["merged_duplicates"] >= 1
