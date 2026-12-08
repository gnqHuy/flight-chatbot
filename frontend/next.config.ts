import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  reactCompiler: true,
  // Chỉ bản build trong Docker (Dockerfile đặt NEXT_OUTPUT_STANDALONE=1) xuất .next/standalone để chạy "node server.js"
  // với image nhỏ; build / "next start" trên máy giữ nguyên như cũ.
  output: process.env.NEXT_OUTPUT_STANDALONE === "1" ? "standalone" : undefined,
};

export default nextConfig;
