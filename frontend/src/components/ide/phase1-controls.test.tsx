import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { AntigravityComposer } from "@/components/ide/antigravity-composer";

describe("Phase 1 AntigravityComposer Execution & Cancellation Controls", () => {
  it("renders durable progress percentage, step title, and fires stop/resume callbacks", async () => {
    const user = userEvent.setup();
    const onStop = vi.fn();
    const onPause = vi.fn();

    render(
      <AntigravityComposer
        workspaceId="ws-1"
        entries={[]}
        models={[]}
        routingMode="auto"
        selectedModelId={null}
        approvalPolicy="default"
        activeRun={{
          id: "run-1",
          workspace_id: "ws-1",
          prompt: "Refactor auth",
          status: "running",
          state_machine_state: "RUNNING",
          progress_percent: 65,
          current_step_title: "Validate JWT claims",
          routing_mode: "auto",
          plan_json: [],
          iterations_used: 0,
          max_iterations: 3,
          created_at: new Date().toISOString(),
          updated_at: new Date().toISOString(),
        }}
        submitting={false}
        changedFilesCount={0}
        diffAdditions={0}
        diffDeletions={0}
        onChangeRouting={vi.fn()}
        onChangeApprovalPolicy={vi.fn()}
        onSubmitPrompt={vi.fn()}
        onSendFollowup={vi.fn()}
        onPause={onPause}
        onResume={vi.fn()}
        onStop={onStop}
        onResumeCheckpoint={vi.fn()}
        onOpenReview={vi.fn()}
        onAddFolder={vi.fn()}
      />,
    );

    expect(screen.getByText(/RUNNING running · 65%/i)).toBeInTheDocument();
    expect(screen.getByText("Validate JWT claims")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Pause/i }));
    expect(onPause).toHaveBeenCalledTimes(1);

    await user.click(screen.getByRole("button", { name: /Stop/i }));
    expect(onStop).toHaveBeenCalledTimes(1);
  });
});
