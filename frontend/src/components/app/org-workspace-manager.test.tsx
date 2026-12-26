import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { OrgWorkspaceManager } from "@/components/app/org-workspace-manager";

describe("Milestone 9.1 OrgWorkspaceManager", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("displays organizations, members, teams, and supports creating an organization", async () => {
    const user = userEvent.setup();
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/ide/organizations" && init?.method === "POST") {
        return new Response(
          JSON.stringify({ id: "org-2", name: "Beta Labs", slug: "beta-labs", plan_tier: "free", region: "global-local", my_role: "owner" }),
          { status: 200 },
        );
      }
      if (url === "/api/ide/organizations") {
        return new Response(
          JSON.stringify([{ id: "org-1", name: "Acme Corp", slug: "acme-corp", plan_tier: "free", region: "global-local", my_role: "owner" }]),
          { status: 200 },
        );
      }
      if (url.includes("/members")) {
        return new Response(
          JSON.stringify([{ id: "m-1", user_id: "user-1", role: "owner", status: "active" }]),
          { status: 200 },
        );
      }
      if (url.includes("/teams")) {
        return new Response(
          JSON.stringify([{ id: "t-1", name: "Core", slug: "core" }]),
          { status: 200 },
        );
      }
      return new Response("{}", { status: 404 });
    });

    render(<OrgWorkspaceManager />);

    await waitFor(() => {
      expect(screen.getByText("Acme Corp")).toBeInTheDocument();
      expect(screen.getByText("user-1")).toBeInTheDocument();
      expect(screen.getByText("Core")).toBeInTheDocument();
    });

    await user.type(screen.getByPlaceholderText("New organization name..."), "Beta Labs");
    await user.click(screen.getByRole("button", { name: /Create Organization/i }));

    await waitFor(() => {
      expect(fetchSpy).toHaveBeenCalledWith(
        "/api/ide/organizations",
        expect.objectContaining({ method: "POST" }),
      );
      expect(screen.getByDisplayValue("")).toBeInTheDocument();
    });
  });
});
