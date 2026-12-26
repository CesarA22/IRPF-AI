"""Pseudonimização e validação de CPF/CNPJ. Todos os documentos aqui são sintéticos."""

import hashlib
import hmac

import pytest
from pydantic import SecretStr

from irpf_ai.core.security import (
    DocumentoInvalidoError,
    cnpj_valido,
    contem_cpf,
    cpf_valido,
    mascarar_pii,
    normalizar_cpf,
    parece_documento,
    pseudonimizar_cpf,
    pseudonimizar_documento,
    pseudonimizar_texto,
    resta_cpf_em_claro,
)

CHAVE = SecretStr("chave-de-teste-com-pelo-menos-32-caracteres")
OUTRA_CHAVE = SecretStr("outra-chave-de-teste-com-32-caracteres-ou-mais")
CPF = "52998224725"  # sintético, DV válido
CPF_PONTUADO = "529.982.247-25"
CNPJ = "11222333000181"  # sintético, DV válido
CNPJ_PONTUADO = "11.222.333/0001-81"
CNPJ_ALFA = "12ABC34501DE35"  # exemplo de CNPJ alfanumérico da Receita
# Vetor fixo: se mudar, todos os pseudônimos já gravados no grafo deixam de bater.
PSEUDONIMO_ESPERADO = "184d9e4f7721f98cb4835ba014504386fd243277939e15aa6a6d39a54c1cacf2"


@pytest.mark.parametrize("cpf", [CPF, CPF_PONTUADO, " 529.982.247-25 ", "11144477735"])
def test_cpf_valido(cpf: str) -> None:
    assert cpf_valido(cpf)


@pytest.mark.parametrize(
    "cpf",
    [
        "52998224724",  # DV errado
        "52998224715",  # DV errado
        "11111111111",  # repetido
        "00000000000",
        "5299822472",  # 10 dígitos
        "529982247250",  # 12 dígitos
        "529.982.247-2a",
        "abc52998224725",
        "",
    ],
)
def test_cpf_invalido(cpf: str) -> None:
    assert not cpf_valido(cpf)


def test_normalizar_cpf() -> None:
    assert normalizar_cpf(CPF_PONTUADO) == CPF
    with pytest.raises(DocumentoInvalidoError):
        normalizar_cpf("123")


def test_pseudonimo_estavel_e_com_vetor_fixo() -> None:
    pseudonimo = pseudonimizar_cpf(CPF, CHAVE)

    assert pseudonimo == PSEUDONIMO_ESPERADO
    assert pseudonimo == pseudonimizar_cpf(CPF_PONTUADO, CHAVE)
    esperado = hmac.new(
        CHAVE.get_secret_value().encode(), b"cpf:" + CPF.encode(), hashlib.sha256
    ).hexdigest()
    assert pseudonimo == esperado


def test_pseudonimo_depende_da_chave_e_nao_contem_o_cpf() -> None:
    pseudonimo = pseudonimizar_cpf(CPF, CHAVE)

    assert pseudonimo != pseudonimizar_cpf(CPF, OUTRA_CHAVE)
    assert pseudonimo != pseudonimizar_cpf("11144477735", CHAVE)
    assert CPF not in pseudonimo
    assert len(pseudonimo) == 64
    int(pseudonimo, 16)


def test_pseudonimo_usa_settings_por_padrao(monkeypatch: pytest.MonkeyPatch) -> None:
    from irpf_ai.core import config

    class _Fake:
        pseudonimo_key = CHAVE

    monkeypatch.setattr(config, "get_settings", lambda: _Fake())
    assert pseudonimizar_cpf(CPF) == PSEUDONIMO_ESPERADO


def test_pseudonimizar_cpf_invalido_nao_ecoa_o_valor() -> None:
    with pytest.raises(DocumentoInvalidoError) as exc_info:
        pseudonimizar_cpf("52998224724", CHAVE)
    assert "52998224724" not in str(exc_info.value)


def test_pseudonimizar_texto_troca_cpf_valido() -> None:
    texto = f"Contribuinte {CPF_PONTUADO} e dependente cpf{CPF}; conta 12345678901 (DV inválido)."

    saida = pseudonimizar_texto(texto, CHAVE)

    assert CPF not in saida
    assert CPF_PONTUADO not in saida
    assert saida.count(f"<cpf:{PSEUDONIMO_ESPERADO}>") == 2
    assert "12345678901" in saida  # não é CPF válido; quem mascara log é mascarar_pii


def test_pseudonimizar_texto_sem_digitos_e_identidade() -> None:
    assert pseudonimizar_texto("quais tipos de ativo existem?", CHAVE) == (
        "quais tipos de ativo existem?"
    )


@pytest.mark.parametrize("cnpj", [CNPJ, CNPJ_PONTUADO, CNPJ_ALFA, "12.ABC.345/01DE-35"])
def test_cnpj_valido(cnpj: str) -> None:
    assert cnpj_valido(cnpj)


@pytest.mark.parametrize(
    "cnpj", ["11222333000182", "00000000000000", "1122233300018", "12ABC34501DE36"]
)
def test_cnpj_invalido(cnpj: str) -> None:
    assert not cnpj_valido(cnpj)


@pytest.mark.parametrize(
    ("entrada", "saida"),
    [
        (f"cpf {CPF_PONTUADO} ok", "cpf <cpf> ok"),
        (f"cpf={CPF}", "cpf=<cpf>"),
        (f"CPF{CPF}", "CPF<cpf>"),
        ("conta 12345678901", "conta <cpf>"),  # 11 dígitos: esconde mesmo sem DV válido
        (f"cnpj {CNPJ_PONTUADO}", "cnpj <cnpj>"),
        (f"cnpj {CNPJ}", "cnpj <cnpj>"),
        (f"cnpj {CNPJ_ALFA}", "cnpj <cnpj>"),
        (f"/v1/x/{CPF}/y", "/v1/x/<cpf>/y"),
    ],
)
def test_mascarar_pii(entrada: str, saida: str) -> None:
    assert mascarar_pii(entrada) == saida


@pytest.mark.parametrize(
    "texto",
    [
        "R$ 1.234.567,89",
        "2026-12-21T18:44:28.507312Z",
        "telefone 1199998888",  # 10 dígitos
        "processo 123456789012",  # 12 dígitos
        PSEUDONIMO_ESPERADO,  # hash hex com dígitos não vira <cpf>
        "a1b2c3d4e5f60718293041a2b3c4d5e6f7081920a1b2c3d4e5f6071829304150",
        "ABCDEFGHIJKL12",  # 14 alfanuméricos sem DV válido
    ],
)
def test_mascarar_pii_preserva_o_que_nao_e_documento(texto: str) -> None:
    assert mascarar_pii(texto) == texto


def test_hash_hex_com_onze_digitos_seguidos_nao_e_corrompido() -> None:
    sha = "ab" + "12345678901" + "cd" * 25 + "e"
    assert mascarar_pii(sha) == sha


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [(CPF, True), (CPF_PONTUADO, True), ("req-529_982_247_25", True), ("n8n-run-42", False)],
)
def test_parece_documento(texto: str, esperado: bool) -> None:
    assert parece_documento(texto) is esperado


# ------------------------------------------------- regressões da revisão do PR #25

CPF_VARIANTES = [
    "529982247-25",
    "529 982 247 25",
    "529-982-247-25",
    "529.982.247.25",
    "529/982/247-25",
    "\uff15" + CPF[1:],  # primeiro dígito em largura cheia
    "".join(chr(0xFF10 + int(d)) for d in CPF),  # todos em largura cheia
]


@pytest.mark.parametrize("cpf", CPF_VARIANTES)
def test_variantes_de_formato_sao_o_mesmo_cpf(cpf: str) -> None:
    assert cpf_valido(cpf)
    assert normalizar_cpf(cpf) == CPF
    assert pseudonimizar_cpf(cpf, CHAVE) == PSEUDONIMO_ESPERADO
    saida = pseudonimizar_texto(f"declaração de {cpf} ok", CHAVE)
    assert saida == f"declaração de <cpf:{PSEUDONIMO_ESPERADO}> ok"
    assert "<cpf>" in mascarar_pii(f"declaração de {cpf} ok")


@pytest.mark.parametrize(
    "texto",
    [
        f"informe_{CPF_PONTUADO}.pdf",
        f"informe_{CPF}.pdf",
        f"cpf{CPF_PONTUADO}",
        f"CPF{CPF}",
        f"Cpf:{CPF}",
    ],
)
def test_cpf_em_nome_de_arquivo_e_com_prefixo_colado(texto: str) -> None:
    assert CPF not in pseudonimizar_texto(texto, CHAVE)
    assert PSEUDONIMO_ESPERADO in pseudonimizar_texto(texto, CHAVE)
    mascarado = mascarar_pii(texto)
    assert "<cpf>" in mascarado
    assert "529" not in mascarado


@pytest.mark.parametrize(
    "cnpj",
    [
        CNPJ_ALFA.lower(),
        "12.abc.345/01de-35",
        f"cnpj{CNPJ_PONTUADO}",
        f"CNPJ{CNPJ_ALFA}",
        f"cnpj{CNPJ_ALFA.lower()}",
        f"contrato_{CNPJ_ALFA}.pdf",
    ],
)
def test_cnpj_alfanumerico_sem_diferenciar_maiusculas_e_com_prefixo(cnpj: str) -> None:
    mascarado = mascarar_pii(cnpj)
    assert "<cnpj>" in mascarado
    assert "abc" not in mascarado.lower().replace("<cnpj>", "")
    assert parece_documento(cnpj)


def test_cnpj_valido_aceita_minusculas() -> None:
    assert cnpj_valido(CNPJ_ALFA.lower())
    assert cnpj_valido("12.abc.345/01de-35")


def test_digito_nao_ascii_nao_quebra_nem_vaza() -> None:
    cpf = "\uff15" + CPF[1:]
    assert pseudonimizar_texto(cpf, CHAVE) == f"<cpf:{PSEUDONIMO_ESPERADO}>"
    assert mascarar_pii(cpf) == "<cpf>"
    arabe = "".join(chr(0x0660 + int(d)) for d in CPF)  # dígitos arábico-índicos
    assert pseudonimizar_cpf(arabe, CHAVE) == PSEUDONIMO_ESPERADO
    with pytest.raises(DocumentoInvalidoError):
        pseudonimizar_cpf("\uff15" + "2998224724", CHAVE)  # DV errado, sem UnicodeEncodeError


@pytest.mark.parametrize(
    "texto",
    [
        "a1b2c3d4e5f6" + CNPJ_ALFA.lower() + "ff",  # hex colado: fronteira alfanumérica
        PSEUDONIMO_ESPERADO,
        "n8n-run-42",
        "f47ac10b-58cc-4372-a567-0e02b2c3d479",
    ],
)
def test_hash_e_ids_comuns_ficam_intactos(texto: str) -> None:
    assert mascarar_pii(texto) == texto


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("titular 529.982.247-25", True),
        ("titular 529 982 247 25", True),
        ("titular 529982247-25", True),
        ("titular 52998224725", True),
        ("CPF52998224725", True),
        ("contrato 12345678901", False),  # DV inválido
        ("CNPJ 11222333000181", False),  # 14 dígitos
        ("sem número", False),
    ],
)
def test_contem_cpf_reconhece_variantes_com_dv_valido(texto: str, esperado: bool) -> None:
    assert contem_cpf(texto) is esperado


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("titular <cpf:" + "01" * 32 + ">", False),  # o hexadecimal do token não é CPF
        ("DOC52998224725 valor", True),  # encostado em letras
        ("DOC529982247-25 valor", True),  # grupos com hífen, encostado em letras
        ("valor 529.982.247-25DE", True),
        ("DOC529 982 247 25", True),
        ("CPF 529.982.247-24", True),  # canônico com DV inválido também conta
        ("CPF 529 982 247 25", True),
        ("CNPJ 11.222.333/0001-81 e 11222333000181", False),
        ("contrato 12345678901", False),
    ],
)
def test_resta_cpf_em_claro(texto: str, esperado: bool) -> None:
    assert resta_cpf_em_claro(texto) is esperado


# ----------------------------------------- regra central: CPF encostado em letras (#91)


@pytest.mark.parametrize("texto", ["DOC529982247-25", "529.982.247-25DE", "DOC529 982 247 25",
                                   "DOC52998224725"])  # fmt: skip
def test_cpf_encostado_em_letras_e_pseudonimizado_mascarado_e_detectado(texto: str) -> None:
    pseudo = pseudonimizar_texto(f"ref {texto} fim", CHAVE)
    assert "<cpf:" + pseudonimizar_cpf("52998224725", CHAVE) + ">" in pseudo
    assert "529" not in pseudo.replace(pseudonimizar_cpf("52998224725", CHAVE), "")
    assert "529" not in mascarar_pii(f"ref {texto} fim")
    assert contem_cpf(texto)
    assert resta_cpf_em_claro(texto)


def test_segunda_passada_nao_corrompe_tokens_nem_cnpj() -> None:
    token = "<cpf:" + "1" * 11 + "0" * 53 + ">"  # hexadecimal com 11 dígitos seguidos
    texto = f"{token} CNPJ 11.222.333/0001-81 11222333000181 R$ 123 456,78"
    assert pseudonimizar_texto(texto, CHAVE) == texto
    assert not contem_cpf(texto)


def test_mascara_de_logs_nao_toca_o_hexadecimal_de_token() -> None:
    # 11 dígitos com DV válido isolados entre letras, dentro do hexadecimal de um token
    token = "<cpf:a52998224725" + "b" * 52 + ">"
    assert len(token) == len("<cpf:>") + 64
    texto = f"titular {token} e DOC529982247-25"
    mascarado = mascarar_pii(texto)
    assert token in mascarado  # o token fica como está
    assert "DOC529982247-25" not in mascarado  # o CPF em claro, fora do token, é mascarado
    assert pseudonimizar_texto(token, CHAVE) == token
    assert not contem_cpf(token)


# ------------------------------- hashes hexadecimais longos ficam intactos (#108)

_HASHES_COM_CPF = [
    "a" + CPF + "b" * 52,  # sha256 em minúsculas, 11 dígitos com DV válido entre letras
    ("A" + CPF + "B" * 52).upper(),  # o mesmo em maiúsculas
    "ff" + CPF + "e" * 27,  # md5 (32)
    "c" + CPF + "d" * 28,  # sha1 (40)
]


@pytest.mark.parametrize("sha", _HASHES_COM_CPF)
def test_hash_hex_longo_com_cpf_valido_dentro_nao_e_reprocessado(sha: str) -> None:
    assert len(sha) >= 32
    texto = f"arquivo {sha} recebido; hash={sha}; ({sha})"
    assert mascarar_pii(texto) == texto
    assert pseudonimizar_texto(texto, CHAVE) == texto
    assert pseudonimizar_documento(texto, CHAVE) == texto  # a ingestão (#5) também
    assert not contem_cpf(texto)
    assert not resta_cpf_em_claro(texto)


@pytest.mark.parametrize(
    "texto",
    [
        "DEADBEEF52998224725",  # hex curto colado: não tem cara de hash, é CPF
        "abc" + CPF + "d" * 17,  # 31 caracteres: abaixo do tamanho de hash
        "x" + "a" * 40 + CPF,  # a sequência hex começa encostada no "x": não é hash
    ],
)
def test_cpf_colado_em_hex_curto_continua_detectado(texto: str) -> None:
    assert contem_cpf(texto)
    assert resta_cpf_em_claro(texto)
    assert CPF not in mascarar_pii(texto)
    assert CPF not in pseudonimizar_texto(texto, CHAVE)


def test_hash_e_cpf_em_claro_no_mesmo_texto() -> None:
    sha = "a" + CPF + "b" * 52
    texto = f"{sha} titular DOC{CPF_PONTUADO}"
    mascarado = mascarar_pii(texto)
    assert mascarado.startswith(sha)  # o hash fica
    assert CPF_PONTUADO not in mascarado  # o CPF em claro sai
    for pseudo in (pseudonimizar_texto(texto, CHAVE), pseudonimizar_documento(texto, CHAVE)):
        assert pseudo.startswith(sha)
        assert f"<cpf:{PSEUDONIMO_ESPERADO}>" in pseudo
    assert contem_cpf(texto)
