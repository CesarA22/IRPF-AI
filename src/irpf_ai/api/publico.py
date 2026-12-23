"""Política de texto do link público (#59): o snapshot congelado não leva dado pessoal.

Dois regimes, conforme quem escreveu o texto:

- **Escrito pelo usuário** (pergunta e título): nome próprio não é detectável com segurança,
  então vale lista permitida. Sai só a versão segura, com os termos de assunto do léxico e os
  códigos permitidos (`agents.titulo`, a mesma regra do título automático). Sem termo
  nenhum, o trecho é omitido. A mensagem leva `resumida: true`.
- **Escrito pelo sistema** (resposta e texto de citação, que vêm do grafo e do agente):
  saem e-mail, telefone, CPF e CNPJ. Pseudônimos e ids pessoais viram apelidos, e as palavras
  que a própria pergunta trouxe fora do vocabulário conhecido (eco de um nome) viram `[nome]`.
  O vocabulário conhecido é o léxico de assunto do título, o do Grafo 1 e o português comum
  (`nao_nomes.yaml`). Dentro de um nome composto da pergunta (depois de "titular", ao lado de
  uma palavra desconhecida ou em sequência com maiúscula), até palavra do vocabulário é nome:
  sai da resposta, a não ser que esteja ao lado de outro termo do domínio ("fontes pagadoras").

Refs de pessoa (`PessoaFisica:<id_pseudonimo>` e `<cpf:...>`) viram apelidos locais ao
snapshot (`PessoaFisica:pessoa-1`), agrupados pelo id. As outras refs não mudam.
"""

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

import yaml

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
NAO_NOMES = Path(__file__).with_name("nao_nomes.yaml")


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


@cache
def _listas() -> dict[str, frozenset[str]]:
    """As listas de `nao_nomes.yaml`, normalizadas; as expressões como "palavra palavra"
    (`expressoes` junta as fiscais e as conhecidas)."""
    dados = yaml.safe_load(NAO_NOMES.read_text(encoding="utf-8"))
    chaves = (
        "grafo1", "funcionais", "substantivos", "pistas_de_pessoa", "siglas",
        "marcadores_de_empresa",
    )  # fmt: skip
    listas = {c: frozenset(_normal(p) for p in dados[c].split()) for c in chaves}
    for chave in ("expressoes_fiscais", "expressoes_conhecidas"):
        listas[chave] = frozenset(" ".join(_normal(p) for p in e.split()) for e in dados[chave])
    listas["expressoes"] = listas["expressoes_fiscais"] | listas["expressoes_conhecidas"]
    return listas


def _vocabulario() -> tuple[frozenset[str], frozenset[str]]:
    """(Grafo 1 e substantivos comuns, que podem compor um nome; palavras funcionais, que não
    podem)."""
    listas = _listas()
    return listas["grafo1"] | listas["substantivos"], listas["funcionais"]


def _nao_nomes() -> frozenset[str]:
    """Vocabulário que sozinho nunca conta como eco de nome (senão "quais", "financiamento" ou
    "barco" viravam [nome]). Dentro de um nome composto, os substantivos e o Grafo 1 contam
    (`_nomes_na_pergunta`); as palavras funcionais, nunca."""
    nominais, funcionais = _vocabulario()
    return nominais | funcionais


_PALAVRAS_DE_UM_NOME = 4
# Entre a pista e o nome pode haver rótulo, travessão ou abertura de aspas ("titular: Fulana",
# "titular “Fulana”"); depois de abreviação, o ponto ("sra. Fulana"). Ponto final, não.
_ENTRE_PISTA_E_NOME = re.compile(r"\s*[:,\u2013\u2014-]?\s*[\"\u201c\u00ab'\u2018\u201e]?\s*")
_ABREVIACOES = frozenset({"sr", "sra", "srta", "dr", "dra"})
# Código (TI-IMOVEL, SINT-CT-001, V04): maiúscula de código não é nome.
_CODIGO = re.compile(r"[A-Z0-9]+(?:-[A-Z0-9]+)+")


def _sequencias_com_maiuscula(
    palavras: list[tuple[re.Match[str], int]], normais: list[str], elegivel: list[bool]
) -> set[int]:
    """Posições em sequência (mesma corrida) de 2+ palavras elegíveis com inicial maiúscula,
    tirando a expressão conhecida de duas palavras ("Fontes Pagadoras", "Receita Federal") e a
    sequência que tem marcador de empresa ("Boreal Corretora")."""
    listas = _listas()
    expressoes, empresa = listas["expressoes"], listas["marcadores_de_empresa"]
    achadas: set[int] = set()
    k = 0
    while k < len(palavras):
        fim = k
        while (
            fim + 1 < len(palavras)
            and elegivel[fim]
            and elegivel[fim + 1]
            and palavras[fim + 1][1] == palavras[k][1]
        ):
            fim += 1
        trecho = range(k, fim + 1)
        conhecida = fim == k + 1 and f"{normais[k]} {normais[fim]}" in expressoes
        if fim > k and not conhecida and not any(normais[j] in empresa for j in trecho):
            achadas |= set(trecho)
        k = fim + 1
    return achadas


def _ligada_a_pista(pista: re.Match[str], seguinte: re.Match[str], mesma_corrida: bool) -> bool:
    """A palavra `seguinte` começa o nome anunciado pela `pista`, mesmo com rótulo ou aspas."""
    if mesma_corrida:
        return True
    entre = pista.string[pista.end() : seguinte.start()]
    if _normal(pista.group(0)) in _ABREVIACOES and entre.startswith("."):
        entre = entre[1:]
    return _ENTRE_PISTA_E_NOME.fullmatch(entre) is not None


@dataclass(frozen=True)
class _Ecos:
    """O que a resposta não pode repetir.

    `desconhecidas`: palavras da pergunta fora do vocabulário e do léxico; saem sempre.
    `do_vocabulario`: palavras do vocabulário que, na pergunta, faziam parte de um nome
    ("Custódia Fontes"); saem, a não ser que a resposta as use ao lado de outro termo do
    domínio ("fontes pagadoras").
    """

    desconhecidas: frozenset[str]
    do_vocabulario: frozenset[str]


def _corridas(texto: str) -> list[tuple[re.Match[str], int]]:
    """Palavras do texto com o número da corrida: palavras separadas só por espaço ficam na
    mesma corrida; pontuação, número ou marcador entre elas abre outra."""
    saida: list[tuple[re.Match[str], int]] = []
    corrida, fim = 0, None
    for m in _PALAVRA.finditer(texto):
        if fim is not None and texto[fim : m.start()].strip():
            corrida += 1
        saida.append((m, corrida))
        fim = m.end()
    return saida


def _nomes_na_pergunta(palavras: list[tuple[re.Match[str], int]]) -> set[int]:
    """Posições das palavras que formam nome composto: as que seguem uma pista de pessoa (mesmo
    depois de rótulo, abreviação ou aspas), as vizinhas de uma palavra desconhecida e as em
    sequência de 2+ com inicial maiúscula, fora das expressões fiscais. Só palavras sem dígito
    e que não sejam funcionais (conectivo, verbo, pronome) entram; substantivo comum entra
    ("Fulano Salas", "sr. Seguro")."""
    nominais, funcionais = _vocabulario()
    pistas = _listas()["pistas_de_pessoa"]
    normais = [_normal(m.group(0)) for m, _ in palavras]

    def pode_ser_nome(k: int) -> bool:
        palavra = palavras[k][0].group(0)
        return (
            not any(c.isdigit() for c in palavra)
            and normais[k] not in funcionais
            and normais[k] not in pistas
        )

    def desconhecida(k: int) -> bool:
        palavra = palavras[k][0].group(0)
        return (
            len(normais[k]) >= 3
            and normais[k] not in nominais | funcionais
            and not termos_de_assunto(palavra)
        )

    def estender(k: int, passo: int, limite: int) -> set[int]:
        achadas: set[int] = set()
        j = k + passo
        while (
            0 <= j < len(palavras)
            and palavras[j][1] == palavras[k][1]
            and pode_ser_nome(j)
            and len(achadas) < limite
        ):
            achadas.add(j)
            j += passo
        return achadas

    no_nome: set[int] = set()
    for k in range(len(palavras)):
        if normais[k] in pistas:
            j = k + 1
            ligada = j < len(palavras) and _ligada_a_pista(
                palavras[k][0], palavras[j][0], palavras[j][1] == palavras[k][1]
            )
            if ligada and pode_ser_nome(j):
                no_nome |= {j} | estender(j, 1, _PALAVRAS_DE_UM_NOME - 1)
        elif desconhecida(k):
            no_nome |= {k} | estender(k, -1, 3) | estender(k, 1, 3)
    elegivel = [
        palavras[k][0].group(0)[0].isupper() and pode_ser_nome(k) for k in range(len(palavras))
    ]
    no_nome |= _sequencias_com_maiuscula(palavras, normais, elegivel)
    return no_nome


def _ecos_de_nome(perguntas: Iterable[str]) -> _Ecos:
    """O que um nome digitado pelo usuário (em qualquer caixa, com ou sem acento) vira, se a
    resposta o repetir: as palavras desconhecidas e as do vocabulário que formavam um nome."""
    desconhecidas: set[str] = set()
    do_vocabulario: set[str] = set()
    conhecidas = _nao_nomes()
    for pergunta in perguntas:
        # Tokens e ids pessoais não são palavras digitadas (o "cpf" de "<cpf:...>").
        limpa = _TOKEN_CPF.sub(" ", _ID_PESSOAL.sub(" ", pergunta))
        palavras = _corridas(limpa)
        for k in _nomes_na_pergunta(palavras):
            palavra = palavras[k][0].group(0)
            normal = _normal(palavra)
            if len(normal) < 3:
                continue
            if normal in conhecidas or termos_de_assunto(palavra):
                do_vocabulario.add(normal)
            else:
                desconhecidas.add(normal)
        for m, _ in palavras:
            normal = _normal(m.group(0))
            if len(normal) >= 3 and normal not in conhecidas and not termos_de_assunto(m.group(0)):
                desconhecidas.add(normal)
    return _Ecos(frozenset(desconhecidas), frozenset(do_vocabulario - desconhecidas))


def _sem_ecos(texto: str, ecos: _Ecos) -> str:
    """Troca por [nome] o que pode ser nome. Regra da rodada 4 do #125 (decisão do Maestro):
    na dúvida, mascara.

    - Palavra desconhecida que a pergunta trouxe: sempre.
    - Palavra do vocabulário que, na pergunta, era parte de um nome: com maiúscula, sempre; em
      minúsculas, só em posição de nome (depois de pista de pessoa ou ao lado de um token
      mascarado). Fora disso, é uso comum ("duas salas", "fontes pagadoras").
    - Qualquer palavra com maiúscula, mesmo do vocabulário, depois de pista de pessoa, ao lado
      de um token mascarado ou em sequência de 2+ com maiúscula.

    Ficam de fora a expressão fiscal conhecida de duas palavras ("Fontes Pagadoras"), as
    palavras funcionais (artigo, preposição, verbo) e os códigos (TI-IMOVEL, CT-001)."""
    listas = _listas()
    funcionais, pistas = listas["funcionais"], listas["pistas_de_pessoa"]
    expressoes, siglas = listas["expressoes"], listas["siglas"]
    palavras = _corridas(texto)
    normais = [_normal(m.group(0)) for m, _ in palavras]
    total = len(palavras)

    def juntas(a: int, b: int) -> bool:
        return 0 <= a < total and 0 <= b < total and palavras[a][1] == palavras[b][1]

    def expressao(a: int, b: int) -> bool:
        return juntas(a, b) and f"{normais[a]} {normais[b]}" in expressoes

    def em_expressao(k: int) -> bool:
        return expressao(k - 1, k) or expressao(k, k + 1)

    def maiuscula(k: int) -> bool:
        palavra = palavras[k][0].group(0)
        return (
            palavra[0].isupper()
            and not any(c.isdigit() for c in palavra)
            and _CODIGO.fullmatch(palavra) is None
            and not (palavra.isupper() and normais[k] in siglas)
            and normais[k] not in funcionais
            and normais[k] not in pistas
        )

    def depois_de_pista(k: int) -> bool:
        return (
            k > 0
            and normais[k - 1] in pistas
            and _ligada_a_pista(palavras[k - 1][0], palavras[k][0], juntas(k - 1, k))
        )

    sai = [False] * total
    for k in range(total):
        if normais[k] in ecos.desconhecidas:
            sai[k] = True
        elif em_expressao(k):
            continue
        elif normais[k] in ecos.do_vocabulario:
            sai[k] = maiuscula(k) or depois_de_pista(k)
        else:
            sai[k] = maiuscula(k) and depois_de_pista(k)
    for k in _sequencias_com_maiuscula(palavras, normais, [maiuscula(k) for k in range(total)]):
        sai[k] = sai[k] or not em_expressao(k)
    mudou = True
    while mudou:  # ao lado de um nome: o nome continua
        mudou = False
        for k in range(total):
            vizinha = (juntas(k - 1, k) and sai[k - 1]) or (juntas(k, k + 1) and sai[k + 1])
            nome = maiuscula(k) or normais[k] in ecos.do_vocabulario
            if not sai[k] and vizinha and nome and not em_expressao(k):
                sai[k] = mudou = True

    partes: list[str] = []
    fim = 0
    for k, (m, _) in enumerate(palavras):
        if sai[k]:
            partes += [texto[fim : m.start()], "[nome]"]
            fim = m.end()
    return "".join(partes) + texto[fim:]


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


def texto_do_sistema(texto: str | None, apelidos: _Apelidos, ecos: _Ecos) -> str | None:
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
    return _sem_ecos(saida, ecos)


def _citacao_publica(citacao: dict[str, Any], apelidos: _Apelidos, ecos: _Ecos) -> dict[str, Any]:
    original = str(citacao.get("ref", ""))
    ref = ref_publica(original, apelidos)
    return {
        "ref": ref,
        # Ref de pessoa apelidada: o label acompanha (um Documento:<cpf:...> vira pessoa).
        "label": "PessoaFisica" if ref != original else citacao.get("label"),
        "texto": texto_do_sistema(citacao.get("texto"), apelidos, ecos),
        "status": citacao.get("status"),
    }


def pergunta_publica(texto: str, nomes: frozenset[str] = frozenset()) -> tuple[str, bool]:
    """(versão segura, resumida). Só termos de assunto e códigos; sem nenhum, omitida. Termo
    que na conversa fazia parte de um nome ("Custódia Fontes") não entra."""
    termos = [t for t in termos_de_assunto(texto) if _normal(t) not in nomes]
    if not termos:
        return PERGUNTA_OMITIDA, True
    return "Pergunta sobre " + ", ".join(termos), True


def titulo_publico(
    titulo: str, primeira_pergunta: str | None, nomes: frozenset[str] = frozenset()
) -> str:
    """O título só sai se passar na validação do título automático (léxico, conectivos,
    códigos) e não tiver palavra de um nome da conversa; senão, o título de regra da primeira
    pergunta, sem as palavras de nome."""

    def sem_nome(texto: str) -> bool:
        return not any(_normal(p) in nomes for p in _PALAVRA.findall(texto))

    if (seguro := validar(titulo)) is not None and sem_nome(seguro):
        return seguro
    if primeira_pergunta is None:
        return TITULO_VAZIO
    if sem_nome(provisorio := titulo_provisorio(primeira_pergunta).texto):
        return provisorio
    termos = [t for t in termos_de_assunto(primeira_pergunta) if _normal(t) not in nomes]
    return titulo_provisorio(" ".join(termos)).texto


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
    nomes = ecos.desconhecidas | ecos.do_vocabulario
    mensagens_publicas = []
    for linha in linhas:
        if linha["papel"] == "user":
            conteudo, resumida = pergunta_publica(linha["conteudo"], nomes)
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
        "titulo": titulo_publico(titulo, perguntas[0] if perguntas else None, nomes),
        "mensagens": mensagens_publicas,
    }
