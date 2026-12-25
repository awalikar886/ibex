export interface BrowserUrlPolicyResult {
  allowed: boolean;
  reason?: string;
}

export function validateBrowserNavigationUrl(rawUrl: string, allowExternal = false): BrowserUrlPolicyResult {
  let parsed: URL;
  try {
    parsed = new URL(rawUrl);
  } catch {
    return { allowed: false, reason: "Invalid URL format" };
  }
  if (!["http:", "https:"].includes(parsed.protocol)) {
    return { allowed: false, reason: `Unsupported protocol: ${parsed.protocol}` };
  }
  const host = parsed.hostname.toLowerCase();
  const isLocal = host === "localhost" || host === "127.0.0.1" || host === "::1";
  if (!isLocal && !allowExternal) {
    return {
      allowed: false,
      reason: `External navigation blocked by default safety policy (${host}). Enable explicit approval for non-local targets.`,
    };
  }
  return { allowed: true };
}

export interface BrowserSessionAction {
  type: "open_url" | "click" | "type" | "screenshot" | "inspect_dom";
  selector?: string;
  value?: string;
  url?: string;
}
