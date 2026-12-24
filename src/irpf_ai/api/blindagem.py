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

import html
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
# Entidade (parte da zona); o "&lt;cpf:" do pseudônimo não é zona.
_ENTIDADE = re.compile(r"&(?!lt;cpf:)#?[0-9a-z]{1,32};", re.IGNORECASE)
# Letra que corta (Lu, Ll, Lt, Lo); a letra modificadora (Lm) é sinal e liga.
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


def _zonas(lido: str) -> list[bool]:
    """Marca as posições dentro de zona, numa passada só (sem regex que volte atrás): o
    comentário fechado; o "<" seguido de algo que não é espaço nem "<" nem ">", até o próximo
    ">" sem "<" no meio (o pseudônimo "<cpf:" não); a entidade; a barra invertida logo antes."""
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
        j = i + 1 if lido[i] == "\\" and i + 1 < n and lido[i + 1] in "<&" else i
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


def _pode_ter_pseudonimo(texto: str) -> bool:
    """Atalho EXATO (superconjunto da busca): "cpf" nas letras e algarismos do texto, em
    NFKD e casefold, sem nada do que a leitura tira (invisível, acento, formatação)."""
    letras = "".join(c for c in unicodedata.normalize("NFKD", texto).casefold() if c.isalnum())
    return "cpf" in letras


def mascarar_pseudonimo(texto: str) -> str:
    """`<cpf:hex>` e `cpf:hex` viram [CPF], com a formatação e os invisíveis do meio ignorados.
    Vem antes dos números: o pseudônimo trocado vale por rótulo ("[CPF] 1987" vira [número])."""
    if not _pode_ter_pseudonimo(texto):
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
    if sum(c.isdigit() for c in compativel) < 11 and "[" not in compativel:
        return texto  # atalho exato: sem 11 algarismos nem rótulo possível, nada a trocar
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


def _decodificar(atributo: str) -> str:
    """O texto como fica decodificado: percent-encoding em camadas, o "+" da query e as
    entidades, até não mudar mais (no máximo 3 voltas)."""
    for _ in range(3):
        decodificado = html.unescape(unquote_plus(unquote(atributo)))
        if decodificado == atributo:
            break
        atributo = decodificado
    return atributo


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
_MARCADOR = re.compile(r"\[(?:nome|CPF|CNPJ|número|telefone|e-mail|pessoa-\d+)\]", re.IGNORECASE)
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
    visivel: str  # a vista (a), com o número do item no começo
    fonte: str  # a vista (b): o texto-fonte do bloco (as linhas, ou a célula)
    atributos: list[str]
    prefixo_numerado: str = ""  # "529. " que o navegador escreve (faz parte do visível)
    listas: tuple[int, ...] = ()  # as listas numeradas (índice do token) que deram o número
    setext: bool = False
    celula: int = 0  # posição da célula na linha
    token: Token | None = None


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
    # Pilha dos itens abertos: (número que o navegador escreve, ainda não usado; a lista dele).
    numero: list[tuple[str, int | None]] = []
    # Pilha das listas abertas: [índice do token, próximo número] (None na lista de marcador).
    listas: list[list[int] | None] = []
    linha_da_celula: dict[int, int] = {}

    def usar_numero() -> tuple[str, tuple[int, ...]]:
        """O número dos itens ainda não usados (o primeiro bloco do item o leva)."""
        prefixo = "".join(n for n, _ in numero)
        de_quem = tuple(lista for n, lista in numero if n and lista is not None)
        numero[:] = [("", lista) for _, lista in numero]
        return prefixo, de_quem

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
                numero.append((f"{lista[1]}. ", lista[0]))
                lista[1] += 1
            else:
                numero.append(("", None))
        elif token.type == "list_item_close":
            numero.pop()
        elif token.type == "tr_open":
            linha_da_celula.clear()
        elif token.type == "inline" and token.map is not None and k > 0:
            aberto = tokens[k - 1]
            visivel, atributos = _visivel(token)
            if aberto.type in ("paragraph_open", "heading_open"):
                prefixo, de_quem = usar_numero()
                if aberto.type == "paragraph_open" and tokens[k - 2].type == "list_item_open":
                    visivel = _TAREFA.sub("", visivel)
                mapa = aberto.map or token.map
                yield _Bloco(
                    "paragrafo" if aberto.type == "paragraph_open" else "titulo",
                    (mapa[0], mapa[1]), prefixo + visivel, fonte(mapa), atributos,
                    prefixo_numerado=prefixo, listas=de_quem,
                    setext=aberto.markup in ("=", "-"),
                )  # fmt: skip
            elif aberto.type in ("th_open", "td_open"):
                linha = token.map[0]
                posicao = linha_da_celula.get(linha, 0)
                linha_da_celula[linha] = posicao + 1
                cruas = _celulas_cruas(linhas[linha])
                crua = cruas[posicao] if posicao < len(cruas) else token.content
                yield _Bloco(
                    "celula", (linha, linha + 1), visivel, crua, atributos, celula=posicao
                )  # fmt: skip
        elif token.type in ("fence", "code_block") and token.map is not None:
            prefixo, de_quem = usar_numero()
            atributos = [token.info] if token.info else []
            yield _Bloco(
                "codigo", (token.map[0], token.map[1]), prefixo + token.content,
                fonte(token.map), atributos, prefixo_numerado=prefixo, listas=de_quem,
                token=token,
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


def _linhas(texto: str) -> list[str]:
    """As linhas como o parser as vê: só o "\\n" quebra (o U+2028 não), com o fim mantido."""
    partes = texto.split("\n")
    linhas = [parte + "\n" for parte in partes[:-1]]
    if partes[-1]:
        linhas.append(partes[-1])
    return linhas


def por_bloco(texto: str, mascarar: Callable[[str], str]) -> str:
    """O markdown com cada bloco proibido trocado pelo seu texto plano mascarado e escapado.
    `mascarar` é a máscara do texto plano (número, pseudônimo, contato, nome)."""
    texto = texto.replace("\r\n", "\n").replace("\r", "\n")  # como o parser normaliza
    tokens = _MD.parse(texto)
    linhas = _linhas(texto)

    def proibido(trecho: str) -> bool:
        return mascarar(trecho) != trecho

    decisoes: list[tuple[_Bloco, str, bool]] = []  # (bloco, texto plano, perde a numeração)
    listas_sem_numero: set[int] = set()
    cobertas: set[int] = set()
    linhas_de_tabela: set[int] = set()
    for bloco in _blocos(tokens, linhas):
        cobertas.update(range(*bloco.linhas))
        if bloco.tipo == "celula":
            linhas_de_tabela.add(bloco.linhas[0])
        # A vista (a), com os espaços reduzidos, mascarada UMA vez: decide e é o plano.
        visivel = _ESPACOS.sub(" ", bloco.visivel).strip()
        plano = mascarar(visivel)
        if not (
            plano != visivel
            or proibido(_decodificar(bloco.fonte))  # a vista (b)
            or any(proibido(_decodificar(a)) for a in bloco.atributos)
        ):
            continue
        perde = False
        if bloco.prefixo_numerado:
            # O número do item fica se a máscara não o toca; se ele completa o número longo, a
            # lista perde a numeração (o navegador o escreveria de novo).
            proprio = _ESPACOS.sub(" ", bloco.visivel[len(bloco.prefixo_numerado) :]).strip()
            plano_proprio = mascarar(proprio)
            if _ESPACOS.sub(" ", bloco.prefixo_numerado + plano_proprio).strip() == plano:
                plano = plano_proprio
            else:
                perde = True
                listas_sem_numero |= set(bloco.listas)
        decisoes.append((bloco, plano, perde))

    base = list(linhas)
    for lista in listas_sem_numero:
        _sem_numeracao(base, tokens, lista)
    novas: dict[int, str | None] = {}  # índice da linha -> conteúdo novo (None apaga)
    celulas: dict[int, dict[int, str]] = {}  # linha da tabela -> célula -> texto novo
    for bloco, plano, perde in decisoes:
        inicio, fim = bloco.linhas
        if bloco.tipo == "celula":
            celulas.setdefault(inicio, {})[bloco.celula] = escapar(plano).replace("|", "\\|")
            continue
        final = fim - 1 if bloco.tipo == "titulo" and bloco.setext else fim
        if bloco.tipo == "codigo":
            # O código proibido vira parágrafo com o conteúdo inteiro mascarado de uma vez (a
            # máscara por linha partia o número entre as linhas).
            novas[inicio] = _recuo_do_codigo(base[inicio], bloco) + escapar(plano) + "\n"
        else:
            novas[inicio] = _prefixo(base[inicio], bloco, perde) + escapar(plano) + "\n"
        for j in range(inicio + 1, final):
            novas[j] = None

    # Tabela: toda linha refeita só com as células que o parser reconhece (a excedente de uma
    # tabela legada não aparece, mas ficaria no JSON) e as trocadas no lugar.
    for indice in linhas_de_tabela:
        reconhecidas = _celulas_reconhecidas(tokens, indice)
        cruas = _celulas_cruas(base[indice])
        if indice in celulas or len(cruas) != len(reconhecidas):
            novas[indice] = _linha_da_tabela(
                base[indice], reconhecidas, cruas, celulas.get(indice, {})
            )
    cobertas |= {j for t in tokens if t.type == "table_open" and t.map for j in range(*t.map)}
    cobertas |= {j for t in tokens if t.type == "hr" and t.map for j in range(*t.map)}
    # Linhas seguidas sem bloco (definição de referência, inclusive em várias linhas; nota de
    # rodapé do GFM; conteúdo que o parser descartou): a vista (b) do grupo inteiro; com algo
    # proibido, o grupo sai inteiro (cada linha vira linha em branco do container).
    grupo: list[int] = []
    for j in [*range(len(base)), len(base)]:
        solta = j < len(base) and j not in novas and j not in cobertas and base[j].strip() != ""
        if solta:
            grupo.append(j)
            continue
        if grupo and proibido(_decodificar("\n".join(base[g].strip() for g in grupo))):
            for g in grupo:
                novas[g] = _container(base[g]).rstrip() + "\n"
        grupo = []
    saida = [novas.get(j, linha) for j, linha in enumerate(base)]
    resultado = "".join(s for s in saida if s is not None)
    return resultado if texto.endswith("\n") else resultado.removesuffix("\n")


def _prefixo(linha: str, bloco: _Bloco, perde_numeracao: bool) -> str:
    """O que vem antes do conteúdo do bloco na linha: ">", recuo, marcadores de lista, "##".
    No item que perdeu a numeração, o marcador já virou hífen e os números aninhados da mesma
    linha saem (estão no texto plano)."""
    m = _MARCADORES.match(linha)
    if m is None:
        return ""
    container, marcadores, cerquilhas = m.group(1), m.group(2), m.group(3) or ""
    if bloco.tipo != "titulo" or bloco.setext:
        cerquilhas = ""
    if bloco.prefixo_numerado and perde_numeracao:
        primeiro = re.match(r"[-+*][ \t]+", marcadores)
        marcadores = primeiro.group(0) if primeiro else "- "
    return container + marcadores + cerquilhas


def _recuo_do_codigo(linha: str, bloco: _Bloco) -> str:
    """O recuo do parágrafo que substitui o código: o do container, sem os 4 espaços do código
    indentado (que de novo seriam código)."""
    recuo = _container(linha)
    if bloco.token is not None and bloco.token.type == "code_block":
        return recuo[:-4] if recuo.endswith("    ") else recuo.rstrip(" \t")
    return recuo


def _celulas_reconhecidas(tokens: list[Token], indice: int) -> list[str]:
    return [
        re.sub(r"(?<!\\)\|", r"\\|", token.content)
        for k, token in enumerate(tokens)
        if token.type == "inline"
        and token.map is not None
        and token.map[0] == indice
        and k > 0
        and tokens[k - 1].type in ("th_open", "td_open")
    ]


def _linha_da_tabela(
    linha: str, reconhecidas: list[str], cruas: list[str], trocadas: dict[int, str]
) -> str:
    """A linha da tabela refeita: as células reconhecidas (como vieram no fonte), as trocadas
    no lugar; a excedente sai."""
    conteudos = [cruas[k] if k < len(cruas) else texto for k, texto in enumerate(reconhecidas)]
    for posicao, texto in trocadas.items():
        if posicao < len(conteudos):
            conteudos[posicao] = texto
    return _container(linha) + "| " + " | ".join(conteudos) + " |\n"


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
