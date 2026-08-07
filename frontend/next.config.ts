import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Standalone output: `next build` emits .next/standalone with a self-contained server.js
  // (app code + minimal node_modules) that the Docker runtime stage copies verbatim.
  output: "standalone",
};

export default nextConfig;
