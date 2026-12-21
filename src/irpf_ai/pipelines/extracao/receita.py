"""Extração das fontes da Receita: snapshot da coleta para unidades com proveniência."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import structlog

from irpf_ai.pipelines.coleta.crawler import ARQUIVO_CAPTURAS, Captura, marcar_duplicatas
from irpf_ai.pipelines.comum import Unidade, escrever_jsonl, ler_jsonl, sha256_bytes
from irpf_ai.pipelines.config import ConfigFontes
from irpf_ai.pipelines.extracao.html import limpar_pagina, normalizar_url
from irpf_ai.pipelines.extracao.perguntao import RelatorioPerguntao, extrair_perguntas

log = structlog.get_logger(__name__)

ARQUIVO_UNIDADES = "unidades.jsonl"


@dataclass
class RelatorioReceita:
    paginas: int = 0
    paginas_duplicadas: int = 0
    secoes: int = 0
    perguntao: RelatorioPerguntao | None = None
    falhas: list[str] = field(default_factory=list)

    @property
    def unidades(self) -> int:
        return self.secoes + (self.perguntao.incluidas if self.perguntao else 0)


def _id_pagina(url: str, base: str, prefixo: str) -> str:
    rel = url[len(base) :] if url.startswith(base) else url
    return f"{prefixo}:{rel.strip('/')}"


def unidades_da_pagina(html: str, cap: Captura, cfg: ConfigFontes) -> list[Unidade]:
    rc = cfg.receita
    base = normalizar_url(rc.base_preenchimento) + "/"
    pagina = limpar_pagina(html, cap.url)
    id_pagina = _id_pagina(cap.url, base, rc.id_prefixo)
    unidades: list[Unidade] = []
    for s in pagina.secoes:
        if s.nivel == 1 and pagina.descricao:
            # A descrição do Plone sai uma vez, no topo, mesmo que o corpo comece em h2 ou
            # que o topo seja só navegação (os links não entram).
            corpo = "" if s.navegacao else s.texto
            texto = f"{pagina.descricao}\n{corpo}".strip()
        elif s.navegacao:
            continue
        else:
            texto = s.texto
        if not texto:
            continue
        unidades.append(
            Unidade(
                id=f"{id_pagina}#{s.chave}",
                fonte_id=rc.fonte_id,
                tipo="secao_pagina",
                titulo=s.titulo,
                texto=texto,
                hierarquia=s.hierarquia,
                # Fragmento só com âncora que existe no HTML; senão, a URL da página.
                url=f"{cap.url}#{s.ancora}" if s.ancora else cap.url,
                ancora=s.ancora,
                capturado_em=cap.capturado_em,
                hash_origem=cap.sha256,
                metodo="html",
            )
        )
    return unidades


def extrair_receita(snapshot: Path, cfg: ConfigFontes) -> RelatorioReceita:
    """Lê ``capturas.jsonl`` do snapshot e grava ``unidades.jsonl`` no mesmo diretório."""
    rel = RelatorioReceita()
    validas: list[tuple[Captura, bytes]] = []
    for cap in ler_jsonl(snapshot / ARQUIVO_CAPTURAS, Captura):
        if cap.status != 200 or not cap.arquivo:
            rel.falhas.append(f"{cap.url}: {cap.erro or cap.status}")
            continue
        conteudo = (snapshot / cap.arquivo).read_bytes()
        if sha256_bytes(conteudo) != cap.sha256:
            rel.falhas.append(f"{cap.url}: hash do arquivo diverge da captura ({cap.arquivo})")
            continue
        validas.append((cap, conteudo))
    # Não confia no duplicata_de gravado: recalcula entre as capturas válidas, para nunca
    # descartar o único exemplar de um texto (manifesto antigo ou canônica adulterada).
    marcar_duplicatas(c for c, _ in validas)

    unidades: list[Unidade] = []
    for cap, conteudo in validas:
        if cap.duplicata_de:
            rel.paginas_duplicadas += 1
            continue
        if cap.tipo == "pagina":
            novas = unidades_da_pagina(conteudo.decode("utf-8", errors="replace"), cap, cfg)
            rel.paginas += 1
            rel.secoes += len(novas)
            unidades.extend(novas)
        else:
            perguntas, rel.perguntao = extrair_perguntas(
                conteudo,
                cfg.perguntao,
                url=cap.url,
                capturado_em=cap.capturado_em,
                hash_origem=cap.sha256,
            )
            unidades.extend(perguntas)

    por_id: dict[str, Unidade] = {}
    for u in unidades:
        por_id.setdefault(u.id, u)
    unicas = list(por_id.values())
    if len(unicas) != len(unidades):
        log.warning("extracao.ids_repetidos", descartados=len(unidades) - len(unicas))
    escrever_jsonl(snapshot / ARQUIVO_UNIDADES, unicas)
    log.info("extracao.receita", paginas=rel.paginas, secoes=rel.secoes, unidades=len(unicas))
    return rel
