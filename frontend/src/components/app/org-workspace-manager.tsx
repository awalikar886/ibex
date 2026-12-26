"use client";

import { useCallback, useEffect, useState } from "react";
import { Building2, FolderSync, Plus, Users } from "lucide-react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

interface OrganizationInfo {
  id: string;
  name: string;
  slug: string;
  plan_tier: string;
  region: string;
  my_role: string;
}

interface OrgMemberInfo {
  id: string;
  user_id: string;
  role: string;
  status: string;
}

interface TeamInfo {
  id: string;
  name: string;
  slug: string;
}

export function OrgWorkspaceManager() {
  const [orgs, setOrgs] = useState<OrganizationInfo[]>([]);
  const [selectedOrgId, setSelectedOrgId] = useState<string | null>(null);
  const [members, setMembers] = useState<OrgMemberInfo[]>([]);
  const [teams, setTeams] = useState<TeamInfo[]>([]);
  const [orgName, setOrgName] = useState("");
  const [teamName, setTeamName] = useState("");
  const [inviteUserId, setInviteUserId] = useState("");
  const [inviteRole, setInviteRole] = useState("developer");

  const loadOrgs = useCallback(async () => {
    try {
      const res = await fetch("/api/ide/organizations", { cache: "no-store" });
      if (res.ok) {
        const list = (await res.json()) as OrganizationInfo[];
        setOrgs(list);
        setSelectedOrgId((prev) => prev ?? list[0]?.id ?? null);
      }
    } catch {
      // Ignore network/abort errors during unmount or offline transitions
    }
  }, []);

  const loadOrgDetails = useCallback(async (orgId: string | null) => {
    if (!orgId) {
      setMembers([]);
      setTeams([]);
      return;
    }
    try {
      const [mRes, tRes] = await Promise.all([
        fetch(`/api/ide/organizations/${orgId}/members`, { cache: "no-store" }),
        fetch(`/api/ide/organizations/${orgId}/teams`, { cache: "no-store" }),
      ]);
      if (mRes.ok) setMembers((await mRes.json()) as OrgMemberInfo[]);
      if (tRes.ok) setTeams((await tRes.json()) as TeamInfo[]);
    } catch {
      // Ignore network/abort errors during unmount or offline transitions
    }
  }, []);

  useEffect(() => {
    void loadOrgs();
  }, [loadOrgs]);

  useEffect(() => {
    void loadOrgDetails(selectedOrgId);
  }, [selectedOrgId, loadOrgDetails]);

  const handleCreateOrg = async () => {
    if (!orgName.trim()) return;
    try {
      const res = await fetch("/api/ide/organizations", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: orgName.trim() }),
      });
      if (res.ok) {
        const created = (await res.json()) as OrganizationInfo;
        setOrgName("");
        setSelectedOrgId(created.id);
        toast.success(`Created organization ${created.name}`);
        await loadOrgs();
      } else {
        toast.error("Failed to create organization");
      }
    } catch {
      toast.error("Failed to create organization");
    }
  };

  const handleCreateTeam = async () => {
    if (!selectedOrgId || !teamName.trim()) return;
    try {
      const res = await fetch(`/api/ide/organizations/${selectedOrgId}/teams`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: teamName.trim() }),
      });
      if (res.ok) {
        setTeamName("");
        toast.success("Created team");
        await loadOrgDetails(selectedOrgId);
      }
    } catch {
      toast.error("Failed to create team");
    }
  };

  const handleAddMember = async () => {
    if (!selectedOrgId || !inviteUserId.trim()) return;
    try {
      const res = await fetch(`/api/ide/organizations/${selectedOrgId}/members`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ user_id: inviteUserId.trim(), role: inviteRole }),
      });
      if (res.ok) {
        setInviteUserId("");
        toast.success("Added organization member");
        await loadOrgDetails(selectedOrgId);
      }
    } catch {
      toast.error("Failed to add organization member");
    }
  };

  const handleMigratePersonal = async () => {
    if (!selectedOrgId) return;
    try {
      const res = await fetch(`/api/ide/organizations/${selectedOrgId}/migrate-workspaces`, {
        method: "POST",
      });
      if (res.ok) {
        const data = (await res.json()) as { migrated_workspaces: number };
        toast.success(`Attached ${data.migrated_workspaces} personal workspace(s) to organization`);
      }
    } catch {
      toast.error("Failed to attach personal workspaces");
    }
  };

  const selectedOrg = orgs.find((o) => o.id === selectedOrgId) ?? null;

  return (
    <section className="rounded-2xl border bg-background p-5 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2.5">
          <span className="flex size-9 items-center justify-center rounded-lg bg-muted">
            <Building2 className="size-4" />
          </span>
          <div>
            <h2 className="text-sm font-semibold">Organizations &amp; Teams</h2>
            <p className="text-xs text-muted-foreground">
              Multi-tenant organization workspaces &amp; role membership (local mode remains optional).
            </p>
          </div>
        </div>
        {selectedOrg && (
          <Button size="sm" variant="outline" onClick={() => void handleMigratePersonal()} className="h-8 gap-1.5 text-xs">
            <FolderSync className="size-3.5" />
            Attach Local Workspaces
          </Button>
        )}
      </div>

      <div className="mt-4 flex flex-wrap gap-2">
        <Input
          value={orgName}
          onChange={(e) => setOrgName(e.target.value)}
          placeholder="New organization name..."
          className="h-8 flex-1 text-xs"
        />
        <Button size="sm" onClick={() => void handleCreateOrg()} className="h-8 gap-1 text-xs">
          <Plus className="size-3.5" />
          Create Organization
        </Button>
      </div>

      {orgs.length > 0 && (
        <div className="mt-4 space-y-3">
          <div className="flex flex-wrap gap-1.5">
            {orgs.map((org) => (
              <Button
                key={org.id}
                size="sm"
                variant={org.id === selectedOrgId ? "default" : "outline"}
                onClick={() => setSelectedOrgId(org.id)}
                className="h-7 gap-1.5 px-2.5 text-xs"
              >
                <span>{org.name}</span>
                <Badge variant="secondary" className="text-[9px]">
                  {org.my_role}
                </Badge>
              </Button>
            ))}
          </div>

          {selectedOrg && (
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              <div className="rounded-xl border bg-muted/20 p-3">
                <div className="flex items-center gap-1.5 font-semibold">
                  <Users className="size-3.5" />
                  Members ({members.length})
                </div>
                <div className="mt-2 flex gap-1.5">
                  <Input
                    value={inviteUserId}
                    onChange={(e) => setInviteUserId(e.target.value)}
                    placeholder="User ID..."
                    className="h-7 flex-1 text-xs"
                  />
                  <select
                    aria-label="Member role"
                    value={inviteRole}
                    onChange={(e) => setInviteRole(e.target.value)}
                    className="h-7 rounded-md border bg-background px-1.5 text-[11px]"
                  >
                    <option value="developer">developer</option>
                    <option value="team_admin">team_admin</option>
                    <option value="admin">admin</option>
                    <option value="readonly">readonly</option>
                  </select>
                  <Button size="sm" variant="outline" onClick={() => void handleAddMember()} className="h-7 px-2 text-[11px]">
                    Add
                  </Button>
                </div>
                <ul className="mt-2 space-y-1">
                  {members.map((m) => (
                    <li key={m.id} className="flex items-center justify-between rounded border bg-background px-2 py-1 text-[11px]">
                      <span className="font-mono">{m.user_id}</span>
                      <Badge variant="outline" className="text-[9px]">
                        {m.role}
                      </Badge>
                    </li>
                  ))}
                </ul>
              </div>

              <div className="rounded-xl border bg-muted/20 p-3">
                <div className="font-semibold">Teams ({teams.length})</div>
                <div className="mt-2 flex gap-1.5">
                  <Input
                    value={teamName}
                    onChange={(e) => setTeamName(e.target.value)}
                    placeholder="New team name..."
                    className="h-7 flex-1 text-xs"
                  />
                  <Button size="sm" variant="outline" onClick={() => void handleCreateTeam()} className="h-7 px-2 text-[11px]">
                    Create
                  </Button>
                </div>
                <ul className="mt-2 space-y-1">
                  {teams.map((t) => (
                    <li key={t.id} className="flex items-center justify-between rounded border bg-background px-2 py-1 text-[11px]">
                      <span>{t.name}</span>
                      <span className="font-mono text-[10px] text-muted-foreground">{t.slug}</span>
                    </li>
                  ))}
                </ul>
              </div>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
