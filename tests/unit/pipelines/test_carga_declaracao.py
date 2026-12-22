"""Declaração lida pelo parser → plano do Grafo 2 (#18 parte 2). Sem Neo4j e sem OpenAI."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from irpf_ai.pipelines.declaracao import parser
from irpf_ai.pipelines.declaracao.carga import (
    DONO,
    NaoCarregavelError,
    carregar_mapeamento,
    ids_sinteticos,
    mapear,
    pais_iso,
    plano_declaracao,
    tipo_item,
)
from irpf_ai.pipelines.declaracao.sintetica import DeclaracaoSintetica, completa, de_spec
from irpf_ai.pipelines.sinteticos import SPEC_PADRAO, carregar_spec

MAPA = carregar_mapeamento()
SPEC = carregar_spec(SPEC_PADRAO)


def _pseudo(chave: str = "a") -> Any:
    return lambda cpf: hashlib.sha256(f"{chave}|{cpf}".encode()).hexdigest()


def _ler(dec: DeclaracaoSintetica) -> tuple[parser.DeclaracaoExtraida, str]:
    pdf = dec.pdf()
    return parser.extrair(pdf), hashlib.sha256(pdf).hexdigest()


def _mapear(dec: DeclaracaoSintetica, **kw: Any) -> Any:
    d, h = _ler(dec)
    return mapear(d, h, pseudonimizar=kw.pop("pseudonimizar", _pseudo()), mapeamento=MAPA, **kw)


# --------------------------------------------------------------------- portão


def test_revisao_e_sem_texto_nunca_carregam() -> None:
    dec = completa()
    dec.totais_adulterados["bens"] = [Decimal("1.00"), Decimal("2.00")]
    d, h = _ler(dec)
    assert d.status == "revisao"
    with pytest.raises(NaoCarregavelError, match="só declaração 'ok'"):
        mapear(d, h, pseudonimizar=_pseudo(), mapeamento=MAPA)
    vazia = parser.DeclaracaoExtraida(status="sem_texto")
    with pytest.raises(NaoCarregavelError, match="sem_texto"):
        mapear(vazia, h, pseudonimizar=_pseudo(), mapeamento=MAPA)


def test_sem_nome_lido_nao_carrega() -> None:
    d, h = _ler(completa())
    d.nome = None
    with pytest.raises(NaoCarregavelError, match="nome do titular não lido"):
        mapear(d, h, pseudonimizar=_pseudo(), mapeamento=MAPA)


# ----------------------------------------------------------------- mapeamento


def test_mapeamento_da_declaracao_completa() -> None:
    m = _mapear(completa())
    assert m.dossie.startswith("DEC-2026-")
    assert not m.sintetico
    rotulos = Counter(n.label for n in m.nos)
    assert rotulos == {"Dossie": 1, "Documento": 1, "ItemPatrimonial": 4, "Saldo": 8,
                       "FatoFiscal": 4}  # fmt: skip
    itens = {n.chave: n.props for n in m.nos if n.label == "ItemPatrimonial"}
    assert [i["tipo_codigo"] for i in itens.values()] == [
        "TI-IMOVEL", "TI-CONTA-APLICACAO", "TI-APLICACAO-EXTERIOR", "TI-DIVIDA-FINANCIAMENTO",
    ]  # fmt: skip
    assert [i.get("pais") for i in itens.values()] == ["BR", "BR", "US", None]
    divida = next(k for k in itens if "/divida/11-" in k)
    assert itens[divida]["natureza"] == "passivo"
    saldos = {n.chave: n.props for n in m.nos if n.label == "Saldo"}
    conta_id = next(k for k, v in itens.items() if v["identificador"].startswith("Conta corrente"))
    conta = saldos[f"{conta_id}/saldo/2025-12-31/declaracao"]
    assert (conta["valor"], conta["base"], conta["fonte_dado"]) == (78150.40, "custo", "declaracao")
    assert f"{conta_id}/saldo/2024-12-31/declaracao" in saldos
    origem = [r for r in m.rels if r.tipo == "EXTRAIDO_DE"]
    assert len(origem) == 8 + 4  # cada saldo e cada fato, com página e confiança 1,0
    assert all(r.props["confianca"] == 1.0 and r.props["pagina"] >= 1 for r in origem)
    doc = next(n for n in m.nos if n.label == "Documento")
    assert doc.props["tipo_codigo"] == "TD-DECLARACAO-ANTERIOR"
    fatos = Counter(n.props["natureza"] for n in m.nos if n.label == "FatoFiscal")
    assert fatos == {"rendimento_tributavel_pj": 2, "pagamento_dedutivel": 1,
                     "pagamento_divida": 1}  # fmt: skip
    assert {n.label for n in m.compartilhados} == {"PessoaFisica", "PessoaJuridica"}
    assert Counter(n.label for n in m.compartilhados)["PessoaFisica"] == 2  # titular + dependente


def test_beneficiario_pessoa_fisica_entra_so_por_pseudonimo() -> None:
    dec = completa()
    dec.pagamentos = [("10", "Dra. Sintética Exemplo", "111.444.777-35",
                       [Decimal("3200.00"), Decimal("0.00")])]  # fmt: skip
    m = _mapear(dec)
    bruto = json.dumps([[n.props for n in [*m.nos, *m.compartilhados]],
                        [r.props for r in m.rels]], ensure_ascii=False)  # fmt: skip
    assert "Sintética Exemplo" not in bruto
    contraparte = next(
        r for r in m.rels if r.tipo == "CONTRAPARTE" and "/fato/pagamento/" in str(r.de[1])
    )
    assert contraparte.para[0] == "PessoaFisica"


def test_regras_de_tipo_e_pais() -> None:
    assert tipo_item(MAPA, "04", "02", exterior=False) == "TI-CONTA-APLICACAO"
    assert tipo_item(MAPA, "06", "01", exterior=True) == "TI-APLICACAO-EXTERIOR"
    assert tipo_item(MAPA, "03", "02", exterior=False) == "TI-PARTICIPACAO-SOCIETARIA"
    assert tipo_item(MAPA, "03", "02", exterior=True) is None  # controle não se infere
    assert tipo_item(MAPA, "02", "01", exterior=False) is None
    assert pais_iso(MAPA, "137", "CAYMAN, ILHAS") == "KY"
    with pytest.raises(NaoCarregavelError, match="sem mapeamento"):
        pais_iso(MAPA, "999", "ATLANTIDA")
    with pytest.raises(NaoCarregavelError, match="não confere"):
        pais_iso(MAPA, "249", "PORTUGAL")


# ----------------------------------------------------------------------- PII


@pytest.mark.parametrize(
    "discriminacao",
    [
        "Apartamento recebido de 111.444.777-35 em 2015",
        "Conta conjunta com titular 11144477735 no Banco Aurora",
        "Apartamento em nome de Contribuinte Sintético, matrícula 1",
        "Quotas de CONTRIBUINTE SINTETICO na Beta",
    ],
)
def test_cpf_ou_nome_em_claro_abortam(discriminacao: str) -> None:
    dec = completa()
    g, c, _, pais, a, b = dec.bens[0]
    dec.bens[0] = (g, c, discriminacao, pais, a, b)
    with pytest.raises(NaoCarregavelError, match="em claro"):
        _mapear(dec)


def test_cnpj_e_numeros_que_nao_sao_cpf_passam() -> None:
    dec = completa()
    g, c, _, pais, a, b = dec.bens[0]
    dec.bens[0] = (g, c, "Quotas da empresa 11222333000181, contrato 12345678901", pais, a, b)
    _mapear(dec)  # 12345678901 tem DV inválido; CNPJ tem 14 dígitos


def test_plano_nao_carrega_cpf_nem_nome() -> None:
    dec = completa()
    pl = plano_declaracao(_mapear(dec), "development")
    bruto = json.dumps(pl, ensure_ascii=False)
    for cpf in (dec.cpf, *(x[3] for x in dec.dependentes)):
        assert cpf not in bruto
        assert cpf.replace(".", "").replace("-", "") not in bruto
    assert dec.nome not in bruto


# ------------------------------------------------------------------- sintético


def test_modo_sintetico_usa_id_estavel_do_11() -> None:
    decs = de_spec(SPEC)
    m = _mapear(decs["CT-001"], sinteticos=ids_sinteticos(SPEC))
    assert m.sintetico
    assert m.dossie == "SINT-DEC-2026-alfa"
    pessoas = {n.chave: n.props for n in m.compartilhados if n.label == "PessoaFisica"}
    assert set(pessoas) == {"SINT-PF-alfa", "SINT-PF-alfa-filho"}
    assert all(p["sintetico"] for p in pessoas.values())
    outra_chave = _mapear(
        decs["CT-001"], sinteticos=ids_sinteticos(SPEC), pseudonimizar=_pseudo("b")
    )
    assert outra_chave.versao_carga == m.versao_carga  # independe da PSEUDONIMO_KEY


def test_modo_sintetico_recusa_cpf_fora_da_especificacao() -> None:
    with pytest.raises(NaoCarregavelError, match="fora da especificação"):
        _mapear(completa(), sinteticos=ids_sinteticos(SPEC))


def test_todas_as_declaracoes_sinteticas_mapeiam() -> None:
    ids = ids_sinteticos(SPEC)
    for dossie, dec in de_spec(SPEC).items():
        m = _mapear(dec, sinteticos=ids)
        assert m.dossie.startswith("SINT-DEC-2026-"), dossie


# ----------------------------------------------------------------------- plano


def test_plano_guardas_antes_e_varredura_no_escopo_do_dossie() -> None:
    m = _mapear(completa())
    cmds = plano_declaracao(m, "development")["comandos"]
    guardas = [c for c in cmds if c["guarda"]]
    assert guardas
    assert all(c["guarda"] for c in cmds[: len(guardas)])
    assert cmds[-1]["params"]["controle"] == f"{DONO}:{m.dossie}"
    varredura = [
        c
        for c in cmds
        if not c["guarda"] and ("retirado" in c["cypher"] or "<> $versao_carga" in c["cypher"])
    ]
    assert len(varredura) == 4
    assert all(c["params"]["prefixo"] == f"{m.dossie}/" for c in varredura)
    merges = [c for c in cmds if "MERGE" in c["cypher"] and "CargaControle" not in c["cypher"]]
    assert all("carga" in c["cypher"] or "$dono" in str(c["params"]) for c in merges)


def test_versao_muda_com_o_conteudo() -> None:
    a = _mapear(completa())
    dec = completa()
    dec.bens = dec.bens[:2]
    assert _mapear(dec).versao_carga != a.versao_carga


# ------------------------------------------------------------------------- CLI


def test_cli_carrega_so_as_ok(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from irpf_ai.pipelines import __main__ as cli

    pasta = tmp_path / "decl"
    pasta.mkdir()
    (pasta / "a.pdf").write_bytes(completa().pdf())
    ruim = completa()
    ruim.totais_adulterados["bens"] = [Decimal("1.00"), Decimal("2.00")]
    (pasta / "b.pdf").write_bytes(ruim.pdf())
    enviados: list[dict[str, Any]] = []
    monkeypatch.setattr(cli, "_pseudonimizador", lambda env: _pseudo())
    monkeypatch.setattr(
        cli, "executar_no_railway", lambda plano, env: enviados.append(plano) or {"ok": True}
    )
    saida: list[str] = []
    monkeypatch.setattr(cli.sys.stdout, "write", saida.append)
    base = ["declaracoes", "--env", "development", "--pasta", str(pasta)]
    assert cli.main([*base, "--data-dir", str(tmp_path / "d"), "--carregar"]) == 0
    resultado = json.loads("".join(saida))
    por_status = {r["status"]: r for r in resultado["resultados"]}
    assert por_status["ok"]["carga"]["carregado"] is True
    assert por_status["revisao"]["carga"] == {"carregado": False, "recusa": "status revisao: "
                                              "só declaração 'ok' carrega"}  # fmt: skip
    assert len(enviados) == 1
    with pytest.raises(SystemExit, match="production"):
        cli.main(["declaracoes", "--env", "production", *base[3:], "--carregar"])


def test_chaves_por_conteudo_nao_renumeram_nem_carregam_cpf() -> None:
    dec = completa()
    a = {n.chave for n in _mapear(dec).nos if n.label == "ItemPatrimonial"}
    dec.bens = dec.bens[1:]  # sai o primeiro bem
    b = {n.chave for n in _mapear(dec).nos if n.label == "ItemPatrimonial"}
    assert b < a  # os que ficaram mantêm a chave
    dec.bens = [dec.bens[0], dec.bens[0]]  # repetido: sufixo, sem colisão
    dec.totais_adulterados = {}
    ids = [n.chave for n in _mapear(dec).nos if n.label == "ItemPatrimonial"]
    assert len(set(ids)) == len(ids)
