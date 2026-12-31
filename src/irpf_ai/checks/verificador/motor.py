"""Motor do Verificador (#132): roda as regras registradas sobre um dossiê e separa o resultado.

Para cada `Verificacao` do Grafo 1 aprovada ou proposta e vigente no ano-calendário do
dossiê, a regra registrada com o mesmo código é avaliada. O motor, e só ele, decide o destino
de cada achado pelos elementos ESTRUTURAIS do Grafo 1 (decisão do Maestro, num lugar só): o
status da verificação, o das refs estruturais que o achado cita em qualquer lugar
(`Achado.citacoes`, inclusive os lados dos valores comparados; resolvido aqui, em lote), o dos
`CONFRONTA` da verificação (os que a regra declara em `confronta`, ausente = proposto, e os dos
tipos citados) e o `status_grafo1` que a regra informa (relações como EXIGE). Elemento
estrutural não aprovado: o achado não vira apontamento, e `motivos` diz qual.

A BASE LEGAL (FUNDAMENTA; Dispositivo, Interpretacao, Fonte, Trecho) NÃO é pré-condição: sem
vínculo aprovado o apontamento sai normal, com `base_legal` vazia e `base_legal_pendente`; a
base só proposta (e a ref de base legal citada que não está aprovada) vai para
`base_legal_proposta`, sinalizada, nunca como base aprovada. A ref de base legal REJEITADA
pelo consultor não aparece como base de forma alguma: sai das refs do achado e fica só no
rastro da rodada (`base_legal_ignorada` e log, sem PII), sem bloquear o apontamento.

- **apontamento**: tudo aprovado. É o que se grava no Grafo 2 e vira pendência para o humano
  confirmar ou descartar;
- **sinalizado**: algo é `proposto`, ou a ref não foi achada no Grafo 1 (sem comprovação, não
  vira pendência; regra de produto 5);
- **rejeitado**: o achado usa elemento rejeitado. Não vira pendência nem conta como proposto;
- **inconclusivo**: a regra não teve dado para decidir (regra de produto 6). Aparece com o
  motivo, nunca vira pendência.

A SITUAÇÃO `sinalizado` do achado (ADR 0014: exige atenção humana, mas não é falta nem
divergência) não é o DESTINO `sinalizados` acima: com tudo aprovado, o achado sinalizado vira
apontamento como os outros (gravado, para o consultor marcar ciente ou descartar), mas não é
pendência (fica fora da minuta, do checklist e da precisão; ver `contrato.PENDENCIAS`).

Verificação sem regra volta como não implementada; fora de vigência (ou sem ano conhecido,
quando a verificação tem vigência própria), como não avaliada. Verificação rejeitada não roda
e tem os apontamentos encerrados na gravação. Nada aqui chama LLM.

**Dossiê sem documentos carregados** (`Dossie.documentos_carregados = false`, ADR 0017; ausente
vale true, #347): o achado que depende de documento (``pendente``, e o ``inconclusivo`` de
verificação de completude) não vira resultado nenhum. Sai um resultado único de dossiê
(`Relatorio.documentos_nao_carregados`, citando `Dossie:<id>`) com a contagem do que foi
suprimido por verificação. O que só compara itens da própria declaração (``divergente``,
``sinalizado``) segue. A verificação com achado suprimido fica `suspensa`: não conta como
avaliada, e a gravação não encerra os apontamentos antigos dela como não reproduzidos.
"""

import hashlib
from collections.abc import Awaitable, Callable, Iterable, Mapping
from typing import Literal

from pydantic import BaseModel, ConfigDict

from irpf_ai.agents.answer.context import resolver_refs
from irpf_ai.agents.answer.schema import ROTULOS
from irpf_ai.checks.verificador import consultas
from irpf_ai.checks.verificador.contrato import REGRAS, Achado, LeitorGrafo, Regra
from irpf_ai.core.logging import get_logger

VERSAO_MOTOR = "verificador-v0.5"
DOCUMENTOS_NAO_CARREGADOS = "os documentos do dossiê {dossie} ainda não foram carregados"
PROPOSTO: Literal["proposto"] = "proposto"
REJEITADO: Literal["rejeitado"] = "rejeitado"

log = get_logger("irpf_ai.checks.verificador")
AUSENTE = "ausente (conta como proposto)"  # CONFRONTA que a regra declara e o Grafo 1 não tem

# Base legal: não é pré-condição do apontamento (decisão do Maestro).
BASE_LEGAL = frozenset({"Dispositivo", "Interpretacao", "Fonte", "Trecho"})

# ref do Grafo 1 -> status (`aprovado`, `proposto` ou `rejeitado`); ref ausente não volta.
ResolverStatus = Callable[[LeitorGrafo, list[str], float], Awaitable[Mapping[str, str]]]


class DossieInexistenteError(LookupError):
    """O dossiê não está no Grafo 2."""


class RegraInvalidaError(RuntimeError):
    """A regra devolveu achado fora do contrato (outro código, alvo repetido)."""


class _Modelo(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Verificacao(_Modelo):
    codigo: str
    nome: str
    tipo: str
    status: Literal["aprovado", "proposto"]
    base_legal: tuple[str, ...]  # Dispositivo:/Interpretacao: pelo FUNDAMENTA aprovado
    base_legal_proposta: tuple[str, ...] = ()  # FUNDAMENTA só proposto: sinalizado, nunca base
    confronta: tuple[tuple[str, str], ...] = ()  # (TipoDocumento, status do CONFRONTA)
    implementada: bool
    vigente: bool  # no ano-calendário do dossiê (sem vigência própria, sempre)
    versao_regra: str | None
    suspensa: bool = False  # achado suprimido: o dossiê não tem documentos carregados (#347)

    @property
    def avaliada(self) -> bool:
        return self.implementada and self.vigente and not self.suspensa


class Resultado(_Modelo):
    """Um achado com o que o motor acrescenta: id estável, base legal e versões."""

    id: str  # sha256(dossiê|verificação|alvo): a chave idempotente do Apontamento
    dossie: str
    achado: Achado
    base_legal: tuple[str, ...]
    versao_regra: str
    sinalizacoes: tuple[str, ...]
    # A base legal não é pré-condição (decisão do Maestro): sem FUNDAMENTA aprovado, o
    # apontamento sai normal, com base_legal vazia e base_legal_pendente; a proposta aparece
    # listada à parte, nunca como base aprovada.
    base_legal_pendente: bool = False
    base_legal_proposta: tuple[str, ...] = ()
    # Por que o achado não virou apontamento: o elemento ESTRUTURAL (Verificacao, CONFRONTA,
    # EXIGE, TipoItem, TipoDocumento) que não está aprovado. Vazio no apontamento.
    motivos: tuple[str, ...] = ()
    # Ref de base legal citada que o consultor REJEITOU ("<ref> rejeitado"): não é base nem
    # proposta, sai das refs do achado e fica só aqui, no rastro da rodada, para quem mantém
    # a regra corrigir a referência. Não vai ao Apontamento.
    base_legal_ignorada: tuple[str, ...] = ()


class AvisoDossie(_Modelo):
    """O resultado único do dossiê sem documentos carregados (#347). Não é apontamento nem
    pendência: diz que a completude não foi avaliada, em vez de listar cada item."""

    dossie: str
    ref: str  # Dossie:<id>
    mensagem: str
    suprimidos: tuple[tuple[str, int], ...]  # (verificação, achados que dependiam de documento)


class Relatorio(_Modelo):
    dossie: str
    ano_calendario: int | None
    versao_motor: str
    verificacoes: tuple[Verificacao, ...]
    verificacoes_rejeitadas: tuple[str, ...]
    apontamentos: tuple[Resultado, ...]
    sinalizados: tuple[Resultado, ...]
    rejeitados: tuple[Resultado, ...]
    inconclusivos: tuple[Resultado, ...]
    # A última rodada gravada quando esta começou a ler: `gravar` recusa o relatório se outra
    # gravou depois. None só em relatório montado sem ler o dossiê.
    rodada_anterior: str | None = None
    # Dossiê com documentos_carregados = false: o resultado único dele (#347).
    documentos_nao_carregados: AvisoDossie | None = None

    @property
    def avaliadas(self) -> tuple[str, ...]:
        """Códigos das verificações que rodaram (para a vigência dos apontamentos antigos)."""
        return tuple(v.codigo for v in self.verificacoes if v.avaliada)


def id_apontamento(dossie: str, verificacao: str, alvo: str) -> str:
    return hashlib.sha256(f"{dossie}|{verificacao}|{alvo}".encode()).hexdigest()


def refs_normativas(refs: Iterable[str]) -> list[str]:
    """As refs de nós do Grafo 1 (labels `normativo` do esquema do agente)."""
    saida = []
    for ref in refs:
        label = ref.partition(":")[0]
        if label in ROTULOS and ROTULOS[label].grafo == "normativo":
            saida.append(ref)
    return saida


async def status_normativo(
    leitor: LeitorGrafo, refs: list[str], timeout_s: float
) -> Mapping[str, str]:
    """Status das refs do Grafo 1 numa ida ao banco (`resolver_refs` do #13); nó sem status
    volta `proposto`."""
    itens = await resolver_refs(leitor, refs, timeout_s=timeout_s)
    return {ref: item.status or PROPOSTO for ref, item in itens.items()}


def _declarados(regra: Regra) -> tuple[str, ...]:
    """Os TipoDocumento que a regra declara confrontar, como refs."""
    tipos: tuple[str, ...] = getattr(regra, "confronta", ())
    return tuple(f"TipoDocumento:{t}" for t in tipos)


def _confronta(
    verificacao: Verificacao, regra: Regra, estruturais: list[str]
) -> list[tuple[str, str]]:
    """Os CONFRONTA que o achado usa: os que a regra declara (ausente = proposto) e os dos
    tipos que ele cita, quando a verificação os confronta. (tipo, status)."""
    existentes = dict(verificacao.confronta)
    declarados: tuple[str, ...] = getattr(regra, "confronta", ())
    citados = [
        r.partition(":")[2]
        for r in estruturais
        if r.startswith("TipoDocumento:") and r.partition(":")[2] in existentes
    ]
    return [(t, existentes.get(t, AUSENTE)) for t in dict.fromkeys((*declarados, *citados))]


def _motivos(
    verificacao: Verificacao,
    achado: Achado,
    estruturais: list[str],
    status: Mapping[str, str],
    vinculos: list[tuple[str, str]],
) -> tuple[str, ...]:
    """Os elementos estruturais que não estão aprovados, para o relatório da rodada."""
    motivos: list[str] = []
    if verificacao.status != "aprovado":
        motivos.append(f"Verificacao:{verificacao.codigo} {verificacao.status}")
    for v in achado.vinculos:
        if v.status != "aprovado":
            motivos.append(f"{v.relacao} {v.de} -> {v.para} {v.status}")
    # o status que a regra informa sem dizer de qual vínculo: só quando nada acima o explica
    explicados = {v.status for v in achado.vinculos} | {s for _, s in vinculos}
    explicados |= {status.get(r, PROPOSTO) for r in estruturais}
    for s in dict.fromkeys(achado.status_grafo1):
        if s != "aprovado" and s not in explicados:
            motivos.append(f"vínculo do Grafo 1 usado pela regra {s}")
    for tipo, vinculo in vinculos:
        if vinculo != "aprovado":
            motivos.append(f"CONFRONTA {verificacao.codigo} -> TipoDocumento:{tipo} {vinculo}")
    for ref in estruturais:
        if ref not in status:
            motivos.append(f"{ref} ausente do Grafo 1")
        elif status[ref] != "aprovado":
            motivos.append(f"{ref} {status[ref]}")
    return tuple(motivos)


def depende_de_documento(verificacao: Verificacao, achado: Achado) -> bool:
    """O achado que só existe porque falta documento: a pendência e o inconclusivo de completude.
    O divergente e o sinalizado comparam o que o dossiê já tem e seguem."""
    return achado.situacao == "pendente" or (
        verificacao.tipo == "completude" and achado.situacao == "inconclusivo"
    )


def _vigente(ano: int | None, inicio: object, fim: object) -> bool:
    if inicio is None and fim is None:
        return True
    if ano is None:
        return False  # sem ano, não se afirma vigência
    return (not isinstance(inicio, int) or inicio <= ano) and (
        not isinstance(fim, int) or fim >= ano
    )


async def rodar(
    leitor: LeitorGrafo,
    dossie: str,
    *,
    regras: Mapping[str, Regra] = REGRAS,
    resolver: ResolverStatus = status_normativo,
    timeout_s: float = 10.0,
) -> Relatorio:
    """Roda as verificações vigentes do Grafo 1 que têm regra registrada sobre o dossiê."""
    linhas = await leitor.read(consultas.DOSSIE, {"dossie": dossie}, timeout_s=timeout_s)
    if not linhas:
        raise DossieInexistenteError(dossie)
    bruto = linhas[0]["ano_calendario"]
    ano = bruto if isinstance(bruto, int) and not isinstance(bruto, bool) and bruto > 0 else None
    sem_documentos = linhas[0].get("documentos_carregados") is False
    suprimidos: dict[str, int] = {}
    verificacoes = await leitor.read(consultas.VERIFICACOES, {"ano": ano}, timeout_s=timeout_s)

    lidas: list[Verificacao] = []
    rejeitadas: list[str] = []
    achados: list[tuple[Verificacao, Regra, Achado]] = []
    for v in verificacoes:
        codigo = str(v["codigo"])
        if v["status"] == REJEITADO:
            rejeitadas.append(codigo)
            continue
        regra = regras.get(codigo)
        verificacao = Verificacao(
            codigo=codigo,
            nome=str(v["nome"]),
            tipo=str(v["tipo"]),
            status="aprovado" if v["status"] == "aprovado" else PROPOSTO,
            base_legal=tuple(str(r) for r in v["base_legal"]),
            base_legal_proposta=tuple(str(r) for r in v.get("base_legal_proposta") or ()),
            confronta=tuple((str(c["tipo"]), str(c["status"])) for c in v.get("confronta") or ()),
            implementada=regra is not None,
            vigente=_vigente(ano, v["ano_inicio"], v["ano_fim"]),
            versao_regra=regra.versao if regra is not None else None,
        )
        lidas.append(verificacao)
        if regra is None or not verificacao.vigente:
            continue
        alvos: set[str] = set()
        for achado in await regra.avaliar(leitor, dossie):
            if achado.verificacao != codigo or achado.alvo in alvos:
                msg = f"{codigo}: achado de {achado.verificacao} ou alvo repetido ({achado.alvo})"
                raise RegraInvalidaError(msg)
            alvos.add(achado.alvo)
            if sem_documentos and depende_de_documento(verificacao, achado):
                suprimidos[codigo] = suprimidos.get(codigo, 0) + 1
                continue
            achados.append((verificacao, regra, achado))
    if suprimidos:
        lidas = [v.model_copy(update={"suspensa": v.codigo in suprimidos}) for v in lidas]

    # as refs citadas e os TipoDocumento que cada regra declara confrontar (o nó também é
    # estrutural, mesmo quando o achado não o cita)
    citadas = sorted(
        {r for _, _, a in achados for r in refs_normativas(a.citacoes)}
        | {r for _, regra, _ in achados for r in _declarados(regra)}
    )
    status = await resolver(leitor, citadas, timeout_s) if citadas else {}

    destino: dict[str, list[Resultado]] = {
        "apontamento": [], "sinalizado": [], "rejeitado": [], "inconclusivo": []
    }  # fmt: skip
    for verificacao, regra, achado in achados:
        normativas = refs_normativas(achado.citacoes)
        citadas_estruturais = [r for r in normativas if r.partition(":")[0] not in BASE_LEGAL]
        estruturais = list(dict.fromkeys((*citadas_estruturais, *_declarados(regra))))
        vinculos = _confronta(verificacao, regra, citadas_estruturais)
        estados = [
            verificacao.status,
            *achado.status_grafo1,
            *(v.status for v in achado.vinculos),
            *(status.get(r, PROPOSTO) for r in estruturais),
            *(s for _, s in vinculos),
        ]
        motivos = _motivos(verificacao, achado, estruturais, status, vinculos)
        base_citada = [r for r in normativas if r not in citadas_estruturais]
        ignoradas = tuple(r for r in base_citada if status.get(r) == REJEITADO)
        citada_proposta = tuple(
            r for r in base_citada if status.get(r) not in ("aprovado", REJEITADO)
        )
        if ignoradas:
            # Decisão humana: a norma rejeitada nunca aparece como referência (refs, lado de
            # valor comparado, valores_json). Os DOCUMENTOS e os VALORES ficam: sai só a ref de
            # cada lado, e todo documento citado (inclusive o do lado oposto) segue em
            # `documentos`, para a gravação manter o FUNDAMENTADO_EM e recusar evidência alheia.
            achado = achado.model_copy(
                update={
                    "refs": tuple(r for r in achado.refs if r not in ignoradas),
                    "documentos": achado.documentos_confrontados,
                    "valores": tuple(
                        v.model_copy(
                            update={
                                "ref_declarado": None
                                if v.ref_declarado in ignoradas
                                else v.ref_declarado,
                                "ref_documento": None
                                if v.ref_documento in ignoradas
                                else v.ref_documento,
                            }
                        )
                        for v in achado.valores
                    ),
                }
            )
            log.info(
                "verificador_base_legal_ignorada",
                verificacao=verificacao.codigo,
                refs=list(ignoradas),
                motivo=REJEITADO,
            )
        sinal: tuple[str, ...]
        if REJEITADO in estados:
            onde, sinal = "rejeitado", (REJEITADO,)
        elif any(e != "aprovado" for e in estados):
            onde, sinal = "sinalizado", (PROPOSTO,)
        else:
            onde, sinal = "apontamento", ()
        if achado.situacao == "inconclusivo":
            onde = "inconclusivo"
        destino[onde].append(
            Resultado(
                id=id_apontamento(dossie, verificacao.codigo, achado.alvo),
                dossie=dossie,
                achado=achado,
                base_legal=verificacao.base_legal,
                versao_regra=regra.versao,
                sinalizacoes=sinal,
                base_legal_pendente=not verificacao.base_legal,
                base_legal_proposta=tuple(
                    dict.fromkeys((*verificacao.base_legal_proposta, *citada_proposta))
                ),
                motivos=motivos if onde != "apontamento" else (),
                base_legal_ignorada=tuple(f"{r} {REJEITADO}" for r in ignoradas),
            )
        )

    return Relatorio(
        dossie=dossie,
        ano_calendario=ano,
        versao_motor=VERSAO_MOTOR,
        verificacoes=tuple(lidas),
        verificacoes_rejeitadas=tuple(rejeitadas),
        apontamentos=tuple(destino["apontamento"]),
        sinalizados=tuple(destino["sinalizado"]),
        rejeitados=tuple(destino["rejeitado"]),
        inconclusivos=tuple(destino["inconclusivo"]),
        rodada_anterior=linhas[0].get("rodada"),
        documentos_nao_carregados=AvisoDossie(
            dossie=dossie,
            ref=f"Dossie:{dossie}",
            mensagem=DOCUMENTOS_NAO_CARREGADOS.format(dossie=dossie),
            suprimidos=tuple(sorted(suprimidos.items())),
        )
        if sem_documentos
        else None,
    )
