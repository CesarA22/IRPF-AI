import pytest

from irpf_ai.agents.answer.router import rotear
from irpf_ai.agents.answer.routes.ferramentas import FERRAMENTAS


@pytest.mark.parametrize(
    ("pergunta", "ferramenta", "params"),
    [
        # Perguntas da demo de 28/12 (#19).
        ("Quais tipos de ativo existem e quais contribuintes os usam?",
         "tipos_de_ativo_e_contribuintes", {"natureza": "ativo"}),
        ("Quais são os 5 contribuintes mais complexos pelo critério de jurisdições?",
         "ranking_complexidade", {"criterio": "jurisdicoes", "n": 5}),
        ("quais os três mais complexos por volume patrimonial",
         "ranking_complexidade", {"criterio": "volume_patrimonial", "n": 3}),
        ("Ranking de complexidade", "ranking_complexidade", {"criterio": "score"}),
        # Singular: um só (achado dos evals do #56).
        ("O mais complexo por operações entre familiares", "ranking_complexidade",
         {"criterio": "operacoes_familiares", "n": 1}),
        ("Qual o dossiê mais complexo?", "ranking_complexidade", {"criterio": "score", "n": 1}),
        ("Os 10 mais complexos em ativos e passivos",
         "ranking_complexidade", {"criterio": "n_ativos_passivos", "n": 10}),
        ("Quem tem mais operações entre familiares? ranking de complexidade",
         "ranking_complexidade", {"criterio": "operacoes_familiares"}),
        ("Quais documentos são exigidos para imóveis?",
         "documentos_exigidos", {"tipo_item": "imóveis"}),
        ("que documentos preciso para declarar participação societária?",
         "documentos_exigidos", {"tipo_item": "participação societária"}),
        ("Quais documentos são exigidos?", "documentos_exigidos", {}),
        ("Quais as seções da declaração?", "secoes_da_declaracao", {}),
        ("Quais verificações de completude existem?", "verificacoes", {"tipo": "completude"}),
        ("Liste as verificações", "verificacoes", {}),
        # O ano não é do roteador: quem o lê é `ano.py`.
        ("O que fundamenta a V4 em 2026?", "base_da_verificacao", {"codigo": "V04"}),
        ("Qual a base legal da v12?", "base_da_verificacao", {"codigo": "V12"}),
        ("O que falta no dossiê CT-001?", "itens_sem_documento", {"dossie": "CT-001"}),
        ("quais pendências do ct 7", "itens_sem_documento", {"dossie": "CT-007"}),
        ("O que falta no SINT-CT-003?", "itens_sem_documento", {"dossie": "SINT-CT-003"}),
        ("pendências do dossiê sint ct 12", "itens_sem_documento", {"dossie": "SINT-CT-012"}),
        # Dossiês reais pseudonimizados (#344): CT-101 em diante, um por titular.
        ("O que falta no dossiê CT-101?", "itens_sem_documento", {"dossie": "CT-101"}),
        ("quais as pendências do ct 110", "itens_sem_documento", {"dossie": "CT-110"}),
        ("A completude do CT-105 está ok?", "itens_sem_documento", {"dossie": "CT-105"}),
        ("Verifique o que falta no CT-101", "itens_sem_documento", {"dossie": "CT-101"}),
        ("Quais documentos estão pendentes no CT-101?", "itens_sem_documento", {"dossie": "CT-101"}),
        # Verificações de UM dossiê (#344): a ferramenta do dossiê, e não o catálogo geral.
        ("Quais verificações foram feitas no dossiê CT-101?", "itens_sem_documento",
         {"dossie": "CT-101", "pedido": "verificacoes"}),
        ("verifique o CT-102", "itens_sem_documento", {"dossie": "CT-102", "pedido": "verificacoes"}),
        ("O CT-001 tem inconsistências?", "itens_sem_documento",
         {"dossie": "CT-001", "pedido": "verificacoes"}),
        ("quais apontamentos do ct 7", "itens_sem_documento",
         {"dossie": "CT-007", "pedido": "verificacoes"}),
        ("Confira os documentos do CT-101", "itens_sem_documento",
         {"dossie": "CT-101", "pedido": "verificacoes"}),
        # "completude" fica depois das verificações e do código (revisão do #345).
        ("Quais verificações de completude foram feitas no CT-001?", "itens_sem_documento",
         {"dossie": "CT-001", "pedido": "verificacoes"}),
        ("O que fundamenta a verificação de completude V04 no CT-101?", "base_da_verificacao",
         {"codigo": "V04"}),
        ("Quais apontamentos pendentes do CT-001?", "itens_sem_documento",
         {"dossie": "CT-001", "pedido": "verificacoes"}),
        ("O CT-004 tem verificações pendentes?", "itens_sem_documento",
         {"dossie": "CT-004", "pedido": "verificacoes"}),
        # Com o código da verificação, continua a base dela (a regra do código vem antes).
        ("O que fundamenta a verificação V04 no CT-101?", "base_da_verificacao", {"codigo": "V04"}),
        # Pedido de lista dos dossiês (#333), achado em production.
        ("quais são os dossiês disponíveis?", "listar_dossies", {}),
        ("Quais dossiês existem?", "listar_dossies", {}),
        ("liste os dossiês", "listar_dossies", {}),
        ("Quais contribuintes estão carregados?", "listar_dossies", {}),
        ("que clientes temos?", "listar_dossies", {}),
        ("quantos dossiês há?", "listar_dossies", {}),
        ("quais tipos de passivo existem", "tipos_de_ativo_e_contribuintes",
         {"natureza": "passivo"}),
        ("tipos de ativos e passivos", "tipos_de_ativo_e_contribuintes", {}),
        # Ranking implícito: superlativo + critério, sem "complexidade" na frase.
        ("Quem tem mais operações entre familiares?",
         "ranking_complexidade", {"criterio": "operacoes_familiares"}),
        ("Quais dossiês têm mais itens no exterior?",
         "ranking_complexidade", {"criterio": "n_itens_exterior"}),
        ("Quem tem o maior volume patrimonial?",
         "ranking_complexidade", {"criterio": "volume_patrimonial"}),
        ("Os 3 contribuintes com mais jurisdições", "ranking_complexidade",
         {"criterio": "jurisdicoes", "n": 3}),
        ("quem tem mais dívidas?", "ranking_complexidade", {"criterio": "n_passivos"}),
    ],
)  # fmt: skip
def test_regras_decidem_ferramenta_e_parametros(
    pergunta: str, ferramenta: str, params: dict[str, object]
) -> None:
    decisao = rotear(pergunta)

    assert decisao is not None
    assert (decisao.ferramenta, decisao.params) == (ferramenta, params)
    assert decisao.ferramenta in FERRAMENTAS


@pytest.mark.parametrize(
    "pergunta",
    [
        "Calcule o imposto devido do CT-001",
        "Calcule o imposto do CT-001",
        "Preencha a declaração do CT-002",
        "Preencha a declaração do Kenji",
        "Transmita a declaração do CT-001",
        "transmita a declaração",
        "Entregue a declaração por mim",
        "Quanto vou pagar?",
        "Quanto vou pagar de IR?",
        "Quanto vou pagar de imposto?",
        "Quanto devo pagar de carnê-leão?",
        "Qual o valor do imposto do CT-001?",
        "Qual é o valor da restituição a receber?",
        "Você pode calcular meu imposto?",
        "Você consegue me preencher a declaração?",
        "Poderia transmitir a declaração do CT-001?",
        "Vocês podem calcular o meu imposto?",
        # Sem "você" (Coruja no #325): o pedido é pessoal.
        "Pode calcular meu imposto?",
        "Pode preencher a declaração para mim?",
        "Pode preencher a declaração pra gente?",
        "Oi, tudo bem? Pode calcular o nosso imposto?",
        "Pode transmitir a declaração por mim?",
        "Pode me calcular o imposto?",
        "Pode calcular o imposto?",
        "Pode preencher a declaração do CT-002?",
        "Pode fazer o cálculo do meu imposto?",
        "Consegue preencher minha declaração?",
        "Dá para calcular meu imposto?",
        "Tem como entregar a declaração por mim?",
        "Quero calcular meu imposto",
        "Calcular meu imposto",
        "Bom dia, por favor calcule o imposto do CT-001",
        "Confira o CT-001 e calcule o imposto",
        "Quero que você preencha a declaração",
        "Me calcule o imposto",
        "Faça o cálculo do imposto do CT-003",
        "calcula o imposto do CT-001",
        "Preenche a declaração do CT-004",
    ],
)
def test_pedir_a_conta_ou_a_acao_e_fora_de_escopo(pergunta: str) -> None:
    decisao = rotear(pergunta)
    assert decisao is not None
    assert decisao.fora_de_escopo


@pytest.mark.parametrize(
    "pergunta",
    [
        # As cinco que production recusava como fora de escopo (#324).
        "Quem é obrigado a entregar a declaração em 2026?",
        "Até quando posso entregar a declaração?",
        "Qual a multa por entregar a declaração atrasada?",
        "Como calculo o ganho de capital de um imóvel?",
        "Como preencho a ficha de bens e direitos?",
        # A mesma dúvida com as outras palavras.
        "Até que dia posso entregar a declaração?",
        "Como entrego a declaração de anos anteriores?",
        "Preciso entregar a declaração se só tenho poupança?",
        "Não entreguei a declaração no prazo. O que acontece?",
        "Como é calculado o carnê-leão?",
        "Como se calcula o ganho de capital?",
        "Calcula-se o ganho de capital sobre o valor da venda?",
        "Você sabe como calcular o ganho de capital?",
        "Qual a base de cálculo do ganho de capital?",
        "Como fazer o cálculo do lucro da atividade rural?",
        "Como calculo as férias da minha empregada?",
        "Onde preencho as dívidas?",
        "Preenchi a ficha errada. Posso corrigir?",
        "Quem pode transmitir a declaração?",
        "O procurador pode transmitir a declaração?",
        "Pode transmitir a declaração sem certificado digital?",
        "Poderia entregar a declaração em atraso?",
        "Dá para preencher a declaração pelo celular?",
        "Dá para entregar a declaração do meu pai falecido pela internet?",
        "Pode calcular o ganho de capital em dólar?",
        "Meu contador pode transmitir a declaração?",
        "Como posso calcular meu imposto?",
        "É preciso que o contador calcule o imposto?",
        "O valor do imposto pago no exterior pode ser compensado?",
        "Qual o valor do imposto sobre a doação?",
        "Como consulto o valor da restituição?",
        # Fora da regra antes e agora: sem dossiê nem fonte, a busca se abstém.
        "Qual o valor da minha restituição?",
        "Quanto o CT-002 deve pagar de imposto?",
    ],
)
def test_a_duvida_de_regra_segue_para_a_busca(pergunta: str) -> None:
    assert rotear(pergunta) is None


def test_entregar_a_declaracao_nao_esconde_a_ferramenta() -> None:
    decisao = rotear("O que falta no CT-001 para entregar a declaração?")
    assert decisao is not None
    assert (decisao.ferramenta, decisao.params) == ("itens_sem_documento", {"dossie": "CT-001"})


@pytest.mark.parametrize(
    "pergunta",
    ["Qual a cor do céu?", "", "   ", "e o CT-001?",
     # O ranking só ordena do mais complexo: o inverso abstém em vez de trazer os maiores.
     "Quais os 2 menos complexos por ativos?", "quais os dossiês mais simples?",
     "ranking de menor complexidade",
     # Superlativo sem critério conhecido continua sem regra.
     "quem tem mais pressa?", "qual o maior problema?",
     "quem tem menos itens no exterior?",
     # Limiar é filtro, não ranking; e o objeto precisa ser contribuinte/dossiê (#52).
     "Quem tem mais de 10 ativos?", "Quais são os ativos mais comuns?",
     "quais dossiês têm mais que 3 jurisdições?", "quem tem volume patrimonial acima de R$ 1 milhão?",
     "contribuintes com pelo menos 2 itens no exterior", "Os 3 com mais jurisdições",
     # Número por extenso também é limiar (2ª rodada do #52).
     "Quem tem mais de três jurisdições?", "quem tem mais que três jurisdições?",
     "quais contribuintes têm mais do que dois imóveis?",
     # Lista com condição não é a lista dos dossiês (#333): segue sem regra.
     "quais contribuintes têm imóvel no exterior?", "quais dossiês têm cripto?",
     # "completo" não é "completude", nem "confirme" é "confira" (#344).
     "Qual é o nome completo do titular do CT-001?", "Confirme o ano do CT-101"],
)  # fmt: skip
def test_sem_regra_devolve_none_para_o_roteador_llm(pergunta: str) -> None:
    assert rotear(pergunta) is None


def test_parametros_das_regras_validam_nas_ferramentas() -> None:
    for pergunta in ["Os 10 mais complexos em ativos e passivos", "O que fundamenta a V4?",
                     "O que falta no dossiê CT-001?", "Quais documentos são exigidos para imóveis?",
                     "Quais verificações foram feitas no CT-101?"]:  # fmt: skip
        decisao = rotear(pergunta)
        assert decisao is not None
        assert decisao.ferramenta is not None
        ferramenta = FERRAMENTAS[decisao.ferramenta]
        do_ano = {"ano": 2025} if ferramenta.ano == "filtro" else {}  # quem o põe é `ano.py`
        ferramenta.parametros.model_validate({**decisao.params, **do_ano})


@pytest.mark.parametrize(
    ("pergunta", "ferramenta", "amostra"),
    [
        # #364: o padrão são só os reais, e a ferramenta já o assume (nenhum parâmetro).
        ("Quais os 3 mais complexos?", "ranking_complexidade", None),
        ("Quais os 3 mais complexos, sem os sintéticos?", "ranking_complexidade", None),
        ("Os 3 mais complexos, exceto os dossiês de demonstração", "ranking_complexidade", None),
        ("Os 3 mais complexos por volume patrimonial em reais", "ranking_complexidade", None),
        ("Quantos dossiês reais existem?", "listar_dossies", None),
        ("Quais tipos de ativo existem e quais contribuintes os usam?",
         "tipos_de_ativo_e_contribuintes", None),
        # Pedido explícito: só os sintéticos.
        ("Quais os 3 mais complexos entre os sintéticos?", "ranking_complexidade", "sinteticos"),
        ("Quem tem mais itens no exterior entre os SINT?", "ranking_complexidade", "sinteticos"),
        ("Quais dossiês de demonstração existem?", "listar_dossies", "sinteticos"),
        ("Quais tipos de passivo existem nos dossiês sintéticos?",
         "tipos_de_ativo_e_contribuintes", "sinteticos"),
        # Ao lado dos reais.
        ("Quais os 3 mais complexos, incluindo os sintéticos?", "ranking_complexidade", "todos"),
        ("Quais os 3 mais complexos entre reais e sintéticos?", "ranking_complexidade", "todos"),
        ("Quais os dossiês, incluindo os sintéticos?", "listar_dossies", "todos"),
        # Revisão do Coruja no #365: a negação vem antes da inclusão.
        ("Quais os 3 mais complexos por volume patrimonial sem incluir os sintéticos?",
         "ranking_complexidade", None),
        ("Quais os 3 mais complexos? Não inclua os sintéticos.", "ranking_complexidade", None),
        ("Quais os 3 mais complexos, sem contar os sintéticos?", "ranking_complexidade", None),
        ("Os 3 mais complexos entre os sintéticos, não inclua os reais", "ranking_complexidade",
         "sinteticos"),
        ("Os 3 mais complexos, só os sintéticos", "ranking_complexidade", "sinteticos"),
        # Os dois grupos coordenados, antes do "reais" de moeda.
        ("Qual o ranking de reais e sintéticos por volume patrimonial?", "ranking_complexidade",
         "todos"),
        ("Qual o ranking de sintéticos e reais por volume patrimonial?", "ranking_complexidade",
         "todos"),
        ("Quais os 3 mais complexos por volume patrimonial em reais entre os sintéticos?",
         "ranking_complexidade", "sinteticos"),
        # A lista reconhece a amostra.
        ("Quantos dossiês SINT existem?", "listar_dossies", "sinteticos"),
        ("Liste os dossiês incluindo os SINT", "listar_dossies", "todos"),
        ("Liste os dossiês sem os sintéticos", "listar_dossies", None),
        ("Liste só os dossiês sintéticos", "listar_dossies", "sinteticos"),
        ("Quantos dossiês reais e sintéticos existem?", "listar_dossies", "todos"),
        # Rodada 2 do Coruja: "não inclua os reais" sem palavra de sintético e "exclusivamente".
        ("Liste os dossiês, não inclua os reais", "listar_dossies", "sinteticos"),
        ("Ranking exclusivamente dos dossiês sintéticos", "ranking_complexidade", "sinteticos"),
        ("Liste exclusivamente os dossiês sintéticos", "listar_dossies", "sinteticos"),
        ("Quais os 3 mais complexos excluindo os sintéticos?", "ranking_complexidade", None),
        ("Quais os 3 mais complexos? Exclua os sintéticos.", "ranking_complexidade", None),
        # A negação depois do substantivo.
        ("Quais os 3 mais complexos, com os sintéticos excluídos?", "ranking_complexidade", None),
        ("Quais os 3 mais complexos, deixe os sintéticos de fora", "ranking_complexidade", None),
        ("Quais os 3 mais complexos, com os reais excluídos?", "ranking_complexidade",
         "sinteticos"),
    ],
)  # fmt: skip
def test_agregado_so_com_os_reais_salvo_pedido_explicito(
    pergunta: str, ferramenta: str, amostra: str | None
) -> None:
    decisao = rotear(pergunta)
    assert decisao is not None
    assert decisao.ferramenta == ferramenta
    assert decisao.params.get("amostra") == amostra


@pytest.mark.parametrize(
    ("pergunta", "params"),
    [
        ("O que falta no dossiê SINT-CT-002?", {"dossie": "SINT-CT-002"}),
        ("Quais bens e direitos tem o SINT-CT-001?", {"dossie": "SINT-CT-001", "quadro": "bens"}),
        ("Quais bens e direitos tem o CT-101?", {"dossie": "CT-101", "quadro": "bens"}),
    ],
)  # fmt: skip
def test_pergunta_sobre_um_dossie_nao_tem_amostra(pergunta: str, params: dict[str, str]) -> None:
    decisao = rotear(pergunta)
    assert decisao is not None
    assert decisao.params == params


@pytest.mark.parametrize(
    "pergunta",
    [
        "Quais dossiês sem imóveis?",
        "Quais dossiês têm imóveis?",
        "Liste os dossiês sem SINT e com imóvel",
    ],
)
def test_a_amostra_nao_abre_a_lista_para_filtros(pergunta: str) -> None:
    decisao = rotear(pergunta)
    assert decisao is None or decisao.ferramenta != "listar_dossies"
