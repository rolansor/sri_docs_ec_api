"""Motor y sesiones de SQLAlchemy."""

from __future__ import annotations

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool


def url_segura(url: str) -> str:
    """La URL de conexión con la contraseña oculta, para logs y mensajes."""
    try:
        return make_url(url).render_as_string(hide_password=True)
    except Exception:  # noqa: BLE001 (una URL mal formada tampoco debe salir entera)
        return "<url de base de datos no válida>"


def crear_engine(url: str) -> Engine:
    if url.startswith("sqlite"):
        en_memoria = url in ("sqlite://", "sqlite:///:memory:")
        engine = create_engine(
            url,
            connect_args={"check_same_thread": False},
            # En memoria: una sola conexión compartida o cada hilo vería una BD vacía.
            poolclass=StaticPool if en_memoria else None,
        )

        @event.listens_for(engine, "connect")
        def _pragmas(conexion, _registro):  # pragma: no cover (trivial)
            cursor = conexion.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            if not en_memoria:
                cursor.execute("PRAGMA journal_mode=WAL")
            cursor.close()

        return engine
    # PostgreSQL: pool con comprobación de conexión y tamaño acotado por proceso.
    return create_engine(url, pool_pre_ping=True, pool_size=5, max_overflow=10)


def preparar_bd(engine: Engine) -> None:
    """Pone la base de datos al día: crea las tablas si no existen y aplica las
    migraciones pendientes (Alembic). Segura de llamar en cada arranque."""
    from ..migraciones import migrar

    migrar(engine)


def fabrica_sesiones(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)
