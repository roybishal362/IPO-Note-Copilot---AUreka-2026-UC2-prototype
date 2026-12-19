import type { Metadata } from "next";
import { Suspense } from "react";

import { Loading } from "@/components/kit";
import { DocumentsScreen } from "@/components/screens/documents";

export const metadata: Metadata = { title: "Documents & policy" };

export default function DocumentsPage() {
  return (
    <Suspense fallback={<Loading />}>
      <DocumentsScreen />
    </Suspense>
  );
}
