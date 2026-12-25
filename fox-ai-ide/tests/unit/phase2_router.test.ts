import { describe, expect, it } from "vitest";
import { ModelRouter } from "@fox/model-router";
import {
  DEFAULT_MODEL_REGISTRY,
  type ProviderAdapter,
  ProviderError,
} from "@fox/provider-adapters";
import type { ProviderId } from "@fox/shared-types";

describe("Phase 2 Multi-Model Router", () => {
  it("filters capabilities before scoring and fails over cleanly without retrying validation errors", async () => {
    const calls: string[] = [];
    const mockAdapter = (providerId: ProviderId, failKind?: "auth" | "validation"): ProviderAdapter => ({
      providerId,
      defaultBaseUrl: "http://mock",
      async complete(req) {
        calls.push(req.spec.id);
        if (failKind === "auth") throw new ProviderError("bad key", "auth", false, 401);
        if (failKind === "validation") throw new ProviderError("bad schema", "validation", false, 400);
        return {
          content: "ok",
          modelId: req.spec.id,
          providerId,
          toolCalls: [],
          promptTokens: 10,
          completionTokens: 5,
          estimatedCostUsd: 0,
          latencyMs: 42,
        };
      },
      async *stream() {
        yield { type: "delta", delta: "ok" };
      },
      async healthCheck() {
        return { ok: true, message: "ok" };
      },
    });

    const router = new ModelRouter(DEFAULT_MODEL_REGISTRY, {
      gemini: mockAdapter("gemini", "auth"),
      nvidia_nim: mockAdapter("nvidia_nim"),
      groq: mockAdapter("groq"),
      openrouter: mockAdapter("openrouter"),
      ollama: mockAdapter("ollama"),
    });

    const enabled = new Set<ProviderId>(["gemini", "nvidia_nim", "groq"]);
    const res = await router.routeAndComplete({
      requirements: { taskType: "coding", needsTools: true },
      messages: [{ role: "user", content: "Fix bug" }],
      getApiKey: () => "key",
      enabledProviders: enabled,
    });

    // Gemini failed with 401 auth -> circuit tripped once -> fallback to nvidia_nim succeeded!
    expect(res.providerId).toBe("nvidia_nim");
    expect(calls[0]).toBe("gemini:gemini-2.5-flash");
    expect(router.getHealthSnapshot()["gemini:gemini-2.5-flash"]?.circuitOpenUntilMs).toBeGreaterThan(Date.now());

    // Validation errors (400) must stop immediately without switching providers
    const routerVal = new ModelRouter(DEFAULT_MODEL_REGISTRY, {
      gemini: mockAdapter("gemini", "validation"),
      nvidia_nim: mockAdapter("nvidia_nim"),
      groq: mockAdapter("groq"),
      openrouter: mockAdapter("openrouter"),
      ollama: mockAdapter("ollama"),
    });
    await expect(
      routerVal.routeAndComplete({
        requirements: { taskType: "coding" },
        messages: [{ role: "user", content: "bad" }],
        getApiKey: () => "key",
        enabledProviders: enabled,
      }),
    ).rejects.toMatchObject({ kind: "validation" });
  });
});
