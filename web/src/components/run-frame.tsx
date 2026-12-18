"use client";

import type { ReactNode } from "react";

import { InspectorProvider } from "@/components/inspector";
import { useRunId } from "@/lib/use-run-id";

/** Everything inside one run shares the inspector, so a figure opened on any screen shows the same evidence. */
export function RunFrame({ children }: { children: ReactNode }) {
  const runId = useRunId();
  return (
    <InspectorProvider key={runId} runId={runId}>
      {children}
    </InspectorProvider>
  );
}
