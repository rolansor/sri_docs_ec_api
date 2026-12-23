"""secreto de webhook cifrado, RUC único por API y reintentos de entregas

Revisión: 0002
Anterior: 0001
Fecha: 2026-10-18

- ``webhooks.secreto`` pasa a Text: se guarda cifrado con Fernet (los registrados antes
  siguen en claro y se reconocen porque no empiezan por el prefijo de Fernet).
- ``emisores.ruc`` único en toda la API (antes solo por cliente). Si hay dos clientes con el
  mismo RUC, la migración falla: hay que decidir cuál se queda antes de migrar.
- ``entregas_webhook`` gana ``intentos`` y ``proximo_intento`` para que el worker reintente
  las entregas fallidas.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def _exigir_un_emisor_por_ruc() -> None:
    """Con el mismo RUC en dos clientes la restricción nueva no se puede crear.

    Se comprueba antes de tocar nada para decir cuáles son, en lugar de dejar que la base
    falle con un error de integridad a mitad de la migración.
    """
    filas = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT e.ruc, e.id, c.client_id FROM emisores e "
                "JOIN clientes c ON c.id = e.cliente_id "
                "WHERE e.ruc IN (SELECT ruc FROM emisores GROUP BY ruc HAVING COUNT(*) > 1) "
                "ORDER BY e.ruc, e.id"
            )
        )
        .all()
    )
    if not filas:
        return
    por_ruc: dict[str, list[str]] = {}
    for ruc, emisor_id, client_id in filas:
        por_ruc.setdefault(ruc, []).append(f"emisor {emisor_id} del cliente {client_id}")
    detalle = "; ".join(f"RUC {ruc}: {', '.join(quienes)}" for ruc, quienes in por_ruc.items())
    raise RuntimeError(
        "No se puede aplicar la migración 0002: desde esta versión un RUC pertenece a un solo "
        f"cliente de la API y hay RUC registrados por varios ({detalle}). Deje un solo emisor "
        "por RUC y vuelva a migrar; los pasos están en docs/despliegue.md, sección 8."
    )


def upgrade() -> None:
    _exigir_un_emisor_por_ruc()
    with op.batch_alter_table("emisores", schema=None) as batch_op:
        batch_op.drop_constraint("uq_emisor_cliente_ruc", type_="unique")
        batch_op.create_unique_constraint("uq_emisor_ruc", ["ruc"])

    with op.batch_alter_table("webhooks", schema=None) as batch_op:
        batch_op.alter_column(
            "secreto", existing_type=sa.String(length=128), type_=sa.Text(), existing_nullable=False
        )

    with op.batch_alter_table("entregas_webhook", schema=None) as batch_op:
        batch_op.add_column(sa.Column("intentos", sa.Integer(), nullable=False, server_default="1"))
        batch_op.add_column(sa.Column("proximo_intento", sa.DateTime(), nullable=True))
        batch_op.create_index(
            batch_op.f("ix_entregas_webhook_proximo_intento"), ["proximo_intento"], unique=False
        )


def downgrade() -> None:
    with op.batch_alter_table("entregas_webhook", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_entregas_webhook_proximo_intento"))
        batch_op.drop_column("proximo_intento")
        batch_op.drop_column("intentos")

    with op.batch_alter_table("webhooks", schema=None) as batch_op:
        batch_op.alter_column(
            "secreto", existing_type=sa.Text(), type_=sa.String(length=128), existing_nullable=False
        )

    with op.batch_alter_table("emisores", schema=None) as batch_op:
        batch_op.drop_constraint("uq_emisor_ruc", type_="unique")
        batch_op.create_unique_constraint("uq_emisor_cliente_ruc", ["cliente_id", "ruc"])
