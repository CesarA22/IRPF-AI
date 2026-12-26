"""Rota (a): textos de orientação achados pelo vetor (ADR 0002, seção 5a; #200).

O vetor acha os trechos. O modelo lê inteiros os dispositivos de que eles vieram e só APONTA
dispositivo e linhas; o código mostra o texto literal dessas linhas. Nenhuma palavra, número ou
prazo da resposta é do modelo, e `citacao_literal` confere isso de novo com o nó relido.

- **A nota de similaridade não diz se o texto responde** (medido na #200: 0,83 num texto errado).
  Quem diz são duas leituras separadas do modelo rápido: a seleção escolhe as linhas, e o juiz, que
  só vê a pergunta e a citação pronta, diz de que caso é a regra e se é o perguntado.
- **Proposto nunca embasa, por construção.** Os aprovados e os propostos são lidos em chamadas
  separadas: o proposto não disputa lugar com o aprovado, e sai sinalizado. `rejeitado` em qualquer
  elo (trecho, dispositivo, fonte ou relação) tira o dispositivo já na consulta.
"""

import asyncio
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Final, Literal, LiteralString

from pydantic import BaseModel, Field, JsonValue

from irpf_ai.agents.answer.context import Consultas, ContextItem
from irpf_ai.agents.answer.routes.ferramentas.comum import PROPOSTO, status_efetivo, strs, txt
from irpf_ai.agents.answer.routes.tools import (
    Fato,
    ResultadoFerramenta,
    ValorCitado,
    normalizar,
    plural,
)
from irpf_ai.agents.contract import Natureza, VerificationStep
from irpf_ai.llm import LLMGateway, load_prompt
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
MAX_CITADO = 1200
LACUNA = " [...] "
ANO = 2026
TIMEOUT_EMBEDDING_S, TIMEOUT_SELECAO_S, TIMEOUT_JUIZ_S = 2.0, 4.0, 3.0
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
RETURN d.id AS id, d.referencia AS referencia, d.numero AS numero, d.hierarquia AS hierarquia,
       d.texto AS texto, f.id AS fonte_id, f.titulo AS fonte, f.versao AS versao,
       f.tipo AS tipo_fonte, elos, score, trechos, achados
ORDER BY score DESC, id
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
class Texto:
    """Um dispositivo achado: o que o modelo lê e o que a citação mostra."""

    id: str
    fonte_id: str
    rotulo: str
    referencia: str
    linhas: tuple[str, ...]
    visiveis: tuple[int, ...]
    status: str
    score: float
    natureza: Natureza


@dataclass(frozen=True, slots=True)
class Citacao:
    texto: Texto
    partes: tuple[str, ...]  # cada uma é literal; entre elas, a lacuna
    cortada: bool

    @property
    def frase(self) -> str:
        fim = LACUNA.rstrip() if self.cortada else ""
        return f"{self.texto.rotulo}: “{LACUNA.join(self.partes)}{fim}”"


@dataclass(slots=True)
class ResultadoBusca:
    resultado: ResultadoFerramenta
    passos: list[VerificationStep] = field(default_factory=list)


async def buscar(
    gateway: LLMGateway,
    consultas: Consultas,
    *,
    pergunta: str,
    pseudonimizar: Callable[[str], str],
    restante_s: Callable[[], float],
    pode_chamar: Callable[[], bool] = lambda: True,
) -> ResultadoBusca:
    """Os fatos citados (aprovados primeiro) ou o motivo de não haver. Erro do LLM sobe."""
    segura = pergunta_segura(pergunta, pseudonimizar)
    vetor = await gateway.embed([segura], timeout_s=_prazo(TIMEOUT_EMBEDDING_S, restante_s))
    params = {"vizinhos": VIZINHOS, "score_minimo": SCORE_MINIMO, "ano": ANO}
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
        linhas=[{"dispositivo": t.id, "referencia": t.referencia, "fonte": t.fonte_id,
                 "status": t.status, "score": round(t.score, 4)} for t in lidos],
        refs_por_linha=[[f"Dispositivo:{t.id}", f"Fonte:{t.fonte_id}"] for t in lidos],
        latency_ms=ms,
        derivacao=f"{plural(len(lidos), 'texto lido', 'textos lidos')} pelo modelo, que aponta as "
        "linhas; o código cita",
    )  # fmt: skip

    async def ler(grupo: Sequence[Texto]) -> _Leitura:
        return await _ler_grupo(gateway, segura, grupo, restante_s, pode_chamar)

    leituras = await asyncio.gather(ler(aprovados), ler(propostos))
    fatos = [_fato(c, consulta.ref) for leitura in leituras for c in leitura.citacoes]
    situacoes = {leitura.situacao for leitura in leituras}
    motivo = "os textos que tenho falam do assunto, mas não dão a regra do caso perguntado"
    return ResultadoBusca(
        ResultadoFerramenta(
            ferramenta=NOME, gera_apontamento=False, consultas=[consulta], fatos=fatos,
            vazio_motivo=motivo if not fatos and situacoes & {"responde", "mesmo_assunto"} else None,
        ),
        [p for leitura in leituras for p in leitura.passos],
    )  # fmt: skip


def citacao_literal(
    fatos: Sequence[Fato], itens: Mapping[str, ContextItem]
) -> VerificationStep | None:
    """Camada 1: título e citação estão, palavra por palavra, no nó RELIDO. None: não há citação."""
    erradas: list[str] = []
    conferidas = 0
    for v in (v for f in fatos for v in f.valores if v.unidade == "texto"):
        conferidas += 1
        item = itens.get(v.ref)
        no = txt(item.props.get(v.campo)) if item is not None else ""
        if not v.valor or _espacos(v.valor) not in _espacos(no):
            erradas.append(v.ref)
    if not conferidas:
        return None
    return VerificationStep(
        camada=1, regra="citacao_literal", ok=not erradas, refs=list(dict.fromkeys(erradas)),
        detalhe="cada citação está, palavra por palavra, no texto da fonte" if not erradas
        else "citação que não está no texto da fonte",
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
    restante_s: Callable[[], float],
    pode_chamar: Callable[[], bool],
) -> _Leitura:
    if not textos or not pode_chamar():
        return _Leitura()
    selecao = await gateway.generate_structured(
        prompt=load_prompt(*PROMPT_SELECAO),
        variables={"pergunta": pergunta, "textos": _numerados(textos)},
        schema=Selecao, tier="fast", max_output_tokens=300, reasoning_effort="none",
        timeout_s=_prazo(TIMEOUT_SELECAO_S, restante_s),
        cache=False,  # o manual interno é confidencial, e a escolha ainda não foi conferida
    )  # fmt: skip
    leitura = _Leitura(selecao.value.situacao)
    candidatas = citar(textos, selecao.value.citacoes) if leitura.situacao == "responde" else []
    if not candidatas or not pode_chamar():
        return leitura
    lista = "\n".join(f"[C{i}] {c.frase}" for i, c in enumerate(candidatas, 1))
    juiz = await gateway.generate_structured(
        prompt=load_prompt(*PROMPT_PERTINENCIA),
        variables={"pergunta": pergunta, "citacoes": lista},
        schema=Pareceres, tier="fast", max_output_tokens=400, reasoning_effort="none",
        timeout_s=_prazo(TIMEOUT_JUIZ_S, restante_s), cache=False,
    )  # fmt: skip
    for i, candidata in enumerate(candidatas, 1):
        # Sem parecer, ou com dois que se contradizem, a citação sai.
        pareceres = [p.responde for p in juiz.value.pareceres if p.citacao == i]
        ok = bool(pareceres) and all(pareceres)
        leitura.passos.append(
            VerificationStep(
                camada=2, regra="pertinencia", ok=ok, refs=[f"Dispositivo:{candidata.texto.id}"],
                detalhe="a regra citada é do caso perguntado" if ok
                else "a regra citada é de outro caso: a citação saiu",
            )
        )  # fmt: skip
        if ok:
            leitura.citacoes.append(candidata)
    return leitura


def _prazo(maximo: float, restante_s: Callable[[], float]) -> float:
    return max(0.1, min(maximo, restante_s()))


def _numerados(textos: Sequence[Texto]) -> str:
    partes = []
    for i, t in enumerate(textos, 1):
        partes.append(f"[T{i}] {t.rotulo}")
        anterior = -1
        for n in t.visiveis:
            if n != anterior + 1:
                partes.append("(...)")
            partes.append(f"{n + 1}| {t.linhas[n]}")
            anterior = n
    return "\n".join(partes)


# ---------------------------------------------------------------------- do nó à citação


def _espacos(texto: str) -> str:
    return " ".join(texto.split())


def _texto(linha: Mapping[str, JsonValue]) -> Texto | None:
    natureza = _NATUREZA.get(txt(linha["tipo_fonte"]))
    if natureza is None:
        return None  # fonte que o agente não sabe apresentar: não vira "orientação da Receita"
    referencia, numero = txt(linha["referencia"]), txt(linha["numero"])
    linhas = [_espacos(x) for x in txt(linha["texto"]).split("\n") if x.strip()]
    if linhas and normalizar(linhas[0]) in (
        normalizar(referencia),
        normalizar(f"{numero.zfill(3)} {referencia}"),  # "096 — Como o espólio..."
    ):
        linhas = linhas[1:]  # o título já está no rótulo
    if not linhas:
        return None  # só título: não há o que citar
    if _SIM_NAO.match(linhas[0]):
        linhas[:1] = _FIM_DE_FRASE.split(linhas[0], maxsplit=1)
    edicao = txt(linha["versao"]).split(" (")[0]
    caminho = referencia if numero else " > ".join(strs(linha["hierarquia"])[-2:]) or referencia
    rotulo = f"{txt(linha['fonte'])}" + (f" ({edicao})" if edicao else "")
    rotulo += (f", pergunta {numero}" if numero else "") + f", “{caminho}”"
    score = linha["score"]
    return Texto(
        id=txt(linha["id"]),
        fonte_id=txt(linha["fonte_id"]),
        rotulo=rotulo,
        referencia=referencia,
        linhas=tuple(linhas),
        visiveis=_visiveis(linhas, strs(linha["achados"])),
        status=status_efetivo(*strs(linha["elos"])),
        score=float(score) if isinstance(score, int | float) else 0.0,
        natureza=natureza,
    )


# A resposta que abre com sim ou não: essa frase vira linha própria e vai em toda citação do texto.
# Sem ela, a ressalva sozinha ("no entanto, o doador deve informar...") inverte o sentido.
_SIM_NAO = re.compile(r"(?:sim|não)\b", re.IGNORECASE)
_FIM_DE_FRASE = re.compile(r"(?<=\.)\s+(?=[A-ZÀ-Ú(\u201c])")


def _visiveis(linhas: Sequence[str], achados: Sequence[str]) -> tuple[int, ...]:
    """O dispositivo inteiro, se couber; senão, as linhas dos trechos achados (o melhor antes)."""
    if sum(map(len, linhas)) <= MAX_LIDO:
        return tuple(range(len(linhas)))
    vistas: set[int] = set()
    for achado in achados:
        trecho = _espacos(achado)
        # O pipeline corta o parágrafo longo em fim de frase: o trecho pode ter só parte da linha.
        pedacos = [p for x in achado.split("\n") if len(p := _espacos(x)) >= 40]
        novas = {
            i for i, x in enumerate(linhas) if x in trecho or any(p in x for p in pedacos)
        } - vistas
        if vistas and sum(len(linhas[i]) for i in vistas | novas) > MAX_LIDO:
            break
        vistas |= novas
    for i in sorted(vistas):
        vistas.update(_aberturas(linhas, i))
    return tuple(sorted(vistas))


_MARCAS = (
    ("-", re.compile(r"[-\u2013\u2014\u2022*]\s*\S")),
    ("a", re.compile(r"\(?[a-z]{1,2}\)")),
    ("I", re.compile(r"[IVXLC]+\s*[-\u2013\u2014)]")),
    ("1", re.compile(r"\d{1,3}(?:\.\d{1,2})*\s*(?:[-\u2013\u2014)]|\.\s)")),
)


def _marca(linha: str) -> str | None:
    """O tipo de marcador do item de lista ("- ", "a)", "II -", "3 -"), ou None."""
    return next((nome for nome, padrao in _MARCAS if padrao.match(linha)), None)


def _aberturas(linhas: Sequence[str], i: int) -> list[int]:
    """As linhas que abrem a lista do item `i`, de fora para dentro. Sem elas, "- aulas
    particulares" não diz se é o que se deduz ou o que não se deduz."""
    abrem: list[int] = []
    while (marca := _marca(linhas[i])) is not None:
        acima = (
            k for k in range(i - 1, -1, -1)
            if linhas[k].endswith(":") and _marca(linhas[k]) != marca
            and normalizar(linhas[k]) != "atencao"
        )  # fmt: skip
        if (k := next(acima, None)) is None:
            break
        abrem.insert(0, k)
        i = k
    return abrem


def _abertos(linhas: Sequence[str], i: int) -> list[int]:
    """O que a linha `i` anuncia, se ela termina em dois-pontos: os itens da lista ou, sem lista, a
    linha seguinte."""
    if not linhas[i].endswith(":") or i + 1 == len(linhas):
        return []
    fim = i + 1
    while fim < len(linhas) and _marca(linhas[fim]) is not None:
        fim += 1
    return list(range(i + 1, max(fim, i + 2)))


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
    linhas = texto.linhas
    escolhidas: list[int] = []
    cortada = False
    for de, ate in faixas:
        # O apontado primeiro; depois o que o anuncia (sempre) e o que ele anuncia (se couber).
        for i in (*range(de, ate + 1), *_abertos(linhas, ate)):
            if i in escolhidas:
                continue
            if escolhidas and sum(len(linhas[j]) for j in (*escolhidas, i)) > MAX_CITADO:
                cortada = True
                break
            escolhidas.append(i)
        if de in escolhidas:
            escolhidas += [i for i in _aberturas(linhas, de) if i not in escolhidas]
    if 0 not in escolhidas and _SIM_NAO.match(linhas[0]):
        escolhidas.append(0)
    escolhidas.sort()
    partes = [[linhas[escolhidas[0]]]]
    for anterior, atual in pairwise(escolhidas):
        if atual == anterior + 1:
            partes[-1].append(linhas[atual])
        else:
            partes.append([linhas[atual]])
    return Citacao(texto, tuple(" ".join(p) for p in partes), cortada)


def _fato(citacao: Citacao, consulta: str) -> Fato:
    t = citacao.texto
    ref = f"Dispositivo:{t.id}"

    def literal(valor: str, campo: str) -> ValorCitado:
        return ValorCitado(
            valor=valor, ref=ref, linha=None, campo=campo, unidade="texto", entidade=ref
        )

    return Fato(
        texto=citacao.frase,
        citacoes=[consulta, ref, f"Fonte:{t.fonte_id}"],
        valores=[literal(t.referencia, "referencia"), *(literal(p, "texto") for p in citacao.partes)],
        sinalizacoes=[PROPOSTO] if t.status == PROPOSTO else [],
        s=S_DO_MODELO,
        f=1.0 if t.score >= SCORE_ALTO else 0.8,
        natureza=t.natureza,
    )  # fmt: skip
