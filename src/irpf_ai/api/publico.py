"""Política de texto do link público (#59): o snapshot congelado não leva dado pessoal.

Dois regimes, conforme quem escreveu o texto:

- **Escrito pelo usuário** (pergunta e título): nome próprio não é detectável com segurança,
  então vale lista permitida. Sai só a versão segura, com os termos de assunto do léxico e os
  códigos permitidos (`agents.titulo`, a mesma regra do título automático). Sem termo
  nenhum, o trecho é omitido. A mensagem leva `resumida: true`.
- **Escrito pelo sistema** (resposta e texto de citação, que vêm do grafo e do agente):
  saem e-mail, telefone, CPF e CNPJ. Pseudônimos e ids pessoais viram apelidos, e as palavras
  em maiúscula que a própria pergunta trouxe fora do léxico (eco de um nome) viram `[nome]`.

Refs de pessoa (`PessoaFisica:<id_pseudonimo>` e `<cpf:...>`) viram apelidos locais ao
snapshot (`PessoaFisica:pessoa-1`), agrupados pelo id. As outras refs não mudam.
"""

import re
import unicodedata
from collections.abc import Iterable
from typing import Any

from irpf_ai.agents.titulo import TITULO_VAZIO, termos_de_assunto, titulo_provisorio, validar
from irpf_ai.core.security import mascarar_pii, parece_documento

PERGUNTA_OMITIDA = "(pergunta omitida no link público)"
CPF_PUBLICO = "[CPF]"

_ID_PESSOAL = re.compile(r"(?:PessoaFisica:|<cpf:)([0-9a-f]{64})>?", re.IGNORECASE)
_TOKEN_CPF = re.compile(r"<cpf:[0-9a-f]+>", re.IGNORECASE)
_HEX64 = re.compile(r"(?<![0-9A-Za-z:])([0-9a-f]{64})(?![0-9A-Za-z])", re.IGNORECASE)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# Com DDD: "(11) 98765-4321", "11 98765 4321", "(00) 90000 - 0000", "+55 11 ...".
# Ponto ou vírgula só fecham a fronteira se vierem com dígito (número), não no fim da frase.
_FIM = r"(?![\d/-]|[.,]\d)"
_TELEFONE = re.compile(r"(?:\+?55\s*)?\(?(?<![\d/.-])\d{2}\)?\s*9?\d{4}\s*[-.]?\s*\d{4}" + _FIM)
# Sem DDD: "90000-0000", "9876 . 5432", "98765 4321" (o celular de 9 dígitos com espaço).
# Dois anos ("2024-2025", "2024 2025") são faixa fiscal, não telefone.
_TELEFONE_LOCAL = re.compile(
    r"(?<![\d/-])(?<!\d[.,])(9?\d{4})(\s*[-.]\s*|\s+(?=\d{4}" + _FIM + r"))(\d{4})" + _FIM
)
_ANO = re.compile(r"(?:19|20)\d{2}")
# Número logo depois de uma palavra de contato ("Central: 0800 000 0000"): sai qualquer formato
# com 8+ dígitos. Só o número colado à pista, não o texto inteiro (anos e CEP ficam).
_CONTATO_COM_NUMERO = re.compile(
    r"(\b(?:telefone|fone|celular|whats\s*app|zap|ligue|ligar|contato|tel|central|"
    r"atendimento|sac|ramal|fax|ouvidoria)\b[^\d\n.;\[\]]{0,20})(\+?\(?\d[\d\s().-]{6,}\d)",
    re.IGNORECASE,
)
_PALAVRA = re.compile(r"[^\W\d_][\w'-]*", re.UNICODE)
# Palavras comuns que não são nome: não contam como eco (senão "quais", "como" ou "faltam"
# viravam [nome] na resposta). Comparadas na forma normalizada (`_normal`).
_PALAVRAS_COMUNS = """
a as o os e é um uma uns umas de do da dos das no na nos nas em para por pra com sem sobre
ao aos à às que qual quais quanto quanta quantos quantas como onde quando porque quem cadê
me mostre mostra mostrar liste lista listar diga dizer explique explicar gere gerar faça
fazer calcule calcular compare comparar verifique verificar confira conferir existe existem
há tem têm temos tenho tinha tinham ter preciso precisa pode poderia posso quero gostaria
ver veja isso isto esse essa esses essas este esta estes estas aquele aquela ele ela eles
elas meu minha meus minhas nosso nossa seu sua seus suas dele dela deles delas oi olá bom
boa dia tarde noite obrigado obrigada sim não ok agora também ainda já só todos todas tudo
algum alguma alguns algumas nenhum nenhuma cada outro outra outros outras mais menos muito
muitos pouco foi foram ser são está estão estava era eram fica ficou falta faltam faltando
faltou encontrado encontrada encontrados encontradas encontrei achei aparece aparecem
declarou declararam declarado declarada declarados declaradas informou informado possui
possuem possuía consta constam registrado registrada valor valores total totais soma ano
anos mês meses data datas relatório resumo detalhe detalhes contribuinte contribuintes
titular titulares dependente dependentes pessoa pessoas cliente clientes caso casos item
itens tipo tipos número números documento documentos certo errado favor por favor
cpf cnpj nome telefone email e-mail mail pessoa id
"""


class _Apelidos:
    """Apelido estável, dentro de um snapshot, para cada id pessoal (o HMAC de 64 hex)."""

    def __init__(self) -> None:
        self._por_id: dict[str, str] = {}

    def de(self, id_pessoal: str) -> str:
        chave = id_pessoal.lower()
        if chave not in self._por_id:
            self._por_id[chave] = f"pessoa-{len(self._por_id) + 1}"
        return self._por_id[chave]

    def conhecido(self, id_pessoal: str) -> bool:
        return id_pessoal.lower() in self._por_id


def ref_publica(ref: str, apelidos: _Apelidos) -> str:
    achado = _ID_PESSOAL.search(ref)
    if achado is None:
        return ref
    return f"PessoaFisica:{apelidos.de(achado.group(1))}"


def _normal(palavra: str) -> str:
    """Forma de comparação: sem acento e em casefold ("FICTÍCIA" = "ficticia")."""
    sem_acento = unicodedata.normalize("NFKD", palavra)
    return "".join(c for c in sem_acento if not unicodedata.combining(c)).casefold()


_COMUNS = frozenset(_normal(p) for p in _PALAVRAS_COMUNS.split())


def _ecos_de_nome(perguntas: Iterable[str]) -> set[str]:
    """Formas normalizadas das palavras das perguntas que não são termo de assunto, código nem
    palavra comum: é o que um nome digitado pelo usuário (em qualquer caixa) vira, se a
    resposta o repetir. Cada parte de um nome composto conta sozinha."""
    ecos: set[str] = set()
    for pergunta in perguntas:
        # Tokens e ids pessoais não são palavras digitadas (o "cpf" de "<cpf:...>").
        limpa = _TOKEN_CPF.sub(" ", _ID_PESSOAL.sub(" ", pergunta))
        for palavra in _PALAVRA.findall(limpa):
            normal = _normal(palavra)
            if len(normal) >= 3 and normal not in _COMUNS and not termos_de_assunto(palavra):
                ecos.add(normal)
    return ecos


def _numero_de_contato(m: re.Match[str]) -> str:
    numero = m.group(2)
    anos = re.fullmatch(r"(?:19|20)\d{2}\s*[-/]?\s*(?:19|20)\d{2}", numero.strip())
    if anos is not None or sum(c.isdigit() for c in numero) < 8:
        return m.group(0)
    return m.group(1) + "[telefone]"


def _telefone_local(m: re.Match[str]) -> str:
    primeiro, separador, segundo = m.group(1), m.group(2), m.group(3)
    if _ANO.fullmatch(primeiro) and _ANO.fullmatch(segundo):
        return m.group(0)  # faixa de anos fiscais
    if len(primeiro) == 4 and separador.strip() == "":
        return m.group(0)  # 4 + 4 só com espaço: ambíguo demais (fica para a pista de contato)
    return "[telefone]"


def texto_do_sistema(texto: str | None, apelidos: _Apelidos, ecos: set[str]) -> str | None:
    """Resposta ou texto de citação, sem contato, documento, pseudônimo nem eco de nome."""
    if texto is None:
        return None

    def apelido(m: re.Match[str]) -> str:
        return (
            f"[{apelidos.de(m.group(1))}]"
            if m.group(0).lower().startswith("pessoa")
            else (CPF_PUBLICO)
        )

    saida = _ID_PESSOAL.sub(apelido, texto)
    saida = _TOKEN_CPF.sub(CPF_PUBLICO, saida)
    saida = _HEX64.sub(lambda m: f"[{apelidos.de(m.group(1))}]" if apelidos.conhecido(
        m.group(1)) else m.group(0), saida)  # fmt: skip
    # Documento antes de telefone: o regex de telefone comeria pedaços de um CNPJ.
    if parece_documento(saida):
        saida = mascarar_pii(saida)
    saida = _EMAIL.sub("[e-mail]", saida)
    saida = _TELEFONE.sub("[telefone]", saida)
    saida = _TELEFONE_LOCAL.sub(_telefone_local, saida)
    saida = _CONTATO_COM_NUMERO.sub(_numero_de_contato, saida)
    if ecos:
        saida = _PALAVRA.sub(
            lambda m: "[nome]" if _normal(m.group(0)) in ecos else m.group(0), saida
        )
    return saida


def _citacao_publica(
    citacao: dict[str, Any], apelidos: _Apelidos, ecos: set[str]
) -> dict[str, Any]:
    original = str(citacao.get("ref", ""))
    ref = ref_publica(original, apelidos)
    return {
        "ref": ref,
        # Ref de pessoa apelidada: o label acompanha (um Documento:<cpf:...> vira pessoa).
        "label": "PessoaFisica" if ref != original else citacao.get("label"),
        "texto": texto_do_sistema(citacao.get("texto"), apelidos, ecos),
        "status": citacao.get("status"),
    }


def pergunta_publica(texto: str) -> tuple[str, bool]:
    """(versão segura, resumida). Só termos de assunto e códigos; sem nenhum, omitida."""
    termos = termos_de_assunto(texto)
    if not termos:
        return PERGUNTA_OMITIDA, True
    return "Pergunta sobre " + ", ".join(termos), True


def titulo_publico(titulo: str, primeira_pergunta: str | None) -> str:
    """O título só sai se passar na validação do título automático (léxico, conectivos,
    códigos); senão, o título de regra da primeira pergunta."""
    if (seguro := validar(titulo)) is not None:
        return seguro
    if primeira_pergunta is None:
        return TITULO_VAZIO
    return titulo_provisorio(primeira_pergunta).texto


def snapshot_publico(titulo: str, linhas: list[dict[str, Any]]) -> dict[str, Any]:
    """O que o link público mostra: título, papel, conteúdo, data e as citações (ref, label,
    texto, status). Sem custo, Cypher, verificação, request_id nem ids internos, e sem dado
    pessoal (ver o docstring do módulo)."""
    apelidos = _Apelidos()
    perguntas = [linha["conteudo"] for linha in linhas if linha["papel"] == "user"]
    # Ids pessoais da conversa inteira primeiro: o mesmo id tem o mesmo apelido em qualquer
    # lugar, e um id solto no texto só é reconhecido se a conversa o conhece.
    for linha in linhas:
        for citacao in (linha.get("resultado") or {}).get("citations", []):
            ref_publica(str(citacao.get("ref", "")), apelidos)
        for achado in _ID_PESSOAL.finditer(linha["conteudo"]):
            apelidos.de(achado.group(1))
    ecos = _ecos_de_nome(perguntas)
    mensagens_publicas = []
    for linha in linhas:
        if linha["papel"] == "user":
            conteudo, resumida = pergunta_publica(linha["conteudo"])
            citacoes: list[dict[str, Any]] = []
        else:
            conteudo = texto_do_sistema(linha["conteudo"], apelidos, ecos) or ""
            resumida = False
            citacoes = [
                _citacao_publica(c, apelidos, ecos)
                for c in (linha.get("resultado") or {}).get("citations", [])
            ]
        mensagens_publicas.append(
            {
                "papel": linha["papel"],
                "conteudo": conteudo,
                "resumida": resumida,
                "criada_em": linha["criada_em"].isoformat(),
                "citacoes": citacoes,
            }
        )
    return {
        "titulo": titulo_publico(titulo, perguntas[0] if perguntas else None),
        "mensagens": mensagens_publicas,
    }
