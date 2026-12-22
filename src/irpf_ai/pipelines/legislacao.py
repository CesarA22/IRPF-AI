"""Carga da legislação básica no Grafo 1 (#74): Fonte (lei) e Dispositivos com URN LexML.

Lê os HTMLs compilados salvos em ``<KNOWLEDGE_DIR>/legislacao/`` (o planalto recusa conexão
do nosso cliente; opção A do Maestro), registra URL de origem, data de captura e hash, e
monta o plano: ``(Dispositivo)-[:PERTENCE_A]->(Fonte)`` e, quando o texto compilado indica
que uma das leis carregadas alterou, incluiu ou revogou o dispositivo,
``(Fonte alteradora)-[:ALTERA {tipo, ano}]->(Dispositivo)``.

Dispositivo de redação anterior ou revogado leva ``ano_fim``: não fundamenta verificação de
ano posterior (a ferramenta filtra por vigência). Dono explícito ``carga = legislacao``.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from bs4 import BeautifulSoup
from pydantic import BaseModel, ConfigDict

from irpf_ai.pipelines.carga import Comando, No, Rel, comandos_merge, guardas_dono, plano
from irpf_ai.pipelines.extracao.legislacao import Dispositivo, dispositivos, normalizar

CONFIG_PADRAO = Path("data/seed/fontes_legislacao.yaml")
CARGA = "legislacao"
CONTROLE = "legislacao"
_MESES = {
    m: i
    for i, m in enumerate(
        [
            "janeiro",
            "fevereiro",
            "marco",
            "abril",
            "maio",
            "junho",
            "julho",
            "agosto",
            "setembro",
            "outubro",
            "novembro",
            "dezembro",
        ],
        start=1,
    )
}
_TITULO = re.compile(
    r"LEI N\S{0,2}\s*([\d.]+),?\s+DE\s+(\d{1,2})\S?\s+DE\s+([A-Z]+)\s+DE\s+(\d{4})", re.I
)


class Lei(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    numero: str
    url: str
    arquivo: str


class ConfigLegislacao(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    leis: list[Lei]


class LeiLida(BaseModel):
    numero: str
    urn: str
    titulo: str
    data: str  # AAAA-MM-DD
    url: str
    capturado_em: datetime
    hash_origem: str
    dispositivos: list[dict[str, Any]]


def carregar_config(caminho: Path = CONFIG_PADRAO) -> ConfigLegislacao:
    return ConfigLegislacao.model_validate(yaml.safe_load(caminho.read_text(encoding="utf-8")))


def _sem_acento(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def identificar(html: bytes, numero: str) -> tuple[str, str, str]:
    """(urn, título, data AAAA-MM-DD) a partir do título "LEI Nº N, DE D DE MÊS DE AAAA"."""
    texto = normalizar(BeautifulSoup(html, "html.parser").get_text(" "))
    for m in _TITULO.finditer(_sem_acento(texto)):
        if m[1].replace(".", "") == numero:
            mes = _MESES.get(m[3].lower())
            if mes is None:
                break
            data = f"{int(m[4]):04d}-{mes:02d}-{int(m[2]):02d}"
            num_fmt = f"{int(numero):,}".replace(",", ".")
            return (
                f"urn:lex:br:federal:lei:{data};{numero}",
                f"Lei nº {num_fmt}, de {m[2]}/{mes:02d}/{m[4]}",
                data,
            )
    raise ValueError(f"título da Lei {numero} não encontrado no HTML")


def ler_pasta(pasta: Path, cfg: ConfigLegislacao) -> tuple[list[LeiLida], list[str]]:
    """Leis encontradas na pasta e os números das que faltam."""
    lidas: list[LeiLida] = []
    faltam: list[str] = []
    for lei in cfg.leis:
        achados = sorted(pasta.glob(lei.arquivo))
        if not achados:
            faltam.append(lei.numero)
            continue
        arquivo = achados[-1]
        html = arquivo.read_bytes()
        urn, titulo, data = identificar(html, lei.numero)
        rotulo = f"Lei nº {int(lei.numero):,}/{data[:4]}".replace(",", ".")
        lista = dispositivos(html, urn, rotulo)
        if not any(d.urn.endswith("_cpt") for d in lista):
            raise ValueError(f"Lei {lei.numero}: nenhum artigo reconhecido no HTML")
        lidas.append(
            LeiLida(
                numero=lei.numero,
                urn=urn,
                titulo=titulo,
                data=data,
                url=lei.url,
                capturado_em=datetime.fromtimestamp(arquivo.stat().st_mtime, tz=UTC),
                hash_origem=hashlib.sha256(html).hexdigest(),
                dispositivos=[_como_dict(d) for d in lista],
            )
        )
    return lidas, faltam


def _como_dict(d: Dispositivo) -> dict[str, Any]:
    return {
        "urn": d.urn,
        "referencia": d.referencia,
        "texto": d.texto,
        "situacao": d.situacao,
        "ordem": d.ordem,
        "ano_inicio": d.ano_inicio,
        "ano_fim": d.ano_fim,
        "anotacoes": [
            {"tipo": a.tipo, "lei_numero": a.lei_numero, "ano": a.ano} for a in d.anotacoes
        ],
    }


def grafo(leis: list[LeiLida]) -> tuple[list[No], list[Rel]]:
    marca = {"origem": "manual", "status": "aprovado", "carga": CARGA}
    fonte_por_numero = {lei.numero: lei.urn for lei in leis}
    nos: list[No] = []
    rels: list[Rel] = []
    for lei in leis:
        nos.append(
            No(
                "Fonte",
                lei.urn,
                {
                    "id": lei.urn,
                    "titulo": lei.titulo,
                    "tipo": "lei",
                    "autoridade": 1,
                    "situacao": "vigente",
                    "versao": f"compilada em {lei.capturado_em:%Y-%m-%d}",
                    "url": lei.url,
                    "hash_origem": lei.hash_origem,
                    **marca,
                },
            )
        )
        for d in lei.dispositivos:
            ano_fim = d["ano_fim"]
            if d["situacao"] != "vigente" and ano_fim is None:
                ano_fim = int(lei.data[:4])  # sem ano explícito: conservador, nunca vigente hoje
            nos.append(
                No(
                    "Dispositivo",
                    d["urn"],
                    {
                        "id": d["urn"],
                        "fonte_id": lei.urn,
                        "tipo": "dispositivo_legal",
                        "referencia": d["referencia"],
                        "texto": d["texto"],
                        "situacao": d["situacao"],
                        "ano_inicio": d["ano_inicio"],
                        "ano_fim": ano_fim,
                        "url": lei.url,
                        "hash_origem": lei.hash_origem,
                        "capturado_em": lei.capturado_em.isoformat(),
                        "retirado_da_carga": None,  # de volta à carga: deixa de ser retirado
                        **marca,
                    },
                )
            )
            rels.append(Rel("PERTENCE_A", ("Dispositivo", d["urn"]), ("Fonte", lei.urn), marca))
            for a in d["anotacoes"]:
                alteradora = fonte_por_numero.get(a["lei_numero"])
                if alteradora and alteradora != lei.urn:
                    rels.append(
                        Rel(
                            "ALTERA",
                            ("Fonte", alteradora),
                            ("Dispositivo", d["urn"]),
                            {**marca, "tipo": a["tipo"], "ano": a["ano"]},
                        )
                    )
    # o mesmo (alteradora, dispositivo) pode vir de mais de uma anotação: uma relação só
    unicas = list({(r.tipo, r.de, r.para, r.props.get("tipo")): r for r in rels}.values())
    return nos, unicas


def versao_carga(leis: list[LeiLida]) -> str:
    conteudo = json.dumps(
        [lei.model_dump(mode="json") for lei in leis], sort_keys=True, ensure_ascii=False
    )
    return "lex-" + hashlib.sha256(conteudo.encode()).hexdigest()[:12]


def varredura(fontes: list[str], chaves: list[str]) -> list[Comando]:
    """Depois dos merges, só o que é desta carga (como no #55)."""
    return [
        Comando(
            "MATCH (n:Normativo)-[r]-() WHERE r.carga = $carga AND r.versao_carga <> $versao_carga "
            "AND (n.fonte_id IN $fontes OR n.id IN $fontes) DELETE r",
            {"carga": CARGA, "fontes": fontes},
        ),
        Comando(
            "MATCH (n:Dispositivo:Normativo {carga: $carga}) WHERE n.fonte_id IN $fontes "
            "AND NOT n.id IN $chaves AND NOT EXISTS { (n)--() } DELETE n",
            {"carga": CARGA, "fontes": fontes, "chaves": chaves},
        ),
        Comando(
            "MATCH (n:Dispositivo:Normativo {carga: $carga}) WHERE n.fonte_id IN $fontes "
            "AND NOT n.id IN $chaves SET n.carga = null, n.retirado_da_carga = $versao_carga, "
            "n.situacao = 'retirado', n.ano_fim = 0",  # fora de qualquer vigência: não fundamenta
            {"carga": CARGA, "fontes": fontes, "chaves": chaves},
        ),
    ]


def exigir_conjunto_completo(leis: list[LeiLida], cfg: ConfigLegislacao) -> None:
    """A varredura e o ALTERA são globais: recarga parcial apagaria vínculos das leis ausentes."""
    faltam = sorted({lei.numero for lei in cfg.leis} - {lei.numero for lei in leis})
    if faltam:
        raise ValueError(f"carga exige todas as leis configuradas; faltam: {faltam}")


def plano_legislacao(leis: list[LeiLida], ambiente: str) -> dict[str, Any]:
    nos, rels = grafo(leis)
    fontes = [lei.urn for lei in leis]
    chaves = [str(n.chave) for n in nos if n.label == "Dispositivo"]
    return plano(
        comandos_merge(nos, rels, extras={}, substituir=False, dono=CARGA),
        ambiente=ambiente,
        versao_carga=versao_carga(leis),
        controle=CONTROLE,
        antes=guardas_dono(nos, CARGA),
        varredura=varredura(fontes, chaves),
    )
