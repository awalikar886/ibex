"use client";

import { useState } from "react";
import {
  AlertTriangle,
  ArrowUp,
  Bot,
  Check,
  CheckCircle2,
  Clock,
  History,
  ListChecks,
  Loader2,
  Pause,
  Play,
  RotateCcw,
  ShieldAlert,
  Square,
  Wrench,
  X,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { Panel, PanelHeader } from "@/components/ide/studio-ui";
import type {
  AgentRunInfo,
  ApprovalItem,
  PlanStepItem,
  RunMessageItem,
  ToolActivityItem,
} from "@/lib/ide-types";
import { cn } from "@/lib/utils";

export function HermesPanel({
  workspaceId,
  activeRun,
  runs,
  messages,
  plan,
  tools,
  approvals,
  submitting,
  onStartRun,
  onSelectRun,
  onPause,
  onResume,
  onStop,
  onResumeCheckpoint,
  onSendFollowup,
  onDecideApproval,
}: {
  workspaceId: string | null;
  activeRun: AgentRunInfo | null;
  runs: AgentRunInfo[];
  messages: RunMessageItem[];
  plan: PlanStepItem[];
  tools: ToolActivityItem[];
  approvals: ApprovalItem[];
  submitting: boolean;
  onStartRun: (prompt: string) => void;
  onSelectRun: (runId: string) => void;
  onPause: () => void;
  onResume: () => void;
  onStop: () => void;
  onResumeCheckpoint?: () => void;
  onSendFollowup?: (message: string) => void;
  onDecideApproval: (approvalId: string, decision: "approved" | "rejected") => void;
}) {
  const [prompt, setPrompt] = useState("");
  const pendingApprovals = approvals.filter((a) => a.status === "pending");
  const isRunning = Boolean(
    activeRun && ["queued", "planning", "running", "waiting_approval"].includes(activeRun.status),
  );
  const isPaused = activeRun?.status === "paused";
  const canResumeCheckpoint = Boolean(
    activeRun &&
      onResumeCheckpoint &&
      ["failed", "stopped", "paused"].includes(activeRun.status) &&
      (activeRun.checkpoint_version ?? 0) > 0,
  );
  const activeStep = plan.find((s) => s.status === "in_progress") ?? null;
  const activeTool = [...tools].reverse().find((t) => t.status === "running") ?? tools[tools.length - 1] ?? null;

  const handleSubmit = () => {
    const trimmed = prompt.trim();
    if (!trimmed || !workspaceId || submitting) return;
    setPrompt("");
    if ((isRunning || isPaused) && onSendFollowup) {
      onSendFollowup(trimmed);
      return;
    }
    onStartRun(trimmed);
  };

  return (
    <Panel className="flex h-full min-h-0 flex-col rounded-none border-0 shadow-none ring-0">
      <PanelHeader
        title={
          <span className="inline-flex items-center gap-1.5">
            <Bot className="size-4 text-brand" />
            Hermes Agent
          </span>
        }
        meta={
          activeRun
            ? `${activeRun.state_machine_state || activeRun.status.replace("_", " ")}${
                activeRun.checkpoint_version ? ` · cp v${activeRun.checkpoint_version}` : ""
              }`
            : "idle"
        }
      >
        {activeRun && (isRunning || isPaused || canResumeCheckpoint) && (
          <div className="flex items-center gap-1">
            {canResumeCheckpoint && (
              <Button
                size="sm"
                variant="outline"
                onClick={onResumeCheckpoint}
                className="h-7 gap-1 px-2 text-[11px]"
                aria-label="Resume checkpoint"
              >
                <RotateCcw className="size-3" />
                Resume Checkpoint
              </Button>
            )}
            {(isRunning || isPaused) && (
              <>
                {isPaused ? (
                  <Button size="icon-sm" variant="outline" onClick={onResume} aria-label="Resume run">
                    <Play className="size-3.5" />
                  </Button>
                ) : (
                  <Button size="icon-sm" variant="outline" onClick={onPause} aria-label="Pause run">
                    <Pause className="size-3.5" />
                  </Button>
                )}
                <Button
                  size="icon-sm"
                  variant="outline"
                  onClick={onStop}
                  aria-label="Stop run"
                  className="text-destructive hover:text-destructive"
                >
                  <Square className="size-3.5" />
                </Button>
              </>
            )}
          </div>
        )}
      </PanelHeader>

      <Tabs defaultValue="chat" className="flex min-h-0 flex-1 flex-col border-t">
        <TabsList className="mx-3 mt-2 grid grid-cols-4">
          <TabsTrigger value="chat" className="text-xs">
            Chat
            {pendingApprovals.length > 0 && (
              <span className="ml-1 rounded-full bg-amber-500 px-1.5 text-[10px] text-white">
                {pendingApprovals.length}
              </span>
            )}
          </TabsTrigger>
          <TabsTrigger value="plan" className="gap-1 text-xs">
            <ListChecks className="size-3" />
            Plan
          </TabsTrigger>
          <TabsTrigger value="tools" className="gap-1 text-xs">
            <Wrench className="size-3" />
            Tools
          </TabsTrigger>
          <TabsTrigger value="history" className="gap-1 text-xs">
            <History className="size-3" />
            History
          </TabsTrigger>
        </TabsList>

        <TabsContent value="chat" className="mt-0 flex min-h-0 flex-1 flex-col">
          <div className="flex-1 space-y-3 overflow-y-auto p-3 text-xs">
            {pendingApprovals.map((app) => (
              <div
                key={app.id}
                className="space-y-2 rounded-xl border border-amber-500/40 bg-amber-500/10 p-3"
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="flex items-center gap-1.5 font-semibold text-amber-800 dark:text-amber-300">
                    <ShieldAlert className="size-4 shrink-0" />
                    <span>{app.title}</span>
                  </div>
                  <Badge variant="outline" className="text-[10px] uppercase">
                    {app.risk_level}
                  </Badge>
                </div>
                <p className="text-muted-foreground">{app.description}</p>
                <pre className="max-h-28 overflow-auto rounded-md bg-background/80 p-2 font-mono text-[11px]">
                  {JSON.stringify(app.payload_json, null, 2)}
                </pre>
                <div className="flex items-center gap-2 pt-1">
                  <Button
                    size="sm"
                    onClick={() => onDecideApproval(app.id, "approved")}
                    className="h-7 gap-1 bg-emerald-600 text-xs text-white hover:bg-emerald-700"
                  >
                    <Check className="size-3" />
                    Approve
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => onDecideApproval(app.id, "rejected")}
                    className="h-7 gap-1 text-xs text-destructive"
                  >
                    <X className="size-3" />
                    Reject
                  </Button>
                </div>
              </div>
            ))}

            {messages.length === 0 ? (
              <div className="rounded-xl border border-dashed p-4 text-muted-foreground">
                <p className="font-medium text-foreground">Ask Hermes to inspect, build, fix, or test.</p>
                <p className="mt-1">
                  Example: &ldquo;Analyze my project, improve the frontend, fix bugs, and test everything.&rdquo;
                </p>
              </div>
            ) : (
              messages.map((msg) => (
                <div
                  key={msg.id}
                  className={cn(
                    "rounded-xl p-3",
                    msg.role === "user"
                      ? "ml-6 bg-foreground text-background"
                      : "mr-3 border bg-muted/40",
                  )}
                >
                  <div className="mb-1 flex items-center justify-between gap-2 text-[10px] opacity-70">
                    <span className="font-semibold uppercase">{msg.role}</span>
                    {msg.model_used && <span className="font-mono">{msg.model_used}</span>}
                  </div>
                  <p className="whitespace-pre-wrap leading-relaxed">{msg.content}</p>
                </div>
              ))
            )}

            {activeRun?.summary && (
              <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-3 text-emerald-900 dark:text-emerald-200">
                <p className="mb-1 text-[10px] font-semibold uppercase tracking-wider">Final Report</p>
                <p className="whitespace-pre-wrap leading-relaxed">{activeRun.summary}</p>
              </div>
            )}

            {activeRun?.error_message && (
              <div className="flex items-start gap-2 rounded-xl border border-destructive/40 bg-destructive/10 p-3 text-destructive">
                <AlertTriangle className="mt-0.5 size-4 shrink-0" />
                <span>{activeRun.error_message}</span>
              </div>
            )}
          </div>

          {isRunning && (
            <div className="mx-3 mb-2 flex items-center gap-2 rounded-lg border bg-muted/40 px-2.5 py-1.5 text-[11px] text-muted-foreground">
              <Loader2 className="size-3.5 shrink-0 animate-spin text-brand" />
              <span className="min-w-0 flex-1 truncate">
                {activeStep
                  ? `Step: ${activeStep.title}`
                  : activeRun?.status === "planning"
                    ? "Analyzing project and planning…"
                    : "Hermes is working…"}
                {activeTool ? ` · ${activeTool.tool_name} (${activeTool.status})` : ""}
              </span>
            </div>
          )}

          <form
            onSubmit={(e) => {
              e.preventDefault();
              handleSubmit();
            }}
            className="border-t p-3"
          >
            <div className="flex flex-col gap-2 rounded-xl border bg-background p-2 focus-within:ring-2 focus-within:ring-ring/30">
              <Textarea
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
                onKeyDown={(e) => {
                  if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
                    e.preventDefault();
                    handleSubmit();
                  }
                }}
                placeholder={
                  workspaceId
                    ? "Ask Hermes to analyze, plan, edit, and test... (Ctrl+Enter)"
                    : "Select a project folder first..."
                }
                disabled={!workspaceId || submitting}
                rows={3}
                className="min-h-[64px] resize-none border-0 bg-transparent p-1 text-xs focus-visible:ring-0"
              />
              <div className="flex items-center justify-between gap-2">
                <span className="text-[11px] text-muted-foreground">
                  Free-only model routing active
                </span>
                <Button
                  type="submit"
                  size="sm"
                  disabled={!workspaceId || submitting || !prompt.trim()}
                  className="h-7 gap-1 rounded-full bg-brand px-3 text-xs text-brand-foreground hover:bg-brand/90"
                >
                  {submitting ? <Loader2 className="size-3 animate-spin" /> : <ArrowUp className="size-3" />}
                  Run Hermes
                </Button>
              </div>
            </div>
          </form>
        </TabsContent>

        <TabsContent value="plan" className="mt-0 flex-1 overflow-y-auto p-3 text-xs">
          {plan.length === 0 ? (
            <p className="text-muted-foreground">No execution plan generated for the current run yet.</p>
          ) : (
            <ol className="space-y-2">
              {plan.map((step, i) => (
                <li key={step.id} className="rounded-xl border bg-muted/20 p-3">
                  <div className="flex items-start justify-between gap-2">
                    <div className="flex items-center gap-2 font-medium">
                      {step.status === "done" ? (
                        <CheckCircle2 className="size-4 shrink-0 text-emerald-600" />
                      ) : step.status === "in_progress" ? (
                        <Loader2 className="size-4 shrink-0 animate-spin text-brand" />
                      ) : step.status === "failed" ? (
                        <AlertTriangle className="size-4 shrink-0 text-destructive" />
                      ) : (
                        <Clock className="size-4 shrink-0 text-muted-foreground" />
                      )}
                      <span>
                        {i + 1}. {step.title}
                      </span>
                    </div>
                    <div className="flex items-center gap-1">
                      {step.agent_role && (
                        <Badge variant="secondary" className="text-[10px]">
                          {step.agent_role}
                        </Badge>
                      )}
                      <Badge variant="outline" className="text-[10px]">
                        {step.capability}
                      </Badge>
                    </div>
                  </div>
                  <p className="mt-1 pl-6 text-muted-foreground">{step.description}</p>
                  {step.depends_on && step.depends_on.length > 0 && (
                    <p className="mt-1 pl-6 font-mono text-[10px] text-muted-foreground">
                      depends_on: {step.depends_on.join(", ")}
                    </p>
                  )}
                </li>
              ))}
            </ol>
          )}
        </TabsContent>

        <TabsContent value="tools" className="mt-0 flex-1 overflow-y-auto p-3 text-xs">
          {tools.length === 0 ? (
            <p className="text-muted-foreground">Live tool executions will appear here.</p>
          ) : (
            <ul className="space-y-2">
              {tools.map((tool) => (
                <li key={tool.id} className="rounded-lg border bg-muted/20 p-2.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono font-semibold">{tool.tool_name}</span>
                    <div className="flex items-center gap-1.5">
                      {typeof tool.duration_ms === "number" && (
                        <span className="text-[10px] text-muted-foreground tabular-nums">
                          {tool.duration_ms}ms
                        </span>
                      )}
                      <Badge
                        variant={tool.status === "completed" ? "secondary" : "outline"}
                        className="text-[10px]"
                      >
                        {tool.status}
                      </Badge>
                    </div>
                  </div>
                  {tool.arguments_json && (
                    <pre className="mt-1.5 max-h-20 overflow-auto rounded bg-background p-1.5 font-mono text-[10px] text-muted-foreground">
                      {JSON.stringify(tool.arguments_json)}
                    </pre>
                  )}
                  {tool.error_message && (
                    <p className="mt-1 text-[11px] text-destructive">{tool.error_message}</p>
                  )}
                </li>
              ))}
            </ul>
          )}
        </TabsContent>

        <TabsContent value="history" className="mt-0 flex-1 overflow-y-auto p-3 text-xs">
          {runs.length === 0 ? (
            <p className="text-muted-foreground">No execution history for this workspace yet.</p>
          ) : (
            <ul className="space-y-2">
              {runs.map((run) => (
                <li key={run.id}>
                  <button
                    type="button"
                    onClick={() => onSelectRun(run.id)}
                    className={cn(
                      "w-full rounded-xl border p-3 text-left transition-colors hover:bg-accent",
                      activeRun?.id === run.id && "border-foreground bg-accent",
                    )}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <Badge variant="outline" className="text-[10px]">
                        {run.status}
                      </Badge>
                      <span className="text-[10px] text-muted-foreground">
                        {new Date(run.created_at).toLocaleString()}
                      </span>
                    </div>
                    <p className="mt-1.5 line-clamp-2 font-medium">{run.prompt}</p>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </TabsContent>
      </Tabs>
    </Panel>
  );
}
