"""O dono da conversa (#201, ADR 0015): cada conta vê só as próprias.

As conversas de antes ficam sem dono aqui: a migração roda antes de o admin do bootstrap
existir. Na subida, a api as entrega a ele (`db.contas.PostgresContas.adotar_conversas`). Sem
dono, ninguém as vê.

Revision ID: 0007
Revises: 0006
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("conversas", sa.Column("dono_id", sa.Text(), nullable=True))
    op.create_foreign_key(
        "fk_conversas_dono_id_usuarios", "conversas", "usuarios", ["dono_id"], ["id"]
    )
    op.create_index(
        "ix_conversas_dono_id_atualizada_em_id", "conversas", ["dono_id", "atualizada_em", "id"]
    )


def downgrade() -> None:
    op.drop_index("ix_conversas_dono_id_atualizada_em_id", table_name="conversas")
    op.drop_constraint("fk_conversas_dono_id_usuarios", "conversas", type_="foreignkey")
    op.drop_column("conversas", "dono_id")
