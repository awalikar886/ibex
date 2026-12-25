import {
  ADAPTERS,
  type ChatMessage,
  type CompletionResponse,
  DEFAULT_MODEL_REGISTRY,
  type ProviderAdapter,
  ProviderError,
  type ToolSchemaDef,
} from "@fox/provider-adapters";
import type { ModelSpec, ProviderId } from "@fox/shared-types";

export interface RoutingWeights {
  quality: number;
  capabilityMatch: number;
  reliability: number;
  latency: number;
  budgetEfficiency: number;
}

export const DEFAULT_ROUTING_WEIGHTS: RoutingWeights = {
  quality: 0.30,
  capabilityMatch: 0.25,
  reliability: 0.20,
  latency: 0.15,
  budgetEfficiency: 0.10,
};

export interface RoutingRequirements {
  taskType?: "coding" | "reasoning" | "vision" | "general";
  needsTools?: boolean;
  needsVision?: boolean;
  needsStructuredOutput?: boolean;
  minContextWindow?: number;
  preferredModelId?: string;
  fallbackModelIds?: string[];
  maxCostPerMillion?: number;
}

export interface ModelRuntimeHealth {
  successCount: number;
  failureCount: number;
  latencyEmaMs: number;
  cooldownUntilMs: number;
  circuitOpenUntilMs: number;
}

export function scoreModel(
  spec: ModelSpec,
  req: RoutingRequirements,
  health?: ModelRuntimeHealth,
  weights: RoutingWeights = DEFAULT_ROUTING_WEIGHTS,
): number {
  const quality = spec.qualityScore;

  let capScore = 0.7;
  if (req.taskType === "coding" && spec.capabilities.coding) capScore += 0.15;
  if (req.taskType === "reasoning" && spec.capabilities.reasoning) capScore += 0.15;
  if (req.needsTools && spec.capabilities.toolCalling) capScore += 0.1;
  if (req.needsVision && spec.capabilities.vision) capScore += 0.1;
  capScore = Math.min(1, capScore);

  const totalCalls = (health?.successCount ?? 0) + (health?.failureCount ?? 0);
  const reliability = totalCalls > 0 ? (health?.successCount ?? 0) / totalCalls : 0.9;
  const latencyScore = health?.latencyEmaMs ? Math.max(0, 1 - health.latencyEmaMs / 15_000) : 0.8;

  const avgCost = (spec.inputCostPerMillion + spec.outputCostPerMillion) / 2;
  const budgetEfficiency = avgCost === 0 ? 1.0 : Math.max(0, 1 - avgCost / 20);

  const prefBonus = req.preferredModelId === spec.id ? 0.5 : 0;

  return (
    prefBonus +
    weights.quality * quality +
    weights.capabilityMatch * capScore +
    weights.reliability * reliability +
    weights.latency * latencyScore +
    weights.budgetEfficiency * budgetEfficiency
  );
}

export class ModelRouter {
  private readonly health = new Map<string, ModelRuntimeHealth>();

  constructor(
    private readonly specs: ModelSpec[] = DEFAULT_MODEL_REGISTRY,
    private readonly adapters: Record<ProviderId, ProviderAdapter> = ADAPTERS,
    private readonly weights: RoutingWeights = DEFAULT_ROUTING_WEIGHTS,
  ) {}

  public selectCandidates(
    req: RoutingRequirements,
    enabledProviders: Set<ProviderId>,
  ): ModelSpec[] {
    const now = Date.now();
    const filtered = this.specs.filter((s) => {
      if (!enabledProviders.has(s.providerId)) return false;
      if (req.needsTools && !s.capabilities.toolCalling) return false;
      if (req.needsVision && !s.capabilities.vision) return false;
      if (req.needsStructuredOutput && !s.capabilities.structuredOutput) return false;
      if (req.minContextWindow && s.contextWindow < req.minContextWindow) return false;
      if (req.maxCostPerMillion !== undefined) {
        const avg = (s.inputCostPerMillion + s.outputCostPerMillion) / 2;
        if (avg > req.maxCostPerMillion) return false;
      }
      const h = this.health.get(s.id);
      if (h && (h.cooldownUntilMs > now || h.circuitOpenUntilMs > now)) return false;
      return true;
    });

    filtered.sort(
      (a, b) =>
        scoreModel(b, req, this.health.get(b.id), this.weights) -
        scoreModel(a, req, this.health.get(a.id), this.weights),
    );
    return filtered;
  }

  public getHealthSnapshot(): Record<string, ModelRuntimeHealth> {
    return Object.fromEntries(this.health.entries());
  }

  private recordSuccess(modelId: string, latencyMs: number): void {
    const cur = this.health.get(modelId) ?? {
      successCount: 0,
      failureCount: 0,
      latencyEmaMs: latencyMs,
      cooldownUntilMs: 0,
      circuitOpenUntilMs: 0,
    };
    cur.successCount += 1;
    cur.latencyEmaMs = cur.latencyEmaMs ? cur.latencyEmaMs * 0.7 + latencyMs * 0.3 : latencyMs;
    cur.cooldownUntilMs = 0;
    cur.circuitOpenUntilMs = 0;
    this.health.set(modelId, cur);
  }

  private recordFailure(modelId: string, err: ProviderError): void {
    const cur = this.health.get(modelId) ?? {
      successCount: 0,
      failureCount: 0,
      latencyEmaMs: 0,
      cooldownUntilMs: 0,
      circuitOpenUntilMs: 0,
    };
    cur.failureCount += 1;
    const now = Date.now();
    if (err.kind === "rate_limit") {
      cur.cooldownUntilMs = now + 60_000;
    } else if (err.kind === "auth" || cur.failureCount >= 3) {
      cur.circuitOpenUntilMs = now + 120_000;
    }
    this.health.set(modelId, cur);
  }

  public async routeAndComplete(params: {
    requirements: RoutingRequirements;
    messages: ChatMessage[];
    tools?: ToolSchemaDef[];
    temperature?: number;
    getApiKey: (providerId: ProviderId) => Promise<string | null> | string | null;
    enabledProviders: Set<ProviderId>;
    signal?: AbortSignal;
    maxFallbacks?: number;
  }): Promise<CompletionResponse> {
    const candidates = this.selectCandidates(params.requirements, params.enabledProviders);
    if (candidates.length === 0) {
      throw new ProviderError("No eligible models satisfy capability & provider availability.", "validation", false);
    }

    const limit = Math.min(candidates.length, params.maxFallbacks ?? 5);
    const errors: string[] = [];

    for (let i = 0; i < limit; i++) {
      const spec = candidates[i];
      if (params.signal?.aborted) {
        throw new ProviderError("Task cancelled by user", "cancelled", false);
      }
      const adapter = this.adapters[spec.providerId];
      const apiKey = await params.getApiKey(spec.providerId);
      try {
        const res = await adapter.complete(
          {
            spec,
            messages: params.messages,
            tools: params.tools,
            temperature: params.temperature,
            signal: params.signal,
          },
          apiKey,
        );
        this.recordSuccess(spec.id, res.latencyMs);
        return res;
      } catch (err) {
        if (err instanceof ProviderError) {
          if (err.kind === "cancelled") throw err;
          // Non-retryable client request/validation issues (except per-provider auth failure which can fail over to another provider)
          if (err.kind === "validation") throw err;
          this.recordFailure(spec.id, err);
          errors.push(`${spec.id}: ${err.message}`);
          continue;
        }
        throw err;
      }
    }

    throw new ProviderError(`All fallback models failed: ${errors.join(" | ")}`, "transient", true);
  }
}
