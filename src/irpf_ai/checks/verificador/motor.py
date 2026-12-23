"""Motor do Verificador (#132): roda as regras registradas sobre um dossiê e separa o resultado.

Para cada `Verificacao` do Grafo 1 (não rejeitada), a regra registrada com o mesmo código é
avaliada. O motor, e só ele, decide o destino de cada achado:

- **apontamento**: verificação aprovada e todo elemento do Grafo 1 usado aprovado. É o que se
  grava no Grafo 2 e vira pendência para o humano confirmar ou descartar;
- **sinalizado**: algo é `proposto` (regra de produto 5). Aparece, mas não vira pendência;
- **inconclusivo**: a regra não teve dado para decidir (regra de produto 6). Aparece com o
  motivo, nunca vira pendência.

Verificação sem regra registrada volta como não implementada. Nada aqui chama LLM.
"""

import hashlib
from collections.abc import Mapping
from typing import Literal

from pydantic import BaseModel, ConfigDict

from irpf_ai.checks.verificador import consultas
from irpf_ai.checks.verificador.contrato import REGRAS, Achado, LeitorGrafo, Regra

VERSAO_MOTOR = "verificador-v0.1"
PROPOSTO: Literal["proposto"] = "proposto"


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
    implementada: bool
    versao_regra: str | None


class Resultado(_Modelo):
    """Um achado com o que o motor acrescenta: id estável, base legal e versões."""

    id: str  # sha256(dossiê|verificação|alvo): a chave idempotente do Apontamento
    dossie: str
    achado: Achado
    base_legal: tuple[str, ...]
    versao_regra: str
    sinalizacoes: tuple[str, ...]


class Relatorio(_Modelo):
    dossie: str
    ano_calendario: int | None
    versao_motor: str
    verificacoes: tuple[Verificacao, ...]
    apontamentos: tuple[Resultado, ...]
    sinalizados: tuple[Resultado, ...]
    inconclusivos: tuple[Resultado, ...]

    @property
    def avaliadas(self) -> tuple[str, ...]:
        """Códigos das verificações que rodaram (para a vigência dos apontamentos antigos)."""
        return tuple(v.codigo for v in self.verificacoes if v.implementada)


def id_apontamento(dossie: str, verificacao: str, alvo: str) -> str:
    return hashlib.sha256(f"{dossie}|{verificacao}|{alvo}".encode()).hexdigest()


async def rodar(
    leitor: LeitorGrafo,
    dossie: str,
    *,
    regras: Mapping[str, Regra] = REGRAS,
    timeout_s: float = 10.0,
) -> Relatorio:
    """Roda as verificações do Grafo 1 que têm regra registrada sobre o dossiê."""
    linhas = await leitor.read(consultas.DOSSIE, {"dossie": dossie}, timeout_s=timeout_s)
    if not linhas:
        raise DossieInexistenteError(dossie)
    ano = linhas[0]["ano_calendario"]
    verificacoes = await leitor.read(
        consultas.VERIFICACOES, {"ano": ano if isinstance(ano, int) else 0}, timeout_s=timeout_s
    )

    lidas: list[Verificacao] = []
    destino: dict[str, list[Resultado]] = {"apontamento": [], "sinalizado": [], "inconclusivo": []}
    for v in verificacoes:
        codigo = str(v["codigo"])
        regra = regras.get(codigo)
        status: Literal["aprovado", "proposto"] = (
            "aprovado" if v["status"] == "aprovado" else PROPOSTO
        )
        base = tuple(str(r) for r in v["base_legal"])
        lidas.append(
            Verificacao(
                codigo=codigo,
                nome=str(v["nome"]),
                tipo=str(v["tipo"]),
                status=status,
                base_legal=base,
                implementada=regra is not None,
                versao_regra=regra.versao if regra is not None else None,
            )
        )
        if regra is None:
            continue
        alvos: set[str] = set()
        for achado in await regra.avaliar(leitor, dossie):
            if achado.verificacao != codigo or achado.alvo in alvos:
                msg = f"{codigo}: achado de {achado.verificacao} ou alvo repetido ({achado.alvo})"
                raise RegraInvalidaError(msg)
            alvos.add(achado.alvo)
            proposto = status != "aprovado" or any(s != "aprovado" for s in achado.status_grafo1)
            resultado = Resultado(
                id=id_apontamento(dossie, codigo, achado.alvo),
                dossie=dossie,
                achado=achado,
                base_legal=base,
                versao_regra=regra.versao,
                sinalizacoes=(PROPOSTO,) if proposto else (),
            )
            if achado.situacao == "inconclusivo":
                destino["inconclusivo"].append(resultado)
            else:
                destino["sinalizado" if proposto else "apontamento"].append(resultado)

    return Relatorio(
        dossie=dossie,
        ano_calendario=ano if isinstance(ano, int) else None,
        versao_motor=VERSAO_MOTOR,
        verificacoes=tuple(lidas),
        apontamentos=tuple(destino["apontamento"]),
        sinalizados=tuple(destino["sinalizado"]),
        inconclusivos=tuple(destino["inconclusivo"]),
    )
