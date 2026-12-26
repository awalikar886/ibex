import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  ...(process.env.NEXT_STANDALONE === "1" || process.platform !== "win32"
    ? { output: "standalone" }
    : {}),
  distDir: process.env.NEXT_BUILD_DIR || ".next",
  typescript: {
    ignoreBuildErrors: false,
  },
};

export default nextConfig;
