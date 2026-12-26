from __future__ import annotations

import pytest

from irpf_ai.pipelines.config import ConfigFontes
from tests.unit.pipelines.apoio import BASE, PERGUNTAO_URL


@pytest.fixture
def config_fontes() -> ConfigFontes:
    return ConfigFontes.model_validate(
        {
            "versao": 1,
            "coleta": {
                "user_agent": "irpf-ai-poc-coleta/0.1",
                "intervalo_min_s": 1.5,
                "hosts_permitidos": ["www.gov.br"],
                "caminho_raiz_permitido": "/receitafederal/",
            },
            "receita": {
                "fonte_id": "rfb:manual-receita-federal",
                "base_preenchimento": BASE,
                "id_prefixo": "rfb:preenchimento",
                "profundidade_max": 2,
                "prefixos_seguir": [BASE + "manual-mir/"],
                "sementes": [BASE + "manual-mir", BASE + "limites"],
            },
            "perguntao": {
                "fonte_id": "rfb:manual-receita-federal",
                "id_prefixo": "rfb:perguntao-teste",
                "url": PERGUNTAO_URL,
                "exercicio": 2026,
                "ano_calendario": 2025,
                "capitulos": {"DECLARAÇÃO DE BENS E DIREITOS": [11, 12], "Carnê-Leão": [4, 8]},
                "capitulos_excluidos": ["PRAZO PARA APRESENTAÇÃO"],
            },
        }
    )
