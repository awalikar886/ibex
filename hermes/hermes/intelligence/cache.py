from __future__ import annotations

from pathlib import Path
import time
from typing import Any

from hermes.intelligence.embeddings import get_embedding_backend
from hermes.intelligence.indexer import CodebaseIndex
from hermes.intelligence.knowledge_graph import CodeKnowledgeGraph
from hermes.intelligence.onboarding import onboard_project


class WorkspaceIntelligenceCache:
    """Versioned, workspace-isolated cache for CodebaseIndex, CodeKnowledgeGraph, and onboarding metadata.

    Keyed strictly by `(workspace_scope_id, resolved_root)` so private user workspaces never leak across tenants.
    """

    def __init__(self, max_workspaces: int = 32, min_rescan_interval_s: float = 0.0) -> None:
        self._indexes: dict[tuple[str, str], CodebaseIndex] = {}
        self._graphs: dict[tuple[str, str], tuple[int, CodeKnowledgeGraph]] = {}
        self._onboardings: dict[tuple[str, str], dict[str, Any]] = {}
        self._last_scan_ts: dict[tuple[str, str], float] = {}
        self._max_workspaces = max_workspaces
        self._min_rescan_interval_s = min_rescan_interval_s

    def _evict_if_needed(self) -> None:
        while len(self._indexes) > self._max_workspaces:
            oldest = next(iter(self._indexes))
            self._indexes.pop(oldest, None)
            self._graphs.pop(oldest, None)
            self._onboardings.pop(oldest, None)
            self._last_scan_ts.pop(oldest, None)

    def invalidate(self, scope_key: str) -> None:
        for key in list(self._indexes.keys()):
            if key[0] == scope_key:
                self._indexes.pop(key, None)
                self._graphs.pop(key, None)
                self._onboardings.pop(key, None)
                self._last_scan_ts.pop(key, None)

    def get_or_update_index(
        self,
        scope_key: str,
        root_path: str | Path,
        *,
        force_rescan: bool = False,
        embedding_model: str | None = None,
    ) -> tuple[CodebaseIndex, bool]:
        resolved = str(Path(root_path).resolve())
        key = (scope_key, resolved)
        now = time.perf_counter()

        backend = get_embedding_backend(embedding_model) if embedding_model else None

        existing = self._indexes.get(key)
        last_ts = self._last_scan_ts.get(key, 0.0)
        if existing is not None and not force_rescan and (now - last_ts) < self._min_rescan_interval_s:
            if backend is not None and existing.embedding_backend is None:
                existing.attach_embedding_backend(backend)
            return existing, True

        if existing is None:
            existing = CodebaseIndex(
                resolved,
                workspace_id=scope_key,
                embedding_backend=backend,
            )
            self._indexes[key] = existing
            cache_hit = False
        else:
            cache_hit = True
            if backend is not None and (
                existing.embedding_backend is None
                or getattr(existing.embedding_backend, "model_id", None) != backend.model_id
            ):
                existing.attach_embedding_backend(backend)

        existing.update_incremental()
        self._last_scan_ts[key] = now
        self._evict_if_needed()
        return existing, cache_hit

    def get_known_hashes(self, scope_key: str, root_path: str | Path) -> dict[str, str]:
        resolved = str(Path(root_path).resolve())
        existing = self._indexes.get((scope_key, resolved))
        return dict(existing.file_hashes) if existing else {}

    def update_index_from_agent_manifest(
        self,
        scope_key: str,
        root_path: str | Path,
        *,
        manifest: list[dict[str, Any]],
        uploaded_files: dict[str, str],
        embedding_model: str | None = None,
    ) -> tuple[CodebaseIndex, dict[str, Any]]:
        resolved = str(Path(root_path).resolve())
        key = (scope_key, resolved)
        backend = get_embedding_backend(embedding_model) if embedding_model else None
        existing = self._indexes.get(key)
        if existing is None:
            existing = CodebaseIndex(
                resolved,
                workspace_id=scope_key,
                embedding_backend=backend,
            )
            self._indexes[key] = existing
        elif backend is not None and (
            existing.embedding_backend is None
            or getattr(existing.embedding_backend, "model_id", None) != backend.model_id
        ):
            existing.attach_embedding_backend(backend)
        summary = existing.update_from_agent_manifest(manifest, uploaded_files)
        self._last_scan_ts[key] = time.perf_counter()
        self._evict_if_needed()
        return existing, summary

    def get_or_update_onboarding(
        self,
        scope_key: str,
        root_path: str | Path,
        *,
        force: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        resolved = str(Path(root_path).resolve())
        key = (scope_key, resolved)
        prev = self._onboardings.get(key)
        if prev is not None and not force:
            now = time.perf_counter()
            if (now - self._last_scan_ts.get(key, 0.0)) < self._min_rescan_interval_s:
                return prev, True

        overview = onboard_project(
            resolved,
            previous_snapshot={"fingerprint": prev["fingerprint"], "overview": prev} if prev else None,
            force=force,
        )
        self._onboardings[key] = overview
        return overview, bool(overview.get("incremental_hit"))

    def get_or_build_graph(
        self,
        scope_key: str,
        root_path: str | Path,
        *,
        index: CodebaseIndex,
        onboarding: dict[str, Any] | None = None,
        force: bool = False,
    ) -> CodeKnowledgeGraph:
        resolved = str(Path(root_path).resolve())
        key = (scope_key, resolved)
        cached = self._graphs.get(key)
        if cached is not None and not force and cached[0] == index.version:
            return cached[1]
        kg = CodeKnowledgeGraph(workspace_id=scope_key, repo_name=index.repo_id or "repo")
        kg.build_from_index(index, onboarding)
        self._graphs[key] = (index.version, kg)
        return kg


intelligence_cache = WorkspaceIntelligenceCache()


def get_or_update_cached_index(
    scope_key: str,
    root_path: str | Path,
    *,
    force_rescan: bool = False,
    embedding_model: str | None = None,
) -> tuple[CodebaseIndex, bool]:
    return intelligence_cache.get_or_update_index(
        scope_key,
        root_path,
        force_rescan=force_rescan,
        embedding_model=embedding_model,
    )
