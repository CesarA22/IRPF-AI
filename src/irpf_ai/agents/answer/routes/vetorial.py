"""Rota (a): textos de orientação achados pelo vetor (ADR 0002, seção 5a; #200).

O vetor acha os trechos. O modelo lê os dispositivos de que eles vieram e só APONTA o que responde;
o código mostra o texto literal dele. Nenhuma palavra, número ou prazo da resposta é do modelo, e
`citacao_literal` confere a citação com o grafo relido: o texto, o rótulo e o status de cada elo.

- **O texto é mostrado inteiro ou não é mostrado.** "O prazo é de trinta dias" sem "só para o
  espólio" diz outra coisa, e a condição pode estar em qualquer linha, acima ou abaixo. Por isso a
  citação não é só a linha que responde, e o texto que não cabe inteiro nem chega ao modelo.
- **A nota de similaridade não diz se o texto responde** (medido na #200: 0,83 num texto errado).
  Quem diz são duas leituras separadas do modelo rápido: a seleção escolhe o texto, e o juiz, que só
  vê a pergunta e a citação pronta, diz de que caso é a regra e se é o perguntado.
- **Proposto nunca embasa, por construção.** Os aprovados e os propostos são lidos em chamadas
  separadas: o proposto não disputa lugar com o aprovado, e sai sinalizado. `rejeitado` em qualquer
  elo (trecho, dispositivo, fonte ou relação) tira o dispositivo já na consulta.
- **A mesma pergunta sobre os mesmos textos tem a mesma escolha.** O modelo muda de ideia entre duas
  leituras iguais, até com temperatura 0 (medido na #284). As duas ficam no cache do gateway, com a
  chave pelo que ele leu: a busca, o status e a releitura são sempre os do grafo de agora. A escolha
  vale por `ROTA_VETORIAL_CACHE_TTL_S` ou até alguém limpar (`limpar_escolhas`). Só fica guardada a
  leitura que leva a uma citação: a que termina em abstenção é lida de novo na próxima vez (#335).
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Literal, LiteralString, get_args

from pydantic import BaseModel, Field, JsonValue, field_serializer

from irpf_ai.agents.answer.context import Consultas
from irpf_ai.agents.answer.routes.ferramentas.comum import (
    PROPOSTO,
    dicts,
    status_efetivo,
    strs,
    txt,
)
from irpf_ai.agents.answer.routes.tools import Fato, ResultadoFerramenta, plural
from irpf_ai.agents.contract import Natureza, VerificationStep
from irpf_ai.core.security import resta_cpf_em_claro
from irpf_ai.llm import (
    CachePolicy,
    LLMGateway,
    LLMUnavailableError,
    gather_or_cancel,
    load_prompt,
)
from irpf_ai.pipelines.embeddings import pergunta_segura

NOME: Final = "busca_vetorial"
PROMPT_SELECAO = ("agente.selecao", "v1")
PROMPT_PERTINENCIA = ("agente.pertinencia", "v1")
PROMPT_VERSIONS = dict((PROMPT_SELECAO, PROMPT_PERTINENCIA))
GRUPO_NO_CACHE: Final = "escolha"  # as duas leituras do modelo, no cache do gateway

VIZINHOS = 40  # trechos pedidos ao índice: sobra para o filtro e para juntar por dispositivo
# Uma por texto lido, e só elas valem no schema: com número, o modelo devolvia o da pergunta da
# Receita ("708") no lugar da posição. São 6 textos por leitura: com 8 ou 10 ele não acha mais.
Letra = Literal["A", "B", "C", "D", "E", "F"]
LETRAS: tuple[Letra, ...] = get_args(Letra)
MAX_TEXTOS = len(LETRAS)
SCORE_MINIMO = 0.70  # abaixo disso f = 0,5, e nada passaria no limiar
SCORE_ALTO = 0.80
MAX_CITADO = 5000  # caracteres: 868 dos 896 dispositivos da Receita cabem
# O dos dois prompts e o do Perguntão: na carga, a vigência é por ano-calendário (ADR 0004).
ANO_CALENDARIO = 2025
TIMEOUT_EMBEDDING_S, TIMEOUT_LEITURA_S = 2.0, 4.0
SALDO_MINIMO_S = 0.5  # com menos que isso a chamada não termina: só gastaria
S_DO_MODELO = 0.9  # a escolha é do modelo: vale como prosa sustentada (ADR 0002, seção 6)
_NATUREZA: Mapping[str, Natureza] = {
    "manual_oficial": "orientacao_receita",
    "manual_interno": "interpretacao_escritorio",
}

# Do dispositivo à citação, com o status de cada elo. A busca e a releitura terminam aqui: o que uma
# aceita, a outra também aceita.
_CITAVEL: LiteralString = """
WHERE coalesce(d.ano_inicio, $ano) <= $ano AND coalesce(d.ano_fim, $ano) >= $ano
WITH d, max(score) AS score
MATCH (d)-[p:PERTENCE_A]->(f:Fonte)
MATCH (d)-[c:FROM_CHUNK]->(parte:Trecho)
OPTIONAL MATCH (parte)-[o:FROM_DOCUMENT]->(g:Fonte)
UNWIND [d.status, p.status, f.status, parte.status, c.status, o.status, g.status] AS elo
WITH d, f, score, collect(DISTINCT coalesce(elo, 'proposto')) AS elos
WHERE NOT 'rejeitado' IN elos
RETURN d {.id, .referencia, .numero, .hierarquia, .texto} AS dispositivo,
       f {.id, .titulo, .versao, .tipo} AS fonte, elos, score
ORDER BY score DESC, d.id
"""
CYPHER: LiteralString = f"""
CALL db.index.vector.queryNodes('trecho_embedding', $vizinhos, $vetor) YIELD node AS t, score
WHERE score >= $score_minimo
MATCH (d:Dispositivo)-[:FROM_CHUNK]->(t){_CITAVEL}"""
CYPHER_RELEITURA: LiteralString = f"""
UNWIND $ids AS id MATCH (d:Dispositivo {{id: id}}) WITH d, 1.0 AS score{_CITAVEL}"""


Situacao = Literal["responde", "mesmo_assunto", "dados_de_contribuinte", "outro_assunto"]


class Selecao(BaseModel):
    situacao: Situacao
    textos: list[Letra] = Field(max_length=2)  # os que respondem, o mais direto primeiro


class Parecer(BaseModel):
    citacao: Letra
    # Antes do veredito de propósito: nomear o caso é o que separa o espólio da declaração comum.
    caso_da_regra: str
    responde: bool

    @field_serializer("caso_da_regra")
    def _so_letras_no_cache(self, _: str) -> str:
        """O manual interno é confidencial, e o que o modelo diz dele também. Ninguém relê o campo."""
        return ""


class Pareceres(BaseModel):
    pareceres: list[Parecer]


@dataclass(frozen=True, slots=True)
class Texto:
    """Um dispositivo achado."""

    ref: str
    ref_fonte: str
    referencia: str
    citacao: str  # o que o modelo lê e o que a resposta mostra
    status: str  # `proposto` se algum elo não está aprovado
    natureza: Natureza
    original: str = field(compare=False)  # o texto do nó, que o painel de fontes mostra
    score: float = field(compare=False)  # é da busca: a releitura não tem nota


@dataclass(slots=True)
class ResultadoBusca:
    resultado: ResultadoFerramenta
    citados: list[Texto]  # um por fato, na mesma ordem
    passos: list[VerificationStep]


async def buscar(
    gateway: LLMGateway,
    consultas: Consultas,
    *,
    pergunta: str,
    pseudonimizar: Callable[[str], str],
    restante_s: Callable[[], float],
    cache_ttl_s: int,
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

    def guardar(lidos: Sequence[Texto], se: Callable[[Any], bool] | None) -> CachePolicy:
        # A leitura dos aprovados e a dos propostos têm chaves separadas: o mesmo texto lido como
        # proposto não pode emprestar a recusa guardada quando passa a aprovado (#335). A marca
        # a mais não muda a limpeza, que acha a entrada pelas marcas que ela pede.
        leitura = "leitura:propostos" if se is None else "leitura:aprovados"
        tags = (*marcas(segura, (t.ref for t in lidos)), leitura)
        return CachePolicy(cache_ttl_s, GRUPO_NO_CACHE, tags, guardar_se=se)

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
        derivacao=f"{plural(len(lidos), 'texto lido', 'textos lidos')} pelo modelo, que aponta o que "
        "responde; o código cita",
    )  # fmt: skip
    leituras = await gather_or_cancel(
        # Só o aprovado decide entre resposta e abstenção: a leitura dos propostos fica guardada
        # sempre, para o que sai ao lado da resposta não variar entre repetições (#284, #335).
        [
            _ler_grupo(gateway, segura, aprovados, prazo, guardar, so_o_que_cita=True),
            _ler_grupo(gateway, segura, propostos, prazo, guardar, so_o_que_cita=False),
        ]
    )
    citados = [t for leitura in leituras for t in leitura.citados]
    fatos = [_fato(t, consulta.ref) for t in citados]
    situacoes = {leitura.situacao for leitura in leituras}
    motivo = "os textos que li falam do assunto, mas não dão a regra do caso perguntado"
    return ResultadoBusca(
        ResultadoFerramenta(
            ferramenta=NOME, gera_apontamento=False, consultas=[consulta], fatos=fatos,
            vazio_motivo=motivo if not fatos and situacoes & {"responde", "mesmo_assunto"} else None,
        ),
        citados,
        [p for leitura in leituras for p in leitura.passos],
    )  # fmt: skip


def marcas(pergunta: str | None, refs: Iterable[str]) -> tuple[str, ...]:
    """Do que trata uma leitura guardada: a pergunta que o modelo leu e os textos. A limpeza acha a
    leitura por elas, e no cache só entra o hash de cada uma."""
    da_pergunta = [] if pergunta is None else [f"pergunta:{pergunta}"]
    return (*da_pergunta, *(f"texto:{ref}" for ref in refs))


async def reler(consultas: Consultas, refs: Iterable[str]) -> list[Texto]:
    """Os dispositivos citados, como o grafo os dá agora. O que deixou de ser citável não volta. O
    agente relê antes de responder, e o link público, a cada leitura (`api/publico.py`)."""
    ids = [ref.removeprefix("Dispositivo:") for ref in refs]
    linhas, _ = await consultas.ler(CYPHER_RELEITURA, {"ids": ids, "ano": ANO_CALENDARIO})
    return [t for r in linhas if (t := _texto(r)) is not None]


def citacao_literal(busca: ResultadoBusca, relidos: Sequence[Texto]) -> VerificationStep:
    """Camada 1: o que a resposta mostra é, palavra por palavra, o que o grafo relido daria, com a
    mesma fonte e o mesmo status. O modelo leva segundos para ler, e o escritório pode rejeitar o
    dispositivo, a fonte, um trecho ou uma relação nesse meio-tempo."""
    erradas = [
        texto.ref
        for fato, texto in zip(busca.resultado.fatos, busca.citados, strict=True)
        if texto not in relidos or fato.texto != texto.citacao
    ]
    return VerificationStep(
        camada=1, regra="citacao_literal", ok=not erradas, refs=erradas,
        detalhe="cada citação é, palavra por palavra, o texto da fonte" if not erradas
        else "o texto, a fonte ou a aprovação mudou depois da busca",
    )  # fmt: skip


# ---------------------------------------------------------------------- leitura pelo modelo


@dataclass(slots=True)
class _Leitura:
    situacao: Situacao | None = None  # None: não havia texto para ler
    citados: list[Texto] = field(default_factory=list)
    passos: list[VerificationStep] = field(default_factory=list)


async def _ler_grupo(
    gateway: LLMGateway,
    pergunta: str,
    textos: Sequence[Texto],
    prazo: Callable[[float], float],
    guardar: Callable[[Sequence[Texto], Callable[[Any], bool] | None], CachePolicy],
    *,
    so_o_que_cita: bool,
) -> _Leitura:
    """Com `so_o_que_cita`, a leitura que não leva a uma citação não fica guardada (#335)."""
    if not textos:
        return _Leitura()
    selecao = await gateway.generate_structured(
        prompt=load_prompt(*PROMPT_SELECAO),
        variables={"pergunta": pergunta, "textos": _com_letras(textos)},
        schema=Selecao, tier="fast", max_output_tokens=300, reasoning_effort="none",
        temperature=0, timeout_s=prazo(TIMEOUT_LEITURA_S),
        cache=guardar(textos, (lambda s: s.situacao == "responde" and bool(apontados(textos, s.textos)))
                      if so_o_que_cita else None),
    )  # fmt: skip
    leitura = _Leitura(selecao.value.situacao)
    if leitura.situacao != "responde":
        return leitura
    candidatos = apontados(textos, selecao.value.textos)
    if not candidatos:
        return leitura
    juiz = await gateway.generate_structured(
        prompt=load_prompt(*PROMPT_PERTINENCIA),
        variables={"pergunta": pergunta, "citacoes": _com_letras(candidatos)},
        schema=Pareceres, tier="fast", max_output_tokens=400, reasoning_effort="none",
        temperature=0, timeout_s=prazo(TIMEOUT_LEITURA_S),
        cache=guardar(candidatos, (lambda j: any(aceitas(j, len(candidatos))))
                      if so_o_que_cita else None),
    )  # fmt: skip
    for ok, candidato in zip(aceitas(juiz.value, len(candidatos)), candidatos, strict=True):
        leitura.passos.append(
            VerificationStep(
                camada=2, regra="pertinencia", ok=ok, refs=[candidato.ref],
                detalhe="a regra citada é do caso perguntado" if ok
                else "a regra citada é de outro caso: a citação foi descartada",
            )
        )  # fmt: skip
        if ok:
            leitura.citados.append(candidato)
    return leitura


def aceitas(juiz: Pareceres, n: int) -> list[bool]:
    """Uma por citação, na ordem. Sem parecer, ou com dois que se contradizem, ela é descartada."""
    vereditos = [[p.responde for p in juiz.pareceres if p.citacao == letra] for letra in LETRAS[:n]]
    return [bool(v) and all(v) for v in vereditos]


def _com_letras(textos: Sequence[Texto]) -> str:
    """O modelo lê exatamente o que a resposta mostraria."""
    return "\n\n".join(f"[{x}] {t.citacao}" for x, t in zip(LETRAS, textos, strict=False))


def apontados(textos: Sequence[Texto], letras: Sequence[Letra]) -> list[Texto]:
    """Os textos que o modelo apontou, uma vez cada. Letra sem texto não conta."""
    por_letra = dict(zip(LETRAS, textos, strict=False))
    return [por_letra[x] for x in dict.fromkeys(letras) if x in por_letra]


# ---------------------------------------------------------------------- do nó à citação


def _citacao(no: Mapping[str, JsonValue], fonte: Mapping[str, JsonValue]) -> str | None:
    """O rótulo e o texto inteiro do dispositivo. None: só há o título, o texto passa do teto ou tem
    sublista. A carga grava o nível do item no recuo, que a tela não mostra, e sem ele o item muda
    de sentido."""
    referencia, numero = txt(no.get("referencia")), txt(no.get("numero"))
    brutas = [x for x in txt(no.get("texto")).split("\n") if x.strip()]
    if any(x[0].isspace() for x in brutas):
        return None
    linhas = [" ".join(x.split()) for x in brutas]
    # O título já está no rótulo. Só sai a linha idêntica a ele: "-10%" não é o título "10%".
    if linhas and linhas[0] in (referencia, f"{numero.zfill(3)} — {referencia}"):
        linhas = linhas[1:]
    # As quebras são da fonte: sem elas, o fim de uma linha de tabela emenda na seguinte.
    texto = "\n".join(linhas)
    if not 0 < len(texto) <= MAX_CITADO:
        return None
    # Todos os títulos de cima: a pergunta "Qual é o prazo?" pode ser do capítulo do espólio.
    titulos = strs(no.get("hierarquia"))
    if titulos[-1:] != [referencia]:
        titulos.append(referencia)
    edicao = txt(fonte.get("versao")).split(" (")[0]
    rotulo = txt(fonte.get("titulo")) + (f" ({edicao})" if edicao else "")
    rotulo += (f", pergunta {numero}" if numero else "") + f", “{' > '.join(titulos)}”"
    # Com o texto na linha do rótulo a seleção cala mais (medido na #200).
    return f"{rotulo}:\n“{texto}”"


def _texto(achado: Mapping[str, JsonValue]) -> Texto | None:
    """None: fonte que o agente não sabe apresentar, ou texto que não se pode citar. O texto com CPF
    sai aqui, antes de qualquer leitura do modelo: tirar só o CPF mudaria a citação literal."""
    no, fonte = dicts([achado["dispositivo"], achado["fonte"]])
    natureza = _NATUREZA.get(txt(fonte.get("tipo")))
    citacao = _citacao(no, fonte)
    if natureza is None or citacao is None or resta_cpf_em_claro(citacao):
        return None
    score = achado["score"]
    return Texto(
        ref=f"Dispositivo:{txt(no.get('id'))}",
        ref_fonte=f"Fonte:{txt(fonte.get('id'))}",
        referencia=txt(no.get("referencia")),
        citacao=citacao,
        status=status_efetivo(*strs(achado["elos"])),
        natureza=natureza,
        original=txt(no.get("texto")),
        score=float(score) if isinstance(score, int | float) else 0.0,
    )


def _fato(t: Texto, consulta: str) -> Fato:
    return Fato(
        texto=t.citacao,
        citacoes=[consulta, t.ref, t.ref_fonte],
        sinalizacoes=[PROPOSTO] if t.status == PROPOSTO else [],
        s=S_DO_MODELO,
        f=1.0 if t.score >= SCORE_ALTO else 0.8,
        natureza=t.natureza,
    )
