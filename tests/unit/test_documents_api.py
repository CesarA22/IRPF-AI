"""POST /v1/documents (#5): autenticação por token de serviço e validação do contrato.

O caminho feliz (Postgres e Neo4j reais) está em tests/integration/test_documentos.py.
"""

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from irpf_ai.api.app import create_app
from irpf_ai.api.chat_service import NoAudit, NoMemory
from irpf_ai.core.config import Settings
from irpf_ai.core.security import pseudonimizar_documento, pseudonimizar_texto

TOKEN = "token-de-ingestao-de-teste-com-32-caracteres"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
CPF = "529.982.247-25"


def documento(**mudancas: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "dossie_id": "CT-042",
        "origem": "drive/CT-042/informe.pdf",
        "hash_sha256": "ab" * 32,
        "mime": "application/pdf",
        "paginas": [{"numero": 1, "texto": "Informe", "confianca_ocr": 0.9}],
    }
    return base | mudancas


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    com_token = settings.model_copy(
        update={"ingest_token": SecretStr(TOKEN), "ingest_max_paginas": 3}
    )
    app = create_app(com_token, chat_memory=NoMemory(), chat_audit=NoAudit())
    with TestClient(app) as test_client:
        yield test_client


def test_sem_ingest_token_no_ambiente_e_503(settings: Settings) -> None:
    app = create_app(settings, chat_memory=NoMemory(), chat_audit=NoAudit())
    with TestClient(app) as client:
        resposta = client.post("/v1/documents", json=documento(), headers=AUTH)

    assert resposta.status_code == 503
    assert resposta.json()["error"]["code"] == "ingestao_indisponivel"


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer errado"},
        {"Authorization": f"Basic {TOKEN}"},
        {"Authorization": TOKEN},
    ],
    ids=["sem", "errado", "basic", "sem_esquema"],
)
def test_token_ausente_ou_errado_e_401(client: TestClient, headers: dict[str, str]) -> None:
    resposta = client.post("/v1/documents", json=documento(), headers=headers)

    assert resposta.status_code == 401
    assert resposta.json()["error"]["code"] == "token_invalido"
    assert resposta.headers["www-authenticate"] == "Bearer"
    assert TOKEN not in resposta.text


def test_sessao_do_usuario_nao_serve_para_ingestao(client: TestClient) -> None:
    client.cookies.set("irpf_sessao", "qualquer")
    resposta = client.post("/v1/documents", json=documento())

    assert resposta.status_code == 401


@pytest.mark.parametrize(
    "mudancas",
    [
        {"dossie_id": CPF.replace(".", "").replace("-", "")},  # CPF como id de dossiê
        {"dossie_id": "CT-12345678901"},  # 11 dígitos seguidos: na dúvida, recusa
        {"dossie_id": "SINT-CT-001"},  # reservado aos sintéticos
        {"dossie_id": "sint-ct-001"},
        {"dossie_id": "CT 042"},
        {"hash_sha256": "z" * 64},
        {"hash_sha256": "ab" * 31},
        {"mime": "pdf"},
        {"paginas": []},
        {"paginas": [{"numero": 1, "texto": "a"}, {"numero": 1, "texto": "b"}]},
        {"paginas": [{"numero": 0, "texto": "a"}]},
        {"paginas": [{"numero": 1, "texto": "a", "confianca_ocr": 1.5}]},
        {"paginas": [{"numero": 1, "texto": "a", "extra": 1}]},
        {"metadados": {"grande": "x" * (33 * 1024)}},
        {"campo_desconhecido": 1},
        {"ano_calendario": 1999},
    ],
)
def test_contrato_invalido_e_422(client: TestClient, mudancas: dict[str, Any]) -> None:
    resposta = client.post("/v1/documents", json=documento(**mudancas), headers=AUTH)

    assert resposta.status_code == 422
    assert CPF.replace(".", "").replace("-", "") not in resposta.text


def test_confianca_nan_e_422(client: TestClient) -> None:
    corpo = (
        '{"dossie_id": "CT-1", "origem": "a", "hash_sha256": "' + "ab" * 32 + '", '
        '"mime": "application/pdf", "paginas": [{"numero": 1, "texto": "a", '
        '"confianca_ocr": NaN}]}'
    )
    resposta = client.post(
        "/v1/documents", content=corpo, headers=AUTH | {"Content-Type": "application/json"}
    )

    assert resposta.status_code == 422


def test_paginas_acima_do_teto_do_ambiente_e_422(client: TestClient) -> None:
    paginas = [{"numero": n, "texto": "p"} for n in range(1, 5)]  # teto do fixture: 3

    resposta = client.post("/v1/documents", json=documento(paginas=paginas), headers=AUTH)

    assert resposta.status_code == 422
    assert resposta.json()["error"]["code"] == "paginas_demais"


def test_openapi_declara_o_token_de_servico_e_o_exemplo(settings: Settings) -> None:
    app = create_app(settings, chat_memory=NoMemory(), chat_audit=NoAudit())
    esquema = app.openapi()

    operacao = esquema["paths"]["/v1/documents"]["post"]
    assert operacao["security"] == [{"ingestao": []}]
    assert esquema["components"]["securitySchemes"]["ingestao"]["scheme"] == "bearer"
    assert {"200", "202", "401", "409", "422", "503"} <= set(operacao["responses"])
    exemplo = esquema["components"]["schemas"]["DocumentoIn"]["examples"][0]
    assert exemplo["paginas"][0]["confianca_ocr"] == 0.97


# --------------------------------------------- pseudonimização que preserva o texto


def test_pseudonimizar_documento_preserva_o_texto_fora_do_cpf() -> None:
    chave = SecretStr("c" * 32)
    texto = f"Recibo nº 1º, área 10m², titular {CPF}; inválido 111.111.111-11"

    saida = pseudonimizar_documento(texto, chave)

    assert CPF not in saida
    assert saida.startswith("Recibo nº 1º, área 10m², titular <cpf:")
    assert saida.endswith("; inválido 111.111.111-11")
    # O mesmo pseudônimo do chat e do grafo (HMAC do mesmo CPF).
    assert pseudonimizar_texto(CPF, chave) in saida


def test_pseudonimizar_documento_com_digitos_largos_cai_na_normalizacao() -> None:
    chave = SecretStr("c" * 32)
    largo = "CPF ５２９.９８２.２４７-２５ nº"  # noqa: RUF001 (dígitos de largura total, de propósito)

    saida = pseudonimizar_documento(largo, chave)

    assert saida == pseudonimizar_texto(largo, chave)
    assert "<cpf:" in saida


@pytest.mark.parametrize(
    "texto",
    [
        "informe52998224725.pdf",
        "DOC529982247-25",
        "529.982.247-25DE",
        "DOC52998224725",
        "Recibo 529.982.247-25 nº 1",
    ],
)
def test_cpf_encostado_em_letras_tambem_vira_token(texto: str) -> None:
    saida = pseudonimizar_documento(texto, SecretStr("c" * 32))

    assert "52998224725" not in saida.replace(".", "").replace("-", "")
    assert "<cpf:" in saida


def test_tokens_cnpj_e_digitos_comuns_nao_mudam() -> None:
    chave = SecretStr("c" * 32)
    token = pseudonimizar_documento("529.982.247-25", chave)
    texto = f"{token} CNPJ 11.222.333/0001-81 e 11222333000181, conta 12345678909X? não: 1234-5"

    assert pseudonimizar_documento(texto, chave).startswith(
        f"{token} CNPJ 11.222.333/0001-81 e 11222333000181"
    )
    assert pseudonimizar_documento(token, chave) == token  # já pseudonimizado: fica


def test_ingestao_preserva_hash_hexadecimal_com_cpf_valido_dentro() -> None:  # #108
    chave = SecretStr("c" * 32)
    sha = "a" + "52998224725" + "b" * 52  # sha256 com 11 dígitos de DV válido entre letras
    texto = f"Autenticação {sha} nº 1º; titular DOC529.982.247-25"

    saida = pseudonimizar_documento(texto, chave)

    assert saida.startswith(f"Autenticação {sha} nº 1º; titular DOC<cpf:")  # o hash fica
    assert "529.982.247-25" not in saida  # o CPF em claro, fora do hash, sai
    largo = f"{sha} CPF ５２９.９８２.２４７-２５"  # noqa: RUF001 (força a normalização)
    assert pseudonimizar_documento(largo, chave).startswith(f"{sha} CPF <cpf:")


def test_cpf_numerico_nos_metadados_vira_o_mesmo_token() -> None:
    from irpf_ai.api.routers.documents import cpfs_numericos

    chave = SecretStr("c" * 32)
    token = pseudonimizar_documento("529.982.247-25", chave)
    metadados = {
        "lista": [52998224725, 52998224725.0, {"cpf": 52998224725}],
        "medidas": [2, 0.97, 48213, 2025, 123456789012, 52998224726, True],
        "zeros": 1234567890,  # 012.345.678-90: DV válido com zero à esquerda
    }

    saida = cpfs_numericos(metadados, chave)

    assert saida["lista"] == [token, token, {"cpf": token}]
    assert saida["medidas"] == [2, 0.97, 48213, 2025, 123456789012, 52998224726, True]
    assert saida["zeros"] == pseudonimizar_documento("012.345.678-90", chave)


def test_campo_de_cpf_completa_zeros_e_nao_deixa_numero_em_claro() -> None:
    """Rodada 2 do #101: CPF 000.123.456-01 vira o número 12345601 na planilha."""
    from irpf_ai.api.routers.documents import cpfs_numericos

    chave = SecretStr("c" * 32)
    token = pseudonimizar_documento("000.123.456-01", chave)
    metadados = {
        "linhas": [{"cpf": 12345601}, {"cpf": 12345601.0}, {"CPF_titular": "000.123.456-01"}],
        "cpfs": [12345601, 999],  # lista sob um campo de CPF
        "nr_cpf_dependente": 12,  # DV inválido em campo de CPF: mascarado, nunca em claro
        "paginas": 12345601,  # fora de campo de CPF: 8 dígitos ficam (medida)
    }

    saida = cpfs_numericos(metadados, chave)

    assert saida["linhas"][:2] == [{"cpf": token}, {"cpf": token}]
    assert saida["linhas"][2] == {"CPF_titular": "000.123.456-01"}  # texto: fica para a sanitização
    assert saida["cpfs"] == [token, "<cpf>"]
    assert saida["nr_cpf_dependente"] == "<cpf>"
    assert saida["paginas"] == 12345601
