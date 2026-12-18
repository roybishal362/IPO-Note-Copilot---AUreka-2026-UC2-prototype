"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { cn } from "cn";
import {
  ArrowRight,
  BadgeCheck,
  BookCheck,
  CircleAlert,
  Cpu,
  FileStack,
  FileText,
  ListChecks,
  PenLine,
  Play,
  RotateCcw,
  ScanText,
  ShieldCheck,
  Sigma,
  Undo2,
} from "lucide-react";
import Link from "next/link";
import type { ReactNode } from "react";
import { toast } from "sonner";

import { ClassBadge, ErrorPanel, Loading, Panel, Pill, SourceTag, Spinner, Stat, TONE } from "@/components/kit";
import { useInspector } from "@/components/inspector";
import { StageRail, StatusPill, rolesText } from "@/components/run-bits";
import { Button } from "@/components/ui/button";
import { post } from "@/lib/api";
import { clock, crore, day, dateTime, indian, plural } from "@/lib/format";
import {
  keys,
  useCompliance,
  useDocuments,
  useLedger,
  useNames,
  useRunStatus,
  useVersions,
  useView,
  useWorking,
} from "@/lib/hooks";
import { DOC_SHORT, OUTCOME, stageIndex } from "@/lib/labels";
import { useSession } from "@/lib/session";
import type { Bundle, ComplianceReadout, G0View, G1View, G2View, RunStatus, TimelineEntry, Working } from "@/lib/types";
import { runHref, useRunId } from "@/lib/use-run-id";
import { fact, firstMetric, indexWorking, metric, type Figure } from "@/lib/working";

const JOB: Record<string, string> = {
  start: "Registering the documents",
  resume: "Resuming the run",
  "g0.confirm": "Reading every field and testing the policy",
  "g1.resolve": "Re-working the figures after a decision",
  "g1.acknowledge_info": "Recording the acknowledgement",
  "g1.decide": "Re-testing the policy after a decision",
  "g1.note": "Recording the note",
  "g1.inputs": "Re-working the figures with the new inputs",
  "g1.complete": "Writing the note, the working and the deck",
  "g2.submit": "Recording the submission",
  "g2.check": "Recording the check",
  "g2.approve": "Recording the approval",
};


export function OverviewScreen() {
  const runId = useRunId();
  const status = useRunStatus(runId);
  const s = status.data;
  const read = !!s && (s.status === "approved" || stageIndex(s.stage) >= 3) && !s.blocked;
  const view = useView(runId, !!s && s.status === "awaiting");
  const working = useWorking(runId, read);
  const compliance = useCompliance(runId, read);
  const versions = useVersions(runId);
  const name = useNames();

  if (status.isLoading) return <Loading label="Loading the run" />;
  if (status.error || !s) return <ErrorPanel error={status.error ?? new Error("No such run")} />;

  const v = view.data && "gate" in view.data && view.data.gate ? view.data : null;
  const latest = versions.data?.versions.at(-1) ?? null;

  return (
    <>
      <header className="mb-5 flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <div className="eyebrow mb-1.5 flex items-center gap-2">
            IPO run <span className="font-mono normal-case tracking-normal text-ink-4">{s.run_id}</span>
          </div>
          <h1 className="text-[24px] font-semibold leading-tight tracking-[-0.015em] text-ink">{s.label}</h1>
          <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1.5 text-[12.5px] text-ink-3">
            <StatusPill status={s.status} />
            {working.data && (
              <>
                <span className="capitalize">{working.data.board === "sme" ? "SME" : working.data.board}</span>
                <span className="text-line-2">|</span>
                <span>
                  Figures as of <span className="text-ink-2">{day(working.data.as_of)}</span> ({working.data.as_of_basis})
                </span>
                <span className="text-line-2">|</span>
              </>
            )}
            <span>
              Started by <span className="text-ink-2">{name(s.started_by)}</span>, {dateTime(s.started_at)}
            </span>
          </div>
        </div>
        <HeaderActions s={s} />
      </header>

      <Panel className="mb-5" bodyClassName="px-5 pb-4 pt-5">
        <StageRail status={s} />
      </Panel>

      <div className="grid gap-5 xl:grid-cols-[minmax(0,1fr)_360px]">
        <div className="min-w-0 space-y-5">
          <NextStep s={s} view={v} />
          {read && <Tiles view={v} latest={latest} compliance={compliance.data} working={working.data} />}
          {read && <Glance runId={runId} working={working.data} loading={working.isLoading} error={working.error} />}
        </div>
        <div className="space-y-5">
          <Activity timeline={s.timeline} name={name} />
          <Documents />
          <Trail />
        </div>
      </div>
    </>
  );
}

function Tiles({
  view,
  latest,
  compliance,
  working,
}: {
  view: G0View | G1View | G2View | null;
  latest: Bundle | null;
  compliance: ComplianceReadout | undefined;
  working: Working | undefined;
}) {
  const c = compliance?.summary;
  const g1 = view?.gate === "G1" ? (view as G1View) : null;
  const open = g1 ? g1.summary.open : latest ? latest.open_findings : null;
  const total = g1 ? g1.summary.total : null;
  const critical = g1 ? (g1.summary.by_severity.open_critical ?? 0) : latest ? latest.open_critical : null;
  const ceiling = parseCeiling(c?.ceiling ?? null);
  const outcome = c ? (OUTCOME[c.outcome] ?? { label: c.outcome, tone: "neutral" as const }) : null;
  const facts = working?.facts.length ?? null;
  const agreed = working?.facts.filter((f) => f.status === "agreed").length ?? 0;
  return (
    <div className="grid gap-3 sm:grid-cols-2">
      <Stat
        label="Policy outcome"
        icon={<BookCheck className="size-4" />}
        tone={outcome?.tone}
        value={outcome ? <span className="text-[17px] leading-tight">{outcome.label}</span> : "—"}
        sub={
          c
            ? [
                c.deviations.length ? `Breaches ${c.deviations.join(", ")}` : null,
                c.manual_reviews.length ? `${c.manual_reviews.length} tests need judgement` : null,
              ]
                .filter(Boolean)
                .join(" · ") || "All tests settled"
            : undefined
        }
      />
      <Stat
        label="Open findings"
        icon={<ListChecks className="size-4" />}
        tone={critical ? "red" : open ? "amber" : "green"}
        value={open === null ? "—" : total !== null ? (
          <>
            {indian(open)} <span className="text-[14px] font-normal text-ink-3">of {indian(total)}</span>
          </>
        ) : indian(open)}
        sub={critical ? `${plural(critical, "critical finding")} block approval` : open === 0 ? "Nothing open" : "No critical finding open"}
      />
      <Stat
        label="Largest application allowed"
        icon={<Sigma className="size-4" />}
        value={ceiling ? ceiling.amount : "—"}
        sub={ceiling ? `${ceiling.shares} shares · ${ceiling.bound}` : c?.ceiling ?? "Not worked out yet"}
      />
      <Stat
        label="Fields read by code"
        icon={<ScanText className="size-4" />}
        value={facts === null ? "—" : indian(facts)}
        sub={facts === null ? undefined : `${agreed} confirmed by a second document`}
      />
    </div>
  );
}

function Glance({
  runId,
  working,
  loading,
  error,
}: {
  runId: string;
  working: Working | undefined;
  loading: boolean;
  error: unknown;
}) {
  const w = working;
  const inspector = useInspector();
  if (loading) return <Panel title="The issue at a glance"><Loading /></Panel>;
  if (error) return <ErrorPanel error={error} />;
  if (!w) return null;
  const ix = indexWorking(w);
  const lo = fact(ix, "issue.price_band_low");
  const hi = fact(ix, "issue.price_band_high");
  const open = fact(ix, "issue.open_date");
  const close = fact(ix, "issue.close_date");
  const size = metric(ix, "issue.size@cap");
  const fresh = metric(ix, "issue.fresh_amount@cap");
  const ofs = metric(ix, "issue.ofs_amount@cap");
  const mcLo = metric(ix, "valuation.market_cap@floor");
  const mcHi = metric(ix, "valuation.market_cap@cap");
  const pe = firstMetric(ix, "valuation.pe@cap#standard", "valuation.pe@cap#template");
  const peer = metric(ix, "valuation.peer_pe.median");
  const anchorShares = fact(ix, "issue.anchor_portion_shares");
  const anchorAmount = metric(ix, "issue.category_amount.anchor@cap");
  const rows: { label: string; value: ReactNode; tag: "F" | "C"; focus?: Figure | null; note?: string }[] = [];
  if (lo && hi) rows.push({ label: "Price band", value: `₹${indian(lo.fact?.value as string, 0)} – ₹${indian(hi.fact?.value as string, 0)} per share`, tag: "F", focus: hi });
  const lot = fact(ix, "issue.lot_size");
  if (lot) rows.push({ label: "Bid lot", value: lot.text.replace(" sh", " shares"), tag: "F", focus: lot });
  if (open && close) rows.push({ label: "Bidding", value: `${open.text} – ${close.text}`, tag: "F", focus: open });
  if (size) rows.push({ label: "Issue size at the cap", value: size.text, tag: "C", focus: size, note: fresh && ofs ? `fresh ${fresh.text} + offer for sale ${ofs.text}` : undefined });
  if (mcLo && mcHi) rows.push({ label: "Market cap after the issue", value: `${crore(mcLo.metric?.value)} – ${crore(mcHi.metric?.value)}`, tag: "C", focus: mcHi });
  if (pe) rows.push({ label: "P/E at the cap", value: pe.text, tag: "C", focus: pe, note: peer ? `peer median ${peer.text}` : undefined });
  if (anchorShares) rows.push({ label: "Anchor portion", value: anchorShares.text.replace(" sh", " shares"), tag: "F", focus: anchorShares, note: anchorAmount ? anchorAmount.text : undefined });
  const brlm = fact(ix, "issue.brlms");
  if (brlm) rows.push({ label: "Book running lead managers", value: brlm.text, tag: "F", focus: brlm });
  const listing = fact(ix, "rhp.listing_exchanges");
  if (listing) rows.push({ label: "Listing", value: listing.text, tag: "F", focus: listing });
  const promoter = fact(ix, "rhp.promoter_pre_issue_pct");
  if (promoter) rows.push({ label: "Promoter holding before the issue", value: promoter.text, tag: "F", focus: promoter });

  return (
    <Panel
      title="The issue at a glance"
      description="Read from the documents (F) or worked out from them (C). Click any line to see the page or the calculation behind it."
      actions={
        <Button variant="ghost" size="sm" asChild>
          <Link href={runHref(runId, "/working")}>
            Full working <ArrowRight />
          </Link>
        </Button>
      }
      bodyClassName="p-0"
    >
      <div className="divide-y divide-line">
        {rows.map((r) => {
          const f = r.focus?.fact;
          const ref = f ? (f.source ? `${f.source.doc_id}:${f.key}` : f.key) : (r.focus?.metric?.metric_id ?? "");
          return (
            <button
              key={r.label}
              type="button"
              onClick={() => inspector.open(ref)}
              className="group grid w-full grid-cols-[22px_minmax(180px,240px)_1fr_16px] items-baseline gap-3 px-4 py-2.5 text-left hover:bg-surface-2"
            >
              <SourceTag tag={r.tag} />
              <span className="text-[13px] text-ink-3">{r.label}</span>
              <span className="min-w-0 text-[13px] text-ink">
                <span className="num font-medium">{r.value}</span>
                {r.note && <span className="ml-2 text-[12px] text-ink-3">{r.note}</span>}
              </span>
              <ArrowRight className="size-3.5 self-center text-ink-4 opacity-0 group-hover:opacity-100" />
            </button>
          );
        })}
      </div>
    </Panel>
  );
}

function parseCeiling(text: string | null) {
  if (!text) return null;
  const m = text.match(/([\d,]+) shares \(₹([\d,.]+) crore\), bound by ([^;]+)/);
  if (!m) return null;
  return { shares: m[1], amount: `₹${m[2]} cr`, bound: `bound by ${m[3].trim()}` };
}

// ------------------------------------------------------------------------------------------------ the next step

function HeaderActions({ s }: { s: RunStatus }) {
  const runId = s.run_id;
  const at = stageIndex(s.stage);
  return (
    <div className="flex shrink-0 items-center gap-2">
      {at >= 4 && (
        <Button variant="outline" asChild>
          <Link href={runHref(runId, "/note")}>
            <FileText /> IC note
          </Link>
        </Button>
      )}
      {s.status === "awaiting" && s.gate && (
        <Button asChild>
          <Link href={runHref(runId, s.gate === "G0" ? "/documents" : s.gate === "G1" ? "/findings" : "/signoff")}>
            {s.gate === "G0" ? "Confirm documents" : s.gate === "G1" ? "Resolve findings" : "Sign-off"} <ArrowRight />
          </Link>
        </Button>
      )}
    </div>
  );
}

function NextStep({ s, view }: { s: RunStatus; view: G0View | G1View | G2View | null }) {
  const { user, has } = useSession();
  const client = useQueryClient();
  const name = useNames();
  const resume = useMutation({
    mutationFn: () => post(`/api/runs/${encodeURIComponent(s.run_id)}/resume`, {}),
    onSuccess: () => {
      toast.success("Resuming the run");
      client.invalidateQueries({ queryKey: keys.status(s.run_id) });
    },
    onError: (e) => toast.error("Could not resume", { description: (e as Error).message }),
  });
  const mine = !!user && s.awaiting_roles.some((r) => user.roles.includes(r));

  if (s.status === "running" || s.status === "starting") {
    return (
      <Card tone="navy" icon={<Spinner className="size-5 text-navy-700" />} title={JOB[s.job?.kind ?? ""] ?? "The engine is working"}>
        {s.job ? (
          <>
            Asked by {name(s.job.by)} at {clock(s.job.started_at)}. This screen updates by itself when the work is done.
          </>
        ) : (
          "This screen updates by itself when the work is done."
        )}
      </Card>
    );
  }
  if (s.status === "failed" || s.status === "stalled") {
    return (
      <Card
        tone="red"
        icon={<CircleAlert className="size-5 text-red-700" />}
        title={s.status === "failed" ? "The run stopped with an error" : "The run stopped part-way"}
        action={
          has("operator", "preparer", "reviewer") ? (
            <Button onClick={() => resume.mutate()} disabled={resume.isPending}>
              {resume.isPending ? <Spinner className="text-white" /> : <RotateCcw />} Resume
            </Button>
          ) : undefined
        }
      >
        <span className="font-mono text-[12px]">{s.error ?? s.job?.message ?? "No message was recorded."}</span>
        <span className="mt-1 block">Resuming picks up from the last step that finished; nothing done before is lost.</span>
      </Card>
    );
  }
  if (s.status === "approved") {
    const a = s.signoff.approved;
    return (
      <Card
        tone="green"
        icon={<BadgeCheck className="size-5 text-green-700" />}
        title="Approved for the investment committee"
        action={
          <Button asChild>
            <Link href={runHref(s.run_id, "/signoff")}>
              Files and sign-offs <ArrowRight />
            </Link>
          </Button>
        }
      >
        Version {s.version} approved by {name(a?.by)}{a?.at ? ` on ${dateTime(a.at)}` : ""}. Prepared by{" "}
        {name(s.signoff.prepared?.by)}, checked by {name(s.signoff.checked?.by)}.
      </Card>
    );
  }
  if (s.status !== "awaiting" || !s.gate) return null;

  const who = mine ? "Your turn" : `Waiting for ${rolesText(s.awaiting_roles)}`;
  const tone = mine ? "amber" : "neutral";

  if (s.gate === "G0") {
    const g0 = view?.gate === "G0" ? (view as G0View) : null;
    const items: ReactNode[] = g0
      ? [
          <>
            <b>{plural(g0.documents.filter((d) => d.needs_confirmation).length, "document")}</b> to confirm: what each one is,
            and whether it may be used
          </>,
          <>
            Policy <b>{g0.policy.name}</b>
            {g0.policy.version ? <> version {g0.policy.version}</> : " (version to enter)"}: confirm the version and the
            readings of {plural(g0.readings.length, "clause")}
          </>,
          <>
            Bank figures as of <b>{day(g0.bank_params.as_of)}</b>
            {g0.bank_params.stale ? (
              <span className="ml-1 font-medium text-red-700">: {g0.bank_params.age_days} days old, past the {g0.bank_params.max_age_days}-day limit</span>
            ) : (
              <> ({g0.bank_params.age_days} days old)</>
            )}
          </>,
        ]
      : [];
    return (
      <Card
        tone={tone}
        icon={<ShieldCheck className={cn("size-5", mine ? "text-amber-700" : "text-ink-3")} />}
        eyebrow={`${who} · Gate G0`}
        title="Confirm the documents and the policy before anything is read"
        action={
          <Button asChild variant={mine ? "default" : "outline"}>
            <Link href={runHref(s.run_id, "/documents")}>
              {mine ? "Confirm documents" : "See the documents"} <ArrowRight />
            </Link>
          </Button>
        }
        items={items}
      />
    );
  }

  if (s.gate === "G1") {
    const g1 = view?.gate === "G1" ? (view as G1View) : null;
    const items: ReactNode[] = [];
    if (g1) {
      const crit = g1.summary.by_severity.open_critical ?? 0;
      const others = g1.summary.open - crit;
      if (crit) items.push(<><b className="text-red-700">{plural(crit, "critical finding")}</b> block approval until resolved</>);
      if (others > 0) items.push(<><b>{plural(others, "other finding")}</b> need a reviewer&apos;s decision or acknowledgement</>);
      if (g1.decisions_needed.length) items.push(<><b>{plural(g1.decisions_needed.length, "policy test")}</b> need a judgement the documents cannot make</>);
      if (g1.reviewer && !g1.reviewer.application_amount && !g1.reviewer.application_shares)
        items.push(<>The <b>application amount</b> is not entered, so the bank&apos;s own limits cannot be tested</>);
      if (g1.anchor_unclassified.length)
        items.push(<><b>{plural(g1.anchor_unclassified.length, "anchor investor")}</b> to classify as domestic or foreign</>);
      if (g1.returned) items.push(<span className="text-red-700">Returned at {g1.returned.step} by {name(g1.returned.by)}: “{g1.returned.reason}”</span>);
    }
    return (
      <Card
        tone={g1?.returned ? "red" : tone}
        icon={<ListChecks className={cn("size-5", mine ? "text-amber-700" : "text-ink-3")} />}
        eyebrow={`${who} · Gate G1`}
        title={g1 ? g1.summary.headline.replace(/finding\(s\)/g, "findings") : "Resolve what the documents could not settle"}
        action={
          <Button asChild variant={mine ? "default" : "outline"}>
            <Link href={runHref(s.run_id, "/findings")}>
              {mine ? "Resolve findings" : "Read the findings"} <ArrowRight />
            </Link>
          </Button>
        }
        items={items}
      />
    );
  }

  const g2 = view?.gate === "G2" ? (view as G2View) : null;
  const stepName = { submit: "submit the note for checking", check: "check the note and the working", approve: "approve the note for the committee" };
  return (
    <Card
      tone={tone}
      icon={<PenLine className={cn("size-5", mine ? "text-amber-700" : "text-ink-3")} />}
      eyebrow={`${who} · Gate G2`}
      title={`Version ${s.version} is ready: the ${s.step === "submit" ? "preparer" : s.step === "check" ? "checker" : "approver"} is to ${stepName[s.step ?? "submit"]}`}
      action={
        <Button asChild variant={mine ? "default" : "outline"}>
          <Link href={runHref(s.run_id, "/signoff")}>
            {mine ? "Open sign-off" : "See sign-off"} <ArrowRight />
          </Link>
        </Button>
      }
      items={
        g2
          ? [
              <>
                {plural(g2.bundle.files.length, "file")} rendered {dateTime(g2.bundle.rendered_at)};{" "}
                {g2.files_intact ? <span className="text-green-700">unchanged since</span> : <span className="text-red-700">{g2.files_problem}</span>}
              </>,
              g2.makers.length ? <>Barred from checking and approving: {g2.makers.map((m) => name(m)).join(", ")} (made this version)</> : null,
            ].filter(Boolean)
          : []
      }
    />
  );
}

function Card({
  tone,
  icon,
  eyebrow,
  title,
  children,
  action,
  items,
}: {
  tone: "amber" | "navy" | "red" | "green" | "neutral";
  icon: ReactNode;
  eyebrow?: string;
  title: ReactNode;
  children?: ReactNode;
  action?: ReactNode;
  items?: ReactNode[];
}) {
  const ring = {
    amber: "border-amber-200 bg-gradient-to-b from-amber-50/80 to-surface",
    navy: "border-navy-200 bg-navy-50/60",
    red: "border-red-200 bg-red-50/60",
    green: "border-green-200 bg-green-50/60",
    neutral: "border-line bg-surface",
  }[tone];
  return (
    <section className={cn("rounded-xl border px-5 py-4 shadow-card", ring)}>
      <div className="flex items-start gap-3.5">
        <div className="mt-0.5">{icon}</div>
        <div className="min-w-0 flex-1">
          {eyebrow && <div className={cn("eyebrow mb-1", tone === "amber" && "text-amber-700")}>{eyebrow}</div>}
          <h2 className="text-[15.5px] font-semibold leading-snug text-ink">{title}</h2>
          {children && <div className="mt-1 text-[13px] text-ink-2">{children}</div>}
          {items && items.length > 0 && (
            <ul className="mt-2.5 space-y-1.5 text-[13px] text-ink-2">
              {items.map((it, i) => (
                <li key={i} className="flex gap-2">
                  <span className={cn("mt-[7px] size-1.5 shrink-0 rounded-full", tone === "amber" ? "bg-amber-500" : "bg-ink-4")} />
                  <span>{it}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
        {action && <div className="shrink-0">{action}</div>}
      </div>
    </section>
  );
}

// ------------------------------------------------------------------------------------------------ side panels

const STAGE_ICON: Record<string, ReactNode> = {
  start: <Play />,
  ingest: <FileStack />,
  g0: <ShieldCheck />,
  extract: <ScanText />,
  fill: <Cpu />,
  assemble: <Sigma />,
  g1: <ListChecks />,
  narrate: <FileText />,
  render: <FileText />,
  g2: <PenLine />,
  returned: <Undo2 />,
  done: <BadgeCheck />,
};

function Activity({ timeline, name }: { timeline: TimelineEntry[]; name: (id: string) => string }) {
  const items = [...timeline].reverse();
  return (
    <Panel title="What has happened" description={plural(timeline.length, "step")} bodyClassName="px-4 py-3">
      <ol className="relative">
        {items.map((t, i) => {
          const person = t.actor && t.actor !== "system";
          return (
            <li key={i} className="relative flex gap-3 pb-4 last:pb-0">
              {i < items.length - 1 && <span className="absolute left-[13px] top-7 h-[calc(100%-20px)] w-px bg-line" />}
              <span
                className={cn(
                  "z-10 flex size-[27px] shrink-0 items-center justify-center rounded-full ring-1 [&>svg]:size-3.5",
                  t.gate ? "bg-amber-50 text-amber-700 ring-amber-200" : "bg-paper text-ink-3 ring-line",
                )}
              >
                {STAGE_ICON[t.stage.toLowerCase()] ?? <ArrowRight />}
              </span>
              <div className="min-w-0 flex-1 pt-0.5">
                <div className="flex items-center justify-between gap-2 text-[11.5px] text-ink-4">
                  <span className="flex items-center gap-1.5">
                    {person ? <span className="font-medium text-ink-2">{name(t.actor)}</span> : <span>Engine</span>}
                    {t.gate && <Pill tone="amber" dot={false} className="h-[17px] px-1.5 text-[10.5px]">{t.gate}</Pill>}
                  </span>
                  <span className="num" title={dateTime(t.at)}>{clock(t.at).slice(0, 5)}</span>
                </div>
                <p className="mt-0.5 text-[12.5px] leading-snug text-ink-2">{t.text.replace(/\(s\)/g, "s")}</p>
              </div>
            </li>
          );
        })}
      </ol>
    </Panel>
  );
}

function Documents() {
  const runId = useRunId();
  const docs = useDocuments(runId);
  return (
    <Panel
      title="Documents"
      description={docs.data ? plural(docs.data.length, "document") + " in this run" : undefined}
      actions={
        <Button variant="ghost" size="sm" asChild>
          <Link href={runHref(runId, "/documents")}>
            Open <ArrowRight />
          </Link>
        </Button>
      }
      bodyClassName="p-0"
    >
      {docs.isLoading && <Loading />}
      {docs.error && <ErrorPanel className="m-3" error={docs.error} />}
      <ul className="divide-y divide-line">
        {docs.data?.map((d) => (
          <li key={d.doc_id} className="flex items-center gap-3 px-4 py-2.5">
            <FileText className="size-4 shrink-0 text-ink-4" />
            <div className="min-w-0 flex-1">
              <div className="truncate text-[12.5px] font-medium text-ink" title={d.file_name}>
                {DOC_SHORT[d.doc_type] ?? d.doc_type}
              </div>
              <div className="text-[11.5px] text-ink-4">
                {d.page_count ? plural(d.page_count, "page") : "—"}
                {d.version_or_date ? ` · ${day(d.version_or_date)}` : ""}
              </div>
            </div>
            <ClassBadge cls={d.build_class} />
          </li>
        ))}
      </ul>
    </Panel>
  );
}

function Trail() {
  const ledger = useLedger();
  const l = ledger.data;
  return (
    <Link href="/audit" className={cn("panel flex items-center gap-3 px-4 py-3 hover:bg-surface-2", l && !l.ok && "border-red-200 bg-red-50")}>
      <ShieldCheck className={cn("size-5", l?.ok ? "text-teal-600" : "text-red-600")} />
      <div className="min-w-0 flex-1">
        <div className="text-[13px] font-medium text-ink">
          {l ? (l.ok ? "Audit trail verified" : "Audit trail does not verify") : "Checking the audit trail…"}
        </div>
        <div className={cn("truncate text-[11.5px]", TONE.muted.text)}>
          {l ? `${indian(l.entries)} entries · chain and signatures checked` : " "}
        </div>
      </div>
      <ArrowRight className="size-4 text-ink-4" />
    </Link>
  );
}
