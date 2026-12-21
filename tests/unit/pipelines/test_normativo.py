from __future__ import annotations

from datetime import UTC, datetime

import pytest

from irpf_ai.pipelines.comum import Unidade
from irpf_ai.pipelines.normativo import fatiar, grafo, plano_fonte, planos_unidades, validar_alvo


def _u(id_: str, texto: str, **extra: object) -> Unidade:
    base: dict[str, object] = {
        "id": id_,
        "fonte_id": "rfb:manual-receita-federal",
        "tipo": "pergunta",
        "titulo": f"Título {id_}",
        "texto": texto,
        "capturado_em": datetime(2026, 12, 21, tzinfo=UTC),
        "hash_origem": "h",
        "metodo": "pdf_texto",
    }
    return Unidade.model_validate(base | extra)


def test_fatiar_respeita_o_alvo_e_corta_em_paragrafo() -> None:
    texto = "\n".join(f"Parágrafo {i} " + "x" * 90 for i in range(30))
    chunks = fatiar(texto, alvo=500)
    assert all(len(c) <= 500 for c in chunks)
    assert "\n".join(chunks).replace("\n", "") == texto.replace("\n", "")
    assert all(c.startswith("Parágrafo") for c in chunks)  # nenhum corte no meio de parágrafo
    assert fatiar("curto") == ["curto"]


def test_enunciado_curto_fica_com_o_comeco_da_resposta() -> None:
    texto = "001 — Pergunta?\n" + " ".join(f"Frase {i} da resposta." for i in range(200))
    primeiro = fatiar(texto, alvo=500)[0]
    assert primeiro.startswith("001 — Pergunta?\nFrase 0")
    assert len(primeiro) > 400


def test_paragrafo_longo_corta_em_frase() -> None:
    paragrafo = " ".join(f"Frase número {i} sobre o tema." for i in range(100))
    chunks = fatiar(paragrafo, alvo=300)
    assert all(len(c) <= 300 for c in chunks)
    assert all(c.endswith(".") for c in chunks)


def test_grafo_lexico_e_origem_por_metodo() -> None:
    unidades = [
        _u(
            "rfb:perguntao-2026:q001",
            "001 — Pergunta?\n" + " ".join(f"Resposta parte {i} do tema." for i in range(80)),
            secoes_sugeridas=[11, 12],
        ),
        _u("rfb:perguntao-2026:q002", "Curta."),
        _u(
            "cp:treinamento-dirpf-2026:s01",
            "Lida",
            fonte_id="cp:manual-interno",
            tipo="slide",
            metodo="pdf_texto+visao",
        ),
    ]
    nos, rels = grafo(unidades, alvo=1500)
    por_label: dict[str, list[dict[str, object]]] = {}
    for n in nos:
        por_label.setdefault(n.label, []).append(dict(n.props))
    assert len(por_label["Dispositivo"]) == 3
    assert len(por_label["Trecho"]) == 4  # q001 vira 2 trechos
    assert "Fonte" not in por_label  # do seed: só referenciada
    continuacao = [
        t for t in por_label["Trecho"] if t["dispositivo_id"] == "rfb:perguntao-2026:q001"
    ][1]
    assert str(continuacao["texto"]).startswith("Título rfb:perguntao-2026:q001 (continuação)")
    proximos = [(r.de[1], r.para[1]) for r in rels if r.tipo == "NEXT_CHUNK"]
    assert len(proximos) == 2  # 3 trechos da Receita encadeados; o slide é de outra fonte
    trata = {(r.de[1], r.para[1]) for r in rels if r.tipo == "TRATA_DE"}
    assert trata == {("rfb:perguntao-2026:q001", 11), ("rfb:perguntao-2026:q001", 12)}
    assert all(r.props["status"] == "proposto" for r in rels if r.tipo == "TRATA_DE")
    disp = {d["id"]: d for d in por_label["Dispositivo"]}
    assert (
        disp["rfb:perguntao-2026:q002"]["origem"],
        disp["rfb:perguntao-2026:q002"]["status"],
    ) == ("manual", "aprovado")
    slide = disp["cp:treinamento-dirpf-2026:s01"]
    assert (slide["origem"], slide["status"]) == ("llm", "proposto")
    ids = [t["id"] for t in por_label["Trecho"]]
    assert ids == [
        t["id"]
        for t in [dict(n.props) for n in grafo(unidades, alvo=1500)[0] if n.label == "Trecho"]
    ]


def test_plano_nao_grava_nos_do_seed_e_respeita_donos() -> None:
    u = _u("rfb:perguntao-2026:q001", "Texto.", secoes_sugeridas=[11])
    plano = plano_fonte("rfb:manual-receita-federal", [u], "development")
    cyphers = [c["cypher"] for c in plano["comandos"]]
    assert not any("MERGE (n:Fonte" in c or "MERGE (n:SecaoDeclaracao" in c for c in cyphers)
    alvos = {c["params"]["alvo"] for c in plano["comandos"] if c["guarda"]}
    assert {"Fonte ausente (pré-requisito)", "SecaoDeclaracao ausente (pré-requisito)"} <= alvos
    assert {"Dispositivo de outra carga", "Trecho de outra carga"} <= alvos
    merges_rel = [c for c in cyphers if "MERGE (a)-[r:" in c]
    assert all("WHERE NOT EXISTS" in c and "{carga: $dono}" in c for c in merges_rel)
    assert not any("DETACH DELETE" in c for c in cyphers)  # nunca leva vínculo alheio junto
    assert plano["controle"] == "normativo-unidades:rfb:manual-receita-federal"


def test_um_plano_e_uma_versao_por_fonte() -> None:
    receita = _u("rfb:perguntao-2026:q001", "R.")
    treino = _u("cp:treinamento-dirpf-2026:s01", "T.", fonte_id="cp:manual-interno", tipo="slide")
    planos = planos_unidades([receita, treino], "development")
    assert [p["controle"] for p in planos] == [
        "normativo-unidades:rfb:manual-receita-federal",
        "normativo-unidades:cp:manual-interno",
    ]
    outra_receita = _u("rfb:perguntao-2026:q001", "R mudou.")
    planos2 = planos_unidades([outra_receita, treino], "development")
    assert planos2[0]["versao_carga"] != planos[0]["versao_carga"]
    assert planos2[1]["versao_carga"] == planos[1]["versao_carga"]


@pytest.mark.parametrize("alvo", [0, -1, 299])
def test_alvo_invalido_e_recusado(alvo: int) -> None:
    with pytest.raises(ValueError, match="inválido"):
        validar_alvo(alvo)
    if alvo <= 0:
        with pytest.raises(ValueError, match="inválido"):
            fatiar("texto não vazio", alvo)


def test_cli_recusa_tamanho_chunk_zero(capsys: pytest.CaptureFixture[str]) -> None:
    from irpf_ai.pipelines.__main__ import main

    with pytest.raises(SystemExit) as erro:
        main(["carga", "--tamanho-chunk", "0"])
    assert erro.value.code == 2
    assert "mínimo" in capsys.readouterr().err


def test_continuacao_cabe_no_alvo_e_opcionais_vao_como_null() -> None:
    texto = "001 — Pergunta?\n" + " ".join(f"Resposta parte {i} do tema." for i in range(300))
    nos, _ = grafo([_u("rfb:perguntao-2026:q001", texto)], alvo=1500)
    trechos = [n.props for n in nos if n.label == "Trecho"]
    assert len(trechos) > 2
    assert all(len(str(t["texto"])) <= 1500 for t in trechos)
    disp = next(n.props for n in nos if n.label == "Dispositivo")
    assert "pagina" in disp
    assert disp["pagina"] is None  # SET += remove a página que deixou de existir
