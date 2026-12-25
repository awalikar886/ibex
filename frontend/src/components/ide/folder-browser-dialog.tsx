"use client";

import { useCallback, useEffect, useState } from "react";
import {
  ChevronRight,
  CornerLeftUp,
  Folder,
  FolderOpen,
  HardDrive,
  Home,
  Loader2,
  RefreshCw,
} from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

interface BrowseEntry {
  name: string;
  path: string;
  type: "drive" | "home" | "dir";
}

interface BrowseResult {
  current_path: string;
  parent_path: string | null;
  entries: BrowseEntry[];
}

export function FolderBrowserDialog({
  open,
  onOpenChange,
  initialPath = "",
  title = "Select Local Project Folder",
  description = "Browse your Windows machine via the Local Agent or use the native Windows folder picker.",
  showNameField = true,
  confirmLabel = "Add Workspace",
  onConfirm,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  initialPath?: string;
  title?: string;
  description?: string;
  showNameField?: boolean;
  confirmLabel?: string;
  onConfirm: (path: string, name?: string) => Promise<void> | void;
}) {
  const [currentPath, setCurrentPath] = useState(initialPath);
  const [parentPath, setParentPath] = useState<string | null>(null);
  const [entries, setEntries] = useState<BrowseEntry[]>([]);
  const [selectedPath, setSelectedPath] = useState(initialPath);
  const [workspaceName, setWorkspaceName] = useState("");
  const [loading, setLoading] = useState(false);
  const [pickingNative, setPickingNative] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [browseError, setBrowseError] = useState<string | null>(null);

  const loadDir = useCallback(async (targetPath: string) => {
    setLoading(true);
    setBrowseError(null);
    try {
      const res = await fetch(
        `/api/ide/agents/browse?path=${encodeURIComponent(targetPath)}`,
        { cache: "no-store" },
      );
      const data = (await res.json()) as BrowseResult & { detail?: string };
      if (!res.ok) {
        throw new Error(data?.detail || "Could not browse folders");
      }
      setCurrentPath(data.current_path ?? "");
      setParentPath(data.parent_path ?? null);
      setEntries(data.entries ?? []);
      if (data.current_path) {
        setSelectedPath(data.current_path);
      }
    } catch (err) {
      setBrowseError(err instanceof Error ? err.message : "Failed to browse folders");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!open) return;
    setWorkspaceName("");
    setSelectedPath(initialPath);
    void loadDir("");
  }, [open, initialPath, loadDir]);

  const handleNativePick = async () => {
    setPickingNative(true);
    try {
      const res = await fetch("/api/ide/agents/pick-folder", { method: "POST" });
      const data = (await res.json()) as {
        cancelled?: boolean;
        path?: string | null;
        detail?: string;
      };
      if (!res.ok) {
        throw new Error(data?.detail || "Native picker failed");
      }
      if (!data.cancelled && data.path) {
        setSelectedPath(data.path);
        void loadDir(data.path);
      }
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not open Windows folder picker");
    } finally {
      setPickingNative(false);
    }
  };

  const handleConfirm = async () => {
    const chosen = selectedPath.trim() || currentPath.trim();
    if (!chosen) return;
    setSubmitting(true);
    try {
      await onConfirm(chosen, workspaceName.trim() || undefined);
      onOpenChange(false);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>{description}</DialogDescription>
        </DialogHeader>

        <div className="space-y-3">
          {/* Toolbar */}
          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={loading || currentPath === ""}
              onClick={() => void loadDir(parentPath ?? "")}
              className="h-8 gap-1 text-xs"
            >
              <CornerLeftUp className="size-3.5" />
              Up
            </Button>
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={loading}
              onClick={() => void loadDir("")}
              className="h-8 gap-1 text-xs"
            >
              <HardDrive className="size-3.5" />
              Drives
            </Button>
            <Button
              type="button"
              size="sm"
              variant="secondary"
              disabled={pickingNative}
              onClick={() => void handleNativePick()}
              className="ml-auto h-8 gap-1.5 text-xs"
            >
              {pickingNative ? (
                <Loader2 className="size-3.5 animate-spin" />
              ) : (
                <FolderOpen className="size-3.5" />
              )}
              Windows Folder Picker
            </Button>
          </div>

          {/* Current breadcrumb / path */}
          <div className="flex items-center gap-2 rounded-lg border bg-muted/40 px-3 py-1.5 text-xs">
            <span className="truncate font-mono text-muted-foreground">
              {currentPath || "This PC (Drives & Home)"}
            </span>
            <Button
              type="button"
              size="icon-sm"
              variant="ghost"
              onClick={() => void loadDir(currentPath)}
              disabled={loading}
              aria-label="Refresh folder list"
              className="ml-auto size-6"
            >
              <RefreshCw className={`size-3 ${loading ? "animate-spin" : ""}`} />
            </Button>
          </div>

          {/* Folder List */}
          <div className="h-60 overflow-y-auto rounded-xl border bg-background p-1.5">
            {loading ? (
              <div className="flex h-full items-center justify-center gap-2 text-xs text-muted-foreground">
                <Loader2 className="size-4 animate-spin" />
                Loading folders…
              </div>
            ) : browseError ? (
              <div className="flex h-full flex-col items-center justify-center p-4 text-center text-xs text-muted-foreground">
                <p>{browseError}</p>
                <p className="mt-1">You can still enter a path manually below.</p>
              </div>
            ) : entries.length === 0 ? (
              <div className="flex h-full items-center justify-center text-xs text-muted-foreground">
                No subfolders inside this directory.
              </div>
            ) : (
              <ul className="space-y-0.5">
                {entries.map((entry) => {
                  const isSelected = selectedPath === entry.path;
                  return (
                    <li key={entry.path} className="flex items-center gap-1">
                      <button
                        type="button"
                        onClick={() => setSelectedPath(entry.path)}
                        onDoubleClick={() => void loadDir(entry.path)}
                        className={`flex min-w-0 flex-1 items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs transition-colors ${
                          isSelected
                            ? "bg-accent font-medium text-foreground"
                            : "hover:bg-accent/60"
                        }`}
                      >
                        {entry.type === "home" ? (
                          <Home className="size-3.5 shrink-0 text-brand" />
                        ) : entry.type === "drive" ? (
                          <HardDrive className="size-3.5 shrink-0 text-muted-foreground" />
                        ) : (
                          <Folder className="size-3.5 shrink-0 text-brand" />
                        )}
                        <span className="truncate font-mono">{entry.name}</span>
                      </button>
                      <Button
                        type="button"
                        size="icon-sm"
                        variant="ghost"
                        onClick={() => void loadDir(entry.path)}
                        aria-label={`Open ${entry.name}`}
                        className="size-7 shrink-0 text-muted-foreground"
                      >
                        <ChevronRight className="size-3.5" />
                      </Button>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>

          {/* Selected path & optional workspace name */}
          <div className="grid gap-2 sm:grid-cols-2">
            <div className={showNameField ? "space-y-1" : "space-y-1 sm:col-span-2"}>
              <Label htmlFor="selected-folder-path" className="text-xs">
                Selected Folder Path
              </Label>
              <Input
                id="selected-folder-path"
                value={selectedPath}
                onChange={(e) => setSelectedPath(e.target.value)}
                placeholder="E:\Projects\my-app"
                className="h-8 font-mono text-xs"
              />
            </div>
            {showNameField && (
              <div className="space-y-1">
                <Label htmlFor="workspace-label-input" className="text-xs">
                  Workspace Label (optional)
                </Label>
                <Input
                  id="workspace-label-input"
                  value={workspaceName}
                  onChange={(e) => setWorkspaceName(e.target.value)}
                  placeholder="My Project"
                  className="h-8 text-xs"
                />
              </div>
            )}
          </div>
        </div>

        <DialogFooter>
          <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button
            type="button"
            disabled={submitting || !(selectedPath.trim() || currentPath.trim())}
            onClick={() => void handleConfirm()}
            className="bg-brand text-brand-foreground hover:bg-brand/90"
          >
            {submitting ? <Loader2 className="size-3.5 animate-spin" /> : null}
            {confirmLabel}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
