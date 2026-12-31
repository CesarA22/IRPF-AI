"""Conjunto sintético e avaliação do Classificador primário (#92)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from evals.classificador import __main__ as cli
from evals.classificador import avaliacao, conjuntos, medicoes, sinteticos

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


def test_todo_tipo_classificavel_do_seed_tem_cenario() -> None:
    classificaveis = {t.codigo for t in SEED.tipos_documento if t.classificavel is not False}
    assert {c.tipo for c in CENARIOS} == classificaveis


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


@pytest.mark.parametrize(
    ("caminho", "estrito"),
    [
        (conjuntos.ORIGINAL, True),
        # O holdout foi escrito à parte, com números de documento inventados e realistas
        # (título de eleitor, NIRE, processo, inscrição imobiliária, número do DARF). Não são
        # CPF e não identificam ninguém: a guarda dele é "sem CPF e só CNPJ válido".
        (conjuntos.HOLDOUT, False),
    ],
)
def test_conjuntos_congelados_sem_cpf_nem_documento_em_claro(caminho: Path, estrito: bool) -> None:
    if not caminho.is_file():
        pytest.skip("conjunto ainda não congelado")
    _, casos = conjuntos.carregar(caminho)
    for caso in casos:
        assert all(re.fullmatch(r"[0-9a-f]{64}", m) for m in caso.doc.membros), caso.id
        for pagina in caso.doc.paginas:
            fora = re.sub(r"<cpf:[0-9a-f]{64}>", " ", pagina)
            cnpjs = re.findall(r"\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}", fora)
            assert all(cnpj_valido(c) for c in cnpjs), caso.id
            fora = re.sub(r"\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}", " ", fora)
            assert not contem_cpf(fora), caso.id
            if estrito:
                assert not parece_documento(fora), caso.id
            assert "{" not in pagina, caso.id


def test_lote2_sem_cpf_e_so_cnpj_valido() -> None:
    """Lote 2, escrito à parte: números de documento inventados são permitidos (como no
    holdout); CPF não."""
    casos = sinteticos.gerar(sinteticos.carregar(sinteticos.CENARIOS_LOTE2))
    assert len(casos) == 279
    for caso in casos:
        for pagina in caso.doc.paginas:
            fora = re.sub(r"<cpf:[0-9a-f]{64}>", " ", pagina)
            cnpjs = re.findall(r"\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}", fora)
            assert all(cnpj_valido(c) for c in cnpjs), caso.id
            fora = re.sub(r"\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}", " ", fora)
            assert not contem_cpf(fora), caso.id
            assert "{" not in pagina, caso.id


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
    texto = "\n".join(avaliacao.detalhes([certa, errada]))
    assert "| 8 | 1 | 2 | 100,0% | 50,0% |" in texto


def test_relatorio_diz_a_cobertura_da_pasta() -> None:
    parcial = avaliacao.avaliar(CASOS, _tax({"TD-DARF": "P"}))
    n_darf = sum(c.cenario.tipo == "TD-DARF" for c in CASOS)
    texto = "\n".join(avaliacao.detalhes(parcial))
    assert f"conferida em {n_darf} de {len(CASOS)} casos" in texto
    assert "PARCIAL" in texto
    assert "P\n" not in texto
    total = "\n".join(avaliacao.detalhes(avaliacao.avaliar(CASOS, _tax(PASTAS))))
    assert f"nos {len(CASOS)} casos" in total
    nenhum = "\n".join(avaliacao.detalhes(avaliacao.avaliar(CASOS, _tax())))
    assert "SEM seed privado" in nenhum


def _tres(holdout: bool = True) -> str:
    tax = _tax(PASTAS)
    _, original = conjuntos.carregar(conjuntos.ORIGINAL)
    # holdout de mentira só para o formato: as 6 primeiras variantes do desenvolvimento
    falso = avaliacao.avaliar(CASOS[:6], tax) if holdout else None
    return avaliacao.relatorio(
        original=avaliacao.avaliar(original, tax),
        desenvolvimento=avaliacao.avaliar(CASOS, tax),
        holdout=falso,
        origem="teste",
    )


def test_relatorio_mostra_os_tres_conjuntos_e_a_meta_so_no_holdout() -> None:
    texto = _tres()
    assert "| Original do #111 (congelado) | 129 |" in texto
    assert f"| Desenvolvimento (lotes 1 e 2) | {len(CASOS)} |" in texto
    assert "| **Holdout (congelado)** | 6 |" in texto
    assert texto.count("Meta:") == 1
    assert "no holdout" in texto.split("Meta:")[1].splitlines()[0]
    assert "PASTA-SECRETA" not in texto
    assert "cpf:" not in texto


def test_holdout_so_aparece_agregado() -> None:
    texto = _tres()
    agregado = texto.split("### Holdout por seção")[1].split("### Desenvolvimento")[0]
    for s in range(1, 15):
        assert f"\n| {s} | " in agregado
    assert "/limpo" not in agregado  # nenhum caso listado
    assert "Por tipo" not in agregado


def test_sem_holdout_a_meta_nao_e_medida() -> None:
    texto = _tres(holdout=False)
    assert "Meta: não medida (holdout ausente)." in texto


def test_conjunto_original_do_pr111_congelado() -> None:
    origem, casos = conjuntos.carregar(conjuntos.ORIGINAL)
    assert "b735838" in origem
    assert len(casos) == 129
    assert all(len(c.doc.membros) == 1 for c in casos)
    # o titular é o pseudônimo que o gerador do #111 pôs no texto; só os dois cenários de
    # informe de PJ sem {token} no corpo não o mostram
    sem_token = {
        c.cenario.id
        for c in casos
        if not any(f"<cpf:{t}>" in p for t in c.doc.membros for p in c.doc.paginas)
    }
    assert sem_token == {"informe-pj-dividendos", "informe-pj-em-revisao"}


def test_congelar_e_carregar_preservam_campos(tmp_path: Path) -> None:
    caminho = tmp_path / "c.json"
    escolhidos = [c for c in CASOS if c.doc.campos][:4]
    conjuntos.congelar(escolhidos, caminho, conjunto="t", origem="teste")
    _, lidos = conjuntos.carregar(caminho)
    assert [c.doc for c in lidos] == [c.doc for c in escolhidos]
    assert [c.cenario.secoes for c in lidos] == [c.cenario.secoes for c in escolhidos]


def test_cli_grava_json_sem_pasta(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    privado = tmp_path / "privado.yaml"
    privado.write_text("pastas:\n  TD-DARF: PASTA-SECRETA-DARF\n", encoding="utf-8")
    saida = tmp_path / "r.json"
    assert cli.main(["--privado", str(privado), "--json", str(saida)]) == 0
    bruto = saida.read_text(encoding="utf-8")
    assert "PASTA-SECRETA" not in bruto
    assert "cpf:" not in bruto
    dados = json.loads(bruto)
    assert len(dados) == len(CASOS) + 279  # lotes 1 e 2 do desenvolvimento
    assert {"caso", "situacao", "secoes_esperadas", "secoes_propostas"} <= set(dados[0])


# ------------------------------------ holdout só nos marcos (ajuste de método do Maestro, #92)


def _marco(n: int, estrito: str = "61,8%") -> medicoes.Medicao:
    return medicoes.Medicao(n, "2026-12-23T00:57Z", f"marco {n}", estrito, "72,6%", "80,1%", 11, 26)


def test_sem_medicao_o_relatorio_mostra_o_ultimo_marco_e_a_contagem() -> None:
    tax = _tax(PASTAS)
    texto = avaliacao.relatorio(
        original=avaliacao.avaliar(CASOS[:3], tax),
        desenvolvimento=avaliacao.avaliar(CASOS[:3], tax),
        holdout=None,
        origem="teste",
        medicoes=[_marco(1, "45,2%"), _marco(2), _marco(3, "não exibido")],
    )
    assert "| **Holdout (congelado), último marco: medição 2** | — | 61,8% |" in texto
    assert "não atingida (61,8%, no último marco: marco 2)" in texto
    assert "Holdout medido 3 vezes desde o congelamento; NÃO medido nesta execução" in texto
    assert texto.count("Meta:") == 1


def test_com_medicao_o_relatorio_diz_qual_medicao_e() -> None:
    tax = _tax(PASTAS)
    texto = avaliacao.relatorio(
        original=avaliacao.avaliar(CASOS[:3], tax),
        desenvolvimento=avaliacao.avaliar(CASOS[:3], tax),
        holdout=avaliacao.avaliar(CASOS[:6], tax),
        origem="teste",
        medicoes=[_marco(1), _marco(2)],
    )
    assert "Holdout medido 2 vezes desde o congelamento; esta é a medição 2" in texto


def test_registro_versionado_e_sequencial_e_so_agregado() -> None:
    registradas = medicoes.carregar()
    assert [m.n for m in registradas] == list(range(1, len(registradas) + 1))
    assert len(registradas) >= 11
    bruto = medicoes.REGISTRO.read_text(encoding="utf-8")
    assert "cpf:" not in bruto
    assert "/limpo" not in bruto  # nenhum caso


def test_cli_sem_marco_nao_mede_o_holdout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def proibido(*_: object, **__: object) -> None:
        raise AssertionError("o holdout não pode ser medido fora de um marco")

    monkeypatch.setattr(cli.conjuntos, "HOLDOUT", tmp_path / "nao-existe.json")
    carregar_original = cli.conjuntos.carregar
    monkeypatch.setattr(
        cli.conjuntos,
        "carregar",
        lambda c: proibido() if c == tmp_path / "nao-existe.json" else carregar_original(c),
    )
    registro = tmp_path / "medicoes.yaml"
    assert cli.main(["--registro", str(registro)]) == 0
    assert not registro.exists()


def test_cli_no_marco_mede_e_registra(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # um holdout de mentira, para o teste nunca medir o holdout de verdade
    falso = tmp_path / "holdout.json"
    conjuntos.congelar(CASOS[:6], falso, conjunto="holdout-de-teste", origem="teste")
    monkeypatch.setattr(cli.conjuntos, "HOLDOUT", falso)
    registro = tmp_path / "medicoes.yaml"
    registro.write_text("# cabeçalho preservado\nmedicoes: []\n", encoding="utf-8")
    assert cli.main(["--registro", str(registro), "--holdout-marco", "PR #999"]) == 0
    assert registro.read_text(encoding="utf-8").startswith("# cabeçalho preservado\n")
    (m,) = medicoes.carregar(registro)
    assert (m.n, m.contexto) == (1, "PR #999")
    assert m.estrito.endswith("%")
    assert cli.main(["--registro", str(registro), "--holdout-marco", "demo"]) == 0
    assert [x.n for x in medicoes.carregar(registro)] == [1, 2]


def test_cli_recusa_marco_ja_medido_sem_ler_o_holdout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    falso = tmp_path / "holdout.json"
    conjuntos.congelar(CASOS[:6], falso, conjunto="holdout-de-teste", origem="teste")
    monkeypatch.setattr(cli.conjuntos, "HOLDOUT", falso)
    leituras: list[Path] = []
    carregar_original = cli.conjuntos.carregar

    def contar(caminho: Path) -> Any:
        if caminho == falso:
            leituras.append(caminho)
        return carregar_original(caminho)

    monkeypatch.setattr(cli.conjuntos, "carregar", contar)
    registro = tmp_path / "medicoes.yaml"
    chamada = ["--registro", str(registro), "--holdout-marco", "PR #999"]
    assert cli.main(chamada) == 0
    assert cli.main(chamada) != 0  # o mesmo marco: recusado
    assert cli.main([*chamada[:-1], "pr  #999"]) != 0  # caixa e espaços não driblam
    assert len(leituras) == 1
    assert len(medicoes.carregar(registro)) == 1
    with pytest.raises(SystemExit):
        cli.main([*chamada, "--forcar"])  # sem justificativa
    assert len(leituras) == 1
    assert cli.main([*chamada, "--forcar", "--justificativa", "conferência pedida"]) == 0
    assert len(leituras) == 2
    primeira, segunda = medicoes.carregar(registro)
    assert (primeira.leituras_do_marco, primeira.justificativa) == (1, None)
    assert (segunda.n, segunda.leituras_do_marco) == (2, 2)
    assert segunda.justificativa == "conferência pedida"


def test_leitura_fora_de_marco_conta_mas_nao_e_o_numero_da_meta() -> None:
    tax = _tax(PASTAS)
    fora = medicoes.Medicao(3, "x", "fora de marco", "99,0%", "99,0%", "99,0%", 0, 0, marco=False)
    texto = avaliacao.relatorio(
        original=avaliacao.avaliar(CASOS[:3], tax),
        desenvolvimento=avaliacao.avaliar(CASOS[:3], tax),
        holdout=None,
        origem="teste",
        medicoes=[_marco(1), _marco(2), fora],
    )
    assert "último marco: medição 2" in texto
    assert "não atingida (61,8%" in texto
    assert "Holdout medido 3 vezes" in texto


def test_registro_tem_a_leitura_acidental_fora_de_marco() -> None:
    fora = [m for m in medicoes.carregar() if not m.marco]
    assert [m.n for m in fora] == [12]
    assert fora[0].justificativa
