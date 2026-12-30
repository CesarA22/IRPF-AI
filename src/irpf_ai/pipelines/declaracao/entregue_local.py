"""Carga da declaração entregue (ADR 0017) a partir dos DBK locais: escolha da versão,
pseudonimização com a chave do destino, plano conferido e, em development/staging, a carga.

    railway run -e development -- uv run python -m irpf_ai.pipelines.declaracao.entregue_local \\
        --manifesto <json local> --saida <pasta local fora de git> --env development [--carregar]

O manifesto é LOCAL e nunca vai para o repositório. É ele que liga cada id de dossiê aos DBK do
titular::

    {"dossies": [{"dossie": "CT-101", "arquivos": ["<dbk>", ...], "confirmado": "<sha256>"}]}

- Uma versão por titular e exercício. Entre as versões de um dossiê vale primeiro a retificadora,
  depois a data do arquivo mais recente. Empate recusa. As versões precisam ser do mesmo titular.
- ``confirmado`` é o sha256 do DBK que o escritório confirmou como versão final. Em production,
  dossiê com mais de uma versão e sem confirmação fica fora da carga ("versão a confirmar"),
  porque a entrada oficial (#303) não apaga e trocar a versão depois deixaria itens velhos.
- A chave de pseudonimização vem das variáveis do ``--env`` (``railway run -e <env>``), fica só em
  memória e nunca é gravada. Production nunca é carregado daqui: o plano vai para o Farol (#301).
- O plano e o relatório são gravados só fora de repositório git e só depois de a conferência do
  #340 dar zero nos bytes (de novo nos bytes lidos do disco). A saída do comando traz só id de
  dossiê, contagens, hashes e o caminho do plano; erro inesperado sai só com o tipo.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import sys
import tempfile
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from irpf_ai.pipelines.declaracao.carga import NaoCarregavelError, carregar_mapeamento
from irpf_ai.pipelines.declaracao.dbk import Campo
from irpf_ai.pipelines.declaracao.entregue import (
    ID_DOSSIE,
    Entrada,
    Mapeado,
    conferir_plano,
    conferir_texto,
    mapear,
    plano_entregue,
    serializar_plano,
)
from irpf_ai.pipelines.declaracao.pseudonimizar import (
    Dicionario,
    GravacaoError,
    ResiduoError,
    destino_fora_de_repositorio,
    pseudonimizar_dbk,
)

RETIFICADORA, CPF = Campo(21, 1), Campo(22, 11)  # registro IR, leiaute 2026
AMBIENTES = ("development", "staging", "production")


class _Modelo(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ItemManifesto(_Modelo):
    dossie: str = Field(pattern=ID_DOSSIE.pattern)
    arquivos: list[Path] = Field(min_length=1)
    confirmado: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class Manifesto(_Modelo):
    dossies: list[ItemManifesto] = Field(min_length=1)


@dataclass(frozen=True)
class Versao:
    """Um DBK candidato, só em memória. Sem o caminho: ele pode trazer nome de pessoa."""

    conteudo: bytes = field(repr=False)
    modificado_em: float

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.conteudo).hexdigest()

    @property
    def retificadora(self) -> bool:
        return RETIFICADORA.fatia(self._cabecalho()) == "1"

    def titular(self) -> str:
        return CPF.fatia(self._cabecalho())

    def _cabecalho(self) -> str:
        return self.conteudo.split(b"\r\n", 1)[0].split(b"\n", 1)[0].decode("latin-1")

    def resumo(self) -> str:
        quando = datetime.fromtimestamp(self.modificado_em, UTC).strftime("%Y-%m-%d %H:%M UTC")
        return f"{self.sha256[:8]} ({quando})"


@dataclass(frozen=True)
class Escolha:
    dossie: str
    versao: Versao | None  # None: fora desta carga (``motivo`` diz por quê)
    motivo: str
    descartadas: tuple[str, ...] = ()


def escolher(item_dossie: str, versoes: Sequence[Versao], *, ambiente: str,
             confirmado: str | None) -> Escolha:  # fmt: skip
    """A versão que carrega, entre as do titular. Recusa (``NaoCarregavelError``) o que não pode
    ser decidido; devolve ``versao=None`` para o dossiê que espera confirmação em production."""
    # Cópias do mesmo conteúdo são uma versão, com a data da cópia mais recente: a escolha não
    # depende da ordem dos arquivos no manifesto.
    por_sha: dict[str, Versao] = {}
    for v in versoes:
        atual = por_sha.get(v.sha256)
        if atual is None or v.modificado_em > atual.modificado_em:
            por_sha[v.sha256] = v
    unicas = sorted(por_sha.values(), key=lambda v: v.sha256)
    if len({v.titular() for v in unicas}) != 1:
        raise NaoCarregavelError(f"{item_dossie}: versões de titulares diferentes")
    if confirmado is not None:
        escolhida = next((v for v in unicas if v.sha256 == confirmado), None)
        if escolhida is None:
            raise NaoCarregavelError(f"{item_dossie}: a versão confirmada não está entre os DBK")
        motivo = "versão confirmada pelo escritório"
    elif len(unicas) == 1:
        escolhida, motivo = unicas[0], "versão única"
    elif ambiente == "production":
        resto = tuple(v.resumo() for v in unicas)
        return Escolha(item_dossie, None, f"versão a confirmar ({len(unicas)} versões)", resto)
    else:
        ordem = sorted(unicas, key=lambda v: (v.retificadora, v.modificado_em), reverse=True)
        primeira, segunda = ordem[0], ordem[1]
        if (primeira.retificadora, primeira.modificado_em) == (
            segunda.retificadora,
            segunda.modificado_em,
        ):
            raise NaoCarregavelError(f"{item_dossie}: empate entre versões; nada escolhido")
        escolhida = primeira
        motivo = (
            "retificadora" if primeira.retificadora and not segunda.retificadora
            else "escolhido pela data do arquivo"
        )  # fmt: skip
    resto = tuple(v.resumo() for v in unicas if v is not escolhida)
    return Escolha(item_dossie, escolhida, motivo, resto)


def ler_versoes(arquivos: Sequence[Path], dossie: str) -> list[Versao]:
    versoes: list[Versao] = []
    for a in arquivos:
        try:
            versoes.append(Versao(a.read_bytes(), a.stat().st_mtime))
        except OSError:
            raise NaoCarregavelError(f"{dossie}: um DBK do manifesto não pôde ser lido") from None
    return versoes


@dataclass(frozen=True)
class Preparado:
    escolhas: list[Escolha]
    mapeado: Mapeado
    plano: dict[str, Any]
    conteudo: bytes = field(repr=False)
    # Para a conferência: o dicionário de TODA versão lida, carregada ou não.
    dicionarios: list[Dicionario] = field(default_factory=list, repr=False)


def preparar(manifesto: Manifesto, chave: SecretStr, ambiente: str,
             ler: Callable[[Sequence[Path], str], list[Versao]] = ler_versoes) -> Preparado:  # fmt: skip
    """Escolhe, pseudonimiza, mapeia e gera o plano conferido. Nada é gravado aqui."""
    if ambiente not in AMBIENTES:
        raise NaoCarregavelError("ambiente desconhecido")
    dossies = [i.dossie for i in manifesto.dossies]
    if len(set(dossies)) != len(dossies):
        raise NaoCarregavelError("id de dossiê repetido no manifesto")
    itens = sorted(manifesto.dossies, key=lambda i: i.dossie)  # a ordem não muda o hash
    lidas = {i.dossie: ler(i.arquivos, i.dossie) for i in itens}
    escolhas = [
        escolher(i.dossie, lidas[i.dossie], ambiente=ambiente, confirmado=i.confirmado)
        for i in itens
    ]
    # Duas passadas. A primeira dá o dicionário de CADA versão lida, inclusive a pendente de
    # confirmação e a descartada (rodada 2 do #346): quem vira nó é uma escolha; o que precisa
    # sair do texto é outra. Os fatos dessas versões não entram. A segunda limpa o texto de cada
    # versão carregada também dos identificadores de todas as outras.
    privacidade = {
        (ct, sha): pseudonimizar_dbk(v.conteudo, chave, ct).dicionario
        for ct, versoes in lidas.items()
        for sha, v in sorted({v.sha256: v for v in versoes}.items())
    }
    entradas = [
        Entrada(e.dossie, pseudonimizar_dbk(
            e.versao.conteudo, chave, e.dossie,
            [d for k, d in privacidade.items() if k != (e.dossie, e.versao.sha256)]))
        for e in escolhas
        if e.versao is not None
    ]  # fmt: skip
    if not entradas:
        raise NaoCarregavelError("nenhum dossiê carregável no manifesto")
    m = mapear(entradas, carregar_mapeamento())
    p = plano_entregue(m, ambiente)
    dicionarios = [*m.dicionarios, *privacidade.values()]
    return Preparado(escolhas, m, p, serializar_plano(p, dicionarios, m.cnpjs), dicionarios)


def relatorio(prep: Preparado, ambiente: str, sha_plano: str) -> str:
    """Só ids de dossiê, motivos, contagens e prefixos de hash."""
    linhas = [
        f"# Carga da declaração entregue (ADR 0017), {ambiente}",
        "",
        f"- versao_carga: `{prep.mapeado.versao_carga}`",
        f"- plano: sha256 `{sha_plano}`",
        "",
        "| Dossiê | Escolha | Versões descartadas | Bens | Dívidas | Rendimentos PJ | Pagamentos "
        "| Dependentes | Itens sem tipo |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for e in prep.escolhas:
        c = prep.mapeado.resumo.get(e.dossie, {})
        colunas = ("bens", "dividas", "rendimentos_pj", "pagamentos", "dependentes",
                   "itens_sem_tipo")  # fmt: skip
        valores = " | ".join(str(c.get(k, 0)) if e.versao else "-" for k in colunas)
        linhas.append(
            f"| {e.dossie} | {e.motivo} | {', '.join(e.descartadas) or '-'} | {valores} |"
        )
    contagem = Counter(n.label for n in prep.mapeado.nos)
    relacoes = Counter(r.tipo for r in prep.mapeado.rels)
    linhas += ["", "## Nós do plano", ""]
    linhas += [f"- {k}: {v}" for k, v in sorted(contagem.items())]
    linhas += ["", "## Relações do plano", ""]
    linhas += [f"- {k}: {v}" for k, v in sorted(relacoes.items())]
    return "\n".join(linhas) + "\n"


Conferencia = Callable[[bytes, Sequence[Dicionario]], Counter[str]]


def gravar_conferido(conteudo: bytes, destino: Path, dicionarios: Sequence[Dicionario],
                     conferencia: Conferencia = conferir_plano) -> None:  # fmt: skip
    """Grava fora de git, por troca atômica, só com a conferência zerada antes e depois do disco
    (``conferir_plano`` para o JSON do plano, ``conferir_texto`` para o relatório)."""
    alvo = destino_fora_de_repositorio(destino)
    if sobra := conferencia(conteudo, dicionarios):
        raise ResiduoError(sobra)
    temporario: str | None = None
    try:
        fd, temporario = tempfile.mkstemp(prefix=".entregue-", dir=alvo.parent)
        with os.fdopen(fd, "wb") as f:
            f.write(conteudo)
            f.flush()
            os.fsync(f.fileno())
        if sobra := conferencia(Path(temporario).read_bytes(), dicionarios):
            raise ResiduoError(sobra)
        Path(temporario).replace(alvo)
        temporario = None
    except OSError:
        raise GravacaoError("não foi possível gravar a saída da carga") from None
    finally:
        if temporario is not None:
            with contextlib.suppress(OSError):
                Path(temporario).unlink()


def _chave(ambiente: str) -> SecretStr:
    """A PSEUDONIMO_KEY das variáveis do destino; recusa variáveis de outro ambiente."""
    from irpf_ai.core.config import get_settings

    try:
        s = get_settings()
    except Exception:
        raise SystemExit(
            f"variáveis ausentes: rode com `railway run -e {ambiente} -- ...`"
        ) from None
    if s.app_env != ambiente:
        raise SystemExit(f"variáveis de {s.app_env!r}, destino {ambiente!r}")
    return s.pseudonimo_key


def executar(args: argparse.Namespace) -> dict[str, Any]:
    if args.carregar and args.env == "production":
        raise SystemExit("production não recebe carga daqui: o plano vai para o Farol (#301)")
    manifesto = Manifesto.model_validate_json(Path(args.manifesto).read_bytes())
    prep = preparar(manifesto, _chave(args.env), args.env)
    sha = hashlib.sha256(prep.conteudo).hexdigest()
    plano_arq = Path(args.saida) / f"plano-entregue-{args.env}-{prep.mapeado.versao_carga}.json"
    gravar_conferido(prep.conteudo, plano_arq, prep.dicionarios,
                     partial(conferir_plano, cnpjs=prep.mapeado.cnpjs))  # fmt: skip
    texto = relatorio(prep, args.env, sha).encode("utf-8")
    rel_arq = Path(args.saida) / f"relatorio-entregue-{args.env}.md"
    gravar_conferido(texto, rel_arq, prep.dicionarios, conferir_texto)
    saida: dict[str, Any] = {
        "ambiente": args.env,
        "versao_carga": prep.mapeado.versao_carga,
        "plano_sha256": sha,
        "plano": str(plano_arq),
        "relatorio": str(rel_arq),
        "dossies": {e.dossie: e.motivo for e in prep.escolhas},
        "carregado": False,
    }
    if args.carregar:
        from irpf_ai.pipelines.carga import executar_no_railway

        resultado = executar_no_railway(prep.plano, args.env)
        saida["carga"] = {"contadores": resultado.get("contadores"),
                          "por_label": resultado.get("por_label")}  # fmt: skip
        saida["carregado"] = True
    return saida


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="irpf_ai.pipelines.declaracao.entregue_local")
    p.add_argument("--manifesto", required=True)
    p.add_argument("--saida", required=True)
    p.add_argument("--env", choices=AMBIENTES, required=True)
    modo = p.add_mutually_exclusive_group()
    modo.add_argument("--plano", action="store_true", help="só gera o plano e o relatório (padrão)")
    modo.add_argument("--carregar", action="store_true", help="só development/staging")
    args = p.parse_args(argv)
    try:
        sys.stdout.write(json.dumps(executar(args), ensure_ascii=False, indent=2) + "\n")
    except (NaoCarregavelError, ResiduoError, GravacaoError) as e:
        # Mensagens próprias, sem dado pessoal: id de dossiê, contagens e motivos genéricos.
        sys.stderr.write(f"recusado: {type(e).__name__}: {e}\n")
        return 1
    except SystemExit:
        raise
    except Exception as e:
        sys.stderr.write(f"falhou: {type(e).__name__}\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
