"use client";

import { useCallback, useEffect, useState } from "react";
import { AlertTriangle, Copy, RefreshCw, Share2 } from "lucide-react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type {
  ArchitectureInfo,
  CollaborationHistoryInfo,
  CollaborationWorkflowInfo,
  EngineeringOverviewInfo,
  OnboardingOverviewInfo,
  PaperAnalysisInfo,
  ReasoningSessionInfo,
  ResearchTaskInfo,
} from "@/lib/ide-types";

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
  const [engineering, setEngineering] = useState<EngineeringOverviewInfo | null>(null);
  const [workflows, setWorkflows] = useState<CollaborationWorkflowInfo[]>([]);
  const [collabHistory, setCollabHistory] = useState<CollaborationHistoryInfo | null>(null);
  const [researchTasks, setResearchTasks] = useState<ResearchTaskInfo[]>([]);
  const [reasoningSessions, setReasoningSessions] = useState<ReasoningSessionInfo[]>([]);
  const [reasoningPrompt, setReasoningPrompt] = useState("");
  const [researchQuery, setResearchQuery] = useState("");
  const [paperTitle, setPaperTitle] = useState("");
  const [paperText, setPaperText] = useState("");
  const [lastPaper, setLastPaper] = useState<PaperAnalysisInfo | null>(null);
  const [teamGoal, setTeamGoal] = useState("");
  const [selectedWorkflow, setSelectedWorkflow] = useState("full_stack");
  const [activeDiagram, setActiveDiagram] = useState<string>("architecture");
  const [viewMode, setViewMode] = useState<"diagrams" | "engineering" | "teams" | "research" | "reasoning">("diagrams");
  const [loading, setLoading] = useState(false);

  const load = useCallback(
    async (refresh = false) => {
      if (!workspaceId) return;
      setLoading(true);
      try {
        const [onbRes, archRes, engRes, wfRes, histRes, resTasks, rsnRes] = await Promise.all([
          fetch(`/api/ide/workspaces/${workspaceId}/onboarding?force=${refresh}`, { cache: "no-store" }),
          fetch(`/api/ide/workspaces/${workspaceId}/architecture?refresh=${refresh}`, { cache: "no-store" }),
          fetch(`/api/ide/workspaces/${workspaceId}/engineering/overview?refresh=${refresh}`, { cache: "no-store" }),
          fetch(`/api/ide/workspaces/${workspaceId}/collaboration/workflows`, { cache: "no-store" }),
          fetch(`/api/ide/workspaces/${workspaceId}/collaboration/history`, { cache: "no-store" }),
          fetch(`/api/ide/workspaces/${workspaceId}/research/tasks`, { cache: "no-store" }),
          fetch(`/api/ide/workspaces/${workspaceId}/reasoning/sessions`, { cache: "no-store" }),
        ]);
        if (onbRes.ok) setOnboarding((await onbRes.json()) as OnboardingOverviewInfo);
        if (archRes.ok) setArch((await archRes.json()) as ArchitectureInfo);
        if (engRes.ok) setEngineering((await engRes.json()) as EngineeringOverviewInfo);
        if (wfRes.ok) {
          const wfData = (await wfRes.json()) as { workflows?: CollaborationWorkflowInfo[] };
          setWorkflows(wfData.workflows ?? []);
        }
        if (histRes.ok) setCollabHistory((await histRes.json()) as CollaborationHistoryInfo);
        if (resTasks.ok) setResearchTasks((await resTasks.json()) as ResearchTaskInfo[]);
        if (rsnRes.ok) {
          const rsnData = (await rsnRes.json()) as { sessions?: ReasoningSessionInfo[] };
          setReasoningSessions(rsnData.sessions ?? []);
        }
      } finally {
        setLoading(false);
      }
    },
    [workspaceId],
  );

  const handleCreateReasoningSession = async () => {
    if (!workspaceId || !reasoningPrompt.trim()) return;
    const res = await fetch(`/api/ide/workspaces/${workspaceId}/reasoning/sessions`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ prompt: reasoningPrompt.trim(), include_workspace_context: true }),
    });
    if (res.ok) {
      setReasoningPrompt("");
      toast.success("Created grounded reasoning artifact");
      await load(false);
    }
  };

  const handleRunResearch = async () => {
    if (!workspaceId || !researchQuery.trim()) return;
    const res = await fetch(`/api/ide/workspaces/${workspaceId}/research/tasks`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query: researchQuery.trim(), include_workspace_rag: true }),
    });
    if (res.ok) {
      setResearchQuery("");
      toast.success("Generated grounded research brief");
      await load(false);
    }
  };

  const handleAnalyzePaper = async () => {
    if (!workspaceId || !paperTitle.trim() || !paperText.trim()) return;
    const res = await fetch(`/api/ide/workspaces/${workspaceId}/research/papers/analyze`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title: paperTitle.trim(), text_content: paperText.trim() }),
    });
    if (res.ok) {
      setLastPaper((await res.json()) as PaperAnalysisInfo);
      setPaperTitle("");
      setPaperText("");
      toast.success("Extracted paper summary & grounded claims");
    }
  };

  const handlePlanTeam = async () => {
    if (!workspaceId || !teamGoal.trim()) return;
    const res = await fetch(`/api/ide/workspaces/${workspaceId}/collaboration/plan-team`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        goal: teamGoal.trim(),
        task_type: selectedWorkflow,
        workflow_kind: selectedWorkflow,
        complexity_score: 0.75,
      }),
    });
    if (res.ok) {
      setTeamGoal("");
      toast.success("Planned specialized multi-agent team DAG");
      await load(false);
    }
  };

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
        <div className="flex items-center gap-1.5">
          <div className="inline-flex rounded-md border bg-muted/30 p-0.5">
            <Button
              size="sm"
              variant={viewMode === "diagrams" ? "default" : "ghost"}
              onClick={() => setViewMode("diagrams")}
              className="h-6 px-2 text-[11px]"
            >
              Diagrams
            </Button>
            <Button
              size="sm"
              variant={viewMode === "engineering" ? "default" : "ghost"}
              onClick={() => setViewMode("engineering")}
              className="h-6 px-2 text-[11px]"
            >
              Eng Audit
            </Button>
            <Button
              size="sm"
              variant={viewMode === "teams" ? "default" : "ghost"}
              onClick={() => setViewMode("teams")}
              className="h-6 px-2 text-[11px]"
            >
              Agent Teams
            </Button>
            <Button
              size="sm"
              variant={viewMode === "research" ? "default" : "ghost"}
              onClick={() => setViewMode("research")}
              className="h-6 px-2 text-[11px]"
            >
              Research Lab
            </Button>
            <Button
              size="sm"
              variant={viewMode === "reasoning" ? "default" : "ghost"}
              onClick={() => setViewMode("reasoning")}
              className="h-6 px-2 text-[11px]"
            >
              Reasoning
            </Button>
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

      {viewMode === "diagrams" ? (
        <>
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
        </>
      ) : viewMode === "engineering" ? (
        <div className="flex flex-col gap-2 border-t pt-2">
          {!engineering ? (
            <div className="rounded-lg border bg-muted/20 p-3 text-muted-foreground">
              {loading ? "Running autonomous engineering audit..." : "Click Re-index to run Phase 4 engineering audit."}
            </div>
          ) : (
            <>
              <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
                <div className="rounded-lg border bg-muted/20 p-2">
                  <div className="text-[10px] text-muted-foreground">Symbol Test Cov</div>
                  <div className="font-mono font-semibold">{engineering.test_gaps.estimated_symbol_coverage_pct}%</div>
                </div>
                <div className="rounded-lg border bg-muted/20 p-2">
                  <div className="text-[10px] text-muted-foreground">Refactor / Perf</div>
                  <div className="font-mono font-semibold">
                    {engineering.refactoring.findings.length} / {engineering.performance.bottleneck_count}
                  </div>
                </div>
                <div className="rounded-lg border bg-muted/20 p-2">
                  <div className="text-[10px] text-muted-foreground">Deps / Stale Docs</div>
                  <div className="font-mono font-semibold">
                    {engineering.dependencies.finding_count} / {engineering.documentation.stale_count}
                  </div>
                </div>
              </div>

              <div className="rounded-lg border bg-muted/20 p-2.5">
                <div className="font-semibold">Git Intelligence ({engineering.git_intelligence.branch ?? "detached"})</div>
                <p className="mt-0.5 text-[11px] text-muted-foreground">{engineering.git_intelligence.explanation}</p>
                {engineering.git_intelligence.suggested_commit_message && (
                  <div className="mt-1 font-mono text-[10px] text-brand">
                    Suggested commit: {engineering.git_intelligence.suggested_commit_message}
                  </div>
                )}
              </div>

              <div className="rounded-lg border bg-muted/20 p-2.5">
                <div className="font-semibold">
                  Top Refactoring &amp; Bottleneck Findings ({engineering.refactoring.findings.length + engineering.performance.bottlenecks.length})
                </div>
                <ul className="mt-1 space-y-1 text-[11px]">
                  {[...engineering.refactoring.findings, ...engineering.performance.bottlenecks]
                    .slice(0, 6)
                    .map((item, idx) => (
                      <li key={item.finding_id ?? item.bottleneck_id ?? idx} className="rounded border bg-background/60 px-2 py-1">
                        <span className="font-mono font-semibold">[{item.category}]</span>{" "}
                        {item.message ?? item.recommendation}
                      </li>
                    ))}
                </ul>
              </div>
            </>
          )}
        </div>
      ) : viewMode === "teams" ? (
        <div className="flex flex-col gap-2.5 border-t pt-2">
          <div className="rounded-lg border bg-muted/20 p-2.5">
            <div className="font-semibold">Specialized Agent Team Planner</div>
            <div className="mt-1.5 flex flex-wrap gap-1.5">
              <select
                aria-label="Team workflow"
                value={selectedWorkflow}
                onChange={(e) => setSelectedWorkflow(e.target.value)}
                className="h-7 rounded-md border bg-background px-2 text-[11px]"
              >
                {workflows.length > 0 ? (
                  workflows.map((wf) => (
                    <option key={wf.kind} value={wf.kind}>
                      {wf.title}
                    </option>
                  ))
                ) : (
                  <option value="full_stack">Full-Stack Development Team</option>
                )}
              </select>
              <input
                value={teamGoal}
                onChange={(e) => setTeamGoal(e.target.value)}
                placeholder="Goal for multi-agent team DAG..."
                className="h-7 flex-1 rounded-md border bg-background px-2 text-xs"
              />
              <Button size="sm" onClick={() => void handlePlanTeam()} className="h-7 px-2.5 text-[11px]">
                Plan Team DAG
              </Button>
            </div>
          </div>

          <div className="rounded-lg border bg-muted/20 p-2.5">
            <div className="font-semibold">Recent Team Plans ({collabHistory?.team_runs.length ?? 0})</div>
            <ul className="mt-1 space-y-1 text-[11px]">
              {(collabHistory?.team_runs ?? []).slice(0, 5).map((tr) => (
                <li key={tr.id} className="rounded border bg-background/60 px-2 py-1">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-medium">{tr.goal}</span>
                    <Badge variant="outline" className="text-[9px]">
                      {tr.workflow_kind}
                    </Badge>
                  </div>
                  <div className="mt-0.5 font-mono text-[10px] text-muted-foreground">
                    Roles: {tr.selected_roles.join(" -> ")}
                  </div>
                </li>
              ))}
            </ul>
          </div>

          <div className="rounded-lg border bg-muted/20 p-2.5">
            <div className="font-semibold">
              Evidence-Based Conflict Resolutions ({collabHistory?.conflicts.length ?? 0})
            </div>
            <ul className="mt-1 space-y-1 text-[11px]">
              {(collabHistory?.conflicts ?? []).slice(0, 5).map((c) => (
                <li key={c.id} className="rounded border bg-background/60 px-2 py-1">
                  <span className="font-mono font-semibold">[{c.conflict_type}]</span> {c.rationale}
                </li>
              ))}
            </ul>
          </div>
        </div>
      ) : (
        <div className="flex flex-col gap-2.5 border-t pt-2">
          <div className="rounded-lg border bg-muted/20 p-2.5">
            <div className="font-semibold">AI Research Lab — Grounded Brief</div>
            <div className="mt-1.5 flex gap-1.5">
              <input
                value={researchQuery}
                onChange={(e) => setResearchQuery(e.target.value)}
                placeholder="Ask a research question (algorithms, indexing, graph traversal, papers)..."
                className="h-7 flex-1 rounded-md border bg-background px-2 text-xs"
              />
              <Button size="sm" onClick={() => void handleRunResearch()} className="h-7 px-2.5 text-[11px]">
                Run Research
              </Button>
            </div>
          </div>

          <div className="rounded-lg border bg-muted/20 p-2.5">
            <div className="font-semibold">Research Paper / Document Analyzer</div>
            <div className="mt-1.5 flex flex-col gap-1.5">
              <input
                value={paperTitle}
                onChange={(e) => setPaperTitle(e.target.value)}
                placeholder="Paper or doc title..."
                className="h-7 rounded-md border bg-background px-2 text-xs"
              />
              <textarea
                value={paperText}
                onChange={(e) => setPaperText(e.target.value)}
                placeholder="Paste abstract/methodology/results (Markdown or text)..."
                className="min-h-[56px] rounded-md border bg-background p-2 text-xs"
              />
              <Button size="sm" variant="outline" onClick={() => void handleAnalyzePaper()} className="h-7 self-start px-2.5 text-[11px]">
                Extract &amp; Verify Claims
              </Button>
            </div>
            {lastPaper && (
              <div className="mt-2 space-y-1 rounded border bg-background/60 p-2 text-[11px]">
                <div className="font-medium">{lastPaper.source.title}</div>
                {lastPaper.claims.map((c) => (
                  <div key={c.claim_id} className="flex items-start gap-1.5">
                    <Badge variant={c.claim_kind === "extracted_fact" ? "default" : "outline"} className="text-[9px]">
                      {c.claim_kind}
                    </Badge>
                    <span>{c.claim_text}</span>
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="rounded-lg border bg-muted/20 p-2.5">
            <div className="font-semibold">Research Briefs ({researchTasks.length})</div>
            <ul className="mt-1 space-y-1 text-[11px]">
              {researchTasks.slice(0, 5).map((rt) => (
                <li key={rt.id} className="rounded border bg-background/60 px-2 py-1">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-medium">{rt.title}</span>
                    <Badge variant="outline" className="text-[9px]">
                      {rt.problem_category}
                    </Badge>
                  </div>
                  <div className="mt-0.5 font-mono text-[10px] text-muted-foreground">
                    Agents: {rt.selected_agents.join(", ")}
                  </div>
                </li>
              ))}
            </ul>
          </div>
        </div>
      )}

      {viewMode === "reasoning" && (
        <div className="space-y-2.5">
          <div className="rounded-lg border bg-muted/20 p-2.5">
            <div className="font-semibold">Structured Reasoning &amp; Evidence Grounding</div>
            <div className="mt-1.5 flex gap-1.5">
              <input
                value={reasoningPrompt}
                onChange={(e) => setReasoningPrompt(e.target.value)}
                placeholder="Classify complexity & ground workspace evidence for a task..."
                className="h-7 flex-1 rounded-md border bg-background px-2 text-xs"
              />
              <Button size="sm" onClick={() => void handleCreateReasoningSession()} className="h-7 px-2.5 text-[11px]">
                Analyze &amp; Ground
              </Button>
            </div>
          </div>

          <div className="rounded-lg border bg-muted/20 p-2.5">
            <div className="font-semibold">Reasoning Sessions ({reasoningSessions.length})</div>
            {reasoningSessions.length === 0 ? (
              <div className="mt-1 text-[11px] text-muted-foreground">
                No reasoning sessions recorded yet for this workspace.
              </div>
            ) : (
              <div className="mt-1.5 space-y-2">
                {reasoningSessions.slice(0, 4).map((rsn) => {
                  const facts = rsn.artifact.known_facts ?? [];
                  const assumptions = rsn.artifact.assumptions ?? [];
                  const missing = rsn.artifact.missing_info ?? [];
                  const budget = rsn.classification.budget;
                  return (
                    <div key={rsn.session_id} className="space-y-1.5 rounded border bg-background/60 p-2 text-[11px]">
                      <div className="flex flex-wrap items-center justify-between gap-1.5">
                        <span className="font-medium">{rsn.prompt_summary}</span>
                        <div className="flex items-center gap-1">
                          <Badge variant={rsn.classification.tier === "critical" ? "destructive" : "default"} className="text-[9px]">
                            {rsn.classification.tier}
                          </Badge>
                          <Badge variant="outline" className="text-[9px]">
                            uncertainty: {rsn.uncertainty_level} ({Math.round(rsn.evidence_coverage * 100)}%)
                          </Badge>
                        </div>
                      </div>
                      {budget && (
                        <div className="font-mono text-[10px] text-muted-foreground">
                          Budget: {budget.max_tokens} tok · {budget.max_model_calls} calls · {budget.max_tool_calls} tools · verify={budget.verification_depth}
                        </div>
                      )}
                      {rsn.artifact.safe_summary && (
                        <div className="text-muted-foreground">{rsn.artifact.safe_summary}</div>
                      )}
                      <div className="grid gap-1.5 sm:grid-cols-3">
                        <div className="rounded border bg-muted/10 p-1.5">
                          <div className="font-semibold text-[10px]">Verified Facts ({facts.length})</div>
                          {facts.slice(0, 3).map((f) => (
                            <div key={f.id} className="truncate font-mono text-[10px] text-muted-foreground">
                              {f.source_ref}{f.line_range ? ` (${f.line_range})` : ""}
                            </div>
                          ))}
                        </div>
                        <div className="rounded border bg-muted/10 p-1.5">
                          <div className="font-semibold text-[10px]">Assumptions ({assumptions.length})</div>
                          {assumptions.slice(0, 2).map((a) => (
                            <div key={a} className="truncate text-[10px] text-muted-foreground">{a}</div>
                          ))}
                        </div>
                        <div className="rounded border bg-muted/10 p-1.5">
                          <div className="font-semibold text-[10px]">Missing Info ({missing.length})</div>
                          {missing.slice(0, 2).map((m) => (
                            <div key={m} className="truncate text-[10px] text-amber-500">{m}</div>
                          ))}
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
