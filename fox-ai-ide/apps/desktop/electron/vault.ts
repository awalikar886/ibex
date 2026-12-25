import { safeStorage } from "electron";
import fs from "node:fs";
import path from "node:path";

/**
 * OS-backed credential storage using Electron safeStorage (Windows DPAPI).
 * Plaintext secrets never touch SQLite or Electron renderer state.
 */
export class CredentialVault {
  private readonly storePath: string;

  constructor(userDataDir: string) {
    this.storePath = path.join(userDataDir, "fox_credentials.vault.json");
  }

  private readStore(): Record<string, string> {
    if (!fs.existsSync(this.storePath)) return {};
    try {
      return JSON.parse(fs.readFileSync(this.storePath, "utf8")) as Record<string, string>;
    } catch {
      return {};
    }
  }

  private writeStore(data: Record<string, string>): void {
    fs.mkdirSync(path.dirname(this.storePath), { recursive: true });
    fs.writeFileSync(this.storePath, JSON.stringify(data, null, 2), "utf8");
  }

  public setSecret(refKey: string, plaintext: string): { prefix: string } {
    if (!safeStorage.isEncryptionAvailable()) {
      throw new Error("OS credential encryption (safeStorage) is unavailable on this host.");
    }
    const encrypted = safeStorage.encryptString(plaintext).toString("base64");
    const store = this.readStore();
    store[refKey] = encrypted;
    this.writeStore(store);
    const trimmed = plaintext.trim();
    return { prefix: trimmed.length >= 6 ? `${trimmed.slice(0, 4)}...${trimmed.slice(-2)}` : "***" };
  }

  public getSecret(refKey: string): string | null {
    const store = this.readStore();
    const b64 = store[refKey];
    if (!b64) return null;
    if (!safeStorage.isEncryptionAvailable()) return null;
    return safeStorage.decryptString(Buffer.from(b64, "base64"));
  }

  public hasSecret(refKey: string): boolean {
    const store = this.readStore();
    return Boolean(store[refKey]);
  }
}
