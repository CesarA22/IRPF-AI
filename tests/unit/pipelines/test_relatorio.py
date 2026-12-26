from __future__ import annotations

from datetime import UTC, datetime

from irpf_ai.pipelines.relatorio import CONSULTAS, markdown, plano_relatorio


def test_plano_e_so_leitura() -> None:
    plano = plano_relatorio("development")
    assert plano["modo"] == "consulta"
    assert {c["nome"] for c in plano["consultas"]} == set(CONSULTAS)
    proibidas = ("CREATE", "MERGE", "DELETE", "SET ", "REMOVE")
    assert not any(p in c for c in CONSULTAS.values() for p in proibidas)


def test_markdown_aponta_lacunas_de_cobertura() -> None:
    vazio: dict[str, list[dict[str, object]]] = {n: [] for n in CONSULTAS}
    vazio["cobertura_secoes"] = [
        {
            "numero": 11,
            "nome": "Bens",
            "em_escopo": True,
            "dispositivos": 3,
            "tipos_documento": 9,
            "tipos_item": 8,
        },
        {
            "numero": 10,
            "nome": "Doações",
            "em_escopo": True,
            "dispositivos": 0,
            "tipos_documento": 2,
            "tipos_item": 0,
        },
        {
            "numero": 14,
            "nome": "Rural",
            "em_escopo": False,
            "dispositivos": 0,
            "tipos_documento": 1,
            "tipos_item": 0,
        },
    ]
    vazio["cobertura_verificacoes"] = [
        {"codigo": "V01", "nome": "x", "tipos_documento": 2, "fundamentos": 0},
    ]
    vazio["uso_tipos_item"] = [{"codigo": "TI-IMOVEL", "itens": 5}, {"codigo": "TI-X", "itens": 0}]
    vazio["dossies_sem_status"] = [{"status": "(sem status)", "n": 1, "exemplos": ["DOS-9"]}]
    texto = markdown(vazio, "development", datetime(2026, 12, 21, tzinfo=UTC))
    assert "Seções em escopo sem nenhum Dispositivo: 10." in texto  # a 14 está fora de escopo
    assert "Sem dispositivo que as fundamente (FUNDAMENTA): V01." in texto
    assert "Tipos de item sem uso: TI-X." in texto
    assert "| (sem status) | 1 | ['DOS-9'] |" in texto
    assert "_nenhum_" in texto
