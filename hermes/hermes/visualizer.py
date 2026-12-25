from __future__ import annotations

import re
from typing import Any

from hermes.intelligence.indexer import CodebaseIndex


def _safe_id(raw: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_]", "_", raw)
    if not cleaned or cleaned[0].isdigit():
        cleaned = f"n_{cleaned}"
    return cleaned[:48]


def _safe_label(raw: str) -> str:
    return raw.replace('"', "'").replace("\n", " ").strip()[:60]


def generate_architecture_mermaid(onboarding: dict[str, Any], index: CodebaseIndex) -> dict[str, Any]:
    """Part 12: Generates Mermaid diagrams (system, API flow, ER, dependency graph, auth, agents)."""
    frameworks = onboarding.get("frameworks") or []
    endpoints = onboarding.get("api_endpoints") or []
    db_models = onboarding.get("database_schemas") or []
    auth_mechs = onboarding.get("auth_mechanisms") or []
    test_fws = onboarding.get("test_frameworks") or []
    cycles = index.circular_dependencies

    # 1. High-level System Architecture
    fw_label = ", ".join(frameworks[:5]) if frameworks else "Application Stack"
    sys_lines = [
        "flowchart LR",
        f'  UI["Client / UI Layer ({_safe_label(fw_label)})"]',
        f'  API["API & Services ({len(endpoints)} endpoints)"]',
        f'  DB["Database / ORM ({len(db_models)} models)"]',
        f'  AUTH["Auth & Security ({_safe_label(", ".join(auth_mechs) or "Standard")})"]',
        f'  TESTS["Verification ({_safe_label(", ".join(test_fws) or "Test Suite")})"]',
        "  UI -->|HTTP / WebSocket| API",
        "  UI -.->|Session / Token| AUTH",
        "  API -->|Authorize| AUTH",
        "  API -->|Queries / Migrations| DB",
        "  TESTS -.->|Verifies| UI",
        "  TESTS -.->|Verifies| API",
    ]

    # 2. API Flow Diagram
    api_lines = [
        "sequenceDiagram",
        "  participant Client as User Browser",
        "  participant Auth as Auth Guard",
        "  participant API as Backend Router",
        "  participant Data as Database / Agent",
        "  Client->>Auth: Send request + credentials",
        "  Auth-->>API: Verified caller context",
    ]
    for ep in endpoints[:8]:
        method = str(ep.get("method", "GET"))
        path = _safe_label(str(ep.get("path", "/")))
        api_lines.append(f"  API->>Data: {method} {path}")
    if not endpoints:
        api_lines.append("  API->>Data: Handle application action")
    api_lines.append("  API-->>Client: JSON / Streaming response")

    # 3. Database ER Diagram
    er_lines = ["erDiagram"]
    if db_models:
        model_names = {m["name"] for m in db_models if m.get("name")}
        for m in db_models[:12]:
            mname = _safe_id(str(m.get("name", "Entity")))
            er_lines.append(f"  {mname} {{")
            for fld in (m.get("fields") or [])[:6]:
                parts = str(fld).split(":")
                f_type = re.sub(r"[^A-Za-z0-9_]", "", (parts[1] if len(parts) > 1 else "string").strip()) or "string"
                f_name = _safe_id(parts[0].strip())
                er_lines.append(f"    {f_type} {f_name}")
            if not (m.get("fields") or []):
                er_lines.append("    string id")
            er_lines.append("  }")
        for m in db_models[:12]:
            mname = _safe_id(str(m.get("name", "Entity")))
            for rel in m.get("relations") or []:
                if rel in model_names and rel != m.get("name"):
                    er_lines.append(f"  {mname} ||--o{{ {_safe_id(rel)} : references")
    else:
        er_lines.extend(
            [
                "  WORKSPACE {",
                "    string id",
                "    string root_path",
                "  }",
                "  AGENT_RUN {",
                "    string id",
                "    string status",
                "  }",
                "  WORKSPACE ||--o{ AGENT_RUN : executes",
            ]
        )

    # 4. Module Dependency Graph (top connected files)
    dep_lines = ["flowchart TD"]
    ranked_files = sorted(
        index.edges.keys(),
        key=lambda f: len(index.edges.get(f, ())) + len(index.reverse_edges.get(f, ())),
        reverse=True,
    )[:18]
    ranked_set = set(ranked_files)
    cycle_nodes = {n for c in cycles for n in c}
    for fp in ranked_files:
        nid = _safe_id(fp)
        short = _safe_label(fp.rsplit("/", 2)[-2] + "/" + fp.rsplit("/", 1)[-1] if "/" in fp else fp)
        dep_lines.append(f'  {nid}["{short}"]')
    edge_count = 0
    for src in ranked_files:
        for dst in index.edges.get(src, ()):
            if dst in ranked_set and edge_count < 32:
                arrow = "-. cycle .->" if (src in cycle_nodes and dst in cycle_nodes) else "-->"
                dep_lines.append(f"  {_safe_id(src)} {arrow} {_safe_id(dst)}")
                edge_count += 1
    if not ranked_files:
        dep_lines.append('  EMPTY["No indexed source dependencies yet"]')

    # 5. Auth Flow Diagram
    auth_desc = ", ".join(auth_mechs) if auth_mechs else "Session / Token Auth"
    auth_lines = [
        "sequenceDiagram",
        "  participant User",
        f'  participant Gate as "{_safe_label(auth_desc)}"',
        "  participant Service as Protected Resource",
        "  User->>Gate: Sign-in / Token exchange",
        "  Gate-->>User: Signed session / token",
        "  User->>Service: Request with auth context",
        "  Service-->>User: Authorized response",
    ]

    # 6. Multi-Agent Collaboration Diagram
    agent_lines = [
        "flowchart TD",
        '  M["Manager Agent"] --> P["Planner Agent (DAG)"]',
        '  P --> R["Research & Architecture"]',
        '  P --> C["Coding Agent"]',
        '  C --> T["Testing & Browser Agent"]',
        '  T -->|Failures| D["Debugging Agent (RCA)"]',
        '  D --> C',
        '  C --> S["Security & Code Review"]',
        '  S --> MEM["Memory & Checkpoints"]',
    ]

    health_score = max(
        0,
        100
        - len(cycles) * 15
        - (10 if not test_fws else 0)
        - (5 if len(endpoints) > 0 and not auth_mechs else 0),
    )

    return {
        "health_score": health_score,
        "circular_dependencies": cycles,
        "metrics": {
            "files": onboarding.get("file_count", len(index.file_hashes)),
            "lines": onboarding.get("total_lines", 0),
            "endpoints": len(endpoints),
            "models": len(db_models),
            "dependency_edges": sum(len(v) for v in index.edges.values()),
            "circular_dependency_count": len(cycles),
        },
        "diagrams": {
            "architecture": "\n".join(sys_lines),
            "api_flow": "\n".join(api_lines),
            "er_diagram": "\n".join(er_lines),
            "dependency_graph": "\n".join(dep_lines),
            "auth_flow": "\n".join(auth_lines),
            "agent_collaboration": "\n".join(agent_lines),
        },
    }
