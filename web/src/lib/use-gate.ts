"use client";

import { toast } from "sonner";

import { useAnswer, useRunStatus, useView } from "./hooks";
import { useSession } from "./session";
import type { G0View, G1View, G2View, Role } from "./types";

type Views = { G0: G0View; G1: G1View; G2: G2View };

/** The gate a screen answers: its view, whether this person may answer now, and a way to answer that carries the
 * prompt's token (so an answer to a screen that has since changed is refused, not misapplied). */
export function useGate<G extends keyof Views>(runId: string, gate: G, roles: Role[]) {
  const status = useRunStatus(runId);
  const s = status.data;
  const here = !!s && s.gate === gate && (s.status === "awaiting" || s.status === "running");
  const view = useView(runId, here);
  const v = view.data && view.data.gate === gate ? (view.data as Views[G]) : null;
  const { user, has } = useSession();
  const answer = useAnswer(runId);
  const busy = !!s && (s.status === "running" || !!v?.busy || answer.isPending);
  const allowed = has(...roles) && !!user;
  const canAct = here && s?.status === "awaiting" && allowed && !busy && !!v;

  function send(command: Record<string, unknown>, done?: string, after?: () => void) {
    if (!v) return;
    answer.mutate(
      { ...command, token: v.token },
      {
        onSuccess: () => {
          if (done) toast.success(done);
          after?.();
        },
      },
    );
  }

  return { status: s, statusQuery: status, view: v, viewQuery: view, here, busy, allowed, canAct, send, sending: answer.isPending };
}
