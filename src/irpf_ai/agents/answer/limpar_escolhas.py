"""Apaga do cache do gateway as escolhas guardadas da rota vetorial (ADR 0002, seção 5a, item 10).

Só para quem opera o ambiente: roda dentro do contêiner da `api`, e a próxima pergunta já é lida de
novo, sem reiniciar nada.

```bash
railway ssh -e development -s api -- python -m irpf_ai.agents.answer.limpar_escolhas --todas
```

`--pergunta "Onde vejo os DARFs que já paguei?"` apaga só as leituras dessa pergunta, escrita como na
conversa. `--trecho Dispositivo:rfb:perguntao-2026:q067` (o id que aparece na citação) apaga só as
leituras em que o modelo leu esse texto. Com os dois, só as dessa pergunta que leram esse texto.
"""

import argparse
import asyncio
import sys
from collections.abc import Sequence

from redis.exceptions import RedisError

from irpf_ai.agents.answer.routes.tools import plural
from irpf_ai.agents.answer.routes.vetorial import GRUPO_NO_CACHE, marcas
from irpf_ai.core.config import Settings, get_settings
from irpf_ai.core.security import pseudonimizar_texto
from irpf_ai.llm import RedisLLMCache
from irpf_ai.pipelines.embeddings import TextoComCpfError, pergunta_segura

NADA = (
    "Confira a pergunta, que tem de ser igual à da conversa, com a mesma pontuação, e o trecho, que "
    "é o id da citação (Dispositivo:...).\n"
)


async def limpar(settings: Settings, *, pergunta: str | None, trecho: str | None) -> int:
    """Quantas leituras saíram. Sem pergunta e sem trecho, saem todas."""
    if pergunta is not None:
        # Como o modelo leu: com o pseudônimo no lugar do CPF.
        chave = settings.pseudonimo_key
        pergunta = pergunta_segura(pergunta, lambda texto: pseudonimizar_texto(texto, chave))
    refs = [] if trecho is None else [f"Dispositivo:{trecho.strip().removeprefix('Dispositivo:')}"]
    cache = RedisLLMCache.from_url(settings.redis_url.get_secret_value())
    try:
        return await cache.purge(GRUPO_NO_CACHE, marcas(pergunta, refs))
    finally:
        await cache.aclose()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m irpf_ai.agents.answer.limpar_escolhas",
        description="Apaga as escolhas de texto guardadas da rota vetorial.",
    )
    parser.add_argument("--todas", action="store_true", help="todas as leituras guardadas")
    parser.add_argument("--pergunta", help="só as desta pergunta, escrita como na conversa")
    parser.add_argument("--trecho", help="só as que leram este texto (o id da citação)")
    args = parser.parse_args(argv)
    filtros = [x for x in (args.pergunta, args.trecho) if x is not None]
    # Filtro em branco é engano (uma variável vazia no shell), e não um pedido para apagar tudo.
    if args.todas == bool(filtros) or not all(x.strip() for x in filtros):
        parser.error("use --todas, ou --pergunta e --trecho (um ou os dois), nunca em branco")
    try:
        n = asyncio.run(limpar(get_settings(), pergunta=args.pergunta, trecho=args.trecho))
    except TextoComCpfError as exc:
        parser.error(str(exc))
    except (RedisError, OSError) as exc:
        sys.stderr.write(f"não consegui falar com o Redis ({type(exc).__name__})\n")
        return 1
    sys.stdout.write(f"{plural(n, 'leitura apagada', 'leituras apagadas')}\n")
    if filtros and not n:
        sys.stdout.write(NADA)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
