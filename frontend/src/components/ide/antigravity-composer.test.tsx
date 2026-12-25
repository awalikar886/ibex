import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { AntigravityComposer } from "@/components/ide/antigravity-composer";

describe("AntigravityComposer", () => {
  it("supports approval policy switching, @file mentions, /actions, and prompt submission", async () => {
    const user = userEvent.setup();
    const onSubmitPrompt = vi.fn();
    const onChangeApprovalPolicy = vi.fn();
    const onOpenReview = vi.fn();

    render(
      <AntigravityComposer
        workspaceId="ws-1"
        entries={[{ name: "app.ts", path: "src/app.ts", type: "file", depth: 2 }]}
        models={[]}
        routingMode="auto"
        selectedModelId={null}
        approvalPolicy="default"
        activeRun={null}
        submitting={false}
        changedFilesCount={2}
        diffAdditions={15}
        diffDeletions={3}
        onChangeRouting={vi.fn()}
        onChangeApprovalPolicy={onChangeApprovalPolicy}
        onSubmitPrompt={onSubmitPrompt}
        onSendFollowup={vi.fn()}
        onPause={vi.fn()}
        onResume={vi.fn()}
        onStop={vi.fn()}
        onResumeCheckpoint={vi.fn()}
        onOpenReview={onOpenReview}
        onAddFolder={vi.fn()}
      />,
    );

    await user.click(screen.getByRole("button", { name: /Review/i }));
    expect(onOpenReview).toHaveBeenCalledTimes(1);

    await user.click(screen.getByRole("button", { name: /Default/i }));
    expect(onChangeApprovalPolicy).toHaveBeenCalledWith("confirm_all");

    const textbox = screen.getByPlaceholderText(/Ask anything, @ to mention, \/ for actions/i);
    await user.type(textbox, "Inspect @app");
    await user.click(screen.getByText("src/app.ts"));
    expect((textbox as HTMLTextAreaElement).value).toContain("@src/app.ts");

    await user.click(screen.getByRole("button", { name: /Send prompt to Hermes/i }));
    expect(onSubmitPrompt).toHaveBeenCalledWith("Inspect @src/app.ts");
  });
});
