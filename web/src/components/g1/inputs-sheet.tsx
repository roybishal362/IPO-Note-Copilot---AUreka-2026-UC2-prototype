"use client";

import { cn } from "cn";
import { Info } from "lucide-react";
import { useMemo, useState, type ReactNode } from "react";

import { Field, Rationale, rationaleOk } from "@/components/forms";
import { Pill, Spinner } from "@/components/kit";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Sheet, SheetContent, SheetDescription, SheetTitle } from "@/components/ui/sheet";
import { indian, money, toNumber } from "@/lib/format";
import { useWorking } from "@/lib/hooks";
import type { G1View } from "@/lib/types";
import { indexWorking } from "@/lib/working";

// ------------------------------------------------------------------------------------------------ exact decimals

/** "12.5" crore -> "125000000" rupees, digit by digit, so no amount ever passes through a binary float. */
export function croreToRupees(text: string): string | null {
  const t = text.replace(/[,\s]/g, "");
  const m = t.match(/^(\d{1,9})(?:\.(\d{1,7}))?$/);
  if (!m) return null;
  const whole = m[1] + (m[2] ?? "").padEnd(7, "0");
  return whole.replace(/^0+(?=\d)/, "");
}

export function rupeesToCrore(text: string | null): string {
  if (!text) return "";
  const n = toNumber(text);
  if (n === null) return "";
  return String(Math.round((n / 1e7) * 1e7) / 1e7);
}

const DECIMAL = /^-?\d{1,15}(\.\d{1,6})?$/;
const clean = (v: string) => v.replace(/[,\s₹%]/g, "");

// ------------------------------------------------------------------------------------------------ the sheet

type Draft = Record<string, string>;

const FIELDS: { key: string; kind: "decimal" | "text"; label: string }[] = [
  { key: "application_shares", kind: "decimal", label: "Application (shares)" },
  { key: "bid_price", kind: "decimal", label: "Bid price" },
  { key: "existing_issuer_shares", kind: "decimal", label: "Shares already held" },
  { key: "issuer_industry", kind: "text", label: "Issuer's industry" },
  { key: "issuer_group", kind: "text", label: "Issuer's business group" },
  { key: "gmp", kind: "decimal", label: "Grey-market premium" },
  { key: "gmp_source", kind: "text", label: "Where the premium was read" },
  { key: "treps_rate_pct", kind: "decimal", label: "TREPS rate" },
  { key: "fd_rate_pct", kind: "decimal", label: "Fixed-deposit rate" },
  { key: "days_blocked", kind: "decimal", label: "Days the money is blocked" },
  { key: "fd_placement_pct", kind: "decimal", label: "Share placed in fixed deposits" },
];

export function InputsSheet({
  runId,
  view,
  open,
  onOpenChange,
  canAct,
  busy,
  send,
}: {
  runId: string;
  view: G1View;
  open: boolean;
  onOpenChange: (o: boolean) => void;
  canAct: boolean;
  busy: boolean;
  send: (cmd: Record<string, unknown>, done?: string, after?: () => void) => void;
}) {
  const r = view.reviewer;
  const working = useWorking(runId);
  const ix = working.data ? indexWorking(working.data) : null;
  const cap = toNumber(ix?.facts.get("issue.price_band_high")?.value);
  const lot = toNumber(ix?.facts.get("issue.lot_size")?.value);
  const maxQib = toNumber(ix?.facts.get("issue.max_bid_value_qib")?.value);

  const initial = useMemo<Draft>(() => {
    const d: Draft = { application_crore: rupeesToCrore(r?.application_amount ?? null) };
    FIELDS.forEach((f) => (d[f.key] = String((r as unknown as Record<string, unknown> | null)?.[f.key] ?? "")));
    if (d.existing_issuer_shares === "0") d.existing_issuer_shares = "";
    d.tech_led = r?.tech_led === null || r?.tech_led === undefined ? "" : String(r.tech_led);
    d.gmp_url = view.snapshots?.gmp?.source_url ?? "";
    d.gmp_at = view.snapshots?.gmp?.retrieved_at?.slice(0, 16) ?? "";
    return d;
  }, [r, view.snapshots]);

  const [draft, setDraft] = useState<Draft>(initial);
  const [origins, setOrigins] = useState<Record<string, "domestic" | "foreign">>({});
  const [reason, setReason] = useState("");
  const set = (k: string, v: string) => setDraft((d) => ({ ...d, [k]: v }));

  // only what differs from the entries already made is sent: "a field left out stays"
  const changes: Record<string, unknown> = {};
  const problems: string[] = [];
  if (draft.application_crore !== initial.application_crore) {
    if (draft.application_crore.trim() === "") changes.application_amount = null;
    else {
      const rupees = croreToRupees(draft.application_crore);
      if (rupees === null) problems.push("The application amount is not a number of crore.");
      else changes.application_amount = rupees;
    }
  }
  for (const f of FIELDS) {
    if (draft[f.key] === initial[f.key]) continue;
    const v = f.kind === "decimal" ? clean(draft[f.key]) : draft[f.key].trim();
    if (v === "") changes[f.key] = null;
    else if (f.kind === "decimal" && !DECIMAL.test(v)) problems.push(`${f.label} is not a number.`);
    else changes[f.key] = v;
  }
  if (draft.tech_led !== initial.tech_led) changes.tech_led = draft.tech_led === "" ? null : draft.tech_led === "true";
  const originChanges = Object.entries(origins).map(([investor_key, origin]) => ({ investor_key, origin }));
  if (originChanges.length) changes.anchor_origin = originChanges;

  const snapshots: Record<string, { source_url: string; retrieved_at: string }> = {};
  if (draft.gmp_url !== initial.gmp_url || draft.gmp_at !== initial.gmp_at) {
    if (draft.gmp_url && draft.gmp_at) {
      if (!/^https?:\/\/\S{4,}$/.test(draft.gmp_url)) problems.push("The premium's source must be a web address.");
      else snapshots.gmp = { source_url: draft.gmp_url, retrieved_at: `${draft.gmp_at}:00+05:30` };
    } else if (draft.gmp_url || draft.gmp_at) problems.push("Give both where and when the premium was read.");
  }
  const count = Object.keys(changes).length + Object.keys(snapshots).length;
  const ready = canAct && !busy && count > 0 && problems.length === 0 && rationaleOk(reason);

  const amountRupees = croreToRupees(draft.application_crore);
  const amountN = amountRupees ? Number(amountRupees) : null;
  const price = toNumber(clean(draft.bid_price)) ?? cap;
  const sharesAtPrice = amountN && price ? Math.floor(amountN / price / (lot || 1)) * (lot || 1) : null;

  function submit() {
    send(
      { kind: "g1.inputs", changes, snapshots, reason: reason.trim() },
      "Entries recorded. The figures are being worked out again.",
      () => {
        setReason("");
        setOrigins({});
        onOpenChange(false);
      },
    );
  }

  const unclassified = view.anchor_unclassified;
  const decided = r?.anchor_origin ?? [];

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent
        side="right"
        showCloseButton
        overlayClassName="bg-navy-950/20 supports-backdrop-filter:backdrop-blur-none"
        className="gap-0 p-0 data-[side=right]:w-[min(640px,96vw)] data-[side=right]:sm:max-w-none"
      >
        <header className="border-b border-line px-5 py-4">
          <div className="eyebrow mb-1">Gate G1 · entries only a person can make</div>
          <SheetTitle className="text-[16px] font-semibold text-ink">Reviewer inputs</SheetTitle>
          <SheetDescription className="mt-1 text-[12.5px] text-ink-3">
            Each entry is marked R wherever it is used, carries your reason, and is written to the audit trail. The figures
            and the policy tests are worked out again as soon as you save.
          </SheetDescription>
        </header>

        <div className="scroll-thin flex-1 space-y-6 overflow-y-auto bg-surface-2 px-5 py-5">
          <Group title="The bank's application" note="Needed for the bank's own limits, the holding test and the allotment scenarios.">
            <div className="grid gap-3 sm:grid-cols-2">
              <Field
                label="Application amount (₹ crore)"
                help={
                  amountN
                    ? <>= {money(amountN)}{sharesAtPrice !== null && price ? <> · about {indian(sharesAtPrice)} shares at ₹{indian(price)}</> : null}{maxQib && amountN > maxQib ? <span className="text-red-700"> · above the largest QIB bid of {money(maxQib)}</span> : null}</>
                    : "Enter crore: 50 means ₹50 crore."
                }
              >
                <Input inputMode="decimal" value={draft.application_crore} onChange={(e) => set("application_crore", e.target.value)} placeholder="e.g. 50" className="num bg-surface" disabled={!canAct} />
              </Field>
              <Field label="Or in shares" help={lot ? `In multiples of the bid lot of ${lot}.` : undefined}>
                <Input inputMode="numeric" value={draft.application_shares} onChange={(e) => set("application_shares", e.target.value)} className="num bg-surface" disabled={!canAct} />
              </Field>
              <Field label="Bid price (₹ per share)" help={cap ? `Empty means the band's cap, ₹${indian(cap)}.` : undefined}>
                <Input inputMode="decimal" value={draft.bid_price} onChange={(e) => set("bid_price", e.target.value)} className="num bg-surface" disabled={!canAct} />
              </Field>
              <Field label="Shares of the issuer already held" help="Counted in the bank's holding after allotment.">
                <Input inputMode="numeric" value={draft.existing_issuer_shares} onChange={(e) => set("existing_issuer_shares", e.target.value)} className="num bg-surface" disabled={!canAct} placeholder="0" />
              </Field>
            </div>
          </Group>

          <Group title="The issuer" note="For the industry and group allotment limit.">
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label="Industry">
                <Input value={draft.issuer_industry} onChange={(e) => set("issuer_industry", e.target.value)} className="bg-surface" disabled={!canAct} />
              </Field>
              <Field label="Business group">
                <Input value={draft.issuer_group} onChange={(e) => set("issuer_group", e.target.value)} className="bg-surface" disabled={!canAct} />
              </Field>
            </div>
          </Group>

          {(unclassified.length > 0 || decided.length > 0) && (
            <Group title="Anchor investors" note="Whether an investor is domestic or foreign cannot be read from its name alone.">
              <div className="overflow-hidden rounded-lg border border-line bg-surface">
                {unclassified.map((a) => (
                  <OriginRow key={a.key} label={a.label} sub={`${indian(a.shares)} shares · ${a.share_pct}% of the anchor book`} value={origins[a.key] ?? null} onChange={(o) => setOrigins((m) => ({ ...m, [a.key]: o }))} disabled={!canAct} badge={<Pill tone="amber">Not classified</Pill>} />
                ))}
                {decided.map(([key, origin]) => (
                  <OriginRow key={key} label={key.replace(/^[a-z_]+:/, "")} sub="Classified by a reviewer" value={origins[key] ?? (origin as "domestic" | "foreign")} onChange={(o) => setOrigins((m) => ({ ...m, [key]: o }))} disabled={!canAct} />
                ))}
              </div>
            </Group>
          )}

          <Group title="Market data (optional)" note="A grey-market premium is never called current without where and when it was read.">
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label="Grey-market premium (₹ per share)">
                <Input inputMode="decimal" value={draft.gmp} onChange={(e) => set("gmp", e.target.value)} className="num bg-surface" disabled={!canAct} />
              </Field>
              <Field label="Read at (IST)">
                <Input type="datetime-local" value={draft.gmp_at} onChange={(e) => set("gmp_at", e.target.value)} className="bg-surface" disabled={!canAct} />
              </Field>
              <Field label="Source web address" className="sm:col-span-2">
                <Input value={draft.gmp_url} onChange={(e) => set("gmp_url", e.target.value)} placeholder="https://" className="bg-surface" disabled={!canAct} />
              </Field>
            </div>
          </Group>

          <Group title="Cost of the money blocked (optional)" note="For the opportunity cost of applying.">
            <div className="grid gap-3 sm:grid-cols-4">
              <Field label="TREPS rate (%)"><Input inputMode="decimal" value={draft.treps_rate_pct} onChange={(e) => set("treps_rate_pct", e.target.value)} className="num bg-surface" disabled={!canAct} /></Field>
              <Field label="FD rate (%)"><Input inputMode="decimal" value={draft.fd_rate_pct} onChange={(e) => set("fd_rate_pct", e.target.value)} className="num bg-surface" disabled={!canAct} /></Field>
              <Field label="Days blocked"><Input inputMode="numeric" value={draft.days_blocked} onChange={(e) => set("days_blocked", e.target.value)} className="num bg-surface" disabled={!canAct} /></Field>
              <Field label="In FDs (%)"><Input inputMode="decimal" value={draft.fd_placement_pct} onChange={(e) => set("fd_placement_pct", e.target.value)} className="num bg-surface" disabled={!canAct} /></Field>
            </div>
          </Group>
        </div>

        <footer className="space-y-3 border-t border-line bg-surface px-5 py-4">
          {problems.length > 0 && (
            <ul className="rounded-md bg-red-50 px-3 py-2 text-[12px] text-red-800">
              {problems.map((p) => <li key={p}>{p}</li>)}
            </ul>
          )}
          <Rationale value={reason} onChange={setReason} label="Why these entries" placeholder="e.g. Application size agreed with the Head of Treasury on 1 Nov; GMP read from the broker note." rows={2} />
          <div className="flex items-center justify-between gap-3">
            <span className="flex items-center gap-1.5 text-[12px] text-ink-3">
              <Info className="size-3.5" />
              {count === 0 ? "Nothing changed yet" : `${count} change${count === 1 ? "" : "s"} to save`}
            </span>
            <div className="flex gap-2">
              <Button variant="outline" onClick={() => onOpenChange(false)}>Cancel</Button>
              <Button onClick={submit} disabled={!ready}>
                {busy ? <Spinner className="text-white" /> : null} Save entries
              </Button>
            </div>
          </div>
        </footer>
      </SheetContent>
    </Sheet>
  );
}

function Group({ title, note, children }: { title: string; note?: string; children: ReactNode }) {
  return (
    <section>
      <h3 className="text-[13px] font-semibold text-ink">{title}</h3>
      {note && <p className="mb-2.5 mt-0.5 text-[12px] text-ink-3">{note}</p>}
      {children}
    </section>
  );
}

function OriginRow({ label, sub, value, onChange, disabled, badge }: { label: string; sub: string; value: "domestic" | "foreign" | null; onChange: (o: "domestic" | "foreign") => void; disabled: boolean; badge?: ReactNode }) {
  return (
    <div className="flex items-center gap-3 border-b border-line px-3 py-2.5 last:border-0">
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2 text-[13px] font-medium text-ink">{label} {badge}</div>
        <div className="text-[11.5px] text-ink-3">{sub}</div>
      </div>
      <div className="flex rounded-md border border-line p-0.5">
        {(["domestic", "foreign"] as const).map((o) => (
          <button
            key={o}
            type="button"
            disabled={disabled}
            onClick={() => onChange(o)}
            className={cn("rounded px-2.5 py-1 text-[12px] capitalize transition-colors disabled:opacity-50", value === o ? "bg-navy-800 text-white" : "text-ink-2 hover:bg-paper")}
          >
            {o}
          </button>
        ))}
      </div>
    </div>
  );
}
