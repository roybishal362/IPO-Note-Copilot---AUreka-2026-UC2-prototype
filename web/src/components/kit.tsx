"use client";

import { cn } from "cn";
import { AlertTriangle, Check, Copy, Inbox, Loader2, PlugZap } from "lucide-react";
import { useState, type ReactNode } from "react";

import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { ApiError } from "@/lib/api";
import { BUILD_CLASS, TAG, type Tone } from "@/lib/labels";
import type { BuildClass } from "@/lib/types";

// ------------------------------------------------------------------------------------------------ tones

export const TONE: Record<Tone, { pill: string; dot: string; text: string; soft: string; ring: string }> = {
  neutral: { pill: "bg-surface-2 text-ink-2 ring-line-2", dot: "bg-ink-4", text: "text-ink-2", soft: "bg-surface-2", ring: "ring-line-2" },
  muted: { pill: "bg-paper text-ink-3 ring-line", dot: "bg-ink-4", text: "text-ink-3", soft: "bg-paper", ring: "ring-line" },
  navy: { pill: "bg-navy-50 text-navy-700 ring-navy-200", dot: "bg-navy-600", text: "text-navy-700", soft: "bg-navy-50", ring: "ring-navy-200" },
  teal: { pill: "bg-teal-50 text-teal-800 ring-teal-200", dot: "bg-teal-600", text: "text-teal-700", soft: "bg-teal-50", ring: "ring-teal-200" },
  green: { pill: "bg-green-50 text-green-800 ring-green-200", dot: "bg-green-600", text: "text-green-700", soft: "bg-green-50", ring: "ring-green-200" },
  amber: { pill: "bg-amber-50 text-amber-800 ring-amber-200", dot: "bg-amber-500", text: "text-amber-700", soft: "bg-amber-50", ring: "ring-amber-200" },
  orange: { pill: "bg-orange-50 text-orange-700 ring-orange-100", dot: "bg-orange-700", text: "text-orange-700", soft: "bg-orange-50", ring: "ring-orange-100" },
  red: { pill: "bg-red-50 text-red-800 ring-red-200", dot: "bg-red-600", text: "text-red-700", soft: "bg-red-50", ring: "ring-red-200" },
  violet: { pill: "bg-violet-50 text-violet-700 ring-violet-100", dot: "bg-violet-700", text: "text-violet-700", soft: "bg-violet-50", ring: "ring-violet-100" },
};

export function Pill({
  tone = "neutral",
  children,
  dot = true,
  live = false,
  className,
  title,
}: {
  tone?: Tone;
  children: ReactNode;
  dot?: boolean;
  live?: boolean;
  className?: string;
  title?: string;
}) {
  const t = TONE[tone];
  return (
    <span
      title={title}
      className={cn(
        "inline-flex h-[22px] shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full px-2 text-[11.5px] font-medium ring-1 ring-inset",
        t.pill,
        className,
      )}
    >
      {dot && <span className={cn("size-1.5 rounded-full", t.dot, live && "live-dot")} />}
      {children}
    </span>
  );
}

/** The label every line of the note carries: F fact, C calculated, R reviewer, AI model-drafted. */
export function SourceTag({ tag, className }: { tag: string; className?: string }) {
  const t = TAG[tag] ?? TAG.F;
  const tone = TONE[t.tone];
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span
          className={cn(
            "inline-flex h-[18px] min-w-[22px] items-center justify-center rounded-[4px] px-1 font-mono text-[10.5px] font-semibold ring-1 ring-inset",
            tone.pill,
            className,
          )}
        >
          {t.label}
        </span>
      </TooltipTrigger>
      <TooltipContent>{t.long}</TooltipContent>
    </Tooltip>
  );
}

export function ClassBadge({ cls }: { cls: BuildClass }) {
  const c = BUILD_CLASS[cls] ?? BUILD_CLASS.unknown;
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span>
          <Pill tone={c.tone}>{c.label}</Pill>
        </span>
      </TooltipTrigger>
      <TooltipContent className="max-w-64">{c.help}</TooltipContent>
    </Tooltip>
  );
}

// ------------------------------------------------------------------------------------------------ layout pieces

export function PageHeader({
  eyebrow,
  title,
  description,
  actions,
  children,
}: {
  eyebrow?: ReactNode;
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  children?: ReactNode;
}) {
  return (
    <div className="mb-5 flex flex-wrap items-end justify-between gap-4">
      <div className="min-w-0">
        {eyebrow && <div className="eyebrow mb-1.5">{eyebrow}</div>}
        <h1 className="text-[22px] font-semibold leading-tight tracking-[-0.01em] text-ink">{title}</h1>
        {description && <p className="mt-1.5 max-w-3xl text-[13.5px] text-ink-3">{description}</p>}
        {children}
      </div>
      {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
    </div>
  );
}

export function Panel({
  title,
  description,
  actions,
  children,
  className,
  bodyClassName,
  id,
}: {
  title?: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
  bodyClassName?: string;
  id?: string;
}) {
  return (
    <section id={id} className={cn("panel overflow-hidden", className)}>
      {(title || actions) && (
        <header className="flex items-start justify-between gap-3 border-b border-line px-4 py-3">
          <div className="min-w-0">
            {title && <h2 className="text-[13.5px] font-semibold text-ink">{title}</h2>}
            {description && <p className="mt-0.5 text-[12.5px] text-ink-3">{description}</p>}
          </div>
          {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
        </header>
      )}
      <div className={cn("p-4", bodyClassName)}>{children}</div>
    </section>
  );
}

export function Stat({
  label,
  value,
  sub,
  tone,
  icon,
}: {
  label: ReactNode;
  value: ReactNode;
  sub?: ReactNode;
  tone?: Tone;
  icon?: ReactNode;
}) {
  return (
    <div className="panel px-4 py-3.5">
      <div className="flex items-center justify-between">
        <span className="eyebrow">{label}</span>
        {icon && <span className={cn("text-ink-4", tone && TONE[tone].text)}>{icon}</span>}
      </div>
      <div className={cn("num mt-1.5 text-[22px] font-semibold leading-none tracking-[-0.01em] text-ink", tone && TONE[tone].text)}>
        {value}
      </div>
      {sub && <div className="mt-1.5 text-[12px] text-ink-3">{sub}</div>}
    </div>
  );
}

export function KeyValues({ rows, className }: { rows: [ReactNode, ReactNode][]; className?: string }) {
  return (
    <dl className={cn("grid grid-cols-[minmax(120px,max-content)_1fr] gap-x-6 gap-y-2 text-[13px]", className)}>
      {rows.map(([k, v], i) => (
        <div key={i} className="contents">
          <dt className="text-ink-3">{k}</dt>
          <dd className="min-w-0 text-ink">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

export function EmptyState({
  icon,
  title,
  children,
  action,
  className,
}: {
  icon?: ReactNode;
  title: ReactNode;
  children?: ReactNode;
  action?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("flex flex-col items-center justify-center px-6 py-14 text-center", className)}>
      <div className="mb-3 flex size-10 items-center justify-center rounded-full bg-paper text-ink-3 ring-1 ring-line">
        {icon ?? <Inbox className="size-5" />}
      </div>
      <div className="text-[14px] font-semibold text-ink">{title}</div>
      {children && <div className="mt-1 max-w-md text-[13px] text-ink-3">{children}</div>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

export function Spinner({ className }: { className?: string }) {
  return <Loader2 className={cn("size-4 animate-spin text-ink-3", className)} />;
}

export function Loading({ label = "Loading" }: { label?: string }) {
  return (
    <div className="flex items-center gap-2 px-1 py-10 text-[13px] text-ink-3">
      <Spinner /> {label}…
    </div>
  );
}

/** What went wrong, in words a reviewer can act on. */
export function ErrorPanel({ error, className }: { error: unknown; className?: string }) {
  const e = error instanceof ApiError ? error : null;
  const offline = e?.kind === "offline";
  const notReady = e?.kind === "not_ready";
  return (
    <div
      className={cn(
        "flex items-start gap-3 rounded-lg border px-4 py-3 text-[13px]",
        notReady ? "border-navy-200 bg-navy-50 text-navy-800" : "border-red-200 bg-red-50 text-red-800",
        className,
      )}
    >
      {offline ? <PlugZap className="mt-0.5 size-4 shrink-0" /> : <AlertTriangle className="mt-0.5 size-4 shrink-0" />}
      <div>
        <div className="font-medium">
          {offline ? "The engine is not running" : notReady ? "Not available yet" : "Something went wrong"}
        </div>
        <div className="mt-0.5 opacity-90">{e?.message ?? (error as Error)?.message ?? String(error)}</div>
      </div>
    </div>
  );
}

export function Hash({ value, n = 12, className }: { value: string | null | undefined; n?: number; className?: string }) {
  const [copied, setCopied] = useState(false);
  if (!value) return <span className="text-ink-4">—</span>;
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          type="button"
          onClick={() => {
            void navigator.clipboard?.writeText(value);
            setCopied(true);
            setTimeout(() => setCopied(false), 1200);
          }}
          className={cn(
            "group inline-flex items-center gap-1 rounded px-1 font-mono text-[12px] text-ink-2 hover:bg-paper",
            className,
          )}
        >
          {value.slice(0, n)}
          {copied ? <Check className="size-3 text-green-700" /> : <Copy className="size-3 opacity-0 group-hover:opacity-60" />}
        </button>
      </TooltipTrigger>
      <TooltipContent className="max-w-none font-mono text-[11px]">{value}</TooltipContent>
    </Tooltip>
  );
}

export function Initials({ name, className }: { name: string; className?: string }) {
  const parts = name.replace(/\(.*\)/, "").trim().split(/\s+/);
  const letters = (parts[0]?.[0] ?? "") + (parts.length > 1 ? parts[parts.length - 1][0] : "");
  return (
    <span
      className={cn(
        "inline-flex size-7 shrink-0 items-center justify-center rounded-full bg-navy-100 text-[11px] font-semibold text-navy-800",
        className,
      )}
    >
      {letters.toUpperCase()}
    </span>
  );
}

/** "Asha Menon (Treasury analyst, synthetic)" -> ["Asha Menon", "Treasury analyst, synthetic"] */
export function splitName(name: string): [string, string | null] {
  const m = name.match(/^(.*?)\s*\((.*)\)\s*$/);
  return m ? [m[1], m[2]] : [name, null];
}
