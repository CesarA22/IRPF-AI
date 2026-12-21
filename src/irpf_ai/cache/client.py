"""Cliente Redis async: um pool por processo, com timeouts explícitos."""

from redis.asyncio import Redis

from irpf_ai.core.config import Settings


def create_redis(settings: Settings) -> Redis:
    """Cria o cliente (o pool só conecta no primeiro comando). Feche com `await aclose()`."""
    return Redis.from_url(
        settings.redis_url.get_secret_value(),
        socket_connect_timeout=settings.redis_socket_timeout_s,
        socket_timeout=settings.redis_socket_timeout_s,
        max_connections=settings.redis_max_connections,
        # Conexões ociosas são testadas antes do uso (o proxy do Railway derruba ociosas).
        health_check_interval=30,
        decode_responses=False,
    )
