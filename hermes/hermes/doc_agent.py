from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Any

from hermes.intelligence.indexer import CodebaseIndex
from hermes.intelligence.knowledge_graph import CodeKnowledgeGraph
from hermes.intelligence.onboarding import onboard_project


@dataclass
class StaleDocFinding:
    doc_file: str
    line: int
    referenced_token: str
    kind: str  # missing_symbol | missing_file | missing_endpoint
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "doc_file": self.doc_file,
            "line": self.line,
            "referenced_token": self.referenced_token,
            "kind": self.kind,
            "message": self.message,
        }


@dataclass
class DocAnalysisResult:
    doc_files_checked: list[str] = field(default_factory=list)
    stale_references: list[StaleDocFinding] = field(default_factory=list)
    generated_api_docs: str = ""
    generated_schema_docs: str = ""
    generated_module_docs: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "doc_files_checked": list(self.doc_files_checked),
            "stale_count": len(self.stale_references),
            "stale_references": [s.to_dict() for s in self.stale_references],
            "generated_api_docs": self.generated_api_docs,
            "generated_schema_docs": self.generated_schema_docs,
            "generated_module_docs": self.generated_module_docs,
        }


def detect_stale_docs(index: CodebaseIndex, workspace_root: Path | str | None = None) -> DocAnalysisResult:
    """Checks README/docs markdown for backticked callables or relative file paths missing from the current codebase."""
    root = Path(workspace_root) if workspace_root else index.root
    known_files = set(index.file_hashes.keys())
    known_symbols = {
        sym.name
        for syms in index.symbols_by_file.values()
        for sym in syms
    }

    doc_files = sorted(fp for fp in known_files if fp.lower().endswith(".md"))
    # Include root README.md even if excluded or not yet in chunks
    if (root / "README.md").is_file() and "README.md" not in doc_files:
        doc_files.insert(0, "README.md")

    stale: list[StaleDocFinding] = []
    for df in doc_files:
        text = index.file_texts.get(df, "")
        if not text and (root / df).is_file():
            try:
                text = (root / df).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            # Backticked function calls e.g. `old_func()`
            for m in re.finditer(r"`([A-Za-z_][A-Za-z0-9_]{2,})\(\)`", line):
                sym_name = m.group(1)
                if known_symbols and sym_name not in known_symbols:
                    stale.append(
                        StaleDocFinding(
                            doc_file=df,
                            line=lineno,
                            referenced_token=f"{sym_name}()",
                            kind="missing_symbol",
                            message=f"Document `{df}:{lineno}` references `{sym_name}()`, which is absent from indexed code.",
                        )
                    )
            # Backticked local file paths e.g. `src/old_file.py`
            for m in re.finditer(r"`([A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+\.(?:py|ts|tsx|js|jsx|sql))`", line):
                rel = m.group(1)
                if rel not in known_files and not (root / rel).exists():
                    stale.append(
                        StaleDocFinding(
                            doc_file=df,
                            line=lineno,
                            referenced_token=rel,
                            kind="missing_file",
                            message=f"Document `{df}:{lineno}` references missing path `{rel}`.",
                        )
                    )

    api_doc, schema_doc, mod_doc = generate_verified_documentation(index)
    return DocAnalysisResult(
        doc_files_checked=doc_files,
        stale_references=stale[:50],
        generated_api_docs=api_doc,
        generated_schema_docs=schema_doc,
        generated_module_docs=mod_doc,
    )


def generate_verified_documentation(
    index: CodebaseIndex,
    *,
    graph: CodeKnowledgeGraph | None = None,
) -> tuple[str, str, str]:
    """Generates API, Database Schema, and Module Reference docs using ONLY verified indexed symbols & graph nodes."""
    kg = graph
    if kg is None or not any(n.entity_type in ("api_endpoint", "database_model") for n in kg.nodes.values()):
        onb = onboard_project(index.root) if index.root.exists() else None
        kg = CodeKnowledgeGraph().build_from_index(index, onboarding=onb)
    endpoints = sorted((n for n in kg.nodes.values() if n.entity_type == "api_endpoint"), key=lambda n: (n.file_path or "", n.name))
    models = sorted((n for n in kg.nodes.values() if n.entity_type == "database_model"), key=lambda n: (n.file_path or "", n.name))

    api_lines = ["# Verified API Endpoints", ""]
    if endpoints:
        for ep in endpoints[:60]:
            api_lines.append(f"- `{ep.name}` (`{ep.file_path}`)")
    else:
        api_lines.append("No API endpoint decorators detected in indexed files.")

    schema_lines = ["# Verified Database Models & Schemas", ""]
    if models:
        for mdl in models[:60]:
            schema_lines.append(f"- **{mdl.name}** (`{mdl.file_path}`)")
    else:
        schema_lines.append("No database model classes detected in indexed files.")

    mod_lines = ["# Verified Module Inventory", ""]
    for fp in sorted(index.file_hashes.keys())[:80]:
        syms = index.symbols_by_file.get(fp, ())
        sym_preview = ", ".join(f"`{s.name}`" for s in syms[:8])
        suffix = f" — symbols: {sym_preview}" if sym_preview else ""
        mod_lines.append(f"- `{fp}`{suffix}")

    return "\n".join(api_lines), "\n".join(schema_lines), "\n".join(mod_lines)
