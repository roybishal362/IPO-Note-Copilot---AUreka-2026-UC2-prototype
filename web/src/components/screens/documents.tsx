"use client";

// Gate G0. Nothing is read from a document until a reviewer has said what it is: its class decides who may read it
// (only public text may ever reach a model; everything else is read by code on this machine). The reviewer also
// confirms the policy the run is tested against by its checksum, adopts the bank's reading of every rule whose wording
// admits more than one, and sees how old the bank's own figures are. After the gate, the screen is the record of what
// was confirmed, by whom and when.

import { cn } from "cn";
import {
  ArrowRight,
  Ban,
  BookOpenCheck,
  Check,
  ChevronLeft,
  ChevronRight,
  CircleAlert,
  CircleCheck,
  Clock3,
  Cpu,
  Eye,
  FileSearch,
  Lock,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import Link from "next/link";
import { useMemo, useState, type ReactNode } from "react";

import { FileIcon } from "@/components/files";
import { Field, Rationale, rationaleOk } from "@/components/forms";
import { ClassBadge, EmptyState, ErrorPanel, Hash, KeyValues, Loading, PageHeader, Panel, Pill, Spinner } from "@/components/kit";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { pageImageUrl } from "@/lib/api";
import { bytes, clock, dateTime, day, indian, plural } from "@/lib/format";
import { useDocuments, useEntries, useNames, usePersonas, usePolicy } from "@/lib/hooks";
import { BUILD_CLASS, DOC_TYPE, stageIndex } from "@/lib/labels";
import { useSession } from "@/lib/session";
import type { AuditEntry, BuildClass, DocumentRecord, G0Document, G0View, PolicyReadout, RunStatus } from "@/lib/types";
import { useGate } from "@/lib/use-gate";
import { runHref, useRunId } from "@/lib/use-run-id";

type Gate = ReturnType<typeof useGate<"G0">>;
type Decision = "confirm" | "keep" | "reclassify" | "exclude";

interface Draft {
  decision: Decision | null;
  docType: string;
  reason: string;
}

const BOARD: Record<string, string> = { mainboard: "Mainboard", sme: "SME platform" };
const PII: Record<string, string> = { pan: "PAN", aadhaar: "Aadhaar", phone: "phone number", email: "e-mail address" };
/** No reading adopted: the rule goes to a person at G1 whenever its readings disagree. */
const LEAVE = "";

/** A document that needs confirming starts undecided: the gate is a person's statement, never a default. */
function initial(needs: boolean): Draft {
  return { decision: needs ? null : "keep", docType: "", reason: "" };
}

/** Why a document's answer cannot be sent yet, or null. */
function problem(d: G0Document, x: Draft): string | null {
  if (!x.decision) return "Say what it is, or leave it out.";
  if (x.decision === "confirm" && d.doc_type === "unknown") return "An unidentified document cannot be confirmed as it is.";
  if (x.decision === "reclassify") {
    if (!x.docType || x.docType === d.doc_type) return "Choose the type it really is.";
    if (!rationaleOk(x.reason)) return "Give the reason, in 10 characters or more.";
  }
  if (x.decision === "exclude" && !rationaleOk(x.reason)) return "Give the reason for leaving it out, in 10 characters or more.";
  return null;
}

function signals(d: Pick<G0Document, "scanned_pages" | "pii_hits" | "hidden_sheets_skipped">): ReactNode[] {
  const out: ReactNode[] = [];
  if (d.scanned_pages)
    out.push(
      <span key="scan" className="inline-flex items-center gap-1">
        <FileSearch className="size-3.5 text-amber-700" /> {plural(d.scanned_pages, "scanned page")} without a text layer
      </span>,
    );
  const pii = Object.entries(d.pii_hits ?? {});
  if (pii.length)
    out.push(
      <span key="pii" className="inline-flex items-center gap-1">
        <ShieldCheck className="size-3.5 text-navy-700" /> Personal data found ({pii.map(([k, n]) => `${n} ${PII[k] ?? k}`).join(", ")}); masked in every output
      </span>,
    );
  if (d.hidden_sheets_skipped)
    out.push(
      <span key="hidden" className="inline-flex items-center gap-1">
        <Ban className="size-3.5 text-ink-3" /> {plural(d.hidden_sheets_skipped, "hidden sheet")} skipped, never opened
      </span>,
    );
  return out;
}

// ------------------------------------------------------------------------------------------------ the screen

export function DocumentsScreen() {
  const runId = useRunId();
  const gate = useGate(runId, "G0", ["reviewer"]);
  const s = gate.status;
  const records = useDocuments(runId);
  const entries = useEntries(runId);
  const policy = usePolicy();

  if (gate.statusQuery.error) return <ErrorPanel error={gate.statusQuery.error} />;
  if (!s) return <Loading label="Loading the run" />;

  const at = s.status === "approved" ? 7 : stageIndex(s.stage);
  const trail = entries.data ?? [];
  const closed = trail.findLast((e) => e.action === "gate_completed" && e.subject === "G0");

  if (at <= 1 && !closed) {
    if (gate.view) return <Confirm key={gate.view.token} runId={runId} v={gate.view} gate={gate} records={records.data} />;
    if (gate.here && gate.viewQuery.isLoading) return <Loading label="Loading the documents" />;
    if (gate.viewQuery.error) return <ErrorPanel error={gate.viewQuery.error} />;
    return <Registering s={s} />;
  }
  return (
    <Record
      runId={runId}
      s={s}
      at={at}
      records={records.data}
      recordsLoading={records.isLoading}
      entries={trail}
      closed={closed ?? null}
      policy={policy.data}
    />
  );
}

function Registering({ s }: { s: RunStatus }) {
  const stopped = s.status === "failed" || s.status === "stalled";
  return (
    <>
      <PageHeader eyebrow="Gate G0 · Documents and policy" title="Documents and policy" />
      <div className="panel">
        <EmptyState
          icon={stopped ? <CircleAlert className="size-5 text-red-700" /> : <Spinner className="size-5" />}
          title={stopped ? "The run stopped while registering the documents" : "Registering the documents"}
          action={
            stopped && (
              <Button asChild variant="outline">
                <Link href={runHref(s.run_id, "")}>
                  Open the overview <ArrowRight />
                </Link>
              </Button>
            )
          }
        >
          {stopped
            ? (s.error ?? "See the overview for what went wrong and how to resume.")
            : "Each file is hashed, its type and class are worked out from its own pages, and personal data is looked for. Nothing is extracted yet."}
        </EmptyState>
      </div>
    </>
  );
}

// ------------------------------------------------------------------------------------------------ at the gate

function Confirm({ runId, v, gate, records }: { runId: string; v: G0View; gate: Gate; records: DocumentRecord[] | undefined }) {
  const { user } = useSession();
  const name = useNames();
  const personas = usePersonas();
  const reviewer = !!user && user.roles.includes("reviewer");
  const live = gate.canAct && reviewer;
  const byId = useMemo(() => new Map((records ?? []).map((r) => [r.doc_id, r])), [records]);
  const flagged = useMemo(() => new Set(v.flagged), [v.flagged]);

  const [drafts, setDrafts] = useState<Record<string, Draft>>(() =>
    Object.fromEntries(v.documents.map((d) => [d.doc_id, initial(flagged.has(d.doc_id))])),
  );
  const [version, setVersion] = useState(v.policy.version ?? "");
  const [effective, setEffective] = useState(v.policy.effective_date ?? "");
  const [checksumOk, setChecksumOk] = useState(false);
  const [note, setNote] = useState("");
  const [readings, setReadings] = useState<Record<string, string>>(() =>
    Object.fromEntries(v.readings.map((r) => [r.test_id, r.proposed ?? LEAVE])),
  );
  const [preview, setPreview] = useState<G0Document | null>(null);

  const docIssues = v.documents.map((d) => [d, problem(d, drafts[d.doc_id])] as const).filter(([, p]) => p);
  const decided = v.documents.filter((d) => flagged.has(d.doc_id) && !problem(d, drafts[d.doc_id])).length;
  const versionOk = !v.policy.version_to_enter || version.trim().length > 0;
  const effectiveOk = !v.policy.effective_date_to_enter || /^\d{4}-\d{2}-\d{2}$/.test(effective);
  const adopted = Object.values(readings).filter((x) => x !== LEAVE).length;
  const blockers = [
    ...(docIssues.length ? [`decide ${plural(docIssues.length, "document")}`] : []),
    ...(versionOk ? [] : ["type the policy version the paper states"]),
    ...(effectiveOk ? [] : ["type the date the policy takes effect"]),
    ...(checksumOk ? [] : ["confirm the policy checksum"]),
  ];
  const reviewers = (personas.data?.personas ?? []).filter((p) => p.roles.includes("reviewer")).map((p) => p.user_id);
  const rejected = v.rejection && typeof v.rejection.message === "string" ? v.rejection : null;

  function set(docId: string, change: Partial<Draft>) {
    setDrafts((all) => ({ ...all, [docId]: { ...all[docId], ...change } }));
  }

  // the identified documents nobody has decided yet; an unidentified one always needs its own answer
  const rest = v.documents.filter((d) => flagged.has(d.doc_id) && !drafts[d.doc_id].decision && d.doc_type !== "unknown");
  function confirmRest() {
    setDrafts((all) => ({ ...all, ...Object.fromEntries(rest.map((d) => [d.doc_id, { ...all[d.doc_id], decision: "confirm" as const }])) }));
  }

  function send() {
    const documents = v.documents.flatMap((d) => {
      const x = drafts[d.doc_id];
      if (x.decision === "confirm") return flagged.has(d.doc_id) ? [{ doc_id: d.doc_id, decision: "confirm" }] : [];
      if (x.decision === "reclassify") return [{ doc_id: d.doc_id, decision: "reclassify", doc_type: x.docType, reason: x.reason.trim() }];
      if (x.decision === "exclude") return [{ doc_id: d.doc_id, decision: "exclude", reason: x.reason.trim() }];
      return [];
    });
    gate.send(
      {
        kind: "g0.confirm",
        policy: {
          version: (v.policy.version_to_enter ? version : (v.policy.version ?? version)).trim(),
          effective_date: (v.policy.effective_date_to_enter ? effective : v.policy.effective_date) || null,
          source_sha256: v.policy.confirm_sha256,
          note: note.trim() || null,
          readings: Object.fromEntries(Object.entries(readings).filter(([, x]) => x !== LEAVE)),
        },
        bank_params_sha256: v.bank_params.sha256,
        confirm_remaining_documents: false,
        documents,
      },
      "Confirmed. The documents are being read.",
    );
  }

  const classes = countBy(v.documents.map((d) => d.build_class));
  const b = v.bank_params;

  return (
    <>
      <PageHeader
        eyebrow={
          <span className="flex items-center gap-2">
            Gate G0 · Documents and policy
            <Pill tone="amber" live={!gate.busy}>
              Reviewer to confirm
            </Pill>
          </span>
        }
        title="Confirm the documents and the policy"
        description="Nothing is read from a document until a reviewer says what it is. Its class decides who may read it: only public text may ever reach a model; everything else is read by code on this machine."
      />

      <section className="panel mb-5 grid divide-y divide-line sm:grid-cols-2 sm:divide-y-0 xl:grid-cols-5 xl:divide-x" aria-label="What this gate settles">
        <Cell label="Documents">
          <span className="num text-[18px] font-semibold text-ink">{v.documents.length}</span>
          <span className="ml-1.5 text-[12.5px] text-ink-3">registered · {plural(v.flagged.length, "to confirm", "to confirm")}</span>
        </Cell>
        <Cell label="Classes, as read">
          <span className="flex flex-wrap gap-1">
            {Object.entries(classes).map(([cls, n]) => (
              <Pill key={cls} tone={BUILD_CLASS[cls as BuildClass]?.tone ?? "neutral"}>
                {n} {BUILD_CLASS[cls as BuildClass]?.label.toLowerCase() ?? cls}
              </Pill>
            ))}
          </span>
        </Cell>
        <Cell label="Policy">
          <span className="text-[13px] font-medium text-ink">{v.policy.version ?? "Version to enter"}</span>
          <span className="block text-[12px] text-ink-3">{v.policy.effective_date ? `in force from ${day(v.policy.effective_date)}` : "date to enter"}</span>
        </Cell>
        <Cell label="Bank figures">
          <span className={cn("text-[13px] font-medium", b.stale ? "text-red-700" : "text-ink")}>as of {day(b.as_of)}</span>
          <span className="block text-[12px] text-ink-3">
            {b.age_days} of {b.max_age_days} days allowed
          </span>
        </Cell>
        <Cell label="Model use">
          <ModelUse mode={v.model_use.mode} />
        </Cell>
      </section>

      <div className="grid items-start gap-5 xl:grid-cols-[minmax(0,1fr)_340px]">
        <div className="min-w-0 space-y-5">
          <Panel
            title={<Step n={1} done={decided === v.flagged.length && !docIssues.length}>What each document is</Step>}
            description="Read from each file's own pages. Confirm it, say what it really is, or leave it out of the run."
            bodyClassName="p-0"
            actions={
              v.flagged.length > 0 && (
                <span className="flex items-center gap-3">
                  <span className="num text-[12px] text-ink-3">
                    {decided} of {v.flagged.length} decided
                  </span>
                  {live && rest.length > 0 && (
                    <Button variant="outline" size="sm" className="h-7 text-[12px]" onClick={confirmRest}>
                      <Check /> Confirm {rest.length === v.flagged.length ? "all" : "the rest"} as read
                    </Button>
                  )}
                </span>
              )
            }
          >
            <ul className="divide-y divide-line border-b border-line">
              {v.documents.map((d) => (
                <DocRow
                  key={d.doc_id}
                  d={d}
                  rec={byId.get(d.doc_id)}
                  needs={flagged.has(d.doc_id)}
                  draft={drafts[d.doc_id]}
                  onChange={(c) => set(d.doc_id, c)}
                  live={live}
                  allowed={v.allowed_types}
                  modelMode={v.model_use.mode}
                  onPreview={() => setPreview(d)}
                />
              ))}
            </ul>
            <ClassLegend mode={v.model_use.mode} />
          </Panel>

          <PolicyPanel
            v={v}
            live={live}
            version={version}
            setVersion={setVersion}
            effective={effective}
            setEffective={setEffective}
            checksumOk={checksumOk}
            setChecksumOk={setChecksumOk}
            note={note}
            setNote={setNote}
            done={versionOk && effectiveOk && checksumOk}
          />

          <ReadingsPanel v={v} live={live} readings={readings} setReadings={setReadings} adopted={adopted} />

          <BankPanel b={b} />
        </div>

        <aside className="min-w-0 space-y-5 xl:sticky xl:top-[68px]">
          {reviewer ? (
            <section
              className={cn(
                "rounded-xl border px-4 py-4 shadow-card",
                live ? "border-amber-200 bg-gradient-to-b from-amber-50/70 to-surface" : "border-line bg-surface",
              )}
            >
              <div className="eyebrow mb-1 text-amber-700">Your turn · Reviewer</div>
              <h2 className="text-[15px] font-semibold leading-snug text-ink">Confirm and read the documents</h2>
              <ul className="mt-3 space-y-2 text-[12.5px]" aria-label="Before confirming">
                <Tick ok={!docIssues.length} title={`${decided} of ${v.flagged.length} documents decided`} detail={docIssues[0]?.[1] ?? undefined} />
                <Tick ok={versionOk && effectiveOk} title={`Policy ${version.trim() || "version"}${effective ? `, in force from ${day(effective)}` : ""}`} />
                <Tick ok={checksumOk} title={checksumOk ? "Checksum confirmed" : "Checksum not yet confirmed"} />
                <Tick
                  ok
                  info={adopted < v.readings.length}
                  title={`${adopted} of ${v.readings.length} readings adopted`}
                  detail={adopted < v.readings.length ? `${plural(v.readings.length - adopted, "rule")} left to a judgement at G1` : undefined}
                />
                <Tick
                  ok={!b.stale}
                  info={b.stale}
                  title={b.stale ? `Bank figures ${b.age_days} days old` : `Bank figures within ${b.max_age_days} days`}
                  detail={b.stale ? "The limits that depend on them go to manual review at G1." : undefined}
                />
              </ul>
              {gate.busy && (
                <div className="mt-3 flex items-center gap-2 rounded-md border border-navy-200 bg-navy-50 px-3 py-2 text-[12.5px] text-navy-800">
                  <Spinner className="text-navy-700" /> Recording the confirmation…
                </div>
              )}
              {rejected && (
                <div className="mt-3 flex items-start gap-2 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-[12.5px] text-amber-900">
                  <CircleAlert className="mt-0.5 size-3.5 shrink-0" />
                  <span>
                    An answer from {name(String(rejected.by ?? ""))}
                    {rejected.at ? ` at ${clock(String(rejected.at))}` : ""} was refused: {String(rejected.message)}
                  </span>
                </div>
              )}
              <Button className="mt-4 w-full" disabled={!live || blockers.length > 0} onClick={send}>
                <BookOpenCheck /> Confirm and read the documents
              </Button>
              {live && blockers.length > 0 && (
                <p className="mt-2 text-[11.5px] text-amber-800">
                  Still to do: {blockers.slice(0, -1).join(", ")}
                  {blockers.length > 1 ? " and " : ""}
                  {blockers.at(-1)}.
                </p>
              )}
              <p className="mt-3 border-t border-line pt-3 text-[11.5px] leading-relaxed text-ink-3">
                Written to the audit trail under your name: the policy version and checksum, each reading adopted, and what
                each document was confirmed as. The documents are then read from their text layer and tables, every figure is
                checked against its other sources and the policy is tested; the run waits at gate G1.
              </p>
            </section>
          ) : (
            <section className="panel flex items-start gap-3 px-4 py-4">
              <Clock3 className="mt-0.5 size-5 shrink-0 text-ink-3" />
              <div className="min-w-0">
                <div className="eyebrow mb-1">Waiting for a reviewer</div>
                <p className="text-[13px] text-ink-2">
                  {user?.roles.length === 1 && user.roles[0] === "auditor"
                    ? "You are signed in as internal audit: you can read everything here and confirm nothing."
                    : `Gate G0 needs the reviewer role. You are signed in as ${name(user?.user_id)}.`}
                </p>
                {reviewers.length > 0 && <p className="mt-1.5 text-[12.5px] text-ink-3">May confirm: {reviewers.map((id) => name(id)).join(" or ")}.</p>}
              </div>
            </section>
          )}
        </aside>
      </div>
      {preview && <Preview runId={runId} doc={preview} rec={byId.get(preview.doc_id)} onClose={() => setPreview(null)} />}
    </>
  );
}

function countBy(values: string[]): Record<string, number> {
  const out: Record<string, number> = {};
  values.forEach((x) => (out[x] = (out[x] ?? 0) + 1));
  return out;
}

function Cell({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="min-w-0 px-4 py-3">
      <div className="eyebrow mb-1">{label}</div>
      <div>{children}</div>
    </div>
  );
}

function Step({ n, done, children }: { n: number; done: boolean; children: ReactNode }) {
  return (
    <span className="flex items-center gap-2">
      <span
        className={cn(
          "inline-flex size-5 shrink-0 items-center justify-center rounded-full text-[11px] font-semibold",
          done ? "bg-teal-600 text-white" : "bg-navy-50 text-navy-800 ring-1 ring-inset ring-navy-200",
        )}
        aria-label={done ? "Done" : `Step ${n}`}
      >
        {done ? <Check className="size-3" /> : n}
      </span>
      {children}
    </span>
  );
}

function Tick({ ok, info, title, detail }: { ok: boolean; info?: boolean; title: string; detail?: string }) {
  return (
    <li className="flex items-start gap-2">
      {info ? (
        <CircleAlert className="mt-0.5 size-4 shrink-0 text-amber-600" aria-label="For information" />
      ) : ok ? (
        <CircleCheck className="mt-0.5 size-4 shrink-0 text-green-700" aria-label="Done" />
      ) : (
        <span className="mt-0.5 size-4 shrink-0 rounded-full border-[1.5px] border-line-2" aria-label="To do" />
      )}
      <span className="min-w-0">
        <span className={cn("block", ok || info ? "text-ink" : "text-ink-2")}>{title}</span>
        {detail && <span className="block text-[11.5px] text-ink-3">{detail}</span>}
      </span>
    </li>
  );
}

function ModelUse({ mode }: { mode: string }) {
  const off = mode === "off";
  return (
    <>
      <span className={cn("inline-flex items-center gap-1.5 text-[13px] font-medium", off ? "text-ink" : "text-violet-700")}>
        {off ? <Cpu className="size-3.5 text-ink-3" /> : <Sparkles className="size-3.5" />}
        {off ? "Off" : "On, public text only"}
      </span>
      <span className="block text-[12px] text-ink-3">{off ? "no text leaves this machine" : "approved model, capped and logged"}</span>
    </>
  );
}

/** The same rule, compact, under the list of documents the reviewer is deciding. */
function ClassLegend({ mode }: { mode: string }) {
  const rows: [BuildClass[], string][] = [
    [["public"], mode === "off" ? "Read by code here. Model use is off, so no text leaves this machine." : "Read by code here; may also reach the approved model."],
    [["internal", "licensed", "restricted"], "Read by code on this machine only, whatever a setting says."],
    [["governance"], "Requirements document; no figure is read from it."],
  ];
  return (
    <div className="bg-surface-2 px-4 py-3">
      <div className="eyebrow mb-2">Who may read what</div>
      <ul className="grid gap-x-6 gap-y-1.5 lg:grid-cols-3">
        {rows.map(([classes, text]) => (
          <li key={classes[0]} className="flex min-w-0 flex-col gap-1">
            <span className="flex flex-wrap gap-1">
              {classes.map((c) => (
                <ClassBadge key={c} cls={c} />
              ))}
            </span>
            <span className="text-[11.5px] leading-snug text-ink-3">{text}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function WhoMayRead({ mode }: { mode: string }) {
  return (
    <section className="panel px-4 py-4">
      <h2 className="text-[13.5px] font-semibold text-ink">Who may read what</h2>
      <p className="mt-0.5 text-[12px] text-ink-3">The class a document is confirmed as decides it, whatever a setting says.</p>
      <ul className="mt-3 space-y-2.5">
        {(["public", "internal", "licensed", "restricted", "governance"] as BuildClass[]).map((cls) => (
          <li key={cls} className="flex items-start gap-2.5">
            <span className="w-[86px] shrink-0">
              <ClassBadge cls={cls} />
            </span>
            <span className="text-[12px] leading-snug text-ink-2">
              {cls === "public"
                ? mode === "off"
                  ? "Read by code here. Model use is off, so no text leaves this machine."
                  : "Read by code here; may also reach the approved model."
                : BUILD_CLASS[cls].help}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}

// ------------------------------------------------------------------------------------------------ one document

const DECISIONS: Record<Decision, string> = {
  confirm: "Confirm",
  keep: "As registered",
  reclassify: "It is something else",
  exclude: "Leave out",
};

function DocRow({
  d,
  rec,
  needs,
  draft,
  onChange,
  live,
  allowed,
  modelMode,
  onPreview,
}: {
  d: G0Document;
  rec: DocumentRecord | undefined;
  needs: boolean;
  draft: Draft;
  onChange: (c: Partial<Draft>) => void;
  live: boolean;
  allowed: G0View["allowed_types"];
  modelMode: string;
  onPreview: () => void;
}) {
  const issue = problem(d, draft);
  const target = draft.decision === "reclassify" ? allowed.find((a) => a.doc_type === draft.docType) : undefined;
  const cls: BuildClass | null = draft.decision === "exclude" ? null : (target?.build_class ?? d.build_class);
  const found = signals(d);
  const unmarked = /unmarked|confidential by default/i.test(d.pack_label);
  const options: Decision[] = [needs ? "confirm" : "keep", "reclassify", "exclude"];
  const meta = [
    rec?.page_count ? plural(rec.page_count, "page") : null,
    rec ? bytes(rec.size_bytes) : null,
    d.version_or_date ? `dated ${/^\d{4}-\d{2}-\d{2}$/.test(d.version_or_date) ? day(d.version_or_date) : d.version_or_date}` : null,
  ].filter(Boolean);

  return (
    <li className={cn("px-4 py-4", draft.decision === "exclude" && "bg-paper/50")}>
      <div className="flex items-start gap-3">
        <FileIcon name={d.file_name} className="mt-0.5 size-5 shrink-0 text-ink-3" />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <span className={cn("min-w-0 break-words text-[13.5px] font-medium text-ink", draft.decision === "exclude" && "text-ink-3 line-through")}>
              {d.file_name}
            </span>
            {needs ? (
              issue ? (
                <Pill tone="amber">To decide</Pill>
              ) : (
                <Pill tone="teal">Decided</Pill>
              )
            ) : (
              <Pill tone="muted" dot={false}>
                {d.confirmed_by ? "Already confirmed" : "Needs no confirmation"}
              </Pill>
            )}
          </div>
          <div className="mt-0.5 flex flex-wrap items-center gap-x-1.5 text-[11.5px] text-ink-3">
            <span className="font-mono">{d.doc_id}</span>
            {meta.map((m) => (
              <span key={m as string}>· {m}</span>
            ))}
          </div>
          <dl className="mt-2 grid grid-cols-[92px_minmax(0,1fr)] gap-x-3 gap-y-1 text-[12.5px]">
            <dt className="text-ink-3">Read as</dt>
            <dd className="min-w-0 text-ink-2">
              <span className="font-medium text-ink">{DOC_TYPE[d.doc_type] ?? d.doc_type}</span>
              {d.basis.length > 0 && <span className="text-ink-3"> · {d.basis.join("; ")}</span>}
            </dd>
            <dt className="text-ink-3">Pack marking</dt>
            <dd className={cn("min-w-0", unmarked ? "text-amber-800" : "text-ink-2")}>{d.pack_label || "None"}</dd>
            {found.length > 0 && (
              <>
                <dt className="text-ink-3">Found</dt>
                <dd className="flex min-w-0 flex-col gap-0.5 text-ink-2">{found}</dd>
              </>
            )}
          </dl>
        </div>
        <div className="flex shrink-0 flex-col items-end gap-1.5">
          {cls ? <ClassBadge cls={cls} /> : <Pill tone="muted">Not read</Pill>}
          <Reach cls={cls} modelMode={modelMode} />
        </div>
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-2 pl-8">
        {live ? (
          <div className="flex rounded-md bg-paper p-0.5 ring-1 ring-inset ring-line" role="radiogroup" aria-label={`What ${d.file_name} is`}>
            {options.map((o) => {
              const on = draft.decision === o;
              const off = o === "confirm" && d.doc_type === "unknown";
              return (
                <button
                  key={o}
                  type="button"
                  role="radio"
                  aria-checked={on}
                  disabled={off}
                  title={off ? "An unidentified document cannot be confirmed as it is" : undefined}
                  onClick={() => onChange({ decision: o })}
                  className={cn(
                    "whitespace-nowrap rounded-[5px] px-2.5 py-1 text-[12px] transition-colors disabled:cursor-not-allowed disabled:opacity-40",
                    on
                      ? cn("bg-surface font-medium shadow-sm", o === "exclude" ? "text-red-800" : o === "reclassify" ? "text-amber-900" : "text-ink")
                      : "text-ink-3 hover:text-ink",
                  )}
                >
                  {on && <Check className="-ml-0.5 mr-1 inline size-3" />}
                  {o === "confirm" ? `Confirm as ${DOC_TYPE[d.doc_type]?.toLowerCase() ?? "read"}` : DECISIONS[o]}
                </button>
              );
            })}
          </div>
        ) : (
          <span className="text-[12px] text-ink-3">
            {needs ? "A reviewer confirms it, says what it really is, or leaves it out." : "Kept as registered unless a reviewer changes it."}
          </span>
        )}
        {rec?.is_pdf && (
          <Button variant="ghost" size="sm" className="h-7 px-2 text-[12px] text-navy-700" onClick={onPreview}>
            <Eye /> See the pages
          </Button>
        )}
      </div>

      {live && draft.decision === "reclassify" && (
        <div className="mt-3 grid gap-3 pl-8 lg:grid-cols-[280px_minmax(0,1fr)]">
          <Field
            label="What it really is"
            help={
              target ? (
                <span className="inline-flex flex-wrap items-center gap-1">
                  Class becomes <ClassBadge cls={target.build_class} />
                  {target.build_class !== d.build_class && <span>(was {BUILD_CLASS[d.build_class].label.toLowerCase()})</span>}
                </span>
              ) : (
                "Its class follows from its type."
              )
            }
          >
            <Select value={draft.docType} onValueChange={(x) => onChange({ docType: x })}>
              <SelectTrigger className="w-full bg-surface [&_.sel-class]:hidden">
                <SelectValue placeholder="Choose a type" />
              </SelectTrigger>
              <SelectContent>
                {allowed
                  .filter((a) => a.doc_type !== d.doc_type)
                  .sort((a, z) => (DOC_TYPE[a.doc_type] ?? a.doc_type).localeCompare(DOC_TYPE[z.doc_type] ?? z.doc_type))
                  .map((a) => (
                    <SelectItem key={a.doc_type} value={a.doc_type}>
                      {DOC_TYPE[a.doc_type] ?? a.doc_type}
                      <span className="sel-class ml-1.5 text-[11px] text-ink-4">{BUILD_CLASS[a.build_class].label}</span>
                    </SelectItem>
                  ))}
              </SelectContent>
            </Select>
          </Field>
          <Rationale
            value={draft.reason}
            onChange={(x) => onChange({ reason: x })}
            max={500}
            rows={2}
            label="Why"
            placeholder="e.g. The cover reads 'Addendum to the red herring prospectus'; it is the issuer's price band advertisement."
          />
        </div>
      )}
      {live && draft.decision === "exclude" && (
        <div className="mt-3 pl-8">
          <Rationale
            value={draft.reason}
            onChange={(x) => onChange({ reason: x })}
            max={500}
            rows={2}
            label="Why it is left out"
            placeholder="e.g. A duplicate of the red herring prospectus saved under another name."
            help="Nothing is read from it. The reason and the file's checksum are kept in the audit trail."
          />
        </div>
      )}
      {live && issue && draft.decision && draft.decision !== "reclassify" && draft.decision !== "exclude" && (
        <p className="mt-2 pl-8 text-[12px] text-amber-800">{issue}</p>
      )}
    </li>
  );
}

function Reach({ cls, modelMode }: { cls: BuildClass | null; modelMode: string }) {
  if (!cls) return <span className="text-[11px] text-ink-3">Nothing read</span>;
  const pub = cls === "public";
  const text = pub ? (modelMode === "off" ? "Code only · model use off" : "May reach the model") : "Code on this machine only";
  return (
    <span className={cn("inline-flex items-center gap-1 text-[11px]", pub && modelMode !== "off" ? "text-violet-700" : "text-ink-3")}>
      {pub && modelMode !== "off" ? <Sparkles className="size-3" /> : <Lock className="size-3" />}
      {text}
    </span>
  );
}

// ------------------------------------------------------------------------------------------------ the policy

function PolicyPanel({
  v,
  live,
  version,
  setVersion,
  effective,
  setEffective,
  checksumOk,
  setChecksumOk,
  note,
  setNote,
  done,
}: {
  v: G0View;
  live: boolean;
  version: string;
  setVersion: (x: string) => void;
  effective: string;
  setEffective: (x: string) => void;
  checksumOk: boolean;
  setChecksumOk: (x: boolean) => void;
  note: string;
  setNote: (x: string) => void;
  done: boolean;
}) {
  const p = v.policy;
  const ofSource = !!p.source_sha256;
  return (
    <Panel
      title={<Step n={2} done={done}>The policy the run is tested against</Step>}
      description="Confirmed by its checksum: the rules were transcribed from this file, and an answer naming any other file is refused."
    >
      <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <KeyValues
          rows={[
            [
              "Policy",
              <span key="n" className="inline-flex flex-wrap items-center gap-1.5">
                {p.name} {p.synthetic && <Pill tone="muted">Synthetic</Pill>}
              </span>,
            ],
            [
              "Version",
              p.version_to_enter ? (
                <Input
                  key="v"
                  value={version}
                  onChange={(x) => setVersion(x.target.value.slice(0, 80))}
                  placeholder="As printed on the policy"
                  className="h-8 max-w-[220px] bg-surface"
                  disabled={!live}
                />
              ) : (
                <span key="v" className="font-medium">
                  {p.version}
                </span>
              ),
            ],
            [
              "In force from",
              p.effective_date_to_enter ? (
                <Input key="d" type="date" value={effective} onChange={(x) => setEffective(x.target.value)} className="h-8 max-w-[180px] bg-surface" disabled={!live} />
              ) : (
                day(p.effective_date)
              ),
            ],
            ["Transcribed", `${p.transcribed_by}, ${day(p.transcribed_on)}`],
          ]}
        />
        <div className="rounded-lg border border-line bg-paper/50 px-3.5 py-3">
          <div className="eyebrow mb-1">{ofSource ? "SHA-256 of the policy document" : "SHA-256 of the transcribed rules"}</div>
          <code className="block break-all font-mono text-[12px] leading-relaxed text-ink">{p.confirm_sha256}</code>
          {!ofSource && (
            <p className="mt-1.5 text-[11.5px] text-ink-3">This profile has no source document on file, so the rules file itself is what is confirmed.</p>
          )}
          <label className="mt-2.5 flex items-start gap-2 text-[12.5px] text-ink-2">
            <input
              type="checkbox"
              checked={checksumOk}
              onChange={(x) => setChecksumOk(x.target.checked)}
              disabled={!live}
              className="mt-0.5 size-4 accent-navy-800"
            />
            It matches the checksum on the bank&apos;s policy register for this version.
          </label>
        </div>
      </div>
      {p.not_specified.length > 0 && (
        <div className="mt-4 flex items-start gap-2.5 rounded-lg border border-line bg-surface-2 px-3.5 py-2.5 text-[12.5px] text-ink-2">
          <CircleAlert className="mt-0.5 size-4 shrink-0 text-ink-3" />
          <span>
            <span className="font-medium text-ink">Not stated in this policy:</span> {p.not_specified.join("; ")}. A rule the policy does not
            state shows as &ldquo;Not in policy&rdquo; in every run; none is invented.
          </span>
        </div>
      )}
      {live && (
        <Field label="Note on the policy (optional)" className="mt-4" help="Kept with the confirmation in the audit trail, for example where the paper copy is held.">
          <Textarea
            value={note}
            onChange={(x) => setNote(x.target.value.slice(0, 500))}
            rows={2}
            placeholder="e.g. Checked against the signed copy held by Treasury Middle Office."
            className="resize-y bg-surface text-[13px]"
          />
        </Field>
      )}
    </Panel>
  );
}

function ReadingsPanel({
  v,
  live,
  readings,
  setReadings,
  adopted,
}: {
  v: G0View;
  live: boolean;
  readings: Record<string, string>;
  setReadings: (f: (r: Record<string, string>) => Record<string, string>) => void;
  adopted: number;
}) {
  const boards = Object.entries(
    v.readings.reduce<Record<string, G0View["readings"]>>((acc, r) => ((acc[r.board] ??= []).push(r), acc), {}),
  );
  return (
    <Panel
      title={<Step n={3} done>How the bank reads rules that admit more than one reading</Step>}
      description="Adopted once here, the same reading is applied to every figure in the run. A rule left without one goes to a person at gate G1 whenever its readings disagree."
      actions={
        <span className="num text-[12px] text-ink-3">
          {adopted} of {v.readings.length} adopted
        </span>
      }
    >
      {v.readings.length === 0 ? (
        <p className="text-[13px] text-ink-3">Every rule in this policy reads one way only.</p>
      ) : (
        <div className="space-y-5">
          {boards.map(([board, list]) => (
            <div key={board}>
              <div className="eyebrow mb-2">
                {BOARD[board] ?? board} · {plural(list.length, "rule")}
              </div>
              <div className="grid gap-3 min-[1500px]:grid-cols-2">
                {list.map((r) => {
                  const chosen = readings[r.test_id] ?? LEAVE;
                  return (
                    <fieldset key={r.test_id} className="min-w-0 rounded-lg border border-line" disabled={!live}>
                      <legend className="sr-only">
                        {r.test_id} {r.title}
                      </legend>
                      <div className="px-3 pt-2.5">
                        <div className="flex flex-wrap items-baseline gap-x-2">
                          <span className="font-mono text-[11px] text-ink-3">{r.test_id}</span>
                          <span className="text-[13px] font-medium text-ink">{r.title}</span>
                        </div>
                        <p className="mt-0.5 text-[12px] italic leading-snug text-ink-3">&ldquo;{r.clause}&rdquo;</p>
                      </div>
                      <div className="mt-2 divide-y divide-line border-t border-line">
                        {[...r.options.map((o) => ({ value: o.definition, label: o.label })), { value: LEAVE, label: "No reading adopted: decided at gate G1" }].map((o) => {
                          const on = chosen === o.value;
                          return (
                            <label
                              key={o.value || "leave"}
                              className={cn(
                                "flex cursor-pointer items-start gap-2.5 px-3 py-2 text-[12.5px] transition-colors",
                                on ? (o.value === LEAVE ? "bg-amber-50/70" : "bg-navy-50/70") : "hover:bg-surface-2",
                                !live && "cursor-default",
                              )}
                            >
                              <input
                                type="radio"
                                name={`reading-${r.test_id}`}
                                checked={on}
                                onChange={() => setReadings((all) => ({ ...all, [r.test_id]: o.value }))}
                                className="mt-0.5 size-3.5 shrink-0 accent-navy-800"
                              />
                              <span className={cn("min-w-0 flex-1", o.value === LEAVE ? "text-ink-3" : "text-ink")}>{o.label}</span>
                              {o.value !== LEAVE && o.value === r.proposed && (
                                <Tooltip>
                                  <TooltipTrigger asChild>
                                    <span>
                                      <Pill tone="teal" dot={false}>
                                        Proposed
                                      </Pill>
                                    </span>
                                  </TooltipTrigger>
                                  <TooltipContent className="max-w-64">The reading this profile proposes: the one the bank&apos;s own working uses.</TooltipContent>
                                </Tooltip>
                              )}
                            </label>
                          );
                        })}
                      </div>
                    </fieldset>
                  );
                })}
              </div>
            </div>
          ))}
          <p className="text-[11.5px] text-ink-3">The run applies the readings of the board its issue lists on; both boards are settled here.</p>
        </div>
      )}
    </Panel>
  );
}

function BankPanel({ b }: { b: G0View["bank_params"] }) {
  const share = Math.min(1, b.age_days / Math.max(1, b.max_age_days));
  const tone = b.stale ? "bg-red-600" : share > 0.8 ? "bg-amber-500" : "bg-teal-600";
  return (
    <Panel
      title={<Step n={4} done={!b.stale}>The bank&apos;s own figures</Step>}
      description="The limits are worked out from them. They are read by code on this machine and never reach a model."
      actions={
        <Button asChild variant="ghost" size="sm" className="h-7 text-[12px] text-navy-700">
          <Link href="/policy">
            Figures and limits <ArrowRight />
          </Link>
        </Button>
      }
    >
      <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_260px]">
        <KeyValues
          rows={[
            [
              "As of",
              <span key="a" className="inline-flex flex-wrap items-center gap-1.5">
                {day(b.as_of)} {b.synthetic && <Pill tone="muted">Synthetic</Pill>}
              </span>,
            ],
            ["Owner", b.owner],
            ["Source", b.source],
            ["Amounts in", b.unit === "crore" ? "Rs crore" : b.unit],
            ["Checksum", <Hash key="h" value={b.sha256} n={16} />],
          ]}
        />
        <div className="rounded-lg border border-line px-3.5 py-3">
          <div className="eyebrow mb-1.5">Age</div>
          <div className="flex items-baseline justify-between">
            <span className={cn("num text-[20px] font-semibold", b.stale ? "text-red-700" : "text-ink")}>{indian(b.age_days)} days</span>
            <span className="text-[11.5px] text-ink-3">of {b.max_age_days} allowed</span>
          </div>
          <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-paper-2" role="meter" aria-valuenow={b.age_days} aria-valuemin={0} aria-valuemax={b.max_age_days} aria-label="Age of the bank's figures">
            <div className={cn("h-full rounded-full", tone)} style={{ width: `${Math.max(3, share * 100)}%` }} />
          </div>
          <p className="mt-2 text-[11.5px] leading-snug text-ink-3">
            {b.stale
              ? "Older than allowed: the limits that depend on them go to manual review at gate G1 until the figures are refreshed."
              : `Current for another ${plural(b.max_age_days - b.age_days, "day")}. Past that, the limits that depend on them go to manual review.`}
          </p>
        </div>
      </div>
    </Panel>
  );
}

// ------------------------------------------------------------------------------------------------ a document's pages

function Preview({ runId, doc, rec, onClose }: { runId: string; doc: G0Document; rec: DocumentRecord | undefined; onClose: () => void }) {
  const [page, setPage] = useState(1);
  const [loaded, setLoaded] = useState<number | null>(null);
  const pages = rec?.page_count ?? 1;
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent showCloseButton className="w-[min(920px,94vw)] max-w-none gap-0 overflow-hidden p-0 sm:max-w-none">
        <div className="flex items-center justify-between gap-3 border-b border-line px-4 py-3 pr-12">
          <div className="min-w-0">
            <DialogTitle className="truncate text-[14px] font-semibold text-ink">{doc.file_name}</DialogTitle>
            <DialogDescription className="text-[12px] text-ink-3">
              {DOC_TYPE[doc.doc_type] ?? doc.doc_type} · page {page} of {pages} · drawn on this machine from the file the run registered
            </DialogDescription>
          </div>
          <div className="flex shrink-0 items-center gap-1">
            <Button variant="outline" size="icon-sm" disabled={page <= 1} onClick={() => setPage((p) => p - 1)} aria-label="Previous page">
              <ChevronLeft />
            </Button>
            <span className="num w-14 text-center text-[12px] text-ink-2">
              {page} / {pages}
            </span>
            <Button variant="outline" size="icon-sm" disabled={page >= pages} onClick={() => setPage((p) => p + 1)} aria-label="Next page">
              <ChevronRight />
            </Button>
          </div>
        </div>
        <div className="relative max-h-[76vh] overflow-auto bg-paper-2 p-4">
          {loaded !== page && (
            <div className="absolute inset-x-0 top-10 flex justify-center">
              <Spinner className="size-5" />
            </div>
          )}
          {/* eslint-disable-next-line @next/next/no-img-element -- a page rendered on this machine; next/image adds nothing here */}
          <img
            key={page}
            src={pageImageUrl(runId, doc.doc_id, page)}
            alt={`Page ${page} of ${doc.file_name}`}
            onLoad={() => setLoaded(page)}
            className={cn("mx-auto block w-full max-w-[760px] bg-white shadow-card ring-1 ring-line", loaded !== page && "opacity-0")}
          />
        </div>
      </DialogContent>
    </Dialog>
  );
}

// ------------------------------------------------------------------------------------------------ after the gate

function Record({
  runId,
  s,
  at,
  records,
  recordsLoading,
  entries,
  closed,
  policy,
}: {
  runId: string;
  s: RunStatus;
  at: number;
  records: DocumentRecord[] | undefined;
  recordsLoading: boolean;
  entries: AuditEntry[];
  closed: AuditEntry | null;
  policy: PolicyReadout | undefined;
}) {
  const name = useNames();
  const [preview, setPreview] = useState<DocumentRecord | null>(null);
  const confirmed = entries.findLast((e) => e.action === "policy_confirmed");
  const classified = new Map(entries.filter((e) => e.action === "document_classified").map((e) => [e.subject, e]));
  const adopted = entries.filter((e) => e.action === "reading_adopted");
  const leftOut = [...classified.values()].filter((e) => e.detail.decision === "left out");
  const reading = s.status === "running" && at <= 3;
  const detail = (closed?.detail ?? {}) as { documents_confirmed?: number; documents_left_out?: number; readings_adopted?: number };
  const c = (confirmed?.detail ?? {}) as { version?: string; effective_date?: string | null; source_sha256?: string; bank_params_sha256?: string; note?: string | null };
  const labels = useMemo(() => {
    const m = new Map<string, { title: string; board: string; label: Map<string, string> }>();
    Object.entries(policy?.boards ?? {}).forEach(([board, rules]) =>
      rules.forEach((r) => m.set(r.id, { title: r.title, board, label: new Map(r.readings.map((o) => [o.definition, o.label])) })),
    );
    return m;
  }, [policy]);
  const list = [...(records ?? [])].sort((a, z) => a.doc_id.localeCompare(z.doc_id));

  return (
    <>
      <PageHeader
        eyebrow={
          <span className="flex items-center gap-2">
            Gate G0 · Documents and policy
            {closed ? <Pill tone="green">Confirmed</Pill> : <Pill tone="navy" live>Recording</Pill>}
          </span>
        }
        title="Documents and policy"
        description="What a reviewer confirmed before anything was read: each document's type and class, the policy by its checksum, and the bank's reading of the rules that admit more than one."
      />

      {reading && (
        <div className="mb-5 flex items-center gap-2.5 rounded-xl border border-navy-200 bg-navy-50 px-4 py-3 text-[13px] text-navy-800">
          <Spinner className="text-navy-700" /> Reading the documents: text layers and tables, then every figure against its other sources and the policy tests. The
          run waits at gate G1 when it is done.
        </div>
      )}

      {closed && (
        <section className="mb-5 flex items-start gap-3 rounded-xl border border-teal-200 bg-gradient-to-b from-teal-50/80 to-surface px-5 py-4 shadow-card">
          <ShieldCheck className="mt-0.5 size-5 shrink-0 text-teal-700" />
          <div className="min-w-0">
            <div className="eyebrow mb-1 text-teal-800">Gate G0 closed</div>
            <h2 className="text-[15px] font-semibold text-ink">
              Confirmed by {name(closed.actor)} on {dateTime(closed.at)}
            </h2>
            <p className="mt-1 text-[13px] text-ink-2">
              Policy {c.version ?? "—"} confirmed by its checksum; {plural(detail.documents_confirmed ?? 0, "document")} confirmed
              {detail.documents_left_out ? `, ${detail.documents_left_out} left out` : ""}; {plural(detail.readings_adopted ?? adopted.length, "reading")} adopted.
            </p>
            {c.note && <p className="mt-1 text-[12.5px] italic text-ink-3">&ldquo;{c.note}&rdquo;</p>}
          </div>
          <Link
            href="/audit"
            className="ml-auto hidden shrink-0 items-center gap-1 self-center text-[12.5px] font-medium text-navy-700 hover:underline sm:inline-flex"
          >
            Trail entry #{closed.seq} <ArrowRight className="size-3" />
          </Link>
        </section>
      )}

      <div className="grid items-start gap-5 xl:grid-cols-[minmax(0,1fr)_340px]">
        <div className="min-w-0 space-y-5">
          <Panel title="The documents the run reads" description="As confirmed at gate G0. Each is identified by its SHA-256; a changed file is refused." bodyClassName="p-0">
            {recordsLoading ? (
              <Loading label="Loading the documents" />
            ) : (
              <ul className="divide-y divide-line">
                {list.map((r) => {
                  const e = classified.get(r.doc_id);
                  const how = (e?.detail.decision as string | undefined) ?? (r.confirmed_by ? "confirmed" : "registered");
                  const found = signals(r);
                  return (
                    <li key={r.doc_id} className="flex items-start gap-3 px-4 py-3.5">
                      <FileIcon name={r.file_name} className="mt-0.5 size-5 shrink-0 text-ink-3" />
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                          <span className="min-w-0 break-words text-[13.5px] font-medium text-ink">{r.file_name}</span>
                          <span className="text-[12px] text-ink-3">{DOC_TYPE[r.doc_type] ?? r.doc_type}</span>
                        </div>
                        <div className="mt-0.5 flex flex-wrap items-center gap-x-1.5 text-[11.5px] text-ink-3">
                          <span className="font-mono">{r.doc_id}</span>
                          {r.page_count ? <span>· {plural(r.page_count, "page")}</span> : null}
                          <span>· {bytes(r.size_bytes)}</span>
                          <span className="inline-flex items-center">
                            · SHA-256 <Hash value={r.sha256} n={12} className="text-[11.5px]" />
                          </span>
                        </div>
                        <p className="mt-1.5 text-[12.5px] text-ink-2">
                          {how === "reclassified" ? (
                            <>
                              Reclassified from {DOC_TYPE[String(e?.detail.from_type)] ?? String(e?.detail.from_type)} by {name(e?.actor)}
                              {e?.detail.reason ? <> · &ldquo;{String(e.detail.reason)}&rdquo;</> : null}
                            </>
                          ) : r.confirmed_by ? (
                            <>
                              {how === "confirmed with the rest" ? "Confirmed with the rest" : "Confirmed as classified"} by {name(r.confirmed_by)}
                              {e ? `, ${dateTime(e.at)}` : ""}
                            </>
                          ) : (
                            "Needed no confirmation"
                          )}
                        </p>
                        {found.length > 0 && <div className="mt-1 flex flex-col gap-0.5 text-[12px] text-ink-2">{found}</div>}
                      </div>
                      <div className="flex shrink-0 flex-col items-end gap-1.5">
                        <ClassBadge cls={r.build_class} />
                        {r.is_pdf && (
                          <Button variant="ghost" size="sm" className="h-7 px-2 text-[12px] text-navy-700" onClick={() => setPreview(r)}>
                            <Eye /> Pages
                          </Button>
                        )}
                      </div>
                    </li>
                  );
                })}
                {leftOut.map((e) => (
                  <li key={e.subject} className="flex items-start gap-3 bg-paper/50 px-4 py-3.5">
                    <Ban className="mt-0.5 size-5 shrink-0 text-ink-4" />
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-x-2">
                        <span className="text-[13.5px] font-medium text-ink-3 line-through">{String(e.detail.file_name ?? e.subject)}</span>
                        <Pill tone="muted">Left out</Pill>
                      </div>
                      <p className="mt-1 text-[12.5px] text-ink-2">
                        Left out by {name(e.actor)}, {dateTime(e.at)}
                        {e.detail.reason ? <> · &ldquo;{String(e.detail.reason)}&rdquo;</> : null}. Nothing was read from it.
                      </p>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </Panel>

          <Panel
            title="The bank's readings adopted"
            description="Every figure in the run is tested on these readings. A rule without one goes to a person at gate G1 whenever its readings disagree."
            bodyClassName="p-0"
          >
            {adopted.length === 0 ? (
              <p className="px-4 py-4 text-[13px] text-ink-3">No reading was adopted at gate G0.</p>
            ) : (
              <ul className="divide-y divide-line">
                {adopted.map((e) => {
                  const l = labels.get(e.subject);
                  const value = String(e.detail.reading ?? "");
                  return (
                    <li key={e.seq} className="grid gap-x-4 gap-y-0.5 px-4 py-2.5 sm:grid-cols-[minmax(0,1fr)_minmax(0,1.3fr)]">
                      <span className="min-w-0">
                        <span className="font-mono text-[11px] text-ink-3">{e.subject}</span>{" "}
                        <span className="text-[13px] font-medium text-ink">{l?.title ?? ""}</span>
                        {l && <span className="ml-1.5 text-[11.5px] text-ink-3">{BOARD[l.board] ?? l.board}</span>}
                      </span>
                      <span className="min-w-0 text-[12.5px] text-ink-2">{l?.label.get(value) ?? value}</span>
                    </li>
                  );
                })}
              </ul>
            )}
          </Panel>
        </div>

        <aside className="min-w-0 space-y-5">
          <Panel title="The policy confirmed">
            {confirmed ? (
              <KeyValues
                className="grid-cols-[minmax(96px,max-content)_1fr]"
                rows={[
                  ["Version", <span key="v" className="font-medium">{c.version}</span>],
                  ["In force from", day(c.effective_date ?? policy?.policy.effective_date ?? null)],
                  ["Checksum", <Hash key="c" value={c.source_sha256} n={16} />],
                  ["Bank figures", <Hash key="b" value={c.bank_params_sha256} n={16} />],
                  [
                    "Still in force",
                    policy ? (
                      policy.policy.rules_file_sha256 === c.source_sha256 || policy.policy.source_sha256 === c.source_sha256 ? (
                        <span key="s" className="inline-flex items-center gap-1 text-green-700">
                          <CircleCheck className="size-3.5" /> Same file
                        </span>
                      ) : (
                        <span key="s" className="inline-flex items-center gap-1 text-amber-800">
                          <CircleAlert className="size-3.5" /> The profile now holds another
                        </span>
                      )
                    ) : (
                      "—"
                    ),
                  ],
                ]}
              />
            ) : (
              <p className="text-[13px] text-ink-3">Not confirmed yet.</p>
            )}
            <Button asChild variant="outline" size="sm" className="mt-4 w-full">
              <Link href="/policy">
                The rules and limits <ArrowRight />
              </Link>
            </Button>
          </Panel>
          <WhoMayRead mode={policy?.model.mode ?? "off"} />
        </aside>
      </div>
      {preview && (
        <Preview
          runId={runId}
          doc={{ ...preview, basis: preview.classification_basis, reaches_a_model: false }}
          rec={preview}
          onClose={() => setPreview(null)}
        />
      )}
    </>
  );
}
