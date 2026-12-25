export interface WorkspaceEntry {
  id: string;
  name: string;
  rootPath: string;
  gitBranch?: string | null;
  updatedAt: string;
}

export interface FileNode {
  path: string;
  name: string;
  type: "file" | "dir";
  size?: number;
  depth: number;
}

export interface FoxDesktopApi {
  workspace: {
    pickFolder: () => Promise<{ canceled: boolean; rootPath: string | null }>;
    open: (input: { rootPath: string; name?: string }) => Promise<WorkspaceEntry>;
    list: () => Promise<WorkspaceEntry[]>;
    files: (workspaceId: string) => Promise<{ root: string; entries: FileNode[]; truncated: boolean }>;
    readFile: (input: { workspaceId: string; relativePath: string }) => Promise<{ path: string; content: string; totalLines: number }>;
    writeFile: (input: { workspaceId: string; relativePath: string; content: string }) => Promise<{ path: string; created: boolean; bytesWritten: number }>;
    search: (workspaceId: string, query: string) => Promise<{ file: string; line: number; text: string }[]>;
    gitStatus: (workspaceId: string) => Promise<{ isGitRepo: boolean; branch: string | null; files: { status: string; path: string }[] }>;
    gitDiff: (workspaceId: string, filePath?: string) => Promise<{ isGitRepo: boolean; diff: string }>;
  };
  vault: {
    setKey: (providerId: string, apiKey: string) => Promise<{ providerId: string; stored: boolean; prefix: string }>;
    hasKey: (providerId: string) => Promise<{ providerId: string; hasKey: boolean }>;
  };
  terminal: {
    exec: (workspaceId: string, command: string) => Promise<{ ok: boolean; result?: { exitCode: number; stdout: string; stderr: string }; error?: string }>;
  };
  agent: {
    runTask: (workspaceId: string, prompt: string) => Promise<{ taskId: string; state: string; changedFiles: string[]; summary: string }>;
    listTasks: (workspaceId: string) => Promise<{ id: string; title: string; state: string; summary?: string | null; createdAt: string }[]>;
    getTaskDetails: (taskId: string) => Promise<{ task: unknown; steps: unknown[]; events: unknown[]; tools: unknown[] }>;
  };
  memory: {
    list: (workspaceId: string) => Promise<{ id: string; memoryType: string; title: string; content: string; version: number }[]>;
    delete: (id: string) => Promise<{ deleted: boolean }>;
  };
}

declare global {
  interface Window {
    foxApi?: FoxDesktopApi;
  }
}
