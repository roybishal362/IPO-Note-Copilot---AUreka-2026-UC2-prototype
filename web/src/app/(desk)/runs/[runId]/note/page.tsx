import type { Metadata } from "next";
import { Suspense } from "react";

import { Loading } from "@/components/kit";
import { NoteScreen } from "@/components/screens/note";

export const metadata: Metadata = { title: "IC note" };

export default function NotePage() {
  return (
    <Suspense fallback={<Loading />}>
      <NoteScreen />
    </Suspense>
  );
}
