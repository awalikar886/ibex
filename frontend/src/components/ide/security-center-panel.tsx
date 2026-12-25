"use client";

import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  AlertTriangle,
  Bot,
  FileWarning,
  KeyRound,
  Lock,
  RefreshCw,
  Shield,
  ShieldAlert,
  ShieldCheck,
  Terminal,
} from "lucide-react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type {
  SecurityFindingInfo,
  SecurityIncidentInfo,
  SecurityOverviewInfo,
  UserSessionInfo,
} from "@/lib/ide-types";

type SecurityTab = "overview" | "vulnerabilities" | "agents" | "intel" | "audit" | "config";

const TAB_ITEMS: { key: SecurityTab; label: string }[] = [
  { key: "overview", label: "Overview" },
  { key: "vulnerabilities", label: "Vulnerabilities" },
  { key: "agents", label: "Agent Security" },
  { key: "intel", label: "Threat & SBOM" },
  { key: "audit", label: "Incidents & Audit" },
  { key: "config", label: "IAM & Config" },
];

export function SecurityCenterPanel({ workspaceId }: { workspaceId: string | null }) {
  const [tab, setTab] = useState<SecurityTab>("overview");
  const [overview, setOverview] = useState<SecurityOverviewInfo | null>(null);
  const [findings, setFindings] = useState<SecurityFindingInfo[]>([]);
  const [incidents, setIncidents] = useState<SecurityIncidentInfo[]>([]);
  const [sessions, setSessions] = useState<UserSessionInfo[]>([]);
  const [sbomSummary, setSbomSummary] = useState<{ total_packages: number; cve_count: number; lockfiles: Record<string, boolean> } | null>(null);
  const [kbSummary, setKbSummary] = useState<{ version: string; owasp_top_10_count: number; llm_top_10_count: number } | null>(null);
  const [severityFilter, setSeverityFilter] = useState<string>("all");
  const [promptSample, setPromptSample] = useState("");
  const [promptVerdict, setPromptVerdict] = useState<{ action: string; risk_score: number; explanation: string } | null>(null);
  const [incidentTitle, setIncidentTitle] = useState("");
  const [totpSecret, setTotpSecret] = useState<string | null>(null);
  const [totpCode, setTotpCode] = useState("");
  const [sandboxProfile, setSandboxProfile] = useState("standard_dev");
  const [revokeRoleInput, setRevokeRoleInput] = useState("");
  const [scanning, setScanning] = useState(false);

  const load = useCallback(async () => {
    if (!workspaceId) return;
    try {
      const [ovRes, fRes, incRes, sbomRes, kbRes, sessRes] = await Promise.all([
        fetch(`/api/ide/workspaces/${workspaceId}/security/overview`, { cache: "no-store" }),
        fetch(`/api/ide/workspaces/${workspaceId}/security/findings`, { cache: "no-store" }),
        fetch(`/api/ide/workspaces/${workspaceId}/security/incidents`, { cache: "no-store" }),
        fetch(`/api/ide/workspaces/${workspaceId}/security/sbom`, { cache: "no-store" }),
        fetch(`/api/ide/security/knowledge-base`, { cache: "no-store" }),
        fetch(`/api/ide/security/sessions`, { cache: "no-store" }),
      ]);
      if (ovRes.ok) {
        const ov = (await ovRes.json()) as SecurityOverviewInfo;
        setOverview(ov);
        setSandboxProfile(ov.policy?.sandbox_profile ?? "standard_dev");
      }
      if (fRes.ok) {
        const fd = (await fRes.json()) as { findings?: SecurityFindingInfo[] };
        setFindings(fd.findings ?? []);
      }
      if (incRes.ok) {
        const idata = (await incRes.json()) as { incidents?: SecurityIncidentInfo[] };
        setIncidents(idata.incidents ?? []);
      }
      if (sbomRes.ok) {
        const sb = (await sbomRes.json()) as { total_packages: number; cve_count: number; lockfiles: Record<string, boolean> };
        setSbomSummary(sb);
      }
      if (kbRes.ok) {
        const kb = (await kbRes.json()) as { version: string; owasp_top_10?: unknown[]; owasp_llm_top_10?: unknown[] };
        setKbSummary({
          version: kb.version,
          owasp_top_10_count: kb.owasp_top_10?.length ?? 0,
          llm_top_10_count: kb.owasp_llm_top_10?.length ?? 0,
        });
      }
      if (sessRes.ok) {
        const ss = (await sessRes.json()) as { sessions?: UserSessionInfo[] };
        setSessions(ss.sessions ?? []);
      }
    } catch {
      // ignore transient network errors during load
    }
  }, [workspaceId]);

  useEffect(() => {
    void load();
  }, [load]);

  const handleRunScan = async () => {
    if (!workspaceId) return;
    setScanning(true);
    try {
      const res = await fetch(`/api/ide/workspaces/${workspaceId}/security/scan`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ include_supply_chain: true }),
      });
      if (res.ok) {
        const data = (await res.json()) as { files_scanned: number; duration_ms: number };
        toast.success(`Security scan finished (${data.files_scanned} files in ${data.duration_ms}ms)`);
        await load();
      }
    } finally {
      setScanning(false);
    }
  };

  const handleRemediate = async (findingId: string, action: "propose" | "mark_remediated" | "rollback") => {
    if (!workspaceId) return;
    const res = await fetch(`/api/ide/workspaces/${workspaceId}/security/findings/${findingId}/remediate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action }),
    });
    if (res.ok) {
      toast.success(
        action === "propose"
          ? "Generated defensive patch proposal (approval tracked)"
          : action === "mark_remediated"
            ? "Finding verified and marked remediated"
            : "Remediation rolled back pending review",
      );
      await load();
    }
  };

  const handlePromptCheck = async () => {
    if (!workspaceId || !promptSample.trim()) return;
    const res = await fetch(`/api/ide/workspaces/${workspaceId}/security/prompt-check`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: promptSample.trim(), trust_level: "retrieved_doc" }),
    });
    if (res.ok) {
      const data = (await res.json()) as { decision: { action: string; risk_score: number; explanation: string } };
      setPromptVerdict(data.decision);
    }
  };

  const handleCreateIncident = async () => {
    if (!workspaceId || !incidentTitle.trim()) return;
    const res = await fetch(`/api/ide/workspaces/${workspaceId}/security/incidents`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title: incidentTitle.trim(), severity: "high", trigger_type: "manual_triage" }),
    });
    if (res.ok) {
      setIncidentTitle("");
      toast.success("Opened security incident");
      await load();
    }
  };

  const handleSavePolicy = async (extraRevoke?: string) => {
    if (!workspaceId || !overview?.policy) return;
    const revoked = new Set(overview.policy.revoked_agents ?? []);
    if (extraRevoke?.trim()) revoked.add(extraRevoke.trim().toLowerCase());
    const res = await fetch(`/api/ide/workspaces/${workspaceId}/security/policy`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        sandbox_profile: sandboxProfile,
        network_allowlist: overview.policy.network_allowlist,
        blocked_tools: overview.policy.blocked_tools,
        agent_permissions: overview.policy.agent_permissions,
        revoked_agents: Array.from(revoked),
        block_on_critical_sast: overview.policy.block_on_critical_sast,
        block_on_secret_leak: overview.policy.block_on_secret_leak,
        prompt_defense_mode: overview.policy.prompt_defense_mode,
      }),
    });
    if (res.ok) {
      setRevokeRoleInput("");
      toast.success("Updated workspace security policy");
      await load();
    }
  };

  const handleSetupMfa = async () => {
    const res = await fetch(`/api/ide/security/mfa/setup`, { method: "POST" });
    if (res.ok) {
      const data = (await res.json()) as { secret: string };
      setTotpSecret(data.secret);
    }
  };

  const handleVerifyMfa = async () => {
    if (!totpSecret || !totpCode.trim()) return;
    const res = await fetch(`/api/ide/security/mfa/verify`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ secret: totpSecret, code: totpCode.trim() }),
    });
    if (res.ok) {
      toast.success("TOTP MFA verified");
      setTotpCode("");
    } else {
      toast.error("Invalid verification code");
    }
  };

  const handleRevokeSession = async (sessionId: string) => {
    const res = await fetch(`/api/ide/security/sessions/revoke`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: sessionId }),
    });
    if (res.ok) {
      toast.success("Revoked active session");
      await load();
    }
  };

  if (!workspaceId) {
    return (
      <div className="flex h-full items-center justify-center p-6 text-xs text-muted-foreground">
        Select a workspace to open the Security Operations Center.
      </div>
    );
  }

  const filteredFindings =
    severityFilter === "all" ? findings : findings.filter((f) => f.severity === severityFilter);

  return (
    <div className="flex h-full flex-col gap-3 overflow-y-auto p-3 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <ShieldCheck className="size-4 text-emerald-500" />
          <span className="font-semibold">Security Operations Center</span>
          {overview && (
            <Badge variant={overview.posture.posture_score >= 80 ? "secondary" : "destructive"} className="text-[10px]">
              Posture {overview.posture.posture_grade} ({overview.posture.posture_score}/100)
            </Badge>
          )}
        </div>
        <Button size="sm" variant="outline" disabled={scanning} onClick={() => void handleRunScan()} className="h-7 gap-1 text-xs">
          <RefreshCw className={`size-3 ${scanning ? "animate-spin" : ""}`} />
          {scanning ? "Scanning..." : "Run Full Scan"}
        </Button>
      </div>

      <div className="flex flex-wrap gap-1 rounded-md border bg-muted/30 p-0.5">
        {TAB_ITEMS.map((item) => (
          <Button
            key={item.key}
            size="sm"
            variant={tab === item.key ? "default" : "ghost"}
            onClick={() => setTab(item.key)}
            className="h-6 px-2 text-[11px]"
          >
            {item.label}
          </Button>
        ))}
      </div>

      {tab === "overview" && overview && (
        <div className="space-y-2.5">
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            <div className="rounded-lg border bg-muted/20 p-2">
              <div className="text-[10px] text-muted-foreground">Critical / High</div>
              <div className="font-mono font-semibold text-red-500">
                {overview.posture.severity_counts.critical ?? 0} / {overview.posture.severity_counts.high ?? 0}
              </div>
            </div>
            <div className="rounded-lg border bg-muted/20 p-2">
              <div className="text-[10px] text-muted-foreground">Active Incidents</div>
              <div className="font-mono font-semibold">{overview.posture.active_incidents_count}</div>
            </div>
            <div className="rounded-lg border bg-muted/20 p-2">
              <div className="text-[10px] text-muted-foreground">Forensic Chain</div>
              <div className="font-mono font-semibold">
                {overview.forensic_chain.intact ? "Intact (SHA-256)" : "TAMPER ALERT"}
              </div>
            </div>
            <div className="rounded-lg border bg-muted/20 p-2">
              <div className="text-[10px] text-muted-foreground">Sandbox Profile</div>
              <div className="font-mono font-semibold">{overview.policy.sandbox_profile}</div>
            </div>
          </div>

          <div className="rounded-lg border bg-muted/20 p-2.5">
            <div className="font-semibold">Defensive Intelligence Recommendations</div>
            <ul className="mt-1 space-y-1 text-[11px] text-muted-foreground">
              {overview.posture.recommendations.map((rec) => (
                <li key={rec} className="flex items-start gap-1.5">
                  <Shield className="mt-0.5 size-3 shrink-0 text-brand" />
                  <span>{rec}</span>
                </li>
              ))}
            </ul>
          </div>
        </div>
      )}

      {tab === "vulnerabilities" && (
        <div className="space-y-2">
          <div className="flex items-center gap-1.5">
            {(["all", "critical", "high", "medium", "low"] as const).map((sev) => (
              <Button
                key={sev}
                size="sm"
                variant={severityFilter === sev ? "default" : "outline"}
                onClick={() => setSeverityFilter(sev)}
                className="h-6 px-2 text-[10px]"
              >
                {sev}
              </Button>
            ))}
          </div>
          {filteredFindings.length === 0 ? (
            <div className="rounded-lg border bg-muted/20 p-3 text-muted-foreground">
              No vulnerabilities match the selected filter. Run a Full Scan to inspect code, secrets, IaC, and dependencies.
            </div>
          ) : (
            <div className="space-y-2">
              {filteredFindings.slice(0, 15).map((f) => (
                <div key={f.id} className="space-y-1 rounded-lg border bg-muted/20 p-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-1">
                    <span className="font-semibold">{f.title}</span>
                    <div className="flex items-center gap-1">
                      <Badge variant={f.severity === "critical" || f.severity === "high" ? "destructive" : "outline"} className="text-[9px]">
                        {f.severity} · score {f.risk_score}
                      </Badge>
                      <Badge variant="outline" className="text-[9px]">
                        {f.engine} {f.cwe_id ?? ""}
                      </Badge>
                      <Badge variant="secondary" className="text-[9px]">
                        {f.status}
                      </Badge>
                    </div>
                  </div>
                  <div className="font-mono text-[10px] text-muted-foreground">
                    {f.file_path}:L{f.line_number} ({f.rule_id})
                  </div>
                  <div className="text-[11px] text-muted-foreground">{f.remediation}</div>
                  <div className="flex flex-wrap gap-1 pt-1">
                    <Button size="sm" variant="outline" onClick={() => void handleRemediate(f.id, "propose")} className="h-6 px-2 text-[10px]">
                      Propose Fix
                    </Button>
                    <Button size="sm" variant="outline" onClick={() => void handleRemediate(f.id, "mark_remediated")} className="h-6 px-2 text-[10px]">
                      Verify Fixed
                    </Button>
                    <Button size="sm" variant="ghost" onClick={() => void handleRemediate(f.id, "rollback")} className="h-6 px-2 text-[10px]">
                      Rollback
                    </Button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {tab === "agents" && overview && (
        <div className="space-y-2.5">
          <div className="rounded-lg border bg-muted/20 p-2.5">
            <div className="flex items-center gap-1.5 font-semibold">
              <Bot className="size-3.5 text-brand" />
              Agent Trust &amp; 12-Permission Boundaries
            </div>
            <div className="mt-1 text-[11px] text-muted-foreground">
              Denied Operations: <span className="font-mono font-semibold">{overview.agent_trust.denied_operations}</span> · Revoked Roles:{" "}
              <span className="font-mono">{overview.agent_trust.revoked_agents.join(", ") || "none"}</span>
            </div>
            <div className="mt-2 flex gap-1.5">
              <input
                value={revokeRoleInput}
                onChange={(e) => setRevokeRoleInput(e.target.value)}
                placeholder="Role to revoke (e.g. coder, tester)..."
                className="h-7 flex-1 rounded-md border bg-background px-2 text-xs"
              />
              <Button size="sm" variant="destructive" onClick={() => void handleSavePolicy(revokeRoleInput)} className="h-7 px-2.5 text-[11px]">
                Revoke Agent
              </Button>
            </div>
          </div>

          <div className="rounded-lg border bg-muted/20 p-2.5">
            <div className="flex items-center gap-1.5 font-semibold">
              <ShieldAlert className="size-3.5 text-amber-500" />
              Prompt Injection &amp; Secret Leak Analyzer
            </div>
            <div className="mt-1.5 flex flex-col gap-1.5">
              <textarea
                value={promptSample}
                onChange={(e) => setPromptSample(e.target.value)}
                placeholder="Paste untrusted README, comment, or tool output to test trust isolation..."
                className="min-h-[54px] rounded-md border bg-background p-2 text-xs"
              />
              <Button size="sm" onClick={() => void handlePromptCheck()} className="h-7 self-start px-2.5 text-[11px]">
                Inspect Untrusted Text
              </Button>
              {promptVerdict && (
                <div className="rounded border bg-background/70 p-2 text-[11px]">
                  <span className="font-semibold">Action: {promptVerdict.action}</span> (risk {promptVerdict.risk_score}) —{" "}
                  {promptVerdict.explanation}
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {tab === "intel" && (
        <div className="space-y-2.5">
          <div className="rounded-lg border bg-muted/20 p-2.5">
            <div className="flex items-center gap-1.5 font-semibold">
              <FileWarning className="size-3.5 text-brand" />
              Supply Chain &amp; CycloneDX SBOM
            </div>
            {sbomSummary ? (
              <div className="mt-1 font-mono text-[11px] text-muted-foreground">
                Components: {sbomSummary.total_packages} · Offline CVEs matched: {sbomSummary.cve_count} · Lockfiles:{" "}
                {Object.entries(sbomSummary.lockfiles)
                  .filter(([, v]) => v)
                  .map(([k]) => k)
                  .join(", ") || "none detected"}
              </div>
            ) : (
              <div className="mt-1 text-muted-foreground">Loading SBOM inventory...</div>
            )}
          </div>
          {kbSummary && (
            <div className="rounded-lg border bg-muted/20 p-2.5">
              <div className="flex items-center gap-1.5 font-semibold">
                <Activity className="size-3.5 text-emerald-500" />
                Defensive Knowledge Base ({kbSummary.version})
              </div>
              <div className="mt-1 text-[11px] text-muted-foreground">
                Indexed {kbSummary.owasp_top_10_count} OWASP Top 10 controls, {kbSummary.llm_top_10_count} OWASP LLM defenses, ASVS L2, CWE, and MITRE ATT&amp;CK mappings.
              </div>
            </div>
          )}
        </div>
      )}

      {tab === "audit" && (
        <div className="space-y-2.5">
          <div className="rounded-lg border bg-muted/20 p-2.5">
            <div className="flex items-center gap-1.5 font-semibold">
              <AlertTriangle className="size-3.5 text-red-500" />
              Incident Response &amp; Forensics ({incidents.length})
            </div>
            <div className="mt-1.5 flex gap-1.5">
              <input
                value={incidentTitle}
                onChange={(e) => setIncidentTitle(e.target.value)}
                placeholder="Open security incident title..."
                className="h-7 flex-1 rounded-md border bg-background px-2 text-xs"
              />
              <Button size="sm" onClick={() => void handleCreateIncident()} className="h-7 px-2.5 text-[11px]">
                Open Incident
              </Button>
            </div>
            <ul className="mt-2 space-y-1 text-[11px]">
              {incidents.slice(0, 5).map((inc) => (
                <li key={inc.id} className="flex items-center justify-between rounded border bg-background/60 px-2 py-1">
                  <span>{inc.title}</span>
                  <Badge variant="outline" className="text-[9px]">
                    {inc.stage} ({inc.severity})
                  </Badge>
                </li>
              ))}
            </ul>
          </div>

          {overview && (
            <div className="rounded-lg border bg-muted/20 p-2.5">
              <div className="flex items-center gap-1.5 font-semibold">
                <Terminal className="size-3.5 text-muted-foreground" />
                Recent Tamper-Evident Audit Timeline
              </div>
              <ul className="mt-1 space-y-1 font-mono text-[10px]">
                {overview.recent_audit_events.slice(0, 6).map((ev) => (
                  <li key={ev.id} className="truncate rounded border bg-background/50 px-2 py-1">
                    [{ev.allowed ? "ALLOW" : "BLOCK"}] {ev.event_type} · {ev.target ?? "-"} ({ev.entry_hash?.slice(0, 10) ?? "no-hash"})
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}

      {tab === "config" && (
        <div className="space-y-2.5">
          <div className="rounded-lg border bg-muted/20 p-2.5">
            <div className="flex items-center gap-1.5 font-semibold">
              <Lock className="size-3.5 text-brand" />
              Execution Sandbox Profile
            </div>
            <div className="mt-1.5 flex items-center gap-2">
              <select
                value={sandboxProfile}
                onChange={(e) => setSandboxProfile(e.target.value)}
                aria-label="Sandbox Profile"
                className="h-7 rounded-md border bg-background px-2 text-xs"
              >
                <option value="strict_sandbox">strict_sandbox</option>
                <option value="standard_dev">standard_dev</option>
                <option value="isolated_audit">isolated_audit</option>
              </select>
              <Button size="sm" onClick={() => void handleSavePolicy()} className="h-7 px-2.5 text-[11px]">
                Save Policy
              </Button>
            </div>
          </div>

          <div className="rounded-lg border bg-muted/20 p-2.5">
            <div className="flex items-center gap-1.5 font-semibold">
              <KeyRound className="size-3.5 text-amber-500" />
              TOTP MFA &amp; Active Sessions ({sessions.length})
            </div>
            <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
              <Button size="sm" variant="outline" onClick={() => void handleSetupMfa()} className="h-7 px-2 text-[11px]">
                Generate TOTP Secret
              </Button>
              {totpSecret && (
                <>
                  <span className="font-mono text-[10px]">Secret: {totpSecret}</span>
                  <input
                    value={totpCode}
                    onChange={(e) => setTotpCode(e.target.value)}
                    placeholder="6-digit code"
                    className="h-7 w-28 rounded-md border bg-background px-2 text-xs"
                  />
                  <Button size="sm" onClick={() => void handleVerifyMfa()} className="h-7 px-2 text-[11px]">
                    Verify MFA
                  </Button>
                </>
              )}
            </div>
            <ul className="mt-2 space-y-1 text-[11px]">
              {sessions.slice(0, 4).map((s) => (
                <li key={s.id} className="flex items-center justify-between rounded border bg-background/60 px-2 py-1">
                  <span>
                    {s.device_label} ({s.ip_hint}) {s.mfa_verified ? "· MFA" : ""} {s.revoked ? "· REVOKED" : ""}
                  </span>
                  {!s.revoked && (
                    <Button size="sm" variant="ghost" onClick={() => void handleRevokeSession(s.id)} className="h-5 px-2 text-[10px]">
                      Revoke
                    </Button>
                  )}
                </li>
              ))}
            </ul>
          </div>
        </div>
      )}
    </div>
  );
}
