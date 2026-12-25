export type ExtensionCategory =
  | "agent"
  | "tool"
  | "provider"
  | "code_analysis"
  | "testing"
  | "documentation"
  | "database"
  | "devops"
  | "browser"
  | "research"
  | "workflow"
  | "ui";

export type ExtensionPermission =
  | "workspace:read"
  | "workspace:write"
  | "terminal:exec"
  | "network:egress"
  | "secrets:read"
  | "deployment:trigger"
  | "browser:control"
  | "memory:read"
  | "memory:write"
  | "mcp:tool"
  | "ui:panel";

export type ExecutionEnvironment =
  | "python_sandbox"
  | "node_sandbox"
  | "browser_sandbox"
  | "remote_mcp";

export type ExtensionRiskLevel = "low" | "medium" | "high";

export interface ResourceLimits {
  max_memory_mb: number;
  max_timeout_seconds: number;
  max_cpu_seconds: number;
  max_network_requests: number;
}

export interface CompatibilitySpec {
  min_ibex_version: string;
  supported_os: ("windows" | "linux" | "macos")[];
}

export interface ExtensionIntegrity {
  sha256?: string;
  signature?: string;
}

export interface IbexExtensionManifest {
  extension_id: string;
  name: string;
  publisher: string;
  version: string;
  category: ExtensionCategory;
  description: string;
  entrypoint: string;
  capabilities: string[];
  dependencies?: string[];
  config_schema?: Record<string, unknown>;
  permissions: ExtensionPermission[];
  execution_environment: ExecutionEnvironment;
  resource_limits: ResourceLimits;
  compatibility: CompatibilitySpec;
  documentation?: string;
  integrity?: ExtensionIntegrity;
}

export interface ManifestValidationResult {
  valid: boolean;
  errors: string[];
  risk_level: ExtensionRiskLevel;
  requires_approval: boolean;
}

const ID_RE = /^[a-z0-9][a-z0-9._-]{2,80}$/;
const SEMVER_RE = /^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-[A-Za-z0-9.-]+)?$/;
const HIGH_RISK_PERMISSIONS = new Set<ExtensionPermission>([
  "terminal:exec",
  "network:egress",
  "secrets:read",
  "deployment:trigger",
]);
const MEDIUM_RISK_PERMISSIONS = new Set<ExtensionPermission>([
  "workspace:write",
  "browser:control",
  "memory:write",
  "mcp:tool",
]);

export function classifyManifestRisk(permissions: ExtensionPermission[]): {
  risk_level: ExtensionRiskLevel;
  requires_approval: boolean;
} {
  if (permissions.some((p) => HIGH_RISK_PERMISSIONS.has(p))) {
    return { risk_level: "high", requires_approval: true };
  }
  if (permissions.some((p) => MEDIUM_RISK_PERMISSIONS.has(p))) {
    return { risk_level: "medium", requires_approval: false };
  }
  return { risk_level: "low", requires_approval: false };
}

export function validateExtensionManifest(manifest: IbexExtensionManifest): ManifestValidationResult {
  const errors: string[] = [];
  if (!ID_RE.test(manifest.extension_id || "")) {
    errors.push("Invalid extension_id format (use lowercase alphanumeric, dots, dashes, underscores).");
  }
  if (!manifest.name?.trim()) errors.push("name is required.");
  if (!manifest.publisher?.trim()) errors.push("publisher is required.");
  if (!SEMVER_RE.test(manifest.version || "")) {
    errors.push("version must follow SemVer MAJOR.MINOR.PATCH.");
  }
  if (!manifest.entrypoint || manifest.entrypoint.includes("..") || manifest.entrypoint.startsWith("/")) {
    errors.push("entrypoint must be a safe workspace-relative path.");
  }
  if (manifest.resource_limits.max_memory_mb <= 0 || manifest.resource_limits.max_memory_mb > 4096) {
    errors.push("resource_limits.max_memory_mb must be between 1 and 4096.");
  }
  if (manifest.resource_limits.max_timeout_seconds <= 0 || manifest.resource_limits.max_timeout_seconds > 600) {
    errors.push("resource_limits.max_timeout_seconds must be between 1 and 600.");
  }
  const { risk_level, requires_approval } = classifyManifestRisk(manifest.permissions || []);
  return {
    valid: errors.length === 0,
    errors,
    risk_level,
    requires_approval,
  };
}

export function defineExtension(manifest: IbexExtensionManifest): IbexExtensionManifest {
  const check = validateExtensionManifest(manifest);
  if (!check.valid) {
    throw new Error(`Invalid Ibex extension manifest: ${check.errors.join("; ")}`);
  }
  return manifest;
}
