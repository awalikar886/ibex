"use client";

import { useMemo, useState } from "react";
import {
  ArrowUp,
  ChevronRight,
  FileDiff,
  Loader2,
  Lock,
  Pause,
  Play,
  Plus,
  RotateCcw,
  Square,
} from "lucide-react";

import { ModelSelector } from "@/components/ide/model-selector";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import type { AgentRunInfo, FileEntry, FreeModelInfo } from "@/lib/ide-types";

const SLASH_ACTIONS = [
  { cmd: "/analyze", hint: "Analyze workspace architecture and find issues" },
  { cmd: "/fix", hint: "Diagnose failing tests or bugs and patch cleanly" },
  { cmd: "/test", hint: "Run project tests and verify edge cases" },
  { cmd: "/review", hint: "Review staged/git changes for bugs and security" },
];

export function AntigravityComposer({
  workspaceId,
  entries,
  models,
  routingMode,
  selectedModelId,
  approvalPolicy = "default",
  activeRun,
  submitting,
  changedFilesCount,
  diffAdditions,
  diffDeletions,
  onChangeRouting,
  onChangeApprovalPolicy,
  onSubmitPrompt,
  onSendFollowup,
  onPause,
  onResume,
  onStop,
  onResumeCheckpoint,
  onOpenReview,
  onAddFolder,
}: {
  workspaceId: string | null;
  entries: FileEntry[];
  models: FreeModelInfo[];
  routingMode: "auto" | "manual";
  selectedModelId: string | null;
  approvalPolicy?: "default" | "confirm_all";
  activeRun: AgentRunInfo | null;
  submitting: boolean;
  changedFilesCount: number;
  diffAdditions: number;
  diffDeletions: number;
  onChangeRouting: (mode: "auto" | "manual", modelId: string | null) => void;
  onChangeApprovalPolicy?: (policy: "default" | "confirm_all") => void;
  onSubmitPrompt: (prompt: string) => void;
  onSendFollowup: (message: string) => void;
  onPause: () => void;
  onResume: () => void;
  onStop: () => void;
  onResumeCheckpoint: () => void;
  onOpenReview: () => void;
  onAddFolder: () => void;
}) {
  const [prompt, setPrompt] = useState("");
  const [localPolicy, setLocalPolicy] = useState<"default" | "confirm_all">(approvalPolicy);
  const effectivePolicy = onChangeApprovalPolicy ? approvalPolicy : localPolicy;
  const togglePolicy = () => {
    const next = effectivePolicy === "default" ? "confirm_all" : "default";
    if (onChangeApprovalPolicy) {
      onChangeApprovalPolicy(next);
    } else {
      setLocalPolicy(next);
    }
  };

  const isRunning = Boolean(
    activeRun && ["queued", "planning", "running", "waiting_approval"].includes(activeRun.status),
  );
  const isPaused = activeRun?.status === "paused";
  const canResumeCheckpoint = Boolean(
    activeRun &&
      ["failed", "stopped", "paused"].includes(activeRun.status) &&
      (activeRun.checkpoint_version ?? 0) > 0,
  );

  // `@` mention & `/` action suggestion detection
  const mentionQuery = useMemo(() => {
    const m = prompt.match(/@([^\s@]*)$/);
    return m ? m[1].toLowerCase() : null;
  }, [prompt]);

  const mentionFiles = useMemo(() => {
    if (mentionQuery === null) return [];
    return entries
      .filter((e) => e.type === "file" && e.path.toLowerCase().includes(mentionQuery))
      .slice(0, 6);
  }, [entries, mentionQuery]);

  const slashMenuOpen = prompt.startsWith("/") && !prompt.includes(" ");

  const handleSubmit = () => {
    const trimmed = prompt.trim();
    if (!trimmed || !workspaceId || submitting) return;
    setPrompt("");
    if (isRunning || isPaused) {
      onSendFollowup(trimmed);
      return;
    }
    onSubmitPrompt(trimmed);
  };

  return (
    <div className="mx-auto w-full max-w-3xl space-y-2 px-4 pb-4 pt-2">
      {/* Changed Files Summary + Review Bar (matches Antigravity) */}
      {changedFilesCount > 0 && (
        <div className="flex items-center justify-between rounded-xl border bg-background px-3 py-1.5 text-xs shadow-2xs">
          <button
            type="button"
            onClick={onOpenReview}
            className="flex items-center gap-2 text-muted-foreground hover:text-foreground"
          >
            <span>
              {changedFilesCount} file{changedFilesCount === 1 ? "" : "s"} changed
            </span>
            <span className="font-mono text-[11px] text-emerald-600">+{diffAdditions}</span>
            <span className="font-mono text-[11px] text-rose-600">-{diffDeletions}</span>
            <ChevronRight className="size-3.5" />
          </button>
          <Button size="sm" variant="outline" onClick={onOpenReview} className="h-6 gap-1 px-2.5 text-[11px]">
            <FileDiff className="size-3" />
            Review
          </Button>
        </div>
      )}

      {/* Live Execution / Checkpoint Controls Strip */}
      {activeRun && (
        <div className="flex flex-wrap items-center justify-between gap-2 px-1 text-xs text-muted-foreground">
          <div className="flex items-center gap-2">
            {isRunning && <span className="size-1.5 animate-pulse rounded-full bg-blue-500" />}
            <span>
              {isRunning
                ? `${activeRun.state_machine_state || activeRun.status} running`
                : `Status: ${activeRun.state_machine_state || activeRun.status}`}
            </span>
            {activeRun.checkpoint_version ? (
              <span className="rounded bg-muted px-1.5 py-0.5 font-mono text-[10px]">
                cp v{activeRun.checkpoint_version}
              </span>
            ) : null}
          </div>
          <div className="flex items-center gap-1">
            {canResumeCheckpoint && (
              <Button size="sm" variant="outline" onClick={onResumeCheckpoint} className="h-6 gap-1 px-2 text-[11px]">
                <RotateCcw className="size-3" />
                Resume Checkpoint
              </Button>
            )}
            {(isRunning || isPaused) && (
              <>
                {isPaused ? (
                  <Button size="sm" variant="outline" onClick={onResume} className="h-6 gap-1 px-2 text-[11px]">
                    <Play className="size-3" />
                    Resume
                  </Button>
                ) : (
                  <Button size="sm" variant="outline" onClick={onPause} className="h-6 gap-1 px-2 text-[11px]">
                    <Pause className="size-3" />
                    Pause
                  </Button>
                )}
                <Button size="sm" variant="outline" onClick={onStop} className="h-6 gap-1 px-2 text-[11px] text-destructive">
                  <Square className="size-3" />
                  Stop
                </Button>
              </>
            )}
          </div>
        </div>
      )}

      {/* Popover suggestions for @file and /action */}
      {mentionFiles.length > 0 && (
        <div className="rounded-xl border bg-popover p-1 text-xs shadow-md">
          {mentionFiles.map((f) => (
            <button
              key={f.path}
              type="button"
              onClick={() => setPrompt((cur) => cur.replace(/@([^\s@]*)$/, `@${f.path} `))}
              className="flex w-full items-center justify-between rounded-lg px-2.5 py-1.5 text-left hover:bg-accent"
            >
              <span className="font-mono text-[11px]">{f.path}</span>
              <span className="text-[10px] text-muted-foreground">mention file</span>
            </button>
          ))}
        </div>
      )}

      {slashMenuOpen && (
        <div className="rounded-xl border bg-popover p-1 text-xs shadow-md">
          {SLASH_ACTIONS.map((act) => (
            <button
              key={act.cmd}
              type="button"
              onClick={() => setPrompt(`${act.cmd} ${act.hint}`)}
              className="flex w-full items-center justify-between rounded-lg px-2.5 py-1.5 text-left hover:bg-accent"
            >
              <span className="font-mono font-medium">{act.cmd}</span>
              <span className="text-[11px] text-muted-foreground">{act.hint}</span>
            </button>
          ))}
        </div>
      )}

      {/* Rounded Floating Antigravity Composer */}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          handleSubmit();
        }}
        className="rounded-2xl border bg-background p-2.5 shadow-sm transition-shadow focus-within:ring-1 focus-within:ring-foreground/20"
      >
        <Textarea
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          onKeyDown={(e) => {
            if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
              e.preventDefault();
              handleSubmit();
            }
          }}
          placeholder="Ask anything, @ to mention, / for actions"
          disabled={!workspaceId || submitting}
          rows={2}
          className="min-h-[52px] resize-none border-0 bg-transparent px-1.5 py-1 text-sm shadow-none focus-visible:ring-0"
        />

        <div className="mt-1 flex flex-wrap items-center justify-between gap-2 pt-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <Button
              type="button"
              size="icon-sm"
              variant="ghost"
              onClick={onAddFolder}
              title="Add or switch workspace folder"
              className="size-7 rounded-full"
            >
              <Plus className="size-4" />
            </Button>
            <ModelSelector
              models={models}
              routingMode={routingMode}
              selectedModelId={selectedModelId}
              activeModelId={activeRun?.active_model_id}
              onChange={onChangeRouting}
            />
          </div>

          <div className="flex items-center gap-1.5">
            <Button
              type="button"
              size="sm"
              variant="ghost"
              onClick={togglePolicy}
              title="Toggle whether every mutating tool requires explicit approval"
              className="h-7 gap-1 rounded-full px-2.5 text-xs text-muted-foreground hover:text-foreground"
            >
              <Lock className="size-3" />
              {effectivePolicy === "confirm_all" ? "Confirm All" : "Default"}
            </Button>
            <Button
              type="submit"
              size="icon-sm"
              disabled={!workspaceId || submitting || !prompt.trim()}
              aria-label="Send prompt to Hermes"
              className="size-8 rounded-full bg-foreground text-background hover:bg-foreground/90"
            >
              {submitting ? <Loader2 className="size-4 animate-spin" /> : <ArrowUp className="size-4" />}
            </Button>
          </div>
        </div>
      </form>
    </div>
  );
}
