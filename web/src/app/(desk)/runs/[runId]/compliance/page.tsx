import type { Metadata } from "next";
import { Suspense } from "react";

import { Loading } from "@/components/kit";
import { ComplianceScreen } from "@/components/screens/compliance";

export const metadata: Metadata = { title: "Compliance" };

export default function CompliancePage() {
  return (
    <Suspense fallback={<Loading />}>
      <ComplianceScreen />
    </Suspense>
  );
}
