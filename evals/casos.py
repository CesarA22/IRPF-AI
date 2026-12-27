"""Perguntas-ouro: formato do YAML e carga."""

from pathlib import Path
from typing import Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

PASTA_GOLDEN = Path(__file__).with_name("golden")


class _Modelo(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ValorEsperado(_Modelo):
    """Na tabela com a coluna `coluna`, a linha que contém `entidade` tem exatamente `valor`."""

    entidade: str
    coluna: str
    valor: str


class Espera(_Modelo):
    abster: bool
    motivos: list[str] = Field(default_factory=list)  # motivos de abstenção aceitos
    ferramenta: str | None = None
    contem: list[str] = Field(default_factory=list)
    cita: list[str] = Field(default_factory=list)  # refs que precisam ser USADAS
    # refs usadas SÓ em afirmação sinalizada como proposto: nunca apresentadas como aprovadas.
    # Na abstenção, o texto que ela mostra por não haver outro
    propostos: list[str] = Field(default_factory=list)
    valores: list[ValorEsperado] = Field(default_factory=list)
    dossies: list[str] | None = None  # conjunto exato de dossiês na resposta
    pendencias: list[str] | None = None  # conjunto exato de ItemPatrimonial na resposta
    limite_v0: str | None = None  # resposta certa conhecida que a v0 ainda não dá

    @model_validator(mode="after")
    def _coerente(self) -> Self:
        if self.abster and not self.motivos:
            msg = "abstenção esperada precisa dizer os motivos aceitos"
            raise ValueError(msg)
        exige_nos = self.cita or self.propostos or self.valores or self.dossies is not None
        if not self.abster and not (exige_nos or self.pendencias is not None):
            msg = (
                "resposta esperada precisa exigir nós (cita, propostos, valores, dossies ou"
                " pendencias)"
            )
            raise ValueError(msg)
        return self


class Caso(_Modelo):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]*$")
    pergunta: str = Field(min_length=1)
    espera: Espera


class Golden(_Modelo):
    versao: str
    casos: list[Caso] = Field(min_length=1)


def carregar(pasta: Path = PASTA_GOLDEN) -> tuple[str, list[Caso]]:
    """Todos os `*.yaml` da pasta, em ordem; ids precisam ser únicos."""
    versoes, casos = [], []
    for arquivo in sorted(pasta.glob("*.yaml")):
        golden = Golden.model_validate(yaml.safe_load(arquivo.read_text(encoding="utf-8")))
        versoes.append(f"{arquivo.stem}@{golden.versao}")
        casos.extend(golden.casos)
    ids = [c.id for c in casos]
    if repetidos := sorted({i for i in ids if ids.count(i) > 1}):
        msg = f"ids repetidos nas perguntas-ouro: {repetidos}"
        raise ValueError(msg)
    return ",".join(versoes), casos
