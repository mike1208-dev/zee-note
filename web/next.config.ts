import type { NextConfig } from "next";

// Plain files in out/, for Cloudflare Pages: every page runs in the browser, which calls the API itself
// (NEXT_PUBLIC_API_URL, lib/api.ts). The API lets only the web app's own addresses call it (ZEENOTE_WEB_ORIGINS)
const nextConfig: NextConfig = {
  output: "export",
};

export default nextConfig;
