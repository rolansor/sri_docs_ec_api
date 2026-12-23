"""Tablas de la API (SQLAlchemy 2.x). PostgreSQL por defecto; el mismo esquema sirve en SQLite (pruebas y demos).

Un ``Cliente`` es quien se autentica (integrador). Tiene ``Emisor``es (RUC con su
certificado cifrado), ``Comprobante``s y ``Webhook``s. Nada de la lógica
tributaria vive aquí: el comprobante se guarda como el JSON del modelo de la
librería más los artefactos de cada paso (XML generado, firmado y autorizado).
"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def ahora() -> dt.datetime:
    return dt.datetime.now(dt.UTC).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class Cliente(Base):
    __tablename__ = "clientes"

    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    secreto_hash: Mapped[str] = mapped_column(String(255))
    nombre: Mapped[str] = mapped_column(String(200))
    # Separados por espacio: "admin emitir consultar".
    scopes: Mapped[str] = mapped_column(String(200), default="emitir consultar")
    activo: Mapped[bool] = mapped_column(Boolean, default=True)
    creado: Mapped[dt.datetime] = mapped_column(DateTime, default=ahora)

    emisores: Mapped[list[Emisor]] = relationship(back_populates="cliente")
    webhooks: Mapped[list[Webhook]] = relationship(back_populates="cliente")

    @property
    def conjunto_scopes(self) -> set[str]:
        return set(self.scopes.split())


class Emisor(Base):
    __tablename__ = "emisores"
    # Un RUC pertenece a un solo cliente de la API: dos clientes con el mismo RUC llevarían
    # secuenciales independientes y chocarían en el SRI (error 45).
    __table_args__ = (UniqueConstraint("ruc", name="uq_emisor_ruc"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    cliente_id: Mapped[int] = mapped_column(ForeignKey("clientes.id"), index=True)
    ruc: Mapped[str] = mapped_column(String(13), index=True)
    ambiente: Mapped[str] = mapped_column(String(1), default="1")
    # Dump del modelo ``sri_docs_ec.Emisor`` (razón social, direcciones, leyendas...).
    datos: Mapped[dict] = mapped_column(JSON)
    p12: Mapped[bytes | None] = mapped_column(LargeBinary, default=None)  # cifrado (Fernet)
    p12_clave: Mapped[str | None] = mapped_column(Text, default=None)  # cifrada (Fernet)
    certificado: Mapped[dict | None] = mapped_column(JSON, default=None)  # resumen (sin secretos)
    logo: Mapped[bytes | None] = mapped_column(LargeBinary, default=None)
    # Configuración de correo (transporte, servidor, remitente); secretos cifrados.
    correo: Mapped[dict | None] = mapped_column(JSON, default=None)
    creado: Mapped[dt.datetime] = mapped_column(DateTime, default=ahora)
    actualizado: Mapped[dt.datetime] = mapped_column(DateTime, default=ahora, onupdate=ahora)

    cliente: Mapped[Cliente] = relationship(back_populates="emisores")
    secuenciales: Mapped[list[Secuencial]] = relationship(back_populates="emisor")

    @property
    def tiene_certificado(self) -> bool:
        return self.p12 is not None


class Secuencial(Base):
    """Último secuencial usado por (emisor, tipo, establecimiento, punto de emisión)."""

    __tablename__ = "secuenciales"
    __table_args__ = (
        UniqueConstraint(
            "emisor_id", "tipo", "establecimiento", "punto_emision", name="uq_secuencial"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    emisor_id: Mapped[int] = mapped_column(ForeignKey("emisores.id"), index=True)
    tipo: Mapped[str] = mapped_column(String(2))
    establecimiento: Mapped[str] = mapped_column(String(3))
    punto_emision: Mapped[str] = mapped_column(String(3))
    ultimo: Mapped[int] = mapped_column(Integer, default=0)

    emisor: Mapped[Emisor] = relationship(back_populates="secuenciales")


class Comprobante(Base):
    __tablename__ = "comprobantes"
    __table_args__ = (
        UniqueConstraint(
            "emisor_id", "tipo", "establecimiento", "punto_emision", "secuencial",
            name="uq_comprobante_numero",
        ),
    )  # fmt: skip

    id: Mapped[int] = mapped_column(primary_key=True)
    cliente_id: Mapped[int] = mapped_column(ForeignKey("clientes.id"), index=True)
    emisor_id: Mapped[int] = mapped_column(ForeignKey("emisores.id"), index=True)
    tipo: Mapped[str] = mapped_column(String(2), index=True)
    establecimiento: Mapped[str] = mapped_column(String(3))
    punto_emision: Mapped[str] = mapped_column(String(3))
    secuencial: Mapped[int] = mapped_column(Integer)
    numero: Mapped[str] = mapped_column(String(17), index=True)
    clave_acceso: Mapped[str] = mapped_column(String(49), unique=True, index=True)
    estado: Mapped[str] = mapped_column(String(20), index=True)
    fecha_emision: Mapped[dt.date] = mapped_column(DateTime)
    receptor_identificacion: Mapped[str | None] = mapped_column(String(20), default=None)
    receptor_nombre: Mapped[str | None] = mapped_column(String(300), default=None)
    receptor_email: Mapped[str | None] = mapped_column(String(300), default=None)
    importe_total: Mapped[str | None] = mapped_column(String(20), default=None)
    # Dump JSON del modelo del comprobante (``Factura.model_dump(mode="json")``).
    modelo: Mapped[dict] = mapped_column(JSON)
    xml_generado: Mapped[bytes | None] = mapped_column(LargeBinary, default=None)
    xml_firmado: Mapped[bytes | None] = mapped_column(LargeBinary, default=None)
    xml_autorizado: Mapped[str | None] = mapped_column(Text, default=None)
    autorizacion: Mapped[dict | None] = mapped_column(JSON, default=None)
    mensajes: Mapped[list] = mapped_column(JSON, default=list)
    ultimo_error: Mapped[str] = mapped_column(Text, default="")
    intentos_envio: Mapped[int] = mapped_column(Integer, default=0)
    # Cuándo puede el worker volver a intentarlo (None = ahora mismo o nada que hacer).
    proximo_intento: Mapped[dt.datetime | None] = mapped_column(DateTime, default=None)
    correo_enviado: Mapped[bool] = mapped_column(Boolean, default=False)
    creado: Mapped[dt.datetime] = mapped_column(DateTime, default=ahora, index=True)
    actualizado: Mapped[dt.datetime] = mapped_column(DateTime, default=ahora, onupdate=ahora)

    emisor: Mapped[Emisor] = relationship()


class Webhook(Base):
    __tablename__ = "webhooks"

    id: Mapped[int] = mapped_column(primary_key=True)
    cliente_id: Mapped[int] = mapped_column(ForeignKey("clientes.id"), index=True)
    url: Mapped[str] = mapped_column(String(500))
    secreto: Mapped[str] = mapped_column(Text)  # cifrado (Fernet), como el .p12
    # Estados que disparan la notificación, separados por espacio.
    eventos: Mapped[str] = mapped_column(String(200), default="AUTORIZADO NO_AUTORIZADO DEVUELTO")
    activo: Mapped[bool] = mapped_column(Boolean, default=True)
    creado: Mapped[dt.datetime] = mapped_column(DateTime, default=ahora)

    cliente: Mapped[Cliente] = relationship(back_populates="webhooks")

    @property
    def conjunto_eventos(self) -> set[str]:
        return set(self.eventos.split())


class EntregaWebhook(Base):
    __tablename__ = "entregas_webhook"

    id: Mapped[int] = mapped_column(primary_key=True)
    webhook_id: Mapped[int] = mapped_column(ForeignKey("webhooks.id"), index=True)
    comprobante_id: Mapped[int] = mapped_column(ForeignKey("comprobantes.id"), index=True)
    evento: Mapped[str] = mapped_column(String(20))
    estado_http: Mapped[int | None] = mapped_column(Integer, default=None)
    error: Mapped[str] = mapped_column(Text, default="")
    # Reintentos del worker cuando el servidor del cliente no respondió 2xx.
    intentos: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    proximo_intento: Mapped[dt.datetime | None] = mapped_column(DateTime, default=None, index=True)
    creado: Mapped[dt.datetime] = mapped_column(DateTime, default=ahora)
