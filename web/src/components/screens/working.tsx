"use client";

import { cn } from "cn";
import { Calculator, ChevronDown, ChevronRight, FileSearch, Lock, Scale, Users } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Fragment, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { useInspector } from "@/components/inspector";
import { EmptyState, ErrorPanel, Loading, PageHeader, Pill, SourceTag, TONE } from "@/components/kit";
import { EmptyRow, SearchBox, Segmented, SectionRow, Th, Toolbar } from "@/components/table-kit";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { day, factValue, indian, metricValue, pct, plural, toNumber } from "@/lib/format";
import { useRunStatus, useWorking } from "@/lib/hooks";
import {
  ANCHOR_CATEGORY,
  BASIS,
  DOC_SHORT,
  FACT_STATUS,
  METHOD,
  METRIC_GROUP,
  ORIGIN,
  SEVERITY,
  docLabel,
  metricGroup,
  stageIndex,
  type Tone,
} from "@/lib/labels";
import type { AnchorInvestor, Check, Fact, Metric, Working } from "@/lib/types";
import { runHref, useRunId } from "@/lib/use-run-id";

type Tab = "facts" | "calculations" | "checks" | "anchor";
const TABS: Tab[] = ["facts", "calculations", "checks", "anchor"];
const FACT_GROUPS = ["Issue terms", "Category split", "Anchor allocation", "Exchange rules", "Offer document", "Credit rating", "Other"];
const ATTENTION = new Set(["conflict", "missing", "placeholder"]);
const METRIC_ORDER = [...METRIC_GROUP.map(([, g]) => g), "Other"];

export function WorkingScreen() {
  const runId = useRunId();
  const status = useRunStatus(runId);
  const s = status.data;
  const ready = !!s && (s.status === "approved" || stageIndex(s.stage) >= 3);
  const working = useWorking(runId, ready);
  const w = working.data;

  const params = useSearchParams();
  const router = useRouter();
  const path = usePathname();
  const asked = params.get("tab") as Tab | null;
  const tab: Tab = asked && TABS.includes(asked) ? asked : "facts";
  const go = (next: Tab, extra: Record<string, string> = {}) => {
    const q = new URLSearchParams({ tab: next, ...extra });
    router.replace(`${path}?${q.toString()}`, { scroll: false });
  };

  // ?open=<ref> opens that figure in the inspector once the working is here (links from the note and the findings)
  const inspector = useInspector();
  const opened = useRef<string | null>(null);
  const openRef = params.get("open");
  useEffect(() => {
    if (w && openRef && opened.current !== openRef) {
      opened.current = openRef;
      inspector.open(openRef);
    }
  }, [w, openRef, inspector]);

  if (!s) return <Loading label="Loading the run" />;
  if (!ready)
    return (
      <>
        <PageHeader eyebrow="The working" title="Working" />
        <EmptyState icon={<Lock className="size-5" />} title="Nothing has been read yet">
          The working fills in once a reviewer has confirmed the documents and the policy at gate G0 and the engine has
          read every field.
        </EmptyState>
      </>
    );

  return (
    <>
      <PageHeader
        eyebrow="The working"
        title="Working"
        description="Every figure behind the note: what was read from which page, how each calculation was done, and the checks that tie the figures together. Open any line to see its source page or its formula."
        actions={
          w && (
            <>
              <Pill tone="neutral" dot={false} title={w.as_of_basis}>
                Figures as of {day(w.as_of)}
              </Pill>
              <Button variant="outline" asChild>
                <Link href={runHref(runId, "/note")}>Open the IC note</Link>
              </Button>
            </>
          )
        }
      />
      {working.error ? <ErrorPanel error={working.error} /> : null}
      {!w && !working.error && <Loading label="Loading the working" />}
      {w && <Body w={w} tab={tab} go={go} />}
    </>
  );
}

function Body({ w, tab, go }: { w: Working; tab: Tab; go: (t: Tab, extra?: Record<string, string>) => void }) {
  const facts = w.facts;
  const read = facts.filter((f) => f.usable).length;
  const agreed = facts.filter((f) => f.status === "agreed" || f.status === "resolved").length;
  const attention = facts.filter((f) => ATTENTION.has(f.status)).length;
  const ok = w.metrics.filter((m) => m.status === "ok").length;
  const waiting = w.metrics.filter((m) => m.status === "not_computed").length;
  const passed = w.checks.filter((c) => c.passed === true).length;
  const failed = w.checks.filter((c) => c.passed === false).length;
  const investors = w.anchor?.investors.length ?? 0;

  const tiles: { key: Tab; label: string; icon: ReactNode; value: ReactNode; sub: ReactNode; tone?: Tone }[] = [
    {
      key: "facts",
      label: "Fields read",
      icon: <FileSearch className="size-4" />,
      value: (
        <>
          {indian(read)} <span className="text-[13px] font-normal text-ink-4">of {indian(facts.length)}</span>
        </>
      ),
      sub: attention ? <span className="text-red-700">{plural(attention, "field")} {attention === 1 ? "needs" : "need"} attention</span> : `${indian(agreed)} confirmed by two or more documents`,
    },
    {
      key: "calculations",
      label: "Calculations",
      icon: <Calculator className="size-4" />,
      value: (
        <>
          {indian(ok)} <span className="text-[13px] font-normal text-ink-4">of {indian(w.metrics.length)}</span>
        </>
      ),
      sub: waiting ? `${indian(waiting)} wait for an input` : "Every calculation worked out",
    },
    {
      key: "checks",
      label: "Checks",
      icon: <Scale className="size-4" />,
      value: (
        <>
          {indian(passed)} <span className="text-[13px] font-normal text-ink-4">of {indian(w.checks.length)} pass</span>
        </>
      ),
      sub: failed ? <span className="text-red-700">{plural(failed, "check")} fail</span> : "No check fails",
    },
    {
      key: "anchor",
      label: "Anchor book",
      icon: <Users className="size-4" />,
      value: w.anchor ? (
        <>
          {indian(investors)} <span className="text-[13px] font-normal text-ink-4">investors</span>
        </>
      ) : (
        <span className="text-ink-4">None</span>
      ),
      sub: w.anchor ? `${indian(w.anchor.total_shares)} shares allocated` : "No anchor allocation letter",
    },
  ];

  return (
    <>
      <div className="mb-4 grid grid-cols-2 gap-2.5 lg:grid-cols-4" role="tablist" aria-label="Parts of the working">
        {tiles.map((t) => (
          <button
            key={t.key}
            role="tab"
            aria-selected={tab === t.key}
            onClick={() => go(t.key)}
            className={cn(
              "panel px-4 py-3 text-left transition-shadow hover:shadow-raised",
              tab === t.key ? "ring-2 ring-navy-700" : "",
            )}
          >
            <span className="flex items-center justify-between">
              <span className="eyebrow">{t.label}</span>
              <span className={tab === t.key ? "text-navy-700" : "text-ink-4"}>{t.icon}</span>
            </span>
            <span className="num mt-1.5 block text-[20px] font-semibold leading-none text-ink">{t.value}</span>
            <span className="mt-1.5 block text-[12px] text-ink-3">{t.sub}</span>
          </button>
        ))}
      </div>

      {tab === "facts" && <FactsTab facts={facts} />}
      {tab === "calculations" && <CalculationsTab metrics={w.metrics} />}
      {tab === "checks" && <ChecksTab checks={w.checks} />}
      {tab === "anchor" && <AnchorTab w={w} />}
      {w.notes.length > 0 && tab === "calculations" && (
        <div className="mt-4 rounded-lg border border-line bg-surface-2 px-4 py-3 text-[12.5px] text-ink-3">
          <div className="eyebrow mb-1">Notes on the calculations</div>
          <ul className="list-disc space-y-0.5 pl-4">
            {w.notes.map((n) => (
              <li key={n}>{n}</li>
            ))}
          </ul>
        </div>
      )}
    </>
  );
}

// ------------------------------------------------------------------------------------------------ shared pieces

function Rail({
  items,
  value,
  onChange,
}: {
  items: { key: string; label: string; count: number; alert?: number }[];
  value: string;
  onChange: (key: string) => void;
}) {
  return (
    <nav className="panel self-start p-1.5 lg:sticky lg:top-[68px]">
      {items.map((it) => (
        <button
          key={it.key}
          onClick={() => onChange(it.key)}
          aria-current={value === it.key ? "true" : undefined}
          className={cn(
            "flex w-full items-center justify-between gap-2 rounded-md px-2.5 py-1.5 text-left text-[13px] transition-colors",
            value === it.key ? "bg-navy-50 font-medium text-navy-800" : "text-ink-2 hover:bg-surface-2",
          )}
        >
          <span className="truncate">{it.label}</span>
          <span className="flex shrink-0 items-center gap-1.5">
            {!!it.alert && <span className="size-1.5 rounded-full bg-red-600" aria-label={`${it.alert} need attention`} />}
            <span className="num text-[12px] text-ink-4">{it.count}</span>
          </span>
        </button>
      ))}
    </nav>
  );
}

// ------------------------------------------------------------------------------------------------ facts

type FactFilter = "all" | "attention" | "confirmed" | "single";

function FactsTab({ facts }: { facts: Fact[] }) {
  const inspector = useInspector();
  const [group, setGroup] = useState("all");
  const [show, setShow] = useState<FactFilter>("all");
  const [q, setQ] = useState("");

  const groups = useMemo(
    () =>
      FACT_GROUPS.map((g) => {
        const of = facts.filter((f) => f.group === g);
        return { key: g, label: g, count: of.length, alert: of.filter((f) => ATTENTION.has(f.status)).length };
      }).filter((g) => g.count > 0),
    [facts],
  );
  const inGroup = useMemo(() => (group === "all" ? facts : facts.filter((f) => f.group === group)), [facts, group]);
  const rows = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return inGroup
      .filter((f) =>
        show === "attention" ? ATTENTION.has(f.status) : show === "confirmed" ? f.status === "agreed" || f.status === "resolved" : show === "single" ? f.status === "single" : true,
      )
      .filter((f) => !needle || `${f.name} ${f.key} ${f.period ?? ""} ${f.row ?? ""} ${factValue(f.value, f.unit, f.type)}`.toLowerCase().includes(needle))
      .sort((a, b) => FACT_GROUPS.indexOf(a.group) - FACT_GROUPS.indexOf(b.group) || (a.section ?? "").localeCompare(b.section ?? ""));
  }, [inGroup, show, q]);

  const lines = useMemo(() => toLines(rows), [rows]);
  const n = (pred: (f: Fact) => boolean) => inGroup.filter(pred).length;
  const headOf = (f: Fact) => (group === "all" ? `${f.group}${f.section ? ` · ${f.section}` : ""}` : (f.section ?? ""));
  return (
    <div className="grid items-start gap-4 lg:grid-cols-[210px_minmax(0,1fr)]">
      <Rail
        items={[{ key: "all", label: "All fields", count: facts.length, alert: facts.filter((f) => ATTENTION.has(f.status)).length }, ...groups]}
        value={group}
        onChange={setGroup}
      />
      <section className="panel overflow-clip">
        <Toolbar>
          <SearchBox value={q} onChange={setQ} placeholder="Search a field, a value or a period" />
          <Segmented<FactFilter>
            value={show}
            onChange={setShow}
            options={[
              ["all", "All", inGroup.length],
              ["attention", "Needs attention", n((f) => ATTENTION.has(f.status))],
              ["confirmed", "Confirmed", n((f) => f.status === "agreed" || f.status === "resolved")],
              ["single", "One source", n((f) => f.status === "single")],
            ]}
          />
        </Toolbar>
        <table className="w-full table-fixed text-[13px]">
          <colgroup>
            <col className="w-[28%]" />
            <col className="w-[40%]" />
            <col className="w-[12%]" />
            <col className="w-[17%]" />
            <col className="w-[3%]" />
          </colgroup>
          <thead>
            <tr>
              <Th className="pl-4">Field</Th>
              <Th>Value</Th>
              <Th>Status</Th>
              <Th>Read from</Th>
              <Th />
            </tr>
          </thead>
          <tbody>
            {lines.length === 0 && <EmptyRow cols={5}>No field matches.</EmptyRow>}
            {lines.map((l, i) => {
              const f = l.facts[0];
              const head = headOf(f);
              const showHead = head && (i === 0 || headOf(lines[i - 1].facts[0]) !== head);
              const series = l.facts.length > 1;
              const worst = series ? [...l.facts].sort((a, b) => STATUS_RANK.indexOf(a.status) - STATUS_RANK.indexOf(b.status))[0] : f;
              const st = FACT_STATUS[worst.status] ?? { label: worst.status, tone: "neutral" as Tone, help: "" };
              const value = valueOf(f);
              return (
                <Fragment key={l.key}>
                  {showHead && <SectionRow cols={5}>{head}</SectionRow>}
                  <tr className="group cursor-pointer border-b border-line last:border-0 hover:bg-navy-50/40" onClick={() => inspector.open(f.key)}>
                    <td className="py-2 pl-4 pr-3 align-top">
                      <button className="block max-w-full text-left font-medium text-ink outline-none focus-visible:underline" onClick={(e) => (e.stopPropagation(), inspector.open(f.key))}>
                        {f.name}
                      </button>
                      <div className="mt-0.5 flex flex-wrap items-center gap-1">
                        {series ? (
                          <Chip>{l.facts.some((x) => x.period) ? plural(l.facts.length, "period") : plural(l.facts.length, "row")}</Chip>
                        ) : (
                          <>
                            {f.period && <Chip>{periodLabel(f.period)}</Chip>}
                            {f.row && <Chip>{f.row}</Chip>}
                          </>
                        )}
                        {f.critical && <Chip tone="navy">Critical field</Chip>}
                      </div>
                    </td>
                    <td className="px-3 py-2 align-top">
                      {series ? (
                        <div className="grid grid-cols-[repeat(auto-fill,minmax(84px,1fr))] gap-x-2.5 gap-y-1.5">
                          {l.facts.map((x) => (
                            <button
                              key={x.key}
                              onClick={(e) => (e.stopPropagation(), inspector.open(x.key))}
                              className="-mx-1 rounded px-1 py-0.5 text-left hover:bg-navy-100/70 focus-visible:outline-2 focus-visible:outline-navy-700"
                              title={`${x.name}, ${x.period ? periodLabel(x.period) : x.row}: open its source`}
                            >
                              <span className="block truncate text-[10.5px] text-ink-4">{x.period ? periodLabel(x.period) : x.row}</span>
                              <span className={cn("num block truncate", ATTENTION.has(x.status) ? "text-red-700" : "text-ink")}>{valueOf(x) ?? "—"}</span>
                            </button>
                          ))}
                        </div>
                      ) : value === null ? (
                        <span className="text-ink-4">—</span>
                      ) : (
                        <span className="num line-clamp-3 break-words text-ink" title={value.length > 80 ? value : undefined}>
                          {value}
                        </span>
                      )}
                      {!series && f.note && <div className="mt-0.5 line-clamp-2 text-[11.5px] text-ink-4">{f.note}</div>}
                    </td>
                    <td className="px-3 py-2 align-top">
                      <Tooltip>
                        <TooltipTrigger asChild>
                          <span>
                            <Pill tone={st.tone} dot={false} className="h-[20px] px-1.5 text-[11px]">
                              {st.label}
                            </Pill>
                          </span>
                        </TooltipTrigger>
                        <TooltipContent className="max-w-64">{series && l.facts.some((x) => x.status !== worst.status) ? `The least certain of ${l.facts.length} values. ${st.help}` : st.help}</TooltipContent>
                      </Tooltip>
                    </td>
                    <td className="px-3 py-2 align-top text-[12.5px] text-ink-2">
                      {f.source ? (
                        <>
                          <div className="truncate">
                            {DOC_SHORT[f.source.doc_type] ?? docLabel(f.source.doc_id)}
                            {(f.source.printed_page ?? f.source.page) && <span className="text-ink-4"> · p. {f.source.printed_page ?? f.source.page}</span>}
                            {!series && f.others.length > 0 && <span className="text-ink-4"> +{f.others.length}</span>}
                          </div>
                          <div className="truncate text-[11.5px] text-ink-4">
                            {METHOD[f.source.method] ?? f.source.method} · {pct(f.source.confidence * 100, 0)}
                          </div>
                        </>
                      ) : (
                        <span className="text-ink-4">Not found</span>
                      )}
                    </td>
                    <td className="py-2 pr-3 text-right align-top">
                      <ChevronRight className="ml-auto mt-0.5 size-4 text-ink-4 transition-transform group-hover:translate-x-0.5 group-hover:text-ink-2" />
                    </td>
                  </tr>
                </Fragment>
              );
            })}
          </tbody>
        </table>
      </section>
    </div>
  );
}

// One field over several periods (or the rows of one table) reads as one line, the way the bank's working lays it out.
interface FactLine {
  key: string;
  field: string;
  facts: Fact[];
}

// least certain first; a printed "NA" is certain, so it never stands for the line
const STATUS_RANK = ["conflict", "missing", "placeholder", "superseded", "single", "resolved", "agreed", "not_applicable"];

function toLines(rows: Fact[]): FactLine[] {
  const out: FactLine[] = [];
  for (const f of rows) {
    const last = out[out.length - 1];
    const spread = !!(f.period || f.row);
    if (spread && last && last.field === f.field_id && (last.facts[0].period || last.facts[0].row)) last.facts.push(f);
    else out.push({ key: f.key, field: f.field_id, facts: [f] });
  }
  for (const l of out) if (l.facts.length > 1) l.facts.sort((a, b) => periodRank(a.period) - periodRank(b.period));
  return out;
}

/** FY2024 < FY2025 < FY2026 < a part-year stub; rows of a table keep their order. */
function periodRank(period: string | null): number {
  const fy = period?.match(/^FY(\d{4})$/);
  return fy ? Number(fy[1]) : period ? 9000 : 9999;
}

/** "6M to 2026-09-30" reads "6M to Sep 2026"; "as at 2026-09-30" reads "At 30 Sep 2026". */
function periodLabel(period: string): string {
  const stub = period.match(/^(\d+M) to (\d{4})-(\d{2})-\d{2}$/);
  if (stub) return `${stub[1]} to ${day(`${stub[2]}-${stub[3]}-01`).split(" ").slice(1).join(" ")}`;
  const at = period.match(/^as at (\d{4}-\d{2}-\d{2})$/);
  if (at) return `At ${day(at[1])}`;
  return period.replace(/\d{4}-\d{2}-\d{2}/, (d) => day(d));
}

function valueOf(f: Fact): string | null {
  return f.value === null || f.value === undefined ? null : factValue(f.value, f.unit, f.type);
}

function Chip({ children, tone }: { children: ReactNode; tone?: Tone }) {
  return (
    <span className={cn("inline-flex h-[18px] items-center rounded px-1.5 text-[10.5px] font-medium ring-1 ring-inset", tone ? TONE[tone].pill : "bg-paper text-ink-3 ring-line")}>
      {children}
    </span>
  );
}

// ------------------------------------------------------------------------------------------------ calculations

type CalcFilter = "all" | "worked" | "waiting";

function CalculationsTab({ metrics }: { metrics: Metric[] }) {
  const inspector = useInspector();
  const [group, setGroup] = useState("all");
  const [show, setShow] = useState<CalcFilter>("all");
  const [q, setQ] = useState("");

  const groups = useMemo(
    () =>
      METRIC_ORDER.map((g) => {
          const of = metrics.filter((m) => metricGroup(m.metric_id) === g);
        return { key: g, label: g, count: of.length, alert: of.filter((m) => m.status === "invalid").length };
      }).filter((g) => g.count > 0),
    [metrics],
  );
  const inGroup = useMemo(() => (group === "all" ? metrics : metrics.filter((m) => metricGroup(m.metric_id) === group)), [metrics, group]);
  const rows = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return inGroup
      .filter((m) => (show === "worked" ? m.status === "ok" : show === "waiting" ? m.status !== "ok" : true))
      .filter((m) => !needle || `${m.name} ${m.metric_id} ${m.formula}`.toLowerCase().includes(needle))
      .sort((a, b) => METRIC_ORDER.indexOf(metricGroup(a.metric_id)) - METRIC_ORDER.indexOf(metricGroup(b.metric_id)));
  }, [inGroup, show, q]);

  const lines = useMemo(() => toMetricLines(rows), [rows]);
  const headOf = (m: Metric) => (group === "all" ? metricGroup(m.metric_id) : "");
  return (
    <div className="grid items-start gap-4 lg:grid-cols-[210px_minmax(0,1fr)]">
      <Rail items={[{ key: "all", label: "All calculations", count: metrics.length }, ...groups]} value={group} onChange={setGroup} />
      <section className="panel overflow-clip">
        <Toolbar>
          <SearchBox value={q} onChange={setQ} placeholder="Search a calculation or a formula" />
          <Segmented<CalcFilter>
            value={show}
            onChange={setShow}
            options={[
              ["all", "All", inGroup.length],
              ["worked", "Worked out", inGroup.filter((m) => m.status === "ok").length],
              ["waiting", "Not worked out", inGroup.filter((m) => m.status !== "ok").length],
            ]}
          />
        </Toolbar>
        <table className="w-full table-fixed text-[13px]">
          <colgroup>
            <col className="w-[30%]" />
            <col className="w-[32%]" />
            <col className="w-[12%]" />
            <col className="w-[23%]" />
            <col className="w-[3%]" />
          </colgroup>
          <thead>
            <tr>
              <Th className="pl-4">Calculation</Th>
              <Th>Value</Th>
              <Th>Basis</Th>
              <Th>Formula</Th>
              <Th />
            </tr>
          </thead>
          <tbody>
            {lines.length === 0 && <EmptyRow cols={5}>No calculation matches.</EmptyRow>}
            {lines.map((l, i) => {
              const m = l.metrics[0];
              const head = headOf(m);
              const showHead = head && (i === 0 || headOf(lines[i - 1].metrics[0]) !== head);
              const basis = BASIS[m.basis] ?? { label: m.basis, help: "" };
              const series = l.metrics.length > 1;
              const open = (id: string) => inspector.open(`metric:${id}`);
              return (
                <Fragment key={l.key}>
                  {showHead && <SectionRow cols={5}>{head}</SectionRow>}
                  <tr className="group cursor-pointer border-b border-line last:border-0 hover:bg-navy-50/40" onClick={() => open(m.metric_id)}>
                    <td className="py-2 pl-4 pr-3 align-top">
                      <span className="flex items-start gap-2">
                        <SourceTag tag="C" className="mt-px" />
                        <span className="min-w-0">
                          <button className="block max-w-full text-left font-medium text-ink outline-none focus-visible:underline" onClick={(e) => (e.stopPropagation(), open(m.metric_id))}>
                            {l.name}
                          </button>
                          <span className="mt-0.5 flex flex-wrap items-center gap-1">
                            {!series && suffixLabel(m) && !saysItself(m) && <Chip>{suffixLabel(m)}</Chip>}
                            {l.metrics.some((x) => x.parity_status === "mismatch") ? (
                              <Chip tone="red">Differs from the bank&apos;s working</Chip>
                            ) : l.metrics.some((x) => x.parity_status === "match") ? (
                              <Chip tone="green">Matches the bank&apos;s working</Chip>
                            ) : null}
                          </span>
                        </span>
                      </span>
                    </td>
                    <td className="px-3 py-2 align-top">
                      {series ? (
                        <div className="grid grid-cols-[repeat(auto-fill,minmax(96px,1fr))] gap-x-2.5 gap-y-1.5">
                          {l.metrics.map((x) => (
                            <button
                              key={x.metric_id}
                              onClick={(e) => (e.stopPropagation(), open(x.metric_id))}
                              className="-mx-1 rounded px-1 py-0.5 text-left hover:bg-navy-100/70 focus-visible:outline-2 focus-visible:outline-navy-700"
                              title={`${l.name}, ${suffixLabel(x)}: open the formula`}
                            >
                              <span className="block truncate text-[10.5px] text-ink-4">{suffixLabel(x)}</span>
                              <span className="num block truncate">
                                <MetricFigure m={x} />
                              </span>
                            </button>
                          ))}
                        </div>
                      ) : (
                        <span className="num">
                          <MetricFigure m={m} />
                        </span>
                      )}
                    </td>
                    <td className="px-3 py-2 align-top">
                      <Tooltip>
                        <TooltipTrigger asChild>
                          <span className="whitespace-nowrap text-[12px] text-ink-3 underline decoration-line-2 decoration-dotted underline-offset-2">{basis.label}</span>
                        </TooltipTrigger>
                        <TooltipContent className="max-w-64">{basis.help}</TooltipContent>
                      </Tooltip>
                    </td>
                    <td className="px-3 py-2 align-top">
                      <span className="line-clamp-2 font-mono text-[11.5px] leading-relaxed text-ink-3" title={m.formula}>
                        {m.formula}
                      </span>
                    </td>
                    <td className="py-2 pr-3 text-right align-top">
                      <ChevronRight className="ml-auto mt-0.5 size-4 text-ink-4 transition-transform group-hover:translate-x-0.5 group-hover:text-ink-2" />
                    </td>
                  </tr>
                </Fragment>
              );
            })}
          </tbody>
        </table>
      </section>
    </div>
  );
}

// One calculation at several price points, periods or investors ('issue.offer_shares@floor', '@cap') reads as one line.
interface MetricLine {
  key: string;
  name: string;
  metrics: Metric[];
}

const POINT: Record<string, string> = { floor: "At the floor", cap: "At the cap" };

function splitId(id: string): { base: string; suffix: string | null } {
  const [head, variant] = id.split("#", 2);
  const [base, suffix] = head.split("@", 2);
  return { base: variant ? `${base}#${variant}` : base, suffix: suffix ?? null };
}

function suffixLabel(m: Metric): string | null {
  const { suffix } = splitId(m.metric_id);
  if (!suffix) return m.period ? periodLabel(m.period) : null;
  if (POINT[suffix]) return POINT[suffix];
  if (m.period && suffix === m.period) return periodLabel(m.period);
  const words = suffix.replace(/_/g, " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** "Issue size at the floor" needs no "At the floor" chip. */
function saysItself(m: Metric): boolean {
  const { suffix } = splitId(m.metric_id);
  return !!suffix && m.name.toLowerCase().includes(suffix.replace(/_/g, " ").toLowerCase());
}

function toMetricLines(rows: Metric[]): MetricLine[] {
  const by = new Map<string, MetricLine>();
  for (const m of rows) {
    const { base, suffix } = splitId(m.metric_id);
    const key = suffix ? `${base}|${m.name}` : m.metric_id;
    const line = by.get(key);
    if (line) line.metrics.push(m);
    else by.set(key, { key, name: m.name, metrics: [m] });
  }
  return [...by.values()];
}

function MetricFigure({ m }: { m: Metric }) {
  if (m.status === "ok" && m.value !== null) return <span className="font-medium text-ink">{metricValue(m.value, m.unit)}</span>;
  const words: Record<Metric["status"], [string, string]> = {
    ok: ["—", "text-ink-4"],
    not_computed: ["not worked out", "text-ink-4"],
    not_meaningful: ["NM", "text-ink-3"],
    invalid: ["cannot be worked out", "text-red-700"],
  };
  const [text, cls] = words[m.status];
  return (
    <span className={cn("text-[12.5px]", cls)} title={m.note ?? undefined}>
      {text}
    </span>
  );
}

// ------------------------------------------------------------------------------------------------ checks

type CheckFilter = "all" | "failed" | "passed" | "open";

function ChecksTab({ checks }: { checks: Check[] }) {
  const inspector = useInspector();
  const [show, setShow] = useState<CheckFilter>("all");
  const [q, setQ] = useState("");
  const rank = (c: Check) => (c.passed === false ? 0 : c.passed === null ? 1 : 2);
  const rows = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return checks
      .filter((c) => (show === "failed" ? c.passed === false : show === "passed" ? c.passed === true : show === "open" ? c.passed === null : true))
      .filter((c) => !needle || `${c.description} ${c.check_id}`.toLowerCase().includes(needle))
      .sort((a, b) => rank(a) - rank(b) || ["critical", "major", "minor", "info"].indexOf(a.severity) - ["critical", "major", "minor", "info"].indexOf(b.severity));
  }, [checks, show, q]);
  const show2 = (v: string | null, unit: string | null) => (v === null ? "—" : unit ? metricValue(v, unit) : indian(v, toNumber(v) !== null && !Number.isInteger(toNumber(v)) ? 2 : 0));

  return (
    <section className="panel overflow-clip">
      <Toolbar>
        <SearchBox value={q} onChange={setQ} placeholder="Search a check" />
        <Segmented<CheckFilter>
          value={show}
          onChange={setShow}
          options={[
            ["all", "All", checks.length],
            ["failed", "Fail", checks.filter((c) => c.passed === false).length],
            ["open", "Not checked", checks.filter((c) => c.passed === null).length],
            ["passed", "Pass", checks.filter((c) => c.passed === true).length],
          ]}
        />
      </Toolbar>
      <table className="w-full table-fixed text-[13px]">
        <colgroup>
          <col className="w-[11%]" />
          <col className="w-[37%]" />
          <col className="w-[13%]" />
          <col className="w-[13%]" />
          <col className="w-[11%]" />
          <col className="w-[11%]" />
          <col className="w-[4%]" />
        </colgroup>
        <thead>
          <tr>
            <Th className="pl-4">Result</Th>
            <Th>What is checked</Th>
            <Th className="text-right">Expected</Th>
            <Th className="text-right">Found</Th>
            <Th className="text-right">Difference</Th>
            <Th className="text-right">Allowed</Th>
            <Th />
          </tr>
        </thead>
        <tbody>
          {rows.length === 0 && <EmptyRow cols={7}>No check matches.</EmptyRow>}
          {rows.map((c) => {
            const result: [string, Tone] = c.passed === true ? ["Pass", "green"] : c.passed === false ? ["Fail", "red"] : ["Not checked", "muted"];
            return (
              <tr key={c.check_id} className="group cursor-pointer border-b border-line last:border-0 hover:bg-navy-50/40" onClick={() => inspector.open(c.check_id)}>
                <td className="py-2 pl-4 pr-3 align-top">
                  <Pill tone={result[1]} dot={false} className="h-[20px] px-1.5 text-[11px]">
                    {result[0]}
                  </Pill>
                </td>
                <td className="px-3 py-2 align-top">
                  <button className="block max-w-full text-left text-ink outline-none focus-visible:underline" onClick={(e) => (e.stopPropagation(), inspector.open(c.check_id))}>
                    {c.description}
                  </button>
                  <div className="mt-0.5 flex items-center gap-2 text-[11.5px] text-ink-4">
                    <span className="flex items-center gap-1">
                      <span className={cn("size-1.5 rounded-full", TONE[SEVERITY[c.severity].tone].dot)} />
                      {SEVERITY[c.severity].label}
                    </span>
                    {c.note && <span className="truncate">{c.note}</span>}
                  </div>
                </td>
                <td className="num px-3 py-2 text-right align-top text-ink-2">{show2(c.expected, c.unit)}</td>
                <td className="num px-3 py-2 text-right align-top font-medium text-ink">{show2(c.actual, c.unit)}</td>
                <td className={cn("num px-3 py-2 text-right align-top", c.passed === false ? "font-medium text-red-700" : "text-ink-3")}>{show2(c.difference, c.unit)}</td>
                <td className="num px-3 py-2 text-right align-top text-ink-3">{toleranceText(c)}</td>
                <td className="py-2 pr-3 text-right align-top">
                  <ChevronRight className="ml-auto mt-0.5 size-4 text-ink-4 transition-transform group-hover:translate-x-0.5 group-hover:text-ink-2" />
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </section>
  );
}

/** How far apart the two figures may be, in their own unit: "Exact", "± ₹1.00 lakh", "± 0.005 pts". */
function toleranceText(c: Check): string {
  const t = toNumber(c.tolerance);
  if (t === null) return c.tolerance;
  if (t === 0) return "Exact";
  const n = Math.abs(t) >= 1000 ? indian(t, 0) : String(t);
  switch (c.unit) {
    case "rupee":
      return `± ${metricValue(c.tolerance, "rupee")}`;
    case "percent":
      return `± ${n} pts`;
    case "shares":
      return `± ${n} sh`;
    case "multiple":
    case "times":
      return `± ${n}×`;
    default:
      return `± ${n}`;
  }
}

// ------------------------------------------------------------------------------------------------ anchor book

// Validated with the dataviz palette checker (light surface, all pairs): CVD ΔE 13.7, normal-vision ΔE 15.1. Amber sits
// under 3:1 against white, so every part is also named with its figure in the legend and in the table below.
const ORIGIN_FILL: Record<string, { fill: string; ink: string }> = {
  domestic: { fill: "#159a98", ink: "#ffffff" },
  foreign: { fill: "#3d6db5", ink: "#ffffff" },
  unclassified: { fill: "#e09a1b", ink: "#0f1a2e" },
};
const ORIGINS = ["domestic", "foreign", "unclassified"] as const;

function AnchorTab({ w }: { w: Working }) {
  const inspector = useInspector();
  const [open, setOpen] = useState<string | null>(null);
  const book = w.anchor;
  if (!book)
    return (
      <div className="panel">
        <EmptyState icon={<Users className="size-5" />} title="No anchor book">
          The run has no anchor allocation letter, so there is no anchor investor list to show.
        </EmptyState>
      </div>
    );
  const total = toNumber(book.total_shares) ?? 0;
  const parts = ORIGINS.map((o) => ({ origin: o, shares: toNumber(book.by_origin[o]) ?? 0 })).filter((p) => p.shares > 0);
  const unclassified = book.investors.filter((i) => i.origin === "unclassified").length;

  return (
    <div className="space-y-4">
      <section className="panel px-5 py-4">
        <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
          <div>
            <h2 className="text-[13.5px] font-semibold text-ink">Anchor book by investor origin</h2>
            <p className="mt-0.5 text-[12.5px] text-ink-3">
              {indian(book.total_shares)} shares to {plural(book.investors.length, "investor")}. Mutual funds and insurers count as domestic; other
              investors are classified by name, or by a reviewer.
            </p>
          </div>
          {unclassified > 0 && (
            <Pill tone="amber">{plural(unclassified, "investor")} not classified</Pill>
          )}
        </div>
        <div className="flex h-7 w-full gap-[2px]" role="img" aria-label={parts.map((p) => `${ORIGIN[p.origin].label} ${pct((p.shares * 100) / total, 1)}`).join(", ")}>
          {parts.map((p) => {
            const share = total ? (p.shares * 100) / total : 0;
            const c = ORIGIN_FILL[p.origin];
            return (
              <Tooltip key={p.origin}>
                <TooltipTrigger asChild>
                  <div
                    tabIndex={0}
                    className="flex h-full items-center overflow-visible rounded-[4px] px-2 text-[12px] font-semibold outline-none focus-visible:ring-2 focus-visible:ring-navy-700 focus-visible:ring-offset-1"
                    style={{ width: `${share}%`, background: c.fill, color: c.ink }}
                  >
                    {share >= 9 && <span className="num whitespace-nowrap">{pct(share, 1)}</span>}
                  </div>
                </TooltipTrigger>
                <TooltipContent>
                  {ORIGIN[p.origin].label}: {indian(p.shares)} shares · {pct(share, 2)}
                </TooltipContent>
              </Tooltip>
            );
          })}
        </div>
        <div className="mt-3 flex flex-wrap gap-x-5 gap-y-1.5 text-[12.5px] text-ink-2">
          {ORIGINS.map((o) => {
            const shares = toNumber(book.by_origin[o]) ?? 0;
            return (
              <span key={o} className="flex items-center gap-1.5">
                <span className="size-2.5 rounded-[3px]" style={{ background: ORIGIN_FILL[o].fill }} />
                {ORIGIN[o].label}
                <span className="num text-ink-3">
                  {indian(shares)} sh · {total ? pct((shares * 100) / total, 2) : "—"}
                </span>
              </span>
            );
          })}
        </div>
      </section>

      <section className="panel overflow-clip">
        <table className="w-full table-fixed text-[13px]">
          <colgroup>
            <col className="w-[6%]" />
            <col className="w-[38%]" />
            <col className="w-[18%]" />
            <col className="w-[16%]" />
            <col className="w-[12%]" />
            <col className="w-[10%]" />
          </colgroup>
          <thead>
            <tr>
              <Th className="pl-4">#</Th>
              <Th>Investor</Th>
              <Th>Category</Th>
              <Th>Origin</Th>
              <Th className="text-right">Shares</Th>
              <Th className="pr-4 text-right">Share</Th>
            </tr>
          </thead>
          <tbody>
            {book.investors.map((inv) => (
              <InvestorRow key={inv.key} inv={inv} open={open === inv.key} onToggle={() => setOpen(open === inv.key ? null : inv.key)} onOpenRef={inspector.open} />
            ))}
          </tbody>
          <tfoot>
            <tr className="border-t border-line-2 bg-surface-2 font-semibold">
              <td className="py-2 pl-4" />
              <td className="px-3 py-2 text-ink">Total</td>
              <td />
              <td />
              <td className="num px-3 py-2 text-right text-ink">{indian(book.total_shares)}</td>
              <td className="num py-2 pr-4 text-right text-ink">100.00%</td>
            </tr>
          </tfoot>
        </table>
      </section>
    </div>
  );
}

function InvestorRow({ inv, open, onToggle, onOpenRef }: { inv: AnchorInvestor; open: boolean; onToggle: () => void; onOpenRef: (ref: string) => void }) {
  const o = ORIGIN[inv.origin];
  return (
    <>
      <tr className={cn("border-b border-line", open ? "bg-navy-50/40" : "hover:bg-surface-2")}>
        <td className="num py-2 pl-4 align-top text-ink-4">{inv.rank}</td>
        <td className="px-3 py-2 align-top">
          <button onClick={onToggle} aria-expanded={open} className="flex max-w-full items-start gap-1.5 text-left font-medium text-ink">
            {open ? <ChevronDown className="mt-0.5 size-3.5 shrink-0 text-ink-4" /> : <ChevronRight className="mt-0.5 size-3.5 shrink-0 text-ink-4" />}
            <span>{inv.label}</span>
          </button>
          {inv.lines.length > 1 && <div className="ml-5 text-[11.5px] text-ink-4">{plural(inv.lines.length, "scheme")} in the letter</div>}
        </td>
        <td className="px-3 py-2 align-top text-ink-2">{ANCHOR_CATEGORY[inv.category] ?? inv.category}</td>
        <td className="px-3 py-2 align-top">
          <span className="flex items-center gap-1.5">
            <span className="size-2 rounded-[2px]" style={{ background: ORIGIN_FILL[inv.origin]?.fill }} />
            <span className="text-ink-2">{o?.label ?? inv.origin}</span>
            {inv.decided_by_reviewer && <SourceTag tag="R" />}
          </span>
        </td>
        <td className="num px-3 py-2 text-right align-top text-ink">{indian(inv.shares)}</td>
        <td className="num py-2 pr-4 text-right align-top text-ink-2">{inv.share_pct === null ? "—" : pct(inv.share_pct, 2)}</td>
      </tr>
      {open && (
        <tr className="border-b border-line bg-navy-50/20">
          <td />
          <td colSpan={5} className="px-3 pb-3 pt-1">
            <div className="rounded-md border border-line bg-surface">
              <div className="border-b border-line px-3 py-1.5 text-[11.5px] text-ink-3">
                Lines of the anchor allocation letter · origin basis: {inv.basis}
              </div>
              {inv.lines.map((l) => (
                <button
                  key={`${l.serial}-${l.ref}`}
                  onClick={() => onOpenRef(l.ref)}
                  className="group flex w-full items-center gap-3 border-b border-line px-3 py-1.5 text-left text-[12.5px] last:border-0 hover:bg-navy-50/40"
                >
                  <span className="num w-8 shrink-0 text-ink-4">{l.serial}</span>
                  <SourceTag tag="F" />
                  <span className="min-w-0 flex-1 truncate text-ink-2">{l.name}</span>
                  <span className="shrink-0 text-ink-4">{ANCHOR_CATEGORY[l.letter_category] ?? l.letter_category}</span>
                  <span className="num w-24 shrink-0 text-right text-ink">{l.shares === null ? "—" : indian(l.shares)}</span>
                  <ChevronRight className="size-3.5 shrink-0 text-ink-4 group-hover:text-ink-2" />
                </button>
              ))}
            </div>
          </td>
        </tr>
      )}
    </>
  );
}
