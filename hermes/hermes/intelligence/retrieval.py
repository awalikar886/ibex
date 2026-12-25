from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from hermes.intelligence.indexer import (
    CodebaseIndex,
    IndexedChunk,
    cosine_similarity,
    semantic_vector,
    tokenize_code,
)


@dataclass(frozen=True)
class RetrievalWeights:
    keyword: float = 0.30
    semantic: float = 0.25
    symbol: float = 0.25
    dependency: float = 0.12
    recency: float = 0.08


@dataclass
class RetrievalHit:
    chunk: IndexedChunk
    score: float
    components: dict[str, float]

    def to_dict(self) -> dict[str, Any]:
        return {
            "chunk_id": self.chunk.chunk_id,
            "file_path": self.chunk.file_path,
            "symbol_name": self.chunk.symbol_name,
            "start_line": self.chunk.start_line,
            "end_line": self.chunk.end_line,
            "score": round(self.score, 4),
            "components": {k: round(v, 4) for k, v in self.components.items()},
            "text": self.chunk.text,
        }


def _normalize_scores(raw: dict[str, float]) -> dict[str, float]:
    if not raw:
        return {}
    max_val = max(raw.values())
    if max_val <= 0:
        return {k: 0.0 for k in raw}
    return {k: v / max_val for k, v in raw.items()}


class HybridRetriever:
    """Hybrid codebase retrieval: Keyword + Symbol + AST/Chunk + Semantic + Dependency + Recency + Token Budget."""

    def __init__(
        self,
        index: CodebaseIndex,
        weights: RetrievalWeights | None = None,
    ) -> None:
        self.index = index
        self.weights = weights or RetrievalWeights()

    def search(
        self,
        query: str,
        *,
        focus_files: list[str] | None = None,
        token_budget: int = 6000,
        top_k: int = 16,
    ) -> dict[str, Any]:
        chunks = self.index.all_chunks()
        if not chunks or not query.strip():
            return {"query": query, "hits": [], "tokens_used": 0, "token_budget": token_budget}

        q_tokens = tokenize_code(query)
        q_set = set(q_tokens)
        q_lower = query.lower()
        q_vec = semantic_vector(query)
        focus_set = set(focus_files or [])

        # Stage 1: Exact keyword, symbol, semantic, recency raw scores
        kw_raw: dict[str, float] = {}
        sym_raw: dict[str, float] = {}
        sem_raw: dict[str, float] = {}
        rec_raw: dict[str, float] = {}

        mtimes = list(self.index.file_mtimes.values()) or [0]
        min_m, max_m = min(mtimes), max(mtimes)
        m_span = max(1, max_m - min_m)

        symbols_by_file = self.index.symbols_by_file

        for chunk in chunks:
            cid = chunk.chunk_id
            chunk_lower = chunk.text.lower()
            token_overlap = sum(1 for t in q_set if t in chunk.tokens)
            exact_hits = sum(1 for t in q_set if len(t) >= 3 and t in chunk_lower)
            path_hits = sum(1 for t in q_set if t in chunk.file_path.lower())
            kw_raw[cid] = float(token_overlap * 1.2 + exact_hits * 0.8 + path_hits * 1.5)
            if q_lower in chunk_lower:
                kw_raw[cid] += 3.0

            sym_score = 0.0
            if chunk.symbol_name:
                sname = chunk.symbol_name.lower()
                if sname in q_lower:
                    sym_score += 3.0
                else:
                    sym_score += sum(1.0 for t in q_set if t in sname)
            for s in symbols_by_file.get(chunk.file_path, ()):
                sl = s.name.lower()
                if sl in q_set or sl in q_lower:
                    sym_score += 0.5
            sym_raw[cid] = sym_score

            sem_raw[cid] = cosine_similarity(q_vec, chunk.vector)
            mtime = self.index.file_mtimes.get(chunk.file_path, min_m)
            rec_raw[cid] = (mtime - min_m) / m_span if max_m > min_m else 0.5

        kw_norm = _normalize_scores(kw_raw)
        sym_norm = _normalize_scores(sym_raw)
        sem_norm = _normalize_scores(sem_raw)

        # Stage 2: Identify seed files and expand 1-hop dependencies + reverse dependents
        prelim_file_score: dict[str, float] = {}
        for chunk in chunks:
            cid = chunk.chunk_id
            base = kw_norm.get(cid, 0.0) + sym_norm.get(cid, 0.0) + sem_norm.get(cid, 0.0)
            if base > prelim_file_score.get(chunk.file_path, 0.0):
                prelim_file_score[chunk.file_path] = base

        seed_files = set(focus_set) | {
            fp
            for fp, _ in sorted(prelim_file_score.items(), key=lambda x: x[1], reverse=True)[:5]
            if prelim_file_score[fp] > 0
        }
        dep_neighbors: set[str] = set()
        for sf in seed_files:
            dep_neighbors.update(self.index.edges.get(sf, ()))
            dep_neighbors.update(self.index.reverse_edges.get(sf, ()))

        dep_raw: dict[str, float] = {}
        for chunk in chunks:
            if chunk.file_path in focus_set:
                dep_raw[chunk.chunk_id] = 1.0
            elif chunk.file_path in seed_files:
                dep_raw[chunk.chunk_id] = 0.8
            elif chunk.file_path in dep_neighbors:
                dep_raw[chunk.chunk_id] = 0.6
            else:
                dep_raw[chunk.chunk_id] = 0.0

        # Stage 3: Weighted combination + deduplication
        scored: list[RetrievalHit] = []
        w = self.weights
        for chunk in chunks:
            cid = chunk.chunk_id
            comps = {
                "keyword": kw_norm.get(cid, 0.0),
                "semantic": sem_norm.get(cid, 0.0),
                "symbol": sym_norm.get(cid, 0.0),
                "dependency": dep_raw.get(cid, 0.0),
                "recency": rec_raw.get(cid, 0.0),
            }
            total = (
                w.keyword * comps["keyword"]
                + w.semantic * comps["semantic"]
                + w.symbol * comps["symbol"]
                + w.dependency * comps["dependency"]
                + w.recency * comps["recency"]
            )
            if total > 0.05:
                scored.append(RetrievalHit(chunk=chunk, score=total, components=comps))

        scored.sort(key=lambda h: h.score, reverse=True)

        # Stage 4: Overlapping-range deduplication & token-budget packing
        selected: list[RetrievalHit] = []
        seen_ranges: dict[str, list[tuple[int, int]]] = {}
        tokens_used = 0
        for hit in scored:
            if len(selected) >= top_k:
                break
            fp = hit.chunk.file_path
            s, e = hit.chunk.start_line, hit.chunk.end_line
            overlaps = any(not (e < rs or s > re_) for rs, re_ in seen_ranges.get(fp, ()))
            if overlaps:
                continue
            est_tokens = max(20, len(hit.chunk.text) // 4)
            if tokens_used + est_tokens > token_budget and selected:
                continue
            selected.append(hit)
            seen_ranges.setdefault(fp, []).append((s, e))
            tokens_used += est_tokens

        return {
            "query": query,
            "seed_files": sorted(seed_files),
            "hits": [h.to_dict() for h in selected],
            "tokens_used": tokens_used,
            "token_budget": token_budget,
        }
