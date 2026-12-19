import type { Metadata } from "next";
import { Suspense } from "react";

import { Loading } from "@/components/kit";
import { FindingsScreen } from "@/components/screens/findings";

export const metadata: Metadata = { title: "Findings" };

export default function FindingsPage() {
  return (
    <Suspense fallback={<Loading />}>
      <FindingsScreen />
    </Suspense>
  );
}
