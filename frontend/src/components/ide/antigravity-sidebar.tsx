"use client";

import Link from "next/link";
import { useState } from "react";
import {
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Clock,
  Folder,
  FolderOpen,
  FolderPlus,
  Plus,
  Search,
  Settings,
  SlidersHorizontal,
} from "lucide-react";

import { ThemeToggle } from "@/components/theme-toggle";
import type { AgentRunInfo, IdeWorkspace } from "@/lib/ide-types";
import { cn } from "@/lib/utils";

function formatRelativeShort(iso: string): string {
  const diffSec = Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 1000));
  if (diffSec < 120) return "now";
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)}m`;
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)}h`;
  return `${Math.floor(diffSec / 86400)}d`;
}

export function AntigravitySidebar({
  workspaces,
  activeWorkspaceId,
  runsByWorkspace,
  activeRunId,
  onSelectWorkspace,
  onSelectRun,
  onNewConversation,
  onAddProjectFolder,
  onOpenCommandPalette,
}: {
  workspaces: IdeWorkspace[];
  activeWorkspaceId: string | null;
  runsByWorkspace: Record<string, AgentRunInfo[]>;
  activeRunId: string | null;
  onSelectWorkspace: (wsId: string) => void;
  onSelectRun: (wsId: string, runId: string) => void;
  onNewConversation: () => void;
  onAddProjectFolder: () => void;
  onOpenCommandPalette: () => void;
}) {
  const [filterText, setFilterText] = useState("");
  const [showFilter, setShowFilter] = useState(false);

  return (
    <aside className="flex h-full w-[256px] shrink-0 flex-col border-r bg-sidebar/90 text-[13px] text-sidebar-foreground">
      {/* Top Sidebar Controls */}
      <div className="flex h-10 items-center justify-between px-3">
        <div className="flex items-center gap-1 text-muted-foreground">
          <button
            type="button"
            onClick={onOpenCommandPalette}
            className="rounded p-1 hover:bg-accent hover:text-foreground"
            aria-label="Search workspace or commands"
            title="Command Palette (Ctrl+K)"
          >
            <Search className="size-3.5" />
          </button>
          <span className="text-muted-foreground/40">|</span>
          <Link
            href="/runs"
            className="rounded p-1 hover:bg-accent hover:text-foreground"
            title="Back to Run History"
          >
            <ChevronLeft className="size-3.5" />
          </Link>
        </div>
        <button
          type="button"
          onClick={onAddProjectFolder}
          className="rounded p-1 text-muted-foreground hover:bg-accent hover:text-foreground"
          title="Add project folder"
          aria-label="Add project folder"
        >
          <FolderPlus className="size-3.5" />
        </button>
      </div>

      {/* Primary Menu */}
      <div className="space-y-0.5 px-2 pb-3">
        <button
          type="button"
          onClick={onNewConversation}
          className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-left text-[13px] font-medium transition-colors hover:bg-sidebar-accent"
        >
          <Plus className="size-4 text-foreground/80" />
          <span>New Conversation</span>
        </button>
        <Link
          href="/runs"
          className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-[13px] text-muted-foreground transition-colors hover:bg-sidebar-accent hover:text-foreground"
        >
          <Clock className="size-4" />
          <span>Automations</span>
        </Link>
        <Link
          href="/providers"
          className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-[13px] text-muted-foreground transition-colors hover:bg-sidebar-accent hover:text-foreground"
        >
          <SlidersHorizontal className="size-4" />
          <span>Customizations</span>
        </Link>
      </div>

      {/* Projects & Conversations Tree */}
      <div className="flex items-center justify-between px-4 pb-1.5 pt-1 text-xs font-medium text-muted-foreground">
        <span>Projects</span>
        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={() => setShowFilter((v) => !v)}
            className="rounded p-0.5 hover:bg-sidebar-accent hover:text-foreground"
            title="Filter projects"
          >
            <ChevronDown className={cn("size-3.5 transition-transform", showFilter && "rotate-180")} />
          </button>
          <button
            type="button"
            onClick={onAddProjectFolder}
            className="rounded p-0.5 hover:bg-sidebar-accent hover:text-foreground"
            title="Open new project"
          >
            <FolderPlus className="size-3.5" />
          </button>
        </div>
      </div>

      {showFilter && (
        <div className="px-3 pb-2">
          <input
            value={filterText}
            onChange={(e) => setFilterText(e.target.value)}
            placeholder="Filter projects..."
            className="h-7 w-full rounded-md border bg-background px-2 text-xs outline-none focus:ring-1 focus:ring-brand/40"
          />
        </div>
      )}

      <div className="flex-1 space-y-2 overflow-y-auto px-2 py-1">
        {workspaces.length === 0 ? (
          <div className="px-2.5 py-3 text-xs text-muted-foreground">
            No project folders added yet. Click <span className="font-medium text-foreground">+</span> to add a workspace.
          </div>
        ) : (
          workspaces
            .filter((ws) => !filterText.trim() || ws.name.toLowerCase().includes(filterText.toLowerCase()))
            .map((ws) => {
              const isSelectedWs = ws.id === activeWorkspaceId;
              const wsRuns = runsByWorkspace[ws.id] ?? [];
              return (
                <div key={ws.id} className="space-y-0.5">
                  <button
                    type="button"
                    onClick={() => onSelectWorkspace(ws.id)}
                    className={cn(
                      "flex w-full items-center gap-2 rounded-lg px-2 py-1 text-left text-xs font-medium transition-colors hover:bg-sidebar-accent",
                      isSelectedWs ? "text-foreground" : "text-muted-foreground",
                    )}
                  >
                    {isSelectedWs ? (
                      <FolderOpen className="size-3.5 shrink-0 text-foreground/80" />
                    ) : (
                      <Folder className="size-3.5 shrink-0 text-muted-foreground" />
                    )}
                    <span className="min-w-0 flex-1 truncate">{ws.name}</span>
                    <span
                      className={cn(
                        "size-1.5 shrink-0 rounded-full",
                        ws.agent_status === "online" ? "bg-emerald-500" : "bg-stone-400",
                      )}
                      title={`Agent ${ws.agent_status}`}
                    />
                  </button>

                  {wsRuns.slice(0, 6).map((run) => {
                    const isRunActive = isSelectedWs && run.id === activeRunId;
                    const running = ["queued", "planning", "running", "waiting_approval"].includes(run.status);
                    return (
                      <button
                        key={run.id}
                        type="button"
                        onClick={() => onSelectRun(ws.id, run.id)}
                        className={cn(
                          "ml-3 flex w-[calc(100%-0.75rem)] items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs transition-colors",
                          isRunActive
                            ? "bg-sidebar-accent font-medium text-foreground shadow-2xs"
                            : "text-muted-foreground hover:bg-sidebar-accent/60 hover:text-foreground",
                        )}
                      >
                        <span className="min-w-0 flex-1 truncate">{run.prompt}</span>
                        <span className="flex shrink-0 items-center gap-1.5 text-[11px] tabular-nums opacity-75">
                          {running ? (
                            <span className="size-1.5 animate-pulse rounded-full bg-blue-500" />
                          ) : isRunActive ? (
                            <span>{formatRelativeShort(run.created_at)}</span>
                          ) : run.status === "completed" ? (
                            <span className="size-1.5 rounded-full bg-blue-500/80" />
                          ) : (
                            <ChevronRight className="size-3 opacity-40" />
                          )}
                        </span>
                      </button>
                    );
                  })}
                </div>
              );
            })
        )}
      </div>

      {/* Bottom Settings & Theme */}
      <div className="flex items-center justify-between border-t px-3 py-2">
        <Link
          href="/settings"
          className="flex items-center gap-2 rounded-lg px-2 py-1 text-xs text-muted-foreground transition-colors hover:bg-sidebar-accent hover:text-foreground"
        >
          <Settings className="size-4" />
          <span>Settings</span>
        </Link>
        <ThemeToggle tooltipSide="top" />
      </div>
    </aside>
  );
}
