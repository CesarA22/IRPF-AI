"""Política de texto do link público (#59): o snapshot congelado não leva dado pessoal.

Dois regimes, conforme quem escreveu o texto:

- **Escrito pelo usuário** (pergunta e título): nome próprio não é detectável com segurança,
  então vale lista permitida. Sai só a versão segura, com os termos de assunto do léxico e os
  códigos permitidos (`agents.titulo`, a mesma regra do título automático). Sem termo
  nenhum, o trecho é omitido. A mensagem leva `resumida: true`.
- **Escrito pelo sistema** (resposta e texto de citação, que vêm do grafo e do agente):
  saem e-mail, telefone, CPF, CNPJ e número longo, e pseudônimos e ids pessoais viram apelidos
  (ADR 0013). Toda palavra igual a uma parte de nome ecoada das perguntas da conversa vira
  `[nome]`, MESMO QUE SEJA PALAVRA COMUM ("fontes pagadoras" numa conversa sobre Custódia
  Fontes vira "[nome] pagadoras"). Os ecos são as palavras da pergunta fora do vocabulário
  conhecido (léxico de assunto do título, Grafo 1 e português comum, `nao_nomes.yaml`) e as
  do vocabulário que, na pergunta, formavam um nome (depois de "titular", ao lado de uma
  palavra desconhecida ou em sequência com maiúscula). Os códigos do domínio (lista exata do
  seed) nunca saem.
- **Texto do escritório** (#200): o manual interno e as interpretações são confidenciais. O
  trecho deles sai da resposta e das citações (`agents.interno`); fica só a ref.
- **Markdown da resposta** (#193): a unidade é o BLOCO visível (`api/blindagem.py`). O bloco
  com algo proibido no texto visível ou num atributo vira, inteiro, texto plano mascarado.
  Título, pergunta, texto das citações, ref e label são texto plano, como o web os mostra.
- **Citação literal de fonte pública** (#267): o que a rota vetorial cita da Receita, entre aspas,
  fica fora da regra de nome, e só dela. A mensagem guarda a ref e o hash de cada trecho, e a
  exceção, que é só da própria fonte, é conferida com o grafo a cada leitura (`retrato_vigente`).

Refs de pessoa (`PessoaFisica:<id_pseudonimo>` e `<cpf:...>`) viram apelidos locais ao
snapshot (`PessoaFisica:pessoa-1`), agrupados pelo id. As outras refs não mudam.
"""

import bisect
import hashlib
import itertools
import re
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import suppress
from dataclasses import dataclass
from functools import cache, lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, NonNegativeInt, ValidationError

from irpf_ai.agents.answer.routes.vetorial import Texto
from irpf_ai.agents.composicao import item, literal, prosa_e_itens
from irpf_ai.agents.contract import ClaimOut
from irpf_ai.agents.interno import publica, sem_texto_interno
from irpf_ai.agents.titulo import TITULO_VAZIO, termos_de_assunto, titulo_provisorio, validar
from irpf_ai.api.blindagem import (
    CNPJ,
    Conferencia,
    Faixa,
    Trilha,
    aplicar,
    blindar_simples,
    com_itens_conferidos,
    mascarar_ate_estabilizar,
    por_bloco,
    trechos_numeros,
    trechos_pseudonimo,
)
from irpf_ai.core.security import trechos_cnpj_alfanumerico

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
# Os seletores de variação (U+FE00 a U+FE0F e U+E0100 a U+E01EF) e o marcador de junção de
# grafemas (U+034F) são transparentes para o nome, como a nota: não cortam a palavra, e o eco é
# procurado sem eles (decisão do Maestro na #272; rodada 3 do PR #297).
_SELETORES = (
    "\u034f" + "".join(map(chr, range(0xFE00, 0xFE10))) + "".join(map(chr, range(0xE0100, 0xE01F0)))
)
_SELETORES_SET = frozenset(_SELETORES)
_COMPARACAO = str.maketrans(
    {**dict.fromkeys(_APOSTROFOS, "'"), **dict.fromkeys(_HIFENS, "-"),
     **dict.fromkeys(_ESPACOS, " "), **dict.fromkeys(_SELETORES)}
)  # fmt: skip
_BUSCA = str.maketrans(
    {**dict.fromkeys(_APOSTROFOS_QUE_LIGAM, "'"), **dict.fromkeys(_HIFENS_QUE_LIGAM, "-"),
     **dict.fromkeys(_ESPACOS, " ")}
)  # fmt: skip
# Palavra: letra, depois letras, dígitos e acento combinante (texto em NFD). O apóstrofo só liga
# quando há letra dos dois lados (d'Ávila); o hífen, quando há letra antes e letra ou dígito
# depois (Maria-José; o código CT-004 fica inteiro). Sublinhado, crase e travessão não entram. O
# seletor de variação não é parte da palavra: as palavras separadas só por ele são lidas também
# juntas (`_trechos_de_nome`), e o hífen e o apóstrofo o atravessam ("Kenji-" + U+FE0F + "sá").
_PALAVRA = re.compile(
    r"[^\W\d_](?:[^\W_]|[\u0300-\u036f]"
    r"|'(?=[\ufe00-\ufe0f\U000e0100-\U000e01ef]*[^\W\d_])"
    r"|-(?=[\ufe00-\ufe0f\U000e0100-\U000e01ef]*[^\W_]))*"
)
# As partes de uma palavra composta (a resposta confere a palavra inteira E as partes).
_PARTE = re.compile(r"[^'-]+")
NAO_NOMES = Path(__file__).with_name("nao_nomes.yaml")
VOCABULARIO_DO_DOMINIO = Path(__file__).with_name("vocabulario_do_dominio.yaml")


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
        "marcadores_de_empresa", "sobrenomes_comuns", "vocabulario_das_respostas",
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


@cache
def _termos_do_dominio() -> frozenset[tuple[str, ...]]:
    """Os órgãos e os termos do vocabulário do domínio (#207, `vocabulario_do_dominio.yaml`),
    como termos EXATOS de uma ou mais palavras, sem diferenciar caixa. As siglas ficam em
    `_siglas_literais`: só valem na grafia literal em maiúsculas."""
    dados = yaml.safe_load(VOCABULARIO_DO_DOMINIO.read_text(encoding="utf-8"))
    termos = [str(t) for chave in ("orgaos", "termos") for t in dados[chave]]
    tuplas = {tuple(_normal(p) for p in _PALAVRA.findall(_canonico(t))) for t in termos}
    return frozenset(t for t in tuplas if t)


@cache
def _siglas_literais() -> frozenset[str]:
    """As siglas do vocabulário do domínio (como escritas) e as de `nao_nomes.yaml` (em
    maiúsculas), na grafia LITERAL, e o plural com o "s" minúsculo ("DARFs"). Decisão do Maestro
    no PR #245: só protege a grafia exata em maiúsculas, com o acento que tiver. DOI é sigla;
    Doi, doi e DÓI não são (o sobrenome continua nome). O eco usa a forma sem acento depois."""
    dados = yaml.safe_load(VOCABULARIO_DO_DOMINIO.read_text(encoding="utf-8"))
    literais = {str(s) for s in dados["siglas"]} | {s.upper() for s in _listas()["siglas"]}
    return frozenset(literais | {f"{s}s" for s in literais})


def _sigla_exata(palavra: str) -> bool:
    """A palavra é uma sigla na grafia literal (NFC: o acento combinante conta como acento)."""
    return unicodedata.normalize("NFC", palavra) in _siglas_literais()


@cache
def _exatas_e_dominio() -> frozenset[tuple[str, ...]]:
    return _expressoes_exatas() | _termos_do_dominio()


@cache
def _maior_expressao() -> int:
    return max((len(e) for e in _exatas_e_dominio()), default=0)


def _em_expressao_exata(
    palavras: list[tuple[re.Match[str], int]], normais: list[str], *, uma_palavra: bool = True
) -> set[int]:
    """Posições cobertas por uma expressão exata ou por um termo do domínio, na mesma corrida. É a
    UNIÃO das expressões que começam em cada posição: "Manual da Receita" e "Receita Federal"
    se cruzam em "Manual da Receita Federal", e as duas contam (rodada 1 do Lince no PR #245).
    Com `uma_palavra`, valem também o termo de uma palavra e a sigla em maiúsculas exatas; sem,
    só as expressões de 2+ palavras (o nome anunciado pela pergunta pode conter um termo de uma
    palavra: o eco de nome vence o vocabulário)."""
    expressoes = _exatas_e_dominio()
    maior = _maior_expressao()
    menor = 1 if uma_palavra else 2
    cobertas: set[int] = set()
    for k in range(len(palavras)):
        if uma_palavra and _sigla_exata(palavras[k][0].group(0)):
            cobertas.add(k)
        for n in range(min(maior, len(palavras) - k), menor - 1, -1):
            trecho = range(k, k + n)
            mesma = all(palavras[j][1] == palavras[k][1] for j in trecho)
            if mesma and tuple(normais[k : k + n]) in expressoes:
                cobertas |= set(trecho)
                break  # a mais longa deste início; o próximo início é conferido também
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


# O algarismo de nota é transparente: não emenda nem separa o nome (decisão do Maestro na #272;
# rodada 3 do PR #297). Nota é o dígito que não é o algarismo comum: sobrescrito, subscrito,
# circulado, entre parênteses. O algarismo comum só é transparente colado no fim de cada parte
# ("Kenji2"): no meio, "B3SA3" e "SINT-CT-001" são código.


def _nota(c: str) -> bool:
    """O algarismo de nota: o número que não é o algarismo comum (categoria No: sobrescrito,
    subscrito, circulado, entre parênteses, também de 10 em diante, como "⑩" e "❿")."""
    return unicodedata.category(c) == "No"


def _sem_notas(texto: str) -> str:
    return "".join(c for c in texto if not _nota(c))


def _sem_algarismo_no_fim(texto: str) -> str:
    """Sem os algarismos colados no fim, comuns ou de nota ("Kenji2", "Kenji²")."""
    fim = len(texto)
    while fim and (texto[fim - 1].isdigit() or _transparente_no_nome(texto[fim - 1])):
        fim -= 1
    return texto[:fim]


def _depois_de_inicial(palavras: list[tuple[re.Match[str], int]], a: int, b: int) -> bool:
    """`b` vem logo depois da inicial `a` com o ponto ("Maria J. Sá"): o ponto da inicial não
    fecha a frase nem corta o nome (rodada 3 do PR #297)."""
    inicial = palavras[a][0].group(0)
    meio = palavras[a][0].string[palavras[a][0].end() : palavras[b][0].start()]
    return len(inicial) == 1 and inicial.isupper() and re.fullmatch(r"\.[ \t]+", meio) is not None


def _transparente_no_nome(c: str) -> bool:
    return _nota(c) or c in _SELETORES_SET


def _variantes(palavra: str) -> list[str]:
    """A palavra, na grafia original, com a nota e o seletor de variação transparentes: como
    está, sem eles ("Ken²ji" e "Ken" + U+FE0F + "ji" dão "Kenji") e partida neles ("Kenji²Toda"
    dá "Kenji" e "Toda")."""
    if not any(_transparente_no_nome(c) for c in palavra):
        return [palavra]
    segmentos, atual = [], ""
    for c in palavra:
        if _transparente_no_nome(c):
            segmentos.append(atual)
            atual = ""
        else:
            atual += c
    segmentos.append(atual)
    sem = "".join(c for c in palavra if not _transparente_no_nome(c))
    return list(dict.fromkeys([palavra, sem, *(x for x in segmentos if x)]))


def _partes_da_grafia(grafia: str) -> list[tuple[str, ...]]:
    """Cada parte pelo hífen e pelo apóstrofo que tem letra, na grafia original e sem os
    algarismos colados no fim ("Silva-Kenji2" dá ("Silva",) e ("Kenji2", "Kenji"))."""
    return [
        tuple(dict.fromkeys((parte, _sem_algarismo_no_fim(parte))))
        for parte in re.split(r"['-]", grafia)
        if any(c.isalpha() for c in parte)
    ]


def _colada_ao_marcador(lado: str, marcador: str) -> bool:
    """`lado` (o texto a partir da palavra, para fora) chega ao `marcador` passando só por branco
    e nota, depois no máximo um delimitador de nome e, colada ao marcador, nota. Precisa passar
    por alguma coisa: a palavra grudada no marcador não é vizinha."""
    i = 0
    while i < len(lado) and (lado[i].isspace() or _transparente_no_nome(lado[i])):
        i += 1
    if i < len(lado) and lado[i] in _DELIMITADORES_DE_NOME:
        i += 1
        while i < len(lado) and _transparente_no_nome(lado[i]):
            i += 1
    return i > 0 and lado[i:].startswith(marcador)


_SEM_SELETORES = str.maketrans(dict.fromkeys(_SELETORES))


def _invisivel(c: str) -> bool:
    return unicodedata.category(c) == "Cf" or c in _SELETORES_SET


def _transparente(c: str) -> bool:
    return _invisivel(c) or _nota(c)


def _contiguas(palavras: list[tuple[re.Match[str], int]], a: int, b: int) -> bool:
    """Na mesma corrida, ou só com aspas no meio ('Yumi de "Toda"'), ou com a meia-risca, o
    travessão ou a crase colados antes de palavra com maiúscula ("Kenji" e "Toda" com a
    meia-risca; "Kenji" e "imóvel" com o travessão não é nome). A linha nova abre frase e corta.
    A inicial com ponto não corta ("Maria J. Sá")."""
    if _depois_de_inicial(palavras, a, b):
        return True
    if _inicio_de_frase(palavras[b][0]):
        return False
    if palavras[a][1] == palavras[b][1]:
        return True
    meio = palavras[a][0].string[palavras[a][0].end() : palavras[b][0].start()]
    if len(meio) == 1 and meio in _UNEM_NOME_COLADOS:
        return _inicial_maiuscula(palavras[b][0].group(0))
    return all(c.isspace() or _aspa(c) for c in meio)


def _vocabulario() -> tuple[frozenset[str], frozenset[str]]:
    """(Grafo 1 e substantivos comuns, que podem compor um nome; palavras funcionais, que não
    podem)."""
    listas = _listas()
    # A classe fechada é funcional em todo caminho ("pro" não está em `funcionais`; #272).
    return (
        listas["grafo1"] | listas["substantivos"] | listas["bens"],
        listas["funcionais"] | _CLASSE_FECHADA,
    )


@cache
def _vocabulario_das_respostas() -> frozenset[str]:
    """As palavras que as respostas do sistema usam (#272, gerada por
    `vocabulario_das_respostas.py` e revisada), menos os sobrenomes e nomes comuns, que são sempre
    eco. Vale só FORA da posição de nome: sozinha na pergunta, a palavra não vira eco ("art",
    "trata", "limite"); depois de pista, com maiúscula ou ao lado de um nome, o eco vence."""
    listas = _listas()
    return listas["vocabulario_das_respostas"] - listas["sobrenomes_comuns"]


@cache
def _sobrenomes_comuns() -> frozenset[str]:
    """Os de 3 letras ou mais: os de 2 seguem a regra da parte curta (#207)."""
    return frozenset(s for s in _listas()["sobrenomes_comuns"] if len(s) >= 3)


def _nao_nomes() -> frozenset[str]:
    """Vocabulário que sozinho nunca conta como eco de nome (senão "quais", "financiamento" ou
    "barco" viravam [nome]). Dentro de um nome composto, os substantivos e o Grafo 1 contam
    (`_nomes_na_pergunta`); as palavras funcionais, nunca."""
    nominais, funcionais = _vocabulario()
    return nominais | funcionais


_PALAVRAS_DE_UM_NOME = 6  # nome brasileiro de 5 partes cabe (rodada 2 do PR #297)
# Entre a pista e o nome pode haver rótulo, travessão ou abertura de aspas ("titular: Fulana",
# "titular “Fulana”"); depois de abreviação, o ponto ("sra. Fulana"). Ponto final, não.
# As aspas de abrir: também as angulares simples, a baixa e as de largura cheia (rodada 3 do PR #297).
_ASPAS_DE_ABRIR = "\"'\u201c\u00ab\u2018\u201e\u201a\u2039\u201b\u201f\uff02\uff07"
_ENTRE_PISTA_E_NOME = re.compile(
    r"\s*[:,\u2013\u2014-]?\s*[" + re.escape(_ASPAS_DE_ABRIR) + r"(\[]?\s*"
)
# Aspas entre duas partes do nome não cortam o nome ('Yumi de "Toda"'); o parêntese abre um
# aparte e corta ("Yumi (dossiê SINT-CT-002)").
_ASPAS_FIXAS = frozenset(_ASPAS_DE_ABRIR + "\u201d\u00bb\u2019\u203a")


def _aspa(c: str) -> bool:
    """Aspa de qualquer tipo: as de citação do Unicode (Pi, Pf) e as retas."""
    return c in _ASPAS_FIXAS or unicodedata.category(c) in ("Pi", "Pf")


# Colados entre duas palavras, sem espaço, unem partes do nome ("Kenji" e "Toda" com a meia-risca; regra 1 do ADR
# 0013). Com espaço em volta, o travessão é separador de frase.
_UNEM_NOME_COLADOS = frozenset("\u2013\u2014`")
_ABREVIACOES = frozenset({"sr", "sra", "srta", "dr", "dra"})
# Código (TI-IMOVEL, SINT-CT-001, V04): maiúscula de código não é nome.
_CODIGO = re.compile(r"[A-Z0-9]+(?:-[A-Z0-9]+)+")


# Conectivos de nome: "Custódia das Fontes", "Fulano de Salas", "Beltrana e Casas".
_CONECTIVOS_DE_NOME = frozenset({"de", "da", "das", "do", "dos", "e"})
# A classe fechada (preposição, artigo e contração; decisão do Maestro na #272): em minúsculas,
# depois do nome, nunca vira eco de nome próprio. As partículas (de, da, do, dos, das, e) o nome
# atravessa pela regra delas; as outras param o nome ("titular kenji no dossiê": "No" fica).
_CLASSE_FECHADA = frozenset(
    [
        "a",
        "o",
        "as",
        "os",
        "um",
        "uma",
        "uns",
        "umas",
        "de",
        "do",
        "da",
        "dos",
        "das",
        "em",
        "no",
        "na",
        "nos",
        "nas",
        "num",
        "numa",
        "ao",
        "aos",
        "pelo",
        "pela",
        "pelos",
        "pelas",
        "por",
        "com",
        "sem",
        "sob",
        "para",
        "pra",
        "pro",
        "e",
        "ou",
        "que",
        "se",
    ]
)
_ELISAO = re.compile(r"[dD]['\u2019](?=\w)")  # "d'Ávila": o "d'" é conectivo


def _inicial_maiuscula(palavra: str) -> bool:
    """Inicial maiúscula, contando a palavra depois da elisão ("d'Ávila")."""
    if (elisao := _ELISAO.match(palavra)) is not None:
        palavra = palavra[elisao.end() :]
    return palavra[:1].isupper()


def _inicio_de_frase(m: re.Match[str]) -> bool:
    """A palavra abre o texto ou uma frase (depois de ponto, interrogação, exclamação, dois-
    pontos ou quebra de linha, com ou sem aspas e parênteses no meio)."""
    antes = m.string[: m.start()].rstrip(" \t").rstrip(_ASPAS_DE_ABRIR + "(").rstrip(" \t")
    if antes.endswith(("\n", "\r")):
        return True  # começo de linha (rodada 2 do PR #297: o rstrip tirava a quebra)
    antes = antes.rstrip()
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
    # A nota é transparente na pista e entre ela e o nome ("Sra¹.", "Sra.¹", "titular:¹").
    entre = _sem_notas(pista.string[pista.end() : seguinte.start()]).translate(_SEM_SELETORES)
    if _normal(_sem_notas(pista.group(0))) in _ABREVIACOES and entre.startswith("."):
        entre = entre[1:]
    return _ENTRE_PISTA_E_NOME.fullmatch(entre) is not None


@dataclass(frozen=True)
class _Ecos:
    """O que a resposta não pode repetir.

    `desconhecidas`: palavras da pergunta fora do vocabulário e do léxico.
    `do_vocabulario`: palavras do vocabulário que, na pergunta, faziam parte de um nome
    ("Custódia Fontes").
    No retrato público, as duas saem sempre, mesmo como palavra comum ("[nome] pagadoras";
    rodada dirigida do #194, ADR 0013).
    """

    desconhecidas: frozenset[str]
    do_vocabulario: frozenset[str]
    # Parte de nome de 2 letras ("Sá"): sai ao lado de nome ou de [nome] e depois de pista de
    # pessoa; sozinha, fica (senão "de" e "da" sairiam) (#207).
    curtas: frozenset[str] = frozenset()
    # Eco de nome próprio (#272): a palavra funcional ou pista que, na pergunta, era parte do nome
    # em minúsculas ("titular kenji dois") ou de 2 letras ("titular Kenji Oi"). Sai quando vem
    # com inicial maiúscula, em qualquer posição; em minúsculas, fica ("dois informes").
    proprios: frozenset[str] = frozenset()
    # As partes do nome (das duas classes do eco, de 2 letras ou mais) que, coladas pela
    # formatação ("**Kenji**Dois" mostra "KenjiDois"), também são nome (rodada dirigida 3 do PR
    # #297).
    partes_coladas: frozenset[str] = frozenset()

    @property
    def partes_de_nome(self) -> frozenset[str]:
        """Toda parte de nome ecoada das perguntas: no retrato público, vira [nome] mesmo que
        seja palavra comum (rodada dirigida do #194)."""
        return self.desconhecidas | self.do_vocabulario


def _corridas(texto: str) -> list[tuple[re.Match[str], int]]:
    """Palavras do texto com o número da corrida: palavras separadas só por espaço ficam na
    mesma corrida; pontuação, número ou marcador entre elas abre outra."""
    saida: list[tuple[re.Match[str], int]] = []
    corrida, fim = 0, None
    canonico = _canonico(texto)  # mesmas posições do texto exibido (#192)
    for m in _PALAVRA.finditer(canonico):
        if fim is not None and canonico[fim : m.start()].translate(_SEM_SELETORES).strip():
            corrida += 1
        saida.append((m, corrida))
        fim = m.end()
    return saida


def _nomes_na_pergunta(
    palavras: list[tuple[re.Match[str], int]],
) -> tuple[set[int], set[int], set[int]]:
    """Posições das palavras que formam nome composto, as do eco de nome próprio e, das
    primeiras, as do nome que veio de uma pista de pessoa.

    Nome: as que seguem uma pista de pessoa (mesmo depois de rótulo, abreviação ou aspas), as
    vizinhas de uma palavra desconhecida e as em sequência de 2+ com inicial maiúscula, fora das
    expressões fiscais. Só palavras sem dígito e que não sejam funcionais (conectivo, verbo,
    pronome) entram; substantivo comum entra ("Fulano Salas", "sr. Seguro"). Depois da pista, a
    funcional ou pista com inicial maiúscula também entra ("titular Kenji Dois", "titular Toda";
    decisão do Maestro na #272).

    Eco de nome próprio: depois da pista, o nome atravessa UMA funcional ou pista em minúsculas
    contígua ("titular kenji dois") e para nela (decisão do Maestro na #272). A classe fechada
    (preposição, artigo, contração) nunca vira eco de nome próprio: a partícula o nome atravessa
    pela regra dela ("titular maria da paz"), e as outras param o nome ("titular kenji no
    dossiê")."""
    nominais, funcionais = _vocabulario()
    grafo1, bens = _listas()["grafo1"], _listas()["bens"]
    pistas = _listas()["pistas_de_pessoa"]
    das_respostas = _vocabulario_das_respostas()
    normais = [_normal(m.group(0)) for m, _ in palavras]
    # Dentro de expressão exata de 2+ palavras ("Imposto de Renda", "Bens e Direitos"), nunca é
    # nome. O termo de uma palavra e a sigla ficam fora só das regras de maiúscula sem pista e
    # de palavra desconhecida: depois de pista ou ao lado de um nome, são parte dele ("titular
    # Kenji Doi"; o eco de nome vence o vocabulário, decisão do Maestro no PR #245).
    exatas = _em_expressao_exata(palavras, normais)
    de_varias = _em_expressao_exata(palavras, normais, uma_palavra=False)

    def pode_ser_nome(k: int) -> bool:
        palavra = palavras[k][0].group(0)
        return (
            not any(c.isdigit() for c in palavra)
            and normais[k] not in funcionais
            and normais[k] not in pistas
            and k not in de_varias
        )

    def funcional_no_nome(k: int, *, maiuscula: bool) -> bool:
        """A funcional ou pista que, depois da pista de pessoa, faz parte do nome (#272)."""
        palavra = palavras[k][0].group(0)
        return (
            (normais[k] in funcionais or normais[k] in pistas)
            and normais[k] not in _CONECTIVOS_DE_NOME
            and (maiuscula or normais[k] not in _CLASSE_FECHADA)
            and _inicial_maiuscula(palavra) == maiuscula
            and not any(c.isdigit() for c in palavra)
            and k not in de_varias
        )

    def no_nome_depois_de_pista(k: int) -> bool:
        return pode_ser_nome(k) or funcional_no_nome(k, maiuscula=True)

    def proprio_em_minusculas(k: int, anterior: int, nome: list[int]) -> bool:
        """A funcional em minúsculas depois do nome em minúsculas (#272): eco de nome próprio.
        Depois de um nome com maiúscula, a palavra em minúsculas não é dele ("titular Custódia
        Fontes faltam" deixa o "Faltam" das respostas)."""
        return (
            funcional_no_nome(k, maiuscula=False)
            and not _inicial_maiuscula(palavras[anterior][0].group(0))
            and any(pode_ser_nome(x) for x in nome)
        )

    sobrenomes = _sobrenomes_comuns()

    def desconhecida(k: int) -> bool:
        """Abre um nome: a palavra fora das listas, do vocabulário e do léxico, e também o
        sobrenome comum, que é sempre nome ("abril pessoa"; rodada 2 do PR #297), menos dentro
        da expressão exata de 2+ palavras."""
        palavra = palavras[k][0].group(0)
        if normais[k] in sobrenomes and k not in de_varias:
            return True
        return (
            k not in exatas
            and len(normais[k]) >= 3
            and normais[k] not in nominais | funcionais
            and normais[k] not in das_respostas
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

    def termo_do_dominio(k: int) -> bool:
        return normais[k] in grafo1 or bool(termos_de_assunto(palavras[k][0].group(0)))

    def maiusculo(k: int) -> bool:
        return _inicial_maiuscula(palavras[k][0].group(0))

    def contigua(a: int, b: int) -> bool:
        return _contiguas(palavras, a, b)

    def vizinha_do_nome(k: int, lado: int) -> int | None:
        """A palavra contígua ao lado de `k`, também do outro lado de uma ou duas partículas."""
        anterior, j = k, k + lado
        while 0 <= j < len(palavras):
            if not contigua(*((j, anterior) if lado < 0 else (anterior, j))):
                return None
            if normais[j] not in _CONECTIVOS_DE_NOME:
                return j
            if abs(j - k) > 2:
                return None
            anterior, j = j, j + lado
        return None

    def depois_das_particulas(i: int) -> int | None:
        """A palavra contígua depois de uma ou duas partículas seguidas a partir de `i` ("e
        da", "de da"); None se `i` não é partícula ou se a partícula fica solta."""
        alvo = i
        while alvo < len(palavras) and normais[alvo] in _CONECTIVOS_DE_NOME and alvo - i < 2:
            if alvo + 1 >= len(palavras) or not contigua(alvo, alvo + 1):
                return None
            alvo += 1
        return alvo if alvo > i and normais[alvo] not in _CONECTIVOS_DE_NOME else None

    def sem_sigla_nem_codigo(k: int) -> bool:
        palavra = palavras[k][0].group(0)
        return not _sigla_exata(palavra) and _CODIGO.fullmatch(palavra) is None

    def cruza_para(alvo: int) -> bool:
        """Depois da partícula, a palavra é do nome pela regra da pista. Em minúsculas, nunca o
        termo do domínio ("titular fulana do dossiê"); com maiúscula, nunca a sigla, o código nem
        o termo exato ("titular kenji dos DARFs"); o sobrenome comum é sempre nome."""
        if not no_nome_depois_de_pista(alvo):
            return False
        if normais[alvo] in sobrenomes:
            return True
        if not sem_sigla_nem_codigo(alvo):
            return False
        return (maiusculo(alvo) and alvo not in exatas) or not termo_do_dominio(alvo)

    def abre_depois_da_pista(alvo: int) -> bool:
        """Depois de "pista + partícula" ("a esposa do Kenji", "o filho da yumi"), o nome só
        começa com maiúscula, palavra desconhecida ou sobrenome comum ("o titular do imóvel"
        não é nome)."""
        if not pode_ser_nome(alvo) or not sem_sigla_nem_codigo(alvo):
            return False  # nem a pista nem a funcional ("A mãe do Titular" não é nome)
        return (maiusculo(alvo) and alvo not in exatas) or desconhecida(alvo)

    no_nome: set[int] = set()
    proprios: set[int] = set()
    da_pista: set[int] = set()
    for k in range(len(palavras)):
        if normais[k] in pistas:
            j = k + 1
            if j >= len(palavras) or not _ligada_a_pista(
                palavras[k][0], palavras[j][0], palavras[j][1] == palavras[k][1]
            ):
                continue
            entre = palavras[k][0].string[palavras[k][0].end() : palavras[j][0].start()]
            if "\n" in entre or "\r" in entre:
                continue  # a linha nova abre frase: "titular", quebra, "No ano de 2025"
            if normais[j] in _CONECTIVOS_DE_NOME:
                inicio = depois_das_particulas(j)
                if inicio is None or not abre_depois_da_pista(inicio):
                    continue
                j = inicio
            elif "(" in entre or "[" in entre:
                # Depois de "pista (", o aparte pode ser comum ("dependente (maior de 21 anos)").
                if not abre_depois_da_pista(j):
                    continue
            elif not no_nome_depois_de_pista(j):
                continue
            nome = [j]
            i = j + 1
            while len(nome) < _PALAVRAS_DE_UM_NOME and i < len(palavras):
                if not contigua(i - 1, i):
                    break
                if no_nome_depois_de_pista(i):
                    nome.append(i)
                    i += 1
                    continue
                # O nome atravessa uma ou duas partículas com o estado da pista: a palavra
                # seguinte segue a mesma regra, com maiúscula eco inteiro, em minúsculas eco de
                # nome próprio ("titular Yumi de Toda", "titular kenji de dois", "Yumi e da
                # Toda"; rodadas 1 e 2 do PR #297). A partícula em si não é eco.
                alvo = i
                if normais[i] in _CONECTIVOS_DE_NOME:
                    depois = depois_das_particulas(i)
                    if depois is None:
                        break
                    alvo = depois
                    if cruza_para(alvo):
                        nome.append(alvo)
                        i = alvo + 1
                        continue
                if proprio_em_minusculas(alvo, nome[-1], nome):
                    proprios.add(alvo)
                break
            no_nome |= set(nome)
            da_pista |= set(nome)
        elif desconhecida(k):
            no_nome |= {k} | estender(k, -1, 3) | estender(k, 1, 3)
    elegivel = [
        _inicial_maiuscula(palavras[k][0].group(0)) and pode_ser_nome(k) and k not in exatas
        for k in range(len(palavras))
    ]
    no_nome |= _sequencias_com_maiuscula(palavras, normais, elegivel)

    # Maiúscula sem pista (decisões do Maestro na rodada 5; como na base): no meio da frase,
    # qualquer palavra do vocabulário ("informes de Salas", "dossiê de Seguro"); no início de
    # frase, onde toda palavra tem maiúscula, só o bem do dia a dia que não é termo do domínio
    # ("Salas tem informes?", "Seguro tem pendência?"; "Financiamento precisa..." fica).
    # Siglas e códigos ficam de fora.
    for k in range(len(palavras)):
        palavra = palavras[k][0].group(0)
        sigla = _sigla_exata(palavra)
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

    # Sem pista, a funcional com maiúscula no meio da frase, colada a um nome dos dois lados
    # (também do outro lado de partícula), é eco de nome próprio: "de Kenji Toda" faz "Toda
    # entregou" sair, e "de Oi Kenji", "Oi entregou". A regra segue pela que entrou ("de Kenji
    # Toda Oi"). A classe fechada, a pista e o começo de frase ficam de fora (rodadas 2 e 3 do PR
    # #297; a mesma regra da resposta).
    fila, vistas = sorted(no_nome | proprios), no_nome | proprios
    while fila:
        k = fila.pop()
        for lado in (-1, 1):
            vizinha = vizinha_do_nome(k, lado)
            if (
                vizinha is None
                or vizinha in vistas
                or normais[vizinha] in _CLASSE_FECHADA
                or normais[vizinha] in pistas
                or not funcional_no_nome(vizinha, maiuscula=True)
                or _inicio_de_frase(palavras[vizinha][0])
            ):
                continue
            # A sigla não é nome: a da lista, e a toda em maiúsculas ao lado de nome que não é
            # ("o CPF do Kenji", "a ME do Kenji"). Do lado esquerdo, só no meio da corrida: a
            # saudação depois de emoji, marcador de lista ou reticências fica ("👋 Oi Kenji").
            texto_vizinha = palavras[vizinha][0].group(0)
            if _sigla_exata(texto_vizinha) or (
                texto_vizinha.isupper() and not palavras[k][0].group(0).isupper()
            ):
                continue
            if lado < 0 and (vizinha == 0 or palavras[vizinha - 1][1] != palavras[vizinha][1]):
                continue
            proprios.add(vizinha)
            vistas.add(vizinha)
            fila.append(vizinha)
    return no_nome, proprios - no_nome, da_pista


def _leituras_da_pergunta(perguntas: Iterable[str]) -> Iterator[str]:
    """Cada pergunta, e a com invisível de formatação (Cf) ou algarismo de nota lida também de
    dois jeitos: sem ele ("Ken" + hífen suave + "ji" é "Kenji"; "Kenji²" é "Kenji") e com ele
    como espaço ("yumi" + ZWSP + "nakamura" são duas palavras). Os ecos das leituras se somam:
    na dúvida, mascara-se (rodadas 2 e 3 do PR #297)."""
    for pergunta in perguntas:
        if not any(_transparente(c) for c in pergunta):
            yield pergunta
            continue
        # As duas classes podem se misturar ("Ken" + hífen suave + "ji²Toda"): cada uma sai ou
        # vira espaço, nas quatro combinações. O seletor de variação é da classe do invisível:
        # sem ele, a palavra não se corta; como espaço, "Kenji" + U+FE0F + "Nakamura" também são
        # duas partes do nome. Na dúvida, mascara-se.
        leituras = {
            "".join(inv if _invisivel(c) else nota if _nota(c) else c for c in pergunta)
            for inv in ("", " ")
            for nota in ("", " ")
        }
        yield from sorted(leituras)


def _siglas_soltas(
    palavras: list[tuple[re.Match[str], int]],
    normais: list[str],
    no_nome: set[int],
    da_pista: set[int],
    proprios: set[int],
    reais: set[int],
) -> set[int]:
    """As palavras do nome que são sigla solta: 2 letras, todas em maiúsculas, sem pista e sem
    outra parte de nome ao lado que não seja também sigla ("imóveis em SP", "em SP e RJ", "da PF
    do titular"). Saem só ao lado de nome (#207), não sozinhas. Na pista ou junto do nome, a
    palavra é parte dele, em qualquer caixa ("titular KENJI OI", "KENJI SÁ"; rodada 3 do PR
    #297). Ao lado é contígua como no nome (aspas e traço colado ligam; a linha nova corta),
    também do outro lado de até duas partículas ("Yumi e da SÁ"); o eco de nome próprio liga
    ("KENJI TODA SÁ"). Só a parte de nome de verdade (`reais`: da pista, sobrenome comum, palavra
    desconhecida) tira a sigla de solta: a palavra do vocabulário que entrou no nome só pela
    caixa não ("QUAIS IMÓVEIS EM SP FALTAM?")."""
    nomes = no_nome | proprios

    def contigua(a: int, b: int) -> bool:
        return min(a, b) >= 0 and max(a, b) < len(palavras) and _contiguas(palavras, a, b)

    def ligadas(k: int) -> set[int]:
        grupo, fila = {k}, [k]
        while fila:
            i = fila.pop()
            for lado in (-1, 1):
                j = i + lado
                if not contigua(*((j, i) if lado < 0 else (i, j))):
                    continue
                cruzadas = 0
                while j not in nomes and normais[j] in _CONECTIVOS_DE_NOME and cruzadas < 2:
                    if not contigua(*((j + lado, j) if lado < 0 else (j, j + lado))):
                        break
                    j, cruzadas = j + lado, cruzadas + 1
                if j in nomes and j not in grupo:
                    grupo.add(j)
                    fila.append(j)
        return grupo

    return {
        k
        for k in no_nome - da_pista
        if len(normais[k]) == 2
        and palavras[k][0].group(0).isupper()
        and not (ligadas(k) - {k}) & reais
    }


def _partes_para_colar(normal: str) -> set[str]:
    """As partes do nome que podem aparecer coladas a outra ("silva-toda" dá "silvatoda",
    "silva" e "toda"; "d'avila" dá "davila" e "avila"): só as de 2 letras ou mais."""
    pedacos = [p for p in re.split(r"['-]", normal) if p]
    candidatas = {"".join(pedacos), *pedacos}
    return {c for c in candidatas if len(c) >= 2}


_PARTICULAS_COLADAS = ("das", "dos", "de", "da", "do", "e", "d")


def _colada(normal: str, partes: frozenset[str]) -> bool:
    """A palavra é a junção de 2 a 6 partes do nome da conversa, em qualquer ordem, também com
    até duas partículas no meio ("kenjidois", "lisa", "kenjinakamura", "kenjidetoda"; decisão do
    Maestro na #272, rodada dirigida 3 do PR #297)."""
    texto = normal.replace("-", "").replace("'", "")
    if len(texto) < 4 or not partes:
        return False

    @cache
    def junta(i: int, ja: int, particulas: int) -> bool:
        if i == len(texto):
            return ja >= 2
        if ja == _PALAVRAS_DE_UM_NOME:
            return False
        for j in range(i + 2, len(texto) + 1):
            if texto[i:j] in partes and junta(j, ja + 1, particulas):
                return True
        if ja > 0 and particulas < 2:
            for particula in _PARTICULAS_COLADAS:
                if texto.startswith(particula, i) and junta(i + len(particula), ja, particulas + 1):
                    return True
        return False

    return junta(0, 0, 0)


def _ecos_de_nome(perguntas: Iterable[str]) -> _Ecos:
    """O que um nome digitado pelo usuário (em qualquer caixa, com ou sem acento) vira, se a
    resposta o repetir: as palavras desconhecidas e as do vocabulário que formavam um nome."""
    desconhecidas: set[str] = set()
    do_vocabulario: set[str] = set()
    curtas: set[str] = set()
    proprios: set[str] = set()
    para_colar: set[str] = set()
    conhecidas = _nao_nomes()
    das_respostas = _vocabulario_das_respostas()
    sobrenomes = _sobrenomes_comuns()
    for pergunta in _leituras_da_pergunta(perguntas):
        # Tokens e ids pessoais não são palavras digitadas (o "cpf" de "<cpf:...>"). Código do
        # domínio não é nome: sai da pergunta e corta a corrida.
        limpa = _TOKEN_CPF.sub(" ", _ID_PESSOAL.sub(" ", pergunta))
        palavras = [(m, c) for m, c in _corridas(limpa) if not _protegido(limpa, m)]
        normais = [_normal(m.group(0)) for m, _ in palavras]
        # Termo do domínio (DARF, Receita Federal, Informe de Rendimentos) não vira eco pela
        # regra de palavra desconhecida (#207). O nome reconhecido em `_nomes_na_pergunta` (depois
        # de pista ou ao lado de palavra desconhecida) vence o vocabulário e vira eco.
        do_dominio = _em_expressao_exata(palavras, normais)
        de_varias = _em_expressao_exata(palavras, normais, uma_palavra=False)
        no_nome, no_nome_proprio, da_pista = _nomes_na_pergunta(palavras)

        # A parte de nome de verdade, que tira a sigla de solta: a da pista, a de 2 letras que não
        # é toda em maiúsculas, o sobrenome comum e a palavra desconhecida.
        reais = {
            j
            for j in no_nome | no_nome_proprio
            if j in da_pista
            or (len(normais[j]) == 2 and not palavras[j][0].group(0).isupper())
            or (
                len(normais[j]) >= 3
                and (
                    normais[j] in sobrenomes
                    or (
                        normais[j] not in conhecidas
                        and normais[j] not in das_respostas
                        and not termos_de_assunto(palavras[j][0].group(0))
                    )
                )
            )
        }
        siglas = _siglas_soltas(palavras, normais, no_nome, da_pista, no_nome_proprio, reais)
        # As partes que podem aparecer coladas pela formatação: as das duas classes do eco, sem
        # a sigla solta e sem a inicial ("D. A." não dá "da").
        for k in (no_nome - siglas) | no_nome_proprio:
            para_colar |= _partes_para_colar(normais[k])

        # Em minúsculas, é só eco de nome próprio: sai com maiúscula, e em minúsculas fica, também
        # ao lado do nome ("titular kenji no dossiê": "no" fica).
        proprios |= {normais[k] for k in no_nome_proprio}
        # A de 2 letras também sai ao lado do nome, como toda parte curta ("titular kenji oi"
        # faz "Kenji oi" sair; rodada 3 do PR #297).
        curtas |= {
            normais[k]
            for k in no_nome_proprio
            if len(normais[k]) == 2 and normais[k] not in _CLASSE_FECHADA
        }
        for k in no_nome:
            palavra = palavras[k][0].group(0)
            normal = normais[k]
            # As partes de 2 letras do nome, também as da composta ("Sá" de "d'Ávila-Sá", "Oi" de
            # "Kenji-Oi"): saem ao lado do nome (#207) e, com maiúscula, também sozinhas, como
            # eco de nome próprio ("Sozinhos, entram na mesma regra", decisão do Maestro na #272).
            # A partícula nunca é eco. A classe fechada só entra com maiúscula na grafia original
            # ("titular Kenji No"; em "titular kenji no dossiê", o "no" nem entra no nome). A
            # sigla solta sai só ao lado de nome (rodadas 2 e 3 do PR #297).
            sigla = k in siglas
            for original in re.split(r"['-]", palavra):  # também a elisão: "D'Sa", "O'Sá"
                parte = _normal(original)
                if len(parte) != 2 or parte in _CONECTIVOS_DE_NOME:
                    continue
                if parte in _CLASSE_FECHADA and not _inicial_maiuscula(original):
                    continue
                curtas.add(parte)
                if not sigla:
                    proprios.add(parte)
            if len(normal) < 3:
                continue
            for parte in _partes_de_nome(normal):
                if parte in conhecidas or termos_de_assunto(palavra if parte == normal else parte):
                    do_vocabulario.add(parte)
                else:
                    desconhecidas.add(parte)
            desconhecidas |= _colados(normal)
        for k, (m, _) in enumerate(palavras):
            normal = normais[k]
            # A posição já classificada como eco de nome próprio não volta como eco inteiro (o
            # "filho" de "titular kenji filho"); outra ocorrência da palavra segue a regra.
            if k in no_nome_proprio or len(normal) < 3:
                continue
            # O sobrenome comum é sempre eco, também no léxico e nas listas antigas (rodada 1 do
            # Lince no PR #297; decisão do Maestro na #272). Dentro da expressão exata de 2+
            # palavras do domínio, vale o termo ("Fontes Pagadoras", rodada 5 do #125); a parte de
            # um termo composto do domínio também ("Leão" de "Carnê-Leão", ADR 0013).
            if k not in de_varias:
                if normal in sobrenomes:
                    desconhecidas.add(normal)
                elif k not in do_dominio:
                    desconhecidas |= {p for p in _partes_de_nome(normal) if p in sobrenomes}
            if k in do_dominio:
                continue
            if (
                normal not in conhecidas
                and normal not in das_respostas
                and not termos_de_assunto(m.group(0))
            ):
                desconhecidas |= {
                    p for p in _partes_de_nome(normal) if p not in conhecidas | das_respostas
                }
                desconhecidas |= _colados(normal)
    return _Ecos(
        frozenset(desconhecidas),
        frozenset(do_vocabulario - desconhecidas),
        frozenset(curtas),
        frozenset(proprios),
        frozenset(para_colar),
    )


def _colados(normal: str) -> set[str]:
    """As grafias coladas do nome, que também são eco (#207): a do nome inteiro, sem elisão nem
    hífen ("fulvia-marisol" dá "fulviamarisol"; "d'avila-sa" dá "davilasa"), e a da elisão de
    cada parte do hífen ("d'avila-sa" dá "davila")."""
    inteiro = re.sub(r"['-]", "", normal)
    por_parte = {p.replace("'", "") for p in normal.split("-") if "'" in p}
    return {c for c in {inteiro} | por_parte if c != normal and len(c) >= 3}


_NOMES_SEGUIDOS = re.compile(r"\[nome\](?:[ \t]*\[nome\])+")
NOME, TELEFONE = "[nome]", "[telefone]"


# Marcadores que o próprio retrato escreve: a palavra dentro deles não é texto do usuário.
_MARCADOR = re.compile(
    r"\[(?:nome|CPF|CNPJ|número|telefone|e-mail|link|omitido|pessoa-\d+)\]|<(?:cpf|cnpj)>",
    re.IGNORECASE,
)
_MARCADOR_DE_NOME = "[nome]"
# Entre partes de um nome (regra 1 do ADR 0013), além do espaço: hífen, U+2010, U+2011,
# meia-risca, travessão e crase.
_DELIMITADORES_DE_NOME = frozenset("-\u2010\u2011\u2013\u2014`")


def _sem_ecos(texto: str, ecos: _Ecos, *, so_ecos: bool = False) -> str:
    """O texto com as faixas de nome trocadas por [nome] e os [nome] seguidos juntos (#183)."""
    saida = aplicar(
        texto, [(i, f, NOME) for i, f in _trechos_de_nome(texto, ecos, so_ecos=so_ecos)]
    )
    return _NOMES_SEGUIDOS.sub(NOME, saida)


def _trechos_de_nome(texto: str, ecos: _Ecos, *, so_ecos: bool = False) -> list[tuple[int, int]]:
    """Troca por [nome] o que pode ser nome. Na dúvida, mascara.

    Regra do retrato público (rodada dirigida do #194, decisão do Maestro, ADR 0013):
    - **Eco**: toda palavra que, na forma de comparação (NFKC, casefold, sem acento, variantes
      de apóstrofo, hífen e espaço), é igual a uma parte de nome ecoada das perguntas da
      conversa vira [nome], MESMO QUE SEJA PALAVRA COMUM. A palavra composta (hífen ou
      apóstrofo) com uma parte assim sai inteira ("fulano-salas"; a elisão fica: "d'[nome]").
      Vale com hífen, U+2011, meia-risca, travessão, crase e colado a um [nome] gravado.
    - **Código do domínio** (lista exata do seed, contra o token original inteiro) e marcador
      já escrito pelo retrato ("[nome]", "[CPF]", "[pessoa-1]"...) nunca saem.

    Além dos ecos, fora do título e do resumo da pergunta (`so_ecos`), sai o que tem forma de
    nome (#125): palavra com maiúscula depois de pista de pessoa, sequência de 2+ palavras com
    maiúscula e a palavra com maiúscula ao lado de um token mascarado (o [nome] já gravado
    conta). Nessas, ficam de fora a expressão exata ("Imposto de Renda", "Receita Federal"),
    as palavras funcionais, as siglas e os códigos."""
    listas = _listas()
    funcionais, pistas = listas["funcionais"] | _CLASSE_FECHADA, listas["pistas_de_pessoa"]
    nomes = ecos.partes_de_nome
    # O algarismo de nota é transparente (decisão do Maestro na #272; rodadas 2 e 3 do PR #297):
    # sozinho, não é palavra ("[nome]² Toda"); na regra de forma, na pista, na partícula e na
    # expressão exata, a palavra vale sem ele ("To²da", "titular¹", "Receita Federal²"); no eco,
    # no eco de nome próprio e na parte curta, também partida nele, e cada parte sem o algarismo
    # colado no fim ("Silva-Kenji2"). O código protegido nem chega aqui.
    palavras = [(m, c) for m, c in _corridas(texto) if not all(_nota(x) for x in m.group(0))]
    normais = [_normal(m.group(0)) for m, _ in palavras]
    # A base é a palavra sem a nota e sem o hífen ou o apóstrofo que sobram na ponta ("²-Toda").
    bases = [_sem_notas(m.group(0)).translate(_SEM_SELETORES).strip("'-") for m, _ in palavras]
    normais_base = [_normal(b) for b in bases]
    variantes = [_variantes(m.group(0)) for m, _ in palavras]
    total = len(palavras)
    exatas = _em_expressao_exata(palavras, normais_base)
    marcadores = [(m.start(), m.end()) for m in _MARCADOR.finditer(texto)]
    inicios = [a for a, _ in marcadores]  # em ordem, sem sobreposição

    def no_marcador(m: re.Match[str]) -> bool:
        k = bisect.bisect_right(inicios, m.start()) - 1
        return k >= 0 and m.end() <= marcadores[k][1]

    intocada = [_protegido(texto, m) or no_marcador(m) for m, _ in palavras]

    def eco(k: int) -> bool:
        return normais[k] in nomes or eco_da_grafia(variantes[k])

    def eco_da_grafia(grafias: list[str]) -> bool:
        for variante in grafias:
            inteiras = {_normal(variante), _normal(_sem_algarismo_no_fim(variante))}
            partes = {_normal(f) for formas in _partes_da_grafia(variante) for f in formas}
            if any(len(n) >= 3 and n in nomes for n in inteiras | partes):
                return True
            if any(_colada(n, ecos.partes_coladas) for n in inteiras):
                return True
        return False

    def proprio(k: int) -> bool:
        """O eco de nome próprio (#272): sai com inicial maiúscula, em qualquer posição. Na
        composta, basta uma parte, com a inicial maiúscula na grafia original, e ela sai inteira
        ("Dois-confirmado", "Silva-Dois²"; regra 1 do ADR 0013). Em minúsculas, fica. No título
        e no resumo (so_ecos), a palavra veio da própria pergunta, onde era parte do nome: vale
        em qualquer caixa. A parte de 2 letras sozinha segue a regra da #207 e fica."""
        return proprio_da_grafia(variantes[k])

    def proprio_da_grafia(grafias: list[str]) -> bool:
        for variante in grafias:
            partes = _partes_da_grafia(variante)
            if len(partes) == 1:  # a palavra simples, também com a nota ou o algarismo no fim
                for f in partes[0]:
                    n = _normal(f)
                    if ((so_ecos and len(n) >= 3) or _inicial_maiuscula(f)) and n in ecos.proprios:
                        return True
            elif any(
                f[:1].isupper() and _normal(f) in ecos.proprios for formas in partes for f in formas
            ):
                return True
        return False

    def curta(f: str) -> bool:
        """A parte é curta do nome. A da classe fechada só com maiúscula: em minúsculas, é a
        preposição ("O dependente no exterior"; rodada 3 do PR #297)."""
        n = _normal(f)
        return n in ecos.curtas and (n not in _CLASSE_FECHADA or _inicial_maiuscula(f))

    def curtas_da_palavra(k: int) -> list[list[bool]]:
        """Para cada variante da palavra, quais das partes são curtas."""
        return [
            [any(curta(f) for f in formas) for formas in _partes_da_grafia(variante)]
            for variante in variantes[k]
        ]

    def juntas(a: int, b: int) -> bool:
        return 0 <= a < total and 0 <= b < total and palavras[a][1] == palavras[b][1]

    def maiuscula(k: int) -> bool:
        palavra = bases[k]  # sem a nota no fim: "Toda²" é "Toda"
        return (
            not intocada[k]
            and _inicial_maiuscula(palavra)
            and not any(c.isdigit() for c in palavra)
            and _CODIGO.fullmatch(palavra) is None
            and not _sigla_exata(palavra)
            and normais_base[k] not in funcionais
            and normais_base[k] not in pistas
            and k not in exatas
        )

    def maiuscula_colada(k: int) -> bool:
        """A palavra com inicial maiúscula no meio da frase, colada a um nome, também é parte
        dele quando é funcional, pista ou do vocabulário ("[nome] Dois", "[nome] Pessoa"; decisão
        do Maestro na #272). Sigla, código e expressão exata continuam de fora; a partícula também
        (ela não é eco: "[nome] Da [nome]"), e a palavra toda em maiúsculas, em que a caixa não
        diz nada ("O TITULAR [nome] DE [nome] TEM 2 INFORMES")."""
        palavra = bases[k]  # sem a nota: "[nome] Toda²", "[nome] To²da"
        return (
            not intocada[k]
            and _inicial_maiuscula(palavra)
            and not palavra.isupper()
            and normais_base[k] not in _CONECTIVOS_DE_NOME
            and not any(c.isdigit() for c in palavra)
            and _CODIGO.fullmatch(palavra) is None
            and not _sigla_exata(palavra)
            and k not in exatas
            and not _inicio_de_frase(palavras[k][0])
        )

    def depois_de_pista(k: int) -> bool:
        return (
            k > 0
            and normais_base[k - 1] in pistas
            and _ligada_a_pista(palavras[k - 1][0], palavras[k][0], juntas(k - 1, k))
        )

    def colada(a: int, b: int) -> bool:
        """Só a meia-risca, o travessão ou a crase entre as duas palavras, colados; ou a inicial
        com ponto antes da segunda ("Kenji Y. Nakamura")."""
        if not (0 <= a < total and 0 <= b < total):
            return False
        meio = texto[palavras[a][0].end() : palavras[b][0].start()]
        return (len(meio) == 1 and meio in _UNEM_NOME_COLADOS) or _depois_de_inicial(palavras, a, b)

    def nucleo(k: int) -> tuple[int, int]:
        """As bordas da palavra sem a nota e o hífen ou o apóstrofo das pontas ("²-Toda")."""
        m = palavras[k][0]
        t = m.group(0)
        i, f = 0, len(t)
        while i < f and (_transparente_no_nome(t[i]) or t[i] in "'-"):
            i += 1
        while f > i and (_transparente_no_nome(t[f - 1]) or t[f - 1] in "'-"):
            f -= 1
        return m.start() + i, m.start() + f

    def ao_lado_de_nome_gravado(k: int, *, atravessa_particula: bool = False) -> bool:
        """Só branco (também a quebra de linha, como em `juntas`) ou um delimitador de nome
        colado entre a palavra e um [nome] já gravado ("[nome]\\nToda", "[nome]-Toda"). Com
        `atravessa_particula`, também uma partícula no meio ("[nome] de Toda")."""
        inicio, fim = nucleo(k)
        if atravessa_particula:
            if k > 0 and normais_base[k - 1] in _CONECTIVOS_DE_NOME and juntas(k - 1, k):
                inicio = palavras[k - 1][0].start()
            if k + 1 < total and normais_base[k + 1] in _CONECTIVOS_DE_NOME and juntas(k, k + 1):
                fim = palavras[k + 1][0].end()
        # Entre a palavra e o [nome]: branco e nota, depois no máximo um delimitador colado ao
        # [nome], e nota; a nota é transparente ("[nome]² Toda", "[nome]²-Toda", "Toda-²[nome]").
        # Com branco dos dois lados, o traço é separador de frase ("[nome] - Toda" fica).
        antes = texto[:inicio][::-1]
        depois = texto[fim:]
        return _colada_ao_marcador(antes, _MARCADOR_DE_NOME[::-1]) or _colada_ao_marcador(
            depois, _MARCADOR_DE_NOME
        )

    sai = [not intocada[k] and (eco(k) or proprio(k)) for k in range(total)]

    def so_seletores(a: int, b: int) -> bool:
        meio = texto[palavras[a][0].end() : palavras[b][0].start()]
        return bool(meio) and all(c in _SELETORES_SET for c in meio)

    # O seletor de variação é transparente (decisão do Maestro na #272): as palavras separadas só
    # por ele também são lidas juntas ("Ken" + U+FE0F + "ji" é "Kenji"), e saem todas se a junção
    # for nome. Lidas separadas, cada uma segue a regra (U+2139 + U+FE0F + "Kenji": sai o nome, e o emoji fica).
    k = 0
    while k < total:
        fim = k
        while fim + 1 < total and so_seletores(fim, fim + 1):
            fim += 1
        if fim > k and not any(intocada[i] for i in range(k, fim + 1)):
            pecas = [palavras[i][0].group(0) for i in range(k, fim + 1)]
            junta = "".join(pecas)
            limites = list(itertools.accumulate(len(p) for p in pecas))[:-1]
            # Só a parte que o seletor atravessa é lida junta: na composta, a outra parte já foi
            # lida sozinha (U+2139 + U+FE0F + "Kenji-Toda" não leva o emoji junto).
            atravessadas = [
                m.group(0)
                for m in re.finditer(r"[^'-]+", junta)
                if any(m.start() < limite < m.end() for limite in limites)
            ]
            if any(
                _normal(t) in nomes
                or eco_da_grafia(_variantes(t))
                or proprio_da_grafia(_variantes(t))
                for t in atravessadas
            ):
                for i in range(k, fim + 1):
                    sai[i] = True
        k = fim + 1
    if not so_ecos:
        for k in range(total):
            sai[k] = sai[k] or (maiuscula(k) and depois_de_pista(k))
        elegiveis = [maiuscula(k) for k in range(total)]
        for k in _sequencias_com_maiuscula(palavras, normais_base, elegiveis):
            sai[k] = True
        mudou = True
        while mudou:  # ao lado de um nome: o nome continua
            mudou = False
            for k in range(total):
                vizinha = (
                    ((juntas(k - 1, k) or colada(k - 1, k)) and sai[k - 1])
                    or ((juntas(k, k + 1) or colada(k, k + 1)) and sai[k + 1])
                    or (
                        juntas(k - 2, k)
                        and normais_base[k - 1] in _CONECTIVOS_DE_NOME
                        and sai[k - 2]
                    )
                    or (
                        juntas(k, k + 2)
                        and normais_base[k + 1] in _CONECTIVOS_DE_NOME
                        and sai[k + 2]
                    )
                    or ao_lado_de_nome_gravado(k)
                )
                if (not sai[k] and vizinha and (maiuscula(k) or maiuscula_colada(k))) or (
                    not sai[k]
                    and (normais_base[k] in funcionais or normais_base[k] in pistas)
                    and maiuscula_colada(k)
                    and ao_lado_de_nome_gravado(k, atravessa_particula=True)
                ):
                    sai[k] = mudou = True

    def so_delimitador(a: int, b: int) -> bool:
        return all(
            c.isspace() or c in _DELIMITADORES_DE_NOME or _transparente_no_nome(c)
            for c in texto[a:b]
        )

    def trecho_de_nome(j: int) -> tuple[int, int] | None:
        """O trecho do vizinho `j` se ele é nome: a palavra que sai, o [nome] gravado ou outra
        parte curta do nome ("Li Sá": uma inicia a máscara da outra)."""
        m = palavras[j][0]
        if sai[j] or (not intocada[j] and any(any(p) for p in curtas_da_palavra(j))):
            return m.start(), m.end()
        k = bisect.bisect_right(inicios, m.start()) - 1
        if k >= 0 and m.end() <= marcadores[k][1]:
            a, b = marcadores[k]
            if texto[a:b].lower() == _MARCADOR_DE_NOME:
                return a, b
        return None

    def ligada_a_nome(k: int) -> bool:
        """Ao lado de um nome que sai ou de um [nome] gravado, nos dois sentidos: colada, ou com
        só espaço e os delimitadores de nome da regra 1 do ADR 0013 no meio (hífen, U+2010,
        U+2011, meia-risca, travessão, crase), também depois de um conectivo ("Fulano de Sá")."""
        m = palavras[k][0]
        for lado in (-1, 1):
            borda, j = (m.start() if lado < 0 else m.end()), k + lado
            if 0 <= j < total and normais_base[j] in _CONECTIVOS_DE_NOME:
                c = palavras[j][0]
                if so_delimitador(*((c.end(), borda) if lado < 0 else (borda, c.start()))):
                    borda, j = (c.start() if lado < 0 else c.end()), j + lado
            vizinho = trecho_de_nome(j) if 0 <= j < total else None
            if vizinho is None:
                continue
            if so_delimitador(*((vizinho[1], borda) if lado < 0 else (borda, vizinho[0]))):
                return True
        return False

    # A parte de 2 letras do nome ("Sá") sai ao lado de nome ou de [nome] e depois de pista;
    # sozinha, fica (#207). Vale também no título e no resumo da pergunta.
    mudou = bool(ecos.curtas)
    while mudou:
        mudou = False
        for k in range(total):
            if sai[k] or intocada[k]:
                continue
            # O composto pelo hífen ("li-sá") é conferido pelas partes e sai inteiro; a nota e o
            # algarismo do fim são transparentes ("Sá²", "Silva-S²á", "Sá-2").
            marcas = curtas_da_palavra(k)
            if not any(any(m) for m in marcas):
                continue
            curtas_juntas = any(a and b for m in marcas for a, b in itertools.pairwise(m))
            if curtas_juntas or ligada_a_nome(k) or depois_de_pista(k):
                sai[k] = mudou = True

    trechos: list[tuple[int, int]] = []
    for k, (m, _) in enumerate(palavras):
        if sai[k]:
            # A palavra partida pelo seletor sai num trecho só ("Ken" + U+FE0F + "ji").
            if trechos and k > 0 and sai[k - 1] and so_seletores(k - 1, k):
                trechos[-1] = (trechos[-1][0], m.end())
                continue
            # A elisão fica como estava no texto ("d'Ávila" vira "d'[nome]").
            elisao = _ELISAO.match(m.group(0))
            trechos.append((m.start() + (elisao.end() if elisao else 0), m.end()))
    return trechos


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


def texto_do_sistema(
    texto: str | None,
    apelidos: _Apelidos,
    ecos: _Ecos,
    *,
    so_ecos: bool = False,
    fonte: str | None = None,
) -> str | None:
    """Texto do retrato sem contato, documento, número longo, pseudônimo nem eco de nome. Só
    SUBSTITUI por marcadores. Com `so_ecos` (título e resumo da pergunta), o nome sai só como
    eco das perguntas, sem as regras de forma de nome (a caixa de título não é nome). A resposta
    do assistente, que é markdown, passa por `_resposta_mascarada`.

    `fonte`: no painel de fontes, o texto público já conferido do dispositivo (#267). Se é ele que
    está ali, a palavra não é nome."""
    if texto is None:
        return None
    saida = _sem_id_pessoal(texto, apelidos)
    if fonte is not None and _com_os_nomes(saida) == _com_os_nomes(fonte):
        return _com_os_nomes(fonte)
    return _texto_plano_mascarado(saida, ecos, so_ecos=so_ecos)


def _sem_id_pessoal(texto: str, apelidos: _Apelidos) -> str:
    """As trocas ATÔMICAS de um token inteiro, antes de o markdown ser lido; o resto da máscara só vê
    o texto visível (do bloco ou do campo de texto plano)."""

    def apelido(m: re.Match[str]) -> str:
        return (
            f"[{apelidos.de(m.group(1))}]"
            if m.group(0).lower().startswith("pessoa")
            else (CPF_PUBLICO)
        )

    saida = _ID_PESSOAL.sub(apelido, texto)
    saida = _TOKEN_CPF.sub(CPF_PUBLICO, saida)
    return _HEX64.sub(lambda m: f"[{apelidos.de(m.group(1))}]" if apelidos.conhecido(
        m.group(1)) else m.group(0), saida)  # fmt: skip


_FORMATACAO = frozenset("*_~`")


def _trechos_de_nome_sem_formatacao(
    texto: str, ecos: _Ecos, *, so_ecos: bool
) -> list[tuple[int, int]]:
    """O nome partido pela formatação do markdown ("**Ful**ana"), achado sem ela e levado de
    volta ao texto: no campo de texto plano, quem lê junta as partes. Só para nome; para número,
    o asterisco continua separador ("1234567 ** 8901" fica)."""
    if not any(c in _FORMATACAO for c in texto):
        return []
    posicoes = [i for i, c in enumerate(texto) if c not in _FORMATACAO]
    limpo = "".join(texto[i] for i in posicoes)
    return [
        (posicoes[a], posicoes[b - 1] + 1)
        for a, b in _trechos_de_nome(limpo, ecos, so_ecos=so_ecos)
        if a < b
    ]


@lru_cache(maxsize=4096)
def _faixas_do_texto_plano(texto: str, ecos: _Ecos | None, so_ecos: bool) -> tuple[Faixa, ...]:
    """As faixas proibidas de um texto como a pessoa o lê (o bloco do markdown ou o campo de
    texto plano), em etapas sobre o texto já mascarado e levadas ao texto dado (`Trilha`): o
    pseudônimo; o e-mail antes do número (o número dentro dele deixaria o domínio); o número
    como UNIDADE antes do CNPJ alfanumérico e do telefone, cujos regex partiriam a sequência
    máxima (decisão do Maestro: telefone com DDD vira [CPF], aceito); o nome; os [nome] seguidos
    viram um só (#183)."""
    trilha = Trilha.de(texto)
    trilha.trocar(trechos_pseudonimo(trilha.texto))
    trilha.trocar([(m.start(), m.end(), "[e-mail]") for m in _EMAIL.finditer(trilha.texto)])
    trilha.trocar(trechos_numeros(trilha.texto))
    trilha.trocar([(i, f, CNPJ) for i, f in trechos_cnpj_alfanumerico(trilha.texto)])
    trilha.trocar([(m.start(), m.end(), TELEFONE) for m in _TELEFONE.finditer(trilha.texto)])
    trilha.trocar([
        (m.start(), m.end(), TELEFONE) for m in _TELEFONE_LOCAL.finditer(trilha.texto)
        if _telefone_local(m) != m.group(0)
    ])  # fmt: skip
    trilha.trocar([
        (m.start(2), m.end(2), TELEFONE) for m in _CONTATO_COM_NUMERO.finditer(trilha.texto)
        if _numero_de_contato(m) != m.group(0)
    ])  # fmt: skip
    if ecos is not None:  # None: texto de fonte pública, em que a palavra não é nome (#267)
        nomes = _trechos_de_nome(trilha.texto, ecos, so_ecos=so_ecos)
        nomes += _trechos_de_nome_sem_formatacao(trilha.texto, ecos, so_ecos=so_ecos)
        trilha.trocar([(i, f, NOME) for i, f in nomes])
    trilha.trocar([(m.start(), m.end(), NOME) for m in _NOMES_SEGUIDOS.finditer(trilha.texto)])
    return tuple(trilha.faixas)


@lru_cache(maxsize=4096)
def _texto_plano_mascarado(texto: str, ecos: _Ecos, *, so_ecos: bool) -> str:
    """A máscara de um campo de texto plano: as faixas de TODAS as leituras (a original, as
    decodificadas e as intermediárias) saem pela união, nos deslocamentos do texto, até ficar
    estável; sem estabilizar, o campo sai [omitido] (rodada dirigida do #210)."""
    return mascarar_ate_estabilizar(texto, _faixas(ecos, so_ecos))


def _faixas(ecos: _Ecos | None, so_ecos: bool = False) -> Callable[[str], list[Faixa]]:
    def faixas(texto: str) -> list[Faixa]:
        return list(_faixas_do_texto_plano(texto, ecos, so_ecos))

    return faixas


# ------------------------------------------------- citação literal de fonte pública (#267)

_ASPA = "\u201c"  # a primeira separa o rótulo da citação do que é da fonte


class _Registro(BaseModel):
    """Um trecho literal, na mensagem do retrato: de que dispositivo é e o hash do texto citado. O da
    resposta traz também a linha em que o item começa e o selo dele; o do painel de fontes, não."""

    model_config = ConfigDict(strict=True)

    ref: str
    hash: str
    linha: NonNegativeInt | None = None
    selo: str | None = None


@dataclass(frozen=True)
class _Citada:
    """Uma citação literal numa resposta em markdown. O selo prende de quem ela é, a linha em que o
    item começa e o que está escrito nele: a diferença em qualquer um tira a exceção."""

    ref: str
    citacao: str
    linha: int
    selo: str


def _citada(ref: str, citacao: str, linha: int, escrito: str) -> _Citada:
    return _Citada(ref, citacao, linha, _hash(f"{ref}\n{linha}\n{escrito}"))


@lru_cache(maxsize=1024)
def _com_os_nomes(texto: str) -> str:
    """O texto de fonte pública: saem número, pseudônimo e contato, e as palavras ficam."""
    return mascarar_ate_estabilizar(texto, _faixas(None))


@lru_cache(maxsize=1024)
def _item_da_citacao(rotulo: str, citacao: str, ecos: _Ecos) -> str | None:
    """O item da lista com a citação. Entre aspas está o texto dela, com as quebras de linha. O rótulo é
    o do item escrito, sem os nomes: a palavra que já tinha saído não volta, e a que é eco agora sai.

    None: a conferência do item pronto, pelas duas vistas, ainda acha algo, e vale a máscara."""
    _, aspa, trecho = citacao.partition(_ASPA)
    sem_nomes = mascarar_ate_estabilizar(rotulo, _faixas(ecos))
    escrito = item(literal(sem_nomes + _com_os_nomes(aspa + trecho)), proposto=False)
    return escrito if por_bloco(escrito, _faixas(None)) == escrito else None


def _resposta_mascarada(
    texto: str, apelidos: _Apelidos, ecos: _Ecos, citadas: tuple[_Citada, ...]
) -> tuple[str, tuple[_Citada, ...]]:
    """A resposta do assistente, que é markdown: a máscara vale por BLOCO visível (#193), e a palavra
    das `citadas` não é nome. Devolve também onde elas ficaram; a que falta saiu mascarada."""
    return _markdown_mascarado(_sem_id_pessoal(texto, apelidos), ecos, citadas)


@lru_cache(maxsize=1024)
def _markdown_mascarado(
    texto: str, ecos: _Ecos, citadas: tuple[_Citada, ...]
) -> tuple[str, tuple[_Citada, ...]]:
    """Em cache: a leitura seguinte do mesmo retrato não refaz o trabalho (nem o do texto
    patológico que sai [omitido])."""

    def conferencia(c: _Citada) -> Conferencia:
        def confere(escrito: str, lido: str) -> str | None:
            if _citada(c.ref, c.citacao, c.linha, escrito) != c:
                return None
            return _item_da_citacao(lido.partition(_ASPA)[0], c.citacao, ecos)

        return confere

    por_linha = {c.linha: conferencia(c) for c in citadas}
    saida, itens = com_itens_conferidos(texto, _faixas(ecos), por_linha)
    ficaram = [_citada(c.ref, c.citacao, *itens[c.linha]) for c in citadas if c.linha in itens]
    return saida, tuple(ficaram)


def _hash(texto: str) -> str:
    return hashlib.sha256(texto.encode()).hexdigest()


def _dispositivo_citado(afirmacao: ClaimOut) -> str | None:
    """O dispositivo que a afirmação cita palavra por palavra: ela não tem marca de proposto, cita só
    ele e nada além de texto público."""
    refs = [r for r in afirmacao.citacoes if not r.startswith("Consulta:")]
    dispositivos = [r for r in refs if r.startswith("Dispositivo:")]
    if afirmacao.sinalizacoes or len(dispositivos) != 1 or not all(map(publica, refs)):
        return None
    return dispositivos[0]


def _trechos_literais(resposta: Mapping[str, Any]) -> tuple[tuple[_Citada, ...], dict[str, str]]:
    """O que a resposta cita palavra por palavra de fonte pública: as citações e, pela ref, o texto no
    painel de fontes. Vale a afirmação que o código montou, com `citacao_literal` aprovado."""
    passos = [p for p in resposta.get("verification", []) if p.get("regra") == "citacao_literal"]
    if not passos or not all(p.get("ok") is True for p in passos):
        return (), {}
    try:
        afirmacoes = [ClaimOut.model_validate(a) for a in resposta.get("claims", [])]
    except ValidationError:  # resultado antigo, fora do contrato de hoje
        return (), {}
    comeco, itens = prosa_e_itens(afirmacoes)
    citadas = tuple(
        _citada(ref, a.texto, linha, item(literal(a.texto), proposto=False))
        for linha, a in itens
        if (ref := _dispositivo_citado(a)) is not None
    )
    refs = {c.ref for c in citadas}
    fontes = {
        c["ref"]: c["texto"]
        for c in resposta.get("citations", [])
        if c.get("ref") in refs and c.get("texto")
    }
    # Com outra ordem ou com um item a mais, não se sabe de quem é cada um. O painel é pela ref.
    e_a_montagem = f"{resposta['answer']}\n\n".startswith(f"{comeco}\n\n")
    return (citadas if e_a_montagem else ()), fontes


def _ainda_publico(t: Texto) -> bool:
    """Texto da Receita, com ele, a fonte e as relações aprovados."""
    return (
        t.status == "aprovado"
        and t.natureza == "orientacao_receita"
        and publica(t.ref)
        and publica(t.ref_fonte)
    )


def _registros(mensagem: Mapping[str, Any]) -> list[_Registro]:
    """Os trechos literais que a mensagem guardou. O registro incompleto não conta, e o trecho dele
    sai mascarado."""
    gravados = mensagem.get("literais")
    registros = []
    for gravado in gravados if isinstance(gravados, list) else []:
        with suppress(ValidationError):
            registros.append(_Registro.model_validate(gravado))
    return registros


def refs_literais(snapshot: Mapping[str, Any]) -> list[str]:
    """Os dispositivos que a leitura do retrato relê no grafo."""
    return sorted({r.ref for m in snapshot.get("mensagens", []) for r in _registros(m)})


def _citacao_publica(
    citacao: dict[str, Any], apelidos: _Apelidos, ecos: _Ecos, fonte: str | None
) -> dict[str, Any]:
    original = str(citacao.get("ref", ""))
    ref = ref_publica(original, apelidos)
    # Ref de pessoa apelidada: o label acompanha (um Documento:<cpf:...> vira pessoa).
    label = "PessoaFisica" if ref != original else citacao.get("label")
    return {
        # O web mostra a ref (a chave da fonte) e o label como texto plano (#193).
        "ref": blindar_simples(ref),
        "label": blindar_simples(label) if isinstance(label, str) else label,
        "texto": texto_do_sistema(citacao.get("texto"), apelidos, ecos, fonte=fonte),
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
    # O eco de nome próprio também sai do resumo e do título ("titular kenji lista": a "lista"
    # é do nome; rodada 2 do PR #297).
    nomes = ecos.desconhecidas | ecos.do_vocabulario | ecos.proprios
    mensagens_publicas = []
    for linha in linhas:
        literais: list[_Registro] = []
        if linha["papel"] == "user":
            resumo, resumida = pergunta_publica(linha["conteudo"], nomes)
            conteudo = texto_do_sistema(resumo, apelidos, ecos, so_ecos=True) or ""
            citacoes: list[dict[str, Any]] = []
        else:
            resposta = sem_texto_interno(
                {**(linha.get("resultado") or {}), "answer": linha["conteudo"]}
            )
            # A abstenção é texto corrido, e a página lê markdown.
            texto = literal(resposta["answer"]) if resposta.get("abstained") else resposta["answer"]
            citadas, fontes = _trechos_literais(resposta)
            conteudo, ficaram = _resposta_mascarada(texto, apelidos, ecos, citadas)
            resumida = False
            citacoes = [
                _citacao_publica(c, apelidos, ecos, fontes.get(c.get("ref")))
                for c in resposta.get("citations", [])
            ]
            literais = [
                _Registro(ref=c.ref, hash=_hash(c.citacao), linha=c.linha, selo=c.selo)
                for c in ficaram
            ]
            literais += [_Registro(ref=ref, hash=_hash(t)) for ref, t in fontes.items()]
        mensagens_publicas.append(
            {
                "papel": linha["papel"],
                "conteudo": conteudo,
                "resumida": resumida,
                "criada_em": linha["criada_em"].isoformat(),
                "citacoes": citacoes,
            }
            | (
                {"literais": [r.model_dump(exclude_none=True) for r in literais]}
                if literais
                else {}
            )
        )
    titulo_seguro = titulo_publico(titulo, perguntas[0] if perguntas else None, nomes)
    return {
        "titulo": texto_do_sistema(titulo_seguro, apelidos, ecos, so_ecos=True) or "",
        "mensagens": mensagens_publicas,
    }


def retrato_vigente(
    snapshot: dict[str, Any], perguntas: list[str], relidos: Iterable[Texto] = ()
) -> dict[str, Any]:
    """O retrato GRAVADO, passado pela máscara VIGENTE na leitura (decisão do Maestro, #194; ADR
    0013): o retrato é congelado na criação, e um link criado antes de uma correção de
    privacidade não pode continuar saindo com o vazamento antigo. Como a projeção do #177, o
    gravado não muda.

    A leitura só SUBSTITUI por marcadores: nunca regenera nem troca conteúdo. O título gravado
    sai como está, só mascarado. As `perguntas` (todas as da conversa, também as de turnos fora
    do retrato) servem só como FONTE DE ECOS de nome, nunca como conteúdo. Ref, label, status
    e datas ficam como estão. No retrato que o `snapshot_publico` vigente monta, a leitura não
    muda nada (um teste confere em todos os casos do retrato).

    `relidos`: os dispositivos de `refs_literais`, como o grafo os dá AGORA (#267). O trecho
    literal só fica fora da regra de nome se o dispositivo DELE ainda é público e aprovado e se o
    texto, refeito, tem o hash que a mensagem guardou. Sem isso, sai mascarado como os outros."""
    ecos = _ecos_de_nome(perguntas)
    apelidos = _Apelidos()  # o gravado já traz os apelidos; nenhum id pessoal é conhecido aqui
    publicos = [t for t in relidos if _ainda_publico(t)]
    da_resposta = {(t.ref, _hash(t.citacao)): t.citacao for t in publicos}
    do_painel = {(t.ref, _hash(t.original)): t.original for t in publicos}
    mensagens = []
    for mensagem in snapshot.get("mensagens", []):
        registros = _registros(mensagem)
        fontes = {
            r.ref: do_painel[r.ref, r.hash] for r in registros if (r.ref, r.hash) in do_painel
        }
        citacoes = [
            {
                **citacao,
                "ref": blindar_simples(str(citacao.get("ref", ""))),
                "label": (
                    blindar_simples(citacao["label"])
                    if isinstance(citacao.get("label"), str)
                    else citacao.get("label")
                ),
                "texto": texto_do_sistema(
                    citacao.get("texto"), apelidos, ecos, fonte=fontes.get(str(citacao.get("ref")))
                ),
            }
            for citacao in mensagem.get("citacoes", [])
        ]
        conteudo = mensagem.get("conteudo") or ""
        if mensagem.get("papel") == "user":
            conteudo = texto_do_sistema(conteudo, apelidos, ecos, so_ecos=True)
        else:
            citadas = tuple(
                _Citada(r.ref, da_resposta[r.ref, r.hash], r.linha, r.selo)
                for r in registros
                if r.linha is not None and r.selo is not None and (r.ref, r.hash) in da_resposta
            )
            conteudo, _ = _resposta_mascarada(conteudo, apelidos, ecos, citadas)
        mensagens.append({**mensagem, "conteudo": conteudo, "citacoes": citacoes})
    titulo = texto_do_sistema(str(snapshot.get("titulo", "")), apelidos, ecos, so_ecos=True)
    return {**snapshot, "titulo": titulo or "", "mensagens": mensagens}
