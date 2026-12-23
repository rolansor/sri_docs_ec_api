"""Entorno de Alembic: usa la conexión que le pasa ``migraciones.migrar`` o crea una desde la URL."""

from __future__ import annotations

from alembic import context
from sqlalchemy import engine_from_config, pool

from sri_docs_ec_api.db.modelos import Base

config = context.config
target_metadata = Base.metadata


def _opciones() -> dict:
    return {
        "target_metadata": target_metadata,
        "compare_type": True,
        # Lote (tabla temporal + copia) para que ALTER TABLE funcione también en SQLite.
        "render_as_batch": True,
    }


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"), literal_binds=True, **_opciones()
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    conexion = config.attributes.get("connection")
    if conexion is not None:
        context.configure(connection=conexion, **_opciones())
        with context.begin_transaction():
            context.run_migrations()
        return
    engine = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with engine.connect() as conexion:
        context.configure(connection=conexion, **_opciones())
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
