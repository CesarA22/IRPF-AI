"""Logging estruturado com structlog.

- JSON (uma linha por evento) fora do ambiente `local`; console legível em `local`.
- Logs da stdlib (uvicorn, neo4j, httpx...) passam pelo mesmo pipeline.
- `request_id` e outros campos de contexto entram via `structlog.contextvars`.
- Exceções viram só tipo e local no código (`error_type`, `error_frames` com
  arquivo:linha:função). Nunca mensagem nem variáveis locais: ambas podem carregar CPF,
  valores ou trechos de documento.
- Loggers de cliente HTTP (httpx) só a partir de WARNING: em INFO logam a URL completa.
- Protocolo do driver Neo4j (`neo4j.io`) só a partir de WARNING, mesmo com a aplicação em
  DEBUG: em DEBUG ele escreve cada `RUN` com os parâmetros (conteúdo de documentos).
- Notificações do servidor Neo4j (`neo4j.notifications`) viram o evento `neo4j_notificacao` com
  só os campos seguros (status GQL, severidade, classificação, posição e, para label,
  relação ou propriedade inexistentes, a descrição), lidos um a um; nunca o texto da consulta,
  os parâmetros nem o `str()` do objeto do driver (#44).
- Último passo antes de renderizar: `mask_pii` troca CPF/CNPJ por `<cpf>`/`<cnpj>` em qualquer
  valor (inclusive aninhado) e esconde campos sensíveis pelo nome (senha, token, cpf...).
"""

import dataclasses
import datetime
import decimal
import enum
import logging
import math
import numbers
import re
import sys
import traceback
import uuid
from collections.abc import Iterable, Mapping
from pathlib import PurePath
from types import TracebackType
from typing import Any

import structlog
from neo4j import GqlStatusObject
from pydantic import BaseModel, SecretBytes, SecretStr
from structlog.typing import EventDict, Processor, WrappedLogger

from irpf_ai.core.security import CNPJ_MASK, CPF_MASK, mascarar_pii

# Logs de acesso são emitidos pelo nosso middleware (com request_id e duração).
_SILENCED_LOGGERS = ("uvicorn.access",)
_PROPAGATED_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access")
# Clientes HTTP logam a URL completa em INFO (path/query podem carregar dados); o protocolo
# do Neo4j loga os parâmetros de cada consulta em DEBUG. Todos só a partir de WARNING.
_QUIET_LOGGERS = ("httpx", "httpcore", "httpx2", "httpcore2", "neo4j.io")
_MAX_FRAMES = 15
_MAX_DEPTH = 8
REDACTED = "***"
# Metadados do ProcessorFormatter, removidos por `remove_processors_meta` antes do render.
_INTERNAL_KEYS = ("_record", "_from_structlog")
_SAFE_STR_TYPES = (
    datetime.date,
    datetime.time,
    datetime.timedelta,
    uuid.UUID,
    decimal.Decimal,
    enum.Enum,
    PurePath,
    SecretStr,
    SecretBytes,
)
# Nome de campo que denuncia segredo ou documento: valor inteiro é escondido.
_SENSITIVE_KEY = re.compile(
    r"^(cpf|cnpj|senha|password|passwd|secret|token|authorization|cookie|api_?key)$"
    r"|^(cpf|cnpj)_"
    r"|_(cpf|cnpj|senha|password|secret|token|key)$",
    re.IGNORECASE,
)

ExcInfo = tuple[type[BaseException], BaseException, TracebackType | None]


def _as_exc_info(value: Any) -> ExcInfo | None:
    if value is True:
        value = sys.exc_info()
    elif isinstance(value, BaseException):
        value = (type(value), value, value.__traceback__)
    if isinstance(value, tuple) and len(value) == 3 and value[0] is not None:
        return (value[0], value[1], value[2])
    return None


def safe_exception_info(
    _logger: WrappedLogger, _method_name: str, event_dict: EventDict
) -> EventDict:
    """Troca `exc_info` por `error_type` e `error_frames`, sem mensagem e sem locais."""
    exc_info = _as_exc_info(event_dict.pop("exc_info", None))
    if exc_info is None:
        return event_dict
    exc_type, _exc, tb = exc_info
    frames = traceback.extract_tb(tb)[-_MAX_FRAMES:]
    # Campos planos (a chave `exception` é texto pré-formatado para o ConsoleRenderer).
    event_dict["error_type"] = f"{exc_type.__module__}.{exc_type.__qualname__}"
    event_dict["error_frames"] = [f"{f.filename}:{f.lineno}:{f.name}" for f in frames]
    return event_dict


def _mask_number(value: int | float) -> int | float | str:
    """Número com 11 ou 14 dígitos na parte inteira vira máscara.

    Vale para float (planilhas importadas dão `52998224725.0`), inclusive com fração: na
    dúvida, esconde, como o texto `52998224725.5`, que o `mascarar_pii` já esconde. Medidas e
    valores comuns (parte inteira com outro tamanho) passam como estão.
    """
    if isinstance(value, float):
        if not math.isfinite(value):
            return value
        digitos = len(str(abs(int(value))))
    else:
        digitos = len(str(abs(value)))
    return CPF_MASK if digitos == 11 else CNPJ_MASK if digitos == 14 else value


def _sanitize_key(key: Any) -> Any:
    if isinstance(key, str):
        return mascarar_pii(key)
    if isinstance(key, bool) or key is None:
        return key
    if isinstance(key, int | float):
        return _mask_number(key)
    if isinstance(key, _SAFE_STR_TYPES):
        return mascarar_pii(str(key))
    # Estrutura ou objeto desconhecido como chave: `str` perderia os nomes dos campos (e
    # com eles a sanitização por nome). Só o tipo; colisões ganham sufixo em `_sanitize_mapping`.
    return f"<{type(key).__qualname__}>"


def _sanitize_mapping(items: Iterable[tuple[Any, Any]], depth: int) -> dict[Any, Any]:
    """Mascara chaves e valores. Chave que colide depois da máscara ganha sufixo `#n`."""
    result: dict[Any, Any] = {}
    for key, value in items:
        sensitive = isinstance(key, str) and _SENSITIVE_KEY.search(key) is not None
        clean_key = _sanitize_key(key)
        final_key, n = clean_key, 2
        while final_key in result:
            final_key, n = f"{clean_key}#{n}", n + 1
        result[final_key] = REDACTED if sensitive else _sanitize(value, depth + 1)
    return result


def _sanitize(value: Any, depth: int = 0) -> Any:
    if isinstance(value, str):
        return mascarar_pii(value)
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int | float):
        return _mask_number(value)
    if isinstance(value, _SAFE_STR_TYPES):
        # Tipos com `str` previsível (datas, UUID, Decimal, Enum, caminhos, SecretStr).
        return mascarar_pii(str(value))
    if depth >= _MAX_DEPTH:
        return "<...>"
    # Estruturas viram mapas para os campos sensíveis serem tratados pelo nome.
    if isinstance(value, Mapping):
        return _sanitize_mapping(value.items(), depth)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        fields = ((f.name, getattr(value, f.name)) for f in dataclasses.fields(value))
        return _sanitize_mapping(fields, depth)
    if isinstance(value, BaseModel):
        return _sanitize_mapping(((k, getattr(value, k)) for k in type(value).model_fields), depth)
    nomes = getattr(value, "_fields", None)
    if isinstance(value, tuple) and isinstance(nomes, tuple):
        return _sanitize_mapping(zip(nomes, value, strict=True), depth)  # NamedTuple
    if isinstance(value, list | tuple | set | frozenset):
        return [_sanitize(item, depth + 1) for item in value]
    # Desconhecido (exceções, clientes, bytes...): só o tipo, nunca str/repr.
    return f"<{type(value).__qualname__}>"


def mask_pii(_logger: WrappedLogger, _method_name: str, event_dict: EventDict) -> EventDict:
    """Mascara CPF/CNPJ e campos sensíveis em todo o evento, chaves inclusive.

    Só os metadados internos do `ProcessorFormatter` (removidos antes de renderizar) passam.
    """
    internal = {key: event_dict.pop(key) for key in _INTERNAL_KEYS if key in event_dict}
    clean = _sanitize_mapping(list(event_dict.items()), depth=0)
    event_dict.clear()
    event_dict.update(clean)
    event_dict.update(internal)
    return event_dict


# Escalares nunca mudam de tipo: `%d`, `%.2f` etc. precisam do número (Decimal incluso).
_STDLIB_SCALARS = (str, bytes, bool, numbers.Number, type(None))


def _stdlib_arg(value: Any) -> Any:
    # Estruturas (mapa, dataclass, objeto) só servem a `%s`/`%r`: viram a versão sanitizada
    # pelo nome dos campos. Escalares ficam intactos; o texto final é mascarado depois.
    return value if isinstance(value, _STDLIB_SCALARS) else _sanitize(value)


def _stdlib_named_arg(key: Any, value: Any) -> Any:
    # Campo sensível vira `***`. Num conversor numérico (`%(cpf)d`) isso falha de propósito:
    # a mensagem inteira vira o aviso neutro, e o valor não aparece.
    if isinstance(key, str) and _SENSITIVE_KEY.search(key) is not None:
        return REDACTED
    return _stdlib_arg(value)


class StdlibStructureFilter(logging.Filter):
    """Formata e mascara registros nativos da stdlib ANTES do handler.

    O `ProcessorFormatter` chama `record.getMessage()` antes do `foreign_pre_chain`: um mapa
    ou objeto nos argumentos chegaria ao `mask_pii` já como texto, sem os nomes dos campos
    (senha em claro). E se a formatação falhasse lá, o diagnóstico da stdlib escreveria os
    argumentos crus no stderr. Por isso o filtro:

    1. sanitiza só as estruturas (escalares nunca mudam de tipo);
    2. formata ele mesmo, como `getMessage()`;
    3. mascara a string final e grava `msg = texto`, `args = ()`;
    4. se a formatação falhar, troca a mensagem por um aviso neutro, sem argumentos.

    Eventos do structlog (com `_logger` no registro) já chegam estruturados e são ignorados.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        if hasattr(record, "_logger"):
            return True
        try:
            msg = record.msg if isinstance(record.msg, str) else _sanitize(record.msg)
            texto = str(msg)
            args = record.args
            if isinstance(args, Mapping):
                texto = texto % {k: _stdlib_named_arg(k, v) for k, v in args.items()}
            elif args:
                texto = texto % tuple(_stdlib_arg(arg) for arg in args)
        except Exception as exc:
            texto = f"<mensagem de log não formatável: {type(exc).__name__}>"
        record.msg = mascarar_pii(texto)
        record.args = ()
        return True


NEO4J_NOTIFICACOES = "neo4j.notifications"
_CAMPOS_NOTIFICACAO = "_irpf_neo4j_notificacao"  # atributo do registro, só deste filtro
_MAX_DESCRICAO = 500
# Lista FECHADA dos status cuja descrição só cita um nome do esquema (o que ajuda a achar o
# nome digitado errado): label, tipo de relação e propriedade que não existem. Nos demais, a
# descrição do servidor pode trazer o padrão da consulta inteiro, com literais (ex.: 03N90,
# produto cartesiano; 03N91, padrão de tamanho variável sem limite; 01N63), e fica de fora.
_DESCRICAO_SEGURA = frozenset({"01N50", "01N51", "01N52"})
# Os mesmos códigos (nome de label, relação ou propriedade que não existe no banco) saem em
# DEBUG: as consultas leem de propósito o que ainda pode não existir num ambiente (ex.: as
# propriedades do Apontamento antes da primeira rodada do Verificador, ou as da classificação),
# e cada leitura gerava um aviso (~630 em staging). Em DEBUG, o nome digitado errado continua
# visível para quem procura.
_NOME_INEXISTENTE = _DESCRICAO_SEGURA


def _texto_curto(valor: object, limite: int = 80) -> str | None:
    return valor[:limite] if isinstance(valor, str) and valor else None


def _descricao_segura(status: str | None, descricao: object) -> str | None:
    """A descrição só para os status da lista fechada, mascarada INTEIRA antes do limite: o
    corte antes da máscara deixaria o começo de um CPF que atravessa a borda."""
    if status not in _DESCRICAO_SEGURA or not isinstance(descricao, str) or not descricao:
        return None
    return mascarar_pii(descricao)[:_MAX_DESCRICAO]


def _campos_da_notificacao(notificacao: GqlStatusObject) -> dict[str, str | int]:
    """Os campos conhecidos e seguros, um a um. A descrição só sai para os status da lista
    fechada (`_DESCRICAO_SEGURA`); o `mask_pii` do fim ainda passa por todo o evento."""
    status = _texto_curto(notificacao.gql_status, 16)
    campos: dict[str, str | int | None] = {
        "neo4j_gql_status": status,
        "neo4j_descricao": _descricao_segura(status, notificacao.status_description),
        "neo4j_severidade": _texto_curto(notificacao.raw_severity),
        "neo4j_classificacao": _texto_curto(notificacao.raw_classification),
    }
    posicao = notificacao.position
    if posicao is not None:
        for nome, valor in (("linha", posicao.line), ("coluna", posicao.column),
                            ("offset", posicao.offset)):  # fmt: skip
            if isinstance(valor, int) and not isinstance(valor, bool):
                campos[f"neo4j_{nome}"] = valor
    return {k: v for k, v in campos.items() if v is not None}


class Neo4jNotificationFilter(logging.Filter):
    """Trata o `neo4j.notifications` ANTES da regra geral do `StdlibStructureFilter`.

    O driver loga `"Received notification from DBMS server: %s"` com um `NotificationPrinter`,
    cujo `str()` traz o texto da consulta. Aqui a mensagem vira `neo4j_notificacao`, sem
    argumentos, e os campos seguros vão num atributo privado do registro, que
    `_notificacao_neo4j` põe no evento. Argumento desconhecido (o driver mudou): o evento sai
    sem campos, nunca com o texto do objeto. Nome inexistente (01N50, 01N51, 01N52) sai em
    DEBUG, e só se o logger estiver em DEBUG.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        if record.name != NEO4J_NOTIFICACOES or hasattr(record, "_logger"):
            return True
        campos: dict[str, str | int] = {}
        try:
            args = record.args
            argumento = args[0] if isinstance(args, tuple) and args else None
            notificacao = getattr(argumento, "notification", None)
            if isinstance(notificacao, GqlStatusObject):
                campos = _campos_da_notificacao(notificacao)
        except Exception:
            campos = {}
        record.msg = "neo4j_notificacao"
        record.args = ()
        setattr(record, _CAMPOS_NOTIFICACAO, campos)
        if campos.get("neo4j_gql_status") in _NOME_INEXISTENTE:
            record.levelno, record.levelname = logging.DEBUG, "DEBUG"
            return logging.getLogger(record.name).isEnabledFor(logging.DEBUG)
        return True


def _notificacao_neo4j(_: WrappedLogger, __: str, event_dict: EventDict) -> EventDict:
    """Põe no evento os campos que o `Neo4jNotificationFilter` separou (só nesse logger)."""
    record = event_dict.get("_record")
    if isinstance(record, logging.LogRecord) and record.name == NEO4J_NOTIFICACOES:
        campos = getattr(record, _CAMPOS_NOTIFICACAO, None)
        if isinstance(campos, dict):
            event_dict.update(campos)
    return event_dict


def _shared_processors() -> list[Processor]:
    return [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        safe_exception_info,
        mask_pii,
    ]


def configure_logging(
    *, level: str = "INFO", json_logs: bool = True, raise_exceptions: bool = False
) -> None:
    """Configura structlog e o logging da stdlib. Idempotente.

    `raise_exceptions` liga o diagnóstico da stdlib para erros de logging (traceback e
    argumentos crus no stderr). Fica desligado fora do ambiente de testes.
    """
    logging.raiseExceptions = raise_exceptions
    shared = _shared_processors()

    structlog.configure(
        processors=[*shared, structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=False,
    )

    renderer: Processor = (
        structlog.processors.JSONRenderer() if json_logs else structlog.dev.ConsoleRenderer()
    )
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(Neo4jNotificationFilter())  # antes da regra geral
    handler.addFilter(StdlibStructureFilter())
    handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            # Os campos da notificação entram antes do `mask_pii` (que está em `shared`).
            foreign_pre_chain=[_notificacao_neo4j, *shared],
            processors=[structlog.stdlib.ProcessorFormatter.remove_processors_meta, renderer],
        )
    )

    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)

    for name in _PROPAGATED_LOGGERS:
        lib_logger = logging.getLogger(name)
        lib_logger.handlers.clear()
        lib_logger.propagate = True
    for name in _SILENCED_LOGGERS:
        logging.getLogger(name).disabled = True
    for name in _QUIET_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)


def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    logger: structlog.stdlib.BoundLogger = structlog.stdlib.get_logger(name)
    return logger
