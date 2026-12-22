"""Classificador primário v0 (#92), camada 1 determinística.

Por documento:
1. **Tipo.** Vem do layout que o Extrator reconheceu, quando ele existe na taxonomia
   aprovada. Sem ele, vem das regras de título (``regras.yaml``). Se as regras apontam outro
   tipo além do extraído, ou mais de um tipo, há ambiguidade: abstenção com os candidatos.
2. **Seções.** O ``SUBSIDIA`` aprovado do tipo, restringido nesta ordem:
   - pelo título (certidão de nascimento: só a seção 2);
   - pelo papel dos membros do dossiê no documento (comprador: só a 11; ``papel.py``);
   - pelos campos, quando a extração saiu ``ok`` (``secoes.py``).
   Nenhuma etapa acrescenta seção fora do ``SUBSIDIA``.
3. **Pasta.** O ``TipoDocumento.pasta`` do Grafo 1, que vem do seed privado.

Tudo sai ``status=proposto`` até a confirmação do consultor. A justificativa é feita de
frases fixas e as fontes são refs do Grafo 1: nenhum trecho do documento entra na proposta.
As camadas 2 (busca vetorial) e 3 (LLM) entram nos casos que aqui terminam em abstenção.
"""

from __future__ import annotations

from irpf_ai.agents.classificador import papel as papel_do_titular
from irpf_ai.agents.classificador import regras as regras_titulo
from irpf_ai.agents.classificador.modelos import (
    Camada,
    Classificacao,
    DocumentoParaClassificar,
    Evidencia,
    Taxonomia,
)
from irpf_ai.agents.classificador.regras import Achado, Regras
from irpf_ai.agents.classificador.secoes import refinar, refinar_por_texto

# Ordinal por camada na v0; a calibração vem das confirmações do consultor.
CONFIANCA = {
    "extrator_ok": 0.95,
    "regra_titulo": 0.9,
    "extrator_revisao": 0.85,
    "titulo_no_topo": 0.8,
}
# Desempate por posição: um tipo cujo título começa nas primeiras linhas do cabeçalho vence os
# que só casam bem mais abaixo (o corpo cita outros documentos: a escritura cita a matrícula,
# a certidão de matrícula cita a escritura). Na mesma região, continua a abstenção.
TOPO = 3  # linhas do topo do cabeçalho
FOLGA = 3  # linhas de distância mínima até o próximo candidato

AMBIGUO = "mais de um tipo de documento casou: precisa revisão humana"
SEM_REGRA = "nenhuma regra de título casou: precisa revisão humana"
SEM_SECAO = "tipo sem seção aprovada no Grafo 1: precisa revisão humana"


class Classificador:
    def __init__(self, taxonomia: Taxonomia, regras: Regras | None = None) -> None:
        self._taxonomia = taxonomia
        self._regras = regras or regras_titulo.carregar()
        self._por_tipo = {r.codigo: r for r in self._regras.tipos}

    def classificar(self, doc: DocumentoParaClassificar) -> Classificacao:
        tipos = self._taxonomia.tipos
        achados = {
            c: e
            for c, e in regras_titulo.candidatos(doc.paginas, self._regras).items()
            if c in tipos
        }
        extraido = doc.tipo_extraido if doc.tipo_extraido in tipos else None
        if extraido is not None:
            outros = sorted(set(achados) - {extraido})
            if outros:
                return self._abstencao(doc, AMBIGUO, (extraido, *outros))
            return self._proposta(doc, extraido, "extrator", achados.get(extraido))
        if len(achados) == 1:
            ((codigo, achado),) = achados.items()
            return self._proposta(doc, codigo, "regra_titulo", achado)
        if achados:
            topo = _no_topo(achados)
            if topo is not None:
                outros = sorted(set(achados) - {topo})
                return self._proposta(doc, topo, "regra_titulo", achados[topo], abaixo=outros)
            return self._abstencao(doc, AMBIGUO, tuple(sorted(achados)))
        return self._abstencao(doc, SEM_REGRA, ())

    def _proposta(
        self,
        doc: DocumentoParaClassificar,
        codigo: str,
        camada: Camada,
        achado: Achado | None,
        abaixo: list[str] | None = None,
    ) -> Classificacao:
        tipo = self._taxonomia.tipos[codigo]
        if not tipo.secoes:
            # Toda proposta tem ao menos uma seção; SUBSIDIA só proposto ou rejeitado não vale.
            return self._abstencao(doc, SEM_SECAO, (codigo,))
        evidencias: tuple[Evidencia, ...] = () if achado is None else (achado.evidencia,)
        frases: list[str] = []
        if camada == "extrator":
            ok = doc.extracao_status == "ok"
            confianca = CONFIANCA["extrator_ok" if ok else "extrator_revisao"]
            frases.append(
                "Tipo pelo layout que o Extrator reconheceu"
                + (" (extração ok)." if ok else " (extração em revisão: seções sem refino).")
            )
        else:
            ok = False  # sem extração confiável, nada de refino por campo
            confianca = CONFIANCA["titulo_no_topo" if abaixo else "regra_titulo"]
        if achado is not None:
            e = achado.evidencia
            frases.append(f"Título pela regra {e.regra}, página {e.pagina}, linha {e.linha}.")
        if abaixo:
            frases.append(
                "Título no topo do documento; outros tipos só casam mais abaixo, no corpo: "
                + ", ".join(abaixo)
                + "."
            )
        frases.append("Seções pelo SUBSIDIA aprovado do tipo no Grafo 1.")
        secoes = tipo.secoes
        restritas = tuple(n for n in secoes if achado and achado.secoes and n in achado.secoes)
        if restritas and restritas != secoes:
            secoes = restritas
            frases.append(f"Título restringe as seções à regra {evidencias[0].regra}.")
        regra = self._por_tipo.get(codigo)
        papeis = papel_do_titular.detectar(doc.paginas, doc.membros, regra) if regra else []
        if papeis:
            do_papel = set().union(*(p.secoes for p in papeis))
            nomes = ", ".join(p.papel for p in papeis)
            restritas = tuple(n for n in secoes if n in do_papel)
            if restritas:
                secoes = restritas
                frases.append(f"Papel do titular ou dependente no documento: {nomes}.")
            else:
                frases.append(f"Papel ({nomes}) sem seção no SUBSIDIA: seções mantidas.")
            evidencias = (*evidencias, *(p.evidencia for p in papeis))
        if ok:
            secoes, motivos = refinar(codigo, secoes, doc.campos)
            frases.extend(motivos)
        else:
            texto = regras_titulo.normalizar(" ".join(doc.paginas))
            secoes, motivos = refinar_por_texto(codigo, secoes, texto)
            frases.extend(motivos)
        if tipo.pasta:
            frases.append("Pasta pelo TipoDocumento no Grafo 1.")
        else:
            frases.append("Pasta não cadastrada para o tipo no Grafo 1.")
        fora = sorted(set(secoes) & self._taxonomia.fora_do_escopo)
        frases.extend(
            f"Seção {n} fora do escopo da análise: documento só identificado e sinalizado."
            for n in fora
        )
        return Classificacao(
            documento_id=doc.id,
            tipo_codigo=codigo,
            secoes=secoes,
            pasta=tipo.pasta,
            camada=camada,
            confianca=confianca,
            justificativa=tuple(frases),
            fontes=(f"TipoDocumento:{codigo}", *(f"SecaoDeclaracao:{n}" for n in secoes)),
            evidencias=evidencias,
            fora_do_escopo=bool(fora),
        )

    def _abstencao(
        self, doc: DocumentoParaClassificar, motivo: str, candidatos: tuple[str, ...]
    ) -> Classificacao:
        return Classificacao(
            documento_id=doc.id,
            tipo_codigo=None,
            secoes=(),
            pasta=None,
            camada="nenhuma",
            confianca=0.0,
            justificativa=(motivo[0].upper() + motivo[1:] + ".",),
            fontes=tuple(f"TipoDocumento:{c}" for c in candidatos),
            candidatos=candidatos,
            abstencao=motivo,
        )


def _no_topo(achados: dict[str, Achado]) -> str | None:
    """O tipo cujo título está no topo, se os demais só casam bem mais abaixo."""
    ordem = sorted(achados.items(), key=lambda par: par[1].ordem)
    (codigo, primeiro), (_, segundo) = ordem[0], ordem[1]
    if primeiro.ordem < TOPO and segundo.ordem >= primeiro.ordem + FOLGA:
        return codigo
    return None
