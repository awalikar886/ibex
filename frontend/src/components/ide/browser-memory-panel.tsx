"use client";

import { useCallback, useEffect, useState } from "react";
import { Brain, Globe, Loader2, Play, Plus, Trash2 } from "lucide-react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { MemoryItemInfo } from "@/lib/ide-types";

interface BrowserVerifyResult {
  passed: boolean;
  blocked?: boolean;
  error?: string;
  console_errors: string[];
  failed_requests: { url: string; status: number }[];
  route_results: { route: string; status: number; title: string; overflow_x: boolean }[];
  screenshot_base64?: string | null;
}

export function BrowserAndMemoryPanel({ workspaceId }: { workspaceId: string | null }) {
  const [url, setUrl] = useState("http://127.0.0.1:3107");
  const [routesInput, setRoutesInput] = useState("/,/sign-in");
  const [runningBrowser, setRunningBrowser] = useState(false);
  const [browserResult, setBrowserResult] = useState<BrowserVerifyResult | null>(null);

  const [memories, setMemories] = useState<MemoryItemInfo[]>([]);
  const [memTitle, setMemTitle] = useState("");
  const [memContent, setMemContent] = useState("");

  const loadMemories = useCallback(async () => {
    if (!workspaceId) return;
    const res = await fetch(`/api/ide/workspaces/${workspaceId}/memory`, { cache: "no-store" });
    if (res.ok) {
      setMemories((await res.json()) as MemoryItemInfo[]);
    }
  }, [workspaceId]);

  useEffect(() => {
    void loadMemories();
  }, [loadMemories]);

  const handleRunBrowser = async () => {
    if (!workspaceId) return;
    setRunningBrowser(true);
    try {
      const routes = routesInput
        .split(",")
        .map((r) => r.trim())
        .filter(Boolean);
      const res = await fetch(`/api/ide/workspaces/${workspaceId}/browser-test`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url, routes: routes.length ? routes : ["/"], check_mobile: true }),
      });
      const data = (await res.json()) as BrowserVerifyResult & { detail?: string };
      if (!res.ok) {
        toast.error(data.detail || "Browser verification failed");
        return;
      }
      setBrowserResult(data);
    } finally {
      setRunningBrowser(false);
    }
  };

  const handleAddMemory = async () => {
    if (!workspaceId || !memTitle.trim() || !memContent.trim()) return;
    const res = await fetch(`/api/ide/workspaces/${workspaceId}/memory`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        tier: "project",
        category: "decision",
        title: memTitle.trim(),
        content: memContent.trim(),
      }),
    });
    if (res.ok) {
      setMemTitle("");
      setMemContent("");
      toast.success("Saved project memory");
      await loadMemories();
    }
  };

  const handleDeleteMemory = async (id: string) => {
    const res = await fetch(`/api/ide/memory/${id}`, { method: "DELETE" });
    if (res.ok) {
      setMemories((prev) => prev.filter((m) => m.id !== id));
    }
  };

  if (!workspaceId) {
    return (
      <div className="flex h-full items-center justify-center p-6 text-xs text-muted-foreground">
        Select a workspace to test running apps or inspect project memory.
      </div>
    );
  }

  return (
    <div className="grid h-full grid-cols-1 gap-3 overflow-y-auto p-3 text-xs lg:grid-cols-2">
      {/* Playwright Autonomous Browser Preview & Verification */}
      <div className="space-y-2 rounded-xl border bg-muted/15 p-3">
        <div className="flex items-center gap-1.5 font-semibold">
          <Globe className="size-4 text-brand" />
          Autonomous Browser Verification (Playwright)
        </div>
        <div className="flex flex-wrap gap-2">
          <Input
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            placeholder="http://127.0.0.1:3107"
            className="h-8 flex-1 text-xs"
          />
          <Input
            value={routesInput}
            onChange={(e) => setRoutesInput(e.target.value)}
            placeholder="/,/ide"
            className="h-8 w-36 text-xs"
          />
          <Button size="sm" onClick={() => void handleRunBrowser()} disabled={runningBrowser} className="h-8 gap-1 text-xs">
            {runningBrowser ? <Loader2 className="size-3 animate-spin" /> : <Play className="size-3" />}
            Verify UI
          </Button>
        </div>

        {browserResult && (
          <div className="space-y-2 pt-1">
            <div className="flex items-center gap-2">
              <Badge variant={browserResult.passed ? "secondary" : "destructive"} className="text-[10px]">
                {browserResult.passed ? "All Checks Passed" : "Issues Detected"}
              </Badge>
              <span className="text-[11px] text-muted-foreground">
                Console errors: {browserResult.console_errors.length} · Failed requests:{" "}
                {browserResult.failed_requests.length}
              </span>
            </div>
            {browserResult.error && <p className="text-[11px] text-destructive">{browserResult.error}</p>}
            {browserResult.route_results.length > 0 && (
              <ul className="space-y-1 font-mono text-[10px]">
                {browserResult.route_results.map((r, i) => (
                  <li key={i} className="flex items-center justify-between rounded border bg-background px-2 py-1">
                    <span>{r.route}</span>
                    <span>
                      HTTP {r.status} {r.overflow_x ? "· OVERFLOW-X" : "· responsive ok"}
                    </span>
                  </li>
                ))}
              </ul>
            )}
            {browserResult.screenshot_base64 && (
              /* eslint-disable-next-line @next/next/no-img-element */
              <img
                src={`data:image/png;base64,${browserResult.screenshot_base64}`}
                alt="Playwright verification screenshot"
                className="max-h-48 w-full rounded-lg border object-contain"
              />
            )}
          </div>
        )}
      </div>

      {/* Persistent 3-Tier Memory */}
      <div className="space-y-2 rounded-xl border bg-muted/15 p-3">
        <div className="flex items-center gap-1.5 font-semibold">
          <Brain className="size-4 text-brand" />
          Persistent Project Memory
        </div>
        <div className="flex flex-col gap-1.5">
          <Input
            value={memTitle}
            onChange={(e) => setMemTitle(e.target.value)}
            placeholder="Decision or convention title..."
            className="h-8 text-xs"
          />
          <div className="flex gap-1.5">
            <Input
              value={memContent}
              onChange={(e) => setMemContent(e.target.value)}
              placeholder="Summary (secrets automatically redacted)..."
              className="h-8 flex-1 text-xs"
            />
            <Button size="sm" variant="outline" onClick={() => void handleAddMemory()} className="h-8 gap-1 text-xs">
              <Plus className="size-3" />
              Save
            </Button>
          </div>
        </div>

        <div className="max-h-56 space-y-1.5 overflow-y-auto pt-1">
          {memories.length === 0 ? (
            <p className="text-[11px] text-muted-foreground">No stored project memory yet.</p>
          ) : (
            memories.map((m) => (
              <div key={m.id} className="rounded-lg border bg-background p-2">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5">
                    <Badge variant="outline" className="text-[9px]">
                      {m.tier}
                    </Badge>
                    <span className="font-medium">{m.title}</span>
                  </div>
                  <button
                    type="button"
                    onClick={() => void handleDeleteMemory(m.id)}
                    className="text-muted-foreground hover:text-destructive"
                    aria-label="Delete memory"
                  >
                    <Trash2 className="size-3" />
                  </button>
                </div>
                <p className="mt-1 text-[11px] text-muted-foreground">{m.content}</p>
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
