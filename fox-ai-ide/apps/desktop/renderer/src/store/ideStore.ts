import { create } from "zustand";
import type { FileNode, WorkspaceEntry } from "../types/foxApi.d.js";

export type ActivityView = "explorer" | "search" | "git" | "agents" | "settings";

export interface EditorTab {
  path: string;
  content: string;
  savedContent: string;
}

interface IdeState {
  activity: ActivityView;
  workspaces: WorkspaceEntry[];
  activeWorkspaceId: string | null;
  files: FileNode[];
  tabs: EditorTab[];
  activeTabPath: string | null;
  gitBranch: string | null;
  gitFiles: { status: string; path: string }[];
  statusMessage: string | null;
  setActivity: (v: ActivityView) => void;
  setWorkspaces: (list: WorkspaceEntry[]) => void;
  setActiveWorkspace: (id: string | null) => void;
  setFiles: (files: FileNode[]) => void;
  openTab: (path: string, content: string) => void;
  updateTabContent: (path: string, content: string) => void;
  markTabSaved: (path: string, content: string) => void;
  closeTab: (path: string) => void;
  setActiveTab: (path: string | null) => void;
  setGitInfo: (branch: string | null, files: { status: string; path: string }[]) => void;
  setStatusMessage: (msg: string | null) => void;
}

export const useIdeStore = create<IdeState>((set) => ({
  activity: "explorer",
  workspaces: [],
  activeWorkspaceId: null,
  files: [],
  tabs: [],
  activeTabPath: null,
  gitBranch: null,
  gitFiles: [],
  statusMessage: null,
  setActivity: (activity) => set({ activity }),
  setWorkspaces: (workspaces) => set({ workspaces }),
  setActiveWorkspace: (activeWorkspaceId) => set({ activeWorkspaceId }),
  setFiles: (files) => set({ files }),
  openTab: (path, content) =>
    set((s) => {
      const exists = s.tabs.some((t) => t.path === path);
      return {
        tabs: exists
          ? s.tabs.map((t) => (t.path === path ? { ...t, content, savedContent: content } : t))
          : [...s.tabs, { path, content, savedContent: content }],
        activeTabPath: path,
      };
    }),
  updateTabContent: (path, content) =>
    set((s) => ({
      tabs: s.tabs.map((t) => (t.path === path ? { ...t, content } : t)),
    })),
  markTabSaved: (path, content) =>
    set((s) => ({
      tabs: s.tabs.map((t) => (t.path === path ? { ...t, content, savedContent: content } : t)),
    })),
  closeTab: (path) =>
    set((s) => {
      const remaining = s.tabs.filter((t) => t.path !== path);
      return {
        tabs: remaining,
        activeTabPath: s.activeTabPath === path ? (remaining[0]?.path ?? null) : s.activeTabPath,
      };
    }),
  setActiveTab: (activeTabPath) => set({ activeTabPath }),
  setGitInfo: (gitBranch, gitFiles) => set({ gitBranch, gitFiles }),
  setStatusMessage: (statusMessage) => set({ statusMessage }),
}));
