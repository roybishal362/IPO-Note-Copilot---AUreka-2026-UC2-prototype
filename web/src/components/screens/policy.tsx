"use client";

/**
 * Policy & parameters: the bank's investment policy as the engine applies it, read-only.
 *
 * What a reviewer, checker or auditor needs to trust a run's compliance verdicts: the rules as transcribed (with the
 * clause each one comes from), the limits and what they come to in rupees today, who approves, the bank's own figures
 * and how old they are, and exactly what a model may see. Lists the bank keeps private (holdings, relationships) are
 * shown as counts only; the API never sends more.
 */

import { cn } from "cn";
import { Cpu, FileCheck2, Landmark, Scale, ScrollText, Users } from "lucide-react";
import { useMemo, useState, type ReactNode } from "react";

import { ErrorPanel, Hash, KeyValues, Loading, PageHeader, Panel, Pill } from "@/components/kit";
import { EmptyRow, SearchBox, SectionRow, Segmented, Th, Toolbar } from "@/components/table-kit";
import { crore, day, indian, plural, toNumber } from "@/lib/format";
import { usePolicy } from "@/lib/hooks";
import { SEVERITY } from "@/lib/labels";
import type { PolicyLimit, PolicyReadout, PolicyRule } from "@/lib/types";

const BOARD: Record<string, string> = { mainboard: "Mainboard", sme: "SME" };

const BASE: Record<string, string> = {
  net_worth: "net worth",
  paid_up_capital_and_reserves: "paid-up capital and reserves",
  capital_funds: "capital funds",
  bank_paid_up_capital: "the bank's paid-up capital",
};

const MEASURE: Record<string, { label: string; outstanding?: keyof PolicyReadout["bank"]["exposure"] }> = {
  single_issue_application: { label: "Each application" },
  mainboard_ipo_total: { label: "All mainboard IPO holdings", outstanding: "mainboard_ipo_outstanding" },
  sme_ipo_total: { label: "All SME IPO holdings", outstanding: "sme_ipo_outstanding" },
  direct_capital_market: { label: "Direct capital-market exposure", outstanding: "direct_capital_market" },
  capital_market_all_forms: { label: "Capital-market exposure, all forms", outstanding: "capital_market_all_forms" },
  investee_holding_face_value: { label: "Holding in one investee (face value)" },
  single_borrower: { label: "Exposure to one borrower" },
  group_borrower: { label: "Exposure to one borrower group" },
};

const ROLE: Record<string, string> = {
  field_agent: "Finds facts in public text",
  vision_reader: "Reads tables on public pages",
  vision_verifier: "Checks what the reader found",
  anchor_classifier: "Sorts anchor investors",
  narrator: "Drafts In brief",
  risk_brief: "Summarises cited risks",
  second_reader: "Cross-checks issue terms before review",
};

const MODE: Record<string, { label: string; tone: "muted" | "teal" | "navy" }> = {
  off: { label: "Off: code only", tone: "muted" },
  bedrock: { label: "Amazon Bedrock", tone: "navy" },
  groq: { label: "Groq", tone: "teal" },
};

type BoardKey = "all" | string;

export function PolicyScreen() {
  const policy = usePolicy();
  if (policy.error) return <ErrorPanel error={policy.error} />;
  if (!policy.data) return <Loading label="Loading the policy" />;
  return <Readout p={policy.data} />;
}

function Readout({ p }: { p: PolicyReadout }) {
  const boards = Object.keys(p.boards);
  const [board, setBoard] = useState<BoardKey>("all");
  const [q, setQ] = useState("");

  const all = useMemo(() => boards.flatMap((b) => p.boards[b].map((r) => ({ board: b, r }))), [boards, p.boards]);
  const rules = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return all.filter(
      ({ board: b, r }) =>
        (board === "all" || b === board) &&
        (!needle || [r.id, r.title, r.rule, r.clause, r.section ?? ""].join(" ").toLowerCase().includes(needle)),
    );
  }, [all, board, q]);
  const atG0 = all.filter(({ r }) => r.reading_at_g0).length;
  const binding = p.limits.filter((l) => l.binding).length;
  const mode = MODE[p.model.mode] ?? { label: p.model.mode, tone: "muted" as const };

  return (
    <>
      <PageHeader
        eyebrow="Workspace · Policy & parameters"
        title={p.policy.name}
        description="The bank's investment policy as the engine applies it: each rule with the clause it comes from, the limits and what they come to today, who approves, the bank's own figures and what a model may see. Nothing here is edited in the app. A new version is confirmed by its checksum at gate G0 of the next run."
      >
        <div className="mt-3 flex flex-wrap gap-1.5">
          {p.policy.synthetic && <Pill tone="violet">Synthetic demo values</Pill>}
          <Pill tone="navy">Version {p.policy.version ?? "not stated"}</Pill>
          <Pill tone="muted">In force from {p.policy.effective_date ? day(p.policy.effective_date) : "not stated"}</Pill>
          <Pill tone="muted" dot={false}>
            Profile {p.profile}
          </Pill>
        </div>
      </PageHeader>

      <section className="panel mb-5 grid grid-cols-2 divide-x divide-y divide-line sm:grid-cols-3 sm:divide-y-0 xl:grid-cols-5" aria-label="The policy at a glance">
        <Cell label="Rules" value={indian(all.length)} sub={boards.map((b) => `${p.boards[b].length} ${BOARD[b] ?? b}`).join(" · ")} />
        <Cell label="Read at gate G0" value={indian(atG0)} sub="wording with more than one reading" />
        <Cell label="Limits" value={indian(p.limits.length)} sub={`${binding} binding, ${p.limits.length - binding} monitored`} />
        <Cell
          label="Bank figures"
          value={<span className={p.bank.stale ? "text-red-700" : undefined}>{`${p.bank.age_days} days`}</span>}
          sub={`as of ${day(p.bank.as_of)}, refresh by day ${p.bank.max_age_days}`}
        />
        <Cell label="Model use" value={mode.label.split(":")[0]} sub={`only ${p.model.classes_that_may_reach_a_model.join(", ")} documents may reach it`} />
      </section>

      <div className="grid gap-5 xl:grid-cols-[minmax(0,1fr)_380px]">
        <div className="min-w-0 space-y-5">
          <section className="panel overflow-clip" aria-labelledby="rules-title">
            <div className="flex items-start gap-3 px-4 pb-2 pt-4">
              <ScrollText className="mt-0.5 size-4 text-navy-600" aria-hidden />
              <div>
                <h2 id="rules-title" className="text-[14.5px] font-semibold text-ink">
                  The rules
                </h2>
                <p className="text-[12.5px] text-ink-3">
                  Each rule as code applies it, above the clause it was transcribed from. A rule whose wording reads two ways is settled
                  by the reviewer at gate G0; if none is adopted it goes to manual review at G1.
                </p>
              </div>
            </div>
            <Toolbar>
              <SearchBox value={q} onChange={setQ} placeholder="Search rules, clauses or IDs" />
              <Segmented<BoardKey>
                value={board}
                onChange={setBoard}
                label="Board"
                options={[["all", "All", all.length] as [BoardKey, string, number], ...boards.map((b) => [b, BOARD[b] ?? b, p.boards[b].length] as [BoardKey, string, number])]}
              />
            </Toolbar>
            <table className="w-full table-fixed border-separate border-spacing-0 text-[13px]">
              <colgroup>
                <col className="w-[118px]" />
                <col />
                <col className="w-[92px]" />
                <col className="w-[170px]" />
              </colgroup>
              <thead>
                <tr>
                  <Th>Rule</Th>
                  <Th>What it asks for, and the clause</Th>
                  <Th>If missed</Th>
                  <Th>Reading</Th>
                </tr>
              </thead>
              <tbody>
                {rules.length === 0 && <EmptyRow cols={4}>No rule matches.</EmptyRow>}
                {boards
                  .filter((b) => rules.some((x) => x.board === b))
                  .map((b) => (
                    <BoardRows key={b} title={`${BOARD[b] ?? b} IPOs`} rules={rules.filter((x) => x.board === b).map((x) => x.r)} />
                  ))}
              </tbody>
            </table>
          </section>

          <Limits p={p} />
          <Approval p={p} />
        </div>

        <aside className="min-w-0 space-y-5">
          <Panel title={<Title icon={<FileCheck2 />}>The policy file</Title>}>
            <KeyValues
              rows={[
                ["Version", p.policy.version ?? "Not stated in the file"],
                ["In force from", p.policy.effective_date ? day(p.policy.effective_date) : "Not stated in the file"],
                ["Transcribed by", p.policy.transcribed_by],
                ["Transcribed on", day(p.policy.transcribed_on)],
                ["Rules file", <Hash key="r" value={p.policy.rules_file_sha256} n={16} />],
                ["Source document", p.policy.source_sha256 ? <Hash key="s" value={p.policy.source_sha256} n={16} /> : <span key="s" className="text-ink-3">No checksum recorded</span>],
              ]}
            />
            {p.policy.not_specified.length > 0 && (
              <div className="mt-3 rounded-md border border-amber-200 bg-amber-50/70 px-3 py-2 text-[12.5px] text-amber-900">
                <span className="font-medium">The policy does not say: </span>
                {p.policy.not_specified.join("; ")}. The note records it as not specified rather than assuming a value.
              </div>
            )}
          </Panel>

          <Bank p={p} />
          <Model p={p} />

          <Panel title={<Title icon={<FileCheck2 />}>Profile files</Title>} description="The checksum of every file the engine loaded. A run records them, so a verdict can be traced to the exact files.">
            <ul className="space-y-1.5 text-[12.5px]">
              {Object.entries(p.files).map(([name, sha]) => (
                <li key={name} className="flex items-center justify-between gap-3">
                  <span className="text-ink-2">{name.replace(/_/g, " ")}</span>
                  <Hash value={sha} n={12} />
                </li>
              ))}
            </ul>
          </Panel>
        </aside>
      </div>
    </>
  );
}

function BoardRows({ title, rules }: { title: string; rules: PolicyRule[] }) {
  return (
    <>
      <SectionRow cols={4}>
        {title} · {plural(rules.length, "rule")}
      </SectionRow>
      {rules.map((r) => (
        <tr key={r.id} className="align-top">
          <td className="border-b border-line px-3 py-2.5 font-mono text-[11.5px] text-ink-2">{r.id}</td>
          <td className="border-b border-line px-3 py-2.5">
            <div className="font-medium text-ink">{r.title}</div>
            <div className="text-ink-2">{r.rule}</div>
            <blockquote className="mt-1 line-clamp-2 border-l-2 border-line-2 pl-2 text-[12px] italic text-ink-3" title={r.clause}>
              {r.clause}
            </blockquote>
            {r.section && (
              <div className="mt-1 text-[11px] text-ink-4">
                §{r.section}
                {r.page ? `, page ${r.page}` : ""}
                {r.limit_ids.length > 0 && ` · applies ${r.limit_ids.join(", ")}`}
              </div>
            )}
          </td>
          <td className="border-b border-line px-3 py-2.5">
            <Pill tone={SEVERITY[r.severity]?.tone ?? "muted"}>{SEVERITY[r.severity]?.label ?? r.severity}</Pill>
          </td>
          <td className="border-b border-line px-3 py-2.5 text-[12px]">
            {r.reading_at_g0 ? (
              <>
                <Pill tone="amber">Adopted at G0</Pill>
                <ul className="mt-1.5 space-y-0.5 text-ink-3">
                  {r.readings.map((o) => (
                    <li key={o.definition} className="leading-snug">
                      · {o.label}
                    </li>
                  ))}
                </ul>
              </>
            ) : (
              <span className="text-ink-3">One reading</span>
            )}
          </td>
        </tr>
      ))}
    </>
  );
}

function Limits({ p }: { p: PolicyReadout }) {
  const bank = p.bank as unknown as Record<string, string | null>;
  return (
    <section className="panel overflow-clip" aria-labelledby="limits-title">
      <div className="flex items-start gap-3 px-4 pb-3 pt-4">
        <Scale className="mt-0.5 size-4 text-navy-600" aria-hidden />
        <div>
          <h2 id="limits-title" className="text-[14.5px] font-semibold text-ink">
            The limits, in rupees today
          </h2>
          <p className="text-[12.5px] text-ink-3">
            Each limit worked out from the bank&apos;s figures as of {day(p.bank.as_of)}. Where the bank reports what is already
            outstanding, the bar shows how much of the limit is used before this application.
          </p>
        </div>
      </div>
      <table className="w-full table-fixed border-separate border-spacing-0 text-[13px]">
        <colgroup>
          <col />
          <col className="w-[170px]" />
          <col className="w-[150px]" />
          <col className="w-[210px]" />
        </colgroup>
        <thead>
          <tr>
            <Th>Limit</Th>
            <Th>Measured on</Th>
            <Th className="text-right">Comes to</Th>
            <Th>Used today</Th>
          </tr>
        </thead>
        <tbody>
          {p.limits.map((l) => (
            <LimitRow key={l.id} l={l} base={toNumber(bank[l.base])} used={toNumber(MEASURE[l.measure]?.outstanding ? p.bank.exposure[MEASURE[l.measure].outstanding!] : null)} />
          ))}
        </tbody>
      </table>
    </section>
  );
}

function LimitRow({ l, base, used }: { l: PolicyLimit; base: number | null; used: number | null }) {
  const pctN = toNumber(l.pct);
  const cap = base !== null && pctN !== null ? (base * pctN) / 100 : null;
  const share = cap && used !== null ? used / cap : null;
  return (
    <tr className="align-top">
      <td className="border-b border-line px-3 py-2.5">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="font-medium text-ink">{l.name}</span>
          <Pill tone={l.category === "regulatory" ? "navy" : "teal"} dot={false}>
            {l.category === "regulatory" ? "Regulatory" : "Internal"}
          </Pill>
          {!l.binding && (
            <Pill tone="muted" dot={false}>
              Monitored
            </Pill>
          )}
        </div>
        <div className="mt-0.5 text-[12px] text-ink-3">
          {pctN !== null ? `${indian(pctN, pctN % 1 ? 2 : 0)}%` : l.pct} of {BASE[l.base] ?? l.base.replace(/_/g, " ")} · {l.applies_to.map((b) => BOARD[b] ?? b).join(", ")}
        </div>
        <div className="mt-0.5 font-mono text-[10.5px] text-ink-4">{l.id}</div>
      </td>
      <td className="border-b border-line px-3 py-2.5 text-[12.5px] text-ink-2">{MEASURE[l.measure]?.label ?? l.measure.replace(/_/g, " ")}</td>
      <td className="num border-b border-line px-3 py-2.5 text-right font-medium text-ink">{cap !== null ? crore(cap) : "—"}</td>
      <td className="border-b border-line px-3 py-2.5">
        {share !== null && used !== null ? (
          <div>
            <div className="flex justify-between text-[11.5px] text-ink-3">
              <span className="num">{crore(used)}</span>
              <span className="num">{indian(share * 100, 1)}%</span>
            </div>
            <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-surface-2" role="meter" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(share * 100)} aria-label={`${l.name} used`}>
              <div
                className={cn("h-full rounded-full", share >= 0.9 ? "bg-red-600" : share >= 0.75 ? "bg-amber-500" : "bg-teal-600")}
                style={{ width: `${Math.min(100, share * 100)}%` }}
              />
            </div>
          </div>
        ) : (
          <span className="text-[12px] text-ink-3">Checked per application</span>
        )}
      </td>
    </tr>
  );
}

function Approval({ p }: { p: PolicyReadout }) {
  return (
    <Panel title={<Title icon={<Users />}>Who approves</Title>} description="The route each application takes. Gate G2 records the preparer, the checker and the approver, and no one may hold two of those roles for the same version.">
      <div className="grid gap-4 lg:grid-cols-2">
        {Object.entries(p.approval).map(([b, a]) => (
          <div key={b} className="rounded-lg border border-line bg-paper/50 p-4">
            <div className="eyebrow mb-1">{BOARD[b] ?? b} IPOs</div>
            <div className="mb-2 font-medium text-ink">{a.committee}</div>
            <KeyValues
              rows={[
                ["Members", a.members.join(", ")],
                ["Approver", a.approver],
                ["In their absence", a.in_absence ?? "Not stated"],
                ["Deviations", a.deviations],
              ]}
            />
            <blockquote className="mt-3 border-l-2 border-line-2 pl-2 text-[12px] italic text-ink-3">
              {a.clause}
              {a.section && <span className="not-italic text-ink-4"> · §{a.section}</span>}
            </blockquote>
          </div>
        ))}
      </div>
    </Panel>
  );
}

function Bank({ p }: { p: PolicyReadout }) {
  const b = p.bank;
  const left = Math.max(0, b.max_age_days - b.age_days);
  return (
    <Panel title={<Title icon={<Landmark />}>The bank&apos;s figures</Title>} description={`${b.owner} · ${b.source}`}>
      <div className="mb-3">
        <div className="flex justify-between text-[12px]">
          <span className={b.stale ? "font-medium text-red-700" : "text-ink-2"}>
            {b.stale ? "Out of date: limits that use them go to manual review" : `${left} days until they must be refreshed`}
          </span>
          <span className="num text-ink-3">
            {b.age_days}/{b.max_age_days} days
          </span>
        </div>
        <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-surface-2">
          <div className={cn("h-full rounded-full", b.stale ? "bg-red-600" : b.age_days / b.max_age_days > 0.8 ? "bg-amber-500" : "bg-teal-600")} style={{ width: `${Math.min(100, (b.age_days / b.max_age_days) * 100)}%` }} />
        </div>
      </div>
      <KeyValues
        rows={[
          ["As of", day(b.as_of)],
          ["Net worth", <span key="nw" className="num">{crore(b.net_worth)}</span>],
          ["Capital and reserves", <span key="cr" className="num">{crore(b.paid_up_capital_and_reserves)}</span>],
          ["Capital funds", <span key="cf" className="num">{crore(b.capital_funds)}</span>],
          ["Paid-up capital", <span key="pc" className="num">{b.bank_paid_up_capital ? crore(b.bank_paid_up_capital) : "—"}</span>],
          ["Mainboard IPOs held", <span key="mb" className="num">{crore(b.exposure.mainboard_ipo_outstanding)}</span>],
          ["SME IPOs held", <span key="sme" className="num">{crore(b.exposure.sme_ipo_outstanding)}</span>],
          ["Holdings on file", plural(b.exposure.holdings, "holding")],
          ["Relationships on file", plural(b.relationships, "relationship")],
          ["Checksum", <Hash key="h" value={b.sha256} n={16} />],
        ]}
      />
      <p className="mt-3 text-[11.5px] text-ink-4">The holdings and relationship lists stay on this machine; only their counts are shown.</p>
    </Panel>
  );
}

function Model({ p }: { p: PolicyReadout }) {
  const m = p.model;
  const mode = MODE[m.mode] ?? { label: m.mode, tone: "muted" as const };
  return (
    <Panel title={<Title icon={<Cpu />}>What a model may see</Title>}>
      <div className="mb-3 flex flex-wrap items-center gap-1.5">
        <Pill tone={mode.tone}>{mode.label}</Pill>
        {m.mode !== "off" && (
          <Pill tone="muted" dot={false}>
            {m.region}
          </Pill>
        )}
      </div>
      <p className="mb-3 rounded-md border border-teal-200 bg-teal-50/60 px-3 py-2 text-[12.5px] text-teal-900">
        Only <span className="font-medium">{m.classes_that_may_reach_a_model.join(", ")}</span> documents may reach a model. Internal, licensed
        and restricted files are read by code on this machine only.
      </p>
      <p className="mb-3 text-[12.5px] text-ink-2">
        The narrator drafts <span className="font-medium">In brief</span> from public facts. Code checks figures
        and rejects advice or protected values.{" "}
        {m.roles.risk_brief && "The risk brief cites the prospectus and checks quotes and figures. "}
        {m.roles.second_reader && "The second reader flags differences at G1. Its readings never enter calculations. "}
        Each call is metered and recorded in the audit trail.
      </p>
      <table className="w-full text-[12px]">
        <thead>
          <tr className="text-left text-[10.5px] uppercase tracking-[0.05em] text-ink-4">
            <th className="pb-1 font-semibold">Role</th>
            <th className="pb-1 text-right font-semibold">Calls/run</th>
            <th className="pb-1 text-right font-semibold">Max tokens</th>
          </tr>
        </thead>
        <tbody>
          {Object.entries(m.roles).map(([k, r]) => (
            <tr key={k} className="border-t border-line align-top">
              <td className="py-1.5 pr-2 text-ink-2">
                {ROLE[k] ?? k.replace(/_/g, " ")}
                <div className={cn("font-mono text-[10.5px]", r.model_id ? "text-ink-3" : "text-ink-4")}>{r.model_id ?? "not configured"}</div>
              </td>
              <td className="num py-1.5 text-right text-ink">{r.max_calls_per_run}</td>
              <td className="num py-1.5 text-right text-ink">{indian(r.max_tokens)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <KeyValues
        className="mt-3"
        rows={[
          ["Calls per run, at most", indian(m.budget.max_calls_per_run)],
          ["Tokens per run, at most", `${indian(m.budget.max_input_tokens_per_run)} in · ${indian(m.budget.max_output_tokens_per_run)} out`],
          ["Spend caps", `$${m.budget.daily_usd_cap} a day · hard stop $${m.budget.hard_stop_usd}`],
        ]}
      />
    </Panel>
  );
}

function Cell({ label, value, sub }: { label: string; value: ReactNode; sub?: string }) {
  return (
    <div className="min-w-0 px-4 py-3">
      <div className="eyebrow mb-1">{label}</div>
      <div className="num text-[20px] font-semibold leading-none text-ink">{value}</div>
      {sub && <div className="mt-1 truncate text-[11.5px] text-ink-3" title={sub}>{sub}</div>}
    </div>
  );
}

function Title({ icon, children }: { icon: ReactNode; children: ReactNode }) {
  return (
    <span className="flex items-center gap-2 [&_svg]:size-4 [&_svg]:text-navy-600">
      {icon}
      {children}
    </span>
  );
}
