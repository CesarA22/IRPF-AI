"""CLI dos pipelines de conhecimento: ``uv run python -m irpf_ai.pipelines <etapa> --env development``."""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import os
import sys
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

import structlog
from pydantic import ValidationError

from irpf_ai.core.config import get_settings
from irpf_ai.core.security import pseudonimizar_cpf
from irpf_ai.llm import (
    LLMConfigError,
    LLMGateway,
    LLMQuotaError,
    PromptRef,
    UsageTracker,
    get_gateway,
    load_prompt,
    track_usage,
)
from irpf_ai.pipelines import fundamenta, legislacao
from irpf_ai.pipelines.carga import executar_no_railway
from irpf_ai.pipelines.coleta.crawler import BuscadorEducado, Escopo, coletar, novo_cliente
from irpf_ai.pipelines.comum import (
    Unidade,
    agora,
    escrever_jsonl,
    hoje,
    ler_jsonl,
    sha256_bytes,
    ultimo_snapshot,
)
from irpf_ai.pipelines.config import CAMINHO_PADRAO, carregar_config
from irpf_ai.pipelines.declaracao import carga as carga_declaracao
from irpf_ai.pipelines.declaracao import parser as declaracao
from irpf_ai.pipelines.extracao.receita import ARQUIVO_UNIDADES, extrair_receita
from irpf_ai.pipelines.extracao.treinamento import (
    PROMPT_VISAO,
    CacheLeituras,
    ConfigTreinamento,
    RelatorioTreinamento,
    extrair_treinamento,
    localizar_arquivo,
)
from irpf_ai.pipelines.manifesto import (
    carregar_manifesto,
    gerar_manifesto,
    resumo,
    salvar_manifesto,
)
from irpf_ai.pipelines.normativo import TAMANHO_ALVO, planos_unidades, validar_alvo
from irpf_ai.pipelines.relatorio import markdown, plano_relatorio
from irpf_ai.pipelines.seed import (
    DIR_PADRAO,
    PRIVADO_PADRAO,
    carregar_pastas,
    carregar_seed,
    plano_seed,
)
from irpf_ai.pipelines.sinteticos import (
    GABARITO_PADRAO,
    SPEC_PADRAO,
    carregar_spec,
    gabarito_yaml,
    gerar,
    plano_sintetico,
)

log = structlog.get_logger(__name__)


def _parser() -> argparse.ArgumentParser:
    # Opções comuns valem depois da etapa: `<etapa> --env development`.
    comum = argparse.ArgumentParser(add_help=False)
    comum.add_argument(
        "--env", choices=["development", "staging", "production"], default="development"
    )
    comum.add_argument("--data-dir", type=Path, default=Path("data"))
    comum.add_argument("--config", type=Path, default=CAMINHO_PADRAO)
    p = argparse.ArgumentParser(
        prog="irpf_ai.pipelines", description="Pipelines de carga do grafo de conhecimento"
    )
    sub = p.add_subparsers(dest="etapa", required=True)

    c = sub.add_parser(
        "coleta", parents=[comum], help="baixa as páginas públicas da Receita e o Perguntão"
    )
    c.add_argument("--max-paginas", type=int, default=None)
    c.add_argument("--sem-perguntao", action="store_true")
    c.add_argument(
        "--forcar", action="store_true", help="busca de novo o que já está no snapshot de hoje"
    )

    e = sub.add_parser(
        "extracao",
        parents=[comum],
        help="gera unidades com proveniência a partir dos snapshots e do treinamento",
    )
    e.add_argument("--fonte", choices=["receita", "treinamento", "todas"], default="todas")
    e.add_argument(
        "--snapshot",
        help="diretório do snapshot, ex.: 2026-12-21 ou 2026-12-21-amostra (padrão: o completo mais recente)",
    )
    e.add_argument("--knowledge-dir", type=Path, default=os.environ.get("KNOWLEDGE_DIR"))
    e.add_argument(
        "--sem-visao",
        action="store_true",
        help="não chama o modelo de visão (slides ficam pendentes)",
    )

    s = sub.add_parser(
        "sinteticos",
        parents=[comum],
        help="gera os dossiês sintéticos do Grafo 2 (plano + gabarito); --carregar grava no --env",
    )
    s.add_argument("--spec", type=Path, default=SPEC_PADRAO)
    s.add_argument("--gabarito", type=Path, default=GABARITO_PADRAO)
    s.add_argument(
        "--carregar",
        action="store_true",
        help="executa o plano no Neo4j do --env pelo container da api (sem isto: dry-run)",
    )

    m = sub.add_parser(
        "manifesto",
        parents=[comum],
        help="lista a pasta de conhecimento e o que está pendente de carga",
    )
    # str, não Path: Path("") vira "." e varreria o diretório atual.
    m.add_argument("--knowledge-dir", default=os.environ.get("KNOWLEDGE_DIR"))
    m.add_argument("--resumo", action="store_true", help="saída em texto para leitura rápida")

    sd = sub.add_parser(
        "seed",
        parents=[comum],
        help="núcleo manual do Grafo 1 (origem=manual, status=aprovado); --carregar grava no --env",
    )
    sd.add_argument("--seed-dir", type=Path, default=DIR_PADRAO)
    sd.add_argument("--privado", type=Path, default=PRIVADO_PADRAO, help="pastas 5.x (gitignored)")
    sd.add_argument("--carregar", action="store_true", help="executa no Neo4j do --env")

    cg = sub.add_parser(
        "carga",
        parents=[comum],
        help="Dispositivo e Trecho do Grafo 1 a partir das unidades extraídas (rode o seed antes)",
    )
    cg.add_argument("--fonte", choices=["receita", "treinamento", "todas"], default="todas")
    cg.add_argument("--tamanho-chunk", type=_tamanho_chunk, default=TAMANHO_ALVO)
    cg.add_argument("--carregar", action="store_true", help="executa no Neo4j do --env")

    fd = sub.add_parser(
        "fundamenta",
        parents=[comum],
        help="FUNDAMENTA manual (proposto, curador=garimpo); --carregar grava; --aprovacao gera o MD",
    )
    fd.add_argument("--arquivo", type=Path, default=fundamenta.ARQUIVO_PADRAO)
    fd.add_argument("--carregar", action="store_true", help="executa no Neo4j do --env")
    fd.add_argument(
        "--aprovacao", action="store_true", help="markdown de aprovação gerado do grafo do --env"
    )

    dc = sub.add_parser(
        "declaracoes",
        parents=[comum],
        help="lê PDFs da Declaração de Ajuste Anual (sem LLM), valida pelos totais e, com "
        "--plano/--carregar, leva as 'ok' ao Grafo 2",
    )
    dc.add_argument("--pasta", type=Path, required=True)
    dc.add_argument(
        "--sinteticas",
        action="store_true",
        help="PDFs sintéticos do #11: pessoas pelo id sintético; CPF fora da especificação aborta",
    )
    dc.add_argument(
        "--gerar",
        action="store_true",
        help="(com --sinteticas) grava na --pasta a declaração anterior de cada dossiê sintético",
    )
    dc.add_argument("--spec", type=Path, default=SPEC_PADRAO)
    dc.add_argument(
        "--plano",
        action="store_true",
        help="lê o dossiê em análise no grafo (só leitura), mapeia e valida; grava o plano",
    )
    dc.add_argument("--carregar", action="store_true", help="executa no Neo4j do --env")

    lx = sub.add_parser(
        "legislacao",
        parents=[comum],
        help="leis compiladas salvas em <KNOWLEDGE_DIR>/legislacao → Grafo 1 (sem LLM)",
    )
    lx.add_argument("--knowledge-dir", default=os.environ.get("KNOWLEDGE_DIR"))
    lx.add_argument("--carregar", action="store_true", help="executa no Neo4j do --env")

    ec = sub.add_parser(
        "ecac-sinteticos",
        parents=[comum],
        help="consultas SINTÉTICAS do e-CAC dos SINT-CT e gabarito do Verificador (#132)",
    )
    ec.add_argument("--carregar", action="store_true", help="executa no Neo4j do --env")
    ec.add_argument("--gabarito", type=Path, default=None, help="padrão: data/seed/sinteticos/")

    ea = sub.add_parser(
        "extrator-avaliar",
        parents=[comum],
        help="mede o Extrator (#91) em documentos SINTÉTICOS com gabarito; não toca banco",
    )
    ea.add_argument("--n", type=_positivo, default=30, help="documentos limpos por tipo (≥ 1)")
    ea.add_argument("--semente", type=int, default=7)
    ea.add_argument("--ano", type=int, default=2025)
    ea.add_argument("--saida", type=Path, default=None, help="padrão: data/cache/")

    em = sub.add_parser(
        "embeddings",
        parents=[comum],
        help="vetoriza Trecho, TipoDocumento e TipoItem do Grafo 1 (#10); sem --carregar só estima",
    )
    em.add_argument("--carregar", action="store_true", help="vetoriza e grava no --env")
    em.add_argument("--pergunta", default=None, help="pergunta do teste da rota vetorial")
    em.add_argument("--lote", type=_positivo, default=None, help="nós por plano de gravação")

    rl = sub.add_parser(
        "relatorio", parents=[comum], help="relatório de qualidade (markdown) do grafo do --env"
    )
    rl.add_argument(
        "--saida", type=Path, default=None, help="padrão: data/cache/relatorio-<env>.md"
    )
    return p


def _etapa_fundamenta(args: argparse.Namespace) -> dict[str, Any]:
    if args.carregar and args.env == "production":
        raise SystemExit("production não recebe carga direta: só a promovida pelo Farol")
    curadoria = fundamenta.carregar(args.arquivo)
    plano = fundamenta.plano_fundamenta(curadoria, args.env)
    saida: dict[str, Any] = {
        "versao_carga": plano["versao_carga"],
        "vinculos": len(curadoria.vinculos),
        "verificacoes": len({v.verificacao for v in curadoria.vinculos}),
        "carregado": False,
    }
    if args.carregar:
        saida["carga"] = executar_no_railway(plano, args.env)
        saida["carregado"] = True
    if args.aprovacao:
        linhas = executar_no_railway(fundamenta.plano_consulta(args.env), args.env)["resultados"]
        destino = args.data_dir / "cache" / f"fundamenta-aprovacao-{args.env}.md"
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text(
            fundamenta.markdown_aprovacao(linhas["fundamenta"], args.env, agora()), encoding="utf-8"
        )
        saida["aprovacao"] = str(destino)
    return saida


def _etapa_declaracoes(args: argparse.Namespace) -> dict[str, Any]:
    """Calibração do parser (#18): por arquivo, só status, contagens e divergências.

    Arquivos identificados pelo sha256 (nome pode trazer dado pessoal); nada de CPF, nome ou
    texto da declaração na saída.
    """
    if args.carregar and args.env == "production":
        raise SystemExit("production não recebe carga direta: só a promovida pelo Farol")
    if args.gerar:
        if not args.sinteticas:
            raise SystemExit("--gerar só com --sinteticas")
        _gerar_declaracoes_sinteticas(args.spec, args.pasta)
    if not args.pasta.is_dir():
        raise SystemExit("pasta de declarações inexistente")  # o caminho pode trazer PII
    mapeamento = carga_declaracao.carregar_mapeamento()
    sinteticos = (
        carga_declaracao.ids_sinteticos(carregar_spec(args.spec)) if args.sinteticas else None
    )
    pseudonimizar = _pseudonimizador(args.env) if args.plano or args.carregar else None
    resultados: list[dict[str, Any]] = []
    for n, arquivo in enumerate(sorted(args.pasta.glob("*.pdf")), start=1):
        try:
            dados = arquivo.read_bytes()
        except OSError as e:
            resultados.append(
                {"arquivo": f"#{n}", "status": "erro_leitura", "erro": type(e).__name__}
            )
            continue
        try:
            d = declaracao.extrair(dados)
        except Exception as e:  # PDF corrompido etc.: só o tipo, nunca a mensagem
            resultados.append(
                {
                    "arquivo_sha256": sha256_bytes(dados)[:16],
                    "status": "erro_leitura",
                    "erro": type(e).__name__,
                }
            )
            continue
        resultados.append(
            {
                "arquivo_sha256": sha256_bytes(dados)[:16],
                "status": d.status,
                "exercicio": d.exercicio,
                "ano_calendario": d.ano_calendario,
                "itens": {
                    "dependentes": len(d.dependentes),
                    "rendimentos_pj": len(d.rendimentos_pj),
                    "pagamentos": len(d.pagamentos),
                    "bens": len(d.bens),
                    "dividas": len(d.dividas),
                },
                "divergencias": d.divergencias,
                "paginas_sem_texto": d.paginas_sem_texto,
            }
        )
        if pseudonimizar is not None:
            resultados[-1]["carga"] = _carregar_declaracao(
                args, d, dados, pseudonimizar, mapeamento, sinteticos
            )
    status = Counter(r["status"] for r in resultados)
    return {"declaracoes": len(resultados), "por_status": dict(status), "resultados": resultados}


def _etapa_legislacao(args: argparse.Namespace) -> dict[str, Any]:
    if args.carregar and args.env == "production":
        raise SystemExit("production não recebe carga direta: só a promovida pelo Farol")
    pasta = _raiz_conhecimento(args.knowledge_dir) / "legislacao"
    if not pasta.is_dir():
        raise SystemExit("pasta legislacao/ ausente na pasta de conhecimento")
    cfg = legislacao.carregar_config()
    try:
        # Carga parcial (ADR 0005): carrega as leis presentes; a varredura não toca as ausentes.
        leis, faltam = legislacao.ler_pasta(pasta, cfg)
    except ValueError as e:
        raise SystemExit(f"legislação não carregada: {e}") from None
    if not leis:
        raise SystemExit(f"nenhuma lei encontrada; faltam: {faltam}")
    plano = legislacao.plano_legislacao(leis, args.env)
    saida: dict[str, Any] = {
        "versao_carga": plano["versao_carga"],
        "leis": {
            lei.numero: {
                "urn": lei.urn,
                "dispositivos": len(lei.dispositivos),
                "por_situacao": dict(Counter(d["situacao"] for d in lei.dispositivos)),
            }
            for lei in leis
        },
        "faltam": faltam,
        "carregado": False,
    }
    if args.carregar:
        saida["carga"] = executar_no_railway(plano, args.env)
        saida["carregado"] = True
    return saida


def _gerar_declaracoes_sinteticas(spec: Path, pasta: Path) -> None:
    from irpf_ai.pipelines.declaracao.sintetica import de_spec  # reportlab: só em dev

    pasta.mkdir(parents=True, exist_ok=True)
    for dossie, dec in de_spec(carregar_spec(spec)).items():
        (pasta / f"{dossie}-anterior.pdf").write_bytes(dec.pdf())


def _carregar_declaracao(
    args: argparse.Namespace,
    d: declaracao.DeclaracaoExtraida,
    pdf: bytes,
    pseudonimizar: Callable[[str], str],
    mapeamento: carga_declaracao.Mapeamento,
    sinteticos: dict[str, str] | None,
) -> dict[str, Any]:
    """Só 'ok' vai ao grafo, no dossiê em análise do titular (lido do grafo, só leitura);
    recusa explicada sem CPF, nome ou valor."""
    pdf_hash = sha256_bytes(pdf)
    try:
        if d.status != "ok" or d.cpf is None or d.ano_calendario is None:
            raise carga_declaracao.NaoCarregavelError(
                f"status {d.status}: só declaração 'ok' carrega"
            )
        titular = carga_declaracao.chave_titular(d.cpf, pseudonimizar, sinteticos)
        consulta = carga_declaracao.consulta_alvo(
            titular, d.ano_calendario + 1, sintetico=sinteticos is not None
        )
        lido = executar_no_railway({"ambiente": args.env, **consulta}, args.env)
        alvo = carga_declaracao.alvo_da_consulta(lido["resultados"]["alvo"])
        m = carga_declaracao.mapear(
            d,
            pdf_hash,
            mapeamento=mapeamento,
            alvo=alvo,
            titular=titular,
            sintetico=sinteticos is not None,
        )
    except carga_declaracao.NaoCarregavelError as e:
        return {"carregado": False, "recusa": str(e)}
    plano = carga_declaracao.plano_declaracao(m, args.env)
    destino = args.data_dir / "cache" / f"plano-declaracao-{pdf_hash[:16]}-{args.env}.json"
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(json.dumps(plano, ensure_ascii=False), encoding="utf-8")
    saida: dict[str, Any] = {
        "dossie": m.dossie,
        "versao_carga": m.versao_carga,
        "documento": m.documento[:16],
        "itens_casados": m.itens_casados,
        "itens_novos": m.itens_novos,
        "saldos": len(m.saldos),
        "relacoes": dict(sorted(Counter(r.tipo for r in m.rels).items())),
        "itens_sem_tipo": m.itens_sem_tipo,
        "plano": str(destino),
        "carregado": False,
    }
    if args.carregar:
        saida["resultado"] = executar_no_railway(plano, args.env)
        saida["carregado"] = True
    return saida


def _etapa_ecac_sinteticos(args: argparse.Namespace) -> dict[str, Any]:
    """Consultas do e-CAC dos SINT-CT pelo caminho do Extrator (ADR 0010). O gabarito não
    depende da chave; os planos, sim (pseudônimos do ambiente)."""
    from irpf_ai.core.security import pseudonimizar_texto
    from irpf_ai.pipelines import ecac_sinteticos as ecac

    if args.carregar and args.env == "production":
        raise SystemExit("production não recebe carga direta: só a promovida pelo Farol")
    spec, casos = carregar_spec(SPEC_PADRAO), ecac.carregar_ecac()
    consultas = ecac.gerar_consultas(spec, casos)
    destino = args.gabarito or ecac.GABARITO_ECAC
    destino.write_text(
        ecac.gabarito_yaml(ecac.gabarito(consultas, casos)), encoding="utf-8", newline="\n"
    )
    saida: dict[str, Any] = {"consultas": len(consultas), "gabarito": str(destino),
                             "carregado": False}  # fmt: skip
    if args.carregar:
        chave = _pseudonimizador(args.env)
        settings = get_settings()
        planos, feitas = ecac.planos_ecac(
            spec, casos, args.env,
            pseudonimizar_texto=lambda t: pseudonimizar_texto(t, settings.pseudonimo_key),
            pseudonimizar_cpf=chave,
        )  # fmt: skip
        saida["extracoes"] = dict(Counter(ext.status for _, ext, _ in feitas))
        saida["cargas"] = [executar_no_railway(p, args.env)["contadores"] for p in planos]
        saida["carregado"] = True
    return saida


def _etapa_extrator_avaliar(args: argparse.Namespace) -> dict[str, Any]:
    """Acerto por campo do Extrator sobre documentos sintéticos (gerados em memória)."""
    from irpf_ai.pipelines import avaliacao_extrator  # pdfplumber e reportlab: só em dev
    from irpf_ai.pipelines.documentos_sinteticos import lote

    resultado = avaliacao_extrator.avaliar(lote(args.n, args.semente, args.ano))
    destino = args.saida or args.data_dir / "cache" / "avaliacao-extrator.md"
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(
        avaliacao_extrator.markdown(resultado, args.n, args.semente), encoding="utf-8"
    )
    return {**resultado.resumo(), "relatorio": str(destino)}


def _etapa_embeddings(args: argparse.Namespace) -> dict[str, Any]:
    """Embeddings do Grafo 1 (#10 parte 2). Sem ``--carregar``: lê o grafo, conta e estima os
    tokens e o custo, SEM chamar o provedor. Com ``--carregar``: vetoriza tudo, grava em lotes
    e testa a rota vetorial com uma pergunta."""
    from irpf_ai.core.security import pseudonimizar_texto
    from irpf_ai.llm.errors import LLMEmbeddingDimensionError, LLMError
    from irpf_ai.llm.gateway import get_gateway
    from irpf_ai.llm.usage import estimate_cost
    from irpf_ai.pipelines import embeddings

    if args.carregar and args.env == "production":
        raise SystemExit("production não recebe carga direta: só a promovida pelo Farol")
    settings = get_settings()
    if settings.app_env != args.env:  # a chave e o modelo são do ambiente das variáveis
        raise SystemExit(
            f"variáveis de {settings.app_env!r}, destino {args.env!r}: rode com"
            f" `railway run -e {args.env}`"
        )
    modelo = settings.openai_embedding_model
    if not modelo or settings.pseudonimo_key is None:
        raise SystemExit("OPENAI_EMBEDDING_MODEL/PSEUDONIMO_KEY ausentes: rode com `railway run`")
    dimensoes = settings.openai_embedding_dimensions
    chave = settings.pseudonimo_key

    def pseudo(texto: str) -> str:
        return pseudonimizar_texto(texto, chave)

    leitura = executar_no_railway(embeddings.plano_leitura(args.env), args.env)
    registros = leitura.get("resultados", leitura)
    try:
        embeddings.conferir_indices(registros.get("indices", []), dimensoes)
        lista, contagem = embeddings.pendentes(
            registros, modelo=modelo, dimensoes=dimensoes, pseudonimizar=pseudo
        )
        pergunta_texto = embeddings.pergunta_segura(
            args.pergunta or embeddings.PERGUNTA_PADRAO, pseudo
        )
    except (embeddings.IndiceError, embeddings.TextoComCpfError) as e:
        raise SystemExit(f"embeddings não rodou: {e}") from None
    tokens = sum(max(1, len(p.texto) // 4) for p in lista)
    saida: dict[str, Any] = {
        "modelo": modelo, "dimensoes": dimensoes, "por_label": contagem,
        "pendentes": len(lista), "tokens_estimados": tokens,
        "custo_estimado_usd": estimate_cost(settings.llm_prices, modelo, input_tokens=tokens),
        "carregado": False,
    }  # fmt: skip
    if not args.carregar:
        return saida

    async def rodar() -> tuple[Any, dict[str, Any], Any]:
        gateway = get_gateway(settings)
        try:
            pares, uso = await embeddings.vetorizar(gateway, lista, dimensoes=dimensoes)
            pergunta = await gateway.embed([pergunta_texto])
            return pares, uso, pergunta
        finally:
            await gateway.aclose()

    try:
        pares, uso, pergunta = asyncio.run(rodar())
    except embeddings.DimensaoError as e:
        raise SystemExit(
            f"embeddings não rodou: dimensão inesperada (lote {e.lote}, esperado {e.esperado},"
            f" recebido {list(e.recebido)}); nada gravado"
        ) from None
    except LLMEmbeddingDimensionError as e:  # a pergunta da rota: o gateway já diz o lote
        raise SystemExit(
            f"embeddings não rodou: dimensão inesperada na pergunta da rota (lote {e.lote},"
            f" esperado {e.esperado}, recebido {list(e.recebido)}); nada gravado"
        ) from None
    except LLMError as e:  # sem encadear: o erro do SDK pode repetir o texto enviado
        raise SystemExit(
            f"embeddings não rodou: falha do provedor ({type(e).__name__}); nada gravado"
        ) from None
    planos = embeddings.planos_gravacao(
        pares, ambiente=args.env, modelo=modelo, dimensoes=dimensoes,
        lote=args.lote or embeddings.LOTE,
    )  # fmt: skip
    totais: dict[str, int] = {}
    for p in planos:
        for k, v in executar_no_railway(p, args.env)["contadores"].items():
            totais[k] = totais.get(k, 0) + v
    rota = executar_no_railway(embeddings.plano_rota(args.env, pergunta.vectors[0]), args.env)
    saida |= {
        "carregado": True, "gravados": len(pares), "planos": len(planos), "contadores": totais,
        "uso": uso, "custo_pergunta_usd": pergunta.usage.cost_usd,
        "rota_vetorial": rota.get("resultados", rota).get("trechos", []),
    }  # fmt: skip
    return saida


def _etapa_relatorio(args: argparse.Namespace) -> dict[str, Any]:
    resultado = executar_no_railway(plano_relatorio(args.env), args.env)
    texto = markdown(resultado["resultados"], args.env, agora())
    destino = args.saida or args.data_dir / "cache" / f"relatorio-{args.env}.md"
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(texto, encoding="utf-8")
    return {"relatorio": str(destino)}


def _positivo(valor: str) -> int:
    n = int(valor)
    if n < 1:
        raise argparse.ArgumentTypeError("precisa ser 1 ou mais")
    return n


def _tamanho_chunk(valor: str) -> int:
    try:
        return validar_alvo(int(valor))
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from None


def _unidades_mais_recentes(raiz: Path) -> tuple[Path | None, list[Unidade]]:
    snapshot = ultimo_snapshot(raiz)
    arquivo = snapshot / "unidades.jsonl" if snapshot else None
    if arquivo is None or not arquivo.is_file():
        return None, []
    return arquivo, list(ler_jsonl(arquivo, Unidade))


def _etapa_carga(args: argparse.Namespace) -> dict[str, Any]:
    if args.carregar and args.env == "production":
        raise SystemExit("production não recebe carga direta: só a promovida pelo Farol")
    unidades: list[Unidade] = []
    origens: dict[str, Any] = {}
    fontes = ["receita", "treinamento"] if args.fonte == "todas" else [args.fonte]
    for fonte in fontes:
        arquivo, lidas = _unidades_mais_recentes(args.data_dir / "raw" / fonte)
        if arquivo is None:
            raise SystemExit(f"sem unidades de {fonte}: rode a extração antes")
        unidades += lidas
        origens[fonte] = {"arquivo": str(arquivo), "unidades": len(lidas)}
    planos = planos_unidades(unidades, args.env, args.tamanho_chunk)
    por_fonte: dict[str, Any] = {}
    for plano in planos:
        fonte = plano["controle"].split(":", 1)[1]
        destino = args.data_dir / "cache" / f"plano-carga-{args.env}-{fonte.replace(':', '_')}.json"
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text(json.dumps(plano, ensure_ascii=False), encoding="utf-8")
        trechos = sum(
            len(c["params"]["linhas"])
            for c in plano["comandos"]
            if "MERGE (n:Trecho" in c["cypher"]
        )
        item: dict[str, Any] = {"versao_carga": plano["versao_carga"], "trechos": trechos}
        if args.carregar:  # uma transação por fonte, cada uma com o seu CargaControle
            item["carga"] = executar_no_railway(plano, args.env)
        por_fonte[fonte] = item
    return {
        "origens": origens,
        "dispositivos": len(unidades),
        "fontes": por_fonte,
        "carregado": bool(args.carregar),
    }


def _etapa_seed(args: argparse.Namespace) -> dict[str, Any]:
    if args.carregar and args.env == "production":
        raise SystemExit("production não recebe carga direta: só a promovida pelo Farol")
    seed = carregar_seed(args.seed_dir)
    pastas = carregar_pastas(args.privado)
    plano = plano_seed(seed, args.env, pastas)
    destino = args.data_dir / "cache" / f"plano-seed-{args.env}.json"
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(json.dumps(plano, ensure_ascii=False), encoding="utf-8")
    saida: dict[str, Any] = {
        "versao_carga": plano["versao_carga"],
        "secoes": len(seed.secoes),
        "tipos_documento": len(seed.tipos_documento),
        "tipos_item": len(seed.tipos_item),
        "verificacoes": len(seed.verificacoes),
        "exige": sum(len(e.documentos) for e in seed.exige),
        "pastas_privadas": len(pastas),
        "plano": str(destino),
        "carregado": False,
    }
    if args.carregar:
        saida["carga"] = executar_no_railway(plano, args.env)
        saida["carregado"] = True
    return saida


def _pseudonimizador(env: str) -> Callable[[str], str]:
    """``pseudonimizar_cpf`` com a PSEUDONIMO_KEY do ambiente de destino.

    As variáveis carregadas (``APP_ENV``) precisam ser as do ``--env``: a chave é diferente
    em cada ambiente, e um plano rotulado staging com pseudônimos de development passaria
    pela checagem do executor.
    """
    try:
        settings = get_settings()
    except ValidationError as e:
        raise SystemExit(f"PSEUDONIMO_KEY ausente: rode com `railway run -e {env} -- ...`") from e
    if settings.app_env != env:
        raise SystemExit(
            f"variáveis de {settings.app_env!r}, destino {env!r}: rode com `railway run -e {env}`"
        )
    return pseudonimizar_cpf


def _etapa_sinteticos(args: argparse.Namespace) -> dict[str, Any]:
    if args.carregar and args.env == "production":
        raise SystemExit("production não recebe carga direta: só a promovida pelo Farol")
    gerado = gerar(carregar_spec(args.spec), _pseudonimizador(args.env))
    args.gabarito.parent.mkdir(parents=True, exist_ok=True)
    args.gabarito.write_text(gabarito_yaml(gerado), encoding="utf-8", newline="\n")
    plano = plano_sintetico(gerado, args.env)
    destino = args.data_dir / "cache" / f"plano-sinteticos-{args.env}.json"
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(json.dumps(plano, ensure_ascii=False), encoding="utf-8")
    saida: dict[str, Any] = {
        "versao_carga": gerado.versao_carga,
        "dossies": len(gerado.gabarito["dossies"]),
        "nos": dict(sorted(Counter(n.label for n in gerado.nos).items())),
        "relacoes": dict(sorted(Counter(r.tipo for r in gerado.rels).items())),
        "supressoes": len(gerado.gabarito["supressoes"]),
        "divergencias": len(gerado.gabarito["divergencias"]),
        "plano": str(destino),
        "gabarito": str(args.gabarito),
        "carregado": False,
    }
    if args.carregar:
        saida["carga"] = executar_no_railway(plano, args.env)
        saida["carregado"] = True
    return saida


def _etapa_coleta(args: argparse.Namespace) -> dict[str, Any]:
    cfg = carregar_config(args.config)
    # Amostra (recorte) vai para snapshot próprio: nunca encolhe a coleta completa do dia.
    parcial = args.max_paginas is not None or args.sem_perguntao
    nome = hoje().isoformat() + ("-amostra" if parcial else "")
    destino = args.data_dir / "raw" / "receita" / nome
    with novo_cliente(cfg.coleta) as cliente:
        buscador = BuscadorEducado(cliente=cliente, cfg=cfg.coleta, escopo=Escopo.da_config(cfg))
        caps = coletar(
            cfg,
            destino,
            buscador,
            max_paginas=args.max_paginas,
            incluir_perguntao=not args.sem_perguntao,
            reusar=not args.forcar,
        )
    return {
        "snapshot": str(destino),
        "capturas": len(caps),
        "ok": sum(c.status == 200 for c in caps),
        "duplicadas": sum(c.duplicata_de is not None for c in caps),
        "falhas": [f"{c.url}: {c.erro or c.status}" for c in caps if c.status != 200 or c.erro],
        "requisicoes": buscador.requisicoes,
    }


def _abrir_visao() -> tuple[LLMGateway, PromptRef, str]:
    """Gateway, prompt e modelo da visão. Sem as variáveis do Railway, orienta em vez de seguir."""
    try:
        settings = get_settings()
    except ValidationError as e:
        raise SystemExit(
            "variáveis ausentes para a visão: rode com `railway run -e development -- ...` "
            "ou use --sem-visao"
        ) from e
    return get_gateway(settings), load_prompt(*PROMPT_VISAO), settings.openai_model_vision or ""


def _etapa_extracao(args: argparse.Namespace) -> dict[str, Any]:
    saida: dict[str, Any] = {}
    if args.fonte in ("receita", "todas"):
        cfg = carregar_config(args.config)
        raiz = args.data_dir / "raw" / "receita"
        snapshot = raiz / args.snapshot if args.snapshot else ultimo_snapshot(raiz)
        if snapshot is None or not snapshot.is_dir():
            raise SystemExit("nenhum snapshot da Receita; rode a coleta antes")
        rel = extrair_receita(snapshot, cfg)
        pr = rel.perguntao
        saida["receita"] = {
            "snapshot": str(snapshot),
            "paginas": rel.paginas,
            "paginas_duplicadas": rel.paginas_duplicadas,
            "secoes": rel.secoes,
            "perguntao": None
            if pr is None
            else {
                "total": pr.total,
                "incluidas": pr.incluidas,
                "numeros_faltantes": pr.numeros_faltantes,
                "candidatos_recusados": pr.candidatos_recusados,
                "capitulos_desconhecidos": pr.capitulos_desconhecidos,
            },
            "unidades": rel.unidades,
            "falhas": rel.falhas,
        }
    if args.fonte in ("treinamento", "todas"):
        if args.knowledge_dir is None:
            if args.fonte == "treinamento":
                raise SystemExit(
                    "defina KNOWLEDGE_DIR ou --knowledge-dir para extrair o treinamento"
                )
            log.warning("extracao.treinamento_pulado", motivo="KNOWLEDGE_DIR ausente")
            return saida
        tcfg = ConfigTreinamento()
        arquivo = localizar_arquivo(Path(args.knowledge_dir), tcfg)
        try:
            unidades, trel, uso = asyncio.run(
                _extrair_treinamento(arquivo, tcfg, args.sem_visao, args.data_dir)
            )
        except LLMConfigError as e:
            raise SystemExit(f"configuração do LLM incompleta: {e}") from e
        except LLMQuotaError as e:
            pendentes = getattr(e, "pendentes", "?")
            raise SystemExit(
                f"conta OpenAI sem crédito (insufficient_quota): {pendentes} slide(s) de print "
                "pendente(s); nada gravado"
            ) from e
        destino = args.data_dir / "raw" / "treinamento" / hoje().isoformat() / ARQUIVO_UNIDADES
        escrever_jsonl(destino, unidades)
        saida["treinamento"] = {
            "saida": str(destino),
            **asdict(trel),
            "unidades": len(unidades),
            "uso_llm": _resumo_uso(uso),
        }
    return saida


async def _extrair_treinamento(
    arquivo: Path, tcfg: ConfigTreinamento, sem_visao: bool, data_dir: Path
) -> tuple[list[Unidade], RelatorioTreinamento, UsageTracker | None]:
    # Leituras já pagas ficam em data/cache/visao (gitignored) e valem também com --sem-visao.
    cache = CacheLeituras(data_dir / "cache" / "visao")
    if sem_visao:
        prompt = load_prompt(*PROMPT_VISAO)
        unidades, rel = await extrair_treinamento(arquivo, tcfg, prompt=prompt, cache=cache)
        return unidades, rel, None
    gateway, prompt, modelo = _abrir_visao()
    try:
        with track_usage() as uso:
            unidades, rel = await extrair_treinamento(
                arquivo, tcfg, gateway=gateway, prompt=prompt, cache=cache, modelo=modelo
            )
    finally:
        await gateway.aclose()  # no mesmo loop em que o cliente HTTP/Redis foi usado
    return unidades, rel, uso


def _resumo_uso(uso: UsageTracker | None) -> dict[str, Any] | None:
    """Resumo serializável do ``UsageTracker`` do gateway (custo vai para o relatório)."""
    if uso is None:
        return None
    return {
        "chamadas": len(uso.calls),
        "custo_usd": round(uso.total_cost_usd, 6),
        "tokens_entrada": uso.input_tokens,
        "tokens_saida": uso.output_tokens,
        "cache_hits": uso.cache_hits,
        "chamadas_sem_preco": uso.unpriced_calls,
    }


def _raiz_conhecimento(valor: str | None) -> Path:
    """Valida o texto ANTES de virar Path: vazio viraria "." e varreria o diretório atual."""
    if valor is None or not valor.strip():
        raise SystemExit("defina KNOWLEDGE_DIR ou --knowledge-dir (vazio não vale)")
    raiz = Path(valor.strip())
    if not raiz.is_dir():
        raise SystemExit(f"a pasta de conhecimento não existe ou não é diretório: {raiz}")
    return raiz


def _etapa_manifesto(args: argparse.Namespace) -> dict[str, Any]:
    raiz = _raiz_conhecimento(args.knowledge_dir)
    anterior = carregar_manifesto(args.data_dir, args.env)
    m = gerar_manifesto(raiz, args.data_dir, args.env)
    if not m.itens and anterior is not None and anterior.itens:
        raise SystemExit(
            f"{raiz} está sem arquivos e o manifesto anterior tinha {len(anterior.itens)}: "
            "nada foi gravado (confira a pasta)"
        )
    caminho = salvar_manifesto(args.data_dir, m)
    if args.resumo:
        sys.stdout.write(resumo(m) + "\n")
        return {}
    return {
        "manifesto": str(caminho),
        "arquivos": len(m.itens),
        "pendentes": [i.caminho for i in m.itens if i.status == "pendente"],
        "sem_estado": [i.caminho for i in m.itens if i.status == "desconhecido"],
        "novidades": [i.caminho for i in m.itens if i.novidade != "sem_mudanca"],
        "removidos": m.removidos,
    }


def main(argv: Sequence[str] | None = None) -> int:
    # stdout leva só o JSON do resultado (para ``| jq``); logs vão para o stderr. O stream é
    # resolvido a cada logger, não fixado na configuração.
    structlog.configure(logger_factory=lambda *_: structlog.PrintLogger(sys.stderr))
    if isinstance(sys.stdout, io.TextIOWrapper):  # console do Windows não é UTF-8 por padrão
        sys.stdout.reconfigure(encoding="utf-8")
    args = _parser().parse_args(argv)
    etapas = {
        "coleta": _etapa_coleta,
        "extracao": _etapa_extracao,
        "sinteticos": _etapa_sinteticos,
        "manifesto": _etapa_manifesto,
        "seed": _etapa_seed,
        "carga": _etapa_carga,
        "relatorio": _etapa_relatorio,
        "embeddings": _etapa_embeddings,
        "fundamenta": _etapa_fundamenta,
        "declaracoes": _etapa_declaracoes,
        "legislacao": _etapa_legislacao,
        "extrator-avaliar": _etapa_extrator_avaliar,
        "ecac-sinteticos": _etapa_ecac_sinteticos,
    }
    resultado = etapas[args.etapa](args)
    if not resultado:  # --resumo já escreveu o texto
        return 0
    saida = {"etapa": args.etapa, "env": args.env, **resultado}
    sys.stdout.write(json.dumps(saida, ensure_ascii=False, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
