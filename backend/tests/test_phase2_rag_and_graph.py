from __future__ import annotations

from pathlib import Path
from typing import Any
from alembic import command
from alembic.config import Config as AlembicConfig
import pytest

from app.db import get_session_factory
from app.services.indexing_service import recover_stalled_indexing_jobs, sync_workspace_intelligence
from app.services.vector_store import vector_store
from hermes.agent import HermesOrchestrator
from hermes.intelligence.context_engine import ContextBuilder
from hermes.intelligence.embeddings import get_embedding_backend
from hermes.intelligence.evaluation import EvalQuery, evaluate_retriever
from hermes.intelligence.indexer import CodebaseIndex, INDEXABLE_EXTS, SymbolDef, register_language_parser
from hermes.intelligence.knowledge_graph import CodeKnowledgeGraph
from hermes.intelligence.onboarding import onboard_project
from hermes.intelligence.retrieval import HybridRetriever
from hermes.types import LLMResponse, ToolCallRequest
from tests.conftest import signed_headers


def test_module1_ast_semantic_chunking_renames_and_custom_parser(tmp_path: Path):
    py_file = tmp_path / "service.py"
    py_file.write_text(
        '"""Auth helpers."""\n\n'
        "class TokenService(BaseService):\n"
        '    """Handles sessions."""\n'
        "    def rotate_secret(self, token: str) -> str:\n"
        "        return verify_token(token)\n\n"
        "def verify_token(raw: str) -> str:\n"
        "    return raw.strip()\n",
        encoding="utf-8",
    )
    ts_file = tmp_path / "ui.ts"
    ts_file.write_text(
        "import { apiFetch } from './api';\n"
        "export async function submitOrder(id: string) {\n"
        "  const res = apiFetch(id);\n"
        "  return res;\n"
        "}\n",
        encoding="utf-8",
    )

    idx = CodebaseIndex(tmp_path, workspace_id="ws-m1")
    stats1 = idx.update_incremental()
    assert stats1["added"] == 2
    assert stats1["renamed"] == 0

    syms = {s.name: s for s in idx.symbols_by_file["service.py"]}
    assert syms["rotate_secret"].kind == "method"
    assert syms["rotate_secret"].parent_symbol == "TokenService"
    assert "verify_token" in syms["rotate_secret"].calls
    assert syms["TokenService"].inherits == ("BaseService",)

    ts_syms = {s.name: s for s in idx.symbols_by_file["ui.ts"]}
    assert ts_syms["submitOrder"].line_start == 2
    assert ts_syms["submitOrder"].line_end == 5
    assert "apiFetch" in ts_syms["submitOrder"].calls

    chunks = idx.all_chunks()
    assert all(ch.workspace_id == "ws-m1" for ch in chunks)
    assert all(ch.content_hash for ch in chunks)

    # Rename file keeping identical content -> detected as rename
    renamed = tmp_path / "renamed_ui.ts"
    renamed.write_text(ts_file.read_text(encoding="utf-8"), encoding="utf-8")
    ts_file.unlink()
    stats2 = idx.update_incremental()
    assert stats2["renamed"] == 1
    assert stats2["removed"] == 0
    assert idx.last_changes["renamed"][0]["from"] == "ui.ts"
    assert idx.last_changes["renamed"][0]["to"] == "renamed_ui.ts"

    # Extensible language parser registration
    def _parse_go(rel_path: str, text: str):
        return ([SymbolDef("HandleReq", "function", rel_path, 1, 3, "func HandleReq()")], [])

    register_language_parser(".go", _parse_go)
    (tmp_path / "main.go").write_text("package main\nfunc HandleReq() {}\n", encoding="utf-8")
    idx.update_incremental()
    assert ".go" in INDEXABLE_EXTS
    assert any(s.name == "HandleReq" for s in idx.symbols_by_file.get("main.go", ()))


def test_module2_4_6_7_neural_embeddings_kg_and_graphrag(tmp_path: Path):
    (tmp_path / "auth.py").write_text(
        "class AuthError(Exception):\n    pass\n\n"
        "def rotate_bearer_jwt(secret: str, session_id: str) -> str:\n"
        '    """Renews short-lived access credential for an active user session."""\n'
        "    return secret + ':' + session_id\n",
        encoding="utf-8",
    )
    (tmp_path / "routes.py").write_text(
        "from fastapi import APIRouter\n"
        "from auth import rotate_bearer_jwt\n"
        "router = APIRouter()\n"
        '@router.post("/auth/refresh")\n'
        "def refresh_endpoint(session_id: str):\n"
        "    return rotate_bearer_jwt('k', session_id)\n",
        encoding="utf-8",
    )
    (tmp_path / "models.py").write_text(
        "class UserSession(Base):\n"
        "    pass\n",
        encoding="utf-8",
    )
    (tmp_path / "test_auth.py").write_text(
        "from auth import rotate_bearer_jwt\n"
        "def test_rotate():\n"
        "    assert rotate_bearer_jwt('a', 'b') == 'a:b'\n",
        encoding="utf-8",
    )

    backend = get_embedding_backend("Xenova/bge-small-en-v1.5")
    onboarding = onboard_project(tmp_path)
    idx = CodebaseIndex(tmp_path, workspace_id="ws-kg", embedding_backend=backend)
    idx.update_incremental()

    kg = CodeKnowledgeGraph(workspace_id="ws-kg", repo_name="demo").build_from_index(idx, onboarding)
    kg_sum = kg.summary()
    assert kg_sum["node_count"] >= 8
    assert "CALLS" in kg_sum["relationships_by_type"]
    assert "TESTS" in kg_sum["relationships_by_type"]
    assert "DEFINES" in kg_sum["relationships_by_type"]

    impact = kg.impact_analysis(["auth.py"], max_hops=3)
    assert "routes.py" in impact["direct_dependents"]
    assert "test_auth.py" in impact["affected_tests"]
    assert any("/auth/refresh" in ep["endpoint"] for ep in impact["affected_api_endpoints"])
    assert impact["evidence"]

    retriever = HybridRetriever(idx, knowledge_graph=kg)
    # Semantic query whose phrasing omits exact function identifier 'rotate_bearer_jwt'
    res = retriever.search("Find the function responsible for refreshing authentication tokens", top_k=5)
    assert res["hits"]
    assert res["hits"][0]["file_path"] == "auth.py"
    assert res["hits"][0]["reasons"]
    assert res["graph_context"] is not None

    # Evaluation harness sanity with pure semantic synonym query
    ev = evaluate_retriever(
        "test_strategy",
        [EvalQuery("q1", "Find the helper that renews short-lived bearer JWT access credentials", ("auth.py",))],
        lambda q: retriever.search(q, top_k=5),
    )
    assert ev["summary"]["recall@3"] == 1.0
    assert ev["summary"]["mrr"] == 1.0


@pytest.mark.asyncio
async def test_module3_8_vector_store_isolation_and_incremental_sync(client, tmp_path: Path):
    ws_one = tmp_path / "ws_one"
    ws_two = tmp_path / "ws_two"
    ws_one.mkdir()
    ws_two.mkdir()
    (ws_one / "billing.py").write_text("def compute_invoice(x: int) -> int:\n    return x * 10\n", encoding="utf-8")
    (ws_two / "secret_other.py").write_text("def secret_tenant_two():\n    return 99\n", encoding="utf-8")

    # Sync both workspaces cleanly into DB vector store + knowledge graph
    r1 = await sync_workspace_intelligence(
        workspace_id="ws-1",
        user_id="user-1",
        root_path=str(ws_one),
        embedding_model="lexical-hash-128d",
    )
    assert r1["status"] == "completed"
    assert r1["chunks_upserted"] >= 1
    assert r1["graph_nodes"] >= 2

    await sync_workspace_intelligence(
        workspace_id="ws-2",
        user_id="user-2",
        root_path=str(ws_two),
        embedding_model="lexical-hash-128d",
    )

    backend = get_embedding_backend("lexical-hash-128d")
    qvec = backend.embed_queries(["compute_invoice"])[0]
    async with get_session_factory()() as db:
        hits_1 = await vector_store.similarity_search(
            db,
            workspace_id="ws-1",
            query_vector=qvec,
            embedding_model=backend.model_id,
            top_k=10,
        )
        assert hits_1
        assert all(h["file_path"] != "secret_other.py" for h in hits_1)

    # Delete billing.py -> incremental sync cleans up removed vector chunks
    (ws_one / "billing.py").unlink()
    (ws_one / "shipping.py").write_text("def ship_order():\n    return True\n", encoding="utf-8")
    r2 = await sync_workspace_intelligence(
        workspace_id="ws-1",
        user_id="user-1",
        root_path=str(ws_one),
        embedding_model="lexical-hash-128d",
    )
    assert r2["chunks_deleted"] >= 1
    async with get_session_factory()() as db:
        hits_after = await vector_store.similarity_search(
            db,
            workspace_id="ws-1",
            query_vector=qvec,
            embedding_model=backend.model_id,
            top_k=10,
        )
        assert all(h["file_path"] != "billing.py" for h in hits_after)

    # Startup recovery check does not fail
    await recover_stalled_indexing_jobs()


@pytest.mark.asyncio
async def test_module9_12_context_engine_and_hermes_graph_tools(tmp_path: Path):
    (tmp_path / "auth.py").write_text(
        "def verify_session(tok: str) -> bool:\n    return bool(tok)\n",
        encoding="utf-8",
    )
    (tmp_path / "api.py").write_text(
        "from auth import verify_session\n"
        "def get_profile(tok: str):\n    return verify_session(tok)\n",
        encoding="utf-8",
    )

    idx = CodebaseIndex(tmp_path, workspace_id="ws-ctx")
    idx.update_incremental()
    kg = CodeKnowledgeGraph(workspace_id="ws-ctx").build_from_index(idx, onboard_project(tmp_path))
    ctx_pkg = ContextBuilder(
        index=idx,
        retriever=HybridRetriever(idx, knowledge_graph=kg),
        knowledge_graph=kg,
        workspace_id="ws-ctx",
    ).build_context_package(user_request="Explain verify_session and its dependents")
    assert "UNTRUSTED_REPO_DATA" in ctx_pkg["prompt_context_text"]
    assert "untrusted" in ctx_pkg["untrusted_data_notice"].lower()
    assert ctx_pkg["sources"]

    # Hermes Orchestrator calling semantic_search & graph_impact natively
    class ToolCallingMockLLM:
        def __init__(self) -> None:
            self.step = 0

        async def complete(self, *, capability, messages, tools=None, temperature=0.2) -> LLMResponse:
            self.step += 1
            if self.step == 1:
                return LLMResponse(
                    content="",
                    model_id="mock-model",
                    provider_id="mock",
                    tool_calls=[
                        ToolCallRequest("t1", "semantic_search", {"query": "verify session"}),
                        ToolCallRequest("t2", "graph_impact", {"target_files": ["auth.py"]}),
                    ],
                )
            return LLMResponse(content="Verified dependencies cleanly.", model_id="mock-model", provider_id="mock")

    async def remote_tools(tool_name: str, arguments: dict[str, Any], step_id: str | None) -> dict[str, Any]:
        if tool_name == "list_files":
            return {"entries": [{"path": "auth.py", "type": "file"}, {"path": "api.py", "type": "file"}]}
        if tool_name == "git_status":
            return {"branch": "main", "files": []}
        return {}

    orch = HermesOrchestrator(llm_client=ToolCallingMockLLM(), tool_executor=remote_tools, workspace_id="ws-ctx")
    outcome = await orch.run(prompt="Explain verify_session architecture", root_path=str(tmp_path))
    assert "Completed" in outcome.summary


def test_phase2_api_endpoints_and_alembic_migration(client, tmp_path: Path):
    ws_dir = tmp_path / "repo"
    ws_dir.mkdir()
    (ws_dir / "auth.py").write_text("def issue_token(u: str) -> str:\n    return u\n", encoding="utf-8")
    (ws_dir / "handler.py").write_text("from auth import issue_token\ndef login(u: str):\n    return issue_token(u)\n", encoding="utf-8")

    h1 = signed_headers("user-1")
    h2 = signed_headers("user-2")

    ws_id = client.post("/ide/workspaces", headers=h1, json={"name": "Phase2WS", "root_path": str(ws_dir)}).json()["id"]

    sync_res = client.post(
        f"/ide/workspaces/{ws_id}/index/sync",
        headers=h1,
        json={"force": True, "embedding_model": "lexical-hash-128d"},
    )
    assert sync_res.status_code == 200
    assert sync_res.json()["status"] == "completed"

    status_res = client.get(f"/ide/workspaces/{ws_id}/index/status", headers=h1)
    assert status_res.status_code == 200
    assert status_res.json()["persisted_chunks"] >= 1
    assert status_res.json()["persisted_kg_nodes"] >= 2

    impact_res = client.post(
        f"/ide/workspaces/{ws_id}/graph/impact",
        headers=h1,
        json={"target_files": ["auth.py"], "max_hops": 2},
    )
    assert impact_res.status_code == 200
    assert "handler.py" in impact_res.json()["direct_dependents"]

    ctx_res = client.post(
        f"/ide/workspaces/{ws_id}/context-package",
        headers=h1,
        json={"user_request": "How does issue_token work?", "embedding_model": "lexical-hash-128d"},
    )
    assert ctx_res.status_code == 200
    assert ctx_res.json()["sources"]

    # Strict cross-tenant isolation
    assert client.get(f"/ide/workspaces/{ws_id}/index/status", headers=h2).status_code == 404

    # Verify Alembic 0001 -> 0002 migration chain succeeds cleanly on fresh SQLite
    mig_db = tmp_path / "alembic_p2.db"
    backend_root = Path(__file__).resolve().parents[1]
    cfg = AlembicConfig(str(backend_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_root / "alembic"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{mig_db.as_posix()}")
    command.upgrade(cfg, "head")
