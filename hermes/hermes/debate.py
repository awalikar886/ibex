from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import json
import time
from typing import Any

from hermes.intelligence.indexer import CodebaseIndex
from hermes.types import Capability, LLMClientProtocol


@dataclass
class DebateProposal:
    model_id: str
    summary: str
    proposed_approach: str
    files_to_modify: list[str] = field(default_factory=list)
    tradeoffs: list[str] = field(default_factory=list)
    risks: list[str] = field(default_factory=list)
    latency_ms: float = 0.0
    tokens_used: int = 0
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "model_id": self.model_id,
            "summary": self.summary,
            "proposed_approach": self.proposed_approach,
            "files_to_modify": list(self.files_to_modify),
            "tradeoffs": list(self.tradeoffs),
            "risks": list(self.risks),
            "latency_ms": round(self.latency_ms, 2),
            "tokens_used": self.tokens_used,
            "error": self.error,
        }


@dataclass
class DebateVerdict:
    executed: bool
    skipped_reason: str | None = None
    selected_model: str | None = None
    winning_approach: str = ""
    disagreements: list[str] = field(default_factory=list)
    tradeoff_analysis: str = ""
    proposals: list[DebateProposal] = field(default_factory=list)
    total_latency_ms: float = 0.0
    total_tokens: int = 0
    estimated_cost_usd: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "executed": self.executed,
            "skipped_reason": self.skipped_reason,
            "selected_model": self.selected_model,
            "winning_approach": self.winning_approach,
            "disagreements": list(self.disagreements),
            "tradeoff_analysis": self.tradeoff_analysis,
            "proposals": [p.to_dict() for p in self.proposals],
            "total_latency_ms": round(self.total_latency_ms, 2),
            "total_tokens": self.total_tokens,
            "estimated_cost_usd": self.estimated_cost_usd,
        }


def should_run_debate(complexity_score: float, *, force: bool = False) -> tuple[bool, str | None]:
    if force:
        return True, None
    if complexity_score < 0.45:
        return False, f"Complexity score ({complexity_score:.2f}) below debate threshold (0.45); skipped trivial multi-model call."
    return True, None


def _parse_proposal_json(model_id: str, raw_text: str, latency_ms: float, tokens: int) -> DebateProposal:
    stripped = raw_text.strip()
    start = stripped.find("{")
    end = stripped.rfind("}")
    if start != -1 and end > start:
        try:
            obj = json.loads(stripped[start : end + 1])
            if isinstance(obj, dict):
                return DebateProposal(
                    model_id=model_id,
                    summary=str(obj.get("summary") or stripped[:200]),
                    proposed_approach=str(obj.get("proposed_approach") or stripped[:1200]),
                    files_to_modify=[str(f) for f in obj.get("files_to_modify", [])[:15]],
                    tradeoffs=[str(t) for t in obj.get("tradeoffs", [])[:6]],
                    risks=[str(r) for r in obj.get("risks", [])[:6]],
                    latency_ms=latency_ms,
                    tokens_used=tokens,
                )
        except json.JSONDecodeError:
            pass
    return DebateProposal(
        model_id=model_id,
        summary=stripped[:200] or f"Proposal from {model_id}",
        proposed_approach=stripped[:1500],
        latency_ms=latency_ms,
        tokens_used=tokens,
    )


async def run_multi_model_debate(
    *,
    llm: LLMClientProtocol,
    task_prompt: str,
    context_summary: str = "",
    index: CodebaseIndex | None = None,
    candidate_models: list[str] | None = None,
    complexity_score: float = 0.7,
    force: bool = False,
    max_models: int = 3,
    max_latency_seconds: float = 25.0,
    max_tokens_per_model: int = 900,
) -> DebateVerdict:
    """Queries diverse eligible free models independently and evaluates proposals with evidence (no majority-vote fallacy)."""
    allowed, skip_reason = should_run_debate(complexity_score, force=force)
    if not allowed:
        return DebateVerdict(executed=False, skipped_reason=skip_reason)

    models_to_query = (candidate_models or ["auto-coding", "auto-reasoning"])[:max(2, min(max_models, 4))]
    t0 = time.perf_counter()

    system_msg = (
        "You are participating in an independent technical design debate. Return strict JSON: "
        '{"summary": "...", "proposed_approach": "...", "files_to_modify": ["path"], '
        '"tradeoffs": ["..."], "risks": ["..."]}. Reference only real project files.'
    )
    user_msg = f"Task: {task_prompt}\n\nVerified Context:\n{context_summary[:4000]}"

    async def _ask_one(model_hint: str) -> DebateProposal:
        mt0 = time.perf_counter()
        cap: Capability = "reasoning" if "reason" in model_hint else ("code_review" if "review" in model_hint else "coding")
        try:
            resp = await asyncio.wait_for(
                llm.complete(
                    capability=cap,
                    messages=[
                        {"role": "system", "content": system_msg},
                        {"role": "user", "content": f"[Model Perspective: {model_hint}]\n{user_msg}"[:max_tokens_per_model * 6]},
                    ],
                    temperature=0.2,
                ),
                timeout=max_latency_seconds,
            )
            dt = (time.perf_counter() - mt0) * 1000.0
            tokens = (resp.prompt_tokens or 0) + (resp.completion_tokens or 0)
            return _parse_proposal_json(resp.model_id or model_hint, resp.content or "", dt, tokens)
        except Exception as exc:
            return DebateProposal(
                model_id=model_hint,
                summary="",
                proposed_approach="",
                latency_ms=(time.perf_counter() - mt0) * 1000.0,
                error=str(exc),
            )

    proposals = list(await asyncio.gather(*(_ask_one(m) for m in models_to_query)))
    valid_props = [p for p in proposals if not p.error and p.proposed_approach]

    if not valid_props:
        return DebateVerdict(
            executed=True,
            selected_model=None,
            winning_approach="",
            disagreements=["All candidate models failed or timed out within latency budget."],
            proposals=proposals,
            total_latency_ms=(time.perf_counter() - t0) * 1000.0,
            total_tokens=sum(p.tokens_used for p in proposals),
        )

    # Evidence-based scoring (NEVER majority vote): grounded file paths in index + explicit risks/tradeoffs + conciseness
    known_files = set(index.file_hashes.keys()) if index else set()
    file_sets = [set(p.files_to_modify) for p in valid_props]
    disagreements: list[str] = []
    if len(file_sets) >= 2:
        union_files = set().union(*file_sets)
        inter_files = file_sets[0].intersection(*file_sets[1:])
        diff_files = sorted(union_files - inter_files)
        if diff_files:
            disagreements.append(f"Models disagree on target files: {', '.join(diff_files[:8])}")
    if len({p.proposed_approach[:80] for p in valid_props}) > 1:
        disagreements.append("Competing architectural strategies proposed across models.")

    def _evidence_score(p: DebateProposal) -> tuple[float, str]:
        grounded = sum(1 for fp in p.files_to_modify if fp in known_files) if known_files else len(p.files_to_modify)
        hallucinated = sum(1 for fp in p.files_to_modify if known_files and fp not in known_files)
        score = (grounded * 2.0) - (hallucinated * 3.0) + (len(p.risks) * 0.5) + (len(p.tradeoffs) * 0.4)
        if p.proposed_approach:
            score += min(2.0, len(p.proposed_approach) / 400.0)
        return score, f"grounded={grounded}, unverified={hallucinated}"

    ranked = sorted(valid_props, key=lambda p: _evidence_score(p)[0], reverse=True)
    winner = ranked[0]

    # Consult independent reviewer perspective against proposal trade-offs & grounded files
    reviewer_note = ""
    try:
        rev_resp = await asyncio.wait_for(
            llm.complete(
                capability="code_review",
                messages=[
                    {"role": "system", "content": "You are an independent Reviewer evaluating competing design proposals cleanly and briefly."},
                    {"role": "user", "content": f"Goal: {task_prompt[:400]}\nSelected proposal ({winner.model_id}): {winner.proposed_approach[:1200]}\nFiles: {winner.files_to_modify[:10]}"},
                ],
                temperature=0.1,
            ),
            timeout=12.0,
        )
        if rev_resp.content:
            reviewer_note = f" | Reviewer critique: {rev_resp.content.strip()[:180]}"
    except Exception:
        pass

    score_details = ", ".join(f"{p.model_id}({_evidence_score(p)[1]})" for p in ranked)
    tradeoff_analysis = (
        f"Evaluated {len(valid_props)} independent free-model proposals by codebase evidence [{score_details}]. "
        f"Selected `{winner.model_id}`{reviewer_note}"
    )

    return DebateVerdict(
        executed=True,
        selected_model=winner.model_id,
        winning_approach=winner.proposed_approach,
        disagreements=disagreements,
        tradeoff_analysis=tradeoff_analysis,
        proposals=proposals,
        total_latency_ms=(time.perf_counter() - t0) * 1000.0,
        total_tokens=sum(p.tokens_used for p in proposals),
        estimated_cost_usd=0.0,
    )
