import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { TooltipProvider } from "@/components/ui/tooltip";
import { AppShell } from "./app-shell";

const router = vi.hoisted(() => ({ push: vi.fn(), refresh: vi.fn() }));

vi.mock("next/navigation", () => ({
  usePathname: () => "/runs",
  useRouter: () => router,
}));

vi.mock("@/lib/auth-client", () => ({
  useSession: () => ({
    data: { user: { id: "user-1", name: "Ada", email: "ada@example.com" } },
    isPending: false,
  }),
  signOut: vi.fn(),
}));

describe("AppShell", () => {
  beforeEach(() => {
    router.push.mockReset();
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => Response.json([])),
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("renders Hermes IDE navigation and command palette", async () => {
    render(
      <AppShell>
        <p>Body</p>
      </AppShell>,
      { wrapper: TooltipProvider },
    );

    expect(screen.getByRole("link", { name: /IDE Workbench/i })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Free Providers/i })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Windows Agent/i })).toBeInTheDocument();

    fireEvent.keyDown(window, { key: "k", metaKey: true });
    expect(await screen.findByRole("option", { name: /Free Providers/i })).toBeInTheDocument();
  });
});
