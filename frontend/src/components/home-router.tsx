"use client";

import dynamic from "next/dynamic";

import { HermesLanding } from "@/components/landing/hermes-landing";
import { useSession } from "@/lib/auth-client";

const IdeWorkbench = dynamic(
  () => import("@/components/ide/ide-workbench").then((m) => m.IdeWorkbench),
  { ssr: false },
);

export function HomeRouter() {
  const { data: session, isPending } = useSession();

  if (!isPending && session?.user) {
    return <IdeWorkbench />;
  }

  return <HermesLanding />;
}
