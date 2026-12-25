import type { ModelSpec, ProviderId } from "@fox/shared-types";

export class ProviderError extends Error {
  constructor(
    message: string,
    public readonly kind: "auth" | "validation" | "rate_limit" | "transient" | "cancelled",
    public readonly retryable: boolean,
    public readonly statusCode?: number,
  ) {
    super(message);
    this.name = "ProviderError";
  }
}

export interface ChatMessage {
  role: "system" | "user" | "assistant" | "tool";
  content: string;
  name?: string;
  toolCallId?: string;
  toolCalls?: ToolCallRequest[];
}

export interface ToolSchemaDef {
  name: string;
  description: string;
  parameters: Record<string, unknown>;
}

export interface ToolCallRequest {
  id: string;
  name: string;
  arguments: Record<string, unknown>;
}

export interface CompletionRequest {
  spec: ModelSpec;
  baseUrl?: string;
  messages: ChatMessage[];
  tools?: ToolSchemaDef[];
  temperature?: number;
  maxTokens?: number;
  responseFormatJson?: boolean;
  signal?: AbortSignal;
}

export interface CompletionResponse {
  content: string;
  modelId: string;
  providerId: ProviderId;
  toolCalls: ToolCallRequest[];
  promptTokens: number;
  completionTokens: number;
  estimatedCostUsd: number;
  latencyMs: number;
}

export interface StreamChunk {
  type: "delta" | "done";
  delta?: string;
  response?: CompletionResponse;
}

export interface ProviderHealthCheck {
  ok: boolean;
  message: string;
  discoveredModels?: string[];
}

export interface ProviderAdapter {
  readonly providerId: ProviderId;
  readonly defaultBaseUrl: string;
  complete(req: CompletionRequest, apiKey: string | null): Promise<CompletionResponse>;
  stream(req: CompletionRequest, apiKey: string | null): AsyncGenerator<StreamChunk, void, unknown>;
  healthCheck(baseUrl: string | undefined, apiKey: string | null): Promise<ProviderHealthCheck>;
}
