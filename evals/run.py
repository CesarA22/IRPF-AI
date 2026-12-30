"""Roda as perguntas-ouro contra um alvo e imprime o resumo em markdown (#16).

```bash
# development: ponta a ponta no /v1/chat, de dentro do container da api (login no /v1/sessao
# com APP_USER/APP_PASSWORD do ambiente; cookie e X-CSRF-Token só em memória). O EVALS_TOKEN
# do ambiente vai no X-Evals-Token e libera o `done` completo (#137): sem ele, o `done` sai no
# perfil público, sem consultas, custo nem versões, e cada caso vira erro do alvo
railway ssh -e development -s api -- sh -c "cd /app && python -m evals.run --alvo http --url http://127.0.0.1:$PORT"
# de fora: a URL vem de EVALS_BASE_URL (ou --url) e o ambiente de APP_ENV (ou --ambiente);
# gravando as respostas para o modo offline
railway run -e development -s api -- uv run python -m evals.run --alvo http \\
    --gravar-respostas evals/respostas/demo.json
# offline (CI): app em processo reproduzindo as respostas gravadas; o gabarito só pontua
uv run python -m evals.run --alvo offline
```

Os resultados por caso vão em JSON para `evals/resultados/` (fora do git). Com
`--gravar-no-banco`, a rodada e os casos vão também para o Postgres (`eval_run`/`eval_case`,
banco do `DATABASE_URL` do ambiente), numa transação só.

O endereço do deploy NUNCA é gravado nem impresso (o repo é público): a gravação e o cabeçalho
do resumo levam só o nome do ambiente.
"""

import argparse
import contextlib
import io
import json
import logging
import os
import sys
from collections.abc import Sequence
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

import httpx

from evals.alvos import (
    ERRO_PERFIL_PUBLICO,
    Alvo,
    AlvoHttp,
    carregar_respostas,
    cliente_offline,
    entrar,
    excluir_conversas,
    gravar_respostas,
    nome_de_ambiente,
)
from evals.avaliar import Avaliacao, Resumo, avaliar, markdown, resumir
from evals.banco import gravar_no_banco, registro_da_rodada
from evals.casos import PASTA_GOLDEN, Caso, carregar
from irpf_ai.api.perfil_publico import EVALS_TOKEN_HEADER
from irpf_ai.core.config import Settings, get_settings

SAIDA_PADRAO = Path(__file__).with_name("resultados")
RESPOSTAS_PADRAO = Path(__file__).with_name("respostas") / "demo.json"

# Config mínima para o modo offline: nada conecta (agente e memória são de mentira).
_ENV_OFFLINE = {
    "app_env": "test", "neo4j_uri": "bolt://localhost:7687", "neo4j_username": "neo4j",
    "neo4j_password": "offline", "redis_url": "redis://localhost:6379/0",
    "database_url": "postgresql://offline:offline@localhost:5432/offline",
    "pseudonimo_key": "chave-offline-dos-evals-com-32-caracteres",
    "openai_api_key": None,  # vence o ambiente: o offline nunca fala com a OpenAI
    "ano_calendario_padrao": 2025,
}  # fmt: skip


def rodar(alvo: Alvo, casos: Sequence[Caso]) -> tuple[Resumo, list[Avaliacao]]:
    avaliacoes = [avaliar(caso, alvo.perguntar(caso.pergunta)) for caso in casos]
    return resumir(avaliacoes), avaliacoes


def _url(argumento: str | None) -> str:
    """Base do deploy, lida na hora e só em memória: `--url`, `EVALS_BASE_URL` ou o domínio
    público do Railway. O domínio muda: no Railway, `EVALS_BASE_URL` deve ser referência a
    `RAILWAY_PUBLIC_DOMAIN`, nunca um endereço copiado."""
    if argumento:
        return argumento.rstrip("/")
    if url := os.environ.get("EVALS_BASE_URL"):
        return url.rstrip("/")
    if dominio := os.environ.get("RAILWAY_PUBLIC_DOMAIN"):
        return f"https://{dominio}"
    msg = "informe --url ou EVALS_BASE_URL (ou rode com `railway run -e <ambiente> -s api`)"
    raise SystemExit(msg)


def _settings_do_banco(alvo: str) -> Settings:
    """No alvo http (dentro do container) o ambiente da API está completo. No offline basta o
    Postgres (DATABASE_URL e, opcional, POSTGRES_SCHEMA); o resto vem do ambiente fixo offline."""
    if alvo == "http":
        return get_settings()
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("--gravar-no-banco precisa de DATABASE_URL")
    extra = {"database_url": url}
    if schema := os.environ.get("POSTGRES_SCHEMA"):
        extra["postgres_schema"] = schema
    return Settings(_env_file=None, **{**_ENV_OFFLINE, **extra})  # type: ignore[arg-type]


def _credenciais() -> tuple[str, str]:
    """Usuário e senha do app (APP_USER/APP_PASSWORD, variáveis do Railway); só em memória."""
    usuario, senha = os.environ.get("APP_USER"), os.environ.get("APP_PASSWORD")
    if not usuario or not senha:
        raise SystemExit("defina APP_USER e APP_PASSWORD (variáveis do ambiente) para o login")
    return usuario, senha


def _token_dos_evals() -> str:
    """EVALS_TOKEN (variável do Railway na api), só em memória: libera o `done` completo."""
    token = os.environ.get("EVALS_TOKEN")
    if not token:
        raise SystemExit("defina EVALS_TOKEN (variável da api no ambiente) para o done completo")
    return token


def _ambiente(argumento: str | None) -> str:
    """Nome do ambiente avaliado (`--ambiente` ou `APP_ENV`): o que se grava e se imprime."""
    ambiente = argumento or os.environ.get("APP_ENV")
    if not ambiente:
        raise SystemExit("informe --ambiente (ex.: development) ou APP_ENV")
    return nome_de_ambiente(ambiente)


def _gravar(
    saida: Path, alvo: str, versao: str, resumo: Resumo, avaliacoes: list[Avaliacao]
) -> Path:
    saida.mkdir(parents=True, exist_ok=True)
    agora = datetime.now(UTC)
    arquivo = saida / f"{agora:%Y%m%dT%H%M%SZ}-{alvo}.json"
    dados = {
        "quando": agora.isoformat(), "alvo": alvo, "golden": versao, "resumo": asdict(resumo),
        "casos": [
            {"id": a.caso.id, "acerto": a.acerto, "abstencao": a.abstencao,
             "resposta_errada": a.resposta_errada, "falhas": a.falhas,
             "latencia_ms": a.execucao.latencia_ms, "erro": a.execucao.erro,
             "request_id": a.execucao.request_id,
             "abstention_reason": a.execucao.result.abstention_reason if a.execucao.result else None,
             "confidence": a.execucao.result.confidence if a.execucao.result else None}
            for a in avaliacoes
        ],
    }  # fmt: skip
    arquivo.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")
    return arquivo


def _gravar_respostas_se_completa(
    resumo: Resumo, avaliacoes: Sequence[Avaliacao], alvo: AlvoHttp, arquivo: Path, ambiente: str
) -> None:
    """Só regrava as respostas do offline se a rodada não teve erro do alvo: uma rodada que
    recebeu o perfil público (EVALS_TOKEN diferente do da API) ou caiu no meio deixaria o
    offline sem dados. O arquivo anterior fica como estava."""
    if not resumo.erros_do_alvo:
        gravar_respostas(alvo.gravadas, arquivo, origem=ambiente)
        return
    perfil = any(a.execucao.erro == ERRO_PERFIL_PUBLICO for a in avaliacoes)
    dica = " A API mandou o done público: confira o EVALS_TOKEN do ambiente." if perfil else ""
    sys.stderr.write(f"Respostas NÃO gravadas: {resumo.erros_do_alvo} caso(s) com erro do alvo;"
                     f" {arquivo.name} fica como estava.{dica}\n")  # fmt: skip


def _logs_no_stderr() -> None:
    for handler in logging.getLogger().handlers:
        if isinstance(handler, logging.StreamHandler):
            handler.setStream(sys.stderr)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.run")
    parser.add_argument("--alvo", choices=["http", "offline"], default="http")
    parser.add_argument("--url", help="base do deploy (padrão: EVALS_BASE_URL); nunca gravada")
    parser.add_argument("--ambiente", help="nome do ambiente avaliado (padrão: APP_ENV)")
    parser.add_argument("--golden", type=Path, default=PASTA_GOLDEN)
    parser.add_argument("--saida", type=Path, default=SAIDA_PADRAO)
    parser.add_argument("--respostas", type=Path, default=RESPOSTAS_PADRAO,
                        help="respostas gravadas que o modo offline reproduz")  # fmt: skip
    parser.add_argument("--gravar-respostas", type=Path,
                        help="(http) grava as respostas reais para o modo offline")  # fmt: skip
    parser.add_argument("--timeout", type=float, default=20.0)
    parser.add_argument("--gravar-no-banco", action="store_true",
                        help="grava a rodada no Postgres do ambiente (DATABASE_URL)")  # fmt: skip
    args = parser.parse_args(argv)

    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")  # o resumo tem ✅/❌ (console cp1252)
    versao, casos = carregar(args.golden)
    if args.alvo == "offline":
        settings = Settings(_env_file=None, **_ENV_OFFLINE)  # type: ignore[arg-type]
        # A app em processo configura o logging no stdout ao ser criada; o stdout é do resumo.
        with contextlib.redirect_stdout(sys.stderr):
            cliente_app = cliente_offline(carregar_respostas(args.respostas), settings)
        _logs_no_stderr()
        with cliente_app as cliente:
            resumo, avaliacoes = rodar(AlvoHttp(cliente), casos)
        cabecalho = f"offline (respostas gravadas de {args.respostas.name})"
        ambiente = "local"
    else:
        ambiente = _ambiente(args.ambiente)
        usuario, senha = _credenciais()
        cabecalhos = {EVALS_TOKEN_HEADER: _token_dos_evals()}
        with httpx.Client(
            base_url=_url(args.url), timeout=args.timeout, headers=cabecalhos
        ) as cliente:
            entrar(cliente, usuario, senha)
            alvo = AlvoHttp(cliente)
            resumo, avaliacoes = rodar(alvo, casos)
            excluidas, restantes = excluir_conversas(cliente, alvo.conversas)
        sys.stderr.write(f"Conversas criadas pelos evals: {excluidas} excluídas"
                         + (f", {restantes} não excluídas\n" if restantes else "\n"))  # fmt: skip
        if args.gravar_respostas:
            _gravar_respostas_se_completa(resumo, avaliacoes, alvo, args.gravar_respostas, ambiente)
        cabecalho = ambiente
    arquivo = _gravar(args.saida, args.alvo, versao, resumo, avaliacoes)
    sys.stdout.write(markdown(resumo, avaliacoes, cabecalho=f"{cabecalho} · golden {versao}"))
    sys.stdout.write(f"\nResultados por caso: {arquivo}\n")
    if args.gravar_no_banco:
        registro = registro_da_rodada(
            alvo=args.alvo, ambiente=ambiente, golden=versao, resumo=resumo, avaliacoes=avaliacoes
        )
        run_id = gravar_no_banco(_settings_do_banco(args.alvo), registro)
        sys.stdout.write(f"Rodada gravada no Postgres: eval_run.id={run_id}\n")
    return 0 if resumo.acertos == resumo.total else 1


if __name__ == "__main__":
    raise SystemExit(main())
