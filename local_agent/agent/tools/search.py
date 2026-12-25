from __future__ import annotations

import fnmatch
import os
import re
from pathlib import Path
from typing import Any

from agent.security import PathSandbox, is_sensitive_path
from agent.tools.files import IGNORED_DIRS


def search_code(
    sandbox: PathSandbox,
    root_path: str,
    query: str,
    glob: str | None = None,
    max_results: int = 100,
    case_sensitive: bool = False,
) -> dict[str, Any]:
    root = sandbox.verify_workspace_root(root_path)
    flags = 0 if case_sensitive else re.IGNORECASE
    try:
        pattern = re.compile(query, flags)
    except re.error:
        pattern = re.compile(re.escape(query), flags)

    matches: list[dict[str, Any]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in IGNORED_DIRS)
        current = Path(dirpath)
        for fname in sorted(filenames):
            fpath = current / fname
            rel = fpath.relative_to(root).as_posix()
            if is_sensitive_path(rel):
                continue
            if glob and not fnmatch.fnmatch(rel, glob) and not fnmatch.fnmatch(fname, glob):
                continue
            try:
                raw = fpath.read_bytes()
                if b"\x00" in raw[:2048] or len(raw) > 1_000_000:
                    continue
                text = raw.decode("utf-8", errors="replace")
            except OSError:
                continue

            for lineno, line in enumerate(text.splitlines(), start=1):
                if pattern.search(line):
                    matches.append(
                        {
                            "path": rel,
                            "line": lineno,
                            "text": line[:400],
                        }
                    )
                    if len(matches) >= max_results:
                        return {"query": query, "matches": matches, "truncated": True}

    return {"query": query, "matches": matches, "truncated": False}
