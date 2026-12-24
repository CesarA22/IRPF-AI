"""Número e pseudônimo de CPF no retrato público, por BLOCO visível (#193; ADR 0013).

A máscara olhava o markdown cru. Um CPF com escape (`529\\.982`), com entidade (`&#53;`), partido
por formatação (`**529**.982`), com invisível no meio ou dentro de um endereço de link passava.
Decisão do Maestro (rodada dirigida do #186, igual na API e no web):

- **A unidade é o BLOCO** visível: parágrafo, título, item de lista (o numerado começa pelo
  número do item, "529. ..."), célula de tabela, bloco de código. O texto visível do bloco é
  montado atravessando os nós inline do markdown já interpretado (negrito, itálico, riscado,
  código, link, entidades decodificadas, escapes resolvidos). Os atributos (endereço e título
  de link e de imagem, info do bloco de código) são conferidos também.
- Se o texto visível ou um atributo tiver sequência proibida (número longo, pseudônimo,
  contato, nome ecoado), o conteúdo do bloco INTEIRO vira o texto plano já mascarado. Perde a
  formatação daquele bloco, mas não sobra fragmento. Nenhuma substituição parcial no markdown
  cru: é ela que parte a sequência máxima.
- Campo de texto plano (título, pergunta, texto das citações, ref, label) passa pela mesma
  regra direto no texto, como o web o mostra.

**Números**: a unidade é a sequência MÁXIMA de algarismos em que, entre um algarismo e o
seguinte, há no máximo 3 SEPARADORES: qualquer caractere que não seja letra, algarismo nem
vírgula, com cada sequência de espaços (a quebra de linha inclusive) contando como um. A
vírgula corta, para o valor em reais ficar em claro. A marca de HTML escrita como texto
(`<br>`, `</span>`, `<!-- -->`, `&nbsp;`, também com escape, `\\<br\\>`) é ZONA: dentro dela
nada corta nem conta no limite, mas algarismo é algarismo (ajuste do Vitral, superconjunto da
decisão; o rótulo usa os algarismos de fora da zona quando eles já são 11). O trecho da
primeira à última parte sai com as marcas do meio. 11
algarismos viram `[CPF]`, 14 `[CNPJ]` e 12 ou mais de outro tamanho `[número]`. O dígito verificador não importa: na dúvida, mascara. O rótulo que já chega
trocado (`[CPF]`, `[CNPJ]`, `[número]`, `<cpf:...>`) vale por algarismo: ligado a algarismo, o
trecho inteiro vira `[número]` ("12.[número]", "[CPF] 1987"); sozinho, fica. Antes da busca,
o texto é normalizado (NFKC, algarismo de qualquer escrita como o ASCII, invisíveis fora,
qualquer espaço Unicode como espaço, travessões como hífen); a quebra de linha separa.

Só vale no retrato público: o chat privado mostra o texto como é.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from urllib.parse import unquote, unquote_plus

from markdown_it import MarkdownIt
from markdown_it.token import Token

CPF, CNPJ, NUMERO = "[CPF]", "[CNPJ]", "[número]"
_MAX_SEPARADORES = 3
_INVISIVEIS = frozenset({"\u200b", "\u200c", "\u200d", "\u2060", "\ufeff", "\u00ad"})
_PREENCHIMENTOS = frozenset({"\u3164", "\u115f", "\u1160", "\uffa0", "\u2800"})
_TRACOS = frozenset("\u2010\u2011\u2012\u2013\u2014\u2015\u2212\ufe58\ufe63\uff0d")
# Rótulo que já chega trocado: vale por algarismo (grupo "rotulo" das fixtures).
_ROTULO = re.compile(r"\[(?:CPF|CNPJ|número|numero)\]", re.IGNORECASE)
# Zona: marca de HTML escrita como texto (o algoritmo combinado com o web, #186): comentário
# fechado, "<" seguido de algo que não é espaço até ">", entidade; a barra invertida logo antes
# entra. O pseudônimo ("<cpf:", "&lt;cpf:") não é zona. Dentro da zona nada corta e nada conta
# no limite de separadores, mas algarismo é algarismo.
_ZONA = re.compile(
    r"\\?(?:<!--[\s\S]*?-->|<(?!cpf:)[^\s<>][^<>]*>|&(?!lt;cpf:)#?[0-9a-z]{1,32};)",
    re.IGNORECASE,
)
# Letra que corta (Lu, Ll, Lt, Lo); a letra modificadora (Lm, como U+02BC, U+02CB e U+30FC) é sinal e liga.
_LETRA = frozenset({"Lu", "Ll", "Lt", "Lo"})
_DIGITOS = frozenset("0123456789")
# Pseudônimo: "<cpf:hex>" com qualquer miolo, ou "cpf:" com 4+ hexadecimais (a formatação no
# meio já saiu da leitura).
_PSEUDONIMO = re.compile(r"<\s*cpf\s*:\s*[0-9a-f]*\s*>|cpf\s*:\s*[0-9a-f]{4,}(?![0-9a-f])")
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


def _sequencias(lido: str) -> Iterator[tuple[int, int, int, int, bool]]:
    """(início, fim, algarismos, algarismos fora de zona, tem rótulo) de cada sequência máxima,
    nas posições da leitura."""
    zona = [False] * len(lido)
    for m in _ZONA.finditer(lido):
        zona[m.start() : m.end()] = [True] * (m.end() - m.start())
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


def _trocar(texto: str, trechos: list[tuple[int, int, str]]) -> str:
    """Troca cada trecho [início, fim) do original pelo rótulo; sobrepostos viram um só."""
    unidos: list[tuple[int, int, str]] = []
    for inicio, fim, rotulo in sorted(trechos):
        if unidos and inicio < unidos[-1][1]:
            anterior = unidos[-1]
            unidos[-1] = (anterior[0], max(anterior[1], fim), anterior[2])
            continue
        unidos.append((inicio, fim, rotulo))
    partes, ate = [], 0
    for inicio, fim, rotulo in unidos:
        partes += [texto[ate:inicio], rotulo]
        ate = fim
    return "".join(partes) + texto[ate:]


# Atalho exato: sem "cpf" (com formatação no meio, em qualquer forma de compatibilidade), não há
# pseudônimo a trocar.
_TALVEZ_CPF = re.compile(r"c[*_~`]*p[*_~`]*f")


def mascarar_pseudonimo(texto: str) -> str:
    """`<cpf:hex>` e `cpf:hex` viram [CPF], com a formatação no meio ignorada. Vem antes dos
    números: o pseudônimo trocado vale por rótulo ("[CPF] 1987" vira [número])."""
    if not _TALVEZ_CPF.search(unicodedata.normalize("NFKC", texto).casefold()):
        return texto
    p = _ler(texto)
    limpo = [(k, c.lower()) for k, c in enumerate(p.chars) if c not in _FORMATACAO]
    junto = "".join(c for _, c in limpo)
    trechos = [
        (p.origem[limpo[m.start()][0]][0], p.origem[limpo[m.end() - 1][0]][1], CPF)
        for m in _PSEUDONIMO.finditer(junto)
    ]
    return _trocar(texto, trechos)


def mascarar_numeros(texto: str) -> str:
    """Toda sequência máxima de 11+ algarismos, ou de algarismo ligado a rótulo, vira rótulo. O
    trecho vai da primeira à última parte (a marca antes da primeira fica)."""
    compativel = unicodedata.normalize("NFKC", texto)
    if sum(c.isdigit() for c in compativel) < 11 and not _ROTULO.search(compativel):
        return texto  # atalho exato: sem 11 algarismos nem rótulo, nada a trocar
    p = _ler(texto)
    lido = "".join(p.chars)
    trechos = [
        (p.origem[a][0], p.origem[b - 1][1], rotulo)
        for a, b, todos, fora, tem_rotulo in _sequencias(lido)
        if (rotulo := _rotulo(todos, fora, tem_rotulo)) is not None
    ]
    return _trocar(texto, trechos)


def tem_numero_proibido(texto: str) -> bool:
    return mascarar_numeros(mascarar_pseudonimo(texto)) != texto


def blindar_simples(texto: str) -> str:
    """Ref e label: só o pseudônimo e os números (o resto do texto não muda)."""
    return mascarar_numeros(mascarar_pseudonimo(texto))


# ---------------------------------------------------------------- markdown por bloco

# maxNesting acima do padrão (20): além do limite, o parser DESCARTA o conteúdo sem aviso (a
# lista aninhada "5. 2. 9. ..." perdia o último item); a rede de `por_bloco` cobre o resto.
_MD = MarkdownIt("commonmark", {"html": False, "maxNesting": 200}).enable(
    ["table", "strikethrough"]
)
# Definição de referência ("[x]: destino"): o parser a consome e não gera bloco.
_DEFINICAO = re.compile(r"^[ \t]*(?:>[ \t]*)*\[[^\]\n]+\]:")
_ESPACOS = re.compile(r"[ \t]+")
# O que o markdown leria como sintaxe no texto plano escapado.
_SINTAXE = frozenset("\\`*_[]<>|~&")
_INICIO_DE_LINHA = re.compile(r"^([ \t]*)(#{1,6}(?=\s|$)|[-+*=](?=\s|$)|\d{1,9}(?=[.)]))")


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


_MARCADOR = re.compile(r"\[(?:nome|CPF|CNPJ|número|telefone|e-mail|pessoa-\d+)\]", re.IGNORECASE)


@dataclass
class _Bloco:
    tipo: str  # paragrafo, titulo, celula, codigo
    linhas: tuple[int, int]
    visivel: str
    atributos: list[str]
    prefixo_numerado: str = ""  # "529. " do item numerado (faz parte do texto visível)
    setext: bool = False
    celula: int = 0  # posição da célula na linha
    fence: Token | None = None
    cru: str = ""  # o fonte do próprio bloco (a célula, não a linha da tabela)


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


# Item de lista de tarefas (GFM): a caixa no começo do item não é texto.
_TAREFA = re.compile(r"^\[[ xX]\][ \t]+")


def _blocos(tokens: list[Token]) -> Iterator[_Bloco]:
    numero: list[str] = []  # pilha: o número de cada item numerado aberto, até ser usado
    linha_da_celula: dict[int, int] = {}
    for k, token in enumerate(tokens):
        if token.type == "list_item_open":
            numerado = token.markup in (".", ")") and token.info
            numero.append(f"{token.info}{token.markup} " if numerado else "")
        elif token.type == "list_item_close":
            numero.pop()
        elif token.type == "tr_open":
            linha_da_celula.clear()
        elif token.type == "inline" and token.map is not None and k > 0:
            aberto = tokens[k - 1]
            visivel, atributos = _visivel(token)
            if aberto.type == "paragraph_open":
                # O primeiro parágrafo leva os números ainda não usados dos itens que o contêm
                # (na lista aninhada, o navegador escreve "5. 2. 9." na mesma linha).
                prefixo = "".join(numero)
                numero[:] = [""] * len(numero)
                if prefixo or (tokens[k - 2].type == "list_item_open" if k >= 2 else False):
                    visivel = _TAREFA.sub("", visivel)
                yield _Bloco(
                    "paragrafo", (token.map[0], token.map[1]), prefixo + visivel, atributos,
                    prefixo_numerado=prefixo, cru=token.content,
                )  # fmt: skip
            elif aberto.type == "heading_open" and aberto.map is not None:
                yield _Bloco(
                    "titulo", (aberto.map[0], aberto.map[1]), visivel, atributos,
                    setext=aberto.markup in ("=", "-"), cru=token.content,
                )  # fmt: skip
            elif aberto.type in ("th_open", "td_open"):
                linha = token.map[0]
                posicao = linha_da_celula.get(linha, 0)
                linha_da_celula[linha] = posicao + 1
                yield _Bloco(
                    "celula", (linha, linha + 1), visivel, atributos, celula=posicao,
                    cru=token.content,
                )  # fmt: skip
        elif token.type in ("fence", "code_block") and token.map is not None:
            atributos = [token.info] if token.info else []
            yield _Bloco(
                "codigo", (token.map[0], token.map[1]), token.content, atributos, fence=token,
                cru=token.content,
            )  # fmt: skip


def _decodificar(atributo: str) -> str:
    """O endereço como aparece decodificado (percent-encoding em camadas e o "+" da query)."""
    for _ in range(3):
        decodificado = unquote_plus(unquote(atributo))
        if decodificado == atributo:
            break
        atributo = decodificado
    return atributo


def por_bloco(texto: str, mascarar: Callable[[str], str]) -> str:
    """O markdown com cada bloco proibido trocado pelo seu texto plano mascarado e escapado.
    `mascarar` é a máscara do texto plano (número, pseudônimo, contato, nome)."""
    tokens = _MD.parse(texto)
    linhas = texto.splitlines(keepends=True)
    novas: dict[int, str | None] = {}  # índice da linha -> conteúdo novo (None apaga)
    celulas: dict[int, dict[int, str]] = {}  # linha da tabela -> célula -> texto novo

    for bloco in _blocos(tokens):
        # O texto visível, com os espaços reduzidos, mascarado UMA vez: decide e é o plano.
        visivel = _ESPACOS.sub(" ", bloco.visivel).strip()
        plano = mascarar(visivel)
        proibido = (
            plano != visivel
            or any(mascarar(_decodificar(a)) != _decodificar(a) for a in bloco.atributos)
            or tem_numero_proibido(bloco.cru)
        )
        if not proibido:
            continue
        inicio, fim = bloco.linhas
        if bloco.tipo == "celula":
            celulas.setdefault(inicio, {})[bloco.celula] = escapar(plano).replace("|", "\\|")
            continue
        if bloco.tipo == "codigo":
            # O bloco de código inteiro, refeito: o conteúdo mascarado e sem a info.
            if bloco.fence is None:
                continue
            corpo = "".join(mascarar(linha) + "\n" for linha in bloco.fence.content.splitlines())
            abertura = linhas[inicio]
            recuo = abertura[: len(abertura) - len(abertura.lstrip(" \t>"))]
            if bloco.fence.type == "fence":
                cerca = recuo + bloco.fence.markup + "\n"
                novas[inicio] = cerca + corpo + cerca
            else:
                novas[inicio] = "".join(
                    recuo + "    " + linha + "\n" for linha in corpo.splitlines()
                )
            for j in range(inicio + 1, fim):
                novas[j] = None
            continue
        primeira = linhas[inicio]
        prefixo = _prefixo(primeira, bloco)
        final = fim - 1 if bloco.setext else fim
        linha_nova = prefixo + escapar(plano) + "\n"
        if bloco.prefixo_numerado:
            # O item numerado sai da lista: como item, o navegador voltaria a escrever o número
            # ("529."); como parágrafo colado, o item seguinte viraria continuação dele. Com as
            # linhas em branco, a lista se parte e nada se junta.
            vazia = prefixo.rstrip() + "\n"
            linha_nova = vazia + linha_nova + vazia
        novas[inicio] = linha_nova
        for j in range(inicio + 1, final):
            novas[j] = None

    for indice, trocadas in celulas.items():
        novas[indice] = _linha_da_tabela(linhas[indice], tokens, indice, trocadas)
    # Definição de referência ("[x]: destino"; no GFM, também a nota de rodapé): o parser a
    # consome sem bloco. A que tiver algo proibido sai como texto plano mascarado.
    for j, linha in enumerate(linhas):
        if j not in novas and _DEFINICAO.match(linha):
            corpo = linha.strip()
            if mascarar(corpo) != corpo or tem_numero_proibido(_decodificar(corpo)):
                novas[j] = escapar(mascarar(corpo)) + "\n"
    # Rede: linha que nenhum bloco folha cobre (o parser a consumiu ou descartou) e que, sem a
    # formatação, tem sequência proibida sai como texto plano mascarado.
    folhas = {j for b in _blocos(tokens) for j in range(b.linhas[0], b.linhas[1])}
    folhas |= {j for t in tokens if t.type == "table_open" and t.map for j in range(*t.map)}
    for j, linha in enumerate(linhas):
        if j in novas or j in folhas or not linha.strip():
            continue
        sem_formatacao = re.sub(r"[*_~`]", "", linha.strip())
        if mascarar(sem_formatacao) != sem_formatacao:
            novas[j] = escapar(mascarar(sem_formatacao)) + "\n"
    saida = [novas.get(j, linha) for j, linha in enumerate(linhas)]
    resultado = "".join(s for s in saida if s is not None)
    return resultado if texto.endswith("\n") else resultado.removesuffix("\n")


def _prefixo(linha: str, bloco: _Bloco) -> str:
    """O que vem antes do conteúdo do bloco na linha (">", recuo, marcador de lista, "##"),
    sem o número do item numerado, que já está no texto plano."""
    if bloco.tipo == "titulo" and not bloco.setext:
        m = re.match(r"^([ \t>]*#{1,6}[ \t]+)", linha)
        return m.group(1) if m else ""
    m = re.match(r"^((?:[ \t]*>)*[ \t]*)((?:[-+*]|\d{1,9}[.)])[ \t]+)?", linha)
    if m is None:
        return ""
    container, marcador = m.group(1), m.group(2) or ""
    if bloco.prefixo_numerado:
        return container  # o número vai no texto plano, escapado
    if marcador and marcador[0] in "-+*":
        return container + marcador
    return container


def _linha_da_tabela(linha: str, tokens: list[Token], indice: int, trocadas: dict[int, str]) -> str:
    """A linha da tabela refeita: as células trocadas no lugar, as outras como vieram."""
    conteudos: list[str] = []
    for k, token in enumerate(tokens):
        if (
            token.type == "inline"
            and token.map is not None
            and token.map[0] == indice
            and k > 0
            and tokens[k - 1].type in ("th_open", "td_open")
        ):
            conteudos.append(re.sub(r"(?<!\\)\|", r"\\|", token.content))
    for posicao, texto in trocadas.items():
        if posicao < len(conteudos):
            conteudos[posicao] = texto
    recuo = re.match(r"^((?:[ \t]*>)*[ \t]*)", linha)
    return (recuo.group(1) if recuo else "") + "| " + " | ".join(conteudos) + " |\n"


__all__ = [
    "CNPJ",
    "CPF",
    "NUMERO",
    "blindar_simples",
    "escapar",
    "mascarar_numeros",
    "mascarar_pseudonimo",
    "por_bloco",
    "tem_numero_proibido",
]
