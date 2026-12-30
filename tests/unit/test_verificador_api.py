"""Rotas do Verificador (#132, parte 2), com o motor e o grafo falsos."""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient

from irpf_ai.api.app import create_app
from irpf_ai.api.chat_service import NoAudit, NoMemory
from irpf_ai.api.deps import get_graph
from irpf_ai.api.routers import verificador as rotas
from irpf_ai.checks.verificador import decisoes
from irpf_ai.checks.verificador.apontamentos import (
    EvidenciaForaDoDossieError,
    Gravacao,
    RodadaUltrapassadaError,
)
from irpf_ai.checks.verificador.contrato import Achado, ValorComparado
from irpf_ai.checks.verificador.motor import (
    AvisoDossie,
    DossieInexistenteError,
    RegraInvalidaError,
    Relatorio,
    Resultado,
    Verificacao,
)
from irpf_ai.core.config import Settings
from tests.conftest import SESSAO_DE_TESTE, liberar_sessao

DOSSIE = "SINT-CT-001"
ITEM = "ItemPatrimonial:SINT-CT-001/apartamento-sp"
ID = "a" * 64
DOC = "Documento:" + "d" * 64
CPF = "123.456.789-09"


def _resultado(sinalizacoes: tuple[str, ...] = ()) -> Resultado:
    achado = Achado(
        verificacao="V02",
        alvo=ITEM,
        situacao="divergente",
        explicacao="Saldo do informe difere do declarado.",
        documentos=(DOC,),
        refs=("TipoDocumento:TD-ESCRITURA",),
        valores=(
            ValorComparado(
                campo="saldo",
                unidade="BRL",
                declarado=Decimal("10.00"),
                no_documento=Decimal("12.50"),
                ref_declarado="Saldo:declarado",
                ref_documento=DOC,
            ),
        ),
        status_grafo1=("aprovado",),
    )
    return Resultado(
        id=ID,
        dossie=DOSSIE,
        achado=achado,
        base_legal=("Dispositivo:lei-9250-art-25",),
        versao_regra="v02-0.1",
        sinalizacoes=sinalizacoes,
    )


def _relatorio() -> Relatorio:
    return Relatorio(
        dossie=DOSSIE,
        ano_calendario=2026,
        versao_motor="verificador-v0.3",
        verificacoes=(
            Verificacao(
                codigo="V02",
                nome="Bens",
                tipo="completude",
                status="aprovado",
                base_legal=(),
                implementada=True,
                vigente=True,
                versao_regra="v02-0.1",
            ),
        ),
        verificacoes_rejeitadas=(),
        apontamentos=(_resultado(),),
        sinalizados=(_resultado(("proposto",)),),
        rejeitados=(),
        inconclusivos=(),
    )


LIDO: dict[str, Any] = {
    "id": ID,
    "verificacao_codigo": "V02",
    "alvo": ITEM,
    "situacao": "pendente",
    "explicacao": "Imóvel sem escritura.",
    "refs": [ITEM, "TipoDocumento:TD-ESCRITURA"],
    "base_legal": ["Dispositivo:lei-9250-art-25"],
    "valores_json": json.dumps([{"campo": "saldo", "confere": False}]),
    "versao_carga": "verificador-v0.3",
    "versao_regra": "v02-0.1",
    "vigente": True,
    "motivo_encerramento": None,
    "decisao": "aberto",
    "motivo_decisao": None,
    "confirmado_por": None,
    "encerrado_em": None,
    "decidido_em": None,
    "atualizado_em": "2026-12-23T02:00:00Z",
    "documentos": ["d" * 64],
}


class _Falso:
    def __init__(self) -> None:
        self.relatorio: Relatorio | Exception = _relatorio()
        self.gravacao: Gravacao | Exception = Gravacao(gravados=1, encerrados=2)
        self.lidos: list[dict[str, Any]] | None = [dict(LIDO)]
        self.decisao: tuple[bool, str] | None = (True, "confirmado")
        self.chamadas: list[tuple[str, Any]] = []


@pytest.fixture
def falso(monkeypatch: pytest.MonkeyPatch) -> _Falso:
    f = _Falso()

    async def rodar(_graph: Any, dossie: str) -> Relatorio:
        f.chamadas.append(("rodar", dossie))
        if isinstance(f.relatorio, Exception):
            raise f.relatorio
        return f.relatorio

    async def gravar(_graph: Any, relatorio: Relatorio) -> Gravacao:
        if isinstance(f.gravacao, Exception):
            raise f.gravacao
        return f.gravacao

    async def listar(_graph: Any, dossie: str, *, so_vigentes: bool) -> Any:
        f.chamadas.append(("listar", (dossie, so_vigentes)))
        return f.lidos

    async def decidir(
        _graph: Any, apontamento: str, decisao: str, motivo: str | None, usuario: str
    ) -> Any:
        f.chamadas.append(("decidir", (apontamento, decisao, motivo, usuario)))
        return f.decisao

    async def precisao(_graph: Any) -> decisoes.Precisao:
        return decisoes.medir([{"verificacao": "V02", "decisao": "confirmado", "vigente": True}])

    monkeypatch.setattr(rotas.motor, "rodar", rodar)
    monkeypatch.setattr(rotas.apontamentos, "gravar", gravar)
    for nome, fn in {"listar": listar, "decidir": decidir, "precisao": precisao}.items():
        monkeypatch.setattr(rotas.decisoes, nome, fn)
    return f


@pytest.fixture
def client(settings: Settings, falso: _Falso) -> Iterator[TestClient]:
    app = liberar_sessao(create_app(settings, chat_memory=NoMemory(), chat_audit=NoAudit()))
    app.dependency_overrides[get_graph] = lambda: object()
    with TestClient(app) as c:
        yield c


# ------------------------------------------------------------------------------ rodar


def test_rodar_grava_e_separa_o_que_vira_pendencia(client: TestClient) -> None:
    r = client.post(f"/v1/dossies/{DOSSIE}/verificacoes")

    assert r.status_code == 200
    corpo = r.json()
    assert (corpo["gravados"], corpo["encerrados"]) == (1, 2)
    assert [v["codigo"] for v in corpo["verificacoes"]] == ["V02"]
    [ap] = corpo["apontamentos"]
    assert ap["refs"] == [ITEM, "TipoDocumento:TD-ESCRITURA", DOC, "Saldo:declarado"]
    assert ap["documentos"] == [DOC]
    assert ap["base_legal"] == ["Dispositivo:lei-9250-art-25"]
    assert (ap["valores"][0]["diferenca"], ap["valores"][0]["confere"]) == ("2.50", False)
    assert [s["sinalizacoes"] for s in corpo["sinalizados"]] == [["proposto"]]


def test_rodar_diz_quando_o_dossie_nao_tem_documentos_carregados(
    client: TestClient, falso: _Falso
) -> None:
    """#347: um resultado único do dossiê, com a contagem suprimida, e a verificação suspensa."""
    rel = _relatorio()
    falso.relatorio = rel.model_copy(update={
        "apontamentos": (), "sinalizados": (),
        "verificacoes": (rel.verificacoes[0].model_copy(update={"suspensa": True}),),
        "documentos_nao_carregados": AvisoDossie(
            dossie=DOSSIE, ref=f"Dossie:{DOSSIE}",
            mensagem=f"os documentos do dossiê {DOSSIE} ainda não foram carregados",
            suprimidos=(("V02", 4),)),
    })  # fmt: skip
    corpo = client.post(f"/v1/dossies/{DOSSIE}/verificacoes").json()
    assert corpo["documentos_nao_carregados"] == {
        "ref": f"Dossie:{DOSSIE}",
        "mensagem": f"os documentos do dossiê {DOSSIE} ainda não foram carregados",
        "suprimidos": {"V02": 4},
    }
    assert corpo["apontamentos"] == []
    assert corpo["verificacoes"][0]["suspensa"] is True


def test_rodar_com_documentos_nao_traz_o_aviso(client: TestClient) -> None:
    corpo = client.post(f"/v1/dossies/{DOSSIE}/verificacoes").json()
    assert corpo["documentos_nao_carregados"] is None
    assert corpo["verificacoes"][0]["suspensa"] is False


def test_rodar_le_de_novo_se_outra_rodada_gravou_no_meio(
    client: TestClient, falso: _Falso, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Um clique duplo, ou a orquestração ao mesmo tempo: o relatório velho não é gravado."""
    respostas: list[Gravacao | Exception] = [
        RodadaUltrapassadaError(DOSSIE), Gravacao(gravados=1, encerrados=0)
    ]  # fmt: skip

    async def gravar(_graph: Any, _relatorio: Relatorio) -> Gravacao:
        resposta = respostas.pop(0)
        if isinstance(resposta, Exception):
            raise resposta
        return resposta

    monkeypatch.setattr(rotas.apontamentos, "gravar", gravar)
    r = client.post(f"/v1/dossies/{DOSSIE}/verificacoes")
    assert (r.status_code, r.json()["gravados"]) == (200, 1)
    assert falso.chamadas == [("rodar", DOSSIE)] * 2


def test_rodar_desiste_com_409_se_sempre_houver_outra_rodada(
    client: TestClient, falso: _Falso
) -> None:
    falso.gravacao = RodadaUltrapassadaError(DOSSIE)
    r = client.post(f"/v1/dossies/{DOSSIE}/verificacoes")
    assert (r.status_code, r.json()["error"]["code"]) == (409, "verificacao_concorrente")
    assert falso.chamadas == [("rodar", DOSSIE)] * rotas.RODADAS_SEGUIDAS


def test_rodar_mostra_a_base_legal_pendente_e_o_motivo_da_sinalizacao(
    client: TestClient, falso: _Falso
) -> None:
    """Decisão do Maestro (#132): sem FUNDAMENTA aprovado o apontamento sai com a base pendente
    e a proposta à parte; o sinalizado diz qual elemento estrutural não está aprovado."""
    pendente = _resultado().model_copy(
        update={"base_legal": (), "base_legal_pendente": True,
                "base_legal_proposta": ("Dispositivo:lei-x-art-1",),
                "base_legal_ignorada": ("Dispositivo:lei-y-art-9 rejeitado",)}
    )  # fmt: skip
    sinalizado = _resultado(("proposto",)).model_copy(
        update={"motivos": ("TipoDocumento:TD-ESCRITURA proposto",)}
    )
    falso.relatorio = _relatorio().model_copy(
        update={"apontamentos": (pendente,), "sinalizados": (sinalizado,)}
    )
    corpo = client.post(f"/v1/dossies/{DOSSIE}/verificacoes").json()
    [ap] = corpo["apontamentos"]
    assert (ap["base_legal"], ap["base_legal_pendente"], ap["base_legal_proposta"]) == (
        [],
        True,
        ["Dispositivo:lei-x-art-1"],
    )
    assert ap["motivos"] == []
    assert ap["base_legal_ignorada"] == ["Dispositivo:lei-y-art-9 rejeitado"]  # só no rastro
    [si] = corpo["sinalizados"]
    assert si["motivos"] == ["TipoDocumento:TD-ESCRITURA proposto"]


def test_lista_traz_a_base_legal_pendente_e_o_no_antigo_vale_pela_base(
    client: TestClient, falso: _Falso
) -> None:
    falso.lidos = [
        dict(LIDO),  # gravado antes do campo: tem base, não está pendente
        dict(LIDO, id="b" * 64, base_legal=[], base_legal_pendente=True,
             base_legal_proposta=["Dispositivo:lei-x-art-1"]),
    ]  # fmt: skip
    antigo, novo = client.get(f"/v1/dossies/{DOSSIE}/apontamentos").json()
    assert (antigo["base_legal_pendente"], antigo["base_legal_proposta"]) == (False, [])
    assert (novo["base_legal_pendente"], novo["base_legal_proposta"]) == (
        True,
        ["Dispositivo:lei-x-art-1"],
    )


def test_rodar_dossie_inexistente_e_404(client: TestClient, falso: _Falso) -> None:
    falso.relatorio = DossieInexistenteError(DOSSIE)
    r = client.post(f"/v1/dossies/{DOSSIE}/verificacoes")
    assert (r.status_code, r.json()["error"]["code"]) == (404, "dossie_nao_encontrado")


@pytest.mark.parametrize(
    "erro",
    [RegraInvalidaError("V02: alvo repetido"), EvidenciaForaDoDossieError(DOSSIE, ["b" * 64])],
)
def test_regra_fora_do_contrato_e_500_sem_detalhe(
    client: TestClient, falso: _Falso, erro: Exception
) -> None:
    if isinstance(erro, RegraInvalidaError):
        falso.relatorio = erro
    else:
        falso.gravacao = erro
    r = client.post(f"/v1/dossies/{DOSSIE}/verificacoes")
    assert (r.status_code, r.json()["error"]["code"]) == (500, "verificador_inconsistente")
    assert "b" * 64 not in r.text
    assert "alvo repetido" not in r.text


def test_id_de_dossie_fora_do_formato_e_422(client: TestClient) -> None:
    assert client.post("/v1/dossies/..%2F/verificacoes").status_code in (404, 422)
    assert client.post("/v1/dossies/-x/verificacoes").status_code == 422


# ----------------------------------------------------------------------------- listar


def test_lista_os_vigentes_com_documentos_e_valores(client: TestClient, falso: _Falso) -> None:
    r = client.get(f"/v1/dossies/{DOSSIE}/apontamentos")

    assert r.status_code == 200
    [ap] = r.json()
    assert (ap["verificacao"], ap["decisao"], ap["vigente"]) == ("V02", "aberto", True)
    assert ap["documentos"] == [DOC]
    assert ap["valores"] == [{"campo": "saldo", "confere": False}]
    assert falso.chamadas == [("listar", (DOSSIE, True))]


def test_lista_tambem_os_encerrados_quando_pedido(client: TestClient, falso: _Falso) -> None:
    client.get(f"/v1/dossies/{DOSSIE}/apontamentos", params={"vigentes": "false"})
    assert falso.chamadas == [("listar", (DOSSIE, False))]


def test_lista_de_dossie_inexistente_e_404(client: TestClient, falso: _Falso) -> None:
    falso.lidos = None
    assert client.get(f"/v1/dossies/{DOSSIE}/apontamentos").status_code == 404


# ---------------------------------------------------------------------------- decidir


def test_confirmacao_usa_o_usuario_da_sessao(client: TestClient, falso: _Falso) -> None:
    r = client.post(f"/v1/apontamentos/{ID}/decisao", json={"decisao": "confirmado"})

    assert r.status_code == 200
    assert r.json() == {"id": ID, "decisao": "confirmado"}
    assert falso.chamadas == [("decidir", (ID, "confirmado", None, SESSAO_DE_TESTE.usuario))]


@pytest.mark.parametrize("motivo", [None, "", "   "])
def test_descarte_exige_motivo(client: TestClient, falso: _Falso, motivo: str | None) -> None:
    corpo: dict[str, Any] = {"decisao": "descartado", "motivo": motivo}
    assert client.post(f"/v1/apontamentos/{ID}/decisao", json=corpo).status_code == 422
    assert falso.chamadas == []


def test_motivo_vai_ao_grafo_sem_cpf_em_claro(client: TestClient, falso: _Falso) -> None:
    falso.decisao = (True, "descartado")
    corpo = {"decisao": "descartado", "motivo": f"  Informe do titular {CPF} já entregue.  "}

    r = client.post(f"/v1/apontamentos/{ID}/decisao", json=corpo)

    assert r.status_code == 200
    [(_, (_, _, motivo, _))] = falso.chamadas
    assert CPF not in motivo
    assert "12345678909" not in motivo
    assert motivo.startswith("Informe do titular")


def test_apontamento_encerrado_e_409_e_inexistente_e_404(client: TestClient, falso: _Falso) -> None:
    corpo = {"decisao": "confirmado"}
    falso.decisao = (False, "aberto")
    r = client.post(f"/v1/apontamentos/{ID}/decisao", json=corpo)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "apontamento_encerrado")
    falso.decisao = None
    assert client.post(f"/v1/apontamentos/{ID}/decisao", json=corpo).status_code == 404


def test_decisao_fora_do_contrato_e_422(client: TestClient) -> None:
    url = f"/v1/apontamentos/{ID}/decisao"
    assert client.post(url, json={"decisao": "aceito"}).status_code == 422
    assert client.post(url, json={"decisao": "confirmado", "x": 1}).status_code == 422
    assert (
        client.post("/v1/apontamentos/xyz/decisao", json={"decisao": "confirmado"}).status_code
        == 422
    )


# --------------------------------------------------------------------------- precisão


def test_precisao_pela_rota(client: TestClient) -> None:
    corpo = client.get("/v1/verificador/precisao").json()
    assert (corpo["confirmados"], corpo["precisao"]) == (1, 1.0)


def test_medir_precisao_por_verificacao() -> None:
    linhas = [
        {"verificacao": "V02", "decisao": "confirmado", "vigente": True},
        {"verificacao": "V02", "decisao": "confirmado", "vigente": False},
        {"verificacao": "V02", "decisao": "descartado", "vigente": True},
        {"verificacao": "V02", "decisao": "aberto", "vigente": True},
        {"verificacao": "V02", "decisao": "aberto", "vigente": False},  # encerrado: não conta
        {"verificacao": "V04", "decisao": "aberto", "vigente": True},
    ]

    m = decisoes.medir(linhas)

    assert (m.confirmados, m.descartados, m.abertos, m.precisao) == (2, 1, 2, 0.6667)
    v02, v04 = m.por_verificacao
    assert (v02.verificacao, v02.precisao, v02.abertos) == ("V02", 0.6667, 1)
    assert (v04.verificacao, v04.precisao, v04.abertos) == ("V04", None, 1)


def test_sinalizado_fica_fora_da_precisao_e_conta_a_parte() -> None:
    """ADR 0014: atenção humana não é pendência; não entra na precisão de pendências."""
    linhas = [
        {"verificacao": "V02", "decisao": "confirmado", "vigente": True, "situacao": "pendente"},
        {"verificacao": "V02", "decisao": "descartado", "vigente": True, "situacao": "divergente"},
        {"verificacao": "V15", "decisao": "confirmado", "vigente": True, "situacao": "sinalizado"},
        {"verificacao": "V15", "decisao": "descartado", "vigente": True, "situacao": "sinalizado"},
        {"verificacao": "V15", "decisao": "aberto", "vigente": True, "situacao": "sinalizado"},
    ]

    m = decisoes.medir(linhas)

    assert (m.confirmados, m.descartados, m.abertos, m.precisao) == (1, 1, 0, 0.5)
    assert (m.atencao.cientes, m.atencao.descartados, m.atencao.abertos) == (1, 1, 1)
    v02, v15 = m.por_verificacao
    assert (v15.verificacao, v15.confirmados, v15.precisao) == ("V15", 0, None)
    assert (v15.atencao.cientes, v15.atencao.descartados, v15.atencao.abertos) == (1, 1, 1)
    assert v02.atencao.cientes == 0


def test_verificacao_so_com_encerrados_sem_decisao_fica_fora_da_precisao() -> None:
    linhas = [
        {"verificacao": "V02", "decisao": "confirmado", "vigente": True},
        {"verificacao": "V11", "decisao": "aberto", "vigente": False},
        {"verificacao": "V11", "decisao": None, "vigente": False},
    ]

    m = decisoes.medir(linhas)

    assert [p.verificacao for p in m.por_verificacao] == ["V02"]
    assert (m.confirmados, m.descartados, m.abertos, m.precisao) == (1, 0, 0, 1.0)


def test_a_rota_registra_as_regras_no_motor() -> None:
    """Sem o import do pacote de regras, o POST rodaria o motor com o registro vazio. Em outro
    processo, para nenhum import de outro teste mascarar a falta."""
    codigo = (
        "import irpf_ai.api.routers.verificador\n"
        "from irpf_ai.checks.verificador.contrato import REGRAS\n"
        "print(' '.join(sorted(REGRAS)))"
    )
    saida = subprocess.run(  # noqa: S603  (o próprio Python, código fixo)
        [sys.executable, "-c", codigo], capture_output=True, text=True, timeout=60, check=True
    )
    assert "V04" in saida.stdout.split()


# ------------------------------------------------------------------------------ sessão


def test_rotas_exigem_sessao(settings: Settings, falso: _Falso) -> None:
    app = create_app(settings, chat_memory=NoMemory(), chat_audit=NoAudit())
    app.dependency_overrides[get_graph] = lambda: object()
    with TestClient(app) as c:
        assert c.post(f"/v1/dossies/{DOSSIE}/verificacoes").status_code == 401
        assert c.get(f"/v1/dossies/{DOSSIE}/apontamentos").status_code == 401
        corpo = {"decisao": "confirmado"}
        assert c.post(f"/v1/apontamentos/{ID}/decisao", json=corpo).status_code == 401
        assert c.get("/v1/verificador/precisao").status_code == 401
    assert falso.chamadas == []
