"use client";

// The files a version is made of: what each one is, its icon, and the menu that downloads them. One place, so the IC
// note and the sign-off name the same file the same way.

import { Download, FileJson, FileSpreadsheet, FileText } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { fileUrl } from "@/lib/api";
import { bytes, dateTime } from "@/lib/format";
import type { Bundle, BundleFile, VersionsResponse } from "@/lib/types";

export type FileGroup = "committee" | "record";

const RECORD: Record<string, string> = {
  "run.json": "Run summary: fingerprint, board, as-of date, outcome",
  "exceptions.json": "Every finding, with how it was settled",
  "compliance.json": "Every policy test, with its reading and outcome",
  "metrics.json": "Every calculation, with its formula and inputs",
  "checks.json": "Every cross-check between figures",
  "reconciliation.json": "Reconciliation with the bank's own working",
};

/** What a rendered file is, read from the name the engine gives it. */
export function fileKind(name: string): { label: string; group: FileGroup; order: number } {
  const n = name.toLowerCase();
  const ext = n.split(".").pop();
  const format = ext === "docx" ? "Word" : ext === "pdf" ? "PDF" : ext === "xlsx" ? "Excel" : (ext ?? "").toUpperCase();
  if (n.startsWith("ic_note_")) return { label: `IC note · ${format}`, group: "committee", order: ext === "pdf" ? 1 : 0 };
  if (n.startsWith("ipo_working_")) return { label: "Working · Excel, formulas kept", group: "committee", order: 2 };
  if (n.startsWith("exception_report_"))
    return { label: `Exception report · ${format}`, group: "committee", order: ext === "xlsx" ? 3 : ext === "docx" ? 4 : 5 };
  return { label: RECORD[n] ?? "Machine-readable record", group: "record", order: 10 + Object.keys(RECORD).indexOf(n) };
}

export function sortFiles(files: BundleFile[]): BundleFile[] {
  return [...files].sort((a, b) => fileKind(a.name).order - fileKind(b.name).order || a.name.localeCompare(b.name));
}

export function FileIcon({ name, className }: { name: string; className?: string }) {
  const ext = name.split(".").pop()?.toLowerCase();
  if (ext === "xlsx") return <FileSpreadsheet className={className ?? "text-green-700"} />;
  if (ext === "json") return <FileJson className={className ?? "text-ink-3"} />;
  if (ext === "pdf") return <FileText className={className ?? "text-red-700"} />;
  return <FileText className={className ?? "text-navy-700"} />;
}

/** The version the note shows: the one written from the current figures, else the latest. */
export function pickBundle(vs: VersionsResponse | undefined, issued: number | null): Bundle | null {
  if (!vs?.versions.length) return null;
  const sorted = [...vs.versions].sort((a, b) => a.version - b.version);
  return (issued !== null ? sorted.find((v) => v.version === issued) : null) ?? sorted.at(-1) ?? null;
}

export function Downloads({ runId, bundle, current }: { runId: string; bundle: Bundle | null; current: boolean }) {
  if (!bundle)
    return (
      <Tooltip>
        <TooltipTrigger asChild>
          <span tabIndex={0} className="rounded-md">
            <Button variant="outline" disabled>
              <Download /> Download
            </Button>
          </span>
        </TooltipTrigger>
        <TooltipContent className="max-w-64">
          The note, the working and the exception report are written as files when the review is completed at gate G1.
        </TooltipContent>
      </Tooltip>
    );
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="outline">
          <Download /> Download
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-[360px]">
        <DropdownMenuLabel className="text-[12px]">
          Version {bundle.version}
          <span className="font-normal text-ink-4">
            {current ? ` · written ${dateTime(bundle.rendered_at)}` : " · as written, before the latest change"}
          </span>
        </DropdownMenuLabel>
        {sortFiles(bundle.files).map((f) => (
          <DropdownMenuItem key={f.name} asChild>
            <a href={fileUrl(runId, bundle.version, f.name)} download={f.name} className="gap-2.5">
              <FileIcon name={f.name} />
              <span className="min-w-0 flex-1">
                <span className="block truncate text-[12.5px]">{f.name}</span>
                <span className="block truncate text-[11px] text-ink-4">{fileKind(f.name).label}</span>
              </span>
              <span className="num shrink-0 text-[11.5px] text-ink-4">{bytes(f.bytes)}</span>
            </a>
          </DropdownMenuItem>
        ))}
        <DropdownMenuSeparator />
        <p className="px-2 py-1.5 text-[11.5px] leading-snug text-ink-4">
          A file is served only if its SHA-256 still matches the one recorded when it was written, and each download is
          recorded in the audit trail.
        </p>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
