"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowRight, Bot, Clock, Plus, Search, ShieldAlert } from "lucide-react";

import { AppShell } from "@/components/app/app-shell";
import { PageLoading } from "@/components/app/page-state";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Kbd } from "@/components/ui/kbd";
import { Skeleton } from "@/components/ui/skeleton";
import { useSession } from "@/lib/auth-client";
import type { AgentRunInfo } from "@/lib/ide-types";
import { cn } from "@/lib/utils";

export default function RunsPage() {
  const { data: session, isPending } = useSession();
  const [runs, setRuns] = useState<AgentRunInfo[]>([]);
  const [loading, setLoading] = useState(true);
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState<"all" | "completed" | "active" | "attention">("all");
  const searchRef = useRef<HTMLInputElement | null>(null);

  const loadRuns = useCallback(async () => {
    setLoading(true);
    try {
      const res = await fetch("/api/ide/runs?limit=100", { cache: "no-store" });
      if (res.ok) setRuns((await res.json()) as AgentRunInfo[]);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (session?.user?.id) void loadRuns();
    else setLoading(false);
  }, [session?.user?.id, loadRuns]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (e.key === "/" && !t?.closest("input, textarea, select")) {
        e.preventDefault();
        searchRef.current?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  if (isPending) return <PageLoading />;

  if (!session?.user) {
    return (
      <div className="mx-auto max-w-md px-4 py-24 text-center">
        <h1 className="font-display text-2xl font-bold">Sign in required</h1>
        <p className="mt-2 mb-6 text-sm text-muted-foreground">Sign in to inspect your Hermes execution history.</p>
        <Button asChild><Link href="/sign-in">Sign in</Link></Button>
      </div>
    );
  }

  const q = search.trim().toLowerCase();
  const activeStatuses = new Set(["queued", "planning", "running", "waiting_approval", "paused"]);
  const attentionStatuses = new Set(["failed", "stopped", "waiting_approval"]);

  const filtered = runs.filter((r) => {
    if (q && !r.prompt.toLowerCase().includes(q) && !(r.summary ?? "").toLowerCase().includes(q)) return false;
    if (filter === "completed") return r.status === "completed";
    if (filter === "active") return activeStatuses.has(r.status);
    if (filter === "attention") return attentionStatuses.has(r.status);
    return true;
  });

  const filters = [
    { id: "all" as const, label: "All", count: runs.length },
    { id: "completed" as const, label: "Completed", count: runs.filter((r) => r.status === "completed").length },
    { id: "active" as const, label: "Active", count: runs.filter((r) => activeStatuses.has(r.status)).length },
    { id: "attention" as const, label: "Attention", count: runs.filter((r) => attentionStatuses.has(r.status)).length },
  ];

  return (
    <AppShell>
      <main className="mx-auto w-full max-w-6xl px-4 py-8 sm:px-8">
        <div className="flex flex-col gap-4 md:flex-row md:items-end md:justify-between">
          <div>
            <h1 className="font-display text-3xl font-bold tracking-tight">Execution History</h1>
            <p className="mt-1 text-sm text-muted-foreground">
              {runs.length} recorded Hermes autonomous run{runs.length === 1 ? "" : "s"}.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <div className="relative flex-1 md:w-72 md:flex-none">
              <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
              <Input
                ref={searchRef}
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search runs…"
                className="h-9 bg-background pl-9 pr-8"
              />
              <Kbd className="absolute right-2 top-1/2 -translate-y-1/2">/</Kbd>
            </div>
            <Button asChild size="sm" className="h-9 bg-brand text-brand-foreground hover:bg-brand/90">
              <Link href="/ide">
                <Plus className="size-4" />
                New Task
              </Link>
            </Button>
          </div>
        </div>

        <div className="mt-6 flex flex-wrap gap-1.5" role="tablist">
          {filters.map((f) => (
            <button
              key={f.id}
              type="button"
              role="tab"
              aria-selected={filter === f.id}
              onClick={() => setFilter(f.id)}
              className={cn(
                "inline-flex h-8 items-center gap-1.5 rounded-full border px-3 text-xs font-medium transition-colors",
                filter === f.id
                  ? "border-foreground bg-foreground text-background"
                  : "bg-background text-muted-foreground hover:text-foreground",
              )}
            >
              <span>{f.label}</span>
              <span className="tabular-nums opacity-70">{f.count}</span>
            </button>
          ))}
        </div>

        <div className="mt-6">
          {loading ? (
            <div className="space-y-3">
              <Skeleton className="h-24 w-full rounded-2xl" />
              <Skeleton className="h-24 w-full rounded-2xl" />
            </div>
          ) : filtered.length === 0 ? (
            <div className="flex flex-col items-center rounded-2xl border border-dashed bg-background px-6 py-16 text-center">
              <Bot className="size-8 text-muted-foreground" />
              <h2 className="mt-3 text-base font-semibold">No runs found</h2>
              <p className="mt-1 text-sm text-muted-foreground">
                Open the Hermes IDE Workbench to run your first autonomous task.
              </p>
              <Button asChild className="mt-5">
                <Link href="/ide">Open IDE Workbench</Link>
              </Button>
            </div>
          ) : (
            <ul className="space-y-3">
              {filtered.map((run) => (
                <li
                  key={run.id}
                  className="rounded-2xl border bg-background p-4 shadow-[0_1px_2px_rgb(0_0_0/0.04)] transition-colors hover:border-foreground/25"
                >
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge
                          variant={run.status === "completed" ? "default" : "secondary"}
                          className={
                            run.status === "completed"
                              ? "bg-emerald-600 text-white hover:bg-emerald-600"
                              : run.status === "waiting_approval"
                                ? "bg-amber-500 text-white hover:bg-amber-500"
                                : ""
                          }
                        >
                          {run.status === "waiting_approval" && <ShieldAlert className="mr-1 size-3" />}
                          {run.status}
                        </Badge>
                        {run.active_model_id && (
                          <code className="rounded bg-muted px-1.5 py-0.5 font-mono text-[11px] text-muted-foreground">
                            {run.active_model_id}
                          </code>
                        )}
                        <span className="inline-flex items-center gap-1 text-xs text-muted-foreground">
                          <Clock className="size-3" />
                          {new Date(run.created_at).toLocaleString()}
                        </span>
                      </div>
                      <p className="text-sm font-medium">{run.prompt}</p>
                      {run.summary && <p className="text-xs text-muted-foreground">{run.summary}</p>}
                    </div>
                    <Button asChild size="sm" variant="outline">
                      <Link href={`/ide?runId=${encodeURIComponent(run.id)}`}>
                        Open in IDE
                        <ArrowRight className="size-3.5" />
                      </Link>
                    </Button>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      </main>
    </AppShell>
  );
}
