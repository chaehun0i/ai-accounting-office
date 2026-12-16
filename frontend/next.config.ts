// 브라우저의 /api 요청만 백엔드로 전달한다. 접속 정보나 경로가 섞인 주소는 거부한다.
import type { NextConfig } from "next";

const origin = process.env.BACKEND_API_ORIGIN ?? "http://127.0.0.1:8000";
const parsed = new URL(origin);
if (!["http:", "https:"].includes(parsed.protocol) || parsed.username || parsed.password || parsed.search || parsed.hash || parsed.pathname !== "/") {
  throw new Error("백엔드 주소는 로그인 정보와 경로가 없는 HTTP(S) origin으로 설정해 주세요.");
}
const nextConfig: NextConfig = {
  output: process.env.NEXT_STANDALONE === "1" ? "standalone" : undefined,
  poweredByHeader: false,
  reactStrictMode: true,
  async rewrites() { return [{ source: "/api/:path*", destination: `${parsed.origin}/:path*` }]; },
};
export default nextConfig;
