"""Controlled Dynamic Application Security Testing (DAST) restricted to authorized local/staging targets."""

from __future__ import annotations

import hashlib
from typing import Any
from urllib.parse import urlparse
import httpx

from hermes.security.risk_scoring import score_security_finding

_REQUIRED_SECURITY_HEADERS: tuple[tuple[str, str, str, str], ...] = (
    ("x-content-type-options", "nosniff", "Missing `X-Content-Type-Options: nosniff` header", "CWE-693"),
    ("x-frame-options", "", "Missing clickjacking defense (`X-Frame-Options` or `frame-ancestors` CSP)", "CWE-1021"),
    ("content-security-policy", "", "Missing `Content-Security-Policy` header", "CWE-693"),
    ("referrer-policy", "", "Missing `Referrer-Policy` header", "CWE-200"),
)


def is_authorized_dast_target(target_url: str, extra_allowed_hosts: list[str] | None = None) -> tuple[bool, str]:
    parsed = urlparse((target_url or "").strip())
    if parsed.scheme not in ("http", "https"):
        return False, "Only http/https URLs are permitted for DAST checks."
    host = (parsed.hostname or "").lower()
    allowed = {"localhost", "127.0.0.1", "::1", *(h.lower() for h in (extra_allowed_hosts or []) if h)}
    if host not in allowed:
        return False, f"DAST target host '{host}' is not on the explicitly authorized target allowlist."
    return True, "Authorized target"


def analyze_http_response_snapshot(
    *,
    target_url: str,
    status_code: int,
    headers: dict[str, str],
    body_sample: str = "",
) -> list[dict[str, Any]]:
    """Inspects an HTTP response from an authorized target for headers, CORS, cookies, and leaks."""
    findings: list[dict[str, Any]] = []
    lower_headers = {k.lower(): str(v) for k, v in headers.items()}

    for hdr, expected, title, cwe in _REQUIRED_SECURITY_HEADERS:
        val = lower_headers.get(hdr, "")
        if not val or (expected and expected not in val.lower()):
            sev = "medium" if hdr == "content-security-policy" else "low"
            bd = score_security_finding(severity=sev, exploitability=0.65, exposure="api_endpoint")
            findings.append(
                {
                    "finding_key": hashlib.sha256(f"DAST:{target_url}:{hdr}".encode("utf-8")).hexdigest()[:24],
                    "engine": "dast",
                    "rule_id": f"DAST-HDR-{hdr.upper()}",
                    "category": "security_misconfiguration",
                    "severity": sev,
                    "risk_score": bd.risk_score,
                    "cwe_id": cwe,
                    "owasp_ref": "A05:2021",
                    "file_path": target_url,
                    "line_number": 1,
                    "title": title,
                    "description": f"Authorized response ({status_code}) omitted recommended `{hdr}` hardening.",
                    "remediation": f"Set `{hdr}` appropriately in HTTP server or reverse-proxy middleware.",
                }
            )

    acao = lower_headers.get("access-control-allow-origin", "")
    acac = lower_headers.get("access-control-allow-credentials", "")
    if acao.strip() == "*" and acac.strip().lower() == "true":
        bd = score_security_finding(severity="high", exploitability=0.88, exposure="api_endpoint")
        findings.append(
            {
                "finding_key": hashlib.sha256(f"DAST-CORS:{target_url}".encode("utf-8")).hexdigest()[:24],
                "engine": "dast",
                "rule_id": "DAST-CORS-001",
                "category": "broken_access_control",
                "severity": "high",
                "risk_score": bd.risk_score,
                "cwe_id": "CWE-942",
                "owasp_ref": "A05:2021",
                "file_path": target_url,
                "line_number": 1,
                "title": "Wildcard CORS combined with `Access-Control-Allow-Credentials: true`",
                "description": "Allows any origin to make credentialed cross-origin API reads if reflected.",
                "remediation": "Restrict `Access-Control-Allow-Origin` to an explicit origin allowlist.",
            }
        )

    set_cookie = lower_headers.get("set-cookie", "")
    if set_cookie and ("httponly" not in set_cookie.lower() or "samesite" not in set_cookie.lower()):
        bd = score_security_finding(severity="medium", exploitability=0.72, exposure="api_endpoint")
        findings.append(
            {
                "finding_key": hashlib.sha256(f"DAST-CK:{target_url}".encode("utf-8")).hexdigest()[:24],
                "engine": "dast",
                "rule_id": "DAST-COOKIE-001",
                "category": "session_security",
                "severity": "medium",
                "risk_score": bd.risk_score,
                "cwe_id": "CWE-1004",
                "owasp_ref": "A07:2021",
                "file_path": target_url,
                "line_number": 1,
                "title": "Session cookie missing `HttpOnly` or `SameSite` flags",
                "description": "Cookies without HttpOnly/SameSite increase XSS theft and CSRF risk.",
                "remediation": "Set `HttpOnly; SameSite=Lax; Secure` (over HTTPS) on session cookies.",
            }
        )

    if any(tok in (body_sample or "") for tok in ("Traceback (most recent call last)", "sqlalchemy.exc.", "NODE_ENV=development")):
        bd = score_security_finding(severity="medium", exploitability=0.75, exposure="api_endpoint")
        findings.append(
            {
                "finding_key": hashlib.sha256(f"DAST-LEAK:{target_url}".encode("utf-8")).hexdigest()[:24],
                "engine": "dast",
                "rule_id": "DAST-LEAK-001",
                "category": "information_exposure",
                "severity": "medium",
                "risk_score": bd.risk_score,
                "cwe_id": "CWE-209",
                "owasp_ref": "A05:2021",
                "file_path": target_url,
                "line_number": 1,
                "title": "Verbose stack trace or internal debug details returned in HTTP response",
                "description": "Error responses expose internal file paths or database/framework traces.",
                "remediation": "Return generic error envelopes with correlation IDs and log stack traces server-side only.",
            }
        )

    return findings


async def run_controlled_dast(
    target_url: str,
    *,
    allowed_hosts: list[str] | None = None,
    snapshot_response: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Runs safe HTTP checks on explicitly authorized targets (or an offline response snapshot)."""
    ok, reason = is_authorized_dast_target(target_url, extra_allowed_hosts=allowed_hosts)
    if not ok:
        return {"authorized": False, "error": reason, "findings": []}

    if snapshot_response is not None:
        findings = analyze_http_response_snapshot(
            target_url=target_url,
            status_code=int(snapshot_response.get("status_code") or 200),
            headers=dict(snapshot_response.get("headers") or {}),
            body_sample=str(snapshot_response.get("body") or ""),
        )
        return {
            "authorized": True,
            "target_url": target_url,
            "status_code": int(snapshot_response.get("status_code") or 200),
            "findings": findings,
        }

    async with httpx.AsyncClient(timeout=5.0, follow_redirects=False) as client:
        try:
            resp = await client.get(target_url)
        except httpx.HTTPError as exc:
            return {
                "authorized": True,
                "target_url": target_url,
                "status_code": 0,
                "error": f"Target unreachable: {exc}",
                "findings": [],
            }
        findings = analyze_http_response_snapshot(
            target_url=target_url,
            status_code=resp.status_code,
            headers=dict(resp.headers),
            body_sample=resp.text[:8000],
        )
        return {
            "authorized": True,
            "target_url": target_url,
            "status_code": resp.status_code,
            "findings": findings,
        }
