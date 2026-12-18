"use client";

// The pieces every data table on the desk shares: its toolbar, search box, filter switch, sticky header cells and
// the in-table section and empty rows.

import { cn } from "cn";
import { Search } from "lucide-react";
import type { ReactNode } from "react";

import { Input } from "@/components/ui/input";

export function Toolbar({ children }: { children: ReactNode }) {
  return <div className="flex flex-wrap items-center gap-2 border-b border-line px-3 py-2">{children}</div>;
}

export function SearchBox({ value, onChange, placeholder }: { value: string; onChange: (v: string) => void; placeholder: string }) {
  return (
    <div className="relative min-w-[220px] flex-1">
      <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-ink-4" />
      <Input
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder}
        aria-label={placeholder}
        className="h-8 bg-surface pl-8 text-[12.5px]"
      />
    </div>
  );
}

export function Segmented<T extends string>({
  value,
  onChange,
  options,
  label,
}: {
  value: T;
  onChange: (v: T) => void;
  options: [T, string, number?][];
  label?: string;
}) {
  return (
    <div className="flex rounded-md bg-paper p-0.5 ring-1 ring-inset ring-line" role="group" aria-label={label}>
      {options.map(([key, text, n]) => (
        <button
          key={key}
          type="button"
          onClick={() => onChange(key)}
          aria-pressed={value === key}
          className={cn(
            "whitespace-nowrap rounded-[5px] px-2.5 py-1 text-[12px] transition-colors",
            value === key ? "bg-surface font-medium text-ink shadow-sm" : "text-ink-3 hover:text-ink",
          )}
        >
          {text}
          {n !== undefined && <span className="num ml-1 text-ink-4">{n}</span>}
        </button>
      ))}
    </div>
  );
}

/** A header cell that stays under the top bar while the window scrolls (the panel needs overflow-clip, not hidden). */
export function Th({ children, className }: { children?: ReactNode; className?: string }) {
  return (
    <th
      className={cn(
        "sticky top-[52px] z-10 border-b border-line bg-surface-2 px-3 py-2 text-left text-[11px] font-semibold uppercase tracking-[0.05em] text-ink-3",
        className,
      )}
    >
      {children}
    </th>
  );
}

export function SectionRow({ cols, children }: { cols: number; children: ReactNode }) {
  return (
    <tr>
      <td colSpan={cols} className="border-b border-line bg-paper/60 px-4 py-1.5 text-[11.5px] font-semibold text-ink-2">
        {children}
      </td>
    </tr>
  );
}

export function EmptyRow({ cols, children }: { cols: number; children: ReactNode }) {
  return (
    <tr>
      <td colSpan={cols} className="px-4 py-10 text-center text-[13px] text-ink-3">
        {children}
      </td>
    </tr>
  );
}
