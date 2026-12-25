import { execFile } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { promisify } from "node:util";
import { isSensitivePath, WorkspaceSandbox } from "./sandbox.js";

const execFileAsync = promisify(execFile);

const IGNORED_DIRS = new Set([
  ".git",
  "node_modules",
  ".next",
  ".venv",
  "venv",
  "__pycache__",
  "dist",
  "build",
  "coverage",
]);

export interface FileTreeEntry {
  path: string;
  name: string;
  type: "file" | "dir";
  size?: number;
  depth: number;
}

export function listWorkspaceFiles(
  sandbox: WorkspaceSandbox,
  subpath = "",
  maxDepth = 5,
  maxEntries = 1500,
): { root: string; entries: FileTreeEntry[]; truncated: boolean } {
  const startDir = sandbox.resolveInside(subpath);
  const entries: FileTreeEntry[] = [];
  let truncated = false;

  function walk(dir: string, depth: number): void {
    if (truncated || depth > maxDepth) return;
    const dirents = fs.readdirSync(dir, { withFileTypes: true }).sort((a, b) => a.name.localeCompare(b.name));
    for (const d of dirents) {
      if (d.isSymbolicLink()) continue; // Do not follow symlinks during automatic scan
      if (d.isDirectory()) {
        if (IGNORED_DIRS.has(d.name)) continue;
        const abs = path.join(dir, d.name);
        entries.push({ path: sandbox.toRelativePosix(abs), name: d.name, type: "dir", depth });
        if (entries.length >= maxEntries) {
          truncated = true;
          return;
        }
        walk(abs, depth + 1);
      } else if (d.isFile()) {
        const abs = path.join(dir, d.name);
        const rel = sandbox.toRelativePosix(abs);
        if (isSensitivePath(rel)) continue;
        const size = fs.statSync(abs).size;
        entries.push({ path: rel, name: d.name, type: "file", size, depth });
        if (entries.length >= maxEntries) {
          truncated = true;
          return;
        }
      }
    }
  }

  walk(startDir, 1);
  return { root: sandbox.rootRealPath, entries, truncated };
}

export function readWorkspaceFile(
  sandbox: WorkspaceSandbox,
  relPath: string,
  startLine?: number,
  endLine?: number,
): { path: string; content: string; totalLines: number } {
  const target = sandbox.resolveInside(relPath);
  if (!fs.existsSync(target) || !fs.statSync(target).isFile()) {
    throw new Error(`File not found: ${relPath}`);
  }
  const buf = fs.readFileSync(target);
  if (buf.subarray(0, 4096).includes(0)) {
    throw new Error(`Binary file cannot be read as UTF-8 text: ${relPath}`);
  }
  const text = buf.toString("utf8");
  const lines = text.split(/\r?\n/);
  if (startLine || endLine) {
    const s = Math.max(1, startLine ?? 1);
    const e = Math.min(lines.length, endLine ?? lines.length);
    return {
      path: sandbox.toRelativePosix(target),
      content: lines.slice(s - 1, e).join("\n"),
      totalLines: lines.length,
    };
  }
  return { path: sandbox.toRelativePosix(target), content: text, totalLines: lines.length };
}

export function writeWorkspaceFile(
  sandbox: WorkspaceSandbox,
  relPath: string,
  content: string,
): { path: string; created: boolean; bytesWritten: number } {
  const target = sandbox.resolveInside(relPath);
  const existed = fs.existsSync(target);
  fs.mkdirSync(path.dirname(target), { recursive: true });
  fs.writeFileSync(target, content, "utf8");
  return {
    path: sandbox.toRelativePosix(target),
    created: !existed,
    bytesWritten: Buffer.byteLength(content, "utf8"),
  };
}

export function editWorkspaceFile(
  sandbox: WorkspaceSandbox,
  relPath: string,
  targetText: string,
  replacementText: string,
): { path: string; replaced: boolean } {
  const target = sandbox.resolveInside(relPath);
  if (!fs.existsSync(target)) {
    throw new Error(`File not found: ${relPath}`);
  }
  if (!targetText) {
    throw new Error("targetText must not be empty");
  }
  const current = fs.readFileSync(target, "utf8");
  const first = current.indexOf(targetText);
  if (first === -1) {
    throw new Error(`Target snippet not found in ${relPath}`);
  }
  if (current.indexOf(targetText, first + targetText.length) !== -1) {
    throw new Error(`Target snippet matched multiple locations in ${relPath}; provide more context`);
  }
  const next = current.slice(0, first) + replacementText + current.slice(first + targetText.length);
  fs.writeFileSync(target, next, "utf8");
  return { path: sandbox.toRelativePosix(target), replaced: true };
}

export function searchWorkspaceFiles(
  sandbox: WorkspaceSandbox,
  query: string,
  maxResults = 100,
): { file: string; line: number; text: string }[] {
  const needle = query.toLowerCase();
  if (!needle) return [];
  const tree = listWorkspaceFiles(sandbox, "", 6, 1500);
  const hits: { file: string; line: number; text: string }[] = [];
  for (const entry of tree.entries) {
    if (entry.type !== "file" || (entry.size ?? 0) > 256_000) continue;
    try {
      const { content } = readWorkspaceFile(sandbox, entry.path);
      const lines = content.split(/\r?\n/);
      for (let i = 0; i < lines.length; i++) {
        if (lines[i].toLowerCase().includes(needle)) {
          hits.push({ file: entry.path, line: i + 1, text: lines[i].trim().slice(0, 220) });
          if (hits.length >= maxResults) return hits;
        }
      }
    } catch {
      // skip unreadable/binary
    }
  }
  return hits;
}

export async function getWorkspaceGitStatus(
  sandbox: WorkspaceSandbox,
): Promise<{ isGitRepo: boolean; branch: string | null; files: { status: string; path: string }[] }> {
  try {
    const { stdout } = await execFileAsync("git", ["status", "--porcelain=v1", "-b"], {
      cwd: sandbox.rootRealPath,
      timeout: 8000,
    });
    const lines = stdout.split(/\r?\n/).filter(Boolean);
    let branch: string | null = null;
    const files: { status: string; path: string }[] = [];
    for (const line of lines) {
      if (line.startsWith("## ")) {
        branch = line.slice(3).split("...")[0].trim();
      } else if (line.length >= 4) {
        files.push({ status: line.slice(0, 2), path: line.slice(3).trim() });
      }
    }
    return { isGitRepo: true, branch, files };
  } catch {
    return { isGitRepo: false, branch: null, files: [] };
  }
}

export async function getWorkspaceGitDiff(
  sandbox: WorkspaceSandbox,
  filePath?: string,
): Promise<{ isGitRepo: boolean; diff: string }> {
  try {
    const args = ["diff"];
    if (filePath) {
      sandbox.resolveInside(filePath);
      args.push("--", filePath);
    }
    const { stdout } = await execFileAsync("git", args, {
      cwd: sandbox.rootRealPath,
      timeout: 10000,
      maxBuffer: 2 * 1024 * 1024,
    });
    return { isGitRepo: true, diff: stdout };
  } catch {
    return { isGitRepo: false, diff: "" };
  }
}
