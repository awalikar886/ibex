"use client";

import { useEffect, useState } from "react";
import { Accessibility, Sliders } from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import type { UserPreferencesInfo } from "@/lib/ide-types";

export function PreferencesPanel() {
  const [prefs, setPrefs] = useState<UserPreferencesInfo | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    void fetch("/api/ide/preferences", { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null))
      .then((data: UserPreferencesInfo | null) => {
        if (data) setPrefs(data);
      })
      .catch(() => {});
  }, []);

  const handleSave = async () => {
    if (!prefs) return;
    setSaving(true);
    try {
      const res = await fetch("/api/ide/preferences", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(prefs),
      });
      if (res.ok) {
        const updated = (await res.json()) as UserPreferencesInfo;
        setPrefs(updated);
        if (typeof document !== "undefined") {
          document.documentElement.dataset.highContrast = String(updated.high_contrast);
          document.documentElement.dataset.reducedMotion = String(updated.reduced_motion);
          document.documentElement.style.fontSize = `${updated.font_size}px`;
        }
        toast.success("Saved personalization & accessibility preferences");
      }
    } finally {
      setSaving(false);
    }
  };

  if (!prefs) return null;

  return (
    <section className="space-y-4 rounded-2xl border bg-background p-5 text-xs">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Sliders className="size-4 text-brand" />
          <h2 className="text-sm font-semibold">Developer Personalization &amp; Accessibility</h2>
        </div>
        <Button size="sm" disabled={saving} onClick={() => void handleSave()} className="h-7 px-3 text-xs">
          Save Preferences
        </Button>
      </div>

      <div className="grid gap-3 sm:grid-cols-3">
        <label className="space-y-1">
          <span className="text-[11px] text-muted-foreground">Preferred Language</span>
          <input
            value={prefs.preferred_language}
            onChange={(e) => setPrefs({ ...prefs, preferred_language: e.target.value })}
            className="h-8 w-full rounded-md border bg-background px-2 text-xs"
          />
        </label>
        <label className="space-y-1">
          <span className="text-[11px] text-muted-foreground">Coding Style</span>
          <input
            value={prefs.coding_style}
            onChange={(e) => setPrefs({ ...prefs, coding_style: e.target.value })}
            className="h-8 w-full rounded-md border bg-background px-2 text-xs"
          />
        </label>
        <label className="space-y-1">
          <span className="text-[11px] text-muted-foreground">Base Font Size (px)</span>
          <input
            type="number"
            min={11}
            max={22}
            value={prefs.font_size}
            onChange={(e) => setPrefs({ ...prefs, font_size: Number(e.target.value) || 14 })}
            className="h-8 w-full rounded-md border bg-background px-2 text-xs"
          />
        </label>
      </div>

      <div className="flex flex-wrap items-center gap-4 pt-1">
        <label className="inline-flex items-center gap-1.5">
          <input
            type="checkbox"
            checked={prefs.high_contrast}
            onChange={(e) => setPrefs({ ...prefs, high_contrast: e.target.checked })}
          />
          <Accessibility className="size-3.5 text-muted-foreground" />
          <span>High Contrast Mode</span>
        </label>
        <label className="inline-flex items-center gap-1.5">
          <input
            type="checkbox"
            checked={prefs.reduced_motion}
            onChange={(e) => setPrefs({ ...prefs, reduced_motion: e.target.checked })}
          />
          <span>Reduced Motion</span>
        </label>
        <label className="inline-flex items-center gap-1.5">
          <input
            type="checkbox"
            checked={prefs.voice_enabled}
            onChange={(e) => setPrefs({ ...prefs, voice_enabled: e.target.checked })}
          />
          <span>Voice Commands Enabled</span>
        </label>
      </div>
    </section>
  );
}
