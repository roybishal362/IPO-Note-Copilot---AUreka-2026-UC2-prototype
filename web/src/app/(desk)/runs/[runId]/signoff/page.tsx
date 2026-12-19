import type { Metadata } from "next";
import { Suspense } from "react";

import { Loading } from "@/components/kit";
import { SignoffScreen } from "@/components/screens/signoff";

export const metadata: Metadata = { title: "Sign-off" };

export default function SignoffPage() {
  return (
    <Suspense fallback={<Loading />}>
      <SignoffScreen />
    </Suspense>
  );
}
