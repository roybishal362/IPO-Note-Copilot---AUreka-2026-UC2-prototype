"use client";

import { cn } from "cn";
import {
  ArrowRight,
  BadgeCheck,
  CheckCheck,
  ChevronRight,
  CircleAlert,
  ClipboardList,
  Lock,
  Search,
  SlidersHorizontal,
  Undo2,
} from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useMemo, useRef, useState, type ReactNode } from "react";

import { ChoiceList, Rationale, rationaleOk } from "@/components/forms";
import { InputsSheet } from "@/components/g1/inputs-sheet";
import { EmptyState, ErrorPanel, Hash, Loading, PageHeader, Pill, Spinner, TONE } from "@/components/kit";
import { Evidence, RuleFacts } from "@/components/rule";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { dateTime, indian, plural } from "@/lib/format";
import { useCompliance, useFindings, useNames } from "@/lib/hooks";
import { CATEGORY, OUTCOME, SEVERITY, stageIndex } from "@/lib/labels";
import type { ExceptionRecord, G1View, Severity } from "@/lib/types";
import { useGate } from "@/lib/use-gate";
import { runHref, useRunId } from "@/lib/use-run-id";

type Filter = "open" | "settled" | "all";
const ORDER: Severity[] = ["critical", "major", "minor", "info"];
const isOpen = (e: ExceptionRecord) => e.status === "open" || e.status === "reopened";

export function FindingsScreen() {
  const runId = useRunId();
  const gate = useGate(runId, "G1", ["reviewer", "preparer"]);
  const s = gate.status;
  const read = !!s && (s.status === "approved" || stageIndex(s.stage) >= 3);
  const atG1 = gate.here;
  const findings = useFindings(runId, read && !atG1);
  const v = gate.view;
  const list = useMemo(() => v?.exceptions ?? findings.data?.exceptions ?? [], [v, findings.data]);

  const params = useSearchParams();
  const router = useRouter();
  const [filter, setFilter] = useState<Filter>("open");
  const [sev, setSev] = useState<Severity | "all">("all");
  const [q, setQ] = useState("");
  const [picked, setPicked] = useState<string | null>(params.get("id"));
  const [inputsOpen, setInputsOpen] = useState(false);
  const [completeOpen, setCompleteOpen] = useState(false);
  const [ackOpen, setAckOpen] = useState(false);
  const detailRef = useRef<HTMLDivElement>(null);

  const shown = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return list
      .filter((e) => (filter === "open" ? isOpen(e) : filter === "settled" ? !isOpen(e) : true))
      .filter((e) => sev === "all" || e.severity === sev)
      .filter((e) => !needle || `${e.title} ${e.detail} ${e.subject} ${e.exception_id}`.toLowerCase().includes(needle))
      .sort((a, b) => ORDER.indexOf(a.severity) - ORDER.indexOf(b.severity));
  }, [list, filter, sev, q]);

  // a link to a settled finding opens the full list, so the chosen row is visible in it
  const [linkChecked, setLinkChecked] = useState(false);
  if (!linkChecked && list.length) {
    setLinkChecked(true);
    const linked = picked ? list.find((e) => e.exception_id === picked) : undefined;
    if (linked && !isOpen(linked) && filter === "open") setFilter("all");
  }

  const selected = list.find((e) => e.exception_id === picked) ?? shown[0] ?? null;
  const nextOpen = (after: string) => {
    const open = list.filter(isOpen).sort((a, b) => ORDER.indexOf(a.severity) - ORDER.indexOf(b.severity));
    const i = open.findIndex((e) => e.exception_id === after);
    return open[i + 1]?.exception_id ?? open.find((e) => e.exception_id !== after)?.exception_id ?? null;
  };
  const select = (id: string) => {
    setPicked(id);
    router.replace(`?id=${encodeURIComponent(id)}`, { scroll: false });
  };
  // after a decision the next open finding comes up; bring its top into view if the page had scrolled past it
  const advance = (id: string) => {
    select(id);
    requestAnimationFrame(() => {
      const el = detailRef.current;
      if (el && el.getBoundingClientRect().top < 60) el.scrollIntoView({ block: "start", behavior: "smooth" });
    });
  };
  // ↑ ↓ (or j k) walk the list the way it is shown, keeping the chosen row in view and focused.
  const step = (by: 1 | -1) => {
    if (!shown.length) return;
    const i = shown.findIndex((x) => x.exception_id === selected?.exception_id);
    const next = shown[Math.min(shown.length - 1, Math.max(0, i + by))];
    if (!next) return;
    select(next.exception_id);
    requestAnimationFrame(() => {
      const row = document.getElementById(`finding-${next.exception_id}`);
      row?.focus({ preventScroll: true });
      row?.scrollIntoView({ block: "nearest" });
    });
  };
  const onListKey = (ev: React.KeyboardEvent) => {
    if ((ev.target as HTMLElement).tagName === "INPUT") return;
    if (ev.key === "ArrowDown" || ev.key === "j") {
      ev.preventDefault();
      step(1);
    } else if (ev.key === "ArrowUp" || ev.key === "k") {
      ev.preventDefault();
      step(-1);
    }
  };

  if (!s) return <Loading label="Loading the run" />;
  if (!read)
    return (
      <>
        <PageHeader eyebrow="Gate G1" title="Findings" />
        <EmptyState icon={<Lock className="size-5" />} title="Nothing has been read yet">
          Findings appear once a reviewer has confirmed the documents and the policy at gate G0 and the engine has read
          every field.
        </EmptyState>
      </>
    );

  const counts = Object.fromEntries(
    ORDER.map((k) => [k, { open: list.filter((e) => e.severity === k && isOpen(e)).length, all: list.filter((e) => e.severity === k).length }]),
  ) as Record<Severity, { open: number; all: number }>;
  const openInfo = list.filter((e) => e.severity === "info" && isOpen(e)).length;

  return (
    <>
      <PageHeader
        eyebrow={
          <span className="flex items-center gap-2">
            Gate G1
            {atG1 && s.status === "awaiting" ? (
              gate.allowed ? <Pill tone="amber" live>Your turn</Pill> : <Pill tone="neutral">Waiting for a reviewer or preparer</Pill>
            ) : stageIndex(s.stage) > 4 || s.status === "approved" ? (
              <Pill tone="green">Review completed</Pill>
            ) : null}
          </span>
        }
        title="Findings"
        description="What the documents could not settle and what the policy leaves to judgement. Critical findings must be resolved or accepted, with a reason, before the review can be completed."
        actions={
          v && (
            <>
              <Button variant="outline" onClick={() => setInputsOpen(true)}>
                <SlidersHorizontal /> Reviewer inputs
              </Button>
              <CompleteButton view={v} canAct={gate.canAct} onClick={() => setCompleteOpen(true)} />
            </>
          )
        }
      />

      {gate.busy && atG1 && (
        <div className="mb-4 flex items-center gap-2.5 rounded-lg border border-navy-200 bg-navy-50 px-4 py-2.5 text-[13px] text-navy-800">
          <Spinner className="text-navy-700" /> Working out the figures and the policy tests again with your answer. The
          list updates by itself.
        </div>
      )}
      {v?.returned && (
        <div className="mb-4 flex items-start gap-2.5 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-[13px] text-red-800">
          <Undo2 className="mt-0.5 size-4 shrink-0" />
          <div>
            <b>Version {v.returned.version} was returned at the {v.returned.step} step</b> by {v.returned.by}:{" "}
            “{v.returned.reason}”. Fix what was raised, then complete the review again; a new version is written.
          </div>
        </div>
      )}
      {v?.rejection && (
        <div className="mb-4 rounded-lg border border-red-200 bg-red-50 px-4 py-2.5 text-[13px] text-red-800">
          The last answer was refused: {String(v.rejection.reason ?? v.rejection.message ?? "")}
        </div>
      )}

      {v && <OutcomeBar view={v} runId={runId} />}
      {v && <CrossChecks view={v} />}

      <div className="mb-4 grid grid-cols-2 gap-2.5 lg:grid-cols-4">
        {ORDER.map((k) => {
          const c = counts[k];
          const on = sev === k;
          const label = k === "info" ? "Information" : SEVERITY[k].label;
          return (
            <div
              key={k}
              className={cn(
                "panel relative flex items-center justify-between px-4 py-2.5 transition-shadow hover:shadow-raised",
                on && "ring-2 ring-navy-700",
              )}
            >
              {/* The whole card filters the list; the button covers it so the inner action stays a sibling. */}
              <button
                onClick={() => setSev(on ? "all" : k)}
                aria-pressed={on}
                aria-label={on ? `Show findings of every severity` : `Show only ${label.toLowerCase()} findings`}
                className="absolute inset-0 rounded-[inherit] focus-visible:outline-2 focus-visible:outline-navy-700"
              />
              <span className="pointer-events-none">
                <span className="flex items-center gap-1.5 text-[12px] font-medium text-ink-3">
                  <span className={cn("size-2 rounded-full", TONE[SEVERITY[k].tone].dot)} />
                  {label}
                  {on && <span className="text-[11px] font-normal text-navy-700">· filtering</span>}
                </span>
                <span className="num mt-1 block text-[20px] font-semibold leading-none text-ink">
                  {c.open} <span className="text-[13px] font-normal text-ink-4">open of {c.all}</span>
                </span>
              </span>
              {k === "critical" && c.open > 0 && (
                <span className="pointer-events-none flex items-center gap-1 text-[11px] font-medium text-red-700">
                  <Lock className="size-3" /> Block approval
                </span>
              )}
              {k === "info" && openInfo > 0 && gate.canAct && (
                <Button variant="outline" size="sm" className="relative z-10 h-7 px-2 text-[11.5px]" onClick={() => setAckOpen(true)}>
                  Acknowledge all
                </Button>
              )}
            </div>
          );
        })}
      </div>

      {findings.error && !v ? <ErrorPanel error={findings.error} /> : null}
      {!v && !findings.data && !findings.error && <Loading label="Loading findings" />}

      {(v || findings.data) && (
        <div className="grid items-start gap-4 lg:grid-cols-[400px_minmax(0,1fr)]">
          <div className="panel overflow-hidden lg:sticky lg:top-[68px]">
            <div className="flex items-center gap-1 border-b border-line px-2 pt-1.5">
              {(
                [
                  ["open", "Open", list.filter(isOpen).length],
                  ["settled", "Settled", list.filter((e) => !isOpen(e)).length],
                  ["all", "All", list.length],
                ] as [Filter, string, number][]
              ).map(([key, label, n]) => (
                <button
                  key={key}
                  onClick={() => setFilter(key)}
                  className={cn(
                    "-mb-px border-b-2 px-2.5 pb-2 pt-1 text-[12.5px]",
                    filter === key ? "border-navy-800 font-medium text-ink" : "border-transparent text-ink-3 hover:text-ink",
                  )}
                >
                  {label} <span className="num text-ink-4">{n}</span>
                </button>
              ))}
            </div>
            <div className="border-b border-line p-2">
              <div className="relative">
                <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-ink-4" />
                <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search findings" className="h-8 bg-surface pl-8 text-[12.5px]" />
              </div>
            </div>
            <div className="scroll-thin max-h-[calc(100vh-300px)] overflow-y-auto" onKeyDown={onListKey}>
              {shown.length === 0 && (
                <EmptyState
                  icon={<BadgeCheck className="size-5" />}
                  title={filter === "open" ? "Nothing open here" : "No findings match"}
                  className="py-10"
                >
                  {filter === "open" && sev === "all" ? "Every finding has been resolved, accepted or acknowledged." : undefined}
                </EmptyState>
              )}
              {ORDER.map((k) => {
                const group = shown.filter((e) => e.severity === k);
                if (!group.length) return null;
                return (
                  <div key={k}>
                    <div className="sticky top-0 z-10 flex items-center justify-between bg-surface-2/95 px-3 py-1.5 text-[11px] font-semibold uppercase tracking-[0.06em] text-ink-3 backdrop-blur">
                      <span className="flex items-center gap-1.5">
                        <span className={cn("size-1.5 rounded-full", TONE[SEVERITY[k].tone].dot)} />
                        {k === "info" ? "Information" : SEVERITY[k].label}
                      </span>
                      <span className="num">{group.length}</span>
                    </div>
                    {group.map((e) => (
                      <Row key={e.exception_id} e={e} active={selected?.exception_id === e.exception_id} onClick={() => select(e.exception_id)} />
                    ))}
                  </div>
                );
              })}
            </div>
          </div>

          <div ref={detailRef} className="min-w-0 scroll-mt-[68px]">
            {selected ? (
              <Detail
                key={selected.exception_id + selected.fingerprint + selected.status}
                runId={runId}
                e={selected}
                view={v}
                canAct={gate.canAct}
                busy={gate.busy}
                send={(cmd, done) => {
                  const next = nextOpen(selected.exception_id);
                  gate.send(cmd, done, () => next && advance(next));
                }}
                openInputs={() => setInputsOpen(true)}
              />
            ) : (
              <div className="panel">
                <EmptyState icon={<ClipboardList className="size-5" />} title="Choose a finding">
                  Its detail, the evidence behind it and what you can do about it appear here.
                </EmptyState>
              </div>
            )}
          </div>
        </div>
      )}

      {v && (
        <>
          <InputsSheet key={v.token} runId={runId} view={v} open={inputsOpen} onOpenChange={setInputsOpen} canAct={gate.canAct} busy={gate.busy} send={gate.send} />
          <CompleteDialog key={`c${v.token}`} view={v} open={completeOpen} onOpenChange={setCompleteOpen} busy={gate.busy} send={gate.send} />
          <AckDialog key={`a${v.token}`} count={openInfo} open={ackOpen} onOpenChange={setAckOpen} busy={gate.busy} send={gate.send} />
        </>
      )}
    </>
  );
}

// ------------------------------------------------------------------------------------------------ pieces

function CrossChecks({ view }: { view: G1View }) {
  const differences = view.ai_cross_checks;
  if (!differences?.length) return null;
  return (
    <section aria-label="AI cross-check" className="panel mb-4 overflow-hidden border-teal-200">
      <header className="flex flex-wrap items-center gap-2 bg-teal-50/60 px-4 py-2.5">
        <h2 className="text-[14px] font-semibold text-teal-900">AI cross-check</h2>
        <Pill tone="teal" dot={false}>Advisory only</Pill>
        <span className="text-[12.5px] text-ink-2">
          Compare both passages. The working keeps its value and review can continue.
        </span>
      </header>
      {differences.map((item) => (
        <div key={item.field} className="border-t border-line px-4 py-3">
          <h3 className="mb-2 text-[13px] font-semibold text-ink">{item.label} differs</h3>
          <div className="grid gap-3 md:grid-cols-2">
            {([item.code, item.ai]).map((reading, i) => (
              <div key={i} className="min-w-0 rounded-md border border-line bg-surface-2 px-3 py-2.5">
                <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
                  <span className="eyebrow">{i === 0 ? "Working" : "AI reading"}</span>
                  <strong className="num break-words text-[15px] text-ink">{reading.value}</strong>
                  <span className="ml-auto text-[12px] text-ink-3">{reading.doc_id} · PDF p. {reading.page}</span>
                </div>
                <blockquote className="mt-1.5 break-words text-[13px] leading-relaxed text-ink-2">
                  “{reading.quote}”
                </blockquote>
              </div>
            ))}
          </div>
        </div>
      ))}
    </section>
  );
}

function OutcomeBar({ view, runId }: { view: G1View; runId: string }) {
  const c = view.compliance;
  const o = OUTCOME[c.outcome] ?? { label: c.outcome, tone: "neutral" as const };
  return (
    <Link
      href={runHref(runId, "/compliance")}
      className={cn("mb-4 flex items-center gap-3 rounded-lg border px-4 py-2.5 text-[13px] transition-colors hover:brightness-[0.98]", TONE[o.tone].soft, "border-line")}
    >
      <span className="eyebrow shrink-0">Policy outcome now</span>
      <Pill tone={o.tone}>{o.label}</Pill>
      <span className="min-w-0 flex-1 truncate text-ink-2">
        {c.deviations.length > 0 && <>Breaches {c.deviations.join(", ")}. </>}
        {c.manual_reviews.length > 0 && <>{plural(c.manual_reviews.length, "test")} need judgement. </>}
        {c.approval && <span className="text-ink-3">{c.approval.split(". ")[0]}.</span>}
      </span>
      <span className="flex shrink-0 items-center gap-1 text-[12px] text-ink-3">
        Compliance <ArrowRight className="size-3.5" />
      </span>
    </Link>
  );
}

function statusLabel(e: ExceptionRecord): { label: string; tone: "red" | "amber" | "green" | "teal" | "muted" | "orange" | "neutral" } {
  if (e.status === "reopened") return { label: "Reopened", tone: "orange" };
  if (e.status === "acknowledged") return { label: "Acknowledged", tone: "muted" };
  if (e.status === "resolved") {
    if (e.resolution?.kind === "accepted") return { label: e.code === "breach" ? "Accepted as deviation" : "Accepted", tone: "teal" };
    if (e.category === "policy") return { label: "Decided", tone: "green" };
    return { label: "Source chosen", tone: "green" };
  }
  return { label: "Open", tone: e.severity === "critical" ? "red" : e.severity === "major" ? "amber" : "neutral" };
}

function Row({ e, active, onClick }: { e: ExceptionRecord; active: boolean; onClick: () => void }) {
  const st = statusLabel(e);
  return (
    <button
      id={`finding-${e.exception_id}`}
      onClick={onClick}
      aria-current={active ? "true" : undefined}
      className={cn(
        "group relative block w-full border-b border-line px-3 py-2.5 text-left outline-none transition-colors last:border-0 focus-visible:bg-navy-50",
        active ? "bg-navy-50/70" : "hover:bg-surface-2",
      )}
    >
      {active && <span className="absolute inset-y-0 left-0 w-[3px] bg-navy-700" />}
      <div className="flex items-start gap-2">
        <span className={cn("mt-[5px] size-2 shrink-0 rounded-full", TONE[SEVERITY[e.severity].tone].dot, !isOpen(e) && "opacity-30")} />
        <div className="min-w-0 flex-1">
          <div className={cn("line-clamp-2 text-[13px] leading-snug", isOpen(e) ? "font-medium text-ink" : "text-ink-3")}>{e.title}</div>
          <div className="mt-1 flex min-w-0 items-center gap-2 text-[11.5px] text-ink-4">
            <span className="shrink-0 whitespace-nowrap">{CATEGORY[e.category] ?? e.category}</span>
            <span className="min-w-0 truncate font-mono text-[10.5px]" title={e.subject}>{e.subject}</span>
          </div>
        </div>
        {!isOpen(e) || e.status === "reopened" ? (
          <Pill tone={st.tone} dot={false} className="h-[19px] px-1.5 text-[10.5px]">{st.label}</Pill>
        ) : (
          <ChevronRight className="mt-0.5 size-4 shrink-0 text-ink-4 opacity-0 group-hover:opacity-100" />
        )}
      </div>
    </button>
  );
}

function CompleteButton({ view, canAct, onClick }: { view: G1View; canAct: boolean; onClick: () => void }) {
  const blocked = view.complete_blockers.length;
  const button = (
    <Button onClick={onClick} disabled={!canAct || !view.can_complete}>
      <CheckCheck /> Complete review
    </Button>
  );
  if (canAct && view.can_complete) return button;
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span>{button}</span>
      </TooltipTrigger>
      <TooltipContent className="max-w-72">
        {blocked ? `${plural(blocked, "critical finding")} must be resolved or accepted first.` : "Only a reviewer or preparer can complete the review, while the run waits at G1."}
      </TooltipContent>
    </Tooltip>
  );
}

// ------------------------------------------------------------------------------------------------ the detail

function Detail({
  runId,
  e,
  view,
  canAct,
  busy,
  send,
  openInputs,
}: {
  runId: string;
  e: ExceptionRecord;
  view: G1View | null;
  canAct: boolean;
  busy: boolean;
  send: (cmd: Record<string, unknown>, done?: string) => void;
  openInputs: () => void;
}) {
  const st = statusLabel(e);
  const sev = SEVERITY[e.severity];
  const [changing, setChanging] = useState(false);
  const name = useNames();
  const compliance = useCompliance(runId);
  const test = e.category === "policy" ? compliance.data?.tests.find((t) => t.test_id === e.subject) : undefined;
  const showForm = canAct && (isOpen(e) || changing);

  return (
    <article className="panel overflow-hidden">
      <header className={cn("border-b border-line px-5 py-4", e.severity === "critical" && isOpen(e) && "bg-red-50/50")}>
        <div className="mb-2 flex flex-wrap items-center gap-2">
          <Pill tone={sev.tone}>{e.severity === "info" ? "Information" : sev.label}</Pill>
          <span className="text-[12px] text-ink-3">{CATEGORY[e.category] ?? e.category}</span>
          <Pill tone={st.tone} dot={false}>{st.label}</Pill>
          {e.severity === "critical" && isOpen(e) && (
            <span className="inline-flex items-center gap-1 text-[11.5px] font-semibold text-red-700">
              <CircleAlert className="size-3.5" /> Blocks approval
            </span>
          )}
          <span className="ml-auto">
            <Hash value={e.exception_id} n={20} />
          </span>
        </div>
        <h2 className="text-[17px] font-semibold leading-snug text-ink">{e.title}</h2>
      </header>

      <div className="space-y-5 px-5 py-4">
        {test ? <RuleFacts test={test} name={name} /> : <p className="text-[13.5px] leading-relaxed text-ink-2">{e.detail}</p>}
        {e.note && <p className="rounded-md bg-orange-50 px-3 py-2 text-[12.5px] text-orange-700">{e.note}</p>}
        <Evidence runId={runId} refs={e.evidence} subject={e.subject} />

        {e.resolution && !changing && (
          <section className="rounded-lg border border-line bg-surface-2 px-4 py-3">
            <div className="flex items-center justify-between">
              <div className="eyebrow">
                {e.resolution.kind === "acknowledged" ? "Acknowledged" : e.resolution.kind === "accepted" ? "Accepted" : e.category === "policy" ? "Decided" : "Source chosen"}
              </div>
              {canAct && e.status !== "acknowledged" && (
                <Button variant="ghost" size="sm" onClick={() => setChanging(true)}>
                  Change
                </Button>
              )}
            </div>
            {e.resolution.selected_value && <div className="mt-1 text-[13.5px] font-medium text-ink">{e.resolution.selected_value}</div>}
            {e.resolution.source && (
              <div className="mt-0.5 text-[12px] text-ink-3">
                {e.category === "policy" ? "Evidence" : "Source"}: {e.resolution.source}
              </div>
            )}
            <p className="mt-1 text-[13px] leading-relaxed text-ink-2">“{e.resolution.rationale}”</p>
            <div className="mt-1.5 text-[11.5px] text-ink-4">
              {name(e.resolution.resolved_by)} · {dateTime(e.resolution.resolved_at)}
            </div>
          </section>
        )}

        {showForm && view && <Act e={e} busy={busy} send={send} openInputs={openInputs} onCancel={changing ? () => setChanging(false) : undefined} />}
        {!canAct && isOpen(e) && view && (
          <p className="rounded-md bg-paper px-3 py-2 text-[12.5px] text-ink-3">
            {busy ? "The engine is working on the last answer." : "Only a reviewer or preparer can decide findings, while the run waits at gate G1."}
          </p>
        )}
      </div>
    </article>
  );
}

// ------------------------------------------------------------------------------------------------ the actions

function Act({
  e,
  busy,
  send,
  openInputs,
  onCancel,
}: {
  e: ExceptionRecord;
  busy: boolean;
  send: (cmd: Record<string, unknown>, done?: string) => void;
  openInputs: () => void;
  onCancel?: () => void;
}) {
  const runId = useRunId();
  const compliance = useCompliance(runId);
  const test = e.category === "policy" ? compliance.data?.tests.find((t) => t.test_id === e.subject) : undefined;
  const [why, setWhy] = useState("");
  const [choice, setChoice] = useState<string | null>(e.options.find((o) => o.proposed)?.ref ?? null);
  const [status, setStatus] = useState<string | null>(null);
  const [evidence, setEvidence] = useState("");

  const resolve = (resolution: string, extra: Record<string, unknown> = {}, done = "Recorded") =>
    send({ kind: "g1.resolve", exception_id: e.exception_id, fingerprint: e.fingerprint, resolution, rationale: why.trim(), ...extra }, done);

  const footer = (label: string, onClick: () => void, ok: boolean, tone: "default" | "destructive" = "default") => (
    <div className="flex items-center justify-end gap-2 pt-1">
      {onCancel && (
        <Button variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
      )}
      <Button variant={tone} onClick={onClick} disabled={!ok || busy}>
        {busy ? <Spinner className="text-white" /> : null}
        {label}
      </Button>
    </div>
  );

  // 1. sources disagree: choose one
  if (e.options.length > 0) {
    return (
      <Shell title="Choose the source to use" note="The documents disagree. The value you choose is used everywhere, marked as your decision.">
        <ChoiceList
          value={choice}
          onChange={setChoice}
          choices={e.options.map((o) => ({
            value: o.ref,
            label: <span className="num">{o.value}</span>,
            help: o.source,
            aside: o.proposed ? <Pill tone="teal" dot={false}>Ranked first</Pill> : undefined,
          }))}
        />
        <Rationale value={why} onChange={setWhy} placeholder="Why this source: for example, the later filing of the same rank supersedes the earlier one." />
        {footer("Use this source", () => {
          const o = e.options.find((x) => x.ref === choice);
          resolve("selected_value", { selected_value: o?.ref, source: o?.source }, "Source chosen");
        }, !!choice && rationaleOk(why))}
      </Shell>
    );
  }

  // 2. a rule the engine leaves to judgement: decide it
  if (e.category === "policy" && e.code === "manual_review") {
    const waits = /application amount/i.test(e.detail);
    const naAllowed = !test || ["financial_sector_only", "manual_review"].includes(test.kind);
    return (
      <Shell
        title="Your judgement on this rule"
        note="The engine could not conclude it from the documents and the bank's figures. Your decision is recorded with your name, the time and your reason."
      >
        {waits && (
          <div className="flex items-center justify-between gap-3 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-[12.5px] text-amber-900">
            <span>This test waits for the application amount. Entering it may settle the test without a judgement.</span>
            <Button size="sm" variant="outline" onClick={openInputs}>
              Enter amount
            </Button>
          </div>
        )}
        <ChoiceList
          value={status}
          onChange={setStatus}
          columns={3}
          choices={[
            { value: "compliant", label: "Compliant", help: "The rule is met.", tone: "green" },
            { value: "breached", label: "Breached", help: "Goes to the approver as a deviation.", tone: "red" },
            { value: "not_applicable", label: "Not applicable", help: naAllowed ? "The rule does not apply to this issue." : "This rule cannot be set aside.", disabled: !naAllowed },
          ]}
        />
        <Rationale value={why} onChange={setWhy} placeholder="What you relied on, for example the rating letter dated … or the exposure report as of …" />
        <label className="block">
          <span className="mb-1.5 block text-[12.5px] font-medium text-ink">
            Evidence <span className="font-normal text-ink-4">(optional: a document, page or report)</span>
          </span>
          <Input value={evidence} onChange={(x) => setEvidence(x.target.value.slice(0, 300))} className="bg-surface" />
        </label>
        {footer(
          "Record decision",
          () =>
            send(
              { kind: "g1.decide", test_id: e.subject, status, rationale: why.trim(), evidence: evidence.trim() ? [evidence.trim()] : [] },
              "Decision recorded",
            ),
          !!status && rationaleOk(why),
        )}
      </Shell>
    );
  }

  // 3. information: acknowledge
  if (e.severity === "info") {
    return (
      <Shell title="Acknowledge" note="Information items do not block anything; acknowledging records that you have read this one.">
        <Rationale value={why} onChange={setWhy} placeholder="e.g. Noted; the assumption matches the bank's template." />
        {footer("Acknowledge", () => resolve("acknowledged", {}, "Acknowledged"), rationaleOk(why))}
      </Shell>
    );
  }

  // 4. everything else: say why it stands (or fix it at its source)
  const routes: Record<string, { title: string; note: ReactNode; fix?: string }> = {
    breach: {
      title: "Accept as a deviation",
      note: "The breach stays in the note and goes to the approver as a deviation to approve or refuse. Say why the bank may still apply.",
    },
    reviewer_entry: {
      title: "Enter it, or accept that it stays missing",
      note: "Entering the value is the usual answer; every figure that waits for it is then worked out.",
      fix: "Enter in reviewer inputs",
    },
    anchor_origin: {
      title: "Classify the investor, or accept it stays unclassified",
      note: "The note shows unclassified investors apart from the domestic and foreign shares.",
      fix: "Classify in reviewer inputs",
    },
    bank_parameter: {
      title: "Accept that the bank figure is not available",
      note: "The tests that need it stay with a reviewer's judgement. Say where the figure will come from.",
    },
    missing_document: {
      title: "Accept and proceed without the document",
      note: "The fields that come from it stay missing in the note.",
    },
  };
  const r = routes[e.code] ?? { title: "Accept: the finding stands", note: "The finding stays visible in the working and the note, with your reason." };
  return (
    <Shell title={r.title} note={r.note}>
      {r.fix && (
        <Button variant="outline" onClick={openInputs} className="w-full justify-between">
          {r.fix} <ArrowRight />
        </Button>
      )}
      <Rationale value={why} onChange={setWhy} placeholder={e.code === "breach" ? "e.g. Strategic sector exposure; recommend a CFO deviation as the committee advised on …" : "Why the finding can stand."} />
      {footer(e.code === "breach" ? "Accept as deviation" : "Accept", () => resolve("accepted", {}, "Accepted"), rationaleOk(why), e.code === "breach" ? "destructive" : "default")}
    </Shell>
  );
}

function Shell({ title, note, children }: { title: string; note?: ReactNode; children: ReactNode }) {
  return (
    <section className="space-y-3 rounded-lg border border-navy-200 bg-navy-50/30 px-4 py-4">
      <div>
        <h3 className="text-[14px] font-semibold text-ink">{title}</h3>
        {note && <div className="mt-0.5 text-[12.5px] leading-relaxed text-ink-3">{note}</div>}
      </div>
      {children}
    </section>
  );
}

// ------------------------------------------------------------------------------------------------ dialogs

function CompleteDialog({
  view,
  open,
  onOpenChange,
  busy,
  send,
}: {
  view: G1View;
  open: boolean;
  onOpenChange: (o: boolean) => void;
  busy: boolean;
  send: (cmd: Record<string, unknown>, done?: string, after?: () => void) => void;
}) {
  const [note, setNote] = useState("");
  const [sure, setSure] = useState(false);
  const s = view.summary.by_severity;
  const majors = s.open_major ?? 0;
  const needsNote = view.needs_note;
  const ok = sure && (!needsNote || rationaleOk(note));
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[88vh] overflow-y-auto sm:max-w-[560px]">
        <DialogHeader>
          <DialogTitle>Complete the review</DialogTitle>
          <DialogDescription>
            The engine then writes version {view.version} of the note, the working and the deck from these figures, and
            the run goes to sign-off. Anyone who decided anything here cannot check or approve it.
          </DialogDescription>
        </DialogHeader>
        <div className="grid grid-cols-3 gap-2 text-center">
          {[
            ["Open major", majors, majors ? "amber" : "green"],
            ["Open minor", s.open_minor ?? 0, "neutral"],
            ["Open info", s.open_info ?? 0, "neutral"],
          ].map(([label, n, tone]) => (
            <div key={label as string} className={cn("rounded-lg border border-line px-3 py-2", TONE[tone as "amber"].soft)}>
              <div className="num text-[18px] font-semibold text-ink">{indian(n as number)}</div>
              <div className="text-[11.5px] text-ink-3">{label}</div>
            </div>
          ))}
        </div>
        <CrossChecks view={view} />
        {needsNote && (
          <Rationale
            value={note}
            onChange={setNote}
            max={1000}
            label="Why major findings stay open"
            placeholder="e.g. The bank's credit exposure to the group is confirmed by Credit separately and will be attached before the committee."
          />
        )}
        <label className="flex items-start gap-2.5 text-[13px] text-ink-2">
          <input type="checkbox" checked={sure} onChange={(x) => setSure(x.target.checked)} className="mt-0.5 size-4 accent-navy-800" />
          I have read every open finding and the note may be written from these figures.
        </label>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button
            disabled={!ok || busy}
            onClick={() =>
              send(
                { kind: "g1.complete", confirm: true, note: needsNote ? note.trim() : note.trim() || null },
                "Review completed. The note is being written.",
                () => onOpenChange(false),
              )
            }
          >
            {busy ? <Spinner className="text-white" /> : <CheckCheck />} Complete review
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function AckDialog({
  count,
  open,
  onOpenChange,
  busy,
  send,
}: {
  count: number;
  open: boolean;
  onOpenChange: (o: boolean) => void;
  busy: boolean;
  send: (cmd: Record<string, unknown>, done?: string, after?: () => void) => void;
}) {
  const [why, setWhy] = useState("");
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[520px]">
        <DialogHeader>
          <DialogTitle>Acknowledge {plural(count, "information item")}</DialogTitle>
          <DialogDescription>
            One reason for all of them. Only information items are covered; nothing of any other severity is swept up.
          </DialogDescription>
        </DialogHeader>
        <Rationale value={why} onChange={setWhy} placeholder="e.g. Read and noted; none changes a figure in the note." />
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button disabled={!rationaleOk(why) || busy} onClick={() => send({ kind: "g1.acknowledge_info", rationale: why.trim() }, "Acknowledged", () => onOpenChange(false))}>
            Acknowledge all
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
