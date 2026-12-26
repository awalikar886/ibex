from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from hermes.intelligence.indexer import CodebaseIndex


@dataclass(frozen=True)
class GraphNode:
    key: str
    entity_type: str  # repository | workspace | directory | file | module | class | function | method | api_endpoint | database_model | test | dependency
    name: str
    file_path: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "entity_type": self.entity_type,
            "name": self.name,
            "file_path": self.file_path,
            "metadata": dict(self.metadata),
        }


@dataclass(frozen=True)
class GraphEdge:
    src_key: str
    dst_key: str
    rel_type: str  # CONTAINS | IMPORTS | CALLS | INHERITS | IMPLEMENTS | DEPENDS_ON | TESTS | REFERENCES | DEFINES
    is_direct: bool = True
    evidence: str = ""
    confidence: float = 1.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "src_key": self.src_key,
            "dst_key": self.dst_key,
            "rel_type": self.rel_type,
            "is_direct": self.is_direct,
            "evidence": self.evidence,
            "confidence": round(self.confidence, 3),
        }


class CodeKnowledgeGraph:
    """Repository Knowledge Graph indexing structural, call, inheritance, API, DB model, and test edges."""

    def __init__(self, *, workspace_id: str | None = None, repo_name: str = "repo") -> None:
        self.workspace_id = workspace_id
        self.repo_name = repo_name
        self.nodes: dict[str, GraphNode] = {}
        self.edges: list[GraphEdge] = []
        self.outgoing: dict[str, list[GraphEdge]] = {}
        self.incoming: dict[str, list[GraphEdge]] = {}
        self.file_to_symbols: dict[str, list[str]] = {}
        self.symbol_by_name: dict[str, list[str]] = {}
        self.circular_dependencies: list[list[str]] = []

    def _add_node(self, node: GraphNode) -> None:
        self.nodes[node.key] = node

    def _add_edge(self, edge: GraphEdge) -> None:
        self.edges.append(edge)
        self.outgoing.setdefault(edge.src_key, []).append(edge)
        self.incoming.setdefault(edge.dst_key, []).append(edge)

    def build_from_index(
        self,
        index: CodebaseIndex,
        onboarding: dict[str, Any] | None = None,
    ) -> "CodeKnowledgeGraph":
        self.nodes.clear()
        self.edges.clear()
        self.outgoing.clear()
        self.incoming.clear()
        self.file_to_symbols.clear()
        self.symbol_by_name.clear()
        self.circular_dependencies = list(index.circular_dependencies)

        repo_key = f"repo:{index.repo_id}"
        self._add_node(GraphNode(repo_key, "repository", index.repo_id, metadata={"root": str(index.root)}))
        if self.workspace_id:
            ws_key = f"workspace:{self.workspace_id}"
            self._add_node(GraphNode(ws_key, "workspace", self.workspace_id))
            self._add_edge(GraphEdge(ws_key, repo_key, "CONTAINS", is_direct=True, evidence="workspace root"))

        seen_dirs: set[str] = set()
        seen_edge_keys: set[tuple[str, str, str]] = set()

        def add_unique_edge(edge: GraphEdge) -> None:
            ek = (edge.src_key, edge.dst_key, edge.rel_type)
            if ek not in seen_edge_keys:
                seen_edge_keys.add(ek)
                self._add_edge(edge)

        # 1. Directory -> File -> Module -> Symbol entities
        for rel_path in sorted(index.file_hashes.keys()):
            parent_dir = Path(rel_path).parent.as_posix()
            container_key = repo_key
            if parent_dir and parent_dir != ".":
                dir_key = f"dir:{parent_dir}"
                if parent_dir not in seen_dirs:
                    seen_dirs.add(parent_dir)
                    self._add_node(GraphNode(dir_key, "directory", parent_dir))
                    add_unique_edge(GraphEdge(repo_key, dir_key, "CONTAINS", is_direct=True, evidence="directory tree"))
                container_key = dir_key

            is_test_file = "test" in rel_path.lower() or ".spec." in rel_path.lower()
            file_key = f"file:{rel_path}"
            self._add_node(
                GraphNode(
                    file_key,
                    "test" if is_test_file else "file",
                    Path(rel_path).name,
                    file_path=rel_path,
                    metadata={"sha256": index.file_hashes.get(rel_path, "")},
                )
            )
            add_unique_edge(GraphEdge(container_key, file_key, "CONTAINS", is_direct=True, evidence=f"{rel_path}"))

            sym_keys: list[str] = []
            for sym in index.symbols_by_file.get(rel_path, ()):
                s_type = sym.kind if sym.kind in ("class", "method", "function", "model", "test", "interface", "type") else "function"
                if sym.kind == "async_function":
                    s_type = "function"
                sym_key = f"sym:{rel_path}:{sym.name}:{sym.line_start}"
                self._add_node(
                    GraphNode(
                        sym_key,
                        s_type,
                        sym.name,
                        file_path=rel_path,
                        metadata={
                            "kind": sym.kind,
                            "line_start": sym.line_start,
                            "line_end": sym.line_end,
                            "signature": sym.signature,
                            "parent_symbol": sym.parent_symbol,
                        },
                    )
                )
                sym_keys.append(sym_key)
                self.symbol_by_name.setdefault(sym.name, []).append(sym_key)
                add_unique_edge(GraphEdge(file_key, sym_key, "DEFINES", is_direct=True, evidence=f"AST line {sym.line_start}"))
                if sym.parent_symbol:
                    parent_matches = [
                        f"sym:{rel_path}:{ps.name}:{ps.line_start}"
                        for ps in index.symbols_by_file.get(rel_path, ())
                        if ps.name == sym.parent_symbol
                    ]
                    for pk in parent_matches:
                        add_unique_edge(GraphEdge(pk, sym_key, "CONTAINS", is_direct=True, evidence=f"{sym.parent_symbol}.{sym.name}"))
            self.file_to_symbols[rel_path] = sym_keys

        # 2. Internal imports + external dependency nodes
        for src_path, targets in index.edges.items():
            src_key = f"file:{src_path}"
            for dst_path in targets:
                dst_key = f"file:{dst_path}"
                if dst_key in self.nodes:
                    add_unique_edge(GraphEdge(src_key, dst_key, "IMPORTS", is_direct=True, evidence=f"{src_path} imports {dst_path}"))
                    if "test" in src_path.lower() or ".spec." in src_path.lower():
                        add_unique_edge(GraphEdge(src_key, dst_key, "TESTS", is_direct=True, evidence=f"test imports {dst_path}"))

        for src_path, raw_imps in index.imports_by_file.items():
            src_key = f"file:{src_path}"
            resolved_names = {Path(t).stem for t in index.edges.get(src_path, ())}
            for imp in raw_imps:
                top_pkg = imp.lstrip(".").split("/")[0].split(".")[0]
                if not top_pkg or imp.startswith(".") or imp.startswith("@/") or top_pkg in resolved_names:
                    continue
                dep_key = f"dep:{top_pkg}"
                if dep_key not in self.nodes:
                    self._add_node(GraphNode(dep_key, "dependency", top_pkg))
                add_unique_edge(GraphEdge(src_key, dep_key, "DEPENDS_ON", is_direct=True, evidence=f"import {imp}"))

        # 3. Call graph + Inheritance + Test inference edges
        for rel_path, syms in index.symbols_by_file.items():
            for sym in syms:
                sym_key = f"sym:{rel_path}:{sym.name}:{sym.line_start}"
                for base in sym.inherits:
                    base_name = base.split("[")[0].split("(")[0].strip()
                    for target_key in self.symbol_by_name.get(base_name, ()):
                        rel_t = "IMPLEMENTS" if self.nodes[target_key].entity_type == "interface" else "INHERITS"
                        add_unique_edge(
                            GraphEdge(
                                sym_key,
                                target_key,
                                rel_t,
                                is_direct=len(self.symbol_by_name.get(base_name, ())) == 1,
                                evidence=f"{sym.name} extends {base_name}",
                            )
                        )
                for called in sym.calls:
                    candidates = self.symbol_by_name.get(called, ())
                    if not candidates or len(candidates) > 6:
                        continue
                    is_unique = len(candidates) == 1
                    imported_files = set(index.edges.get(rel_path, ())) | {rel_path}
                    for target_key in candidates:
                        t_file = self.nodes[target_key].file_path
                        direct = is_unique or (t_file in imported_files)
                        conf = 1.0 if t_file in imported_files else (0.8 if is_unique else 0.45)
                        add_unique_edge(
                            GraphEdge(
                                sym_key,
                                target_key,
                                "CALLS",
                                is_direct=direct,
                                evidence=f"{sym.name} calls {called}()" + ("" if direct else " [inferred name match]"),
                                confidence=conf,
                            )
                        )

        # 4. Onboarding API Endpoints & Database Models -> REFERENCES edges
        if onboarding:
            for ep in onboarding.get("api_endpoints") or []:
                fpath = str(ep.get("file") or "")
                method = str(ep.get("method") or "GET")
                path = str(ep.get("path") or "/")
                ep_key = f"endpoint:{method} {path}@{fpath}"
                self._add_node(GraphNode(ep_key, "api_endpoint", f"{method} {path}", file_path=fpath, metadata=dict(ep)))
                if f"file:{fpath}" in self.nodes:
                    add_unique_edge(GraphEdge(f"file:{fpath}", ep_key, "DEFINES", is_direct=True, evidence=f"route {method} {path}"))

            for mdl in onboarding.get("database_schemas") or []:
                mname = str(mdl.get("name") or "")
                fpath = str(mdl.get("file") or "")
                mdl_key = f"model:{mname}@{fpath}"
                self._add_node(GraphNode(mdl_key, "database_model", mname, file_path=fpath, metadata=dict(mdl)))
                if f"file:{fpath}" in self.nodes:
                    add_unique_edge(GraphEdge(f"file:{fpath}", mdl_key, "DEFINES", is_direct=True, evidence=f"model {mname}"))

            # Connect files that import model files or mention model names via REFERENCES edges
            model_nodes = [n for n in self.nodes.values() if n.entity_type == "database_model"]
            for rel_path, text in index.file_texts.items():
                fkey = f"file:{rel_path}"
                for mn in model_nodes:
                    if mn.file_path == rel_path:
                        continue
                    if mn.name and mn.name in text:
                        direct = (mn.file_path in index.edges.get(rel_path, ()))
                        add_unique_edge(
                            GraphEdge(
                                fkey,
                                mn.key,
                                "REFERENCES",
                                is_direct=direct,
                                evidence=f"{rel_path} references {mn.name}",
                                confidence=0.95 if direct else 0.65,
                            )
                        )

        return self

    def impact_analysis(self, seed_files: list[str], *, max_hops: int = 3) -> dict[str, Any]:
        """GraphRAG traversal distinguishing direct edges vs transitive/inferred relationships with evidence."""
        seed_keys = [f"file:{fp}" for fp in seed_files if f"file:{fp}" in self.nodes]
        # Also include symbols inside seed files as starting seeds
        queue: deque[tuple[str, int, bool, list[str]]] = deque()
        visited_best: dict[str, bool] = {}  # key -> is_direct_path

        for sk in seed_keys:
            visited_best[sk] = True
            queue.append((sk, 0, True, []))
            for e in self.outgoing.get(sk, ()):
                if e.rel_type == "DEFINES":
                    visited_best[e.dst_key] = True
                    queue.append((e.dst_key, 0, True, []))

        direct_files: set[str] = set()
        inferred_files: set[str] = set()
        affected_endpoints: list[dict[str, Any]] = []
        affected_models: list[dict[str, Any]] = []
        affected_tests: set[str] = set()
        evidence_chains: list[dict[str, Any]] = []
        max_bfs_visits = 10_000

        while queue and len(visited_best) < max_bfs_visits:
            cur, depth, cur_direct, trace = queue.popleft()
            if depth >= max_hops:
                continue
            # Traverse reverse dependents (who imports/calls/tests/references me) AND forward defines/references
            neighbor_edges = list(self.incoming.get(cur, ())) + [
                e for e in self.outgoing.get(cur, ()) if e.rel_type in ("DEFINES", "REFERENCES", "INHERITS", "IMPLEMENTS")
            ]
            for edge in neighbor_edges:
                nxt = edge.src_key if edge.dst_key == cur else edge.dst_key
                step_direct = cur_direct and edge.is_direct and depth == 0
                prev_best = visited_best.get(nxt)
                if prev_best is True or (prev_best is False and not step_direct):
                    continue
                visited_best[nxt] = step_direct

                nxt_node = self.nodes.get(nxt)
                if not nxt_node:
                    continue
                step_label = f"{edge.rel_type}({edge.evidence or nxt_node.name})"
                new_trace = [*trace, step_label]

                fp = nxt_node.file_path
                if fp and fp not in seed_files:
                    if nxt_node.entity_type == "test" or "test" in fp.lower():
                        affected_tests.add(fp)
                    elif step_direct:
                        direct_files.add(fp)
                    else:
                        inferred_files.add(fp)

                if nxt_node.entity_type == "api_endpoint":
                    affected_endpoints.append(
                        {
                            "endpoint": nxt_node.name,
                            "file_path": fp,
                            "is_direct": step_direct,
                            "evidence": " -> ".join(new_trace),
                        }
                    )
                elif nxt_node.entity_type == "database_model":
                    affected_models.append(
                        {
                            "model": nxt_node.name,
                            "file_path": fp,
                            "is_direct": step_direct,
                            "evidence": " -> ".join(new_trace),
                        }
                    )

                if len(evidence_chains) < 35 and fp not in seed_files:
                    evidence_chains.append(
                        {
                            "target": fp or nxt_node.name,
                            "entity_type": nxt_node.entity_type,
                            "is_direct": step_direct,
                            "hops": depth + 1,
                            "path": " -> ".join(new_trace),
                        }
                    )

                queue.append((nxt, depth + 1, step_direct, new_trace))

        # Deduplicate inferred_files that already have direct paths
        inferred_only = sorted(inferred_files - direct_files)
        return {
            "seed_files": sorted(seed_files),
            "direct_dependents": sorted(direct_files),
            "inferred_dependents": inferred_only,
            "affected_tests": sorted(affected_tests),
            "affected_api_endpoints": affected_endpoints[:25],
            "affected_db_models": affected_models[:25],
            "circular_dependencies": self.circular_dependencies[:10],
            "evidence": evidence_chains,
        }

    def related_symbols(self, name_or_query: str, *, limit: int = 12) -> list[dict[str, Any]]:
        low = name_or_query.lower()
        results: list[dict[str, Any]] = []
        for sname, keys in self.symbol_by_name.items():
            if low in sname.lower() or sname.lower() in low:
                for sk in keys:
                    node = self.nodes[sk]
                    callers = [
                        self.nodes[e.src_key].name
                        for e in self.incoming.get(sk, ())
                        if e.rel_type == "CALLS" and e.src_key in self.nodes
                    ]
                    callees = [
                        self.nodes[e.dst_key].name
                        for e in self.outgoing.get(sk, ())
                        if e.rel_type == "CALLS" and e.dst_key in self.nodes
                    ]
                    results.append(
                        {
                            "symbol": node.name,
                            "entity_type": node.entity_type,
                            "file_path": node.file_path,
                            "signature": node.metadata.get("signature", ""),
                            "callers": callers[:8],
                            "callees": callees[:8],
                        }
                    )
                    if len(results) >= limit:
                        return results
        return results

    def summary(self) -> dict[str, Any]:
        counts_by_type: dict[str, int] = {}
        for n in self.nodes.values():
            counts_by_type[n.entity_type] = counts_by_type.get(n.entity_type, 0) + 1
        rel_counts: dict[str, int] = {}
        for e in self.edges:
            rel_counts[e.rel_type] = rel_counts.get(e.rel_type, 0) + 1
        return {
            "node_count": len(self.nodes),
            "edge_count": len(self.edges),
            "entities_by_type": counts_by_type,
            "relationships_by_type": rel_counts,
            "circular_dependencies": self.circular_dependencies,
        }
