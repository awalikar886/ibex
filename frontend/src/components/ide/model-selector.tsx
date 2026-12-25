"use client";

import { Cpu, ShieldCheck } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import type { FreeModelInfo } from "@/lib/ide-types";

export function ModelSelector({
  models,
  routingMode,
  selectedModelId,
  activeModelId,
  onChange,
}: {
  models: FreeModelInfo[];
  routingMode: "auto" | "manual";
  selectedModelId: string | null;
  activeModelId?: string | null;
  onChange: (mode: "auto" | "manual", modelId: string | null) => void;
}) {
  const value = routingMode === "auto" ? "__auto__" : selectedModelId || "__auto__";
  const availableCount = models.filter((m) => m.available).length;

  return (
    <div className="flex items-center gap-2">
      <Select
        value={value}
        onValueChange={(next) => {
          if (next === "__auto__") {
            onChange("auto", null);
          } else {
            onChange("manual", next);
          }
        }}
      >
        <SelectTrigger className="h-8 w-[240px] bg-background text-xs">
          <div className="flex min-w-0 items-center gap-1.5">
            <Cpu className="size-3.5 shrink-0 text-brand" />
            <SelectValue placeholder="Auto (Free Router)" />
          </div>
        </SelectTrigger>
        <SelectContent>
          <SelectItem value="__auto__">
            <div className="flex items-center gap-2">
              <span className="font-medium">Auto (Free Model Router)</span>
              <Badge variant="secondary" className="text-[10px]">
                {availableCount} ready
              </Badge>
            </div>
          </SelectItem>
          {models.map((m) => (
            <SelectItem key={m.id} value={m.id} disabled={!m.available}>
              <div className="flex items-center justify-between gap-2">
                <span className="truncate">{m.display_name}</span>
                <span className="text-[10px] text-emerald-600 dark:text-emerald-400">
                  {m.available ? "$0" : "Unavailable"}
                </span>
              </div>
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      {activeModelId && (
        <Badge variant="outline" className="hidden gap-1 text-[10px] font-mono xl:inline-flex">
          <ShieldCheck className="size-3 text-emerald-600" />
          {activeModelId}
        </Badge>
      )}
    </div>
  );
}
