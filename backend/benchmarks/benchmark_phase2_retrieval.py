from __future__ import annotations

import json
from pathlib import Path
import sys
import time
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[2]
HERMES_DIR = ROOT_DIR / "hermes"
BACKEND_DIR = ROOT_DIR / "backend"
for p in (str(HERMES_DIR), str(BACKEND_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from hermes.intelligence.embeddings import get_embedding_backend  # noqa: E402
from hermes.intelligence.evaluation import EvalQuery, evaluate_retriever  # noqa: E402
from hermes.intelligence.indexer import CodebaseIndex  # noqa: E402
from hermes.intelligence.knowledge_graph import CodeKnowledgeGraph  # noqa: E402
from hermes.intelligence.onboarding import onboard_project  # noqa: E402
from hermes.intelligence.reranker import get_reranker_backend  # noqa: E402
from hermes.intelligence.retrieval import HybridRetriever  # noqa: E402

EVAL_DATASET: list[EvalQuery] = [
    EvalQuery(
        id="q01_auth_signing",
        query="Find the helper that verifies caller signatures or validates JSON Web Tokens",
        expected_files=("backend/app/auth/security.py", "frontend/src/lib/backend-auth.ts"),
        expected_symbols=("require_caller", "verify_jwt_token"),
        category="semantic",
    ),
    EvalQuery(
        id="q02_durable_heartbeat",
        query="Where does the background worker loop check cancellation flags and renew task leases?",
        expected_files=("backend/app/services/run_orchestrator.py",),
        expected_symbols=("check_control", "_heartbeat_loop"),
        category="semantic",
    ),
    EvalQuery(
        id="q03_fs_sandbox",
        query="Locate directory traversal guards, Windows junction protection, and filesystem boundaries",
        expected_files=("local_agent/agent/security.py", "local_agent/agent/tools/files.py"),
        category="semantic",
    ),
    EvalQuery(
        id="q04_provider_circuits",
        query="Where are upstream AI latency metrics, backoff delays, and tripped circuit breakers stored?",
        expected_files=("backend/app/router_engine/model_router.py", "backend/app/router_engine/providers.py"),
        expected_symbols=("_record_health", "BackendRouterClient"),
        category="architecture",
    ),
    EvalQuery(
        id="q05_ws_workbench",
        query="How does the browser UI subscribe to live task events and workspace watcher notifications?",
        expected_files=("frontend/src/hooks/use-hermes-stream.ts", "frontend/src/components/ide/ide-workbench.tsx"),
        category="architecture",
    ),
    EvalQuery(
        id="q06_patch_syntax",
        query="Where are proposed file edits checked for syntax errors before applying and creating rollback snapshots?",
        expected_files=("backend/app/routers/patches.py", "hermes/hermes/patching.py"),
        expected_symbols=("validate_syntax", "stage_patch_set"),
        category="semantic",
    ),
    EvalQuery(
        id="q07_import_cycles",
        query="How is the repository import dependency graph constructed and analyzed for strongly connected cycles?",
        expected_files=("hermes/hermes/intelligence/indexer.py",),
        expected_symbols=("find_circular_dependencies", "_rebuild_dependency_graph"),
        category="lexical",
    ),
    EvalQuery(
        id="q08_secret_scrub",
        query="Where are sensitive bearer tokens and vendor keys scrubbed before storing project knowledge?",
        expected_files=("hermes/hermes/memory.py", "backend/app/observability.py"),
        expected_symbols=("redact_secrets", "redact_sensitive_text"),
        category="semantic",
    ),
    EvalQuery(
        id="q09_free_enforcement",
        query="How does the backend prevent paid subscriptions or unauthorized endpoints when choosing models?",
        expected_files=("backend/app/router_engine/free_policy.py", "backend/app/router_engine/model_router.py"),
        expected_symbols=("assert_model_is_verified_free", "select_ordered_free_candidates"),
        category="semantic",
    ),
    EvalQuery(
        id="q10_graph_auth_impact",
        query="Change caller authentication logic without breaking FastAPI endpoints or SQLAlchemy database models",
        expected_files=("backend/app/auth/security.py", "backend/app/db.py", "backend/app/models/ide.py"),
        category="graph",
    ),
]


def _make_search_fn(retriever: HybridRetriever, *, mode: str, use_reranker: bool = False):
    def _fn(q: str) -> dict[str, Any]:
        retriever._query_cache.clear()
        return retriever.search(
            q,
            top_k=12,
            token_budget=6000,
            mode=mode,
            use_reranker=use_reranker,
        )

    return _fn


def run_baseline() -> dict[str, Any]:
    t0 = time.perf_counter()
    idx = CodebaseIndex(ROOT_DIR)
    stats = idx.update_incremental()
    index_ms = (time.perf_counter() - t0) * 1000.0
    retriever = HybridRetriever(idx)

    def search_baseline(q: str) -> dict[str, Any]:
        retriever._query_cache.clear()
        return retriever.search(q, top_k=12, token_budget=6000, mode="lexical")

    eval_out = evaluate_retriever("baseline_lexical_and_ngram128", EVAL_DATASET, search_baseline)
    payload = {
        "mode": "baseline",
        "indexing": {
            "files": stats.get("total", len(idx.file_hashes)),
            "chunks": len(idx.all_chunks()),
            "symbols": len(idx.all_symbols()),
            "duration_ms": round(index_ms, 2),
            "embedding_model": "lexical-hash-128d",
        },
        "strategies": [eval_out],
    }
    (ROOT_DIR / "backend" / "benchmarks" / "phase2_baseline.json").write_text(
        json.dumps(payload, indent=2),
        encoding="utf-8",
    )
    return payload


def run_phase2_comparison() -> dict[str, Any]:
    t0 = time.perf_counter()
    onboarding = onboard_project(ROOT_DIR)
    idx_lexical = CodebaseIndex(ROOT_DIR)
    stats = idx_lexical.update_incremental()
    parse_ms = (time.perf_counter() - t0) * 1000.0

    kg = CodeKnowledgeGraph(workspace_id="bench", repo_name="Fox").build_from_index(idx_lexical, onboarding)
    kg_summary = kg.summary()

    reranker = get_reranker_backend("Xenova/ms-marco-MiniLM-L-6-v2")
    lex_ret = HybridRetriever(idx_lexical, knowledge_graph=kg, reranker_backend=reranker)

    strategies: list[dict[str, Any]] = [
        evaluate_retriever("1_lexical_baseline", EVAL_DATASET, _make_search_fn(lex_ret, mode="lexical")),
    ]
    model_timings: list[dict[str, Any]] = []

    for label_prefix, model_id in (
        ("bge_small", "Xenova/bge-small-en-v1.5"),
    ):
        if "--include-jina" in sys.argv:
            pass
    models_to_run: list[tuple[str, str]] = [("bge_small", "Xenova/bge-small-en-v1.5")]
    if "--include-jina" in sys.argv:
        models_to_run.append(("jina_code", "jinaai/jina-embeddings-v2-base-code"))

    for label_prefix, model_id in models_to_run:
        print(f"[bench] embedding full repo with {model_id}...", file=sys.stderr, flush=True)
        backend = get_embedding_backend(model_id)
        if not backend.is_neural:
            continue
        t_idx = time.perf_counter()
        idx_neural = CodebaseIndex(ROOT_DIR, embedding_backend=backend)
        idx_neural.update_incremental()
        embed_ms = (time.perf_counter() - t_idx) * 1000.0
        print(f"[bench] finished {model_id} in {embed_ms:.1f}ms", file=sys.stderr, flush=True)
        model_timings.append(
            {
                "model_id": backend.model_id,
                "dim": backend.dimensions,
                "chunks": len(idx_neural.all_chunks()),
                "index_plus_embed_ms": round(embed_ms, 2),
                "per_chunk_ms": round(embed_ms / max(1, len(idx_neural.all_chunks())), 2),
            }
        )
        ret = HybridRetriever(idx_neural, knowledge_graph=kg, reranker_backend=reranker)
        strategies.append(evaluate_retriever(f"2_semantic_{label_prefix}", EVAL_DATASET, _make_search_fn(ret, mode="semantic")))
        strategies.append(evaluate_retriever(f"3_hybrid_{label_prefix}", EVAL_DATASET, _make_search_fn(ret, mode="hybrid")))
        strategies.append(
            evaluate_retriever(
                f"4_hybrid_rerank_{label_prefix}",
                EVAL_DATASET,
                _make_search_fn(ret, mode="hybrid", use_reranker=True),
            )
        )
        strategies.append(
            evaluate_retriever(
                f"5_graph_rag_{label_prefix}",
                EVAL_DATASET,
                _make_search_fn(ret, mode="hybrid_graph"),
            )
        )

    baseline_path = ROOT_DIR / "backend" / "benchmarks" / "phase2_baseline.json"
    baseline_data = json.loads(baseline_path.read_text(encoding="utf-8")) if baseline_path.exists() else None

    payload = {
        "mode": "phase2_comparison",
        "ast_indexing": {
            "files": stats.get("total", len(idx_lexical.file_hashes)),
            "chunks": len(idx_lexical.all_chunks()),
            "symbols": len(idx_lexical.all_symbols()),
            "ast_parse_ms": round(parse_ms, 2),
            "kg_nodes": kg_summary["node_count"],
            "kg_edges": kg_summary["edge_count"],
        },
        "embedding_models": model_timings,
        "pre_phase2_baseline": (baseline_data or {}).get("strategies", [{}])[0].get("summary") if baseline_data else None,
        "strategies": strategies,
    }
    out_path = ROOT_DIR / "backend" / "benchmarks" / "phase2_comparison.json"
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else "phase2"
    if mode == "baseline":
        res = run_baseline()
        print(json.dumps({"indexing": res["indexing"], "summaries": [s["summary"] for s in res["strategies"]]}, indent=2))
        return
    if mode == "phase2":
        res = run_phase2_comparison()
        print(
            json.dumps(
                {
                    "ast_indexing": res["ast_indexing"],
                    "embedding_models": res["embedding_models"],
                    "pre_phase2_baseline": res["pre_phase2_baseline"],
                    "summaries": [s["summary"] for s in res["strategies"]],
                },
                indent=2,
            )
        )
        return
    raise SystemExit("Usage: benchmark_phase2_retrieval.py [baseline|phase2]")


if __name__ == "__main__":
    main()
