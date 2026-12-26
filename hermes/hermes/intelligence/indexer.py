from __future__ import annotations

import ast
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import math
from pathlib import Path
import re
from typing import Any, Callable

from hermes.intelligence.onboarding import EXT_TO_LANG, ScannedFile, is_sensitive_file, scan_workspace_files

EMBEDDING_DIM = 128
INDEXABLE_EXTS: set[str] = {
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
    ".prisma",
    ".sql",
    ".md",
}


@dataclass(frozen=True)
class SymbolDef:
    name: str
    kind: str  # function | async_function | class | method | interface | type | model | endpoint | test
    file_path: str
    line_start: int
    line_end: int
    signature: str
    docstring: str = ""
    parent_symbol: str | None = None
    calls: tuple[str, ...] = ()
    inherits: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "file_path": self.file_path,
            "line_start": self.line_start,
            "line_end": self.line_end,
            "signature": self.signature,
            "docstring": self.docstring,
            "parent_symbol": self.parent_symbol,
            "calls": list(self.calls),
            "inherits": list(self.inherits),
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
    text_lower: str = ""
    token_set: frozenset[str] = frozenset()
    file_path_lower: str = ""
    symbol_name_lower: str = ""
    workspace_id: str | None = None
    repo_id: str | None = None
    language: str = "unknown"
    symbol_type: str = "module_block"
    parent_symbol: str | None = None
    imports: tuple[str, ...] = ()
    calls: tuple[str, ...] = ()
    content_hash: str = ""
    index_version: int = 1
    embedding_model: str = "lexical-hash-128d"
    embedding_version: str = "1"
    dense_vector: list[float] | None = None

    def __post_init__(self) -> None:
        if not self.text_lower and self.text:
            self.text_lower = self.text.lower()
        if not self.token_set and self.tokens:
            self.token_set = frozenset(self.tokens)
        if not self.file_path_lower:
            self.file_path_lower = self.file_path.lower()
        if not self.symbol_name_lower and self.symbol_name:
            self.symbol_name_lower = self.symbol_name.lower()
        if not self.content_hash and self.text:
            self.content_hash = hashlib.sha256(self.text.encode("utf-8", errors="ignore")).hexdigest()[:24]


_TOKEN_SPLIT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|\d+")
_CAMEL_RE = re.compile(r"([a-z0-9])([A-Z])")
_CALL_NAME_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]{2,})\s*\(")
_CALL_STOPWORDS = {
    "if", "for", "while", "switch", "catch", "return", "sizeof", "typeof", "await",
    "print", "len", "str", "int", "float", "bool", "dict", "list", "set", "tuple",
    "range", "enumerate", "zip", "sorted", "max", "min", "sum", "any", "all",
    "isinstance", "getattr", "setattr", "hasattr", "super", "type", "map", "filter",
}


def tokenize_code(text: str) -> list[str]:
    """Splits camelCase, snake_case, and identifiers into normalized lowercase tokens."""
    parts = _TOKEN_SPLIT_RE.findall(text)
    out: list[str] = []
    for part in parts:
        sub = _CAMEL_RE.sub(r"\1_\2", part).lower().split("_")
        for s in sub:
            if len(s) >= 2:
                out.append(s)
    return out


@lru_cache(maxsize=32768)
def _token_bucket_weights(tok: str, dim: int) -> tuple[tuple[int, float], ...]:
    """Cached hashed identifier + 3-gram indices so repeated tokens avoid repeated hashing."""
    buckets: dict[int, float] = {}
    idx = int.from_bytes(hashlib.blake2b(tok.encode("utf-8"), digest_size=4).digest(), "little") % dim
    buckets[idx] = buckets.get(idx, 0.0) + 1.0
    if len(tok) >= 4:
        for i in range(len(tok) - 2):
            gram = tok[i : i + 3]
            gidx = int.from_bytes(hashlib.blake2b(gram.encode("utf-8"), digest_size=4).digest(), "little") % dim
            buckets[gidx] = buckets.get(gidx, 0.0) + 0.35
    return tuple(buckets.items())


def semantic_vector(text: str, dim: int = EMBEDDING_DIM) -> list[float]:
    """Deterministic local L2-normalized hashed n-gram + identifier vector (lexical fallback)."""
    vec = [0.0] * dim
    tokens = tokenize_code(text)
    if not tokens:
        return vec
    for tok in tokens:
        for bidx, weight in _token_bucket_weights(tok, dim):
            vec[bidx] += weight
    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0:
        inv = 1.0 / norm
        vec = [v * inv for v in vec]
    return vec


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=False))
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


def _extract_python_calls(node: ast.AST) -> tuple[str, ...]:
    calls: list[str] = []
    seen: set[str] = set()
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call):
            cname = ""
            if isinstance(sub.func, ast.Name):
                cname = sub.func.id
            elif isinstance(sub.func, ast.Attribute):
                cname = sub.func.attr
            if cname and cname not in _CALL_STOPWORDS and cname not in seen:
                seen.add(cname)
                calls.append(cname)
                if len(calls) >= 24:
                    break
    return tuple(calls)


def _extract_regex_calls(snippet: str) -> tuple[str, ...]:
    seen: set[str] = set()
    calls: list[str] = []
    for m in _CALL_NAME_RE.finditer(snippet):
        cname = m.group(1)
        if cname not in _CALL_STOPWORDS and cname not in seen:
            seen.add(cname)
            calls.append(cname)
            if len(calls) >= 24:
                break
    return tuple(calls)


def _find_brace_block_end(lines: list[str], start_idx: int, max_scan: int = 160) -> int:
    """Brace-counting block boundary finder for JS/TS/Prisma structures (1-based line numbers)."""
    depth = 0
    seen_open = False
    end_limit = min(len(lines), start_idx + max_scan - 1)
    for ln in range(start_idx, end_limit + 1):
        line = lines[ln - 1]
        for ch in line:
            if ch == "{":
                depth += 1
                seen_open = True
            elif ch == "}" and seen_open:
                depth -= 1
                if depth <= 0:
                    return ln
    return min(len(lines), start_idx + 28)


def _parse_python(rel_path: str, text: str) -> tuple[list[SymbolDef], list[str]]:
    symbols: list[SymbolDef] = []
    imports: list[str] = []
    try:
        tree = ast.parse(text, filename=rel_path)
    except SyntaxError:
        return symbols, imports

    def _visit_fn(fn: ast.FunctionDef | ast.AsyncFunctionDef, parent_cls: str | None = None) -> None:
        is_async = isinstance(fn, ast.AsyncFunctionDef)
        is_test = fn.name.startswith("test_")
        kind = "test" if is_test else ("method" if parent_cls else ("async_function" if is_async else "function"))
        args = [a.arg for a in fn.args.args[:6]]
        sig = f"{'async ' if is_async else ''}def {fn.name}({', '.join(args)})"
        if parent_cls:
            sig = f"{parent_cls}.{sig}"
        doc = ast.get_docstring(fn) or ""
        end_ln = getattr(fn, "end_lineno", fn.lineno) or fn.lineno
        symbols.append(
            SymbolDef(
                name=fn.name,
                kind=kind,
                file_path=rel_path,
                line_start=fn.lineno,
                line_end=end_ln,
                signature=sig,
                docstring=doc[:240],
                parent_symbol=parent_cls,
                calls=_extract_python_calls(fn),
            )
        )

    for top in tree.body:
        if isinstance(top, (ast.FunctionDef, ast.AsyncFunctionDef)):
            _visit_fn(top, None)
        elif isinstance(top, ast.ClassDef):
            doc = ast.get_docstring(top) or ""
            bases = tuple(ast.unparse(b) if hasattr(ast, "unparse") else getattr(b, "id", "") for b in top.bases if getattr(b, "id", None) or hasattr(ast, "unparse"))
            kind = "model" if any("Base" in b for b in bases) else "class"
            symbols.append(
                SymbolDef(
                    name=top.name,
                    kind=kind,
                    file_path=rel_path,
                    line_start=top.lineno,
                    line_end=getattr(top, "end_lineno", top.lineno) or top.lineno,
                    signature=f"class {top.name}({', '.join(bases)})" if bases else f"class {top.name}",
                    docstring=doc[:240],
                    inherits=tuple(b for b in bases if b),
                )
            )
            for item in top.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    _visit_fn(item, parent_cls=top.name)

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.append(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            prefix = "." * node.level
            imports.append(f"{prefix}{node.module}")
    return symbols, imports


def _parse_js_ts(rel_path: str, text: str) -> tuple[list[SymbolDef], list[str]]:
    symbols: list[SymbolDef] = []
    imports: list[str] = []
    lines = text.splitlines()
    patterns = [
        (r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s+([A-Za-z0-9_$]+)\s*\(", "function"),
        (r"^\s*(?:export\s+)?class\s+([A-Za-z0-9_$]+)(?:\s+extends\s+([A-Za-z0-9_$]+))?\b", "class"),
        (r"^\s*(?:export\s+)?interface\s+([A-Za-z0-9_$]+)(?:\s+extends\s+([A-Za-z0-9_$,\s]+))?\b", "interface"),
        (r"^\s*(?:export\s+)?type\s+([A-Za-z0-9_$]+)\s*=", "type"),
        (r"^\s*(?:export\s+)?const\s+([A-Za-z0-9_$]+)\s*=\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z0-9_$]+)\s*=>", "function"),
    ]
    for idx, line in enumerate(lines, start=1):
        for pat, kind in patterns:
            m = re.match(pat, line)
            if m:
                name = m.group(1)
                inherits = (m.group(2).strip(),) if m.lastindex and m.lastindex >= 2 and m.group(2) else ()
                end_ln = _find_brace_block_end(lines, idx) if kind != "type" else min(len(lines), idx + 8)
                snippet = "\n".join(lines[idx - 1 : end_ln])
                actual_kind = "test" if name.startswith("test") or ".test." in rel_path else kind
                symbols.append(
                    SymbolDef(
                        name=name,
                        kind=actual_kind,
                        file_path=rel_path,
                        line_start=idx,
                        line_end=end_ln,
                        signature=line.strip()[:160],
                        calls=_extract_regex_calls(snippet),
                        inherits=inherits,
                    )
                )
                break

    for m in re.finditer(r'(?:from|import)\s+["\']([^"\']+)["\']|require\(\s*["\']([^"\']+)["\']\s*\)', text):
        spec = m.group(1) or m.group(2)
        if spec:
            imports.append(spec)
    return symbols, imports


def _parse_prisma(rel_path: str, text: str) -> tuple[list[SymbolDef], list[str]]:
    syms: list[SymbolDef] = []
    lines = text.splitlines()
    for idx, line in enumerate(lines, start=1):
        m = re.match(r"^\s*model\s+([A-Za-z0-9_]+)\s*\{", line)
        if m:
            end_ln = _find_brace_block_end(lines, idx)
            syms.append(SymbolDef(m.group(1), "model", rel_path, idx, end_ln, line.strip()))
    return syms, []


def _parse_sql(rel_path: str, text: str) -> tuple[list[SymbolDef], list[str]]:
    syms: list[SymbolDef] = []
    lines = text.splitlines()
    for idx, line in enumerate(lines, start=1):
        m = re.match(r"^\s*CREATE\s+TABLE(?:\s+IF\s+NOT\s+EXISTS)?\s+([A-Za-z0-9_\"`.]+)", line, re.I)
        if m:
            end_ln = min(len(lines), idx + 30)
            for ln in range(idx, min(len(lines), idx + 50) + 1):
                if ";" in lines[ln - 1]:
                    end_ln = ln
                    break
            syms.append(SymbolDef(m.group(1).strip('"`'), "model", rel_path, idx, end_ln, line.strip()[:140]))
    return syms, []


def _parse_markdown(rel_path: str, text: str) -> tuple[list[SymbolDef], list[str]]:
    syms: list[SymbolDef] = []
    lines = text.splitlines()
    headings: list[tuple[int, str]] = []
    for idx, line in enumerate(lines, start=1):
        m = re.match(r"^\s{0,3}(#{1,3})\s+(.+)$", line)
        if m:
            headings.append((idx, m.group(2).strip()[:100]))
    for i, (start_ln, title) in enumerate(headings[:20]):
        end_ln = (headings[i + 1][0] - 1) if i + 1 < len(headings) else len(lines)
        syms.append(SymbolDef(title, "section", rel_path, start_ln, max(start_ln, min(end_ln, start_ln + 60)), f"# {title}"))
    return syms, []


LanguageParserFn = Callable[[str, str], tuple[list[SymbolDef], list[str]]]

LANGUAGE_PARSERS: dict[str, LanguageParserFn] = {
    ".py": _parse_python,
    ".ts": _parse_js_ts,
    ".tsx": _parse_js_ts,
    ".js": _parse_js_ts,
    ".jsx": _parse_js_ts,
    ".mjs": _parse_js_ts,
    ".cjs": _parse_js_ts,
    ".prisma": _parse_prisma,
    ".sql": _parse_sql,
    ".md": _parse_markdown,
}


def register_language_parser(ext: str, parser: LanguageParserFn) -> None:
    """Extensible hook to support additional languages without modifying CodebaseIndex."""
    norm = ext if ext.startswith(".") else f".{ext}"
    INDEXABLE_EXTS.add(norm.lower())
    LANGUAGE_PARSERS[norm.lower()] = parser


class CodebaseIndex:
    """Incremental AST + semantic-boundary codebase index & dependency graph."""

    def __init__(
        self,
        root_path: str | Path,
        *,
        workspace_id: str | None = None,
        repo_id: str | None = None,
        embedding_backend: Any | None = None,
    ) -> None:
        self.root = Path(root_path).resolve()
        self.workspace_id = workspace_id
        self.repo_id = repo_id or self.root.name
        self.embedding_backend = embedding_backend
        self.version: int = 0
        self.file_hashes: dict[str, str] = {}
        self.file_sizes: dict[str, int] = {}
        self.file_line_counts: dict[str, int] = {}
        self.file_mtimes: dict[str, int] = {}
        self.file_texts: dict[str, str] = {}
        self.symbols_by_file: dict[str, list[SymbolDef]] = {}
        self.imports_by_file: dict[str, list[str]] = {}
        self.chunks_by_file: dict[str, list[IndexedChunk]] = {}
        self.edges: dict[str, list[str]] = {}
        self.reverse_edges: dict[str, list[str]] = {}
        self.circular_dependencies: list[list[str]] = []
        self.last_changes: dict[str, Any] = {"added": [], "modified": [], "removed": [], "renamed": []}

    def update_incremental(
        self,
        files: list[ScannedFile] | None = None,
        *,
        file_contents: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        if files is not None:
            scanned = files
        else:
            known = {
                p: (
                    self.file_sizes.get(p, -1),
                    self.file_mtimes.get(p, -1),
                    self.file_hashes.get(p, ""),
                    self.file_line_counts.get(p, 0),
                )
                for p in self.file_hashes
            }
            scanned = scan_workspace_files(self.root, known_stats=known or None)
        active_map = {f.path: f for f in scanned if f.ext in INDEXABLE_EXTS and f.size <= 220_000}

        removed_paths: list[str] = []
        removed_hashes: dict[str, str] = {}
        for stale_path in list(self.file_hashes.keys()):
            if stale_path not in active_map:
                removed_hashes[stale_path] = self.file_hashes.pop(stale_path, "")
                self.file_sizes.pop(stale_path, None)
                self.file_line_counts.pop(stale_path, None)
                self.file_mtimes.pop(stale_path, None)
                self.file_texts.pop(stale_path, None)
                self.symbols_by_file.pop(stale_path, None)
                self.imports_by_file.pop(stale_path, None)
                self.chunks_by_file.pop(stale_path, None)
                removed_paths.append(stale_path)

        added_paths: list[str] = []
        modified_paths: list[str] = []
        unchanged = 0
        pending_embed_chunks: list[IndexedChunk] = []

        all_paths = set(active_map.keys())
        for rel_path, f in active_map.items():
            prev_hash = self.file_hashes.get(rel_path)
            if f.sha256 and prev_hash == f.sha256:
                unchanged += 1
                continue
            if file_contents is not None:
                text_opt = file_contents.get(rel_path)
                if text_opt is None:
                    continue
                text = text_opt
            else:
                try:
                    text = (self.root / rel_path).read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
            if prev_hash is None:
                added_paths.append(rel_path)
            else:
                modified_paths.append(rel_path)

            self.file_hashes[rel_path] = f.sha256
            self.file_sizes[rel_path] = f.size
            self.file_line_counts[rel_path] = f.line_count
            self.file_mtimes[rel_path] = f.mtime_ns
            self.file_texts[rel_path] = text
            symbols, raw_imports = self._parse_file(rel_path, f.ext, text)
            self.symbols_by_file[rel_path] = symbols
            self.imports_by_file[rel_path] = raw_imports
            file_chunks = self._build_chunks(
                rel_path,
                text,
                symbols,
                raw_imports=raw_imports,
                language=EXT_TO_LANG.get(f.ext, "unknown"),
                content_hash=f.sha256,
                next_version=self.version + 1,
            )
            self.chunks_by_file[rel_path] = file_chunks
            pending_embed_chunks.extend(file_chunks)

        # Detect renamed files cleanly via identical SHA256 digest across removed -> added
        renamed_records: list[dict[str, str]] = []
        if removed_hashes and added_paths:
            hash_to_removed: dict[str, list[str]] = {}
            for old_p, old_h in removed_hashes.items():
                if old_h:
                    hash_to_removed.setdefault(old_h, []).append(old_p)
            remaining_added: list[str] = []
            for new_p in added_paths:
                new_h = self.file_hashes.get(new_p, "")
                candidates = hash_to_removed.get(new_h)
                if candidates:
                    old_p = candidates.pop(0)
                    renamed_records.append({"from": old_p, "to": new_p, "sha256": new_h})
                    if old_p in removed_paths:
                        removed_paths.remove(old_p)
                else:
                    remaining_added.append(new_p)
            added_paths = remaining_added

        updated = len(added_paths) + len(modified_paths) + len(renamed_records)
        removed = len(removed_paths)
        if pending_embed_chunks and self.embedding_backend is not None:
            self._populate_dense_embeddings(pending_embed_chunks)

        self.last_changes = {
            "added": added_paths,
            "modified": modified_paths,
            "removed": removed_paths,
            "renamed": renamed_records,
        }
        if updated > 0 or removed > 0 or self.version == 0:
            self.version += 1
            for ch in pending_embed_chunks:
                ch.index_version = self.version
            self._rebuild_dependency_graph(all_paths)

        return {
            "updated": updated,
            "added": len(added_paths),
            "modified": len(modified_paths),
            "renamed": len(renamed_records),
            "removed": removed,
            "unchanged": unchanged,
            "total": len(all_paths),
        }

    def _populate_dense_embeddings(self, chunks: list[IndexedChunk]) -> None:
        if not self.embedding_backend or not chunks:
            return
        texts = [
            f"{ch.language} | {ch.file_path} | {ch.symbol_name or ''}\n{ch.text[:2400]}"
            for ch in chunks
        ]
        vecs = self.embedding_backend.embed_passages(texts)
        model_id = getattr(self.embedding_backend, "model_id", "unknown")
        model_ver = getattr(self.embedding_backend, "version", "1")
        for ch, vec in zip(chunks, vecs, strict=False):
            ch.dense_vector = vec
            ch.embedding_model = model_id
            ch.embedding_version = model_ver

    def attach_embedding_backend(self, backend: Any, *, reembed: bool = False) -> int:
        """Upgrades chunks with neural embeddings (incremental or full model re-embedding)."""
        self.embedding_backend = backend
        target_model = getattr(backend, "model_id", "unknown")
        to_embed: list[IndexedChunk] = []
        for ch in self.all_chunks():
            if reembed or ch.dense_vector is None or ch.embedding_model != target_model:
                to_embed.append(ch)
        if to_embed:
            self._populate_dense_embeddings(to_embed)
            self.version += 1
        return len(to_embed)

    def _parse_file(self, rel_path: str, ext: str, text: str) -> tuple[list[SymbolDef], list[str]]:
        parser = LANGUAGE_PARSERS.get(ext.lower())
        if parser:
            return parser(rel_path, text)
        return [], []

    def _build_chunks(
        self,
        rel_path: str,
        text: str,
        symbols: list[SymbolDef],
        *,
        raw_imports: list[str] | None = None,
        language: str = "unknown",
        content_hash: str = "",
        next_version: int = 1,
    ) -> list[IndexedChunk]:
        lines = text.splitlines()
        chunks: list[IndexedChunk] = []
        covered_ranges: list[tuple[int, int]] = []
        imp_tuple = tuple(raw_imports or ())

        # Skip redundant outer class container chunk when nested methods exist and class > 45 lines
        method_parents = {s.parent_symbol for s in symbols if s.parent_symbol}

        for sym in symbols[:45]:
            if sym.kind == "class" and sym.name in method_parents and (sym.line_end - sym.line_start) > 45:
                # Keep class header + doc/fields chunk so class doc & bases remain searchable without drowning methods
                s = max(1, sym.line_start)
                e = min(len(lines), s + 18)
            else:
                s = max(1, sym.line_start)
                e = min(len(lines), max(s, sym.line_end))
                if e - s > 90:
                    e = s + 90

            snippet = "\n".join(lines[s - 1 : e])
            if not snippet.strip():
                continue
            chunks.append(
                IndexedChunk(
                    chunk_id=f"{rel_path}:{s}-{e}",
                    file_path=rel_path,
                    symbol_name=sym.name,
                    start_line=s,
                    end_line=e,
                    text=snippet,
                    tokens=tokenize_code(f"{rel_path} {sym.name} {sym.docstring} {snippet}"),
                    vector=semantic_vector(f"{sym.signature}\n{sym.docstring}\n{snippet}"),
                    workspace_id=self.workspace_id,
                    repo_id=self.repo_id,
                    language=language,
                    symbol_type=sym.kind,
                    parent_symbol=sym.parent_symbol,
                    imports=imp_tuple,
                    calls=sym.calls,
                    content_hash=content_hash,
                    index_version=next_version,
                )
            )
            covered_ranges.append((s, e))

        # Add semantic fallback blocks for top-level / module glue or uncovered code
        if not chunks or len(lines) > 35:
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
                        workspace_id=self.workspace_id,
                        repo_id=self.repo_id,
                        language=language,
                        symbol_type="module_block",
                        imports=imp_tuple,
                        content_hash=content_hash,
                        index_version=next_version,
                    )
                )
                if len(chunks) >= 48:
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

    def update_from_agent_manifest(
        self,
        manifest: list[dict[str, Any]],
        uploaded_files: dict[str, str],
    ) -> dict[str, Any]:
        """Incrementally indexes a remote agent repository from a {path, sha256} manifest + changed file contents."""
        scanned: list[ScannedFile] = []
        for entry in manifest:
            rel = str(entry.get("path") or "").replace("\\", "/").strip()
            if not rel or is_sensitive_file(rel):
                continue
            ext = str(entry.get("ext") or Path(rel).suffix.lower())
            scanned.append(
                ScannedFile(
                    path=rel,
                    size=int(entry.get("size") or len(uploaded_files.get(rel, "").encode("utf-8"))),
                    mtime_ns=int(entry.get("mtime_ns") or 0),
                    sha256=str(entry.get("sha256") or ""),
                    ext=ext,
                    line_count=int(entry.get("line_count") or 0),
                )
            )
        return self.update_incremental(files=scanned, file_contents=uploaded_files)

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
