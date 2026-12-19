import type { Metadata } from "next";
import { Suspense } from "react";

import { Loading } from "@/components/kit";
import { RunsScreen } from "@/components/screens/runs";

export const metadata: Metadata = { title: "IPO runs" };

export default function RunsPage() {
  return (
    <Suspense fallback={<Loading />}>
      <RunsScreen />
    </Suspense>
  );
}
