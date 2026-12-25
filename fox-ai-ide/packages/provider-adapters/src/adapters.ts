import type { ProviderId } from "@fox/shared-types";
import { PROVIDER_DEFAULT_URLS } from "./registry.js";
import {
  type CompletionRequest,
  type CompletionResponse,
  type ProviderAdapter,
  ProviderError,
  type ProviderHealthCheck,
  type StreamChunk,
  type ToolCallRequest,
} from "./types.js";

function classifyHttpError(status: number, bodyText: string, modelId: string): ProviderError {
  const snippet = bodyText.slice(0, 300);
  if (status === 401 || status === 403) {
    return new ProviderError(`${modelId} authentication failed (HTTP ${status}): ${snippet}`, "auth", false, status);
  }
  if (status === 400 || status === 404 || status === 422) {
    return new ProviderError(`${modelId} invalid request (HTTP ${status}): ${snippet}`, "validation", false, status);
  }
  if (status === 429) {
    return new ProviderError(`${modelId} rate limited (HTTP 429): ${snippet}`, "rate_limit", true, status);
  }
  return new ProviderError(`${modelId} upstream error (HTTP ${status}): ${snippet}`, "transient", true, status);
}

function buildOpenAIMessages(messages: CompletionRequest["messages"]): Record<string, unknown>[] {
  return messages.map((m) => {
    if (m.role === "assistant" && m.toolCalls?.length) {
      return {
        role: "assistant",
        content: m.content || "",
        tool_calls: m.toolCalls.map((tc) => ({
          id: tc.id,
          type: "function",
          function: { name: tc.name, arguments: JSON.stringify(tc.arguments) },
        })),
      };
    }
    if (m.role === "tool") {
      return { role: "tool", tool_call_id: m.toolCallId ?? "tool", name: m.name ?? "tool", content: m.content };
    }
    return { role: m.role, content: m.content };
  });
}

class OpenAICompatibleAdapter implements ProviderAdapter {
  constructor(
    public readonly providerId: ProviderId,
    public readonly defaultBaseUrl: string,
    private readonly requiresKey = true,
  ) {}

  private buildHeaders(apiKey: string | null): Record<string, string> {
    if (this.requiresKey && !apiKey) {
      throw new ProviderError(`Missing API key for ${this.providerId}`, "auth", false, 401);
    }
    const headers: Record<string, string> = { "Content-Type": "application/json" };
    if (apiKey) headers.Authorization = `Bearer ${apiKey}`;
    if (this.providerId === "openrouter") {
      headers["HTTP-Referer"] = "https://fox-ide.local";
      headers["X-Title"] = "Fox AI IDE";
    }
    return headers;
  }

  async complete(req: CompletionRequest, apiKey: string | null): Promise<CompletionResponse> {
    const started = performance.now();
    const base = (req.baseUrl || this.defaultBaseUrl).replace(/\/+$/, "");
    const chatBase = this.providerId === "ollama" && !base.endsWith("/v1") ? `${base}/v1` : base;
    const body: Record<string, unknown> = {
      model: req.spec.upstreamModel,
      messages: buildOpenAIMessages(req.messages),
      temperature: req.temperature ?? 0.2,
    };
    if (req.maxTokens) body.max_tokens = req.maxTokens;
    if (req.responseFormatJson && req.spec.capabilities.structuredOutput) {
      body.response_format = { type: "json_object" };
    }
    if (req.tools?.length && req.spec.capabilities.toolCalling) {
      body.tools = req.tools.map((t) => ({
        type: "function",
        function: { name: t.name, description: t.description, parameters: t.parameters },
      }));
    }

    const timeoutSignal = AbortSignal.timeout(45_000);
    const effectiveSignal = req.signal ? AbortSignal.any([req.signal, timeoutSignal]) : timeoutSignal;

    let resp: Response;
    try {
      resp = await fetch(`${chatBase}/chat/completions`, {
        method: "POST",
        headers: this.buildHeaders(apiKey),
        body: JSON.stringify(body),
        signal: effectiveSignal,
      });
    } catch (err) {
      if (req.signal?.aborted) throw new ProviderError("Request cancelled", "cancelled", false);
      if (timeoutSignal.aborted) throw new ProviderError(`Request timeout for ${req.spec.id}`, "transient", true);
      throw new ProviderError(`Network failure for ${req.spec.id}: ${String(err)}`, "transient", true);
    }

    if (!resp.ok) {
      throw classifyHttpError(resp.status, await resp.text(), req.spec.id);
    }

    const data = (await resp.json()) as {
      choices?: { message?: { content?: string; tool_calls?: { id?: string; function?: { name?: string; arguments?: string } }[] } }[];
      usage?: { prompt_tokens?: number; completion_tokens?: number };
    };
    const msg = data.choices?.[0]?.message;
    const toolCalls: ToolCallRequest[] = (msg?.tool_calls ?? []).map((tc, idx) => {
      let parsed: Record<string, unknown> = {};
      try {
        parsed = tc.function?.arguments ? (JSON.parse(tc.function.arguments) as Record<string, unknown>) : {};
      } catch {
        parsed = {};
      }
      return { id: tc.id || `tc-${idx}`, name: tc.function?.name || "", arguments: parsed };
    });

    const pTok = data.usage?.prompt_tokens ?? 0;
    const cTok = data.usage?.completion_tokens ?? 0;
    const cost =
      (pTok / 1_000_000) * req.spec.inputCostPerMillion +
      (cTok / 1_000_000) * req.spec.outputCostPerMillion;

    return {
      content: msg?.content ?? "",
      modelId: req.spec.id,
      providerId: req.spec.providerId,
      toolCalls,
      promptTokens: pTok,
      completionTokens: cTok,
      estimatedCostUsd: cost,
      latencyMs: Math.round(performance.now() - started),
    };
  }

  async *stream(req: CompletionRequest, apiKey: string | null): AsyncGenerator<StreamChunk, void, unknown> {
    const started = performance.now();
    const base = (req.baseUrl || this.defaultBaseUrl).replace(/\/+$/, "");
    const chatBase = this.providerId === "ollama" && !base.endsWith("/v1") ? `${base}/v1` : base;
    const body: Record<string, unknown> = {
      model: req.spec.upstreamModel,
      messages: buildOpenAIMessages(req.messages),
      temperature: req.temperature ?? 0.2,
      stream: true,
    };

    const resp = await fetch(`${chatBase}/chat/completions`, {
      method: "POST",
      headers: this.buildHeaders(apiKey),
      body: JSON.stringify(body),
      signal: req.signal,
    }).catch((err) => {
      if (req.signal?.aborted) throw new ProviderError("Request cancelled", "cancelled", false);
      throw new ProviderError(`Stream network error: ${String(err)}`, "transient", true);
    });

    if (!resp.ok) throw classifyHttpError(resp.status, await resp.text(), req.spec.id);
    if (!resp.body) throw new ProviderError("Missing response stream", "transient", true);

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let fullText = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split(/\r?\n/);
      buffer = lines.pop() ?? "";
      for (const line of lines) {
        const trimmed = line.trim();
        if (!trimmed.startsWith("data:")) continue;
        const payload = trimmed.slice(5).trim();
        if (payload === "[DONE]") continue;
        try {
          const parsed = JSON.parse(payload) as { choices?: { delta?: { content?: string } }[] };
          const delta = parsed.choices?.[0]?.delta?.content;
          if (delta) {
            fullText += delta;
            yield { type: "delta", delta };
          }
        } catch {
          // ignore partial chunks
        }
      }
    }

    yield {
      type: "done",
      response: {
        content: fullText,
        modelId: req.spec.id,
        providerId: req.spec.providerId,
        toolCalls: [],
        promptTokens: 0,
        completionTokens: Math.ceil(fullText.length / 4),
        estimatedCostUsd: 0,
        latencyMs: Math.round(performance.now() - started),
      },
    };
  }

  async healthCheck(baseUrl: string | undefined, apiKey: string | null): Promise<ProviderHealthCheck> {
    const base = (baseUrl || this.defaultBaseUrl).replace(/\/+$/, "");
    try {
      if (this.providerId === "ollama") {
        const r = await fetch(`${base}/api/tags`);
        if (!r.ok) return { ok: false, message: `Ollama HTTP ${r.status}` };
        const json = (await r.json()) as { models?: { name?: string }[] };
        const names = (json.models ?? []).map((m) => m.name || "").filter(Boolean);
        return { ok: true, message: `Ollama connected (${names.length} models)`, discoveredModels: names };
      }
      const r = await fetch(`${base}/models`, { headers: this.buildHeaders(apiKey) });
      if (!r.ok) return { ok: false, message: `${this.providerId} HTTP ${r.status}` };
      return { ok: true, message: `${this.providerId} healthy` };
    } catch (err) {
      return { ok: false, message: String(err) };
    }
  }
}

class GeminiAdapter implements ProviderAdapter {
  public readonly providerId: ProviderId = "gemini";
  public readonly defaultBaseUrl = PROVIDER_DEFAULT_URLS.gemini;

  async complete(req: CompletionRequest, apiKey: string | null): Promise<CompletionResponse> {
    if (!apiKey) throw new ProviderError("Missing Gemini API key", "auth", false, 401);
    const started = performance.now();
    const base = (req.baseUrl || this.defaultBaseUrl).replace(/\/+$/, "");
    const sys = req.messages.filter((m) => m.role === "system").map((m) => m.content).join("\n\n");
    const contents = req.messages
      .filter((m) => m.role !== "system")
      .map((m) => {
        let text = m.content;
        if (m.role === "assistant" && !text && m.toolCalls?.length) {
          text = JSON.stringify(m.toolCalls);
        } else if (m.role === "tool") {
          text = `Tool \`${m.name ?? "tool"}\` result:\n${m.content}`;
        }
        return {
          role: m.role === "assistant" ? "model" : "user",
          parts: [{ text: text || "Continue" }],
        };
      });

    const body: Record<string, unknown> = {
      contents: contents.length ? contents : [{ role: "user", parts: [{ text: "Continue" }] }],
      generationConfig: { temperature: req.temperature ?? 0.2 },
    };
    if (sys) body.systemInstruction = { parts: [{ text: sys }] };
    if (req.tools?.length) {
      body.tools = [
        {
          functionDeclarations: req.tools.map((t) => ({
            name: t.name,
            description: t.description,
            parameters: t.parameters,
          })),
        },
      ];
    }

    const timeoutSignal = AbortSignal.timeout(45_000);
    const effectiveSignal = req.signal ? AbortSignal.any([req.signal, timeoutSignal]) : timeoutSignal;

    const resp = await fetch(`${base}/models/${req.spec.upstreamModel}:generateContent?key=${encodeURIComponent(apiKey)}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal: effectiveSignal,
    }).catch((err) => {
      if (req.signal?.aborted) throw new ProviderError("Request cancelled", "cancelled", false);
      if (timeoutSignal.aborted) throw new ProviderError(`Gemini timeout for ${req.spec.id}`, "transient", true);
      throw new ProviderError(`Gemini network error: ${String(err)}`, "transient", true);
    });

    if (!resp.ok) throw classifyHttpError(resp.status, await resp.text(), req.spec.id);
    const data = (await resp.json()) as {
      candidates?: { content?: { parts?: { text?: string; functionCall?: { name?: string; args?: Record<string, unknown> } }[] } }[];
      usageMetadata?: { promptTokenCount?: number; candidatesTokenCount?: number };
    };
    const parts = data.candidates?.[0]?.content?.parts ?? [];
    const text = parts.filter((p) => typeof p.text === "string").map((p) => p.text).join("\n");
    const toolCalls: ToolCallRequest[] = parts
      .filter((p) => p.functionCall)
      .map((p, idx) => ({
        id: `gem-${idx}`,
        name: p.functionCall?.name ?? "",
        arguments: p.functionCall?.args ?? {},
      }));

    return {
      content: text,
      modelId: req.spec.id,
      providerId: "gemini",
      toolCalls,
      promptTokens: data.usageMetadata?.promptTokenCount ?? 0,
      completionTokens: data.usageMetadata?.candidatesTokenCount ?? 0,
      estimatedCostUsd: 0,
      latencyMs: Math.round(performance.now() - started),
    };
  }

  async *stream(req: CompletionRequest, apiKey: string | null): AsyncGenerator<StreamChunk, void, unknown> {
    const res = await this.complete(req, apiKey);
    if (res.content) yield { type: "delta", delta: res.content };
    yield { type: "done", response: res };
  }

  async healthCheck(baseUrl: string | undefined, apiKey: string | null): Promise<ProviderHealthCheck> {
    if (!apiKey) return { ok: false, message: "Missing Gemini API key" };
    const base = (baseUrl || this.defaultBaseUrl).replace(/\/+$/, "");
    try {
      const r = await fetch(`${base}/models?key=${encodeURIComponent(apiKey)}`);
      return r.ok ? { ok: true, message: "Gemini API healthy" } : { ok: false, message: `Gemini HTTP ${r.status}` };
    } catch (err) {
      return { ok: false, message: String(err) };
    }
  }
}

export const ADAPTERS: Record<ProviderId, ProviderAdapter> = {
  groq: new OpenAICompatibleAdapter("groq", PROVIDER_DEFAULT_URLS.groq, true),
  nvidia_nim: new OpenAICompatibleAdapter("nvidia_nim", PROVIDER_DEFAULT_URLS.nvidia_nim, true),
  openrouter: new OpenAICompatibleAdapter("openrouter", PROVIDER_DEFAULT_URLS.openrouter, true),
  ollama: new OpenAICompatibleAdapter("ollama", PROVIDER_DEFAULT_URLS.ollama, false),
  gemini: new GeminiAdapter(),
};
