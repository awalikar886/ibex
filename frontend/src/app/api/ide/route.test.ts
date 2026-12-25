import { beforeEach, describe, expect, it, vi } from "vitest";

const getServerSessionMock = vi.fn();
const fetchBackendMock = vi.fn();

vi.mock("@/server/session", () => ({
  getServerSession: () => getServerSessionMock(),
}));

vi.mock("@/server/backend-api", () => ({
  fetchBackend: (...args: unknown[]) => fetchBackendMock(...args),
  createProxyResponse: (upstream: Response) =>
    new Response(upstream.body, { status: upstream.status, headers: upstream.headers }),
  createTextProxyResponse: async (upstream: Response) =>
    new Response(await upstream.text(), { status: upstream.status, headers: upstream.headers }),
}));

import { GET, POST } from "./[...path]/route";
import { POST as issueWsToken } from "./ws-token/route";

describe("/api/ide proxy routes", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("rejects unauthenticated callers", async () => {
    getServerSessionMock.mockResolvedValueOnce(null);
    const response = await GET(new Request("http://localhost:3107/api/ide/workspaces"), {
      params: Promise.resolve({ path: ["workspaces"] }),
    });
    expect(response.status).toBe(401);
  });

  it("forwards authenticated GET requests to /ide/*", async () => {
    getServerSessionMock.mockResolvedValueOnce({ user: { id: "user-123" } });
    fetchBackendMock.mockResolvedValueOnce(
      new Response(JSON.stringify([{ id: "ws-1" }]), { status: 200 }),
    );

    const response = await GET(
      new Request("http://localhost:3107/api/ide/workspaces?active=1"),
      { params: Promise.resolve({ path: ["workspaces"] }) },
    );

    expect(response.status).toBe(200);
    expect(fetchBackendMock).toHaveBeenCalledWith(
      "/ide/workspaces?active=1",
      expect.objectContaining({ method: "GET", userId: "user-123" }),
    );
  });

  it("forwards POST body and content-type", async () => {
    getServerSessionMock.mockResolvedValueOnce({ user: { id: "user-123" } });
    fetchBackendMock.mockResolvedValueOnce(
      new Response(JSON.stringify({ id: "run-1" }), { status: 200 }),
    );

    const response = await POST(
      new Request("http://localhost:3107/api/ide/runs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ prompt: "hello" }),
      }),
      { params: Promise.resolve({ path: ["runs"] }) },
    );

    expect(response.status).toBe(200);
    expect(fetchBackendMock).toHaveBeenCalledWith(
      "/ide/runs",
      expect.objectContaining({
        method: "POST",
        userId: "user-123",
        body: JSON.stringify({ prompt: "hello" }),
      }),
    );
  });

  it("issues ws-token only for authenticated users", async () => {
    getServerSessionMock.mockResolvedValueOnce({ user: { id: "user-123" } });
    fetchBackendMock.mockResolvedValueOnce(
      new Response(JSON.stringify({ token: "t", expires_at: 123, ws_base_url: "ws://localhost:8000" }), {
        status: 200,
      }),
    );

    const response = await issueWsToken(new Request("http://localhost:3107/api/ide/ws-token", { method: "POST" }));
    expect(response.status).toBe(200);
    expect(fetchBackendMock).toHaveBeenCalledWith(
      "/ide/ws-token",
      expect.objectContaining({ method: "POST", userId: "user-123" }),
    );
  });
});
