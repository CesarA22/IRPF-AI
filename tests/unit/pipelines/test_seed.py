from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from irpf_ai.pipelines.carga import No, validar
from irpf_ai.pipelines.seed import (
    DIR_PADRAO,
    FONTE_DA_PASTA,
    Seed,
    carregar_pastas,
    carregar_seed,
    grafo,
    plano_seed,
)
from irpf_ai.pipelines.sinteticos import SPEC_PADRAO, carregar_spec


@pytest.fixture(scope="module")
def seed() -> Seed:
    return carregar_seed(DIR_PADRAO)


def test_nucleo_completo_e_integro(seed: Seed) -> None:
    assert len(seed.secoes) == 14
    assert [v.codigo for v in seed.verificacoes] == [f"V{n:02d}" for n in range(1, 16)]
    assert 8 <= len(seed.tipos_item) <= 10
    nos, rels = grafo(seed)
    validar(nos, rels)
    tipos = Counter(r.tipo for r in rels)
    assert set(tipos) == {"SUBSIDIA", "DECLARADO_EM", "CONFRONTA", "EXIGE"}


def test_nos_e_relacoes_aprovados_e_manuais(seed: Seed) -> None:
    """Relação sem status conta como proposta nas ferramentas do #13."""
    nos, rels = grafo(seed)
    propostos = [r for r in rels if r.props["status"] == "proposto"]
    for elemento in [*(n.props for n in nos), *(r.props for r in rels if r not in propostos)]:
        assert (elemento["origem"], elemento["status"]) == ("manual", "aprovado")
        assert elemento["carga"] == "seed-nucleo"  # dono explícito
    # a ÚNICA exceção: o CONFRONTA proposto, explícito no seed (o consultor aprova ou não)
    assert {(r.tipo, r.de[1], r.para[1]) for r in propostos} == {
        ("CONFRONTA", "V15", "TD-DEMONSTRACOES-CONTROLADA")
    }
    assert all(r.props["origem"] == "manual" and r.props["carga"] == "seed-nucleo"
               for r in propostos)  # fmt: skip
    exige = [r for r in rels if r.tipo == "EXIGE"]
    assert all("grupo" in r.props for r in exige)
    assert all("condicao" in r.props for r in exige)  # null explícito = incondicional
    incondicionais = [r for r in exige if r.props["condicao"] is None]
    assert len(incondicionais) >= len(
        seed.tipos_item
    )  # todo item tem ao menos um grupo incondicional


def test_sinteticos_usam_so_codigos_do_seed(seed: Seed) -> None:
    tds = {t.codigo for t in seed.tipos_documento}
    tis = {t: t_ for t_ in seed.tipos_item for t in [t_.codigo]}
    spec = carregar_spec(SPEC_PADRAO)
    for d in spec.dossies:
        for it in d.itens:
            assert it.tipo in tis, it.tipo
            esperado = "passivo" if it.tipo == "TI-DIVIDA-FINANCIAMENTO" else "ativo"
            assert tis[it.tipo].natureza == esperado
            assert all(doc.tipo in tds for doc in it.documentos), it.chave
        for f in d.fatos:
            assert all(doc.tipo in tds for doc in f.documentos), f.chave


def test_codigos_de_darf_so_confirmados(seed: Seed) -> None:
    confirmados = {"0190", "0246", "4600", "6015"}
    for v in seed.verificacoes:
        assert set(v.codigos_receita) <= confirmados, v.codigo


def test_integridade_recusa_referencia_quebrada(tmp_path: Path) -> None:
    for arquivo in DIR_PADRAO.glob("*.yaml"):
        (tmp_path / arquivo.name).write_text(arquivo.read_text(encoding="utf-8"), encoding="utf-8")
    exige = yaml.safe_load((tmp_path / "exige.yaml").read_text(encoding="utf-8"))
    exige["exige"][0]["documentos"].append({"tipo_documento": "TD-NAO-EXISTE", "grupo": "G9"})
    (tmp_path / "exige.yaml").write_text(
        yaml.safe_dump(exige, allow_unicode=True), encoding="utf-8"
    )
    with pytest.raises(ValidationError, match="TD-NAO-EXISTE inexistente"):
        carregar_seed(tmp_path)


def test_pasta_privada_entra_so_no_grafo(seed: Seed, tmp_path: Path) -> None:
    assert carregar_pastas(tmp_path / "nao-existe.yaml") == {}
    privado = tmp_path / "tipos_documento.yaml"
    privado.write_text("pastas:\n  TD-ESCRITURA: '5.9'\n", encoding="utf-8")
    pastas = carregar_pastas(privado)
    nos, _ = grafo(seed, pastas)
    escritura = next(n for n in nos if n.chave == "TD-ESCRITURA")
    assert escritura.props["pasta"] == "5.9"
    # a pasta cita a Fonte de onde veio: o manual interno do escritório (seed público)
    assert escritura.props["pasta_fonte"] == FONTE_DA_PASTA == "cp:manual-interno"
    assert any(n.label == "Fonte" and n.chave == FONTE_DA_PASTA for n in nos)
    sem_pasta = next(n for n in nos if n.chave == "TD-DARF")
    assert "pasta_fonte" not in sem_pasta.props
    plano = plano_seed(seed, "development", pastas)
    assert plano["versao_carga"] != plano_seed(seed, "development")["versao_carga"]
    assert all("pasta" not in t.model_dump() for t in seed.tipos_documento)


def test_plano_preserva_propriedades_de_outras_etapas(seed: Seed) -> None:
    plano = plano_seed(seed, "development")
    merges = [
        c["cypher"] for c in plano["comandos"] if "MERGE" in c["cypher"] and "UNWIND" in c["cypher"]
    ]
    assert merges
    assert all("+= l.props" in c for c in merges)  # não apaga o embedding gravado depois
    assert any(":Normativo" in c for c in merges)
    varredura = [c for c in plano["comandos"] if "DELETE" in c["cypher"]]
    assert all(c["params"].get("carga") == "seed-nucleo" for c in varredura)
    # campos opcionais geridos vão como null (SET += remove); pasta só com o seed privado
    verif = next(n for n in plano_seed_nos(seed) if n.chave == "V01")
    assert "ano_inicio" in verif.props
    assert verif.props["ano_inicio"] is None
    assert all("pasta" not in n.props for n in plano_seed_nos(seed) if n.label == "TipoDocumento")


def plano_seed_nos(seed: Seed) -> list[No]:
    return grafo(seed)[0]


def test_confronta_proposto_da_v15_para_as_demonstracoes_da_controlada(seed: Seed) -> None:
    """Decisão do Maestro (#132, V15): o lucro de controlada no exterior entra na soma dos
    rendimentos; o documento dele, as demonstrações, entra no CONFRONTA da V15 como PROPOSTO:
    enquanto o consultor não aprova, a regra não o cobra e o mostra como proposto."""
    v15 = next(v for v in seed.verificacoes if v.codigo == "V15")
    assert v15.confronta_propostos == ["TD-DEMONSTRACOES-CONTROLADA"]
    assert "TD-DEMONSTRACOES-CONTROLADA" not in v15.confronta


@pytest.mark.parametrize(
    ("propostos", "erro"),
    [(["TD-NAO-EXISTE"], "TD-NAO-EXISTE inexistente"),
     (["TD-INFORME-RENDIMENTOS-PJ"], "aprovado e proposto")],
)  # fmt: skip
def test_confronta_proposto_inexistente_ou_repetido_e_recusado(
    tmp_path: Path, propostos: list[str], erro: str
) -> None:
    for arquivo in DIR_PADRAO.glob("*.yaml"):
        (tmp_path / arquivo.name).write_text(arquivo.read_text(encoding="utf-8"), encoding="utf-8")
    dados = yaml.safe_load((tmp_path / "verificacoes.yaml").read_text(encoding="utf-8"))
    v15 = next(v for v in dados["verificacoes"] if v["codigo"] == "V15")
    v15["confronta_propostos"] = propostos
    (tmp_path / "verificacoes.yaml").write_text(
        yaml.safe_dump(dados, allow_unicode=True), encoding="utf-8"
    )
    with pytest.raises(ValidationError, match=erro):
        carregar_seed(tmp_path)
