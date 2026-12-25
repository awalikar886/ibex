"use client";

import { useCallback, useEffect, useState } from "react";
import { Blocks, CheckCircle2, ShieldAlert, Upload } from "lucide-react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

interface ExtensionCatalogItem {
  id: string;
  extension_id: string;
  name: string;
  publisher: string;
  version: string;
  category: string;
  description: string;
  risk_level: string;
  requires_approval: boolean;
  visibility: string;
  signature_verified: boolean;
}

const DEFAULT_SAMPLE_MANIFEST = JSON.stringify(
  {
    extension_id: "acme.code-metrics",
    name: "Code Metrics Analyzer",
    publisher: "acme-dev",
    version: "0.1.0",
    category: "code_analysis",
    description: "Inspects Python/TypeScript complexity metrics inside Ibex.",
    entrypoint: "main.py",
    capabilities: ["code_analysis"],
    permissions: ["workspace:read"],
    execution_environment: "python_sandbox",
    resource_limits: { max_memory_mb: 256, max_timeout_seconds: 30, max_cpu_seconds: 15, max_network_requests: 0 },
  },
  null,
  2,
);

export function ExtensionRegistryPanel() {
  const [extensions, setExtensions] = useState<ExtensionCatalogItem[]>([]);
  const [manifestText, setManifestText] = useState(DEFAULT_SAMPLE_MANIFEST);
  const [validationStatus, setValidationStatus] = useState<{
    valid: boolean;
    risk_level: string;
    requires_approval: boolean;
    errors: string[];
  } | null>(null);

  const loadCatalog = useCallback(async () => {
    const res = await fetch("/api/ide/extensions", { cache: "no-store" });
    if (res.ok) {
      setExtensions((await res.json()) as ExtensionCatalogItem[]);
    }
  }, []);

  useEffect(() => {
    void loadCatalog();
  }, [loadCatalog]);

  const handleValidate = async () => {
    let parsed: unknown;
    try {
      parsed = JSON.parse(manifestText);
    } catch {
      toast.error("Manifest is not valid JSON");
      return;
    }
    const res = await fetch("/api/ide/extensions/validate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ manifest: parsed }),
    });
    if (res.ok) {
      const data = (await res.json()) as {
        valid: boolean;
        risk_level: string;
        requires_approval: boolean;
        errors: string[];
      };
      setValidationStatus(data);
      if (data.valid) toast.success(`Manifest valid (${data.risk_level} risk)`);
      else toast.error("Manifest validation failed");
    }
  };

  const handlePublish = async () => {
    let parsed: unknown;
    try {
      parsed = JSON.parse(manifestText);
    } catch {
      toast.error("Manifest is not valid JSON");
      return;
    }
    const res = await fetch("/api/ide/extensions/publish", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ manifest: parsed, visibility: "private" }),
    });
    if (res.ok) {
      toast.success("Published extension manifest to registry");
      await loadCatalog();
    } else {
      toast.error("Failed to publish extension");
    }
  };

  return (
    <section className="rounded-2xl border bg-background p-5 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2.5">
          <span className="flex size-9 items-center justify-center rounded-lg bg-muted">
            <Blocks className="size-4" />
          </span>
          <div>
            <h2 className="text-sm font-semibold">Extension SDK &amp; Registry</h2>
            <p className="text-xs text-muted-foreground">
              Validate `ibex.extension.json` manifests, inspect permission risk levels, and publish extensions.
            </p>
          </div>
        </div>
        <div className="flex gap-1.5">
          <Button size="sm" variant="outline" onClick={() => void handleValidate()} className="h-8 gap-1 text-xs">
            <CheckCircle2 className="size-3.5" />
            Validate Manifest
          </Button>
          <Button size="sm" onClick={() => void handlePublish()} className="h-8 gap-1 text-xs">
            <Upload className="size-3.5" />
            Publish
          </Button>
        </div>
      </div>

      <textarea
        aria-label="Extension manifest JSON"
        value={manifestText}
        onChange={(e) => setManifestText(e.target.value)}
        className="mt-3 min-h-[140px] w-full rounded-xl border bg-muted/20 p-2.5 font-mono text-[11px]"
      />

      {validationStatus && (
        <div className="mt-2 flex flex-wrap items-center gap-2 rounded-lg border bg-muted/20 px-3 py-2 text-[11px]">
          <Badge variant={validationStatus.valid ? "secondary" : "destructive"} className="text-[10px]">
            {validationStatus.valid ? "Schema Valid" : "Invalid"}
          </Badge>
          <Badge variant="outline" className="text-[10px]">
            Risk: {validationStatus.risk_level}
          </Badge>
          {validationStatus.requires_approval && (
            <span className="inline-flex items-center gap-1 text-amber-600 dark:text-amber-400">
              <ShieldAlert className="size-3" />
              Requires explicit approval on install
            </span>
          )}
        </div>
      )}

      <div className="mt-3 space-y-1.5">
        <div className="font-semibold">Registered Extensions ({extensions.length})</div>
        {extensions.length === 0 ? (
          <p className="text-[11px] text-muted-foreground">No extensions published yet.</p>
        ) : (
          extensions.map((ext) => (
            <div key={ext.id} className="flex items-center justify-between rounded-lg border bg-muted/15 px-3 py-2">
              <div>
                <div className="font-medium">
                  {ext.name} <span className="font-mono text-[10px] text-muted-foreground">{ext.extension_id}@{ext.version}</span>
                </div>
                <div className="text-[11px] text-muted-foreground">{ext.description}</div>
              </div>
              <div className="flex items-center gap-1.5">
                <Badge variant="outline" className="text-[9px]">
                  {ext.category}
                </Badge>
                <Badge variant={ext.risk_level === "high" ? "destructive" : "secondary"} className="text-[9px]">
                  {ext.risk_level}
                </Badge>
              </div>
            </div>
          ))
        )}
      </div>
    </section>
  );
}
