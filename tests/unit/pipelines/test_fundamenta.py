from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import ValidationError

from irpf_ai.pipelines.fundamenta import (
    ARQUIVO_PADRAO,
    Curadoria,
    carregar,
    markdown_aprovacao,
    plano_fundamenta,
)

URL = "https://www.gov.br/receitafederal/pt-br/x"


def _v(
    verificacao: str = "V01", dispositivo: str = "rfb:perguntao-2026:q001", **extra: Any
) -> dict[str, Any]:
    return {
        "verificacao": verificacao,
        "dispositivo": dispositivo,
        "url": URL,
        "justificativa": "Uma linha de justificativa.",
    } | extra


def test_curadoria_versionada_segue_as_regras_do_maestro() -> None:
    c = carregar(ARQUIVO_PADRAO)
    assert c.vinculos
    # nada do Treinamento: Receita ou legislação compilada (URN LexML)
    assert all(v.dispositivo.startswith(("rfb:", "urn:lex:br:federal:")) for v in c.vinculos)
    # V14 e V15 (Lei nº 15.270/2025) pela 9.250 compilada: arts. 6º-A e 16-A (#74)
    lex = {(v.verificacao, v.dispositivo.split("!")[1]) for v in c.vinculos
           if v.dispositivo.startswith("urn:lex:br:federal:lei:1995-12-26;9250!")}  # fmt: skip
    assert lex == {("V14", "art6-A_cpt"), ("V14", "art6-A_par3"),
                   ("V15", "art16-A_cpt"), ("V15", "art16-A_par1")}  # fmt: skip


@pytest.mark.parametrize(
    ("vinculos", "erro"),
    [
        ([_v(dispositivo=f"rfb:perguntao-2026:q00{i}") for i in range(4)], "mais de 3"),
        ([_v(dispositivo="cp:treinamento-dirpf-2026:s01")], "rfb"),
        ([_v(url="https://exemplo.com/x")], "url"),
        ([_v(justificativa="duas\nlinhas de texto")], "justificativa"),
        ([_v(), _v()], "repetido"),
        ([_v(verificacao="V16")], "verificacao"),
    ],
)
def test_regras_recusam(vinculos: list[dict[str, Any]], erro: str) -> None:
    with pytest.raises(ValidationError, match=erro):
        Curadoria.model_validate({"vinculos": vinculos})


def test_plano_proposto_na_criacao_preserva_decisao_e_tem_guardas() -> None:
    plano = plano_fundamenta(Curadoria.model_validate({"vinculos": [_v()]}), "development")
    comandos = plano["comandos"]
    merge = next(c for c in comandos if "MERGE (a)-[r:FUNDAMENTA" in c["cypher"])
    assert "WHERE NOT EXISTS" in merge["cypher"]  # não toma FUNDAMENTA de outra carga
    assert "ON CREATE SET r.status = 'proposto'" in merge["cypher"]
    assert "hash_curadoria" in merge["cypher"]  # decisão só cai se o conteúdo mudar
    props = merge["params"]["linhas"][0]["props"]
    assert "status" not in props  # o SET nunca repõe a decisão do escritório
    assert (props["origem"], props["curador"], props["url"]) == ("manual", "garimpo", URL)
    alvos = {c["params"]["alvo"] for c in comandos if c["guarda"]}
    assert alvos == {"Dispositivo ausente (pré-requisito)", "Verificacao ausente (pré-requisito)"}
    assert not any("MERGE (n:" in c["cypher"] for c in comandos)  # pontas nunca gravadas aqui


def test_markdown_de_aprovacao() -> None:
    linhas = [
        {
            "codigo": "V01",
            "nome": "Fontes",
            "dispositivo": "rfb:q",
            "referencia": "Q",
            "url": URL,
            "justificativa": "J.",
            "status": "proposto",
            "curador": "garimpo",
        },
        {"codigo": "V14", "nome": "Lucros", "dispositivo": None},
    ]
    texto = markdown_aprovacao(linhas, "development", datetime(2026, 12, 21, tzinfo=UTC))
    assert "- [ ] Aprovar  [ ] Rejeitar: **Q** (`rfb:q`, status `proposto`)" in texto
    assert "Sem vínculo: V14." in texto
    assert "sem validação do especialista" in texto


def test_aceita_dispositivo_de_lei_com_urn_lexml() -> None:
    c = Curadoria.model_validate(
        {
            "vinculos": [
                _v(
                    "V14",
                    "urn:lex:br:federal:lei:2025-11-26;15270!art1_cpt",
                    url="https://www.planalto.gov.br/ccivil_03/_ato2023-2026/2025/lei/l15270.htm",
                )
            ]
        }
    )
    assert c.vinculos[0].verificacao == "V14"
