# Ibex / Fox AI IDE — Phase 8 Research Lab Architecture & Milestone 8.1

## 1. Repository Audit Summary (Prior to Phase 8)

- **Verified Implemented Foundations**: Phases 1–4, Module 9, Phase 6 Milestone 6.1 (`0003_phase6_advanced_memory`), and Phase 7 Milestone 7.1 (`0004_phase7_collaboration`) are implemented and verified (`68 passed, 1 skipped` pytest; `9` Vitest files / `12` tests passing).
- **Verified Environment Capabilities (`e:\Fox\.venv`)**:
  - Installed: `numpy 2.5.4`, `onnxruntime 1.32.0`, `pillow 13.0.0`, `PyYAML 6.0.4`, `httpx 0.29.0`, `pytest 9.2.0`.
  - Not installed: `pandas`, `scipy`, `matplotlib`, `scikit-learn`, `sympy`, `torch`, `pypdf`. Milestone 8.1 PDF extraction uses pure Python stdlib (`zlib` `FlateDecode` decompression + PDF `Tj`/`TJ` text operators, with optional `pypdf` fast-path if installed).
- **Reusable Infrastructure**:
  - `HybridRetriever` + `CodebaseIndex` + `CodeKnowledgeGraph` for internal codebase/doc retrieval.
  - `ProjectMemoryManager` (`verified_fact` vs hypothesis separation + secret redaction).
  - `local_agent/agent/tools/shell.py` (`build_sanitized_env`, `PathSandbox`, execution tiers/timeouts) for later isolated execution milestones (`8.3`–`8.6`).

## 2. Phase 8 Roadmap (Milestones 8.1–8.9)

- **Milestone 8.1 — Research Foundation *(Implementing Now)***: Research task management, problem classification, minimal agent selection, pure-Python PDF/doc paper intelligence, anti-fabrication citation verification (`validate_claim_against_sources`), DB persistence (`ide_research_tasks`, `ide_research_sources`, `ide_research_claims`, Alembic `0005`), workspace-owned `/ide/workspaces/{id}/research/*` APIs, and **Research Lab** view in `ArchitecturePanel`.
- **Milestones 8.2–8.9**: Advanced Multi-Approach Reasoning & Constraint Solving (`8.2`), Automated Algorithm Discovery & Differential Testing (`8.3`), Experimentation Engine (`8.4`), Isolated Scientific Computing (`8.5`), ML Workbench (`8.6`), Research Knowledge Graph (`8.7`), Exportable Reports & Visualizations (`8.8`), and Security/Correctness Validation (`8.9`).
