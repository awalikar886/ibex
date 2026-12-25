import Editor, { loader } from "@monaco-editor/react";
import * as monaco from "monaco-editor";
loader.config({ monaco });
import {
  Bot,
  FileCode2,
  Folder,
  FolderOpen,
  GitBranch,
  Save,
  Search,
  Settings,
  X,
} from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { useIdeStore, type ActivityView } from "./store/ideStore.js";

function inferMonacoLanguage(filePath: string): string {
  const lower = filePath.toLowerCase();
  if (lower.endsWith(".ts") || lower.endsWith(".tsx")) return "typescript";
  if (lower.endsWith(".js") || lower.endsWith(".jsx") || lower.endsWith(".mjs")) return "javascript";
  if (lower.endsWith(".py")) return "python";
  if (lower.endsWith(".json")) return "json";
  if (lower.endsWith(".md")) return "markdown";
  if (lower.endsWith(".css")) return "css";
  if (lower.endsWith(".html")) return "html";
  if (lower.endsWith(".sql")) return "sql";
  return "plaintext";
}

const ACTIVITY_ITEMS: { id: ActivityView; label: string; icon: typeof Folder }[] = [
  { id: "explorer", label: "Explorer", icon: Folder },
  { id: "search", label: "Search", icon: Search },
  { id: "git", label: "Source Control", icon: GitBranch },
  { id: "agents", label: "AI Agents", icon: Bot },
  { id: "settings", label: "Settings", icon: Settings },
];

export function App() {
  const store = useIdeStore();
  const [searchQuery, setSearchQuery] = useState("");
  const [searchHits, setSearchHits] = useState<{ file: string; line: number; text: string }[]>([]);
  const [vaultProvider, setVaultProvider] = useState("groq");
  const [vaultKeyInput, setVaultKeyInput] = useState("");
  const [agentPrompt, setAgentPrompt] = useState("");
  const [agentRunning, setAgentRunning] = useState(false);
  const [agentTasks, setAgentTasks] = useState<{ id: string; title: string; state: string; summary?: string | null }[]>([]);
  const [memoriesList, setMemoriesList] = useState<{ id: string; memoryType: string; title: string; content: string }[]>([]);
  const [termCommand, setTermCommand] = useState("");
  const [termLogs, setTermLogs] = useState<string[]>([]);
  const api = window.foxApi;

  const loadWorkspaceTree = useCallback(
    async (workspaceId: string) => {
      if (!api) return;
      const [tree, git, taskList, mems] = await Promise.all([
        api.workspace.files(workspaceId),
        api.workspace.gitStatus(workspaceId),
        api.agent.listTasks(workspaceId),
        api.memory.list(workspaceId),
      ]);
      store.setFiles(tree.entries);
      store.setGitInfo(git.branch, git.files);
      setAgentTasks(taskList);
      setMemoriesList(mems);
    },
    [api, store],
  );

  useEffect(() => {
    if (!api) return;
    void api.workspace.list().then((list) => {
      store.setWorkspaces(list);
      if (list[0]) {
        store.setActiveWorkspace(list[0].id);
        void loadWorkspaceTree(list[0].id);
      }
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleOpenFolder = async () => {
    if (!api) return;
    const picked = await api.workspace.pickFolder();
    if (picked.canceled || !picked.rootPath) return;
    const ws = await api.workspace.open({ rootPath: picked.rootPath });
    const list = await api.workspace.list();
    store.setWorkspaces(list);
    store.setActiveWorkspace(ws.id);
    await loadWorkspaceTree(ws.id);
    store.setStatusMessage(`Opened ${ws.name}`);
  };

  const handleOpenFile = async (relPath: string) => {
    if (!api || !store.activeWorkspaceId) return;
    const res = await api.workspace.readFile({
      workspaceId: store.activeWorkspaceId,
      relativePath: relPath,
    });
    store.openTab(res.path, res.content);
  };

  const activeTab = store.tabs.find((t) => t.path === store.activeTabPath) ?? null;

  const handleSaveActive = async () => {
    if (!api || !store.activeWorkspaceId || !activeTab) return;
    await api.workspace.writeFile({
      workspaceId: store.activeWorkspaceId,
      relativePath: activeTab.path,
      content: activeTab.content,
    });
    store.markTabSaved(activeTab.path, activeTab.content);
    store.setStatusMessage(`Saved ${activeTab.path}`);
    await loadWorkspaceTree(store.activeWorkspaceId);
  };

  const handleSearch = async () => {
    if (!api || !store.activeWorkspaceId || !searchQuery.trim()) return;
    const hits = await api.workspace.search(store.activeWorkspaceId, searchQuery.trim());
    setSearchHits(hits);
  };

  const handleSaveSecret = async () => {
    if (!api || !vaultKeyInput.trim()) return;
    const res = await api.vault.setKey(vaultProvider, vaultKeyInput.trim());
    setVaultKeyInput("");
    store.setStatusMessage(`Encrypted key stored in OS vault for ${res.providerId} (${res.prefix})`);
  };

  const handleRunAgentTask = async () => {
    if (!api || !store.activeWorkspaceId || !agentPrompt.trim() || agentRunning) return;
    const prompt = agentPrompt.trim();
    setAgentPrompt("");
    setAgentRunning(true);
    store.setStatusMessage("Running autonomous agent workflow...");
    try {
      const outcome = await api.agent.runTask(store.activeWorkspaceId, prompt);
      store.setStatusMessage(outcome.summary);
      await loadWorkspaceTree(store.activeWorkspaceId);
    } finally {
      setAgentRunning(false);
    }
  };

  const handleRunTerminal = async () => {
    if (!api || !store.activeWorkspaceId || !termCommand.trim()) return;
    const cmd = termCommand.trim();
    setTermCommand("");
    const res = await api.terminal.exec(store.activeWorkspaceId, cmd);
    const out = res.ok
      ? `${res.result?.stdout ?? ""}${res.result?.stderr ?? ""}`
      : (res.error ?? "Command failed");
    setTermLogs((prev) => [...prev.slice(-40), `$ ${cmd}`, out]);
  };

  if (!api) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-zinc-950 p-6 text-zinc-200">
        <div className="max-w-md rounded-xl border border-zinc-800 bg-zinc-900 p-6">
          <h1 className="text-lg font-semibold">Fox AI IDE Desktop</h1>
          <p className="mt-2 text-sm text-zinc-400">
            Renderer loaded outside Electron preload context. Launch with the Electron desktop runner so secure
            IPC, SQLite persistence, and OS credential vault are active.
          </p>
        </div>
      </div>
    );
  }

  return (
    <div className="flex h-screen flex-col bg-zinc-950 text-zinc-100">
      {/* Top Bar */}
      <header className="flex h-11 items-center justify-between border-b border-zinc-800 bg-zinc-900/70 px-3 text-xs">
        <div className="flex items-center gap-3">
          <span className="font-semibold tracking-wide text-amber-400">FOX AI IDE</span>
          <button
            type="button"
            onClick={() => void handleOpenFolder()}
            className="inline-flex items-center gap-1.5 rounded-md border border-zinc-700 bg-zinc-800 px-2.5 py-1 hover:bg-zinc-700"
          >
            <FolderOpen className="size-3.5 text-amber-400" />
            Open Workspace
          </button>
          {store.workspaces.length > 0 && (
            <select
              value={store.activeWorkspaceId ?? ""}
              onChange={(e) => {
                store.setActiveWorkspace(e.target.value);
                void loadWorkspaceTree(e.target.value);
              }}
              className="rounded-md border border-zinc-700 bg-zinc-900 px-2 py-1 text-xs"
            >
              {store.workspaces.map((ws) => (
                <option key={ws.id} value={ws.id}>
                  {ws.name}
                </option>
              ))}
            </select>
          )}
          {store.gitBranch && (
            <span className="rounded bg-zinc-800 px-2 py-0.5 font-mono text-[11px] text-emerald-400">
              {store.gitBranch}
            </span>
          )}
        </div>
        <div className="text-[11px] text-zinc-400">{store.statusMessage ?? "SQLite + DPAPI Vault Ready"}</div>
      </header>

      {/* Main Workbench */}
      <div className="flex min-h-0 flex-1">
        {/* Activity Bar */}
        <aside className="flex w-12 flex-col items-center gap-2 border-r border-zinc-800 bg-zinc-900/60 py-2">
          {ACTIVITY_ITEMS.map((item) => {
            const Icon = item.icon;
            const active = store.activity === item.id;
            return (
              <button
                key={item.id}
                type="button"
                title={item.label}
                onClick={() => store.setActivity(item.id)}
                className={`rounded-lg p-2 ${
                  active ? "bg-amber-500/20 text-amber-400" : "text-zinc-400 hover:bg-zinc-800 hover:text-zinc-100"
                }`}
              >
                <Icon className="size-4" />
              </button>
            );
          })}
        </aside>

        {/* Left Sidebar */}
        <aside className="flex w-64 flex-col border-r border-zinc-800 bg-zinc-900/30 text-xs">
          <div className="border-b border-zinc-800 px-3 py-2 font-semibold uppercase tracking-wider text-zinc-400">
            {store.activity}
          </div>

          {store.activity === "explorer" && (
            <div className="flex-1 overflow-y-auto p-1.5">
              {store.files.length === 0 ? (
                <p className="p-2 text-zinc-500">Open a folder to explore project files.</p>
              ) : (
                store.files
                  .filter((f) => f.type === "file")
                  .map((f) => (
                    <button
                      key={f.path}
                      type="button"
                      onClick={() => void handleOpenFile(f.path)}
                      className={`flex w-full items-center gap-1.5 truncate rounded px-2 py-1 text-left font-mono text-[11px] hover:bg-zinc-800 ${
                        store.activeTabPath === f.path ? "bg-zinc-800 text-amber-300" : "text-zinc-300"
                      }`}
                    >
                      <FileCode2 className="size-3.5 shrink-0 text-zinc-400" />
                      <span className="truncate">{f.path}</span>
                    </button>
                  ))
              )}
            </div>
          )}

          {store.activity === "search" && (
            <div className="flex flex-1 flex-col gap-2 overflow-y-auto p-2">
              <div className="flex gap-1">
                <input
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  onKeyDown={(e) => e.key === "Enter" && void handleSearch()}
                  placeholder="Search workspace..."
                  className="flex-1 rounded border border-zinc-700 bg-zinc-900 px-2 py-1 text-xs"
                />
                <button
                  type="button"
                  onClick={() => void handleSearch()}
                  className="rounded bg-amber-500 px-2 py-1 text-xs font-medium text-zinc-950"
                >
                  Go
                </button>
              </div>
              {searchHits.map((h, i) => (
                <button
                  key={`${h.file}-${h.line}-${i}`}
                  type="button"
                  onClick={() => void handleOpenFile(h.file)}
                  className="rounded border border-zinc-800 p-1.5 text-left hover:bg-zinc-800"
                >
                  <div className="font-mono text-[10px] text-amber-400">
                    {h.file}:{h.line}
                  </div>
                  <div className="truncate text-[11px] text-zinc-400">{h.text}</div>
                </button>
              ))}
            </div>
          )}

          {store.activity === "git" && (
            <div className="flex-1 overflow-y-auto p-2">
              {store.gitFiles.length === 0 ? (
                <p className="text-zinc-500">Working tree clean.</p>
              ) : (
                store.gitFiles.map((gf) => (
                  <button
                    key={gf.path}
                    type="button"
                    onClick={() => void handleOpenFile(gf.path)}
                    className="flex w-full items-center justify-between rounded px-2 py-1 text-left font-mono text-[11px] hover:bg-zinc-800"
                  >
                    <span className="truncate">{gf.path}</span>
                    <span className="text-amber-400">{gf.status.trim()}</span>
                  </button>
                ))
              )}
            </div>
          )}

          {store.activity === "settings" && (
            <div className="space-y-2 p-3">
              <div className="font-medium text-zinc-200">OS Encrypted Credential Vault</div>
              <select
                value={vaultProvider}
                onChange={(e) => setVaultProvider(e.target.value)}
                className="w-full rounded border border-zinc-700 bg-zinc-900 px-2 py-1 text-xs"
              >
                <option value="groq">Groq</option>
                <option value="gemini">Google Gemini</option>
                <option value="nvidia_nim">NVIDIA NIM</option>
                <option value="openrouter">OpenRouter</option>
                <option value="ollama">Ollama</option>
              </select>
              <input
                type="password"
                value={vaultKeyInput}
                onChange={(e) => setVaultKeyInput(e.target.value)}
                placeholder="API key (stored via DPAPI)..."
                className="w-full rounded border border-zinc-700 bg-zinc-900 px-2 py-1 text-xs"
              />
              <button
                type="button"
                onClick={() => void handleSaveSecret()}
                className="w-full rounded bg-amber-500 py-1 font-medium text-zinc-950"
              >
                Save to OS Vault
              </button>
            </div>
          )}

          {store.activity === "agents" && (
            <div className="flex flex-1 flex-col gap-2 overflow-y-auto p-2.5">
              <textarea
                rows={3}
                value={agentPrompt}
                onChange={(e) => setAgentPrompt(e.target.value)}
                placeholder="Ask Fox AI Agent to plan, code, verify, and repair..."
                className="w-full resize-none rounded border border-zinc-700 bg-zinc-900 p-2 text-xs"
              />
              <button
                type="button"
                disabled={!store.activeWorkspaceId || agentRunning || !agentPrompt.trim()}
                onClick={() => void handleRunAgentTask()}
                className="rounded bg-amber-500 py-1.5 font-medium text-zinc-950 disabled:opacity-50"
              >
                {agentRunning ? "Executing..." : "Run Agent Task"}
              </button>

              <div className="mt-2 font-semibold text-zinc-400">Task History ({agentTasks.length})</div>
              {agentTasks.map((t) => (
                <div key={t.id} className="rounded border border-zinc-800 bg-zinc-900/50 p-2">
                  <div className="flex items-center justify-between">
                    <span className="font-medium text-zinc-200">{t.state}</span>
                  </div>
                  <div className="mt-0.5 line-clamp-2 text-[11px] text-zinc-400">{t.title}</div>
                  {t.summary && <div className="mt-1 text-[10px] text-emerald-400">{t.summary}</div>}
                </div>
              ))}

              <div className="mt-2 font-semibold text-zinc-400">Memories ({memoriesList.length})</div>
              {memoriesList.slice(0, 6).map((m) => (
                <div key={m.id} className="rounded border border-zinc-800 p-1.5 text-[11px]">
                  <span className="text-amber-400">[{m.memoryType}]</span> {m.title}
                </div>
              ))}
            </div>
          )}
        </aside>

        {/* Center Monaco Editor + Integrated Terminal Pane */}
        <main className="flex min-w-0 flex-1 flex-col">
          <div className="flex h-9 items-center justify-between border-b border-zinc-800 bg-zinc-900/50 px-2">
            <div className="flex items-center gap-1 overflow-x-auto">
              {store.tabs.map((t) => {
                const dirty = t.content !== t.savedContent;
                return (
                  <div
                    key={t.path}
                    className={`flex items-center gap-1.5 rounded px-2.5 py-1 text-xs ${
                      store.activeTabPath === t.path ? "bg-zinc-800 text-zinc-100" : "text-zinc-400"
                    }`}
                  >
                    <button type="button" onClick={() => store.setActiveTab(t.path)} className="font-mono">
                      {t.path.split("/").pop()}
                      {dirty ? " *" : ""}
                    </button>
                    <button
                      type="button"
                      onClick={() => store.closeTab(t.path)}
                      className="text-zinc-500 hover:text-zinc-200"
                      aria-label={`Close ${t.path}`}
                    >
                      <X className="size-3" />
                    </button>
                  </div>
                );
              })}
            </div>
            {activeTab && (
              <button
                type="button"
                onClick={() => void handleSaveActive()}
                className="inline-flex items-center gap-1 rounded bg-emerald-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-emerald-500"
              >
                <Save className="size-3" />
                Save
              </button>
            )}
          </div>

          <div className="min-h-0 flex-1">
            {activeTab ? (
              <Editor
                height="100%"
                theme="vs-dark"
                path={activeTab.path}
                language={inferMonacoLanguage(activeTab.path)}
                value={activeTab.content}
                onChange={(val) => store.updateTabContent(activeTab.path, val ?? "")}
                options={{ minimap: { enabled: false }, fontSize: 13, automaticLayout: true }}
              />
            ) : (
              <div className="flex h-full items-center justify-center text-sm text-zinc-500">
                Select a file in Explorer or open a workspace folder to start editing with Monaco.
              </div>
            )}
          </div>

          {/* Integrated Terminal Footer */}
          <div className="flex h-40 flex-col border-t border-zinc-800 bg-zinc-950 text-xs">
            <div className="flex items-center justify-between border-b border-zinc-800 px-3 py-1 text-[11px] text-zinc-400">
              <span>Integrated Terminal</span>
              <div className="flex items-center gap-1.5">
                <input
                  value={termCommand}
                  onChange={(e) => setTermCommand(e.target.value)}
                  onKeyDown={(e) => e.key === "Enter" && void handleRunTerminal()}
                  placeholder="Run workspace command..."
                  className="w-64 rounded border border-zinc-700 bg-zinc-900 px-2 py-0.5 font-mono text-[11px] text-zinc-100"
                />
                <button
                  type="button"
                  onClick={() => void handleRunTerminal()}
                  className="rounded bg-zinc-800 px-2 py-0.5 hover:bg-zinc-700"
                >
                  Run
                </button>
              </div>
            </div>
            <pre className="flex-1 overflow-y-auto p-2 font-mono text-[11px] text-zinc-300">
              {termLogs.join("\n") || "Terminal ready."}
            </pre>
          </div>
        </main>
      </div>
    </div>
  );
}
