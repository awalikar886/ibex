from __future__ import annotations

import ast
import difflib
import hashlib
import json
from pathlib import Path
from typing import Any

from hermes.brain.algorithms import analyze_change_impact, assess_operation_risk
from hermes.intelligence.indexer import CodebaseIndex


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _check_js_brackets(content: str) -> tuple[bool, str | None]:
    pairs = {"(": ")", "[": "]", "{": "}"}
    closing = {")", "]", "}"}
    stack: list[str] = []
    in_str: str | None = None
    escaped = False
    i = 0
    n = len(content)
    while i < n:
        ch = content[i]
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == in_str:
                in_str = None
            i += 1
            continue
        if ch == "/" and i + 1 < n and content[i + 1] == "/":
            nl = content.find("\n", i)
            i = n if nl == -1 else nl + 1
            continue
        if ch == "/" and i + 1 < n and content[i + 1] == "*":
            end = content.find("*/", i + 2)
            if end == -1:
                return False, "Unterminated /* block comment"
            i = end + 2
            continue
        if ch in ('"', "'", "`"):
            in_str = ch
        elif ch in pairs:
            stack.append(pairs[ch])
        elif ch in closing:
            if not stack or stack[-1] != ch:
                return False, f"Unmatched closing bracket '{ch}'"
            stack.pop()
        i += 1
    if in_str and in_str != "`":
        return False, f"Unterminated string literal ({in_str})"
    if stack:
        return False, f"Unclosed bracket(s): expected {''.join(reversed(stack))}"
    return True, None


def validate_syntax(path: str, content: str) -> tuple[bool, str | None]:
    lower = path.lower()
    if lower.endswith(".py"):
        try:
            ast.parse(content, filename=path)
            return True, None
        except SyntaxError as exc:
            return False, f"Python SyntaxError at line {exc.lineno}: {exc.msg}"
    if lower.endswith(".json"):
        try:
            json.loads(content)
            return True, None
        except json.JSONDecodeError as exc:
            return False, f"Invalid JSON at line {exc.lineno}: {exc.msg}"
    if lower.endswith((".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")):
        return _check_js_brackets(content)
    return True, None


def build_patch_proposal(
    *,
    root_path: str | Path,
    path: str,
    proposed_content: str,
    description: str = "",
    index: CodebaseIndex | None = None,
) -> dict[str, Any]:
    root = Path(root_path).resolve()
    rel = path.replace("\\", "/").lstrip("/")
    target = (root / rel).resolve()
    if target != root and not target.is_relative_to(root):
        raise PermissionError(f"Path escapes workspace root: {path}")

    existed = target.exists() and target.is_file()
    original_content = target.read_text(encoding="utf-8", errors="replace") if existed else ""
    original_hash = _sha256_text(original_content)

    diff_lines = list(
        difflib.unified_diff(
            original_content.splitlines(keepends=True),
            proposed_content.splitlines(keepends=True),
            fromfile=f"a/{rel}",
            tofile=f"b/{rel}",
        )
    )
    additions = sum(1 for ln in diff_lines if ln.startswith("+") and not ln.startswith("+++"))
    deletions = sum(1 for ln in diff_lines if ln.startswith("-") and not ln.startswith("---"))

    syntax_ok, syntax_err = validate_syntax(rel, proposed_content)
    impact = analyze_change_impact(index, [rel]).to_dict() if index else {
        "target_files": [rel],
        "direct_dependents": [],
        "transitive_dependents": [],
        "affected_tests": [],
        "risk_score": 0.1,
    }
    risk = assess_operation_risk("write_file", {"path": rel}, float(impact.get("risk_score", 0.0)))

    return {
        "path": rel,
        "action": "modify" if existed else "create",
        "original_hash": original_hash,
        "original_content": original_content,
        "proposed_content": proposed_content,
        "diff": "".join(diff_lines),
        "additions": additions,
        "deletions": deletions,
        "description": description or f"{'Update' if existed else 'Create'} {rel}",
        "dependency_impact": impact,
        "risk_level": risk.risk_level,
        "syntax_valid": syntax_ok,
        "validation_error": syntax_err,
        "status": "pending",
    }


def apply_patch_set_transactionally(
    root_path: str | Path,
    items: list[dict[str, Any]],
    *,
    selected_paths: list[str] | None = None,
    force_overwrite: bool = False,
) -> dict[str, Any]:
    """Validates file hashes & syntax first, writes selected items, and snapshots for atomic rollback."""
    root = Path(root_path).resolve()
    chosen = set(selected_paths) if selected_paths is not None else {i["path"] for i in items}
    to_apply = [i for i in items if i["path"] in chosen and i.get("status") != "rejected"]
    if not to_apply:
        return {"applied": [], "rollback_snapshot": []}

    # Phase 1: Conflict + syntax validation BEFORE mutating disk
    for item in to_apply:
        rel = item["path"]
        target = (root / rel).resolve()
        if target != root and not target.is_relative_to(root):
            raise PermissionError(f"Path escapes workspace root: {rel}")
        if not item.get("syntax_valid", True):
            raise ValueError(f"Syntax check failed for {rel}: {item.get('validation_error')}")
        if not force_overwrite and target.exists():
            current_hash = _sha256_text(target.read_text(encoding="utf-8", errors="replace"))
            if item.get("original_hash") and current_hash != item["original_hash"]:
                raise RuntimeError(
                    f"Conflict detected on '{rel}': file modified externally since patch was staged."
                )

    # Phase 2: Capture snapshot and apply with failure rollback
    rollback_snapshot: list[dict[str, Any]] = []
    applied_paths: list[str] = []
    try:
        for item in to_apply:
            rel = item["path"]
            target = (root / rel).resolve()
            existed = target.exists()
            prev_text = target.read_text(encoding="utf-8", errors="replace") if existed else ""
            rollback_snapshot.append(
                {"path": rel, "existed": existed, "previous_content": prev_text}
            )
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(str(item["proposed_content"]), encoding="utf-8", newline="\n")
            item["status"] = "applied"
            applied_paths.append(rel)
    except Exception:
        rollback_patch_set(root, rollback_snapshot)
        raise

    return {"applied": applied_paths, "rollback_snapshot": rollback_snapshot}


def rollback_patch_set(
    root_path: str | Path,
    rollback_snapshot: list[dict[str, Any]],
) -> list[str]:
    """Restores modified files and deletes newly created files from snapshot safely."""
    root = Path(root_path).resolve()
    restored: list[str] = []
    for snap in reversed(rollback_snapshot):
        rel = str(snap["path"])
        target = (root / rel).resolve()
        if target != root and not target.is_relative_to(root):
            continue
        if snap.get("existed"):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(str(snap.get("previous_content", "")), encoding="utf-8", newline="\n")
        else:
            if target.exists():
                target.unlink()
        restored.append(rel)
    return restored
