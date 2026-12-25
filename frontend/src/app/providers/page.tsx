"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { ShieldCheck } from "lucide-react";

import { AppShell } from "@/components/app/app-shell";
import { PageLoading } from "@/components/app/page-state";
import { ProviderConnectionsPanel } from "@/components/ide/provider-connections";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { useSession } from "@/lib/auth-client";
import type { FreeModelInfo } from "@/lib/ide-types";

export default function ProvidersPage() {
  const { data: session, isPending } = useSession();
  const [models, setModels] = useState<FreeModelInfo[]>([]);

  const loadModels = useCallback(async () => {
    const res = await fetch("/api/ide/models", { cache: "no-store" });
    if (res.ok) setModels((await res.json()) as FreeModelInfo[]);
  }, []);

  useEffect(() => {
    if (session?.user?.id) void loadModels();
  }, [session?.user?.id, loadModels]);

  if (isPending) return <PageLoading />;

  if (!session?.user) {
    return (
      <div className="mx-auto max-w-md px-4 py-24 text-center">
        <h1 className="font-display text-2xl font-bold">Sign in required</h1>
        <p className="mt-2 mb-6 text-sm text-muted-foreground">Sign in to configure free AI model providers.</p>
        <Button asChild><Link href="/sign-in">Sign in</Link></Button>
      </div>
    );
  }

  return (
    <AppShell>
      <main className="mx-auto w-full max-w-4xl px-4 py-8 sm:px-8">
        <div className="mb-8">
          <h1 className="font-display text-3xl font-bold tracking-tight">Free AI Providers & Model Registry</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Connect zero-cost provider accounts. The automatic router only dispatches to verified $0 endpoints.
          </p>
        </div>

        <ProviderConnectionsPanel onUpdated={() => void loadModels()} />

        <section className="overflow-hidden rounded-xl border bg-card">
          <div className="flex items-center justify-between border-b p-5">
            <div>
              <h2 className="text-sm font-semibold">Verified Free Model Registry ({models.length})</h2>
              <p className="mt-0.5 text-xs text-muted-foreground">
                Every registered model enforces $0.00 input/output pricing and automatic free-only fallback.
              </p>
            </div>
            <Badge variant="secondary" className="gap-1 text-xs">
              <ShieldCheck className="size-3.5 text-emerald-600" />
              Free-Only Policy
            </Badge>
          </div>

          <div className="divide-y">
            {models.map((m) => (
              <div key={m.id} className="flex flex-wrap items-center justify-between gap-3 px-5 py-3.5 text-xs">
                <div className="min-w-0 flex-1 space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-semibold text-foreground">{m.display_name}</span>
                    <code className="rounded bg-muted px-1.5 py-0.5 font-mono text-[11px] text-muted-foreground">
                      {m.id}
                    </code>
                    <Badge
                      variant={m.available ? "default" : "outline"}
                      className={m.available ? "bg-emerald-600 text-white hover:bg-emerald-600" : "text-muted-foreground"}
                    >
                      {m.available ? "Ready ($0)" : m.unavailable_reason || "Unavailable"}
                    </Badge>
                  </div>
                  <div className="flex flex-wrap gap-1">
                    {m.capabilities.map((cap) => (
                      <Badge key={cap} variant="secondary" className="text-[10px] font-normal">
                        {cap}
                      </Badge>
                    ))}
                  </div>
                </div>
                <div className="text-right font-mono text-[11px] text-muted-foreground">
                  <div>{Math.round(m.context_window / 1000)}k ctx</div>
                  <div>$0.00 / 1M tok</div>
                </div>
              </div>
            ))}
          </div>
        </section>
      </main>
    </AppShell>
  );
}
