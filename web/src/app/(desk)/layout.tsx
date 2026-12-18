import { Suspense } from "react";

import { DeskShell, ShellSkeleton } from "@/components/shell/desk-shell";

// Everything behind sign-in. The shell reads the URL (active section, current run), so it renders in the browser;
// the prerendered page is the empty frame below.
export default function DeskLayout({ children }: { children: React.ReactNode }) {
  return (
    <Suspense fallback={<ShellSkeleton />}>
      <DeskShell>{children}</DeskShell>
    </Suspense>
  );
}
