from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re
import subprocess
from typing import Any

from hermes.brain.algorithms import analyze_change_impact
from hermes.intelligence.indexer import CodebaseIndex
from hermes.intelligence.knowledge_graph import CodeKnowledgeGraph
from hermes.testing_engine import discover_test_files

READONLY_GIT_SUBCOMMANDS = frozenset({"status", "diff", "log", "branch", "rev-parse", "merge-base", "show"})

RISKY_PATH_KEYWORDS = (
    "auth",
    "security",
    "approval",
    "sandbox",
    "permission",
    "migration",
    "alembic",
    "config",
    ".env",
    "crypto",
    "jwt",
    "token",
)


@dataclass
class GitIntelligenceReport:
    is_git_repo: bool
    branch: str | None = None
    changed_files: list[str] = field(default_factory=list)
    hunk_count: int = 0
    lines_added: int = 0
    lines_removed: int = 0
    explanation: str = ""
    recent_commits: list[str] = field(default_factory=list)
    impacted_modules: list[str] = field(default_factory=list)
    risky_modifications: list[dict[str, str]] = field(default_factory=list)
    potentially_missing_tests: list[str] = field(default_factory=list)
    suggested_commit_message: str = ""
    merge_conflict_files: list[dict[str, Any]] = field(default_factory=list)
    mutating_operations_policy: dict[str, Any] = field(
        default_factory=lambda: {
            "approval_required_for": ["git_commit", "git_push", "git_rebase", "git_reset", "branch_delete"],
            "uncommitted_user_changes_preserved": True,
        }
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "is_git_repo": self.is_git_repo,
            "branch": self.branch,
            "changed_files": list(self.changed_files),
            "hunk_count": self.hunk_count,
            "lines_added": self.lines_added,
            "lines_removed": self.lines_removed,
            "explanation": self.explanation,
            "recent_commits": list(self.recent_commits),
            "impacted_modules": list(self.impacted_modules),
            "risky_modifications": list(self.risky_modifications),
            "potentially_missing_tests": list(self.potentially_missing_tests),
            "suggested_commit_message": self.suggested_commit_message,
            "merge_conflict_files": list(self.merge_conflict_files),
            "mutating_operations_policy": dict(self.mutating_operations_policy),
        }


def _run_git_ro(repo_root: Path, args: list[str], timeout_seconds: int = 10) -> tuple[int, str, str]:
    if not args or args[0] not in READONLY_GIT_SUBCOMMANDS:
        raise PermissionError(f"Blocked non-readonly git subcommand in GitIntelligenceAgent: {args[:1]}")
    proc = subprocess.run(
        ["git", *args],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        timeout=timeout_seconds,
        check=False,
    )
    return proc.returncode, proc.stdout or "", proc.stderr or ""


def explain_merge_conflicts_in_text(file_path: str, text: str) -> list[dict[str, Any]]:
    """Parses standard Git conflict markers and explains both sides safely without mutating the file."""
    conflicts: list[dict[str, Any]] = []
    pattern = re.compile(r"<<<<<<<\s*([^\r\n]*)\r?\n(.*?)=======\r?\n(.*?)>>>>>>>\s*([^\r\n]*)", re.S)
    for idx, m in enumerate(pattern.finditer(text), start=1):
        ours_label = m.group(1).strip() or "HEAD"
        ours_body = m.group(2).strip()
        theirs_body = m.group(3).strip()
        theirs_label = m.group(4).strip() or "incoming"
        conflicts.append(
            {
                "file_path": file_path,
                "conflict_index": idx,
                "ours_ref": ours_label,
                "theirs_ref": theirs_label,
                "ours_lines": len(ours_body.splitlines()),
                "theirs_lines": len(theirs_body.splitlines()),
                "explanation": (
                    f"Conflict #{idx} in `{file_path}` between `{ours_label}` ({len(ours_body.splitlines())} lines) "
                    f"and `{theirs_label}` ({len(theirs_body.splitlines())} lines)."
                ),
            }
        )
    return conflicts


def suggest_commit_message(changed_files: list[str], diff_text: str) -> str:
    if not changed_files:
        return "chore: no local workspace changes detected"
    lower_all = " ".join(changed_files).lower()
    if all("test" in f.lower() for f in changed_files):
        kind = "test"
    elif all(f.lower().endswith(".md") or "/docs/" in f.lower() for f in changed_files):
        kind = "docs"
    elif "fix" in diff_text.lower() or "bug" in diff_text.lower() or "error" in diff_text.lower():
        kind = "fix"
    elif "refactor" in diff_text.lower():
        kind = "refactor"
    else:
        kind = "feat"

    scopes = sorted({f.split("/")[0] for f in changed_files if "/" in f})
    scope = scopes[0] if len(scopes) == 1 else "workspace"
    noun = Path(changed_files[0]).stem if len(changed_files) == 1 else f"{len(changed_files)} modules"
    return f"{kind}({scope}): update {noun}"


def explain_git_diff(
    diff_text: str,
    *,
    index: CodebaseIndex | None = None,
    graph: CodeKnowledgeGraph | None = None,
    recent_commits: list[str] | None = None,
    branch: str | None = None,
) -> GitIntelligenceReport:
    """Explains unified Git diffs, detects risky modifications, finds missing tests, and traces module impact."""
    changed_files: list[str] = []
    hunk_count = 0
    added = 0
    removed = 0

    for line in diff_text.splitlines():
        if line.startswith("+++ b/"):
            fp = line[6:].strip()
            if fp != "/dev/null" and fp not in changed_files:
                changed_files.append(fp)
        elif line.startswith("@@ "):
            hunk_count += 1
        elif line.startswith("+") and not line.startswith("+++"):
            added += 1
        elif line.startswith("-") and not line.startswith("---"):
            removed += 1

    impacted_modules: list[str] = []
    missing_tests: list[str] = []
    if index and changed_files:
        impact = analyze_change_impact(index, changed_files)
        imp_set = set(impact.direct_dependents) | set(impact.transitive_dependents)
        aff_tests = set(impact.affected_tests)
        if graph is not None:
            kg_imp = graph.impact_analysis(changed_files, max_hops=2)
            imp_set.update(kg_imp.get("direct_dependents", ()))
            imp_set.update(kg_imp.get("inferred_dependents", ()))
            aff_tests.update(kg_imp.get("affected_tests", ()))
        impacted_modules = sorted(imp_set)[:25]
        existing_tests = set(discover_test_files(index))
        for fp in changed_files:
            if fp in existing_tests or fp.endswith(".md"):
                continue
            stem = Path(fp).stem
            has_matching_test = any(stem in tf for tf in existing_tests) or (fp in aff_tests)
            if not has_matching_test and (fp.endswith(".py") or fp.endswith((".ts", ".tsx"))):
                missing_tests.append(fp)

    risky: list[dict[str, str]] = []
    for fp in changed_files:
        low = fp.lower()
        for kw in RISKY_PATH_KEYWORDS:
            if kw in low:
                risky.append({"file_path": fp, "reason": f"Touches sensitive `{kw}` surface"})
                break
    if removed > added + 40:
        risky.append({"file_path": changed_files[0] if changed_files else "diff", "reason": f"Large net deletion (-{removed}/+{added} lines)"})

    summary_parts = [
        f"{len(changed_files)} file(s) changed across {hunk_count} hunk(s) (+{added}/-{removed} lines).",
    ]
    if impacted_modules:
        summary_parts.append(f"Graph impact reaches {len(impacted_modules)} dependent module(s).")
    if risky:
        summary_parts.append(f"Flagged {len(risky)} risky modification(s) requiring careful review.")
    if missing_tests:
        summary_parts.append(f"Potentially missing test coverage for: {', '.join(missing_tests[:5])}.")

    return GitIntelligenceReport(
        is_git_repo=True,
        branch=branch,
        changed_files=changed_files,
        hunk_count=hunk_count,
        lines_added=added,
        lines_removed=removed,
        explanation=" ".join(summary_parts),
        recent_commits=list(recent_commits or []),
        impacted_modules=impacted_modules,
        risky_modifications=risky,
        potentially_missing_tests=missing_tests,
        suggested_commit_message=suggest_commit_message(changed_files, diff_text),
    )


def analyze_repository_git_intelligence(
    workspace_root: Path | str,
    *,
    index: CodebaseIndex | None = None,
    graph: CodeKnowledgeGraph | None = None,
    diff_override: str | None = None,
) -> GitIntelligenceReport:
    """Runs strictly read-only git inspection plus conflict detection & dependency-aware impact analysis."""
    root = Path(workspace_root)
    if diff_override is not None:
        return explain_git_diff(diff_override, index=index, graph=graph, branch="workspace")

    code, branch_out, err = _run_git_ro(root, ["rev-parse", "--abbrev-ref", "HEAD"])
    if code != 0:
        return GitIntelligenceReport(
            is_git_repo=False,
            explanation=f"Not an initialized Git repository ({err.strip() or 'no HEAD'}).",
        )
    branch = branch_out.strip()
    _, log_out, _ = _run_git_ro(root, ["log", "-n", "10", "--oneline"])
    recent_commits = [ln.strip() for ln in log_out.splitlines() if ln.strip()]

    _, diff_unstaged, _ = _run_git_ro(root, ["diff"])
    _, diff_staged, _ = _run_git_ro(root, ["diff", "--cached"])
    combined_diff = (diff_staged + "\n" + diff_unstaged).strip()

    report = explain_git_diff(combined_diff, index=index, graph=graph, recent_commits=recent_commits, branch=branch)

    # Also detect untracked modified or conflicted files from status
    _, st_out, _ = _run_git_ro(root, ["status", "--porcelain=v1"])
    conflicts: list[dict[str, Any]] = []
    for line in st_out.splitlines():
        if len(line) < 4:
            continue
        fp = line[3:].strip()
        if fp not in report.changed_files:
            report.changed_files.append(fp)
        candidate = root / fp
        if candidate.is_file():
            try:
                txt = candidate.read_text(encoding="utf-8", errors="replace")
                if "<<<<<<<" in txt and "=======" in txt:
                    conflicts.extend(explain_merge_conflicts_in_text(fp, txt))
            except OSError:
                pass
    report.merge_conflict_files = conflicts
    report.suggested_commit_message = suggest_commit_message(report.changed_files, combined_diff)
    return report
