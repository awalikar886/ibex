"use client";

import Link from "next/link";

import { AppShell } from "@/components/app/app-shell";
import { PageLoading } from "@/components/app/page-state";
import { LocalAgentSetupPanel } from "@/components/ide/local-agent-setup";
import { Button } from "@/components/ui/button";
import { useSession } from "@/lib/auth-client";

export default function AgentsPage() {
  const { data: session, isPending } = useSession();

  if (isPending) return <PageLoading />;

  if (!session?.user) {
    return (
      <div className="mx-auto max-w-md px-4 py-24 text-center">
        <h1 className="font-display text-2xl font-bold">Sign in required</h1>
        <p className="mt-2 mb-6 text-sm text-muted-foreground">Sign in to manage Windows Local Agents and workspaces.</p>
        <Button asChild><Link href="/sign-in">Sign in</Link></Button>
      </div>
    );
  }

  return (
    <AppShell>
      <main className="mx-auto w-full max-w-4xl px-4 py-8 sm:px-8">
        <div className="mb-8">
          <h1 className="font-display text-3xl font-bold tracking-tight">Windows Local Agent & Workspaces</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Authorize local project folders and connect the Python Windows Agent for sandboxed file, Git, and command access.
          </p>
        </div>

        <LocalAgentSetupPanel />
      </main>
    </AppShell>
  );
}
