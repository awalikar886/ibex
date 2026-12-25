import { app, BrowserWindow, dialog, ipcMain } from "electron";
import { eq, desc } from "drizzle-orm";
import crypto from "node:crypto";
import path from "node:path";
import { z } from "zod";
import { workspaces } from "@fox/database";
import { evaluateToolPermission } from "@fox/permission-engine";
import {
  PROVIDER_IDS,
  IpcOpenWorkspaceSchema,
  IpcReadFileSchema,
  IpcWriteFileSchema,
  type ProviderId,
  ProviderIdSchema,
} from "@fox/shared-types";
import { AgentRuntimeService } from "@fox/agent-runtime";
import { ProjectContextEngine } from "@fox/context-engine";
import { ToolRuntime } from "@fox/tool-runtime";
import {
  getWorkspaceGitDiff,
  getWorkspaceGitStatus,
  listWorkspaceFiles,
  readWorkspaceFile,
  searchWorkspaceFiles,
  WorkspaceSandbox,
  writeWorkspaceFile,
} from "@fox/workspace-engine";
import { CredentialVault } from "./vault.js";

let mainWindow: BrowserWindow | null = null;

function createWindow(): void {
  mainWindow = new BrowserWindow({
    width: 1440,
    height: 920,
    minWidth: 1024,
    minHeight: 680,
    title: "Fox AI IDE",
    backgroundColor: "#0b0d12",
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });

  const devUrl = process.env.FOX_VITE_DEV_URL;
  if (devUrl) {
    void mainWindow.loadURL(devUrl);
  } else {
    void mainWindow.loadFile(path.join(__dirname, "../dist/index.html"));
  }
}

app.whenReady().then(() => {
  const userData = app.getPath("userData");
  const runtime = new AgentRuntimeService(path.join(userData, "fox_ide.db"));
  const { db } = runtime.dbHandle;
  const vault = new CredentialVault(userData);
  const sandboxes = new Map<string, WorkspaceSandbox>();
  const toolRuntime = new ToolRuntime();

  async function resolveSandbox(workspaceId: string): Promise<WorkspaceSandbox> {
    const cached = sandboxes.get(workspaceId);
    if (cached) return cached;
    const row = await db.query.workspaces.findFirst({ where: eq(workspaces.id, workspaceId) });
    if (!row) throw new Error(`Workspace not found: ${workspaceId}`);
    const sb = new WorkspaceSandbox(row.rootPath);
    sandboxes.set(workspaceId, sb);
    return sb;
  }

  ipcMain.handle("fox:workspace:pickFolder", async () => {
    const res = await dialog.showOpenDialog({
      title: "Open Project Workspace in Fox AI IDE",
      properties: ["openDirectory"],
    });
    if (res.canceled || res.filePaths.length === 0) return { canceled: true, rootPath: null };
    return { canceled: false, rootPath: res.filePaths[0] };
  });

  ipcMain.handle("fox:workspace:open", async (_ev, rawInput: unknown) => {
    const input = IpcOpenWorkspaceSchema.parse(rawInput);
    const sb = new WorkspaceSandbox(input.rootPath);
    const git = await getWorkspaceGitStatus(sb);
    const now = new Date().toISOString();

    const existing = await db.query.workspaces.findFirst({
      where: eq(workspaces.rootPath, sb.rootRealPath),
    });
    if (existing) {
      await db
        .update(workspaces)
        .set({ gitBranch: git.branch, updatedAt: now })
        .where(eq(workspaces.id, existing.id));
      sandboxes.set(existing.id, sb);
      return { ...existing, gitBranch: git.branch, updatedAt: now };
    }

    const record = {
      id: crypto.randomUUID(),
      name: input.name ?? path.basename(sb.rootRealPath),
      rootPath: sb.rootRealPath,
      gitBranch: git.branch,
      profileJson: "{}",
      createdAt: now,
      updatedAt: now,
    };
    await db.insert(workspaces).values(record);
    sandboxes.set(record.id, sb);
    return record;
  });

  ipcMain.handle("fox:workspace:list", async () => {
    return db.select().from(workspaces).orderBy(desc(workspaces.updatedAt));
  });

  ipcMain.handle("fox:workspace:files", async (_ev, workspaceId: string) => {
    const sb = await resolveSandbox(z.string().min(1).parse(workspaceId));
    return listWorkspaceFiles(sb);
  });

  ipcMain.handle("fox:workspace:readFile", async (_ev, rawInput: unknown) => {
    const input = IpcReadFileSchema.parse(rawInput);
    const sb = await resolveSandbox(input.workspaceId);
    return readWorkspaceFile(sb, input.relativePath);
  });

  ipcMain.handle("fox:workspace:writeFile", async (_ev, rawInput: unknown) => {
    const input = IpcWriteFileSchema.parse(rawInput);
    const perm = evaluateToolPermission("write_file", { path: input.relativePath });
    if (perm.blocked) throw new Error(perm.reason);
    const sb = await resolveSandbox(input.workspaceId);
    return writeWorkspaceFile(sb, input.relativePath, input.content);
  });

  ipcMain.handle("fox:workspace:search", async (_ev, workspaceId: string, query: string) => {
    const sb = await resolveSandbox(z.string().min(1).parse(workspaceId));
    return searchWorkspaceFiles(sb, z.string().min(1).parse(query));
  });

  ipcMain.handle("fox:workspace:gitStatus", async (_ev, workspaceId: string) => {
    const sb = await resolveSandbox(z.string().min(1).parse(workspaceId));
    return getWorkspaceGitStatus(sb);
  });

  ipcMain.handle("fox:workspace:gitDiff", async (_ev, workspaceId: string, filePath?: string) => {
    const sb = await resolveSandbox(z.string().min(1).parse(workspaceId));
    return getWorkspaceGitDiff(sb, filePath);
  });

  ipcMain.handle("fox:vault:setKey", async (_ev, providerRaw: unknown, apiKeyRaw: unknown) => {
    const providerId = ProviderIdSchema.parse(providerRaw);
    const apiKey = z.string().min(1).parse(apiKeyRaw);
    const meta = vault.setSecret(`provider:${providerId}`, apiKey);
    return { providerId, stored: true, prefix: meta.prefix };
  });

  ipcMain.handle("fox:vault:hasKey", async (_ev, providerRaw: unknown) => {
    const providerId = ProviderIdSchema.parse(providerRaw);
    return { providerId, hasKey: vault.hasSecret(`provider:${providerId}`) };
  });

  ipcMain.handle("fox:terminal:exec", async (_ev, workspaceId: string, command: string) => {
    const sb = await resolveSandbox(z.string().min(1).parse(workspaceId));
    return toolRuntime.execute(
      "execute_command",
      { command: z.string().min(1).max(2000).parse(command) },
      {
        workspaceId,
        sandbox: sb,
        contextEngine: new ProjectContextEngine(sb),
        alwaysAllow: new Set(["execute_command"]),
      },
    );
  });

  ipcMain.handle("fox:agent:runTask", async (_ev, workspaceId: string, prompt: string) => {
    const wsId = z.string().min(1).parse(workspaceId);
    const cleanPrompt = z.string().min(1).max(10000).parse(prompt);
    const row = await db.query.workspaces.findFirst({ where: eq(workspaces.id, wsId) });
    if (!row) throw new Error("Workspace not found");

    const enabled = new Set<ProviderId>(["ollama"]);
    for (const pid of PROVIDER_IDS) {
      if (pid !== "ollama" && vault.hasSecret(`provider:${pid}`)) enabled.add(pid);
    }

    return runtime.executePrompt({
      workspaceId: wsId,
      rootPath: row.rootPath,
      prompt: cleanPrompt,
      enabledProviders: enabled,
      getApiKey: (pid) => vault.getSecret(`provider:${pid}`),
    });
  });

  ipcMain.handle("fox:agent:listTasks", async (_ev, workspaceId: string) => {
    return runtime.listTasks(z.string().min(1).parse(workspaceId));
  });

  ipcMain.handle("fox:agent:getTaskDetails", async (_ev, taskId: string) => {
    return runtime.getTaskDetails(z.string().min(1).parse(taskId));
  });

  ipcMain.handle("fox:memory:list", async (_ev, workspaceId: string) => {
    return runtime.memory.listMemories(z.string().min(1).parse(workspaceId));
  });

  ipcMain.handle("fox:memory:delete", async (_ev, id: string) => {
    await runtime.memory.deleteMemory(z.string().min(1).parse(id));
    return { deleted: true };
  });

  createWindow();
  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") app.quit();
});
