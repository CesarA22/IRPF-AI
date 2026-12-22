"""Rodada real do modo offline gravada no Postgres pela API do #76 (#16, parte 2)."""

import pytest
from evals.alvos import AlvoHttp, carregar_respostas, cliente_offline
from evals.banco import gravar_no_banco, registro_da_rodada
from evals.casos import carregar
from evals.run import _ENV_OFFLINE, RESPOSTAS_PADRAO, rodar

from irpf_ai.core.config import Settings
from irpf_ai.db import migrate
from tests.integration.conftest import postgres_sql

pytestmark = pytest.mark.integration


def test_rodada_offline_vai_inteira_para_o_banco(postgres_isolado: Settings) -> None:
    migrate.upgrade(postgres_isolado)
    versao, casos = carregar()
    offline = Settings(_env_file=None, **_ENV_OFFLINE)  # type: ignore[arg-type]
    with cliente_offline(carregar_respostas(RESPOSTAS_PADRAO), offline) as cliente:
        resumo, avaliacoes = rodar(AlvoHttp(cliente), casos)
    registro = registro_da_rodada(
        alvo="offline", ambiente="local", golden=versao, resumo=resumo, avaliacoes=avaliacoes
    )

    run_id = gravar_no_banco(postgres_isolado, registro)

    [(total, acertos, golden, ambiente)] = postgres_sql(
        postgres_isolado,
        "SELECT total, acertos, golden, ambiente FROM eval_run WHERE id = :id",
        {"id": run_id},
    )
    casos_gravados = postgres_sql(
        postgres_isolado,
        "SELECT caso_id, acerto FROM eval_case WHERE run_id = :id ORDER BY caso_id",
        {"id": run_id},
    )
    assert (total, acertos, golden, ambiente) == (resumo.total, resumo.acertos, versao, "local")
    assert sorted(c for c, _ in casos_gravados) == sorted(c.id for c in casos)
    assert sum(a for _, a in casos_gravados) == resumo.acertos


def test_marcador_da_resposta_nao_chega_ao_banco(postgres_isolado: Settings) -> None:
    """Revisão do Lince (#81): a célula recebida de uma divergência não é persistida."""
    from tests.unit.evals.test_evals import MARCADOR, rodada_com_marcador

    migrate.upgrade(postgres_isolado)
    offline = Settings(_env_file=None, **_ENV_OFFLINE)  # type: ignore[arg-type]
    versao, (resumo, avaliacoes) = rodada_com_marcador(offline)
    registro = registro_da_rodada(
        alvo="offline", ambiente="local", golden=versao, resumo=resumo, avaliacoes=avaliacoes
    )

    run_id = gravar_no_banco(postgres_isolado, registro)

    linhas = postgres_sql(postgres_isolado, "SELECT * FROM eval_case WHERE run_id = :id",
                          {"id": run_id})  # fmt: skip
    rodada = postgres_sql(postgres_isolado, "SELECT * FROM eval_run WHERE id = :id", {"id": run_id})
    assert len(linhas) == len(avaliacoes)
    assert MARCADOR not in repr(linhas)
    assert MARCADOR not in repr(rodada)
    [errado] = [linha for linha in linhas if "ranking-ativos-passivos" in linha]
    assert False in errado  # o caso segue incorreto
