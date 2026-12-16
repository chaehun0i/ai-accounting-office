import { NextResponse, type NextRequest } from "next/server";

export function proxy(request: NextRequest) {
  // 요청을 전달할 때 인증 정보와 조회 조건이 로그에 남지 않도록 한다.
  console.info(`[frontend] ${request.method} ${request.nextUrl.pathname}`);
  return NextResponse.next();
}

export const config = {
  matcher: ["/", "/((?!_next/static|_next/image|favicon.ico).*)"],
};
