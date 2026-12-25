"""Static Application Security Testing (SAST), Secret Detection, and Infrastructure (IaC) Analysis Engine."""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
import hashlib
from pathlib import Path
import re
import time
from typing import Any

from hermes.security.risk_scoring import score_security_finding

_SKIP_DIRS = {
    ".git",
    "node_modules",
    ".next",
    ".venv",
    "venv",
    "__pycache__",
    "dist",
    "build",
    "coverage",
    ".pytest_cache",
}
_TEST_PATH_HINTS = ("/tests/", "\\tests\\", ".test.", "_test.", "test_")

_SECRET_SIGNATURES: tuple[tuple[str, str, re.Pattern[str], str], ...] = (
    ("SEC-001", "Hardcoded OpenAI/OpenRouter-style API Key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"), "CWE-798"),
    ("SEC-002", "Hardcoded Google AI API Key", re.compile(r"\bAIza[0-9A-Za-z_-]{25,}\b"), "CWE-798"),
    ("SEC-003", "Hardcoded Groq API Key", re.compile(r"\bgsk_[A-Za-z0-9_-]{20,}\b"), "CWE-798"),
    ("SEC-004", "Hardcoded GitHub Personal Access Token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"), "CWE-798"),
    ("SEC-005", "Embedded Private Key Material", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"), "CWE-321"),
    (
        "SEC-006",
        "Hardcoded Database Connection Credential",
        re.compile(r"(?i)\b(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?):\/\/[^:\s\"']+?:[^@\s\"']{4,}@"),
        "CWE-798",
    ),
)

_JS_TS_RULES: tuple[tuple[str, str, str, str, str, re.Pattern[str], str], ...] = (
    (
        "JS-001",
        "DOM XSS via dangerouslySetInnerHTML / innerHTML",
        "xss",
        "high",
        "CWE-79",
        re.compile(r"(?:dangerouslySetInnerHTML\s*=\s*\{\{|\.innerHTML\s*=)"),
        "Sanitize HTML with DOMPurify before rendering or render structured React JSX instead.",
    ),
    (
        "JS-002",
        "Dynamic JavaScript Evaluation (eval / new Function)",
        "code_injection",
        "critical",
        "CWE-95",
        re.compile(r"\b(?:eval|new\s+Function)\s*\("),
        "Replace dynamic code evaluation with strict JSON parsing or explicit dispatch tables.",
    ),
    (
        "JS-003",
        "Potential OS Command Injection via child_process.exec",
        "command_injection",
        "high",
        "CWE-78",
        re.compile(r"\bchild_process\.exec(?:Sync)?\s*\("),
        "Use execFile / spawn with argument arrays and shell=false.",
    ),
    (
        "JS-004",
        "Dynamic Template SQL Concatenation",
        "sql_injection",
        "high",
        "CWE-89",
        re.compile(r"(?i)(?:SELECT|INSERT|UPDATE|DELETE)\b[^`]*\$\{[^}]+\}"),
        "Use parameterized SQL bindings ($1, ?) or ORM query builders.",
    ),
    (
        "JS-005",
        "Weak Crypto Algorithm (MD5 / SHA1)",
        "weak_crypto",
        "medium",
        "CWE-327",
        re.compile(r"createHash\s*\(\s*['\"](?:md5|sha1)['\"]\s*\)"),
        "Use SHA-256 for integrity digests and PBKDF2/Argon2 for password storage.",
    ),
)


@dataclass
class SASTFinding:
    finding_key: str
    rule_id: str
    engine: str  # sast | secret | iac
    category: str
    severity: str
    risk_score: float
    cwe_id: str
    owasp_ref: str
    file_path: str
    line_number: int
    title: str
    description: str
    remediation: str
    confidence: float
    code_excerpt: str = ""
    taint_flow: str | None = None
    risk_explanation: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "finding_key": self.finding_key,
            "rule_id": self.rule_id,
            "engine": self.engine,
            "category": self.category,
            "severity": self.severity,
            "risk_score": self.risk_score,
            "cwe_id": self.cwe_id,
            "owasp_ref": self.owasp_ref,
            "file_path": self.file_path,
            "line_number": self.line_number,
            "title": self.title,
            "description": self.description,
            "remediation": self.remediation,
            "confidence": round(self.confidence, 2),
            "code_excerpt": self.code_excerpt[:180],
            "taint_flow": self.taint_flow,
            "risk_explanation": self.risk_explanation,
        }


class _PythonTaintAndRuleVisitor(ast.NodeVisitor):
    """Performs AST data-flow taint checks and unsafe API sink detection per function."""

    def __init__(self, rel_path: str, lines: list[str], *, is_test_file: bool) -> None:
        self.rel_path = rel_path
        self.lines = lines
        self.is_test_file = is_test_file
        self.findings: list[SASTFinding] = []
        self._tainted_vars: set[str] = set()
        self._dynamic_sql_vars: set[str] = set()

    def _excerpt(self, lineno: int) -> str:
        if 1 <= lineno <= len(self.lines):
            return self.lines[lineno - 1].strip()
        return ""

    def _add(
        self,
        *,
        rule_id: str,
        category: str,
        severity: str,
        cwe_id: str,
        owasp_ref: str,
        lineno: int,
        title: str,
        description: str,
        remediation: str,
        confidence: float = 0.9,
        taint_flow: str | None = None,
    ) -> None:
        eff_conf = max(0.45, confidence - (0.35 if self.is_test_file else 0.0))
        breakdown = score_security_finding(
            severity=severity,
            exploitability=0.92 if taint_flow else 0.78,
            exposure="api_endpoint" if "router" in self.rel_path or "route" in self.rel_path else "workspace_code",
            confidence=eff_conf,
        )
        key_raw = f"{rule_id}:{self.rel_path}:{lineno}:{title}"
        self.findings.append(
            SASTFinding(
                finding_key=hashlib.sha256(key_raw.encode("utf-8")).hexdigest()[:24],
                rule_id=rule_id,
                engine="sast",
                category=category,
                severity=severity,
                risk_score=breakdown.risk_score,
                cwe_id=cwe_id,
                owasp_ref=owasp_ref,
                file_path=self.rel_path,
                line_number=lineno,
                title=title,
                description=description,
                remediation=remediation,
                confidence=eff_conf,
                code_excerpt=self._excerpt(lineno),
                taint_flow=taint_flow,
                risk_explanation=breakdown.explanation,
            )
        )

    def _expr_uses_taint(self, node: ast.AST) -> str | None:
        for child in ast.walk(node):
            if isinstance(child, ast.Name) and child.id in self._tainted_vars:
                return child.id
        return None

    def _expr_is_dynamic_string(self, node: ast.AST) -> bool:
        if isinstance(node, ast.JoinedStr):
            return bool(node.values)
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Mod)):
            return True
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "format":
            return True
        return False

    def visit_FunctionDef(self, node: ast.FunctionDef) -> Any:
        saved = set(self._tainted_vars)
        saved_sql = set(self._dynamic_sql_vars)
        self._tainted_vars = {arg.arg for arg in node.args.args if arg.arg not in ("self", "cls")}
        self._dynamic_sql_vars = set()
        self.generic_visit(node)
        self._tainted_vars = saved
        self._dynamic_sql_vars = saved_sql

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> Any:
        saved = set(self._tainted_vars)
        saved_sql = set(self._dynamic_sql_vars)
        self._tainted_vars = {arg.arg for arg in node.args.args if arg.arg not in ("self", "cls")}
        self._dynamic_sql_vars = set()
        self.generic_visit(node)
        self._tainted_vars = saved
        self._dynamic_sql_vars = saved_sql

    def visit_Assign(self, node: ast.Assign) -> Any:
        tainted_src = self._expr_uses_taint(node.value)
        is_dyn = self._expr_is_dynamic_string(node.value)
        for tgt in node.targets:
            if isinstance(tgt, ast.Name):
                if tainted_src:
                    self._tainted_vars.add(tgt.id)
                if is_dyn:
                    self._dynamic_sql_vars.add(tgt.id)
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> Any:
        func_name = ""
        if isinstance(node.func, ast.Name):
            func_name = node.func.id
        elif isinstance(node.func, ast.Attribute):
            if isinstance(node.func.value, ast.Name):
                func_name = f"{node.func.value.id}.{node.func.attr}"
            else:
                func_name = node.func.attr

        # 1. Dynamic code execution
        if func_name in ("eval", "exec"):
            taint = self._expr_uses_taint(node.args[0]) if node.args else None
            self._add(
                rule_id="PY-001",
                category="code_injection",
                severity="critical" if taint else "high",
                cwe_id="CWE-95",
                owasp_ref="A03:2021",
                lineno=node.lineno,
                title=f"Unsafe dynamic code execution via {func_name}()",
                description=f"Calling `{func_name}()` can execute arbitrary code if reachable by untrusted inputs.",
                remediation="Use ast.literal_eval() for literals or replace with an explicit parser.",
                confidence=0.95,
                taint_flow=f"parameter `{taint}` -> `{func_name}()`" if taint else None,
            )

        # 2. Subprocess / os.system command injection
        if func_name in ("os.system", "os.popen"):
            taint = self._expr_uses_taint(node.args[0]) if node.args else None
            self._add(
                rule_id="PY-002",
                category="command_injection",
                severity="critical" if taint else "high",
                cwe_id="CWE-78",
                owasp_ref="A03:2021",
                lineno=node.lineno,
                title=f"Shell command execution via {func_name}",
                description=f"`{func_name}` invokes a system shell and is vulnerable to command injection.",
                remediation="Use subprocess.run([...], shell=False) with an explicit executable allowlist.",
                confidence=0.95,
                taint_flow=f"parameter `{taint}` -> `{func_name}`" if taint else None,
            )

        if func_name.startswith("subprocess.") and any(
            kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True for kw in node.keywords
        ):
            taint = self._expr_uses_taint(node.args[0]) if node.args else None
            self._add(
                rule_id="PY-003",
                category="command_injection",
                severity="critical" if taint else "high",
                cwe_id="CWE-78",
                owasp_ref="A03:2021",
                lineno=node.lineno,
                title="subprocess invoked with shell=True",
                description="Enabling `shell=True` allows shell metacharacter injection when any argument is dynamic.",
                remediation="Pass argument list directly with `shell=False`.",
                confidence=0.94,
                taint_flow=f"parameter `{taint}` -> `subprocess(..., shell=True)`" if taint else None,
            )

        # 3. Insecure deserialization (pickle / unsafe yaml.load)
        if func_name in ("pickle.loads", "pickle.load", "marshal.loads"):
            self._add(
                rule_id="PY-004",
                category="insecure_deserialization",
                severity="high",
                cwe_id="CWE-502",
                owasp_ref="A08:2021",
                lineno=node.lineno,
                title=f"Unsafe binary deserialization via {func_name}",
                description="Deserializing untrusted pickle/marshal payloads leads directly to remote code execution.",
                remediation="Use JSON, Pydantic validation, or msgpack instead of pickle.",
                confidence=0.92,
            )

        if func_name == "yaml.load":
            has_safe_loader = any(
                kw.arg == "Loader" and isinstance(kw.value, (ast.Attribute, ast.Name)) and "Safe" in ast.dump(kw.value)
                for kw in node.keywords
            )
            if not has_safe_loader:
                self._add(
                    rule_id="PY-005",
                    category="insecure_deserialization",
                    severity="high",
                    cwe_id="CWE-502",
                    owasp_ref="A08:2021",
                    lineno=node.lineno,
                    title="yaml.load() called without SafeLoader",
                    description="Unsafe YAML loaders can instantiate arbitrary Python objects.",
                    remediation="Use `yaml.safe_load(...)`.",
                    confidence=0.93,
                )

        # 4. SQL Injection via dynamic cursor.execute / text()
        if func_name.endswith(".execute") or func_name in ("cursor.execute", "conn.execute", "session.execute"):
            arg0 = node.args[0] if node.args else None
            is_dyn_arg = bool(
                arg0 is not None
                and (
                    self._expr_is_dynamic_string(arg0)
                    or (isinstance(arg0, ast.Name) and arg0.id in self._dynamic_sql_vars)
                )
            )
            if is_dyn_arg and arg0 is not None:
                taint = self._expr_uses_taint(arg0)
                self._add(
                    rule_id="PY-006",
                    category="sql_injection",
                    severity="critical" if taint else "high",
                    cwe_id="CWE-89",
                    owasp_ref="A03:2021",
                    lineno=node.lineno,
                    title="SQL query built via string interpolation/concatenation",
                    description="Building SQL statements with f-strings, `%`, or `+` enables SQL injection.",
                    remediation="Pass bound parameters via SQLAlchemy `text(...).bindparams(...)` or parameterized execute arguments.",
                    confidence=0.93 if taint else 0.84,
                    taint_flow=f"parameter `{taint}` -> `{func_name}`" if taint else None,
                )

        # 5. Weak cryptography & verify=False TLS
        if func_name in ("hashlib.md5", "hashlib.sha1"):
            used_for_security_false = any(
                kw.arg == "usedforsecurity" and isinstance(kw.value, ast.Constant) and kw.value.value is False
                for kw in node.keywords
            )
            if not used_for_security_false:
                self._add(
                    rule_id="PY-007",
                    category="weak_crypto",
                    severity="medium",
                    cwe_id="CWE-327",
                    owasp_ref="A02:2021",
                    lineno=node.lineno,
                    title=f"Weak cryptographic hash algorithm ({func_name})",
                    description="MD5 and SHA-1 are vulnerable to collision attacks.",
                    remediation="Use `hashlib.sha256` or set `usedforsecurity=False` if used strictly for non-security cache keys.",
                    confidence=0.82,
                )

        if any(kw.arg == "verify" and isinstance(kw.value, ast.Constant) and kw.value.value is False for kw in node.keywords):
            self._add(
                rule_id="PY-008",
                category="tls_verification_disabled",
                severity="high",
                cwe_id="CWE-295",
                owasp_ref="A07:2021",
                lineno=node.lineno,
                title="TLS certificate verification disabled (`verify=False`)",
                description="Disabling TLS verification exposes requests to MitM interception.",
                remediation="Remove `verify=False` and configure an explicit CA bundle if needed.",
                confidence=0.95,
            )

        self.generic_visit(node)


def _scan_iac_file(rel_path: str, text: str) -> list[SASTFinding]:
    findings: list[SASTFinding] = []
    name = Path(rel_path).name.lower()
    lines = text.splitlines()

    def add_iac(rule_id: str, title: str, severity: str, cwe_id: str, line_no: int, remediation: str, desc: str) -> None:
        bd = score_security_finding(severity=severity, exploitability=0.72, exposure="ci_infra", confidence=0.88)
        key_raw = f"{rule_id}:{rel_path}:{line_no}"
        findings.append(
            SASTFinding(
                finding_key=hashlib.sha256(key_raw.encode("utf-8")).hexdigest()[:24],
                rule_id=rule_id,
                engine="iac",
                category="infrastructure_misconfiguration",
                severity=severity,
                risk_score=bd.risk_score,
                cwe_id=cwe_id,
                owasp_ref="A05:2021",
                file_path=rel_path,
                line_number=line_no,
                title=title,
                description=desc,
                remediation=remediation,
                confidence=0.88,
                code_excerpt=lines[line_no - 1].strip() if 1 <= line_no <= len(lines) else "",
                risk_explanation=bd.explanation,
            )
        )

    if name.startswith("dockerfile"):
        has_user = any(re.match(r"^\s*USER\s+(?!root\b)\S+", ln, re.I) for ln in lines)
        if not has_user:
            add_iac(
                "IAC-001",
                "Dockerfile runs container without a non-root USER instruction",
                "medium",
                "CWE-250",
                1,
                "Add a non-privileged USER directive (e.g., `USER appuser`).",
                "Containers without a non-root USER run processes as UID 0 by default.",
            )
        for idx, ln in enumerate(lines, start=1):
            if re.match(r"^\s*FROM\s+[^\s:]+:latest\b", ln, re.I):
                add_iac(
                    "IAC-002",
                    "Dockerfile uses mutable `:latest` base image tag",
                    "low",
                    "CWE-1104",
                    idx,
                    "Pin the base image to an explicit version or SHA256 digest.",
                    "Using `:latest` undermines reproducible builds and supply-chain verification.",
                )

    if name.endswith((".yml", ".yaml")):
        for idx, ln in enumerate(lines, start=1):
            if re.search(r"privileged\s*:\s*true\b", ln, re.I):
                add_iac(
                    "IAC-003",
                    "Privileged container enabled (`privileged: true`)",
                    "critical",
                    "CWE-250",
                    idx,
                    "Remove `privileged: true` and grant only specific minimal Linux capabilities.",
                    "Privileged containers effectively grant host root access.",
                )
            if ".github/workflows" in rel_path.replace("\\", "/") and re.search(r"pull_request_target\b", ln):
                add_iac(
                    "IAC-004",
                    "GitHub Actions workflow triggers on `pull_request_target`",
                    "high",
                    "CWE-829",
                    idx,
                    "Avoid checking out untrusted fork PR code with `pull_request_target` write tokens.",
                    "`pull_request_target` executes with repository secrets/write permissions on fork PR events.",
                )
    return findings


class SASTScanner:
    """Incremental cached SAST + Secret + IaC scanner with finding correlation."""

    def __init__(self) -> None:
        self._file_cache: dict[tuple[str, str], list[SASTFinding]] = {}

    def scan_text(self, rel_path: str, content: str) -> list[SASTFinding]:
        norm = rel_path.replace("\\", "/")
        sha = hashlib.sha256(content.encode("utf-8", errors="replace")).hexdigest()
        cache_key = (norm, sha)
        if cache_key in self._file_cache:
            return list(self._file_cache[cache_key])

        findings: list[SASTFinding] = []
        lines = content.splitlines()
        low = f"/{norm.lower()}"
        is_test = any(hint in low for hint in _TEST_PATH_HINTS)

        # 1. Secret scanning (skip fixture placeholders explicitly tagged example)
        if not norm.endswith((".env.example", ".env.sample", ".lock")):
            for idx, ln in enumerate(lines, start=1):
                if "REDACTED" in ln or "example" in ln.lower() and "test_" in norm.lower():
                    continue
                for rule_id, title, pattern, cwe_id in _SECRET_SIGNATURES:
                    if pattern.search(ln):
                        bd = score_security_finding(severity="critical", exploitability=0.95, exposure="workspace_code", confidence=0.92 if not is_test else 0.55)
                        key_raw = f"{rule_id}:{norm}:{idx}"
                        findings.append(
                            SASTFinding(
                                finding_key=hashlib.sha256(key_raw.encode("utf-8")).hexdigest()[:24],
                                rule_id=rule_id,
                                engine="secret",
                                category="secret_exposure",
                                severity="critical" if not is_test else "medium",
                                risk_score=bd.risk_score,
                                cwe_id=cwe_id,
                                owasp_ref="A02:2021",
                                file_path=norm,
                                line_number=idx,
                                title=title,
                                description="Detected potential hardcoded credential or private key in repository source.",
                                remediation="Move credential into environment secrets or OS vault and rotate the exposed key immediately.",
                                confidence=0.92 if not is_test else 0.55,
                                code_excerpt="[REDACTED MATCH ON LINE]",
                                risk_explanation=bd.explanation,
                            )
                        )

        # 2. Language-specific AST / pattern rules
        suffix = Path(norm).suffix.lower()
        if suffix == ".py":
            try:
                tree = ast.parse(content)
                visitor = _PythonTaintAndRuleVisitor(norm, lines, is_test_file=is_test)
                visitor.visit(tree)
                findings.extend(visitor.findings)
            except SyntaxError:
                pass
        elif suffix in (".js", ".jsx", ".ts", ".tsx", ".mjs"):
            for idx, ln in enumerate(lines, start=1):
                for rule_id, title, cat, sev, cwe, pat, rem in _JS_TS_RULES:
                    if pat.search(ln):
                        conf = 0.85 if not is_test else 0.5
                        bd = score_security_finding(severity=sev, exploitability=0.8, confidence=conf)
                        key_raw = f"{rule_id}:{norm}:{idx}"
                        findings.append(
                            SASTFinding(
                                finding_key=hashlib.sha256(key_raw.encode("utf-8")).hexdigest()[:24],
                                rule_id=rule_id,
                                engine="sast",
                                category=cat,
                                severity=sev,
                                risk_score=bd.risk_score,
                                cwe_id=cwe,
                                owasp_ref="A03:2021",
                                file_path=norm,
                                line_number=idx,
                                title=title,
                                description=f"Pattern matched `{title}`.",
                                remediation=rem,
                                confidence=conf,
                                code_excerpt=ln.strip()[:160],
                                risk_explanation=bd.explanation,
                            )
                        )

        # 3. Infrastructure-as-Code analysis
        if Path(norm).name.lower().startswith("dockerfile") or suffix in (".yml", ".yaml"):
            findings.extend(_scan_iac_file(norm, content))

        self._file_cache[cache_key] = findings
        return list(findings)

    def scan_workspace(
        self,
        root_path: Path,
        *,
        target_files: list[str] | None = None,
        max_files: int = 350,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        all_findings: list[SASTFinding] = []
        files_scanned = 0

        candidates: list[Path] = []
        if target_files:
            root_resolved = root_path.resolve()
            for rel in target_files:
                p = (root_resolved / rel).resolve()
                if p.is_file() and root_resolved in p.parents:
                    candidates.append(p)
        else:
            for p in root_path.rglob("*"):
                if files_scanned + len(candidates) >= max_files:
                    break
                if any(part in _SKIP_DIRS for part in p.parts):
                    continue
                if p.is_file() and p.stat().st_size <= 300_000 and (
                    p.suffix.lower() in (".py", ".ts", ".tsx", ".js", ".jsx", ".yml", ".yaml", ".env")
                    or p.name.lower().startswith("dockerfile")
                ):
                    candidates.append(p)

        root_resolved = root_path.resolve()
        for fpath in candidates:
            try:
                rel = fpath.resolve().relative_to(root_resolved).as_posix()
                text = fpath.read_text(encoding="utf-8", errors="replace")
                files_scanned += 1
                all_findings.extend(self.scan_text(rel, text))
            except OSError:
                continue

        # Deduplicate correlated findings by finding_key and sort highest risk first
        deduped: dict[str, SASTFinding] = {f.finding_key: f for f in all_findings}
        ordered = sorted(deduped.values(), key=lambda item: (-item.risk_score, item.file_path, item.line_number))
        duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return {
            "files_scanned": files_scanned,
            "duration_ms": duration_ms,
            "findings": [f.to_dict() for f in ordered],
        }


sast_scanner = SASTScanner()
