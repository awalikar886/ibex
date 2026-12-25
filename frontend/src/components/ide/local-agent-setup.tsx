"use client";

import { useCallback, useEffect, useState } from "react";
import { Check, Copy, FolderOpen, FolderPlus, Laptop, Loader2, Plus, Trash2 } from "lucide-react";
import { toast } from "sonner";

import { FolderBrowserDialog } from "@/components/ide/folder-browser-dialog";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import type { IdeWorkspace, LocalAgentInfo } from "@/lib/ide-types";

export function LocalAgentSetupPanel({
  onWorkspaceCreated,
}: {
  onWorkspaceCreated?: (ws: IdeWorkspace) => void;
}) {
  const [agents, setAgents] = useState<LocalAgentInfo[]>([]);
  const [workspaces, setWorkspaces] = useState<IdeWorkspace[]>([]);
  const [loading, setLoading] = useState(true);
  const [agentName, setAgentName] = useState("Windows Workstation");
  const [folderPath, setFolderPath] = useState("E:\\Fox");
  const [wsName, setWsName] = useState("");
  const [creatingAgent, setCreatingAgent] = useState(false);
  const [creatingWs, setCreatingWs] = useState(false);
  const [revealedToken, setRevealedToken] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [browseOpen, setBrowseOpen] = useState(false);

  const load = useCallback(async () => {
    try {
      const [aRes, wRes] = await Promise.all([
        fetch("/api/ide/agents", { cache: "no-store" }),
        fetch("/api/ide/workspaces", { cache: "no-store" }),
      ]);
      if (aRes.ok) setAgents((await aRes.json()) as LocalAgentInfo[]);
      if (wRes.ok) setWorkspaces((await wRes.json()) as IdeWorkspace[]);
    } catch {
      // Errors handled silently on initial load if backend isn't running yet
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const handleCreateAgent = async () => {
    setCreatingAgent(true);
    try {
      const res = await fetch("/api/ide/agents", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: agentName.trim() || "Windows Workstation",
          authorized_folders: folderPath.trim() ? [folderPath.trim()] : [],
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data?.detail || "Failed to generate pairing token");
      setRevealedToken(data.token);
      setCopied(false);
      await load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to create local agent pairing");
    } finally {
      setCreatingAgent(false);
    }
  };

  const handleRevoke = async (id: string) => {
    try {
      const res = await fetch(`/api/ide/agents/${id}`, { method: "DELETE" });
      if (!res.ok) throw new Error("Failed to revoke agent");
      toast.success("Local agent revoked");
      await load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to revoke agent");
    }
  };

  const handleCreateWorkspace = async () => {
    if (!folderPath.trim()) return;
    setCreatingWs(true);
    try {
      const derivedName =
        wsName.trim() || folderPath.trim().split(/[/\\]/).filter(Boolean).pop() || "Project";
      const res = await fetch("/api/ide/workspaces", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: derivedName,
          root_path: folderPath.trim(),
        }),
      });
      const data = (await res.json()) as IdeWorkspace & { detail?: string };
      if (!res.ok) throw new Error(data?.detail || "Failed to add workspace");
      toast.success(`Added workspace ${data.name}`);
      setWsName("");
      await load();
      onWorkspaceCreated?.(data);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to add workspace");
    } finally {
      setCreatingWs(false);
    }
  };

  const pairCmd = revealedToken
    ? `python -m agent.main pair --token ${revealedToken} --folder "${folderPath || "E:\\Fox"}"\npython -m agent.main start`
    : "";

  const copyCommand = async () => {
    if (!pairCmd) return;
    await navigator.clipboard.writeText(pairCmd);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  return (
    <section className="mb-8 overflow-hidden rounded-xl border bg-card" aria-labelledby="local-agent-title">
      <div className="flex flex-wrap items-start justify-between gap-3 border-b p-5">
        <div className="min-w-0">
          <h2 id="local-agent-title" className="text-sm font-semibold">
            Windows Local Agent & Authorized Project Folders
          </h2>
          <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
            Pair the Python Windows Local Agent so Hermes can read, patch, search, run tests, and inspect Git diffs in your real local project folders.
          </p>
        </div>
      </div>

      <div className="space-y-5 p-5">
        {/* Pair new Windows Local Agent */}
        <div className="grid gap-3 rounded-lg border bg-muted/30 p-4 sm:grid-cols-[1fr_1fr_auto] sm:items-end">
          <div className="space-y-1.5">
            <Label htmlFor="agent-name" className="text-xs">Device Name</Label>
            <Input
              id="agent-name"
              value={agentName}
              onChange={(e) => setAgentName(e.target.value)}
              placeholder="Windows Workstation"
              className="h-9 text-xs"
            />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="agent-folder" className="text-xs">Authorized Folder Path</Label>
            <Input
              id="agent-folder"
              value={folderPath}
              onChange={(e) => setFolderPath(e.target.value)}
              placeholder="E:\Fox"
              className="h-9 font-mono text-xs"
            />
          </div>
          <Button size="sm" onClick={() => void handleCreateAgent()} disabled={creatingAgent}>
            {creatingAgent ? <Loader2 className="size-3.5 animate-spin" /> : <Plus className="size-3.5" />}
            Pair Local Agent
          </Button>
        </div>

        {/* Paired Devices */}
        {loading ? (
          <Skeleton className="h-14 w-full" />
        ) : agents.length === 0 ? (
          <p className="text-xs text-muted-foreground">No Windows Local Agents paired yet.</p>
        ) : (
          <ul className="divide-y rounded-lg border">
            {agents.map((agent) => (
              <li key={agent.id} className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
                <div className="flex min-w-0 items-center gap-3">
                  <span className="flex size-8 shrink-0 items-center justify-center rounded-md border bg-background">
                    <Laptop className="size-4 text-muted-foreground" />
                  </span>
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="truncate text-sm font-medium">{agent.name}</span>
                      <Badge
                        variant={agent.status === "online" ? "default" : "secondary"}
                        className={
                          agent.status === "online"
                            ? "bg-emerald-600 text-white hover:bg-emerald-600"
                            : ""
                        }
                      >
                        {agent.status}
                      </Badge>
                      <code className="rounded bg-muted px-1.5 py-0.5 font-mono text-[11px] text-muted-foreground">
                        {agent.token_prefix}…
                      </code>
                    </div>
                    <p className="mt-0.5 truncate text-xs text-muted-foreground">
                      Folders: {agent.authorized_folders.join(", ") || "None configured"}
                      {agent.hostname ? ` · ${agent.hostname}` : ""}
                    </p>
                  </div>
                </div>
                {!agent.revoked_at && (
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => void handleRevoke(agent.id)}
                    className="text-muted-foreground hover:text-destructive"
                  >
                    <Trash2 className="size-3.5" />
                    Revoke
                  </Button>
                )}
              </li>
            ))}
          </ul>
        )}

        {/* Register Project Folder Workspace */}
        <div className="border-t pt-4">
          <p className="mb-2 text-xs font-medium">Registered IDE Workspaces ({workspaces.length})</p>
          <div className="grid gap-2 sm:grid-cols-[160px_1fr_auto_auto]">
            <Input
              value={wsName}
              onChange={(e) => setWsName(e.target.value)}
              placeholder="Workspace label"
              className="h-9 text-xs"
            />
            <Input
              value={folderPath}
              onChange={(e) => setFolderPath(e.target.value)}
              placeholder="E:\Projects\my-app"
              className="h-9 font-mono text-xs"
            />
            <Button size="sm" variant="secondary" type="button" onClick={() => setBrowseOpen(true)}>
              <FolderOpen className="size-3.5" />
              Browse…
            </Button>
            <Button size="sm" variant="outline" onClick={() => void handleCreateWorkspace()} disabled={creatingWs}>
              <FolderPlus className="size-3.5" />
              Add Folder
            </Button>
          </div>
          {workspaces.length > 0 && (
            <div className="mt-3 flex flex-wrap gap-2">
              {workspaces.map((ws) => (
                <Badge key={ws.id} variant="outline" className="gap-1.5 py-1 font-normal">
                  <span
                    className={`size-1.5 rounded-full ${ws.agent_status === "online" ? "bg-emerald-500" : "bg-stone-400"}`}
                  />
                  <span className="font-medium">{ws.name}</span>
                  <span className="font-mono text-[11px] text-muted-foreground">{ws.root_path}</span>
                </Badge>
              ))}
            </div>
          )}
        </div>
      </div>

      <Dialog open={revealedToken !== null} onOpenChange={(open) => !open && setRevealedToken(null)}>
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>Windows Local Agent Pairing Token</DialogTitle>
            <DialogDescription>
              Run these commands from <code className="font-mono">e:\Fox\local_agent</code> to connect your local project folders securely.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3">
            <pre className="overflow-x-auto rounded-lg border bg-muted p-3 font-mono text-xs">
              {pairCmd}
            </pre>
            <Button variant="outline" size="sm" onClick={() => void copyCommand()}>
              {copied ? <Check className="size-3.5" /> : <Copy className="size-3.5" />}
              {copied ? "Copied" : "Copy PowerShell Commands"}
            </Button>
          </div>
          <DialogFooter>
            <Button onClick={() => setRevealedToken(null)}>Done</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      <FolderBrowserDialog
        open={browseOpen}
        onOpenChange={setBrowseOpen}
        initialPath={folderPath}
        showNameField={false}
        confirmLabel="Use Folder"
        onConfirm={(picked) => {
          setFolderPath(picked);
        }}
      />
    </section>
  );
}
