"""Explicação gerada pelo LLM a partir dos fatos já verificados (ADR 0002, seção 6; #13/#14).

O LLM escreve de 1 a 3 frases que ajudam a ler os fatos renderizados pelas ferramentas. Ele não
traz informação nova: só pode citar refs dos fatos e só pode escrever números, valores e códigos
que aparecem, iguais, nos fatos que cita. Verificação em camadas:

1. **Camada 1 (código, sempre):** toda ref citada está nos fatos; todo número, valor em R$ e
   código do texto aparece, igual, no texto dos fatos citados; nenhum CPF em claro.
2. **Camada 2 (juiz, modelo rápido, `reasoning_effort=none`):** o sentido de cada frase decorre
   dos fatos citados (`sustentada` | `parcial` | `nao_sustentada`).
3. **Score:** só fica a frase `sustentada` (s = 0,9). As demais saem, com o motivo na trilha.

A explicação é opcional: sem gateway, sem tempo ou com erro do LLM (inclusive conta sem
crédito), a resposta segue só com os fatos, e a trilha diz por quê. Os fatos nunca dependem
do LLM.
"""

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from irpf_ai.agents.contract import ClaimOut, VerificationStep
from irpf_ai.checks.filtros import sem_acento
from irpf_ai.core.logging import get_logger
from irpf_ai.core.security import pseudonimizar_texto
from irpf_ai.llm import LLMError, LLMGateway, Usage, load_prompt, track_usage

log = get_logger("irpf_ai.agents.answer")

PROMPT_EXPLICACAO = ("agente.explicacao", "v1")
PROMPT_JUIZ = ("agente.juiz", "v1")
PROMPT_VERSIONS = {PROMPT_EXPLICACAO[0]: PROMPT_EXPLICACAO[1], PROMPT_JUIZ[0]: PROMPT_JUIZ[1]}

# Orçamento (p95 do ADR 0002, seção 8): sem tempo para gerar E julgar, nem começa.
ORCAMENTO_GERACAO_S = 2.5
ORCAMENTO_JUIZ_S = 1.5
S_SUSTENTADA = 0.9

# Números (inteiros, decimais, valores em R$, ordinais) e códigos que a frase pode citar.
_TOKEN = re.compile(
    r"R\$\s?\d[\d.]*(?:,\d+)?"
    r"|\b(?:SINT-)?CT-\d+\b|\bT[ID]-[A-Z0-9-]+\b|\bV\d{2}\b|\b[A-Z]{2,}-[A-Z0-9-]+\b"
    r"|\d+(?:[.,]\d+)*"
)
# Número por extenso não é conferível token a token: a frase que usar um é reprovada (o prompt
# pede algarismos, como nos fatos). "um/uma" ficam de fora por serem também artigos.
_POR_EXTENSO = re.compile(
    r"\b(?:dois|duas|tres|quatro|cinco|seis|sete|oito|nove|dez|onze|doze|treze|catorze"
    r"|quatorze|quinze|dezesseis|dezessete|dezoito|dezenove|vinte|trinta|quarenta|cinquenta"
    r"|sessenta|setenta|oitenta|noventa|cem|cento|duzent[oa]s|trezent[oa]s|mil|milhao|milhoes"
    r"|bilhao|bilhoes|dezena|dezenas|centena|centenas|dobro|metade|triplo)\b"
)
# Só para DETECTAR CPF na frase (o pseudônimo gerado é descartado).
_CHAVE_DETECCAO = SecretStr("deteccao-de-cpf-pseudonimo-descartado")


class _Modelo(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


# Esquemas de SAÍDA do LLM: sem `default` e sem limite de tamanho em texto, que o modo
# estrito de structured outputs pode recusar. Os limites de texto são conferidos em código.
MAX_FRASE = 600


class AfirmacaoGerada(_Modelo):
    texto: str
    citacoes: list[str] = Field(min_length=1, max_length=10)


class ExplicacaoGerada(_Modelo):
    afirmacoes: list[AfirmacaoGerada] = Field(default_factory=list, max_length=3)
    abstencao: str | None = None


class Veredito(_Modelo):
    indice: int = Field(ge=0)
    veredito: Literal["sustentada", "parcial", "nao_sustentada"]
    justificativa: str


class Vereditos(_Modelo):
    vereditos: list[Veredito]


@dataclass
class ResultadoExplicacao:
    claims: list[ClaimOut] = field(default_factory=list)
    passos: list[VerificationStep] = field(default_factory=list)
    componentes: dict[str, float] = field(default_factory=dict)
    usos: list[Usage] = field(default_factory=list)
    prompt_versions: dict[str, str] = field(default_factory=dict)
    # Omitida por causa passageira (LLM indisponível, sem tempo): a resposta não vai ao cache.
    transitoria: bool = False


def tokens_verificaveis(texto: str) -> list[str]:
    """Números, valores e códigos do texto, como aparecem (sem o espaço depois de `R$`)."""
    return [t.replace("R$ ", "R$") for t in _TOKEN.findall(texto)]


def checar_camada_1(afirmacao: AfirmacaoGerada, fatos: Sequence[ClaimOut]) -> list[str]:
    """Problemas determinísticos da frase (vazio = passou)."""
    problemas = []
    if not 1 <= len(afirmacao.texto.strip()) <= MAX_FRASE:
        problemas.append("frase vazia ou longa demais")
    refs_contexto = {r for f in fatos for r in f.citacoes}
    if fora := [r for r in afirmacao.citacoes if r not in refs_contexto]:
        problemas.append(f"cita ref fora do contexto: {', '.join(fora[:3])}")
    if pseudonimizar_texto(afirmacao.texto, _CHAVE_DETECCAO).count("<cpf:") > 0:
        problemas.append("CPF em claro")
    citados = [f for f in fatos if set(f.citacoes) & set(afirmacao.citacoes)]
    # Igualdade de TOKEN, não de substring: "1" não casa dentro de "10" nem "CT-00" em "CT-001".
    base = set(tokens_verificaveis(" ".join(f.texto for f in citados)))
    if faltando := [t for t in tokens_verificaveis(afirmacao.texto) if t not in base]:
        problemas.append(f"valor ou código fora dos fatos citados: {', '.join(faltando[:3])}")
    if extenso := _POR_EXTENSO.search(sem_acento(afirmacao.texto)):
        problemas.append(f"número por extenso não conferível: {extenso.group(0)}")
    return problemas


def _fatos_numerados(fatos: Sequence[ClaimOut]) -> str:
    return "\n".join(
        f"[F{i + 1}] refs: {', '.join(f.citacoes)} | {f.texto}" for i, f in enumerate(fatos)
    )


async def explicar(
    gateway: LLMGateway,
    *,
    pergunta: str,
    fatos: Sequence[ClaimOut],
    restante_s: Callable[[], float],
) -> ResultadoExplicacao:
    """Gera, verifica e devolve só as frases aprovadas. Nunca levanta exceção do LLM."""
    resultado = ResultadoExplicacao()
    if restante_s() < ORCAMENTO_GERACAO_S + ORCAMENTO_JUIZ_S:
        resultado.passos.append(_omitida("sem tempo no prazo da resposta"))
        resultado.transitoria = True
        return resultado
    resultado.prompt_versions = dict(PROMPT_VERSIONS)
    with track_usage() as uso:
        try:
            gerada = await _gerar(gateway, pergunta, fatos, restante_s)
            candidatas = _camada_1(gerada, fatos, resultado)
            if candidatas and restante_s() >= ORCAMENTO_JUIZ_S:
                await _camada_2(gateway, candidatas, fatos, restante_s, resultado)
            elif candidatas:
                resultado.passos.append(_omitida("sem tempo para o juiz conferir o sentido"))
                resultado.transitoria = True
        except LLMError as exc:
            log.warning("explicacao_indisponivel", error_type=type(exc).__name__)
            resultado.claims.clear()
            resultado.transitoria = True
            resultado.passos.append(_omitida(f"serviço de IA indisponível ({type(exc).__name__})"))
    resultado.usos = list(uso.calls)
    return resultado


async def _gerar(
    gateway: LLMGateway, pergunta: str, fatos: Sequence[ClaimOut], restante_s: Callable[[], float]
) -> ExplicacaoGerada:
    prompt = load_prompt(*PROMPT_EXPLICACAO)
    gerado = await gateway.generate_structured(
        prompt=prompt,
        variables={"pergunta": pergunta, "fatos": _fatos_numerados(fatos)},
        schema=ExplicacaoGerada,
        tier="fast",
        max_output_tokens=600,
        timeout_s=max(0.1, restante_s() - ORCAMENTO_JUIZ_S),
    )
    return gerado.value


def _camada_1(
    gerada: ExplicacaoGerada, fatos: Sequence[ClaimOut], resultado: ResultadoExplicacao
) -> list[AfirmacaoGerada]:
    if not gerada.afirmacoes:
        motivo = gerada.abstencao or "o modelo não encontrou o que explicar nos fatos"
        resultado.passos.append(_omitida(f"o modelo se absteve: {motivo[:200]}"))
        return []
    aprovadas = []
    for i, afirmacao in enumerate(gerada.afirmacoes):
        problemas = checar_camada_1(afirmacao, fatos)
        resultado.passos.append(
            VerificationStep(
                camada=1, regra="prosa_valores_e_citacoes", ok=not problemas,
                detalhe=f"frase {i + 1} da explicação"
                + (f": {'; '.join(problemas)}" if problemas else ""),
            )
        )  # fmt: skip
        if not problemas:
            aprovadas.append(afirmacao)
    return aprovadas


async def _camada_2(
    gateway: LLMGateway,
    candidatas: Sequence[AfirmacaoGerada],
    fatos: Sequence[ClaimOut],
    restante_s: Callable[[], float],
    resultado: ResultadoExplicacao,
) -> None:
    linhas = []
    for i, afirmacao in enumerate(candidatas):
        citados = [f.texto for f in fatos if set(f.citacoes) & set(afirmacao.citacoes)]
        linhas.append(f"[{i}] {afirmacao.texto}\n    fatos citados: " + " || ".join(citados))
    julgado = await gateway.generate_structured(
        prompt=load_prompt(*PROMPT_JUIZ),
        variables={"afirmacoes": "\n".join(linhas)},
        schema=Vereditos,
        tier="fast",
        max_output_tokens=400,
        timeout_s=max(0.1, restante_s()),
        reasoning_effort="none",
    )
    por_indice: Mapping[int, Veredito] = {v.indice: v for v in julgado.value.vereditos}
    propostos = {r for f in fatos if "proposto" in f.sinalizacoes for r in f.citacoes}
    for i, afirmacao in enumerate(candidatas):
        veredito = por_indice.get(i)
        decisao = veredito.veredito if veredito else "nao_sustentada"
        ok = decisao == "sustentada"
        resultado.passos.append(
            VerificationStep(
                camada=2, regra="juiz", ok=ok,
                detalhe=f"frase {i + 1}: {decisao}"
                + (f" ({veredito.justificativa[:160]})" if veredito else " (sem veredito)"),
            )
        )  # fmt: skip
        s = {"sustentada": S_SUSTENTADA, "parcial": 0.5}.get(decisao, 0.0)
        resultado.componentes[f"e{i}.s"] = s
        if ok:
            proposto = bool(set(afirmacao.citacoes) & propostos)
            p = 0.9 if proposto else 1.0
            resultado.componentes[f"e{i}.p"] = p
            resultado.claims.append(
                ClaimOut(
                    texto=afirmacao.texto, citacoes=list(dict.fromkeys(afirmacao.citacoes)),
                    natureza="fato_grafo", origem="llm", confianca=round(s * p, 4),
                    sinalizacoes=["proposto"] if proposto else [],
                )
            )  # fmt: skip


def _omitida(motivo: str) -> VerificationStep:
    """A explicação ficou de fora; os fatos verificados seguem valendo."""
    return VerificationStep(
        camada=2, regra="explicacao", ok=True, detalhe=f"explicação omitida: {motivo}"
    )
