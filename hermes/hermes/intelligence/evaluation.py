from __future__ import annotations

from dataclasses import dataclass, field
import math
import statistics
import time
from typing import Any, Callable


@dataclass(frozen=True)
class EvalQuery:
    id: str
    query: str
    expected_files: tuple[str, ...]
    expected_symbols: tuple[str, ...] = ()
    category: str = "semantic"  # lexical | semantic | graph | debugging | architecture


def recall_at_k(retrieved_files: list[str], expected_files: tuple[str, ...], k: int) -> float:
    if not expected_files:
        return 0.0
    top = set(retrieved_files[:k])
    hits = sum(1 for ef in expected_files if ef in top)
    return hits / len(expected_files)


def precision_at_k(retrieved_files: list[str], expected_files: tuple[str, ...], k: int) -> float:
    top = retrieved_files[:k]
    if not top:
        return 0.0
    exp_set = set(expected_files)
    # Count unique expected files hit within top-k slots to avoid rewarding duplicate chunks from same file
    seen_hits: set[str] = set()
    for fp in top:
        if fp in exp_set:
            seen_hits.add(fp)
    return len(seen_hits) / min(k, len(top))


def reciprocal_rank(retrieved_files: list[str], expected_files: tuple[str, ...]) -> float:
    exp_set = set(expected_files)
    for idx, fp in enumerate(retrieved_files, start=1):
        if fp in exp_set:
            return 1.0 / idx
    return 0.0


def ndcg_at_k(retrieved_files: list[str], expected_files: tuple[str, ...], k: int) -> float:
    if not expected_files:
        return 0.0
    exp_set = set(expected_files)
    seen: set[str] = set()
    dcg = 0.0
    for idx, fp in enumerate(retrieved_files[:k], start=1):
        if fp in exp_set and fp not in seen:
            seen.add(fp)
            dcg += 1.0 / math.log2(idx + 1)
    ideal_hits = min(k, len(exp_set))
    idcg = sum(1.0 / math.log2(idx + 1) for idx in range(1, ideal_hits + 1))
    return (dcg / idcg) if idcg > 0 else 0.0


def _pct(sorted_vals: list[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return round(sorted_vals[0], 3)
    idx = (len(sorted_vals) - 1) * (p / 100.0)
    lo, hi = math.floor(idx), math.ceil(idx)
    if lo == hi:
        return round(sorted_vals[int(idx)], 3)
    return round(sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (idx - lo), 3)


def evaluate_retriever(
    name: str,
    dataset: list[EvalQuery],
    search_fn: Callable[[str], dict[str, Any]],
    *,
    k_values: tuple[int, ...] = (3, 5, 10),
) -> dict[str, Any]:
    latencies_ms: list[float] = []
    rerank_latencies_ms: list[float] = []
    tokens_used_list: list[int] = []
    per_query: list[dict[str, Any]] = []
    mrrs: list[float] = []
    recalls: dict[int, list[float]] = {k: [] for k in k_values}
    precisions: dict[int, list[float]] = {k: [] for k in k_values}
    ndcgs: dict[int, list[float]] = {k: [] for k in k_values}

    for item in dataset:
        started = time.perf_counter()
        res = search_fn(item.query)
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        latencies_ms.append(elapsed_ms)

        hits = res.get("hits") or []
        retrieved_files = [str(h.get("file_path") or "") for h in hits]
        tokens_used_list.append(int(res.get("tokens_used") or 0))
        timings = res.get("timings_ms") or {}
        if "rerank" in timings:
            rerank_latencies_ms.append(float(timings["rerank"]))

        mrr = reciprocal_rank(retrieved_files, item.expected_files)
        mrrs.append(mrr)
        q_metrics: dict[str, Any] = {
            "id": item.id,
            "latency_ms": round(elapsed_ms, 2),
            "mrr": round(mrr, 4),
            "top_files": retrieved_files[:5],
            "tokens_used": int(res.get("tokens_used") or 0),
        }
        for k in k_values:
            rk = recall_at_k(retrieved_files, item.expected_files, k)
            pk = precision_at_k(retrieved_files, item.expected_files, k)
            nk = ndcg_at_k(retrieved_files, item.expected_files, k)
            recalls[k].append(rk)
            precisions[k].append(pk)
            ndcgs[k].append(nk)
            q_metrics[f"recall@{k}"] = round(rk, 4)
            q_metrics[f"ndcg@{k}"] = round(nk, 4)
        per_query.append(q_metrics)

    s_lat = sorted(latencies_ms)
    summary: dict[str, Any] = {
        "strategy": name,
        "queries": len(dataset),
        "mrr": round(statistics.fmean(mrrs), 4) if mrrs else 0.0,
        "avg_latency_ms": round(statistics.fmean(s_lat), 2) if s_lat else 0.0,
        "p50_latency_ms": _pct(s_lat, 50),
        "p95_latency_ms": _pct(s_lat, 95),
        "avg_rerank_ms": round(statistics.fmean(rerank_latencies_ms), 2) if rerank_latencies_ms else 0.0,
        "avg_tokens": round(statistics.fmean(tokens_used_list), 1) if tokens_used_list else 0.0,
    }
    for k in k_values:
        summary[f"recall@{k}"] = round(statistics.fmean(recalls[k]), 4) if recalls[k] else 0.0
        summary[f"precision@{k}"] = round(statistics.fmean(precisions[k]), 4) if precisions[k] else 0.0
        summary[f"ndcg@{k}"] = round(statistics.fmean(ndcgs[k]), 4) if ndcgs[k] else 0.0
    return {"summary": summary, "per_query": per_query}
