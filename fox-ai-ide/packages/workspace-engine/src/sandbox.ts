import fs from "node:fs";
import path from "node:path";

export class WorkspacePathError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "WorkspacePathError";
  }
}

const SENSITIVE_FILES = new Set([".env", "id_rsa", "id_ed25519"]);
const SENSITIVE_EXTS = new Set([".pem", ".key", ".p12", ".pfx"]);

export function isSensitivePath(relPath: string): boolean {
  const base = path.basename(relPath).toLowerCase();
  if ([".env.example", ".env.sample", ".env.template"].includes(base)) {
    return false;
  }
  for (const marker of SENSITIVE_FILES) {
    if (base === marker || base.startsWith(`${marker}.`)) {
      return true;
    }
  }
  return SENSITIVE_EXTS.has(path.extname(base));
}

export class WorkspaceSandbox {
  public readonly rootRealPath: string;

  constructor(rootPath: string) {
    const resolved = path.resolve(rootPath);
    if (!fs.existsSync(resolved) || !fs.statSync(resolved).isDirectory()) {
      throw new WorkspacePathError(`Workspace directory does not exist: ${resolved}`);
    }
    this.rootRealPath = fs.realpathSync(resolved);
  }

  public resolveInside(relativeOrSubpath = "", options?: { allowSensitive?: boolean }): string {
    const clean = relativeOrSubpath.trim();
    if (!clean || clean === "." || clean === "./" || clean === ".\\") {
      return this.rootRealPath;
    }

    const candidate = path.isAbsolute(clean)
      ? path.resolve(clean)
      : path.resolve(this.rootRealPath, clean);

    // Lexical containment check first
    const rel = path.relative(this.rootRealPath, candidate);
    if (rel.startsWith("..") || path.isAbsolute(rel)) {
      throw new WorkspacePathError(`Path escapes workspace boundary: ${relativeOrSubpath}`);
    }

    // Realpath symlink escape check on deepest existing ancestor
    let probe = candidate;
    while (!fs.existsSync(probe)) {
      const parent = path.dirname(probe);
      if (parent === probe) break;
      probe = parent;
    }
    if (fs.existsSync(probe)) {
      const realProbe = fs.realpathSync(probe);
      const realRel = path.relative(this.rootRealPath, realProbe);
      if (realRel.startsWith("..") || path.isAbsolute(realRel)) {
        throw new WorkspacePathError(`Symlink escapes workspace boundary: ${relativeOrSubpath}`);
      }
    }

    const parts = rel.split(path.sep).filter(Boolean);
    if (parts[0] === ".git") {
      throw new WorkspacePathError("Direct access to .git internal metadata is blocked.");
    }
    if (!options?.allowSensitive && isSensitivePath(rel)) {
      throw new WorkspacePathError(`Access to sensitive credential file is blocked: ${rel}`);
    }
    return candidate;
  }

  public toRelativePosix(absPath: string): string {
    return path.relative(this.rootRealPath, absPath).split(path.sep).join("/");
  }
}
