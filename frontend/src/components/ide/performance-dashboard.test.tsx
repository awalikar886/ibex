import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PerformanceDashboard } from "./performance-dashboard";

describe("PerformanceDashboard", () => {
  beforeEach(() => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/api/ide/performance/summary")) {
          return new Response(
            JSON.stringify({
              telemetry: {
                uptime_seconds: 120,
                process_rss_mb: 148.5,
                total_spans_recorded: 24,
                cache: { hits: 9, misses: 3, hit_rate: 0.75 },
                llm: {
                  calls: 4,
                  failures: 0,
                  failure_rate: 0,
                  ttft_avg_ms: 182.4,
                  ttft_p95_ms: 210,
                  tokens_per_sec_avg: 74.2,
                },
                by_category: {
                  backend_http: { count: 10, avg_ms: 11.2, p50_ms: 9.5, p95_ms: 22.0, p99_ms: 25.0, min_ms: 3, max_ms: 25 },
                  rag: { count: 4, avg_ms: 5.1, p50_ms: 4.8, p95_ms: 8.2, p99_ms: 8.2, min_ms: 2, max_ms: 8.2 },
                },
                by_provider: {},
              },
              http_metrics: { uptime_seconds: 120, http_avg_latency_ms: 11.2, counters: { http_requests_total: 10 } },
              task_completion_avg_ms: 640.0,
              provider_health: [
                {
                  provider_id: "groq",
                  model_id: "groq:llama-3.3-70b-versatile",
                  success_count: 4,
                  failure_count: 0,
                  failure_rate: 0,
                  rate_limit_count: 0,
                  latency_ema_ms: 240.0,
                  circuit_state: "closed",
                },
              ],
              recent_runs: [
                {
                  id: "run-1",
                  prompt: "Optimize RAG retrieval pipeline",
                  status: "completed",
                  state_machine_state: "COMPLETED",
                  active_model_id: "groq:llama-3.3-70b-versatile",
                  active_provider_id: "groq",
                  iterations_used: 0,
                  duration_ms: 640.0,
                  created_at: "2026-12-25T10:00:00Z",
                  completed_at: "2026-12-25T10:00:01Z",
                },
              ],
            }),
            { status: 200 },
          );
        }
        if (url.includes("/api/ide/performance/benchmarks")) {
          return new Response(
            JSON.stringify({
              comparisons: [
                {
                  group: "rag_and_onboarding",
                  scenario: "warm_incremental_indexing",
                  baseline_avg_ms: 1294.0,
                  optimized_avg_ms: 65.0,
                  delta_percent: -94.98,
                  baseline_llm_calls: null,
                  optimized_llm_calls: null,
                },
              ],
            }),
            { status: 200 },
          );
        }
        if (url.includes("/api/ide/performance/runs/run-1")) {
          return new Response(
            JSON.stringify({
              run_id: "run-1",
              status: "completed",
              state_machine_state: "COMPLETED",
              prompt: "Optimize RAG retrieval pipeline",
              active_model_id: "groq:llama-3.3-70b-versatile",
              total_duration_ms: 640.0,
              stage_timings_ms: { analysing: 15.2, planning: 45.0 },
              spans: [{ span_id: "sp-1", category: "rag", name: "hybrid_search", duration_ms: 4.8, status: "ok", ts: 1 }],
              tools: [],
            }),
            { status: 200 },
          );
        }
        return new Response(JSON.stringify({ recorded: true }), { status: 200 });
      }),
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("renders latency KPIs, provider health, benchmarks, and task timeline", async () => {
    render(<PerformanceDashboard />);

    await waitFor(() => {
      expect(screen.getAllByText("11.2 ms").length).toBeGreaterThanOrEqual(1);
      expect(screen.getByText("75.0%")).toBeTruthy();
      expect(screen.getAllByText("groq:llama-3.3-70b-versatile").length).toBeGreaterThanOrEqual(1);
      expect(screen.getByText("warm_incremental_indexing")).toBeTruthy();
      expect(screen.getByText("-94.98%")).toBeTruthy();
      expect(screen.getByText("hybrid_search")).toBeTruthy();
    });
  });
});
