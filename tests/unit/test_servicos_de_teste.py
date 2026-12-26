"""A recusa das `TEST_*` que não apontam para esta máquina (#289)."""

import os
import subprocess
import sys
from pathlib import Path
from typing import cast

import pytest

from tests.conftest import pytest_configure
from tests.servicos_de_teste import (
    HOST_NAO_PERMITIDO,
    URL_INVALIDA,
    mensagem_de_recusa,
    servicos_de_fora,
)

RAIZ = Path(__file__).resolve().parents[2]
# Domínio reservado (RFC 2606): nunca é um servidor de verdade.
FORA = "banco.exemplo.invalid"
# Marcador sintético no lugar da senha: não pode sair em canal nenhum.
SENHA = "marcador-sintetico-de-senha"


@pytest.mark.parametrize(
    ("nome", "valor"),
    [
        ("TEST_NEO4J_URI", "bolt://localhost:7687"),
        ("TEST_NEO4J_URI", "neo4j://127.0.0.1:7687"),
        ("TEST_NEO4J_URI", "bolt://[::1]:7687"),
        ("TEST_NEO4J_URI", "bolt://LOCALHOST:7687"),
        ("TEST_POSTGRES_URL", "postgresql://irpf:ci-somente-teste@localhost:5432/irpf"),
        ("TEST_POSTGRES_URL", "postgresql+asyncpg://irpf:x@127.0.0.1/irpf"),
        ("TEST_POSTGRES_URL", "postgresql:///irpf?host=/var/run/postgresql"),
        ("TEST_POSTGRES_URL", "postgresql:///irpf"),
        ("TEST_REDIS_URL", "redis://localhost:6379/0"),
        ("TEST_REDIS_URL", f"redis://:{SENHA}@127.0.0.1:1/0"),
        ("TEST_REDIS_URL", "unix:///tmp/redis.sock"),
    ],
)
def test_servico_desta_maquina_passa(nome: str, valor: str) -> None:
    assert servicos_de_fora({nome: valor}) == []


@pytest.mark.parametrize(
    ("nome", "valor", "motivo"),
    [
        ("TEST_NEO4J_URI", f"neo4j+s://{FORA}", HOST_NAO_PERMITIDO),  # como o Aura
        ("TEST_NEO4J_URI", "bolt+s://localhost:7687", HOST_NAO_PERMITIDO),  # TLS: não é local
        ("TEST_NEO4J_URI", "neo4j+ssc://localhost:7687", HOST_NAO_PERMITIDO),
        ("TEST_NEO4J_URI", "bolt://neo4j.railway.internal:7687", HOST_NAO_PERMITIDO),
        ("TEST_NEO4J_URI", f"bolt://localhost.{FORA}:7687", HOST_NAO_PERMITIDO),
        ("TEST_NEO4J_URI", f"bolt://neo4j:{SENHA}@10.0.0.5:7687", HOST_NAO_PERMITIDO),
        ("TEST_NEO4J_URI", "localhost:7687", URL_INVALIDA),  # sem esquema
        ("TEST_POSTGRES_URL", "postgresql://irpf:x@postgres.railway.internal/r", HOST_NAO_PERMITIDO),
        ("TEST_POSTGRES_URL", f"postgresql://irpf:x@localhost:5432,{FORA}:5432/irpf", HOST_NAO_PERMITIDO),
        ("TEST_POSTGRES_URL", f"postgresql://irpf:x@localhost/irpf?host={FORA}", HOST_NAO_PERMITIDO),
        ("TEST_POSTGRES_URL", "postgresql://irpf:x@localhost/irpf?hostaddr=10.0.0.5", HOST_NAO_PERMITIDO),
        ("TEST_POSTGRES_URL", "postgresql:///irpf?service=banco_de_fora", HOST_NAO_PERMITIDO),
        ("TEST_POSTGRES_URL", "mysql://localhost/irpf", URL_INVALIDA),
        ("TEST_REDIS_URL", "rediss://localhost:6379/0", HOST_NAO_PERMITIDO),
        ("TEST_REDIS_URL", "redis://redis.railway.internal:6379", HOST_NAO_PERMITIDO),
        ("TEST_REDIS_URL", f"redis://default:{SENHA}@{FORA}:6379", HOST_NAO_PERMITIDO),
        # o host da consulta, que o redis-py e o libpq leem (revisão adversarial do #289)
        ("TEST_REDIS_URL", f"redis:///0?host={FORA}&port=6380", HOST_NAO_PERMITIDO),
        ("TEST_REDIS_URL", f"redis://:{SENHA}@/0?host={FORA}", HOST_NAO_PERMITIDO),
        ("TEST_REDIS_URL", f"redis://localhost/0?host={FORA}", HOST_NAO_PERMITIDO),
        ("TEST_REDIS_URL", f"unix:///tmp/redis.sock?host={FORA}", HOST_NAO_PERMITIDO),
        # "localhost:porta" como usuário e senha: o host de verdade vem depois do "@"
        ("TEST_NEO4J_URI", f"bolt://localhost:7687@{FORA}:7687", HOST_NAO_PERMITIDO),
        ("TEST_POSTGRES_URL", f"postgresql://localhost:5432@{FORA}/irpf", HOST_NAO_PERMITIDO),
        ("TEST_REDIS_URL", f"redis://localhost:6379@{FORA}/0", HOST_NAO_PERMITIDO),
        # a URL que não se lê (rodada 1 do Lince no PR #296)
        ("TEST_POSTGRES_URL", f"postgresql://irpf:{SENHA}@localhost\uff1a5432/irpf", URL_INVALIDA),
        ("TEST_NEO4J_URI", f"bolt://neo4j:{SENHA}@[::1:7687", URL_INVALIDA),
        ("TEST_REDIS_URL", f"redis://:{SENHA}@localhost:porta/0", URL_INVALIDA),
        ("TEST_NEO4J_URI", "   ", URL_INVALIDA),  # só espaço: a fixture leria um URI em branco
        ("TEST_REDIS_URL", " redis://localhost:6379/0", URL_INVALIDA),
    ],
)  # fmt: skip
def test_servico_de_fora_ou_ilegivel_e_recusado(nome: str, valor: str, motivo: str) -> None:
    assert servicos_de_fora({nome: valor}) == [(nome, motivo)]


def test_postgres_sem_host_segue_o_ambiente_do_libpq() -> None:
    url = "postgresql:///irpf"
    fora = [("TEST_POSTGRES_URL", HOST_NAO_PERMITIDO)]
    assert servicos_de_fora({"TEST_POSTGRES_URL": url, "PGHOST": FORA}) == fora
    assert servicos_de_fora({"TEST_POSTGRES_URL": url, "PGHOSTADDR": "10.0.0.5"}) == fora
    assert servicos_de_fora({"TEST_POSTGRES_URL": url, "PGSERVICE": "x"}) == fora
    assert servicos_de_fora({"TEST_POSTGRES_URL": url, "PGHOST": "localhost"}) == []
    # com host na URL, o ambiente do libpq não conta
    local = "postgresql://irpf:x@localhost:5432/irpf"
    assert servicos_de_fora({"TEST_POSTGRES_URL": local, "PGHOST": FORA}) == []


def test_variavel_vazia_vale_como_ausente() -> None:
    """Vazia, como ausente, as fixtures sobem contêineres (`if url := os.environ.get(...)`)."""
    assert servicos_de_fora({}) == []
    assert servicos_de_fora({"TEST_NEO4J_URI": "", "TEST_REDIS_URL": ""}) == []


def test_mensagem_traz_so_os_nomes_e_os_motivos() -> None:
    recusas = servicos_de_fora(
        {
            "TEST_NEO4J_URI": f"neo4j+s://neo4j:{SENHA}@{FORA}",
            "TEST_POSTGRES_URL": f"postgresql://irpf:{SENHA}@{FORA}\uff1a5432/irpf",
        }
    )

    assert recusas == [("TEST_NEO4J_URI", HOST_NAO_PERMITIDO), ("TEST_POSTGRES_URL", URL_INVALIDA)]
    assert mensagem_de_recusa(recusas) == (
        "testes de integração parados: TEST_NEO4J_URI (host não permitido), TEST_POSTGRES_URL "
        "(URL inválida). Os testes gravam e apagam dados, e cada TEST_* só pode apontar para esta "
        "máquina (localhost, 127.0.0.1 ou ::1). Sem a variável, eles sobem contêineres próprios "
        "(docs/infra.md, #289)."
    )


VALORES_DE_FORA = {
    "TEST_NEO4J_URI": f"neo4j+s://neo4j:{SENHA}@{FORA}",
    "TEST_POSTGRES_URL": f"postgresql://irpf:{SENHA}@{FORA}:5432/irpf",
    "TEST_REDIS_URL": f"redis://default:{SENHA}@{FORA}:6379/0",
}


@pytest.mark.parametrize("nome", list(VALORES_DE_FORA))
def test_hook_da_sessao_para_com_a_variavel_de_fora(
    nome: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    for outra in VALORES_DE_FORA:
        monkeypatch.delenv(outra, raising=False)
    monkeypatch.setenv(nome, VALORES_DE_FORA[nome])

    with pytest.raises(pytest.exit.Exception) as parada:
        pytest_configure(cast("pytest.Config", None))

    assert parada.value.returncode == pytest.ExitCode.USAGE_ERROR
    assert f"parados: {nome} (host não permitido)." in parada.value.msg
    assert FORA not in parada.value.msg
    assert SENHA not in parada.value.msg


def test_hook_da_sessao_deixa_passar_o_que_e_desta_maquina(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_NEO4J_URI", "bolt://localhost:7687")
    monkeypatch.setenv("TEST_POSTGRES_URL", "postgresql://irpf:x@localhost:5432/irpf")
    monkeypatch.setenv("TEST_REDIS_URL", "redis://localhost:6379/0")

    pytest_configure(cast("pytest.Config", None))  # não para


def test_sessao_aborta_antes_de_qualquer_teste_e_nao_repete_a_url() -> None:
    """Ponta a ponta: com o Neo4j e o Postgres de fora e a URL do Redis que não se lê (o
    separador de porta em largura cheia), a sessão inteira para no início, antes de coletar e de
    rodar qualquer teste, com saída 4. Nenhum dos dois canais traz parte da URL: nem o host,
    nem o usuário, nem o marcador sintético da senha (decisão do Maestro no PR #296)."""
    ambiente = {k: v for k, v in os.environ.items() if not k.startswith("TEST_")}
    ambiente |= {
        "TEST_NEO4J_URI": VALORES_DE_FORA["TEST_NEO4J_URI"],
        "TEST_POSTGRES_URL": VALORES_DE_FORA["TEST_POSTGRES_URL"],
        "TEST_REDIS_URL": f"redis://usuario-sintetico:{SENHA}@localhost\uff1a6379/0",
        "PYTHONIOENCODING": "utf-8",
    }

    processo = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "tests/unit/test_senha.py",
        ],
        cwd=RAIZ,
        env=ambiente,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=300,
        check=False,
    )

    assert processo.returncode == pytest.ExitCode.USAGE_ERROR, processo.stdout + processo.stderr
    assert (
        "parados: TEST_NEO4J_URI (host não permitido), TEST_POSTGRES_URL (host não permitido), "
        "TEST_REDIS_URL (URL inválida)."
    ) in processo.stderr
    for canal in (processo.stdout, processo.stderr):
        assert "passed" not in canal
        assert "collected" not in canal
        assert "INTERNALERROR" not in canal
        for trecho in (SENHA, FORA, "usuario-sintetico", "irpf:", "6379", "5432", "\uff1a"):
            assert trecho not in canal, trecho
