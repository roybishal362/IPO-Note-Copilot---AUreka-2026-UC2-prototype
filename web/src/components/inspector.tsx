"use client";

// The inspector: one side panel that answers "where did this come from?" for anything on any run screen. A fact
// shows the page it was read from, with the words highlighted; a calculation shows its formula and every input, each
// of which opens in turn; a check shows both sides; a policy test shows its clause, threshold and readings.

import { useQuery } from "@tanstack/react-query";
import { cn } from "cn";
import { ArrowLeft, ExternalLink, FileText, Maximize2, Minimize2, Sigma, X } from "lucide-react";
import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from "react";

import { ErrorPanel, Hash, Loading, Pill, SourceTag, Spinner } from "@/components/kit";
import { Sheet, SheetContent, SheetDescription, SheetTitle } from "@/components/ui/sheet";
import { get, pageImageUrl } from "@/lib/api";
import { dateTime, factValue, metricValue, pct, unwrap } from "@/lib/format";
import { useCompliance, useDocuments, useNames, useWorking } from "@/lib/hooks";
import { COMPLIANCE, DOC_SHORT, DOC_TYPE, FACT_STATUS, METHOD, SEVERITY, docLabel } from "@/lib/labels";
import type { Check, ComplianceTest, Fact, FoundBoxes, Metric, SourceRef } from "@/lib/types";
import { indexWorking } from "@/lib/working";

// ------------------------------------------------------------------------------------------------ what can be opened

export interface Hint {
  name?: string;
  value?: unknown;
  unit?: string | null;
}

type Target =
  | { kind: "fact"; fact: Fact; source: SourceRef | null }
  | { kind: "metric"; metric: Metric }
  | { kind: "check"; check: Check }
  | { kind: "test"; test: ComplianceTest }
  | { kind: "other"; ref: string; title: string; help: string; hint?: Hint };

const DOC_REF = /^([A-Z][A-Z0-9]*-[0-9a-f]{6,}):(.+)$/;

const OTHER: [RegExp, string, string][] = [
  [/^bank\./, "Bank figure", "From the bank's authorised parameters file, confirmed at gate G0. Code reads it; no model ever sees it."],
  [/^reviewer\./, "Reviewer entry", "Entered by a reviewer at gate G1, with a reason, and written to the audit trail."],
  [/^scenario\./, "Scenario", "A subscription scenario the reviewer asked to see; it does not change the base case."],
  [/^policy\./, "Policy threshold", "From the investment policy transcription, version confirmed at gate G0."],
  [/^reading\./, "Policy reading", "The reading of a policy clause adopted at gate G0."],
  [/^template\./, "Working convention", "A convention of the bank's own working template, not a figure from a document."],
  [/^assumed\./, "Assumed input", "Not stated in any document: an assumption, shown as such wherever it is used."],
  [/^period\./, "Period", "The financial period the figure belongs to."],
  [/^derived\./, "Derived input", "Worked out from other inputs by code."],
  [/^constant\./, "Constant", "A fixed number such as days in a year or rupees in a crore."],
  [/^document\./, "Document", "A kind of document the run expected."],
  [/^NOT-SPECIFIED:/, "Not in the policy", "A rule the bank's previous note applies that the policy extract does not state."],
];

function resolve(
  ref: string,
  ix: ReturnType<typeof indexWorking> | null,
  tests: Map<string, ComplianceTest> | null,
  checks: Map<string, Check> | null,
  hint?: Hint,
  policyMetrics?: Map<string, Metric> | null,
): Target | null {
  const plain = ref.startsWith("metric:") ? ref.slice(7) : ref;
  if (ix) {
    const doc = plain.match(DOC_REF);
    if (doc) {
      const fact = ix.facts.get(doc[2]);
      if (fact) {
        const source = [fact.source, ...fact.others].find((s) => s?.doc_id === doc[1]) ?? fact.source;
        return { kind: "fact", fact, source };
      }
    }
    // the policy figures (limits, allotment caps) live with the compliance readout
    const metric = ix.metrics.get(plain) ?? policyMetrics?.get(plain);
    if (metric) return { kind: "metric", metric };
    const fact = ix.facts.get(plain);
    if (fact) return { kind: "fact", fact, source: fact.source };
  }
  const check = checks?.get(plain) ?? checks?.get(plain.replace(/^check:/, ""));
  if (check) return { kind: "check", check };
  const test = tests?.get(plain);
  if (test) return { kind: "test", test };
  if (!ix) return null;
  const other = OTHER.find(([re]) => re.test(plain));
  return { kind: "other", ref: plain, title: other?.[1] ?? "Reference", help: other?.[2] ?? "Not a figure the working holds.", hint };
}

// ------------------------------------------------------------------------------------------------ the provider

interface InspectorApi {
  open: (ref: string, hint?: Hint) => void;
}

const Ctx = createContext<InspectorApi | null>(null);

export function useInspector(): InspectorApi {
  const ctx = useContext(Ctx);
  if (!ctx) throw new Error("useInspector outside InspectorProvider");
  return ctx;
}

export function InspectorProvider({ runId, children }: { runId: string; children: ReactNode }) {
  const [stack, setStack] = useState<{ ref: string; hint?: Hint }[]>([]);
  const [wide, setWide] = useState(false);
  const open = useCallback((ref: string, hint?: Hint) => setStack((s) => (s.length ? [...s, { ref, hint }] : [{ ref, hint }])), []);
  const api = useMemo(() => ({ open }), [open]);
  const top = stack.at(-1) ?? null;

  return (
    <Ctx.Provider value={api}>
      {children}
      <Sheet open={!!top} onOpenChange={(o) => !o && setStack([])}>
        <SheetContent
          side="right"
          showCloseButton={false}
          overlayClassName="bg-navy-950/20 supports-backdrop-filter:backdrop-blur-none"
          className={cn(
            "gap-0 p-0 data-[side=right]:sm:max-w-none",
            wide ? "data-[side=right]:w-[min(1100px,96vw)]" : "data-[side=right]:w-[min(640px,96vw)]",
          )}
        >
          {top && (
            <Body
              key={stack.length + top.ref}
              runId={runId}
              item={top}
              depth={stack.length}
              wide={wide}
              onWide={() => setWide((w) => !w)}
              onBack={() => setStack((s) => s.slice(0, -1))}
              onClose={() => setStack([])}
              onOpen={(ref, hint) => setStack((s) => [...s, { ref, hint }])}
            />
          )}
        </SheetContent>
      </Sheet>
    </Ctx.Provider>
  );
}

function Body({
  runId,
  item,
  depth,
  wide,
  onWide,
  onBack,
  onClose,
  onOpen,
}: {
  runId: string;
  item: { ref: string; hint?: Hint };
  depth: number;
  wide: boolean;
  onWide: () => void;
  onBack: () => void;
  onClose: () => void;
  onOpen: (ref: string, hint?: Hint) => void;
}) {
  const working = useWorking(runId);
  const compliance = useCompliance(runId);
  const ix = working.data ? indexWorking(working.data) : null;
  const tests = useMemo(() => (compliance.data ? new Map(compliance.data.tests.map((t) => [t.test_id, t])) : null), [compliance.data]);
  const checks = useMemo(() => (working.data ? new Map(working.data.checks.map((c) => [c.check_id, c])) : null), [working.data]);
  const policyMetrics = useMemo(() => (compliance.data ? new Map(compliance.data.metrics.map((m) => [m.metric_id, m])) : null), [compliance.data]);
  const target = resolve(item.ref, ix, tests, checks, item.hint, policyMetrics);

  const heading =
    target?.kind === "fact" ? target.fact.name : target?.kind === "metric" ? target.metric.name : target?.kind === "check" ? target.check.description : target?.kind === "test" ? target.test.title : target?.kind === "other" ? target.title : "Loading";
  const tag = target?.kind === "fact" ? "F" : target?.kind === "metric" ? "C" : target?.kind === "other" && target.ref.startsWith("reviewer.") ? "R" : null;

  return (
    <div className="flex h-full flex-col">
      <header className="flex items-start gap-3 border-b border-line bg-surface px-5 py-4">
        {depth > 1 && (
          <button onClick={onBack} className="mt-0.5 rounded p-1 text-ink-3 hover:bg-paper hover:text-ink" title="Back">
            <ArrowLeft className="size-4" />
          </button>
        )}
        <div className="min-w-0 flex-1">
          <div className="eyebrow mb-1 flex items-center gap-2">
            {target?.kind === "fact" ? "Read from a document" : target?.kind === "metric" ? "Calculated by the engine" : target?.kind === "check" ? "Cross-check" : target?.kind === "test" ? "Policy test" : "Reference"}
            {depth > 1 && <span className="normal-case tracking-normal text-ink-4">· step {depth}</span>}
          </div>
          <SheetTitle className="flex items-start gap-2 text-[16px] font-semibold leading-snug text-ink">
            {tag && <SourceTag tag={tag} className="mt-0.5" />}
            <span>{heading}</span>
          </SheetTitle>
          <SheetDescription className="mt-1 break-all font-mono text-[11px] text-ink-4">{item.ref}</SheetDescription>
        </div>
        <button onClick={onWide} className="rounded p-1.5 text-ink-3 hover:bg-paper hover:text-ink" title={wide ? "Narrower" : "Wider"}>
          {wide ? <Minimize2 className="size-4" /> : <Maximize2 className="size-4" />}
        </button>
        <button onClick={onClose} className="rounded p-1.5 text-ink-3 hover:bg-paper hover:text-ink" title="Close">
          <X className="size-4" />
        </button>
      </header>
      <div className="scroll-thin flex-1 overflow-y-auto bg-surface-2 px-5 py-4">
        {(working.isLoading || compliance.isLoading) && !target && <Loading />}
        {working.error ? <ErrorPanel error={working.error} /> : null}
        {!working.isLoading && !target && !working.error && (
          <p className="text-[13px] text-ink-3">Nothing in this run answers to this reference.</p>
        )}
        {target?.kind === "fact" && <FactView runId={runId} fact={target.fact} source={target.source} wide={wide} />}
        {target?.kind === "metric" && <MetricView metric={target.metric} onOpen={onOpen} />}
        {target?.kind === "check" && <CheckView check={target.check} onOpen={onOpen} />}
        {target?.kind === "test" && <TestView test={target.test} onOpen={onOpen} />}
        {target?.kind === "other" && <OtherView target={target} />}
      </div>
    </div>
  );
}

// ------------------------------------------------------------------------------------------------ views

function Figure({ children, sub }: { children: ReactNode; sub?: ReactNode }) {
  return (
    <div className="mb-4 rounded-lg border border-line bg-surface px-4 py-3">
      <div className="num text-[22px] font-semibold tracking-[-0.01em] text-ink">{children}</div>
      {sub && <div className="mt-1 text-[12px] text-ink-3">{sub}</div>}
    </div>
  );
}

function Section({ title, children, aside }: { title: string; children: ReactNode; aside?: ReactNode }) {
  return (
    <section className="mb-5">
      <div className="mb-2 flex items-center justify-between">
        <h3 className="eyebrow">{title}</h3>
        {aside}
      </div>
      {children}
    </section>
  );
}

function FactView({ runId, fact, source, wide }: { runId: string; fact: Fact; source: SourceRef | null; wide: boolean }) {
  const status = FACT_STATUS[fact.status];
  const sources = [fact.source, ...fact.others].filter((s): s is SourceRef => !!s);
  const [shown, setShown] = useState<SourceRef | null>(source);
  return (
    <>
      <Figure
        sub={
          <span className="flex flex-wrap items-center gap-2">
            <Pill tone={status.tone}>{status.label}</Pill>
            <span>{status.help}</span>
            {fact.period && <span>· period {fact.period}</span>}
          </span>
        }
      >
        {factValue(fact.value, fact.unit, fact.type)}
      </Figure>
      {fact.note && <p className="-mt-2 mb-4 text-[12.5px] text-ink-2">{fact.note}</p>}
      {fact.disagreeing.length > 0 && (
        <div className="mb-4 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-[12.5px] text-red-800">
          Disagrees with: {fact.disagreeing.join(", ")}
        </div>
      )}
      {sources.length > 0 ? (
        <Section title={sources.length > 1 ? `Sources (${sources.length})` : "Source"}>
          {sources.length > 1 && (
            <div className="mb-3 flex flex-wrap gap-1.5">
              {sources.map((s, i) => (
                <button
                  key={i}
                  onClick={() => setShown(s)}
                  className={cn(
                    "rounded-md border px-2.5 py-1 text-[12px]",
                    shown === s ? "border-navy-700 bg-navy-50 text-navy-800" : "border-line bg-surface text-ink-2 hover:bg-paper",
                  )}
                >
                  {DOC_SHORT[s.doc_type] ?? s.doc_type}
                  {s.page ? ` · p. ${s.page}` : ""}
                  {i === 0 && <span className="ml-1 text-ink-4">(used)</span>}
                </button>
              ))}
            </div>
          )}
          {shown && <SourceCard runId={runId} source={shown} wide={wide} />}
        </Section>
      ) : (
        <p className="text-[13px] text-ink-3">No document states this field.</p>
      )}
      <Section title="Field">
        <dl className="grid grid-cols-[120px_1fr] gap-y-1.5 text-[12.5px]">
          <dt className="text-ink-3">Field</dt>
          <dd className="font-mono text-[11.5px] text-ink-2">{fact.field_id}</dd>
          <dt className="text-ink-3">Group</dt>
          <dd className="text-ink-2">{fact.group}{fact.section ? ` · ${fact.section}` : ""}</dd>
          <dt className="text-ink-3">Required</dt>
          <dd className="text-ink-2">{fact.mandatory ? (fact.critical ? "Yes, critical" : "Yes") : "No"}</dd>
        </dl>
      </Section>
    </>
  );
}

function SourceCard({ runId, source, wide }: { runId: string; source: SourceRef; wide: boolean }) {
  const docs = useDocuments(runId);
  const doc = docs.data?.find((d) => d.doc_id === source.doc_id);
  return (
    <div className="overflow-hidden rounded-lg border border-line bg-surface">
      <div className="flex items-center gap-2 border-b border-line px-3 py-2 text-[12.5px]">
        <FileText className="size-4 text-ink-4" />
        <span className="min-w-0 flex-1 truncate font-medium text-ink" title={doc?.file_name}>
          {DOC_TYPE[source.doc_type] ?? source.doc_type}
        </span>
        {source.page && (
          <span className="num text-ink-3">
            page {source.page}
            {source.printed_page ? ` (printed ${source.printed_page})` : ""}
          </span>
        )}
      </div>
      {source.quote && (
        <blockquote className="border-b border-line bg-amber-50/50 px-4 py-2.5 font-serif text-[13.5px] leading-relaxed text-ink">
          “{source.quote}”
        </blockquote>
      )}
      <div className="flex flex-wrap gap-x-4 gap-y-1 px-3 py-2 text-[11.5px] text-ink-3">
        <span>Read by: {METHOD[source.method] ?? source.method}</span>
        <span>Confidence {pct(source.confidence * 100, 0)}</span>
        {source.locator && <span>At: {source.locator}</span>}
        {source.placeholder && <span className="text-amber-700">Printed as [●]</span>}
        {doc && <span>File {doc.file_name}</span>}
        {doc && <span>SHA-256 <Hash value={doc.sha256} n={10} /></span>}
      </div>
      {source.page && doc?.is_pdf ? (
        <PageImage runId={runId} source={source} wide={wide} />
      ) : source.page ? (
        <p className="px-3 pb-3 text-[12px] text-ink-3">This document is not a PDF, so no page image is shown.</p>
      ) : null}
    </div>
  );
}

function PageImage({ runId, source, wide }: { runId: string; source: SourceRef; wide: boolean }) {
  const page = source.page as number;
  const value = unwrap(source.value);
  const q = new URLSearchParams({ q: (source.quote ?? "").slice(0, 600) });
  if (value !== null && value !== undefined && String(value).length <= 80) q.set("value", String(value));
  const found = useQuery({
    queryKey: ["find", runId, source.doc_id, page, source.quote, String(value)],
    queryFn: () =>
      get<FoundBoxes>(
        `/api/runs/${encodeURIComponent(runId)}/documents/${encodeURIComponent(source.doc_id)}/pages/${page}/find?${q.toString()}`,
      ),
    staleTime: Infinity,
  });
  const [loaded, setLoaded] = useState(false);
  const src = pageImageUrl(runId, source.doc_id, page);
  const box = found.data?.boxes ?? [];
  // start the view near the highlight, so the reader does not hunt for it on a tall page
  const top = box.length ? Math.max(0, Math.min(...box.map((b) => b.y)) - 0.08) : 0;
  return (
    <div className="border-t border-line bg-paper-2 p-3">
      <div className="mb-2 flex items-center justify-between text-[11.5px] text-ink-3">
        <span>
          {found.isLoading ? (
            <span className="inline-flex items-center gap-1.5"><Spinner className="size-3" /> Finding the words on the page…</span>
          ) : found.data?.matched ? (
            <>Highlighted: {found.data.matched === "quote" ? "the exact words" : found.data.matched === "value" ? "the figure itself" : "the passage it was read from"}</>
          ) : (
            "The words could not be located on the image; the page is shown as it is."
          )}
        </span>
        <a href={src} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 hover:text-ink">
          Open page <ExternalLink className="size-3" />
        </a>
      </div>
      <div className={cn("scroll-thin overflow-auto rounded-md border border-line bg-white", wide ? "max-h-[78vh]" : "max-h-[62vh]")}
        ref={(el) => {
          if (el && loaded && top > 0 && !el.dataset.placed) {
            el.dataset.placed = "1";
            el.scrollTop = top * el.scrollHeight;
          }
        }}
      >
        <div className="relative">
          {/* eslint-disable-next-line @next/next/no-img-element -- a page rendered on this machine; next/image adds nothing here */}
          <img src={src} alt={`Page ${page} of the ${DOC_TYPE[source.doc_type] ?? "document"}`} className="block w-full" onLoad={() => setLoaded(true)} />
          {!loaded && (
            <div className="absolute inset-0 flex min-h-[300px] items-center justify-center text-[12px] text-ink-3">
              <Spinner className="mr-2" /> Rendering the page…
            </div>
          )}
          {loaded &&
            box.map((b, i) => (
              <span
                key={i}
                className="evidence-box pointer-events-none absolute rounded-[2px]"
                style={{ left: `${b.x * 100}%`, top: `${b.y * 100}%`, width: `${b.w * 100}%`, height: `${b.h * 100}%` }}
              />
            ))}
        </div>
      </div>
    </div>
  );
}

function Input({ name, refStr, value, unit, assumed, onOpen }: { name: string; refStr: string; value: unknown; unit: string | null; assumed: boolean; onOpen: (ref: string, hint?: Hint) => void }) {
  const doc = refStr.match(DOC_REF);
  const kind = refStr.startsWith("metric:") ? "C" : doc ? "F" : refStr.startsWith("reviewer.") ? "R" : null;
  const shown = unit ? factValue(value, unit === "rupee_per_share" ? "rupee_per_share" : unit) : factValue(value, null);
  return (
    <button
      onClick={() => onOpen(refStr, { name, value, unit })}
      className="group grid w-full grid-cols-[24px_1fr_auto] items-center gap-2 border-b border-line px-3 py-2 text-left last:border-0 hover:bg-paper"
    >
      {kind ? <SourceTag tag={kind} /> : <span className="text-center text-[11px] text-ink-4">·</span>}
      <span className="min-w-0">
        <span className="block truncate text-[12.5px] text-ink">{name}</span>
        <span className="block truncate font-mono text-[10.5px] text-ink-4">
          {doc ? `${docLabel(doc[1])} · ${doc[2]}` : refStr}
        </span>
      </span>
      <span className="num text-right text-[12.5px] font-medium text-ink">
        {shown}
        {assumed && <span className="ml-1.5 rounded bg-amber-100 px-1 text-[10px] font-semibold text-amber-800">assumed</span>}
      </span>
    </button>
  );
}

function MetricView({ metric, onOpen }: { metric: Metric; onOpen: (ref: string, hint?: Hint) => void }) {
  const ok = metric.status === "ok";
  return (
    <>
      <Figure
        sub={
          <span className="flex flex-wrap items-center gap-2">
            <Pill tone={ok ? "teal" : metric.status === "not_meaningful" ? "muted" : "amber"}>
              {ok ? "Calculated" : metric.status === "not_meaningful" ? "Not meaningful" : metric.status === "not_computed" ? "Not computed" : "Invalid"}
            </Pill>
            <span>{metric.basis === "template" ? "Bank's template convention" : metric.basis === "standard" ? "Standard definition" : "Same on every basis"}</span>
            {metric.period && <span>· {metric.period}</span>}
          </span>
        }
      >
        {metric.value === null ? "—" : metricValue(metric.value, metric.unit)}
      </Figure>
      {metric.note && <p className="-mt-2 mb-4 text-[12.5px] text-ink-2">{metric.note}</p>}
      <Section title="Formula">
        <div className="flex items-start gap-2 rounded-lg border border-line bg-surface px-3 py-2.5">
          <Sigma className="mt-0.5 size-4 shrink-0 text-teal-700" />
          <code className="text-[12.5px] leading-relaxed text-ink">{metric.formula}</code>
        </div>
      </Section>
      <Section title={`Inputs (${metric.inputs.length})`} aside={<span className="text-[11.5px] text-ink-4">Open any input to trace it</span>}>
        <div className="overflow-hidden rounded-lg border border-line bg-surface">
          {metric.inputs.map((i, n) => (
            <Input key={n} name={i.name} refStr={i.ref} value={i.value} unit={i.unit} assumed={i.assumed} onOpen={onOpen} />
          ))}
          {metric.inputs.length === 0 && <p className="px-3 py-2 text-[12.5px] text-ink-3">No inputs.</p>}
        </div>
      </Section>
      {metric.exception_ids.length > 0 && (
        <Section title="Findings on this figure">
          <div className="flex flex-wrap gap-1.5">
            {metric.exception_ids.map((e) => (
              <span key={e} className="rounded bg-amber-50 px-2 py-0.5 font-mono text-[11px] text-amber-800 ring-1 ring-amber-200">{e}</span>
            ))}
          </div>
        </Section>
      )}
    </>
  );
}

function CheckView({ check, onOpen }: { check: Check; onOpen: (ref: string, hint?: Hint) => void }) {
  const unit = check.unit ?? null;
  return (
    <>
      <Figure
        sub={
          <span className="flex items-center gap-2">
            <Pill tone={check.passed === null ? "muted" : check.passed ? "green" : "red"}>
              {check.passed === null ? "Could not run" : check.passed ? "Agrees" : "Does not agree"}
            </Pill>
            <Pill tone={SEVERITY[check.severity].tone} dot={false}>{SEVERITY[check.severity].label}</Pill>
          </span>
        }
      >
        {check.difference === null ? "—" : `Difference ${factValue(check.difference, unit)}`}
      </Figure>
      <div className="mb-5 grid grid-cols-3 gap-2">
        {[
          ["Expected", check.expected],
          ["Found", check.actual],
          ["Tolerance", check.tolerance],
        ].map(([k, v]) => (
          <div key={k} className="rounded-lg border border-line bg-surface px-3 py-2">
            <div className="eyebrow">{k}</div>
            <div className="num mt-1 text-[13px] font-medium text-ink">{v === null ? "—" : factValue(v, unit)}</div>
          </div>
        ))}
      </div>
      {check.note && <p className="mb-4 text-[12.5px] text-ink-2">{check.note}</p>}
      <Section title="Compared">
        <div className="overflow-hidden rounded-lg border border-line bg-surface">
          {check.refs.map((r) => (
            <Input key={r} name={r.replace(/^metric:/, "")} refStr={r} value={null} unit={null} assumed={false} onOpen={onOpen} />
          ))}
        </div>
      </Section>
    </>
  );
}

function TestView({ test, onOpen }: { test: ComplianceTest; onOpen: (ref: string, hint?: Hint) => void }) {
  const st = COMPLIANCE[test.status];
  const name = useNames();
  return (
    <>
      <Figure sub={<span className="flex items-center gap-2"><Pill tone={st.tone}>{st.label}</Pill>{test.status !== test.computed && <span>engine said: {COMPLIANCE[test.computed].label}</span>}</span>}>
        {test.actual ?? "—"}
      </Figure>
      <Section title="The rule">
        <blockquote className="rounded-lg border border-line bg-surface px-4 py-3 font-serif text-[13.5px] leading-relaxed text-ink">
          {test.clause}
        </blockquote>
        <div className="mt-1.5 text-[11.5px] text-ink-4">
          {test.section}
          {test.page ? ` · policy page ${test.page}` : ""} · threshold: {test.threshold}
        </div>
      </Section>
      {test.readings.length > 0 && (
        <Section title="Readings of the wording">
          <div className="overflow-hidden rounded-lg border border-line bg-surface">
            {test.readings.map((r) => (
              <div key={r.definition} className="flex items-center gap-3 border-b border-line px-3 py-2 text-[12.5px] last:border-0">
                <span className="min-w-0 flex-1">
                  {r.label}
                  {r.primary && <span className="ml-1.5 text-[11px] text-teal-700">(adopted)</span>}
                </span>
                <span className="num text-ink-2">{r.actual ?? "—"}</span>
                <Pill tone={COMPLIANCE[r.status].tone}>{COMPLIANCE[r.status].label}</Pill>
              </div>
            ))}
          </div>
        </Section>
      )}
      {(test.note || test.blocked_reason) && <p className="mb-4 text-[12.5px] text-ink-2">{test.blocked_reason ?? test.note}</p>}
      {test.decision && (
        <Section title="Reviewer's decision">
          <div className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-[12.5px] text-ink">
            <b>{COMPLIANCE[test.decision.status].label}</b> · {name(test.decision.decided_by)}, {dateTime(test.decision.decided_at)}
            <p className="mt-1 text-ink-2">{test.decision.rationale}</p>
          </div>
        </Section>
      )}
      {test.evidence.length > 0 && (
        <Section title="Figures it rests on">
          <div className="overflow-hidden rounded-lg border border-line bg-surface">
            {test.evidence.map((r) => (
              <Input key={r} name={r} refStr={r} value={null} unit={null} assumed={false} onOpen={onOpen} />
            ))}
          </div>
        </Section>
      )}
    </>
  );
}

function OtherView({ target }: { target: Extract<Target, { kind: "other" }> }) {
  const h = target.hint;
  return (
    <>
      {h && h.value !== undefined && h.value !== null && (
        <Figure sub={h.name}>{factValue(h.value, h.unit ?? null)}</Figure>
      )}
      <p className="text-[13px] leading-relaxed text-ink-2">{target.help}</p>
    </>
  );
}
