"""Saldos do informe financeiro e casamento estrito com o ItemPatrimonial (#91 parte 3c).

Tudo SINTÉTICO: CNPJs fictícios (só o formato importa), pseudônimo fixo, itens inventados.
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from irpf_ai.agents.extrator.grafo import mapear, plano_extracao
from irpf_ai.agents.extrator.modelos import Campo, Extracao
from irpf_ai.agents.extrator.saldos import ItemDoDossie, cnpjs, produto, saldos
from irpf_ai.graph.membros import Membros

HASH = "cd" * 32
BANCO = "11222333000181"  # fictício
OUTRO = "99888777000166"  # fictício
PESSOA = "p" * 64
MEMBROS = Membros("SINT-CT-901", 2025, True, frozenset({PESSOA}))


def _campo(valor: Any, pagina: int = 1) -> Campo:
    return Campo(valor, pagina, f"trecho sintético {valor}", 0.99)


def _informe(**produtos: tuple[str, str]) -> Extracao:
    ext = Extracao("doc-sint", "TD-INFORME-FINANCEIRO")
    ext.campos = {
        "ano_calendario": _campo(2025),
        "fonte_cnpj": _campo(BANCO),
        "beneficiario": _campo(PESSOA),
    }
    for chave, (anterior, atual) in produtos.items():
        ext.campos[f"saldo:{chave}:anterior"] = _campo(Decimal(anterior))
        ext.campos[f"saldo:{chave}:atual"] = _campo(Decimal(atual))
    return ext


def _item(iid: str, identificador: str, grupo: str | None = "04", codigo: str | None = "02",
          tipo: str | None = "TI-CONTA-APLICACAO") -> ItemDoDossie:  # fmt: skip
    return ItemDoDossie(iid, identificador, tipo, grupo, codigo)


CDB = _item("SINT-CT-901/bem/cdb", "CDB no Banco Sintético, CNPJ 11.222.333/0001-81")
CONTA = _item("SINT-CT-901/bem/cc", "Conta corrente, CNPJ 11222333000181", "06", "01")


def _por_produto(ss: list[Any]) -> dict[str, Any]:
    return {s.produto: s for s in ss if s.coluna == "atual"}


def test_cnpj_so_escrito_como_cnpj() -> None:
    assert cnpjs("CNPJ 11.222.333/0001-81, ag. 0001") == {BANCO}
    assert cnpjs("conta 1122233300018123") == set()  # dígitos soltos não são CNPJ
    assert cnpjs("conta 11222333000181") == set()  # nem com 14 dígitos, sem o rótulo
    assert cnpjs("CNPJ: 11222333000181") == {BANCO}  # sem pontuação, só depois de "CNPJ"
    assert produto("fundo_di") is not None
    assert produto("fundo_di").base == "mercado"
    assert produto("previdencia") is None  # desconhecido: sem palpite


def test_casamento_unico_por_cnpj_e_produto() -> None:
    ss = saldos(_informe(cdb=("100.00", "150.50"), conta_corrente=("10", "0")), (CDB, CONTA))
    por = _por_produto(ss)
    assert (por["cdb"].item, por["cdb"].casamento, por["cdb"].base) == (CDB.id, "item", "custo")
    assert por["conta_corrente"].item == CONTA.id
    assert {(s.coluna, s.data) for s in ss if s.produto == "cdb"} == {
        ("anterior", "2024-12-31"),
        ("atual", "2025-12-31"),
    }
    assert por["conta_corrente"].valor == Decimal("0")  # saldo zerado também é informação


def test_sem_casamento_nunca_liga_a_item() -> None:
    de_outro_banco = _item("x/bem/cdb2", "CDB, CNPJ 99.888.777/0001-66")
    sem_cnpj = _item("x/bem/cdb3", "CDB no Banco Sintético")
    poupanca = _item("x/bem/poup", "Poupança, CNPJ 11.222.333/0001-81", "04", "01")
    assert OUTRO in cnpjs(de_outro_banco.identificador)
    por = _por_produto(saldos(_informe(cdb=("1", "2")), (de_outro_banco, sem_cnpj, poupanca)))
    assert (por["cdb"].item, por["cdb"].casamento) == (None, "sem_item")  # produto incompatível
    dois = (CDB, _item("x/bem/cdb4", "Outro CDB, CNPJ 11.222.333/0001-81"))
    por = _por_produto(saldos(_informe(cdb=("1", "2")), dois))
    assert (por["cdb"].item, por["cdb"].casamento) == (None, "ambiguo")
    por = _por_produto(saldos(_informe(previdencia=("1", "2")), (CDB,)))
    assert (por["outro-1"].item, por["outro-1"].base) == (None, None)  # desconhecido: opaco


def test_dois_produtos_no_mesmo_item_nao_casam() -> None:
    junto = _item("x/bem/junto", "Conta e CDB, CNPJ 11.222.333/0001-81", None, None)
    por = _por_produto(saldos(_informe(cdb=("1", "2"), conta_corrente=("3", "4")), (junto,)))
    assert {s.casamento for s in por.values()} == {"ambiguo"}
    assert all(s.item is None for s in por.values())


def test_sem_grupo_da_receita_vale_o_tipo_de_conta() -> None:
    sem_grupo = _item("x/bem/sg", "CDB, CNPJ 11.222.333/0001-81", None, None)
    imovel = _item("x/bem/im", "Sala, CNPJ 11.222.333/0001-81", None, None, "TI-IMOVEL")
    assert _por_produto(saldos(_informe(cdb=("1", "2")), (sem_grupo,)))["cdb"].item == sem_grupo.id
    assert _por_produto(saldos(_informe(cdb=("1", "2")), (imovel,)))["cdb"].item is None


def test_mapear_liga_saldo_ao_item_e_o_informe_ao_item() -> None:
    ext = _informe(cdb=("100", "150.5"), lci=("5", "6"))
    m = mapear(ext, documento=HASH, membros=MEMBROS, itens=(CDB,))
    saldos_nos = {n.props["id"]: n.props for n in m.nos if n.label == "Saldo"}
    atual = saldos_nos[f"SINT-CT-901/documento/{HASH[:16]}/saldo/cdb/2025-12-31"]
    assert atual["valor"] == 150.5
    assert atual["fonte_dado"] == "documento"
    assert atual["base"] == "custo"
    assert atual["casamento"] == "item"
    assert len(saldos_nos) == 4  # dois produtos x duas datas
    tipos = [(r.tipo, r.de[0], r.para[0]) for r in m.rels]
    assert tipos.count(("TEM_SALDO", "ItemPatrimonial", "Saldo")) == 2  # só o CDB casou
    assert tipos.count(("REFERE_SE_A", "Documento", "ItemPatrimonial")) == 1
    assert tipos.count(("EXTRAIDO_DE", "Saldo", "Documento")) == 4
    prov = next(r.props for r in m.rels if r.tipo == "EXTRAIDO_DE" and r.de[0] == "Saldo")
    assert prov["campos"][1:] == ["fonte_cnpj", "ano_calendario", "beneficiario"]
    assert "trecho" not in prov
    assert m.itens == (CDB.id,)
    externos = plano_extracao(m, "development")
    assert any("ItemPatrimonial" in c["cypher"] and "TEM_SALDO" in c["cypher"]
               for c in externos["comandos"])  # fmt: skip


def test_revisao_divergente_ou_outro_tipo_nao_gera_saldo() -> None:
    ext = _informe(cdb=("1", "2"))
    ext.revisar("saldos: soma dos produtos difere do total impresso")
    assert saldos(ext, (CDB,)) == []
    outro_ano = Membros("SINT-CT-901", 2026, True, frozenset({PESSOA}))
    m = mapear(_informe(cdb=("1", "2")), documento=HASH, membros=outro_ano, itens=(CDB,))
    assert m.nos == []
    assert m.documento_props["divergencia_periodo"] is True


def test_rotulo_livre_nunca_vai_para_o_grafo() -> None:
    # "CDB - PESSOA FICTICIA" vira a chave cdb_pessoa_ficticia: texto livre da linha
    ext = _informe(cdb_pessoa_ficticia=("100", "120"), outro_rotulo_livre=("1", "2"),
                   fundo_gestora_ficticia=("3", "4"), fundo_di=("5", "6"))  # fmt: skip
    m = mapear(ext, documento=HASH, membros=MEMBROS, itens=(CDB,))
    produtos = {n.props["produto"] for n in m.nos if n.label == "Saldo"}
    assert produtos == {"outro-1", "outro-2", "fundo-1", "fundo_di"}  # dois desconhecidos distintos
    texto = json.dumps(plano_extracao(m, "development"), ensure_ascii=False, default=str).lower()
    for marcador in ("pessoa_ficticia", "ficticia", "rotulo_livre", "gestora"):
        assert marcador not in texto, marcador


def test_proveniencia_do_saldo_tem_ano_e_beneficiario() -> None:
    ext = _informe(cdb=("100", "150"))
    ext.campos["ano_calendario"] = Campo(2025, 1, "ano", 0.91)
    ext.campos["beneficiario"] = Campo(PESSOA, 2, "beneficiário", 0.92)
    ext.campos["fonte_cnpj"] = Campo(BANCO, 3, "cnpj", 0.99)
    ext.campos["saldo:cdb:atual"] = Campo(Decimal("150"), 4, "saldo", 0.99)
    m = mapear(ext, documento=HASH, membros=MEMBROS, itens=(CDB,))
    sid = f"SINT-CT-901/documento/{HASH[:16]}/saldo/cdb/2025-12-31"
    prov = next(r.props for r in m.rels if r.tipo == "EXTRAIDO_DE" and r.de[1] == sid)
    assert prov["campos"] == ["saldo:cdb:atual", "fonte_cnpj", "ano_calendario", "beneficiario"]
    assert prov["paginas"] == [4, 3, 1, 2]  # o valor principal primeiro
    assert prov["confianca"] == 0.91  # o mínimo de todos os campos usados
