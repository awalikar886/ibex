from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


def _is_safe_local_url(url: str) -> tuple[bool, str | None]:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return False, "Only http:// and https:// local application URLs are allowed."
    host = (parsed.hostname or "").lower()
    if host not in ("localhost", "127.0.0.1", "::1"):
        return (
            False,
            f"Refusing automated browser interaction against non-local origin '{host}'. Use localhost/127.0.0.1 only.",
        )
    return True, None


_PLAYWRIGHT_RUNNER_JS = r"""
let chromium;
try {
  ({ chromium } = require("playwright"));
} catch {
  try {
    ({ chromium } = require("@playwright/test"));
  } catch (loadErr) {
    console.log(JSON.stringify({
      passed: false,
      error_kind: "missing_playwright_package",
      error: `Playwright Node package ('playwright' or '@playwright/test') is not installed: ${String(loadErr && loadErr.message ? loadErr.message : loadErr)}`,
      console_errors: [],
      failed_requests: [],
      route_results: [],
    }));
    process.exit(0);
  }
}

(async () => {
  const input = JSON.parse(process.argv[1]);
  const url = input.url;
  const routes = Array.isArray(input.routes) && input.routes.length ? input.routes : ["/"];
  const actions = Array.isArray(input.actions) ? input.actions : [];
  const checkMobile = Boolean(input.check_mobile);

  const consoleErrors = [];
  const failedRequests = [];
  const routeResults = [];
  let screenshotBase64 = null;

  let browser;
  try {
    browser = await chromium.launch({ headless: true });
  } catch (launchErr) {
    const msg = String(launchErr && launchErr.message ? launchErr.message : launchErr);
    const missingBinary = /Executable doesn't exist/i.test(msg);
    console.log(JSON.stringify({
      passed: false,
      error_kind: missingBinary ? "missing_browser_binary" : "browser_launch_failed",
      error: missingBinary
        ? `Playwright Chromium browser binary is missing (Executable doesn't exist). Run 'pnpm --dir frontend exec playwright install chromium'. Details: ${msg}`
        : `Failed to launch Chromium browser: ${msg}`,
      console_errors: [],
      failed_requests: [],
      route_results: [],
    }));
    process.exit(0);
  }
  try {
    const context = await browser.newContext({ viewport: { width: 1280, height: 800 } });
    const page = await context.newPage();

    page.on("console", (msg) => {
      if (msg.type() === "error") consoleErrors.push(msg.text().slice(0, 400));
    });
    page.on("pageerror", (err) => {
      consoleErrors.push(String(err).slice(0, 400));
    });
    page.on("response", (res) => {
      if (res.status() >= 400) {
        failedRequests.push({ url: res.url(), status: res.status() });
      }
    });
    page.on("requestfailed", (req) => {
      failedRequests.push({
        url: req.url(),
        status: 0,
        error: req.failure() ? req.failure().errorText : "request_failed",
      });
    });

    const base = url.replace(/\/$/, "");
    for (const r of routes.slice(0, 8)) {
      const targetUrl = r.startsWith("http") ? r : `${base}${r.startsWith("/") ? r : "/" + r}`;
      let status = 0;
      let title = "";
      let overflowX = false;
      try {
        const resp = await page.goto(targetUrl, { waitUntil: "domcontentloaded", timeout: 15000 });
        status = resp ? resp.status() : 0;
        await page.waitForTimeout(300);
        title = await page.title();
        overflowX = await page.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth);
      } catch (err) {
        consoleErrors.push(`Navigation error on ${targetUrl}: ${String(err)}`);
      }
      routeResults.push({ route: r, url: targetUrl, status, title, overflow_x: overflowX });
    }

    for (const act of actions.slice(0, 15)) {
      if (act.type === "click" && act.selector) {
        await page.click(act.selector, { timeout: 5000 });
      } else if (act.type === "fill" && act.selector) {
        await page.fill(act.selector, String(act.value || ""), { timeout: 5000 });
      } else if (act.type === "wait_selector" && act.selector) {
        await page.waitForSelector(act.selector, { timeout: 5000 });
      } else if (act.type === "assert_text" && act.text) {
        const bodyText = await page.innerText("body");
        if (!bodyText.includes(String(act.text))) {
          throw new Error(`Expected text not found: ${act.text}`);
        }
      }
    }

    if (checkMobile) {
      await page.setViewportSize({ width: 390, height: 844 });
      await page.waitForTimeout(200);
      const mobileOverflow = await page.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth);
      routeResults.push({ route: "__mobile_viewport__", url: page.url(), status: 200, title: await page.title(), overflow_x: mobileOverflow });
    }

    const buf = await page.screenshot({ type: "png", fullPage: false });
    screenshotBase64 = buf.toString("base64");

    const passed =
      consoleErrors.length === 0 &&
      failedRequests.filter((r) => r.status >= 500 || r.status === 0).length === 0 &&
      routeResults.every((r) => r.status > 0 && r.status < 500);

    console.log(
      JSON.stringify({
        passed,
        console_errors: consoleErrors,
        failed_requests: failedRequests,
        route_results: routeResults,
        screenshot_base64: screenshotBase64,
      })
    );
  } finally {
    await browser.close();
  }
})().catch((err) => {
  console.error(String(err));
  process.exit(1);
});
"""


def _resolve_playwright_node_path() -> str | None:
    env_path = os.environ.get("FOX_PLAYWRIGHT_NODE_PATH")
    if env_path and Path(env_path).exists():
        return env_path
    # Check workspace frontend node_modules first
    here = Path(__file__).resolve()
    for ancestor in here.parents:
        cand = ancestor / "frontend" / "node_modules"
        if (cand / "playwright").exists() or (cand / "@playwright" / "test").exists():
            return str(cand)
    return None


async def run_browser_verification(
    *,
    url: str,
    routes: list[str] | None = None,
    actions: list[dict[str, Any]] | None = None,
    check_mobile: bool = True,
    timeout_seconds: int = 45,
) -> dict[str, Any]:
    """Runs headless Playwright verification against a local app server."""
    safe, err_msg = _is_safe_local_url(url)
    if not safe:
        return {
            "passed": False,
            "blocked": True,
            "error": err_msg,
            "console_errors": [],
            "failed_requests": [],
            "route_results": [],
        }

    node_modules = _resolve_playwright_node_path()
    if node_modules is None and not os.environ.get("NODE_PATH"):
        return {
            "passed": False,
            "error_kind": "missing_playwright_package",
            "error": (
                "Playwright Node package ('playwright' or '@playwright/test') is not installed "
                "in frontend/node_modules and FOX_PLAYWRIGHT_NODE_PATH/NODE_PATH is unset. "
                "Run 'pnpm --dir frontend install --frozen-lockfile'."
            ),
            "console_errors": [],
            "failed_requests": [],
            "route_results": [],
        }
    payload = json.dumps(
        {
            "url": url,
            "routes": routes or ["/"],
            "actions": actions or [],
            "check_mobile": check_mobile,
        }
    )

    env = dict(os.environ)
    if node_modules:
        env["NODE_PATH"] = node_modules

    proc = await asyncio.create_subprocess_exec(
        "node",
        "-e",
        _PLAYWRIGHT_RUNNER_JS,
        payload,
        cwd=str(Path(node_modules).parent) if node_modules else None,
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout_seconds)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        return {
            "passed": False,
            "error": f"Browser test timed out after {timeout_seconds}s",
            "console_errors": [],
            "failed_requests": [],
            "route_results": [],
        }

    stdout = stdout_b.decode("utf-8", errors="replace").strip()
    stderr = stderr_b.decode("utf-8", errors="replace").strip()
    if proc.returncode != 0:
        err_text = stderr or stdout or f"Playwright exited with code {proc.returncode}"
        if "Cannot find module" in err_text or "ERR_MODULE_NOT_FOUND" in err_text:
            err_kind = "missing_playwright_package"
        elif "Executable doesn't exist" in err_text:
            err_kind = "missing_browser_binary"
        else:
            err_kind = "playwright_execution_error"
        return {
            "passed": False,
            "error_kind": err_kind,
            "error": err_text,
            "console_errors": [stderr] if stderr else [],
            "failed_requests": [],
            "route_results": [],
        }

    try:
        return json.loads(stdout.splitlines()[-1])
    except json.JSONDecodeError:
        return {
            "passed": False,
            "error": f"Unexpected Playwright output: {stdout[:300]}",
            "console_errors": [],
            "failed_requests": [],
            "route_results": [],
        }
