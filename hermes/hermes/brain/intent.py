from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any, Literal

TaskType = Literal[
    "code_generation",
    "feature_implementation",
    "bug_fixing",
    "refactoring",
    "architecture_analysis",
    "performance_optimization",
    "security_auditing",
    "database_optimization",
    "api_development",
    "frontend_development",
    "backend_development",
    "testing",
    "documentation",
    "project_research",
]

AgentRole = Literal[
    "manager",
    "planner",
    "research",
    "coding",
    "debugging",
    "testing",
    "code_review",
    "architecture",
    "security",
    "memory",
]

_TASK_KEYWORDS: dict[TaskType, tuple[str, ...]] = {
    "bug_fixing": ("fix", "bug", "error", "exception", "crash", "broken", "failing", "debug", "traceback"),
    "feature_implementation": ("implement", "add feature", "build", "create", "wishlist", "workflow", "integrate"),
    "code_generation": ("generate", "scaffold", "boilerplate", "snippet"),
    "refactoring": ("refactor", "clean up", "extract", "modularize", "simplify", "deduplicate"),
    "architecture_analysis": ("analyze", "analyse", "architecture", "diagram", "dependency", "weakness", "audit structure"),
    "performance_optimization": ("optimize", "optimise", "performance", "latency", "slow", "cache", "bundle"),
    "security_auditing": ("security", "vulnerability", "xss", "sql injection", "auth", "permission", "sanitize"),
    "database_optimization": ("database", "query", "queries", "index", "schema", "prisma", "sql", "mongoose"),
    "api_development": ("api", "endpoint", "route", "rest", "graphql", "websocket", "fastapi", "express"),
    "frontend_development": ("frontend", "ui", "ux", "component", "page", "react", "next", "tailwind", "css", "redesign"),
    "backend_development": ("backend", "server", "service", "worker", "middleware", "queue", "redis"),
    "testing": ("test", "pytest", "vitest", "jest", "playwright", "e2e", "coverage", "verify"),
    "documentation": ("doc", "readme", "comment", "explain", "guide", "development.md"),
    "project_research": ("understand", "inspect", "search", "find where", "how does", "overview"),
}

_TOOLS_BY_TASK: dict[TaskType, list[str]] = {
    "architecture_analysis": ["list_files", "read_file", "search_code"],
    "project_research": ["list_files", "read_file", "search_code"],
    "security_auditing": ["list_files", "read_file", "search_code", "run_tests"],
    "bug_fixing": ["search_code", "read_file", "apply_patch", "run_tests", "git_diff"],
    "testing": ["read_file", "write_file", "run_tests", "browser_test"],
    "feature_implementation": ["list_files", "read_file", "search_code", "write_file", "apply_patch", "run_tests", "git_diff"],
}


@dataclass
class ComplexityEstimate:
    score: float  # 0.0 - 1.0
    level: Literal["low", "medium", "high", "critical"]
    affected_modules_est: int
    dependency_depth_est: int
    required_tools: list[str]
    expected_steps: int
    security_implications: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "score": round(self.score, 3),
            "level": self.level,
            "affected_modules_est": self.affected_modules_est,
            "dependency_depth_est": self.dependency_depth_est,
            "required_tools": self.required_tools,
            "expected_steps": self.expected_steps,
            "security_implications": self.security_implications,
        }


@dataclass
class TaskUnderstanding:
    primary_objective: str
    primary_task_type: TaskType
    secondary_types: list[TaskType] = field(default_factory=list)
    technologies: list[str] = field(default_factory=list)
    constraints: list[str] = field(default_factory=list)
    requirements: list[str] = field(default_factory=list)
    acceptance_criteria: list[str] = field(default_factory=list)
    complexity: ComplexityEstimate = field(
        default_factory=lambda: ComplexityEstimate(0.3, "low", 1, 1, ["read_file"], 2, False)
    )
    recommended_agents: list[AgentRole] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "primary_objective": self.primary_objective,
            "primary_task_type": self.primary_task_type,
            "secondary_types": list(self.secondary_types),
            "technologies": list(self.technologies),
            "constraints": list(self.constraints),
            "requirements": list(self.requirements),
            "acceptance_criteria": list(self.acceptance_criteria),
            "complexity": self.complexity.to_dict(),
            "recommended_agents": list(self.recommended_agents),
        }


def _extract_requirements(prompt: str) -> list[str]:
    cleaned = re.split(r"[\n.;]+|,\s+(?=[a-z])", prompt.strip())
    reqs: list[str] = []
    for seg in cleaned:
        item = seg.strip(" -*\t")
        if len(item) >= 8:
            reqs.append(item)
    return reqs[:12] or [prompt.strip()[:200]]


def _extract_constraints(prompt: str) -> list[str]:
    constraints: list[str] = []
    for m in re.finditer(
        r"\b(?:without|must not|do not|don't|preserve|keep|only|never)\b[^.;\n]{3,80}",
        prompt,
        re.I,
    ):
        constraints.append(m.group(0).strip())
    return constraints[:8]


def _build_acceptance_criteria(
    task_types: list[TaskType],
    requirements: list[str],
    prompt_lower: str,
) -> list[str]:
    criteria: list[str] = []
    if any(t in task_types for t in ("feature_implementation", "bug_fixing", "refactoring", "api_development", "frontend_development", "backend_development")):
        criteria.append("All targeted source edits are syntax-valid and cleanly diffed.")
    if any(t in task_types for t in ("testing", "bug_fixing", "feature_implementation")) or "test" in prompt_lower:
        criteria.append("Relevant automated tests pass without regressions.")
    if "security" in prompt_lower or "security_auditing" in task_types:
        criteria.append("Security checks validate paths, permissions, and secret hygiene.")
    if any(w in prompt_lower for w in ("browser", "ui", "login", "page", "verify everything")):
        criteria.append("Browser workflow / UI interaction check reports zero console or HTTP 5xx errors.")
    if "architecture_analysis" in task_types or "diagram" in prompt_lower:
        criteria.append("Architecture overview and dependency analysis reflect the current codebase.")
    for req in requirements[:3]:
        criteria.append(f"Requirement addressed: {req[:120]}")
    return criteria[:8]


def select_agents_for_task(
    primary_type: TaskType,
    secondary_types: list[TaskType],
    complexity_level: str,
    prompt_lower: str,
) -> list[AgentRole]:
    """Dynamically chooses only the specialized agents warranted by the task."""
    roles: list[AgentRole] = ["manager", "memory"]
    all_types = {primary_type, *secondary_types}

    if complexity_level in ("medium", "high", "critical") or len(all_types) > 1:
        roles.append("planner")
    if all_types & {"architecture_analysis", "performance_optimization", "database_optimization"}:
        roles.append("architecture")
    if all_types & {"project_research", "architecture_analysis", "documentation"} or "docs" in prompt_lower:
        roles.append("research")
    if all_types & {
        "code_generation",
        "feature_implementation",
        "bug_fixing",
        "refactoring",
        "api_development",
        "frontend_development",
        "backend_development",
        "performance_optimization",
        "database_optimization",
    }:
        roles.append("coding")
    if "bug_fixing" in all_types or any(w in prompt_lower for w in ("error", "fix", "debug", "broken", "fail")):
        roles.append("debugging")
    if "testing" in all_types or "test" in prompt_lower or "verify" in prompt_lower or "coding" in roles:
        roles.append("testing")
    if "security_auditing" in all_types or any(w in prompt_lower for w in ("auth", "security", "permission", "delete", "secret")):
        roles.append("security")
    if "coding" in roles:
        roles.append("code_review")

    # Preserve deterministic order and deduplicate
    seen: set[AgentRole] = set()
    ordered: list[AgentRole] = []
    for r in roles:
        if r not in seen:
            seen.add(r)
            ordered.append(r)
    return ordered


def classify_intent(
    prompt: str,
    onboarding_overview: dict[str, Any] | None = None,
) -> TaskUnderstanding:
    lower = prompt.lower()
    scores: dict[TaskType, int] = {}
    for ttype, keywords in _TASK_KEYWORDS.items():
        score = sum(2 if " " in kw and kw in lower else (1 if kw in lower else 0) for kw in keywords)
        if score > 0:
            scores[ttype] = score

    if not scores:
        scores["feature_implementation"] = 1

    ranked = [t for t, _ in sorted(scores.items(), key=lambda item: item[1], reverse=True)]
    primary = ranked[0]
    secondary = ranked[1:5]

    requirements = _extract_requirements(prompt)
    constraints = _extract_constraints(prompt)

    technologies: list[str] = []
    if onboarding_overview:
        for fw in onboarding_overview.get("frameworks") or []:
            technologies.append(str(fw))
        for lang in (onboarding_overview.get("languages") or {}).keys():
            if lang not in technologies:
                technologies.append(lang)
    for tech in ("Next.js", "React", "FastAPI", "Express", "PostgreSQL", "Redis", "Prisma", "MongoDB", "Playwright", "Tailwind"):
        if tech.lower() in lower and tech not in technologies:
            technologies.append(tech)

    req_count = len(requirements)
    multi_domain = len(ranked)
    sec_implications = (
        "security_auditing" in ranked
        or any(w in lower for w in ("auth", "password", "token", "secret", "delete", "migration", "permission", "env"))
    )

    tools: list[str] = []
    for t in ranked[:3]:
        for tl in _TOOLS_BY_TASK.get(t, _TOOLS_BY_TASK["feature_implementation"]):
            if tl not in tools:
                tools.append(tl)
    if any(w in lower for w in ("browser", "ui", "login", "e2e")):
        if "browser_test" not in tools:
            tools.append("browser_test")

    affected_est = max(1, min(15, req_count + multi_domain - (1 if multi_domain <= 2 else 0)))
    dep_depth = min(5, 1 + (multi_domain // 2) + (1 if req_count > 3 else 0))
    expected_steps = max(1, min(10, req_count + (1 if "testing" in ranked or "coding" in primary else 0)))

    # Rule-based weighted complexity signal combining requirements, domains, depth, tools, & security
    comp_score = min(
        1.0,
        0.08
        + 0.07 * min(req_count, 6)
        + 0.09 * min(multi_domain, 4)
        + 0.04 * max(0, dep_depth - 1)
        + 0.02 * min(6, len(tools))
        + (0.12 if sec_implications else 0.0),
    )
    is_read_only_simple = (
        primary in ("project_research", "documentation")
        and req_count == 1
        and not any(w in lower for w in ("write", "edit", "modify", "fix", "create", "implement", "refactor", "test", "build", "update", "delete", "rbac", "password reset"))
    )
    if is_read_only_simple and not sec_implications:
        comp_score = min(comp_score, 0.25)

    if comp_score >= 0.72:
        level: Literal["low", "medium", "high", "critical"] = "critical"
    elif comp_score >= 0.48:
        level = "high"
    elif comp_score >= 0.28:
        level = "medium"
    else:
        level = "low"

    acceptance = _build_acceptance_criteria(ranked, requirements, lower)
    agents = select_agents_for_task(primary, secondary, level, lower)

    return TaskUnderstanding(
        primary_objective=prompt.strip().splitlines()[0][:240],
        primary_task_type=primary,
        secondary_types=secondary,
        technologies=technologies[:12],
        constraints=constraints,
        requirements=requirements,
        acceptance_criteria=acceptance,
        complexity=ComplexityEstimate(
            score=comp_score,
            level=level,
            affected_modules_est=affected_est,
            dependency_depth_est=dep_depth,
            required_tools=tools,
            expected_steps=expected_steps,
            security_implications=sec_implications,
        ),
        recommended_agents=agents,
    )
