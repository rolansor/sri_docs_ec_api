"""Esquemas de entrada y salida de la API (pydantic). El cuerpo de un comprobante es el
mismo JSON que acepta el modelo de la librería (``Factura.model_validate``)."""

from __future__ import annotations

import dataclasses
import datetime as dt
import enum
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from sri_docs_ec.catalogos import TipoComprobante
from sri_docs_ec.modelos import Emisor as EmisorModelo
from sri_docs_ec.sri.errores import clasificar_error

from .db import Comprobante as ComprobanteFila
from .db import Emisor as EmisorFila
from .db import EntregaWebhook, Webhook


def a_json(valor: Any) -> Any:
    """Convierte dataclasses, enums, fechas y Decimal a tipos JSON (recursivo)."""
    if dataclasses.is_dataclass(valor) and not isinstance(valor, type):
        return {k: a_json(v) for k, v in dataclasses.asdict(valor).items()}
    if isinstance(valor, BaseModel):
        return valor.model_dump(mode="json")
    if isinstance(valor, enum.Enum):
        return valor.value
    if isinstance(valor, dt.datetime | dt.date):
        return valor.isoformat()
    if isinstance(valor, Decimal):
        return str(valor)
    if isinstance(valor, dict):
        return {str(k): a_json(v) for k, v in valor.items()}
    if isinstance(valor, list | tuple | set):
        return [a_json(v) for v in valor]
    return valor


AmbienteSRI = Literal["pruebas", "produccion"]


def nombre_ambiente(codigo: str) -> AmbienteSRI:
    """``1`` y ``2`` son del SRI; hacia afuera va el nombre."""
    return "produccion" if codigo == "2" else "pruebas"


# -- OAuth2 ----------------------------------------------------------------


class TokenSalida(BaseModel):
    access_token: str = Field(description="JWT para `Authorization: Bearer <access_token>`")
    token_type: Literal["bearer"] = "bearer"
    expires_in: int = Field(description="Segundos de vigencia del token")
    scope: str = Field(description="Permisos concedidos, separados por espacio")


# -- Emisores ---------------------------------------------------------------


class EmisorEntrada(EmisorModelo):
    """Datos tributarios del emisor (los del modelo de la librería) más el ambiente."""

    ambiente: AmbienteSRI | None = None

    def datos_emisor(self) -> dict:
        return self.model_dump(mode="json", exclude={"ambiente"})


class CertificadoSalida(BaseModel):
    cargado: bool = Field(description="True si el emisor tiene un .p12 guardado")
    resumen: dict[str, Any] | None = Field(
        None,
        description="Datos del certificado: titular, emisor (entidad certificadora), "
        "valido_desde, valido_hasta, vigente, dias_para_vencer (negativo si ya venció). "
        "Nunca incluye la clave.",
    )

    @classmethod
    def desde_fila(cls, fila: EmisorFila) -> CertificadoSalida:
        """Lo que depende del día se calcula al leer: lo guardado es de cuando se subió."""
        resumen = fila.certificado
        if resumen:
            hoy = dt.datetime.now(dt.UTC)
            desde, hasta = (
                dt.datetime.fromisoformat(resumen[c]) for c in ("valido_desde", "valido_hasta")
            )
            hoy_vale = {"vigente": desde <= hoy <= hasta, "dias_para_vencer": (hasta - hoy).days}
            resumen = {**resumen, **hoy_vale}
        return cls(cargado=fila.tiene_certificado, resumen=resumen)


class EmisorSalida(BaseModel):
    ruc: str
    ambiente: AmbienteSRI = Field(description="Ambiente del SRI al que se envían sus comprobantes")
    datos: dict[str, Any] = Field(
        description="Datos tributarios tal como se registraron (razón social, dirección, "
        "obligado a contabilidad, leyendas...)"
    )
    certificado: CertificadoSalida
    logo: bool = Field(description="True si hay un logo cargado para el RIDE")
    correo_configurado: bool = Field(description="True si puede enviar comprobantes por correo")
    creado: dt.datetime
    actualizado: dt.datetime

    @classmethod
    def desde_fila(cls, fila: EmisorFila) -> EmisorSalida:
        return cls(
            ruc=fila.ruc,
            ambiente=nombre_ambiente(fila.ambiente),
            datos=fila.datos,
            certificado=CertificadoSalida.desde_fila(fila),
            logo=fila.logo is not None,
            correo_configurado=fila.correo is not None,
            creado=fila.creado,
            actualizado=fila.actualizado,
        )


class CorreoEntrada(BaseModel):
    """Configuración de correo del emisor. ``memoria`` no envía nada (pruebas)."""

    transporte: Literal["smtp", "brevo", "memoria"]
    remitente: str = Field(description="'Nombre <correo>' o solo el correo")
    responder_a: str | None = None
    host: str | None = Field(None, description="Servidor SMTP público")
    puerto: int = Field(587, ge=1, le=65535)
    usuario: str | None = None
    clave: str | None = None
    seguridad: Literal["starttls", "ssl", "ninguna"] = "starttls"
    api_key: str | None = None
    plantilla_asunto: str | None = Field(
        None, description="Con campos entre llaves: {numero}, {receptor}, {total}..."
    )
    plantilla_cuerpo: str | None = Field(
        None, description="Los mismos campos. Una llave que sea texto se escribe doble"
    )
    excluidos: list[str] = Field(default_factory=list)


class SecuencialSalida(BaseModel):
    ambiente: AmbienteSRI
    tipo: str
    establecimiento: str
    punto_emision: str
    ultimo: int


# -- Comprobantes -----------------------------------------------------------


class ComprobanteEntrada(BaseModel):
    model_config = ConfigDict(json_schema_extra={
        "example": {
            "tipo": "01",
            "emisor": "0992345678001",
            "esperar": True,
            "comprobante": {
                "establecimiento": "001",
                "punto_emision": "001",
                "fecha_emision": "2026-10-17",
                "comprador": {
                    "tipo_identificacion": "05",
                    "identificacion": "0900000001",
                    "razon_social": "JUAN PEREZ",
                    "email": "juan@example.com",
                },
                "detalles": [
                    {
                        "codigo_principal": "P001",
                        "descripcion": "PRODUCTO",
                        "cantidad": 1,
                        "precio_unitario": "10.00",
                        "impuestos": [{"codigo_porcentaje": "4", "base_imponible": "10.00"}],
                    }
                ],
            },
        }
    })  # fmt: skip

    tipo: TipoComprobante
    emisor: str = Field(description="RUC del emisor registrado")
    comprobante: dict[str, Any] = Field(
        description="Cuerpo del comprobante (sin 'emisor'); si falta 'secuencial' se asigna el siguiente"
    )
    esperar: bool = Field(
        True,
        description="True: envía al SRI y espera la autorización en línea. False: responde FIRMADO y el worker sigue",
    )


class ReinicioEntrada(BaseModel):
    comprobante: dict[str, Any] | None = Field(
        None,
        description="El cuerpo corregido, completo, como al emitir. Sin él se usa el guardado. El "
        "número puede faltar; si viene, debe ser el mismo",
    )
    esperar: bool = Field(
        False,
        description="True: lo envía ahora y espera la autorización. False: lo envía el worker",
    )


class ErrorSalida(BaseModel):
    """Último error del comprobante, clasificado para saber qué hacer."""

    categoria: str = Field(
        description="sri_caido | en_proceso | clave_en_proceso | clave_registrada | sin_respuesta | "
        "configuracion | rechazo | comprobante | desconocido"
    )
    titulo: str = Field(description="Resumen en una frase")
    ayuda: str = Field(description="Qué hacer")
    detalle: str = Field(description="Texto técnico original (mensajes del SRI incluidos)")
    reintentable: bool = Field(
        description="True si no hay nada que corregir: basta esperar o reintentar"
    )


class MensajeSalida(BaseModel):
    identificador: str
    mensaje: str
    informacion_adicional: str | None = None
    tipo: str = "ERROR"


class ReceptorSalida(BaseModel):
    identificacion: str | None = None
    nombre: str | None = None
    email: str | None = None


class ComprobanteSalida(BaseModel):
    id: int
    tipo: str = Field(
        description="Código del tipo de comprobante (01 factura, 04 nota de crédito...)"
    )
    tipo_nombre: str
    emisor: str = Field(description="RUC del emisor")
    ambiente: AmbienteSRI = Field(description="Ambiente del SRI con el que se emitió")
    numero: str = Field(
        description="Establecimiento-punto de emisión-secuencial (001-001-000000001)"
    )
    clave_acceso: str = Field(description="49 dígitos; identifica el comprobante ante el SRI")
    estado: str = Field(
        description="FIRMADO (pendiente de enviar) | ENVIADO (el SRI lo recibió y lo revisa) | "
        "AUTORIZADO | DEVUELTO (rechazado en recepción) | NO_AUTORIZADO (rechazado en autorización)"
    )
    fecha_emision: dt.date
    receptor: ReceptorSalida
    importe_total: str | None = Field(description="Total con impuestos, como texto decimal")
    numero_autorizacion: str | None = Field(None, description="Solo cuando está AUTORIZADO")
    fecha_autorizacion: dt.datetime | None = Field(None, description="Solo cuando está AUTORIZADO")
    mensajes: list[MensajeSalida] = Field(description="Mensajes del SRI (errores y advertencias)")
    error: ErrorSalida | None = Field(description="Último error clasificado, o null si no hubo")
    intentos_envio: int = Field(description="Veces que se envió al SRI")
    proximo_intento: dt.datetime | None = Field(
        description="Cuándo volverá a intentarlo el worker (null: nada programado). ENVIADO con null: "
        "el SRI no respondió en 24 horas y hay que pedir que se envíe otra vez"
    )
    correo_enviado: bool = Field(description="True si ya se mandó al receptor por correo")
    creado: dt.datetime
    actualizado: dt.datetime
    enlaces: dict[str, str] = Field(description="Rutas relativas: self, xml y pdf")

    @classmethod
    def desde_fila(cls, fila: ComprobanteFila) -> ComprobanteSalida:
        autorizacion = fila.datos_autorizacion
        fecha_aut = autorizacion.get("fecha_autorizacion")
        error = None
        if fila.ultimo_error:
            clasificado = clasificar_error(fila.ultimo_error)
            error = ErrorSalida(
                categoria=clasificado.categoria,
                titulo=clasificado.titulo,
                ayuda=clasificado.ayuda,
                detalle=clasificado.detalle,
                reintentable=clasificado.reintentable,
            )
        base = f"/v1/comprobantes/{fila.clave_acceso}"
        return cls(
            id=fila.id,
            tipo=fila.tipo,
            tipo_nombre=TipoComprobante(fila.tipo).nombre,
            emisor=fila.emisor.ruc,
            ambiente=nombre_ambiente(fila.ambiente),
            numero=fila.numero,
            clave_acceso=fila.clave_acceso,
            estado=fila.estado,
            fecha_emision=fila.fecha_emision.date()
            if isinstance(fila.fecha_emision, dt.datetime)
            else fila.fecha_emision,
            receptor=ReceptorSalida(
                identificacion=fila.receptor_identificacion,
                nombre=fila.receptor_nombre,
                email=fila.receptor_email,
            ),
            importe_total=fila.importe_total,
            numero_autorizacion=autorizacion.get("numero_autorizacion"),
            fecha_autorizacion=dt.datetime.fromisoformat(fecha_aut) if fecha_aut else None,
            mensajes=[MensajeSalida(**m) for m in (fila.mensajes or [])],
            error=error,
            intentos_envio=fila.intentos_envio,
            proximo_intento=fila.proximo_intento,
            correo_enviado=fila.correo_enviado,
            creado=fila.creado,
            actualizado=fila.actualizado,
            enlaces={"self": base, "xml": f"{base}/xml", "pdf": f"{base}/pdf"},
        )


class ListaComprobantes(BaseModel):
    total: int = Field(description="Comprobantes que cumplen el filtro (todas las páginas)")
    pagina: int
    por_pagina: int
    items: list[ComprobanteSalida]


class CorreoEnvioEntrada(BaseModel):
    destinatarios: list[str] | None = Field(
        None, description="Por defecto, el correo del receptor del comprobante"
    )
    cc: list[str] = Field(default_factory=list)
    bcc: list[str] = Field(default_factory=list)


class CorreoEnvioSalida(BaseModel):
    destinatarios: list[str]
    asunto: str
    adjuntos: list[str]


# -- Lectura y utilidades -----------------------------------------------------


class LecturaSalida(BaseModel):
    tipo: str = Field(description="Código del tipo de comprobante")
    tipo_nombre: str
    version: str = Field(description="Versión del esquema XML (p. ej. 2.1.0)")
    firmado: bool = Field(description="True si el XML trae firma XAdES")
    autorizado: bool = Field(
        description="True si venía con autorización del SRI en estado AUTORIZADO"
    )
    clave_acceso: str | None
    autorizacion: dict[str, Any] | None = Field(
        description="Bloque <autorizacion> si lo había: estado, número, fecha, ambiente, mensajes"
    )
    comprobante: dict[str, Any]
    rellenos: list[str] = Field(
        default_factory=list,
        description=(
            "Campos de «comprobante» cuyo dato del XML no valía y se recortó, se vació o se "
            "cambió por un valor neutro (p. ej. detalles.0.cantidad). Vacía si no hubo ninguno"
        ),
    )


# -- Webhooks -------------------------------------------------------------------

EventoWebhook = Literal["AUTORIZADO", "NO_AUTORIZADO", "DEVUELTO", "SIN_RESPUESTA", "ENVIADO"]


class WebhookEntrada(BaseModel):
    url: str = Field(
        description="URL pública (http o https) que recibirá un POST JSON. No se admiten "
        "direcciones de la red interna ni `localhost`."
    )
    eventos: list[EventoWebhook] = Field(
        default_factory=lambda: ["AUTORIZADO", "NO_AUTORIZADO", "DEVUELTO", "SIN_RESPUESTA"],
        description="Qué dispara el aviso: un cambio a ese estado o, con SIN_RESPUESTA, que se "
        "cumplan 24 horas sin que el SRI conteste",
    )
    secreto: str | None = Field(
        None, min_length=16, description="Clave HMAC; si falta se genera y se devuelve una vez"
    )

    @field_validator("secreto")
    @classmethod
    def _secreto_distinguible(cls, secreto: str | None) -> str | None:
        # Los secretos se guardan cifrados (Fernet); uno que empiece como un token Fernet
        # no se podría distinguir de los registrados en claro antes de la migración 0002.
        if secreto is not None and secreto.startswith("gAAAA"):
            raise ValueError("El secreto no puede empezar por 'gAAAA'")
        return secreto


class WebhookSalida(BaseModel):
    id: int
    url: str
    eventos: list[str]
    activo: bool
    creado: dt.datetime
    secreto: str | None = Field(None, description="Solo se devuelve al crear")

    @classmethod
    def desde_fila(cls, fila: Webhook, secreto: str | None = None) -> WebhookSalida:
        return cls(
            id=fila.id,
            url=fila.url,
            eventos=sorted(fila.conjunto_eventos),
            activo=fila.activo,
            creado=fila.creado,
            secreto=secreto,
        )


class EntregaSalida(BaseModel):
    id: int
    comprobante_id: int
    evento: str = Field(description="Lo que disparó el aviso")
    estado_http: int | None = Field(
        description="Código HTTP que devolvió su servidor (null si no se pudo conectar)"
    )
    error: str = Field(
        description="Vacío si la entrega fue bien o aún no se envía; si no, el motivo"
    )
    intentos: int = Field(description="Envíos hechos (máximo 5)")
    proximo_intento: dt.datetime | None = Field(
        description="Cuándo volverá a intentarlo el worker (null: entregada o agotados los intentos)"
    )
    creado: dt.datetime

    @classmethod
    def desde_fila(cls, fila: EntregaWebhook) -> EntregaSalida:
        return cls(
            id=fila.id,
            comprobante_id=fila.comprobante_id,
            evento=fila.evento,
            estado_http=fila.estado_http,
            error=fila.error,
            intentos=fila.intentos,
            proximo_intento=fila.proximo_intento,
            creado=fila.creado,
        )


class SaludSalida(BaseModel):
    estado: str = Field(description="ok | degradado (la base de datos no responde)")
    version: str = Field(description="Versión de sri-docs-ec")
    base_datos: str = Field(description="ok, o 'error: <tipo>'")
    sri: dict[str, Any] | None = Field(
        None,
        description="Solo con ?sri=true: por ambiente, url, alcanzable y código HTTP (o error)",
    )
