import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { InfrastructurePanel } from "@/components/ide/infrastructure-panel";

describe("Phase 14 InfrastructurePanel", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders agent pools, task queue/DLQ, cloud envs, budget caps, and event stream", async () => {
    const user = userEvent.setup();
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/infra/overview")) {
        return new Response(
          JSON.stringify({
            workspace_id: "ws-1",
            available_pools: ["coding", "testing", "security"],
            workers: [
              {
                id: "w-1",
                worker_name: "win-local-worker",
                pool_role: "coding",
                execution_location: "local",
                capabilities: ["coding"],
                cpu_pct: 22.5,
                ram_mb: 8192,
                gpu_available: false,
                active_tasks: 1,
                max_concurrency: 2,
                latency_ms: 8.5,
                health_status: "healthy",
              },
            ],
            queue_stats: { queued: 1, running: 0, completed: 2, dlq: 1, cancelled: 0 },
            tasks: [
              {
                id: "t-dlq",
                title: "Run deep E2E regression sweep",
                pool_role: "testing",
                execution_target: "cloud",
                priority: 80,
                status: "dlq",
                attempts: 2,
                estimated_cost_usd: 0.002,
                scheduled_reason: "Selected healthy worker",
                created_at: new Date().toISOString(),
              },
            ],
            environments: [
              {
                id: "env-1",
                name: "staging-py312",
                runtime_image: "python:3.12-slim",
                cpu_cores: 2,
                memory_mb: 2048,
                status: "running",
                sandbox_profile: "strict_sandbox",
                logs: [],
              },
            ],
            budget: {
              monthly_limit_usd: 25,
              spent_usd: 0.12,
              remaining_usd: 24.88,
              hard_enforce: true,
              alert_threshold_pct: 80,
            },
            resources: { worker_count: 1, avg_cpu_pct: 22.5, total_ram_mb: 8192 },
            model_health: [
              { model_id: "gemini-2.5-flash", provider_id: "gemini", avg_latency_ms: 310, success_count: 12, failure_count: 0 },
            ],
            events: [
              {
                id: "ev-1",
                event_type: "distributed_task_scheduled",
                schema_version: "v1",
                severity: "info",
                title: "Scheduled Run deep E2E regression sweep -> cloud",
                created_at: new Date().toISOString(),
              },
            ],
          }),
          { status: 200 },
        );
      }
      return new Response("{}", { status: 404 });
    });

    render(<InfrastructurePanel workspaceId="ws-1" />);

    await waitFor(() => {
      expect(screen.getByText(/24\.88 \/ \$25\.00/i)).toBeInTheDocument();
      expect(screen.getByText(/1 queued · 1 DLQ/i)).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: "Agent Pools" }));
    await waitFor(() => {
      expect(screen.getByText(/win-local-worker/i)).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: "Task Queue" }));
    await waitFor(() => {
      expect(screen.getByText("Run deep E2E regression sweep")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Retry DLQ" })).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: "Cloud Envs" }));
    await waitFor(() => {
      expect(screen.getByText(/staging-py312/i)).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: "Cost & Models" }));
    await waitFor(() => {
      expect(screen.getByText("gemini-2.5-flash")).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: "Event Stream" }));
    await waitFor(() => {
      expect(screen.getByText(/distributed_task_scheduled/i)).toBeInTheDocument();
    });
  });
});
