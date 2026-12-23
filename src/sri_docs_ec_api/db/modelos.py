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
    """Último secuencial usado por (emisor, ambiente, tipo, establecimiento, punto de emisión)."""

    __tablename__ = "secuenciales"
    __table_args__ = (
        UniqueConstraint(
            "emisor_id", "ambiente", "tipo", "establecimiento", "punto_emision",
            name="uq_secuencial",
        ),
    )  # fmt: skip

    id: Mapped[int] = mapped_column(primary_key=True)
    emisor_id: Mapped[int] = mapped_column(ForeignKey("emisores.id"), index=True)
    ambiente: Mapped[str] = mapped_column(String(1))
    tipo: Mapped[str] = mapped_column(String(2))
    establecimiento: Mapped[str] = mapped_column(String(3))
    punto_emision: Mapped[str] = mapped_column(String(3))
    ultimo: Mapped[int] = mapped_column(Integer, default=0)

    emisor: Mapped[Emisor] = relationship(back_populates="secuenciales")


class Comprobante(Base):
    __tablename__ = "comprobantes"
    __table_args__ = (
        UniqueConstraint(
            "emisor_id", "ambiente", "tipo", "establecimiento", "punto_emision", "secuencial",
            name="uq_comprobante_numero",
        ),
        # Dos peticiones a la vez con la misma llave: la base solo deja guardar una.
        UniqueConstraint(
            "cliente_id", "clave_idempotencia", name="uq_comprobante_idempotencia"
        ),
    )  # fmt: skip

    id: Mapped[int] = mapped_column(primary_key=True)
    cliente_id: Mapped[int] = mapped_column(ForeignKey("clientes.id"), index=True)
    emisor_id: Mapped[int] = mapped_column(ForeignKey("emisores.id"), index=True)
    # El del SRI con el que nació: va dentro de la clave. El del emisor puede cambiar después.
    ambiente: Mapped[str] = mapped_column(String(1))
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
    # Cuándo lo recibió el SRI: desde ahí tiene 24 horas para responder.
    enviado: Mapped[dt.datetime | None] = mapped_column(DateTime, default=None)
    # Fecha (ISO, como la dio el SRI) del rechazo que se corrigió: mientras procesa el envío nuevo
    # puede seguir devolviéndolo.
    rechazo_anterior: Mapped[str | None] = mapped_column(String(40), default=None)
    # Cuándo le toca al worker (None = no hay nada programado).
    proximo_intento: Mapped[dt.datetime | None] = mapped_column(DateTime, default=None)
    # Hasta cuándo lo tiene quien lo está enviando; nadie más lo toca mientras tanto.
    reservado_hasta: Mapped[dt.datetime | None] = mapped_column(DateTime, default=None)
    # La llave con la que el cliente puede repetir la petición, y la huella de lo que mandó.
    clave_idempotencia: Mapped[str | None] = mapped_column(String(255), default=None)
    huella_peticion: Mapped[str | None] = mapped_column(String(64), default=None)
    correo_enviado: Mapped[bool] = mapped_column(Boolean, default=False)
    creado: Mapped[dt.datetime] = mapped_column(DateTime, default=ahora, index=True)
    actualizado: Mapped[dt.datetime] = mapped_column(DateTime, default=ahora, onupdate=ahora)

    emisor: Mapped[Emisor] = relationship()

    @property
    def datos_autorizacion(self) -> dict:
        """Número y fecha de la autorización. Vacío si no está autorizado: un rechazo también
        trae fecha."""
        return (self.autorizacion or {}) if self.estado == "AUTORIZADO" else {}

    @property
    def sin_respuesta(self) -> bool:
        """El SRI lo recibió, pasaron sus 24 horas y no contestó: ya no se le pregunta."""
        return self.estado == "ENVIADO" and self.proximo_intento is None


class Webhook(Base):
    __tablename__ = "webhooks"

    id: Mapped[int] = mapped_column(primary_key=True)
    cliente_id: Mapped[int] = mapped_column(ForeignKey("clientes.id"), index=True)
    url: Mapped[str] = mapped_column(String(500))
    secreto: Mapped[str] = mapped_column(Text)  # cifrado (Fernet), como el .p12
    # Estados que disparan la notificación, separados por espacio.
    eventos: Mapped[str] = mapped_column(
        String(200), default="AUTORIZADO NO_AUTORIZADO DEVUELTO SIN_RESPUESTA"
    )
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
    # Envíos hechos: 0 si solo está anotada.
    intentos: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Cuándo toca enviarla. Quien la envía la aplaza antes de salir a la red, y así la reserva.
    proximo_intento: Mapped[dt.datetime | None] = mapped_column(DateTime, default=None, index=True)
    creado: Mapped[dt.datetime] = mapped_column(DateTime, default=ahora)
