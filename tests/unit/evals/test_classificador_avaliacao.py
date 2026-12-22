"""Conjunto sintético e avaliação do Classificador primário (#92)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from evals.classificador import __main__ as cli
from evals.classificador import avaliacao, sinteticos

from irpf_ai.agents.classificador import taxonomia
from irpf_ai.agents.classificador.modelos import Classificacao
from irpf_ai.core.security import cnpj_valido, contem_cpf, parece_documento
from irpf_ai.pipelines.seed import DIR_PADRAO, carregar_seed

SEED = carregar_seed(DIR_PADRAO)
PASTAS = {t.codigo: f"PASTA-SECRETA-{i}" for i, t in enumerate(SEED.tipos_documento)}
CENARIOS = sinteticos.carregar()
CASOS = sinteticos.gerar(CENARIOS)


def _tax(pastas: dict[str, str] | None = None) -> taxonomia.Taxonomia:
    return taxonomia.de_seed(SEED, pastas)


def test_tres_variantes_por_cenario_e_ids_unicos() -> None:
    assert len(CASOS) == 3 * len(CENARIOS)
    assert len({c.id for c in CASOS}) == len(CASOS)
    assert len({c.doc.id for c in CASOS}) == len(CASOS)


def test_gabarito_so_com_tipos_e_secoes_do_seed() -> None:
    codigos = {t.codigo for t in SEED.tipos_documento}
    for c in CENARIOS:
        assert c.tipo in codigos
        assert c.secoes
        assert all(1 <= n <= 14 for n in c.secoes)


def test_todo_tipo_do_seed_tem_cenario() -> None:
    assert {c.tipo for c in CENARIOS} == {t.codigo for t in SEED.tipos_documento}


def test_texto_sintetico_sem_cpf_nem_documento_em_claro() -> None:
    """Fora o pseudônimo (64 hex, como a ingestão entrega) e o CNPJ sintético de empresa
    fictícia (a ingestão não pseudonimiza CNPJ), nenhum identificador."""
    for caso in CASOS:
        for pagina in caso.doc.paginas:
            tokens = re.findall(r"<cpf:([^>]*)>", pagina)
            assert all(re.fullmatch(r"[0-9a-f]{64}", t) for t in tokens), caso.id
            fora = re.sub(r"<cpf:[0-9a-f]{64}>", " ", pagina)
            cnpjs = re.findall(r"\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}", fora)
            assert all(cnpj_valido(c) for c in cnpjs), caso.id
            fora = re.sub(r"\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}", " ", fora)
            assert not contem_cpf(fora), caso.id
            assert not parece_documento(fora), caso.id
            assert "{" not in pagina, caso.id  # placeholder esquecido


def test_geracao_deterministica() -> None:
    assert sinteticos.gerar(CENARIOS) == CASOS
    assert sinteticos.gerar(CENARIOS, semente=8) != CASOS


def test_valor_de_campo_booleano_e_recusado() -> None:
    with pytest.raises(ValueError, match="booleano"):
        sinteticos._valor(True)


# ---------------------------------------------------------------- situação


def _c(tipo: str | None, secoes: tuple[int, ...], pasta: str | None = None) -> Classificacao:
    return Classificacao(
        documento_id="d",
        tipo_codigo=tipo,
        secoes=secoes,
        pasta=pasta,
        camada="regra_titulo" if tipo else "nenhuma",
        confianca=0.9 if tipo else 0.0,
        justificativa=(),
        fontes=(),
        abstencao=None if tipo else "x",
    )


@pytest.mark.parametrize(
    ("tipo", "secoes", "pasta", "esperado"),
    [
        ("TD-DARF", (8,), "P", "exato"),
        ("TD-DARF", (8, 12), "P", "cobre"),
        ("TD-DARF", (12,), "P", "secao_faltando"),
        ("TD-IPTU", (8,), "P", "errado"),
        ("TD-DARF", (8,), "OUTRA", "errado"),
        (None, (), None, "abstencao"),
    ],
)
def test_situacao(
    tipo: str | None, secoes: tuple[int, ...], pasta: str | None, esperado: str
) -> None:
    caso = next(c for c in CASOS if c.cenario.id == "darf-carne-leao")
    tax = _tax({"TD-DARF": "P"})
    assert avaliacao.situacao(caso, _c(tipo, secoes, pasta), tax) == esperado


# ---------------------------------------------------------------- números (guarda de regressão)


def test_casos_tipicos_exatos_e_nenhuma_proposta_errada() -> None:
    resultados = avaliacao.avaliar(CASOS, _tax(PASTAS))
    tipicos = avaliacao.resumir([r for r in resultados if r.caso.cenario.limite is None])
    assert tipicos.estrito == 1.0
    geral = avaliacao.resumir(resultados)
    assert geral.contagem["errado"] == 0
    assert geral.contagem["secao_faltando"] == 0
    assert geral.cobertura >= avaliacao.META
    assert avaliacao.acerto_do_tipo(resultados) >= avaliacao.META


def test_tipo_do_gabarito_fora_da_taxonomia_falha_alto() -> None:
    tax = _tax()
    sem_darf = type(tax)({k: v for k, v in tax.tipos.items() if k != "TD-DARF"}, tax.fora_do_escopo)
    with pytest.raises(ValueError, match="TD-DARF"):
        avaliacao.avaliar(CASOS, sem_darf)


def _resultado(cenario: str, tipo: str | None, secoes: tuple[int, ...]) -> avaliacao.Resultado:
    caso = next(c for c in CASOS if c.cenario.id == cenario)
    c = _c(tipo, secoes)
    return avaliacao.Resultado(caso, c, avaliacao.situacao(caso, c, _tax()))


def test_precisao_por_secao_conta_toda_proposta_com_a_secao() -> None:
    # Resultados construídos: não dependem das regras. A relação de DARFs está certa; o
    # recibo escolar saiu como relação de DARFs (tipo errado) com as mesmas seções.
    certa = _resultado("relacao-darfs", "TD-RELACAO-DARFS", (8, 13))
    errada = _resultado("recibo-escola", "TD-RELACAO-DARFS", (8, 13))
    assert (certa.situacao, errada.situacao) == ("exato", "errado")
    linhas = {s: resto for s, *resto in avaliacao.por_secao([certa, errada])}
    for s in (8, 13):
        no_gabarito, propostas, acertos, _, _ = linhas[s]
        assert (no_gabarito, propostas, acertos) == (1, 2, 1)
    assert linhas[9][:3] == [1, 0, 0]
    texto = avaliacao.relatorio([certa, errada], origem="teste")
    assert "| 8 | 1 | 2 | 100,0% | 50,0% |" in texto


def test_relatorio_diz_a_cobertura_da_pasta() -> None:
    parcial = avaliacao.avaliar(CASOS, _tax({"TD-DARF": "P"}))
    n_darf = sum(c.cenario.tipo == "TD-DARF" for c in CASOS)
    texto = avaliacao.relatorio(parcial, origem="teste")
    assert f"conferida em {n_darf} de {len(CASOS)} casos" in texto
    assert "PARCIAL" in texto
    assert "P\n" not in texto
    total = avaliacao.relatorio(avaliacao.avaliar(CASOS, _tax(PASTAS)), origem="teste")
    assert f"nos {len(CASOS)} casos" in total
    nenhum = avaliacao.relatorio(avaliacao.avaliar(CASOS, _tax()), origem="teste")
    assert "SEM seed privado" in nenhum


def test_relatorio_por_secao_sem_pasta_nem_texto() -> None:
    resultados = avaliacao.avaliar(CASOS, _tax(PASTAS))
    texto = avaliacao.relatorio(resultados, origem="teste")
    for s in range(1, 15):
        assert f"\n| {s} | " in texto
    assert "PASTA-SECRETA" not in texto
    assert "cpf:" not in texto
    assert "Acerto estrito" in texto
    assert "Acerto por cobertura" in texto
    # a meta vale só pelo estrito (ADR 0008): uma conclusão por relatório
    assert texto.count("meta 90,0%") == 1
    assert "(informativo, sem meta)" in texto


def test_cli_grava_json_sem_pasta(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    privado = tmp_path / "privado.yaml"
    privado.write_text("pastas:\n  TD-DARF: PASTA-SECRETA-DARF\n", encoding="utf-8")
    saida = tmp_path / "r.json"
    assert cli.main(["--privado", str(privado), "--json", str(saida)]) == 0
    bruto = saida.read_text(encoding="utf-8")
    assert "PASTA-SECRETA" not in bruto
    assert "cpf:" not in bruto
    dados = json.loads(bruto)
    assert len(dados) == len(CASOS)
    assert {"caso", "situacao", "secoes_esperadas", "secoes_propostas"} <= set(dados[0])
