import type { Metadata } from "next";
import { Suspense } from "react";

import { Loading } from "@/components/kit";
import { WorkingScreen } from "@/components/screens/working";

export const metadata: Metadata = { title: "Working" };

export default function WorkingPage() {
  return (
    <Suspense fallback={<Loading />}>
      <WorkingScreen />
    </Suspense>
  );
}
