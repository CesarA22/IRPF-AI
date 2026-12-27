"""Explicação gerada pelo LLM a partir dos fatos já verificados (ADR 0002, seção 6; #13/#14).

O LLM escreve de 1 a 3 frases (até 4 quando os fatos são muitos, e aí sobre o CONJUNTO, nunca
item por item) que ajudam a ler os fatos renderizados pelas ferramentas. Ele não traz informação
nova: cada frase aponta os FATOS (F1, F2...) que a sustentam, e as citações da frase são as
desses fatos (montadas em código, nunca escritas pelo modelo).

**Números por marcador (v3, demo de 28/12; v4, #209; v5, #250):** o modelo NÃO escreve
algarismos. Cada número, data, valor em R$ ou norma citada de um fato tem um marcador (`{F3.v1}`
é o primeiro do F3). O modelo já lê o fato com os marcadores no lugar deles, e o código troca o
marcador pelo valor exatamente como está no fato. Algarismo digitado pelo modelo reprova a frase;
o número que sai na tela é sempre o do fato. Verificação:

1. **Camada 1 (código, sempre):**
   - todo fato e todo marcador apontados existem; frase sem CPF e de tamanho razoável;
   - fora dos marcadores, nenhum algarismo (só os dos códigos) e nenhum número ou posição por
     extenso ("três dossiês", "o segundo", "aparece primeiro");
   - cada marcador fica no contexto do fato: a palavra logo depois da contagem é a mesma do
     fato ("{F2.v1} itens" quando o fato diz "6 itens"; nunca "{F2.v1} dossiês"); data e
     dinheiro, com a mesma palavra vizinha. A vizinha é do mesmo trecho: não atravessa `;`.
     O fato do marcador entra nas citações da frase;
   - em cada TRECHO da frase (entre `;`; os parênteses ficam DENTRO do trecho), os códigos
     são do fato do número do trecho: o número de uma linha nunca vai para o código de outra;
     trecho sem número só cita códigos (CT-001, TI-IMOVEL, V04...) dos fatos apontados;
   - o marcador é TIPADO pelo fato: o valor já vem com o multiplicador ("R$ 50 mil"), e
     grandeza ou unidade colada a ele (mil, R$, %, reais, sinal) reprova; ano só depois de
     uma pista temporal (`PISTAS_TEMPORAIS`, "a partir de", ou "de" e "do" depois de um
     substantivo de tempo), separada dele só por espaço, e quantidade nunca depois de
     "ano", "exercício" ou "ano-calendário"; ordinal ("1º") diz a própria grandeza. O exercício é
     o ano seguinte ao ano-calendário: o ano dito de um jeito no fato não sai do outro na frase;
   - o ano sai com as palavras que ele tem no fato: "lucros apurados até {F1.v4}", e não "a DIRPF
     entregue em {F1.v4}", "a regra vale até {F1.v4}" nem "lucros apurados em {F1.v4}". Depois
     dele, só palavras dos fatos apontados e de uma lista fechada ("..., quando a DIRPF é entregue"
     reprova). O ano relativo ("no ano seguinte"), que seria uma conta do modelo, só sai se o fato
     o disser;
   - a norma citada é um valor só, com a espécie do ato, o número, o ano e o artigo ("Lei nº
     9.250/1995, art. 16-A", em `normas.py`), e o modelo não escreve nenhuma parte dela: a frase
     que a cita só tem palavras dos fatos apontados e de uma lista fechada. "No Decreto nº {F2.v1}"
     reprova, e "tem base em decreto", se o fato diz lei, também;
   - a frase se entende SOZINHA: o juiz vê cada uma isolada, e a de cima pode não ficar. Ela
     começa com sujeito próprio (nunca "Soma...", "Esse dossiê...") e perde o conectivo
     ("Também..."); cada número está num trecho que nomeia o dono dele (código, nome do titular
     ou rótulo do tipo) e só fala dele, o que se lê por listas POSITIVAS de palavras; o resto da
     frase não leva o número a outro ("; o SINT-CT-006 também"); e liderança dita em palavras só
     vale para quem está no "1º" do ranking. Ordem e comparação em palavras ("logo atrás", "menos
     que", "o mesmo total") reprovam. Se a prosa cair depois de mudar o prompt ou o texto dos
     fatos, olhe primeiro as listas `_DIZ` e `_DO_TIPO`.
2. **Camada 2 (juiz, modelo rápido, `reasoning_effort=none`):** recebe só os fatos apontados e
   avalia o SENTIDO, inclusive a que se refere cada número (`sustentada` | `parcial` |
   `nao_sustentada`).
3. **Score:** só fica a frase `sustentada` (s = 0,9; p = 0,9 se apontar fato proposto) com
   s·p no limiar do agente ou acima. As demais saem; os fatos ficam.
4. **Retentativa:** se NENHUMA frase ficou (e o modelo não se absteve), uma nova geração com o
   feedback do verificador (frase reprovada + motivo neutro), se ainda houver tempo para gerar
   e julgar. Persistindo, a explicação é omitida com o motivo na trilha (a "abstenção" da prosa:
   os fatos verificados seguem). O texto reprovado só volta ao MODELO, nunca à trilha.

A trilha nunca copia texto do modelo (nem a frase reprovada, nem a justificativa do juiz, nem
o motivo de abstenção): os diagnósticos são neutros, sem valores. As chamadas não usam o cache
do gateway (`cache=False`), para que saída bruta não validada não seja persistida.

A explicação é opcional: sem gateway, sem tempo ou com erro do LLM (inclusive conta sem
crédito), a resposta segue só com os fatos, e a trilha diz por quê. A saída cortada no limite
de tokens (`LLMTruncatedError`) NÃO é passageira: a mesma entrada cortaria de novo, então a
decisão de não explicar fica guardada e a espera não se repete (o provedor está no ar: não conta
para o disjuntor).
"""

import re
import time
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from irpf_ai.agents.answer.ano import ANO_RELATIVO
from irpf_ai.agents.answer.normas import NORMA, palavras_legais
from irpf_ai.agents.contract import ClaimOut, VerificationStep
from irpf_ai.checks.filtros import sem_acento
from irpf_ai.core.logging import get_logger
from irpf_ai.core.security import parece_documento, pseudonimizar_texto
from irpf_ai.llm import (
    LLMError,
    LLMGateway,
    LLMTruncatedError,
    ReasoningEffort,
    Usage,
    load_prompt,
    track_usage,
)

log = get_logger("irpf_ai.agents.answer")

PROMPT_EXPLICACAO = ("agente.explicacao", "v5")
PROMPT_JUIZ = ("agente.juiz", "v1")
PROMPT_VERSIONS = {PROMPT_EXPLICACAO[0]: PROMPT_EXPLICACAO[1], PROMPT_JUIZ[0]: PROMPT_JUIZ[1]}

# Orçamento (p95 do ADR 0002, seção 8): sem tempo para gerar E julgar, nem começa.
ORCAMENTO_GERACAO_S = 2.5
ORCAMENTO_JUIZ_S = 1.5
S_SUSTENTADA = 0.9
P_PROPOSTO = 0.9
MAX_FRASE = 600
MAX_AFIRMACOES = 4  # a tela reserva o espaço do resumo por ele: avise o web se mudar (#198)
# Cobre o maior grupo de hoje: as 8 verificações de completude. Com 5, a frase que resumia o grupo
# citava só parte dele, e o juiz a reprovava com razão (medido no #209).
MAX_FATOS_POR_AFIRMACAO = 8
# Acima disto a prosa explica o CONJUNTO (contagens, agrupamento, principais itens).
LIMITE_ITEM_A_ITEM = 5
# Orçamento de saída da geração: proporcional aos fatos, com teto. O raciocínio do modelo
# conta dentro dele (a v2 cortava o JSON com 600 e o esforço padrão nas respostas longas).
BASE_TOKENS = 400
POR_FATO_TOKENS = 25
TETO_TOKENS = 900
# Sem raciocínio: as frases só CITAM (os números vêm por marcador e a conferência é em código),
# e o raciocínio consumia o orçamento de saída e cortava o JSON (medido em development).
ESFORCO_GERACAO: ReasoningEffort = "none"
MODO_POUCOS = "De 1 a 3 afirmações curtas."
MODO_CONJUNTO = (
    "São muitos fatos: explique o CONJUNTO em no máximo 4 afirmações curtas: primeiro o total, "
    "quando um fato o traz; depois, 2 ou 3 destaques ou grupos que já estão nos fatos (nunca uma "
    "categoria sua). Nunca descreva item por item e não repita as listas de códigos dos fatos."
)

TipoToken = Literal["norma", "codigo", "data", "dinheiro", "numero"]
_TIPOS: tuple[TipoToken, ...] = ("norma", "codigo", "data", "dinheiro", "numero")

# Tokens conferíveis, na ordem em que são tentados: norma, código, data, dinheiro, número. A citação
# da norma é um valor só, com a espécie do ato e o artigo (`normas.py`). O grupo da exigência ("G1")
# é código; "31/12", sem o ano, é uma data só, e não dois números.
# O multiplicador por extenso faz parte do valor ("R$ 50 mil"): o marcador o leva junto. O ano do
# ato ("12/2020") e a letra do artigo também: o art. 16 não é o art. 16-A.
_MULTIPLICADOR = (
    r"(?:\s+(?:mil|milh(?:ão|ao|ões|oes)|bilh(?:ão|ao|ões|oes)|trilh(?:ão|ao|ões|oes)))?(?!\w)"
)
_CITACAO = re.compile(NORMA)
_TOKEN = re.compile(
    rf"(?P<norma>{NORMA})"
    r"|(?P<codigo>\b[A-Z]{2,}(?:-[A-Z0-9]+)+\b|\bV\d{2}\b|\bG\d{1,2}\b)"
    r"|(?P<data>\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b|\b\d{4}-\d{2}-\d{2}\b)"
    r"|(?P<dinheiro>(?<!\w)[-\u2212]?\s?R\$\s?[-\u2212]?\s?\d[\d.]*(?:,\d+)?"
    + _MULTIPLICADOR
    + r")"
    r"|(?P<numero>(?<!\w)(?:"
    r"(?:\d{1,3}(?:\.\d{3})+|(?<=n[\u00ba\u00b0][ \u00a0])\d{1,3})/\d{4}\b"
    r"|\d+(?:\.\d{3})*[\u00ba\u00b0]?-[A-Z]{1,2}\b(?!-)"
    r"|[-\u2212]?\d+(?:[.,]\d+)*(?:\s?%|[\u00ba\u00aa\u00b0])?" + _MULTIPLICADOR + r"))"
)
# Grandeza ou unidade colada ao marcador: quem formata o valor é só o código (decisão do Maestro
# no #197). Depois: multiplicador, moeda ou porcentagem; antes: moeda ou sinal.
_UNIDADE_DEPOIS = re.compile(
    r"^\s*(?:mil\b|milh|bilh|trilh|reais\b|real\b|r\$|us\$|%|por\s+cento\b|[\u00ba\u00aa\u00b0])",
    re.IGNORECASE,
)
_UNIDADE_ANTES = re.compile(r"(?:R\$|US\$|\$|\u20ac|[-\u2212+])\s*$", re.IGNORECASE)
# Número por extenso não é conferível token a token: a frase que usar um é reprovada (o prompt
# pede algarismos, como nos fatos). "um/uma" ficam de fora por serem também artigos.
_POR_EXTENSO = re.compile(
    r"\b(?:dois|duas|tres|quatro|cinco|seis|sete|oito|nove|dez|onze|doze|treze|catorze"
    r"|quatorze|quinze|dezesseis|dezessete|dezoito|dezenove|vinte|trinta|quarenta|cinquenta"
    r"|sessenta|setenta|oitenta|noventa|cem|cento"
    r"|(?:duzent|trezent|quatrocent|quinhent|seiscent|setecent|oitocent|novecent)[oa]s"
    r"|mil|milhar|milhares|milhao|milhoes|bilhao|bilhoes|trilhao|trilhoes"
    r"|dezena|dezenas|centena|centenas|duzia|duzias|dobro|metade|triplo|quadruplo)\b"
)
# A posição por extenso ("o segundo", "aparece primeiro") também é número digitado. Todo ordinal
# reprova, menos os dois que não são posição: "segundo o critério" e "bens de terceiros".
_ORDINAL_POR_EXTENSO = re.compile(
    r"\b(?:(?:primeir|segund|terceir|quart|quint|sext|setim|oitav|non|decim|ultim|penultim)[ao]s?"
    r"|primeiramente|numero um)\b"
)
_ARTIGO_OU_PREPOSICAO_ANTES = re.compile(
    r"\b(?:[ao]s?|em|como|por|d[aeo]s?|n[ao]s?|pel[ao]s?|aos?)\s+$"
)
_DETERMINANTE_DEPOIS = re.compile(r"\s+(?:[ao]s?|uma?|cada|ess[ea]s?|est[ea]s?)\s+\w")
_DE_PESSOAS_ANTES = re.compile(r"\b(?:de|a|para|por|com|entre|contra|sobre)\s+$")
_COLOCACAO_DEPOIS = re.compile(r"\s+(?:lugar|colocad|posic)")
_SUBSTANTIVO_DE_TEMPO = (
    r"(?:anos?|calend[áa]rio|exerc[íi]cios?|m[êe]s(?:es)?|per[íi]odos?|compet[êe]ncias?|janeiro"
    r"|fevereiro|mar[çc]o|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro)"
)
_NOME_ABERTO = re.compile(r"“[^”]*\Z")
# A palavra vizinha não atravessa o ";", que separa os trechos (e os fatos) de uma frase.
_PALAVRA_ANTES = re.compile(r"(\w+)[^\w;]*$")
_PALAVRA_DEPOIS = re.compile(r"^[^\w;]*(\w+)")
# Só para DETECTAR CPF na frase (o pseudônimo gerado é descartado).
_CHAVE_DETECCAO = SecretStr("deteccao-de-cpf-pseudonimo-descartado")


class _Modelo(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


# Esquemas de SAÍDA do LLM: sem `default` e sem limite de tamanho em texto, que o modo
# estrito de structured outputs pode recusar. Os limites de texto são conferidos em código.
class AfirmacaoGerada(_Modelo):
    texto: str
    # Números dos fatos (F1 = 1).
    fatos: list[int] = Field(min_length=1, max_length=MAX_FATOS_POR_AFIRMACAO)


class ExplicacaoGerada(_Modelo):
    afirmacoes: list[AfirmacaoGerada] = Field(max_length=MAX_AFIRMACOES)
    abstencao: str | None


class Veredito(_Modelo):
    indice: int = Field(ge=0)
    veredito: Literal["sustentada", "parcial", "nao_sustentada"]


class Vereditos(_Modelo):
    vereditos: list[Veredito]


@dataclass
class ResultadoExplicacao:
    claims: list[ClaimOut] = field(default_factory=list)
    passos: list[VerificationStep] = field(default_factory=list)
    componentes: dict[str, float] = field(default_factory=dict)
    usos: list[Usage] = field(default_factory=list)
    prompt_versions: dict[str, str] = field(default_factory=dict)
    # Omitida por causa passageira (LLM indisponível, sem tempo): não é guardada, e a próxima
    # pergunta tenta de novo.
    transitoria: bool = False
    erro: type[LLMError] | None = None  # erro do LLM, para o disjuntor do agente
    defeito: bool = False  # nosso, no meio da explicação: não diz nada do provedor
    tentativas: int = 0
    camada_1_ms: float = 0.0  # tempo da conferência em código da prosa (meta: < 50 ms)


@dataclass(frozen=True)
class _Reprovada:
    afirmacao: "AfirmacaoGerada"
    motivo: str  # neutro (sem valores)


@dataclass(frozen=True)
class Conferida:
    """A frase depois da camada 1: o texto com os marcadores trocados pelos valores dos fatos,
    os fatos que ela cita (os apontados e os dos marcadores) e os problemas (vazio = passou)."""

    afirmacao: "AfirmacaoGerada"
    texto: str
    fatos: tuple[int, ...]
    problemas: tuple[str, ...]
    ordem: int = 0  # posição na explicação gerada


@dataclass(frozen=True)
class Token:
    tipo: TipoToken
    valor: str  # normalizado: sem espaços, menos unicode vira "-", sinal na frente do R$
    antes: str  # palavra vizinha (sem acento, minúscula); "" se não há
    depois: str
    no_tempo: bool = False  # ano logo depois de uma pista temporal ("em 2025")
    no_exercicio: bool = False  # logo depois de "exercício" ("exercício 2026", "exercício de 2026")
    antes_do_ano: str = ""  # do ano: o texto até ele, que diz do que ele é
    rotulo: str = ""  # o que diz de quê é o número solto de uma citação: "art", "§", "icms nº"
    no_nome: bool = False  # norma dentro de um nome: “Aplicações no exterior (Lei nº 14.754/2023)”


def tokens(texto: str) -> tuple[list[Token], bool]:
    """Tokens conferíveis do texto e se sobrou dígito fora deles (o que não dá para conferir)."""
    com_posicao, sobrou = _tokens_com_posicao(texto)
    return [t for _, _, t in com_posicao], sobrou


def _tokens_com_posicao(texto: str) -> tuple[list[tuple[int, int, Token]], bool]:
    achados: list[tuple[int, int, Token]] = []
    sobra: list[str] = []
    ultimo = 0
    for m in _TOKEN.finditer(texto):
        sobra.append(texto[ultimo : m.start()])
        ultimo = m.end()
        tipo = next(t for t in _TIPOS if m.group(t) is not None)
        antes = _PALAVRA_ANTES.search(texto[: m.start()])
        depois = _PALAVRA_DEPOIS.search(texto[m.end() :])
        valor = _normalizar(tipo, m.group(0))
        ano = tipo == "numero" and _ANO.fullmatch(valor) is not None
        token = Token(
            tipo=tipo,
            valor=valor,
            antes=sem_acento(antes.group(1)) if antes else "",
            depois=sem_acento(depois.group(1)) if depois else "",
            no_tempo=ano and _pista_temporal(texto[: m.start()]),
            no_exercicio=_NO_EXERCICIO.search(texto[: m.start()]) is not None,
            antes_do_ano=texto[: m.start()] if ano else "",
            rotulo=_rotulo_legal(texto[: m.start()]) if tipo == "numero" else "",
            no_nome=tipo == "norma" and _NOME_ABERTO.search(texto[: m.start()]) is not None,
        )
        achados.append((m.start(), m.end(), token))
    sobra.append(texto[ultimo:])
    return achados, any(ch.isdigit() for ch in "".join(sobra))


# Na citação que a gramática não conhece ("arts. 3º e 4º do Convênio ICMS nº 12/2020"), o número é
# nome, e quem diz de quê é o rótulo de antes. O do "nº" é a palavra que ele numera.
_ROTULOS_LEGAIS = (
    ("art", re.compile(r"\bart(?:s?\.|igos?)\s*\Z", re.IGNORECASE)),
    ("§", re.compile(r"(?:§|\bpar[áa]grafo)\s*\Z", re.IGNORECASE)),
)
_NUMERO_DE = re.compile(r"(?:(\w+)\W{1,3})?\bn[\u00ba\u00b0]\s*\Z", re.IGNORECASE)


def _rotulo_legal(antes: str) -> str:
    normal = unicodedata.normalize("NFC", antes[-40:])  # o rótulo está logo antes
    if numera := _NUMERO_DE.search(normal):
        return f"{sem_acento(numera.group(1) or '')} nº"
    return next((nome for nome, forma in _ROTULOS_LEGAIS if forma.search(normal)), "")


def _normalizar(tipo: TipoToken, bruto: str) -> str:
    valor = re.sub(r"\s+", "", bruto).replace("\u2212", "-")
    if tipo == "dinheiro" and "-" in valor:
        valor = "-" + valor.replace("-", "")
    return valor


_MARCADOR = re.compile(r"\{F(\d{1,3})\.v(\d{1,2})\}")


def _valores(texto: str) -> Iterator[re.Match[str]]:
    """Os trechos do fato que têm marcador, na ordem: números, datas e R$, nunca os códigos."""
    return (m for m in _TOKEN.finditer(texto) if m.group("codigo") is None)


def valores_do_fato(texto: str) -> list[str]:
    """Os números, datas e valores em R$ do fato, na ordem: `{Fn.v1}` é o primeiro. O valor é
    o trecho exato do fato (o que vai para a frase no lugar do marcador)."""
    return [m.group(0).strip() for m in _valores(texto)]


def _com_marcadores(texto: str, n: int) -> str:
    """O fato n como o modelo o lê: cada valor já trocado pelo seu marcador. Com os algarismos
    à vista, o modelo às vezes os copiava, e a frase reprovava (#209)."""
    partes: list[str] = []
    ultimo = 0
    for v, m in enumerate(_valores(texto), start=1):
        partes += [texto[ultimo : m.end() - len(m.group(0).lstrip())], f"{{F{n}.v{v}}}"]
        ultimo = m.end()
    return "".join([*partes, texto[ultimo:]])


def _token_do_valor(
    do_texto: Sequence[tuple[int, int, Token]], inicio: int, fim: int
) -> Token | None:
    """O token do texto FINAL que contém o valor inserido. Sinal ou unidade digitados em volta
    do marcador ("-{F1.v1}", "{F1.v3}%") mudam o token, que deixa de ser o do fato."""
    cobrem = [t for a, b, t in do_texto if a < fim and b > inicio]
    if len(cobrem) != 1:
        return None
    return cobrem[0]


def conferir_frase(afirmacao: AfirmacaoGerada, fatos: Sequence[ClaimOut]) -> Conferida:
    """Camada 1 da frase: troca os marcadores pelos valores dos fatos e confere. Mensagens
    neutras, sem valores."""

    def reprovada(*problemas: str) -> Conferida:
        return Conferida(afirmacao, afirmacao.texto, tuple(afirmacao.fatos), problemas)

    # O juiz, quem lê e todas as conferências veem a mesma frase. O espaço é um só: com dois, uma
    # leitura separava da norma o "inciso II" que a outra juntava (Coruja no #255). E sai o "Também"
    # do começo, que se liga a uma frase que pode não ficar.
    escrito = " ".join(unicodedata.normalize("NFC", afirmacao.texto).split())
    bruto = sem_conectivo_inicial(escrito)
    if not 1 <= len(bruto) <= MAX_FRASE:
        return reprovada("frase vazia ou longa demais")
    if any(not 1 <= i <= len(fatos) for i in afirmacao.fatos):
        return reprovada("aponta fato inexistente")
    cache: dict[int, list[Token]] = {}

    def do_fato(n: int) -> list[Token]:
        """Tokens do fato n (1-based), calculados uma vez por frase e só para os citados."""
        if n not in cache:
            cache[n] = tokens(fatos[n - 1].texto)[0]
        return cache[n]

    partes: list[str] = []
    marcados: list[tuple[int, int, int]] = []  # (fato, início, fim) do valor no texto final
    ultimo = 0
    tamanho = 0
    for m in _MARCADOR.finditer(bruto):
        if _UNIDADE_DEPOIS.match(sem_acento(bruto[m.end() :])) or _UNIDADE_ANTES.search(
            bruto[: m.start()]
        ):
            return reprovada(
                "grandeza ou unidade junto do marcador: quem formata o valor é o código"
            )
        n, v = int(m.group(1)), int(m.group(2))
        valores = valores_do_fato(fatos[n - 1].texto) if 1 <= n <= len(fatos) else []
        if not 1 <= v <= len(valores):
            return reprovada("marcador inexistente")
        trecho = bruto[ultimo : m.start()]
        partes.append(trecho)
        tamanho += len(trecho)
        valor = valores[v - 1]
        marcados.append((n, tamanho, tamanho + len(valor)))
        partes.append(valor)
        tamanho += len(valor)
        ultimo = m.end()
    partes.append(bruto[ultimo:])
    texto = "".join(partes)
    citados = tuple(dict.fromkeys((*afirmacao.fatos, *(n for n, _, _ in marcados))))

    problemas: list[str] = []
    if len(texto) > MAX_FRASE:
        problemas.append("frase vazia ou longa demais")
    if pseudonimizar_texto(texto, _CHAVE_DETECCAO).count("<cpf:") > 0:
        problemas.append("dado pessoal na frase")
    if any(unicodedata.category(c)[0] in "CM" for c in bruto):  # "De\u200bcreto"
        problemas.append("caractere que não se vê")
    if _tem_numero_por_extenso(bruto):
        problemas.append("número por extenso, que não dá para conferir")
    do_modelo, sobrou = tokens(_MARCADOR.sub(" ", bruto))
    if sobrou or any(t.tipo != "codigo" for t in do_modelo):
        problemas.append("algarismo escrito pelo modelo: número só pelo marcador do fato")
    problemas += _codigos_por_trecho(texto, marcados, citados, do_fato)
    problemas += _sozinha(texto, marcados, citados, fatos)
    do_texto, _ = _tokens_com_posicao(texto)
    for n, inicio, fim in marcados:
        token = _token_do_valor(do_texto, inicio, fim)
        if token is None or not _no_fato(token, do_fato(n)):
            problemas.append("número fora do contexto do fato (a palavra vizinha não é a dele)")
            break
    apontados = " ".join(fatos[n - 1].texto for n in citados)
    if depois := [texto[fim:] for _, fim, t in do_texto if t.no_tempo]:
        if _anos_sem_numero(texto) - _anos_sem_numero(apontados):
            problemas.append("ano ou exercício sem o número dele, numa frase com ano")
        # "Até 2025, o da retenção": o ano retomado sem nome é o de outra coisa.
        if _SEM_NOME.search(_limpo(depois[0])) or not _so_palavras_dos_fatos(depois[0], apontados):
            problemas.append("depois do ano, use só as palavras dos fatos")
    if any(
        m.group(0) not in sem_acento(apontados) for m in ANO_RELATIVO.finditer(sem_acento(texto))
    ):
        problemas.append("ano relativo que o fato não diz (o ano vem do fato, pelo marcador)")
    if _escreve_norma(texto, do_texto, apontados):
        problemas.append(_NORMA_ESCRITA)
    return Conferida(afirmacao, texto, citados, tuple(problemas))


# Separador de trecho: o código e o número de um mesmo trecho falam da mesma coisa. Parênteses
# NÃO separam ("TI-IMOVEL ({F3.v1} itens)": o código qualifica o valor do parêntese).
_TRECHO = re.compile(r"[^;]+")


def _trechos(texto: str) -> list[tuple[int, int]]:
    return [m.span() for m in _TRECHO.finditer(texto)]


def _codigos_por_trecho(
    texto: str,
    marcados: Sequence[tuple[int, int, int]],
    citados: Sequence[int],
    do_fato: Callable[[int], list[Token]],
) -> list[str]:
    """Os códigos de cada TRECHO (entre `;`, com os parênteses dentro) são do fato do número:
    o número de uma linha nunca vai para o código de outra ("CT-001 tem {F2.v1} ativos" com o
    F2 do CT-002). Trecho com números de fatos diferentes é reprovado; trecho sem número só cita
    códigos dos fatos apontados. A norma diz o que é: pode vir de outro fato, se ele também tiver
    o código ("a V15 se fundamenta na {F2.v1} e na {F3.v1}")."""

    def codigos_de(indices: Sequence[int]) -> set[str]:
        return {t.valor for i in indices for t in do_fato(i) if t.tipo == "codigo"}

    problemas: list[str] = []
    for inicio, fim in _trechos(texto):
        codigos = {t.valor for t in tokens(texto[inicio:fim])[0] if t.tipo == "codigo"}
        dele = [(n, texto[a:b]) for n, a, b in marcados if a >= inicio and b <= fim]
        numeros = {n for n, valor in dele if not _CITACAO.fullmatch(valor)}
        fontes: list[Sequence[int]] = [[n] for n, _ in dele] or [citados]
        if len(numeros) > 1:
            problemas.append("frase com número usa os marcadores de um único fato")
        elif any(codigos - codigos_de(f) for f in fontes):
            problemas.append("código fora dos fatos apontados")
    return list(dict.fromkeys(problemas))


# ------------------------------------------------------------------ a frase se entende sozinha
#
# O juiz vê cada frase isolada, e a de cima pode não ficar. Por isso a frase diz sozinha, conferido
# em código, de quem fala: sem isso, "Soma 4 ativos", do 2º do ranking, era lida como do 1º (Coruja
# no #226). O nome do titular e o do tipo valem como o código.

# De quem um fato fala: o item da pendência (o dossiê é o mesmo em todas) ou o primeiro dossiê,
# tipo, verificação ou seção do texto dele. O total de uma lista e o critério do ranking não são
# de ninguém.
_DONO = re.compile(
    r"\b(?:(?:SINT-)?CT-\d{3}|TI-[A-Z0-9]+(?:-[A-Z0-9]+)*|V\d{2}|(?i:se[çc][ãa]o) \d{1,2})\b"
)
_ITEM = re.compile(r"\bo item (“[^”]+”)")
_DOSSIE = re.compile(r"(?:sint-)?ct-\d{3}")
_TITULAR = re.compile(r"CT-\d{3} \(([^()]+)")
_ROTULO = re.compile(r"“([^”]+)”")

_DEPENDENTE = "a frase tem de se entender sozinha: diga de quem ela fala, com sujeito próprio"
_SEM_DONO = "o trecho do número tem de dizer de quem ele é e só falar dele, com as palavras do fato"
_NOME_DE_FORA = "nome fora dos fatos apontados"
_EM_PALAVRAS = "posição ou comparação em palavras: a posição só sai pelo marcador do fato"


def _codigos_de_dono(texto: str) -> set[str]:
    return {sem_acento(m.group(0)) for m in _DONO.finditer(texto)}


def _palavras(texto: str) -> frozenset[str]:
    """As palavras de conteúdo do texto, sem acento e no singular."""
    achadas = re.findall(r"[a-z]{3,}", sem_acento(texto))
    return frozenset(_singular(p) for p in achadas if p not in _SEM_GRANDEZA)


def _nomes_proprios(texto: str) -> list[str]:
    return [sem_acento(p) for p in re.findall(r"\w{3,}", texto) if p[0].isupper()]


@dataclass(frozen=True)
class _Donos:
    """De quem é cada fato da resposta e como a frase pode chamar o dono: pelo código, pelo nome
    do titular do dossiê ou pelo rótulo inteiro do item, do tipo, da seção ou da verificação
    ("contas bancárias ou aplicações financeiras")."""

    por_fato: tuple[str | None, ...]
    textos: dict[str, str]  # tudo o que os fatos dizem do dono
    titulares: dict[str, str]  # palavra do nome, se for de um dossiê só
    rotulos: dict[str, frozenset[str]]
    primeiros: frozenset[str]  # quem está no "1º" do ranking

    @classmethod
    def dos_fatos(cls, fatos: Sequence[ClaimOut]) -> "_Donos":
        por_fato: list[str | None] = []
        textos: dict[str, str] = {}
        titulares: dict[str, set[str]] = {}
        rotulos: dict[str, frozenset[str]] = {}
        primeiros: set[str] = set()
        for fato in fatos:
            item = _ITEM.search(fato.texto)
            achado = item or _DONO.search(fato.texto)
            dono = sem_acento(achado.group(0)) if achado else None
            por_fato.append(dono)
            if dono is None:
                continue
            textos[dono] = f"{textos.get(dono, '')} {fato.texto}"
            if fato.texto.startswith("1\u00ba"):
                primeiros.add(dono)
            if _DOSSIE.fullmatch(dono):
                for palavra in _nomes_proprios(" ".join(_TITULAR.findall(fato.texto))):
                    titulares.setdefault(palavra, set()).add(dono)
            elif rotulo := _ROTULO.search(fato.texto):
                palavras = _palavras(re.sub(r"\([^)]*\)", " ", rotulo.group(1)))
                if palavras:  # vazio estaria contido em qualquer frase
                    rotulos[dono] = palavras
        de_um_so = {p: next(iter(d)) for p, d in titulares.items() if len(d) == 1}
        return cls(tuple(por_fato), textos, de_um_so, rotulos, frozenset(primeiros))

    def fala_de_outro(self, trecho: str, quem: set[str]) -> bool:
        """O trecho nomeia alguém fora de `quem`, ou traz uma palavra que só o rótulo de outro tem
        ("e contas bancárias")? Para aceitar um nome, o rótulo inteiro; para reprovar, uma palavra."""
        sobram = _palavras(trecho) - _palavras(" ".join(self.textos[d] for d in quem))
        em_quantos = Counter(p for r in self.rotulos.values() for p in r)
        return bool((self.nomeados(trecho) & self.todos) - quem) or any(
            em_quantos[p] == 1 for p in sobram
        )

    @property
    def todos(self) -> set[str]:
        return {d for d in self.por_fato if d is not None}

    def por_nome(self, texto: str, fato: str = "", dono: str | None = None) -> set[str]:
        """Quem o texto nomeia sem o código. O rótulo de OUTRO que já está nas palavras do próprio
        fato não conta: a V08 fala de "informes" e "fontes pagadoras" sem falar da V01."""
        palavras, no_fato = _palavras(texto), _palavras(fato)
        return {self.titulares[p] for p in _nomes_proprios(texto) if p in self.titulares} | {
            d for d, r in self.rotulos.items() if r <= palavras and (d == dono or not r <= no_fato)
        }

    def nomeados(self, texto: str, fato: str = "", dono: str | None = None) -> set[str]:
        return _codigos_de_dono(texto) | self.por_nome(texto, fato, dono)

    def antes_do_nome(self, texto: str, quem: set[str]) -> str:
        """O texto até a primeira menção a um de `quem`: pelo código, titular ou rótulo."""
        onde = [m.start() for m in _DONO.finditer(texto) if sem_acento(m.group(0)) in quem]
        rotulos = [r for d in quem if (r := self.rotulos.get(d)) and r <= _palavras(texto)]
        for m in re.finditer(r"\w{3,}", texto):
            palavra = m.group(0)
            if any(self.titulares.get(p) in quem for p in _nomes_proprios(palavra)) or any(
                _palavras(palavra) & r for r in rotulos
            ):
                onde.append(m.start())
                break
        return texto[: min(onde, default=len(texto))]


def _sozinha(
    texto: str,
    marcados: Sequence[tuple[int, int, int]],
    citados: Sequence[int],
    fatos: Sequence[ClaimOut],
) -> list[str]:
    """O que falta para a frase se entender sozinha: sujeito próprio, o dono de cada número e o de
    cada posição dita em palavras."""
    donos = _Donos.dos_fatos(fatos)
    apontados = [fatos[n - 1].texto for n in citados]
    problemas: list[str] = []
    if len(fatos) > 1 and not _comeca_sozinha(texto, apontados, donos):
        problemas.append(_DEPENDENTE)
    if donos.por_nome(texto, " ".join(apontados)) - _codigos_de_dono(" ".join(apontados)):
        problemas.append(_NOME_DE_FORA)
    varios = len(donos.todos) > 1
    ja: set[str] = set()  # quem a frase nomeou nos trechos anteriores
    lidos: list[str] = []  # e esses trechos
    ditos: list[str | None] = []  # os donos dos números já ditos (None: o total da resposta)
    nomes = [m.span() for m in _DONO.finditer(texto)]  # o 11 de "a seção 11" não conta
    for inicio, fim in _trechos(texto):
        trecho = texto[inicio:fim]
        do_trecho = [(n, a, b) for n, a, b in marcados if a >= inicio and b <= fim]
        for n, a, b in do_trecho:
            dono = donos.por_fato[n - 1]
            if dono is not None:
                partes = (texto[inicio:a], texto[a:b], texto[b:fim])
                ok = _numero_do_dono(donos, dono, fatos[n - 1].texto, partes, ja, lidos)
            else:  # o total da resposta não pode soar como de alguém
                ok = not donos.nomeados(trecho) and (
                    not ja or _comeca_sozinha(trecho, apontados, donos)
                )
            if not ok:
                problemas.append(_SEM_DONO)
        no_trecho = donos.nomeados(trecho)
        proprios = [n for n, a, b in do_trecho if not any(x <= a and b <= y for x, y in nomes)]
        com_numero = {d for d in ditos if d is not None}
        if (
            varios
            and not proprios
            and (
                (com_numero and donos.fala_de_outro(trecho, com_numero))
                or ((ditos or not lidos) and _ELIPSE.search(sem_acento(trecho)))
                or _so_nomeia(donos, trecho)
            )
        ):
            problemas.append(_DEPENDENTE)
        ditos += [donos.por_fato[n - 1] for n in proprios]
        ja |= no_trecho
        lidos.append(trecho)
        com_posicao = any(_ORDINAL.fullmatch(texto[a:b]) for _, a, b in do_trecho)
        if _posicao_em_palavras(trecho, no_trecho or ja, com_posicao, apontados, donos):
            problemas.append(_EM_PALAVRAS)
    if varios and not ja and any(donos.por_fato[n - 1] for n in citados):
        problemas.append(_DEPENDENTE)
    return list(dict.fromkeys(problemas))


# Antes do nome do dono, o número é do sujeito que já apareceu ("O total é de 8, e o SINT-CT-006
# aparece"). Vale se nada ali faz de sujeito: "Com score de 5, o...", "Há 6 itens de imóvel",
# "Falta a posição de 31/12 da carteira", "Os 6 itens de imóvel". Lista POSITIVA, lida como está
# escrita, e curta: numa abertura longa já cabe outro sujeito.
_SEM_SUJEITO_ANTES = re.compile(
    r"\W*(?:(?:com|há|são|existem?|faltam?|constam?) (?:\w+ ){0,5}|(?:os|as) )?", re.IGNORECASE
)


# O nome do dono no trecho não basta: em "O SINT-CT-006 lidera; assim como o SINT-CT-002, tem 4
# ativos", os 4 do 002 iam para o 006 (Coruja no #226). Ele tem de ser o SUJEITO, e há mais jeitos
# de comparar ou de falar de outro do que uma lista pega. Então o trecho com número é lido inteiro
# por listas POSITIVAS, como está escrito: palavra que elas e os fatos do dono não têm reprova.
# Antes do nome, só o que o apresenta: "No dossiê", "O total do".
_ATRIBUTO = frozenset({"total", "número", "volume", "valor", "complexidade"})
_APRESENTA = _ATRIBUTO | {
    "o", "a", "os", "as", "no", "na", "nos", "nas", "em", "de", "do", "da", "dos", "das", "para",
    "há", "falta", "faltam",
}  # fmt: skip
# No resto, só o que se diz dele: "ocupa o 2º lugar, com score de". Em "ao lado de um com 4", "e a
# média é de 4" e "4 são do conjunto", o número é de outro. O trecho sem nome ("seu total é de")
# continua com o mesmo sujeito e lê a mesma lista.
_POSSESSIVO = frozenset({"seu", "sua", "seus", "suas"})
_DIZ = _APRESENTA | _POSSESSIVO | {
    "e", "ou", "que", "já", "mas", "com", "pelo", "pela", "ao", "à", "entre", "segundo", "conforme",
    "é", "são", "está", "estão", "fica", "ficam", "ficou", "ocupa", "tem", "têm", "possui",
    "possuem", "soma", "somam", "reúne", "reúnem", "conta", "contam", "traz", "trazem", "registra",
    "registram", "chega", "chegam", "recebe", "recebem", "aparece", "aparecem",
}  # fmt: skip
# Artigo ou possessivo sem nome depois é outro sujeito: "com o que tem 4", "e os seus têm 4".
_SEM_NOME = re.compile(
    rf"\b(?:(?:[nda]|pel)?[ao]s?|à|{'|'.join(_POSSESSIVO)})"
    rf" (?:{'|'.join(sorted(_DIZ - _ATRIBUTO - _POSSESSIVO))})\b",
    re.IGNORECASE,
)
# O que só vale para um tipo de dono: o substantivo que o nomeia e o que se diz dele. "O dossiê
# aparece, e a seção tem 4 ativos" tem outro sujeito.
_EXIGE = frozenset({
    "se", "houve", "houver", "pede", "pedem", "prevê", "exige", "exigem", "exigido", "exigida",
    "exigidos", "exigidas", "precisa", "documento", "documentos", "situação",
})  # fmt: skip
_DO_TIPO: tuple[tuple[str, frozenset[str], frozenset[str]], ...] = (
    (r"(?:sint-)?ct-", frozenset({"dossiê", "contribuinte", "titular"}), frozenset({"lidera"})),
    (r"o item", frozenset({"item", "dossiê"}), _EXIGE),
    (r"ti-", frozenset({"tipo"}), _EXIGE),
    (r"secao", frozenset({"seção"}), frozenset()),
    (
        r"v\d",
        frozenset({"verificação", "regra"}),
        _EXIGE
        | {
            "verifica", "confere", "compara", "considera", "olha", "trata", "sinaliza", "gera",
            "geram", "bate", "batem", "vale", "calcular", "exigência", "aprovação",
            "correspondência", "regra", "verificação", "contribuintes",
        },
    ),
)  # fmt: skip
# O que só vale inteiro: "o dossiê" é o de quem se fala, e "os dossiês" são os de todos; "até" vale
# antes de uma data, e "até 4 ativos" não é o que o fato diz, nem "além de 4" ou "4 por item".
_QUANDO = r"(?:(?:19|20)\d{2}\b|\d{1,2}/\d)"
_LUGAR = re.compile(  # vale também antes do nome: "O 2º lugar é do"
    r"\d+[\u00ba\u00aa\u00b0](?: (?:lugar|posição|colocad[oa]|mais complex[oa]))?(?: é)?"
    r"(?: entre os(?: (?:dossiês|contribuintes|titulares))?(?: mais complexos)?)?"
    r"|\bo (?:dossiê )?mais complexo\b(?: é)?",
    re.IGNORECASE,
)
_FORMULA = re.compile(
    rf"{_LUGAR.pattern}"
    r"|\b(?:(?:no|lidera o) ranking|conforme o caso"
    r"|(?:pelo|no|segundo o|conforme o|por esse) critério)\b"
    r"|\bpor\b(?! (?:cada|item|tipo|dossiê|contribuinte|titular)\b)"
    r"|\b(?:sem|além d[aeo]s?)\b(?! (?:\d|R\$))"
    rf"|\b(?:a partir de|desde|até)(?= (?:{_SUBSTANTIVO_DE_TEMPO} d[eo] )?{_QUANDO})"
    rf"|\b{_SUBSTANTIVO_DE_TEMPO} d[eo]\b",
    re.IGNORECASE,
)
_CONECTIVO = re.compile(r"\W*(?:(?:e|já|mas) )*")
# Antes do nome, a palavra do fato que liga um nome a outro não vale ("igual ao do").
_LIGA = frozenset(["como", "igual", "qual", "quanto", "mesmo", "outro", "contra", "alem"])
# Estes plurais falam de todos: não são a mesma palavra que o singular.
_DE_TODOS = frozenset(["dossies", "contribuintes", "titulares"])


def _limpo(texto: str) -> str:
    """O texto como está escrito, sem os códigos ("no dossiê SINT-CT-002", o nome é tudo)."""
    composto = re.sub(_ESPACO, " ", unicodedata.normalize("NFC", texto))
    return re.sub(rf"(?:\bdossiê )?{_DONO.pattern}", " ", composto)


def _escritas(texto: str, formulas: re.Pattern[str]) -> list[str]:
    """As palavras do texto como estão escritas, sem os códigos, os números e as fórmulas."""
    sem = _TOKEN.sub(" ", formulas.sub(" ", _limpo(texto)))
    return re.findall(r"[^\W\d_]+", sem.lower())


def _normal(palavra: str) -> str:
    sem = sem_acento(palavra)
    return sem if sem in _DE_TODOS else _singular(sem)


# Ao lado de uma norma, o modelo não escreve nenhuma parte dela, nem a espécie certa: em "no Decreto
# nº {F1.v1}", o número é do fato e a espécie não (Coruja no #226). Uma lista das espécies não dá
# conta ("I.N.", "Dec.", "art. 16-A b", "c/c II"). Então a frase inteira é lida por lista POSITIVA:
# as palavras dos fatos apontados, fora das citações deles, e as daqui.
_DA_NORMA = _DIZ.union(
    {
        "base", "legal", "fundamento", "fundamenta", "fundamentam", "fundamentada", "fundamentação",
        "baseia", "baseada", "apoia", "prevista", "também", "como",
    },
    *(ditos for _, _, ditos in _DO_TIPO),
)  # fmt: skip
_NORMA_ESCRITA = (
    "a norma vem inteira no marcador: não escreva a espécie do ato, o artigo nem o nº por sua"
    " conta, e fale dela só com as palavras dos fatos"
)
_ROTULO_DO_NUMERO = re.compile(
    r"(?:\b(?:arts?\.|artigos?|par[áa]grafos?|n[\u00ba\u00b0])|§)\s*(?=\d)", re.IGNORECASE
)
# O que a lista de palavras não vê. Para estas leituras, cada norma do texto vira 1, cada código vira 2
# e cada número vira 0.
_PARTE_SOLTA = re.compile(
    r"\bn[\u00ba\u00b0]"  # "nº", sem o acento, é "no"
    r"|\b[IVXLC]{2,}\b"  # o fato pode ter um "II" solto
    r"|1\W*0|0\W*\bd[aeo] 1"  # "§ 1º, 2." e "no 2 da Lei"
    r"|(?!(?<=0)/0)[^\w\s.,;:()“”\"-]",  # sinal que não é de frase ("§ 1º ⓐ"), fora "12/2020"
    re.IGNORECASE,
)
_LETRA = re.compile(r"(?<![^\W\d_])[^\W\d_](?![^\W\d_])")
_SEGUINTE = re.compile(r" (\d|[^\W\d_]+)")
_ARTIGO_DE = {
    "a": frozenset({"1", "2", "verificação", "regra", "seção", "base", "fundamentação"}),
    "o": frozenset({"1", "contribuinte", "fundamento"}),
}
_JUNTO_DA_NORMA = re.compile(r"1\W*\Z")
_OUTRA_NORMA = re.compile(r" (?:também )?(?:(?:[ao]|n[ao]|pel[ao]|em|por) )?1")
_PEDE_NOME = re.compile(r"\b(?:[nd][ao]|pel[ao]|ao|em|de|por) \Z", re.IGNORECASE)


def _alinea_solta(texto: str, fatos: str) -> bool:
    """Uma letra sozinha é a alínea ("§ 1º, 'a'", "§ 1º ( a )"), a não ser que o que vem depois dela
    mostre que é artigo ou conjunção (Coruja no #255)."""
    for m in _LETRA.finditer(texto):
        antes, letra, depois = texto[: m.start()], m.group(0), texto[m.end() :]
        seguinte = _SEGUINTE.match(depois)
        abre_frase = not antes or antes.endswith(". ")
        if not seguinte or not (abre_frase or (letra.islower() and antes[-1] in " (")):
            return True
        letra, palavra = letra.lower(), seguinte.group(1)
        if letra in _ARTIGO_DE:  # "a V15", "a verificação" ou o par que o fato diz ("o saldo")
            liga = palavra in _ARTIGO_DE[letra] or bool(re.search(rf"\b{letra} {palavra}\b", fatos))
        elif letra == "e" and _JUNTO_DA_NORMA.search(antes):  # "§ 1º, e fundamenta" é a alínea "e"
            liga = _OUTRA_NORMA.match(depois) is not None
        else:
            liga = letra == "é" or (letra == "e" and not re.match(r" d[aeo] 1", depois))
        if not liga or _PEDE_NOME.search(antes):  # "na a da Lei"
            return True
    return False


def _so_palavras_dos_fatos(texto: str, fatos: str) -> bool:
    """A frase com norma e o que vem depois de um ano são lidos por lista POSITIVA: as palavras dos
    fatos apontados e as de `_DA_NORMA`."""
    do_fato = {_normal(p) for p in _escritas(fatos, _FORMULA)}
    return all(p in _DA_NORMA or _normal(p) in do_fato for p in _escritas(texto, _FORMULA))


def _escreve_norma(texto: str, do_texto: Sequence[tuple[int, int, Token]], apontados: str) -> bool:
    """O modelo escreveu parte de uma citação de norma? Sem norma na frase, a espécie tem de estar
    nos fatos apontados: "tem base em lei" vale, "em decreto" não."""

    # Sem as citações, que dariam palavras delas à lista ("III", "redação"); o V00 é um código, que as
    # leituras daqui pulam. Cada uma sai com os limites em que foi lida e comparada com a do fato: o
    # que vier colado nela fica. O rótulo do número solto ("art. 3º do Convênio") já é conferido.
    def sem_citacoes(t: str) -> str:
        return _TOKEN.sub(lambda m: m.group(0) if m.group("norma") is None else "V00", t)

    em_volta, fatos = _ROTULO_DO_NUMERO.sub(" ", sem_citacoes(texto)), sem_citacoes(apontados)
    escritas = palavras_legais(em_volta)
    if not any(t.tipo == "norma" or t.rotulo for _, _, t in do_texto):
        return not escritas <= palavras_legais(apontados)
    marcado = _TOKEN.sub(
        lambda m: "0" if m.group("codigo") is None else "1" if m.group(0) == "V00" else "2",
        em_volta,
    )
    return (
        bool(escritas)
        or _PARTE_SOLTA.search(marcado) is not None
        or _alinea_solta(marcado, fatos)
        or not _so_palavras_dos_fatos(em_volta, fatos)
    )


def _so_apresenta(texto: str, lista: frozenset[str], fatos: str) -> bool:
    """Antes do nome valem a lista e as palavras de conteúdo dos fatos. O "e" liga dois nomes, e só
    vale o do fato ("ativos e passivos")."""
    normal, do_fato = sem_acento(fatos), _palavras(fatos) - _LIGA
    sem_pares = re.sub(
        r"\w+ e \w+", lambda m: " " if sem_acento(m.group(0)) in normal else m.group(0), texto
    )
    return all(p in lista or _normal(p) in do_fato for p in _escritas(sem_pares, _LUGAR))


def _fala_de(texto: str, donos: _Donos, dono: str, apresenta: frozenset[str] = frozenset()) -> bool:
    """O texto fala do dono, e só dele, do começo ao fim? Sem nome, continua com o sujeito de
    antes. O adverbial do começo ("Pelo critério de jurisdições, o") é lido com o resto.
    `apresenta`: o que também pode vir antes do nome."""
    fatos = donos.textos[dono]
    do_fato = {_normal(p) for p in _escritas(fatos, _FORMULA)}
    nomes, ditos = next(
        ((n, d) for tipo, n, d in _DO_TIPO if re.match(tipo, dono)), (frozenset(), frozenset())
    )
    quem = donos.nomeados(texto, fatos, dono)
    antes = donos.antes_do_nome(texto, quem) if quem else ""
    resto = texto[len(antes) :]
    abertura = _CONECTIVO.sub("", unicodedata.normalize("NFC", antes), count=1)
    if _ADVERBIAL.match(abertura.lower()) and (partes := _na_virgula(abertura)):
        adverbial, abertura = partes
        resto = f"{adverbial}, {resto}"
    return (
        _so_apresenta(abertura, _APRESENTA | nomes | apresenta, fatos)
        and _SEM_NOME.search(_limpo(resto)) is None
        and all(
            p in _DIZ or p in ditos or _normal(p) in do_fato for p in _escritas(resto, _FORMULA)
        )
    )


# O trecho SEM número também não pode levar a outro o número do vizinho: em "O 002 tem 4; o 006
# também", os 4 passariam para o 006, e o mesmo em duas frases seguidas. Depois do número, outro
# dono só entra com número próprio (`fala_de_outro`), e o que só se entende pelo que veio antes sai:
# "o SINT-CT-006 também", "o SINT-CT-006 tem", "e o SINT-CT-006", "o SINT-CT-006 está com o total".
_ELIPSE = re.compile(
    r"\b(?:tambem|igualmente|igua(?:l|is)|mesm[ao]s?|tem|possu(?:i|em)|somam?|reunem?|traz(?:em)?"
    r"|registram?|recebem?)\W*\Z"
)
_PREDICADO_INTEIRO = frozenset({"aparece", "aparecem", "há", "falta", "faltam"})


def _so_nomeia(donos: _Donos, trecho: str) -> bool:
    """O trecho nomeia um dono e não diz nada dele?"""
    quem = donos.nomeados(trecho) & donos.todos
    if not quem or _codigos_de_dono(trecho) - quem:  # "TI-IMOVEL aparece em SINT-CT-001"
        return False
    # O rótulo do tipo é nome; o da verificação já diz o que ela faz.
    nomes = {p for p, d in donos.titulares.items() if d in quem}.union(
        *(r for d, r in donos.rotulos.items() if d in quem and not re.match(r"v\d", d))
    )
    fechadas = _DIZ - _PREDICADO_INTEIRO
    palavras = re.findall(r"[^\W\d_]+", _limpo(trecho).lower())
    return all(p in fechadas or _normal(p) in nomes for p in palavras)


def _numero_do_dono(
    donos: _Donos,
    dono: str,
    fato: str,
    partes: tuple[str, str, str],
    ja: set[str],
    lidos: Sequence[str],
) -> bool:
    """O trecho diz que o número é do dono do fato? `partes`: o que vem antes do número no trecho,
    o número e o que vem depois; `lidos`: os trechos anteriores da frase; `ja`: quem eles nomeiam.

    - Antes do número, só o dono: em "SINT-CT-001 tem 6 itens de TI-IMOVEL", os itens de todos os
      dossiês iriam para um. Se o fato só tem um dossiê, o número também é dele.
    - Se a resposta tem vários donos, o trecho nomeia o do número e nenhum outro, e só fala dele.
      O trecho que não nomeia ninguém vale se a frase só falou do dono até ali ("SINT-CT-006
      lidera; seu score...").
    - Se o nome só vem depois do número, nada antes do número pode fazer de sujeito.
    """
    antes, valor, depois = partes
    trecho = antes + valor + depois
    varios = len(donos.todos) > 1
    dossies = {c for c in _codigos_de_dono(fato) if _DOSSIE.fullmatch(c)}
    podem = {dono} | (dossies if len(dossies) == 1 else set())
    nomeados_antes = donos.nomeados(antes + valor, fato, dono)  # "Seção 9": o número é do nome
    nomeados = nomeados_antes | (donos.nomeados(trecho, fato, dono) & donos.todos)
    if not nomeados <= podem:
        return False
    # "Lucros acima de R$ 50 mil" é o nome da V14.
    no_nome = any(valor in valores_do_fato(r) for r in _ROTULO.findall(fato))
    if varios:
        if dono not in (nomeados or ja):
            return False
        if nomeados and dono not in nomeados_antes:
            # "Há 6 itens de imóvel", "6 itens são de imóvel", "O 2º lugar é do SINT-CT-002"
            lugar = valor if _ORDINAL.fullmatch(valor) else ""
            so_dele = _fala_de(antes + valor, donos, dono) and _fala_de(
                lugar + depois, donos, dono, frozenset({"é", "são"})
            )
        else:
            so_dele = all(_fala_de(x, donos, dono) for x in (*([] if nomeados else lidos), trecho))
        if not so_dele:
            return False
    if not nomeados:
        return ja <= podem
    return bool(nomeados_antes) or (
        ja <= podem
        and (
            no_nome
            or _autoexplicativo(valor)
            or _SEM_SUJEITO_ANTES.fullmatch(unicodedata.normalize("NFC", antes)) is not None
        )
    )


# Posição e comparação ditas em palavras, no texto sem acento e em minúsculas: comparar valores é
# do código, nunca do modelo. Listas NEGATIVAS: o que elas não pegam é sentido, e fica com o juiz.
# "Lidera" e "o mais complexo" valem para quem está no "1º" do ranking, e só para ele.
_LIDERANCA = re.compile(
    r"\b(?:lider\w*|encabec\w*|topo|(?:a|na) (?:frente|dianteira)|maior(?:es)?|melhor(?:es)?|mais)\b"
)
_ORDEM = re.compile(
    r"\b(?:a?tras|em seguida|na sequencia|seguid[oa]s? (?:d[aeo]s?|por|pel[ao]s?)|vice(?!-versa)"
    r"|(?<!\bao )(?<!\bpelo )menos|menor(?:es)?|pior(?:es)?|tant[ao]s"
    r"|(?:mesm[ao]s?|igua(?:l|is)) (?:numero|total|quantidade|valor|volume|score|soma)s?"
    r"|(?:numero|total|quantidade|valor|volume|score|soma)s? (?:igua(?:l|is)|(?:cita|di)[td][ao]))\b"
)
_COMPARA = re.compile(r"\b(?:empat\w*|iguala\w*|super\w*|ultrapass\w*)\b")
# Só nas linhas de um ranking: "lucros acima de R$ 50 mil" e "a mesma empresa" são de uma regra.
_ORDEM_NO_RANKING = re.compile(r"\b(?:acima|abaixo|antes|depois|apos|mesm[ao]s?)\b")
_ENTRE_OS_MAIS = re.compile(r"\bentre os (?:dossies )?mais\b")  # "em 2º lugar entre os mais..."
# Quem fala do lugar de alguém no ranking diz qual é, pelo marcador: "abre o ranking" e "aparece no
# início da lista" não se conferem.
_FALA_DO_RANKING = re.compile(r"\b(?:ranking|lista|fila|lugar|posicao|colocac\w+|classificac\w+)\b")


def _posicao_em_palavras(
    trecho: str, de_quem: set[str], com_posicao: bool, apontados: Sequence[str], donos: _Donos
) -> bool:
    normal = sem_acento(trecho)
    if com_posicao:
        normal = _ENTRE_OS_MAIS.sub(" ", normal)
    lidera = len(de_quem) == 1 and de_quem == donos.primeiros  # no empate, ninguém lidera
    compara = _COMPARA.search(normal) is not None
    if any(_ORDINAL.match(f) for f in apontados) and (
        len(de_quem) > 1  # "o 002 perde para o 006", "têm totais próximos"
        or compara
        or _ORDEM_NO_RANKING.search(normal)
        or (de_quem and _FALA_DO_RANKING.search(normal) and not (lidera or com_posicao))
    ):
        return True
    return bool(
        _ORDEM.search(normal)
        or (_LIDERANCA.search(normal) and not lidera)
        or (compara and len(de_quem) > 1)
    )


# O começo que não depende da frase de cima. Lista POSITIVA, lida como está escrita ("dá" não é
# "da"): verbo no começo, qualquer um ("Soma...", "Detém..."), é lido com o sujeito de cima.
_DETERMINANTE = re.compile(
    r"(?:[oa]s?|uma?|uns|umas|cada|tod[oa]s?|nenhuma?|algum(?:as?)?|alguns|qualquer)\b"
)
_SEM_PRECISAR_DE_SUJEITO = re.compile(
    r"(?:(?:não )?(?:há|existem?|faltam?|constam?|bastam?|restam?|cabem?)"
    r"|(?:não )?(?:é|são|foi|foram) (?:exigid|necessári|precis|aceit|obrigatóri)[oa]s?"
    r"|(?:exige|verifica|confere|pede|aceita|compara|declara|considera)m?-se)\b(?!-)"
)
# Depois dele e da vírgula, a oração também começa sozinha: "No exterior, tem..." não serve. Em
# "Com o SINT-CT-002, soma...", o nome não é o sujeito.
_ADVERBIAL = re.compile(
    r"(?:em|n[oa]s?|de|d[oa]s?|por|pel[oa]s?|para|entre|sobre|quanto|conforme|segundo|se|quando"
    r"|aos?|às?|a(?= (?:partir|seguir|princípio|rigor|exemplo)\b)"
    r"|(?:com|sem)(?= (?!sint|v\d)(?:\d|r\$|\w{4})))\b"
)
# Substantivo sem artigo: a 3ª pessoa do verbo nunca termina em "-s", "-ção", "-mento" ou "-dade".
_SUBSTANTIVO = re.compile(
    r"(?!(?:mais|menos|demais|ademais|depois|antes|após|atrás|através|aliás|apenas|jamais|pois"
    r"|eis|juntos|juntas|tais|quais)\b)(?:\w{3,}s\b(?<!mos)(?<!ad[oa]s)(?<!id[oa]s)|\w{3,}(?:ção|são|mento|dade)\b)"
)
# Retoma outra frase. Lista NEGATIVA, no texto sem acento: pegar demais só tira uma frase, e os
# fatos ficam. A primeira vale para o começo; a segunda, para a frase toda.
_RETOMADA = re.compile(
    r"(?:(?:d?entre|para|com|por|sobre|em|sem|de|a|quanto a) )?"
    r"(?:[nd]?(?:ess|est|aquel)[ea]s?|isso|isto|outr[ao]s?|amb[ao]s|tal|tais|seus?|suas?"
    r"|(?:[nda]|pel)?[ao]s? (?:mesm[ao]s?|outr[ao]s?|anterior(?:es)?|(?:\w+ )?seguintes?|seus?|suas?"
    r"|propri[ao]s?|referid[ao]s?|citad[ao]s?|mencionad[ao]s?|respectiv[ao]s?|tal|tais"
    r"|(?:item|bem|tipo|documento) (?:esta|tem|nao|tambem|precisa|exige|aparece)"
    r"|(?:dossies?|titular(?:es)?|contribuintes?)(?! (?:(?:sint-)?ct-|d[aeo]s? |com |mais ))))\b"
)
_RETOMADA_EM_QUALQUER_LUGAR = re.compile(
    r"\b(?:[nd]?el[ea]s?|demais|restantes?|idem|acompanh\w+|repet\w+"
    r"|[nd]?isso|[nd]?isto(?! e\b)|[nd]?aquilo|[nd]?aquel[ea]s?|n?ess[ea]s?(?! criterio)|dess[ea]"
    r"|o mesmo (?:vale|ocorre|acontece|que))\b"
)


def _comeca_sozinha(texto: str, apontados: Sequence[str], donos: _Donos) -> bool:
    """O começo da frase (ou do trecho) tem sujeito próprio, ou não precisa de um?"""
    inicio = sem_conectivo_inicial(re.sub(r"^\W+", "", unicodedata.normalize("NFC", texto)))
    normal = sem_acento(inicio)
    if _RETOMADA.match(normal) or _RETOMADA_EM_QUALQUER_LUGAR.search(normal):
        return False
    escrito = inicio.lower()
    if _ADVERBIAL.match(escrito):
        partes = _na_virgula(inicio)
        if partes is None:
            return not escrito.startswith(("com ", "sem "))  # "Sem escritura."
        return _comeca_sozinha(partes[1], apontados, donos)
    if _TOKEN.match(inicio) or any(
        abre.match(escrito) for abre in (_DETERMINANTE, _SEM_PRECISAR_DE_SUJEITO, _SUBSTANTIVO)
    ):
        return True
    nomes = _nomes_proprios(re.split(r"\W", inicio, maxsplit=1)[0])
    return any(p in donos.titulares for p in nomes) or any(
        _comeca_com_nome_do_fato(inicio, f) for f in apontados
    )


def _na_virgula(texto: str) -> tuple[str, str] | None:
    """O adjunto do começo e a oração. A vírgula de uma citação de norma não os separa ("Conforme a
    Lei nº 9.250/1995, art. 16-A, a V15...")."""
    citacoes = [m.span() for m in _CITACAO.finditer(texto)]
    for m in re.finditer(", ", texto):
        if not any(a <= m.start() < b for a, b in citacoes):
            return texto[: m.start()], texto[m.end() :]
    return None


# Uma palavra e a seguinte, se só um espaço as separa.
_PAR = re.compile(r"\b(\w+)(?=(?: (\w+))?)")
_PODE_SER_VERBO = re.compile(r"[aeiu]m?\Z")


def _comeca_com_nome_do_fato(inicio: str, fato: str) -> bool:
    """O começo é um nome do fato (o que lá começa por maiúscula), nas duas primeiras palavras:
    "Conta bancária" é o tipo, "Conta com" não. O nome de uma palavra só ("Imóvel") vale se não
    puder ser um verbo."""
    comeco = _PAR.match(inicio)
    if comeco is None:
        return False
    nomes = {_par(m) for m in _PAR.finditer(fato) if m.group(1)[0].isupper()}
    primeira, segunda = _par(comeco)
    if segunda and (primeira, segunda) in nomes:
        return True
    return (primeira, "") in nomes and not (segunda and _PODE_SER_VERBO.search(primeira))


def _par(m: re.Match[str]) -> tuple[str, str]:
    return _singular(sem_acento(m.group(1))), _singular(sem_acento(m.group(2) or ""))


def checar_camada_1(afirmacao: AfirmacaoGerada, fatos: Sequence[ClaimOut]) -> list[str]:
    """Problemas determinísticos da frase (vazio = passou)."""
    return list(conferir_frase(afirmacao, fatos).problemas)


# Palavras que não dizem a grandeza de um número ("em 5", "tem 7", "são 3"): antes do número,
# só uma palavra de conteúdo conta ("Seção 1"); depois dele vale qualquer uma ("5 dossiês").
_SEM_GRANDEZA = frozenset(
    [
        "a",
        "o",
        "as",
        "os",
        "e",
        "em",
        "de",
        "do",
        "da",
        "dos",
        "das",
        "no",
        "na",
        "nos",
        "nas",
        "ao",
        "aos",
        "com",
        "por",
        "para",
        "pelo",
        "pela",
        "pelos",
        "pelas",
        "tem",
        "tinha",
        "ha",
        "sao",
        "foram",
        "foi",
        "era",
        "eram",
        "e",
        "sendo",
        "um",
        "uma",
        "uns",
        "umas",
        "entre",
        "ate",
        "sobre",
        "que",
        "se",
        "ou",
        "nem",
        "mais",
        "menos",
        "cerca",
        "apenas",
        "so",
        "total",
        "todos",
        "todas",
        "cada",
    ]
)


_ANO = re.compile(r"(?:19|20)\d{2}")
# Pistas temporais, como se escrevem (com ou sem o acento): o marcador de ANO só vale logo depois
# de uma delas. "Ano-calendário 2025" casa por "calendário".
PISTAS_TEMPORAIS = ("em", "no", "ano", "calend[áa]rio", "exerc[íi]cio", "at[ée]", "desde", "entre")
# "De" e "do" não bastam: em "o total de 2025" o ano se lê como quantidade (#206). Contam logo
# depois de um substantivo de tempo ("dezembro de 2025"); o "de", também em "a partir de".
# Só ESPAÇO (o comum e os que não quebram linha) entre as palavras da pista e entre ela e o ano:
# em "um limite por mês — de 2025 —" e "um limite por ano: 2025", o sinal põe o ano no lugar do
# limite (Coruja no #225).
_ESPACO = "[ \u00a0\u202f]+"
_PISTA = re.compile(
    rf"\b(?:{'|'.join(PISTAS_TEMPORAIS)}|a{_ESPACO}partir{_ESPACO}de"
    rf"|{_SUBSTANTIVO_DE_TEMPO}{_ESPACO}d[eo]){_ESPACO}\Z",  # `$` aceitaria um "\n" no fim
    re.IGNORECASE,
)
# O exercício é o ano seguinte ao ano-calendário (#291). O ano dito como exercício no fato só sai
# assim na frase, e o que não é exercício nunca sai com esse nome: nem colado ("exercício 2025"), nem
# de longe ("o exercício é o ano 2025").
_ATE_O_ANO = rf"(?:{_ESPACO}financeiros?)?(?:{_ESPACO}d[eo])?{_ESPACO}"
_NO_EXERCICIO = re.compile(rf"\bexerc[íi]cios?{_ATE_O_ANO}\Z", re.IGNORECASE)
_ANO_SEM_NUMERO = re.compile(
    rf"\b(?:\w+{_ESPACO})?(?:anos?(?!-)|calend[áa]rios?|exerc[íi]cios?)\b(?!{_ATE_O_ANO}{_ANO.pattern}\b)",
    re.IGNORECASE,
)
# Rótulos de ano: depois deles, só ano; nunca uma quantidade ("exercício {F2.v1}" com 6 itens).
ROTULOS_DE_ANO = frozenset({"ano", "calendario", "exercicio"})
_ORDINAL = re.compile(r"\d+[\u00ba\u00aa\u00b0]")


def _pista_temporal(antes: str) -> bool:
    """O texto termina numa pista temporal, separada do ano só por espaço?

    A pista é lida como está escrita: normalizar junta grafias diferentes, e numa lista
    POSITIVA isso cria pista falsa. O ASCII apagava o travessão ("mês — de"), e o NFKD sem
    acento fazia de "№", "nº" e "nó" um "no" (Coruja no #225). O NFC só compõe letra e acento."""
    return _PISTA.search(unicodedata.normalize("NFC", antes)) is not None


def _anos_sem_numero(texto: str) -> set[str]:
    """Com a palavra de antes: "no ano" de "acima de R$ 600 mil no ano" é do fato."""
    return {m.group(0).lower() for m in _ANO_SEM_NUMERO.finditer(texto)}


# O ano é do que vem logo antes dele, na mesma oração. "Lucros apurados até 2025" não é "a DIRPF
# entregue em 2025", "lucros apurados em 2025" nem "impostos, apurados até 2025" (Coruja no #308): a
# frase repete a direção e as palavras do fato, até o nome de que o ano fala.
_FORA_DA_ORACAO = re.compile(rf"(?!{_ESPACO})[^\w-]|(?<!\w)-|-(?!\w)")
_DIRECAO = {"ate": "ate", "desde": "desde", "partir": "desde", "entre": "entre"}
_DIRECOES = frozenset(_DIRECAO.values())
_PREPOSICAO = frozenset({"de", "do", "da", "dos", "das", "em", "no", "na", "nos", "nas", "ao", "aos",
                         "à", "às"})  # fmt: skip
_LIGA_NOMES = _PREPOSICAO | {"sobre", "com", "sem", "por", "pelo", "pela", "pelos", "pelas", "para",
                             "contra"}  # fmt: skip
_SE_PULA = _PREPOSICAO | ROTULOS_DE_ANO | {
    "a", "as", "o", "os", "um", "uma", "uns", "umas", "foi", "foram",
    "seu", "seus", "sua", "suas", "todo", "todos", "toda", "todas",
    "anos", "calendarios", "exercicios", "financeiro", "financeiros",
}  # fmt: skip
_COORDENA = frozenset({"e", "ou", "nem", "mas", "mais", "menos", "como", "quanto", "tanto", "tambem",
                       "ainda", "alem", "inclusive", "incluindo", "seja", "quer", "ora", "junto",
                       "versus", "x", "etc"})  # fmt: skip
# O que, no fato, abre outra oração ou não é nome. Vem com `_SEM_GRANDEZA`, e as duas são classes
# fechadas: conjunções, advérbios, pronomes e verbos auxiliares.
_NAO_E_NOME = re.compile(
    r"mas|porem|quando|porque|pois|como|onde|enquanto|embora|caso|conforme|segundo|cuj[ao]s?"
    r"|nao|nunca|jamais|ja|ainda|somente|tambem|sempre|depois|antes|apos|hoje|entao|assim|\w+mente"
    r"|sem|sob|contra|durante|mediante|perante|exceto|salvo|inclusive|quanto|tanto|tao"
    r"|el[ae]s?|isto|isso|aquilo|(?:est|ess|aquel)[ae]s?|(?:mesm|outr)[ao]s?|qua(?:l|is|isquer|lquer)"
    r"|ser|sera|serao|seja|sejam|sido|estao|estavam?|ter|houve|houver|haver|havia"
    r"|(?:fica|pode|deve)m?|ficou|ficaram|(?:pod|dev)eriam?"
)
_FLEXAO = re.compile(r"(?P<cao>[cs]ao)$|(?P<coes>[cs]oes)$|[ao]s?$")


def _na_oracao(antes: str) -> list[str]:
    """As palavras depois do último corte, como estão escritas: "à" é preposição, e "a", artigo."""
    return re.findall(r"\w+", _FORA_DA_ORACAO.split(antes)[-1])


def _palavras_da_oracao(antes: str) -> list[tuple[str, str]]:
    """Da mais próxima do ano para a mais distante, cada uma com a palavra que vem antes dela."""
    ditas = _na_oracao(antes)
    pares = zip(map(sem_acento, ditas), ["", *ditas], strict=False)
    return [
        (_DIRECAO.get(p, p), anterior) for p, anterior in reversed([*pares]) if p not in _SE_PULA
    ]


def _pode_ser_nome(palavra: str) -> bool:
    if palavra in _SE_PULA:
        return False
    return _de_conteudo(palavra) and _NAO_E_NOME.fullmatch(palavra) is None


def _concordam(uma: str, outra: str) -> bool:
    """Em gênero e número, pelo fim da palavra: "lucros apurados", "retenção apurada"."""

    def flexao(palavra: str) -> str:
        if (m := _FLEXAO.search(palavra)) is None:
            return ""
        return "a" if m["cao"] else "as" if m["coes"] else m[0]

    return flexao(uma) == flexao(outra) != ""


def _de_que_e_o_ano(antes: str) -> list[str]:
    """No fato, a direção e as palavras até o nome de que o ano fala. Vazia se a oração não o diz.

    Em "a posição de custódia em 2025", é o primeiro nome sem preposição antes. Em "os lucros
    acumulados do mês apurados até 2025", é o que concorda com "apurados", e não um adjetivo dele."""
    achadas: list[str] = []
    ultima = antes_dela = ""  # a palavra mais próxima do ano
    for palavra, anterior in _palavras_da_oracao(antes):
        achadas.append(palavra)
        if palavra in _DIRECOES:
            continue
        if not _pode_ser_nome(palavra):
            return []
        if not ultima:
            ultima, antes_dela = palavra, anterior
            continue
        complemento = antes_dela in _PREPOSICAO
        nome = anterior not in _PREPOSICAO if complemento else _concordam(palavra, ultima)
        anterior = sem_acento(anterior)
        if nome and not (_pode_ser_nome(anterior) and _concordam(anterior, palavra)):
            return achadas
    return []


def _ha_outro_dono(antes: list[str], ligada: str, *, complemento: bool) -> bool:
    """Outro nome antes do certo também pode ser o dono do ano? Em "impostos e lucros apurados até
    2025", o ano é dos dois. Em "impostos sobre os lucros apurados até 2025", "apurados" concorda com
    os dois. E "impostos lucros" é uma lista que perdeu o sinal."""
    primeiro = True
    while antes:
        puladas = set[str]()
        while antes and (sem_acento(antes[-1]) in _SE_PULA or antes[-1] in _LIGA_NOMES):
            puladas.add(antes.pop())
        if primeiro and antes and antes[-1] != "é" and sem_acento(antes[-1]) in _COORDENA:
            return True
        # "Confere os lucros", "exigida a posição", "aprovam lucros": outra coisa começa aqui.
        if not (puladas & _LIGA_NOMES or (primeiro and not puladas)):
            return False
        if not antes or not _pode_ser_nome(sem_acento(antes[-1])):
            return False
        if _concordam(sem_acento(antes.pop()), ligada) or (complemento and puladas):
            return True
        primeiro = False
    return False


def _qualifica_o_mesmo(na_frase: str, no_fato: str) -> bool:
    """O ano da frase é do mesmo que o do fato, e só disso? Os dois textos vão até o ano."""
    na_frase, no_fato = (
        " ".join(unicodedata.normalize("NFC", t).lower().split()) for t in (na_frase, no_fato)
    )
    palavras = _palavras_da_oracao(na_frase)
    ditas = [palavra for palavra, _ in palavras]
    if na_frase == no_fato:  # a frase repete o fato, do começo ao ano
        return bool(set(ditas) - _DIRECOES)
    de_que = _de_que_e_o_ano(no_fato)
    n = len(de_que)
    if not de_que or [_singular(p) for p in ditas[:n]] != [_singular(p) for p in de_que]:
        return False
    if len(ditas) == n:  # nada antes do nome: só no começo da frase, e não em "impostos, lucros"
        return _FORA_DA_ORACAO.search(na_frase) is None
    ligada, anterior = next(par for par in palavras if par[0] not in _DIRECOES)
    brutas = _na_oracao(na_frase)
    nome = [i for i, p in enumerate(brutas) if sem_acento(p) not in _SE_PULA][-n]
    return not _ha_outro_dono(brutas[:nome], ligada, complemento=anterior in _PREPOSICAO)


def _tem_numero_por_extenso(texto: str) -> bool:
    """Lista NEGATIVA: aqui normalizar mais só reprova mais, então valem as duas leituras. A
    ASCII apaga a pontuação e perdia "três—e" ("trese"); a outra mantém a pontuação."""
    decomposto = unicodedata.normalize("NFKD", texto)
    com_pontuacao = "".join(c for c in decomposto if unicodedata.category(c) not in ("Mn", "Cf"))
    return any(
        _POR_EXTENSO.search(t) or _tem_posicao_por_extenso(t)
        for t in (com_pontuacao.lower(), sem_acento(texto))
    )


def _tem_posicao_por_extenso(normal: str) -> bool:
    """No texto já sem acento e em minúsculas."""
    for m in _ORDINAL_POR_EXTENSO.finditer(normal):
        antes, depois = normal[: m.start()], normal[m.end() :]
        if (
            m.group(0) == "segundo"
            and _DETERMINANTE_DEPOIS.match(depois)
            and not _ARTIGO_OU_PREPOSICAO_ANTES.search(antes)
        ):
            continue  # "segundo o critério"
        if (
            m.group(0) == "terceiros"
            and _DE_PESSOAS_ANTES.search(antes)
            and not _COLOCACAO_DEPOIS.match(depois)
        ):
            continue  # "bens de terceiros"
        return True
    return False


def _autoexplicativo(valor: str) -> bool:
    """Ordinal ("1º", "2ª"), ano ("2025") e citação de norma dizem o que são: não disputam a
    grandeza com as contagens do fato."""
    return any(forma.fullmatch(valor) for forma in (_ORDINAL, _ANO, _CITACAO))


def _singular(palavra: str) -> str:
    """Forma de comparação da grandeza: "itens" = "item", "dossies" = "dossie", "secoes" =
    "secao". A conferência é do sentido da contagem, não da concordância."""
    for fim, troca in (("ens", "em"), ("oes", "ao"), ("aes", "ao"), ("eis", "el"), ("is", "l")):
        if palavra.endswith(fim) and len(palavra) > len(fim) + 1:
            return palavra[: -len(fim)] + troca
    return palavra[:-1] if palavra.endswith("s") and len(palavra) > 3 else palavra


def _de_conteudo(palavra: str) -> bool:
    """Palavra que pode dizer a grandeza: com letras, sem dígito e fora das funcionais."""
    return bool(palavra) and palavra.isalpha() and palavra not in _SEM_GRANDEZA


def _no_fato(token: Token, do_fato: Sequence[Token]) -> bool:
    """O mesmo valor, do mesmo tipo e da mesma GRANDEZA no fato. A regra existe para o valor
    não trocar de grandeza dentro do fato ("6 itens em 5 dossiês" não vira "5 itens").

    - Citação de norma: é um valor só, e o próprio valor diz o que é. A que faz parte de um nome só
      sai depois da mesma palavra: a seção 7 é da declaração, e não da lei do título dela. No número
      solto de uma citação, o rótulo de antes é o mesmo: o § 1º não vira art. 1º.
    - Ordinal: o próprio valor diz o que é. Ano: também, e sai com as palavras que o ligam no fato.
    - Com palavra de grandeza dos dois lados (logo depois do número), elas têm de ser a mesma
      (singular e plural iguais): "{F2.v2} dossiês" sim, "{F2.v2} itens" não.
    - Uma palavra de conteúdo igual logo antes também vale ("Seção 1"), nunca preposição ou
      verbo ("em 5", "tem 7").
    - Sem palavra de grandeza na frase, vale quando o fato só tem UM número daquele tipo (sem
      contar ordinal e ano): não há com o que trocar ("score ponderado de 5,0000").
    - Data e dinheiro: a mesma palavra vizinha, antes ou depois, como antes.
    """
    depois, antes = _singular(token.depois), _singular(token.antes)
    grandeza_na_frase = _de_conteudo(token.depois)
    do_tipo = [
        t
        for t in do_fato
        if t.tipo == token.tipo and not (t.tipo == "numero" and _autoexplicativo(t.valor))
    ]
    for t in do_fato:
        if t.tipo != token.tipo or t.valor != token.valor or t.rotulo != token.rotulo:
            continue
        if t.no_nome and token.antes != t.antes:
            continue
        if token.rotulo or token.tipo == "norma":
            return True
        if token.tipo == "numero" and _ORDINAL.fullmatch(token.valor):
            return True  # "1º": o próprio valor diz o que é
        if token.tipo == "numero" and _ANO.fullmatch(token.valor):
            # Ano é tempo, nunca quantidade (lista POSITIVA, decisão do Maestro no #197): só
            # logo depois de uma pista temporal, e sem grandeza que o fato não traz depois. E é o ano
            # do que o fato diz.
            conflito = grandeza_na_frase and _singular(t.depois) != depois
            if (
                token.no_tempo
                and not conflito
                and token.no_exercicio == t.no_exercicio
                and _qualifica_o_mesmo(token.antes_do_ano, t.antes_do_ano)
            ):
                return True
            continue
        if token.tipo == "numero" and token.antes in ROTULOS_DE_ANO:
            return False  # quantidade nunca vem depois de "ano", "exercício", "ano-calendário"
        grandeza_no_fato = _de_conteudo(t.depois)
        if grandeza_na_frase and grandeza_no_fato:
            if _singular(t.depois) == depois:
                return True
            continue  # grandezas em conflito: nunca
        if _de_conteudo(token.antes) and _singular(t.antes) == antes:
            return True
        if len(do_tipo) == 1 and not grandeza_na_frase:
            return True
        if token.tipo != "numero" and (
            (token.depois and _singular(t.depois) == depois)
            or (token.antes and _singular(t.antes) == antes)
        ):
            return True
    return False


def _fatos_numerados(fatos: Sequence[ClaimOut]) -> str:
    """Os fatos numerados, com os marcadores no lugar dos valores, e, abaixo de cada um, quanto
    vale cada marcador."""
    linhas = []
    for i, f in enumerate(fatos, start=1):
        linhas.append(f"[F{i}] {_com_marcadores(f.texto, i)}")
        valores = valores_do_fato(f.texto)
        if valores:
            marcadores = "; ".join(f"{{F{i}.v{j}}} = {v}" for j, v in enumerate(valores, start=1))
            linhas.append(f"     valores: {marcadores}")
    return "\n".join(linhas)


def orcamento_tokens(n_fatos: int) -> int:
    """Saída da geração: proporcional aos fatos, com teto."""
    return min(TETO_TOKENS, BASE_TOKENS + POR_FATO_TOKENS * n_fatos)


def modo(n_fatos: int) -> str:
    return MODO_CONJUNTO if n_fatos > LIMITE_ITEM_A_ITEM else MODO_POUCOS


def ha_tempo(restante_s: float) -> bool:
    """Cabem uma geração e o juiz dela."""
    return restante_s >= ORCAMENTO_GERACAO_S + ORCAMENTO_JUIZ_S


async def explicar(
    gateway: LLMGateway,
    *,
    pergunta: str,
    fatos: Sequence[ClaimOut],
    restante_s: Callable[[], float],
    limiar: float,
    pode_chamar: Callable[[], bool] = lambda: True,
) -> ResultadoExplicacao:
    """Gera, verifica e devolve só as frases aprovadas. Nunca levanta: os fatos já estão na tela
    (#198), e uma falha aqui, do provedor ou nossa, só tira a explicação.

    `pode_chamar` é conferido antes de CADA nova chamada depois da primeira (juiz e
    retentativa): se o disjuntor abriu enquanto esta resposta estava em voo, ela para e segue
    só com os fatos, marcada como transitória.
    """
    resultado = ResultadoExplicacao()
    if not ha_tempo(restante_s()):
        resultado.passos.append(omitida("sem_tempo"))
        resultado.transitoria = True
        return resultado
    resultado.prompt_versions = dict(PROMPT_VERSIONS)
    feedback = "(nenhum)"
    with track_usage() as uso:
        try:
            for tentativa in (1, 2):
                resultado.tentativas = tentativa
                rotulo = "frase" if tentativa == 1 else "tentativa 2, frase"
                gerada = await _gerar(gateway, pergunta, fatos, restante_s, feedback)
                inicio = time.perf_counter()
                candidatas, reprovadas = _camada_1(gerada, fatos, resultado, rotulo)
                resultado.camada_1_ms += (time.perf_counter() - inicio) * 1000
                if candidatas and not pode_chamar():
                    _em_pausa(resultado)
                    break
                if candidatas and restante_s() >= ORCAMENTO_JUIZ_S:
                    reprovadas += await _camada_2(
                        gateway, candidatas, fatos, restante_s, limiar, resultado, rotulo
                    )
                elif candidatas:
                    resultado.passos.append(omitida("sem_tempo_juiz"))
                    resultado.transitoria = True
                    break
                sem_tempo = not ha_tempo(restante_s())
                if resultado.claims or not gerada.afirmacoes or tentativa == 2 or sem_tempo:
                    if not resultado.claims and gerada.afirmacoes:
                        motivo: MotivoOmissao = "nenhuma_passou"
                        if tentativa == 1:
                            motivo = "nenhuma_passou_sem_retentativa"
                            # Só o prazo impediu a 2ª tentativa: passageiro (a próxima
                            # pergunta, com prazo cheio, tenta de novo).
                            resultado.transitoria = True
                        resultado.passos.append(omitida(motivo))
                    break
                if not pode_chamar():
                    _em_pausa(resultado)
                    break
                feedback = _feedback(reprovadas, len(fatos))
                resultado.passos.append(
                    VerificationStep(
                        camada=2, regra="explicacao", ok=True,
                        detalhe="retentativa da explicação com o feedback do verificador",
                    )
                )  # fmt: skip
        except LLMTruncatedError:
            # Não é queda do provedor e não passa com a mesma entrada: a decisão de não explicar
            # fica guardada (a espera não se repete), e o disjuntor não conta.
            log.warning("explicacao_cortada", fatos=len(fatos))
            resultado.claims.clear()
            resultado.componentes.clear()
            resultado.passos.append(omitida("cortada"))
            # Com o erro informado, o disjuntor não conta o corte como sucesso: ele nem soma
            # falha nem zera a sequência (só os erros do provedor contam).
            resultado.erro = LLMTruncatedError
        except LLMError as exc:
            log.warning("explicacao_indisponivel", error_type=type(exc).__name__)
            resultado.erro = type(exc)
            resultado.claims.clear()
            resultado.componentes.clear()
            # Texto fixo e estável: o nome da classe do erro vai ao navegador no passo de
            # verificação (#162); o tipo fica no log (error_type) e em resultado.erro.
            resultado.passos.append(omitida("indisponivel"))
            resultado.transitoria = True
        except Exception as exc:
            # Defeito nosso, e não do provedor: o disjuntor não conta falha nem sucesso.
            log.error("explicacao_falhou", exc_info=exc)
            resultado.defeito = True
            resultado.claims.clear()
            resultado.componentes.clear()
            resultado.passos.append(omitida("falha_interna"))
            resultado.transitoria = True
    resultado.usos = list(uso.calls)
    return resultado


# Conectivos de continuação: só fazem sentido depois de outra frase. Lista fechada.
# "Ainda" só como continuação: nas locuções "ainda que", "ainda assim", "ainda mais" e "ainda
# não" ele muda o sentido da frase e fica (revisão do Coruja no #211).
_CONECTIVO_INICIAL = re.compile(
    r"^\s*(?:também|além disso|ainda(?!\s+(?:que|assim|mais|não|nao)\b)|da mesma forma"
    r"|por outro lado)(?:\s*,)?\s+",
    re.IGNORECASE,
)


def sem_conectivo_inicial(texto: str) -> str:
    """A frase sem os conectivos de continuação do começo, com a maiúscula acertada. Muda só o
    início da frase: números, códigos e citações ficam como estão."""
    while (m := _CONECTIVO_INICIAL.match(texto)) and texto[m.end() :].strip():
        resto = texto[m.end() :]
        texto = resto[:1].upper() + resto[1:]
    return texto


def _em_pausa(resultado: ResultadoExplicacao) -> None:
    resultado.passos.append(omitida("em_pausa"))
    resultado.transitoria = True


def _feedback(reprovadas: Sequence[_Reprovada], n_fatos: int) -> str:
    """Para o MODELO (nunca para a trilha): a frase que ele escreveu e o motivo neutro."""
    return "\n".join(
        f"- frase reprovada: {_texto_para_o_modelo(r, n_fatos)}: {r.motivo}" for r in reprovadas
    )


# Só os códigos que existem e têm dígitos: dossiê (CT-001, SINT-CT-001, exatamente 3 dígitos) e
# verificação (V04). "TEL-90000-0000" não é código: os dígitos dele contam.
_CODIGO_PERMITIDO = re.compile(r"\b(?:SINT-)?CT-\d{3}\b|\bV\d{2}\b")
# Segunda barreira, no texto ORIGINAL: 8+ dígitos com um separador qualquer entre eles.
_DIGITOS_LONGOS = re.compile(r"\d(?:\D?\d){7,}")


def _tem_dado_pessoal(texto: str) -> bool:
    """Conservador: CPF, e-mail, número com cara de documento ou 8+ dígitos na frase, contados
    fora dos códigos permitidos e SEM depender da pontuação entre eles (telefone com espaços ao
    redor do hífen, blocos separados por dois espaços...). Na dúvida, não volta ao modelo."""
    fora_dos_codigos = _CODIGO_PERMITIDO.sub(" ", texto)
    return (
        "@" in texto
        or pseudonimizar_texto(texto, _CHAVE_DETECCAO).count("<cpf:") > 0
        or parece_documento(texto)
        or sum(ch.isdigit() for ch in fora_dos_codigos) >= 8
        or _DIGITOS_LONGOS.search(texto) is not None
    )


def _texto_para_o_modelo(reprovada: _Reprovada, n_fatos: int) -> str:
    """A frase volta ao modelo só se não tiver dado pessoal (conferido SEMPRE, qualquer que
    seja o motivo da reprovação) e couber no limite; só os índices de fato válidos vão junto."""
    texto = reprovada.afirmacao.texto
    if len(texto) > MAX_FRASE or _tem_dado_pessoal(texto):
        return "(frase omitida: não pode voltar ao modelo)"
    validos = [i for i in dict.fromkeys(reprovada.afirmacao.fatos) if 1 <= i <= n_fatos]
    return f"{texto!r} (fatos {validos})"


async def _gerar(
    gateway: LLMGateway,
    pergunta: str,
    fatos: Sequence[ClaimOut],
    restante_s: Callable[[], float],
    feedback: str,
) -> ExplicacaoGerada:
    gerado = await gateway.generate_structured(
        prompt=load_prompt(*PROMPT_EXPLICACAO),
        variables={"pergunta": pergunta, "fatos": _fatos_numerados(fatos), "feedback": feedback,
                   "modo": modo(len(fatos))},
        schema=ExplicacaoGerada,
        tier="fast",
        max_output_tokens=orcamento_tokens(len(fatos)),
        timeout_s=max(0.1, restante_s() - ORCAMENTO_JUIZ_S),
        reasoning_effort=ESFORCO_GERACAO,
        cache=False,  # a saída bruta ainda não foi validada: não persiste
    )  # fmt: skip
    return gerado.value


def _camada_1(
    gerada: ExplicacaoGerada, fatos: Sequence[ClaimOut], resultado: ResultadoExplicacao, rotulo: str
) -> tuple[list[Conferida], list[_Reprovada]]:
    if not gerada.afirmacoes:
        resultado.passos.append(omitida("modelo_absteve"))
        return [], []
    aprovadas: list[Conferida] = []
    reprovadas: list[_Reprovada] = []
    for i, afirmacao in enumerate(gerada.afirmacoes):
        conferida = replace(conferir_frase(afirmacao, fatos), ordem=i)
        problemas = "; ".join(conferida.problemas)
        resultado.passos.append(
            VerificationStep(
                camada=1, regra="prosa_valores_e_citacoes", ok=not problemas,
                detalhe=f"{rotulo} {i + 1} da explicação" + (f": {problemas}" if problemas else ""),
            )
        )  # fmt: skip
        if problemas:
            reprovadas.append(_Reprovada(afirmacao, problemas))
        else:
            aprovadas.append(conferida)
    return aprovadas, reprovadas


async def _camada_2(
    gateway: LLMGateway,
    candidatas: Sequence[Conferida],
    fatos: Sequence[ClaimOut],
    restante_s: Callable[[], float],
    limiar: float,
    resultado: ResultadoExplicacao,
    rotulo: str,
) -> list[_Reprovada]:
    reprovadas: list[_Reprovada] = []
    linhas = []
    for i, frase in enumerate(candidatas):
        evidencia = " || ".join(fatos[n - 1].texto for n in frase.fatos)
        linhas.append(f"[{i}] {frase.texto}\n    fatos apontados: {evidencia}")
    julgado = await gateway.generate_structured(
        prompt=load_prompt(*PROMPT_JUIZ),
        variables={"afirmacoes": "\n".join(linhas)},
        schema=Vereditos,
        tier="fast",
        max_output_tokens=300,
        timeout_s=max(0.1, restante_s()),
        reasoning_effort="none",
        cache=False,
    )
    por_indice = {v.indice: v.veredito for v in julgado.value.vereditos}
    for i, frase in enumerate(candidatas):
        decisao = por_indice.get(i, "nao_sustentada")
        apontados = [fatos[n - 1] for n in frase.fatos]
        proposto = any("proposto" in f.sinalizacoes for f in apontados)
        s = S_SUSTENTADA if decisao == "sustentada" else 0.0
        p = P_PROPOSTO if proposto else 1.0
        confianca = round(s * p, 4)
        ok = decisao == "sustentada" and confianca >= limiar
        detalhe = f"{rotulo} {frase.ordem + 1}: {decisao}"
        detalhe += "" if i in por_indice else " (sem veredito)"
        if decisao == "sustentada" and not ok:
            detalhe += f"; confiança {confianca:.2f} abaixo do limiar {limiar:.2f}"
        resultado.passos.append(VerificationStep(camada=2, regra="juiz", ok=ok, detalhe=detalhe))
        if not ok:
            motivo = f"o juiz achou o sentido {decisao.replace('_', ' ')}"
            if decisao == "sustentada":
                motivo = "confiança abaixo do limiar"
            reprovadas.append(_Reprovada(frase.afirmacao, motivo))
            continue
        # Só a frase que fica entra nos componentes do score (o resto não pesa no mínimo).
        prefixo = "" if resultado.tentativas <= 1 else f"t{resultado.tentativas}."
        resultado.componentes[f"{prefixo}e{i}.s"] = s
        resultado.componentes[f"{prefixo}e{i}.p"] = p
        citacoes = [r for f in apontados for r in f.citacoes]
        resultado.claims.append(
            ClaimOut(
                texto=frase.texto, citacoes=list(dict.fromkeys(citacoes)),
                natureza="fato_grafo", origem="llm", confianca=confianca,
                sinalizacoes=["proposto"] if proposto else [],
            )
        )  # fmt: skip
    return reprovadas


# Por que a explicação ficou de fora: CÓDIGO na origem e texto fixo numa tabela só (a
# telemetria do #202 lê o código pelo texto, sem texto livre). Motivo novo = código novo aqui.
MotivoOmissao = Literal[
    "sem_tempo",
    "sem_tempo_juiz",
    "nenhuma_passou_sem_retentativa",
    "nenhuma_passou",
    "cortada",
    "indisponivel",
    "falha_interna",
    "em_pausa",
    "modelo_absteve",
]
TEXTO_OMISSAO: dict[MotivoOmissao, str] = {
    "sem_tempo": "sem tempo no prazo da resposta",
    "sem_tempo_juiz": "sem tempo para o juiz conferir o sentido",
    "nenhuma_passou_sem_retentativa": (
        "nenhuma frase passou na verificação e não havia tempo para uma retentativa"
    ),
    "nenhuma_passou": "nenhuma frase passou na verificação, nem depois da retentativa com o feedback",
    "cortada": "a explicação não coube no limite de tamanho",
    "indisponivel": "serviço de IA indisponível",
    "falha_interna": "falha interna ao gerar a explicação",
    "em_pausa": "serviço de IA em pausa depois de falhas recentes",
    "modelo_absteve": "o modelo se absteve: os fatos não bastavam",
}
PREFIXO_OMISSAO = "explicação omitida: "
# A prosa inteira descartada pelo agente (CPF que escapou da camada 1).
DETALHE_DESCARTADA = "explicação descartada: dado pessoal na prosa gerada"


def omitida(motivo: MotivoOmissao) -> VerificationStep:
    """A explicação ficou de fora; os fatos verificados seguem valendo."""
    return VerificationStep(
        camada=2, regra="explicacao", ok=True,
        detalhe=PREFIXO_OMISSAO + TEXTO_OMISSAO[motivo],
    )  # fmt: skip
