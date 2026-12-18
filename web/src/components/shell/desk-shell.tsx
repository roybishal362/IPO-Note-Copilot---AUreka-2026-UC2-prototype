"use client";

import { cn } from "cn";
import {
  BookCheck,
  ChevronRight,
  ClipboardCheck,
  FileSearch,
  FileStack,
  FileText,
  Gauge,
  Layers,
  ListChecks,
  LockKeyhole,
  LogOut,
  ScrollText,
  ShieldCheck,
  Sigma,
} from "lucide-react";
import Link from "next/link";
import { useParams, usePathname, useRouter } from "next/navigation";
import { useEffect, type ReactNode } from "react";

import { Initials, Pill, splitName } from "@/components/kit";
import { BrandMark } from "@/components/shell/brand";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { useLedger, usePolicy, useRunStatus } from "@/lib/hooks";
import { ROLE, RUN_STATUS, stageIndex } from "@/lib/labels";
import { useSession } from "@/lib/session";

type RunSection = {
  href: string;
  label: string;
  icon: ReactNode;
  gate?: "G0" | "G1" | "G2";
  from: number; // the stage index from which the section has something to show
};

const RUN_SECTIONS: RunSection[] = [
  { href: "", label: "Overview", icon: <Gauge />, from: 0 },
  { href: "/documents", label: "Documents & policy", icon: <FileStack />, gate: "G0", from: 0 },
  { href: "/findings", label: "Findings", icon: <ListChecks />, gate: "G1", from: 4 },
  { href: "/working", label: "Working", icon: <Sigma />, from: 4 },
  { href: "/compliance", label: "Compliance", icon: <BookCheck />, from: 4 },
  { href: "/note", label: "IC note", icon: <FileText />, from: 4 },
  { href: "/signoff", label: "Sign-off & audit", icon: <ClipboardCheck />, gate: "G2", from: 6 },
];

const GATE_STAGE = { G0: 1, G1: 4, G2: 6 } as const;

export function DeskShell({ children }: { children: ReactNode }) {
  const { user, loading } = useSession();
  const router = useRouter();
  const pathname = usePathname();

  useEffect(() => {
    // keep the query too (?tab=, ?id=), so a person lands back on the exact view after signing in
    if (!loading && !user) router.replace(`/sign-in?next=${encodeURIComponent(pathname + window.location.search)}`);
  }, [loading, user, router, pathname]);

  if (loading || !user) return <ShellSkeleton />;
  return (
    <div className="flex min-h-screen">
      <Sidebar />
      <div className="flex min-w-0 flex-1 flex-col pl-[244px]">
        <TopBar />
        <main className="mx-auto w-full max-w-[1480px] flex-1 px-7 pb-16 pt-6">{children}</main>
      </div>
    </div>
  );
}

export function ShellSkeleton() {
  return (
    <div className="flex min-h-screen">
      <div className="fixed inset-y-0 left-0 w-[244px] bg-navy-900" />
      <div className="flex-1 pl-[244px]">
        <div className="h-[52px] border-b border-line bg-surface" />
      </div>
    </div>
  );
}

function NavItem({
  href,
  icon,
  children,
  active,
  disabled,
  trailing,
}: {
  href: string;
  icon: ReactNode;
  children: ReactNode;
  active: boolean;
  disabled?: boolean;
  trailing?: ReactNode;
}) {
  const body = (
    <>
      <span
        className={cn(
          "absolute inset-y-1.5 left-0 w-[3px] rounded-r-full bg-teal-500 transition-opacity",
          active ? "opacity-100" : "opacity-0",
        )}
      />
      <span className={cn("[&>svg]:size-[15px]", active ? "text-white" : "text-white/55 group-hover:text-white/80")}>
        {icon}
      </span>
      <span className="flex-1 truncate">{children}</span>
      {trailing}
    </>
  );
  const cls = cn(
    "group relative flex h-8 items-center gap-2.5 rounded-md pl-3 pr-2 text-[13px] transition-colors",
    active ? "bg-white/[0.09] font-medium text-white" : "text-white/70 hover:bg-white/[0.05] hover:text-white",
    disabled && "pointer-events-none opacity-40",
  );
  if (disabled) return <div className={cls}>{body}</div>;
  return (
    <Link href={href} className={cls} prefetch={false}>
      {body}
    </Link>
  );
}

function GateMark({ state }: { state: "done" | "now" | "later" }) {
  if (state === "done")
    return (
      <span className="inline-flex h-[18px] items-center rounded-[4px] bg-teal-500/20 px-1 text-[10px] font-semibold text-teal-200">
        ✓
      </span>
    );
  if (state === "now")
    return <span className="live-dot size-2 rounded-full bg-amber-500" title="waiting here" />;
  return null;
}

function Sidebar() {
  const pathname = usePathname();
  const params = useParams<{ runId?: string }>();
  const runId = params.runId ? decodeURIComponent(params.runId) : null;

  return (
    <aside className="fixed inset-y-0 left-0 z-30 flex w-[244px] flex-col bg-navy-900 text-white">
      <div className="flex h-[52px] items-center gap-2.5 border-b border-white/[0.07] px-4">
        <BrandMark className="size-7" />
        <div className="leading-tight">
          <div className="text-[13.5px] font-semibold tracking-[-0.01em]">IPO Note Copilot</div>
          <div className="text-[10.5px] text-white/50">Treasury · IPO desk</div>
        </div>
      </div>

      <nav className="scroll-thin flex-1 overflow-y-auto px-2.5 py-4">
        <div className="mb-1.5 px-3 text-[10px] font-semibold uppercase tracking-[0.1em] text-white/35">Workspace</div>
        <div className="space-y-0.5">
          <NavItem href="/runs" icon={<Layers />} active={pathname === "/runs"}>
            IPO runs
          </NavItem>
          <NavItem href="/audit" icon={<ShieldCheck />} active={pathname.startsWith("/audit")}>
            Audit trail
          </NavItem>
          <NavItem href="/policy" icon={<ScrollText />} active={pathname.startsWith("/policy")}>
            Policy & parameters
          </NavItem>
        </div>
        {runId && <RunNav runId={runId} pathname={pathname} />}
      </nav>

      <SidebarFooter />
    </aside>
  );
}

function RunNav({ runId, pathname }: { runId: string; pathname: string }) {
  const { data: status } = useRunStatus(runId);
  const base = `/runs/${encodeURIComponent(runId)}`;
  const at = status ? (status.status === "approved" ? 7 : stageIndex(status.stage)) : 0;
  const tone = status ? RUN_STATUS[status.status]?.tone : "neutral";

  return (
    <div className="mt-6">
      <div className="mb-2 px-3 text-[10px] font-semibold uppercase tracking-[0.1em] text-white/35">Current run</div>
      <div className="mx-1 mb-2 rounded-md bg-white/[0.05] px-3 py-2.5 ring-1 ring-white/[0.06]">
        <div className="truncate text-[13px] font-medium">{status?.label ?? "…"}</div>
        <div className="mt-0.5 flex items-center justify-between gap-2">
          <span className="truncate font-mono text-[10.5px] text-white/45">{runId}</span>
          {status && (
            <span
              className={cn(
                "size-2 shrink-0 rounded-full",
                tone === "amber" && "live-dot bg-amber-500",
                tone === "navy" && "live-dot bg-teal-500",
                tone === "green" && "bg-green-600",
                (tone === "red" || tone === "orange") && "bg-red-600",
              )}
              title={RUN_STATUS[status.status]?.label}
            />
          )}
        </div>
      </div>
      <div className="space-y-0.5">
        {RUN_SECTIONS.map((s) => {
          const href = base + s.href;
          const active = s.href === "" ? pathname === base : pathname.startsWith(href);
          let gate: ReactNode = null;
          if (s.gate && status) {
            const g = GATE_STAGE[s.gate];
            gate = <GateMark state={at > g ? "done" : at === g && status.status === "awaiting" ? "now" : "later"} />;
          }
          return (
            <NavItem
              key={s.label}
              href={href}
              icon={s.icon}
              active={active}
              disabled={!!status && at < s.from}
              trailing={
                <span className="flex items-center gap-1.5">
                  {s.gate && <span className="font-mono text-[10px] text-white/35">{s.gate}</span>}
                  {gate}
                </span>
              }
            >
              {s.label}
            </NavItem>
          );
        })}
      </div>
    </div>
  );
}

function SidebarFooter() {
  const { data: ledger } = useLedger();
  return (
    <div className="space-y-2 border-t border-white/[0.07] px-4 py-3 text-[11.5px] text-white/55">
      <div className="flex items-center gap-2">
        <LockKeyhole className="size-3.5 text-white/40" />
        <span>Runs on this machine only</span>
      </div>
      <div className="flex items-center gap-2">
        <ShieldCheck className={cn("size-3.5", ledger?.ok ? "text-teal-200" : "text-red-200")} />
        <span>
          {ledger ? (ledger.ok ? `Audit trail verified · ${ledger.entries} entries` : "Audit trail check FAILED") : "Audit trail …"}
        </span>
      </div>
    </div>
  );
}

const SECTION_NAMES: Record<string, string> = {
  documents: "Documents & policy",
  findings: "Findings",
  working: "Working",
  compliance: "Compliance",
  note: "IC note",
  signoff: "Sign-off & audit",
};

function TopBar() {
  const pathname = usePathname();
  const params = useParams<{ runId?: string }>();
  const runId = params.runId ? decodeURIComponent(params.runId) : null;
  const parts = pathname.split("/").filter(Boolean);

  return (
    <header className="sticky top-0 z-20 flex h-[52px] items-center justify-between gap-4 border-b border-line bg-surface/95 px-7 backdrop-blur">
      <nav className="flex min-w-0 items-center gap-1.5 text-[13px]">
        {parts[0] === "runs" && (
          <>
            <Link href="/runs" className="text-ink-3 hover:text-ink">
              IPO runs
            </Link>
            {runId && <RunCrumb runId={runId} />}
            {parts[2] && (
              <>
                <ChevronRight className="size-3.5 text-ink-4" />
                <span className="font-medium text-ink">{SECTION_NAMES[parts[2]] ?? parts[2]}</span>
              </>
            )}
          </>
        )}
        {parts[0] === "audit" && <span className="font-medium text-ink">Audit trail</span>}
        {parts[0] === "policy" && <span className="font-medium text-ink">Policy & parameters</span>}
      </nav>
      <div className="flex items-center gap-2.5">
        <Pill tone="muted" dot={false} title="Synthetic policy, synthetic bank figures, public synthetic documents">
          <FileSearch className="size-3" /> Demo profile
        </Pill>
        <ModelPill />
        <UserMenu />
      </div>
    </header>
  );
}

const PROVIDER: Record<string, string> = { groq: "Groq", bedrock: "Amazon Bedrock" };

/** What this machine's API actually runs: model use off, or the narrator's provider. Nothing until it is known. */
function ModelPill() {
  const { data } = usePolicy();
  if (!data) return null;
  const { mode, roles } = data.model;
  if (mode === "off") {
    return (
      <Pill tone="neutral" title="No language model is called. Every figure is read and checked by code.">
        Model use: off
      </Pill>
    );
  }
  if (roles.risk_brief || roles.second_reader) {
    const parts = ["In brief", roles.risk_brief && "committee risks", roles.second_reader && "second reader"];
    return (
      <Pill tone="teal" title={`Enabled for public evidence only · ${parts.filter(Boolean).join(" · ")}`}>
        AI · {PROVIDER[mode] ?? mode}
      </Pill>
    );
  }
  return (
    <Pill tone="teal" title="One step uses a model: the narrator drafts the note's In brief line from public facts only, and every figure in it is checked against them. All figures are read and checked by code.">
      Narrator: {PROVIDER[mode] ?? mode}
    </Pill>
  );
}

function RunCrumb({ runId }: { runId: string }) {
  const { data } = useRunStatus(runId);
  return (
    <>
      <ChevronRight className="size-3.5 text-ink-4" />
      <Link href={`/runs/${encodeURIComponent(runId)}`} className="truncate text-ink-3 hover:text-ink">
        {data?.label ?? runId}
      </Link>
    </>
  );
}

function UserMenu() {
  const { user, signOut } = useSession();
  const router = useRouter();
  if (!user) return null;
  const [name, title] = splitName(user.name);
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button className="flex items-center gap-2 rounded-md py-1 pl-1 pr-2 hover:bg-paper">
          <Initials name={name} />
          <span className="text-left leading-tight">
            <span className="block text-[12.5px] font-medium text-ink">{name}</span>
            <span className="block text-[11px] text-ink-3">{user.roles.map((r) => ROLE[r]?.label ?? r).join(" · ")}</span>
          </span>
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-64">
        <DropdownMenuLabel className="font-normal">
          <div className="text-[13px] font-medium text-ink">{name}</div>
          {title && <div className="text-[12px] text-ink-3">{title}</div>}
        </DropdownMenuLabel>
        <DropdownMenuSeparator />
        {user.roles.map((r) => (
          <div key={r} className="px-2 py-1 text-[12px] text-ink-2">
            <span className="font-medium">{ROLE[r]?.label}</span>
            <span className="block text-ink-3">{ROLE[r]?.does}</span>
          </div>
        ))}
        <DropdownMenuSeparator />
        <DropdownMenuItem
          onSelect={async () => {
            await signOut();
            router.replace("/sign-in");
          }}
        >
          <LogOut className="size-4" /> Sign out
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
