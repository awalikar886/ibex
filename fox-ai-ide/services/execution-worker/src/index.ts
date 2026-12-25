import { ProjectContextEngine } from "@fox/context-engine";
import { ToolRuntime } from "@fox/tool-runtime";
import { WorkspaceSandbox } from "@fox/workspace-engine";

export class IsolatedExecutionWorker {
  private readonly runtime = new ToolRuntime();

  public async runTool(params: {
    workspaceId: string;
    rootPath: string;
    toolName: string;
    args: Record<string, unknown>;
    alwaysAllow?: Set<string>;
  }) {
    const sandbox = new WorkspaceSandbox(params.rootPath);
    const contextEngine = new ProjectContextEngine(sandbox);
    return this.runtime.execute(params.toolName, params.args, {
      workspaceId: params.workspaceId,
      sandbox,
      contextEngine,
      alwaysAllow: params.alwaysAllow,
    });
  }
}
