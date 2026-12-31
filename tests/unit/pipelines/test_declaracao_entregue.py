"""Declaração entregue (DBK pseudonimizado) → plano do Grafo 2 (#343, ADR 0017).

Só DBK SINTÉTICO, com nomes e CPFs inventados. Nada aqui conecta a banco.
"""

from __future__ import annotations

import dataclasses
import json
import re
from collections import Counter
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import SecretStr

from irpf_ai.agents.classificador.taxonomia import de_seed
from irpf_ai.core.security import cnpj_valido, cpf_valido, pseudonimizar_cpf
from irpf_ai.pipelines.carga import CHAVES
from irpf_ai.pipelines.declaracao.carga import NaoCarregavelError, carregar_mapeamento
from irpf_ai.pipelines.declaracao.entregue import (
    DONO,
    PAGAMENTO,
    RENDIMENTO_PJ,
    TIPO_DOCUMENTO,
    Entrada,
    _cnpj,
    _letras,
    conferir_plano,
    conferir_texto,
    mapear,
    pais_iso,
    plano_entregue,
    serializar_plano,
)
from irpf_ai.pipelines.declaracao.pseudonimizar import (
    Dicionario,
    ResiduoError,
    conferir,
    gravar_saida,
    pseudonimizar_dbk,
    serializar,
)
from irpf_ai.pipelines.declaracao.sintetica import DeclaracaoSintetica, completa
from irpf_ai.pipelines.seed import carregar_seed
from irpf_ai.pipelines.sinteticos import cpf_sintetico

DEV, PROD = SecretStr("chave-sintetica-dev"), SecretStr("chave-sintetica-prod")
MAPA = carregar_mapeamento()
MEDICA = "123.456.789-09"


def _pontuado(cpf: str) -> str:
    return f"{cpf[:3]}.{cpf[3:6]}.{cpf[6:9]}-{cpf[9:]}"


OUTRO = _pontuado(cpf_sintetico("entregue-outro-titular"))
DEPENDENTE = "111.444.777-35"  # o dependente de ``completa()``


def _dec(cpf: str = "529.982.247-25", **mudar: object) -> DeclaracaoSintetica:
    d = completa()
    d.cpf = cpf
    d.pagamentos.append(("10", "Dra Aurora Ficticia Lima", MEDICA, [Decimal("800"), Decimal("0")]))
    for k, v in mudar.items():
        setattr(d, k, v)
    return d


def _entrada(dossie: str = "CT-101", dec: DeclaracaoSintetica | None = None,
             chave: SecretStr = DEV) -> Entrada:  # fmt: skip
    return Entrada(dossie, pseudonimizar_dbk((dec or _dec()).dbk(), chave, dossie))


def _nos(m: object, label: str) -> list[dict[str, object]]:
    return [dict(n.props) for n in m.nos if n.label == label]  # type: ignore[attr-defined]


# ------------------------------------------------------------------------------ mapeamento


def test_um_dossie_vira_o_contrato_do_grafo2_com_marca_de_documentos_nao_carregados() -> None:
    m = mapear([_entrada()], MAPA)
    labels = Counter(n.label for n in m.nos)
    assert labels == {"Dossie": 1, "Documento": 1, "ItemPatrimonial": 4, "Saldo": 8,
                      "FatoFiscal": 4, "PessoaFisica": 2}  # fmt: skip
    (dossie,) = _nos(m, "Dossie")
    assert dossie == {"id": "CT-101", "exercicio": 2026, "ano_calendario": 2025,
                      "escopo_carga": "CT-101"}  # fmt: skip
    plano = plano_entregue(m, "development")
    marca = [c for c in plano["comandos"] if "documentos_carregados" in c["cypher"]]
    assert len(marca) == 1
    assert "coalesce(n.documentos_carregados, false)" in marca[0]["cypher"]
    assert "coalesce(n.status, $status)" in marca[0]["cypher"]
    assert marca[0]["params"]["status"] == "aberto"
    (doc,) = _nos(m, "Documento")
    assert doc["tipo_codigo"] == TIPO_DOCUMENTO
    assert doc["ano_calendario"] == 2025


def test_itens_por_codigo_exato_com_saldos_dos_dois_anos_e_pais_iso() -> None:
    m = mapear([_entrada()], MAPA)
    itens = {
        (i["natureza"], i.get("tipo_codigo"), i.get("pais")) for i in _nos(m, "ItemPatrimonial")
    }
    assert itens == {("ativo", "TI-IMOVEL", "BR"), ("ativo", "TI-CONTA-APLICACAO", "BR"),
                     ("ativo", "TI-APLICACAO-EXTERIOR", "US"),
                     ("passivo", "TI-DIVIDA-FINANCIAMENTO", None)}  # fmt: skip
    saldos = _nos(m, "Saldo")
    assert {s["data"] for s in saldos} == {"2024-12-31", "2025-12-31"}
    assert {s["fonte_dado"] for s in saldos} == {"declaracao"}
    imovel = next(s for s in saldos if "/bem/0111-" in str(s["id"]) and s["data"] == "2025-12-31")
    assert imovel["valor"] == 850000.0


def test_bem_sem_tipo_no_nucleo_fica_com_tipo_nulo_e_conta_como_candidato() -> None:
    dec = _dec()
    dec.bens.append(("99", "99", "Outro bem sintético", "105 - BRASIL", Decimal(1), Decimal(2)))
    m = mapear([_entrada(dec=dec)], MAPA)
    sem_tipo = [i for i in _nos(m, "ItemPatrimonial") if "tipo_codigo" not in i]
    assert len(sem_tipo) == 1
    assert m.resumo["CT-101"]["itens_sem_tipo"] == 1


def test_pais_077_entra_pela_tabela_e_pais_fora_dela_recusa() -> None:
    assert pais_iso(MAPA, "077") == "BS"
    with pytest.raises(NaoCarregavelError, match="999"):
        pais_iso(MAPA, "999")
    dec = _dec()
    dec.bens.append(("07", "01", "Conta sintética", "999 - NENHUM", Decimal(1), Decimal(1)))
    with pytest.raises(NaoCarregavelError):
        mapear([_entrada(dec=dec)], MAPA)


def test_fatos_com_codigo_exato_secao_e_contraparte() -> None:
    m = mapear([_entrada()], MAPA)
    fatos = _nos(m, "FatoFiscal")
    assert {f["natureza"] for f in fatos} == {RENDIMENTO_PJ, PAGAMENTO}
    assert {f["fonte_dado"] for f in fatos} == {"declaracao"}
    assert {f["ano_calendario"] for f in fatos} == {2025}
    assert {(f["natureza"], f["secao"]) for f in fatos} == {(RENDIMENTO_PJ, 3), (PAGAMENTO, 9)}
    assert {f.get("codigo") for f in fatos if f["natureza"] == PAGAMENTO} == {"10"}
    # A fonte e o beneficiário ficam no próprio fato: nada de nó de empresa ou de terceiro que
    # outro titular compartilharia (regra do Maestro na rodada 1 do #346).
    rend = [f for f in fatos if f["natureza"] == RENDIMENTO_PJ]
    assert {f["contraparte_cnpj"] for f in rend} == {"11222333000181", "11444777000161"}
    clinica, medica = sorted((f for f in fatos if f["natureza"] == PAGAMENTO),
                             key=lambda f: "contraparte_pseudonimo" in f)  # fmt: skip
    assert clinica["contraparte_cnpj"] == "11222333000181"
    assert re.fullmatch(r"[0-9a-f]{64}", str(medica["contraparte_pseudonimo"]))
    assert not [r for r in m.rels if r.tipo == "CONTRAPARTE"]  # a médica não é da família


def test_pagamento_a_pessoa_da_familia_na_carga_liga_a_pessoa() -> None:
    """O titular do CT-101 paga o titular do CT-102 (operação entre familiares, C6)."""
    dec = _dec()
    dec.pagamentos.append(("36", "Parente Ficticio", OUTRO, [Decimal("500"), Decimal("0")]))
    m = mapear([_entrada("CT-101", dec), _entrada("CT-102", _dec(OUTRO, dependentes=[]))], MAPA)
    (rel,) = [r for r in m.rels if r.tipo == "CONTRAPARTE"]
    titular_102 = next(r.de for r in m.rels if r.tipo == "TITULAR_DE" and r.para[1] == "CT-102")
    assert rel.para == titular_102
    assert rel.de[1].startswith("CT-101/")


def test_dois_titulares_com_a_mesma_fonte_e_o_mesmo_codigo_nao_dividem_no() -> None:
    """Regra do Maestro (rodada 1 do #346): toda chave própria leva o dossiê e a versão."""
    a, b = _dec(), _dec(OUTRO, dependentes=[])  # mesma fonte, mesmos bens, mesmos códigos
    m = mapear([_entrada("CT-101", a), _entrada("CT-102", b)], MAPA)
    versao = {n.props["escopo_carga"]: n.chave for n in m.nos if n.label == "Documento"}
    for n in m.nos:
        if n.label in ("ItemPatrimonial", "Saldo", "FatoFiscal"):
            ct = n.props["escopo_carga"]
            assert str(n.chave).startswith(f"{ct}/{_letras(versao[ct], 8)}/"), n.chave
    por_dossie: dict[str, set[object]] = {"CT-101": set(), "CT-102": set()}
    for r in m.rels:
        for ponta in (r.de, r.para):
            if ponta[0] in ("ItemPatrimonial", "Saldo", "FatoFiscal", "Documento"):
                ct = next(n.props["escopo_carga"] for n in m.nos if (n.label, n.chave) == ponta)
                por_dossie[ct].add(ponta)
    assert por_dossie["CT-101"].isdisjoint(por_dossie["CT-102"])
    assert len(por_dossie["CT-101"]) == len(por_dossie["CT-102"]) > 10
    assert {n.label for n in m.nos} >= {"FatoFiscal"}
    assert "PessoaJuridica" not in {n.label for n in m.nos}


def test_outra_versao_do_mesmo_titular_tem_outras_chaves() -> None:
    a = mapear([_entrada()], MAPA)
    dec = _dec()
    dec.bens[1] = (*dec.bens[1][:4], Decimal("1"), Decimal("2"))
    b = mapear([_entrada(dec=dec)], MAPA)
    proprios = ("ItemPatrimonial", "Saldo", "FatoFiscal", "Documento")
    chaves_a = {n.chave for n in a.nos if n.label in proprios}
    assert chaves_a.isdisjoint({n.chave for n in b.nos if n.label in proprios})


def test_pessoas_so_com_pseudonimo_e_rotulo_sem_nome() -> None:
    m = mapear([_entrada()], MAPA)
    pessoas = _nos(m, "PessoaFisica")
    assert all(set(p) == {"id_pseudonimo", "rotulo"} for p in pessoas)
    assert all(re.fullmatch(r"[0-9a-f]{64}", str(p["id_pseudonimo"])) for p in pessoas)
    assert {p["rotulo"] for p in pessoas} == {"CT-101/TITULAR", "CT-101/DEPENDENTE-1"}
    bruto = json.dumps([n.props for n in m.nos], default=str)
    assert "Aurora" not in bruto
    assert "Sintético" not in bruto


def test_pessoa_de_dois_dossies_vira_um_no_com_o_rotulo_mais_forte() -> None:
    """O dependente do CT-101 é titular do CT-102: um nó só, rótulo de titular, duas relações."""
    m = mapear([_entrada("CT-101"), _entrada("CT-102", _dec(DEPENDENTE, dependentes=[]))], MAPA)
    pessoas = [n for n in m.nos if n.label == "PessoaFisica"]
    assert len({n.chave for n in pessoas}) == len(pessoas)
    (dep,) = [r.de for r in m.rels if r.tipo == "DEPENDENTE_EM"]
    titular_102 = next(r.de for r in m.rels if r.tipo == "TITULAR_DE" and r.para[1] == "CT-102")
    assert dep == titular_102
    rotulo = next(n.props["rotulo"] for n in pessoas if n.chave == dep[1])
    assert rotulo == "CT-102/TITULAR"


def test_versao_e_ids_deterministicos_e_documento_muda_com_a_chave() -> None:
    a, b = mapear([_entrada()], MAPA), mapear([_entrada()], MAPA)
    assert a.versao_carga == b.versao_carga
    assert [n.chave for n in a.nos] == [n.chave for n in b.nos]
    c = mapear([_entrada(chave=PROD)], MAPA)
    doc = {n.chave for n in a.nos if n.label == "Documento"}
    assert doc.isdisjoint({n.chave for n in c.nos if n.label == "Documento"})
    assert c.versao_carga != a.versao_carga


def test_ids_gerados_nunca_tem_onze_algarismos_seguidos() -> None:
    assert not re.search(r"\d", _letras("qualquer conteúdo"))
    m = mapear([_entrada()], MAPA)
    assert not re.search(r"\d", m.versao_carga)
    for n in m.nos:
        if n.label not in ("PessoaFisica", "Documento"):
            assert not re.search(r"\d{11}", str(n.chave)), n.label


# ------------------------------------------------------------------------------ recusas


@pytest.mark.parametrize("dossie", ["CT-001", "CT-1000", "SINT-CT-101", "ct-101"])
def test_id_fora_do_padrao_recusa(dossie: str) -> None:
    e = _entrada()
    with pytest.raises(NaoCarregavelError, match="CT-1NN"):
        mapear([Entrada(dossie, e.resultado)], MAPA)


def test_status_diferente_de_ok_recusa() -> None:
    dec = _dec(totais_adulterados={"bens": [Decimal(1), Decimal(2)]})
    e = _entrada(dec=dec)
    assert e.resultado.declaracao.status != "ok"
    with pytest.raises(NaoCarregavelError, match="só declaração 'ok'"):
        mapear([e], MAPA)


def test_pendencia_de_revisao_recusa() -> None:
    e = _entrada()
    com = dataclasses.replace(e.resultado, pendencias=("documento ambíguo",))
    with pytest.raises(NaoCarregavelError, match="pendência"):
        mapear([Entrada("CT-101", com)], MAPA)


def test_mesmo_titular_em_dois_dossies_ou_dossie_repetido_recusa() -> None:
    with pytest.raises(NaoCarregavelError, match="um DBK por titular"):
        mapear([_entrada("CT-101"), _entrada("CT-102")], MAPA)
    with pytest.raises(NaoCarregavelError, match="repetido"):
        mapear([_entrada("CT-101"), _entrada("CT-101", _dec(OUTRO))], MAPA)


def test_so_a_saida_da_pseudonimizacao_carrega() -> None:
    with pytest.raises(NaoCarregavelError, match="#340"):
        mapear([Entrada("CT-101", object())], MAPA)  # type: ignore[arg-type]


def test_residuo_no_json_pseudonimizado_recusa_antes_do_plano() -> None:
    e = _entrada()
    d = e.resultado.declaracao
    bem = dataclasses.replace(d.bens[0], discriminacao="CPF 529.982.247-25")
    sujo = dataclasses.replace(e.resultado, declaracao=dataclasses.replace(d, bens=[bem]))
    with pytest.raises(ResiduoError):
        mapear([Entrada("CT-101", sujo)], MAPA)


# ------------------------------------------------------------------------------ plano


def test_carga_so_aditiva_em_todo_ambiente_com_a_trava_antes_das_guardas() -> None:
    """Rodada 3 do #346: sem varredura nem retirada; a trava vem antes de qualquer leitura."""
    m = mapear([_entrada()], MAPA)
    for ambiente in ("development", "staging", "production"):
        p = plano_entregue(m, ambiente)
        cypher = " ".join(c["cypher"] for c in p["comandos"])
        assert "DELETE" not in cypher
        assert "retirado" not in cypher
        assert p["controle"] == DONO
        primeiro = p["comandos"][0]
        assert not primeiro.get("guarda")
        assert primeiro["cypher"].startswith("MATCH (t:TipoDocumento {codigo: $td}) SET t.trava")
        assert "REMOVE t.trava_carga" in primeiro["cypher"]
        assert primeiro["params"]["td"] == TIPO_DOCUMENTO
        alvos = {g["params"]["alvo"] for g in p["comandos"] if g.get("guarda")}
        assert alvos >= {
            "Dossie de outra carga", "Dossie sintético ou de outra origem",
            "dossiê de outro titular ou de outro exercício", "titular com outro dossiê no exercício",
            "dossiê com outra versão da declaração entregue"}  # fmt: skip


def test_a_ordem_das_entradas_nao_muda_o_plano() -> None:
    a, b = _entrada("CT-101"), _entrada("CT-102", _dec(OUTRO, dependentes=[]))
    um, outro = mapear([a, b], MAPA), mapear([b, a], MAPA)
    assert um.versao_carga == outro.versao_carga
    assert plano_entregue(um, "production") == plano_entregue(outro, "production")


def test_plano_usa_as_chaves_do_contrato_e_marca_a_carga() -> None:
    m = mapear([_entrada()], MAPA)
    for n in m.nos:
        assert n.props[CHAVES[n.label][1]] == n.chave
    plano = plano_entregue(m, "development")
    merges = [
        c for c in plano["comandos"] if c["cypher"].startswith("UNWIND $linhas AS l MERGE (n:")
    ]
    assert merges
    for c in merges:
        assert all(linha["props"]["carga"] == DONO for linha in c["params"]["linhas"])


def test_plano_conferido_zero_e_residuo_injetado_e_detectado() -> None:
    e = _entrada()
    m = mapear([e], MAPA)
    conteudo = serializar_plano(plano_entregue(m, "development"), m.dicionarios)
    assert conferir_plano(conteudo, m.dicionarios) == Counter()
    sujo = conteudo.replace(b'"CT-101"', b'"CT-101 529.982.247-25"', 1)
    assert conferir_plano(sujo, m.dicionarios)["cpf"] >= 1
    nome = conteudo.replace(b'"CT-101"', b'"CT-101 Contribuinte Sintetico"', 1)
    assert sum(conferir_plano(nome, m.dicionarios).values()) >= 1
    with pytest.raises(ResiduoError):
        serializar_plano({"x": "CPF 529.982.247-25"}, m.dicionarios)


def test_algarismos_dentro_de_texto_do_json_contam() -> None:
    """Rodada 1 do #346: só o token numérico do JSON é neutralizado, nunca o texto."""
    cpf = cpf_sintetico("lince346")
    assert conferir_plano(json.dumps({"identificador": f"CPF: {cpf}, TITULAR"}).encode(),
                          [Dicionario("CT-101")])["cpf"] >= 1  # fmt: skip
    dic = Dicionario("CT-102")
    dic.conta("87654321", "")
    texto = json.dumps({"identificador": "REFERENCIA: 87654321, AVULSO"}).encode()
    assert conferir_plano(texto, [Dicionario("CT-101"), dic])["conta_do_dossie"] == 1
    numero = json.dumps({"valor": 87654321, "outro": int(cpf), "lista": [1.5, int(cpf)]})
    assert conferir_plano(numero.encode(), [dic]) == Counter()  # número do JSON: gerado
    assert conferir_plano(b"nao e json " + cpf.encode(), [dic]) == Counter({"nao_e_json": 1})


def test_relatorio_e_conferido_como_texto() -> None:
    cpf = cpf_sintetico("lince346-texto")
    assert conferir_texto(f"sha256 `{'ab' * 32}`".encode(), [Dicionario("x")]) == Counter()
    assert conferir_texto(f"| CT-101 | {cpf} |".encode(), [Dicionario("x")])["cpf"] >= 1


def test_hash_de_64_hex_com_cpf_valido_dentro_nao_conta() -> None:
    """Pseudônimo e hash são sorteios: ~0,04% deles têm 11 algarismos com DV válido. No campo de
    hash, vira marcador; fora dele, é resíduo de hash, não de CPF (#357)."""
    falso = ("ab52998224725" + "c" * 64)[:64]
    dic = [Dicionario("CT-101")]
    assert conferir_plano(json.dumps({"id": falso}).encode(), dic) == Counter()
    token = json.dumps({"t": f"<cpf:{falso}>"}).encode()
    assert conferir_plano(token, dic) == Counter(hash_fora_do_campo_de_hash=1)


# ------------------------------------------------------------------------------ seed e #340


def test_tipo_da_declaracao_entregue_esta_no_seed_e_fora_do_classificador() -> None:
    seed = carregar_seed()
    td = next(t for t in seed.tipos_documento if t.codigo == TIPO_DOCUMENTO)
    assert td.classificavel is False
    assert {3, 9, 11, 12} <= set(td.subsidia)
    classes = de_seed(seed).tipos
    assert TIPO_DOCUMENTO not in classes
    assert "TD-DECLARACAO-ANTERIOR" in classes


def test_serializar_e_exatamente_o_que_gravar_saida_grava(tmp_path: Path) -> None:
    r = _entrada().resultado
    destino = tmp_path / "saida.json"
    gravar_saida(r, destino)
    assert destino.read_bytes() == serializar(r)


# ------------------------------------------- #354: CNPJ de origem que também passa como CPF


def _cnpj_que_passa_como_cpf() -> str:
    """CNPJ sintético cujos 11 últimos algarismos também são um CPF válido. Os pesos dos DVs de
    CNPJ e de CPF só diferem nos dois primeiros algarismos do CPF, então eles precisam ser zero:
    o valor começa com cinco zeros."""
    for i in range(3141592, 3141592 + 1000):
        base = f"00000{i:07d}"
        dv = next(f"{x:02d}" for x in range(100) if cnpj_valido(f"{base}{x:02d}"))
        if cpf_valido(base[3:] + dv):
            return base + dv
    raise AssertionError("sem CNPJ sintético")


AMBIGUO = _cnpj_que_passa_como_cpf()
AMBIGUO_PONTUADO = f"{AMBIGUO[:2]}.{AMBIGUO[2:5]}.{AMBIGUO[5:8]}/{AMBIGUO[8:12]}-{AMBIGUO[12:]}"
CPF_DO_AMBIGUO = AMBIGUO[3:]


def test_o_cnpj_sintetico_e_o_caso_ambiguo() -> None:
    assert cnpj_valido(AMBIGUO)
    assert cpf_valido(CPF_DO_AMBIGUO)
    assert conferir(json.dumps({"x": AMBIGUO}).encode(), Dicionario("x"))["cpf_com_zeros"] == 1


def _com_fonte_e_clinica_ambiguas() -> DeclaracaoSintetica:
    dec = _dec()
    _, _, valores = dec.rendimentos_pj[0]
    dec.rendimentos_pj.append(("Fonte Sintetica Zero", AMBIGUO_PONTUADO, valores))
    dec.pagamentos.append(("10", "Clinica Sintetica Zero", AMBIGUO_PONTUADO,
                           [Decimal("300"), Decimal("0")]))  # fmt: skip
    return dec


def test_cnpj_de_origem_pj_que_passa_como_cpf_entra_e_o_plano_publica() -> None:
    """Registro 21 (só PJ) e registro 26 com indicador 2: o tipo vem da origem."""
    m = mapear([_entrada(dec=_com_fonte_e_clinica_ambiguas())], MAPA)
    assert AMBIGUO in m.cnpjs
    fatos = [f for f in _nos(m, "FatoFiscal") if f.get("contraparte_cnpj") == AMBIGUO]
    assert {f["natureza"] for f in fatos} == {RENDIMENTO_PJ, PAGAMENTO}
    plano = plano_entregue(m, "production")
    conteudo = serializar_plano(plano, m.dicionarios, m.cnpjs)
    assert AMBIGUO.encode() in conteudo  # o formato do Extrator não muda
    assert conferir_plano(conteudo, m.dicionarios, m.cnpjs) == Counter()
    # Sem a proveniência, o mesmo plano é recusado: a exceção não vem do DV.
    assert conferir_plano(conteudo, m.dicionarios)["cpf_com_zeros"] >= 1
    with pytest.raises(ResiduoError):
        serializar_plano(plano, m.dicionarios)


@pytest.mark.parametrize(
    "props",
    [{"contraparte_cnpj": AMBIGUO, "contraparte_nome": AMBIGUO},
     {"contraparte_nome": f"PAGO A {AMBIGUO}"}, {"cnpj": AMBIGUO}, {"discriminacao": AMBIGUO}],
)  # fmt: skip
def test_o_mesmo_valor_em_outro_campo_ou_texto_continua_recusado(props: dict[str, str]) -> None:
    conteudo = json.dumps({"comandos": [{"params": {"linhas": [{"props": props}]}}]}).encode()
    assert sum(conferir_plano(conteudo, [Dicionario("CT-101")], frozenset({AMBIGUO})).values()) >= 1


def test_cpf_com_zeros_recusado_mesmo_quando_o_dv_de_cnpj_coincide() -> None:
    """Sem o tipo da origem, o valor é CPF com zeros, mesmo no campo do CNPJ."""
    conteudo = json.dumps({"props": {"contraparte_cnpj": AMBIGUO}}).encode()
    assert conferir_plano(conteudo, [Dicionario("CT-101")])["cpf_com_zeros"] >= 1
    outro = frozenset({"11222333000181"})  # outro CNPJ de origem não libera este valor
    assert conferir_plano(conteudo, [Dicionario("CT-101")], outro)["cpf_com_zeros"] >= 1
    # No mapeador: só o CNPJ pontuado que o #340 entregou entra em contraparte_cnpj.
    cpf_pontuado = (
        f"{CPF_DO_AMBIGUO[:3]}.{CPF_DO_AMBIGUO[3:6]}.{CPF_DO_AMBIGUO[6:9]}-{CPF_DO_AMBIGUO[9:]}"
    )
    for sem_origem in (AMBIGUO, cpf_pontuado, AMBIGUO_PONTUADO[:-1] + "0"):
        with pytest.raises(NaoCarregavelError, match="tipo confirmado"):
            _cnpj(sem_origem)
    assert _cnpj(AMBIGUO_PONTUADO) == AMBIGUO


def test_pagamento_a_pf_sai_em_hmac_e_nunca_em_contraparte_cnpj() -> None:
    """Registro 26 com indicador 1: o CPF cujo número com zeros passa no DV de CNPJ vira HMAC."""
    dec = _dec()
    pontuado = (
        f"{CPF_DO_AMBIGUO[:3]}.{CPF_DO_AMBIGUO[3:6]}.{CPF_DO_AMBIGUO[6:9]}-{CPF_DO_AMBIGUO[9:]}"
    )
    dec.pagamentos.append(("10", "Pessoa Sintetica Zero", pontuado, [Decimal("300"), Decimal("0")]))
    m = mapear([_entrada(dec=dec)], MAPA)
    hmac = pseudonimizar_cpf(CPF_DO_AMBIGUO, DEV)
    (fato,) = [f for f in _nos(m, "FatoFiscal") if f.get("contraparte_pseudonimo") == hmac]
    assert "contraparte_cnpj" not in fato
    assert not m.cnpjs & {AMBIGUO, CPF_DO_AMBIGUO}
    conteudo = serializar_plano(plano_entregue(m, "production"), m.dicionarios, m.cnpjs)
    assert CPF_DO_AMBIGUO.encode() not in conteudo
    assert conferir_plano(conteudo, m.dicionarios, m.cnpjs) == Counter()


# ------------------------------------------------- #357: nenhum algarismo no texto livre do plano


def _plano_com(campo: str, texto: str) -> bytes:
    return json.dumps({"comandos": [{"params": {"linhas": [{"props": {campo: texto}}]}}]}).encode()


def _rotulado(dossie: str, rotulo: str) -> Dicionario:
    dic = Dicionario(dossie)
    dic.nome(f"Pessoa Ficticia {dossie}", rotulo)
    return dic


@pytest.mark.parametrize("campo", ["identificador", "contraparte_nome"])
def test_plano_com_algarismo_no_texto_livre_e_recusado(campo: str) -> None:
    dic = [Dicionario("CT-101")]

    def fora(texto: str, dicionarios: list[Dicionario] = dic) -> int:
        return conferir_plano(_plano_com(campo, texto), dicionarios)["algarismo_no_texto_livre"]

    assert fora("CONTA PREMIER 123456789") == 1
    assert fora("RUA FICTICIA, 12") == 1
    assert fora("CONTA PREMIER <CONTA> EM 31/12/2025, R$ 1.000,00") == 2  # valor e data também
    assert fora("RUA DA FONTE-123") == 1
    assert conferir_plano(_plano_com(campo, "CONTA PREMIER <CONTA> E <CPF>"), dic) == Counter()
    # Rótulo só por pertinência ao que a execução gerou, somando os dicionários da carga.
    assert fora("FONTE-3 E BENEFICIARIO-12") == 2
    dois = [_rotulado("CT-101", "FONTE-3"), _rotulado("CT-102", "BENEFICIARIO-12")]
    assert conferir_plano(_plano_com(campo, "FONTE-3 E BENEFICIARIO-12"), dois) == Counter()
    assert fora("FONTE-3 E BENEFICIARIO-13", dois) == 1


@pytest.mark.parametrize("campo", ["identificador", "contraparte_nome", "descricao", "rotulo"])
def test_sessenta_e_quatro_algarismos_fora_do_campo_de_hash_sao_residuo(campo: str) -> None:
    """Revisões 3 e 4 do #359: o hash só vira marcador pelo NOME do campo, nunca pelo formato, e
    é achado em qualquer caixa."""
    for valor in ("7" * 64, "a1" * 32, "A" * 64, "A1" * 32, "a1" * 40):
        achados = conferir_plano(_plano_com(campo, valor), [Dicionario("CT-101")])
        assert achados["hash_fora_do_campo_de_hash"] == 1, (campo, valor)


@pytest.mark.parametrize("campo", ["hash", "id", "id_pseudonimo", "de", "para", "chave"])
def test_hash_no_campo_de_hash_vira_marcador(campo: str) -> None:
    assert conferir_plano(_plano_com(campo, "a1" * 32), [Dicionario("CT-101")]) == Counter()
    lista = json.dumps({"comandos": [{"params": {campo: ["a1" * 32, "b2" * 32]}}]}).encode()
    assert conferir_plano(lista, [Dicionario("CT-101")]) == Counter()
    # Só o valor inteiro em minúsculas, como o código gera; em maiúsculas é resíduo.
    maiusculo = conferir_plano(_plano_com(campo, "A1" * 32), [Dicionario("CT-101")])
    assert maiusculo == Counter(hash_fora_do_campo_de_hash=1)
