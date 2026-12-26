"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import {
  AlertTriangle,
  Bot,
  Brain,
  Check,
  CheckCircle2,
  ChevronDown,
  Clock,
  Code2,
  FileDiff,
  FolderOpen,
  GitCompare,
  ListChecks,
  Loader2,
  PanelLeft,
  PanelRight,
  Share2,
  ShieldAlert,
  ShieldCheck,
  TerminalSquare,
  Wrench,
  X,
} from "lucide-react";
import { toast } from "sonner";

import { AppShell } from "@/components/app/app-shell";
import { AntigravityComposer } from "@/components/ide/antigravity-composer";
import { AntigravitySidebar } from "@/components/ide/antigravity-sidebar";
import { ArchitecturePanel } from "@/components/ide/architecture-panel";
import { BrowserAndMemoryPanel } from "@/components/ide/browser-memory-panel";
import { CodeEditor, type OpenEditorTab } from "@/components/ide/code-editor";
import { DiffViewer } from "@/components/ide/diff-viewer";
import { FileExplorer } from "@/components/ide/file-explorer";
import { FolderBrowserDialog } from "@/components/ide/folder-browser-dialog";
import { InfrastructurePanel } from "@/components/ide/infrastructure-panel";
import { PatchesPanel } from "@/components/ide/patches-panel";
import { SecurityCenterPanel } from "@/components/ide/security-center-panel";
import { Panel } from "@/components/ide/studio-ui";
import { TerminalPanel } from "@/components/ide/terminal-panel";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useHermesStream } from "@/hooks/use-hermes-stream";
import type {
  AgentRunInfo,
  ApprovalItem,
  FileEntry,
  FreeModelInfo,
  IdeWorkspace,
  PlanStepItem,
  ProviderInfo,
  RunMessageItem,
  ToolActivityItem,
} from "@/lib/ide-types";

export function IdeWorkbench({
  initialPrompt,
  initialRunId,
}: {
  initialPrompt?: string | null;
  initialRunId?: string | null;
}) {
  const [workspaces, setWorkspaces] = useState<IdeWorkspace[]>([]);
  const [activeWsId, setActiveWsId] = useState<string | null>(null);
  const [models, setModels] = useState<FreeModelInfo[]>([]);
  const [providers, setProviders] = useState<ProviderInfo[]>([]);
  const [routingMode, setRoutingMode] = useState<"auto" | "manual">("auto");
  const [selectedModelId, setSelectedModelId] = useState<string | null>(null);
  const [approvalPolicy, setApprovalPolicy] = useState<"default" | "confirm_all">("default");

  const [entries, setEntries] = useState<FileEntry[]>([]);
  const [loadingFiles, setLoadingFiles] = useState(false);
  const [gitFiles, setGitFiles] = useState<Record<string, string>>({});
  const [gitBranch, setGitBranch] = useState<string | null>(null);
  const [gitDiff, setGitDiff] = useState("");
  const [loadingDiff, setLoadingDiff] = useState(false);

  const [tabs, setTabs] = useState<OpenEditorTab[]>([]);
  const [activeFilePath, setActiveFilePath] = useState<string | null>(null);
  const [savingFile, setSavingFile] = useState(false);
  const [terminalOutput, setTerminalOutput] = useState<string[]>([]);

  const [runsByWorkspace, setRunsByWorkspace] = useState<Record<string, AgentRunInfo[]>>({});
  const [activeRun, setActiveRun] = useState<AgentRunInfo | null>(null);
  const [messages, setMessages] = useState<RunMessageItem[]>([]);
  const [streamingDelta, setStreamingDelta] = useState("");
  const [plan, setPlan] = useState<PlanStepItem[]>([]);
  const [tools, setTools] = useState<ToolActivityItem[]>([]);
  const [approvals, setApprovals] = useState<ApprovalItem[]>([]);
  const [submittingRun, setSubmittingRun] = useState(false);

  const [addFolderOpen, setAddFolderOpen] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [sidePaneOpen, setSidePaneOpen] = useState(true);
  const [sideTab, setSideTab] = useState<string>("editor");
  const [centerTab, setCenterTab] = useState<"chat" | "plan" | "tools">("chat");
  const [terminalOpen, setTerminalOpen] = useState(false);

  const activeWorkspace = workspaces.find((w) => w.id === activeWsId) ?? null;

  const loadBootstrap = useCallback(async () => {
    try {
      const [wsRes, mRes, pRes] = await Promise.all([
        fetch("/api/ide/workspaces", { cache: "no-store" }),
        fetch("/api/ide/models", { cache: "no-store" }),
        fetch("/api/ide/providers", { cache: "no-store" }),
      ]);
      if (wsRes.ok) {
        const list = (await wsRes.json()) as IdeWorkspace[];
        setWorkspaces(list);
        setActiveWsId((cur) => (cur && list.some((w) => w.id === cur) ? cur : list[0]?.id ?? null));
      }
      if (mRes.ok) setModels((await mRes.json()) as FreeModelInfo[]);
      if (pRes.ok) setProviders((await pRes.json()) as ProviderInfo[]);
    } catch {
      // Initial load failure surfaced when interacting with workspace
    }
  }, []);

  useEffect(() => {
    void loadBootstrap();
  }, [loadBootstrap]);

  const loadWorkspaceData = useCallback(async (wsId: string) => {
    setLoadingFiles(true);
    setLoadingDiff(true);
    try {
      const [filesRes, statusRes, diffRes, runsRes] = await Promise.all([
        fetch(`/api/ide/workspaces/${wsId}/files`, { cache: "no-store" }),
        fetch(`/api/ide/workspaces/${wsId}/git/status`, { cache: "no-store" }),
        fetch(`/api/ide/workspaces/${wsId}/git/diff`, { cache: "no-store" }),
        fetch(`/api/ide/runs?workspace_id=${encodeURIComponent(wsId)}`, { cache: "no-store" }),
      ]);
      if (filesRes.ok) {
        const data = (await filesRes.json()) as { entries?: FileEntry[] };
        setEntries(data.entries ?? []);
      } else {
        setEntries([]);
      }
      if (statusRes.ok) {
        const st = (await statusRes.json()) as {
          branch?: string;
          files?: { status: string; path: string }[];
        };
        setGitBranch(st.branch ?? null);
        const map: Record<string, string> = {};
        for (const f of st.files ?? []) map[f.path] = f.status;
        setGitFiles(map);
      }
      if (diffRes.ok) {
        const df = (await diffRes.json()) as { diff?: string };
        setGitDiff(df.diff ?? "");
      }
      if (runsRes.ok) {
        const runList = (await runsRes.json()) as AgentRunInfo[];
        setRunsByWorkspace((prev) => ({ ...prev, [wsId]: runList }));
        if (initialRunId && runList.some((r) => r.id === initialRunId)) {
          const target = runList.find((r) => r.id === initialRunId) ?? null;
          setActiveRun(target);
        } else if (runList[0]) {
          setActiveRun((prev) => (prev && runList.some((r) => r.id === prev.id) ? prev : runList[0]));
        } else {
          setActiveRun(null);
          setMessages([]);
          setPlan([]);
          setTools([]);
          setApprovals([]);
        }
      }
    } catch {
      // Ignore transient network errors when workspace data cannot load yet
    } finally {
      setLoadingFiles(false);
      setLoadingDiff(false);
    }
  }, [initialRunId]);

  useEffect(() => {
    if (activeWsId) {
      void loadWorkspaceData(activeWsId);
    }
  }, [activeWsId, loadWorkspaceData]);

  const loadRunTimeline = useCallback(async (runId: string) => {
    try {
      const res = await fetch(`/api/ide/runs/${runId}/timeline`, { cache: "no-store" });
      if (!res.ok) return;
      const data = (await res.json()) as {
        run: AgentRunInfo;
        messages: RunMessageItem[];
        tools: ToolActivityItem[];
        approvals: ApprovalItem[];
      };
      setActiveRun(data.run);
      setPlan(data.run.plan_json ?? []);
      setMessages(data.messages ?? []);
      setTools(data.tools ?? []);
      setApprovals(data.approvals ?? []);
    } catch {
      // Ignore network errors during unmount or reconnect
    }
  }, []);

  useEffect(() => {
    if (activeRun?.id) {
      void loadRunTimeline(activeRun.id);
    }
  }, [activeRun?.id, loadRunTimeline]);

  // Real-time WebSocket stream for active Hermes run
  useHermesStream({
    channelPath: activeRun?.id ? `/ws/ide/runs/${activeRun.id}` : null,
    enabled: Boolean(activeRun?.id),
    onEvent: (ev) => {
      if (ev.type === "run_status") {
        setActiveRun((prev) =>
          prev
            ? {
                ...prev,
                status: String(ev.status || prev.status),
                state_machine_state:
                  typeof ev.state_machine_state === "string"
                    ? ev.state_machine_state
                    : prev.state_machine_state,
                progress_percent:
                  typeof ev.progress_percent === "number"
                    ? ev.progress_percent
                    : prev.progress_percent,
                summary: typeof ev.summary === "string" ? ev.summary : prev.summary,
                error_message:
                  typeof ev.error_message === "string" ? ev.error_message : prev.error_message,
              }
            : prev,
        );
        if (activeWsId && ["completed", "failed", "stopped"].includes(String(ev.status))) {
          setStreamingDelta("");
          void loadWorkspaceData(activeWsId);
        }
      } else if (ev.type === "token_delta" && typeof ev.delta === "string") {
        setStreamingDelta((prev) => prev + String(ev.delta));
      } else if (ev.type === "plan_updated" && Array.isArray(ev.plan)) {
        setPlan(ev.plan as PlanStepItem[]);
      } else if (ev.type === "message" && ev.message) {
        setStreamingDelta("");
        const m = ev.message as RunMessageItem;
        setMessages((prev) => (prev.some((x) => x.id === m.id) ? prev : [...prev, m]));
      } else if ((ev.type === "tool_started" || ev.type === "tool_completed" || ev.type === "tool_failed" || ev.type === "tool_updated") && ev.tool) {
        const t = ev.tool as ToolActivityItem;
        setTools((prev) => {
          const idx = prev.findIndex((x) => x.id === t.id);
          if (idx === -1) return [...prev, t];
          const copy = [...prev];
          copy[idx] = { ...copy[idx], ...t };
          return copy;
        });
        if (ev.type === "tool_completed" && activeWsId) {
          void loadWorkspaceData(activeWsId);
        }
      } else if (ev.type === "approval_requested" && ev.approval) {
        const a = ev.approval as ApprovalItem;
        setApprovals((prev) => (prev.some((x) => x.id === a.id) ? prev : [a, ...prev]));
        toast.warning(`Approval required: ${a.title}`);
      } else if (ev.type === "approval_resolved") {
        setApprovals((prev) =>
          prev.map((a) =>
            a.id === ev.approval_id
              ? { ...a, status: ev.status as ApprovalItem["status"] }
              : a,
          ),
        );
      } else if (ev.type === "terminal_chunk" && typeof ev.text === "string") {
        setTerminalOutput((prev) => [...prev.slice(-400), String(ev.text)]);
      } else if (ev.type === "state_machine") {
        setActiveRun((prev) =>
          prev
            ? {
                ...prev,
                state_machine_state: String(ev.state_machine_state || prev.state_machine_state || ""),
                current_phase:
                  typeof ev.current_phase === "string" ? ev.current_phase : prev.current_phase,
              }
            : prev,
        );
      } else if (ev.type === "checkpoint_saved") {
        setActiveRun((prev) =>
          prev
            ? {
                ...prev,
                checkpoint_version:
                  typeof ev.version === "number" ? ev.version : prev.checkpoint_version,
                state_machine_state:
                  typeof ev.state_machine_state === "string"
                    ? ev.state_machine_state
                    : prev.state_machine_state,
              }
            : prev,
        );
      }
    },
  });

  // Real-time WebSocket stream for workspace file watcher + terminal
  useHermesStream({
    channelPath: activeWsId ? `/ws/ide/workspaces/${activeWsId}` : null,
    enabled: Boolean(activeWsId),
    onEvent: (ev) => {
      if (ev.type === "file_event" && activeWsId) {
        void loadWorkspaceData(activeWsId);
      } else if (ev.type === "terminal_chunk" && typeof ev.text === "string") {
        setTerminalOutput((prev) => [...prev.slice(-400), String(ev.text)]);
      }
    },
  });

  const handleOpenFile = async (path: string) => {
    if (!activeWsId) return;
    const existing = tabs.find((t) => t.path === path);
    if (existing) {
      setActiveFilePath(path);
      return;
    }
    const res = await fetch(
      `/api/ide/workspaces/${activeWsId}/file?path=${encodeURIComponent(path)}`,
      { cache: "no-store" },
    );
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      toast.error(err?.detail || `Could not open ${path}`);
      return;
    }
    const data = (await res.json()) as { content: string };
    setTabs((prev) => [...prev, { path, content: data.content, savedContent: data.content }]);
    setActiveFilePath(path);
  };

  const handleSaveFile = async (path: string) => {
    if (!activeWsId) return;
    const tab = tabs.find((t) => t.path === path);
    if (!tab) return;
    setSavingFile(true);
    try {
      const res = await fetch(`/api/ide/workspaces/${activeWsId}/file`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path, content: tab.content }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err?.detail || "Save failed");
      }
      setTabs((prev) =>
        prev.map((t) => (t.path === path ? { ...t, savedContent: t.content } : t)),
      );
      toast.success(`Saved ${path}`);
      void loadWorkspaceData(activeWsId);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to save file");
    } finally {
      setSavingFile(false);
    }
  };

  const handleRollbackAll = async () => {
    if (!activeWsId) return;
    if (!window.confirm("Discard all uncommitted working-tree changes in this workspace?")) return;
    const res = await fetch(`/api/ide/workspaces/${activeWsId}/git/rollback`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    if (res.ok) {
      toast.success("Workspace rolled back to HEAD");
      void loadWorkspaceData(activeWsId);
    } else {
      toast.error("Git rollback failed");
    }
  };

  const handleStartRun = useCallback(
    async (promptText: string) => {
      if (!activeWsId) return;
      setSubmittingRun(true);
      try {
        const res = await fetch("/api/ide/runs", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            workspace_id: activeWsId,
            prompt: promptText,
            routing_mode: routingMode,
            approval_policy: approvalPolicy,
            selected_model_id: routingMode === "manual" ? selectedModelId : null,
          }),
        });
        const data = (await res.json()) as AgentRunInfo & { detail?: string };
        if (!res.ok) throw new Error(data?.detail || "Failed to start Hermes run");
        setRunsByWorkspace((prev) => ({
          ...prev,
          [activeWsId]: [data, ...(prev[activeWsId] ?? [])],
        }));
        setActiveRun(data);
        setMessages([]);
        setPlan([]);
        setTools([]);
        setApprovals([]);
        await loadRunTimeline(data.id);
      } catch (err) {
        toast.error(err instanceof Error ? err.message : "Failed to start Hermes");
      } finally {
        setSubmittingRun(false);
      }
    },
    [activeWsId, routingMode, approvalPolicy, selectedModelId, loadRunTimeline],
  );

  // Trigger optional handoff prompt once workspace is ready
  const [consumedInitial, setConsumedInitial] = useState(false);
  useEffect(() => {
    if (initialPrompt && activeWsId && !consumedInitial) {
      setConsumedInitial(true);
      void handleStartRun(initialPrompt);
    }
  }, [initialPrompt, activeWsId, consumedInitial, handleStartRun]);

  const handleAddWorkspace = async (folderPath: string, folderLabel?: string) => {
    if (!folderPath.trim()) return;
    const label =
      folderLabel?.trim() ||
      folderPath.trim().split(/[/\\]/).filter(Boolean).pop() ||
      "Project";
    const res = await fetch("/api/ide/workspaces", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: label, root_path: folderPath.trim() }),
    });
    const data = (await res.json()) as IdeWorkspace & { detail?: string };
    if (!res.ok) {
      toast.error(data?.detail || "Could not add workspace");
      return;
    }
    setWorkspaces((prev) => [data, ...prev]);
    setActiveWsId(data.id);
    toast.success(`Selected workspace ${data.name}`);
  };

  const totalRequestsToday = providers.reduce(
    (sum, p) => sum + Number(p.quota_metadata.requests_today ?? 0),
    0,
  );
  const verifiedProvidersCount = providers.filter((p) => p.verified_free_tier).length;
  const pendingApprovals = approvals.filter((a) => a.status === "pending");

  const diffLines = gitDiff ? gitDiff.split("\n") : [];
  const diffAdditions = diffLines.filter((l) => l.startsWith("+") && !l.startsWith("+++")).length;
  const diffDeletions = diffLines.filter((l) => l.startsWith("-") && !l.startsWith("---")).length;
  const changedFilesCount = Object.keys(gitFiles).length;

  const handleOpenCodeFile = async (p: string) => {
    setSidePaneOpen(true);
    setSideTab("editor");
    await handleOpenFile(p);
  };

  return (
    <AppShell hideSidebar>
      <div className="flex h-dvh flex-col overflow-hidden bg-background">
        {/* Antigravity-style Top Window Menu & Breadcrumb Bar */}
        <header className="flex h-10 shrink-0 items-center justify-between gap-2 border-b bg-sidebar/80 px-3 text-xs backdrop-blur">
          <div className="flex min-w-0 items-center gap-3">
            <div className="flex items-center gap-1.5 font-semibold">
              <span className="flex size-5 items-center justify-center rounded-md bg-brand text-brand-foreground">
                <Bot className="size-3.5" />
              </span>
              <span className="hidden sm:inline">Hermes Agent</span>
            </div>

            <nav className="hidden items-center gap-1 text-muted-foreground md:flex">
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <button type="button" className="rounded px-2 py-1 hover:bg-accent hover:text-foreground">
                    Workspace
                  </button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="start">
                  <DropdownMenuItem onSelect={() => setAddFolderOpen(true)}>
                    Add / Open Local Folder...
                  </DropdownMenuItem>
                  <DropdownMenuItem onSelect={() => activeWsId && void loadWorkspaceData(activeWsId)}>
                    Refresh Workspace
                  </DropdownMenuItem>
                  <DropdownMenuSeparator />
                  {workspaces.map((ws) => (
                    <DropdownMenuItem key={ws.id} onSelect={() => setActiveWsId(ws.id)}>
                      {ws.name} ({ws.agent_status})
                    </DropdownMenuItem>
                  ))}
                </DropdownMenuContent>
              </DropdownMenu>

              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <button type="button" className="rounded px-2 py-1 hover:bg-accent hover:text-foreground">
                    View
                  </button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="start">
                  <DropdownMenuItem onSelect={() => setSidebarOpen((v) => !v)}>
                    {sidebarOpen ? "Hide" : "Show"} Projects Sidebar
                  </DropdownMenuItem>
                  <DropdownMenuItem onSelect={() => setSidePaneOpen((v) => !v)}>
                    {sidePaneOpen ? "Hide" : "Show"} Code &amp; Review Pane
                  </DropdownMenuItem>
                  <DropdownMenuItem
                    onSelect={() => {
                      setSidePaneOpen(true);
                      setTerminalOpen((v) => !v);
                    }}
                  >
                    {terminalOpen ? "Hide" : "Show"} Terminal
                  </DropdownMenuItem>
                  <DropdownMenuSeparator />
                  <DropdownMenuItem onSelect={() => window.dispatchEvent(new Event("fox-open-command-palette"))}>
                    Command Palette (Ctrl+K)
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>

              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <button type="button" className="rounded px-2 py-1 hover:bg-accent hover:text-foreground">
                    Window
                  </button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="start">
                  <DropdownMenuItem asChild>
                    <Link href="/runs">Run History</Link>
                  </DropdownMenuItem>
                  <DropdownMenuItem asChild>
                    <Link href="/providers">Free Providers</Link>
                  </DropdownMenuItem>
                  <DropdownMenuItem asChild>
                    <Link href="/agents">Windows Local Agent</Link>
                  </DropdownMenuItem>
                  <DropdownMenuItem asChild>
                    <Link href="/performance">Performance Monitor</Link>
                  </DropdownMenuItem>
                  <DropdownMenuItem asChild>
                    <Link href="/settings">Settings</Link>
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            </nav>

            <span className="hidden text-muted-foreground/40 sm:inline">|</span>

            {/* Breadcrumb: Project / Active Task */}
            <div className="flex min-w-0 items-center gap-1.5 truncate text-xs">
              <span className="font-medium text-foreground">{activeWorkspace?.name ?? "No Workspace"}</span>
              <span className="text-muted-foreground">/</span>
              <span className="truncate text-muted-foreground">
                {activeRun?.prompt || "New Conversation"}
              </span>
            </div>
          </div>

          <div className="flex shrink-0 items-center gap-1.5">
            {gitBranch && (
              <Badge variant="outline" className="hidden h-6 font-mono text-[10px] sm:inline-flex">
                {gitBranch}
              </Badge>
            )}
            <Link href="/providers">
              <Badge variant="secondary" className="h-6 gap-1 text-[11px] hover:bg-accent">
                <ShieldCheck className="size-3 text-emerald-600" />
                {verifiedProvidersCount} Free Providers · {totalRequestsToday} req
              </Badge>
            </Link>
            <Button
              size="icon-sm"
              variant={sidebarOpen ? "secondary" : "ghost"}
              onClick={() => setSidebarOpen((v) => !v)}
              title="Toggle Projects Sidebar"
              aria-label="Toggle Projects Sidebar"
              className="size-7"
            >
              <PanelLeft className="size-3.5" />
            </Button>
            <Button
              size="icon-sm"
              variant={terminalOpen ? "secondary" : "ghost"}
              onClick={() => {
                setSidePaneOpen(true);
                setTerminalOpen((v) => !v);
              }}
              title="Toggle Terminal"
              aria-label="Toggle Terminal"
              className="size-7"
            >
              <TerminalSquare className="size-3.5" />
            </Button>
            <Button
              size="icon-sm"
              variant={sidePaneOpen ? "secondary" : "ghost"}
              onClick={() => setSidePaneOpen((v) => !v)}
              title="Toggle Code & Explorer Side Pane"
              aria-label="Toggle Code Side Pane"
              className="size-7"
            >
              <PanelRight className="size-3.5" />
            </Button>
          </div>
        </header>

        {/* Main 3-Pane Antigravity Layout */}
        <div className="flex min-h-0 flex-1 overflow-hidden">
          {sidebarOpen && (
            <AntigravitySidebar
              workspaces={workspaces}
              activeWorkspaceId={activeWsId}
              runsByWorkspace={runsByWorkspace}
              activeRunId={activeRun?.id ?? null}
              onSelectWorkspace={(wsId) => setActiveWsId(wsId)}
              onSelectRun={(wsId, runId) => {
                if (wsId !== activeWsId) setActiveWsId(wsId);
                void loadRunTimeline(runId);
              }}
              onNewConversation={() => {
                setActiveRun(null);
                setMessages([]);
                setPlan([]);
                setTools([]);
                setApprovals([]);
                setCenterTab("chat");
              }}
              onAddProjectFolder={() => setAddFolderOpen(true)}
              onOpenCommandPalette={() => window.dispatchEvent(new Event("fox-open-command-palette"))}
            />
          )}

          {/* Center Airy Conversation & Task Canvas */}
          <main className="flex min-w-0 flex-1 flex-col bg-background">
            {/* Compact Sub-View Bar inside Conversation */}
            <div className="flex items-center justify-between border-b px-4 py-1.5 text-xs">
              <div className="flex items-center gap-1">
                <button
                  type="button"
                  onClick={() => setCenterTab("chat")}
                  className={`rounded-md px-2.5 py-1 font-medium transition-colors ${
                    centerTab === "chat" ? "bg-accent text-foreground" : "text-muted-foreground hover:text-foreground"
                  }`}
                >
                  Conversation
                </button>
                <button
                  type="button"
                  onClick={() => setCenterTab("plan")}
                  className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 font-medium transition-colors ${
                    centerTab === "plan" ? "bg-accent text-foreground" : "text-muted-foreground hover:text-foreground"
                  }`}
                >
                  <ListChecks className="size-3.5" />
                  Plan ({plan.length})
                </button>
                <button
                  type="button"
                  onClick={() => setCenterTab("tools")}
                  className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 font-medium transition-colors ${
                    centerTab === "tools" ? "bg-accent text-foreground" : "text-muted-foreground hover:text-foreground"
                  }`}
                >
                  <Wrench className="size-3.5" />
                  Tools ({tools.length})
                </button>
              </div>
              {activeWorkspace && (
                <span className="hidden items-center gap-1.5 text-[11px] text-muted-foreground sm:inline-flex">
                  <span
                    className={`size-1.5 rounded-full ${
                      activeWorkspace.agent_status === "online" ? "bg-emerald-500" : "bg-stone-400"
                    }`}
                  />
                  Windows Agent {activeWorkspace.agent_status}
                </span>
              )}
            </div>

            {/* Scrollable Center Canvas */}
            <div className="flex-1 overflow-y-auto">
              <div className="mx-auto w-full max-w-3xl px-5 py-6 text-sm">
                {pendingApprovals.map((app) => (
                  <div
                    key={app.id}
                    className="mb-4 space-y-2 rounded-2xl border border-amber-500/40 bg-amber-500/10 p-4 text-xs"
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
                    {app.operation_hash && (
                      <div className="font-mono text-[10px] text-muted-foreground">
                        Operation lock: {app.operation_hash.slice(0, 16)}…
                      </div>
                    )}
                    <pre className="max-h-28 overflow-auto rounded-lg bg-background/80 p-2 font-mono text-[11px]">
                      {JSON.stringify(app.payload_json, null, 2)}
                    </pre>
                    <div className="flex items-center gap-2 pt-1">
                      <Button
                        size="sm"
                        onClick={() =>
                          void fetch(`/api/ide/approvals/${app.id}/decision`, {
                            method: "POST",
                            headers: { "Content-Type": "application/json" },
                            body: JSON.stringify({ decision: "approved" }),
                          })
                            .then(async (res) => {
                              if (!res.ok) toast.error("Failed to approve operation");
                            })
                            .finally(() => activeRun && loadRunTimeline(activeRun.id))
                        }
                        className="h-7 gap-1 bg-emerald-600 text-xs text-white hover:bg-emerald-700"
                      >
                        <Check className="size-3" />
                        Approve
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() =>
                          void fetch(`/api/ide/approvals/${app.id}/decision`, {
                            method: "POST",
                            headers: { "Content-Type": "application/json" },
                            body: JSON.stringify({ decision: "rejected" }),
                          })
                            .then(async (res) => {
                              if (!res.ok) toast.error("Failed to reject operation");
                            })
                            .finally(() => activeRun && loadRunTimeline(activeRun.id))
                        }
                        className="h-7 gap-1 text-xs text-destructive"
                      >
                        <X className="size-3" />
                        Reject
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() =>
                          void fetch(`/api/ide/approvals/${app.id}/cancel`, { method: "POST" }).finally(
                            () => activeRun && loadRunTimeline(activeRun.id),
                          )
                        }
                        className="h-7 text-xs text-muted-foreground"
                      >
                        Cancel
                      </Button>
                    </div>
                  </div>
                ))}

                {centerTab === "chat" && (
                  <div className="relative space-y-5 pl-6">
                    {/* Left Progress Dot Rail (Antigravity aesthetic) */}
                    {messages.length > 0 && (
                      <div className="absolute bottom-2 left-1.5 top-2 flex flex-col justify-between">
                        {messages.slice(0, 12).map((m, idx) => (
                          <span
                            key={m.id || idx}
                            className={`size-1.5 rounded-full ${
                              m.role === "user" ? "bg-foreground/60" : "bg-muted-foreground/40"
                            }`}
                          />
                        ))}
                      </div>
                    )}

                    {messages.length === 0 ? (
                      <div className="rounded-2xl border border-dashed bg-muted/20 p-8 text-center">
                        <div className="mx-auto mb-3 flex size-10 items-center justify-center rounded-xl bg-brand/10 text-brand">
                          <Bot className="size-5" />
                        </div>
                        <h2 className="text-base font-semibold">
                          Ready to work on {activeWorkspace?.name ?? "your project"}
                        </h2>
                        <p className="mt-1.5 text-xs text-muted-foreground">
                          Ask Hermes to inspect your codebase, plan DAG subtasks, edit files safely, run tests, or verify in browser.
                        </p>
                      </div>
                    ) : (
                      messages.map((msg) => (
                        <div
                          key={msg.id}
                          className={
                            msg.role === "user"
                              ? "rounded-2xl border bg-muted/40 px-4 py-3 text-sm font-medium"
                              : "space-y-1.5 py-1 text-sm leading-relaxed"
                          }
                        >
                          <div className="flex items-center justify-between text-[11px] text-muted-foreground">
                            <span className="font-semibold uppercase tracking-wide">
                              {msg.role === "user" ? "You" : "Hermes"}
                            </span>
                            {msg.model_used && <span className="font-mono">{msg.model_used}</span>}
                          </div>
                          <p className="whitespace-pre-wrap">{msg.content}</p>
                        </div>
                      ))
                    )}

                    {streamingDelta && (
                      <div className="space-y-1.5 py-1 text-sm leading-relaxed opacity-90">
                        <div className="flex items-center justify-between text-[11px] text-muted-foreground">
                          <span className="font-semibold uppercase tracking-wide text-brand">
                            Hermes Streaming…
                          </span>
                        </div>
                        <p className="whitespace-pre-wrap">{streamingDelta}</p>
                      </div>
                    )}

                    {activeRun?.summary && (
                      <div className="rounded-2xl border border-emerald-500/30 bg-emerald-500/10 p-4 text-xs text-emerald-900 dark:text-emerald-200">
                        <p className="mb-1 text-[10px] font-semibold uppercase tracking-wider">Verification Summary</p>
                        <p className="whitespace-pre-wrap">{activeRun.summary}</p>
                      </div>
                    )}
                    {activeRun?.error_message && (
                      <div className="rounded-2xl border border-destructive/30 bg-destructive/10 p-4 text-xs text-destructive">
                        {activeRun.error_message}
                      </div>
                    )}
                  </div>
                )}

                {centerTab === "plan" && (
                  <div className="space-y-2 text-xs">
                    {plan.length === 0 ? (
                      <p className="text-muted-foreground">No execution plan generated yet.</p>
                    ) : (
                      plan.map((step, i) => (
                        <div key={step.id} className="rounded-xl border bg-muted/20 p-3">
                          <div className="flex items-center justify-between gap-2">
                            <div className="flex items-center gap-2 font-medium">
                              {step.status === "done" ? (
                                <CheckCircle2 className="size-4 text-emerald-600" />
                              ) : step.status === "in_progress" ? (
                                <Loader2 className="size-4 animate-spin text-brand" />
                              ) : step.status === "failed" ? (
                                <AlertTriangle className="size-4 text-destructive" />
                              ) : (
                                <Clock className="size-4 text-muted-foreground" />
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
                        </div>
                      ))
                    )}
                  </div>
                )}

                {centerTab === "tools" && (
                  <div className="space-y-2 text-xs">
                    {tools.length === 0 ? (
                      <p className="text-muted-foreground">No tool calls recorded yet.</p>
                    ) : (
                      tools.map((tool) => (
                        <div key={tool.id} className="rounded-xl border bg-muted/20 p-3">
                          <div className="flex items-center justify-between">
                            <span className="font-mono font-semibold">{tool.tool_name}</span>
                            <Badge variant="outline" className="text-[10px]">
                              {tool.status}
                            </Badge>
                          </div>
                          {tool.arguments_json && (
                            <pre className="mt-1.5 max-h-24 overflow-auto rounded bg-background p-2 font-mono text-[10px] text-muted-foreground">
                              {JSON.stringify(tool.arguments_json)}
                            </pre>
                          )}
                        </div>
                      ))
                    )}
                  </div>
                )}
              </div>
            </div>

            {/* Bottom Floating Antigravity Composer */}
            <AntigravityComposer
              workspaceId={activeWsId}
              entries={entries}
              models={models}
              routingMode={routingMode}
              selectedModelId={selectedModelId}
              approvalPolicy={approvalPolicy}
              activeRun={activeRun}
              submitting={submittingRun}
              changedFilesCount={changedFilesCount}
              diffAdditions={diffAdditions}
              diffDeletions={diffDeletions}
              onChangeRouting={(mode, id) => {
                setRoutingMode(mode);
                setSelectedModelId(id);
              }}
              onChangeApprovalPolicy={setApprovalPolicy}
              onSubmitPrompt={(p) => void handleStartRun(p)}
              onSendFollowup={(msg) =>
                activeRun &&
                void fetch(`/api/ide/runs/${activeRun.id}/messages`, {
                  method: "POST",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ content: msg }),
                }).then(() => loadRunTimeline(activeRun.id))
              }
              onPause={() =>
                activeRun &&
                void fetch(`/api/ide/runs/${activeRun.id}/pause`, { method: "POST" }).then(() =>
                  loadRunTimeline(activeRun.id),
                )
              }
              onResume={() =>
                activeRun &&
                void fetch(`/api/ide/runs/${activeRun.id}/resume`, { method: "POST" }).then(() =>
                  loadRunTimeline(activeRun.id),
                )
              }
              onStop={() =>
                activeRun &&
                void fetch(`/api/ide/runs/${activeRun.id}/stop`, { method: "POST" }).then(() =>
                  loadRunTimeline(activeRun.id),
                )
              }
              onResumeCheckpoint={() =>
                activeRun &&
                void fetch(`/api/ide/runs/${activeRun.id}/resume-checkpoint`, { method: "POST" }).then(() =>
                  loadRunTimeline(activeRun.id),
                )
              }
              onOpenReview={() => {
                setSidePaneOpen(true);
                setSideTab("diff");
              }}
              onAddFolder={() => setAddFolderOpen(true)}
            />
          </main>

          {/* Collapsible Right IDE Workbench Side Pane (Explorer, Editor, Diff, Patches, Architecture, Browser/Memory, Terminal) */}
          {sidePaneOpen && (
            <section className="hidden w-[46%] max-w-[680px] min-w-[380px] flex-col border-l bg-background lg:flex">
              <Panel className="flex min-h-0 flex-1 flex-col rounded-none border-0 shadow-none ring-0">
                <Tabs value={sideTab} onValueChange={setSideTab} className="flex h-full min-h-0 flex-col">
                  <div className="flex items-center justify-between border-b bg-muted/20 px-2 py-1.5">
                    <TabsList className="h-7 flex-wrap bg-transparent p-0">
                      <TabsTrigger value="explorer" className="h-7 gap-1 px-2 text-xs data-[state=active]:bg-background">
                        <FolderOpen className="size-3.5" />
                        Files
                      </TabsTrigger>
                      <TabsTrigger value="editor" className="h-7 gap-1 px-2 text-xs data-[state=active]:bg-background">
                        <Code2 className="size-3.5" />
                        Editor
                      </TabsTrigger>
                      <TabsTrigger value="diff" className="h-7 gap-1 px-2 text-xs data-[state=active]:bg-background">
                        <GitCompare className="size-3.5" />
                        Diff
                      </TabsTrigger>
                      <TabsTrigger value="patches" className="h-7 gap-1 px-2 text-xs data-[state=active]:bg-background">
                        <FileDiff className="size-3.5" />
                        Patches
                      </TabsTrigger>
                      <TabsTrigger value="architecture" className="h-7 gap-1 px-2 text-xs data-[state=active]:bg-background">
                        <Share2 className="size-3.5" />
                        Arch
                      </TabsTrigger>
                      <TabsTrigger value="browser" className="h-7 gap-1 px-2 text-xs data-[state=active]:bg-background">
                        <Brain className="size-3.5" />
                        Browser &amp; Mem
                      </TabsTrigger>
                      <TabsTrigger value="security" className="h-7 gap-1 px-2 text-xs data-[state=active]:bg-background">
                        <ShieldCheck className="size-3.5" />
                        Security
                      </TabsTrigger>
                      <TabsTrigger value="infra" className="h-7 gap-1 px-2 text-xs data-[state=active]:bg-background">
                        <Wrench className="size-3.5" />
                        Infra
                      </TabsTrigger>
                    </TabsList>
                    <button
                      type="button"
                      onClick={() => setSidePaneOpen(false)}
                      className="rounded p-1 text-muted-foreground hover:bg-accent hover:text-foreground"
                      title="Collapse Side Pane"
                      aria-label="Collapse Side Pane"
                    >
                      <X className="size-3.5" />
                    </button>
                  </div>

                  {/* Keep FileExplorer mounted so files remain quick-accessible and testable */}
                  <div className={sideTab === "explorer" ? "min-h-0 flex-1 overflow-hidden" : "hidden"}>
                    <FileExplorer
                      workspaceId={activeWsId}
                      entries={entries}
                      selectedPath={activeFilePath}
                      gitFiles={gitFiles}
                      loading={loadingFiles}
                      onSelectFile={(p) => void handleOpenCodeFile(p)}
                      onRefresh={() => activeWsId && void loadWorkspaceData(activeWsId)}
                    />
                  </div>

                  <TabsContent value="editor" className="mt-0 min-h-0 flex-1 overflow-hidden">
                    <CodeEditor
                      tabs={tabs}
                      activePath={activeFilePath}
                      saving={savingFile}
                      onSelectTab={setActiveFilePath}
                      onCloseTab={(p) => {
                        setTabs((prev) => prev.filter((t) => t.path !== p));
                        if (activeFilePath === p) {
                          setActiveFilePath(tabs.find((t) => t.path !== p)?.path ?? null);
                        }
                      }}
                      onChangeContent={(p, v) =>
                        setTabs((prev) => prev.map((t) => (t.path === p ? { ...t, content: v } : t)))
                      }
                      onSave={(p) => void handleSaveFile(p)}
                    />
                  </TabsContent>

                  <TabsContent value="diff" className="mt-0 min-h-0 flex-1 overflow-hidden">
                    <DiffViewer
                      diff={gitDiff}
                      loading={loadingDiff}
                      onRefresh={() => activeWsId && void loadWorkspaceData(activeWsId)}
                      onRollbackAll={() => void handleRollbackAll()}
                    />
                  </TabsContent>

                  <TabsContent value="patches" className="mt-0 min-h-0 flex-1 overflow-hidden">
                    <PatchesPanel
                      workspaceId={activeWsId}
                      onAppliedOrRolledBack={() => activeWsId && void loadWorkspaceData(activeWsId)}
                    />
                  </TabsContent>

                  <TabsContent value="architecture" className="mt-0 min-h-0 flex-1 overflow-hidden">
                    <ArchitecturePanel workspaceId={activeWsId} />
                  </TabsContent>

                  <TabsContent value="browser" className="mt-0 min-h-0 flex-1 overflow-hidden">
                    <BrowserAndMemoryPanel workspaceId={activeWsId} />
                  </TabsContent>

                  <TabsContent value="security" className="mt-0 min-h-0 flex-1 overflow-hidden">
                    <SecurityCenterPanel workspaceId={activeWsId} />
                  </TabsContent>

                  <TabsContent value="infra" className="mt-0 min-h-0 flex-1 overflow-hidden">
                    <InfrastructurePanel workspaceId={activeWsId} />
                  </TabsContent>
                </Tabs>
              </Panel>

              {terminalOpen && (
                <div className="flex h-[190px] shrink-0 flex-col border-t bg-background">
                  <div className="flex items-center justify-between border-b bg-muted/20 px-3 py-1 text-[11px]">
                    <span className="inline-flex items-center gap-1.5 font-medium text-muted-foreground">
                      <TerminalSquare className="size-3.5 text-brand" />
                      Terminal
                    </span>
                    <button
                      type="button"
                      onClick={() => setTerminalOpen(false)}
                      className="rounded p-0.5 text-muted-foreground hover:bg-accent hover:text-foreground"
                      aria-label="Collapse Terminal"
                    >
                      <ChevronDown className="size-3.5" />
                    </button>
                  </div>
                  <div className="min-h-0 flex-1 overflow-hidden">
                    <TerminalPanel
                      workspaceId={activeWsId}
                      output={terminalOutput}
                      onAppendOutput={(txt) => setTerminalOutput((prev) => [...prev.slice(-400), txt])}
                      onClearOutput={() => setTerminalOutput([])}
                    />
                  </div>
                </div>
              )}
            </section>
          )}
        </div>
      </div>

      <FolderBrowserDialog
        open={addFolderOpen}
        onOpenChange={setAddFolderOpen}
        initialPath={activeWorkspace?.root_path ?? ""}
        onConfirm={(path, name) => handleAddWorkspace(path, name)}
      />
    </AppShell>
  );
}
