from collections.abc import Sequence

import pytest

from irpf_ai import migrate


def test_roda_grafo_e_depois_postgres_com_os_mesmos_argumentos(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chamadas: list[tuple[str, list[str]]] = []

    def etapa(nome: str, codigo: int):  # type: ignore[no-untyped-def]
        def main(argv: Sequence[str] | None) -> int:
            chamadas.append((nome, list(argv or [])))
            return codigo

        return main

    monkeypatch.setattr(migrate, "ETAPAS", (etapa("grafo", 0), etapa("postgres", 0)))
    assert migrate.main(["--status"]) == 0
    assert chamadas == [("grafo", ["--status"]), ("postgres", ["--status"])]

    chamadas.clear()
    monkeypatch.setattr(migrate, "ETAPAS", (etapa("grafo", 1), etapa("postgres", 0)))
    assert migrate.main([]) == 1
    assert chamadas == [("grafo", [])]  # falhou no grafo: o Postgres nem roda
