"""Migraciones Alembic: crean el esquema completo y están sincronizadas con los modelos."""

import datetime as dt

import pytest
import sqlalchemy as sa
from alembic import command
from sqlalchemy import inspect

from sri_docs_ec_api.cli import main
from sri_docs_ec_api.db import Base, crear_engine, fabrica_sesiones
from sri_docs_ec_api.db import Comprobante as ComprobanteFila
from sri_docs_ec_api.db import EntregaWebhook as EntregaFila
from sri_docs_ec_api.db import Secuencial as SecuencialFila
from sri_docs_ec_api.migraciones import (
    diferencias,
    en_transaccion,
    migrar,
    revision_actual,
    revision_cabecera,
)

from .conftest import url_base_datos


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


def _clave(ruc: str, ambiente: str, secuencial: int) -> str:
    return f"1710202601{ruc}{ambiente}001001{secuencial:09d}1234567810"


def test_migracion_0003_con_datos(tmp_path):
    """Una base en uso migra: reparte la numeración por ambiente y no deja nada sin programar."""
    engine = crear_engine(url_base_datos(tmp_path))
    migrar(engine, "0002")
    antes = dt.datetime(2026, 12, 1, 8)
    # El ambiente en que está cada emisor, su contador y lo que emitió: (ambiente, número, estado).
    emisores = {
        # Emitió en los dos, y ahora está en producción.
        "0992345678001": ("2", 5, [("1", 1, "AUTORIZADO"), ("1", 2, "DEVUELTO"), ("2", 5, "ENVIADO")]),
        # Acaba de pasar a producción: todo lo que tiene es de pruebas.
        "0990000000001": ("2", 7, [("1", 7, "FIRMADO")]),
        "0900000000001": ("1", 3, [("1", 3, "NO_AUTORIZADO")]),
    }  # fmt: skip
    meta = sa.MetaData()
    with engine.begin() as bd:
        meta.reflect(bd)
        t = meta.tables
        bd.execute(t["clientes"].insert().values(
            id=1, client_id="c", secreto_hash="x", nombre="c", scopes="emitir", activo=True, creado=antes
        ))  # fmt: skip
        bd.execute(t["webhooks"].insert().values(
            id=1, cliente_id=1, url="https://x.example.com", secreto="s", eventos="AUTORIZADO",
            activo=True, creado=antes,
        ))  # fmt: skip
        serie = {"tipo": "01", "establecimiento": "001", "punto_emision": "001"}
        for id_, (ruc, (ambiente, ultimo, emitidos)) in enumerate(emisores.items(), start=1):
            bd.execute(t["emisores"].insert().values(
                id=id_, cliente_id=1, ruc=ruc, ambiente=ambiente, datos={}, creado=antes, actualizado=antes
            ))  # fmt: skip
            bd.execute(t["secuenciales"].insert().values(emisor_id=id_, ultimo=ultimo, **serie))
            for ambiente_c, secuencial, estado in emitidos:
                bd.execute(t["comprobantes"].insert().values(
                    cliente_id=1, emisor_id=id_, secuencial=secuencial, numero="x", estado=estado,
                    clave_acceso=_clave(ruc, ambiente_c, secuencial), fecha_emision=antes, modelo={},
                    mensajes=[], ultimo_error="", intentos_envio=1, correo_enviado=False,
                    creado=antes, actualizado=antes, **serie,
                    autorizacion={"estado": "NO AUTORIZADO", "clave_acceso": _clave(ruc, ambiente_c, secuencial)}
                    if estado == "NO_AUTORIZADO" else None,
                ))  # fmt: skip
        uno = bd.scalar(sa.select(sa.func.min(t["comprobantes"].c.id)))
        bd.execute(t["entregas_webhook"].insert().values(
            webhook_id=1, comprobante_id=uno, evento="AUTORIZADO", error="", creado=antes
        ))  # fmt: skip

    assert migrar(engine) == revision_cabecera()
    assert diferencias(engine) == []
    with fabrica_sesiones(engine)() as sesion:
        contadores = {(s.emisor_id, s.ambiente, s.ultimo) for s in sesion.query(SecuencialFila)}
        assert contadores == {(1, "2", 5), (1, "1", 2), (2, "1", 7), (3, "1", 3)}
        filas = {(f.emisor_id, f.secuencial): f for f in sesion.query(ComprobanteFila)}
        assert {llave: f.ambiente for llave, f in filas.items()} == {
            (1, 1): "1", (1, 2): "1", (1, 5): "2", (2, 7): "1", (3, 3): "1"
        }  # fmt: skip
        # Lo pendiente queda programado, y el plazo del SRI cuenta desde la última vez que se tocó.
        assert {llave for llave, f in filas.items() if f.proximo_intento} == {(1, 5), (2, 7)}
        assert filas[1, 5].enviado == antes and filas[2, 7].enviado is None
        # Un rechazo no guardaba su fecha: vale la de cuando se anotó.
        assert filas[3, 3].autorizacion["fecha_autorizacion"] == "2026-12-01T08:00:00+00:00"
        assert filas[1, 2].autorizacion is None
        assert sesion.query(EntregaFila).count() == 1

    # Y vuelve a la anterior, con un solo contador por serie.
    with en_transaccion(engine) as config:
        command.downgrade(config, "0002")
    with engine.connect() as bd:
        viejos = bd.execute(
            sa.text("SELECT emisor_id, ultimo FROM secuenciales ORDER BY emisor_id")
        )
        assert [tuple(f) for f in viejos] == [(1, 5), (2, 7), (3, 3)]
    engine.dispose()
