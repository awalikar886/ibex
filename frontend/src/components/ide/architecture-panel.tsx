"use client";

import { useCallback, useEffect, useState } from "react";
import { AlertTriangle, Copy, RefreshCw, Share2 } from "lucide-react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type { ArchitectureInfo, OnboardingOverviewInfo } from "@/lib/ide-types";

const DIAGRAM_LABELS: { key: string; label: string }[] = [
  { key: "architecture", label: "System" },
  { key: "api_flow", label: "API Flow" },
  { key: "er_diagram", label: "Database ER" },
  { key: "dependency_graph", label: "Dependencies" },
  { key: "auth_flow", label: "Auth Flow" },
  { key: "agent_collaboration", label: "Agents" },
];

export function ArchitecturePanel({ workspaceId }: { workspaceId: string | null }) {
  const [onboarding, setOnboarding] = useState<OnboardingOverviewInfo | null>(null);
  const [arch, setArch] = useState<ArchitectureInfo | null>(null);
  const [activeDiagram, setActiveDiagram] = useState<string>("architecture");
  const [loading, setLoading] = useState(false);

  const load = useCallback(
    async (refresh = false) => {
      if (!workspaceId) return;
      setLoading(true);
      try {
        const [onbRes, archRes] = await Promise.all([
          fetch(`/api/ide/workspaces/${workspaceId}/onboarding?force=${refresh}`, { cache: "no-store" }),
          fetch(`/api/ide/workspaces/${workspaceId}/architecture?refresh=${refresh}`, { cache: "no-store" }),
        ]);
        if (onbRes.ok) setOnboarding((await onbRes.json()) as OnboardingOverviewInfo);
        if (archRes.ok) setArch((await archRes.json()) as ArchitectureInfo);
      } finally {
        setLoading(false);
      }
    },
    [workspaceId],
  );

  useEffect(() => {
    void load(false);
  }, [load]);

  if (!workspaceId) {
    return (
      <div className="flex h-full items-center justify-center p-6 text-xs text-muted-foreground">
        Select a workspace to generate architecture intelligence.
      </div>
    );
  }

  const mermaidSource = arch?.diagrams?.[activeDiagram] ?? "";

  return (
    <div className="flex h-full flex-col gap-3 overflow-y-auto p-3 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Share2 className="size-4 text-brand" />
          <span className="font-semibold">Project Architecture &amp; Intelligence</span>
          {arch && (
            <Badge variant={arch.health_score >= 80 ? "secondary" : "destructive"} className="text-[10px]">
              Health {arch.health_score}/100
            </Badge>
          )}
        </div>
        <Button
          size="sm"
          variant="outline"
          disabled={loading}
          onClick={() => void load(true)}
          className="h-7 gap-1 text-xs"
        >
          <RefreshCw className={`size-3 ${loading ? "animate-spin" : ""}`} />
          Re-index
        </Button>
      </div>

      {onboarding && (
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
          <div className="rounded-lg border bg-muted/20 p-2">
            <div className="text-[10px] text-muted-foreground">Files / Lines</div>
            <div className="font-mono font-semibold">
              {onboarding.overview.file_count} / {onboarding.overview.total_lines.toLocaleString()}
            </div>
          </div>
          <div className="rounded-lg border bg-muted/20 p-2">
            <div className="text-[10px] text-muted-foreground">API Endpoints</div>
            <div className="font-mono font-semibold">{onboarding.overview.api_endpoints.length}</div>
          </div>
          <div className="rounded-lg border bg-muted/20 p-2">
            <div className="text-[10px] text-muted-foreground">DB Models</div>
            <div className="font-mono font-semibold">{onboarding.overview.database_schemas.length}</div>
          </div>
          <div className="rounded-lg border bg-muted/20 p-2">
            <div className="text-[10px] text-muted-foreground">Circular Deps</div>
            <div className="font-mono font-semibold">
              {onboarding.dependency_graph.circular_dependencies.length}
            </div>
          </div>
        </div>
      )}

      {onboarding && onboarding.overview.frameworks.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {onboarding.overview.frameworks.map((fw) => (
            <Badge key={fw} variant="outline" className="text-[10px]">
              {fw}
            </Badge>
          ))}
        </div>
      )}

      {arch && arch.circular_dependencies.length > 0 && (
        <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 p-2.5 text-[11px]">
          <div className="flex items-center gap-1.5 font-semibold text-amber-800 dark:text-amber-300">
            <AlertTriangle className="size-3.5" />
            Circular dependencies detected ({arch.circular_dependencies.length})
          </div>
          <ul className="mt-1 space-y-0.5 font-mono text-[10px]">
            {arch.circular_dependencies.slice(0, 5).map((cycle, i) => (
              <li key={i}>{cycle.join(" -> ")}</li>
            ))}
          </ul>
        </div>
      )}

      <div className="flex flex-wrap items-center justify-between gap-2 border-t pt-2">
        <div className="flex flex-wrap gap-1">
          {DIAGRAM_LABELS.map((item) => (
            <Button
              key={item.key}
              size="sm"
              variant={activeDiagram === item.key ? "default" : "outline"}
              onClick={() => setActiveDiagram(item.key)}
              className="h-6 px-2 text-[11px]"
            >
              {item.label}
            </Button>
          ))}
        </div>
        {mermaidSource && (
          <Button
            size="sm"
            variant="ghost"
            onClick={() => {
              void navigator.clipboard?.writeText(mermaidSource);
              toast.success("Copied Mermaid diagram source");
            }}
            className="h-6 gap-1 px-2 text-[11px]"
          >
            <Copy className="size-3" />
            Copy Mermaid
          </Button>
        )}
      </div>

      <pre className="min-h-[180px] flex-1 overflow-auto rounded-xl border bg-muted/30 p-3 font-mono text-[11px] leading-relaxed">
        {mermaidSource || (loading ? "Analyzing project..." : "No diagram data available.")}
      </pre>
    </div>
  );
}
