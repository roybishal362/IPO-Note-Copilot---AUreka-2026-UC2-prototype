import type { Metadata } from "next";
import { Suspense } from "react";

import { SignInScreen } from "@/components/screens/sign-in";

export const metadata: Metadata = { title: "Sign in" };

export default function SignInPage() {
  return (
    <Suspense fallback={<div className="min-h-screen bg-paper" />}>
      <SignInScreen />
    </Suspense>
  );
}
