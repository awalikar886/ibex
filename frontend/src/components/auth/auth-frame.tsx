"use client";

import Link from "next/link";
import { Bot, CheckCircle2, ShieldCheck } from "lucide-react";

export function AuthFrame({
  title,
  subtitle,
  footer,
  children,
}: {
  title: string;
  subtitle: string;
  footer: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <div className="grid min-h-dvh lg:grid-cols-2">
      <div className="flex flex-col justify-between bg-background px-6 py-8 sm:px-12">
        <Link href="/" className="inline-flex w-fit items-center gap-2 font-display text-lg font-bold tracking-tight">
          <span className="flex size-7 items-center justify-center rounded-lg bg-brand text-brand-foreground">
            <Bot className="size-4" />
          </span>
          <span>Hermes AI IDE</span>
        </Link>

        <div className="mx-auto w-full max-w-sm py-10">
          <h1 className="font-display text-3xl font-bold tracking-tight">{title}</h1>
          <p className="mt-2 text-sm text-muted-foreground">{subtitle}</p>
          <div className="mt-8">{children}</div>
          <div className="mt-6 text-center text-sm text-muted-foreground">{footer}</div>
        </div>

        <p className="text-xs text-muted-foreground">
          Zero-cost AI inference · Local Windows Agent sandboxing
        </p>
      </div>

      <div className="hidden flex-col justify-between bg-stone-950 p-12 text-stone-100 lg:flex">
        <div className="inline-flex w-fit items-center gap-2 rounded-full border border-white/10 bg-white/5 px-3 py-1 text-xs">
          <ShieldCheck className="size-3.5 text-emerald-400" />
          Strict Free-Only Model Routing
        </div>

        <div className="space-y-6">
          <h2 className="font-display text-3xl font-bold leading-tight">
            One central brain. Your real Windows files. Zero API bills.
          </h2>
          <ul className="space-y-3 text-sm text-stone-300">
            <li className="flex items-center gap-2.5">
              <CheckCircle2 className="size-4 text-brand" />
              Hermes plans, patches, runs tests, and debugs autonomously
            </li>
            <li className="flex items-center gap-2.5">
              <CheckCircle2 className="size-4 text-brand" />
              Automatic fallback strictly across verified $0 free endpoints
            </li>
            <li className="flex items-center gap-2.5">
              <CheckCircle2 className="size-4 text-brand" />
              Live Git diffs, one-click rollback, and explicit approval gates
            </li>
          </ul>
        </div>

        <p className="font-mono text-xs text-stone-500">
          NVIDIA NIM · Google AI Studio · Groq · OpenRouter :free · Cloudflare · Ollama
        </p>
      </div>
    </div>
  );
}
