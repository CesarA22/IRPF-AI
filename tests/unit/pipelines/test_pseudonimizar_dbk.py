"""Pseudonimização local do DBK (#338). Só DBK SINTÉTICO, com nomes e CPFs inventados.

Todas as reproduções do Lince nas rodadas 1, 2 e 3 do PR #340 estão aqui como regressão.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import SecretStr

from irpf_ai.core import config
from irpf_ai.core.security import cnpj_valido, cpf_valido, pseudonimizar_cpf
from irpf_ai.db.varredura_cpf import contar
from irpf_ai.pipelines.declaracao.dbk import Campo, ler_dbk
from irpf_ai.pipelines.declaracao.parser import DeclaracaoExtraida
from irpf_ai.pipelines.declaracao.pseudonimizar import (
    NOME_DEPENDENTE,
    ROTULO_ALHEIO,
    ChaveAusenteError,
    Dicionario,
    GravacaoError,
    Pseudonimizada,
    ResiduoError,
    RevisaoNecessariaError,
    conferir,
    contar_livre,
    gravar_saida,
    limpar_texto,
    mascarar_livre,
    normalizar,
    pseudonimizar_dbk,
    serializar,
)
from irpf_ai.pipelines.declaracao.sintetica import completa
from irpf_ai.pipelines.sinteticos import cpf_sintetico

DEV, PROD = SecretStr("chave-sintetica-dev"), SecretStr("chave-sintetica-prod")
TITULAR, DEPENDENTE, MEDICA = "529.982.247-25", "111.444.777-35", "123.456.789-09"
TERCEIRO = cpf_sintetico("pseudonimizar-terceiro")
COM_LETRAS = cpf_sintetico("dbk-lince-272")  # "AEA" + este CPF é um CNPJ alfanumérico válido
CNPJ_LETRAS = "AEA" + COM_LETRAS
CPF_E_CNPJ = cpf_sintetico("lince340-42")  # "CPF" + este CPF também valida como CNPJ
CNPJ_LETRAS_PONTUADO = (
    f"{CNPJ_LETRAS[:2]}.{CNPJ_LETRAS[2:5]}.{CNPJ_LETRAS[5:8]}/{CNPJ_LETRAS[8:12]}-"
    f"{CNPJ_LETRAS[12:]}"
)
LOGRADOURO, CEP, CELULAR, CONTA = "DAS ACACIAS FICTICIAS", "12345678", "987654321", "55667788"
DOC, TIPO = Campo(21, 14), Campo(145, 1)  # 26: NR_BENEF, IN_TIPO_CPF_CNPJ
TIP_LOGRA, NM_LOGRA, NR_NUMERO = Campo(74, 15), Campo(89, 40), Campo(129, 6)  # 16
CONTA_16, DV_16, CONTA_27, DV_27 = Campo(510, 20), Campo(426, 2), Campo(1104, 20), Campo(1040, 2)
_R16 = (
    (TIP_LOGRA, "RUA"),
    (NM_LOGRA, LOGRADOURO),
    (Campo(175, 9), CEP),
    (Campo(486, 2), "11"),
    (Campo(488, 9), CELULAR),
    (CONTA_16, CONTA),
)
# Valor, CNPJ válido, data, período e área: a limpeza não os confunde com CPF, data de nascimento
# ou conta, e no texto livre gravado cada um vira <NUMERO> (#357: nenhum algarismo fica; os úteis
# estão nos campos estruturados). As palavras em volta ficam.
CONTROLES = (
    "R$ 1.200.000,00 CNPJ 11.222.333/0001-81 ADQUIRIDO EM 10/05/2015 IPTU DE 12/2019 AREA "
    "1.234,56 METROS"
)
CONTROLES_GRAVADOS = (
    "R$ <NUMERO> CNPJ <NUMERO> ADQUIRIDO EM <NUMERO> IPTU DE <NUMERO> AREA <NUMERO> METROS"
)

Ajustes = tuple[tuple[Campo, str], ...]


def _poe(linha: str, campo: Campo, texto: str) -> str:
    i = campo.inicio - 1
    return linha[:i] + texto.ljust(campo.tamanho)[: campo.tamanho] + linha[i + campo.tamanho :]


def _dbk(
    disc: str = "",
    extra: tuple[str, str] | None = None,
    r16: Ajustes = (),
    r27: Ajustes = (),
) -> bytes:
    """DBK sintético com endereço, CEP, celular e conta no 16, nome no 25 e uma médica PF.

    ``extra`` = (nome, documento bruto do NR_BENEF) de mais um pagamento, gravado como veio.
    ``r16`` e ``r27`` sobrescrevem campos do 16 e do primeiro 27.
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
    primeiro_27 = min(i for i, x in enumerate(linhas) if x[:2] == "27")
    for i, x in enumerate(linhas):
        if x[:2] == "16":
            for campo, valor in (*_R16, *r16):
                x = _poe(x, campo, valor)
        if x[:2] == "25":
            x = _poe(x, NOME_DEPENDENTE, "PEDRO FICTICIO SOUZA")
        if x[:2] == "26":
            if extra and i == ultimo_26:
                x = _poe(x, DOC, extra[1])
            bruto = DOC.fatia(x).strip()
            x = _poe(x, TIPO, "1" if len(bruto) == 11 else "2")
        if i == primeiro_27:
            for campo, valor in r27:
                x = _poe(x, campo, valor)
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


def _limpo_e_gravado(disc: str, pasta: Path, **kw: object) -> tuple[Pseudonimizada, str]:
    r = pseudonimizar_dbk(_dbk(disc, **kw), DEV, "D99")  # type: ignore[arg-type]
    gravado = _gravado(pasta, r)
    assert conferir(gravado, r.dicionario) == Counter()
    assert contar(gravado.decode("utf-8")).total == 0  # o mesmo detector, nos mesmos bytes
    return r, gravado.decode("utf-8")


def _recusado(disc: str, pasta: Path, **kw: object) -> Pseudonimizada:
    """Pendência de revisão: a gravação falha fechada e nada fica na pasta."""
    r = pseudonimizar_dbk(_dbk(disc, **kw), DEV, "D99")  # type: ignore[arg-type]
    with pytest.raises(RevisaoNecessariaError) as erro:
        gravar_saida(r, pasta / "D99.json")
    assert list(pasta.iterdir()) == []
    assert r.declaracao.status == "revisao"
    assert erro.value.pendencias == r.pendencias
    return r


def _digitos(texto: str) -> str:
    return re.sub(r"\D", "", texto)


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
    assert conferir(_original(disc), pseudonimizar_dbk(_dbk(), DEV, "D99").dicionario)
    r, _ = _limpo_e_gravado(disc, tmp_path)
    texto = r.declaracao.bens[0].discriminacao
    for marca in ("TITULAR-D99", "DEPENDENTE-1", "BENEFICIARIO-1", "<EMAIL>", "<TELEFONE>"):
        assert marca in texto
    assert "<CEP>" in texto
    assert CONTROLES_GRAVADOS in texto  # as palavras ficam; os algarismos saem


@pytest.mark.parametrize(
    "escrito", ["SOUZA, PEDRO", "PEDRO SOUZA", "PEDRO FICTICIO", "FICTICIO SOUZA"]
)
def test_variantes_do_nome_do_dicionario_saem(escrito: str, tmp_path: Path) -> None:
    _, gravado = _limpo_e_gravado(f"IMOVEL EM NOME DE {escrito}", tmp_path)
    assert escrito not in gravado


FORMATOS_DE_CPF = [
    TERCEIRO,
    f"{TERCEIRO[:9]} - {TERCEIRO[9:]}",
    f"{TERCEIRO[:3]}.{TERCEIRO[3:6]}.{TERCEIRO[6:9]} - {TERCEIRO[9:]}",
    f"{TERCEIRO[:3]}.{TERCEIRO[3:6]}.{TERCEIRO[6:9]}/{TERCEIRO[9:]}",
    f"{TERCEIRO[:3]} {TERCEIRO[3:6]} {TERCEIRO[6:9]} {TERCEIRO[9:]}",
    f"{TERCEIRO[:3]}.{TERCEIRO[3:6]}.{TERCEIRO[6:9]}\u00b7{TERCEIRO[9:]}",  # ponto médio
    f"000{TERCEIRO}",
]


@pytest.mark.parametrize("escrito", FORMATOS_DE_CPF, ids=range(len(FORMATOS_DE_CPF)))
def test_cpf_de_terceiro_some_em_qualquer_formato(escrito: str, tmp_path: Path) -> None:
    disc = f"VALOR EMPRESTADO; DOCUMENTO {escrito}; QUITADO"
    assert conferir(_original(disc), Dicionario("D99"))  # o detector acha no original
    r, gravado = _limpo_e_gravado(disc, tmp_path)
    texto = r.declaracao.bens[0].discriminacao
    assert "<CPF>" in texto or "<DOCUMENTO>" in texto  # o token não vai ao texto livre (#357)
    assert TERCEIRO not in _digitos(gravado)
    assert pseudonimizar_cpf(TERCEIRO, DEV) not in gravado


CONTATOS = [  # os de fora do dicionário provam os padrões; os de dentro, o dicionário
    "(21) 3456 - 7890",
    "21 93456-7890",
    "(21) 934567890",
    "+55 21 93456-7890",
    "TELEFONE 2134567890",
    "CELULAR (21) 9 3456 7890",
    "+55 (21) 9 3456 7890",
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
    "NASCIDO EM 1970-01-01",
    "NASCIDO EM 19700101",
    "NASCIDO EM 1 DE JANEIRO DE 1970",
    "NASCIDO EM 01/JAN/1970",
]


@pytest.mark.parametrize("escrito", CONTATOS, ids=range(len(CONTATOS)))
def test_contatos_e_campos_do_proprio_dbk_nao_passam(escrito: str, tmp_path: Path) -> None:
    disc = f"BEM FICTICIO; {escrito}; {CONTROLES}"
    assert conferir(_original(disc), pseudonimizar_dbk(_dbk(), DEV, "D99").dicionario)
    r, gravado = _limpo_e_gravado(disc, tmp_path)
    assert normalizar(escrito) not in gravado  # some do JSON, não só do contador
    assert CONTROLES_GRAVADOS in r.declaracao.bens[0].discriminacao


@pytest.mark.parametrize(
    "disc",
    [
        "CELULAR (21) 9 3456 7890",
        "+55 (21) 9 3456 7890",
        "CONTATO DO VENDEDOR: 21 9 3456 7890",
        "CONTATO DO VENDEDOR: 21 934567890",
    ],
    ids=range(4),
)
def test_celular_com_ddd_some_dos_digitos(disc: str, tmp_path: Path) -> None:
    r, _ = _limpo_e_gravado(f"{disc}; {CONTROLES}", tmp_path)
    texto = r.declaracao.bens[0].discriminacao
    assert "34567890" not in _digitos(texto)
    assert CONTROLES_GRAVADOS in texto  # inclusive o período


@pytest.mark.parametrize(
    ("r16", "r27"),
    [(((CONTA_16, "556677"), (DV_16, "9")), ()), ((), ((CONTA_27, "556677"), (DV_27, "9")))],
    ids=["conta-do-16", "conta-do-27"],
)
def test_conta_curta_do_proprio_dbk_some(r16: Ajustes, r27: Ajustes, tmp_path: Path) -> None:
    disc = f"BANCO FICTICIO AG/CONTA 1234/556677-9; SALDO 556677; {CONTROLES}"
    r, gravado = _limpo_e_gravado(disc, tmp_path, r16=r16, r27=r27)
    assert "556677" not in gravado
    assert CONTROLES_GRAVADOS in r.declaracao.bens[0].discriminacao


def test_valor_com_centavos_nao_e_conta_e_a_conta_solta_some(tmp_path: Path) -> None:
    disc = f"SALDO R$ 55.667.788,90; CONTA {CONTA}; NUMERO {CONTA} AVULSO"
    r, _ = _limpo_e_gravado(disc, tmp_path)
    texto = r.declaracao.bens[0].discriminacao
    assert texto == "SALDO R$ <NUMERO>; CONTA <CONTA>; NUMERO <CONTA> AVULSO"


def test_logradouro_curto_e_numero_do_proprio_dbk_somem(tmp_path: Path) -> None:
    r16 = ((TIP_LOGRA, "RUA"), (NM_LOGRA, "IPE"), (NR_NUMERO, "123"))
    disc = f"RESIDENCIA NA RUA IPE, 123; OUTRA NA R. IPE 123; {CONTROLES}"
    r, gravado = _limpo_e_gravado(disc, tmp_path, r16=r16)
    assert "IPE" not in gravado
    assert CONTROLES_GRAVADOS in r.declaracao.bens[0].discriminacao


def test_nome_de_terceiro_colado_ao_cpf_sai(tmp_path: Path) -> None:
    disc = f"EMPRESTIMO DE JOAO FICTICIO PEREIRA, CPF {TERCEIRO}"
    r, _ = _limpo_e_gravado(disc, tmp_path)
    assert r.declaracao.bens[0].discriminacao == "EMPRESTIMO DE TERCEIRO-1, CPF <CPF>"


@pytest.mark.parametrize(
    "disc",
    [
        f"EMPRESTIMO DE JOAO FICTICIO PEREIRA FILHO, CPF {TERCEIRO}",
        f"CPF {TERCEIRO} - JOAO FICTICIO PEREIRA",
        f"CPF {TERCEIRO}, NOME: JOAO FICTICIO PEREIRA JUNIOR; QUITADO",
        f"MUTUO COM JOAO FICTICIO PEREIRA (CPF {TERCEIRO})",
        f"EMPRESTIMO DE JOAO FICTICIO PEREIRA; CPF {TERCEIRO}",
        f"EMPRESTIMO DE JOAO FICTICIO DA SILVA PEREIRA FILHO, CPF {TERCEIRO}",
        f"CPF {TERCEIRO} - JOAO FICTICIO DA SILVA PEREIRA FILHO",
    ],
    ids=[
        "sufixo",
        "depois",
        "depois-com-rotulo",
        "parenteses",
        "ponto-e-virgula",
        "particula-antes",
        "particula-depois",
    ],
)
def test_nome_antes_ou_depois_do_cpf_some_dos_bytes(disc: str, tmp_path: Path) -> None:
    r, gravado = _limpo_e_gravado(disc, tmp_path)
    for parte in ("JOAO", "PEREIRA", "SILVA"):
        assert parte not in gravado
    for parte in ("FICTICIO", "FILHO"):
        assert parte not in r.declaracao.bens[0].discriminacao
    assert "<CPF>" in r.declaracao.bens[0].discriminacao
    assert pseudonimizar_cpf(TERCEIRO, DEV) not in gravado


DV_ERRADO = TERCEIRO[:-1] + str((int(TERCEIRO[-1]) + 1) % 10)


def test_fonte_pagadora_sem_documento_valido_falha_fechado(tmp_path: Path) -> None:
    linhas = _dbk(CONTROLES).decode("latin-1").split("\r\n")
    i = next(n for n, x in enumerate(linhas) if x[:2] == "21")
    linhas[i] = _poe(linhas[i], Campo(14, 14), ("000" + TERCEIRO).ljust(14))
    r = pseudonimizar_dbk("\r\n".join(linhas).encode("latin-1"), DEV, "D99")
    assert r.declaracao.rendimentos_pj[0].cnpj == ""
    assert "documento de fonte pagadora ambíguo ou inválido" in r.pendencias
    with pytest.raises(RevisaoNecessariaError):
        gravar_saida(r, tmp_path / "D99.json")
    assert list(tmp_path.iterdir()) == []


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
    assert (p.beneficiario, p.documento) == ("BENEFICIARIO-2", "")
    assert "documento de pagamento ambíguo ou inválido" in r.pendencias
    assert "ZELIA" not in r.declaracao.bens[0].discriminacao
    with pytest.raises(RevisaoNecessariaError):  # falha fechada: vai para revisão
        gravar_saida(r, tmp_path / "D99.json")
    assert list(tmp_path.iterdir()) == []


def test_cnpj_alfanumerico_no_pagamento_fica_como_pj(tmp_path: Path) -> None:
    r = pseudonimizar_dbk(_dbk(extra=("Clinica Alfa Ficticia", CNPJ_LETRAS)), DEV, "D99")
    p = r.declaracao.pagamentos[-1]
    assert (p.documento, p.beneficiario) == (CNPJ_LETRAS_PONTUADO, "CLINICA ALFA FICTICIA")
    assert conferir(_gravado(tmp_path, r), r.dicionario) == Counter()


def test_cnpj_alfanumerico_no_texto_fica_e_o_mesmo_cpf_separado_vira_hmac(
    tmp_path: Path,
) -> None:
    disc = f"CNPJ {CNPJ_LETRAS}; CNPJ {CNPJ_LETRAS_PONTUADO}; SOCIO CPF {COM_LETRAS}"
    r, _ = _limpo_e_gravado(disc, tmp_path, extra=("Clinica Alfa Ficticia", CNPJ_LETRAS))
    texto = r.declaracao.bens[0].discriminacao
    assert r.declaracao.status == "ok", r.declaracao.divergencias
    assert texto.startswith("CNPJ <NUMERO>; CNPJ <NUMERO>; SOCIO CPF <CPF>")  # sai inteiro
    assert "<PESSOA>" not in texto.split(";")[0]


@pytest.mark.parametrize(
    "disc",
    [
        f"CPF {CNPJ_LETRAS}; {CONTROLES}",
        f"CPF/MF {CNPJ_LETRAS}; {CONTROLES}",
        f"EMPRESTIMO DE JOAO FICTICIO PEREIRA, CPF{CPF_E_CNPJ}; {CONTROLES}",
        f"EMPRESTIMO DE JOAO FICTICIO PEREIRA, CPF{CPF_E_CNPJ[:9]}-{CPF_E_CNPJ[9:]}",
        f"SOCIO AEA{COM_LETRAS[:9]}-{COM_LETRAS[9:]}; {CONTROLES}",
        "SOCIO CPF/MF 11.222.333/0001-81",
    ],
    ids=["cpf", "cpf-mf", "cpf-colado", "cpf-colado-com-hifen", "letras-com-hifen", "cpf-mf-cnpj"],
)
def test_documento_ambiguo_cpf_cnpj_falha_fechado(disc: str, tmp_path: Path) -> None:
    assert cnpj_valido("CPF" + CPF_E_CNPJ)  # a premissa do caso do Lince
    r = _recusado(disc, tmp_path)
    assert "documento ambíguo (CPF ou CNPJ) no texto livre" in r.pendencias
    texto = r.declaracao.bens[0].discriminacao
    assert "<DOCUMENTO>" in texto
    for original in ("JOAO", "PEREIRA", COM_LETRAS, CPF_E_CNPJ):
        assert original not in texto


def test_controles_do_ambiguo_cpf_separado_e_cnpj_rotulado_gravam(tmp_path: Path) -> None:
    disc = f"SOCIO CPF {CPF_E_CNPJ}; CNPJ {CNPJ_LETRAS}; CNPJ/MF 11222333000181"
    r, _ = _limpo_e_gravado(disc, tmp_path)
    texto = r.declaracao.bens[0].discriminacao
    assert texto == "SOCIO CPF <CPF>; CNPJ <NUMERO>; CNPJ/MF <NUMERO>"
    assert r.pendencias == ()


@pytest.mark.parametrize(
    "texto",
    [
        f"CPF{CPF_E_CNPJ}",
        f"CNPJ {CNPJ_LETRAS}",
        f"CNPJ {CNPJ_LETRAS_PONTUADO}",
        f"CPF/MF {CNPJ_LETRAS}",
        f"CPF {TERCEIRO[:9]} - {TERCEIRO[9:]}",
        "SALDO R$ 529.982.247,25",
    ],
    ids=range(6),
)
def test_conferir_e_contar_nunca_divergem(texto: str) -> None:
    dados = _original(texto)
    assert conferir(dados, Dicionario("D99"))["cpf"] == contar(dados.decode("utf-8")).total


def _com_dv(base: str) -> str:
    """CNPJ (numérico ou alfanumérico) de 12 posições com os dois DVs."""
    for pesos in ((5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2), (6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)):
        r = sum((ord(c) - 48) * p for c, p in zip(base, pesos, strict=True)) % 11
        base += "0" if r < 2 else str(11 - r)
    assert cnpj_valido(base)
    return base


def _pontuado(c: str) -> str:
    return f"{c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}"


@pytest.mark.parametrize(
    "texto",
    [
        _pontuado(_com_dv("112223330001")),
        *(
            _pontuado(_com_dv("112223330001"[:i] + "A" + "112223330001"[i + 1 :]))
            for i in range(12)
        ),
        _com_dv("112223330001"),
        "R$ 529.982.247,25",
        "529.982.247,25",
    ],
)
def test_contrato_do_reconhecedor_cnpj_isolado_e_centavos_nao_sao_cpf(texto: str) -> None:
    """A gramática do #254/#288 (ADR 0013): se mudar, a saída do DBK muda junto."""
    assert contar(texto).total == 0


TERCEIRO_2 = cpf_sintetico("lince340-cnpj-restaurado")
CNPJ_COLADO = _pontuado(_com_dv(TERCEIRO_2[9:] + "1234560001"))  # começa com o DV do CPF
NOVE = TERCEIRO_2[:9]


@pytest.mark.parametrize(
    "disc",
    [
        f"REF {NOVE[:3]}.{NOVE[3:6]}.{NOVE[6:]} {CNPJ_COLADO}",
        f"PROTOCOLO {NOVE} {CNPJ_COLADO}",
        f"{NOVE[:3]} {NOVE[3:6]} {NOVE[6:]} - {CNPJ_COLADO}",
    ],
    ids=range(3),
)
def test_cnpj_restaurado_que_fecha_cpf_com_o_vizinho_vai_para_revisao(
    disc: str, tmp_path: Path
) -> None:
    r = _recusado(disc, tmp_path)
    assert "documento ambíguo (CPF ou CNPJ) no texto livre" in r.pendencias


def test_texto_que_chama_de_cpf_um_cnpj_valido_vai_para_revisao(tmp_path: Path) -> None:
    colado = _com_dv("CPF123456789")  # CNPJ válido; os 11 do fim não são CPF válido
    assert not cpf_valido(colado[3:])
    _recusado(f"SOCIO {colado}", tmp_path)


def test_controle_no_meio_vira_separador_para_o_cpf_e_o_dicionario(tmp_path: Path) -> None:
    t = TERCEIRO
    disc = f"DOC {t[:3]}\x01{t[3:6]}.{t[6:9]}-{t[9:]}; DE CONTRIBUINTE\x01SINTETICO; {CONTROLES}"
    r, _ = _limpo_e_gravado(disc, tmp_path)
    texto = r.declaracao.bens[0].discriminacao
    assert texto.startswith("DOC <CPF>; DE TITULAR-D99;")


def test_decimal_no_json_nao_tem_cara_de_cpf(tmp_path: Path) -> None:
    r = pseudonimizar_dbk(_dbk(CONTROLES), DEV, "D99")
    r.declaracao.bens[0].saldo_atual = Decimal("529982247.25")
    gravado = _gravado(tmp_path, r).decode("utf-8")
    assert contar(gravado).total == 0
    assert Decimal(json.loads(gravado)["bens"][0]["saldo_atual"]) == Decimal("529982247.25")


def test_caractere_de_controle_nao_vira_algarismo_no_json(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    r, _ = _limpo_e_gravado(f"LOTE \x0112.345-98; {CONTROLES}", tmp_path / "a")
    r.declaracao.divergencias.append("\x0112.345-98")  # campo que não passa pela limpeza
    gravado = _gravado(tmp_path, r).decode("utf-8")
    assert contar(gravado).total == 0
    assert "\\u0001" not in gravado


HOSTIS = [
    f"CPF {CNPJ_LETRAS}",
    f"CPF/MF {CNPJ_LETRAS}",
    f"EMPRESTIMO DE JOAO FICTICIO PEREIRA, CPF{CPF_E_CNPJ}",
    f"EMPRESTIMO DE JOAO FICTICIO PEREIRA; CPF {TERCEIRO}",
    f"EMPRESTIMO DE JOAO FICTICIO DA SILVA PEREIRA FILHO, CPF {TERCEIRO}",
    f"CPF {TERCEIRO} - JOAO FICTICIO DA SILVA PEREIRA FILHO",
    "CONTATO DO VENDEDOR: 21 9 3456 7890",
    "CONTATO DO VENDEDOR: 21 934567890",
    "SALDO R$ 55.667.788,90",
    "SALDO R$ 529.982.247,25",
    f"REF {NOVE[:3]}.{NOVE[3:6]}.{NOVE[6:]} {CNPJ_COLADO}",
    f"PROTOCOLO {NOVE} {CNPJ_COLADO}",
    "LOTE \x0112.345-98",
    f"BENEFICIARIO-1 {TERCEIRO[2:5]}.{TERCEIRO[5:8]}-{TERCEIRO[8:]}",
    f"{TERCEIRO[:3]}.{TERCEIRO[3:6]}.{TERCEIRO[6:9]}-{TERCEIRO[9:]} {CNPJ_LETRAS_PONTUADO}",
]


@pytest.mark.parametrize("disc", HOSTIS, ids=range(len(HOSTIS)))
def test_campo_hostil_grava_sem_cpf_ou_falha_fechado_para_revisao(
    disc: str, tmp_path: Path
) -> None:
    """Nunca ``ResiduoError`` com CPF vindo da saída da limpeza: ou grava limpo, ou revisão."""
    r = pseudonimizar_dbk(_dbk(f"{disc}; {CONTROLES}"), DEV, "D99")
    try:
        gravado = _gravado(tmp_path, r)
    except RevisaoNecessariaError:
        assert r.pendencias
        assert list(tmp_path.iterdir()) == []
        return
    assert contar(gravado.decode("utf-8")).total == 0
    assert conferir(gravado, r.dicionario) == Counter()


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


# ------------------------------------------- rodada 1 do #346: contas e outros dossiês da carga


@pytest.mark.parametrize(
    ("texto", "fica"),
    [
        ("AGENCIA E CONTA 1234 56789-0 NO BANCO AURORA", "AGENCIA E CONTA <CONTA> NO BANCO"),
        ("C/P 12345-6 BANCO AURORA", "C/P <CONTA> BANCO"),
        ("CONTA-CORRENTE 98765-4 BANCO AURORA", "CONTA-CORRENTE <CONTA> BANCO"),
        ("CADERNETA DE POUPANCA 13579-2", "POUPANCA <CONTA>"),
        ("AG/CC 1234/56789-0 BANCO AURORA", "AG/CC <CONTA> BANCO"),
        ("AG 0001 CC 24680-1", "AG <CONTA> CC <CONTA>"),
    ],
)
def test_agencia_e_conta_no_texto_livre_sao_detectadas_e_limpas(texto: str, fica: str) -> None:
    dic = Dicionario("D99")
    assert conferir(_original(texto), dic)["conta"] >= 1
    limpo = limpar_texto(texto, dic, DEV)
    assert fica in limpo
    assert conferir(_original(limpo), dic) == Counter()


def test_valor_depois_da_conta_nao_vira_conta() -> None:
    limpo = limpar_texto("CONTA 12345 SALDO R$ 1.000,00", Dicionario("D99"), DEV)
    assert limpo.startswith("CONTA <CONTA>")
    assert "1.000,00" in limpo


def test_identificador_de_outro_dossie_da_carga_e_limpo_no_texto_livre() -> None:
    """Rodada 1 do #346: a conta de outro titular citada na discriminação, sem palavra-chave."""
    outro = pseudonimizar_dbk(_dbk(r16=((CONTA_16, "87654321"),)), DEV, "CT-102").dicionario
    disc = "REFERENCIA: 87654321, AVULSO"
    sozinho = pseudonimizar_dbk(_dbk(disc, r16=((CONTA_16, ""),)), DEV, "CT-101")
    # Sem o dicionário do outro, a sequência solta já sai como <NUMERO> (#357); com ele, a conta
    # sai como <CONTA>: o dicionário alheio continua sendo usado.
    assert sozinho.declaracao.bens[0].discriminacao == "REFERENCIA: <NUMERO>, AVULSO"
    junto = pseudonimizar_dbk(_dbk(disc, r16=((CONTA_16, ""),)), DEV, "CT-101", [outro])
    assert junto.declaracao.bens[0].discriminacao.startswith("REFERENCIA: <CONTA>")
    assert "87654321" in junto.dicionario.contas
    assert conferir(serializar(junto), junto.dicionario) == Counter()


@pytest.mark.parametrize("ordem", [(0, 1), (1, 0)])
def test_nome_de_outro_dossie_vira_rotulo_neutro_em_qualquer_ordem(ordem: tuple[int, int]) -> None:
    """Rodada 2 do #346: a mesma pessoa, titular num dossiê e beneficiária noutro, não pode
    ganhar o rótulo de quem chegou primeiro; o homônimo não é atribuído a ninguém."""
    titular = Dicionario("CT-102")
    titular.nome("Fulana Ficticia de Teste", "TITULAR-CT-102")
    titular.nome("Beltrano Ficticio", "DEPENDENTE-1")
    beneficiaria = Dicionario("CT-103")
    beneficiaria.nome("Fulana Ficticia de Teste", "BENEFICIARIO-1")
    dic = Dicionario("CT-101")
    dic.nome("Beltrano Ficticio", "BENEFICIARIO-1")
    for i in ordem:
        dic.incorporar((titular, beneficiaria)[i])
    texto = limpar_texto(
        "IMOVEL EM COMUM COM FULANA FICTICIA DE TESTE E BELTRANO FICTICIO", dic, DEV
    )
    assert texto == f"IMOVEL EM COMUM COM {ROTULO_ALHEIO} E BENEFICIARIO-1"  # o próprio prevalece


@pytest.mark.parametrize(
    "texto",
    ["AGENCIA E CONTA 1234 / 56789-0 X", "AG/CONTA 1234 / 56789-0 X",
     "AGENCIA E CONTA 1234, 56789-0 X", "AGENCIA E CONTA 1234; 56789-0 X", "AG 1234 - 56789-0 X",
     "AGENCIA E CONTA 1234,56789-0 X", "AG/CONTA 1234,56789-0 X", "AGENCIA E CONTA 1234,56789 X",
     "AGENCIA E CONTA 1234 ,56789-0 X", "AGENCIA E CONTA 1234;56789-0 X", "AG 1234 -56789-0 X"],
)  # fmt: skip
def test_par_agencia_e_conta_com_delimitador_e_espacos_sai_inteiro(texto: str) -> None:
    """Rodada 2 do #346: o par com barra, vírgula ou hífen entre espaços deixava a conta."""
    dic = Dicionario("D99")
    limpo = limpar_texto(texto, dic, DEV)
    assert limpo.endswith("<CONTA> X")
    assert "56789" not in limpo
    assert conferir(json.dumps(limpo).encode(), dic) == Counter()


def test_algarismos_logo_depois_do_marcador_contam_como_resto() -> None:
    dic = Dicionario("D99")
    assert conferir(b'"CONTA <CONTA> | 67890"', dic)["resto_de_conta"] == 1
    assert conferir(b'"CONTA <CONTA>, 1.000,00"', dic) == Counter()  # valor em reais
    for valor in ("POUPANCA 1.234,56", "POUPANCA 1234,56", "CONTA <CONTA>,1.000,00"):
        assert limpar_texto(valor, dic, DEV) == valor  # centavos: dois algarismos, sem DV


# ------------------------------------------------- #357: nenhum algarismo no texto livre

# Os rótulos que a execução gerou: os únicos com algarismo que ficam, por pertinência exata.
GERADOS = frozenset(
    {"TITULAR-CT-101", "DEPENDENTE-1", "BENEFICIARIO-12", "FONTE-3", "TERCEIRO-2", ROTULO_ALHEIO}
)
FICAM = [  # com os GERADOS, o texto fica inteiro
    "TITULAR-CT-101 E DEPENDENTE-1", "BENEFICIARIO-12, FONTE-3 E TERCEIRO-2.", "(TERCEIRO-2)",
    ROTULO_ALHEIO, "SEM ALGARISMO", "<CONTA> <NUMERO> <ENDERECO> <PESSOA> <CPF> <DOCUMENTO>",
]  # fmt: skip
SAEM = [  # (texto já limpo, rótulo, saída): todo algarismo fora dos GERADOS sai
    # valor, data e CNPJ também saem: os úteis estão nos campos estruturados
    ("R$ 1.234,56", "<NUMERO>", "R$ <NUMERO>"),
    ("VALOR 1.234.567,89 E 0,50", "<NUMERO>", "VALOR <NUMERO> E <NUMERO>"),
    ("PARTICIPACAO 33,33%", "<NUMERO>", "PARTICIPACAO <NUMERO>%"),
    ("ADQUIRIDO EM 31/12/2025", "<NUMERO>", "ADQUIRIDO EM <NUMERO>"),
    ("COMPETENCIA 12/2025", "<NUMERO>", "COMPETENCIA <NUMERO>"),
    ("CNPJ 11.222.333/0001-81", "<NUMERO>", "CNPJ <NUMERO>"),
    (f"CNPJ {CNPJ_LETRAS_PONTUADO}", "<NUMERO>", "CNPJ <NUMERO>"),  # com as letras
    (f"SOCIO <cpf:{'a1' * 32}>", "<NUMERO>", "SOCIO <CPF>"),  # o token não vai ao texto livre
    ("7" * 64, "<NUMERO>", "<NUMERO>"),
    # rótulo que esta execução não gerou, ou em forma vizinha de um gerado
    ("RUA DA FONTE-123", "<NUMERO>", "RUA DA FONTE-<NUMERO>"),
    ("DEPENDENTE-2", "<NUMERO>", "DEPENDENTE-<NUMERO>"),
    ("FONTE-31", "<NUMERO>", "FONTE-<NUMERO>"),
    ("FONTE-3.5", "<NUMERO>", "FONTE-<NUMERO>"),
    ("FONTE-3A", "<NUMERO>", "FONTE-<NUMERO>A"),
    ("X-FONTE-3", "<NUMERO>", "X-FONTE-<NUMERO>"),
    ("TITULAR-CT-1011", "<NUMERO>", "TITULAR-CT-<NUMERO>"),
    ("TITULAR-D99", "<NUMERO>", "TITULAR-D<NUMERO>"),
    ("<cpf:12345>", "<NUMERO>", "<cpf:<NUMERO>>"),
    # revisão 4 do #359: token e hash em qualquer caixa saem inteiros
    (f"SOCIO <CPF:{'A1' * 32}>", "<NUMERO>", "SOCIO <CPF>"),
    (f"SOCIO <CPF:{'A' * 64}>", "<NUMERO>", "SOCIO <CPF>"),
    ("X " + "A" * 64, "<NUMERO>", "X <NUMERO>"),
    ("X " + "a1" * 40, "<NUMERO>", "X <NUMERO>"),
    # revisão 3 do #359: conta que a limpeza pontua como CNPJ, três trechos, datas impossíveis
    ("CONTA PREMIER 76.543.210/9876-00", "<CONTA>", "CONTA PREMIER <CONTA>"),
    ("APTOS 11,12 E 13,14 E 15", "<NUMERO>", "APTOS <NUMERO> E <NUMERO> E <NUMERO>"),
    ("APTOS 10 E 11,12 E 13,14", "<NUMERO>", "APTOS <NUMERO> E <NUMERO> E <NUMERO>"),
    ("EM 31/02/2025", "<NUMERO>", "EM <NUMERO>"),
    ("EM 29/02/2025", "<NUMERO>", "EM <NUMERO>"),
    ("EM 12/0000", "<NUMERO>", "EM <NUMERO>"),
    ("EM 29/02/2024", "<NUMERO>", "EM <NUMERO>"),
    # conta, documento e identificador, em qualquer posição e de qualquer tamanho
    ("CONTA CORRENTE PREMIER 123456789 BANCO FICTICIO", "<CONTA>",
     "CONTA CORRENTE PREMIER <CONTA> BANCO FICTICIO"),
    ("CONTA PLUS PREMIER 0012-345678901", "<CONTA>", "CONTA PLUS PREMIER <CONTA>"),
    ("PAR 1234,56789-0", "<CONTA>", "PAR <CONTA>"),
    ("VEICULO RENAVAM 12345678901", "<NUMERO>", "VEICULO RENAVAM <NUMERO>"),
    ("CHASSI 9BWZZZ377VT004251", "<NUMERO>", "CHASSI <NUMERO>BWZZZ<NUMERO>VT<NUMERO>"),
    ("MATRICULA 12.345 DO 2O CRI", "<NUMERO>", "MATRICULA <NUMERO> DO <NUMERO>O CRI"),
    ("INSCRICAO IPTU 123.456.789-0", "<NUMERO>", "INSCRICAO IPTU <NUMERO>"),
    ("APOLICE 0012345678 VGBL", "<NUMERO>", "APOLICE <NUMERO> VGBL"),
    ("CONTRATO 2024/123456", "<NUMERO>", "CONTRATO <NUMERO>"),
    ("NF 12345 DE 2025", "<NUMERO>", "NF <NUMERO> DE <NUMERO>"),
    ("PROCESSO 0001234-56.2020.8.26.0100", "<NUMERO>", "PROCESSO <NUMERO>"),
    ("AGENCIA 1234", "<CONTA>", "AGENCIA <CONTA>"),
    ("100 ACOES PETR4", "<NUMERO>", "<NUMERO> ACOES PETR<NUMERO>"),
    ("SAFRA 2024/2025", "<NUMERO>", "SAFRA <NUMERO>"),
    ("EM 31.12.2025", "<NUMERO>", "EM <NUMERO>"),
    ("US$ 1,234.56", "<NUMERO>", "US$ <NUMERO>"),
    ("10.000 QUOTAS", "<CONTA>", "<CONTA> QUOTAS"),
    ("LOTE 12,50 M2", "<NUMERO>", "LOTE <NUMERO> M<NUMERO>"),
    ("CNPJ 11.222.333/0001-80", "<NUMERO>", "CNPJ <NUMERO>"),  # DV inválido
    # revisões 1 e 2 do #359: logradouro e unidade não são caso especial; o nome fica
    ("CONTA PREMIER <123456789>", "<CONTA>", "CONTA PREMIER <<CONTA>>"),
    ("CONTA PREMIER 12345,67-89", "<CONTA>", "CONTA PREMIER <CONTA>"),
    ("RUA PROJETADA 2, 177", "<NUMERO>", "RUA PROJETADA <NUMERO>, <NUMERO>"),
    ("RUA PROJETADA 2 NO 177", "<NUMERO>", "RUA PROJETADA <NUMERO> NO <NUMERO>"),
    ("RUA TESTE-FICTICIO, 177", "<NUMERO>", "RUA TESTE-FICTICIO, <NUMERO>"),
    ("RUA FICTICIA, NR. 177", "<NUMERO>", "RUA FICTICIA, NR. <NUMERO>"),
    ("RUA FICTICIA, 177 ADQUIRIDA EM 31/12/2025", "<NUMERO>",
     "RUA FICTICIA, <NUMERO> ADQUIRIDA EM <NUMERO>"),
    ("EDIFICIO TESTE APTO NR. 42", "<NUMERO>", "EDIFICIO TESTE APTO NR. <NUMERO>"),
    ("EDIFICIO TESTE APTO-121", "<NUMERO>", "EDIFICIO TESTE APTO-<NUMERO>"),
    ("EDIFICIO TESTE APTOS 11,12 E 13", "<NUMERO>", "EDIFICIO TESTE APTOS <NUMERO> E <NUMERO>"),
    ("LOTE 12 (123A), QUADRA 5", "<NUMERO>", "LOTE <NUMERO> (<NUMERO>A), QUADRA <NUMERO>"),
]  # fmt: skip
CAMPOS_LIVRES = ["discriminacao", "beneficiario", "fonte", "relacao", "identificador",
                 "contraparte_nome"]  # fmt: skip


@pytest.mark.parametrize("texto", FICAM)
def test_rotulos_gerados_ficam_inteiros(texto: str) -> None:
    assert mascarar_livre(texto, "<CONTA>", GERADOS) == texto
    assert contar_livre(texto, GERADOS) == Counter()


def test_rotulo_so_fica_por_pertinencia_ao_conjunto_gerado() -> None:
    """O mesmo texto sem o conjunto: o formato do rótulo não basta."""
    texto = "TITULAR-CT-101 E FONTE-3"
    assert mascarar_livre(texto) == "TITULAR-CT-<NUMERO> E FONTE-<NUMERO>"
    assert contar_livre(texto)["algarismo_no_texto_livre"] == 2
    assert contar_livre(texto, frozenset({"FONTE-3"}))["algarismo_no_texto_livre"] == 1


@pytest.mark.parametrize(("texto", "rotulo", "saida"), SAEM)
def test_todo_algarismo_fora_dos_rotulos_gerados_sai(texto: str, rotulo: str, saida: str) -> None:
    assert mascarar_livre(texto, rotulo, GERADOS) == saida
    assert not any(c.isdigit() for c in saida)
    assert sum(contar_livre(texto, GERADOS).values()) >= 1
    assert contar_livre(saida, GERADOS) == Counter()


@pytest.mark.parametrize(("texto", "rotulo", "saida"), SAEM)
def test_saida_da_mascara_nao_deixa_residuo(texto: str, rotulo: str, saida: str) -> None:
    bruto = json.dumps({"discriminacao": mascarar_livre(texto, rotulo, GERADOS)}).encode()
    assert conferir(bruto, Dicionario("CT-101")) == Counter()


@pytest.mark.parametrize("campo", CAMPOS_LIVRES)
def test_conferencia_usa_a_mesma_regra_em_qualquer_campo_livre(campo: str) -> None:
    """Na saída do #340 e no plano, em qualquer nível do JSON; depois da máscara, zero."""

    def fora(t: str) -> int:
        bruto = json.dumps({"comandos": [{"params": {"linhas": [{"props": {campo: t}}]}}]})
        return sum(conferir(bruto.encode(), Dicionario("CT-101"), GERADOS).values())

    for texto, _, saida in SAEM:
        assert fora(texto) >= 1, texto
        assert fora(saida) == 0, saida
    for texto in FICAM:
        assert fora(texto) == 0, texto


def test_conferencia_usa_os_rotulos_do_proprio_dicionario() -> None:
    dic = Dicionario("CT-101")
    dic.nome("Fulana Ficticia", "FONTE-3")
    bruto = json.dumps({"fonte": "FONTE-3 E FONTE-4"}).encode()
    assert conferir(bruto, dic) == Counter(algarismo_no_texto_livre=1)


def test_conferencia_so_olha_o_texto_livre() -> None:
    """Valor em texto ("529982247.250"), data e chave não são texto livre; o relatório também não."""
    outros = {"saldo_atual": "529982247.250", "data": "2025-12-31", "id": "CT-101/x/12345678"}
    assert conferir(json.dumps(outros).encode(), Dicionario("CT-101")) == Counter()
    assert conferir(b"| CT-101 | 12345678 (2026-12-30 10:00 UTC) |", Dicionario("x")) == Counter()


def test_dbk_com_numero_no_texto_sai_rotulado_e_a_conferencia_da_zero() -> None:
    """Bens e nome de PJ com número, e o campo de conta estruturado vazio."""
    d = completa()
    d.bens += [
        ("06", "01", "Conta corrente Premier 123456789 no Banco Ficticio", "105 - BRASIL",
         Decimal("10.00"), Decimal("20.00")),
        ("02", "01", "Veiculo RENAVAM 12345678901", "105 - BRASIL", Decimal("1.00"),
         Decimal("1.00")),
    ]  # fmt: skip
    d.pagamentos.append(("10", "Clinica Ficticia 7654321", "11.222.333/0001-81",
                         [Decimal("100.00"), Decimal("0.00")]))  # fmt: skip
    r = pseudonimizar_dbk(d.dbk(), DEV, "CT-101")
    discs = [b.discriminacao for b in r.declaracao.bens]
    assert "CONTA CORRENTE PREMIER <CONTA> NO BANCO FICTICIO" in discs
    assert "VEICULO RENAVAM <NUMERO>" in discs
    # Logradouro e unidade não são caso especial: o nome fica, o número sai.
    assert "RUA SINTETICA, <NUMERO>, APTO <NUMERO>" in discs[0]
    assert "MATRICULA <NUMERO>" in discs[0]
    assert "CLINICA FICTICIA <NUMERO>" in [p.beneficiario for p in r.declaracao.pagamentos]
    conteudo = serializar(r)
    for numero in (b"123456789", b"12345678901", b"7654321", b'12345"'):
        assert numero not in conteudo
    assert conferir(conteudo, r.dicionario) == Counter()
    # Reinjetar o número nos bytes publicados é recusado.
    sujo = conteudo.replace(b"PREMIER <CONTA>", b"PREMIER 123456789")
    assert conferir(sujo, r.dicionario)["algarismo_no_texto_livre"] == 1
    for disc in discs:
        assert contar_livre(disc, r.dicionario.gerados()) == Counter()


GRAFIAS_DO_TERCEIRO = [
    TERCEIRO,
    f"{TERCEIRO[:3]}.{TERCEIRO[3:6]}.{TERCEIRO[6:9]}-{TERCEIRO[9:]}",
    f"{TERCEIRO[:3]} {TERCEIRO[3:6]} {TERCEIRO[6:9]} {TERCEIRO[9:]}",
]


@pytest.mark.parametrize("grafia", GRAFIAS_DO_TERCEIRO, ids=["cru", "pontuado", "espacado"])
@pytest.mark.parametrize("prefixo", ["BENEFICIARIO", "FONTE", "TERCEIRO", "DEPENDENTE"])
def test_rotulo_do_original_nao_apaga_o_cpf_antes_dos_nomes(
    prefixo: str, grafia: str, tmp_path: Path
) -> None:
    """Revisão 4 do #359: primeiro os nomes e os CPFs, depois os algarismos do rótulo."""
    r, gravado = _limpo_e_gravado(f"{prefixo}-{grafia} - JOAO FICTICIO PEREIRA", tmp_path)
    assert r.declaracao.bens[0].discriminacao == f"{prefixo}-<CPF> - TERCEIRO-1"
    for parte in ("JOAO", "PEREIRA"):
        assert parte not in gravado
    assert pseudonimizar_cpf(TERCEIRO, DEV) not in gravado


@pytest.mark.parametrize(
    "token",
    ["<cpf:" + "a" * 64 + ">", f"<cpf:{pseudonimizar_cpf(TERCEIRO, DEV)}>",
     f"<CPF:{pseudonimizar_cpf(TERCEIRO, DEV).upper()}>"],
    ids=["minusculo", "hmac", "maiusculo"],
)  # fmt: skip
def test_token_do_original_em_qualquer_caixa_sai_inteiro(token: str, tmp_path: Path) -> None:
    r, gravado = _limpo_e_gravado(f"QUOTAS DO SOCIO {token}", tmp_path)
    assert r.declaracao.bens[0].discriminacao == "QUOTAS DO SOCIO <CPF>"
    hexa = token[5:-1].lower()
    assert hexa[:16] not in gravado.lower()
    assert hexa[-16:] not in gravado.lower()


def test_conferencia_acha_o_hash_em_qualquer_caixa_no_texto_livre() -> None:
    for texto in ("SOCIO <CPF:" + "A" * 64 + ">", "A" * 64, "a1" * 32, "A1" * 40):
        bruto = json.dumps({"discriminacao": texto}).encode()
        assert conferir(bruto, Dicionario("D99"))["hash_no_texto_livre"] == 1, texto


def _estruturado(d: DeclaracaoExtraida) -> tuple[object, ...]:
    """Os campos estruturados que a carga usa: valores, códigos, CNPJs e datas do exercício."""
    return (
        [(b.grupo, b.codigo, b.saldo_anterior, b.saldo_atual, b.pais_codigo) for b in d.bens],
        [(x.codigo, x.saldo_anterior, x.saldo_atual, x.pago_no_ano) for x in d.dividas],
        [(x.cnpj, x.rendimentos, x.previdencia, x.imposto_retido, x.decimo_terceiro,
          x.irrf_decimo_terceiro) for x in d.rendimentos_pj],
        [(p.codigo, p.valor_pago, p.parcela_nao_dedutivel) for p in d.pagamentos],
        [p.documento for p in d.pagamentos if cnpj_valido(p.documento)],
        d.totais, d.exercicio, d.ano_calendario,
    )  # fmt: skip


def test_rotulos_gerados_passam_e_valores_estruturados_nao_mudam(tmp_path: Path) -> None:
    """Revisão 3 do #359: o rótulo vindo do original perde os algarismos, mesmo igual a um gerado."""
    disc = (
        "IMOVEL DE CONTRIBUINTE SINTETICO E PEDRO FICTICIO SOUZA; CONSULTA COM AURORA LIMA; "
        "RUA DA FONTE-123 E DEPENDENTE-1 DO ORIGINAL; VALOR 1.234,56 EM 31/12/2025"
    )
    r, _ = _limpo_e_gravado(disc, tmp_path)
    assert r.declaracao.bens[0].discriminacao == (
        "IMOVEL DE TITULAR-D99 E DEPENDENTE-1; CONSULTA COM BENEFICIARIO-1; "
        "RUA DA FONTE-<NUMERO> E DEPENDENTE-<NUMERO> DO ORIGINAL; VALOR <NUMERO> EM <NUMERO>"
    )
    assert {"TITULAR-D99", "DEPENDENTE-1", "BENEFICIARIO-1"} <= r.dicionario.gerados()
    assert _estruturado(r.declaracao) == _estruturado(ler_dbk(_dbk(disc)))
