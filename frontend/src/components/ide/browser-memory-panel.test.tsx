import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { BrowserAndMemoryPanel } from "@/components/ide/browser-memory-panel";

describe("Milestone 6.1 BrowserAndMemoryPanel Cognitive Memory Explorer", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders layer filters, verified/hypothesis badges, consolidation, and fact verification", async () => {
    const user = userEvent.setup();
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/memory/consolidate") && init?.method === "POST") {
        return new Response(JSON.stringify({ merged_duplicates: 1 }), { status: 200 });
      }
      if (url.includes("/memory/m-hyp") && init?.method === "PATCH") {
        return new Response(JSON.stringify({ id: "m-hyp-v2", verified_fact: true }), { status: 200 });
      }
      if (url.includes("/memory")) {
        return new Response(
          JSON.stringify([
            {
              id: "m-hyp",
              tier: "project",
              memory_layer: "procedural",
              category: "solution",
              title: "Retry on rate limit",
              content: "Use exponential cooldown on HTTP 429",
              source_files: [],
              stale: false,
              verified_fact: false,
              created_at: new Date().toISOString(),
            },
          ]),
          { status: 200 },
        );
      }
      return new Response("{}", { status: 404 });
    });

    render(<BrowserAndMemoryPanel workspaceId="ws-1" />);

    await waitFor(() => {
      expect(screen.getByText("Cognitive Project Memory")).toBeInTheDocument();
      expect(screen.getByText("Retry on rate limit")).toBeInTheDocument();
      expect(screen.getByText("hypothesis")).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: "Verify" }));
    await waitFor(() => {
      expect(fetchSpy).toHaveBeenCalledWith(
        "/api/ide/memory/m-hyp",
        expect.objectContaining({ method: "PATCH" }),
      );
    });

    await user.click(screen.getByRole("button", { name: "Consolidate" }));
    await waitFor(() => {
      expect(fetchSpy).toHaveBeenCalledWith(
        "/api/ide/workspaces/ws-1/memory/consolidate",
        expect.objectContaining({ method: "POST" }),
      );
    });
  });
});
