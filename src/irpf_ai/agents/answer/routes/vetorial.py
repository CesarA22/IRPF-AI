"""Rota (a): textos de orientação achados pelo vetor (ADR 0002, seção 5a; #200).

O vetor acha os trechos. O modelo lê inteiros os dispositivos de que eles vieram e só APONTA
dispositivo e linhas; o código mostra o texto literal dessas linhas. Nenhuma palavra, número ou
prazo da resposta é do modelo, e `citacao_literal` refaz a citação com o nó relido.

- **A nota de similaridade não diz se o texto responde** (medido na #200: 0,83 num texto errado).
  Quem diz são duas leituras separadas do modelo rápido: a seleção escolhe as linhas, e o juiz, que
  só vê a pergunta e a citação pronta, diz de que caso é a regra e se é o perguntado.
- **Proposto nunca embasa, por construção.** Os aprovados e os propostos são lidos em chamadas
  separadas: o proposto não disputa lugar com o aprovado, e sai sinalizado. `rejeitado` em qualquer
  elo (trecho, dispositivo, fonte ou relação) tira o dispositivo já na consulta.
"""

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Final, Literal, LiteralString

from pydantic import BaseModel, Field, JsonValue

from irpf_ai.agents.answer.context import Consultas, ContextItem
from irpf_ai.agents.answer.routes.aberturas import anunciadas, contexto, governantes
from irpf_ai.agents.answer.routes.ferramentas.comum import (
    PROPOSTO,
    dicts,
    status_efetivo,
    strs,
    txt,
)
from irpf_ai.agents.answer.routes.tools import Fato, ResultadoFerramenta, normalizar, plural
from irpf_ai.agents.contract import Natureza, VerificationStep
from irpf_ai.llm import LLMGateway, LLMUnavailableError, gather_or_cancel, load_prompt
from irpf_ai.pipelines.embeddings import pergunta_segura

NOME: Final = "busca_vetorial"
PROMPT_SELECAO = ("agente.selecao", "v1")
PROMPT_PERTINENCIA = ("agente.pertinencia", "v1")
PROMPT_VERSIONS = dict((PROMPT_SELECAO, PROMPT_PERTINENCIA))

VIZINHOS = 40  # trechos pedidos ao índice: sobra para o filtro e para juntar por dispositivo
MAX_TEXTOS = 6  # dispositivos lidos por chamada: com 8 ou 10 a medida da #200 não acha mais
SCORE_MINIMO = 0.70  # abaixo disso f = 0,5, e nada passaria no limiar
SCORE_ALTO = 0.80
MAX_LIDO = 3000  # caracteres de um dispositivo; do maior, só as linhas dos trechos achados
MAX_CITADO = 1500  # com o contexto: a linha que não cabe com quem a governa não é lida nem citada
LACUNA = " [...] "
# O dos dois prompts e o do Perguntão: na carga, a vigência é por ano-calendário (ADR 0004).
ANO_CALENDARIO = 2025
TIMEOUT_EMBEDDING_S, TIMEOUT_SELECAO_S, TIMEOUT_JUIZ_S = 2.0, 4.0, 3.0
SALDO_MINIMO_S = 0.5  # com menos que isso a chamada não termina: só gastaria
S_DO_MODELO = 0.9  # a escolha é do modelo: vale como prosa sustentada (ADR 0002, seção 6)
_NATUREZA: Mapping[str, Natureza] = {
    "manual_oficial": "orientacao_receita",
    "manual_interno": "interpretacao_escritorio",
}

CYPHER: LiteralString = """
CALL db.index.vector.queryNodes('trecho_embedding', $vizinhos, $vetor) YIELD node AS t, score
WHERE score >= $score_minimo
MATCH (d:Dispositivo)-[:FROM_CHUNK]->(t)
WHERE coalesce(d.ano_inicio, $ano) <= $ano AND coalesce(d.ano_fim, $ano) >= $ano
WITH d, t, score ORDER BY score DESC, t.id
WITH d, max(score) AS score, collect(t.texto) AS achados, collect(t.id) AS trechos
MATCH (d)-[p:PERTENCE_A]->(f:Fonte)
MATCH (d)-[c:FROM_CHUNK]->(parte:Trecho)
OPTIONAL MATCH (parte)-[o:FROM_DOCUMENT]->(g:Fonte)
UNWIND [d.status, p.status, f.status, parte.status, c.status, o.status, g.status] AS elo
WITH d, f, score, achados, trechos, collect(DISTINCT coalesce(elo, 'proposto')) AS elos
WHERE NOT 'rejeitado' IN elos
RETURN d {.id, .referencia, .numero, .hierarquia, .texto} AS dispositivo,
       f {.id, .titulo, .versao, .tipo} AS fonte, elos, score, trechos, achados
ORDER BY score DESC, d.id
"""


class Faixa(BaseModel):
    texto: int
    da_linha: int
    ate_linha: int


Situacao = Literal["responde", "mesmo_assunto", "dados_de_contribuinte", "outro_assunto"]


class Selecao(BaseModel):
    situacao: Situacao
    citacoes: list[Faixa] = Field(max_length=3)


class Parecer(BaseModel):
    citacao: int
    # Antes do veredito de propósito: nomear o caso é o que separa o espólio da declaração comum.
    caso_da_regra: str
    responde: bool


class Pareceres(BaseModel):
    pareceres: list[Parecer]


@dataclass(frozen=True, slots=True)
class Corpo:
    """O que o dispositivo mostra. Sai igual da busca e da releitura, se nada mudou no grafo."""

    rotulo: str
    linhas: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Texto:
    """Um dispositivo achado: o que o modelo lê e o que a citação mostra."""

    ref: str
    ref_fonte: str
    referencia: str
    corpo: Corpo
    pais: tuple[int | None, ...]  # quem governa cada linha
    visiveis: tuple[int, ...]
    status: str
    score: float
    natureza: Natureza


@dataclass(frozen=True, slots=True)
class Citacao:
    texto: Texto
    linhas: tuple[int, ...]
    cortada: bool

    @property
    def frase(self) -> str:
        corpo = self.texto.corpo
        partes = corpo.linhas[self.linhas[0]]
        for anterior, atual in pairwise(self.linhas):
            partes += (" " if atual == anterior + 1 else LACUNA) + corpo.linhas[atual]
        return f"{corpo.rotulo}: “{partes}{LACUNA.rstrip() if self.cortada else ''}”"


@dataclass(slots=True)
class ResultadoBusca:
    resultado: ResultadoFerramenta
    citacoes: list[Citacao]  # uma por fato, na mesma ordem
    passos: list[VerificationStep]


async def buscar(
    gateway: LLMGateway,
    consultas: Consultas,
    *,
    pergunta: str,
    pseudonimizar: Callable[[str], str],
    restante_s: Callable[[], float],
    pode_chamar: Callable[[], bool] = lambda: True,
) -> ResultadoBusca:
    """Os fatos citados (aprovados primeiro) ou o motivo de não haver.

    Erro do LLM sobe, e nenhuma chamada fica viva depois dele. `prazo` é a guarda de toda chamada
    paga: com o disjuntor aberto (`LLMUnavailableError`) ou sem saldo (`TimeoutError`), ela nem
    começa."""

    def prazo(maximo: float) -> float:
        if not pode_chamar():
            msg = "o disjuntor abriu"
            raise LLMUnavailableError(msg)
        if (saldo := restante_s()) < SALDO_MINIMO_S:
            msg = "sem tempo para outra chamada"
            raise TimeoutError(msg)
        return min(maximo, saldo)

    segura = pergunta_segura(pergunta, pseudonimizar)
    vetor = await gateway.embed([segura], timeout_s=prazo(TIMEOUT_EMBEDDING_S))
    params = {"vizinhos": VIZINHOS, "score_minimo": SCORE_MINIMO, "ano": ANO_CALENDARIO}
    linhas, ms = await consultas.ler(CYPHER, {**params, "vetor": vetor.vectors[0]})
    textos = [t for r in linhas if (t := _texto(r)) is not None]
    aprovados = [t for t in textos if t.status != PROPOSTO][:MAX_TEXTOS]
    # Só o proposto que a busca pôs entre os mais próximos: longe disso não é pista de nada.
    propostos = [t for t in textos[:MAX_TEXTOS] if t.status == PROPOSTO]
    lidos = [*aprovados, *propostos]
    consulta = consultas.registrar(
        rota="vetorial",
        ferramenta=NOME,
        cypher=CYPHER,
        params={**params, "vetor": f"a pergunta em {vetor.dimensions} dimensões"},
        linhas=[{"dispositivo": t.ref, "referencia": t.referencia, "fonte": t.ref_fonte,
                 "status": t.status, "score": round(t.score, 4)} for t in lidos],
        refs_por_linha=[[t.ref, t.ref_fonte] for t in lidos],
        latency_ms=ms,
        derivacao=f"{plural(len(lidos), 'texto lido', 'textos lidos')} pelo modelo, que aponta as "
        "linhas; o código cita",
    )  # fmt: skip
    leituras = await gather_or_cancel(
        [_ler_grupo(gateway, segura, grupo, prazo) for grupo in (aprovados, propostos)]
    )
    citacoes = [c for leitura in leituras for c in leitura.citacoes]
    fatos = [_fato(c, consulta.ref) for c in citacoes]
    situacoes = {leitura.situacao for leitura in leituras}
    motivo = "os textos que tenho falam do assunto, mas não dão a regra do caso perguntado"
    return ResultadoBusca(
        ResultadoFerramenta(
            ferramenta=NOME, gera_apontamento=False, consultas=[consulta], fatos=fatos,
            vazio_motivo=motivo if not fatos and situacoes & {"responde", "mesmo_assunto"} else None,
        ),
        citacoes,
        [p for leitura in leituras for p in leitura.passos],
    )  # fmt: skip


def citacao_literal(
    busca: ResultadoBusca, itens: Mapping[str, ContextItem]
) -> VerificationStep | None:
    """Camada 1: o dispositivo e a fonte relidos dão o mesmo rótulo e as mesmas linhas que o modelo
    leu, e a citação refeita com eles é a que a resposta mostra. None: não há citação.

    Vale o texto inteiro: uma linha nova fora da citação também pode mudar a regra."""
    erradas = []
    for fato, citacao in zip(busca.resultado.fatos, busca.citacoes, strict=True):
        no, fonte = itens.get(citacao.texto.ref), itens.get(citacao.texto.ref_fonte)
        relido = _corpo(no.props, fonte.props) if no is not None and fonte is not None else None
        if relido != citacao.texto.corpo or citacao.frase != fato.texto:
            erradas.append(citacao.texto.ref)
    if not busca.citacoes:
        return None
    return VerificationStep(
        camada=1, regra="citacao_literal", ok=not erradas, refs=erradas,
        detalhe="cada citação é, palavra por palavra, o texto da fonte" if not erradas
        else "citação diferente do texto da fonte",
    )  # fmt: skip


# ---------------------------------------------------------------------- leitura pelo modelo


@dataclass(slots=True)
class _Leitura:
    situacao: Situacao | None = None  # None: não havia texto para ler
    citacoes: list[Citacao] = field(default_factory=list)
    passos: list[VerificationStep] = field(default_factory=list)


async def _ler_grupo(
    gateway: LLMGateway,
    pergunta: str,
    textos: Sequence[Texto],
    prazo: Callable[[float], float],
) -> _Leitura:
    if not textos:
        return _Leitura()
    selecao = await gateway.generate_structured(
        prompt=load_prompt(*PROMPT_SELECAO),
        variables={"pergunta": pergunta, "textos": _numerados(textos)},
        schema=Selecao, tier="fast", max_output_tokens=300, reasoning_effort="none",
        timeout_s=prazo(TIMEOUT_SELECAO_S),
        cache=False,  # o manual interno é confidencial, e a escolha ainda não foi conferida
    )  # fmt: skip
    leitura = _Leitura(selecao.value.situacao)
    candidatas = citar(textos, selecao.value.citacoes) if leitura.situacao == "responde" else []
    if not candidatas:
        return leitura
    lista = "\n".join(f"[C{i}] {c.frase}" for i, c in enumerate(candidatas, 1))
    juiz = await gateway.generate_structured(
        prompt=load_prompt(*PROMPT_PERTINENCIA),
        variables={"pergunta": pergunta, "citacoes": lista},
        schema=Pareceres, tier="fast", max_output_tokens=400, reasoning_effort="none",
        timeout_s=prazo(TIMEOUT_JUIZ_S), cache=False,
    )  # fmt: skip
    for i, candidata in enumerate(candidatas, 1):
        # Sem parecer, ou com dois que se contradizem, a citação sai.
        pareceres = [p.responde for p in juiz.value.pareceres if p.citacao == i]
        ok = bool(pareceres) and all(pareceres)
        leitura.passos.append(
            VerificationStep(
                camada=2, regra="pertinencia", ok=ok, refs=[candidata.texto.ref],
                detalhe="a regra citada é do caso perguntado" if ok
                else "a regra citada é de outro caso: a citação saiu",
            )
        )  # fmt: skip
        if ok:
            leitura.citacoes.append(candidata)
    return leitura


def _numerados(textos: Sequence[Texto]) -> str:
    partes = []
    for i, t in enumerate(textos, 1):
        partes.append(f"[T{i}] {t.corpo.rotulo}")
        anterior = -1
        for n in t.visiveis:
            if n != anterior + 1:
                partes.append("(...)")
            partes.append(f"{n + 1}| {t.corpo.linhas[n]}")
            anterior = n
    return "\n".join(partes)


# ---------------------------------------------------------------------- do nó à citação


def _espacos(texto: str) -> str:
    return " ".join(texto.split())


# A resposta que abre com sim ou não: essa frase vira linha própria e governa o texto todo. Sem ela,
# a ressalva sozinha ("no entanto, o doador deve informar...") inverte o sentido.
_SIM_NAO = re.compile(r"(?:sim|não)\b", re.IGNORECASE)
_FIM_DE_FRASE = re.compile(r"(?<=\.)\s+(?=[A-ZÀ-Ú(\u201c])")


def _corpo(no: Mapping[str, JsonValue], fonte: Mapping[str, JsonValue]) -> Corpo | None:
    """O rótulo e as linhas do dispositivo, das propriedades dele e da fonte. None: só há título."""
    referencia, numero = txt(no.get("referencia")), txt(no.get("numero"))
    linhas = [_espacos(x) for x in txt(no.get("texto")).split("\n") if x.strip()]
    if linhas and normalizar(linhas[0]) in (
        normalizar(referencia),
        normalizar(f"{numero.zfill(3)} {referencia}"),  # "096 — Como o espólio..."
    ):
        linhas = linhas[1:]  # o título já está no rótulo
    if not linhas:
        return None
    if _SIM_NAO.match(linhas[0]):
        linhas[:1] = _FIM_DE_FRASE.split(linhas[0], maxsplit=1)
    edicao = txt(fonte.get("versao")).split(" (")[0]
    caminho = referencia if numero else " > ".join(strs(no.get("hierarquia"))[-2:]) or referencia
    rotulo = txt(fonte.get("titulo")) + (f" ({edicao})" if edicao else "")
    rotulo += (f", pergunta {numero}" if numero else "") + f", “{caminho}”"
    return Corpo(rotulo, tuple(linhas))


def _texto(achado: Mapping[str, JsonValue]) -> Texto | None:
    """None: fonte que o agente não sabe apresentar, ou texto sem linha que caiba na citação."""
    no, fonte = dicts([achado["dispositivo"], achado["fonte"]])
    natureza = _NATUREZA.get(txt(fonte.get("tipo")))
    if natureza is None or (corpo := _corpo(no, fonte)) is None:
        return None
    pais = governantes(corpo.linhas)
    if _SIM_NAO.match(corpo.linhas[0]):  # governa o texto todo, mas não é título nem abre lista
        pais = (None, *(0 if pai is None else pai + 1 for pai in governantes(corpo.linhas[1:])))
    if not (visiveis := _visiveis(corpo.linhas, pais, strs(achado["achados"]))):
        return None
    score = achado["score"]
    return Texto(
        ref=f"Dispositivo:{txt(no.get('id'))}",
        ref_fonte=f"Fonte:{txt(fonte.get('id'))}",
        referencia=txt(no.get("referencia")),
        corpo=corpo,
        pais=pais,
        visiveis=visiveis,
        status=status_efetivo(*strs(achado["elos"])),
        score=float(score) if isinstance(score, int | float) else 0.0,
        natureza=natureza,
    )


def _tamanho(linhas: Sequence[str], indices: Iterable[int]) -> int:
    return sum(len(linhas[i]) for i in indices)


def _visiveis(
    linhas: Sequence[str], pais: Sequence[int | None], achados: Sequence[str]
) -> tuple[int, ...]:
    """As linhas que o modelo lê: as que cabem na citação junto de quem as governa. Do dispositivo
    grande, só as dos trechos achados (o melhor antes)."""
    com_contexto = [{i, *contexto(pais, i)} for i in range(len(linhas))]
    citaveis = [
        i for i, grupo in enumerate(com_contexto)
        if len(grupo) == 1 or _tamanho(linhas, grupo) <= MAX_CITADO
    ]  # fmt: skip
    if _tamanho(linhas, range(len(linhas))) <= MAX_LIDO:
        return tuple(citaveis)
    vistas: set[int] = set()
    for achado in achados:
        trecho = _espacos(achado)
        # O pipeline corta o parágrafo longo em fim de frase: o trecho pode ter só parte da linha.
        pedacos = [p for x in achado.split("\n") if len(p := _espacos(x)) >= 40]
        novas = vistas.union(*(
            com_contexto[i] for i in citaveis
            if linhas[i] in trecho or any(p in linhas[i] for p in pedacos)
        ))  # fmt: skip
        if vistas and _tamanho(linhas, novas) > MAX_LIDO:
            break
        vistas = novas
    return tuple(sorted(vistas))


def citar(textos: Sequence[Texto], faixas: Sequence[Faixa]) -> list[Citacao]:
    """As linhas apontadas, uma citação por dispositivo. Faixa que não existe é descartada."""
    por_texto: dict[int, list[tuple[int, int]]] = {}
    for f in faixas:
        if not 1 <= f.texto <= len(textos):
            continue
        visiveis = set(textos[f.texto - 1].visiveis)
        if f.da_linha <= f.ate_linha and visiveis.issuperset(range(f.da_linha - 1, f.ate_linha)):
            por_texto.setdefault(f.texto - 1, []).append((f.da_linha - 1, f.ate_linha - 1))
    return [_citacao(textos[i], faixas_) for i, faixas_ in por_texto.items()]


def _citacao(texto: Texto, faixas: Sequence[tuple[int, int]]) -> Citacao:
    linhas = texto.corpo.linhas
    escolhidas: set[int] = set()
    cortada = False
    for de, ate in faixas:
        for i in (*range(de, ate + 1), *anunciadas(linhas, texto.pais, ate)):
            novas = escolhidas.union((i, *contexto(texto.pais, i)))  # sempre com quem a governa
            if escolhidas and _tamanho(linhas, novas) > MAX_CITADO:
                cortada = True
                break
            escolhidas = novas
    return Citacao(texto, tuple(sorted(escolhidas)), cortada)


def _fato(citacao: Citacao, consulta: str) -> Fato:
    t = citacao.texto
    return Fato(
        texto=citacao.frase,
        citacoes=[consulta, t.ref, t.ref_fonte],
        sinalizacoes=[PROPOSTO] if t.status == PROPOSTO else [],
        s=S_DO_MODELO,
        f=1.0 if t.score >= SCORE_ALTO else 0.8,
        natureza=t.natureza,
    )
