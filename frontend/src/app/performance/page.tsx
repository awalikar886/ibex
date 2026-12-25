"use client";

import Link from "next/link";

import { AppShell } from "@/components/app/app-shell";
import { PageLoading } from "@/components/app/page-state";
import { PerformanceDashboard } from "@/components/ide/performance-dashboard";
import { Button } from "@/components/ui/button";
import { useSession } from "@/lib/auth-client";

export default function PerformancePage() {
  const { data: session, isPending } = useSession();

  if (isPending) return <PageLoading />;

  if (!session?.user) {
    return (
      <div className="mx-auto max-w-md px-4 py-24 text-center">
        <h1 className="font-display text-2xl font-bold">Sign in required</h1>
        <p className="mt-2 mb-6 text-sm text-muted-foreground">
          Sign in to inspect Ibex latency telemetry and task execution timelines.
        </p>
        <Button asChild>
          <Link href="/sign-in">Sign in</Link>
        </Button>
      </div>
    );
  }

  return (
    <AppShell>
      <main className="mx-auto w-full max-w-5xl px-4 py-8 sm:px-8">
        <PerformanceDashboard />
      </main>
    </AppShell>
  );
}
