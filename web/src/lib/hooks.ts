"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef } from "react";
import { toast } from "sonner";

import { ApiError, get, post } from "./api";
import type {
  AuditEntry,
  ComplianceReadout,
  DocumentRecord,
  FindingsReadout,
  LedgerState,
  NoteReadout,
  Persona,
  PolicyReadout,
  RunStatus,
  RunSummary,
  VersionsResponse,
  ViewResponse,
  Working,
} from "./types";

const enc = encodeURIComponent;

export const keys = {
  runs: ["runs"] as const,
  status: (id: string) => ["run", id, "status"] as const,
  view: (id: string) => ["run", id, "view"] as const,
  working: (id: string) => ["run", id, "working"] as const,
  compliance: (id: string) => ["run", id, "compliance"] as const,
  findings: (id: string) => ["run", id, "findings"] as const,
  note: (id: string) => ["run", id, "note"] as const,
  documents: (id: string) => ["run", id, "documents"] as const,
  versions: (id: string) => ["run", id, "versions"] as const,
  ledger: ["ledger"] as const,
  policy: ["policy"] as const,
  entries: (run?: string) => ["entries", run ?? "all"] as const,
};

export function usePersonas() {
  return useQuery({ queryKey: ["personas"], queryFn: () => get<{ passwords_required: boolean; personas: Persona[] }>("/api/personas") });
}

/** user id -> display name, from the personas on this machine ("—" for nobody). */
export function useNames() {
  const personas = usePersonas();
  return useMemo(() => {
    const m = new Map<string, string>();
    (personas.data?.personas ?? []).forEach((p) => m.set(p.user_id, p.name.replace(/\s*\(.*\)\s*$/, "")));
    return (id: string | null | undefined) => (id ? (m.get(id) ?? id) : "—");
  }, [personas.data]);
}

export function useRuns() {
  return useQuery({
    queryKey: keys.runs,
    queryFn: () => get<{ runs: RunSummary[] }>("/api/runs").then((r) => r.runs),
    refetchInterval: (q) => (q.state.data?.some((r) => r.status === "running") ? 2_000 : 15_000),
  });
}

export function usePacks() {
  return useQuery({
    queryKey: ["packs"],
    queryFn: () => get<{ packs: { name: string; files: number; kinds: string[] }[] }>("/api/packs").then((r) => r.packs),
  });
}

const BUSY = new Set(["running", "starting"]);

/** The run's status. It follows the server's event stream and falls back to polling if the stream breaks. Whenever
 * the run moves (by either route), everything derived from it is fetched again. */
export function useRunStatus(runId: string) {
  const client = useQueryClient();
  const query = useQuery({
    queryKey: keys.status(runId),
    queryFn: () => get<RunStatus>(`/api/runs/${enc(runId)}`),
    refetchInterval: (q) => (q.state.data && BUSY.has(q.state.data.status) ? 1_500 : 10_000),
  });
  const data = query.data;
  const moved = data
    ? `${data.status}|${data.stage}|${data.token}|${data.version}|${data.timeline?.length}|${data.job?.state ?? ""}`
    : null;
  const last = useRef<string | null>(null);

  useEffect(() => {
    if (moved === null) return;
    if (last.current !== null && last.current !== moved) {
      client.invalidateQueries({ queryKey: ["run", runId], predicate: (q) => q.queryKey[2] !== "status" });
      client.invalidateQueries({ queryKey: keys.runs });
      client.invalidateQueries({ queryKey: keys.ledger });
      client.invalidateQueries({ queryKey: ["entries"] }); // this run's entries and the all-runs trail
    }
    last.current = moved;
  }, [client, runId, moved]);

  useEffect(() => {
    if (typeof EventSource === "undefined") return;
    const source = new EventSource(`/api/runs/${enc(runId)}/events`);
    source.addEventListener("status", (event) => {
      try {
        client.setQueryData(keys.status(runId), JSON.parse((event as MessageEvent).data) as RunStatus);
      } catch {
        /* a partial event: the poll covers it */
      }
    });
    source.onerror = () => source.close(); // polling carries on
    return () => source.close();
  }, [client, runId]);

  return query;
}

/** What the gate the run waits at shows. While an answer is being worked, the last screen stays up, marked busy,
 * instead of blanking out. */
export function useView(runId: string, enabled = true) {
  const client = useQueryClient();
  return useQuery({
    queryKey: keys.view(runId),
    queryFn: async () => {
      const next = await get<ViewResponse>(`/api/runs/${enc(runId)}/view`);
      if (!next.gate && next.status === "running") {
        const prev = client.getQueryData<ViewResponse>(keys.view(runId));
        if (prev?.gate) return { ...prev, busy: true } as ViewResponse;
      }
      return next;
    },
    enabled,
  });
}

function readout<T>(runId: string, what: string, key: readonly unknown[], enabled = true) {
  return {
    queryKey: key,
    queryFn: () => get<T>(`/api/runs/${enc(runId)}/${what}`),
    enabled,
    retry: (count: number, error: unknown) => !(error instanceof ApiError && error.status < 500) && count < 2,
  };
}

export function useWorking(runId: string, enabled = true) {
  return useQuery(readout<Working>(runId, "working", keys.working(runId), enabled));
}

export function useCompliance(runId: string, enabled = true) {
  return useQuery(readout<ComplianceReadout>(runId, "compliance", keys.compliance(runId), enabled));
}

export function useFindings(runId: string, enabled = true) {
  return useQuery(readout<FindingsReadout>(runId, "findings", keys.findings(runId), enabled));
}

export function useNote(runId: string, enabled = true) {
  return useQuery(readout<NoteReadout>(runId, "note", keys.note(runId), enabled));
}

export function useDocuments(runId: string) {
  return useQuery({
    queryKey: keys.documents(runId),
    queryFn: () => get<{ documents: DocumentRecord[] }>(`/api/runs/${enc(runId)}/documents`).then((r) => r.documents),
  });
}

export function useVersions(runId: string) {
  return useQuery({
    queryKey: keys.versions(runId),
    queryFn: () => get<VersionsResponse>(`/api/runs/${enc(runId)}/versions`),
  });
}

/** The rules, limits and approval routes as transcribed, the bank's figures and the model settings. */
export function usePolicy() {
  return useQuery({ queryKey: keys.policy, queryFn: () => get<PolicyReadout>("/api/policy"), staleTime: 60_000 });
}

export function useLedger() {
  return useQuery({ queryKey: keys.ledger, queryFn: () => get<LedgerState>("/api/audit/verify"), refetchInterval: 20_000 });
}

export function useEntries(run?: string, limit = 500) {
  return useQuery({
    queryKey: keys.entries(run),
    queryFn: () =>
      get<{ entries: AuditEntry[] }>(`/api/audit/entries?limit=${limit}${run ? `&run=${enc(run)}` : ""}`).then(
        (r) => r.entries,
      ),
  });
}

/** Answer the gate a run waits at. The answer is checked at once; the work then runs in the background. */
export function useAnswer(runId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (command: Record<string, unknown>) =>
      post<{ run_id: string; job: unknown; status: RunStatus }>(`/api/runs/${enc(runId)}/answer`, command),
    onSuccess: (data) => {
      client.setQueryData(keys.status(runId), data.status);
      client.invalidateQueries({ queryKey: ["run", runId] });
      client.invalidateQueries({ queryKey: keys.runs });
      client.invalidateQueries({ queryKey: keys.ledger });
      client.invalidateQueries({ queryKey: ["entries"] });
    },
    onError: (error) => {
      const e = error as ApiError;
      toast.error(e.kind === "refused" ? "The gate refused this answer" : "Could not send the answer", {
        description: e.message,
      });
    },
  });
}

export function useStartRun() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: { pack: string; board?: string | null }) =>
      post<{ run_id: string }>("/api/runs", body),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.runs }),
    onError: (error) => toast.error("The run could not start", { description: (error as Error).message }),
  });
}
