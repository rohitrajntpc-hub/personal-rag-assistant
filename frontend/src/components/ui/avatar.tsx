import React from "react";
import { cn } from "@/lib/utils";

export function Avatar({ name, className }: { name?: string | null; className?: string }) {
  const initial = (name || "U").trim().charAt(0).toUpperCase() || "U";
  return (
    <div className={cn("flex h-9 w-9 items-center justify-center rounded-full bg-accent-soft text-sm font-semibold text-accent", className)} aria-hidden="true">
      {initial}
    </div>
  );
}
