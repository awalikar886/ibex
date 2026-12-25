import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ArchitecturePanel } from "@/components/ide/architecture-panel";

describe("Phase 4 ArchitecturePanel Eng Audit view", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders Engineering Audit metrics, Git intelligence, and findings inside existing ArchitecturePanel", async () => {
    const user = userEvent.setup();
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/onboarding")) {
        return new Response(
          JSON.stringify({
            overview: {
              file_count: 12,
              total_lines: 850,
              frameworks: ["FastAPI"],
              api_endpoints: ["/users"],
              database_schemas: ["User"],
            },
            dependency_graph: { circular_dependencies: [] },
          }),
          { status: 200 },
        );
      }
      if (url.includes("/architecture")) {
        return new Response(
          JSON.stringify({
            health_score: 92,
            circular_dependencies: [],
            diagrams: { architecture: "flowchart LR\n  A --> B" },
          }),
          { status: 200 },
        );
      }
      if (url.includes("/engineering/overview")) {
        return new Response(
          JSON.stringify({
            workspace_id: "ws-1",
            architecture_advice: { health_score: 92, summary: "Clean", risks: [], circular_dependencies: [] },
            refactoring: {
              summary: "1 unused import",
              findings: [
                {
                  finding_id: "unused:1",
                  category: "unused_import",
                  severity: "low",
                  message: "Unused import json in app/service.py",
                },
              ],
            },
            performance: { summary: "1 bottleneck", bottleneck_count: 1, bottlenecks: [] },
            dependencies: { summary: "ok", finding_count: 2, auto_upgrade_blocked: true, findings: [] },
            documentation: { stale_count: 1, stale_references: [] },
            git_intelligence: {
              is_git_repo: true,
              branch: "main",
              changed_files: ["app/service.py"],
              explanation: "1 file(s) changed (+4/-1 lines).",
              suggested_commit_message: "refactor(app): update service",
              potentially_missing_tests: [],
              risky_modifications: [],
            },
            test_gaps: { estimated_symbol_coverage_pct: 75, existing_test_count: 4, untested_symbols: [] },
          }),
          { status: 200 },
        );
      }
      if (url.includes("/collaboration/workflows")) {
        return new Response(
          JSON.stringify({
            workflows: [
              { kind: "full_stack", title: "Full-Stack Development Team", description: "E2E team", roles: ["architect", "backend_engineer", "tester"] },
            ],
          }),
          { status: 200 },
        );
      }
      if (url.includes("/collaboration/history")) {
        return new Response(
          JSON.stringify({
            workspace_id: "ws-1",
            team_runs: [
              {
                id: "tr-1",
                workflow_kind: "full_stack",
                goal: "Build billing API",
                selected_roles: ["architect", "backend_engineer", "tester"],
                critical_path: ["team-1-architect"],
                status: "planned",
                created_at: new Date().toISOString(),
              },
            ],
            conflicts: [],
          }),
          { status: 200 },
        );
      }
      if (url.includes("/research/tasks")) {
        return new Response(
          JSON.stringify([
            {
              id: "rt-1",
              title: "Compare B-Tree vs HNSW indexing",
              query: "Compare B-Tree vs HNSW",
              problem_category: "database_benchmark",
              status: "completed",
              selected_agents: ["research_planner", "documentation", "research_reviewer", "report_generator"],
              report_markdown: "# Brief",
              limitations: [],
              created_at: new Date().toISOString(),
            },
          ]),
          { status: 200 },
        );
      }
      if (url.includes("/reasoning/sessions")) {
        return new Response(
          JSON.stringify({
            workspace_id: "ws-1",
            sessions: [
              {
                session_id: "rsn-1",
                workspace_id: "ws-1",
                prompt_summary: "Upgrade JWT auth and RBAC middleware",
                status: "active",
                uncertainty_level: "medium",
                evidence_coverage: 0.67,
                classification: {
                  tier: "critical",
                  score: 0.78,
                  task_type: "security_auditing",
                  budget: {
                    complexity_tier: "critical",
                    max_tokens: 120000,
                    max_model_calls: 24,
                    max_tool_calls: 80,
                    max_parallel_agents: 4,
                    max_time_seconds: 600,
                    verification_depth: "strict",
                    max_fix_iterations: 3,
                  },
                  requires_human_approval: true,
                },
                artifact: {
                  objective: "Upgrade JWT auth and RBAC middleware",
                  known_facts: [
                    {
                      id: "ev-file-1",
                      source_type: "workspace_file",
                      source_ref: "backend/app/auth/security.py",
                      excerpt: "Indexed workspace file present",
                      verified: true,
                      verified_by: "codebase_index",
                      line_range: "L10-L45",
                      relevance_score: 1,
                    },
                  ],
                  assumptions: ["Existing session tokens remain HS256"],
                  missing_info: ["Confirm migration window before enforcing strict checks"],
                  safe_summary: "Grounded 1 workspace file with critical budget and strict verification.",
                },
                created_at: new Date().toISOString(),
              },
            ],
          }),
          { status: 200 },
        );
      }
      return new Response("{}", { status: 404 });
    });

    render(<ArchitecturePanel workspaceId="ws-1" />);

    const auditBtn = await screen.findByRole("button", { name: "Eng Audit" });
    await user.click(auditBtn);

    await waitFor(() => {
      expect(screen.getByText("75%")).toBeInTheDocument();
      expect(screen.getByText(/Git Intelligence \(main\)/i)).toBeInTheDocument();
      expect(screen.getByText(/Suggested commit: refactor\(app\): update service/i)).toBeInTheDocument();
      expect(screen.getByText(/Unused import json in app\/service\.py/i)).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: "Agent Teams" }));
    await waitFor(() => {
      expect(screen.getByText("Specialized Agent Team Planner")).toBeInTheDocument();
      expect(screen.getByText("Build billing API")).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: "Research Lab" }));
    await waitFor(() => {
      expect(screen.getByText("AI Research Lab — Grounded Brief")).toBeInTheDocument();
      expect(screen.getByText("Compare B-Tree vs HNSW indexing")).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: "Reasoning" }));
    await waitFor(() => {
      expect(screen.getByText("Structured Reasoning & Evidence Grounding")).toBeInTheDocument();
      expect(screen.getByText("Upgrade JWT auth and RBAC middleware")).toBeInTheDocument();
      expect(screen.getByText(/verify=strict/i)).toBeInTheDocument();
      expect(screen.getByText(/backend\/app\/auth\/security\.py \(L10-L45\)/i)).toBeInTheDocument();
      expect(screen.getByText(/Existing session tokens remain HS256/i)).toBeInTheDocument();
      expect(screen.getByText(/Confirm migration window/i)).toBeInTheDocument();
    });
  });
});
