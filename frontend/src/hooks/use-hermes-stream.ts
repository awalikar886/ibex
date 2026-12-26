"use client";

import { useEffect, useRef, useState } from "react";

export interface StreamEvent {
  type: string;
  [key: string]: unknown;
}

export function useHermesStream({
  channelPath,
  enabled,
  onEvent,
}: {
  channelPath: string | null;
  enabled: boolean;
  onEvent: (event: StreamEvent) => void;
}) {
  const onEventRef = useRef(onEvent);
  onEventRef.current = onEvent;
  const [connected, setConnected] = useState(false);

  useEffect(() => {
    if (!enabled || !channelPath) {
      setConnected(false);
      return;
    }

    let disposed = false;
    let ws: WebSocket | null = null;
    let retryTimer: ReturnType<typeof setTimeout> | null = null;

    const connect = async () => {
      try {
        const res = await fetch("/api/ide/ws-token", { method: "POST", cache: "no-store" });
        if (!res.ok || disposed) return;
        const { token, ws_base_url } = (await res.json()) as {
          token: string;
          ws_base_url: string;
        };
        if (disposed) return;

        const base = (process.env.NEXT_PUBLIC_WS_URL || ws_base_url).replace(/\/$/, "");
        ws = new WebSocket(`${base}${channelPath}?token=${encodeURIComponent(token)}`);
        ws.onopen = () => {
          if (!disposed) setConnected(true);
        };
        ws.onmessage = (msg) => {
          try {
            const parsed = JSON.parse(msg.data) as StreamEvent;
            if (parsed.type !== "heartbeat") {
              onEventRef.current(parsed);
            }
          } catch {
            // Ignore malformed frame
          }
        };
        ws.onclose = () => {
          if (!disposed) {
            setConnected(false);
            retryTimer = setTimeout(() => void connect(), 3000);
          }
        };
        ws.onerror = () => {
          ws?.close();
        };
      } catch {
        if (!disposed) {
          retryTimer = setTimeout(() => void connect(), 4000);
        }
      }
    };

    void connect();

    return () => {
      disposed = true;
      setConnected(false);
      if (retryTimer) clearTimeout(retryTimer);
      if (ws) {
        ws.onopen = null;
        ws.onmessage = null;
        ws.onclose = null;
        ws.onerror = null;
        try {
          ws.close();
        } catch {
          // Ignore close errors if connection was not established yet
        }
      }
    };
  }, [channelPath, enabled]);

  return { connected };
}
