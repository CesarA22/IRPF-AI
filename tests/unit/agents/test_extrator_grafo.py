"""Extração → Grafo 2 (#91, ADR 0009): mapeamento puro e plano, sem Neo4j.

Os documentos vêm do gerador sintético e passam pelo Extrator de verdade.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest
from pydantic import SecretStr

from irpf_ai.agents.extrator import ata_lucros
from irpf_ai.agents.extrator.extrator import extrair
from irpf_ai.agents.extrator.grafo import (
    DONO,
    PiiNoGrafoError,
    fora_do_dossie,
    mapear,
    plano_extracao,
)
from irpf_ai.agents.extrator.modelos import Campo, DocumentoEntrada, Extracao, PaginaEntrada
from irpf_ai.core.security import pseudonimizar_cpf, pseudonimizar_texto
from irpf_ai.graph.membros import Membros
from irpf_ai.pipelines.documentos_sinteticos import DocSintetico, lote

CHAVE = SecretStr("chave-de-teste-do-grafo-do-extrator-" + "z" * 32)
HASH = "ab" * 32
DOCS = {d.nome: d for d in lote(4, semente=7)}


def _primeiro(tipo: str) -> DocSintetico:
    return next(d for d in DOCS.values() if d.tipo == tipo and d.esperado == "ok")


def _extrair(doc: DocSintetico) -> Extracao:
    paginas = [PaginaEntrada(n, pseudonimizar_texto("\n".join(p), CHAVE), None)
               for n, p in enumerate(doc.paginas, start=1)]  # fmt: skip
    return extrair(DocumentoEntrada(doc.nome, HASH, paginas, doc.ano_calendario))


def _membros(doc: DocSintetico, *, de_fora: bool = False) -> Membros:
    pessoas = {c for campo, c in doc.cpfs.items() if campo in ("beneficiario", "pagador",
                                                               "contribuinte")}  # fmt: skip
    pseudos = {pseudonimizar_cpf(c, CHAVE) for c in pessoas}
    return Membros("SINT-CT-900", 2025, True, frozenset() if de_fora else frozenset(pseudos))


def _props(m: Any, natureza: str) -> dict[str, Any]:
    return dict(next(n.props for n in m.nos if n.props["natureza"] == natureza))


def test_informe_pj_vira_fatos_com_proveniencia_sem_texto() -> None:
    doc = _primeiro("TD-INFORME-RENDIMENTOS-PJ")
    ext = _extrair(doc)
    assert ext.status == "ok", ext.motivos
    m = mapear(ext, documento=HASH, membros=_membros(doc))
    rend = _props(m, "rendimento_tributavel_pj")
    g = doc.gabarito
    assert rend["valor"] == float(g["rendimentos_tributaveis"])
    assert rend["imposto"] == float(g["imposto_retido"])
    assert (rend["fonte_dado"], rend["escopo_carga"], rend["sintetico"]) == (
        "documento",
        HASH,
        True,
    )
    assert rend["contraparte_cnpj"] == g["fonte_cnpj"]
    assert rend["id"].startswith(f"SINT-CT-900/documento/{HASH[:16]}/")
    decimo = _props(m, "rendimento_exclusivo_pj")  # comparável com o e-CAC (V08)
    assert (decimo["codigo"], decimo["valor"]) == ("13o", float(g["decimo_terceiro"]))
    tem_lucros = g["lucros_dividendos"] > 0
    assert any(n.props["natureza"] == "lucros_dividendos" for n in m.nos) == tem_lucros
    tipos = sorted(r.tipo for r in m.rels)
    assert tipos == sorted(["CONTEM", "EXTRAIDO_DE"] * len(m.nos))
    for r in (r for r in m.rels if r.tipo == "EXTRAIDO_DE"):
        assert r.para == ("Documento", HASH)
        assert "trecho" not in r.props  # só o hash do trecho, nunca o texto
        assert len(r.props["trechos_sha256"]) == len(r.props["campos"]) == len(r.props["paginas"])
        assert r.props["confianca"] == min(r.props["confiancas"])
    assert m.documento_props["extracao_status"] == "ok"
    assert m.tipo_extraido == "TD-INFORME-RENDIMENTOS-PJ"
    assert "tipo_codigo" not in m.documento_props  # é do Classificador (ADR 0008)


def test_darf_recibo_e_financeiro() -> None:
    darf = _primeiro("TD-DARF")
    m = mapear(_extrair(darf), documento=HASH, membros=_membros(darf))
    p = _props(m, "imposto_pago_darf")
    g = darf.gabarito
    assert p["codigo"] == g["codigo_receita"]
    assert p["valor"] == float(g["valor_total"])
    periodo, pago = g["periodo_apuracao"], g["data_arrecadacao"]
    assert p["periodo"] == f"{periodo.year:04d}-{periodo.month:02d}"  # type: ignore[union-attr]
    assert p["data_pagamento"] == pago.isoformat()  # type: ignore[union-attr]
    recibo = _primeiro("TD-RECIBO-DESPESA-DEDUTIVEL")
    m = mapear(_extrair(recibo), documento=HASH, membros=_membros(recibo))
    p = _props(m, "pagamento_dedutivel")
    assert (p["especie"], p["valor"]) == (
        recibo.gabarito["natureza"],
        float(recibo.gabarito["valor"]),
    )
    if "prestador" in recibo.gabarito:  # CNPJ: contraparte; pessoa: só o pseudônimo
        assert p["contraparte_cnpj"] == recibo.gabarito["prestador"]
    else:
        assert len(p["prestador_pseudonimo"]) == 64
    financeiro = _primeiro("TD-INFORME-FINANCEIRO")
    m = mapear(_extrair(financeiro), documento=HASH, membros=_membros(financeiro))
    naturezas = {n.props["natureza"] for n in m.nos if n.label == "FatoFiscal"}
    g = financeiro.gabarito
    assert ("rendimento_isento" in naturezas) == (g["rendimentos_isentos"] > 0)
    assert ("rendimento_exclusivo" in naturezas) == (g["rendimentos_exclusivos"] > 0)


def test_pessoa_fora_do_dossie_e_revisao_nao_geram_fatos() -> None:
    doc = _primeiro("TD-INFORME-RENDIMENTOS-PJ")
    ext = _extrair(doc)
    assert not fora_do_dossie(ext, _membros(doc))
    assert fora_do_dossie(ext, _membros(doc, de_fora=True))
    ext.revisar("pessoa fora do dossiê")
    m = mapear(ext, documento=HASH, membros=_membros(doc))
    assert (m.nos, m.rels, m.contrapartes) == ([], [], [])
    assert m.documento_props["extracao_status"] == "revisao"
    assert m.documento_props["extracao_motivos"] == ["pessoa fora do dossiê"]
    assert mapear(_extrair(doc), documento=HASH, membros=None).nos == []  # sem dossiê


def test_versao_estavel_e_cpf_em_claro_aborta() -> None:
    doc = _primeiro("TD-DARF")
    a = mapear(_extrair(doc), documento=HASH, membros=_membros(doc))
    b = mapear(_extrair(doc), documento=HASH, membros=_membros(doc))
    assert a.versao_carga == b.versao_carga
    ext = _extrair(doc)
    ext.motivos.append("529.982.247-25")  # nunca acontece: os motivos são frases fixas
    with pytest.raises(PiiNoGrafoError):
        mapear(ext, documento=HASH, membros=_membros(doc))


def test_plano_tem_guardas_dono_e_varredura_so_do_documento() -> None:
    doc = _primeiro("TD-INFORME-RENDIMENTOS-PJ")
    m = mapear(_extrair(doc), documento=HASH, membros=_membros(doc))
    p = plano_extracao(m, "development")
    comandos = p["comandos"]
    guardas = [c for c in comandos if c.get("guarda")]
    assert [c["params"]["alvo"] for c in guardas] == [
        "trava do Documento",  # antes de qualquer leitura da autoria
        "Documento ausente no grafo",
        "FatoFiscal ou Saldo de outra carga",
        "Documento lido por outra carga especializada",  # autoria conferida na transação
    ]
    documento = next(c for c in comandos if "extraido_em" in c["cypher"])
    assert "SET n += $props" in documento["cypher"]
    varredura = [c for c in comandos if "DELETE" in c["cypher"]]
    assert varredura
    assert all(c["params"]["dono"] == DONO for c in varredura)
    assert all(c["params"]["documento"] == HASH for c in varredura)
    assert p["controle"] == f"extrator:{HASH[:16]}"


# ------------------------------------------------------- rodada 1 do Lince no #128


def test_contribuinte_do_darf_com_cnpj_nao_comprova_pessoa_do_dossie() -> None:  # item 1
    doc = _primeiro("TD-DARF")
    ext = _extrair(doc)
    assert not fora_do_dossie(ext, _membros(doc))
    c = ext.campos["contribuinte"]
    ext.campos["contribuinte"] = Campo("11222333000181", c.pagina, c.trecho, c.confianca)
    assert fora_do_dossie(ext, _membros(doc))  # CNPJ não é pseudônimo de membro
    del ext.campos["contribuinte"]
    assert fora_do_dossie(ext, _membros(doc))  # ausência também não comprova


def test_proveniencia_cobre_todos_os_campos_usados_no_fato() -> None:  # item 2
    darf = _primeiro("TD-DARF")
    ext = _extrair(darf)
    c = ext.campos["data_arrecadacao"]
    ext.campos["data_arrecadacao"] = Campo(c.valor, 2, c.trecho, 0.91)  # página 2, OCR 0,91
    m = mapear(ext, documento=HASH, membros=_membros(darf))
    e = next(r for r in m.rels if r.tipo == "EXTRAIDO_DE").props
    assert e["campos"][0] == "valor_total"  # o principal na primeira posição
    assert {"codigo_receita", "periodo_apuracao", "data_arrecadacao", "contribuinte"} <= set(
        e["campos"]
    )
    assert 2 in e["paginas"]
    assert e["confianca"] == 0.91
    assert len(e["trechos_sha256"]) == len(e["campos"])
    recibo = _primeiro("TD-RECIBO-DESPESA-DEDUTIVEL")
    m = mapear(_extrair(recibo), documento=HASH, membros=_membros(recibo))
    e = next(r for r in m.rels if r.tipo == "EXTRAIDO_DE").props
    assert e["campos"][0] == "valor"
    assert {"natureza", "data", "beneficiario", "prestador", "pagador"} <= set(e["campos"])


def test_documento_de_outro_ano_entra_marcado_e_sem_fatos() -> None:  # decisão do Maestro
    doc = _primeiro("TD-DARF")
    ext = _extrair(doc)
    outro = Membros("SINT-CT-900", 2026, True, _membros(doc).pseudonimos)
    m = mapear(ext, documento=HASH, membros=outro)
    assert (m.nos, m.rels) == ([], [])
    assert m.status == "ok"  # nem revisão silenciosa
    assert m.documento_props["divergencia_periodo"] is True
    assert m.documento_props["ano_calendario"] == 2025
    mesmo = mapear(ext, documento=HASH, membros=_membros(doc))
    assert mesmo.nos
    assert mesmo.documento_props["divergencia_periodo"] is False


def test_tipo_extraido_nao_vai_no_set_e_so_o_do_extrator_e_apagado() -> None:  # item 5
    ext = Extracao("doc-1", None, metodo="nenhum")
    ext.revisar("layout não reconhecido; fallback LLM desligado")
    m = mapear(ext, documento=HASH, membros=None)
    assert m.tipo_extraido is None
    assert "tipo_extraido" not in m.documento_props  # o SET += não apaga o de outra carga
    assert "divergencia_periodo" not in m.documento_props
    documento = next(c for c in plano_extracao(m, "development")["comandos"]
                     if "extraido_em" in c["cypher"])  # fmt: skip
    assert "CASE WHEN alheio THEN n.tipo_extraido ELSE $tipo END" in documento["cypher"]
    assert documento["params"]["tipo"] is None


# ------------------------------------------------ e-CAC: o "esperado" do Verificador (#132)


def test_consultas_do_ecac_viram_fatos_esperados_por_linha() -> None:
    fontes = _primeiro("TD-RELATORIO-FONTES-PAGADORAS")
    m = mapear(_extrair(fontes), documento=HASH, membros=_membros(fontes))
    assert m.nos
    assert {n.props["fonte_dado"] for n in m.nos} == {"ecac"}
    rend = next(n.props for n in m.nos if n.props["id"].endswith("/linha-01"))
    assert rend["natureza"] == "rendimento_tributavel_pj"
    assert rend["valor"] == float(fontes.gabarito["rendimento:01"])
    assert rend["contraparte_cnpj"] == fontes.gabarito["fonte_cnpj:01"]
    e = next(r.props for r in m.rels if r.tipo == "EXTRAIDO_DE" and r.de[1] == rend["id"])
    assert e["campos"][0] == "rendimento:01"
    assert "fonte_cnpj:01" in e["campos"]
    darfs = _primeiro("TD-RELACAO-DARFS")
    m = mapear(_extrair(darfs), documento=HASH, membros=_membros(darfs))
    linha = next(n.props for n in m.nos if n.props["id"].endswith("/linha-01"))
    g = darfs.gabarito
    assert (linha["natureza"], linha["fonte_dado"]) == ("imposto_pago_darf", "ecac")
    assert (linha["codigo"], linha["valor"]) == (g["codigo_receita:01"], float(g["valor_total:01"]))
    assert linha["numero_documento"] == g["numero_documento:01"]
    periodo = g["periodo_apuracao:01"]
    assert linha["periodo"] == f"{periodo.year:04d}-{periodo.month:02d}"  # type: ignore[union-attr]
    assert len(m.nos) == len([k for k in g if k.startswith("valor_total:")])


# ------------------------------------------- beneficiário do fato (#132, V01 e V08)


@pytest.mark.parametrize(
    "tipo", ["TD-INFORME-RENDIMENTOS-PJ", "TD-INFORME-FINANCEIRO", "TD-RELATORIO-FONTES-PAGADORAS"]
)
def test_fato_fica_ligado_ao_beneficiario_conferido_nos_membros(tipo: str) -> None:
    doc = _primeiro(tipo)
    ext = _extrair(doc)
    assert ext.status == "ok", ext.motivos

    m = mapear(ext, documento=HASH, membros=_membros(doc))

    fatos = [str(n.chave) for n in m.nos if n.label == "FatoFiscal"]
    assert fatos
    pseudonimo = pseudonimizar_cpf(doc.cpfs["beneficiario"], CHAVE)
    assert m.beneficiarios == [{"fato": f, "pseudonimo": pseudonimo} for f in fatos]


def test_beneficiario_fora_dos_membros_ou_darf_nao_ligam() -> None:
    informe = _primeiro("TD-INFORME-RENDIMENTOS-PJ")
    outro = Membros("SINT-CT-900", 2025, True, frozenset({"f" * 64}))
    darf = _primeiro("TD-DARF")

    assert mapear(_extrair(informe), documento=HASH, membros=outro).beneficiarios == []
    assert mapear(_extrair(darf), documento=HASH, membros=_membros(darf)).beneficiarios == []


def test_beneficiario_entra_na_versao_e_o_plano_liga_so_membro_do_dossie() -> None:
    doc = _primeiro("TD-INFORME-RENDIMENTOS-PJ")
    ext = _extrair(doc)
    com = mapear(ext, documento=HASH, membros=_membros(doc))
    membros = _membros(doc)
    sem = mapear(ext, documento=HASH, membros=Membros(
        membros.dossie, membros.ano_calendario, membros.sintetico,
        membros.pseudonimos | {"e" * 64},
    ))  # fmt: skip
    assert com.versao_carga == sem.versao_carga  # mesmo beneficiário: mesma versão
    sem_ligacao = mapear(ext, documento=HASH, membros=Membros(
        membros.dossie, membros.ano_calendario, membros.sintetico, frozenset({"e" * 64}),
    ))  # fmt: skip
    assert sem_ligacao.beneficiarios == []
    assert sem_ligacao.versao_carga != com.versao_carga  # o vínculo entra na versão

    plano = plano_extracao(com, "test")
    [cmd] = [c for c in plano["comandos"] if "BENEFICIARIO" in c["cypher"]]
    assert "TITULAR_DE|DEPENDENTE_EM" in cmd["cypher"]
    assert "coalesce(x.carga, '') <> $dono" in cmd["cypher"]
    assert (cmd["params"]["dossie"], cmd["params"]["dono"]) == (com.dossie, DONO)
    assert cmd["params"]["linhas"] == com.beneficiarios


# --------------------------------------------- campos no próprio :Documento (#222)

CAMPOS_DA_ATA = tuple(ata_lucros.Esquema.model_fields)


def test_a_ata_grava_os_campos_no_documento_com_a_proveniencia_e_sem_fato() -> None:
    doc = _primeiro("TD-ATA-APROVACAO-LUCROS")
    ext, g = _extrair(doc), doc.gabarito
    assert ext.status == "ok", ext.motivos
    m = mapear(ext, documento=HASH, membros=_membros(doc))
    assert (m.nos, m.rels, m.tipo_extraido) == ([], [], "TD-ATA-APROVACAO-LUCROS")
    campos = m.campos_documento
    assert {n: campos[n] for n in CAMPOS_DA_ATA} == {
        "cnpj_empresa": g["cnpj_empresa"],
        "data_ata": g["data_ata"].isoformat(),  # type: ignore[union-attr]
        "periodo_apuracao": g["periodo_apuracao"],
        "valor_aprovado": float(g["valor_aprovado"]),  # type: ignore[arg-type]
        "forma_pagamento": g.get("forma_pagamento"),
    }
    lidos = campos["extracao_campos"]
    assert lidos == [n for n in CAMPOS_DA_ATA if n in g]
    assert campos["extracao_paginas"] == [ext.campos[n].pagina for n in lidos]
    assert campos["extracao_confiancas"] == [1.0] * len(lidos)
    assert [len(h) for h in campos["extracao_trechos_sha256"]] == [64] * len(lidos)
    assert not any(c.trecho in str(campos.values()) for c in ext.campos.values())  # sem texto
    assert "ano_calendario" not in m.documento_props  # a ata é atemporal: nada para a V11
    assert "divergencia_periodo" not in m.documento_props


def test_a_ata_em_revisao_grava_so_o_que_leu_com_confianca() -> None:
    doc = _primeiro("TD-ATA-APROVACAO-LUCROS")
    ext = _extrair(doc)
    ext.revisar("campo obrigatório ausente: cnpj_empresa")
    del ext.campos["cnpj_empresa"]
    data = ext.campos["data_ata"]
    ext.campos["data_ata"] = Campo(data.valor, data.pagina, data.trecho, 0.5)
    campos = mapear(ext, documento=HASH, membros=_membros(doc)).campos_documento
    assert campos["periodo_apuracao"] == doc.gabarito["periodo_apuracao"]
    assert {campos["cnpj_empresa"], campos["data_ata"]} == {None}  # e apaga a leitura anterior
    assert not {"cnpj_empresa", "data_ata"} & set(campos["extracao_campos"])


def test_o_que_nao_e_ata_apaga_os_campos_da_leitura_anterior() -> None:
    informe = _primeiro("TD-INFORME-RENDIMENTOS-PJ")
    m = mapear(_extrair(informe), documento=HASH, membros=_membros(informe))
    assert set(CAMPOS_DA_ATA) < set(m.campos_documento)
    assert set(m.campos_documento.values()) == {None}


def test_os_campos_do_documento_entram_na_versao_e_na_conferencia_de_cpf() -> None:
    doc = _primeiro("TD-ATA-APROVACAO-LUCROS")
    ext = _extrair(doc)
    antes = mapear(ext, documento=HASH, membros=_membros(doc)).versao_carga
    data = ext.campos["data_ata"]
    ext.campos["data_ata"] = Campo(date(2024, 1, 2), data.pagina, data.trecho, data.confianca)
    assert mapear(ext, documento=HASH, membros=_membros(doc)).versao_carga != antes
    ext.campos["forma_pagamento"] = Campo("529.982.247-25", 1, "x", 1.0)  # nunca acontece
    with pytest.raises(PiiNoGrafoError):
        mapear(ext, documento=HASH, membros=_membros(doc))


def test_o_plano_so_grava_os_campos_no_documento_que_e_do_extrator() -> None:
    doc = _primeiro("TD-ATA-APROVACAO-LUCROS")
    m = mapear(_extrair(doc), documento=HASH, membros=_membros(doc))
    p = plano_extracao(m, "development")
    (comando,) = [c for c in p["comandos"] if "campos" in c["params"]]
    assert "CASE WHEN alheio THEN {} ELSE $campos END" in comando["cypher"]
    assert comando["params"]["campos"] == m.campos_documento
    assert not set(CAMPOS_DA_ATA) & set(comando["params"]["props"])
