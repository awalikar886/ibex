"""Phase 11 Milestone 11.1 Reasoning Foundation tests."""

from __future__ import annotations

from pathlib import Path
import sys
import pytest
from sqlalchemy import create_engine, inspect as sa_inspect

_REPO_ROOT = Path(__file__).resolve().parents[2]
_HERMES_ROOT = _REPO_ROOT / "hermes"
if str(_HERMES_ROOT) not in sys.path:
    sys.path.insert(0, str(_HERMES_ROOT))

from hermes.agent import HermesOrchestrator  # noqa: E402
from hermes.intelligence import CodebaseIndex, HybridRetriever, intelligence_cache, onboard_project  # noqa: E402
from hermes.memory import ProjectMemoryManager  # noqa: E402
from hermes.reasoning import (  # noqa: E402
    build_reasoning_session,
    classify_reasoning_complexity,
    finalize_reasoning_session,
    record_reasoning_decision,
    sanitize_reasoning_text,
)
from hermes.types import LLMResponse  # noqa: E402
from tests.conftest import signed_headers  # noqa: E402


class _FakeLLM:
    async def complete(self, *, capability, messages, tools=None, temperature=0.2):
        return LLMResponse(
            content='{"analysis": "Direct answer grounded in workspace.", "steps": []}',
            model_id="fake-free-model",
            provider_id="fake",
        )


def test_complexity_classification_tiers_and_budgets(tmp_path: Path) -> None:
    (tmp_path / "auth.py").write_text("def verify_jwt(token: str) -> bool:\n    return bool(token)\n", encoding="utf-8")
    (tmp_path / "routes.py").write_text("from auth import verify_jwt\n\ndef route(t):\n    return verify_jwt(t)\n", encoding="utf-8")
    idx = CodebaseIndex(tmp_path)
    idx.update_incremental()
    overview = onboard_project(tmp_path)
    kg = intelligence_cache.get_or_build_graph("ws-test-cls", tmp_path, index=idx, onboarding=overview)

    simple_cls = classify_reasoning_complexity(
        "Explain how logging works in this project",
        index=idx,
        knowledge_graph=kg,
    )
    assert simple_cls.tier == "simple"
    assert simple_cls.budget.max_parallel_agents == 1
    assert simple_cls.budget.verification_depth == "light"
    assert simple_cls.requires_human_approval is False

    critical_cls = classify_reasoning_complexity(
        "Run database migration and update RBAC auth secret token validation across production deploy",
        target_files=["auth.py", "routes.py"],
        index=idx,
        knowledge_graph=kg,
    )
    assert critical_cls.tier == "critical"
    assert critical_cls.budget.max_tokens == 120_000
    assert critical_cls.budget.verification_depth == "strict"
    assert critical_cls.requires_human_approval is True


def test_sanitize_reasoning_text_strips_raw_cot_and_secrets() -> None:
    dirty = (
        "<think>hidden step by step internal monologue sk-1234567890abcdef</think>"
        "Use Bearer supersecretjwtvalue12345 with password=MySecretPass123! "
        "<thought>secret scratchpad</thought> to verify configuration."
    )
    cleaned = sanitize_reasoning_text(dirty)
    assert "hidden step by step" not in cleaned
    assert "secret scratchpad" not in cleaned
    assert "sk-1234567890abcdef" not in cleaned
    assert "supersecretjwtvalue12345" not in cleaned
    assert "MySecretPass123" not in cleaned
    assert "[REDACTED" in cleaned
    assert "verify configuration" in cleaned


def test_build_reasoning_session_separates_facts_assumptions_and_missing(tmp_path: Path) -> None:
    target = tmp_path / "service.py"
    target.write_text("def refresh_access_token(user_id: str) -> str:\n    return f'tok-{user_id}'\n", encoding="utf-8")
    idx = CodebaseIndex(tmp_path)
    idx.update_incremental()
    overview = onboard_project(tmp_path)
    kg = intelligence_cache.get_or_build_graph("ws-test-cls", tmp_path, index=idx, onboarding=overview)
    retriever = HybridRetriever(idx, knowledge_graph=kg)
    mem = ProjectMemoryManager()

    session = build_reasoning_session(
        "Fix refresh_access_token bug when user_id is empty",
        workspace_id="ws-demo",
        target_files=["service.py", "nonexistent_file.py"],
        onboarding_overview=overview,
        index=idx,
        retriever=retriever,
        knowledge_graph=kg,
        memory=mem,
        explicit_assumptions=["Caller validates user_id length"],
    )
    payload = session.to_dict()
    fact_refs = [item["source_ref"] for item in payload["artifact"]["known_facts"]]
    assert "service.py" in fact_refs
    assert any("nonexistent_file.py" in gap for gap in payload["artifact"]["missing_info"])
    assert "Caller validates user_id length" in payload["artifact"]["assumptions"]
    assert payload["artifact"]["uncertainty"]["evidence_coverage"] < 1.0

    record_reasoning_decision(
        session,
        stage="execution",
        selected_option="Guard empty user_id in service.py",
        rationale="Add explicit ValueError check before token formatting",
    )
    finalize_reasoning_session(
        session,
        verification_report={"score": 1.0, "remediation_needed": False, "missing": []},
        tests_passed=True,
        changed_files=["service.py"],
    )
    assert session.artifact.verification_status == "verified"
    assert session.status == "completed"


@pytest.mark.asyncio
async def test_hermes_orchestrator_attaches_reasoning_summary(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text("# Fox\nArchitecture notes.\n", encoding="utf-8")

    async def _exec_tool(name: str, args: dict, node_id: str | None = None):
        if name == "list_files":
            return {"files": ["README.md"]}
        if name == "read_file":
            return {"content": "# Fox\nArchitecture notes.\n"}
        return {"ok": True}

    checkpoints: list[dict] = []

    async def _save_cp(cp: dict):
        checkpoints.append(cp)

    orch = HermesOrchestrator(
        llm_client=_FakeLLM(),
        tool_executor=_exec_tool,
        on_checkpoint=_save_cp,
        workspace_id="ws-hermes-rsn",
    )
    outcome = await orch.run(prompt="Inspect architecture docs in README.md", root_path=str(tmp_path))
    assert outcome.reasoning_summary
    assert outcome.reasoning_summary["classification"]["tier"] == "simple"
    assert outcome.reasoning_summary["artifact"]["verification_status"] in ("verified", "pending")
    assert checkpoints and "reasoning_summary" in checkpoints[-1]["execution_state"]


def test_alembic_0008_and_reasoning_api_isolation(client, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from alembic import command
    from alembic.config import Config
    from app.config import get_settings

    db_file = tmp_path / "alembic_p11.db"
    settings = get_settings()
    monkeypatch.setattr(settings, "database_url", f"sqlite+aiosqlite:///{db_file.as_posix()}")

    cfg = Config(str(_REPO_ROOT / "backend" / "alembic.ini"))
    cfg.set_main_option("script_location", str(_REPO_ROOT / "backend" / "alembic"))
    command.upgrade(cfg, "head")

    sync_engine = create_engine(f"sqlite:///{db_file.as_posix()}")
    tables = set(sa_inspect(sync_engine).get_table_names())
    assert "ide_reasoning_sessions" in tables
    sync_engine.dispose()

    ws_dir = tmp_path / "proj"
    ws_dir.mkdir()
    (ws_dir / "app.py").write_text("def handler():\n    return {'ok': True}\n", encoding="utf-8")

    owner_headers = signed_headers("phase11-owner")
    other_headers = signed_headers("phase11-other")

    create_ws = client.post(
        "/ide/workspaces",
        headers=owner_headers,
        json={"name": "P11 Repo", "root_path": str(ws_dir)},
    )
    assert create_ws.status_code == 200
    ws_id = create_ws.json()["id"]

    cls_res = client.post(
        f"/ide/workspaces/{ws_id}/reasoning/classify",
        headers=owner_headers,
        json={"prompt": "Add database migration and RBAC permission checks", "target_files": ["app.py"]},
    )
    assert cls_res.status_code == 200
    cls_data = cls_res.json()["classification"]
    assert cls_data["tier"] == "critical"
    assert cls_data["budget"]["max_tokens"] == 120_000

    rsn_res = client.post(
        f"/ide/workspaces/{ws_id}/reasoning/sessions",
        headers=owner_headers,
        json={
            "prompt": "Fix <think>internal secret sk-abcdef1234567890</think> handler return value",
            "target_files": ["app.py"],
            "assumptions": ["JSON response expected by frontend"],
        },
    )
    assert rsn_res.status_code == 200
    created = rsn_res.json()
    assert "internal secret" not in str(created["artifact"])
    assert "sk-abcdef1234567890" not in str(created["artifact"])
    assert any(ev["source_ref"] == "app.py" for ev in created["artifact"]["known_facts"])

    list_res = client.get(f"/ide/workspaces/{ws_id}/reasoning/sessions", headers=owner_headers)
    assert list_res.status_code == 200
    assert len(list_res.json()["sessions"]) >= 1

    # Cross-tenant isolation check
    blocked = client.get(f"/ide/workspaces/{ws_id}/reasoning/sessions", headers=other_headers)
    assert blocked.status_code == 404
