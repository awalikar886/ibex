"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense } from "react";

import { PageLoading } from "@/components/app/page-state";
import { IdeWorkbench } from "@/components/ide/ide-workbench";
import { Button } from "@/components/ui/button";
import { useSession } from "@/lib/auth-client";

function IdePageInner() {
  const { data: session, isPending } = useSession();
  const searchParams = useSearchParams();
  const initialPrompt = searchParams.get("prompt");
  const initialRunId = searchParams.get("runId");

  if (isPending) {
    return <PageLoading />;
  }

  if (!session?.user) {
    return (
      <div className="mx-auto max-w-md px-4 py-24 text-center">
        <h1 className="font-display text-3xl font-bold tracking-tight">Hermes AI IDE</h1>
        <p className="mt-3 mb-8 text-sm text-muted-foreground">
          Sign in to access your Hermes AI IDE workspaces, local Windows agent, and free AI models.
        </p>
        <Button asChild size="lg">
          <Link href="/sign-in">Sign in</Link>
        </Button>
      </div>
    );
  }

  return <IdeWorkbench initialPrompt={initialPrompt} initialRunId={initialRunId} />;
}

export default function IdePage() {
  return (
    <Suspense fallback={<PageLoading />}>
      <IdePageInner />
    </Suspense>
  );
}
