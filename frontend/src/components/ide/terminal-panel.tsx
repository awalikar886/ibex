"use client";

import { useState } from "react";
import { Play, Terminal as TerminalIcon, Trash2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

export function TerminalPanel({
  workspaceId,
  output,
  onAppendOutput,
  onClearOutput,
}: {
  workspaceId: string | null;
  output: string[];
  onAppendOutput: (text: string) => void;
  onClearOutput: () => void;
}) {
  const [command, setCommand] = useState("");
  const [running, setRunning] = useState(false);

  const execCommand = async (cmd: string) => {
    if (!workspaceId || !cmd.trim() || running) return;
    setRunning(true);
    onAppendOutput(`\n$ ${cmd}\n`);
    try {
      const res = await fetch(`/api/ide/workspaces/${workspaceId}/terminal/exec`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ command: cmd.trim(), timeout_seconds: 60 }),
      });
      const data = await res.json();
      if (!res.ok) {
        onAppendOutput(`[error] ${data?.detail || "Command failed"}\n`);
      } else {
        if (data.stdout) onAppendOutput(data.stdout);
        if (data.stderr) onAppendOutput(data.stderr);
        onAppendOutput(`[exit ${data.exit_code}]\n`);
      }
    } catch (err) {
      onAppendOutput(`[error] ${err instanceof Error ? err.message : "Failed"}\n`);
    } finally {
      setRunning(false);
    }
  };

  return (
    <div className="flex h-full flex-col">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b px-3 py-2">
        <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
          <TerminalIcon className="size-3.5" />
          <span>Local Windows Shell</span>
        </div>
        <div className="flex items-center gap-1">
          {["git status", "pytest -q", "corepack pnpm test"].map((preset) => (
            <Button
              key={preset}
              size="sm"
              variant="ghost"
              disabled={!workspaceId || running}
              onClick={() => void execCommand(preset)}
              className="h-6 px-2 font-mono text-[11px]"
            >
              {preset}
            </Button>
          ))}
          <Button size="icon-sm" variant="ghost" onClick={onClearOutput} aria-label="Clear terminal">
            <Trash2 className="size-3" />
          </Button>
        </div>
      </div>

      <pre className="flex-1 overflow-auto bg-stone-950 p-3 font-mono text-xs leading-relaxed text-stone-100">
        {output.length > 0 ? output.join("") : "Ready. Commands execute inside your authorized local project folder."}
      </pre>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          const toRun = command;
          setCommand("");
          void execCommand(toRun);
        }}
        className="flex items-center gap-2 border-t p-2"
      >
        <Input
          value={command}
          onChange={(e) => setCommand(e.target.value)}
          disabled={!workspaceId || running}
          placeholder="Run command in workspace (e.g. pytest -q, pnpm typecheck)..."
          className="h-8 font-mono text-xs"
        />
        <Button size="sm" type="submit" disabled={!workspaceId || running || !command.trim()} className="h-8 gap-1">
          <Play className="size-3" />
          Run
        </Button>
      </form>
    </div>
  );
}
