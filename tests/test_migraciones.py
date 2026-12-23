"""Migraciones Alembic: crean el esquema completo y están sincronizadas con los modelos."""

import datetime as dt

import pytest
import sqlalchemy as sa
from sqlalchemy import inspect

from sri_docs_ec_api.cli import main
from sri_docs_ec_api.db import Base, crear_engine
from sri_docs_ec_api.migraciones import (
    diferencias,
    migrar,
    revision_actual,
    revision_cabecera,
)


def test_migrar_crea_todas_las_tablas(tmp_path):
    engine = crear_engine(f"sqlite:///{(tmp_path / 'm.sqlite3').as_posix()}")
    assert revision_actual(engine) is None
    assert migrar(engine) == revision_cabecera()
    tablas = set(inspect(engine).get_table_names())
    assert set(Base.metadata.tables) <= tablas and "alembic_version" in tablas
    # Volver a migrar no hace nada y no falla (arranques repetidos de API y worker).
    assert migrar(engine) == revision_cabecera()


def test_modelos_y_migraciones_sincronizados(tmp_path):
    """Si este test falla, falta `sri-docs-ec nueva-migracion` tras cambiar db/modelos.py."""
    engine = crear_engine(f"sqlite:///{(tmp_path / 's.sqlite3').as_posix()}")
    migrar(engine)
    assert diferencias(engine) == []


def test_cli_init_db_y_migrar(tmp_path, capsys, monkeypatch):
    env = tmp_path / ".env"
    url = f"sqlite:///{(tmp_path / 'cli.sqlite3').as_posix()}"
    env.write_text(f"SRI_DOCS_EC_DATABASE_URL={url}\n", encoding="utf-8")
    monkeypatch.delenv("SRI_DOCS_EC_DATABASE_URL", raising=False)
    assert main(["--env", str(env), "init-db"]) == 0
    assert "migrada de vacía a" in capsys.readouterr().out
    assert main(["--env", str(env), "migrar"]) == 0
    assert "al día" in capsys.readouterr().out


def test_migracion_0002_nombra_los_ruc_repetidos(tmp_path):
    """Una base anterior con el mismo RUC en dos clientes no migra, y el error dice cuáles."""
    engine = crear_engine(f"sqlite:///{(tmp_path / 'r.sqlite3').as_posix()}")
    assert migrar(engine, "0001") == "0001"
    ahora = dt.datetime(2026, 10, 17)
    meta = sa.MetaData()
    with engine.begin() as conexion:
        clientes = sa.Table("clientes", meta, autoload_with=conexion)
        emisores = sa.Table("emisores", meta, autoload_with=conexion)
        for n, client_id in enumerate(("cli_uno", "cli_dos"), start=1):
            conexion.execute(
                clientes.insert().values(
                    id=n,
                    client_id=client_id,
                    secreto_hash="x",
                    nombre=client_id,
                    scopes="emitir",
                    activo=True,
                    creado=ahora,
                )
            )
            conexion.execute(
                emisores.insert().values(
                    id=n,
                    cliente_id=n,
                    ruc="0992345678001",
                    ambiente="1",
                    datos={},
                    creado=ahora,
                    actualizado=ahora,
                )
            )

    with pytest.raises(RuntimeError) as error:
        migrar(engine)
    mensaje = str(error.value)
    assert (
        "RUC 0992345678001: emisor 1 del cliente cli_uno, emisor 2 del cliente cli_dos" in mensaje
    )
    assert "docs/despliegue.md" in mensaje
    assert revision_actual(engine) == "0001"

    # Resuelto el duplicado, la misma base migra hasta el final.
    with engine.begin() as conexion:
        conexion.execute(emisores.delete().where(emisores.c.id == 2))
    assert migrar(engine) == revision_cabecera()
