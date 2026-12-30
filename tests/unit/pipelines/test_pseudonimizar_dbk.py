"""Pseudonimização local do DBK (#338). Só DBK SINTÉTICO, com nomes e CPFs inventados."""

from __future__ import annotations

import json
from collections import Counter
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import SecretStr

from irpf_ai.core import config
from irpf_ai.core.security import pseudonimizar_cpf
from irpf_ai.pipelines.declaracao.dbk import Campo, ler_dbk
from irpf_ai.pipelines.declaracao.pseudonimizar import (
    NOME_DEPENDENTE,
    ChaveAusenteError,
    Dicionario,
    GravacaoError,
    Pseudonimizada,
    ResiduoError,
    conferir,
    gravar_saida,
    limpar_texto,
    pseudonimizar_dbk,
)
from irpf_ai.pipelines.declaracao.sintetica import completa
from irpf_ai.pipelines.sinteticos import cpf_sintetico

DEV, PROD = SecretStr("chave-sintetica-dev"), SecretStr("chave-sintetica-prod")
TITULAR, DEPENDENTE, MEDICA = "529.982.247-25", "111.444.777-35", "123.456.789-09"
TERCEIRO = cpf_sintetico("pseudonimizar-terceiro")
COM_LETRAS = cpf_sintetico("dbk-lince-272")  # "AEA" + este CPF é um CNPJ alfanumérico válido
LOGRADOURO, CEP, CELULAR, CONTA = "DAS ACACIAS FICTICIAS", "12345678", "987654321", "55667788"
DOC, TIPO = Campo(21, 14), Campo(145, 1)  # 26: NR_BENEF, IN_TIPO_CPF_CNPJ
_R16 = (
    (Campo(74, 15), "RUA"),
    (Campo(89, 40), LOGRADOURO),
    (Campo(175, 9), CEP),
    (Campo(486, 2), "11"),
    (Campo(488, 9), CELULAR),
    (Campo(510, 20), CONTA),
)
CONTROLES = (
    "R$ 1.200.000,00 CNPJ 11.222.333/0001-81 ADQUIRIDO EM 10/05/2015 MATRICULA 45.678 "
    "IPTU 2019-2020"
)


def _poe(linha: str, campo: Campo, texto: str) -> str:
    i = campo.inicio - 1
    return linha[:i] + texto.ljust(campo.tamanho)[: campo.tamanho] + linha[i + campo.tamanho :]


def _dbk(disc: str = "", extra: tuple[str, str] | None = None) -> bytes:
    """DBK sintético com endereço, CEP, celular e conta no 16, nome no 25 e uma médica PF.

    ``extra`` = (nome, documento bruto do NR_BENEF) de mais um pagamento, gravado como veio.
    """
    dec = completa()
    dec.pagamentos.append(
        ("10", "Dra Aurora Ficticia Lima", MEDICA, [Decimal("800.00"), Decimal("0.00")])
    )
    if extra:
        dec.pagamentos.append(("10", extra[0], MEDICA, [Decimal("100.00"), Decimal("0.00")]))
    if disc:
        grupo, codigo, _, pais, ant, atual = dec.bens[0]
        dec.bens[0] = (grupo, codigo, disc, pais, ant, atual)
    linhas = dec.dbk().decode("latin-1").split("\r\n")
    ultimo_26 = max(i for i, x in enumerate(linhas) if x[:2] == "26")
    for i, x in enumerate(linhas):
        if x[:2] == "16":
            for campo, valor in _R16:
                x = _poe(x, campo, valor)
        if x[:2] == "25":
            x = _poe(x, NOME_DEPENDENTE, "PEDRO FICTICIO SOUZA")
        if x[:2] == "26":
            if extra and i == ultimo_26:
                x = _poe(x, DOC, extra[1])
            bruto = DOC.fatia(x).strip()
            x = _poe(x, TIPO, "1" if len(bruto) == 11 else "2")
        linhas[i] = x
    return "\r\n".join(linhas).encode("latin-1")


def _com_tipo(dbk: bytes, tipo: str) -> bytes:
    linhas = dbk.decode("latin-1").split("\r\n")
    i = max(n for n, x in enumerate(linhas) if x[:2] == "26")
    linhas[i] = _poe(linhas[i], TIPO, tipo)
    return "\r\n".join(linhas).encode("latin-1")


def _gravado(pasta: Path, r: Pseudonimizada) -> bytes:
    destino = pasta / "D99.json"
    gravar_saida(r, destino)
    return destino.read_bytes()


def _original(texto: str) -> bytes:
    return json.dumps({"discriminacao": texto}, ensure_ascii=False).encode("utf-8")


def test_cpfs_viram_hmac_do_destino_e_nomes_viram_rotulo() -> None:
    s = pseudonimizar_dbk(_dbk(), DEV, "D99").declaracao
    assert s.status == "ok", s.divergencias
    assert s.cpf == pseudonimizar_cpf(TITULAR, DEV)
    assert (s.nome, s.nascimento) == ("TITULAR-D99", None)
    assert [(x.cpf, x.nascimento) for x in s.dependentes] == [
        (pseudonimizar_cpf(DEPENDENTE, DEV), "")
    ]
    pf = s.pagamentos[-1]
    assert (pf.documento, pf.beneficiario) == (pseudonimizar_cpf(MEDICA, DEV), "BENEFICIARIO-1")
    assert s.pagamentos[0].documento == "11.222.333/0001-81"  # CNPJ de PJ fica
    assert s.rendimentos_pj[0].cnpj == "11.222.333/0001-81"


def test_texto_livre_sai_sem_nada_detectavel_e_preserva_valores(tmp_path: Path) -> None:
    disc = (
        "Apartamento de Contribuinte Sintético e de Pedro Ficticio Souza; contato "
        "contribuinte@exemplo.invalid, (21) 3456-7890, CEP 01234-567; consulta com "
        f"Aurora Lima; {CONTROLES}"
    )
    r = pseudonimizar_dbk(_dbk(disc), DEV, "D99")
    texto = r.declaracao.bens[0].discriminacao
    for marca in ("TITULAR-D99", "DEPENDENTE-1", "BENEFICIARIO-1", "<EMAIL>", "<TELEFONE>"):
        assert marca in texto
    assert "<CEP>" in texto
    assert CONTROLES in texto  # valores, CNPJ, data de aquisição, matrícula e período ficam
    assert conferir(_original(disc), r.dicionario)
    assert conferir(_gravado(tmp_path, r), r.dicionario) == Counter()


FORMATOS_DE_CPF = [
    TERCEIRO,
    f"{TERCEIRO[:9]} - {TERCEIRO[9:]}",
    f"{TERCEIRO[:3]}.{TERCEIRO[3:6]}.{TERCEIRO[6:9]} - {TERCEIRO[9:]}",
    f"{TERCEIRO[:3]}.{TERCEIRO[3:6]}.{TERCEIRO[6:9]}/{TERCEIRO[9:]}",
    f"{TERCEIRO[:3]} {TERCEIRO[3:6]} {TERCEIRO[6:9]} {TERCEIRO[9:]}",
    f"{TERCEIRO[:3]}.{TERCEIRO[3:6]}.{TERCEIRO[6:9]}\u00b7{TERCEIRO[9:]}",  # ponto médio
]


@pytest.mark.parametrize("escrito", FORMATOS_DE_CPF, ids=range(len(FORMATOS_DE_CPF)))
def test_cpf_de_terceiro_vira_o_hmac_exato_em_qualquer_formato(
    escrito: str, tmp_path: Path
) -> None:
    disc = f"VALOR EMPRESTADO; CPF {escrito}; QUITADO"
    r = pseudonimizar_dbk(_dbk(disc), DEV, "D99")
    assert f"<cpf:{pseudonimizar_cpf(TERCEIRO, DEV)}>" in r.declaracao.bens[0].discriminacao
    assert conferir(_original(disc), r.dicionario)  # o detector acha no original
    assert conferir(_gravado(tmp_path, r), r.dicionario) == Counter()


CONTATOS = [  # os de fora do dicionário provam os padrões; os de dentro, o dicionário
    "(21) 3456 - 7890",
    "21 93456-7890",
    "(21) 934567890",
    "+55 21 93456-7890",
    "TELEFONE 2134567890",
    "(11) 98765-4321",
    f"CEL {CELULAR}",
    "CEP 98.765-432",
    "CEP 98765432",
    "98.765-432",
    f"CEP {CEP[:5]}-{CEP[5:]}",
    f"RUA {LOGRADOURO}, 100",
    "AG 1234 CC 56789-0",
    "AGENCIA 0001 CONTA CORRENTE 123456-7",
    f"CONTA {CONTA}",
    "NASCIDO EM 01/01/1970",
    "NASC 01.01.70",
    "01011970",
]


@pytest.mark.parametrize("escrito", CONTATOS, ids=range(len(CONTATOS)))
def test_contatos_e_campos_do_proprio_dbk_nao_passam(escrito: str, tmp_path: Path) -> None:
    disc = f"BEM FICTICIO; {escrito}; FIM"
    r = pseudonimizar_dbk(_dbk(disc), DEV, "D99")
    assert conferir(_original(disc), r.dicionario)  # o detector acha no original
    assert conferir(_gravado(tmp_path, r), r.dicionario) == Counter()


def test_nome_de_terceiro_colado_ao_cpf_sai(tmp_path: Path) -> None:
    disc = f"EMPRESTIMO DE JOAO FICTICIO PEREIRA, CPF {TERCEIRO}"
    r = pseudonimizar_dbk(_dbk(disc), DEV, "D99")
    token = f"<cpf:{pseudonimizar_cpf(TERCEIRO, DEV)}>"
    assert r.declaracao.bens[0].discriminacao == f"EMPRESTIMO DE <PESSOA>, CPF {token}"
    assert conferir(_gravado(tmp_path, r), r.dicionario) == Counter()


DV_ERRADO = TERCEIRO[:-1] + str((int(TERCEIRO[-1]) + 1) % 10)


@pytest.mark.parametrize(
    ("bruto", "tipo"),
    [(DV_ERRADO, "1"), ("000" + TERCEIRO, "1"), ("000" + TERCEIRO, "2"), (TERCEIRO, "2")],
    ids=["dv-errado", "zeros-tipo-1", "zeros-tipo-2", "tipo-contraditorio"],
)
def test_documento_invalido_ou_ambiguo_nao_deixa_o_nome_passar(
    bruto: str, tipo: str, tmp_path: Path
) -> None:
    disc = f"PAGAMENTO A ZELIA FICTICIA NUNES, DOC {bruto}"
    dbk = _com_tipo(_dbk(disc, extra=("Zelia Ficticia Nunes", bruto)), tipo)
    r = pseudonimizar_dbk(dbk, DEV, "D99")
    p = r.declaracao.pagamentos[-1]
    assert p.beneficiario == "BENEFICIARIO-2"
    assert p.documento in {"", pseudonimizar_cpf(TERCEIRO, DEV)}
    assert "ZELIA" not in r.declaracao.bens[0].discriminacao
    assert conferir(_gravado(tmp_path, r), r.dicionario) == Counter()


def test_cnpj_alfanumerico_fica_como_pj(tmp_path: Path) -> None:
    r = pseudonimizar_dbk(_dbk(extra=("Clinica Alfa Ficticia", "AEA" + COM_LETRAS)), DEV, "D99")
    p = r.declaracao.pagamentos[-1]
    c = "AEA" + COM_LETRAS
    assert p.documento == f"{c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}"
    assert p.beneficiario == "CLINICA ALFA FICTICIA"
    assert conferir(_gravado(tmp_path, r), r.dicionario) == Counter()


@pytest.mark.parametrize(
    "chave", [None, SecretStr(""), SecretStr("   "), "chave-em-texto"], ids=range(4)
)
def test_chave_ausente_vazia_ou_so_espacos_e_recusada_sem_ler_a_configuracao(
    chave: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    def proibido() -> None:
        raise AssertionError("consultou a configuração")

    monkeypatch.setattr(config, "get_settings", proibido)
    with pytest.raises(ChaveAusenteError):
        pseudonimizar_dbk(_dbk(), chave, "D99")  # type: ignore[arg-type]
    with pytest.raises(ChaveAusenteError):
        limpar_texto(f"CPF {TERCEIRO}", Dicionario("D99"), chave)  # type: ignore[arg-type]


def test_chave_do_destino_decide_o_pseudonimo() -> None:
    dev = pseudonimizar_dbk(_dbk(), DEV, "D99").declaracao
    prod = pseudonimizar_dbk(_dbk(), PROD, "D99").declaracao
    de_novo = pseudonimizar_dbk(_dbk(), DEV, "D99").declaracao
    assert dev.cpf != prod.cpf
    assert dev.cpf == de_novo.cpf


def test_dicionario_e_resultado_nao_aparecem_no_repr() -> None:
    r = pseudonimizar_dbk(_dbk(), DEV, "D99")
    for texto in (repr(r), repr(r.dicionario)):
        for original in ("52998224725", "CONTRIBUINTE SINTETICO", "PEDRO", "ACACIAS", CEP):
            assert original not in texto


def test_so_a_saida_pseudonimizada_e_gravada(tmp_path: Path) -> None:
    with pytest.raises(TypeError):
        gravar_saida(ler_dbk(_dbk()), tmp_path / "D99.json")  # type: ignore[arg-type]
    r = pseudonimizar_dbk(_dbk(), DEV, "D99")
    with pytest.raises(ResiduoError) as erro:  # embrulhar o original não engana a conferência
        gravar_saida(Pseudonimizada(ler_dbk(_dbk()), r.dicionario), tmp_path / "D99.json")
    assert erro.value.contagens["cpf"] >= 1
    for original in ("52998224725", "529.982", "CONTRIBUINTE"):
        assert original not in str(erro.value)
    assert list(tmp_path.iterdir()) == []


def test_conferencia_roda_sobre_os_bytes_lidos_do_disco(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = pseudonimizar_dbk(_dbk(), DEV, "D99")
    monkeypatch.setattr(Path, "read_bytes", lambda _: f'{{"x": "{TITULAR}"}}'.encode())
    with pytest.raises(ResiduoError):
        gravar_saida(r, tmp_path / "D99.json")
    monkeypatch.undo()
    assert list(tmp_path.iterdir()) == []  # o temporário foi apagado e nada foi para o lugar


def test_saida_gravada_nao_tem_os_originais(tmp_path: Path) -> None:
    r = pseudonimizar_dbk(_dbk(), DEV, "D99")
    gravado = _gravado(tmp_path, r).decode("utf-8")
    for original in (TITULAR, "52998224725", "CONTRIBUINTE SINTETICO", "PEDRO", "AURORA FIC"):
        assert original not in gravado
    assert json.loads(gravado)["cpf"] == pseudonimizar_cpf(TITULAR, DEV)


def test_destino_dentro_de_repositorio_ou_worktree_e_recusado(tmp_path: Path) -> None:
    r = pseudonimizar_dbk(_dbk(), DEV, "D99")
    repo, worktree = tmp_path / "repo", tmp_path / "wt"
    (repo / ".git").mkdir(parents=True)
    (worktree / "sub").mkdir(parents=True)
    (worktree / ".git").write_text("gitdir: ../repo/.git/worktrees/wt\n")  # .git é arquivo
    for destino in (repo / "D99.json", worktree / "sub" / "D99.json"):
        with pytest.raises(GravacaoError, match="repositório"):
            gravar_saida(r, destino)
        assert not destino.exists()
    with pytest.raises(GravacaoError, match="repositório"):
        gravar_saida(r, Path(__file__).parent / "nao_pode.json")


def test_destino_final_redirecionado_para_repositorio_e_recusado(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = pseudonimizar_dbk(_dbk(), DEV, "D99")
    repo, fora = tmp_path / "repo", tmp_path / "fora"
    (repo / ".git").mkdir(parents=True)
    fora.mkdir()
    alvo = repo / "alvo.json"
    alvo.write_text("{}")
    link = fora / "D99.json"
    try:
        link.symlink_to(alvo)
    except OSError:  # Windows sem permissão de link: simula o link no destino final
        link.write_text("{}")
        real = Path.is_symlink
        monkeypatch.setattr(Path, "is_symlink", lambda p: p.name == "D99.json" or real(p))
    with pytest.raises(GravacaoError, match="link"):
        gravar_saida(r, link)
    assert alvo.read_text() == "{}"


def test_pasta_inexistente_da_erro_neutro_sem_o_caminho(tmp_path: Path) -> None:
    r = pseudonimizar_dbk(_dbk(), DEV, "D99")
    with pytest.raises(GravacaoError) as erro:
        gravar_saida(r, tmp_path / "Zelia Ficticia" / "D99.json")
    assert "Zelia" not in str(erro.value)
    assert erro.value.__cause__ is None
    assert erro.value.__suppress_context__
