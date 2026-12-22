"""Nenhum CPF/CNPJ em claro passa pelo logger, venha de onde vier."""

import json
import logging
import re
from dataclasses import dataclass
from typing import NamedTuple

import pytest

from irpf_ai.core.logging import REDACTED, configure_logging, get_logger
from irpf_ai.core.security import CNPJ_MASK, CPF_MASK

_TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?")

CPF = "52998224725"
CPF_PONTUADO = "529.982.247-25"
CNPJ_PONTUADO = "11.222.333/0001-81"
PROIBIDOS = (CPF, CPF_PONTUADO, "529982247", CNPJ_PONTUADO, "11222333000181")


@dataclass
class _Pessoa:
    nome: str
    documento: str


def _saida_sem_documentos(out: str) -> None:
    for proibido in PROIBIDOS:
        assert proibido not in out


@pytest.mark.parametrize("json_logs", [True, False])
def test_structlog_mascara_em_todo_lugar(
    capsys: pytest.CaptureFixture[str], json_logs: bool
) -> None:
    configure_logging(json_logs=json_logs)
    log = get_logger("teste")

    log.info(f"processando {CPF_PONTUADO}")
    log.info(
        "evento",
        doc=CPF,
        doc_int=int(CPF),
        aninhado={"lista": [CPF_PONTUADO, {"x": CNPJ_PONTUADO}], "tupla": (CPF,)},
        objeto=_Pessoa(nome="Fulano Sintético", documento=CPF),
    )
    try:
        raise ValueError(CPF)
    except ValueError:
        log.exception(f"falhou {CPF}")

    _saida_sem_documentos(capsys.readouterr().out)


def test_stdlib_tambem_e_mascarada(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging(json_logs=True)
    logging.getLogger("neo4j").warning("consulta com %s e %s", CPF, CNPJ_PONTUADO)

    out = capsys.readouterr().out
    _saida_sem_documentos(out)
    (event,) = [json.loads(line) for line in out.splitlines()]
    assert event["event"] == "consulta com <cpf> e <cnpj>"


@pytest.mark.parametrize(
    "campo",
    [
        "cpf",
        "CPF",
        "cpf_titular",
        "senha",
        "password",
        "neo4j_password",
        "api_key",
        "openai_api_key",
        "pseudonimo_key",
        "ingest_token",
        "authorization",
        "token",
        "access_token",
    ],
)
def test_campos_sensiveis_pelo_nome(capsys: pytest.CaptureFixture[str], campo: str) -> None:
    configure_logging(json_logs=True)
    get_logger("teste").info("evento", **{campo: "valor-secreto"}, aninhado={campo: "x-secreto"})

    out = capsys.readouterr().out
    assert "secreto" not in out
    (event,) = [json.loads(line) for line in out.splitlines()]
    assert event[campo] == REDACTED
    assert event["aninhado"][campo] == REDACTED


def test_campos_comuns_continuam_legiveis(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging(json_logs=True)
    get_logger("teste").info(
        "evento", max_tokens=512, valor="R$ 1.234,56", request_id="abc", total=10, duracao=1.5
    )

    (event,) = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert event["max_tokens"] == 512
    assert event["valor"] == "R$ 1.234,56"
    assert event["request_id"] == "abc"
    assert event["total"] == 10


# ------------------------------------------------- regressões da revisão do PR #25

CNPJ_ALFA = "12ABC34501DE35"
MARCADOR_SENHA = "marcador-de-senha-sintetica"


@dataclass
class _Credencial:
    usuario: str
    password: str
    documento: str


class _Opaco:
    def __str__(self) -> str:
        return f"objeto com {CPF}"


def _saidas(capsys: pytest.CaptureFixture[str], json_logs: bool, emitir: object) -> str:
    configure_logging(json_logs=json_logs)
    emitir()  # type: ignore[operator]
    return capsys.readouterr().out


@pytest.mark.parametrize("json_logs", [True, False])
@pytest.mark.parametrize(
    "variante",
    [
        "529982247-25",
        "529 982 247 25",
        f"informe_{CPF_PONTUADO}.pdf",
        f"cpf{CPF}",
        "\uff15" + CPF[1:],
    ],
)
def test_variantes_de_cpf_nao_aparecem(
    capsys: pytest.CaptureFixture[str], json_logs: bool, variante: str
) -> None:
    def emitir() -> None:
        get_logger("teste").info(f"arquivo {variante}", campo=variante)
        logging.getLogger("neo4j").warning("stdlib %s", variante)

    out = _saidas(capsys, json_logs, emitir)
    # O timestamp tem microssegundos e pode conter "982" por acaso: fica fora da asserção.
    sem_horario = _TIMESTAMP.sub("<ts>", out)
    assert "982" not in sem_horario
    assert "\uff15" not in out
    assert variante not in out
    assert out.count(CPF_MASK) >= 3  # duas mensagens e o campo


@pytest.mark.parametrize("json_logs", [True, False])
def test_cnpj_alfa_minusculo_nao_aparece(
    capsys: pytest.CaptureFixture[str], json_logs: bool
) -> None:
    def emitir() -> None:
        get_logger("teste").info("evento", a=CNPJ_ALFA.lower(), b=f"cnpj{CNPJ_ALFA}")

    out = _saidas(capsys, json_logs, emitir)
    assert "abc345" not in out.lower()


@pytest.mark.parametrize("json_logs", [True, False])
def test_documento_em_chave_de_mapa_e_campo_com_sublinhado(
    capsys: pytest.CaptureFixture[str], json_logs: bool
) -> None:
    def emitir() -> None:
        get_logger("teste").info(
            "evento",
            por_documento={CPF: 1, CPF_PONTUADO: 2, int(CPF): 3},
            _documento=CPF,
            **{CPF: "chave no topo"},
        )

    out = _saidas(capsys, json_logs, emitir)
    _saida_sem_documentos(out)
    if json_logs:
        (event,) = [json.loads(line) for line in out.splitlines()]
        assert event["por_documento"] == {"<cpf>": 1, "<cpf>#2": 2, "<cpf>#3": 3}
        assert event["_documento"] == "<cpf>"
        assert event["<cpf>"] == "chave no topo"


@pytest.mark.parametrize("json_logs", [True, False])
def test_objetos_estruturados_tratam_campo_sensivel_pelo_nome(
    capsys: pytest.CaptureFixture[str], json_logs: bool
) -> None:
    from pydantic import BaseModel

    class _Modelo(BaseModel):
        token: str
        cpf_titular: str
        nome: str

    def emitir() -> None:
        get_logger("teste").info(
            "evento",
            credencial=_Credencial(usuario="u", password=MARCADOR_SENHA, documento=CPF),
            modelo=_Modelo(token=MARCADOR_SENHA, cpf_titular=CPF, nome="Fulano Sintético"),
            opaco=_Opaco(),
            erro=ValueError(CPF),
        )

    out = _saidas(capsys, json_logs, emitir)
    assert MARCADOR_SENHA not in out
    _saida_sem_documentos(out)
    if json_logs:
        (event,) = [json.loads(line) for line in out.splitlines()]
        assert event["credencial"] == {"usuario": "u", "password": REDACTED, "documento": "<cpf>"}
        assert event["modelo"]["token"] == REDACTED
        assert event["modelo"]["cpf_titular"] == REDACTED
        assert event["opaco"] == "<_Opaco>"
        assert event["erro"] == "<ValueError>"


# ------------------------------------------------- regressões da 2ª rodada do PR #25


@dataclass(frozen=True)
class _CredencialChave:
    usuario: str
    password: str
    documento: str


class _CredencialTupla(NamedTuple):
    usuario: str
    password: str


@pytest.mark.parametrize("json_logs", [True, False])
def test_float_inteiro_com_tamanho_de_documento_e_mascarado(
    capsys: pytest.CaptureFixture[str], json_logs: bool
) -> None:
    def emitir() -> None:
        get_logger("teste").info(
            "cadastro",
            documento=float(CPF),
            numero_empresa=float("11222333000181"),
            por_float={float(CPF): 1},
            lista=[float(CPF)],
            duracao=1.5,
            valor=1234.56,
            fracionario_com_documento=52998224725.5,
            medida=1234567.89,
        )

    out = _saidas(capsys, json_logs, emitir)
    _saida_sem_documentos(out)
    if json_logs:
        (event,) = [json.loads(line) for line in out.splitlines()]
        assert event["documento"] == CPF_MASK
        assert event["numero_empresa"] == CNPJ_MASK
        assert event["por_float"] == {CPF_MASK: 1}
        assert event["lista"] == [CPF_MASK]
        assert event["duracao"] == 1.5
        assert event["valor"] == 1234.56
        assert event["fracionario_com_documento"] == CPF_MASK
        assert event["medida"] == 1234567.89


@pytest.mark.parametrize("json_logs", [True, False])
def test_stdlib_sanitiza_estruturas_antes_de_formatar(
    capsys: pytest.CaptureFixture[str], json_logs: bool
) -> None:
    dados = {"password": MARCADOR_SENHA, "documento": CPF}

    def emitir() -> None:
        stdlib = logging.getLogger("teste.stdlib")
        stdlib.warning(dados)
        stdlib.warning("config %s", dados)
        stdlib.warning("%(usuario)s entrou com %(password)s", {"usuario": "u", **dados})
        stdlib.warning(
            "objeto %s e erro %s", _Credencial("u", MARCADOR_SENHA, CPF), ValueError(CPF)
        )
        stdlib.warning("total %d de %s em %.1f s", 3, "itens", 1.25)

    out = _saidas(capsys, json_logs, emitir)
    assert MARCADOR_SENHA not in out
    _saida_sem_documentos(out)
    assert "u entrou com ***" in out
    assert "<ValueError>" in out
    assert "total 3 de itens em 1.2 s" in out


@pytest.mark.parametrize("json_logs", [True, False])
def test_objeto_estruturado_como_chave_vira_rotulo_do_tipo(
    capsys: pytest.CaptureFixture[str], json_logs: bool
) -> None:
    credencial = _CredencialChave(usuario="u", password=MARCADOR_SENHA, documento=CPF)
    outra = _CredencialChave(usuario="v", password=MARCADOR_SENHA, documento=CPF)

    def emitir() -> None:
        get_logger("teste").info(
            "evento",
            por_objeto={credencial: 1, outra: 2},
            por_tupla={("u", MARCADOR_SENHA): 3},
        )

    out = _saidas(capsys, json_logs, emitir)
    assert MARCADOR_SENHA not in out
    _saida_sem_documentos(out)
    if json_logs:
        (event,) = [json.loads(line) for line in out.splitlines()]
        assert event["por_objeto"] == {"<_CredencialChave>": 1, "<_CredencialChave>#2": 2}
        assert event["por_tupla"] == {"<tuple>": 3}


@pytest.mark.parametrize("json_logs", [True, False])
def test_namedtuple_trata_campo_sensivel_pelo_nome(
    capsys: pytest.CaptureFixture[str], json_logs: bool
) -> None:
    def emitir() -> None:
        get_logger("teste").info("evento", credencial=_CredencialTupla("u", MARCADOR_SENHA))

    out = _saidas(capsys, json_logs, emitir)
    assert MARCADOR_SENHA not in out
    if json_logs:
        (event,) = [json.loads(line) for line in out.splitlines()]
        assert event["credencial"] == {"usuario": "u", "password": REDACTED}


# ------------------------------------------------- regressões da 3ª rodada do PR #25

ILEGIVEL = "<mensagem de log não formatável:"


def _stdout_stderr(
    capsys: pytest.CaptureFixture[str], json_logs: bool, emitir: object
) -> tuple[str, str]:
    # raise_exceptions=True: prova que o filtro, e não o desligamento do diagnóstico da
    # stdlib, impede o vazamento.
    configure_logging(json_logs=json_logs, raise_exceptions=True)
    emitir()  # type: ignore[operator]
    capturado = capsys.readouterr()
    return capturado.out, capturado.err


@pytest.mark.parametrize("json_logs", [True, False])
def test_stdlib_preserva_numeros_na_interpolacao(
    capsys: pytest.CaptureFixture[str], json_logs: bool
) -> None:
    from decimal import Decimal

    def emitir() -> None:
        stdlib = logging.getLogger("teste.stdlib")
        stdlib.warning("documento %s valor %.2f", CPF, Decimal("1234.56"))
        stdlib.warning("documento %(documento)d", {"documento": int(CPF)})

    out, err = _stdout_stderr(capsys, json_logs, emitir)
    assert err == ""
    _saida_sem_documentos(out + err)
    assert len(out.splitlines()) == 2  # um evento por chamada
    assert "valor 1234.56" in out
    assert f"documento {CPF_MASK} valor" in out
    assert f"documento {CPF_MASK}" in out.splitlines()[1]


@pytest.mark.parametrize("json_logs", [True, False])
def test_stdlib_mensagem_nao_formatavel_vira_aviso_neutro(
    capsys: pytest.CaptureFixture[str], json_logs: bool
) -> None:
    def emitir() -> None:
        stdlib = logging.getLogger("teste.stdlib")
        stdlib.warning("cpf %(cpf)d", {"cpf": int(CPF)})  # campo sensível em conversor numérico
        stdlib.warning("documento %d", CPF)  # placeholder incompatível
        stdlib.warning("faltou %s e %s", CPF)  # argumentos a menos

    out, err = _stdout_stderr(capsys, json_logs, emitir)
    assert err == ""
    _saida_sem_documentos(out + err)
    linhas = out.splitlines()
    assert len(linhas) == 3
    if json_logs:  # o JSON escapa os acentos: compara o campo já decodificado
        linhas = [json.loads(linha)["event"] for linha in linhas]
    assert all(f"{ILEGIVEL} TypeError>" in linha for linha in linhas)


def test_diagnostico_da_stdlib_desligado_fora_dos_testes() -> None:
    configure_logging(json_logs=True)
    assert logging.raiseExceptions is False
    configure_logging(json_logs=True, raise_exceptions=True)
    assert logging.raiseExceptions is True
