import { contextBridge, ipcRenderer } from "electron";

contextBridge.exposeInMainWorld("foxApi", {
  workspace: {
    pickFolder: () => ipcRenderer.invoke("fox:workspace:pickFolder"),
    open: (input: { rootPath: string; name?: string }) => ipcRenderer.invoke("fox:workspace:open", input),
    list: () => ipcRenderer.invoke("fox:workspace:list"),
    files: (workspaceId: string) => ipcRenderer.invoke("fox:workspace:files", workspaceId),
    readFile: (input: { workspaceId: string; relativePath: string }) =>
      ipcRenderer.invoke("fox:workspace:readFile", input),
    writeFile: (input: { workspaceId: string; relativePath: string; content: string }) =>
      ipcRenderer.invoke("fox:workspace:writeFile", input),
    search: (workspaceId: string, query: string) =>
      ipcRenderer.invoke("fox:workspace:search", workspaceId, query),
    gitStatus: (workspaceId: string) => ipcRenderer.invoke("fox:workspace:gitStatus", workspaceId),
    gitDiff: (workspaceId: string, filePath?: string) =>
      ipcRenderer.invoke("fox:workspace:gitDiff", workspaceId, filePath),
  },
  vault: {
    setKey: (providerId: string, apiKey: string) => ipcRenderer.invoke("fox:vault:setKey", providerId, apiKey),
    hasKey: (providerId: string) => ipcRenderer.invoke("fox:vault:hasKey", providerId),
  },
  terminal: {
    exec: (workspaceId: string, command: string) => ipcRenderer.invoke("fox:terminal:exec", workspaceId, command),
  },
  agent: {
    runTask: (workspaceId: string, prompt: string) => ipcRenderer.invoke("fox:agent:runTask", workspaceId, prompt),
    listTasks: (workspaceId: string) => ipcRenderer.invoke("fox:agent:listTasks", workspaceId),
    getTaskDetails: (taskId: string) => ipcRenderer.invoke("fox:agent:getTaskDetails", taskId),
  },
  memory: {
    list: (workspaceId: string) => ipcRenderer.invoke("fox:memory:list", workspaceId),
    delete: (id: string) => ipcRenderer.invoke("fox:memory:delete", id),
  },
});
