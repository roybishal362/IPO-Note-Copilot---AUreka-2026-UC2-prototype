"use client";

// Gate G2. Three different people sign the same files: the preparer submits them, a checker checks them and an
// approver approves them for the investment committee. Every signature carries the SHA-256 of the set it was shown,
// every file is hashed again before anyone signs, and the engine refuses a later signature from anyone who took part
// in an earlier step.

import { cn } from "cn";
import {
  ArrowRight,
  BadgeCheck,
  Ban,
  Check,
  CircleAlert,
  CircleCheck,
  CircleX,
  Clock3,
  Download,
  FileText,
  Lock,
  PenLine,
  ShieldAlert,
  ShieldCheck,
  Undo2,
} from "lucide-react";
import Link from "next/link";
import { Fragment, useMemo, useState, type ReactNode } from "react";

import { FileIcon, fileKind, sortFiles } from "@/components/files";
import { ChoiceList, Rationale, rationaleOk, type Choice } from "@/components/forms";
import { EmptyState, ErrorPanel, Hash, Initials, Loading, PageHeader, Panel, Pill, Spinner, TONE } from "@/components/kit";
import { SectionRow, Th } from "@/components/table-kit";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { fileUrl } from "@/lib/api";
import { bytes, clock, dateTime, indian, plural } from "@/lib/format";
import { useCompliance, useEntries, useFindings, useNames, usePersonas, useVersions, useView } from "@/lib/hooks";
import { auditAction, COMPLIANCE, OUTCOME, ROLE, SEVERITY, SIGN_STEPS, stageIndex, STEP_WORD, type Tone } from "@/lib/labels";
import { useSession } from "@/lib/session";
import type { AuditEntry, Bundle, G2View, Persona, ReturnRecord, RunStatus, Severity } from "@/lib/types";
import { useGate } from "@/lib/use-gate";
import { runHref, useRunId } from "@/lib/use-run-id";

type StepDef = (typeof SIGN_STEPS)[number];
type StepKey = StepDef["step"];
type Gate = ReturnType<typeof useGate<"G2">>;

/** What each step asks of its signer, and the words for each way of answering it. */
const WORDS: Record<
  StepKey,
  {
    heading: (n: number) => string;
    guide: string;
    pass: string;
    passLabel: string;
    passHelp: (n: number) => string;
    back: string;
    backHelp: (n: number) => string;
    attest: (n: number) => string;
    button: (n: number) => string;
    backButton: string;
    done: string;
    backDone: string;
    job: string;
  }
> = {
  submit: {
    heading: (n) => `Submit version ${n} for checking`,
    guide:
      "Read the note and the working as written. Submitting signs these exact files; if anything needs correcting, take the run back to gate G1 instead.",
    pass: "submit",
    passLabel: "Submit for checking",
    passHelp: (n) => `Version ${n} goes to a checker with your signature. You cannot check or approve it yourself.`,
    back: "Take it back to gate G1",
    backHelp: (n) => `Re-open the review to correct something. Nothing is signed; the next files are written as version ${n + 1}.`,
    attest: (n) => `I prepared version ${n}, and these are the files the checker is to check.`,
    button: (n) => `Submit version ${n}`,
    backButton: "Take back to G1",
    done: "Submitted for checking",
    backDone: "Taken back to gate G1",
    job: "Recording the submission",
  },
  check: {
    heading: (n) => `Check version ${n}`,
    guide:
      "Compare the note with the working, and open the source behind any figure you doubt. Pass it with your signature, or return it to the preparer with the reason.",
    pass: "pass",
    passLabel: "Passes the check",
    passHelp: () => "It goes to the approver with your signature.",
    back: "Return to the preparer",
    backHelp: (n) =>
      `Back to gate G1 with your reason. The preparer's signature lapses; the next files are written as version ${n + 1} and signed afresh.`,
    attest: () => "I checked the note and the working against the source documents, and the figures hold.",
    button: () => "Sign as checked",
    backButton: "Return to the preparer",
    done: "Signed as checked. It goes to the approver.",
    backDone: "Returned to the preparer",
    job: "Recording the check",
  },
  approve: {
    heading: (n) => `Approve version ${n} for the committee`,
    guide:
      "The preparer and the checker have signed these files. Approving closes the run and the files become its record; returning sends it back to gate G1 with your reason.",
    pass: "approve",
    passLabel: "Approve for the committee",
    passHelp: (n) => `Closes the run. Version ${n} goes to the investment committee as it stands.`,
    back: "Return to the preparer",
    backHelp: (n) =>
      `Back to gate G1 with your reason. Both signatures lapse; the next files are written as version ${n + 1} and signed afresh.`,
    attest: (n) => `I approve version ${n} of the note and the working for the investment committee.`,
    button: (n) => `Approve version ${n}`,
    backButton: "Return to the preparer",
    done: "Approved for the investment committee",
    backDone: "Returned to the preparer",
    job: "Recording the approval",
  },
};

const SIGN_ACTIONS = new Set(["signoff_prepared", "signoff_checked", "signoff_approved", "signoff_rejected", "version_rendered", "file_downloaded"]);

/** Who on this desk may sign a step: the step's role, less anyone the engine bars from it. */
function eligible(personas: Persona[] | undefined, def: StepDef, v: G2View): string[] {
  const barred = def.step === "check" ? v.barred_from_checking : def.step === "approve" ? v.barred_from_approving : [];
  return (personas ?? []).filter((p) => p.roles.includes(def.role) && !barred.includes(p.user_id)).map((p) => p.user_id);
}

function barredFor(def: StepDef, v: G2View): string[] {
  return def.step === "check" ? v.barred_from_checking : def.step === "approve" ? v.barred_from_approving : [];
}

function names(ids: string[], name: (id: string) => string) {
  const list = ids.map(name);
  return list.length <= 1 ? (list[0] ?? "—") : `${list.slice(0, -1).join(", ")} and ${list.at(-1)}`;
}

// ------------------------------------------------------------------------------------------------ the screen

export function SignoffScreen() {
  const runId = useRunId();
  const gate = useGate(runId, "G2", ["preparer", "checker", "approver"]);
  const s = gate.status;
  const approved = s?.status === "approved";
  const final = useView(runId, approved); // once approved, the engine still shows the package it closed on
  const versions = useVersions(runId);
  const entries = useEntries(runId);

  if (gate.statusQuery.error) return <ErrorPanel error={gate.statusQuery.error} />;
  if (!s) return <Loading label="Loading the run" />;

  const at = approved ? 7 : stageIndex(s.stage);
  // only a run at G2 (or closed) has a sign-off to show; a G2 screen kept in memory from before a return is not one
  const v = approved
    ? final.data?.gate === "G2"
      ? (final.data as G2View)
      : null
    : at === 6
      ? gate.view
      : null;
  const all = versions.data?.versions ?? [];
  const returns = (v?.returns ?? s.returns ?? []) as ReturnRecord[];

  if (!v) {
    const loading = (approved && final.isLoading) || (gate.here && gate.viewQuery.isLoading);
    if (loading) return <Loading label="Loading the sign-off" />;
    const error = approved ? final.error : gate.here ? gate.viewQuery.error : null;
    if (error) return <ErrorPanel error={error} />;
    return <NotYet s={s} at={at} versions={all} returns={returns} />;
  }

  const def = approved ? null : (SIGN_STEPS.find((x) => x.step === v.step) ?? SIGN_STEPS[0]);
  const trail = entries.data ?? [];

  return (
    <>
      <PageHeader
        eyebrow={
          <span className="flex items-center gap-2">
            Gate G2 · Maker, checker, approver
            {approved ? (
              <Pill tone="green">Approved</Pill>
            ) : (
              <Pill tone="amber" live={!gate.busy}>
                {def?.title === "Prepared" ? "Preparer to submit" : def?.title === "Checked" ? "Checker to sign" : "Approver to sign"}
              </Pill>
            )}
          </span>
        }
        title={`Sign-off of version ${v.bundle.version}`}
        description="Three different people sign the same files. Every signature carries the SHA-256 of the set, so the approver approves exactly the files the checker checked."
        actions={
          <Button variant="outline" asChild>
            <Link href={runHref(runId, "/note")}>
              <FileText /> IC note
            </Link>
          </Button>
        }
      />
      {approved && <Approved runId={runId} v={v} />}
      <Rail v={v} approved={approved} entries={trail} />
      <div className="mt-5 grid items-start gap-5 xl:grid-cols-[minmax(0,1fr)_340px]">
        <div className="min-w-0 space-y-5">
          {def && <Act key={v.token} runId={runId} v={v} def={def} gate={gate} />}
          <Judgements runId={runId} v={v} entries={trail} />
          <Files runId={runId} v={v} />
          <Versions versions={all} returns={returns} current={v.bundle.version} approved={approved} />
        </div>
        <aside className="min-w-0 space-y-5">
          <Duties v={v} />
          <TrailCard v={v} entries={trail} loading={entries.isLoading} />
        </aside>
      </div>
    </>
  );
}

// ------------------------------------------------------------------------------------------------ before G2

function NotYet({ s, at, versions, returns }: { s: RunStatus; at: number; versions: Bundle[]; returns: ReturnRecord[] }) {
  const name = useNames();
  const last = returns.at(-1);
  const stopped = s.status === "failed" || s.status === "stalled";
  const writing = s.status === "running" && at >= 4 && at <= 6;
  return (
    <>
      <PageHeader eyebrow="Gate G2 · Maker, checker, approver" title="Sign-off" />
      {last && at < 6 && (
        <section className="mb-5 flex items-start gap-3 rounded-xl border border-red-200 bg-red-50/60 px-5 py-4 shadow-card">
          <Undo2 className="mt-0.5 size-5 shrink-0 text-red-700" />
          <div className="min-w-0">
            <div className="eyebrow mb-1 text-red-800">Returned</div>
            <h2 className="text-[15px] font-semibold text-ink">
              Version {last.version} was returned at the {STEP_WORD[last.step ?? ""] ?? last.step} by {name(last.by)}
            </h2>
            <p className="mt-1 break-words text-[13px] text-ink-2">“{last.reason}”</p>
            <p className="mt-1.5 text-[12.5px] text-ink-3">
              {dateTime(last.at)}. The preparer re-opens the review at gate G1; completing it writes version{" "}
              {(last.version ?? 0) + 1}, and the three signatures start again.
            </p>
          </div>
        </section>
      )}
      <div className="panel">
        <EmptyState
          icon={writing ? <Spinner className="size-5" /> : <Lock className="size-5" />}
          title={
            writing
              ? `Writing version ${s.version + 1}`
              : stopped
                ? "The run stopped before sign-off"
                : last
                  ? `Sign-off opens again when version ${(last.version ?? 0) + 1} is written`
                  : "Sign-off opens when the note is written"
          }
          action={
            !writing && (
              <Button asChild variant="outline">
                <Link href={runHref(s.run_id, stopped ? "" : at >= 4 ? "/findings" : "")}>
                  {stopped ? "Open the overview" : at >= 4 ? "Open the findings" : "Open the overview"} <ArrowRight />
                </Link>
              </Button>
            )
          }
        >
          {writing
            ? "The engine is writing the note, the working and the exception report. This page updates by itself."
            : stopped
              ? "Resume it from the overview; it carries on from the last step that finished."
              : "When the review is completed at gate G1, the engine writes the note, the working and the exception report as a numbered version. The preparer submits them here, a checker checks them and an approver approves them, three different people."}
        </EmptyState>
      </div>
      {versions.length > 0 && (
        <div className="mt-5">
          <Versions versions={versions} returns={returns} current={null} approved={false} />
        </div>
      )}
    </>
  );
}

// ------------------------------------------------------------------------------------------------ the signatures

function Rail({ v, approved, entries }: { v: G2View; approved: boolean; entries: AuditEntry[] }) {
  const name = useNames();
  const personas = usePersonas();
  const now = approved ? SIGN_STEPS.length : SIGN_STEPS.findIndex((x) => x.step === v.step);
  return (
    <section aria-label="Signatures" className="panel grid grid-cols-1 divide-y divide-line overflow-hidden md:grid-cols-3 md:divide-x md:divide-y-0">
      {SIGN_STEPS.map((st, i) => {
        const sig = v.signoff[st.signed];
        const state = sig ? "signed" : i === now ? "now" : "later";
        const entry = sig
          ? entries.findLast(
              (e) => e.action === `signoff_${st.signed}` && e.actor === sig.by && e.detail.bundle_sha256 === sig.bundle_sha256,
            )
          : undefined;
        const can = state === "now" ? eligible(personas.data?.personas, st, v) : [];
        return (
          <div key={st.step} className="relative min-w-0 px-5 pb-4 pt-[18px]">
            <span
              aria-hidden
              className={cn("absolute inset-x-0 top-0 h-[3px]", state === "signed" ? "bg-teal-600" : state === "now" ? "bg-amber-500" : "bg-transparent")}
            />
            <div className="flex items-start gap-3">
              <span
                className={cn(
                  "flex size-7 shrink-0 items-center justify-center rounded-full text-[12px] font-semibold",
                  state === "signed" && "bg-teal-600 text-white",
                  state === "now" && "bg-amber-500 text-white",
                  state === "later" && "bg-paper text-ink-4 ring-1 ring-inset ring-line-2",
                )}
              >
                {state === "signed" ? <Check className="size-4" strokeWidth={3} /> : i + 1}
              </span>
              <div className="min-w-0 flex-1">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[14px] font-semibold text-ink">{st.title}</span>
                  {state === "signed" ? (
                    <Pill tone="green">Signed</Pill>
                  ) : state === "now" ? (
                    <Pill tone="amber" live>
                      Waiting now
                    </Pill>
                  ) : (
                    <Pill tone="muted" dot={false}>
                      Not yet
                    </Pill>
                  )}
                </div>
                <div className="text-[12px] text-ink-3">{st.who}</div>
              </div>
            </div>
            <div className="mt-3.5 pl-10">
              {sig ? (
                <>
                  <div className="flex items-center gap-2.5">
                    <Initials name={name(sig.by)} />
                    <div className="min-w-0">
                      <div className="truncate text-[13px] font-medium text-ink">{name(sig.by)}</div>
                      <div className="num text-[11.5px] text-ink-3">{dateTime(sig.at)}</div>
                    </div>
                  </div>
                  {sig.comment ? (
                    <p className="mt-2.5 break-words border-l-2 border-line-2 pl-2.5 text-[12.5px] leading-snug text-ink-2">
                      “{sig.comment}”
                    </p>
                  ) : (
                    <p className="mt-2.5 text-[12px] text-ink-4">No comment.</p>
                  )}
                  <div className="mt-2.5 flex flex-wrap items-center gap-x-1.5 gap-y-1 text-[11.5px] text-ink-3">
                    {sig.bundle_sha256 === v.bundle.sha256 ? (
                      <ShieldCheck className="size-3.5 text-teal-600" aria-hidden />
                    ) : (
                      <ShieldAlert className="size-3.5 text-red-600" aria-hidden />
                    )}
                    <span>Signed set</span>
                    <Hash value={sig.bundle_sha256} n={10} />
                    {entry && (
                      <span>
                        · trail entry <span className="num text-ink-2">{entry.seq}</span>
                      </span>
                    )}
                  </div>
                </>
              ) : state === "now" ? (
                <>
                  <p className="text-[12.5px] text-ink-2">
                    Waiting for {st.step === "submit" ? "the preparer to submit it" : `${st.step === "check" ? "a checker" : "an approver"} to sign`}.
                  </p>
                  <p className="mt-1 text-[12px] text-ink-3">
                    {personas.data ? (
                      can.length ? (
                        <>May sign: {names(can, name)}</>
                      ) : (
                        <span className="text-red-700">
                          Nobody on this desk may sign it: everyone with the {ROLE[st.role].label.toLowerCase()} role took part in an
                          earlier step.
                        </span>
                      )
                    ) : (
                      " "
                    )}
                  </p>
                </>
              ) : (
                <p className="text-[12.5px] text-ink-4">
                  {i === 1 ? "Opens when the preparer has submitted." : "Opens when the checker has signed."}
                </p>
              )}
            </div>
          </div>
        );
      })}
    </section>
  );
}

function Approved({ runId, v }: { runId: string; v: G2View }) {
  const name = useNames();
  const sig = v.signoff;
  const files = sortFiles(v.bundle.files).filter((f) => fileKind(f.name).group === "committee");
  const note = files.find((f) => f.name.toLowerCase().startsWith("ic_note_"));
  const working = files.find((f) => f.name.toLowerCase().startsWith("ipo_working_"));
  return (
    <section className="mb-5 flex flex-wrap items-start gap-4 rounded-xl border border-green-200 bg-gradient-to-b from-green-50/80 to-surface px-5 py-4 shadow-card">
      <BadgeCheck className="mt-0.5 size-6 shrink-0 text-green-700" />
      <div className="min-w-0 flex-1">
        <div className="eyebrow mb-1 text-green-800">Run closed</div>
        <h2 className="text-[16px] font-semibold leading-snug text-ink">
          Version {v.bundle.version} is approved for the investment committee
        </h2>
        <p className="mt-1 text-[13px] text-ink-2">
          Approved by {name(sig.approved?.by)} on {dateTime(sig.approved?.at)}. Prepared by {name(sig.prepared?.by)} and checked
          by {name(sig.checked?.by)}. Nothing in this run can change now; these files are its record.
        </p>
      </div>
      <div className="flex shrink-0 flex-wrap gap-2">
        {note && (
          <Button asChild>
            <a href={fileUrl(runId, v.bundle.version, note.name)} download={note.name}>
              <Download /> IC note
            </a>
          </Button>
        )}
        {working && (
          <Button variant="outline" asChild>
            <a href={fileUrl(runId, v.bundle.version, working.name)} download={working.name}>
              <Download /> Working
            </a>
          </Button>
        )}
      </div>
    </section>
  );
}

// ------------------------------------------------------------------------------------------------ the step

type Check = { ok: boolean; title: string; detail: ReactNode; blocks: boolean };

function Act({ runId, v, def, gate }: { runId: string; v: G2View; def: StepDef; gate: Gate }) {
  const { user } = useSession();
  const name = useNames();
  const personas = usePersonas();
  const w = WORDS[def.step];
  const b = v.bundle;
  const n = b.version;
  const mine = !!user && user.roles.includes(def.role);
  const barred = !!user && barredFor(def, v).includes(user.user_id);
  const checker = v.signoff.checked?.by;

  const checks: Check[] = [
    {
      ok: v.files_intact,
      title: v.files_intact ? `All ${b.files.length} files unchanged` : "A file has changed",
      detail: v.files_intact
        ? "Hashed again just now; each matches the hash recorded when it was written."
        : `${v.files_problem ?? "A file no longer matches"}. Return the run so the files are written again.`,
      blocks: true,
    },
    {
      ok: b.can_approve,
      title: b.open_critical ? `${plural(b.open_critical, "critical finding")} open` : "No critical finding open",
      detail: b.open_findings
        ? `${plural(b.open_findings, "finding")} stay open in the exception report; none is critical.`
        : "Every finding was settled at gate G1.",
      blocks: def.step !== "check",
    },
    {
      ok: v.ledger.ok,
      title: v.ledger.ok ? "Audit trail verifies" : "Audit trail does not verify",
      detail: v.ledger.ok
        ? `${indian(v.ledger.entries)} entries; ${v.ledger.text.includes("NOT checked") ? "the chain holds, signatures not checked (no key)" : "the chain and every signature check out"}.`
        : v.ledger.text,
      blocks: def.step === "approve",
    },
  ];
  if (def.step !== "submit")
    checks.push({
      ok: !barred,
      title: barred ? "You took part in an earlier step" : "No part in an earlier step",
      detail: barred
        ? "The engine refuses this signature from you."
        : `Prepared by ${names(v.makers, name)}${checker && def.step === "approve" ? `; checked by ${name(checker)}` : ""}.`,
      blocks: true,
    });
  const blockers = checks.filter((c) => c.blocks && !c.ok);

  const [verdict, setVerdict] = useState<string>(blockers.length ? "return" : w.pass);
  const [comment, setComment] = useState("");
  const [sure, setSure] = useState(false);
  const returning = verdict === "return";
  const length = comment.trim().length;
  const live = gate.canAct && mine && !barred;
  const canSign = live && !blockers.length && sure && (length === 0 || length >= 10);
  const canReturn = live && rationaleOk(comment);

  const rejected = v.rejection && typeof v.rejection.message === "string" ? v.rejection : null;
  const can = eligible(personas.data?.personas, def, v);

  // somebody else's turn, or a step this person may not sign
  if (!mine || barred) {
    const auditor = !!user && user.roles.length === 1 && user.roles[0] === "auditor";
    return (
      <section className="panel flex items-start gap-3.5 px-5 py-4">
        <span className="mt-0.5">{barred ? <Lock className="size-5 text-ink-3" /> : <Clock3 className="size-5 text-ink-3" />}</span>
        <div className="min-w-0">
          <div className="eyebrow mb-1">{barred ? "Not yours to sign" : `Waiting for the ${def.role === "preparer" ? "preparer" : def.role}`}</div>
          <h2 className="text-[15px] font-semibold text-ink">{w.heading(n)}</h2>
          <p className="mt-1 text-[13px] text-ink-2">
            {barred
              ? v.makers.includes(user!.user_id)
                ? "You decided findings, entered inputs or submitted this version, so a different person must sign this step. The engine refuses it from you, whatever your role."
                : "You checked this version, so a different person must approve it. The engine refuses it from you, whatever your role."
              : auditor
                ? "You are signed in as internal audit: you can read everything here and sign nothing."
                : `You are signed in as ${name(user?.user_id)} (${(user?.roles ?? []).map((r) => ROLE[r]?.label ?? r).join(", ")}). This step needs the ${ROLE[def.role].label.toLowerCase()} role.`}
          </p>
          <p className="mt-1.5 text-[12.5px] text-ink-3">
            {can.length ? <>May sign it: {names(can, name)}.</> : personas.data ? <>Nobody on this desk may sign it.</> : null}
          </p>
        </div>
      </section>
    );
  }

  const choices: Choice<string>[] = [
    { value: w.pass, label: w.passLabel, help: w.passHelp(n), tone: "green", disabled: blockers.length > 0 },
    { value: "return", label: w.back, help: w.backHelp(n), tone: "red" },
  ];

  function answer() {
    gate.send(
      { kind: `g2.${def.step}`, bundle_sha256: b.sha256, verdict, comment: comment.trim() || null },
      returning ? w.backDone : w.done,
    );
  }

  return (
    <section className="rounded-xl border border-amber-200 bg-gradient-to-b from-amber-50/70 to-surface px-5 py-4 shadow-card">
      <div className="eyebrow mb-1 text-amber-700">Your turn · {ROLE[def.role].label}</div>
      <h2 className="text-[16px] font-semibold leading-snug text-ink">{w.heading(n)}</h2>
      <p className="mt-1 max-w-[80ch] text-[13px] text-ink-2">{w.guide}</p>
      <nav aria-label="Read before signing" className="mt-2.5 flex flex-wrap items-center gap-x-4 gap-y-1 text-[12.5px]">
        <span className="text-ink-3">Read first:</span>
        {(
          [
            ["/note", "The IC note"],
            ["/working", "The working"],
            ["/findings", "The findings"],
            ["/compliance", "Compliance"],
          ] as const
        ).map(([href, label]) => (
          <Link key={href} href={runHref(runId, href)} className="inline-flex items-center gap-1 font-medium text-navy-700 hover:text-navy-900 hover:underline">
            {label} <ArrowRight className="size-3" />
          </Link>
        ))}
      </nav>

      {gate.busy && (
        <div className="mt-3 flex items-center gap-2 rounded-md border border-navy-200 bg-navy-50 px-3 py-2 text-[12.5px] text-navy-800">
          <Spinner className="text-navy-700" /> {w.job}…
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

      <ul className={cn("mt-4 grid gap-2 sm:grid-cols-2", checks.length === 3 && "lg:grid-cols-3")} aria-label="Before signing">
        {checks.map((c) => (
          <li key={c.title} className="flex items-start gap-2.5 rounded-lg border border-line bg-surface px-3 py-2.5">
            {c.ok ? (
              <CircleCheck className="mt-0.5 size-4 shrink-0 text-green-700" aria-label="Holds" />
            ) : c.blocks ? (
              <CircleX className="mt-0.5 size-4 shrink-0 text-red-600" aria-label="Stops the signature" />
            ) : (
              <CircleAlert className="mt-0.5 size-4 shrink-0 text-amber-600" aria-label="For information" />
            )}
            <div className="min-w-0">
              <div className={cn("text-[12.5px] font-medium", c.ok ? "text-ink" : c.blocks ? "text-red-800" : "text-amber-900")}>{c.title}</div>
              <div className="text-[11.5px] leading-snug text-ink-3">{c.detail}</div>
            </div>
          </li>
        ))}
      </ul>

      <div className="mt-4">
        <ChoiceList value={verdict} onChange={setVerdict} choices={choices} columns={2} />
      </div>

      <div className="mt-4">
        <Rationale
          value={comment}
          onChange={setComment}
          max={1000}
          optional={!returning}
          label={returning ? "Reason for returning" : "Comment"}
          placeholder={
            returning
              ? "e.g. The anchor book in the working does not match the allocation letter for two investors; re-read both before the note goes out."
              : def.step === "submit"
                ? "e.g. Version written after the application amount was confirmed with the desk."
                : def.step === "check"
                  ? "e.g. Issue size, valuation and the bank's limits agree with the RHP and the exposure report."
                  : "e.g. Approved within the CFO's delegation, subject to the listing condition in the note."
          }
          help={
            returning
              ? "The preparer sees it, and it goes into the audit trail with your name."
              : "If you add one, it is shown with your signature and kept in the audit trail."
          }
        />
      </div>

      {!returning && (
        <label className="mt-3 flex items-start gap-2.5 text-[13px] text-ink-2">
          <input
            type="checkbox"
            checked={sure}
            onChange={(x) => setSure(x.target.checked)}
            disabled={blockers.length > 0}
            className="mt-0.5 size-4 accent-navy-800"
          />
          {w.attest(n)}
        </label>
      )}

      <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-amber-200/70 pt-3.5">
        <p className="flex flex-wrap items-center gap-1 text-[11.5px] text-ink-3">
          {returning ? (
            "Nothing is signed. The run goes back to gate G1 and the reason is kept in the audit trail."
          ) : (
            <>
              Your signature carries set <Hash value={b.sha256} n={12} /> and is written to the audit trail.
            </>
          )}
        </p>
        <Button variant={returning ? "destructive" : "default"} disabled={!(returning ? canReturn : canSign)} onClick={answer}>
          {gate.sending ? <Spinner className="text-white" /> : returning ? <Undo2 /> : <PenLine />}
          {returning ? w.backButton : w.button(n)}
        </Button>
      </div>
    </section>
  );
}

// ------------------------------------------------------------------------------------------------ the judgements

const SEVERITY_ORDER: Severity[] = ["critical", "major", "minor", "info"];

interface Judgement {
  key: string;
  label: string;
  tone: Tone;
  title: string;
  by: string;
  at: string;
  why: string;
  href: string;
}

/** What people decided at G1 that these figures rest on, in their own words: the signers sign these too. */
function Judgements({ runId, v, entries }: { runId: string; v: G2View; entries: AuditEntry[] }) {
  const name = useNames();
  const findings = useFindings(runId);
  const compliance = useCompliance(runId);
  const n = v.bundle.version;
  const rows = useMemo(() => {
    const list: Judgement[] = [];
    const tests = compliance.data?.tests ?? [];
    // a judgement on a rule also settles the rule's finding; it is listed once, as the judgement
    const judgedIds = new Set(tests.filter((x) => x.decision).map((x) => x.test_id));
    const ex = [...(findings.data?.exceptions ?? [])].sort(
      (a, b) => SEVERITY_ORDER.indexOf(a.severity) - SEVERITY_ORDER.indexOf(b.severity),
    );
    for (const e of ex) {
      const r = e.resolution;
      if (!r || r.kind === "acknowledged") continue;
      if (e.code === "manual_review" && judgedIds.has(e.subject)) continue;
      const deviation = r.kind === "accepted" && e.code === "breach";
      list.push({
        key: e.exception_id,
        label: r.kind === "selected_value" ? "Value chosen" : deviation ? "Deviation accepted" : `Accepted · ${SEVERITY[e.severity].label.toLowerCase()}`,
        tone: r.kind === "selected_value" ? "navy" : deviation ? "red" : SEVERITY[e.severity].tone,
        title: e.title,
        by: r.resolved_by,
        at: r.resolved_at,
        why: r.kind === "selected_value" && r.selected_value ? `${r.selected_value}. ${r.rationale}` : r.rationale,
        href: runHref(runId, `/findings?id=${encodeURIComponent(e.exception_id)}`),
      });
    }
    for (const test of tests) {
      const d = test.decision;
      if (!d) continue;
      const c = COMPLIANCE[d.status] ?? { label: d.status, tone: "neutral" as Tone };
      list.push({
        key: test.test_id,
        label: `Judged ${c.label.toLowerCase()}`,
        tone: c.tone,
        title: test.title,
        by: d.decided_by,
        at: d.decided_at,
        why: d.rationale,
        href: runHref(runId, `/compliance?test=${encodeURIComponent(test.test_id)}`),
      });
    }
    return list;
  }, [findings.data, compliance.data, runId]);

  // why the majors left open stay open: the note given when the review that wrote this version was completed
  const written = entries.findLast((e) => e.action === "version_rendered" && e.detail.version === n);
  const closed = written ? entries.findLast((e) => e.action === "gate_completed" && e.subject === "G1" && e.seq < written.seq) : undefined;
  const closingNote = closed && typeof closed.detail.note === "string" && closed.detail.note ? closed.detail.note : null;
  const openMajor = closed && typeof closed.detail.open_major === "number" ? closed.detail.open_major : null;

  const loading = findings.isLoading || compliance.isLoading;
  const error = findings.error ?? compliance.error;
  const deviations = rows.filter((r) => r.label === "Deviation accepted").length;
  const judged = rows.filter((r) => r.label.startsWith("Judged")).length;
  return (
    <Panel
      title={`The judgements behind version ${n}`}
      description="What people decided at gate G1 that these figures rest on, in their own words. A signature here covers them too."
      bodyClassName="p-0"
    >
      {loading && <Loading />}
      {error ? <ErrorPanel className="m-3" error={error} /> : null}
      {!loading && !error && (
        <>
          <div className="grid grid-cols-2 divide-x divide-y divide-line border-b border-line sm:grid-cols-4 sm:divide-y-0">
            {(
              [
                ["Deviations accepted", deviations, deviations ? "text-red-800" : "text-ink"],
                ["Judgements on rules", judged, "text-ink"],
                ["Other decisions", rows.length - deviations - judged, "text-ink"],
                ["Findings left open", v.bundle.open_findings, "text-ink"],
              ] as const
            ).map(([label, count, tone]) => (
              <div key={label} className="px-4 py-2.5">
                <div className="eyebrow">{label}</div>
                <div className={cn("num mt-0.5 text-[18px] font-semibold leading-tight", tone)}>{indian(count)}</div>
              </div>
            ))}
          </div>
          {rows.length === 0 && <p className="px-4 py-3 text-[12.5px] text-ink-3">No finding or rule needed a person&apos;s decision.</p>}
          <ul className="divide-y divide-line">
            {rows.map((r) => (
              <li key={r.key}>
                <Link href={r.href} className="group grid grid-cols-[150px_minmax(0,1fr)_16px] gap-x-3 px-4 py-2.5 hover:bg-surface-2">
                  <span className="pt-px">
                    <Pill tone={r.tone}>{r.label}</Pill>
                  </span>
                  <span className="min-w-0">
                    <span className="block text-[13px] font-medium text-ink">{r.title}</span>
                    <span className="mt-0.5 block break-words text-[12.5px] leading-snug text-ink-2">“{r.why}”</span>
                    <span className="mt-0.5 block text-[11.5px] text-ink-3">
                      {name(r.by)} · {dateTime(r.at)}
                    </span>
                  </span>
                  <ArrowRight className="mt-1 size-3.5 text-ink-4 opacity-0 group-hover:opacity-100" />
                </Link>
              </li>
            ))}
          </ul>
          {closingNote && (
            <div className="border-t border-line bg-surface-2 px-4 py-2.5 text-[12.5px] text-ink-2">
              <span className="font-medium text-ink">
                Why {openMajor ? plural(openMajor, "major finding") : "the findings"} stay open
              </span>
              <span className="text-ink-3">
                {" "}
                · {name(closed?.actor)}, {dateTime(closed?.at)}
              </span>
              <p className="mt-0.5 break-words">“{closingNote}”</p>
            </div>
          )}
        </>
      )}
    </Panel>
  );
}

// ------------------------------------------------------------------------------------------------ the files

function Files({ runId, v }: { runId: string; v: G2View }) {
  const b = v.bundle;
  const files = sortFiles(b.files);
  const groups: [string, typeof files][] = [
    ["For the committee", files.filter((f) => fileKind(f.name).group === "committee")],
    ["Machine-readable record", files.filter((f) => fileKind(f.name).group === "record")],
  ];
  const outcome = OUTCOME[b.policy_outcome] ?? { label: b.policy_outcome, tone: "neutral" as Tone };
  return (
    <section className="panel overflow-clip">
      <header className="flex flex-wrap items-start justify-between gap-3 border-b border-line px-4 py-3">
        <div className="min-w-0">
          <h2 className="text-[13.5px] font-semibold text-ink">What is signed: the files of version {b.version}</h2>
          <p className="mt-0.5 text-[12.5px] text-ink-3">
            {plural(b.files.length, "file")} written {dateTime(b.rendered_at)}. Each signature names this exact set.
          </p>
        </div>
        <Tooltip>
          <TooltipTrigger asChild>
            <span>
              {v.files_intact ? (
                <Pill tone="green">Unchanged since written</Pill>
              ) : (
                <Pill tone="red">Changed since written</Pill>
              )}
            </span>
          </TooltipTrigger>
          <TooltipContent className="max-w-72">
            {v.files_intact
              ? "Every file was hashed again when this page was loaded, and each matches the SHA-256 recorded when it was written."
              : v.files_problem}
          </TooltipContent>
        </Tooltip>
      </header>
      <div className="grid grid-cols-1 divide-y divide-line border-b border-line sm:grid-cols-2 sm:divide-y-0 xl:grid-cols-[1.1fr_1fr_1fr_1.2fr] xl:divide-x">
        <Cell label="Policy outcome">
          <Pill tone={outcome.tone}>{outcome.label}</Pill>
        </Cell>
        <Cell label="Findings">
          <div className={cn("font-medium", b.open_critical ? "text-red-800" : "text-ink")}>
            {b.open_findings ? `${indian(b.open_findings)} open` : "None open"}, {b.open_critical ? `${indian(b.open_critical)} critical` : "none critical"}
          </div>
        </Cell>
        <Cell label="Figures">
          <div className="flex items-center gap-1 text-ink">
            Result <Hash value={b.fingerprint} n={12} />
          </div>
        </Cell>
        <Cell label="Audit stamp on the note">
          {b.trail ? (
            <div className={cn("flex flex-wrap items-center gap-1", b.trail.intact ? "text-ink" : "text-red-800")}>
              {b.trail.intact ? <ShieldCheck className="size-3.5 text-teal-600" /> : <ShieldAlert className="size-3.5" />}
              Entry {indian(b.trail.entries)}, head <Hash value={b.trail.head} n={10} />
            </div>
          ) : (
            <div className="text-ink-3">No stamp</div>
          )}
        </Cell>
      </div>
      <table className="w-full table-fixed text-[12.5px]">
        <colgroup>
          <col />
          <col className="w-[84px]" />
          <col className="w-[190px]" />
          <col className="w-[52px]" />
        </colgroup>
        <thead>
          <tr>
            <Th>File</Th>
            <Th className="text-right">Size</Th>
            <Th>SHA-256</Th>
            <Th>
              <span className="sr-only">Download</span>
            </Th>
          </tr>
        </thead>
        <tbody>
          {groups
            .filter(([, fs]) => fs.length)
            .map(([label, fs]) => (
              <Fragment key={label}>
                <SectionRow cols={4}>{label}</SectionRow>
                {fs.map((f) => (
                  <tr key={f.name} className="border-b border-line last:border-0 hover:bg-surface-2">
                    <td className="px-3 py-2">
                      <div className="flex min-w-0 items-center gap-2.5 [&>svg]:size-4 [&>svg]:shrink-0">
                        <FileIcon name={f.name} />
                        <div className="min-w-0">
                          <div className="truncate font-medium text-ink">{fileKind(f.name).label}</div>
                          <div className="truncate font-mono text-[11px] text-ink-4" title={f.name}>
                            {f.name}
                          </div>
                        </div>
                      </div>
                    </td>
                    <td className="num whitespace-nowrap px-3 py-2 text-right text-ink-3">{bytes(f.bytes)}</td>
                    <td className="px-2 py-2">
                      <Hash value={f.sha256} n={16} />
                    </td>
                    <td className="px-2 py-2 text-right">
                      <Button variant="ghost" size="icon" className="size-8" asChild>
                        <a href={fileUrl(runId, b.version, f.name)} download={f.name} aria-label={`Download ${f.name}`}>
                          <Download />
                        </a>
                      </Button>
                    </td>
                  </tr>
                ))}
              </Fragment>
            ))}
        </tbody>
      </table>
      <footer className="flex flex-wrap items-center gap-x-1.5 gap-y-1 border-t border-line bg-surface-2 px-4 py-2.5 text-[11.5px] text-ink-3">
        <span className="font-medium text-ink-2">Set SHA-256</span>
        <Hash value={b.sha256} n={20} />
        <span>is the hash of every file&apos;s name and SHA-256, in order. Each signature carries it, and a file is served only while its own hash still matches.</span>
      </footer>
    </section>
  );
}

function Cell({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="min-w-0 px-4 py-2.5 text-[12.5px]">
      <div className="eyebrow mb-1">{label}</div>
      {children}
    </div>
  );
}

// ------------------------------------------------------------------------------------------------ versions

function Versions({
  versions,
  returns,
  current,
  approved,
}: {
  versions: Bundle[];
  returns: ReturnRecord[];
  current: number | null;
  approved: boolean;
}) {
  const name = useNames();
  const list = useMemo(() => [...versions].sort((a, b) => b.version - a.version), [versions]);
  if (!list.length) return null;
  return (
    <Panel
      title="Versions"
      description={
        list.length === 1 ? "One version written for this run so far." : `${list.length} versions written; each earlier one stays exactly as it was.`
      }
      bodyClassName="p-0"
    >
      <ol className="divide-y divide-line">
        {list.map((b) => {
          const back = returns.filter((r) => r.version === b.version);
          const isCurrent = current !== null && b.version === current;
          const [label, tone]: [string, Tone] = isCurrent
            ? approved
              ? ["Approved", "green"]
              : ["In sign-off", "amber"]
            : back.length
              ? ["Returned", "red"]
              : ["Superseded", "muted"];
          return (
            <li key={b.version} className="px-4 py-3">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                <span className="text-[13px] font-semibold text-ink">Version {b.version}</span>
                <Pill tone={tone}>{label}</Pill>
                <span className="text-[12px] text-ink-3">
                  written {dateTime(b.rendered_at)} · {plural(b.files.length, "file")} · {b.open_findings ? `${indian(b.open_findings)} open findings` : "no open findings"}
                </span>
                <span className="ml-auto flex items-center gap-1 text-[11.5px] text-ink-4">
                  set <Hash value={b.sha256} n={12} />
                </span>
              </div>
              {back.map((r, i) => (
                <div key={i} className="mt-2 flex gap-2 rounded-md border border-red-200 bg-red-50/50 px-3 py-2 text-[12.5px] text-ink-2">
                  <Undo2 className="mt-0.5 size-3.5 shrink-0 text-red-700" />
                  <div className="min-w-0 break-words">
                    Returned at the {STEP_WORD[r.step ?? ""] ?? r.step} by <span className="font-medium text-ink">{name(r.by)}</span>,{" "}
                    {dateTime(r.at)}: <span className="italic">“{r.reason}”</span>
                  </div>
                </div>
              ))}
            </li>
          );
        })}
      </ol>
    </Panel>
  );
}

// ------------------------------------------------------------------------------------------------ duties

type Mark = "signed" | "part" | "barred" | "free";

const MARK: Record<Mark, { label: string; icon: ReactNode }> = {
  signed: { label: "Signed", icon: <CircleCheck className="size-4 text-teal-600" /> },
  part: { label: "Took part: decided, entered or submitted", icon: <PenLine className="size-4 text-navy-700" /> },
  barred: { label: "Barred by the engine", icon: <Ban className="size-4 text-red-600" /> },
  free: { label: "Free to sign", icon: <span className="text-ink-4">—</span> },
};

function MarkIcon({ m }: { m: Mark }) {
  return (
    <span role="img" aria-label={MARK[m].label} title={MARK[m].label} className="inline-flex items-center justify-center">
      {MARK[m].icon}
    </span>
  );
}

function Duties({ v }: { v: G2View }) {
  const name = useNames();
  const sig = v.signoff;
  const people = [...new Set([...v.makers, sig.prepared?.by, sig.checked?.by, sig.approved?.by].filter((x): x is string => !!x))];
  const mark = (p: string, step: StepKey): Mark => {
    if (step === "submit") return sig.prepared?.by === p ? "signed" : v.makers.includes(p) ? "part" : "free";
    if (step === "check") return sig.checked?.by === p ? "signed" : v.barred_from_checking.includes(p) ? "barred" : "free";
    return sig.approved?.by === p ? "signed" : v.barred_from_approving.includes(p) ? "barred" : "free";
  };
  return (
    <Panel
      title="Separation of duties"
      description="Whoever took part in an earlier step is refused at a later one, whatever their role."
      bodyClassName="p-0"
    >
      <table className="w-full text-[12.5px]">
        <thead>
          <tr className="border-b border-line text-[10.5px] uppercase tracking-[0.06em] text-ink-3">
            <th className="px-4 py-2 text-left font-semibold">Person</th>
            <th className="w-[64px] px-1 py-2 text-center font-semibold">Prepare</th>
            <th className="w-[56px] px-1 py-2 text-center font-semibold">Check</th>
            <th className="w-[64px] px-1 py-2 pr-3 text-center font-semibold">Approve</th>
          </tr>
        </thead>
        <tbody>
          {people.map((p) => (
            <tr key={p} className="border-b border-line last:border-0">
              <td className="px-4 py-2">
                <span className="flex min-w-0 items-center gap-2">
                  <Initials name={name(p)} className="size-6 text-[10px]" />
                  <span className="truncate text-ink">{name(p)}</span>
                </span>
              </td>
              {(["submit", "check", "approve"] as const).map((st) => (
                <td key={st} className="px-1 py-2 text-center last:pr-3">
                  <MarkIcon m={mark(p, st)} />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      <div className="flex flex-wrap gap-x-3 gap-y-1 border-t border-line bg-surface-2 px-4 py-2 text-[11px] text-ink-3">
        {(["signed", "part", "barred"] as const).map((m) => (
          <span key={m} className="inline-flex items-center gap-1 [&_svg]:size-3.5">
            {MARK[m].icon}
            {m === "part" ? "Took part" : MARK[m].label.replace(" by the engine", "")}
          </span>
        ))}
      </div>
    </Panel>
  );
}

// ------------------------------------------------------------------------------------------------ the trail

function TrailCard({ v, entries, loading }: { v: G2View; entries: AuditEntry[]; loading: boolean }) {
  const name = useNames();
  const shown = useMemo(
    () =>
      entries
        .filter((e) => SIGN_ACTIONS.has(e.action) || (e.action === "gate_completed" && e.subject === "G2"))
        .sort((a, b) => b.seq - a.seq)
        .slice(0, 8),
    [entries],
  );
  const l = v.ledger;
  return (
    <Panel
      title="In the audit trail"
      description="Each signature, return and download, as the hash-chained trail recorded it."
      bodyClassName="p-0"
    >
      {loading && <Loading />}
      {!loading && !shown.length && <p className="px-4 py-3 text-[12.5px] text-ink-3">Nothing recorded for this run yet.</p>}
      <ol className="divide-y divide-line">
        {shown.map((e) => {
          const a = auditAction(e.action);
          const version = e.detail.version;
          const comment = typeof e.detail.comment === "string" && e.detail.comment ? e.detail.comment : null;
          return (
            <li key={e.seq} className="px-4 py-2.5">
              <div className="flex items-center gap-2">
                <span className={cn("size-1.5 shrink-0 rounded-full", TONE[a.tone].dot)} />
                <span className="text-[12.5px] font-medium text-ink">{a.label}</span>
                {version !== undefined && <span className="text-[11.5px] text-ink-4">v{String(version)}</span>}
                <span className="num ml-auto text-[11px] text-ink-4" title={dateTime(e.at)}>
                  #{e.seq} · {clock(e.at).slice(0, 5)}
                </span>
              </div>
              <div className="mt-0.5 pl-3.5 text-[11.5px] leading-snug text-ink-3">
                {e.actor === "system" ? "Engine" : name(e.actor)}
                {e.action === "file_downloaded" ? ` · ${e.subject}` : ""}
                {comment ? <span className="break-words italic"> · “{comment}”</span> : null}
              </div>
            </li>
          );
        })}
      </ol>
      <Link
        href="/audit"
        className={cn(
          "flex items-center gap-2 border-t border-line px-4 py-2.5 text-[12px] hover:bg-surface-2",
          l.ok ? "text-ink-2" : "bg-red-50 text-red-800",
        )}
      >
        {l.ok ? <ShieldCheck className="size-4 text-teal-600" /> : <ShieldAlert className="size-4 text-red-600" />}
        <span className="min-w-0 flex-1 truncate">
          {l.ok ? `Trail verified · ${indian(l.entries)} entries` : "The trail does not verify"}
        </span>
        <span className="flex items-center gap-1 text-ink-3">
          Full trail <ArrowRight className="size-3.5" />
        </span>
      </Link>
    </Panel>
  );
}
