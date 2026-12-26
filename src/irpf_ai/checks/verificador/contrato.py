"""Contrato das regras do Verificador (#132), combinado entre o motor (Forja) e as regras (Sinapse).

Cada `Verificacao` do Grafo 1 (V01 a V15) tem, no código, uma `Regra` DETERMINÍSTICA registrada
com `@registrar`. A regra recebe só o id do dossiê (nunca CPF), lê o grafo pelo `LeitorGrafo` e
devolve um `Achado` por objeto apontado. Valores são comparados em código (`ValorComparado`,
com `Decimal`), nunca pelo modelo.

A regra diz só o que achou: `pendente` (falta documento), `divergente` (não confere) ou
`inconclusivo` (dado insuficiente, com motivo em frase fixa; nunca vira pendência). Se o achado
sai como apontamento ou só sinalizado ("proposto") é decisão do motor, num lugar único, pelo
status da verificação e pelo `status_grafo1` que a regra informa.
"""

import re
from collections.abc import Mapping
from decimal import Decimal
from typing import Annotated, Any, ClassVar, Final, Literal, LiteralString, Protocol

from neo4j import Record
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    computed_field,
    model_validator,
)

# `sinalizado` (ADR 0014): exige atenção humana, mas não é falta nem divergência (ex.: a V15,
# contribuinte acima de R$ 600 mil, sujeito à tributação mínima que a PoC não calcula). Não
# confundir com o DESTINO `sinalizados` do motor (achado com elemento do Grafo 1 só proposto).
Situacao = Literal["pendente", "divergente", "inconclusivo", "sinalizado"]
# O que é pendência (vai à minuta do e-mail e conta na detecção e na precisão) e o que é só
# atenção (seção própria no relatório, contado à parte).
PENDENCIAS: frozenset[str] = frozenset({"pendente", "divergente"})
ATENCAO: Final = "sinalizado"
StatusGrafo1 = Literal["aprovado", "proposto", "rejeitado"]

CODIGO = re.compile(r"V\d{2}")
# Ref no formato `Label:chave` (ADR 0001 e 0002).
REF = r"^[A-Z][A-Za-z]+:\S+$"
_DOC = "Documento:"


class _Modelo(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


Ref = Annotated[str, StringConstraints(pattern=REF)]


class ValorComparado(_Modelo):
    """Um valor do declarado contra o do documento, cada lado com a sua ref (citação própria).

    `diferenca` e `confere` são calculados aqui: a regra não tem como informá-los errados. Um
    lado fica sem ref (`None`) só quando o motor tira dele uma referência legal REJEITADA pelo
    consultor (ADR 0012): a norma some, os valores e os documentos ficam.
    """

    campo: str = Field(min_length=1)
    unidade: str = Field(min_length=1)  # "BRL", "USD", "quantidade"...
    declarado: Decimal
    no_documento: Decimal
    tolerancia: Decimal = Field(default=Decimal(0), ge=0)
    ref_declarado: Ref | None
    ref_documento: Ref | None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def diferenca(self) -> Decimal:
        return self.no_documento - self.declarado

    @computed_field  # type: ignore[prop-decorator]
    @property
    def confere(self) -> bool:
        return abs(self.diferenca) <= self.tolerancia


class Vinculo(_Modelo):
    """Uma relação do Grafo 1 que a regra usou (ex.: o EXIGE de um grupo), com as pontas e o
    status: o motor a usa no destino e a nomeia em `motivos` quando não está aprovada."""

    relacao: str = Field(pattern=r"^[A-Z][A-Z_]+$")  # EXIGE, CONFRONTA...
    de: str = Field(pattern=REF)
    para: str = Field(pattern=REF)
    status: StatusGrafo1


class Achado(_Modelo):
    """O que a regra achou sobre UM objeto (`alvo`) de um dossiê. Um achado por objeto: o
    motor recusa dois achados da mesma verificação para o mesmo alvo."""

    verificacao: str = Field(pattern=r"^V\d{2}$")
    alvo: str = Field(pattern=REF)  # ex.: ItemPatrimonial:<id>, FatoFiscal:<id>
    situacao: Situacao
    explicacao: str = Field(min_length=1)  # texto montado pelo código, com as refs abaixo
    motivo: str | None = None  # só no inconclusivo: frase fixa da regra
    documentos: tuple[str, ...] = ()  # Documento:<hash> confrontados (viram FUNDAMENTADO_EM)
    refs: tuple[str, ...] = ()  # tudo o que foi citado (TipoDocumento esperado, TipoItem...)
    valores: tuple[ValorComparado, ...] = ()
    status_grafo1: tuple[StatusGrafo1, ...] = ()  # dos elementos do Grafo 1 que a regra usou
    vinculos: tuple[Vinculo, ...] = ()  # as relações usadas, com pontas e status (motivos)

    @property
    def citacoes(self) -> tuple[str, ...]:
        """TUDO o que o achado cita, sem repetição e em ordem estável: o alvo, as refs, os
        documentos e os dois lados de cada valor comparado. É a coleção única que o motor usa
        para o status do Grafo 1 e a gravação, para o pertencimento ao dossiê e as `refs`."""
        return tuple(dict.fromkeys((self.alvo, *self.refs, *self.documentos, *self._lados())))

    @property
    def documentos_confrontados(self) -> tuple[str, ...]:
        """Os `Documento:` de `documentos` e os de cada lado dos valores (viram
        FUNDAMENTADO_EM)."""
        lados = self._lados()
        return tuple(r for r in dict.fromkeys((*self.documentos, *lados)) if r.startswith(_DOC))

    def _lados(self) -> list[str]:
        """As refs dos dois lados de cada valor comparado (o lado sem ref não conta)."""
        return [r for v in self.valores for r in (v.ref_declarado, v.ref_documento) if r]

    @model_validator(mode="after")
    def _coerente(self) -> "Achado":
        if (self.situacao == "inconclusivo") != (self.motivo is not None):
            msg = "motivo é obrigatório no inconclusivo e só nele"
            raise ValueError(msg)
        for ref in (*self.documentos, *self.refs):
            if not re.match(REF, ref):
                msg = f"ref fora do formato Label:chave: {ref!r}"
                raise ValueError(msg)
        if any(not d.startswith("Documento:") for d in self.documentos):
            msg = "documentos só leva refs Documento:<hash>"
            raise ValueError(msg)
        return self


class LeitorGrafo(Protocol):
    """Só leitura, Cypher parametrizado e com timeout. `GraphClient` (#4) satisfaz."""

    async def read(
        self,
        cypher: LiteralString,
        params: Mapping[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> list[Record]: ...


class Regra(Protocol):
    """Implementação determinística de uma `Verificacao`. `versao` entra no Apontamento, para
    auditoria e vigência: mude-a quando a regra mudar o que aponta.

    Opcional: `confronta: ClassVar[tuple[str, ...]]`, os `TipoDocumento` que a regra usa pelo
    `CONFRONTA` da verificação. O motor confere o status desses vínculos (o ausente conta como
    proposto) e o dos CONFRONTA para os tipos que o achado cita; a regra não precisa repetir
    essa conferência em `status_grafo1`."""

    codigo: ClassVar[str]
    versao: ClassVar[str]

    async def avaliar(self, leitor: LeitorGrafo, dossie: str) -> list[Achado]: ...


REGRAS: dict[str, Regra] = {}


def registrar[R: type[Regra]](classe: R) -> R:
    """Decorador: registra uma instância da regra pelo código da verificação."""
    codigo = getattr(classe, "codigo", "")
    if not CODIGO.fullmatch(codigo) or not getattr(classe, "versao", ""):
        msg = f"regra {classe.__name__} sem codigo V01..V99 ou sem versao"
        raise ValueError(msg)
    if codigo in REGRAS:
        msg = f"já há regra registrada para {codigo}"
        raise ValueError(msg)
    REGRAS[codigo] = classe()
    return classe
