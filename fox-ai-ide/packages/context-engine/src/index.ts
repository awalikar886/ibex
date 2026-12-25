import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import ts from "typescript";
import { listWorkspaceFiles, readWorkspaceFile, WorkspaceSandbox } from "@fox/workspace-engine";

export interface CodeSymbol {
  name: string;
  kind: "function" | "class" | "interface" | "type" | "variable" | "method";
  filePath: string;
  line: number;
  signature: string;
}

export interface IndexedFile {
  filePath: string;
  hash: string;
  mtimeMs: number;
  language: string;
  symbols: CodeSymbol[];
  imports: string[];
  resolvedImports: string[];
  vector: number[];
  content: string;
}

const VEC_DIM = 96;

export function tokenizeIdentifiers(text: string): string[] {
  const raw = text.match(/[A-Za-z_][A-Za-z0-9_]*|\d+/g) ?? [];
  const out: string[] = [];
  for (const part of raw) {
    const pieces = part
      .replace(/([a-z0-9])([A-Z])/g, "$1_$2")
      .toLowerCase()
      .split("_");
    for (const p of pieces) {
      if (p.length >= 2) out.push(p);
    }
  }
  return out;
}

export function buildSemanticVector(text: string): number[] {
  const vec = new Array<number>(VEC_DIM).fill(0);
  const tokens = tokenizeIdentifiers(text);
  if (tokens.length === 0) return vec;
  for (const tok of tokens) {
    const h = crypto.createHash("sha256").update(tok).digest();
    vec[h.readUInt32LE(0) % VEC_DIM] += 1;
    if (tok.length >= 4) {
      for (let i = 0; i <= tok.length - 3; i++) {
        const g = crypto.createHash("sha256").update(tok.slice(i, i + 3)).digest();
        vec[g.readUInt32LE(0) % VEC_DIM] += 0.3;
      }
    }
  }
  const norm = Math.sqrt(vec.reduce((sum, v) => sum + v * v, 0));
  return norm > 0 ? vec.map((v) => v / norm) : vec;
}

export function cosineSim(a: number[], b: number[]): number {
  let dot = 0;
  for (let i = 0; i < Math.min(a.length, b.length); i++) dot += a[i] * b[i];
  return Math.max(0, Math.min(1, dot));
}

function parseTypeScriptAst(filePath: string, content: string): { symbols: CodeSymbol[]; imports: string[] } {
  const sf = ts.createSourceFile(filePath, content, ts.ScriptTarget.Latest, true);
  const symbols: CodeSymbol[] = [];
  const imports: string[] = [];

  function visit(node: ts.Node): void {
    const line = sf.getLineAndCharacterOfPosition(node.getStart(sf)).line + 1;
    if (ts.isImportDeclaration(node) && ts.isStringLiteral(node.moduleSpecifier)) {
      imports.push(node.moduleSpecifier.text);
    } else if (ts.isFunctionDeclaration(node) && node.name) {
      symbols.push({
        name: node.name.text,
        kind: "function",
        filePath,
        line,
        signature: `function ${node.name.text}(${node.parameters.map((p) => p.name.getText(sf)).join(", ")})`,
      });
    } else if (ts.isClassDeclaration(node) && node.name) {
      symbols.push({ name: node.name.text, kind: "class", filePath, line, signature: `class ${node.name.text}` });
    } else if (ts.isInterfaceDeclaration(node)) {
      symbols.push({ name: node.name.text, kind: "interface", filePath, line, signature: `interface ${node.name.text}` });
    } else if (ts.isTypeAliasDeclaration(node)) {
      symbols.push({ name: node.name.text, kind: "type", filePath, line, signature: `type ${node.name.text}` });
    } else if (ts.isVariableStatement(node)) {
      for (const decl of node.declarationList.declarations) {
        if (ts.isIdentifier(decl.name)) {
          symbols.push({ name: decl.name.text, kind: "variable", filePath, line, signature: `const ${decl.name.text}` });
        }
      }
    }
    ts.forEachChild(node, visit);
  }

  visit(sf);
  return { symbols, imports };
}

export class ProjectContextEngine {
  private readonly files = new Map<string, IndexedFile>();
  private readonly reverseDeps = new Map<string, Set<string>>();

  constructor(private readonly sandbox: WorkspaceSandbox) {}

  public indexWorkspace(): { totalFiles: number; updatedFiles: number; symbolCount: number } {
    const tree = listWorkspaceFiles(this.sandbox, "", 7, 2500);
    const active = new Set<string>();
    let updatedFiles = 0;

    for (const entry of tree.entries) {
      if (entry.type !== "file" || (entry.size ?? 0) > 250_000) continue;
      const ext = path.extname(entry.name).toLowerCase();
      if (![".ts", ".tsx", ".js", ".jsx", ".mjs", ".py", ".json", ".md", ".sql", ".css"].includes(ext)) continue;
      active.add(entry.path);

      const abs = this.sandbox.resolveInside(entry.path);
      const stat = fs.statSync(abs);
      const prev = this.files.get(entry.path);
      const { content } = readWorkspaceFile(this.sandbox, entry.path);
      const hash = crypto.createHash("sha256").update(content).digest("hex");
      if (prev && prev.hash === hash) continue;

      let parsed = { symbols: [] as CodeSymbol[], imports: [] as string[] };
      if ([".ts", ".tsx", ".js", ".jsx", ".mjs"].includes(ext)) {
        parsed = parseTypeScriptAst(entry.path, content);
      }

      this.files.set(entry.path, {
        filePath: entry.path,
        hash,
        mtimeMs: stat.mtimeMs,
        language: ext.slice(1),
        symbols: parsed.symbols,
        imports: parsed.imports,
        resolvedImports: [],
        vector: buildSemanticVector(`${entry.path}\n${parsed.symbols.map((s) => s.signature).join("\n")}\n${content.slice(0, 8000)}`),
        content,
      });
      updatedFiles += 1;
    }

    for (const stale of this.files.keys()) {
      if (!active.has(stale)) this.files.delete(stale);
    }

    // Resolve relative TypeScript/JS imports and build reverse dependency graph
    this.reverseDeps.clear();
    const allPaths = new Set(this.files.keys());
    for (const f of this.files.values()) {
      const resolved: string[] = [];
      const dir = path.posix.dirname(f.filePath);
      for (const spec of f.imports) {
        if (!spec.startsWith(".")) continue;
        const base = path.posix.normalize(path.posix.join(dir, spec)).replace(/\.(js|mjs)$/, "");
        const candidates = [base, `${base}.ts`, `${base}.tsx`, `${base}.js`, `${base}.jsx`, `${base}/index.ts`];
        const hit = candidates.find((c) => allPaths.has(c) && c !== f.filePath);
        if (hit && !resolved.includes(hit)) {
          resolved.push(hit);
          if (!this.reverseDeps.has(hit)) this.reverseDeps.set(hit, new Set());
          this.reverseDeps.get(hit)!.add(f.filePath);
        }
      }
      f.resolvedImports = resolved;
    }

    const symbolCount = Array.from(this.files.values()).reduce((sum, f) => sum + f.symbols.length, 0);
    return { totalFiles: this.files.size, updatedFiles, symbolCount };
  }

  public findSymbol(name: string): CodeSymbol[] {
    const q = name.toLowerCase();
    const matches: CodeSymbol[] = [];
    for (const f of this.files.values()) {
      for (const s of f.symbols) {
        if (s.name.toLowerCase().includes(q)) matches.push(s);
      }
    }
    return matches;
  }

  public inspectImports(filePath: string): { imports: string[]; importedBy: string[] } {
    const f = this.files.get(filePath);
    return {
      imports: f?.resolvedImports ?? [],
      importedBy: Array.from(this.reverseDeps.get(filePath) ?? []),
    };
  }

  /**
   * Hybrid retrieval per Section 7:
   * 35% Keyword/Filename/Symbol + 30% Semantic + 20% Dependency + 15% Freshness & Task Relevance
   */
  public retrieveContext(
    query: string,
    options?: { focusFiles?: string[]; tokenBudget?: number; topK?: number },
  ): {
    includedFiles: string[];
    tokensUsed: number;
    hits: { filePath: string; score: number; breakdown: Record<string, number>; excerpt: string }[];
  } {
    const tokenBudget = options?.tokenBudget ?? 6000;
    const topK = options?.topK ?? 10;
    const focus = new Set(options?.focusFiles ?? []);
    const qTokens = new Set(tokenizeIdentifiers(query));
    const qLower = query.toLowerCase();
    const qVec = buildSemanticVector(query);

    const mtimes = Array.from(this.files.values()).map((f) => f.mtimeMs);
    const minM = mtimes.length ? Math.min(...mtimes) : 0;
    const maxM = mtimes.length ? Math.max(...mtimes) : 1;

    // Seed files & 1-hop dependencies
    const depNeighbors = new Set<string>();
    for (const ff of focus) {
      for (const imp of this.files.get(ff)?.resolvedImports ?? []) depNeighbors.add(imp);
      for (const rev of this.reverseDeps.get(ff) ?? []) depNeighbors.add(rev);
    }

    const rawScores: {
      f: IndexedFile;
      kw: number;
      sem: number;
      dep: number;
      fresh: number;
    }[] = [];

    for (const f of this.files.values()) {
      const lower = f.content.toLowerCase();
      let kw = 0;
      if (qLower.includes(path.basename(f.filePath).toLowerCase())) kw += 4;
      for (const t of qTokens) {
        if (f.filePath.toLowerCase().includes(t)) kw += 1.5;
        if (lower.includes(t)) kw += 1.0;
      }
      for (const sym of f.symbols) {
        const sn = sym.name.toLowerCase();
        if (qLower.includes(sn) || qTokens.has(sn)) kw += 2.5;
      }

      const sem = cosineSim(qVec, f.vector);
      const dep = focus.has(f.filePath) ? 1.0 : depNeighbors.has(f.filePath) ? 0.7 : 0;
      const fresh = maxM > minM ? (f.mtimeMs - minM) / (maxM - minM) : 0.5;
      rawScores.push({ f, kw, sem, dep, fresh });
    }

    const maxKw = Math.max(1e-6, ...rawScores.map((r) => r.kw));
    const maxSem = Math.max(1e-6, ...rawScores.map((r) => r.sem));

    const ranked = rawScores
      .map((r) => {
        const kwN = r.kw / maxKw;
        const semN = r.sem / maxSem;
        const score = 0.35 * kwN + 0.30 * semN + 0.20 * r.dep + 0.15 * r.fresh;
        return {
          filePath: r.f.filePath,
          score,
          breakdown: { keyword: kwN, semantic: semN, dependency: r.dep, freshness: r.fresh },
          excerpt: r.f.content.slice(0, 2400),
        };
      })
      .filter((r) => r.score > 0.1)
      .sort((a, b) => b.score - a.score);

    const selected: typeof ranked = [];
    let tokensUsed = 0;
    for (const item of ranked) {
      if (selected.length >= topK) break;
      const est = Math.max(20, Math.ceil(item.excerpt.length / 4));
      if (tokensUsed + est > tokenBudget && selected.length > 0) continue;
      selected.push(item);
      tokensUsed += est;
    }

    return {
      includedFiles: selected.map((s) => s.filePath),
      tokensUsed,
      hits: selected,
    };
  }
}
