"use client";

import { cn } from "cn";
import { ArrowRight, FileCheck2, KeyRound, LockKeyhole, Users } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useMemo, useState, type FormEvent } from "react";

import { ErrorPanel, Initials, Spinner, splitName } from "@/components/kit";
import { BrandMark } from "@/components/shell/brand";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ApiError } from "@/lib/api";
import { usePersonas } from "@/lib/hooks";
import { ROLE } from "@/lib/labels";
import { useSession } from "@/lib/session";
import type { Persona, Role } from "@/lib/types";

const ROLE_ORDER: Role[] = ["operator", "reviewer", "preparer", "checker", "approver", "auditor"];

/** Only a path on this site: never an absolute or protocol-relative URL taken from the query string. */
/** Where to go after signing in: only a path on this site. Browsers drop tabs and newlines inside a URL, so "/\t/x"
 * would become "//x" (another site); parsing against our own origin and comparing origins rules all of that out. */
function safeNext(raw: string | null): string {
  if (!raw || !raw.startsWith("/") || /[\u0000-\u001f\\]/.test(raw) || typeof window === "undefined") return "/runs";
  try {
    const url = new URL(raw, window.location.origin);
    if (url.origin !== window.location.origin || url.pathname.startsWith("/sign-in")) return "/runs";
    return url.pathname + url.search + url.hash;
  } catch {
    return "/runs";
  }
}

export function SignInScreen() {
  const params = useSearchParams();
  const next = safeNext(params.get("next"));
  const router = useRouter();
  const { user, loading, signIn } = useSession();
  const personas = usePersonas();
  const [chosen, setChosen] = useState<string | null>(null);
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!loading && user) router.replace(next);
  }, [loading, user, router, next]);

  const people = useMemo(() => {
    const list = personas.data?.personas ?? [];
    const rank = (p: Persona) => Math.min(...p.roles.map((r) => ROLE_ORDER.indexOf(r)).filter((i) => i >= 0), 99);
    return [...list].sort((a, b) => rank(a) - rank(b));
  }, [personas.data]);

  async function go(p: Persona, e?: FormEvent) {
    e?.preventDefault();
    if (p.needs_password && chosen !== p.user_id) {
      setChosen(p.user_id);
      setError(null);
      return;
    }
    setBusy(p.user_id);
    setError(null);
    try {
      await signIn(p.user_id, p.needs_password ? password : undefined);
      setPassword("");
      router.replace(next);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Sign-in failed.");
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="grid min-h-screen lg:grid-cols-[minmax(420px,44%)_1fr]">
      <Story />
      <main className="flex items-center justify-center bg-paper px-6 py-12">
        <div className="w-full max-w-[520px]">
          <div className="mb-7 flex items-center gap-2.5 lg:hidden">
            <BrandMark className="size-8" />
            <span className="text-[15px] font-semibold text-ink">IPO Note Copilot</span>
          </div>
          <div className="eyebrow mb-2">Sign in</div>
          <h1 className="text-[24px] font-semibold tracking-[-0.015em] text-ink">Who is working on this session?</h1>
          <p className="mt-1.5 text-[13.5px] text-ink-3">
            Each person sees what their role allows. Every action is written to the audit trail under their name.
          </p>

          <div className="mt-6">
            {personas.isLoading && (
              <div className="flex items-center gap-2 py-8 text-[13px] text-ink-3">
                <Spinner /> Asking the engine who may sign in…
              </div>
            )}
            {personas.error && (
              <div className="space-y-3">
                <ErrorPanel error={personas.error} />
                {(personas.error as ApiError).kind === "offline" && (
                  <div className="rounded-lg border border-line bg-surface p-4 text-[12.5px] text-ink-2">
                    Start the engine in a terminal in the project folder, then reload this page:
                    <pre className="mt-2 rounded-md bg-navy-950 px-3 py-2 font-mono text-[12px] text-teal-100">
                      .venv\Scripts\python -m ipo_note serve --profile demo
                    </pre>
                  </div>
                )}
              </div>
            )}
            {people.length > 0 && (
              <ul className="panel divide-y divide-line overflow-hidden">
                {people.map((p) => {
                  const [name, title] = splitName(p.name);
                  const titled = title?.replace(/,?\s*synthetic\s*$/i, "") || null;
                  const descriptor = titled && !p.roles.some((r) => ROLE[r]?.label === titled) ? titled : null;
                  const synthetic = !!title && /synthetic/i.test(title);
                  const open = chosen === p.user_id && p.needs_password;
                  return (
                    <li key={p.user_id}>
                      <form onSubmit={(e) => go(p, e)}>
                        <button
                          type="submit"
                          disabled={!!busy}
                          className={cn(
                            "group flex w-full items-center gap-3.5 px-4 py-3 text-left transition-colors",
                            "hover:bg-surface-2 focus-visible:bg-surface-2 focus-visible:outline-none",
                            open && "bg-surface-2",
                          )}
                        >
                          <Initials name={name} className="size-9 text-[12px]" />
                          <span className="min-w-0 flex-1">
                            <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
                              <span className="text-[14px] font-medium text-ink">{name}</span>
                              {descriptor && <span className="text-[12.5px] text-ink-3">{descriptor}</span>}
                              {synthetic && (
                                <span className="rounded-[4px] bg-paper px-1.5 py-px text-[10.5px] text-ink-3 ring-1 ring-line">
                                  synthetic
                                </span>
                              )}
                            </span>
                            <span className="mt-1 flex flex-wrap items-center gap-1.5">
                              {p.roles.map((r) => (
                                <span
                                  key={r}
                                  className="rounded-full bg-navy-50 px-2 py-px text-[11px] font-medium text-navy-700 ring-1 ring-inset ring-navy-200"
                                >
                                  {ROLE[r]?.label ?? r}
                                </span>
                              ))}
                              <span className="text-[12px] text-ink-3">
                                {p.roles.map((r) => ROLE[r]?.does).filter(Boolean)[0]}
                              </span>
                            </span>
                          </span>
                          <span className="w-4 shrink-0 text-ink-4 transition-transform group-hover:translate-x-0.5 group-hover:text-ink-2">
                            {busy === p.user_id ? <Spinner /> : p.needs_password ? <KeyRound className="size-4" /> : <ArrowRight className="size-4" />}
                          </span>
                        </button>
                        {open && (
                          <div className="flex gap-2 bg-surface-2 px-4 pb-3 pl-[66px]">
                            <Input
                              type="password"
                              autoFocus
                              autoComplete="current-password"
                              placeholder="Password"
                              value={password}
                              onChange={(e) => setPassword(e.target.value)}
                              className="h-8 bg-surface"
                            />
                            <Button type="submit" disabled={!password || !!busy}>
                              Sign in
                            </Button>
                          </div>
                        )}
                      </form>
                    </li>
                  );
                })}
              </ul>
            )}
            {error && <ErrorPanel className="mt-3" error={new ApiError(401, "signed_out", error)} />}
          </div>

          <p className="mt-5 flex items-start gap-2 text-[12px] leading-relaxed text-ink-3">
            <LockKeyhole className="mt-0.5 size-3.5 shrink-0" />
            <span>
              Demo people with synthetic names{personas.data && !personas.data.passwords_required ? ", no passwords" : ""}.
              In the bank&apos;s deployment, sign-in goes through the bank&apos;s single sign-on and roles come from its
              directory.
            </span>
          </p>
        </div>
      </main>
    </div>
  );
}

/** The left panel: what the product does, shown as a fragment of its own output rather than told. */
function Story() {
  return (
    <aside className="relative hidden flex-col justify-between overflow-hidden bg-navy-900 px-12 py-10 text-white lg:flex">
      <div className="flex items-center gap-3">
        <BrandMark className="size-9" />
        <div className="leading-tight">
          <div className="text-[15px] font-semibold">IPO Note Copilot</div>
          <div className="text-[12px] text-white/55">Treasury · IPO investment desk</div>
        </div>
      </div>

      <div className="max-w-[460px]">
        <h2 className="text-[28px] font-semibold leading-[1.2] tracking-[-0.02em]">
          From the prospectus to a committee-ready note, with every figure traced to its page.
        </h2>
        <p className="mt-3 text-[14px] leading-relaxed text-white/65">
          Code reads the documents and does the arithmetic. People decide what the documents cannot. Nothing reaches
          the committee until a maker, a checker and an approver have each signed.
        </p>

        <figure className="mt-8 rounded-xl bg-white/[0.04] p-4 ring-1 ring-white/10">
          <figcaption className="mb-3 flex items-center justify-between text-[11px] uppercase tracking-[0.08em] text-white/40">
            <span>Example lines from a note</span>
            <span className="font-mono normal-case tracking-normal">Demo Optics Limited (synthetic)</span>
          </figcaption>
          <Specimen tag="F" label="Price band" value="₹390 – ₹410" source="NSE issue info · p. 2" />
          <Specimen tag="C" label="Post-issue market cap" value="₹780.00 – ₹820.00 cr" source="shares × price" />
          <Specimen tag="C" label="Anchor book to mutual funds" value="41.81%" source="Anchor letter" />
          <Specimen tag="R" label="Origin of one anchor investor" value="Domestic" source="Reviewer, gate G1" last />
        </figure>
      </div>

      <ul className="grid grid-cols-3 gap-4 text-[12px] text-white/60">
        <li className="flex items-start gap-2">
          <LockKeyhole className="mt-0.5 size-3.5 shrink-0 text-teal-200" /> Runs on the bank&apos;s machine; no model sees bank data
        </li>
        <li className="flex items-start gap-2">
          <FileCheck2 className="mt-0.5 size-3.5 shrink-0 text-teal-200" /> Every figure links to the page it came from
        </li>
        <li className="flex items-start gap-2">
          <Users className="mt-0.5 size-3.5 shrink-0 text-teal-200" /> Maker, checker, approver: three different people
        </li>
      </ul>
    </aside>
  );
}

const SPECIMEN_TAG: Record<string, string> = {
  F: "bg-navy-500/30 text-navy-100 ring-navy-300/30",
  C: "bg-teal-500/25 text-teal-100 ring-teal-300/30",
  R: "bg-amber-500/25 text-amber-100 ring-amber-300/30",
};

function Specimen({ tag, label, value, source, last }: { tag: string; label: string; value: string; source: string; last?: boolean }) {
  return (
    <div className={cn("flex items-start gap-3 py-2", !last && "border-b border-white/[0.06]")}>
      <span
        className={cn(
          "mt-px inline-flex h-[18px] min-w-[22px] items-center justify-center rounded-[4px] font-mono text-[10.5px] font-semibold ring-1 ring-inset",
          SPECIMEN_TAG[tag],
        )}
      >
        {tag}
      </span>
      <span className="min-w-0 flex-1 leading-tight">
        <span className="block text-[13px] text-white/80">{label}</span>
        <span className="mt-0.5 block text-[11.5px] text-white/40">{source}</span>
      </span>
      <span className="num whitespace-nowrap pt-px text-[13.5px] font-medium text-white">{value}</span>
    </div>
  );
}
