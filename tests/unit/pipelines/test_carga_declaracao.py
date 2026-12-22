"""Declaração do exercício anterior → dossiê em análise no Grafo 2 (#18 parte 2).

Sem Neo4j e sem OpenAI. Modelo do ADR 0003 seção 4: a declaração não cria Dossie; é um
Documento que INTEGRA o dossiê em análise, com o saldo de 31/12 nos itens da pessoa.
"""

from __future__ import annotations

import copy
import hashlib
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from irpf_ai.pipelines.declaracao import parser
from irpf_ai.pipelines.declaracao.carga import (
    DONO,
    DossieAlvo,
    ItemExistente,
    NaoCarregavelError,
    alvo_da_consulta,
    carregar_mapeamento,
    chave_identificador,
    chave_titular,
    consulta_alvo,
    ids_sinteticos,
    mapear,
    pais_iso,
    plano_declaracao,
    tipo_item,
)
from irpf_ai.pipelines.declaracao.sintetica import DeclaracaoSintetica, completa, de_spec
from irpf_ai.pipelines.sinteticos import PASSIVOS, SPEC_PADRAO, carregar_spec

MAPA = carregar_mapeamento()
SPEC = carregar_spec(SPEC_PADRAO)
IDS = ids_sinteticos(SPEC)


def _pseudo(chave: str = "a") -> Any:
    return lambda cpf: hashlib.sha256(f"{chave}|{cpf}".encode()).hexdigest()


def _alvo_do_spec(ct: str, status: str | None = "aberto") -> DossieAlvo:
    """O que ``consulta_alvo`` devolveria do grafo depois da carga do #11."""
    d = next(x for x in SPEC.dossies if x.id == ct)
    itens: dict[str, list[ItemExistente]] = {}
    for it in d.itens:
        natureza = "passivo" if it.tipo in PASSIVOS else "ativo"
        itens.setdefault(chave_identificador(it.identificador), []).append(
            ItemExistente(f"SINT-{ct}/{it.chave}", natureza)
        )
    return DossieAlvo(f"SINT-{ct}", SPEC.ano_calendario, status, itens)


def _ler(dec: DeclaracaoSintetica) -> tuple[parser.DeclaracaoExtraida, str]:
    pdf = dec.pdf()
    return parser.extrair(pdf), hashlib.sha256(pdf).hexdigest()


def _sintetica(ct: str = "CT-001", dec: DeclaracaoSintetica | None = None, **kw: Any) -> Any:
    d, h = _ler(dec or de_spec(SPEC)[ct])
    assert d.cpf is not None
    titular = chave_titular(d.cpf, _pseudo(), IDS)
    alvo = kw.pop("alvo", None) or _alvo_do_spec(ct)
    return mapear(d, h, mapeamento=MAPA, alvo=alvo, titular=titular, sintetico=True, **kw)


def _real(dec: DeclaracaoSintetica, alvo: DossieAlvo | None = None) -> Any:
    d, h = _ler(dec)
    assert d.cpf is not None
    titular = chave_titular(d.cpf, _pseudo(), None)
    alvo = alvo or DossieAlvo("DOS-REAL-1", 2026, "em_analise", {})
    return mapear(d, h, mapeamento=MAPA, alvo=alvo, titular=titular, sintetico=False)


# --------------------------------------------------------------------- portão


def test_revisao_e_sem_texto_nunca_carregam() -> None:
    dec = completa()
    dec.totais_adulterados["bens"] = [Decimal("1.00"), Decimal("2.00")]
    d, h = _ler(dec)
    assert d.status == "revisao"
    alvo = DossieAlvo("DOS-REAL-1", 2026, "em_analise", {})
    titular = ("id_pseudonimo", "p")
    with pytest.raises(NaoCarregavelError, match="só declaração 'ok'"):
        mapear(d, h, mapeamento=MAPA, alvo=alvo, titular=titular, sintetico=False)
    vazia = parser.DeclaracaoExtraida(status="sem_texto")
    with pytest.raises(NaoCarregavelError, match="sem_texto"):
        mapear(vazia, h, mapeamento=MAPA, alvo=alvo, titular=titular, sintetico=False)


def test_sem_nome_lido_nao_carrega() -> None:
    d, h = _ler(completa())
    d.nome = None
    alvo = DossieAlvo("DOS-REAL-1", 2026, "em_analise", {})
    with pytest.raises(NaoCarregavelError, match="nome do titular não lido"):
        mapear(d, h, mapeamento=MAPA, alvo=alvo, titular=("id_pseudonimo", "p"), sintetico=False)


@pytest.mark.parametrize(
    ("alvo", "erro"),
    [
        (DossieAlvo("DOS-1", 2025, "em_analise", {}), "ano-calendário seguinte"),
        (DossieAlvo("DOS-1", 2026, "concluido", {}), "status 'concluido'"),
        (DossieAlvo("DOS-1", 2026, "arquivado", {}), "status 'arquivado'"),
    ],
)
def test_so_entra_em_dossie_em_analise_do_ano_seguinte(alvo: DossieAlvo, erro: str) -> None:
    with pytest.raises(NaoCarregavelError, match=erro):
        _real(completa(), alvo)


def test_dossie_sem_status_conta_como_em_analise_na_transicao() -> None:
    # TODO(#87): vira recusa quando toda carga de Dossie gravar status.
    assert _real(completa(), DossieAlvo("DOS-1", 2026, None, {})).dossie == "DOS-1"


# ----------------------------------------------------------------- mapeamento


def test_nao_cria_dossie_e_integra_o_dossie_em_analise() -> None:
    m = _sintetica()
    assert m.dossie == "SINT-CT-001"
    assert not any(n.label in ("Dossie", "FatoFiscal", "PessoaFisica") for n in m.nos)
    doc = next(n for n in m.nos if n.label == "Documento")
    assert doc.props["tipo_codigo"] == "TD-DECLARACAO-ANTERIOR"
    assert doc.props["ano_calendario"] == 2025  # o anterior, por definição
    rels = {(r.tipo, r.de, r.para) for r in m.rels}
    assert ("INTEGRA", ("Documento", m.documento), ("Dossie", "SINT-CT-001")) in rels
    assert m.titular == ("PessoaFisica", "SINT-PF-alfa")


def test_itens_casados_por_identificador_ganham_o_saldo_de_31_12_anterior() -> None:
    m = _sintetica()
    assert (m.itens_casados, m.itens_novos) == (3, 0)
    casados = {k for label, k in m.externos if label == "ItemPatrimonial"}
    assert casados == {
        "SINT-CT-001/quotas-beta",
        "SINT-CT-001/conta-aurora",
        "SINT-CT-001/apartamento-sp",
    }
    saldos = {s.chave: s.props for s in m.saldos}
    conta = saldos["SINT-CT-001/conta-aurora/saldo/2025-12-31/declaracao"]
    assert (conta["valor"], conta["base"], conta["fonte_dado"]) == (62400.0, "custo", "declaracao")
    assert all(s["data"] == "2025-12-31" for s in saldos.values())  # só 31/12 do ano anterior
    origem = [r for r in m.rels if r.tipo == "EXTRAIDO_DE"]
    assert len(origem) == len(saldos)
    assert all(r.props["confianca"] == 1.0 and r.props["pagina"] >= 1 for r in origem)
    assert {r.para[1] for r in m.rels if r.tipo == "REFERE_SE_A"} == casados


def test_item_so_da_declaracao_anterior_vira_item_novo_da_pessoa() -> None:
    dec = copy.deepcopy(de_spec(SPEC)["CT-001"])
    veiculo = ("02", "01", "Veículo sintético vendido em 2026", "105 - BRASIL",
               Decimal("40000.00"), Decimal("40000.00"))  # fmt: skip
    dec.bens.append(veiculo)
    m = _sintetica(dec=dec)
    assert (m.itens_casados, m.itens_novos, m.itens_sem_tipo) == (3, 1, 1)
    novo = next(n for n in m.nos if n.label == "ItemPatrimonial")
    assert novo.chave.startswith("SINT-CT-001/declaracao-anterior/bem/0201-")
    assert novo.props["natureza"] == "ativo"
    assert "tipo_codigo" not in novo.props  # sem TipoItem no núcleo: candidato
    assert novo.props["escopo_carga"] == "SINT-CT-001"
    assert novo.props["sintetico"] is True
    possui = [(r.de, r.para[1]) for r in m.rels if r.tipo == "POSSUI"]
    assert possui == [(("PessoaFisica", "SINT-PF-alfa"), novo.chave)]


def test_divida_casa_com_passivo_e_ambiguidade_ou_natureza_diferente_abortam() -> None:
    m = _sintetica("CT-003")
    assert m.itens_novos == 0
    assert any(s.chave.startswith("SINT-CT-003/") for s in m.saldos)
    alvo = _alvo_do_spec("CT-001")
    chave = chave_identificador("Conta corrente e CDB no Banco Aurora")
    duplo = dict(alvo.itens) | {chave: [*alvo.itens[chave], ItemExistente("SINT-X/outro", "ativo")]}
    with pytest.raises(NaoCarregavelError, match="ambíguo"):
        _sintetica(alvo=DossieAlvo(alvo.id, alvo.ano_calendario, alvo.status, duplo))
    trocado = dict(alvo.itens) | {chave: [ItemExistente("SINT-X/passivo", "passivo")]}
    with pytest.raises(NaoCarregavelError, match="natureza"):
        _sintetica(alvo=DossieAlvo(alvo.id, alvo.ano_calendario, alvo.status, trocado))


def test_chaves_por_conteudo_nao_renumeram() -> None:
    dec = completa()
    a = {n.chave for n in _real(dec).nos if n.label == "ItemPatrimonial"}
    dec.bens = dec.bens[1:]
    b = {n.chave for n in _real(dec).nos if n.label == "ItemPatrimonial"}
    assert b < a
    dec.bens = [dec.bens[0], dec.bens[0]]
    ids = [n.chave for n in _real(dec).nos if n.label == "ItemPatrimonial"]
    assert len(set(ids)) == len(ids)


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
        "Imóvel em condomínio com 111 444 777 35, matrícula 9",  # grupos com espaço
        "Conta conjunta com 111444777-35 no Banco Aurora",  # só o hífen antes do DV
        "Cotas com CPF111.444.777/35",
        "Conta DOC11144477735 no Banco Aurora",  # letra encostada antes
        "Conta 11144477735DE Banco Aurora",  # letra encostada depois
        "Apartamento em nome de Contribuinte Sintético, matrícula 1",
        "Quotas de CONTRIBUINTE SINTETICO na Beta",
    ],
)
def test_cpf_ou_nome_em_claro_abortam(discriminacao: str) -> None:
    dec = completa()
    g, c, _, pais, a, b = dec.bens[0]
    dec.bens[0] = (g, c, discriminacao, pais, a, b)
    with pytest.raises(NaoCarregavelError, match="em claro"):
        _real(dec)


@pytest.mark.parametrize("nome", ["Pessoa X. Ficticia", "Pessoa D'Exemplo"])
def test_nome_com_inicial_ou_apostrofo_em_claro_aborta_antes_do_plano(nome: str) -> None:
    dec = completa()
    dec.nome = nome
    g, c, _, pais, a, b = dec.bens[0]
    dec.bens[0] = (g, c, f"Apartamento em nome de {nome}, matrícula 1", pais, a, b)
    with pytest.raises(NaoCarregavelError, match="nome do titular em claro"):
        _real(dec)


@pytest.mark.parametrize("mascarado", ["*** ***", "X. Y.", "123 456"])
def test_nome_sem_palavras_utilizaveis_recusa(mascarado: str) -> None:
    dec = completa()
    dec.nome = mascarado
    g, c, _, pais, a, b = dec.bens[0]
    dec.bens[0] = (g, c, "Apartamento de Contribuinte Sintético", pais, a, b)
    with pytest.raises(NaoCarregavelError, match="sem palavras utilizáveis"):
        _real(dec)


def test_cnpj_e_numeros_que_nao_sao_cpf_passam() -> None:
    dec = completa()
    g, c, _, pais, a, b = dec.bens[0]
    texto = "Quotas da empresa 11222333000181, contrato 12345678901, ref. AB12345678901"
    dec.bens[0] = (g, c, texto, pais, a, b)
    _real(dec)  # 12345678901 tem DV inválido; CNPJ tem 14 dígitos


def test_plano_nao_carrega_cpf_nem_nome() -> None:
    dec = completa()
    bruto = json.dumps(plano_declaracao(_real(dec), "development"), ensure_ascii=False)
    for cpf in (dec.cpf, *(x[3] for x in dec.dependentes)):
        assert cpf not in bruto
        assert cpf.replace(".", "").replace("-", "") not in bruto
    assert dec.nome not in bruto


# ------------------------------------------------------------------- sintético


def test_modo_sintetico_recusa_cpf_fora_da_especificacao() -> None:
    with pytest.raises(NaoCarregavelError, match="fora da especificação"):
        chave_titular("529.982.247-25", _pseudo(), IDS)


def test_versao_independe_da_chave_e_muda_com_o_conteudo() -> None:
    d, _ = _ler(de_spec(SPEC)["CT-001"])
    assert d.cpf is not None
    titulares = [chave_titular(d.cpf, _pseudo(k), IDS) for k in "ab"]
    assert titulares[0] == titulares[1] == ("id_sintetico", "SINT-PF-alfa")
    a = _sintetica()
    dec = copy.deepcopy(de_spec(SPEC)["CT-001"])
    dec.bens = dec.bens[:2]
    assert _sintetica(dec=dec).versao_carga != a.versao_carga


def test_todas_as_declaracoes_sinteticas_casam_todos_os_itens() -> None:
    for ct, dec in de_spec(SPEC).items():
        m = _sintetica(ct, dec=dec)
        assert m.itens_novos == 0, ct
        assert m.itens_casados == len(m.saldos), ct


# ------------------------------------------------------------- alvo e plano


def test_consulta_do_alvo_e_so_leitura_e_sem_cpf() -> None:
    c = consulta_alvo(("id_sintetico", "SINT-PF-alfa"), 2026, sintetico=True)
    assert c["modo"] == "consulta"
    assert c["consultas"][0]["params"]["sintetico"] is True
    cypher = c["consultas"][0]["cypher"]
    for no in ("p", "d", "q", "i"):  # pessoa, dossiê, dependentes e itens do mesmo escopo
        assert f"coalesce({no}.sintetico, false) = $sintetico" in cypher
    assert not any(p in cypher for p in ("MERGE", "CREATE", "SET ", "DELETE"))
    assert "{id_sintetico: $pessoa}" in cypher
    with pytest.raises(NaoCarregavelError, match="nenhum dossiê"):
        alvo_da_consulta([])
    with pytest.raises(NaoCarregavelError, match="mais de um"):
        alvo_da_consulta([{"dossie": "a"}, {"dossie": "b"}])
    item = {"id": "x", "natureza": "ativo", "identificador": "Conta Á"}
    linha = {"dossie": "SINT-CT-001", "ano_calendario": 2026, "status": "aberto", "itens": [item]}
    assert alvo_da_consulta([linha]).itens == {"CONTA A": [ItemExistente("x", "ativo")]}


def test_plano_guardas_antes_saldo_sem_sobrescrever_e_varredura_no_escopo() -> None:
    m = _sintetica()
    cmds = plano_declaracao(m, "development")["comandos"]
    guardas = [c for c in cmds if c["guarda"]]
    assert all(c["guarda"] for c in cmds[: len(guardas)])
    alvos = " | ".join(c["params"]["alvo"] for c in guardas)
    for esperado in (
        "titular e dossiê em análise",
        "item casado ausente ou do outro escopo",
        "Documento de outra origem",
        "Saldo de outra carga com outro valor",
    ):
        assert esperado in alvos
    titular = next(c for c in guardas if c["params"]["alvo"] == "titular e dossiê em análise")
    assert "coalesce(p.sintetico, false) = $sintetico" in titular["cypher"]
    assert "coalesce(d.sintetico, false) = $sintetico" in titular["cypher"]
    retirada = next(c for c in cmds if "SET n.carga = null" in c["cypher"])
    assert "CASE WHEN n:Documento THEN n.hash <> $documento" in retirada["cypher"]
    saldo = next(c for c in cmds if c["cypher"].startswith("UNWIND $linhas AS l MERGE (n:Saldo"))
    assert "WHERE n.carga = $dono" in saldo["cypher"]  # o de outra carga fica como está
    assert cmds[-1]["params"]["controle"] == f"{DONO}:SINT-CT-001"
    varredura = [c for c in cmds if not c["guarda"] and "escopo_carga" in c["cypher"]]
    assert varredura
    assert all(c["params"]["dossie"] == "SINT-CT-001" for c in varredura)
    assert not any("MERGE (n:Dossie" in c["cypher"] for c in cmds)


# ------------------------------------------------------------------------- CLI


def test_cli_carrega_so_as_ok_no_dossie_lido_do_grafo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from irpf_ai.pipelines import __main__ as cli

    pasta = tmp_path / "decl"
    pasta.mkdir()
    (pasta / "a.pdf").write_bytes(completa().pdf())
    ruim = completa()
    ruim.totais_adulterados["bens"] = [Decimal("1.00"), Decimal("2.00")]
    (pasta / "b.pdf").write_bytes(ruim.pdf())
    escritas: list[dict[str, Any]] = []

    def railway(plano: dict[str, Any], env: str) -> dict[str, Any]:
        if plano.get("modo") == "consulta":
            linha = {"dossie": "DOS-REAL-1", "ano_calendario": 2026, "status": "em_analise"}
            return {"resultados": {"alvo": [{**linha, "itens": []}]}}
        escritas.append(plano)
        return {"ok": True}

    monkeypatch.setattr(cli, "_pseudonimizador", lambda env: _pseudo())
    monkeypatch.setattr(cli, "executar_no_railway", railway)
    saida: list[str] = []
    monkeypatch.setattr(cli.sys.stdout, "write", saida.append)
    base = ["declaracoes", "--env", "development", "--pasta", str(pasta)]
    assert cli.main([*base, "--data-dir", str(tmp_path / "d"), "--carregar"]) == 0
    resultado = json.loads("".join(saida))
    por_status = {r["status"]: r for r in resultado["resultados"]}
    assert por_status["ok"]["carga"]["carregado"] is True
    assert por_status["ok"]["carga"]["dossie"] == "DOS-REAL-1"
    assert por_status["revisao"]["carga"] == {
        "carregado": False,
        "recusa": "status revisao: só declaração 'ok' carrega",
    }
    assert len(escritas) == 1
    with pytest.raises(SystemExit, match="production"):
        cli.main(["declaracoes", "--env", "production", *base[3:], "--carregar"])


def _so_nome_em_claro() -> DeclaracaoSintetica:
    dec = completa()
    dec.nome = "Pessoa X. Ficticia"
    g, c, _, pais, a, b = dec.bens[0]
    dec.bens[0] = (g, c, "Apartamento em nome de Pessoa X. Ficticia", pais, a, b)
    return dec


def _so_cpf_encostado() -> DeclaracaoSintetica:
    dec = completa()
    g, c, _, pais, a, b = dec.bens[0]
    dec.bens[0] = (g, c, "Apartamento DOC11144477735 matrícula 1", pais, a, b)
    return dec


@pytest.mark.parametrize("fabrica", [_so_nome_em_claro, _so_cpf_encostado])
def test_cli_recusa_pii_antes_de_gravar_o_plano_e_de_enviar(
    fabrica: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from irpf_ai.pipelines import __main__ as cli

    pasta = tmp_path / "decl"
    pasta.mkdir()
    (pasta / "a.pdf").write_bytes(fabrica().pdf())
    escritas: list[dict[str, Any]] = []

    def railway(plano: dict[str, Any], env: str) -> dict[str, Any]:
        if plano.get("modo") == "consulta":
            linha = {"dossie": "DOS-REAL-1", "ano_calendario": 2026, "status": "em_analise"}
            return {"resultados": {"alvo": [{**linha, "itens": []}]}}
        escritas.append(plano)
        return {"ok": True}

    monkeypatch.setattr(cli, "_pseudonimizador", lambda env: _pseudo())
    monkeypatch.setattr(cli, "executar_no_railway", railway)
    saida: list[str] = []
    monkeypatch.setattr(cli.sys.stdout, "write", saida.append)
    dados = tmp_path / "d"
    args = ["declaracoes", "--env", "development", "--pasta", str(pasta), "--data-dir", str(dados)]
    assert cli.main([*args, "--carregar"]) == 0
    resultado = json.loads("".join(saida))["resultados"][0]
    assert resultado["status"] == "ok"  # o parser aceita: quem recusa é o portão da carga
    assert resultado["carga"]["carregado"] is False
    assert "em claro" in resultado["carga"]["recusa"]
    assert escritas == []
    assert not list(dados.glob("**/plano-declaracao-*"))
    assert "11144477735" not in "".join(saida)
    assert "Ficticia" not in "".join(saida)
