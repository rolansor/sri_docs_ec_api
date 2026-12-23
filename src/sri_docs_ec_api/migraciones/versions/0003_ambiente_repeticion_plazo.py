"""numeración por ambiente, peticiones repetidas, plazo del SRI y reserva de envíos

Revisión: 0003
Anterior: 0002
Fecha: 2026-12-23

- ``comprobantes.ambiente`` y ``secuenciales.ambiente``: pruebas y producción llevan cada una su
  numeración. El de los comprobantes que ya estaban sale de su clave de acceso.
- ``comprobantes.clave_idempotencia`` y ``huella_peticion``: repetir una petición con la misma llave
  devuelve el mismo comprobante.
- ``comprobantes.enviado`` (desde cuándo cuentan las 24 horas del SRI), ``reservado_hasta`` (quién lo
  está enviando) y ``rechazo_anterior`` (el que se corrigió).
- ``comprobantes.proximo_intento`` vacío pasa a decir «nada programado»; antes, en uno pendiente,
  decía «ahora mismo».
- Lo no autorizado lleva la fecha de su rechazo, que antes no se guardaba.

Volver a la 0002 falla si un mismo número se emitió en los dos ambientes: allí no caben los dos.
"""

from __future__ import annotations

import datetime as dt

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

NUMERO = ["emisor_id", "tipo", "establecimiento", "punto_emision", "secuencial"]
SERIE = NUMERO[:-1]

emisores = sa.table("emisores", sa.column("id", sa.Integer), sa.column("ambiente", sa.String))
comprobantes = sa.table(
    "comprobantes",
    *(sa.column(c) for c in ["id", *NUMERO, "ambiente", "clave_acceso", "estado"]),
    sa.column("autorizacion", sa.JSON),
    *(sa.column(c, sa.DateTime) for c in ("enviado", "proximo_intento", "actualizado")),
)
secuenciales = sa.table(
    "secuenciales", *(sa.column(c) for c in ["id", *SERIE, "ambiente", "ultimo"])
)


def _llenar() -> None:
    """Los datos de lo que ya estaba."""
    bd = op.get_bind()
    c, s = comprobantes.c, secuenciales.c
    # Dígito 24 de la clave: tras la fecha (8), el tipo (2) y el RUC (13).
    bd.execute(comprobantes.update().values(ambiente=sa.func.substr(c.clave_acceso, 24, 1)))
    bd.execute(comprobantes.update().where(c.estado == "ENVIADO").values(enviado=c.actualizado))
    ahora = dt.datetime.now(dt.UTC).replace(tzinfo=None)
    bd.execute(
        comprobantes.update()
        .where(c.estado.in_(["FIRMADO", "ENVIADO"]), c.proximo_intento.is_(None))
        .values(proximo_intento=ahora)
    )
    _fechar_rechazos(bd)
    del_emisor = sa.select(emisores.c.ambiente).where(emisores.c.id == s.emisor_id)
    bd.execute(secuenciales.update().values(ambiente=del_emisor.scalar_subquery()))
    _repartir_contadores(bd)


def _fechar_rechazos(bd: sa.Connection) -> None:
    """La fecha de un rechazo es, como muy tarde, la del día en que se anotó.

    Hace falta al corregirlo: mientras procesa el reenvío, el SRI puede seguir devolviendo el
    rechazo de antes, y se reconoce porque no es posterior a esa fecha.
    """
    c = comprobantes.c
    rechazados = sa.select(c.id, c.autorizacion, c.actualizado).where(c.estado == "NO_AUTORIZADO")
    for fila in bd.execute(rechazados).all():
        if fila.autorizacion and not fila.autorizacion.get("fecha_autorizacion"):
            fecha = fila.actualizado.replace(tzinfo=dt.UTC).isoformat()
            con_fecha = {**fila.autorizacion, "fecha_autorizacion": fecha}
            bd.execute(comprobantes.update().where(c.id == fila.id).values(autorizacion=con_fecha))


def _repartir_contadores(bd: sa.Connection) -> None:
    """Cada serie tenía un contador para los dos ambientes.

    Se queda en el actual del emisor, salvo que ahí no haya emitido nada: entonces era del otro, y el
    actual empieza de cero. Si emitió en los dos, el otro sigue desde su número más alto.
    """
    c, s = comprobantes.c, secuenciales.c
    serie_y_ambiente = [*(c[campo] for campo in SERIE), c.ambiente]
    usados = {
        tuple(fila[:-1]): fila[-1]
        for fila in bd.execute(
            sa.select(*serie_y_ambiente, sa.func.max(c.secuencial)).group_by(*serie_y_ambiente)
        )
    }
    for fila in bd.execute(sa.select(secuenciales)).mappings().all():
        serie = {campo: fila[campo] for campo in SERIE}
        otro = "1" if fila["ambiente"] == "2" else "2"
        en_el_otro = usados.get((*serie.values(), otro))
        if en_el_otro is None:
            continue
        if (*serie.values(), fila["ambiente"]) in usados:
            bd.execute(secuenciales.insert().values(**serie, ambiente=otro, ultimo=en_el_otro))
        else:
            bd.execute(secuenciales.update().where(s.id == fila["id"]).values(ambiente=otro))


def upgrade() -> None:
    with op.batch_alter_table("comprobantes") as lote:
        lote.add_column(sa.Column("ambiente", sa.String(length=1), nullable=True))
        lote.add_column(sa.Column("enviado", sa.DateTime(), nullable=True))
        lote.add_column(sa.Column("rechazo_anterior", sa.String(length=40), nullable=True))
        lote.add_column(sa.Column("reservado_hasta", sa.DateTime(), nullable=True))
        lote.add_column(sa.Column("clave_idempotencia", sa.String(length=255), nullable=True))
        lote.add_column(sa.Column("huella_peticion", sa.String(length=64), nullable=True))
    with op.batch_alter_table("secuenciales") as lote:
        lote.add_column(sa.Column("ambiente", sa.String(length=1), nullable=True))
        lote.drop_constraint("uq_secuencial", type_="unique")

    _llenar()

    with op.batch_alter_table("comprobantes") as lote:
        lote.alter_column("ambiente", existing_type=sa.String(length=1), nullable=False)
        lote.drop_constraint("uq_comprobante_numero", type_="unique")
        lote.create_unique_constraint(
            "uq_comprobante_numero", ["emisor_id", "ambiente", *NUMERO[1:]]
        )
        lote.create_unique_constraint(
            "uq_comprobante_idempotencia", ["cliente_id", "clave_idempotencia"]
        )
    with op.batch_alter_table("secuenciales") as lote:
        lote.alter_column("ambiente", existing_type=sa.String(length=1), nullable=False)
        lote.create_unique_constraint("uq_secuencial", ["emisor_id", "ambiente", *SERIE[1:]])
    with op.batch_alter_table("entregas_webhook") as lote:
        lote.alter_column(
            "intentos", existing_type=sa.Integer(), existing_nullable=False, server_default="0"
        )


def downgrade() -> None:
    with op.batch_alter_table("entregas_webhook") as lote:
        lote.alter_column(
            "intentos", existing_type=sa.Integer(), existing_nullable=False, server_default="1"
        )
    with op.batch_alter_table("comprobantes") as lote:
        lote.drop_constraint("uq_comprobante_idempotencia", type_="unique")
        lote.drop_constraint("uq_comprobante_numero", type_="unique")
        lote.create_unique_constraint("uq_comprobante_numero", NUMERO)
        for columna in (
            "huella_peticion",
            "clave_idempotencia",
            "reservado_hasta",
            "rechazo_anterior",
            "enviado",
            "ambiente",
        ):
            lote.drop_column(columna)

    # Un solo contador por serie: el más alto de los dos.
    bd = op.get_bind()
    altos: dict[tuple, tuple[int, int]] = {}
    for fila in bd.execute(sa.select(secuenciales)).mappings().all():
        serie = tuple(fila[campo] for campo in SERIE)
        altos[serie] = max(altos.get(serie, (0, 0)), (fila["ultimo"], fila["id"]))
    quedan = [id_ for _, id_ in altos.values()]
    bd.execute(secuenciales.delete().where(secuenciales.c.id.not_in(quedan)))
    with op.batch_alter_table("secuenciales") as lote:
        lote.drop_constraint("uq_secuencial", type_="unique")
        lote.create_unique_constraint("uq_secuencial", SERIE)
        lote.drop_column("ambiente")
