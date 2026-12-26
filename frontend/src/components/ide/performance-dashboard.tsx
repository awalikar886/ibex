"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  Activity,
  Cpu,
  Database,
  Gauge,
  RefreshCw,
  Timer,
  Zap,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

export interface CategoryStats {
  count: number;
  avg_ms: number;
  p50_ms: number;
  p95_ms: number;
  p99_ms: number;
  min_ms: number;
  max_ms: number;
}

export interface ProviderHealthSummary {
  provider_id: string;
  model_id: string;
  success_count: number;
  failure_count: number;
  failure_rate: number;
  rate_limit_count: number;
  latency_ema_ms: number;
  circuit_state: string;
  last_error_class?: string | null;
}

export interface RunSummaryItem {
  id: string;
  prompt: string;
  status: string;
  state_machine_state: string;
  active_model_id?: string | null;
  active_provider_id?: string | null;
  iterations_used: number;
  duration_ms?: number | null;
  created_at: string;
  completed_at?: string | null;
}

export interface PerformanceSummaryResponse {
  telemetry: {
    uptime_seconds: number;
    process_rss_mb: number | null;
    total_spans_recorded: number;
    cache: { hits: number; misses: number; hit_rate: number };
    llm: {
      calls: number;
      failures: number;
      failure_rate: number;
      ttft_avg_ms: number;
      ttft_p95_ms: number;
      tokens_per_sec_avg: number;
    };
    by_category: Record<string, CategoryStats>;
    by_provider: Record<
      string,
      { calls: number; failures: number; failure_rate: number; avg_ms: number; p95_ms: number; ttft_avg_ms: number }
    >;
  };
  http_metrics: {
    uptime_seconds: number;
    http_avg_latency_ms: number;
    counters: Record<string, number>;
  };
  task_completion_avg_ms: number;
  provider_health: ProviderHealthSummary[];
  recent_runs: RunSummaryItem[];
}

export interface BenchmarkComparisonRow {
  group: string;
  scenario: string;
  baseline_avg_ms: number;
  optimized_avg_ms: number;
  delta_percent: number;
  baseline_p95_ms?: number | null;
  optimized_p95_ms?: number | null;
  baseline_llm_calls?: number | null;
  optimized_llm_calls?: number | null;
}

export interface RunTimelineDetail {
  run_id: string;
  status: string;
  state_machine_state: string;
  prompt: string;
  active_model_id?: string | null;
  total_duration_ms?: number | null;
  stage_timings_ms: Record<string, number>;
  spans: {
    span_id: string;
    category: string;
    name: string;
    duration_ms: number;
    status: string;
    ts: number;
    metadata?: Record<string, unknown>;
  }[];
  tools: {
    id: string;
    tool_name: string;
    status: string;
    duration_ms?: number | null;
  }[];
}

function fmtMs(value?: number | null): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  if (value >= 1000) return `${(value / 1000).toFixed(2)} s`;
  return `${value.toFixed(1)} ms`;
}

export function PerformanceDashboard() {
  const [summary, setSummary] = useState<PerformanceSummaryResponse | null>(null);
  const [benchmarks, setBenchmarks] = useState<BenchmarkComparisonRow[]>([]);
  const [selectedRunId, setSelectedRunId] = useState<string>("");
  const [runDetail, setRunDetail] = useState<RunTimelineDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const mountedAtRef = useRef<number>(typeof performance !== "undefined" ? performance.now() : 0);

  const loadRunDetail = useCallback(async (runId: string) => {
    if (!runId) {
      setRunDetail(null);
      return;
    }
    try {
      const res = await fetch(`/api/ide/performance/runs/${encodeURIComponent(runId)}`, {
        cache: "no-store",
      });
      if (res.ok) {
        setRunDetail((await res.json()) as RunTimelineDetail);
      }
    } catch {
      // Ignore transient fetch errors during unmount
    }
  }, []);

  const loadAll = useCallback(async () => {
    const reqStarted = typeof performance !== "undefined" ? performance.now() : 0;
    setLoading(true);
    setError(null);
    try {
      const [sumRes, benchRes] = await Promise.all([
        fetch("/api/ide/performance/summary", { cache: "no-store" }),
        fetch("/api/ide/performance/benchmarks", { cache: "no-store" }),
      ]);
      if (!sumRes.ok) {
        setError(`Failed to load telemetry (${sumRes.status})`);
        return;
      }
      const sumData = (await sumRes.json()) as PerformanceSummaryResponse;
      setSummary(sumData);

      if (benchRes.ok) {
        const bData = (await benchRes.json()) as { comparisons?: BenchmarkComparisonRow[] };
        setBenchmarks(bData.comparisons ?? []);
      }

      const firstRun = sumData.recent_runs?.[0]?.id ?? "";
      setSelectedRunId((prev) => prev || firstRun);

      if (typeof performance !== "undefined") {
        const dur = Math.max(0, performance.now() - (mountedAtRef.current || reqStarted));
        mountedAtRef.current = 0;
        void fetch("/api/ide/performance/frontend-beacon", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            metric_name: "performance_dashboard_load",
            duration_ms: Number(dur.toFixed(2)),
            route: "/performance",
          }),
        }).catch(() => undefined);
      }
    } catch {
      setError("Network error while fetching telemetry.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  useEffect(() => {
    if (selectedRunId) {
      void loadRunDetail(selectedRunId);
    }
  }, [selectedRunId, loadRunDetail]);

  const cats = summary?.telemetry.by_category ?? {};
  const ragStats = cats.rag;
  const dbStats = cats.db;
  const agentStats = cats.hermes_stage;
  const apiStats = cats.backend_http;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="font-display text-2xl font-bold tracking-tight">System Latency &amp; Telemetry</h2>
          <p className="text-xs text-muted-foreground">
            OpenTelemetry spans across frontend, API, RAG, Hermes stages, free LLM providers, DB, Redis, and Windows Local Agent.
          </p>
        </div>
        <Button size="sm" variant="outline" onClick={() => void loadAll()} disabled={loading} className="gap-1.5">
          <RefreshCw className={`size-3.5 ${loading ? "animate-spin" : ""}`} />
          Refresh Metrics
        </Button>
      </div>

      {error && (
        <div className="rounded-xl border border-destructive/40 bg-destructive/10 px-4 py-3 text-xs text-destructive">
          {error}
        </div>
      )}

      {/* Primary KPI Grid */}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-xl border bg-card p-4">
          <div className="flex items-center justify-between text-xs text-muted-foreground">
            <span>API Avg Latency</span>
            <Activity className="size-3.5" />
          </div>
          <div className="mt-1.5 font-mono text-xl font-semibold">
            {fmtMs(apiStats?.avg_ms ?? summary?.http_metrics.http_avg_latency_ms)}
          </div>
          <div className="mt-1 text-[11px] text-muted-foreground">
            P95 {fmtMs(apiStats?.p95_ms)} · {summary?.http_metrics.counters.http_requests_total ?? 0} req
          </div>
        </div>

        <div className="rounded-xl border bg-card p-4">
          <div className="flex items-center justify-between text-xs text-muted-foreground">
            <span>LLM TTFT &amp; Throughput</span>
            <Zap className="size-3.5" />
          </div>
          <div className="mt-1.5 font-mono text-xl font-semibold">
            {fmtMs(summary?.telemetry.llm.ttft_avg_ms)}
          </div>
          <div className="mt-1 text-[11px] text-muted-foreground">
            {summary?.telemetry.llm.tokens_per_sec_avg?.toFixed(1) ?? "0.0"} tok/s · fail{" "}
            {((summary?.telemetry.llm.failure_rate ?? 0) * 100).toFixed(1)}%
          </div>
        </div>

        <div className="rounded-xl border bg-card p-4">
          <div className="flex items-center justify-between text-xs text-muted-foreground">
            <span>RAG &amp; Cache Hit Rate</span>
            <Database className="size-3.5" />
          </div>
          <div className="mt-1.5 font-mono text-xl font-semibold">
            {((summary?.telemetry.cache.hit_rate ?? 0) * 100).toFixed(1)}%
          </div>
          <div className="mt-1 text-[11px] text-muted-foreground">
            RAG avg {fmtMs(ragStats?.avg_ms)} · DB avg {fmtMs(dbStats?.avg_ms)}
          </div>
        </div>

        <div className="rounded-xl border bg-card p-4">
          <div className="flex items-center justify-between text-xs text-muted-foreground">
            <span>Task Avg &amp; Memory</span>
            <Cpu className="size-3.5" />
          </div>
          <div className="mt-1.5 font-mono text-xl font-semibold">
            {fmtMs(summary?.task_completion_avg_ms)}
          </div>
          <div className="mt-1 text-[11px] text-muted-foreground">
            Agent avg {fmtMs(agentStats?.avg_ms)} ·{" "}
            {summary?.telemetry.process_rss_mb != null ? `${summary.telemetry.process_rss_mb} MB RSS` : "RSS n/a"}
          </div>
        </div>
      </div>

      {/* Category Breakdown */}
      <div className="rounded-xl border bg-card p-4">
        <div className="mb-3 flex items-center gap-2 text-sm font-semibold">
          <Gauge className="size-4 text-brand" />
          Subsystem Percentiles
        </div>
        {Object.keys(cats).length === 0 ? (
          <p className="text-xs text-muted-foreground">No telemetry spans recorded yet in this process.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b text-muted-foreground">
                  <th className="py-1.5 pr-4">Subsystem</th>
                  <th className="py-1.5 pr-4">Samples</th>
                  <th className="py-1.5 pr-4">Avg</th>
                  <th className="py-1.5 pr-4">P50</th>
                  <th className="py-1.5 pr-4">P95</th>
                  <th className="py-1.5">P99</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(cats).map(([name, st]) => (
                  <tr key={name} className="border-b last:border-0">
                    <td className="py-1.5 pr-4 font-mono font-medium">{name}</td>
                    <td className="py-1.5 pr-4">{st.count}</td>
                    <td className="py-1.5 pr-4 font-mono">{fmtMs(st.avg_ms)}</td>
                    <td className="py-1.5 pr-4 font-mono">{fmtMs(st.p50_ms)}</td>
                    <td className="py-1.5 pr-4 font-mono">{fmtMs(st.p95_ms)}</td>
                    <td className="py-1.5 font-mono">{fmtMs(st.p99_ms)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Provider Health */}
      <div className="rounded-xl border bg-card p-4">
        <h3 className="mb-3 text-sm font-semibold">Free Provider Health &amp; Latency EMA</h3>
        {(summary?.provider_health?.length ?? 0) === 0 ? (
          <p className="text-xs text-muted-foreground">No provider invocations recorded yet for your account.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b text-muted-foreground">
                  <th className="py-1.5 pr-4">Model</th>
                  <th className="py-1.5 pr-4">Success / Fail</th>
                  <th className="py-1.5 pr-4">Failure Rate</th>
                  <th className="py-1.5 pr-4">EMA Latency</th>
                  <th className="py-1.5">Circuit</th>
                </tr>
              </thead>
              <tbody>
                {summary?.provider_health.map((ph) => (
                  <tr key={ph.model_id} className="border-b last:border-0">
                    <td className="py-1.5 pr-4 font-mono">{ph.model_id}</td>
                    <td className="py-1.5 pr-4">
                      {ph.success_count} / {ph.failure_count}
                    </td>
                    <td className="py-1.5 pr-4 font-mono">{(ph.failure_rate * 100).toFixed(1)}%</td>
                    <td className="py-1.5 pr-4 font-mono">{fmtMs(ph.latency_ema_ms)}</td>
                    <td className="py-1.5">
                      <Badge variant={ph.circuit_state === "closed" ? "secondary" : "destructive"} className="text-[10px]">
                        {ph.circuit_state}
                      </Badge>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Before/After Benchmark Suite Comparison */}
      <div className="rounded-xl border bg-card p-4">
        <h3 className="mb-3 text-sm font-semibold">Baseline vs Optimized Benchmarks</h3>
        {benchmarks.length === 0 ? (
          <p className="text-xs text-muted-foreground">Run `benchmark_module9.py baseline` and `optimized` to compare.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b text-muted-foreground">
                  <th className="py-1.5 pr-4">Scenario</th>
                  <th className="py-1.5 pr-4">Baseline Avg</th>
                  <th className="py-1.5 pr-4">Optimized Avg</th>
                  <th className="py-1.5 pr-4">Delta</th>
                  <th className="py-1.5">LLM Calls</th>
                </tr>
              </thead>
              <tbody>
                {benchmarks.map((row) => (
                  <tr key={`${row.group}:${row.scenario}`} className="border-b last:border-0">
                    <td className="py-1.5 pr-4 font-mono">{row.scenario}</td>
                    <td className="py-1.5 pr-4 font-mono">{fmtMs(row.baseline_avg_ms)}</td>
                    <td className="py-1.5 pr-4 font-mono">{fmtMs(row.optimized_avg_ms)}</td>
                    <td className="py-1.5 pr-4 font-mono">
                      <span className={row.delta_percent <= 0 ? "text-emerald-600" : "text-amber-600"}>
                        {row.delta_percent > 0 ? `+${row.delta_percent}%` : `${row.delta_percent}%`}
                      </span>
                    </td>
                    <td className="py-1.5 font-mono">
                      {row.baseline_llm_calls != null && row.optimized_llm_calls != null
                        ? `${row.baseline_llm_calls} -> ${row.optimized_llm_calls}`
                        : "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Individual Task Execution Timeline Inspector */}
      <div className="rounded-xl border bg-card p-4">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 text-sm font-semibold">
            <Timer className="size-4 text-brand" />
            Task Execution Timeline Inspector
          </div>
          <select
            aria-label="Select run to inspect"
            value={selectedRunId}
            onChange={(e) => setSelectedRunId(e.target.value)}
            className="h-8 max-w-xs rounded-md border bg-background px-2 text-xs"
          >
            {(summary?.recent_runs ?? []).map((r) => (
              <option key={r.id} value={r.id}>
                {r.status.toUpperCase()} · {r.prompt.slice(0, 48)}
              </option>
            ))}
          </select>
        </div>

        {!runDetail ? (
          <p className="text-xs text-muted-foreground">Select a recent Hermes run to inspect stage timings and spans.</p>
        ) : (
          <div className="space-y-3 text-xs">
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant="outline">{runDetail.state_machine_state}</Badge>
              {runDetail.active_model_id && <Badge variant="secondary">{runDetail.active_model_id}</Badge>}
              <span className="font-mono text-muted-foreground">
                Total: {fmtMs(runDetail.total_duration_ms)}
              </span>
            </div>

            {Object.keys(runDetail.stage_timings_ms).length > 0 && (
              <div className="grid gap-2 sm:grid-cols-3">
                {Object.entries(runDetail.stage_timings_ms).map(([stage, ms]) => (
                  <div key={stage} className="rounded-lg border bg-muted/30 px-3 py-2">
                    <div className="text-[11px] text-muted-foreground">{stage}</div>
                    <div className="font-mono font-semibold">{fmtMs(ms)}</div>
                  </div>
                ))}
              </div>
            )}

            <div className="max-h-56 space-y-1 overflow-y-auto rounded-lg border p-2">
              {runDetail.spans.length === 0 ? (
                <div className="text-muted-foreground">No live in-process spans recorded for this historical run.</div>
              ) : (
                runDetail.spans.map((sp) => (
                  <div key={sp.span_id} className="flex items-center justify-between border-b py-1 last:border-0">
                    <div className="flex items-center gap-2">
                      <Badge variant="outline" className="text-[10px]">
                        {sp.category}
                      </Badge>
                      <span className="font-mono">{sp.name}</span>
                    </div>
                    <span className="font-mono text-muted-foreground">{fmtMs(sp.duration_ms)}</span>
                  </div>
                ))
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
