"""Os serviços dos testes de integração: só desta máquina (#289).

Os testes gravam e apagam no Neo4j, no Postgres e no Redis que as variáveis `TEST_*` apontam. Uma
delas apontando para development, staging ou o Aura de production apagaria dados de verdade. Por
isso a sessão de testes nem começa se uma delas não for desta máquina: localhost, 127.0.0.1 ou
::1, como no CI (`services` do GitHub Actions). Sem elas, os testes sobem contêineres próprios
(testcontainers), que não passam por essas variáveis.

A recusa diz só o nome da variável e o motivo, "host não permitido" ou "URL inválida", e nunca
repete parte nenhuma da URL: nem host, nem usuário, nem senha, nem a URL malformada inteira
(decisão do Maestro no PR #296). A URL que não se consegue ler é recusada, e a exceção da leitura,
que pode trazer a URL, não sai.
"""

from collections.abc import Callable, Mapping
from urllib.parse import SplitResult, parse_qs, urlsplit

DESTA_MAQUINA = frozenset({"localhost", "127.0.0.1", "::1"})
HOST_NAO_PERMITIDO = "host não permitido"
URL_INVALIDA = "URL inválida"
# Com TLS (+s, +ssc, rediss) é o Aura ou um servidor remoto: nunca um serviço de teste local.
_ESQUEMAS_NEO4J = frozenset({"bolt", "neo4j"})
_ESQUEMAS_NEO4J_COM_TLS = frozenset({"bolt+s", "bolt+ssc", "neo4j+s", "neo4j+ssc"})
_ESQUEMAS_POSTGRES = frozenset({"postgres", "postgresql"})


def _hosts_da_rede(netloc: str) -> list[str]:
    """Os hosts da parte de rede da URL, também a lista do libpq ("h1:5432,h2:5432")."""
    rede = netloc.rpartition("@")[2]
    hosts = []
    for item in rede.split(","):
        if item.startswith("["):
            if "]" not in item:
                raise ValueError  # IPv6 sem fecho: a URL não se lê
            hosts.append(item[1 : item.find("]")])
        else:
            hosts.append(item.partition(":")[0])
    return [h.lower() for h in hosts if h]


def _da_consulta(partes: SplitResult, *chaves: str) -> list[str]:
    """Os valores (também em lista separada por vírgula) das chaves da consulta da URL."""
    valores = parse_qs(partes.query)
    return [h.lower() for c in chaves for v in valores.get(c, []) for h in v.split(",") if h]


def _lida(url: str) -> SplitResult:
    """A URL lida, com a porta conferida (porta que não é número: a URL não se lê)."""
    partes = urlsplit(url)
    if "," not in partes.netloc:  # a lista do libpq não tem uma porta só
        _ = partes.port
    return partes


def _so_desta_maquina(hosts: list[str]) -> str | None:
    return None if all(h in DESTA_MAQUINA for h in hosts) else HOST_NAO_PERMITIDO


def _neo4j(uri: str, _ambiente: Mapping[str, str]) -> str | None:
    partes = _lida(uri)
    if partes.scheme in _ESQUEMAS_NEO4J_COM_TLS:
        return HOST_NAO_PERMITIDO
    hosts = _hosts_da_rede(partes.netloc)
    if partes.scheme not in _ESQUEMAS_NEO4J or not hosts:
        return URL_INVALIDA
    return _so_desta_maquina(hosts)


def _postgres(url: str, ambiente: Mapping[str, str]) -> str | None:
    partes = _lida(url)
    if partes.scheme.partition("+")[0] not in _ESQUEMAS_POSTGRES:
        return URL_INVALIDA
    # O libpq também lê o host da consulta ("?host=", "?hostaddr=") e, sem host nenhum, do
    # PGHOST/PGHOSTADDR; o serviço ("?service=", PGSERVICE) esconde o host num arquivo, então
    # não dá para conferir. Todo host que aparecer tem de ser desta máquina; o socket (caminho
    # absoluto) é.
    if _da_consulta(partes, "service"):
        return HOST_NAO_PERMITIDO
    hosts = _da_consulta(partes, "host", "hostaddr") + _hosts_da_rede(partes.netloc)
    if not hosts:
        if ambiente.get("PGSERVICE"):
            return HOST_NAO_PERMITIDO
        hosts = [
            h.lower()
            for nome in ("PGHOST", "PGHOSTADDR")
            for h in ambiente.get(nome, "").split(",")
            if h
        ]
    return _so_desta_maquina([h for h in hosts if not h.startswith("/")])


def _redis(url: str, _ambiente: Mapping[str, str]) -> str | None:
    partes = _lida(url)
    if partes.scheme == "rediss":
        return HOST_NAO_PERMITIDO
    if partes.scheme not in {"redis", "unix"}:
        return URL_INVALIDA
    # O redis-py lê o host da consulta ("redis:///0?host=...") quando a URL não traz um: todo
    # host que aparecer tem de ser desta máquina. Sem host nenhum, é localhost (ou o socket).
    hosts = _da_consulta(partes, "host")
    if partes.scheme == "redis":
        hosts += _hosts_da_rede(partes.netloc)
    return _so_desta_maquina(hosts)


_REGRAS: dict[str, Callable[[str, Mapping[str, str]], str | None]] = {
    "TEST_NEO4J_URI": _neo4j,
    "TEST_POSTGRES_URL": _postgres,
    "TEST_REDIS_URL": _redis,
}


def _motivo(nome: str, valor: str, ambiente: Mapping[str, str]) -> str | None:
    # Com espaço nas pontas (ou só espaço), a fixture leria outro valor que a recusa: não se lê.
    if valor != valor.strip() or not valor.strip():
        return URL_INVALIDA
    try:
        return _REGRAS[nome](valor, ambiente)
    except Exception:  # qualquer erro de leitura: a exceção pode trazer a URL, só o motivo sai
        return URL_INVALIDA


def servicos_de_fora(ambiente: Mapping[str, str]) -> list[tuple[str, str]]:
    """(nome, motivo) de cada variável `TEST_*` definida que não aponta para esta máquina. A
    variável vazia vale como ausente: os testes sobem contêineres próprios."""
    recusas = []
    for nome in _REGRAS:
        valor = ambiente.get(nome, "")
        if valor and (motivo := _motivo(nome, valor, ambiente)) is not None:
            recusas.append((nome, motivo))
    return recusas


def mensagem_de_recusa(recusas: list[tuple[str, str]]) -> str:
    """Só os nomes das variáveis e os motivos: nada da URL."""
    itens = ", ".join(f"{nome} ({motivo})" for nome, motivo in recusas)
    return (
        f"testes de integração parados: {itens}. Os testes gravam e apagam dados, e cada "
        "TEST_* só pode apontar para esta máquina (localhost, 127.0.0.1 ou ::1). Sem a variável, "
        "eles sobem contêineres próprios (docs/infra.md, #289)."
    )
