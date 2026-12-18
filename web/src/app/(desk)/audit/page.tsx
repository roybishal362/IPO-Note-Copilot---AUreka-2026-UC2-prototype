import type { Metadata } from "next";
import { Suspense } from "react";

import { Loading } from "@/components/kit";
import { AuditScreen } from "@/components/screens/audit";

export const metadata: Metadata = { title: "Audit trail" };

export default function AuditPage() {
  return (
    <Suspense fallback={<Loading />}>
      <AuditScreen />
    </Suspense>
  );
}
