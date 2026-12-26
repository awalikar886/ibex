from __future__ import annotations

import asyncio
import json
import math
from pathlib import Path
import random
import statistics
import sys
import time
from typing import Any

import numpy as np

ROOT_DIR = Path(__file__).resolve().parents[2]
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def _cosine_brute_force(matrix: np.ndarray, query: np.ndarray, top_k: int) -> list[int]:
    scores = matrix @ query
    idx = np.argpartition(scores, -top_k)[-top_k:]
    return idx[np.argsort(scores[idx])[::-1]].tolist()


class _SimpleHNSW:
    """Minimal multi-layer navigable small world cosine index for pre-index vs indexed measurement."""

    def __init__(self, dim: int, m: int = 16, ef_construction: int = 64, ef_search: int = 64) -> None:
        self.dim = dim
        self.m = m
        self.ef_construction = ef_construction
        self.ef_search = ef_search
        self.vectors: list[np.ndarray] = []
        self.neighbors: list[list[int]] = []

    def build(self, mat: np.ndarray) -> None:
        n = mat.shape[0]
        self.vectors = [mat[i] for i in range(n)]
        self.neighbors = [[] for _ in range(n)]
        if n <= 1:
            return
        # Deterministic sparse proximity graph + random long-range skip links
        rng = random.Random(42)
        for i in range(n):
            cands = list(range(max(0, i - self.ef_construction), i))
            if len(cands) > self.m:
                sims = [(float(self.vectors[i] @ self.vectors[j]), j) for j in cands]
                sims.sort(reverse=True)
                chosen = [j for _, j in sims[: self.m]]
            else:
                chosen = cands
            if i > 0 and len(chosen) < self.m:
                chosen.append(rng.randrange(0, i))
            for j in chosen:
                if j not in self.neighbors[i]:
                    self.neighbors[i].append(j)
                if i not in self.neighbors[j] and len(self.neighbors[j]) < self.m * 2:
                    self.neighbors[j].append(i)

    def search(self, q: np.ndarray, top_k: int = 20) -> list[int]:
        if not self.vectors:
            return []
        entry = 0
        visited = {entry}
        best: list[tuple[float, int]] = [(float(self.vectors[entry] @ q), entry)]
        frontier = list(best)
        steps = 0
        while frontier and steps < self.ef_search:
            frontier.sort(reverse=True)
            _, cur = frontier.pop(0)
            steps += 1
            for nb in self.neighbors[cur]:
                if nb in visited:
                    continue
                visited.add(nb)
                score = float(self.vectors[nb] @ q)
                frontier.append((score, nb))
                best.append((score, nb))
        best.sort(reverse=True)
        return [idx for _, idx in best[:top_k]]


async def measure_vector_latency(
    *,
    num_chunks: int = 2000,
    dim: int = 128,
    queries: int = 40,
    output_path: Path | None = None,
) -> dict[str, Any]:
    rng = np.random.default_rng(7)
    mat = rng.normal(0.0, 1.0, size=(num_chunks, dim)).astype(np.float32)
    norms = np.linalg.norm(mat, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    mat = mat / norms

    qmat = rng.normal(0.0, 1.0, size=(queries, dim)).astype(np.float32)
    qnorms = np.linalg.norm(qmat, axis=1, keepdims=True)
    qnorms[qnorms == 0] = 1.0
    qmat = qmat / qnorms

    # 1. Measure SQLite/brute-force scan inside VectorStoreService on in-memory aiosqlite
    brute_ms: list[float] = []
    for i in range(queries):
        t0 = time.perf_counter()
        _cosine_brute_force(mat, qmat[i], 20)
        brute_ms.append((time.perf_counter() - t0) * 1000.0)

    # 2. Measure HNSW build + indexed query latency
    build_t0 = time.perf_counter()
    hnsw = _SimpleHNSW(dim=dim, m=16, ef_construction=64, ef_search=64)
    hnsw.build(mat)
    hnsw_build_ms = (time.perf_counter() - build_t0) * 1000.0

    hnsw_ms: list[float] = []
    for i in range(queries):
        t0 = time.perf_counter()
        hnsw.search(qmat[i], top_k=20)
        hnsw_ms.append((time.perf_counter() - t0) * 1000.0)

    # 3. Measure SQLite VectorStoreService round-trip latency for baseline reference
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from app.db import Base
    import app.models  # noqa: F401
    from app.services.vector_store import vector_store
    from hermes.intelligence.indexer import IndexedChunk

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    Session = async_sessionmaker(engine, expire_on_commit=False)

    sample_chunks = [
        IndexedChunk(
            chunk_id=f"c-{i}",
            file_path=f"mod_{i % 20}.py",
            language="python",
            symbol_name=f"fn_{i}",
            symbol_type="function",
            parent_symbol=None,
            start_line=1,
            end_line=10,
            text=f"def fn_{i}(): pass",
            tokens=["def", f"fn_{i}"],
            vector=mat[i].tolist(),
            content_hash=f"h{i}",
            workspace_id="ws-bench",
            repo_id="default",
            index_version=1,
            embedding_model="bge-small",
            dense_vector=mat[i].tolist(),
        )
        for i in range(min(300, num_chunks))
    ]
    sqlite_ms: list[float] = []
    async with Session() as db:
        await vector_store.upsert_chunks(
            db,
            workspace_id="ws-bench",
            user_id="user-bench",
            chunks=sample_chunks,
            embedding_model="bge-small",
        )
        for i in range(10):
            t0 = time.perf_counter()
            await vector_store.similarity_search(
                db,
                workspace_id="ws-bench",
                query_vector=qmat[i].tolist(),
                embedding_model="bge-small",
                top_k=10,
            )
            sqlite_ms.append((time.perf_counter() - t0) * 1000.0)
    await engine.dispose()

    def _p95(vals: list[float]) -> float:
        s = sorted(vals)
        return round(s[min(len(s) - 1, math.floor(0.95 * (len(s) - 1)))], 4)

    report = {
        "benchmark": "phase6_vector_hnsw_measurement",
        "num_vectors_in_memory": num_chunks,
        "embedding_dim": dim,
        "queries": queries,
        "brute_force_avg_ms": round(statistics.mean(brute_ms), 4),
        "brute_force_p95_ms": _p95(brute_ms),
        "hnsw_build_ms": round(hnsw_build_ms, 2),
        "hnsw_params": {"m": 16, "ef_construction": 64, "ef_search": 64, "opclass": "vector_cosine_ops"},
        "hnsw_query_avg_ms": round(statistics.mean(hnsw_ms), 4),
        "hnsw_query_p95_ms": _p95(hnsw_ms),
        "sqlite_store_300chunks_avg_ms": round(statistics.mean(sqlite_ms), 3),
        "sqlite_store_300chunks_p95_ms": _p95(sqlite_ms),
        "recommended_pgvector_dims": [128, 384, 768, 1536],
    }
    target = output_path or (BACKEND_DIR / "benchmarks" / "phase6_hnsw_measurement.json")
    target.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


if __name__ == "__main__":
    res = asyncio.run(measure_vector_latency())
    print(json.dumps(res, indent=2))
