"""Os serviços dos testes de integração: só desta máquina (#289).

Os testes gravam e apagam no Neo4j, no Postgres e no Redis que as variáveis `TEST_*` apontam. Uma
delas apontando para development, staging ou o Aura de production apagaria dados de verdade. Por
isso a sessão de testes nem começa se uma delas não for desta máquina: localhost, 127.0.0.1 ou
::1, como no CI (`services` do GitHub Actions). Sem elas, os testes sobem contêineres próprios
(testcontainers), que não passam por essas variáveis. A recusa nunca repete a URL, que pode ter
senha.
"""

from collections.abc import Mapping
from urllib.parse import parse_qs, urlsplit

DESTA_MAQUINA = frozenset({"localhost", "127.0.0.1", "::1"})
# Com TLS (+s, +ssc) é o Aura ou um servidor remoto: nunca um serviço de teste local.
_ESQUEMAS_NEO4J = frozenset({"bolt", "neo4j"})
_ESQUEMAS_POSTGRES = frozenset({"postgres", "postgresql"})
_ESQUEMAS_REDIS = frozenset({"redis", "unix"})


def _hosts_da_rede(netloc: str) -> list[str]:
    """Os hosts da parte de rede da URL, também a lista do libpq ("h1:5432,h2:5432")."""
    rede = netloc.rpartition("@")[2]
    hosts = []
    for item in rede.split(","):
        if item.startswith("["):
            hosts.append(item[1 : item.find("]")] if "]" in item else item)
        else:
            hosts.append(item.partition(":")[0])
    return [h.lower() for h in hosts if h]


def _local(host: str) -> bool:
    return host in DESTA_MAQUINA


def _da_consulta(query: str, *chaves: str) -> list[str]:
    """Os valores (também em lista separada por vírgula) das chaves da consulta da URL."""
    valores = parse_qs(query)
    return [h.lower() for c in chaves for v in valores.get(c, []) for h in v.split(",") if h]


def _neo4j_de_fora(uri: str, _ambiente: Mapping[str, str]) -> bool:
    partes = urlsplit(uri)
    hosts = _hosts_da_rede(partes.netloc)
    return partes.scheme not in _ESQUEMAS_NEO4J or not hosts or not all(map(_local, hosts))


def _postgres_de_fora(url: str, ambiente: Mapping[str, str]) -> bool:
    partes = urlsplit(url)
    if partes.scheme.partition("+")[0] not in _ESQUEMAS_POSTGRES:
        return True
    # O libpq também lê o host da consulta ("?host=", "?hostaddr=") e, sem host nenhum, do
    # PGHOST/PGHOSTADDR; o serviço ("?service=", PGSERVICE) esconde o host num arquivo, então
    # não dá para conferir. Todo host que aparecer tem de ser desta máquina; o socket (caminho
    # absoluto) é.
    hosts = _da_consulta(partes.query, "host", "hostaddr") + _hosts_da_rede(partes.netloc)
    if not hosts:
        if ambiente.get("PGSERVICE"):
            return True
        hosts = [
            h.lower()
            for nome in ("PGHOST", "PGHOSTADDR")
            for h in ambiente.get(nome, "").split(",")
            if h
        ]
    if _da_consulta(partes.query, "service"):
        return True
    return not all(h.startswith("/") or _local(h) for h in hosts)


def _redis_de_fora(url: str, _ambiente: Mapping[str, str]) -> bool:
    partes = urlsplit(url)
    if partes.scheme not in _ESQUEMAS_REDIS:
        return True  # rediss (TLS) é o de um servidor remoto
    # O redis-py lê o host da consulta ("redis:///0?host=...") quando a URL não traz um: todo
    # host que aparecer tem de ser desta máquina. Sem host nenhum, é localhost (ou o socket).
    hosts = _da_consulta(partes.query, "host")
    if partes.scheme == "redis":
        hosts += _hosts_da_rede(partes.netloc)
    return not all(map(_local, hosts))


_REGRAS = {
    "TEST_NEO4J_URI": _neo4j_de_fora,
    "TEST_POSTGRES_URL": _postgres_de_fora,
    "TEST_REDIS_URL": _redis_de_fora,
}


def servicos_de_fora(ambiente: Mapping[str, str]) -> list[str]:
    """Os nomes das variáveis `TEST_*` definidas que não apontam para esta máquina."""
    return [
        nome
        for nome, de_fora in _REGRAS.items()
        if (valor := ambiente.get(nome, "").strip()) and de_fora(valor, ambiente)
    ]


def mensagem_de_recusa(nomes: list[str]) -> str:
    verbo = "não aponta" if len(nomes) == 1 else "não apontam"
    return (
        f"{', '.join(nomes)} {verbo} para esta máquina, e os testes de integração gravam e apagam "
        "dados. Use localhost, 127.0.0.1 ou ::1, ou tire a variável para os testes subirem "
        "contêineres próprios (docs/infra.md, #289)."
    )
