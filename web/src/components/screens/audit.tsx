"use client";

// The audit trail of the whole desk. Every entry carries the hash of the one before it and is signed with the desk's
// key, so a changed, removed or reordered entry breaks the chain from that point on. The engine verifies the chain;
// this screen shows its verdict, every entry in words, and where each one leads back to in its run.

import { useQueryClient } from "@tanstack/react-query";
import { cn } from "cn";
import { ArrowRight, ChevronDown, ChevronRight, Link2, RefreshCw, ShieldAlert, ShieldCheck, ShieldQuestion } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Fragment, useMemo, useState, type ReactNode } from "react";

import { ErrorPanel, Hash, Loading, PageHeader, Pill, Spinner } from "@/components/kit";
import { EmptyRow, SearchBox, Segmented, Th, Toolbar } from "@/components/table-kit";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { dateTime, indian, plural } from "@/lib/format";
import { keys, useEntries, useLedger, useNames, usePolicy, useRuns } from "@/lib/hooks";
import { auditAction, BUILD_CLASS, COMPLIANCE, DOC_TYPE, OUTCOME } from "@/lib/labels";
import type { AuditEntry, BuildClass, ComplianceStatus } from "@/lib/types";

type Kind = "all" | "documents" | "decisions" | "signoff" | "files" | "access";

const KINDS: Record<Exclude<Kind, "all">, string[]> = {
  documents: ["run_created", "document_ingested", "document_classified", "policy_confirmed", "reading_adopted"],
  decisions: ["decision_recorded", "exception_resolved", "note_added", "input_entered", "gate_completed", "run_failed", "run_resumed", "model_call"],
  signoff: ["version_rendered", "signoff_prepared", "signoff_checked", "signoff_approved", "signoff_rejected"],
  files: ["output_exported", "file_downloaded", "ledger_exported"],
  access: ["signed_in", "sign_in_refused", "signed_out"],
};

const PAGE = 150;
const ALL_RUNS = "__all__";

function text(value: unknown): string {
  if (value === null || value === undefined || value === "None") return "";
  return String(value);
}

/** One entry in words: what it settled, with the person's own words where there are any. */
function summary(e: AuditEntry, readingLabel: (test: string, reading: string) => string, who: (id: string) => string): ReactNode {
  const d = e.detail;
  const said = text(d.comment) || text(d.reason) || text(d.rationale) || text(d.note);
  const quote = said ? <span className="text-ink-3"> · &ldquo;{said}&rdquo;</span> : null;
  switch (e.action) {
    case "run_created":
      return `Pack ${text(d.pack)}, ${plural(Number(d.documents ?? 0), "document")}, ${text(d.profile)} profile`;
    case "document_ingested":
      return (
        <>
          {text(d.file_name)} · {DOC_TYPE[text(d.doc_type)] ?? text(d.doc_type)} · {BUILD_CLASS[text(d.build_class) as BuildClass]?.label ?? text(d.build_class)}
          {d.pages ? ` · ${plural(Number(d.pages), "page")}` : ""}
        </>
      );
    case "document_classified": {
      const to = text(d.to_type);
      const moved = to && to !== text(d.from_type);
      return (
        <>
          {text(d.file_name)}: {text(d.decision)}
          {moved ? ` as ${DOC_TYPE[to] ?? to}` : ""}
          {quote}
        </>
      );
    }
    case "policy_confirmed":
      return (
        <>
          Version {text(d.version)}, checksum {text(d.source_sha256).slice(0, 12)}
          {quote}
        </>
      );
    case "reading_adopted":
      return readingLabel(e.subject, text(d.reading));
    case "gate_completed":
      if (e.subject === "G0")
        return `${plural(Number(d.documents_confirmed ?? 0), "document")} confirmed, ${text(d.documents_left_out) || "0"} left out, ${plural(Number(d.readings_adopted ?? 0), "reading")} adopted`;
      if (e.subject === "G1")
        return (
          <>
            {plural(Number(d.findings_total ?? 0), "finding")}, {text(d.findings_open) || "0"} left open ({text(d.open_major) || "0"} major) ·{" "}
            {OUTCOME[text(d.policy_outcome)]?.label ?? text(d.policy_outcome)}
            {quote}
          </>
        );
      if (e.subject === "G2")
        return `Version ${text(d.version)} approved · prepared by ${who(text(d.prepared_by))}, checked by ${who(text(d.checked_by))}, approved by ${who(text(d.approved_by))}`;
      return said ? <>&ldquo;{said}&rdquo;</> : `Gate ${e.subject} closed`;
    case "input_entered": {
      const changes = Object.entries(d).filter(([k]) => k !== "reason");
      return (
        <>
          {changes.map(([k, v]) => `${k.replace(/_/g, " ")}: ${text(v).replace("->", "→")}`).join("; ")}
          {quote}
        </>
      );
    }
    case "decision_recorded":
      return (
        <>
          {COMPLIANCE[text(d.status) as ComplianceStatus]?.label ?? text(d.status)}
          {quote}
        </>
      );
    case "exception_resolved":
      return (
        <>
          {text(d.kind) === "accepted" ? "Accepted" : text(d.kind) === "selected_value" ? `Value chosen: ${text(d.selected_value)}` : "Acknowledged"}
          {d.severity ? ` (${text(d.severity)})` : ""}
          {quote}
        </>
      );
    case "version_rendered":
      return `Version ${text(d.version)}: ${plural(Number(d.files ?? 0), "file")}, ${plural(Number(d.open_findings ?? 0), "open finding")}`;
    case "output_exported":
      return `Version ${text(d.version)} · ${indian(Number(d.bytes ?? 0))} bytes`;
    case "file_downloaded":
      return `Version ${text(d.version)}`;
    case "signoff_prepared":
    case "signoff_checked":
    case "signoff_approved":
      return (
        <>
          Version {text(d.version)}, set {text(d.bundle_sha256).slice(0, 10)}
          {quote}
        </>
      );
    case "model_call": {
      const status = text(d.status);
      const head = status === "drafted" ? "Summary drafted" : status === "rejected" ? "Draft rejected" : status === "checked" ? "Response checked" : "Call failed";
      const missing = text(d.unsupported_figures) ? ` · not in the facts: ${text(d.unsupported_figures)}` : "";
      const checked = status === "drafted" ? ` · ${plural(Number(d.figures_checked ?? 0), "figure")} checked` : "";
      return `${head} by ${text(d.model_id)} · ${indian(Number(d.input_tokens ?? 0))} tokens in, ${indian(Number(d.output_tokens ?? 0))} out${checked}${missing}${status === "drafted" ? "" : ` · ${text(d.reason)}`}`;
    }
    case "signoff_rejected":
      return (
        <>
          Version {text(d.version)} returned at the {text(d.returned_at_step)}
          {quote}
        </>
      );
    default:
      return said ? <>&ldquo;{said}&rdquo;</> : "";
  }
}

/** Where an entry leads back to in its run. */
function target(e: AuditEntry): string | null {
  if (!e.run) return null;
  const base = `/runs/${encodeURIComponent(e.run)}`;
  if (e.subject.startsWith("EXC-")) return `${base}/findings?id=${encodeURIComponent(e.subject)}`;
  if (/^(MB|SME)-[A-Z0-9:-]+$/.test(e.subject)) return `${base}/compliance?test=${encodeURIComponent(e.subject.split(":")[0])}`;
  if (e.action.startsWith("signoff_") || e.action === "version_rendered" || e.action === "file_downloaded") return `${base}/signoff`;
  if (KINDS.documents.includes(e.action) || e.subject === "G0") return `${base}/documents`;
  if (e.action === "input_entered") return `${base}/findings`;
  return base;
}

// ------------------------------------------------------------------------------------------------ the screen

export function AuditScreen() {
  const params = useSearchParams();
  const router = useRouter();
  const client = useQueryClient();
  const ledger = useLedger();
  const entries = useEntries(undefined, 5000);
  const runs = useRuns();
  const policy = usePolicy();
  const name = useNames();

  const run = params.get("run") ?? ALL_RUNS;
  const [kind, setKind] = useState<Kind>("all");
  const [q, setQ] = useState("");
  const [oldest, setOldest] = useState(false);
  const [shown, setShown] = useState(PAGE);
  const [open, setOpen] = useState<number | null>(null);

  const all = useMemo(() => entries.data ?? [], [entries.data]);
  const bySeq = useMemo(() => new Map(all.map((e) => [e.seq, e])), [all]);
  const labels = useMemo(() => {
    const m = new Map<string, Map<string, string>>();
    Object.values(policy.data?.boards ?? {}).forEach((rules) => rules.forEach((r) => m.set(r.id, new Map(r.readings.map((o) => [o.definition, o.label])))));
    return m;
  }, [policy.data]);
  const readingLabel = (test: string, reading: string) => labels.get(test)?.get(reading) ?? reading;
  const runLabel = useMemo(() => new Map((runs.data ?? []).map((r) => [r.run_id, r.label])), [runs.data]);

  const rows = useMemo(() => {
    const needle = q.trim().toLowerCase();
    const list = all.filter((e) => {
      if (run !== ALL_RUNS && e.run !== run) return false;
      if (kind !== "all" && !KINDS[kind].includes(e.action)) return false;
      if (!needle) return true;
      const hay = [e.actor, name(e.actor), e.action, auditAction(e.action).label, e.subject, e.run ?? "", JSON.stringify(e.detail)].join(" ").toLowerCase();
      return hay.includes(needle);
    });
    return oldest ? list : [...list].reverse();
  }, [all, run, kind, q, oldest, name]);

  const counts = useMemo(() => {
    const inRun = all.filter((e) => run === ALL_RUNS || e.run === run);
    const c: Record<Kind, number> = { all: inRun.length, documents: 0, decisions: 0, signoff: 0, files: 0, access: 0 };
    inRun.forEach((e) => {
      for (const [k, actions] of Object.entries(KINDS)) if (actions.includes(e.action)) c[k as Kind] += 1;
    });
    return c;
  }, [all, run]);

  const people = new Set(all.map((e) => e.actor).filter((a) => a !== "system")).size;
  const runsCovered = new Set(all.map((e) => e.run).filter(Boolean)).size;
  const signatures = all.filter((e) => e.action.startsWith("signoff_")).length;
  const judgements = all.filter((e) => ["decision_recorded", "exception_resolved", "input_entered", "document_classified", "reading_adopted"].includes(e.action)).length;

  function chooseRun(value: string) {
    setShown(PAGE);
    router.replace(value === ALL_RUNS ? "/audit" : `/audit?run=${encodeURIComponent(value)}`, { scroll: false });
  }

  return (
    <>
      <PageHeader
        eyebrow="Workspace · Audit trail"
        title="Audit trail"
        description="Every action on this desk, in the order it happened. Each entry carries the hash of the one before it and is signed with the desk's key, so an entry changed, removed or put out of order breaks the chain from that point on."
        actions={
          <Button
            variant="outline"
            onClick={() => {
              void client.invalidateQueries({ queryKey: keys.ledger });
              void client.invalidateQueries({ queryKey: ["entries"] });
            }}
            disabled={ledger.isFetching}
          >
            {ledger.isFetching ? <Spinner className="text-current" /> : <RefreshCw />} Verify again
          </Button>
        }
      />

      <Verdict ledger={ledger.data} loading={ledger.isLoading} error={ledger.error} />

      <section className="panel mb-5 grid grid-cols-2 divide-x divide-y divide-line sm:grid-cols-3 sm:divide-y-0 xl:grid-cols-5" aria-label="What the trail holds">
        <Figure label="Entries" value={indian(ledger.data?.entries ?? all.length)} />
        <Figure label="Runs" value={indian(runsCovered)} />
        <Figure label="People" value={indian(people)} />
        <Figure label="Judgements recorded" value={indian(judgements)} sub="decisions, readings, inputs" />
        <Figure label="Signatures" value={indian(signatures)} sub="at gate G2, with returns" />
      </section>

      {entries.error ? (
        <ErrorPanel error={entries.error} />
      ) : (
        <section className="panel overflow-clip">
          <Toolbar>
            <SearchBox value={q} onChange={(x) => (setQ(x), setShown(PAGE))} placeholder="Search who, what or any word" />
            <Select value={run} onValueChange={chooseRun}>
              <SelectTrigger className="h-8 w-[260px] bg-surface text-[12.5px]" aria-label="Run">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value={ALL_RUNS}>All runs and sign-ins</SelectItem>
                {(runs.data ?? []).map((r) => (
                  <SelectItem key={r.run_id} value={r.run_id}>
                    {r.label} <span className="ml-1 font-mono text-[11px] text-ink-4">{r.run_id.slice(-8)}</span>
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <Segmented<Kind>
              value={kind}
              onChange={(k) => (setKind(k), setShown(PAGE))}
              label="Kind of entry"
              options={[
                ["all", "All", counts.all],
                ["documents", "Documents", counts.documents],
                ["decisions", "Decisions", counts.decisions],
                ["signoff", "Sign-off", counts.signoff],
                ["files", "Files", counts.files],
                ["access", "Access", counts.access],
              ]}
            />
            <Button variant="ghost" size="sm" className="h-8 text-[12px]" onClick={() => setOldest((o) => !o)}>
              {oldest ? "Oldest first" : "Newest first"}
            </Button>
          </Toolbar>
          <table className="w-full table-fixed border-separate border-spacing-0 text-[12.5px]">
            <colgroup>
              <col className="w-[64px]" />
              <col className="w-[178px]" />
              <col className="w-[140px]" />
              <col className="w-[170px]" />
              <col />
              <col className="w-[120px]" />
              <col className="w-[36px]" />
            </colgroup>
            <thead>
              <tr>
                <Th className="text-right">#</Th>
                <Th>When</Th>
                <Th>Who</Th>
                <Th>What</Th>
                <Th>Subject and detail</Th>
                <Th>Entry hash</Th>
                <Th />
              </tr>
            </thead>
            <tbody>
              {entries.isLoading ? (
                <tr>
                  <td colSpan={7}>
                    <Loading label="Reading the trail" />
                  </td>
                </tr>
              ) : rows.length === 0 ? (
                <EmptyRow cols={7}>No entry matches. Clear the search or choose another run.</EmptyRow>
              ) : (
                rows.slice(0, shown).map((e) => (
                  <Row
                    key={e.seq}
                    e={e}
                    prev={bySeq.get(e.seq - 1)}
                    open={open === e.seq}
                    onToggle={() => setOpen((o) => (o === e.seq ? null : e.seq))}
                    name={name}
                    runLabel={runLabel.get(e.run ?? "")}
                    showRun={run === ALL_RUNS}
                    summary={summary(e, readingLabel, name)}
                  />
                ))
              )}
            </tbody>
          </table>
          {rows.length > shown && (
            <div className="flex items-center justify-between border-t border-line px-4 py-2.5 text-[12px] text-ink-3">
              <span>
                Showing {indian(shown)} of {indian(rows.length)}
              </span>
              <Button variant="outline" size="sm" className="h-7 text-[12px]" onClick={() => setShown((n) => n + PAGE)}>
                Show {Math.min(PAGE, rows.length - shown)} more
              </Button>
            </div>
          )}
        </section>
      )}
    </>
  );
}

function Figure({ label, value, sub }: { label: string; value: ReactNode; sub?: string }) {
  return (
    <div className="min-w-0 px-4 py-3">
      <div className="eyebrow mb-1">{label}</div>
      <div className="num text-[20px] font-semibold leading-none text-ink">{value}</div>
      {sub && <div className="mt-1 truncate text-[11.5px] text-ink-3">{sub}</div>}
    </div>
  );
}

function Verdict({ ledger, loading, error }: { ledger: ReturnType<typeof useLedger>["data"]; loading: boolean; error: unknown }) {
  if (error) return <ErrorPanel error={error} className="mb-5" />;
  if (loading || !ledger)
    return (
      <div className="panel mb-5 flex items-center gap-2 px-5 py-4 text-[13px] text-ink-3">
        <Spinner /> Verifying the chain…
      </div>
    );
  const unsigned = ledger.ok && ledger.authenticated === false;
  const tone = !ledger.ok ? "red" : unsigned ? "amber" : "green";
  const Icon = !ledger.ok ? ShieldAlert : unsigned ? ShieldQuestion : ShieldCheck;
  return (
    <section
      className={cn(
        "mb-5 flex flex-wrap items-start gap-4 rounded-xl border px-5 py-4 shadow-card",
        tone === "green" && "border-green-200 bg-gradient-to-b from-green-50/80 to-surface",
        tone === "amber" && "border-amber-200 bg-gradient-to-b from-amber-50/80 to-surface",
        tone === "red" && "border-red-200 bg-gradient-to-b from-red-50/80 to-surface",
      )}
    >
      <Icon className={cn("mt-0.5 size-6 shrink-0", tone === "green" ? "text-green-700" : tone === "amber" ? "text-amber-700" : "text-red-700")} />
      <div className="min-w-0 flex-1">
        <div className={cn("eyebrow mb-1", tone === "green" ? "text-green-800" : tone === "amber" ? "text-amber-800" : "text-red-800")}>
          {!ledger.ok ? "Does not verify" : unsigned ? "Chain holds · signatures not checked" : "Verified"}
        </div>
        <h2 className="text-[15px] font-semibold text-ink">
          {!ledger.ok
            ? "The trail has been changed: an entry no longer matches its chain"
            : unsigned
              ? `${indian(ledger.entries)} entries in an unbroken chain; no key here to check the signatures`
              : `${indian(ledger.entries)} entries: the chain is unbroken and every signature checks out`}
        </h2>
        <p className="mt-1 text-[12.5px] text-ink-2">
          {!ledger.ok
            ? ledger.text
            : "Every entry was hashed again from the first, each link compared with the next entry's record of it" +
              (unsigned ? "." : ", and each signature checked with the desk's key.")}{" "}
          Checked again every 20 seconds while this page is open.
        </p>
      </div>
      <div className="shrink-0 rounded-lg border border-line bg-surface px-3 py-2">
        <div className="eyebrow mb-0.5">Head of the chain</div>
        <Hash value={ledger.head} n={20} />
      </div>
    </section>
  );
}

function Row({
  e,
  prev,
  open,
  onToggle,
  name,
  runLabel,
  showRun,
  summary,
}: {
  e: AuditEntry;
  prev: AuditEntry | undefined;
  open: boolean;
  onToggle: () => void;
  name: (id: string | null | undefined) => string;
  runLabel: string | undefined;
  showRun: boolean;
  summary: ReactNode;
}) {
  const a = auditAction(e.action);
  const href = target(e);
  const linked = prev ? prev.hash === e.prev_hash : null;
  const role = e.role && !e.role.startsWith("gate ") ? e.role : null;
  return (
    <Fragment>
      <tr className={cn("group align-top transition-colors", open ? "bg-navy-50/40" : "hover:bg-surface-2")}>
        <td className="border-b border-line px-3 py-2.5 text-right font-mono text-[11.5px] text-ink-3">{e.seq}</td>
        <td className="border-b border-line px-3 py-2.5 text-ink-2">{dateTime(e.at)}</td>
        <td className="border-b border-line px-3 py-2.5">
          <div className="truncate font-medium text-ink">{e.actor === "system" ? "Engine" : name(e.actor)}</div>
          {role && <div className="truncate text-[11.5px] text-ink-3">{role}</div>}
        </td>
        <td className="border-b border-line px-3 py-2.5">
          <Pill tone={a.tone}>{a.label}</Pill>
          {e.role?.startsWith("gate ") && <div className="mt-1 text-[11px] text-ink-3">at {e.role.replace("gate ", "gate ")}</div>}
        </td>
        <td className="min-w-0 border-b border-line px-3 py-2.5">
          <div className="flex min-w-0 flex-wrap items-baseline gap-x-2">
            {href ? (
              <Link href={href} className="font-mono text-[11.5px] text-navy-700 hover:underline">
                {e.subject}
              </Link>
            ) : (
              <span className="font-mono text-[11.5px] text-ink-3">{e.subject}</span>
            )}
            {showRun && e.run && (
              <span className="truncate text-[11.5px] text-ink-3">
                {runLabel ?? "Run"} <span className="font-mono text-[10.5px] text-ink-4">{e.run.slice(-8)}</span>
              </span>
            )}
          </div>
          {summary && <div className="mt-0.5 line-clamp-2 break-words text-ink-2">{summary}</div>}
        </td>
        <td className="border-b border-line px-3 py-2.5">
          <Hash value={e.hash} n={10} className="text-[11.5px]" />
        </td>
        <td className="border-b border-line px-1 py-2">
          <button
            type="button"
            onClick={onToggle}
            aria-expanded={open}
            aria-label={open ? `Hide entry ${e.seq}` : `Show entry ${e.seq}`}
            className="flex size-7 items-center justify-center rounded-md text-ink-3 hover:bg-paper hover:text-ink"
          >
            {open ? <ChevronDown className="size-4" /> : <ChevronRight className="size-4" />}
          </button>
        </td>
      </tr>
      {open && (
        <tr>
          <td colSpan={7} className="border-b border-line bg-surface-2 px-4 py-3.5">
            <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_minmax(0,420px)]">
              <div className="min-w-0">
                <div className="eyebrow mb-1.5">What was recorded</div>
                {Object.keys(e.detail).length === 0 ? (
                  <p className="text-[12.5px] text-ink-3">Nothing beyond who, what and when.</p>
                ) : (
                  <dl className="grid grid-cols-[minmax(120px,max-content)_minmax(0,1fr)] gap-x-4 gap-y-1 text-[12.5px]">
                    {Object.entries(e.detail).map(([k, v]) => (
                      <Fragment key={k}>
                        <dt className="text-ink-3">{k.replace(/_/g, " ")}</dt>
                        <dd className={cn("min-w-0 break-words text-ink", /sha256|hash|fingerprint/.test(k) && "font-mono text-[11.5px]")}>
                          {text(v) || <span className="text-ink-4">—</span>}
                        </dd>
                      </Fragment>
                    ))}
                  </dl>
                )}
                {href && (
                  <Link href={href} className="mt-3 inline-flex items-center gap-1 text-[12.5px] font-medium text-navy-700 hover:underline">
                    Open it in its run <ArrowRight className="size-3" />
                  </Link>
                )}
              </div>
              <div className="min-w-0 space-y-2 text-[12px]">
                <div className="eyebrow">Its place in the chain</div>
                <Link2Row label="Previous entry's hash" value={e.prev_hash} />
                <Link2Row label="This entry's hash" value={e.hash} />
                <Link2Row label="Signature (HMAC)" value={e.mac} />
                <p className={cn("flex items-start gap-1.5", linked === false ? "text-red-700" : "text-ink-3")}>
                  <Link2 className="mt-0.5 size-3.5 shrink-0" />
                  {linked === null
                    ? "The entry before it is not in this list; the engine's verdict above covers the whole chain."
                    : linked
                      ? `Links to entry #${e.seq - 1}: its hash is the one this entry records.`
                      : `Does not link to entry #${e.seq - 1}: the hashes differ.`}
                </p>
              </div>
            </div>
          </td>
        </tr>
      )}
    </Fragment>
  );
}

function Link2Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-center justify-between gap-3 rounded-md border border-line bg-surface px-2.5 py-1.5">
      <span className="text-ink-3">{label}</span>
      <Hash value={value} n={20} className="text-[11.5px]" />
    </div>
  );
}
