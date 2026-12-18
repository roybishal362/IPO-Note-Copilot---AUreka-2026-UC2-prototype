"use client";

import { useParams } from "next/navigation";

/** The run in the URL, decoded once. */
export function useRunId(): string {
  const params = useParams<{ runId: string }>();
  return decodeURIComponent(params.runId);
}

export const runHref = (runId: string, section = "") => `/runs/${encodeURIComponent(runId)}${section}`;
