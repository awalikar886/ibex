"use client";

import { PageError } from "@/components/app/page-state";

export default function ErrorPage({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return <PageError message={error.message || "Unexpected error"} retry={reset} />;
}
