from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import math
import re
from typing import Any, Literal

from hermes.intelligence.indexer import CodebaseIndex, cosine_similarity, semantic_vector

MemoryTier = Literal["short_term", "project", "long_term"]
MemoryLayer = Literal["working", "episodic", "semantic", "procedural"]
MemoryCategory = Literal[
    "architecture",
    "requirement",
    "decision",
    "convention",
    "tech_stack",
    "error_resolution",
    "task_outcome",
    "solution",
    "failed_approach",
    "known_bug",
    "debugging_history",
    "test_result",
    "dependency",
    "tool_usage",
    "deployment",
    "preference",
    "refactoring_history",
    "known_limitation",
]

VALID_LAYERS: frozenset[str] = frozenset({"working", "episodic", "semantic", "procedural"})
VALID_CATEGORIES: frozenset[str] = frozenset(
    {
        "architecture",
        "requirement",
        "decision",
        "convention",
        "tech_stack",
        "error_resolution",
        "task_outcome",
        "solution",
        "failed_approach",
        "known_bug",
        "debugging_history",
        "test_result",
        "dependency",
        "tool_usage",
        "deployment",
        "preference",
        "refactoring_history",
        "known_limitation",
    }
)

_CATEGORY_DEFAULT_LAYER: dict[str, MemoryLayer] = {
    "architecture": "semantic",
    "requirement": "semantic",
    "convention": "semantic",
    "tech_stack": "semantic",
    "dependency": "semantic",
    "decision": "semantic",
    "known_limitation": "semantic",
    "task_outcome": "episodic",
    "debugging_history": "episodic",
    "test_result": "episodic",
    "tool_usage": "episodic",
    "known_bug": "episodic",
    "failed_approach": "episodic",
    "refactoring_history": "episodic",
    "solution": "procedural",
    "error_resolution": "procedural",
    "deployment": "procedural",
    "preference": "working",
}

_SECRET_PATTERNS = (
    (re.compile(r"\b(sk-[A-Za-z0-9_\-]{16,}|nvapi-[A-Za-z0-9_\-]{16,}|gsk_[A-Za-z0-9_\-]{16,}|AIza[0-9A-Za-z_\-]{20,})\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]{16,}", re.I), r"\1[REDACTED_TOKEN]"),
    (re.compile(r"((?:API_KEY|SECRET|PASSWORD|TOKEN|PRIVATE_KEY)\s*[=:]\s*)[\"']?[^\s\"']{6,}[\"']?", re.I), r"\1[REDACTED]"),
)

_TOKEN_RE = re.compile(r"[a-z0-9_]+")


def default_layer_for_category(category: str, tier: str = "project") -> MemoryLayer:
    if category in _CATEGORY_DEFAULT_LAYER:
        return _CATEGORY_DEFAULT_LAYER[category]
    if tier == "short_term":
        return "working"
    if tier == "long_term":
        return "procedural"
    return "semantic"


def redact_secrets(text: str) -> str:
    cleaned = text
    for pat, repl in _SECRET_PATTERNS:
        cleaned = pat.sub(repl, cleaned)
    return cleaned


def content_digest(title: str, content: str) -> str:
    norm = re.sub(r"\s+", " ", f"{title.strip().lower()}::{content.strip().lower()}")
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def _keyword_overlap(query: str, target_text: str) -> float:
    q_tokens = {t for t in _TOKEN_RE.findall(query.lower()) if len(t) >= 2}
    if not q_tokens:
        return 0.0
    t_tokens = set(_TOKEN_RE.findall(target_text.lower()))
    return len(q_tokens & t_tokens) / len(q_tokens)


@dataclass
class MemoryLink:
    src_id: str
    dst_id: str
    rel_type: Literal["relates_to", "supersedes", "caused_by", "resolved_by"] = "relates_to"
    weight: float = 1.0
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def to_dict(self) -> dict[str, Any]:
        return {
            "src_id": self.src_id,
            "dst_id": self.dst_id,
            "rel_type": self.rel_type,
            "weight": round(self.weight, 3),
            "created_at": self.created_at.isoformat(),
        }


@dataclass
class MemoryRecord:
    id: str
    tier: MemoryTier
    category: MemoryCategory
    title: str
    content: str
    memory_layer: MemoryLayer = "semantic"
    workspace_id: str | None = None
    run_id: str | None = None
    source_files: list[str] = field(default_factory=list)
    source_hashes: dict[str, str] = field(default_factory=dict)
    content_hash: str = ""
    relevance_weight: float = 1.0
    importance: float = 1.0
    confidence: float = 0.8
    verified_fact: bool = False
    stale: bool = False
    version: int = 1
    provenance: str = "hermes"
    superseded_by: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    expires_at: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def __post_init__(self) -> None:
        if self.memory_layer not in VALID_LAYERS:
            self.memory_layer = default_layer_for_category(self.category, self.tier)
        self.confidence = max(0.0, min(1.0, float(self.confidence)))
        self.importance = max(0.1, min(3.0, float(self.importance)))
        if not self.content_hash:
            self.content_hash = content_digest(self.title, self.content)

    def is_expired(self, now: datetime | None = None) -> bool:
        if self.expires_at is None:
            return False
        ref = now or datetime.now(timezone.utc)
        exp = self.expires_at if self.expires_at.tzinfo else self.expires_at.replace(tzinfo=timezone.utc)
        return ref >= exp

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "tier": self.tier,
            "memory_layer": self.memory_layer,
            "category": self.category,
            "title": self.title,
            "content": self.content,
            "workspace_id": self.workspace_id,
            "run_id": self.run_id,
            "source_files": list(self.source_files),
            "stale": self.stale,
            "version": self.version,
            "provenance": self.provenance,
            "superseded_by": self.superseded_by,
            "relevance_weight": self.relevance_weight,
            "importance": round(self.importance, 3),
            "confidence": round(self.confidence, 3),
            "verified_fact": self.verified_fact,
            "metadata": dict(self.metadata),
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
            "created_at": self.created_at.isoformat(),
        }


class ProjectMemoryManager:
    """Phase 6 cognitive 4-layer secret-safe memory manager (Working, Episodic, Semantic, Procedural)."""

    def __init__(self) -> None:
        self._records: list[MemoryRecord] = []
        self._links: list[MemoryLink] = []

    def load_records(self, records: list[MemoryRecord], links: list[MemoryLink] | None = None) -> None:
        self._records = list(records)
        if links is not None:
            self._links = list(links)

    def add_link(
        self,
        src_id: str,
        dst_id: str,
        rel_type: Literal["relates_to", "supersedes", "caused_by", "resolved_by"] = "relates_to",
        weight: float = 1.0,
    ) -> MemoryLink:
        link = MemoryLink(src_id=src_id, dst_id=dst_id, rel_type=rel_type, weight=weight)
        self._links.append(link)
        return link

    def add_memory(
        self,
        *,
        record_id: str,
        tier: MemoryTier,
        category: MemoryCategory,
        title: str,
        content: str,
        memory_layer: MemoryLayer | None = None,
        workspace_id: str | None = None,
        run_id: str | None = None,
        source_files: list[str] | None = None,
        index: CodebaseIndex | None = None,
        relevance_weight: float = 1.0,
        importance: float = 1.0,
        confidence: float | None = None,
        verified_fact: bool = False,
        provenance: str | None = None,
        metadata: dict[str, Any] | None = None,
        expires_in_hours: float | None = None,
    ) -> MemoryRecord | None:
        safe_title = redact_secrets(title)[:200]
        safe_content = redact_secrets(content)[:4000]
        digest = content_digest(safe_title, safe_content)
        resolved_layer: MemoryLayer = memory_layer or default_layer_for_category(category, tier)
        # Model hypotheses start with bounded confidence unless verified by execution/human confirmation
        eff_conf = confidence if confidence is not None else (0.95 if verified_fact else 0.65)
        eff_prov = provenance or (f"run:{run_id}" if run_id else "hermes")

        # Deduplicate identical memory facts in the same workspace & layer
        for existing in self._records:
            if existing.content_hash == digest and existing.workspace_id == workspace_id and not existing.superseded_by:
                existing.relevance_weight = max(existing.relevance_weight, relevance_weight)
                existing.importance = max(existing.importance, importance)
                existing.verified_fact = existing.verified_fact or verified_fact
                existing.confidence = max(existing.confidence, eff_conf)
                existing.stale = False
                return existing

        files = list(source_files or [])
        hashes: dict[str, str] = {}
        if index:
            for fp in files:
                if fp in index.file_hashes:
                    hashes[fp] = index.file_hashes[fp]

        rec = MemoryRecord(
            id=record_id,
            tier=tier,
            category=category,
            title=safe_title,
            content=safe_content,
            memory_layer=resolved_layer,
            workspace_id=workspace_id,
            run_id=run_id,
            source_files=files,
            source_hashes=hashes,
            content_hash=digest,
            relevance_weight=relevance_weight,
            importance=importance,
            confidence=eff_conf,
            verified_fact=verified_fact,
            version=max((r.version for r in self._records if r.workspace_id == workspace_id and r.category == category), default=0) + 1,
            provenance=eff_prov,
            metadata=dict(metadata or {}),
            expires_at=(datetime.now(timezone.utc) + timedelta(hours=expires_in_hours)) if expires_in_hours and expires_in_hours > 0 else None,
        )
        # Conflict resolution: mark older memories in same workspace + category sharing source files superseded
        if files:
            file_set = set(files)
            for older in self._records:
                if (
                    older.workspace_id == workspace_id
                    and older.category == category
                    and older.superseded_by is None
                    and (set(older.source_files) & file_set)
                ):
                    older.superseded_by = rec.id
                    older.stale = True
                    self.add_link(rec.id, older.id, rel_type="supersedes")
        self._records.append(rec)
        self.enforce_retention(workspace_id)
        return rec

    def correct_memory(
        self,
        *,
        target_id: str,
        workspace_id: str | None,
        new_content: str,
        new_title: str | None = None,
        verified_fact: bool = True,
        provenance: str = "user_correction",
    ) -> MemoryRecord | None:
        """User-controlled correction replacing an inaccurate fact while preserving audit history."""
        target = next((r for r in self._records if r.id == target_id and r.workspace_id == workspace_id), None)
        if not target:
            return None
        replacement = MemoryRecord(
            id=f"{target.id}-v{target.version + 1}",
            tier=target.tier,
            category=target.category,
            memory_layer=target.memory_layer,
            title=redact_secrets(new_title or target.title)[:200],
            content=redact_secrets(new_content)[:4000],
            workspace_id=target.workspace_id,
            run_id=target.run_id,
            source_files=list(target.source_files),
            source_hashes=dict(target.source_hashes),
            relevance_weight=max(1.2, target.relevance_weight),
            importance=max(1.2, target.importance),
            confidence=1.0 if verified_fact else 0.75,
            verified_fact=verified_fact,
            version=target.version + 1,
            provenance=provenance,
            metadata={**target.metadata, "corrected_from": target.id},
        )
        target.superseded_by = replacement.id
        target.stale = True
        self._records.append(replacement)
        self.add_link(replacement.id, target.id, rel_type="supersedes")
        return replacement

    def consolidate_memories(
        self,
        workspace_id: str | None,
        *,
        similarity_threshold: float = 0.88,
    ) -> dict[str, int]:
        """Consolidates near-duplicate non-superseded records within same workspace + category safely."""
        self.purge_expired()
        active = [
            r
            for r in self._records
            if r.workspace_id == workspace_id and not r.superseded_by and not r.stale
        ]
        vecs = {r.id: semantic_vector(f"{r.title}\n{r.content}") for r in active}
        merged_count = 0
        kept: list[MemoryRecord] = []

        # Prioritize verified facts and newer versions first so verified truths absorb unverified duplicates
        active.sort(key=lambda r: (r.verified_fact, r.confidence, r.version, r.created_at), reverse=True)
        for rec in active:
            absorbed = False
            for canonical in kept:
                if canonical.category != rec.category or canonical.memory_layer != rec.memory_layer:
                    continue
                sim = cosine_similarity(vecs[canonical.id], vecs[rec.id])
                if sim >= similarity_threshold:
                    canonical.importance = min(3.0, canonical.importance + 0.1)
                    canonical.source_files = sorted(set(canonical.source_files) | set(rec.source_files))
                    rec.superseded_by = canonical.id
                    rec.stale = True
                    self.add_link(canonical.id, rec.id, rel_type="supersedes", weight=sim)
                    merged_count += 1
                    absorbed = True
                    break
            if not absorbed:
                kept.append(rec)

        return {"active_before": len(active), "merged_duplicates": merged_count, "active_after": len(kept)}

    def delete_memory(self, record_id: str, *, workspace_id: str | None = None) -> bool:
        before = len(self._records)
        self._records = [
            r
            for r in self._records
            if not (r.id == record_id and (workspace_id is None or r.workspace_id == workspace_id))
        ]
        return len(self._records) < before

    def enforce_retention(self, workspace_id: str | None, *, max_records: int = 250) -> int:
        ws_recs = [r for r in self._records if r.workspace_id == workspace_id]
        if len(ws_recs) <= max_records:
            return 0
        ws_recs.sort(key=lambda r: (not r.stale, r.verified_fact, r.importance, r.relevance_weight, r.created_at), reverse=True)
        keep_ids = {r.id for r in ws_recs[:max_records]}
        before = len(self._records)
        self._records = [r for r in self._records if r.workspace_id != workspace_id or r.id in keep_ids]
        return before - len(self._records)

    def refresh_staleness(self, index: CodebaseIndex | None) -> int:
        if not index:
            return 0
        stale_count = 0
        for rec in self._records:
            if not rec.source_hashes:
                continue
            changed = any(
                index.file_hashes.get(fp) != old_h
                for fp, old_h in rec.source_hashes.items()
            )
            rec.stale = changed
            if changed:
                stale_count += 1
        return stale_count

    def purge_expired(self) -> int:
        now = datetime.now(timezone.utc)
        before = len(self._records)
        self._records = [r for r in self._records if not r.is_expired(now)]
        return before - len(self._records)

    def retrieve(
        self,
        query: str,
        *,
        workspace_id: str | None = None,
        layer: MemoryLayer | None = None,
        category: str | None = None,
        verified_only: bool = False,
        top_k: int = 8,
        include_stale: bool = False,
        index: CodebaseIndex | None = None,
    ) -> list[dict[str, Any]]:
        """Hybrid memory retrieval: semantic + keyword + metadata filter + recency + importance + confidence."""
        self.purge_expired()
        self.refresh_staleness(index)
        q_vec = semantic_vector(query)
        now = datetime.now(timezone.utc)
        scored: list[tuple[float, MemoryRecord]] = []

        for rec in self._records:
            if workspace_id is not None and rec.workspace_id != workspace_id:
                continue
            if layer and rec.memory_layer != layer:
                continue
            if category and rec.category != category:
                continue
            if verified_only and not rec.verified_fact:
                continue
            if rec.is_expired(now):
                continue
            if rec.stale and not include_stale:
                continue
            full_txt = f"{rec.title}\n{rec.content}"
            sem_sim = cosine_similarity(q_vec, semantic_vector(full_txt))
            kw_sim = _keyword_overlap(query, full_txt)
            age_hours = max(0.0, (now - rec.created_at).total_seconds() / 3600.0)
            recency = math.exp(-age_hours / 168.0)
            verified_bonus = 1.2 if rec.verified_fact else 0.85
            stale_penalty = 0.4 if rec.stale else 1.0
            score = (
                (sem_sim * 0.45 + kw_sim * 0.25 + recency * 0.15 + rec.confidence * 0.15)
                * rec.importance
                * rec.relevance_weight
                * verified_bonus
                * stale_penalty
            )
            scored.append((score, rec))

        scored.sort(key=lambda x: x[0], reverse=True)
        out: list[dict[str, Any]] = []
        for s, r in scored[:top_k]:
            item = r.to_dict()
            item["retrieval_score"] = round(s, 4)
            out.append(item)
        return out
