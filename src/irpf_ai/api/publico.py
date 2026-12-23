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
# Variantes de apóstrofo, hífen e espaço (#192). A normalização vale para COMPARAR, e não para
# decidir onde a palavra começa e termina (decisão do Maestro depois da revisão do Lince):
# - na COMPARAÇÃO (`_normal`), todas as variantes viram uma forma só;
# - na BUSCA das palavras (`_canonico`), só as que ligam letras: o apóstrofo (reto, curvo e o
#   modificador) e o hífen (U+002D, U+2010, U+2011). A crase e o acento agudo solto são
#   delimitadores de código, e o travessão e a meia-risca são separadores: nunca ligam palavras.
# As duas trocas são caractere por caractere: as posições valem para o texto exibido.
_APOSTROFOS = "\u0027\u2019\u2018\u02bc\u0060\u00b4"
_HIFENS = "\u002d\u2010\u2011\u2013\u2014"
_APOSTROFOS_QUE_LIGAM = "\u0027\u2019\u2018\u02bc"
_HIFENS_QUE_LIGAM = "\u002d\u2010\u2011"
_ESPACOS = (
    "\u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
    "\u202f\u205f\u3000"
)
_COMPARACAO = str.maketrans(
    {**dict.fromkeys(_APOSTROFOS, "'"), **dict.fromkeys(_HIFENS, "-"),
     **dict.fromkeys(_ESPACOS, " ")}
)  # fmt: skip
_BUSCA = str.maketrans(
    {**dict.fromkeys(_APOSTROFOS_QUE_LIGAM, "'"), **dict.fromkeys(_HIFENS_QUE_LIGAM, "-"),
     **dict.fromkeys(_ESPACOS, " ")}
)  # fmt: skip
# Palavra: letra, depois letras, dígitos e acento combinante (texto em NFD). O apóstrofo só liga
# quando há letra dos dois lados (d'Ávila); o hífen, quando há letra antes e letra ou dígito
# depois (Maria-José; o código CT-004 fica inteiro). Sublinhado, crase e travessão não entram.
_PALAVRA = re.compile(r"[^\W\d_](?:[^\W_]|[\u0300-\u036f]|'(?=[^\W\d_])|-(?=[^\W_]))*")
# As partes de uma palavra composta (a resposta confere a palavra inteira E as partes).
_PARTE = re.compile(r"[^'-]+")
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


def _canonico(texto: str) -> str:
    """O texto para BUSCAR palavras: uma forma só do apóstrofo e do hífen que ligam letras e
    do espaço, do MESMO comprimento (#192)."""
    return texto.translate(_BUSCA)


def _normal(palavra: str) -> str:
    """Forma de comparação: as variantes de apóstrofo, hífen e espaço numa forma só, NFKC, sem
    acento e em casefold ("FICTÍCIA" = "ficticia"; "D(U+2019)Ávila" = "d'avila"). A troca vem antes
    do NFKC: o acento agudo solto (U+00B4) viraria espaço e acento combinante."""
    compativel = unicodedata.normalize("NFKC", palavra.translate(_COMPARACAO))
    compativel = compativel.translate(_COMPARACAO)
    sem_acento = unicodedata.normalize("NFKD", compativel)
    return "".join(c for c in sem_acento if not unicodedata.combining(c)).casefold()


def _partes_de_nome(normal: str) -> set[str]:
    """A palavra do nome e as partes dela: depois da elisão ("d'avila" dá "avila") e as do nome
    com hífen ("ana-clara" dá "ana" e "clara"), para a parte sozinha também ser eco."""
    return {normal} | {p for p in re.split(r"['-]", normal) if len(p) >= 3}


@cache
def _listas() -> dict[str, frozenset[str]]:
    """As listas de `nao_nomes.yaml`, normalizadas; as expressões como "palavra palavra"
    (`expressoes` junta as fiscais e as conhecidas)."""
    dados = yaml.safe_load(NAO_NOMES.read_text(encoding="utf-8"))
    chaves = (
        "grafo1", "funcionais", "substantivos", "bens", "pistas_de_pessoa", "siglas",
        "marcadores_de_empresa",
    )  # fmt: skip
    listas = {c: frozenset(_normal(p) for p in dados[c].split()) for c in chaves}
    for chave in ("expressoes_fiscais", "expressoes_conhecidas"):
        listas[chave] = frozenset(" ".join(_normal(p) for p in e.split()) for e in dados[chave])
    listas["expressoes"] = listas["expressoes_fiscais"] | listas["expressoes_conhecidas"]
    return listas


@cache
def _expressoes_exatas() -> frozenset[tuple[str, ...]]:
    """As expressões de 2+ palavras que, inteiras e em qualquer caixa, não são nome: as
    fiscais e as conhecidas de duas palavras, as compostas e os nomes do Grafo 1."""
    dados = yaml.safe_load(NAO_NOMES.read_text(encoding="utf-8"))
    chaves = (
        "expressoes_fiscais",
        "expressoes_conhecidas",
        "expressoes_compostas",
        "nomes_do_grafo1",
    )
    return frozenset(
        tuple(_normal(p) for p in _PALAVRA.findall(_canonico(e))) for c in chaves for e in dados[c]
    )


def _em_expressao_exata(palavras: list[tuple[re.Match[str], int]], normais: list[str]) -> set[int]:
    """Posições cobertas por uma expressão exata (a mais longa primeiro, na mesma corrida)."""
    expressoes = _expressoes_exatas()
    maior = max((len(e) for e in expressoes), default=0)
    cobertas: set[int] = set()
    k = 0
    while k < len(palavras):
        for n in range(min(maior, len(palavras) - k), 1, -1):
            trecho = range(k, k + n)
            mesma = all(palavras[j][1] == palavras[k][1] for j in trecho)
            if mesma and tuple(normais[k : k + n]) in expressoes:
                cobertas |= set(trecho)
                k += n
                break
        else:
            k += 1
    return cobertas


@cache
def _codigos_do_dominio() -> frozenset[str]:
    """Códigos do seed (TipoDocumento, TipoItem, Verificacao e DARF), comparados contra o token
    ORIGINAL inteiro: nunca recebem máscara (rodada 3 do #194). Nada é liberado pelo formato."""
    dados = yaml.safe_load(NAO_NOMES.read_text(encoding="utf-8"))
    return frozenset(dados["codigos_do_dominio"].split())


def _protegido(texto: str, m: re.Match[str]) -> bool:
    """A palavra achada em `m` é, no texto original, um código do domínio inteiro."""
    return texto[m.start() : m.end()] in _codigos_do_dominio()


def _partes(palavra: str) -> list[str]:
    """As partes de 3+ letras de uma palavra, na forma de comparação: a própria palavra simples,
    ou as partes da composta por hífen ou apóstrofo (a elisão "d'" fica de fora)."""
    return [n for parte in _PARTE.findall(palavra) if len(n := _normal(parte)) >= 3]


def _vocabulario() -> tuple[frozenset[str], frozenset[str]]:
    """(Grafo 1 e substantivos comuns, que podem compor um nome; palavras funcionais, que não
    podem)."""
    listas = _listas()
    return listas["grafo1"] | listas["substantivos"] | listas["bens"], listas["funcionais"]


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


# Conectivos de nome: "Custódia das Fontes", "Fulano de Salas", "Beltrana e Casas".
_CONECTIVOS_DE_NOME = frozenset({"de", "da", "das", "do", "dos", "e"})
_ELISAO = re.compile(r"[dD]['\u2019](?=\w)")  # "d'Ávila": o "d'" é conectivo


def _inicial_maiuscula(palavra: str) -> bool:
    """Inicial maiúscula, contando a palavra depois da elisão ("d'Ávila")."""
    if (elisao := _ELISAO.match(palavra)) is not None:
        palavra = palavra[elisao.end() :]
    return palavra[:1].isupper()


def _inicio_de_frase(m: re.Match[str]) -> bool:
    """A palavra abre o texto ou uma frase (depois de ponto, interrogação, exclamação, dois-
    pontos ou quebra de linha, com ou sem aspas e parênteses no meio)."""
    antes = m.string[: m.start()].rstrip().rstrip("\"\u201c\u00ab'\u2018(").rstrip()
    return not antes or antes[-1] in ".!?:\n"


def _sequencias_com_maiuscula(
    palavras: list[tuple[re.Match[str], int]], normais: list[str], elegivel: list[bool]
) -> set[int]:
    """Posições das palavras elegíveis com maiúscula de uma sequência de 2+, seguidas ou
    ligadas por conectivo (de, da, das, do, dos, e), na mesma corrida. A sequência é UM
    candidato a nome (rodada 5 do #125): voltam todas as palavras com maiúscula dela; o
    conectivo fica visível. A expressão exata ("Imposto de Renda", "Receita Federal") não
    chega aqui: quem chama já a tira de `elegivel`, e o que sobra ao redor dela segue a regra
    ("Manual" de "Manual da Receita Federal" fica sozinho). Marcador de empresa não isenta
    ("Custódia Banco" sai inteira, decisão do Maestro)."""
    total = len(palavras)

    def junto(a: int, b: int) -> bool:
        return b < total and palavras[a][1] == palavras[b][1]

    achadas: set[int] = set()
    k = 0
    while k < total:
        if not elegivel[k]:
            k += 1
            continue
        grupo, j = [k], k
        while True:
            if junto(j, j + 1) and elegivel[j + 1]:
                j += 1
            elif junto(j, j + 2) and normais[j + 1] in _CONECTIVOS_DE_NOME and elegivel[j + 2]:
                j += 2
            else:
                break
            grupo.append(j)
        if len(grupo) >= 2:
            achadas |= set(grupo)
        k = j + 1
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
    # Os nomes da pergunta com 2+ partes, na ordem ("custodia", "fontes"): a sequência deles
    # na resposta sai inteira, mesmo que cada parte seja palavra comum (rodada 3 do #194).
    sequencias: frozenset[tuple[str, ...]] = frozenset()


def _corridas(texto: str) -> list[tuple[re.Match[str], int]]:
    """Palavras do texto com o número da corrida: palavras separadas só por espaço ficam na
    mesma corrida; pontuação, número ou marcador entre elas abre outra."""
    saida: list[tuple[re.Match[str], int]] = []
    corrida, fim = 0, None
    canonico = _canonico(texto)  # mesmas posições do texto exibido (#192)
    for m in _PALAVRA.finditer(canonico):
        if fim is not None and canonico[fim : m.start()].strip():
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
    grafo1, bens = _listas()["grafo1"], _listas()["bens"]
    pistas = _listas()["pistas_de_pessoa"]
    normais = [_normal(m.group(0)) for m, _ in palavras]
    # Dentro de expressão exata ("Imposto de Renda", "Bens e Direitos"), nunca é nome.
    exatas = _em_expressao_exata(palavras, normais)

    def pode_ser_nome(k: int) -> bool:
        palavra = palavras[k][0].group(0)
        return (
            not any(c.isdigit() for c in palavra)
            and normais[k] not in funcionais
            and normais[k] not in pistas
            and k not in exatas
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
        _inicial_maiuscula(palavras[k][0].group(0)) and pode_ser_nome(k)
        for k in range(len(palavras))
    ]
    no_nome |= _sequencias_com_maiuscula(palavras, normais, elegivel)

    def termo_do_dominio(k: int) -> bool:
        return normais[k] in grafo1 or bool(termos_de_assunto(palavras[k][0].group(0)))

    # Maiúscula sem pista (decisões do Maestro na rodada 5; como na base): no meio da frase,
    # qualquer palavra do vocabulário ("informes de Salas", "dossiê de Seguro"); no início de
    # frase, onde toda palavra tem maiúscula, só o bem do dia a dia que não é termo do domínio
    # ("Salas tem informes?", "Seguro tem pendência?"; "Financiamento precisa..." fica).
    # Siglas e códigos ficam de fora.
    siglas = _listas()["siglas"]
    for k in range(len(palavras)):
        palavra = palavras[k][0].group(0)
        sigla = palavra.isupper() and normais[k] in siglas
        codigo = _CODIGO.fullmatch(palavra) is not None
        if not elegivel[k] or sigla or codigo:
            continue
        if not _inicio_de_frase(palavras[k][0]) or (normais[k] in bens and not termo_do_dominio(k)):
            no_nome.add(k)

    # O nome atravessa a partícula ("fulano de salas", "Fulano do Banco"), a partir de uma
    # palavra que já é nome. Em minúsculas, não atravessa para termo do domínio ("titular
    # fulana do dossiê" não faz do dossiê um nome).
    mudou = True
    while mudou:
        mudou = False
        for k in sorted(no_nome):
            j = k + 2
            if (
                j < len(palavras)
                and j not in no_nome
                and normais[k + 1] in _CONECTIVOS_DE_NOME
                and palavras[k][1] == palavras[k + 1][1] == palavras[j][1]
                and pode_ser_nome(j)
                and (elegivel[j] or not termo_do_dominio(j))
            ):
                no_nome.add(j)
                mudou = True
    return no_nome


def _sequencias_do_nome(
    palavras: list[tuple[re.Match[str], int]], no_nome: set[int]
) -> set[tuple[str, ...]]:
    """As partes de cada nome da pergunta com 2+ partes, na ordem. Um nome são as palavras de
    `no_nome` seguidas na mesma corrida, ou ligadas por conectivo ("Fulano de Salas")."""
    saida: set[tuple[str, ...]] = set()
    grupo: list[str] = []
    anterior: int | None = None
    for k in sorted(no_nome):
        if (
            anterior is not None
            and palavras[k][1] == palavras[anterior][1]
            and (
                k == anterior + 1
                or (
                    k == anterior + 2
                    and _normal(palavras[k - 1][0].group(0)) in _CONECTIVOS_DE_NOME
                )
            )
        ):
            grupo += _partes(palavras[k][0].group(0))
        else:
            if len(grupo) >= 2:
                saida.add(tuple(grupo))
            grupo = _partes(palavras[k][0].group(0))
        anterior = k
    if len(grupo) >= 2:
        saida.add(tuple(grupo))
    return saida


def _ecos_de_nome(perguntas: Iterable[str]) -> _Ecos:
    """O que um nome digitado pelo usuário (em qualquer caixa, com ou sem acento) vira, se a
    resposta o repetir: as palavras desconhecidas e as do vocabulário que formavam um nome."""
    desconhecidas: set[str] = set()
    do_vocabulario: set[str] = set()
    sequencias: set[tuple[str, ...]] = set()
    conhecidas = _nao_nomes()
    for pergunta in perguntas:
        # Tokens e ids pessoais não são palavras digitadas (o "cpf" de "<cpf:...>"). Código do
        # domínio não é nome: sai da pergunta e corta a corrida.
        limpa = _TOKEN_CPF.sub(" ", _ID_PESSOAL.sub(" ", pergunta))
        palavras = [(m, c) for m, c in _corridas(limpa) if not _protegido(limpa, m)]
        no_nome = _nomes_na_pergunta(palavras)
        sequencias |= _sequencias_do_nome(palavras, no_nome)
        for k in no_nome:
            palavra = palavras[k][0].group(0)
            normal = _normal(palavra)
            if len(normal) < 3:
                continue
            for parte in _partes_de_nome(normal):
                if parte in conhecidas or termos_de_assunto(palavra if parte == normal else parte):
                    do_vocabulario.add(parte)
                else:
                    desconhecidas.add(parte)
        for m, _ in palavras:
            normal = _normal(m.group(0))
            if len(normal) >= 3 and normal not in conhecidas and not termos_de_assunto(m.group(0)):
                desconhecidas |= {p for p in _partes_de_nome(normal) if p not in conhecidas}
    return _Ecos(
        frozenset(desconhecidas), frozenset(do_vocabulario - desconhecidas), frozenset(sequencias)
    )


_NOMES_SEGUIDOS = re.compile(r"\[nome\](?:[ \t]+\[nome\])+")


def _sequencia_do_nome_na_resposta(
    palavras: list[tuple[re.Match[str], int]],
    partes_de: list[list[str]],
    protegido: list[bool],
    ecos: _Ecos,
) -> dict[int, bool]:
    """As palavras da resposta que formam uma sequência de 2+ partes de um nome da pergunta, na
    ordem, ligadas só por hífen ou espaço (o conectivo separa, como na #183). O valor diz se a
    palavra CONTINUA a sequência: o texto desde a palavra anterior some no mesmo [nome]; a que
    começa por elisão ("d'Ávila") não continua, e a elisão fica visível ("[nome] d'[nome]")."""
    entradas = [(k, n) for k in range(len(palavras)) if not protegido[k] for n in partes_de[k]]

    def ligadas(i: int) -> bool:
        a, b = entradas[i][0], entradas[i + 1][0]
        if a == b:
            return True
        return b == a + 1 and palavras[a][1] == palavras[b][1]

    achadas: dict[int, bool] = {}
    for sequencia in ecos.sequencias:
        i = 0
        while i < len(entradas):
            if entradas[i][1] not in sequencia:
                i += 1
                continue
            posicao, j = sequencia.index(entradas[i][1]), i
            while j + 1 < len(entradas) and ligadas(j):
                seguinte = [
                    p for p in range(posicao + 1, len(sequencia))
                    if sequencia[p] == entradas[j + 1][1]
                ]  # fmt: skip
                if not seguinte:
                    break
                posicao, j = seguinte[0], j + 1
            if j > i:
                ks = sorted({entradas[x][0] for x in range(i, j + 1)})
                achadas.setdefault(ks[0], False)
                for k in ks[1:]:
                    achadas[k] = _ELISAO.match(palavras[k][0].group(0)) is None
            i = j + 1
    return achadas


def _sem_ecos(texto: str, ecos: _Ecos) -> str:
    """Troca por [nome] o que pode ser nome. Regra da rodada 4 do #125 (decisão do Maestro):
    na dúvida, mascara.

    - Palavra desconhecida que a pergunta trouxe: sempre.
    - Palavra do vocabulário que, na pergunta, era parte de um nome: com maiúscula, sempre; em
      minúsculas, só em posição de nome (depois de pista de pessoa ou ao lado de um token
      mascarado). Fora disso, é uso comum ("duas salas", "fontes pagadoras").
    - Qualquer palavra com maiúscula, mesmo do vocabulário, depois de pista de pessoa, ao lado
      de um token mascarado ou em sequência de 2+ com maiúscula.

    Ficam de fora a expressão exata de várias palavras, em qualquer caixa ("Imposto de Renda",
    "Fontes Pagadoras", "Receita Federal"; decisão do Maestro na rodada 5), as palavras
    funcionais (artigo, preposição, verbo), as siglas e os códigos (TI-IMOVEL, CT-001).

    Rodada 3 do #194 (regras do Maestro), nas palavras compostas por hífen ou apóstrofo:
    - o código do domínio (lista exata do seed, contra o token original) nunca sai;
    - a composta sai INTEIRA quando uma parte é nome da pergunta que não é palavra comum
      ("fulano-salas"), e também quando uma parte comum do nome tem maiúscula ou está em
      posição de nome (depois de pista ou ao lado de um token mascarado);
    - a sequência de 2+ partes de um nome da pergunta, na ordem, ligadas por espaço ou hífen,
      em qualquer caixa, sai inteira como um [nome] só, mesmo que cada parte seja
      palavra comum ("custódia-fontes", "custódia fontes");
    - a palavra comum sozinha, sem pista e sem vizinho mascarado, fica ("duas salas")."""
    listas = _listas()
    funcionais, pistas = listas["funcionais"], listas["pistas_de_pessoa"]
    siglas = listas["siglas"]
    palavras = _corridas(texto)
    normais = [_normal(m.group(0)) for m, _ in palavras]
    total = len(palavras)
    exatas = _em_expressao_exata(palavras, normais)
    protegido = [_protegido(texto, m) for m, _ in palavras]
    partes_de = [_partes(m.group(0)) for m, _ in palavras]
    composta = [len(partes_de[k]) > 1 or normais[k] not in partes_de[k] for k in range(total)]

    def parte_desconhecida(k: int) -> bool:
        return composta[k] and any(n in ecos.desconhecidas for n in partes_de[k])

    def parte_do_vocabulario(k: int) -> bool:
        return composta[k] and any(n in ecos.do_vocabulario for n in partes_de[k])

    def parte_com_maiuscula(k: int) -> bool:
        return composta[k] and any(
            _inicial_maiuscula(parte) and _normal(parte) in ecos.do_vocabulario
            for parte in _PARTE.findall(palavras[k][0].group(0))
        )

    def juntas(a: int, b: int) -> bool:
        return 0 <= a < total and 0 <= b < total and palavras[a][1] == palavras[b][1]

    def em_expressao(k: int) -> bool:
        return k in exatas

    def maiuscula(k: int) -> bool:
        palavra = palavras[k][0].group(0)
        return (
            not protegido[k]
            and _inicial_maiuscula(palavra)
            and not any(c.isdigit() for c in palavra)
            and _CODIGO.fullmatch(palavra) is None
            and not (palavra.isupper() and normais[k] in siglas)
            and normais[k] not in funcionais
            and normais[k] not in pistas
            and k not in exatas
        )

    def depois_de_pista(k: int) -> bool:
        return (
            k > 0
            and normais[k - 1] in pistas
            and _ligada_a_pista(palavras[k - 1][0], palavras[k][0], juntas(k - 1, k))
        )

    sai = [False] * total
    for k in range(total):
        if protegido[k]:
            continue
        if normais[k] in ecos.desconhecidas or parte_desconhecida(k):
            sai[k] = True
        elif em_expressao(k):
            continue
        elif normais[k] in ecos.do_vocabulario:
            sai[k] = maiuscula(k) or depois_de_pista(k)
        elif parte_do_vocabulario(k):
            sai[k] = parte_com_maiuscula(k) or depois_de_pista(k)
        else:
            sai[k] = maiuscula(k) and depois_de_pista(k)
    continua = _sequencia_do_nome_na_resposta(palavras, partes_de, protegido, ecos)
    for k in continua:
        sai[k] = True
    for k in _sequencias_com_maiuscula(palavras, normais, [maiuscula(k) for k in range(total)]):
        sai[k] = True
    mudou = True
    while mudou:  # ao lado de um nome: o nome continua
        mudou = False
        for k in range(total):
            vizinha = (
                (juntas(k - 1, k) and sai[k - 1])
                or (juntas(k, k + 1) and sai[k + 1])
                or (juntas(k - 2, k) and normais[k - 1] in _CONECTIVOS_DE_NOME and sai[k - 2])
                or (juntas(k, k + 2) and normais[k + 1] in _CONECTIVOS_DE_NOME and sai[k + 2])
            )
            nome = maiuscula(k) or normais[k] in ecos.do_vocabulario or parte_do_vocabulario(k)
            if not sai[k] and vizinha and nome and not em_expressao(k) and not protegido[k]:
                sai[k] = mudou = True

    partes: list[str] = []
    fim = 0
    for k, (m, _) in enumerate(palavras):
        if sai[k] and continua.get(k):
            fim = m.end()  # a sequência do nome é um [nome] só
            continue
        if sai[k]:
            elisao = _ELISAO.match(m.group(0))  # "d'Ávila" vira "d'[nome]"
            # A elisão sai como estava no texto (o apóstrofo original), não na forma canônica.
            antes = texto[m.start() : m.start() + elisao.end()] if elisao else ""
            partes += [texto[fim : m.start()], antes, "[nome]"]
            fim = m.end()
    # As partes seguidas de um nome (separadas só por espaço) viram um token só (#183): é
    # depois da máscara, e só junta tokens; nenhuma parte volta a aparecer.
    return _NOMES_SEGUIDOS.sub("[nome]", "".join(partes) + texto[fim:])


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
        palavras = [
            m.group(0)
            for m in _PALAVRA.finditer(_canonico(texto))
            if not _protegido(texto, m)  # código do domínio não é nome (rodada 3 do #194)
        ]
        return not any(_normal(p) in nomes for w in palavras for p in (w, *_PARTE.findall(w)))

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


def retrato_vigente(snapshot: dict[str, Any], perguntas: list[str]) -> dict[str, Any]:
    """O retrato GRAVADO, passado pela máscara VIGENTE na leitura (decisão do Maestro, #194): o
    retrato é congelado na criação, e um link criado antes de uma correção de privacidade não
    pode continuar saindo com o vazamento antigo. Como a projeção do #177, o gravado não muda;
    o que sai pela API passa sempre pela máscara atual.

    `perguntas` são as perguntas da conversa (os ecos de nome vêm delas, e o retrato guarda só
    o resumo). Todo texto passa de novo pela máscara de texto do sistema: a resposta, o texto
    das citações e o resumo da pergunta; o título, pela regra do título. As refs, o label, o
    status e as datas ficam como estão. No retrato que o `snapshot_publico` vigente monta, a
    máscara não muda nada (um teste confere), então o link novo sai igual ao gravado."""
    ecos = _ecos_de_nome(perguntas)
    nomes = ecos.desconhecidas | ecos.do_vocabulario
    apelidos = _Apelidos()  # o gravado já traz os apelidos; nenhum id pessoal é conhecido aqui
    mensagens = []
    for mensagem in snapshot.get("mensagens", []):
        citacoes = [
            {**citacao, "texto": texto_do_sistema(citacao.get("texto"), apelidos, ecos)}
            for citacao in mensagem.get("citacoes", [])
        ]
        conteudo = texto_do_sistema(mensagem.get("conteudo"), apelidos, ecos) or ""
        mensagens.append({**mensagem, "conteudo": conteudo, "citacoes": citacoes})
    titulo = titulo_publico(
        str(snapshot.get("titulo", "")), perguntas[0] if perguntas else None, nomes
    )
    return {**snapshot, "titulo": titulo, "mensagens": mensagens}
