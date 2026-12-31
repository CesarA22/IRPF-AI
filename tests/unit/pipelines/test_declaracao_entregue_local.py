"""Escolha da versão, plano local e saída do comando da declaração entregue (#343, ADR 0017).

Só DBK SINTÉTICO. Nenhum teste conecta a banco nem lê variável de ambiente real.
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import re
from collections import Counter
from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import SecretStr

from irpf_ai.core.security import cnpj_valido, cpf_valido, pseudonimizar_cpf
from irpf_ai.pipelines.declaracao import entregue_local as el
from irpf_ai.pipelines.declaracao.carga import NaoCarregavelError, carregar_mapeamento
from irpf_ai.pipelines.declaracao.entregue import (
    Entrada,
    conferir_plano,
    mapear,
    plano_entregue,
    serializar_plano,
)
from irpf_ai.pipelines.declaracao.entregue_local import (
    Manifesto,
    Preparado,
    Versao,
    escolher,
    gravar_conferido,
    preparar,
)
from irpf_ai.pipelines.declaracao.pseudonimizar import (
    GRUPOS_DE_CONTA,
    ROTULO_ALHEIO,
    Dicionario,
    GravacaoError,
    ResiduoError,
    conferir,
    gravar_saida,
    pseudonimizar_dbk,
)
from irpf_ai.pipelines.declaracao.sintetica import DeclaracaoSintetica, completa
from irpf_ai.pipelines.sinteticos import cpf_sintetico

DEV = SecretStr("chave-sintetica-dev")


def _declaracao(cpf: str, valor: str = "1") -> DeclaracaoSintetica:
    d = completa()
    d.cpf = cpf
    d.bens[1] = (*d.bens[1][:4], Decimal(valor), Decimal(valor))
    return d


def _dbk(cpf: str = "529.982.247-25", valor: str = "1", retificadora: bool = False) -> bytes:
    bruto = _declaracao(cpf, valor).dbk()
    if retificadora:
        bruto = bruto[:20] + b"1" + bruto[21:]
    return bruto


def _pontuado(cpf: str) -> str:
    return f"{cpf[:3]}.{cpf[3:6]}.{cpf[6:9]}-{cpf[9:]}"


OUTRO = _pontuado(cpf_sintetico("entregue-local-outro"))


def _v(conteudo: bytes, quando: float) -> Versao:
    return Versao(conteudo, quando)


# ------------------------------------------------------------------------------ escolha


def test_versao_unica() -> None:
    e = escolher("CT-101", [_v(_dbk(), 1.0)], ambiente="production", confirmado=None)
    assert e.versao is not None
    assert e.motivo == "versão única"
    assert e.descartadas == ()


def test_copias_identicas_contam_como_uma_versao() -> None:
    e = escolher("CT-101", [_v(_dbk(), 1.0), _v(_dbk(), 2.0)], ambiente="production",
                 confirmado=None)  # fmt: skip
    assert e.motivo == "versão única"


def test_em_development_vale_a_data_do_arquivo_e_registra_as_descartadas() -> None:
    velha, nova = _v(_dbk(valor="1"), 1_700_000_000.0), _v(_dbk(valor="2"), 1_700_000_100.0)
    e = escolher("CT-101", [nova, velha], ambiente="development", confirmado=None)
    assert e.versao is nova
    assert e.motivo == "escolhido pela data do arquivo"
    assert e.descartadas == (velha.resumo(),)
    assert velha.sha256[:8] in e.descartadas[0]


def test_retificadora_vence_a_data_do_arquivo() -> None:
    retif, nova = _v(_dbk(valor="1", retificadora=True), 1.0), _v(_dbk(valor="2"), 9.0)
    assert retif.retificadora
    e = escolher("CT-101", [nova, retif], ambiente="development", confirmado=None)
    assert e.versao is retif
    assert e.motivo == "retificadora"


def test_empate_recusa() -> None:
    a, b = _v(_dbk(valor="1"), 5.0), _v(_dbk(valor="2"), 5.0)
    with pytest.raises(NaoCarregavelError, match="empate"):
        escolher("CT-101", [a, b], ambiente="development", confirmado=None)


def test_versoes_de_titulares_diferentes_recusam() -> None:
    with pytest.raises(NaoCarregavelError, match="titulares diferentes"):
        escolher("CT-101", [_v(_dbk(), 1.0), _v(_dbk(OUTRO), 2.0)], ambiente="development",
                 confirmado=None)  # fmt: skip


def test_em_production_dossie_ambiguo_sem_confirmacao_fica_fora() -> None:
    a, b = _v(_dbk(valor="1"), 1.0), _v(_dbk(valor="2"), 2.0)
    e = escolher("CT-101", [a, b], ambiente="production", confirmado=None)
    assert e.versao is None
    assert e.motivo == "versão a confirmar (2 versões)"
    assert len(e.descartadas) == 2


def test_versao_confirmada_vale_em_qualquer_ambiente_e_precisa_existir() -> None:
    a, b = _v(_dbk(valor="1"), 1.0), _v(_dbk(valor="2"), 2.0)
    e = escolher("CT-101", [a, b], ambiente="production", confirmado=a.sha256)
    assert e.versao is a
    assert e.motivo == "versão confirmada pelo escritório"
    with pytest.raises(NaoCarregavelError, match="confirmada"):
        escolher("CT-101", [a, b], ambiente="production", confirmado="0" * 64)


# ------------------------------------------------------------------------------ preparar


def _manifesto(*itens: dict[str, object]) -> Manifesto:
    return Manifesto.model_validate({"dossies": list(itens)})


def _leitor(arquivos: dict[str, list[Versao]]):  # type: ignore[no-untyped-def]
    def ler(caminhos: Sequence[Path], dossie: str) -> list[Versao]:
        return [v for c in caminhos for v in arquivos[c.name]]

    return ler


def test_production_leva_so_os_dossies_sem_ambiguidade() -> None:
    arquivos = {
        "a": [_v(_dbk(), 1.0)],
        "b1": [_v(_dbk(OUTRO, valor="1"), 1.0)],
        "b2": [_v(_dbk(OUTRO, valor="2"), 2.0)],
    }
    man = _manifesto({"dossie": "CT-101", "arquivos": ["a"]},
                     {"dossie": "CT-102", "arquivos": ["b1", "b2"]})  # fmt: skip
    prod = preparar(man, DEV, "production", _leitor(arquivos))
    assert list(prod.mapeado.resumo) == ["CT-101"]
    assert [e.motivo for e in prod.escolhas] == ["versão única", "versão a confirmar (2 versões)"]
    assert not any("DELETE" in c["cypher"] for c in prod.plano["comandos"])
    dev = preparar(man, DEV, "development", _leitor(arquivos))
    assert list(dev.mapeado.resumo) == ["CT-101", "CT-102"]
    assert json.loads(dev.conteudo) == dev.plano


def test_nada_carregavel_recusa() -> None:
    arquivos = {"b1": [_v(_dbk(valor="1"), 1.0)], "b2": [_v(_dbk(valor="2"), 2.0)]}
    man = _manifesto({"dossie": "CT-101", "arquivos": ["b1", "b2"]})
    with pytest.raises(NaoCarregavelError, match="nenhum"):
        preparar(man, DEV, "production", _leitor(arquivos))


def test_manifesto_recusa_id_fora_do_padrao_e_sha_invalido() -> None:
    with pytest.raises(ValueError, match="dossie"):
        _manifesto({"dossie": "D01", "arquivos": ["a"]})
    with pytest.raises(ValueError, match="confirmado"):
        _manifesto({"dossie": "CT-101", "arquivos": ["a"], "confirmado": "abc"})


def test_relatorio_so_com_ids_motivos_contagens_e_prefixos() -> None:
    arquivos = {"a1": [_v(_dbk(valor="1"), 1.0)], "a2": [_v(_dbk(valor="2"), 2.0)]}
    prep = preparar(_manifesto({"dossie": "CT-101", "arquivos": ["a1", "a2"]}), DEV,
                    "development", _leitor(arquivos))  # fmt: skip
    texto = el.relatorio(prep, "development", "f" * 64)
    assert "escolhido pela data do arquivo" in texto
    assert arquivos["a1"][0].sha256[:8] in texto
    assert "529" not in texto
    assert "Sint" not in texto


# ------------------------------------------------------------------------------ gravação


def test_grava_fora_de_git_e_recusa_dentro(tmp_path: Path) -> None:
    gravar_conferido(b'{"ok": 1}', tmp_path / "plano.json", [Dicionario("CT-101")])
    assert (tmp_path / "plano.json").read_bytes() == b'{"ok": 1}'
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    with pytest.raises(GravacaoError, match="repositório"):
        gravar_conferido(b"{}", repo / "plano.json", [Dicionario("CT-101")])
    assert not (repo / "plano.json").exists()


def test_residuo_nao_deixa_arquivo_nem_temporario(tmp_path: Path) -> None:
    with pytest.raises(ResiduoError):
        gravar_conferido(b'{"t": "CPF 529.982.247-25"}', tmp_path / "p.json", [Dicionario("x")])
    assert list(tmp_path.iterdir()) == []


# ------------------------------------------------------------------------------ comando


def test_production_nunca_carrega_daqui(tmp_path: Path) -> None:
    args = argparse.Namespace(manifesto="x", saida=str(tmp_path), env="production", carregar=True)
    with pytest.raises(SystemExit, match="Farol"):
        el.executar(args)


def test_erro_sai_sem_caminho_nem_dado(tmp_path: Path, capsys: pytest.CaptureFixture[str],
                                      monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    escondido = tmp_path / "Fulano Ficticio de Tal"
    escondido.mkdir()
    man = tmp_path / "m.json"
    man.write_text(json.dumps({"dossies": [{"dossie": "CT-101",
                                            "arquivos": [str(escondido / "nao.dbk")]}]}))  # fmt: skip
    monkeypatch.setattr(el, "_chave", lambda env: DEV)
    codigo = el.main(["--manifesto", str(man), "--saida", str(tmp_path), "--env", "development"])
    err = capsys.readouterr()
    assert codigo == 1
    assert "Fulano" not in err.err + err.out
    assert "CT-101" in err.err
    man.write_text("{nao é json")
    assert el.main(["--manifesto", str(man), "--saida", str(tmp_path), "--env", "development"]) == 1
    err = capsys.readouterr()
    assert err.err.strip() == "falhou: ValidationError"


def test_execucao_grava_plano_e_relatorio_e_devolve_o_hash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dbk = tmp_path / "entrada" / "x.dbk"
    dbk.parent.mkdir()
    dbk.write_bytes(_dbk())
    man = tmp_path / "m.json"
    man.write_text(json.dumps({"dossies": [{"dossie": "CT-101", "arquivos": [str(dbk)]}]}))
    saida = tmp_path / "saida"
    saida.mkdir()
    monkeypatch.setattr(el, "_chave", lambda env: DEV)
    r = el.executar(argparse.Namespace(manifesto=str(man), saida=str(saida), env="production",
                                       carregar=False))  # fmt: skip
    plano = Path(r["plano"]).read_bytes()
    assert hashlib.sha256(plano).hexdigest() == r["plano_sha256"]
    assert json.loads(plano)["ambiente"] == "production"
    assert r["dossies"] == {"CT-101": "versão única"}
    assert r["carregado"] is False
    assert "entrada" not in json.dumps(r)  # o caminho dos DBK não sai
    assert Path(r["relatorio"]).read_text(encoding="utf-8").startswith("# Carga")


# ------------------------------------------------------------------- rodada 1 do #346


@pytest.mark.parametrize("ordem", list(itertools.permutations(range(3))))
def test_escolha_nao_depende_da_ordem_das_copias(ordem: tuple[int, ...]) -> None:
    a, b = _dbk(valor="1"), _dbk(valor="2")
    copias = [_v(a, 1.0), _v(b, 2.0), _v(a, 3.0)]  # A tem a cópia mais recente
    e = escolher("CT-101", [copias[i] for i in ordem], ambiente="development", confirmado=None)
    assert e.versao is not None
    assert e.versao.conteudo == a
    assert e.versao.modificado_em == 3.0
    assert e.motivo == "escolhido pela data do arquivo"


@pytest.mark.parametrize("ordem", list(itertools.permutations(range(4))))
def test_empate_pela_copia_mais_recente_recusa_em_qualquer_ordem(ordem: tuple[int, ...]) -> None:
    a, b = _dbk(valor="1"), _dbk(valor="2")
    copias = [_v(a, 1.0), _v(b, 2.0), _v(a, 3.0), _v(b, 3.0)]
    with pytest.raises(NaoCarregavelError, match="empate"):
        escolher("CT-101", [copias[i] for i in ordem], ambiente="development", confirmado=None)


def _com_conta(dbk: bytes, conta: str) -> bytes:
    """A conta no registro 16 (posição 510, largura 20), como no leiaute 2026."""
    linhas = dbk.decode("latin-1").split("\r\n")
    for i, x in enumerate(linhas):
        if x[:2] == "16":
            linhas[i] = x[:509] + conta.ljust(20)[:20] + x[529:]
    return "\r\n".join(linhas).encode("latin-1")


def test_conta_e_nome_de_outro_titular_no_texto_saem_pela_carga_inteira(tmp_path: Path) -> None:
    """Rodada 1 do #346: a conta e o nome do CT-102 citados na discriminação do CT-101. A conta
    com espaço no meio sai pelo dicionário do outro dossiê (sem ele, a lista de permissão do #357
    a tiraria como número); o nome só sai pelo dicionário do outro dossiê."""
    d = completa()
    texto = "REFERENCIA: 8765 4321, AVULSO, COM OUTRA PESSOA FICTICIA"
    d.bens[0] = (*d.bens[0][:2], texto, *d.bens[0][3:])
    a = d.dbk()
    outro = _declaracao(OUTRO)
    outro.nome = "Outra Pessoa Ficticia"
    b = _com_conta(outro.dbk(), "87654321")
    arquivos = {"a": [_v(a, 1.0)], "b": [_v(b, 1.0)]}
    man = _manifesto({"dossie": "CT-101", "arquivos": ["a"]},
                     {"dossie": "CT-102", "arquivos": ["b"]})  # fmt: skip
    prep = preparar(man, DEV, "development", _leitor(arquivos))
    assert b"8765 4321" not in prep.conteudo
    assert b"87654321" not in prep.conteudo
    assert b"REFERENCIA: <CONTA>" in prep.conteudo
    assert b"OUTRA PESSOA FICTICIA" not in prep.conteudo
    assert f"COM {ROTULO_ALHEIO}".encode() in prep.conteudo
    # Sem a segunda passada (cada DBK com o seu dicionário), o plano é recusado pelo nome.
    entradas = [
        Entrada(ct, pseudonimizar_dbk(c, DEV, ct)) for ct, c in (("CT-101", a), ("CT-102", b))
    ]
    m = mapear(entradas, carregar_mapeamento())
    with pytest.raises(ResiduoError, match="nome"):
        serializar_plano(plano_entregue(m, "development"), m.dicionarios)
    destino = tmp_path / "p.json"
    sujo = json.dumps(plano_entregue(m, "development"), ensure_ascii=False).encode()
    with pytest.raises(ResiduoError):
        gravar_conferido(sujo, destino, m.dicionarios)
    assert list(tmp_path.iterdir()) == []


def test_releitura_do_temporario_com_residuo_nao_publica(tmp_path: Path) -> None:
    chamadas: list[bytes] = []

    def conferencia(conteudo: bytes, dicionarios: Sequence[Dicionario]) -> Counter[str]:
        chamadas.append(conteudo)
        return Counter() if len(chamadas) == 1 else Counter({"cpf": 1})

    with pytest.raises(ResiduoError):
        gravar_conferido(b"{}", tmp_path / "p.json", [Dicionario("x")], conferencia)
    assert len(chamadas) == 2
    assert list(tmp_path.iterdir()) == []


def test_plano_e_carregar_sao_exclusivos(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as erro:
        el.main(["--manifesto", "m", "--saida", str(tmp_path), "--env", "development",
                 "--plano", "--carregar"])  # fmt: skip
    assert erro.value.code == 2


# ------------------------------------------------------------------- rodada 2 do #346


def _com_texto(dbk_de: DeclaracaoSintetica, texto: str) -> DeclaracaoSintetica:
    dbk_de.bens[0] = (*dbk_de.bens[0][:2], texto, *dbk_de.bens[0][3:])
    return dbk_de


# Rodadas 2 e 4 do #346: qualquer delimitador entre agência e conta, com ou sem espaço.
PARES = [
    ("AGENCIA E CONTA", "1234 / 56789-0"), ("AG/CONTA", "1234 / 56789-0"),
    ("AGENCIA E CONTA", "1234, 56789-0"), ("AGENCIA E CONTA", "1234,56789-0"),
    ("AG/CONTA", "1234,56789-0"), ("AGENCIA E CONTA", "1234,56789"),
    ("AGENCIA E CONTA", "1234 ,56789-0"), ("AGENCIA E CONTA", "1234;56789-0"),
    ("AGENCIA E CONTA", "1234 ; 56789-0"), ("AGENCIA E CONTA", "1234/56789-0"),
    ("AGENCIA E CONTA", "1234/ 56789-0"), ("AGENCIA E CONTA", "1234 - 56789-0"),
    ("AGENCIA E CONTA", "1234 -56789-0"), ("AGENCIA E CONTA", "1234 56789-0"),
]  # fmt: skip


@pytest.mark.parametrize(("rotulo", "par"), PARES)
def test_par_agencia_e_conta_sai_dos_bytes_publicados(
    tmp_path: Path, rotulo: str, par: str
) -> None:
    texto = f"{rotulo} {par}, POUPANCA 1.234,56"
    a = _com_conta(_com_texto(completa(), texto).dbk(), "")
    prep = preparar(_manifesto({"dossie": "CT-101", "arquivos": ["a"]}), DEV, "development",
                    _leitor({"a": [_v(a, 1.0)]}))  # fmt: skip
    destino = tmp_path / "p.json"
    gravar_conferido(prep.conteudo, destino, prep.dicionarios)
    publicado = destino.read_bytes()
    assert f"{rotulo} <CONTA>, POUPANCA <NUMERO>".encode() in publicado  # o valor também sai
    assert b"56789" not in publicado
    # O par original reinjetado nos bytes publicados é recusado.
    sujo = publicado.replace(b"<CONTA>, POUPANCA", f"{par}, POUPANCA".encode(), 1)
    assert sujo != publicado
    assert conferir_plano(sujo, prep.dicionarios)["conta"] >= 1
    with pytest.raises(ResiduoError):
        gravar_conferido(sujo, tmp_path / "sujo.json", prep.dicionarios)
    assert not (tmp_path / "sujo.json").exists()


# Revisões 1 e 2 do #359: com o campo de conta estruturado vazio, o texto sai dos DOIS arquivos
# publicados (saída do #340 e plano), e o original reinjetado é recusado nos dois. "{r}" é o
# rótulo do grupo do bem.
CASOS_DA_REVISAO = [  # revisões 1 a 3 do #359: nenhum algarismo fica no texto livre
    ("CONTA PREMIER <123456789>", "CONTA PREMIER <{r}>"),
    ("CONTA PREMIER 12345,45678-9", "CONTA PREMIER {r}"),
    ("CONTA PREMIER 12345,67-89", "CONTA PREMIER {r}"),
    ("CONTA PREMIER 76543210987600", "CONTA PREMIER {r}"),  # a limpeza pontua como CNPJ
    ("RUA PROJETADA 2, 177", "RUA PROJETADA {r}, {r}"),
    ("RUA PROJETADA 2 NO 177", "RUA PROJETADA {r} NO {r}"),
    ("AVENIDA DE 9 DE JULHO, 222", "AVENIDA DE {r} DE JULHO, {r}"),
    ("RUA TESTE-FICTICIO, 177", "RUA TESTE-FICTICIO, {r}"),
    ("RUA FICTICIA, NR. 177", "RUA FICTICIA, NR. {r}"),
    # parece rótulo, mas veio do original: sai já na limpeza, como número, em qualquer grupo
    ("RUA DA FONTE-123", "RUA DA FONTE-<NUMERO>"),
    ("EDIFICIO TESTE APTO NR. 42", "EDIFICIO TESTE APTO NR. {r}"),
    ("EDIFICIO TESTE APTO-121", "EDIFICIO TESTE APTO-{r}"),
    ("EDIFICIO TESTE APTOS 11,12 E 13", "EDIFICIO TESTE APTOS {r} E {r}"),
    ("APTOS 11,12 E 13,14 E 15", "APTOS {r} E {r} E {r}"),
    ("APTOS 10 E 11,12 E 13,14", "APTOS {r} E {r} E {r}"),
    ("RUA FICTICIA, 177 ADQUIRIDA EM 31/12/2025", "RUA FICTICIA, {r} ADQUIRIDA EM {r}"),
    ("RUA FICTICIA ADQUIRIDA EM 31/02/2025", "RUA FICTICIA ADQUIRIDA EM {r}"),
    ("RUA FICTICIA ADQUIRIDA EM 29/02/2025", "RUA FICTICIA ADQUIRIDA EM {r}"),
    ("RUA FICTICIA ADQUIRIDA EM 12/0000", "RUA FICTICIA ADQUIRIDA EM {r}"),
    # data e valor válidos também saem: os úteis estão nos campos estruturados
    ("RUA FICTICIA ADQUIRIDA EM 29/02/2024", "RUA FICTICIA ADQUIRIDA EM {r}"),
    ("RUA FICTICIA ADQUIRIDA EM 12/2025", "RUA FICTICIA ADQUIRIDA EM {r}"),
    ("RUA FICTICIA SEM NUMERO VALOR 120.000,00", "RUA FICTICIA SEM NUMERO VALOR {r}"),
    ("APTO SEM NUMERO, R$ 1.234,56 EM 12/2025", "APTO SEM NUMERO, R$ {r} EM {r}"),
    (f"CODIGO {'7' * 64} AVULSO", "CODIGO {r} AVULSO"),
]


def _os_dois_arquivos(
    tmp_path: Path, texto: str, grupo: str = ""
) -> tuple[bytes, bytes, Preparado, Dicionario]:
    d = _com_texto(completa(), texto)
    if grupo:
        d.bens[0] = (grupo, *d.bens[0][1:])
    dbk = _com_conta(d.dbk(), "")
    r = pseudonimizar_dbk(dbk, DEV, "CT-101")
    gravar_saida(r, tmp_path / "saida.json")
    prep = preparar(_manifesto({"dossie": "CT-101", "arquivos": ["a"]}), DEV, "development",
                    _leitor({"a": [_v(dbk, 1.0)]}))  # fmt: skip
    gravar_conferido(prep.conteudo, tmp_path / "plano.json", prep.dicionarios)
    saida, plano = (tmp_path / "saida.json").read_bytes(), (tmp_path / "plano.json").read_bytes()
    return saida, plano, prep, r.dicionario


@pytest.mark.parametrize("grupo", ["01", "06"])
@pytest.mark.parametrize(("texto", "saida"), CASOS_DA_REVISAO)
def test_casos_da_revisao_saem_dos_dois_arquivos_e_reinjetar_e_recusado(
    tmp_path: Path, texto: str, saida: str, grupo: str
) -> None:
    rotulo = "<CONTA>" if grupo in GRUPOS_DE_CONTA else "<NUMERO>"
    esperado = saida.format(r=rotulo).encode()
    publicado_340, plano, prep, dic = _os_dois_arquivos(tmp_path, texto, grupo)
    assert esperado in publicado_340
    assert esperado in plano
    sujo_340 = publicado_340.replace(esperado, texto.encode(), 1)
    assert conferir(sujo_340, dic)["algarismo_no_texto_livre"] >= 1
    sujo = plano.replace(esperado, texto.encode(), 1)
    assert conferir_plano(sujo, prep.dicionarios)["algarismo_no_texto_livre"] >= 1
    with pytest.raises(ResiduoError):
        gravar_conferido(sujo, tmp_path / "sujo.json", prep.dicionarios)
    assert not (tmp_path / "sujo.json").exists()


@pytest.mark.parametrize("valor", ["7" * 64, "A" * 64, "a1" * 32, "A1" * 32])
@pytest.mark.parametrize("campo", ["identificador", "contraparte_nome"])
def test_sessenta_e_quatro_algarismos_no_texto_livre_nao_passam_como_hash(
    tmp_path: Path, campo: str, valor: str
) -> None:
    """Revisões 3 e 4 do #359, em qualquer caixa: recusado antes e depois da gravação
    temporária; os hashes técnicos (documento, pseudônimo, chaves) seguem no plano limpo."""
    d = completa()
    d.pagamentos.append(("10", "Clinica Ficticia", "11.222.333/0001-81",
                         [Decimal("100.00"), Decimal("0.00")]))  # fmt: skip
    dbk = _com_conta(d.dbk(), "")
    prep = preparar(_manifesto({"dossie": "CT-101", "arquivos": ["a"]}), DEV, "development",
                    _leitor({"a": [_v(dbk, 1.0)]}))  # fmt: skip
    gravar_conferido(prep.conteudo, tmp_path / "limpo.json", prep.dicionarios)
    limpo = (tmp_path / "limpo.json").read_bytes()
    assert len(re.findall(rb'"[0-9a-f]{64}"', limpo)) >= 3  # hashes técnicos ficam
    dados = json.loads(limpo)
    alvo = next(
        p for c in dados["comandos"] for linha in c["params"].get("linhas", [])
        if campo in (p := linha.get("props", {}))
    )  # fmt: skip
    alvo[campo] = valor
    sujo = json.dumps(dados, ensure_ascii=False).encode()
    achados = conferir_plano(sujo, prep.dicionarios)
    assert achados["hash_no_texto_livre"] == 1
    assert achados["hash_fora_do_campo_de_hash"] == 1
    with pytest.raises(ResiduoError):
        gravar_conferido(sujo, tmp_path / "sujo.json", prep.dicionarios)

    chamadas: list[bytes] = []

    def so_na_releitura(conteudo: bytes, dicionarios: Sequence[Dicionario]) -> Counter[str]:
        chamadas.append(conteudo)
        return Counter() if len(chamadas) == 1 else conferir_plano(sujo, dicionarios)

    with pytest.raises(ResiduoError):
        gravar_conferido(sujo, tmp_path / "sujo.json", prep.dicionarios, so_na_releitura)
    assert len(chamadas) == 2
    assert sorted(p.name for p in tmp_path.iterdir()) == ["limpo.json"]


# Revisão 4 do #359: rótulo do original colado ao CPF de terceiro, nas três grafias.
TERCEIRO = cpf_sintetico("entregue-local-terceiro")
GRAFIAS = {
    "cru": TERCEIRO,
    "pontuado": _pontuado(TERCEIRO),
    "espacado": f"{TERCEIRO[:3]} {TERCEIRO[3:6]} {TERCEIRO[6:9]} {TERCEIRO[9:]}",
}


@pytest.mark.parametrize("grafia", GRAFIAS)
@pytest.mark.parametrize("prefixo", ["BENEFICIARIO", "FONTE"])
def test_nome_junto_do_cpf_depois_de_rotulo_nao_aparece_nos_dois_arquivos(
    tmp_path: Path, prefixo: str, grafia: str
) -> None:
    texto = f"{prefixo}-{GRAFIAS[grafia]} - JOAO FICTICIO PEREIRA"
    publicado_340, plano, prep, dic = _os_dois_arquivos(tmp_path, texto)
    esperado = f"{prefixo}-<CPF> - TERCEIRO-1".encode()
    for arquivo in (publicado_340, plano):
        assert esperado in arquivo
        for parte in (b"JOAO", b"FICTICIO PEREIRA", TERCEIRO.encode()):
            assert parte not in arquivo
        assert pseudonimizar_cpf(TERCEIRO, DEV).encode() not in arquivo
    # O nome reinjetado é recusado nos dois arquivos.
    nome = b"JOAO FICTICIO PEREIRA"
    assert conferir(publicado_340.replace(b"TERCEIRO-1", nome, 1), dic)
    sujo = plano.replace(b"TERCEIRO-1", nome, 1)
    assert conferir_plano(sujo, prep.dicionarios)
    with pytest.raises(ResiduoError):
        gravar_conferido(sujo, tmp_path / "sujo.json", prep.dicionarios)


TOKENS = {
    "minusculo": "<cpf:" + "a" * 64 + ">",
    "hmac": f"<cpf:{pseudonimizar_cpf(TERCEIRO, DEV)}>",
    "maiusculo": f"<CPF:{pseudonimizar_cpf(TERCEIRO, DEV).upper()}>",
}


@pytest.mark.parametrize("token", TOKENS)
def test_token_do_original_em_qualquer_caixa_sai_inteiro_dos_dois_arquivos(
    tmp_path: Path, token: str
) -> None:
    """Revisão 4 do #359: a normalização põe o token em maiúsculas; ele sai inteiro como <CPF>,
    sem prefixo nem pedaço do hash."""
    publicado_340, plano, prep, dic = _os_dois_arquivos(
        tmp_path, f"QUOTAS DO SOCIO {TOKENS[token]}"
    )
    hexa = TOKENS[token][5:-1].lower()
    for arquivo in (publicado_340, plano):
        assert b'QUOTAS DO SOCIO <CPF>"' in arquivo
        assert hexa[:16].encode() not in arquivo.lower()
        assert hexa[-16:].encode() not in arquivo.lower()
    # Reinjetado em maiúsculas, é recusado nos dois.
    sujo_340 = publicado_340.replace(b"SOCIO <CPF>", b"SOCIO <CPF:" + b"A" * 64 + b">", 1)
    assert conferir(sujo_340, dic)["hash_no_texto_livre"] == 1
    sujo = plano.replace(b"SOCIO <CPF>", b"SOCIO <CPF:" + b"A" * 64 + b">", 1)
    assert conferir_plano(sujo, prep.dicionarios)["hash_no_texto_livre"] == 1
    with pytest.raises(ResiduoError):
        gravar_conferido(sujo, tmp_path / "sujo.json", prep.dicionarios)


def _estruturado(prep: Preparado) -> list[tuple[str, list[tuple[str, object]]]]:
    """As propriedades estruturadas de cada nó: tudo menos o texto livre e o que é hash."""
    fora = {"identificador", "contraparte_nome", "id", "hash"}
    return sorted(
        (n.label, sorted((k, v) for k, v in n.props.items() if k not in fora))
        for n in prep.mapeado.nos
    )


def test_rotulos_gerados_passam_e_valores_estruturados_nao_mudam(tmp_path: Path) -> None:
    com_numeros = "IMOVEL DE CONTRIBUINTE SINTETICO, VALOR 1.234,56 EM 31/12/2025, LOTE 12"
    for pasta in ("a", "b"):
        (tmp_path / pasta).mkdir()
    publicado_340, plano, prep, dic = _os_dois_arquivos(tmp_path / "a", com_numeros)
    esperado = b"IMOVEL DE TITULAR-CT-101, VALOR <NUMERO> EM <NUMERO>, LOTE <NUMERO>"
    assert esperado in publicado_340
    assert esperado in plano
    assert "TITULAR-CT-101" in dic.gerados()
    _, _, sem, _ = _os_dois_arquivos(tmp_path / "b", "IMOVEL SEM ALGARISMO")
    assert _estruturado(prep) == _estruturado(sem)
    saldos = {n.props["valor"] for n in prep.mapeado.nos if n.label == "Saldo"}
    assert float(completa().bens[0][5]) in saldos


def _tres(b_versoes: list[bytes]) -> tuple[Manifesto, dict[str, list[Versao]]]:
    a = _com_texto(completa(), "REFERENCIA: 87654321, AVULSO").dbk()
    man = _manifesto({"dossie": "CT-101", "arquivos": ["a"]},
                     {"dossie": "CT-102", "arquivos": ["b"]})  # fmt: skip
    return man, {"a": [_v(a, 1.0)], "b": [_v(x, float(i)) for i, x in enumerate(b_versoes)]}


def _hash_do_documento(prep: Preparado, ct: str) -> object:
    return next(n.chave for n in prep.mapeado.nos
                if n.label == "Documento" and n.props["escopo_carga"] == ct)  # fmt: skip


def test_versao_pendente_tambem_limpa_e_confirmar_depois_nao_muda_o_outro_dossie() -> None:
    """Rodada 2 do #346: B fica de fora em production (duas versões), mas a conta dele, citada
    no texto de A, sai do plano; confirmar B depois não muda o documento de A."""
    b1 = _com_conta(_dbk(OUTRO), "87654321")
    b2 = _com_conta(_com_texto(_declaracao(OUTRO), "OUTRA DISCRIMINACAO").dbk(), "87654321")
    man, arquivos = _tres([b1, b2])
    pendente = preparar(man, DEV, "production", _leitor(arquivos))
    assert [e.versao is None for e in pendente.escolhas] == [False, True]
    assert b"87654321" not in pendente.conteudo
    assert b"REFERENCIA: <CONTA>" in pendente.conteudo
    sha_b1 = hashlib.sha256(b1).hexdigest()
    confirmado = _manifesto({"dossie": "CT-101", "arquivos": ["a"]},
                            {"dossie": "CT-102", "arquivos": ["b"], "confirmado": sha_b1})  # fmt: skip
    depois = preparar(confirmado, DEV, "production", _leitor(arquivos))
    assert _hash_do_documento(depois, "CT-101") == _hash_do_documento(pendente, "CT-101")
    assert b"87654321" not in depois.conteudo


def test_conferencia_usa_o_dicionario_da_versao_pendente() -> None:
    b1 = _com_conta(_dbk(OUTRO), "87654321")
    b2 = _com_conta(_com_texto(_declaracao(OUTRO), "OUTRA DISCRIMINACAO").dbk(), "87654321")
    man, arquivos = _tres([b1, b2])
    prep = preparar(man, DEV, "production", _leitor(arquivos))
    assert len(prep.dicionarios) == len(prep.mapeado.dicionarios) + 3  # A, B1 e B2
    sujo = prep.conteudo.replace(b"REFERENCIA: <CONTA>", b"REFERENCIA: 87654321", 1)
    assert sujo != prep.conteudo
    assert conferir_plano(sujo, prep.dicionarios)["conta_do_dossie"] >= 1


SIMONE = _pontuado(cpf_sintetico("entregue-local-simone"))
HOMONIMA = _pontuado(cpf_sintetico("entregue-local-homonima"))


def _ct103(cpf_beneficiaria: str) -> bytes:
    d = _declaracao(_pontuado(cpf_sintetico("entregue-local-ct103")))
    d.pagamentos.append(("10", "Simone Ficticia", cpf_beneficiaria, [Decimal("300"), Decimal("0")]))
    return d.dbk()


@pytest.mark.parametrize("beneficiaria", [SIMONE, HOMONIMA], ids=["mesmo-cpf", "homonima"])
def test_a_ordem_dos_dossies_nao_muda_rotulo_nem_hash(beneficiaria: str) -> None:
    """Rodada 2 do #346: o nome citado no CT-101 é titular do CT-102 e beneficiária PF no CT-103
    (mesma pessoa, ou homônima de outro CPF). Em qualquer ordem, o mesmo plano, sem atribuir."""
    a = _com_texto(completa(), "IMOVEL EM COMUM COM SIMONE FICTICIA").dbk()
    b = _declaracao(SIMONE)
    b.nome = "Simone Ficticia"
    arquivos = {"a": [_v(a, 1.0)], "b": [_v(b.dbk(), 1.0)], "c": [_v(_ct103(beneficiaria), 1.0)]}
    itens = [{"dossie": "CT-101", "arquivos": ["a"]}, {"dossie": "CT-102", "arquivos": ["b"]},
             {"dossie": "CT-103", "arquivos": ["c"]}]  # fmt: skip
    conteudos = {
        preparar(
            _manifesto(*(itens[i] for i in ordem)), DEV, "production", _leitor(arquivos)
        ).conteudo
        for ordem in itertools.permutations(range(3))
    }
    assert len(conteudos) == 1
    (conteudo,) = conteudos
    assert f"IMOVEL EM COMUM COM {ROTULO_ALHEIO}".encode() in conteudo
    assert b"SIMONE" not in conteudo.upper()


# ------------------------------------------- #354: CNPJ de origem que também passa como CPF


def _cnpj_que_passa_como_cpf() -> str:
    """CNPJ sintético cujos 11 últimos algarismos também são um CPF válido (começa com 00000)."""
    for i in range(2718281, 2718281 + 1000):
        base = f"00000{i:07d}"
        dv = next(f"{x:02d}" for x in range(100) if cnpj_valido(f"{base}{x:02d}"))
        if cpf_valido(base[3:] + dv):
            return base + dv
    raise AssertionError("sem CNPJ sintético")


def test_execucao_grava_o_plano_com_cnpj_de_origem_que_passa_como_cpf(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fonte pagadora (registro 21, só PJ) com o CNPJ ambíguo: o comando grava o plano, e a
    conferência dos bytes gravados só passa com a proveniência da mesma execução."""
    cnpj = _cnpj_que_passa_como_cpf()
    d = _declaracao("529.982.247-25")
    _, _, valores = d.rendimentos_pj[0]
    pontuado = f"{cnpj[:2]}.{cnpj[2:5]}.{cnpj[5:8]}/{cnpj[8:12]}-{cnpj[12:]}"
    d.rendimentos_pj.append(("Fonte Sintetica Zero", pontuado, valores))
    dbk = tmp_path / "entrada" / "x.dbk"
    dbk.parent.mkdir()
    dbk.write_bytes(d.dbk())
    man = tmp_path / "m.json"
    man.write_text(json.dumps({"dossies": [{"dossie": "CT-101", "arquivos": [str(dbk)]}]}))
    saida = tmp_path / "saida"
    saida.mkdir()
    monkeypatch.setattr(el, "_chave", lambda env: DEV)
    r = el.executar(argparse.Namespace(manifesto=str(man), saida=str(saida), env="production",
                                       carregar=False))  # fmt: skip
    plano = Path(r["plano"]).read_bytes()
    assert hashlib.sha256(plano).hexdigest() == r["plano_sha256"]
    assert f'"contraparte_cnpj": "{cnpj}"'.encode() in plano
    manifesto = el.Manifesto.model_validate_json(man.read_bytes())
    dicionarios = preparar(manifesto, DEV, "production").dicionarios
    assert conferir_plano(plano, dicionarios, frozenset({cnpj})) == Counter()
    assert conferir_plano(plano, dicionarios)["cpf_com_zeros"] >= 1
