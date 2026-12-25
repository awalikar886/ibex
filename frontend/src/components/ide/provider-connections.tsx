"use client";

import { useCallback, useEffect, useState } from "react";
import { AlertCircle, CheckCircle2, ExternalLink, KeyRound, Loader2, ShieldCheck, Trash2 } from "lucide-react";
import { toast } from "sonner";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Progress } from "@/components/ui/progress";
import { Skeleton } from "@/components/ui/skeleton";
import type { ProviderInfo } from "@/lib/ide-types";
import { cn } from "@/lib/utils";

export function ProviderConnectionsPanel({ onUpdated }: { onUpdated?: () => void }) {
  const [providers, setProviders] = useState<ProviderInfo[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [savingId, setSavingId] = useState<string | null>(null);
  const [draftKeys, setDraftKeys] = useState<Record<string, string>>({});
  const [draftBaseUrls, setDraftBaseUrls] = useState<Record<string, string>>({});
  const [draftAccountIds, setDraftAccountIds] = useState<Record<string, string>>({});

  const load = useCallback(async () => {
    try {
      setError(null);
      const res = await fetch("/api/ide/providers", { cache: "no-store" });
      if (!res.ok) {
        const msg = await res.text();
        throw new Error(msg || "Failed to load AI providers");
      }
      const data = (await res.json()) as ProviderInfo[];
      setProviders(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load AI providers");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const handleSave = async (provider: ProviderInfo) => {
    setSavingId(provider.provider_id);
    try {
      const apiKey = draftKeys[provider.provider_id]?.trim();
      const baseUrl = draftBaseUrls[provider.provider_id]?.trim() || provider.base_url || undefined;
      const accountId =
        draftAccountIds[provider.provider_id]?.trim() || provider.account_identifier || undefined;

      const res = await fetch("/api/ide/providers", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          provider_id: provider.provider_id,
          api_key: apiKey || undefined,
          base_url: baseUrl,
          account_identifier: accountId,
          is_enabled: true,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data?.detail || "Failed to verify provider");

      setDraftKeys((prev) => ({ ...prev, [provider.provider_id]: "" }));
      if (data.verified_free_tier) {
        toast.success(`${provider.display_name} verified on free tier`);
      } else {
        toast.warning(data.status_message || "Could not verify free-tier connection");
      }
      await load();
      onUpdated?.();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Provider verification failed");
    } finally {
      setSavingId(null);
    }
  };

  const handleRemove = async (providerId: string) => {
    setSavingId(providerId);
    try {
      const res = await fetch(`/api/ide/providers/${providerId}`, { method: "DELETE" });
      if (!res.ok) throw new Error("Failed to disconnect provider");
      toast.success("Provider disconnected");
      await load();
      onUpdated?.();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to disconnect provider");
    } finally {
      setSavingId(null);
    }
  };

  return (
    <section className="mb-8 overflow-hidden rounded-xl border bg-card" aria-labelledby="free-providers-title">
      <div className="flex flex-wrap items-start justify-between gap-3 border-b p-5">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <h2 id="free-providers-title" className="text-sm font-semibold">
              Free AI Model Providers
            </h2>
            <Badge variant="secondary" className="gap-1 text-[11px]">
              <ShieldCheck className="size-3 text-emerald-600" />
              Zero-Cost Policy Enforced
            </Badge>
          </div>
          <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
            Connect verified free-tier endpoints or local Ollama. Paid models and paid fallbacks are strictly blocked.
          </p>
        </div>
      </div>

      {error && (
        <div className="p-5 pb-0">
          <Alert variant="destructive">
            <AlertCircle className="size-4" />
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        </div>
      )}

      <div className="divide-y">
        {loading ? (
          <div className="space-y-3 p-5">
            <Skeleton className="h-20 w-full" />
            <Skeleton className="h-20 w-full" />
          </div>
        ) : (
          providers.map((provider) => {
            const requiresKey = provider.quota_metadata.requires_api_key !== false;
            const requiresAccount = provider.quota_metadata.requires_account_id === true;
            const reqToday = Number(provider.quota_metadata.requests_today ?? 0);
            const cap = provider.quota_metadata.daily_free_request_cap
              ? Number(provider.quota_metadata.daily_free_request_cap)
              : null;
            const pct = cap ? Math.min(100, Math.round((reqToday / cap) * 100)) : 0;
            const busy = savingId === provider.provider_id;

            return (
              <div key={provider.provider_id} className="space-y-3 p-5">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-sm font-semibold">{provider.display_name}</span>
                      {provider.verified_free_tier ? (
                        <Badge className="gap-1 bg-emerald-600/15 text-emerald-700 hover:bg-emerald-600/15 dark:text-emerald-400">
                          <CheckCircle2 className="size-3" />
                          Verified Free
                        </Badge>
                      ) : (
                        <Badge variant="outline" className="text-muted-foreground">
                          {provider.has_key ? "Needs verification" : "Not connected"}
                        </Badge>
                      )}
                      {provider.key_prefix && (
                        <code className="rounded bg-muted px-1.5 py-0.5 font-mono text-[11px] text-muted-foreground">
                          {provider.key_prefix}
                        </code>
                      )}
                    </div>
                    <p className="mt-1 text-xs text-muted-foreground">
                      {provider.quota_metadata.free_tier_terms}
                    </p>
                    {provider.status_message && provider.status_message !== "Not configured" && (
                      <p
                        className={cn(
                          "mt-1 text-xs",
                          provider.verified_free_tier ? "text-emerald-600 dark:text-emerald-400" : "text-amber-600",
                        )}
                      >
                        {provider.status_message}
                      </p>
                    )}
                  </div>

                  {provider.quota_metadata.docs_url && (
                    <a
                      href={String(provider.quota_metadata.docs_url)}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
                    >
                      Free tier docs
                      <ExternalLink className="size-3" />
                    </a>
                  )}
                </div>

                {cap !== null && (
                  <div className="space-y-1">
                    <div className="flex items-center justify-between text-[11px] text-muted-foreground">
                      <span>Daily free quota usage</span>
                      <span className="tabular-nums">
                        {reqToday} / {cap} requests
                      </span>
                    </div>
                    <Progress value={pct} className="h-1.5" />
                  </div>
                )}

                <div className="grid gap-2 sm:grid-cols-[minmax(0,1fr)_auto]">
                  <div className="flex flex-wrap gap-2">
                    {requiresKey && (
                      <div className="min-w-[200px] flex-1 space-y-1">
                        <Label htmlFor={`key-${provider.provider_id}`} className="sr-only">
                          API Key
                        </Label>
                        <div className="relative">
                          <KeyRound className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
                          <Input
                            id={`key-${provider.provider_id}`}
                            type="password"
                            value={draftKeys[provider.provider_id] ?? ""}
                            onChange={(e) =>
                              setDraftKeys((prev) => ({
                                ...prev,
                                [provider.provider_id]: e.target.value,
                              }))
                            }
                            placeholder={
                              provider.has_key
                                ? "Enter new key to replace stored encrypted key"
                                : `Paste ${provider.display_name} free API key`
                            }
                            className="h-9 pl-8 text-xs"
                          />
                        </div>
                      </div>
                    )}

                    {requiresAccount && (
                      <Input
                        value={draftAccountIds[provider.provider_id] ?? provider.account_identifier ?? ""}
                        onChange={(e) =>
                          setDraftAccountIds((prev) => ({
                            ...prev,
                            [provider.provider_id]: e.target.value,
                          }))
                        }
                        placeholder="Cloudflare Account ID"
                        className="h-9 w-48 text-xs"
                      />
                    )}

                    {provider.provider_id === "ollama" && (
                      <Input
                        value={draftBaseUrls[provider.provider_id] ?? provider.base_url ?? "http://localhost:11434"}
                        onChange={(e) =>
                          setDraftBaseUrls((prev) => ({
                            ...prev,
                            [provider.provider_id]: e.target.value,
                          }))
                        }
                        placeholder="http://localhost:11434"
                        className="h-9 flex-1 font-mono text-xs"
                      />
                    )}
                  </div>

                  <div className="flex items-center gap-2">
                    <Button
                      size="sm"
                      disabled={busy}
                      onClick={() => void handleSave(provider)}
                    >
                      {busy ? <Loader2 className="size-3.5 animate-spin" /> : null}
                      {provider.provider_id === "ollama" ? "Check & Connect" : "Save & Verify"}
                    </Button>
                    {(provider.has_key || provider.verified_free_tier) && (
                      <Button
                        size="sm"
                        variant="ghost"
                        disabled={busy}
                        onClick={() => void handleRemove(provider.provider_id)}
                        aria-label={`Disconnect ${provider.display_name}`}
                      >
                        <Trash2 className="size-3.5 text-muted-foreground" />
                      </Button>
                    )}
                  </div>
                </div>
              </div>
            );
          })
        )}
      </div>
    </section>
  );
}
