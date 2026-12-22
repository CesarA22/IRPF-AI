import { repassar } from "@/server/proxy-api";
import { saltosConfiaveis } from "@/server/sessao";

async function handler(request: Request, { params }: RouteContext<"/api/[...path]">) {
  const { path } = await params;
  return repassar(request, path, {
    apiUrl: process.env.API_INTERNAL_URL,
    saltosConfiaveis: saltosConfiaveis(process.env.TRUSTED_PROXY_HOPS),
  });
}

export { handler as GET, handler as POST, handler as PATCH, handler as DELETE };
