"""A recusa das `TEST_*` que não apontam para esta máquina (#289)."""

import os
import subprocess
import sys
from pathlib import Path
from typing import cast

import pytest

from tests.conftest import pytest_configure
from tests.servicos_de_teste import mensagem_de_recusa, servicos_de_fora

RAIZ = Path(__file__).resolve().parents[2]
# Domínio reservado (RFC 2606): nunca é um servidor de verdade.
FORA = "banco.exemplo.invalid"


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
        ("TEST_REDIS_URL", "redis://:senha-sintetica@127.0.0.1:1/0"),
        ("TEST_REDIS_URL", "unix:///tmp/redis.sock"),
    ],
)
def test_servico_desta_maquina_passa(nome: str, valor: str) -> None:
    assert servicos_de_fora({nome: valor}) == []


@pytest.mark.parametrize(
    ("nome", "valor"),
    [
        ("TEST_NEO4J_URI", f"neo4j+s://{FORA}"),  # como o Aura
        ("TEST_NEO4J_URI", "bolt+s://localhost:7687"),  # TLS: não é o serviço local
        ("TEST_NEO4J_URI", "neo4j+ssc://localhost:7687"),
        ("TEST_NEO4J_URI", "bolt://neo4j.railway.internal:7687"),
        ("TEST_NEO4J_URI", f"bolt://localhost.{FORA}:7687"),
        ("TEST_NEO4J_URI", "bolt://neo4j:senha@10.0.0.5:7687"),
        ("TEST_NEO4J_URI", "localhost:7687"),  # sem esquema
        ("TEST_POSTGRES_URL", "postgresql://irpf:x@postgres.railway.internal:5432/railway"),
        ("TEST_POSTGRES_URL", f"postgresql://irpf:x@localhost:5432,{FORA}:5432/irpf"),
        ("TEST_POSTGRES_URL", f"postgresql://irpf:x@localhost/irpf?host={FORA}"),
        ("TEST_POSTGRES_URL", "mysql://localhost/irpf"),
        ("TEST_REDIS_URL", "rediss://localhost:6379/0"),
        ("TEST_REDIS_URL", "redis://redis.railway.internal:6379"),
        ("TEST_REDIS_URL", f"redis://default:x@{FORA}:6379"),
        # o host da consulta, que o redis-py e o libpq leem (revisão adversarial do #289)
        ("TEST_REDIS_URL", f"redis:///0?host={FORA}&port=6380"),
        ("TEST_REDIS_URL", f"redis://:senha-sintetica@/0?host={FORA}"),
        ("TEST_REDIS_URL", f"redis://localhost/0?host={FORA}"),
        ("TEST_REDIS_URL", f"unix:///tmp/redis.sock?host={FORA}"),
        ("TEST_POSTGRES_URL", "postgresql://irpf:x@localhost/irpf?hostaddr=10.0.0.5"),
        ("TEST_POSTGRES_URL", "postgresql:///irpf?service=banco_de_fora"),
        # "localhost:porta" como usuário e senha: o host de verdade vem depois do "@"
        ("TEST_NEO4J_URI", f"bolt://localhost:7687@{FORA}:7687"),
        ("TEST_POSTGRES_URL", f"postgresql://localhost:5432@{FORA}/irpf"),
        ("TEST_REDIS_URL", f"redis://localhost:6379@{FORA}/0"),
    ],
)
def test_servico_de_fora_e_recusado(nome: str, valor: str) -> None:
    assert servicos_de_fora({nome: valor}) == [nome]


def test_postgres_sem_host_segue_o_ambiente_do_libpq() -> None:
    url = "postgresql:///irpf"
    assert servicos_de_fora({"TEST_POSTGRES_URL": url, "PGHOST": FORA}) == ["TEST_POSTGRES_URL"]
    assert servicos_de_fora({"TEST_POSTGRES_URL": url, "PGHOSTADDR": "10.0.0.5"}) == [
        "TEST_POSTGRES_URL"
    ]
    assert servicos_de_fora({"TEST_POSTGRES_URL": url, "PGSERVICE": "x"}) == ["TEST_POSTGRES_URL"]
    assert servicos_de_fora({"TEST_POSTGRES_URL": url, "PGHOST": "localhost"}) == []
    # com host na URL, o ambiente do libpq não conta
    local = "postgresql://irpf:x@localhost:5432/irpf"
    assert servicos_de_fora({"TEST_POSTGRES_URL": local, "PGHOST": FORA}) == []


def test_variavel_vazia_ou_ausente_sobe_conteiner() -> None:
    assert servicos_de_fora({}) == []
    assert servicos_de_fora({"TEST_NEO4J_URI": "  ", "TEST_REDIS_URL": ""}) == []


def test_mensagem_nomeia_as_variaveis_e_nunca_a_url() -> None:
    url = f"postgresql://irpf:senha-sintetica@{FORA}:5432/irpf"
    nomes = servicos_de_fora({"TEST_POSTGRES_URL": url, "TEST_NEO4J_URI": f"neo4j+s://{FORA}"})

    mensagem = mensagem_de_recusa(nomes)

    assert nomes == ["TEST_NEO4J_URI", "TEST_POSTGRES_URL"]
    assert mensagem.startswith("TEST_NEO4J_URI, TEST_POSTGRES_URL não apontam para esta máquina")
    assert FORA not in mensagem
    assert "senha-sintetica" not in mensagem


VALORES_DE_FORA = {
    "TEST_NEO4J_URI": f"neo4j+s://neo4j:senha-sintetica@{FORA}",
    "TEST_POSTGRES_URL": f"postgresql://irpf:senha-sintetica@{FORA}:5432/irpf",
    "TEST_REDIS_URL": f"redis://default:senha-sintetica@{FORA}:6379/0",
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
    assert parada.value.msg.startswith(f"{nome} não aponta para esta máquina")
    assert FORA not in parada.value.msg


def test_hook_da_sessao_deixa_passar_o_que_e_desta_maquina(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_NEO4J_URI", "bolt://localhost:7687")
    monkeypatch.setenv("TEST_POSTGRES_URL", "postgresql://irpf:x@localhost:5432/irpf")
    monkeypatch.setenv("TEST_REDIS_URL", "redis://localhost:6379/0")

    pytest_configure(cast("pytest.Config", None))  # não para


def test_sessao_aborta_antes_de_qualquer_teste() -> None:
    """Ponta a ponta: com o Neo4j e o Postgres de fora, a sessão inteira para no início, antes de
    coletar e de rodar qualquer teste, e a saída não traz a URL nem a senha sintética dela."""
    ambiente = {k: v for k, v in os.environ.items() if not k.startswith("TEST_")}
    ambiente |= {
        "TEST_NEO4J_URI": VALORES_DE_FORA["TEST_NEO4J_URI"],
        "TEST_POSTGRES_URL": VALORES_DE_FORA["TEST_POSTGRES_URL"],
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
    saida = processo.stdout + processo.stderr

    assert processo.returncode == pytest.ExitCode.USAGE_ERROR, saida
    assert "TEST_NEO4J_URI, TEST_POSTGRES_URL não apontam para esta máquina" in saida
    assert "passed" not in saida
    assert "collected" not in saida
    assert FORA not in saida
    assert "senha-sintetica" not in saida
