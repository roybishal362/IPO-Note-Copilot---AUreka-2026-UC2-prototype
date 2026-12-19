import type { Metadata } from "next";
import { Suspense } from "react";

import { Loading } from "@/components/kit";
import { OverviewScreen } from "@/components/screens/overview";

export const metadata: Metadata = { title: "Run overview" };

export default function RunOverviewPage() {
  return (
    <Suspense fallback={<Loading />}>
      <OverviewScreen />
    </Suspense>
  );
}
