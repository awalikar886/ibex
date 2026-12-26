import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { TooltipProvider } from "@/components/ui/tooltip";
import { IdeWorkbench } from "./ide-workbench";

vi.mock("next/navigation", () => ({
  usePathname: () => "/ide",
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn(), replace: vi.fn() }),
}));

vi.mock("@/lib/auth-client", () => ({
  useSession: () => ({
    data: { user: { id: "user-1", name: "Ada", email: "ada@example.com" } },
    isPending: false,
  }),
  signOut: vi.fn(),
}));

describe("IdeWorkbench", () => {
  beforeEach(() => {
    class MockWebSocket {
      onopen: (() => void) | null = null;
      onmessage: ((ev: MessageEvent) => void) | null = null;
      onclose: (() => void) | null = null;
      onerror: (() => void) | null = null;
      close() {}
      send() {}
    }
    vi.stubGlobal("WebSocket", MockWebSocket);
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/api/ide/workspaces/ws-1/files")) {
          return Response.json({
            entries: [{ path: "src/index.ts", name: "index.ts", type: "file", depth: 2 }],
          });
        }
        if (url.includes("/api/ide/workspaces/ws-1/git/status")) {
          return Response.json({ is_git_repo: true, branch: "main", files: [] });
        }
        if (url.includes("/api/ide/workspaces/ws-1/git/diff")) {
          return Response.json({ diff: "" });
        }
        if (url.includes("/api/ide/workspaces")) {
          return Response.json([
            {
              id: "ws-1",
              name: "FoxApp",
              root_path: "E:\\Fox",
              agent_id: "agent-1",
              agent_status: "online",
              is_active: true,
              git_branch: "main",
              created_at: new Date().toISOString(),
              updated_at: new Date().toISOString(),
            },
          ]);
        }
        if (url.includes("/api/ide/models")) {
          return Response.json([
            {
              id: "gemini:gemini-2.5-flash",
              provider_id: "gemini",
              display_name: "Gemini 2.5 Flash (Free Tier)",
              capabilities: ["coding", "planning"],
              context_window: 1000000,
              input_cost_per_million: 0,
              output_cost_per_million: 0,
              free_tier_verified: true,
              terms_note: "Free tier",
              available: true,
            },
          ]);
        }
        if (url.includes("/api/ide/providers")) {
          return Response.json([
            {
              provider_id: "gemini",
              display_name: "Google AI Studio",
              has_key: true,
              is_enabled: true,
              verified_free_tier: true,
              quota_metadata: { requests_today: 3, daily_free_request_cap: 1000 },
            },
          ]);
        }
        if (url.includes("/api/ide/runs")) {
          return Response.json([]);
        }
        if (url.includes("/api/ide/ws-token")) {
          return Response.json({ token: "a.b", expires_at: 9999999999, ws_base_url: "ws://localhost:8000" });
        }
        return Response.json({});
      }),
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("renders workspace explorer, editor tabs, and Hermes agent panel", async () => {
    render(<IdeWorkbench />, { wrapper: TooltipProvider });

    expect(await screen.findByText("index.ts")).toBeInTheDocument();
    expect(screen.getByText("Hermes Agent")).toBeInTheDocument();
    expect(screen.getByText("Explorer")).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByText(/1 Free Providers/i)).toBeInTheDocument();
    });
  });
});
