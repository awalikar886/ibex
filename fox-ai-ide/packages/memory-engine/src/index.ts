import crypto from "node:crypto";
import { buildSemanticVector, cosineSim } from "@fox/context-engine";
import { eq, type FoxDatabase, memories } from "@fox/database";
import { redactSecrets } from "@fox/shared-types";

export type MemoryKind = "project" | "task" | "decision" | "preference";

export class MemoryEngine {
  constructor(private readonly db: FoxDatabase) {}

  public async saveMemory(params: {
    workspaceId?: string | null;
    memoryType: MemoryKind;
    title: string;
    content: string;
    metadata?: Record<string, unknown>;
  }): Promise<{ id: string; version: number; deduplicated: boolean }> {
    const safeTitle = redactSecrets(params.title).slice(0, 200);
    const safeContent = redactSecrets(params.content).slice(0, 4000);
    const hash = crypto
      .createHash("sha256")
      .update(`${params.memoryType}:${safeTitle.toLowerCase()}:${safeContent.toLowerCase()}`)
      .digest("hex");

    const existing = await this.db.query.memories.findFirst({ where: eq(memories.contentHash, hash) });
    const now = new Date().toISOString();
    if (existing) {
      const nextVersion = (existing.version ?? 1) + 1;
      await this.db
        .update(memories)
        .set({ version: nextVersion, updatedAt: now })
        .where(eq(memories.id, existing.id));
      return { id: existing.id, version: nextVersion, deduplicated: true };
    }

    const id = crypto.randomUUID();
    await this.db.insert(memories).values({
      id,
      workspaceId: params.workspaceId ?? null,
      memoryType: params.memoryType,
      title: safeTitle,
      content: safeContent,
      contentHash: hash,
      version: 1,
      metadataJson: JSON.stringify(params.metadata ?? {}),
      createdAt: now,
      updatedAt: now,
    });
    return { id, version: 1, deduplicated: false };
  }

  public async listMemories(workspaceId?: string) {
    if (workspaceId) {
      return this.db.select().from(memories).where(eq(memories.workspaceId, workspaceId));
    }
    return this.db.select().from(memories);
  }

  public async searchMemories(query: string, workspaceId?: string, topK = 6) {
    const rows = await this.listMemories(workspaceId);
    const qVec = buildSemanticVector(query);
    return rows
      .map((r) => ({
        ...r,
        score: cosineSim(qVec, buildSemanticVector(`${r.title}\n${r.content}`)),
      }))
      .sort((a, b) => b.score - a.score)
      .slice(0, topK);
  }

  public async deleteMemory(id: string): Promise<void> {
    await this.db.delete(memories).where(eq(memories.id, id));
  }
}
