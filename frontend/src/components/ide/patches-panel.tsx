"use client";

import { useCallback, useEffect, useState } from "react";
import { Check, RefreshCw, RotateCcw, ShieldAlert, X } from "lucide-react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import type { StagedPatchSetInfo } from "@/lib/ide-types";

export function PatchesPanel({
  workspaceId,
  onAppliedOrRolledBack,
}: {
  workspaceId: string | null;
  onAppliedOrRolledBack?: () => void;
}) {
  const [patchSets, setPatchSets] = useState<StagedPatchSetInfo[]>([]);
  const [selectedMap, setSelectedMap] = useState<Record<string, Record<string, boolean>>>({});
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    if (!workspaceId) return;
    setLoading(true);
    try {
      const res = await fetch(`/api/ide/workspaces/${workspaceId}/patches`, { cache: "no-store" });
      if (res.ok) {
        const list = (await res.json()) as StagedPatchSetInfo[];
        setPatchSets(list);
        const initSel: Record<string, Record<string, boolean>> = {};
        for (const ps of list) {
          initSel[ps.id] = {};
          for (const item of ps.items) {
            initSel[ps.id][item.path] = item.status !== "rejected";
          }
        }
        setSelectedMap(initSel);
      }
    } finally {
      setLoading(false);
    }
  }, [workspaceId]);

  useEffect(() => {
    void load();
  }, [load]);

  const applySelected = async (ps: StagedPatchSetInfo) => {
    const map = selectedMap[ps.id] ?? {};
    const selectedPaths = ps.items.filter((i) => map[i.path]).map((i) => i.path);
    const rejectedPaths = ps.items.filter((i) => !map[i.path]).map((i) => i.path);
    const res = await fetch(`/api/ide/patches/${ps.id}/apply`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ selected_paths: selectedPaths, rejected_paths: rejectedPaths }),
    });
    const data = (await res.json()) as { detail?: string };
    if (!res.ok) {
      toast.error(data.detail || "Failed to apply patch set");
      return;
    }
    toast.success(`Applied ${selectedPaths.length} file change(s)`);
    await load();
    onAppliedOrRolledBack?.();
  };

  const rollback = async (patchId: string) => {
    const res = await fetch(`/api/ide/patches/${patchId}/rollback`, { method: "POST" });
    if (!res.ok) {
      toast.error("Failed to rollback patch set");
      return;
    }
    toast.success("Rolled back patch set safely");
    await load();
    onAppliedOrRolledBack?.();
  };

  if (!workspaceId) {
    return (
      <div className="flex h-full items-center justify-center p-6 text-xs text-muted-foreground">
        Select a workspace to preview multi-file changes.
      </div>
    );
  }

  return (
    <div className="flex h-full flex-col gap-3 overflow-y-auto p-3 text-xs">
      <div className="flex items-center justify-between">
        <span className="font-semibold">Staged Multi-File Change Preview</span>
        <Button size="sm" variant="outline" onClick={() => void load()} disabled={loading} className="h-7 gap-1 text-xs">
          <RefreshCw className={`size-3 ${loading ? "animate-spin" : ""}`} />
          Refresh
        </Button>
      </div>

      {patchSets.length === 0 ? (
        <div className="rounded-xl border border-dashed p-5 text-center text-muted-foreground">
          No staged multi-file patch sets for this workspace yet.
        </div>
      ) : (
        patchSets.map((ps) => (
          <div key={ps.id} className="space-y-2 rounded-xl border bg-muted/20 p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <span className="font-semibold">{ps.title}</span>
                <Badge variant="outline" className="text-[10px]">
                  {ps.status}
                </Badge>
                <Badge variant="secondary" className="text-[10px]">
                  risk: {ps.risk_level}
                </Badge>
              </div>
              <div className="flex items-center gap-1.5">
                {ps.status === "pending" && (
                  <Button
                    size="sm"
                    onClick={() => void applySelected(ps)}
                    className="h-7 gap-1 bg-emerald-600 text-xs text-white hover:bg-emerald-700"
                  >
                    <Check className="size-3" />
                    Apply Selected
                  </Button>
                )}
                {ps.has_rollback && ps.status !== "rolled_back" && (
                  <Button size="sm" variant="outline" onClick={() => void rollback(ps.id)} className="h-7 gap-1 text-xs">
                    <RotateCcw className="size-3" />
                    Rollback
                  </Button>
                )}
              </div>
            </div>

            {ps.items.map((item) => (
              <div key={item.path} className="space-y-1.5 rounded-lg border bg-background p-2.5">
                <div className="flex items-center justify-between gap-2">
                  <label className="flex items-center gap-2 font-mono text-[11px]">
                    <Checkbox
                      checked={Boolean(selectedMap[ps.id]?.[item.path])}
                      disabled={ps.status !== "pending"}
                      onCheckedChange={(checked) =>
                        setSelectedMap((prev) => ({
                          ...prev,
                          [ps.id]: { ...(prev[ps.id] ?? {}), [item.path]: Boolean(checked) },
                        }))
                      }
                    />
                    <span>{item.path}</span>
                  </label>
                  <div className="flex items-center gap-1.5">
                    <span className="font-mono text-[10px] text-emerald-600">+{item.additions}</span>
                    <span className="font-mono text-[10px] text-rose-600">-{item.deletions}</span>
                    {!item.syntax_valid && (
                      <Badge variant="destructive" className="gap-1 text-[10px]">
                        <ShieldAlert className="size-2.5" />
                        Syntax Error
                      </Badge>
                    )}
                    {item.status === "rejected" && (
                      <Badge variant="outline" className="gap-1 text-[10px]">
                        <X className="size-2.5" />
                        Rejected
                      </Badge>
                    )}
                  </div>
                </div>
                {item.validation_error && (
                  <p className="text-[11px] text-destructive">{item.validation_error}</p>
                )}
                {item.diff && (
                  <pre className="max-h-36 overflow-auto rounded bg-muted/40 p-2 font-mono text-[10px]">
                    {item.diff}
                  </pre>
                )}
              </div>
            ))}
          </div>
        ))
      )}
    </div>
  );
}
