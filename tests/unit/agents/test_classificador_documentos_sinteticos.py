"""Classificador sobre os PDFs sintéticos do Extrator (#120): PDF → ingestão → Extrator →
Classificador, contra o gabarito de seções do cenário que gerou cada documento.

Reproduz os dois defeitos que o Lince achou no #120, fora do holdout: o informe de PJ abstendo
por falso conflito com a previdência (o campo "Contribuições a entidades de previdência
complementar" do modelo da RFB) e o DARF de dezembro pago em fevereiro ou março recebendo a
seção 12.
"""

from __future__ import annotations

from collections import Counter

from irpf_ai.agents.classificador import taxonomia
from irpf_ai.agents.classificador.classificador import Classificador
from irpf_ai.agents.classificador.modelos import DocumentoParaClassificar
from irpf_ai.agents.extrator.extrator import extrair
from irpf_ai.core.security import pseudonimizar_cpf
from irpf_ai.pipelines import avaliacao_extrator as av
from irpf_ai.pipelines.documentos_sinteticos import DocSintetico, lote
from irpf_ai.pipelines.seed import DIR_PADRAO, carregar_seed

# Semente com os dois cenários: dezembro pago em janeiro e dezembro pago depois.
SEMENTE, N_POR_TIPO = 31, 10


def _classificavel(d: DocSintetico) -> DocumentoParaClassificar:
    entrada = av.ingerir(d)
    ext = extrair(entrada)
    return DocumentoParaClassificar(
        id=d.nome,
        paginas=tuple(p.texto for p in entrada.paginas),
        tipo_extraido=ext.tipo_codigo,
        extracao_status=ext.status,
        campos={nome: c.valor for nome, c in ext.campos.items()},
        membros=frozenset(pseudonimizar_cpf(c, av.CHAVE_AVALIACAO) for c in d.cpfs.values()),
    )


def test_documentos_sinteticos_do_extrator_saem_com_o_gabarito_de_secoes() -> None:
    classificador = Classificador(taxonomia.de_seed(carregar_seed(DIR_PADRAO)))
    docs = [
        d for d in lote(N_POR_TIPO, semente=SEMENTE) if d.armadilha is None and d.secoes is not None
    ]
    por_tipo: Counter[str] = Counter()
    dezembro: Counter[bool] = Counter()
    for d in docs:
        c = classificador.classificar(_classificavel(d))
        assert c.proposta, (d.nome, c.abstencao, c.candidatos)
        assert c.tipo_codigo == d.tipo, d.nome
        assert c.secoes == d.secoes, d.nome
        por_tipo[d.tipo] += 1
        periodo, pago = d.gabarito.get("periodo_apuracao"), d.gabarito.get("data_arrecadacao")
        if d.tipo == "TD-DARF" and getattr(periodo, "month", None) == 12:
            dezembro[getattr(pago, "month", None) == 1] += 1
    assert por_tipo["TD-INFORME-RENDIMENTOS-PJ"] == N_POR_TIPO  # nenhum abstém
    # os dois cenários de dezembro estão no lote
    assert dezembro[True]
    assert dezembro[False]
