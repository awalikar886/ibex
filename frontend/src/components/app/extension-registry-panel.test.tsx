import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ExtensionRegistryPanel } from "@/components/app/extension-registry-panel";
import { validateExtensionManifest } from "../../../../packages/ibex-extension-sdk/src/index";

describe("Milestone 10.1 ExtensionRegistryPanel & TypeScript SDK", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("validates manifests via TypeScript SDK and interacts with extension registry APIs", async () => {
    const sdkRes = validateExtensionManifest({
      extension_id: "acme.sec-scan",
      name: "Sec Scan",
      publisher: "acme",
      version: "1.0.0",
      category: "devops",
      description: "Runs high-risk checks",
      entrypoint: "main.py",
      capabilities: ["devops"],
      permissions: ["workspace:read", "terminal:exec"],
      execution_environment: "python_sandbox",
      resource_limits: { max_memory_mb: 256, max_timeout_seconds: 30, max_cpu_seconds: 15, max_network_requests: 0 },
      compatibility: { min_ibex_version: "0.1.0", supported_os: ["windows", "linux"] },
    });
    expect(sdkRes.valid).toBe(true);
    expect(sdkRes.risk_level).toBe("high");
    expect(sdkRes.requires_approval).toBe(true);

    const user = userEvent.setup();
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/ide/extensions/validate") {
        return new Response(
          JSON.stringify({ valid: true, risk_level: "low", requires_approval: false, errors: [] }),
          { status: 200 },
        );
      }
      if (url === "/api/ide/extensions") {
        return new Response(
          JSON.stringify([
            {
              id: "e-1",
              extension_id: "acme.code-metrics",
              name: "Code Metrics Analyzer",
              publisher: "acme-dev",
              version: "0.1.0",
              category: "code_analysis",
              description: "Analyzes complexity.",
              risk_level: "low",
              requires_approval: false,
              visibility: "private",
              signature_verified: true,
            },
          ]),
          { status: 200 },
        );
      }
      return new Response("{}", { status: 404 });
    });

    render(<ExtensionRegistryPanel />);

    await waitFor(() => {
      expect(screen.getByText("Extension SDK & Registry")).toBeInTheDocument();
      expect(screen.getByText("Code Metrics Analyzer")).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: /Validate Manifest/i }));
    await waitFor(() => {
      expect(screen.getByText("Schema Valid")).toBeInTheDocument();
      expect(screen.getByText("Risk: low")).toBeInTheDocument();
    });
  });
});
