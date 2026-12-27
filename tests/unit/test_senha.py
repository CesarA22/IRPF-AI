"""Política de senha das contas (#201, ADR 0015; decisões do Maestro no #251 e na #201).

Os casos cobrem cada regra e os mutantes da revisão adversarial antes do PR (tamanho contado
antes do NFKC, máximo com >=, forma sem espaços, login com maiúsculas, nome sem espaços, conta
inexistente sem argon2, precisa_novo_hash invertido, temporária e atual sem NFKC, hash sem NFKC,
letras descendentes, validade da temporária e alfabeto sem caracteres que se confundem).
"""

import asyncio
import contextlib
import unicodedata
from datetime import UTC, datetime, timedelta

import pytest
from argon2 import PasswordHasher

from irpf_ai.core import senha as modulo
from irpf_ai.core.senha import (
    DERIVADO_MINIMO,
    MINIMO_UTIL,
    REPETICAO_MAXIMA,
    SENHA_MAXIMA,
    SENHA_MINIMA,
    SENHAS_COMUNS,
    TEMPORARIA_MINIMA,
    TEMPORARIA_VALIDADE_H,
    SenhaMalformadaError,
    SenhaRecusadaError,
    aquecer,
    conferir_hash,
    conferir_hash_async,
    conferir_politica,
    conferir_sem_conta,
    conferir_sem_conta_async,
    expiracao_da_temporaria,
    gerar_hash,
    gerar_hash_async,
    gerar_temporaria,
    normalizar,
    precisa_novo_hash,
    senhas_comuns,
)

LOGIN, NOME = "consultor.um", "Maria Aparecida da Silva Santos"
# 128 caracteres de frase, sem repetição nem sequência
FRASE_128 = (
    "no meio do caminho tinha uma pedra, tinha uma pedra no meio do caminho; nunca me "
    "esquecerei desse acontecimento na vida de minhas retinas tao fatigadas"
)[:128]


def _codigo(
    senha: str,
    *,
    usuario: str = LOGIN,
    nome: str = NOME,
    temporaria: str | None = None,
    atual: str | None = None,
) -> str | None:
    try:
        conferir_politica(senha, usuario=usuario, nome=nome, temporaria=temporaria, atual=atual)
    except SenhaRecusadaError as erro:
        recusa = erro
    else:
        return None
    assert senha not in str(recusa)  # nunca ecoa a senha
    return recusa.codigo


def test_constantes_da_politica() -> None:
    assert (SENHA_MINIMA, SENHA_MAXIMA, MINIMO_UTIL) == (15, 128, 8)
    assert (DERIVADO_MINIMO, REPETICAO_MAXIMA) == (6, 5)
    assert (TEMPORARIA_MINIMA, TEMPORARIA_VALIDADE_H) == (20, 72)


@pytest.mark.parametrize(
    "senha",
    [
        "cavalo bateria grampo correto",  # frase-senha com espaços
        "ação é ótima, mas o café esfriou",  # Unicode imprimível
        "🦉 coruja noturna no telhado 🦉",
        "uma salada de frutas tropicais",  # login curto ("sala") não conta como derivado
        FRASE_128,  # o máximo exato passa
    ],
)
def test_senha_boa_passa(senha: str) -> None:
    usuario = "sala" if "salada" in senha else LOGIN
    assert _codigo(senha, usuario=usuario) is None


# ------------ tamanho: code points DEPOIS do NFKC, com os espaços


def test_tamanho_conta_depois_do_nfkc() -> None:
    # 13 digitados, 16 depois do NFKC ("km final da fila")
    assert _codigo("\u339e \ufb01nal da \ufb01la") is None
    # 16 digitados, 8 depois do NFKC (o acento combinante se junta à letra)
    assert _codigo("a\u0301" * 8) == "senha_curta"


def test_limites_minimo_e_maximo() -> None:
    assert _codigo("minha senha boa") is None  # 15
    assert _codigo("minha senha bo") == "senha_curta"  # 14
    assert _codigo(FRASE_128) is None  # 128
    assert _codigo(FRASE_128 + "x") == "senha_longa"  # 129


@pytest.mark.parametrize(
    "senha",
    [
        "senha" + " " * 10,  # 15 com os espaços, 5 visíveis
        "z" + " " * 14,
        "abc" + "\u200b" * 12,  # invisível de formatação (Cf)
        " " * 15,
        "\u3000" * 15,
        "x" + " \u2028" * 7,  # brancos alternados: sem repetição, mas só 1 visível
    ],
)
def test_menos_de_8_visiveis_e_senha_curta(senha: str) -> None:
    """Decisão do Maestro na #201: sem os espaços e os invisíveis (Cf), sobram menos de 8, e o
    motivo, para a pessoa, é tamanho."""
    assert _codigo(senha) == "senha_curta"


# ------------ comum: lista, palavra com sufixo, teclado, repetição, sequência, enchimento


@pytest.mark.parametrize(
    "senha",
    [
        "123456789012345",
        "PasswordPassword",  # da lista, sem diferenciar caixa
        "password password",  # com espaço: a forma reduzida casa
        "password.......",  # completada com separadores: reduz a "password"
        "senha1234567890",  # palavra comum com sufixo simples
        "password1234567",
        "brasil123456789",
        "minhasenha12345",
        "Senha@123456789",
        "qwertyuiopasdfg",  # teclado
        "1q2w3e4r5t6y7u8i",
        "senhasenhasenha",  # repetição
        "senha123senha123",
        "brasilbrasilbrasil",
        "passwordpasswordpassword",
        "1234567812345678",
        "abcabcabcabcabcab",
        "x" + "abc" * 5,  # repetição com um caractere a mais no começo
        "abcdefghijklmnop",  # sequência
        "ponmlkjihgfedcba",  # letras descendentes
        "987654321098765",  # algarismos descendentes, com volta
        "123456789012345!",  # sequência com símbolo no fim
        "z" + "!" * 14,  # o mesmo caractere 5 vezes seguidas (enchimento)
        "boa frase,,,,,, aqui",
        "correcthorsebat",  # prefixo de 15 de uma entrada longa
        "correct horse battery staple",  # só a lista na forma reduzida pega
        "mnbvcxzlkjhgfdsa",  # fileira do teclado ao contrário, fora da lista
        "5tgb6yhn7ujm8ik9",  # diagonal do teclado, fora da lista
        "corinthians12345",  # palavra comum com sufixo, fora da lista
        "receitafederal2027",  # palavra comum com o ano
    ],
)
def test_senha_comum_e_recusada(senha: str) -> None:
    assert _codigo(senha) == "senha_comum"


# ------------ igual ao usuário: igual, contida, ou contendo o login ou uma parte do nome


@pytest.mark.parametrize(
    ("senha", "usuario", "nome"),
    [
        ("consultor.um", LOGIN, NOME),  # igual ao login (curta, mas a igualdade vem antes)
        ("consultor.um", "Consultor.Um", NOME),  # login com maiúsculas
        ("Maria Aparecida da Silva Santos", LOGIN, NOME),  # igual ao nome
        ("ana lia souza", LOGIN, "Ana Lia Souza"),  # igual ao nome, só com partes curtas
        ("aparecida da silva", LOGIN, NOME),  # contida no nome
        ("aparecidadasilva", LOGIN, NOME),  # contida no nome sem os espaços
        ("aparecida santos", "maria.aparecida.santos", "Outra Pessoa"),  # contida no login
        ("consultorum12345", LOGIN, NOME),  # contém o login sem a pontuação (derivado)
        ("consultor.um-2026-forte", "Consultor.Um", NOME),
        ("os santos do jardim florido", LOGIN, NOME),  # contém uma parte do nome com 6+
        ("conceicao das flores amarelas", LOGIN, "Conceição Antônia"),  # sem acento
    ],
)
def test_senha_parecida_com_login_ou_nome_e_recusada(senha: str, usuario: str, nome: str) -> None:
    assert _codigo(senha, usuario=usuario, nome=nome) == "senha_igual_usuario"


def test_parte_curta_do_nome_nao_conta() -> None:
    """Só as partes do nome com 6 ou mais caracteres (decisão do Maestro): "Ana" dentro de
    "banana" não recusa a frase."""
    assert _codigo("banana com canela e mel", nome="Ana Lia Souza") is None


# ------------ temporária e atual


def test_senha_igual_a_temporaria_e_recusada() -> None:
    temporaria = gerar_temporaria()

    assert _codigo(temporaria, temporaria=temporaria) == "senha_igual_temporaria"
    # sem os hífens e em outra caixa, ainda é a temporária
    assert _codigo(temporaria.replace("-", "").upper(), temporaria=temporaria) == (
        "senha_igual_temporaria"
    )
    assert _codigo("outra frase bem diferente", temporaria=temporaria) is None


def test_senha_igual_a_atual_e_recusada() -> None:
    atual = "cavalo bateria grampo correto"

    assert _codigo(atual, atual=atual) == "senha_igual_atual"
    assert _codigo("Cavalo Bateria Grampo Correto", atual=atual) == "senha_igual_atual"
    assert _codigo("cavalo bateria grampo errado", atual=atual) is None


def test_temporaria_e_atual_comparadas_depois_do_nfkc() -> None:
    nfc = "ação é ótima, mas o café esfriou"
    nfd = unicodedata.normalize("NFD", nfc)

    assert _codigo(nfc, atual=nfd) == "senha_igual_atual"
    assert _codigo(nfc, temporaria=nfd) == "senha_igual_temporaria"


# ------------ forma instável: requisição malformada, nunca 500


@pytest.mark.parametrize(
    "senha",
    [
        "frase com surrogate \ud800 no meio",
        "frase com \u0378 que nao existe",  # code point não atribuído (Cn)
        "frase com\ttab no meio dela",  # controle (Cc): decisão do Maestro na #201
        "linha um\nlinha dois aqui",
        "linha um\r\nlinha dois aqui",
        "frase com\x00nulo no meio",
        "frase com\x7fdelete no meio",
        "frase com\x85proxima linha",
        "frase com\x1fseparador de unidade",
    ],
)
def test_forma_instavel_e_malformada(senha: str) -> None:
    with pytest.raises(SenhaMalformadaError):
        conferir_politica(senha, usuario=LOGIN, nome=NOME)
    with pytest.raises(SenhaMalformadaError):
        gerar_hash(senha)
    assert conferir_hash(gerar_hash("cavalo bateria grampo correto"), senha) is False
    assert conferir_sem_conta(senha) is False


# ------------ hash argon2id


def test_hash_argon2id_com_nfkc_nos_dois_lados() -> None:
    gravado = gerar_hash("cavalo bateria grampo correto")

    assert gravado.startswith("$argon2id$")
    assert conferir_hash(gravado, "cavalo bateria grampo correto")
    assert not conferir_hash(gravado, "cavalo bateria grampo errado!")
    # a ligadura no hash e no login
    assert conferir_hash(gerar_hash("\ufb01car na \ufb01la de casa"), "ficar na fila de casa")
    assert conferir_hash(gerar_hash("ficar na fila de casa"), "\ufb01car na \ufb01la de casa")


def test_precisa_novo_hash() -> None:
    antigo = PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1).hash("x" * 15)

    assert precisa_novo_hash(antigo)
    assert not precisa_novo_hash(gerar_hash("cavalo bateria grampo correto"))


class _Espiao:
    """Um PasswordHasher que conta as verificações e guarda os hashes conferidos (o original usa
    __slots__, então o espião substitui o objeto inteiro)."""

    def __init__(self, original: PasswordHasher) -> None:
        self.hashes: list[str] = []
        self._original = original

    def verify(self, gravado: str, senha: str) -> bool:
        self.hashes.append(gravado)
        return self._original.verify(gravado, senha)

    def __getattr__(self, nome: str) -> object:
        return getattr(self._original, nome)


def test_conta_inexistente_roda_o_argon2(monkeypatch: pytest.MonkeyPatch) -> None:
    aquecer()
    espiao = _Espiao(modulo._HASHER)
    monkeypatch.setattr(modulo, "_HASHER", espiao)

    assert conferir_sem_conta("qualquer senha digitada") is False
    assert len(espiao.hashes) == 1
    assert not precisa_novo_hash(espiao.hashes[0])  # os parâmetros de uma conta real


def test_hash_gravado_invalido_paga_o_custo(monkeypatch: pytest.MonkeyPatch) -> None:
    aquecer()
    espiao = _Espiao(modulo._HASHER)
    monkeypatch.setattr(modulo, "_HASHER", espiao)

    assert conferir_hash("hash-que-nao-e-argon2", "qualquer coisa longa") is False
    assert len(espiao.hashes) == 2  # a tentativa e o custo fictício


def test_variantes_assincronas() -> None:
    async def fluxo() -> tuple[bool, bool, bool]:
        gravado = await gerar_hash_async("cavalo bateria grampo correto")
        certo = await conferir_hash_async(gravado, "cavalo bateria grampo correto")
        errado = await conferir_hash_async(gravado, "outra frase qualquer longa")
        return certo, errado, await conferir_sem_conta_async("qualquer senha digitada")

    assert asyncio.run(fluxo()) == (True, False, False)


# ------------ temporária


def test_temporaria_aleatoria_forte_e_legivel() -> None:
    geradas = {gerar_temporaria() for _ in range(50)}

    assert len(geradas) == 50
    for temporaria in geradas:
        assert len(temporaria) >= TEMPORARIA_MINIMA
        assert not set(temporaria) & set("0O1lI")  # sem os caracteres que se confundem
        assert set(temporaria) <= set(modulo._ALFABETO) | {"-"}
        assert _codigo(temporaria) is None


def test_expiracao_da_temporaria() -> None:
    gerada_em = datetime(2026, 12, 26, 13, 0, tzinfo=UTC)

    assert expiracao_da_temporaria(gerada_em) == gerada_em + timedelta(hours=72)


# ------------ a lista local


def test_lista_local_versionada_e_na_forma_de_comparacao() -> None:
    linhas = SENHAS_COMUNS.read_text(encoding="utf-8").splitlines()
    entradas = [linha for linha in linhas if linha.strip() and not linha.startswith("#")]

    assert any(linha.startswith("# versao:") for linha in linhas)
    assert len(entradas) == len(set(entradas))  # sem duplicata
    assert all(e == modulo._reduzida(e) for e in entradas)  # já na forma de comparação
    assert {"password", "senha", "123456"} <= senhas_comuns()  # as curtas entram


def test_toda_entrada_cortada_em_15_e_recusada() -> None:
    longas = [e for e in senhas_comuns() if len(e) > SENHA_MINIMA]
    for entrada in longas:
        assert _codigo(entrada[:SENHA_MINIMA]) in ("senha_comum", "senha_igual_usuario"), entrada


# ------------ segunda revisão adversarial: o que ainda passava


@pytest.mark.parametrize(
    "senha",
    [
        "Senha123!@#$%^&",  # palavra + sufixo curto + símbolos
        "Password123!!!!",
        "admin123!@#$%^&",
        "Corinthians 123!",
        "senha forte 2027",  # composto comum + ano
        "daniel123456789",  # palavra da lista como base
        "starwars1234567",
        "asdfgh123456789",  # teclado como base
        "qwertyui12345678",
        "abcdefgh12345678",  # sequência de letras como base
        "p4ssw0rd123456789",  # leet
        "s3nh@1234567890",
        "correct horse battery staple!",  # entrada da lista + símbolo
        "Senha muito forte!",
        "a1b2c3d4e5f6g7h8",  # intercalada
        "2233445566778899",  # em pares (fora da lista)
        "Declaração IRPF 2026",  # da lista, só na forma reduzida (acento, espaço e caixa)
        "flamengo12345678910",  # palavra comum com a contagem
        "1,2,3,4,5,6,7,8",  # com vírgulas
        "q,w,e,r,t,y,u,i",
        "(123456789012345)",  # com parênteses
        "[abcdefghijklmno]",
        "!@#$%^&*()!@#$%",  # fileira de símbolos com shift
    ],
)
def test_segunda_rodada_senha_comum(senha: str) -> None:
    assert _codigo(senha) == "senha_comum"


@pytest.mark.parametrize(
    "senha",
    [
        "x._._._._._._._",  # enchimento com separadores: 1 caractere útil
        "gatinho . . . .",
        "gatinho._._._._",
        "...............",  # só separadores: o código é de tamanho, não de usuário
        "x" + "\u0301" * 14,  # marcas combinantes
        "k q z v b x m..",  # 7 úteis
    ],
)
def test_menos_de_8_uteis_na_forma_de_comparacao(senha: str) -> None:
    """Decisão do Maestro na #201: os 8 úteis se medem na forma de comparação (sem espaços,
    Cf, separadores e marcas combinantes)."""
    assert _codigo(senha) == "senha_curta"


def test_fronteira_dos_8_uteis() -> None:
    assert _codigo("k q z v b x m w") is None  # 8 úteis, 15 com os espaços


@pytest.mark.parametrize(
    ("senha", "usuario", "nome"),
    [
        ("analiasouza2026", LOGIN, "Ana Lia Souza"),  # o nome inteiro (partes curtas) dentro
        ("aparecida forte e feliz", "maria.aparecida", "Outra Pessoa"),  # parte do login
        ("conceicao e flores do campo", LOGIN, "Maria-José Conceição"),  # hífen separa
        ("alessandro do sul e norte", LOGIN, "Pedro D'Alessandro"),  # apóstrofo separa
        ("joaosilva2026!!!", "joão\u2013silva", NOME),  # meia-risca no login
        ("joana darc lima", LOGIN, "Joana D'Arc Lima"),  # igual ao nome sem o apóstrofo
    ],
)
def test_derivados_do_nome_e_do_login(senha: str, usuario: str, nome: str) -> None:
    assert _codigo(senha, usuario=usuario, nome=nome) == "senha_igual_usuario"


@pytest.mark.parametrize(
    "invisivel",
    # ZWSP, hífen suave, CGJ, VS16, círculo envolvente (Me) e acento
    ["\u200b", "\u00ad", "\u034f", "\ufe0f", "\u20dd", "\u0301"],
)
def test_marca_ou_cf_no_meio_do_nome_nao_cria_parte(invisivel: str) -> None:
    """Revisão do Lince no #278: a marca combinante e o Cf saem antes de dividir o nome, então
    não criam fronteira; só o espaço, o hífen e o apóstrofo separam."""
    assert modulo._partes(f"Ana Ale{invisivel}ssandro") == modulo._partes("Ana Alessandro")
    assert modulo._partes(f"Ana Thi{invisivel}ago") == ["ana", "thiago"]
    assert modulo._partes(f"Ana San{invisivel}tos") == ["ana", "santos"]
    assert _codigo("santos do campo verde", nome=f"Ana San{invisivel}tos") == "senha_igual_usuario"
    # A parte de exatamente 6 caracteres continua derivado, com ou sem o invisível no meio.
    for nome in ("Ana Thiago", f"Ana Thi{invisivel}ago"):
        assert _codigo("thiago do campo verde", nome=nome) == "senha_igual_usuario"
        assert _codigo("thiago do campo verde", usuario=f"ana.thi{invisivel}ago", nome="X Y") == (
            "senha_igual_usuario"
        )


def test_hifen_e_apostrofo_continuam_separando_as_partes() -> None:
    assert modulo._partes("Ana Santos-Lima") == ["ana", "santos", "lima"]
    assert modulo._partes("Ana D'Santos") == ["ana", "d", "santos"]
    assert modulo._partes("Ana D\u2019Santos") == ["ana", "d", "santos"]


@pytest.mark.parametrize(
    "senha",
    [
        "teste2026",
        "\uff54\uff45\uff53\uff54\uff45\uff12\uff10\uff12\uff16",  # largura cheia (o NFKC converte)
        "teste\u0662\u0660\u0662\u0666",  # arábico-índico (Nd)
        "teste\u06f2\u06f0\u06f2\u06f6",  # arábico estendido (Nd)
        "teste\u0968\u0966\u0968\u096c",  # devanágari (Nd)
        "teste\u2777\u24ff\u2777\u277b",  # enfeitados (No com valor de dígito)
    ],
)
def test_algarismos_pelo_valor_em_todas_as_regras(senha: str) -> None:
    """Decisão do Maestro na #201: com o login teste2026, toda grafia dos algarismos dá o mesmo
    código; a igualdade com a atual também; o hash continua só com o NFKC."""
    assert _codigo(senha, usuario="teste2026") == "senha_igual_usuario"
    assert _codigo(f"minha senha {senha} de casa", usuario="teste2026") == "senha_igual_usuario"
    assert _codigo(senha + "!", atual="teste2026!", usuario="outro.login") == "senha_igual_atual"


_COM_VALOR_DE_DIGITO = [chr(c) for c in range(0x110000) if chr(c).isdigit()]
# Os 19 em que a NFKC criaria pontuação útil: "(1)" e "1,".
_PONTUACAO_DA_NFKC = [chr(c) for c in range(0x2474, 0x247D)] + [
    chr(c) for c in range(0x1F101, 0x1F10B)
]


def test_todo_caractere_com_valor_de_digito_vira_o_algarismo_antes_da_nfkc() -> None:
    """Decisão do Maestro na #201 (opção A): o original com valor de dígito vira ASCII ANTES da
    NFKC. Vale para os 808 do Unicode do Python 3.12."""
    assert len(_COM_VALOR_DE_DIGITO) >= 808
    for c in _COM_VALOR_DE_DIGITO:
        assert modulo._reduzida(c) == str(unicodedata.digit(c)), f"U+{ord(c):04X}"


@pytest.mark.parametrize("c", _PONTUACAO_DA_NFKC, ids=lambda c: f"U+{ord(c):04X}")
def test_a_pontuacao_da_nfkc_nao_conta(c: str) -> None:
    assert len(_PONTUACAO_DA_NFKC) == 19
    assert normalizar(c) in {f"({unicodedata.digit(c)})", f"{unicodedata.digit(c)},"}
    assert modulo._reduzida(f"caderno {c} azul do quarto") == (
        f"caderno{unicodedata.digit(c)}azuldoquarto"
    )


def test_partes_do_nome_com_o_algarismo_antes_da_nfkc() -> None:
    """A parte não se divide na pontuação que a NFKC criaria ("Marc⑴ana" não vira "marc",
    "1" e "ana")."""
    assert modulo._partes("Ana Marc\u2474ana") == ["ana", "marc1ana"]
    assert _codigo("marc1ana do campo verde", nome="Ana Marc\u2474ana") == "senha_igual_usuario"


def test_comprimento_continua_na_nfkc() -> None:
    """ "⑴" tem 3 code points na NFKC para o mínimo de 15, mas é 1 útil."""
    senha = "\u2474" * 5
    assert len(normalizar(senha)) == 15
    assert _codigo(senha) == "senha_curta"


def test_hash_continua_na_nfkc_com_a_pontuacao() -> None:
    gravado = gerar_hash("caderno \u2474 azul do quarto")
    assert conferir_hash(gravado, "caderno (1) azul do quarto") is True
    assert conferir_hash(gravado, "caderno 1 azul do quarto") is False


def test_enchimento_compara_os_algarismos_pelo_valor() -> None:
    """Decisão do Maestro na #201: 5 iguais pelo valor, com os espaços e os sinais mantidos."""
    assert _codigo("frase boa 11\u0661\u06611 aqui") == "senha_comum"  # escritas diferentes
    assert _codigo("frase boa \u2474\u2474\u2474\u2474\u2474 aqui") == "senha_comum"
    assert _codigo("frase boa 11\u0661 \u06611 aqui") is None  # o separador real quebra
    assert _codigo("frase muito boa     aqui") == "senha_comum"  # 5 espaços
    assert _codigo("frase muito boa    aqui") is None  # 4


def test_fracao_e_romano_nao_viram_algarismo() -> None:
    assert modulo._reduzida("\u00bd") == "1\u20442"  # o NFKC abre a fração; a barra fica
    assert modulo._reduzida("\u216b") == "xii"  # o romano vira letras, não 12
    assert _codigo("teste\u2161\u2160\u2161\u2165", usuario="teste2026") == "senha_curta"


def test_hash_continua_so_com_nfkc() -> None:
    gravado = gerar_hash("cavalo bateria grampo correto \u0662\u0660\u0662\u0666")
    assert conferir_hash(gravado, "cavalo bateria grampo correto \u0662\u0660\u0662\u0666") is True
    assert conferir_hash(gravado, "cavalo bateria grampo correto 2026") is False


def test_limite_conhecido_partes_curtas_em_outra_ordem() -> None:
    """Decisão do Maestro na #201 (ADR 0015): sem regra de permutação, que daria mais falso
    positivo do que protege. Valem o nome inteiro na ordem e as partes com 6 ou mais."""
    assert _codigo("souza ana lia 2026", nome="Ana Lia Souza") is None
    assert _codigo("ana lia souza 2026", nome="Ana Lia Souza") == "senha_igual_usuario"


def test_fronteira_do_derivado() -> None:
    assert _codigo("tiago do campo verde", usuario="tiago", nome="X Y") is None  # 5
    assert _codigo("thiago do campo verde", usuario="thiago", nome="X Y") == "senha_igual_usuario"


def test_fronteira_da_repeticao() -> None:
    assert _codigo("boa frase!!!! aqui") is None  # 4 iguais seguidos
    assert _codigo("boa frase!!!!! aqui") == "senha_comum"  # 5


def test_atual_curta_igual_sai_com_o_codigo_da_atual() -> None:
    """A atual pode ser curta (a do bootstrap, uma antiga): a igualdade vem antes do tamanho."""
    assert _codigo("ABC DEF GHI JK", atual="abc def ghi jk") == "senha_igual_atual"


def test_temporaria_ou_atual_dentro_da_nova() -> None:
    temporaria = gerar_temporaria()
    atual = "cavalo bateria grampo correto"

    assert _codigo(temporaria + "1", temporaria=temporaria) == "senha_igual_temporaria"
    assert _codigo(atual + "!", atual=atual) == "senha_igual_atual"


FRASES_NATURAIS = [
    "o gato subiu no telhado de manhã",
    "minha tia faz bolo de fubá aos domingos",
    "nunca deixe para amanhã o café de hoje",
    "a praia de ipanema estava cheia em janeiro",
    "três pratos de trigo para três tigres",
    "o trem das onze sai da estação da luz",
    "caderno azul na gaveta da cozinha",
    "joão e a bicicleta vermelha no parque",
    "lua cheia sobre o rio são francisco",
    "pimenta do reino e alecrim na sopa",
    "o violão desafinado da casa da vovó",
    "Choveu 3 dias seguidos em Petrópolis",
]


@pytest.mark.parametrize("senha", FRASES_NATURAIS)
def test_frases_naturais_passam(senha: str) -> None:
    """Falso positivo é a pessoa sem conseguir trocar a senha: as frases comuns de verdade
    passam."""
    assert _codigo(senha) is None


# ------------ hash: o executor próprio, o aquecimento e o hash gravado inválido


def test_argon2_roda_no_executor_proprio(monkeypatch: pytest.MonkeyPatch) -> None:
    """As três variantes assíncronas rodam o argon2 nas threads do executor próprio, nunca no
    executor padrão do loop."""
    import threading

    aquecer()
    nomes: list[str] = []
    original = modulo._HASHER

    class _Registra(_Espiao):
        def hash(self, senha: str) -> str:
            nomes.append(threading.current_thread().name)
            return original.hash(senha)

        def verify(self, gravado: str, senha: str) -> bool:
            nomes.append(threading.current_thread().name)
            return original.verify(gravado, senha)

    monkeypatch.setattr(modulo, "_HASHER", _Registra(original))

    async def _as_tres() -> None:
        gravado = await gerar_hash_async("cavalo bateria grampo correto")
        assert await conferir_hash_async(gravado, "cavalo bateria grampo correto") is True
        assert await conferir_sem_conta_async("qualquer senha digitada") is False

    asyncio.run(_as_tres())

    assert modulo._EXECUTOR._max_workers == 2
    assert len(nomes) == 3
    assert all(nome.startswith("argon2") for nome in nomes)


def test_aquecer_calcula_uma_vez_so() -> None:
    aquecer()
    antes = modulo._hash_ficticio.cache_info()
    aquecer()

    assert modulo._hash_ficticio.cache_info().hits == antes.hits + 1
    assert modulo._hash_ficticio.cache_info().misses == antes.misses


def test_temporaria_tem_24_sorteados() -> None:
    assert len(gerar_temporaria().replace("-", "")) == 24


@pytest.mark.parametrize("gravado", [None, "$argon2id$v=19$m=65536,t=3,p=4$ção$ção", ""])
def test_hash_gravado_invalido_nunca_levanta_e_paga_o_custo(
    monkeypatch: pytest.MonkeyPatch, gravado: str | None
) -> None:
    aquecer()
    espiao = _Espiao(modulo._HASHER)
    monkeypatch.setattr(modulo, "_HASHER", espiao)

    assert conferir_hash(gravado, "qualquer coisa longa") is False  # type: ignore[arg-type]
    assert len(espiao.hashes) == 2  # a tentativa e o custo fictício


@pytest.mark.parametrize(
    "senha",
    [
        "Brasil 7391 !!!!",  # palavra + 4 algarismos quaisquer
        "senha forte 482!",  # composto + 3 algarismos quaisquer
        "1q2w3e !@#$%&*()",  # esqueleto de 6 no teclado, o resto símbolos
        "correct horse 2026 battery staple",  # entrada da lista partida pelo ano
        "1234567898765432",  # palíndromo com um caractere a menos numa ponta
        "!!p4ssw0rd2026!!",  # leet entre símbolos
        "4dm1n12345678901",  # leet no começo, sequência depois
        "flamengo15031985",  # palavra + data (DDMMAAAA)
        "Senha 15/03/1985",
        "gabriel1985-03-15",  # nome comum + data (AAAAMMDD)
        "Gabriel 2010 !!!",
        "12345678987654321",  # palíndromo de uma sequência
        "qwertyuioppoiuytrewq",  # palíndromo de um trecho do teclado
        "abcdefghhgfedcba",
        "Choaib & Paiva 2026",  # palavras do contexto
        "dirpf 2026 dirpf!",
        "eu te amo muito!",  # clichês em português
        "Deus é fiel 2026",
        "amor da minha vida",
    ],
)
def test_terceira_rodada_senha_comum(senha: str) -> None:
    assert _codigo(senha) == "senha_comum"


def test_forma_vazia_nunca_e_igual_ao_nome_vazio() -> None:
    """Só separadores e espaços: o motivo é tamanho, mesmo que o nome também reduza a nada."""
    assert _codigo(".... .... .... ....", nome="- -") == "senha_curta"


def test_temporaria_curta_igual_sai_com_o_codigo_da_temporaria() -> None:
    """A igualdade vem antes do tamanho também para a temporária."""
    assert _codigo("ABC DEF GHI JK", temporaria="abc-def-ghi-jk") == "senha_igual_temporaria"


def test_longa_recusada_antes_de_percorrer_a_senha(monkeypatch: pytest.MonkeyPatch) -> None:
    """A entrada que o NFKC expande (U+FDFA vira 18 caracteres) custa só o NFKC."""

    def _nao_chamar(texto: str) -> str:
        raise AssertionError("percorreu a senha longa")

    monkeypatch.setattr(modulo, "_reduzida", _nao_chamar)

    assert _codigo("\ufdfa" * 1024) == "senha_longa"


@pytest.mark.parametrize(
    "senha",
    [
        "fui a lisboa em 15031985 de navio",  # data no meio de uma frase de verdade
        "minha senha tem 7391 e outras palavras",
        "rio de janeiro continua lindo",
        "o palindromo ana viu ana",
    ],
)
def test_frases_com_numeros_passam(senha: str) -> None:
    assert _codigo(senha) is None


# ------------ verificação da v3: o que não tinha teste ou levantava exceção crua


@pytest.mark.parametrize(
    "senha",
    [
        "Pedro \u24f5\u24f6\u24f7\u24f8\u24f9\u24fa\u24fb\u24fc !",  # ⓵..⓼: sequência
        "!!s3nh@ \u2776\u2777\u2778\u2779\u277a\u277b !!",  # ❶..❻, pelo leet
        "Maria \u2776\u2777\u2778\u2779\u277a\u277b \U0001f3c6\U0001f3c6",
        "senha \u1369\u136a\u136b\u136c\u136d\u136e !!!",  # algarismos etíopes
        "brasil \u2780\u2781\u2782\u2783\u2784\u2785\u2786\u2787 !",  # ➀..➇
        "senha 15\u2776\u277785 !!!!",  # misturados com ASCII: data
        "\u2776\u2777\u2778\u2779\u277a\u277b\u277c\u277d\u277e\u24ff\u2776\u2777\u2778\u2779\u277a",
    ],
)
def test_algarismo_de_outra_escrita_conta_pelo_valor(senha: str) -> None:
    """Como "①②③", que o NFKC converte: o algarismo enfeitado é o mesmo algarismo, e nunca uma
    exceção crua (seria 500 na rota)."""
    assert _codigo(senha) == "senha_comum"


def test_nenhum_algarismo_unicode_levanta_excecao() -> None:
    algarismos = [chr(c) for c in range(0x110000) if chr(c).isdigit()]
    for c in algarismos:
        for senha in (f"senha {c * 6} !!!", f"brasil {c * 8} !", f"{c * 4} 1234567890!"):
            with contextlib.suppress(SenhaRecusadaError):
                conferir_politica(senha, usuario=LOGIN, nome=NOME)


@pytest.mark.parametrize(
    "senha",
    [
        "x" + "".join(chr(c) for c in range(0xFE00, 0xFE0E)),  # seletores de variação (ccc 0)
        "x" + "\u034f\u200b" * 7,  # CGJ e ZWSP
        "ab" + "\u20dd\u20de\u20df\u20e0" * 3 + "c",  # marcas envolventes
        "\u2600\ufe0f \u2601\ufe0f \u2602\ufe0f \u2603\ufe0f \u2b50\ufe0f ",  # 5 emoji com VS16
        "k\u2019q\u2019z\u2019v\u2019b\u2019x\u2019m\u2019\u2019",  # U+2019 separa
        "k`q`z`v`b`x`m``",  # a crase separa
    ],
)
def test_marcas_e_separadores_nao_contam_como_uteis(senha: str) -> None:
    assert len(normalizar(senha)) >= 15
    assert _codigo(senha) == "senha_curta"


@pytest.mark.parametrize(
    ("senha", "usuario", "nome"),
    [
        ("ana lia bia eva", LOGIN, "Ana Lia Bia Eva Rui Souza"),  # contida no nome
        ("ana lia bia eva", "ana.lia.bia.eva.rui", "X Y"),  # contida no login
        ("conceicao e flores do campo", LOGIN, "Joana Conceição-Lima"),  # só o hífen separa
    ],
)
def test_contida_no_login_ou_no_nome_e_o_hifen(senha: str, usuario: str, nome: str) -> None:
    assert _codigo(senha, usuario=usuario, nome=nome) == "senha_igual_usuario"


@pytest.mark.parametrize(
    "senha",
    [
        "flamengo19852026",  # anos
        "flamengo 12121212",  # repetição no sufixo
        "flamengo 150385!",  # DDMMAA
        "flamengo03151985",  # MMDDAAAA
        "xyabcabcabcabcabc",  # repetição com 2 a mais na ponta
        "asdfghjklçzxcvb",  # ABNT2
        "azertyuiopqsdfg",  # AZERTY
        "!@#$%¨&*()!@#$%&",  # símbolos do ABNT2
        "zaq1xsw2cde3vfr4",  # diagonal
        "7357 1234567890!",  # leet sem nenhuma letra ("test")
        "84538411 2026 !!!",  # "baseball"
    ],
)
def test_variantes_do_adr(senha: str) -> None:
    assert _codigo(senha) == "senha_comum"


def test_cinco_algarismos_quaisquer_nao_sao_sufixo_simples() -> None:
    assert _codigo("Brasil 73915 !!!!") is None


def test_leet_prova_poucas_janelas(monkeypatch: pytest.MonkeyPatch) -> None:
    """O custo do leet não cresce com o produto palavras x janelas: o índice pela inicial só prova
    as palavras que podem casar (o pior caso da revisão era um palíndromo de 128)."""
    chamadas = 0
    original = modulo._casa_leet

    def _conta(trecho: str, palavra: str) -> bool:
        nonlocal chamadas
        chamadas += 1
        return original(trecho, palavra)

    monkeypatch.setattr(modulo, "_casa_leet", _conta)
    metade = "7a5$3@1!0|8+9" * 5
    for senha in (metade[:64] + metade[:64][::-1], "4" * 2 + "7351" * 31, "a" + "1" * 126 + "a"):
        _codigo(senha)
    assert chamadas < 6000
