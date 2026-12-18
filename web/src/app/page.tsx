import { redirect } from "next/navigation";

// next.config.ts redirects "/" before this renders; this is the fallback if that rule is ever removed.
export default function Home() {
  redirect("/runs");
}
