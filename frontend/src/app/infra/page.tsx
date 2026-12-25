"use client";

import { useEffect, useState } from "react";
import Link from "next/link";

import { AppShell } from "@/components/app/app-shell";
import { PageLoading } from "@/components/app/page-state";
import { InfrastructurePanel } from "@/components/ide/infrastructure-panel";
import { Button } from "@/components/ui/button";
import { useSession } from "@/lib/auth-client";
import type { IdeWorkspace } from "@/lib/ide-types";

export default function InfraPage() {
  const { data: session, isPending } = useSession();
  const [workspaces, setWorkspaces] = useState<IdeWorkspace[]>([]);
  const [activeWsId, setActiveWsId] = useState<string | null>(null);

  useEffect(() => {
    if (!session?.user) return;
    void fetch("/api/ide/workspaces", { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : []))
      .then((rows: IdeWorkspace[]) => {
        setWorkspaces(rows);
        if (rows.length > 0) setActiveWsId(rows[0].id);
      })
      .catch(() => {});
  }, [session?.user]);

  if (isPending) return <PageLoading />;

  if (!session?.user) {
    return (
      <div className="mx-auto max-w-md px-4 py-24 text-center">
        <h1 className="font-display text-2xl font-bold">Sign in required</h1>
        <p className="mt-2 mb-6 text-sm text-muted-foreground">
          Sign in to manage distributed workers, cloud sandboxes, and infrastructure budgets.
        </p>
        <Button asChild>
          <Link href="/sign-in">Sign in</Link>
        </Button>
      </div>
    );
  }

  return (
    <AppShell>
      <main className="mx-auto w-full max-w-6xl space-y-4 px-4 py-6 sm:px-8">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h1 className="font-display text-xl font-bold">Distributed AI Infrastructure</h1>
            <p className="text-xs text-muted-foreground">
              Agent Pools, Workload Scheduler, Task Queue/DLQ, Cloud Envs &amp; Hard Cost Governance
            </p>
          </div>
          {workspaces.length > 0 && (
            <select
              value={activeWsId ?? ""}
              onChange={(e) => setActiveWsId(e.target.value)}
              aria-label="Workspace selector"
              className="h-8 rounded-md border bg-background px-2.5 text-xs"
            >
              {workspaces.map((ws) => (
                <option key={ws.id} value={ws.id}>
                  {ws.name}
                </option>
              ))}
            </select>
          )}
        </div>
        <div className="min-h-[540px] rounded-xl border bg-card">
          <InfrastructurePanel workspaceId={activeWsId} />
        </div>
      </main>
    </AppShell>
  );
}
