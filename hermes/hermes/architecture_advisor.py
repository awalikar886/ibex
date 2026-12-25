from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from hermes.intelligence.indexer import CodebaseIndex
from hermes.intelligence.knowledge_graph import CodeKnowledgeGraph
from hermes.intelligence.onboarding import onboard_project


@dataclass
class ArchitectureRisk:
    risk_id: str
    category: str  # circular_dependency | high_coupling | low_cohesion | boundary_violation | scalability
    severity: str  # low | medium | high
    files: list[str]
    evidence: str
    recommendation: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "risk_id": self.risk_id,
            "category": self.category,
            "severity": self.severity,
            "files": list(self.files),
            "evidence": self.evidence,
            "recommendation": self.recommendation,
        }


@dataclass
class ArchitectureAdviceReport:
    module_metrics: list[dict[str, Any]] = field(default_factory=list)
    directory_boundaries: dict[str, int] = field(default_factory=dict)
    circular_dependencies: list[list[str]] = field(default_factory=list)
    api_to_db_traces: list[dict[str, Any]] = field(default_factory=list)
    risks: list[ArchitectureRisk] = field(default_factory=list)
    mermaid_diagram: str = ""
    health_score: int = 100
    summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "module_metrics": list(self.module_metrics),
            "directory_boundaries": dict(self.directory_boundaries),
            "circular_dependencies": list(self.circular_dependencies),
            "api_to_db_traces": list(self.api_to_db_traces),
            "risks": [r.to_dict() for r in self.risks],
            "mermaid_diagram": self.mermaid_diagram,
            "health_score": self.health_score,
            "summary": self.summary,
        }


def _top_layer(path: str) -> str:
    parts = [p for p in path.replace("\\", "/").split("/") if p]
    if len(parts) <= 1:
        return "root"
    return "/".join(parts[:2])


def analyze_architecture_advice(
    index: CodebaseIndex,
    *,
    graph: CodeKnowledgeGraph | None = None,
    coupling_threshold: int = 8,
) -> ArchitectureAdviceReport:
    """Produces evidence-grounded coupling/cohesion analysis, boundary maps, API-DB relationships, and Mermaid diagrams."""
    kg = graph
    if kg is None:
        onb = onboard_project(index.root) if index.root.exists() else None
        kg = CodeKnowledgeGraph().build_from_index(index, onboarding=onb)
    elif not any(n.entity_type in ("api_endpoint", "database_model") for n in kg.nodes.values()) and index.root.exists():
        onb = onboard_project(index.root)
        kg = CodeKnowledgeGraph(workspace_id=kg.workspace_id, repo_name=kg.repo_name).build_from_index(index, onboarding=onb)
    all_files = sorted(index.file_hashes.keys())
    dir_counts: dict[str, int] = defaultdict(int)
    for fp in all_files:
        dir_counts[_top_layer(fp)] += 1

    module_metrics: list[dict[str, Any]] = []
    risks: list[ArchitectureRisk] = []

    for fp in all_files:
        ce = len(index.edges.get(fp, ()))  # efferent coupling (imports out)
        ca = len(index.reverse_edges.get(fp, ()))  # afferent coupling (depended on by)
        instability = round(ce / (ca + ce), 3) if (ca + ce) > 0 else 0.0
        symbols = index.symbols_by_file.get(fp, ())
        line_count = index.file_line_counts.get(fp, len(index.file_texts.get(fp, "").splitlines()))
        cohesion = round(min(1.0, len(symbols) / max(1.0, line_count / 35.0)), 2) if line_count > 0 else 1.0

        module_metrics.append(
            {
                "file_path": fp,
                "layer": _top_layer(fp),
                "afferent_coupling": ca,
                "efferent_coupling": ce,
                "instability": instability,
                "symbol_count": len(symbols),
                "line_count": line_count,
                "cohesion_estimate": cohesion,
            }
        )

        if ce + ca >= coupling_threshold:
            risks.append(
                ArchitectureRisk(
                    risk_id=f"coupling:{fp}",
                    category="high_coupling",
                    severity="medium" if ce + ca < coupling_threshold * 2 else "high",
                    files=[fp],
                    evidence=f"`{fp}` has fan-in={ca}, fan-out={ce} (total coupling={ca + ce}, instability={instability}).",
                    recommendation=f"Extract stable interfaces or split `{fp}` to reduce cross-module fan-in/fan-out.",
                )
            )
        if line_count > 500 and cohesion < 0.4:
            risks.append(
                ArchitectureRisk(
                    risk_id=f"cohesion:{fp}",
                    category="low_cohesion",
                    severity="medium",
                    files=[fp],
                    evidence=f"`{fp}` has {line_count} lines across {len(symbols)} indexed symbols (cohesion={cohesion}).",
                    recommendation=f"Decompose `{fp}` into smaller single-purpose submodules.",
                )
            )

    cycles = [list(c) for c in index.circular_dependencies]
    for cyc in cycles:
        risks.append(
            ArchitectureRisk(
                risk_id=f"cycle:{'->'.join(cyc[:3])}",
                category="circular_dependency",
                severity="high",
                files=cyc,
                evidence=f"Import cycle: {' -> '.join(cyc)}.",
                recommendation="Introduce an abstraction layer or move shared schemas/types into a neutral leaf module.",
            )
        )

    # Trace API endpoints to downstream files / DB models from Knowledge Graph
    api_traces: list[dict[str, Any]] = []
    endpoint_nodes = [n for n in kg.nodes.values() if n.entity_type == "api_endpoint"]
    db_files = {
        n.file_path
        for n in kg.nodes.values()
        if n.entity_type == "database_model" and n.file_path
    }
    for ep in endpoint_nodes[:25]:
        ep_file = ep.file_path or ""
        deps = sorted(index.edges.get(ep_file, ()))
        touches_db = [d for d in deps if d in db_files or "model" in d.lower() or "db" in d.lower()]
        api_traces.append(
            {
                "endpoint": ep.name,
                "file_path": ep_file,
                "direct_dependencies": deps[:10],
                "database_links": touches_db[:10],
            }
        )

    # Build Mermaid layer/dependency diagram grounded strictly in real indexed directories & files
    layer_edges: set[tuple[str, str]] = set()
    for src, targets in index.edges.items():
        sl = _top_layer(src)
        for dst in targets:
            dl = _top_layer(dst)
            if sl != dl:
                layer_edges.add((sl, dl))

    mermaid_lines = ["flowchart LR"]
    if layer_edges:
        for sl, dl in sorted(layer_edges)[:25]:
            s_id = sl.replace("/", "_").replace("-", "_").replace(".", "_")
            d_id = dl.replace("/", "_").replace("-", "_").replace(".", "_")
            mermaid_lines.append(f'    {s_id}["{sl}"] --> {d_id}["{dl}"]')
    else:
        for layer_name in sorted(dir_counts.keys())[:10]:
            lid = layer_name.replace("/", "_").replace("-", "_").replace(".", "_")
            mermaid_lines.append(f'    {lid}["{layer_name} ({dir_counts[layer_name]} files)"]')

    module_metrics.sort(key=lambda m: (m["afferent_coupling"] + m["efferent_coupling"], m["line_count"]), reverse=True)
    penalty = len(cycles) * 12 + sum(6 if r.severity == "high" else 3 for r in risks if r.category != "circular_dependency")
    health = max(25, 100 - min(75, penalty))

    summary = (
        f"Evaluated {len(all_files)} files across {len(dir_counts)} layers: "
        f"{len(cycles)} circular dependencies, {len(api_traces)} API endpoints mapped, "
        f"{len(risks)} architecture findings (health {health}/100)."
    )
    return ArchitectureAdviceReport(
        module_metrics=module_metrics[:30],
        directory_boundaries=dict(sorted(dir_counts.items())),
        circular_dependencies=cycles,
        api_to_db_traces=api_traces,
        risks=risks[:25],
        mermaid_diagram="\n".join(mermaid_lines),
        health_score=health,
        summary=summary,
    )
