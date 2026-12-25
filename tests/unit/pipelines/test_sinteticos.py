from __future__ import annotations

import io
import json
import re
from collections import Counter
from pathlib import Path

import pytest
from pydantic import SecretStr

from irpf_ai.core.security import cnpj_valido, cpf_valido, pseudonimizar_cpf
from irpf_ai.pipelines import carga_remota
from irpf_ai.pipelines.carga import No, PlanoInvalidoError, Rel, comandos_merge, validar
from irpf_ai.pipelines.seed import DIR_PADRAO, carregar_seed
from irpf_ai.pipelines.sinteticos import (
    GABARITO_PADRAO,
    SPEC_PADRAO,
    Gerado,
    carregar_spec,
    cnpj_sintetico,
    cpf_sintetico,
    gabarito_yaml,
    gerar,
    plano_sintetico,
)

CHAVE = SecretStr("chave-de-teste-" + "x" * 32)


def _pseudo(cpf: str) -> str:
    return pseudonimizar_cpf(cpf, CHAVE)


@pytest.fixture(scope="module")
def gerado() -> Gerado:
    return gerar(carregar_spec(SPEC_PADRAO), _pseudo)


def _nos(g: Gerado, label: str) -> list[dict[str, object]]:
    return [dict(n.props) for n in g.nos if n.label == label]


def test_documentos_sinteticos_sao_validos_e_estaveis() -> None:
    for chave in ("alfa", "bruna", "zilda", "x" * 40):
        assert cpf_valido(cpf_sintetico(chave))
        assert cpf_sintetico(chave) == cpf_sintetico(chave)
    for chave in ("beta", "aurora", "omega"):
        assert cnpj_valido(cnpj_sintetico(chave))


def test_cobre_o_que_a_demo_e_o_verificador_precisam(gerado: Gerado) -> None:
    dossies = _nos(gerado, "Dossie")
    assert 6 <= len(dossies) <= 8
    assert {d["ano_calendario"] for d in dossies} == {2026}
    itens = _nos(gerado, "ItemPatrimonial")
    assert {i["natureza"] for i in itens} == {"ativo", "passivo"}
    paises = {i["pais"] for i in itens}
    assert "BR" in paises
    assert len(paises - {"BR"}) >= 2
    tipos = {i["tipo_codigo"] for i in itens}
    assert {
        "TI-IMOVEL",
        "TI-CONTA-APLICACAO",
        "TI-ACOES-CUSTODIA",
        "TI-PARTICIPACAO-SOCIETARIA",
    } <= tipos
    rels = Counter(r.tipo for r in gerado.rels)
    assert rels["DEPENDENTE_EM"] >= 1
    assert rels["PARENTE_DE"] >= 1
    assert rels["CONTRAPARTE"] >= 1
    assert len({f["natureza"] for f in _nos(gerado, "FatoFiscal")}) >= 5
    # itens sem nenhum documento, para itens_sem_documento ter o que mostrar
    com_doc = {r.para[1] for r in gerado.rels if r.tipo == "REFERE_SE_A"}
    assert len({i["id"] for i in itens} - com_doc) >= 3
    gab = gerado.gabarito
    assert len(gab["supressoes"]) >= 8
    assert {d["tipo"] for d in gab["divergencias"]} == {
        "valor", "saldo_ausente", "titularidade", "periodo"
    }  # fmt: skip
    assert all(s["verificacao"] and s["nota"] for s in gab["supressoes"])


def test_contrato_das_propriedades_lidas_pelo_sinapse(gerado: Gerado) -> None:
    for s in _nos(gerado, "Saldo"):
        assert re.fullmatch(r"\d{4}-12-31", str(s["data"]))
        assert s["moeda"] == "BRL"
        assert s["fonte_dado"] in {"declaracao", "documento"}
        # a declaração é sempre a custo; o documento pode estar a mercado (custódia, V09)
        assert s["base"] == "custo" or (s["fonte_dado"], s["base"]) == ("documento", "mercado")
        assert isinstance(s["valor"], float)
    for i in _nos(gerado, "ItemPatrimonial"):
        assert re.fullmatch(r"[A-Z]{2}", str(i["pais"]))
        assert str(i["tipo_codigo"]).startswith("TI-")
    for d in _nos(gerado, "Documento"):
        assert str(d["tipo_codigo"]).startswith("TD-")
        assert isinstance(d["ano_calendario"], int)
    for p in _nos(gerado, "PessoaFisica"):
        assert re.fullmatch(r"[0-9a-f]{64}", str(p["id_pseudonimo"]))
        assert str(p["id_sintetico"]).startswith("SINT-PF-")
        assert "sint" in str(p["rotulo"])
    assert all(str(d["id"]).startswith("SINT-CT-") for d in _nos(gerado, "Dossie"))


def test_cpf_nunca_sai_do_gerador(gerado: Gerado) -> None:
    texto = json.dumps(plano_sintetico(gerado, "development"), ensure_ascii=False)
    texto += gabarito_yaml(gerado)
    spec = carregar_spec(SPEC_PADRAO)
    for chave in spec.pessoas:
        assert cpf_sintetico(chave) not in texto


def test_determinismo_e_gabarito_versionado_em_dia(gerado: Gerado) -> None:
    outro = gerar(carregar_spec(SPEC_PADRAO), _pseudo)
    assert plano_sintetico(outro, "development") == plano_sintetico(gerado, "development")
    assert gerado.versao_carga.startswith("sint-")
    # o gabarito não depende da chave HMAC: pode ir para o git
    com_outra_chave = gerar(
        carregar_spec(SPEC_PADRAO), lambda c: pseudonimizar_cpf(c, SecretStr("o" * 40))
    )
    assert gabarito_yaml(com_outra_chave) == gabarito_yaml(gerado)
    assert GABARITO_PADRAO.read_text(encoding="utf-8") == gabarito_yaml(gerado), (
        "gabarito.yaml desatualizado: rode `pipelines sinteticos`"
    )


def test_plano_parametrizado_e_com_varredura(gerado: Gerado) -> None:
    plano = plano_sintetico(gerado, "development")
    assert plano["ambiente"] == "development"
    cyphers = [c["cypher"] for c in plano["comandos"]]
    parametros = ("$linhas", "$versao_carga", "$controle", "$valores", "$chaves", "$labels")
    assert all(any(p in c for p in parametros) for c in cyphers)
    # nenhum valor de dado embutido no Cypher
    for n in gerado.nos[:50]:
        assert not any(str(n.chave) in c for c in cyphers)
    assert any("DETACH DELETE" in c and "sintetico: true" in c for c in cyphers)
    assert "CargaControle" in cyphers[-1]
    assert all(c["params"]["versao_carga"] == gerado.versao_carga for c in plano["comandos"])


def test_validar_recusa_ponta_ausente_e_label_desconhecido() -> None:
    a = No("Dossie", "CT-900", {"id": "CT-900"})
    with pytest.raises(PlanoInvalidoError, match="ponta ausente"):
        validar([a], [Rel("CONTEM", ("Dossie", "CT-900"), ("FatoFiscal", "x"))])
    with pytest.raises(PlanoInvalidoError, match="label desconhecido"):
        validar([No("Cliente", "1", {"id": "1"})], [])
    with pytest.raises(PlanoInvalidoError, match="relação desconhecida"):
        validar([a], [Rel("DELETA_TUDO", ("Dossie", "CT-900"), ("Dossie", "CT-900"))])
    with pytest.raises(PlanoInvalidoError, match="chave repetida"):
        comandos_merge([a, a], [], extras={})


def test_executor_recusa_production_e_plano_de_outro_ambiente(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    plano = {"ambiente": "development", "versao_carga": "v", "comandos": []}
    for ambiente, esperado in (("production", "production"), ("staging", "development")):
        monkeypatch.setenv("APP_ENV", ambiente)
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(plano)))
        assert carga_remota.main() == 2
        assert esperado in capsys.readouterr().err


def test_executor_converte_datas() -> None:
    params = {"linhas": [{"props": {"data": "2026-12-31", "valor": 1.0}}]}
    carga_remota._converter_datas(params, ["data", "data_pagamento"])
    assert str(params["linhas"][0]["props"]["data"]) == "2026-12-31"
    assert type(params["linhas"][0]["props"]["data"]).__name__ == "date"


def test_spec_recusa_supressao_sem_gabarito(tmp_path: Path) -> None:
    from irpf_ai.pipelines.sinteticos import DocSpec

    with pytest.raises(ValueError, match="precisa de nota"):
        DocSpec(tipo="TD-ESCRITURA", suprimido=True)
    with pytest.raises(ValueError, match="supressão medida precisa de verificacao"):
        DocSpec(tipo="TD-ESCRITURA", suprimido=True, nota="x")
    with pytest.raises(ValueError, match="medido=false"):
        DocSpec(tipo="TD-ESCRITURA", suprimido=True, nota="x", verificacao="V02", medido=False)
    assert not DocSpec(tipo="TD-ESCRITURA", suprimido=True, nota="x", medido=False).medido


def test_identidade_nao_depende_da_chave_do_ambiente(gerado: Gerado) -> None:
    """A PSEUDONIMO_KEY muda por ambiente (e é rotacionada): só o HMAC muda, as chaves não."""
    outra = gerar(carregar_spec(SPEC_PADRAO), lambda c: pseudonimizar_cpf(c, SecretStr("z" * 40)))
    assert [(n.label, n.chave) for n in outra.nos] == [(n.label, n.chave) for n in gerado.nos]
    assert [(r.tipo, r.de, r.para) for r in outra.rels] == [
        (r.tipo, r.de, r.para) for r in gerado.rels
    ]
    pseudo = {n.chave: n.props["id_pseudonimo"] for n in gerado.nos if n.label == "PessoaFisica"}
    pseudo_outra = {
        n.chave: n.props["id_pseudonimo"] for n in outra.nos if n.label == "PessoaFisica"
    }
    assert pseudo.keys() == pseudo_outra.keys()
    assert all(pseudo[k] != pseudo_outra[k] for k in pseudo)


def test_plano_tem_guardas_e_varredura_antes_dos_merges(gerado: Gerado) -> None:
    comandos = plano_sintetico(gerado, "development")["comandos"]
    primeiro_merge = next(i for i, c in enumerate(comandos) if "MERGE (n:" in c["cypher"])
    guardas = [c for c in comandos if c["guarda"]]
    assert guardas
    assert all(comandos.index(g) < primeiro_merge for g in guardas)
    alvos = {g["params"]["alvo"] for g in guardas}
    assert {"Dossie.id", "PessoaFisica.id_sintetico", "PessoaFisica.id_pseudonimo"} <= alvos
    assert all("coalesce(n.sintetico, false) = false" in g["cypher"] for g in guardas)
    pre = [c for c in comandos[:primeiro_merge] if "DETACH DELETE" in c["cypher"]]
    assert pre
    assert all("sintetico: true" in c["cypher"] for c in pre)
    merges_pf = [c for c in comandos if "MERGE (n:PessoaFisica" in c["cypher"]]
    assert all("{id_sintetico: l.chave}" in c["cypher"] for c in merges_pf)


def test_cli_recusa_variaveis_de_outro_ambiente(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from irpf_ai.pipelines import __main__ as cli

    monkeypatch.setattr(cli, "get_settings", lambda: SimpleNamespace(app_env="development"))
    enviados: list[object] = []
    monkeypatch.setattr(cli, "executar_no_railway", lambda *a: enviados.append(a))
    gabarito = tmp_path / "gabarito.yaml"
    argv = ["sinteticos", "--env", "staging", "--carregar", "--data-dir", str(tmp_path)]
    with pytest.raises(SystemExit, match="destino 'staging'"):
        cli.main([*argv, "--gabarito", str(gabarito)])
    assert enviados == []
    assert not gabarito.exists()
    assert not list(tmp_path.rglob("plano-*.json"))


def test_todo_alvo_do_gabarito_resolve_nos_nos_gerados(gerado: Gerado) -> None:
    refs = {f"{n.label}:{n.chave}" for n in gerado.nos}
    gab = gerado.gabarito
    entradas = [*gab["supressoes"], *gab["divergencias"], *gab["atencao"], *gab["outros"]]
    assert entradas
    for e in entradas:
        assert e["alvo"] in refs, e
        assert e["dossie"] in {n.chave for n in gerado.nos if n.label == "Dossie"}, e
        assert str(e["alvo"]).split(":", 1)[1].startswith(e["dossie"]), e
    for d in gab["divergencias"]:
        assert d["documento"] in refs, d
    assert [o["alvo"] for o in gab["outros"]] == ["FatoFiscal:SINT-CT-002/fato/lucros-cayman"]


def test_sinalizado_da_v15_fica_em_atencao_fora_das_pendencias(gerado: Gerado) -> None:
    """ADR 0014: o sinalizado exige atenção humana, mas não é falta nem divergência. O gabarito o
    separa, para a medição não o misturar com supressões e divergências."""
    gab = gerado.gabarito
    assert [(a["verificacao"], a["alvo"], a["situacao"]) for a in gab["atencao"]] == [
        ("V15", "Dossie:SINT-CT-006", "sinalizado")
    ]
    medidos = [*gab["supressoes"], *gab["divergencias"], *gab["outros"], *gab["controles"]]
    assert not [m for m in medidos if m["verificacao"] == "V15"]


def test_v02_e_medida_so_sobre_itens_e_a_supressao_fora_do_gabarito_medido(
    gerado: Gerado,
) -> None:
    """Decisão do Maestro (#132): a V02 aponta itens. lucros-cayman (um fato) sai do gabarito
    medido para "outros", sem verificação: a causa é medida no item holding-cayman."""
    gab = gerado.gabarito
    v02 = [s for s in gab["supressoes"] if s["verificacao"] == "V02"]
    assert v02
    assert all(s["alvo"].startswith("ItemPatrimonial:") for s in v02)
    assert any(s["alvo"] == "ItemPatrimonial:SINT-CT-002/holding-cayman" for s in v02)
    fora = next(o for o in gab["outros"] if o["alvo"].endswith("/lucros-cayman"))
    assert (fora["verificacao"], fora["medido"]) == (None, False)
    assert fora["nota"].startswith("sem verificação de fato que confronte as demonstrações")


def test_casos_da_v09_na_abertura_e_controle_que_confere(gerado: Gerado) -> None:
    """V09 (#132): saldo inicial do documento (31/12 do ano anterior) contra a declaração anterior."""
    abertura = f"{gerado.gabarito['ano_calendario'] - 1}-12-31"
    casos = {
        (c["dossie"], c["tipo"]): c for c in gerado.gabarito["divergencias"]
        if c["verificacao"] == "V09"
    }  # fmt: skip
    assert {k: (c["situacao"], c["base_documento"]) for k, c in casos.items()} == {
        ("SINT-CT-001", "valor"): ("divergente", "custo"),
        ("SINT-CT-004", "saldo_ausente"): ("divergente", "custo"),
        ("SINT-CT-008", "valor"): ("inconclusivo", "mercado"),  # base diferente: nunca diverge
    }
    assert all(c["data"] == abertura for c in casos.values())
    assert casos[("SINT-CT-004", "saldo_ausente")]["declarado"] == 0.0
    saldos = _nos(gerado, "Saldo")
    documento = {str(s["id"]): s for s in saldos if s["fonte_dado"] == "documento"}
    assert all(str(s["data"]) == abertura for s in documento.values())
    # o controle do CT-005: o informe confere com a declaração anterior, na mesma base
    controle = documento[
        "SINT-CT-005/conta-aurora-e/saldo/2025-12-31/documento/TD-INFORME-FINANCEIRO"
    ]
    declarado = next(
        s for s in saldos if s["id"] == "SINT-CT-005/conta-aurora-e/saldo/2025-12-31/declaracao"
    )
    assert (controle["valor"], controle["base"]) == (declarado["valor"], "custo")
    # o item do saldo ausente não tem saldo declarado na abertura
    assert not any(
        s["id"] == "SINT-CT-004/conta-aurora-d/saldo/2025-12-31/declaracao" for s in saldos
    )


def test_controles_da_v14_no_gabarito_e_lucros_com_mes(gerado: Gerado) -> None:
    """V14 (#132, commit próprio do gabarito): a soma é por mês, então todo lucro de mais de
    R$ 50 mil traz a data do pagamento. Os controles (o que NÃO pode virar achado) entram no
    gabarito com alvo resolvido: R$ 50 mil exatos, duas empresas que só somadas passam do
    limite e o lucro acima do limite com ata."""
    refs = {f"{n.label}:{n.chave}" for n in gerado.nos}
    controles = gerado.gabarito["controles"]
    assert {(c["dossie"], c["verificacao"], c["alvo"]) for c in controles} == {
        ("SINT-CT-001", "V14", "FatoFiscal:SINT-CT-001/fato/lucros-beta"),
        ("SINT-CT-006", "V14", "FatoFiscal:SINT-CT-006/fato/lucros-beta-z-jun"),
        ("SINT-CT-006", "V14", "FatoFiscal:SINT-CT-006/fato/dividendos-boreal-z"),
    }
    assert all(c["alvo"] in refs and c["nota"] for c in controles)
    lucros = [f for f in _nos(gerado, "FatoFiscal") if f["natureza"] == "lucros_dividendos"]
    assert all("data_pagamento" in f for f in lucros if float(str(f["valor"])) > 50000)
    exato = next(f for f in lucros if str(f["id"]).endswith("/lucros-beta-z-jun"))
    assert exato["valor"] == 50000.0
    # o caso da V14 continua o mesmo alvo do gabarito, agora com o mês
    caso = next(f for f in lucros if str(f["id"]).endswith("/lucros-beta-z"))
    assert str(caso["data_pagamento"]).startswith("2026-04")


def test_controle_sai_de_documento_que_a_verificacao_confronta(gerado: Gerado) -> None:
    """Observação do Farol na #208: a regra só soma o que saiu de documento de um tipo do
    CONFRONTA dela. O controle em outro tipo fica fora da conta e não controla nada."""
    confronta = {v.codigo: set(v.confronta) for v in carregar_seed(DIR_PADRAO).verificacoes}
    tipo = {n.chave: n.props["tipo_codigo"] for n in gerado.nos if n.label == "Documento"}
    for c in gerado.gabarito["controles"]:
        docs = {tipo[r.para[1]] for r in gerado.rels
                if r.tipo == "EXTRAIDO_DE" and f"{r.de[0]}:{r.de[1]}" == c["alvo"]}  # fmt: skip
        assert docs & confronta[c["verificacao"]], f"{c['alvo']} sai só de {docs}"


def test_controle_so_em_fato_e_com_verificacao(tmp_path: Path) -> None:
    from irpf_ai.pipelines.sinteticos import FatoSpec

    with pytest.raises(ValueError, match="verificacao"):
        FatoSpec.model_validate(
            {"chave": "x", "natureza": "lucros_dividendos", "valor": 1.0,
             "controle": {"verificacao": "", "nota": "sem verificação"}}
        )  # fmt: skip
