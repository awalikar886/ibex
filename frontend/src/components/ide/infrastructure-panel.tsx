"use client";

import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  Cloud,
  Cpu,
  DollarSign,
  ListTodo,
  RefreshCw,
  Server,
  Zap,
} from "lucide-react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type { InfraOverviewInfo } from "@/lib/ide-types";

type InfraTab = "overview" | "workers" | "queue" | "cloud" | "cost" | "events";

const INFRA_TABS: { key: InfraTab; label: string }[] = [
  { key: "overview", label: "Overview" },
  { key: "workers", label: "Agent Pools" },
  { key: "queue", label: "Task Queue" },
  { key: "cloud", label: "Cloud Envs" },
  { key: "cost", label: "Cost & Models" },
  { key: "events", label: "Event Stream" },
];

export function InfrastructurePanel({ workspaceId }: { workspaceId: string | null }) {
  const [tab, setTab] = useState<InfraTab>("overview");
  const [overview, setOverview] = useState<InfraOverviewInfo | null>(null);
  const [workerName, setWorkerName] = useState("");
  const [poolRole, setPoolRole] = useState("coding");
  const [execLocation, setExecLocation] = useState("local");
  const [taskTitle, setTaskTitle] = useState("");
  const [envName, setEnvName] = useState("");
  const [budgetCap, setBudgetCap] = useState("10");
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    if (!workspaceId) return;
    setLoading(true);
    try {
      const res = await fetch(`/api/ide/workspaces/${workspaceId}/infra/overview`, { cache: "no-store" });
      if (res.ok) {
        const data = (await res.json()) as InfraOverviewInfo;
        setOverview(data);
        setBudgetCap(String(data.budget.monthly_limit_usd));
      }
    } finally {
      setLoading(false);
    }
  }, [workspaceId]);

  useEffect(() => {
    void load();
  }, [load]);

  const handleRegisterWorker = async () => {
    if (!workspaceId || !workerName.trim()) return;
    const res = await fetch(`/api/ide/workspaces/${workspaceId}/infra/workers`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ worker_name: workerName.trim(), pool_role: poolRole, execution_location: execLocation }),
    });
    if (res.ok) {
      setWorkerName("");
      toast.success("Registered distributed agent worker");
      await load();
    }
  };

  const handleScheduleTask = async () => {
    if (!workspaceId || !taskTitle.trim()) return;
    const res = await fetch(`/api/ide/workspaces/${workspaceId}/infra/schedule`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title: taskTitle.trim(), pool_role: poolRole, complexity_tier: "moderate", priority: 60 }),
    });
    if (res.ok) {
      setTaskTitle("");
      toast.success("Scheduled task onto distributed queue");
      await load();
    } else {
      const err = (await res.json().catch(() => ({}))) as { detail?: string };
      toast.error(err.detail ?? "Unable to schedule task");
    }
  };

  const handleTaskAction = async (taskId: string, action: "retry" | "cancel" | "complete") => {
    if (!workspaceId) return;
    const res = await fetch(`/api/ide/workspaces/${workspaceId}/infra/tasks/${taskId}/${action}`, { method: "POST" });
    if (res.ok) {
      toast.success(`Task marked ${action}`);
      await load();
    }
  };

  const handleProvisionEnv = async () => {
    if (!workspaceId || !envName.trim()) return;
    const res = await fetch(`/api/ide/workspaces/${workspaceId}/infra/environments`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: envName.trim(), runtime_image: "python:3.12-slim" }),
    });
    if (res.ok) {
      setEnvName("");
      toast.success("Provisioned isolated cloud workspace");
      await load();
    }
  };

  const handleStopEnv = async (envId: string) => {
    if (!workspaceId) return;
    const res = await fetch(`/api/ide/workspaces/${workspaceId}/infra/environments/${envId}/stop`, { method: "POST" });
    if (res.ok) {
      toast.success("Stopped cloud environment");
      await load();
    }
  };

  const handleSaveBudget = async () => {
    if (!workspaceId) return;
    const limit = Number(budgetCap);
    if (!Number.isFinite(limit) || limit < 0) return;
    const res = await fetch(`/api/ide/workspaces/${workspaceId}/infra/budget`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ monthly_limit_usd: limit, hard_enforce: true, alert_threshold_pct: 80 }),
    });
    if (res.ok) {
      toast.success(`Updated hard budget cap ($${limit})`);
      await load();
    }
  };

  if (!workspaceId) {
    return (
      <div className="flex h-full items-center justify-center p-6 text-xs text-muted-foreground">
        Select a workspace to manage distributed infrastructure.
      </div>
    );
  }

  return (
    <div className="flex h-full flex-col gap-3 overflow-y-auto p-3 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Server className="size-4 text-brand" />
          <span className="font-semibold">Distributed Infrastructure &amp; Cost Control</span>
        </div>
        <Button size="sm" variant="outline" disabled={loading} onClick={() => void load()} className="h-7 gap-1 text-xs">
          <RefreshCw className={`size-3 ${loading ? "animate-spin" : ""}`} />
          Refresh
        </Button>
      </div>

      <div className="flex flex-wrap gap-1 rounded-md border bg-muted/30 p-0.5">
        {INFRA_TABS.map((t) => (
          <Button
            key={t.key}
            size="sm"
            variant={tab === t.key ? "default" : "ghost"}
            onClick={() => setTab(t.key)}
            className="h-6 px-2 text-[11px]"
          >
            {t.label}
          </Button>
        ))}
      </div>

      {tab === "overview" && overview && (
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
          <div className="rounded-lg border bg-muted/20 p-2">
            <div className="text-[10px] text-muted-foreground">Workers / Avg CPU</div>
            <div className="font-mono font-semibold">
              {overview.resources.worker_count} / {overview.resources.avg_cpu_pct}%
            </div>
          </div>
          <div className="rounded-lg border bg-muted/20 p-2">
            <div className="text-[10px] text-muted-foreground">Queue / DLQ</div>
            <div className="font-mono font-semibold">
              {overview.queue_stats.queued ?? 0} queued · {overview.queue_stats.dlq ?? 0} DLQ
            </div>
          </div>
          <div className="rounded-lg border bg-muted/20 p-2">
            <div className="text-[10px] text-muted-foreground">Cloud Environments</div>
            <div className="font-mono font-semibold">
              {overview.environments.filter((e) => e.status === "running").length} running
            </div>
          </div>
          <div className="rounded-lg border bg-muted/20 p-2">
            <div className="text-[10px] text-muted-foreground">Hard Budget Remaining</div>
            <div className="font-mono font-semibold text-emerald-600">
              ${overview.budget.remaining_usd.toFixed(2)} / ${overview.budget.monthly_limit_usd.toFixed(2)}
            </div>
          </div>
        </div>
      )}

      {tab === "workers" && overview && (
        <div className="space-y-2.5">
          <div className="rounded-lg border bg-muted/20 p-2.5">
            <div className="flex items-center gap-1.5 font-semibold">
              <Cpu className="size-3.5 text-brand" />
              Register Pool Worker ({overview.available_pools.length} pools)
            </div>
            <div className="mt-1.5 flex flex-wrap gap-1.5">
              <input
                value={workerName}
                onChange={(e) => setWorkerName(e.target.value)}
                placeholder="Worker name (e.g. win-node-1)..."
                className="h-7 flex-1 rounded-md border bg-background px-2 text-xs"
              />
              <select value={poolRole} onChange={(e) => setPoolRole(e.target.value)} className="h-7 rounded-md border bg-background px-2 text-xs">
                {overview.available_pools.map((p) => (
                  <option key={p} value={p}>{p}</option>
                ))}
              </select>
              <select value={execLocation} onChange={(e) => setExecLocation(e.target.value)} className="h-7 rounded-md border bg-background px-2 text-xs">
                <option value="local">local</option>
                <option value="remote">remote</option>
                <option value="cloud">cloud</option>
              </select>
              <Button size="sm" onClick={() => void handleRegisterWorker()} className="h-7 px-2.5 text-[11px]">
                Register
              </Button>
            </div>
          </div>
          <ul className="space-y-1 text-[11px]">
            {overview.workers.map((w) => (
              <li key={w.id} className="flex items-center justify-between rounded border bg-background/60 px-2 py-1.5">
                <span className="font-medium">{w.worker_name} ({w.pool_role} · {w.execution_location})</span>
                <Badge variant="outline" className="text-[9px]">
                  {w.health_status} · CPU {w.cpu_pct}% · {w.latency_ms}ms
                </Badge>
              </li>
            ))}
          </ul>
        </div>
      )}

      {tab === "queue" && overview && (
        <div className="space-y-2.5">
          <div className="rounded-lg border bg-muted/20 p-2.5">
            <div className="flex items-center gap-1.5 font-semibold">
              <ListTodo className="size-3.5 text-brand" />
              Schedule Distributed Workload
            </div>
            <div className="mt-1.5 flex gap-1.5">
              <input
                value={taskTitle}
                onChange={(e) => setTaskTitle(e.target.value)}
                placeholder="Workload description..."
                className="h-7 flex-1 rounded-md border bg-background px-2 text-xs"
              />
              <Button size="sm" onClick={() => void handleScheduleTask()} className="h-7 px-2.5 text-[11px]">
                Schedule
              </Button>
            </div>
          </div>
          <ul className="space-y-1.5 text-[11px]">
            {overview.tasks.slice(0, 10).map((t) => (
              <li key={t.id} className="space-y-1 rounded border bg-background/60 p-2">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-medium">{t.title}</span>
                  <Badge variant={t.status === "dlq" ? "destructive" : "outline"} className="text-[9px]">
                    {t.status} · {t.execution_target}
                  </Badge>
                </div>
                <div className="text-[10px] text-muted-foreground">{t.scheduled_reason}</div>
                <div className="flex gap-1">
                  <Button size="sm" variant="outline" onClick={() => void handleTaskAction(t.id, "complete")} className="h-5 px-2 text-[10px]">
                    Complete
                  </Button>
                  {t.status === "dlq" && (
                    <Button size="sm" variant="outline" onClick={() => void handleTaskAction(t.id, "retry")} className="h-5 px-2 text-[10px]">
                      Retry DLQ
                    </Button>
                  )}
                  <Button size="sm" variant="ghost" onClick={() => void handleTaskAction(t.id, "cancel")} className="h-5 px-2 text-[10px]">
                    Cancel
                  </Button>
                </div>
              </li>
            ))}
          </ul>
        </div>
      )}

      {tab === "cloud" && overview && (
        <div className="space-y-2.5">
          <div className="rounded-lg border bg-muted/20 p-2.5">
            <div className="flex items-center gap-1.5 font-semibold">
              <Cloud className="size-3.5 text-brand" />
              Provision Isolated Cloud Environment
            </div>
            <div className="mt-1.5 flex gap-1.5">
              <input
                value={envName}
                onChange={(e) => setEnvName(e.target.value)}
                placeholder="Environment name (e.g. staging-runner)..."
                className="h-7 flex-1 rounded-md border bg-background px-2 text-xs"
              />
              <Button size="sm" onClick={() => void handleProvisionEnv()} className="h-7 px-2.5 text-[11px]">
                Provision
              </Button>
            </div>
          </div>
          <ul className="space-y-1 text-[11px]">
            {overview.environments.map((e) => (
              <li key={e.id} className="flex items-center justify-between rounded border bg-background/60 px-2 py-1.5">
                <span>{e.name} ({e.runtime_image} · {e.sandbox_profile})</span>
                <div className="flex items-center gap-1.5">
                  <Badge variant="outline" className="text-[9px]">{e.status}</Badge>
                  {e.status === "running" && (
                    <Button size="sm" variant="ghost" onClick={() => void handleStopEnv(e.id)} className="h-5 px-2 text-[10px]">
                      Stop
                    </Button>
                  )}
                </div>
              </li>
            ))}
          </ul>
        </div>
      )}

      {tab === "cost" && overview && (
        <div className="space-y-2.5">
          <div className="rounded-lg border bg-muted/20 p-2.5">
            <div className="flex items-center gap-1.5 font-semibold">
              <DollarSign className="size-3.5 text-emerald-500" />
              Hard Infrastructure Spending Limit
            </div>
            <div className="mt-1.5 flex items-center gap-2">
              <input
                value={budgetCap}
                onChange={(e) => setBudgetCap(e.target.value)}
                type="number"
                min="0"
                step="1"
                aria-label="Monthly budget cap USD"
                className="h-7 w-28 rounded-md border bg-background px-2 text-xs"
              />
              <Button size="sm" onClick={() => void handleSaveBudget()} className="h-7 px-2.5 text-[11px]">
                Enforce Hard Cap
              </Button>
              <span className="font-mono text-[10px] text-muted-foreground">
                Spent: ${overview.budget.spent_usd.toFixed(4)}
              </span>
            </div>
          </div>

          <div className="rounded-lg border bg-muted/20 p-2.5">
            <div className="flex items-center gap-1.5 font-semibold">
              <Zap className="size-3.5 text-amber-500" />
              Model Provider Latency &amp; Health ({overview.model_health.length})
            </div>
            <ul className="mt-1 space-y-1 font-mono text-[10px]">
              {overview.model_health.slice(0, 8).map((m) => (
                <li key={m.model_id} className="flex justify-between rounded border bg-background/50 px-2 py-1">
                  <span>{m.model_id}</span>
                  <span>{m.avg_latency_ms}ms · {m.success_count} ok / {m.failure_count} err</span>
                </li>
              ))}
            </ul>
          </div>
        </div>
      )}

      {tab === "events" && overview && (
        <div className="rounded-lg border bg-muted/20 p-2.5">
          <div className="flex items-center gap-1.5 font-semibold">
            <Activity className="size-3.5 text-brand" />
            Typed Platform Event Stream ({overview.events.length})
          </div>
          <ul className="mt-1.5 space-y-1 font-mono text-[10px]">
            {overview.events.map((ev) => (
              <li key={ev.id} className="rounded border bg-background/50 px-2 py-1">
                [{ev.schema_version}:{ev.severity}] {ev.event_type} — {ev.title}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
