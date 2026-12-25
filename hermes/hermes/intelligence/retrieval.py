from __future__ import annotations

from dataclasses import dataclass, field
import math
import time
from typing import Any

from hermes.intelligence.embeddings import cosine_scores_matrix
from hermes.intelligence.indexer import CodebaseIndex, IndexedChunk, cosine_similarity, semantic_vector, tokenize_code
from hermes.intelligence.knowledge_graph import CodeKnowledgeGraph


@dataclass
class RetrievalWeights:
    keyword: float = 0.25
    semantic: float = 0.30
    symbol: float = 0.20
    dependency: float = 0.15
    recency: float = 0.10


@dataclass
class RetrievalHit:
    chunk: IndexedChunk
    score: float
    components: dict[str, float]
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "chunk_id": self.chunk.chunk_id,
            "file_path": self.chunk.file_path,
            "language": self.chunk.language,
            "symbol_name": self.chunk.symbol_name,
            "symbol_type": self.chunk.symbol_type,
            "parent_symbol": self.chunk.parent_symbol,
            "start_line": self.chunk.start_line,
            "end_line": self.chunk.end_line,
            "score": round(self.score, 4),
            "components": {k: round(v, 3) for k, v in self.components.items()},
            "reasons": list(self.reasons),
            "embedding_model": self.chunk.embedding_model,
            "text": self.chunk.text,
        }


def _normalize_scores(raw: dict[str, float]) -> dict[str, float]:
    if not raw:
        return {}
    max_val = max(raw.values())
    if max_val <= 0:
        return {k: 0.0 for k in raw}
    return {k: v / max_val for k, v in raw.items()}


def classify_retrieval_query(query: str) -> dict[str, Any]:
    """Query understanding & classification selecting intent & whether source files vs docs should lead."""
    low = query.lower()
    is_impact = any(w in low for w in ("without breaking", "impact", "depend", "affected", "caller", "callers", "breaks"))
    is_architecture = any(w in low for w in ("architecture", "connect", "flow", "pipeline", "endpoint", "database", "model"))
    is_debugging = any(w in low for w in ("bug", "error", "traceback", "exception", "fail", "crash", "fix"))
    wants_docs = any(w in low for w in ("readme", "markdown", "documentation", "docs"))

    if is_impact:
        kind = "impact"
    elif is_debugging:
        kind = "debugging"
    elif is_architecture:
        kind = "architecture"
    elif any(c in query for c in ("_", "::", "()", ".py", ".ts")):
        kind = "lexical"
    else:
        kind = "semantic"

    return {
        "intent": kind,
        "wants_docs": wants_docs,
        "tokens": tokenize_code(query),
    }


class HybridRetriever:
    """Phase 2 Hybrid + GraphRAG retriever: Keyword (IDF-weighted), Symbol AST, Neural Vector, Dependency/Graph, RRF, & Optional Reranker."""

    def __init__(
        self,
        index: CodebaseIndex,
        weights: RetrievalWeights | None = None,
        *,
        knowledge_graph: CodeKnowledgeGraph | None = None,
        embedding_backend: Any | None = None,
        reranker_backend: Any | None = None,
    ) -> None:
        self.index = index
        self.weights = weights or RetrievalWeights()
        self.knowledge_graph = knowledge_graph
        self.embedding_backend = embedding_backend or index.embedding_backend
        self.reranker_backend = reranker_backend
        self._query_cache: dict[tuple[Any, ...], dict[str, Any]] = {}

    def _get_or_build_graph(self) -> CodeKnowledgeGraph | None:
        if self.knowledge_graph is not None:
            return self.knowledge_graph
        if not self.index.file_hashes:
            return None
        kg = CodeKnowledgeGraph(workspace_id=self.index.workspace_id, repo_name=self.index.repo_id or "repo")
        kg.build_from_index(self.index)
        self.knowledge_graph = kg
        return kg

    def search(
        self,
        query: str,
        *,
        focus_files: list[str] | None = None,
        token_budget: int = 6000,
        top_k: int = 16,
        language: str | None = None,
        symbol_type: str | None = None,
        use_reranker: bool = False,
        include_graph_impact: bool = True,
        mode: str = "hybrid_graph",  # lexical | semantic | hybrid | hybrid_graph
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        chunks = self.index.all_chunks()
        if language:
            chunks = [c for c in chunks if c.language.lower() == language.lower()]
        if symbol_type:
            chunks = [c for c in chunks if c.symbol_type.lower() == symbol_type.lower()]

        if not chunks or not query.strip():
            return {
                "query": query,
                "hits": [],
                "tokens_used": 0,
                "token_budget": token_budget,
                "cache_hit": False,
                "timings_ms": {"total": 0.0},
            }

        idx_ver = getattr(self.index, "version", len(chunks))
        emb_id = getattr(self.embedding_backend, "model_id", "lexical-hash-128d")
        cache_key = (
            query.strip(),
            tuple(sorted(focus_files or ())),
            token_budget,
            top_k,
            language or "",
            symbol_type or "",
            use_reranker,
            include_graph_impact,
            mode,
            emb_id,
            idx_ver,
        )
        cached = self._query_cache.get(cache_key)
        if cached is not None:
            return {**cached, "cache_hit": True}

        q_info = classify_retrieval_query(query)
        q_tokens = q_info["tokens"]
        q_set = set(q_tokens)
        q_lower = query.lower()
        wants_docs = bool(q_info["wants_docs"])
        focus_set = set(focus_files or [])
        timings: dict[str, float] = {}

        # Compute token document frequencies across chunks for IDF-weighted lexical scoring
        n_chunks = max(1, len(chunks))
        df_counts: dict[str, int] = {t: 0 for t in q_set}
        if q_set:
            for ch in chunks:
                tset = ch.token_set or frozenset(ch.tokens)
                for qt in q_set:
                    if qt in tset:
                        df_counts[qt] += 1
        idf: dict[str, float] = {
            qt: math.log(1.0 + (n_chunks / max(1, df_counts[qt])))
            for qt in q_set
        }

        # Stage 1: Neural embedding similarity (when backend matches chunk dense_vector) + Lexical/Symbol/Recency
        t_embed = time.perf_counter()
        use_dense = (
            self.embedding_backend is not None
            and getattr(self.embedding_backend, "is_neural", False)
            and any(c.dense_vector is not None and c.embedding_model == emb_id for c in chunks)
        )
        dense_scores_by_cid: dict[str, float] = {}
        if use_dense and mode in ("semantic", "hybrid", "hybrid_graph"):
            q_dense = self.embedding_backend.embed_queries([query])[0]
            eligible_chunks = [c for c in chunks if c.dense_vector is not None and c.embedding_model == emb_id]
            sims = cosine_scores_matrix(q_dense, [c.dense_vector for c in eligible_chunks if c.dense_vector is not None])
            for c, sim in zip(eligible_chunks, sims, strict=False):
                dense_scores_by_cid[c.chunk_id] = sim
            timings["semantic_embed_search"] = round((time.perf_counter() - t_embed) * 1000.0, 2)
        q_lex_vec = semantic_vector(query)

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
            chunk_lower = chunk.text_lower or chunk.text.lower()
            token_set = chunk.token_set or frozenset(chunk.tokens)
            fpath_lower = chunk.file_path_lower or chunk.file_path.lower()

            # IDF-weighted token overlap + exact identifier/path hits
            kw_score = sum(idf[t] for t in q_set if t in token_set)
            kw_score += sum(0.8 * idf[t] for t in q_set if len(t) >= 4 and t in chunk_lower)
            kw_score += sum(1.4 * idf[t] for t in q_set if t in fpath_lower)
            if len(q_lower) >= 6 and q_lower in chunk_lower:
                kw_score += 3.5
            kw_raw[cid] = float(kw_score)

            sym_score = 0.0
            sname = chunk.symbol_name_lower or (chunk.symbol_name.lower() if chunk.symbol_name else "")
            if sname:
                if sname in q_lower:
                    sym_score += 3.5
                else:
                    sym_score += sum(idf.get(t, 1.0) * 0.9 for t in q_set if t in sname)
            for s in symbols_by_file.get(chunk.file_path, ()):
                sl = s.name.lower()
                if sl in q_set or (len(sl) >= 4 and sl in q_lower):
                    sym_score += 0.6
            sym_raw[cid] = sym_score

            sem_raw[cid] = dense_scores_by_cid.get(cid, cosine_similarity(q_lex_vec, chunk.vector))
            mtime = self.index.file_mtimes.get(chunk.file_path, min_m)
            rec_raw[cid] = (mtime - min_m) / m_span if max_m > min_m else 0.5

        kw_norm = _normalize_scores(kw_raw)
        sym_norm = _normalize_scores(sym_raw)
        sem_norm = _normalize_scores(sem_raw)

        # Stage 2: Seed Identification & GraphRAG Multi-Hop Expansion
        prelim_file_score: dict[str, float] = {}
        for chunk in chunks:
            cid = chunk.chunk_id
            if mode == "semantic":
                base = sem_norm.get(cid, 0.0)
            elif mode == "lexical":
                base = kw_norm.get(cid, 0.0) + 0.5 * sym_norm.get(cid, 0.0)
            else:
                base = 1.4 * sem_norm.get(cid, 0.0) + kw_norm.get(cid, 0.0) + 1.1 * sym_norm.get(cid, 0.0)
            if base > prelim_file_score.get(chunk.file_path, 0.0):
                prelim_file_score[chunk.file_path] = base

        seed_files = set(focus_set) | {
            fp
            for fp, _ in sorted(prelim_file_score.items(), key=lambda x: x[1], reverse=True)[:5]
            if prelim_file_score[fp] > 0
        }

        dep_neighbors: set[str] = set()
        graph_direct: set[str] = set()
        graph_inferred: set[str] = set()
        graph_impact_report: dict[str, Any] | None = None

        if mode == "hybrid_graph" and seed_files:
            t_graph = time.perf_counter()
            kg = self._get_or_build_graph() if include_graph_impact else None
            if kg is not None:
                graph_impact_report = kg.impact_analysis(sorted(seed_files), max_hops=2)
                graph_direct.update(graph_impact_report.get("direct_dependents") or ())
                graph_direct.update(graph_impact_report.get("affected_tests") or ())
                graph_inferred.update(graph_impact_report.get("inferred_dependents") or ())
            for sf in seed_files:
                dep_neighbors.update(self.index.edges.get(sf, ()))
                dep_neighbors.update(self.index.reverse_edges.get(sf, ()))
            timings["graph"] = round((time.perf_counter() - t_graph) * 1000.0, 2)

        dep_raw: dict[str, float] = {}
        for chunk in chunks:
            fp = chunk.file_path
            if fp in focus_set:
                dep_raw[chunk.chunk_id] = 1.0
            elif fp in seed_files:
                dep_raw[chunk.chunk_id] = 0.85
            elif fp in graph_direct or fp in dep_neighbors:
                dep_raw[chunk.chunk_id] = 0.65
            elif fp in graph_inferred:
                dep_raw[chunk.chunk_id] = 0.35
            else:
                dep_raw[chunk.chunk_id] = 0.0

        # Stage 3: Parallel-Channel Reciprocal Rank Fusion (RRF) + Semantic Weighting
        rrf_k = 45.0
        rrf_scores: dict[str, float] = {c.chunk_id: 0.0 for c in chunks}
        if mode == "semantic":
            channels = [(sem_raw, 1.0)]
        elif mode == "lexical":
            channels = [(kw_raw, 0.7), (sym_raw, 0.3)]
        else:
            channels = [
                (sem_raw, 1.35 if use_dense else 0.75),
                (kw_raw, 1.0),
                (sym_raw, 0.85),
                (dep_raw, 0.65 if mode == "hybrid_graph" else 0.25),
            ]
        for ch_map, weight in channels:
            ranked_ids = [cid for cid, val in sorted(ch_map.items(), key=lambda kv: kv[1], reverse=True) if val > 0][:80]
            for rank_idx, cid in enumerate(ranked_ids, start=1):
                rrf_scores[cid] += weight / (rrf_k + rank_idx)

        rrf_norm = _normalize_scores(rrf_scores)
        wants_tests = "test" in q_lower or "spec" in q_lower or "verify" in q_lower
        w = self.weights
        scored: list[RetrievalHit] = []
        for chunk in chunks:
            cid = chunk.chunk_id
            # Down-weight non-code docs & test files (tests stay in graph_context.affected_tests) unless queried
            source_boost = 1.0
            if not wants_docs and chunk.language in ("Markdown", "JSON"):
                source_boost = 0.55
            elif not wants_tests and (chunk.symbol_type == "test" or "test" in chunk.file_path_lower):
                source_boost = 0.72
            elif q_info["intent"] != "debugging" and chunk.symbol_type == "module_block" and chunk.symbol_name is None:
                source_boost = 0.88

            comps = {
                "keyword": kw_norm.get(cid, 0.0),
                "semantic": sem_norm.get(cid, 0.0),
                "symbol": sym_norm.get(cid, 0.0),
                "dependency": dep_raw.get(cid, 0.0),
                "recency": rec_raw.get(cid, 0.0),
                "rrf": rrf_norm.get(cid, 0.0),
            }

            if mode == "lexical":
                total = (0.75 * comps["keyword"] + 0.25 * comps["symbol"]) * source_boost
            elif mode == "semantic":
                total = comps["semantic"] * source_boost
            else:
                total = (
                    0.35 * comps["rrf"]
                    + w.keyword * comps["keyword"]
                    + (w.semantic * (1.25 if use_dense else 0.75)) * comps["semantic"]
                    + w.symbol * comps["symbol"]
                    + (w.dependency if mode == "hybrid_graph" else 0.05) * comps["dependency"]
                    + w.recency * comps["recency"]
                ) * source_boost

            if total <= 0.04:
                continue

            reasons: list[str] = []
            if use_dense and comps["semantic"] >= 0.45:
                reasons.append(f"neural_semantic:{round(comps['semantic'], 2)}")
            elif comps["semantic"] >= 0.45:
                reasons.append(f"lexical_vec:{round(comps['semantic'], 2)}")
            if comps["keyword"] >= 0.25:
                reasons.append(f"keyword:{round(comps['keyword'], 2)}")
            if comps["symbol"] >= 0.25 and chunk.symbol_name:
                reasons.append(f"symbol:{chunk.symbol_name}")
            if chunk.file_path in graph_direct:
                reasons.append("graph:direct_dependent")
            elif chunk.file_path in graph_inferred:
                reasons.append("graph:inferred_neighbor")
            elif chunk.file_path in dep_neighbors:
                reasons.append("dep:import_neighbor")

            scored.append(RetrievalHit(chunk=chunk, score=total, components=comps, reasons=reasons))

        scored.sort(key=lambda h: h.score, reverse=True)

        # Stage 4: Optional Cross-Encoder Reranking (strictly gated by confidence spread so code quality never degrades)
        if use_reranker and self.reranker_backend is not None and scored:
            t_rr = time.perf_counter()
            pool = scored[: max(top_k * 2, 16)]
            passages = [
                f"File: {h.chunk.file_path}\nSymbol: {h.chunk.symbol_name or 'module'}\n{h.chunk.text[:1400]}"
                for h in pool
            ]
            rr_scores = self.reranker_backend.score_pairs(query, passages)
            spread = (max(rr_scores) - min(rr_scores)) if rr_scores else 0.0
            if rr_scores and max(rr_scores) >= 0.05 and spread >= 0.05:
                for hit, rr_s in zip(pool, rr_scores, strict=False):
                    hit.components["rerank"] = rr_s
                    hit.score = 0.65 * hit.score + 0.35 * rr_s
                    hit.reasons.append(f"rerank:{round(rr_s, 3)}")
                scored = sorted(pool, key=lambda h: h.score, reverse=True) + scored[len(pool) :]
            timings["rerank"] = round((time.perf_counter() - t_rr) * 1000.0, 2)

        # Stage 5: Overlapping-range deduplication, per-file diversity cap (<= 2 chunks/file initially), & token budget
        selected: list[RetrievalHit] = []
        seen_ranges: dict[str, list[tuple[int, int]]] = {}
        file_chunk_counts: dict[str, int] = {}
        tokens_used = 0
        overflow_hits: list[RetrievalHit] = []

        for hit in scored:
            if len(selected) >= top_k:
                break
            fp = hit.chunk.file_path
            s, e = hit.chunk.start_line, hit.chunk.end_line
            overlaps = any(not (e < rs or s > re_) for rs, re_ in seen_ranges.get(fp, ()))
            if overlaps:
                continue
            if file_chunk_counts.get(fp, 0) >= 2:
                overflow_hits.append(hit)
                continue
            est_tokens = max(20, len(hit.chunk.text) // 4)
            if tokens_used + est_tokens > token_budget and selected:
                continue
            selected.append(hit)
            seen_ranges.setdefault(fp, []).append((s, e))
            file_chunk_counts[fp] = file_chunk_counts.get(fp, 0) + 1
            tokens_used += est_tokens

        for hit in overflow_hits:
            if len(selected) >= top_k:
                break
            est_tokens = max(20, len(hit.chunk.text) // 4)
            if tokens_used + est_tokens > token_budget and selected:
                continue
            selected.append(hit)
            tokens_used += est_tokens

        timings["total"] = round((time.perf_counter() - t0) * 1000.0, 2)
        result = {
            "query": query,
            "query_classification": q_info,
            "mode": mode,
            "embedding_model": emb_id if use_dense else "lexical-hash-128d",
            "seed_files": sorted(seed_files),
            "hits": [h.to_dict() for h in selected],
            "tokens_used": tokens_used,
            "token_budget": token_budget,
            "graph_context": graph_impact_report,
            "timings_ms": timings,
            "cache_hit": False,
        }
        if len(self._query_cache) >= 128:
            self._query_cache.pop(next(iter(self._query_cache)), None)
        self._query_cache[cache_key] = result
        return result
