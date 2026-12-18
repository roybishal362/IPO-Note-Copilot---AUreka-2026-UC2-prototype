"use client";

// The IC note as the committee reads it: the very text the Word file carries, set as a document. Each label (F, C, R,
// AI) says where a line comes from, and each numbered source opens the page and the line it was read from.

import { cn } from "cn";
import {
  ArrowRight,
  CircleAlert,
  CircleCheck,
  Info,
  Lock,
  OctagonAlert,
  ShieldAlert,
  ShieldCheck,
  TriangleAlert,
} from "lucide-react";
import Link from "next/link";
import { Fragment, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { Downloads, pickBundle } from "@/components/files";
import { useInspector } from "@/components/inspector";
import { EmptyState, ErrorPanel, Hash, Loading, PageHeader, Pill, SourceTag, TONE } from "@/components/kit";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { dateTime, plural } from "@/lib/format";
import { useNote, useRunStatus, useVersions, useWorking } from "@/lib/hooks";
import { docLabel, stageIndex, TAG, type Tone } from "@/lib/labels";
import type { Bundle, NoteBlock, NoteReadout, NoteSource } from "@/lib/types";
import { runHref, useRunId } from "@/lib/use-run-id";
import { indexWorking } from "@/lib/working";

// ------------------------------------------------------------------------------------------------ reading the blocks

type Table = Extract<NoteBlock, { type: "table" }>;
type Para = Extract<NoteBlock, { type: "para" }>;

interface Section {
  id: string;
  number: string | null;
  label: string;
  /** a section the bank's own note does not have */
  added: boolean;
}

type Item =
  | { kind: "title"; text: string }
  | { kind: "memo"; rows: string[][] }
  | { kind: "callouts"; rows: { text: string; tone: Tone }[] }
  | { kind: "heading"; section: Section }
  | { kind: "sub"; text: string }
  | { kind: "para"; block: Para }
  | { kind: "bullets"; items: string[]; muted: boolean }
  | { kind: "numbered"; items: [string, string][] }
  | { kind: "table"; block: Table }
  | { kind: "sources"; block: Table }
  | { kind: "stamp"; text: string };

/** The tones the Word file fills cells with, as the desk's own tones. */
const FILL_TONE: Record<string, Tone> = { bad: "red", ok: "green", warn: "amber", review: "orange", info: "navy" };
const ADDED = /\s*\(added to the bank's note layout\)\s*$/i;
const MEMO_KEYS = new Set(["Date", "To", "From", "Subject"]);

const slug = (text: string) =>
  text
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-|-$/g, "")
    .slice(0, 48) || "section";

/** The note's blocks as the screen sets them: runs of bullets and numbered items gathered, the special blocks named. */
function arrange(blocks: NoteBlock[]): { items: Item[]; sections: Section[] } {
  const items: Item[] = [];
  const sections: Section[] = [];
  const ids = new Set<string>();
  for (const b of blocks) {
    if (b.type === "title") {
      items.push({ kind: "title", text: b.text });
    } else if (b.type === "heading") {
      const m = b.text.match(/^(\d{1,2})\.\s+(.*)$/);
      const raw = m ? m[2] : b.text;
      const label = raw.replace(ADDED, "");
      let id = slug(label.split(":")[0]);
      while (ids.has(id)) id = `${id}-2`;
      ids.add(id);
      const section = { id, number: m ? m[1] : null, label, added: ADDED.test(raw) };
      sections.push(section);
      items.push({ kind: "heading", section });
    } else if (b.type === "table") {
      const tones = b.tones ?? [];
      if (!b.header && b.rows.length && b.rows.every((r) => r.length === 2) && MEMO_KEYS.has(b.rows[0][0])) {
        items.push({ kind: "memo", rows: b.rows });
      } else if (!b.header && b.widths.length === 1 && tones.length) {
        const tone = new Map(tones.map(([r, , t]) => [r, FILL_TONE[t] ?? "neutral"]));
        items.push({ kind: "callouts", rows: b.rows.map((r, i) => ({ text: r[0] ?? "", tone: tone.get(i) ?? "neutral" })) });
      } else if (b.header?.[0] === "No." && b.header?.[1] === "Fact") {
        items.push({ kind: "sources", block: b });
      } else {
        items.push({ kind: "table", block: b });
      }
    } else if (b.type === "para") {
      const prev = items.at(-1);
      const bullet = b.text.match(/^-\s+([\s\S]*)$/);
      const numbered = b.text.match(/^(\d{1,2})\.\s+([\s\S]*)$/);
      if (b.text.startsWith("Audit trail when this version was written")) items.push({ kind: "stamp", text: b.text });
      else if (b.bold && !bullet) items.push({ kind: "sub", text: b.text });
      else if (bullet && prev?.kind === "bullets" && prev.muted === b.muted) prev.items.push(bullet[1]);
      else if (bullet) items.push({ kind: "bullets", items: [bullet[1]], muted: b.muted });
      else if (numbered && prev?.kind === "numbered") prev.items.push([numbered[1], numbered[2]]);
      else if (numbered && !b.muted) items.push({ kind: "numbered", items: [[numbered[1], numbered[2]]] });
      else items.push({ kind: "para", block: b });
    }
  }
  return { items, sections };
}

/** How many lines carry each label: the "(F)" marks in the text and the Label column of the summary. */
function countLabels(blocks: NoteBlock[]): Record<string, number> {
  const out: Record<string, number> = { F: 0, C: 0, R: 0, AI: 0 };
  const scan = (text: string) => {
    for (const m of text.matchAll(/\((F|C|R|AI)\)/g)) out[m[1]] += 1;
  };
  for (const b of blocks) {
    if (b.type === "para" || b.type === "heading") scan(b.text);
    if (b.type !== "table") continue;
    // the annex's key to the labels defines each one; it labels no line
    if (b.header?.[0] === "Label" && b.header?.[1] === "Meaning") continue;
    const labelCol = b.header?.indexOf("Label") ?? -1;
    b.header?.forEach(scan);
    for (const row of b.rows)
      row.forEach((cell, i) => {
        if (i === labelCol && cell in out) out[cell] += 1;
        else scan(cell);
      });
  }
  return out;
}

// ------------------------------------------------------------------------------------------------ inline marks

interface Marks {
  sources: Map<number, NoteSource>;
  open: (s: NoteSource) => void;
}

const TOKEN = /\[(\d{1,4})\]|\((F|C|R|AI)\)|\b([0-9a-f]{64})\b|(ipo-note audit verify --expect \S+)/g;

/** A line of the note with its marks set: sources as superscript links, labels as tags, hashes as copyable values. */
function Inline({ text, marks }: { text: string; marks: Marks }) {
  const out: ReactNode[] = [];
  const clean = text.replace(/\s+(?=\[\d{1,4}\])/g, "");
  let at = 0;
  for (const m of clean.matchAll(TOKEN)) {
    const i = m.index ?? 0;
    if (i > at) out.push(clean.slice(at, i));
    if (m[1]) out.push(<Cite key={i} n={Number(m[1])} marks={marks} />);
    else if (m[2]) out.push(<SourceTag key={i} tag={m[2]} className="mx-0.5 align-[1px] font-sans" />);
    else if (m[3]) out.push(<Hash key={i} value={m[3]} n={16} className="align-baseline" />);
    else if (m[4])
      out.push(
        <code key={i} className="whitespace-nowrap rounded bg-paper px-1.5 py-0.5 font-mono text-[11.5px] text-ink-2 ring-1 ring-inset ring-line">
          {m[4].replace(/:([0-9a-f]{16})[0-9a-f]{48}$/, ":$1…")}
        </code>,
      );
    at = i + m[0].length;
  }
  if (at < clean.length) out.push(clean.slice(at));
  return <>{out}</>;
}

/** "RHP-2328bdff, page 16" reads "Offer document, page 16". */
const whereText = (where: string) => where.replace(/^([A-Z][A-Z0-9]*-[0-9a-f]{6,})/, (id) => docLabel(id));

function Cite({ n, marks }: { n: number; marks: Marks }) {
  const s = marks.sources.get(n);
  if (!s) return <sup className="font-sans text-[0.68em] text-ink-4">[{n}]</sup>;
  const quote = s.source?.quote;
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          type="button"
          onClick={() => marks.open(s)}
          aria-label={`Source ${n}: ${whereText(s.where)}. Open the page`}
          className="relative -top-[0.45em] ml-[2px] rounded-[3px] px-[1px] font-sans text-[0.66em] font-semibold leading-none text-navy-700 hover:bg-navy-50 hover:text-navy-900 focus-visible:outline-2 focus-visible:outline-navy-700"
        >
          <span className="font-normal text-ink-4">[</span>
          {n}
          <span className="font-normal text-ink-4">]</span>
        </button>
      </TooltipTrigger>
      <TooltipContent className="max-w-80">
        <div className="font-medium">{whereText(s.where)}</div>
        {quote && <div className="mt-1 line-clamp-3 italic opacity-80">“{quote}”</div>}
        <div className="mt-1 opacity-70">Click to open the page, with the line marked.</div>
      </TooltipContent>
    </Tooltip>
  );
}

// ------------------------------------------------------------------------------------------------ the screen

export function NoteScreen() {
  const runId = useRunId();
  const status = useRunStatus(runId);
  const s = status.data;
  const ready = !!s && (s.status === "approved" || stageIndex(s.stage) >= 3);
  const note = useNote(runId, ready);
  const versions = useVersions(runId);
  const n = note.data;

  if (!s) return <Loading label="Loading the run" />;
  if (!ready)
    return (
      <>
        <PageHeader eyebrow="Investment Committee note" title="IC note" />
        <EmptyState icon={<Lock className="size-5" />} title="The note is not written yet">
          It is written from the run&apos;s figures once a reviewer has confirmed the documents and the policy at gate G0
          and the engine has read every field and tested the policy.
        </EmptyState>
      </>
    );

  const subject = n?.blocks.find((b): b is Table => b.type === "table" && !!b.rows.find((r) => r[0] === "Subject"));
  const company = subject?.rows.find((r) => r[0] === "Subject")?.[1].replace(/^.*\boffer of\s+/i, "") ?? null;
  const vs = versions.data;
  const issued = n?.issued_version ?? null;
  const bundle = pickBundle(vs, issued);
  const state = issued !== null ? "issued" : vs && vs.versions.length ? "changed" : "preview";
  const approved = s.status === "approved" && issued === s.version;

  return (
    <>
      <PageHeader
        eyebrow={
          <span className="flex items-center gap-2">
            Investment Committee note
            {n &&
              (state === "issued" ? (
                <Pill tone={approved ? "green" : "teal"}>
                  Version {issued} · {approved ? "approved" : "written"}
                </Pill>
              ) : state === "changed" ? (
                <Pill tone="amber">Changed since version {bundle?.version}</Pill>
              ) : (
                <Pill tone="navy">Preview · not written yet</Pill>
              ))}
          </span>
        }
        title={company ?? "IC note"}
        description="The note as the committee will read it. Every line carries its label, and every numbered source opens the page and the line it was read from."
        actions={
          <>
            <Downloads runId={runId} bundle={bundle} current={state === "issued"} />
            {(s.status === "approved" || stageIndex(s.stage) >= 6) && (
              <Button variant="outline" asChild>
                <Link href={runHref(runId, "/signoff")}>
                  Sign-off <ArrowRight />
                </Link>
              </Button>
            )}
          </>
        }
      />
      {note.error ? <ErrorPanel error={note.error} /> : null}
      {!n && !note.error && <Loading label="Setting the note" />}
      {n && <Body n={n} runId={runId} state={state} bundle={bundle} approved={approved} />}
    </>
  );
}

// ------------------------------------------------------------------------------------------------ the body

function Body({
  n,
  runId,
  state,
  bundle,
  approved,
}: {
  n: NoteReadout;
  runId: string;
  state: "issued" | "changed" | "preview";
  bundle: Bundle | null;
  approved: boolean;
}) {
  const inspector = useInspector();
  const working = useWorking(runId);
  const ix = useMemo(() => (working.data ? indexWorking(working.data) : null), [working.data]);
  const { items, sections } = useMemo(() => arrange(n.blocks), [n.blocks]);
  const labels = useMemo(() => countLabels(n.blocks), [n.blocks]);
  const marks: Marks = useMemo(
    () => ({
      sources: new Map(n.sources.map((s) => [s.number, s])),
      open: (s: NoteSource) => inspector.open(s.source ? `${s.source.doc_id}:${s.key}` : s.key),
    }),
    [n.sources, inspector],
  );

  // a link with #section lands on it once the note is set
  const landed = useRef(false);
  useEffect(() => {
    if (landed.current || !sections.length) return;
    landed.current = true;
    const id = decodeURIComponent(window.location.hash.slice(1));
    if (id) document.getElementById(id)?.scrollIntoView({ block: "start" });
  }, [sections]);

  return (
    <>
      <About n={n} state={state} bundle={bundle} labels={labels} approved={approved} />
      <div className="grid gap-6 lg:grid-cols-[208px_minmax(0,1fr)]">
        <Contents sections={sections} />
        <article
          aria-label="IC note"
          className="paper-sheet min-w-0 max-w-[960px] rounded-[3px] px-[clamp(24px,5vw,64px)] pb-14 pt-0 font-serif text-[15px] leading-[1.7] text-ink"
        >
          <Ribbon state={state} bundle={bundle} approved={approved} />
          {items.map((item, i) => (
            <Fragment key={i}>{render(item, marks, ix)}</Fragment>
          ))}
        </article>
      </div>
    </>
  );
}

function Ribbon({ state, bundle, approved }: { state: "issued" | "changed" | "preview"; bundle: Bundle | null; approved: boolean }) {
  const tone: Tone = state === "issued" ? "green" : state === "changed" ? "amber" : "navy";
  return (
    <div
      className={cn(
        "-mx-[clamp(24px,5vw,64px)] mb-10 flex items-center gap-2 border-b px-[clamp(24px,5vw,64px)] py-2 font-sans text-[11.5px] font-medium",
        TONE[tone].soft,
        TONE[tone].text,
        state === "issued" ? "border-green-200" : state === "changed" ? "border-amber-200" : "border-navy-200",
      )}
    >
      {state === "issued" ? <ShieldCheck className="size-3.5" /> : <Info className="size-3.5" />}
      {state === "issued"
        ? `Version ${bundle?.version}, written ${dateTime(bundle?.rendered_at)}${approved ? " and approved for the committee" : ""}. This is the text of the files offered for download.`
        : state === "changed"
          ? `Preview. The figures have changed since version ${bundle?.version} was written; that version stays as it was.`
          : "Preview from the current figures. The files are written when the review is completed at gate G1."}
    </div>
  );
}

function About({
  n,
  state,
  bundle,
  labels,
  approved,
}: {
  n: NoteReadout;
  state: "issued" | "changed" | "preview";
  bundle: Bundle | null;
  labels: Record<string, number>;
  approved: boolean;
}) {
  const trail = n.trail;
  return (
    <section className="panel mb-5 grid grid-cols-1 divide-y divide-line md:grid-cols-2 md:divide-y-0 xl:grid-cols-[1.25fr_1fr_1fr_1.35fr] xl:divide-x">
      <Cell label="This view">
        {state === "issued" ? (
          <>
            <div className="font-medium text-ink">
              Version {bundle?.version}, {approved ? "approved" : "as written"}
            </div>
            <div className="text-ink-3">Written {dateTime(bundle?.rendered_at)}, with the audit stamp of that moment.</div>
          </>
        ) : state === "changed" ? (
          <>
            <div className="font-medium text-ink">Preview of a changed note</div>
            <div className="text-ink-3">
              The figures moved after version {bundle?.version} was written. Completing the review at G1 writes the next
              version.
            </div>
          </>
        ) : (
          <>
            <div className="font-medium text-ink">Preview from the current figures</div>
            <div className="text-ink-3">With the audit stamp as it stands now. No file is written until G1 is completed.</div>
          </>
        )}
      </Cell>
      <Cell label="Figures">
        <div className="flex items-center gap-1 text-ink">
          Result <Hash value={n.fingerprint} n={12} />
        </div>
        <div className="text-ink-3">The fingerprint of every input, figure and test the note is written from.</div>
      </Cell>
      <Cell label="Audit stamp">
        {trail ? (
          <>
            <div className={cn("flex items-center gap-1.5 font-medium", trail.intact ? "text-green-800" : "text-red-800")}>
              {trail.intact ? <ShieldCheck className="size-3.5" /> : <ShieldAlert className="size-3.5" />}
              {trail.intact ? "Trail intact" : "Trail broken"} · entry {trail.entries}
            </div>
            <div className="flex items-center gap-1 text-ink-3">
              Head <Hash value={trail.head} n={12} />
            </div>
            {trail.problem && <div className="text-red-700">{trail.problem}</div>}
          </>
        ) : (
          <div className="text-ink-3">No stamp</div>
        )}
      </Cell>
      <Cell label="Where each line comes from">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          {(["F", "C", "R", "AI"] as const).map((t) => (
            <Tooltip key={t}>
              <TooltipTrigger asChild>
                <span className="inline-flex items-center gap-1">
                  <SourceTag tag={t} />
                  <span className="num text-[12.5px] font-medium text-ink">{labels[t] ?? 0}</span>
                </span>
              </TooltipTrigger>
              <TooltipContent>
                {plural(labels[t] ?? 0, "line")}: {TAG[t].long.toLowerCase()}
              </TooltipContent>
            </Tooltip>
          ))}
        </div>
        <div className="mt-1 text-ink-3">
          {(labels.AI ?? 0) === 0 ? "No text in this note was drafted by a language model." : `${plural(labels.AI, "line")} drafted by a model, each marked AI.`}
        </div>
      </Cell>
    </section>
  );
}

function Cell({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="min-w-0 px-4 py-3 text-[12.5px] leading-relaxed">
      <div className="eyebrow mb-1">{label}</div>
      {children}
    </div>
  );
}

/** The sections, following the reader down the page. */
function Contents({ sections }: { sections: Section[] }) {
  const [active, setActive] = useState<string | null>(sections[0]?.id ?? null);
  useEffect(() => {
    let frame = 0;
    const onScroll = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        let current = sections[0]?.id ?? null;
        for (const s of sections) {
          const el = document.getElementById(s.id);
          if (el && el.getBoundingClientRect().top < 150) current = s.id;
        }
        setActive(current);
      });
    };
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      window.removeEventListener("scroll", onScroll);
      cancelAnimationFrame(frame);
    };
  }, [sections]);

  return (
    <nav aria-label="Sections of the note" className="hidden lg:block">
      <div className="sticky top-[68px]">
        <div className="eyebrow mb-2 px-2">Contents</div>
        <ol className="space-y-px">
          {sections.map((s) => (
            <li key={s.id}>
              <a
                href={`#${s.id}`}
                onClick={(e) => {
                  e.preventDefault();
                  document.getElementById(s.id)?.scrollIntoView({ behavior: "smooth", block: "start" });
                  history.replaceState(null, "", `#${s.id}`);
                }}
                aria-current={active === s.id ? "location" : undefined}
                className={cn(
                  "flex items-baseline gap-2 rounded-md border-l-2 px-2 py-[5px] text-[12.5px] leading-snug transition-colors",
                  active === s.id
                    ? "border-navy-700 bg-surface font-medium text-ink"
                    : "border-transparent text-ink-3 hover:bg-surface hover:text-ink",
                )}
              >
                <span className="num w-4 shrink-0 text-right text-[11px] text-ink-4">{s.number ?? ""}</span>
                <span className="min-w-0">{s.label.replace(/^Annex:\s*/i, "Annex: ")}</span>
              </a>
            </li>
          ))}
        </ol>
      </div>
    </nav>
  );
}

// ------------------------------------------------------------------------------------------------ setting each block

function render(item: Item, marks: Marks, ix: ReturnType<typeof indexWorking> | null): ReactNode {
  switch (item.kind) {
    case "title":
      return <h1 className="mb-6 text-[30px] font-semibold leading-tight tracking-[-0.01em] text-ink">{item.text}</h1>;
    case "memo":
      return (
        <dl className="mb-5 grid grid-cols-[96px_minmax(0,1fr)] border-y border-ink/70 py-3 font-sans text-[13px]">
          {item.rows.map(([k, v]) => (
            <div key={k} className="contents">
              <dt className="py-1 text-[11px] font-semibold uppercase tracking-[0.06em] text-ink-3">{k}</dt>
              <dd className={cn("py-1 text-ink", k === "Subject" && "font-semibold")}>{v}</dd>
            </div>
          ))}
        </dl>
      );
    case "callouts":
      return (
        <div className="my-4 space-y-1.5 font-sans">
          {item.rows.map((r, i) => {
            const [label, ...rest] = r.text.split(/:\s+/);
            const t = TONE[r.tone];
            const Icon = r.tone === "red" ? OctagonAlert : r.tone === "green" ? CircleCheck : r.tone === "amber" ? TriangleAlert : CircleAlert;
            return (
              <div key={i} className={cn("flex items-start gap-2.5 rounded-md px-3.5 py-2.5 text-[13px] leading-snug ring-1 ring-inset", t.soft, t.ring, t.text)}>
                <Icon className="mt-px size-4 shrink-0" />
                <div>
                  {rest.length ? (
                    <>
                      <span className="font-semibold">{label}:</span> <Inline text={rest.join(": ")} marks={marks} />
                    </>
                  ) : (
                    <Inline text={r.text} marks={marks} />
                  )}
                </div>
              </div>
            );
          })}
        </div>
      );
    case "heading": {
      const s = item.section;
      return (
        <h2 id={s.id} className="mb-3 mt-10 flex scroll-mt-20 flex-wrap items-baseline gap-x-2.5 border-b border-line pb-2 text-[20px] font-semibold leading-snug text-ink">
          {s.number && <span className="num font-sans text-[15px] font-semibold text-ink-4">{s.number}</span>}
          <span>{s.label}</span>
          {s.added && (
            <Tooltip>
              <TooltipTrigger asChild>
                <span className="self-center">
                  <Pill tone="teal" dot={false} className="h-5 px-1.5 font-sans text-[10.5px]">
                    Added to the bank&apos;s layout
                  </Pill>
                </span>
              </TooltipTrigger>
              <TooltipContent className="max-w-64">The bank&apos;s own IC note has no such section; this note adds it, from the offer document.</TooltipContent>
            </Tooltip>
          )}
        </h2>
      );
    }
    case "sub":
      return (
        <h3 className="mb-1.5 mt-6 font-sans text-[13px] font-semibold uppercase tracking-[0.04em] text-ink-2">
          <Inline text={item.text} marks={marks} />
        </h3>
      );
    case "para": {
      const b = item.block;
      if (b.muted)
        return (
          <p className="my-2 font-sans text-[12.5px] leading-relaxed text-ink-3">
            <Inline text={b.text} marks={marks} />
          </p>
        );
      if (b.text.startsWith("“"))
        return (
          <blockquote className="my-3 border-l-2 border-line-2 pl-4 italic text-ink-2">
            <Inline text={b.text} marks={marks} />
          </blockquote>
        );
      return (
        <p className={cn("my-2.5", b.italic && "italic text-ink-2", b.bold && "font-semibold")}>
          <Inline text={b.text} marks={marks} />
        </p>
      );
    }
    case "bullets":
      return (
        <ul className={cn("my-2.5 space-y-1.5 pl-5", item.muted ? "font-sans text-[12.5px] text-ink-3" : "")}>
          {item.items.map((t, i) => (
            <li key={i} className="list-[square] marker:text-ink-4">
              <Inline text={t} marks={marks} />
            </li>
          ))}
        </ul>
      );
    case "numbered":
      return (
        <ol className="my-2.5 space-y-2">
          {item.items.map(([num, t]) => (
            <li key={num} className="grid grid-cols-[22px_minmax(0,1fr)]">
              <span className="num font-sans text-[13px] font-semibold text-ink-4">{num}.</span>
              <span>
                <Inline text={t} marks={marks} />
              </span>
            </li>
          ))}
        </ol>
      );
    case "table":
      return <NoteTable t={item.block} marks={marks} />;
    case "sources":
      return <SourcesTable t={item.block} marks={marks} ix={ix} />;
    case "stamp":
      return (
        <div className="my-4 flex items-start gap-2.5 rounded-md bg-paper px-3.5 py-2.5 font-sans text-[12.5px] leading-relaxed text-ink-2 ring-1 ring-inset ring-line">
          <ShieldCheck className="mt-0.5 size-4 shrink-0 text-green-700" />
          <div>
            <Inline text={item.text} marks={marks} />
          </div>
        </div>
      );
  }
}

/** A figure, percentage or multiple alone in a cell (a source mark may follow), so its column aligns right. */
const FIGURE = /^(?:Rs\s)?[-−]?[\d,]+(?:\.\d+)?\s?(?:%|x|×|crore)?$|^[-—]$/;
const bare = (cell: string) => cell.replace(/\s*\[\d{1,4}\]$/, "").trim();
const cap = (s: string) => (s ? s.charAt(0).toUpperCase() + s.slice(1) : s);

function NoteTable({ t, marks }: { t: Table; marks: Marks }) {
  const total = t.widths.reduce((a, b) => a + b, 0) || 1;
  const tones = new Map((t.tones ?? []).map(([r, c, k]) => [`${r}:${c}`, FILL_TONE[k] ?? "neutral"] as const));
  const labelCol = t.header?.indexOf("Label") ?? -1;
  const cols = Math.max(t.header?.length ?? 0, ...t.rows.map((r) => r.length));
  const numeric = Array.from({ length: cols }, (_, c) => {
    const cells = t.rows.map((r) => bare(r[c] ?? "")).filter(Boolean);
    return c > 0 && cells.length > 0 && cells.every((x) => FIGURE.test(x));
  });
  const signatures = t.header?.[0] === "Role" && t.header?.includes("Signature");
  const ruleIds = t.header?.[0] === "Test"; // the policy table: its first column is the rule's id
  return (
    <div className="my-4 overflow-x-auto">
      <table className="w-full border-collapse font-sans text-[12.5px] leading-snug">
        <colgroup>
          {t.widths.map((w, i) => (
            <col key={i} style={{ width: `${(w / total) * 100}%` }} />
          ))}
        </colgroup>
        {t.header && (
          <thead>
            <tr className="border-b-[1.5px] border-ink/70">
              {t.header.map((h, i) => (
                <th key={i} scope="col" className={cn("px-2.5 pb-1.5 pt-1 text-left align-bottom text-[11.5px] font-semibold text-ink", numeric[i] && "text-right")}>
                  <Inline text={h} marks={marks} />
                </th>
              ))}
            </tr>
          </thead>
        )}
        <tbody>
          {t.rows.map((row, r) => (
            <tr key={r} className="border-b border-line last:border-b-[1.5px] last:border-ink/30">
              {Array.from({ length: cols }, (_, c) => {
                const cell = row[c] ?? "";
                const tone = tones.get(`${r}:${c}`);
                const head = c === 0 && t.bold_first;
                return (
                  <td
                    key={c}
                    className={cn(
                      "px-2.5 py-[7px] align-top",
                      head ? "font-medium text-ink" : "text-ink-2",
                      numeric[c] && "num whitespace-nowrap text-right",
                      signatures && c > 0 && "h-12",
                    )}
                  >
                    {c === labelCol && cell in TAG ? (
                      <SourceTag tag={cell} />
                    ) : tone ? (
                      <span className={cn("inline-flex whitespace-nowrap rounded px-1.5 py-0.5 text-[11.5px] font-medium ring-1 ring-inset", TONE[tone].pill)}>
                        {cap(cell)}
                      </span>
                    ) : ruleIds && c === 0 ? (
                      <span className="font-mono text-[11px] text-ink-2">{cell.replace(/:/g, ":\u200b")}</span>
                    ) : (
                      <Inline text={cell} marks={marks} />
                    )}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** The annex of sources: each row names the fact and opens the page it was read from. */
function SourcesTable({ t, marks, ix }: { t: Table; marks: Marks; ix: ReturnType<typeof indexWorking> | null }) {
  return (
    <div className="my-4 overflow-hidden rounded-md ring-1 ring-line">
      <table className="w-full border-collapse font-sans text-[12.5px] leading-snug">
        <thead>
          <tr className="border-b border-line bg-paper text-left text-[11px] font-semibold uppercase tracking-[0.05em] text-ink-3">
            <th scope="col" className="w-12 px-3 py-2 text-right">
              No.
            </th>
            <th scope="col" className="px-3 py-2">
              Fact
            </th>
            <th scope="col" className="px-3 py-2">
              Document and page
            </th>
          </tr>
        </thead>
        <tbody>
          {t.rows.map(([no, key, where]) => {
            const s = marks.sources.get(Number(no));
            const fact = ix?.facts.get(key);
            return (
              <tr key={no} className="group border-b border-line last:border-0 hover:bg-navy-50/40">
                <td className="num px-3 py-1.5 text-right align-top text-ink-4">{no}</td>
                <td className="px-3 py-1.5 align-top">
                  {s ? (
                    <button type="button" onClick={() => marks.open(s)} className="text-left text-ink hover:underline focus-visible:outline-2 focus-visible:outline-navy-700">
                      {fact?.name ?? key}
                    </button>
                  ) : (
                    <span className="text-ink">{fact?.name ?? key}</span>
                  )}
                  <div className="font-mono text-[10.5px] text-ink-4">{key}</div>
                </td>
                <td className="px-3 py-1.5 align-top text-ink-2">{whereText(where)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
