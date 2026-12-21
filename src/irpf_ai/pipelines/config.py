"""Configuração versionada das fontes (``data/seed/fontes_receita.yaml``)."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, Field, field_validator

from irpf_ai.pipelines.comum import normalizar_titulo

CAMINHO_PADRAO = Path("data/seed/fontes_receita.yaml")


class ConfigColeta(BaseModel):
    user_agent: str
    intervalo_min_s: float = Field(ge=1.0)
    timeout_s: float = 30
    hosts_permitidos: list[str]
    caminho_raiz_permitido: str


class ConfigReceita(BaseModel):
    fonte_id: str
    base_preenchimento: str
    id_prefixo: str
    profundidade_max: int = Field(ge=0)
    prefixos_seguir: list[str]
    sementes: list[str]


class ConfigPerguntao(BaseModel):
    fonte_id: str
    id_prefixo: str
    url: str
    exercicio: int
    ano_calendario: int
    capitulos: dict[str, list[int]]
    capitulos_excluidos: list[str] = Field(default_factory=list)

    @field_validator("capitulos")
    @classmethod
    def _normaliza_capitulos(cls, v: dict[str, list[int]]) -> dict[str, list[int]]:
        for secoes in v.values():
            if any(s < 1 or s > 14 for s in secoes):
                raise ValueError("seção fora de 1..14")
        return {normalizar_titulo(k): sorted(set(s)) for k, s in v.items()}

    @field_validator("capitulos_excluidos")
    @classmethod
    def _normaliza_excluidos(cls, v: list[str]) -> list[str]:
        return [normalizar_titulo(k) for k in v]


class ConfigFontes(BaseModel):
    versao: int
    coleta: ConfigColeta
    receita: ConfigReceita
    perguntao: ConfigPerguntao


def carregar_config(caminho: Path = CAMINHO_PADRAO) -> ConfigFontes:
    with caminho.open(encoding="utf-8") as f:
        return ConfigFontes.model_validate(yaml.safe_load(f))
