import fs from "node:fs";
import ts from "typescript";
import { getWorkspaceGitDiff, readWorkspaceFile, WorkspaceSandbox } from "@fox/workspace-engine";

export interface VerificationCheck {
  name: string;
  passed: boolean;
  detail: string;
}

export interface VerificationReport {
  passed: boolean;
  checks: VerificationCheck[];
  failures: string[];
  diffPreview: string;
}

export function validateFileSyntax(relPath: string, content: string): { valid: boolean; error?: string } {
  const lower = relPath.toLowerCase();
  if (lower.endsWith(".json")) {
    try {
      JSON.parse(content);
      return { valid: true };
    } catch (err) {
      return { valid: false, error: `Invalid JSON: ${String(err)}` };
    }
  }
  if ([".ts", ".tsx", ".js", ".jsx", ".mjs"].some((ext) => lower.endsWith(ext))) {
    const res = ts.transpileModule(content, {
      fileName: relPath,
      reportDiagnostics: true,
      compilerOptions: { jsx: ts.JsxEmit.ReactJSX, target: ts.ScriptTarget.ES2023 },
    });
    const errs = (res.diagnostics ?? []).filter((d) => d.category === ts.DiagnosticCategory.Error);
    if (errs.length > 0) {
      const msg = ts.flattenDiagnosticMessageText(errs[0].messageText, "\n");
      return { valid: false, error: `${relPath}: ${msg}` };
    }
  }
  return { valid: true };
}

export async function verifyWorkspaceChanges(params: {
  sandbox: WorkspaceSandbox;
  changedFiles: string[];
  runCommand?: (cmd: string) => Promise<{ exitCode: number; stdout: string; stderr: string }>;
  testCommand?: string;
}): Promise<VerificationReport> {
  const checks: VerificationCheck[] = [];
  const failures: string[] = [];

  for (const rel of params.changedFiles) {
    const abs = params.sandbox.resolveInside(rel);
    const exists = fs.existsSync(abs);
    checks.push({ name: `file_exists:${rel}`, passed: exists, detail: exists ? "present" : "missing" });
    if (!exists) {
      failures.push(`Expected file missing: ${rel}`);
      continue;
    }
    const { content } = readWorkspaceFile(params.sandbox, rel);
    const syn = validateFileSyntax(rel, content);
    checks.push({ name: `syntax:${rel}`, passed: syn.valid, detail: syn.valid ? "valid" : (syn.error ?? "error") });
    if (!syn.valid) failures.push(syn.error ?? `Syntax invalid in ${rel}`);
  }

  if (params.runCommand && params.testCommand) {
    const res = await params.runCommand(params.testCommand);
    const ok = res.exitCode === 0;
    checks.push({ name: `command:${params.testCommand}`, passed: ok, detail: ok ? "exit 0" : `exit ${res.exitCode}` });
    if (!ok) {
      failures.push((res.stderr || res.stdout || `Command failed (${res.exitCode})`).slice(0, 1200));
    }
  }

  const gitDiff = await getWorkspaceGitDiff(params.sandbox);
  checks.push({ name: "git_diff_inspect", passed: true, detail: `${gitDiff.diff.length} chars` });

  return {
    passed: failures.length === 0,
    checks,
    failures,
    diffPreview: gitDiff.diff.slice(0, 8000),
  };
}

export function diagnoseVerificationFailure(report: VerificationReport): {
  summary: string;
  affectedFiles: string[];
  repairAction: string;
} {
  const joined = report.failures.join("\n");
  const affected = new Set<string>();
  const fileMatch = joined.matchAll(/([A-Za-z0-9_./\\-]+\.(?:tsx?|jsx?|json|py|sql))/g);
  for (const m of fileMatch) affected.add(m[1].replace(/\\/g, "/"));
  return {
    summary: report.failures[0] ?? "Verification failure",
    affectedFiles: Array.from(affected),
    repairAction: "Inspect affected file diagnostics and apply minimal targeted repair.",
  };
}
