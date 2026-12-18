"use client";

// A policy rule as a reviewer reads it (its words, what it requires, what was found, why it waits) and the list of
// figures and inputs it rests on. Shared by the findings and the compliance screens.

import { cn } from "cn";
import { ArrowRight, ChevronRight } from "lucide-react";
import type { ReactNode } from "react";

import { useInspector } from "@/components/inspector";
import { Pill, SourceTag } from "@/components/kit";
import { dateTime, factValue, metricValue } from "@/lib/format";
import { useCompliance, useWorking } from "@/lib/hooks";
import { COMPLIANCE, docLabel } from "@/lib/labels";
import type { ComplianceTest } from "@/lib/types";
import { indexWorking } from "@/lib/working";

/** The rule itself: its words, what it requires, what was found and why it waits. `brief` leaves out the two lines a
 * table row already shows (required and found). */
export function RuleFacts({ test, name, brief = false }: { test: ComplianceTest; name: (id: string) => string; brief?: boolean }) {
  const engine = COMPLIANCE[test.computed] ?? { label: test.computed, tone: "neutral" as const };
  const why = reasons(test.note);
  const where = [test.section, test.page ? `page ${test.page}` : null].filter(Boolean).join(" · ");
  return (
    <section className="overflow-hidden rounded-lg border border-line bg-surface">
      <blockquote className="border-b border-line bg-paper px-4 py-3">
        <p className="font-serif text-[15px] italic leading-relaxed text-ink">“{test.clause}”</p>
        <footer className="mt-1 flex flex-wrap items-center gap-x-2 text-[11.5px] text-ink-4">
          {where && <span>{where}</span>}
          <span className="font-mono text-[10.5px]">{test.test_id}</span>
        </footer>
      </blockquote>
      <dl className="divide-y divide-line">
        {!brief && <Line k="Required">{test.threshold}</Line>}
        {!brief && (
          <Line k="Found">
            {test.actual ? <span className="num">{test.actual}</span> : <span className="text-ink-4">Not worked out</span>}
          </Line>
        )}
        {test.readings.length > 0 && (
          <Line k="Readings">
            <ul className="space-y-1.5">
              {test.readings.map((r) => {
                const rs = COMPLIANCE[r.status] ?? { label: r.status, tone: "neutral" as const };
                return (
                  <li key={r.definition} className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
                    <span className={cn(r.primary ? "font-medium text-ink" : "text-ink-2")}>{r.label}</span>
                    {r.actual && <span className="num text-ink-3">{r.actual}</span>}
                    <Pill tone={rs.tone} dot={false} className="h-[19px] px-1.5 text-[10.5px]">
                      {rs.label}
                    </Pill>
                    {r.primary && <span className="text-[11px] text-ink-4">used for the result</span>}
                  </li>
                );
              })}
            </ul>
          </Line>
        )}
        {test.condition && <Line k="Condition">{test.condition}</Line>}
        {why.length > 0 && (
          <Line k={test.computed === "manual_review" ? "Why it needs you" : "Note"}>
            {why.length === 1 ? (
              why[0]
            ) : (
              <ul className="list-disc space-y-1 pl-4 marker:text-ink-4">
                {why.map((w) => (
                  <li key={w}>{w}</li>
                ))}
              </ul>
            )}
          </Line>
        )}
        <Line k="Result">
          <span className="flex flex-wrap items-center gap-2">
            <span className="text-[12px] text-ink-3">Engine</span>
            <Pill tone={engine.tone} dot={false}>
              {engine.label}
            </Pill>
            {test.decision && (
              <>
                <ArrowRight className="size-3.5 text-ink-4" />
                <span className="text-[12px] text-ink-3">Reviewer</span>
                <Pill tone={(COMPLIANCE[test.decision.status] ?? engine).tone} dot={false}>
                  {(COMPLIANCE[test.decision.status] ?? engine).label}
                </Pill>
                <span className="text-[11.5px] text-ink-4">
                  {name(test.decision.decided_by)} · {dateTime(test.decision.decided_at)}
                </span>
              </>
            )}
          </span>
        </Line>
        {test.decision && (
          <Line k="Reviewer's reason">
            <span className="text-ink-2">“{test.decision.rationale}”</span>
            {test.decision.evidence.length > 0 && (
              <span className="mt-0.5 block text-[12px] text-ink-3">Evidence: {test.decision.evidence.join("; ")}</span>
            )}
          </Line>
        )}
      </dl>
    </section>
  );
}

export function Line({ k, children }: { k: string; children: ReactNode }) {
  return (
    <div className="grid grid-cols-[124px_minmax(0,1fr)] gap-3 px-4 py-2.5">
      <dt className="pt-px text-[12px] font-medium text-ink-3">{k}</dt>
      <dd className="min-w-0 text-[13px] leading-relaxed text-ink">{children}</dd>
    </div>
  );
}

/** The engine's note, split into its separate reasons ("not computed: a; b" reads as two points). */
export function reasons(note: string | null): string[] {
  if (!note) return [];
  return note
    .replace(/^not computed:\s*/i, "")
    .split(/;\s+/)
    .map((s) => s.trim())
    .filter(Boolean)
    .map((s) => s.charAt(0).toUpperCase() + s.slice(1));
}

interface EvidenceLine {
  ref: string;
  kind: "rule" | "F" | "C" | "R" | "ref";
  badge?: string;
  label: string;
  sub?: string;
  value: ReactNode;
  /** the value as plain words, for screen readers */
  spoken: string | null;
}

const REF_BADGE: [RegExp, string][] = [
  [/^bank\./, "Bank"],
  [/^(policy|reading)\./, "Policy"],
  [/^scenario\./, "Scenario"],
  [/^template\./, "Template"],
  [/^assumed\./, "Assumed"],
  [/^period\./, "Period"],
  [/^derived\./, "Derived"],
];

/** "bank.exposure.group_borrower" reads "Exposure · group borrower"; a "#variant" reads "(variant)". */
export function humanRef(plain: string): string {
  const [path, variant] = plain.split("#", 2);
  const rest = path.split(".").slice(1).join(" · ").replace(/_/g, " ") + (variant ? ` (${variant.replace(/_/g, " ")})` : "");
  return rest.trim() ? rest.charAt(0).toUpperCase() + rest.slice(1) : plain;
}

/** What a finding or a rule rests on: each figure, fact or input with its value, opening in the inspector. */
export function Evidence({
  runId,
  refs,
  subject,
  title = "What it rests on",
  strip,
}: {
  runId: string;
  refs: string[];
  /** the finding's subject, listed first; empty when the list sits inside the rule itself */
  subject: string;
  title?: string;
  /** shown inside a rule: its figures drop this name ("Single IPO limit: headroom after" reads "Headroom after") */
  strip?: string;
}) {
  const inspector = useInspector();
  const working = useWorking(runId);
  const compliance = useCompliance(runId);
  const ix = working.data ? indexWorking(working.data) : null;
  const tests = compliance.data ? new Map(compliance.data.tests.map((t) => [t.test_id, t])) : null;
  const policyMetrics = compliance.data ? new Map(compliance.data.metrics.map((m) => [m.metric_id, m])) : null;
  // A ref names a figure, a fact or an input; some rules rest on plain statements instead (the litigation summary,
  // the declarations in the offer document), which are listed as they are.
  const statements = Array.from(new Set(refs.filter((r) => /\s/.test(r))));
  const all = Array.from(new Set([subject, ...refs])).filter(
    (r) => r && !r.startsWith("document.") && !r.startsWith("calc.") && !/\s/.test(r),
  );
  if (!all.length && !statements.length) return null;

  const missing = (text: string) => <span className="font-normal text-ink-4">{text}</span>;
  const describe = (ref: string): EvidenceLine => {
    const plain = ref.replace(/^metric:/, "");
    const doc = plain.match(/^([A-Z][A-Z0-9]*-[0-9a-f]{6,}):(.+)$/);
    const key = doc ? doc[2] : plain;
    const t = doc ? undefined : tests?.get(plain);
    if (t) {
      const c = COMPLIANCE[t.status] ?? { label: t.status, tone: "neutral" as const };
      return {
        ref,
        kind: "rule",
        label: t.title,
        spoken: c.label,
        value: (
          <Pill tone={c.tone} dot={false} className="h-[19px] px-1.5 text-[10.5px]">
            {c.label}
          </Pill>
        ),
      };
    }
    const m = doc ? undefined : (ix?.metrics.get(plain) ?? policyMetrics?.get(plain));
    if (m) {
      const shown = m.value === null ? null : metricValue(m.value, m.unit);
      return { ref, kind: "C", label: m.name, spoken: shown ?? "not worked out", value: shown ?? missing("not worked out") };
    }
    const f = ix?.facts.get(key);
    if (f || doc) {
      const shown = f && f.value !== null && f.value !== undefined ? factValue(f.value, f.unit, f.type) : null;
      return {
        ref,
        kind: "F",
        label: f?.name ?? key,
        sub: doc ? docLabel(doc[1]) : undefined,
        spoken: shown ?? "missing",
        value: shown ?? missing("missing"),
      };
    }
    if (plain.startsWith("reviewer.")) return { ref, kind: "R", label: humanRef(plain), value: null, spoken: null };
    return { ref, kind: "ref", badge: REF_BADGE.find(([re]) => re.test(plain))?.[1], label: humanRef(plain), value: null, spoken: null };
  };

  const lines = all.map(describe);
  // Two lines with one name (a rule and its limit, say): the second says which part it is.
  const seen = new Map<string, number>();
  for (const l of lines) seen.set(l.label, (seen.get(l.label) ?? 0) + 1);
  for (const l of lines)
    if ((seen.get(l.label) ?? 0) > 1 && l.kind !== "rule") l.label = `${l.label}: ${l.ref.split(".").pop()?.replace(/_/g, " ")}`;
  // Under a rule, its own figures drop the rule's name: "Group borrower exposure: headroom after" reads "Headroom after",
  // and the figure that carries the rule's own name is the limit itself.
  const ruleLine = lines.find((l) => l.kind === "rule");
  const head = ruleLine?.label ?? strip;
  if (head)
    for (const l of lines) {
      if (l.kind === "rule") continue;
      if (l.label.startsWith(`${head}: `)) {
        const rest = l.label.slice(head.length + 2);
        l.label = rest.charAt(0).toUpperCase() + rest.slice(1);
      } else if (l.kind === "C" && l.label === head) l.label = "The limit";
    }

  const shown = lines.slice(0, 12);
  // a rule whose only ref is itself says nothing more than the rule does
  const onlyItself = lines.length === 1 && lines[0].kind === "rule";
  if (onlyItself && !statements.length) return null;
  return (
    <section>
      <div className="eyebrow mb-2">{title}</div>
      {statements.length > 0 && (
        <ul className={cn("space-y-1.5", !onlyItself && "mb-2")}>
          {statements.map((s) => (
            <li key={s} className="rounded-md border border-line bg-paper px-3 py-2 text-[12.5px] leading-relaxed text-ink-2">
              {s}
            </li>
          ))}
        </ul>
      )}
      {!onlyItself && (
        <div className="overflow-hidden rounded-lg border border-line bg-surface">
          {shown.map((l) => (
            <button
              key={l.ref}
              type="button"
              onClick={() => inspector.open(l.ref)}
              // a plain name for screen readers; the hover keeps the reference for tracing
              aria-label={`${l.label}${l.spoken !== null ? `: ${l.spoken}` : ""}. Open the details`}
              title={l.ref}
              className={cn(
                "group flex w-full items-center gap-3 border-b border-line px-3 py-2 text-left last:border-0 hover:bg-navy-50/40",
                l.kind !== "rule" && ruleLine && "pl-6",
              )}
            >
              {l.kind === "rule" ? (
                <span className="inline-flex h-[18px] items-center rounded-[4px] bg-navy-800 px-1.5 text-[10px] font-semibold uppercase tracking-wide text-white">
                  Rule
                </span>
              ) : l.kind === "ref" ? (
                <span className="inline-flex h-[18px] min-w-[22px] items-center justify-center rounded-[4px] bg-paper px-1.5 text-[10px] font-semibold uppercase tracking-wide text-ink-3 ring-1 ring-inset ring-line-2">
                  {l.badge ?? "Input"}
                </span>
              ) : (
                <SourceTag tag={l.kind} />
              )}
              <span className={cn("min-w-0 flex-1 truncate text-[13px] group-hover:text-ink", l.kind === "rule" ? "font-medium text-ink" : "text-ink-2")}>
                {l.label}
                {l.sub && <span className="ml-1.5 text-[11.5px] text-ink-4">{l.sub}</span>}
              </span>
              {l.value !== null && <span className="num shrink-0 text-[13px] font-medium text-ink">{l.value}</span>}
              <ChevronRight className="size-3.5 shrink-0 text-ink-4 transition-transform group-hover:translate-x-0.5 group-hover:text-ink-2" />
            </button>
          ))}
        </div>
      )}
      {lines.length > shown.length && <p className="mt-1.5 text-[12px] text-ink-4">and {lines.length - shown.length} more in the working</p>}
    </section>
  );
}
