"use client";

import { Save, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";

export interface OpenEditorTab {
  path: string;
  content: string;
  savedContent: string;
}

export function CodeEditor({
  tabs,
  activePath,
  saving,
  onSelectTab,
  onCloseTab,
  onChangeContent,
  onSave,
}: {
  tabs: OpenEditorTab[];
  activePath: string | null;
  saving: boolean;
  onSelectTab: (path: string) => void;
  onCloseTab: (path: string) => void;
  onChangeContent: (path: string, value: string) => void;
  onSave: (path: string) => void;
}) {
  const activeTab = tabs.find((t) => t.path === activePath) ?? null;
  const dirty = activeTab ? activeTab.content !== activeTab.savedContent : false;
  const lineCount = activeTab ? activeTab.content.split("\n").length : 0;

  return (
    <div className="flex h-full flex-col">
      {tabs.length > 0 && (
        <div className="flex items-center gap-1 overflow-x-auto border-b px-2 py-1.5">
          {tabs.map((tab) => {
            const isTabDirty = tab.content !== tab.savedContent;
            const active = tab.path === activePath;
            const name = tab.path.split("/").pop() || tab.path;
            return (
              <div
                key={tab.path}
                className={cn(
                  "flex items-center gap-1 rounded-md px-2 py-1 text-xs transition-colors",
                  active ? "bg-accent font-medium text-foreground" : "text-muted-foreground hover:bg-muted/60",
                )}
              >
                <button
                  type="button"
                  onClick={() => onSelectTab(tab.path)}
                  className="max-w-[160px] truncate font-mono text-[11px]"
                  title={tab.path}
                >
                  {name}
                  {isTabDirty ? " *" : ""}
                </button>
                <button
                  type="button"
                  onClick={() => onCloseTab(tab.path)}
                  aria-label={`Close ${name}`}
                  className="rounded p-0.5 hover:bg-background"
                >
                  <X className="size-3" />
                </button>
              </div>
            );
          })}

          {activeTab && (
            <Button
              size="sm"
              variant={dirty ? "default" : "ghost"}
              disabled={!dirty || saving}
              onClick={() => onSave(activeTab.path)}
              className="ml-auto h-7 gap-1 px-2 text-xs"
            >
              <Save className="size-3" />
              {saving ? "Saving..." : "Save"}
            </Button>
          )}
        </div>
      )}

      {!activeTab ? (
        <div className="flex flex-1 flex-col items-center justify-center gap-3 p-8 text-center">
          <div className="rounded-2xl border bg-muted/20 px-6 py-5 shadow-xs">
            <p className="text-sm font-medium text-foreground">Fox AI IDE Workspace</p>
            <p className="mt-1 text-xs text-muted-foreground">
              Select a file in Explorer or ask Hermes Agent to plan, edit, and verify changes.
            </p>
            <div className="mt-3 flex flex-wrap justify-center gap-3 text-[11px] text-muted-foreground">
              <span><kbd className="rounded border bg-background px-1.5 py-0.5 font-mono text-[10px]">Ctrl+K</kbd> Command Palette</span>
              <span><kbd className="rounded border bg-background px-1.5 py-0.5 font-mono text-[10px]">Ctrl+S</kbd> Save File</span>
              <span><kbd className="rounded border bg-background px-1.5 py-0.5 font-mono text-[10px]">Ctrl+Enter</kbd> Run Hermes</span>
            </div>
          </div>
        </div>
      ) : (
        <div className="flex flex-1 overflow-hidden">
          <div className="hidden select-none border-r bg-muted/30 px-2.5 py-3 text-right font-mono text-[11px] leading-[1.45rem] text-muted-foreground sm:block">
            {Array.from({ length: Math.min(lineCount, 400) }, (_, i) => (
              <div key={i + 1}>{i + 1}</div>
            ))}
          </div>
          <Textarea
            value={activeTab.content}
            onChange={(e) => onChangeContent(activeTab.path, e.target.value)}
            onKeyDown={(e) => {
              if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") {
                e.preventDefault();
                if (dirty) onSave(activeTab.path);
              }
            }}
            spellCheck={false}
            aria-label={`Code editor for ${activeTab.path}`}
            className="h-full min-h-[340px] flex-1 resize-none rounded-none border-0 bg-transparent p-3 font-mono text-xs leading-[1.45rem] focus-visible:ring-0"
          />
        </div>
      )}
    </div>
  );
}
