"""Número e pseudônimo de CPF no retrato público, por BLOCO (#193; ADR 0013).

A máscara olhava o markdown cru. Um CPF com escape (`529\\.982`), com entidade (`&#53;`), partido
por formatação (`**529**.982`), com invisível no meio ou dentro de um endereço de link passava.
Decisões do Maestro (rodada dirigida do #186 e princípio dos bloqueantes do #210):

- **A unidade é o BLOCO**: parágrafo, título, item de lista, célula de tabela, bloco de
  código, lidos pelo markdown-it-py no servidor. Cada bloco é conferido por DUAS vistas, e
  basta uma achar algo:
  - (a) o texto VISÍVEL, montado atravessando os nós inline (negrito, itálico, riscado,
    código, link, entidades decodificadas, escapes resolvidos); o primeiro bloco de um item
    numerado começa pelo número que o navegador escreve (início da lista + posição);
  - (b) o TEXTO-FONTE inteiro do bloco (as linhas de origem, ou a célula), com
    percent-encoding e entidades decodificados e os invisíveis removidos: vê destino de link,
    info e conteúdo de código, o que o parser esconde. O que o parser descarta (definição de
    referência, célula excedente de tabela, linha sem bloco) também é conferido, e sai.
- O bloco com algo proibido (número longo, pseudônimo, contato, nome ecoado) vira, INTEIRO, o
  seu texto plano visível já mascarado e escapado. Perde a formatação, mas não sobra
  fragmento. Nenhuma substituição parcial no markdown cru: é ela que parte a sequência máxima.
- Campo de texto plano (título, pergunta, texto das citações, ref, label) passa pela mesma
  regra direto no texto, como o web o mostra.

**Números** (o algoritmo combinado com o web): a unidade é a sequência MÁXIMA de algarismos e
rótulos em que, entre uma parte e a seguinte, há no máximo 3 SEPARADORES: qualquer caractere
que não seja letra (Lu, Ll, Lt, Lo), algarismo nem vírgula, com cada sequência de espaços (a
quebra de linha inclusive) contando como um. A vírgula corta, para o valor em reais ficar em
claro. A marca de HTML escrita como texto (`<br>`, `</span>`, `<!-- -->`, `&nbsp;`, também com
escape, `\\<br\\>`) é ZONA: dentro dela nada corta nem conta no limite, mas algarismo é
algarismo; o rótulo usa os algarismos de fora da zona quando eles já são 11. 11 algarismos
viram `[CPF]`, 14 `[CNPJ]` e 12 ou mais de outro tamanho `[número]`; o dígito verificador não
importa. O rótulo que já chega trocado (`[CPF]`, `[CNPJ]`, `[número]`) vale por algarismo:
ligado a algarismo, o trecho inteiro vira `[número]`; sozinho, fica. O trecho trocado vai da
primeira à última parte. Antes da busca, o texto é lido como o olho o vê: NFKC, algarismo de
qualquer escrita como o ASCII, sem invisíveis, qualquer espaço Unicode como espaço.

Só vale no retrato público: o chat privado mostra o texto como é.
"""

from __future__ import annotations

import codecs
import html
import re
import unicodedata
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from functools import lru_cache

from markdown_it import MarkdownIt
from markdown_it.token import Token

CPF, CNPJ, NUMERO = "[CPF]", "[CNPJ]", "[número]"
_MAX_SEPARADORES = 3
_INVISIVEIS = frozenset({"\u200b", "\u200c", "\u200d", "\u2060", "\ufeff", "\u00ad"})
_PREENCHIMENTOS = frozenset({"\u3164", "\u115f", "\u1160", "\uffa0", "\u2800"})
_TRACOS = frozenset("\u2010\u2011\u2012\u2013\u2014\u2015\u2212\ufe58\ufe63\uff0d")
# Rótulo que já chega trocado: vale por algarismo (grupo "rotulo" das fixtures).
_ROTULO = re.compile(r"\[(?:CPF|CNPJ|número|numero)\]", re.IGNORECASE)
# Entidade (parte da zona); o "&lt;cpf:" do pseudônimo não é zona.
_ENTIDADE = re.compile(r"&(?!lt;cpf:)#?[0-9a-z]{1,32};", re.IGNORECASE)
# Letra que corta (Lu, Ll, Lt, Lo); a letra modificadora (Lm) é sinal e liga.
_LETRA = frozenset({"Lu", "Ll", "Lt", "Lo"})
_DIGITOS = frozenset("0123456789")
_HEXADECIMAL = frozenset("0123456789abcdefABCDEF")
_FORMATACAO = frozenset("*_~`")


@dataclass
class _Projecao:
    """O texto como o olho o lê, cada caractere com a sua origem [início, fim) no original."""

    chars: list[str] = field(default_factory=list)
    origem: list[tuple[int, int]] = field(default_factory=list)

    def emitir(self, texto: str, inicio: int, fim: int) -> None:
        for c in texto:
            self.chars.append(c)
            self.origem.append((inicio, fim))


@lru_cache(maxsize=1 << 14)
def _caractere(c: str) -> str:
    if c in "\n\r\t":
        return " "
    if c in _INVISIVEIS or unicodedata.combining(c):
        return ""
    categoria = unicodedata.category(c)
    if categoria in ("Cc", "Cf"):
        return ""
    if c in _PREENCHIMENTOS or categoria in ("Zs", "Zl", "Zp"):
        return " "
    if c in _TRACOS:
        return "-"
    if (decimal := unicodedata.decimal(c, None)) is not None:
        return str(decimal)
    return unicodedata.normalize("NFKC", c)


def _ler(texto: str) -> _Projecao:
    """A leitura: NFKC, algarismo de qualquer escrita em ASCII, sem invisíveis, e cada
    sequência de espaços (a quebra de linha inclusive) como um espaço só."""
    p = _Projecao()
    no_espaco = False
    for i, c in enumerate(texto):
        lido = _caractere(c)
        if not lido:
            continue  # o invisível não interrompe a sequência de espaços
        if lido.isspace():
            if no_espaco:
                p.origem[-1] = (p.origem[-1][0], i + 1)
                continue
            no_espaco = True
            p.emitir(" ", i, i + 1)
            continue
        no_espaco = False
        p.emitir(lido, i, i + 1)
    return p


def _zonas(lido: str) -> list[bool]:
    """Marca as posições dentro de zona, numa passada só (sem regex que volte atrás): o
    comentário fechado; o "<" seguido de algo que não é espaço nem "<" nem ">", até o próximo
    ">" sem "<" no meio (o pseudônimo "<cpf:" não); a entidade; o octeto "%XX" escrito como
    texto (regra do web: "529%2E982%2E247%25" mostra os 11 algarismos na tela, ainda que nenhuma
    decodificação os junte); a barra invertida logo antes."""
    n = len(lido)
    zona = [False] * n
    # O próximo "<" e o próximo ">" a partir de cada posição, para não varrer de novo.
    proximo_menor, proximo_maior = [n] * (n + 1), [n] * (n + 1)
    for i in range(n - 1, -1, -1):
        proximo_menor[i] = i if lido[i] == "<" else proximo_menor[i + 1]
        proximo_maior[i] = i if lido[i] == ">" else proximo_maior[i + 1]
    comentario_sem_fim = False
    i = 0
    while i < n:
        j = i + 1 if lido[i] == "\\" and i + 1 < n and lido[i + 1] in "<&%" else i
        fim = None
        if lido[j] == "<":
            if lido.startswith("<!--", j) and not comentario_sem_fim:
                fecha = lido.find("-->", j + 4)
                if fecha < 0:
                    comentario_sem_fim = True  # nenhum comentário depois daqui se fecha
                else:
                    fim = fecha + 3
            if fim is None and j + 1 < n:
                seguinte = lido[j + 1]
                pseudonimo = lido[j + 1 : j + 5].lower() == "cpf:"
                if not seguinte.isspace() and seguinte not in "<>" and not pseudonimo:
                    maior = proximo_maior[j + 1]
                    if maior < n and proximo_menor[j + 1] > maior:
                        fim = maior + 1
        elif lido[j] == "&" and (m := _ENTIDADE.match(lido, j)):
            fim = m.end()
        elif (
            lido[j] == "%"
            and j + 2 < n
            and lido[j + 1] in _HEXADECIMAL
            and lido[j + 2] in _HEXADECIMAL
        ):
            fim = j + 3
        if fim is None:
            i += 1
            continue
        zona[i:fim] = [True] * (fim - i)
        i = fim
    return zona


def _sequencias(lido: str) -> Iterator[tuple[int, int, int, int, bool]]:
    """(início, fim, algarismos, algarismos fora de zona, tem rótulo) de cada sequência máxima,
    nas posições da leitura."""
    zona = _zonas(lido)
    rotulos = {m.start(): m.end() for m in _ROTULO.finditer(lido)}

    def parte(j: int) -> int | None:
        if (fim := rotulos.get(j)) is not None:
            return fim
        return j + 1 if lido[j] in _DIGITOS else None

    i, n = 0, len(lido)
    while i < n:
        if (ultimo := parte(i)) is None:
            i += 1
            continue
        inicio, todos, fora, tem_rotulo, seguidos, j = i, 0, 0, False, 0, i
        while j < n:
            if (fim := parte(j)) is not None:
                if j in rotulos:
                    tem_rotulo = True
                else:
                    todos, fora = todos + 1, fora + (not zona[j])
                ultimo, seguidos, j = fim, 0, fim
                continue
            if zona[j]:
                j += 1
                continue
            c = lido[j]
            if c == "," or unicodedata.category(c) in _LETRA:
                break
            seguidos += 1
            if seguidos > _MAX_SEPARADORES:
                break
            j += 1
        yield inicio, ultimo, todos, fora, tem_rotulo
        i = ultimo


def _rotulo(todos: int, fora: int, tem_rotulo: bool) -> str | None:
    """Com rótulo e algarismo, [número]; com 11+ algarismos, pelo tamanho (os de fora de zona,
    se já são 11 ou mais): 11 [CPF], 14 [CNPJ], outro [número]."""
    if tem_rotulo:
        return NUMERO if todos else None
    if todos < 11:
        return None
    tamanho = fora if fora >= 11 else todos
    return CPF if tamanho == 11 else CNPJ if tamanho == 14 else NUMERO


Faixa = tuple[int, int, str]  # [início, fim) no texto e o rótulo que entra no lugar


def _unidas(faixas: list[Faixa]) -> list[Faixa]:
    """As faixas em ordem, as sobrepostas unidas numa só, com o rótulo da mais larga (a etapa
    que engoliu a anterior: o pseudônimo ligado ao ano vira [número], e não [CPF])."""
    unidas: list[Faixa] = []
    larguras: list[int] = []
    for inicio, fim, rotulo in sorted(faixas):
        if inicio >= fim:
            continue
        if unidas and inicio < unidas[-1][1]:
            anterior = unidas[-1]
            melhor = rotulo if fim - inicio > larguras[-1] else anterior[2]
            larguras[-1] = max(larguras[-1], fim - inicio)
            unidas[-1] = (anterior[0], max(anterior[1], fim), melhor)
            continue
        unidas.append((inicio, fim, rotulo))
        larguras.append(fim - inicio)
    return unidas


def aplicar(texto: str, faixas: list[Faixa]) -> str:
    """Troca cada faixa do texto pelo seu rótulo; as sobrepostas viram uma só."""
    partes, ate = [], 0
    for inicio, fim, rotulo in _unidas(faixas):
        partes += [texto[ate:inicio], rotulo]
        ate = fim
    return "".join(partes) + texto[ate:]


_trocar = aplicar


@dataclass
class Trilha:
    """Um texto mascarado em etapas: cada etapa acha faixas no texto ATUAL (já com os rótulos
    das anteriores), e a trilha as devolve no texto INICIAL (o rótulo herda a origem do trecho
    que trocou: "[CPF] 1987" vira uma faixa do pseudônimo ao ano)."""

    texto: str
    inicio: list[int]
    fim: list[int]
    faixas: list[Faixa] = field(default_factory=list)

    @classmethod
    def de(cls, texto: str) -> Trilha:
        return cls(texto, list(range(len(texto))), list(range(1, len(texto) + 1)))

    def trocar(self, faixas: list[Faixa]) -> None:
        unidas = _unidas(faixas)
        if not unidas:
            return
        texto: list[str] = []
        inicio: list[int] = []
        fim: list[int] = []
        ate = 0
        for i, f, rotulo in unidas:
            texto.append(self.texto[ate:i])
            inicio += self.inicio[ate:i]
            fim += self.fim[ate:i]
            de, ate_original = self.inicio[i], self.fim[f - 1]
            self.faixas.append((de, ate_original, rotulo))
            texto.append(rotulo)
            inicio += [de] * len(rotulo)
            fim += [ate_original] * len(rotulo)
            ate = f
        texto.append(self.texto[ate:])
        inicio += self.inicio[ate:]
        fim += self.fim[ate:]
        self.texto, self.inicio, self.fim = "".join(texto), inicio, fim


# ---------------------------------------------------------------- o pseudônimo
# O pseudônimo é "<cpf:...>", com qualquer miolo até o ">", ou "cpf:" e 4+ hexadecimais. Cada
# parte (cada letra do prefixo, os dois-pontos, cada hexadecimal) se liga à seguinte por nada ou
# por até 3 separadores (o que não é a-z, 0-9 nem vírgula), como os algarismos de um número; no
# fim, nem letra nem algarismo colado, salvo com 8 hexadecimais seguidos ("CPF: de acordo" não
# é). A marca escrita como texto ("<i>", o comentário, a entidade, o "%XX") é tentada dos dois
# jeitos, saltada e lida: ela pode estar no meio do pseudônimo ou ter uma parte dele dentro. É a
# mesma busca do web (pseudonimo.ts, PR #216), passo a passo, com cada ponto visitado uma vez por
# passo e por número de separadores: custo linear no tamanho do texto.
_MARCA_AQUI = re.compile(r"<(?!cpf:)[^\s<>][^<>]*>", re.IGNORECASE)
_ENTIDADE_AQUI = re.compile(r"&#?[0-9a-z]{1,32};", re.IGNORECASE)
_BYTE_AQUI = re.compile(r"%[0-9a-f]{2}", re.IGNORECASE)
_MARCAS_AQUI = {"<": _MARCA_AQUI, "&": _ENTIDADE_AQUI, "%": _BYTE_AQUI}
_INICIO_DE_MARCA = re.compile(r"[<&%]")
# Onde a busca pode começar: o "<" ou o "c" seguido, depois de até 3 separadores, da parte
# seguinte ou do começo de uma marca (o que não for isso morre no primeiro passo). Condição
# necessária, então o corte é exato.
_COMECO = re.compile(r"[<cC](?=[^0-9A-Za-z,]{0,3}[cCpP<&%\\])")
# Os passos: depois do "<", o prefixo e o miolo até o ">"; depois do "c" solto, o resto do prefixo,
# quatro hexadecimais e, no último passo, quantos mais houver. None é o miolo do "<cpf:...>".
_PASSOS: tuple[frozenset[str] | None, ...] = (
    frozenset("cC"), frozenset("pP"), frozenset("fF"), frozenset(":"), None,
    frozenset("pP"), frozenset("fF"), frozenset(":"), *([_HEXADECIMAL] * 5),
)  # fmt: skip
_DENTRO = 4
_DEPOIS_DO_C = 5
_QUARTO_HEXADECIMAL = len(_PASSOS) - 2
_DO_QUINTO_EM_DIANTE = len(_PASSOS) - 1


def _alfanumerico_ascii(c: str) -> bool:
    return c.isascii() and c.isalnum()


def _marcas(lido: str) -> dict[int, list[int]]:
    """Onde começa cada marca escrita como texto e onde ela pode terminar (o "<!--" tem dois fins:
    o do comentário e o da marca comum), com a barra invertida de escape logo antes."""
    marcas: dict[int, list[int]] = {}
    fecho = lido.find("-->")
    for achada in _INICIO_DE_MARCA.finditer(lido):
        i = achada.start()
        forma = _MARCAS_AQUI[lido[i]]
        fins: list[int] = []
        if fecho >= 0 and lido.startswith("<!--", i):
            if fecho < i + 4:
                fecho = lido.find("-->", i + 4)
            if fecho >= 0:
                fins.append(fecho + 3)
        if m := forma.match(lido, i):
            fins.append(m.end())
        if not fins:
            continue
        marcas[i] = fins
        if i > 0 and lido[i - 1] == "\\":
            marcas[i - 1] = fins
    return marcas


def _termina_em(lido: str, posicao: int) -> bool:
    """O miolo pode terminar aqui: sem letra nem algarismo colado, ou com 8 hexadecimais
    seguidos logo antes."""
    if posicao >= len(lido) or not _alfanumerico_ascii(lido[posicao]):
        return True
    return posicao >= 8 and all(c in _HEXADECIMAL for c in lido[posicao - 8 : posicao])


def _pseudonimos(lido: str) -> list[tuple[int, int]]:
    """[início, fim) de cada pseudônimo no texto lido. Os trechos podem se cruzar."""
    achados: list[tuple[int, int]] = []
    if ":" not in lido:
        return achados  # os dois-pontos são uma das partes
    marcas = _marcas(lido)
    n, total = len(lido), len(_PASSOS)
    vistos = bytearray(n * total)  # por ponto e passo, os números de separadores já vistos
    fecho = -1  # onde fechou o último "<cpf:...>": o miolo dele não vai além
    for comeco in _COMECO.finditer(lido):
        de = comeco.start()
        delimitado = lido[de] == "<"
        # Corte exato: sem o alvo do primeiro passo nem marca nas 4 posições seguintes (3
        # separadores e a parte), nenhum caminho sai daqui.
        alvo = "cC" if delimitado else "pP"
        proximas = range(de + 1, min(de + 2 + _MAX_SEPARADORES, n))
        if not any(lido[k] in alvo or k in marcas for k in proximas):
            continue
        ate = 0
        por_ver = [(de + 1, 0 if delimitado else _DEPOIS_DO_C, 0)]
        while por_ver:
            i, passo, separadores = por_ver.pop()
            if i >= n:
                continue
            estado, bit = i * total + passo, 1 << separadores
            if vistos[estado] & bit:
                continue
            vistos[estado] |= bit
            por_ver += [(fim, passo, separadores) for fim in marcas.get(i, ())]
            c, depois = lido[i], i + 1
            esperado = _PASSOS[passo]
            if (c not in "<>") if esperado is None else (c in esperado):
                if passo >= _QUARTO_HEXADECIMAL and _termina_em(lido, depois):
                    ate = max(ate, depois)
                seguinte = _DENTRO if passo == _DENTRO else min(passo + 1, _DO_QUINTO_EM_DIANTE)
                por_ver.append((depois, seguinte, 0))
            elif passo == _DENTRO and c == ">":
                ate, fecho = max(ate, depois), i
            if passo == _DENTRO or (passo == _DO_QUINTO_EM_DIANTE and i == fecho):
                continue
            if separadores < _MAX_SEPARADORES and c != "," and not _alfanumerico_ascii(c):
                por_ver.append((depois, passo, separadores + 1))
        if ate > 0:
            achados.append((de, ate))
    return achados


def _pode_ter_pseudonimo(texto: str) -> bool:
    """Atalho EXATO: a leitura (`_ler`, caractere a caractere) tem os dois-pontos e as letras c, p
    e f, sem as quais nenhuma forma do pseudônimo existe."""
    lidos = {x for c in set(texto) for x in _caractere(c)}
    return ":" in lidos and all(lidos & set(par) for par in ("cC", "pP", "fF"))


def trechos_pseudonimo(texto: str) -> list[Faixa]:
    """O pseudônimo no texto lido (NFKC, sem invisíveis), como está e sem a formatação do markdown
    no meio (campo de texto plano): [CPF]."""
    if not _pode_ter_pseudonimo(texto):
        return []
    p = _ler(texto)
    lido = "".join(p.chars)
    if ":" not in lido:
        return []
    faixas = [(p.origem[a][0], p.origem[b - 1][1], CPF) for a, b in _pseudonimos(lido)]
    if any(c in _FORMATACAO for c in lido):
        limpo = [k for k, c in enumerate(lido) if c not in _FORMATACAO]
        sem_formatacao = "".join(lido[k] for k in limpo)
        faixas += [
            (p.origem[limpo[a]][0], p.origem[limpo[b - 1]][1], CPF)
            for a, b in _pseudonimos(sem_formatacao)
        ]
    return faixas


def trechos_numeros(texto: str) -> list[Faixa]:
    """Toda sequência máxima de 11+ algarismos, ou de algarismo ligado a rótulo. O trecho vai da
    primeira à última parte (a marca antes da primeira fica)."""
    compativel = unicodedata.normalize("NFKC", texto)
    if sum(c.isdigit() for c in compativel) < 11 and "[" not in compativel:
        return []  # atalho exato: sem 11 algarismos nem rótulo possível, nada a trocar
    p = _ler(texto)
    lido = "".join(p.chars)
    return [
        (p.origem[a][0], p.origem[b - 1][1], rotulo)
        for a, b, todos, fora, tem_rotulo in _sequencias(lido)
        if (rotulo := _rotulo(todos, fora, tem_rotulo)) is not None
    ]


def mascarar_pseudonimo(texto: str) -> str:
    """O pseudônimo vira [CPF]. Vem antes dos números: o pseudônimo trocado vale por rótulo
    ("[CPF] 1987" vira [número])."""
    return aplicar(texto, trechos_pseudonimo(texto))


def mascarar_numeros(texto: str) -> str:
    return aplicar(texto, trechos_numeros(texto))


def faixas_numeros(texto: str) -> list[Faixa]:
    """As faixas do pseudônimo e depois dos números, no texto dado."""
    trilha = Trilha.de(texto)
    trilha.trocar(trechos_pseudonimo(trilha.texto))
    trilha.trocar(trechos_numeros(trilha.texto))
    return trilha.faixas


# ---------------------------------------------------------------- as leituras do texto

Origem = list[tuple[int, int]]
Leitura = tuple[str, Origem]  # o texto lido e, para cada caractere, a faixa de origem
# A referência de caractere como o `html.unescape` a lê (com ou sem ";"; nome sem ";" pelo
# prefixo mais longo): a mesma expressão da biblioteca padrão.
_REFERENCIA = re.compile(r"&(#[0-9]+;?|#[xX][0-9a-fA-F]+;?|[^\t\n\f <&#;]{1,32};?)")
_PERCENT = re.compile(r"(?:%[0-9a-fA-F]{2})+")
# Acima disto, as leituras não estabilizaram: o trecho sai oculto (rodada dirigida do #210). O
# conteúdo real pede poucas (no máximo 8 nas fixtures comuns); o teto corta o custo do texto
# patológico (o ponto codificado em milhares de camadas).
LIMITE_DE_LEITURAS = 64
LIMITE_DE_VOLTAS = 8
OMITIDO = "[omitido]"


class SemConvergencia(Exception):  # noqa: N818 (o nome diz o que aconteceu)
    """As leituras ou a máscara não estabilizaram dentro do limite: o trecho sai oculto."""


def _invisivel(c: str) -> bool:
    return c not in "\n\t" and (c in _INVISIVEIS or unicodedata.category(c) in ("Cc", "Cf"))


def _sem_caractere(c: str) -> bool:
    """O sinal que a tela mostra onde não há caractere: o de substituição (o markdown o põe no
    lugar do controle escrito em código, "c&#1;pf:"), o uso privado, o código sem uso e a metade
    de um par."""
    return c == "\ufffd" or unicodedata.category(c) in ("Cs", "Co", "Cn")


def _sem_vazios(leitura: Leitura) -> Leitura:
    """Sem os sinais que estão no lugar do que não é caractere: lidos também como nada."""
    texto, origem = leitura
    if texto.isascii() or not any(_sem_caractere(c) for c in set(texto)):
        return leitura
    pares = [(c, o) for c, o in zip(texto, origem, strict=True) if not _sem_caractere(c)]
    return "".join(c for c, _ in pares), [o for _, o in pares]


def _sem_invisiveis(leitura: Leitura) -> Leitura:
    """Sem invisíveis nem caracteres de controle (o nome partido por um U+200B volta a ser o
    nome)."""
    texto, origem = leitura
    if not any(_invisivel(c) for c in set(texto)):
        return leitura
    pares = [(c, o) for c, o in zip(texto, origem, strict=True) if not _invisivel(c)]
    return "".join(c for c, _ in pares), [o for _, o in pares]


def _por_cento(leitura: Leitura) -> Leitura:
    """Uma camada de percent-encoding, como o `urllib.parse.unquote`: as sequências de %XX são
    octetos lidos em UTF-8 (o inválido vira U+FFFD), e cada caractere lido fica com a faixa
    dos seus octetos ("%C2%A0" é um NBSP, "%E2%80%8B" um espaço de largura zero)."""
    texto, origem = leitura
    if "%" not in texto:
        return leitura
    saida: list[str] = []
    mapa: Origem = []
    ate = 0
    for m in _PERCENT.finditer(texto):
        saida += texto[ate : m.start()]
        mapa += origem[ate : m.start()]
        octetos = bytes.fromhex(m.group(0).replace("%", ""))
        faixas = [
            (origem[m.start() + 3 * k][0], origem[m.start() + 3 * k + 2][1])
            for k in range(len(octetos))
        ]
        leitor = codecs.getincrementaldecoder("utf-8")("replace")
        desde = 0
        for k in range(len(octetos)):
            lido = leitor.decode(octetos[k : k + 1])
            if lido:
                faixa = (faixas[desde][0], faixas[k][1])
                saida += lido
                mapa += [faixa] * len(lido)
                desde = k + 1
        if resto := leitor.decode(b"", final=True):
            faixa = (faixas[min(desde, len(faixas) - 1)][0], faixas[-1][1])
            saida += resto
            mapa += [faixa] * len(resto)
        ate = m.end()
    saida += texto[ate:]
    mapa += origem[ate:]
    return "".join(saida), mapa


def _entidades(leitura: Leitura) -> Leitura:
    """Uma camada de referências de caractere, como o `html.unescape`: cada caractere lido fica
    com a faixa da referência inteira."""
    texto, origem = leitura
    if "&" not in texto:
        return leitura
    saida: list[str] = []
    mapa: Origem = []
    ate = 0
    for m in _REFERENCIA.finditer(texto):
        lido = html.unescape(m.group(0))
        if lido == m.group(0):
            continue
        saida += texto[ate : m.start()]
        mapa += origem[ate : m.start()]
        faixa = (origem[m.start()][0], origem[m.end() - 1][1])
        saida += lido
        mapa += [faixa] * len(lido)
        ate = m.end()
    saida += texto[ate:]
    mapa += origem[ate:]
    return "".join(saida), mapa


@lru_cache(maxsize=1 << 14)
def _nfkc(c: str) -> str:
    return unicodedata.normalize("NFKC", c)


def _normalizado(leitura: Leitura) -> Leitura:
    """A normalização de compatibilidade (NFKC) de cada caractere, com a origem dele: o percentual e
    os algarismos de largura inteira viram ASCII e podem formar um percent-encoding novo."""
    texto, origem = leitura
    if texto.isascii() or all(_nfkc(c) == c for c in set(texto)):
        return leitura
    saida: list[str] = []
    mapa: Origem = []
    for c, o in zip(texto, origem, strict=True):
        lido = _nfkc(c)
        saida += lido
        mapa += [o] * len(lido)
    return "".join(saida), mapa


def leituras(texto: str) -> list[Leitura]:
    """Todas as leituras do texto: o fecho de percent-decoding, entidades, remoção de
    invisíveis, remoção do que não é caractere e normalização, em qualquer ordem, até não haver
    leitura nova (as quatro primeiras encurtam o texto e a normalização é idempotente, então o
    fecho acaba). Acima de
    `LIMITE_DE_LEITURAS`, `SemConvergencia`."""
    inicial: Leitura = (texto, [(i, i + 1) for i in range(len(texto))])
    vistas: dict[str, Leitura] = {texto: inicial}
    fila = [inicial]
    while fila:
        atual = fila.pop()
        for operacao in (_por_cento, _entidades, _sem_invisiveis, _sem_vazios, _normalizado):
            nova = operacao(atual)
            if nova[0] in vistas:
                continue
            if len(vistas) >= LIMITE_DE_LEITURAS:
                raise SemConvergencia
            vistas[nova[0]] = nova
            fila.append(nova)
    return list(vistas.values())


def faixas_em_todas_as_leituras(texto: str, faixas: Callable[[str], list[Faixa]]) -> list[Faixa]:
    """As faixas proibidas achadas em CADA leitura do texto (a original, as intermediárias e a
    final), levadas aos deslocamentos do texto dado: a máscara cobre a UNIÃO (o "%" literal
    antes do DV, o separador em UTF-8 codificado, o ponto em quatro camadas). Pode levantar
    `SemConvergencia`."""
    # Da leitura menos aberta para a mais aberta (a mais curta): na mesma faixa do original,
    # fica o rótulo da leitura mais aberta ("529&#57;82&#50;4725" dá [CPF], e não [número]).
    por_faixa: dict[tuple[int, int], str] = {}
    for lido, origem in sorted(leituras(texto), key=lambda leitura: -len(leitura[0])):
        for inicio, fim, rotulo in faixas(lido):
            if inicio < fim:
                por_faixa[(origem[inicio][0], origem[fim - 1][1])] = rotulo
    return [(inicio, fim, rotulo) for (inicio, fim), rotulo in por_faixa.items()]


def mascarar_ate_estabilizar(texto: str, faixas: Callable[[str], list[Faixa]]) -> str:
    """A máscara pela união das faixas de todas as leituras, repetida até a saída não mudar (o
    rótulo novo pode se ligar a algarismo ao lado). Sem estabilizar dentro dos limites, o texto
    sai inteiro como [omitido]."""
    try:
        for _ in range(LIMITE_DE_VOLTAS):
            anterior, texto = texto, aplicar(texto, faixas_em_todas_as_leituras(texto, faixas))
            if texto == anterior:
                return texto
    except SemConvergencia:
        pass
    return OMITIDO


def blindar_simples(texto: str) -> str:
    """Ref e label: só o pseudônimo e os números, em todas as leituras, até ficar estável."""
    return mascarar_ate_estabilizar(texto, faixas_numeros)


def tem_numero_proibido(texto: str) -> bool:
    try:
        return bool(faixas_em_todas_as_leituras(texto, faixas_numeros))
    except SemConvergencia:
        return True


# URL delimitada no texto ORIGINAL, antes de qualquer decodificação: o esquema (também
# codificado, "https%3A%2F%2F") ou "www.", até o espaço real, "<", ">" ou o fim. No bloco gerado
# de novo, o trecho original inteiro vira [link] (nada de "%20" decodificado abrindo a URL).
_URL = re.compile(r"(?i)(?:\b[a-z][a-z0-9+.\-]{1,20}(?::|%3a)(?://|%2f%2f)|\bwww\.)[^\s<>]*")
LINK = "[link]"


def trechos_url(texto: str) -> list[Faixa]:
    return [(m.start(), m.end(), LINK) for m in _URL.finditer(texto)]


# ---------------------------------------------------------------- markdown por bloco

# maxNesting acima do padrão (20): além do limite, o parser DESCARTA o conteúdo sem aviso; a
# vista do texto-fonte cobre o resto (a linha sem bloco também é conferida).
_MD = MarkdownIt("commonmark", {"html": False, "maxNesting": 200}).enable(
    ["table", "strikethrough"]
)
_ESPACOS = re.compile(r"[ \t]+")
# O que o markdown leria como sintaxe no texto plano escapado.
_SINTAXE = frozenset("\\`*_[]<>|~&")
_INICIO_DE_LINHA = re.compile(r"^([ \t]*)(#{1,6}(?=\s|$)|[-+*=](?=\s|$)|\d{1,9}(?=[.)]))")
_MARCADOR = re.compile(
    r"\[(?:nome|CPF|CNPJ|número|telefone|e-mail|link|omitido|pessoa-\d+)\]", re.IGNORECASE
)
_CONTAINER = re.compile(r"^((?:[ \t]*>)*[ \t]*)")


def _container(linha: str) -> str:
    """O começo da linha que é de container: ">" de citação e recuo."""
    m = _CONTAINER.match(linha)
    return m.group(1) if m else ""


_MARCADORES = re.compile(r"^((?:[ \t]*>)*[ \t]*)((?:(?:[-+*]|\d{1,9}[.)])[ \t]+)*)(#{1,6}[ \t]+)?")
_MARCADOR_NUMERADO = re.compile(r"^((?:[ \t]*>)*[ \t]*)(\d{1,9}[.)])")
# Item de lista de tarefas (GFM): a caixa no começo do item não é texto.
_TAREFA = re.compile(r"^\[[ xX]\][ \t]+")


def escapar(texto: str) -> str:
    """O texto plano já mascarado, escapado para o markdown mostrar exatamente ele.

    Primeiro o escape mínimo: a pontuação que abre sintaxe, fora dos marcadores ([nome],
    [CPF]...), que saem sem escape, e o "(" ou "[" logo depois de um marcador, que abriria um
    link. O resultado é CONFERIDO: relido pelo mesmo parser, o texto visível tem de ser igual
    ao plano; se não for, toda pontuação ASCII é escapada, inclusive a dos marcadores."""
    candidato = _escape_minimo(texto)
    if _visivel_do_markdown(candidato) == texto:
        return candidato
    return "".join("\\" + c if c.isascii() and not c.isalnum() and not c.isspace() else c
                   for c in texto)  # fmt: skip


def _escape_minimo(texto: str) -> str:
    marcadores = [(m.start(), m.end()) for m in _MARCADOR.finditer(texto)]
    saida: list[str] = []
    i = 0
    for inicio, fim in [*marcadores, (len(texto), len(texto))]:
        saida += ["\\" + c if c in _SINTAXE else c for c in texto[i:inicio]]
        saida.append(texto[inicio:fim])
        if fim < len(texto) and texto[fim] in "([":
            saida.append("\\")
        i = fim
    linha = "".join(saida)
    if m := _INICIO_DE_LINHA.match(linha):
        recuo, marca = m.group(1), m.group(2)
        if marca[0].isdigit():  # "7." no começo viraria lista numerada
            posicao = len(recuo) + len(marca)
            return linha[:posicao] + "\\" + linha[posicao:]
        return recuo + "\\" + linha[len(recuo) :]
    return linha


def _visivel_do_markdown(texto: str) -> str:
    """O texto visível de um markdown curto (o que `escapar` confere)."""
    partes = [_visivel(t)[0] for t in _MD.parse(texto) if t.type == "inline"]
    return " ".join(partes)


@dataclass
class _Bloco:
    tipo: str  # paragrafo, titulo, celula, codigo
    linhas: tuple[int, int]
    visivel: str  # a vista (a), sem o número do item
    fonte: str  # a vista (b): o texto-fonte do bloco (as linhas, ou a célula)
    atributos: list[str]
    renderizado: str = ""  # "529. " que o navegador escreve antes do primeiro bloco do item
    escrito: str = ""  # "1. " escrito no fonte para o mesmo item
    listas: tuple[int, ...] = ()  # as listas numeradas (índice do token) que deram o número
    tabela: int | None = None  # a tabela da célula (índice do token table_open)
    setext: bool = False  # título sublinhado ("===" ou "---" na linha de baixo)


def _visivel(inline: Token) -> tuple[str, list[str]]:
    texto: list[str] = []
    atributos: list[str] = []
    for filho in inline.children or []:
        if filho.type in ("text", "code_inline"):
            texto.append(filho.content)
        elif filho.type in ("softbreak", "hardbreak"):
            texto.append(" ")
        elif filho.type == "image":
            texto.append(filho.content)  # o alt
            atributos += [str(v) for k, v in (filho.attrs or {}).items() if k in ("src", "title")]
        elif filho.type == "link_open":
            atributos += [str(v) for k, v in (filho.attrs or {}).items() if k in ("href", "title")]
    return "".join(texto), atributos


def _celulas_cruas(linha: str) -> list[str]:
    """As células da linha da tabela como estão no fonte (a barra escapada não separa)."""
    corpo = linha[len(_container(linha)) :].strip()
    corpo = corpo.removeprefix("|")
    if corpo.endswith("|") and not corpo.endswith("\\|"):
        corpo = corpo[:-1]
    return [c.strip() for c in re.split(r"(?<!\\)\|", corpo)]


def _blocos(tokens: list[Token], linhas: list[str]) -> Iterator[_Bloco]:
    # Pilha dos itens abertos: (número renderizado, número escrito, lista), até serem usados.
    numero: list[tuple[str, str, int | None]] = []
    # Pilha das listas abertas: [índice do token, próximo número] (None na lista de marcador).
    listas: list[list[int] | None] = []
    linha_da_celula: dict[int, int] = {}
    tabela: int | None = None

    def usar_numero() -> tuple[str, str, tuple[int, ...]]:
        """Os números dos itens ainda não usados (o primeiro bloco do item os leva)."""
        renderizado = "".join(r for r, _, _ in numero)
        escrito = "".join(e for _, e, _ in numero)
        de_quem = tuple(lista for r, _, lista in numero if r and lista is not None)
        numero[:] = [("", "", lista) for _, _, lista in numero]
        return renderizado, escrito, de_quem

    def fonte(mapa: list[int] | None) -> str:
        return "".join(linhas[mapa[0] : mapa[1]]) if mapa else ""

    for k, token in enumerate(tokens):
        if token.type == "ordered_list_open":
            inicio = token.attrs.get("start", 1) if token.attrs else 1
            listas.append([k, int(inicio)])
        elif token.type == "bullet_list_open":
            listas.append(None)
        elif token.type in ("ordered_list_close", "bullet_list_close"):
            listas.pop()
        elif token.type == "list_item_open":
            lista = listas[-1] if listas else None
            if lista is not None:  # o navegador numera pelo início da lista e pela posição
                escrito = f"{token.info}{token.markup} " if token.info else ""
                numero.append((f"{lista[1]}. ", escrito, lista[0]))
                lista[1] += 1
            else:
                numero.append(("", "", None))
        elif token.type == "list_item_close":
            numero.pop()
        elif token.type == "table_open":
            tabela = k
        elif token.type == "table_close":
            tabela = None
        elif token.type == "tr_open":
            linha_da_celula.clear()
        elif token.type == "inline" and token.map is not None and k > 0:
            aberto = tokens[k - 1]
            visivel, atributos = _visivel(token)
            if aberto.type in ("paragraph_open", "heading_open"):
                renderizado, escrito, de_quem = usar_numero()
                if aberto.type == "paragraph_open" and tokens[k - 2].type == "list_item_open":
                    visivel = _TAREFA.sub("", visivel)
                mapa = aberto.map or token.map
                yield _Bloco(
                    "paragrafo" if aberto.type == "paragraph_open" else "titulo",
                    (mapa[0], mapa[1]), visivel, fonte(mapa), atributos,
                    renderizado=renderizado, escrito=escrito, listas=de_quem,
                    setext=aberto.type == "heading_open" and aberto.markup in ("=", "-"),
                )  # fmt: skip
            elif aberto.type in ("th_open", "td_open"):
                linha = token.map[0]
                posicao = linha_da_celula.get(linha, 0)
                linha_da_celula[linha] = posicao + 1
                cruas = _celulas_cruas(linhas[linha])
                crua = cruas[posicao] if posicao < len(cruas) else token.content
                yield _Bloco(
                    "celula", (linha, linha + 1), visivel, crua, atributos, tabela=tabela
                )  # fmt: skip
        elif token.type in ("fence", "code_block") and token.map is not None:
            renderizado, escrito, de_quem = usar_numero()
            atributos = [token.info] if token.info else []
            yield _Bloco(
                "codigo", (token.map[0], token.map[1]), token.content, fonte(token.map),
                atributos, renderizado=renderizado, escrito=escrito, listas=de_quem,
            )  # fmt: skip


def _sem_numeracao(linhas: list[str], tokens: list[Token], lista: int) -> None:
    """A lista numerada perde a numeração (o número de um item completava um número longo):
    cada item dela passa a ser marcado por hífen, com a mesma largura, até 4 espaços."""
    nivel = tokens[lista].level + 1
    for token in tokens[lista + 1 :]:
        if token.type == "ordered_list_close" and token.level == nivel - 1:
            break
        if token.type == "list_item_open" and token.level == nivel and token.map:
            j = token.map[0]
            if m := _MARCADOR_NUMERADO.match(linhas[j]):
                largura = min(len(m.group(2)) - 1, 3)
                linhas[j] = m.group(1) + "-" + " " * largura + linhas[j][m.end() :]


_NOME = "[nome]"
# O que já chegou trocado antes do markdown ser lido (o pseudônimo literal "<cpf:...>" vira
# [CPF]; o id de pessoa vira apelido) ou é rótulo: o bloco que tem isso não é "só nome".
_TROCADO = re.compile(r"\[(?:CPF|CNPJ|número|numero|pessoa-\d+)\]", re.IGNORECASE)


def _tem_url_ou_troca(texto: str) -> bool:
    """Alguma leitura do texto tem URL, rótulo ou apelido (sem estabilizar, tem)."""
    try:
        todas = leituras(texto)
    except SemConvergencia:
        return True
    return any(_URL.search(lido) or _TROCADO.search(lido) for lido, _ in todas)


def _prefixo_da_linha(linha: str, bloco: _Bloco) -> str:
    """O começo estrutural da linha do bloco: ">" de citação, recuo, marcadores de lista (com o
    número escrito) e, no título, as cerquilhas."""
    m = _MARCADORES.match(linha)
    if m is None:
        return ""
    cerquilhas = (m.group(3) or "") if bloco.tipo == "titulo" and not bloco.setext else ""
    return m.group(1) + m.group(2) + cerquilhas


def _linhas(texto: str) -> list[str]:
    """As linhas como o parser as vê: só o "\\n" quebra (o U+2028 não), com o fim mantido."""
    partes = texto.split("\n")
    linhas = [parte + "\n" for parte in partes[:-1]]
    if partes[-1]:
        linhas.append(partes[-1])
    return linhas


def _em_branco(linha: str) -> bool:
    """A linha só tem o container (">", recuo) ou nada."""
    return not linha[len(_container(linha)) :].strip()


def _plano(texto: str, faixas: Callable[[str], list[Faixa]]) -> str:
    """O texto plano do bloco gerado de novo: a URL delimitada no original vira [link] inteira, e
    as faixas proibidas de todas as leituras saem, tudo pela união; um espaço só. Sem
    estabilizar dentro dos limites, o bloco sai inteiro como [omitido]."""
    # A URL e as faixas das leituras sobre o MESMO texto, aplicadas juntas: o número que
    # começa dentro da URL e continua depois do espaço sai inteiro (a URL não o parte).
    plano = texto
    try:
        for _ in range(LIMITE_DE_VOLTAS):  # o rótulo novo pode se ligar a algarismo ao lado
            anterior = plano
            achadas = trechos_url(plano) + faixas_em_todas_as_leituras(plano, faixas)
            plano = _ESPACOS.sub(" ", aplicar(plano, achadas).replace("\n", " ")).strip()
            if plano == anterior:
                return plano
    except SemConvergencia:
        pass
    return OMITIDO


# O que está escrito num item da lista e o que a pessoa lê nele -> o item que sai no lugar, já
# conferido por quem chama. None: vale a máscara.
Conferencia = Callable[[str, str], str | None]
# A linha em que o item começava -> a linha em que ele começa agora e o que está escrito nele.
_Itens = dict[int, tuple[int, str]]


def por_bloco(texto: str, faixas: Callable[[str], list[Faixa]]) -> str:
    """O markdown com cada bloco proibido GERADO DE NOVO como parágrafo de texto plano
    mascarado e escapado. `faixas` acha as faixas proibidas de um texto plano (número,
    pseudônimo, contato, nome). Repete a passada até a saída ficar estável: partir uma lista
    muda o número que o navegador escreve nos itens seguintes, e a passada seguinte o confere."""
    return com_itens_conferidos(texto, faixas, {})[0]


def com_itens_conferidos(
    texto: str, faixas: Callable[[str], list[Faixa]], conferencias: Mapping[int, Conferencia]
) -> tuple[str, _Itens]:
    """`por_bloco`, em que quem chama responde por alguns itens da lista (a citação literal de fonte
    pública, #267), cada um pela linha em que começa. Devolve também onde eles ficaram; o que não
    está ali saiu mascarado.

    A linha é seguida de uma passada para a outra, porque a máscara junta e separa linhas. A ordem
    dos blocos não serviria: uma afirmação com linha em branco no meio dá dois."""
    texto = texto.replace("\r\n", "\n").replace("\r", "\n")  # como o parser normaliza
    origem = {linha: linha for linha in conferencias}  # a linha de agora -> a de quem chama
    for _ in range(LIMITE_DE_VOLTAS):
        saida, itens = _uma_passada(texto, faixas, conferencias)
        origem = {agora: origem[antes] for antes, (agora, _) in itens.items()}
        if saida == texto:
            return texto, {origem[agora]: (agora, escrito) for agora, escrito in itens.values()}
        conferencias = {agora: _so_se_for(escrito) for agora, escrito in itens.values()}
        texto = saida
    return OMITIDO, {}  # sem estabilizar, a resposta inteira sai oculta


def _so_se_for(item: str) -> Conferencia:
    """Depois da primeira passada, o item tem de estar como ela o deixou."""
    return lambda escrito, _: item if escrito == item else None


def _uma_passada(
    texto: str, faixas: Callable[[str], list[Faixa]], conferencias: Mapping[int, Conferencia]
) -> tuple[str, _Itens]:
    tokens = _MD.parse(texto)
    linhas = _linhas(texto)

    def proibido(trecho: str) -> bool:  # em todas as leituras; sem estabilizar, é proibido
        return rotulos(trecho) != set()

    def rotulos(trecho: str) -> set[str] | None:
        """Os rótulos achados em todas as leituras (None: não estabilizou)."""
        try:
            return {rotulo for _, _, rotulo in faixas_em_todas_as_leituras(trecho, faixas)}
        except SemConvergencia:
            return None

    def plano(trecho: str) -> str:
        return _plano(trecho, faixas)

    blocos = list(_blocos(tokens, linhas))
    marcados: list[tuple[_Bloco, str]] = []  # (bloco, texto plano gerado de novo)
    com_estrutura: list[tuple[_Bloco, str]] = []  # (bloco só com nome, o texto plano dele)
    conferidos: list[tuple[_Bloco, str]] = []  # (bloco, o que quem chama já conferiu)
    tabelas_marcadas: set[int] = set()
    listas_sem_numero: set[int] = set()
    celulas_da_linha: dict[int, list[_Bloco]] = {}
    celulas_trocadas: dict[int, dict[int, str]] = {}  # linha da tabela -> posição -> texto
    for bloco in blocos:
        if bloco.tipo == "celula":
            celulas_da_linha.setdefault(bloco.linhas[0], []).append(bloco)
        confere = conferencias.get(bloco.linhas[0])
        pronto = confere and confere(bloco.fonte.removesuffix("\n"), bloco.visivel)
        if pronto is not None:
            conferidos.append((bloco, pronto))
            continue
        vistas = [bloco.renderizado + bloco.visivel, bloco.fonte, *bloco.atributos]
        achados = [rotulos(v) for v in vistas]  # as vistas (a) e (b) e os atributos
        if all(a is not None and not a for a in achados):
            continue
        so_nome = (
            all(a is not None for a in achados)
            and set().union(*(a for a in achados if a is not None)) == {_NOME}
            and not any(_tem_url_ou_troca(v) for v in vistas)
        )
        if so_nome and bloco.tipo in ("paragrafo", "titulo", "celula"):
            # EXCLUSIVAMENTE nome (decisão do Maestro no #210): a estrutura do bloco fica
            # (marcador de lista, número, título, tabela com a célula trocada no lugar), e o
            # texto dele vira plano mascarado, sem formatação nem link. Nome junto com número,
            # pseudônimo (inclusive o literal, já trocado), URL ou contato: sem sintaxe.
            if bloco.tipo == "celula":
                linha = bloco.linhas[0]
                posicao = len(celulas_da_linha[linha]) - 1
                texto = escapar(plano(bloco.visivel)).replace("|", "\\|")
                celulas_trocadas.setdefault(linha, {})[posicao] = texto
            else:
                com_estrutura.append((bloco, plano(bloco.visivel)))
            continue
        if bloco.tipo == "celula" and bloco.tabela is not None:
            tabelas_marcadas.add(bloco.tabela)
            continue
        gerado = plano(bloco.visivel)
        numeros = [p for p in dict.fromkeys((bloco.renderizado, bloco.escrito)) if p]
        if numeros:
            # O número do item (o renderizado e o escrito) entra no texto como algarismo. Se
            # algum completa o número longo, sai junto e a lista perde a numeração.
            juntos = [
                n for n in numeros
                if plano(n + bloco.visivel) != _ESPACOS.sub(" ", n + gerado).strip()
            ]  # fmt: skip
            if juntos:
                gerado = plano(juntos[0] + bloco.visivel)
                listas_sem_numero |= set(bloco.listas)
            else:
                gerado = plano(bloco.renderizado + gerado)
        marcados.append((bloco, gerado))

    # A célula excedente de uma tabela legada: o parser a descarta, mas ela fica no JSON. A
    # linha é refeita sem ela (e com as células trocadas no lugar).
    linhas_refeitas: dict[int, int] = {}  # linha da tabela -> quantas células ficam
    for indice, celulas in celulas_da_linha.items():
        cruas = _celulas_cruas(linhas[indice])
        if len(cruas) > len(celulas) or indice in celulas_trocadas:
            linhas_refeitas[indice] = len(celulas)

    base = list(linhas)
    for lista in listas_sem_numero:
        _sem_numeracao(base, tokens, lista)
    novas: dict[int, str | None] = {}  # índice da linha -> conteúdo novo (None apaga)

    def gerar(inicio: int, fim: int, planos: list[str]) -> None:
        """As linhas [inicio, fim) viram parágrafos de texto plano, entre linhas em branco do
        mesmo container (nada se junta ao que vem antes ou depois)."""
        container = _container(base[inicio])
        vazia = container.rstrip() + "\n"
        corpo = vazia.join(container + escapar(p) + "\n" for p in planos)
        antes = vazia if inicio > 0 and not _em_branco(base[inicio - 1]) else ""
        depois = vazia if fim < len(base) and not _em_branco(base[fim]) else ""
        novas[inicio] = antes + corpo + depois
        for j in range(inicio + 1, fim):
            novas[j] = None

    for bloco, gerado in marcados:
        gerar(bloco.linhas[0], bloco.linhas[1], [gerado])
    for bloco, gerado in com_estrutura:
        inicio, fim = bloco.linhas
        final = fim - 1 if bloco.setext else fim  # o sublinhado do título fica
        novas[inicio] = _prefixo_da_linha(base[inicio], bloco) + escapar(gerado) + "\n"
        for j in range(inicio + 1, final):
            novas[j] = None
    for bloco, pronto in conferidos:
        novas[bloco.linhas[0]] = pronto + "\n"
        for j in range(bloco.linhas[0] + 1, bloco.linhas[1]):
            novas[j] = None
    for indice_tabela in tabelas_marcadas:
        mapa = tokens[indice_tabela].map
        if mapa is None:
            continue
        celulas = [b for b in blocos if b.tabela == indice_tabela]
        gerar(mapa[0], mapa[1], [plano(b.visivel) for b in celulas])
    for indice, quantas in linhas_refeitas.items():
        if indice not in novas:
            cruas = _celulas_cruas(base[indice])[:quantas]
            for posicao, texto in celulas_trocadas.get(indice, {}).items():
                if posicao < len(cruas):
                    cruas[posicao] = texto
            novas[indice] = _container(base[indice]) + "| " + " | ".join(cruas) + " |\n"

    cobertas = {j for b in blocos for j in range(*b.linhas)}
    cobertas |= {
        j for t in tokens if t.type in ("table_open", "hr") and t.map for j in range(*t.map)
    }
    # Linhas seguidas sem bloco (definição de referência, inclusive em várias linhas; nota de
    # rodapé do GFM; conteúdo que o parser descartou): o grupo inteiro nas duas formas; com
    # algo proibido, o grupo sai inteiro (cada linha vira linha em branco do container).
    grupo: list[int] = []
    for j in [*range(len(base)), len(base)]:
        solta = j < len(base) and j not in novas and j not in cobertas and base[j].strip() != ""
        if solta:
            grupo.append(j)
            continue
        if grupo and proibido("\n".join(base[g].strip() for g in grupo)):
            for g in grupo:
                novas[g] = _container(base[g]).rstrip() + "\n"
        grupo = []
    saida = [novas.get(j, linha) or "" for j, linha in enumerate(base)]
    resultado = "".join(saida)
    itens = {
        bloco.linhas[0]: ("".join(saida[: bloco.linhas[0]]).count("\n"), pronto)
        for bloco, pronto in conferidos
    }
    return resultado if texto.endswith("\n") else resultado.removesuffix("\n"), itens


__all__ = [
    "CNPJ",
    "CPF",
    "LIMITE_DE_LEITURAS",
    "LINK",
    "NUMERO",
    "OMITIDO",
    "Faixa",
    "SemConvergencia",
    "Trilha",
    "aplicar",
    "blindar_simples",
    "com_itens_conferidos",
    "escapar",
    "faixas_em_todas_as_leituras",
    "faixas_numeros",
    "leituras",
    "mascarar_ate_estabilizar",
    "mascarar_numeros",
    "mascarar_pseudonimo",
    "por_bloco",
    "tem_numero_proibido",
    "trechos_numeros",
    "trechos_pseudonimo",
    "trechos_url",
]
