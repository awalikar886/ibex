"use client";

import { useState } from "react";
import { FileCode2, Folder, RefreshCw, Search } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Panel, PanelHeader } from "@/components/ide/studio-ui";
import type { FileEntry } from "@/lib/ide-types";
import { cn } from "@/lib/utils";

interface SearchMatch {
  path: string;
  line: number;
  text: string;
}

export function FileExplorer({
  workspaceId,
  entries,
  selectedPath,
  gitFiles,
  loading,
  onSelectFile,
  onRefresh,
}: {
  workspaceId: string | null;
  entries: FileEntry[];
  selectedPath: string | null;
  gitFiles: Record<string, string>;
  loading: boolean;
  onSelectFile: (path: string) => void;
  onRefresh: () => void;
}) {
  const [query, setQuery] = useState("");
  const [searching, setSearching] = useState(false);
  const [matches, setMatches] = useState<SearchMatch[] | null>(null);

  const runSearch = async () => {
    if (!workspaceId || !query.trim()) {
      setMatches(null);
      return;
    }
    setSearching(true);
    try {
      const res = await fetch(`/api/ide/workspaces/${workspaceId}/search`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query: query.trim(), max_results: 80 }),
      });
      if (res.ok) {
        const data = (await res.json()) as { matches?: SearchMatch[] };
        setMatches(data.matches ?? []);
      }
    } finally {
      setSearching(false);
    }
  };

  return (
    <Panel className="flex h-full min-h-0 flex-col rounded-none border-0 shadow-none ring-0">
      <PanelHeader title="Explorer" meta={entries.length > 0 ? `${entries.length}` : undefined}>
        <Button
          size="icon-sm"
          variant="ghost"
          onClick={onRefresh}
          disabled={!workspaceId || loading}
          aria-label="Refresh files"
        >
          <RefreshCw className={cn("size-3.5", loading && "animate-spin")} />
        </Button>
      </PanelHeader>

      <div className="border-y px-3 py-2">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void runSearch();
          }}
          className="relative flex items-center gap-1"
        >
          <Search className="pointer-events-none absolute left-2.5 size-3.5 text-muted-foreground" />
          <Input
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              if (!e.target.value.trim()) setMatches(null);
            }}
            placeholder="Search code..."
            className="h-7 pl-7 pr-2 text-xs"
            disabled={!workspaceId}
          />
          {searching && <RefreshCw className="size-3 animate-spin text-muted-foreground" />}
        </form>
      </div>

      <div className="flex-1 overflow-y-auto p-1.5 text-xs">
        {!workspaceId ? (
          <p className="p-3 text-muted-foreground">Select or add a local project folder.</p>
        ) : matches !== null ? (
          matches.length === 0 ? (
            <p className="p-3 text-muted-foreground">No matches for &ldquo;{query}&rdquo;.</p>
          ) : (
            <ul className="space-y-0.5">
              {matches.map((m, idx) => (
                <li key={`${m.path}:${m.line}:${idx}`}>
                  <button
                    type="button"
                    onClick={() => onSelectFile(m.path)}
                    className="w-full rounded-md px-2 py-1.5 text-left hover:bg-accent"
                  >
                    <div className="flex items-center justify-between gap-2 font-mono text-[11px] font-medium">
                      <span className="truncate">{m.path}</span>
                      <span className="shrink-0 text-muted-foreground">:{m.line}</span>
                    </div>
                    <p className="truncate font-mono text-[11px] text-muted-foreground">{m.text}</p>
                  </button>
                </li>
              ))}
            </ul>
          )
        ) : entries.length === 0 ? (
          <p className="p-3 text-muted-foreground">No files loaded yet. Ensure Local Agent is online.</p>
        ) : (
          <ul className="space-y-0.5">
            {entries.map((entry) => {
              const status = gitFiles[entry.path];
              const isSelected = entry.path === selectedPath;
              return (
                <li key={entry.path}>
                  <button
                    type="button"
                    disabled={entry.type === "dir"}
                    onClick={() => entry.type === "file" && onSelectFile(entry.path)}
                    style={{ paddingLeft: `${Math.max(0, entry.depth - 1) * 12 + 8}px` }}
                    className={cn(
                      "flex w-full items-center gap-1.5 rounded-md py-1 pr-2 text-left transition-colors",
                      entry.type === "dir"
                        ? "cursor-default font-medium text-muted-foreground"
                        : "hover:bg-accent",
                      isSelected && "bg-accent font-medium text-foreground",
                    )}
                  >
                    {entry.type === "dir" ? (
                      <Folder className="size-3.5 shrink-0 text-muted-foreground" />
                    ) : (
                      <FileCode2 className="size-3.5 shrink-0 text-muted-foreground" />
                    )}
                    <span className="min-w-0 flex-1 truncate font-mono text-[11px]">
                      {entry.name}
                    </span>
                    {status && (
                      <Badge variant="outline" className="h-4 px-1 font-mono text-[9px]">
                        {status.trim() || "M"}
                      </Badge>
                    )}
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </Panel>
  );
}
