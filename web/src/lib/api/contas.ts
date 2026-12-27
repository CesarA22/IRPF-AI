"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, irParaLogin, sessaoExpirou } from "./cliente";
import { CHAVE_SESSAO } from "./sessao";
import type { Conta, NovaConta, SenhaTemporaria } from "./tipos";

const CHAVE_CONTAS = ["contas"] as const;
/** Sem resposta neste tempo, a tela diz que não sabe se deu certo. */
const PRAZO_MS = 15_000;

/** As contas, na ordem da API (pelo nome). Só o admin as lê. */
export function useContas(admin: boolean) {
  return useQuery({
    queryKey: CHAVE_CONTAS,
    enabled: admin,
    queryFn: ({ signal }) => api<Conta[]>("/v1/admin/usuarios", { signal }),
  });
}

/** O que o admin pede sobre uma conta. */
export type PedidoDeConta =
  | { tipo: "criar"; nova: Pick<NovaConta, "usuario" | "nome"> }
  | { tipo: "renomear"; conta: Conta; nome: string }
  | { tipo: "redefinir" | "desativar" | "reativar"; conta: Conta };

const ROTA = "/v1/admin/usuarios";

function enviar(pedido: PedidoDeConta): Promise<Partial<SenhaTemporaria>> {
  const signal = AbortSignal.timeout(PRAZO_MS);
  if (pedido.tipo === "criar") {
    const corpo: NovaConta = { ...pedido.nova, papel: "usuario" };
    return api(ROTA, { method: "POST", corpo, signal });
  }
  const daConta = `${ROTA}/${encodeURIComponent(pedido.conta.id)}`;
  if (pedido.tipo === "redefinir") return api(`${daConta}/senha`, { method: "POST", signal });
  const corpo = pedido.tipo === "renomear" ? { nome: pedido.nome } : { ativa: pedido.tipo === "reativar" };
  return api(daConta, { method: "PATCH", corpo, signal });
}

/**
 * Criar, mudar o nome, redefinir a senha, desativar e reativar. A temporária vai direto a quem pediu, e não ao cache: ela só
 * existe no diálogo que a mostra. Com ou sem confirmação, a lista é relida, e também a sessão: o
 * nome pode ser o de quem está olhando.
 */
export function useMudarContas() {
  const queryClient = useQueryClient();
  const daqui = { mutationKey: ["contas"] };
  const { mutate, ...estado } = useMutation({
    ...daqui,
    mutationFn: (pedido: () => Promise<void>) => pedido(),
    onError: (erro) => {
      if (sessaoExpirou(erro)) irParaLogin();
    },
    onSettled: () => {
      for (const queryKey of [CHAVE_CONTAS, CHAVE_SESSAO]) void queryClient.invalidateQueries({ queryKey });
    },
    gcTime: 0,
  });
  const pedir = (pedido: PedidoDeConta, aoConfirmar: (resposta: Partial<SenhaTemporaria>) => void) => {
    // No cache, e não no que a tela mostra: ela só fica sabendo do primeiro clique depois do segundo.
    if (queryClient.isMutating(daqui) === 0) mutate(() => enviar(pedido).then(aoConfirmar));
  };
  return { ...estado, pedir };
}
