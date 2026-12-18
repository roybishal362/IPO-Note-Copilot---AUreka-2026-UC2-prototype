import { cn } from "cn";

/** The product mark: a page with its corner turned, and a tick. Drawn, so it stays sharp at any size. */
export function BrandMark({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 32 32" className={cn("shrink-0", className)} aria-hidden>
      <rect width="32" height="32" rx="7" fill="#0E7C7B" />
      <path d="M10 7.5h8.5l4.5 4.5v12.5a1.5 1.5 0 0 1-1.5 1.5h-11.5A1.5 1.5 0 0 1 8.5 24.5V9A1.5 1.5 0 0 1 10 7.5Z" fill="#fff" />
      <path d="M18.5 7.5V12h4.5" fill="#B5E3DF" />
      <path d="M12 18.4l2.6 2.6 5.4-5.6" fill="none" stroke="#13294B" strokeWidth="2.1" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}
