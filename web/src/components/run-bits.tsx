"use client";

import { cn } from "cn";
import { Check } from "lucide-react";

import { Pill } from "@/components/kit";
import { ROLE, RUN_STATUS, STAGES, stageIndex } from "@/lib/labels";
import type { Role, RunStatus, RunStatusKind } from "@/lib/types";

type StepState = "done" | "waiting" | "working" | "failed" | "later";

/** Where the run is on its path, step by step. */
export function stepStates(status: RunStatusKind, stage: string | null | undefined): StepState[] {
  const at = status === "approved" ? STAGES.length : stageIndex(stage);
  return STAGES.map((_, i) => {
    if (i < at) return "done";
    if (i > at) return "later";
    if (status === "awaiting") return "waiting";
    if (status === "failed" || status === "stalled") return "failed";
    return "working";
  });
}

const BAR: Record<StepState, string> = {
  done: "bg-teal-600",
  waiting: "bg-amber-500",
  working: "bg-navy-600 live-dot",
  failed: "bg-red-600",
  later: "bg-line-2",
};

/** Eight short bars: the run's path at a glance, for lists. */
export function StageBar({ status, stage, className }: { status: RunStatusKind; stage: string; className?: string }) {
  const states = stepStates(status, stage);
  const at = Math.min(status === "approved" ? STAGES.length - 1 : stageIndex(stage), STAGES.length - 1);
  const step = STAGES[at];
  return (
    <div className={cn("min-w-0", className)}>
      <div className="flex gap-[3px]" aria-hidden>
        {states.map((s, i) => (
          <span key={i} className={cn("h-[5px] flex-1 rounded-full", BAR[s])} />
        ))}
      </div>
      <div className="mt-1.5 truncate text-[12px] text-ink-3">
        {status === "approved" ? (
          "Approved for committee"
        ) : (
          <>
            <span className="text-ink-2">{step.label}</span>
            {step.gate && <span className="ml-1 font-mono text-[11px] text-ink-4">{step.gate}</span>}
          </>
        )}
      </div>
    </div>
  );
}

/** The full path with names and who acts, for the run overview. */
export function StageRail({ status }: { status: RunStatus }) {
  const states = stepStates(status.status, status.stage);
  return (
    <ol className="grid grid-cols-8 gap-0">
      {STAGES.map((s, i) => {
        const st = states[i];
        return (
          <li key={s.key} className="relative min-w-0 pr-2">
            <div className="flex items-center">
              <span
                className={cn(
                  "relative z-10 flex size-6 shrink-0 items-center justify-center rounded-full text-[11px] font-semibold ring-4 ring-surface",
                  st === "done" && "bg-teal-600 text-white",
                  st === "waiting" && "bg-amber-500 text-white",
                  st === "working" && "bg-navy-700 text-white",
                  st === "failed" && "bg-red-600 text-white",
                  st === "later" && "bg-paper text-ink-4 ring-1 ring-inset ring-line-2",
                )}
              >
                {st === "done" ? <Check className="size-3.5" strokeWidth={3} /> : s.gate ? s.gate : i + 1}
              </span>
              {i < STAGES.length - 1 && (
                <span className={cn("ml-1 h-[2px] flex-1 rounded-full", st === "done" ? "bg-teal-600" : "bg-line")} />
              )}
            </div>
            <div className={cn("mt-2 text-[12px] font-medium leading-tight", st === "later" ? "text-ink-3" : "text-ink")}>
              {s.label}
            </div>
            <div className="mt-0.5 text-[11px] text-ink-4">
              {st === "waiting" ? <span className="font-medium text-amber-700">Waiting now</span> : st === "working" ? <span className="font-medium text-navy-700">Working…</span> : st === "failed" ? <span className="font-medium text-red-700">Stopped</span> : s.who}
            </div>
          </li>
        );
      })}
    </ol>
  );
}

export function StatusPill({ status }: { status: RunStatusKind }) {
  const s = RUN_STATUS[status] ?? { label: status, tone: "neutral" as const };
  return (
    <Pill tone={s.tone} live={status === "running" || status === "starting"}>
      {s.label}
    </Pill>
  );
}

export function rolesText(roles: Role[] | null | undefined) {
  if (!roles?.length) return "—";
  return roles.map((r) => ROLE[r]?.label ?? r).join(" or ");
}
