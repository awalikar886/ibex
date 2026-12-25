"use client";

import { RefreshCw, RotateCcw } from "lucide-react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

export function DiffViewer({
  diff,
  loading,
  onRefresh,
  onRollbackAll,
}: {
  diff: string;
  loading: boolean;
  onRefresh: () => void;
  onRollbackAll: () => void;
}) {
  const lines = diff ? diff.split("\n") : [];

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between gap-2 border-b px-3 py-2">
        <span className="text-xs font-medium text-muted-foreground">
          Working Tree Git Diff
        </span>
        <div className="flex items-center gap-2">
          <Button size="sm" variant="ghost" onClick={onRefresh} disabled={loading} className="h-7 gap-1 px-2 text-xs">
            <RefreshCw className={cn("size-3", loading && "animate-spin")} />
            Refresh
          </Button>
          {diff.trim() && (
            <Button
              size="sm"
              variant="outline"
              onClick={onRollbackAll}
              className="h-7 gap-1 px-2 text-xs text-destructive hover:text-destructive"
            >
              <RotateCcw className="size-3" />
              Rollback Changes
            </Button>
          )}
        </div>
      </div>

      <div className="flex-1 overflow-auto p-3 font-mono text-xs leading-relaxed">
        {!diff.trim() ? (
          <p className="text-muted-foreground">Working tree is clean — no uncommitted changes.</p>
        ) : (
          <pre className="space-y-0.5">
            {lines.map((line, i) => {
              const cls = line.startsWith("+") && !line.startsWith("+++")
                ? "bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                : line.startsWith("-") && !line.startsWith("---")
                  ? "bg-red-500/10 text-red-700 dark:text-red-300"
                  : line.startsWith("@@")
                    ? "text-sky-600 dark:text-sky-400"
                    : "text-muted-foreground";
              return (
                <div key={i} className={cn("whitespace-pre-wrap break-all px-1.5", cls)}>
                  {line || " "}
                </div>
              );
            })}
          </pre>
        )}
      </div>
    </div>
  );
}
