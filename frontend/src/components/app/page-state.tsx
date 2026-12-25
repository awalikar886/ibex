"use client";

import { AlertCircle, Loader2, RotateCcw } from "lucide-react";
import { Button } from "@/components/ui/button";

export function PageLoading({ label = "Loading..." }: { label?: string }) {
  return (
    <div
      role="status"
      aria-label={label}
      className="flex min-h-[60dvh] flex-col items-center justify-center gap-3 p-6 text-sm text-muted-foreground"
    >
      <Loader2 className="size-6 animate-spin text-brand" />
      <span>{label}</span>
    </div>
  );
}

export function PageError({ message, retry }: { message: string; retry?: () => void }) {
  return (
    <div className="mx-auto max-w-md px-4 py-20 text-center">
      <div className="mx-auto flex size-11 items-center justify-center rounded-full bg-destructive/10 text-destructive">
        <AlertCircle className="size-5" />
      </div>
      <h2 className="mt-4 font-display text-lg font-semibold">Something went wrong</h2>
      <p className="mt-1 text-sm text-muted-foreground">{message}</p>
      {retry && (
        <Button onClick={retry} variant="outline" size="sm" className="mt-5 gap-1.5">
          <RotateCcw className="size-3.5" />
          Retry
        </Button>
      )}
    </div>
  );
}
