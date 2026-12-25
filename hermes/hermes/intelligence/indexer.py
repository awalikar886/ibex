from __future__ import annotations

import ast
from dataclasses import dataclass, field
import hashlib
import math
from pathlib import Path
import re
from typing import Any

from hermes.intelligence.onboarding import ScannedFile, scan_workspace_files

EMBEDDING_DIM = 128
INDEXABLE_EXTS: set[str] = {
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".mjs",
    ".prisma",
    ".sql",
    ".md",
}


@dataclass(frozen=True)
class SymbolDef:
    name: str
    kind: str  # function | async_function | class | interface | type | model | endpoint
    file_path: str
    line_start: int
    line_end: int
    signature: str
    docstring: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "file_path": self.file_path,
            "line_start": self.line_start,
            "line_end": self.line_end,
            "signature": self.signature,
            "docstring": self.docstring,
        }


@dataclass
class IndexedChunk:
    chunk_id: str
    file_path: str
    symbol_name: str | None
    start_line: int
    end_line: int
    text: str
    tokens: list[str]
    vector: list[float]


def tokenize_code(text: str) -> list[str]:
    """Splits camelCase, snake_case, and identifiers into normalized lowercase tokens."""
    parts = re.findall(r"[A-Za-z_][A-Za-z0-9_]*|\d+", text)
    out: list[str] = []
    for part in parts:
        sub = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", part).lower().split("_")
        for s in sub:
            if len(s) >= 2:
                out.append(s)
    return out


def semantic_vector(text: str, dim: int = EMBEDDING_DIM) -> list[float]:
    """Deterministic local L2-normalized hashed n-gram + identifier embedding (zero paid cost)."""
    vec = [0.0] * dim
    tokens = tokenize_code(text)
    if not tokens:
        return vec
    for tok in tokens:
        idx = int.from_bytes(hashlib.blake2b(tok.encode("utf-8"), digest_size=4).digest(), "little") % dim
        vec[idx] += 1.0
        if len(tok) >= 4:
            for i in range(len(tok) - 2):
                gram = tok[i : i + 3]
                gidx = (
                    int.from_bytes(hashlib.blake2b(gram.encode("utf-8"), digest_size=4).digest(), "little")
                    % dim
                )
                vec[gidx] += 0.35
    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0:
        vec = [v / norm for v in vec]
    return vec


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    return max(0.0, min(1.0, dot))


def find_circular_dependencies(edges: dict[str, list[str]]) -> list[list[str]]:
    """Tarjan's strongly connected components algorithm to detect circular imports."""
    index_counter = 0
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    cycles: list[list[str]] = []

    all_nodes = sorted(set(edges.keys()) | {dst for dsts in edges.values() for dst in dsts})

    def strongconnect(node: str) -> None:
        nonlocal index_counter
        indices[node] = index_counter
        lowlink[node] = index_counter
        index_counter += 1
        stack.append(node)
        on_stack.add(node)

        for nxt in edges.get(node, ()):
            if nxt not in indices:
                strongconnect(nxt)
                lowlink[node] = min(lowlink[node], lowlink[nxt])
            elif nxt in on_stack:
                lowlink[node] = min(lowlink[node], indices[nxt])

        if lowlink[node] == indices[node]:
            scc: list[str] = []
            while True:
                w = stack.pop()
                on_stack.discard(w)
                scc.append(w)
                if w == node:
                    break
            if len(scc) > 1 or node in edges.get(node, ()):
                cycles.append(sorted(scc))

    for n in all_nodes:
        if n not in indices:
            strongconnect(n)
    return cycles


class CodebaseIndex:
    """Incremental AST + structural codebase index & dependency graph."""

    def __init__(self, root_path: str | Path) -> None:
        self.root = Path(root_path).resolve()
        self.file_hashes: dict[str, str] = {}
        self.file_mtimes: dict[str, int] = {}
        self.file_texts: dict[str, str] = {}
        self.symbols_by_file: dict[str, list[SymbolDef]] = {}
        self.imports_by_file: dict[str, list[str]] = {}
        self.chunks_by_file: dict[str, list[IndexedChunk]] = {}
        self.edges: dict[str, list[str]] = {}
        self.reverse_edges: dict[str, list[str]] = {}
        self.circular_dependencies: list[list[str]] = []

    def update_incremental(self, files: list[ScannedFile] | None = None) -> dict[str, int]:
        scanned = files if files is not None else scan_workspace_files(self.root)
        active_map = {f.path: f for f in scanned if f.ext in INDEXABLE_EXTS and f.size <= 220_000}

        removed = 0
        updated = 0
        unchanged = 0

        for stale_path in list(self.file_hashes.keys()):
            if stale_path not in active_map:
                self.file_hashes.pop(stale_path, None)
                self.file_mtimes.pop(stale_path, None)
                self.file_texts.pop(stale_path, None)
                self.symbols_by_file.pop(stale_path, None)
                self.imports_by_file.pop(stale_path, None)
                self.chunks_by_file.pop(stale_path, None)
                removed += 1

        all_paths = set(active_map.keys())
        for rel_path, f in active_map.items():
            if f.sha256 and self.file_hashes.get(rel_path) == f.sha256:
                unchanged += 1
                continue
            try:
                text = (self.root / rel_path).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            self.file_hashes[rel_path] = f.sha256
            self.file_mtimes[rel_path] = f.mtime_ns
            self.file_texts[rel_path] = text
            symbols, raw_imports = self._parse_file(rel_path, f.ext, text)
            self.symbols_by_file[rel_path] = symbols
            self.imports_by_file[rel_path] = raw_imports
            self.chunks_by_file[rel_path] = self._build_chunks(rel_path, text, symbols)
            updated += 1

        self._rebuild_dependency_graph(all_paths)
        return {"updated": updated, "removed": removed, "unchanged": unchanged, "total": len(all_paths)}

    def _parse_file(self, rel_path: str, ext: str, text: str) -> tuple[list[SymbolDef], list[str]]:
        if ext == ".py":
            return self._parse_python(rel_path, text)
        if ext in (".ts", ".tsx", ".js", ".jsx", ".mjs"):
            return self._parse_js_ts(rel_path, text)
        if ext == ".prisma":
            syms: list[SymbolDef] = []
            lines = text.splitlines()
            for idx, line in enumerate(lines, start=1):
                m = re.match(r"^\s*model\s+([A-Za-z0-9_]+)\s*\{", line)
                if m:
                    syms.append(SymbolDef(m.group(1), "model", rel_path, idx, min(len(lines), idx + 20), line.strip()))
            return syms, []
        return [], []

    def _parse_python(self, rel_path: str, text: str) -> tuple[list[SymbolDef], list[str]]:
        symbols: list[SymbolDef] = []
        imports: list[str] = []
        try:
            tree = ast.parse(text, filename=rel_path)
        except SyntaxError:
            return symbols, imports

        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                kind = "async_function" if isinstance(node, ast.AsyncFunctionDef) else "function"
                args = [a.arg for a in node.args.args[:6]]
                sig = f"{'async ' if kind == 'async_function' else ''}def {node.name}({', '.join(args)})"
                doc = ast.get_docstring(node) or ""
                symbols.append(
                    SymbolDef(
                        name=node.name,
                        kind=kind,
                        file_path=rel_path,
                        line_start=node.lineno,
                        line_end=getattr(node, "end_lineno", node.lineno) or node.lineno,
                        signature=sig,
                        docstring=doc[:200],
                    )
                )
            elif isinstance(node, ast.ClassDef):
                doc = ast.get_docstring(node) or ""
                symbols.append(
                    SymbolDef(
                        name=node.name,
                        kind="class",
                        file_path=rel_path,
                        line_start=node.lineno,
                        line_end=getattr(node, "end_lineno", node.lineno) or node.lineno,
                        signature=f"class {node.name}",
                        docstring=doc[:200],
                    )
                )
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    imports.append(alias.name)
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    prefix = "." * node.level
                    imports.append(f"{prefix}{node.module}")
        return symbols, imports

    def _parse_js_ts(self, rel_path: str, text: str) -> tuple[list[SymbolDef], list[str]]:
        symbols: list[SymbolDef] = []
        imports: list[str] = []
        lines = text.splitlines()
        total = len(lines)
        patterns = [
            (r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s+([A-Za-z0-9_$]+)\s*\(", "function"),
            (r"^\s*(?:export\s+)?class\s+([A-Za-z0-9_$]+)\b", "class"),
            (r"^\s*(?:export\s+)?interface\s+([A-Za-z0-9_$]+)\b", "interface"),
            (r"^\s*(?:export\s+)?type\s+([A-Za-z0-9_$]+)\s*=", "type"),
            (r"^\s*(?:export\s+)?const\s+([A-Za-z0-9_$]+)\s*=\s*(?:async\s*)?\(", "function"),
        ]
        for idx, line in enumerate(lines, start=1):
            for pat, kind in patterns:
                m = re.match(pat, line)
                if m:
                    symbols.append(
                        SymbolDef(
                            name=m.group(1),
                            kind=kind,
                            file_path=rel_path,
                            line_start=idx,
                            line_end=min(total, idx + 25),
                            signature=line.strip()[:140],
                        )
                    )
                    break

        for m in re.finditer(r'(?:from|import)\s+["\']([^"\']+)["\']|require\(\s*["\']([^"\']+)["\']\s*\)', text):
            spec = m.group(1) or m.group(2)
            if spec:
                imports.append(spec)
        return symbols, imports

    def _build_chunks(self, rel_path: str, text: str, symbols: list[SymbolDef]) -> list[IndexedChunk]:
        lines = text.splitlines()
        chunks: list[IndexedChunk] = []
        covered_ranges: list[tuple[int, int]] = []

        for sym in symbols[:30]:
            s = max(1, sym.line_start)
            e = min(len(lines), max(s, sym.line_end))
            if e - s > 80:
                e = s + 80
            snippet = "\n".join(lines[s - 1 : e])
            chunks.append(
                IndexedChunk(
                    chunk_id=f"{rel_path}:{s}-{e}",
                    file_path=rel_path,
                    symbol_name=sym.name,
                    start_line=s,
                    end_line=e,
                    text=snippet,
                    tokens=tokenize_code(f"{rel_path} {sym.name} {snippet}"),
                    vector=semantic_vector(f"{sym.signature}\n{snippet}"),
                )
            )
            covered_ranges.append((s, e))

        # Add sliding window file chunks for files with few symbols or uncovered sections
        if not chunks or len(lines) > 40:
            step = 50
            for start in range(1, max(2, len(lines) + 1), step):
                end = min(len(lines), start + 59)
                if any(cs <= start and end <= ce for cs, ce in covered_ranges):
                    continue
                snippet = "\n".join(lines[start - 1 : end])
                if not snippet.strip():
                    continue
                chunks.append(
                    IndexedChunk(
                        chunk_id=f"{rel_path}:{start}-{end}",
                        file_path=rel_path,
                        symbol_name=None,
                        start_line=start,
                        end_line=end,
                        text=snippet,
                        tokens=tokenize_code(f"{rel_path} {snippet}"),
                        vector=semantic_vector(snippet),
                    )
                )
                if len(chunks) >= 35:
                    break
        return chunks

    def _resolve_import(self, src_path: str, spec: str, all_paths: set[str]) -> str | None:
        src_dir = Path(src_path).parent
        candidates: list[str] = []

        if spec.startswith("@/"):
            rel_base = spec[2:]
            for root_prefix in ("frontend/src/", "client/src/", "src/"):
                candidates.append(f"{root_prefix}{rel_base}")
        elif spec.startswith("."):
            if src_path.endswith(".py") and "/" not in spec:
                dots = len(spec) - len(spec.lstrip("."))
                mod_part = spec.lstrip(".").replace(".", "/")
                base_dir = src_dir
                for _ in range(max(0, dots - 1)):
                    base_dir = base_dir.parent
                candidates.append((base_dir / mod_part).as_posix())
            else:
                candidates.append((src_dir / spec).as_posix())
        elif "/" not in spec and src_path.endswith(".py"):
            mod_rel = spec.replace(".", "/")
            candidates.append((src_dir / mod_rel).as_posix())
            for prefix in ("", "backend/", "hermes/", "local_agent/", "server/"):
                candidates.append(f"{prefix}{mod_rel}")

        exts = ("", ".ts", ".tsx", ".js", ".jsx", ".py", "/index.ts", "/index.tsx", "/index.js", "/__init__.py")
        for cand in candidates:
            norm = Path(cand).as_posix()
            # Resolve `..` cleanly
            parts: list[str] = []
            for p in norm.split("/"):
                if p in ("", "."):
                    continue
                if p == "..":
                    if parts:
                        parts.pop()
                else:
                    parts.append(p)
            clean_base = "/".join(parts)
            for ext in exts:
                full = f"{clean_base}{ext}"
                if full in all_paths and full != src_path:
                    return full
        return None

    def _rebuild_dependency_graph(self, all_paths: set[str]) -> None:
        edges: dict[str, list[str]] = {}
        rev: dict[str, list[str]] = {}
        for src in sorted(all_paths):
            resolved_targets: list[str] = []
            for raw_imp in self.imports_by_file.get(src, ()):
                target = self._resolve_import(src, raw_imp, all_paths)
                if target and target not in resolved_targets:
                    resolved_targets.append(target)
                    rev.setdefault(target, []).append(src)
            edges[src] = resolved_targets
        self.edges = edges
        self.reverse_edges = {k: sorted(v) for k, v in rev.items()}
        self.circular_dependencies = find_circular_dependencies(edges)

    def all_symbols(self) -> list[SymbolDef]:
        out: list[SymbolDef] = []
        for syms in self.symbols_by_file.values():
            out.extend(syms)
        return out

    def all_chunks(self) -> list[IndexedChunk]:
        out: list[IndexedChunk] = []
        for chunks in self.chunks_by_file.values():
            out.extend(chunks)
        return out

    def dependency_graph_summary(self) -> dict[str, Any]:
        return {
            "node_count": len(self.edges),
            "edge_count": sum(len(v) for v in self.edges.values()),
            "edges": self.edges,
            "reverse_edges": self.reverse_edges,
            "circular_dependencies": self.circular_dependencies,
        }
