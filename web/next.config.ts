import type { NextConfig } from "next";

// The screens talk to the Python API on this machine. Proxying /api through the app keeps every call same-origin,
// so the session cookie stays httpOnly and SameSite=Strict and no cross-origin request is ever needed.
const API = process.env.IPO_NOTE_API ?? "http://127.0.0.1:8000";

const nextConfig: NextConfig = {
  cacheComponents: true,
  partialPrefetching: true,
  poweredByHeader: false,
  // The idle badge sits over the sidebar footer; errors and insights still show.
  devIndicators: false,
  experimental: {
    // Every screen sits behind sign-in and shows data the browser fetches from the engine, so there is no static
    // page content to validate; segments that want the check opt in with `export const instant = true`.
    instantInsights: { validationLevel: "manual-warning" },
  },
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
  async redirects() {
    return [{ source: "/", destination: "/runs", permanent: false }];
  },
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${API}/api/:path*` }];
  },
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Frame-Options", value: "DENY" },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "no-referrer" },
          { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
        ],
      },
    ];
  },
};

export default nextConfig;
