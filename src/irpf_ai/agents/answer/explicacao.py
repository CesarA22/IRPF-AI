"""Explicação gerada pelo LLM a partir dos fatos já verificados (ADR 0002, seção 6; #13/#14).

O LLM escreve de 1 a 3 frases que ajudam a ler os fatos renderizados pelas ferramentas. Ele não
traz informação nova: cada frase aponta os FATOS (F1, F2...) que a sustentam, e as citações da
frase são as desses fatos (montadas em código, nunca escritas pelo modelo). Verificação:

1. **Camada 1 (código, sempre):**
   - todo fato apontado existe; frase sem CPF e de tamanho razoável;
   - todo número da frase é um TOKEN conferível (data inteira, dinheiro com sinal, número com
     unidade como `%` ou `º`); dígito fora de token, ou número por extenso, reprova a frase;
   - frase com número aponta UM único fato, e cada número aparece nele igual e da mesma
     grandeza (a palavra logo depois da contagem): "6 itens" não vira "5 itens" nem
     "6 dossiês"; data e dinheiro, com a mesma palavra vizinha;
   - todo código (CT-001, TI-IMOVEL, V04...) da frase está nos fatos apontados.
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
crédito), a resposta segue só com os fatos, e a trilha diz por quê.
"""

import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from irpf_ai.agents.contract import ClaimOut, VerificationStep
from irpf_ai.checks.filtros import sem_acento
from irpf_ai.core.logging import get_logger
from irpf_ai.core.security import parece_documento, pseudonimizar_texto
from irpf_ai.llm import LLMError, LLMGateway, Usage, load_prompt, track_usage

log = get_logger("irpf_ai.agents.answer")

PROMPT_EXPLICACAO = ("agente.explicacao", "v2")
PROMPT_JUIZ = ("agente.juiz", "v1")
PROMPT_VERSIONS = {PROMPT_EXPLICACAO[0]: PROMPT_EXPLICACAO[1], PROMPT_JUIZ[0]: PROMPT_JUIZ[1]}

# Orçamento (p95 do ADR 0002, seção 8): sem tempo para gerar E julgar, nem começa.
ORCAMENTO_GERACAO_S = 2.5
ORCAMENTO_JUIZ_S = 1.5
S_SUSTENTADA = 0.9
P_PROPOSTO = 0.9
MAX_FRASE = 600

TipoToken = Literal["codigo", "data", "dinheiro", "numero"]
_TIPOS: tuple[TipoToken, ...] = ("codigo", "data", "dinheiro", "numero")

# Tokens conferíveis, na ordem em que são tentados: código, data, dinheiro, número.
_TOKEN = re.compile(
    r"(?P<codigo>\b[A-Z]{2,}(?:-[A-Z0-9]+)+\b|\bV\d{2}\b)"
    r"|(?P<data>\b\d{1,2}/\d{1,2}/\d{2,4}\b|\b\d{4}-\d{2}-\d{2}\b)"
    r"|(?P<dinheiro>(?<!\w)[-\u2212]?\s?R\$\s?[-\u2212]?\s?\d[\d.]*(?:,\d+)?)"
    r"|(?P<numero>(?<!\w)[-\u2212]?\d+(?:[.,]\d+)*(?:\s?%|[\u00ba\u00aa\u00b0])?)"
)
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
_PALAVRA_ANTES = re.compile(r"(\w+)\W*$")
_PALAVRA_DEPOIS = re.compile(r"^\W*(\w+)")
# Só para DETECTAR CPF na frase (o pseudônimo gerado é descartado).
_CHAVE_DETECCAO = SecretStr("deteccao-de-cpf-pseudonimo-descartado")


class _Modelo(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


# Esquemas de SAÍDA do LLM: sem `default` e sem limite de tamanho em texto, que o modo
# estrito de structured outputs pode recusar. Os limites de texto são conferidos em código.
class AfirmacaoGerada(_Modelo):
    texto: str
    fatos: list[int] = Field(min_length=1, max_length=5)  # números dos fatos (F1 = 1)


class ExplicacaoGerada(_Modelo):
    afirmacoes: list[AfirmacaoGerada] = Field(max_length=3)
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
    # Omitida por causa passageira (LLM indisponível, sem tempo): no cache, a resposta fica
    # marcada e é recalculada quando o LLM voltar.
    transitoria: bool = False
    erro: type[LLMError] | None = None  # erro do LLM, para o disjuntor do agente
    tentativas: int = 0
    camada_1_ms: float = 0.0  # tempo da conferência em código da prosa (meta: < 50 ms)


@dataclass(frozen=True)
class _Reprovada:
    afirmacao: "AfirmacaoGerada"
    motivo: str  # neutro (sem valores)


@dataclass(frozen=True)
class Token:
    tipo: TipoToken
    valor: str  # normalizado: sem espaços, menos unicode vira "-", sinal na frente do R$
    antes: str  # palavra vizinha (sem acento, minúscula); "" se não há
    depois: str


def tokens(texto: str) -> tuple[list[Token], bool]:
    """Tokens conferíveis do texto e se sobrou dígito fora deles (o que não dá para conferir)."""
    achados: list[Token] = []
    sobra: list[str] = []
    ultimo = 0
    for m in _TOKEN.finditer(texto):
        sobra.append(texto[ultimo : m.start()])
        ultimo = m.end()
        tipo = next(t for t in _TIPOS if m.group(t) is not None)
        antes = _PALAVRA_ANTES.search(texto[: m.start()])
        depois = _PALAVRA_DEPOIS.search(texto[m.end() :])
        achados.append(
            Token(
                tipo=tipo,
                valor=_normalizar(tipo, m.group(0)),
                antes=sem_acento(antes.group(1)) if antes else "",
                depois=sem_acento(depois.group(1)) if depois else "",
            )
        )
    sobra.append(texto[ultimo:])
    return achados, any(ch.isdigit() for ch in "".join(sobra))


def _normalizar(tipo: TipoToken, bruto: str) -> str:
    valor = re.sub(r"\s+", "", bruto).replace("\u2212", "-")
    if tipo == "dinheiro" and "-" in valor:
        valor = "-" + valor.replace("-", "")
    return valor


def checar_camada_1(afirmacao: AfirmacaoGerada, fatos: Sequence[ClaimOut]) -> list[str]:
    """Problemas determinísticos da frase (vazio = passou). Mensagens neutras, sem valores."""
    if not 1 <= len(afirmacao.texto.strip()) <= MAX_FRASE:
        return ["frase vazia ou longa demais"]
    if any(not 1 <= i <= len(fatos) for i in afirmacao.fatos):
        return ["aponta fato inexistente"]
    problemas = []
    if pseudonimizar_texto(afirmacao.texto, _CHAVE_DETECCAO).count("<cpf:") > 0:
        problemas.append("dado pessoal na frase")
    if _POR_EXTENSO.search(sem_acento(afirmacao.texto)):
        problemas.append("número por extenso, que não dá para conferir")
    da_frase, sobrou = tokens(afirmacao.texto)
    if sobrou:
        problemas.append("número em formato que não dá para conferir")
    apontados = [fatos[i - 1] for i in dict.fromkeys(afirmacao.fatos)]
    dos_fatos = [tokens(f.texto)[0] for f in apontados]
    codigos = {t.valor for lista in dos_fatos for t in lista if t.tipo == "codigo"}
    if any(t.tipo == "codigo" and t.valor not in codigos for t in da_frase):
        problemas.append("código fora dos fatos apontados")
    numeros = [t for t in da_frase if t.tipo != "codigo"]
    if numeros and len(apontados) > 1:
        problemas.append("frase com número deve apontar um único fato")
    elif numeros and not all(_no_fato(t, dos_fatos[0]) for t in numeros):
        problemas.append("número diferente do fato apontado (valor, sinal, unidade ou contexto)")
    return problemas


def _no_fato(token: Token, do_fato: Sequence[Token]) -> bool:
    """O mesmo valor, do mesmo tipo e da mesma GRANDEZA no fato.

    Contagem: a grandeza é a palavra logo depois do número, que tem de ser a mesma do fato
    ("5 dossiês" não vira "5 itens"; "em 5" sozinho não diz o quê e é reprovado). Data e
    dinheiro já trazem a unidade no tipo; ali basta a mesma palavra vizinha, antes ou depois.
    """
    for t in do_fato:
        if t.tipo != token.tipo or t.valor != token.valor:
            continue
        if token.tipo == "numero":
            if token.depois and t.depois == token.depois:
                return True
        elif (token.depois and t.depois == token.depois) or (
            token.antes and t.antes == token.antes
        ):
            return True
    return False


def _fatos_numerados(fatos: Sequence[ClaimOut]) -> str:
    return "\n".join(f"[F{i + 1}] {f.texto}" for i, f in enumerate(fatos))


async def explicar(
    gateway: LLMGateway,
    *,
    pergunta: str,
    fatos: Sequence[ClaimOut],
    restante_s: Callable[[], float],
    limiar: float,
    pode_chamar: Callable[[], bool] = lambda: True,
) -> ResultadoExplicacao:
    """Gera, verifica e devolve só as frases aprovadas. Nunca levanta exceção do LLM.

    `pode_chamar` é conferido antes de CADA nova chamada depois da primeira (juiz e
    retentativa): se o disjuntor abriu enquanto esta resposta estava em voo, ela para e segue
    só com os fatos, marcada como transitória.
    """
    resultado = ResultadoExplicacao()
    if restante_s() < ORCAMENTO_GERACAO_S + ORCAMENTO_JUIZ_S:
        resultado.passos.append(omitida("sem tempo no prazo da resposta"))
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
                    resultado.passos.append(omitida("sem tempo para o juiz conferir o sentido"))
                    resultado.transitoria = True
                    break
                sem_tempo = restante_s() < ORCAMENTO_GERACAO_S + ORCAMENTO_JUIZ_S
                if resultado.claims or not gerada.afirmacoes or tentativa == 2 or sem_tempo:
                    if not resultado.claims and gerada.afirmacoes:
                        motivo = "nenhuma frase passou na verificação"
                        if tentativa == 1:
                            motivo += " e não havia tempo para uma retentativa"
                            # Só o prazo impediu a 2ª tentativa: passageiro (o cache marca e a
                            # próxima pergunta, com prazo cheio, tenta de novo).
                            resultado.transitoria = True
                        else:
                            motivo += ", nem depois da retentativa com o feedback"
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
        except LLMError as exc:
            log.warning("explicacao_indisponivel", error_type=type(exc).__name__)
            resultado.erro = type(exc)
            resultado.claims.clear()
            resultado.componentes.clear()
            # Texto fixo e estável: o nome da classe do erro vai ao navegador no passo de
            # verificação (#162); o tipo fica no log (error_type) e em resultado.erro.
            resultado.passos.append(omitida("serviço de IA indisponível"))
            resultado.transitoria = True
    resultado.usos = list(uso.calls)
    return resultado


def _em_pausa(resultado: ResultadoExplicacao) -> None:
    resultado.passos.append(omitida("serviço de IA em pausa depois de falhas recentes"))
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
        variables={"pergunta": pergunta, "fatos": _fatos_numerados(fatos), "feedback": feedback},
        schema=ExplicacaoGerada,
        tier="fast",
        max_output_tokens=600,
        timeout_s=max(0.1, restante_s() - ORCAMENTO_JUIZ_S),
        cache=False,  # a saída bruta ainda não foi validada: não persiste
    )
    return gerado.value


def _camada_1(
    gerada: ExplicacaoGerada, fatos: Sequence[ClaimOut], resultado: ResultadoExplicacao, rotulo: str
) -> tuple[list[AfirmacaoGerada], list[_Reprovada]]:
    if not gerada.afirmacoes:
        resultado.passos.append(omitida("o modelo se absteve: os fatos não bastavam"))
        return [], []
    aprovadas, reprovadas = [], []
    for i, afirmacao in enumerate(gerada.afirmacoes):
        problemas = checar_camada_1(afirmacao, fatos)
        resultado.passos.append(
            VerificationStep(
                camada=1, regra="prosa_valores_e_citacoes", ok=not problemas,
                detalhe=f"{rotulo} {i + 1} da explicação"
                + (f": {'; '.join(problemas)}" if problemas else ""),
            )
        )  # fmt: skip
        if problemas:
            reprovadas.append(_Reprovada(afirmacao, "; ".join(problemas)))
        else:
            aprovadas.append(afirmacao)
    return aprovadas, reprovadas


async def _camada_2(
    gateway: LLMGateway,
    candidatas: Sequence[AfirmacaoGerada],
    fatos: Sequence[ClaimOut],
    restante_s: Callable[[], float],
    limiar: float,
    resultado: ResultadoExplicacao,
    rotulo: str,
) -> list[_Reprovada]:
    reprovadas: list[_Reprovada] = []
    linhas = []
    for i, afirmacao in enumerate(candidatas):
        evidencia = " || ".join(fatos[n - 1].texto for n in dict.fromkeys(afirmacao.fatos))
        linhas.append(f"[{i}] {afirmacao.texto}\n    fatos apontados: {evidencia}")
    julgado = await gateway.generate_structured(
        prompt=load_prompt(*PROMPT_JUIZ),
        variables={"afirmacoes": "\n".join(linhas)},
        schema=Vereditos,
        tier="fast",
        max_output_tokens=200,
        timeout_s=max(0.1, restante_s()),
        reasoning_effort="none",
        cache=False,
    )
    por_indice = {v.indice: v.veredito for v in julgado.value.vereditos}
    for i, afirmacao in enumerate(candidatas):
        decisao = por_indice.get(i, "nao_sustentada")
        apontados = [fatos[n - 1] for n in dict.fromkeys(afirmacao.fatos)]
        proposto = any("proposto" in f.sinalizacoes for f in apontados)
        s = S_SUSTENTADA if decisao == "sustentada" else 0.0
        p = P_PROPOSTO if proposto else 1.0
        confianca = round(s * p, 4)
        ok = decisao == "sustentada" and confianca >= limiar
        detalhe = f"{rotulo} {i + 1}: {decisao}" + ("" if i in por_indice else " (sem veredito)")
        if decisao == "sustentada" and not ok:
            detalhe += f"; confiança {confianca:.2f} abaixo do limiar {limiar:.2f}"
        resultado.passos.append(VerificationStep(camada=2, regra="juiz", ok=ok, detalhe=detalhe))
        if not ok:
            motivo = f"o juiz achou o sentido {decisao.replace('_', ' ')}"
            if decisao == "sustentada":
                motivo = "confiança abaixo do limiar"
            reprovadas.append(_Reprovada(afirmacao, motivo))
            continue
        # Só a frase que fica entra nos componentes do score (o resto não pesa no mínimo).
        prefixo = "" if resultado.tentativas <= 1 else f"t{resultado.tentativas}."
        resultado.componentes[f"{prefixo}e{i}.s"] = s
        resultado.componentes[f"{prefixo}e{i}.p"] = p
        citacoes = [r for f in apontados for r in f.citacoes]
        resultado.claims.append(
            ClaimOut(
                texto=afirmacao.texto, citacoes=list(dict.fromkeys(citacoes)),
                natureza="fato_grafo", origem="llm", confianca=confianca,
                sinalizacoes=["proposto"] if proposto else [],
            )
        )  # fmt: skip
    return reprovadas


def omitida(motivo: str) -> VerificationStep:
    """A explicação ficou de fora; os fatos verificados seguem valendo."""
    return VerificationStep(
        camada=2, regra="explicacao", ok=True, detalhe=f"explicação omitida: {motivo}"
    )
