"use client";

import { useQueries } from "@tanstack/react-query";
import { cn } from "cn";
import { ArrowRight, FolderOpen, Layers, Plus } from "lucide-react";
import { useRouter } from "next/navigation";
import { useMemo, useState } from "react";
import { toast } from "sonner";

import { EmptyState, ErrorPanel, Initials, Loading, PageHeader, Spinner } from "@/components/kit";
import { StageBar, StatusPill, rolesText } from "@/components/run-bits";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { get } from "@/lib/api";
import { ago, dateTime } from "@/lib/format";
import { keys, usePacks, usePersonas, useRuns, useStartRun } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import type { RunStatus, RunSummary } from "@/lib/types";

type Filter = "all" | "mine" | "open" | "approved";

export function RunsScreen() {
  const runs = useRuns();
  const { user, has } = useSession();
  const router = useRouter();
  const [filter, setFilter] = useState<Filter>("all");
  const personas = usePersonas();
  const names = useMemo(
    () => Object.fromEntries((personas.data?.personas ?? []).map((p) => [p.user_id, p.name.replace(/\s*\(.*\)\s*$/, "")])),
    [personas.data],
  );

  // each run's live status says who it waits for; the list itself does not
  const statuses = useQueries({
    queries: (runs.data ?? []).map((r) => ({
      queryKey: keys.status(r.run_id),
      queryFn: () => get<RunStatus>(`/api/runs/${encodeURIComponent(r.run_id)}`),
      refetchInterval: (q: { state: { data?: RunStatus } }) =>
        q.state.data && ["running", "starting"].includes(q.state.data.status) ? 1_500 : 15_000,
    })),
  });
  const byId = useMemo(() => {
    const m = new Map<string, RunStatus>();
    statuses.forEach((s) => s.data && m.set(s.data.run_id, s.data));
    return m;
  }, [statuses]);

  const needsMe = (r: RunSummary) => {
    const s = byId.get(r.run_id);
    return !!s && s.status === "awaiting" && !!user && s.awaiting_roles.some((role) => user.roles.includes(role));
  };

  const all = useMemo(
    () => [...(runs.data ?? [])].sort((a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at)),
    [runs.data],
  );
  const counts = {
    all: all.length,
    mine: all.filter(needsMe).length,
    open: all.filter((r) => r.status !== "approved").length,
    approved: all.filter((r) => r.status === "approved").length,
  };
  const shown = all.filter((r) =>
    filter === "mine" ? needsMe(r) : filter === "open" ? r.status !== "approved" : filter === "approved" ? r.status === "approved" : true,
  );
  const canStart = has("operator", "preparer", "reviewer");

  return (
    <>
      <PageHeader
        eyebrow="Workspace"
        title="IPO runs"
        description="Each run takes one issue's document pack through three gates to a note the investment committee can rely on."
        actions={
          canStart ? (
            <NewRunDialog onStarted={(id) => router.push(`/runs/${encodeURIComponent(id)}`)} />
          ) : (
            <Tooltip>
              <TooltipTrigger asChild>
                <span>
                  <Button disabled>
                    <Plus /> New run
                  </Button>
                </span>
              </TooltipTrigger>
              <TooltipContent>Runs are started by operations, a reviewer or a preparer.</TooltipContent>
            </Tooltip>
          )
        }
      />

      <div className="mb-3 flex items-center gap-1 border-b border-line">
        {(
          [
            ["all", "All runs"],
            ["mine", "Waiting for me"],
            ["open", "In progress"],
            ["approved", "Approved"],
          ] as [Filter, string][]
        ).map(([key, label]) => (
          <button
            key={key}
            onClick={() => setFilter(key)}
            className={cn(
              "relative -mb-px flex h-9 items-center gap-2 border-b-2 px-3 text-[13px] transition-colors",
              filter === key ? "border-navy-800 font-medium text-ink" : "border-transparent text-ink-3 hover:text-ink",
            )}
          >
            {label}
            <span
              className={cn(
                "num rounded-full px-1.5 text-[11px]",
                key === "mine" && counts.mine > 0 ? "bg-amber-100 text-amber-800" : "bg-paper text-ink-3",
              )}
            >
              {counts[key]}
            </span>
          </button>
        ))}
      </div>

      {runs.isLoading && <Loading label="Loading runs" />}
      {runs.error && <ErrorPanel error={runs.error} />}
      {runs.data && (
        <div className="panel overflow-hidden">
          {shown.length === 0 ? (
            <EmptyState
              icon={<Layers className="size-5" />}
              title={all.length === 0 ? "No runs yet" : "Nothing here"}
              action={
                all.length === 0 && canStart ? (
                  <NewRunDialog onStarted={(id) => router.push(`/runs/${encodeURIComponent(id)}`)} />
                ) : undefined
              }
            >
              {all.length === 0
                ? "Start a run with an issue's document pack: the prospectus, the exchange notices and the anchor letter."
                : filter === "mine"
                  ? "No run is waiting for your role right now."
                  : "No run matches this filter."}
            </EmptyState>
          ) : (
            <table className="w-full whitespace-nowrap text-[13px]">
              <thead>
                <tr className="border-b border-line bg-surface-2 text-left text-[11.5px] font-medium uppercase tracking-[0.04em] text-ink-3">
                  <th className="min-w-[220px] px-4 py-2.5 font-medium">Issue</th>
                  <th className="w-[240px] px-4 py-2.5 font-medium">Where it is</th>
                  <th className="px-4 py-2.5 font-medium">Status</th>
                  <th className="px-4 py-2.5 font-medium">Waiting on</th>
                  <th className="px-4 py-2.5 text-right font-medium">Note</th>
                  <th className="px-4 py-2.5 font-medium">Started</th>
                  <th className="px-4 py-2.5 text-right font-medium">Last change</th>
                  <th className="w-10" />
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {shown.map((r) => {
                  const s = byId.get(r.run_id);
                  const mine = needsMe(r);
                  const href = `/runs/${encodeURIComponent(r.run_id)}`;
                  return (
                    <tr
                      key={r.run_id}
                      onClick={() => router.push(href)}
                      className="group cursor-pointer transition-colors hover:bg-surface-2"
                    >
                      <td className="px-4 py-3">
                        <a
                          href={href}
                          onClick={(e) => {
                            e.preventDefault();
                            router.push(href);
                          }}
                          className="font-medium text-ink hover:underline"
                        >
                          {r.label}
                        </a>
                        <div className="mt-0.5 font-mono text-[11px] text-ink-4">{r.run_id}</div>
                      </td>
                      <td className="px-4 py-3">
                        <StageBar status={r.status} stage={r.stage} />
                      </td>
                      <td className="px-4 py-3">
                        <div className="flex items-center gap-1.5">
                          <StatusPill status={(s?.status ?? r.status)} />
                          {mine && (
                            <span className="rounded-full bg-amber-500 px-2 py-0.5 text-[11px] font-semibold text-white">
                              Your turn
                            </span>
                          )}
                        </div>
                      </td>
                      <td className="whitespace-normal px-4 py-3 text-ink-2">
                        {s?.status === "awaiting" ? rolesText(s.awaiting_roles) : <span className="text-ink-4">—</span>}
                      </td>
                      <td className="num px-4 py-3 text-right text-ink-2">
                        {r.version > 0 ? `v${r.version}` : <span className="text-ink-4">Not issued</span>}
                      </td>
                      <td className="px-4 py-3">
                        <div className="flex items-center gap-2">
                          <Initials name={names[r.started_by] ?? r.started_by} className="size-6 text-[10px]" />
                          <div className="leading-tight">
                            <div className="text-ink-2">{names[r.started_by] ?? r.started_by}</div>
                            <div className="text-[11.5px] text-ink-4">{dateTime(r.started_at)}</div>
                          </div>
                        </div>
                      </td>
                      <td className="px-4 py-3 text-right text-ink-3" title={dateTime(r.updated_at)}>
                        {ago(r.updated_at)}
                      </td>
                      <td className="pr-3 text-ink-4">
                        <ArrowRight className="size-4 opacity-0 transition-opacity group-hover:opacity-100" />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>
      )}
    </>
  );
}

const BOARDS: { value: string | null; label: string; help: string }[] = [
  { value: null, label: "Read from documents", help: "The engine takes the board from the exchange notices." },
  { value: "mainboard", label: "Mainboard", help: "Main board of NSE or BSE." },
  { value: "sme", label: "SME", help: "NSE Emerge or BSE SME." },
];

function NewRunDialog({ onStarted }: { onStarted: (runId: string) => void }) {
  const [open, setOpen] = useState(false);
  const packs = usePacks();
  const [pack, setPack] = useState<string | null>(null);
  const [board, setBoard] = useState<string | null>(null);
  const start = useStartRun();
  const chosen = pack ?? (packs.data?.length === 1 ? packs.data[0].name : null);

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button>
          <Plus /> New run
        </Button>
      </DialogTrigger>
      <DialogContent className="sm:max-w-[560px]">
        <DialogHeader>
          <DialogTitle>Start a run</DialogTitle>
          <DialogDescription>
            Choose the document pack for one issue. The engine registers each file, then stops at gate G0 so a reviewer
            confirms what every document is before anything is read.
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-5">
          <div>
            <div className="mb-2 text-[12.5px] font-medium text-ink">Document pack</div>
            {packs.isLoading && <Loading label="Looking for packs" />}
            {packs.error && <ErrorPanel error={packs.error} />}
            {packs.data && packs.data.length === 0 && (
              <div className="rounded-lg border border-dashed border-line-2 px-4 py-6 text-center text-[13px] text-ink-3">
                No packs found. Put each issue&apos;s documents in its own folder under <code>samples/packs</code>.
              </div>
            )}
            <div className="space-y-2" role="radiogroup">
              {packs.data?.map((p) => (
                <button
                  key={p.name}
                  role="radio"
                  aria-checked={chosen === p.name}
                  onClick={() => setPack(p.name)}
                  className={cn(
                    "flex w-full items-center gap-3 rounded-lg border px-3.5 py-3 text-left transition-colors",
                    chosen === p.name ? "border-navy-700 bg-navy-50/60 ring-1 ring-navy-700" : "border-line hover:border-line-2 hover:bg-surface-2",
                  )}
                >
                  <FolderOpen className={cn("size-5", chosen === p.name ? "text-navy-700" : "text-ink-4")} />
                  <span className="flex-1">
                    <span className="block font-medium text-ink">{p.name}</span>
                    <span className="block text-[12px] text-ink-3">
                      {p.files} file{p.files === 1 ? "" : "s"} · {p.kinds.join(", ").toUpperCase() || "no files"}
                    </span>
                  </span>
                  <span
                    className={cn(
                      "size-4 rounded-full border",
                      chosen === p.name ? "border-[5px] border-navy-800" : "border-line-2",
                    )}
                  />
                </button>
              ))}
            </div>
          </div>

          <div>
            <div className="mb-2 text-[12.5px] font-medium text-ink">Board</div>
            <div className="grid grid-cols-3 gap-2">
              {BOARDS.map((b) => (
                <button
                  key={b.label}
                  onClick={() => setBoard(b.value)}
                  className={cn(
                    "rounded-lg border px-3 py-2 text-left transition-colors",
                    board === b.value ? "border-navy-700 bg-navy-50/60 ring-1 ring-navy-700" : "border-line hover:bg-surface-2",
                  )}
                >
                  <span className="block text-[13px] font-medium text-ink">{b.label}</span>
                  <span className="mt-0.5 block text-[11.5px] leading-snug text-ink-3">{b.help}</span>
                </button>
              ))}
            </div>
          </div>
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => setOpen(false)}>
            Cancel
          </Button>
          <Button
            disabled={!chosen || start.isPending}
            onClick={() =>
              chosen &&
              start.mutate(
                { pack: chosen, board },
                {
                  onSuccess: (r) => {
                    toast.success("Run started", { description: `${chosen} · ${r.run_id}` });
                    setOpen(false);
                    onStarted(r.run_id);
                  },
                },
              )
            }
          >
            {start.isPending ? <Spinner className="text-white" /> : null}
            Start run
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
