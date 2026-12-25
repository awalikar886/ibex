import { NextResponse } from "next/server";

import { createTextProxyResponse, fetchBackend } from "@/server/backend-api";
import { getServerSession } from "@/server/session";

export async function POST(request: Request) {
  const session = await getServerSession();
  if (!session?.user?.id) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  const upstream = await fetchBackend("/ide/ws-token", {
    method: "POST",
    signal: request.signal,
    userId: session.user.id,
    cache: "no-store",
  });

  return createTextProxyResponse(upstream);
}
