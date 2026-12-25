"""Authoritative defensive security knowledge base (OWASP, ASVS, CWE, MITRE ATT&CK, Offline CVEs)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

KNOWLEDGE_BASE_VERSION = "2026.13.1"

OWASP_TOP_10: list[dict[str, str]] = [
    {"id": "A01:2021", "name": "Broken Access Control", "cwe": "CWE-284", "guidance": "Enforce server-side ownership, RBAC/ABAC, and fail-closed authorization checks."},
    {"id": "A02:2021", "name": "Cryptographic Failures", "cwe": "CWE-327", "guidance": "Use AES/Fernet or TLS 1.3; avoid MD5/SHA-1 for security primitives and never hardcode keys."},
    {"id": "A03:2021", "name": "Injection", "cwe": "CWE-89", "guidance": "Use parameterized queries, safe subprocess arg lists without shell=True, and strict HTML encoding."},
    {"id": "A04:2021", "name": "Insecure Design", "cwe": "CWE-657", "guidance": "Embed threat modeling, approval gates, and least-privilege execution boundaries."},
    {"id": "A05:2021", "name": "Security Misconfiguration", "cwe": "CWE-16", "guidance": "Disable wildcard CORS with credentials, remove debug stacks in prod, and run containers non-root."},
    {"id": "A06:2021", "name": "Vulnerable and Outdated Components", "cwe": "CWE-1104", "guidance": "Pin dependencies, verify lockfiles, inspect lifecycle scripts, and track CVEs."},
    {"id": "A07:2021", "name": "Identification and Authentication Failures", "cwe": "CWE-287", "guidance": "Require strong secrets, MFA for privileged accounts, session rotation, and token revocation."},
    {"id": "A08:2021", "name": "Software and Data Integrity Failures", "cwe": "CWE-502", "guidance": "Avoid pickle/unsafe YAML deserialization and sign/verify extension archives."},
    {"id": "A09:2021", "name": "Security Logging and Monitoring Failures", "cwe": "CWE-778", "guidance": "Maintain tamper-evident security audit timelines without logging raw credentials."},
    {"id": "A10:2021", "name": "Server-Side Request Forgery (SSRF)", "cwe": "CWE-918", "guidance": "Validate outbound URL schemes/hosts against allowlists and block link-local metadata IPs."},
]

OWASP_API_TOP_10: list[dict[str, str]] = [
    {"id": "API1:2023", "name": "Broken Object Level Authorization", "cwe": "CWE-639"},
    {"id": "API2:2023", "name": "Broken Authentication", "cwe": "CWE-287"},
    {"id": "API3:2023", "name": "Broken Object Property Level Authorization", "cwe": "CWE-915"},
    {"id": "API4:2023", "name": "Unrestricted Resource Consumption", "cwe": "CWE-770"},
    {"id": "API5:2023", "name": "Broken Function Level Authorization", "cwe": "CWE-285"},
    {"id": "API7:2023", "name": "Server Side Request Forgery", "cwe": "CWE-918"},
    {"id": "API8:2023", "name": "Security Misconfiguration", "cwe": "CWE-16"},
]

OWASP_LLM_TOP_10: list[dict[str, str]] = [
    {"id": "LLM01", "name": "Prompt Injection", "mitigation": "Strict trust hierarchy; isolate repo/tool text as untrusted data."},
    {"id": "LLM02", "name": "Sensitive Information Disclosure", "mitigation": "Scrub keys/tokens/PII before LLM prompts, logs, and memory."},
    {"id": "LLM03", "name": "Supply Chain Vulnerabilities", "mitigation": "Verify packages, plugins, lockfiles, and signed manifests."},
    {"id": "LLM06", "name": "Excessive Agency", "mitigation": "Least-privilege 12-permission agent matrix plus human approvals."},
    {"id": "LLM07", "name": "System Prompt Leakage", "mitigation": "Never embed secrets or admin credentials in prompts."},
]

OWASP_ASVS_CONTROLS: list[dict[str, str]] = [
    {"control": "V2.1", "title": "Password & MFA Verification", "level": "L2"},
    {"control": "V4.1", "title": "General Access Control & Ownership Enforcement", "level": "L2"},
    {"control": "V5.3", "title": "Output Encoding & Injection Prevention", "level": "L2"},
    {"control": "V6.2", "title": "Approved Cryptographic Algorithms", "level": "L2"},
    {"control": "V7.1", "title": "Tamper-Evident Security Logging Without Secrets", "level": "L2"},
    {"control": "V14.2", "title": "Dependency & Build Integrity", "level": "L2"},
]

MITRE_DEFENSIVE_MAPPINGS: list[dict[str, str]] = [
    {"tactic": "Execution", "technique_id": "T1059", "mitigation_id": "M1038", "control": "Execution Prevention: tiered shell allowlist + Win32 Job Object isolation"},
    {"tactic": "Credential Access", "technique_id": "T1552", "mitigation_id": "M1041", "control": "Encrypt Secrets & Strip Child Env Vars"},
    {"tactic": "Initial Access", "technique_id": "T1195", "mitigation_id": "M1013", "control": "Supply Chain Application Developer Security & Lockfile Verification"},
    {"tactic": "Privilege Escalation", "technique_id": "T1068", "mitigation_id": "M1026", "control": "Least-Privilege Agent Permission Matrix & Deterministic Approval Gates"},
    {"tactic": "Exfiltration", "technique_id": "T1041", "mitigation_id": "M1031", "control": "Network Egress Allowlist & Outbound Secret Redaction"},
]

# Offline curated advisory catalog so air-gapped / free-policy runs still catch well-known dangerous releases
CURATED_CVE_ADVISORIES: dict[str, list[dict[str, str]]] = {
    "pyyaml": [
        {
            "cve_id": "CVE-2020-14343",
            "affected_below": "5.4",
            "severity": "critical",
            "cwe_id": "CWE-502",
            "summary": "Arbitrary code execution via yaml.load / FullLoader on untrusted YAML input.",
            "fixed_in": ">=5.4",
        }
    ],
    "pillow": [
        {
            "cve_id": "CVE-2023-50447",
            "affected_below": "10.2.0",
            "severity": "high",
            "cwe_id": "CWE-94",
            "summary": "Arbitrary code execution via PIL.ImageMath.eval.",
            "fixed_in": ">=10.2.0",
        }
    ],
    "requests": [
        {
            "cve_id": "CVE-2023-32681",
            "affected_below": "2.31.0",
            "severity": "medium",
            "cwe_id": "CWE-200",
            "summary": "Unintended leak of Proxy-Authorization headers on cross-origin redirects.",
            "fixed_in": ">=2.31.0",
        }
    ],
    "lodash": [
        {
            "cve_id": "CVE-2021-23337",
            "affected_below": "4.17.21",
            "severity": "high",
            "cwe_id": "CWE-1321",
            "summary": "Command injection and prototype pollution in lodash utilities.",
            "fixed_in": ">=4.17.21",
        }
    ],
    "axios": [
        {
            "cve_id": "CVE-2023-45857",
            "affected_below": "1.6.0",
            "severity": "medium",
            "cwe_id": "CWE-352",
            "summary": "XSRF-TOKEN header exposure to third-party hosts.",
            "fixed_in": ">=1.6.0",
        }
    ],
    "next": [
        {
            "cve_id": "CVE-2025-29927",
            "affected_below": "15.2.3",
            "severity": "critical",
            "cwe_id": "CWE-287",
            "summary": "Middleware authorization bypass via crafted x-middleware-subrequest header.",
            "fixed_in": ">=15.2.3",
        }
    ],
    "fastapi": [
        {
            "cve_id": "CVE-2024-24762",
            "affected_below": "0.109.1",
            "severity": "high",
            "cwe_id": "CWE-1333",
            "summary": "ReDoS vulnerability in multipart header Content-Type parsing.",
            "fixed_in": ">=0.109.1",
        }
    ],
    "cryptography": [
        {
            "cve_id": "CVE-2024-26130",
            "affected_below": "42.0.4",
            "severity": "high",
            "cwe_id": "CWE-476",
            "summary": "NULL pointer dereference in PKCS12 serialization.",
            "fixed_in": ">=42.0.4",
        }
    ],
}


def get_security_knowledge_base() -> dict[str, Any]:
    return {
        "version": KNOWLEDGE_BASE_VERSION,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "owasp_top_10": OWASP_TOP_10,
        "owasp_api_top_10": OWASP_API_TOP_10,
        "owasp_llm_top_10": OWASP_LLM_TOP_10,
        "owasp_asvs": OWASP_ASVS_CONTROLS,
        "mitre_defensive_mappings": MITRE_DEFENSIVE_MAPPINGS,
        "curated_cve_packages": sorted(CURATED_CVE_ADVISORIES.keys()),
    }
