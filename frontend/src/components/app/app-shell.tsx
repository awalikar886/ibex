"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Bell,
  Bot,
  Cpu,
  Gauge,
  History,
  Laptop,
  LogOut,
  Plus,
  Search,
  Server,
  Settings,
  ShieldCheck,
  TerminalSquare,
  User as UserIcon,
} from "lucide-react";

import { ThemeToggle } from "@/components/theme-toggle";
import { useAppTheme } from "@/components/theme-provider";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Kbd } from "@/components/ui/kbd";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { signOut, useSession } from "@/lib/auth-client";
import type { AgentRunInfo, PlatformNotificationInfo } from "@/lib/ide-types";
import { cn } from "@/lib/utils";

type NavItem = {
  href: string;
  label: string;
  icon: typeof TerminalSquare;
  match: (path: string) => boolean;
};

const NAV: NavItem[] = [
  { href: "/ide", label: "IDE Workbench", icon: TerminalSquare, match: (p) => p === "/" || p.startsWith("/ide") },
  { href: "/runs", label: "Run History", icon: History, match: (p) => p.startsWith("/runs") },
  { href: "/providers", label: "Free Providers", icon: Cpu, match: (p) => p.startsWith("/providers") },
  { href: "/agents", label: "Windows Agent", icon: Laptop, match: (p) => p.startsWith("/agents") },
  { href: "/performance", label: "Performance", icon: Gauge, match: (p) => p.startsWith("/performance") },
  { href: "/security", label: "Security", icon: ShieldCheck, match: (p) => p.startsWith("/security") },
  { href: "/infra", label: "Infrastructure", icon: Server, match: (p) => p.startsWith("/infra") },
  { href: "/settings", label: "Settings", icon: Settings, match: (p) => p.startsWith("/settings") },
];

export function AppShell({
  children,
  hideSidebar = false,
}: {
  children: React.ReactNode;
  hideSidebar?: boolean;
}) {
  const { data: session } = useSession();
  const pathname = usePathname() ?? "/";
  const router = useRouter();
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [notifOpen, setNotifOpen] = useState(false);
  const [notifications, setNotifications] = useState<PlatformNotificationInfo[]>([]);
  const [unreadCount, setUnreadCount] = useState(0);

  const user = session?.user;

  useEffect(() => {
    if (!user) return;
    void fetch("/api/ide/notifications", { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null))
      .then((data: { unread_count?: number; notifications?: PlatformNotificationInfo[] } | null) => {
        if (data?.notifications) {
          setNotifications(data.notifications);
          setUnreadCount(data.unread_count ?? 0);
        }
      })
      .catch(() => {});
  }, [user]);
  useAppTheme(Boolean(user));

  // Keep the IDE workbench wide by compacting the sidebar on /ide or signed-in /
  const compact = pathname === "/" || pathname.startsWith("/ide");

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setPaletteOpen((open) => !open);
      }
    };
    const onCustomOpen = () => setPaletteOpen(true);
    window.addEventListener("keydown", onKey);
    window.addEventListener("fox-open-command-palette", onCustomOpen);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("fox-open-command-palette", onCustomOpen);
    };
  }, []);

  const handleSignOut = async () => {
    await signOut();
    router.push("/");
    router.refresh();
  };

  return (
    <div data-app-shell={user ? "" : undefined} className={cn(user && "flex min-h-dvh bg-canvas")}>
      {user && !hideSidebar ? (
        <aside
          className={cn(
            "sticky top-0 hidden h-dvh shrink-0 flex-col border-r border-sidebar-border bg-sidebar md:flex",
            compact ? "w-16 items-center px-2" : "w-60 px-3",
          )}
        >
          <Link
            href="/ide"
            className={cn(
              "flex h-14 items-center gap-2 font-display text-lg font-bold tracking-tight",
              compact ? "justify-center" : "px-2",
            )}
          >
            <span className="flex size-7 shrink-0 items-center justify-center rounded-lg bg-brand text-brand-foreground">
              <Bot className="size-4" />
            </span>
            {!compact && <span>Hermes IDE</span>}
          </Link>

          <SidebarLink
            compact={compact}
            href="/ide"
            label="New Agent Task"
            className="mb-4 bg-foreground text-background hover:bg-foreground/90 hover:text-background"
          >
            <Plus className="size-4" />
          </SidebarLink>

          <nav aria-label="Main navigation" className="flex w-full flex-col gap-0.5">
            {NAV.map((item) => {
              const active = item.match(pathname);
              return (
                <SidebarLink
                  key={item.href}
                  compact={compact}
                  href={item.href}
                  label={item.label}
                  active={active}
                >
                  <item.icon className="size-4" />
                </SidebarLink>
              );
            })}
          </nav>

          <button
            type="button"
            onClick={() => setPaletteOpen(true)}
            className={cn(
              "mt-4 flex h-9 w-full items-center gap-2 rounded-lg border border-sidebar-border bg-background text-sm text-muted-foreground transition-colors hover:text-foreground",
              compact ? "justify-center px-0" : "px-2.5",
            )}
            aria-label="Command palette"
          >
            <Search className="size-4 shrink-0" />
            {!compact && (
              <>
                <span className="flex-1 text-left">Jump to…</span>
                <Kbd>⌘K</Kbd>
              </>
            )}
          </button>

          <div className="mt-auto flex w-full flex-col gap-2 pb-3">
            <button
              type="button"
              onClick={() => setNotifOpen((o) => !o)}
              aria-label="Notification Center"
              className={cn(
                "flex h-8 w-full items-center gap-2 rounded-lg border border-sidebar-border bg-background text-xs text-muted-foreground hover:text-foreground",
                compact ? "justify-center px-0" : "justify-between px-2.5",
              )}
            >
              <span className="inline-flex items-center gap-1.5">
                <Bell className="size-3.5" />
                {!compact && <span>Notifications</span>}
              </span>
              {unreadCount > 0 && (
                <span className="rounded-full bg-brand px-1.5 text-[10px] font-semibold text-brand-foreground">
                  {unreadCount}
                </span>
              )}
            </button>
            <div className={cn("flex items-center", compact ? "justify-center" : "justify-between px-1")}>
              {!compact && <span className="text-xs text-muted-foreground">Appearance</span>}
              <ThemeToggle tooltipSide={compact ? "right" : "top"} />
            </div>

            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <button
                  type="button"
                  className={cn(
                    "flex w-full items-center gap-2.5 rounded-lg border border-sidebar-border bg-background p-1.5 text-left text-xs transition-colors hover:bg-sidebar-accent",
                    compact && "justify-center p-1",
                  )}
                >
                  <Avatar className="size-7 shrink-0">
                    <AvatarFallback className="bg-brand/15 text-xs font-semibold text-brand">
                      {(user.name || user.email || "U").slice(0, 2).toUpperCase()}
                    </AvatarFallback>
                  </Avatar>
                  {!compact && (
                    <div className="min-w-0 flex-1">
                      <p className="truncate font-medium">{user.name || "Developer"}</p>
                      <p className="truncate text-[11px] text-muted-foreground">{user.email}</p>
                    </div>
                  )}
                </button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="start" side={compact ? "right" : "top"} className="w-56">
                <div className="px-2 py-1.5 text-xs">
                  <p className="font-medium">{user.name || "Developer"}</p>
                  <p className="truncate text-muted-foreground">{user.email}</p>
                </div>
                <DropdownMenuSeparator />
                <DropdownMenuItem asChild>
                  <Link href="/settings" className="gap-2">
                    <UserIcon className="size-3.5" />
                    Settings
                  </Link>
                </DropdownMenuItem>
                <DropdownMenuItem onSelect={() => void handleSignOut()} className="gap-2 text-destructive">
                  <LogOut className="size-3.5" />
                  Sign out
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
        </aside>
      ) : null}

      <div className={cn(user && "flex min-w-0 flex-1 flex-col pb-16 md:pb-0")}>
        {user && (
          <header className="sticky top-0 z-30 flex h-14 items-center justify-between border-b bg-background/85 px-4 backdrop-blur md:hidden">
            <Link href="/ide" className="flex items-center gap-2 font-display text-base font-bold tracking-tight">
              <span className="flex size-6 items-center justify-center rounded-md bg-brand text-brand-foreground">
                <Bot className="size-3.5" />
              </span>
              Hermes IDE
            </Link>
            <div className="flex items-center gap-1">
              <ThemeToggle tooltipSide="bottom" />
              <button
                type="button"
                onClick={() => setPaletteOpen(true)}
                aria-label="Search"
                className="rounded-lg p-2 text-muted-foreground hover:bg-accent"
              >
                <Search className="size-4" />
              </button>
            </div>
          </header>
        )}
        {children}
      </div>

      {user && (
        <nav
          aria-label="Mobile navigation"
          className="fixed inset-x-0 bottom-0 z-40 grid grid-cols-5 border-t bg-background/95 backdrop-blur md:hidden"
        >
          {NAV.map((item) => {
            const active = item.match(pathname);
            return (
              <Link
                key={item.href}
                href={item.href}
                className={cn(
                  "flex h-14 flex-col items-center justify-center gap-0.5 text-[10px] font-medium",
                  active ? "text-foreground" : "text-muted-foreground",
                )}
              >
                <item.icon className={cn("size-4", active && "text-brand")} />
                <span className="truncate">{item.label.split(" ")[0]}</span>
              </Link>
            );
          })}
        </nav>
      )}

      {user && <CommandPalette open={paletteOpen} onOpenChange={setPaletteOpen} />}
      {user && notifOpen && (
        <Dialog open={notifOpen} onOpenChange={setNotifOpen}>
          <DialogContent className="max-w-md">
            <DialogTitle className="text-sm font-semibold">Activity &amp; Approval Notifications</DialogTitle>
            <div className="max-h-72 space-y-1.5 overflow-y-auto text-xs">
              {notifications.length === 0 ? (
                <p className="py-6 text-center text-muted-foreground">No pending notifications.</p>
              ) : (
                notifications.slice(0, 12).map((n) => (
                  <div key={n.id} className="flex items-center justify-between gap-2 rounded-lg border p-2">
                    <div>
                      <div className="font-medium">{n.title}</div>
                      <div className="text-[10px] text-muted-foreground">
                        {n.severity} · {n.event_type}
                      </div>
                    </div>
                    {!n.read && (
                      <button
                        type="button"
                        onClick={() => {
                          void fetch(`/api/ide/notifications/${n.id}/read`, { method: "POST" }).then((r) => {
                            if (r.ok) {
                              setNotifications((prev) => prev.map((x) => (x.id === n.id ? { ...x, read: true } : x)));
                              setUnreadCount((c) => Math.max(0, c - 1));
                            }
                          });
                        }}
                        className="rounded border px-2 py-0.5 text-[10px] hover:bg-accent"
                      >
                        Mark read
                      </button>
                    )}
                  </div>
                ))
              )}
            </div>
          </DialogContent>
        </Dialog>
      )}
    </div>
  );
}

function SidebarLink({
  href,
  label,
  active,
  compact,
  className,
  children,
}: {
  href: string;
  label: string;
  active?: boolean;
  compact: boolean;
  className?: string;
  children: React.ReactNode;
}) {
  const link = (
    <Link
      href={href}
      aria-current={active ? "page" : undefined}
      aria-label={compact ? label : undefined}
      className={cn(
        "flex h-9 w-full items-center gap-2.5 rounded-lg text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
        compact ? "justify-center" : "px-2.5",
        active
          ? "bg-background text-foreground shadow-xs ring-1 ring-sidebar-border"
          : "text-muted-foreground hover:bg-sidebar-accent hover:text-foreground",
        className,
      )}
    >
      {children}
      {!compact && <span className="flex-1 truncate">{label}</span>}
    </Link>
  );
  if (!compact) return link;
  return (
    <Tooltip>
      <TooltipTrigger asChild>{link}</TooltipTrigger>
      <TooltipContent side="right">{label}</TooltipContent>
    </Tooltip>
  );
}

function CommandPalette({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const router = useRouter();
  const [query, setQuery] = useState("");
  const [runs, setRuns] = useState<AgentRunInfo[]>([]);
  const [active, setActive] = useState(0);
  const listRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    setQuery("");
    setActive(0);
    void fetch("/api/ide/runs?limit=15", { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : []))
      .then((data) => {
        if (Array.isArray(data)) setRuns(data as AgentRunInfo[]);
      })
      .catch(() => {});
  }, [open]);

  const entries = useMemo(() => {
    const q = query.trim().toLowerCase();
    const base = NAV.map((item) => ({
      id: item.href,
      label: item.label,
      hint: item.href,
      href: item.href,
      icon: item.icon,
    }));
    const runItems = runs.slice(0, 8).map((r) => ({
      id: r.id,
      label: r.prompt.slice(0, 72),
      hint: r.status,
      href: `/ide?runId=${encodeURIComponent(r.id)}`,
      icon: History,
    }));
    return [...base, ...runItems].filter(
      (e) => !q || e.label.toLowerCase().includes(q) || e.hint.toLowerCase().includes(q),
    );
  }, [query, runs]);

  const go = useCallback(
    (entry: (typeof entries)[number] | undefined) => {
      if (!entry) return;
      onOpenChange(false);
      router.push(entry.href);
    },
    [onOpenChange, router],
  );

  useEffect(() => {
    listRef.current?.querySelector(`[data-index="${active}"]`)?.scrollIntoView({ block: "nearest" });
  }, [active]);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent showCloseButton={false} className="top-[18%] max-w-xl translate-y-0 gap-0 overflow-hidden p-0">
        <DialogTitle className="sr-only">Command Palette</DialogTitle>
        <div className="flex items-center gap-3 border-b px-4">
          <Search className="size-4 text-muted-foreground" />
          <input
            autoFocus
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setActive(0);
            }}
            onKeyDown={(e) => {
              if (e.key === "ArrowDown") {
                e.preventDefault();
                setActive((i) => Math.min(entries.length - 1, i + 1));
              }
              if (e.key === "ArrowUp") {
                e.preventDefault();
                setActive((i) => Math.max(0, i - 1));
              }
              if (e.key === "Enter") {
                e.preventDefault();
                go(entries[active]);
              }
            }}
            placeholder="Jump to workspace, providers, or recent Hermes runs…"
            className="h-12 flex-1 bg-transparent text-sm outline-none placeholder:text-muted-foreground"
          />
          <Kbd>esc</Kbd>
        </div>
        <div ref={listRef} className="max-h-80 overflow-y-auto p-1.5" role="listbox">
          {entries.length === 0 ? (
            <p className="px-3 py-8 text-center text-sm text-muted-foreground">
              Nothing matches &ldquo;{query}&rdquo;.
            </p>
          ) : (
            entries.map((entry, idx) => (
              <button
                key={entry.id}
                type="button"
                role="option"
                aria-selected={idx === active}
                data-index={idx}
                onMouseMove={() => setActive(idx)}
                onClick={() => go(entry)}
                className={cn(
                  "flex w-full items-center gap-3 rounded-lg px-3 py-2 text-left text-sm",
                  idx === active && "bg-accent",
                )}
              >
                <entry.icon className="size-4 shrink-0 text-muted-foreground" />
                <span className="min-w-0 flex-1 truncate">{entry.label}</span>
                <span className="shrink-0 font-mono text-xs text-muted-foreground">{entry.hint}</span>
              </button>
            ))
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
