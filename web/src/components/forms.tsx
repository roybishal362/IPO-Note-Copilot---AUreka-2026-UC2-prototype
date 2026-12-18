"use client";

import { cn } from "cn";
import { Check } from "lucide-react";
import type { ReactNode } from "react";

import { Textarea } from "@/components/ui/textarea";

/** A reason in the reviewer's own words. The engine refuses one shorter than `min` characters, so the box says so
 * before the engine has to. */
export function Rationale({
  value,
  onChange,
  min = 10,
  max = 2000,
  label = "Reason",
  placeholder,
  help,
  rows = 3,
  optional = false,
}: {
  value: string;
  onChange: (v: string) => void;
  min?: number;
  max?: number;
  label?: string;
  placeholder?: string;
  help?: ReactNode;
  rows?: number;
  optional?: boolean;
}) {
  const n = value.trim().length;
  const ok = optional ? n === 0 || n >= min : n >= min;
  return (
    <label className="block">
      <span className="mb-1.5 flex items-baseline justify-between gap-2">
        <span className="text-[12.5px] font-medium text-ink">
          {label}
          {optional && <span className="ml-1 font-normal text-ink-4">(optional)</span>}
        </span>
        <span className={cn("num text-[11px]", n === 0 ? "text-ink-4" : ok ? "text-green-700" : "text-amber-700")}>
          {n === 0 ? `at least ${min} characters` : ok ? <Check className="inline size-3" /> : `${min - n} more`}
        </span>
      </span>
      <Textarea
        value={value}
        onChange={(e) => onChange(e.target.value.slice(0, max))}
        rows={rows}
        placeholder={placeholder}
        className="resize-y bg-surface text-[13px] leading-relaxed"
      />
      {help && <span className="mt-1 block text-[11.5px] text-ink-3">{help}</span>}
    </label>
  );
}

export function rationaleOk(value: string, min = 10) {
  return value.trim().length >= min;
}

export interface Choice<T extends string> {
  value: T;
  label: ReactNode;
  help?: ReactNode;
  aside?: ReactNode;
  disabled?: boolean;
  tone?: "navy" | "red" | "green" | "amber";
}

/** One choice among a few, each with a line saying what it means. */
export function ChoiceList<T extends string>({
  value,
  onChange,
  choices,
  columns = 1,
}: {
  value: T | null;
  onChange: (v: T) => void;
  choices: Choice<T>[];
  columns?: 1 | 2 | 3;
}) {
  return (
    <div role="radiogroup" className={cn("grid gap-2", columns === 2 && "sm:grid-cols-2", columns === 3 && "sm:grid-cols-3")}>
      {choices.map((c) => {
        const on = value === c.value;
        const ring =
          c.tone === "red" ? "border-red-600 ring-red-600 bg-red-50/60" : c.tone === "green" ? "border-green-700 ring-green-700 bg-green-50/60" : c.tone === "amber" ? "border-amber-600 ring-amber-600 bg-amber-50/60" : "border-navy-700 ring-navy-700 bg-navy-50/60";
        return (
          <button
            key={c.value}
            type="button"
            role="radio"
            aria-checked={on}
            disabled={c.disabled}
            onClick={() => onChange(c.value)}
            className={cn(
              "flex items-start gap-2.5 rounded-lg border px-3 py-2.5 text-left transition-colors disabled:cursor-not-allowed disabled:opacity-45",
              on ? cn("ring-1", ring) : "border-line bg-surface hover:border-line-2 hover:bg-surface-2",
            )}
          >
            <span
              className={cn(
                "mt-0.5 size-3.5 shrink-0 rounded-full border",
                on ? "border-[4.5px] border-navy-800" : "border-line-2 bg-surface",
              )}
            />
            <span className="min-w-0 flex-1">
              <span className="block text-[13px] font-medium text-ink">{c.label}</span>
              {c.help && <span className="mt-0.5 block text-[12px] leading-snug text-ink-3">{c.help}</span>}
            </span>
            {c.aside && <span className="shrink-0">{c.aside}</span>}
          </button>
        );
      })}
    </div>
  );
}

export function Field({ label, help, children, className }: { label: ReactNode; help?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <label className={cn("block", className)}>
      <span className="mb-1.5 block text-[12.5px] font-medium text-ink">{label}</span>
      {children}
      {help && <span className="mt-1 block text-[11.5px] leading-snug text-ink-3">{help}</span>}
    </label>
  );
}
