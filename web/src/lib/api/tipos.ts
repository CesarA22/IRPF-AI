/**
 * Tipos do contrato com a API (issues #59 e #60, ADR 0002).
 *
 * Escritos à mão a partir do contrato fechado com o Forja e o Sinapse. Quando o OpenAPI das
 * rotas de conversa for publicado, este arquivo passa a ser gerado por `openapi-typescript`.
 */

export type TituloOrigem = "provisorio" | "automatico" | "manual";

export interface ConversaResumo {
  /** Hex de 32 caracteres: o mesmo `conversation_id` do chat. */
  id: string;
  titulo: string;
  titulo_origem: TituloOrigem;
  arquivada: boolean;
  compartilhada: boolean;
  /** ISO 8601 em UTC. */
  criada_em: string;
  /** Só muda com turno novo: renomear ou arquivar não reordena a lista. */
  atualizada_em: string;
  /** Só na busca, quando o termo casa no conteúdo. Já pseudonimizado. */
  trecho?: string | null;
}

/** O que a API responde ao excluir. Até `desfazer_ate`, ela ainda devolve a conversa. */
export interface ConversaExcluida {
  excluida_em: string;
  desfazer_ate: string;
}

export interface PaginaConversas {
  itens: ConversaResumo[];
  proximo_cursor: string | null;
}

export type ValorJson = string | number | boolean | null | ValorJson[] | { [chave: string]: ValorJson };

/** `rejeitado` nunca é citado (regra de produto 5), então não existe aqui. */
export type StatusCitavel = "aprovado" | "proposto";
export type OrigemElemento = "manual" | "llm" | "embedding" | "cypher";

export interface Citacao {
  /** `Label:chave`, com a chave estável do ADR 0001, ou `Consulta:<n>`. */
  ref: string;
  label: string;
  /** null: nó sem ciclo de aprovação (Grafo 2 e consultas). */
  status: StatusCitavel | null;
  origem: OrigemElemento | null;
  texto: string | null;
  props: Record<string, ValorJson>;
}

export type Natureza = "fato_grafo" | "norma" | "orientacao_receita" | "interpretacao_escritorio";

export interface Afirmacao {
  texto: string;
  citacoes: string[];
  natureza: Natureza;
  /** Fato renderizado por ferramenta (`codigo`) ou prosa do modelo (`llm`). */
  origem: "codigo" | "llm";
  confianca: number | null;
  /** Ex.: `proposto`, `fora_de_vigencia`. */
  sinalizacoes: string[];
}

export interface Tabela {
  titulo: string;
  colunas: string[];
  linhas: string[][];
  citacoes_por_linha: string[][];
}

export interface PassoVerificacao {
  camada: 1 | 2 | 3;
  regra: string;
  ok: boolean;
  detalhe: string | null;
  refs: string[];
}

export type MotivoAbstencao =
  | "sem_contexto"
  | "citacao_invalida"
  | "numero_divergente"
  | "nao_sustentada"
  | "fonte_nao_aprovada"
  | "consulta_vazia"
  | "fora_de_escopo"
  | "entrada_com_pii"
  | "prazo_esgotado";

export type EstadoTurno = "pendente" | "respondida" | "erro" | "interrompida";

/**
 * A API manda todos os campos nas duas mensagens, com `null` no que não é do papel. Os tipos abaixo
 * descrevem só o que vale em cada papel: decida sempre por `papel`, nunca pela presença de um campo.
 */
interface MensagemBase {
  id: number;
  /** Hex de 32. A pergunta e a resposta do mesmo turno têm o mesmo valor. */
  turno_id: string;
  conteudo: string;
  criada_em: string;
  request_id: string | null;
}

export interface MensagemUsuario extends MensagemBase {
  papel: "user";
  estado: EstadoTurno;
  erro_codigo: string | null;
}

export interface MensagemAssistente extends MensagemBase {
  papel: "assistant";
  afirmacoes: Afirmacao[];
  citacoes: Citacao[];
  tabelas: Tabela[];
  verificacao: PassoVerificacao[];
  confianca: number;
  abstencao: MotivoAbstencao | null;
}

export type Mensagem = MensagemUsuario | MensagemAssistente;

/**
 * O link público de uma conversa (`POST /v1/conversas/{id}/compartilhar`). Só existe um por
 * conversa, e ele mostra a conversa como estava em `criado_em`.
 */
export interface LinkPublico {
  /** Abre `/c/<token>`. 43 caracteres de base64 de URL. */
  token: string;
  /** ISO 8601 em UTC. */
  criado_em: string;
}

export interface Conversa extends ConversaResumo {
  mensagens: Mensagem[];
  compartilhamento: LinkPublico | null;
}

/**
 * O link público somente leitura (`GET /v1/compartilhados/{token}`, a única rota sem sessão): o
 * retrato da conversa no momento em que foi compartilhada. Sem custo, consulta ao grafo,
 * verificação, `request_id` nem ids internos, e sem dado pessoal: a API troca nomes por `[nome]`
 * e CPF por `[CPF]`.
 */
export interface CitacaoPublica {
  /** `Label:chave`. Ref de pessoa chega como apelido do retrato (`PessoaFisica:pessoa-1`). */
  ref: string;
  label: string;
  texto: string | null;
  status: StatusCitavel | null;
}

export interface MensagemPublica {
  papel: "user" | "assistant";
  conteudo: string;
  /**
   * Pergunta: sai só a versão segura (termos de assunto e códigos) ou a indicação de omitida,
   * nunca o texto digitado.
   */
  resumida: boolean;
  criada_em: string;
  citacoes: CitacaoPublica[];
}

export interface Compartilhado {
  titulo: string;
  compartilhado_em: string;
  mensagens: MensagemPublica[];
}

export interface LoginRequest {
  usuario: string;
  senha: string;
}

export interface TrocaDeSenha {
  senha_atual: string;
  senha_nova: string;
}

export interface Sessao {
  /** O id da conta, o mesmo da gestão de usuários. */
  id: string;
  /** O login, em minúsculas. */
  usuario: string;
  /** O nome de exibição: o da saudação. */
  nome: string;
  papel: "admin" | "usuario";
  /** Com ela, a API só aceita ler e encerrar a sessão e trocar a senha. */
  troca_de_senha_obrigatoria: boolean;
  /** Vai no header `X-CSRF-Token` de toda mutação. Fica só em memória. */
  csrf_token: string;
}

/** Uma conta, como o admin a vê (`GET /v1/admin/usuarios`). As datas são ISO 8601 em UTC. */
export interface Conta {
  id: string;
  usuario: string;
  nome: string;
  papel: Sessao["papel"];
  ativa: boolean;
  troca_de_senha_obrigatoria: boolean;
  criada_em: string;
  ultimo_acesso_em: string | null;
  senha_alterada_em: string | null;
  /** Até quando vale a temporária que a pessoa ainda não trocou, ou null se não há uma. */
  senha_temporaria_expira_em: string | null;
}

export interface NovaConta {
  usuario: string;
  nome: string;
  papel: Sessao["papel"];
}

/** A senha que o sistema gerou. Só aparece nesta resposta. */
export interface SenhaTemporaria {
  senha_temporaria: string;
  expira_em: string;
}

export interface CorpoErro {
  error: { code: string; message: string; request_id?: string; details?: unknown[] };
}
