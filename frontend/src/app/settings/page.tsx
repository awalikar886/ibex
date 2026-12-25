"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { LogOut, ShieldCheck, SunMoon, User as UserIcon } from "lucide-react";

import { AppShell } from "@/components/app/app-shell";
import { ExtensionRegistryPanel } from "@/components/app/extension-registry-panel";
import { OrgWorkspaceManager } from "@/components/app/org-workspace-manager";
import { PageLoading } from "@/components/app/page-state";
import { PreferencesPanel } from "@/components/app/preferences-panel";
import { ThemeToggle } from "@/components/theme-toggle";
import { Button } from "@/components/ui/button";
import { signOut, useSession } from "@/lib/auth-client";

export default function SettingsPage() {
  const { data: session, isPending } = useSession();
  const router = useRouter();

  if (isPending) return <PageLoading />;

  if (!session?.user) {
    return (
      <div className="mx-auto max-w-md px-4 py-24 text-center">
        <h1 className="font-display text-2xl font-bold">Sign in required</h1>
        <p className="mt-2 mb-6 text-sm text-muted-foreground">Sign in to view account and IDE settings.</p>
        <Button asChild><Link href="/sign-in">Sign in</Link></Button>
      </div>
    );
  }

  const handleSignOut = async () => {
    await signOut();
    router.push("/");
    router.refresh();
  };

  return (
    <AppShell>
      <main className="mx-auto w-full max-w-3xl px-4 py-8 sm:px-8">
        <h1 className="font-display text-3xl font-bold tracking-tight">Settings</h1>
        <p className="mt-1 text-sm text-muted-foreground">Manage your Hermes AI IDE account and preferences.</p>

        <div className="mt-8 space-y-5">
          <section className="rounded-2xl border bg-background p-5">
            <div className="flex items-center gap-3">
              <span className="flex size-9 items-center justify-center rounded-lg bg-muted">
                <UserIcon className="size-4" />
              </span>
              <div>
                <h2 className="text-sm font-semibold">{session.user.name || "Developer"}</h2>
                <p className="text-xs text-muted-foreground">{session.user.email}</p>
              </div>
            </div>
          </section>

          <section className="flex items-center justify-between rounded-2xl border bg-background p-5">
            <div className="flex items-center gap-3">
              <span className="flex size-9 items-center justify-center rounded-lg bg-muted">
                <SunMoon className="size-4" />
              </span>
              <div>
                <h2 className="text-sm font-semibold">Theme</h2>
                <p className="text-xs text-muted-foreground">Switch between light and dark IDE surfaces.</p>
              </div>
            </div>
            <ThemeToggle />
          </section>

          <section className="rounded-2xl border bg-background p-5">
            <div className="flex items-start gap-3">
              <span className="flex size-9 items-center justify-center rounded-lg bg-emerald-500/10 text-emerald-600">
                <ShieldCheck className="size-4" />
              </span>
              <div className="space-y-1 text-xs text-muted-foreground">
                <h2 className="text-sm font-semibold text-foreground">Free-Only & Approval Safety Policy</h2>
                <p>
                  Paid AI endpoints and paid fallbacks are permanently blocked. Shell commands, Git commits, and sensitive config edits require explicit user approval.
                </p>
              </div>
            </div>
          </section>

          <OrgWorkspaceManager />

          <PreferencesPanel />

          <ExtensionRegistryPanel />

          <div className="pt-2">
            <Button variant="outline" onClick={() => void handleSignOut()} className="gap-2 text-destructive hover:text-destructive">
              <LogOut className="size-4" />
              Sign out
            </Button>
          </div>
        </div>
      </main>
    </AppShell>
  );
}
