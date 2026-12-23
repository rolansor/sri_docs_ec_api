"""Migraciones de la base de datos con Alembic, empaquetadas con la API.

Sin ``alembic.ini``: la configuración se arma aquí para que funcione igual instalada
desde PyPI, en Docker o en desarrollo.

- :func:`migrar` aplica las migraciones pendientes (``alembic upgrade head``). La llaman
  ``sri-docs-ec init-db``, el arranque de la API y el worker, así que actualizar el
  programa basta para actualizar la base de datos.
- :func:`nueva_migracion` genera un archivo de migración comparando los modelos con la
  base (``alembic revision --autogenerate``). Solo en desarrollo, tras cambiar
  ``db/modelos.py``.
- :func:`diferencias` lista lo que separa a los modelos de la base migrada: la suite lo
  usa para que nadie olvide generar la migración de un cambio.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config as ConfigAlembic
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, text

from ..db.modelos import Base

CARPETA = Path(__file__).parent
# Candado de PostgreSQL para que la API y el worker no migren a la vez al arrancar.
CANDADO_PG = 728_391_001


def configuracion(url: str | None = None) -> ConfigAlembic:
    config = ConfigAlembic()
    config.set_main_option("script_location", str(CARPETA))
    config.set_main_option("file_template", "%%(rev)s_%%(slug)s")
    if url:
        config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return config


def revision_cabecera() -> str | None:
    return ScriptDirectory.from_config(configuracion()).get_current_head()


def revision_actual(engine: Engine) -> str | None:
    with engine.connect() as conexion:
        return MigrationContext.configure(conexion).get_current_revision()


def migrar(engine: Engine, destino: str = "head") -> str | None:
    """Aplica las migraciones hasta ``destino``. Devuelve la revisión resultante."""
    config = configuracion()
    with engine.begin() as conexion:
        if conexion.dialect.name == "postgresql":
            conexion.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": CANDADO_PG})
        config.attributes["connection"] = conexion
        command.upgrade(config, destino)
    return revision_actual(engine)


def nueva_migracion(url: str, mensaje: str, rev_id: str | None = None) -> list[Any]:
    """``alembic revision --autogenerate`` contra la base en ``url`` (que debe estar migrada)."""
    config = configuracion(url)
    return command.revision(config, message=mensaje, autogenerate=True, rev_id=rev_id)


def diferencias(engine: Engine) -> list[Any]:
    """Cambios que Alembic detectaría entre los modelos y la base (vacío = sincronizados)."""
    with engine.connect() as conexion:
        contexto = MigrationContext.configure(
            conexion, opts={"compare_type": True, "render_as_batch": True}
        )
        return compare_metadata(contexto, Base.metadata)
