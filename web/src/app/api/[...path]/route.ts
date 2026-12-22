import { repassar } from "@/server/proxy-api";

async function handler(request: Request, { params }: RouteContext<"/api/[...path]">) {
  const { path } = await params;
  return repassar(request, path, { apiUrl: process.env.API_INTERNAL_URL });
}

export { handler as GET, handler as POST, handler as PATCH, handler as DELETE };
