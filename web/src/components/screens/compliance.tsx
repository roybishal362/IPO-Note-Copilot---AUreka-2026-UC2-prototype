"use client";

import { cn } from "cn";
import {
  ArrowRight,
  ChevronDown,
  ChevronRight,
  CircleAlert,
  Gavel,
  Landmark,
  Lock,
  MessageSquareText,
  Scale,
  SlidersHorizontal,
  Users,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Fragment, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { InputsSheet } from "@/components/g1/inputs-sheet";
import { useInspector } from "@/components/inspector";
import { EmptyState, ErrorPanel, Hash, Loading, PageHeader, Pill, SourceTag, Spinner, TONE } from "@/components/kit";
import { Evidence, RuleFacts } from "@/components/rule";
import { EmptyRow, SearchBox, Segmented, SectionRow, Th, Toolbar } from "@/components/table-kit";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { dateTime, day, indian, money, pct, plural, toNumber } from "@/lib/format";
import { useCompliance, useEntries, useNames } from "@/lib/hooks";
import { BASIS, COMPLIANCE, OUTCOME, stageIndex } from "@/lib/labels";
import type { ComplianceReadout, ComplianceStatus, ComplianceTest, ExceptionRecord, G1View, Metric, Reading } from "@/lib/types";
import { useGate } from "@/lib/use-gate";
import { runHref, useRunId } from "@/lib/use-run-id";

// ------------------------------------------------------------------------------------------------ shared facts

/** The order a reviewer reads results in: what stops the bid first, what is settled last. */
const STATUS_RANK: ComplianceStatus[] = [
  "blocked",
  "breached",
  "manual_review",
  "conditional",
  "monitoring",
  "compliant",
  "not_applicable",
  "not_specified",
];
const rank = (s: ComplianceStatus) => {
  const i = STATUS_RANK.indexOf(s);
  return i < 0 ? STATUS_RANK.length : i;
};

/** The policy's rules, grouped by the question each group answers. */
const THEMES: { key: string; label: string; help: string; kinds: string[] }[] = [
  {
    key: "issuer",
    label: "Issuer eligibility",
    help: "whether the company qualifies at all",
    kinds: ["rating_min", "metric_min", "profit_years", "free_float_min", "track_record_min_years", "listed_exchange"],
  },
  { key: "bid", label: "Size of the bid", help: "whether the expected allotment stays inside the holding and allotment caps", kinds: ["holding_max_pct", "allotment_max_amount", "sast"] },
  { key: "limits", label: "Bank limits", help: "whether the bank's books can take the application", kinds: ["limit", "financial_sector_only"] },
  { key: "judgement", label: "Judgement on the issuer", help: "matters the policy leaves to a person", kinds: ["manual_review"] },
  { key: "after", label: "After listing", help: "rules that apply once the shares trade", kinds: ["stop_loss"] },
  { key: "absent", label: "Not stated in the policy", help: "rules a policy usually has that this one does not state; nothing is assumed", kinds: ["not_specified"] },
];
const themeOf = (t: ComplianceTest) => THEMES.find((x) => x.kinds.includes(t.kind))?.key ?? "other";

type Filter = "all" | "breached" | "manual_review" | "conditional" | "compliant" | "other";
const FILTER_OF = (s: ComplianceStatus): Filter =>
  s === "breached" || s === "manual_review" || s === "conditional" || s === "compliant" ? s : "other";

const BOARD: Record<string, string> = { mainboard: "Mainboard", sme: "SME platform" };

const num = (m: Metric | null | undefined) => (m && m.value !== null ? toNumber(m.value) : null);
const cap = (s: string) => (s ? s.charAt(0).toUpperCase() + s.slice(1) : s);
/** "6.097012…" -> "6.097" (four places at most, as the engine states the exact threshold) */
const exact = (v: number) => String(Number(v.toFixed(4)));
/** The smallest two-place multiple strictly above v: the engine's "at least 6.10×" for "above 6.097×". */
function atLeast(v: number): number {
  const shown = Math.ceil(v * 100 - 1e-9) / 100;
  return shown <= v ? Math.round((shown + 0.01) * 100) / 100 : shown;
}
const times = (v: number, places = 2) => `${indian(v, places)}×`;

/** Figures the screen needs from the readout, found once. */
function facts(c: ComplianceReadout) {
  const metrics = new Map(c.metrics.map((m) => [m.metric_id, m]));
  const tests = new Map(c.tests.map((t) => [t.test_id, t]));
  const m = (id: string) => metrics.get(id) ?? null;
  const appAmount = num(m("allotment.application_amount#standard")) ?? toNumber(c.reviewer.application_amount);
  const appShares = num(m("allotment.application_shares#standard"));
  const price = appAmount !== null && appShares ? appAmount / appShares : null;
  const scenarios = ((c.reviewer.scenarios as string[] | undefined) ?? [])
    .map((s) => toNumber(s))
    .filter((s): s is number => s !== null && s > 0)
    .sort((a, b) => a - b);
  return { metrics, tests, m, appAmount, appShares, price, scenarios, feasible: num(m("allotment.min_feasible_subscription")) };
}
type Facts = ReturnType<typeof facts>;

// ------------------------------------------------------------------------------------------------ the screen

export function ComplianceScreen() {
  const runId = useRunId();
  const gate = useGate(runId, "G1", ["reviewer", "preparer"]);
  const s = gate.status;
  const ready = !!s && (s.status === "approved" || stageIndex(s.stage) >= 3);
  const compliance = useCompliance(runId, ready);
  const c = compliance.data;
  const v = gate.view;
  const [inputsOpen, setInputsOpen] = useState(false);

  if (!s) return <Loading label="Loading the run" />;
  if (!ready)
    return (
      <>
        <PageHeader eyebrow="Investment policy" title="Compliance" />
        <EmptyState icon={<Lock className="size-5" />} title="Nothing has been tested yet">
          The policy is tested once a reviewer has confirmed the documents and the policy at gate G0 and the engine has
          read every field and worked out every figure.
        </EmptyState>
      </>
    );

  const approved = s.status === "approved";
  return (
    <>
      <PageHeader
        eyebrow={
          <span className="flex items-center gap-2">
            Investment policy
            {approved ? (
              <Pill tone="green">Approved</Pill>
            ) : gate.here && s.status === "awaiting" && gate.allowed ? (
              <Pill tone="amber" live>
                Open for review at G1
              </Pill>
            ) : null}
          </span>
        }
        title="Compliance"
        description="Every rule of the bank's investment policy, tested against this issue and this application, with the figures behind each result. A breach goes to the approver as a deviation; a rule the engine cannot conclude waits for a reviewer's judgement."
        actions={
          <>
            {v && gate.allowed && (
              <Button variant="outline" onClick={() => setInputsOpen(true)}>
                <SlidersHorizontal /> Reviewer inputs
              </Button>
            )}
            <Button variant="outline" asChild>
              <Link href={runHref(runId, "/findings")}>
                Findings <ArrowRight />
              </Link>
            </Button>
          </>
        }
      />

      {gate.busy && gate.here && (
        <div className="mb-4 flex items-center gap-2.5 rounded-lg border border-navy-200 bg-navy-50 px-4 py-2.5 text-[13px] text-navy-800">
          <Spinner className="text-navy-700" /> Testing the policy again with your answer. This page updates by itself.
        </div>
      )}
      {compliance.error ? <ErrorPanel error={compliance.error} /> : null}
      {!c && !compliance.error && <Loading label="Loading the policy tests" />}
      {c && (
        <Body
          c={c}
          runId={runId}
          view={v}
          canAct={gate.canAct}
          busy={gate.busy}
          send={gate.send}
          openInputs={v && gate.allowed ? () => setInputsOpen(true) : undefined}
        />
      )}
      {v && (
        <InputsSheet key={v.token} runId={runId} view={v} open={inputsOpen} onOpenChange={setInputsOpen} canAct={gate.canAct} busy={gate.busy} send={gate.send} />
      )}
    </>
  );
}

function Body({
  c,
  runId,
  view,
  canAct,
  busy,
  send,
  openInputs,
}: {
  c: ComplianceReadout;
  runId: string;
  view: G1View | null;
  canAct: boolean;
  busy: boolean;
  send: (cmd: Record<string, unknown>, done?: string, after?: () => void) => void;
  openInputs?: () => void;
}) {
  const f = useMemo(() => facts(c), [c]);
  const params = useSearchParams();
  const router = useRouter();
  const path = usePathname();
  const asked = params.get("test");
  const [filter, setFilter] = useState<Filter>("all");
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<Set<string>>(() => new Set(asked ? [asked] : []));
  const tableRef = useRef<HTMLDivElement>(null);

  // a link to one rule (?test=…) opens it once the readout is here, and brings it into view
  const scrolled = useRef<string | null>(null);
  useEffect(() => {
    if (!asked || scrolled.current === asked || !f.tests.has(asked)) return;
    scrolled.current = asked;
    requestAnimationFrame(() => document.getElementById(`rule-${asked}`)?.scrollIntoView({ block: "start", behavior: "smooth" }));
  }, [asked, f.tests]);

  const showRule = (id: string) => {
    setFilter("all");
    setQ("");
    setOpen((o) => new Set(o).add(id));
    router.replace(`${path}?test=${encodeURIComponent(id)}`, { scroll: false });
    requestAnimationFrame(() => document.getElementById(`rule-${id}`)?.scrollIntoView({ block: "start", behavior: "smooth" }));
  };
  const showFilter = (next: Filter) => {
    setFilter(next);
    requestAnimationFrame(() => tableRef.current?.scrollIntoView({ block: "start", behavior: "smooth" }));
  };
  const toggle = (id: string) => {
    const opening = !open.has(id);
    setOpen((o) => {
      const n = new Set(o);
      if (n.has(id)) n.delete(id);
      else n.add(id);
      return n;
    });
    if (opening) router.replace(`${path}?test=${encodeURIComponent(id)}`, { scroll: false });
  };

  return (
    <>
      <OutcomeHero c={c} f={f} onFilter={showFilter} onRule={showRule} openInputs={canAct ? openInputs : undefined} />
      <div ref={tableRef} className="scroll-mt-[68px]">
        <RulesTable
          c={c}
          runId={runId}
          view={view}
          filter={filter}
          setFilter={setFilter}
          q={q}
          setQ={setQ}
          open={open}
          toggle={toggle}
          canAct={canAct}
          busy={busy}
          send={send}
          openInputs={openInputs}
        />
      </div>
      <SubscriptionPanel c={c} f={f} onRule={showRule} />
      <LimitsPanel c={c} f={f} onRule={showRule} />
      <ScenariosPanel c={c} f={f} />
    </>
  );
}

// ------------------------------------------------------------------------------------------------ the outcome

function OutcomeHero({
  c,
  f,
  onFilter,
  onRule,
  openInputs,
}: {
  c: ComplianceReadout;
  f: Facts;
  onFilter: (x: Filter) => void;
  onRule: (id: string) => void;
  openInputs?: () => void;
}) {
  const s = c.summary;
  const o = OUTCOME[s.outcome] ?? { label: s.outcome, tone: "neutral" as const };
  const breached = s.deviations.map((id) => f.tests.get(id)).filter((t): t is ComplianceTest => !!t);
  const [route, deviationsBy] = (s.approval ?? "").split(/\.\s*Deviations:\s*/);
  // "IPO committee (synthetic demo) recommends; CFO approves (any two members in the CFO's absence)":
  // the steps without their asides, and the stand-in rule as its own line
  const routeSteps = route ? route.split(/;\s*/).filter(Boolean).map((x) => x.replace(/\s*\([^)]*\)/g, "").trim()) : [];
  const standIn = (route?.match(/\(([^)]*absence[^)]*)\)/) ?? [])[1] ?? null;

  // the sentence under the outcome, from the structured result rather than the engine's one-line headline
  let lead: ReactNode;
  if (s.outcome === "blocked")
    lead = (
      <>
        Blocked at gate G0: {s.blocked_reason}.{" "}
        {s.provisional_outcome && <>Provisional view: {(OUTCOME[s.provisional_outcome]?.label ?? s.provisional_outcome).toLowerCase()}.</>}
      </>
    );
  else if (breached.length)
    lead = (
      <>
        Breaches {breached.length === 1 ? "one rule" : `${breached.length} rules`}:{" "}
        {breached.map((t, i) => (
          <Fragment key={t.test_id}>
            {i > 0 && "; "}
            <button type="button" onClick={() => onRule(t.test_id)} className="font-medium text-ink underline decoration-line-2 underline-offset-2 hover:decoration-ink-3">
              {t.title}
            </button>{" "}
            <span className="text-ink-3">
              ({t.actual ?? "not worked out"}; required {t.threshold})
            </span>
          </Fragment>
        ))}
        .{deviationsBy && <> A deviation goes to {deviationsBy.replace(/\.$/, "")}.</>}
      </>
    );
  else if (s.outcome === "manual_review_required") lead = <>{plural(s.manual_reviews.length, "rule needs", "rules need")} a reviewer&apos;s judgement before a conclusion.</>;
  else if (s.outcome === "eligible_subject_to_conditions")
    lead = <>Eligible if {s.conditions.length === 1 ? "one condition holds" : `${s.conditions.length} conditions hold`}; every other tested rule is met.</>;
  else lead = <>Every tested rule is met.</>;

  const counts = STATUS_RANK.filter((k) => (s.counts[k] ?? 0) > 0);
  const conditional = c.tests.filter((t) => t.status === "conditional" && t.required_subscription !== null);
  const strictest = conditional.reduce<ComplianceTest | null>(
    (a, t) => (a === null || (toNumber(t.required_subscription) ?? 0) > (toNumber(a.required_subscription) ?? 0) ? t : a),
    null,
  );
  const strictestValue = strictest ? toNumber(strictest.required_subscription) : null;
  const ceilingAmount = num(f.m("limits.max_application_amount"));
  const ceilingShares = num(f.m("limits.max_application_shares"));
  const binding = (f.m("limits.max_application_shares")?.note ?? "").split(";")[0].replace(/^binding constraint:\s*/, "");

  return (
    <section className="panel mb-4 overflow-hidden">
      <div className={cn("flex flex-wrap items-start gap-x-8 gap-y-4 border-b border-line px-5 py-4", TONE[o.tone].soft)}>
        <div className="min-w-0 flex-1">
          <div className="eyebrow mb-1.5">Outcome now</div>
          <div className="flex items-center gap-2.5">
            <OutcomeIcon outcome={s.outcome} />
            <h2 className="text-[20px] font-semibold leading-tight tracking-[-0.01em] text-ink">{o.label}</h2>
          </div>
          <p className="mt-1.5 max-w-4xl text-[13.5px] leading-relaxed text-ink-2">{lead}</p>
          {s.outcome !== "blocked" && breached.length > 0 && s.manual_reviews.length > 0 && (
            <p className="mt-1 text-[13px] text-ink-3">
              {plural(s.manual_reviews.length, "other rule needs", "other rules need")} a reviewer&apos;s judgement as well.
            </p>
          )}
          <div className="mt-3 flex flex-wrap items-center gap-1.5" aria-label="Results by status">
            {counts.map((k) => {
              const st = COMPLIANCE[k];
              const target = FILTER_OF(k);
              return (
                <button
                  key={k}
                  type="button"
                  onClick={() => onFilter(target)}
                  className={cn(
                    "inline-flex h-7 items-center gap-1.5 rounded-full bg-surface px-2.5 text-[12px] ring-1 ring-inset transition-shadow hover:shadow-raised",
                    TONE[st.tone].ring,
                  )}
                  title={`Show the ${st.label.toLowerCase()} rules`}
                >
                  <span className={cn("size-1.5 rounded-full", TONE[st.tone].dot)} />
                  <span className="num font-semibold text-ink">{s.counts[k]}</span>
                  <span className="text-ink-2">{st.label.toLowerCase()}</span>
                </button>
              );
            })}
          </div>
        </div>
      </div>

      <div className="grid divide-y divide-line sm:grid-cols-2 sm:divide-y-0 lg:grid-cols-4 lg:divide-x">
        <Fact
          label="Application"
          value={f.appAmount !== null ? money(f.appAmount) : <span className="text-ink-4">Not entered</span>}
          sub={
            f.appAmount !== null && f.appShares !== null ? (
              <>
                {indian(f.appShares)} shares{f.price ? <> at ₹{indian(f.price, Number.isInteger(f.price) ? 0 : 2)}</> : null}, in whole lots
              </>
            ) : (
              "The limits and the allotment tests wait for it"
            )
          }
          action={
            openInputs && (
              <Button variant="outline" size="sm" className="h-7 px-2 text-[11.5px]" onClick={openInputs}>
                {f.appAmount !== null ? "Change" : "Enter"}
              </Button>
            )
          }
        />
        <Fact
          label="Largest the limits allow"
          value={ceilingAmount !== null ? money(ceilingAmount) : <span className="text-ink-4">Not worked out</span>}
          sub={
            ceilingAmount !== null ? (
              <>
                {ceilingShares !== null && <>{indian(ceilingShares)} shares · </>}bound by the {binding || "limits"}. A ceiling, not a
                recommendation.
              </>
            ) : (
              "Needs the application and the bank's limits"
            )
          }
        />
        <Fact
          label="Subscription conditions"
          value={
            strictestValue !== null ? (
              <>
                Met from {times(atLeast(strictestValue))} <span className="text-[13px] font-normal text-ink-3">QIB</span>
              </>
            ) : (
              <span className="text-ink-3">None</span>
            )
          }
          sub={
            strictest && strictestValue !== null ? (
              <>
                Set by{" "}
                <button type="button" onClick={() => onRule(strictest.test_id)} className="underline decoration-line-2 underline-offset-2 hover:text-ink">
                  {strictest.title.toLowerCase()}
                </button>
                {f.feasible !== null && <>. The bank&apos;s own bid alone makes it {times(f.feasible)}.</>}
              </>
            ) : (
              "No rule depends on how much the issue is subscribed"
            )
          }
        />
        <Fact
          label="Who approves"
          value={<span className="text-[15px]">{routeSteps.length ? cap(routeSteps[routeSteps.length - 1].replace(/\s+approves$/, "")) : "Not stated"}</span>}
          sub={
            route ? (
              <>
                {routeSteps.map((step, i) => (
                  <Fragment key={step}>
                    {i > 0 && <ArrowRight className="mx-1 inline size-3 text-ink-4" />}
                    {step}
                  </Fragment>
                ))}
                {standIn && <span className="mt-0.5 block text-ink-4">{cap(standIn)}.</span>}
              </>
            ) : (
              "The policy names no approval route for this board"
            )
          }
        />
      </div>

      <footer className="flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-line bg-surface-2 px-5 py-2 text-[11.5px] text-ink-3">
        <span>
          <span className="text-ink-4">Policy</span> {s.policy_name}
          {s.policy_version && <> · version {s.policy_version}</>}
        </span>
        <span>
          <span className="text-ink-4">Rules for</span> {BOARD[c.board] ?? c.board}
        </span>
        <span>
          <span className="text-ink-4">Figures as of</span> {day(c.as_of)}
        </span>
        <span className="ml-auto flex items-center gap-1">
          <span className="text-ink-4">Result fingerprint</span>
          <Hash value={s.fingerprint} n={12} className="text-[11px]" />
        </span>
      </footer>
    </section>
  );
}

function OutcomeIcon({ outcome }: { outcome: string }) {
  const tone = OUTCOME[outcome]?.tone ?? "neutral";
  return (
    <span className={cn("flex size-7 shrink-0 items-center justify-center rounded-full ring-1 ring-inset", TONE[tone].pill)}>
      {outcome === "eligible" ? <Scale className="size-3.5" /> : outcome === "blocked" ? <Lock className="size-3.5" /> : <CircleAlert className="size-3.5" />}
    </span>
  );
}

function Fact({ label, value, sub, action }: { label: string; value: ReactNode; sub: ReactNode; action?: ReactNode }) {
  return (
    <div className="min-w-0 px-5 py-3.5">
      <div className="flex items-center justify-between gap-2">
        <span className="eyebrow">{label}</span>
        {action}
      </div>
      <div className="num mt-1.5 text-[19px] font-semibold leading-tight text-ink">{value}</div>
      <div className="mt-1 text-[12px] leading-snug text-ink-3">{sub}</div>
    </div>
  );
}

// ------------------------------------------------------------------------------------------------ the rules

function RulesTable({
  c,
  runId,
  view,
  filter,
  setFilter,
  q,
  setQ,
  open,
  toggle,
  canAct,
  busy,
  send,
  openInputs,
}: {
  c: ComplianceReadout;
  runId: string;
  view: G1View | null;
  filter: Filter;
  setFilter: (f: Filter) => void;
  q: string;
  setQ: (q: string) => void;
  open: Set<string>;
  toggle: (id: string) => void;
  canAct: boolean;
  busy: boolean;
  send: (cmd: Record<string, unknown>, done?: string, after?: () => void) => void;
  openInputs?: () => void;
}) {
  const name = useNames();
  const exceptions = view?.exceptions ?? [];
  const entries = useEntries(runId);
  const noteBy = useMemo(() => {
    const m = new Map<string, { actor: string; at: string }>();
    for (const e of entries.data ?? []) if (e.action === "note_added") m.set(e.subject, { actor: e.actor, at: e.at });
    return m;
  }, [entries.data]);

  const count = (k: Filter) => (k === "all" ? c.tests.length : c.tests.filter((t) => FILTER_OF(t.status) === k).length);
  const needle = q.trim().toLowerCase();
  const shown = c.tests
    .filter((t) => filter === "all" || FILTER_OF(t.status) === filter)
    .filter((t) => !needle || `${t.title} ${t.test_id} ${t.threshold} ${t.actual ?? ""} ${t.clause}`.toLowerCase().includes(needle));
  const groups = [...THEMES.map((x) => x.key), "other"]
    .map((key) => ({
      key,
      theme: THEMES.find((x) => x.key === key),
      rows: shown.filter((t) => themeOf(t) === key).sort((a, b) => rank(a.status) - rank(b.status) || a.title.localeCompare(b.title)),
    }))
    .filter((g) => g.rows.length);

  return (
    <section className="panel mb-4 overflow-clip">
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-4 py-3">
        <div>
          <h2 className="text-[13.5px] font-semibold text-ink">Every rule, tested</h2>
          <p className="mt-0.5 text-[12.5px] text-ink-3">Open a rule for its words in the policy, the figures behind the result and the reviewer&apos;s notes.</p>
        </div>
      </header>
      <Toolbar>
        <Segmented
          label="Show rules by result"
          value={filter}
          onChange={setFilter}
          options={[
            ["all", "All", count("all")],
            ["breached", "Breached", count("breached")],
            ["manual_review", "Needs judgement", count("manual_review")],
            ["conditional", "Conditional", count("conditional")],
            ["compliant", "Compliant", count("compliant")],
            ["other", "Other", count("other")],
          ]}
        />
        <SearchBox value={q} onChange={setQ} placeholder="Search a rule, a clause or a figure" />
      </Toolbar>
      <table className="w-full table-fixed border-separate border-spacing-0 text-[13px]">
        <colgroup>
          <col className="w-[150px]" />
          <col />
          <col className="w-[27%]" />
          <col className="w-[27%]" />
          <col className="w-[40px]" />
        </colgroup>
        <thead>
          <tr>
            <Th>Result</Th>
            <Th>Rule</Th>
            <Th>Required</Th>
            <Th>Found</Th>
            <Th>
              <span className="sr-only">Open</span>
            </Th>
          </tr>
        </thead>
        <tbody>
          {groups.length === 0 && <EmptyRow cols={5}>No rule matches.</EmptyRow>}
          {groups.map((g) => (
            <Fragment key={g.key}>
              <SectionRow cols={5}>
                {g.theme?.label ?? "Other rules"}
                {g.theme && <span className="ml-2 font-normal text-ink-4">{g.theme.help}</span>}
              </SectionRow>
              {g.rows.map((t) => {
                const isOpen = open.has(t.test_id);
                const st = COMPLIANCE[t.status] ?? { label: t.status, tone: "neutral" as const };
                const note = c.notes?.[t.test_id];
                return (
                  <Fragment key={t.test_id}>
                    <tr
                      id={`rule-${t.test_id}`}
                      onClick={() => toggle(t.test_id)}
                      className={cn("group scroll-mt-[96px] cursor-pointer align-top", isOpen ? "bg-navy-50/40" : "hover:bg-surface-2")}
                    >
                      <td className="border-b border-line px-3 py-2.5">
                        <span className="flex flex-wrap items-center gap-1">
                          <Pill tone={st.tone}>{st.label}</Pill>
                          {t.decision && <SourceTag tag="R" />}
                        </span>
                      </td>
                      <td className="border-b border-line px-3 py-2.5">
                        <button
                          type="button"
                          aria-expanded={isOpen}
                          onClick={(e) => {
                            e.stopPropagation();
                            toggle(t.test_id);
                          }}
                          className="text-left font-medium text-ink focus-visible:outline-2 focus-visible:outline-navy-700"
                        >
                          {t.title}
                        </button>
                        <div className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11.5px] text-ink-4">
                          <span className="font-mono text-[10.5px]">{t.test_id}</span>
                          {t.sensitive && (
                            <Tooltip>
                              <TooltipTrigger asChild>
                                <span className="inline-flex items-center gap-1 font-medium text-amber-700">
                                  <Gavel className="size-3" /> Depends on the reading
                                </span>
                              </TooltipTrigger>
                              <TooltipContent className="max-w-72">
                                The result changes with how the rule is read. Adopt the bank&apos;s reading at gate G0, or decide it at G1.
                              </TooltipContent>
                            </Tooltip>
                          )}
                          {t.decision && <span>Decided by {name(t.decision.decided_by)}</span>}
                          {note && (
                            <span className="inline-flex items-center gap-1 text-navy-700">
                              <MessageSquareText className="size-3" /> Note
                            </span>
                          )}
                          {t.status === "breached" && t.severity === "critical" && (
                            <span className="inline-flex items-center gap-1 font-medium text-red-700">
                              <Lock className="size-3" /> Blocks approval
                            </span>
                          )}
                        </div>
                      </td>
                      <td className="border-b border-line px-3 py-2.5 text-ink-2">
                        {t.kind === "manual_review" ? <span className="text-ink-3">A reviewer&apos;s judgement</span> : cap(t.threshold)}
                      </td>
                      <td className="border-b border-line px-3 py-2.5">
                        <Found t={t} c={c} />
                      </td>
                      <td className="border-b border-line px-2 py-2.5 text-right text-ink-4">
                        {isOpen ? <ChevronDown className="ml-auto size-4" /> : <ChevronRight className="ml-auto size-4 transition-transform group-hover:translate-x-0.5" />}
                      </td>
                    </tr>
                    {isOpen && (
                      <tr>
                        <td colSpan={5} className="border-b border-line bg-paper/50 px-4 py-4">
                          <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1.1fr)_minmax(0,1fr)]">
                            <RuleFacts test={t} name={name} brief />
                            <div className="min-w-0 space-y-4">
                              <Evidence runId={runId} refs={t.evidence} subject="" strip={t.title} title="What the result rests on" />
                              <NoteBox
                                key={`${t.test_id}:${note ?? ""}`}
                                test={t}
                                note={note ?? null}
                                by={noteBy.get(t.test_id) ?? null}
                                name={name}
                                canAct={canAct}
                                busy={busy}
                                send={send}
                              />
                              {canAct && <RuleActions t={t} runId={runId} exceptions={exceptions} openInputs={openInputs} />}
                            </div>
                          </div>
                        </td>
                      </tr>
                    )}
                  </Fragment>
                );
              })}
            </Fragment>
          ))}
        </tbody>
      </table>
    </section>
  );
}

/** What was found, with the condition under it, and a small meter for a limit. */
function Found({ t, c }: { t: ComplianceTest; c: ComplianceReadout }) {
  const limit = t.kind === "limit" ? limitOf(t, c) : null;
  return (
    <div className="min-w-0">
      {t.actual ? (
        <span className={cn("num line-clamp-2 text-ink", t.kind === "manual_review" && "text-ink-2")} title={t.actual}>
          {cap(t.actual)}
        </span>
      ) : (
        <span className="text-ink-4">Not worked out</span>
      )}
      {t.condition && t.status === "conditional" && <div className="mt-0.5 text-[12px] font-medium text-amber-800">If {t.condition}</div>}
      {limit && limit.after !== null && <LimitBar l={limit} size="sm" className="mt-1.5" />}
    </div>
  );
}

function NoteBox({
  test,
  note,
  by,
  name,
  canAct,
  busy,
  send,
}: {
  test: ComplianceTest;
  note: string | null;
  by: { actor: string; at: string } | null;
  name: (id: string) => string;
  canAct: boolean;
  busy: boolean;
  send: (cmd: Record<string, unknown>, done?: string, after?: () => void) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(note ?? "");
  const n = text.trim().length;
  if (!note && !canAct) return null;
  return (
    <section>
      <div className="eyebrow mb-2 flex items-center justify-between">
        <span>Reviewer&apos;s note</span>
        {canAct && !editing && (
          <Button variant="ghost" size="sm" className="h-6 px-2 text-[11.5px]" onClick={() => setEditing(true)}>
            {note ? "Edit" : "Add a note"}
          </Button>
        )}
      </div>
      {!editing && note && (
        <div className="rounded-lg border border-line bg-surface px-3 py-2.5">
          <p className="text-[13px] leading-relaxed text-ink-2">{note}</p>
          {by && (
            <p className="mt-1 text-[11.5px] text-ink-4">
              {name(by.actor)} · {dateTime(by.at)}
            </p>
          )}
        </div>
      )}
      {!editing && !note && <p className="text-[12.5px] text-ink-4">No note. A note never changes the result; it travels with the rule into the working and the audit trail.</p>}
      {editing && (
        <div className="space-y-2 rounded-lg border border-navy-200 bg-navy-50/30 p-3">
          <Textarea
            value={text}
            onChange={(e) => setText(e.target.value.slice(0, 1000))}
            // the button that opened the editor is gone, so the field takes the focus, caret at the end
            autoFocus
            onFocus={(e) => e.currentTarget.setSelectionRange(e.currentTarget.value.length, e.currentTarget.value.length)}
            rows={3}
            placeholder={`For example: checked the ${test.title.toLowerCase()} against the latest figures on …`}
            className="resize-y bg-surface text-[13px] leading-relaxed"
            aria-label={`Note on ${test.title}`}
          />
          <div className="flex items-center justify-between gap-2">
            <span className="num text-[11px] text-ink-4">{n < 3 ? `at least 3 characters` : `${1000 - text.length} left`}</span>
            <span className="flex gap-2">
              <Button variant="ghost" size="sm" onClick={() => setEditing(false)}>
                Cancel
              </Button>
              <Button
                size="sm"
                disabled={n < 3 || busy || text.trim() === (note ?? "")}
                onClick={() => send({ kind: "g1.note", test_id: test.test_id, note: text.trim() }, "Note saved", () => setEditing(false))}
              >
                {busy ? <Spinner className="text-white" /> : null}
                Save note
              </Button>
            </span>
          </div>
        </div>
      )}
    </section>
  );
}

/** Where a rule is settled: decisions and deviations are made on the findings screen, inputs in the inputs sheet. */
function RuleActions({
  t,
  runId,
  exceptions,
  openInputs,
}: {
  t: ComplianceTest;
  runId: string;
  exceptions: ExceptionRecord[];
  openInputs?: () => void;
}) {
  const mine = exceptions.filter((e) => e.category === "policy" && e.subject === t.test_id);
  const finding = mine.find((e) => e.status === "open" || e.status === "reopened") ?? mine[0];
  const href = runHref(runId, `/findings${finding ? `?id=${encodeURIComponent(finding.exception_id)}` : ""}`);
  const waitsForInput = /not entered|application amount/i.test(`${t.note ?? ""} ${t.readings.map((r) => r.note ?? "").join(" ")}`);
  const actions: ReactNode[] = [];
  if (t.computed === "manual_review")
    actions.push(
      <Button key="decide" size="sm" variant={t.decision ? "outline" : "default"} asChild>
        <Link href={href}>
          {t.decision ? "Change the decision" : "Decide in Findings"} <ArrowRight />
        </Link>
      </Button>,
    );
  if (t.status === "breached")
    actions.push(
      <Button key="deviation" size="sm" variant="outline" asChild>
        <Link href={href}>
          Accept as a deviation in Findings <ArrowRight />
        </Link>
      </Button>,
    );
  if (waitsForInput && openInputs)
    actions.push(
      <Button key="inputs" size="sm" variant="outline" onClick={openInputs}>
        <SlidersHorizontal /> Reviewer inputs
      </Button>,
    );
  if (!actions.length) return null;
  return <div className="flex flex-wrap gap-2">{actions}</div>;
}

// ------------------------------------------------------------------------------------------------ subscription

interface Rung {
  key: string;
  test: ComplianceTest;
  label: string;
  metricId: string;
  metric: Metric | null;
  value: number | null;
  why: string | null;
}

/** Each rule that depends on the QIB subscription, as the smallest subscription that keeps it met. */
function rungsOf(c: ComplianceReadout, f: Facts): Rung[] {
  const out: Rung[] = [];
  for (const t of c.tests) {
    const add = (metricId: string, label: string, reading?: Reading) => {
      const metric = f.metrics.get(metricId) ?? null;
      const why = metric?.note?.replace(/^not computed:\s*/i, "") ?? reading?.note ?? null;
      out.push({ key: `${t.test_id}:${metricId}`, test: t, label: cap(label), metricId, metric, value: num(metric), why });
    };
    if (t.kind === "holding_max_pct") add("allotment.threshold.holding", `holding ${t.threshold}`);
    else if (t.kind === "sast") {
      const readings = t.readings.length ? t.readings : [];
      if (readings.length)
        readings.forEach((r) => add(r.definition === "open_offer" ? "allotment.threshold.open_offer" : "allotment.threshold.sast_disclosure", r.label, r));
      else {
        add("allotment.threshold.sast_disclosure", "below the disclosure point");
        add("allotment.threshold.open_offer", "below the open-offer trigger");
      }
    } else if (t.kind === "allotment_max_amount") {
      if (t.readings.length) t.readings.forEach((r) => add(`allotment.threshold.allotment_cap#${r.definition}`, r.label, r));
      else add("allotment.threshold.allotment_cap#alone", "this allotment alone");
    }
  }
  return out;
}

function SubscriptionPanel({ c, f, onRule }: { c: ComplianceReadout; f: Facts; onRule: (id: string) => void }) {
  const inspector = useInspector();
  const [mode, setMode] = useState<"chart" | "table">("chart");
  const rungs = useMemo(() => rungsOf(c, f), [c, f]);
  if (!rungs.length) return null;

  const worked = rungs.filter((r) => r.value !== null).map((r) => r.value as number);
  const top = Math.max(250, ...f.scenarios.map((s) => s * 1.25), ...worked.map((v) => v * 1.5));
  const span = Math.log10(top);
  const at = (x: number) => (x <= 1 ? 0 : Math.min(100, (Math.log10(x) / span) * 100));
  const ticks = Array.from(new Set([1, 2, 5, 10, 25, 50, 100, 200, ...f.scenarios])).filter((x) => x <= top).sort((a, b) => a - b);
  const strictest = worked.length ? Math.max(...worked) : null;
  const byTest = Array.from(new Set(rungs.map((r) => r.test.test_id))).map((id) => rungs.filter((r) => r.test.test_id === id));
  const metAt = (r: Rung) => (r.value === null ? null : f.scenarios.filter((s) => s > (r.value as number)));

  return (
    <section className="panel mb-4 overflow-hidden">
      <header className="flex flex-wrap items-start justify-between gap-3 border-b border-line px-4 py-3">
        <div className="min-w-0">
          <h2 className="text-[13.5px] font-semibold text-ink">When the size rules hold</h2>
          <p className="mt-0.5 max-w-3xl text-[12.5px] text-ink-3">
            QIB bids cannot be withdrawn, so the bank&apos;s allotment shrinks as the QIB portion is oversubscribed. Each bar shows where a
            rule starts to hold. Allotment is taken as proportionate, as in the bank&apos;s working.
          </p>
        </div>
        <Segmented label="Show as" value={mode} onChange={setMode} options={[["chart", "Chart"], ["table", "Table"]]} />
      </header>

      {mode === "chart" ? (
        <div className="px-4 pb-4 pt-3">
          <div className="mb-3 flex flex-wrap items-center gap-x-4 gap-y-1.5 text-[11.5px] text-ink-3">
            <Swatch className="bg-green-100 ring-green-300">Rule holds</Swatch>
            <Swatch className="hatch-red bg-red-100 ring-red-200">Rule does not hold</Swatch>
            {f.feasible !== null && <Swatch className="hatch-ink bg-paper ring-line-2">Not reachable: the bank&apos;s own bid makes it at least {times(f.feasible)}</Swatch>}
            {strictest !== null && (
              <span className="inline-flex items-center gap-1.5">
                <span className="h-3 border-l-2 border-dashed border-navy-700" /> Every worked-out rule holds above {times(atLeast(strictest))}
              </span>
            )}
            {f.scenarios.length > 0 && (
              <span className="inline-flex items-center gap-1.5">
                <span className="size-0 border-x-[4px] border-b-[6px] border-x-transparent border-b-navy-700" /> Subscription levels in the bank&apos;s working
              </span>
            )}
          </div>

          <div className="grid grid-cols-[minmax(160px,260px)_minmax(0,1fr)_112px] gap-x-3">
            {byTest.map((group) => {
              const t = group[0].test;
              const st = COMPLIANCE[t.status] ?? { label: t.status, tone: "neutral" as const };
              return (
                <Fragment key={t.test_id}>
                  <div className="col-span-3 mt-2 flex items-center gap-2 border-b border-line pb-1 first:mt-0">
                    <button type="button" onClick={() => onRule(t.test_id)} className="text-[12.5px] font-semibold text-ink hover:underline">
                      {t.title}
                    </button>
                    <Pill tone={st.tone} dot={false} className="h-[19px] px-1.5 text-[10.5px]">
                      {st.label}
                    </Pill>
                    {t.sensitive && <span className="text-[11px] text-amber-700">depends on the reading</span>}
                  </div>
                  {group.map((r) => (
                    <Fragment key={r.key}>
                      <div className="flex min-h-9 items-center py-1 pl-3 text-[12.5px] leading-snug text-ink-2">{r.label}</div>
                      <div className="relative min-h-9">
                        {r.value === null ? (
                          // no figure: an empty track with a dashed outline, as for an unknown exposure in the limits panel
                          <div className="absolute inset-x-0 top-1/2 h-3.5 -translate-y-1/2 rounded-[4px] outline-1 -outline-offset-1 outline-dashed outline-line-2" />
                        ) : (
                          <div className="absolute inset-x-0 top-1/2 h-3.5 -translate-y-1/2 overflow-hidden rounded-[4px] ring-1 ring-inset ring-line">
                            <div className="hatch-red absolute inset-y-0 left-0 bg-red-100" style={{ width: `${at(r.value)}%` }} />
                            <div className="absolute inset-y-0 right-0 bg-green-100" style={{ left: `${at(r.value)}%` }} />
                            {f.feasible !== null && <div className="hatch-ink absolute inset-y-0 left-0 bg-paper/70" style={{ width: `${at(f.feasible)}%` }} />}
                          </div>
                        )}
                        {strictest !== null && (
                          <div className="pointer-events-none absolute inset-y-0 border-l-2 border-dashed border-navy-700/70" style={{ left: `${at(strictest)}%` }} />
                        )}
                        {r.value !== null && r.value > 0 && (
                          <Tooltip>
                            <TooltipTrigger asChild>
                              <button
                                type="button"
                                onClick={() => inspector.open(`metric:${r.metricId}`)}
                                aria-label={`${r.label}: holds above ${exact(r.value)} times. Open the calculation`}
                                className="absolute top-1/2 z-[1] h-6 w-3 -translate-x-1/2 -translate-y-1/2 rounded-[3px] bg-ink ring-2 ring-surface transition-transform hover:scale-110 focus-visible:outline-2 focus-visible:outline-navy-700"
                                style={{ left: `${at(r.value)}%` }}
                              />
                            </TooltipTrigger>
                            <TooltipContent className="max-w-80">
                              <div className="font-medium">Holds above {exact(r.value)}× (at least {times(atLeast(r.value))})</div>
                              {r.metric?.note && <div className="mt-0.5 opacity-80">{cap(r.metric.note.split(";")[0])}.</div>}
                              <div className="mt-1 opacity-70">Click to open the calculation.</div>
                            </TooltipContent>
                          </Tooltip>
                        )}
                      </div>
                      <div className="flex min-h-9 items-center justify-end py-1 text-right text-[12px]">
                        {r.value === null ? (
                          <span className="text-ink-4" title={r.why ?? undefined}>
                            Not worked out
                          </span>
                        ) : r.value === 0 ? (
                          <span className="font-medium text-green-700">Holds at any level</span>
                        ) : (
                          <span className="num font-semibold text-ink">from {times(atLeast(r.value))}</span>
                        )}
                      </div>
                      {r.value === null && r.why && <div className="col-span-3 -mt-1 mb-1 pl-3 text-[11.5px] text-ink-4">{cap(r.why)}</div>}
                    </Fragment>
                  ))}
                </Fragment>
              );
            })}
            {/* the axis: QIB subscription, log scale */}
            <div className="col-span-3 grid grid-cols-subgrid">
              <div className="pt-2 text-right text-[11px] text-ink-4">QIB subscription, times (log scale)</div>
              <div className="relative h-9 border-t border-line-2">
                {ticks.map((x) => {
                  const scenario = f.scenarios.includes(x);
                  return (
                    <div key={x} className="absolute top-0 -translate-x-1/2 text-center" style={{ left: `${at(x)}%` }}>
                      {scenario ? (
                        <span className="mx-auto block size-0 border-x-[4px] border-b-[6px] border-x-transparent border-b-navy-700" />
                      ) : (
                        <span className="mx-auto block h-1.5 w-px bg-line-2" />
                      )}
                      <span className={cn("num mt-0.5 block text-[10.5px]", scenario ? "font-semibold text-navy-800" : "text-ink-4")}>{x}×</span>
                    </div>
                  );
                })}
              </div>
              <div />
            </div>
          </div>
        </div>
      ) : (
        <table className="w-full text-[13px]">
          <thead>
            <tr className="whitespace-nowrap border-b border-line bg-surface-2 text-left text-[11px] font-semibold uppercase tracking-[0.05em] text-ink-3">
              <th className="px-4 py-2">Rule</th>
              <th className="px-3 py-2">Reading</th>
              <th className="px-3 py-2 text-right">Holds from</th>
              <th className="px-3 py-2 text-right">Exactly above</th>
              <th className="px-4 py-2">At the levels in the bank&apos;s working</th>
            </tr>
          </thead>
          <tbody>
            {rungs.map((r) => {
              const ok = metAt(r);
              return (
                <tr key={r.key} className="border-b border-line last:border-0">
                  <td className="px-4 py-2 font-medium text-ink">{r.test.title}</td>
                  <td className="px-3 py-2 text-ink-2">{r.label}</td>
                  <td className="num px-3 py-2 text-right">{r.value === null ? "—" : r.value === 0 ? "any level" : times(atLeast(r.value))}</td>
                  <td className="num px-3 py-2 text-right text-ink-3">{r.value === null || r.value === 0 ? "—" : `${exact(r.value)}×`}</td>
                  <td className="px-4 py-2 text-ink-2">
                    {ok === null
                      ? <span className="text-ink-4">{r.why ? cap(r.why) : "Not worked out"}</span>
                      : !f.scenarios.length
                        ? "—"
                        : ok.length === f.scenarios.length
                          ? `Holds at all ${f.scenarios.length}`
                          : ok.length === 0
                            ? "Holds at none"
                            : `Holds from ${ok[0]}× (${ok.length} of ${f.scenarios.length})`}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </section>
  );
}

function Swatch({ className, children }: { className: string; children: ReactNode }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <span className={cn("h-3 w-5 rounded-[3px] ring-1 ring-inset", className)} />
      {children}
    </span>
  );
}

// ------------------------------------------------------------------------------------------------ limits

/** The two series of the limit bars: validated as a pair for colour-vision deficiency (ΔE 13.7) on white. */
const EXISTING = "#3d6db5";
const THIS_APP = "#159a98";

interface LimitView {
  test: ComplianceTest;
  id: string;
  kind: string;
  limit: number | null;
  before: number | null;
  after: number | null;
  used: number | null;
  headroom: number | null;
  largest: number | null;
  face: boolean;
  appOnly: number | null;
}

function limitOf(t: ComplianceTest, c: ComplianceReadout): LimitView | null {
  const id = t.evidence.map((e) => e.match(/^limits\.(.+)\.limit$/)?.[1]).find(Boolean) ?? t.test_id.split(":")[1];
  if (!id) return null;
  const get = (suffix: string) => num(c.metrics.find((m) => m.metric_id === `limits.${id}.${suffix}`));
  const kind = id.startsWith("L-REG") ? "Regulatory" : id.startsWith("L-INT") ? "Internal" : id.startsWith("L-CR") ? "Credit exposure" : "Limit";
  const appOnly = toNumber(t.readings.find((r) => r.definition === "application_only")?.value);
  return {
    test: t,
    id,
    kind,
    limit: get("limit"),
    before: get("before"),
    after: get("after"),
    used: get("utilisation_after"),
    headroom: get("headroom_after"),
    largest: get("max_application_shares"),
    face: /face value/i.test(t.threshold),
    appOnly,
  };
}

function LimitBar({ l, size = "md", className }: { l: LimitView; size?: "sm" | "md"; className?: string }) {
  const limit = l.limit ?? 0;
  const share = (x: number | null) => (limit > 0 && x !== null ? Math.max(0, Math.min(100, (x / limit) * 100)) : 0);
  const known = l.after !== null && l.before !== null;
  const before = known ? share(l.before) : 0;
  const added = known ? Math.max(0, share(l.after) - before) : share(l.appOnly);
  const over = known && limit > 0 && (l.after as number) > limit;
  return (
    <div
      className={cn(
        "relative flex w-full overflow-hidden rounded-[4px] bg-paper ring-1 ring-inset",
        known ? "ring-line" : "ring-0 outline-1 -outline-offset-1 outline-dashed outline-line-2",
        size === "sm" ? "h-1.5" : "h-4",
        className,
      )}
      role="img"
      aria-label={
        known
          ? `${l.test.title}: ${pct(l.used)} of the limit used after this application`
          : `${l.test.title}: the existing exposure is not known; this application alone is ${pct(share(l.appOnly))} of the limit`
      }
    >
      {before > 0 && <span className="h-full" style={{ width: `${before}%`, background: EXISTING }} />}
      {added > 0 && <span className={cn("h-full", before > 0 && "border-l-2 border-surface")} style={{ width: `${added}%`, background: THIS_APP }} />}
      {over && <span className="absolute inset-y-0 right-0 w-1 bg-red-700" />}
    </div>
  );
}

function LimitsPanel({ c, f, onRule }: { c: ComplianceReadout; f: Facts; onRule: (id: string) => void }) {
  const [mode, setMode] = useState<"bars" | "table">("bars");
  const name = useNames();
  const limits = useMemo(
    () =>
      c.tests
        .filter((t) => t.kind === "limit")
        .map((t) => limitOf(t, c))
        .filter((l): l is LimitView => !!l)
        .sort((a, b) => (b.used ?? -1) - (a.used ?? -1)),
    [c],
  );
  if (!limits.length) return null;
  const amount = (x: number | null, l: LimitView) => (x === null ? "—" : `${money(x)}${l.face ? " face value" : ""}`);
  const plainAmount = (x: number | null) => (x === null ? "—" : money(x)); // the table says "face value" once, by the type
  const app = f.appAmount;

  return (
    <section className="panel mb-4 overflow-hidden">
      <header className="flex flex-wrap items-start justify-between gap-3 border-b border-line px-4 py-3">
        <div className="min-w-0">
          <h2 className="text-[13.5px] font-semibold text-ink">Bank limits after this application</h2>
          <p className="mt-0.5 max-w-3xl text-[12.5px] text-ink-3">
            Exposure counts the whole application{app !== null && <> ({money(app)})</>}, because a QIB bid cannot be withdrawn once
            placed. Closest to its limit first.
          </p>
        </div>
        <Segmented label="Show as" value={mode} onChange={setMode} options={[["bars", "Bars"], ["table", "Table"]]} />
      </header>
      {mode === "bars" ? (
        <div className="px-4 pb-3 pt-3">
          <div className="mb-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-[11.5px] text-ink-3">
            <span className="inline-flex items-center gap-1.5">
              <span className="h-3 w-5 rounded-[3px]" style={{ background: EXISTING }} /> Existing exposure
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="h-3 w-5 rounded-[3px]" style={{ background: THIS_APP }} /> This application
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="h-3 w-5 rounded-[3px] bg-paper ring-1 ring-inset ring-line" /> Room left under the limit
            </span>
          </div>
          <ul className="divide-y divide-line">
            {limits.map((l) => {
              const st = COMPLIANCE[l.test.status] ?? { label: l.test.status, tone: "neutral" as const };
              return (
                <li key={l.id} className="grid grid-cols-[minmax(180px,300px)_minmax(0,1fr)_150px] items-center gap-x-4 py-2.5">
                  <div className="min-w-0">
                    <button type="button" onClick={() => onRule(l.test.test_id)} className="block truncate text-left text-[13px] font-medium text-ink hover:underline">
                      {l.test.title}
                    </button>
                    <span className="mt-0.5 flex items-center gap-1.5 text-[11.5px] text-ink-4">
                      {l.kind === "Regulatory" ? <Landmark className="size-3" /> : l.kind === "Credit exposure" ? <Users className="size-3" /> : <Scale className="size-3" />}
                      {l.kind} · limit {amount(l.limit, l)}
                    </span>
                  </div>
                  <Tooltip>
                    <TooltipTrigger asChild>
                      <div className="cursor-default py-1">
                        <LimitBar l={l} />
                        <div className="mt-1 text-[11.5px] text-ink-3">
                          {l.after !== null ? (
                            <>
                              {l.before === 0 ? (l.face ? "No existing holding" : "No existing exposure") : `${amount(l.before, l)} existing`}
                              {" + "}
                              {amount(l.before !== null ? l.after - l.before : null, l)} this application
                            </>
                          ) : (
                            <>Existing exposure not in the inputs; this application alone is {amount(l.appOnly, l)}</>
                          )}
                        </div>
                      </div>
                    </TooltipTrigger>
                    <TooltipContent className="max-w-80">
                      <div>Limit: {amount(l.limit, l)}</div>
                      {l.after !== null ? (
                        <>
                          <div>Before: {amount(l.before, l)}</div>
                          <div>After: {amount(l.after, l)}</div>
                          {l.largest !== null && <div>Largest application this limit allows: {indian(l.largest)} shares</div>}
                        </>
                      ) : (
                        <div>{cap(l.test.note?.split(";")[0] ?? "Not worked out")}</div>
                      )}
                    </TooltipContent>
                  </Tooltip>
                  <div className="text-right">
                    {l.used !== null ? (
                      <>
                        <div className="num text-[15px] font-semibold leading-tight text-ink">{pct(l.used)}</div>
                        <div className="text-[11.5px] text-ink-3">used · {money(l.headroom)} left</div>
                      </>
                    ) : (
                      <>
                        <Pill tone={st.tone} dot={false} className="h-[19px] px-1.5 text-[10.5px]">
                          {st.label}
                        </Pill>
                        <div className="mt-0.5 text-[11.5px] text-ink-3">
                          {l.test.decision ? <>decided by {name(l.test.decision.decided_by)}</> : "needs the credit team's figure"}
                        </div>
                      </>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[860px] text-[13px]">
            <thead>
              <tr className="whitespace-nowrap border-b border-line bg-surface-2 text-left text-[11px] font-semibold uppercase tracking-[0.05em] text-ink-3">
                <th className="px-4 py-2">Limit</th>
                <th className="px-3 py-2">Type</th>
                <th className="px-3 py-2 text-right">Limit amount</th>
                <th className="px-3 py-2 text-right">Before</th>
                <th className="px-3 py-2 text-right">After</th>
                <th className="px-3 py-2 text-right">Used after</th>
                <th className="px-3 py-2 text-right">Room left</th>
                <th className="px-4 py-2 text-right">Largest application</th>
              </tr>
            </thead>
            <tbody>
              {limits.map((l) => (
                <tr key={l.id} className="border-b border-line last:border-0">
                  <td className="px-4 py-2 font-medium text-ink">{l.test.title}</td>
                  <td className="px-3 py-2 text-ink-2">
                    {l.kind}
                    {l.face && <div className="text-[11.5px] text-ink-4">in face value</div>}
                  </td>
                  <td className="num whitespace-nowrap px-3 py-2 text-right">{plainAmount(l.limit)}</td>
                  <td className="num whitespace-nowrap px-3 py-2 text-right">
                    {l.before === null && l.appOnly !== null ? <span className="font-sans text-[12px] text-ink-4">Not in the inputs</span> : plainAmount(l.before)}
                  </td>
                  <td className="num whitespace-nowrap px-3 py-2 text-right">{plainAmount(l.after)}</td>
                  <td className="num px-3 py-2 text-right font-medium">{l.used === null ? "—" : pct(l.used)}</td>
                  <td className="num whitespace-nowrap px-3 py-2 text-right">{plainAmount(l.headroom)}</td>
                  <td className="num px-4 py-2 text-right">{l.largest === null ? "—" : `${indian(l.largest)} sh`}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

// ------------------------------------------------------------------------------------------------ scenarios

function ScenariosPanel({ c, f }: { c: ComplianceReadout; f: Facts }) {
  const [basis, setBasis] = useState<"standard" | "template">("template");
  const all = useMemo(() => rungsOf(c, f), [c, f]);
  const rungs = all.filter((r) => r.value !== null);
  const unknown = all.length - rungs.length;
  if (!f.scenarios.length) return null;
  const tag = (s: number) => `${String(s)}x`;
  const value = (id: string) => f.m(id);
  const show = (m: Metric | null, render: (v: string) => string) => (m && m.value !== null ? render(m.value) : "—");
  // the bank's working takes the amount as entered (a metric only when shares were entered instead)
  const entered = toNumber(c.reviewer.application_amount);
  const wholeAmount =
    basis === "template" && !value("allotment.application_amount#template")
      ? entered !== null ? money(entered) : "—"
      : show(value(`allotment.application_amount#${basis}`), (v) => money(v));
  // "holds above X×": allotted in full is a 1× subscription, so a rule holds there only when X is below 1
  const holdsAt = (s: number) => rungs.filter((r) => s > (r.value as number)).length;

  const rows: { label: string; whole: string; cells: string[]; help?: string }[] = [
    {
      label: "Expected allotment",
      whole: wholeAmount,
      cells: f.scenarios.map((s) => show(value(`allotment.amount@${tag(s)}#${basis}`), (v) => money(v))),
    },
    {
      label: "Shares, in whole lots",
      whole: show(value(`allotment.application_shares#standard`), (v) => indian(v)),
      cells: f.scenarios.map((s) =>
        show(value(basis === "template" ? `allotment.shares_whole_lots@${tag(s)}#template` : `allotment.shares@${tag(s)}#standard`), (v) => indian(v)),
      ),
    },
    {
      label: "Share of post-issue capital",
      whole: show(value(`allotment.application_pct_post#${basis}`), (v) => pct(v)),
      cells: f.scenarios.map((s) => show(value(`allotment.pct_post@${tag(s)}#${basis}`), (v) => pct(v, 3))),
    },
    {
      label: basis === "template" ? "Face value (₹ lakh, as the working shows it)" : "Face value",
      whole: "—",
      cells: f.scenarios.map((s) =>
        basis === "template"
          ? show(value(`allotment.face_value_lakh@${tag(s)}#template`), (v) => indian(v, 2))
          : show(value(`allotment.face_value@${tag(s)}#standard`), (v) => money(v)),
      ),
    },
  ];

  return (
    <section className="panel mb-4 overflow-hidden">
      <header className="flex flex-wrap items-start justify-between gap-3 border-b border-line px-4 py-3">
        <div className="min-w-0">
          <h2 className="text-[13.5px] font-semibold text-ink">Expected allotment at each subscription level</h2>
          <p className="mt-0.5 max-w-3xl text-[12.5px] text-ink-3">
            {BASIS[basis]?.help ?? ""} The size rules above are tested on these expected allotments, not on the bid.
          </p>
        </div>
        <Segmented
          label="Basis"
          value={basis}
          onChange={setBasis}
          options={[
            ["template", BASIS.template?.label ?? "Bank's working"],
            ["standard", "Whole lots"],
          ]}
        />
      </header>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[860px] text-[13px]">
          <thead>
            <tr className="border-b border-line bg-surface-2 text-[11px] font-semibold uppercase tracking-[0.05em] text-ink-3">
              <th className="px-4 py-2 text-left">QIB subscription</th>
              <th className="px-3 py-2 text-right">
                <Tooltip>
                  <TooltipTrigger asChild>
                    <span className="cursor-help border-b border-dotted border-ink-4">If allotted in full</span>
                  </TooltipTrigger>
                  <TooltipContent className="max-w-72">
                    The whole application. It cannot happen: the bank&apos;s own bid already subscribes the QIB portion
                    {f.feasible !== null ? ` ${times(f.feasible)}` : " more than once"}.
                  </TooltipContent>
                </Tooltip>
              </th>
              {f.scenarios.map((s) => (
                <th key={s} className="px-3 py-2 text-right">
                  {indian(s)}×
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.label} className="border-b border-line">
                <td className="px-4 py-2 text-ink-2">{r.label}</td>
                <td className="num px-3 py-2 text-right text-ink-3">{r.whole}</td>
                {r.cells.map((v, i) => (
                  <td key={f.scenarios[i]} className="num px-3 py-2 text-right text-ink">
                    {v}
                  </td>
                ))}
              </tr>
            ))}
            {rungs.length > 0 && (
              <tr>
                <td className="px-4 py-2 font-medium text-ink">
                  Size rules that hold
                  {unknown > 0 && (
                    <div className="text-[11.5px] font-normal text-ink-4">
                      of those worked out; {unknown} more {unknown === 1 ? "is" : "are"} not worked out
                    </div>
                  )}
                </td>
                <td className={cn("num px-3 py-2 text-right font-medium", holdsAt(1) === rungs.length ? "text-green-700" : "text-red-700")}>
                  {holdsAt(1)} of {rungs.length}
                </td>
                {f.scenarios.map((s) => {
                  const held = holdsAt(s);
                  return (
                    <td key={s} className={cn("num px-3 py-2 text-right font-medium", held === rungs.length ? "text-green-700" : "text-red-700")}>
                      {held} of {rungs.length}
                    </td>
                  );
                })}
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </section>
  );
}
