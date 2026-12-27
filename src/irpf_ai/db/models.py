"""Tabelas do Postgres (SQLAlchemy Core). Mudança aqui exige revisão nova do Alembic."""

from typing import Any, Literal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Table,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB


def _nome_do_check(constraint: Any, table: Any) -> str:
    """O nome do CHECK sem o prefixo `ck_<tabela>_`, se ele já veio completo (#89).

    Uma migração que passa o nome inteiro (`ck_chat_audit_status_valido`) ganhava o prefixo de
    novo da convenção: `ck_chat_audit_ck_chat_audit_status_valido`. Os modelos passam o nome
    curto (`status_valido`), e os dois caminhos chegam ao mesmo nome final.

    Registrada como o token `constraint_name`, no lugar do padrão: o SQLAlchemy só aplica a
    convenção a um CHECK com nome explícito quando o padrão usa `%(constraint_name)s`. Com um
    token de outro nome, o callback era ignorado e o modelo ficava com o nome curto puro.
    """
    nome = str(constraint.name)
    prefixo = f"ck_{table.name}_"
    return nome[len(prefixo) :] if nome.startswith(prefixo) else nome


metadata = MetaData(
    naming_convention={
        "ix": "ix_%(table_name)s_%(column_0_name)s",
        "uq": "uq_%(table_name)s_%(column_0_name)s",
        "constraint_name": _nome_do_check,
        "ck": "ck_%(table_name)s_%(constraint_name)s",
        "pk": "pk_%(table_name)s",
    }
)

CHAT_STATUS = ("done", "error", "timeout", "disconnected")

# Uma linha por pergunta do chat: transcrição e trilha de auditoria. A pergunta já vem
# sanitizada (CPF pseudonimizado). `result` guarda o AnswerResult inteiro do `done`
# (consultas, citações, verificação, latência por etapa, consumo); as colunas soltas são as
# que se filtram e agregam.
chat_audit = Table(
    "chat_audit",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("evento_id", Text, nullable=False, unique=True),
    Column("request_id", Text, nullable=False, index=True),
    Column("conversation_id", Text, nullable=False, index=True),
    Column("question", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("error_code", Text),
    Column("answer", Text),
    Column("abstained", Boolean),
    Column("abstention_reason", Text),
    Column("confidence", Float),
    Column("route", JSONB, nullable=False, server_default="[]"),
    Column("cost_usd", Float),
    Column("latency_ms", Float, nullable=False),
    Column("agent_version", Text),
    Column("versao_carga", Text),
    Column("prompt_versions", JSONB),
    Column("result", JSONB),
    CheckConstraint("status IN ('done', 'error', 'timeout', 'disconnected')", name="status_valido"),
    Index("ix_chat_audit_created_at", "created_at"),
)


# ----------------------------------------------------------------- evals (#16)
# Uma rodada do runner de evals e o resultado de cada pergunta-ouro. As colunas soltas são as
# metas acompanhadas em tendência; `resumo` guarda o resumo inteiro do runner.
eval_run = Table(
    "eval_run",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("alvo", Text, nullable=False),
    Column("ambiente", Text, nullable=False),
    Column("golden", Text, nullable=False),
    Column("agent_version", Text),
    Column("versao_carga", Text),
    Column("total", Integer, nullable=False),
    Column("acertos", Integer, nullable=False),
    Column("cobertura_citacao", Float, nullable=False),
    Column("numeros_divergentes", Integer, nullable=False),
    Column("abstencoes_corretas", Integer, nullable=False),
    Column("abstencoes_esperadas", Integer, nullable=False),
    Column("abstencoes_indevidas", Integer, nullable=False),
    Column("p50_ms", Float, nullable=False),
    Column("p95_ms", Float, nullable=False),
    Column("custo_usd", Float),
    Column("resumo", JSONB, nullable=False),
    CheckConstraint("alvo IN ('http', 'offline')", name="alvo_valido"),
    Index("ix_eval_run_created_at", "created_at"),
)

eval_case = Table(
    "eval_case",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("run_id", BigInteger, ForeignKey("eval_run.id", ondelete="CASCADE"), nullable=False),
    Column("caso_id", Text, nullable=False),
    Column("acerto", Boolean, nullable=False),
    Column("abstencao", Text, nullable=False),
    Column("falhas", JSONB, nullable=False, server_default="[]"),
    Column("latencia_ms", Float, nullable=False),
    Column("erro", Text),
    Column("abstention_reason", Text),
    Column("confidence", Float),
    Column("request_id", Text),  # X-Request-ID da resposta: cruza com chat_audit
    UniqueConstraint("run_id", "caso_id", name="uq_eval_case_run_id_caso_id"),
)

# ----------------------------------------------------------------- feedback do playground (#15)
# Sem FK para chat_audit: a auditoria é gravada em segundo plano e pode chegar depois.
chat_feedback = Table(
    "chat_feedback",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("request_id", Text, nullable=False, index=True),
    Column("conversation_id", Text, nullable=False),
    Column("avaliacao", Text, nullable=False),
    Column("comentario", Text),  # pseudonimizado antes de gravar
    Column("autor", Text),  # usuário do basic auth do playground
    CheckConstraint("avaliacao IN ('correta', 'incorreta')", name="avaliacao_valida"),
)

# ----------------------------------------------------------------- conversas do chat (#59)
# A interface lista, busca e reabre conversas. Todo texto já chega pseudonimizado (a pergunta
# passa pelo ChatService; a resposta, pela mesma sanitização da auditoria).
TITULO_ORIGENS = ("provisorio", "automatico", "manual")
ESTADOS_TURNO = ("pendente", "respondida", "erro", "interrompida")

conversas = Table(
    "conversas",
    metadata,
    Column("id", Text, primary_key=True),  # o conversation_id do /v1/chat (hex de 32)
    # A conta dona (#201): só ela lê e altera. Nulo: de antes das contas, até a subida seguinte.
    Column("dono_id", Text, ForeignKey("usuarios.id")),
    Column("titulo", Text, nullable=False),
    Column("titulo_origem", Text, nullable=False),
    Column("titulo_turno", Integer),  # turno que gerou o título automático atual
    Column("arquivada", Boolean, nullable=False, server_default="false"),
    Column("excluida_em", DateTime(timezone=True)),  # soft delete com desfazer
    Column("criada_em", DateTime(timezone=True), nullable=False, server_default=func.now()),
    # Só muda com turno novo: renomear, arquivar, compartilhar e restaurar não reordenam a lista.
    Column("atualizada_em", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint(
        "titulo_origem IN ('provisorio', 'automatico', 'manual')", name="titulo_origem_valida"
    ),
    Index("ix_conversas_atualizada_em_id", "atualizada_em", "id"),
    Index("ix_conversas_dono_id_atualizada_em_id", "dono_id", "atualizada_em", "id"),
)

mensagens = Table(
    "mensagens",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("conversa_id", Text, ForeignKey("conversas.id", ondelete="CASCADE"), nullable=False),
    Column("turno_id", Text, nullable=False),
    Column("papel", Text, nullable=False),
    Column("conteudo", Text, nullable=False),
    Column("estado", Text),  # só na do user: pendente, respondida, erro ou interrompida
    Column("erro_codigo", Text),
    Column("request_id", Text),
    Column("tentativa", Text),  # tentativa corrente do turno: só ela conclui
    # Só na do assistant: o AnswerResult inteiro do done, já sanitizado. A interface lê dele
    # afirmações, citações, verificação, confiança, abstenção e tabelas; o reenvio idempotente
    # de um turno reemite o done a partir dele.
    Column("resultado", JSONB),
    Column("criada_em", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint("papel IN ('user', 'assistant')", name="papel_valido"),
    CheckConstraint(
        "estado IS NULL OR estado IN ('pendente', 'respondida', 'erro', 'interrompida')",
        name="estado_valido",
    ),
    UniqueConstraint("conversa_id", "turno_id", "papel", name="uq_mensagens_turno"),
    Index("ix_mensagens_conversa_id_id", "conversa_id", "id"),
)

# Um link público ativo por conversa. O token (256 bits aleatórios) só dá leitura do snapshot
# congelado no momento do compartilhar; revogar apaga a linha.
compartilhamentos = Table(
    "compartilhamentos",
    metadata,
    Column("token", Text, primary_key=True),
    Column(
        "conversa_id",
        Text,
        ForeignKey("conversas.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    ),
    Column("criado_em", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("snapshot", JSONB, nullable=False),
)

# Ingestão (#5): um registro por documento enviado pelo n8n, idempotente pelo hash do arquivo.
# Texto, origem e metadados já chegam aqui pseudonimizados (CPF vira `<cpf:HEX64>`).
documentos = Table(
    "documentos",
    metadata,
    Column("id", Text, primary_key=True),
    Column("hash_sha256", Text, nullable=False),  # do arquivo original, calculado no n8n
    Column("dossie_id", Text, nullable=False),
    Column("origem", Text, nullable=False),  # caminho/arquivo de origem
    Column("mime", Text, nullable=False),
    Column("ano_calendario", Integer),
    Column("metadados", JSONB, nullable=False, server_default="{}"),
    Column("total_paginas", Integer, nullable=False),
    Column("recebido_em", DateTime(timezone=True), nullable=False, server_default=func.now()),
    # Fila da extração (#91): o Extrator reserva os pendentes e marca o resultado.
    # aguardando_grafo até o Neo4j confirmar o nó; só então pendente (o Extrator lê só estes).
    Column("extracao_status", Text, nullable=False, server_default="aguardando_grafo"),
    Column("extracao_atualizada_em", DateTime(timezone=True)),
    UniqueConstraint("hash_sha256", name="uq_documentos_hash_sha256"),
    CheckConstraint(
        "extracao_status IN ('aguardando_grafo', 'pendente', 'em_andamento', 'concluida', 'erro')",
        name="extracao_status_valido",
    ),
    Index("ix_documentos_dossie_id", "dossie_id"),
    Index("ix_documentos_extracao_status_recebido_em", "extracao_status", "recebido_em"),
)

documento_paginas = Table(
    "documento_paginas",
    metadata,
    Column(
        "documento_id",
        Text,
        ForeignKey("documentos.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("numero", Integer, primary_key=True),
    Column("texto", Text, nullable=False),
    Column("confianca_ocr", Float),  # 0 a 1; nulo para texto nativo (sem OCR)
    CheckConstraint(
        "confianca_ocr IS NULL OR (confianca_ocr >= 0 AND confianca_ocr <= 1)",
        name="confianca_valida",
    ),
)


# ----------------------------------------------------------------- contas (#201, ADR 0015)
# O login é o canônico (`core.security.login_canonico`); a senha só como hash argon2id.
PAPEIS = ("admin", "usuario")
Papel = Literal["admin", "usuario"]
EVENTOS_DA_CONTA = (
    "login",
    "login_falhou",
    "logout",
    "senha_trocada",
    "senha_redefinida",
    "usuario_criado",
    "usuario_alterado",
    "sessoes_invalidadas",
    "conversa_exportada",
)
EventoDaConta = Literal[
    "login",
    "login_falhou",
    "logout",
    "senha_trocada",
    "senha_redefinida",
    "usuario_criado",
    "usuario_alterado",
    "sessoes_invalidadas",
    "conversa_exportada",
]

usuarios = Table(
    "usuarios",
    metadata,
    Column("id", Text, primary_key=True),  # id_opaco()
    Column("usuario", Text, nullable=False, unique=True),
    Column("nome", Text, nullable=False),
    Column("papel", Text, nullable=False),
    Column("ativa", Boolean, nullable=False, server_default="true"),
    Column("troca_de_senha_obrigatoria", Boolean, nullable=False, server_default="false"),
    Column("senha_hash", Text, nullable=False),
    Column("senha_temporaria_expira_em", DateTime(timezone=True)),
    # Subir a versão invalida todas as sessões da conta (ADR 0015).
    Column("versao_sessao", BigInteger, nullable=False, server_default="0"),
    Column("criada_em", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("ultimo_acesso_em", DateTime(timezone=True)),  # só no login (sem escrita por requisição)
    Column("senha_alterada_em", DateTime(timezone=True)),
    CheckConstraint("id ~ '^[0-9a-f]{32}$'", name="id_valido"),
    CheckConstraint("usuario ~ '^[a-z0-9._-]{3,64}$'", name="usuario_valido"),
    CheckConstraint("char_length(nome) BETWEEN 1 AND 120", name="nome_valido"),
    CheckConstraint("papel IN ('admin', 'usuario')", name="papel_valido"),
    CheckConstraint(
        "senha_temporaria_expira_em IS NULL OR troca_de_senha_obrigatoria",
        name="temporaria_exige_troca",
    ),
)

# Só de inclusão. Nunca a senha, o hash, o token nem o login digitado numa falha (ADR 0015).
auditoria_contas = Table(
    "auditoria_contas",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("criado_em", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("evento", Text, nullable=False),
    Column("ator_id", Text, ForeignKey("usuarios.id")),  # nulo: o sistema ou ninguém identificado
    Column("alvo_id", Text, ForeignKey("usuarios.id"), index=True),
    Column("campos", JSONB),  # usuario_alterado: só os nomes dos campos, sem valores
    CheckConstraint(
        "evento IN ('login', 'login_falhou', 'logout', 'senha_trocada', 'senha_redefinida', "
        "'usuario_criado', 'usuario_alterado', 'sessoes_invalidadas', 'conversa_exportada')",
        name="evento_valido",
    ),
    Index("ix_auditoria_contas_criado_em", "criado_em"),
)
