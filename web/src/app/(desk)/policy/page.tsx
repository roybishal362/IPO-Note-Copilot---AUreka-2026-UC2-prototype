import type { Metadata } from "next";
import { Suspense } from "react";

import { Loading } from "@/components/kit";
import { PolicyScreen } from "@/components/screens/policy";

export const metadata: Metadata = { title: "Policy & parameters" };

export default function PolicyPage() {
  return (
    <Suspense fallback={<Loading />}>
      <PolicyScreen />
    </Suspense>
  );
}
