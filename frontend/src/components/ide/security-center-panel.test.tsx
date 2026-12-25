import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { SecurityCenterPanel } from "@/components/ide/security-center-panel";

describe("Phase 13 SecurityCenterPanel", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders posture overview, vulnerabilities, agent security, SBOM intel, incidents, and IAM controls", async () => {
    const user = userEvent.setup();
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/security/overview")) {
        return new Response(
          JSON.stringify({
            workspace_id: "ws-1",
            posture: {
              posture_score: 72,
              posture_grade: "C",
              severity_counts: { critical: 1, high: 1, medium: 0, low: 0 },
              total_findings: 2,
              active_incidents_count: 1,
              recommendations: ["Remediate 1 critical finding(s) before deployment or patch apply."],
            },
            policy: {
              workspace_id: "ws-1",
              sandbox_profile: "strict_sandbox",
              network_allowlist: ["localhost"],
              blocked_tools: [],
              agent_permissions: {},
              revoked_agents: ["debugger"],
              block_on_critical_sast: true,
              block_on_secret_leak: true,
              prompt_defense_mode: "strict",
            },
            last_scan: { files_scanned: 14, duration_ms: 12.4, created_at: new Date().toISOString() },
            forensic_chain: { intact: true, verified_count: 3 },
            agent_trust: { revoked_agents: ["debugger"], denied_operations: 2, sandbox_profile: "strict_sandbox" },
            recent_audit_events: [
              {
                id: "ev-1",
                event_type: "security_scan_completed",
                risk_level: "high",
                tool_name: "sast_scanner",
                target: "api.py",
                allowed: true,
                reason: "ok",
                entry_hash: "abcdef123456",
                created_at: new Date().toISOString(),
              },
            ],
          }),
          { status: 200 },
        );
      }
      if (url.includes("/security/findings")) {
        return new Response(
          JSON.stringify({
            workspace_id: "ws-1",
            findings: [
              {
                id: "f-1",
                workspace_id: "ws-1",
                finding_key: "k1",
                engine: "sast",
                rule_id: "PY-005",
                category: "insecure_deserialization",
                severity: "high",
                risk_score: 74.5,
                cwe_id: "CWE-502",
                cve_id: null,
                owasp_ref: "A08:2021",
                file_path: "backend/loader.py",
                line_number: 18,
                title: "yaml.load() called without SafeLoader",
                description: "Unsafe loader",
                remediation: "Use yaml.safe_load(...)",
                status: "open",
              },
            ],
          }),
          { status: 200 },
        );
      }
      if (url.includes("/security/incidents")) {
        return new Response(
          JSON.stringify({
            workspace_id: "ws-1",
            incidents: [
              {
                id: "inc-1",
                workspace_id: "ws-1",
                reported_by: "sec-1",
                title: "Suspected prompt injection probe",
                severity: "high",
                stage: "contained",
                trigger_type: "prompt_defense",
                affected_resources: ["README.md"],
                timeline: [],
                containment_actions: ["Isolated untrusted chunk"],
                recovery_notes: null,
                created_at: new Date().toISOString(),
              },
            ],
          }),
          { status: 200 },
        );
      }
      if (url.includes("/security/sbom")) {
        return new Response(
          JSON.stringify({ total_packages: 18, cve_count: 1, lockfiles: { "pnpm-lock.yaml": true } }),
          { status: 200 },
        );
      }
      if (url.includes("/security/knowledge-base")) {
        return new Response(
          JSON.stringify({ version: "2026.13.1", owasp_top_10: [{}], owasp_llm_top_10: [{}] }),
          { status: 200 },
        );
      }
      if (url.includes("/security/sessions")) {
        return new Response(
          JSON.stringify({
            sessions: [
              {
                id: "s-1",
                device_label: "Workstation",
                ip_hint: "127.0.0.1",
                mfa_verified: true,
                revoked: false,
                expires_at: new Date().toISOString(),
                created_at: new Date().toISOString(),
              },
            ],
          }),
          { status: 200 },
        );
      }
      return new Response("{}", { status: 404 });
    });

    render(<SecurityCenterPanel workspaceId="ws-1" />);

    await waitFor(() => {
      expect(screen.getByText(/Posture C \(72\/100\)/i)).toBeInTheDocument();
      expect(screen.getByText("Intact (SHA-256)")).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: "Vulnerabilities" }));
    await waitFor(() => {
      expect(screen.getByText("yaml.load() called without SafeLoader")).toBeInTheDocument();
      expect(screen.getByText(/backend\/loader\.py:L18/i)).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: "Agent Security" }));
    await waitFor(() => {
      expect(screen.getByText(/Agent Trust & 12-Permission Boundaries/i)).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: "Threat & SBOM" }));
    await waitFor(() => {
      expect(screen.getByText(/Components: 18/i)).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: "Incidents & Audit" }));
    await waitFor(() => {
      expect(screen.getByText("Suspected prompt injection probe")).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: "IAM & Config" }));
    await waitFor(() => {
      expect(screen.getByText(/Workstation \(127\.0\.0\.1\)/i)).toBeInTheDocument();
    });
  });
});
