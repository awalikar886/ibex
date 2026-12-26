from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path
import re
import shutil
from typing import Any


@dataclass
class WorktreeSession:
    task_id: str
    repo_root: Path
    worktree_path: Path
    branch_name: str
    base_branch: str
    status: str = "active"  # active | merged | review_rejected | cleaned | failed
    merged: bool = False
    review_report: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "repo_root": str(self.repo_root),
            "worktree_path": str(self.worktree_path),
            "branch_name": self.branch_name,
            "base_branch": self.base_branch,
            "status": self.status,
            "merged": self.merged,
            "review_report": self.review_report,
        }


async def _run_git(cwd: Path, *args: str) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        "git",
        *args,
        cwd=str(cwd),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out_b, err_b = await proc.communicate()
    return (
        proc.returncode or 0,
        out_b.decode("utf-8", errors="replace").strip(),
        err_b.decode("utf-8", errors="replace").strip(),
    )


def evaluate_worktree_review(
    *,
    tests_passed: bool | None,
    critic_report: dict[str, Any] | None,
    verification_report: dict[str, Any] | None,
    diff_text: str,
) -> dict[str, Any]:
    """Review gate evaluated before merging an isolated task worktree into the base branch."""
    reasons: list[str] = []
    if tests_passed is False:
        reasons.append("Tests failed during validation.")
    if critic_report and critic_report.get("approved") is False:
        reasons.append(str(critic_report.get("summary") or "Critic review rejected changes."))
    sec = (critic_report or {}).get("security_review") or {}
    if sec.get("blocked") is True:
        reasons.append(str(sec.get("summary") or "Security review blocked merge."))
    if verification_report and verification_report.get("verified") is False:
        reasons.append("Independent verifier marked run as unverified.")
    if not diff_text.strip():
        reasons.append("No code diff to merge.")

    approved = len(reasons) == 0
    return {
        "approved_for_merge": approved,
        "reasons": reasons,
        "diff_bytes": len(diff_text.encode("utf-8", errors="replace")),
    }


class WorktreeManager:
    """Runs each agent task in its own git worktree and gates merge on review approval."""

    WORKTREE_ROOT_DIR = ".ibex-worktrees"

    async def is_git_repo(self, root_path: str | Path) -> bool:
        root = Path(root_path)
        if not root.exists() or not root.is_dir():
            return False
        code, out, _ = await _run_git(root, "rev-parse", "--is-inside-work-tree")
        if code != 0 or out.lower() != "true":
            return False
        # Require at least one HEAD commit so worktree add has a valid base ref
        head_code, _, _ = await _run_git(root, "rev-parse", "--verify", "HEAD")
        return head_code == 0

    async def create(self, root_path: str | Path, task_id: str) -> WorktreeSession | None:
        root = Path(root_path).resolve()
        if not await self.is_git_repo(root):
            return None

        _, base_branch, _ = await _run_git(root, "rev-parse", "--abbrev-ref", "HEAD")
        base_branch = base_branch or "HEAD"
        if base_branch == "HEAD":
            _, base_sha, _ = await _run_git(root, "rev-parse", "HEAD")
            base_branch = base_sha

        safe_id = re.sub(r"[^a-zA-Z0-9._-]+", "-", task_id).strip("-")[:48] or "task"
        branch = f"ibex/task-{safe_id}"
        wt_dir = root / self.WORKTREE_ROOT_DIR / safe_id
        wt_dir.parent.mkdir(parents=True, exist_ok=True)
        if wt_dir.exists():
            await _run_git(root, "worktree", "remove", "--force", str(wt_dir))
            shutil.rmtree(wt_dir, ignore_errors=True)
        await _run_git(root, "branch", "-D", branch)

        code, _, err = await _run_git(root, "worktree", "add", "-b", branch, str(wt_dir), "HEAD")
        if code != 0:
            raise RuntimeError(f"Failed to create git worktree: {err}")

        return WorktreeSession(
            task_id=task_id,
            repo_root=root,
            worktree_path=wt_dir,
            branch_name=branch,
            base_branch=base_branch,
        )

    async def diff(self, session: WorktreeSession) -> str:
        await _run_git(session.worktree_path, "add", "-N", ".")
        _, out, _ = await _run_git(session.worktree_path, "diff", "HEAD")
        return out[:250_000]

    async def review_and_merge(
        self,
        session: WorktreeSession,
        *,
        tests_passed: bool | None,
        critic_report: dict[str, Any] | None,
        verification_report: dict[str, Any] | None,
    ) -> dict[str, Any]:
        diff_text = await self.diff(session)
        review = evaluate_worktree_review(
            tests_passed=tests_passed,
            critic_report=critic_report,
            verification_report=verification_report,
            diff_text=diff_text,
        )
        session.review_report = review
        if not review["approved_for_merge"]:
            session.status = "review_rejected"
            session.merged = False
            return session.to_dict()

        # Commit staged/unstaged task work inside the worktree branch first
        _, status_out, _ = await _run_git(session.worktree_path, "status", "--porcelain")
        if status_out:
            await _run_git(session.worktree_path, "add", "-A")
            c_code, _, c_err = await _run_git(
                session.worktree_path,
                "-c",
                "user.name=Ibex Agent",
                "-c",
                "user.email=ibex-agent@local",
                "commit",
                "-m",
                f"ibex: reviewed task {session.task_id}",
            )
            if c_code != 0:
                session.status = "failed"
                session.review_report["merge_error"] = c_err
                return session.to_dict()

        m_code, _, m_err = await _run_git(
            session.repo_root,
            "-c",
            "user.name=Ibex Agent",
            "-c",
            "user.email=ibex-agent@local",
            "merge",
            "--no-ff",
            "-m",
            f"Merge {session.branch_name} after Hermes review",
            session.branch_name,
        )
        if m_code != 0:
            await _run_git(session.repo_root, "merge", "--abort")
            session.status = "failed"
            session.merged = False
            session.review_report["merge_error"] = m_err
            return session.to_dict()

        session.status = "merged"
        session.merged = True
        await self.cleanup(session, delete_branch=True)
        return session.to_dict()

    async def cleanup(self, session: WorktreeSession, *, delete_branch: bool = False) -> None:
        if session.worktree_path.exists():
            await _run_git(session.repo_root, "worktree", "remove", "--force", str(session.worktree_path))
            if session.worktree_path.exists():
                shutil.rmtree(session.worktree_path, ignore_errors=True)
        await _run_git(session.repo_root, "worktree", "prune")
        if delete_branch:
            await _run_git(session.repo_root, "branch", "-D", session.branch_name)
        if session.status == "active":
            session.status = "cleaned"
