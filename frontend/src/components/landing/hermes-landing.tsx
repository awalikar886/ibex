"use client";

import Link from "next/link";
import {
  ArrowRight,
  Bot,
  CheckCircle2,
  Cpu,
  FolderGit2,
  GitCompare,
  Laptop,
  ShieldCheck,
  Sparkles,
  TerminalSquare,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

const FREE_PROVIDERS = [
  "Google AI Studio (Gemini Free)",
  "NVIDIA Build / NIM",
  "GroqCloud Free Tier",
  "OpenRouter :free",
  "Cloudflare Workers AI",
  "Local Ollama",
];

const CAPABILITIES = [
  {
    icon: Bot,
    title: "Hermes Orchestration Brain",
    description:
      "Analyzes your actual repository, breaks goals into plans, delegates subtasks by capability, runs tests, and debugs failures automatically.",
  },
  {
    icon: Cpu,
    title: "Zero-Cost Model Router",
    description:
      "Routes planning, coding, debugging, review, and vision exclusively to verified $0 free-tier endpoints — never falling back to paid APIs.",
  },
  {
    icon: Laptop,
    title: "Windows Local Agent",
    description:
      "Connects outbound over authenticated WebSockets with strict folder sandboxing, live file watching, Git diffs, rollback, and approval gates.",
  },
];

export function HermesLanding() {
  return (
    <div className="min-h-dvh bg-canvas text-foreground">
      {/* Top Bar */}
      <header className="sticky top-0 z-30 border-b bg-background/85 backdrop-blur">
        <div className="mx-auto flex h-16 max-w-6xl items-center justify-between px-4 sm:px-6">
          <Link href="/" className="flex items-center gap-2.5 font-display text-lg font-bold tracking-tight">
            <span className="flex size-8 items-center justify-center rounded-xl bg-brand text-brand-foreground shadow-xs">
              <Bot className="size-4" />
            </span>
            <span>Hermes AI IDE</span>
          </Link>

          <nav className="flex items-center gap-2">
            <Button asChild variant="ghost" size="sm">
              <Link href="/sign-in">Sign in</Link>
            </Button>
            <Button asChild size="sm" className="rounded-full bg-brand text-brand-foreground hover:bg-brand/90">
              <Link href="/sign-up">
                Launch IDE
                <ArrowRight className="size-3.5" />
              </Link>
            </Button>
          </nav>
        </div>
      </header>

      {/* Hero Section */}
      <main className="mx-auto max-w-6xl px-4 pt-14 pb-24 sm:px-6 md:pt-20">
        <div className="mx-auto max-w-3xl text-center">
          <Badge variant="secondary" className="mb-5 gap-1.5 rounded-full px-3 py-1 text-xs font-medium">
            <ShieldCheck className="size-3.5 text-emerald-600" />
            100% Free-Tier AI Routing · Real Local Windows Execution
          </Badge>

          <h1 className="font-display text-4xl font-extrabold tracking-tight sm:text-6xl">
            Autonomous coding, <span className="text-brand">powered by Hermes</span> and free AI.
          </h1>

          <p className="mx-auto mt-5 max-w-2xl text-base leading-relaxed text-muted-foreground sm:text-lg">
            Select any local project folder on Windows. Hermes plans the work, routes across verified zero-cost models, edits files with live Git diffs, runs tests, and pauses for your approval before risky actions.
          </p>

          <div className="mt-8 flex flex-wrap items-center justify-center gap-3">
            <Button asChild size="lg" className="rounded-full bg-brand px-6 text-brand-foreground hover:bg-brand/90">
              <Link href="/sign-up">
                Open Hermes Workspace
                <ArrowRight className="size-4" />
              </Link>
            </Button>
            <Button asChild size="lg" variant="outline" className="rounded-full px-6">
              <Link href="/sign-in">Sign in to existing account</Link>
            </Button>
          </div>
        </div>

        {/* Interactive IDE Preview Stage */}
        <section className="relative mt-14 overflow-hidden rounded-3xl border bg-stone-950 p-4 text-stone-100 shadow-2xl sm:p-6">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/10 pb-4">
            <div className="flex items-center gap-2 text-xs">
              <span className="flex size-2.5 rounded-full bg-emerald-400" />
              <span className="font-mono text-stone-300">E:\Projects\my-app</span>
              <Badge className="bg-white/10 text-[10px] text-white hover:bg-white/10">Windows Agent Online</Badge>
            </div>
            <div className="flex items-center gap-2 text-xs text-stone-400">
              <Sparkles className="size-3.5 text-brand" />
              <span>Auto Router: Gemini 2.5 Flash · NVIDIA Qwen Coder · Groq Llama 3.3 ($0.00)</span>
            </div>
          </div>

          <div className="mt-4 grid gap-4 md:grid-cols-[220px_1fr_300px]">
            <div className="rounded-2xl border border-white/10 bg-white/[0.03] p-3 font-mono text-xs text-stone-300">
              <p className="mb-2 flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-stone-400">
                <FolderGit2 className="size-3.5" /> Explorer
              </p>
              <ul className="space-y-1.5">
                <li className="text-stone-400">src/</li>
                <li className="rounded bg-white/10 px-2 py-1 text-white">  app/page.tsx</li>
                <li className="px-2 text-emerald-400">  api/health.ts [M]</li>
                <li className="px-2">tests/app.test.ts</li>
              </ul>
            </div>

            <div className="rounded-2xl border border-white/10 bg-white/[0.03] p-3 font-mono text-xs">
              <div className="mb-2 flex items-center justify-between text-[11px] text-stone-400">
                <span className="flex items-center gap-1.5">
                  <GitCompare className="size-3.5" /> Live Git Diff
                </span>
                <span className="flex items-center gap-1 text-emerald-400">
                  <TerminalSquare className="size-3.5" /> pytest: 8/8 passed
                </span>
              </div>
              <pre className="space-y-1 overflow-x-auto text-[11px] leading-relaxed">
                <div className="text-stone-400">@@ -14,3 +14,5 @@ export async function GET() {"{"}</div>
                <div className="bg-red-500/15 px-1 text-red-300">- return Response.json({"{"} ok: false {"}"})</div>
                <div className="bg-emerald-500/15 px-1 text-emerald-300">+ return Response.json({"{"} ok: true, hermes: &quot;ready&quot; {"}"})</div>
              </pre>
            </div>

            <div className="rounded-2xl border border-white/10 bg-white/[0.03] p-3 text-xs">
              <p className="mb-2 flex items-center gap-1.5 font-semibold text-white">
                <Bot className="size-3.5 text-brand" /> Hermes Execution Plan
              </p>
              <ul className="space-y-2 text-[11px] text-stone-300">
                <li className="flex items-center gap-2">
                  <CheckCircle2 className="size-3.5 text-emerald-400" />
                  1. Inspect workspace & routes
                </li>
                <li className="flex items-center gap-2">
                  <CheckCircle2 className="size-3.5 text-emerald-400" />
                  2. Apply patch via Windows Agent
                </li>
                <li className="flex items-center gap-2">
                  <CheckCircle2 className="size-3.5 text-emerald-400" />
                  3. Run test suite & code review
                </li>
              </ul>
            </div>
          </div>
        </section>

        {/* Feature Cards */}
        <section className="mt-16 grid gap-5 md:grid-cols-3">
          {CAPABILITIES.map((cap) => (
            <div
              key={cap.title}
              className="rounded-2xl border bg-background p-6 shadow-[0_1px_2px_rgb(0_0_0/0.04)]"
            >
              <span className="flex size-10 items-center justify-center rounded-xl bg-brand/10 text-brand">
                <cap.icon className="size-5" />
              </span>
              <h2 className="mt-4 font-display text-lg font-bold">{cap.title}</h2>
              <p className="mt-2 text-sm leading-relaxed text-muted-foreground">{cap.description}</p>
            </div>
          ))}
        </section>

        {/* Supported Free Providers */}
        <section className="mt-14 rounded-2xl border bg-background p-6 text-center">
          <p className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
            Verified Zero-Cost Providers Only
          </p>
          <div className="mt-4 flex flex-wrap items-center justify-center gap-2">
            {FREE_PROVIDERS.map((name) => (
              <Badge key={name} variant="secondary" className="px-3 py-1 text-xs font-normal">
                {name}
              </Badge>
            ))}
          </div>
        </section>
      </main>
    </div>
  );
}
