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
_TELEFONE = re.compile(r"(?:\+?55\s*)?\(?\b\d{2}\)?\s*9?\d{4}[-.\s]?\d{4}\b")
_PISTA_DE_CONTATO = re.compile(
    r"\b(?:telefone|fone|celular|whats\s*app|whatsapp|zap|ligue|ligar|contato|tel)\b",
    re.IGNORECASE,
)
_DIGITOS_LONGOS = re.compile(r"\+?\(?\d[\d\s().-]{6,}\d")
_PALAVRA = re.compile(r"[^\W\d_][\w'-]*", re.UNICODE)
# Palavras comuns que aparecem com maiúscula no começo da pergunta e não são nome: não contam
# como eco (senão "Quais", "Como" ou "Oi" viravam [nome] na resposta).
_COMUNS = frozenset(
    [
        "a",
        "as",
        "o",
        "os",
        "e",
        "é",
        "um",
        "uma",
        "uns",
        "umas",
        "de",
        "do",
        "da",
        "dos",
        "das",
        "no",
        "na",
        "nos",
        "nas",
        "em",
        "para",
        "por",
        "pra",
        "com",
        "sem",
        "sobre",
        "que",
        "qual",
        "quais",
        "quanto",
        "quanta",
        "quantos",
        "quantas",
        "como",
        "onde",
        "quando",
        "porque",
        "por",
        "que",
        "quem",
        "me",
        "mostre",
        "mostra",
        "liste",
        "lista",
        "diga",
        "explique",
        "gere",
        "faça",
        "calcule",
        "compare",
        "verifique",
        "existe",
        "existem",
        "há",
        "tem",
        "temos",
        "tenho",
        "preciso",
        "pode",
        "poderia",
        "posso",
        "quero",
        "gostaria",
        "isso",
        "isto",
        "esse",
        "essa",
        "este",
        "esta",
        "aquele",
        "aquela",
        "ele",
        "ela",
        "eles",
        "elas",
        "meu",
        "minha",
        "nosso",
        "nossa",
        "seu",
        "sua",
        "oi",
        "olá",
        "ola",
        "bom",
        "boa",
        "dia",
        "tarde",
        "noite",
        "obrigado",
        "obrigada",
        "sim",
        "não",
        "nao",
        "ok",
        "e",
        "agora",
        "também",
        "ainda",
        "já",
        "só",
        "todos",
        "todas",
        "algum",
        "alguma",
        "nenhum",
        "nenhuma",
        "cada",
        "outro",
        "outra",
    ]
)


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


def _ecos_de_nome(perguntas: Iterable[str]) -> set[str]:
    """Palavras com maiúscula das perguntas que não são termo de assunto nem código: é o
    que um nome digitado pelo usuário vira, se a resposta o repetir."""
    ecos: set[str] = set()
    for pergunta in perguntas:
        for palavra in _PALAVRA.findall(pergunta):
            if (
                len(palavra) >= 2
                and palavra[0].isupper()
                and palavra.lower() not in _COMUNS
                and not termos_de_assunto(palavra)
            ):
                ecos.add(palavra)
    return ecos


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
    if _PISTA_DE_CONTATO.search(saida):
        saida = _DIGITOS_LONGOS.sub(
            lambda m: "[telefone]" if sum(c.isdigit() for c in m.group(0)) >= 8 else m.group(0),
            saida,
        )
    if ecos:
        saida = _PALAVRA.sub(lambda m: "[nome]" if m.group(0) in ecos else m.group(0), saida)
    return saida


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
                {
                    "ref": ref_publica(str(c.get("ref", "")), apelidos),
                    "label": c.get("label"),
                    "texto": texto_do_sistema(c.get("texto"), apelidos, ecos),
                    "status": c.get("status"),
                }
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
