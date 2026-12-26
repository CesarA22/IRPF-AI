"""A varredura só de leitura da #254: conta e posições, nunca o CPF."""

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

import pytest

from irpf_ai.db.varredura_cpf import Contagem, contar, relatorio, textos, varrer_memoria

CPF = "529.982.247-25"


@pytest.mark.parametrize(
    ("texto", "estreita", "total", "posicoes"),
    [
        (f"O CPF {CPF} consta.", 1, 1, [6]),
        ("O CPF 529.982.247\u201425 consta.", 0, 1, [6]),  # travessão: só a flexível
        ("85 m\u00b2529.982.247-25", 0, 1, [5]),  # colado ao sobrescrito
        ("O CPF <cpf:" + "ab" * 32 + "> consta.", 0, 0, []),  # já trocado
        ("Ligue (11) 98765-4374.", 0, 0, []),  # o celular fica
        ("Sem número.", 0, 0, []),
    ],
)
def test_contar(texto: str, estreita: int, total: int, posicoes: list[int]) -> None:
    achado = contar(texto)
    assert (achado.estreita, achado.total, achado.posicoes) == (estreita, total, posicoes)


def test_posicoes_exatas_com_dois_cpfs_e_o_mesmo_separador() -> None:
    """Revisão do Lince no PR #288: o espaço entre os dois CPFs também está dentro deles."""
    p = "529 982 247 25"
    texto = f"Dupla {p} {p} fim"

    achado = contar(texto)

    assert (achado.total, achado.posicoes) == (2, [6, 21])
    for inicio in achado.posicoes or []:
        assert texto[inicio : inicio + len(p)] == p  # conferida contra o texto original


def test_caminho_do_json_nunca_traz_a_chave_com_algarismo() -> None:
    valor = {"answer": "ok", "52998224725": {"lista": ["a", "b"]}}

    caminhos = [c for c, _ in textos(valor, "$")]

    assert "$.answer" in caminhos
    assert "$.#1<chave>" in caminhos
    assert "$.#1.lista[1]" in caminhos
    assert not any("529" in c for c in caminhos)


def test_relatorio_so_tem_contagens_ids_e_posicoes() -> None:
    contagem = Contagem(lidos=3, com_cpf=1, estreita=0, total=1)
    contagem.detalhes.append("mensagens.conteudo id=42 $ em [6]")

    linhas = relatorio({"mensagens.conteudo": contagem})

    texto = "\n".join(linhas)
    assert "mensagens.conteudo: lidos 3 | com CPF em claro 1 | CPFs 1" in texto
    assert "52998224725" not in texto
    assert "529" not in texto


class _RedisSoLeitura:
    """Só os dois comandos que a varredura pode usar: SCAN e LRANGE."""

    def __init__(self, listas: dict[str, list[str]]) -> None:
        self.listas = listas

    async def scan_iter(self, *, match: str, count: int) -> AsyncIterator[str]:
        del count
        for chave in self.listas:
            if chave.startswith(match.removesuffix("*")):
                yield chave

    async def lrange(self, chave: str, inicio: int, fim: int) -> list[str]:
        assert (inicio, fim) == (0, -1)
        return self.listas[chave]


def test_memoria_do_redis_e_varrida_so_com_scan_e_lrange() -> None:
    turno = lambda papel, texto: json.dumps({"role": papel, "content": texto})  # noqa: E731
    redis: Any = _RedisSoLeitura(
        {
            "chat:conv:abc": [
                turno("user", "o CPF 529.982.247\u201425?"),
                turno("assistant", "ok"),
            ],
            "chat:conv:def": [turno("user", "sem número"), "não é json"],
            "outra:chave": [turno("user", "529.982.247-25")],
        }
    )

    contagem = asyncio.run(varrer_memoria(redis))

    assert (contagem.lidos, contagem.com_cpf, contagem.total, contagem.estreita) == (2, 1, 1, 0)
    assert contagem.detalhes == ["redis chat:conv:abc turno 0 (user) em [6]"]
