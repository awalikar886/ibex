import type { RiskLevel } from "@fox/shared-types";

export interface PermissionEvaluation {
  riskLevel: RiskLevel;
  requiresApproval: boolean;
  blocked: boolean;
  reason: string;
}

const CRITICAL_COMMAND_PATTERNS = [
  /:\(\)\s*\{\s*:\|\:&\s*\}/,
  /\brm\s+-rf\s+[/\\~](?:\s|$)/i,
  /\bmkfs\b/i,
  /\bformat\s+[a-z]:/i,
  /\breg\s+delete\b/i,
  /\bshutdown\b/i,
];

const HIGH_COMMAND_PATTERNS = [
  /\brm\s+-rf\b/i,
  /\bdel\s+\/[fsq]/i,
  /\brmdir\s+\/s/i,
  /\bgit\s+reset\s+--hard\b/i,
  /\bgit\s+clean\s+-fd\b/i,
  /\bgit\s+push\s+--force\b/i,
  /\b(?:pnpm|npm|yarn)\s+(?:add|install|remove)\b/i,
  /\bpip\s+install\b/i,
];

const SAFE_READ_TOOLS = new Set([
  "list_files",
  "read_file",
  "search_files",
  "git_status",
  "git_diff",
  "git_log",
  "find_symbol",
  "find_references",
  "get_diagnostics",
  "inspect_definition",
  "inspect_imports",
]);

const CRITICAL_NAMES = new Set([".env", "id_rsa", "id_ed25519", ".npmrc", ".pypirc"]);
const ALLOWED_ENV_TEMPLATES = new Set([".env.example", ".env.sample", ".env.template"]);
const CRITICAL_EXTS = new Set([".pem", ".key", ".p12", ".pfx"]);
const HIGH_PATH_MARKERS = ["package.json", "pnpm-lock.yaml", "tsconfig", "drizzle.config"];

function isSensitiveFilePath(rawTarget: string): boolean {
  const normalized = rawTarget.replace(/\\/g, "/").toLowerCase();
  const base = normalized.split("/").pop() ?? normalized;
  if (ALLOWED_ENV_TEMPLATES.has(base)) return false;
  for (const marker of CRITICAL_NAMES) {
    if (base === marker || base.startsWith(`${marker}.`)) return true;
  }
  const dot = base.lastIndexOf(".");
  if (dot !== -1 && CRITICAL_EXTS.has(base.slice(dot))) return true;
  return false;
}

export function evaluateToolPermission(
  toolName: string,
  args: Record<string, unknown>,
  workspaceAlwaysAllow = new Set<string>(),
): PermissionEvaluation {
  if (SAFE_READ_TOOLS.has(toolName)) {
    return { riskLevel: "SAFE", requiresApproval: false, blocked: false, reason: "Read-only inspection tool" };
  }

  if (toolName === "execute_command" || toolName === "execute_script" || toolName === "start_process") {
    const cmd = String(args.command ?? args.script ?? "").trim();
    for (const pat of CRITICAL_COMMAND_PATTERNS) {
      if (pat.test(cmd)) {
        return {
          riskLevel: "CRITICAL",
          requiresApproval: true,
          blocked: true,
          reason: `Catastrophic command blocked by policy: ${cmd.slice(0, 80)}`,
        };
      }
    }
    for (const pat of HIGH_COMMAND_PATTERNS) {
      if (pat.test(cmd)) {
        return {
          riskLevel: "HIGH",
          requiresApproval: !workspaceAlwaysAllow.has(`cmd:${cmd.split(/\s+/)[0]}`),
          blocked: false,
          reason: `High-impact command requires approval: ${cmd.slice(0, 80)}`,
        };
      }
    }
    return {
      riskLevel: "HIGH",
      requiresApproval: !workspaceAlwaysAllow.has(toolName),
      blocked: false,
      reason: `Shell command execution (${cmd.slice(0, 60)})`,
    };
  }

  if (toolName === "delete_file") {
    const target = String(args.path ?? args.relativePath ?? "");
    return {
      riskLevel: "HIGH",
      requiresApproval: !workspaceAlwaysAllow.has("delete_file"),
      blocked: false,
      reason: `Deleting workspace file: ${target}`,
    };
  }

  if (toolName === "write_file" || toolName === "edit_file") {
    const target = String(args.path ?? args.relativePath ?? "").toLowerCase();
    if (isSensitiveFilePath(target)) {
      return {
        riskLevel: "CRITICAL",
        requiresApproval: true,
        blocked: true,
        reason: `Credential/secret file access is blocked: ${target}`,
      };
    }
    if (HIGH_PATH_MARKERS.some((m) => target.includes(m))) {
      return {
        riskLevel: "HIGH",
        requiresApproval: !workspaceAlwaysAllow.has("modify_config"),
        blocked: false,
        reason: `Configuration file change requires approval: ${target}`,
      };
    }
    return {
      riskLevel: "MODERATE",
      requiresApproval: false,
      blocked: false,
      reason: `Source file modification: ${target}`,
    };
  }

  if (toolName === "git_commit") {
    return {
      riskLevel: "HIGH",
      requiresApproval: !workspaceAlwaysAllow.has("git_commit"),
      blocked: false,
      reason: "Creating a Git commit",
    };
  }

  return { riskLevel: "MODERATE", requiresApproval: false, blocked: false, reason: `Tool ${toolName}` };
}
